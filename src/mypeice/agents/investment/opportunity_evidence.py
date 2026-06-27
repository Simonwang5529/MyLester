from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CandidateSource:
    # "holdings" | "watchlist" | "alpha_radar" | "world_model" | "sympathy" | "manual"
    source: str
    reason: str
    confidence: float  # 0.0-1.0


@dataclass(frozen=True)
class CandidateSeed:
    ticker: str
    sources: list[CandidateSource]


@dataclass(frozen=True)
class OpportunityEvidence:
    ticker: str
    sources: list[CandidateSource]

    # Portfolio context
    portfolio_role: str           # core_holding | active_holding | watchlist | new_candidate
    holding_horizon: str          # months | weeks | days | not_held
    current_weight_pct: float

    # Market context
    market_regime: str            # Risk On | Neutral | Risk Off
    # premarket | opening_window | regular_intraday | late_day | closed
    session_state: str

    # Relative strength
    rs_rank: int | None
    rs_class: str                 # protected | strong | neutral | weak | rejected
    rs_score: float | None
    trend_1w_pct: float | None
    trend_1m_pct: float | None

    # Setup quality
    planner_label: str            # long_candidate | watch_only | avoid | unavailable
    entry_state: str              # invalid | constructive | probe | confirmed | scale
    alpha_score: float | None
    prediction_confidence: float | None

    # Catalyst
    catalyst_score: float         # 0-100
    catalyst_freshness_hours: float | None
    # earnings | guidance | sector_readthrough | macro | technical | none
    catalyst_type: str
    event_ids: list[str]

    # Liquidity / risk
    liquidity_score: float        # 0-100
    avg_dollar_volume: float | None
    volatility_score: float       # 0-100; higher = cleaner, more manageable risk

    # Sizing inputs
    entry_price: float | None
    stop_price: float | None

    # Dynamic selection context
    sector: str | None = None
    industry: str | None = None
    classification_source: str | None = None
    classification_confidence: float | None = None
    classification_review_needed: bool = False
    sector_flow_score: float | None = None
    sector_relative_strength: float | None = None
    industry_relative_strength: float | None = None
    adjusted_rs_score: float | None = None
    rs_delta_1d: int | None = None
    rs_delta_3d: int | None = None
    rs_delta_5d: int | None = None
    return_21d: float | None = None  # decimal fraction; used to compute momentum_3d_score
    alpha_fallback_score: float | None = None
    thesis_score: float | None = None
    thesis_confidence: float | None = None
    thesis_recommendation: str | None = None
    thesis_eps_growth_ttm: float | None = None
    rank_reason: list[str] = field(default_factory=list)
