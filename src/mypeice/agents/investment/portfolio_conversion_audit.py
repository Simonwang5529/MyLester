from __future__ import annotations

from collections import Counter
from statistics import mean, median
from typing import Any


def build_execution_rejection_audit(report: dict[str, Any]) -> dict[str, Any]:
    scorecards = list(report.get("scorecard_rows") or [])
    funnel = build_signal_flow_audit(report)
    executed_candidates = int(funnel.get("executed_candidates") or 0)
    passed_sizing = int(funnel.get("passed_sizing") or 0)
    rejected_total = max(0, passed_sizing - executed_candidates)

    invalid_entry = sum(
        1
        for row in scorecards
        if str(row.get("entry_state") or "").upper() == "INVALID"
        and str(row.get("decision") or "").lower() in {"watch", "avoid"}
    )
    validate_first = sum(1 for row in scorecards if str(row.get("decision") or "").lower() == "watch")
    event_gate = sum(
        1
        for row in scorecards
        if str(row.get("event_gate") or "").lower() == "validate_first"
        and str(row.get("decision") or "").lower() == "avoid"
    )
    overnight = sum(
        1
        for row in scorecards
        if "overnight" in str(row.get("ranking_notes") or "").lower()
        or "overnight" in str(row.get("decision_reason") or "").lower()
    )
    deployment_limit = max(0, rejected_total - invalid_entry - validate_first - event_gate - overnight)
    return {
        "execution_rejected_total": rejected_total,
        "execution_rejected": {
            "invalid_entry": invalid_entry,
            "validate_first": validate_first,
            "overnight": overnight,
            "event_gate": event_gate,
            "deployment_limit": deployment_limit,
        },
        "execution_rejected_residual": max(
            0,
            rejected_total - invalid_entry - validate_first - event_gate - overnight - deployment_limit,
        ),
    }


def build_deployment_funnel(report: dict[str, Any]) -> dict[str, Any]:
    return build_signal_flow_audit(report)


def build_signal_flow_audit(report: dict[str, Any]) -> dict[str, Any]:
    scorecards = list(report.get("scorecard_rows") or [])
    trades = list(report.get("trades") or [])
    deployed_keys = {
        (
            _normalize_key(row.get("entry_date") or row.get("date")),
            _normalize_key(row.get("ticker")),
        )
        for row in trades
        if _normalize_key(row.get("ticker"))
    }

    stage_rules = {
        "regime": "entry_state != INVALID",
        "rotation": "capital_flow.theme_rotation_score >= 60 and capital_flow.verdict not in {distribution,outflow}",
        "thesis": "numeric thesis_score present in the candidate row",
        "experience": "experience shadow score present in the candidate row",
        "memory": "failure_memory score present in the candidate row",
        "sizing": "opportunity_grade.target_position_pct > 0",
        "executed": "matched deployment row",
    }

    reasons: dict[str, Counter[str]] = {stage: Counter() for stage in stage_rules}
    candidate_generated = len(scorecards)
    after_regime = after_rotation = after_thesis = after_experience = after_failure_memory = after_sizing = 0
    executed = 0

    for row in scorecards:
        if not _passes_regime(row):
            reasons["regime"][_regime_reason(row)] += 1
            continue
        after_regime += 1

        if not _passes_rotation(row):
            reasons["rotation"][_rotation_reason(row)] += 1
            continue
        after_rotation += 1

        if not _has_thesis_wire(row):
            reasons["thesis"][_thesis_reason(row)] += 1
            continue
        after_thesis += 1

        if not _has_experience_wire(row):
            reasons["experience"][_experience_reason(row)] += 1
            continue
        after_experience += 1

        if not _passes_memory(row):
            reasons["memory"][_memory_reason(row)] += 1
            continue
        after_failure_memory += 1

        if not _passes_sizing(row):
            reasons["sizing"][_sizing_reason(row)] += 1
            continue
        after_sizing += 1

        key = (_normalize_key(row.get("date")), _normalize_key(row.get("ticker")))
        if key in deployed_keys:
            executed += 1
        else:
            reasons["executed"]["no_matching_deployment_row"] += 1

    audit = {
        "candidate_generated": candidate_generated,
        "after_regime": after_regime,
        "after_rotation": after_rotation,
        "after_thesis": after_thesis,
        "after_experience": after_experience,
        "after_failure_memory": after_failure_memory,
        "after_sizing": after_sizing,
        "executed": len(trades),
        "executed_candidates": executed,
        "dropoff": {
            "regime": candidate_generated - after_regime,
            "rotation": after_regime - after_rotation,
            "thesis": after_rotation - after_thesis,
            "experience": after_thesis - after_experience,
            "failure_memory": after_experience - after_failure_memory,
            "sizing": after_failure_memory - after_sizing,
            "execution": after_sizing - executed,
        },
        "rates": {
            "regime": _rate(after_regime, candidate_generated),
            "rotation": _rate(after_rotation, after_regime),
            "thesis": _rate(after_thesis, after_rotation),
            "experience": _rate(after_experience, after_thesis),
            "failure_memory": _rate(after_failure_memory, after_experience),
            "sizing": _rate(after_sizing, after_failure_memory),
            "execution": _rate(executed, after_sizing),
        },
        "stage_rules": stage_rules,
        "top_drop_reasons": {
            stage: [{"reason": reason, "count": count} for reason, count in counter.most_common(5)]
            for stage, counter in reasons.items()
        },
    }
    audit["candidates_ranked"] = candidate_generated
    audit["passed_regime"] = after_regime
    audit["passed_rotation"] = after_rotation
    audit["passed_flow"] = after_rotation
    audit["passed_thesis"] = after_thesis
    audit["passed_memory"] = after_failure_memory
    audit["passed_failure_memory"] = after_failure_memory
    audit["passed_sizing"] = after_sizing
    return audit


