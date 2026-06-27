# Alpha Trading Desk v1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a standalone `/trading-desk` page to MYPEICE Dashboard that monitors portfolios in real-time, generates AI trading commentary via OpenAI, and surfaces alpha candidates — without ever placing orders.

**Architecture:** Three new Python modules (`ticker_validator`, `trading_desk`, `alpha_radar`, `trade_plan`) expose data through 8 new FastAPI routes; the frontend polls them via `setInterval`. All LLM calls (OpenAI gpt-4o-mini) are cached for 5 minutes to limit token spend.

**Tech Stack:** FastAPI, yfinance, openai (already in alpha_discovery.py), vanilla JS + CSS, SQLite (existing investment.db), threading.Lock for concurrency.

---

## File Map

| Action | Path | Responsibility |
|--------|------|----------------|
| Create | `src/mypeice/agents/investment/ticker_validator.py` | Valid ticker filter — blocks media names / acronyms |
| Create | `src/mypeice/agents/investment/trading_desk.py` | Aggregator: portfolio summary, live positions, AI feed, alerts |
| Create | `src/mypeice/agents/investment/alpha_radar.py` | Alpha Radar™ scanner — score formula + trade plan |
| Modify | `src/mypeice/api/main.py` | Add `/trading-desk/*` routes + fix 409/404 handling |
| Create | `src/mypeice/web/trading_desk.html` | Standalone Trading Desk page |
| Create | `src/mypeice/web/static/trading_desk.css` | Dark terminal-style theme |
| Create | `src/mypeice/web/static/trading_desk.js` | Polling + rendering logic |
| Modify | `src/mypeice/web/index.html` | Add "Trading Desk" nav link |
| Create | `tests/test_ticker_validator.py` | Unit tests for validator |
| Create | `tests/test_trading_desk.py` | Unit tests for TradingDeskService |
| Create | `tests/test_alpha_radar.py` | Unit tests for AlphaRadarService |

---

## Task 1 (P0): TickerValidator

**Files:**
- Create: `src/mypeice/agents/investment/ticker_validator.py`
- Create: `tests/test_ticker_validator.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/test_ticker_validator.py
from __future__ import annotations
import pytest
from mypeice.agents.investment.ticker_validator import TickerValidator

@pytest.fixture
def v() -> TickerValidator:
    return TickerValidator()

def test_blocks_media_outlets(v: TickerValidator) -> None:
    for sym in ["FDA", "CNN", "WSJ", "NBC", "ABC", "SEC", "FTC"]:
        assert v.is_valid(sym) is False, f"{sym} should be blocked"

def test_blocks_financial_acronyms(v: TickerValidator) -> None:
    for sym in ["IPO", "ETF", "GDP", "CPI", "EPS", "CEO", "ESG"]:
        assert v.is_valid(sym) is False, f"{sym} should be blocked"

def test_blocks_country_currency_codes(v: TickerValidator) -> None:
    for sym in ["USD", "EUR", "USA", "ASEAN", "CHIPS"]:
        assert v.is_valid(sym) is False, f"{sym} should be blocked"

def test_blocks_known_false_positives(v: TickerValidator) -> None:
    for sym in ["TSMC", "KLA"]:
        assert v.is_valid(sym) is False, f"{sym} should be blocked"

def test_allows_known_valid_tickers(v: TickerValidator) -> None:
    for sym in ["AAPL", "NVDA", "ASTS", "CRDO", "GOOGL", "MSFT", "TSLA"]:
        assert v.is_valid(sym) is True, f"{sym} should be valid"

def test_blocks_lowercase(v: TickerValidator) -> None:
    assert v.is_valid("aapl") is False

def test_blocks_symbols_with_numbers(v: TickerValidator) -> None:
    assert v.is_valid("AA1") is False

def test_blocks_empty_and_too_long(v: TickerValidator) -> None:
    assert v.is_valid("") is False
    assert v.is_valid("TOOLONG") is False

def test_filter_list(v: TickerValidator) -> None:
    mixed = ["NVDA", "FDA", "ASTS", "CNN", "MSFT"]
    result = v.filter(mixed)
    assert result == ["NVDA", "ASTS", "MSFT"]
```

- [ ] **Step 2: Run tests to confirm they fail**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_ticker_validator.py -v 2>&1 | head -20
```
Expected: `ModuleNotFoundError` or `ImportError`

- [ ] **Step 3: Implement TickerValidator**

```python
# src/mypeice/agents/investment/ticker_validator.py
from __future__ import annotations
import re

# Entities that appear as uppercase 2-5 letter strings in financial news
# but are NOT stock tickers. Add new ones as discovered.
_BLOCKLIST: frozenset[str] = frozenset({
    # Media outlets
    "CNN", "CBS", "ABC", "NBC", "PBS", "NPR", "WSJ", "NYT", "BBC", "FOX",
    "CNBC", "MSNBC",
    # Regulatory / government
    "FDA", "SEC", "FTC", "DOJ", "DOD", "EPA", "CIA", "FBI", "NSA", "FCC",
    "CFTC", "FDIC", "FINRA", "IRS", "CBO", "OMB", "HHS",
    # International bodies
    "NATO", "WHO", "IMF", "WTO", "UN", "EU", "ECB", "OPEC", "ASEAN",
    # Financial jargon
    "IPO", "ETF", "REIT", "SPX", "SPY", "VIX", "DJIA", "GDP", "CPI",
    "PPI", "PCE", "ISM", "PMI", "ADP", "NFP", "QE", "QT",
    "EPS", "PE", "PEG", "ROI", "ROE", "EBIT", "EBITDA", "FCF",
    "ESG", "M&A",
    # Corporate titles / generic
    "CEO", "CFO", "CTO", "COO", "CLO", "CMO", "VP",
    # Countries / currencies
    "USD", "EUR", "GBP", "JPY", "CNY", "CAD", "AUD", "CHF",
    "USA", "UK", "EU", "US",
    # Legislation / policies
    "CHIPS", "CFPB",
    # Known false positives from news headlines
    "TSMC",   # trades as TSM in the US
    "KLA",    # KLA Corp trades as KLAC
    "AI",     # too generic (C3.ai is AI but causes false positives)
    "EV",     # generic term
    "ML",     # machine learning
    "AR",     # augmented reality
    "VR",     # virtual reality
    "IOT",    # internet of things
    "IPO",    # already above
    "SaaS", "SAAS",
})

_PATTERN = re.compile(r'^[A-Z]{1,5}$')


class TickerValidator:
    """Filters raw symbol strings to likely-valid US equity tickers."""

    def is_valid(self, symbol: str) -> bool:
        """Return True only if symbol passes all validation gates."""
        s = symbol.strip()
        if not _PATTERN.match(s):
            return False
        if s in _BLOCKLIST:
            return False
        return True

    def filter(self, symbols: list[str]) -> list[str]:
        """Return subset of symbols that pass is_valid(), preserving order."""
        return [s for s in symbols if self.is_valid(s)]
```

- [ ] **Step 4: Run tests — all must pass**

```bash
python -m pytest tests/test_ticker_validator.py -v
```
Expected: all 9 tests PASS

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/ticker_validator.py tests/test_ticker_validator.py
git commit -m "feat(ticker-validator): add TickerValidator to block false-positive symbols"
```

---

## Task 2 (P0): Fix alpha-discovery/latest returning 404 on empty DB

The route at `api/main.py:1163` raises 404 when no report exists. The frontend calls this on page load and shows an error. Fix: return `{"status": "no_data"}` instead of 404 so the frontend can show a "Run Analysis first" state.

**Files:**
- Modify: `src/mypeice/api/main.py` (lines ~1163–1176)

- [ ] **Step 1: Locate and edit the route**

In `src/mypeice/api/main.py`, find the `get_alpha_discovery_latest` function (around line 1163) and replace it:

```python
@app.get("/investment/alpha-discovery/latest")
def get_alpha_discovery_latest() -> dict:
    """Return the most recent cached Alpha Discovery report.

    Returns {"status": "no_data"} if no analysis has been run yet,
    so the frontend can show a prompt rather than an error.
    """
    result = alpha_discovery_service.get_latest()
    if result is None:
        return {"status": "no_data", "message": "No report yet. Click 'Run Analysis' first."}
    return result
```

