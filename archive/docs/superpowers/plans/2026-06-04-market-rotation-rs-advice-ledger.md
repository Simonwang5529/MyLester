# Market Rotation → Relative Strength → Advice Ledger Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Wire market style rotation, per-ticker relative strength, and advice-ledger outcome tracking into a closed loop so the system answers "where is money rotating, who is being protected, what did we advise, and was it right?"

**Architecture:** Option B — standalone engines with API endpoints plus plan integration. `RelativeStrengthEngine` and the enhanced `StyleRotationEngine` are callable from both the weekly plan flow and independent API routes. The plan captures a snapshot at generation time; the dashboard can also refresh both engines directly without re-running a full plan.

**Tech Stack:** Python 3.12, SQLite (via existing `sqlite3`), FastAPI, yfinance (already in use), vanilla JS dashboard.

---

## File Map

| File | Change |
|------|--------|
| `src/mypeice/agents/investment/models.py` | Add `high`, `low`, `open_price`, `avg_volume_20d` fields to `PriceQuote` |
| `src/mypeice/agents/investment/prices.py` | Extract those four fields in `get_current_price()` |
| `src/mypeice/agents/investment/style_rotation.py` | Add Semis group, Cash group, volume confirmation, 3-day persistence, `as_of`/`market_regime`/`rotation_score` output |
| `src/mypeice/agents/investment/relative_strength.py` | **New** — `RelativeStrengthEngine`, `RS_MULTIPLIERS` |
| `src/mypeice/agents/investment/agent_advice_ledger.py` | Add `rotation_status`, `rs_status` columns + optional `relative_strength` param in `record_weekly_plan` |
| `src/mypeice/agents/investment/weekly_plan.py` | Add `rs_engine` param, `_rs_context()`, `_apply_rs_gate()`, RS multiplier on ranking score, `relative_strength` in output |
| `src/mypeice/api/main.py` | Instantiate `RelativeStrengthEngine`; add `GET /investment/market/rotation` and `GET /investment/market/relative-strength`; pass `relative_strength` to `record_weekly_plan` |
| `src/mypeice/web/index.html` | Add RS Leaderboard and Advice Ledger `<section>` elements + nav links |
| `src/mypeice/web/static/dashboard.js` | Add `renderRelativeStrength()`, `renderAdviceLedger()`, fetch calls |
| `tests/test_prices_quote.py` | **New** — unit tests for extended `PriceQuote` |
| `tests/test_style_rotation.py` | **New** — tests for Semis/Cash groups, volume, persistence, output shape |
| `tests/test_relative_strength.py` | **New** — unit tests for `RelativeStrengthEngine` |
| `tests/test_agent_advice_ledger.py` | Extend — test `rotation_status`/`rs_status` columns |

---

### Task 1: Extend PriceQuote dataclass

**Files:**
- Modify: `src/mypeice/agents/investment/models.py`
- Modify: `src/mypeice/agents/investment/prices.py`
- Create: `tests/test_prices_quote.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/test_prices_quote.py
from __future__ import annotations
from mypeice.agents.investment.models import PriceQuote


def test_price_quote_has_intraday_fields():
    q = PriceQuote(ticker="NVDA", price=100.0, change_pct=1.5, volume=5_000_000, timestamp="2026-06-04")
    assert q.high is None
    assert q.low is None
    assert q.open_price is None
    assert q.avg_volume_20d is None


def test_price_quote_with_intraday_fields():
    q = PriceQuote(
        ticker="NVDA", price=110.0, change_pct=1.5, volume=5_000_000,
        timestamp="2026-06-04", high=115.0, low=108.0, open_price=109.0, avg_volume_20d=4_000_000,
    )
    assert q.high == 115.0
    assert q.low == 108.0
    assert q.open_price == 109.0
    assert q.avg_volume_20d == 4_000_000


def test_price_quote_dict_includes_all_fields():
    q = PriceQuote(
        ticker="NVDA", price=110.0, change_pct=1.5, volume=5_000_000,
        timestamp="2026-06-04", high=115.0, low=108.0, open_price=109.0, avg_volume_20d=4_000_000,
    )
    d = q.__dict__
    assert "high" in d
    assert "low" in d
    assert "open_price" in d
    assert "avg_volume_20d" in d
```

- [ ] **Step 2: Run to confirm failure**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_prices_quote.py -v 2>&1 | head -30
```
Expected: `AttributeError` or `ImportError` — `PriceQuote` lacks these fields.

- [ ] **Step 3: Extend PriceQuote in models.py**

Replace the `PriceQuote` dataclass in `src/mypeice/agents/investment/models.py`:

```python
@dataclass(frozen=True)
class PriceQuote:
    ticker: str
    price: float
    change_pct: float | None
    volume: int | None
    timestamp: str
    high: float | None = None
    low: float | None = None
    open_price: float | None = None
    avg_volume_20d: int | None = None
```

- [ ] **Step 4: Extend get_current_price() in prices.py**

In `get_current_price()`, after the `volume` block and before building `PriceQuote`, add:

```python
        high = None
        if "High" in hist and not hist["High"].dropna().empty:
            high = round(float(hist["High"].dropna().iloc[-1]), 4)

        low = None
        if "Low" in hist and not hist["Low"].dropna().empty:
            low = round(float(hist["Low"].dropna().iloc[-1]), 4)

        open_price = None
        if "Open" in hist and not hist["Open"].dropna().empty:
            open_price = round(float(hist["Open"].dropna().iloc[-1]), 4)

        avg_volume_20d = None
        if "Volume" in hist:
            vol_series = hist["Volume"].dropna()
            if len(vol_series) >= 20:
                avg_volume_20d = int(vol_series.iloc[-20:].mean())
            elif not vol_series.empty:
                avg_volume_20d = int(vol_series.mean())
```

Then update the `PriceQuote(...)` constructor call to pass the new fields:

```python
        quote = PriceQuote(
            ticker=symbol,
            price=round(price, 4),
            change_pct=change_pct,
            volume=volume,
            timestamp=timestamp,
            high=high,
            low=low,
            open_price=open_price,
            avg_volume_20d=avg_volume_20d,
        )
```

- [ ] **Step 5: Run tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_prices_quote.py -v
```
Expected: all 3 pass.

- [ ] **Step 6: Verify existing tests still pass**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/ -x -q --ignore=tests/test_investment_agent.py 2>&1 | tail -20
```

- [ ] **Step 7: Commit**

```bash
git add src/mypeice/agents/investment/models.py src/mypeice/agents/investment/prices.py tests/test_prices_quote.py
git commit -m "feat(prices): add high/low/open_price/avg_volume_20d to PriceQuote"
```

---

### Task 2: Enhance StyleRotationEngine

**Files:**
- Modify: `src/mypeice/agents/investment/style_rotation.py`
- Create: `tests/test_style_rotation.py`

**What changes:**
- Add `"Semis"` group with ETF tickers `("SMH", "SOXX")` and members `("SMCI", "QCOM", "MU", "INTC", "TXN")`
- Remove `"SMH"`, `"SOXX"` from AI Growth tickers (keep only `("XLK",)`)
- Add `"Cash"` pseudo-group (no tickers, always `status="valid"`, multiplier=1.0)
- `StyleRotationEngine.analyze()` accepts optional `today: str | None = None` and computes:
  - `volume_score`: `volume / avg_volume_20d` for each ETF ticker — boosts confidence when ≥ 1.2
  - `persistence_score`: if `price_service` has `get_price_range`, fetch last 5 calendar days and count how many closed below previous day (for weak) or above (for strong) — out of 3 trading days
  - `rotation_score`: composite 0–100 = `status_base + volume_boost + persistence_boost`
  - `as_of`: ISO date string (today)
  - `market_regime`: derived inline using same logic as `_playbook_regime_label` (move/copy that logic into the engine so the API endpoint returns it without needing weekly_plan context)

**Status thresholds stay the same** (`_status()` unchanged).

- [ ] **Step 1: Write failing tests**

```python
# tests/test_style_rotation.py
from __future__ import annotations
from datetime import date, timedelta
from typing import Any

