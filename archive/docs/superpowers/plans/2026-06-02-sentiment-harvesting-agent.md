# Sentiment Harvesting Agent v1.0 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a 5-layer intraday trading subsystem that identifies sentiment-driven mispricing in high-beta stocks, operating in signal-only mode initially.

**Architecture:** Five pure-logic layers (regime check → catalyst scan → sentiment divergence → premarket ranking → entry engine) are orchestrated by a `SentimentHarvester`; signals are persisted to SQLite via `SentimentSignalLog` and exposed through three FastAPI endpoints. All layers are dependency-injected so every piece is testable without live market data.

**Tech Stack:** Python 3.10+, yfinance (price data), existing `EventCollector`/`EventClassifier` (news pipeline), `InvestmentStore` (SQLite), FastAPI (`main.py` additions).

---

## File Map

| Action | Path | Responsibility |
|--------|------|----------------|
| Create | `src/mypeice/agents/investment/sentiment_models.py` | All dataclasses for the sentiment system |
| Create | `src/mypeice/agents/investment/sentiment_universe.py` | Tier 1/2/3 tradable universe constants |
| Create | `src/mypeice/agents/investment/sentiment_regime.py` | Layer 1 — MarketRegimeAgent |
| Create | `src/mypeice/agents/investment/sentiment_catalyst.py` | Layer 2 — CatalystScanner |
| Create | `src/mypeice/agents/investment/sentiment_divergence.py` | Layer 3 — SentimentDivergenceAgent (pure logic) |
| Create | `src/mypeice/agents/investment/sentiment_ranker.py` | Layer 4 — PremarketRanker (pure logic) |
| Create | `src/mypeice/agents/investment/sentiment_entry.py` | Layer 5 — EntryEngine (ORB + VWAP) |
| Create | `src/mypeice/agents/investment/sentiment_log.py` | SQLite signal persistence |
| Create | `src/mypeice/agents/investment/sentiment_harvester.py` | Orchestrator — wires all 5 layers |
| Modify | `src/mypeice/api/main.py` | Add 3 API routes |
| Create | `tests/test_sentiment_regime.py` | Tests for Layer 1 |
| Create | `tests/test_sentiment_catalyst.py` | Tests for Layer 2 |
| Create | `tests/test_sentiment_divergence.py` | Tests for Layer 3 |
| Create | `tests/test_sentiment_ranker.py` | Tests for Layer 4 |
| Create | `tests/test_sentiment_entry.py` | Tests for Layer 5 |
| Create | `tests/test_sentiment_harvester.py` | End-to-end orchestrator tests |
| Create | `tests/test_sentiment_log.py` | Signal persistence tests |

---

## Task 1: Models and Universe Constants

**Files:**
- Create: `src/mypeice/agents/investment/sentiment_models.py`
- Create: `src/mypeice/agents/investment/sentiment_universe.py`

- [ ] **Step 1: Write sentiment_models.py**

```python
# src/mypeice/agents/investment/sentiment_models.py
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
```

- [ ] **Step 2: Write sentiment_universe.py**

```python
# src/mypeice/agents/investment/sentiment_universe.py
from __future__ import annotations

TIER1_SENTIMENT: list[str] = ["TSLA", "PLTR", "CRDO", "COIN", "ARM", "SMCI", "WULF"]
TIER2_EVENT: list[str] = ["AVGO", "AMD", "MRVL", "ORCL", "NVDA", "META"]
TIER3_PROXY: list[str] = ["QQQ", "SOXX", "SMH"]

# Tier1 + Tier2 are tradable; Tier3 is confirmation-only
FULL_TRADABLE_UNIVERSE: list[str] = TIER1_SENTIMENT + TIER2_EVENT
```

- [ ] **Step 3: Write smoke test**

```python
# tests/test_sentiment_regime.py
from __future__ import annotations

import pytest
from mypeice.agents.investment.sentiment_models import (
    RegimeResult, CatalystSignal, SentimentDivergenceResult,
    PremarketRank, EntrySignal, SentimentHarvestRun,
)
from mypeice.agents.investment.sentiment_universe import (
    TIER1_SENTIMENT, TIER2_EVENT, FULL_TRADABLE_UNIVERSE,
)

AS_OF = "2026-06-02"


def _regime(score: int = 70, vix: float = 16.0, trade_allowed: bool = True,
            size_mult: float = 1.0) -> RegimeResult:
    return RegimeResult(
        as_of=AS_OF,
        market_regime="risk_on",
        trade_allowed=trade_allowed,
        regime_score=score,
        vix=vix,
        qqq_vs_50dma_pct=0.05,
        qqq_vs_200dma_pct=0.12,
        position_size_multiplier=size_mult,
        reason="test",
    )


def test_models_construct():
    r = _regime()
    assert r.trade_allowed is True
    assert r.regime_score == 70


def test_universe_tiers():
    assert "TSLA" in TIER1_SENTIMENT
    assert "NVDA" in TIER2_EVENT
    assert "QQQ" not in FULL_TRADABLE_UNIVERSE
    assert len(FULL_TRADABLE_UNIVERSE) == len(TIER1_SENTIMENT) + len(TIER2_EVENT)
```

- [ ] **Step 4: Run test**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_sentiment_regime.py::test_models_construct tests/test_sentiment_regime.py::test_universe_tiers -v
```

Expected: PASS (both tests)

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/sentiment_models.py \
        src/mypeice/agents/investment/sentiment_universe.py \
        tests/test_sentiment_regime.py
git commit -m "feat(sentiment): add models and universe constants for Sentiment Harvesting Agent"
```

---

## Task 2: Market Regime Agent (Layer 1)

**Files:**
- Create: `src/mypeice/agents/investment/sentiment_regime.py`
- Modify: `tests/test_sentiment_regime.py` (append tests)

The agent fetches QQQ (50/200DMA), SPY (change_pct), and VIX from `PriceService`/yfinance. Pure scoring logic is separated into a module-level `_score_regime(data)` function so it can be tested without I/O.

- [ ] **Step 1: Write failing tests (append to tests/test_sentiment_regime.py)**

```python
# Append to tests/test_sentiment_regime.py
from mypeice.agents.investment.sentiment_regime import _score_regime


def test_score_regime_risk_on():
    data = {
        "vix": 16.0,
        "qqq_above_50dma": True,
        "qqq_above_200dma": True,
        "qqq_vs_50dma_pct": 0.05,
        "qqq_vs_200dma_pct": 0.12,
        "spy_change_pct": 0.8,
    }
    score, regime, reason = _score_regime(data)
    assert score >= 65
    assert regime == "risk_on"
    assert "VIX" in reason


def test_score_regime_risk_off_low_score():
    data = {
        "vix": 32.0,
        "qqq_above_50dma": False,
        "qqq_above_200dma": False,
        "qqq_vs_50dma_pct": -0.08,
        "qqq_vs_200dma_pct": -0.15,
        "spy_change_pct": -1.2,
    }
    score, regime, reason = _score_regime(data)
    assert score < 40
    assert regime == "risk_off"


def test_score_regime_defensive_when_below_both_mas():
    data = {
        "vix": 24.0,
        "qqq_above_50dma": False,
        "qqq_above_200dma": False,
        "qqq_vs_50dma_pct": -0.02,
        "qqq_vs_200dma_pct": -0.05,
        "spy_change_pct": -0.2,
    }
    score, regime, reason = _score_regime(data)
    assert regime == "defensive"


def test_score_regime_vix_over_28_neutral_score():
    data = {
        "vix": 29.5,
        "qqq_above_50dma": True,
        "qqq_above_200dma": True,
        "qqq_vs_50dma_pct": 0.01,
        "qqq_vs_200dma_pct": 0.04,
        "spy_change_pct": 0.1,
    }
    score, regime, reason = _score_regime(data)
    assert 40 <= score < 65
    assert regime == "neutral"


def test_market_regime_agent_blocked_score():
    """MarketRegimeAgent.run() sets trade_allowed=False when score < 40."""
    from mypeice.agents.investment.sentiment_regime import MarketRegimeAgent

    class _MockPriceService:
        def get_price_range(self, ticker, start, end):
            closes = [100.0] * 250
            return [
                {"ticker": ticker, "date": f"2026-{i:06d}", "open": c, "high": c,
                 "low": c, "close": c, "volume": 1_000_000}
                for i, c in enumerate(closes, start=1)
            ]
        def get_current_price(self, ticker):
            return {"ticker": ticker, "price": 100.0, "change_pct": -1.5,
                    "volume": 500_000, "timestamp": "2026-06-02T12:00:00"}

    class _LowRegimeAgent(MarketRegimeAgent):
        def _fetch_macro_data(self):
            return {
                "vix": 35.0,
                "qqq_above_50dma": False,
                "qqq_above_200dma": False,
                "qqq_vs_50dma_pct": -0.10,
                "qqq_vs_200dma_pct": -0.18,
                "spy_change_pct": -2.0,
            }

    agent = _LowRegimeAgent(price_service=_MockPriceService())
    result = agent.run(as_of="2026-06-02")
    assert result.trade_allowed is False
    assert result.regime_score < 40


def test_market_regime_agent_vix_over_28_halves_size():
    from mypeice.agents.investment.sentiment_regime import MarketRegimeAgent

    class _HighVixAgent(MarketRegimeAgent):
        def _fetch_macro_data(self):
            return {
                "vix": 30.0,
                "qqq_above_50dma": True,
                "qqq_above_200dma": True,
                "qqq_vs_50dma_pct": 0.02,
                "qqq_vs_200dma_pct": 0.06,
                "spy_change_pct": 0.3,
            }

    result = _HighVixAgent().run(as_of="2026-06-02")
    assert result.position_size_multiplier == 0.5
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_sentiment_regime.py -v 2>&1 | head -30
```

