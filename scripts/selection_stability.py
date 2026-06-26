#!/usr/bin/env python3
"""
Selection Stability Analysis
Measures whether the strategy's selections are stable and whether alpha is
genuinely distributed or concentrated in a few tickers/periods.
"""

import json
import math
import statistics
from collections import defaultdict
from datetime import datetime, timedelta
import itertools

DATA_FILE = "/Users/simonwang/Desktop/MYPEICE/full_agent_replay_24m_postfix.json"
OUTPUT_FILE = "/Users/simonwang/Desktop/MYPEICE/selection_stability_report.json"


# ─── helpers ──────────────────────────────────────────────────────────────────

def iso_week(date_str):
    d = datetime.strptime(date_str, "%Y-%m-%d")
    iso = d.isocalendar()
    return (iso[0], iso[1])  # (year, week)


def spearman_rho(x_rank, y_rank):
    """Spearman rank correlation given two aligned rank lists."""
    n = len(x_rank)
    if n < 2:
        return None
    d2 = sum((xi - yi) ** 2 for xi, yi in zip(x_rank, y_rank))
    return 1 - 6 * d2 / (n * (n ** 2 - 1))


def gini(values):
    """Gini coefficient for a list of non-negative values."""
    vals = sorted(v for v in values if v > 0)
    n = len(vals)
    if n == 0:
        return None
    cumsum = 0
    area_under = 0
    total = sum(vals)
    running = 0
    for i, v in enumerate(vals):
        running += v
        area_under += running / total
    # Gini = 1 - 2*(area under Lorenz) / n
    return 1 - 2 * area_under / n


def runs_test_z(signs):
    """
    Wald-Wolfowitz runs test z-statistic.
    signs: list of +1/-1
    Returns (z, n_runs, expected_runs)
    """
    n = len(signs)
    if n < 2:
        return None, None, None
    n1 = sum(1 for s in signs if s > 0)
    n2 = n - n1
    if n1 == 0 or n2 == 0:
        return None, None, None
    runs = 1
    for i in range(1, n):
        if signs[i] != signs[i - 1]:
            runs += 1
    mu = 2 * n1 * n2 / n + 1
    sigma2 = 2 * n1 * n2 * (2 * n1 * n2 - n) / (n ** 2 * (n - 1))
    if sigma2 <= 0:
        return None, runs, mu
    z = (runs - mu) / math.sqrt(sigma2)
    return z, runs, mu


# ─── load data ────────────────────────────────────────────────────────────────

with open(DATA_FILE) as f:
    data = json.load(f)

scorecard_rows = data["scorecard_rows"]
deployments = data["deployments"]
trades = data["trades"]

print(f"Loaded {len(scorecard_rows)} scorecard rows, {len(deployments)} deployments, {len(trades)} trades")

# ═══════════════════════════════════════════════════════════════════════════════
# A. Weekly Selection Overlap (Jaccard)
# ═══════════════════════════════════════════════════════════════════════════════

print("\n=== A. Weekly Selection Overlap (Jaccard) ===")

# Group by ISO week → top-3 tickers by final_ranking_score
week_to_rows = defaultdict(list)
for row in scorecard_rows:
    wk = iso_week(row["date"])
    week_to_rows[wk].append(row)

week_top3 = {}
for wk, rows in week_to_rows.items():
    sorted_rows = sorted(rows, key=lambda r: r["final_ranking_score"] or 0, reverse=True)
    # deduplicate by ticker (take best score per ticker in the week)
    seen = {}
    for r in sorted_rows:
        t = r["ticker"]
        if t not in seen:
            seen[t] = r["final_ranking_score"] or 0
    top3 = sorted(seen, key=lambda t: seen[t], reverse=True)[:3]
    week_top3[wk] = set(top3)

sorted_weeks = sorted(week_top3.keys())
jaccard_scores = []
for i in range(len(sorted_weeks) - 1):
    w1, w2 = sorted_weeks[i], sorted_weeks[i + 1]
    # only compare truly consecutive weeks
    d1 = datetime.fromisocalendar(w1[0], w1[1], 1)
    d2 = datetime.fromisocalendar(w2[0], w2[1], 1)
    if abs((d2 - d1).days) > 14:
        continue  # skip large gaps
    s1, s2 = week_top3[w1], week_top3[w2]
    union = s1 | s2
    inter = s1 & s2
    if union:
        jaccard_scores.append(len(inter) / len(union))

j_mean = statistics.mean(jaccard_scores) if jaccard_scores else float("nan")
j_std = statistics.stdev(jaccard_scores) if len(jaccard_scores) > 1 else float("nan")
j_min = min(jaccard_scores) if jaccard_scores else float("nan")
j_max = max(jaccard_scores) if jaccard_scores else float("nan")

