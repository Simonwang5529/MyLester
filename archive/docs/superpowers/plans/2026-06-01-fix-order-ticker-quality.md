# Fix Order: Ticker Quality & Entry Timing Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Eliminate fake-ticker noise from the analysis pipeline, short-circuit ETF/index tickers at every layer, fix the entry_timing summary to only show executable ideas, align risk flags with entry advice, and downgrade buy_now when earnings data is unknown.

**Architecture:** Five targeted surgical fixes across two files: `stock_agent/analyzer.py` (ticker validation + ETF short-circuit) and `src/mypeice/agents/investment/entry_timing.py` (ETF earnings bypass, summary filter, risk alignment, unknown-earnings degradation). No new files. Each fix is independently testable. The end-to-end smoke test runs last.

**Tech Stack:** Python 3.12+, SQLite, yfinance, pytest, existing `uv run pytest` harness.

---

## File Map

| Action | Path |
|--------|------|
| Modify | `stock_agent/analyzer.py` — add `_is_valid_ticker()`, ETF short-circuit in `_dict_to_analysis` |
| Modify | `src/mypeice/agents/investment/entry_timing.py` — ETF earnings bypass, summary filter, risk alignment, unknown-earnings cap |
| Modify | `tests/test_entry_timing_earnings.py` — add tests for new behaviors |
| Create | `tests/test_stock_agent_ticker_filter.py` — ticker validation tests |

---

## Task 1: stock_agent ticker blocklist — reject fake tickers from LLM output

**Problem:** The LLM batch analysis returns tickers like `NPR`, `WSJ`, `FDA`, `CHIPS`, `YTD`, `AUM`, `KODEX`. These pass `_dict_to_analysis` because there's no validation. They then appear in logs as "possibly delisted" noise.

**Files:**
- Modify: `stock_agent/analyzer.py`
- Create: `tests/test_stock_agent_ticker_filter.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_stock_agent_ticker_filter.py
from __future__ import annotations
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "stock_agent"))

from analyzer import _is_valid_ticker

def test_valid_tickers_pass():
    for t in ["AAPL", "AMD", "NVDA", "RKLB", "IONQ", "QQQ", "SMCI", "A"]:
        assert _is_valid_ticker(t), f"expected {t!r} to be valid"

def test_fake_tickers_rejected():
    for t in ["NPR", "WSJ", "FDA", "CHIPS", "YTD", "AUM", "KODEX",
              "SYMBOL", "N/A", "", "TOOLONGTICKER", "123", "A1B2C3D"]:
        assert not _is_valid_ticker(t), f"expected {t!r} to be rejected"

def test_ticker_too_long_rejected():
    assert not _is_valid_ticker("TOOLONG")

def test_ticker_with_numbers_only_rejected():
    assert not _is_valid_ticker("1234")

def test_ticker_with_special_chars_rejected():
    assert not _is_valid_ticker("AB.C")
    assert not _is_valid_ticker("AB-C")
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run pytest tests/test_stock_agent_ticker_filter.py -v
```
Expected: `ImportError` — `_is_valid_ticker` does not exist yet.

- [ ] **Step 3: Implement `_is_valid_ticker` and wire it into `_dict_to_analysis`**

Open `stock_agent/analyzer.py`. Add this function immediately before `_dict_to_analysis` (around line 393):

