# tests/test_decision_engine.py
from __future__ import annotations
from mypeice.agents.investment.state_models import (
    DecisionAction, PortfolioWorldState, TickerStage, TickerWorldState,
)
from mypeice.agents.investment.decision_engine import DecisionEngine


def _ticker_state(
    ticker: str, stage: TickerStage, role: str = "core",
    conflicting: list[str] | None = None, risk_flags: list[str] | None = None,
    confidence: float = 0.7,
) -> TickerWorldState:
    return TickerWorldState(
        ticker=ticker, as_of="2026-06-02", stage=stage,
        dominant_drivers=["test_driver"], supporting_drivers=[],
        conflicting_drivers=conflicting or [], missing_probes=[],
        confidence=confidence, explanation="test",
        risk_flags=risk_flags or [], portfolio_role=role,
    )


def _portfolio_state(regime: str = "risk_on", heat: float = 0.2) -> PortfolioWorldState:
    return PortfolioWorldState(
        as_of="2026-06-02", market_regime=regime, portfolio_heat=heat,
        core_holdings_health="healthy", crowding_risk="low",
        gross_add_risk_budget=0.15, top_watchouts=[], best_add_candidates=[],
    )


def test_decision_add_on_anticipation_addable() -> None:
    ts = _ticker_state("AAPL", TickerStage.ANTICIPATION, role="core")
    ps = _portfolio_state()
    rec = DecisionEngine().recommend(ts, ps, portfolio_stance="addable", macro_stance="tailwind")
    assert rec.action == DecisionAction.ADD


def test_decision_wait_confirmation_on_anticipation_neutral_macro() -> None:
    ts = _ticker_state("AAPL", TickerStage.ANTICIPATION, role="core")
    ps = _portfolio_state()
    rec = DecisionEngine().recommend(ts, ps, portfolio_stance="addable", macro_stance="neutral")
    assert rec.action == DecisionAction.WAIT_CONFIRMATION


def test_decision_do_not_chase_on_extension() -> None:
    ts = _ticker_state("AAPL", TickerStage.EXTENSION, role="watchlist",
                        risk_flags=["overextension_risk"])
    ps = _portfolio_state()
    rec = DecisionEngine().recommend(ts, ps, portfolio_stance="addable", macro_stance="tailwind")
    assert rec.action == DecisionAction.DO_NOT_CHASE


def test_decision_trim_on_exhaustion() -> None:
    ts = _ticker_state("AAPL", TickerStage.EXHAUSTION, role="core",
                        risk_flags=["trim_urgency"])
    ps = _portfolio_state()
    rec = DecisionEngine().recommend(ts, ps, portfolio_stance="trim_candidate", macro_stance="tailwind")
    assert rec.action == DecisionAction.TRIM


def test_decision_hold_watch_on_extension_core() -> None:
    ts = _ticker_state("AAPL", TickerStage.EXTENSION, role="core")
    ps = _portfolio_state()
    rec = DecisionEngine().recommend(ts, ps, portfolio_stance="hold_only", macro_stance="tailwind")
    assert rec.action == DecisionAction.HOLD_WATCH


def test_decision_repair_only_on_downtrend() -> None:
    ts = _ticker_state("AAPL", TickerStage.REPAIR, role="core",
                        risk_flags=["trend_broken"])
    ps = _portfolio_state()
    rec = DecisionEngine().recommend(ts, ps, portfolio_stance="hold_only", macro_stance="headwind")
    assert rec.action == DecisionAction.REPAIR_ONLY


def test_decision_avoid_new_risk_high_portfolio_heat() -> None:
    ts = _ticker_state("IONQ", TickerStage.ANTICIPATION, role="candidate")
    ps = _portfolio_state(heat=0.75)
    rec = DecisionEngine().recommend(ts, ps, portfolio_stance="addable", macro_stance="neutral")
    assert rec.action == DecisionAction.AVOID_NEW_RISK


def test_decision_includes_what_would_change_mind() -> None:
    ts = _ticker_state("AAPL", TickerStage.NEUTRAL)
    ps = _portfolio_state()
    rec = DecisionEngine().recommend(ts, ps, portfolio_stance="hold_only", macro_stance="neutral")
    assert len(rec.what_would_change_my_mind) > 10


def test_decision_includes_time_horizon() -> None:
    ts = _ticker_state("AAPL", TickerStage.ANTICIPATION)
    ps = _portfolio_state()
    rec = DecisionEngine().recommend(ts, ps, portfolio_stance="addable", macro_stance="tailwind")
    assert rec.time_horizon in ("1-2w", "2-4w", "1-3m")
