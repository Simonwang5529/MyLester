from __future__ import annotations

import csv
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

from mypeice.agents.investment.shadow_live.selector_setup_family import (
    classify_selector_setup_family,
)


Panel = dict[str, list[dict[str, Any]]]


def build_setup_family_attribution(
    *,
    daily_panel_path: Path,
    selector_dirs: dict[str, Path],
    output_json_path: Path | None = None,
    horizons: tuple[int, ...] = (5, 10, 21),
    min_n: int = 30,
) -> dict[str, Any]:
    panel = _load_panel(daily_panel_path)
    calendar = _calendar(panel)
    runs = [
        _run_attribution(
            membership_mode=mode,
            selector_dir=selector_dir,
            panel=panel,
            calendar=calendar,
            horizons=horizons,
            min_n=min_n,
        )
        for mode, selector_dir in selector_dirs.items()
    ]
    report = {
        "source_contract": "setup_family_attribution_v1",
        "claim_scope": "setup_family_bucket_forward_returns_vs_same_day_active_pool",
        "promotion_status": "observation_only_not_selector_promotion",
        "current_honest_status": {
            "primary_hypothesis": "stage2_pullback_filter_observation",
            "positive_evidence_status": "directional_observation_underpowered",
            "negative_filter_read": (
                "no_current_edge and extended_do_not_chase are cleaner current signals than "
                "positive setup-family alpha; they support filtering out weak/chase-risk names."
            ),
            "label_correction": (
                "Prior momentum_breakout-looking edge was mostly stage2_pullback exposure after "
                "setup-family relabeling; do not present momentum_breakout as powered evidence."
            ),
            "promotion_readiness": (
                "Not promotion-ready. Needs more PIT-confirmed, non-overlapping observation "
                "windows before any selector or sizing change."
            ),
            "survivorship_warning": (
                "price_listed positives remain reconstruction-only and can be contaminated by "
                "survivorship/current-pool hindsight."
            ),
        },
        "daily_panel": str(daily_panel_path),
        "runs": runs,
        "honest_limits": [
            "price-listed reconstructions retain survivorship and current-pool hindsight risk",
            "daily bucket labels overlap across multi-day horizons and are descriptive only",
            "non-overlapping verdicts are lower-power but avoid overlapping-window fake precision",
            "this does not change ranking, sizing, broker, or execution behavior",
        ],
    }
    if output_json_path is not None:
        output_json_path.parent.mkdir(parents=True, exist_ok=True)
        output_json_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
        output_json_path.with_suffix(".md").write_text(render_setup_family_attribution_markdown(report), encoding="utf-8")
    return report


def render_setup_family_attribution_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Setup Family Attribution v1",
        "",
        f"- claim_scope: `{report.get('claim_scope')}`",
        f"- promotion_status: `{report.get('promotion_status')}`",
        "",
        "## Current Honest Status",
        "",
    ]
    honest = report.get("current_honest_status") or {}
    for key in (
        "primary_hypothesis",
        "positive_evidence_status",
        "negative_filter_read",
        "label_correction",
        "promotion_readiness",
        "survivorship_warning",
    ):
        value = honest.get(key)
        if value:
            lines.append(f"- {key}: {value}")
    lines.extend([
        "",
        "## Top Buckets",
        "",
        "| mode | horizon | cohort | bucket_type | bucket | n | mean fwd | mean diff vs pool | non-overlap verdict | non-overlap n |",
        "|---|---:|---|---|---|---:|---:|---:|---|---:|",
    ])
    for run in report.get("runs") or []:
        mode = run.get("membership_mode")
        for horizon_key, horizon in (run.get("by_horizon") or {}).items():
            for cohort_name, cohort in (horizon.get("cohorts") or {}).items():
                for bucket_type in ("by_setup_family", "by_setup_state", "by_setup_subtype"):
                    buckets = sorted(
                        (cohort.get(bucket_type) or {}).items(),
                        key=lambda item: (
                            item[1].get("sample_count") or 0,
                            item[1].get("mean_diff_vs_pool") or -999,
                        ),
                        reverse=True,
                    )[:8]
                    for bucket, stats in buckets:
                        verdict = stats.get("non_overlapping_verdict") or {}
                        lines.append(
                            "| "
                            + " | ".join(
                                [
                                    str(mode),
                                    horizon_key,
                                    cohort_name,
                                    bucket_type,
                                    str(bucket),
                                    str(stats.get("sample_count")),
                                    _pct(stats.get("mean_forward_return")),
                                    _pct(stats.get("mean_diff_vs_pool")),
                                    str(verdict.get("verdict")),
                                    str(verdict.get("effective_n")),
                                ]
                            )
                            + " |"
                        )
    lines.extend(["", "## Honest Limits", ""])
    for limit in report.get("honest_limits") or []:
        lines.append(f"- {limit}")
    return "\n".join(lines) + "\n"


