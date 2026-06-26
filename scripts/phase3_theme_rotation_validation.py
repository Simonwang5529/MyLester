"""
Phase 3 - Theme Rotation Validation.

Audit-only methodology:
- freeze selection, deployment, execution, and risk logic
- validate whether theme rotation is the independent alpha engine
- test theme score predictiveness separately from portfolio returns
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import phase2_1_source_isolation_audit as phase21


REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_RAW_REPLAY = REPO_ROOT / "full_agent_replay_24m.json"
DEFAULT_CACHE = REPO_ROOT / "tmp" / "phase3_candidate_panel.json"
DEFAULT_JSON = REPO_ROOT / "phase3_theme_rotation_report.json"
DEFAULT_MD = REPO_ROOT / "phase3_theme_rotation_summary.md"

THEME_SCORE_FIELDS = [
    "flow_theme_rotation_score",
    "signal_capital_flow_score",
    "signal_predictive_signal_score",
    "signal_momentum",
    "signal_sector_flow",
    "signal_industry_flow",
]


def _safe_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 6) if values else None


def _t_stat(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    stdev = statistics.pstdev(values)
    if not stdev:
        return None
    return round(statistics.mean(values) / (stdev / math.sqrt(len(values))), 6)


def _hit_rate(values: list[float]) -> float | None:
    return round(sum(1 for value in values if value > 0) / len(values), 6) if values else None


def _rankdata(values: list[float]) -> list[float]:
    ordered = sorted(enumerate(values), key=lambda item: item[1])
    ranks = [0.0] * len(values)
    idx = 0
    while idx < len(ordered):
        j = idx
        while j + 1 < len(ordered) and ordered[j + 1][1] == ordered[idx][1]:
            j += 1
        rank = (idx + j + 2) / 2.0
        for k in range(idx, j + 1):
            ranks[ordered[k][0]] = rank
        idx = j + 1
    return ranks


def _corr(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2 or len(ys) < 2 or len(xs) != len(ys):
        return None
    mean_x = statistics.mean(xs)
    mean_y = statistics.mean(ys)
    num = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    den_x = math.sqrt(sum((x - mean_x) ** 2 for x in xs))
    den_y = math.sqrt(sum((y - mean_y) ** 2 for y in ys))
    if den_x == 0 or den_y == 0:
        return None
    return round(num / (den_x * den_y), 6)


def load_audit_rows(raw_replay: Path, cache_path: Path) -> list[dict[str, Any]]:
    return phase21.build_audit_rows(raw_replay, cache_path)


def build_theme_daily_panel(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[(str(row.get("date") or ""), str(row.get("theme_cluster") or ""))].append(row)

    panel: list[dict[str, Any]] = []
    for (day, theme), group in sorted(grouped.items()):
        item: dict[str, Any] = {"date": day, "theme_cluster": theme, "basket_size": len(group)}
        for horizon in (1, 5, 10, 20):
            returns = [float(row[f"forward_return_{horizon}d"]) for row in group if row.get(f"forward_return_{horizon}d") is not None]
            alphas = [float(row[f"forward_alpha_{horizon}d"]) for row in group if row.get(f"forward_alpha_{horizon}d") is not None]
            item[f"equal_weight_return_{horizon}d"] = _mean(returns)
            item[f"equal_weight_alpha_{horizon}d"] = _mean(alphas)
        for field in THEME_SCORE_FIELDS + ["ranking_score"]:
            values = [float(row[field]) for row in group if row.get(field) is not None]
            item[field] = _mean(values)
        composite_values = [item.get(field) for field in THEME_SCORE_FIELDS if item.get(field) is not None]
        item["theme_score_composite"] = _mean([float(value) for value in composite_values]) if composite_values else None
        benchmark_ret = []
        for row in group:
            if row.get("forward_return_20d") is not None and row.get("forward_alpha_20d") is not None:
                benchmark_ret.append(float(row["forward_return_20d"]) - float(row["forward_alpha_20d"]))
        item["benchmark_return_20d"] = _mean(benchmark_ret)
        panel.append(item)
    return panel


def _top_bottom_spread(theme_rows: list[dict[str, Any]], score_key: str, value_key: str) -> float | None:
    usable = [row for row in theme_rows if row.get(score_key) is not None and row.get(value_key) is not None]
    if len(usable) < 2:
        return None
    ordered = sorted(usable, key=lambda row: float(row[score_key]))
    n = max(1, len(ordered) // 3)
    bottom = [float(row[value_key]) for row in ordered[:n]]
    top = [float(row[value_key]) for row in ordered[-n:]]
    return round(statistics.mean(top) - statistics.mean(bottom), 6)


def compute_theme_score_predictiveness(theme_rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in theme_rows:
        by_date[str(row.get("date") or "")].append(row)

    report: dict[str, Any] = {}
    for score_key in ["theme_score_composite"] + THEME_SCORE_FIELDS + ["ranking_score"]:
        score_report: dict[str, Any] = {}
        for horizon in (5, 10, 20):
            ic_values: list[float] = []
            rank_ic_values: list[float] = []
            top_bottom_values: list[float] = []
            value_key = f"equal_weight_return_{horizon}d"
            for day_rows in by_date.values():
                usable = [row for row in day_rows if row.get(score_key) is not None and row.get(value_key) is not None]
                if len(usable) < 2:
                    continue
                xs = [float(row[score_key]) for row in usable]
                ys = [float(row[value_key]) for row in usable]
                ic = _corr(xs, ys)
                if ic is not None:
                    ic_values.append(ic)
                rank_ic = _corr(_rankdata(xs), _rankdata(ys))
                if rank_ic is not None:
                    rank_ic_values.append(rank_ic)
                spread = _top_bottom_spread(usable, score_key, value_key)
                if spread is not None:
                    top_bottom_values.append(spread)
            overall_usable = [row for row in theme_rows if row.get(score_key) is not None and row.get(value_key) is not None]
            overall_xs = [float(row[score_key]) for row in overall_usable]
            overall_ys = [float(row[value_key]) for row in overall_usable]
            score_report[f"{horizon}d"] = {
                "ic_mean": _mean(ic_values) if ic_values else _corr(overall_xs, overall_ys),
                "rank_ic_mean": _mean(rank_ic_values) if rank_ic_values else _corr(_rankdata(overall_xs), _rankdata(overall_ys)) if len(overall_xs) >= 2 else None,
                "top_bottom_spread": _mean(top_bottom_values) if top_bottom_values else _top_bottom_spread(overall_usable, score_key, value_key),
                "sample_size": len(ic_values),
            }
        report[score_key] = score_report
    return report


def _portfolio_summary(values: list[tuple[float | None, float | None]]) -> dict[str, Any]:
    returns = [float(ret) for ret, _alpha in values if ret is not None]
    alphas = [float(alpha) for _ret, alpha in values if alpha is not None]
    return {
        "observations": len(values),
        "mean_return": _mean(returns),
        "mean_alpha": _mean(alphas),
        "median_return": _median(returns),
        "hit_rate": _hit_rate(returns),
        "t_stat": _t_stat(alphas if alphas else returns),
    }


def run_dynamic_rotation_backtests(theme_rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in theme_rows:
        by_date[str(row.get("date") or "")].append(row)
    configs = {
        "weekly_top1": (5, 1),
        "weekly_top2": (5, 2),
        "weekly_top3": (5, 3),
        "biweekly_top1": (10, 1),
        "biweekly_top2": (10, 2),
        "monthly_top1": (20, 1),
        "monthly_top2": (20, 2),
        "monthly_top3": (20, 3),
    }
    report: dict[str, Any] = {}
    for label, (horizon, top_n) in configs.items():
        obs: list[tuple[float | None, float | None]] = []
        for day_rows in by_date.values():
            usable = [row for row in day_rows if row.get("theme_score_composite") is not None]
            if not usable:
                continue
            ranked = sorted(usable, key=lambda row: float(row["theme_score_composite"]), reverse=True)[:top_n]
            returns = [float(row[f"equal_weight_return_{horizon}d"]) for row in ranked if row.get(f"equal_weight_return_{horizon}d") is not None]
            alphas = [float(row[f"equal_weight_alpha_{horizon}d"]) for row in ranked if row.get(f"equal_weight_alpha_{horizon}d") is not None]
            obs.append((statistics.mean(returns) if returns else None, statistics.mean(alphas) if alphas else None))
        report[label] = _portfolio_summary(obs)

    static_configs = {
        "static_emerging_tech": ("Emerging Tech", 20),
        "static_emerging_plus_energy": ("Emerging Tech + Energy", 20),
    }
    # second static is computed manually from ET+Energy per date
    et_obs: list[tuple[float | None, float | None]] = []
    et_energy_obs: list[tuple[float | None, float | None]] = []
    for day_rows in by_date.values():
        et = [row for row in day_rows if row.get("theme_cluster") == "Emerging Tech"]
        en = [row for row in day_rows if row.get("theme_cluster") == "Energy"]
        if et:
            et_obs.append((et[0].get("equal_weight_return_20d"), et[0].get("equal_weight_alpha_20d")))
        both = et + en
        if both:
            returns = [float(row["equal_weight_return_20d"]) for row in both if row.get("equal_weight_return_20d") is not None]
            alphas = [float(row["equal_weight_alpha_20d"]) for row in both if row.get("equal_weight_alpha_20d") is not None]
            et_energy_obs.append((statistics.mean(returns) if returns else None, statistics.mean(alphas) if alphas else None))
    report["static_emerging_tech"] = _portfolio_summary(et_obs)
    report["static_emerging_plus_energy"] = _portfolio_summary(et_energy_obs)
    return report


def build_theme_rotation_regime_report(theme_rows: list[dict[str, Any]]) -> dict[str, Any]:
    buckets = {"qqq_up_20d": [], "qqq_down_20d": [], "qqq_flat_to_mild_up_20d": []}
    for row in theme_rows:
        benchmark = _safe_float(row.get("benchmark_return_20d"))
        if benchmark is None:
            continue
        if benchmark < 0:
            bucket = "qqq_down_20d"
        elif benchmark < 0.05:
            bucket = "qqq_flat_to_mild_up_20d"
        else:
            bucket = "qqq_up_20d"
        buckets[bucket].append(row)
    report: dict[str, Any] = {}
    for bucket, rows in buckets.items():
        scores = [float(row["theme_score_composite"]) for row in rows if row.get("theme_score_composite") is not None and row.get("equal_weight_return_20d") is not None]
        future = [float(row["equal_weight_return_20d"]) for row in rows if row.get("theme_score_composite") is not None and row.get("equal_weight_return_20d") is not None]
        report[bucket] = {
            "sample_size": len(future),
            "ic_20d": _corr(scores, future) if len(scores) >= 2 else None,
            "mean_theme_alpha_20d": _mean([float(row["equal_weight_alpha_20d"]) for row in rows if row.get("equal_weight_alpha_20d") is not None]),
        }
    return report


def build_phase3_verdict(*, predictiveness_report: dict[str, Any], rotation_report: dict[str, Any]) -> dict[str, Any]:
    score20 = (predictiveness_report.get("theme_score_composite") or {}).get("20d") or {}
    ic = _safe_float(score20.get("ic_mean")) or 0.0
    rank_ic = _safe_float(score20.get("rank_ic_mean")) or 0.0
    spread = _safe_float(score20.get("top_bottom_spread")) or 0.0
    dyn = _safe_float((rotation_report.get("monthly_top1") or {}).get("mean_alpha")) or 0.0
    static_et = _safe_float((rotation_report.get("static_emerging_tech") or {}).get("mean_alpha")) or 0.0
    static_both = _safe_float((rotation_report.get("static_emerging_plus_energy") or {}).get("mean_alpha")) or 0.0

    predictive = ic > 0.03 and rank_ic > 0.03 and spread > 0
    dynamic_beats_static = dyn > static_et and dyn > static_both
    if predictive and dynamic_beats_static:
        final_verdict = "THEME_ROTATION_CONFIRMED"
        independent = True
    elif dyn > 0 and not predictive:
        final_verdict = "THEME_BASKET_ALPHA_ONLY"
        independent = False
    elif predictive and not dynamic_beats_static:
        final_verdict = "STATIC_THEME_DOMINANCE"
        independent = False
    else:
        final_verdict = "NO_THEME_ROTATION_EDGE"
        independent = False
    return {
        "final_verdict": final_verdict,
        "theme_rotation_independent": independent,
        "predictive_score_edge": predictive,
        "dynamic_beats_static": dynamic_beats_static,
    }


def build_summary_markdown(*, verdict: dict[str, Any], rotation_report: dict[str, Any], predictiveness_report: dict[str, Any]) -> str:
    score20 = (predictiveness_report.get("theme_score_composite") or {}).get("20d") or {}
    lines = [
        "# Phase 3 Theme Rotation Summary",
        "",
        f"- Final verdict: `{verdict['final_verdict']}`",
        f"- Theme rotation independent: `{verdict['theme_rotation_independent']}`",
        f"- Predictive score edge: `{verdict['predictive_score_edge']}`",
        f"- Dynamic beats static: `{verdict['dynamic_beats_static']}`",
        "",
        "## Theme Score Predictiveness",
        f"- 20d IC mean: `{score20.get('ic_mean')}`",
        f"- 20d rank IC mean: `{score20.get('rank_ic_mean')}`",
        f"- 20d top-bottom spread: `{score20.get('top_bottom_spread')}`",
        "",
        "## Rotation vs Static",
        f"- monthly_top1 mean alpha: `{rotation_report['monthly_top1'].get('mean_alpha')}`",
        f"- static_emerging_tech mean alpha: `{rotation_report['static_emerging_tech'].get('mean_alpha')}`",
        f"- static_emerging_plus_energy mean alpha: `{rotation_report['static_emerging_plus_energy'].get('mean_alpha')}`",
        "",
    ]
    return "\n".join(lines) + "\n"


def run_phase3(*, raw_replay: Path, cache_path: Path, out_json: Path, out_md: Path) -> dict[str, Any]:
    rows = load_audit_rows(raw_replay, cache_path)
    theme_rows = build_theme_daily_panel(rows)
    predictiveness = compute_theme_score_predictiveness(theme_rows)
    rotation = run_dynamic_rotation_backtests(theme_rows)
    regime = build_theme_rotation_regime_report(theme_rows)
    verdict = build_phase3_verdict(predictiveness_report=predictiveness, rotation_report=rotation)
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "raw_replay": str(raw_replay),
        "theme_daily_panel_count": len(theme_rows),
        "theme_score_fields": ["theme_score_composite"] + THEME_SCORE_FIELDS + ["ranking_score"],
        "theme_score_predictiveness": predictiveness,
        "dynamic_rotation_backtests": rotation,
        "theme_rotation_regime_report": regime,
        "final_verdict": verdict["final_verdict"],
        "theme_rotation_independent": verdict["theme_rotation_independent"],
        "decision_flags": verdict,
    }
    out_json.write_text(json.dumps(payload, indent=2) + "\n")
    out_md.write_text(build_summary_markdown(verdict=verdict, rotation_report=rotation, predictiveness_report=predictiveness))
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Phase 3 theme rotation validation audit.")
    parser.add_argument("--raw-replay", type=Path, default=DEFAULT_RAW_REPLAY)
    parser.add_argument("--cache-path", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_MD)
    args = parser.parse_args()
    payload = run_phase3(raw_replay=args.raw_replay, cache_path=args.cache_path, out_json=args.out_json, out_md=args.out_md)
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