```python
# Known non-ticker strings the LLM sometimes hallucinates as tickers
_TICKER_BLOCKLIST: frozenset[str] = frozenset({
    "NPR", "WSJ", "FDA", "CHIPS", "YTD", "AUM", "KODEX", "SYMBOL",
    "N/A", "NA", "ETF", "SPX", "VIX", "GDP", "CPI", "NFP", "EPS",
    "CEO", "CFO", "IPO", "SEC", "FED", "ECB", "BOJ", "ESG", "AI",
    "US", "UK", "EU", "NONE", "NULL", "TBD", "TBA",
})


def _is_valid_ticker(ticker: str) -> bool:
    """Return True only if ticker looks like a real exchange symbol.

    Rules:
    - 1–6 characters (NYSE/NASDAQ max is 5; allow 1 for BRK.A style if needed)
    - All uppercase ASCII letters (digits allowed for class-share suffixes like BRK.B
      only if the alpha part is ≥2 chars — but to keep it simple we reject digit-only)
    - Not in the hardcoded blocklist of known-bad LLM outputs
    """
    if not ticker:
        return False
    t = ticker.strip().upper()
    if len(t) < 1 or len(t) > 6:
        return False
    if not t.isalpha():  # reject digits-only, mixed alphanumeric, and special chars
        return False
    if t in _TICKER_BLOCKLIST:
        return False
    return True
```

Then in `_dict_to_analysis`, change:

```python
def _dict_to_analysis(d: dict) -> Optional[TickerAnalysis]:
    if not d or not d.get("ticker"):
        return None
```

to:

```python
def _dict_to_analysis(d: dict) -> Optional[TickerAnalysis]:
    if not d or not d.get("ticker"):
        return None
    if not _is_valid_ticker(str(d.get("ticker", ""))):
        return None
```

- [ ] **Step 4: Run test to verify it passes**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run pytest tests/test_stock_agent_ticker_filter.py -v
```
Expected: All PASS.

- [ ] **Step 5: Run existing tests to confirm nothing broke**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run pytest tests/ -q --tb=short 2>&1 | tail -10
```
Expected: same count as before (284+), no new failures.

- [ ] **Step 6: Commit**

```bash
git add stock_agent/analyzer.py tests/test_stock_agent_ticker_filter.py
git commit -m "fix(stock_agent): reject fake LLM-hallucinated tickers via _is_valid_ticker blocklist"
```

---

## Task 2: ETF short-circuit in `entry_timing._earnings_risk`

**Problem:** QQQ and other ETFs pass through `_earnings_risk` with no event → `level="unknown"`. This causes "possibly delisted" noise in logs and incorrect risk signals. The earnings service already has `skip_earnings=True` for ETFs, but `entry_timing._earnings_risk` only looks at the `earnings` list and ignores the ETF flag.

**Root cause location:** `src/mypeice/agents/investment/entry_timing.py::_earnings_risk` — when `event` has `skip_earnings=True` or `asset_type in {"etf","index","mutualfund"}`, it should return `{"level": "none", ...}` immediately, not fall through to `"unknown"`.

**Also:** `_earnings_risk` is called with `earnings_calendar.get("portfolio_earnings", [])` which includes the ETF exemption markers returned by `EarningsService.full_calendar`. We need to read them.

**Files:**
- Modify: `src/mypeice/agents/investment/entry_timing.py`
- Modify: `tests/test_entry_timing_earnings.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_entry_timing_earnings.py`:

```python
from mypeice.agents.investment.entry_timing import _earnings_risk

class TestEarningsRiskEtfBypass:
    def test_etf_skip_flag_returns_none_level(self):
        earnings = [{"ticker": "QQQ", "days_until": None, "skip_earnings": True, "asset_type": "etf"}]
        result = _earnings_risk("QQQ", earnings)
        assert result["level"] == "none"
        assert result.get("skip_earnings") is True

    def test_etf_by_asset_type_returns_none_level(self):
        earnings = [{"ticker": "VTI", "days_until": None, "asset_type": "etf"}]
        result = _earnings_risk("VTI", earnings)
        assert result["level"] == "none"

    def test_normal_stock_no_event_still_unknown(self):
        result = _earnings_risk("SMLL", [])
        # no earnings event at all → unknown (existing behavior preserved)
        assert result["level"] in ("unknown", "low")
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run pytest tests/test_entry_timing_earnings.py::TestEarningsRiskEtfBypass -v
```
Expected: FAIL — `_earnings_risk` currently returns `"unknown"` for QQQ.

