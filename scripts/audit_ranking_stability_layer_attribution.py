#!/usr/bin/env python3
"""
Ranking Stability & Layer Attribution Audit

Part 1 — Stability Analysis (Baseline vs Lagged Simulation)
  - Simulate feature lag by using day D-1 scores as "lagged" scores for day D
  - Compute per-day: Top3/Top5/Top10/Top20 Jaccard, mean/median rank shift,
    Spearman rank correlation
  - Boundary gap analysis: score gaps at top-N thresholds
  - Output: ranking_stability_report.json

Part 2 — Layer-Removal Attribution
  - Four ablation scenarios: market_structure OFF, rotation OFF, event OFF, thesis OFF
  - Re-rank per day (analytically, using stored layer values)
  - Measure: top1 change rate, Jaccard vs baseline, alpha contribution from trade outcomes
  - Output: layer_attribution_report.json

Inputs:
  full_agent_replay_6m.json   (stability analysis — 124 days, 24 tickers)
  full_agent_replay_24m.json  (layer attribution — 501 days, richer trade history)
"""
from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict, Counter
from pathlib import Path

BASE_DIR = Path(__file__).parent.parent

# ─── Helpers ─────────────────────────────────────────────────────────────────

def jaccard(set_a: set, set_b: set) -> float:
    if not set_a and not set_b:
        return 1.0
    union = set_a | set_b
    if not union:
        return 1.0
    return len(set_a & set_b) / len(union)


def spearman(rank_a: dict[str, int], rank_b: dict[str, int]) -> float:
    """Spearman rank correlation for shared tickers."""
    shared = sorted(set(rank_a) & set(rank_b))
    if len(shared) < 2:
        return float("nan")
    n = len(shared)
    d2 = sum((rank_a[t] - rank_b[t]) ** 2 for t in shared)
    return 1 - (6 * d2) / (n * (n ** 2 - 1))


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    sv = sorted(values)
    idx = (len(sv) - 1) * p / 100.0
    lo = int(idx)
    hi = min(lo + 1, len(sv) - 1)
    return sv[lo] + (idx - lo) * (sv[hi] - sv[lo])


def safe_mean(values: list) -> float | None:
    return round(statistics.mean(values), 4) if values else None


def safe_median(values: list) -> float | None:
    return round(statistics.median(values), 4) if values else None


LAYER_BASE_WEIGHTS: dict[str, float] = {
    "market_structure_layer": 0.35,
    "rotation_layer": 0.18,
    "event_layer": 0.12,
    "thesis_layer": 0.15,
    "experience_layer": 0.05,
    "failure_memory_layer": 0.10,
    "regime_layer": 0.05,
}
OTHER_LAYERS = [k for k in LAYER_BASE_WEIGHTS if k != "market_structure_layer"]
BASE_OTHER_TOTAL = sum(LAYER_BASE_WEIGHTS.values())


def ablation_weights(remove_layer: str) -> dict[str, float]:
    """Zero out one layer and redistribute its weight proportionally."""
    removed_weight = LAYER_BASE_WEIGHTS[remove_layer]
    remaining_total = BASE_OTHER_TOTAL - removed_weight
    weights: dict[str, float] = {}
    for k, w in LAYER_BASE_WEIGHTS.items():
        if k == remove_layer:
            weights[k] = 0.0
        else:
            weights[k] = round(w / remaining_total, 6)
    return weights


def recompute_score(row: dict, weights: dict[str, float]) -> float:
    rc = row.get("ranking_components", {})
    return sum((rc.get(layer) or {}).get("value", 50.0) * w for layer, w in weights.items())


# ─── Part 1: Stability Analysis ──────────────────────────────────────────────

print("=" * 60)
print("Part 1: Ranking Stability Analysis (Baseline vs Lagged)")
print("=" * 60)

with open(BASE_DIR / "full_agent_replay_6m.json") as f:
    data6m = json.load(f)

rows6m: list[dict] = data6m["scorecard_rows"]

