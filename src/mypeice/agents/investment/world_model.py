# src/mypeice/agents/investment/world_model.py
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.interpreters.expectation_interpreter import ExpectationInterpreter
from mypeice.agents.investment.interpreters.macro_interpreter import MacroInterpreter
from mypeice.agents.investment.interpreters.portfolio_interpreter import PortfolioInterpreter
from mypeice.agents.investment.interpreters.trend_interpreter import TrendInterpreter
from mypeice.agents.investment.state_models import (
    PortfolioWorldState,
    ProbeSnapshot,
    TickerStage,
    TickerWorldState,
)


class WorldModel:
    def __init__(self) -> None:
        self._trend = TrendInterpreter()
        self._expectation = ExpectationInterpreter()
        self._macro = MacroInterpreter()
        self._portfolio = PortfolioInterpreter()

    def build_ticker_state(
        self,
        ticker: str,
        probes: dict[str, ProbeSnapshot],
        as_of: str | None = None,
    ) -> TickerWorldState:
        today = as_of or datetime.now(timezone.utc).date().isoformat()

        price_snap = probes.get("price")
        flow_snap = probes.get("flow")
        expect_snap = probes.get("expectation")
        port_snap = probes.get("portfolio_context")
        event_snap = probes.get("event")
        macro_snap = probes.get("macro")

        missing = [
            name for name, snap in {
                "price_sensor": price_snap,
                "flow_sensor": flow_snap,
                "expectation_sensor": expect_snap,
                "portfolio_context_sensor": port_snap,
                "event_sensor": event_snap,
                "macro_sensor": macro_snap,
            }.items()
            if snap is None or not snap.available
        ]

        trend_state = self._trend.interpret(
            price_snap or _empty("price_sensor", ticker, today), flow_snap
        )
        expect_phase = self._expectation.interpret(
            expect_snap or _empty("expectation_sensor", ticker, today), event_snap
        )
        macro_stance = self._macro.interpret(
            macro_snap or _empty("macro_sensor", ticker, today)
        )
        port_stance = self._portfolio.interpret(
            port_snap or _empty("portfolio_context_sensor", ticker, today)
        )

        stage = _derive_stage(trend_state, expect_phase, port_snap)
        drivers, supporting, conflicting = _collect_drivers(
            trend_state, expect_phase, macro_stance, port_stance, probes
        )
        risk_flags = _collect_risk_flags(trend_state, stage, port_snap, macro_stance)
        confidence = _estimate_confidence(missing, trend_state, expect_phase, macro_stance)
        explanation = _build_explanation(stage, trend_state, expect_phase, macro_stance, port_stance)
        role = (
            port_snap.data.get("position_role", "candidate")
            if port_snap and port_snap.available else "candidate"
        )

        # Compute holding_horizon from portfolio_context probe
        holding_days = 0
        if port_snap and port_snap.available:
            holding_days = int(port_snap.data.get("holding_days", 0))
        horizon = _compute_holding_horizon(holding_days, role)

        # Collect probe data into structured output dict
        probe_outputs: dict[str, Any] = {}
        for key, snap in [
            ("price_probe", price_snap),
            ("flow_probe", flow_snap),
            ("expectation_probe", expect_snap),
            ("portfolio_probe", port_snap),
            ("event_probe", event_snap),
            ("macro_probe", macro_snap),
        ]:
            if snap and snap.available:
                probe_outputs[key] = dict(snap.data)

        return TickerWorldState(
            ticker=ticker,
            as_of=today,
            stage=stage,
            dominant_drivers=drivers,
            supporting_drivers=supporting,
            conflicting_drivers=conflicting,
            missing_probes=missing,
            confidence=confidence,
            explanation=explanation,
            risk_flags=risk_flags,
            portfolio_role=role,
            holding_horizon=horizon,
            probes=probe_outputs,
        )

    def build_portfolio_state(
        self,
        ticker_states: list[TickerWorldState],
        macro_snap: ProbeSnapshot | None = None,
        as_of: str | None = None,
    ) -> PortfolioWorldState:
        today = as_of or datetime.now(timezone.utc).date().isoformat()

        macro_regime = "neutral"
        if macro_snap and macro_snap.available:
            macro_regime = macro_snap.data.get("macro_regime", "neutral")

        stressed = [
            s for s in ticker_states
            if s.stage in (TickerStage.REPAIR, TickerStage.EXHAUSTION)
        ]
        heat = round(len(stressed) / max(1, len(ticker_states)), 2)

        core_states = [s for s in ticker_states if s.portfolio_role == "core"]
        if not core_states:
            core_health = "healthy"
        elif all(
            s.stage in (TickerStage.ANTICIPATION, TickerStage.CONFIRMATION, TickerStage.EXTENSION)
            for s in core_states
        ):
            core_health = "healthy"
        elif any(s.stage == TickerStage.REPAIR for s in core_states):
            core_health = "stressed"
        else:
            core_health = "mixed"

        crowding = "low" if heat < 0.3 else "medium" if heat < 0.6 else "high"
        add_budget = max(0.0, 0.20 - heat * 0.20)

        watchouts = [s.ticker for s in stressed]
        add_candidates = [
            s.ticker for s in ticker_states
            if s.stage in (TickerStage.ANTICIPATION, TickerStage.CONFIRMATION)
            and s.portfolio_role != "not_held"
        ]

        return PortfolioWorldState(
            as_of=today,
            market_regime=macro_regime,
            portfolio_heat=heat,
            core_holdings_health=core_health,
            crowding_risk=crowding,
            gross_add_risk_budget=round(add_budget, 3),
            top_watchouts=watchouts[:3],
            best_add_candidates=add_candidates[:3],
        )


