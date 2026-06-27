from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class RegimeResult:
    as_of: str
    market_regime: str              # "risk_on" | "neutral" | "defensive" | "risk_off"
    trade_allowed: bool             # False when regime_score < 40
    regime_score: int               # 0–100
    vix: float | None
    qqq_vs_50dma_pct: float | None  # positive = above 50DMA
    qqq_vs_200dma_pct: float | None
    position_size_multiplier: float  # 0.5 when VIX > 28, else 1.0
    reason: str


@dataclass
class CatalystSignal:
    ticker: str
    as_of: str
    catalyst_score: int             # 0–100
    reason: str
    news_intensity: int             # 0–3
    analyst_intensity: int          # 0–3
    earnings_surprise_prob: int     # 0–3
    social_activity_spike: int      # 0–3


@dataclass
class SentimentDivergenceResult:
    ticker: str
    as_of: str
    sentiment_score: float          # 0–100 (narrative strength proxy)
    price_reaction_score: float     # 0–100 (how much price already moved)
    emotion_gap: float              # sentiment - price_reaction; +ve → long setup
    direction: str                  # "long_setup" | "fade_setup" | "neutral"


@dataclass
class PremarketRank:
    ticker: str
    as_of: str
    rank: int
    composite_score: float          # 0.0–1.0
    emotion_gap: float
    catalyst_score: int
    direction: str


@dataclass
class EntrySignal:
    ticker: str
    as_of: str
    signal_type: str                # "orb_long" | "orb_short" | "no_signal"
    entry_price: float | None
    or_high: float | None
    or_low: float | None
    vwap: float | None
    vwap_confirms: bool
    volume_confirms: bool
    position_size_multiplier: float
    mode: str = "signal_only"
    executed: bool = False          # always False in signal_only mode


@dataclass
class SentimentHarvestRun:
    as_of: str
    generated_at: str
    regime: RegimeResult
    catalysts: list[CatalystSignal] = field(default_factory=list)
    divergences: list[SentimentDivergenceResult] = field(default_factory=list)
    ranked: list[PremarketRank] = field(default_factory=list)
    entry_signals: list[EntrySignal] = field(default_factory=list)
