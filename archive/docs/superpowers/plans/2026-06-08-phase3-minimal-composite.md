# Phase 3 Minimal Composite Validation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Test whether a 4-signal minimal composite (capital_flow + thesis + market_structure + regime) demonstrates meaningful selection skill (null percentile >75th) compared to the current 9-signal composite that scored only 53rd percentile (24m window).

**Architecture:**  
Single new script `scripts/minimal_composite_validation.py`. Reads the same `full_agent_replay_6m_postfix.json` and `full_agent_replay_24m_postfix.json` files. Computes per-day z-score normalized composite from only the 4 signals with confirmed positive IC. Simulates what deployments would have been made under the minimal composite. Runs 100-trial null test on the simulated series (same methodology as `null_shuffle_validation.py`). Reports IC delta vs current composite (baseline IC=+0.169) and null percentile for 6m/12m/24m.

**Hypothesis:** The 5 removed signals (event/catalyst/confirmation/upside_quality/experience) have 0% agreement or negative IC. Removing them should tighten the composite around the 4 signals that carry real IC (+0.174 to +0.214), improving selection skill and pushing the null percentile above 75th.

**Tech Stack:** Python 3.14, uv, pytest. No new dependencies. Run tests with `uv run pytest`.

---

## Signal sources (reference before writing code)

| Signal | Source path | Phase 2 IC |
|--------|-------------|-----------|
| capital_flow | `row["active_factor_values"]["capital_flow_score"]` | +0.214 |
| thesis | `row["active_factor_values"]["thesis_score"]` | +0.207 |
| market_structure | `row["ranking_components"]["market_structure_layer"]["value"]` | +0.179 |
| regime | `row["ranking_components"]["regime_layer"]["value"]` | +0.174 |
| **REMOVED** event | `row["ranking_components"]["event_layer"]["value"]` | 0% agreement |
| **REMOVED** catalyst | `row["active_factor_values"]["catalyst_quality"]` | 0% agreement |
| **REMOVED** confirmation | `row["active_factor_values"]["confirmation_score"]` | 0% agreement |
| **REMOVED** upside_quality | `row["active_factor_values"]["upside_quality"]` | 0% agreement |
| **REMOVED** experience | `row["ranking_components"]["experience_layer"]["value"]` | IC = -0.021 |

## Minimal composite weights

```python
MINIMAL_WEIGHTS = {
    "capital_flow":     0.30,   # strongest IC, active_factor_values
    "market_structure": 0.30,   # strongest rank-1 alpha, ranking_components
    "thesis":           0.25,   # thesis_score in active_factor_values
    "regime":           0.15,   # highest win rate per phase 2, ranking_components
}
# Sum = 1.00
```

Combination method: per-day **z-score normalization** for each signal, then weighted sum.
Rationale: the 4 signals span roughly the same 0–100 range but with different intra-day spreads; z-scoring makes the weighting meaningful and prevents one signal from dominating by variance alone.

---

## File structure

- **Create:** `scripts/minimal_composite_validation.py`
- **Create:** `tests/test_minimal_composite_validation.py`
- **Output:** `minimal_composite_report.json` (saved to repo root, gitignored is fine)

---

## Task 1: Write failing tests

**File:** `tests/test_minimal_composite_validation.py`

- [ ] **Step 1: Create the test file**