from mypeice.agents.investment.style_rotation import StyleRotationEngine, STYLE_GROUPS, style_for_ticker


class StubPriceService:
    def __init__(self, changes: dict[str, float] | None = None, volumes: dict[str, int] | None = None):
        self._changes = changes or {}
        self._volumes = volumes or {}

    def get_current_price(self, ticker: str) -> dict[str, Any]:
        t = ticker.upper()
        return {
            "ticker": t,
            "price": 100.0,
            "change_pct": self._changes.get(t, 0.0),
            "volume": self._volumes.get(t, 1_000_000),
            "avg_volume_20d": 1_000_000,
        }

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        start = date.fromisoformat(start_date)
        return [
            {"date": (start + timedelta(days=i)).isoformat(), "close": 100.0 - i * 0.5, "volume": 1_000_000}
            for i in range(5)
        ]


def test_semis_group_exists():
    names = [g.name for g in STYLE_GROUPS]
    assert "Semis" in names


def test_ai_growth_no_longer_has_smh_etf():
    ai = next(g for g in STYLE_GROUPS if g.name == "AI Growth")
    assert "SMH" not in ai.tickers
    assert "SOXX" not in ai.tickers


def test_cash_group_exists():
    names = [g.name for g in STYLE_GROUPS]
    assert "Cash" in names


def test_analyze_returns_as_of_and_market_regime():
    svc = StubPriceService(changes={"SPY": 0.1})
    engine = StyleRotationEngine(svc)
    result = engine.analyze()
    assert "as_of" in result
    assert "market_regime" in result


def test_analyze_returns_rotation_score_per_group():
    svc = StubPriceService(changes={"XLF": 2.0, "SPY": 0.3})
    engine = StyleRotationEngine(svc)
    result = engine.analyze()
    fin = result["groups"]["Financial"]
    assert "rotation_score" in fin
    assert isinstance(fin["rotation_score"], (int, float))


def test_semis_weak_when_smh_drops():
    svc = StubPriceService(changes={"SMH": -2.0, "SOXX": -1.8, "SPY": 0.5})
    engine = StyleRotationEngine(svc)
    result = engine.analyze()
    assert result["groups"]["Semis"]["status"] == "weak"


def test_cash_always_valid():
    svc = StubPriceService()
    engine = StyleRotationEngine(svc)
    result = engine.analyze()
    assert result["groups"]["Cash"]["status"] == "valid"


def test_volume_boost_increases_rotation_score():
    high_vol = StubPriceService(
        changes={"XLF": 2.0, "SPY": 0.3},
        volumes={"XLF": 2_500_000},
    )
    low_vol = StubPriceService(
        changes={"XLF": 2.0, "SPY": 0.3},
        volumes={"XLF": 800_000},
    )
    high_vol_svc = type("S", (), {"get_current_price": lambda self, t: {
        "ticker": t, "price": 100.0,
        "change_pct": {"XLF": 2.0, "SPY": 0.3}.get(t.upper(), 0.0),
        "volume": 2_500_000 if t.upper() == "XLF" else 1_000_000,
        "avg_volume_20d": 1_000_000,
    }})()
    low_vol_svc = type("S", (), {"get_current_price": lambda self, t: {
        "ticker": t, "price": 100.0,
        "change_pct": {"XLF": 2.0, "SPY": 0.3}.get(t.upper(), 0.0),
        "volume": 800_000 if t.upper() == "XLF" else 1_000_000,
        "avg_volume_20d": 1_000_000,
    }})()
    high_score = StyleRotationEngine(high_vol_svc).analyze()["groups"]["Financial"]["rotation_score"]
    low_score = StyleRotationEngine(low_vol_svc).analyze()["groups"]["Financial"]["rotation_score"]
    assert high_score >= low_score


def test_style_for_ticker_semis():
    assert style_for_ticker("SMCI") in ("AI Growth", "Semis")
    assert style_for_ticker("MU") == "Semis"
```

- [ ] **Step 2: Run to confirm failures**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_style_rotation.py -v 2>&1 | head -40
```
Expected: multiple failures — missing Semis group, Cash group, missing fields.

- [ ] **Step 3: Rewrite style_rotation.py**

Replace the entire file content:

```python
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any


@dataclass(frozen=True)
class StyleGroup:
    name: str
    tickers: tuple[str, ...]
    members: tuple[str, ...]


STYLE_GROUPS: tuple[StyleGroup, ...] = (
    StyleGroup(
        name="AI Growth",
        tickers=("XLK",),
        members=("NVDA", "AVGO", "AMD", "MRVL", "ARM", "ALAB", "CRDO", "ANET"),
    ),
    StyleGroup(
        name="Semis",
        tickers=("SMH", "SOXX"),
        members=("SMCI", "QCOM", "MU", "INTC", "TXN", "ON", "MCHP"),
    ),
    StyleGroup(
        name="Software",
        tickers=("IGV", "WCLD"),
        members=("MSFT", "ORCL", "PLTR", "DDOG", "SNOW", "CRWD", "PANW", "NET"),
    ),
    StyleGroup(
        name="Financial",
        tickers=("XLF",),
        members=("JPM", "BAC", "GS", "MS", "C", "WFC", "HOOD", "SOFI", "AFRM"),
    ),
    StyleGroup(
        name="Healthcare",
        tickers=("XLV", "IBB"),
        members=("LLY", "UNH", "JNJ", "PFE", "MRNA", "VRTX", "HIMS", "VKTX"),
    ),
    StyleGroup(
        name="Small Cap",
        tickers=("IWM", "IWO"),
        members=("RKLB", "IONQ", "RGTI", "QBTS", "OKLO", "SMR", "WULF", "CRDO", "ALAB"),
    ),
    StyleGroup(
        name="Cash",
        tickers=(),
        members=(),
    ),
)

# Base scores by status for rotation_score composite
_STATUS_BASE = {"strong": 70, "neutral": 50, "weak": 25, "valid": 50, "unknown": 50}


class StyleRotationEngine:
    """Classify broad style leadership from same-day ETF price reactions."""

    def __init__(self, price_service: Any, *, benchmark: str = "SPY") -> None:
        self.price_service = price_service
        self.benchmark = benchmark.upper()

    def analyze(self, *, today: str | None = None) -> dict[str, Any]:
        as_of = today or date.today().isoformat()
        benchmark_quote = _safe_quote(self.price_service, self.benchmark)
        benchmark_change = benchmark_quote.get("change_pct")
        groups: dict[str, Any] = {}
        for group in STYLE_GROUPS:
            if group.name == "Cash":
                groups["Cash"] = {
                    "style": "Cash",
                    "tickers": [],
                    "change_pct": None,
                    "relative_to_benchmark_pct": None,
                    "status": "valid",
                    "position_size_multiplier": 1.0,
                    "rotation_score": 50,
                    "volume_ratio": None,
                    "reason": "Cash is always a valid allocation when setups are scarce.",
                }
                continue
            quotes = [_safe_quote(self.price_service, t) for t in group.tickers]
            quotes = [q for q in quotes if q.get("change_pct") is not None]
            avg_change = (
                None if not quotes
                else sum(q["change_pct"] for q in quotes) / len(quotes)
            )
            avg_volume_ratio = _avg_volume_ratio(quotes)
            persistence = _persistence_score(self.price_service, group, as_of)
            groups[group.name] = _style_row(
                group,
                avg_change,
                benchmark_change,
                avg_volume_ratio,
                persistence,
            )
        market_regime = _derive_market_regime(groups)
        return {
            "as_of": as_of,
            "benchmark": self.benchmark,
            "benchmark_change_pct": benchmark_change,
            "market_regime": market_regime,
            "groups": groups,
        }


def style_for_ticker(ticker: str, narrative: str | None = None) -> str | None:
    symbol = str(ticker or "").upper()
    narrative_text = str(narrative or "").lower()
    if "ai" in narrative_text or "semiconductor" in narrative_text:
        return "AI Growth"
    for group in STYLE_GROUPS:
        if symbol in group.members:
            return group.name
    return None


# ── internal helpers ──────────────────────────────────────────────────────────

def _safe_quote(price_service: Any, ticker: str) -> dict[str, Any]:
    try:
        return price_service.get_current_price(ticker) or {}
    except Exception:
        return {}


def _avg_volume_ratio(quotes: list[dict[str, Any]]) -> float | None:
    ratios = []
    for q in quotes:
        vol = q.get("volume")
        avg = q.get("avg_volume_20d")
        if vol is not None and avg and avg > 0:
            ratios.append(vol / avg)
    return round(sum(ratios) / len(ratios), 3) if ratios else None


def _persistence_score(price_service: Any, group: StyleGroup, as_of: str) -> int:
    """Return -1 (3-day weak), 0 (mixed), or +1 (3-day strong) based on last 3 closes."""
    if not group.tickers or not hasattr(price_service, "get_price_range"):
        return 0
    ticker = group.tickers[0]
    try:
        start = (date.fromisoformat(as_of) - timedelta(days=7)).isoformat()
        rows = price_service.get_price_range(ticker, start, as_of)
    except Exception:
        return 0
    closes = [float(r["close"]) for r in rows if r.get("close") is not None]
    if len(closes) < 4:
        return 0
    last3 = closes[-4:]  # need 4 to compute 3 day-over-day changes
    changes = [last3[i + 1] - last3[i] for i in range(3)]
    if all(c < 0 for c in changes):
        return -1
    if all(c > 0 for c in changes):
        return 1
    return 0


def _style_row(
    group: StyleGroup,
    change_pct: float | None,
    benchmark_change_pct: float | None,
    volume_ratio: float | None,
    persistence: int,
) -> dict[str, Any]:
    relative = (
        None
        if change_pct is None or benchmark_change_pct is None
        else change_pct - benchmark_change_pct
    )
    status = _status(change_pct, relative)
    multiplier = {"strong": 1.3, "neutral": 1.0, "weak": 0.7, "unknown": 1.0}[status]
    rotation_score = _rotation_score(status, volume_ratio, persistence)
    return {
        "style": group.name,
        "tickers": list(group.tickers),
        "change_pct": None if change_pct is None else round(change_pct, 2),
        "relative_to_benchmark_pct": None if relative is None else round(relative, 2),
        "status": status,
        "position_size_multiplier": multiplier,
        "rotation_score": rotation_score,
        "volume_ratio": volume_ratio,
        "reason": _reason(group.name, change_pct, relative, status, volume_ratio, persistence),
    }


def _rotation_score(status: str, volume_ratio: float | None, persistence: int) -> int:
    base = _STATUS_BASE.get(status, 50)
    volume_boost = 0
    if volume_ratio is not None:
        if volume_ratio >= 1.5:
            volume_boost = 10
        elif volume_ratio >= 1.2:
            volume_boost = 5
        elif volume_ratio < 0.7:
            volume_boost = -5
    persistence_boost = persistence * 8  # -8, 0, or +8
    return max(0, min(100, base + volume_boost + persistence_boost))


def _status(change_pct: float | None, relative_pct: float | None) -> str:
    if change_pct is None or relative_pct is None:
        return "unknown"
    if change_pct <= -1.0 and relative_pct <= -1.0:
        return "weak"
    if change_pct >= 1.0 and relative_pct >= 0.5:
        return "strong"
    return "neutral"


def _reason(
    name: str,
    change_pct: float | None,
    relative_pct: float | None,
    status: str,
    volume_ratio: float | None,
    persistence: int,
) -> str:
    if change_pct is None or relative_pct is None:
        return f"{name} style unavailable; keep neutral sizing."
    vol_note = ""
    if volume_ratio is not None:
        if volume_ratio >= 1.2:
            vol_note = f" Volume {volume_ratio:.1f}x confirms move."
        elif volume_ratio < 0.8:
            vol_note = f" Volume {volume_ratio:.1f}x — below-average conviction."
    persist_note = ""
    if persistence == 1:
        persist_note = " 3-day strength confirmed."
    elif persistence == -1:
        persist_note = " 3-day weakness confirmed."
    return (
        f"{name} style is {status}: group {change_pct:+.1f}% vs benchmark "
        f"{relative_pct:+.1f}% relative.{vol_note}{persist_note}"
    )


def _derive_market_regime(groups: dict[str, Any]) -> str:
    ai = groups.get("AI Growth") or {}
    semis = groups.get("Semis") or {}
    strong = [
        name for name, row in groups.items()
        if isinstance(row, dict) and row.get("status") == "strong"
    ]
    if ai.get("status") == "weak" and semis.get("status") == "weak":
        if strong:
            return f"AI/Semis Pullback / Rotation to {', '.join(strong[:2])}"
        return "AI/Semis Pullback"
    if ai.get("status") == "weak":
        if strong:
            return f"AI Pullback / Rotation to {', '.join(strong[:2])}"
        return "AI Pullback"
    if strong:
        return f"Risk On — {', '.join(strong[:3])} Leading"
    return "Neutral"
```

- [ ] **Step 4: Run tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_style_rotation.py -v
```
Expected: all tests pass.

- [ ] **Step 5: Run full suite**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/ -x -q --ignore=tests/test_investment_agent.py 2>&1 | tail -20
```

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/style_rotation.py tests/test_style_rotation.py
git commit -m "feat(rotation): add Semis/Cash groups, volume confirmation, persistence, rotation_score"
```

---

### Task 3: Create RelativeStrengthEngine

**Files:**
- Create: `src/mypeice/agents/investment/relative_strength.py`
- Create: `tests/test_relative_strength.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/test_relative_strength.py
from __future__ import annotations
from typing import Any

from mypeice.agents.investment.relative_strength import RelativeStrengthEngine, RS_MULTIPLIERS


class StubPriceService:
    def __init__(self, quotes: dict[str, dict[str, Any]] | None = None):
        self._quotes = quotes or {}

    def get_current_price(self, ticker: str) -> dict[str, Any]:
        t = ticker.upper()
        return self._quotes.get(t, {
            "ticker": t,
            "price": 100.0,
            "change_pct": 0.0,
            "volume": 1_000_000,
            "high": 102.0,
            "low": 98.0,
            "open_price": 99.0,
            "avg_volume_20d": 1_000_000,
        })


def _make_svc(ticker_changes: dict[str, float], *, benchmark_change: float = 0.0) -> StubPriceService:
    quotes: dict[str, dict[str, Any]] = {}
    for ticker, chg in {**ticker_changes, "QQQ": benchmark_change}.items():
        price = 100.0
        quotes[ticker.upper()] = {
            "ticker": ticker.upper(),
            "price": price,
            "change_pct": chg,
            "volume": 1_200_000,
            "high": price * 1.02,
            "low": price * 0.98,
            "open_price": price * 0.99,
            "avg_volume_20d": 1_000_000,
        }
    return StubPriceService(quotes)


def test_rs_multipliers_defined():
    assert RS_MULTIPLIERS["protected"] == 1.25
    assert RS_MULTIPLIERS["strong"] == 1.10
    assert RS_MULTIPLIERS["neutral"] == 1.00
    assert RS_MULTIPLIERS["weak"] == 0.80
    assert RS_MULTIPLIERS["rejected"] == 0.50


def test_analyze_returns_expected_keys():
    svc = _make_svc({"NVDA": 1.0}, benchmark_change=0.3)
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["NVDA"])
    for key in ("as_of", "benchmark", "benchmark_change_pct", "leaders", "laggards",
                "protected_names", "rejected_names", "tickers"):
        assert key in result, f"missing key: {key}"


def test_strong_ticker_in_leaders():
    # NVDA up +3% vs QQQ +0.3% = rs_vs_benchmark +2.7 → strong
    svc = _make_svc({"NVDA": 3.0}, benchmark_change=0.3)
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["NVDA"])
    tickers_in_leaders = [r["ticker"] for r in result["leaders"]]
    assert "NVDA" in tickers_in_leaders


