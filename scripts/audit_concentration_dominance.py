#!/usr/bin/env python3
"""
Concentration & Dominance Audit

Task 1: AVGO Concentration Audit
  - Top1/Top3/Top5/deployment/capital frequency per ticker
  - Output: ticker_concentration_report.json

Task 2: Market Structure Dominance Audit
  - Re-rank per day under 4 weight scenarios (35%, 50%, 25%, 0%)
  - Concentration metrics per scenario
  - Performance metrics for baseline scenario (A) from existing portfolio curve

Task 3: Layer Influence Analysis
  - Per-row contribution % for each ranking layer
  - Mean/median/p90/max per layer
  - Flag rows where single layer > 50% of total score
  - Output: layer_influence_distribution.json

Task 4: Collapse Detection
  - HHI and ENB for top1 selections, deployments, capital allocation
  - Embedded in ticker_concentration_report.json

Input:  full_agent_replay_24m.json
Output: ticker_concentration_report.json
        layer_influence_distribution.json
"""
from __future__ import annotations

import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path

# ─── Config ─────────────────────────────────────────────────────────────────

BASE_DIR = Path(__file__).parent.parent
REPLAY_FILE = BASE_DIR / "full_agent_replay_24m.json"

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
BASE_OTHER_TOTAL = sum(LAYER_BASE_WEIGHTS[k] for k in OTHER_LAYERS)  # 0.65


# ─── Helpers ─────────────────────────────────────────────────────────────────

def hhi(counts: dict[str, float]) -> float:
    total = sum(counts.values())
    if total == 0:
        return 0.0
    return round(sum((v / total) ** 2 for v in counts.values()), 6)


def enb(counts: dict[str, float]) -> float:
    h = hhi(counts)
    return round(1.0 / h, 3) if h > 0 else float("inf")


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    sv = sorted(values)
    idx = (len(sv) - 1) * p / 100.0
    lo = int(idx)
    hi = min(lo + 1, len(sv) - 1)
    frac = idx - lo
    return sv[lo] + frac * (sv[hi] - sv[lo])


def hhi_label(h: float) -> str:
    if h < 0.15:
        return "unconcentrated"
    if h < 0.25:
        return "moderately_concentrated"
    return "highly_concentrated"


def compute_weights(ms_weight: float) -> dict[str, float]:
    """Redistribute non-market_structure weights proportionally when ms_weight changes."""
    other_total = 1.0 - ms_weight
    scale = other_total / BASE_OTHER_TOTAL
    weights: dict[str, float] = {"market_structure_layer": ms_weight}
    for k in OTHER_LAYERS:
        weights[k] = round(LAYER_BASE_WEIGHTS[k] * scale, 6)
    return weights


# ─── Load data ───────────────────────────────────────────────────────────────

print(f"Loading {REPLAY_FILE.name} ...")
with open(REPLAY_FILE) as f:
    data = json.load(f)

rows: list[dict] = data["scorecard_rows"]
deps: list[dict] = data["deployments"]
curve: list[dict] = data["portfolio_curve"]
trades: list[dict] = data["trades"]

# Group scorecard rows by date (only rows with ranking_components)
by_date: dict[str, list[dict]] = defaultdict(list)
for r in rows:
    if r.get("ranking_components"):
        by_date[r["date"]].append(r)

all_dates = sorted(by_date.keys())
total_days = len(all_dates)
print(f"  {len(rows)} scorecard rows | {total_days} ranking days | {len(deps)} deployments")


# ─── Task 1: AVGO Concentration Audit ────────────────────────────────────────

print("\n[Task 1] AVGO Concentration Audit ...")

top1_counts: Counter = Counter()
top3_counts: Counter = Counter()
top5_counts: Counter = Counter()

for day_rows in by_date.values():
    ranked = sorted(day_rows, key=lambda r: r.get("final_ranking_score", 0.0), reverse=True)
    if ranked:
        top1_counts[ranked[0]["ticker"]] += 1
    for r in ranked[:3]:
        top3_counts[r["ticker"]] += 1
    for r in ranked[:5]:
        top5_counts[r["ticker"]] += 1