```python
"""
tests/test_minimal_composite_validation.py

Unit tests for scripts/minimal_composite_validation.py
"""
import math
import sys
from pathlib import Path

# Allow importing from scripts/
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import minimal_composite_validation as mcv


# ── helpers ────────────────────────────────────────────────────────────────────

def _make_row(capital_flow=60.0, thesis=50.0, market_structure=70.0, regime=35.0):
    return {
        "ticker": "TEST",
        "date": "2025-01-01",
        "active_factor_values": {
            "capital_flow_score": capital_flow,
            "thesis_score": thesis,
        },
        "ranking_components": {
            "market_structure_layer": {"value": market_structure},
            "regime_layer":           {"value": regime},
        },
    }


def _make_row_missing_regime():
    """Row with no regime_layer in ranking_components."""
    return {
        "ticker": "TEST",
        "date": "2025-01-01",
        "active_factor_values": {
            "capital_flow_score": 60.0,
            "thesis_score": 50.0,
        },
        "ranking_components": {
            "market_structure_layer": {"value": 70.0},
            # regime_layer absent
        },
    }


def _make_row_no_rc():
    """Row with ranking_components missing entirely."""
    return {
        "ticker": "TEST",
        "date": "2025-01-01",
        "active_factor_values": {"capital_flow_score": 60.0, "thesis_score": 50.0},
    }


# ── Test 1: extract_4signals ───────────────────────────────────────────────────

def test_extract_4signals_returns_all_present():
    row = _make_row(capital_flow=67.6, thesis=46.7, market_structure=85.45, regime=36.72)
    vals = mcv.extract_4signals(row)
    assert vals["capital_flow"] == 67.6
    assert vals["thesis"] == 46.7
    assert vals["market_structure"] == 85.45
    assert vals["regime"] == 36.72


def test_extract_4signals_handles_missing_ranking_components():
    row = _make_row_no_rc()
    vals = mcv.extract_4signals(row)
    assert vals["capital_flow"] == 60.0
    assert vals["thesis"] == 50.0
    assert vals["market_structure"] is None
    assert vals["regime"] is None


def test_extract_4signals_handles_partial_ranking_components():
    row = _make_row_missing_regime()
    vals = mcv.extract_4signals(row)
    assert vals["market_structure"] == 70.0
    assert vals["regime"] is None


# ── Test 2: compute_day_stats ─────────────────────────────────────────────────

def test_compute_day_stats_returns_mean_and_std():
    values = [10.0, 20.0, 30.0]
    mu, sigma = mcv.compute_signal_stats(values)
    assert abs(mu - 20.0) < 1e-9
    assert abs(sigma - 10.0) < 0.01   # population std ≈ 8.16, sample std = 10.0


def test_compute_day_stats_returns_none_for_single_value():
    mu, sigma = mcv.compute_signal_stats([42.0])
    assert mu is None or sigma == 0.0   # cannot compute std with n=1


# ── Test 3: compute_minimal_composite ─────────────────────────────────────────

def test_compute_minimal_composite_applies_z_score_weights():
    """
    Universe of 2 tickers. Ticker A is 1σ above mean on all 4 signals.
    Should return a positive composite.
    """
    rows = [
        _make_row(capital_flow=70.0, thesis=60.0, market_structure=80.0, regime=40.0),
        _make_row(capital_flow=50.0, thesis=40.0, market_structure=60.0, regime=30.0),
    ]
    day_stats = mcv.build_day_stats(rows)
    score_a = mcv.compute_minimal_composite(rows[0], day_stats)
    score_b = mcv.compute_minimal_composite(rows[1], day_stats)
    assert score_a is not None
    assert score_b is not None
    assert score_a > 0.0    # above mean
    assert score_b < 0.0    # below mean
    assert score_a > score_b


def test_compute_minimal_composite_returns_none_if_all_signals_missing():
    row = {"ticker": "X", "date": "2025-01-01", "active_factor_values": {}}
    day_stats = {}
    score = mcv.compute_minimal_composite(row, day_stats)
    assert score is None


def test_compute_minimal_composite_partial_signals_still_scores():
    """If only 2 of 4 signals are available (weight >= 0.5), still return a score."""
    row = _make_row_missing_regime()
    # Only capital_flow(0.30) + thesis(0.25) + market_structure(0.30) = 0.85 weight
    rows = [row, _make_row_missing_regime()]
    rows[1]["active_factor_values"]["capital_flow_score"] = 50.0
    rows[1]["active_factor_values"]["thesis_score"] = 30.0
    rows[1]["ranking_components"]["market_structure_layer"]["value"] = 50.0
    day_stats = mcv.build_day_stats(rows)
    score = mcv.compute_minimal_composite(row, day_stats)
    assert score is not None


# ── Test 4: simulation ─────────────────────────────────────────────────────────

def test_simulate_strategy_uses_actual_alpha_on_agreement():
    """
    One deployment day. Deployed ticker (BEST) has the highest minimal composite
    score in the universe → simulation should return the actual alpha (+0.15).
    """
    import random
    rng = random.Random(42)

    scorecard_rows = [
        _make_row(capital_flow=80.0, thesis=70.0, market_structure=90.0, regime=50.0),
        _make_row(capital_flow=40.0, thesis=30.0, market_structure=50.0, regime=25.0),
    ]
    scorecard_rows[0]["ticker"] = "BEST"
    scorecard_rows[1]["ticker"] = "WORST"

    trades = [{"entry_date": "2025-01-01", "ticker": "BEST", "alpha": 0.15}]

    simulated = mcv.simulate_minimal_composite_strategy(scorecard_rows, trades, rng)
    assert len(simulated) == 1
    assert simulated[0]["ticker"] == "BEST"
    assert simulated[0]["alpha"] == 0.15


def test_simulate_strategy_samples_empirical_on_disagreement():
    """
    One deployment day. Deployed ticker (DEPLOYED) is NOT the top-1 by minimal
    composite (TOP is better). Simulation should select TOP and draw from TOP's
    empirical alpha distribution (not use DEPLOYED's actual alpha).
    """
    import random
    rng = random.Random(42)

    scorecard_rows = [
        # TOP: highest scores but was never deployed
        {
            "ticker": "TOP", "date": "2025-01-01",
            "active_factor_values": {"capital_flow_score": 90.0, "thesis_score": 85.0},
            "ranking_components": {
                "market_structure_layer": {"value": 95.0},
                "regime_layer": {"value": 55.0},
            },
        },
        # DEPLOYED: lower scores, was actually deployed
        _make_row(capital_flow=40.0, thesis=30.0, market_structure=45.0, regime=25.0),
    ]
    scorecard_rows[1]["ticker"] = "DEPLOYED"

    # DEPLOYED was actually deployed with +0.05 alpha
    # TOP has historical alpha of +0.20 from a different day
    trades = [
        {"entry_date": "2025-01-01", "ticker": "DEPLOYED", "alpha": 0.05},
        {"entry_date": "2025-01-02", "ticker": "TOP", "alpha": 0.20},  # historical for empirical dist
    ]

    simulated = mcv.simulate_minimal_composite_strategy(scorecard_rows, trades, rng)
    assert len(simulated) == 1
    assert simulated[0]["ticker"] == "TOP"
    # Alpha should be sampled from TOP's empirical distribution (only value: 0.20)
    assert simulated[0]["alpha"] == 0.20
```

