"""Thin provenance gate for Lester overlay claims.

This module does not run a replay and does not measure edge. It converts the
existing PIT inventory and price-panel coverage into explicit claim boundaries,
so long-window overlay claims cannot silently fall back to hindsight-prone data.
"""

from __future__ import annotations

from typing import Any


def build_lester_overlay_readiness_gate(
    *,
    pit_audit: dict[str, Any],
    price_panel_summary: dict[str, Any],
    signal_only_sources: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    best = pit_audit.get("best_source") or {}
    horizon_requirements = pit_audit.get("horizon_requirements") or {}
    pit_days = int(best.get("unique_day_count") or 0)
    shortest_gate = _shortest_required_days(horizon_requirements)
    ready = shortest_gate is not None and pit_days >= shortest_gate
    price_days = int(price_panel_summary.get("n_days") or price_panel_summary.get("unique_day_count") or 0)

    full_status = (
        "FULL_LESTER_OVERLAY_POWERED"
        if ready
        else "NOT_POWERED_FOR_FULL_LESTER_OVERLAY"
    )
    full_reason = (
        f"Best PIT source has {pit_days} days and meets the shortest powered gate of {shortest_gate} days."
        if ready
        else f"Best PIT source has {pit_days} days below the {shortest_gate}-day shortest gate."
    )
    one_line = (
        "Full Lester overlay is PIT-powered; price-only regime overlay remains a separate claim."
        if ready
        else "Full Lester overlay is PIT-blocked; price-only regime overlay is allowed."
    )

    return {
        "source_contract": "lester_overlay_readiness_gate_v1",
        "verdict": {
            "status": full_status,
            "one_line": one_line,
            "pit_status": (pit_audit.get("verdict") or {}).get("status"),
        },
        "claim_gates": {
            "full_lester_overlay": {
                "provenance_tag": "replay_ready",
                "allowed": ready,
                "usable_days": pit_days,
                "window": {
                    "start_date": best.get("start_date"),
                    "end_date": best.get("end_date"),
                },
                "reason": full_reason,
                "source": best.get("source_root"),
            },
            "price_only_regime_overlay": {
                "provenance_tag": "price_only",
                "allowed": price_days > 0,
                "usable_days": price_days,
                "window": {
                    "start_date": price_panel_summary.get("start_date"),
                    "end_date": price_panel_summary.get("end_date"),
                },
                "reason": "Uses only adjusted index and pool prices; does not validate within-pool Lester selection.",
                "source": price_panel_summary.get("source"),
            },
            "signal_only_state_research": {
                "provenance_tag": "signal_only",
                "allowed": bool(signal_only_sources),
                "usable_days": max(
                    [int(row.get("n_days") or row.get("unique_day_count") or 0) for row in (signal_only_sources or [])],
                    default=0,
                ),
                "window": _combined_window(signal_only_sources or []),
                "reason": "May study opportunity-state behavior, but cannot be used as full Lester replay evidence.",
                "sources": signal_only_sources or [],
            },
            "current_pool_as_historical_supply": {
                "provenance_tag": "hindsight_risk",
                "allowed": False,
                "usable_days": 0,
                "window": {"start_date": None, "end_date": None},
                "reason": "Current declared pool cannot impersonate historical PIT candidate supply.",
            },
        },
        "horizon_deficits": _horizon_deficits(pit_days, horizon_requirements),
    }


def render_lester_overlay_readiness_markdown(report: dict[str, Any]) -> str:
    verdict = report.get("verdict") or {}
    lines = [
        "# Lester Overlay Readiness Gate",
        "",
        f"- source_contract: `{report.get('source_contract')}`",
        f"- status: `{verdict.get('status')}`",
        f"- one_line: {verdict.get('one_line') or ''}",
        "",
        "## Claim Gates",
        "",
        "| claim | provenance | allowed | usable_days | window |",
        "|---|---|---:|---:|---|",
    ]
    for name, gate in (report.get("claim_gates") or {}).items():
        window = gate.get("window") or {}
        lines.append(
            f"| {name} | {gate.get('provenance_tag')} | {gate.get('allowed')} | "
            f"{gate.get('usable_days')} | {window.get('start_date')} -> {window.get('end_date')} |"
        )
    lines.extend(["", "## Reasons", ""])
    for name, gate in (report.get("claim_gates") or {}).items():
        lines.append(f"- `{name}`: {gate.get('reason') or ''}")
    return "\n".join(lines) + "\n"


def _shortest_required_days(horizon_requirements: dict[str, Any]) -> int | None:
    values = [
        int(row.get("required_unique_pit_days"))
        for row in horizon_requirements.values()
        if isinstance(row, dict) and row.get("required_unique_pit_days") is not None
    ]
    return min(values) if values else None


def _horizon_deficits(pit_days: int, horizon_requirements: dict[str, Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    for horizon, row in horizon_requirements.items():
        if not isinstance(row, dict):
            continue
        required = row.get("required_unique_pit_days")
        if required is None:
            continue
        out[str(horizon)] = max(0, int(required) - pit_days)
    return out


def _combined_window(rows: list[dict[str, Any]]) -> dict[str, str | None]:
    starts = [str(row.get("start_date")) for row in rows if row.get("start_date")]
    ends = [str(row.get("end_date")) for row in rows if row.get("end_date")]
    return {
        "start_date": min(starts) if starts else None,
        "end_date": max(ends) if ends else None,
    }
