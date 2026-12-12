"""Transaction-safe Order, Position, Risk, Retry, and Broker Reconciliation Engine (Sections 4, 8, 20)."""
from __future__ import annotations

import math
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.brokers import BrokerAdapter, BrokerOrderRequest, BrokerOrderResponse
from app.config import IST
from app.db.models import (
    AuditLog,
    ClosedTrade,
    OpenPosition,
    Order,
    OrderEvent,
    StrategyConfiguration,
)
from app.logging_config import get_logger

logger = get_logger(__name__)


class ExecutionEngine:
    def __init__(self, broker: BrokerAdapter, max_retries: int = 3) -> None:
        self.broker = broker
        self.max_retries = max_retries

    def _get_config(self, db: Session) -> StrategyConfiguration:
        cfg = db.scalar(select(StrategyConfiguration).where(StrategyConfiguration.name == "default"))
        if cfg is None:
            raise RuntimeError("Default StrategyConfiguration missing")
        return cfg

    def _log_audit(self, db: Session, action: str, level: str, message: str, details: dict[str, Any] | None = None) -> None:
        db.add(AuditLog(category="execution", action=action, level=level, message=message, details_json=details))

    def _broker_mode_error(self, mode: str) -> str | None:
        expected_broker = {"PAPER": "paper", "LIVE": "upstox"}.get(mode.upper())
        active_broker = str(getattr(self.broker, "name", "")).lower()
        if expected_broker is None:
            return f"Unsupported execution mode: {mode}"
        if active_broker != expected_broker:
            return (
                f"{mode.upper()} mode requires the {expected_broker} broker adapter; "
                f"active broker is {active_broker or 'unknown'}"
            )
        return None

    def _place_with_retry(self, req: BrokerOrderRequest) -> BrokerOrderResponse:
        last_err: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                return self.broker.place_order(req)
            except (ConnectionError, TimeoutError) as exc:
                last_err = exc
                logger.warning("Transient order submission error, retrying", extra={"context": {"attempt": attempt, "err": str(exc)}})
        raise RuntimeError(f"Order submission failed after {self.max_retries} attempts: {last_err}")

    def validate_entry_risk(
        self,
        db: Session,
        cfg: StrategyConfiguration,
        instrument_key: str,
        option_type: str,
        expiry: str,
        quantity: int,
        reference_price: float,
    ) -> tuple[bool, str]:
        if cfg.master_kill_switch:
            return False, "Master kill switch is active"
        if not cfg.paper_trading and not cfg.live_trading_enabled:
            return False, "Live trading requires explicit enablement"
        mode = "PAPER" if cfg.paper_trading else "LIVE"
        broker_mode_error = self._broker_mode_error(mode)
        if broker_mode_error:
            return False, broker_mode_error
        if option_type not in {"CE", "PE"}:
            return False, f"Out-of-scope option type: {option_type}"
        if not expiry or not instrument_key:
            return False, "Unverified instrument key or expiry"
        if quantity <= 0:
            return False, "Invalid order quantity"
        if not math.isfinite(reference_price) or reference_price <= 0:
            return False, "Invalid reference price"

        open_positions = db.scalars(select(OpenPosition)).all()
        if any(p.instrument_key == instrument_key for p in open_positions):
            return False, f"Duplicate position prevented: already open in {instrument_key}"
        if len(open_positions) >= cfg.max_open_positions:
            return False, f"Max open positions ({cfg.max_open_positions}) reached"

        today_str = datetime.now(IST).date().isoformat()
        closed_today = db.scalars(
            select(ClosedTrade).where(ClosedTrade.entry_timestamp.startswith(today_str))
        ).all()

        trade_capital = quantity * reference_price
        if trade_capital > cfg.max_capital_per_trade:
            return False, f"Trade capital {trade_capital:.2f} exceeds max_capital_per_trade ({cfg.max_capital_per_trade:.2f})"

        # Daily capital is cumulative deployment for the trading day, not only
        # capital currently tied up in open positions. Closed trades still count.
        deployed_today = sum(p.quantity * p.entry_price for p in open_positions)
        deployed_today += sum(t.quantity * t.entry_price for t in closed_today)
        if (deployed_today + trade_capital) > cfg.max_daily_capital:
            return False, f"Daily capital limit ({cfg.max_daily_capital:.2f}) exceeded"

        realized_pnl = sum(t.net_pnl for t in closed_today)
        unrealized_pnl = sum(p.unrealized_pnl for p in open_positions)
        if (realized_pnl + unrealized_pnl) <= -abs(cfg.max_daily_loss):
            return False, f"Max daily loss ({cfg.max_daily_loss:.2f}) reached"

        return True, "Risk checks passed"

    def submit_entry_order(
        self,
        db: Session,
        signal_id: str,
        instrument_key: str,
        trading_symbol: str,
        option_type: str,
        strike_price: float,
        expiry: str,
        timeframe: str,
        signal_candle_timestamp: str,
        signal_candle_close: float,
        entry_rsi: float,
    ) -> dict[str, Any]:
        cfg = self._get_config(db)
        mode = "PAPER" if cfg.paper_trading else "LIVE"
        quantity = cfg.lot_size * cfg.lots_per_trade
        idempotency_key = f"ENTRY:{instrument_key}:{timeframe}:{signal_candle_timestamp}"

        # Duplicate order prevention via idempotency_key
        existing_order = db.scalar(select(Order).where(Order.idempotency_key == idempotency_key))
        if existing_order is not None:
            return {"status": "DUPLICATE_PREVENTED", "order_id": existing_order.order_id, "trade_id": existing_order.trade_id}

        ok, risk_reason = self.validate_entry_risk(
            db, cfg, instrument_key, option_type, expiry, quantity, signal_candle_close
        )
        if not ok:
            self._log_audit(db, "entry_blocked_risk", "WARNING", risk_reason, {"instrument_key": instrument_key})
            db.commit()
            return {"status": "BLOCKED_BY_RISK", "reason": risk_reason}

        trade_id = f"TRD_{uuid.uuid4().hex[:10].upper()}"
        order_id = f"ORD_{uuid.uuid4().hex[:10].upper()}"
        submitted_at = datetime.now(IST)

        order = Order(
            order_id=order_id,
            idempotency_key=idempotency_key,
            trade_id=trade_id,
            signal_id=signal_id,
            mode=mode,
            side="BUY",
            instrument_key=instrument_key,
            trading_symbol=trading_symbol,
            option_type=option_type,
            strike_price=strike_price,
            expiry=expiry,
            quantity=quantity,
            filled_quantity=0,
            status="SUBMITTED",
            signal_candle_timestamp=signal_candle_timestamp,
            signal_candle_close=signal_candle_close,
            submitted_at=submitted_at,
        )
        db.add(order)
        db.add(
            OrderEvent(
                order_id=order_id,
                event_type="SUBMITTED",
                status="SUBMITTED",
                filled_quantity=0,
                message=f"Submitted {mode} BUY {quantity} {trading_symbol}",
            )
        )
        db.flush()

        req = BrokerOrderRequest(
            idempotency_key=idempotency_key,
            trade_id=trade_id,
            instrument_key=instrument_key,
            trading_symbol=trading_symbol,
            option_type=option_type,
            strike_price=strike_price,
            expiry=expiry,
            side="BUY",
            quantity=quantity,
            reference_price=signal_candle_close,
        )
        resp = self._place_with_retry(req)

        order.broker_order_id = resp.broker_order_id
        order.status = resp.status
        order.filled_quantity = resp.filled_quantity
        order.fill_price = resp.fill_price
        order.charges = resp.charges
        order.broker_ack_at = resp.broker_ack_at
        order.executed_at = resp.executed_at
        order.rejection_reason = resp.rejection_reason

        db.add(
            OrderEvent(
                order_id=order_id,
                event_type=resp.status,
                status=resp.status,
                filled_quantity=resp.filled_quantity,
                fill_price=resp.fill_price,
                message=resp.rejection_reason or f"Broker status {resp.status}",
            )
        )

        if resp.status in {"FILLED", "PARTIAL"} and resp.filled_quantity > 0 and resp.fill_price is not None:
            pos = OpenPosition(
                trade_id=trade_id,
                mode=mode,
                instrument_key=instrument_key,
                trading_symbol=trading_symbol,
                option_type=option_type,
                strike_price=strike_price,
                expiry=expiry,
                timeframe=timeframe,
                quantity=resp.filled_quantity,
                entry_order_id=order_id,
                entry_signal_timestamp=signal_candle_timestamp,
                entry_signal_close=signal_candle_close,
                entry_price=resp.fill_price,
                entry_rsi=entry_rsi,
                entry_charges=resp.charges,
                current_ltp=resp.fill_price,
                current_rsi=entry_rsi,
                unrealized_pnl=0.0,
                exit_condition_status="Holding (RSI < 60)",
            )
            db.add(pos)
            self._log_audit(
                db,
                "position_opened",
                "INFO",
                f"Opened {mode} {trading_symbol} qty={resp.filled_quantity} fill={resp.fill_price:.2f} (signal_close={signal_candle_close:.2f})",
                {"trade_id": trade_id, "order_id": order_id, "status": resp.status},
            )
        else:
            self._log_audit(
                db,
                "entry_order_not_filled",
                "WARNING",
                f"Order {order_id} status={resp.status}: {resp.rejection_reason}",
                {"trade_id": trade_id, "order_id": order_id},
            )

        db.commit()
        return {
            "status": resp.status,
            "order_id": order_id,
            "broker_order_id": resp.broker_order_id,
            "trade_id": trade_id,
            "filled_quantity": resp.filled_quantity,
            "fill_price": resp.fill_price,
        }

    def close_position(
        self,
        db: Session,
        trade_id: str,
        exit_signal_timestamp: str,
        exit_reference_price: float,
        exit_rsi: float | None,
        exit_reason: str,
        signal_id: str | None = None,
    ) -> dict[str, Any]:
        pos = db.scalar(select(OpenPosition).where(OpenPosition.trade_id == trade_id))
        if pos is None:
            return {"status": "NOT_FOUND", "trade_id": trade_id}

        broker_mode_error = self._broker_mode_error(pos.mode)
        if broker_mode_error:
            self._log_audit(
                db,
                "exit_blocked_broker_mode",
                "ERROR",
                broker_mode_error,
                {"trade_id": trade_id, "instrument_key": pos.instrument_key},
            )
            db.commit()
            return {
                "status": "BLOCKED_BROKER_MODE_MISMATCH",
                "trade_id": trade_id,
                "reason": broker_mode_error,
            }

        idempotency_key = f"EXIT:{pos.trade_id}"
        existing_exit = db.scalar(select(Order).where(Order.idempotency_key == idempotency_key))
        if existing_exit is not None and existing_exit.status == "FILLED":
            return {"status": "DUPLICATE_PREVENTED", "trade_id": trade_id}

        order_id = f"ORD_{uuid.uuid4().hex[:10].upper()}"
        submitted_at = datetime.now(IST)
        order = Order(
            order_id=order_id,
            idempotency_key=idempotency_key,
            trade_id=pos.trade_id,
            signal_id=signal_id,
            mode=pos.mode,
            side="SELL",
            instrument_key=pos.instrument_key,
            trading_symbol=pos.trading_symbol,
            option_type=pos.option_type,
            strike_price=pos.strike_price,
            expiry=pos.expiry,
            quantity=pos.quantity,
            filled_quantity=0,
            status="SUBMITTED",
            signal_candle_timestamp=exit_signal_timestamp,
            signal_candle_close=exit_reference_price,
            submitted_at=submitted_at,
        )
        db.add(order)
        db.flush()

        req = BrokerOrderRequest(
            idempotency_key=idempotency_key,
            trade_id=pos.trade_id,
            instrument_key=pos.instrument_key,
            trading_symbol=pos.trading_symbol,
            option_type=pos.option_type,
            strike_price=pos.strike_price,
            expiry=pos.expiry,
            side="SELL",
            quantity=pos.quantity,
            reference_price=exit_reference_price,
        )
        resp = self._place_with_retry(req)
        order.broker_order_id = resp.broker_order_id
        order.status = resp.status
        order.filled_quantity = resp.filled_quantity
        order.fill_price = resp.fill_price
        order.charges = resp.charges
        order.broker_ack_at = resp.broker_ack_at
        order.executed_at = resp.executed_at
        order.rejection_reason = resp.rejection_reason

        db.add(
            OrderEvent(
                order_id=order_id,
                event_type=resp.status,
                status=resp.status,
                filled_quantity=resp.filled_quantity,
                fill_price=resp.fill_price,
                message=exit_reason,
            )
        )

        if resp.status == "FILLED" and resp.fill_price is not None:
            gross_pnl = (resp.fill_price - pos.entry_price) * pos.quantity
            total_charges = pos.entry_charges + resp.charges
            net_pnl = gross_pnl - total_charges
            closed = ClosedTrade(
                trade_id=pos.trade_id,
                mode=pos.mode,
                instrument_key=pos.instrument_key,
                trading_symbol=pos.trading_symbol,
                option_type=pos.option_type,
                strike_price=pos.strike_price,
                expiry=pos.expiry,
                timeframe=pos.timeframe,
                quantity=pos.quantity,
                entry_timestamp=pos.entry_signal_timestamp,
                exit_timestamp=exit_signal_timestamp,
                entry_price=pos.entry_price,
                exit_price=resp.fill_price,
                entry_rsi=pos.entry_rsi,
                exit_rsi=exit_rsi,
                gross_pnl=round(gross_pnl, 2),
                charges=round(total_charges, 2),
                net_pnl=round(net_pnl, 2),
                exit_reason=exit_reason,
            )
            db.add(closed)
            db.delete(pos)
            self._log_audit(
                db,
                "position_closed",
                "INFO",
                f"Closed {pos.trading_symbol} net_pnl={net_pnl:.2f} reason={exit_reason}",
                {"trade_id": pos.trade_id, "order_id": order_id},
            )
        elif resp.status == "PARTIAL" and resp.filled_quantity > 0:
            pos.quantity = max(0, pos.quantity - resp.filled_quantity)
            pos.exit_condition_status = f"Partial exit filled ({resp.filled_quantity}), remaining {pos.quantity}"

        db.commit()
        return {
            "status": resp.status,
            "order_id": order_id,
            "trade_id": pos.trade_id,
            "fill_price": resp.fill_price,
            "filled_quantity": resp.filled_quantity,
        }

    def reconcile_positions(self, db: Session) -> dict[str, Any]:
        """Compare DB OpenPosition records against BrokerAdapter.get_positions()."""
        db_positions = {p.instrument_key: p for p in db.scalars(select(OpenPosition)).all()}
        mode_mismatches = [
            {
                "instrument_key": key,
                "issue": self._broker_mode_error(position.mode),
                "db_mode": position.mode,
                "active_broker": str(getattr(self.broker, "name", "unknown")),
            }
            for key, position in db_positions.items()
            if self._broker_mode_error(position.mode)
        ]
        if mode_mismatches:
            return {
                "status": "BLOCKED_BROKER_MODE_MISMATCH",
                "db_open_count": len(db_positions),
                "broker_open_count": None,
                "discrepancies": mode_mismatches,
            }

        broker_positions = {p["instrument_key"]: p for p in self.broker.get_positions() if int(p.get("quantity", 0)) != 0}
        discrepancies: list[dict[str, Any]] = []

        for key, db_pos in db_positions.items():
            b_pos = broker_positions.get(key)
            if b_pos is None:
                discrepancies.append({"instrument_key": key, "issue": "Open in DB but absent at broker", "db_qty": db_pos.quantity, "broker_qty": 0})
            elif int(b_pos.get("quantity", 0)) != db_pos.quantity:
                discrepancies.append({"instrument_key": key, "issue": "Quantity mismatch", "db_qty": db_pos.quantity, "broker_qty": b_pos.get("quantity")})

        for key, b_pos in broker_positions.items():
            if key not in db_positions:
                discrepancies.append({"instrument_key": key, "issue": "Open at broker but absent in DB", "db_qty": 0, "broker_qty": b_pos.get("quantity")})

        return {
            "status": "MATCHED" if not discrepancies else "MISMATCH",
            "db_open_count": len(db_positions),
            "broker_open_count": len(broker_positions),
            "discrepancies": discrepancies,
        }