# Build per-date per-ticker score maps
by_date_scores: dict[str, dict[str, float]] = defaultdict(dict)
by_date_rows: dict[str, list[dict]] = defaultdict(list)
for r in rows6m:
    if r.get("ranking_components"):
        by_date_scores[r["date"]][r["ticker"]] = r.get("final_ranking_score", 0.0)
        by_date_rows[r["date"]].append(r)

dates = sorted(by_date_scores.keys())
print(f"  {len(dates)} ranking days ({dates[0]} → {dates[-1]}), {len(dates[0])} tickers/day")


def ranked_positions(scores: dict[str, float]) -> dict[str, int]:
    """Ticker → 1-based rank (1=best)."""
    return {t: i + 1 for i, (t, _) in enumerate(sorted(scores.items(), key=lambda x: x[1], reverse=True))}


def top_n_set(scores: dict[str, float], n: int) -> set[str]:
    ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    return {t for t, _ in ranked[:n]}


# ── Baseline vs Lagged simulation ──────────────────────────────────────────

jaccard_top3: list[float] = []
jaccard_top5: list[float] = []
jaccard_top10: list[float] = []
jaccard_top20: list[float] = []
rank_shifts: list[float] = []
spearman_values: list[float] = []
top1_changed_count = 0
compare_days = 0

per_day_stability: list[dict] = []

for i in range(1, len(dates)):
    day = dates[i]
    prev_day = dates[i - 1]

    base_scores = by_date_scores[day]         # current day features (baseline)
    lagged_scores = by_date_scores[prev_day]  # previous day features (lag simulation)

    # Only include tickers present in both days
    common = set(base_scores) & set(lagged_scores)
    if len(common) < 3:
        continue

    compare_days += 1

    base_filtered = {t: base_scores[t] for t in common}
    lag_filtered = {t: lagged_scores[t] for t in common}

    base_top1 = max(base_filtered, key=base_filtered.get)
    lag_top1 = max(lag_filtered, key=lag_filtered.get)
    if base_top1 != lag_top1:
        top1_changed_count += 1

    n_tickers = len(common)
    j3 = jaccard(top_n_set(base_filtered, 3), top_n_set(lag_filtered, 3))
    j5 = jaccard(top_n_set(base_filtered, min(5, n_tickers)), top_n_set(lag_filtered, min(5, n_tickers)))
    j10 = jaccard(top_n_set(base_filtered, min(10, n_tickers)), top_n_set(lag_filtered, min(10, n_tickers)))
    j20 = jaccard(top_n_set(base_filtered, min(20, n_tickers)), top_n_set(lag_filtered, min(20, n_tickers)))

    jaccard_top3.append(j3)
    jaccard_top5.append(j5)
    jaccard_top10.append(j10)
    jaccard_top20.append(j20)

    base_rank = ranked_positions(base_filtered)
    lag_rank = ranked_positions(lag_filtered)
    shifts = [abs(base_rank[t] - lag_rank[t]) for t in common]
    rank_shifts.extend(shifts)

    sp = spearman(base_rank, lag_rank)
    if not math.isnan(sp):
        spearman_values.append(sp)

    per_day_stability.append({
        "date": day,
        "prev_date": prev_day,
        "top1_base": base_top1,
        "top1_lag": lag_top1,
        "top1_changed": base_top1 != lag_top1,
        "jaccard_top3": round(j3, 4),
        "jaccard_top5": round(j5, 4),
        "jaccard_top10": round(j10, 4),
        "jaccard_top20": round(j20, 4),
        "mean_rank_shift": round(statistics.mean(shifts), 3),
        "spearman": round(sp, 4) if not math.isnan(sp) else None,
        "n_common_tickers": len(common),
    })

# ── Boundary gap analysis ──────────────────────────────────────────────────

gaps_rank12: list[float] = []      # gap between rank 1 and rank 2
gaps_rank23: list[float] = []      # gap between rank 2 and rank 3
gaps_boundary5: list[float] = []   # gap between rank 5 and rank 6
gaps_boundary10: list[float] = []  # gap between rank 10 and rank 11

