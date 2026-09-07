from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# V3 = independent TradingAgents control arm (see
# docs/superpowers/specs/2026-07-03-v3-tradingagents-independent-lane-design.md).
# Readiness means the independent lane produces its own artifacts. The old
# contract — demanding the V2/V3 bridges be enabled inside the V1 main runtime
# and a V3 paper trade exist there — structurally incentivized contaminating
# the V1 control arm and was removed in M0.
V3_LANE_DIRNAME = "phase13_v3_tradingagents"


def build_lester_v2_v3_readiness_audit(
    runtime_root: Path,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    lane_dir = runtime_root / "shadow_live" / V3_LANE_DIRNAME
    daily_report = _read_json(lane_dir / "shadow_daily_report.json")
    decision_log_path = lane_dir / "v3_decision_log.jsonl"
    today = (now or datetime.now(timezone.utc)).date().isoformat()
    report_day = str(daily_report.get("run_id") or "")[:10]
    missing: list[str] = []
    if not lane_dir.is_dir():
        missing.append("v3_lane_runtime_dir")
    if not daily_report:
        missing.append("v3_lane_daily_report")
    elif report_day != today:
        missing.append("v3_lane_daily_report_current_day")
    if not decision_log_path.exists():
        missing.append("v3_lane_decision_log")
    return {
        "schema_version": "lester_v2_v3_readiness_audit_v1",
        "status": "ready" if not missing else "external_evidence_missing",
        "observation_only": True,
        "contract": "v3_independent_lane",
        "v3_lane_dir": str(lane_dir),
        "v3_lane_daily_report_run_id": daily_report.get("run_id"),
        "v3_lane_daily_report_day": report_day or None,
        "v3_lane_decision_log_present": decision_log_path.exists(),
        "v1_main_runtime_bridge_required": False,
        "missing_requirements": missing,
        "safety": {
            "trading_enabled": False,
            "schwab_order_endpoints_enabled": False,
            "account_mutation_enabled": False,
            "may_route_order": False,
            "may_mutate_account": False,
        },
    }


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}