dep_count: Counter = Counter(d["ticker"] for d in deps)
dep_amount: dict[str, float] = defaultdict(float)
for d in deps:
    dep_amount[d["ticker"]] += d.get("amount", 0.0)

total_deps = len(deps)
total_capital = sum(dep_amount.values())

all_tickers = sorted(
    set(top1_counts) | set(top3_counts) | set(top5_counts) | set(dep_count),
    key=lambda t: top1_counts.get(t, 0),
    reverse=True,
)

ticker_concentration: dict[str, dict] = {}
for t in all_tickers:
    ticker_concentration[t] = {
        "top1_pct": round(top1_counts.get(t, 0) / total_days * 100, 2),
        "top1_days": top1_counts.get(t, 0),
        "top3_pct": round(top3_counts.get(t, 0) / (total_days * 3) * 100, 2),
        "top3_appearances": top3_counts.get(t, 0),
        "top5_pct": round(top5_counts.get(t, 0) / (total_days * 5) * 100, 2),
        "top5_appearances": top5_counts.get(t, 0),
        "deployment_count": dep_count.get(t, 0),
        "deployment_frequency_pct": round(dep_count.get(t, 0) / total_deps * 100, 2) if total_deps else 0.0,
        "capital_allocated_usd": round(dep_amount.get(t, 0.0), 2),
        "capital_allocation_pct": round(dep_amount.get(t, 0.0) / total_capital * 100, 2) if total_capital else 0.0,
    }

print(f"  Top tickers by top1 frequency:")
for t, v in list(ticker_concentration.items())[:5]:
    print(f"    {t}: {v['top1_pct']}% top1, {v['deployment_frequency_pct']}% deployments, {v['capital_allocation_pct']}% capital")


# ─── Task 2: Market Structure Dominance Audit ────────────────────────────────

print("\n[Task 2] Market Structure Dominance Audit ...")

SCENARIOS = {
    "A_current_35pct":          compute_weights(0.35),
    "B_market_structure_50pct": compute_weights(0.50),
    "C_market_structure_25pct": compute_weights(0.25),
    "D_market_structure_0pct":  compute_weights(0.00),
}


def recompute_score(row: dict, weights: dict[str, float]) -> float:
    rc = row.get("ranking_components", {})
    score = 0.0
    for layer, w in weights.items():
        val = (rc.get(layer) or {}).get("value", 50.0)
        score += val * w
    return round(score, 4)


def portfolio_metrics_from_existing() -> dict:
    navs = [e["net_liquidation"] for e in curve]
    initial = navs[0]
    final = navs[-1]
    total_return = (final - initial) / initial

    daily_returns = [(navs[i] - navs[i - 1]) / navs[i - 1] for i in range(1, len(navs))]
    mean_r = statistics.mean(daily_returns)
    std_r = statistics.stdev(daily_returns) if len(daily_returns) > 1 else 0.0
    sharpe = (mean_r / std_r * math.sqrt(252)) if std_r > 0 else 0.0

    peak = initial
    max_dd = 0.0
    for nav in navs:
        if nav > peak:
            peak = nav
        dd = (peak - nav) / peak
        if dd > max_dd:
            max_dd = dd

    return {
        "total_return_pct": round(total_return * 100, 2),
        "sharpe": round(sharpe, 3),
        "max_drawdown_pct": round(max_dd * 100, 2),
        "trade_count": len(trades),
    }