- [ ] **Step 3: Patch `_earnings_risk` to short-circuit ETFs**

In `src/mypeice/agents/investment/entry_timing.py`, find `_earnings_risk` (around line 482). Replace the opening block:

```python
def _earnings_risk(ticker: str, earnings: list[dict[str, Any]]) -> dict[str, Any]:
    event = next((e for e in earnings if str(e.get("ticker")).upper() == ticker), None)
    if event is None or event.get("days_until") is None:
```

with:

```python
_ETF_ASSET_TYPES: frozenset[str] = frozenset({"etf", "index", "mutualfund"})
_KNOWN_ETF_TICKERS: frozenset[str] = frozenset({
    "QQQ", "SPY", "VTI", "AGG", "GLD", "IWM", "DIA", "SOXX", "ARKK",
    "XLK", "XLF", "XLE", "XLV", "XBI", "SMH", "TLT", "HYG", "LQD",
})


def _earnings_risk(ticker: str, earnings: list[dict[str, Any]]) -> dict[str, Any]:
    # ETFs and indexes never have earnings — short-circuit immediately.
    if ticker in _KNOWN_ETF_TICKERS:
        return {"level": "none", "reason": f"{ticker} is an ETF/index; no earnings risk.", "skip_earnings": True}

    event = next((e for e in earnings if str(e.get("ticker")).upper() == ticker), None)

    # Earnings service flagged this as an ETF/index via asset_type or skip_earnings.
    if event is not None and (
        event.get("skip_earnings") is True
        or str(event.get("asset_type", "")).lower() in _ETF_ASSET_TYPES
    ):
        return {"level": "none", "reason": f"{ticker} is an ETF/index; no earnings risk.", "skip_earnings": True}

    if event is None or event.get("days_until") is None:
```

- [ ] **Step 4: Run test to verify it passes**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run pytest tests/test_entry_timing_earnings.py -v
```
Expected: All PASS including new ETF tests.

- [ ] **Step 5: Confirm full suite**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run pytest tests/ -q --tb=short 2>&1 | tail -10
```

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/entry_timing.py tests/test_entry_timing_earnings.py
git commit -m "fix(entry_timing): short-circuit ETF/index tickers in _earnings_risk; no more 'unknown' for QQQ"
```

---

## Task 3: entry_timing summary — only include tickers with `planned_amount > 0`

**Problem:** `_summarize_recommendations` selects actionable tickers by `action in {"accumulate", "start_small"}` but ignores `planned_amount`. A ticker can have action="accumulate" and planned_amount=0 (either not in the buy_plan or allocation blocked it) and still appear in the summary as "favors scaling into AMD, IBM, MU".

**Fix:** Filter actionable to require `planned_amount > 0`.

**Files:**
- Modify: `src/mypeice/agents/investment/entry_timing.py`
- Modify: `tests/test_entry_timing_earnings.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_entry_timing_earnings.py`:

```python
from mypeice.agents.investment.entry_timing import _summarize_recommendations

