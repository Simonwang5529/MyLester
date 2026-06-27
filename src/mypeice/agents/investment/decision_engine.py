# src/mypeice/agents/investment/decision_engine.py
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.state_models import (
    DecisionAction,
    DecisionAttribution,
    DecisionRecommendation,
    PortfolioWorldState,
    TickerStage,
    TickerWorldState,
)

_HIGH_HEAT_THRESHOLD = 0.65


class DecisionEngine:
    def recommend(
        self,
        ticker_state: TickerWorldState,
        portfolio_state: PortfolioWorldState,
        portfolio_stance: str,
        macro_stance: str,
    ) -> DecisionRecommendation:
        today = datetime.now(timezone.utc).date().isoformat()
        action = _decide(ticker_state, portfolio_state, portfolio_stance, macro_stance)
        return DecisionRecommendation(
            ticker=ticker_state.ticker,
            as_of=today,
            action=action,
            decision_reason=_build_reason(action, ticker_state, macro_stance, portfolio_stance),
            drivers_used=ticker_state.dominant_drivers + ticker_state.supporting_drivers,
            what_would_change_my_mind=_change_mind(action, ticker_state),
            time_horizon=_horizon(ticker_state.stage),
            confidence=ticker_state.confidence,
        )

    def generate_attribution(
        self,
        ticker_state: TickerWorldState,
        portfolio_state: PortfolioWorldState,
        portfolio_stance: str,
        macro_stance: str,
    ) -> DecisionAttribution:
        today = datetime.now(timezone.utc).date().isoformat()
        pnl = float(
            ticker_state.probes.get("portfolio_probe", {}).get("pnl_cushion_pct", 0)
        )
        return DecisionAttribution(
            ticker=ticker_state.ticker,
            as_of=today,
            why_now=_why_now(ticker_state, macro_stance),
            why_not_more_aggressive=_why_not_more(
                ticker_state, portfolio_stance, macro_stance, pnl
            ),
            what_confirms=_what_confirms(ticker_state),
            what_invalidates=_what_invalidates(ticker_state),
        )

    def generate_replay_warning(
        self,
        ticker_state: TickerWorldState,
        action: DecisionAction,
    ) -> dict[str, Any]:
        pattern = _MISTAKE_PATTERNS.get((ticker_state.stage, action))
        return {
            "similar_past_case_count": 0,
            "known_mistake_pattern": pattern,
            "review_warning": pattern is not None,
        }


def _decide(
    ts: TickerWorldState,
    ps: PortfolioWorldState,
    port_stance: str,
    macro_stance: str,
) -> DecisionAction:
    stage = ts.stage
    role = ts.portfolio_role

    # High portfolio heat check — avoid new risk for non-core
    if ps.portfolio_heat >= _HIGH_HEAT_THRESHOLD and port_stance == "addable" and role != "core":
        return DecisionAction.AVOID_NEW_RISK

    # Trim / reduce
    if port_stance == "trim_candidate" or stage == TickerStage.EXHAUSTION:
        return DecisionAction.TRIM

    # Repair
    if stage == TickerStage.REPAIR:
        return DecisionAction.REPAIR_ONLY

    # Extension
    if stage == TickerStage.EXTENSION:
        if role == "core":
            return DecisionAction.HOLD_WATCH
        return DecisionAction.DO_NOT_CHASE

    # Anticipation
    if stage == TickerStage.ANTICIPATION:
        if port_stance == "addable" and macro_stance == "tailwind":
            return DecisionAction.ADD
        if port_stance == "addable" and macro_stance == "neutral":
            return DecisionAction.WAIT_CONFIRMATION
        if port_stance == "hold_only":
            return DecisionAction.HOLD
        return DecisionAction.WAIT_CONFIRMATION

    # Confirmation
    if stage == TickerStage.CONFIRMATION:
        if port_stance == "addable":
            if macro_stance == "headwind":
                return DecisionAction.ADD_SMALL
            return DecisionAction.ADD
        return DecisionAction.HOLD

    # Neutral / default
    if port_stance == "trim_candidate":
        return DecisionAction.TRIM
    return DecisionAction.HOLD


def _build_reason(
    action: DecisionAction, ts: TickerWorldState, macro: str, port: str
) -> str:
    drivers = ", ".join(ts.dominant_drivers[:2]) or "no dominant driver"
    return (
        f"{action.value.upper()} {ts.ticker}: stage={ts.stage.value}, "
        f"drivers=[{drivers}], macro={macro}, portfolio={port}."
    )


