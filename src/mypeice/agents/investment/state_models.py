from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class TickerStage(str, Enum):
    ANTICIPATION = "anticipation"
    CONFIRMATION = "confirmation"
    EXTENSION = "extension"
    EXHAUSTION = "exhaustion"
    REPAIR = "repair"
    NEUTRAL = "neutral"


class DecisionAction(str, Enum):
    ADD = "add"
    ADD_SMALL = "add_small"
    HOLD = "hold"
    HOLD_WATCH = "hold_watch"
    TRIM = "trim"
    DO_NOT_CHASE = "do_not_chase"
    REPAIR_ONLY = "repair_only"
    WAIT_CONFIRMATION = "wait_confirmation"
    AVOID_NEW_RISK = "avoid_new_risk"


@dataclass
class ProbeSnapshot:
    probe_name: str
    ticker: str
    as_of: str          # YYYY-MM-DD
    data: dict[str, Any]
    available: bool = True
    error: str | None = None


@dataclass
class TickerWorldState:
    ticker: str
    as_of: str
    stage: TickerStage
    dominant_drivers: list[str]
    supporting_drivers: list[str]
    conflicting_drivers: list[str]
    missing_probes: list[str]
    confidence: float           # 0.0–1.0
    explanation: str
    risk_flags: list[str]
    portfolio_role: str         # "core" | "active_profit" | "candidate" | "not_held"
    holding_horizon: str = "not_held"  # "long_term" | "swing_core" | "short_term" | "not_held"
    probes: dict[str, Any] = field(default_factory=dict)  # "price_probe" → probe data dict


@dataclass
class PortfolioWorldState:
    as_of: str
    market_regime: str          # "risk_on" | "neutral" | "defensive"
    portfolio_heat: float       # 0.0–1.0; fraction of positions in stressed state
    core_holdings_health: str   # "healthy" | "mixed" | "stressed"
    crowding_risk: str          # "low" | "medium" | "high"
    gross_add_risk_budget: float  # fraction of total portfolio value available to deploy
    top_watchouts: list[str]
    best_add_candidates: list[str]


@dataclass
class DecisionRecommendation:
    ticker: str
    as_of: str
    action: DecisionAction
    decision_reason: str
    drivers_used: list[str]
    what_would_change_my_mind: str
    time_horizon: str           # "1-2w" | "2-4w" | "1-3m"
    confidence: float           # 0.0–1.0


@dataclass
class DecisionAttribution:
    """Structured 4-field explanation for why a decision was made."""
    ticker: str
    as_of: str
    why_now: str
    why_not_more_aggressive: str
    what_confirms: str
    what_invalidates: str
