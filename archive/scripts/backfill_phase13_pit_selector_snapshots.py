#!/usr/bin/env python3
from __future__ import annotations

import argparse
import importlib.util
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

_CAPTURE_SCRIPT = _ROOT / "scripts" / "build_phase13_historical_shadow_capture.py"
_SPEC = importlib.util.spec_from_file_location("build_phase13_historical_shadow_capture", _CAPTURE_SCRIPT)
historical_capture = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
sys.modules["build_phase13_historical_shadow_capture"] = historical_capture
_SPEC.loader.exec_module(historical_capture)

DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "shadow_live" / "phase13_pit_snapshot_backfill_20260102_20260622"
DEFAULT_AUDIT_DIR = _ROOT / "runtime" / "lester_engine_backtests" / "pit_universe_feasibility_audit"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Backfill available Phase13 PIT selector snapshots, then audit powered readiness.")
    parser.add_argument("--start", default="2026-01-02")
    parser.add_argument("--end", default="2026-06-22")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--audit-output-dir", default=str(DEFAULT_AUDIT_DIR))
    parser.add_argument("--limit", type=int, default=120)
    parser.add_argument("--min-effective-n", type=float, default=20.0)
    parser.add_argument("--horizon", action="append", type=int, default=[])
    parser.add_argument(
        "--current-universe",
        default=str(_ROOT / "runtime" / "universe" / "current_universe.json"),
        help="Current-universe bridge file used only by build_phase13_candidates; not used as historical candidate supply.",
    )
    args = parser.parse_args(argv)

    horizons = tuple(args.horizon) if args.horizon else DEFAULT_HORIZONS
    payload = backfill_phase13_pit_selector_snapshots(
        start=args.start,
        end=args.end,
        output_dir=Path(args.output_dir),
        audit_output_dir=Path(args.audit_output_dir),
        limit=args.limit,
        min_effective_n=args.min_effective_n,
        horizons=horizons,
        current_universe=Path(args.current_universe),
    )
    print(json.dumps({
        "status": payload["status"],
        "captured_days_added": payload["capture_report"]["captured_day_count"],
        "selector_snapshot_count": payload["capture_report"]["selector_snapshot_count"],
        "readiness_status": payload["feasibility_audit"]["verdict"]["status"],
        "best_unique_day_count": (payload["feasibility_audit"].get("best_source") or {}).get("unique_day_count"),
        "remaining_days_to_power": payload["remaining_days_to_power"],
        "output_dir": str(Path(args.output_dir)),
        "audit_output_dir": str(Path(args.audit_output_dir)),
    }, indent=2, sort_keys=True))
    return 0