def test_weak_ticker_in_laggards():
    # AVGO down -5% vs QQQ +0.3%
    svc = _make_svc({"AVGO": -5.0}, benchmark_change=0.3)
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["AVGO"])
    tickers_in_laggards = [r["ticker"] for r in result["laggards"]]
    assert "AVGO" in tickers_in_laggards


def test_protected_name_in_weak_sector():
    # AI sector weak, but NVDA holds up better than QQQ
    # sector_peers: NVDA +0.5, AVGO -3, AMD -2.5 — mean -1.67
    # NVDA rs_vs_basket = 0.5 - (-1.67) = +2.17 → protected
    svc = _make_svc(
        {"NVDA": 0.5, "AVGO": -3.0, "AMD": -2.5},
        benchmark_change=-0.5,
    )
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["NVDA", "AVGO", "AMD"])
    protected = [r["ticker"] for r in result["protected_names"]]
    assert "NVDA" in protected


def test_rejected_name_weak_sector_and_weak_ticker():
    svc = _make_svc({"AVGO": -5.0, "NVDA": -0.5, "AMD": -2.0}, benchmark_change=-0.2)
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["AVGO", "NVDA", "AMD"])
    rejected = [r["ticker"] for r in result["rejected_names"]]
    assert "AVGO" in rejected


def test_rs_status_field_on_each_ticker():
    svc = _make_svc({"NVDA": 2.0, "AVGO": -3.0}, benchmark_change=0.0)
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["NVDA", "AVGO"])
    for row in result["tickers"]:
        assert "rs_status" in row
        assert row["rs_status"] in RS_MULTIPLIERS


def test_rs_multiplier_on_each_ticker():
    svc = _make_svc({"NVDA": 2.0}, benchmark_change=0.0)
    engine = RelativeStrengthEngine(svc)
    result = engine.analyze(["NVDA"])
    for row in result["tickers"]:
        assert "rs_multiplier" in row
        assert row["rs_multiplier"] in RS_MULTIPLIERS.values()
```

- [ ] **Step 2: Run to confirm failures**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_relative_strength.py -v 2>&1 | head -20
```
Expected: `ModuleNotFoundError` — file doesn't exist yet.

- [ ] **Step 3: Create relative_strength.py**

Create `src/mypeice/agents/investment/relative_strength.py`:

```python
from __future__ import annotations

from datetime import date
from typing import Any

RS_MULTIPLIERS: dict[str, float] = {
    "protected": 1.25,
    "strong":    1.10,
    "neutral":   1.00,
    "weak":      0.80,
    "rejected":  0.50,
}

# Minimum RS score to classify a name as "protected" despite sector weakness
_PROTECTED_MIN_SCORE = 55.0
_PROTECTED_MIN_VOL_RATIO = 1.05

# Score boundaries for classification
_LEADER_MIN = 60.0
_LAGGARD_MAX = 35.0
_REJECTED_MAX = 40.0


class RelativeStrengthEngine:
    """Score per-ticker relative strength vs benchmark and sector basket."""

    def __init__(self, price_service: Any, *, benchmark: str = "QQQ") -> None:
        self.price_service = price_service
        self.benchmark = benchmark.upper()

    def analyze(self, tickers: list[str]) -> dict[str, Any]:
        as_of = date.today().isoformat()
        benchmark_quote = _safe_quote(self.price_service, self.benchmark)
        benchmark_change = benchmark_quote.get("change_pct") or 0.0

        symbols = [t.upper() for t in tickers if t]
        quotes = {s: _safe_quote(self.price_service, s) for s in symbols}
        basket_mean_change = _basket_mean(quotes)

        rows: list[dict[str, Any]] = []
        for symbol in symbols:
            q = quotes[symbol]
            row = _score_ticker(symbol, q, benchmark_change, basket_mean_change)
            rows.append(row)

        rows.sort(key=lambda r: r["rs_score"], reverse=True)

        leaders = [r for r in rows if r["rs_score"] >= _LEADER_MIN]
        laggards = [r for r in rows if r["rs_score"] <= _LAGGARD_MAX]
        protected = [
            r for r in rows
            if r["rs_score"] >= _PROTECTED_MIN_SCORE
            and r["rs_vs_basket"] > 0
            and (r["volume_ratio"] or 0.0) >= _PROTECTED_MIN_VOL_RATIO
        ]
        rejected = [r for r in rows if r["rs_score"] <= _REJECTED_MAX and r["rs_vs_benchmark"] < 0]

        return {
            "as_of": as_of,
            "benchmark": self.benchmark,
            "benchmark_change_pct": benchmark_change,
            "basket_mean_change_pct": round(basket_mean_change, 3) if basket_mean_change else None,
            "leaders": leaders,
            "laggards": laggards,
            "protected_names": protected,
            "rejected_names": rejected,
            "tickers": rows,
        }


# ── internal helpers ──────────────────────────────────────────────────────────

def _safe_quote(price_service: Any, ticker: str) -> dict[str, Any]:
    try:
        return price_service.get_current_price(ticker) or {}
    except Exception:
        return {}


def _basket_mean(quotes: dict[str, dict[str, Any]]) -> float | None:
    changes = [
        float(q["change_pct"])
        for q in quotes.values()
        if q.get("change_pct") is not None
    ]
    return sum(changes) / len(changes) if changes else None


def _score_ticker(
    symbol: str,
    quote: dict[str, Any],
    benchmark_change: float,
    basket_mean: float | None,
) -> dict[str, Any]:
    change = float(quote.get("change_pct") or 0.0)
    price = float(quote.get("price") or 0.0)
    high = quote.get("high")
    low = quote.get("low")
    vol = quote.get("volume")
    avg_vol = quote.get("avg_volume_20d")

    rs_vs_benchmark = round(change - benchmark_change, 4)
    rs_vs_basket = round(change - (basket_mean or change), 4)

    volume_ratio = None
    if vol is not None and avg_vol and avg_vol > 0:
        volume_ratio = round(vol / avg_vol, 3)

    # Intraday quality: where did close land in the day's range?
    range_quality = None
    distance_from_low = None
    if high is not None and low is not None and price > 0:
        day_range = float(high) - float(low)
        if day_range > 0:
            range_quality = round((price - float(low)) / day_range, 4)
            distance_from_low = round((price - float(low)) / price, 4)

    rs_score = _compute_rs_score(
        rs_vs_benchmark=rs_vs_benchmark,
        rs_vs_basket=rs_vs_basket,
        volume_ratio=volume_ratio,
        range_quality=range_quality,
        distance_from_low=distance_from_low,
    )
    rs_status = _classify_status(rs_score, rs_vs_benchmark, rs_vs_basket, volume_ratio)

    return {
        "ticker": symbol,
        "change_pct": round(change, 4),
        "rs_vs_benchmark": rs_vs_benchmark,
        "rs_vs_basket": rs_vs_basket,
        "volume_ratio": volume_ratio,
        "range_quality": range_quality,
        "distance_from_low": distance_from_low,
        "rs_score": round(rs_score, 2),
        "rs_status": rs_status,
        "rs_multiplier": RS_MULTIPLIERS[rs_status],
        "verdict": _verdict(symbol, rs_vs_benchmark, rs_vs_basket, rs_status),
    }


def _compute_rs_score(
    *,
    rs_vs_benchmark: float,
    rs_vs_basket: float,
    volume_ratio: float | None,
    range_quality: float | None,
    distance_from_low: float | None,
) -> float:
    # Normalize each factor to 0–100 before weighting
    # rs_vs_benchmark: ±5% maps to 0–100 (50 = neutral)
    bench_norm = max(0.0, min(100.0, 50.0 + rs_vs_benchmark * 10.0))
    # rs_vs_basket: ±5% maps to 0–100
    basket_norm = max(0.0, min(100.0, 50.0 + rs_vs_basket * 10.0))
    # volume_ratio: 0.5x=25, 1.0x=50, 2.0x=75, 3.0x+=100
    vol_norm = max(0.0, min(100.0, (volume_ratio or 1.0) * 50.0)) if volume_ratio else 50.0
    # range_quality: 0=closed at low, 1=closed at high → 0–100
    rq_norm = (range_quality or 0.5) * 100.0
    # distance_from_low: 0–10% maps to 0–100
    dfl_norm = max(0.0, min(100.0, (distance_from_low or 0.0) * 1000.0))

    return (
        bench_norm * 0.35
        + basket_norm * 0.25
        + vol_norm * 0.20
        + rq_norm * 0.10
        + dfl_norm * 0.10
    )


def _classify_status(
    rs_score: float,
    rs_vs_benchmark: float,
    rs_vs_basket: float,
    volume_ratio: float | None,
) -> str:
    if rs_score >= _LEADER_MIN and rs_vs_basket > 0 and (volume_ratio or 0.0) >= _PROTECTED_MIN_VOL_RATIO:
        return "protected"
    if rs_score >= _LEADER_MIN:
        return "strong"
    if rs_score <= _REJECTED_MAX and rs_vs_benchmark < 0:
        return "rejected"
    if rs_score <= _LAGGARD_MAX:
        return "weak"
    return "neutral"


def _verdict(symbol: str, rs_vs_benchmark: float, rs_vs_basket: float, status: str) -> str:
    if status == "protected":
        return f"{symbol} is being protected inside sector weakness."
    if status == "strong":
        return f"{symbol} outperforming benchmark by {rs_vs_benchmark:+.1f}%."
    if status == "rejected":
        return f"{symbol} rejected — underperforming benchmark and basket."
    if status == "weak":
        return f"{symbol} lagging benchmark by {abs(rs_vs_benchmark):.1f}%."
    return f"{symbol} tracking inline with market."
```

