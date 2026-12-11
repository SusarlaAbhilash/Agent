"""
Upstox API Adapter (Section 18).

Separate methods for:
- Active historical candles (v3)
- Expired option expiries (v2)
- Expired option contracts (v2)
- Expired historical candles (v2)
- Option chain & instrument metadata (v2)
- Live orders & position reconciliation (v2)
"""
from __future__ import annotations

import threading
import time
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import quote

import httpx

from app.brokers import BrokerOrderRequest, BrokerOrderResponse
from app.config import IST, UNDERLYING_KEY


class RateLimiter:
    """Simple thread-safe token limiter respecting Upstox per-second limits."""

    def __init__(self, max_per_second: float = 15.0) -> None:
        self._min_interval = 1.0 / max_per_second
        self._lock = threading.Lock()
        self._last_ts = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            delta = now - self._last_ts
            if delta < self._min_interval:
                time.sleep(self._min_interval - delta)
            self._last_ts = time.monotonic()


class UpstoxBrokerAdapter:
    name = "upstox"
    BASE_URL = "https://api.upstox.com"
    HFT_ORDER_URL = "https://api-hft.upstox.com"

    def __init__(self, access_token: str, timeout: float = 30.0) -> None:
        self.access_token = access_token
        self.timeout = timeout
        self._limiter = RateLimiter(max_per_second=15.0)

    def _headers(self) -> dict[str, str]:
        if not self.access_token:
            raise RuntimeError("Upstox access token is not configured")
        return {
            "Authorization": f"Bearer {self.access_token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._limiter.wait()
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.get(f"{self.BASE_URL}{path}", headers=self._headers(), params=params)
            resp.raise_for_status()
            return resp.json()

    def _post(self, path: str, payload: dict[str, Any], use_hft: bool = False) -> dict[str, Any]:
        self._limiter.wait()
        base = self.HFT_ORDER_URL if use_hft else self.BASE_URL
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(f"{base}{path}", headers=self._headers(), json=payload)
            resp.raise_for_status()
            return resp.json()

    # --- Instrument & Historical Data Adapters (Section 18) ---

    def fetch_active_option_contracts(self, underlying_key: str = UNDERLYING_KEY, expiry_date: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"instrument_key": underlying_key}
        if expiry_date:
            params["expiry_date"] = expiry_date
        data = self._get("/v2/option/contract", params=params)
        return data.get("data", [])

    def fetch_expired_expiries(self, underlying_key: str = UNDERLYING_KEY) -> list[str]:
        data = self._get("/v2/expired-instruments/expiries", params={"instrument_key": underlying_key})
        return data.get("data", [])

    def fetch_expired_option_contracts(self, underlying_key: str, expiry_date: str) -> list[dict[str, Any]]:
        data = self._get(
            "/v2/expired-instruments/option/contract",
            params={"instrument_key": underlying_key, "expiry_date": expiry_date},
        )
        return data.get("data", [])

    def fetch_active_historical_candles(
        self,
        instrument_key: str,
        from_date: date,
        to_date: date,
        interval_unit: str = "minutes",
        interval: int = 1,
    ) -> list[list[Any]]:
        """
        Fetch active 1-minute historical candles respecting Upstox 28-day max range chunking.
        Never fabricates missing candles.
        """
        candles: list[list[Any]] = []
        cur = from_date
        encoded_key = quote(instrument_key, safe="")
        while cur <= to_date:
            chunk_end = min(cur + timedelta(days=27), to_date)
            path = f"/v3/historical-candle/{encoded_key}/{interval_unit}/{interval}/{chunk_end.isoformat()}/{cur.isoformat()}"
            payload = self._get(path)
            candles.extend(payload.get("data", {}).get("candles", []))
            cur = chunk_end + timedelta(days=1)
        return candles

    def fetch_expired_historical_candles(
        self,
        expired_instrument_key: str,
        from_date: date,
        to_date: date,
        interval: str = "1minute",
    ) -> list[list[Any]]:
        candles: list[list[Any]] = []
        cur = from_date
        encoded_key = quote(expired_instrument_key, safe="")
        while cur <= to_date:
            chunk_end = min(cur + timedelta(days=27), to_date)
            path = f"/v2/expired-instruments/historical-candle/{encoded_key}/{interval}/{chunk_end.isoformat()}/{cur.isoformat()}"
            payload = self._get(path)
            candles.extend(payload.get("data", {}).get("candles", []))
            cur = chunk_end + timedelta(days=1)
        return candles

    def fetch_option_chain(self, underlying_key: str, expiry_date: str) -> list[dict[str, Any]]:
        data = self._get(
            "/v2/option/chain",
            params={"instrument_key": underlying_key, "expiry_date": expiry_date},
        )
        return data.get("data", [])

    def fetch_live_ltp(self, instrument_keys: list[str]) -> dict[str, float]:
        if not instrument_keys:
            return {}
        data = self._get("/v2/market-quote/ltp", params={"instrument_key": ",".join(instrument_keys)})
        out: dict[str, float] = {}
        for k, v in (data.get("data") or {}).items():
            if isinstance(v, dict) and v.get("last_price") is not None:
                out[v.get("instrument_token", k)] = float(v["last_price"])
        return out

    # --- Execution & Reconciliation ---

    def place_order(self, req: BrokerOrderRequest) -> BrokerOrderResponse:
        if req.option_type not in {"CE", "PE"} or "FUT" in req.trading_symbol.upper():
            raise ValueError(f"Scope violation: only NIFTY CE/PE options allowed, got {req.trading_symbol}")

        payload = {
            "quantity": req.quantity,
            "product": "I",
            "validity": "DAY",
            "price": 0,
            "tag": req.idempotency_key[:20],
            "instrument_token": req.instrument_key,
            "order_type": "MARKET",
            "transaction_type": req.side,
            "disclosed_quantity": 0,
            "trigger_price": 0,
            "is_amo": False,
        }
        now = datetime.now(IST)
        res = self._post("/v2/order/place", payload, use_hft=True)
        broker_order_id = str(res.get("data", {}).get("order_id", ""))
        status_resp = self.get_order_status(broker_order_id) if broker_order_id else None
        if status_resp:
            return status_resp
        return BrokerOrderResponse(
            broker_order_id=broker_order_id,
            status="PENDING",
            filled_quantity=0,
            fill_price=None,
            charges=20.0,
            broker_ack_at=now,
            executed_at=None,
            raw=res,
        )

    def get_order_status(self, broker_order_id: str) -> BrokerOrderResponse:
        now = datetime.now(IST)
        res = self._get("/v2/order/details", params={"order_id": broker_order_id})
        d = res.get("data", {})
        upstox_status = str(d.get("status", "")).lower()
        filled_qty = int(d.get("filled_quantity") or 0)
        avg_price = float(d["average_price"]) if d.get("average_price") else None
        if upstox_status == "complete":
            status = "FILLED"
        elif upstox_status in {"rejected"}:
            status = "REJECTED"
        elif upstox_status in {"cancelled"}:
            status = "CANCELLED"
        elif filled_qty > 0:
            status = "PARTIAL"
        else:
            status = "PENDING"
        return BrokerOrderResponse(
            broker_order_id=broker_order_id,
            status=status,
            filled_quantity=filled_qty,
            fill_price=avg_price,
            charges=20.0,
            broker_ack_at=now,
            executed_at=now if filled_qty > 0 else None,
            rejection_reason=d.get("status_message"),
            raw=res,
        )

    def cancel_order(self, broker_order_id: str) -> BrokerOrderResponse:
        self._limiter.wait()
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.delete(
                f"{self.HFT_ORDER_URL}/v2/order/cancel",
                headers=self._headers(),
                params={"order_id": broker_order_id},
            )
            resp.raise_for_status()
        return self.get_order_status(broker_order_id)

    def get_positions(self) -> list[dict[str, Any]]:
        res = self._get("/v2/portfolio/short-term-positions")
        return res.get("data", [])
