# SmallCapResearchService Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a SmallCapResearchService that discovers market-cap-filtered tickers, scores them via momentum, enriches the top 5 with an AI thesis, caches results in SQLite (24h TTL), merges them into the weekly plan's gem_candidates, and serves full theses via a new API endpoint.

**Architecture:** One new file (`small_cap_research.py`) owns discovery + scoring + caching with a `SmallCapCandidate` dataclass. `ai_synthesis.py` gets a new `synthesize_gem_thesis()` function. `weekly_plan.py` merges the new small-cap candidates with the existing large-cap gems and re-ranks by score. `api/main.py` adds `GET /investment/gems/{ticker}`.

**Tech Stack:** Python, yfinance, SQLite (via existing storage pattern), Anthropic/OpenAI via `_call()` in ai_synthesis.py, FastAPI

---

## File Map

| File | Action | Responsibility |
|------|--------|----------------|
| `src/mypeice/agents/investment/small_cap_research.py` | **CREATE** | `SmallCapCandidate` dataclass, `SmallCapResearchService` (discover, score, cache, get_candidates) |
| `src/mypeice/agents/investment/ai_synthesis.py` | **MODIFY** | Add `synthesize_gem_thesis(ticker, score, market_cap) → dict` |
| `src/mypeice/agents/investment/weekly_plan.py` | **MODIFY** | Wire `SmallCapResearchService`, merge+re-rank gem lists, enrich top 5 |
| `src/mypeice/api/main.py` | **MODIFY** | Add `GET /investment/gems/{ticker}` endpoint |
| `tests/test_small_cap_research.py` | **CREATE** | Unit tests for SmallCapResearchService and synthesize_gem_thesis |

---

## Task 1: Create SmallCapCandidate dataclass and SmallCapResearchService skeleton

**Files:**
- Create: `src/mypeice/agents/investment/small_cap_research.py`
- Create: `tests/test_small_cap_research.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_small_cap_research.py
from __future__ import annotations

from dataclasses import fields

from mypeice.agents.investment.small_cap_research import SmallCapCandidate, SmallCapResearchService


def test_small_cap_candidate_has_required_fields() -> None:
    field_names = {f.name for f in fields(SmallCapCandidate)}
    assert field_names == {"ticker", "market_cap", "momentum_score", "quick_take", "thesis", "cached_at"}


def test_small_cap_research_service_is_instantiable() -> None:
    from unittest.mock import MagicMock
    gem_service = MagicMock()
    svc = SmallCapResearchService(gem_service=gem_service, db_path=":memory:")
    assert svc is not None
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_small_cap_research.py -v
```
Expected: `ModuleNotFoundError` or `ImportError` — file doesn't exist yet.

- [ ] **Step 3: Create the file with dataclass and service skeleton**

```python
# src/mypeice/agents/investment/small_cap_research.py
"""Small-cap research pipeline: discover, score, enrich, cache."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Generator


@dataclass
class SmallCapCandidate:
    ticker: str
    market_cap: float
    momentum_score: float
    quick_take: str
    thesis: dict
    cached_at: str


class SmallCapResearchService:
    MKTCAP_THRESHOLD = 5_000_000_000  # $5B

    def __init__(
        self,
        *,
        gem_service: Any,
        db_path: str = "",
    ) -> None:
        self.gem_service = gem_service
        self._db_path = db_path or self._default_db_path()
        self._ensure_table()

    @staticmethod
    def _default_db_path() -> str:
        import os
        base = os.path.dirname(__file__)
        return os.path.join(base, "..", "..", "investment.db")

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection, None, None]:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _ensure_table(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS small_cap_candidates (
                    ticker TEXT PRIMARY KEY,
                    market_cap REAL,
                    momentum_score REAL,
                    quick_take TEXT,
                    thesis TEXT,
                    cached_at TEXT NOT NULL
                )
                """
            )
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_small_cap_research.py -v
```
Expected: 2 PASS

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/small_cap_research.py tests/test_small_cap_research.py
git commit -m "feat(small-cap): add SmallCapCandidate dataclass and service skeleton"
```

---

## Task 2: Implement discover() with market-cap filter

**Files:**
- Modify: `src/mypeice/agents/investment/small_cap_research.py`
- Modify: `tests/test_small_cap_research.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_small_cap_research.py`:

```python
def test_discover_filters_by_market_cap(monkeypatch) -> None:
    from unittest.mock import MagicMock, patch
    gem_service = MagicMock()
    svc = SmallCapResearchService(gem_service=gem_service, db_path=":memory:")

    # Patch _fetch_screener_tickers to return two tickers
    monkeypatch.setattr(svc, "_fetch_screener_tickers", lambda: ["SMLX", "BIGX"])

    # Patch _get_market_cap: SMLX is small cap, BIGX is large cap
    def fake_market_cap(ticker: str) -> float | None:
        return 2_000_000_000 if ticker == "SMLX" else 20_000_000_000
    monkeypatch.setattr(svc, "_get_market_cap", fake_market_cap)

    result = svc.discover()
    assert result == ["SMLX"]