- [ ] **Step 4: Run tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_relative_strength.py -v
```
Expected: all tests pass.

- [ ] **Step 5: Full suite**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/ -x -q --ignore=tests/test_investment_agent.py 2>&1 | tail -10
```

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/relative_strength.py tests/test_relative_strength.py
git commit -m "feat(rs): create RelativeStrengthEngine with 5-factor RS score and protected/rejected classification"
```

---

### Task 4: Enrich AgentAdviceLedger with rotation_status and rs_status

**Files:**
- Modify: `src/mypeice/agents/investment/agent_advice_ledger.py`
- Modify: `tests/test_agent_advice_ledger.py`

- [ ] **Step 1: Write failing tests**

Add these two tests to `tests/test_agent_advice_ledger.py`:

```python
def test_advice_ledger_has_rotation_and_rs_columns(tmp_path):
    ledger = AgentAdviceLedger(db_path=tmp_path / "adv.sqlite3")
    with ledger.connect() as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(agent_advice_actions)").fetchall()}
    assert "rotation_status" in cols
    assert "rs_status" in cols


def test_record_weekly_plan_stores_rs_status(tmp_path):
    ledger = AgentAdviceLedger(db_path=tmp_path / "adv2.sqlite3")
    plan = _plan()
    relative_strength = {
        "tickers": [{"ticker": "ALAB", "rs_status": "protected", "rs_multiplier": 1.25}]
    }
    result = ledger.record_weekly_plan(plan, relative_strength=relative_strength)
    assert result["advice_count"] >= 1
    rows = ledger.latest(limit=10)
    by_ticker = {r["ticker"]: r for r in rows}
    assert by_ticker["ALAB"]["rs_status"] == "protected"
```

- [ ] **Step 2: Run to confirm failures**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_agent_advice_ledger.py::test_advice_ledger_has_rotation_and_rs_columns tests/test_agent_advice_ledger.py::test_record_weekly_plan_stores_rs_status -v 2>&1 | head -30
```

- [ ] **Step 3: Add columns to _migrate() in agent_advice_ledger.py**

In the `_ensure_columns()` call at the end of `_migrate()`, add two new entries to the `columns` dict:

```python
            _ensure_columns(
                conn,
                "agent_advice_actions",
                {
                    "confidence": "confidence REAL",
                    "theme": "theme TEXT NOT NULL DEFAULT 'unknown'",
                    "regime": "regime TEXT NOT NULL DEFAULT 'unknown'",
                    "features_json": "features_json TEXT NOT NULL DEFAULT '{}'",
                    "max_gain_1d": "max_gain_1d REAL",
                    "max_gain_5d": "max_gain_5d REAL",
                    "max_gain_20d": "max_gain_20d REAL",
                    "max_gain_60d": "max_gain_60d REAL",
                    "max_drawdown_1d": "max_drawdown_1d REAL",
                    "max_drawdown_5d": "max_drawdown_5d REAL",
                    "max_drawdown_20d": "max_drawdown_20d REAL",
                    "max_drawdown_60d": "max_drawdown_60d REAL",
                    "rotation_status": "rotation_status TEXT",
                    "rs_status": "rs_status TEXT",
                },
            )
```

- [ ] **Step 4: Update record_weekly_plan() signature**

Change the method signature to accept an optional `relative_strength` parameter:

```python
    def record_weekly_plan(
        self,
        plan: dict[str, Any],
        *,
        entry_timing: Any | None = None,
        source: str = "weekly_plan",
        relative_strength: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
```

After computing `rows = _extract_advice_rows(...)`, add RS enrichment before the `with self.connect()` block:

```python
        rows = _enrich_rows_with_rs(rows, relative_strength or {})
```

- [ ] **Step 5: Add _enrich_rows_with_rs() helper function**

Add this function near the other helper functions at the bottom of `agent_advice_ledger.py`:

```python
def _enrich_rows_with_rs(
    rows: list[dict[str, Any]],
    relative_strength: dict[str, Any],
) -> list[dict[str, Any]]:
    rs_by_ticker = {
        str(t.get("ticker") or "").upper(): t
        for t in (relative_strength.get("tickers") or [])
        if t.get("ticker")
    }
    if not rs_by_ticker:
        return rows
    enriched = []
    for row in rows:
        rs = rs_by_ticker.get(str(row.get("ticker") or "").upper())
        if rs:
            row = {**row, "rs_status": str(rs.get("rs_status") or "neutral")}
        enriched.append(row)
    return enriched
```

- [ ] **Step 6: Update INSERT statement to include rotation_status and rs_status**

In the `conn.execute("""INSERT INTO agent_advice_actions ...""")` call, add `rotation_status` and `rs_status` to both the column list and the `VALUES` list. Find the INSERT block (around line 88) and extend it:

The column list (in the INSERT) should gain:
```
rotation_status, rs_status
```

The VALUES list gains two more `?` placeholders. The parameter list at the end gains:
```python
row.get("rotation_status"),
row.get("rs_status"),
```

The `ON CONFLICT DO UPDATE SET` block should gain:
```sql
rotation_status=excluded.rotation_status,
rs_status=excluded.rs_status
```

- [ ] **Step 7: Run tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_agent_advice_ledger.py -v 2>&1 | tail -20
```
Expected: all tests including the two new ones pass.

- [ ] **Step 8: Commit**

```bash
git add src/mypeice/agents/investment/agent_advice_ledger.py tests/test_agent_advice_ledger.py
git commit -m "feat(ledger): add rotation_status/rs_status columns and RS enrichment in record_weekly_plan"
```

---

### Task 5: Wire RS into WeeklyPlanService

**Files:**
- Modify: `src/mypeice/agents/investment/weekly_plan.py`
- Modify: `tests/test_weekly_plan.py`

- [ ] **Step 1: Write failing test**

Add to `tests/test_weekly_plan.py`:

```python
from mypeice.agents.investment.relative_strength import RelativeStrengthEngine


class StubRSEngine:
    def analyze(self, tickers: list[str]) -> dict:
        return {
            "as_of": "2026-06-04",
            "benchmark": "QQQ",
            "benchmark_change_pct": 0.3,
            "leaders": [],
            "laggards": [],
            "protected_names": [],
            "rejected_names": [{"ticker": "AVGO", "rs_status": "rejected", "rs_multiplier": 0.5,
                                 "rs_score": 22.0, "verdict": "AVGO rejected."}],
            "tickers": [
                {"ticker": "NVDA", "rs_status": "protected", "rs_multiplier": 1.25, "rs_score": 72.0,
                 "rs_vs_benchmark": 2.5, "rs_vs_basket": 1.8, "verdict": "NVDA is being protected."},
                {"ticker": "AVGO", "rs_status": "rejected", "rs_multiplier": 0.5, "rs_score": 22.0,
                 "rs_vs_benchmark": -4.5, "rs_vs_basket": -3.2, "verdict": "AVGO rejected."},
            ],
        }