- [ ] **Step 2: Verify the fix with curl**

```bash
# Start the server in background first if not running, then:
curl -s http://localhost:8000/investment/alpha-discovery/latest | python3 -m json.tool
```
Expected: either a report dict OR `{"status": "no_data", "message": "..."}` — never a 404 error page.

- [ ] **Step 3: Fix the frontend to handle the no_data state**

In `src/mypeice/web/static/dashboard.js`, find the alpha-discovery fetch block (around line 674) and wrap the render call:

```javascript
// around line 674 — existing code likely looks like:
// const res = await fetch("/investment/alpha-discovery/latest");
// const data = await res.json();
// renderAlphaDiscovery(data);

// Replace the render call with:
const data = await res.json();
if (data.status === "no_data") {
  document.getElementById("alpha-discovery-status").textContent = "Not run yet — click Run Analysis";
  return;
}
renderAlphaDiscovery(data);  // keep existing render call
```

- [ ] **Step 4: Commit**

```bash
git add src/mypeice/api/main.py src/mypeice/web/static/dashboard.js
git commit -m "fix(alpha-discovery): return empty state instead of 404 when no report exists"
```

---

## Task 3 (P0): Fix sync-analysis 409 — frontend graceful handling

The 409 response is correct (lock prevents concurrent syncs). The bug is the frontend surfaces a red error modal on 409. Fix: show a spinner/toast instead.

**Files:**
- Modify: `src/mypeice/web/static/dashboard.js`

- [ ] **Step 1: Find the sync-analysis call in dashboard.js**

```bash
grep -n "sync.analysis\|409\|conflict" src/mypeice/web/static/dashboard.js | head -10
```

- [ ] **Step 2: Add 409 handling to the sync-analysis fetch**

Find the `postJSON("/investment/broker/sync-analysis", ...)` call and add a 409 check immediately after the fetch:

```javascript
// After: const result = await postJSON("/investment/broker/sync-analysis", {...});
// The postJSON helper at the top of dashboard.js checks res.ok — override for 409:

// Replace the postJSON call with a raw fetch so we can intercept 409:
const syncRes = await fetch("/investment/broker/sync-analysis", {
  method: "POST",
  headers: {"Content-Type": "application/json"},
  body: JSON.stringify({
    sync_broker: formData.get("sync_broker") === "on",
    reconcile_broker: formData.get("reconcile_broker") === "on",
    refresh_prices: true,
  }),
});
if (syncRes.status === 409) {
  // Another sync is running — show non-error message and bail
  statusEl.textContent = "Sync already in progress, please wait…";
  return;
}
if (!syncRes.ok) {
  throw new Error(`Sync failed: ${syncRes.status}`);
}
const result = await syncRes.json();
// continue with existing rendering logic
```

(Adapt `statusEl` to whatever element currently shows sync status in the form.)

- [ ] **Step 3: Commit**

```bash
git add src/mypeice/web/static/dashboard.js
git commit -m "fix(sync-analysis): handle 409 gracefully — show wait message instead of error"
```

---

## Task 4: TradingDeskService — portfolio summary + live positions

**Files:**
- Create: `src/mypeice/agents/investment/trading_desk.py`
- Create: `tests/test_trading_desk.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/test_trading_desk.py
from __future__ import annotations
from unittest.mock import MagicMock, patch
import pytest
from mypeice.agents.investment.trading_desk import TradingDeskService


@pytest.fixture
def mock_portfolio_service() -> MagicMock:
    svc = MagicMock()
    svc.get_portfolio_summary.return_value = {
        "total_value": 45800.0,
        "total_pnl": 820.0,
        "total_pnl_pct": 1.83,
        "positions": [
            {"ticker": "NVDA", "shares": 10, "current_value": 2243.0,
             "total_cost": 2000.0, "unrealized_pnl": 243.0, "unrealized_pnl_pct": 12.15},
        ],
    }
    return svc


@pytest.fixture
def mock_broker_agent() -> MagicMock:
    agent = MagicMock()
    agent.get_balance.return_value = {"cash_available": 19101.0}
    agent.get_status.return_value = {"connected": True}
    return agent


@pytest.fixture
def desk(mock_portfolio_service: MagicMock, mock_broker_agent: MagicMock) -> TradingDeskService:
    return TradingDeskService(
        portfolio_service=mock_portfolio_service,
        broker_agent=mock_broker_agent,
    )


def test_get_portfolio_summary_keys(desk: TradingDeskService) -> None:
    with patch.object(desk, "_fetch_price_data", return_value={}):
        result = desk.get_portfolio_summary()
    assert "portfolio_value" in result
    assert "pnl_today_pct" in result
    assert "cash" in result
    assert "regime" in result
    assert "risk_level" in result


def test_get_portfolio_summary_values(desk: TradingDeskService) -> None:
    with patch.object(desk, "_fetch_price_data", return_value={}):
        result = desk.get_portfolio_summary()
    assert result["portfolio_value"] == 45800.0
    assert result["cash"] == 19101.0


def test_get_live_positions_returns_ai_verdict(desk: TradingDeskService) -> None:
    price_data = {"NVDA": {"price": 224.30, "change_pct": 1.8, "volume": 50_000_000,
                           "avg_volume": 45_000_000}}
    with patch.object(desk, "_fetch_price_data", return_value=price_data):
        positions = desk.get_live_positions()
    assert len(positions) == 1
    pos = positions[0]
    assert pos["ticker"] == "NVDA"
    assert pos["ai_verdict"] in {"HOLD", "WATCH", "REVIEW", "TRIM"}


def test_ai_verdict_watch_on_big_drop(desk: TradingDeskService) -> None:
    price_data = {"NVDA": {"price": 200.0, "change_pct": -6.5, "volume": 90_000_000,
                           "avg_volume": 45_000_000}}
    with patch.object(desk, "_fetch_price_data", return_value=price_data):
        positions = desk.get_live_positions()
    assert positions[0]["ai_verdict"] in {"WATCH", "REVIEW"}


def test_compute_alerts_price_spike(desk: TradingDeskService) -> None:
    price_data = {"NVDA": {"price": 240.0, "change_pct": 7.3, "volume": 50_000_000,
                           "avg_volume": 45_000_000}}
    with patch.object(desk, "_fetch_price_data", return_value=price_data):
        alerts = desk.compute_alerts(["NVDA"])
    assert any(a["ticker"] == "NVDA" and a["type"] == "price" for a in alerts)


def test_compute_alerts_volume_spike(desk: TradingDeskService) -> None:
    price_data = {"NVDA": {"price": 225.0, "change_pct": 0.5, "volume": 150_000_000,
                           "avg_volume": 45_000_000}}
    with patch.object(desk, "_fetch_price_data", return_value=price_data):
        alerts = desk.compute_alerts(["NVDA"])
    assert any(a["ticker"] == "NVDA" and a["type"] == "volume" for a in alerts)
```

- [ ] **Step 2: Run tests — confirm they fail**

```bash
python -m pytest tests/test_trading_desk.py -v 2>&1 | head -15
```
Expected: `ImportError`

- [ ] **Step 3: Implement TradingDeskService**

