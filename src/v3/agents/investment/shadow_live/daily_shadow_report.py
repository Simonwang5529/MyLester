from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Any

REQUIRED_DAILY_REPORT_FIELDS = [
    "date",
    "trading_enabled",
    "schwab_order_endpoints_enabled",
    "account_mutation_enabled",
    "cadence",
    "observation_cadence_minutes",
    "trade_judgment_cadence_minutes",
    "quote_refresh_interval",
    "decision_refresh_interval",
    "signals_generated",
    "paper_trades_opened",
    "paper_trades_closed",
    "open_positions",
    "core_candidates",
    "extended_candidates",
    "extended_promotions",
    "coverage_rate",
    "missed_opportunity_rate",
    "blocked_stale_quote_count",
    "quote_age_distribution",
    "quote_freshness_audit",
    "blocked_reasons",
    "daily_bridge_check",
    "signal_ledger_completeness",
    "forward_outcome_tracking",
    "top3_allocation_policy",
    "top1_forward_pending_count",
    "top3_forward_pending_count",
    "top5_forward_pending_count",
    "rank1_forward_pending_count",
    "rank2_forward_pending_count",
    "rank3_forward_pending_count",
    "initial_probe_count",
    "followthrough_add_count",
    "add_allowed_count",
    "non_add_actionable_count",
    "add_allowed_forward_1d_pending",
    "add_allowed_forward_3d_pending",
    "realized_forward_1d_count",
    "pending_forward_3d_count",
    "daily_verdict",
    "session_phase",
    "after_hours_stale_quote_count",
]


