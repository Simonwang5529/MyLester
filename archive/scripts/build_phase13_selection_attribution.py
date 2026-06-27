#!/usr/bin/env python3
"""Build Phase13 selection-attribution artifacts from existing replay inputs.

Analysis-only CLI. Loads selector snapshots, replay report, selection trace, and
daily panel data; writes attribution outputs without touching any live broker or
execution paths.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mypeice.agents.investment.shadow_live.phase13_selection_attribution import (  # noqa: E402
    build_candidate_dataset,
    selected_vs_rejected_summary,
    selection_attribution_verdict,
    setup_family_summary,
    theme_exposure_attribution,
    winner_vs_loser_summary,
)

DEFAULT_DAILY_PANEL = _ROOT / "runtime" / "pool_intelligence" / "pool74_daily_prices_2024_2026.csv"
DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "lester_engine_backtests" / "phase13_selection_attribution"
MARKDOWN_NAME = "phase13_selection_attribution.md"
CSV_NAME = "candidate_selection_dataset.csv"
WARNING_TEXT = "attribution-only, promotes nothing"
CSV_FIELDS = [
    "as_of",
    "timestamp",
    "ticker",
    "rank",
    "score",
    "risk_bucket",
    "first_cluster_flag",
    "entry_state",
    "daily_selected",
    "setup_family",
    "setup_subtype",
    "setup_quality_score",
    "score_role",
    "selector_alpha_status",
    "leader_filter_pass",
    "leader_filter_status",
    "leader_filter_score",
    "leader_filter_reasons",
    "leader_filter_components",
    "leader_filter_role",
    "leader_filter_alpha_status",
    "stop_price",
    "entry_price",
    "stop_distance_pct",
    "selected_for_buy",
    "terminal_stage",
    "terminal_disposition",
    "eligible_but_not_bought",
    "fwd_3d_return",
    "fwd_5d_return",
    "fwd_10d_return",
    "fwd_21d_return",
    "fwd_3d_alpha_vs_qqq",
    "fwd_5d_alpha_vs_qqq",
    "fwd_10d_alpha_vs_qqq",
    "fwd_21d_alpha_vs_qqq",
    "realized_pnl",
    "realized_return",
    "exit_date",
    "exit_trigger",
    "outcome_bucket",
    "correlated_open_position_count",
    "max_pair_corr_to_open_positions",
    "avg_pair_corr_to_open_positions",
    "same_day_correlated_selected_count",
    "same_day_correlated_top_eligible_count",
    "correlation_basket_id",
    "basket_insufficient_history",
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Phase13 selection-attribution artifacts from existing runtime inputs.")
    parser.add_argument("--runtime-dir", required=True)
    parser.add_argument("--replay-report", required=True)
    parser.add_argument("--selection-trace", required=True)
    parser.add_argument("--daily-panel", default=str(DEFAULT_DAILY_PANEL))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    args = parser.parse_args(argv)

    runtime_dir = Path(args.runtime_dir)
    output_dir = Path(args.output_dir)
    snapshots = _load_snapshots(runtime_dir)
    replay_report = _load_json_object(Path(args.replay_report), label="replay report")
    trace_rows = _load_trace_rows(Path(args.selection_trace))
    daily_panel_rows = _load_daily_panel(Path(args.daily_panel))

    dataset = build_candidate_dataset(
        snapshots=snapshots,
        trace_rows=trace_rows,
        replay_report=replay_report,
        daily_panel_rows=daily_panel_rows,
    )
    winner_loser = winner_vs_loser_summary(dataset)
    selected_rejected = selected_vs_rejected_summary(dataset)
    theme = theme_exposure_attribution(dataset)
    setup_family = setup_family_summary(dataset)
    verdict = selection_attribution_verdict(winner_loser, selected_rejected, theme)

    output_dir.mkdir(parents=True, exist_ok=True)
    _write_dataset_csv(output_dir / CSV_NAME, dataset)
    (output_dir / "winner_vs_loser_summary.json").write_text(
        json.dumps(winner_loser, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    (output_dir / "selected_vs_rejected_summary.json").write_text(
        json.dumps(selected_rejected, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    (output_dir / "theme_exposure_attribution.json").write_text(
        json.dumps(theme, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    (output_dir / "setup_family_summary.json").write_text(
        json.dumps(setup_family, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    (output_dir / MARKDOWN_NAME).write_text(
        _render_markdown(
            dataset=dataset,
            snapshots=snapshots,
            trace_rows=trace_rows,
            daily_panel_rows=daily_panel_rows,
            winner_loser=winner_loser,
            selected_rejected=selected_rejected,
            theme=theme,
            setup_family=setup_family,
            verdict=verdict,
        ),
        encoding="utf-8",
    )

    print(
        json.dumps(
            {
                "candidate_count": len(dataset),
                "verdict": verdict.get("verdict"),
                "output_dir": str(output_dir),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _load_snapshots(runtime_dir: Path) -> list[dict[str, Any]]:
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    paths = sorted(snapshot_dir.glob("daily_selector_*.json"))
    if not paths:
        paths = sorted((runtime_dir / "daily_selector_artifacts").glob("daily_selector_*.json"))
    if not paths:
        raise SystemExit(
            "no selector snapshots found under "
            f"{runtime_dir / 'daily_selector_artifacts' / 'snapshots'} or "
            f"{runtime_dir / 'daily_selector_artifacts'}"
        )
    return [_load_json_object(path, label="snapshot") for path in paths]


def _load_json_object(path: Path, *, label: str) -> dict[str, Any]:
    if not path.exists():
        raise SystemExit(f"{label} file not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"failed to read {label} {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise SystemExit(f"expected {label} JSON object at {path}")
    return payload


def _load_trace_rows(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise SystemExit(f"selection trace file not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"failed to read selection trace {path}: {exc}") from exc
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        raw_rows = payload.get("rows")
        if isinstance(raw_rows, list):
            rows = raw_rows
        else:
            raw_rows = payload.get("selection_trace")
            rows = raw_rows if isinstance(raw_rows, list) else []
    else:
        raise SystemExit(f"expected selection trace JSON list or object at {path}")
    return [row for row in rows if isinstance(row, dict)]


def _load_daily_panel(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise SystemExit(f"daily panel file not found: {path}")
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            expected = {"ticker", "date", "open", "high", "low", "close", "volume"}
            fieldnames = set(reader.fieldnames or [])
            missing = sorted(expected - fieldnames)
            if missing:
                raise SystemExit(f"daily panel missing required columns: {', '.join(missing)}")
            for row in reader:
                ticker = str(row.get("ticker") or "").upper()
                date_value = str(row.get("date") or "")
                if not ticker or not date_value:
                    continue
                clean = {
                    "ticker": ticker,
                    "date": date_value,
                    "open": _float_or_none(row.get("open")),
                    "high": _float_or_none(row.get("high")),
                    "low": _float_or_none(row.get("low")),
                    "close": _float_or_none(row.get("close")),
                    "volume": _float_or_none(row.get("volume")),
                }
                rows.append(clean)
    except OSError as exc:
        raise SystemExit(f"failed to read daily panel {path}: {exc}") from exc
    return rows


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


def _write_dataset_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field) for field in CSV_FIELDS})


def _render_markdown(
    *,
    dataset: list[dict[str, Any]],
    snapshots: list[dict[str, Any]],
    trace_rows: list[dict[str, Any]],
    daily_panel_rows: list[dict[str, Any]],
    winner_loser: dict[str, Any],
    selected_rejected: dict[str, Any],
    theme: dict[str, Any],
    setup_family: dict[str, Any],
    verdict: dict[str, Any],
) -> str:
    bucket_counts = Counter(str(row.get("outcome_bucket") or "unknown") for row in dataset)
    insufficient_history_count = sum(1 for row in dataset if bool(row.get("basket_insufficient_history")))
    correlated_selected_count = sum(
        1 for row in dataset if int(_float_or_none(row.get("same_day_correlated_selected_count")) or 0) > 0
    )

    lines = [
        "# Phase13 Selection Attribution",
        "",
        f"> Warning: {WARNING_TEXT}.",
        "",
        "## Coverage",
        "",
        f"- snapshot_count: `{len(snapshots)}`",
        f"- snapshot_candidate_count: `{sum(len(snapshot.get('rows') or []) for snapshot in snapshots)}`",
        f"- selection_trace_count: `{len(trace_rows)}`",
        f"- daily_panel_row_count: `{len(daily_panel_rows)}`",
        f"- candidate_dataset_row_count: `{len(dataset)}`",
        f"- selected_for_buy_count: `{sum(1 for row in dataset if bool(row.get('selected_for_buy')) )}`",
        f"- eligible_but_not_bought_count: `{sum(1 for row in dataset if bool(row.get('eligible_but_not_bought')) )}`",
        f"- basket_insufficient_history_count: `{insufficient_history_count}`",
        "",
        "## Outcome Buckets",
        "",
        "| bucket | count |",
        "|---|---:|",
    ]
    for bucket in sorted(bucket_counts):
        lines.append(f"| {bucket} | {bucket_counts[bucket]} |")

    lines.extend(
        [
            "",
            "## Winner vs Loser",
            "",
            "| metric | value |",
            "|---|---:|",
        ]
    )
    for key in [
        "selected_big_winner_count",
        "hard_stop_loser_count",
        "selected_big_winner_avg_score",
        "hard_stop_loser_avg_score",
        "selected_big_winner_avg_rank",
        "hard_stop_loser_avg_rank",
        "score_spread_big_winner_minus_hard_stop",
        "rank_spread_big_winner_minus_hard_stop",
    ]:
        lines.append(f"| {key} | {_fmt(winner_loser.get(key))} |")

    lines.extend(
        [
            "",
            "## Selected vs Rejected",
            "",
            "| metric | value |",
            "|---|---:|",
        ]
    )
    for key in [
        "executed_winner_count",
        "eligible_rejected_count",
        "rejected_winner_count",
        "raw_rejected_winner_count",
        "alpha_rejected_winner_count",
        "executed_winner_avg_score",
        "rejected_winner_avg_score",
        "executed_winner_avg_rank",
        "rejected_winner_avg_rank",
        "executed_winners_outrank_rejected_winners",
    ]:
        lines.append(f"| {key} | {_fmt(selected_rejected.get(key))} |")

    lines.extend(
        [
            "",
            "## Setup Family",
            "",
            f"- interpretation: `{setup_family.get('interpretation')}`",
            "",
            "| family | candidates | selected | eligible rejected | hard stops | rejected winners | avg 10d QQQ alpha | avg stop distance |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    families = setup_family.get("families") if isinstance(setup_family.get("families"), dict) else {}
    for family, row in sorted(families.items()):
        lines.append(
            "| "
            f"{family} | "
            f"{row.get('candidate_count')} | "
            f"{row.get('selected_count')} | "
            f"{row.get('eligible_rejected_count')} | "
            f"{row.get('hard_stop_loser_count')} | "
            f"{row.get('rejected_winner_count')} | "
            f"{_fmt(row.get('avg_fwd_10d_alpha_vs_qqq'))} | "
            f"{_fmt(row.get('avg_stop_distance_pct'))} |"
        )

    lines.extend(
        [
            "",
            "## Correlation Basket",
            "",
            f"- correlated_selected_rows: `{correlated_selected_count}`",
            f"- correlated_hard_stop_count: `{theme.get('correlated_hard_stop_count')}`",
            f"- avg_pairwise_corr_hard_stop_basket: `{_fmt(theme.get('avg_pairwise_corr_hard_stop_basket'))}`",
            f"- hard_stop_pnl_capture_rate: `{_fmt(theme.get('hard_stop_pnl_capture_rate'))}`",
            f"- theme_risk_dominates: `{theme.get('theme_risk_dominates')}`",
            f"- basket_insufficient_history_count: `{insufficient_history_count}`",
            "",
            "## Final Verdict",
            "",
            f"- verdict: `{verdict.get('verdict')}`",
            f"- sample_sufficient: `{verdict.get('sample_sufficient')}`",
            f"- selected_big_winner_count: `{verdict.get('selected_big_winner_count')}`",
            f"- hard_stop_loser_count: `{verdict.get('hard_stop_loser_count')}`",
            f"- min_selected_big_winner_count: `{verdict.get('min_selected_big_winner_count')}`",
            f"- min_hard_stop_loser_count: `{verdict.get('min_hard_stop_loser_count')}`",
            f"- has_material_winner_loser_edge: `{verdict.get('has_material_winner_loser_edge')}`",
            f"- executed_winners_outrank_rejected_winners: `{verdict.get('executed_winners_outrank_rejected_winners')}`",
            f"- theme_risk_dominates: `{verdict.get('theme_risk_dominates')}`",
            "",
            f"Warning: {WARNING_TEXT}.",
            "",
        ]
    )
    return "\n".join(lines)


def _fmt(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:.6f}".rstrip("0").rstrip(".")
    return str(value)


if __name__ == "__main__":
    raise SystemExit(main())