```python
# src/mypeice/agents/investment/trading_desk.py
from __future__ import annotations

import os
import time
from typing import Any

_OPENAI_MODEL = os.getenv("OPENAI_BACKGROUND_MODEL", "gpt-4o-mini")
_AI_FEED_CACHE_TTL = 300  # 5 minutes


def _regime_from_pnl(pnl_pct: float) -> str:
    if pnl_pct > 1.0:
        return "Risk On"
    if pnl_pct < -1.0:
        return "Risk Off"
    return "Neutral"


def _risk_level_from_pnl(pnl_pct: float) -> str:
    if abs(pnl_pct) > 3.0:
        return "High"
    if abs(pnl_pct) > 1.5:
        return "Medium"
    return "Low"


def _volume_status(volume: int | None, avg_volume: int | None) -> str:
    if not volume or not avg_volume or avg_volume == 0:
        return "Unknown"
    ratio = volume / avg_volume
    if ratio > 3.0:
        return "Extreme"
    if ratio > 2.0:
        return "High"
    if ratio > 1.5:
        return "Elevated"
    return "Normal"


def _ai_verdict(change_pct: float | None, volume: int | None, avg_volume: int | None) -> str:
    cp = change_pct or 0.0
    vol_ratio = (volume / avg_volume) if (volume and avg_volume and avg_volume > 0) else 1.0
    if cp <= -5.0:
        return "REVIEW"
    if cp <= -3.0 or vol_ratio >= 3.0:
        return "WATCH"
    if cp >= 10.0:
        return "TRIM"
    return "HOLD"


class TradingDeskService:
    def __init__(
        self,
        portfolio_service: Any,
        broker_agent: Any,
        price_service: Any | None = None,
    ) -> None:
        self._portfolio = portfolio_service
        self._broker = broker_agent
        self._price_service = price_service
        self._ai_feed_cache: tuple[float, list[dict[str, Any]]] | None = None

    # ── Public API ──────────────────────────────────────────────────────────

    def get_portfolio_summary(self) -> dict[str, Any]:
        summary = self._portfolio.get_portfolio_summary(refresh_prices=False)
        total_value = float(summary.get("total_value") or 0)
        pnl_pct = float(summary.get("total_pnl_pct") or 0)
        balance = self._broker.get_balance() or {}
        cash = float(balance.get("cash_available") or 0)
        return {
            "portfolio_value": round(total_value, 2),
            "pnl_today_pct": round(pnl_pct, 2),
            "cash": round(cash, 2),
            "regime": _regime_from_pnl(pnl_pct),
            "risk_level": _risk_level_from_pnl(pnl_pct),
        }

    def get_live_positions(self) -> list[dict[str, Any]]:
        raw_positions = self._portfolio.get_portfolio(refresh_prices=False)
        tickers = [str(p["ticker"]) for p in raw_positions if p.get("ticker")]
        price_data = self._fetch_price_data(tickers)
        result = []
        for pos in raw_positions:
            ticker = str(pos.get("ticker") or "")
            pd = price_data.get(ticker, {})
            change_pct = pd.get("change_pct")
            volume = pd.get("volume")
            avg_volume = pd.get("avg_volume")
            result.append({
                "ticker": ticker,
                "price": pd.get("price") or float(pos.get("current_price") or 0),
                "pnl_pct": round(float(pos.get("unrealized_pnl_pct") or 0), 2),
                "volume_status": _volume_status(volume, avg_volume),
                "ai_verdict": _ai_verdict(change_pct, volume, avg_volume),
                "change_pct": round(change_pct or 0, 2),
            })
        return result

    def compute_alerts(self, tickers: list[str]) -> list[dict[str, Any]]:
        price_data = self._fetch_price_data(tickers)
        alerts: list[dict[str, Any]] = []
        for ticker, pd in price_data.items():
            cp = abs(pd.get("change_pct") or 0)
            volume = pd.get("volume")
            avg_volume = pd.get("avg_volume")
            if cp >= 5.0:
                alerts.append({
                    "type": "price",
                    "ticker": ticker,
                    "message": f"{ticker} {'+'  if (pd.get('change_pct') or 0) > 0 else ''}{pd.get('change_pct', 0):.1f}% — Unusual move",
                    "severity": "high" if cp >= 10 else "medium",
                })
            if volume and avg_volume and avg_volume > 0:
                ratio = volume / avg_volume
                if ratio >= 3.0:
                    alerts.append({
                        "type": "volume",
                        "ticker": ticker,
                        "message": f"{ticker} volume +{int((ratio - 1) * 100)}% above average",
                        "severity": "medium",
                    })
        return alerts

    def get_ai_feed(self, positions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Return LLM-generated analyst commentary. Cached for 5 minutes."""
        now = time.time()
        if self._ai_feed_cache and now - self._ai_feed_cache[0] < _AI_FEED_CACHE_TTL:
            return self._ai_feed_cache[1]
        feed = self._generate_ai_feed(positions)
        self._ai_feed_cache = (now, feed)
        return feed

    def invalidate_ai_cache(self) -> None:
        self._ai_feed_cache = None

    # ── Private ─────────────────────────────────────────────────────────────

    def _fetch_price_data(self, tickers: list[str]) -> dict[str, dict[str, Any]]:
        """Fetch price + volume for each ticker. Falls back to empty dict on error."""
        if not tickers or not self._price_service:
            return {}
        result: dict[str, dict[str, Any]] = {}
        for ticker in tickers:
            try:
                quote = self._price_service.get_current_price(ticker)
                avg_vol = self._get_avg_volume(ticker)
                result[ticker] = {
                    "price": quote.get("price"),
                    "change_pct": quote.get("change_pct"),
                    "volume": quote.get("volume"),
                    "avg_volume": avg_vol,
                }
            except Exception:
                result[ticker] = {}
        return result

    def _get_avg_volume(self, ticker: str) -> int | None:
        """Return 20-day average volume via yfinance."""
        try:
            import yfinance as yf  # type: ignore[import-untyped]
            info = yf.Ticker(ticker).info
            return int(info.get("averageVolume") or info.get("averageDailyVolume10Day") or 0) or None
        except Exception:
            return None

    def _generate_ai_feed(self, positions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        openai_key = os.getenv("OPENAI_API_KEY")
        if not openai_key or not positions:
            return []
        try:
            from openai import OpenAI  # type: ignore[import-untyped]
            client = OpenAI(api_key=openai_key)
            pos_text = "\n".join(
                f"- {p['ticker']}: price={p.get('price')}, change={p.get('change_pct')}%, "
                f"volume={p.get('volume_status')}, verdict={p.get('ai_verdict')}"
                for p in positions[:10]
            )
            prompt = (
                "You are a terse professional equity analyst. "
                "Given the following portfolio positions and their intraday stats, "
                "generate 3-5 short analyst commentary entries. "
                "Each entry: {\"time\": \"HH:MM\", \"ticker\": \"X\", \"summary\": \"one sentence\", "
                "\"reason\": \"one sentence\", \"assessment\": \"one sentence\", \"action\": \"verb phrase\"}. "
                "Return a JSON array only. No markdown.\n\n"
                f"Positions:\n{pos_text}"
            )
            resp = client.chat.completions.create(
                model=_OPENAI_MODEL,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=800,
                temperature=0.4,
            )
            import json
            text = resp.choices[0].message.content or "[]"
            return json.loads(text)
        except Exception:
            return []
```

- [ ] **Step 4: Run tests — all must pass**

```bash
python -m pytest tests/test_trading_desk.py -v
```
Expected: all 7 tests PASS

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/trading_desk.py tests/test_trading_desk.py
git commit -m "feat(trading-desk): add TradingDeskService with portfolio summary, live positions, alerts, AI feed"
```

---

## Task 5: AlphaRadarService

**Files:**
- Create: `src/mypeice/agents/investment/alpha_radar.py`
- Create: `tests/test_alpha_radar.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/test_alpha_radar.py
from __future__ import annotations
from unittest.mock import MagicMock, patch
import pytest
from mypeice.agents.investment.alpha_radar import AlphaRadarService, _score_components


def test_score_components_return_dict() -> None:
    components = _score_components(
        momentum=15.0, volume_spike=18.0, news_sentiment=10.0,
        institutional_flow=12.0, earnings_surprise=8.0,
    )
    assert set(components.keys()) == {
        "momentum", "volume_spike", "news_sentiment",
        "institutional_flow", "earnings_surprise", "total",
    }


def test_score_total_is_sum_of_components() -> None:
    c = _score_components(10, 10, 10, 10, 10)
    assert c["total"] == 50


def test_score_clamps_to_100() -> None:
    c = _score_components(25, 25, 25, 25, 25)
    assert c["total"] == 100


def test_explosive_filter_excludes_large_cap() -> None:
    radar = AlphaRadarService()
    # market_cap > 20B → excluded from explosive candidates
    candidate = {
        "ticker": "BIGCO", "market_cap": 25_000_000_000,
        "volume_ratio": 2.5, "has_catalyst": True,
        "near_breakout": True, "revenue_growth_pct": 25.0,
    }
    assert radar._is_explosive_candidate(candidate) is False


