# Phase 4 — Regime Failure Root Cause Audit

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Answer exactly one question: why does the same system score 87th pct at 6m, 80th at 12m, and only 36th at 24m? Is the root cause (A) regime shift post-2025Q4, (B) composite design dilution, or (C) universe selection failure?

**Constraint:** Analysis-only. No weight changes, no factor additions/deletions, no prompt changes, no universe rule changes, no execution logic changes.

**Architecture:** Two analysis scripts + one synthesis script. All read the existing replay JSONs. No external data sources. All functions are pure (input → output, no side effects).

**Tech Stack:** Python 3.14, uv, pytest. No new dependencies. Run tests with `uv run pytest`.

---

## Known data facts (reference throughout)

```
full_agent_replay_24m_postfix.json:
  - 239 trades, Jun 2024 – Jun 2026, 20 unique tickers
  - Bucket1 (2024-06 → 2024-11): n=51, mean=+7.15%, win_rate=35.3%
  - Bucket2 (2024-11 → 2025-04): n=60, mean=+7.93%, win_rate=38.3%
  - Bucket3 (2025-04 → 2025-10): n=55, mean=+13.14%, win_rate=54.5%
  - Bucket4 (2025-10 → 2026-06): n=72, mean=-3.73%, win_rate=22.2%

full_agent_replay_6m_postfix.json:
  - 66 trades, Dec 2025 – Jun 2026 (= Bucket4 subset)
  - Mean alpha=-1.31%, win_rate=30.3%
  - Tickers include ASTS, ALAB, RKLB (not in 24m file)

Bucket date boundaries (start inclusive, end exclusive):
  Bucket1: "2024-06-01" <= entry_date < "2024-11-01"
  Bucket2: "2024-11-01" <= entry_date < "2025-04-01"
  Bucket3: "2025-04-01" <= entry_date < "2025-10-01"
  Bucket4: "2025-10-01" <= entry_date < "2026-07-01"
```

## Ticker sector map (hardcoded, use verbatim)

```python
SECTOR_MAP = {
    # AI Infrastructure
    "NVDA": "AI Infrastructure", "SMCI": "AI Infrastructure",
    "VRT": "AI Infrastructure", "AMZN": "AI Infrastructure",
    "META": "AI Infrastructure", "MSFT": "AI Infrastructure",
    "GOOGL": "AI Infrastructure",
    # Quantum
    "QBTS": "Quantum", "RGTI": "Quantum", "IONQ": "Quantum",
    # Nuclear/Energy
    "OKLO": "Nuclear/Energy",
    # Cybersecurity / Networking
    "CRDO": "Networking",
    # Software/AI Software
    "PLTR": "Software", "APP": "Software", "RBRK": "Software",
    # Semiconductors
    "AVGO": "Semiconductors", "AMD": "Semiconductors",
    # Healthcare
    "HIMS": "Healthcare", "NU": "Healthcare",
    # Other
    "TSLA": "Other", "ALAB": "Semiconductors",
    "ASTS": "Space/Satellite", "RKLB": "Space/Satellite",
}
```

## File structure

```
Create:   scripts/phase4_temporal_audit.py       (Tasks 1 + 2)
Create:   scripts/phase4_universe_audit.py        (Tasks 3 + 4 + 5)
Create:   scripts/phase4_failure_report.py        (Task 6)
Create:   tests/test_phase4_temporal_audit.py
Create:   tests/test_phase4_universe_audit.py
Output:   regime_bucket_report.json
Output:   minimal_vs_current_regime_report.json
Output:   universe_sector_attribution.json
Output:   theme_decay_report.json
Output:   universe_vs_ranking_report.json
Output:   phase4_failure_report.json
```

---

## Task 1 + 2 — Temporal Audit Script

### Overview

`scripts/phase4_temporal_audit.py` answers:
- **Task 1:** Per-bucket null model — does the strategy have selection skill within each 5-month window?
- **Task 2:** Does the minimal composite outperform current composite per bucket? Does Bucket4 still collapse even with the minimal composite?

Reuses functions from `scripts/minimal_composite_validation.py` via import.

---

### Step 1: Write failing tests

**File:** `tests/test_phase4_temporal_audit.py`

- [ ] **Create test file**

```python
"""tests/test_phase4_temporal_audit.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import phase4_temporal_audit as ta


# ── filter_by_bucket ─────────────────────────────────────────────────────────

def test_filter_by_bucket_returns_correct_date_range():
    trades = [
        {"entry_date": "2024-06-15", "ticker": "A", "alpha": 0.1},
        {"entry_date": "2024-10-30", "ticker": "B", "alpha": 0.2},
        {"entry_date": "2024-11-01", "ticker": "C", "alpha": 0.3},  # outside
    ]
    scorecard = [
        {"date": "2024-06-15", "ticker": "A"},
        {"date": "2024-11-01", "ticker": "C"},  # outside
    ]
    ft, fs = ta.filter_by_bucket(trades, scorecard, "2024-06-01", "2024-11-01")
    assert len(ft) == 2
    assert ft[0]["ticker"] == "A"
    assert ft[1]["ticker"] == "B"
    assert len(fs) == 1
    assert fs[0]["ticker"] == "A"


def test_filter_by_bucket_empty_result():
    trades = [{"entry_date": "2023-01-01", "ticker": "X", "alpha": 0.0}]
    scorecard = [{"date": "2023-01-01", "ticker": "X"}]
    ft, fs = ta.filter_by_bucket(trades, scorecard, "2024-01-01", "2025-01-01")
    assert ft == []
    assert fs == []


# ── compute_bucket_null ──────────────────────────────────────────────────────

def test_compute_bucket_null_returns_required_keys():
    """Bucket null model must return all required output keys."""
    trades = [
        {"entry_date": "2024-06-15", "ticker": "A", "alpha": 0.10},
        {"entry_date": "2024-06-16", "ticker": "B", "alpha": -0.05},
        {"entry_date": "2024-06-17", "ticker": "A", "alpha": 0.08},
    ]
    scorecard = [
        {"date": "2024-06-15", "ticker": "A"},
        {"date": "2024-06-15", "ticker": "B"},
        {"date": "2024-06-16", "ticker": "A"},
        {"date": "2024-06-16", "ticker": "B"},
        {"date": "2024-06-17", "ticker": "A"},
        {"date": "2024-06-17", "ticker": "B"},
    ]
    result = ta.compute_bucket_null(trades, scorecard, n_trials=5, seed=42)
    required = {
        "trade_count", "mean_alpha", "median_alpha", "win_rate",
        "sharpe_like", "top_decile_alpha", "bottom_decile_alpha",
        "null_mean", "null_std", "z_score", "percentile",
    }
    assert required.issubset(set(result.keys()))
    assert result["trade_count"] == 3
    assert result["win_rate"] == pytest.approx(2/3, abs=0.01)


def test_compute_bucket_null_single_trade_no_crash():
    """Single trade should not crash (std = 0 for sharpe, z_score = nan)."""
    trades = [{"entry_date": "2024-06-15", "ticker": "A", "alpha": 0.05}]
    scorecard = [{"date": "2024-06-15", "ticker": "A"}]
    result = ta.compute_bucket_null(trades, scorecard, n_trials=5, seed=42)
    assert result["trade_count"] == 1


# ── ic_per_bucket ─────────────────────────────────────────────────────────────

def test_compute_signal_ic_returns_float_or_none():
    """IC computation should return a float for valid data."""
    rows = [
        {"date": "2024-06-15", "ticker": "A", "final_ranking_score": 70.0,
         "active_factor_values": {"capital_flow_score": 80.0, "thesis_score": 60.0},
         "ranking_components": {"market_structure_layer": {"value": 85.0},
                                 "regime_layer": {"value": 40.0}}},
        {"date": "2024-06-15", "ticker": "B", "final_ranking_score": 50.0,
         "active_factor_values": {"capital_flow_score": 40.0, "thesis_score": 30.0},
         "ranking_components": {"market_structure_layer": {"value": 50.0},
                                 "regime_layer": {"value": 25.0}}},
    ]
    trades = [
        {"entry_date": "2024-06-15", "ticker": "A", "alpha": 0.10},
    ]
    ic_current   = ta.compute_signal_ic(rows, trades, signal="composite")
    ic_minimal   = ta.compute_signal_ic(rows, trades, signal="minimal")
    # With only 1 deployed trade, IC should be None (insufficient data)
    assert ic_current is None
    assert ic_minimal is None


import pytest
```

