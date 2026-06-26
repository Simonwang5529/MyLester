#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_DASHBOARD = _ROOT / "data" / "dashboard_v2" / "phase12e_bridge_validation.json"
DEFAULT_FULL_METHOD = (
    _ROOT
    / "runtime"
    / "shadow_live"
    / "phase12e_original_30m_backfill_20260501_20260612_phase8_payload"
    / "artifact_shadow_replay_core15_ext15_default_gate"
    / "phase13_artifact_shadow_replay_report.json"
)
DEFAULT_NO_WORLD_STRICT = (
    _ROOT
    / "runtime"
    / "shadow_live"
    / "no_world_price_flow_20260501_20260612"
    / "artifact_shadow_replay_core15_ext15_default_gate"
    / "phase13_artifact_shadow_replay_report.json"
)
DEFAULT_EQUIVALENCE_AUDIT = (
    _ROOT
    / "runtime"
    / "shadow_live"
    / "phase8_live_equivalence_audit_20260501_20260612_phase8_payload"
    / "live_phase8_equivalence_audit.json"
)
DEFAULT_OUTPUT = _ROOT / "runtime" / "shadow_live" / "shadow_replay_method_comparison.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare simplified E3 validation with full-method shadow-live replay.")
    parser.add_argument("--dashboard", default=str(DEFAULT_DASHBOARD))
    parser.add_argument("--full-method-report", default=str(DEFAULT_FULL_METHOD))
    parser.add_argument("--no-world-strict-report", default=str(DEFAULT_NO_WORLD_STRICT))
    parser.add_argument("--equivalence-audit", default=str(DEFAULT_EQUIVALENCE_AUDIT))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--update-dashboard", action="store_true")
    args = parser.parse_args(argv)

    report = write_comparison_outputs(
        dashboard_path=Path(args.dashboard),
        full_method_report_path=Path(args.full_method_report),
        no_world_strict_report_path=Path(args.no_world_strict_report),
        equivalence_audit_path=Path(args.equivalence_audit),
        output_path=Path(args.output),
        update_dashboard=bool(args.update_dashboard),
    )
    print(json.dumps({"output": str(args.output), "return_gap": report["return_gap"], "verdict": report["verdict"]}, indent=2, sort_keys=True))
    return 0


