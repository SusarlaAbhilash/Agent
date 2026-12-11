"""Broker Execution, Strike Selector, Reconciliation, and Live Signal Engine Tests (Section 23)."""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.brokers.paper import PaperBrokerAdapter
from app.config import IST, STRATEGY_VERSION
from app.db.base import Base
from app.db.models import ClosedTrade, OpenPosition, Order, StrategyConfiguration
from app.live.execution_engine import ExecutionEngine
from app.indicators.rsi import calculate_wilder_rsi
from app.live.signal_engine import LiveSignalEngine
from app.live.strike_selector import select_best_contract


def _setup_db():
    eng = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(eng)
    Session = sessionmaker(bind=eng)
    with Session() as db:
        db.add(StrategyConfiguration(name="default", strategy_version=STRATEGY_VERSION))
        db.commit()
    return Session


def test_strike_selector_rules():
    candidates = [
        {"instrument_key": "CE_1", "trading_symbol": "NIFTY 25800 CE", "strike_price": 25800, "option_type": "CE", "expiry": "2025-12-02", "lot_size": 75, "ltp": 122.0},
        {"instrument_key": "CE_2", "trading_symbol": "NIFTY 25750 CE", "strike_price": 25750, "option_type": "CE", "expiry": "2025-12-02", "lot_size": 75, "ltp": 141.0},
        {"instrument_key": "CE_3", "trading_symbol": "NIFTY 25700 CE", "strike_price": 25700, "option_type": "CE", "expiry": "2025-12-02", "lot_size": 75, "ltp": 175.0},
    ]

    # Initial selection picks lowest >= 135 (141.0)
    sel, _ = select_best_contract(candidates, "CE", None, has_open_position=False)
    assert sel is not None and sel.instrument_key == "CE_2"

    # If current contract drops to 122 AND position is OPEN, NEVER switch
    dropped = [
        {**candidates[1], "ltp": 122.0},
        candidates[2],
    ]
    locked, _ = select_best_contract(dropped, "CE", sel, has_open_position=True)
    assert locked is not None and locked.instrument_key == "CE_2"

    # When position is closed (flat) and premium < 130, switch to >= 135 (CE_3 at 175)
    switched, _ = select_best_contract(dropped, "CE", sel, has_open_position=False)
    assert switched is not None and switched.instrument_key == "CE_3"


def test_broker_fills_rejections_retries_reconciliation_and_dedup():
    Session = _setup_db()
    broker = PaperBrokerAdapter()
    engine = ExecutionEngine(broker=broker, max_retries=3)

    with Session() as db:
        # 1. Transient error retries automatically and succeeds
        broker.next_order_behavior = "transient_error"
        res = engine.submit_entry_order(
            db, "SIG1", "CE_KEY", "NIFTY 25800 CE", "CE", 25800.0, "2025-12-02", "1m",
            "2025-11-26T09:35:00+05:30", 140.0, 32.0
        )
        assert res["status"] == "FILLED"
        assert engine.reconcile_positions(db)["status"] == "MATCHED"

        # 2. Duplicate entry signal on same candle timestamp is prevented
        dup = engine.submit_entry_order(
            db, "SIG1", "CE_KEY", "NIFTY 25800 CE", "CE", 25800.0, "2025-12-02", "1m",
            "2025-11-26T09:35:00+05:30", 140.0, 32.0
        )
        assert dup["status"] == "DUPLICATE_PREVENTED"

        # 3. Manual close settles position cleanly
        close_res = engine.close_position(db, res["trade_id"], "2025-11-26T09:45:00+05:30", 155.0, 62.0, "Manual close")
        assert close_res["status"] == "FILLED"
        assert db.scalar(select(OpenPosition)) is None
        closed = db.scalar(select(ClosedTrade))
        assert closed is not None and closed.gross_pnl == (155.0 - 140.0) * 75

        # 4. Rejected order does not open position
        broker.next_order_behavior = "reject"
        rej = engine.submit_entry_order(
            db, "SIG2", "PE_KEY", "NIFTY 25800 PE", "PE", 25800.0, "2025-12-02", "1m",
            "2025-11-26T09:46:00+05:30", 145.0, 31.0
        )
        assert rej["status"] == "REJECTED"
        assert db.scalar(select(OpenPosition)) is None

        # 5. Partial fill opens position with filled quantity only
        broker.next_order_behavior = "partial_fill"
        broker.partial_fill_ratio = 0.5
        part = engine.submit_entry_order(
            db, "SIG3", "PE_KEY", "NIFTY 25800 PE", "PE", 25800.0, "2025-12-02", "1m",
            "2025-11-26T09:47:00+05:30", 145.0, 31.0
        )
        assert part["status"] == "PARTIAL"
        pos = db.scalar(select(OpenPosition))
        assert pos is not None and pos.quantity == 37

        # 6. Kill switch blocks new entries
        cfg = db.scalar(select(StrategyConfiguration).where(StrategyConfiguration.name == "default"))
        assert cfg is not None
        cfg.master_kill_switch = True
        db.commit()
        blocked = engine.submit_entry_order(
            db, "SIG4", "CE_KEY2", "NIFTY 25900 CE", "CE", 25900.0, "2025-12-02", "1m",
            "2025-11-26T09:48:00+05:30", 145.0, 31.0
        )
        assert blocked["status"] == "BLOCKED_BY_RISK"