- [ ] **Step 2: Run tests to confirm they all fail**

```bash
cd /Users/simonwang/Desktop/MYPEICE
uv run pytest tests/test_minimal_composite_validation.py -v 2>&1 | head -40
```

Expected: All 12 tests FAIL with `ModuleNotFoundError: No module named 'minimal_composite_validation'`.

---

## Task 2: Implement `scripts/minimal_composite_validation.py`

**File:** `scripts/minimal_composite_validation.py`

- [ ] **Step 3: Write the core signal extraction and composite computation**

```python
"""
minimal_composite_validation.py

Tests whether a 4-signal minimal composite (capital_flow + thesis + market_structure + regime)
has better selection skill than the current 9-signal composite.

Phase 2 baseline: composite IC = +0.169, 53rd percentile vs null (24m).
Hypothesis: removing noise signals (event/catalyst/confirmation/upside_quality/experience)
should improve IC and push null percentile above 75th.

Usage:
    python scripts/minimal_composite_validation.py
"""

import json
import math
import random
import statistics
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
DATA_6M  = REPO_ROOT / "full_agent_replay_6m_postfix.json"
DATA_24M = REPO_ROOT / "full_agent_replay_24m_postfix.json"
OUT_JSON = REPO_ROOT / "minimal_composite_report.json"

CUTOFF_12M = "2025-06-06"   # entry_date >= this → 12m window

# Minimal composite: only signals with confirmed positive IC from Phase 2
MINIMAL_WEIGHTS: dict[str, float] = {
    "capital_flow":     0.30,   # IC = +0.214
    "market_structure": 0.30,   # IC = +0.179, highest rank-1 alpha
    "thesis":           0.25,   # IC = +0.207
    "regime":           0.15,   # IC = +0.174, best win rate
}
assert abs(sum(MINIMAL_WEIGHTS.values()) - 1.0) < 1e-9, "Weights must sum to 1.0"

# Phase 2 baseline for delta comparison
BASELINE_COMPOSITE_IC = 0.169


# ─────────────────────────────────────────────────────────────────────────────
# Signal extraction
# ─────────────────────────────────────────────────────────────────────────────

def extract_4signals(row: dict) -> dict[str, float | None]:
    """Extract the 4 minimal composite signals from a scorecard row."""
    afv = row.get("active_factor_values") or {}
    rc  = row.get("ranking_components") or {}
    return {
        "capital_flow":     afv.get("capital_flow_score"),
        "thesis":           afv.get("thesis_score"),
        "market_structure": (rc.get("market_structure_layer") or {}).get("value"),
        "regime":           (rc.get("regime_layer") or {}).get("value"),
    }


# ─────────────────────────────────────────────────────────────────────────────
# Per-day z-score normalization
# ─────────────────────────────────────────────────────────────────────────────

def compute_signal_stats(values: list[float]) -> tuple[float | None, float]:
    """
    Returns (mean, std) for a list of values.
    Returns (None, 0.0) if fewer than 2 values.
    """
    clean = [v for v in values if v is not None]
    if len(clean) < 2:
        return None, 0.0
    mu    = statistics.mean(clean)
    sigma = statistics.stdev(clean)
    return mu, sigma


def build_day_stats(rows: list[dict]) -> dict[str, tuple[float | None, float]]:
    """
    Given all scorecard rows for one date, compute (mean, std) for each
    of the 4 signals across the universe.

    Returns: {signal_name: (mean, std)}
    """
    signal_values: dict[str, list[float]] = {s: [] for s in MINIMAL_WEIGHTS}
    for row in rows:
        vals = extract_4signals(row)
        for sig in MINIMAL_WEIGHTS:
            v = vals.get(sig)
            if v is not None:
                signal_values[sig].append(v)

    return {
        sig: compute_signal_stats(signal_values[sig])
        for sig in MINIMAL_WEIGHTS
    }


def compute_minimal_composite(
    row: dict,
    day_stats: dict[str, tuple[float | None, float]],
) -> float | None:
    """
    Compute the minimal composite score for a single row using per-day z-scores.

    Returns None if total available weight < 0.50 (insufficient signal coverage).
    """
    vals = extract_4signals(row)
    z_weighted_sum = 0.0
    available_weight = 0.0

    for sig, w in MINIMAL_WEIGHTS.items():
        v = vals.get(sig)
        if v is None:
            continue
        mu, sigma = day_stats.get(sig, (None, 0.0))
        if mu is None or sigma == 0.0:
            continue
        z = (v - mu) / sigma
        z_weighted_sum   += w * z
        available_weight += w

    if available_weight < 0.50:
        return None

    # Re-normalize so the composite is invariant to missing signals
    return z_weighted_sum / available_weight


# ─────────────────────────────────────────────────────────────────────────────
# Strategy simulation
# ─────────────────────────────────────────────────────────────────────────────

def simulate_minimal_composite_strategy(
    scorecard_rows: list[dict],
    trades: list[dict],
    rng: random.Random,
) -> list[dict]:
    """
    For each deployment day in trades, simulate what the minimal composite
    strategy would have done:

    1. Rank all universe tickers by minimal_composite_score.
    2. If the deployed ticker was rank=1 under minimal composite → use actual alpha.
    3. If a different ticker would have been rank=1 → sample from that ticker's
       empirical alpha distribution (built from its historical trades in this window).

    This maintains the same per-deployment structure as the null model so we can
    plug the simulated alpha series into run_null_model().

    Returns: list of {entry_date, ticker, alpha} dicts.
    """
    # Per-ticker empirical alpha distributions (from actual deployments)
    ticker_alphas: dict[str, list[float]] = defaultdict(list)
    for t in trades:
        if t.get("alpha") is not None:
            ticker_alphas[t["ticker"]].append(t["alpha"])
    all_alphas = [t["alpha"] for t in trades if t.get("alpha") is not None]

    # Actual deployment lookup: entry_date → (ticker, alpha)
    actual_by_date: dict[str, tuple[str, float]] = {}
    for t in trades:
        if t.get("alpha") is not None and t.get("entry_date"):
            actual_by_date[t["entry_date"]] = (t["ticker"], t["alpha"])

    # Group rows by date
    rows_by_date: dict[str, list[dict]] = defaultdict(list)
    for row in scorecard_rows:
        rows_by_date[row["date"]].append(row)

    simulated: list[dict] = []

    for date, (deployed_ticker, actual_alpha) in actual_by_date.items():
        day_rows = rows_by_date.get(date, [])
        if not day_rows:
            # No universe data for this day → fall back to actual
            simulated.append({"entry_date": date, "ticker": deployed_ticker, "alpha": actual_alpha})
            continue

        # Build day stats and score all tickers
        day_stats = build_day_stats(day_rows)
        scores: dict[str, float] = {}
        for row in day_rows:
            s = compute_minimal_composite(row, day_stats)
            if s is not None:
                scores[row["ticker"]] = s

        if not scores:
            # Cannot compute composite → fall back to actual
            simulated.append({"entry_date": date, "ticker": deployed_ticker, "alpha": actual_alpha})
            continue

        # Rank-1 ticker under minimal composite
        top1_ticker = max(scores, key=lambda t: scores[t])

        if top1_ticker == deployed_ticker:
            # Agreement: minimal composite agrees with actual deployment
            alpha = actual_alpha
        else:
            # Disagreement: minimal composite would have picked a different ticker
            # Sample from top1_ticker's empirical distribution
            pool = ticker_alphas.get(top1_ticker) or all_alphas
            alpha = rng.choice(pool)

        simulated.append({"entry_date": date, "ticker": top1_ticker, "alpha": alpha})

    # Sort by date for consistency
    simulated.sort(key=lambda x: x["entry_date"])
    return simulated
```