def backfill_phase13_pit_selector_snapshots(
    *,
    start: str,
    end: str,
    output_dir: Path,
    audit_output_dir: Path,
    limit: int = 120,
    min_effective_n: float = 20.0,
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
    current_universe: dict[str, Any] | str | Path | None = None,
    store: Any | None = None,
    audit_roots: list[str | Path] | None = None,
) -> dict[str, Any]:
    capture = historical_capture.build_historical_shadow_capture(
        start=start,
        end=end,
        output_dir=output_dir,
        store=store,
        limit=limit,
        include_diagnostics=True,
        current_universe=current_universe,
    )
    audit = build_pit_universe_feasibility_audit(
        audit_roots or [
            _ROOT / "runtime" / "shadow_live",
            _ROOT / "runtime" / "lester_engine_backtests",
            output_dir,
        ],
        horizons=horizons,
        min_effective_n=min_effective_n,
    )
    audit_output_dir.mkdir(parents=True, exist_ok=True)
    (audit_output_dir / "pit_universe_feasibility_audit.json").write_text(
        json.dumps(audit, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    (audit_output_dir / "pit_universe_feasibility_audit.md").write_text(
        _audit_markdown(audit),
        encoding="utf-8",
    )

    payload = {
        "source": "phase13_pit_selector_snapshot_backfill",
        "status": _status(capture, audit),
        "start": start,
        "end": end,
        "capture_report": {
            "source": capture.get("source"),
            "captured_day_count": len(capture.get("captured_days") or []),
            "captured_days": capture.get("captured_days") or [],
            "available_scorecard_day_count": len(capture.get("available_scorecard_days") or []),
            "missing_persisted_scorecard_day_count": len(capture.get("missing_persisted_scorecard_days") or []),
            "selector_snapshot_count": capture.get("selector_snapshot_count"),
            "output_dir": capture.get("output_dir"),
            "daily_selector_artifact_dir": capture.get("daily_selector_artifact_dir"),
            "capture_contract": capture.get("capture_contract"),
        },
        "feasibility_audit": audit,
        "remaining_days_to_power": _remaining_days(audit),
        "decision": {
            "promotes_execution": False,
            "promotes_alpha_claim": False,
            "allowed_next_step": "continue_forward_or_persisted_scorecard_capture_until_powered_day_gate_is_met",
            "not_allowed": "use_current_pool_or_derived_attribution_csv_as_historical_candidate_supply",
        },
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "pit_selector_snapshot_backfill_report.json").write_text(
        json.dumps(payload, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    (output_dir / "pit_selector_snapshot_backfill_report.md").write_text(
        _markdown(payload),
        encoding="utf-8",
    )
    return payload


def _status(capture: dict[str, Any], audit: dict[str, Any]) -> str:
    if not capture.get("captured_days"):
        return "NO_NEW_PERSISTED_SCORECARD_DAYS_AVAILABLE"
    verdict = (audit.get("verdict") or {}).get("status")
    if verdict == "PIT_SOURCE_AVAILABLE_FOR_POWERED_NULL":
        return "PIT_SNAPSHOTS_BACKFILLED_POWERED_READY"
    return "PIT_SNAPSHOTS_BACKFILLED_NOT_POWERED"


def _remaining_days(audit: dict[str, Any]) -> dict[str, int]:
    best_days = int((audit.get("best_source") or {}).get("unique_day_count") or 0)
    out: dict[str, int] = {}
    for horizon, requirement in (audit.get("horizon_requirements") or {}).items():
        required = int(requirement.get("required_unique_pit_days") or 0)
        out[str(horizon)] = max(0, required - best_days)
    return out


def _markdown(payload: dict[str, Any]) -> str:
    capture = payload.get("capture_report") or {}
    audit = payload.get("feasibility_audit") or {}
    verdict = audit.get("verdict") or {}
    best = audit.get("best_source") or {}
    lines = [
        "# Phase13 PIT Selector Snapshot Backfill",
        "",
        "> Observation-only backfill from persisted scorecard snapshots. This does not use current pool as historical supply.",
        "",
        "## Status",
        "",
        f"- status: `{payload.get('status')}`",
        f"- readiness_status: `{verdict.get('status')}`",
        f"- captured_days_added: `{capture.get('captured_day_count')}`",
        f"- selector_snapshot_count: `{capture.get('selector_snapshot_count')}`",
        f"- missing_persisted_scorecard_days: `{capture.get('missing_persisted_scorecard_day_count')}`",
        "",
        "## Best PIT Source After Backfill",
        "",
        f"- source_root: `{best.get('source_root') or ''}`",
        f"- unique_day_count: `{best.get('unique_day_count')}`",
        f"- date_range: `{best.get('start_date') or ''}` -> `{best.get('end_date') or ''}`",
        "",
        "## Remaining Days To Powered Gate",
        "",
        "| horizon | remaining PIT days |",
        "|---:|---:|",
    ]
    for horizon, remaining in sorted((payload.get("remaining_days_to_power") or {}).items(), key=lambda item: int(item[0])):
        lines.append(f"| {horizon} | {remaining} |")
    lines.extend([
        "",
        "## Decision",
        "",
        f"- promotes_execution: `{(payload.get('decision') or {}).get('promotes_execution')}`",
        f"- promotes_alpha_claim: `{(payload.get('decision') or {}).get('promotes_alpha_claim')}`",
        f"- allowed_next_step: `{(payload.get('decision') or {}).get('allowed_next_step')}`",
        f"- not_allowed: `{(payload.get('decision') or {}).get('not_allowed')}`",
    ])
    return "\n".join(lines) + "\n"


def _audit_markdown(audit: dict[str, Any]) -> str:
    verdict = audit.get("verdict") or {}
    best = audit.get("best_source") or {}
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
        "",
        "## Horizon Gates",
        "",
        "| horizon | required PIT days | min effective n |",
        "|---:|---:|---:|",
    ]
    for horizon, requirement in sorted((audit.get("horizon_requirements") or {}).items(), key=lambda item: int(item[0])):
        lines.append(
            f"| {horizon} | {requirement.get('required_unique_pit_days')} | {requirement.get('min_effective_n')} |"
        )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
