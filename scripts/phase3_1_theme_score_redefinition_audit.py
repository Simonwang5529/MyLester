"""
Phase 3.1 - Theme Score Re-definition Audit.

Audit-only methodology:
- keep the trading system frozen
- rebuild theme score definitions using interpretable theme-level components
- test whether any redefined theme score predicts future theme basket alpha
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
import phase3_theme_rotation_validation as phase3


REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_RAW_REPLAY = REPO_ROOT / "full_agent_replay_24m.json"
DEFAULT_CACHE = REPO_ROOT / "tmp" / "phase3_1_candidate_panel.json"
DEFAULT_JSON = REPO_ROOT / "phase3_1_theme_score_redefinition_report.json"
DEFAULT_MD = REPO_ROOT / "phase3_1_theme_score_redefinition_summary.md"

COMPONENT_GROUPS = {
    "momentum": [
        "momentum_accel_5v20",
        "momentum_accel_20v60_proxy",
        "rank_change_5d",
        "rank_change_20d",
        "theme_rs_accel_vs_qqq",
    ],
    "breadth": [
        "pct_constituents_positive_5d",
        "pct_constituents_positive_20d",
        "pct_constituents_above_20d_ma",
        "pct_constituents_outperforming_qqq_20d",
        "median_constituent_return_20d",
        "breadth_change_5d",
        "breadth_change_20d",
    ],
    "flow": [
        "relative_volume_5d",
        "relative_volume_20d",
        "dollar_volume_change_5d",
        "dollar_volume_change_20d",
        "volume_breadth",
        "accumulation_proxy",
    ],
    "crowding": [
        "return_20d_percentile",
        "return_60d_proxy_percentile",
        "overheat_penalty",
        "volume_climax_flag",
        "news_intensity_spike",
        "single_name_concentration_penalty",
    ],
    "macro": [
        "qqq_trend_state",
        "spy_trend_state",
        "vix_state",
        "yield_trend_state",
        "dxy_trend_state",
        "energy_macro_proxy",
    ],
}

COMPOSITE_FAMILIES = [
    "momentum_acceleration_only",
    "breadth_only",
    "flow_only",
    "acceleration_plus_breadth",
    "acceleration_plus_flow",
    "acceleration_plus_breadth_minus_crowding",
    "acceleration_plus_breadth_plus_flow_minus_crowding",
    "macro_adjusted_theme_score",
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


def _corr(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2 or len(xs) != len(ys):
        return None
    mx = statistics.mean(xs)
    my = statistics.mean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    denx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    deny = math.sqrt(sum((y - my) ** 2 for y in ys))
    if denx == 0 or deny == 0:
        return None
    return round(num / (denx * deny), 6)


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


def _outlier_contribution(values: list[float]) -> float | None:
    positives = sorted((value for value in values if value > 0), reverse=True)
    total = sum(positives)
    if not positives or total <= 0:
        return None
    take = max(1, math.ceil(len(positives) * 0.1))
    return round(sum(positives[:take]) / total, 6)


def _zscore(value: float | None, values: list[float]) -> float | None:
    if value is None or len(values) < 2:
        return None
    mean = statistics.mean(values)
    stdev = statistics.pstdev(values)
    if stdev == 0:
        return 0.0
    return (float(value) - mean) / stdev


def _theme_score_composite(group: list[dict[str, Any]]) -> float | None:
    keys = [
        "flow_theme_rotation_score",
        "signal_capital_flow_score",
        "signal_predictive_signal_score",
        "signal_momentum",
        "signal_sector_flow",
        "signal_industry_flow",
    ]
    values = [float(row[key]) for key in keys for row in group if row.get(key) is not None]
    return _mean(values)


def build_theme_date_panel(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[(str(row.get("date") or ""), str(row.get("theme_cluster") or ""))].append(row)

    panel: list[dict[str, Any]] = []
    for (day, theme), group in sorted(grouped.items()):
        record: dict[str, Any] = {
            "date": day,
            "theme_name": theme,
            "basket_size": len(group),
        }
        for horizon in (1, 5, 10, 20):
            rets = [float(row[f"forward_return_{horizon}d"]) for row in group if row.get(f"forward_return_{horizon}d") is not None]
            alphas = [float(row[f"forward_alpha_{horizon}d"]) for row in group if row.get(f"forward_alpha_{horizon}d") is not None]
            record[f"equal_weight_return_{horizon}d"] = _mean(rets)
            record[f"equal_weight_alpha_{horizon}d"] = _mean(alphas)
            record[f"alpha_vs_qqq_{horizon}d"] = _mean(alphas)
            record[f"alpha_vs_spy_{horizon}d"] = None
            record[f"alpha_vs_sector_proxy_{horizon}d"] = None

        for key in [
            "flow_theme_rotation_score",
            "signal_capital_flow_score",
            "signal_predictive_signal_score",
            "signal_momentum",
            "signal_sector_flow",
            "signal_industry_flow",
            "price_return_5d",
            "price_return_21d",
            "price_volume_ratio_20d",
            "flow_volume_ratio_5d",
            "flow_accumulation_distribution_score",
            "signal_relative_strength",
            "news_count",
        ]:
            vals = [float(row[key]) for row in group if row.get(key) is not None]
            record[key] = _mean(vals)

        record["current_theme_score_composite"] = _theme_score_composite(group)
        r5 = [float(row["price_return_5d"]) for row in group if row.get("price_return_5d") is not None]
        r20 = [float(row["price_return_21d"]) for row in group if row.get("price_return_21d") is not None]
        rv20 = [float(row["price_volume_ratio_20d"]) for row in group if row.get("price_volume_ratio_20d") is not None]
        rv5 = [float(row["flow_volume_ratio_5d"]) for row in group if row.get("flow_volume_ratio_5d") is not None]
        rs = [float(row["signal_relative_strength"]) for row in group if row.get("signal_relative_strength") is not None]
        record["momentum_accel_5v20"] = (_mean(r5) - _mean(r20)) if r5 and r20 else None
        record["momentum_accel_20v60_proxy"] = _mean(r20)
        record["pct_constituents_positive_5d"] = round(sum(1 for v in r5 if v > 0) / len(r5), 6) if r5 else None
        record["pct_constituents_positive_20d"] = round(sum(1 for v in r20 if v > 0) / len(r20), 6) if r20 else None
        record["pct_constituents_above_20d_ma"] = round(sum(1 for v in r20 if v > 0) / len(r20), 6) if r20 else None
        record["pct_constituents_outperforming_qqq_20d"] = round(sum(1 for v in rs if v > 0) / len(rs), 6) if rs else None
        record["median_constituent_return_20d"] = _median(r20)
        record["relative_volume_5d"] = _mean(rv5)
        record["relative_volume_20d"] = _mean(rv20)
        record["dollar_volume_change_5d"] = _mean(rv5)
        record["dollar_volume_change_20d"] = _mean(rv20)
        record["volume_breadth"] = round(sum(1 for v in rv20 if v > 1.0) / len(rv20), 6) if rv20 else None
        acc = [float(row["flow_accumulation_distribution_score"]) for row in group if row.get("flow_accumulation_distribution_score") is not None]
        record["accumulation_proxy"] = _mean(acc)
        record["news_intensity_spike"] = _mean([float(row["news_count"]) for row in group if row.get("news_count") is not None])
        if r20:
            abs_vals = [abs(v) for v in r20]
            total_abs = sum(abs_vals)
            record["single_name_concentration_penalty"] = round(max(abs_vals) / total_abs, 6) if total_abs > 0 else None
        else:
            record["single_name_concentration_penalty"] = None
        panel.append(record)

    panel.sort(key=lambda row: (row["date"], row["theme_name"]))
    _add_time_series_theme_components(panel)
    return panel


def _add_time_series_theme_components(panel: list[dict[str, Any]]) -> None:
    by_theme: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in panel:
        by_theme[str(row["theme_name"])].append(row)
        by_date[str(row["date"])].append(row)
    for day_rows in by_date.values():
        ranked = sorted(day_rows, key=lambda row: float(row.get("current_theme_score_composite") or 0.0), reverse=True)
        for idx, row in enumerate(ranked, start=1):
            row["_current_rank"] = idx
    for theme_rows in by_theme.values():
        theme_rows.sort(key=lambda row: row["date"])
        trailing_returns: list[float] = []
        trailing_news: list[float] = []
        prev_rank = None
        prev_rank_5 = None
        prev_breadth = None
        prev_breadth_5 = None
        for idx, row in enumerate(theme_rows):
            current_rank = int(row.get("_current_rank") or 0)
            row["rank_change_5d"] = None if prev_rank is None else float(prev_rank - current_rank)
            row["rank_change_20d"] = None if prev_rank_5 is None else float(prev_rank_5 - current_rank)
            row["breadth_change_5d"] = (
                None if prev_breadth is None or row.get("pct_constituents_positive_20d") is None
                else round(float(row["pct_constituents_positive_20d"]) - float(prev_breadth), 6)
            )
            row["breadth_change_20d"] = (
                None if prev_breadth_5 is None or row.get("pct_constituents_positive_20d") is None
                else round(float(row["pct_constituents_positive_20d"]) - float(prev_breadth_5), 6)
            )
            row["theme_rs_accel_vs_qqq"] = row.get("signal_relative_strength")
            current_ret20 = _safe_float(row.get("median_constituent_return_20d"))
            if current_ret20 is not None:
                trailing_returns.append(current_ret20)
            trailing_window = trailing_returns[max(0, len(trailing_returns) - 60):]
            if current_ret20 is not None and trailing_window:
                ordered = sorted(trailing_window)
                row["return_20d_percentile"] = round(sum(1 for v in ordered if v <= current_ret20) / len(ordered), 6)
                row["return_60d_proxy_percentile"] = row["return_20d_percentile"]
                row["overheat_penalty"] = row["return_20d_percentile"]
            else:
                row["return_20d_percentile"] = None
                row["return_60d_proxy_percentile"] = None
                row["overheat_penalty"] = None
            rv20 = _safe_float(row.get("relative_volume_20d"))
            row["volume_climax_flag"] = 1.0 if rv20 is not None and rv20 > 1.5 else 0.0 if rv20 is not None else None
            news_val = _safe_float(row.get("news_intensity_spike"))
            if news_val is not None:
                trailing_news.append(news_val)
            news_window = trailing_news[max(0, len(trailing_news) - 60):]
            if news_val is not None and news_window:
                row["news_intensity_spike"] = round(sum(1 for v in news_window if v <= news_val) / len(news_window), 6)
            row["qqq_trend_state"] = None
            row["spy_trend_state"] = None
            row["vix_state"] = None
            row["yield_trend_state"] = None
            row["dxy_trend_state"] = None
            row["energy_macro_proxy"] = 1.0 if str(row["theme_name"]) == "Energy" else 0.0
            prev_rank = current_rank
            if idx >= 5:
                prev_rank_5 = int(theme_rows[idx - 5].get("_current_rank") or 0)
                prev_breadth_5 = theme_rows[idx - 5].get("pct_constituents_positive_20d")
            prev_breadth = row.get("pct_constituents_positive_20d")


def _quantile_buckets(values: list[tuple[float, dict[str, Any]]], parts: int = 5) -> list[list[dict[str, Any]]]:
    ordered = sorted(values, key=lambda item: item[0])
    out: list[list[dict[str, Any]]] = []
    size = len(ordered)
    for idx in range(parts):
        start = math.floor(idx * size / parts)
        end = math.floor((idx + 1) * size / parts)
        if end <= start:
            continue
        out.append([row for _, row in ordered[start:end]])
    return out


def test_component_predictiveness(panel: list[dict[str, Any]], *, component_keys: list[str]) -> dict[str, Any]:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in panel:
        by_date[str(row["date"])].append(row)
    report: dict[str, Any] = {}
    for key in component_keys:
        component_report: dict[str, Any] = {}
        for horizon in (1, 5, 10, 20):
            value_key = f"equal_weight_alpha_{horizon}d"
            ic_vals: list[float] = []
            rank_ic_vals: list[float] = []
            quintile_means: list[float] = []
            all_usable = [row for row in panel if row.get(key) is not None and row.get(value_key) is not None]
            all_pairs = [(float(row[key]), row) for row in all_usable]
            buckets = _quantile_buckets(all_pairs, parts=5) if len(all_pairs) >= 5 else []
            quintiles: list[dict[str, Any]] = []
            for idx, bucket in enumerate(buckets, start=1):
                vals = [float(row[value_key]) for row in bucket if row.get(value_key) is not None]
                quintiles.append(
                    {
                        "quintile": idx,
                        "sample_size": len(vals),
                        "mean_alpha": _mean(vals),
                        "t_stat": _t_stat(vals),
                        "outlier_contribution": _outlier_contribution(vals),
                    }
                )
                quintile_means.append(_mean(vals) or 0.0)
            for day_rows in by_date.values():
                usable = [row for row in day_rows if row.get(key) is not None and row.get(value_key) is not None]
                if len(usable) < 2:
                    continue
                xs = [float(row[key]) for row in usable]
                ys = [float(row[value_key]) for row in usable]
                ic = _corr(xs, ys)
                if ic is not None:
                    ic_vals.append(ic)
                rank_ic = _corr(_rankdata(xs), _rankdata(ys))
                if rank_ic is not None:
                    rank_ic_vals.append(rank_ic)
            top_bottom = None
            if quintiles and quintiles[0]["mean_alpha"] is not None and quintiles[-1]["mean_alpha"] is not None:
                top_bottom = round(float(quintiles[-1]["mean_alpha"]) - float(quintiles[0]["mean_alpha"]), 6)
            monotonicity = all(quintile_means[idx + 1] >= quintile_means[idx] - 0.002 for idx in range(len(quintile_means) - 1)) if quintile_means else False
            all_alpha = [float(row[value_key]) for row in all_usable]
            component_report[f"{horizon}d"] = {
                "ic": _mean(ic_vals) if ic_vals else _corr([float(row[key]) for row in all_usable], all_alpha),
                "rank_ic": _mean(rank_ic_vals) if rank_ic_vals else _corr(_rankdata([float(row[key]) for row in all_usable]), _rankdata(all_alpha)) if len(all_alpha) >= 2 else None,
                "top_bottom_spread": top_bottom,
                "monotonicity": monotonicity,
                "mean_alpha_by_quintile": [q["mean_alpha"] for q in quintiles],
                "quintiles": quintiles,
                "t_stat": _t_stat(all_alpha),
                "sample_size": len(all_alpha),
                "outlier_contribution": _outlier_contribution(all_alpha),
            }
        report[key] = component_report
    return report


def build_composite_family_scores(panel: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not panel:
        return panel
    z_pools: dict[str, list[float]] = {}
    for fields in COMPONENT_GROUPS.values():
        for field in fields:
            vals = [float(row[field]) for row in panel if row.get(field) is not None]
            if vals:
                z_pools[field] = vals
    scored: list[dict[str, Any]] = []
    for row in panel:
        updated = dict(row)
        zvals = {field: _zscore(_safe_float(row.get(field)), values) for field, values in z_pools.items()}
        def avg(fields: list[str]) -> float | None:
            vals = [zvals[field] for field in fields if zvals.get(field) is not None]
            return _mean([float(v) for v in vals]) if vals else None
        momentum = avg(COMPONENT_GROUPS["momentum"])
        breadth = avg(COMPONENT_GROUPS["breadth"])
        flow = avg(COMPONENT_GROUPS["flow"])
        crowding = avg(COMPONENT_GROUPS["crowding"])
        macro = avg(COMPONENT_GROUPS["macro"])
        updated["momentum_acceleration_only"] = momentum
        updated["breadth_only"] = breadth
        updated["flow_only"] = flow
        updated["acceleration_plus_breadth"] = _mean([v for v in [momentum, breadth] if v is not None])
        updated["acceleration_plus_flow"] = _mean([v for v in [momentum, flow] if v is not None])
        updated["acceleration_plus_breadth_minus_crowding"] = (
            _mean([v for v in [momentum, breadth] if v is not None]) - (crowding or 0.0)
            if momentum is not None or breadth is not None
            else None
        )
        updated["acceleration_plus_breadth_plus_flow_minus_crowding"] = (
            _mean([v for v in [momentum, breadth, flow] if v is not None]) - (crowding or 0.0)
            if momentum is not None or breadth is not None or flow is not None
            else None
        )
        updated["macro_adjusted_theme_score"] = (
            _mean([v for v in [momentum, breadth, flow] if v is not None]) + 0.25 * (macro or 0.0) - 0.5 * (crowding or 0.0)
            if momentum is not None or breadth is not None or flow is not None
            else None
        )
        scored.append(updated)
    return scored


def _portfolio_metrics(returns: list[float], alphas: list[float], selections: list[list[str]]) -> dict[str, Any]:
    equity = 1.0
    peak = 1.0
    worst = 0.0
    for ret in returns:
        equity *= 1.0 + ret
        peak = max(peak, equity)
        worst = min(worst, equity / peak - 1.0)
    turnover = 0.0
    for prev, curr in zip(selections, selections[1:]):
        prev_set = set(prev)
        curr_set = set(curr)
        union = len(prev_set | curr_set) or 1
        turnover += 1.0 - (len(prev_set & curr_set) / union)
    subperiods = 4
    chunk = max(1, len(alphas) // subperiods)
    stability = [_mean(alphas[i:i + chunk]) for i in range(0, len(alphas), chunk)]
    return {
        "mean_alpha": _mean(alphas),
        "cumulative_return": round(equity - 1.0, 6),
        "sharpe_like": _t_stat(alphas),
        "max_drawdown": round(worst, 6),
        "turnover": round(turnover / max(1, len(selections) - 1), 6) if selections else None,
        "hit_rate": _hit_rate(returns),
        "stability_score": _mean([value for value in stability if value is not None]),
    }


def run_static_vs_dynamic_validation(panel: list[dict[str, Any]], *, composite_keys: list[str]) -> dict[str, Any]:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in panel:
        by_date[str(row["date"])].append(row)
    report: dict[str, Any] = {}
    for key in composite_keys:
        family: dict[str, Any] = {}
        for label, horizon, top_n in (
            ("weekly_top1", 5, 1),
            ("weekly_top2", 5, 2),
            ("weekly_top3", 5, 3),
            ("monthly_top1", 20, 1),
            ("monthly_top2", 20, 2),
            ("monthly_top3", 20, 3),
        ):
            returns: list[float] = []
            alphas: list[float] = []
            picks: list[list[str]] = []
            for day_rows in by_date.values():
                usable = [row for row in day_rows if row.get(key) is not None]
                if not usable:
                    continue
                chosen = sorted(usable, key=lambda row: float(row[key]), reverse=True)[:top_n]
                sel_ret = [float(row[f"equal_weight_return_{horizon}d"]) for row in chosen if row.get(f"equal_weight_return_{horizon}d") is not None]
                sel_alpha = [float(row[f"equal_weight_alpha_{horizon}d"]) for row in chosen if row.get(f"equal_weight_alpha_{horizon}d") is not None]
                if sel_ret and sel_alpha:
                    returns.append(statistics.mean(sel_ret))
                    alphas.append(statistics.mean(sel_alpha))
                    picks.append([str(row["theme_name"]) for row in chosen])
            family[label] = _portfolio_metrics(returns, alphas, picks)
        # static references
        def static_theme(names: set[str]) -> dict[str, Any]:
            returns: list[float] = []
            alphas: list[float] = []
            picks: list[list[str]] = []
            for day_rows in by_date.values():
                chosen = [row for row in day_rows if str(row["theme_name"]) in names]
                if not chosen:
                    continue
                sel_ret = [float(row["equal_weight_return_20d"]) for row in chosen if row.get("equal_weight_return_20d") is not None]
                sel_alpha = [float(row["equal_weight_alpha_20d"]) for row in chosen if row.get("equal_weight_alpha_20d") is not None]
                if sel_ret and sel_alpha:
                    returns.append(statistics.mean(sel_ret))
                    alphas.append(statistics.mean(sel_alpha))
                    picks.append([str(row["theme_name"]) for row in chosen])
            return _portfolio_metrics(returns, alphas, picks)
        family["static_emerging_tech"] = static_theme({"Emerging Tech"})
        family["static_energy"] = static_theme({"Energy"})
        family["static_emerging_plus_energy"] = static_theme({"Emerging Tech", "Energy"})
        family["SPY"] = {"mean_alpha": 0.0, "cumulative_return": None, "sharpe_like": None, "max_drawdown": None, "turnover": 0.0, "hit_rate": None, "stability_score": None}
        family["QQQ"] = {"mean_alpha": 0.0, "cumulative_return": None, "sharpe_like": None, "max_drawdown": None, "turnover": 0.0, "hit_rate": None, "stability_score": None}
        report[key] = family
    return report


def run_walk_forward_validation(panel: list[dict[str, Any]], *, composite_keys: list[str]) -> dict[str, Any]:
    dates = sorted({str(row["date"]) for row in panel})
    fold_size = max(1, len(dates) // 4)
    report: dict[str, Any] = {}
    for key in composite_keys:
        folds: list[dict[str, Any]] = []
        for start in range(fold_size, len(dates), fold_size):
            train_dates = set(dates[:start])
            test_dates = set(dates[start:start + fold_size])
            if not test_dates:
                continue
            train_rows = [row for row in panel if row["date"] in train_dates and row.get(key) is not None and row.get("equal_weight_alpha_20d") is not None]
            test_rows = [row for row in panel if row["date"] in test_dates and row.get(key) is not None and row.get("equal_weight_alpha_20d") is not None]
            if len(train_rows) < 5 or len(test_rows) < 2:
                continue
            train_ic = _corr([float(row[key]) for row in train_rows], [float(row["equal_weight_alpha_20d"]) for row in train_rows]) or 0.0
            sign = 1.0 if train_ic >= 0 else -1.0
            by_test_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for row in test_rows:
                by_test_date[str(row["date"])].append(row)
            oos_alpha: list[float] = []
            oos_ic_vals: list[float] = []
            for day_rows in by_test_date.values():
                xs = [sign * float(row[key]) for row in day_rows]
                ys = [float(row["equal_weight_alpha_20d"]) for row in day_rows]
                if len(xs) >= 2:
                    ic = _corr(xs, ys)
                    if ic is not None:
                        oos_ic_vals.append(ic)
                chosen = max(day_rows, key=lambda row: sign * float(row[key]))
                oos_alpha.append(float(chosen["equal_weight_alpha_20d"]))
            folds.append(
                {
                    "train_end": max(train_dates),
                    "test_start": min(test_dates),
                    "test_end": max(test_dates),
                    "train_ic": round(train_ic, 6),
                    "oos_ic": _mean(oos_ic_vals),
                    "oos_mean_alpha": _mean(oos_alpha),
                }
            )
        report[key] = {
            "folds": folds,
            "oos_mean_alpha": _mean([float(f["oos_mean_alpha"]) for f in folds if f.get("oos_mean_alpha") is not None]),
            "oos_ic_mean": _mean([float(f["oos_ic"]) for f in folds if f.get("oos_ic") is not None]),
        }
    return report


def build_phase3_1_verdict(*, component_report: dict[str, Any], composite_validation_report: dict[str, Any]) -> dict[str, Any]:
    best_component = None
    best_spread = -math.inf
    for key, report in component_report.items():
        spread = _safe_float((report.get("20d") or {}).get("top_bottom_spread"))
        if spread is not None and spread > best_spread:
            best_component = key
            best_spread = spread
    best_composite = None
    best_oos = -math.inf
    for key, report in composite_validation_report.items():
        monthly = report.get("monthly_top1") or {}
        static_et = report.get("static_emerging_tech") or {}
        static_both = report.get("static_emerging_plus_energy") or {}
        walk = report.get("walk_forward") or {}
        score = _safe_float(monthly.get("mean_alpha")) or -math.inf
        if score > best_oos:
            best_oos = score
            best_composite = key
        beats_static = score > (_safe_float(static_et.get("mean_alpha")) or 0.0) and score > (_safe_float(static_both.get("mean_alpha")) or 0.0)
        component_20d = (component_report.get(best_component) or {}).get("20d") or {}
        has_structural_signal = (
            (_safe_float(component_20d.get("ic")) or 0.0) > 0.03
            and (_safe_float(component_20d.get("rank_ic")) or 0.0) > 0.03
            and bool(component_20d.get("monotonicity"))
        )
        if (
            beats_static
            and (_safe_float(monthly.get("stability_score")) or 0.0) > 0
            and (_safe_float(walk.get("oos_mean_alpha")) or 0.0) > 0
            and (_safe_float(walk.get("oos_ic_mean")) or 0.0) > 0
            and has_structural_signal
        ):
            return {"final_verdict": "THEME_SCORE_REDEFINED_CONFIRMED", "best_component": best_component, "best_composite": key}
    if best_component and best_component.startswith("momentum"):
        return {"final_verdict": "MOMENTUM_ACCELERATION_ALPHA_FOUND", "best_component": best_component, "best_composite": best_composite}
    if best_component and "breadth" in best_component:
        return {"final_verdict": "BREADTH_ALPHA_FOUND", "best_component": best_component, "best_composite": best_composite}
    if best_component and ("volume" in best_component or "flow" in best_component or "accumulation" in best_component):
        return {"final_verdict": "FLOW_ALPHA_FOUND", "best_component": best_component, "best_composite": best_composite}
    if best_composite:
        return {"final_verdict": "STATIC_THEME_BASKET_REMAINS_BEST", "best_component": best_component, "best_composite": best_composite}
    return {"final_verdict": "NO_PREDICTIVE_THEME_SCORE_FOUND", "best_component": None, "best_composite": None}


def build_summary_markdown(*, verdict: dict[str, Any], component_report: dict[str, Any], composite_report: dict[str, Any]) -> str:
    lines = [
        "# Phase 3.1 Theme Score Re-definition Summary",
        "",
        f"- Final verdict: `{verdict['final_verdict']}`",
        f"- Best component: `{verdict.get('best_component')}`",
        f"- Best composite: `{verdict.get('best_composite')}`",
        "",
    ]
    best_component = verdict.get("best_component")
    if best_component and best_component in component_report:
        lines.extend(
            [
                "## Best Component",
                f"- 20d IC: `{component_report[best_component]['20d'].get('ic')}`",
                f"- 20d rank IC: `{component_report[best_component]['20d'].get('rank_ic')}`",
                f"- 20d top-bottom spread: `{component_report[best_component]['20d'].get('top_bottom_spread')}`",
                "",
            ]
        )
    best_composite = verdict.get("best_composite")
    if best_composite and best_composite in composite_report:
        monthly = composite_report[best_composite]["monthly_top1"]
        lines.extend(
            [
                "## Best Composite",
                f"- Monthly top1 mean alpha: `{monthly.get('mean_alpha')}`",
                f"- Monthly top1 cumulative return: `{monthly.get('cumulative_return')}`",
                f"- Monthly top1 max drawdown: `{monthly.get('max_drawdown')}`",
                "",
            ]
        )
    return "\n".join(lines) + "\n"


def run_phase3_1(*, raw_replay: Path, cache_path: Path, out_json: Path, out_md: Path) -> dict[str, Any]:
    rows = phase21.build_audit_rows(raw_replay, cache_path)
    panel = build_theme_date_panel(rows)
    panel = build_composite_family_scores(panel)
    component_keys = [field for fields in COMPONENT_GROUPS.values() for field in fields if any(row.get(field) is not None for row in panel)]
    component_report = test_component_predictiveness(panel, component_keys=component_keys)
    composite_report = run_static_vs_dynamic_validation(panel, composite_keys=COMPOSITE_FAMILIES)
    walk_forward = run_walk_forward_validation(panel, composite_keys=COMPOSITE_FAMILIES)
    for key in COMPOSITE_FAMILIES:
        composite_report.setdefault(key, {})
        composite_report[key]["walk_forward"] = walk_forward.get(key, {})
    verdict = build_phase3_1_verdict(component_report=component_report, composite_validation_report=composite_report)
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "raw_replay": str(raw_replay),
        "theme_date_panel_count": len(panel),
        "component_groups": COMPONENT_GROUPS,
        "component_predictiveness": component_report,
        "composite_validation": composite_report,
        "walk_forward_validation": walk_forward,
        "final_verdict": verdict["final_verdict"],
        "best_component": verdict["best_component"],
        "best_composite": verdict["best_composite"],
    }
    out_json.write_text(json.dumps(payload, indent=2) + "\n")
    out_md.write_text(build_summary_markdown(verdict=verdict, component_report=component_report, composite_report=composite_report))
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Phase 3.1 theme score re-definition audit.")
    parser.add_argument("--raw-replay", type=Path, default=DEFAULT_RAW_REPLAY)
    parser.add_argument("--cache-path", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_MD)
    args = parser.parse_args()
    payload = run_phase3_1(raw_replay=args.raw_replay, cache_path=args.cache_path, out_json=args.out_json, out_md=args.out_md)
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