if j_mean >= 0.5:
    j_interp = "High stability — top-3 overlap consistently > 50%"
elif j_mean >= 0.25:
    j_interp = "Moderate stability — partial overlap week-to-week"
else:
    j_interp = "Low stability — selections rotate frequently"

print(f"  Consecutive week Jaccard:  mean={j_mean:.3f}  std={j_std:.3f}  min={j_min:.3f}  max={j_max:.3f}")
print(f"  Interpretation: {j_interp}")

# ═══════════════════════════════════════════════════════════════════════════════
# B. Daily Rank Correlation (Spearman)
# ═══════════════════════════════════════════════════════════════════════════════

print("\n=== B. Daily Rank Correlation (Spearman) ===")

# Group by date → rank all tickers by final_ranking_score
date_to_ranked = {}
for row in scorecard_rows:
    dt = row["date"]
    if dt not in date_to_ranked:
        date_to_ranked[dt] = {}
    ticker = row["ticker"]
    score = row["final_ranking_score"] or 0
    if ticker not in date_to_ranked[dt] or score > date_to_ranked[dt][ticker]:
        date_to_ranked[dt][ticker] = score

sorted_dates = sorted(date_to_ranked.keys())
spearman_scores = []

for i in range(len(sorted_dates) - 1):
    d1, d2 = sorted_dates[i], sorted_dates[i + 1]
    # only truly consecutive trading days (gap ≤ 4 calendar days)
    dt1 = datetime.strptime(d1, "%Y-%m-%d")
    dt2 = datetime.strptime(d2, "%Y-%m-%d")
    if (dt2 - dt1).days > 4:
        continue

    common = sorted(set(date_to_ranked[d1].keys()) & set(date_to_ranked[d2].keys()))
    if len(common) < 3:
        continue

    scores1 = [date_to_ranked[d1][t] for t in common]
    scores2 = [date_to_ranked[d2][t] for t in common]

    # Convert to ranks (descending — higher score = rank 1)
    def to_ranks(vals):
        indexed = sorted(enumerate(vals), key=lambda x: -x[1])
        ranks = [0] * len(vals)
        for rank, (idx, _) in enumerate(indexed, 1):
            ranks[idx] = rank
        return ranks

    r1 = to_ranks(scores1)
    r2 = to_ranks(scores2)
    rho = spearman_rho(r1, r2)
    if rho is not None:
        spearman_scores.append(rho)

s_mean = statistics.mean(spearman_scores) if spearman_scores else float("nan")
s_std = statistics.stdev(spearman_scores) if len(spearman_scores) > 1 else float("nan")
s_min = min(spearman_scores) if spearman_scores else float("nan")

if s_mean >= 0.7:
    s_interp = "Strong rank persistence — model scores are stable day-to-day"
elif s_mean >= 0.4:
    s_interp = "Moderate rank persistence — partial ordering stability"
else:
    s_interp = "Low rank persistence — rankings shuffle significantly each day"

print(f"  Consecutive day Spearman:  mean={s_mean:.3f}  std={s_std:.3f}  min={s_min:.3f}")
print(f"  Interpretation: {s_interp}")

# ═══════════════════════════════════════════════════════════════════════════════
# C. Selection Concentration (HHI)
# ═══════════════════════════════════════════════════════════════════════════════

print("\n=== C. Selection Concentration (HHI) ===")

dep_counts = defaultdict(int)
for dep in deployments:
    dep_counts[dep["ticker"]] += 1

total_deps = sum(dep_counts.values())
n_unique_tickers = len(dep_counts)
uniform_hhi = 1 / n_unique_tickers if n_unique_tickers else float("nan")

hhi = sum((c / total_deps) ** 2 for c in dep_counts.values()) if total_deps else float("nan")

sorted_tickers = sorted(dep_counts.items(), key=lambda x: -x[1])
top5_share = sum(c for _, c in sorted_tickers[:5]) / total_deps if total_deps else float("nan")

print(f"  Deployed HHI: {hhi:.4f}  (uniform would be 1/{n_unique_tickers} = {uniform_hhi:.4f})")
print(f"  Top-5 ticker share: {top5_share * 100:.1f}%")
print("  Top ticker breakdown:")
for ticker, count in sorted_tickers[:10]:
    share = count / total_deps
    print(f"    {ticker}: {count} deployments ({share * 100:.1f}%)")

# ═══════════════════════════════════════════════════════════════════════════════
# D. Alpha Concentration Analysis
# ═══════════════════════════════════════════════════════════════════════════════

print("\n=== D. Alpha Concentration ===")

# ── By ticker ──
ticker_trades = defaultdict(list)
for t in trades:
    ticker_trades[t["ticker"]].append(t)

total_positive_alpha = sum(t["alpha"] for t in trades if t["alpha"] > 0)

