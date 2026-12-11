"""Database engine, session factory, and transaction helpers."""
from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import STRATEGY_VERSION, get_settings
from app.db.base import Base
from app.db.models import IndicatorSetting, StrategyConfiguration, StrategyVersion

_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def _configure_sqlite_pragma(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA synchronous=NORMAL;")
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.execute("PRAGMA busy_timeout=30000;")
    cursor.close()


def get_engine(database_url: str | None = None) -> Engine:
    global _engine
    if database_url is not None:
        connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
        eng = create_engine(database_url, future=True, pool_pre_ping=True, connect_args=connect_args)
        if database_url.startswith("sqlite"):
            event.listen(eng, "connect", _configure_sqlite_pragma)
        return eng

    if _engine is None:
        settings = get_settings()
        url = settings.database_url
        connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
        _engine = create_engine(url, future=True, pool_pre_ping=True, connect_args=connect_args)
        if url.startswith("sqlite"):
            event.listen(_engine, "connect", _configure_sqlite_pragma)
    return _engine


def get_session_factory(engine: Engine | None = None) -> sessionmaker[Session]:
    global _SessionLocal
    if engine is not None:
        return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    if _SessionLocal is None:
        _SessionLocal = sessionmaker(bind=get_engine(), autoflush=False, autocommit=False, expire_on_commit=False)
    return _SessionLocal


def init_db(engine: Engine | None = None) -> None:
    target_engine = engine or get_engine()
    Base.metadata.create_all(bind=target_engine)
    factory = get_session_factory(target_engine)
    with factory() as db:
        _seed_defaults(db)


def _seed_defaults(db: Session) -> None:
    existing_ver = db.scalar(select(StrategyVersion).where(StrategyVersion.version_tag == STRATEGY_VERSION))
    if existing_ver is None:
        db.add(
            StrategyVersion(
                version_tag=STRATEGY_VERSION,
                description="NIFTY CE/PE options buying RSI(14) Wilder RMA strategy with NIFTY spot confirmation, opposite-leg filter, and next-bar-open backtest fills",
                rules_json={
                    "indicator": "RSI",
                    "period": 14,
                    "method": "wilder_rma",
                    "source": "close",
                    "five_minute_input": "complete_generated_intervals_only",
                    "entry": "option_prev_rsi <= 30 and option_curr_rsi > 30 and nifty_spot_prev_rsi <= 30 and nifty_spot_curr_rsi > 30 and close > open and opposite_option_rsi <= 60",
                    "exit": "option_prev_rsi < 60 and option_curr_rsi >= 60",
                    "execution_model": "next_candle_open_for_backtest; actual_broker_fill_for_live",
                },
            )
        )
    existing_cfg = db.scalar(select(StrategyConfiguration).where(StrategyConfiguration.name == "default"))
    if existing_cfg is None:
        settings = get_settings()
        db.add(
            StrategyConfiguration(
                name="default",
                strategy_version=STRATEGY_VERSION,
                paper_trading=settings.paper_trading,
                live_trading_enabled=settings.live_trading_enabled,
                master_kill_switch=settings.master_kill_switch,
                timeframe="1m",
                min_acceptable_premium=settings.min_acceptable_premium,
                preferred_replacement_premium=settings.preferred_replacement_premium,
                lot_size=settings.default_lot_size,
                lots_per_trade=settings.lots_per_trade,
                max_daily_capital=settings.max_daily_capital,
                max_capital_per_trade=settings.max_capital_per_trade,
                max_open_positions=settings.max_open_positions,
                max_daily_loss=settings.max_daily_loss,
            )
        )
    existing_ind = db.scalar(select(IndicatorSetting).where(IndicatorSetting.name == "default"))
    if existing_ind is None:
        db.add(
            IndicatorSetting(
                name="default",
                chartprime_lookback=20,
                chartprime_vol_len=2,
                chartprime_box_width=1.0,
                luxalgo_left_bars=15,
                luxalgo_right_bars=15,
                luxalgo_volume_thresh=20.0,
                luxalgo_show_breaks=True,
                toggles_json={
                    "live": {
                        "nifty": {"chartprime": True, "luxalgo": True},
                        "ce": {"chartprime": True, "luxalgo": True},
                        "pe": {"chartprime": True, "luxalgo": True},
                    },
                    "backtest": {
                        "nifty": {"chartprime": True, "luxalgo": True},
                        "ce": {"chartprime": True, "luxalgo": True},
                        "pe": {"chartprime": True, "luxalgo": True},
                    },
                },
            )
        )
    db.commit()


def get_db() -> Generator[Session, None, None]:
    db = get_session_factory()()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def transaction_scope(engine: Engine | None = None) -> Generator[Session, None, None]:
    db = get_session_factory(engine)()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