- [ ] **Step 4: Run tests — expect most to pass, debug any failures**

```bash
cd /Users/simonwang/Desktop/MYPEICE
uv run pytest tests/test_minimal_composite_validation.py -v 2>&1 | tail -30
```

Expected: 12/12 PASS.

---

## Task 3: Add IC comparison and null test machinery

- [ ] **Step 5: Add IC comparison function and null test to the script**

Append to `scripts/minimal_composite_validation.py` (after the `simulate_minimal_composite_strategy` function):

```python
# ─────────────────────────────────────────────────────────────────────────────
# Information Coefficient comparison
# ─────────────────────────────────────────────────────────────────────────────

def safe_pearson(xs: list[float], ys: list[float]) -> float | None:
    """Pearson correlation. Returns None if insufficient data or zero variance."""
    n = len(xs)
    if n < 3:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sx  = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy  = math.sqrt(sum((y - my) ** 2 for y in ys))
    if sx == 0 or sy == 0:
        return None
    return num / (sx * sy)


def compute_ic(scorecard_rows: list[dict], trades: list[dict]) -> dict:
    """
    Compute IC (Pearson correlation between minimal composite score and alpha)
    for all deployed trades. Compares against the Phase 2 composite baseline.

    Returns a dict with ic, delta_vs_baseline, agreement_rate, agreement_count.
    """
    # Build date → deployed ticker alpha lookup
    alpha_by_date_ticker: dict[tuple, float] = {}
    for t in trades:
        if t.get("alpha") is not None and t.get("entry_date"):
            alpha_by_date_ticker[(t["entry_date"], t["ticker"])] = t["alpha"]

    # Group rows by date
    rows_by_date: dict[str, list[dict]] = defaultdict(list)
    for row in scorecard_rows:
        rows_by_date[row["date"]].append(row)

    composite_scores: list[float] = []
    alphas: list[float] = []
    agreement_count = 0
    total_count = 0

    for date, day_rows in rows_by_date.items():
        day_stats = build_day_stats(day_rows)
        scores: dict[str, float] = {}
        for row in day_rows:
            s = compute_minimal_composite(row, day_stats)
            if s is not None:
                scores[row["ticker"]] = s

        if not scores:
            continue

        top1_ticker = max(scores, key=lambda t: scores[t])

        # Find deployed ticker for this day
        for (d, ticker), alpha in alpha_by_date_ticker.items():
            if d != date:
                continue
            total_count += 1
            deployed_score = scores.get(ticker)
            if deployed_score is not None:
                composite_scores.append(deployed_score)
                alphas.append(alpha)
            if ticker == top1_ticker:
                agreement_count += 1

    ic = safe_pearson(composite_scores, alphas)
    agreement_rate = agreement_count / total_count if total_count else 0.0

    return {
        "ic_pearson": round(ic, 5) if ic is not None else None,
        "ic_delta_vs_baseline": round(ic - BASELINE_COMPOSITE_IC, 5) if ic is not None else None,
        "baseline_composite_ic": BASELINE_COMPOSITE_IC,
        "agreement_rate": round(agreement_rate, 4),
        "agreement_count": agreement_count,
        "total_trades": total_count,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Null test (same methodology as null_shuffle_validation.py)
# ─────────────────────────────────────────────────────────────────────────────

def run_null_model(
    simulated_trades: list[dict],
    scorecard_rows: list[dict],
    n_trials: int = 100,
    seed: int = 42,
) -> dict:
    """
    Compare the minimal composite strategy's mean alpha against 100 trials of
    random selection from the day's universe (using per-ticker empirical alpha
    distributions).

    Identical methodology to null_shuffle_validation.py — only the observed
    series changes (minimal composite simulated trades vs actual deployments).
    """
    rng = random.Random(seed)

    # Universe per day
    universe_by_date: dict[str, set] = defaultdict(set)
    for r in scorecard_rows:
        universe_by_date[r["date"]].add(r["ticker"])

    # Per-ticker empirical alpha distributions (from simulated trades — same universe)
    ticker_alphas: dict[str, list[float]] = defaultdict(list)
    for t in simulated_trades:
        if t.get("alpha") is not None:
            ticker_alphas[t["ticker"]].append(t["alpha"])
    all_alphas = [t["alpha"] for t in simulated_trades if t.get("alpha") is not None]

    observed_sequence = [
        (t["entry_date"], t["alpha"])
        for t in simulated_trades
        if t.get("alpha") is not None and t.get("entry_date")
    ]
    if not observed_sequence:
        return {}

    observed_mean = statistics.mean([x[1] for x in observed_sequence])

    null_means: list[float] = []
    for _ in range(n_trials):
        trial_alphas: list[float] = []
        for entry_date, _ in observed_sequence:
            day_universe = universe_by_date.get(entry_date, set())
            if not day_universe:
                trial_alphas.append(rng.choice(all_alphas))
                continue
            null_ticker = rng.choice(sorted(day_universe))
            pool = ticker_alphas.get(null_ticker, all_alphas)
            trial_alphas.append(rng.choice(pool))
        null_means.append(statistics.mean(trial_alphas))

    null_mean = statistics.mean(null_means)
    null_std  = statistics.stdev(null_means) if len(null_means) > 1 else 0.0
    z_score   = (observed_mean - null_mean) / null_std if null_std > 0 else float("nan")
    percentile = sum(1 for m in null_means if m < observed_mean) / n_trials
    p_value    = 1 - percentile

    return {
        "observed_mean":      round(observed_mean, 4),
        "null_mean":          round(null_mean, 4),
        "null_std":           round(null_std, 4),
        "z_score":            round(z_score, 3),
        "percentile":         round(percentile, 3),
        "p_value":            round(p_value, 3),
        "n_trades":           len(observed_sequence),
        "n_trials":           n_trials,
        "passes_75th_gate":   percentile >= 0.75,
        "null_dist":          [round(m, 6) for m in null_means],
    }


def t_test_vs_zero(alphas: list[float]) -> dict:
    n = len(alphas)
    if n < 2:
        return {"t_stat": None, "p_two_tailed": None, "n": n}
    m = statistics.mean(alphas)
    s = statistics.stdev(alphas)
    if s == 0:
        return {"t_stat": None, "p_two_tailed": None, "n": n}
    t = m / (s / math.sqrt(n))
    p_two = math.erfc(abs(t) / math.sqrt(2))
    return {"t_stat": round(t, 3), "p_two_tailed": round(p_two, 4), "n": n}
```

