# tests/test_world_model.py
from __future__ import annotations
from unittest.mock import MagicMock
from mypeice.agents.investment.state_models import (
    ProbeSnapshot, TickerStage, PortfolioWorldState,
)
from mypeice.agents.investment.world_model import WorldModel


def _snap(probe: str, ticker: str, data: dict, available: bool = True) -> ProbeSnapshot:
    return ProbeSnapshot(probe_name=probe, ticker=ticker, as_of="2026-06-02",
                         data=data, available=available)


def _make_sensors(
    price_data: dict, flow_data: dict, expect_data: dict,
    port_data: dict, event_data: dict, macro_data: dict,
) -> dict:
    return {
        "price": _snap("price_sensor", "AAPL", price_data),
        "flow": _snap("flow_sensor", "AAPL", flow_data),
        "expectation": _snap("expectation_sensor", "AAPL", expect_data),
        "portfolio_context": _snap("portfolio_context_sensor", "AAPL", port_data),
        "event": _snap("event_sensor", "AAPL", event_data),
        "macro": _snap("macro_sensor", "QQQ", macro_data),
    }


def test_world_model_anticipation_stage() -> None:
    sensors = _make_sensors(
        price_data={"above_20dma": True, "above_50dma": True, "ret_20d": 0.06,
                    "ret_5d": 0.02, "breakout_state": "neutral",
                    "compression_state": "normal", "distance_to_20d_high_pct": -0.04},
        flow_data={"volume_ratio_1d": 1.1, "price_volume_confirmation": True},
        expect_data={"pre_event_window_active": True, "expectation_pressure": "building",
                     "post_earnings_drift_window": False},
        port_data={"can_add_risk": True, "must_reduce_risk": False, "is_core_holding": True,
                   "weight_vs_target": -0.03, "pnl_cushion_pct": 10.0,
                   "position_role": "core", "current_weight": 0.22},
        event_data={"active_events": [], "event_freshness": "stale"},
        macro_data={"macro_regime": "risk_on", "days_to_fomc": 25, "days_to_cpi": 12,
                    "yield_headwind_flag": False},
    )
    model = WorldModel()
    state = model.build_ticker_state("AAPL", sensors, as_of="2026-06-02")
    assert state.stage == TickerStage.ANTICIPATION
    assert "pre_event_window" in " ".join(state.dominant_drivers)
    assert state.confidence > 0.5


def test_world_model_extension_stage() -> None:
    sensors = _make_sensors(
        price_data={"above_20dma": True, "above_50dma": True, "ret_20d": 0.08,
                    "ret_5d": 0.13, "breakout_state": "neutral",
                    "compression_state": "normal", "distance_to_20d_high_pct": -0.005},
        flow_data={"volume_ratio_1d": 0.8, "price_volume_confirmation": False},
        expect_data={"pre_event_window_active": False, "expectation_pressure": "neutral",
                     "post_earnings_drift_window": False},
        port_data={"can_add_risk": False, "must_reduce_risk": False, "is_core_holding": True,
                   "weight_vs_target": 0.03, "pnl_cushion_pct": 35.0,
                   "position_role": "core", "current_weight": 0.28},
        event_data={"active_events": [], "event_freshness": "stale"},
        macro_data={"macro_regime": "risk_on", "days_to_fomc": 20, "days_to_cpi": 10,
                    "yield_headwind_flag": False},
    )
    state = WorldModel().build_ticker_state("AAPL", sensors, as_of="2026-06-02")
    assert state.stage == TickerStage.EXTENSION


def test_world_model_lists_missing_probes() -> None:
    sensors = {
        "price": _snap("price_sensor", "AAPL",
                       {"above_20dma": True, "above_50dma": True, "ret_20d": 0.05,
                        "ret_5d": 0.02, "breakout_state": "neutral",
                        "compression_state": "normal", "distance_to_20d_high_pct": -0.04}),
        "flow": _snap("flow_sensor", "AAPL", {}, available=False),
        "expectation": _snap("expectation_sensor", "AAPL",
                              {"pre_event_window_active": False,
                               "post_earnings_drift_window": False,
                               "expectation_pressure": "neutral"}),
        "portfolio_context": _snap("portfolio_context_sensor", "AAPL",
                                   {"can_add_risk": True, "must_reduce_risk": False,
                                    "is_core_holding": True, "weight_vs_target": -0.05,
                                    "pnl_cushion_pct": 8.0, "position_role": "core",
                                    "current_weight": 0.20}),
        "event": _snap("event_sensor", "AAPL",
                        {"active_events": [], "event_freshness": "stale"}),
        "macro": _snap("macro_sensor", "QQQ",
                        {"macro_regime": "risk_on", "days_to_fomc": 20, "days_to_cpi": 10,
                         "yield_headwind_flag": False}),
    }
    state = WorldModel().build_ticker_state("AAPL", sensors, as_of="2026-06-02")
    assert "flow_sensor" in state.missing_probes


def test_world_model_portfolio_world_state() -> None:
    from mypeice.agents.investment.state_models import TickerWorldState, TickerStage
    macro = _snap("macro_sensor", "QQQ",
                  {"macro_regime": "risk_on", "days_to_fomc": 20, "days_to_cpi": 8,
                   "yield_headwind_flag": False})
    tw = TickerWorldState(
        ticker="AAPL", as_of="2026-06-02", stage=TickerStage.ANTICIPATION,
        dominant_drivers=["pre_event_window"], supporting_drivers=["uptrend_confirmed"],
        conflicting_drivers=[], missing_probes=[], confidence=0.7,
        explanation="test", risk_flags=[], portfolio_role="core",
    )
    model = WorldModel()
    pws = model.build_portfolio_state([tw], macro_snap=macro, as_of="2026-06-02")
    assert isinstance(pws, PortfolioWorldState)
    assert pws.market_regime == "risk_on"