for day in dates:
    scores = by_date_scores[day]
    ranked = sorted(scores.values(), reverse=True)
    if len(ranked) >= 2:
        gaps_rank12.append(ranked[0] - ranked[1])
    if len(ranked) >= 3:
        gaps_rank23.append(ranked[1] - ranked[2])
    if len(ranked) >= 6:
        gaps_boundary5.append(ranked[4] - ranked[5])
    if len(ranked) >= 11:
        gaps_boundary10.append(ranked[9] - ranked[10])

def gap_stats(values: list[float]) -> dict:
    if not values:
        return {}
    return {
        "mean": round(statistics.mean(values), 3),
        "median": round(statistics.median(values), 3),
        "p10": round(percentile(values, 10), 3),
        "p90": round(percentile(values, 90), 3),
        "pct_under_1pt": round(sum(1 for v in values if v < 1.0) / len(values) * 100, 1),
        "pct_under_2pt": round(sum(1 for v in values if v < 2.0) / len(values) * 100, 1),
    }

print(f"\n  Baseline-vs-Lagged simulation over {compare_days} day-pairs:")
print(f"    Top1 changed: {top1_changed_count}/{compare_days} ({100*top1_changed_count/compare_days:.1f}%)")
print(f"    Jaccard top3:  mean={safe_mean(jaccard_top3):.4f}")
print(f"    Jaccard top5:  mean={safe_mean(jaccard_top5):.4f}")
print(f"    Jaccard top10: mean={safe_mean(jaccard_top10):.4f}")
print(f"    Jaccard top20: mean={safe_mean(jaccard_top20):.4f}")
print(f"    Mean abs rank shift:   {safe_mean(rank_shifts):.3f}")
print(f"    Median abs rank shift: {safe_median(rank_shifts):.3f}")
print(f"    Mean Spearman:         {safe_mean(spearman_values):.4f}")


# ─── Part 2: Layer-Removal Attribution ───────────────────────────────────────

print("\n" + "=" * 60)
print("Part 2: Layer-Removal Attribution")
print("=" * 60)

with open(BASE_DIR / "full_agent_replay_24m.json") as f:
    data24m = json.load(f)

rows24m: list[dict] = data24m["scorecard_rows"]
deps24m: list[dict] = data24m["deployments"]
trades24m: list[dict] = data24m["trades"]

# Build per-date per-ticker rows for the 24m replay
by_date24: dict[str, list[dict]] = defaultdict(list)
by_date24_scores: dict[str, dict[str, float]] = defaultdict(dict)
for r in rows24m:
    if r.get("ranking_components"):
        by_date24[r["date"]].append(r)
        by_date24_scores[r["date"]][r["ticker"]] = r.get("final_ranking_score", 0.0)

dates24 = sorted(by_date24.keys())

# Build trade outcome lookup: {ticker → list of trade dicts}
trade_by_ticker: dict[str, list[dict]] = defaultdict(list)
for t in trades24m:
    trade_by_ticker[t["ticker"]].append(t)

# Build scorecard lookup for deployments: {(date, ticker) → row}
sc_lookup: dict[tuple, dict] = {}
for r in rows24m:
    sc_lookup[(r["date"], r["ticker"])] = r

# Baseline per-day top1 selections
baseline_top1: dict[str, str] = {}
for day, scores in by_date24_scores.items():
    if scores:
        baseline_top1[day] = max(scores, key=scores.get)

# Alpha from trades: map entry_date → ticker → trade
trade_lookup_by_entry: dict[tuple, dict] = {}
for t in trades24m:
    key = (t.get("entry_date") or t.get("checkpoint_date"), t["ticker"])
    trade_lookup_by_entry[key] = t

# Deployed ticker alpha per entry date
deployed_alpha: dict[str, dict] = {}
for d in deps24m:
    deployed_alpha[(d["date"], d["ticker"])] = d

