from __future__ import annotations

# P0/P1 transitional audit contract helpers for Lester v1.
# Do not add alpha, ranking, selector, sizing, event-gate, or exit-policy
# business logic here. This module is for audit metadata, safety checks, and
# artifact reconciliation only until the P2 ledger/simulator split lands.

import hashlib
import os
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any


class AuditPermissionError(RuntimeError):
    pass


class ActionType(str, Enum):
    WATCH = "WATCH"
    BUY = "BUY"
    ADD = "ADD"
    SELL = "SELL"
    TRIM = "TRIM"
    EXIT = "EXIT"
    RISK_REDUCING = "RISK_REDUCING"
    DIAGNOSTIC = "DIAGNOSTIC"


class FinalAction(str, Enum):
    WATCH = "WATCH"
    BLOCK = "BLOCK"
    PAPER_BUY = "PAPER_BUY"
    PAPER_SELL = "PAPER_SELL"
    PAPER_ONLY = "PAPER_ONLY"
    NO_ORDER = "NO_ORDER"
    ERROR = "ERROR"


class BlockerSeverity(str, Enum):
    INFO = "info"
    SOFT_BLOCK = "soft_block"
    HARD_BLOCK = "hard_block"
    EXECUTION_BLOCK = "execution_block"
    DIAGNOSTIC = "diagnostic"


@dataclass
class BlockerEntry:
    stage: str
    reason: str
    severity: str
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class ExecutionPermissions:
    lane: str = "lester_v1"
    allow_signal_ledger_write: bool = True
    allow_broker_order_routing: bool = False
    allow_real_account_mutation: bool = False
    allow_shadow_position_mutation: bool = True
    allow_paper_trade_creation: bool = True
    trading_enabled: bool = False
    account_mutation_enabled: bool = False
    schwab_order_endpoints_enabled: bool = False


@dataclass
class CandidateAuditState:
    ticker: str
    lane: str
    action_type: str
    final_action: str
    daily_selected: bool
    paper_trade_created: bool
    broker_order_routed: bool
    primary_blocker: str | None
    blocker_stack: list[dict[str, Any]]
    selector_artifact_hash: str | None = None
    selector_artifact_generated_at: str | None = None
    asof_guard_passed: bool = True


_SEVERITY_RANK = {
    BlockerSeverity.DIAGNOSTIC.value: 0,
    BlockerSeverity.INFO.value: 1,
    BlockerSeverity.SOFT_BLOCK.value: 2,
    BlockerSeverity.HARD_BLOCK.value: 3,
    BlockerSeverity.EXECUTION_BLOCK.value: 4,
}

_STAGE_ORDER = {
    "selector": 10,
    "v1_setup_family_selection": 10,
    "lester_v1_start_gate": 15,
    "market_regime": 20,
    "risk_off_entry_pause": 20,
    "setup_maturity": 30,
    "open_price_entry_filter": 35,
    "buyday_entry_engine": 40,
    "portfolio_execution_gate": 50,
    "quote": 60,
    "simulator_eligibility": 70,
    "execution": 80,
    "execution_permissions": 90,
    "legacy_blocked_reason": 95,
}


def _severity_value(severity: str | BlockerSeverity) -> str:
    if isinstance(severity, BlockerSeverity):
        return severity.value
    return str(severity or BlockerSeverity.INFO.value)


def add_blocker(
    row_or_state: dict[str, Any] | CandidateAuditState,
    *,
    stage: str,
    reason: str,
    severity: str | BlockerSeverity,
    detail: dict[str, Any] | None = None,
) -> None:
    if isinstance(row_or_state, CandidateAuditState):
        insertion_index = len(row_or_state.blocker_stack)
    else:
        existing = row_or_state.get("blocker_stack") if isinstance(row_or_state, dict) else []
        insertion_index = len(existing) if isinstance(existing, list) else 0
    entry = asdict(
        BlockerEntry(
            stage=str(stage),
            reason=str(reason),
            severity=_severity_value(severity),
            detail=dict(detail or {}),
        )
    )
    entry["insertion_index"] = insertion_index
    if isinstance(row_or_state, CandidateAuditState):
        stack = row_or_state.blocker_stack
        stack.append(entry)
        row_or_state.primary_blocker = resolve_display_primary_blocker(stack)
        return
    stack = row_or_state.setdefault("blocker_stack", [])
    if not isinstance(stack, list):
        stack = []
    row_or_state["blocker_stack"] = stack
    stack.append(entry)
    apply_blocker_fields(row_or_state)


