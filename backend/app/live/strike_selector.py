"""Automatic NIFTY CE & PE Strike Selection Engine (Section 6)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SelectedContract:
    instrument_key: str
    trading_symbol: str
    strike_price: float
    option_type: str  # CE | PE
    expiry: str
    lot_size: int
    current_premium: float


def select_best_contract(
    candidates: list[dict[str, Any]],
    option_type: str,
    current_selected: SelectedContract | None,
    has_open_position: bool,
    min_acceptable_premium: float = 130.0,
    preferred_replacement_premium: float = 135.0,
) -> tuple[SelectedContract | None, str]:
    """
    Automatic CE/PE strike selector:
    1. NEVER switches if an open position exists in this contract.
    2. Avoids unnecessary switching if current contract still has premium >= min_acceptable_premium.
    3. If current is None or premium < min_acceptable_premium (and no open position), selects
       the contract with lowest premium >= preferred_replacement_premium (135+), or fallback >= min_acceptable_premium (130+).
    """
    opt_type = option_type.upper()
    matching = [c for c in candidates if str(c.get("option_type", "")).upper() == opt_type and c.get("ltp") is not None]

    if current_selected is not None:
        # Refresh current contract's premium from chain if available
        refreshed = next((c for c in matching if c["instrument_key"] == current_selected.instrument_key), None)
        curr_ltp = float(refreshed["ltp"]) if refreshed else current_selected.current_premium
        updated_current = SelectedContract(
            instrument_key=current_selected.instrument_key,
            trading_symbol=current_selected.trading_symbol,
            strike_price=current_selected.strike_price,
            option_type=current_selected.option_type,
            expiry=current_selected.expiry,
            lot_size=current_selected.lot_size,
            current_premium=curr_ltp,
        )

        if has_open_position:
            return updated_current, "Locked: open position active on selected contract"

        if curr_ltp >= min_acceptable_premium:
            return updated_current, f"Retained: premium {curr_ltp:.2f} >= {min_acceptable_premium:.2f}"

    # Need initial selection or replacement
    preferred = [c for c in matching if float(c["ltp"]) >= preferred_replacement_premium]
    if preferred:
        # Pick the contract closest above preferred_replacement_premium (closest ATM liquid above 135)
        chosen = min(preferred, key=lambda c: float(c["ltp"]))
        return (
            SelectedContract(
                instrument_key=str(chosen["instrument_key"]),
                trading_symbol=str(chosen["trading_symbol"]),
                strike_price=float(chosen["strike_price"]),
                option_type=opt_type,
                expiry=str(chosen["expiry"]),
                lot_size=int(chosen.get("lot_size") or 75),
                current_premium=float(chosen["ltp"]),
            ),
            f"Selected replacement >= {preferred_replacement_premium:.2f} (LTP {float(chosen['ltp']):.2f})",
        )

    acceptable = [c for c in matching if float(c["ltp"]) >= min_acceptable_premium]
    if acceptable:
        chosen = max(acceptable, key=lambda c: float(c["ltp"]))
        return (
            SelectedContract(
                instrument_key=str(chosen["instrument_key"]),
                trading_symbol=str(chosen["trading_symbol"]),
                strike_price=float(chosen["strike_price"]),
                option_type=opt_type,
                expiry=str(chosen["expiry"]),
                lot_size=int(chosen.get("lot_size") or 75),
                current_premium=float(chosen["ltp"]),
            ),
            f"Selected fallback >= {min_acceptable_premium:.2f} (LTP {float(chosen['ltp']):.2f})",
        )

    return current_selected, "No candidate meets minimum acceptable premium"
