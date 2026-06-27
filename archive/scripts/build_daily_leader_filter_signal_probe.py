#!/usr/bin/env python3
"""Build a daily signal-only leader-filter probe from OHLCV data."""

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

from mypeice.agents.investment.shadow_live.daily_leader_filter_signal_probe import (  # noqa: E402
    build_daily_leader_filter_signal_probe,
)


DEFAULT_DAILY_PANEL = _ROOT / "runtime" / "pool_intelligence" / "pool74_daily_prices_2024_2026.csv"
DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "lester_engine_backtests" / "daily_leader_filter_signal_probe"
PROBE_JSON = "daily_leader_filter_signal_probe.json"
PROBE_MD = "daily_leader_filter_signal_probe.md"
ROWS_CSV = "daily_leader_filter_signal_rows.csv"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build daily leader-filter signal-only probe.")
    parser.add_argument("--daily-panel", default=str(DEFAULT_DAILY_PANEL))
    parser.add_argument("--start-date", default="2026-01-02")
    parser.add_argument("--end-date")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--top-n", type=int, default=5)
    parser.add_argument("--min-effective-n", type=float, default=20.0)
    parser.add_argument("--newey-west-lag-5d", type=int, default=5)
    parser.add_argument("--newey-west-lag-10d", type=int, default=10)
    parser.add_argument("--newey-west-lag-21d", type=int, default=21)
    args = parser.parse_args(argv)

    rows = _load_daily_panel(Path(args.daily_panel))
    probe = build_daily_leader_filter_signal_probe(
        rows,
        start_date=args.start_date,
        end_date=args.end_date,
        top_n=args.top_n,
        min_effective_n=args.min_effective_n,
        newey_west_lag_by_horizon={
            5: args.newey_west_lag_5d,
            10: args.newey_west_lag_10d,
            21: args.newey_west_lag_21d,
        },
    )

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    probe_without_rows = {key: value for key, value in probe.items() if key != "candidate_rows"}
    (output_dir / PROBE_JSON).write_text(json.dumps(probe_without_rows, indent=2, sort_keys=True), encoding="utf-8")
    _write_rows_csv(output_dir / ROWS_CSV, probe["candidate_rows"])
    (output_dir / PROBE_MD).write_text(render_markdown(probe_without_rows), encoding="utf-8")

    print(
        json.dumps(
            {
                "row_count": probe["row_count"],
                "primary_verdict": probe["leader_summary"]["primary_verdict"],
                "output_dir": str(output_dir),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _load_daily_panel(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise SystemExit(f"daily panel not found: {path}")
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return [dict(row) for row in reader]


def _write_rows_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields = [
        "as_of",
        "timestamp",
        "ticker",
        "rank",
        "score",
        "leader_filter_pass",
        "leader_filter_status",
        "leader_filter_score",
        "leader_filter_role",
        "leader_filter_alpha_status",
        "setup_family",
        "raw_signal_source",
        "rs_score",
        "momentum",
        "liquidity_score",
        "rs_status",
        "rs_1d",
        "rs_vs_basket",
        "return_21d",
        "ticker_return_21d",
        "return_63d",
        "near_52w_high",
        "avg_dollar_volume_20d",
        "extension_pct_20d",
        "atr_pct_14d",
        "fwd_5d_return",
        "fwd_5d_alpha_vs_qqq",
        "fwd_10d_return",
        "fwd_10d_alpha_vs_qqq",
        "fwd_21d_return",
        "fwd_21d_alpha_vs_qqq",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field) for field in fields})


def render_markdown(probe: dict[str, Any]) -> str:
    summary = probe.get("leader_summary") or {}
    evidence = probe.get("evidence_grade") or {}
    lines = [
        "# Daily Leader Filter Signal Probe",
        "",
        "> Signal-only daily OHLCV probe. This is not Lester same-pipeline execution evidence.",
        "",
        "## Verdict",
        "",
        f"- primary_verdict: `{summary.get('primary_verdict')}`",
        f"- primary_horizon: `{summary.get('primary_horizon')}`",
        f"- row_count: `{probe.get('row_count')}`",
        f"- start_date: `{probe.get('start_date')}`",
        f"- end_date: `{probe.get('end_date') or ''}`",
        "",
        "## Evidence Grade",
        "",
        f"- grade: `{evidence.get('grade') or ''}`",
        f"- promotion_status: `{evidence.get('promotion_status') or ''}`",
        f"- source_contract: `{evidence.get('source_contract') or ''}`",
        f"- claim_scope: `{evidence.get('claim_scope') or ''}`",
        "- limitations:",
    ]
    for limitation in evidence.get("limitations") or []:
        lines.append(f"  - `{limitation}`")

    inst = summary.get("leader_filter_instrumentation") or {}
    lines.extend(
        [
            "",
            "## Instrumentation",
            "",
            f"- pass_fail_row_count: `{inst.get('pass_fail_row_count')}`",
            f"- status_counts: `{inst.get('status_counts')}`",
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
    return "\n".join(lines) + "\n"


def _fmt(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6f}"
    return str(value)


if __name__ == "__main__":
    raise SystemExit(main())