def test_live_signal_engine_dedup_and_5m_confirmation():
    Session = _setup_db()
    broker = PaperBrokerAdapter()
    exec_eng = ExecutionEngine(broker=broker)
    sig_eng = LiveSignalEngine(execution_engine=exec_eng)

    ce_meta = {"instrument_key": "CE_1", "trading_symbol": "NIFTY 25800 CE", "option_type": "CE", "strike_price": 25800.0, "expiry": "2025-12-02"}
    pe_meta = {"instrument_key": "PE_1", "trading_symbol": "NIFTY 25800 PE", "option_type": "PE", "strike_price": 25800.0, "expiry": "2025-12-02"}

    start = datetime(2025, 11, 26, 9, 15, tzinfo=IST)
    with Session() as db:
        for i in range(5):
            ts = (start + timedelta(minutes=i)).isoformat()
            sig_eng.process_confirmed_minute_bar_bundle(
                db,
                active_timeframe="5m",
                nifty_candle={"instrument_key": "NSE_INDEX|Nifty 50", "trading_symbol": "NIFTY 50", "timestamp": ts, "open": 25800, "high": 25810, "low": 25795, "close": 25805, "volume": 0},
                ce_contract=ce_meta,
                ce_candle={"instrument_key": "CE_1", "trading_symbol": "NIFTY 25800 CE", "timestamp": ts, "open": 140, "high": 142, "low": 139, "close": 141, "volume": 100},
                pe_contract=pe_meta,
                pe_candle={"instrument_key": "PE_1", "trading_symbol": "NIFTY 25800 PE", "timestamp": ts, "open": 140, "high": 142, "low": 139, "close": 141, "volume": 100},
            )
            if i < 4:
                assert len(sig_eng.series_by_key["CE_1"].candles_5m) == 0
            else:
                assert len(sig_eng.series_by_key["CE_1"].candles_5m) == 1

            # Duplicate 1m bar ignored
            dup_out = sig_eng.process_confirmed_minute_bar_bundle(
                db,
                active_timeframe="5m",
                nifty_candle={"instrument_key": "NSE_INDEX|Nifty 50", "trading_symbol": "NIFTY 50", "timestamp": ts, "open": 25800, "high": 25810, "low": 25795, "close": 25805, "volume": 0},
                ce_contract=ce_meta,
                ce_candle={"instrument_key": "CE_1", "trading_symbol": "NIFTY 25800 CE", "timestamp": ts, "open": 140, "high": 142, "low": 139, "close": 141, "volume": 100},
                pe_contract=pe_meta,
                pe_candle={"instrument_key": "PE_1", "trading_symbol": "NIFTY 25800 PE", "timestamp": ts, "open": 140, "high": 142, "low": 139, "close": 141, "volume": 100},
            )
            assert dup_out["ce_1m"] is None