def _run_attribution(
    *,
    membership_mode: str,
    selector_dir: Path,
    panel: Panel,
    calendar: list[str],
    horizons: tuple[int, ...],
    min_n: int,
) -> dict[str, Any]:
    artifacts = _load_selector_artifacts(selector_dir)
    by_horizon = {
        f"{horizon}d": _horizon_attribution(
            artifacts=artifacts,
            panel=panel,
            calendar=calendar,
            horizon=horizon,
            min_n=min_n,
        )
        for horizon in horizons
    }
    days = [str(payload.get("as_of") or "")[:10] for payload in artifacts if payload.get("as_of")]
    return {
        "membership_mode": membership_mode,
        "selector_dir": str(selector_dir),
        "selector_day_count": len(days),
        "window": {"start": min(days) if days else None, "end": max(days) if days else None},
        "by_horizon": by_horizon,
    }


def _horizon_attribution(
    *,
    artifacts: list[dict[str, Any]],
    panel: Panel,
    calendar: list[str],
    horizon: int,
    min_n: int,
) -> dict[str, Any]:
    all_rows = _labeled_forward_rows(artifacts, panel, horizon)
    selected_rows = [row for row in all_rows if row["daily_selected"]]
    non_overlap_days = set(_non_overlapping_days([row["as_of"] for row in all_rows], horizon, calendar))
    return {
        "horizon_trading_days": horizon,
        "daily_label_overlap": horizon > 1,
        "cohorts": {
            "all_candidates": _cohort_summary(all_rows, non_overlap_days, min_n),
            "selected_only": _cohort_summary(selected_rows, non_overlap_days, min_n),
        },
    }


_CHALLENGER_FAMILY_STATE: dict[str, str] = {
    "momentum_breakout": "actionable_now",
    "extended_momentum_risk": "extended_do_not_chase",
    "episodic_pivot": "actionable_now",
    "theme_rotation": "watch_for_trigger",
    "stage2_pullback": "watch_for_trigger",
    "no_current_edge": "no_current_edge",
}


def _classify_row(row: dict[str, Any]) -> dict[str, Any]:
    # Prefer the pre-computed challenger classification stored in the artifact.
    # The runtime classifier had access to full feature inputs; re-deriving from
    # the artifact's reduced field set silently misclassifies stage2_pullback,
    # theme_rotation, and extended_momentum_risk as unclassified.
    challenger_family = str(row.get("setup_first_challenger_setup_family") or "").strip()
    if challenger_family:
        state = _CHALLENGER_FAMILY_STATE.get(challenger_family, "no_current_edge")
        return {
            "setup_family": challenger_family,
            "setup_state": state,
            "setup_subtype": f"{challenger_family}::challenger_pre_classified",
            "entry_quality": None,
            "extension_risk": None,
        }
    tier_payload = _dict(row.get("tier_payload"))
    derived = classify_selector_setup_family(row, tier_payload, {**row, **tier_payload}, tier_payload)
    return {
        "setup_family": derived.get("setup_family") or "unclassified",
        "setup_state": derived.get("setup_state") or "unknown",
        "setup_subtype": f"{derived.get('setup_family') or 'unclassified'}::{derived.get('setup_subtype') or 'unknown'}",
        "entry_quality": derived.get("entry_quality"),
        "extension_risk": derived.get("extension_risk"),
    }


def _labeled_forward_rows(
    artifacts: list[dict[str, Any]],
    panel: Panel,
    horizon: int,
) -> list[dict[str, Any]]:
    labeled: list[dict[str, Any]] = []
    for payload in artifacts:
        as_of = str(payload.get("as_of") or "")[:10]
        raw_rows = [row for row in payload.get("rows") or [] if isinstance(row, dict)]
        pool_returns = [
            _forward_return(panel, str(row.get("ticker") or "").upper(), as_of, horizon)
            for row in raw_rows
            if row.get("ticker")
        ]
        clean_pool = [value for value in pool_returns if value is not None]
        if len(clean_pool) < 2:
            continue
        pool_mean = statistics.fmean(clean_pool)
        for row in raw_rows:
            ticker = str(row.get("ticker") or "").upper()
            if not ticker:
                continue
            fwd = _forward_return(panel, ticker, as_of, horizon)
            if fwd is None:
                continue
            setup = _classify_row(row)
            labeled.append(
                {
                    "as_of": as_of,
                    "ticker": ticker,
                    "daily_selected": row.get("daily_selected") is True,
                    "forward_return": round(fwd, 10),
                    "pool_forward_return": round(pool_mean, 10),
                    "diff_vs_pool": round(fwd - pool_mean, 10),
                    "setup_family": setup["setup_family"],
                    "setup_state": setup["setup_state"],
                    "setup_subtype": setup["setup_subtype"],
                    "entry_quality": setup["entry_quality"],
                    "extension_risk": setup["extension_risk"],
                }
            )
    return labeled