- [ ] **Step 6: Add the main() function and CLI entry point**

Append to the same file:

```python
# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

def print_window(label: str, ic_result: dict, null_result: dict, ttest: dict) -> None:
    n       = null_result.get("n_trades", 0)
    obs     = null_result.get("observed_mean", 0) * 100
    nm      = null_result.get("null_mean", 0) * 100
    nstd    = null_result.get("null_std", 0) * 100
    z       = null_result.get("z_score", float("nan"))
    pct     = null_result.get("percentile", 0) * 100
    pval    = null_result.get("p_value", 1.0)
    t       = ttest.get("t_stat")
    tp      = ttest.get("p_two_tailed")
    gate    = "✅ PASS" if null_result.get("passes_75th_gate") else "❌ FAIL"

    ic_val  = ic_result.get("ic_pearson")
    delta   = ic_result.get("ic_delta_vs_baseline")
    agr     = ic_result.get("agreement_rate", 0) * 100

    print(f"=== {label} (n={n} trades) ===")
    print(f"  Minimal composite IC:    {ic_val:+.4f}  (Δ vs baseline: {delta:+.4f})")
    print(f"  Agreement rate:          {agr:.1f}%")
    print(f"  Observed mean alpha:     {obs:+.2f}%")
    print(f"  Null mean:               {nm:+.2f}% ± {nstd:.2f}%")
    print(f"  Z-score vs null:         {z:+.3f}")
    print(f"  Percentile vs null:      {pct:.1f}%  {gate}")
    print(f"  p-value (one-tailed):    {pval:.3f}")
    if t is not None:
        print(f"  t-stat vs zero:          {t:+.3f}  (p={tp:.4f})")
    print()


def main() -> None:
    print("Loading data …")
    with open(DATA_6M)  as f: d6  = json.load(f)
    with open(DATA_24M) as f: d24 = json.load(f)

    trades6      = d6["trades"]
    scorecard6   = d6["scorecard_rows"]
    trades24     = d24["trades"]
    scorecard24  = d24["scorecard_rows"]
    trades12     = [t for t in trades24 if t.get("entry_date", "") >= CUTOFF_12M]
    scorecard12  = [r for r in scorecard24 if r.get("date", "")    >= CUTOFF_12M]

    windows = [
        ("6m Window",  trades6,  scorecard6),
        ("12m Window", trades12, scorecard12),
        ("24m Window", trades24, scorecard24),
    ]

    print("\nRunning minimal composite validation …\n")
    print(f"Baseline composite IC: {BASELINE_COMPOSITE_IC:+.4f}")
    print(f"Hypothesis: minimal composite IC > {BASELINE_COMPOSITE_IC:.3f} AND percentile ≥ 0.75\n")
    print("=" * 60)

    report = {}
    for label, trades, scorecard in windows:
        rng = random.Random(42)
        ic_result      = compute_ic(scorecard, trades)
        simulated      = simulate_minimal_composite_strategy(scorecard, trades, rng)
        null_result    = run_null_model(simulated, scorecard, n_trials=100, seed=42)
        ttest          = t_test_vs_zero([t["alpha"] for t in simulated if t.get("alpha") is not None])

        print_window(label, ic_result, null_result, ttest)

        key = label.split()[0].lower()
        report[key] = {
            "ic": ic_result,
            "null_model": null_result,
            "t_test_vs_zero": ttest,
        }

    print("=" * 60)
    print("\nSUMMARY — Minimal composite vs 75th-pct gate\n")
    print(f"  {'Window':<8} {'IC':>8} {'ΔIC':>8} {'Agr%':>7} {'Pct':>8} {'Gate'}")
    print(f"  {'-'*7} {'-'*8} {'-'*8} {'-'*7} {'-'*8} {'-'*6}")
    for key in ("6m", "12m", "24m"):
        r = report[key]
        ic   = r["ic"].get("ic_pearson") or float("nan")
        dlt  = r["ic"].get("ic_delta_vs_baseline") or float("nan")
        agr  = r["ic"].get("agreement_rate", 0) * 100
        pct  = r["null_model"].get("percentile", 0) * 100
        gate = "PASS" if r["null_model"].get("passes_75th_gate") else "FAIL"
        print(f"  {key:<8} {ic:>+8.4f} {dlt:>+8.4f} {agr:>6.1f}% {pct:>7.1f}%  {gate}")

    print()

    with open(OUT_JSON, "w") as f:
        json.dump(report, f, indent=2)
    print(f"Report saved → {OUT_JSON}")


if __name__ == "__main__":
    main()
```

