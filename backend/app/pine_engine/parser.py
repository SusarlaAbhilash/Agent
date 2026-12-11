"""
Safe Pine Script v4/v5/v6 Lexer, Recursive-Descent Parser, Validator & Compatibility Registry.
Never executes arbitrary Python code (no eval/exec).
Produces exact line and column diagnostics for syntax errors and unsupported constructs.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

COMPATIBILITY_MATRIX: dict[str, Any] = {
    "versions": [4, 5, 6],
    "declarations": ["indicator", "study", "strategy"],
    "inputs": ["input", "input.int", "input.float", "input.bool", "input.string", "input.source"],
    "builtins": [
        "open", "high", "low", "close", "volume", "hl2", "hlc3", "ohlc4", "bar_index", "time", "na",
        "strategy.position_size", "strategy.position_avg_price", "strategy.opentrades", "strategy.closedtrades",
        "strategy.equity", "strategy.long", "strategy.short", "strategy.cash", "strategy.fixed",
        "strategy.percent_of_equity", "strategy.commission.percent", "strategy.commission.cash_per_order",
        "color.green", "color.red", "color.blue", "color.white", "color.orange", "color.yellow", "color.purple",
        "shape.triangleup", "shape.triangledown", "shape.labelup", "shape.labeldown", "shape.circle",
        "location.belowbar", "location.abovebar", "size.tiny", "size.small", "size.normal",
    ],
    "ta_functions": [
        "ta.rsi", "rsi", "ta.sma", "sma", "ta.ema", "ema", "ta.rma", "rma",
        "ta.crossover", "crossover", "ta.crossunder", "crossunder",
        "ta.highest", "highest", "ta.lowest", "lowest",
        "ta.atr", "atr", "ta.tr", "tr", "ta.change", "change",
        "ta.barssince", "barssince", "ta.valuewhen", "valuewhen", "ta.stdev", "stdev",
    ],
    "math_and_utils": [
        "math.max", "max", "math.min", "min", "math.abs", "abs", "math.round", "round",
        "math.floor", "floor", "math.ceil", "ceil", "math.sqrt", "sqrt", "nz", "na", "fixnan", "iff",
    ],
    "outputs_and_orders": [
        "plot", "hline", "plotshape", "plotchar", "alertcondition",
        "strategy.entry", "strategy.close", "strategy.close_all", "strategy.exit",
    ],
    "unsupported_explicit": [
        "request.security", "security", "for", "while", "box.new", "line.new", "label.new", "table.new", "array.*", "matrix.*",
    ],
}

SUPPORTED_FUNCS = set(
    COMPATIBILITY_MATRIX["inputs"]
    + COMPATIBILITY_MATRIX["ta_functions"]
    + COMPATIBILITY_MATRIX["math_and_utils"]
    + COMPATIBILITY_MATRIX["outputs_and_orders"]
    + COMPATIBILITY_MATRIX["declarations"]
)
SUPPORTED_BUILTINS = set(COMPATIBILITY_MATRIX["builtins"])
TYPE_KEYWORDS = {"int", "float", "bool", "string", "color"}


@dataclass
class Diagnostic:
    severity: str  # error | warning | info
    line: int
    column: int
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {"severity": self.severity, "line": self.line, "column": self.column, "message": self.message}


@dataclass
class Token:
    kind: str  # IDENT, NUMBER, STRING, OP, LPAREN, RPAREN, LBRACK, RBRACK, COMMA, QUESTION, COLON, NEWLINE, INDENT, DEDENT, EOF
    value: str
    line: int
    col: int


class PineSyntaxError(Exception):
    def __init__(self, message: str, line: int, col: int) -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.col = col


# --- AST Nodes ---

@dataclass
class NumberLit:
    value: float
    line: int
    col: int


@dataclass
class StringLit:
    value: str
    line: int
    col: int


@dataclass
class BoolLit:
    value: bool
    line: int
    col: int


@dataclass
class IdentNode:
    name: str
    line: int
    col: int


@dataclass
class IndexNode:
    target: Any
    offset: Any
    line: int
    col: int


@dataclass
class UnaryNode:
    op: str
    operand: Any
    line: int
    col: int


@dataclass
class BinaryNode:
    op: str
    left: Any
    right: Any
    line: int
    col: int


@dataclass
class TernaryNode:
    cond: Any
    true_expr: Any
    false_expr: Any
    line: int
    col: int


@dataclass
class CallArg:
    name: str | None
    value: Any
    line: int
    col: int


@dataclass
class CallNode:
    func_name: str
    args: list[CallArg]
    line: int
    col: int


@dataclass
class AssignStmt:
    name: str
    expr: Any
    is_var: bool
    is_reassign: bool
    line: int
    col: int


@dataclass
class ExprStmt:
    expr: Any
    line: int
    col: int


@dataclass
class IfStmt:
    branches: list[tuple[Any, list[Any]]]  # [(cond_or_None_for_else, stmts)]
    line: int
    col: int


@dataclass
class CompiledScript:
    pine_version: int
    script_type: str  # indicator | strategy
    title: str
    strategy_meta: dict[str, Any]
    inputs: list[dict[str, Any]]
    signal_outputs: list[str]
    statements: list[Any]
    diagnostics: list[Diagnostic] = field(default_factory=list)
    compiled_ok: bool = True


def _strip_comments_preserve_version(source: str) -> tuple[int, list[str], list[Diagnostic]]:
    diags: list[Diagnostic] = []
    pine_version = 5
    version_found = False
    out_lines: list[str] = []

    for idx, raw_line in enumerate(source.splitlines(), start=1):
        m = re.match(r"^\s*//@version\s*=\s*(\d+)", raw_line)
        if m:
            pine_version = int(m.group(1))
            version_found = True
            if pine_version not in {4, 5, 6}:
                diags.append(Diagnostic("error", idx, 1, f"Unsupported Pine Script version //@version={pine_version}. Supported: 4, 5, 6."))
            out_lines.append("")
            continue

        # Strip // comments outside string literals
        in_str: str | None = None
        escaped = False
        cut = len(raw_line)
        for ci, ch in enumerate(raw_line):
            if escaped:
                escaped = False
                continue
            if ch == "\\" and in_str is not None:
                escaped = True
                continue
            if ch in {'"', "'"}:
                if in_str is None:
                    in_str = ch
                elif in_str == ch:
                    in_str = None
            elif ch == "/" and in_str is None and ci + 1 < len(raw_line) and raw_line[ci + 1] == "/":
                cut = ci
                break
        out_lines.append(raw_line[:cut].rstrip())

    if not version_found:
        diags.append(Diagnostic("warning", 1, 1, "No //@version=4/5/6 header found; defaulting to Pine v5."))
    return pine_version, out_lines, diags


def tokenize_pine(lines: list[str]) -> list[Token]:
    tokens: list[Token] = []
    indent_stack = [0]
    paren_depth = 0

    for line_no, line in enumerate(lines, start=1):
        if not line.strip():
            continue

        # Measure leading spaces (4 spaces or 1 tab = 4)
        expanded = line.replace("\t", "    ")
        stripped = expanded.lstrip(" ")
        indent = len(expanded) - len(stripped)

        if paren_depth == 0:
            if indent > indent_stack[-1]:
                indent_stack.append(indent)
                tokens.append(Token("INDENT", "", line_no, 1))
            elif indent < indent_stack[-1]:
                while indent < indent_stack[-1]:
                    indent_stack.pop()
                    tokens.append(Token("DEDENT", "", line_no, 1))
                if indent != indent_stack[-1]:
                    raise PineSyntaxError("Inconsistent indentation", line_no, 1)

        i = len(line) - len(line.lstrip(" \t"))
        n = len(line)
        while i < n:
            ch = line[i]
            col = i + 1
            if ch in " \t\r":
                i += 1
                continue
            if ch in {'"', "'"}:
                quote = ch
                i += 1
                buf = []
                closed = False
                while i < n:
                    c2 = line[i]
                    if c2 == "\\" and i + 1 < n:
                        buf.append(line[i + 1])
                        i += 2
                        continue
                    if c2 == quote:
                        closed = True
                        i += 1
                        break
                    buf.append(c2)
                    i += 1
                if not closed:
                    raise PineSyntaxError("Unterminated string literal", line_no, col)
                tokens.append(Token("STRING", "".join(buf), line_no, col))
                continue

            if ch.isdigit() or (ch == "." and i + 1 < n and line[i + 1].isdigit()):
                j = i
                has_dot = False
                while j < n and (line[j].isdigit() or (line[j] == "." and not has_dot)):
                    if line[j] == ".":
                        has_dot = True
                    j += 1
                tokens.append(Token("NUMBER", line[i:j], line_no, col))
                i = j
                continue

            if ch.isalpha() or ch == "_":
                j = i
                while j < n and (line[j].isalnum() or line[j] in {"_", "."}):
                    if line[j] == "." and (j + 1 >= n or not (line[j + 1].isalpha() or line[j + 1] == "_")):
                        break
                    j += 1
                word = line[i:j]
                tokens.append(Token("IDENT", word, line_no, col))
                i = j
                continue

            two = line[i : i + 2]
            if two in {":=", "==", "!=", "<=", ">=", "=>"}:
                tokens.append(Token("OP", two, line_no, col))
                i += 2
                continue

            if ch in "+-*/%<>=":
                tokens.append(Token("OP", ch, line_no, col))
                i += 1
                continue
            if ch == "(":
                paren_depth += 1
                tokens.append(Token("LPAREN", ch, line_no, col))
                i += 1
                continue
            if ch == ")":
                paren_depth = max(0, paren_depth - 1)
                tokens.append(Token("RPAREN", ch, line_no, col))
                i += 1
                continue
            if ch == "[":
                paren_depth += 1
                tokens.append(Token("LBRACK", ch, line_no, col))
                i += 1
                continue
            if ch == "]":
                paren_depth = max(0, paren_depth - 1)
                tokens.append(Token("RBRACK", ch, line_no, col))
                i += 1
                continue
            if ch == ",":
                tokens.append(Token("COMMA", ch, line_no, col))
                i += 1
                continue
            if ch == "?":
                tokens.append(Token("QUESTION", ch, line_no, col))
                i += 1
                continue
            if ch == ":":
                tokens.append(Token("COLON", ch, line_no, col))
                i += 1
                continue

            raise PineSyntaxError(f"Unexpected character '{ch}'", line_no, col)

        if paren_depth == 0:
            tokens.append(Token("NEWLINE", "", line_no, n + 1))

    while len(indent_stack) > 1:
        indent_stack.pop()
        tokens.append(Token("DEDENT", "", len(lines) + 1, 1))
    tokens.append(Token("EOF", "", len(lines) + 1, 1))
    return tokens


class PineParser:
    def __init__(self, tokens: list[Token]) -> None:
        self.tokens = tokens
        self.pos = 0

    def peek(self, offset: int = 0) -> Token:
        idx = self.pos + offset
        if idx >= len(self.tokens):
            return self.tokens[-1]
        return self.tokens[idx]

    def advance(self) -> Token:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def expect(self, kind: str, value: str | None = None) -> Token:
        tok = self.peek()
        if tok.kind != kind or (value is not None and tok.value != value):
            raise PineSyntaxError(
                f"Expected {value or kind}, found '{tok.value or tok.kind}'",
                tok.line,
                tok.col,
            )
        return self.advance()

    def skip_newlines(self) -> None:
        while self.peek().kind == "NEWLINE":
            self.advance()

    def parse_program(self) -> list[Any]:
        stmts: list[Any] = []
        self.skip_newlines()
        while self.peek().kind != "EOF":
            stmts.append(self.parse_stmt())
            self.skip_newlines()
        return stmts

    def parse_block(self) -> list[Any]:
        self.skip_newlines()
        self.expect("INDENT")
        stmts: list[Any] = []
        self.skip_newlines()
        while self.peek().kind not in {"DEDENT", "EOF"}:
            stmts.append(self.parse_stmt())
            self.skip_newlines()
        if self.peek().kind == "DEDENT":
            self.advance()
        return stmts

    def parse_stmt(self) -> Any:
        tok = self.peek()
        if tok.kind == "IDENT" and tok.value in {"for", "while", "switch"}:
            raise PineSyntaxError(
                f"Unsupported control construct '{tok.value}' in safe Pine compatibility subset",
                tok.line,
                tok.col,
            )

        if tok.kind == "IDENT" and tok.value == "if":
            self.advance()
            cond = self.parse_expr()
            self.expect("NEWLINE")
            body = self.parse_block()
            branches: list[tuple[Any, list[Any]]] = [(cond, body)]
            while True:
                self.skip_newlines()
                if self.peek().kind == "IDENT" and self.peek().value == "else":
                    self.advance()
                    if self.peek().kind == "IDENT" and self.peek().value == "if":
                        self.advance()
                        c2 = self.parse_expr()
                        self.expect("NEWLINE")
                        b2 = self.parse_block()
                        branches.append((c2, b2))
                    else:
                        self.expect("NEWLINE")
                        b_else = self.parse_block()
                        branches.append((None, b_else))
                        break
                else:
                    break
            return IfStmt(branches=branches, line=tok.line, col=tok.col)

        # Check variable declaration / assignment: [var] [type] ident (= | :=) expr
        saved = self.pos
        is_var = False
        if self.peek().kind == "IDENT" and self.peek().value == "var":
            is_var = True
            self.advance()
        if self.peek().kind == "IDENT" and self.peek().value in TYPE_KEYWORDS and self.peek(1).kind == "IDENT":
            self.advance()
        if self.peek().kind == "IDENT" and self.peek(1).kind == "OP" and self.peek(1).value in {"=", ":="}:
            ident_tok = self.advance()
            op_tok = self.advance()
            expr = self.parse_expr()
            if self.peek().kind == "NEWLINE":
                self.advance()
            return AssignStmt(
                name=ident_tok.value,
                expr=expr,
                is_var=is_var,
                is_reassign=(op_tok.value == ":="),
                line=ident_tok.line,
                col=ident_tok.col,
            )
        self.pos = saved

        expr = self.parse_expr()
        if self.peek().kind == "NEWLINE":
            self.advance()
        return ExprStmt(expr=expr, line=tok.line, col=tok.col)

    def parse_expr(self) -> Any:
        return self.parse_ternary()

    def parse_ternary(self) -> Any:
        cond = self.parse_or()
        if self.peek().kind == "QUESTION":
            q = self.advance()
            t_expr = self.parse_expr()
            self.expect("COLON")
            f_expr = self.parse_expr()
            return TernaryNode(cond=cond, true_expr=t_expr, false_expr=f_expr, line=q.line, col=q.col)
        return cond

    def parse_or(self) -> Any:
        left = self.parse_and()
        while self.peek().kind == "IDENT" and self.peek().value == "or":
            op = self.advance()
            right = self.parse_and()
            left = BinaryNode("or", left, right, op.line, op.col)
        return left

    def parse_and(self) -> Any:
        left = self.parse_not()
        while self.peek().kind == "IDENT" and self.peek().value == "and":
            op = self.advance()
            right = self.parse_not()
            left = BinaryNode("and", left, right, op.line, op.col)
        return left

    def parse_not(self) -> Any:
        if self.peek().kind == "IDENT" and self.peek().value == "not":
            op = self.advance()
            return UnaryNode("not", self.parse_not(), op.line, op.col)
        return self.parse_cmp()

    def parse_cmp(self) -> Any:
        left = self.parse_add()
        while self.peek().kind == "OP" and self.peek().value in {"==", "!=", "<", "<=", ">", ">="}:
            op = self.advance()
            right = self.parse_add()
            left = BinaryNode(op.value, left, right, op.line, op.col)
        return left

    def parse_add(self) -> Any:
        left = self.parse_mul()
        while self.peek().kind == "OP" and self.peek().value in {"+", "-"}:
            op = self.advance()
            right = self.parse_mul()
            left = BinaryNode(op.value, left, right, op.line, op.col)
        return left

    def parse_mul(self) -> Any:
        left = self.parse_unary()
        while self.peek().kind == "OP" and self.peek().value in {"*", "/", "%"}:
            op = self.advance()
            right = self.parse_unary()
            left = BinaryNode(op.value, left, right, op.line, op.col)
        return left

    def parse_unary(self) -> Any:
        if self.peek().kind == "OP" and self.peek().value in {"+", "-"}:
            op = self.advance()
            return UnaryNode(op.value, self.parse_unary(), op.line, op.col)
        return self.parse_postfix()

    def parse_postfix(self) -> Any:
        node = self.parse_primary()
        while True:
            if self.peek().kind == "LBRACK":
                lb = self.advance()
                offset = self.parse_expr()
                self.expect("RBRACK")
                node = IndexNode(target=node, offset=offset, line=lb.line, col=lb.col)
            else:
                break
        return node

    def parse_primary(self) -> Any:
        tok = self.peek()
        if tok.kind == "NUMBER":
            self.advance()
            return NumberLit(value=float(tok.value), line=tok.line, col=tok.col)
        if tok.kind == "STRING":
            self.advance()
            return StringLit(value=tok.value, line=tok.line, col=tok.col)
        if tok.kind == "LPAREN":
            self.advance()
            expr = self.parse_expr()
            self.expect("RPAREN")
            return expr
        if tok.kind == "IDENT":
            self.advance()
            if tok.value == "true":
                return BoolLit(True, tok.line, tok.col)
            if tok.value == "false":
                return BoolLit(False, tok.line, tok.col)
            if self.peek().kind == "LPAREN":
                self.advance()
                args: list[CallArg] = []
                while self.peek().kind != "RPAREN":
                    if self.peek().kind == "IDENT" and self.peek(1).kind == "OP" and self.peek(1).value == "=":
                        arg_name = self.advance().value
                        self.advance()  # =
                        arg_val = self.parse_expr()
                        args.append(CallArg(name=arg_name, value=arg_val, line=tok.line, col=tok.col))
                    else:
                        arg_val = self.parse_expr()
                        args.append(CallArg(name=None, value=arg_val, line=tok.line, col=tok.col))
                    if self.peek().kind == "COMMA":
                        self.advance()
                    else:
                        break
                self.expect("RPAREN")
                return CallNode(func_name=tok.value, args=args, line=tok.line, col=tok.col)
            return IdentNode(name=tok.value, line=tok.line, col=tok.col)

        raise PineSyntaxError(f"Unexpected token '{tok.value or tok.kind}'", tok.line, tok.col)


def _eval_const(node: Any) -> Any:
    if isinstance(node, (NumberLit, StringLit, BoolLit)):
        return node.value
    if isinstance(node, UnaryNode) and node.op == "-" and isinstance(node.operand, NumberLit):
        return -node.operand.value
    if isinstance(node, IdentNode):
        return node.name
    return None


def compile_pine_script(source_text: str) -> CompiledScript:
    """Parse, validate, and extract metadata/diagnostics for a Pine Script v4/v5/v6 string."""
    if len(source_text) > 65536:
        return CompiledScript(
            pine_version=5,
            script_type="indicator",
            title="Oversized Script",
            strategy_meta={},
            inputs=[],
            signal_outputs=[],
            statements=[],
            diagnostics=[Diagnostic("error", 1, 1, "Script exceeds maximum allowed size (64 KB).")],
            compiled_ok=False,
        )

    pine_version, lines, diags = _strip_comments_preserve_version(source_text)
    try:
        tokens = tokenize_pine(lines)
        parser = PineParser(tokens)
        stmts = parser.parse_program()
    except PineSyntaxError as exc:
        diags.append(Diagnostic("error", exc.line, exc.col, exc.message))
        return CompiledScript(
            pine_version=pine_version,
            script_type="indicator",
            title="Syntax Error",
            strategy_meta={},
            inputs=[],
            signal_outputs=[],
            statements=[],
            diagnostics=diags,
            compiled_ok=False,
        )

    script_type = "indicator"
    title = "Custom Pine Script"
    strategy_meta: dict[str, Any] = {
        "initial_capital": 100000.0,
        "default_qty_value": 1.0,
        "default_qty_type": "strategy.fixed",
        "commission_value": 0.0,
        "slippage": 0,
        "pyramiding": 0,
        "process_orders_on_close": False,
    }
    inputs: list[dict[str, Any]] = []
    signal_outputs: list[str] = []
    defined_vars: set[str] = set()
    has_decl = False

    def _walk(node: Any) -> None:
        nonlocal script_type, title, has_decl
        if isinstance(node, AssignStmt):
            defined_vars.add(node.name)
            _walk(node.expr)
            # Extract input(...) or input.int(...) declarations
            if isinstance(node.expr, CallNode) and node.expr.func_name in COMPATIBILITY_MATRIX["inputs"]:
                defval = _eval_const(node.expr.args[0].value) if node.expr.args else None
                inp_title = node.name
                for a in node.expr.args:
                    if a.name in {"title", "defval"}:
                        val = _eval_const(a.value)
                        if a.name == "title" and isinstance(val, str):
                            inp_title = val
                        elif a.name == "defval":
                            defval = val
                inputs.append(
                    {
                        "name": node.name,
                        "title": inp_title,
                        "type": node.expr.func_name,
                        "default": defval,
                    }
                )
        elif isinstance(node, ExprStmt):
            _walk(node.expr)
        elif isinstance(node, IfStmt):
            for cond, body in node.branches:
                if cond is not None:
                    _walk(cond)
                for b in body:
                    _walk(b)
        elif isinstance(node, BinaryNode):
            _walk(node.left)
            _walk(node.right)
        elif isinstance(node, UnaryNode):
            _walk(node.operand)
        elif isinstance(node, TernaryNode):
            _walk(node.cond)
            _walk(node.true_expr)
            _walk(node.false_expr)
        elif isinstance(node, IndexNode):
            _walk(node.target)
            _walk(node.offset)
            off_val = _eval_const(node.offset)
            if isinstance(off_val, (int, float)) and off_val < 0:
                diags.append(
                    Diagnostic("error", node.line, node.col, f"Negative look-ahead series index [{off_val}] is forbidden.")
                )
        elif isinstance(node, CallNode):
            fn = node.func_name
            if fn not in SUPPORTED_FUNCS:
                diags.append(
                    Diagnostic(
                        "error",
                        node.line,
                        node.col,
                        f"Unsupported Pine function '{fn}()'. See compatibility matrix for supported functions.",
                    )
                )
            if fn in {"indicator", "study"}:
                has_decl = True
                script_type = "indicator"
                if node.args:
                    t = _eval_const(node.args[0].value)
                    if isinstance(t, str):
                        title = t
                for a in node.args:
                    if a.name == "title":
                        t = _eval_const(a.value)
                        if isinstance(t, str):
                            title = t
            elif fn == "strategy":
                has_decl = True
                script_type = "strategy"
                if node.args:
                    t = _eval_const(node.args[0].value)
                    if isinstance(t, str):
                        title = t
                for a in node.args:
                    if a.name == "title":
                        t = _eval_const(a.value)
                        if isinstance(t, str):
                            title = t
                    elif a.name in strategy_meta:
                        v = _eval_const(a.value)
                        if v is not None:
                            strategy_meta[a.name] = v
            elif fn in {"plotshape", "plotchar", "alertcondition"}:
                sig_name = f"{fn}_{node.line}"
                for a in node.args:
                    if a.name == "title":
                        tv = _eval_const(a.value)
                        if isinstance(tv, str):
                            sig_name = tv
                if sig_name not in signal_outputs:
                    signal_outputs.append(sig_name)
            elif fn == "plot":
                p_name = f"plot_{node.line}"
                for a in node.args:
                    if a.name == "title":
                        tv = _eval_const(a.value)
                        if isinstance(tv, str):
                            p_name = tv
                if p_name not in signal_outputs:
                    signal_outputs.append(p_name)

            for a in node.args:
                _walk(a.value)
        elif isinstance(node, IdentNode):
            if node.name not in SUPPORTED_BUILTINS and node.name not in defined_vars:
                diags.append(
                    Diagnostic(
                        "error",
                        node.line,
                        node.col,
                        f"Unknown or unsupported identifier '{node.name}'.",
                    )
                )

    for s in stmts:
        _walk(s)

    if not has_decl:
        diags.append(
            Diagnostic("warning", 1, 1, "No indicator(), study(), or strategy() declaration found; treating as indicator().")
        )

    # Include defined boolean/numeric vars as selectable signal candidates for indicator() mapping
    for v in sorted(defined_vars):
        if v not in signal_outputs:
            signal_outputs.append(v)

    compiled_ok = not any(d.severity == "error" for d in diags)
    return CompiledScript(
        pine_version=pine_version,
        script_type=script_type,
        title=title,
        strategy_meta=strategy_meta,
        inputs=inputs,
        signal_outputs=signal_outputs,
        statements=stmts,
        diagnostics=diags,
        compiled_ok=compiled_ok,
    )
