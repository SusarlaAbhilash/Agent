"""SQLAlchemy 2.x ORM models covering all required platform tables."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.config import IST
from app.db.base import Base


def now_ist() -> datetime:
    return datetime.now(IST)


class Instrument(Base):
    __tablename__ = "instruments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument_key: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    trading_symbol: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    underlying: Mapped[str] = mapped_column(String(32), nullable=False, default="NIFTY 50")
    instrument_type: Mapped[str] = mapped_column(String(16), nullable=False)  # INDEX | CE | PE
    strike_price: Mapped[float | None] = mapped_column(Float, nullable=True, index=True)
    option_type: Mapped[str | None] = mapped_column(String(4), nullable=True, index=True)  # CE | PE
    expiry: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)  # YYYY-MM-DD
    expiry_type: Mapped[str | None] = mapped_column(String(16), nullable=True)  # weekly | monthly
    weekly_flag: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    lot_size: Mapped[int] = mapped_column(Integer, nullable=False, default=75)
    exchange_token: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_api: Mapped[str | None] = mapped_column(String(48), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist)


class HistoricalExpiry(Base):
    __tablename__ = "historical_expiries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    expiry_date: Mapped[str] = mapped_column(String(16), unique=True, nullable=False, index=True)
    expiry_type: Mapped[str] = mapped_column(String(16), nullable=False, default="weekly")
    underlying: Mapped[str] = mapped_column(String(32), nullable=False, default="NIFTY 50")
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="manifest")
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist)


class DailyAtmMapping(Base):
    __tablename__ = "daily_atm_mappings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    expiry: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    expiry_role: Mapped[str] = mapped_column(String(24), nullable=False, default="nearest")
    expiry_type: Mapped[str] = mapped_column(String(16), nullable=False, default="weekly")
    expiry_source: Mapped[str] = mapped_column(String(32), nullable=False, default="expired")
    spot_ref_timestamp: Mapped[str | None] = mapped_column(String(40), nullable=True)
    spot_ref_open: Mapped[float | None] = mapped_column(Float, nullable=True)
    strike_step: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    atm_strike: Mapped[float | None] = mapped_column(Float, nullable=True)
    strikes_csv: Mapped[str | None] = mapped_column(Text, nullable=True)
    days_to_expiry: Mapped[int | None] = mapped_column(Integer, nullable=True)
    contracts_expected: Mapped[int | None] = mapped_column(Integer, nullable=True)
    contracts_found: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="ok")

    __table_args__ = (
        UniqueConstraint("trade_date", "expiry", "expiry_role", name="uq_daily_atm_date_expiry_role"),
    )


class HistoricalCandle(Base):
    """Original 1-minute historical candles (source of truth; never overwritten by 5m aggregation)."""

    __tablename__ = "historical_candles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument_key: Mapped[str] = mapped_column(String(80), nullable=False)
    trading_symbol: Mapped[str] = mapped_column(String(80), nullable=False)
    instrument_type: Mapped[str] = mapped_column(String(16), nullable=False)  # INDEX | CE | PE
    strike_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    option_type: Mapped[str | None] = mapped_column(String(4), nullable=True)
    expiry: Mapped[str | None] = mapped_column(String(16), nullable=True)
    trading_date: Mapped[str] = mapped_column(String(16), nullable=False)
    timestamp: Mapped[str] = mapped_column(String(40), nullable=False)  # ISO-8601 IST candle start
    epoch_sec: Mapped[int] = mapped_column(Integer, nullable=False)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    volume: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    oi: Mapped[float | None] = mapped_column(Float, nullable=True)
    lot_size: Mapped[int] = mapped_column(Integer, nullable=False, default=75)
    source_version: Mapped[str] = mapped_column(String(64), nullable=False)
    import_job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    __table_args__ = (
        UniqueConstraint("instrument_key", "timestamp", name="uq_hist_1m_key_ts"),
        Index("ix_hist_1m_date_key_epoch", "trading_date", "instrument_key", "epoch_sec"),
        Index("ix_hist_1m_date_exp_strike", "trading_date", "expiry", "strike_price", "option_type"),
        Index("ix_hist_1m_key_epoch", "instrument_key", "epoch_sec"),
    )


class GeneratedFiveMinCandle(Base):
    """Automatically generated 5-minute candles derived strictly from 1-minute source candles."""

    __tablename__ = "candles_5m"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument_key: Mapped[str] = mapped_column(String(80), nullable=False)
    trading_symbol: Mapped[str] = mapped_column(String(80), nullable=False)
    instrument_type: Mapped[str] = mapped_column(String(16), nullable=False)
    strike_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    option_type: Mapped[str | None] = mapped_column(String(4), nullable=True)
    expiry: Mapped[str | None] = mapped_column(String(16), nullable=True)
    trading_date: Mapped[str] = mapped_column(String(16), nullable=False)
    timestamp: Mapped[str] = mapped_column(String(40), nullable=False)
    epoch_sec: Mapped[int] = mapped_column(Integer, nullable=False)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    volume: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    oi: Mapped[float | None] = mapped_column(Float, nullable=True)
    change_in_oi: Mapped[float | None] = mapped_column(Float, nullable=True)
    source_candle_count: Mapped[int] = mapped_column(Integer, nullable=False)
    is_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    incomplete_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_version: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregation_job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    __table_args__ = (
        UniqueConstraint("instrument_key", "timestamp", name="uq_5m_key_ts"),
        Index("ix_5m_date_key_epoch", "trading_date", "instrument_key", "epoch_sec"),
        Index("ix_5m_date_exp_strike", "trading_date", "expiry", "strike_price", "option_type"),
        Index("ix_5m_key_epoch", "instrument_key", "epoch_sec"),
    )


class LiveCandle(Base):
    __tablename__ = "live_candles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument_key: Mapped[str] = mapped_column(String(80), nullable=False)
    trading_symbol: Mapped[str] = mapped_column(String(80), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)  # 1m | 5m
    trading_date: Mapped[str] = mapped_column(String(16), nullable=False)
    timestamp: Mapped[str] = mapped_column(String(40), nullable=False)
    epoch_sec: Mapped[int] = mapped_column(Integer, nullable=False)
    open: Mapped[float] = mapped_column(Float, nullable=False)
    high: Mapped[float] = mapped_column(Float, nullable=False)
    low: Mapped[float] = mapped_column(Float, nullable=False)
    close: Mapped[float] = mapped_column(Float, nullable=False)
    volume: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    oi: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    rsi_14: Mapped[float | None] = mapped_column(Float, nullable=True)

    __table_args__ = (
        UniqueConstraint("instrument_key", "timeframe", "timestamp", name="uq_live_key_tf_ts"),
        Index("ix_live_key_tf_epoch", "instrument_key", "timeframe", "epoch_sec"),
    )


class RsiCache(Base):
    __tablename__ = "rsi_cache"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument_key: Mapped[str] = mapped_column(String(80), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)  # 1m | 5m
    timestamp: Mapped[str] = mapped_column(String(40), nullable=False)
    epoch_sec: Mapped[int] = mapped_column(Integer, nullable=False)
    rsi_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_gain: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    source_version: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        UniqueConstraint("instrument_key", "timeframe", "timestamp", "source_version", name="uq_rsi_cache_key"),
        Index("ix_rsi_cache_lookup", "instrument_key", "timeframe", "epoch_sec"),
    )


class StrategyVersion(Base):
    __tablename__ = "strategy_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version_tag: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    rules_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist)


class StrategyConfiguration(Base):
    __tablename__ = "strategy_configurations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, default="default")
    strategy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    paper_trading: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    live_trading_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    master_kill_switch: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False, default="1m")  # 1m | 5m
    min_acceptable_premium: Mapped[float] = mapped_column(Float, nullable=False, default=130.0)
    preferred_replacement_premium: Mapped[float] = mapped_column(Float, nullable=False, default=135.0)
    lot_size: Mapped[int] = mapped_column(Integer, nullable=False, default=75)
    lots_per_trade: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    max_daily_capital: Mapped[float] = mapped_column(Float, nullable=False, default=200000.0)
    max_capital_per_trade: Mapped[float] = mapped_column(Float, nullable=False, default=50000.0)
    max_open_positions: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    max_daily_loss: Mapped[float] = mapped_column(Float, nullable=False, default=15000.0)
    brokerage_per_order: Mapped[float] = mapped_column(Float, nullable=False, default=20.0)
    taxes_bps: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist, onupdate=now_ist)


class Signal(Base):
    __tablename__ = "signals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    signal_id: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    strategy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    instrument_key: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    trading_symbol: Mapped[str] = mapped_column(String(80), nullable=False)
    expiry: Mapped[str] = mapped_column(String(16), nullable=False)
    strike_price: Mapped[float] = mapped_column(Float, nullable=False)
    option_type: Mapped[str] = mapped_column(String(4), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    candle_timestamp: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    prev_rsi: Mapped[float | None] = mapped_column(Float, nullable=True)
    curr_rsi: Mapped[float | None] = mapped_column(Float, nullable=True)
    candle_open: Mapped[float] = mapped_column(Float, nullable=False)
    candle_close: Mapped[float] = mapped_column(Float, nullable=False)
    opposite_rsi: Mapped[float | None] = mapped_column(Float, nullable=True)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)  # ENTRY | EXIT | BLOCKED | HOLD
    decision_explanation: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist)

    __table_args__ = (
        UniqueConstraint("instrument_key", "timeframe", "candle_timestamp", "decision", name="uq_signal_dedup"),
    )


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    broker_order_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    trade_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    signal_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)  # PAPER | LIVE
    side: Mapped[str] = mapped_column(String(8), nullable=False)  # BUY | SELL
    instrument_key: Mapped[str] = mapped_column(String(80), nullable=False)
    trading_symbol: Mapped[str] = mapped_column(String(80), nullable=False)
    option_type: Mapped[str] = mapped_column(String(4), nullable=False)
    strike_price: Mapped[float] = mapped_column(Float, nullable=False)
    expiry: Mapped[str] = mapped_column(String(16), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    filled_quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING")
    signal_candle_timestamp: Mapped[str | None] = mapped_column(String(40), nullable=True)
    signal_candle_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    broker_ack_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fill_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    charges: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist)


class OrderEvent(Base):
    __tablename__ = "order_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(String(80), ForeignKey("orders.order_id"), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    filled_quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fill_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist)


class OpenPosition(Base):
    __tablename__ = "open_positions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_id: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)  # PAPER | LIVE
    instrument_key: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    trading_symbol: Mapped[str] = mapped_column(String(80), nullable=False)
    option_type: Mapped[str] = mapped_column(String(4), nullable=False)
    strike_price: Mapped[float] = mapped_column(Float, nullable=False)
    expiry: Mapped[str] = mapped_column(String(16), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_order_id: Mapped[str] = mapped_column(String(80), nullable=False)
    entry_signal_timestamp: Mapped[str] = mapped_column(String(40), nullable=False)
    entry_signal_close: Mapped[float] = mapped_column(Float, nullable=False)
    entry_price: Mapped[float] = mapped_column(Float, nullable=False)
    entry_rsi: Mapped[float] = mapped_column(Float, nullable=False)
    entry_charges: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    current_ltp: Mapped[float] = mapped_column(Float, nullable=False)
    current_rsi: Mapped[float | None] = mapped_column(Float, nullable=True)
    unrealized_pnl: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    exit_condition_status: Mapped[str] = mapped_column(String(128), nullable=False, default="Holding (RSI < 60)")
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist)


class ClosedTrade(Base):
    __tablename__ = "closed_trades"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_id: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    instrument_key: Mapped[str] = mapped_column(String(80), nullable=False)
    trading_symbol: Mapped[str] = mapped_column(String(80), nullable=False)
    option_type: Mapped[str] = mapped_column(String(4), nullable=False)
    strike_price: Mapped[float] = mapped_column(Float, nullable=False)
    expiry: Mapped[str] = mapped_column(String(16), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    entry_timestamp: Mapped[str] = mapped_column(String(40), nullable=False)
    exit_timestamp: Mapped[str] = mapped_column(String(40), nullable=False)
    entry_price: Mapped[float] = mapped_column(Float, nullable=False)
    exit_price: Mapped[float] = mapped_column(Float, nullable=False)
    entry_rsi: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_rsi: Mapped[float | None] = mapped_column(Float, nullable=True)
    gross_pnl: Mapped[float] = mapped_column(Float, nullable=False)
    charges: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    net_pnl: Mapped[float] = mapped_column(Float, nullable=False)
    exit_reason: Mapped[str] = mapped_column(Text, nullable=False)
    closed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist)


class BacktestRun(Base):
    __tablename__ = "backtest_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    strategy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    source_data_version: Mapped[str] = mapped_column(String(64), nullable=False)
    trade_date: Mapped[str] = mapped_column(String(16), nullable=False)
    expiry: Mapped[str] = mapped_column(String(16), nullable=False)
    timeframe_mode: Mapped[str] = mapped_column(String(16), nullable=False)  # 1m | 5m | both
    ce_strikes_json: Mapped[list[float]] = mapped_column(JSON, nullable=False)
    pe_strikes_json: Mapped[list[float]] = mapped_column(JSON, nullable=False)
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist)


class BacktestResult(Base):
    __tablename__ = "backtest_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), ForeignKey("backtest_runs.run_id"), nullable=False, index=True)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)  # 1m | 5m
    trade_number: Mapped[int] = mapped_column(Integer, nullable=False)
    trade_date: Mapped[str] = mapped_column(String(16), nullable=False)
    instrument_key: Mapped[str] = mapped_column(String(80), nullable=False)
    trading_symbol: Mapped[str] = mapped_column(String(80), nullable=False)
    option_type: Mapped[str] = mapped_column(String(4), nullable=False)
    strike_price: Mapped[float] = mapped_column(Float, nullable=False)
    expiry: Mapped[str] = mapped_column(String(16), nullable=False)
    entry_signal_timestamp: Mapped[str | None] = mapped_column(String(40), nullable=True)
    entry_signal_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    entry_timestamp: Mapped[str] = mapped_column(String(40), nullable=False)
    entry_price: Mapped[float] = mapped_column(Float, nullable=False)
    entry_rsi: Mapped[float] = mapped_column(Float, nullable=False)
    exit_signal_timestamp: Mapped[str | None] = mapped_column(String(40), nullable=True)
    exit_signal_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_timestamp: Mapped[str | None] = mapped_column(String(40), nullable=True)
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_rsi: Mapped[float | None] = mapped_column(Float, nullable=True)
    points: Mapped[float | None] = mapped_column(Float, nullable=True)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    gross_pnl: Mapped[float | None] = mapped_column(Float, nullable=True)
    charges: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    net_pnl: Mapped[float | None] = mapped_column(Float, nullable=True)
    entry_explanation: Mapped[str] = mapped_column(Text, nullable=False)
    exit_explanation: Mapped[str] = mapped_column(Text, nullable=False)
    unresolved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class DataImportJob(Base):
    __tablename__ = "data_import_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING")
    source_files_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    source_version: Mapped[str] = mapped_column(String(64), nullable=False)
    records_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_inserted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_duplicates: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_rejected: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_invalid: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    details_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AggregationJob(Base):
    __tablename__ = "aggregation_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    import_job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING")
    source_version: Mapped[str] = mapped_column(String(64), nullable=False)
    source_1m_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    generated_5m_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    complete_5m_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    incomplete_5m_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DataValidationReport(Base):
    __tablename__ = "data_validation_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    source_version: Mapped[str] = mapped_column(String(64), nullable=False)
    original_1m_candles: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    generated_5m_candles: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    complete_5m_candles: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    incomplete_5m_intervals: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejected_records: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicate_records: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    invalid_records: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    aggregation_status: Mapped[str] = mapped_column(String(16), nullable=False)  # PASS | FAIL
    rsi_validation_status: Mapped[str] = mapped_column(String(16), nullable=False)  # PASS | FAIL
    backtest_readiness_status: Mapped[str] = mapped_column(String(16), nullable=False)  # PASS | FAIL
    failures_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist)


class ApplicationSetting(Base):
    __tablename__ = "application_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    value_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist, onupdate=now_ist)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    category: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    level: Mapped[str] = mapped_column(String(16), nullable=False, default="INFO")
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist, index=True)


class ChartPrimeEvent(Base):
    __tablename__ = "chartprime_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument_key: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    confirm_timestamp: Mapped[str] = mapped_column(String(40), nullable=False)
    pivot_timestamp: Mapped[str | None] = mapped_column(String(40), nullable=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    level: Mapped[float | None] = mapped_column(Float, nullable=True)
    level_1: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume_delta: Mapped[float | None] = mapped_column(Float, nullable=True)
    box_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    details_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist)


class LuxAlgoEvent(Base):
    __tablename__ = "luxalgo_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    instrument_key: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    confirm_timestamp: Mapped[str] = mapped_column(String(40), nullable=False)
    pivot_timestamp: Mapped[str | None] = mapped_column(String(40), nullable=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    resistance: Mapped[float | None] = mapped_column(Float, nullable=True)
    support: Mapped[float | None] = mapped_column(Float, nullable=True)
    osc: Mapped[float | None] = mapped_column(Float, nullable=True)
    details_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist)


class IndicatorSetting(Base):
    __tablename__ = "indicator_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, default="default")
    chartprime_lookback: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    chartprime_vol_len: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    chartprime_box_width: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    luxalgo_left_bars: Mapped[int] = mapped_column(Integer, nullable=False, default=15)
    luxalgo_right_bars: Mapped[int] = mapped_column(Integer, nullable=False, default=15)
    luxalgo_volume_thresh: Mapped[float] = mapped_column(Float, nullable=False, default=20.0)
    luxalgo_show_breaks: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    toggles_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist, onupdate=now_ist)


class CustomPineScript(Base):
    __tablename__ = "custom_pine_scripts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    script_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    pine_version: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    script_type: Mapped[str] = mapped_column(String(24), nullable=False, default="strategy")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    latest_version_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist, onupdate=now_ist)


class CustomScriptVersion(Base):
    __tablename__ = "custom_script_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    script_id: Mapped[str] = mapped_column(String(64), ForeignKey("custom_pine_scripts.script_id"), nullable=False, index=True)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    pine_version: Mapped[int] = mapped_column(Integer, nullable=False)
    script_type: Mapped[str] = mapped_column(String(24), nullable=False)
    source_text: Mapped[str] = mapped_column(Text, nullable=False)
    parsed_inputs_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    signal_outputs_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    diagnostics_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    compiled_ok: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist)


class CustomScriptInput(Base):
    __tablename__ = "custom_script_inputs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    script_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    inputs_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist, onupdate=now_ist)


class CustomScriptRun(Base):
    __tablename__ = "custom_script_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    script_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    instrument_type: Mapped[str] = mapped_column(String(16), nullable=False)  # NIFTY | CE | PE
    instrument_key: Mapped[str] = mapped_column(String(80), nullable=False)
    trading_symbol: Mapped[str] = mapped_column(String(80), nullable=False)
    strike_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    expiry: Mapped[str | None] = mapped_column(String(16), nullable=True)
    start_date: Mapped[str] = mapped_column(String(16), nullable=False)
    end_date: Mapped[str] = mapped_column(String(16), nullable=False)
    timeframe_mode: Mapped[str] = mapped_column(String(16), nullable=False)  # 1m | 5m | both
    source_data_version: Mapped[str] = mapped_column(String(64), nullable=False)
    inputs_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    execution_settings_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    diagnostics_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_ist)


class CustomScriptDiagnostic(Base):
    __tablename__ = "custom_script_diagnostics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), ForeignKey("custom_script_runs.run_id"), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    column: Mapped[int | None] = mapped_column(Integer, nullable=True)
    message: Mapped[str] = mapped_column(Text, nullable=False)


class CustomScriptTrade(Base):
    __tablename__ = "custom_script_trades"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), ForeignKey("custom_script_runs.run_id"), nullable=False, index=True)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)
    trade_number: Mapped[int] = mapped_column(Integer, nullable=False)
    instrument_key: Mapped[str] = mapped_column(String(80), nullable=False)
    trading_symbol: Mapped[str] = mapped_column(String(80), nullable=False)
    option_type: Mapped[str] = mapped_column(String(16), nullable=False)
    strike_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    expiry: Mapped[str | None] = mapped_column(String(16), nullable=True)
    entry_date: Mapped[str] = mapped_column(String(16), nullable=False)
    entry_time: Mapped[str] = mapped_column(String(40), nullable=False)
    entry_signal_candle: Mapped[str] = mapped_column(String(40), nullable=False)
    entry_order_time: Mapped[str] = mapped_column(String(40), nullable=False)
    entry_fill_time: Mapped[str] = mapped_column(String(40), nullable=False)
    entry_price: Mapped[float] = mapped_column(Float, nullable=False)
    exit_date: Mapped[str | None] = mapped_column(String(16), nullable=True)
    exit_time: Mapped[str | None] = mapped_column(String(40), nullable=True)
    exit_signal_candle: Mapped[str | None] = mapped_column(String(40), nullable=True)
    exit_order_time: Mapped[str | None] = mapped_column(String(40), nullable=True)
    exit_fill_time: Mapped[str | None] = mapped_column(String(40), nullable=True)
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    points: Mapped[float | None] = mapped_column(Float, nullable=True)
    gross_pnl: Mapped[float | None] = mapped_column(Float, nullable=True)
    charges: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    net_pnl: Mapped[float | None] = mapped_column(Float, nullable=True)
    holding_bars: Mapped[int | None] = mapped_column(Integer, nullable=True)
    holding_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    entry_reason: Mapped[str] = mapped_column(Text, nullable=False)
    exit_reason: Mapped[str] = mapped_column(Text, nullable=False)
    unresolved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