class TestSummarizeRecommendations:
    def test_zero_planned_amount_excluded_from_summary(self):
        recs = [
            {"ticker": "AMD", "action": "accumulate", "planned_amount": 0.0, "entry_blocked": False},
            {"ticker": "IBM", "action": "start_small", "planned_amount": 0.0, "entry_blocked": False},
        ]
        result = _summarize_recommendations(recs)
        assert "AMD" not in result
        assert "IBM" not in result

    def test_nonzero_planned_amount_included(self):
        recs = [
            {"ticker": "NVDA", "action": "accumulate", "planned_amount": 500.0, "entry_blocked": False},
            {"ticker": "AMD", "action": "accumulate", "planned_amount": 0.0, "entry_blocked": False},
        ]
        result = _summarize_recommendations(recs)
        assert "NVDA" in result
        assert "AMD" not in result

    def test_all_zero_falls_through_to_no_signal(self):
        recs = [
            {"ticker": "MU", "action": "accumulate", "planned_amount": 0.0, "entry_blocked": False},
        ]
        result = _summarize_recommendations(recs)
        assert "No fresh buy timing signal" in result or "Wait" in result

    def test_entry_blocked_tickers_excluded(self):
        recs = [
            {"ticker": "TSLA", "action": "accumulate", "planned_amount": 1000.0, "entry_blocked": True},
            {"ticker": "NVDA", "action": "accumulate", "planned_amount": 500.0, "entry_blocked": False},
        ]
        result = _summarize_recommendations(recs)
        assert "NVDA" in result
        assert "TSLA" not in result
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run pytest tests/test_entry_timing_earnings.py::TestSummarizeRecommendations -v
```
Expected: FAIL — current code doesn't filter by planned_amount.

- [ ] **Step 3: Patch `_summarize_recommendations`**

In `src/mypeice/agents/investment/entry_timing.py`, find `_summarize_recommendations` (around line 650). Replace the whole function:

```python
def _summarize_recommendations(recommendations: list[dict[str, Any]]) -> str:
    actionable = [
        row for row in recommendations
        if row.get("action") in {"accumulate", "start_small"}
        and float(row.get("planned_amount") or 0) > 0
        and not row.get("entry_blocked", False)
    ]
    if actionable:
        tickers = ", ".join(str(row["ticker"]) for row in actionable[:3])
        return f"Entry timing favors scaling into {tickers}; keep tranches small."
    waiters = [
        row for row in recommendations
        if row.get("action") in {"wait_pullback", "wait_earnings"}
    ]
    if waiters:
        tickers = ", ".join(str(row["ticker"]) for row in waiters[:3])
        return f"Wait for better entry conditions on {tickers}."
    return "No fresh buy timing signal; maintain current plan."
```

- [ ] **Step 4: Run test to verify it passes**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run pytest tests/test_entry_timing_earnings.py::TestSummarizeRecommendations -v
```
Expected: All PASS.

- [ ] **Step 5: Run full suite**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run pytest tests/ -q --tb=short 2>&1 | tail -10
```

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/entry_timing.py tests/test_entry_timing_earnings.py
git commit -m "fix(entry_timing): exclude zero-planned_amount and blocked tickers from summary"
```

---

## Task 4: Risk alignment — overweight tickers must not appear as buy recommendations

**Problem:** When allocation's `risk_flags` contains a ticker (e.g. "NVDA exceeds the 20% max-position cap"), entry_timing may still show that ticker as `action="start_small"` with a positive `planned_amount`, appearing in the summary as an executable buy. The allocation already sets `action="overweight"` when `gap < -overweight_threshold`, but the risk_flags cap check is separate — a ticker can have a positive gap (underweight by target) AND exceed the hard position cap, landing in `risk_flags` without being tagged "overweight".

**Fix:** In `_build_ticker_advice`, after computing `action`, if the ticker appears in any `risk_flags` string, override action to `"avoid_more"` and add a reason. Also, ensure `_decide_action` respects a `cap_exceeded` signal passed from the allocation row.

**Files:**
- Modify: `src/mypeice/agents/investment/entry_timing.py`
- Modify: `tests/test_entry_timing_earnings.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_entry_timing_earnings.py`:

```python
from mypeice.agents.investment.entry_timing import _apply_risk_flag_override

class TestRiskFlagOverride:
    def test_ticker_in_risk_flags_forces_avoid_more(self):
        action, reasons = _apply_risk_flag_override(
            ticker="NVDA",
            action="accumulate",
            reasons=["Near 20-day low."],
            risk_flags=["NVDA exceeds the 20% max-position cap at 23.1% of portfolio value."],
        )
        assert action == "avoid_more"
        assert any("cap" in r.lower() or "overweight" in r.lower() for r in reasons)

    def test_ticker_not_in_risk_flags_unchanged(self):
        action, reasons = _apply_risk_flag_override(
            ticker="AMD",
            action="accumulate",
            reasons=["Near 20-day low."],
            risk_flags=["NVDA exceeds the 20% max-position cap at 23.1% of portfolio value."],
        )
        assert action == "accumulate"

    def test_empty_risk_flags_unchanged(self):
        action, reasons = _apply_risk_flag_override(
            ticker="NVDA",
            action="accumulate",
            reasons=[],
            risk_flags=[],
        )
        assert action == "accumulate"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run pytest tests/test_entry_timing_earnings.py::TestRiskFlagOverride -v
```
Expected: `ImportError` — `_apply_risk_flag_override` doesn't exist.