ticker_stats = []
for ticker, tlist in ticker_trades.items():
    alphas_t = [t["alpha"] for t in tlist]
    wins = sum(1 for a in alphas_t if a > 0)
    pos_alpha = sum(a for a in alphas_t if a > 0)
    total_alpha = sum(alphas_t)
    mean_alpha = statistics.mean(alphas_t)
    win_rate = wins / len(tlist)
    alpha_share = pos_alpha / total_positive_alpha if total_positive_alpha else 0
    ticker_stats.append({
        "ticker": ticker,
        "n_trades": len(tlist),
        "total_alpha": total_alpha,
        "mean_alpha": mean_alpha,
        "win_rate": win_rate,
        "pos_alpha": pos_alpha,
        "alpha_share": alpha_share,
    })

ticker_stats.sort(key=lambda x: abs(x["total_alpha"]), reverse=True)

print("  By ticker (top 8 by absolute alpha contribution):")
for ts in ticker_stats[:8]:
    print(f"    {ts['ticker']:6s}: {ts['n_trades']:3d} trades, "
          f"mean_alpha={ts['mean_alpha'] * 100:+6.1f}%, "
          f"win_rate={ts['win_rate'] * 100:4.1f}%, "
          f"alpha_share={ts['alpha_share'] * 100:5.1f}%")

# ── By time period (4 equal buckets) ──
sorted_trades = sorted(trades, key=lambda t: t["entry_date"])
n = len(sorted_trades)
bucket_size = n // 4
buckets = [sorted_trades[i * bucket_size: (i + 1) * bucket_size] for i in range(3)]
buckets.append(sorted_trades[3 * bucket_size:])  # last bucket gets remainder

print("\n  By time period (4 equal buckets):")
period_stats = []
for i, bucket in enumerate(buckets):
    if not bucket:
        continue
    start = bucket[0]["entry_date"]
    end = bucket[-1]["entry_date"]
    alphas_b = [t["alpha"] for t in bucket]
    mean_a = statistics.mean(alphas_b)
    win_rate_b = sum(1 for a in alphas_b if a > 0) / len(alphas_b)
    print(f"    Bucket {i+1} ({start} to {end}): {len(bucket):3d} trades, "
          f"mean_alpha={mean_a * 100:+6.2f}%, win_rate={win_rate_b * 100:.1f}%")
    period_stats.append({
        "bucket": i + 1, "start": start, "end": end,
        "n_trades": len(bucket), "mean_alpha": mean_a, "win_rate": win_rate_b,
    })

# ── Alpha concentration: top-10% of trades → what share of positive alpha? ──
all_alphas = sorted([t["alpha"] for t in trades], reverse=True)
n_trades = len(all_alphas)
top10_idx = max(1, int(0.1 * n_trades))
top10_alpha = sum(a for a in all_alphas[:top10_idx] if a > 0)
top10_share_pct = top10_alpha / total_positive_alpha * 100 if total_positive_alpha else float("nan")

gini_coef = gini([t["alpha"] + 1 for t in trades])  # shift to avoid negatives for Gini

print(f"\n  Alpha concentration (top-10% trades → {top10_share_pct:.1f}% of positive alpha)")
print(f"  Gini coefficient (on alpha+1 distribution): {gini_coef:.3f}")

# ── Streak analysis ──
# Sort trades by entry_date
trade_signs = [1 if t["alpha"] > 0 else -1 for t in sorted_trades]

max_win_streak = max_loss_streak = 0
cur_win = cur_loss = 0
for s in trade_signs:
    if s > 0:
        cur_win += 1
        cur_loss = 0
    else:
        cur_loss += 1
        cur_win = 0
    max_win_streak = max(max_win_streak, cur_win)
    max_loss_streak = max(max_loss_streak, cur_loss)

z_stat, n_runs, exp_runs = runs_test_z(trade_signs)
if z_stat is not None:
    runs_interp = f"z={z_stat:.2f} ({'non-random clustering' if abs(z_stat) > 1.96 else 'consistent with random'})"
else:
    runs_interp = "insufficient data"

print(f"\n  Longest win streak:  {max_win_streak} trades")
print(f"  Longest loss streak: {max_loss_streak} trades")
print(f"  Runs test: {runs_interp}  (observed={n_runs}, expected={exp_runs:.1f})")

# ═══════════════════════════════════════════════════════════════════════════════
# SUMMARY
# ═══════════════════════════════════════════════════════════════════════════════

print("\n=== SUMMARY: Key Risks ===")

risks = []

# Jaccard check
if j_mean < 0.25:
    risks.append(f"HIGH selection churn: mean Jaccard {j_mean:.3f} — top-3 selections rotate almost entirely week-to-week.")
elif j_mean < 0.4:
    risks.append(f"MODERATE selection churn: mean Jaccard {j_mean:.3f} — limited consistency in top-3 picks.")

