from __future__ import annotations

import csv
import json
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

TIER_ORDER = [
    "TIER_4_NOISE",
    "TIER_3_WATCH",
    "TIER_2_DAILY_TRADE",
    "TIER_1_SIGNIFICANT",
    "TIER_0_SYSTEMIC_PULLBACK",
]

PERMISSION_ORDER = ["MICRO", "SMALL", "NORMAL", "LARGE", "PYRAMID_ALLOWED"]
MODE_ORDER = ["DAILY_ACTIVE_PROFIT", "SIGNIFICANT_OPPORTUNITY", "SYSTEMIC_PULLBACK"]


def build_tier_replay_audit(
    rows: list[dict[str, Any]],
    *,
    min_labeled_rows: int = 30,
) -> dict[str, Any]:
    labeled_rows = [row for row in rows if row.get("forward_3d") is not None]
    tier_bucket = _bucket_results(labeled_rows, "opportunity_tier", TIER_ORDER)
    permission_bucket = _bucket_results(labeled_rows, "position_permission", PERMISSION_ORDER)
    mode_bucket = _bucket_results(labeled_rows, "opportunity_mode", MODE_ORDER)
    topn = _topn_by_mode(labeled_rows)
    core = _bucket_results(
        labeled_rows,
        "core_universe_flag",
        [True, False],
        bucket_names={True: "core_universe", False: "exploration_universe"},
        include_explanation=True,
    )
    tier_mono = _tier_monotonicity(tier_bucket)
    permission_safety = _permission_safety(permission_bucket)
    mode_sep = _mode_separation(mode_bucket)
    verdict = _final_verdict(
        rows=rows,
        labeled_rows=labeled_rows,
        tier_mono=tier_mono,
        permission_safety=permission_safety,
        min_labeled_rows=min_labeled_rows,
    )

    return {
        "generated_from": "tier_position_permission_replay_audit",
        "input_row_count": len(rows),
        "labeled_row_count": len(labeled_rows),
        "coverage": {
            "forward_1d": sum(1 for row in rows if row.get("forward_1d") is not None),
            "forward_3d": sum(1 for row in rows if row.get("forward_3d") is not None),
            "forward_5d": sum(1 for row in rows if row.get("forward_5d") is not None),
            "mfe": sum(1 for row in rows if row.get("mfe") is not None),
            "mae": sum(1 for row in rows if row.get("mae") is not None),
        },
        "tier_bucket_results": tier_bucket,
        "permission_bucket_results": permission_bucket,
        "mode_separation_results": mode_bucket,
        "topn_by_mode_results": topn,
        "core_vs_exploration_results": core,
        "tier_monotonicity": tier_mono,
        "permission_safety": permission_safety,
        "mode_separation": mode_sep,
        "final_verdict": verdict,
    }


