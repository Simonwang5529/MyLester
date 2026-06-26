from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Any


class ForwardOutcomeState(str, Enum):
    PENDING_HORIZON_NOT_MATURED = "PENDING_HORIZON_NOT_MATURED"
    REALIZED = "REALIZED"
    MISSING_PRICE_HISTORY = "MISSING_PRICE_HISTORY"
    BLOCKED_NO_FILL = "BLOCKED_NO_FILL"


def compute_forward_outcomes(
    trade_rows: list[dict[str, Any]],
    price_history: dict[str, list[dict[str, Any]]],
    *,
    as_of: date,
) -> list[dict[str, Any]]:
    outcomes: list[dict[str, Any]] = []
    for trade in trade_rows:
        outcomes.append(_outcome_for_trade(trade, price_history.get(str(trade.get("ticker") or "").upper(), []), as_of))
    return outcomes


def _outcome_for_trade(
    trade: dict[str, Any],
    history_rows: list[dict[str, Any]],
    as_of: date,
) -> dict[str, Any]:
    ticker = str(trade.get("ticker") or "").upper()
    base = {
        "signal_ledger_id": trade.get("signal_ledger_id"),
        "paper_trade_id": trade.get("paper_trade_id"),
        "ticker": ticker,
        "entry_date": trade.get("entry_date"),
        "forward_1d_state": None,
        "forward_1d_return": None,
        "forward_3d_state": None,
        "forward_3d_return": None,
        "mae_3d": None,
        "mfe_3d": None,
    }
    if not trade.get("paper_trade_created", True):
        base["forward_1d_state"] = ForwardOutcomeState.BLOCKED_NO_FILL.value
        base["forward_3d_state"] = ForwardOutcomeState.BLOCKED_NO_FILL.value
        return base

    entry_date = _parse_date(trade.get("entry_date"))
    entry_price = _float_or_none(trade.get("simulated_fill_price"))
    if entry_date is None or entry_price is None or entry_price <= 0:
        base["forward_1d_state"] = ForwardOutcomeState.MISSING_PRICE_HISTORY.value
        base["forward_3d_state"] = ForwardOutcomeState.MISSING_PRICE_HISTORY.value
        return base

    ordered = sorted(
        (row for row in history_rows if _parse_date(row.get("date")) is not None),
        key=lambda row: _parse_date(row.get("date")) or date.min,
    )
    dates = [_parse_date(row.get("date")) for row in ordered]
    try:
        entry_idx = dates.index(entry_date)
    except ValueError:
        base["forward_1d_state"] = ForwardOutcomeState.MISSING_PRICE_HISTORY.value
        base["forward_3d_state"] = ForwardOutcomeState.MISSING_PRICE_HISTORY.value
        return base

    base.update(_horizon_state(ordered, entry_idx, 1, as_of, entry_price, "forward_1d"))
    base.update(_horizon_state(ordered, entry_idx, 3, as_of, entry_price, "forward_3d"))
    window_3d = ordered[entry_idx + 1 : entry_idx + 4]
    if len(window_3d) >= 3:
        lows = [_float_or_none(row.get("low")) for row in window_3d]
        highs = [_float_or_none(row.get("high")) for row in window_3d]
        if all(value is not None for value in lows):
            base["mae_3d"] = round((min(lows) - entry_price) / entry_price, 6)  # type: ignore[arg-type]
        if all(value is not None for value in highs):
            base["mfe_3d"] = round((max(highs) - entry_price) / entry_price, 6)  # type: ignore[arg-type]
    return base


def _horizon_state(
    ordered: list[dict[str, Any]],
    entry_idx: int,
    horizon: int,
    as_of: date,
    entry_price: float,
    prefix: str,
) -> dict[str, Any]:
    state_key = f"{prefix}_state"
    return_key = f"{prefix}_return"
    target_idx = entry_idx + horizon
    last_known_date = _parse_date(ordered[-1].get("date")) if ordered else None
    if target_idx >= len(ordered):
        if last_known_date is not None and as_of <= last_known_date:
            return {state_key: ForwardOutcomeState.PENDING_HORIZON_NOT_MATURED.value, return_key: None}
        return {state_key: ForwardOutcomeState.MISSING_PRICE_HISTORY.value, return_key: None}
    target_date = _parse_date(ordered[target_idx].get("date"))
    if target_date is not None and as_of < target_date:
        return {state_key: ForwardOutcomeState.PENDING_HORIZON_NOT_MATURED.value, return_key: None}
    close = _float_or_none(ordered[target_idx].get("close"))
    if close is None:
        return {state_key: ForwardOutcomeState.MISSING_PRICE_HISTORY.value, return_key: None}
    return {
        state_key: ForwardOutcomeState.REALIZED.value,
        return_key: round((close - entry_price) / entry_price, 6),
    }


def _parse_date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None