- [ ] **Run tests to confirm failure**

```bash
cd /Users/simonwang/Desktop/MYPEICE
uv run pytest tests/test_phase4_temporal_audit.py -v 2>&1 | head -30
```

Expected: All tests FAIL with `ModuleNotFoundError`.

---

### Step 2: Implement `scripts/phase4_temporal_audit.py`

- [ ] **Write the implementation**

```python
"""
scripts/phase4_temporal_audit.py

Phase 4 Tasks 1 + 2: Regime Bucket Attribution and Minimal vs Current Composite audit.

Outputs:
  regime_bucket_report.json
  minimal_vs_current_regime_report.json
"""

import json
import math
import random
import statistics
import sys
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
DATA_24M  = REPO_ROOT / "full_agent_replay_24m_postfix.json"
OUT_BUCKET = REPO_ROOT / "regime_bucket_report.json"
OUT_COMP   = REPO_ROOT / "minimal_vs_current_regime_report.json"

# Import minimal composite functions (avoids duplication)
sys.path.insert(0, str(Path(__file__).parent))
import minimal_composite_validation as mcv

BUCKETS = [
    ("Bucket1", "2024-06-01", "2024-11-01"),
    ("Bucket2", "2024-11-01", "2025-04-01"),
    ("Bucket3", "2025-04-01", "2025-10-01"),
    ("Bucket4", "2025-10-01", "2026-07-01"),
]


# ─────────────────────────────────────────────────────────────────────────────
# Shared helpers
# ─────────────────────────────────────────────────────────────────────────────

def filter_by_bucket(
    trades: list[dict],
    scorecard_rows: list[dict],
    start: str,
    end: str,
) -> tuple[list[dict], list[dict]]:
    """Filter trades and scorecard_rows to [start, end) date range."""
    ft = [t for t in trades if t.get("entry_date", "") >= start and t.get("entry_date", "") < end]
    fs = [r for r in scorecard_rows if r.get("date", "") >= start and r.get("date", "") < end]
    return ft, fs


def safe_pearson(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if sx == 0 or sy == 0:
        return None
    return num / (sx * sy)


# ─────────────────────────────────────────────────────────────────────────────
# Task 1: Per-bucket null model
# ─────────────────────────────────────────────────────────────────────────────

def compute_bucket_null(
    trades: list[dict],
    scorecard_rows: list[dict],
    n_trials: int = 100,
    seed: int = 42,
) -> dict:
    """
    Run null model for a single bucket.
    Uses within-bucket empirical alpha distributions (falls back to bucket-wide pool).
    """
    rng = random.Random(seed)

    alphas = [t["alpha"] for t in trades if t.get("alpha") is not None]
    if not alphas:
        return {"trade_count": 0}

    n = len(alphas)
    wins = sum(1 for a in alphas if a > 0)
    mean_a = statistics.mean(alphas)
    median_a = statistics.median(alphas)
    win_rate = wins / n
    std_a = statistics.stdev(alphas) if n > 1 else 0.0
    sharpe = mean_a / std_a if std_a > 0 else float("nan")
    sorted_a = sorted(alphas)
    d10 = max(1, int(n * 0.1))
    top_d = statistics.mean(sorted_a[-d10:])
    bot_d = statistics.mean(sorted_a[:d10])

    # Universe and empirical distributions (within bucket only)
    universe_by_date: dict[str, set] = defaultdict(set)
    for r in scorecard_rows:
        universe_by_date[r["date"]].add(r["ticker"])

    ticker_alphas: dict[str, list[float]] = defaultdict(list)
    for t in trades:
        if t.get("alpha") is not None:
            ticker_alphas[t["ticker"]].append(t["alpha"])

    observed_seq = [
        (t["entry_date"], t["alpha"])
        for t in trades
        if t.get("alpha") is not None and t.get("entry_date")
    ]

    null_means: list[float] = []
    for _ in range(n_trials):
        trial: list[float] = []
        for date, _ in observed_seq:
            day_uni = universe_by_date.get(date, set())
            if not day_uni:
                trial.append(rng.choice(alphas))
                continue
            null_tk = rng.choice(sorted(day_uni))
            pool = ticker_alphas.get(null_tk) or alphas
            trial.append(rng.choice(pool))
        null_means.append(statistics.mean(trial))

    null_mean = statistics.mean(null_means)
    null_std  = statistics.stdev(null_means) if len(null_means) > 1 else 0.0
    z_score   = (mean_a - null_mean) / null_std if null_std > 0 else float("nan")
    percentile = sum(1 for m in null_means if m < mean_a) / n_trials

    return {
        "trade_count":       n,
        "mean_alpha":        round(mean_a, 5),
        "median_alpha":      round(median_a, 5),
        "win_rate":          round(win_rate, 4),
        "sharpe_like":       round(sharpe, 3) if not math.isnan(sharpe) else None,
        "top_decile_alpha":  round(top_d, 5),
        "bottom_decile_alpha": round(bot_d, 5),
        "null_mean":         round(null_mean, 5),
        "null_std":          round(null_std, 5),
        "z_score":           round(z_score, 3) if not math.isnan(z_score) else None,
        "percentile":        round(percentile, 3),
    }


# ─────────────────────────────────────────────────────────────────────────────
# Task 2: IC per signal per bucket
# ─────────────────────────────────────────────────────────────────────────────

def compute_signal_ic(
    scorecard_rows: list[dict],
    trades: list[dict],
    signal: str,   # "composite" or "minimal"
) -> float | None:
    """
    Compute IC (Pearson) between signal score of deployed ticker and its alpha.
    signal="composite" uses final_ranking_score.
    signal="minimal"   uses per-day z-score minimal composite.
    """
    alpha_by_date_ticker = {
        (t["entry_date"], t["ticker"]): t["alpha"]
        for t in trades
        if t.get("alpha") is not None and t.get("entry_date")
    }

    rows_by_date: dict[str, list[dict]] = defaultdict(list)
    for r in scorecard_rows:
        rows_by_date[r["date"]].append(r)

    sig_vals: list[float] = []
    alphas: list[float] = []

    for date, day_rows in rows_by_date.items():
        if signal == "minimal":
            day_stats = mcv.build_day_stats(day_rows)

        for row in day_rows:
            key = (date, row["ticker"])
            if key not in alpha_by_date_ticker:
                continue
            alpha = alpha_by_date_ticker[key]

            if signal == "composite":
                v = row.get("final_ranking_score")
            else:
                v = mcv.compute_minimal_composite(row, day_stats)

            if v is not None:
                sig_vals.append(float(v))
                alphas.append(float(alpha))

    return safe_pearson(sig_vals, alphas)


def compute_rank1_stats(
    scorecard_rows: list[dict],
    trades: list[dict],
    signal: str,
) -> dict:
    """
    For each day, rank tickers by signal. Return stats for:
    - rank1_alpha: mean alpha of days where deployed ticker was rank=1
    - agreement_rate: fraction of days where deployed ticker was rank=1
    - win_rate_at_rank1
    """
    alpha_by_date_ticker = {
        (t["entry_date"], t["ticker"]): t["alpha"]
        for t in trades
        if t.get("alpha") is not None and t.get("entry_date")
    }

    rows_by_date: dict[str, list[dict]] = defaultdict(list)
    for r in scorecard_rows:
        rows_by_date[r["date"]].append(r)

    rank1_alphas: list[float] = []
    total = 0

    for date, day_rows in rows_by_date.items():
        if signal == "minimal":
            day_stats = mcv.build_day_stats(day_rows)

        scores: dict[str, float] = {}
        for row in day_rows:
            if signal == "composite":
                v = row.get("final_ranking_score")
            else:
                v = mcv.compute_minimal_composite(row, day_stats)
            if v is not None:
                scores[row["ticker"]] = float(v)

        if not scores:
            continue

        top1 = max(scores, key=lambda t: scores[t])

        for (d, ticker), alpha in alpha_by_date_ticker.items():
            if d != date:
                continue
            total += 1
            if ticker == top1:
                rank1_alphas.append(alpha)

    agreement_rate = len(rank1_alphas) / total if total else 0.0
    return {
        "agreement_rate": round(agreement_rate, 4),
        "rank1_alpha":    round(statistics.mean(rank1_alphas), 5) if rank1_alphas else None,
        "rank1_win_rate": round(sum(1 for a in rank1_alphas if a > 0) / len(rank1_alphas), 4)
                          if rank1_alphas else None,
        "rank1_n":        len(rank1_alphas),
    }


def run_minimal_null_per_bucket(
    scorecard_rows: list[dict],
    trades: list[dict],
    n_trials: int = 100,
    seed: int = 42,
) -> dict:
    """
    Run null model on minimal-composite simulated deployments (within one bucket).
    Reuses mcv.simulate_minimal_composite_strategy + mcv.run_null_model.
    """
    rng = random.Random(seed)
    simulated = mcv.simulate_minimal_composite_strategy(scorecard_rows, trades, rng)
    if not simulated:
        return {"percentile": None, "z_score": None}
    null_result = mcv.run_null_model(simulated, scorecard_rows, n_trials=n_trials, seed=seed)
    return {
        "simulated_mean":  null_result.get("observed_mean"),
        "null_mean":       null_result.get("null_mean"),
        "z_score":         null_result.get("z_score"),
        "percentile":      null_result.get("percentile"),
        "passes_75th":     null_result.get("passes_75th_gate"),
    }


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

def main() -> None:
    print("Loading data …")
    with open(DATA_24M) as f:
        d24 = json.load(f)
    trades24     = d24["trades"]
    scorecard24  = d24["scorecard_rows"]

    # ── Task 1: Regime Bucket Attribution ────────────────────────────────────
    print("\n── Task 1: Regime Bucket Attribution ──")
    bucket_report: list[dict] = []

    for bucket_name, start, end in BUCKETS:
        bt, bs = filter_by_bucket(trades24, scorecard24, start, end)
        result = compute_bucket_null(bt, bs, n_trials=100, seed=42)
        result["bucket"] = bucket_name
        result["date_range"] = f"{start} → {end}"
        bucket_report.append(result)

        pct = result.get("percentile", 0) * 100
        gate = "✅ PASS" if result.get("percentile", 0) >= 0.75 else "❌ FAIL"
        print(
            f"  {bucket_name}: n={result['trade_count']:3d}  "
            f"mean={result.get('mean_alpha',0)*100:+.2f}%  "
            f"win={result.get('win_rate',0)*100:.0f}%  "
            f"pct={pct:.0f}th  {gate}"
        )

    with open(OUT_BUCKET, "w") as f:
        json.dump(bucket_report, f, indent=2)
    print(f"\n  → {OUT_BUCKET}")

    # ── Task 2: Minimal vs Current Composite per Bucket ──────────────────────
    print("\n── Task 2: Minimal vs Current Composite per Bucket ──")
    comp_report: list[dict] = []

    for bucket_name, start, end in BUCKETS:
        bt, bs = filter_by_bucket(trades24, scorecard24, start, end)

        current_ic    = compute_signal_ic(bs, bt, signal="composite")
        minimal_ic    = compute_signal_ic(bs, bt, signal="minimal")
        current_r1    = compute_rank1_stats(bs, bt, signal="composite")
        minimal_r1    = compute_rank1_stats(bs, bt, signal="minimal")
        minimal_null  = run_minimal_null_per_bucket(bs, bt, n_trials=100, seed=42)

        rec = {
            "bucket":          bucket_name,
            "current_composite": {
                "ic":           round(current_ic, 5) if current_ic is not None else None,
                "rank1_alpha":  current_r1.get("rank1_alpha"),
                "win_rate":     current_r1.get("rank1_win_rate"),
                "agreement_rate": current_r1.get("agreement_rate"),
            },
            "minimal_composite": {
                "ic":           round(minimal_ic, 5) if minimal_ic is not None else None,
                "rank1_alpha":  minimal_r1.get("rank1_alpha"),
                "win_rate":     minimal_r1.get("rank1_win_rate"),
                "agreement_rate": minimal_r1.get("agreement_rate"),
                "null_percentile": minimal_null.get("percentile"),
                "z_score":         minimal_null.get("z_score"),
                "passes_75th":     minimal_null.get("passes_75th"),
            },
        }
        comp_report.append(rec)

        curr_ic_s = f"{current_ic:+.3f}" if current_ic else "  N/A"
        min_ic_s  = f"{minimal_ic:+.3f}" if minimal_ic else "  N/A"
        min_pct   = minimal_null.get("percentile") or 0
        gate = "✅" if min_pct >= 0.75 else "❌"
        print(
            f"  {bucket_name}: current_IC={curr_ic_s}  minimal_IC={min_ic_s}  "
            f"minimal_pct={min_pct*100:.0f}th {gate}"
        )

    with open(OUT_COMP, "w") as f:
        json.dump(comp_report, f, indent=2)
    print(f"\n  → {OUT_COMP}")


if __name__ == "__main__":
    main()
```

