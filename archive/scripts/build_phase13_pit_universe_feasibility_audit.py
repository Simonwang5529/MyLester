#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mypeice.agents.investment.shadow_live.phase13_pit_universe_feasibility import (  # noqa: E402
    DEFAULT_HORIZONS,
    build_pit_universe_feasibility_audit,
)


DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "lester_engine_backtests" / "pit_universe_feasibility_audit"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Phase13 PIT universe feasibility audit.")
    parser.add_argument(
        "--root",
        action="append",
        default=[],
        help="Runtime/file root to scan. Repeatable. Defaults to runtime/shadow_live and runtime/lester_engine_backtests.",
    )
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--min-effective-n", type=float, default=20.0)
    parser.add_argument("--horizon", action="append", type=int, default=[])
    args = parser.parse_args(argv)

    roots = [Path(value) for value in args.root] if args.root else [
        _ROOT / "runtime" / "shadow_live",
        _ROOT / "runtime" / "lester_engine_backtests",
    ]
    horizons = tuple(args.horizon) if args.horizon else DEFAULT_HORIZONS
    payload = build_pit_universe_feasibility_audit(
        roots,
        horizons=horizons,
        min_effective_n=args.min_effective_n,
    )
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "pit_universe_feasibility_audit.json").write_text(
        json.dumps(payload, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    (output_dir / "pit_universe_feasibility_audit.md").write_text(
        render_markdown(payload),
        encoding="utf-8",
    )
    print(json.dumps({
        "verdict": payload["verdict"],
        "accepted_source_count": payload["accepted_source_count"],
        "unique_pit_day_count": payload["unique_pit_day_count"],
        "best_source_root": (payload.get("best_source") or {}).get("source_root"),
        "output_dir": str(output_dir),
    }, indent=2, sort_keys=True))
    return 0


def render_markdown(payload: dict[str, Any]) -> str:
    verdict = payload.get("verdict") or {}
    best = payload.get("best_source") or {}
    lines = [
        "# Phase13 PIT Universe Feasibility Audit",
        "",
        "> Observation-only inventory. This does not measure alpha and does not promote an execution rule.",
        "",
        "## Verdict",
        "",
        f"- status: `{verdict.get('status')}`",
        f"- recommended_next_step: `{verdict.get('recommended_next_step')}`",
        f"- reason: {verdict.get('reason') or ''}",
        "",
        "## Best Source",
        "",
        f"- source_root: `{best.get('source_root') or ''}`",
        f"- unique_day_count: `{best.get('unique_day_count')}`",
        f"- snapshot_count: `{best.get('snapshot_count')}`",
        f"- date_range: `{best.get('start_date') or ''}` -> `{best.get('end_date') or ''}`",
        f"- avg_candidate_count: `{best.get('avg_candidate_count')}`",
        f"- active_factor_value_row_rate: `{best.get('active_factor_value_row_rate')}`",
        f"- leader_filter_status_row_rate: `{best.get('leader_filter_status_row_rate')}`",
        "",
        "## Horizon Gates",
        "",
        "| horizon | required PIT days | min effective n |",
        "|---:|---:|---:|",
    ]
    for horizon, req in sorted((payload.get("horizon_requirements") or {}).items(), key=lambda item: int(item[0])):
        lines.append(
            f"| {horizon} | {req.get('required_unique_pit_days')} | {req.get('min_effective_n')} |"
        )
    lines.extend([
        "",
        "## Source Groups",
        "",
        "| days | snapshots | date range | avg candidates | active factor rate | source |",
        "|---:|---:|---|---:|---:|---|",
    ])
    for row in payload.get("source_groups") or []:
        lines.append(
            "| "
            f"{row.get('unique_day_count')} | {row.get('snapshot_count')} | "
            f"{row.get('start_date')} -> {row.get('end_date')} | "
            f"{row.get('avg_candidate_count')} | {row.get('active_factor_value_row_rate')} | "
            f"`{row.get('source_root')}` |"
        )
    evidence = payload.get("evidence_grade") or {}
    lines.extend([
        "",
        "## Evidence Grade",
        "",
        f"- grade: `{evidence.get('grade') or ''}`",
        f"- promotion_status: `{evidence.get('promotion_status') or ''}`",
        f"- source_contract: `{evidence.get('source_contract') or ''}`",
        "- limitations:",
    ])
    for limitation in evidence.get("limitations") or []:
        lines.append(f"  - `{limitation}`")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