def resolve_primary_blocker(blocker_stack: list[dict[str, Any]] | None) -> str | None:
    return resolve_highest_severity_blocker(blocker_stack)


def _blocker_sort_key(item: tuple[int, dict[str, Any]]) -> tuple[int, int, int]:
    fallback_index, blocker = item
    stage = str(blocker.get("stage") or "")
    insertion_index = int(blocker.get("insertion_index", fallback_index))
    return (
        _SEVERITY_RANK.get(str(blocker.get("severity") or ""), 1),
        -_STAGE_ORDER.get(stage, 999),
        -insertion_index,
    )


def _blocker_reason(blocker: dict[str, Any] | None) -> str | None:
    if not blocker:
        return None
    reason = blocker.get("reason")
    return str(reason) if reason else None


def resolve_first_blocker(blocker_stack: list[dict[str, Any]] | None) -> str | None:
    if not blocker_stack:
        return None
    return _blocker_reason(blocker_stack[0])


def resolve_highest_severity_blocker(blocker_stack: list[dict[str, Any]] | None) -> str | None:
    if not blocker_stack:
        return None
    _idx, selected = max(list(enumerate(blocker_stack)), key=_blocker_sort_key)
    return _blocker_reason(selected)


def resolve_display_primary_blocker(blocker_stack: list[dict[str, Any]] | None) -> str | None:
    return resolve_highest_severity_blocker(blocker_stack)


def apply_blocker_fields(row: dict[str, Any]) -> None:
    stack = row.get("blocker_stack")
    if not isinstance(stack, list):
        stack = []
        row["blocker_stack"] = stack
    row["first_blocker"] = resolve_first_blocker(stack)
    row["highest_severity_blocker"] = resolve_highest_severity_blocker(stack)
    row["display_primary_blocker"] = resolve_display_primary_blocker(stack)
    row["primary_blocker"] = row["display_primary_blocker"]


def derive_action_type(row: dict[str, Any]) -> str:
    signal_state = str(row.get("signal_state") or "").upper()
    side = str(row.get("side") or row.get("intent_side") or "").upper()
    action = str(row.get("action") or row.get("grader_action") or "").upper()
    execution_tier = str(row.get("execution_tier") or "").lower()
    if signal_state == ActionType.EXIT.value or execution_tier == "exit":
        return ActionType.EXIT.value
    if side in {ActionType.SELL.value, ActionType.TRIM.value}:
        return ActionType.RISK_REDUCING.value
    if action in {ActionType.SELL.value, ActionType.TRIM.value}:
        return ActionType.RISK_REDUCING.value
    if signal_state == "DIAGNOSTIC_ONLY":
        return ActionType.DIAGNOSTIC.value
    if signal_state == ActionType.WATCH.value:
        return ActionType.WATCH.value
    if bool(row.get("followthrough_add_eligible") or row.get("add_allowed")):
        return ActionType.ADD.value
    if bool(row.get("initial_probe_eligible")) or signal_state == "ACTIONABLE_SMALL_TRADE":
        return ActionType.BUY.value
    return ActionType.WATCH.value


def is_risk_reducing_effect(
    *,
    pre_position_qty: float | int | None,
    intended_qty: float | int | None,
    side: str | None,
    price: float | int | None = None,
) -> bool:
    del price
    try:
        pre_qty = float(pre_position_qty or 0)
        qty = float(intended_qty or 0)
    except (TypeError, ValueError):
        return False
    if pre_qty <= 0 or qty <= 0:
        return False
    if str(side or "").upper() not in {ActionType.SELL.value, ActionType.TRIM.value, ActionType.EXIT.value}:
        return False
    post_qty = pre_qty - qty
    return 0 <= post_qty < pre_qty


