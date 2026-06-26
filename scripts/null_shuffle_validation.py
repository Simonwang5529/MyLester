"""
null_shuffle_validation.py

Tests whether the strategy has non-random alpha across 3 windows (6m, 12m, 24m)
using 100 shuffle trials each.

Null model: for each deployment day, randomly pick any ticker from that day's
scored universe and draw from that ticker's empirical alpha distribution
(or the window-wide distribution if no history for that ticker).
"""

import json
import math
import random
import statistics
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
DATA_6M   = REPO_ROOT / "full_agent_replay_6m_postfix.json"
DATA_24M  = REPO_ROOT / "full_agent_replay_24m_postfix.json"
OUT_JSON  = REPO_ROOT / "null_shuffle_report.json"

CUTOFF_12M = "2025-06-06"   # entry_date >= this → 12m window


# ---------------------------------------------------------------------------
# Core null model
# ---------------------------------------------------------------------------

def run_null_model(trades, scorecard_rows, n_trials=100, seed=42):
    """
    trades: list of {ticker, entry_date, alpha, ...}
    scorecard_rows: list of {ticker, date, ...}

    Returns: dict with observed_mean_alpha, null_dist, percentile, z_score, p_value
    """
    rng = random.Random(seed)

    # Build universe per day (from scorecard_rows)
    universe_by_date = defaultdict(set)
    for r in scorecard_rows:
        universe_by_date[r["date"]].add(r["ticker"])

    # Build per-ticker alpha distribution (from trades)
    ticker_alphas = defaultdict(list)
    for t in trades:
        if t.get("alpha") is not None:
            ticker_alphas[t["ticker"]].append(t["alpha"])

    # Pool alpha for tickers with no history
    all_alphas = [t["alpha"] for t in trades if t.get("alpha") is not None]

    # Observed: sequence of (entry_date, alpha)
    observed_sequence = [
        (t["entry_date"], t["alpha"])
        for t in trades
        if t.get("alpha") is not None and t.get("entry_date")
    ]
    observed_mean = statistics.mean([x[1] for x in observed_sequence])

    # Null trials: for each day with a deployment, randomly pick from universe
    null_means = []
    for trial in range(n_trials):
        trial_alphas = []
        for entry_date, real_alpha in observed_sequence:
            day_universe = universe_by_date.get(entry_date, set())
            if not day_universe:
                # fallback: use window-wide distribution
                trial_alphas.append(rng.choice(all_alphas))
                continue
            # Randomly pick any ticker from the universe
            null_ticker = rng.choice(sorted(day_universe))
            # Draw from that ticker's empirical distribution
            pool = ticker_alphas.get(null_ticker, all_alphas)
            trial_alphas.append(rng.choice(pool))
        null_means.append(statistics.mean(trial_alphas))

    null_mean = statistics.mean(null_means)
    null_std  = statistics.stdev(null_means) if len(null_means) > 1 else 0.0
    z_score   = (observed_mean - null_mean) / null_std if null_std > 0 else float("nan")
    percentile = sum(1 for m in null_means if m < observed_mean) / n_trials
    # p-value (one-tailed: H1: strategy > null)
    p_value = 1 - percentile

    return {
        "observed_mean": round(observed_mean, 4),
        "null_mean":     round(null_mean, 4),
        "null_std":      round(null_std, 4),
        "z_score":       round(z_score, 3),
        "percentile":    round(percentile, 3),
        "p_value":       round(p_value, 3),
        "n_trades":      len(observed_sequence),
        "n_trials":      n_trials,
        "passes_75th_gate": percentile >= 0.75,
        "null_dist":     [round(m, 6) for m in null_means],
    }


# ---------------------------------------------------------------------------
# t-test vs H0: mean = 0
# ---------------------------------------------------------------------------

def t_test_vs_zero(alphas):
    n = len(alphas)
    m = statistics.mean(alphas)
    s = statistics.stdev(alphas)
    t = m / (s / math.sqrt(n))
    # Two-tailed p via normal approximation (erfc)
    p_two = math.erfc(abs(t) / math.sqrt(2))
    return {
        "t_stat":       round(t, 3),
        "p_two_tailed": round(p_two, 4),
        "n":            n,
    }


# ---------------------------------------------------------------------------
# Pretty-print one window result
# ---------------------------------------------------------------------------

def print_window(label, null_result, ttest_result):
    n        = null_result["n_trades"]
    obs      = null_result["observed_mean"] * 100
    nm       = null_result["null_mean"] * 100
    nstd     = null_result["null_std"] * 100
    z        = null_result["z_score"]
    pct      = null_result["percentile"] * 100
    pval     = null_result["p_value"]
    t        = ttest_result["t_stat"]
    tp       = ttest_result["p_two_tailed"]
    gate_txt = "PASS" if null_result["passes_75th_gate"] else "FAIL"

    print(f"=== {label} (n={n} trades) ===")
    print(f"  Observed mean alpha:  {obs:+.2f}%")
    print(f"  Null mean:            {nm:+.2f}% ± {nstd:.2f}%")
    print(f"  Z-score:              {z:+.3f}")
    print(f"  Percentile vs null:   {pct:.1f}%")
    print(f"  p-value (one-tailed): {pval:.3f}")
    print(f"  t-stat vs zero:       {t:+.3f}  (p={tp:.4f})")
    print(f"  Gate (≥75th pct):     {gate_txt}")
    print()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    # Load raw data
    with open(DATA_6M) as f:
        d6 = json.load(f)
    with open(DATA_24M) as f:
        d24 = json.load(f)

    trades6        = d6["trades"]
    scorecard6     = d6["scorecard_rows"]

    trades24       = d24["trades"]
    scorecard24    = d24["scorecard_rows"]

    # 12m subset: entry_date >= CUTOFF_12M from the 24m file
    trades12    = [t for t in trades24 if t.get("entry_date", "") >= CUTOFF_12M]
    scorecard12 = [r for r in scorecard24 if r.get("date", "") >= CUTOFF_12M]

    windows = [
        ("6m Window",  trades6,  scorecard6),
        ("12m Window", trades12, scorecard12),
        ("24m Window", trades24, scorecard24),
    ]

    report = {}
    for label, trades, scorecard in windows:
        null_result  = run_null_model(trades, scorecard, n_trials=100, seed=42)
        alphas       = [t["alpha"] for t in trades if t.get("alpha") is not None]
        ttest_result = t_test_vs_zero(alphas)
        print_window(label, null_result, ttest_result)
        key = label.split()[0].lower()   # "6m", "12m", "24m"
        report[key] = {
            "null_model": null_result,
            "t_test_vs_zero": ttest_result,
        }

    # Summary
    print("=" * 50)
    print("SUMMARY — 75th-percentile gate")
    for key in ("6m", "12m", "24m"):
        passes = report[key]["null_model"]["passes_75th_gate"]
        pct    = report[key]["null_model"]["percentile"] * 100
        status = "PASS" if passes else "FAIL"
        print(f"  {key:>4s}:  {status}  (percentile={pct:.1f}%)")
    print()

    # Save report
    with open(OUT_JSON, "w") as f:
        json.dump(report, f, indent=2)
    print(f"Report saved to {OUT_JSON}")


if __name__ == "__main__":
    main()