def build_daily_shadow_report(
    *,
    run_timestamp: datetime,
    config: Any,
    signal_rows: list[dict[str, Any]],
    paper_trades: list[dict[str, Any]],
    open_positions: dict[str, Any],
    forward_outcomes: list[dict[str, Any]],
    bridge_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    timestamp = _utc(run_timestamp)
    blocked_reasons = Counter(
        str(row.get("blocked_reason"))
        for row in signal_rows
        if row.get("blocked_reason") and row.get("blocked_reason") != "after_hours_stale_quote"
    )
    quote_freshness_audit = _quote_freshness_audit(signal_rows, config=config)
    realized_1d = sum(1 for row in forward_outcomes if row.get("forward_1d_state") == "REALIZED")
    pending_3d = sum(
        1
        for row in forward_outcomes
        if str(row.get("forward_3d_state") or "").startswith("PENDING")
    )
    add_allowed_rows = [
        row for row in signal_rows if row.get("add_live_audit_bucket") == "ADD_ALLOWED"
    ]
    non_add_rows = [
        row for row in signal_rows if row.get("add_live_audit_bucket") == "NON_ADD_ACTIONABLE"
    ]
    report = {
        "date": timestamp.date().isoformat(),
        "run_id": timestamp.isoformat(),
        "trading_enabled": False,
        "schwab_order_endpoints_enabled": False,
        "account_mutation_enabled": False,
        "cadence": getattr(config, "cadence", "15m"),
        "observation_cadence_minutes": getattr(config, "timestamp_bucket_minutes", 3),
        "trade_judgment_cadence_minutes": getattr(config, "trade_judgment_bucket_minutes", 15),
        "quote_refresh_interval": getattr(config, "quote_refresh_interval", 60),
        "decision_refresh_interval": getattr(config, "decision_refresh_interval", 900),
        "initial_probe_rank_mode": getattr(config, "initial_probe_rank_mode", "first_cluster"),
        "cadence_warning": (
            "high_frequency_observation_mode"
            if getattr(config, "cadence", "15m") == "5m"
            else None
        ),
        "signals_generated": len(signal_rows),
        "paper_trades_opened": sum(1 for trade in paper_trades if trade.get("side") == "BUY"),
        "paper_trades_closed": sum(1 for trade in paper_trades if trade.get("side") == "SELL"),
        "paper_pnl": round(float(sum(float(trade.get("realized_pnl") or 0.0) for trade in paper_trades)), 6),
        "open_positions": len(open_positions),
        "core_candidates": sum(1 for row in signal_rows if row.get("universe_tier") == "CORE"),
        "extended_candidates": sum(1 for row in signal_rows if row.get("universe_tier") == "EXTENDED"),
        "extended_promotions": [
            str(row.get("ticker"))
            for row in signal_rows
            if row.get("universe_tier") == "EXTENDED" and row.get("promotion_candidate")
        ],
        "coverage_rate": _coverage_rate(signal_rows),
        "missed_opportunity_rate": _missed_opportunity_rate(signal_rows),
        "blocked_reasons": dict(blocked_reasons),
        "blocked_stale_quote_count": quote_freshness_audit["blocked_stale_quote_count"],
        "after_hours_stale_quote_count": quote_freshness_audit["after_hours_stale_quote_count"],
        "session_phase": _session_phase(signal_rows),
        "quote_age_distribution": quote_freshness_audit["quote_age_distribution"],
        "quote_freshness_audit": quote_freshness_audit,
        "daily_bridge_check": _daily_bridge_check(bridge_report),
        "signal_ledger_completeness": _signal_ledger_completeness(signal_rows),
        "forward_outcome_tracking": _forward_outcome_tracking(forward_outcomes),
        "top3_allocation_policy": "equal_weight",
        "top1_forward_pending_count": _count_bucket(signal_rows, "TOP1"),
        "top3_forward_pending_count": sum(
            1 for row in signal_rows if int(row.get("rank") or 999999) <= 3
        ),
        "top5_forward_pending_count": sum(
            1 for row in signal_rows if int(row.get("rank") or 999999) <= 5
        ),
        "rank1_forward_pending_count": _count_rank_bucket(signal_rows, "RANK1"),
        "rank2_forward_pending_count": _count_rank_bucket(signal_rows, "RANK2"),
        "rank3_forward_pending_count": _count_rank_bucket(signal_rows, "RANK3"),
        "initial_probe_count": sum(
            1
            for row in signal_rows
            if row.get("paper_trade_created") and row.get("execution_tier") == "initial_probe"
        ),
        "followthrough_add_count": sum(
            1
            for row in signal_rows
            if row.get("paper_trade_created") and row.get("execution_tier") in {"add_small", "add"}
        ),
        "add_allowed_count": len(add_allowed_rows),
        "non_add_actionable_count": len(non_add_rows),
        "add_allowed_forward_1d_pending": len(add_allowed_rows),
        "add_allowed_forward_3d_pending": len(add_allowed_rows),
        "realized_forward_1d_count": realized_1d,
        "pending_forward_3d_count": pending_3d,
        "slippage_estimate_bps": getattr(config, "slippage_bps", 10),
        "missed_signal_count": sum(
            1
            for row in signal_rows
            if row.get("blocked_reason") and row.get("blocked_reason") != "after_hours_stale_quote"
        ),
        "daily_verdict": _daily_verdict(signal_rows, paper_trades),
    }
    for field in REQUIRED_DAILY_REPORT_FIELDS:
        report.setdefault(field, 0 if field.endswith("_count") else None)
    return report


def refresh_daily_health_metrics(
    report: dict[str, Any],
    *,
    signal_rows: list[dict[str, Any]],
    forward_outcomes: list[dict[str, Any]],
    bridge_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    updated = dict(report)
    updated["daily_bridge_check"] = _daily_bridge_check(bridge_report)
    updated["signal_ledger_completeness"] = _signal_ledger_completeness(signal_rows)
    updated["forward_outcome_tracking"] = _forward_outcome_tracking(forward_outcomes)
    quote_freshness_audit = _quote_freshness_audit(signal_rows, config=None)
    updated["blocked_stale_quote_count"] = quote_freshness_audit["blocked_stale_quote_count"]
    updated["quote_age_distribution"] = quote_freshness_audit["quote_age_distribution"]
    updated["after_hours_stale_quote_count"] = quote_freshness_audit["after_hours_stale_quote_count"]
    updated["quote_freshness_audit"] = {
        **quote_freshness_audit,
        "max_quote_age_seconds": updated.get("quote_freshness_audit", {}).get(
            "max_quote_age_seconds",
            quote_freshness_audit["max_quote_age_seconds"],
        ),
    }
    return updated


def _daily_verdict(signal_rows: list[dict[str, Any]], paper_trades: list[dict[str, Any]]) -> str:
    if not signal_rows:
        return "SHADOW_BLOCKED"
    created = any(row.get("paper_trade_created") for row in signal_rows) or bool(paper_trades)
    blocked = any(
        reason
        for row in signal_rows
        if (reason := row.get("blocked_reason")) and reason != "after_hours_stale_quote"
    )
    if not created:
        return "SHADOW_BLOCKED"
    if blocked:
        return "SHADOW_OK_WITH_WARNINGS"
    return "SHADOW_OK"


def _session_phase(rows: list[dict[str, Any]]) -> str | None:
    for row in rows:
        phase = row.get("session_phase")
        if phase:
            return str(phase)
    return None


def _coverage_rate(rows: list[dict[str, Any]]) -> float:
    if not rows:
        return 0.0
    covered = sum(1 for row in rows if row.get("quote_time") and row.get("bid") is not None and row.get("ask") is not None)
    return round(covered / len(rows), 6)


def _missed_opportunity_rate(rows: list[dict[str, Any]]) -> float:
    if not rows:
        return 0.0
    missed = sum(1 for row in rows if row.get("blocked_reason") in {"missing_quote", "missing_bid_ask", "stale_quote"})
    return round(missed / len(rows), 6)


def _quote_freshness_audit(rows: list[dict[str, Any]], *, config: Any | None) -> dict[str, Any]:
    max_age = int(getattr(config, "max_quote_age_seconds", 120) or 120)
    ages = [_float_or_none(row.get("freshness_seconds")) for row in rows]
    distribution = {
        "0_30s": sum(1 for value in ages if value is not None and value <= 30),
        "31_60s": sum(1 for value in ages if value is not None and 30 < value <= 60),
        "61_120s": sum(1 for value in ages if value is not None and 60 < value <= 120),
        "over_120s": sum(1 for value in ages if value is not None and value > 120),
        "missing": sum(1 for value in ages if value is None),
    }
    blocked_stale = [row for row in rows if row.get("blocked_reason") == "stale_quote"]
    after_hours_stale = [row for row in rows if row.get("blocked_reason") == "after_hours_stale_quote"]
    return {
        "phase": "13F",
        "session_phase_aware": True,
        "max_quote_age_seconds": max_age,
        "blocked_stale_quote_count": len(blocked_stale),
        "after_hours_stale_quote_count": len(after_hours_stale),
        "quote_age_distribution": distribution,
        "quote_age_stats": _quote_age_stats([value for value in ages if value is not None]),
        "stale_quote_alpha_lost": _stale_quote_alpha_lost(blocked_stale),
        "what_if_30s": _quote_threshold_what_if(rows, threshold=30),
        "what_if_60s": _quote_threshold_what_if(rows, threshold=60),
        "what_if_120s": _quote_threshold_what_if(rows, threshold=120),
    }


def _quote_threshold_what_if(rows: list[dict[str, Any]], *, threshold: int) -> dict[str, Any]:
    stale_rows = [
        row
        for row in rows
        if (age := _float_or_none(row.get("freshness_seconds"))) is None or age > threshold
    ]
    tradable_stale = [
        row
        for row in stale_rows
        if row.get("bid") is not None
        and row.get("ask") is not None
        and row.get("quote_time")
        and row.get("market_session") in (None, "regular")
    ]
    return {
        "threshold_seconds": threshold,
        "additional_stale_count": len(stale_rows),
        "tradable_quote_stale_count": len(tradable_stale),
        "stale_quote_alpha_lost": _stale_quote_alpha_lost(stale_rows),
    }


def _quote_age_stats(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"min": None, "p50": None, "p90": None, "max": None}
    ordered = sorted(values)
    return {
        "min": round(ordered[0], 6),
        "p50": round(_percentile(ordered, 0.50), 6),
        "p90": round(_percentile(ordered, 0.90), 6),
        "max": round(ordered[-1], 6),
    }


def _percentile(values: list[float], percentile: float) -> float:
    if len(values) == 1:
        return values[0]
    idx = (len(values) - 1) * percentile
    lower = int(idx)
    upper = min(lower + 1, len(values) - 1)
    weight = idx - lower
    return values[lower] * (1 - weight) + values[upper] * weight


def _stale_quote_alpha_lost(rows: list[dict[str, Any]]) -> float | None:
    values = [
        value
        for row in rows
        for key in ("forward_3d_alpha", "forward_1d_alpha", "alpha_3d", "alpha_1d")
        if (value := _float_or_none(row.get(key))) is not None
    ]
    if not values:
        return None
    return round(sum(values), 6)


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except Exception:
        return None


def _count_bucket(rows: list[dict[str, Any]], bucket: str) -> int:
    return sum(1 for row in rows if row.get("diagnostic_bucket") == bucket)


def _count_rank_bucket(rows: list[dict[str, Any]], bucket: str) -> int:
    return sum(1 for row in rows if row.get("rank_bucket") == bucket)


def _daily_bridge_check(bridge_report: dict[str, Any] | None) -> dict[str, Any]:
    if not bridge_report:
        return {
            "status": "NOT_RUN",
            "final_verdict": None,
            "actionable_overlap": None,
            "top3_overlap": None,
            "protocol_assignment_mismatch_count": None,
            "missing_execution_payload_count": None,
        }
    protocol_assignment = bridge_report.get("protocol_assignment") or {}
    payload = bridge_report.get("execution_payload_completeness") or {}
    actionable = bridge_report.get("actionable_overlap") or {}
    top3 = bridge_report.get("top3_overlap") or {}
    final_verdict = bridge_report.get("final_verdict")
    return {
        "status": "PASS" if final_verdict == "BRIDGE_EQUIVALENCE_PASS" else "FAIL",
        "final_verdict": final_verdict,
        "actionable_overlap": actionable.get("jaccard"),
        "top3_overlap": top3.get("jaccard"),
        "protocol_assignment_mismatch_count": protocol_assignment.get("mismatch_count"),
        "missing_execution_payload_count": payload.get("missing_count"),
    }


def _signal_ledger_completeness(signal_rows: list[dict[str, Any]]) -> dict[str, Any]:
    required = ["timestamp", "ticker", "signal_state", "rank", "bid", "ask", "quote_time", "freshness_seconds"]
    row_count = len(signal_rows)
    complete = 0
    missing_cells = 0
    for row in signal_rows:
        missing = [field for field in required if row.get(field) in (None, "")]
        if not missing:
            complete += 1
        missing_cells += len(missing)
    return {
        "status": "PASS" if row_count > 0 and complete == row_count else ("NO_ROWS" if row_count == 0 else "FAIL"),
        "row_count": row_count,
        "complete_row_count": complete,
        "missing_cell_count": missing_cells,
        "completeness_rate": round(complete / row_count, 6) if row_count else 0.0,
        "required_fields": required,
    }


def _forward_outcome_tracking(forward_outcomes: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(forward_outcomes)
    one_day = _forward_horizon_tracking(forward_outcomes, "forward_1d_state")
    three_day = _forward_horizon_tracking(forward_outcomes, "forward_3d_state")
    return {
        "status": "PASS" if total > 0 and one_day["missing_count"] == 0 and three_day["missing_count"] == 0 else ("NO_TRADES" if total == 0 else "FAIL"),
        "tracked_trade_count": total,
        "forward_1d": one_day,
        "forward_3d": three_day,
    }


def _forward_horizon_tracking(rows: list[dict[str, Any]], state_key: str) -> dict[str, Any]:
    states = Counter(str(row.get(state_key) or "MISSING") for row in rows)
    total = len(rows)
    missing_count = states.get("MISSING", 0) + states.get("MISSING_PRICE_HISTORY", 0)
    return {
        "realized_count": states.get("REALIZED", 0),
        "pending_count": sum(count for state, count in states.items() if state.startswith("PENDING")),
        "missing_count": missing_count,
        "blocked_no_fill_count": states.get("BLOCKED_NO_FILL", 0),
        "tracking_rate": round((total - missing_count) / total, 6) if total else 0.0,
        "states": dict(states),
    }


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
