"""
Live Signal Engine (Section 19).

Maintains separate 1m and 5m live candle series for NIFTY, selected CE, and selected PE.
Aggregates live 5m candles strictly from confirmed 1m candles, confirming 5m only when all 5 minutes close.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.config import IST, STRATEGY_VERSION, UNDERLYING_KEY
from app.data_pipeline.aggregator import is_regular_session_minute, normalize_to_5m_bucket_start
from app.db.models import LiveCandle, OpenPosition, Signal
from app.indicators.rsi import IncrementalWilderRSI
from app.live.execution_engine import ExecutionEngine
from app.logging_config import get_logger
from app.strategy.rsi_strategy import evaluate_entry, evaluate_exit

logger = get_logger(__name__)


class LiveInstrumentSeries:
    def __init__(self, instrument_key: str, trading_symbol: str) -> None:
        self.instrument_key = instrument_key
        self.trading_symbol = trading_symbol
        self.candles_1m: list[dict[str, Any]] = []
        self.candles_5m: list[dict[str, Any]] = []
        self.rsi_1m = IncrementalWilderRSI(14)
        self.rsi_5m = IncrementalWilderRSI(14)
        self.prev_rsi_1m: float | None = None
        self.prev_rsi_5m: float | None = None
        self._seen_1m_epochs: set[int] = set()
        self._seen_5m_epochs: set[int] = set()
        self._5m_buckets: dict[tuple[str, int], dict[int, dict[str, Any]]] = defaultdict(dict)

    def add_confirmed_1m_candle(self, candle: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """
        Ingest a confirmed 1m candle.
        Returns (confirmed_1m_with_rsi, newly_completed_5m_with_rsi_or_None).
        """
        ts = datetime.fromisoformat(candle["timestamp"]).astimezone(IST)
        epoch = int(ts.replace(second=0, microsecond=0).timestamp())
        if epoch in self._seen_1m_epochs:
            return None, None  # Duplicate candle prevention
        self._seen_1m_epochs.add(epoch)

        self.prev_rsi_1m = self.rsi_1m.current_rsi
        curr_rsi_1m = self.rsi_1m.update(float(candle["close"]))
        c1 = {
            **candle,
            "epoch_sec": epoch,
            "trading_date": ts.date().isoformat(),
            "rsi": curr_rsi_1m,
            "prev_rsi": self.prev_rsi_1m,
        }
        self.candles_1m.append(c1)

        completed_5m: dict[str, Any] | None = None
        if is_regular_session_minute(ts):
            bucket_dt = normalize_to_5m_bucket_start(ts)
            bucket_epoch = int(bucket_dt.timestamp())
            t_date = ts.date().isoformat()
            slot_map = self._5m_buckets[(t_date, bucket_epoch)]
            slot_map[epoch] = c1
            # Confirm 5m ONLY when all 5 1-minute slots in the bucket are present
            expected = {bucket_epoch + i * 60 for i in range(5)}
            if expected.issubset(slot_map.keys()) and bucket_epoch not in self._seen_5m_epochs:
                self._seen_5m_epochs.add(bucket_epoch)
                ordered = [slot_map[k] for k in sorted(expected)]
                close_5m = float(ordered[-1]["close"])
                self.prev_rsi_5m = self.rsi_5m.current_rsi
                curr_rsi_5m = self.rsi_5m.update(close_5m)
                valid_ois = [float(x["oi"]) for x in ordered if x.get("oi") is not None]
                completed_5m = {
                    "instrument_key": self.instrument_key,
                    "trading_symbol": self.trading_symbol,
                    "timestamp": bucket_dt.isoformat(),
                    "epoch_sec": bucket_epoch,
                    "trading_date": t_date,
                    "open": float(ordered[0]["open"]),
                    "high": max(float(x["high"]) for x in ordered),
                    "low": min(float(x["low"]) for x in ordered),
                    "close": close_5m,
                    "volume": sum(float(x.get("volume") or 0.0) for x in ordered),
                    "oi": valid_ois[-1] if valid_ois else None,
                    "is_complete": True,
                    "rsi": curr_rsi_5m,
                    "prev_rsi": self.prev_rsi_5m,
                }
                self.candles_5m.append(completed_5m)

        return c1, completed_5m


class LiveSignalEngine:
    def __init__(self, execution_engine: ExecutionEngine) -> None:
        self.execution_engine = execution_engine
        self.series_by_key: dict[str, LiveInstrumentSeries] = {}

    def get_or_create_series(self, instrument_key: str, trading_symbol: str) -> LiveInstrumentSeries:
        if instrument_key not in self.series_by_key:
            self.series_by_key[instrument_key] = LiveInstrumentSeries(instrument_key, trading_symbol)
        return self.series_by_key[instrument_key]

    def reset_series(self) -> None:
        """Clear in-memory candle/RSI state before starting a new replay session."""
        self.series_by_key.clear()

    def seed_instrument_history(self, candles: list[dict[str, Any]]) -> None:
        """Warm 1m and derived 5m Wilder RSI from chronological historical candles."""
        if not candles:
            return
        ordered = sorted(
            candles,
            key=lambda candle: int(
                candle.get("epoch_sec")
                or datetime.fromisoformat(candle["timestamp"]).timestamp()
            ),
        )
        first = ordered[0]
        series = self.get_or_create_series(first["instrument_key"], first["trading_symbol"])
        for candle in ordered:
            series.add_confirmed_1m_candle(candle)

    def _persist_live_candle(self, db: Session, timeframe: str, c: dict[str, Any]) -> None:
        row = {
            "instrument_key": c["instrument_key"],
            "trading_symbol": c["trading_symbol"],
            "timeframe": timeframe,
            "trading_date": c["trading_date"],
            "timestamp": c["timestamp"],
            "epoch_sec": c["epoch_sec"],
            "open": c["open"],
            "high": c["high"],
            "low": c["low"],
            "close": c["close"],
            "volume": c.get("volume", 0.0),
            "oi": c.get("oi"),
            "is_complete": c.get("is_complete", True),
            "rsi_14": c.get("rsi"),
        }
        dialect = db.bind.dialect.name if db.bind is not None else "sqlite"
        if dialect == "postgresql":
            db.execute(pg_insert(LiveCandle).values([row]).on_conflict_do_nothing(index_elements=["instrument_key", "timeframe", "timestamp"]))
        else:
            db.execute(sqlite_insert(LiveCandle).values([row]).on_conflict_do_nothing(index_elements=["instrument_key", "timeframe", "timestamp"]))

    def _record_signal(
        self,
        db: Session,
        contract: dict[str, Any],
        timeframe: str,
        candle: dict[str, Any],
        opp_rsi: float | None,
        decision: str,
        explanation: str,
    ) -> str | None:
        existing = db.scalar(
            select(Signal)
            .where(Signal.instrument_key == contract["instrument_key"])
            .where(Signal.timeframe == timeframe)
            .where(Signal.candle_timestamp == candle["timestamp"])
            .where(Signal.decision == decision)
        )
        if existing is not None:
            return None  # Duplicate signal prevented

        sig_id = f"SIG_{uuid.uuid4().hex[:10].upper()}"
        db.add(
            Signal(
                signal_id=sig_id,
                strategy_version=STRATEGY_VERSION,
                instrument_key=contract["instrument_key"],
                trading_symbol=contract["trading_symbol"],
                expiry=contract["expiry"],
                strike_price=float(contract["strike_price"]),
                option_type=contract["option_type"],
                timeframe=timeframe,
                candle_timestamp=candle["timestamp"],
                prev_rsi=candle.get("prev_rsi"),
                curr_rsi=candle.get("rsi"),
                candle_open=candle["open"],
                candle_close=candle["close"],
                opposite_rsi=opp_rsi,
                decision=decision,
                decision_explanation=explanation,
            )
        )
        db.flush()
        return sig_id

    def process_confirmed_minute_bar_bundle(
        self,
        db: Session,
        active_timeframe: str,
        nifty_candle: dict[str, Any],
        ce_contract: dict[str, Any] | None,
        ce_candle: dict[str, Any] | None,
        pe_contract: dict[str, Any] | None,
        pe_candle: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """
        Process a synchronized confirmed 1m bar across NIFTY, CE, and PE.
        Maintains both 1m and 5m live RSI series independently, and executes signals on `active_timeframe`.
        """
        events: list[dict[str, Any]] = []

        nifty_s = self.get_or_create_series(UNDERLYING_KEY, "NIFTY 50")
        n1, n5 = nifty_s.add_confirmed_1m_candle(nifty_candle)
        if n1:
            self._persist_live_candle(db, "1m", n1)
        if n5:
            self._persist_live_candle(db, "5m", n5)

        ce1 = ce5 = pe1 = pe5 = None
        if ce_contract and ce_candle:
            ce_s = self.get_or_create_series(ce_contract["instrument_key"], ce_contract["trading_symbol"])
            ce1, ce5 = ce_s.add_confirmed_1m_candle(ce_candle)
            if ce1:
                self._persist_live_candle(db, "1m", ce1)
            if ce5:
                self._persist_live_candle(db, "5m", ce5)

        if pe_contract and pe_candle:
            pe_s = self.get_or_create_series(pe_contract["instrument_key"], pe_contract["trading_symbol"])
            pe1, pe5 = pe_s.add_confirmed_1m_candle(pe_candle)
            if pe1:
                self._persist_live_candle(db, "1m", pe1)
            if pe5:
                self._persist_live_candle(db, "5m", pe5)

        # Update open positions LTP/RSI
        for pos in db.scalars(select(OpenPosition)).all():
            if ce_contract and pos.instrument_key == ce_contract["instrument_key"] and ce1:
                pos.current_ltp = ce1["close"]
                pos.current_rsi = ce5["rsi"] if (pos.timeframe == "5m" and ce5) else ce1["rsi"]
                pos.unrealized_pnl = round((pos.current_ltp - pos.entry_price) * pos.quantity, 2)
            elif pe_contract and pos.instrument_key == pe_contract["instrument_key"] and pe1:
                pos.current_ltp = pe1["close"]
                pos.current_rsi = pe5["rsi"] if (pos.timeframe == "5m" and pe5) else pe1["rsi"]
                pos.unrealized_pnl = round((pos.current_ltp - pos.entry_price) * pos.quantity, 2)

        # Evaluate symmetric CE/PE execution against the synchronized NIFTY
        # spot RSI. Both option legs may enter; the opposite leg is a filter.
        eval_pairs: list[
            tuple[
                str,
                dict[str, Any] | None,
                dict[str, Any] | None,
                dict[str, Any] | None,
                dict[str, Any] | None,
            ]
        ] = []
        if active_timeframe == "1m" and (ce1 is not None or pe1 is not None):
            eval_pairs.append(("1m", ce_contract, ce1, pe_contract, pe1))
        elif active_timeframe == "5m" and (ce5 is not None or pe5 is not None):
            eval_pairs.append(("5m", ce_contract, ce5, pe_contract, pe5))

        for tf, ce_meta, ce_bar, pe_meta, pe_bar in eval_pairs:
            nifty_bar = n1 if tf == "1m" else n5
            nifty_prev_rsi = nifty_bar.get("prev_rsi") if nifty_bar else None
            nifty_curr_rsi = nifty_bar.get("rsi") if nifty_bar else None

            # Exits are evaluated independently on each held option leg. The
            # opposite option and NIFTY RSI filters never block an exit.
            for leg_meta, leg_bar in ((ce_meta, ce_bar), (pe_meta, pe_bar)):
                if not leg_meta or not leg_bar:
                    continue
                open_pos = db.scalar(
                    select(OpenPosition).where(OpenPosition.instrument_key == leg_meta["instrument_key"])
                )
                if open_pos is None:
                    continue
                ex = evaluate_exit(
                    leg_bar.get("prev_rsi"),
                    leg_bar.get("rsi"),
                    is_candle_complete=True,
                )
                if ex.condition_met:
                    sig_id = self._record_signal(db, leg_meta, tf, leg_bar, None, "EXIT", ex.reason)
                    if sig_id:
                        res = self.execution_engine.close_position(
                            db,
                            trade_id=open_pos.trade_id,
                            exit_signal_timestamp=leg_bar["timestamp"],
                            exit_reference_price=leg_bar["close"],
                            exit_rsi=leg_bar.get("rsi"),
                            exit_reason=ex.reason,
                            signal_id=sig_id,
                        )
                        events.append({"type": "EXIT", "timeframe": tf, "signal_id": sig_id, "result": res})

            # A new CE or PE entry requires the same-timestamp opposite RSI and
            # NIFTY spot RSI recovery. Missing/stale observations are blocked
            # and recorded, rather than silently dropping a potential signal.
            for leg_meta, leg_bar, opposite_bar in (
                (ce_meta, ce_bar, pe_bar),
                (pe_meta, pe_bar, ce_bar),
            ):
                if not leg_meta or not leg_bar:
                    continue
                existing_pos = db.scalar(
                    select(OpenPosition).where(OpenPosition.instrument_key == leg_meta["instrument_key"])
                )
                if existing_pos is not None:
                    continue

                opposite_rsi = (
                    opposite_bar.get("rsi")
                    if opposite_bar is not None
                    and opposite_bar.get("epoch_sec") == leg_bar.get("epoch_sec")
                    else None
                )
                ent = evaluate_entry(
                    prev_rsi=leg_bar.get("prev_rsi"),
                    curr_rsi=leg_bar.get("rsi"),
                    candle_open=leg_bar["open"],
                    candle_close=leg_bar["close"],
                    opposite_rsi=opposite_rsi,
                    is_candle_complete=True,
                    nifty_prev_rsi=nifty_prev_rsi,
                    nifty_curr_rsi=nifty_curr_rsi,
                    require_nifty_rsi=True,
                )
                if ent.condition_met and ent.allowed:
                    sig_id = self._record_signal(db, leg_meta, tf, leg_bar, opposite_rsi, "ENTRY", ent.reason)
                    if sig_id:
                        res = self.execution_engine.submit_entry_order(
                            db,
                            signal_id=sig_id,
                            instrument_key=leg_meta["instrument_key"],
                            trading_symbol=leg_meta["trading_symbol"],
                            option_type=leg_meta["option_type"],
                            strike_price=float(leg_meta["strike_price"]),
                            expiry=leg_meta["expiry"],
                            timeframe=tf,
                            signal_candle_timestamp=leg_bar["timestamp"],
                            signal_candle_close=leg_bar["close"],
                            entry_rsi=float(leg_bar["rsi"]),
                        )
                        events.append({"type": "ENTRY", "timeframe": tf, "signal_id": sig_id, "result": res})
                elif ent.cross_up_30 and not ent.allowed:
                    sig_id = self._record_signal(db, leg_meta, tf, leg_bar, opposite_rsi, "BLOCKED", ent.reason)
                    if sig_id:
                        events.append({"type": "BLOCKED", "timeframe": tf, "signal_id": sig_id, "reason": ent.reason})

        db.commit()
        return {"events": events, "nifty_1m": n1, "ce_1m": ce1, "pe_1m": pe1}