def test_weekly_plan_includes_relative_strength_key(stub_plan_service_factory):
    """Plan output must include a 'relative_strength' key when rs_engine is set."""
    # stub_plan_service_factory is a fixture — create service with StubRSEngine
    svc = _make_stub_service(rs_engine=StubRSEngine())
    plan = svc.generate()
    assert "relative_strength" in plan


def test_rejected_ticker_is_blocked_by_rs_gate(stub_plan_service_factory):
    """A ticker marked 'rejected' by RS should be gated as blocked in the plan."""
    svc = _make_stub_service(rs_engine=StubRSEngine())
    plan = svc.generate()
    for opp in (plan.get("active_profit_plan") or {}).get("opportunities", []):
        if opp.get("ticker") == "AVGO":
            gate = (opp.get("capital_flow_gate") or {}).get("gate", "")
            assert gate in ("rs_rejected", "blocked", "style_rotation_validate"), (
                f"AVGO should be blocked, got gate={gate!r}"
            )
```

For the above tests, use the existing pattern in `test_weekly_plan.py` — a `_make_stub_service()` helper. Look at how existing tests create `WeeklyPlanService` and copy that pattern, adding `rs_engine=StubRSEngine()`.

- [ ] **Step 2: Run to confirm failures**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_weekly_plan.py -k "relative_strength or rs_gate" -v 2>&1 | head -30
```

- [ ] **Step 3: Add imports to weekly_plan.py**

At the top of `weekly_plan.py`, add:

```python
from mypeice.agents.investment.relative_strength import RelativeStrengthEngine, RS_MULTIPLIERS
```

- [ ] **Step 4: Add rs_engine parameter to WeeklyPlanService.__init__()**

Add to `__init__` signature (after the `style_rotation_engine` param):

```python
        rs_engine: RelativeStrengthEngine | None = None,
```

Add to the body:

```python
        self._rs_engine = rs_engine
```

- [ ] **Step 5: Add _rs_context() method**

Add alongside `_style_rotation_context()`:

```python
    def _rs_context(self, tickers: list[str]) -> dict[str, Any]:
        if self._rs_engine is None:
            return {}
        try:
            return self._rs_engine.analyze(tickers) or {}
        except Exception as exc:
            return {"_error": str(exc)}
```

- [ ] **Step 6: Call _rs_context() in generate()**

After the `style_rotation = self._style_rotation_context()` line in `generate()`, add:

```python
        opportunity_tickers = [
            str(row.get("ticker") or "").upper()
            for row in allocation.get("buy_plan", [])
            if str(row.get("ticker") or "").upper() and str(row.get("ticker") or "").upper() not in CORE_ANCHOR_WEIGHTS
        ] + [
            str(gem.get("ticker") or "").upper()
            for gem in gems
            if str(gem.get("ticker") or "").upper()
        ]
        relative_strength = self._rs_context(list(dict.fromkeys(opportunity_tickers)))
```

- [ ] **Step 7: Pass relative_strength into _active_profit_plan()**

Update the `_active_profit_plan(...)` call to pass `relative_strength`:

```python
        active_profit_plan = self._active_profit_plan(
            portfolio=portfolio,
            allocation=allocation,
            gems=gems,
            cash_available=cash_available,
            regime=regime,
            exit_plans=exit_plans,
            world_model_context=wm_context,
            market_interpretation=market_interpretation,
            style_rotation=style_rotation,
            relative_strength=relative_strength,
        )
```

Update `_active_profit_plan()` signature:

```python
        relative_strength: dict[str, Any] | None = None,
```

After `_apply_style_rotation_gate`, add the RS gate line:

```python
        opportunities = [
            _apply_rs_gate(opp, relative_strength or {})
            for opp in opportunities
        ]
```

- [ ] **Step 8: Add _apply_rs_gate() function**

Add near `_apply_style_rotation_gate()`:

```python
def _apply_rs_gate(
    opportunity: dict[str, Any],
    relative_strength: dict[str, Any],
) -> dict[str, Any]:
    rs_by_ticker = {
        str(t.get("ticker") or "").upper(): t
        for t in (relative_strength.get("tickers") or [])
        if t.get("ticker")
    }
    ticker = str(opportunity.get("ticker") or "").upper()
    rs = rs_by_ticker.get(ticker)
    if not rs:
        return opportunity
    rs_status = str(rs.get("rs_status") or "neutral")
    rs_multiplier = float(RS_MULTIPLIERS.get(rs_status, 1.0))
    updated = {**opportunity, "rs_status": rs_status, "rs_multiplier": rs_multiplier}
    if rs_status == "rejected":
        return _downgrade_active_opportunity(
            updated,
            gate_name="rs_rejected",
            reason=str(rs.get("verdict") or f"{ticker} rejected by relative strength."),
            rank=1,
            override="rs_gate",
        )
    if rs_status == "protected":
        updated["style_rotation"] = {
            **(updated.get("style_rotation") or {}),
            "survivor_override": True,
        }
        updated["amount"] = float(updated.get("amount") or 0.0)
    return updated
```

- [ ] **Step 9: Apply RS multiplier in _active_ranking_score()**

In `_active_ranking_score()`, after computing `score`, multiply by the RS multiplier:

```python
    rs_multiplier = float(row.get("rs_multiplier") or 1.0)
    return round(max(0.0, min(100.0, score * rs_multiplier)), 2)
```

(The existing return is `round(max(0.0, min(100.0, score - ...)), 2)` — update it.)

- [ ] **Step 10: Include relative_strength in plan output and pass to record_weekly_plan in api/main.py**

In `generate()`, add to `plan_response`:

```python
            "relative_strength": relative_strength,
```

- [ ] **Step 11: Run tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/test_weekly_plan.py -v -k "relative_strength or rs_gate" 2>&1 | tail -20
```

- [ ] **Step 12: Full suite**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/ -x -q --ignore=tests/test_investment_agent.py 2>&1 | tail -15
```

- [ ] **Step 13: Commit**

```bash
git add src/mypeice/agents/investment/weekly_plan.py tests/test_weekly_plan.py
git commit -m "feat(weekly-plan): wire RelativeStrengthEngine gate + RS multiplier into opportunity ranking"
```

---

### Task 6: Add API Endpoints

**Files:**
- Modify: `src/mypeice/api/main.py`

- [ ] **Step 1: Add imports and instantiate engines at module level**

Find the block where `agent_advice_ledger` is instantiated (around line 119 in `main.py`) and add:

```python
from mypeice.agents.investment.relative_strength import RelativeStrengthEngine
from mypeice.agents.investment.style_rotation import StyleRotationEngine
```

(Note: `StyleRotationEngine` may already be imported — check first. `RelativeStrengthEngine` is new.)

After existing service instantiations, add:

```python
style_rotation_engine = StyleRotationEngine(price_service)
rs_engine = RelativeStrengthEngine(price_service)
```

- [ ] **Step 2: Pass rs_engine to weekly_plan_service**

Find where `weekly_plan_service` is constructed. Add `rs_engine=rs_engine` to its constructor call. Also add `style_rotation_engine=style_rotation_engine` if not already there.

- [ ] **Step 3: Add rotation endpoint**

After the existing advice endpoints (around line 1164), add:

```python
@app.get("/investment/market/rotation")
def get_market_rotation() -> dict:
    """Current style rotation scores from ETF proxies."""
    return style_rotation_engine.analyze()


@app.get("/investment/market/relative-strength")
def get_relative_strength(tickers: str = "") -> dict:
    """RS scores for a comma-separated list of tickers.

    Example: /investment/market/relative-strength?tickers=NVDA,MSFT,AVGO,AMD
    """
    ticker_list = [t.strip().upper() for t in tickers.split(",") if t.strip()]
    if not ticker_list:
        ticker_list = ["NVDA", "AVGO", "AMD", "MRVL", "MSFT", "PLTR", "SMH"]
    return rs_engine.analyze(ticker_list)
```