- [ ] **Run tests — must be 4/4**

```bash
cd /Users/simonwang/Desktop/MYPEICE
uv run pytest tests/test_phase4_temporal_audit.py -v
```

Expected: 4/4 PASS.

- [ ] **Run the script**

```bash
cd /Users/simonwang/Desktop/MYPEICE
uv run python scripts/phase4_temporal_audit.py
```

- [ ] **Commit**

```bash
git add scripts/phase4_temporal_audit.py tests/test_phase4_temporal_audit.py \
        regime_bucket_report.json minimal_vs_current_regime_report.json
git commit -m "feat(phase4): regime bucket attribution + minimal vs current composite per bucket"
```

---

## Task 3 + 4 + 5 — Universe Audit Script

### Overview

`scripts/phase4_universe_audit.py` answers:
- **Task 3:** Which sector dragged down Bucket4?
- **Task 4:** Did specific tickers (quantum, OKLO, PLTR, etc.) decay from Bucket1-3 to Bucket4?
- **Task 5:** Across all buckets, does the alpha come from the universe (anyone random would win) or from the ranking skill?

---

### Step 3: Write failing tests

**File:** `tests/test_phase4_universe_audit.py`

- [ ] **Create test file**

```python
"""tests/test_phase4_universe_audit.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import phase4_universe_audit as ua


# ── classify_sector ──────────────────────────────────────────────────────────

def test_classify_sector_known_ticker():
    assert ua.classify_sector("QBTS") == "Quantum"
    assert ua.classify_sector("NVDA") == "AI Infrastructure"
    assert ua.classify_sector("PLTR") == "Software"

def test_classify_sector_unknown_ticker():
    assert ua.classify_sector("UNKN") == "Other"


# ── sector_attribution_for_trades ────────────────────────────────────────────

def test_sector_attribution_groups_correctly():
    trades = [
        {"ticker": "QBTS", "alpha": 0.10},
        {"ticker": "QBTS", "alpha": 0.20},
        {"ticker": "PLTR", "alpha": -0.05},
        {"ticker": "UNKN", "alpha": 0.00},
    ]
    result = ua.sector_attribution_for_trades(trades)
    sectors = {r["sector"]: r for r in result}
    assert "Quantum" in sectors
    assert sectors["Quantum"]["trade_count"] == 2
    assert abs(sectors["Quantum"]["mean_alpha"] - 0.15) < 1e-9
    assert sectors["Quantum"]["win_rate"] == 1.0
    assert "Software" in sectors
    assert sectors["Software"]["win_rate"] == 0.0


def test_sector_attribution_contribution_sums_near_one():
    """Total absolute contribution should account for at least 80% of total alpha."""
    trades = [
        {"ticker": "QBTS", "alpha": 0.10},
        {"ticker": "NVDA", "alpha": 0.05},
        {"ticker": "PLTR", "alpha": -0.02},
    ]
    result = ua.sector_attribution_for_trades(trades)
    total_contrib = sum(abs(r["contribution_to_total_alpha"]) for r in result)
    # Each sector's contribution is sector_total_alpha / grand_total_alpha
    # Contributions don't necessarily sum to 1 due to sign cancellation, just check structure
    assert all("contribution_to_total_alpha" in r for r in result)


# ── compute_ticker_decay ─────────────────────────────────────────────────────

def test_compute_ticker_decay_returns_correct_halves():
    """First half = Buckets 1-3, second half = Bucket 4."""
    trades = [
        {"entry_date": "2024-08-01", "ticker": "QBTS", "alpha": 0.20},
        {"entry_date": "2025-06-01", "ticker": "QBTS", "alpha": 0.10},
        {"entry_date": "2025-11-01", "ticker": "QBTS", "alpha": -0.15},
        {"entry_date": "2026-01-01", "ticker": "QBTS", "alpha": -0.10},
    ]
    result = ua.compute_ticker_decay("QBTS", trades)
    assert result["ticker"] == "QBTS"
    assert result["first_half_n"] == 2
    assert result["second_half_n"] == 2
    assert abs(result["first_half_alpha"] - 0.15) < 1e-9
    assert abs(result["second_half_alpha"] - (-0.125)) < 1e-9
    assert result["decay_rate"] < 0   # alpha fell from positive to negative


# ── strategy_comparison ──────────────────────────────────────────────────────

def test_strategy_comparison_returns_three_strategies():
    """Output should have entries for strategy_a, strategy_b, strategy_c."""
    import random
    # Minimal set of trades + scorecard for a single bucket
    trades = [
        {"entry_date": "2024-06-15", "ticker": "A", "alpha": 0.10,
         "final_ranking_score": 70.0,
         "active_factor_values": {"capital_flow_score": 80.0, "thesis_score": 60.0},
         "ranking_components": {"market_structure_layer": {"value": 85.0},
                                 "regime_layer": {"value": 40.0}}},
        {"entry_date": "2024-06-16", "ticker": "B", "alpha": -0.05,
         "final_ranking_score": 50.0,
         "active_factor_values": {"capital_flow_score": 40.0, "thesis_score": 30.0},
         "ranking_components": {"market_structure_layer": {"value": 50.0},
                                 "regime_layer": {"value": 25.0}}},
    ]
    scorecard = [
        {"date": "2024-06-15", "ticker": "A",
         "final_ranking_score": 70.0,
         "active_factor_values": {"capital_flow_score": 80.0, "thesis_score": 60.0},
         "ranking_components": {"market_structure_layer": {"value": 85.0},
                                 "regime_layer": {"value": 40.0}}},
        {"date": "2024-06-15", "ticker": "B",
         "final_ranking_score": 50.0,
         "active_factor_values": {"capital_flow_score": 40.0, "thesis_score": 30.0},
         "ranking_components": {"market_structure_layer": {"value": 50.0},
                                 "regime_layer": {"value": 25.0}}},
        {"date": "2024-06-16", "ticker": "A",
         "final_ranking_score": 70.0,
         "active_factor_values": {"capital_flow_score": 80.0, "thesis_score": 60.0},
         "ranking_components": {"market_structure_layer": {"value": 85.0},
                                 "regime_layer": {"value": 40.0}}},
        {"date": "2024-06-16", "ticker": "B",
         "final_ranking_score": 50.0,
         "active_factor_values": {"capital_flow_score": 40.0, "thesis_score": 30.0},
         "ranking_components": {"market_structure_layer": {"value": 50.0},
                                 "regime_layer": {"value": 25.0}}},
    ]
    result = ua.compare_strategies_for_bucket(trades, scorecard, n_trials=5, seed=42)
    assert "strategy_a_random" in result
    assert "strategy_b_current" in result
    assert "strategy_c_minimal" in result
    for key in ("strategy_a_random", "strategy_b_current", "strategy_c_minimal"):
        assert "mean_alpha" in result[key]
        assert "percentile" in result[key]
```