def test_explosive_filter_includes_valid() -> None:
    radar = AlphaRadarService()
    candidate = {
        "ticker": "SMCO", "market_cap": 5_000_000_000,
        "volume_ratio": 2.5, "has_catalyst": True,
        "near_breakout": True, "revenue_growth_pct": 25.0,
    }
    assert radar._is_explosive_candidate(candidate) is True


def test_explosive_filter_requires_volume_spike() -> None:
    radar = AlphaRadarService()
    candidate = {
        "ticker": "SMCO", "market_cap": 5_000_000_000,
        "volume_ratio": 1.2,  # below 2x threshold
        "has_catalyst": True, "near_breakout": True, "revenue_growth_pct": 25.0,
    }
    assert radar._is_explosive_candidate(candidate) is False


@patch("mypeice.agents.investment.alpha_radar.AlphaRadarService._fetch_candidate_data")
def test_scan_returns_top_5(mock_fetch: MagicMock) -> None:
    mock_fetch.return_value = [
        {"ticker": f"T{i}", "score": 90 - i, "market_cap": 5e9,
         "volume_ratio": 2.5, "has_catalyst": True, "near_breakout": True,
         "revenue_growth_pct": 25.0, "momentum": 15, "volume_spike": 18,
         "news_sentiment": 10, "institutional_flow": 12, "earnings_surprise": 8}
        for i in range(10)
    ]
    radar = AlphaRadarService()
    with patch.object(radar, "_openai_analysis", return_value={}):
        results = radar.scan(universe=["T0", "T1", "T2", "T3", "T4", "T5"])
    assert len(results) <= 5
```

- [ ] **Step 2: Run tests — confirm they fail**

```bash
python -m pytest tests/test_alpha_radar.py -v 2>&1 | head -15
```

- [ ] **Step 3: Implement AlphaRadarService**

```python
# src/mypeice/agents/investment/alpha_radar.py
from __future__ import annotations

import os
import time
from typing import Any

from mypeice.agents.investment.ticker_validator import TickerValidator

_OPENAI_MODEL = os.getenv("OPENAI_BACKGROUND_MODEL", "gpt-4o-mini")
_SCAN_CACHE_TTL = 300  # 5 minutes

# Default scanning universe — mid/small cap alpha targets.
# Expand by calling refresh_universe() or passing custom universe to scan().
DEFAULT_UNIVERSE: list[str] = [
    "ASTS", "CRDO", "ALAB", "AOSL", "RKLB", "LUNR", "ACMR",
    "MARA", "RIOT", "CLSK", "COIN", "HOOD", "SOFI",
    "AXON", "SMAR", "PCVX", "SEER", "BEAM", "EDIT", "CRSP",
    "NVTS", "AEHR", "SWKS", "MCHP", "ALGM", "AMBA", "FORM",
    "URGN", "INVA", "PRGO", "SUPN", "ASRT",
    "CELH", "SKIN", "ELF", "HIMS", "NVAX",
    "IONQ", "QUBT", "RGTI", "QMCO",
    "SMCI", "ANET", "PSTG", "NTAP", "DDOG", "GTLB",
]


def _score_components(
    momentum: float,
    volume_spike: float,
    news_sentiment: float,
    institutional_flow: float,
    earnings_surprise: float,
) -> dict[str, Any]:
    total = min(100, momentum + volume_spike + news_sentiment + institutional_flow + earnings_surprise)
    return {
        "momentum": round(momentum, 1),
        "volume_spike": round(volume_spike, 1),
        "news_sentiment": round(news_sentiment, 1),
        "institutional_flow": round(institutional_flow, 1),
        "earnings_surprise": round(earnings_surprise, 1),
        "total": round(total, 1),
    }


class AlphaRadarService:
    def __init__(self) -> None:
        self._validator = TickerValidator()
        self._cache: tuple[float, list[dict[str, Any]]] | None = None

    def scan(self, universe: list[str] | None = None) -> list[dict[str, Any]]:
        """Scan the universe, score each ticker, return top 5 by score."""
        now = time.time()
        if self._cache and now - self._cache[0] < _SCAN_CACHE_TTL:
            return self._cache[1]

        tickers = self._validator.filter(universe or DEFAULT_UNIVERSE)
        raw = self._fetch_candidate_data(tickers)
        scored = sorted(raw, key=lambda x: x.get("score", 0), reverse=True)
        top5 = scored[:5]
        enriched = [self._openai_analysis(c) for c in top5]
        self._cache = (now, enriched)
        return enriched

    def get_explosive_candidates(self, universe: list[str] | None = None) -> list[dict[str, Any]]:
        """Subset of scan results that pass the explosive candidate filter."""
        all_candidates = self.scan(universe)
        return [c for c in all_candidates if self._is_explosive_candidate(c)]

    def invalidate_cache(self) -> None:
        self._cache = None

    # ── Private ─────────────────────────────────────────────────────────────

    def _is_explosive_candidate(self, c: dict[str, Any]) -> bool:
        return (
            float(c.get("market_cap") or 0) < 20_000_000_000
            and float(c.get("volume_ratio") or 0) >= 2.0
            and bool(c.get("has_catalyst"))
            and bool(c.get("near_breakout"))
            and float(c.get("revenue_growth_pct") or 0) >= 20.0
        )

    def _fetch_candidate_data(self, tickers: list[str]) -> list[dict[str, Any]]:
        """Fetch yfinance data for each ticker and compute score components."""
        results = []
        for ticker in tickers:
            try:
                import yfinance as yf  # type: ignore[import-untyped]
                t = yf.Ticker(ticker)
                info = t.info
                hist = t.history(period="3mo", auto_adjust=True)
                if hist.empty:
                    continue

                closes = hist["Close"].dropna()
                volumes = hist["Volume"].dropna()
                if len(closes) < 20:
                    continue

                market_cap = float(info.get("marketCap") or 0)
                if market_cap < 500_000_000 or market_cap > 30_000_000_000:
                    continue

                # Momentum: 20-day price change, scaled 0-20
                mom_raw = (closes.iloc[-1] - closes.iloc[-20]) / closes.iloc[-20] * 100
                momentum = min(20.0, max(0.0, mom_raw / 2))

                # Volume spike: today vs 20-day avg, scaled 0-20
                avg_vol = float(volumes.iloc[-20:].mean())
                vol_ratio = float(volumes.iloc[-1]) / avg_vol if avg_vol > 0 else 1.0
                volume_spike = min(20.0, max(0.0, (vol_ratio - 1) * 10))

                # News sentiment (heuristic from yfinance recommendation trend): 0-20
                try:
                    rec = t.recommendations
                    if rec is not None and not rec.empty:
                        latest = rec.iloc[-1]
                        buy_count = int(latest.get("strongBuy", 0) + latest.get("buy", 0))
                        sell_count = int(latest.get("sell", 0) + latest.get("strongSell", 0))
                        total_rec = buy_count + sell_count + int(latest.get("hold", 0))
                        news_sentiment = min(20.0, (buy_count / total_rec * 20) if total_rec else 10.0)
                    else:
                        news_sentiment = 10.0
                except Exception:
                    news_sentiment = 10.0

                # Institutional flow: % institutional ownership as proxy, scaled 0-20
                inst_pct = float(info.get("institutionalOwnershipPercent") or
                                 info.get("heldPercentInstitutions") or 0) * 100
                institutional_flow = min(20.0, inst_pct / 5)

                # Earnings surprise: use trailingEps vs forwardEps gap as proxy, 0-20
                trailing_eps = float(info.get("trailingEps") or 0)
                forward_eps = float(info.get("forwardEps") or 0)
                if trailing_eps and forward_eps and trailing_eps > 0:
                    growth = (forward_eps - trailing_eps) / trailing_eps * 100
                    earnings_surprise = min(20.0, max(0.0, growth / 5))
                else:
                    earnings_surprise = 5.0

                scores = _score_components(
                    momentum, volume_spike, news_sentiment,
                    institutional_flow, earnings_surprise,
                )

                # 52w high for breakout detection
                week52_high = float(info.get("fiftyTwoWeekHigh") or closes.max())
                current_price = float(closes.iloc[-1])
                near_breakout = current_price >= week52_high * 0.95

                revenue_growth = float(
                    (info.get("revenueGrowth") or 0) * 100
                )

                results.append({
                    "ticker": ticker,
                    "score": scores["total"],
                    "score_breakdown": scores,
                    "market_cap": market_cap,
                    "current_price": round(current_price, 2),
                    "volume_ratio": round(vol_ratio, 2),
                    "has_catalyst": volume_spike > 10 or news_sentiment > 15,
                    "near_breakout": near_breakout,
                    "revenue_growth_pct": round(revenue_growth, 1),
                    "week52_high": round(week52_high, 2),
                })
            except Exception:
                continue
        return results

    def _openai_analysis(self, candidate: dict[str, Any]) -> dict[str, Any]:
        """Enrich a candidate with OpenAI bull/bear/action analysis."""
        openai_key = os.getenv("OPENAI_API_KEY")
        if not openai_key:
            return {**candidate, "why_now": "", "bull_case": "", "bear_case": "",
                    "risk": "Unknown", "action": "Research needed"}
        try:
            from openai import OpenAI  # type: ignore[import-untyped]
            import json
            client = OpenAI(api_key=openai_key)
            prompt = (
                f"Ticker: {candidate['ticker']}\n"
                f"Score: {candidate['score']}/100\n"
                f"Market Cap: ${candidate['market_cap']/1e9:.1f}B\n"
                f"Volume ratio vs avg: {candidate['volume_ratio']}x\n"
                f"Near 52w high: {candidate['near_breakout']}\n"
                f"Revenue growth: {candidate['revenue_growth_pct']}%\n\n"
                "Return JSON with keys: why_now, bull_case, bear_case, risk (High/Medium/Low), action. "
                "Each value is one short sentence. No markdown."
            )
            resp = client.chat.completions.create(
                model=_OPENAI_MODEL,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=200,
                temperature=0.3,
            )
            analysis = json.loads(resp.choices[0].message.content or "{}")
            return {**candidate, **analysis}
        except Exception:
            return {**candidate, "why_now": "", "bull_case": "", "bear_case": "",
                    "risk": "Unknown", "action": "Research needed"}