def test_discover_skips_ticker_when_market_cap_unavailable(monkeypatch) -> None:
    from unittest.mock import MagicMock
    gem_service = MagicMock()
    svc = SmallCapResearchService(gem_service=gem_service, db_path=":memory:")

    monkeypatch.setattr(svc, "_fetch_screener_tickers", lambda: ["UNKN"])
    monkeypatch.setattr(svc, "_get_market_cap", lambda t: None)

    result = svc.discover()
    assert result == []
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_small_cap_research.py::test_discover_filters_by_market_cap tests/test_small_cap_research.py::test_discover_skips_ticker_when_market_cap_unavailable -v
```
Expected: `AttributeError: 'SmallCapResearchService' object has no attribute 'discover'`

- [ ] **Step 3: Implement discover(), _fetch_screener_tickers(), _get_market_cap()**

Add these methods to `SmallCapResearchService` in `small_cap_research.py`:

```python
    def discover(self, max_tickers: int = 80) -> list[str]:
        """Return deduplicated small-cap tickers (mktcap < $5B)."""
        raw = self._fetch_screener_tickers()
        seen: set[str] = set()
        result: list[str] = []
        for ticker in raw:
            if ticker in seen:
                continue
            seen.add(ticker)
            cap = self._get_market_cap(ticker)
            if cap is not None and cap < self.MKTCAP_THRESHOLD:
                result.append(ticker)
            if len(result) >= max_tickers:
                break
        return result

    def _fetch_screener_tickers(self) -> list[str]:
        """Pull candidate tickers from yfinance screeners and news RSS."""
        tickers: list[str] = []
        try:
            import yfinance as yf  # type: ignore[import-untyped]
            for screen in ("small_cap_gainers", "most_actives"):
                try:
                    screener = yf.Screener()
                    screener.set_predefined_body(screen)
                    quotes = (screener.response or {}).get("quotes") or []
                    for q in quotes[:30]:
                        sym = (q.get("symbol") or "").strip().upper()
                        if sym and 2 <= len(sym) <= 5 and sym.isalpha():
                            tickers.append(sym)
                except Exception:
                    continue
        except ImportError:
            pass

        # Also pull from news RSS via MarketDiscoveryService
        try:
            from mypeice.agents.investment.discovery import MarketDiscoveryService
            ds = MarketDiscoveryService()
            for theme in ("small cap stocks", "micro cap stocks", "emerging growth stocks"):
                tickers.extend(ds._extract_tickers_from_news_rss(theme, days=7))
        except Exception:
            pass

        return tickers

    def _get_market_cap(self, ticker: str) -> float | None:
        """Return market cap in USD via yfinance fast_info, or None on failure."""
        try:
            import yfinance as yf  # type: ignore[import-untyped]
            info = yf.Ticker(ticker).fast_info
            cap = getattr(info, "market_cap", None)
            return float(cap) if cap else None
        except Exception:
            return None
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_small_cap_research.py -v
```
Expected: 4 PASS

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/small_cap_research.py tests/test_small_cap_research.py
git commit -m "feat(small-cap): implement discover() with market-cap filter"
```

---

## Task 3: Implement score() and get_candidates() with 24h SQLite cache

**Files:**
- Modify: `src/mypeice/agents/investment/small_cap_research.py`
- Modify: `tests/test_small_cap_research.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_small_cap_research.py`:

```python
def test_get_candidates_returns_cached_when_fresh(monkeypatch) -> None:
    from unittest.mock import MagicMock
    import json
    from datetime import datetime, timezone

    gem_service = MagicMock()
    svc = SmallCapResearchService(gem_service=gem_service, db_path=":memory:")

    # Seed cache with a fresh row
    now = datetime.now(timezone.utc).isoformat()
    with svc._connect() as conn:
        conn.execute(
            "INSERT INTO small_cap_candidates VALUES (?,?,?,?,?,?)",
            ("SMLX", 1_000_000_000, 0.75, "Strong mover", json.dumps({"catalyst": "x"}), now),
        )

    results = svc.get_candidates(top_n=5)
    assert len(results) == 1
    assert results[0].ticker == "SMLX"
    assert results[0].momentum_score == 0.75
    # gem_service should NOT have been called — cache was fresh
    gem_service.get_current_candidates.assert_not_called()


def test_get_candidates_refreshes_when_cache_stale(monkeypatch) -> None:
    from unittest.mock import MagicMock
    import json
    from datetime import datetime, timezone, timedelta

    gem_service = MagicMock()
    gem_service.get_current_candidates.return_value = {
        "candidates": [{"ticker": "SMLX", "score": 0.8, "features": {}}]
    }
    svc = SmallCapResearchService(gem_service=gem_service, db_path=":memory:")

    # Seed cache with a stale row (25 hours ago)
    stale = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    with svc._connect() as conn:
        conn.execute(
            "INSERT INTO small_cap_candidates VALUES (?,?,?,?,?,?)",
            ("SMLX", 1_000_000_000, 0.75, "old", json.dumps({}), stale),
        )

    # Patch discover to return one ticker, _get_market_cap for it
    monkeypatch.setattr(svc, "discover", lambda: ["SMLX"])
    monkeypatch.setattr(svc, "_get_market_cap", lambda t: 1_000_000_000)

    # Patch synthesize_gem_thesis to avoid LLM call
    import mypeice.agents.investment.ai_synthesis as synth
    monkeypatch.setattr(
        synth, "synthesize_gem_thesis",
        lambda ticker, score, market_cap: {"quick_take": "ok", "catalyst": "", "risks": [], "entry_zone": "", "why_now": ""},
    )

    results = svc.get_candidates(top_n=5)
    gem_service.get_current_candidates.assert_called_once()
    assert results[0].ticker == "SMLX"


def test_get_candidates_returns_empty_on_failure(monkeypatch) -> None:
    from unittest.mock import MagicMock
    gem_service = MagicMock()
    svc = SmallCapResearchService(gem_service=gem_service, db_path=":memory:")

    monkeypatch.setattr(svc, "discover", lambda: [])

    results = svc.get_candidates(top_n=5)
    assert results == []
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_small_cap_research.py::test_get_candidates_returns_cached_when_fresh tests/test_small_cap_research.py::test_get_candidates_refreshes_when_cache_stale tests/test_small_cap_research.py::test_get_candidates_returns_empty_on_failure -v
```
Expected: `AttributeError: 'SmallCapResearchService' object has no attribute 'get_candidates'`

- [ ] **Step 3: Implement score() and get_candidates()**

Add to `SmallCapResearchService` in `small_cap_research.py`:

```python
    def score(self, tickers: list[str]) -> list[dict[str, Any]]:
        """Score tickers using GemBacktestService momentum scoring."""
        if not tickers:
            return []
        try:
            result = self.gem_service.get_current_candidates(
                universe=tickers,
                top_n=len(tickers),
                lookback_days=126,
            )
            return result.get("candidates", [])
        except Exception:
            return []

    def get_candidates(self, top_n: int = 5) -> list[SmallCapCandidate]:
        """Return top_n small-cap candidates; use 24h SQLite cache."""
        try:
            cached = self._load_cache()
            if cached:
                return cached[:top_n]
            return self._refresh(top_n)
        except Exception:
            return []

    def _load_cache(self) -> list[SmallCapCandidate]:
        """Return non-stale cached candidates, or [] if cache is empty/stale."""
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM small_cap_candidates WHERE cached_at > ? ORDER BY momentum_score DESC",
                (cutoff,),
            ).fetchall()
        return [self._row_to_candidate(r) for r in rows]

    def _refresh(self, top_n: int) -> list[SmallCapCandidate]:
        """Run full pipeline: discover → score → enrich → persist → return."""
        from mypeice.agents.investment.ai_synthesis import synthesize_gem_thesis

        tickers = self.discover()
        if not tickers:
            return []

        scored = self.score(tickers)
        if not scored:
            return []

        now = datetime.now(timezone.utc).isoformat()
        candidates: list[SmallCapCandidate] = []
        for item in scored[:top_n]:
            ticker = item.get("ticker", "")
            score = float(item.get("score", 0))
            cap = self._get_market_cap(ticker) or 0.0
            thesis = synthesize_gem_thesis(ticker=ticker, score=score, market_cap=cap)
            candidate = SmallCapCandidate(
                ticker=ticker,
                market_cap=cap,
                momentum_score=score,
                quick_take=thesis.get("quick_take", ""),
                thesis=thesis,
                cached_at=now,
            )
            candidates.append(candidate)

        self._persist(candidates)
        return candidates

    def _persist(self, candidates: list[SmallCapCandidate]) -> None:
        with self._connect() as conn:
            for c in candidates:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO small_cap_candidates
                    (ticker, market_cap, momentum_score, quick_take, thesis, cached_at)
                    VALUES (?,?,?,?,?,?)
                    """,
                    (c.ticker, c.market_cap, c.momentum_score, c.quick_take,
                     json.dumps(c.thesis), c.cached_at),
                )

    def _row_to_candidate(self, row: sqlite3.Row) -> SmallCapCandidate:
        return SmallCapCandidate(
            ticker=row["ticker"],
            market_cap=row["market_cap"] or 0.0,
            momentum_score=row["momentum_score"] or 0.0,
            quick_take=row["quick_take"] or "",
            thesis=json.loads(row["thesis"] or "{}"),
            cached_at=row["cached_at"],
        )

    def get_by_ticker(self, ticker: str) -> SmallCapCandidate | None:
        """Look up a single ticker from the cache. Returns None if not found."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM small_cap_candidates WHERE ticker = ?",
                (ticker.upper(),),
            ).fetchone()
        return self._row_to_candidate(row) if row else None
```

- [ ] **Step 4: Run all tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_small_cap_research.py -v
```
Expected: 7 PASS

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/small_cap_research.py tests/test_small_cap_research.py
git commit -m "feat(small-cap): implement score(), get_candidates() with 24h SQLite cache"
```

---

## Task 4: Add synthesize_gem_thesis() to ai_synthesis.py

**Files:**
- Modify: `src/mypeice/agents/investment/ai_synthesis.py`
- Modify: `tests/test_small_cap_research.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_small_cap_research.py`:

```python
def test_synthesize_gem_thesis_returns_fallback_when_llm_unavailable(monkeypatch) -> None:
    import mypeice.agents.investment.ai_synthesis as synth
    monkeypatch.setattr(synth, "_call", lambda system, user, max_tokens=512: None)

    result = synth.synthesize_gem_thesis(ticker="SMLX", score=0.8, market_cap=1_500_000_000)

    assert result["quick_take"] == "No thesis available"
    assert result["catalyst"] == ""
    assert isinstance(result["risks"], list)
    assert result["entry_zone"] == ""
    assert result["why_now"] == ""


def test_synthesize_gem_thesis_parses_llm_json(monkeypatch) -> None:
    import json
    import mypeice.agents.investment.ai_synthesis as synth

    fake_response = json.dumps({
        "quick_take": "Accelerating revenue",
        "catalyst": "New product launch",
        "risks": ["Competition", "Debt"],
        "entry_zone": "$12–$15",
        "why_now": "Breakout above 52w high",
    })
    monkeypatch.setattr(synth, "_call", lambda system, user, max_tokens=512: fake_response)

    result = synth.synthesize_gem_thesis(ticker="SMLX", score=0.8, market_cap=1_500_000_000)

    assert result["quick_take"] == "Accelerating revenue"
    assert result["catalyst"] == "New product launch"
    assert result["risks"] == ["Competition", "Debt"]
    assert result["entry_zone"] == "$12–$15"
    assert result["why_now"] == "Breakout above 52w high"
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_small_cap_research.py::test_synthesize_gem_thesis_returns_fallback_when_llm_unavailable tests/test_small_cap_research.py::test_synthesize_gem_thesis_parses_llm_json -v
```
Expected: `AttributeError: module ... has no attribute 'synthesize_gem_thesis'`

- [ ] **Step 3: Add synthesize_gem_thesis() to ai_synthesis.py**

Append after the last function in `src/mypeice/agents/investment/ai_synthesis.py`:

```python
# ── Small-cap gem thesis synthesis ───────────────────────────────────────────

_GEM_THESIS_FALLBACK: dict = {
    "quick_take": "No thesis available",
    "catalyst": "",
    "risks": [],
    "entry_zone": "",
    "why_now": "",
}


def synthesize_gem_thesis(
    *,
    ticker: str,
    score: float,
    market_cap: float,
) -> dict:
    """Generate a quick_take + structured thesis for a small-cap gem candidate.

    Returns a dict with keys: quick_take, catalyst, risks, entry_zone, why_now.
    Falls back to _GEM_THESIS_FALLBACK if the LLM is unavailable or returns
    unparseable JSON.
    """
    cap_bn = round(market_cap / 1_000_000_000, 2) if market_cap else 0
    system = (
        "You are a small-cap equity analyst. Given a ticker, its momentum score "
        "(0–1 scale), and its market cap, write a concise investment thesis. "
        "Return JSON only with keys: quick_take (one sentence), catalyst (one sentence), "
        "risks (list of 2-3 short strings), entry_zone (price range string or empty), "
        "why_now (one sentence)."
    )
    user = (
        f"Ticker: {ticker}\n"
        f"Momentum score: {score:.2f}\n"
        f"Market cap: ${cap_bn}B\n"
        "Write the thesis JSON now."
    )
    raw = _call(system, user, max_tokens=400)
    if not raw:
        return dict(_GEM_THESIS_FALLBACK)
    try:
        parsed = json.loads(raw)
        return {
            "quick_take": str(parsed.get("quick_take", "")),
            "catalyst": str(parsed.get("catalyst", "")),
            "risks": list(parsed.get("risks", [])),
            "entry_zone": str(parsed.get("entry_zone", "")),
            "why_now": str(parsed.get("why_now", "")),
        }
    except (json.JSONDecodeError, TypeError):
        return dict(_GEM_THESIS_FALLBACK)
```

- [ ] **Step 4: Run all tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_small_cap_research.py -v
```
Expected: 9 PASS

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/ai_synthesis.py tests/test_small_cap_research.py
git commit -m "feat(small-cap): add synthesize_gem_thesis() to ai_synthesis"
```

---

## Task 5: Wire SmallCapResearchService into weekly_plan.py (merge + re-rank)

**Files:**
- Modify: `src/mypeice/agents/investment/weekly_plan.py`

- [ ] **Step 1: Add import and optional constructor parameter**

In `weekly_plan.py`, add the import at the top of the imports block (after the existing investment imports):

```python
from mypeice.agents.investment.small_cap_research import SmallCapResearchService
```

In `WeeklyPlanService.__init__`, add an optional parameter after `discovery_service`:

```python
        small_cap_service: SmallCapResearchService | None = None,
```

And store it:

```python
        self.small_cap_service = small_cap_service
```

- [ ] **Step 2: Replace _gem_candidates() to merge + re-rank**

Find `_gem_candidates` in `weekly_plan.py` (currently at ~line 430). Replace the entire method:

```python
    def _gem_candidates(
        self,
        portfolio: dict[str, Any],
        *,
        top_n: int,
        dynamic_universe: list[str],
        core_tickers: set[str],
    ) -> list[dict[str, Any]]:
        owned = {
            str(row.get("ticker", "")).upper()
            for row in portfolio.get("positions", [])
            if row.get("ticker")
        }
        universe = self._gem_candidate_pool(
            dynamic_universe,
            owned=owned,
            core_tickers=core_tickers,
        )

        # Large-cap gems (existing pipeline)
        large_cap_gems: list[dict[str, Any]] = []
        try:
            result = self.gem_service.get_current_candidates(
                universe=universe,
                top_n=top_n,
                lookback_days=126,
                excluded_tickers=owned,
            )
            large_cap_gems = result.get("candidates", [])
        except Exception as exc:
            large_cap_gems = [{"ticker": "N/A", "score": 0, "reason": f"Gem scan failed: {exc}"}]

        # Small-cap gems (new pipeline) — enrich top 5, surface summary
        small_cap_gems: list[dict[str, Any]] = []
        if self.small_cap_service is not None:
            try:
                sc_candidates = self.small_cap_service.get_candidates(top_n=5)
                for c in sc_candidates:
                    small_cap_gems.append({
                        "ticker": c.ticker,
                        "score": c.momentum_score,
                        "reason": c.quick_take,
                        "market_cap_b": round(c.market_cap / 1_000_000_000, 2),
                        "thesis": c.thesis,
                        "source": "small_cap",
                    })
            except Exception:
                pass

        # Merge, re-rank by score descending, deduplicate
        seen: set[str] = set()
        merged: list[dict[str, Any]] = []
        for gem in sorted(large_cap_gems + small_cap_gems, key=lambda g: g.get("score", 0), reverse=True):
            ticker = gem.get("ticker", "")
            if ticker and ticker != "N/A" and ticker not in seen and ticker not in owned:
                seen.add(ticker)
                merged.append(gem)

        # If merged is empty (both pipelines failed), keep the original error entry
        if not merged:
            return large_cap_gems or [{"ticker": "N/A", "score": 0, "reason": "Gem scan failed"}]

        return merged
```