- [ ] **Step 3: Add `_apply_risk_flag_override` and wire it into `_build_ticker_advice`**

In `src/mypeice/agents/investment/entry_timing.py`, add this function immediately after `_decide_action`:

```python
def _apply_risk_flag_override(
    *,
    ticker: str,
    action: str,
    reasons: list[str],
    risk_flags: list[str],
) -> tuple[str, list[str]]:
    """Override buy actions to avoid_more when ticker is flagged as over the position cap."""
    if action in {"avoid_more", "hold", "wait_earnings"}:
        return action, reasons
    for flag in risk_flags:
        if ticker.upper() in flag.upper():
            return "avoid_more", reasons + [flag]
    return action, reasons
```

Then in `_build_ticker_advice`, find where `action, reasons = _decide_action(...)` is called (around line 202) and add immediately after:

```python
action, reasons = _decide_action(row, technicals, earnings_risk, macro_risk)
# Override: if this ticker exceeds the position cap, block further buying.
risk_flags = allocation.get("risk_flags", [])
action, reasons = _apply_risk_flag_override(
    ticker=ticker,
    action=action,
    reasons=reasons,
    risk_flags=risk_flags,
)
```

- [ ] **Step 4: Run test to verify it passes**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run pytest tests/test_entry_timing_earnings.py::TestRiskFlagOverride -v
```
Expected: All PASS.

- [ ] **Step 5: Run full suite**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run pytest tests/ -q --tb=short 2>&1 | tail -10
```

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/entry_timing.py tests/test_entry_timing_earnings.py
git commit -m "fix(entry_timing): block buy advice for tickers exceeding max-position cap via risk_flags"
```

---

## Task 5: Earnings `unknown` → conservative — cap at `start_small`, block `buy_now`

**Problem:** When `earnings_risk.level == "unknown"` (no upcoming earnings date found, and last earnings was > 60d ago), a ticker with good technicals can still get `action="accumulate"` → `entry_status="buy_now"`. For a real stock, "unknown earnings date" is a yellow flag — it may mean the company stopped reporting, or data is unavailable. The safe default is to cap at `start_small` (never `accumulate`) until earnings data is confirmed.

**Exception:** ETFs already return `level="none"` (from Task 2) so they're unaffected.

**Files:**
- Modify: `src/mypeice/agents/investment/entry_timing.py`
- Modify: `tests/test_entry_timing_earnings.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/test_entry_timing_earnings.py`:

```python
from mypeice.agents.investment.entry_timing import _decide_action