# For each deployment, find the corresponding trade outcome
dep_trade_outcomes: list[dict] = []
for d in deps24m:
    date, ticker = d["date"], d["ticker"]
    entry_date = d.get("entry_date", date)
    trade = trade_lookup_by_entry.get((entry_date, ticker))
    if trade:
        dep_trade_outcomes.append({
            "date": date,
            "ticker": ticker,
            "alpha": trade.get("alpha"),
            "return": trade.get("return"),
            "entry_rank": d.get("entry_rank", 1),
            "score": d.get("score", 0),
            "layer_contributions": {
                layer: (sc_lookup.get((date, ticker), {}).get("ranking_components", {}).get(layer) or {})
                for layer in LAYER_BASE_WEIGHTS
            },
        })

print(f"\n  24m replay: {len(dates24)} days, {len(deps24m)} deployments, {len(trades24m)} trades")
print(f"  Deployments with trade outcomes: {len(dep_trade_outcomes)}")

# ── Layer contribution to alpha ───────────────────────────────────────────

# For deployed tickers with known outcomes, measure average layer contribution %
# across profitable vs losing trades
profitable_layer_pcts: dict[str, list[float]] = defaultdict(list)
losing_layer_pcts: dict[str, list[float]] = defaultdict(list)
all_layer_pcts: dict[str, list[float]] = defaultdict(list)

for rec in dep_trade_outcomes:
    trade_alpha = rec.get("alpha")
    if trade_alpha is None:
        continue
    final_score = sc_lookup.get((rec["date"], rec["ticker"]), {}).get("final_ranking_score") or 0
    if final_score <= 0:
        continue
    for layer in LAYER_BASE_WEIGHTS:
        contrib = (rec["layer_contributions"].get(layer) or {}).get("contribution", 0)
        pct = contrib / final_score * 100
        all_layer_pcts[layer].append(pct)
        if trade_alpha > 0:
            profitable_layer_pcts[layer].append(pct)
        else:
            losing_layer_pcts[layer].append(pct)

# ── Ablation: remove one layer at a time ────────────────────────────────────

ABLATION_TARGETS = ["market_structure_layer", "rotation_layer", "event_layer", "thesis_layer"]

ablation_results: dict[str, dict] = {}
baseline_daily_top1_set = set(baseline_top1.values())

