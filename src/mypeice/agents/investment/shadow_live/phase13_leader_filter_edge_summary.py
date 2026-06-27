"""Leader-filter edge summary for Phase13 candidate datasets.

Pure research helpers. This module consumes an already-built candidate
selection dataset and writes no execution decisions.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from typing import Any

from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import (
    MIN_EFFECTIVE_N,
    MIN_FORWARD_COVERAGE_RATIO,
    daily_aggregate_ics,
    fama_macbeth,
    snapshot_rank_ics,
)


DEFAULT_HORIZONS = (5, 10, 21)
DEFAULT_TOP_N = 5
VERDICTS = {
    "NOT_EVALUATED_FORWARD_COVERAGE",
    "INSUFFICIENT_POWER",
    "DIRECTIONAL_HYPOTHESIS",
    "EDGE_CONFIRMED_OBSERVATION_ONLY",
}


def build_leader_filter_edge_summary(
    rows: list[dict[str, Any]],
    *,
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
    top_n: int = DEFAULT_TOP_N,
    min_effective_n: float = MIN_EFFECTIVE_N,
    min_forward_coverage_ratio: float = MIN_FORWARD_COVERAGE_RATIO,
    newey_west_lag_by_horizon: dict[int, int] | None = None,
    min_cross_section: int = 8,
) -> dict[str, Any]:
    lag_by_horizon = newey_west_lag_by_horizon or {horizon: horizon for horizon in horizons}
    by_horizon: dict[str, dict[str, Any]] = {}
    for horizon in horizons:
        outcome = f"fwd_{horizon}d_alpha_vs_qqq"
        lag = lag_by_horizon.get(horizon, horizon)
        coverage = _forward_coverage(rows, outcome, min_forward_coverage_ratio=min_forward_coverage_ratio)
        pass_fail = _pass_vs_fail_daily_spread(
            rows,
            outcome=outcome,
            newey_west_lag=lag,
            min_effective_n=min_effective_n,
            coverage=coverage,
        )
        score_ic = _leader_filter_score_daily_ic(
            rows,
            outcome=outcome,
            min_cross_section=min_cross_section,
            newey_west_lag=lag,
            min_effective_n=min_effective_n,
            coverage=coverage,
        )
        family_panel = _setup_family_leader_panel(
            rows,
            outcome=outcome,
            newey_west_lag=lag,
            min_effective_n=min_effective_n,
            min_forward_coverage_ratio=min_forward_coverage_ratio,
        )
        topn = _baseline_vs_leader_filtered_topn(
            rows,
            outcome=outcome,
            top_n=top_n,
            newey_west_lag=lag,
            min_effective_n=min_effective_n,
            coverage=coverage,
        )
        by_horizon[str(horizon)] = {
            "horizon": horizon,
            "outcome": outcome,
            "coverage": coverage,
            "pass_vs_fail_daily_spread": pass_fail,
            "leader_filter_score_daily_ic": score_ic,
            "setup_family_x_leader_filter_status": family_panel,
            "baseline_topN_vs_leader_filtered_topN": topn,
            "verdict": _horizon_verdict(coverage, pass_fail, score_ic, topn, min_effective_n=min_effective_n),
        }

    primary = by_horizon.get("21") or by_horizon[str(horizons[-1])]
    return {
        "source": "phase13_leader_filter_edge_summary",
        "warning": "observation-only research artifact; promotes no execution rule",
        "row_count": len(rows),
        "top_n": top_n,
        "leader_filter_instrumentation": _leader_filter_instrumentation(rows, horizons=horizons),
        "horizons": by_horizon,
        "primary_horizon": primary["horizon"],
        "primary_verdict": primary["verdict"],
        "allowed_verdicts": sorted(VERDICTS),
        "evidence_grade": {
            "grade": "observation_only_same_artifact_diagnostic",
            "promotion_status": "promotes_nothing",
            "source_contract": "phase13_selection_attribution_candidate_dataset",
            "claim_scope": "leader_filter_edge_diagnostic_not_execution_alpha",
            "limitations": [
                "no_execution_rule_change",
                "requires_forward_coverage_and_effective_n_gates",
                "requires same-pipeline forward shadow accumulation before promotion",
            ],
        },
    }


def _leader_filter_instrumentation(rows: list[dict[str, Any]], *, horizons: tuple[int, ...]) -> dict[str, Any]:
    status_counts: dict[str, int] = defaultdict(int)
    status_days: dict[str, set[str]] = defaultdict(set)
    rows_with_status = 0
    rows_with_score = 0
    for row in rows:
        status = str(row.get("leader_filter_status") or "").strip() or "missing"
        status_counts[status] += 1
        if status != "missing":
            rows_with_status += 1
        if _float_or_none(row.get("leader_filter_score")) is not None:
            rows_with_score += 1
        as_of = str(row.get("as_of") or "")
        if as_of:
            status_days[status].add(as_of)

    pass_fail_rows = [
        row
        for row in rows
        if str(row.get("leader_filter_status") or "").strip().lower() in {"pass", "fail"}
    ]
    forward_coverage: dict[str, dict[str, Any]] = {}
    for horizon in horizons:
        outcome = f"fwd_{horizon}d_alpha_vs_qqq"
        covered = [row for row in pass_fail_rows if _float_or_none(row.get(outcome)) is not None]
        forward_coverage[str(horizon)] = {
            "outcome": outcome,
            "pass_fail_row_count": len(pass_fail_rows),
            "covered_pass_fail_row_count": len(covered),
            "coverage_ratio": round(len(covered) / len(pass_fail_rows), 6) if pass_fail_rows else 0.0,
            "pass_fail_day_count": len({
                str(row.get("as_of") or "")
                for row in pass_fail_rows
                if row.get("as_of")
            }),
            "covered_pass_fail_day_count": len({
                str(row.get("as_of") or "")
                for row in covered
                if row.get("as_of")
            }),
        }

    return {
        "rows_with_status": rows_with_status,
        "rows_with_status_rate": round(rows_with_status / len(rows), 6) if rows else 0.0,
        "rows_with_score": rows_with_score,
        "rows_with_score_rate": round(rows_with_score / len(rows), 6) if rows else 0.0,
        "status_counts": dict(sorted(status_counts.items())),
        "status_day_counts": {status: len(days) for status, days in sorted(status_days.items())},
        "pass_fail_row_count": len(pass_fail_rows),
        "pass_fail_forward_coverage": forward_coverage,
        "interpretation": (
            "leader pass/fail rows need forward coverage before edge can be evaluated; "
            "insufficient_features is a separate instrumentation state, not a fail bucket"
        ),
    }


def _pass_vs_fail_daily_spread(
    rows: list[dict[str, Any]],
    *,
    outcome: str,
    newey_west_lag: int,
    min_effective_n: float,
    coverage: dict[str, Any],
) -> dict[str, Any]:
    by_day_status: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        status = str(row.get("leader_filter_status") or "").strip().lower()
        if status not in {"pass", "fail", "insufficient_features"}:
            continue
        value = _float_or_none(row.get(outcome))
        if value is None:
            continue
        as_of = str(row.get("as_of") or "")
        if not as_of:
            continue
        by_day_status[as_of][status].append(value)

    daily_spreads: list[dict[str, Any]] = []
    for as_of, by_status in sorted(by_day_status.items()):
        pass_values = by_status.get("pass") or []
        fail_values = by_status.get("fail") or []
        if not pass_values or not fail_values:
            continue
        pass_mean = statistics.fmean(pass_values)
        fail_mean = statistics.fmean(fail_values)
        daily_spreads.append(
            {
                "as_of": as_of,
                "pass_daily_mean": round(pass_mean, 6),
                "fail_daily_mean": round(fail_mean, 6),
                "pass_minus_fail": round(pass_mean - fail_mean, 6),
                "pass_n": len(pass_values),
                "fail_n": len(fail_values),
            }
        )

    fm = fama_macbeth(
        [{"as_of": row["as_of"], "rho_day": row["pass_minus_fail"]} for row in daily_spreads],
        newey_west_lag=newey_west_lag,
    )
    mean_spread = fm.get("mean_rho_day")
    effective_n = _float_or_none(fm.get("effective_n")) or 0.0
    return {
        "status": "evaluated" if daily_spreads else "not_evaluated_missing_pass_fail_days",
        "daily_rows": daily_spreads,
        "daily_pair_count": len(daily_spreads),
        "mean_pass_minus_fail": mean_spread,
        "fama_macbeth": fm,
        "low_power": effective_n < min_effective_n,
        "coverage_status": coverage.get("status"),
        "verdict": _basic_directional_verdict(
            coverage,
            effective_n=effective_n,
            direction_value=_float_or_none(mean_spread),
            min_effective_n=min_effective_n,
        ),
    }


def _leader_filter_score_daily_ic(
    rows: list[dict[str, Any]],
    *,
    outcome: str,
    min_cross_section: int,
    newey_west_lag: int,
    min_effective_n: float,
    coverage: dict[str, Any],
) -> dict[str, Any]:
    snapshot_ics = snapshot_rank_ics(
        rows,
        predictor="leader_filter_score",
        outcome=outcome,
        population="full",
        min_cross_section=min_cross_section,
    )
    daily = daily_aggregate_ics(snapshot_ics)
    fm = fama_macbeth(daily, newey_west_lag=newey_west_lag)
    mean_ic = _float_or_none(fm.get("mean_rho_day"))
    effective_n = _float_or_none(fm.get("effective_n")) or 0.0
    return {
        "feature": "leader_filter_score",
        "status": "evaluated" if daily else "not_evaluated_min_cross_section",
        "snapshot_ic_count": len(snapshot_ics),
        "daily_ic_count": len(daily),
        "daily_ics": daily,
        "fama_macbeth": fm,
        "low_power": effective_n < min_effective_n,
        "coverage_status": coverage.get("status"),
        "verdict": _basic_directional_verdict(
            coverage,
            effective_n=effective_n,
            direction_value=mean_ic,
            min_effective_n=min_effective_n,
        ),
    }


def _setup_family_leader_panel(
    rows: list[dict[str, Any]],
    *,
    outcome: str,
    newey_west_lag: int,
    min_effective_n: float,
    min_forward_coverage_ratio: float,
) -> dict[str, Any]:
    grouped: dict[tuple[str, str], dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    feature_rows: dict[tuple[str, str], int] = defaultdict(int)
    for row in rows:
        family = str(row.get("setup_family") or "unclassified")
        status = str(row.get("leader_filter_status") or "unknown")
        key = (family, status)
        feature_rows[key] += 1
        value = _float_or_none(row.get(outcome))
        if value is None:
            continue
        as_of = str(row.get("as_of") or "")
        if as_of:
            grouped[key][as_of].append(value)

    lag = max(0, int(newey_west_lag))
    cells: list[dict[str, Any]] = []
    for key in sorted(set(feature_rows) | set(grouped)):
        family, status = key
        by_day = grouped.get(key) or {}
        values = [value for day_values in by_day.values() for value in day_values]
        daily_means = [statistics.fmean(day_values) for day_values in by_day.values() if day_values]
        effective_n = round(len(daily_means) / (lag + 1), 6) if daily_means else 0.0
        coverage_ratio = len(values) / feature_rows[key] if feature_rows[key] else 0.0
        cells.append(
            {
                "setup_family": family,
                "leader_filter_status": status,
                "row_count": feature_rows[key],
                "covered_row_count": len(values),
                "coverage_ratio": round(coverage_ratio, 6),
                "forward_coverage_sufficient": coverage_ratio >= min_forward_coverage_ratio,
                "day_count": len(daily_means),
                "effective_n": effective_n,
                "low_power": effective_n < min_effective_n,
                "daily_mean_outcome": round(statistics.fmean(daily_means), 6) if daily_means else None,
                "daily_median_outcome": round(statistics.median(daily_means), 6) if daily_means else None,
                "edge_evaluation_status": (
                    "not_evaluated_forward_coverage"
                    if coverage_ratio < min_forward_coverage_ratio
                    else "not_evaluated_low_power"
                    if effective_n < min_effective_n
                    else "descriptive_only_no_edge_verdict"
                ),
                "promotes_edge": False,
            }
        )
    return {
        "status": "evaluated" if cells else "not_evaluated_no_rows",
        "warning": "descriptive cross-panel; does not prove executable edge",
        "cells": cells,
    }


def _baseline_vs_leader_filtered_topn(
    rows: list[dict[str, Any]],
    *,
    outcome: str,
    top_n: int,
    newey_west_lag: int,
    min_effective_n: float,
    coverage: dict[str, Any],
) -> dict[str, Any]:
    by_snapshot: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        as_of = str(row.get("as_of") or "")
        timestamp = str(row.get("timestamp") or row.get("snapshot_timestamp") or as_of)
        if as_of:
            by_snapshot[(as_of, timestamp)].append(row)

    snapshot_rows: list[dict[str, Any]] = []
    for (as_of, timestamp), snapshot_rows_raw in sorted(by_snapshot.items()):
        baseline = _topn_mean(snapshot_rows_raw, outcome=outcome, top_n=top_n, require_leader_pass=False)
        challenger = _topn_mean(snapshot_rows_raw, outcome=outcome, top_n=top_n, require_leader_pass=True)
        if baseline["mean_alpha"] is None or challenger["mean_alpha"] is None:
            continue
        snapshot_rows.append(
            {
                "as_of": as_of,
                "timestamp": timestamp,
                "baseline_mean_alpha": baseline["mean_alpha"],
                "leader_filtered_mean_alpha": challenger["mean_alpha"],
                "leader_minus_baseline": round(challenger["mean_alpha"] - baseline["mean_alpha"], 6),
                "baseline_n": baseline["n"],
                "leader_filtered_n": challenger["n"],
            }
        )

    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in snapshot_rows:
        by_day[row["as_of"]].append(row)
    daily_rows = []
    for as_of, day_rows in sorted(by_day.items()):
        daily_rows.append(
            {
                "as_of": as_of,
                "baseline_daily_alpha": round(statistics.fmean(row["baseline_mean_alpha"] for row in day_rows), 6),
                "leader_filtered_daily_alpha": round(statistics.fmean(row["leader_filtered_mean_alpha"] for row in day_rows), 6),
                "leader_minus_baseline": round(statistics.fmean(row["leader_minus_baseline"] for row in day_rows), 6),
                "snapshot_count": len(day_rows),
            }
        )

    fm = fama_macbeth(
        [{"as_of": row["as_of"], "rho_day": row["leader_minus_baseline"]} for row in daily_rows],
        newey_west_lag=newey_west_lag,
    )
    mean_spread = _float_or_none(fm.get("mean_rho_day"))
    effective_n = _float_or_none(fm.get("effective_n")) or 0.0
    return {
        "top_n": top_n,
        "status": "evaluated" if daily_rows else "not_evaluated_no_leader_filtered_baskets",
        "snapshot_count": len(snapshot_rows),
        "daily_rows": daily_rows,
        "daily_pair_count": len(daily_rows),
        "mean_leader_minus_baseline": mean_spread,
        "fama_macbeth": fm,
        "low_power": effective_n < min_effective_n,
        "coverage_status": coverage.get("status"),
        "verdict": _basic_directional_verdict(
            coverage,
            effective_n=effective_n,
            direction_value=mean_spread,
            min_effective_n=min_effective_n,
        ),
    }


def _topn_mean(
    rows: list[dict[str, Any]],
    *,
    outcome: str,
    top_n: int,
    require_leader_pass: bool,
) -> dict[str, Any]:
    candidates = []
    for row in rows:
        if require_leader_pass and str(row.get("leader_filter_status") or "").lower() != "pass":
            continue
        score = _float_or_none(row.get("score"))
        value = _float_or_none(row.get(outcome))
        if score is None or value is None:
            continue
        rank = _float_or_none(row.get("rank"))
        candidates.append((score, -(rank or 0.0), str(row.get("ticker") or ""), value))
    candidates.sort(reverse=True)
    selected = candidates[: max(1, int(top_n))]
    if not selected:
        return {"n": 0, "mean_alpha": None}
    return {"n": len(selected), "mean_alpha": round(statistics.fmean(item[3] for item in selected), 6)}


def _horizon_verdict(
    coverage: dict[str, Any],
    pass_fail: dict[str, Any],
    score_ic: dict[str, Any],
    topn: dict[str, Any],
    *,
    min_effective_n: float,
) -> str:
    if coverage.get("status") != "evaluated":
        return "NOT_EVALUATED_FORWARD_COVERAGE"
    candidates = [pass_fail, score_ic, topn]
    if any((_float_or_none((item.get("fama_macbeth") or {}).get("effective_n")) or 0.0) < min_effective_n for item in candidates):
        return "INSUFFICIENT_POWER"
    pass_direction = (_float_or_none(pass_fail.get("mean_pass_minus_fail")) or 0.0) > 0.0
    score_direction = (_float_or_none((score_ic.get("fama_macbeth") or {}).get("mean_rho_day")) or 0.0) > 0.0
    topn_direction = (_float_or_none(topn.get("mean_leader_minus_baseline")) or 0.0) > 0.0
    if pass_direction and score_direction and topn_direction:
        return "EDGE_CONFIRMED_OBSERVATION_ONLY"
    if pass_direction or score_direction or topn_direction:
        return "DIRECTIONAL_HYPOTHESIS"
    return "INSUFFICIENT_POWER"


def _basic_directional_verdict(
    coverage: dict[str, Any],
    *,
    effective_n: float,
    direction_value: float | None,
    min_effective_n: float,
) -> str:
    if coverage.get("status") != "evaluated":
        return "NOT_EVALUATED_FORWARD_COVERAGE"
    if effective_n < min_effective_n:
        return "INSUFFICIENT_POWER"
    if direction_value is not None and direction_value > 0.0:
        return "DIRECTIONAL_HYPOTHESIS"
    return "INSUFFICIENT_POWER"


def _forward_coverage(
    rows: list[dict[str, Any]],
    outcome: str,
    *,
    min_forward_coverage_ratio: float,
) -> dict[str, Any]:
    row_count = len(rows)
    available = [row for row in rows if _float_or_none(row.get(outcome)) is not None]
    as_of_values = sorted({str(row.get("as_of") or "") for row in rows if row.get("as_of")})
    available_as_of = sorted({str(row.get("as_of") or "") for row in available if row.get("as_of")})
    coverage_ratio = len(available) / row_count if row_count else 0.0
    as_of_coverage_ratio = len(available_as_of) / len(as_of_values) if as_of_values else 0.0
    return {
        "outcome": outcome,
        "row_count": row_count,
        "computable_row_count": len(available),
        "coverage_ratio": round(coverage_ratio, 6),
        "min_coverage_ratio": min_forward_coverage_ratio,
        "as_of_count": len(as_of_values),
        "computable_as_of_count": len(available_as_of),
        "as_of_coverage_ratio": round(as_of_coverage_ratio, 6),
        "status": (
            "evaluated"
            if coverage_ratio >= min_forward_coverage_ratio
            else "not_evaluated_forward_coverage"
        ),
    }


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed):
        return None
    return parsed