class TestDecideActionEarningsUnknown:
    def _good_technicals(self) -> dict:
        return {
            "available": True,
            "distance_to_20d_low_pct": 1.0,   # near low → would normally → accumulate
            "distance_to_20d_high_pct": -15.0,
            "distance_to_50d_avg_pct": 3.0,
            "momentum_score": 0.5,
            "rs_score": 0.5,
        }

    def _row(self) -> dict:
        return {"action": "buy", "gap": 500.0, "ticker": "XYZ"}

    def test_unknown_earnings_caps_at_start_small(self):
        earnings_risk = {"level": "unknown", "reason": "No upcoming earnings date found."}
        macro_risk = {"level": "normal", "reason": "No macro event."}
        action, reasons = _decide_action(self._row(), self._good_technicals(), earnings_risk, macro_risk)
        # Must NOT be "accumulate" when earnings are unknown
        assert action != "accumulate", f"Expected non-accumulate, got {action!r}"
        assert action == "start_small"

    def test_known_low_earnings_allows_accumulate(self):
        earnings_risk = {"level": "low", "reason": "Earnings 45d ago."}
        macro_risk = {"level": "normal", "reason": "No macro event."}
        action, _ = _decide_action(self._row(), self._good_technicals(), earnings_risk, macro_risk)
        assert action == "accumulate"

    def test_etf_none_level_allows_accumulate(self):
        earnings_risk = {"level": "none", "reason": "QQQ is an ETF.", "skip_earnings": True}
        macro_risk = {"level": "normal", "reason": "No macro event."}
        row = {"action": "buy", "gap": 500.0, "ticker": "QQQ"}
        action, _ = _decide_action(row, self._good_technicals(), earnings_risk, macro_risk)
        assert action == "accumulate"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run pytest tests/test_entry_timing_earnings.py::TestDecideActionEarningsUnknown -v
```
Expected: `test_unknown_earnings_caps_at_start_small` FAILS — currently returns "accumulate".

- [ ] **Step 3: Patch `_decide_action` to degrade unknown earnings**

In `_decide_action`, find the section after the `earnings_risk.level == "high"` check (around line 447). The current code:

```python
    if earnings_risk.get("level") == "high":
        return "wait_earnings", [str(earnings_risk["reason"])]

    if not technicals.get("available"):
        return "watch", [str(technicals.get("warning", "Price history unavailable."))]
```

Change to:

```python
    earnings_level = earnings_risk.get("level", "unknown")

    if earnings_level == "high":
        return "wait_earnings", [str(earnings_risk["reason"])]

    if not technicals.get("available"):
        return "watch", [str(technicals.get("warning", "Price history unavailable."))]
```

Then find the `accumulate` return near the bottom of the function (inside the `dist_low <= 3 and dist_50 <= 10` block):

```python
        return "accumulate", reasons
```

Change to:

```python
        # Unknown earnings → downgrade accumulate to start_small (data gap is a yellow flag).
        if earnings_level == "unknown":
            reasons.append("Earnings date unknown — using smaller first tranche.")
            return "start_small", reasons
        return "accumulate", reasons
```

Also patch the strong-trend exception block similarly (find `return "accumulate", reasons` inside the `momentum_score > 0.80` block):

```python
            return "accumulate", reasons
```

Change to:

```python
            if earnings_level == "unknown":
                reasons.append("Earnings date unknown — capping at start_small despite strong trend.")
                return "start_small", reasons
            return "accumulate", reasons
```

- [ ] **Step 4: Run test to verify it passes**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run pytest tests/test_entry_timing_earnings.py::TestDecideActionEarningsUnknown -v
```
Expected: All PASS.

- [ ] **Step 5: Run all entry_timing tests**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run pytest tests/test_entry_timing_earnings.py tests/test_allocation_entry_status.py -v
```
Expected: All PASS.

- [ ] **Step 6: Run full suite**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run pytest tests/ -q --tb=short 2>&1 | tail -10
```

- [ ] **Step 7: Commit**

```bash
git add src/mypeice/agents/investment/entry_timing.py tests/test_entry_timing_earnings.py
git commit -m "fix(entry_timing): cap action at start_small when earnings date is unknown"
```

---

## Task 6: End-to-end smoke test — verify all three fix-order goals

**Goal:** Confirm (1) no fake tickers in analysis output, (2) QQQ shows no "delisted/unknown" noise, (3) summary/buy_plan/risk_flags are consistent.

This task is manual + scripted. No code changes; just verification.

**Files:**
- No file changes (read-only validation)