```

- [ ] **Step 4: Run tests — all must pass**

```bash
python -m pytest tests/test_alpha_radar.py -v
```
Expected: all 6 tests PASS

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/alpha_radar.py tests/test_alpha_radar.py
git commit -m "feat(alpha-radar): add AlphaRadarService with 5-factor scoring and OpenAI enrichment"
```

---

## Task 6: TradePlanGenerator

**Files:**
- Create: `src/mypeice/agents/investment/trade_plan.py`

- [ ] **Step 1: Write failing tests**

Add to end of `tests/test_trading_desk.py`:

```python
# Append to tests/test_trading_desk.py
from mypeice.agents.investment.trade_plan import TradePlanGenerator


def test_trade_plan_entry_below_current() -> None:
    gen = TradePlanGenerator()
    plan = gen.generate("ASTS", current_price=38.20, week52_high=45.0)
    entry_low, entry_high = plan["entry_zone_low"], plan["entry_zone_high"]
    assert entry_low < 38.20
    assert entry_high <= 38.20


def test_trade_plan_stop_loss_below_entry() -> None:
    gen = TradePlanGenerator()
    plan = gen.generate("ASTS", current_price=38.20, week52_high=45.0)
    assert plan["stop_loss"] < plan["entry_zone_low"]


def test_trade_plan_target_above_current() -> None:
    gen = TradePlanGenerator()
    plan = gen.generate("ASTS", current_price=38.20, week52_high=45.0)
    assert plan["target"] > 38.20


def test_trade_plan_add_zone_above_52w_high() -> None:
    gen = TradePlanGenerator()
    plan = gen.generate("ASTS", current_price=38.20, week52_high=45.0)
    assert plan["add_zone"] > 45.0


def test_trade_plan_required_keys() -> None:
    gen = TradePlanGenerator()
    plan = gen.generate("ASTS", current_price=38.20, week52_high=45.0)
    for key in ["ticker", "current_price", "entry_zone_low", "entry_zone_high",
                "add_zone", "stop_loss", "target", "risk_reward"]:
        assert key in plan, f"Missing key: {key}"
```

- [ ] **Step 2: Run tests — confirm they fail**

```bash
python -m pytest tests/test_trading_desk.py::test_trade_plan_required_keys -v 2>&1 | head -10
```

- [ ] **Step 3: Implement TradePlanGenerator**

```python
# src/mypeice/agents/investment/trade_plan.py
from __future__ import annotations


class TradePlanGenerator:
    """Generates entry/add/stop/target zones from price and 52w data.

    Conservative defaults:
      entry  = current * [0.95, 1.00]   (5% dip buy zone)
      add    = 52w_high * 1.02          (breakout confirmation add)
      stop   = current * 0.85           (15% stop loss)
      target = current * 1.40           (40% upside target)
    """

    def generate(
        self,
        ticker: str,
        current_price: float,
        week52_high: float,
        entry_dip_pct: float = 0.05,
        stop_pct: float = 0.15,
        target_pct: float = 0.40,
        breakout_pct: float = 0.02,
    ) -> dict[str, object]:
        entry_high = round(current_price, 2)
        entry_low = round(current_price * (1 - entry_dip_pct), 2)
        stop_loss = round(current_price * (1 - stop_pct), 2)
        target = round(current_price * (1 + target_pct), 2)
        add_zone = round(week52_high * (1 + breakout_pct), 2)

        risk = current_price - stop_loss
        reward = target - current_price
        risk_reward = round(reward / risk, 1) if risk > 0 else 0.0

        return {
            "ticker": ticker,
            "current_price": round(current_price, 2),
            "entry_zone_low": entry_low,
            "entry_zone_high": entry_high,
            "entry_zone_label": f"{entry_low}–{entry_high}",
            "add_zone": add_zone,
            "add_zone_label": f"{add_zone} breakout",
            "stop_loss": stop_loss,
            "target": target,
            "risk_reward": risk_reward,
        }
```

- [ ] **Step 4: Run tests — all must pass**

```bash
python -m pytest tests/test_trading_desk.py -v
```
Expected: all tests (7 original + 5 new) PASS

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/trade_plan.py tests/test_trading_desk.py
git commit -m "feat(trade-plan): add TradePlanGenerator with entry/add/stop/target zones"
```

---

## Task 7: API Routes for /trading-desk/*

**Files:**
- Modify: `src/mypeice/api/main.py`

- [ ] **Step 1: Add imports at top of main.py**

After the existing import block (around line 60), add:

```python
from mypeice.agents.investment.trading_desk import TradingDeskService
from mypeice.agents.investment.alpha_radar import AlphaRadarService
from mypeice.agents.investment.trade_plan import TradePlanGenerator
```

- [ ] **Step 2: Instantiate services after existing service setup (around line 144)**

After `alpha_discovery_service = AlphaDiscoveryService()`, add:

```python
trading_desk_service = TradingDeskService(
    portfolio_service=portfolio_service,
    broker_agent=broker_agent,
    price_service=price_service,
)
alpha_radar_service = AlphaRadarService()
trade_plan_generator = TradePlanGenerator()
_watchlist: list[str] = []
```

- [ ] **Step 3: Add the 8 route handlers**

Append to the end of `src/mypeice/api/main.py` (before any existing `if __name__ == "__main__"` block):

```python
# ── Trading Desk routes ────────────────────────────────────────────────────────

class WatchlistAddRequest(BaseModel):
    ticker: str


@app.get("/trading-desk/portfolio")
def trading_desk_portfolio() -> dict:
    """Portfolio KPI summary: value, PnL, cash, regime, risk level."""
    return trading_desk_service.get_portfolio_summary()


@app.get("/trading-desk/positions")
def trading_desk_positions() -> list:
    """Live positions with price, PnL pct, volume status, and AI verdict."""
    return trading_desk_service.get_live_positions()


