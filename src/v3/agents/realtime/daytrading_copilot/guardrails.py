from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


def to_et_date(transaction_time: str) -> date:
    dt = datetime.fromisoformat(transaction_time.replace("Z", "+00:00"))
    return dt.astimezone(ET).date()


def _safe_et_date(transaction_time: str) -> date | None:
    """Like to_et_date, but returns None instead of raising on an
    unparseable timestamp -- one malformed row (e.g. a settlement-date-only
    fallback with no time component) must not take down the whole
    guardrails endpoint for the rest of the day."""
    try:
        return to_et_date(transaction_time)
    except (ValueError, TypeError):
        return None


def _is_real_trade(t: Any) -> bool:
    """A transaction is a trade this module can reason about if it has a
    ticker, a nonzero share quantity, and a price. Direction (buy vs sell)
    comes from the SIGN of quantity, not from transaction_type -- Schwab's
    real transaction_type is an activity-type enum (TRADE, DIVIDEND_OR_
    INTEREST, JOURNAL, ...), not "buy"/"sell", so filtering or branching on
    that string never matches real data. quantity > 0 = opening/buy,
    quantity < 0 = closing/sell (this repo's BrokerTransaction.quantity is
    already the signed transferItems[].amount)."""
    return t.ticker is not None and t.quantity not in (None, 0) and t.price is not None


def pair_round_trips(transactions: list[Any]) -> list[float]:
    """FIFO-pairs buy/sell transactions per ticker into closed round-trip
    trades and returns each trade's realized $ P&L (proceeds - cost - fees).
    transactions must already be time-ordered ascending. Any leftover
    unmatched shares (position still open) are dropped -- day-trading
    discipline assumes flat by end of day, so an open leftover only happens
    if the account genuinely carried a position past the query window.
    # ponytail: fees applied once per closing sell, not prorated across
    # partial-lot matches; Schwab equities are commission-free (fees ~= 0 in
    # practice) so this rarely matters. Revisit if a non-zero-fee instrument
    # is ever added to this account.
    """
    open_lots: dict[str, list[list[float]]] = {}   # ticker -> [[qty, price], ...]
    trade_pnls: list[float] = []
    for t in transactions:
        if not _is_real_trade(t):
            continue
        lots = open_lots.setdefault(t.ticker, [])
        qty = abs(t.quantity)
        if t.quantity > 0:
            lots.append([qty, t.price])
        else:
            remaining = qty
            cost = 0.0
            matched_qty = 0.0
            while remaining > 1e-9 and lots:
                lot_qty, lot_price = lots[0]
                matched = min(remaining, lot_qty)
                cost += matched * lot_price
                matched_qty += matched
                lots[0][0] -= matched
                remaining -= matched
                if lots[0][0] <= 1e-9:
                    lots.pop(0)
            if matched_qty > 1e-9:
                proceeds = matched_qty * t.price - t.fees
                trade_pnls.append(proceeds - cost)
    return trade_pnls


@dataclass(frozen=True)
class GuardrailState:
    trading_day: date
    realized_pnl: float
    peak_pnl: float
    day_trade_count: int
    consecutive_losses: int
    daily_loss_limit_hit: bool
    profit_protection_triggered: bool
    consecutive_loss_alert: bool


def evaluate_guardrails(
    transactions: list[Any],
    trading_day: date,
    *,
    daily_loss_limit: float,
    profit_protection_pct: float = 0.7,
    consecutive_loss_threshold: int = 3,
) -> GuardrailState:
    todays = sorted(
        (
            t for t in transactions
            if _is_real_trade(t) and _safe_et_date(t.transaction_time) == trading_day
        ),
        key=lambda t: t.transaction_time,
    )
    trade_pnls = pair_round_trips(todays)
    running = 0.0
    peak = 0.0
    for pnl in trade_pnls:
        running += pnl
        peak = max(peak, running)
    day_trade_count = sum(1 for t in todays if t.quantity < 0)
    consecutive_losses = 0
    for pnl in trade_pnls:
        consecutive_losses = consecutive_losses + 1 if pnl < 0 else 0
    profit_protection_triggered = peak > 0 and running < peak * profit_protection_pct
    return GuardrailState(
        trading_day=trading_day,
        realized_pnl=running,
        peak_pnl=peak,
        day_trade_count=day_trade_count,
        consecutive_losses=consecutive_losses,
        daily_loss_limit_hit=running <= -abs(daily_loss_limit),
        profit_protection_triggered=profit_protection_triggered,
        consecutive_loss_alert=consecutive_losses >= consecutive_loss_threshold,
    )


def rolling_pdt_count(
    transactions: list[Any], as_of: date, *, lookback_business_days: int = 5
) -> int:
    """Counts closing (quantity < 0) trades across the trailing N business
    days (inclusive of as_of) as a proxy for the FINRA pattern-day-trader
    count. Only meaningful for margin accounts under the $25k equity
    threshold -- the caller only surfaces this when the user's config flag
    says so (spec §2 OUT: no automatic account-type inference here)."""
    days_seen: set[date] = set()
    cursor = as_of
    while len(days_seen) < lookback_business_days:
        if cursor.weekday() < 5:
            days_seen.add(cursor)
        cursor -= timedelta(days=1)
    return sum(
        1
        for t in transactions
        if _is_real_trade(t) and t.quantity < 0 and _safe_et_date(t.transaction_time) in days_seen
    )