- [ ] **Step 3: Verify weekly_plan still imports correctly**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -c "from mypeice.agents.investment.weekly_plan import WeeklyPlanService; print('OK')"
```
Expected: `OK`

- [ ] **Step 4: Commit**

```bash
git add src/mypeice/agents/investment/weekly_plan.py
git commit -m "feat(small-cap): wire SmallCapResearchService into weekly_plan, merge+re-rank gems"
```

---

## Task 6: Wire SmallCapResearchService into api/main.py + new endpoint

**Files:**
- Modify: `src/mypeice/api/main.py`

- [ ] **Step 1: Add SmallCapResearchService instantiation in api/main.py**

Find the block where `gem_backtest_service` is created (~line 118 in api/main.py). Add after it:

```python
from mypeice.agents.investment.small_cap_research import SmallCapResearchService
small_cap_research_service = SmallCapResearchService(gem_service=gem_backtest_service)
```

- [ ] **Step 2: Pass small_cap_service to WeeklyPlanService**

Find the `weekly_plan_service = WeeklyPlanService(...)` call. Add `small_cap_service=small_cap_research_service,` as a keyword argument:

```python
weekly_plan_service = WeeklyPlanService(
    portfolio_service=portfolio_service,
    allocation_service=allocation_service,
    price_service=price_service,
    broker_agent=broker_agent,
    gem_service=gem_backtest_service,
    dynamic_core_selector=dynamic_core_selector,
    discovery_service=market_discovery_service,
    small_cap_service=small_cap_research_service,
)
```

- [ ] **Step 3: Add the GET /investment/gems/{ticker} endpoint**

Find the `@app.get("/investment/discovery/hidden-gems")` endpoint (~line 392). Add the new endpoint right after it:

```python
@app.get("/investment/gems/{ticker}")
def investment_gem_thesis(ticker: str):
    candidate = small_cap_research_service.get_by_ticker(ticker.upper())
    if candidate is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail=f"{ticker.upper()} not found in small-cap cache")
    return {
        "ticker": candidate.ticker,
        "market_cap_b": round(candidate.market_cap / 1_000_000_000, 2),
        "momentum_score": candidate.momentum_score,
        "quick_take": candidate.quick_take,
        "thesis": candidate.thesis,
        "cached_at": candidate.cached_at,
    }
```

- [ ] **Step 4: Verify the app loads**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -c "from mypeice.api.main import app; print('OK')"
```
Expected: `OK`

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/api/main.py
git commit -m "feat(small-cap): add GET /investment/gems/{ticker} endpoint and wire service into API"
```

---

## Task 7: Smoke-test the full pipeline end-to-end

**Files:**
- No file changes — verification only

- [ ] **Step 1: Run the full test suite**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_small_cap_research.py tests/test_investment_discovery.py -v
```
Expected: All PASS

- [ ] **Step 2: Verify the API starts**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m uvicorn mypeice.api.main:app --port 8001 --timeout-keep-alive 5 &
sleep 3
curl -s http://localhost:8001/investment/gems/AAPL | python -m json.tool
kill %1
```
Expected: JSON with `{"detail": "AAPL not found in small-cap cache"}` (404 is correct — cache is empty on fresh start). The server must start without errors.

- [ ] **Step 3: Final commit if any cleanup was needed**

```bash
git add -p  # stage only if something changed
git commit -m "chore(small-cap): post-smoke-test cleanup" || echo "nothing to commit"
```