def is_risk_reducing_action(row: dict[str, Any]) -> bool:
    return str(row.get("audit_action_type") or derive_action_type(row)).upper() in {
        ActionType.SELL.value,
        ActionType.TRIM.value,
        ActionType.EXIT.value,
        ActionType.RISK_REDUCING.value,
    }


def build_lester_v1_execution_permissions(
    env: dict[str, Any] | None = None,
    cfg: Any | None = None,
) -> dict[str, Any]:
    source = env if env is not None else os.environ

    def _flag(name: str, default: bool = False) -> bool:
        if cfg is not None and hasattr(cfg, name):
            return bool(getattr(cfg, name))
        value = source.get(name.upper()) if isinstance(source, dict) else None
        if value is None:
            return default
        return str(value).strip().lower() in {"1", "true", "yes", "on"}

    return asdict(
        ExecutionPermissions(
            trading_enabled=_flag("trading_enabled", False),
            account_mutation_enabled=_flag("account_mutation_enabled", False),
            schwab_order_endpoints_enabled=_flag("schwab_order_endpoints_enabled", False),
        )
    )


def require_lester_v1_permission(
    permissions: dict[str, Any] | None,
    permission_name: str,
    sink_name: str,
) -> None:
    if not isinstance(permissions, dict):
        raise AuditPermissionError(
            f"lester_v1 permission denied: missing permissions for {sink_name}.{permission_name}"
        )
    if permissions.get("lane") != "lester_v1":
        raise AuditPermissionError(
            f"lester_v1 permission denied: invalid lane for {sink_name}.{permission_name}"
        )
    if permissions.get("allow_broker_order_routing") is True:
        raise AuditPermissionError(
            "lester_v1 permission denied: broker order routing is forbidden"
        )
    if permissions.get("allow_real_account_mutation") is True:
        raise AuditPermissionError(
            "lester_v1 permission denied: real account mutation is forbidden"
        )
    if permissions.get(permission_name) is not True:
        raise AuditPermissionError(
            f"lester_v1 permission denied: {sink_name} requires {permission_name}"
        )