def build_portfolio_participation(report: dict[str, Any]) -> dict[str, Any]:
    curve = list(report.get("portfolio_curve") or [])
    if not curve:
        return {
            "avg_cash_pct": None,
            "avg_deployed_pct": None,
            "days_fully_invested": 0,
            "days_under_25pct_invested": 0,
            "days_under_10pct_invested": 0,
            "days_over_50pct_invested": 0,
            "avg_position_count": None,
            "max_position_count": None,
            "median_cash_pct": None,
            "median_deployed_pct": None,
        }

    cash_pcts: list[float] = []
    deployed_pcts: list[float] = []
    position_counts: list[float] = []
    for row in curve:
        net_liquidation = _safe_float(row.get("net_liquidation"))
        if net_liquidation is None or net_liquidation <= 0:
            continue
        cash = _safe_float(row.get("cash")) or 0.0
        positions_value = _safe_float(row.get("positions_value")) or 0.0
        cash_pct = max(0.0, min(1.0, cash / net_liquidation))
        deployed_pct = max(0.0, min(1.0, positions_value / net_liquidation))
        cash_pcts.append(cash_pct)
        deployed_pcts.append(deployed_pct)
        position_counts.append(_safe_float(row.get("position_count")) or 0.0)

    return {
        "avg_cash_pct": round(mean(cash_pcts), 6) if cash_pcts else None,
        "avg_deployed_pct": round(mean(deployed_pcts), 6) if deployed_pcts else None,
        "days_fully_invested": sum(1 for pct in deployed_pcts if pct >= 0.99),
        "days_under_25pct_invested": sum(1 for pct in deployed_pcts if pct < 0.25),
        "days_under_10pct_invested": sum(1 for pct in deployed_pcts if pct < 0.10),
        "days_over_50pct_invested": sum(1 for pct in deployed_pcts if pct > 0.50),
        "avg_position_count": round(mean(position_counts), 3) if position_counts else None,
        "max_position_count": int(max(position_counts)) if position_counts else None,
        "median_cash_pct": round(median(cash_pcts), 6) if cash_pcts else None,
        "median_deployed_pct": round(median(deployed_pcts), 6) if deployed_pcts else None,
        "peak_cash_pct": round(max(cash_pcts), 6) if cash_pcts else None,
        "peak_deployed_pct": round(max(deployed_pcts), 6) if deployed_pcts else None,
    }