- [ ] **Step 4: Pass relative_strength when recording weekly plan**

Find the `record_weekly_plan` call in the `/investment/plan/generate` endpoint (around line 983):

```python
    plan["agent_advice_record"] = agent_advice_ledger.record_weekly_plan(
        plan,
        source="weekly_plan",
    )
```

Change to:

```python
    plan["agent_advice_record"] = agent_advice_ledger.record_weekly_plan(
        plan,
        source="weekly_plan",
        relative_strength=plan.get("relative_strength"),
    )
```

Do the same for the other `record_weekly_plan` call (around line 1551 — `daily-brief` endpoint).

- [ ] **Step 5: Smoke-test the endpoints**

Start the server in a separate terminal and run:

```bash
curl -s http://localhost:8000/investment/market/rotation | python -m json.tool | head -30
curl -s "http://localhost:8000/investment/market/relative-strength?tickers=NVDA,AVGO" | python -m json.tool | head -20
```

Expected: JSON with `as_of`, `market_regime`, `groups` for rotation; JSON with `leaders`, `protected_names` for RS.

(If server not running, skip and verify by running the existing test suite.)

- [ ] **Step 6: Full suite**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/ -x -q --ignore=tests/test_investment_agent.py 2>&1 | tail -10
```

- [ ] **Step 7: Commit**

```bash
git add src/mypeice/api/main.py
git commit -m "feat(api): add GET /investment/market/rotation and /investment/market/relative-strength endpoints"
```

---

### Task 7: Dashboard — RS Leaderboard + Advice Ledger sections

**Files:**
- Modify: `src/mypeice/web/index.html`
- Modify: `src/mypeice/web/static/dashboard.js`

- [ ] **Step 1: Add nav links to index.html**

In the `<nav class="side-nav">` block, add two new links:

```html
<a href="#market-rotation-section">Market Rotation</a>
<a href="#advice-ledger-section">Advice Ledger</a>
```

- [ ] **Step 2: Add RS Leaderboard section to index.html**

After the `<section class="today-playbook" ...>` closing `</section>` tag (around line 86), insert:

```html
          <section class="plan-section" id="market-rotation-section" style="display:none">
            <div class="section-head">
              <div>
                <p class="eyebrow">Market Intelligence</p>
                <h2>Market Rotation &amp; Relative Strength</h2>
              </div>
              <div class="section-actions">
                <span class="muted" id="rotation-status">loading</span>
                <button class="ghost-button compact-button" id="rotation-refresh-button" type="button">Refresh</button>
              </div>
            </div>
            <div class="command-grid">
              <article class="command-panel" id="rotation-panel">
                <div class="panel-title"><span>Style Rotation</span><strong id="rotation-regime-label">--</strong></div>
                <div id="rotation-detail-list"></div>
              </article>
              <article class="command-panel" id="rs-panel">
                <div class="panel-title"><span>Relative Strength</span><strong id="rs-summary-label">--</strong></div>
                <div id="rs-leaderboard"></div>
              </article>
            </div>
          </section>

          <section class="plan-section" id="advice-ledger-section" style="display:none">
            <div class="section-head">
              <div>
                <p class="eyebrow">Learning Loop</p>
                <h2>Advice Ledger</h2>
              </div>
              <span class="muted" id="advice-ledger-status">loading</span>
            </div>
            <div id="advice-ledger-board"></div>
          </section>
```

- [ ] **Step 3: Add renderRelativeStrength() to dashboard.js**

Add this function near `renderRotationRows()`:

```javascript
function renderRotationDetail(groups) {
  const entries = Object.values(groups || {});
  if (!entries.length) return '<p class="muted">No rotation data.</p>';
  return `<div class="rotation-list">
    ${entries.map((row) => {
      const status = String(row.status || "unknown");
      const symbol = status === "strong" ? "↑↑" : status === "weak" ? "↓↓" : status === "valid" ? "✓" : "→";
      const score = Number.isFinite(Number(row.rotation_score)) ? row.rotation_score : "?";
      const vol = row.volume_ratio != null ? ` ${Number(row.volume_ratio).toFixed(1)}x vol` : "";
      return `<div class="rotation-row ${escapeHtml(status)}">
        <strong>${escapeHtml(row.style || "")}</strong>
        <span>${escapeHtml(symbol)}</span>
        <small>${score}/100${vol}</small>
      </div>`;
    }).join("")}
  </div>`;
}

function renderRSLeaderboard(data) {
  if (!data || !data.tickers || !data.tickers.length) {
    return '<p class="muted">No RS data available.</p>';
  }
  const rows = data.tickers.slice(0, 10);
  return `<table class="rs-table">
    <thead><tr><th>Ticker</th><th>vs QQQ</th><th>vs Basket</th><th>Status</th></tr></thead>
    <tbody>
      ${rows.map((r) => {
        const status = String(r.rs_status || "neutral");
        const vsBench = Number.isFinite(Number(r.rs_vs_benchmark)) ? formatSignedPct(Number(r.rs_vs_benchmark) / 100) : "n/a";
        const vsBasket = Number.isFinite(Number(r.rs_vs_basket)) ? formatSignedPct(Number(r.rs_vs_basket) / 100) : "n/a";
        return `<tr class="rs-row ${escapeHtml(status)}">
          <td><strong>${escapeHtml(r.ticker || "")}</strong></td>
          <td>${vsBench}</td>
          <td>${vsBasket}</td>
          <td><span class="rs-badge ${escapeHtml(status)}">${escapeHtml(status)}</span></td>
        </tr>`;
      }).join("")}
    </tbody>
  </table>`;
}

async function loadMarketRotation() {
  const rotationStatus = document.getElementById("rotation-status");
  const rotationRegime = document.getElementById("rotation-regime-label");
  const rotationList = document.getElementById("rotation-detail-list");
  const rsBoard = document.getElementById("rs-leaderboard");
  const rsSummary = document.getElementById("rs-summary-label");
  const section = document.getElementById("market-rotation-section");

  if (!rotationList) return;
  if (rotationStatus) rotationStatus.textContent = "loading…";

  try {
    const [rotData, rsData] = await Promise.all([
      fetch("/investment/market/rotation").then((r) => r.json()),
      fetch("/investment/market/relative-strength?tickers=NVDA,AVGO,AMD,MRVL,MSFT,PLTR,SMH,XLF,IWM")
        .then((r) => r.json()),
    ]);

    if (section) section.style.display = "";
    if (rotationRegime) rotationRegime.textContent = rotData.market_regime || "unknown";
    if (rotationList) rotationList.innerHTML = renderRotationDetail(rotData.groups || {});

    const protectedCount = (rsData.protected_names || []).length;
    const rejectedCount = (rsData.rejected_names || []).length;
    if (rsSummary) rsSummary.textContent = `${protectedCount} protected · ${rejectedCount} rejected`;
    if (rsBoard) rsBoard.innerHTML = renderRSLeaderboard(rsData);

    if (rotationStatus) rotationStatus.textContent = `as of ${rotData.as_of || "today"}`;
  } catch (err) {
    if (rotationStatus) rotationStatus.textContent = "unavailable";
    console.warn("loadMarketRotation error:", err);
  }
}
```

- [ ] **Step 4: Add renderAdviceLedger() to dashboard.js**

```javascript
function adviceVerdict(row) {
  const action = String(row.action || "").toLowerCase();
  const alpha = Number(row.alpha_5d);
  if (!Number.isFinite(alpha)) return { label: "Pending", cls: "pending" };
  const isAvoid = action === "avoid" || action === "watch";
  const isBuy = action === "probe" || action === "buy";
  if (isAvoid && alpha < 0) return { label: "Win", cls: "win" };
  if (isAvoid && alpha > 0.03) return { label: "Miss", cls: "miss" };
  if (isBuy && alpha > 0) return { label: "Win", cls: "win" };
  if (isBuy && alpha < -0.03) return { label: "Loss", cls: "loss" };
  if (action === "hold" && alpha > 0) return { label: "Win", cls: "win" };
  return { label: "Neutral", cls: "neutral" };
}