def write_tier_replay_audit_outputs(
    rows: list[dict[str, Any]],
    *,
    out_dir: str | Path,
    min_labeled_rows: int = 30,
) -> dict[str, Any]:
    output_dir = Path(out_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    report = build_tier_replay_audit(rows, min_labeled_rows=min_labeled_rows)
    (output_dir / "tier_replay_audit_report.json").write_text(json.dumps(report, indent=2))
    (output_dir / "tier_replay_audit_summary.md").write_text(_summary_markdown(report))
    _write_bucket_csv(output_dir / "tier_bucket_results.csv", report["tier_bucket_results"])
    _write_bucket_csv(output_dir / "permission_bucket_results.csv", report["permission_bucket_results"])
    _write_bucket_csv(output_dir / "mode_separation_results.csv", report["mode_separation_results"])
    _write_topn_csv(output_dir / "topn_by_mode_results.csv", report["topn_by_mode_results"])
    _write_bucket_csv(output_dir / "core_vs_exploration_results.csv", report["core_vs_exploration_results"])
    return report


def _bucket_results(
    rows: list[dict[str, Any]],
    key: str,
    ordered_buckets: list[Any],
    *,
    bucket_names: dict[Any, str] | None = None,
    include_explanation: bool = False,
) -> dict[str, dict[str, Any]]:
    grouped: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[row.get(key)].append(row)

    result: dict[str, dict[str, Any]] = {}
    for bucket in ordered_buckets:
        name = (bucket_names or {}).get(bucket, str(bucket))
        result[name] = _metrics(grouped.get(bucket, []), include_explanation=include_explanation)
    return result


def _metrics(rows: list[dict[str, Any]], *, include_explanation: bool = False) -> dict[str, Any]:
    f1 = _values(rows, "forward_1d")
    f3 = _values(rows, "forward_3d")
    f5 = _values(rows, "forward_5d")
    mae = _values(rows, "mae")
    mfe = _values(rows, "mfe")
    drawdown = _values(rows, "drawdown_after_signal")
    metrics = {
        "count": len(rows),
        "forward_1d_alpha": _mean(f1),
        "forward_3d_alpha": _mean(f3),
        "forward_5d_alpha": _mean(f5),
        "hit_rate": _hit_rate(f3),
        "mfe": _mean(mfe),
        "mae": _mean(mae),
        "drawdown_after_signal": _mean(drawdown),
        "mean_alpha": _mean(f3),
        "tail_loss_p10": _percentile(mae or drawdown, 0.10),
        "worst_case_return": min(f3) if f3 else None,
        "recommended_average_size": _mean(_values(rows, "max_position_pct")),
    }
    if include_explanation:
        metrics["explanation_completeness"] = _mean(_values(rows, "explanation_completeness"))
    return metrics


def _tier_monotonicity(tier_bucket: dict[str, dict[str, Any]]) -> dict[str, Any]:
    compared = ["TIER_3_WATCH", "TIER_2_DAILY_TRADE", "TIER_1_SIGNIFICANT"]
    checks = {
        "forward_3d_alpha": _strictly_increasing([tier_bucket[name].get("forward_3d_alpha") for name in compared]),
        "hit_rate": _strictly_increasing([tier_bucket[name].get("hit_rate") for name in compared]),
        "mae": _strictly_increasing([tier_bucket[name].get("mae") for name in compared]),
    }
    passed = sum(1 for value in checks.values() if value)
    return {
        "checks": checks,
        "passed_metrics": passed,
        "pass": passed >= 2,
    }


def _permission_safety(permission_bucket: dict[str, dict[str, Any]]) -> dict[str, Any]:
    values = [
        permission_bucket[name].get("tail_loss_p10")
        for name in PERMISSION_ORDER
        if (permission_bucket[name].get("count") or 0) > 0
    ]
    non_degrading = True
    for low, high in zip(values, values[1:]):
        if low is not None and high is not None and high < low:
            non_degrading = False
    return {
        "tail_loss_non_degrading": non_degrading,
        "permission_order": PERMISSION_ORDER,
    }


def _mode_separation(mode_bucket: dict[str, dict[str, Any]]) -> dict[str, Any]:
    daily = mode_bucket.get("DAILY_ACTIVE_PROFIT") or {}
    significant = mode_bucket.get("SIGNIFICANT_OPPORTUNITY") or {}
    systemic = mode_bucket.get("SYSTEMIC_PULLBACK") or {}
    return {
        "daily_low_magnitude": _abs_or_none(daily.get("forward_3d_alpha")) is not None
        and abs(float(daily.get("forward_3d_alpha") or 0.0)) <= 0.03,
        "significant_higher_mfe_than_daily": _gt(significant.get("mfe"), daily.get("mfe")),
        "systemic_highest_mfe": _gt(systemic.get("mfe"), significant.get("mfe")),
    }


def _topn_by_mode(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for mode in MODE_ORDER:
        mode_rows = [row for row in rows if row.get("opportunity_mode") == mode]
        if not mode_rows:
            result[mode] = {f"top{n}": _metrics([]) for n in (1, 3, 5)}
            result[mode]["top1_beats_top3"] = None
            result[mode]["top1_beats_top5"] = None
            continue
        by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in mode_rows:
            by_date[str(row.get("date") or "")].append(row)
        payload: dict[str, Any] = {}
        for n in (1, 3, 5):
            selected: list[dict[str, Any]] = []
            for day_rows in by_date.values():
                ranked = sorted(day_rows, key=lambda row: _rank_key(row))
                selected.extend(ranked[:n])
            payload[f"top{n}"] = _metrics(selected)
        payload["top1_beats_top3"] = _gt(
            payload["top1"].get("forward_3d_alpha"),
            payload["top3"].get("forward_3d_alpha"),
        )
        payload["top1_beats_top5"] = _gt(
            payload["top1"].get("forward_3d_alpha"),
            payload["top5"].get("forward_3d_alpha"),
        )
        result[mode] = payload
    return result


def _final_verdict(
    *,
    rows: list[dict[str, Any]],
    labeled_rows: list[dict[str, Any]],
    tier_mono: dict[str, Any],
    permission_safety: dict[str, Any],
    min_labeled_rows: int,
) -> str:
    if len(labeled_rows) < min_labeled_rows or len(labeled_rows) < max(1, int(len(rows) * 0.25)):
        return "TIER_POLICY_SAMPLE_LIMITED"
    if tier_mono["pass"] and permission_safety["tail_loss_non_degrading"]:
        return "TIER_POLICY_PASS"
    if tier_mono["pass"] or permission_safety["tail_loss_non_degrading"]:
        return "TIER_POLICY_PARTIAL"
    return "TIER_POLICY_FAIL"


def _summary_markdown(report: dict[str, Any]) -> str:
    tier = report["tier_bucket_results"]
    permission = report["permission_bucket_results"]
    topn = report["topn_by_mode_results"]
    mode = report["mode_separation_results"]
    return "\n".join(
        [
            "# Tier Replay Audit Summary",
            "",
            f"Final verdict: `{report['final_verdict']}`",
            f"Input rows: {report['input_row_count']}",
            f"Labeled rows: {report['labeled_row_count']}",
            "",
            "## Gate Results",
            f"- Tier monotonicity passed metrics: {report['tier_monotonicity']['passed_metrics']} / 3",
            f"- Permission tail loss non-degrading: {report['permission_safety']['tail_loss_non_degrading']}",
            "",
            "## Tier Buckets",
            "| Tier | N | 3D alpha | Hit rate | MFE | MAE |",
            "|---|---:|---:|---:|---:|---:|",
            *[
                _summary_row(name, tier[name])
                for name in TIER_ORDER
                if (tier[name].get("count") or 0) > 0
            ],
            "",
            "## Permission Buckets",
            "| Permission | N | 3D alpha | Hit rate | Tail loss p10 | Worst return |",
            "|---|---:|---:|---:|---:|---:|",
            *[
                _permission_summary_row(name, permission[name])
                for name in PERMISSION_ORDER
                if (permission[name].get("count") or 0) > 0
            ],
            "",
            "## Mode Separation",
            "| Mode | N | 3D alpha | Hit rate | MFE | MAE |",
            "|---|---:|---:|---:|---:|---:|",
            *[
                _summary_row(name, mode[name])
                for name in MODE_ORDER
                if (mode[name].get("count") or 0) > 0
            ],
            "",
            "## TopN Dilution",
            "| Mode | Top1 3D | Top3 3D | Top5 3D | Top1 beats Top3 |",
            "|---|---:|---:|---:|---:|",
            *[_topn_summary_row(name, topn[name]) for name in MODE_ORDER if (topn[name].get("top1") or {}).get("count")],
            "",
            "This audit validates capital allocation policy, not stock selection quality.",
            "",
        ]
    )


def _summary_row(name: str, metrics: dict[str, Any]) -> str:
    return (
        f"| {name} | {metrics.get('count')} | {_pct(metrics.get('forward_3d_alpha'))} | "
        f"{_pct(metrics.get('hit_rate'))} | {_pct(metrics.get('mfe'))} | {_pct(metrics.get('mae'))} |"
    )


def _permission_summary_row(name: str, metrics: dict[str, Any]) -> str:
    return (
        f"| {name} | {metrics.get('count')} | {_pct(metrics.get('forward_3d_alpha'))} | "
        f"{_pct(metrics.get('hit_rate'))} | {_pct(metrics.get('tail_loss_p10'))} | "
        f"{_pct(metrics.get('worst_case_return'))} |"
    )


def _topn_summary_row(name: str, payload: dict[str, Any]) -> str:
    return (
        f"| {name} | {_pct((payload.get('top1') or {}).get('forward_3d_alpha'))} | "
        f"{_pct((payload.get('top3') or {}).get('forward_3d_alpha'))} | "
        f"{_pct((payload.get('top5') or {}).get('forward_3d_alpha'))} | "
        f"{payload.get('top1_beats_top3')} |"
    )


def _pct(value: Any) -> str:
    parsed = _float(value)
    if parsed is None:
        return ""
    return f"{parsed * 100:.2f}%"


def _write_bucket_csv(path: Path, rows: dict[str, dict[str, Any]]) -> None:
    fieldnames = ["bucket", "count", "forward_1d_alpha", "forward_3d_alpha", "forward_5d_alpha", "hit_rate", "mfe", "mae", "drawdown_after_signal", "mean_alpha", "tail_loss_p10", "worst_case_return", "recommended_average_size", "explanation_completeness"]
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for bucket, metrics in rows.items():
            if not metrics.get("count"):
                continue
            writer.writerow({"bucket": bucket, **metrics})


def _write_topn_csv(path: Path, payload: dict[str, dict[str, Any]]) -> None:
    fieldnames = ["mode", "topn", "count", "forward_3d_alpha", "hit_rate", "mae", "mfe"]
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for mode, mode_payload in payload.items():
            for topn in ("top1", "top3", "top5"):
                metrics = mode_payload.get(topn) or {}
                writer.writerow(
                    {
                        "mode": mode,
                        "topn": topn,
                        "count": metrics.get("count"),
                        "forward_3d_alpha": metrics.get("forward_3d_alpha"),
                        "hit_rate": metrics.get("hit_rate"),
                        "mae": metrics.get("mae"),
                        "mfe": metrics.get("mfe"),
                    }
                )


def _values(rows: list[dict[str, Any]], key: str) -> list[float]:
    values = []
    for row in rows:
        value = _float(row.get(key))
        if value is not None:
            values.append(value)
    return values


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def _hit_rate(values: list[float]) -> float | None:
    return round(sum(1 for value in values if value > 0) / len(values), 6) if values else None


def _percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(len(ordered) * q)))
    return round(ordered[idx], 6)


def _strictly_increasing(values: list[Any]) -> bool:
    parsed = [_float(value) for value in values]
    if any(value is None for value in parsed):
        return False
    return bool(parsed[0] < parsed[1] < parsed[2])


def _rank_key(row: dict[str, Any]) -> tuple[float, float]:
    rank = _float(row.get("final_rank"))
    score = _float(row.get("opportunity_score") or row.get("ranking_score") or row.get("final_score"))
    return (rank if rank is not None else 999999.0, -(score or 0.0))


def _gt(left: Any, right: Any) -> bool | None:
    left_value = _float(left)
    right_value = _float(right)
    if left_value is None or right_value is None:
        return None
    return left_value > right_value


def _abs_or_none(value: Any) -> float | None:
    parsed = _float(value)
    return abs(parsed) if parsed is not None else None


def _float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None