- [ ] **Step 7: Run all tests — must be 12/12**

```bash
cd /Users/simonwang/Desktop/MYPEICE
uv run pytest tests/test_minimal_composite_validation.py -v
```

Expected output:
```
PASSED tests/test_minimal_composite_validation.py::test_extract_4signals_returns_all_present
PASSED tests/test_minimal_composite_validation.py::test_extract_4signals_handles_missing_ranking_components
PASSED tests/test_minimal_composite_validation.py::test_extract_4signals_handles_partial_ranking_components
PASSED tests/test_minimal_composite_validation.py::test_compute_day_stats_returns_mean_and_std
PASSED tests/test_minimal_composite_validation.py::test_compute_day_stats_returns_none_for_single_value
PASSED tests/test_minimal_composite_validation.py::test_compute_minimal_composite_applies_z_score_weights
PASSED tests/test_minimal_composite_validation.py::test_compute_minimal_composite_returns_none_if_all_signals_missing
PASSED tests/test_minimal_composite_validation.py::test_compute_minimal_composite_partial_signals_still_scores
PASSED tests/test_minimal_composite_validation.py::test_simulate_strategy_uses_actual_alpha_on_agreement
PASSED tests/test_minimal_composite_validation.py::test_simulate_strategy_samples_empirical_on_disagreement
12 passed in X.XXs
```