Expected: `ModuleNotFoundError` or `ImportError` for `sentiment_regime`.

- [ ] **Step 3: Write sentiment_regime.py**

```python
# src/mypeice/agents/investment/sentiment_regime.py
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.sentiment_models import RegimeResult

_QQQ = "QQQ"
_SPY = "SPY"
_VIX_TICKER = "^VIX"


class MarketRegimeAgent:
    """Layer 1 — determines whether intraday trading is allowed.

    Run at 08:00 ET. Fetches QQQ (200d history for 50/200DMA), SPY
    (change_pct), and VIX. Pure scoring logic lives in _score_regime().
    """

    def __init__(self, price_service: PriceService | None = None) -> None:
        self.price_service = price_service or PriceService()

    def run(self, as_of: str | None = None) -> RegimeResult:
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        macro = self._fetch_macro_data()
        score, regime, reason = _score_regime(macro)
        vix = macro.get("vix")
        size_mult = 0.5 if (vix is not None and vix > 28) else 1.0
        return RegimeResult(
            as_of=today,
            market_regime=regime,
            trade_allowed=(score >= 40),
            regime_score=score,
            vix=vix,
            qqq_vs_50dma_pct=macro.get("qqq_vs_50dma_pct"),
            qqq_vs_200dma_pct=macro.get("qqq_vs_200dma_pct"),
            position_size_multiplier=size_mult,
            reason=reason,
        )

    def _fetch_macro_data(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        result["vix"] = self._fetch_vix()

        today_str = date.today().isoformat()
        start_str = (date.today() - timedelta(days=310)).isoformat()
        try:
            rows = self.price_service.get_price_range(_QQQ, start_str, today_str)
            if rows and len(rows) >= 2:
                closes = [float(r["close"]) for r in rows]
                last = closes[-1]
                if len(closes) >= 50:
                    ma50 = sum(closes[-50:]) / 50
                    result["qqq_above_50dma"] = last > ma50
                    result["qqq_vs_50dma_pct"] = round(last / ma50 - 1, 4)
                if len(closes) >= 200:
                    ma200 = sum(closes[-200:]) / 200
                    result["qqq_above_200dma"] = last > ma200
                    result["qqq_vs_200dma_pct"] = round(last / ma200 - 1, 4)
        except Exception:
            pass

        try:
            spy = self.price_service.get_current_price(_SPY)
            result["spy_change_pct"] = spy.get("change_pct") or 0.0
        except Exception:
            result["spy_change_pct"] = 0.0

        return result

    def _fetch_vix(self) -> float | None:
        try:
            yf = self.price_service._load_yfinance()
            hist = yf.download(
                _VIX_TICKER, period="3d", interval="1d",
                auto_adjust=True, progress=False,
            )
            if not hist.empty:
                closes = hist["Close"].dropna()
                if not closes.empty:
                    return round(float(closes.iloc[-1]), 2)
        except Exception:
            pass
        return None


def _score_regime(data: dict[str, Any]) -> tuple[int, str, str]:
    """Pure scoring function. Returns (score 0-100, regime label, reason string)."""
    score = 50
    reasons: list[str] = []

    vix = data.get("vix")
    if vix is not None:
        if vix < 18:
            score += 15
            reasons.append(f"VIX {vix:.1f} (low)")
        elif vix < 22:
            score += 8
            reasons.append(f"VIX {vix:.1f} (benign)")
        elif vix > 30:
            score -= 22
            reasons.append(f"VIX {vix:.1f} (very high)")
        elif vix > 25:
            score -= 12
            reasons.append(f"VIX {vix:.1f} (elevated)")
        else:
            reasons.append(f"VIX {vix:.1f}")

    above_50 = data.get("qqq_above_50dma")
    above_200 = data.get("qqq_above_200dma")

    if above_50 is True:
        score += 10
        reasons.append("QQQ above 50DMA")
    elif above_50 is False:
        score -= 10
        reasons.append("QQQ below 50DMA")

    if above_200 is True:
        score += 8
        reasons.append("QQQ above 200DMA")
    elif above_200 is False:
        score -= 8
        reasons.append("QQQ below 200DMA")

    spy_chg = float(data.get("spy_change_pct") or 0.0)
    if spy_chg > 0.5:
        score += 8
        reasons.append(f"SPY +{spy_chg:.1f}%")
    elif spy_chg > 0:
        score += 4
    elif spy_chg < -0.5:
        score -= 8
        reasons.append(f"SPY {spy_chg:.1f}%")
    elif spy_chg < 0:
        score -= 4

    score = max(0, min(100, score))

    defensive = (above_50 is False and above_200 is False)
    if score < 40:
        regime = "risk_off"
    elif score >= 65:
        regime = "risk_on"
    elif defensive:
        regime = "defensive"
    else:
        regime = "neutral"

    return score, regime, "; ".join(reasons) if reasons else "no macro signals"
```

- [ ] **Step 4: Run tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_sentiment_regime.py -v
```

Expected: all 8 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/sentiment_regime.py \
        tests/test_sentiment_regime.py
git commit -m "feat(sentiment): add Layer 1 MarketRegimeAgent with VIX/QQQ/SPY scoring"
```

---

## Task 3: Catalyst Scanner (Layer 2)

**Files:**
- Create: `src/mypeice/agents/investment/sentiment_catalyst.py`
- Create: `tests/test_sentiment_catalyst.py`

Uses the existing `EventCollector`/`EventClassifier` pipeline. For each ticker in the tradable universe, counts events by type to produce four 0–3 component scores, then combines them into a 0–100 `catalyst_score`.

- [ ] **Step 1: Write failing tests**

```python
# tests/test_sentiment_catalyst.py
from __future__ import annotations

import pytest
from mypeice.agents.investment.sentiment_catalyst import (
    CatalystScanner,
    _compute_catalyst_score,
    _score_ticker_events,
)
from mypeice.agents.investment.sentiment_models import CatalystSignal

AS_OF = "2026-06-02"


def test_compute_catalyst_score_all_zeros():
    assert _compute_catalyst_score(0, 0, 0, 0) == 0


def test_compute_catalyst_score_all_max():
    # 3+3+3+3 = 12, 12/12*100 = 100
    assert _compute_catalyst_score(3, 3, 3, 3) == 100


def test_compute_catalyst_score_partial():
    score = _compute_catalyst_score(2, 1, 0, 1)
    assert 0 < score < 100
    assert isinstance(score, int)


def test_score_ticker_events_no_events():
    sig = _score_ticker_events("TSLA", [], as_of=AS_OF)
    assert sig.ticker == "TSLA"
    assert sig.catalyst_score == 0
    assert sig.news_intensity == 0
    assert sig.analyst_intensity == 0


def test_score_ticker_events_analyst_upgrade():
    events = [
        {
            "event_type": "analyst_rating",
            "direction": "bullish",
            "affected_tickers": ["TSLA"],
            "headline": "Goldman upgrades TSLA to buy",
        },
        {
            "event_type": "analyst_price_target",
            "direction": "bullish",
            "affected_tickers": ["TSLA"],
            "headline": "Goldman raises TSLA target to 350",
        },
    ]
    sig = _score_ticker_events("TSLA", events, as_of=AS_OF)
    assert sig.analyst_intensity == 2
    assert sig.catalyst_score > 0


def test_score_ticker_events_earnings():
    events = [
        {
            "event_type": "earnings",
            "direction": "bullish",
            "affected_tickers": ["CRDO"],
            "headline": "CRDO beats EPS estimates",
        },
    ]
    sig = _score_ticker_events("CRDO", events, as_of=AS_OF)
    assert sig.earnings_surprise_prob == 1
    assert sig.catalyst_score > 0


def test_score_ticker_events_only_other_tickers_ignored():
    events = [
        {
            "event_type": "analyst_rating",
            "direction": "bullish",
            "affected_tickers": ["NVDA"],
            "headline": "NVDA upgraded",
        },
    ]
    sig = _score_ticker_events("TSLA", events, as_of=AS_OF)
    assert sig.analyst_intensity == 0
    assert sig.catalyst_score == 0


def test_catalyst_scanner_scan_returns_signal_per_ticker():
    """CatalystScanner.scan() returns one CatalystSignal per ticker, no I/O."""

    class _MockCollector:
        def collect_all(self):
            return [
                {
                    "event_type": "analyst_rating",
                    "direction": "bullish",
                    "affected_tickers": ["ARM"],
                    "headline": "ARM upgraded",
                },
            ]

    class _MockClassifier:
        def classify_many(self, events):
            return events  # already classified

    scanner = CatalystScanner(
        collector=_MockCollector(),
        classifier=_MockClassifier(),
    )
    signals = scanner.scan(["ARM", "WULF"], as_of=AS_OF)
    assert len(signals) == 2
    arm = next(s for s in signals if s.ticker == "ARM")
    wulf = next(s for s in signals if s.ticker == "WULF")
    assert arm.analyst_intensity >= 1
    assert wulf.catalyst_score == 0
```

- [ ] **Step 2: Run to verify failure**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_sentiment_catalyst.py -v 2>&1 | head -20
```

Expected: `ImportError` for `sentiment_catalyst`.

- [ ] **Step 3: Write sentiment_catalyst.py**

```python
# src/mypeice/agents/investment/sentiment_catalyst.py
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.event_classifier import EventClassifier
from mypeice.agents.investment.event_collector import EventCollector
from mypeice.agents.investment.sentiment_models import CatalystSignal
from mypeice.agents.investment.sentiment_universe import FULL_TRADABLE_UNIVERSE

