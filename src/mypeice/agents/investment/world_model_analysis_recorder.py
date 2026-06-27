"""Persist dashboard analysis outputs into the world-model store.

This recorder does not make new investment decisions. It takes the decisions
already produced by weekly_plan / broker_sync_analysis and stores a structured
memory snapshot so later runs can reason from prior judgments.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.world_model_store import WorldModelStore


class WorldModelAnalysisRecorder:
    def __init__(self, wm_store: WorldModelStore) -> None:
        self._store = wm_store

    def record_weekly_plan(
        self,
        plan: dict[str, Any],
        *,
        entry_timing: dict[str, Any] | None = None,
        source: str = "weekly_plan",
    ) -> dict[str, Any]:
        """Record important ticker-level analysis rows from a weekly plan."""
        as_of = _as_of_from_plan(plan)
        saved: list[str] = []
        errors: list[dict[str, str]] = []
        seen: set[str] = set()

        for row in plan.get("core_book_review", []) or []:
            ticker = _ticker(row)
            if not ticker:
                continue
            seen.add(ticker)
            self._save(
                saved=saved,
                errors=errors,
                ticker=ticker,
                as_of=as_of,
                stage=_stage_from_core(row),
                confidence=_confidence_from_core(row),
                decision=str(row.get("decision") or "hold_watch"),
                dominant_drivers=_core_drivers(row),
                probes={
                    "source": source,
                    "analysis_type": "core_book_review",
                    "decision_basis": row.get("decision_basis"),
                    "invalidators": row.get("invalidators") or [],
                    "short_term_trend": row.get("short_term_trend") or {},
                    "core_suitability": row.get("core_suitability"),
                    "pnl_pct": row.get("pnl_pct"),
                    "current_weight": row.get("current_weight"),
                    "world_model_context": row.get("world_model_context") or {},
                },
                holding_horizon="long_term",
                portfolio_role="core",
            )

        active_plan = plan.get("active_profit_plan", {}) or {}
        for row in active_plan.get("opportunities", []) or []:
            ticker = _ticker(row)
            if not ticker:
                continue
            seen.add(ticker)
            self._save(
                saved=saved,
                errors=errors,
                ticker=ticker,
                as_of=as_of,
                stage=_stage_from_active(row),
                confidence=_confidence_from_active(row),
                decision=str(row.get("decision") or "watch_cash"),
                dominant_drivers=_active_drivers(row),
                probes={
                    "source": source,
                    "analysis_type": "active_profit_opportunity",
                    "decision_basis": row.get("decision_basis"),
                    "why_this_week": row.get("why_this_week"),
                    "money_type": row.get("money_type"),
                    "invalidators": row.get("invalidators") or [],
                    "exit_condition": row.get("exit_condition"),
                    "short_term_trend": row.get("short_term_trend") or {},
                    "profit_quality_score": row.get("profit_quality_score"),
                    "evidence_profile": row.get("evidence_profile") or {},
                    "capital_flow": row.get("capital_flow") or {},
                    "market_interpretation": row.get("market_interpretation") or {},
                    "active_capital_status": row.get("active_capital_status"),
                    "active_ranking_score": row.get("active_ranking_score"),
                    "session_mode": row.get("session_mode"),
                    "session_verdict": row.get("session_verdict"),
                    "allowed_action_now": row.get("allowed_action_now"),
                    "next_execution_window": row.get("next_execution_window"),
                    "probe_amount": row.get("probe_amount"),
                    "max_active_amount": row.get("max_active_amount"),
                    "must_not_deploy_reason": row.get("must_not_deploy_reason"),
                    "world_model_context": row.get("world_model_context") or {},
                },
                holding_horizon="short_term",
                portfolio_role="active_profit",
            )

        # Entry timing often contains important held-position judgments that are
        # not in active opportunities. Record only tickers not already covered.
        timing_rows = entry_timing or plan.get("entry_timing_verdicts") or {}
        if isinstance(timing_rows, list):
            timing_iter = [
                (str(row.get("ticker") or "").upper(), row)
                for row in timing_rows
                if isinstance(row, dict)
            ]
        elif isinstance(timing_rows, dict):
            timing_iter = list(timing_rows.items())
        else:
            timing_iter = []
        if timing_iter:
            for ticker, verdict in timing_iter:
                symbol = str(ticker or "").upper().strip()
                if not symbol or symbol in seen or not isinstance(verdict, dict):
                    continue
                self._save(
                    saved=saved,
                    errors=errors,
                    ticker=symbol,
                    as_of=as_of,
                    stage=_stage_from_entry_timing(verdict),
                    confidence=_confidence_from_entry_timing(verdict),
                    decision=str(verdict.get("action") or "watch"),
                    dominant_drivers=_entry_timing_drivers(verdict),
                    probes={
                        "source": source,
                        "analysis_type": "entry_timing_verdict",
                        "reasons": verdict.get("reasons") or [],
                        "invalidation": verdict.get("invalidation") or [],
                        "entry_status": verdict.get("entry_status"),
                        "entry_blocked": verdict.get("entry_blocked"),
                        "entry_block_reason": verdict.get("entry_block_reason"),
                        "entry_zone": verdict.get("entry_zone") or {},
                        "same_day_plan": verdict.get("same_day_plan") or {},
                        "technicals": verdict.get("technicals") or {},
                        "earnings_risk": verdict.get("earnings_risk") or {},
                    },
                    holding_horizon="short_term",
                    portfolio_role="active_profit",
                )

        return {
            "status": "ok" if not errors else "partial",
            "source": source,
            "as_of": as_of,
            "analyses_saved": len(saved),
            "analysis_ids": saved,
            "errors": errors,
        }

    def _save(
        self,
        *,
        saved: list[str],
        errors: list[dict[str, str]],
        ticker: str,
        as_of: str,
        stage: str,
        confidence: float,
        decision: str,
        dominant_drivers: list[str],
        probes: dict[str, Any],
        holding_horizon: str,
        portfolio_role: str,
    ) -> None:
        try:
            saved.append(
                self._store.save_analysis(
                    ticker=ticker,
                    as_of=as_of,
                    stage=stage,
                    confidence=confidence,
                    decision=decision,
                    dominant_drivers=dominant_drivers,
                    probes=probes,
                    holding_horizon=holding_horizon,
                    portfolio_role=portfolio_role,
                )
            )
        except Exception as exc:
            errors.append({"ticker": ticker, "reason": str(exc)})


def _as_of_from_plan(plan: dict[str, Any]) -> str:
    raw = str(plan.get("generated_at") or "")
    if raw:
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).date().isoformat()
        except ValueError:
            pass
    return datetime.now(timezone.utc).date().isoformat()


def _ticker(row: dict[str, Any]) -> str:
    return str(row.get("ticker") or "").upper().strip()


def _stage_from_core(row: dict[str, Any]) -> str:
    trend = (row.get("short_term_trend") or {}).get("state")
    decision = str(row.get("decision") or "")
    if trend == "tailwind":
        return "confirmation"
    if trend == "headwind" or "reduce" in decision:
        return "repair"
    if trend == "mixed":
        return "neutral"
    return "neutral"


def _stage_from_active(row: dict[str, Any]) -> str:
    status = str(row.get("active_capital_status") or "")
    decision = str(row.get("decision") or "")
    trend = (row.get("short_term_trend") or {}).get("state")
    if status == "scale_candidate" or decision == "probe_entry":
        return "confirmation"
    if status in {"probe", "validate_first"} or decision == "validate_entry":
        return "anticipation"
    if trend == "headwind":
        return "repair"
    if decision in {"wait", "watch_cash", "observe_only"}:
        return "neutral"
    return "neutral"


def _stage_from_entry_timing(verdict: dict[str, Any]) -> str:
    action = str(verdict.get("action") or "")
    if action in {"buy_now", "start_small"}:
        return "confirmation"
    if action in {"wait_pullback", "watch"}:
        return "anticipation"
    if action in {"avoid_more", "avoid"}:
        return "exhaustion"
    return "neutral"


def _confidence_from_core(row: dict[str, Any]) -> float:
    trend = (row.get("short_term_trend") or {}).get("state")
    if trend in {"tailwind", "headwind"}:
        return 0.68
    if trend == "mixed":
        return 0.52
    return 0.35


def _confidence_from_active(row: dict[str, Any]) -> float:
    score = _float(row.get("profit_quality_score"))
    evidence = ((row.get("evidence_profile") or {}).get("evidence_level") or "")
    base = max(0.25, min(0.85, score / 100.0))
    if evidence == "strong":
        base += 0.08
    elif evidence == "developing":
        base += 0.03
    elif evidence in {"thin", "thin_but_watchable"}:
        base -= 0.08
    return round(max(0.2, min(0.9, base)), 2)


def _confidence_from_entry_timing(verdict: dict[str, Any]) -> float:
    confidence = str(verdict.get("confidence") or "").lower()
    if confidence == "high":
        return 0.78
    if confidence == "medium":
        return 0.58
    if confidence == "low":
        return 0.38
    return 0.45


def _core_drivers(row: dict[str, Any]) -> list[str]:
    trend = (row.get("short_term_trend") or {}).get("state")
    drivers = [f"core_trend_{trend or 'unknown'}", str(row.get("core_suitability") or "core_review")]
    if row.get("pnl_pct") is not None:
        drivers.append("pnl_context")
    return drivers


def _active_drivers(row: dict[str, Any]) -> list[str]:
    drivers = [
        str(row.get("money_type") or "active_profit_setup"),
        f"trend_{(row.get('short_term_trend') or {}).get('state') or 'unknown'}",
    ]
    evidence = (row.get("evidence_profile") or {}).get("evidence_level")
    if evidence:
        drivers.append(f"evidence_{evidence}")
    source = row.get("source")
    if source:
        drivers.append(f"source_{source}")
    return drivers


def _entry_timing_drivers(verdict: dict[str, Any]) -> list[str]:
    drivers = [f"entry_action_{verdict.get('action') or 'unknown'}"]
    if verdict.get("entry_status"):
        drivers.append(f"entry_status_{verdict.get('entry_status')}")
    if verdict.get("entry_blocked"):
        drivers.append("entry_blocked")
    return drivers


def _float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0
