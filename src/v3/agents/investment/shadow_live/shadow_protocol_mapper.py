from __future__ import annotations

from dataclasses import dataclass
from typing import Any

_EXECUTABLE_SESSIONS = {"regular_intraday"}


@dataclass(frozen=True)
class ShadowProtocolMapping:
    grader_action: str
    shadow_signal_state: str
    shadow_protocol_name: str
    mapping_rule: str
    mapping_block_reason: str | None
    execution_tier: str
    probe_allowed: bool


def map_grader_action_to_shadow_protocol(
    *,
    grader_action: str | None,
    grade: str | None,
    entry_state: str | None,
    session_state: str | None,
    stop_price: Any,
    entry_price: Any,
    liquidity_score: float | None,
    rank_overall: int | None,
    probe_rank_limit: int = 5,
) -> ShadowProtocolMapping:
    action = str(grader_action or "watch").strip().lower()
    entry_state_text = str(entry_state or "").strip().lower()
    session_state_text = str(session_state or "").strip().lower()
    rank = int(rank_overall or 999999)
    stop_exists = stop_price is not None
    entry_exists = entry_price is not None
    session_executable = session_state_text in _EXECUTABLE_SESSIONS
    entry_state_valid = entry_state_text != "invalid"
    rank_allowed = rank <= int(probe_rank_limit)
    liquidity_ok = liquidity_score is None or float(liquidity_score) >= 0.0
    # liquidity is surfaced for debugging / future policy hooks, but the explicit
    # guard requested by the user is the hard gate below.
    _ = liquidity_ok

    if action == "deploy":
        return ShadowProtocolMapping(
            grader_action="deploy",
            shadow_signal_state="ACTIONABLE_SMALL_TRADE",
            shadow_protocol_name="risky_bucket_followthrough_protocol",
            mapping_rule="deploy_to_actionable_small_trade",
            mapping_block_reason=None,
            execution_tier="deploy",
            probe_allowed=False,
        )

    if action == "probe":
        block_reason = _probe_block_reason(
            stop_exists=stop_exists,
            entry_exists=entry_exists,
            session_executable=session_executable,
            entry_state_valid=entry_state_valid,
            rank_allowed=rank_allowed,
        )
        if block_reason is None:
            return ShadowProtocolMapping(
                grader_action="probe",
                shadow_signal_state="ACTIONABLE_SMALL_TRADE",
                shadow_protocol_name="risky_bucket_followthrough_protocol",
                mapping_rule="probe_to_actionable_small_trade",
                mapping_block_reason=None,
                execution_tier="probe",
                probe_allowed=True,
            )
        return ShadowProtocolMapping(
            grader_action="probe",
            shadow_signal_state="WATCH",
            shadow_protocol_name="diagnostic_only",
            mapping_rule="probe_blocked_to_watch",
            mapping_block_reason=block_reason,
            execution_tier="probe",
            probe_allowed=False,
        )

    return ShadowProtocolMapping(
        grader_action="watch",
        shadow_signal_state="WATCH",
        shadow_protocol_name="diagnostic_only",
        mapping_rule="watch_to_diagnostic_only",
        mapping_block_reason=None,
        execution_tier="watch",
        probe_allowed=False,
    )


def _probe_block_reason(
    *,
    stop_exists: bool,
    entry_exists: bool,
    session_executable: bool,
    entry_state_valid: bool,
    rank_allowed: bool,
) -> str | None:
    if not stop_exists or not entry_exists:
        return "missing_stop_or_entry_price"
    if not session_executable:
        return "non_executable_session_state"
    if not entry_state_valid:
        return "invalid_entry_state"
    if not rank_allowed:
        return "rank_over_probe_limit"
    return None