def write_comparison_outputs(
    *,
    dashboard_path: Path,
    full_method_report_path: Path,
    no_world_strict_report_path: Path | None = None,
    equivalence_audit_path: Path,
    output_path: Path,
    update_dashboard: bool,
) -> dict[str, Any]:
    dashboard_payload = _read_json(dashboard_path)
    full_method_report = _read_json(full_method_report_path)
    no_world_strict_report = _read_json(no_world_strict_report_path) if no_world_strict_report_path and no_world_strict_report_path.exists() else None
    equivalence_audit = _read_json(equivalence_audit_path) if equivalence_audit_path.exists() else {}
    report = build_comparison_report(
        dashboard_payload=dashboard_payload,
        full_method_report=full_method_report,
        no_world_strict_report=no_world_strict_report,
        equivalence_audit=equivalence_audit,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    (output_path.with_suffix(".md")).write_text(_markdown(report), encoding="utf-8")
    if update_dashboard:
        dashboard_payload["shadow_validation_lanes"] = _dashboard_lanes(report, output_path)
        dashboard_payload["world_context_tracking_lanes"] = report["world_context_tracking"]
        comparison = dashboard_payload.setdefault("replay_method_comparison", {})
        comparison["method_gap_attribution"] = report["gap_attribution"]
        comparison["return_gap"] = report["return_gap"]
        dashboard_path.write_text(json.dumps(dashboard_payload, indent=2, sort_keys=True), encoding="utf-8")
    return report


def build_comparison_report(
    *,
    dashboard_payload: dict[str, Any],
    full_method_report: dict[str, Any],
    no_world_strict_report: dict[str, Any] | None = None,
    equivalence_audit: dict[str, Any],
) -> dict[str, Any]:
    comparison = dashboard_payload.get("replay_method_comparison") or {}
    simplified = comparison.get("simplified_e3_dashboard_validation") or {}
    previous = comparison.get("simplified_e3_previous_high_exposure_baseline") or {}
    full = _full_method_lane(full_method_report, equivalence_audit)
    no_world_strict = _no_world_strict_lane(no_world_strict_report or full_method_report)
    simplified_return = _num(simplified.get("portfolio_return"))
    full_return = _num(full.get("portfolio_return"))
    previous_return = _num(previous.get("portfolio_return"))
    return_gap = {
        "full_method_minus_simplified": _round_gap(full_return, simplified_return),
        "full_method_minus_previous_high_exposure": _round_gap(full_return, previous_return),
        "simplified_minus_previous_high_exposure": _round_gap(simplified_return, previous_return),
    }
    lanes = [
        {
            "lane_id": "simplified_e3_dashboard_validation",
            "label": simplified.get("label") or "60D simplified E3 dashboard-validation replay",
            "role": "optimistic_signal_validation",
            "source_quality": "simplified_dashboard_validation",
            "window": simplified.get("window") or {},
            "source_report": simplified.get("source_report"),
            "portfolio_return": simplified_return,
            "final_equity": _num(simplified.get("final_equity")),
            "max_drawdown": _num(simplified.get("max_drawdown")),
            "max_gross_exposure_pct": _num(simplified.get("max_gross_exposure_pct")),
            "opened_trades": simplified.get("opened_trades"),
            "closed_trades": simplified.get("closed_trades"),
            "profit_factor": _num(simplified.get("profit_factor")),
        },
        full,
    ]
    report = {
        "artifact": "shadow_replay_method_comparison",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "verdict": "DUAL_TRACK_SHADOW_VALIDATION_REQUIRED",
        "lanes": lanes,
        "world_context_tracking": _world_context_tracking_lanes(simplified=simplified, previous=previous, full=full, no_world_strict=no_world_strict),
        "return_gap": return_gap,
        "gap_attribution": _gap_attribution(simplified=simplified, previous=previous, full=full, return_gap=return_gap),
        "noise_assessment": {
            "status": "POSSIBLE_BUT_NOT_PROVEN",
            "reason": "Different windows, source provenance, execution strictness, and context completeness mean the return gap cannot be assigned to market noise alone.",
        },
        "shadow_policy": {
            "status": "DUAL_TRACK_SHADOW_VALIDATION",
            "active_lanes": [
                "simplified_e3_dashboard_validation",
                "full_method_normalized_shadow_live_replay",
            ],
            "primary_operating_lane": "full_method_normalized_shadow_live_replay",
            "secondary_signal_lane": "simplified_e3_dashboard_validation",
            "rule": "Keep both lanes visible in shadow; do not promote live execution until the strict lane and live-persisted context converge.",
        },
    }
    return report


def _full_method_lane(report: dict[str, Any], audit: dict[str, Any]) -> dict[str, Any]:
    metrics = report.get("metrics") or {}
    return {
        "lane_id": "full_method_normalized_shadow_live_replay",
        "label": "60D full-method normalized shadow-live replay",
        "role": "strict_shadow_live_equivalence",
        "source_quality": "legacy_normalized_not_full_live_persisted",
        "source_contract": report.get("source_contract") or {},
        "equivalence_audit_verdict": audit.get("final_verdict"),
        "equivalence_audit_summary": audit.get("summary") or {},
        "portfolio_return": _num(metrics.get("portfolio_total_return")),
        "final_equity": _num(metrics.get("portfolio_final_equity")),
        "initial_capital": _num(metrics.get("portfolio_initial_capital")),
        "realized_pnl": _num(metrics.get("net_realized_pnl")),
        "opened_trades": report.get("paper_trades_opened"),
        "closed_trades": report.get("paper_trades_closed"),
        "win_rate": _num(metrics.get("win_rate")),
        "profit_factor": _num(metrics.get("profit_factor")),
        "max_drawdown": _num(metrics.get("portfolio_max_drawdown")),
        "max_gross_exposure_pct": _num(metrics.get("portfolio_max_gross_exposure_pct")),
        "negative_cash_observed": metrics.get("portfolio_negative_cash_observed"),
        "candidate_rows": report.get("candidate_rows"),
        "snapshot_count": report.get("snapshot_count"),
        "execution_gate": report.get("execution_gate") or {},
        "world_context_quality": "normalized_minimal_context",
    }


def _no_world_strict_lane(report: dict[str, Any]) -> dict[str, Any]:
    metrics = report.get("metrics") or {}
    return {
        "source_report": report.get("runtime_dir"),
        "portfolio_return": _num(metrics.get("portfolio_total_return")),
        "final_equity": _num(metrics.get("portfolio_final_equity")),
        "initial_capital": _num(metrics.get("portfolio_initial_capital")),
        "realized_pnl": _num(metrics.get("net_realized_pnl")),
        "opened_trades": report.get("paper_trades_opened"),
        "closed_trades": report.get("paper_trades_closed"),
        "win_rate": _num(metrics.get("win_rate")),
        "profit_factor": _num(metrics.get("profit_factor")),
        "max_drawdown": _num(metrics.get("portfolio_max_drawdown")),
        "max_gross_exposure_pct": _num(metrics.get("portfolio_max_gross_exposure_pct")),
        "candidate_rows": report.get("candidate_rows"),
        "snapshot_count": report.get("snapshot_count"),
    }


def _gap_attribution(
    *,
    simplified: dict[str, Any],
    previous: dict[str, Any],
    full: dict[str, Any],
    return_gap: dict[str, Any],
) -> list[dict[str, Any]]:
    return [
        {
            "factor": "window_mismatch",
            "status": "OPEN",
            "detail": f"simplified={simplified.get('window') or 'unknown'} vs full=2026-05-01..2026-06-12",
        },
        {
            "factor": "exposure_and_gate_strictness",
            "status": "LIKELY_MATERIAL",
            "detail": "Full-method replay includes default execution gate, max concurrent positions, daily buy cap, ledger cash/exposure, quotes, slippage, and ExitEngine path.",
        },
        {
            "factor": "source_quality",
            "status": "LIKELY_MATERIAL",
            "detail": "Full-method replay method fields recompute cleanly but source is normalized/backfilled, not full live-persisted context.",
        },
        {
            "factor": "world_context_completeness",
            "status": "OPEN",
            "detail": "Full-method historical world context is normalized/minimal, so live context alpha is not fully tested.",
        },
        {
            "factor": "higher_exposure_baseline",
            "status": "MEASURED",
            "detail": f"Previous high-exposure simplified lane return={previous.get('portfolio_return')} vs current simplified={simplified.get('portfolio_return')}; gap={return_gap.get('simplified_minus_previous_high_exposure')}.",
        },
        {
            "factor": "noise",
            "status": "POSSIBLE_BUT_NOT_PROVEN",
            "detail": "The sample remains small enough for noise, but methodology differences must be isolated before blaming noise.",
        },
    ]


def _dashboard_lanes(report: dict[str, Any], output_path: Path) -> dict[str, Any]:
    return {
        "status": "DUAL_TRACK_SHADOW_VALIDATION",
        "comparison_artifact": str(output_path),
        "active_lanes": report["shadow_policy"]["active_lanes"],
        "primary_operating_lane": report["shadow_policy"]["primary_operating_lane"],
        "secondary_signal_lane": report["shadow_policy"]["secondary_signal_lane"],
        "return_gap": report["return_gap"],
        "lanes": [
            {
                "lane_id": lane["lane_id"],
                "label": lane["label"],
                "role": lane["role"],
                "portfolio_return": lane.get("portfolio_return"),
                "final_equity": lane.get("final_equity"),
                "source_quality": lane.get("source_quality"),
            }
            for lane in report["lanes"]
        ],
    }


def _world_context_tracking_lanes(
    *,
    simplified: dict[str, Any],
    previous: dict[str, Any],
    full: dict[str, Any],
    no_world_strict: dict[str, Any],
) -> dict[str, Any]:
    return {
        "status": "TRACK_WITH_WORLD_AND_NO_WORLD",
        "plain_english": (
            "Track live with-world decisions separately from no-world price/flow evidence. "
            "There is no completed full historical with-world backtest yet."
        ),
        "primary_question": "Does live world context improve or hurt the price/flow opportunity engine?",
        "lanes": [
            {
                "lane_id": "with_world_live_shadow",
                "label": "Live shadow with world context",
                "world_context": "enabled_live",
                "inputs": [
                    "live scorecard evidence",
                    "world_model_context",
                    "events/catalysts when present",
                    "Phase8 resolve_opportunity_tier",
                    "shadow-live execution ledger",
                ],
                "historical_backtest_status": "NOT_AVAILABLE_YET",
                "tracking_status": "ACTIVE_FORWARD_SHADOW_ONLY",
                "portfolio_return": None,
                "interpretation": "This lane can prove whether world context helps, but it needs forward shadow history.",
            },
            {
                "lane_id": "no_world_price_flow_simplified",
                "label": "No-world price/flow simplified E3 validation",
                "world_context": "disabled",
                "inputs": [
                    "price",
                    "relative strength",
                    "flow/sector flow",
                    "short_horizon_score",
                    "rank/cluster",
                    "simplified E3 execution validation",
                ],
                "historical_backtest_status": "AVAILABLE",
                "tracking_status": "DASHBOARD_REFERENCE",
                "source_report": simplified.get("source_report"),
                "portfolio_return": _num(simplified.get("portfolio_return")),
                "final_equity": _num(simplified.get("final_equity")),
                "interpretation": "Best current no-world signal-validation evidence, but less strict than shadow-live wiring.",
            },
            {
                "lane_id": "no_world_price_flow_strict_execution",
                "label": "No-rich-world strict execution replay",
                "world_context": "normalized_minimal",
                "inputs": [
                    "price",
                    "relative strength",
                    "flow/sector flow",
                    "liquidity",
                    "volatility",
                    "persisted selector artifact snapshots",
                    "simulate_shadow_run",
                    "ExitEngine",
                ],
                "historical_backtest_status": "AVAILABLE",
                "tracking_status": "STRICT_REFERENCE",
                "source_report": no_world_strict.get("source_report"),
                "portfolio_return": _num(no_world_strict.get("portfolio_return")),
                "final_equity": _num(no_world_strict.get("final_equity")),
                "opened_trades": no_world_strict.get("opened_trades"),
                "closed_trades": no_world_strict.get("closed_trades"),
                "profit_factor": _num(no_world_strict.get("profit_factor")),
                "interpretation": "Stricter execution wiring, but historical world context is minimal/normalized rather than live intelligence.",
            },
        ],
        "previous_high_exposure_reference": {
            "portfolio_return": _num(previous.get("portfolio_return")),
            "final_equity": _num(previous.get("final_equity")),
            "interpretation": "Keep as historical high-exposure no-world reference, not as the current operating lane.",
        },
    }


def _markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Shadow Replay Method Comparison",
        "",
        f"- verdict: {report['verdict']}",
        f"- shadow policy: {report['shadow_policy']['status']}",
        f"- full minus simplified return: {report['return_gap']['full_method_minus_simplified']}",
        "",
        "## Lanes",
    ]
    for lane in report["lanes"]:
        lines.append(f"- {lane['lane_id']}: return={lane.get('portfolio_return')} final_equity={lane.get('final_equity')} role={lane.get('role')}")
    lines += ["", "## Gap Attribution"]
    for row in report["gap_attribution"]:
        lines.append(f"- {row['factor']}: {row['status']} - {row['detail']}")
    lines.append("")
    return "\n".join(lines)


def _round_gap(left: float | None, right: float | None) -> float | None:
    if left is None or right is None:
        return None
    return round(left - right, 6)


def _num(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"failed to read {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise SystemExit(f"expected JSON object at {path}")
    return payload


if __name__ == "__main__":
    raise SystemExit(main())
