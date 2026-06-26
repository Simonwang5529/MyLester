#!/usr/bin/env python3
"""Build the Phase13 leader-filter edge summary.

Analysis-only. Reads candidate attribution rows and writes research artifacts
without touching selector, gates, broker, or execution behavior.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mypeice.agents.investment.shadow_live.phase13_leader_filter_edge_summary import (  # noqa: E402
    build_leader_filter_edge_summary,
)


DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "lester_engine_backtests" / "phase13_leader_filter_edge_summary"
SUMMARY_JSON = "leader_filter_edge_summary.json"
SUMMARY_MD = "leader_filter_edge_summary.md"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Phase13 leader-filter edge summary.")
    parser.add_argument("--candidate-dataset", required=True, help="candidate_selection_dataset.csv or JSON rows.")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--top-n", type=int, default=5)
    parser.add_argument("--newey-west-lag-5d", type=int, default=5)
    parser.add_argument("--newey-west-lag-10d", type=int, default=10)
    parser.add_argument("--newey-west-lag-21d", type=int, default=21)
    parser.add_argument("--min-cross-section", type=int, default=8)
    args = parser.parse_args(argv)

    rows = _load_candidate_dataset(Path(args.candidate_dataset))
    summary = build_leader_filter_edge_summary(
        rows,
        top_n=args.top_n,
        min_cross_section=args.min_cross_section,
        newey_west_lag_by_horizon={
            5: args.newey_west_lag_5d,
            10: args.newey_west_lag_10d,
            21: args.newey_west_lag_21d,
        },
    )

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / SUMMARY_JSON).write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    (output_dir / SUMMARY_MD).write_text(render_markdown(summary), encoding="utf-8")

    print(
        json.dumps(
            {
                "primary_horizon": summary["primary_horizon"],
                "primary_verdict": summary["primary_verdict"],
                "row_count": summary["row_count"],
                "output_dir": str(output_dir),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _load_candidate_dataset(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise SystemExit(f"candidate dataset not found: {path}")
    if path.suffix.lower() == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, list):
            return [row for row in payload if isinstance(row, dict)]
        if isinstance(payload, dict) and isinstance(payload.get("rows"), list):
            return [row for row in payload["rows"] if isinstance(row, dict)]
        raise SystemExit(f"expected candidate dataset JSON list or object with rows: {path}")

    with path.open("r", encoding="utf-8", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def render_markdown(summary: dict[str, Any]) -> str:
    lines = [
        "# Phase13 Leader Filter Edge Summary",
        "",
        "> Warning: observation-only research artifact; promotes no execution rule.",
        "",
        "## Verdict",
        "",
        f"- primary_horizon: `{summary.get('primary_horizon')}`",
        f"- primary_verdict: `{summary.get('primary_verdict')}`",
        f"- row_count: `{summary.get('row_count')}`",
        f"- top_n: `{summary.get('top_n')}`",
        "",
        "## Evidence Grade",
        "",
    ]
    evidence = summary.get("evidence_grade") or {}
    lines.extend(
        [
            f"- grade: `{evidence.get('grade') or ''}`",
            f"- promotion_status: `{evidence.get('promotion_status') or ''}`",
            f"- source_contract: `{evidence.get('source_contract') or ''}`",
            f"- claim_scope: `{evidence.get('claim_scope') or ''}`",
            "- limitations:",
        ]
    )
    for limitation in evidence.get("limitations") or []:
        lines.append(f"  - `{limitation}`")

    instrumentation = summary.get("leader_filter_instrumentation") or {}
    lines.extend(
        [
            "",
            "## Leader Filter Instrumentation",
            "",
            f"- rows_with_status: `{instrumentation.get('rows_with_status')}`",
            f"- rows_with_status_rate: `{_fmt(instrumentation.get('rows_with_status_rate'))}`",
            f"- rows_with_score: `{instrumentation.get('rows_with_score')}`",
            f"- rows_with_score_rate: `{_fmt(instrumentation.get('rows_with_score_rate'))}`",
            f"- pass_fail_row_count: `{instrumentation.get('pass_fail_row_count')}`",
            f"- interpretation: {instrumentation.get('interpretation')}",
            "",
            "| status | rows | days |",
            "|---|---:|---:|",
        ]
    )
    status_counts = instrumentation.get("status_counts") or {}
    status_days = instrumentation.get("status_day_counts") or {}
    for status, count in status_counts.items():
        lines.append(f"| {status} | {count} | {status_days.get(status)} |")
    lines.extend(
        [
            "",
            "| horizon | pass/fail rows | covered pass/fail rows | coverage | pass/fail days | covered days |",
            "|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for horizon, coverage in sorted((instrumentation.get("pass_fail_forward_coverage") or {}).items(), key=lambda item: int(item[0])):
        lines.append(
            "| "
            f"{horizon} | {coverage.get('pass_fail_row_count')} | {coverage.get('covered_pass_fail_row_count')} | "
            f"{_fmt(coverage.get('coverage_ratio'))} | {coverage.get('pass_fail_day_count')} | "
            f"{coverage.get('covered_pass_fail_day_count')} |"
        )

    lines.extend(
        [
            "",
            "## Horizon Summary",
            "",
            "| horizon | verdict | coverage | pass-fail spread | score IC | topN spread | effective n |",
            "|---:|---|---:|---:|---:|---:|---:|",
        ]
    )
    for horizon, payload in sorted((summary.get("horizons") or {}).items(), key=lambda item: int(item[0])):
        pass_fail = payload.get("pass_vs_fail_daily_spread") or {}
        score_ic = payload.get("leader_filter_score_daily_ic") or {}
        topn = payload.get("baseline_topN_vs_leader_filtered_topN") or {}
        fm = pass_fail.get("fama_macbeth") or {}
        score_fm = score_ic.get("fama_macbeth") or {}
        lines.append(
            "| "
            f"{horizon} | {payload.get('verdict')} | {_fmt((payload.get('coverage') or {}).get('coverage_ratio'))} | "
            f"{_fmt(pass_fail.get('mean_pass_minus_fail'))} | {_fmt(score_fm.get('mean_rho_day'))} | "
            f"{_fmt(topn.get('mean_leader_minus_baseline'))} | {_fmt(fm.get('effective_n'))} |"
        )

    lines.extend(
        [
            "",
            "## Setup Family x Leader Filter",
            "",
            "| horizon | setup family | leader status | rows | coverage | effective n | daily mean alpha | edge status |",
            "|---:|---|---|---:|---:|---:|---:|---|",
        ]
    )
    for horizon, payload in sorted((summary.get("horizons") or {}).items(), key=lambda item: int(item[0])):
        panel = payload.get("setup_family_x_leader_filter_status") or {}
        for cell in panel.get("cells") or []:
            lines.append(
                "| "
                f"{horizon} | {cell.get('setup_family')} | {cell.get('leader_filter_status')} | "
                f"{cell.get('row_count')} | {_fmt(cell.get('coverage_ratio'))} | "
                f"{_fmt(cell.get('effective_n'))} | {_fmt(cell.get('daily_mean_outcome'))} | "
                f"{cell.get('edge_evaluation_status')} |"
            )

    lines.extend(
        [
            "",
            "## TopN Challenger",
            "",
            "Leader-filtered TopN is signal-only. It does not change live selection.",
        ]
    )
    return "\n".join(lines) + "\n"


def _fmt(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6f}"
    return str(value)


if __name__ == "__main__":
    raise SystemExit(main())