async function loadAdviceLedger() {
  const board = document.getElementById("advice-ledger-board");
  const status = document.getElementById("advice-ledger-status");
  const section = document.getElementById("advice-ledger-section");
  if (!board) return;

  try {
    const rows = await fetch("/investment/agent-advice/latest?limit=30").then((r) => r.json());
    if (!rows || !rows.length) {
      if (board) board.innerHTML = '<p class="muted">No advice recorded yet.</p>';
      return;
    }
    if (section) section.style.display = "";
    const today = new Date().toISOString().slice(0, 10);
    const todayRows = rows.filter((r) => String(r.as_of || "").slice(0, 10) === today);
    const histRows = rows.filter((r) => String(r.as_of || "").slice(0, 10) !== today).slice(0, 15);

    board.innerHTML = `
      <div class="subsection-head"><h3>Today's Advice</h3></div>
      <table class="advice-table">
        <thead><tr><th>Ticker</th><th>Action</th><th>Theme</th><th>Result</th></tr></thead>
        <tbody>
          ${(todayRows.length ? todayRows : [{ticker:"—", action:"none", theme:"", as_of:""}]).map((r) => {
            const v = adviceVerdict(r);
            return `<tr>
              <td><strong>${escapeHtml(r.ticker || "—")}</strong></td>
              <td>${escapeHtml(String(r.action || "").replaceAll("_", " "))}</td>
              <td><small>${escapeHtml(r.theme || "")}</small></td>
              <td><span class="advice-verdict ${v.cls}">${v.label}</span></td>
            </tr>`;
          }).join("")}
        </tbody>
      </table>
      <div class="subsection-head"><h3>Historical</h3></div>
      <table class="advice-table">
        <thead><tr><th>Ticker</th><th>Action</th><th>Date</th><th>5d Alpha</th><th>Result</th></tr></thead>
        <tbody>
          ${histRows.map((r) => {
            const v = adviceVerdict(r);
            const alpha5d = Number.isFinite(Number(r.alpha_5d)) ? formatSignedPct(Number(r.alpha_5d)) : "—";
            return `<tr>
              <td><strong>${escapeHtml(r.ticker || "")}</strong></td>
              <td>${escapeHtml(String(r.action || "").replaceAll("_", " "))}</td>
              <td><small>${escapeHtml(String(r.as_of || "").slice(0, 10))}</small></td>
              <td>${alpha5d}</td>
              <td><span class="advice-verdict ${v.cls}">${v.label}</span></td>
            </tr>`;
          }).join("")}
        </tbody>
      </table>
    `;
    if (status) status.textContent = `${rows.length} entries`;
  } catch (err) {
    if (status) status.textContent = "unavailable";
    console.warn("loadAdviceLedger error:", err);
  }
}
```

- [ ] **Step 5: Wire both functions into page initialization**

Find the `async function loadAll()` or main initialization block in `dashboard.js` (search for `loadAll` or the `DOMContentLoaded` listener). Add the two new calls:

```javascript
loadMarketRotation();
loadAdviceLedger();
```

Wire the refresh button:

```javascript
document.getElementById("rotation-refresh-button")?.addEventListener("click", loadMarketRotation);
```

- [ ] **Step 6: Add minimal CSS to dashboard.css**

Append to `src/mypeice/web/static/dashboard.css`:

```css
/* Relative Strength table */
.rs-table { width: 100%; border-collapse: collapse; font-size: 0.85rem; margin-top: 0.5rem; }
.rs-table th { text-align: left; padding: 4px 8px; color: var(--muted); font-weight: 500; }
.rs-table td { padding: 4px 8px; border-top: 1px solid var(--border); }
.rs-row.protected td { background: rgba(34, 197, 94, 0.06); }
.rs-row.rejected td { background: rgba(239, 68, 68, 0.06); }
.rs-badge { padding: 2px 6px; border-radius: 4px; font-size: 0.75rem; font-weight: 600; text-transform: uppercase; }
.rs-badge.protected { background: #dcfce7; color: #166534; }
.rs-badge.strong    { background: #d1fae5; color: #065f46; }
.rs-badge.neutral   { background: #f3f4f6; color: #374151; }
.rs-badge.weak      { background: #fef9c3; color: #713f12; }
.rs-badge.rejected  { background: #fee2e2; color: #991b1b; }

/* Advice Ledger table */
.advice-table { width: 100%; border-collapse: collapse; font-size: 0.85rem; margin-top: 0.5rem; }
.advice-table th { text-align: left; padding: 4px 8px; color: var(--muted); font-weight: 500; }
.advice-table td { padding: 4px 8px; border-top: 1px solid var(--border); }
.advice-verdict { padding: 2px 6px; border-radius: 4px; font-size: 0.75rem; font-weight: 600; }
.advice-verdict.win     { background: #dcfce7; color: #166534; }
.advice-verdict.loss    { background: #fee2e2; color: #991b1b; }
.advice-verdict.miss    { background: #fef9c3; color: #713f12; }
.advice-verdict.pending { background: #f3f4f6; color: #6b7280; }
.advice-verdict.neutral { background: #e0f2fe; color: #075985; }
```

- [ ] **Step 7: Full suite**

```bash
cd /Users/simonwang/Desktop/MYPEICE && python -m pytest tests/ -x -q --ignore=tests/test_investment_agent.py 2>&1 | tail -10
```

- [ ] **Step 8: Commit**

```bash
git add src/mypeice/web/index.html src/mypeice/web/static/dashboard.js src/mypeice/web/static/dashboard.css
git commit -m "feat(dashboard): add Market Rotation detail + RS Leaderboard + Advice Ledger sections"
```

---

## Self-Review

**Spec coverage check:**

| Requirement | Task |
|-------------|------|
| Market Rotation: ETF proxy scores + benchmark | Task 2 |
| Semis as separate group | Task 2 |
| Volume confirmation | Task 2 |
| 3-day persistence | Task 2 |
| `as_of`, `market_regime`, `rotation_score` in output | Task 2 |
| Rotation multiplier on position sizing | Task 2 (existing `position_size_multiplier` unchanged) |
| Relative Strength per ticker | Task 3 |
| protected_names / rejected_names | Task 3 |
| RS multiplier on active ranking score | Task 5 (Step 9) |
| RS gate blocks rejected names | Task 5 (Step 8) |
| RS gate clears protected names from rotation downgrade | Task 5 (Step 8) |
| Advice Ledger: rotation_status column | Task 4 |
| Advice Ledger: rs_status column | Task 4 |
| Advice Ledger: record RS context per advice row | Task 4 |
| Advice Ledger: Win/Loss verdict logic | Task 7 (JS) |
| Dashboard: Market Rotation section | Task 7 |
| Dashboard: RS Leaderboard | Task 7 |
| Dashboard: Advice Ledger today + historical | Task 7 |
| API: GET /investment/market/rotation | Task 6 |
| API: GET /investment/market/relative-strength | Task 6 |
| Weekly plan: relative_strength key in output | Task 5 |
| Weekly plan: forbidden_actions includes rejected names | Task 5 (Step 8 — `_downgrade_active_opportunity` → forbidden) |

**Placeholder scan:** No TBDs. All code blocks are complete.

**Type consistency:**
- `RS_MULTIPLIERS` defined in `relative_strength.py` Task 3, imported in `weekly_plan.py` Task 5. ✓
- `RelativeStrengthEngine.analyze(tickers: list[str])` defined Task 3, called in `_rs_context(tickers)` Task 5. ✓
- `StyleRotationEngine.analyze()` return shape gains `as_of`, `market_regime`, `rotation_score` in Task 2; dashboard reads them in Task 7. ✓
- `record_weekly_plan(..., relative_strength=...)` added Task 4, called with `plan.get("relative_strength")` Task 6. ✓
- `_enrich_rows_with_rs` reads `rs_status` from `relative_strength["tickers"][n]["rs_status"]` — matches Task 3 output shape. ✓
