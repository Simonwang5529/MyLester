from __future__ import annotations

from dataclasses import dataclass

from .features import Features

IRB_MULT = 1.0     # registered: max risk width = 1.0 x same-time intraday-range baseline
BUFFER_MULT = 0.1  # v4 registration (007154183): structural buffer = 0.1 x IRB (cumulative baseline)


@dataclass
class DayState:
    realized_loss: float          # cumulative realized $ loss today, >= 0
    consecutive_losses: int
    has_scheduled_event: bool


@dataclass
class RiskDecision:
    accept: bool
    reason: str
    entry: float
    invalidation: float
    target: float | None  # v3: no profit target — always None
    shares: int


def evaluate_risk(f: Features, day: DayState, risk_dollars: float, *,
                  irb: float,
                  daily_loss_limit: float = 300.0,
                  consecutive_loss_pause: int = 3) -> RiskDecision:
    """v4 registration (007154183): structure stop at ORH - 0.1*IRB, no target,
    admissibility gate entry-stop <= 1.0*IRB. Sets size only, never direction."""
    entry = f.price
    invalidation = f.orh - BUFFER_MULT * irb
    per_share = entry - invalidation
    shares = int(risk_dollars / per_share) if per_share > 0 else 0

    def reject(reason):
        return RiskDecision(False, reason, entry, invalidation, None, shares)

    if day.has_scheduled_event:
        return reject("scheduled_event")
    if day.realized_loss >= daily_loss_limit:
        return reject("daily_loss_limit")
    if day.consecutive_losses >= consecutive_loss_pause:
        return reject("consecutive_loss_pause")
    if per_share <= 0:
        return reject("degenerate_stop")
    if per_share > IRB_MULT * irb:
        return reject("risk_too_wide")
    if shares <= 0:
        return reject("no_size")
    return RiskDecision(True, "ok", entry, invalidation, None, shares)