def _change_mind(action: DecisionAction, ts: TickerWorldState) -> str:
    if action in (DecisionAction.ADD, DecisionAction.ADD_SMALL):
        return "Would reconsider if macro turns headwind, trend breaks 20dma, or event fails to materialize."
    if action == DecisionAction.TRIM:
        return "Would hold if position drops back to target weight and stage moves to confirmation."
    if action == DecisionAction.WAIT_CONFIRMATION:
        return "Would add if macro improves to tailwind and expectation pressure builds further."
    if action == DecisionAction.DO_NOT_CHASE:
        return "Would reconsider after a constructive pullback to 20dma with volume contraction."
    if action == DecisionAction.REPAIR_ONLY:
        return "Would hold if price reclaims 20dma on above-average volume."
    return "Would reassess if stage or macro conditions change meaningfully."


def _horizon(stage: TickerStage) -> str:
    return {
        TickerStage.ANTICIPATION: "1-2w",
        TickerStage.CONFIRMATION: "2-4w",
        TickerStage.EXTENSION: "1-2w",
        TickerStage.EXHAUSTION: "1-2w",
        TickerStage.REPAIR: "1-3m",
        TickerStage.NEUTRAL: "2-4w",
    }.get(stage, "2-4w")


_MISTAKE_PATTERNS: dict[tuple, str] = {
    (TickerStage.EXTENSION, DecisionAction.ADD): (
        "Chasing extension — buying near 20d high after large run-up historically leads to buying the peak."
    ),
    (TickerStage.EXTENSION, DecisionAction.ADD_SMALL): (
        "Adding to already-extended position — wait for constructive pullback to 20dma."
    ),
    (TickerStage.EXHAUSTION, DecisionAction.ADD): (
        "Adding at exhaustion — high reversal risk; large pnl cushion suggests trimming, not adding."
    ),
    (TickerStage.REPAIR, DecisionAction.ADD): (
        "Averaging down in repair phase — wait for trend recovery (reclaim of 20dma) before adding."
    ),
    (TickerStage.REPAIR, DecisionAction.ADD_SMALL): (
        "Adding to broken trend — repair requires patience, not accumulation."
    ),
}


def _why_now(ts: TickerWorldState, macro_stance: str) -> str:
    drivers = ", ".join(ts.dominant_drivers[:2]) or "no dominant driver identified"
    return (
        f"Stage is {ts.stage.value} with drivers: {drivers}. "
        f"Macro is {macro_stance}. Holding horizon: {ts.holding_horizon}."
    )


def _why_not_more(
    ts: TickerWorldState, port_stance: str, macro_stance: str, pnl: float
) -> str:
    parts = []
    if ts.conflicting_drivers:
        parts.append(f"Conflicts: {', '.join(ts.conflicting_drivers[:2])}")
    if macro_stance in ("neutral", "headwind"):
        parts.append(f"Macro {macro_stance} limits conviction")
    if pnl > 30.0:
        parts.append(f"Existing {pnl:.0f}% cushion reduces urgency to add")
    if port_stance == "hold_only":
        parts.append("Position already at weight; hold_only stance")
    if ts.missing_probes:
        parts.append(f"Missing probes: {', '.join(ts.missing_probes[:2])}")
    return (
        ". ".join(parts)
        if parts
        else "No major constraints — confidence is the limiting factor."
    )


def _what_confirms(ts: TickerWorldState) -> str:
    stage = ts.stage
    if stage == TickerStage.ANTICIPATION:
        return (
            "Catalyst event occurs with gap up and volume > 1.5x 20d avg; "
            "price holds above pre-event high."
        )
    if stage == TickerStage.CONFIRMATION:
        return (
            "Price extends above event-day high with continued above-avg volume "
            "over 3–5 days."
        )
    if stage == TickerStage.EXTENSION:
        return "Constructive pullback to 20dma on below-avg volume without breaking structure."
    if stage == TickerStage.REPAIR:
        return "Price reclaims 20dma on above-avg volume and holds for 2+ consecutive days."
    return (
        "Stage improves to anticipation or confirmation with at least 2 supporting drivers aligning."
    )


def _what_invalidates(ts: TickerWorldState) -> str:
    stage = ts.stage
    if stage == TickerStage.ANTICIPATION:
        return (
            "Price breaks 20dma on above-avg volume before event, "
            "or event disappoints with gap down."
        )
    if stage == TickerStage.CONFIRMATION:
        return (
            "Price fails to hold above event-day high; reversal below pre-event close on volume."
        )
    if stage == TickerStage.EXTENSION:
        return (
            "Trend accelerates further without pause (blow-off top risk) "
            "or macro flips to headwind."
        )
    if stage == TickerStage.REPAIR:
        return (
            "Price makes new lows below the repair-phase low; "
            "macro deteriorates to defensive."
        )
    return (
        "Stage deteriorates to repair; macro flips to headwind; "
        "or 2+ probes go missing."
    )