def build_sizing_comparison(
    *,
    fixed_report: dict[str, Any],
    confidence_report: dict[str, Any],
    fixed_benchmark_comparison: dict[str, Any] | None = None,
    confidence_benchmark_comparison: dict[str, Any] | None = None,
    label: str = "deployment_rank_cap_proxy",
) -> dict[str, Any]:
    fixed_port = (fixed_report.get("layer_metrics") or {}).get("portfolio") or {}
    confidence_port = (confidence_report.get("layer_metrics") or {}).get("portfolio") or {}
    fixed_bench = (fixed_benchmark_comparison or {}).get("benchmarks") or {}
    confidence_bench = (confidence_benchmark_comparison or {}).get("benchmarks") or {}

    fixed_qqq = _safe_float((fixed_bench.get("QQQ") or {}).get("alpha_pct"))
    confidence_qqq = _safe_float((confidence_bench.get("QQQ") or {}).get("alpha_pct"))
    fixed_spy = _safe_float((fixed_bench.get("SPY") or {}).get("alpha_pct"))
    confidence_spy = _safe_float((confidence_bench.get("SPY") or {}).get("alpha_pct"))

    fixed_return = _safe_float(fixed_port.get("total_return"))
    confidence_return = _safe_float(confidence_port.get("total_return"))
    fixed_sharpe = _safe_float(fixed_port.get("sharpe_daily"))
    confidence_sharpe = _safe_float(confidence_port.get("sharpe_daily"))
    fixed_sortino = _safe_float(fixed_port.get("sortino_daily"))
    confidence_sortino = _safe_float(confidence_port.get("sortino_daily"))
    fixed_dd = _safe_float(fixed_port.get("max_drawdown"))
    confidence_dd = _safe_float(confidence_port.get("max_drawdown"))

    fixed_avg_deployed = _deployed_fraction(fixed_report)
    confidence_avg_deployed = _deployed_fraction(confidence_report)
    fixed_alpha_per_dollar = _alpha_per_dollar(fixed_qqq, fixed_avg_deployed)
    confidence_alpha_per_dollar = _alpha_per_dollar(confidence_qqq, confidence_avg_deployed)

    return {
        "comparison_mode": label,
        "fixed": {
            "return": fixed_return,
            "qqq_alpha": fixed_qqq,
            "spy_alpha": fixed_spy,
            "sharpe": fixed_sharpe,
            "sortino": fixed_sortino,
            "max_dd": fixed_dd,
            "alpha_per_dollar": fixed_alpha_per_dollar,
            "avg_deployed_pct": fixed_avg_deployed,
        },
        "confidence": {
            "return": confidence_return,
            "qqq_alpha": confidence_qqq,
            "spy_alpha": confidence_spy,
            "sharpe": confidence_sharpe,
            "sortino": confidence_sortino,
            "max_dd": confidence_dd,
            "alpha_per_dollar": confidence_alpha_per_dollar,
            "avg_deployed_pct": confidence_avg_deployed,
        },
        "delta": {
            "return": _delta(confidence_return, fixed_return),
            "qqq_alpha": _delta(confidence_qqq, fixed_qqq),
            "spy_alpha": _delta(confidence_spy, fixed_spy),
            "sharpe": _delta(confidence_sharpe, fixed_sharpe),
            "sortino": _delta(confidence_sortino, fixed_sortino),
            "max_dd": _delta(confidence_dd, fixed_dd),
            "alpha_per_dollar": _delta(confidence_alpha_per_dollar, fixed_alpha_per_dollar),
            "avg_deployed_pct": _delta(confidence_avg_deployed, fixed_avg_deployed),
        },
    }


def _passes_regime(row: dict[str, Any]) -> bool:
    return str(row.get("entry_state") or "").upper() != "INVALID"


def _passes_rotation(row: dict[str, Any]) -> bool:
    capital_flow = row.get("agent_replay", {}).get("capital_flow") or {}
    score = _safe_float(capital_flow.get("theme_rotation_score"))
    verdict = str(capital_flow.get("verdict") or "").lower()
    if verdict in {"distribution", "outflow"}:
        return False
    return score is not None and score >= 60.0


def _has_thesis_wire(row: dict[str, Any]) -> bool:
    return _row_score(row, ("thesis_score",)) is not None


