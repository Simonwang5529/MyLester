from __future__ import annotations

from collections import Counter
from typing import Any


def summarize_pp_conditioned_challenger(
    exit_reviews: list[dict[str, Any]] | None,
    *,
    execution_mode: str = "off",
    max_examples: int = 8,
) -> dict[str, Any]:
    """Summarize observation-only profit-protection conditioned exit evidence.

    Reports coverage, active/inactive counts, defer-vs-trim verdicts, and divergence
    examples (return-space giveback wording) for replay/audit surfaces.
    """
    reviews = [row for row in (exit_reviews or []) if isinstance(row, dict)]
    pp_reviews = [
        row for row in reviews
        if isinstance(row.get("evidence"), dict)
        and row["evidence"].get("pp_conditioned_enabled") is True
    ]
    active_reviews = [
        row for row in pp_reviews
        if row["evidence"].get("pp_conditioned_active") is True
    ]
    exit_if_counts = Counter(
        str(row["evidence"].get("exit_if_pp_conditioned"))
        for row in pp_reviews
        if row["evidence"].get("exit_if_pp_conditioned") is not None
    )
    divergence_rows = [
        row for row in pp_reviews
        if row["evidence"].get("pp_conditioned_divergence") is True
    ]
    divergence_direction = Counter(_pp_conditioned_direction(row) for row in divergence_rows)
    profile = _summary_profile(pp_reviews)
    runner_confirmed_reviews = [
        row for row in active_reviews
        if row["evidence"].get("pp_runner_confirmed") is True
    ]
    runner_rejected_reviews = [
        row for row in active_reviews
        if row["evidence"].get("pp_runner_confirmed") is False
    ]
    hold_gate_actions = Counter(
        str(row["evidence"].get("hold_gate_action"))
        for row in active_reviews
        if row["evidence"].get("hold_gate_action") is not None
    )
    hold_gate_no_buy_reasons = Counter(
        str(row["evidence"].get("hold_gate_no_buy_reason"))
        for row in active_reviews
        if row["evidence"].get("hold_gate_no_buy_reason") is not None
    )
    return {
        "profile": profile,
        "execution_mode": execution_mode,
        "observation_only": True,
        "enabled": bool(pp_reviews),
        "total_exit_reviews": len(reviews),
        "reviews_with_pp_conditioned": len(pp_reviews),
        "active_reviews": len(active_reviews),
        "inactive_reviews": len([
            row for row in pp_reviews
            if row["evidence"].get("pp_conditioned_active") is False
        ]),
        "exit_if_counts": dict(sorted(exit_if_counts.items())),
        "runner_confirmed_reviews": len(runner_confirmed_reviews),
        "runner_rejected_reviews": len(runner_rejected_reviews),
        "hold_gate_action_counts": dict(sorted(hold_gate_actions.items())),
        "hold_gate_no_buy_reason_counts": dict(sorted(hold_gate_no_buy_reasons.items())),
        "defer_trim_count": int(exit_if_counts.get("defer_trim", 0)),
        "divergence_count": len(divergence_rows),
        "divergence_by_direction": dict(sorted(divergence_direction.items())),
        "examples": [_pp_conditioned_example(row) for row in divergence_rows[:max_examples]],
        "recommendation": "observe_only",
        "conclusion_scope": (
            "Reports divergence count and direction only; does not prove return improvement "
            "or change execution."
        ),
    }


def _summary_profile(rows: list[dict[str, Any]]) -> str:
    profiles = {
        str(row["evidence"].get("pp_conditioned_profile"))
        for row in rows
        if row["evidence"].get("pp_conditioned_profile")
    }
    if len(profiles) == 1:
        return next(iter(profiles))
    if profiles:
        return "mixed_pp_conditioned_profiles"
    return "profit_protection_conditioned_v1"


def _pp_conditioned_direction(row: dict[str, Any]) -> str:
    original = _original_decision(row)
    challenger = str((row.get("evidence") or {}).get("exit_if_pp_conditioned") or "none")
    return f"original_{original}_pp_{challenger}"


def _original_decision(row: dict[str, Any]) -> str:
    decision = str(row.get("decision") or "hold")
    trigger = str(row.get("trigger") or "")
    return "hold" if decision == "hold" or trigger == "no_exit" else decision


def _pp_conditioned_example(row: dict[str, Any]) -> dict[str, Any]:
    evidence = row.get("evidence") if isinstance(row.get("evidence"), dict) else {}
    return {
        "ticker": str(row.get("ticker") or "").upper(),
        "original_decision": _original_decision(row),
        "original_trigger": row.get("trigger"),
        "exit_if_pp_conditioned": evidence.get("exit_if_pp_conditioned"),
        "runner_confirmed": evidence.get("pp_runner_confirmed"),
        "runner_confirmation_source": evidence.get("pp_runner_confirmation_source"),
        "runner_confirmation_reasons": evidence.get("pp_runner_confirmation_reasons"),
        "hold_gate_action": evidence.get("hold_gate_action"),
        "hold_gate_no_buy_reason": evidence.get("hold_gate_no_buy_reason"),
        "hold_gate_reasons": evidence.get("hold_gate_reasons"),
        "return_giveback_pct": evidence.get("pp_conditioned_return_giveback_pct"),
        "giveback_pct": evidence.get("pp_conditioned_giveback_pct"),
        "activation_return": evidence.get("pp_conditioned_activation_return"),
        "current_return": evidence.get("current_return") or row.get("current_return"),
        "peak_return": evidence.get("peak_return"),
        "current_price": evidence.get("current_price") or row.get("current_price"),
        "peak_price": evidence.get("peak_price"),
        "price_path_points": row.get("price_path_points"),
    }
