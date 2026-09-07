from __future__ import annotations

from dataclasses import dataclass

from .features import Features
from .risk import RiskDecision


@dataclass
class DecisionCard:
    ticker: str
    setup: str
    status: str  # "alert" | "reject"
    entry: float
    invalidation: float
    target: float | None  # v3: no profit target
    shares: int
    position_risk: float
    sector_confirmation: bool
    earnings_proximity: bool
    reject_reason: str | None


def build_card(ticker, f: Features, rd: RiskDecision, risk_dollars, earnings_soon) -> DecisionCard:
    return DecisionCard(
        ticker=ticker,
        setup="ORB",
        status="alert" if rd.accept else "reject",
        entry=rd.entry,
        invalidation=rd.invalidation,
        target=rd.target,
        shares=rd.shares,
        position_risk=risk_dollars if rd.accept else 0.0,
        sector_confirmation=f.sector_return > 0,
        earnings_proximity=earnings_soon,
        reject_reason=None if rd.accept else rd.reason,
    )