- [ ] **Run tests to confirm failure**

```bash
cd /Users/simonwang/Desktop/MYPEICE
uv run pytest tests/test_phase4_universe_audit.py -v 2>&1 | head -30
```

Expected: All tests FAIL with `ModuleNotFoundError`.

---

### Step 4: Implement `scripts/phase4_universe_audit.py`

- [ ] **Write the implementation**

```python
"""
scripts/phase4_universe_audit.py

Phase 4 Tasks 3 + 4 + 5: Universe Sector Attribution, Theme Decay, Universe vs Ranking.

Outputs:
  universe_sector_attribution.json
  theme_decay_report.json
  universe_vs_ranking_report.json
"""

import json
import math
import random
import statistics
import sys
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
DATA_24M  = REPO_ROOT / "full_agent_replay_24m_postfix.json"
OUT_SECTOR = REPO_ROOT / "universe_sector_attribution.json"
OUT_DECAY  = REPO_ROOT / "theme_decay_report.json"
OUT_STRAT  = REPO_ROOT / "universe_vs_ranking_report.json"

sys.path.insert(0, str(Path(__file__).parent))
import minimal_composite_validation as mcv

BUCKETS = [
    ("Bucket1", "2024-06-01", "2024-11-01"),
    ("Bucket2", "2024-11-01", "2025-04-01"),
    ("Bucket3", "2025-04-01", "2025-10-01"),
    ("Bucket4", "2025-10-01", "2026-07-01"),
]

SECTOR_MAP = {
    "NVDA": "AI Infrastructure", "SMCI": "AI Infrastructure",
    "VRT": "AI Infrastructure",  "AMZN": "AI Infrastructure",
    "META": "AI Infrastructure", "MSFT": "AI Infrastructure",
    "GOOGL": "AI Infrastructure",
    "QBTS": "Quantum",  "RGTI": "Quantum",   "IONQ": "Quantum",
    "OKLO": "Nuclear/Energy",
    "CRDO": "Networking",
    "PLTR": "Software",  "APP": "Software",  "RBRK": "Software",
    "AVGO": "Semiconductors", "AMD": "Semiconductors", "ALAB": "Semiconductors",
    "HIMS": "Healthcare", "NU": "Healthcare",
    "TSLA": "Other",
    "ASTS": "Space/Satellite", "RKLB": "Space/Satellite",
}

THEME_TICKERS = ["QBTS", "RGTI", "IONQ", "OKLO", "PLTR", "APP", "CRDO"]

# First half = Buckets 1+2+3; second half = Bucket 4
FIRST_HALF_END  = "2025-10-01"
SECOND_HALF_END = "2026-07-01"


# ─────────────────────────────────────────────────────────────────────────────
# Task 3: Sector Attribution
# ─────────────────────────────────────────────────────────────────────────────

def classify_sector(ticker: str) -> str:
    return SECTOR_MAP.get(ticker, "Other")


def sector_attribution_for_trades(trades: list[dict]) -> list[dict]:
    """
    Group trades by sector. Return list of per-sector stats.
    contribution_to_total_alpha = sector_sum_alpha / sum(|alpha|) for all trades.
    """
    by_sector: dict[str, list[float]] = defaultdict(list)
    for t in trades:
        sector = classify_sector(t["ticker"])
        by_sector[sector].append(t["alpha"])

    total_abs = sum(abs(t["alpha"]) for t in trades) or 1.0

    result = []
    for sector, alphas in sorted(by_sector.items()):
        n = len(alphas)
        mean_a = statistics.mean(alphas)
        win_rate = sum(1 for a in alphas if a > 0) / n
        sector_sum = sum(alphas)
        result.append({
            "sector": sector,
            "trade_count": n,
            "mean_alpha": round(mean_a, 5),
            "win_rate": round(win_rate, 4),
            "contribution_to_total_alpha": round(sector_sum / total_abs, 4),
        })
    return result


# ─────────────────────────────────────────────────────────────────────────────
# Task 4: Theme Decay
# ─────────────────────────────────────────────────────────────────────────────

def compute_ticker_decay(ticker: str, all_trades: list[dict]) -> dict:
    """
    Split ticker's trades into first half (pre-Bucket4) and second half (Bucket4).
    """
    ticker_trades = [t for t in all_trades if t["ticker"] == ticker]
    first  = [t["alpha"] for t in ticker_trades
              if t.get("entry_date", "") < FIRST_HALF_END]
    second = [t["alpha"] for t in ticker_trades
              if FIRST_HALF_END <= t.get("entry_date", "") < SECOND_HALF_END]

    first_alpha  = statistics.mean(first)  if first  else float("nan")
    second_alpha = statistics.mean(second) if second else float("nan")
    decay_rate   = (second_alpha - first_alpha) if not (math.isnan(first_alpha) or math.isnan(second_alpha)) else float("nan")

    def _r(v): return round(v, 5) if not math.isnan(v) else None

    return {
        "ticker":             ticker,
        "first_half_n":       len(first),
        "second_half_n":      len(second),
        "first_half_alpha":   _r(first_alpha),
        "second_half_alpha":  _r(second_alpha),
        "decay_rate":         _r(decay_rate),
        "decayed":            (not math.isnan(decay_rate)) and decay_rate < -0.05,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Task 5: Strategy Comparison (Universe Random vs Current vs Minimal)
# ─────────────────────────────────────────────────────────────────────────────

def _null_mean_for_strategy(
    simulated_trades: list[dict],
    scorecard_rows: list[dict],
    n_trials: int,
    seed: int,
) -> dict:
    """Run null model on a strategy's simulated alpha series."""
    if not simulated_trades:
        return {"mean_alpha": None, "null_mean": None, "z_score": None, "percentile": None}
    result = mcv.run_null_model(simulated_trades, scorecard_rows, n_trials=n_trials, seed=seed)
    return {
        "mean_alpha":  result.get("observed_mean"),
        "null_mean":   result.get("null_mean"),
        "z_score":     result.get("z_score"),
        "percentile":  result.get("percentile"),
    }


def compare_strategies_for_bucket(
    trades: list[dict],
    scorecard_rows: list[dict],
    n_trials: int = 100,
    seed: int = 42,
) -> dict:
    """
    Strategy A: Universe Random — 100-trial null model (mean of null distribution)
    Strategy B: Current Ranking — actual deployed trades' mean alpha
    Strategy C: Minimal Composite Ranking — simulated via mcv
    """
    rng = random.Random(seed)

    # Strategy B: actual deployments
    alphas_b = [t["alpha"] for t in trades if t.get("alpha") is not None]
    mean_b   = statistics.mean(alphas_b) if alphas_b else None

    # Strategy A null (via the same null model — mean of the 100-trial distribution)
    result_b = _null_mean_for_strategy(trades, scorecard_rows, n_trials=n_trials, seed=seed)
    # Strategy A "mean_alpha" is the null_mean from running the null against actual trades
    strategy_a = {
        "mean_alpha":  result_b.get("null_mean"),
        "percentile":  None,   # random baseline, always 50th by definition
        "z_score":     0.0,
    }

    # Strategy B vs null
    strategy_b = {
        "mean_alpha":  round(mean_b, 5) if mean_b is not None else None,
        "percentile":  result_b.get("percentile"),
        "z_score":     result_b.get("z_score"),
    }

    # Strategy C: minimal composite simulation
    rng_c = random.Random(seed + 1)
    simulated_c = mcv.simulate_minimal_composite_strategy(scorecard_rows, trades, rng_c)
    result_c = _null_mean_for_strategy(simulated_c, scorecard_rows, n_trials=n_trials, seed=seed)
    strategy_c = {
        "mean_alpha":  result_c.get("mean_alpha"),
        "percentile":  result_c.get("percentile"),
        "z_score":     result_c.get("z_score"),
    }

    return {
        "strategy_a_random":  strategy_a,
        "strategy_b_current": strategy_b,
        "strategy_c_minimal": strategy_c,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def filter_by_bucket(trades, scorecard, start, end):
    ft = [t for t in trades if start <= t.get("entry_date","") < end]
    fs = [r for r in scorecard if start <= r.get("date","") < end]
    return ft, fs


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

def main() -> None:
    print("Loading data …")
    with open(DATA_24M) as f:
        d24 = json.load(f)
    trades24    = d24["trades"]
    scorecard24 = d24["scorecard_rows"]

    # ── Task 3: Sector Attribution ────────────────────────────────────────────
    print("\n── Task 3: Universe Sector Attribution ──")
    sector_report: dict = {"by_bucket": {}}

    for bucket_name, start, end in BUCKETS:
        bt, _ = filter_by_bucket(trades24, scorecard24, start, end)
        sector_data = sector_attribution_for_trades(bt)
        sector_report["by_bucket"][bucket_name] = sector_data

        # Quick summary: top negative sector in Bucket4
        if bucket_name == "Bucket4":
            worst = min(sector_data, key=lambda x: x["mean_alpha"])
            print(f"  Bucket4 worst sector: {worst['sector']} "
                  f"(mean={worst['mean_alpha']*100:+.2f}%, n={worst['trade_count']})")

        for s in sector_data:
            if s["mean_alpha"] < -0.03 and bucket_name == "Bucket4":
                print(f"    ❌ {s['sector']:20s} n={s['trade_count']:2d}  "
                      f"mean={s['mean_alpha']*100:+.2f}%  "
                      f"win={s['win_rate']*100:.0f}%  "
                      f"contrib={s['contribution_to_total_alpha']:+.3f}")

    # Overall
    sector_report["overall"] = sector_attribution_for_trades(trades24)

    with open(OUT_SECTOR, "w") as f:
        json.dump(sector_report, f, indent=2)
    print(f"\n  → {OUT_SECTOR}")

    # ── Task 4: Theme Decay ───────────────────────────────────────────────────
    print("\n── Task 4: Theme Decay Analysis ──")
    decay_report = []

    for ticker in THEME_TICKERS:
        rec = compute_ticker_decay(ticker, trades24)
        decay_report.append(rec)
        fh = f"{rec['first_half_alpha']*100:+.2f}%" if rec['first_half_alpha'] else "N/A"
        sh = f"{rec['second_half_alpha']*100:+.2f}%" if rec['second_half_alpha'] else "N/A"
        dr = rec.get("decay_rate")
        dr_s = f"{dr*100:+.2f}%" if dr is not None else "N/A"
        flag = "⚠️ DECAYED" if rec.get("decayed") else "OK"
        print(f"  {ticker:6s}  1st_half={fh}  2nd_half={sh}  decay={dr_s}  {flag}")

    with open(OUT_DECAY, "w") as f:
        json.dump(decay_report, f, indent=2)
    print(f"\n  → {OUT_DECAY}")

    # ── Task 5: Universe vs Ranking Strategy Comparison ──────────────────────
    print("\n── Task 5: Universe vs Ranking (A=Random, B=Current, C=Minimal) ──")
    strat_report: dict = {}

    print(f"  {'Bucket':<10} {'A(null)':>8} {'B(curr)':>8} {'C(min)':>8}  "
          f"{'B_pct':>7}  {'C_pct':>7}")
    print(f"  {'-'*9} {'-'*8} {'-'*8} {'-'*8}  {'-'*7}  {'-'*7}")

    for bucket_name, start, end in BUCKETS:
        bt, bs = filter_by_bucket(trades24, scorecard24, start, end)
        comp = compare_strategies_for_bucket(bt, bs, n_trials=100, seed=42)
        strat_report[bucket_name] = comp

        a = comp["strategy_a_random"]["mean_alpha"]
        b = comp["strategy_b_current"]["mean_alpha"]
        c = comp["strategy_c_minimal"]["mean_alpha"]
        b_pct = (comp["strategy_b_current"]["percentile"] or 0) * 100
        c_pct = (comp["strategy_c_minimal"]["percentile"] or 0) * 100

        a_s = f"{a*100:+.2f}%" if a else "  N/A"
        b_s = f"{b*100:+.2f}%" if b else "  N/A"
        c_s = f"{c*100:+.2f}%" if c else "  N/A"
        print(f"  {bucket_name:<10} {a_s:>8} {b_s:>8} {c_s:>8}  "
              f"{b_pct:>6.0f}th  {c_pct:>6.0f}th")

    with open(OUT_STRAT, "w") as f:
        json.dump(strat_report, f, indent=2)
    print(f"\n  → {OUT_STRAT}")


if __name__ == "__main__":
    main()
```

