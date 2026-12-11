"""Live Runtime Coordinator: manages WebSocket clients, Upstox/Replay live stream, Option Chain, and Strike Selection."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import WebSocket
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.brokers.paper import PaperBrokerAdapter
from app.brokers.upstox import UpstoxBrokerAdapter
from app.config import UNDERLYING_KEY, get_settings
from app.db.models import HistoricalCandle, IndicatorSetting, OpenPosition, StrategyConfiguration
from app.db.session import get_session_factory
from app.indicators.chartprime import compute_chartprime_high_volume_boxes
from app.indicators.luxalgo import compute_luxalgo_sr_with_breaks
from app.live.execution_engine import ExecutionEngine
from app.live.signal_engine import LiveSignalEngine
from app.live.strike_selector import SelectedContract, select_best_contract
from app.logging_config import get_logger

logger = get_logger(__name__)


class WebSocketManager:
    def __init__(self) -> None:
        self.connections: list[WebSocket] = []

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.connections.append(ws)

    def disconnect(self, ws: WebSocket) -> None:
        if ws in self.connections:
            self.connections.remove(ws)

    async def broadcast(self, payload: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for ws in list(self.connections):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


class LivePlatformRuntime:
    def __init__(self) -> None:
        self.ws_manager = WebSocketManager()
        self.paper_broker = PaperBrokerAdapter()
        self.execution_engine = ExecutionEngine(broker=self.paper_broker)
        self.signal_engine = LiveSignalEngine(execution_engine=self.execution_engine)
        self.selected_ce: SelectedContract | None = None
        self.selected_pe: SelectedContract | None = None
        self.latest_option_chain: list[dict[str, Any]] = []
        self.active_expiry: str = ""
        self.stream_running: bool = False
        self.stream_mode: str = "idle"  # idle | upstox | replay
        self._task: asyncio.Task[None] | None = None

    def get_active_broker(self, db: Session):
        cfg = db.scalar(select(StrategyConfiguration).where(StrategyConfiguration.name == "default"))
        settings = get_settings()
        if cfg and not cfg.paper_trading and cfg.live_trading_enabled and settings.upstox_access_token:
            return UpstoxBrokerAdapter(access_token=settings.upstox_access_token)
        return self.paper_broker

    def refresh_option_chain_from_db(self, db: Session, trade_date: str | None = None) -> list[dict[str, Any]]:
        """Populate option chain view from latest imported historical session or Upstox live chain."""
        settings = get_settings()
        cfg = db.scalar(select(StrategyConfiguration).where(StrategyConfiguration.name == "default"))
        if cfg and settings.upstox_access_token and self.stream_mode == "upstox":
            try:
                upstox = UpstoxBrokerAdapter(access_token=settings.upstox_access_token)
                expiries = sorted(
                    {
                        c["expiry"]
                        for c in upstox.fetch_active_option_contracts(UNDERLYING_KEY)
                        if c.get("expiry")
                    }
                )
                if expiries:
                    self.active_expiry = expiries[0]
                    raw_chain = upstox.fetch_option_chain(UNDERLYING_KEY, self.active_expiry)
                    rows = []
                    for item in raw_chain:
                        strike = item.get("strike_price")
                        ce = item.get("call_options") or {}
                        pe = item.get("put_options") or {}
                        ce_mkt = ce.get("market_data") or {}
                        pe_mkt = pe.get("market_data") or {}
                        rows.append(
                            {
                                "strike_price": strike,
                                "expiry": self.active_expiry,
                                "ce_instrument_key": ce.get("instrument_key"),
                                "ce_ltp": ce_mkt.get("ltp"),
                                "ce_volume": ce_mkt.get("volume"),
                                "ce_oi": ce_mkt.get("oi"),
                                "ce_change_oi": (ce_mkt.get("oi") - ce_mkt.get("prev_oi")) if ce_mkt.get("oi") is not None and ce_mkt.get("prev_oi") is not None else None,
                                "pe_instrument_key": pe.get("instrument_key"),
                                "pe_ltp": pe_mkt.get("ltp"),
                                "pe_volume": pe_mkt.get("volume"),
                                "pe_oi": pe_mkt.get("oi"),
                                "pe_change_oi": (pe_mkt.get("oi") - pe_mkt.get("prev_oi")) if pe_mkt.get("oi") is not None and pe_mkt.get("prev_oi") is not None else None,
                            }
                        )
                    self.latest_option_chain = rows
                    return rows
            except Exception as exc:
                logger.warning("Failed fetching live Upstox option chain", extra={"context": {"err": str(exc)}})

        # Fallback: build option chain snapshot from latest available historical trading date in DB
        target_date = trade_date or db.scalar(select(HistoricalCandle.trading_date).order_by(HistoricalCandle.trading_date.desc()).limit(1))
        if not target_date:
            self.latest_option_chain = []
            return []

        opt_rows = db.execute(
            select(
                HistoricalCandle.strike_price,
                HistoricalCandle.option_type,
                HistoricalCandle.expiry,
                HistoricalCandle.instrument_key,
                HistoricalCandle.trading_symbol,
                HistoricalCandle.close,
                HistoricalCandle.volume,
                HistoricalCandle.oi,
                HistoricalCandle.lot_size,
            )
            .where(HistoricalCandle.trading_date == target_date)
            .where(HistoricalCandle.option_type.in_(["CE", "PE"]))
            .order_by(HistoricalCandle.epoch_sec.desc())
        ).all()

        by_strike: dict[float, dict[str, Any]] = {}
        seen_keys: set[str] = set()
        for r in opt_rows:
            ikey = r[3]
            if ikey in seen_keys:
                continue
            seen_keys.add(ikey)
            strike = float(r[0])
            opt = r[1]
            self.active_expiry = r[2] or self.active_expiry
            entry = by_strike.setdefault(
                strike,
                {
                    "strike_price": strike,
                    "expiry": r[2],
                    "ce_instrument_key": None,
                    "ce_trading_symbol": None,
                    "ce_ltp": None,
                    "ce_volume": None,
                    "ce_oi": None,
                    "ce_change_oi": None,
                    "pe_instrument_key": None,
                    "pe_trading_symbol": None,
                    "pe_ltp": None,
                    "pe_volume": None,
                    "pe_oi": None,
                    "pe_change_oi": None,
                    "lot_size": r[8] or 75,
                },
            )
            if opt == "CE":
                entry["ce_instrument_key"] = ikey
                entry["ce_trading_symbol"] = r[4]
                entry["ce_ltp"] = r[5]
                entry["ce_volume"] = r[6]
                entry["ce_oi"] = r[7]
            elif opt == "PE":
                entry["pe_instrument_key"] = ikey
                entry["pe_trading_symbol"] = r[4]
                entry["pe_ltp"] = r[5]
                entry["pe_volume"] = r[6]
                entry["pe_oi"] = r[7]

        chain = [by_strike[k] for k in sorted(by_strike.keys())]
        self.latest_option_chain = chain
        self.evaluate_strike_selection(db, chain)
        return chain

    def evaluate_strike_selection(self, db: Session, chain: list[dict[str, Any]]) -> None:
        cfg = db.scalar(select(StrategyConfiguration).where(StrategyConfiguration.name == "default"))
        min_p = cfg.min_acceptable_premium if cfg else 130.0
        pref_p = cfg.preferred_replacement_premium if cfg else 135.0
        open_positions = db.scalars(select(OpenPosition)).all()
        ce_open = any(p.option_type == "CE" for p in open_positions)
        pe_open = any(p.option_type == "PE" for p in open_positions)

        ce_candidates = [
            {
                "instrument_key": row["ce_instrument_key"],
                "trading_symbol": row.get("ce_trading_symbol") or row["ce_instrument_key"],
                "strike_price": row["strike_price"],
                "option_type": "CE",
                "expiry": row["expiry"],
                "lot_size": row.get("lot_size", 75),
                "ltp": row["ce_ltp"],
            }
            for row in chain
            if row.get("ce_instrument_key") and row.get("ce_ltp") is not None
        ]
        pe_candidates = [
            {
                "instrument_key": row["pe_instrument_key"],
                "trading_symbol": row.get("pe_trading_symbol") or row["pe_instrument_key"],
                "strike_price": row["strike_price"],
                "option_type": "PE",
                "expiry": row["expiry"],
                "lot_size": row.get("lot_size", 75),
                "ltp": row["pe_ltp"],
            }
            for row in chain
            if row.get("pe_instrument_key") and row.get("pe_ltp") is not None
        ]

        self.selected_ce, _ = select_best_contract(
            ce_candidates, "CE", self.selected_ce, ce_open, min_p, pref_p
        )
        self.selected_pe, _ = select_best_contract(
            pe_candidates, "PE", self.selected_pe, pe_open, min_p, pref_p
        )

    def get_dashboard_snapshot(self, db: Session, timeframe: str = "1m") -> dict[str, Any]:
        if not self.latest_option_chain:
            self.refresh_option_chain_from_db(db)

        nifty_s = self.signal_engine.series_by_key.get(UNDERLYING_KEY)
        ce_s = self.signal_engine.series_by_key.get(self.selected_ce.instrument_key) if self.selected_ce else None
        pe_s = self.signal_engine.series_by_key.get(self.selected_pe.instrument_key) if self.selected_pe else None

        ind_cfg = db.scalar(select(IndicatorSetting).where(IndicatorSetting.name == "default"))

        def _extract_candles(series) -> list[dict[str, Any]]:
            if not series:
                return []
            return series.candles_1m if timeframe == "1m" else series.candles_5m

        def _overlays_for(candles: list[dict[str, Any]]) -> dict[str, Any]:
            if not candles:
                return {"chartprime": {"boxes": [], "markers": [], "events": []}, "luxalgo": {"resistance_segments": [], "support_segments": [], "markers": [], "events": []}}
            return {
                "chartprime": compute_chartprime_high_volume_boxes(
                    candles,
                    lookback_period=ind_cfg.chartprime_lookback if ind_cfg else 20,
                    vol_len=ind_cfg.chartprime_vol_len if ind_cfg else 2,
                    box_width_mult=ind_cfg.chartprime_box_width if ind_cfg else 1.0,
                ),
                "luxalgo": compute_luxalgo_sr_with_breaks(
                    candles,
                    left_bars=ind_cfg.luxalgo_left_bars if ind_cfg else 15,
                    right_bars=ind_cfg.luxalgo_right_bars if ind_cfg else 15,
                    volume_thresh=ind_cfg.luxalgo_volume_thresh if ind_cfg else 20.0,
                    show_breaks=ind_cfg.luxalgo_show_breaks if ind_cfg else True,
                ),
            }

        nifty_c = _extract_candles(nifty_s)
        ce_c = _extract_candles(ce_s)
        pe_c = _extract_candles(pe_s)

        return {
            "timeframe": timeframe,
            "stream_running": self.stream_running,
            "stream_mode": self.stream_mode,
            "nifty": {
                "instrument_key": UNDERLYING_KEY,
                "trading_symbol": "NIFTY 50",
                "candles": nifty_c,
                "overlays": _overlays_for(nifty_c),
            },
            "selected_ce": {
                **(self.selected_ce.__dict__ if self.selected_ce else {}),
                "candles": ce_c,
                "overlays": _overlays_for(ce_c),
            }
            if self.selected_ce
            else None,
            "selected_pe": {
                **(self.selected_pe.__dict__ if self.selected_pe else {}),
                "candles": pe_c,
                "overlays": _overlays_for(pe_c),
            }
            if self.selected_pe
            else None,
        }

    async def start_replay_stream(self, trade_date: str, speed_ms: int = 150) -> None:
        """Stream real imported 1m candles for `trade_date` into the live signal engine for paper testing."""
        await self.stop_stream()
        self.signal_engine.reset_series()
        self.stream_running = True
        self.stream_mode = "replay"

        async def _runner() -> None:
            factory = get_session_factory()
            try:
                with factory() as db:
                    self.refresh_option_chain_from_db(db, trade_date=trade_date)
                    if not self.selected_ce or not self.selected_pe:
                        self.stream_running = False
                        self.stream_mode = "idle"
                        return

                    def _to_dict(row: HistoricalCandle | None) -> dict[str, Any] | None:
                        if row is None:
                            return None
                        return {
                            "instrument_key": row.instrument_key,
                            "trading_symbol": row.trading_symbol,
                            "timestamp": row.timestamp,
                            "open": row.open,
                            "high": row.high,
                            "low": row.low,
                            "close": row.close,
                            "volume": row.volume,
                            "oi": row.oi,
                        }

                    history_keys = [
                        UNDERLYING_KEY,
                        self.selected_ce.instrument_key,
                        self.selected_pe.instrument_key,
                    ]
                    history_rows = db.scalars(
                        select(HistoricalCandle)
                        .where(HistoricalCandle.instrument_key.in_(history_keys))
                        .where(HistoricalCandle.trading_date < trade_date)
                        .order_by(HistoricalCandle.instrument_key.asc(), HistoricalCandle.epoch_sec.asc())
                    ).all()
                    history_by_key: dict[str, list[dict[str, Any]]] = {}
                    for history_row in history_rows:
                        candle = _to_dict(history_row)
                        if candle is not None:
                            history_by_key.setdefault(history_row.instrument_key, []).append(candle)
                    for key, symbol in (
                        (UNDERLYING_KEY, "NIFTY 50"),
                        (self.selected_ce.instrument_key, self.selected_ce.trading_symbol),
                        (self.selected_pe.instrument_key, self.selected_pe.trading_symbol),
                    ):
                        self.signal_engine.seed_instrument_history(history_by_key.get(key, []))

                    spot_rows = db.scalars(
                        select(HistoricalCandle)
                        .where(HistoricalCandle.instrument_key == UNDERLYING_KEY)
                        .where(HistoricalCandle.trading_date == trade_date)
                        .order_by(HistoricalCandle.epoch_sec.asc())
                    ).all()
                    ce_rows = {
                        r.epoch_sec: r
                        for r in db.scalars(
                            select(HistoricalCandle)
                            .where(HistoricalCandle.instrument_key == self.selected_ce.instrument_key)
                            .where(HistoricalCandle.trading_date == trade_date)
                        ).all()
                    }
                    pe_rows = {
                        r.epoch_sec: r
                        for r in db.scalars(
                            select(HistoricalCandle)
                            .where(HistoricalCandle.instrument_key == self.selected_pe.instrument_key)
                            .where(HistoricalCandle.trading_date == trade_date)
                        ).all()
                    }

                    for sr in spot_rows:
                        if not self.stream_running:
                            break
                        cfg = db.scalar(select(StrategyConfiguration).where(StrategyConfiguration.name == "default"))
                        tf = cfg.timeframe if cfg else "1m"
                        c_row = ce_rows.get(sr.epoch_sec)
                        p_row = pe_rows.get(sr.epoch_sec)

                        ce_meta = {
                            "instrument_key": self.selected_ce.instrument_key,
                            "trading_symbol": self.selected_ce.trading_symbol,
                            "option_type": "CE",
                            "strike_price": self.selected_ce.strike_price,
                            "expiry": self.selected_ce.expiry,
                        }
                        pe_meta = {
                            "instrument_key": self.selected_pe.instrument_key,
                            "trading_symbol": self.selected_pe.trading_symbol,
                            "option_type": "PE",
                            "strike_price": self.selected_pe.strike_price,
                            "expiry": self.selected_pe.expiry,
                        }
                        self.signal_engine.process_confirmed_minute_bar_bundle(
                            db,
                            active_timeframe=tf,
                            nifty_candle=_to_dict(sr),  # type: ignore[arg-type]
                            ce_contract=ce_meta,
                            ce_candle=_to_dict(c_row),
                            pe_contract=pe_meta,
                            pe_candle=_to_dict(p_row),
                        )
                        await self.ws_manager.broadcast(
                            {"type": "live_update", "data": self.get_dashboard_snapshot(db, timeframe=tf)}
                        )
                        await asyncio.sleep(max(0.02, speed_ms / 1000.0))
            except asyncio.CancelledError:
                pass
            finally:
                self.stream_running = False
                self.stream_mode = "idle"

        self._task = asyncio.create_task(_runner())

    async def stop_stream(self) -> None:
        self.stream_running = False
        self.stream_mode = "idle"
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None


runtime = LivePlatformRuntime()