def _has_experience_wire(row: dict[str, Any]) -> bool:
    return _row_score(row, ("active_ranking_score_replay_shadow",)) is not None or bool(
        ((row.get("agent_replay") or {}).get("experience_replay_probe") or row.get("experience_replay_probe"))
    )


def _passes_flow(row: dict[str, Any]) -> bool:
    return str(row.get("flow_gate") or "").lower() not in {"blocked", "event_rejected_by_price"}


def _passes_memory(row: dict[str, Any]) -> bool:
    return (
        _row_score(row, ("failure_memory_score", "survivor_score", "failure_score")) is not None
        or bool((row.get("agent_replay") or {}).get("failure_memory_gate") or row.get("failure_memory_gate"))
    )


def _passes_sizing(row: dict[str, Any]) -> bool:
    grade = row.get("agent_replay", {}).get("opportunity_grade") or {}
    return (_safe_float(grade.get("target_position_pct")) or 0.0) > 0.0


def _rate(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator, 6)


def _regime_reason(row: dict[str, Any]) -> str:
    return f"entry_state_{str(row.get('entry_state') or 'unknown').lower()}"


def _rotation_reason(row: dict[str, Any]) -> str:
    capital_flow = row.get("agent_replay", {}).get("capital_flow") or {}
    verdict = str(capital_flow.get("verdict") or "unknown").lower()
    score = _safe_float(capital_flow.get("theme_rotation_score"))
    return f"{verdict}:{int(score or 0)}"


def _flow_reason(row: dict[str, Any]) -> str:
    return str(row.get("flow_gate") or "unknown").lower()


def _memory_reason(row: dict[str, Any]) -> str:
    failure_memory = _row_score(row, ("failure_memory_score", "survivor_score", "failure_score"))
    if failure_memory is None:
        return "no_failure_memory_score_wired"
    return f"failure_memory_score_{failure_memory:.1f}"


def _sizing_reason(row: dict[str, Any]) -> str:
    grade = row.get("agent_replay", {}).get("opportunity_grade") or {}
    pct = _safe_float(grade.get("target_position_pct")) or 0.0
    return f"target_position_pct_{pct:.3f}"


def _thesis_reason(row: dict[str, Any]) -> str:
    thesis = _row_score(row, ("thesis_score",))
    if thesis is None:
        return "no_thesis_score_wired"
    return f"thesis_score_{thesis:.1f}"


def _experience_reason(row: dict[str, Any]) -> str:
    score = _row_score(row, ("active_ranking_score_replay_shadow",))
    if score is None:
        return "no_experience_shadow_wired"
    return f"experience_shadow_{score:.1f}"


def _safe_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _normalize_key(value: Any) -> str:
    return str(value or "").strip().upper()


def _row_score(row: dict[str, Any], fields: tuple[str, ...]) -> float | None:
    for field in fields:
        value = row.get(field)
        parsed = _safe_float(value)
        if parsed is not None:
            return parsed
        agent = row.get("agent_replay") if isinstance(row.get("agent_replay"), dict) else {}
        if field in agent:
            parsed = _safe_float(agent.get(field))
            if parsed is not None:
                return parsed
        for nested_key in ("opportunity_grade", "entry_state_machine"):
            nested = agent.get(nested_key) if isinstance(agent.get(nested_key), dict) else {}
            if field in nested:
                parsed = _safe_float(nested.get(field))
                if parsed is not None:
                    return parsed
    return None


def _deployed_fraction(report: dict[str, Any]) -> float | None:
    curve = list(report.get("portfolio_curve") or [])
    deployed: list[float] = []
    for row in curve:
        net_liquidation = _safe_float(row.get("net_liquidation"))
        positions_value = _safe_float(row.get("positions_value"))
        if net_liquidation is None or net_liquidation <= 0 or positions_value is None:
            continue
        deployed.append(max(0.0, min(1.0, positions_value / net_liquidation)))
    if not deployed:
        return None
    return round(mean(deployed), 6)


def _alpha_per_dollar(alpha_pct: float | None, deployed_pct: float | None) -> float | None:
    if alpha_pct is None or deployed_pct is None or deployed_pct <= 0:
        return None
    return round(alpha_pct / deployed_pct, 6)


def _delta(new: float | None, old: float | None) -> float | None:
    if new is None or old is None:
        return None
    return round(new - old, 6)