- [ ] **Step 1: Run full test suite**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run pytest tests/ -v --tb=short 2>&1 | tail -20
```
Expected: All pass (≥284), no regressions.

- [ ] **Step 2: Verify ticker validation with a representative fake-ticker list**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run python -c "
import sys; sys.path.insert(0, 'stock_agent')
from analyzer import _is_valid_ticker
bad = ['NPR','WSJ','FDA','CHIPS','YTD','AUM','KODEX','SYMBOL','N/A','TOOLONG']
good = ['NVDA','AMD','QQQ','RKLB','IONQ','A','BRK']
print('BAD (should all be False):', [(t, _is_valid_ticker(t)) for t in bad])
print('GOOD (should all be True):', [(t, _is_valid_ticker(t)) for t in good])
"
```
Expected: all bad tickers return `False`, all good return `True`.

- [ ] **Step 3: Verify ETF short-circuit in entry_timing**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run python -c "
from mypeice.agents.investment.entry_timing import _earnings_risk
etf_event = {'ticker': 'QQQ', 'days_until': None, 'skip_earnings': True, 'asset_type': 'etf'}
result = _earnings_risk('QQQ', [etf_event])
print('QQQ earnings_risk level:', result['level'])
assert result['level'] == 'none', f'Expected none, got {result[\"level\"]}'
print('PASS: QQQ returns level=none')
"
```
Expected: `QQQ earnings_risk level: none` and `PASS`.

- [ ] **Step 4: Verify summary excludes zero-amount tickers**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run python -c "
from mypeice.agents.investment.entry_timing import _summarize_recommendations
recs = [
    {'ticker': 'AMD', 'action': 'accumulate', 'planned_amount': 0.0, 'entry_blocked': False},
    {'ticker': 'IBM', 'action': 'start_small', 'planned_amount': 0.0, 'entry_blocked': False},
    {'ticker': 'NVDA', 'action': 'accumulate', 'planned_amount': 500.0, 'entry_blocked': False},
]
s = _summarize_recommendations(recs)
print('Summary:', s)
assert 'AMD' not in s and 'IBM' not in s, 'FAIL: zero-amount tickers in summary'
assert 'NVDA' in s, 'FAIL: NVDA not in summary'
print('PASS')
"
```
Expected: `PASS`.

- [ ] **Step 5: Verify risk flag override blocks NVDA**

```bash
cd /Users/simonwang/Desktop/MYPEICE && uv run python -c "
from mypeice.agents.investment.entry_timing import _apply_risk_flag_override
action, reasons = _apply_risk_flag_override(
    ticker='NVDA',
    action='accumulate',
    reasons=[],
    risk_flags=['NVDA exceeds the 20% max-position cap at 23.1% of portfolio value.'],
)
print('NVDA action after risk override:', action)
assert action == 'avoid_more', f'Expected avoid_more, got {action}'
print('PASS')
"
```
Expected: `PASS`.

- [ ] **Step 6: Commit smoke test verification note**

No code to commit. If all 5 checks pass, the fix order is complete.

---

## Self-Review

**Spec coverage:**

| Spec requirement | Task |
|-----------------|------|
| Fix ticker pollution (NPR/WSJ/FDA/CHIPS/YTD/AUM/KODEX) | Task 1 |
| ETF/index short-circuit — QQQ not "possibly delisted" | Task 2 |
| entry_timing summary only for planned_amount > 0 | Task 3 |
| Risk alignment — overweight → blocked across all layers | Task 4 |
| Earnings unknown → conservative (no buy_now) | Task 5 |
| End-to-end verification | Task 6 |

**Placeholder scan:** None — all code blocks are complete.

**Type consistency:**
- `_apply_risk_flag_override` returns `tuple[str, list[str]]` — used correctly in `_build_ticker_advice`
- `_is_valid_ticker` returns `bool` — used correctly in `_dict_to_analysis`
- `_ETF_ASSET_TYPES` and `_KNOWN_ETF_TICKERS` are `frozenset[str]` — consistent throughout
- `earnings_level` variable in Task 5 replaces inline `earnings_risk.get("level")` calls — used in both `accumulate` return sites