def test_live_engine_can_enter_both_ce_and_pe_when_spot_and_opposite_filters_pass():
    Session = _setup_db()
    broker = PaperBrokerAdapter()
    execution = ExecutionEngine(broker=broker)
    signal_engine = LiveSignalEngine(execution_engine=execution)

    ce_meta = {
        "instrument_key": "CE_LIVE",
        "trading_symbol": "NIFTY 25800 CE",
        "option_type": "CE",
        "strike_price": 25800.0,
        "expiry": "2025-12-02",
    }
    pe_meta = {
        "instrument_key": "PE_LIVE",
        "trading_symbol": "NIFTY 25800 PE",
        "option_type": "PE",
        "strike_price": 25800.0,
        "expiry": "2025-12-02",
    }
    start = datetime(2025, 11, 26, 9, 15, tzinfo=IST)

    with Session() as db:
        latest = None
        for index in range(16):
            timestamp = (start + timedelta(minutes=index)).isoformat()
            # 14 consecutive down moves seed RSI below 30; the next strong
            # green recovery candle crosses above 30 on all three synchronized series.
            close = 200.0 - (index * 2.0) if index < 15 else 197.0
            open_price = close - 5.0 if index == 15 else close
            candle = {
                "timestamp": timestamp,
                "open": open_price,
                "high": max(open_price, close) + 1.0,
                "low": min(open_price, close) - 1.0,
                "close": close,
                "volume": 1000.0,
            }
            latest = signal_engine.process_confirmed_minute_bar_bundle(
                db,
                active_timeframe="1m",
                nifty_candle={
                    **candle,
                    "instrument_key": "NSE_INDEX|Nifty 50",
                    "trading_symbol": "NIFTY 50",
                },
                ce_contract=ce_meta,
                ce_candle={**candle, "instrument_key": "CE_LIVE", "trading_symbol": "NIFTY 25800 CE"},
                pe_contract=pe_meta,
                pe_candle={**candle, "instrument_key": "PE_LIVE", "trading_symbol": "NIFTY 25800 PE"},
            )

        assert latest is not None
        entries = [event for event in latest["events"] if event["type"] == "ENTRY"]
        assert len(entries) == 2
        orders = db.scalars(select(Order)).all()
        assert {order.option_type for order in orders} == {"CE", "PE"}
        assert all(order.status == "FILLED" for order in orders)
        positions = db.scalars(select(OpenPosition)).all()
        assert {position.option_type for position in positions} == {"CE", "PE"}

def test_daily_capital_limit_counts_closed_trades():
    Session = _setup_db()
    engine = ExecutionEngine(broker=PaperBrokerAdapter())
    today = datetime.now(IST).date().isoformat()

    with Session() as db:
        cfg = db.scalar(select(StrategyConfiguration).where(StrategyConfiguration.name == "default"))
        assert cfg is not None
        cfg.max_daily_capital = 20_000.0
        db.add(
            ClosedTrade(
                trade_id="CLOSED-TODAY-001",
                mode="PAPER",
                instrument_key="CE_CLOSED",
                trading_symbol="NIFTY 25800 CE",
                option_type="CE",
                strike_price=25800.0,
                expiry="2026-12-17",
                timeframe="1m",
                quantity=75,
                entry_timestamp=f"{today}T09:30:00+05:30",
                exit_timestamp=f"{today}T09:45:00+05:30",
                entry_price=140.0,
                exit_price=145.0,
                entry_rsi=35.0,
                exit_rsi=60.0,
                gross_pnl=375.0,
                charges=40.0,
                net_pnl=335.0,
                exit_reason="Test close",
            )
        )
        db.commit()

        allowed, reason = engine.validate_entry_risk(
            db,
            cfg,
            instrument_key="CE_NEW",
            option_type="CE",
            expiry="2026-12-17",
            quantity=75,
            reference_price=140.0,
        )

        assert allowed is False
        assert reason.startswith("Daily capital limit")