def analyze_scenario(scenario_name: str, weights: dict[str, float]) -> dict:
    top1_c: Counter = Counter()
    top3_c: Counter = Counter()
    top5_c: Counter = Counter()

    for day_rows in by_date.values():
        rescored = sorted(
            day_rows,
            key=lambda r: recompute_score(r, weights),
            reverse=True,
        )
        if rescored:
            top1_c[rescored[0]["ticker"]] += 1
        for r in rescored[:3]:
            top3_c[r["ticker"]] += 1
        for r in rescored[:5]:
            top5_c[r["ticker"]] += 1

    avgo_top1 = top1_c.get("AVGO", 0) / total_days * 100
    avgo_top3 = top3_c.get("AVGO", 0) / (total_days * 3) * 100
    avgo_top5 = top5_c.get("AVGO", 0) / (total_days * 5) * 100

    result: dict = {
        "weights": {k: round(v, 4) for k, v in weights.items()},
        "ranking_concentration": {
            "top1_hhi": hhi(top1_c),
            "top1_enb": enb(top1_c),
            "top1_concentration_level": hhi_label(hhi(top1_c)),
            "top5_hhi": hhi(top5_c),
            "top5_enb": enb(top5_c),
            "top5_concentration_level": hhi_label(hhi(top5_c)),
        },
        "avgo_concentration": {
            "top1_pct": round(avgo_top1, 2),
            "top3_pct": round(avgo_top3, 2),
            "top5_pct": round(avgo_top5, 2),
        },
        "top1_distribution": dict(top1_c.most_common(10)),
    }

    if scenario_name == "A_current_35pct":
        result["portfolio_performance"] = portfolio_metrics_from_existing()
        result["portfolio_performance"]["deployment_count"] = total_deps
    else:
        result["portfolio_performance_note"] = (
            "Full alpha/sharpe/drawdown require re-running the portfolio simulation "
            "with modified weights against live price data. "
            "Concentration metrics above are analytically exact."
        )

    print(
        f"  {scenario_name}: AVGO top1={avgo_top1:.1f}% | "
        f"top1 HHI={hhi(top1_c):.4f} ENB={enb(top1_c):.2f} | "
        f"top1 dist={dict(top1_c.most_common(3))}"
    )
    return result


scenario_results: dict[str, dict] = {}
for name, weights in SCENARIOS.items():
    scenario_results[name] = analyze_scenario(name, weights)


# ─── Task 3: Layer Influence Analysis ────────────────────────────────────────

print("\n[Task 3] Layer Influence Analysis ...")

layer_names = list(LAYER_BASE_WEIGHTS.keys())
layer_pct_series: dict[str, list[float]] = {k: [] for k in layer_names}
dominated_rows: list[dict] = []

for r in rows:
    rc = r.get("ranking_components")
    if not rc:
        continue
    final_score = r.get("final_ranking_score") or 0.0
    if final_score <= 0:
        continue

    dominant_layer = None
    dominant_pct = 0.0

    for layer in layer_names:
        contrib = (rc.get(layer) or {}).get("contribution", 0.0)
        pct = contrib / final_score * 100.0
        layer_pct_series[layer].append(pct)
        if pct > dominant_pct:
            dominant_pct = pct
            dominant_layer = layer

    if dominant_pct > 50.0:
        dominated_rows.append({
            "date": r["date"],
            "ticker": r["ticker"],
            "dominant_layer": dominant_layer,
            "dominant_pct": round(dominant_pct, 2),
            "final_ranking_score": round(final_score, 4),
        })

layer_stats: dict[str, dict] = {}
for layer in layer_names:
    vals = layer_pct_series[layer]
    if vals:
        layer_stats[layer] = {
            "base_weight": LAYER_BASE_WEIGHTS[layer],
            "mean_contribution_pct": round(statistics.mean(vals), 2),
            "median_contribution_pct": round(statistics.median(vals), 2),
            "p90_contribution_pct": round(percentile(vals, 90), 2),
            "max_contribution_pct": round(max(vals), 2),
            "rows_dominant_over_50pct": sum(1 for v in vals if v > 50.0),
            "sample_count": len(vals),
        }
        print(
            f"  {layer:30s} mean={layer_stats[layer]['mean_contribution_pct']:5.1f}% "
            f"p90={layer_stats[layer]['p90_contribution_pct']:5.1f}% "
            f"max={layer_stats[layer]['max_contribution_pct']:5.1f}%"
        )

