"""
Phase 3.2 - Theme Score Kill Test.

Audit-only methodology:
- do not add new score features
- do not optimize production ranking, execution, or funnel logic
- stress the remaining candidate theme scores for deployable predictive value
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import phase2_1_source_isolation_audit as phase21
import phase3_1_theme_score_redefinition_audit as phase31


REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_RAW_REPLAY = REPO_ROOT / "full_agent_replay_24m.json"
DEFAULT_CACHE = REPO_ROOT / "tmp" / "phase3_2_candidate_panel.json"
DEFAULT_JSON = REPO_ROOT / "phase3_2_theme_score_kill_test_report.json"
DEFAULT_MD = REPO_ROOT / "phase3_2_theme_score_kill_test_summary.md"

CANDIDATE_SCORES = [
    "macro_adjusted_theme_score",
    "flow_only",
    "momentum_accel_5v20",
    "theme_rs_accel_vs_qqq",
]

MODE_KEYS = [
    "long_top_quantile",
    "long_bottom_quantile",
    "long_middle_quantile",
    "avoid_top_quantile",
    "top_minus_bottom",
    "bottom_minus_top",
    "u_shape",
    "inverted_u",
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
    if stdev == 0:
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


def _group_by_date(panel: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in panel:
        by_date[str(row["date"])].append(row)
    return by_date


def load_theme_panel(raw_replay: Path, cache_path: Path) -> list[dict[str, Any]]:
    rows = phase21.build_audit_rows(raw_replay, cache_path)
    panel = phase31.build_theme_date_panel(rows)
    return phase31.build_composite_family_scores(panel)


def build_fixed_universe_panel(panel: list[dict[str, Any]]) -> dict[str, Any]:
    fixed_theme_universe = sorted({str(row["theme_name"]) for row in panel})
    by_date = _group_by_date(panel)
    coverage_by_date: dict[str, dict[str, Any]] = {}
    filtered_panel = [dict(row) for row in panel if str(row["theme_name"]) in fixed_theme_universe]
    for day, day_rows in by_date.items():
        present = sorted({str(row["theme_name"]) for row in day_rows if str(row["theme_name"]) in fixed_theme_universe})
        missing = sorted(set(fixed_theme_universe) - set(present))
        coverage_by_date[day] = {
            "present": len(present),
            "missing": len(missing),
            "present_themes": present,
            "missing_themes": missing,
        }
    return {
        "panel": filtered_panel,
        "fixed_theme_universe": fixed_theme_universe,
        "coverage_by_date": coverage_by_date,
    }


def _zscore_by_day(day_rows: list[dict[str, Any]], score_key: str) -> dict[str, float]:
    usable = [row for row in day_rows if row.get(score_key) is not None]
    if not usable:
        return {}
    values = [float(row[score_key]) for row in usable]
    mean = statistics.mean(values)
    stdev = statistics.pstdev(values)
    if stdev == 0:
        return {str(row["theme_name"]): 0.0 for row in usable}
    return {str(row["theme_name"]): (float(row[score_key]) - mean) / stdev for row in usable}


def _ordered_quantiles(day_rows: list[dict[str, Any]], score_key: str) -> list[list[dict[str, Any]]]:
    usable = [row for row in day_rows if row.get(score_key) is not None and row.get("equal_weight_alpha_20d") is not None]
    if len(usable) < 3:
        return []
    ordered = sorted(usable, key=lambda row: float(row[score_key]))
    buckets: list[list[dict[str, Any]]] = []
    size = len(ordered)
    for idx in range(5):
        start = math.floor(idx * size / 5)
        end = math.floor((idx + 1) * size / 5)
        if end <= start:
            continue
        buckets.append(ordered[start:end])
    return buckets


def _mode_signal(day_rows: list[dict[str, Any]], score_key: str, mode_key: str) -> tuple[list[float], list[float]]:
    usable = [row for row in day_rows if row.get(score_key) is not None and row.get("equal_weight_alpha_20d") is not None]
    if len(usable) < 2:
        return [], []
    raw_scores = [float(row[score_key]) for row in usable]
    zscores = _zscore_by_day(usable, score_key)
    if mode_key == "long_top_quantile":
        signal = raw_scores
    elif mode_key == "long_bottom_quantile":
        signal = [-value for value in raw_scores]
    elif mode_key == "long_middle_quantile":
        signal = [-abs(zscores[str(row["theme_name"])]) for row in usable]
    elif mode_key == "avoid_top_quantile":
        quantiles = _ordered_quantiles(usable, score_key)
        top_names = {str(row["theme_name"]) for row in quantiles[-1]} if quantiles else set()
        signal = [0.0 if str(row["theme_name"]) in top_names else 1.0 for row in usable]
    elif mode_key == "top_minus_bottom":
        signal = raw_scores
    elif mode_key == "bottom_minus_top":
        signal = [-value for value in raw_scores]
    elif mode_key == "u_shape":
        signal = [abs(zscores[str(row["theme_name"])]) for row in usable]
    elif mode_key == "inverted_u":
        signal = [-abs(zscores[str(row["theme_name"])]) for row in usable]
    else:
        signal = raw_scores
    outcomes = [float(row["equal_weight_alpha_20d"]) for row in usable]
    return signal, outcomes


def _select_mode_rows(day_rows: list[dict[str, Any]], score_key: str, mode_key: str) -> list[dict[str, Any]]:
    quantiles = _ordered_quantiles(day_rows, score_key)
    if not quantiles:
        return []
    top = quantiles[-1]
    bottom = quantiles[0]
    middle = quantiles[len(quantiles) // 2]
    if mode_key == "long_top_quantile":
        return top
    if mode_key == "long_bottom_quantile":
        return bottom
    if mode_key == "long_middle_quantile":
        return middle
    if mode_key == "avoid_top_quantile":
        top_names = {str(row["theme_name"]) for row in top}
        return [row for row in day_rows if row.get(score_key) is not None and str(row["theme_name"]) not in top_names]
    if mode_key == "u_shape":
        selected = top + bottom
        seen = set()
        deduped = []
        for row in selected:
            theme = str(row["theme_name"])
            if theme not in seen:
                deduped.append(row)
                seen.add(theme)
        return deduped
    if mode_key == "inverted_u":
        extreme_names = {str(row["theme_name"]) for row in top + bottom}
        return [row for row in day_rows if row.get(score_key) is not None and str(row["theme_name"]) not in extreme_names]
    return []


def _mode_daily_value(day_rows: list[dict[str, Any]], score_key: str, mode_key: str, horizon: int) -> tuple[float | None, float | None, list[str]]:
    ret_key = f"equal_weight_return_{horizon}d"
    alpha_key = f"equal_weight_alpha_{horizon}d"
    if mode_key in {"top_minus_bottom", "bottom_minus_top"}:
        quantiles = _ordered_quantiles(day_rows, score_key)
        if len(quantiles) < 2:
            return None, None, []
        top = quantiles[-1]
        bottom = quantiles[0]
        top_ret = [float(row[ret_key]) for row in top if row.get(ret_key) is not None]
        bottom_ret = [float(row[ret_key]) for row in bottom if row.get(ret_key) is not None]
        top_alpha = [float(row[alpha_key]) for row in top if row.get(alpha_key) is not None]
        bottom_alpha = [float(row[alpha_key]) for row in bottom if row.get(alpha_key) is not None]
        if not top_ret or not bottom_ret or not top_alpha or not bottom_alpha:
            return None, None, []
        sign = 1.0 if mode_key == "top_minus_bottom" else -1.0
        return (
            round(sign * (statistics.mean(top_ret) - statistics.mean(bottom_ret)), 6),
            round(sign * (statistics.mean(top_alpha) - statistics.mean(bottom_alpha)), 6),
            [str(row["theme_name"]) for row in top + bottom],
        )
    selected = _select_mode_rows(day_rows, score_key, mode_key)
    returns = [float(row[ret_key]) for row in selected if row.get(ret_key) is not None]
    alphas = [float(row[alpha_key]) for row in selected if row.get(alpha_key) is not None]
    if not returns or not alphas:
        return None, None, []
    return round(statistics.mean(returns), 6), round(statistics.mean(alphas), 6), [str(row["theme_name"]) for row in selected]


def run_reverse_and_nonlinear_ranking_test(panel: list[dict[str, Any]], *, score_keys: list[str], horizon: int = 20) -> dict[str, Any]:
    by_date = _group_by_date(panel)
    report: dict[str, Any] = {}
    for score_key in score_keys:
        score_report: dict[str, Any] = {}
        top_alphas: list[float] = []
        middle_alphas: list[float] = []
        extreme_alphas: list[float] = []
        for mode_key in MODE_KEYS:
            ic_values: list[float] = []
            rank_ic_values: list[float] = []
            daily_returns: list[float] = []
            daily_alphas: list[float] = []
            theme_counter: Counter[str] = Counter()
            for day_rows in by_date.values():
                xs, ys = _mode_signal(day_rows, score_key, mode_key)
                if len(xs) >= 2:
                    ic = _corr(xs, ys)
                    rank_ic = _corr(_rankdata(xs), _rankdata(ys))
                    if ic is not None:
                        ic_values.append(ic)
                    if rank_ic is not None:
                        rank_ic_values.append(rank_ic)
                ret, alpha, names = _mode_daily_value(day_rows, score_key, mode_key, horizon)
                if ret is not None and alpha is not None:
                    daily_returns.append(ret)
                    daily_alphas.append(alpha)
                    theme_counter.update(names)
            if mode_key == "long_top_quantile":
                top_alphas = daily_alphas[:]
            elif mode_key == "long_middle_quantile":
                middle_alphas = daily_alphas[:]
            elif mode_key == "u_shape":
                extreme_alphas = daily_alphas[:]
            score_report[mode_key] = {
                "ic": _mean(ic_values),
                "rank_ic": _mean(rank_ic_values),
                "mean_alpha": _mean(daily_alphas),
                "median_alpha": _median(daily_alphas),
                "hit_rate": _hit_rate(daily_returns),
                "t_stat": _t_stat(daily_alphas),
                "sample_size": len(daily_alphas),
                "outlier_contribution": _outlier_contribution(daily_alphas),
                "selected_theme_share": {
                    theme: round(count / sum(theme_counter.values()), 6)
                    for theme, count in theme_counter.items()
                } if theme_counter else {},
            }
        top_mean = score_report["long_top_quantile"]["mean_alpha"]
        bottom_mean = score_report["long_bottom_quantile"]["mean_alpha"]
        middle_mean = score_report["long_middle_quantile"]["mean_alpha"]
        extreme_mean = score_report["u_shape"]["mean_alpha"]
        score_report["top_bottom_spread"] = (
            round(float(top_mean) - float(bottom_mean), 6)
            if top_mean is not None and bottom_mean is not None
            else None
        )
        score_report["middle_vs_extreme_spread"] = (
            round(float(middle_mean) - float(extreme_mean), 6)
            if middle_mean is not None and extreme_mean is not None
            else None
        )
        report[score_key] = score_report
    return report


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
    chunk = max(1, len(alphas) // 4)
    stability = [_mean(alphas[i:i + chunk]) for i in range(0, len(alphas), chunk)]
    return {
        "mean_return": _mean(returns),
        "mean_alpha": _mean(alphas),
        "median_alpha": _median(alphas),
        "hit_rate": _hit_rate(returns),
        "t_stat": _t_stat(alphas),
        "outlier_contribution": _outlier_contribution(alphas),
        "cumulative_return": round(equity - 1.0, 6),
        "max_drawdown": round(worst, 6),
        "turnover": round(turnover / max(1, len(selections) - 1), 6) if selections else None,
        "stability_score": _mean([value for value in stability if value is not None]),
        "sample_size": len(alphas),
    }


def _transform_value(row: dict[str, Any], day_rows: list[dict[str, Any]], score_key: str, mode_key: str) -> float | None:
    score = _safe_float(row.get(score_key))
    if score is None:
        return None
    zscores = _zscore_by_day(day_rows, score_key)
    theme = str(row["theme_name"])
    if mode_key in {"long_top_quantile", "top_minus_bottom"}:
        return score
    if mode_key in {"long_bottom_quantile", "bottom_minus_top"}:
        return -score
    if mode_key == "long_middle_quantile":
        return -abs(zscores.get(theme, 0.0))
    if mode_key == "avoid_top_quantile":
        quantiles = _ordered_quantiles(day_rows, score_key)
        top_names = {str(item["theme_name"]) for item in quantiles[-1]} if quantiles else set()
        return 0.0 if theme in top_names else 1.0
    if mode_key == "u_shape":
        return abs(zscores.get(theme, 0.0))
    if mode_key == "inverted_u":
        return -abs(zscores.get(theme, 0.0))
    return score


def _dynamic_portfolio(panel: list[dict[str, Any]], score_key: str, mode_key: str, horizon: int, top_n: int) -> dict[str, Any]:
    by_date = _group_by_date(panel)
    ret_key = f"equal_weight_return_{horizon}d"
    alpha_key = f"equal_weight_alpha_{horizon}d"
    returns: list[float] = []
    alphas: list[float] = []
    picks: list[list[str]] = []
    for day_rows in by_date.values():
        ranked: list[tuple[float, dict[str, Any]]] = []
        for row in day_rows:
            value = _transform_value(row, day_rows, score_key, mode_key)
            if value is None:
                continue
            ranked.append((value, row))
        if not ranked:
            continue
        chosen = [row for _value, row in sorted(ranked, key=lambda item: item[0], reverse=True)[:top_n]]
        chosen_ret = [float(row[ret_key]) for row in chosen if row.get(ret_key) is not None]
        chosen_alpha = [float(row[alpha_key]) for row in chosen if row.get(alpha_key) is not None]
        if chosen_ret and chosen_alpha:
            returns.append(statistics.mean(chosen_ret))
            alphas.append(statistics.mean(chosen_alpha))
            picks.append([str(row["theme_name"]) for row in chosen])
    return _portfolio_metrics(returns, alphas, picks)


def _static_benchmark(panel: list[dict[str, Any]], names: set[str], horizon: int) -> dict[str, Any]:
    by_date = _group_by_date(panel)
    ret_key = f"equal_weight_return_{horizon}d"
    alpha_key = f"equal_weight_alpha_{horizon}d"
    returns: list[float] = []
    alphas: list[float] = []
    picks: list[list[str]] = []
    for day_rows in by_date.values():
        chosen = [row for row in day_rows if str(row["theme_name"]) in names]
        chosen_ret = [float(row[ret_key]) for row in chosen if row.get(ret_key) is not None]
        chosen_alpha = [float(row[alpha_key]) for row in chosen if row.get(alpha_key) is not None]
        if chosen_ret and chosen_alpha:
            returns.append(statistics.mean(chosen_ret))
            alphas.append(statistics.mean(chosen_alpha))
            picks.append([str(row["theme_name"]) for row in chosen])
    return _portfolio_metrics(returns, alphas, picks)


def run_dynamic_benchmark_test(panel: list[dict[str, Any]], *, score_keys: list[str], mode_keys: list[str], horizon: int = 20) -> dict[str, Any]:
    report: dict[str, Any] = {}
    all_themes = sorted({str(row["theme_name"]) for row in panel})
    theme_alpha_map = {theme: _static_benchmark(panel, {theme}, horizon).get("mean_alpha") or -math.inf for theme in all_themes}
    best_ex_post_theme = max(theme_alpha_map, key=theme_alpha_map.get) if theme_alpha_map else None
    benchmarks = {
        "static_emerging_tech": _static_benchmark(panel, {"Emerging Tech"}, horizon),
        "static_energy": _static_benchmark(panel, {"Energy"}, horizon),
        "static_emerging_plus_energy": _static_benchmark(panel, {"Emerging Tech", "Energy"}, horizon),
        "static_best_ex_post_single_theme": _static_benchmark(panel, {best_ex_post_theme}, horizon) if best_ex_post_theme else {},
        "static_equal_weight_all_themes": _static_benchmark(panel, set(all_themes), horizon),
        "SPY": {"mean_alpha": 0.0},
        "QQQ": {"mean_alpha": 0.0},
    }
    if best_ex_post_theme:
        benchmarks["static_best_ex_post_single_theme"]["theme_name"] = best_ex_post_theme
    for score_key in score_keys:
        score_report: dict[str, Any] = {}
        for mode_key in mode_keys:
            mode_report = {
                "weekly_top1": _dynamic_portfolio(panel, score_key, mode_key, 5, 1),
                "weekly_top2": _dynamic_portfolio(panel, score_key, mode_key, 5, 2),
                "weekly_top3": _dynamic_portfolio(panel, score_key, mode_key, 5, 3),
                "monthly_top1": _dynamic_portfolio(panel, score_key, mode_key, horizon, 1),
                "monthly_top2": _dynamic_portfolio(panel, score_key, mode_key, horizon, 2),
                "monthly_top3": _dynamic_portfolio(panel, score_key, mode_key, horizon, 3),
            }
            mode_report.update({key: dict(value) for key, value in benchmarks.items()})
            score_report[mode_key] = mode_report
        report[score_key] = score_report
    return report


def run_oos_walk_forward_test(panel: list[dict[str, Any]], *, score_keys: list[str], mode_keys: list[str], horizon: int = 20) -> dict[str, Any]:
    dates = sorted({str(row["date"]) for row in panel})
    fold_size = max(1, len(dates) // 4)
    ret_key = f"equal_weight_return_{horizon}d"
    alpha_key = f"equal_weight_alpha_{horizon}d"
    report: dict[str, Any] = {}
    for score_key in score_keys:
        score_report: dict[str, Any] = {}
        for mode_key in mode_keys:
            folds: list[dict[str, Any]] = []
            all_fold_alphas: list[float] = []
            all_fold_returns: list[float] = []
            all_selected_themes: Counter[str] = Counter()
            static_et_energy_alphas: list[float] = []
            for start in range(fold_size, len(dates), fold_size):
                test_dates = set(dates[start:start + fold_size])
                if not test_dates:
                    continue
                test_rows = [row for row in panel if row["date"] in test_dates]
                by_date = _group_by_date(test_rows)
                fold_alphas: list[float] = []
                fold_returns: list[float] = []
                fold_ic_vals: list[float] = []
                fold_rank_ic_vals: list[float] = []
                fold_theme_counter: Counter[str] = Counter()
                static_fold_alphas: list[float] = []
                for day_rows in by_date.values():
                    xs, ys = _mode_signal(day_rows, score_key, mode_key)
                    if len(xs) >= 2:
                        ic = _corr(xs, ys)
                        rank_ic = _corr(_rankdata(xs), _rankdata(ys))
                        if ic is not None:
                            fold_ic_vals.append(ic)
                        if rank_ic is not None:
                            fold_rank_ic_vals.append(rank_ic)
                    ret, alpha, names = _mode_daily_value(day_rows, score_key, mode_key, horizon)
                    if ret is not None and alpha is not None:
                        fold_returns.append(ret)
                        fold_alphas.append(alpha)
                        fold_theme_counter.update(names)
                    et_en = [row for row in day_rows if str(row["theme_name"]) in {"Emerging Tech", "Energy"}]
                    vals = [float(row[alpha_key]) for row in et_en if row.get(alpha_key) is not None]
                    if vals:
                        static_fold_alphas.append(statistics.mean(vals))
                if not fold_alphas:
                    continue
                static_mean = statistics.mean(static_fold_alphas) if static_fold_alphas else None
                folds.append(
                    {
                        "test_start": min(test_dates),
                        "test_end": max(test_dates),
                        "mean_alpha": _mean(fold_alphas),
                        "median_alpha": _median(fold_alphas),
                        "hit_rate": _hit_rate(fold_returns),
                        "ic": _mean(fold_ic_vals),
                        "rank_ic": _mean(fold_rank_ic_vals),
                        "sample_size": len(fold_alphas),
                        "selected_theme_share": {
                            theme: round(count / sum(fold_theme_counter.values()), 6)
                            for theme, count in fold_theme_counter.items()
                        } if fold_theme_counter else {},
                        "static_emerging_plus_energy_mean_alpha": round(static_mean, 6) if static_mean is not None else None,
                        "oos_excess_vs_static_emerging_plus_energy": (
                            round(statistics.mean(fold_alphas) - static_mean, 6)
                            if static_mean is not None
                            else None
                        ),
                    }
                )
                all_fold_alphas.extend(fold_alphas)
                all_fold_returns.extend(fold_returns)
                all_selected_themes.update(fold_theme_counter)
                static_et_energy_alphas.extend(static_fold_alphas)
            positive_folds = [float(fold["mean_alpha"]) for fold in folds if fold.get("mean_alpha") is not None and float(fold["mean_alpha"]) > 0]
            total_positive = sum(positive_folds)
            max_positive = max(positive_folds) if positive_folds else 0.0
            total_selections = sum(all_selected_themes.values())
            dominant_theme_share = max(all_selected_themes.values()) / total_selections if total_selections else 0.0
            score_report[mode_key] = {
                "folds": folds,
                "oos_mean_alpha": _mean(all_fold_alphas),
                "median_alpha": _median(all_fold_alphas),
                "hit_rate": _hit_rate(all_fold_returns),
                "oos_ic_mean": _mean([float(fold["ic"]) for fold in folds if fold.get("ic") is not None]),
                "oos_rank_ic_mean": _mean([float(fold["rank_ic"]) for fold in folds if fold.get("rank_ic") is not None]),
                "stability_by_fold": [fold.get("mean_alpha") for fold in folds],
                "oos_excess_vs_static_emerging_plus_energy": (
                    round((statistics.mean(all_fold_alphas) - statistics.mean(static_et_energy_alphas)), 6)
                    if all_fold_alphas and static_et_energy_alphas
                    else None
                ),
                "flag_one_fold_dominance": bool(total_positive > 0 and max_positive / total_positive > 0.6),
                "flag_one_theme_dominance": bool(dominant_theme_share > 0.6),
                "outlier_contribution": _outlier_contribution(all_fold_alphas),
            }
        report[score_key] = score_report
    return report


def build_phase3_2_verdict(*, ranking_report: dict[str, Any], benchmark_report: dict[str, Any], walk_forward_report: dict[str, Any]) -> dict[str, Any]:
    best_candidate: tuple[float, str, str] | None = None
    weak_candidate = False
    any_signal = False
    for score_key, score_modes in walk_forward_report.items():
        for mode_key, walk in score_modes.items():
            ranking = ((ranking_report.get(score_key) or {}).get(mode_key) or {})
            benchmark = ((benchmark_report.get(score_key) or {}).get(mode_key) or {})
            monthly_top1 = benchmark.get("monthly_top1") or {}
            static_et_energy = benchmark.get("static_emerging_plus_energy") or {}
            oos_excess = _safe_float(walk.get("oos_excess_vs_static_emerging_plus_energy"))
            if oos_excess is None:
                monthly_alpha = _safe_float(monthly_top1.get("mean_alpha"))
                static_alpha = _safe_float(static_et_energy.get("mean_alpha"))
                if monthly_alpha is not None and static_alpha is not None:
                    oos_excess = round(monthly_alpha - static_alpha, 6)
            outlier = _safe_float(walk.get("outlier_contribution"))
            if (_safe_float(ranking.get("mean_alpha")) or 0.0) > 0 or (_safe_float(walk.get("oos_mean_alpha")) or 0.0) > 0:
                any_signal = True
            passes = (
                (oos_excess or -math.inf) > 0
                and (_safe_float(walk.get("oos_mean_alpha")) or 0.0) > 0
                and (_safe_float(walk.get("oos_ic_mean")) or 0.0) > 0
                and (_safe_float(walk.get("oos_rank_ic_mean")) or 0.0) > 0
                and (_safe_float(walk.get("median_alpha")) or 0.0) > 0
                and not bool(walk.get("flag_one_fold_dominance"))
                and not bool(walk.get("flag_one_theme_dominance"))
                and ((outlier if outlier is not None else _safe_float(ranking.get("outlier_contribution")) or 1.0) < 0.5)
                and (_safe_float(monthly_top1.get("mean_alpha")) or -math.inf) > (_safe_float(static_et_energy.get("mean_alpha")) or -math.inf)
            )
            score_strength = oos_excess if oos_excess is not None else -math.inf
            if passes:
                candidate = (score_strength, score_key, mode_key)
                if best_candidate is None or candidate[0] > best_candidate[0]:
                    best_candidate = candidate
            elif (
                (_safe_float(walk.get("oos_mean_alpha")) or 0.0) > 0
                and (_safe_float(ranking.get("ic")) or 0.0) > 0
            ):
                weak_candidate = True
    if best_candidate is not None:
        _, best_score, best_mode = best_candidate
        nonlinear_modes = {"long_middle_quantile", "avoid_top_quantile", "u_shape", "inverted_u"}
        return {
            "final_verdict": "NONLINEAR_THEME_SCORE_FOUND" if best_mode in nonlinear_modes else "SCORE_HAS_DEPLOYABLE_ROTATION_ALPHA",
            "best_score": best_score,
            "best_mode": best_mode,
        }
    if weak_candidate:
        return {"final_verdict": "SCORE_ONLY_WEAK_INFORMATION_VALUE", "best_score": None, "best_mode": None}
    if any_signal:
        return {"final_verdict": "STATIC_THEME_BASKET_STILL_DOMINATES", "best_score": None, "best_mode": None}
    return {"final_verdict": "NO_USEFUL_THEME_SCORE_SIGNAL", "best_score": None, "best_mode": None}


def build_summary_markdown(
    *,
    fixed_universe: dict[str, Any],
    verdict: dict[str, Any],
    ranking_report: dict[str, Any],
    benchmark_report: dict[str, Any],
    walk_forward_report: dict[str, Any],
) -> str:
    lines = [
        "# Phase 3.2 Theme Score Kill Test Summary",
        "",
        f"- Final verdict: `{verdict['final_verdict']}`",
        f"- Best score: `{verdict.get('best_score')}`",
        f"- Best mode: `{verdict.get('best_mode')}`",
        f"- Fixed universe size: `{len(fixed_universe['fixed_theme_universe'])}`",
        "",
    ]
    best_score = verdict.get("best_score")
    best_mode = verdict.get("best_mode")
    if best_score and best_mode:
        ranking = ranking_report[best_score][best_mode]
        bench = benchmark_report[best_score][best_mode]
        walk = walk_forward_report[best_score][best_mode]
        lines.extend(
            [
                "## Best Candidate",
                f"- In-sample IC: `{ranking.get('ic')}`",
                f"- In-sample rank IC: `{ranking.get('rank_ic')}`",
                f"- OOS mean alpha: `{walk.get('oos_mean_alpha')}`",
                f"- OOS excess vs static ET+Energy: `{walk.get('oos_excess_vs_static_emerging_plus_energy')}`",
                f"- Monthly top1 alpha: `{bench['monthly_top1'].get('mean_alpha')}`",
                f"- Static ET+Energy alpha: `{bench['static_emerging_plus_energy'].get('mean_alpha')}`",
                "",
            ]
        )
    return "\n".join(lines) + "\n"


def run_phase3_2(*, raw_replay: Path, cache_path: Path, out_json: Path, out_md: Path) -> dict[str, Any]:
    panel = load_theme_panel(raw_replay, cache_path)
    fixed = build_fixed_universe_panel(panel)
    fixed_panel = fixed["panel"]
    ranking_report = run_reverse_and_nonlinear_ranking_test(fixed_panel, score_keys=CANDIDATE_SCORES, horizon=20)
    benchmark_report = run_dynamic_benchmark_test(fixed_panel, score_keys=CANDIDATE_SCORES, mode_keys=MODE_KEYS, horizon=20)
    walk_forward_report = run_oos_walk_forward_test(fixed_panel, score_keys=CANDIDATE_SCORES, mode_keys=MODE_KEYS, horizon=20)
    verdict = build_phase3_2_verdict(
        ranking_report=ranking_report,
        benchmark_report=benchmark_report,
        walk_forward_report=walk_forward_report,
    )
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "raw_replay": str(raw_replay),
        "fixed_theme_universe": fixed["fixed_theme_universe"],
        "coverage_by_date": fixed["coverage_by_date"],
        "theme_date_panel_count": len(fixed_panel),
        "candidate_scores": CANDIDATE_SCORES,
        "mode_keys": MODE_KEYS,
        "reverse_and_nonlinear_ranking_test": ranking_report,
        "static_basket_benchmark_test": benchmark_report,
        "oos_walk_forward_test": walk_forward_report,
        "final_verdict": verdict["final_verdict"],
        "best_score": verdict["best_score"],
        "best_mode": verdict["best_mode"],
    }
    out_json.write_text(json.dumps(payload, indent=2) + "\n")
    out_md.write_text(
        build_summary_markdown(
            fixed_universe=fixed,
            verdict=verdict,
            ranking_report=ranking_report,
            benchmark_report=benchmark_report,
            walk_forward_report=walk_forward_report,
        )
    )
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Phase 3.2 theme score kill test.")
    parser.add_argument("--raw-replay", type=Path, default=DEFAULT_RAW_REPLAY)
    parser.add_argument("--cache-path", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_MD)
    args = parser.parse_args()
    payload = run_phase3_2(
        raw_replay=args.raw_replay,
        cache_path=args.cache_path,
        out_json=args.out_json,
        out_md=args.out_md,
    )
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