_NEWS_TYPES = frozenset({"general_news", "product_launch", "competition",
                         "supply_chain", "litigation", "regulation"})
_ANALYST_TYPES = frozenset({"analyst_price_target", "analyst_rating"})
_EARNINGS_TYPES = frozenset({"earnings"})
_INSIDER_TYPES = frozenset({"insider_trade", "sec_filing"})


class CatalystScanner:
    """Layer 2 — detects stocks with abnormal information flow.

    Run at 08:15 ET. Uses EventCollector + EventClassifier for news,
    SEC filings, analyst events, and earnings. No social API: social
    activity spike is proxied from (news + insider) event volume.
    """

    def __init__(
        self,
        collector: Any | None = None,
        classifier: Any | None = None,
        universe: list[str] | None = None,
    ) -> None:
        self._collector = collector or EventCollector(
            core_tickers=FULL_TRADABLE_UNIVERSE,
            watchlist_tickers=[],
        )
        self._classifier = classifier or EventClassifier()
        self._universe = universe or FULL_TRADABLE_UNIVERSE

    def scan(
        self,
        universe: list[str] | None = None,
        as_of: str | None = None,
    ) -> list[CatalystSignal]:
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        tickers = universe or self._universe
        raw = self._collector.collect_all()
        classified = self._classifier.classify_many(raw)
        return [_score_ticker_events(t, classified, as_of=today) for t in tickers]