def compute_file_sha256(path: str | Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def assert_selector_artifact_asof_safe(
    *,
    decision_ts: datetime,
    artifact_generated_at: datetime | None,
    allow_replay_override: bool,
) -> None:
    if artifact_generated_at is None:
        raise ValueError("selector artifact missing generated_at")
    if artifact_generated_at.tzinfo is None and decision_ts.tzinfo is not None:
        artifact_generated_at = artifact_generated_at.replace(tzinfo=decision_ts.tzinfo)
    if decision_ts.tzinfo is None and artifact_generated_at.tzinfo is not None:
        decision_ts = decision_ts.replace(tzinfo=artifact_generated_at.tzinfo)
    if artifact_generated_at > decision_ts and not allow_replay_override:
        raise ValueError(
            f"future selector artifact: generated_at={artifact_generated_at}, "
            f"decision_ts={decision_ts}"
        )


def build_decision_context(
    *,
    decision_ts: datetime,
    selector_artifact_path: str | Path | None = None,
    selector_artifact_generated_at: str | None = None,
    quotes_asof: str | None = None,
    news_cutoff_ts: str | None = None,
    asof_guard_passed: bool = True,
    asof_guard_failure_reason: str | None = None,
    replay_override_enabled: bool = False,
    replay_override_reason: str | None = None,
) -> dict[str, Any]:
    path = Path(selector_artifact_path) if selector_artifact_path else None
    artifact_hash = compute_file_sha256(path) if path is not None and path.exists() else None
    return {
        "decision_date": decision_ts.date().isoformat(),
        "run_ts": decision_ts.isoformat(),
        "selector_artifact_path": str(path) if path is not None else None,
        "selector_artifact_hash": artifact_hash,
        "selector_artifact_generated_at": selector_artifact_generated_at,
        "quotes_asof": quotes_asof,
        "news_cutoff_ts": news_cutoff_ts,
        "asof_guard_passed": bool(asof_guard_passed),
        "asof_guard_failure_reason": asof_guard_failure_reason,
        "replay_override_enabled": bool(replay_override_enabled),
        "replay_override_reason": replay_override_reason,
    }


def stable_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, default=str, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def summarize_blockers(rows: list[dict[str, Any]]) -> dict[str, Any]:
    primary_counts: dict[str, int] = {}
    stack_counts: dict[str, int] = {}
    by_lane_action: dict[str, dict[str, Any]] = {}
    for row in rows:
        lane = str(row.get("paper_account_lane") or row.get("lane") or "unknown")
        action_type = str(row.get("audit_action_type") or "unknown")
        lane_key = f"{lane}:{action_type}"
        lane_action_counts = by_lane_action.setdefault(
            lane_key,
            {
                "lane": lane,
                "action_type": action_type,
                "primary_blocker_counts": {},
                "blocker_stack_counts": {},
                "row_count": 0,
            },
        )
        lane_action_counts["row_count"] += 1
        primary = row.get("primary_blocker") or row.get("blocked_reason")
        if primary:
            key = str(primary)
            primary_counts[key] = primary_counts.get(key, 0) + 1
            lane_primary = lane_action_counts["primary_blocker_counts"]
            lane_primary[key] = lane_primary.get(key, 0) + 1
        stack = row.get("blocker_stack")
        if not isinstance(stack, list):
            continue
        for blocker in stack:
            if not isinstance(blocker, dict):
                continue
            reason = blocker.get("reason")
            if reason:
                key = str(reason)
                stack_counts[key] = stack_counts.get(key, 0) + 1
                lane_stack = lane_action_counts["blocker_stack_counts"]
                lane_stack[key] = lane_stack.get(key, 0) + 1
    return {
        "primary_blocker_counts": dict(sorted(primary_counts.items())),
        "blocker_stack_counts": dict(sorted(stack_counts.items())),
        "by_lane_action_type": {
            key: {
                **value,
                "primary_blocker_counts": dict(sorted(value["primary_blocker_counts"].items())),
                "blocker_stack_counts": dict(sorted(value["blocker_stack_counts"].items())),
            }
            for key, value in sorted(by_lane_action.items())
        },
        "execution_block_count": sum(
            1
            for row in rows
            for blocker in (row.get("blocker_stack") if isinstance(row.get("blocker_stack"), list) else [])
            if isinstance(blocker, dict) and blocker.get("severity") == BlockerSeverity.EXECUTION_BLOCK.value
        ),
        "market_risk_block_count": stack_counts.get("risk_off_pause_adds", 0)
        + stack_counts.get("risk_off_pause", 0),
        "start_gate_block_count": stack_counts.get("start_gate_not_open", 0),
        "not_selected_watch_count": stack_counts.get("not_setup_family_account_selected", 0),
        "paper_trade_created_count": sum(1 for row in rows if row.get("paper_trade_created")),
        "broker_order_routed_count": sum(1 for row in rows if row.get("broker_order_routed")),
    }


def write_shadow_signal_ledger_row(row: dict[str, Any], out_path: Path) -> None:
    required = [
        "signal_id",
        "ticker",
        "paper_account_lane",
        "audit_action_type",
        "audit_final_action",
        "primary_blocker",
        "first_blocker",
        "highest_severity_blocker",
        "display_primary_blocker",
        "blocker_stack",
        "paper_trade_created",
        "broker_order_routed",
        "execution_permissions",
        "decision_context",
    ]
    missing = [key for key in required if key not in row]
    if missing:
        raise ValueError(f"signal ledger row missing required audit fields: {missing}")
    if row.get("broker_order_routed") is not False:
        raise AuditPermissionError("signal ledger row attempted to record broker_order_routed=true")
    require_lester_v1_permission(
        row.get("execution_permissions"),
        "allow_signal_ledger_write",
        "shadow_signal_ledger",
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    import json

    with out_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, default=str, sort_keys=True) + "\n")
