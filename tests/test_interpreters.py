# tests/test_interpreters.py
from __future__ import annotations
from mypeice.agents.investment.state_models import ProbeSnapshot
from mypeice.agents.investment.interpreters.trend_interpreter import TrendInterpreter


def _price_snap(ticker: str, data: dict) -> ProbeSnapshot:
    return ProbeSnapshot(probe_name="price_sensor", ticker=ticker,
                         as_of="2026-06-02", data=data)


def _flow_snap(ticker: str, data: dict) -> ProbeSnapshot:
    return ProbeSnapshot(probe_name="flow_sensor", ticker=ticker,
                         as_of="2026-06-02", data=data)


def test_trend_uptrend_confirmed() -> None:
    price = _price_snap("AAPL", {
        "above_20dma": True, "above_50dma": True,
        "ret_20d": 0.08, "breakout_state": "neutral",
        "compression_state": "normal", "distance_to_20d_high_pct": -0.03,
    })
    flow = _flow_snap("AAPL", {"volume_ratio_1d": 1.2, "price_volume_confirmation": True})
    state = TrendInterpreter().interpret(price, flow)
    assert state == "uptrend_confirmed"


def test_trend_early_breakout() -> None:
    price = _price_snap("AAPL", {
        "above_20dma": True, "above_50dma": True,
        "ret_20d": 0.05, "breakout_state": "breakout",
        "compression_state": "normal", "distance_to_20d_high_pct": -0.005,
    })
    flow = _flow_snap("AAPL", {"volume_ratio_1d": 1.8, "price_volume_confirmation": True})
    state = TrendInterpreter().interpret(price, flow)
    assert state == "early_breakout"


def test_trend_extension() -> None:
    price = _price_snap("AAPL", {
        "above_20dma": True, "above_50dma": True,
        "ret_20d": 0.08, "ret_5d": 0.12,
        "breakout_state": "neutral", "compression_state": "normal",
        "distance_to_20d_high_pct": -0.005,
    })
    flow = _flow_snap("AAPL", {"volume_ratio_1d": 0.9, "price_volume_confirmation": False})
    state = TrendInterpreter().interpret(price, flow)
    assert state == "extension"


def test_trend_range() -> None:
    price = _price_snap("AAPL", {
        "above_20dma": True, "above_50dma": False,
        "ret_20d": 0.01, "breakout_state": "neutral",
        "compression_state": "compressed", "distance_to_20d_high_pct": -0.02,
    })
    flow = _flow_snap("AAPL", {"volume_ratio_1d": 0.8, "price_volume_confirmation": False})
    state = TrendInterpreter().interpret(price, flow)
    assert state == "range"


def test_trend_downtrend() -> None:
    price = _price_snap("AAPL", {
        "above_20dma": False, "above_50dma": False,
        "ret_20d": -0.10, "breakout_state": "breakdown",
        "compression_state": "normal", "distance_to_20d_high_pct": -0.12,
    })
    flow = _flow_snap("AAPL", {"volume_ratio_1d": 0.7, "price_volume_confirmation": False})
    state = TrendInterpreter().interpret(price, flow)
    assert state == "downtrend"


from mypeice.agents.investment.interpreters.expectation_interpreter import ExpectationInterpreter
from mypeice.agents.investment.interpreters.macro_interpreter import MacroInterpreter
from mypeice.agents.investment.interpreters.portfolio_interpreter import PortfolioInterpreter


def _exp_snap(data: dict) -> ProbeSnapshot:
    return ProbeSnapshot(probe_name="expectation_sensor", ticker="AAPL",
                         as_of="2026-06-02", data=data)


def _evt_snap(data: dict) -> ProbeSnapshot:
    return ProbeSnapshot(probe_name="event_sensor", ticker="AAPL",
                         as_of="2026-06-02", data=data)


def _macro_snap(data: dict) -> ProbeSnapshot:
    return ProbeSnapshot(probe_name="macro_sensor", ticker="QQQ",
                         as_of="2026-06-02", data=data)


def _port_snap(data: dict) -> ProbeSnapshot:
    return ProbeSnapshot(probe_name="portfolio_context_sensor", ticker="AAPL",
                         as_of="2026-06-02", data=data)


# ExpectationInterpreter
def test_expectation_phase_anticipation() -> None:
    exp = _exp_snap({"pre_event_window_active": True, "expectation_pressure": "building",
                     "post_earnings_drift_window": False})
    phase = ExpectationInterpreter().interpret(exp, _evt_snap({"active_events": []}))
    assert phase == "anticipation"


def test_expectation_phase_post_event_drift() -> None:
    exp = _exp_snap({"pre_event_window_active": False, "expectation_pressure": "neutral",
                     "post_earnings_drift_window": True})
    phase = ExpectationInterpreter().interpret(exp, _evt_snap({"active_events": []}))
    assert phase == "post_event_drift"


def test_expectation_phase_catalyst_confirmed() -> None:
    exp = _exp_snap({"pre_event_window_active": False, "expectation_pressure": "neutral",
                     "post_earnings_drift_window": False})
    evt = _evt_snap({"active_events": [
        {"event_type": "earnings", "direction": "bullish"}
    ], "event_freshness": "fresh"})
    phase = ExpectationInterpreter().interpret(exp, evt)
    assert phase == "catalyst_confirmed"


def test_expectation_phase_no_clear() -> None:
    exp = _exp_snap({"pre_event_window_active": False, "expectation_pressure": "neutral",
                     "post_earnings_drift_window": False})
    evt = _evt_snap({"active_events": [], "event_freshness": "stale"})
    phase = ExpectationInterpreter().interpret(exp, evt)
    assert phase == "no_clear_expectation"


# MacroInterpreter
def test_macro_tailwind() -> None:
    macro = _macro_snap({"macro_regime": "risk_on", "days_to_fomc": 20,
                          "days_to_cpi": 8, "yield_headwind_flag": False})
    assert MacroInterpreter().interpret(macro) == "tailwind"


def test_macro_headwind() -> None:
    macro = _macro_snap({"macro_regime": "defensive", "days_to_fomc": 3,
                          "days_to_cpi": 2, "yield_headwind_flag": True})
    assert MacroInterpreter().interpret(macro) == "headwind"


def test_macro_neutral() -> None:
    macro = _macro_snap({"macro_regime": "cautious", "days_to_fomc": 15,
                          "days_to_cpi": 6, "yield_headwind_flag": False})
    assert MacroInterpreter().interpret(macro) == "neutral"


# PortfolioInterpreter
def test_portfolio_stance_addable() -> None:
    port = _port_snap({"can_add_risk": True, "must_reduce_risk": False,
                        "is_core_holding": True, "weight_vs_target": -0.05})
    assert PortfolioInterpreter().interpret(port) == "addable"


def test_portfolio_stance_trim_candidate() -> None:
    port = _port_snap({"can_add_risk": False, "must_reduce_risk": True,
                        "is_core_holding": True, "weight_vs_target": 0.10})
    assert PortfolioInterpreter().interpret(port) == "trim_candidate"


def test_portfolio_stance_hold_only() -> None:
    port = _port_snap({"can_add_risk": False, "must_reduce_risk": False,
                        "is_core_holding": True, "weight_vs_target": 0.02})
    assert PortfolioInterpreter().interpret(port) == "hold_only"


def test_portfolio_stance_no_new_risk() -> None:
    port = _port_snap({"can_add_risk": False, "must_reduce_risk": False,
                        "is_core_holding": False, "weight_vs_target": 0.0})
    assert PortfolioInterpreter().interpret(port) == "no_new_risk"
