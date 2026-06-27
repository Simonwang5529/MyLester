#!/usr/bin/env python3
"""Build the Phase13 selection-edge validation grid.

Analysis-only. Reuses candidate attribution data and writes grid artifacts
without touching replay, selector, gates, broker, or execution behavior.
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

from mypeice.agents.investment.shadow_live.phase13_selection_attribution import build_candidate_dataset  # noqa: E402
from mypeice.agents.investment.shadow_live.phase13_selection_edge_grid import (  # noqa: E402
    build_grid,
)

from build_phase13_selection_attribution import (  # noqa: E402
    DEFAULT_DAILY_PANEL,
    _load_daily_panel,
    _load_json_object,
    _load_snapshots,
    _load_trace_rows,
)


DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "lester_engine_backtests" / "phase13_selection_edge_grid"
GRID_JSON = "grid.json"
GRID_MD = "grid.md"
DAILY_IC_CSV = "daily_ic.csv"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Phase13 selection-edge validation grid.")
    parser.add_argument("--candidate-dataset", help="Pre-built candidate_selection_dataset.csv or JSON list.")
    parser.add_argument("--runtime-dir", help="Runtime dir containing daily_selector_artifacts.")
    parser.add_argument("--replay-report", help="Tier1 replay report JSON.")
    parser.add_argument("--selection-trace", help="Selection trace JSON sidecar.")
    parser.add_argument("--daily-panel", default=str(DEFAULT_DAILY_PANEL))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--min-cross-section", type=int, default=8)
    parser.add_argument("--newey-west-lag-3d", type=int, default=3)
    parser.add_argument("--newey-west-lag-5d", type=int, default=5)
    parser.add_argument("--newey-west-lag-10d", type=int, default=10)
    args = parser.parse_args(argv)

    rows = _load_or_build_rows(args)
    grid = build_grid(
        rows,
        min_cross_section=args.min_cross_section,
        newey_west_lag_by_horizon={
            3: args.newey_west_lag_3d,
            5: args.newey_west_lag_5d,
            10: args.newey_west_lag_10d,
        },
    )

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / GRID_JSON).write_text(
        json.dumps(_json_safe_grid(grid), indent=2, sort_keys=True),
        encoding="utf-8",
    )
    _write_daily_ic_csv(output_dir / DAILY_IC_CSV, grid["daily_ic_rows"])
    (output_dir / GRID_MD).write_text(_render_markdown(grid), encoding="utf-8")

    print(
        json.dumps(
            {
                "verdict": grid["verdict"]["verdict"],
                "row_count": grid["row_count"],
                "primary_daily_ic_count": grid["primary_cell"]["daily_ic_count"],
                "output_dir": str(output_dir),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _load_or_build_rows(args: argparse.Namespace) -> list[dict[str, Any]]:
    if args.candidate_dataset:
        return _load_candidate_dataset(Path(args.candidate_dataset))
    required = [args.runtime_dir, args.replay_report, args.selection_trace, args.daily_panel]
    if not all(required):
        raise SystemExit(
            "provide --candidate-dataset or all of --runtime-dir, --replay-report, --selection-trace, --daily-panel"
        )
    daily_panel_rows = _load_daily_panel(Path(args.daily_panel))
    return build_candidate_dataset(
        snapshots=_load_snapshots(Path(args.runtime_dir)),
        trace_rows=_load_trace_rows(Path(args.selection_trace)),
        replay_report=_load_json_object(Path(args.replay_report), label="replay report"),
        daily_panel_rows=daily_panel_rows,
    )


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


def _write_daily_ic_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields = [
        "as_of",
        "predictor",
        "population",
        "horizon",
        "outcome",
        "rho_day",
        "snapshot_count",
        "median_snapshot_n",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field) for field in fields})


def _render_markdown(grid: dict[str, Any]) -> str:
    verdict = grid["verdict"]
    primary = grid["primary_cell"]
    fm = primary["fama_macbeth"]
    mono = primary["quantile_monotonicity"]
    lines = [
        "# Phase13 Selection Edge Validation Grid",
        "",
        "> Warning: attribution-only, promotes nothing.",
        "",
        "## Evidence Grade",
        "",
    ]
    evidence_grade = grid.get("evidence_grade") or {}
    lines.extend(
        [
            f"- grade: `{evidence_grade.get('grade') or ''}`",
            f"- promotion_status: `{evidence_grade.get('promotion_status') or ''}`",
            f"- source_contract: `{evidence_grade.get('source_contract') or ''}`",
            f"- claim_scope: `{evidence_grade.get('claim_scope') or ''}`",
            "- limitations:",
        ]
    )
    for limitation in evidence_grade.get("limitations") or []:
        lines.append(f"  - `{limitation}`")
    lines.extend(
        [
            "",
        "## Verdict",
        "",
        f"- verdict: `{verdict.get('verdict')}`",
        f"- n_days: `{verdict.get('n_days')}`",
        f"- effective_n: `{_fmt(verdict.get('effective_n'))}`",
        f"- mean_rho_day: `{_fmt(verdict.get('mean_rho_day'))}`",
        f"- newey_west_p: `{_fmt(verdict.get('newey_west_p'))}`",
        f"- quantile_monotone: `{verdict.get('quantile_monotone')}`",
        f"- forward_coverage_sufficient: `{verdict.get('forward_coverage_sufficient')}`",
        f"- forward_coverage_ratio: `{_fmt(verdict.get('forward_coverage_ratio'))}`",
        "",
        "## Primary Cell",
        "",
        f"- predictor: `{primary.get('predictor')}`",
        f"- population: `{primary.get('population')}`",
        f"- horizon: `{primary.get('horizon')}`",
        f"- outcome: `{primary.get('outcome')}`",
        f"- snapshot_ic_count: `{primary.get('snapshot_ic_count')}`",
        f"- daily_ic_count: `{primary.get('daily_ic_count')}`",
        f"- newey_west_lag: `{fm.get('newey_west_lag')}`",
        f"- top_minus_bottom_median: `{_fmt(mono.get('top_minus_bottom_median'))}`",
        f"- monotonicity_rho: `{_fmt(mono.get('monotonicity_rho'))}`",
        "",
        "## Power",
        "",
        f"- hard_min_days: `{verdict.get('hard_min_days')}`",
        f"- min_effective_n: `{_fmt(verdict.get('min_effective_n'))}`",
        f"- power_lever: {verdict.get('power_lever')}",
        f"- eligible_panel: {grid.get('population_notes', {}).get('eligible', '')}",
        "",
        "## Forward Coverage",
        "",
        "| horizon | outcome | status | rows | computable rows | coverage | as-of days | computable days | truncated start | truncated end | panel end |",
        "|---:|---|---|---:|---:|---:|---:|---:|---|---|---|",
    ]
    )
    for horizon, by_kind in sorted((grid.get("horizon_coverage") or {}).items(), key=lambda item: int(item[0])):
        for kind in ("alpha", "raw"):
            coverage = by_kind.get(kind) or {}
            lines.append(
                "| "
                f"{horizon} | {coverage.get('outcome')} | {coverage.get('status')} | "
                f"{coverage.get('row_count')} | {coverage.get('computable_row_count')} | "
                f"{_fmt(coverage.get('coverage_ratio'))} | {coverage.get('as_of_count')} | "
                f"{coverage.get('computable_as_of_count')} | {coverage.get('truncated_as_of_start') or ''} | "
                f"{coverage.get('truncated_as_of_end') or ''} | {coverage.get('panel_end_date') or ''} |"
            )
    lines.extend(
        [
            "",
        "## Layer Panels",
        "",
        "> Secondary descriptive screen over selector components; does not prove causal edge.",
        f"> Outcome: `{(grid.get('layer_panels') or {}).get('outcome')}`.",
        "",
        "### Categorical Layers",
        "",
        "| feature | status | aggregation | ranking metric | best group | worst group | daily mean spread | eligible groups |",
        "|---|---|---|---|---|---|---:|---:|",
        ]
    )
    layer_panels = grid.get("layer_panels") or {}
    for feature, panel in (layer_panels.get("categorical") or {}).items():
        lines.append(
            "| "
            f"{feature} | {panel.get('status')} | {panel.get('aggregation') or ''} | "
            f"{panel.get('ranking_metric') or ''} | {panel.get('best_group') or ''} | "
            f"{panel.get('worst_group') or ''} | {_fmt(panel.get('daily_mean_spread'))} | "
            f"{panel.get('eligible_group_count')} |"
        )
    setup_family_panel = (layer_panels.get("categorical") or {}).get("setup_family") or {}
    setup_family_groups = setup_family_panel.get("groups") or []
    if setup_family_groups:
        lines.extend(
            [
                "",
                "### Setup Family Groups",
                "",
                "| family | rows | days | effective n | daily mean alpha | daily median alpha | pooled median alpha | hit rate |",
                "|---|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for group in sorted(setup_family_groups, key=lambda item: str(item.get("value") or "")):
            lines.append(
                "| "
                f"{group.get('value')} | {group.get('n')} | {group.get('day_count')} | "
                f"{_fmt(group.get('effective_n'))} | {_fmt(group.get('daily_mean_outcome'))} | "
                f"{_fmt(group.get('daily_median_outcome'))} | {_fmt(group.get('pooled_median_outcome'))} | "
                f"{_fmt(group.get('pooled_hit_rate'))} |"
            )
    lines.extend(
        [
            "",
            "### Continuous Layers",
            "",
            "| feature | eval population | status | daily ICs | mean rho | NW p | effective n | full zero rate |",
            "|---|---|---|---:|---:|---:|---:|---:|",
        ]
    )
    for feature, panel in (layer_panels.get("continuous") or {}).items():
        fm_panel = panel.get("fama_macbeth") or {}
        full_population = panel.get("full_population") or {}
        full_zero_rate = full_population.get("zero_value_rate", panel.get("zero_value_rate"))
        lines.append(
            "| "
            f"{feature} | {panel.get('evaluation_population') or 'full'} | {panel.get('status')} | "
            f"{panel.get('daily_ic_count')} | "
            f"{_fmt(fm_panel.get('mean_rho_day'))} | {_fmt(fm_panel.get('p_value'))} | "
            f"{_fmt(fm_panel.get('effective_n'))} | {_fmt(full_zero_rate)} |"
        )
    matched = grid.get("matched_horizon_diagnostics") or {}
    lines.extend(
        [
            "",
            "## Matched Horizon Diagnostics",
            "",
            "> Splits setup families into 10d full, 10d+21d matched, and 10d-only/no-21d slices. "
            "Directional patterns are hypotheses, not findings.",
            f"> Status: `{matched.get('status')}`. Newey-West lag: `{matched.get('newey_west_lag')}`.",
            "",
            "| family | segment | rows | days | as-of start | as-of end | 10d daily mean alpha | 21d daily mean alpha | effective n | flags |",
            "|---|---|---:|---:|---|---|---:|---:|---:|---|",
        ]
    )
    families = matched.get("families") if isinstance(matched.get("families"), dict) else {}
    for family, segments in sorted(families.items()):
        if not isinstance(segments, dict):
            continue
        for segment in matched.get("segments") or []:
            row = segments.get(segment) or {}
            flags = ", ".join(str(flag) for flag in row.get("interpretation_flags") or [])
            lines.append(
                "| "
                f"{family} | {segment} | {row.get('row_count')} | {row.get('day_count')} | "
                f"{row.get('as_of_start') or ''} | {row.get('as_of_end') or ''} | "
                f"{_fmt(row.get('daily_mean_10d_alpha'))} | {_fmt(row.get('daily_mean_21d_alpha'))} | "
                f"{_fmt(row.get('effective_n'))} | {flags} |"
            )
    lines.extend(
        [
            "",
        "## Grid",
        "",
        "| predictor | population | horizon | outcome | status | daily ICs | mean rho | NW p | effective n |",
        "|---|---|---:|---|---|---:|---:|---:|---:|",
        ]
    )
    for cell in grid["cells"]:
        fm = cell["fama_macbeth"]
        lines.append(
            "| "
            f"{cell['predictor']} | {cell['population']} | {cell['horizon']} | {cell['outcome']} | "
            f"{cell.get('status')} | {cell['daily_ic_count']} | {_fmt(fm.get('mean_rho_day'))} | "
            f"{_fmt(fm.get('p_value'))} | {_fmt(fm.get('effective_n'))} |"
        )
    lines.extend(["", "Warning: attribution-only, promotes nothing.", ""])
    return "\n".join(lines)


def _json_safe_grid(grid: dict[str, Any]) -> dict[str, Any]:
    safe = dict(grid)
    # Keep JSON compact enough for review; the full daily series is emitted to CSV.
    safe.pop("daily_ic_rows", None)
    return safe


def _fmt(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6f}".rstrip("0").rstrip(".")
    return str(value)


if __name__ == "__main__":
    raise SystemExit(main())