@app.get("/trading-desk/ai-feed")
def trading_desk_ai_feed() -> list:
    """LLM analyst commentary feed. Results cached 5 min to limit token spend."""
    positions = trading_desk_service.get_live_positions()
    return trading_desk_service.get_ai_feed(positions)


@app.get("/trading-desk/alpha-radar")
def trading_desk_alpha_radar() -> list:
    """Top-5 alpha candidates scored by momentum/volume/news/institutional/earnings."""
    universe = list(set(DEFAULT_UNIVERSE + _watchlist))
    return alpha_radar_service.scan(universe=universe)


@app.get("/trading-desk/alpha-radar/explosive")
def trading_desk_explosive() -> list:
    """Subset of alpha radar candidates that pass the explosive candidate filter."""
    universe = list(set(DEFAULT_UNIVERSE + _watchlist))
    return alpha_radar_service.get_explosive_candidates(universe=universe)


@app.get("/trading-desk/trade-plan/{ticker}")
def trading_desk_trade_plan(ticker: str) -> dict:
    """Generate entry/add/stop/target trade plan for a single ticker."""
    ticker = ticker.upper().strip()
    try:
        import yfinance as yf  # type: ignore[import-untyped]
        info = yf.Ticker(ticker).info
        current = float(info.get("currentPrice") or info.get("regularMarketPrice") or 0)
        week52_high = float(info.get("fiftyTwoWeekHigh") or current * 1.2)
    except Exception:
        raise HTTPException(status_code=502, detail=f"Could not fetch price data for {ticker}.")
    if current <= 0:
        raise HTTPException(status_code=404, detail=f"No price found for {ticker}.")
    return trade_plan_generator.generate(ticker, current_price=current, week52_high=week52_high)


@app.get("/trading-desk/alerts")
def trading_desk_alerts() -> list:
    """Active price and volume alerts across positions and watchlist."""
    positions = trading_desk_service.get_live_positions()
    tickers = [p["ticker"] for p in positions] + _watchlist
    return trading_desk_service.compute_alerts(list(set(tickers)))


@app.get("/trading-desk/watchlist")
def trading_desk_watchlist_get() -> list:
    """Return the in-memory watchlist."""
    return _watchlist


@app.post("/trading-desk/watchlist")
def trading_desk_watchlist_add(req: WatchlistAddRequest) -> dict:
    """Add a ticker to the watchlist. Validates ticker format."""
    from mypeice.agents.investment.ticker_validator import TickerValidator
    v = TickerValidator()
    ticker = req.ticker.upper().strip()
    if not v.is_valid(ticker):
        raise HTTPException(status_code=400, detail=f"'{ticker}' is not a valid ticker symbol.")
    if ticker not in _watchlist:
        _watchlist.append(ticker)
    return {"watchlist": _watchlist}
```

Also add this import at the top of main.py alongside the new service imports:

```python
from mypeice.agents.investment.alpha_radar import DEFAULT_UNIVERSE
```

- [ ] **Step 4: Serve trading_desk.html**

Find the existing `@app.get("/", include_in_schema=False)` route (around line 345) and add a sibling route:

```python
@app.get("/trading-desk", include_in_schema=False)
def trading_desk_page() -> FileResponse:
    return FileResponse(str(web_dir / "trading_desk.html"))
```

- [ ] **Step 5: Verify routes load without error**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -c "from mypeice.api.main import app; print('OK')"
```
Expected: `OK` with no import errors.

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/api/main.py
git commit -m "feat(api): add /trading-desk/* routes — portfolio, positions, ai-feed, alpha-radar, alerts, watchlist"
```

---

## Task 8: Frontend — HTML + CSS

**Files:**
- Create: `src/mypeice/web/trading_desk.html`
- Create: `src/mypeice/web/static/trading_desk.css`

- [ ] **Step 1: Create trading_desk.css**

```css
/* src/mypeice/web/static/trading_desk.css */
:root {
  --bg: #0d1117;
  --surface: #161b22;
  --border: #30363d;
  --text: #e6edf3;
  --muted: #8b949e;
  --green: #3fb950;
  --red: #f85149;
  --yellow: #d29922;
  --blue: #58a6ff;
  --accent: #1f6feb;
}

* { box-sizing: border-box; margin: 0; padding: 0; }

body {
  background: var(--bg);
  color: var(--text);
  font-family: "SF Mono", "Fira Code", monospace;
  font-size: 13px;
  min-height: 100vh;
}

header {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 20px;
  border-bottom: 1px solid var(--border);
  background: var(--surface);
}

header h1 { font-size: 15px; font-weight: 600; }
.live-badge {
  background: var(--green);
  color: #000;
  font-size: 10px;
  font-weight: 700;
  padding: 2px 6px;
  border-radius: 3px;
}
.back-link { margin-left: auto; color: var(--blue); text-decoration: none; font-size: 12px; }

.kpi-bar {
  display: grid;
  grid-template-columns: repeat(5, 1fr);
  gap: 1px;
  border-bottom: 1px solid var(--border);
}
.kpi-cell {
  background: var(--surface);
  padding: 14px 18px;
}
.kpi-label { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: 0.5px; }
.kpi-value { font-size: 20px; font-weight: 700; margin-top: 4px; }
.kpi-value.pos { color: var(--green); }
.kpi-value.neg { color: var(--red); }

.main-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 0;
}

.section {
  border-bottom: 1px solid var(--border);
  padding: 0;
}
.section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 18px;
  border-bottom: 1px solid var(--border);
  background: var(--surface);
}
.section-title { font-size: 11px; font-weight: 700; letter-spacing: 1px; text-transform: uppercase; color: var(--muted); }
.refresh-hint { font-size: 10px; color: var(--muted); }

/* Positions table */
.pos-table { width: 100%; border-collapse: collapse; }
.pos-table th {
  text-align: left;
  padding: 8px 18px;
  color: var(--muted);
  font-size: 11px;
  text-transform: uppercase;
  border-bottom: 1px solid var(--border);
}
.pos-table td { padding: 10px 18px; border-bottom: 1px solid var(--border); }
.pos-table tr:hover td { background: #1c2128; }

.verdict { font-weight: 700; font-size: 12px; }
.verdict.HOLD { color: var(--green); }
.verdict.WATCH { color: var(--yellow); }
.verdict.REVIEW { color: var(--red); }
.verdict.TRIM { color: var(--blue); }

/* Two-column bottom grid */
.bottom-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
}

/* AI Feed */
.feed-list { padding: 0; list-style: none; max-height: 340px; overflow-y: auto; }
.feed-entry { padding: 12px 18px; border-bottom: 1px solid var(--border); }
.feed-time { color: var(--muted); font-size: 11px; }
.feed-ticker { color: var(--blue); font-weight: 700; }
.feed-summary { margin-top: 2px; }
.feed-action { color: var(--green); margin-top: 4px; font-style: italic; }