dominated_by_layer = Counter(d["dominant_layer"] for d in dominated_rows)
total_with_rc = sum(1 for r in rows if r.get("ranking_components") and (r.get("final_ranking_score") or 0) > 0)
print(f"  Rows where single layer >50% of score: {len(dominated_rows)}/{total_with_rc} ({100*len(dominated_rows)/total_with_rc:.1f}%)")
print(f"  By layer: {dict(dominated_by_layer.most_common())}")


# ─── Task 4: Collapse Detection ──────────────────────────────────────────────

print("\n[Task 4] Collapse Detection ...")

top1_hhi = hhi(top1_counts)
top1_enb = enb(top1_counts)
dep_hhi = hhi(dep_count)
dep_enb = enb(dep_count)
cap_hhi = hhi(dep_amount)
cap_enb = enb(dep_amount)

collapse_report = {
    "top1_selections": {
        "hhi": top1_hhi,
        "enb": top1_enb,
        "concentration_level": hhi_label(top1_hhi),
        "total_ranking_days": total_days,
        "unique_tickers_in_top1": len(top1_counts),
        "top5_tickers": dict(top1_counts.most_common(5)),
    },
    "deployments": {
        "hhi": dep_hhi,
        "enb": dep_enb,
        "concentration_level": hhi_label(dep_hhi),
        "total_deployments": total_deps,
        "unique_tickers_deployed": len(dep_count),
        "top5_tickers": dict(dep_count.most_common(5)),
    },
    "capital_allocation": {
        "hhi": cap_hhi,
        "enb": cap_enb,
        "concentration_level": hhi_label(cap_hhi),
        "total_capital_usd": round(total_capital, 2),
        "unique_tickers": len(dep_amount),
        "top5_tickers_by_capital": dict(
            sorted(dep_amount.items(), key=lambda x: x[1], reverse=True)[:5]
        ),
    },
    "interpretation": {
        "hhi_thresholds": {
            "unconcentrated": "< 0.15",
            "moderately_concentrated": "0.15 – 0.25",
            "highly_concentrated": "> 0.25",
        },
        "enb_note": "ENB = 1/HHI. ENB=1 means all weight on one name; ENB=N means perfectly spread across N names.",
    },
}

for dimension, obj in collapse_report.items():
    if isinstance(obj, dict) and "hhi" in obj:
        print(
            f"  {dimension:25s}: HHI={obj['hhi']:.4f} ENB={obj['enb']:.2f} "
            f"({obj['concentration_level']})"
        )


# ─── Assemble and write outputs ──────────────────────────────────────────────

ticker_concentration_report = {
    "metadata": {
        "source": REPLAY_FILE.name,
        "date_range": f"{all_dates[0]} to {all_dates[-1]}",
        "total_ranking_days": total_days,
        "total_deployments": total_deps,
        "total_capital_deployed_usd": round(total_capital, 2),
        "universe_size": len(all_tickers),
    },
    "task1_ticker_concentration": ticker_concentration,
    "task2_market_structure_dominance": scenario_results,
    "task4_collapse_detection": collapse_report,
}

layer_influence_report = {
    "metadata": {
        "source": REPLAY_FILE.name,
        "date_range": f"{all_dates[0]} to {all_dates[-1]}",
        "total_rows": len(rows),
        "rows_with_ranking_components": total_with_rc,
    },
    "task3_layer_statistics": layer_stats,
    "task3_dominated_day_summary": {
        "total_dominated_rows": len(dominated_rows),
        "dominated_rows_pct": round(len(dominated_rows) / total_with_rc * 100, 2),
        "by_layer": dict(dominated_by_layer.most_common()),
    },
    "task3_dominated_row_examples": dominated_rows[:30],
}

out1 = BASE_DIR / "ticker_concentration_report.json"
out2 = BASE_DIR / "layer_influence_distribution.json"

with open(out1, "w") as f:
    json.dump(ticker_concentration_report, f, indent=2)

with open(out2, "w") as f:
    json.dump(layer_influence_report, f, indent=2)

print(f"\nWrote {out1.name}")
print(f"Wrote {out2.name}")
print("\nDone.")