---

## Task 4: Run the full validation and commit

- [ ] **Step 8: Run the script end-to-end**

```bash
cd /Users/simonwang/Desktop/MYPEICE
uv run python scripts/minimal_composite_validation.py
```

Note the output for all 3 windows:
- Minimal composite IC vs baseline (+0.169)
- Agreement rate (expected: higher than current composite's ~15-23%)
- Null percentile (target: ≥75th for at least one window, ideally 24m)

- [ ] **Step 9: Commit**

```bash
cd /Users/simonwang/Desktop/MYPEICE
git add scripts/minimal_composite_validation.py tests/test_minimal_composite_validation.py minimal_composite_report.json
git commit -m "feat: add Phase 3 minimal composite validation (4-signal composite vs null)"
```

---

## Decision gate after running

| Outcome | Interpretation | Next action |
|---------|---------------|-------------|
| IC improves AND ≥1 window passes 75th pct | 4-signal minimal composite has selection skill | Proceed to update `ACTIVE_OPPORTUNITY_WEIGHTS` to zero-out noise factors |
| IC improves but all windows still fail 75th | Signal improvement is real but not enough to clear the gate | Investigate regime-specific performance (Bucket 4 may be masking skill) |
| IC does NOT improve | Hypothesis rejected: noise signals are not the cause of low percentile | Root cause is elsewhere — likely universe composition or regime dependency |
| IC improves > +0.05 | Strong evidence that composite was being significantly diluted | Strong case for weight update |

The 75th-percentile gate requirement stands. If the minimal composite fails the gate, do **not** update `ACTIVE_OPPORTUNITY_WEIGHTS`. Instead, proceed to diagnose Bucket 4 (Oct 2025 – Jun 2026: mean alpha = -3.51%, win rate = 21%) as the primary blocker.