def _cohort_summary(rows: list[dict[str, Any]], non_overlap_days: set[str], min_n: int) -> dict[str, Any]:
    return {
        "row_count": len(rows),
        "by_setup_family": _bucket_summary(rows, "setup_family", non_overlap_days, min_n),
        "by_setup_state": _bucket_summary(rows, "setup_state", non_overlap_days, min_n),
        "by_setup_subtype": _bucket_summary(rows, "setup_subtype", non_overlap_days, min_n),
    }


def _bucket_summary(
    rows: list[dict[str, Any]],
    field: str,
    non_overlap_days: set[str],
    min_n: int,
) -> dict[str, Any]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[str(row.get(field) or "unknown")].append(row)
    return {bucket: _stats(bucket_rows, non_overlap_days, min_n) for bucket, bucket_rows in sorted(grouped.items())}


def _stats(rows: list[dict[str, Any]], non_overlap_days: set[str], min_n: int) -> dict[str, Any]:
    forward = [float(row["forward_return"]) for row in rows]
    diffs = [float(row["diff_vs_pool"]) for row in rows]
    non_overlap_diffs = [float(row["diff_vs_pool"]) for row in rows if row["as_of"] in non_overlap_days]
    return {
        "sample_count": len(rows),
        "non_overlapping_sample_count": len(non_overlap_diffs),
        "mean_forward_return": _mean(forward),
        "median_forward_return": _median(forward),
        "hit_rate": _hit_rate(forward),
        "mean_pool_forward_return": _mean([float(row["pool_forward_return"]) for row in rows]),
        "mean_diff_vs_pool": _mean(diffs),
        "non_overlapping_verdict": _iid_verdict(non_overlap_diffs, min_n=min_n),
    }


def _iid_verdict(diffs: list[float], *, min_n: int, z: float = 1.96) -> dict[str, Any]:
    clean = [float(value) for value in diffs if value is not None and math.isfinite(float(value))]
    n = len(clean)
    if n < min_n:
        return {"verdict": "underpowered", "effective_n": n, "t_stat": None, "mean_diff": _mean(clean)}
    mean = statistics.fmean(clean)
    std = statistics.pstdev(clean)
    se = std / math.sqrt(n) if std > 0 else 0.0
    t_stat = mean / se if se > 0 else 0.0
    if t_stat >= z:
        verdict = "powered_win"
    elif t_stat <= -z:
        verdict = "powered_loss"
    else:
        verdict = "powered_no_edge"
    return {"verdict": verdict, "effective_n": n, "t_stat": round(t_stat, 6), "mean_diff": round(mean, 10)}


def _non_overlapping_days(days: list[str], horizon: int, calendar: list[str]) -> list[str]:
    day_set = set(days)
    ordered = [day for day in calendar if day in day_set]
    selected: list[str] = []
    last_idx: int | None = None
    for day in ordered:
        idx = calendar.index(day)
        if last_idx is None or idx - last_idx >= horizon:
            selected.append(day)
            last_idx = idx
    return selected


def _forward_return(panel: Panel, ticker: str, as_of: str, horizon: int) -> float | None:
    series = panel.get(str(ticker).upper()) or []
    anchor = None
    for idx, row in enumerate(series):
        if str(row.get("date") or "") >= as_of:
            anchor = idx
            break
    if anchor is None or anchor + horizon >= len(series):
        return None
    start = _to_float(series[anchor].get("close"))
    end = _to_float(series[anchor + horizon].get("close"))
    if start is None or start <= 0 or end is None:
        return None
    return end / start - 1.0


def _load_selector_artifacts(path: Path) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for artifact in sorted(path.glob("daily_selector_*.json")):
        try:
            payload = json.loads(artifact.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict):
            payloads.append(payload)
    return payloads


def _load_panel(path: Path) -> Panel:
    panel: dict[str, list[dict[str, Any]]] = defaultdict(list)
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            ticker = str(row.get("ticker") or "").upper()
            day = str(row.get("date") or "")[:10]
            close = _to_float(row.get("close"))
            if ticker and day and close is not None and close > 0:
                panel[ticker].append({"date": day, "close": close})
    for rows in panel.values():
        rows.sort(key=lambda row: row["date"])
    return dict(panel)


def _calendar(panel: Panel) -> list[str]:
    return sorted({str(row.get("date") or "")[:10] for rows in panel.values() for row in rows if row.get("date")})


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _mean(values: list[float]) -> float | None:
    clean = [float(value) for value in values if value is not None and math.isfinite(float(value))]
    return round(statistics.fmean(clean), 10) if clean else None


def _median(values: list[float]) -> float | None:
    clean = [float(value) for value in values if value is not None and math.isfinite(float(value))]
    return round(statistics.median(clean), 10) if clean else None


def _hit_rate(values: list[float]) -> float | None:
    clean = [float(value) for value in values if value is not None and math.isfinite(float(value))]
    return round(sum(1 for value in clean if value > 0) / len(clean), 6) if clean else None


def _pct(value: Any) -> str:
    number = _to_float(value)
    return "--" if number is None else f"{number * 100:.2f}%"


def _to_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None
