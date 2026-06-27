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
    print("Loading data ...")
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
        result["date_range"] = f"{start} -> {end}"
        bucket_report.append(result)

        pct = result.get("percentile", 0) * 100
        gate = "PASS" if result.get("percentile", 0) >= 0.75 else "FAIL"
        print(
            f"  {bucket_name}: n={result['trade_count']:3d}  "
            f"mean={result.get('mean_alpha',0)*100:+.2f}%  "
            f"win={result.get('win_rate',0)*100:.0f}%  "
            f"pct={pct:.0f}th  {gate}"
        )

    with open(OUT_BUCKET, "w") as f:
        json.dump(bucket_report, f, indent=2)
    print(f"\n  -> {OUT_BUCKET}")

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
        gate = "PASS" if min_pct >= 0.75 else "FAIL"
        print(
            f"  {bucket_name}: current_IC={curr_ic_s}  minimal_IC={min_ic_s}  "
            f"minimal_pct={min_pct*100:.0f}th {gate}"
        )

    with open(OUT_COMP, "w") as f:
        json.dump(comp_report, f, indent=2)
    print(f"\n  -> {OUT_COMP}")


if __name__ == "__main__":
    main()