for remove_layer in ABLATION_TARGETS:
    weights = ablation_weights(remove_layer)
    ablated_top1: dict[str, str] = {}
    top1_changed_days = []
    j3_vals, j5_vals, j10_vals = [], [], []
    spearman_vals = []

    for day, day_rows in by_date24.items():
        base_scores = by_date24_scores[day]
        ablated_scores = {r["ticker"]: recompute_score(r, weights) for r in day_rows}

        ablated_top1_day = max(ablated_scores, key=ablated_scores.get) if ablated_scores else None
        ablated_top1[day] = ablated_top1_day

        base_top1 = baseline_top1.get(day)
        if ablated_top1_day and base_top1 and ablated_top1_day != base_top1:
            top1_changed_days.append(day)

        # Jaccard
        j3_vals.append(jaccard(top_n_set(base_scores, 3), top_n_set(ablated_scores, 3)))
        j5_vals.append(jaccard(top_n_set(base_scores, 5), top_n_set(ablated_scores, 5)))
        j10_vals.append(jaccard(top_n_set(base_scores, 10), top_n_set(ablated_scores, 10)))

        # Rank correlation
        sp = spearman(ranked_positions(base_scores), ranked_positions(ablated_scores))
        if not math.isnan(sp):
            spearman_vals.append(sp)

    # Alpha impact: for days where top1 changed, compare the outcomes
    alpha_delta_samples: list[float] = []
    for day in top1_changed_days:
        base_ticker = baseline_top1.get(day)
        ablated_ticker = ablated_top1.get(day)
        # Look for trade outcomes for both
        base_trades = trade_by_ticker.get(base_ticker or "", [])
        ablated_trades = trade_by_ticker.get(ablated_ticker or "", [])
        # Use trades that were active around this day
        def find_trade_alpha(ticker_trades: list, check_date: str) -> float | None:
            for t in ticker_trades:
                entry = t.get("entry_date") or t.get("checkpoint_date", "")
                if entry and entry <= check_date:
                    return t.get("alpha")
            return None
        base_alpha = find_trade_alpha(base_trades, day)
        ablated_alpha = find_trade_alpha(ablated_trades, day)
        if base_alpha is not None and ablated_alpha is not None:
            alpha_delta_samples.append(ablated_alpha - base_alpha)

    total_days24 = len(dates24)
    result = {
        "layer_removed": remove_layer,
        "layer_weight_removed": LAYER_BASE_WEIGHTS[remove_layer],
        "redistribution_weights": {k: round(v, 4) for k, v in weights.items()},
        "ranking_impact": {
            "top1_changed_count": len(top1_changed_days),
            "top1_changed_pct": round(len(top1_changed_days) / total_days24 * 100, 2),
            "jaccard_top3_mean": round(safe_mean(j3_vals), 4),
            "jaccard_top5_mean": round(safe_mean(j5_vals), 4),
            "jaccard_top10_mean": round(safe_mean(j10_vals), 4),
            "spearman_mean": round(safe_mean(spearman_vals), 4),
        },
        "alpha_contribution": {
            "profitable_trades_layer_pct_mean": round(safe_mean(profitable_layer_pcts[remove_layer]) or 0, 2),
            "losing_trades_layer_pct_mean": round(safe_mean(losing_layer_pcts[remove_layer]) or 0, 2),
            "all_trades_layer_pct_mean": round(safe_mean(all_layer_pcts[remove_layer]) or 0, 2),
            "alpha_selection_delta_samples": len(alpha_delta_samples),
            "alpha_selection_delta_mean": round(safe_mean(alpha_delta_samples), 5) if alpha_delta_samples else None,
            "alpha_selection_delta_median": round(safe_median(alpha_delta_samples), 5) if alpha_delta_samples else None,
        },
        "top1_changed_examples": top1_changed_days[:10],
        "top1_changed_distribution": dict(Counter(
            f"{baseline_top1.get(d)} → {ablated_top1.get(d)}"
            for d in top1_changed_days
        ).most_common(10)),
    }
    ablation_results[remove_layer] = result

    print(
        f"\n  Remove {remove_layer} (w={LAYER_BASE_WEIGHTS[remove_layer]:.2f}): "
        f"top1 changed={len(top1_changed_days)}/{total_days24} ({result['ranking_impact']['top1_changed_pct']}%) | "
        f"Jaccard top5={result['ranking_impact']['jaccard_top5_mean']:.4f} | "
        f"Spearman={result['ranking_impact']['spearman_mean']:.4f}"
    )
    print(
        f"    Alpha: profitable_pct={result['alpha_contribution']['profitable_trades_layer_pct_mean']:.1f}% "
        f"losing_pct={result['alpha_contribution']['losing_trades_layer_pct_mean']:.1f}%"
    )

# ─── Build output reports ─────────────────────────────────────────────────────

