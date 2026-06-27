from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


Horizon = Literal["1w", "1m", "core"]
PortfolioRole = Literal["active_profit", "core_book", "watch_only"]


class CandidateSourceRef(BaseModel):
    source_type: str
    source_id: str | None = None
    reason: str = ""
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)


class SourceRef(BaseModel):
    source_type: str
    source_id: str | None = None
    url: str | None = None
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    observed_at: str | None = None


class DataQuality(BaseModel):
    freshness_score: float = Field(default=0.5, ge=0.0, le=1.0)
    missing_fields: list[str] = Field(default_factory=list)
    stale_fields: list[str] = Field(default_factory=list)
    source_confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    calculation_version: str = "thesis-v0.1"


class FundamentalsLayer(BaseModel):
    revenue_growth_ttm: float | None = None
    eps_growth_ttm: float | None = None
    fcf_growth_ttm: float | None = None
    gross_margin: float | None = None
    fcf_margin: float | None = None
    pe: float | None = None
    peg: float | None = None
    debt_ratio: float | None = None


class ExpectationLayer(BaseModel):
    expected_revenue: float | None = None
    expected_eps: float | None = None
    actual_revenue: float | None = None
    actual_eps: float | None = None
    rev_surprise_pct: float | None = None
    eps_surprise_pct: float | None = None
    surprise_confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    recency_days: int | None = None


class EventRef(BaseModel):
    event_id: str
    event_type: str = "unknown"
    theme: str = "unknown"
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    relevance: float = Field(default=1.0, ge=0.0, le=1.0)
    affected_tickers: list[str] = Field(default_factory=list)
    direction: str = "unknown"
    decay_days: int = 30
    source_title: str | None = None


class EventLayer(BaseModel):
    top_events: list[EventRef] = Field(default_factory=list)
    persisted_event_ids: list[str] = Field(default_factory=list)
    memory_signal: dict[str, Any] = Field(default_factory=dict)


class RegimeLayer(BaseModel):
    vix: float | None = None
    ten_yr_yield: float | None = None
    fed_cut_prob: float | None = None
    sp500_above_200ma: bool | None = None
    regime: str = "Neutral"
    regime_strength: float = Field(default=0.5, ge=0.0, le=1.0)
    session_state: str = "unknown"


class ThesisScores(BaseModel):
    growth: float = Field(ge=0.0, le=100.0)
    profitability: float = Field(ge=0.0, le=100.0)
    risk: float = Field(ge=0.0, le=100.0)
    valuation: float = Field(ge=0.0, le=100.0)
    expectation: float = Field(ge=0.0, le=100.0)
    event: float = Field(ge=0.0, le=100.0)
    regime: float = Field(ge=0.0, le=100.0)


class ThesisNarrative(BaseModel):
    bull_case: str
    bear_case: str
    contradiction_flags: list[str] = Field(default_factory=list)
    most_dangerous_scenario: str = ""
    composite_score: float = Field(ge=0.0, le=100.0)
    confidence: float = Field(ge=0.0, le=1.0)
    recommendation: Literal["buy", "probe", "watch", "trim", "avoid"] = "watch"
    conviction: float = Field(default=0.0, ge=0.0, le=1.0)


class ThesisSnapshot(BaseModel):
    thesis_id: str
    ticker: str
    as_of: date
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    horizon: Horizon = "1w"
    portfolio_role: PortfolioRole = "active_profit"
    candidate_source: list[CandidateSourceRef] = Field(default_factory=list)
    data_quality: DataQuality = Field(default_factory=DataQuality)
    fundamentals: FundamentalsLayer = Field(default_factory=FundamentalsLayer)
    expectation: ExpectationLayer = Field(default_factory=ExpectationLayer)
    events: EventLayer = Field(default_factory=EventLayer)
    regime: RegimeLayer = Field(default_factory=RegimeLayer)
    scores: ThesisScores
    thesis: ThesisNarrative
    source_refs: list[SourceRef] = Field(default_factory=list)
    raw_inputs: dict[str, Any] = Field(default_factory=dict)