/* Alpha Radar */
.radar-right { border-left: 1px solid var(--border); }
.radar-list { list-style: none; padding: 0; }
.radar-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 18px;
  border-bottom: 1px solid var(--border);
  cursor: pointer;
}
.radar-item:hover { background: #1c2128; }
.radar-rank { color: var(--muted); font-size: 11px; width: 16px; }
.radar-ticker { font-weight: 700; color: var(--blue); width: 60px; }
.radar-score { font-size: 16px; font-weight: 700; color: var(--green); }
.radar-action { font-size: 11px; color: var(--muted); flex: 1; }

/* Alerts */
.alert-list { list-style: none; padding: 0; }
.alert-item { display: flex; align-items: center; gap: 8px; padding: 10px 18px; border-bottom: 1px solid var(--border); }
.alert-dot { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
.alert-dot.high { background: var(--red); }
.alert-dot.medium { background: var(--yellow); }
.alert-msg { font-size: 12px; }

/* Modal */
.modal-overlay {
  display: none;
  position: fixed; inset: 0;
  background: rgba(0,0,0,0.7);
  z-index: 100;
  align-items: center;
  justify-content: center;
}
.modal-overlay.open { display: flex; }
.modal {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 24px;
  min-width: 360px;
  max-width: 480px;
}
.modal h2 { font-size: 16px; margin-bottom: 16px; }
.modal-row { display: flex; justify-content: space-between; padding: 6px 0; border-bottom: 1px solid var(--border); font-size: 13px; }
.modal-row:last-child { border: none; }
.modal-label { color: var(--muted); }
.modal-actions { display: flex; gap: 10px; margin-top: 18px; }
.btn { padding: 8px 16px; border: 1px solid var(--border); background: var(--bg); color: var(--text); cursor: pointer; border-radius: 4px; font-family: inherit; font-size: 12px; }
.btn:hover { background: var(--surface); }
.btn-primary { background: var(--accent); border-color: var(--accent); color: #fff; }
.btn-primary:hover { opacity: 0.85; }

.loading { padding: 20px 18px; color: var(--muted); font-size: 12px; }
```

- [ ] **Step 2: Create trading_desk.html**

```html
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Alpha Trading Desk</title>
  <link rel="stylesheet" href="/dashboard/static/trading_desk.css" />
</head>
<body>

<header>
  <h1>🚀 Alpha Trading Desk</h1>
  <span class="live-badge" id="live-badge">⚡ LIVE</span>
  <a class="back-link" href="/dashboard">← Dashboard</a>
</header>

<!-- KPI Bar -->
<div class="kpi-bar">
  <div class="kpi-cell">
    <div class="kpi-label">Portfolio</div>
    <div class="kpi-value" id="kpi-value">—</div>
  </div>
  <div class="kpi-cell">
    <div class="kpi-label">PnL Today</div>
    <div class="kpi-value" id="kpi-pnl">—</div>
  </div>
  <div class="kpi-cell">
    <div class="kpi-label">Cash</div>
    <div class="kpi-value" id="kpi-cash">—</div>
  </div>
  <div class="kpi-cell">
    <div class="kpi-label">Regime</div>
    <div class="kpi-value" id="kpi-regime">—</div>
  </div>
  <div class="kpi-cell">
    <div class="kpi-label">Risk</div>
    <div class="kpi-value" id="kpi-risk">—</div>
  </div>
</div>

<!-- Live Positions -->
<div class="section">
  <div class="section-header">
    <span class="section-title">Live Positions</span>
    <span class="refresh-hint" id="pos-refresh-hint">refreshing…</span>
  </div>
  <table class="pos-table">
    <thead>
      <tr>
        <th>Ticker</th>
        <th>Price</th>
        <th>PnL</th>
        <th>Volume</th>
        <th>AI Verdict</th>
      </tr>
    </thead>
    <tbody id="positions-body">
      <tr><td colspan="5" class="loading">Loading positions…</td></tr>
    </tbody>
  </table>
</div>

<!-- Bottom two-column grid -->
<div class="bottom-grid">

  <!-- AI Trader Feed -->
  <div class="section">
    <div class="section-header">
      <span class="section-title">AI Trader Feed</span>
      <span class="refresh-hint" id="feed-refresh-hint">refreshing…</span>
    </div>
    <ul class="feed-list" id="feed-list">
      <li class="loading">Generating analysis…</li>
    </ul>
  </div>

  <!-- Alpha Radar + Alerts -->
  <div class="radar-right">
    <div class="section">
      <div class="section-header">
        <span class="section-title">Alpha Radar™</span>
        <span class="refresh-hint" id="radar-refresh-hint">scanning…</span>
      </div>
      <ul class="radar-list" id="radar-list">
        <li class="loading">Scanning universe…</li>
      </ul>
    </div>
    <div class="section">
      <div class="section-header">
        <span class="section-title">Alerts</span>
      </div>
      <ul class="alert-list" id="alert-list">
        <li class="loading">Watching for alerts…</li>
      </ul>
    </div>
  </div>
</div>

<!-- Trade Plan Modal -->
<div class="modal-overlay" id="modal-overlay">
  <div class="modal">
    <h2 id="modal-title">Trade Plan</h2>
    <div id="modal-body"></div>
    <div class="modal-actions">
      <button class="btn btn-primary" id="modal-watchlist-btn">⭐ Add to Watchlist</button>
      <button class="btn" id="modal-close-btn">✓ Noted</button>
    </div>
  </div>
</div>

<script src="/dashboard/static/trading_desk.js"></script>
</body>
</html>
```

- [ ] **Step 3: Commit**

```bash
git add src/mypeice/web/trading_desk.html src/mypeice/web/static/trading_desk.css
git commit -m "feat(trading-desk): add HTML page and dark terminal CSS theme"
```

---

## Task 9: Frontend — JavaScript (polling + rendering)

**Files:**
- Create: `src/mypeice/web/static/trading_desk.js`

- [ ] **Step 1: Create trading_desk.js**

```javascript
// src/mypeice/web/static/trading_desk.js
"use strict";

// ── Helpers ──────────────────────────────────────────────────────────────────

function fmt_usd(n) {
  return "$" + Number(n || 0).toLocaleString("en-US", {minimumFractionDigits: 0, maximumFractionDigits: 0});
}

function fmt_pct(n) {
  const v = Number(n || 0);
  return (v >= 0 ? "+" : "") + v.toFixed(2) + "%";
}

async function apiFetch(url) {
  try {
    const res = await fetch(url);
    if (!res.ok) throw new Error(`${url}: ${res.status}`);
    return await res.json();
  } catch (e) {
    console.warn("fetch error", url, e);
    return null;
  }
}

// ── Portfolio KPIs ────────────────────────────────────────────────────────────

async function refreshPortfolio() {
  const data = await apiFetch("/trading-desk/portfolio");
  if (!data) return;
  document.getElementById("kpi-value").textContent = fmt_usd(data.portfolio_value);
  const pnlEl = document.getElementById("kpi-pnl");
  pnlEl.textContent = fmt_pct(data.pnl_today_pct);
  pnlEl.className = "kpi-value " + (data.pnl_today_pct >= 0 ? "pos" : "neg");
  document.getElementById("kpi-cash").textContent = fmt_usd(data.cash);
  document.getElementById("kpi-regime").textContent = data.regime || "—";
  document.getElementById("kpi-risk").textContent = data.risk_level || "—";
}

// ── Positions ─────────────────────────────────────────────────────────────────

async function refreshPositions() {
  const data = await apiFetch("/trading-desk/positions");
  const hint = document.getElementById("pos-refresh-hint");
  if (!data) { hint.textContent = "error"; return; }
  hint.textContent = "updated " + new Date().toLocaleTimeString();
  const tbody = document.getElementById("positions-body");
  if (!data.length) {
    tbody.innerHTML = '<tr><td colspan="5" class="loading">No positions found.</td></tr>';
    return;
  }
  tbody.innerHTML = data.map(p => `
    <tr>
      <td><strong>${p.ticker}</strong></td>
      <td>${p.price != null ? "$" + Number(p.price).toFixed(2) : "—"}</td>
      <td class="${p.pnl_pct >= 0 ? "pos" : "neg"}">${fmt_pct(p.pnl_pct)}</td>
      <td>${p.volume_status || "—"}</td>
      <td><span class="verdict ${p.ai_verdict}">${p.ai_verdict || "—"}</span></td>
    </tr>
  `).join("");
}

// ── AI Feed ───────────────────────────────────────────────────────────────────

async function refreshFeed() {
  const data = await apiFetch("/trading-desk/ai-feed");
  const hint = document.getElementById("feed-refresh-hint");
  if (!data) { hint.textContent = "error"; return; }
  hint.textContent = "updated " + new Date().toLocaleTimeString();
  const list = document.getElementById("feed-list");
  if (!data.length) {
    list.innerHTML = '<li class="loading">No events yet.</li>';
    return;
  }
  list.innerHTML = data.map(e => `
    <li class="feed-entry">
      <div>
        <span class="feed-time">${e.time || ""}</span>
        <span class="feed-ticker"> ${e.ticker || ""}</span>
        — <span class="feed-summary">${e.summary || ""}</span>
      </div>
      ${e.reason ? `<div style="color:var(--muted);margin-top:3px;">${e.reason}</div>` : ""}
      ${e.assessment ? `<div style="color:var(--muted);margin-top:2px;">${e.assessment}</div>` : ""}
      ${e.action ? `<div class="feed-action">→ ${e.action}</div>` : ""}
    </li>
  `).join("");
}

// ── Alpha Radar ───────────────────────────────────────────────────────────────

let _radarData = [];

async function refreshRadar() {
  const data = await apiFetch("/trading-desk/alpha-radar");
  const hint = document.getElementById("radar-refresh-hint");
  if (!data) { hint.textContent = "error"; return; }
  hint.textContent = "updated " + new Date().toLocaleTimeString();
  _radarData = data;
  const list = document.getElementById("radar-list");
  if (!data.length) {
    list.innerHTML = '<li class="loading">No candidates found.</li>';
    return;
  }
  list.innerHTML = data.map((c, i) => `
    <li class="radar-item" data-ticker="${c.ticker}">
      <span class="radar-rank">${i + 1}</span>
      <span class="radar-ticker">${c.ticker}</span>
      <span class="radar-score">${Math.round(c.score || 0)}</span>
      <span class="radar-action">${c.action || "Research"}</span>
      <span>📈</span>
    </li>
  `).join("");

  // Wire click → open trade plan modal
  list.querySelectorAll(".radar-item").forEach(el => {
    el.addEventListener("click", () => openTradePlan(el.dataset.ticker));
  });
}

// ── Alerts ────────────────────────────────────────────────────────────────────

async function refreshAlerts() {
  const data = await apiFetch("/trading-desk/alerts");
  const list = document.getElementById("alert-list");
  if (!data) return;
  if (!data.length) {
    list.innerHTML = '<li class="loading" style="color:var(--muted)">No alerts.</li>';
    return;
  }
  list.innerHTML = data.map(a => `
    <li class="alert-item">
      <span class="alert-dot ${a.severity || "medium"}"></span>
      <span class="alert-msg">${a.message}</span>
    </li>
  `).join("");
}

// ── Trade Plan Modal ──────────────────────────────────────────────────────────

let _activeTicker = null;

async function openTradePlan(ticker) {
  _activeTicker = ticker;
  const data = await apiFetch(`/trading-desk/trade-plan/${ticker}`);
  if (!data) return;
  document.getElementById("modal-title").textContent = ticker + " Trade Plan";
  document.getElementById("modal-body").innerHTML = `
    <div class="modal-row"><span class="modal-label">Current</span><span>$${data.current_price}</span></div>
    <div class="modal-row"><span class="modal-label">Entry Zone</span><span>${data.entry_zone_label}</span></div>
    <div class="modal-row"><span class="modal-label">Add Zone</span><span>${data.add_zone_label}</span></div>
    <div class="modal-row"><span class="modal-label">Stop Loss</span><span style="color:var(--red)">$${data.stop_loss}</span></div>
    <div class="modal-row"><span class="modal-label">Target</span><span style="color:var(--green)">$${data.target}</span></div>
    <div class="modal-row"><span class="modal-label">Risk/Reward</span><span>1:${data.risk_reward}</span></div>
  `;
  // Also show bull/bear from radar data if available
  const candidate = _radarData.find(c => c.ticker === ticker);
  if (candidate) {
    document.getElementById("modal-body").innerHTML += `
      <div class="modal-row" style="margin-top:8px"><span class="modal-label">Why Now</span><span style="max-width:260px;text-align:right">${candidate.why_now || "—"}</span></div>
      <div class="modal-row"><span class="modal-label">Bull</span><span style="color:var(--green);max-width:260px;text-align:right">${candidate.bull_case || "—"}</span></div>
      <div class="modal-row"><span class="modal-label">Bear</span><span style="color:var(--red);max-width:260px;text-align:right">${candidate.bear_case || "—"}</span></div>
    `;
  }
  document.getElementById("modal-overlay").classList.add("open");
}

document.getElementById("modal-close-btn").addEventListener("click", () => {
  document.getElementById("modal-overlay").classList.remove("open");
  _activeTicker = null;
});

document.getElementById("modal-watchlist-btn").addEventListener("click", async () => {
  if (!_activeTicker) return;
  await fetch("/trading-desk/watchlist", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({ticker: _activeTicker}),
  });
  document.getElementById("modal-watchlist-btn").textContent = "⭐ Added!";
  setTimeout(() => {
    document.getElementById("modal-watchlist-btn").textContent = "⭐ Add to Watchlist";
  }, 2000);
});

document.getElementById("modal-overlay").addEventListener("click", (e) => {
  if (e.target === document.getElementById("modal-overlay")) {
    document.getElementById("modal-overlay").classList.remove("open");
  }
});

// ── Polling schedule ──────────────────────────────────────────────────────────

function startPolling() {
  // Immediate first load
  refreshPortfolio();
  refreshPositions();
  refreshFeed();
  refreshAlerts();
  refreshRadar();

  // Recurring intervals
  setInterval(refreshPortfolio, 30_000);
  setInterval(refreshAlerts, 30_000);
  setInterval(refreshPositions, 60_000);
  setInterval(refreshFeed, 60_000);
  setInterval(refreshRadar, 300_000);
}

startPolling();
```

- [ ] **Step 2: Commit**

```bash
git add src/mypeice/web/static/trading_desk.js
git commit -m "feat(trading-desk): add JS polling, rendering, and trade plan modal"
```

---

## Task 10: Add Trading Desk link to index.html + wire __init__.py

**Files:**
- Modify: `src/mypeice/web/index.html`
- Modify: `src/mypeice/agents/investment/__init__.py`

- [ ] **Step 1: Add nav link to index.html**

In `src/mypeice/web/index.html`, find the first `<section>` or header area. Add a navigation link before the main content:

```html
<!-- Add inside <body>, before the first <section> -->
<div style="padding:10px 20px;background:#161b22;border-bottom:1px solid #30363d;display:flex;gap:16px;font-size:12px;">
  <strong style="color:#e6edf3;">MYPEICE</strong>
  <a href="/dashboard" style="color:#58a6ff;text-decoration:none;">Weekly Plan</a>
  <a href="/trading-desk" style="color:#58a6ff;text-decoration:none;">🚀 Trading Desk</a>
</div>
```

- [ ] **Step 2: Export new services from __init__.py if needed**

```bash
grep -n "TradingDeskService\|AlphaRadarService\|TradePlanGenerator\|TickerValidator" \
  src/mypeice/agents/investment/__init__.py
```

If not present and the pattern in `__init__.py` re-exports classes, add:

```python
from mypeice.agents.investment.ticker_validator import TickerValidator
from mypeice.agents.investment.trading_desk import TradingDeskService
from mypeice.agents.investment.alpha_radar import AlphaRadarService
from mypeice.agents.investment.trade_plan import TradePlanGenerator
```

- [ ] **Step 3: Run the full test suite to catch any regressions**

```bash
python -m pytest tests/ -x -q 2>&1 | tail -20
```
Expected: all existing tests pass; new tests pass.

- [ ] **Step 4: Final commit**

```bash
git add src/mypeice/web/index.html src/mypeice/agents/investment/__init__.py
git commit -m "feat(trading-desk): add nav link from main dashboard + export new services"
```

---

## Self-Review

**Spec coverage check:**

| Spec requirement | Covered in task |
|-----------------|----------------|
| Separate HTML page at /trading-desk | Task 8, Task 9 |
| Portfolio KPI bar (value, PnL, cash, regime, risk) | Task 4, Task 7, Task 9 |
| Live Positions with AI verdict | Task 4, Task 7, Task 9 |
| AI Trader Feed (LLM commentary) | Task 4, Task 7, Task 9 |
| Alpha Radar™ with 5-factor score | Task 5, Task 7 |
| Trade Plan Generator (entry/add/stop/target) | Task 6, Task 7, Task 9 |
| Alert engine (price >5%, volume >3x) | Task 4, Task 7, Task 9 |
| Watchlist (add, view) | Task 7, Task 9 |
| TickerValidator P0 | Task 1 |
| alpha-discovery/latest 404 fix P0 | Task 2 |
| sync-analysis 409 frontend fix P0 | Task 3 |
| "Trading Desk" nav link in index.html | Task 10 |

All spec requirements accounted for. ✓
