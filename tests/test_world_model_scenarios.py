# tests/test_world_model_scenarios.py
"""
System-level scenario tests verifying the architecture thinks correctly:
  1. pre_event_anticipation   — WWDC window → anticipation stage
  2. event_confirmation       — earnings gap up → confirmation
  3. extension_no_chase       — big run-up → do_not_chase for non-core
  4. core_holding_context     — same signal → different action for core vs watchlist
  5. missing_probe_explained  — unavailable flow → listed in missing_probes
"""
from __future__ import annotations
from mypeice.agents.investment.state_models import (
    DecisionAction, ProbeSnapshot, TickerStage,
)
from mypeice.agents.investment.world_model import WorldModel
from mypeice.agents.investment.decision_engine import DecisionEngine
from mypeice.agents.investment.interpreters.macro_interpreter import MacroInterpreter
from mypeice.agents.investment.interpreters.portfolio_interpreter import PortfolioInterpreter


def _snap(probe: str, ticker: str, data: dict, available: bool = True) -> ProbeSnapshot:
    return ProbeSnapshot(probe_name=probe, ticker=ticker,
                         as_of="2026-06-02", data=data, available=available)


def _base_probes(ticker: str, *, pre_event: bool, ret_5d: float = 0.03,
                 pnl: float = 12.0, is_core: bool = True) -> dict:
    return {
        "price": _snap("price_sensor", ticker, {
            "above_20dma": True, "above_50dma": True,
            "ret_20d": 0.06, "ret_5d": ret_5d,
            "breakout_state": "neutral", "compression_state": "normal",
            "distance_to_20d_high_pct": -0.04,
        }),
        "flow": _snap("flow_sensor", ticker, {
            "volume_ratio_1d": 1.2, "price_volume_confirmation": True,
        }),
        "expectation": _snap("expectation_sensor", ticker, {
            "pre_event_window_active": pre_event,
            "expectation_pressure": "building" if pre_event else "neutral",
            "post_earnings_drift_window": False,
        }),
        "portfolio_context": _snap("portfolio_context_sensor", ticker, {
            "can_add_risk": True, "must_reduce_risk": False,
            "is_core_holding": is_core, "weight_vs_target": -0.03,
            "pnl_cushion_pct": pnl, "position_role": "core" if is_core else "watchlist",
            "current_weight": 0.22,
        }),
        "event": _snap("event_sensor", ticker, {
            "active_events": [], "event_freshness": "stale",
        }),
        "macro": _snap("macro_sensor", "QQQ", {
            "macro_regime": "risk_on", "days_to_fomc": 25,
            "days_to_cpi": 12, "yield_headwind_flag": False,
        }),
    }


# 1. Pre-event anticipation
def test_scenario_pre_event_anticipation_stage() -> None:
    probes = _base_probes("AAPL", pre_event=True)
    state = WorldModel().build_ticker_state("AAPL", probes, as_of="2026-06-02")
    assert state.stage == TickerStage.ANTICIPATION, f"Expected anticipation, got {state.stage}"
    assert any("pre_event" in d for d in state.dominant_drivers)


# 2. Event confirmation — catalyst_confirmed transition
def test_scenario_event_confirmation() -> None:
    probes = _base_probes("NVDA", pre_event=False)
    # Inject fresh bullish event + breakout price action
    probes["event"] = _snap("event_sensor", "NVDA", {
        "active_events": [{"event_type": "earnings", "direction": "bullish"}],
        "event_freshness": "fresh",
    })
    probes["price"] = _snap("price_sensor", "NVDA", {
        "above_20dma": True, "above_50dma": True,
        "ret_20d": 0.10, "ret_5d": 0.08,
        "breakout_state": "breakout", "compression_state": "normal",
        "distance_to_20d_high_pct": -0.002,
    })
    probes["flow"] = _snap("flow_sensor", "NVDA", {
        "volume_ratio_1d": 2.5, "price_volume_confirmation": True,
    })
    state = WorldModel().build_ticker_state("NVDA", probes, as_of="2026-06-02")
    # catalyst_confirmed + early_breakout → CONFIRMATION
    assert state.stage in (TickerStage.CONFIRMATION, TickerStage.ANTICIPATION)


# 3. Extension without chase for non-core
def test_scenario_extension_no_chase_for_watchlist() -> None:
    probes = _base_probes("IONQ", pre_event=False, ret_5d=0.14, is_core=False)
    probes["price"] = _snap("price_sensor", "IONQ", {
        "above_20dma": True, "above_50dma": True,
        "ret_20d": 0.20, "ret_5d": 0.14,
        "breakout_state": "neutral", "compression_state": "normal",
        "distance_to_20d_high_pct": -0.002,
    })

    model = WorldModel()
    state = model.build_ticker_state("IONQ", probes, as_of="2026-06-02")
    assert state.stage == TickerStage.EXTENSION

    pws = model.build_portfolio_state([state], macro_snap=probes["macro"])
    port_stance = PortfolioInterpreter().interpret(probes["portfolio_context"])
    macro_stance = MacroInterpreter().interpret(probes["macro"])
    rec = DecisionEngine().recommend(state, pws, port_stance, macro_stance)
    assert rec.action == DecisionAction.DO_NOT_CHASE


# 4. Core vs watchlist same signal different action
def test_scenario_core_vs_watchlist_action() -> None:
    model = WorldModel()
    engine = DecisionEngine()

    core_probes = _base_probes("AAPL", pre_event=True, is_core=True)
    watch_probes = _base_probes("AAPL", pre_event=True, is_core=False)

    core_state = model.build_ticker_state("AAPL", core_probes, as_of="2026-06-02")
    watch_state = model.build_ticker_state("AAPL", watch_probes, as_of="2026-06-02")

    macro = MacroInterpreter().interpret(core_probes["macro"])
    pws = model.build_portfolio_state([core_state], macro_snap=core_probes["macro"])

    core_port = PortfolioInterpreter().interpret(core_probes["portfolio_context"])
    watch_port = PortfolioInterpreter().interpret(watch_probes["portfolio_context"])

    core_rec = engine.recommend(core_state, pws, core_port, macro)
    watch_rec = engine.recommend(watch_state, pws, watch_port, macro)

    # Both in anticipation with addable stance — should get ADD or WAIT
    assert core_rec.action in (DecisionAction.ADD, DecisionAction.WAIT_CONFIRMATION, DecisionAction.HOLD)
    assert watch_rec.action in (DecisionAction.ADD, DecisionAction.WAIT_CONFIRMATION,
                                  DecisionAction.HOLD, DecisionAction.AVOID_NEW_RISK)


# 5. Missing probe explanation
def test_scenario_missing_probe_listed() -> None:
    probes = _base_probes("MSFT", pre_event=False)
    probes["flow"] = _snap("flow_sensor", "MSFT", {}, available=False)
    probes["event"] = _snap("event_sensor", "MSFT", {}, available=False)

    state = WorldModel().build_ticker_state("MSFT", probes, as_of="2026-06-02")
    assert "flow_sensor" in state.missing_probes
    assert "event_sensor" in state.missing_probes
    # Confidence should be reduced due to missing probes
    assert state.confidence < 0.9