# Stability report
stability_report = {
    "metadata": {
        "source": "full_agent_replay_6m.json",
        "date_range": f"{dates[0]} → {dates[-1]}",
        "total_ranking_days": len(dates),
        "lag_simulation": "day D-1 scores used as lagged features for day D",
        "compare_pairs": compare_days,
    },
    "stability_summary": {
        "top1_changed_count": top1_changed_count,
        "top1_changed_pct": round(top1_changed_count / compare_days * 100, 2),
        "jaccard_top3":  {"mean": safe_mean(jaccard_top3),  "median": safe_median(jaccard_top3),  "p10": round(percentile(jaccard_top3, 10), 4),  "p90": round(percentile(jaccard_top3, 90), 4)},
        "jaccard_top5":  {"mean": safe_mean(jaccard_top5),  "median": safe_median(jaccard_top5),  "p10": round(percentile(jaccard_top5, 10), 4),  "p90": round(percentile(jaccard_top5, 90), 4)},
        "jaccard_top10": {"mean": safe_mean(jaccard_top10), "median": safe_median(jaccard_top10), "p10": round(percentile(jaccard_top10, 10), 4), "p90": round(percentile(jaccard_top10, 90), 4)},
        "jaccard_top20": {"mean": safe_mean(jaccard_top20), "median": safe_median(jaccard_top20), "p10": round(percentile(jaccard_top20, 10), 4), "p90": round(percentile(jaccard_top20, 90), 4)},
        "rank_shift": {
            "mean": safe_mean(rank_shifts),
            "median": safe_median(rank_shifts),
            "p90": round(percentile(rank_shifts, 90), 3),
        },
        "spearman": {
            "mean": safe_mean(spearman_values),
            "median": safe_median(spearman_values),
            "p10": round(percentile(spearman_values, 10), 4),
        },
    },
    "interpretation": {
        "boundary_reshuffling_hypothesis": (
            "If changes are boundary-only, expect: Jaccard_top5 ≈ 0.8+, rank_shift_mean < 2, spearman > 0.9"
        ),
        "true_instability_signal": (
            "Jaccard_top5 < 0.5 or rank_shift_mean > 4 indicates wholesale reordering, not boundary noise"
        ),
        "verdict": (
            "BOUNDARY_RESHUFFLING"
            if (safe_mean(jaccard_top5) or 0) > 0.7
            else "TRUE_INSTABILITY"
        ),
    },
    "boundary_gap_analysis": {
        "rank_1_vs_2_gap": gap_stats(gaps_rank12),
        "rank_2_vs_3_gap": gap_stats(gaps_rank23),
        "rank_5_vs_6_gap": gap_stats(gaps_boundary5),
        "rank_10_vs_11_gap": gap_stats(gaps_boundary10),
        "interpretation": (
            "pct_under_1pt = share of days where two adjacent ranks are within 1 score point. "
            "High pct_under_1pt near rank-1 means top1 is fragile to small perturbations."
        ),
    },
    "per_day_stability": per_day_stability,
}

# Layer attribution report
layer_attribution_report = {
    "metadata": {
        "source": "full_agent_replay_24m.json",
        "date_range": f"{dates24[0]} → {dates24[-1]}",
        "total_ranking_days": len(dates24),
        "total_deployments": len(deps24m),
        "deployments_with_trade_outcomes": len(dep_trade_outcomes),
    },
    "layer_contribution_to_alpha": {
        layer: {
            "base_weight": LAYER_BASE_WEIGHTS[layer],
            "all_trades_contribution_pct": round(safe_mean(all_layer_pcts[layer]) or 0, 2),
            "profitable_trade_contribution_pct": round(safe_mean(profitable_layer_pcts[layer]) or 0, 2),
            "losing_trade_contribution_pct": round(safe_mean(losing_layer_pcts[layer]) or 0, 2),
            "alpha_selectivity": round(
                ((safe_mean(profitable_layer_pcts[layer]) or 0) - (safe_mean(losing_layer_pcts[layer]) or 0)),
                2,
            ),
        }
        for layer in LAYER_BASE_WEIGHTS
    },
    "ablation_scenarios": ablation_results,
    "interpretation": {
        "alpha_selectivity": (
            "Positive alpha_selectivity = layer contributed MORE to profitable deployments than losing ones → "
            "the layer helps SELECT good tickers. "
            "Negative = layer contributed more to losers → counter-selective."
        ),
        "ranking_volatility_metric": (
            "top1_changed_pct when layer is removed measures how much that layer DRIVES ranking decisions. "
            "Low pct = layer barely influences which ticker wins. "
            "High pct = layer is the deciding factor."
        ),
    },
}

out1 = BASE_DIR / "ranking_stability_report.json"
out2 = BASE_DIR / "layer_attribution_report.json"

with open(out1, "w") as f:
    json.dump(stability_report, f, indent=2)

with open(out2, "w") as f:
    json.dump(layer_attribution_report, f, indent=2)

print(f"\nWrote {out1.name}")
print(f"Wrote {out2.name}")
print("\nDone.")
