from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def build_lester_v2_v3_chain_audit(runtime_root: Path) -> dict[str, Any]:
    return build_lester_v2_v3_chain_audit_from_phase13_dir(
        runtime_root / "shadow_live" / "phase13",
        runtime_root=runtime_root,
    )


def build_lester_v2_v3_chain_audit_from_phase13_dir(
    phase13: Path,
    *,
    runtime_root: Path | None = None,
) -> dict[str, Any]:
    daily_report = _read_json(phase13 / "shadow_daily_report.json")
    v3_decision = _read_json(phase13 / "v3_tradingagents_decision_bridge.json")
    v3_review = _read_json(phase13 / "v3_tradingagents_paper_review.json")
    trades = _read_jsonl(phase13 / "shadow_paper_trades.jsonl")
    artifact_presence = {
        "shadow_daily_report": bool(daily_report),
        "shadow_paper_trades": (phase13 / "shadow_paper_trades.jsonl").exists(),
        "v3_tradingagents_decision_bridge": bool(v3_decision),
        "v3_tradingagents_paper_review": bool(v3_review),
    }
    v2_bridge = daily_report.get("v2_finrobot_decision_bridge") if isinstance(daily_report, dict) else {}
    v3_bridge = daily_report.get("v3_tradingagents_decision_bridge") if isinstance(daily_report, dict) else {}
    notifications = daily_report.get("trade_email_notifications") if isinstance(daily_report, dict) else []
    v3_trades = [
        trade for trade in trades
        if str(trade.get("paper_account_lane") or "") == "lester_v3_tradingagents"
    ]
    v3_notifications = [
        row for row in (notifications or [])
        if isinstance(row, dict) and str(row.get("paper_account_lane") or "") == "lester_v3_tradingagents"
    ]
    run_id = daily_report.get("run_id") if isinstance(daily_report, dict) else None
    run_day = str(run_id or "")[:10]
    # Bind trade evidence to the current run day: the trade ledger is cumulative,
    # so an all-time count would keep the audit "ready" forever after one trade.
    v3_trades_run_day = [
        trade for trade in v3_trades
        if run_day and str(trade.get("timestamp") or "")[:10] == run_day
    ]
    missing = _missing_requirements(
        artifact_presence=artifact_presence,
        v2_bridge=v2_bridge if isinstance(v2_bridge, dict) else {},
        v3_bridge=v3_bridge if isinstance(v3_bridge, dict) else {},
        v3_trade_count=len(v3_trades_run_day),
        v3_email_count=len(v3_notifications),
    )
    return {
        "schema_version": "lester_v2_v3_paper_chain_audit_v0",
        "available": not missing,
        "status": "ready" if not missing else "missing",
        "mode": "paper_chain_audit",
        "observation_only": True,
        "may_route_order": False,
        "may_mutate_account": False,
        "runtime_root": str(runtime_root or phase13.parent.parent),
        "phase13_dir": str(phase13),
        "run_id": run_id,
        "artifact_presence": artifact_presence,
        "v2_finrobot_paper_chain_enabled": _bridge_enabled(v2_bridge),
        "v3_tradingagents_paper_chain_enabled": _bridge_enabled(v3_bridge),
        "v2_decision_counts": dict((v2_bridge or {}).get("decision_counts") or {}),
        "v3_decision_counts": dict((v3_bridge or {}).get("decision_counts") or {}),
        "v3_decision_source_counts": dict((v3_bridge or {}).get("decision_source_counts") or {}),
        "v3_paper_trade_count": len(v3_trades_run_day),
        "v3_paper_trade_count_all_time": len(v3_trades),
        "latest_v3_trade_timestamp": max(
            (str(trade.get("timestamp") or "") for trade in v3_trades),
            default=None,
        ),
        "v3_email_notification_count": len(v3_notifications),
        "missing_requirements": missing,
        "rows": _rows(v3_trades, v3_notifications),
    }


def _missing_requirements(
    *,
    artifact_presence: dict[str, bool],
    v2_bridge: dict[str, Any],
    v3_bridge: dict[str, Any],
    v3_trade_count: int,
    v3_email_count: int,
) -> list[str]:
    missing = [name for name, present in artifact_presence.items() if not present]
    if not _bridge_enabled(v2_bridge):
        missing.append("v2_finrobot_decision_bridge_paper_mode")
    if not _bridge_enabled(v3_bridge):
        missing.append("v3_tradingagents_decision_bridge_paper_mode")
    if v3_trade_count <= 0:
        missing.append("v3_paper_trade")
    if v3_email_count <= 0:
        missing.append("v3_trade_email_notification")
    return missing


def _bridge_enabled(payload: Any) -> bool:
    return isinstance(payload, dict) and payload.get("mode") == "paper"


def _rows(trades: list[dict[str, Any]], notifications: list[dict[str, Any]]) -> list[dict[str, Any]]:
    notified = {str(row.get("ticker") or "").upper(): row for row in notifications}
    rows = []
    for trade in trades:
        ticker = str(trade.get("ticker") or "").upper()
        notification = notified.get(ticker, {})
        rows.append(
            {
                "ticker": ticker,
                "side": trade.get("side"),
                "paper_account_lane": trade.get("paper_account_lane"),
                "v2_finrobot_decision": trade.get("v2_finrobot_decision"),
                "v3_tradingagents_decision": trade.get("v3_tradingagents_decision"),
                "v3_tradingagents_decision_source": trade.get("v3_tradingagents_decision_source"),
                "email_sent": notification.get("sent"),
            }
        )
    return rows


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (FileNotFoundError, OSError):
        return rows
    for line in lines:
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            rows.append(payload)
    return rows
