"""Selection-edge validation grid for Phase13 candidate datasets.

Pure analysis helpers. Nothing here changes replay, selector, gates, or
execution behavior.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from typing import Any


EDGE_P_THRESHOLD = 0.05
MIN_EFFECTIVE_N = 20.0
HARD_MIN_DAYS = 10
MIN_CROSS_SECTION = 8
MIN_FORWARD_COVERAGE_RATIO = 0.80
HORIZONS = (3, 5, 10, 21)
PRIMARY_PREDICTOR = "score"
PRIMARY_POPULATION = "full"
PRIMARY_HORIZON = 21
PRIMARY_OUTCOME = "fwd_21d_alpha_vs_qqq"
MIN_LAYER_GROUP_N = 20
DEFAULT_CATEGORICAL_LAYERS = (
    "first_cluster_flag",
    "entry_state",
    "risk_bucket",
    "leader_filter_status",
    "leader_filter_pass",
    "setup_family",
    "raw_signal_source",
    "terminal_stage",
    "terminal_disposition",
)
DEFAULT_CONTINUOUS_LAYERS = (
    "setup_quality_score",
    "leader_filter_score",
    "stop_distance_pct",
    "correlated_open_position_count",
    "same_day_correlated_selected_count",
    "same_day_correlated_top_eligible_count",
)


def snapshot_rank_ics(
    rows: list[dict[str, Any]],
    *,
    predictor: str,
    outcome: str,
    population: str,
    min_cross_section: int = MIN_CROSS_SECTION,
) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if not _population_passes(row, population):
            continue
        x = _float_or_none(row.get(predictor))
        y = _float_or_none(row.get(outcome))
        if x is None or y is None:
            continue
        as_of = str(row.get("as_of") or "")
        timestamp = str(row.get("timestamp") or row.get("snapshot_timestamp") or as_of)
        grouped[(as_of, timestamp)].append({"x": x, "y": y})

    out: list[dict[str, Any]] = []
    for (as_of, timestamp), values in sorted(grouped.items()):
        if len(values) < min_cross_section:
            continue
        rho = _spearman([row["x"] for row in values], [row["y"] for row in values])
        if rho is None:
            continue
        out.append(
            {
                "as_of": as_of,
                "timestamp": timestamp,
                "rho": round(rho, 6),
                "n": len(values),
            }
        )
    return out


def daily_aggregate_ics(snapshot_ics: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in snapshot_ics:
        rho = _float_or_none(row.get("rho"))
        as_of = str(row.get("as_of") or "")
        if as_of and rho is not None:
            grouped[as_of].append(row)

    daily: list[dict[str, Any]] = []
    for as_of, rows in sorted(grouped.items()):
        rhos = [_float_or_none(row.get("rho")) for row in rows]
        clean = [rho for rho in rhos if rho is not None]
        if not clean:
            continue
        daily.append(
            {
                "as_of": as_of,
                "rho_day": round(statistics.median(clean), 6),
                "snapshot_count": len(clean),
                "median_snapshot_n": round(statistics.median([int(row.get("n") or 0) for row in rows]), 6),
            }
        )
    return daily


def fama_macbeth(
    daily_rhos: list[dict[str, Any]],
    *,
    newey_west_lag: int,
) -> dict[str, Any]:
    values = [_float_or_none(row.get("rho_day")) for row in daily_rhos]
    clean = [value for value in values if value is not None]
    n = len(clean)
    lag = max(0, int(newey_west_lag))
    effective_n = round(n / (lag + 1), 6) if n else 0.0
    if not clean:
        return {
            "mean_rho_day": None,
            "newey_west_se": None,
            "t_stat": None,
            "p_value": None,
            "n_days": 0,
            "newey_west_lag": lag,
            "effective_n": effective_n,
        }

    mean = statistics.fmean(clean)
    se = _newey_west_standard_error(clean, lag)
    t_stat = mean / se if se and se > 0 else None
    p_value = _two_sided_normal_p_value(t_stat) if t_stat is not None else None
    return {
        "mean_rho_day": round(mean, 6),
        "newey_west_se": round(se, 6) if se is not None else None,
        "t_stat": round(t_stat, 6) if t_stat is not None else None,
        "p_value": round(p_value, 6) if p_value is not None else None,
        "n_days": n,
        "newey_west_lag": lag,
        "effective_n": effective_n,
    }


def quantile_monotonicity(
    rows: list[dict[str, Any]],
    *,
    predictor: str,
    outcome: str,
    n_buckets: int = 4,
) -> dict[str, Any]:
    pairs = [
        (_float_or_none(row.get(predictor)), _float_or_none(row.get(outcome)))
        for row in rows
    ]
    clean = [(x, y) for x, y in pairs if x is not None and y is not None]
    if len(clean) < max(2, n_buckets):
        return {
            "bucket_count": 0,
            "buckets": [],
            "top_minus_bottom_median": None,
            "monotonicity_rho": None,
        }

    clean.sort(key=lambda item: item[0])
    buckets: list[dict[str, Any]] = []
    total = len(clean)
    bucket_count = max(1, min(int(n_buckets), total))
    for idx in range(bucket_count):
        start = math.floor(idx * total / bucket_count)
        end = math.floor((idx + 1) * total / bucket_count)
        segment = clean[start:end]
        outcomes = [item[1] for item in segment]
        hits = [value for value in outcomes if value > 0]
        buckets.append(
            {
                "bucket": idx + 1,
                "n": len(segment),
                "predictor_min": round(segment[0][0], 6),
                "predictor_max": round(segment[-1][0], 6),
                "median_outcome": round(statistics.median(outcomes), 6),
                "hit_rate": round(len(hits) / len(outcomes), 6) if outcomes else None,
            }
        )

    medians = [bucket["median_outcome"] for bucket in buckets]
    monotonicity = _spearman(list(range(1, len(medians) + 1)), medians)
    return {
        "bucket_count": len(buckets),
        "buckets": buckets,
        "top_minus_bottom_median": round(medians[-1] - medians[0], 6) if medians else None,
        "monotonicity_rho": round(monotonicity, 6) if monotonicity is not None else None,
    }


def layer_feature_panels(
    rows: list[dict[str, Any]],
    *,
    outcome: str = PRIMARY_OUTCOME,
    categorical_features: tuple[str, ...] = DEFAULT_CATEGORICAL_LAYERS,
    continuous_features: tuple[str, ...] = DEFAULT_CONTINUOUS_LAYERS,
    min_group_n: int = MIN_LAYER_GROUP_N,
    min_cross_section: int = MIN_CROSS_SECTION,
    newey_west_lag: int = PRIMARY_HORIZON,
) -> dict[str, Any]:
    """Descriptive selector-layer screen.

    Categorical layers aggregate each group by as_of first, then rank groups by
    daily mean outcome. Continuous layers reuse the same snapshot->daily IC path
    as the primary grid. These are secondary diagnostics, not promotion verdicts.
    """

    categorical = {
        feature: _categorical_layer_panel(
            rows,
            feature=feature,
            outcome=outcome,
            min_group_n=min_group_n,
            newey_west_lag=newey_west_lag,
        )
        for feature in categorical_features
    }
    continuous = {
        feature: _continuous_layer_panel(
            rows,
            feature=feature,
            outcome=outcome,
            min_cross_section=min_cross_section,
            newey_west_lag=newey_west_lag,
        )
        for feature in continuous_features
    }
    return {
        "outcome": outcome,
        "warning": "secondary descriptive layer screen; does not prove causal edge",
        "min_group_n": min_group_n,
        "min_cross_section": min_cross_section,
        "categorical": categorical,
        "continuous": continuous,
    }


def selection_edge_verdict(
    primary_cell: dict[str, Any],
    *,
    primary_coverage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    fm = primary_cell.get("fama_macbeth") or {}
    mono = primary_cell.get("quantile_monotonicity") or {}
    coverage_ratio = _float_or_none((primary_coverage or {}).get("coverage_ratio"))
    min_coverage_ratio = _float_or_none((primary_coverage or {}).get("min_coverage_ratio"))
    forward_coverage_sufficient = (
        True
        if coverage_ratio is None or min_coverage_ratio is None
        else coverage_ratio >= min_coverage_ratio
    )
    n_days = int(_float_or_none(fm.get("n_days")) or 0)
    effective_n = _float_or_none(fm.get("effective_n")) or 0.0
    mean_rho = _float_or_none(fm.get("mean_rho_day"))
    p_value = _float_or_none(fm.get("p_value"))
    spread = _float_or_none(mono.get("top_minus_bottom_median"))
    monotonicity = _float_or_none(mono.get("monotonicity_rho"))

    correct_sign = mean_rho is not None and mean_rho > 0
    monotone = (
        spread is not None
        and spread > 0
        and monotonicity is not None
        and monotonicity > 0
    )
    significant = p_value is not None and p_value < EDGE_P_THRESHOLD
    low_power = effective_n < MIN_EFFECTIVE_N
    underpowered_or_not_significant = low_power or not significant

    if not forward_coverage_sufficient:
        verdict = "NOT_EVALUATED_FORWARD_COVERAGE"
    elif n_days < HARD_MIN_DAYS:
        verdict = "INSUFFICIENT_SAMPLE"
    elif correct_sign and underpowered_or_not_significant:
        verdict = "DIRECTIONAL_SIGNAL_INSUFFICIENT_POWER"
    elif correct_sign and significant and monotone and effective_n >= MIN_EFFECTIVE_N:
        verdict = "SELECTION_EDGE_CONFIRMED"
    elif underpowered_or_not_significant:
        verdict = "NO_POSITIVE_EDGE_INSUFFICIENT_POWER"
    else:
        verdict = "NO_SELECTION_EDGE"

    return {
        "verdict": verdict,
        "n_days": n_days,
        "effective_n": round(effective_n, 6),
        "mean_rho_day": mean_rho,
        "newey_west_p": p_value,
        "correct_sign": correct_sign,
        "low_power": low_power,
        "significant": significant,
        "quantile_monotone": monotone,
        "forward_coverage_sufficient": forward_coverage_sufficient,
        "forward_coverage_ratio": round(coverage_ratio, 6) if coverage_ratio is not None else None,
        "min_forward_coverage_ratio": min_coverage_ratio,
        "edge_p_threshold": EDGE_P_THRESHOLD,
        "min_effective_n": MIN_EFFECTIVE_N,
        "hard_min_days": HARD_MIN_DAYS,
        "power_lever": "More trading days via longer same-pipeline tier1 windows; changing metrics does not fix low effective N.",
    }


def build_grid(
    rows: list[dict[str, Any]],
    *,
    min_cross_section: int = MIN_CROSS_SECTION,
    newey_west_lag_by_horizon: dict[int, int] | None = None,
    evidence_grade: dict[str, Any] | None = None,
) -> dict[str, Any]:
    lag_by_horizon = newey_west_lag_by_horizon or {3: 3, 5: 5, 10: 10, 21: 21}
    horizon_coverage = _horizon_coverage(rows)
    cells: list[dict[str, Any]] = []
    daily_ic_rows: list[dict[str, Any]] = []
    for predictor in ("score", "rank"):
        for population in ("full", "eligible"):
            for horizon in HORIZONS:
                for outcome_kind in ("alpha", "raw"):
                    outcome = (
                        f"fwd_{horizon}d_alpha_vs_qqq"
                        if outcome_kind == "alpha"
                        else f"fwd_{horizon}d_return"
                    )
                    snapshot_ics = snapshot_rank_ics(
                        rows,
                        predictor=predictor,
                        outcome=outcome,
                        population=population,
                        min_cross_section=min_cross_section,
                    )
                    daily = daily_aggregate_ics(snapshot_ics)
                    fm = fama_macbeth(
                        daily,
                        newey_west_lag=lag_by_horizon.get(horizon, horizon),
                    )
                    monotonicity = quantile_monotonicity(
                        [row for row in rows if _population_passes(row, population)],
                        predictor=predictor,
                        outcome=outcome,
                    )
                    coverage = horizon_coverage.get(horizon, {}).get(outcome_kind, {})
                    coverage_ok = coverage.get("status") == "evaluated"
                    if not coverage_ok:
                        status = "not_evaluated_forward_coverage"
                    elif daily:
                        status = "evaluated"
                    else:
                        status = "not_evaluated_min_cross_section"
                    cell = {
                        "predictor": predictor,
                        "population": population,
                        "horizon": horizon,
                        "outcome": outcome,
                        "outcome_kind": outcome_kind,
                        "snapshot_ic_count": len(snapshot_ics),
                        "daily_ic_count": len(daily),
                        "status": status,
                        "fama_macbeth": fm,
                        "quantile_monotonicity": monotonicity,
                        "primary": (
                            predictor == PRIMARY_PREDICTOR
                            and population == PRIMARY_POPULATION
                            and horizon == PRIMARY_HORIZON
                            and outcome == PRIMARY_OUTCOME
                        ),
                    }
                    cells.append(cell)
                    for daily_row in daily:
                        daily_ic_rows.append(
                            {
                                **daily_row,
                                "predictor": predictor,
                                "population": population,
                                "horizon": horizon,
                                "outcome": outcome,
                            }
                        )

    primary_cell = next(cell for cell in cells if cell["primary"])
    primary_coverage = horizon_coverage.get(PRIMARY_HORIZON, {}).get("alpha", {})
    verdict = selection_edge_verdict(primary_cell, primary_coverage=primary_coverage)
    population_notes = _population_notes(cells)
    layer_panels = layer_feature_panels(
        rows,
        outcome=PRIMARY_OUTCOME,
        min_cross_section=min_cross_section,
        newey_west_lag=lag_by_horizon.get(PRIMARY_HORIZON, PRIMARY_HORIZON),
    )
    matched_horizon_diagnostics = matched_horizon_family_diagnostics(
        rows,
        newey_west_lag=lag_by_horizon.get(PRIMARY_HORIZON, PRIMARY_HORIZON),
    )
    return {
        "source": "phase13_selection_edge_grid",
        "warning": "attribution-only, promotes nothing",
        "sample_unit_rule": "snapshot rank ICs are daily-median aggregated before Fama-MacBeth/Newey-West",
        "row_count": len(rows),
        "cell_count": len(cells),
        "primary_cell": primary_cell,
        "cells": cells,
        "daily_ic_rows": daily_ic_rows,
        "population_notes": population_notes,
        "horizon_coverage": horizon_coverage,
        "layer_panels": layer_panels,
        "matched_horizon_diagnostics": matched_horizon_diagnostics,
        "evidence_grade": evidence_grade or _default_evidence_grade(),
        "verdict": verdict,
    }


def _population_passes(row: dict[str, Any], population: str) -> bool:
    if population == "full":
        return True
    if population == "eligible":
        disposition = str(row.get("terminal_disposition") or "").lower()
        return bool(row.get("selected_for_buy")) or bool(row.get("eligible_but_not_bought")) or disposition in {
            "executed_buy",
            "not_selected_by_priority",
            "blocked_execution_gate",
        }
    raise ValueError(f"unsupported population: {population}")


def _population_notes(cells: list[dict[str, Any]]) -> dict[str, str]:
    notes: dict[str, str] = {}
    for population in sorted({str(cell.get("population") or "") for cell in cells}):
        pop_cells = [cell for cell in cells if cell.get("population") == population]
        if pop_cells and all(cell.get("daily_ic_count") == 0 for cell in pop_cells):
            notes[population] = (
                "No eligible/competitive cells met the per-snapshot min_cross_section threshold; "
                "secondary panel not evaluated."
                if population == "eligible"
                else "No cells met the per-snapshot min_cross_section threshold."
            )
        else:
            notes[population] = "evaluated"
    return notes


def _horizon_coverage(rows: list[dict[str, Any]]) -> dict[int, dict[str, dict[str, Any]]]:
    return {
        horizon: {
            "alpha": _forward_coverage(rows, f"fwd_{horizon}d_alpha_vs_qqq"),
            "raw": _forward_coverage(rows, f"fwd_{horizon}d_return"),
        }
        for horizon in HORIZONS
    }


def matched_horizon_family_diagnostics(
    rows: list[dict[str, Any]],
    *,
    newey_west_lag: int = PRIMARY_HORIZON,
) -> dict[str, Any]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        family = str(row.get("setup_family") or "unclassified")
        grouped[family].append(row)

    families: dict[str, dict[str, Any]] = {}
    for family, family_rows in sorted(grouped.items()):
        ten_day_full = [
            row
            for row in family_rows
            if _float_or_none(row.get("fwd_10d_alpha_vs_qqq")) is not None
        ]
        matched = [
            row
            for row in ten_day_full
            if _float_or_none(row.get("fwd_21d_alpha_vs_qqq")) is not None
        ]
        ten_day_only = [
            row
            for row in ten_day_full
            if _float_or_none(row.get("fwd_21d_alpha_vs_qqq")) is None
        ]
        families[family] = {
            "10d_full": _matched_horizon_segment(
                ten_day_full,
                newey_west_lag=newey_west_lag,
                include_21d=False,
            ),
            "10d_21d_matched": _matched_horizon_segment(
                matched,
                newey_west_lag=newey_west_lag,
                include_21d=True,
                interpretation_flags=[
                    "regime_confounded_early_subset",
                    "directional_hypothesis_not_finding",
                ],
            ),
            "10d_only_no21d": _matched_horizon_segment(
                ten_day_only,
                newey_west_lag=newey_west_lag,
                include_21d=False,
            ),
        }

    return {
        "status": "evaluated" if families else "not_evaluated_no_rows",
        "warning": (
            "matched 10d/21d slices separate sample-selection from horizon effects; "
            "directional patterns are hypotheses, not findings"
        ),
        "segments": ["10d_full", "10d_21d_matched", "10d_only_no21d"],
        "newey_west_lag": newey_west_lag,
        "families": families,
    }


def _matched_horizon_segment(
    rows: list[dict[str, Any]],
    *,
    newey_west_lag: int,
    include_21d: bool,
    interpretation_flags: list[str] | None = None,
) -> dict[str, Any]:
    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        as_of = str(row.get("as_of") or "")
        if as_of:
            by_day[as_of].append(row)

    daily_10d: list[float] = []
    daily_21d: list[float] = []
    for as_of in sorted(by_day):
        day_rows = by_day[as_of]
        ten_day_values = [
            value
            for value in (_float_or_none(row.get("fwd_10d_alpha_vs_qqq")) for row in day_rows)
            if value is not None
        ]
        twenty_one_day_values = [
            value
            for value in (_float_or_none(row.get("fwd_21d_alpha_vs_qqq")) for row in day_rows)
            if value is not None
        ]
        if ten_day_values:
            daily_10d.append(statistics.fmean(ten_day_values))
        if include_21d and twenty_one_day_values:
            daily_21d.append(statistics.fmean(twenty_one_day_values))

    as_of_values = sorted(by_day)
    day_count = len(as_of_values)
    lag = max(0, int(newey_west_lag))
    return {
        "row_count": len(rows),
        "day_count": day_count,
        "as_of_start": as_of_values[0] if as_of_values else None,
        "as_of_end": as_of_values[-1] if as_of_values else None,
        "daily_mean_10d_alpha": round(statistics.fmean(daily_10d), 6) if daily_10d else None,
        "daily_median_10d_alpha": round(statistics.median(daily_10d), 6) if daily_10d else None,
        "daily_mean_21d_alpha": round(statistics.fmean(daily_21d), 6) if daily_21d else None,
        "daily_median_21d_alpha": round(statistics.median(daily_21d), 6) if daily_21d else None,
        "newey_west_lag": lag,
        "effective_n": round(day_count / (lag + 1), 6) if day_count else 0.0,
        "interpretation_flags": interpretation_flags or [],
    }


def _forward_coverage(rows: list[dict[str, Any]], outcome: str) -> dict[str, Any]:
    row_count = len(rows)
    as_of_values = sorted({str(row.get("as_of") or "") for row in rows if row.get("as_of")})
    available_rows = [row for row in rows if _float_or_none(row.get(outcome)) is not None]
    available_as_of = sorted({str(row.get("as_of") or "") for row in available_rows if row.get("as_of")})
    truncated_as_of = sorted(set(as_of_values) - set(available_as_of))
    panel_end_dates = sorted({str(row.get("daily_panel_end_date") or "") for row in rows if row.get("daily_panel_end_date")})
    coverage_ratio = len(available_rows) / row_count if row_count else 0.0
    as_of_coverage_ratio = len(available_as_of) / len(as_of_values) if as_of_values else 0.0
    return {
        "outcome": outcome,
        "row_count": row_count,
        "computable_row_count": len(available_rows),
        "coverage_ratio": round(coverage_ratio, 6),
        "min_coverage_ratio": MIN_FORWARD_COVERAGE_RATIO,
        "as_of_count": len(as_of_values),
        "computable_as_of_count": len(available_as_of),
        "as_of_coverage_ratio": round(as_of_coverage_ratio, 6),
        "truncated_as_of_start": truncated_as_of[0] if truncated_as_of else None,
        "truncated_as_of_end": truncated_as_of[-1] if truncated_as_of else None,
        "max_as_of": as_of_values[-1] if as_of_values else None,
        "panel_end_date": panel_end_dates[-1] if panel_end_dates else None,
        "status": (
            "evaluated"
            if coverage_ratio >= MIN_FORWARD_COVERAGE_RATIO
            else "not_evaluated_forward_coverage"
        ),
    }


def _categorical_layer_panel(
    rows: list[dict[str, Any]],
    *,
    feature: str,
    outcome: str,
    min_group_n: int,
    newey_west_lag: int,
) -> dict[str, Any]:
    grouped: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    feature_row_count = 0
    covered_row_count = 0
    for row in rows:
        value = _category_or_none(row.get(feature))
        if value is not None:
            feature_row_count += 1
        y = _float_or_none(row.get(outcome))
        if value is None or y is None:
            continue
        covered_row_count += 1
        as_of = str(row.get("as_of") or "")
        grouped[value][as_of].append(y)

    groups: list[dict[str, Any]] = []
    lag = max(0, int(newey_west_lag))
    for value, by_day in sorted(grouped.items()):
        values = [item for day_values in by_day.values() for item in day_values]
        daily_means = [statistics.fmean(day_values) for day_values in by_day.values() if day_values]
        daily_hit_rates = [
            len([item for item in day_values if item > 0]) / len(day_values)
            for day_values in by_day.values()
            if day_values
        ]
        pooled_hits = [item for item in values if item > 0]
        effective_n = round(len(daily_means) / (lag + 1), 6) if daily_means else 0.0
        groups.append(
            {
                "feature": feature,
                "value": value,
                "n": len(values),
                "day_count": len(daily_means),
                "effective_n": effective_n,
                "newey_west_lag": lag,
                "avg_daily_n": round(statistics.fmean([len(day_values) for day_values in by_day.values()]), 6),
                "daily_mean_outcome": round(statistics.fmean(daily_means), 6),
                "daily_median_outcome": round(statistics.median(daily_means), 6),
                "pooled_median_outcome": round(statistics.median(values), 6),
                "pooled_mean_outcome": round(statistics.fmean(values), 6),
                "daily_mean_hit_rate": round(statistics.fmean(daily_hit_rates), 6) if daily_hit_rates else None,
                "pooled_hit_rate": round(len(pooled_hits) / len(values), 6) if values else None,
                "meets_min_group_n": len(values) >= min_group_n,
                "low_power": effective_n < MIN_EFFECTIVE_N,
                "min_effective_n": MIN_EFFECTIVE_N,
                "edge_evaluation_status": (
                    "not_evaluated_low_power"
                    if effective_n < MIN_EFFECTIVE_N
                    else "descriptive_only_no_edge_verdict"
                ),
            }
        )

    coverage_ratio = round(covered_row_count / feature_row_count, 6) if feature_row_count else 0.0
    forward_coverage_sufficient = coverage_ratio >= MIN_FORWARD_COVERAGE_RATIO
    eligible = [group for group in groups if group["meets_min_group_n"]]
    eligible_low_power = any(group["low_power"] for group in eligible)
    edge_status = "descriptive_only_no_edge_verdict"
    if not forward_coverage_sufficient:
        edge_status = "not_evaluated_forward_coverage"
    elif eligible_low_power:
        edge_status = "not_evaluated_low_power"
    if len(eligible) < 2:
        return {
            "feature": feature,
            "status": "not_evaluated_min_group_n",
            "edge_evaluation_status": "not_evaluated_min_group_n",
            "low_power": eligible_low_power,
            "promotes_edge": False,
            "reason": "fewer than two groups met min_group_n",
            "coverage_ratio": coverage_ratio,
            "forward_coverage_sufficient": forward_coverage_sufficient,
            "min_forward_coverage_ratio": MIN_FORWARD_COVERAGE_RATIO,
            "min_effective_n": MIN_EFFECTIVE_N,
            "group_count": len(groups),
            "eligible_group_count": len(eligible),
            "best_group": None,
            "worst_group": None,
            "median_spread": None,
            "daily_mean_spread": None,
            "aggregation": "daily_mean_by_as_of",
            "ranking_metric": "daily_mean_outcome",
            "groups": groups,
        }

    ranked = sorted(eligible, key=lambda group: group["daily_mean_outcome"])
    worst = ranked[0]
    best = ranked[-1]
    return {
        "feature": feature,
        "status": "evaluated",
        "edge_evaluation_status": edge_status,
        "low_power": eligible_low_power,
        "promotes_edge": False,
        "coverage_ratio": coverage_ratio,
        "forward_coverage_sufficient": forward_coverage_sufficient,
        "min_forward_coverage_ratio": MIN_FORWARD_COVERAGE_RATIO,
        "min_effective_n": MIN_EFFECTIVE_N,
        "group_count": len(groups),
        "eligible_group_count": len(eligible),
        "best_group": best["value"],
        "worst_group": worst["value"],
        "median_spread": None,
        "daily_mean_spread": round(best["daily_mean_outcome"] - worst["daily_mean_outcome"], 6),
        "aggregation": "daily_mean_by_as_of",
        "ranking_metric": "daily_mean_outcome",
        "groups": groups,
    }


def _continuous_layer_panel(
    rows: list[dict[str, Any]],
    *,
    feature: str,
    outcome: str,
    min_cross_section: int,
    newey_west_lag: int,
) -> dict[str, Any]:
    if feature == "setup_quality_score":
        full = _continuous_ic_panel(
            rows,
            feature=feature,
            outcome=outcome,
            min_cross_section=min_cross_section,
            newey_west_lag=newey_west_lag,
        )
        classified_rows = [
            row
            for row in rows
            if str(row.get("setup_family") or "unclassified") != "unclassified"
        ]
        classified = _continuous_ic_panel(
            classified_rows,
            feature=feature,
            outcome=outcome,
            min_cross_section=min_cross_section,
            newey_west_lag=newey_west_lag,
        )
        return {
            **classified,
            "evaluation_population": "classified_setup_family",
            "full_population": full,
            "classified_subset": classified,
            "degeneracy_warning": (
                "full-pool setup_quality_score is sparse/zero-heavy; use classified_subset for IC"
                if (full.get("zero_value_rate") or 0.0) >= 0.8
                else None
            ),
        }

    return {
        **_continuous_ic_panel(
            rows,
            feature=feature,
            outcome=outcome,
            min_cross_section=min_cross_section,
            newey_west_lag=newey_west_lag,
        ),
        "evaluation_population": "full",
    }


def _continuous_ic_panel(
    rows: list[dict[str, Any]],
    *,
    feature: str,
    outcome: str,
    min_cross_section: int,
    newey_west_lag: int,
) -> dict[str, Any]:
    snapshot_ics = snapshot_rank_ics(
        rows,
        predictor=feature,
        outcome=outcome,
        population="full",
        min_cross_section=min_cross_section,
    )
    daily = daily_aggregate_ics(snapshot_ics)
    fm = fama_macbeth(daily, newey_west_lag=newey_west_lag)
    return {
        "feature": feature,
        "status": "evaluated" if daily else "not_evaluated_min_cross_section",
        "snapshot_ic_count": len(snapshot_ics),
        "daily_ic_count": len(daily),
        "fama_macbeth": fm,
        **_continuous_feature_profile(rows, feature=feature, outcome=outcome),
    }


def _continuous_feature_profile(
    rows: list[dict[str, Any]],
    *,
    feature: str,
    outcome: str,
) -> dict[str, Any]:
    values: list[float] = []
    paired_values: list[float] = []
    zero_count = 0
    null_count = 0
    for row in rows:
        value = _float_or_none(row.get(feature))
        if value is None:
            null_count += 1
            continue
        values.append(value)
        if value == 0:
            zero_count += 1
        if _float_or_none(row.get(outcome)) is not None:
            paired_values.append(value)

    row_count = len(rows)
    valid_count = len(values)
    return {
        "row_count": row_count,
        "valid_row_count": valid_count,
        "paired_row_count": len(paired_values),
        "distinct_value_count": len(set(values)),
        "paired_distinct_value_count": len(set(paired_values)),
        "zero_value_rate": round(zero_count / valid_count, 6) if valid_count else None,
        "null_value_rate": round(null_count / row_count, 6) if row_count else None,
    }


def _default_evidence_grade() -> dict[str, Any]:
    return {
        "grade": "observation_only_same_artifact_diagnostic",
        "promotion_status": "promotes_nothing",
        "source_contract": "phase13_selection_attribution_candidate_dataset",
        "limitations": [
            "attribution_only_no_execution_rule_change",
            "requires_same_pipeline_replay_or_shadow_live_confirmation_before_promotion",
            "effective_n_and_forward_coverage_must_gate_edge_claims",
        ],
        "claim_scope": "selector_layer_diagnostic_not_execution_alpha",
    }


def _spearman(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) != len(ys) or len(xs) < 2:
        return None
    return _pearson(_average_ranks(xs), _average_ranks(ys))


def _average_ranks(values: list[float]) -> list[float]:
    indexed = sorted(enumerate(values), key=lambda item: item[1])
    ranks = [0.0] * len(values)
    idx = 0
    while idx < len(indexed):
        end = idx + 1
        while end < len(indexed) and indexed[end][1] == indexed[idx][1]:
            end += 1
        avg_rank = (idx + 1 + end) / 2.0
        for original_idx, _ in indexed[idx:end]:
            ranks[original_idx] = avg_rank
        idx = end
    return ranks


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    mean_x = statistics.fmean(xs)
    mean_y = statistics.fmean(ys)
    dx = [x - mean_x for x in xs]
    dy = [y - mean_y for y in ys]
    denom_x = sum(x * x for x in dx)
    denom_y = sum(y * y for y in dy)
    if denom_x <= 0 or denom_y <= 0:
        return None
    return sum(x * y for x, y in zip(dx, dy, strict=True)) / math.sqrt(denom_x * denom_y)


def _newey_west_standard_error(values: list[float], lag: int) -> float | None:
    n = len(values)
    if n < 2:
        return None
    mean = statistics.fmean(values)
    centered = [value - mean for value in values]
    max_lag = min(max(0, lag), n - 1)
    gamma0 = sum(value * value for value in centered) / n
    variance = gamma0
    for lag_idx in range(1, max_lag + 1):
        gamma = sum(centered[t] * centered[t - lag_idx] for t in range(lag_idx, n)) / n
        weight = 1.0 - lag_idx / (max_lag + 1)
        variance += 2.0 * weight * gamma
    variance_of_mean = max(variance / n, 0.0)
    return math.sqrt(variance_of_mean)


def _two_sided_normal_p_value(t_stat: float) -> float:
    return math.erfc(abs(t_stat) / math.sqrt(2.0))


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out:
        return None
    return out


def _category_or_none(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return str(value)