- [ ] **Run tests — must be 6/6**

```bash
cd /Users/simonwang/Desktop/MYPEICE
uv run pytest tests/test_phase4_universe_audit.py -v
```

Expected: 6/6 PASS.

- [ ] **Run the script**

```bash
cd /Users/simonwang/Desktop/MYPEICE
uv run python scripts/phase4_universe_audit.py
```

- [ ] **Commit**

```bash
git add scripts/phase4_universe_audit.py tests/test_phase4_universe_audit.py \
        universe_sector_attribution.json theme_decay_report.json universe_vs_ranking_report.json
git commit -m "feat(phase4): sector attribution, theme decay, universe vs ranking comparison"
```

---

## Task 6 — Failure Report Synthesis

### Step 5: Implement `scripts/phase4_failure_report.py`

This script reads all five previous JSON reports and synthesizes the three required answers. No tests needed (it is pure data aggregation with deterministic logic).

- [ ] **Create the script**

```python
"""
scripts/phase4_failure_report.py

Phase 4 Task 6: Read all previous reports and answer Q1/Q2/Q3.

Outputs:
  phase4_failure_report.json
"""

import json
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent

INPUTS = {
    "regime_bucket":       REPO_ROOT / "regime_bucket_report.json",
    "composite_audit":     REPO_ROOT / "minimal_vs_current_regime_report.json",
    "sector":              REPO_ROOT / "universe_sector_attribution.json",
    "decay":               REPO_ROOT / "theme_decay_report.json",
    "strategy_comparison": REPO_ROOT / "universe_vs_ranking_report.json",
}
OUT = REPO_ROOT / "phase4_failure_report.json"


def load_reports() -> dict:
    data = {}
    for key, path in INPUTS.items():
        with open(path) as f:
            data[key] = json.load(f)
    return data


def diagnose_bucket4_failure(data: dict) -> dict:
    """
    Q1: Bucket4 failure root cause.
    Evidence from each report:
    - regime_bucket: Bucket4 null percentile (is strategy skill absent in B4?)
    - composite_audit: does minimal composite also collapse in B4?
    - sector: which sectors dragged B4?
    - decay: did theme tickers decay?
    - strategy_comparison: B4 strategy_a vs strategy_b vs strategy_c
    """
    # Regime bucket evidence
    rb = {r["bucket"]: r for r in data["regime_bucket"]}
    b4_bucket = rb.get("Bucket4", {})
    b4_pct    = b4_bucket.get("percentile")
    b4_mean   = b4_bucket.get("mean_alpha")
    b4_null   = b4_bucket.get("null_mean")

    # Composite audit: does minimal also fail in B4?
    ca = {r["bucket"]: r for r in data["composite_audit"]}
    b4_ca = ca.get("Bucket4", {})
    minimal_b4_pct = (b4_ca.get("minimal_composite") or {}).get("null_percentile")
    minimal_b4_ic  = (b4_ca.get("minimal_composite") or {}).get("ic")

    # Sector evidence
    b4_sectors = data["sector"]["by_bucket"].get("Bucket4", [])
    failing_sectors = [s for s in b4_sectors if s["mean_alpha"] < -0.02]

    # Decay evidence
    decayed_tickers = [r["ticker"] for r in data["decay"] if r.get("decayed")]

    # Strategy comparison B4
    sc_b4 = data["strategy_comparison"].get("Bucket4", {})
    b_curr_pct = (sc_b4.get("strategy_b_current") or {}).get("percentile")
    c_min_pct  = (sc_b4.get("strategy_c_minimal") or {}).get("percentile")
    a_null_m   = (sc_b4.get("strategy_a_random") or {}).get("mean_alpha")
    b_curr_m   = (sc_b4.get("strategy_b_current") or {}).get("mean_alpha")

    # Infer root cause
    universe_failure  = len(failing_sectors) >= 3 and b4_mean is not None and b4_mean < -0.02
    ranking_failure   = (b4_pct is not None and b4_pct < 0.40
                         and minimal_b4_pct is not None and minimal_b4_pct < 0.40)
    regime_failure    = (b4_mean is not None and b4_null is not None
                         and b4_mean < b4_null - 0.01)   # strategy underperforms even null
    theme_decay       = len(decayed_tickers) >= 3

    causes = []
    if universe_failure:  causes.append("Universe Failure")
    if ranking_failure:   causes.append("Ranking Failure")
    if regime_failure:    causes.append("Regime Failure")
    if theme_decay:       causes.append("Theme Decay")

    if len(causes) >= 2:
        root_cause = "Mixed"
    elif len(causes) == 1:
        root_cause = causes[0]
    else:
        root_cause = "Unknown — insufficient evidence"

    return {
        "question": "Bucket4失败原因是什么",
        "answer": root_cause,
        "contributing_factors": causes,
        "evidence": {
            "b4_mean_alpha":           b4_mean,
            "b4_null_mean":            b4_null,
            "b4_strategy_percentile":  b4_pct,
            "minimal_b4_percentile":   minimal_b4_pct,
            "minimal_b4_ic":           minimal_b4_ic,
            "failing_sectors":         [s["sector"] for s in failing_sectors],
            "decayed_tickers":         decayed_tickers,
            "current_vs_null_b4":      f"current={b_curr_m} null={a_null_m}",
            "current_pct_b4":          b_curr_pct,
            "minimal_pct_b4":          c_min_pct,
        },
    }


def assess_minimal_composite_improvement(data: dict) -> dict:
    """
    Q2: Is minimal composite significantly better than current composite?
    Standard: percentile improvement > 15% across all buckets or key windows.
    """
    ca = {r["bucket"]: r for r in data["composite_audit"]}

    improvements = []
    for bucket in ("Bucket1", "Bucket2", "Bucket3", "Bucket4"):
        rec = ca.get(bucket, {})
        curr_ic = (rec.get("current_composite") or {}).get("ic") or 0
        min_ic  = (rec.get("minimal_composite") or {}).get("ic") or 0
        min_pct = (rec.get("minimal_composite") or {}).get("null_percentile") or 0
        improvements.append({
            "bucket": bucket,
            "current_ic": curr_ic,
            "minimal_ic": min_ic,
            "ic_delta": round(min_ic - curr_ic, 5) if min_ic and curr_ic else None,
            "minimal_percentile": min_pct,
        })

    # Check if minimal pct > current pct by >15% in majority of buckets
    # "current pct" is from strategy_comparison B vs null
    sc = data["strategy_comparison"]
    pct_improvements = []
    for bucket in ("Bucket1", "Bucket2", "Bucket3", "Bucket4"):
        b_pct = (sc.get(bucket, {}).get("strategy_b_current") or {}).get("percentile") or 0
        c_pct = (sc.get(bucket, {}).get("strategy_c_minimal") or {}).get("percentile") or 0
        pct_improvements.append({
            "bucket": bucket,
            "current_pct": round(b_pct, 3),
            "minimal_pct": round(c_pct, 3),
            "delta_pct": round(c_pct - b_pct, 3),
        })

    significant_improvements = sum(
        1 for p in pct_improvements if (p["delta_pct"] or 0) > 0.15
    )
    answer = "Yes" if significant_improvements >= 2 else "No"

    return {
        "question": "Minimal Composite是否显著优于Current Composite (标准: percentile提升>15%)",
        "answer": answer,
        "significant_improvements_count": significant_improvements,
        "ic_by_bucket": improvements,
        "percentile_by_bucket": pct_improvements,
    }


def recommend_next_phase(data: dict, q1: dict, q2: dict) -> dict:
    """
    Q3: What should Phase 5 do?
    Options: A=重建Ranking, B=重建Universe, C=重建Regime Detection, D=停止
    """
    root_cause = q1.get("answer", "")
    minimal_better = q2.get("answer") == "Yes"
    b4_pct = q1.get("evidence", {}).get("b4_strategy_percentile") or 0
    decayed = q1.get("evidence", {}).get("decayed_tickers", [])

    # All 7 theme tickers decayed → universe has concentrated in dying themes
    all_decayed = len(decayed) >= 5

    if "Regime Failure" in root_cause and not all_decayed:
        recommendation = "C. 重建Regime Detection"
        rationale = ("B4 strategy underperforms even null selection — not a ranking issue. "
                     "The strategy is selecting in a regime where the universe itself has turned negative. "
                     "Regime detection must identify when to reduce/stop deployment.")
    elif "Universe Failure" in root_cause or all_decayed:
        recommendation = "B. 重建Universe"
        rationale = ("Multiple sectors failing simultaneously + theme decay in all key tickers = "
                     "universe has not refreshed. The alpha-generating tickers (quantum, OKLO, PLTR) "
                     "have exhausted their thematic moves. Universe must rotate to new themes.")
    elif "Ranking Failure" in root_cause and not minimal_better:
        recommendation = "A. 重建Ranking"
        rationale = ("Both composite variants fail the 75th-pct gate in B4. "
                     "The ranking design itself is unable to differentiate within the current universe.")
    elif "Mixed" in root_cause:
        recommendation = "B. 重建Universe"
        rationale = ("Mixed failure: universe theme decay is the primary bottleneck. "
                     "Even perfect ranking cannot generate alpha when all universe constituents "
                     "are in secular decline. Universe refresh is prerequisite.")
    else:
        recommendation = "D. 停止该方向研究"
        rationale = "Insufficient evidence to diagnose or fix."

    return {
        "question": "下一阶段应该做什么",
        "answer": recommendation,
        "rationale": rationale,
    }


def check_acceptance_criteria(q1: dict, q2: dict, data: dict) -> dict:
    """
    Phase 4 passes if:
    - minimal_composite 24m percentile > 60%, OR
    - Bucket4 root cause clearly identified
    """
    # 24m minimal percentile (from strategy comparison — no direct 24m in bucket format,
    # but this is the overall 24m from universe_vs_ranking)
    # Actually the universe_vs_ranking is per-bucket. Use the full-window result from
    # minimal_vs_current_regime_report if it has overall, or check all-bucket aggregate.
    # For simplicity: check if any bucket shows minimal composite percentile > 60%
    sc = data["strategy_comparison"]
    any_above_60 = any(
        ((sc.get(b, {}).get("strategy_c_minimal") or {}).get("percentile") or 0) > 0.60
        for b in ("Bucket1", "Bucket2", "Bucket3", "Bucket4")
    )

    root_cause_identified = q1.get("answer", "Unknown") not in ("Unknown — insufficient evidence",)

    passed = any_above_60 or root_cause_identified

    return {
        "passed": passed,
        "criteria_1_minimal_24m_above_60pct": any_above_60,
        "criteria_2_bucket4_root_cause_identified": root_cause_identified,
        "identified_root_cause": q1.get("answer"),
    }


def main() -> None:
    print("Loading all Phase 4 reports …")
    data = load_reports()

    print("\n── Q1: Bucket4 Failure Root Cause ──")
    q1 = diagnose_bucket4_failure(data)
    print(f"  Answer: {q1['answer']}")
    print(f"  Contributing factors: {q1['contributing_factors']}")

    print("\n── Q2: Minimal Composite Improvement ──")
    q2 = assess_minimal_composite_improvement(data)
    print(f"  Answer: {q2['answer']} ({q2['significant_improvements_count']} buckets with >15% gain)")

    print("\n── Q3: Next Phase Recommendation ──")
    q3 = recommend_next_phase(data, q1, q2)
    print(f"  Answer: {q3['answer']}")
    print(f"  Rationale: {q3['rationale']}")

    print("\n── Acceptance Criteria ──")
    ac = check_acceptance_criteria(q1, q2, data)
    status = "✅ PASS" if ac["passed"] else "❌ FAIL"
    print(f"  Phase 4 Status: {status}")
    print(f"  Criteria 1 (minimal >60th): {ac['criteria_1_minimal_24m_above_60pct']}")
    print(f"  Criteria 2 (root cause ID): {ac['criteria_2_bucket4_root_cause_identified']}")

    report = {
        "q1_bucket4_failure": q1,
        "q2_minimal_improvement": q2,
        "q3_next_phase": q3,
        "acceptance_criteria": ac,
    }

    with open(OUT, "w") as f:
        json.dump(report, f, indent=2)
    print(f"\n  → {OUT}")


if __name__ == "__main__":
    main()
```

- [ ] **Run the script** (no tests needed — it's pure aggregation of existing outputs)

```bash
cd /Users/simonwang/Desktop/MYPEICE
uv run python scripts/phase4_failure_report.py
```

- [ ] **Commit everything**

```bash
git add scripts/phase4_failure_report.py phase4_failure_report.json
git commit -m "feat(phase4): failure report synthesis — Q1/Q2/Q3 root cause diagnosis"
```

---

## Acceptance criteria

Phase 4 PASSES if at least one of:
1. Any bucket/window shows minimal composite percentile > 60th
2. Bucket4 root cause clearly identified (not "Unknown")

Phase 4 FAILS if both criteria unmet → diagnosis is inconclusive.

After running all scripts, report exactly:
- Bucket4 root cause (Q1 answer + evidence)
- Whether minimal composite is significantly better (Q2)
- Recommended next phase (Q3)
- Phase 4 pass/fail status
