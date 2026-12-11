"""Core configuration for NIFTY RSI Options Trading Platform."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")
load_dotenv(BASE_DIR.parent / ".env")

IST = ZoneInfo("Asia/Kolkata")
STRATEGY_VERSION = "nifty_rsi_14_30_60_v3_next_open_complete_5m"
UNDERLYING_KEY = "NSE_INDEX|Nifty 50"
UNDERLYING_SYMBOL = "NIFTY 50"


class Settings(BaseModel):
    app_name: str = "NIFTY RSI Options Trading Platform"
    environment: str = Field(default_factory=lambda: os.getenv("ENVIRONMENT", "development"))
    database_url: str = Field(
        default_factory=lambda: os.getenv(
            "DATABASE_URL",
            f"sqlite:///{(BASE_DIR / 'data' / 'nifty_rsi.db').as_posix()}",
        )
    )
    redis_url: str = Field(default_factory=lambda: os.getenv("REDIS_URL", ""))
    data_dir: Path = Field(default_factory=lambda: Path(os.getenv("DATA_DIR", str(BASE_DIR / "data"))))

    # Trading defaults (Section 2 & 20)
    paper_trading: bool = Field(default_factory=lambda: os.getenv("PAPER_TRADING", "true").lower() == "true")
    live_trading_enabled: bool = Field(
        default_factory=lambda: os.getenv("LIVE_TRADING_ENABLED", "false").lower() == "true"
    )
    master_kill_switch: bool = False
    default_lot_size: int = 75
    lots_per_trade: int = 1
    max_daily_capital: float = 200000.0
    max_capital_per_trade: float = 50000.0
    max_open_positions: int = 2
    max_daily_loss: float = 15000.0

    # Strike selector defaults (Section 6)
    min_acceptable_premium: float = 130.0
    preferred_replacement_premium: float = 135.0
    strike_step: int = 50

    # Upstox configuration
    upstox_access_token: str = Field(default_factory=lambda: os.getenv("UPSTOX_ACCESS_TOKEN", ""))
    upstox_api_key: str = Field(default_factory=lambda: os.getenv("UPSTOX_API_KEY", ""))
    upstox_api_secret: str = Field(default_factory=lambda: os.getenv("UPSTOX_API_SECRET", ""))
    upstox_redirect_uri: str = Field(
        default_factory=lambda: os.getenv("UPSTOX_REDIRECT_URI", "http://127.0.0.1:8000/api/broker/upstox/callback")
    )

    # Aggregation policy (Section 10: incomplete intervals excluded by default)
    allow_incomplete_5m_for_research: bool = False


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    return settings