def _score_ticker_events(
    ticker: str,
    events: list[dict[str, Any]],
    as_of: str = "",
) -> CatalystSignal:
    ticker_events = [e for e in events if ticker in e.get("affected_tickers", [])]

    news_count = sum(1 for e in ticker_events if e.get("event_type") in _NEWS_TYPES)
    analyst_count = sum(1 for e in ticker_events if e.get("event_type") in _ANALYST_TYPES)
    earnings_count = sum(1 for e in ticker_events if e.get("event_type") in _EARNINGS_TYPES)
    insider_count = sum(1 for e in ticker_events if e.get("event_type") in _INSIDER_TYPES)

    news_intensity = min(3, news_count)
    analyst_intensity = min(3, analyst_count)
    earnings_surprise_prob = min(3, earnings_count)
    social_activity_spike = min(3, (news_count + insider_count + analyst_count) // 2)

    score = _compute_catalyst_score(
        news_intensity, analyst_intensity, earnings_surprise_prob, social_activity_spike,
    )
    reason = _build_reason(ticker_events[:3])
    return CatalystSignal(
        ticker=ticker,
        as_of=as_of,
        catalyst_score=score,
        reason=reason,
        news_intensity=news_intensity,
        analyst_intensity=analyst_intensity,
        earnings_surprise_prob=earnings_surprise_prob,
        social_activity_spike=social_activity_spike,
    )


def _compute_catalyst_score(n: int, a: int, e: int, s: int) -> int:
    total = n + a + e + s
    return min(100, round(total / 12 * 100))


def _build_reason(events: list[dict[str, Any]]) -> str:
    headlines = [e.get("headline", "") for e in events if e.get("headline")]
    return "; ".join(headlines[:3]) if headlines else "no catalyst detected"
```

- [ ] **Step 4: Run tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_sentiment_catalyst.py -v
```

Expected: all 8 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/sentiment_catalyst.py \
        tests/test_sentiment_catalyst.py
git commit -m "feat(sentiment): add Layer 2 CatalystScanner with event-pipeline scoring"
```

---

## Task 4: Sentiment Divergence Agent (Layer 3)

**Files:**
- Create: `src/mypeice/agents/investment/sentiment_divergence.py`
- Create: `tests/test_sentiment_divergence.py`

Pure logic. No I/O. Takes a `CatalystSignal` and four premarket primitives, returns `SentimentDivergenceResult`. The `emotion_gap` is the core metric: `sentiment_score - price_reaction_score`. Gap > 20 → long setup (narrative stronger than price). Gap < -20 → fade setup (price overreacted).

- [ ] **Step 1: Write failing tests**

```python
# tests/test_sentiment_divergence.py
from __future__ import annotations

import pytest
from mypeice.agents.investment.sentiment_divergence import SentimentDivergenceAgent
from mypeice.agents.investment.sentiment_models import CatalystSignal

AS_OF = "2026-06-02"


def _catalyst(ticker: str = "TSLA", score: int = 75) -> CatalystSignal:
    return CatalystSignal(
        ticker=ticker, as_of=AS_OF,
        catalyst_score=score, reason="test",
        news_intensity=2, analyst_intensity=2,
        earnings_surprise_prob=1, social_activity_spike=1,
    )


agent = SentimentDivergenceAgent()


def test_long_setup_when_sentiment_much_higher_than_price():
    # High catalyst score, small premarket move → narrative stronger than price
    result = agent.analyze(
        catalyst=_catalyst(score=80),
        premarket_return_pct=0.005,   # +0.5% premarket — tiny
        relative_volume=1.1,
        gap_size_pct=0.005,
        sector_return_pct=0.002,
    )
    assert result.direction == "long_setup"
    assert result.emotion_gap > 20


def test_fade_setup_when_price_already_exploded():
    # Modest catalyst, large premarket surge → price overreacted
    result = agent.analyze(
        catalyst=_catalyst(score=30),
        premarket_return_pct=0.12,    # +12% premarket
        relative_volume=4.0,
        gap_size_pct=0.12,
        sector_return_pct=0.01,
    )
    assert result.direction == "fade_setup"
    assert result.emotion_gap < -20


def test_neutral_when_balanced():
    result = agent.analyze(
        catalyst=_catalyst(score=50),
        premarket_return_pct=0.03,
        relative_volume=2.0,
        gap_size_pct=0.03,
        sector_return_pct=0.005,
    )
    assert result.direction == "neutral"
    assert -20 <= result.emotion_gap <= 20


def test_emotion_gap_formula():
    result = agent.analyze(
        catalyst=_catalyst(score=60),
        premarket_return_pct=0.02,
        relative_volume=1.5,
        gap_size_pct=0.02,
        sector_return_pct=0.003,
    )
    assert result.emotion_gap == pytest.approx(
        result.sentiment_score - result.price_reaction_score, abs=0.01
    )


def test_scores_bounded_0_to_100():
    result = agent.analyze(
        catalyst=_catalyst(score=100),
        premarket_return_pct=0.30,
        relative_volume=10.0,
        gap_size_pct=0.30,
        sector_return_pct=0.05,
    )
    assert 0 <= result.sentiment_score <= 100
    assert 0 <= result.price_reaction_score <= 100


def test_ticker_and_date_propagated():
    result = agent.analyze(
        catalyst=_catalyst(ticker="CRDO", score=70),
        premarket_return_pct=0.01,
        relative_volume=1.2,
        gap_size_pct=0.01,
        sector_return_pct=0.001,
    )
    assert result.ticker == "CRDO"
    assert result.as_of == AS_OF
```

- [ ] **Step 2: Verify they fail**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_sentiment_divergence.py -v 2>&1 | head -10
```

Expected: `ImportError`.

- [ ] **Step 3: Write sentiment_divergence.py**

```python
# src/mypeice/agents/investment/sentiment_divergence.py
from __future__ import annotations

from mypeice.agents.investment.sentiment_models import CatalystSignal, SentimentDivergenceResult

_LONG_SETUP_THRESHOLD = 20.0
_FADE_SETUP_THRESHOLD = -20.0


class SentimentDivergenceAgent:
    """Layer 3 — measures mismatch between narrative and price.

    Pure logic, no I/O. Caller provides premarket price action primitives.
    sentiment_score proxies from catalyst_score (no live social API).
    price_reaction_score is a weighted sum of premarket move, volume, gap, sector.
    emotion_gap = sentiment_score - price_reaction_score.
    """

    def analyze(
        self,
        catalyst: CatalystSignal,
        premarket_return_pct: float,
        relative_volume: float,
        gap_size_pct: float,
        sector_return_pct: float = 0.0,
    ) -> SentimentDivergenceResult:
        sentiment_score = float(catalyst.catalyst_score)
        price_reaction_score = _compute_price_reaction(
            premarket_return_pct, relative_volume, gap_size_pct, sector_return_pct,
        )
        emotion_gap = sentiment_score - price_reaction_score
        direction = _classify_direction(emotion_gap)
        return SentimentDivergenceResult(
            ticker=catalyst.ticker,
            as_of=catalyst.as_of,
            sentiment_score=round(sentiment_score, 2),
            price_reaction_score=round(price_reaction_score, 2),
            emotion_gap=round(emotion_gap, 2),
            direction=direction,
        )


def _compute_price_reaction(
    premarket_return_pct: float,
    relative_volume: float,
    gap_size_pct: float,
    sector_return_pct: float,
) -> float:
    # Up to 40 pts: size of the premarket move (caps at ±10%)
    move_pts = min(40.0, abs(premarket_return_pct) * 400)
    # Up to 30 pts: volume surge above baseline (3x → 30 pts)
    vol_pts = min(30.0, max(0.0, relative_volume - 1.0) * 15)
    # Up to 20 pts: gap size from prior close (10% gap → 20 pts)
    gap_pts = min(20.0, gap_size_pct * 200)
    # Up to 10 pts: sector momentum proxy (2% sector → 10 pts)
    sector_pts = min(10.0, abs(sector_return_pct) * 500)
    return min(100.0, move_pts + vol_pts + gap_pts + sector_pts)


def _classify_direction(emotion_gap: float) -> str:
    if emotion_gap > _LONG_SETUP_THRESHOLD:
        return "long_setup"
    if emotion_gap < _FADE_SETUP_THRESHOLD:
        return "fade_setup"
    return "neutral"
```

- [ ] **Step 4: Run tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_sentiment_divergence.py -v
```

Expected: all 6 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/sentiment_divergence.py \
        tests/test_sentiment_divergence.py
git commit -m "feat(sentiment): add Layer 3 SentimentDivergenceAgent (emotion_gap = sentiment - price_reaction)"
```

---

## Task 5: Premarket Ranker (Layer 4)

**Files:**
- Create: `src/mypeice/agents/investment/sentiment_ranker.py`
- Create: `tests/test_sentiment_ranker.py`

Pure logic. Ranks `SentimentDivergenceResult` objects by composite score (50% emotion_gap normalized, 50% catalyst_score normalized). Returns top-N `PremarketRank` objects sorted descending.

- [ ] **Step 1: Write failing tests**

```python
# tests/test_sentiment_ranker.py
from __future__ import annotations

import pytest
from mypeice.agents.investment.sentiment_ranker import PremarketRanker
from mypeice.agents.investment.sentiment_models import (
    CatalystSignal, SentimentDivergenceResult,
)

AS_OF = "2026-06-02"


def _div(ticker: str, emotion_gap: float, direction: str = "long_setup",
         catalyst_score: int = 50) -> SentimentDivergenceResult:
    return SentimentDivergenceResult(
        ticker=ticker, as_of=AS_OF,
        sentiment_score=float(catalyst_score),
        price_reaction_score=float(catalyst_score) - emotion_gap,
        emotion_gap=emotion_gap,
        direction=direction,
    )


def _cat(ticker: str, score: int = 50) -> CatalystSignal:
    return CatalystSignal(
        ticker=ticker, as_of=AS_OF, catalyst_score=score,
        reason="test", news_intensity=1, analyst_intensity=1,
        earnings_surprise_prob=0, social_activity_spike=0,
    )


ranker = PremarketRanker()


def test_rank_returns_top_5():
    divs = [_div(f"T{i}", float(i * 5)) for i in range(10)]
    cats = [_cat(f"T{i}", score=50) for i in range(10)]
    ranked = ranker.rank(divs, cats, top_n=5)
    assert len(ranked) == 5


def test_rank_order_descending_by_composite():
    divs = [
        _div("HIGH", emotion_gap=60, direction="long_setup"),
        _div("LOW", emotion_gap=5, direction="neutral"),
        _div("MED", emotion_gap=30, direction="long_setup"),
    ]
    cats = [_cat("HIGH", 80), _cat("LOW", 20), _cat("MED", 50)]
    ranked = ranker.rank(divs, cats, top_n=3)
    tickers = [r.ticker for r in ranked]
    assert tickers.index("HIGH") < tickers.index("MED")
    assert tickers.index("MED") < tickers.index("LOW")


def test_rank_assigns_sequential_rank_numbers():
    divs = [_div(f"T{i}", float(i * 10)) for i in range(3)]
    cats = [_cat(f"T{i}") for i in range(3)]
    ranked = ranker.rank(divs, cats, top_n=3)
    assert [r.rank for r in ranked] == [1, 2, 3]


def test_rank_fewer_candidates_than_top_n():
    divs = [_div("ONLY", emotion_gap=40)]
    cats = [_cat("ONLY", 60)]
    ranked = ranker.rank(divs, cats, top_n=5)
    assert len(ranked) == 1
    assert ranked[0].rank == 1


def test_rank_composite_score_bounded_0_1():
    divs = [_div("BIG", emotion_gap=100, direction="long_setup")]
    cats = [_cat("BIG", 100)]
    ranked = ranker.rank(divs, cats, top_n=1)
    assert 0.0 <= ranked[0].composite_score <= 1.0


def test_rank_propagates_direction_and_gap():
    divs = [_div("ARM", emotion_gap=45, direction="long_setup")]
    cats = [_cat("ARM", 70)]
    ranked = ranker.rank(divs, cats, top_n=1)
    assert ranked[0].direction == "long_setup"
    assert ranked[0].emotion_gap == 45.0
    assert ranked[0].catalyst_score == 70
```

- [ ] **Step 2: Verify failure**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_sentiment_ranker.py -v 2>&1 | head -10
```

Expected: `ImportError`.

- [ ] **Step 3: Write sentiment_ranker.py**

```python
# src/mypeice/agents/investment/sentiment_ranker.py
from __future__ import annotations

from mypeice.agents.investment.sentiment_models import (
    CatalystSignal,
    PremarketRank,
    SentimentDivergenceResult,
)


class PremarketRanker:
    """Layer 4 — ranks divergence candidates by composite score.

    Run at 09:15 ET. Composite = 50% normalized emotion_gap + 50% normalized
    catalyst_score. Returns top-N ranked as PremarketRank list.
    """

    def rank(
        self,
        divergences: list[SentimentDivergenceResult],
        catalysts: list[CatalystSignal],
        top_n: int = 5,
    ) -> list[PremarketRank]:
        cat_by_ticker = {c.ticker: c for c in catalysts}
        scored: list[tuple[float, SentimentDivergenceResult]] = []
        for div in divergences:
            cat = cat_by_ticker.get(div.ticker)
            composite = _composite_score(div.emotion_gap, cat.catalyst_score if cat else 0)
            scored.append((composite, div))

        scored.sort(key=lambda x: x[0], reverse=True)
        top = scored[:top_n]

        result = []
        for rank_num, (composite, div) in enumerate(top, start=1):
            cat = cat_by_ticker.get(div.ticker)
            result.append(PremarketRank(
                ticker=div.ticker,
                as_of=div.as_of,
                rank=rank_num,
                composite_score=round(composite, 4),
                emotion_gap=div.emotion_gap,
                catalyst_score=cat.catalyst_score if cat else 0,
                direction=div.direction,
            ))
        return result


def _composite_score(emotion_gap: float, catalyst_score: int) -> float:
    # emotion_gap is roughly -100..100; normalize to 0..1
    gap_norm = (emotion_gap + 100.0) / 200.0
    cat_norm = catalyst_score / 100.0
    return max(0.0, min(1.0, 0.5 * gap_norm + 0.5 * cat_norm))
```

- [ ] **Step 4: Run tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_sentiment_ranker.py -v
```

Expected: all 6 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/sentiment_ranker.py \
        tests/test_sentiment_ranker.py
git commit -m "feat(sentiment): add Layer 4 PremarketRanker with composite emotion_gap+catalyst scoring"
```

---

## Task 6: Entry Engine (Layer 5)

**Files:**
- Create: `src/mypeice/agents/investment/sentiment_entry.py`
- Create: `tests/test_sentiment_entry.py`

Computes Opening Range (first 15 min = 3×5m bars) and VWAP from intraday bars. Fires `orb_long` when price breaks above OR_High AND is above VWAP AND volume confirms. Fires `orb_short` on the mirror pattern. Always produces `executed=False` in signal-only mode. The `_get_intraday_bars` method is injectable for tests.

- [ ] **Step 1: Write failing tests**

```python
# tests/test_sentiment_entry.py
from __future__ import annotations

import pytest
from mypeice.agents.investment.sentiment_entry import EntryEngine, _compute_or, _compute_vwap
from mypeice.agents.investment.sentiment_models import EntrySignal, PremarketRank, RegimeResult

AS_OF = "2026-06-02"


def _regime(trade_allowed: bool = True, size_mult: float = 1.0) -> RegimeResult:
    return RegimeResult(
        as_of=AS_OF, market_regime="risk_on", trade_allowed=trade_allowed,
        regime_score=72, vix=16.0, qqq_vs_50dma_pct=0.05,
        qqq_vs_200dma_pct=0.12, position_size_multiplier=size_mult, reason="test",
    )


def _rank(ticker: str = "TSLA", direction: str = "long_setup") -> PremarketRank:
    return PremarketRank(
        ticker=ticker, as_of=AS_OF, rank=1,
        composite_score=0.75, emotion_gap=40.0, catalyst_score=70,
        direction=direction,
    )


def _bars(
    or_high: float = 200.0,
    or_low: float = 190.0,
    current_close: float = 202.0,
    current_volume: int = 3_000_000,
    base_volume: int = 1_000_000,
) -> list[dict]:
    """Generate mock 5m bars: 3 opening range bars + 1 breakout bar."""
    return [
        {"time": "09:30", "open": 195.0, "high": or_high, "low": or_low,
         "close": 195.0, "volume": base_volume},
        {"time": "09:35", "open": 195.0, "high": 198.0, "low": 193.0,
         "close": 196.0, "volume": base_volume},
        {"time": "09:40", "open": 196.0, "high": 199.0, "low": 194.0,
         "close": 197.0, "volume": base_volume},
        # Breakout bar at 09:45
        {"time": "09:45", "open": 197.0, "high": current_close + 1.0,
         "low": 196.0, "close": current_close, "volume": current_volume},
    ]


def test_compute_or():
    bars = _bars(or_high=202.0, or_low=191.0)
    high, low = _compute_or(bars)
    assert high == 202.0
    assert low == 191.0


def test_compute_vwap_positive():
    bars = _bars()
    vwap = _compute_vwap(bars)
    assert vwap > 0


def test_orb_long_signal():
    """Price breaks above OR_High, above VWAP, volume confirms → orb_long."""
    bars = _bars(or_high=200.0, or_low=190.0, current_close=202.0,
                 current_volume=3_000_000, base_volume=800_000)
    engine = EntryEngine(_bars_provider=lambda _: bars)
    signal = engine.evaluate("TSLA", _regime(), _rank(direction="long_setup"))
    assert signal.signal_type == "orb_long"
    assert signal.executed is False
    assert signal.mode == "signal_only"


def test_orb_short_signal():
    """Price breaks below OR_Low, below VWAP, volume confirms → orb_short."""
    bars = _bars(or_high=200.0, or_low=190.0, current_close=188.0,
                 current_volume=3_000_000, base_volume=800_000)
    engine = EntryEngine(_bars_provider=lambda _: bars)
    signal = engine.evaluate("TSLA", _regime(), _rank(direction="fade_setup"))
    assert signal.signal_type == "orb_short"


def test_no_signal_when_price_inside_range():
    bars = _bars(or_high=200.0, or_low=190.0, current_close=195.0)
    engine = EntryEngine(_bars_provider=lambda _: bars)
    signal = engine.evaluate("TSLA", _regime(), _rank())
    assert signal.signal_type == "no_signal"


def test_no_signal_when_regime_blocked():
    bars = _bars(or_high=200.0, or_low=190.0, current_close=202.0,
                 current_volume=3_000_000, base_volume=800_000)
    engine = EntryEngine(_bars_provider=lambda _: bars)
    signal = engine.evaluate("TSLA", _regime(trade_allowed=False), _rank())
    assert signal.signal_type == "no_signal"


def test_no_signal_when_insufficient_bars():
    engine = EntryEngine(_bars_provider=lambda _: [])
    signal = engine.evaluate("TSLA", _regime(), _rank())
    assert signal.signal_type == "no_signal"


def test_position_size_multiplier_propagated():
    bars = _bars(or_high=200.0, or_low=190.0, current_close=202.0,
                 current_volume=3_000_000, base_volume=800_000)
    engine = EntryEngine(_bars_provider=lambda _: bars)
    signal = engine.evaluate("TSLA", _regime(size_mult=0.5), _rank())
    assert signal.position_size_multiplier == 0.5


def test_or_high_low_set_on_no_signal():
    bars = _bars(or_high=200.0, or_low=190.0, current_close=195.0)
    engine = EntryEngine(_bars_provider=lambda _: bars)
    signal = engine.evaluate("TSLA", _regime(), _rank())
    assert signal.or_high == 200.0
    assert signal.or_low == 190.0
```

- [ ] **Step 2: Verify failure**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_sentiment_entry.py -v 2>&1 | head -10
```

Expected: `ImportError`.

- [ ] **Step 3: Write sentiment_entry.py**

```python
# src/mypeice/agents/investment/sentiment_entry.py
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.sentiment_models import EntrySignal, PremarketRank, RegimeResult

_OR_BARS = 3          # first 3 bars of 5m data = 15-minute opening range
_VOL_CONFIRM_RATIO = 1.5


class EntryEngine:
    """Layer 5 — Opening Range Breakout + VWAP filter.

    Run 09:30–10:00 ET. Uses first 15 min (3 bars of 5m data) to establish
    the Opening Range. Fires orb_long / orb_short when price breaks out with
    VWAP and volume confirmation. Always signal_only (executed=False).

    _bars_provider is injected in tests to avoid live market calls.
    """

    def __init__(
        self,
        price_service: PriceService | None = None,
        _bars_provider: Callable[[str], list[dict[str, Any]]] | None = None,
    ) -> None:
        self.price_service = price_service or PriceService()
        self._bars_provider = _bars_provider

    def evaluate(
        self,
        ticker: str,
        regime: RegimeResult,
        rank: PremarketRank,
        as_of: str | None = None,
    ) -> EntrySignal:
        today = as_of or datetime.now(timezone.utc).date().isoformat()

        if not regime.trade_allowed:
            return _no_signal(ticker, today, regime.position_size_multiplier)

        bars = self._get_intraday_bars(ticker)
        if len(bars) < _OR_BARS + 1:
            return _no_signal(ticker, today, regime.position_size_multiplier)

        or_high, or_low = _compute_or(bars)
        vwap = _compute_vwap(bars)
        current_bar = bars[-1]
        current_close = float(current_bar["close"])
        vol_ok = _volume_confirms(bars)

        if (current_close > or_high and current_close > vwap
                and rank.direction == "long_setup" and vol_ok):
            signal_type = "orb_long"
        elif (current_close < or_low and current_close < vwap
              and rank.direction == "fade_setup" and vol_ok):
            signal_type = "orb_short"
        else:
            signal_type = "no_signal"

        return EntrySignal(
            ticker=ticker,
            as_of=today,
            signal_type=signal_type,
            entry_price=round(current_close, 4) if signal_type != "no_signal" else None,
            or_high=round(or_high, 4),
            or_low=round(or_low, 4),
            vwap=round(vwap, 4),
            vwap_confirms=(current_close > vwap),
            volume_confirms=vol_ok,
            position_size_multiplier=regime.position_size_multiplier,
        )

    def _get_intraday_bars(self, ticker: str) -> list[dict[str, Any]]:
        if self._bars_provider is not None:
            return self._bars_provider(ticker)
        return self._fetch_live_bars(ticker)

    def _fetch_live_bars(self, ticker: str) -> list[dict[str, Any]]:
        try:
            yf = self.price_service._load_yfinance()
            hist = yf.download(
                ticker, period="1d", interval="5m",
                auto_adjust=True, progress=False,
            )
            if hist.empty:
                return []
            rows = []
            for idx, row in hist.iterrows():
                rows.append({
                    "time": idx.strftime("%H:%M"),
                    "open": round(float(row["Open"]), 4),
                    "high": round(float(row["High"]), 4),
                    "low": round(float(row["Low"]), 4),
                    "close": round(float(row["Close"]), 4),
                    "volume": int(row["Volume"]),
                })
            return rows
        except Exception:
            return []


def _compute_or(bars: list[dict[str, Any]]) -> tuple[float, float]:
    or_bars = bars[:_OR_BARS]
    or_high = max(float(b["high"]) for b in or_bars)
    or_low = min(float(b["low"]) for b in or_bars)
    return or_high, or_low


def _compute_vwap(bars: list[dict[str, Any]]) -> float:
    total_pv = sum((b["high"] + b["low"] + b["close"]) / 3 * b["volume"] for b in bars)
    total_v = sum(b["volume"] for b in bars)
    return round(total_pv / total_v, 4) if total_v > 0 else 0.0


def _volume_confirms(bars: list[dict[str, Any]]) -> bool:
    if len(bars) < 2:
        return False
    prior_vols = [int(b["volume"]) for b in bars[:-1]]
    avg_prior = sum(prior_vols) / len(prior_vols)
    last_vol = int(bars[-1]["volume"])
    return last_vol > avg_prior * _VOL_CONFIRM_RATIO


def _no_signal(ticker: str, as_of: str, size_mult: float) -> EntrySignal:
    return EntrySignal(
        ticker=ticker, as_of=as_of, signal_type="no_signal",
        entry_price=None, or_high=None, or_low=None, vwap=None,
        vwap_confirms=False, volume_confirms=False,
        position_size_multiplier=size_mult,
    )
```

- [ ] **Step 4: Run tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_sentiment_entry.py -v
```

Expected: all 9 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/sentiment_entry.py \
        tests/test_sentiment_entry.py
git commit -m "feat(sentiment): add Layer 5 EntryEngine with ORB + VWAP filter (signal-only)"
```

---

## Task 7: Signal Persistence

**Files:**
- Create: `src/mypeice/agents/investment/sentiment_log.py`
- Create: `tests/test_sentiment_log.py`

Saves `SentimentHarvestRun` to a new SQLite table `sentiment_signals`. One row per entry signal; if no entry signals are present (pre-market run), falls back to one row per ranked candidate with `signal_type="pre_market_only"`. Provides `list_signals(days)` for the API.

- [ ] **Step 1: Write failing tests**

```python
# tests/test_sentiment_log.py
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest
from mypeice.agents.investment.sentiment_log import SentimentSignalLog
from mypeice.agents.investment.sentiment_models import (
    CatalystSignal, EntrySignal, PremarketRank,
    RegimeResult, SentimentDivergenceResult, SentimentHarvestRun,
)
from mypeice.agents.investment.storage import InvestmentStore

AS_OF = "2026-06-02"


def _make_store() -> InvestmentStore:
    tmp = tempfile.mktemp(suffix=".db")
    return InvestmentStore(db_path=tmp)


def _regime() -> RegimeResult:
    return RegimeResult(
        as_of=AS_OF, market_regime="risk_on", trade_allowed=True,
        regime_score=72, vix=16.0, qqq_vs_50dma_pct=0.05,
        qqq_vs_200dma_pct=0.12, position_size_multiplier=1.0, reason="test",
    )


def _entry_signal(ticker: str, stype: str = "orb_long") -> EntrySignal:
    return EntrySignal(
        ticker=ticker, as_of=AS_OF, signal_type=stype,
        entry_price=100.0, or_high=102.0, or_low=98.0, vwap=100.5,
        vwap_confirms=True, volume_confirms=True,
        position_size_multiplier=1.0,
    )


def _rank(ticker: str) -> PremarketRank:
    return PremarketRank(
        ticker=ticker, as_of=AS_OF, rank=1,
        composite_score=0.75, emotion_gap=40.0,
        catalyst_score=70, direction="long_setup",
    )


def _run(entry_signals=None, ranked=None) -> SentimentHarvestRun:
    return SentimentHarvestRun(
        as_of=AS_OF,
        generated_at="2026-06-02T08:00:00Z",
        regime=_regime(),
        catalysts=[],
        divergences=[],
        ranked=ranked or [],
        entry_signals=entry_signals or [],
    )


def test_save_entry_signals_persists_rows():
    store = _make_store()
    log = SentimentSignalLog(store=store)
    run = _run(entry_signals=[_entry_signal("TSLA"), _entry_signal("CRDO", "orb_short")])
    log.save_run(run)
    rows = log.list_signals(days=7)
    assert len(rows) == 2
    tickers = {r["ticker"] for r in rows}
    assert "TSLA" in tickers
    assert "CRDO" in tickers


def test_save_pre_market_only_when_no_entry_signals():
    store = _make_store()
    log = SentimentSignalLog(store=store)
    run = _run(ranked=[_rank("ARM"), _rank("PLTR")])
    log.save_run(run)
    rows = log.list_signals(days=7)
    assert len(rows) == 2
    assert all(r["signal_type"] == "pre_market_only" for r in rows)


def test_list_signals_filters_by_days():
    store = _make_store()
    log = SentimentSignalLog(store=store)
    run = _run(entry_signals=[_entry_signal("TSLA")])
    log.save_run(run)
    rows_7 = log.list_signals(days=7)
    rows_0 = log.list_signals(days=0)
    assert len(rows_7) == 1
    assert len(rows_0) == 0


def test_executed_always_false():
    store = _make_store()
    log = SentimentSignalLog(store=store)
    run = _run(entry_signals=[_entry_signal("NVDA")])
    log.save_run(run)
    rows = log.list_signals(days=7)
    assert rows[0]["executed"] == 0


def test_raw_json_stored():
    store = _make_store()
    log = SentimentSignalLog(store=store)
    run = _run(entry_signals=[_entry_signal("META")])
    log.save_run(run)
    rows = log.list_signals(days=7)
    raw = json.loads(rows[0]["raw_json"])
    assert raw["ticker"] == "META"
```

- [ ] **Step 2: Verify failure**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_sentiment_log.py -v 2>&1 | head -10
```

Expected: `ImportError`.

- [ ] **Step 3: Write sentiment_log.py**

```python
# src/mypeice/agents/investment/sentiment_log.py
from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.sentiment_models import (
    EntrySignal, PremarketRank, SentimentHarvestRun,
)
from mypeice.agents.investment.storage import InvestmentStore

_TABLE = "sentiment_signals"


class SentimentSignalLog:
    """Append-only SQLite log for Sentiment Harvester runs.

    One row per EntrySignal. Falls back to one row per PremarketRank with
    signal_type='pre_market_only' when no entry signals are available.
    """

    def __init__(self, store: InvestmentStore | None = None) -> None:
        self.store = store or InvestmentStore()
        self._ensure_schema()

    def save_run(self, run: SentimentHarvestRun) -> None:
        rows = _rows_from_run(run)
        with self.store.connect() as conn:
            conn.executemany(
                f"""
                INSERT OR REPLACE INTO {_TABLE}
                    (id, as_of, generated_at, ticker, signal_type, catalyst_score,
                     emotion_gap, direction, regime_score, trade_allowed, entry_price,
                     or_high, or_low, vwap, position_size_multiplier, mode, executed, raw_json)
                VALUES
                    (:id, :as_of, :generated_at, :ticker, :signal_type, :catalyst_score,
                     :emotion_gap, :direction, :regime_score, :trade_allowed, :entry_price,
                     :or_high, :or_low, :vwap, :position_size_multiplier, :mode, :executed, :raw_json)
                """,
                rows,
            )

    def list_signals(self, days: int = 7) -> list[dict[str, Any]]:
        cutoff = (date.today() - timedelta(days=days)).isoformat()
        with self.store.connect() as conn:
            cur = conn.execute(
                f"SELECT * FROM {_TABLE} WHERE as_of > ? ORDER BY as_of DESC, ticker ASC",
                (cutoff,),
            )
            return [dict(row) for row in cur.fetchall()]

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            conn.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {_TABLE} (
                    id TEXT PRIMARY KEY,
                    as_of TEXT NOT NULL,
                    generated_at TEXT NOT NULL,
                    ticker TEXT NOT NULL,
                    signal_type TEXT NOT NULL,
                    catalyst_score INTEGER,
                    emotion_gap REAL,
                    direction TEXT,
                    regime_score INTEGER,
                    trade_allowed INTEGER,
                    entry_price REAL,
                    or_high REAL,
                    or_low REAL,
                    vwap REAL,
                    position_size_multiplier REAL,
                    mode TEXT NOT NULL DEFAULT 'signal_only',
                    executed INTEGER NOT NULL DEFAULT 0,
                    raw_json TEXT NOT NULL
                )
                """
            )


def _rows_from_run(run: SentimentHarvestRun) -> list[dict[str, Any]]:
    if run.entry_signals:
        return [_entry_signal_row(run, sig) for sig in run.entry_signals]
    return [_premarket_rank_row(run, rank) for rank in run.ranked]


def _entry_signal_row(run: SentimentHarvestRun, sig: EntrySignal) -> dict[str, Any]:
    raw = {
        "ticker": sig.ticker,
        "signal_type": sig.signal_type,
        "entry_price": sig.entry_price,
        "or_high": sig.or_high,
        "or_low": sig.or_low,
        "vwap": sig.vwap,
        "regime_score": run.regime.regime_score,
        "emotion_gap": None,
        "direction": None,
    }
    # enrich with divergence data if available
    for div in run.divergences:
        if div.ticker == sig.ticker:
            raw["emotion_gap"] = div.emotion_gap
            raw["direction"] = div.direction
            break
    cat_score = None
    for cat in run.catalysts:
        if cat.ticker == sig.ticker:
            cat_score = cat.catalyst_score
            break
    return {
        "id": f"{run.as_of}_{sig.ticker}_{sig.signal_type}",
        "as_of": run.as_of,
        "generated_at": run.generated_at,
        "ticker": sig.ticker,
        "signal_type": sig.signal_type,
        "catalyst_score": cat_score,
        "emotion_gap": raw["emotion_gap"],
        "direction": raw["direction"],
        "regime_score": run.regime.regime_score,
        "trade_allowed": int(run.regime.trade_allowed),
        "entry_price": sig.entry_price,
        "or_high": sig.or_high,
        "or_low": sig.or_low,
        "vwap": sig.vwap,
        "position_size_multiplier": sig.position_size_multiplier,
        "mode": sig.mode,
        "executed": int(sig.executed),
        "raw_json": json.dumps(raw),
    }


def _premarket_rank_row(run: SentimentHarvestRun, rank: PremarketRank) -> dict[str, Any]:
    raw = {
        "ticker": rank.ticker,
        "signal_type": "pre_market_only",
        "rank": rank.rank,
        "composite_score": rank.composite_score,
        "emotion_gap": rank.emotion_gap,
        "direction": rank.direction,
        "catalyst_score": rank.catalyst_score,
        "regime_score": run.regime.regime_score,
    }
    return {
        "id": f"{run.as_of}_{rank.ticker}_pre_market",
        "as_of": run.as_of,
        "generated_at": run.generated_at,
        "ticker": rank.ticker,
        "signal_type": "pre_market_only",
        "catalyst_score": rank.catalyst_score,
        "emotion_gap": rank.emotion_gap,
        "direction": rank.direction,
        "regime_score": run.regime.regime_score,
        "trade_allowed": int(run.regime.trade_allowed),
        "entry_price": None,
        "or_high": None,
        "or_low": None,
        "vwap": None,
        "position_size_multiplier": run.regime.position_size_multiplier,
        "mode": "signal_only",
        "executed": 0,
        "raw_json": json.dumps(raw),
    }
```

- [ ] **Step 4: Run tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_sentiment_log.py -v
```

Expected: all 5 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/sentiment_log.py \
        tests/test_sentiment_log.py
git commit -m "feat(sentiment): add SentimentSignalLog for SQLite signal persistence"
```

---

## Task 8: Sentiment Harvester (Orchestrator)

**Files:**
- Create: `src/mypeice/agents/investment/sentiment_harvester.py`
- Create: `tests/test_sentiment_harvester.py`

Orchestrates all 5 layers. All dependencies are constructor-injected (defaulting to real instances) so tests can pass mock implementations. The `_fetch_premarket_stats(ticker)` helper fetches change_pct, volume, and relative volume from `PriceService` to feed into `SentimentDivergenceAgent.analyze()`.

- [ ] **Step 1: Write failing tests**

```python
# tests/test_sentiment_harvester.py
from __future__ import annotations

from typing import Any
import pytest

from mypeice.agents.investment.sentiment_harvester import SentimentHarvester
from mypeice.agents.investment.sentiment_models import (
    CatalystSignal, EntrySignal, PremarketRank,
    RegimeResult, SentimentDivergenceResult,
)

AS_OF = "2026-06-02"


def _regime(trade_allowed: bool = True) -> RegimeResult:
    return RegimeResult(
        as_of=AS_OF, market_regime="risk_on", trade_allowed=trade_allowed,
        regime_score=72, vix=16.0, qqq_vs_50dma_pct=0.05,
        qqq_vs_200dma_pct=0.12, position_size_multiplier=1.0, reason="test",
    )


class _MockRegimeAgent:
    def __init__(self, regime: RegimeResult):
        self._regime = regime
    def run(self, as_of=None):
        return self._regime


class _MockCatalystScanner:
    def __init__(self, signals: list):
        self._signals = signals
    def scan(self, universe=None, as_of=None):
        return self._signals


class _MockDivergenceAgent:
    def __init__(self, results: dict):
        self._results = results  # ticker → SentimentDivergenceResult
    def analyze(self, catalyst, premarket_return_pct, relative_volume,
                gap_size_pct, sector_return_pct=0.0):
        ticker = catalyst.ticker
        if ticker in self._results:
            return self._results[ticker]
        return SentimentDivergenceResult(
            ticker=ticker, as_of=AS_OF,
            sentiment_score=50.0, price_reaction_score=30.0,
            emotion_gap=20.0, direction="neutral",
        )


class _MockRanker:
    def __init__(self, ranked: list):
        self._ranked = ranked
    def rank(self, divergences, catalysts, top_n=5):
        return self._ranked


class _MockEntryEngine:
    def __init__(self, signal_type: str = "no_signal"):
        self._type = signal_type
    def evaluate(self, ticker, regime, rank, as_of=None):
        return EntrySignal(
            ticker=ticker, as_of=AS_OF, signal_type=self._type,
            entry_price=100.0 if self._type != "no_signal" else None,
            or_high=102.0, or_low=98.0, vwap=100.5,
            vwap_confirms=(self._type != "no_signal"),
            volume_confirms=(self._type != "no_signal"),
            position_size_multiplier=1.0,
        )


class _MockPriceService:
    def get_current_price(self, ticker: str) -> dict[str, Any]:
        return {"ticker": ticker, "price": 100.0, "change_pct": 1.5,
                "volume": 2_000_000, "timestamp": "2026-06-02T09:00:00"}
    def get_price_range(self, ticker: str, start: str, end: str) -> list[dict[str, Any]]:
        return [{"ticker": ticker, "date": f"2026-05-{i:02d}", "open": 98.0,
                 "high": 101.0, "low": 97.0, "close": 100.0, "volume": 1_000_000}
                for i in range(1, 22)]


def _make_cat(ticker: str) -> CatalystSignal:
    return CatalystSignal(
        ticker=ticker, as_of=AS_OF, catalyst_score=65, reason="test",
        news_intensity=2, analyst_intensity=1, earnings_surprise_prob=1,
        social_activity_spike=1,
    )


def _make_rank(ticker: str) -> PremarketRank:
    return PremarketRank(
        ticker=ticker, as_of=AS_OF, rank=1, composite_score=0.72,
        emotion_gap=35.0, catalyst_score=65, direction="long_setup",
    )


def test_early_exit_when_regime_blocked():
    harvester = SentimentHarvester(
        regime_agent=_MockRegimeAgent(_regime(trade_allowed=False)),
        catalyst_scanner=_MockCatalystScanner([]),
        price_service=_MockPriceService(),
    )
    run = harvester.run(as_of=AS_OF)
    assert run.regime.trade_allowed is False
    assert run.catalysts == []
    assert run.entry_signals == []


def test_full_run_produces_entry_signals():
    tickers = ["TSLA", "CRDO"]
    cats = [_make_cat(t) for t in tickers]
    ranks = [_make_rank(t) for t in tickers]
    harvester = SentimentHarvester(
        regime_agent=_MockRegimeAgent(_regime()),
        catalyst_scanner=_MockCatalystScanner(cats),
        divergence_agent=_MockDivergenceAgent({}),
        ranker=_MockRanker(ranks),
        entry_engine=_MockEntryEngine("orb_long"),
        price_service=_MockPriceService(),
        universe=tickers,
    )
    run = harvester.run(as_of=AS_OF)
    assert len(run.catalysts) == 2
    assert len(run.ranked) == 2
    assert len(run.entry_signals) == 2
    assert all(s.signal_type == "orb_long" for s in run.entry_signals)


def test_run_as_of_date_propagated():
    harvester = SentimentHarvester(
        regime_agent=_MockRegimeAgent(_regime()),
        catalyst_scanner=_MockCatalystScanner([]),
        price_service=_MockPriceService(),
    )
    run = harvester.run(as_of=AS_OF)
    assert run.as_of == AS_OF


def test_fetch_premarket_stats_returns_primitives():
    harvester = SentimentHarvester(price_service=_MockPriceService())
    stats = harvester._fetch_premarket_stats("TSLA")
    assert "premarket_return_pct" in stats
    assert "relative_volume" in stats
    assert "gap_size_pct" in stats
    assert "sector_return_pct" in stats
    assert isinstance(stats["relative_volume"], float)
```

- [ ] **Step 2: Verify failure**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_sentiment_harvester.py -v 2>&1 | head -10
```

Expected: `ImportError`.

- [ ] **Step 3: Write sentiment_harvester.py**

```python
# src/mypeice/agents/investment/sentiment_harvester.py
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.sentiment_catalyst import CatalystScanner
from mypeice.agents.investment.sentiment_divergence import SentimentDivergenceAgent
from mypeice.agents.investment.sentiment_entry import EntryEngine
from mypeice.agents.investment.sentiment_models import SentimentHarvestRun
from mypeice.agents.investment.sentiment_ranker import PremarketRanker
from mypeice.agents.investment.sentiment_regime import MarketRegimeAgent
from mypeice.agents.investment.sentiment_universe import FULL_TRADABLE_UNIVERSE

_SPY = "SPY"


class SentimentHarvester:
    """Orchestrates all 5 sentiment layers in sequence.

    All sub-components are constructor-injected so they can be mocked in tests
    or swapped at runtime. Defaults to real implementations.
    """

    def __init__(
        self,
        regime_agent: MarketRegimeAgent | None = None,
        catalyst_scanner: CatalystScanner | None = None,
        divergence_agent: SentimentDivergenceAgent | None = None,
        ranker: PremarketRanker | None = None,
        entry_engine: EntryEngine | None = None,
        price_service: PriceService | None = None,
        universe: list[str] | None = None,
    ) -> None:
        self.price_service = price_service or PriceService()
        self.regime_agent = regime_agent or MarketRegimeAgent(
            price_service=self.price_service,
        )
        self.catalyst_scanner = catalyst_scanner or CatalystScanner()
        self.divergence_agent = divergence_agent or SentimentDivergenceAgent()
        self.ranker = ranker or PremarketRanker()
        self.entry_engine = entry_engine or EntryEngine(
            price_service=self.price_service,
        )
        self.universe = universe or FULL_TRADABLE_UNIVERSE

    def run(self, as_of: str | None = None) -> SentimentHarvestRun:
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        generated_at = datetime.now(timezone.utc).isoformat()

        regime = self.regime_agent.run(as_of=today)
        if not regime.trade_allowed:
            return SentimentHarvestRun(
                as_of=today,
                generated_at=generated_at,
                regime=regime,
            )

        catalysts = self.catalyst_scanner.scan(universe=self.universe, as_of=today)

        divergences = []
        for cat in catalysts:
            stats = self._fetch_premarket_stats(cat.ticker)
            div = self.divergence_agent.analyze(cat, **stats)
            divergences.append(div)

        ranked = self.ranker.rank(divergences, catalysts, top_n=5)

        entry_signals = []
        for rank in ranked:
            signal = self.entry_engine.evaluate(rank.ticker, regime, rank, as_of=today)
            entry_signals.append(signal)

        return SentimentHarvestRun(
            as_of=today,
            generated_at=generated_at,
            regime=regime,
            catalysts=catalysts,
            divergences=divergences,
            ranked=ranked,
            entry_signals=entry_signals,
        )

    def _fetch_premarket_stats(self, ticker: str) -> dict[str, Any]:
        change_pct, curr_volume = 0.0, 0
        try:
            quote = self.price_service.get_current_price(ticker)
            change_pct = float(quote.get("change_pct") or 0.0) / 100
            curr_volume = int(quote.get("volume") or 0)
        except Exception:
            pass

        rel_vol = 1.0
        try:
            today = date.today().isoformat()
            start = (date.today() - timedelta(days=30)).isoformat()
            rows = self.price_service.get_price_range(ticker, start, today)
            if rows:
                avg_vol = sum(r["volume"] for r in rows) / len(rows)
                rel_vol = curr_volume / avg_vol if avg_vol > 0 else 1.0
        except Exception:
            pass

        sector_return_pct = 0.0
        try:
            spy = self.price_service.get_current_price(_SPY)
            sector_return_pct = float(spy.get("change_pct") or 0.0) / 100
        except Exception:
            pass

        return {
            "premarket_return_pct": change_pct,
            "relative_volume": rel_vol,
            "gap_size_pct": abs(change_pct),
            "sector_return_pct": sector_return_pct,
        }
```

- [ ] **Step 4: Run tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_sentiment_harvester.py -v
```

Expected: all 4 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/sentiment_harvester.py \
        tests/test_sentiment_harvester.py
git commit -m "feat(sentiment): add SentimentHarvester orchestrator wiring all 5 layers"
```

---

## Task 9: API Endpoints

**Files:**
- Modify: `src/mypeice/api/main.py`
- Create: `tests/test_sentiment_api.py`

Adds three routes. The `SentimentHarvester` and `SentimentSignalLog` are instantiated per-request (following the pattern of other endpoints in `main.py`). No new request-body Pydantic models needed; both POST and GET endpoints use path/query params only.

- [ ] **Step 1: Write failing tests**

```python
# tests/test_sentiment_api.py
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from mypeice.api import main
from mypeice.agents.investment.sentiment_models import (
    CatalystSignal, EntrySignal, PremarketRank,
    RegimeResult, SentimentDivergenceResult, SentimentHarvestRun,
)

AS_OF = "2026-06-02"
client = TestClient(main.app)


def _regime(trade_allowed: bool = True) -> RegimeResult:
    return RegimeResult(
        as_of=AS_OF, market_regime="risk_on", trade_allowed=trade_allowed,
        regime_score=72, vix=16.0, qqq_vs_50dma_pct=0.05,
        qqq_vs_200dma_pct=0.12, position_size_multiplier=1.0, reason="test",
    )


def _mock_run() -> SentimentHarvestRun:
    return SentimentHarvestRun(
        as_of=AS_OF,
        generated_at="2026-06-02T08:00:00Z",
        regime=_regime(),
        catalysts=[
            CatalystSignal(ticker="TSLA", as_of=AS_OF, catalyst_score=70,
                           reason="analyst upgrade", news_intensity=2,
                           analyst_intensity=2, earnings_surprise_prob=0,
                           social_activity_spike=1),
        ],
        divergences=[
            SentimentDivergenceResult(
                ticker="TSLA", as_of=AS_OF,
                sentiment_score=70.0, price_reaction_score=30.0,
                emotion_gap=40.0, direction="long_setup",
            ),
        ],
        ranked=[
            PremarketRank(ticker="TSLA", as_of=AS_OF, rank=1,
                          composite_score=0.80, emotion_gap=40.0,
                          catalyst_score=70, direction="long_setup"),
        ],
        entry_signals=[
            EntrySignal(ticker="TSLA", as_of=AS_OF, signal_type="orb_long",
                        entry_price=200.0, or_high=202.0, or_low=196.0,
                        vwap=199.5, vwap_confirms=True, volume_confirms=True,
                        position_size_multiplier=1.0),
        ],
    )


def test_regime_endpoint_returns_200():
    with patch(
        "mypeice.api.main.MarketRegimeAgent",
        return_value=type("A", (), {"run": staticmethod(lambda **_: _regime())})(),
    ):
        resp = client.get("/sentiment/regime")
    assert resp.status_code == 200
    data = resp.json()
    assert "market_regime" in data
    assert "regime_score" in data
    assert "trade_allowed" in data


def test_harvest_endpoint_returns_summary():
    with patch(
        "mypeice.api.main.SentimentHarvester",
        return_value=type("H", (), {"run": staticmethod(lambda **_: _mock_run())})(),
    ):
        resp = client.post("/sentiment/harvest")
    assert resp.status_code == 200
    data = resp.json()
    assert data["trade_allowed"] is True
    assert data["regime_score"] == 72
    assert data["catalysts_scanned"] == 1
    assert data["ranked_count"] == 1
    assert data["entry_signals_count"] == 1
    assert len(data["entry_signals"]) == 1
    assert data["entry_signals"][0]["ticker"] == "TSLA"


def test_signals_endpoint_returns_list():
    with patch(
        "mypeice.api.main.SentimentSignalLog",
        return_value=type("L", (), {
            "list_signals": staticmethod(lambda days=7: [
                {"ticker": "TSLA", "signal_type": "orb_long", "as_of": AS_OF,
                 "catalyst_score": 70, "emotion_gap": 40.0}
            ])
        })(),
    ):
        resp = client.get("/sentiment/signals?days=7")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)
    assert data[0]["ticker"] == "TSLA"
```

- [ ] **Step 2: Verify failure**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_sentiment_api.py -v 2>&1 | head -15
```

Expected: 3 failures — endpoints do not exist yet.

- [ ] **Step 3: Add imports and routes to main.py**

Find the block where investment modules are imported at the top of `main.py` (around line 1–50), and add:

```python
# Add after the existing investment imports
from mypeice.agents.investment.sentiment_harvester import SentimentHarvester
from mypeice.agents.investment.sentiment_log import SentimentSignalLog
from mypeice.agents.investment.sentiment_regime import MarketRegimeAgent
```

Then add three routes. Find the last route in `main.py` (search for the final `@app.` decorator) and append after it:

```python
@app.get("/sentiment/regime")
def sentiment_regime() -> dict:
    agent = MarketRegimeAgent()
    result = agent.run()
    return {
        "as_of": result.as_of,
        "market_regime": result.market_regime,
        "trade_allowed": result.trade_allowed,
        "regime_score": result.regime_score,
        "vix": result.vix,
        "qqq_vs_50dma_pct": result.qqq_vs_50dma_pct,
        "qqq_vs_200dma_pct": result.qqq_vs_200dma_pct,
        "position_size_multiplier": result.position_size_multiplier,
        "reason": result.reason,
    }


@app.post("/sentiment/harvest")
def sentiment_harvest() -> dict:
    harvester = SentimentHarvester()
    log = SentimentSignalLog()
    run = harvester.run()
    log.save_run(run)
    return {
        "as_of": run.as_of,
        "generated_at": run.generated_at,
        "market_regime": run.regime.market_regime,
        "trade_allowed": run.regime.trade_allowed,
        "regime_score": run.regime.regime_score,
        "position_size_multiplier": run.regime.position_size_multiplier,
        "catalysts_scanned": len(run.catalysts),
        "ranked_count": len(run.ranked),
        "entry_signals_count": len(run.entry_signals),
        "entry_signals": [
            {
                "ticker": s.ticker,
                "signal_type": s.signal_type,
                "entry_price": s.entry_price,
                "or_high": s.or_high,
                "or_low": s.or_low,
                "vwap": s.vwap,
                "vwap_confirms": s.vwap_confirms,
                "volume_confirms": s.volume_confirms,
                "position_size_multiplier": s.position_size_multiplier,
                "mode": s.mode,
                "executed": s.executed,
            }
            for s in run.entry_signals
        ],
        "premarket_rankings": [
            {
                "ticker": r.ticker,
                "rank": r.rank,
                "composite_score": r.composite_score,
                "emotion_gap": r.emotion_gap,
                "catalyst_score": r.catalyst_score,
                "direction": r.direction,
            }
            for r in run.ranked
        ],
    }


@app.get("/sentiment/signals")
def sentiment_signals(days: int = 7) -> list[dict]:
    log = SentimentSignalLog()
    return log.list_signals(days=days)
```

- [ ] **Step 4: Run API tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_sentiment_api.py -v
```

Expected: all 3 tests PASS.

- [ ] **Step 5: Run full test suite to check for regressions**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/ -v --tb=short 2>&1 | tail -30
```

Expected: no new failures.

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/api/main.py \
        tests/test_sentiment_api.py
git commit -m "feat(sentiment): expose /sentiment/regime, /sentiment/harvest, /sentiment/signals API endpoints"
```

---

## Self-Review

### Spec Coverage Check

| Spec Requirement | Covered By |
|---|---|
| Layer 1 — Regime Agent (regime_score, trade_allowed, VIX > 28 → 50% size, QQQ below 50+200DMA → defensive) | Task 2: `MarketRegimeAgent` + `_score_regime` |
| Layer 2 — Catalyst Scanner (news, analyst, earnings, social) | Task 3: `CatalystScanner` + `_score_ticker_events` |
| Layer 3 — Sentiment Divergence (emotion_gap = sentiment - price_reaction) | Task 4: `SentimentDivergenceAgent` |
| Layer 4 — Premarket Ranking (top 5 only) | Task 5: `PremarketRanker` |
| Layer 5 — Entry Engine (ORB 15min, VWAP filter, volume confirmation) | Task 6: `EntryEngine` |
| Tier 1/2/3 tradable universe | Task 1: `sentiment_universe.py` |
| Signal-only mode (executed=False) | Task 6/7: `EntrySignal.executed`, `SentimentSignalLog` |
| Integration with existing Schwab infrastructure | Uses `PriceService` (existing yfinance layer) and `InvestmentStore` (existing SQLite) |
| API exposure | Task 9: 3 FastAPI endpoints |
| Regime score < 40 → disable sentiment trades | `MarketRegimeAgent.run()` sets `trade_allowed=False`, `SentimentHarvester.run()` returns early |
| VIX > 28 → reduce position size by 50% | `RegimeResult.position_size_multiplier=0.5`, propagated to `EntrySignal` |
| No market orders / no entries before opening range established | `EntryEngine` requires `len(bars) >= 4` (3 OR bars + 1 current) |
| ORB: first 15 min, OR High / OR Low | `_compute_or(bars[:3])` |
| VWAP filter | `_compute_vwap(bars)`, checked in `EntryEngine.evaluate()` |
| Volume confirmation required | `_volume_confirms(bars)`, last bar > 1.5x avg prior |

### Placeholder Scan — CLEAN

No TBDs, no "implement later", no "add error handling" without code.

### Type Consistency

- `RegimeResult` defined in Task 1, used in Tasks 2, 6, 7, 8, 9 — consistent
- `CatalystSignal` defined in Task 1, used in Tasks 3, 4, 5, 8 — consistent
- `SentimentDivergenceResult` defined in Task 1, used in Tasks 4, 5, 8 — consistent
- `PremarketRank` defined in Task 1, used in Tasks 5, 6, 8 — consistent
- `EntrySignal` defined in Task 1, used in Tasks 6, 7, 8, 9 — consistent
- `SentimentHarvestRun` defined in Task 1, used in Tasks 7, 8, 9 — consistent
- `_compute_or`, `_compute_vwap`, `_volume_confirms` defined and used in Task 6 only — consistent
- `_score_ticker_events`, `_compute_catalyst_score` defined and used in Task 3 only — consistent
- `_score_regime` defined in Task 2, imported in test — consistent
