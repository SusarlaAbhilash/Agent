"""Broker abstraction layer (modular so additional brokers can be added later)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol


@dataclass(frozen=True)
class BrokerOrderRequest:
    idempotency_key: str
    trade_id: str
    instrument_key: str
    trading_symbol: str
    option_type: str  # CE | PE
    strike_price: float
    expiry: str
    side: str  # BUY | SELL
    quantity: int
    reference_price: float


@dataclass
class BrokerOrderResponse:
    broker_order_id: str
    status: str  # FILLED | PARTIAL | REJECTED | CANCELLED | PENDING
    filled_quantity: int
    fill_price: float | None
    charges: float
    broker_ack_at: datetime
    executed_at: datetime | None
    rejection_reason: str | None = None
    raw: dict[str, Any] | None = None


class BrokerAdapter(Protocol):
    name: str

    def place_order(self, req: BrokerOrderRequest) -> BrokerOrderResponse: ...

    def get_order_status(self, broker_order_id: str) -> BrokerOrderResponse: ...

    def cancel_order(self, broker_order_id: str) -> BrokerOrderResponse: ...

    def get_positions(self) -> list[dict[str, Any]]: ...

    def fetch_option_chain(self, underlying_key: str, expiry_date: str) -> list[dict[str, Any]]: ...
