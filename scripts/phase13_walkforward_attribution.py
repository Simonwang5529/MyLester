#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from phase13_entry_attribution import build_attribution_report, render_markdown


DEFAULT_RUNTIMES = (
    (
        "richinputs_20260501_20260617",
        _ROOT / "runtime" / "lester_engine_backtests" / "20260505_around10_to_20260616_30m_vwap_only_richinputs",
    ),
    (
        "dense_to_20260616",
        _ROOT / "runtime" / "lester_engine_backtests" / "inputs" / "phase13_dense_to_20260616",
    ),
    (
        "current_cluster_backfill_20260501_20260612",
        _ROOT / "runtime" / "shadow_live" / "phase13_current_cluster_backfill_20260501_20260612_refreshed",
    ),
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Phase13 walk-forward replay attribution over multiple windows.")
    parser.add_argument("--runtime", action="append", default=[], help="label=runtime_dir. Repeatable. Defaults to known local windows.")
    parser.add_argument("--output-dir", default=str(_ROOT / "runtime" / "lester_engine_backtests" / "momentum_52w_walkforward_attribution"))
    parser.add_argument("--skip-existing", action="store_true", help="Reuse existing variant reports when present.")
    parser.add_argument("--python", default=sys.executable, help="Python executable for replay subprocesses.")
    args = parser.parse_args()

    runtimes = [_parse_label_path(item) for item in args.runtime] if args.runtime else list(DEFAULT_RUNTIMES)
    report = run_walkforward(
        runtimes=runtimes,
        output_dir=Path(args.output_dir),
        python_executable=args.python,
        skip_existing=bool(args.skip_existing),
    )
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "phase13_walkforward_attribution.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    (output_dir / "phase13_walkforward_attribution.md").write_text(render_walkforward_markdown(report), encoding="utf-8")
    print(json.dumps(_compact(report), indent=2, sort_keys=True))


def run_walkforward(
    *,
    runtimes: list[tuple[str, Path]],
    output_dir: Path,
    python_executable: str,
    skip_existing: bool = False,
) -> dict[str, Any]:
    windows = []
    for label, runtime_dir in runtimes:
        if not _has_selector_snapshots(runtime_dir):
            windows.append({"label": label, "runtime_dir": str(runtime_dir), "status": "skipped", "reason": "missing_selector_snapshots"})
            continue
        window_dir = output_dir / label
        variant_paths = _run_variants(
            runtime_dir=runtime_dir,
            output_dir=window_dir,
            python_executable=python_executable,
            skip_existing=skip_existing,
        )
        attribution = build_attribution_report(
            base_label="score",
            base_path=variant_paths["score"],
            comparisons=[
                ("score_momentum_52w", variant_paths["score_momentum_52w"]),
                ("raw_baseline", variant_paths["raw_baseline"]),
            ],
        )
        attr_dir = window_dir / "attribution"
        attr_dir.mkdir(parents=True, exist_ok=True)
        (attr_dir / "phase13_entry_attribution.json").write_text(json.dumps(attribution, indent=2, sort_keys=True), encoding="utf-8")
        (attr_dir / "phase13_entry_attribution.md").write_text(render_markdown(attribution), encoding="utf-8")
        windows.append(
            {
                "label": label,
                "runtime_dir": str(runtime_dir),
                "status": "ok",
                "variant_paths": {key: str(path) for key, path in variant_paths.items()},
                "attribution_path": str(attr_dir / "phase13_entry_attribution.json"),
                "summary": _window_summary(attribution),
            }
        )
    return {
        "source_contract": "phase13_walkforward_attribution_v1",
        "window_count": len(windows),
        "completed_window_count": sum(1 for row in windows if row.get("status") == "ok"),
        "promotion_summary": _promotion_summary(windows),
        "windows": windows,
    }


def _run_variants(
    *,
    runtime_dir: Path,
    output_dir: Path,
    python_executable: str,
    skip_existing: bool,
) -> dict[str, Path]:
    variants = {
        "raw_baseline": [],
        "score": ["--entry-priority-mode", "score"],
        "score_momentum_52w": ["--entry-priority-mode", "score_momentum_52w"],
    }
    out: dict[str, Path] = {}
    for label, extra_args in variants.items():
        variant_dir = output_dir / label
        report_path = variant_dir / "phase13_artifact_shadow_replay_report.json"
        if not (skip_existing and report_path.exists()):
            cmd = [
                python_executable,
                str(_SCRIPTS / "run_phase13_artifact_shadow_replay.py"),
                "--runtime-dir",
                str(runtime_dir),
                "--output-dir",
                str(variant_dir),
                "--buyday-entry-engine",
                "orb_vwap",
                "--entry-window-mode",
                "setup_confirmed_3d",
                "--use-default-execution-gate",
                *extra_args,
            ]
            subprocess.run(cmd, cwd=str(_ROOT), check=True, stdout=subprocess.DEVNULL)
        out[label] = report_path
    return out


def _window_summary(attribution: dict[str, Any]) -> dict[str, Any]:
    variants = attribution.get("variants") or {}
    comparisons = {row.get("label"): row for row in attribution.get("comparisons") or []}
    overlay = variants.get("score_momentum_52w") or {}
    score = variants.get("score") or {}
    raw = variants.get("raw_baseline") or {}
    overlay_vs_score = comparisons.get("score_momentum_52w") or {}
    overlay_vs_raw = _compare_variant_rows("raw_baseline", raw, "score_momentum_52w", overlay)
    return {
        "score_total_return": score.get("portfolio_total_return"),
        "overlay_total_return": overlay.get("portfolio_total_return"),
        "raw_total_return": raw.get("portfolio_total_return"),
        "overlay_minus_score_return": _delta(overlay.get("portfolio_total_return"), score.get("portfolio_total_return")),
        "overlay_minus_raw_return": _delta(overlay.get("portfolio_total_return"), raw.get("portfolio_total_return")),
        "overlay_minus_score_final_equity": _delta(overlay.get("portfolio_final_equity"), score.get("portfolio_final_equity")),
        "overlay_minus_raw_final_equity": _delta(overlay.get("portfolio_final_equity"), raw.get("portfolio_final_equity")),
        "overlay_vs_score_entry_diff_realized": overlay_vs_score.get("net_realized_delta_from_entry_diff"),
        "overlay_vs_raw_entry_diff_realized": overlay_vs_raw.get("net_realized_delta_from_entry_diff"),
        "overlay_vs_score_added": overlay_vs_score.get("added_entry_count"),
        "overlay_vs_score_removed": overlay_vs_score.get("removed_entry_count"),
        "overlay_vs_score_top3_changed": (overlay_vs_score.get("trace_top3_change") or {}).get("changed_top3_count"),
        "overlay_beats_score": _beats(overlay, score),
        "overlay_beats_raw": _beats(overlay, raw),
    }


def _compare_variant_rows(base_label: str, base: dict[str, Any], compare_label: str, compare: dict[str, Any]) -> dict[str, Any]:
    base_entries = base.get("entries") or []
    compare_entries = compare.get("entries") or []
    base_by_key = {_entry_key(row): row for row in base_entries}
    compare_by_key = {_entry_key(row): row for row in compare_entries}
    removed = [base_by_key[key] for key in sorted(set(base_by_key) - set(compare_by_key))]
    added = [compare_by_key[key] for key in sorted(set(compare_by_key) - set(base_by_key))]
    return {
        "base_label": base_label,
        "label": compare_label,
        "removed_entry_count": len(removed),
        "added_entry_count": len(added),
        "removed_realized_pnl": _sum_realized(removed),
        "added_realized_pnl": _sum_realized(added),
        "net_realized_delta_from_entry_diff": round(_sum_realized(added) - _sum_realized(removed), 6),
    }


def _promotion_summary(windows: list[dict[str, Any]]) -> dict[str, Any]:
    ok = [row for row in windows if row.get("status") == "ok"]
    score_wins = sum(1 for row in ok if (row.get("summary") or {}).get("overlay_beats_score") is True)
    raw_wins = sum(1 for row in ok if (row.get("summary") or {}).get("overlay_beats_raw") is True)
    avg_score_return_delta = _avg([(row.get("summary") or {}).get("overlay_minus_score_return") for row in ok])
    avg_raw_return_delta = _avg([(row.get("summary") or {}).get("overlay_minus_raw_return") for row in ok])
    if not ok:
        recommendation = "blocked_no_completed_windows"
    elif score_wins == len(ok) and raw_wins >= max(1, len(ok) // 2):
        recommendation = "continue_observation_promising_not_live"
    else:
        recommendation = "do_not_promote_needs_more_evidence"
    return {
        "completed_windows": len(ok),
        "overlay_beats_score_windows": score_wins,
        "overlay_beats_raw_windows": raw_wins,
        "avg_overlay_minus_score_return": avg_score_return_delta,
        "avg_overlay_minus_raw_return": avg_raw_return_delta,
        "recommendation": recommendation,
    }


def render_walkforward_markdown(report: dict[str, Any]) -> str:
    promo = report.get("promotion_summary") or {}
    lines = [
        "# Phase13 Walk-Forward Attribution",
        "",
        f"- completed_windows: `{promo.get('completed_windows')}`",
        f"- overlay_beats_score_windows: `{promo.get('overlay_beats_score_windows')}`",
        f"- overlay_beats_raw_windows: `{promo.get('overlay_beats_raw_windows')}`",
        f"- avg_overlay_minus_score_return: `{promo.get('avg_overlay_minus_score_return')}`",
        f"- avg_overlay_minus_raw_return: `{promo.get('avg_overlay_minus_raw_return')}`",
        f"- recommendation: `{promo.get('recommendation')}`",
        "",
        "| window | status | overlay-score ret | overlay-raw ret | overlay-score equity | top3 changed | recommendation basis |",
        "|---|---|---:|---:|---:|---:|---|",
    ]
    for row in report.get("windows") or []:
        summary = row.get("summary") or {}
        lines.append(
            f"| {row.get('label')} | {row.get('status')} | {_fmt(summary.get('overlay_minus_score_return'))} "
            f"| {_fmt(summary.get('overlay_minus_raw_return'))} | {_fmt(summary.get('overlay_minus_score_final_equity'))} "
            f"| {_fmt(summary.get('overlay_vs_score_top3_changed'))} | score={summary.get('overlay_beats_score')} raw={summary.get('overlay_beats_raw')} |"
        )
    lines.append("")
    return "\n".join(lines)


def _parse_label_path(value: str) -> tuple[str, Path]:
    if "=" not in value:
        raise ValueError("--runtime must be label=path")
    label, path = value.split("=", 1)
    if not label.strip():
        raise ValueError("--runtime label cannot be empty")
    return label.strip(), Path(path)


def _has_selector_snapshots(runtime_dir: Path) -> bool:
    return (runtime_dir / "daily_selector_artifacts" / "snapshots").is_dir()


def _entry_key(row: dict[str, Any]) -> tuple[str, str, int]:
    return (str(row.get("timestamp") or ""), str(row.get("ticker") or ""), _safe_int(row.get("quantity")))


def _sum_realized(rows: list[dict[str, Any]]) -> float:
    return round(sum(_safe_float(row.get("realized_pnl")) for row in rows), 6)


def _beats(left: dict[str, Any], right: dict[str, Any]) -> bool | None:
    if not left or not right:
        return None
    left_return = left.get("portfolio_total_return")
    right_return = right.get("portfolio_total_return")
    if left_return is None or right_return is None:
        return None
    return _safe_float(left_return) > _safe_float(right_return)


def _delta(left: Any, right: Any) -> float | None:
    if left is None or right is None:
        return None
    return round(_safe_float(left) - _safe_float(right), 6)


def _avg(values: list[Any]) -> float | None:
    nums = [_safe_float(value) for value in values if value is not None]
    return None if not nums else round(sum(nums) / len(nums), 6)


def _safe_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _safe_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _fmt(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def _compact(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "window_count": report.get("window_count"),
        "completed_window_count": report.get("completed_window_count"),
        "promotion_summary": report.get("promotion_summary"),
        "windows": [
            {
                "label": row.get("label"),
                "status": row.get("status"),
                "summary": row.get("summary"),
                "reason": row.get("reason"),
            }
            for row in report.get("windows") or []
        ],
    }


if __name__ == "__main__":
    main()