def _compute_holding_horizon(holding_days: int, role: str) -> str:
    if role in ("candidate", "not_held") or holding_days == 0:
        return "not_held"
    if holding_days >= 365:
        return "long_term"
    if holding_days >= 90:
        return "swing_core"
    return "short_term"


def _empty(probe_name: str, ticker: str, as_of: str) -> ProbeSnapshot:
    return ProbeSnapshot(
        probe_name=probe_name, ticker=ticker, as_of=as_of,
        data={}, available=False, error="not provided",
    )


def _derive_stage(
    trend_state: str,
    expect_phase: str,
    port_snap: ProbeSnapshot | None,
) -> TickerStage:
    pnl = 0.0
    if port_snap and port_snap.available:
        pnl = float(port_snap.data.get("pnl_cushion_pct", 0))

    if expect_phase == "anticipation" and trend_state in (
        "uptrend_confirmed", "range", "early_breakout", "extension"
    ):
        return TickerStage.ANTICIPATION

    if expect_phase == "catalyst_confirmed" and trend_state in (
        "uptrend_confirmed", "early_breakout"
    ):
        return TickerStage.CONFIRMATION

    if trend_state == "extension":
        if pnl > 40.0:
            return TickerStage.EXHAUSTION
        return TickerStage.EXTENSION

    if trend_state in ("downtrend", "failed_breakout"):
        return TickerStage.REPAIR

    return TickerStage.NEUTRAL


def _collect_drivers(
    trend_state: str,
    expect_phase: str,
    macro_stance: str,
    port_stance: str,
    probes: dict[str, ProbeSnapshot],
) -> tuple[list[str], list[str], list[str]]:
    dominant: list[str] = []
    supporting: list[str] = []
    conflicting: list[str] = []

    if expect_phase == "anticipation":
        dominant.append("pre_event_window")
    elif expect_phase == "catalyst_confirmed":
        dominant.append("catalyst_confirmed")
    elif expect_phase == "post_event_drift":
        supporting.append("post_event_drift")

    if trend_state == "uptrend_confirmed":
        supporting.append("uptrend_confirmed")
    elif trend_state == "early_breakout":
        dominant.append("early_breakout")
    elif trend_state == "extension":
        dominant.append("overextended")
    elif trend_state == "downtrend":
        conflicting.append("downtrend")
    elif trend_state == "failed_breakout":
        conflicting.append("failed_breakout")

    if macro_stance == "tailwind":
        supporting.append("macro_tailwind")
    elif macro_stance == "headwind":
        conflicting.append("macro_headwind")

    if port_stance == "trim_candidate":
        conflicting.append("overweight_position")

    if not dominant:
        dominant.append("trend_" + trend_state)

    return dominant, supporting, conflicting


def _collect_risk_flags(
    trend_state: str,
    stage: TickerStage,
    port_snap: ProbeSnapshot | None,
    macro_stance: str,
) -> list[str]:
    flags: list[str] = []
    if stage == TickerStage.EXTENSION:
        flags.append("overextension_risk")
    if stage == TickerStage.EXHAUSTION:
        flags.append("trim_urgency")
    if macro_stance == "headwind":
        flags.append("macro_headwind")
    if trend_state == "downtrend":
        flags.append("trend_broken")
    return flags


def _estimate_confidence(
    missing: list[str],
    trend_state: str,
    expect_phase: str,
    macro_stance: str,
) -> float:
    base = 1.0 - len(missing) * 0.12
    if trend_state == "unknown":
        base -= 0.20
    if expect_phase == "no_clear_expectation":
        base -= 0.10
    if macro_stance == "neutral":
        base -= 0.05
    return round(max(0.1, min(1.0, base)), 2)


def _build_explanation(
    stage: TickerStage,
    trend_state: str,
    expect_phase: str,
    macro_stance: str,
    port_stance: str,
) -> str:
    return (
        f"Stage: {stage.value}. Trend: {trend_state}. "
        f"Expectation: {expect_phase}. Macro: {macro_stance}. Portfolio: {port_stance}."
    )