# HHI check
hhi_ratio = hhi / uniform_hhi if uniform_hhi else float("nan")
if hhi_ratio > 3:
    top3_tickers = [t for t, _ in sorted_tickers[:3]]
    risks.append(f"HIGH deployment concentration: HHI={hhi:.4f} is {hhi_ratio:.1f}x uniform. "
                 f"Top tickers: {', '.join(top3_tickers)}.")
elif hhi_ratio > 1.5:
    risks.append(f"MODERATE deployment concentration: HHI={hhi:.4f} is {hhi_ratio:.1f}x uniform.")

# Top-5 share
if top5_share > 0.6:
    risks.append(f"CONCENTRATION risk: top-5 tickers account for {top5_share * 100:.1f}% of all deployments.")

# Alpha from top-10% trades
if top10_share_pct > 80:
    risks.append(f"ALPHA concentration: top-10% of trades generate {top10_share_pct:.1f}% of positive alpha — tail-dependent.")
elif top10_share_pct > 60:
    risks.append(f"MODERATE alpha concentration: top-10% of trades generate {top10_share_pct:.1f}% of positive alpha.")

# Period dependence
if period_stats:
    mean_alphas_by_period = [p["mean_alpha"] for p in period_stats]
    best_period = max(period_stats, key=lambda p: p["mean_alpha"])
    worst_period = min(period_stats, key=lambda p: p["mean_alpha"])
    spread = best_period["mean_alpha"] - worst_period["mean_alpha"]
    if spread > 0.10:
        risks.append(
            f"TIME-PERIOD DEPENDENCE: Alpha ranges from {worst_period['mean_alpha'] * 100:+.1f}% "
            f"(Bucket {worst_period['bucket']}) to {best_period['mean_alpha'] * 100:+.1f}% "
            f"(Bucket {best_period['bucket']}). Spread={spread * 100:.1f}pp — regime sensitivity."
        )

# Streak check
if abs(z_stat or 0) > 1.96:
    risks.append(f"NON-RANDOM STREAKS: Runs test z={z_stat:.2f} suggests clustered wins/losses, not IID draws.")

if max_loss_streak >= 8:
    risks.append(f"DRAWDOWN RISK: Longest loss streak = {max_loss_streak} consecutive losing trades.")

if not risks:
    risks.append("No major concentration risks identified.")

for r in risks:
    print(f"  - {r}")

# ═══════════════════════════════════════════════════════════════════════════════
# Save JSON report
# ═══════════════════════════════════════════════════════════════════════════════

report = {
    "A_weekly_jaccard": {
        "mean": round(j_mean, 4),
        "std": round(j_std, 4),
        "min": round(j_min, 4),
        "max": round(j_max, 4),
        "n_pairs": len(jaccard_scores),
        "interpretation": j_interp,
    },
    "B_daily_spearman": {
        "mean": round(s_mean, 4),
        "std": round(s_std, 4),
        "min": round(s_min, 4),
        "n_pairs": len(spearman_scores),
        "interpretation": s_interp,
    },
    "C_selection_concentration": {
        "hhi": round(hhi, 6),
        "uniform_hhi": round(uniform_hhi, 6),
        "hhi_ratio_vs_uniform": round(hhi / uniform_hhi, 3) if uniform_hhi else None,
        "n_unique_tickers": n_unique_tickers,
        "top5_share_pct": round(top5_share * 100, 2),
        "top10_tickers": [
            {"ticker": t, "count": c, "share_pct": round(c / total_deps * 100, 2)}
            for t, c in sorted_tickers[:10]
        ],
    },
    "D_alpha_concentration": {
        "by_ticker_top8": [
            {
                "ticker": ts["ticker"],
                "n_trades": ts["n_trades"],
                "mean_alpha_pct": round(ts["mean_alpha"] * 100, 3),
                "win_rate_pct": round(ts["win_rate"] * 100, 1),
                "alpha_share_pct": round(ts["alpha_share"] * 100, 2),
                "total_alpha_pct": round(ts["total_alpha"] * 100, 3),
            }
            for ts in ticker_stats[:8]
        ],
        "by_time_period": period_stats,
        "top10pct_trades_positive_alpha_share_pct": round(top10_share_pct, 2),
        "gini_coefficient": round(gini_coef, 4) if gini_coef is not None else None,
        "longest_win_streak": max_win_streak,
        "longest_loss_streak": max_loss_streak,
        "runs_test_z": round(z_stat, 3) if z_stat is not None else None,
        "runs_test_observed": n_runs,
        "runs_test_expected": round(exp_runs, 1) if exp_runs is not None else None,
    },
    "summary_risks": risks,
}

with open(OUTPUT_FILE, "w") as f:
    json.dump(report, f, indent=2)

print(f"\nReport saved to {OUTPUT_FILE}")