def test_live_rsi_history_seed_matches_wilder_for_1m_and_5m():
    engine = LiveSignalEngine(execution_engine=ExecutionEngine(broker=PaperBrokerAdapter()))
    start = datetime(2025, 11, 26, 9, 15, tzinfo=IST)
    candles = []
    closes = []

    for index in range(80):
        close = 100.0 + ((index % 9) * 0.7) - ((index % 4) * 0.2)
        ts = (start + timedelta(minutes=index)).isoformat()
        closes.append(close)
        candles.append(
            {
                "instrument_key": "NSE_INDEX|Nifty 50",
                "trading_symbol": "NIFTY 50",
                "timestamp": ts,
                "open": close - 0.2,
                "high": close + 0.8,
                "low": close - 0.7,
                "close": close,
                "volume": 0.0,
                "oi": None,
            }
        )

    engine.seed_instrument_history(candles)
    series = engine.series_by_key["NSE_INDEX|Nifty 50"]
    expected_1m = calculate_wilder_rsi(closes, period=14)[-1]
    expected_5m_closes = closes[4::5]
    expected_5m = calculate_wilder_rsi(expected_5m_closes, period=14)[-1]

    assert len(series.candles_1m) == 80
    assert len(series.candles_5m) == 16
    assert series.rsi_1m.current_rsi == expected_1m
    assert series.rsi_5m.current_rsi == expected_5m

    engine.reset_series()
    assert engine.series_by_key == {}

def test_risk_gate_rejects_non_positive_or_non_finite_reference_prices():
    Session = _setup_db()
    engine = ExecutionEngine(broker=PaperBrokerAdapter())

    with Session() as db:
        cfg = db.scalar(select(StrategyConfiguration).where(StrategyConfiguration.name == "default"))
        assert cfg is not None
        for price in (0.0, -1.0, float("nan"), float("inf")):
            allowed, reason = engine.validate_entry_risk(
                db,
                cfg,
                instrument_key="CE_PRICE_CHECK",
                option_type="CE",
                expiry="2026-12-17",
                quantity=75,
                reference_price=price,
            )
            assert allowed is False
            assert reason == "Invalid reference price"


def test_execution_mode_must_match_active_broker_for_entry_close_and_reconcile():
    Session = _setup_db()

    class UpstoxAdapterTestDouble(PaperBrokerAdapter):
        name = "upstox"

    paper_engine = ExecutionEngine(broker=PaperBrokerAdapter())
    upstox_test_engine = ExecutionEngine(broker=UpstoxAdapterTestDouble())

    with Session() as db:
        cfg = db.scalar(select(StrategyConfiguration).where(StrategyConfiguration.name == "default"))
        assert cfg is not None
        cfg.paper_trading = False
        cfg.live_trading_enabled = True
        db.commit()

        blocked_entry = paper_engine.submit_entry_order(
            db,
            "SIG-LIVE-BLOCKED",
            "NSE_FO|PAPER|NIFTY",
            "NIFTY 25800 CE",
            "CE",
            25800.0,
            "2026-12-17",
            "1m",
            "2026-12-12T09:30:00+05:30",
            140.0,
            35.0,
        )
        assert blocked_entry["status"] == "BLOCKED_BY_RISK"
        assert "requires the upstox broker adapter" in blocked_entry["reason"]
        assert db.scalar(select(Order)) is None
        assert db.scalar(select(OpenPosition)) is None

        live_entry = upstox_test_engine.submit_entry_order(
            db,
            "SIG-LIVE-TEST",
            "NSE_FO|UPSTOX-TEST|NIFTY",
            "NIFTY 25800 CE",
            "CE",
            25800.0,
            "2026-12-17",
            "1m",
            "2026-12-12T09:31:00+05:30",
            140.0,
            35.0,
        )
        assert live_entry["status"] == "FILLED"
        position = db.scalar(select(OpenPosition))
        assert position is not None and position.mode == "LIVE"
        existing_order_count = len(db.scalars(select(Order)).all())

        blocked_close = paper_engine.close_position(
            db,
            live_entry["trade_id"],
            "2026-12-12T09:32:00+05:30",
            145.0,
            60.0,
            "Mode-mismatch regression test",
        )
        assert blocked_close["status"] == "BLOCKED_BROKER_MODE_MISMATCH"
        assert db.scalar(select(OpenPosition)) is not None
        assert len(db.scalars(select(Order)).all()) == existing_order_count

        blocked_reconciliation = paper_engine.reconcile_positions(db)
        assert blocked_reconciliation["status"] == "BLOCKED_BROKER_MODE_MISMATCH"
