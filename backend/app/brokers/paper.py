"""Paper broker adapter with partial fills, rejections, cancellations, retries, and reconciliation."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from app.brokers import BrokerOrderRequest, BrokerOrderResponse
from app.config import IST


class PaperBrokerAdapter:
    name = "paper"

    def __init__(self, brokerage_per_order: float = 20.0) -> None:
        self.brokerage_per_order = brokerage_per_order
        self._orders: dict[str, BrokerOrderResponse] = {}
        self._idempotency_map: dict[str, BrokerOrderResponse] = {}
        self._positions: dict[str, dict[str, Any]] = {}
        # Optional simulation hooks for automated tests (full_fill | partial_fill | reject | transient_error)
        self.next_order_behavior: str = "full_fill"
        self.partial_fill_ratio: float = 0.5

    def place_order(self, req: BrokerOrderRequest) -> BrokerOrderResponse:
        # Strict scope validation (Section 2)
        if req.option_type not in {"CE", "PE"} or "FUT" in req.trading_symbol.upper():
            raise ValueError(f"Rejected out-of-scope instrument: {req.trading_symbol}")
        if req.side not in {"BUY", "SELL"} or req.quantity <= 0:
            raise ValueError(f"Invalid order side or quantity: {req.side} {req.quantity}")

        if req.idempotency_key in self._idempotency_map:
            return self._idempotency_map[req.idempotency_key]

        now = datetime.now(IST)
        broker_order_id = f"PPR_{uuid.uuid4().hex[:10].upper()}"
        behavior = self.next_order_behavior

        if behavior == "transient_error":
            self.next_order_behavior = "full_fill"
            raise ConnectionError("Simulated transient broker gateway timeout")

        if behavior == "reject":
            self.next_order_behavior = "full_fill"
            resp = BrokerOrderResponse(
                broker_order_id=broker_order_id,
                status="REJECTED",
                filled_quantity=0,
                fill_price=None,
                charges=0.0,
                broker_ack_at=now,
                executed_at=None,
                rejection_reason="Simulated broker RMS rejection",
            )
            self._orders[broker_order_id] = resp
            self._idempotency_map[req.idempotency_key] = resp
            return resp

        if behavior == "partial_fill":
            self.next_order_behavior = "full_fill"
            filled_qty = max(1, int(req.quantity * self.partial_fill_ratio))
            resp = BrokerOrderResponse(
                broker_order_id=broker_order_id,
                status="PARTIAL",
                filled_quantity=filled_qty,
                fill_price=req.reference_price,
                charges=self.brokerage_per_order,
                broker_ack_at=now,
                executed_at=now,
            )
            self._update_position_cache(req, filled_qty, req.reference_price)
            self._orders[broker_order_id] = resp
            self._idempotency_map[req.idempotency_key] = resp
            return resp

        # Default: full fill
        resp = BrokerOrderResponse(
            broker_order_id=broker_order_id,
            status="FILLED",
            filled_quantity=req.quantity,
            fill_price=req.reference_price,
            charges=self.brokerage_per_order,
            broker_ack_at=now,
            executed_at=now,
        )
        self._update_position_cache(req, req.quantity, req.reference_price)
        self._orders[broker_order_id] = resp
        self._idempotency_map[req.idempotency_key] = resp
        return resp

    def _update_position_cache(self, req: BrokerOrderRequest, qty: int, price: float) -> None:
        pos = self._positions.get(req.instrument_key)
        if req.side == "BUY":
            if pos is None:
                self._positions[req.instrument_key] = {
                    "instrument_key": req.instrument_key,
                    "trading_symbol": req.trading_symbol,
                    "quantity": qty,
                    "average_price": price,
                }
            else:
                new_qty = pos["quantity"] + qty
                pos["average_price"] = ((pos["average_price"] * pos["quantity"]) + (price * qty)) / new_qty
                pos["quantity"] = new_qty
        elif req.side == "SELL" and pos is not None:
            pos["quantity"] = max(0, pos["quantity"] - qty)
            if pos["quantity"] == 0:
                del self._positions[req.instrument_key]

    def get_order_status(self, broker_order_id: str) -> BrokerOrderResponse:
        if broker_order_id not in self._orders:
            raise KeyError(f"Unknown paper order: {broker_order_id}")
        return self._orders[broker_order_id]

    def cancel_order(self, broker_order_id: str) -> BrokerOrderResponse:
        existing = self.get_order_status(broker_order_id)
        if existing.status in {"FILLED", "REJECTED", "CANCELLED"}:
            return existing
        cancelled = BrokerOrderResponse(
            broker_order_id=broker_order_id,
            status="CANCELLED",
            filled_quantity=existing.filled_quantity,
            fill_price=existing.fill_price,
            charges=existing.charges,
            broker_ack_at=existing.broker_ack_at,
            executed_at=existing.executed_at,
            rejection_reason="Cancelled by user/risk engine",
        )
        self._orders[broker_order_id] = cancelled
        return cancelled

    def get_positions(self) -> list[dict[str, Any]]:
        return list(self._positions.values())

    def fetch_option_chain(self, underlying_key: str, expiry_date: str) -> list[dict[str, Any]]:
        return []
