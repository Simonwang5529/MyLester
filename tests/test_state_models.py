from __future__ import annotations
from mypeice.agents.investment.state_models import (
    ProbeSnapshot, TickerWorldState, PortfolioWorldState,
    DecisionRecommendation, TickerStage, DecisionAction,
)


def test_probe_snapshot_defaults() -> None:
    snap = ProbeSnapshot(probe_name="price_sensor", ticker="AAPL", as_of="2026-06-02", data={})
    assert snap.available is True
    assert snap.error is None


def test_probe_snapshot_unavailable() -> None:
    snap = ProbeSnapshot(
        probe_name="price_sensor", ticker="AAPL", as_of="2026-06-02",
        data={}, available=False, error="no data",
    )
    assert snap.available is False
    assert snap.error == "no data"


def test_ticker_world_state_fields() -> None:
    state = TickerWorldState(
        ticker="AAPL",
        as_of="2026-06-02",
        stage=TickerStage.ANTICIPATION,
        dominant_drivers=["pre_event_window"],
        supporting_drivers=["uptrend_confirmed"],
        conflicting_drivers=[],
        missing_probes=[],
        confidence=0.7,
        explanation="WWDC in 10 days, price above 20dma",
        risk_flags=[],
        portfolio_role="core",
    )
    assert state.stage == TickerStage.ANTICIPATION
    assert state.confidence == 0.7


def test_decision_action_enum_values() -> None:
    assert DecisionAction.DO_NOT_CHASE == "do_not_chase"
    assert DecisionAction.WAIT_CONFIRMATION == "wait_confirmation"


def test_ticker_stage_enum_values() -> None:
    assert TickerStage.ANTICIPATION == "anticipation"
    assert TickerStage.EXTENSION == "extension"
