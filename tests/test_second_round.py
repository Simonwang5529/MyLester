from __future__ import annotations
from unittest.mock import MagicMock
import pytest
from mypeice.agents.investment.broker_integration import BrokerIntegrationAgent
from mypeice.agents.investment.brokers.mock import MockBrokerClient
from mypeice.agents.investment.portfolio import PortfolioService
from mypeice.agents.investment.storage import InvestmentStore


def _make_store() -> InvestmentStore:
    import tempfile, pathlib
    d = tempfile.mkdtemp()
    return InvestmentStore(db_path=pathlib.Path(d) / "test.db")


def test_broker_sync_preserves_existing_buy_date() -> None:
    store = _make_store()
    port_svc = PortfolioService(store=store)

    # Pre-seed a position with a historical buy_date (bought 18 months ago)
    port_svc.set_position(
        ticker="NVDA", shares=10.0, avg_cost=150.0,
        buy_date="2024-12-01",
    )
    original = port_svc.get_positions()
    assert original[0]["buy_date"] == "2024-12-01"

    # Set up broker agent with the same store
    broker_client = MockBrokerClient()
    agent = BrokerIntegrationAgent(
        client=broker_client,
        store=store,
        portfolio_service=port_svc,
    )

    # Inject a fake broker position row for the same ticker with today's sync date
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO broker_positions "
            "(broker, account_id_hash, ticker, quantity, average_cost, market_value, "
            "unrealized_pnl, unrealized_pnl_pct, asset_type, synced_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("mock", "acc1", "NVDA", 10.0, 150.0, 1500.0, 0.0, 0.0, "EQUITY", "2026-06-02T10:00:00"),
        )

    agent.reconcile_to_portfolio()

    after = {p["ticker"]: p for p in port_svc.get_positions()}
    # buy_date must NOT be overwritten with today's sync date
    assert after["NVDA"]["buy_date"] == "2024-12-01", (
        f"buy_date was overwritten: got {after['NVDA']['buy_date']!r}, expected '2024-12-01'"
    )


def test_broker_sync_new_position_uses_sync_date() -> None:
    """A brand-new position (never in DB) may legitimately use sync date."""
    store = _make_store()
    port_svc = PortfolioService(store=store)
    broker_client = MockBrokerClient()
    agent = BrokerIntegrationAgent(
        client=broker_client, store=store, portfolio_service=port_svc,
    )
    with store.connect() as conn:
        conn.execute(
            "INSERT INTO broker_positions "
            "(broker, account_id_hash, ticker, quantity, average_cost, market_value, "
            "unrealized_pnl, unrealized_pnl_pct, asset_type, synced_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("mock", "acc1", "AAPL", 5.0, 200.0, 1000.0, 0.0, 0.0, "EQUITY", "2026-06-02T10:00:00"),
        )
    agent.reconcile_to_portfolio()
    after = {p["ticker"]: p for p in port_svc.get_positions()}
    assert "AAPL" in after
    assert after["AAPL"]["buy_date"] == "2026-06-02"


# R2-T2: State models expansion tests
from mypeice.agents.investment.state_models import (
    DecisionAttribution, TickerWorldState, TickerStage,
)


def test_ticker_world_state_holding_horizon_defaults_to_not_held() -> None:
    state = TickerWorldState(
        ticker="AAPL", as_of="2026-06-02", stage=TickerStage.ANTICIPATION,
        dominant_drivers=[], supporting_drivers=[], conflicting_drivers=[],
        missing_probes=[], confidence=0.7, explanation="test",
        risk_flags=[], portfolio_role="core",
    )
    assert state.holding_horizon == "not_held"


def test_ticker_world_state_accepts_holding_horizon() -> None:
    state = TickerWorldState(
        ticker="NVDA", as_of="2026-06-02", stage=TickerStage.EXTENSION,
        dominant_drivers=["overextended"], supporting_drivers=[], conflicting_drivers=[],
        missing_probes=[], confidence=0.6, explanation="test",
        risk_flags=[], portfolio_role="core", holding_horizon="long_term",
    )
    assert state.holding_horizon == "long_term"


def test_ticker_world_state_probes_defaults_empty() -> None:
    state = TickerWorldState(
        ticker="MSFT", as_of="2026-06-02", stage=TickerStage.NEUTRAL,
        dominant_drivers=[], supporting_drivers=[], conflicting_drivers=[],
        missing_probes=[], confidence=0.5, explanation="test",
        risk_flags=[], portfolio_role="core",
    )
    assert state.probes == {}


def test_decision_attribution_fields() -> None:
    attr = DecisionAttribution(
        ticker="AAPL", as_of="2026-06-02",
        why_now="WWDC window open, 10 days to event, price above 20dma.",
        why_not_more_aggressive="Macro cautious; no volume confirmation yet.",
        what_confirms="Gap up on earnings day with vol > 2x avg.",
        what_invalidates="Price breaks 20dma on above-avg volume.",
    )
    assert attr.ticker == "AAPL"
    assert "WWDC" in attr.why_now
    assert len(attr.what_confirms) > 10
    assert len(attr.what_invalidates) > 10


# R2-T3: expectation_sensor anticipation_score tests
from mypeice.agents.investment.sensors.expectation_sensor import ExpectationSensor


def test_anticipation_score_building_pressure() -> None:
    # 5 days to earnings — days_until <= 7 → score = 0.8
    earnings_svc = MagicMock()
    earnings_svc.get_earnings_date.return_value = {
        "ticker": "AAPL", "next_earnings": "2026-06-07",
        "days_until": 5, "skip_earnings": False,
    }
    snap = ExpectationSensor(earnings_service=earnings_svc).observe("AAPL")
    assert snap.data["pre_event_window_active"] is True
    assert snap.data["anticipation_score"] == pytest.approx(0.8, abs=0.01)


def test_anticipation_score_pre_event_neutral_pressure() -> None:
    # 15 days to earnings — 7 < days_until <= 21 → score = 0.5
    earnings_svc = MagicMock()
    earnings_svc.get_earnings_date.return_value = {
        "ticker": "AAPL", "next_earnings": "2026-06-17",
        "days_until": 15, "skip_earnings": False,
    }
    snap = ExpectationSensor(earnings_service=earnings_svc).observe("AAPL")
    assert snap.data["anticipation_score"] == pytest.approx(0.5, abs=0.01)


def test_anticipation_score_post_earnings_drift() -> None:
    # Post-earnings drift → score = 0.3
    earnings_svc = MagicMock()
    earnings_svc.get_earnings_date.return_value = {
        "ticker": "AAPL", "next_earnings": None, "days_until": None,
        "skip_earnings": False, "days_since_last_earnings": 4,
    }
    snap = ExpectationSensor(earnings_service=earnings_svc).observe("AAPL")
    assert snap.data["post_earnings_drift_window"] is True
    assert snap.data["post_earnings_drift_active"] is True
    assert snap.data["anticipation_score"] == pytest.approx(0.3, abs=0.01)


def test_anticipation_score_zero_when_no_event() -> None:
    # 90 days away — no window → score = 0.0
    earnings_svc = MagicMock()
    earnings_svc.get_earnings_date.return_value = {
        "ticker": "AAPL", "next_earnings": "2026-09-01",
        "days_until": 90, "skip_earnings": False,
    }
    snap = ExpectationSensor(earnings_service=earnings_svc).observe("AAPL")
    assert snap.data["anticipation_score"] == 0.0
    assert snap.data["pre_event_window_active"] is False


# ── R2-T4: holding_horizon and probes ──────────────────────────────────────
from mypeice.agents.investment.state_models import ProbeSnapshot
from mypeice.agents.investment.world_model import WorldModel


def _make_full_probes(ticker: str, holding_days: int = 400) -> dict:
    def s(probe, data, available=True):
        return ProbeSnapshot(probe_name=probe, ticker=ticker,
                             as_of="2026-06-02", data=data, available=available)
    return {
        "price": s("price_sensor", {"above_20dma": True, "above_50dma": True,
                                    "ret_20d": 0.06, "ret_5d": 0.03,
                                    "breakout_state": "neutral", "compression_state": "normal",
                                    "distance_to_20d_high_pct": -0.04}),
        "flow": s("flow_sensor", {"volume_ratio_1d": 1.1, "price_volume_confirmation": True}),
        "expectation": s("expectation_sensor", {
            "pre_event_window_active": True, "expectation_pressure": "building",
            "post_earnings_drift_window": False, "anticipation_score": 0.8,
        }),
        "portfolio_context": s("portfolio_context_sensor", {
            "can_add_risk": True, "must_reduce_risk": False, "is_core_holding": True,
            "weight_vs_target": -0.03, "pnl_cushion_pct": 12.0,
            "position_role": "core", "current_weight": 0.22,
            "holding_days": holding_days,
        }),
        "event": s("event_sensor", {"active_events": [], "event_freshness": "stale"}),
        "macro": s("macro_sensor", {"macro_regime": "risk_on", "days_to_fomc": 25,
                                     "days_to_cpi": 12, "yield_headwind_flag": False}),
    }


def test_world_model_holding_horizon_long_term() -> None:
    probes = _make_full_probes("NVDA", holding_days=400)
    state = WorldModel().build_ticker_state("NVDA", probes, as_of="2026-06-02")
    assert state.holding_horizon == "long_term"


def test_world_model_holding_horizon_short_term() -> None:
    probes = _make_full_probes("IONQ", holding_days=30)
    state = WorldModel().build_ticker_state("IONQ", probes, as_of="2026-06-02")
    assert state.holding_horizon == "short_term"


def test_world_model_probes_all_six_keys() -> None:
    probes = _make_full_probes("AAPL")
    state = WorldModel().build_ticker_state("AAPL", probes, as_of="2026-06-02")
    for key in ("price_probe", "flow_probe", "expectation_probe",
                "portfolio_probe", "event_probe", "macro_probe"):
        assert key in state.probes, f"Missing probe key: {key}"


def test_world_model_probes_contain_anticipation_score() -> None:
    probes = _make_full_probes("AAPL")
    state = WorldModel().build_ticker_state("AAPL", probes, as_of="2026-06-02")
    assert state.probes["expectation_probe"]["anticipation_score"] == 0.8


# R2-T5: DecisionEngine.generate_attribution and generate_replay_warning
from mypeice.agents.investment.state_models import (
    DecisionAction, PortfolioWorldState, TickerStage, TickerWorldState,
    DecisionAttribution,
)
from mypeice.agents.investment.decision_engine import DecisionEngine


def _ts(stage: TickerStage, role: str = "core", pnl: float = 15.0,
        horizon: str = "swing_core", conflicting: list | None = None,
        risk_flags: list | None = None) -> TickerWorldState:
    return TickerWorldState(
        ticker="AAPL", as_of="2026-06-02", stage=stage,
        dominant_drivers=["pre_event_window"], supporting_drivers=["macro_tailwind"],
        conflicting_drivers=conflicting or [], missing_probes=[],
        confidence=0.7, explanation="test",
        risk_flags=risk_flags or [], portfolio_role=role,
        holding_horizon=horizon,
        probes={"portfolio_probe": {"pnl_cushion_pct": pnl}},
    )


def _ps(regime: str = "risk_on") -> PortfolioWorldState:
    return PortfolioWorldState(
        as_of="2026-06-02", market_regime=regime, portfolio_heat=0.2,
        core_holdings_health="healthy", crowding_risk="low",
        gross_add_risk_budget=0.15, top_watchouts=[], best_add_candidates=[],
    )


def test_attribution_returns_decision_attribution_instance() -> None:
    attr = DecisionEngine().generate_attribution(
        _ts(TickerStage.ANTICIPATION), _ps(), "addable", "tailwind"
    )
    assert isinstance(attr, DecisionAttribution)
    assert attr.ticker == "AAPL"


def test_attribution_why_now_mentions_stage() -> None:
    attr = DecisionEngine().generate_attribution(
        _ts(TickerStage.ANTICIPATION), _ps(), "addable", "tailwind"
    )
    assert len(attr.why_now) > 10
    # why_now must mention stage or driver
    assert "anticipation" in attr.why_now.lower() or "pre_event" in attr.why_now.lower()


def test_attribution_why_not_mentions_conflict_or_macro() -> None:
    attr = DecisionEngine().generate_attribution(
        _ts(TickerStage.ANTICIPATION, conflicting=["macro_headwind"]),
        _ps("cautious"), "addable", "neutral",
    )
    text = attr.why_not_more_aggressive.lower()
    assert "macro" in text or "neutral" in text or "conflict" in text


def test_replay_warning_flags_extension_add() -> None:
    ts = _ts(TickerStage.EXTENSION, risk_flags=["overextension_risk"])
    warning = DecisionEngine().generate_replay_warning(ts, DecisionAction.ADD)
    assert warning["review_warning"] is True
    assert warning["known_mistake_pattern"] is not None
    assert len(warning["known_mistake_pattern"]) > 20


def test_replay_warning_safe_for_hold() -> None:
    ts = _ts(TickerStage.ANTICIPATION)
    warning = DecisionEngine().generate_replay_warning(ts, DecisionAction.HOLD)
    assert warning["review_warning"] is False
    assert warning["known_mistake_pattern"] is None
    assert warning["similar_past_case_count"] == 0


# R2-T6: get_live_positions world model enrichment tests
from unittest.mock import MagicMock
from mypeice.agents.investment.trading_desk import TradingDeskService
from mypeice.agents.investment.state_models import TickerStage, TickerWorldState


def _make_world_states(ticker: str, stage: TickerStage) -> dict:
    return {
        ticker: TickerWorldState(
            ticker=ticker, as_of="2026-06-02", stage=stage,
            dominant_drivers=["pre_event_window"], supporting_drivers=["macro_tailwind"],
            conflicting_drivers=[], missing_probes=[], confidence=0.7,
            explanation="test", risk_flags=[], portfolio_role="core",
            holding_horizon="swing_core",
            probes={
                "price_probe": {"above_20dma": True, "ret_5d": 0.03},
                "expectation_probe": {"anticipation_score": 0.8, "pre_event_window_active": True},
            },
        )
    }


def test_live_positions_include_stage_when_world_states_provided() -> None:
    mock_portfolio = MagicMock()
    mock_portfolio.get_portfolio.return_value = [{
        "ticker": "NVDA", "shares": 2.0, "avg_cost": 200.0,
        "current_price": 220.0, "holding_days": 90,
    }]
    mock_broker = MagicMock()
    desk = TradingDeskService(portfolio_service=mock_portfolio, broker_agent=mock_broker)
    desk._fetch_price_data = MagicMock(return_value={
        "NVDA": {"price": 220.0, "change_pct": 1.5, "volume": 50_000_000, "avg_volume": 40_000_000}
    })
    desk._get_short_term_trend = MagicMock(return_value={"available": False})
    desk._get_avg_volume = MagicMock(return_value=40_000_000)

    world_states = _make_world_states("NVDA", TickerStage.ANTICIPATION)
    positions = desk.get_live_positions(world_states=world_states)

    assert len(positions) == 1
    pos = positions[0]
    assert pos["stage"] == "anticipation"
    assert pos["dominant_drivers"] == ["pre_event_window"]
    assert pos["portfolio_role"] == "core"
    assert pos["holding_horizon_wm"] == "swing_core"
    assert "price_probe" in pos
    assert "expectation_probe" in pos
    assert pos["expectation_probe"]["anticipation_score"] == 0.8


def test_live_positions_without_world_states_has_no_stage() -> None:
    mock_portfolio = MagicMock()
    mock_portfolio.get_portfolio.return_value = [{
        "ticker": "MSFT", "shares": 5.0, "avg_cost": 300.0,
        "current_price": 310.0, "holding_days": 200,
    }]
    mock_broker = MagicMock()
    desk = TradingDeskService(portfolio_service=mock_portfolio, broker_agent=mock_broker)
    desk._fetch_price_data = MagicMock(return_value={
        "MSFT": {"price": 310.0, "change_pct": 0.5, "volume": 20_000_000, "avg_volume": 25_000_000}
    })
    desk._get_short_term_trend = MagicMock(return_value={"available": False})
    desk._get_avg_volume = MagicMock(return_value=25_000_000)

    positions = desk.get_live_positions()  # no world_states

    assert len(positions) == 1
    assert "stage" not in positions[0]  # world model fields absent when not provided


# R2-T7: _build_world_model_action_items tests
from mypeice.agents.investment.weekly_plan import _build_world_model_action_items
from mypeice.agents.investment.state_models import (
    TickerStage, TickerWorldState, PortfolioWorldState,
)


def _wm_state(ticker: str, stage: TickerStage, role: str = "core") -> TickerWorldState:
    return TickerWorldState(
        ticker=ticker, as_of="2026-06-02", stage=stage,
        dominant_drivers=["pre_event_window"], supporting_drivers=[],
        conflicting_drivers=[], missing_probes=[], confidence=0.7,
        explanation="test", risk_flags=[], portfolio_role=role,
        holding_horizon="swing_core",
    )


def _pws() -> PortfolioWorldState:
    return PortfolioWorldState(
        as_of="2026-06-02", market_regime="risk_on", portfolio_heat=0.2,
        core_holdings_health="healthy", crowding_risk="low",
        gross_add_risk_budget=0.15, top_watchouts=[], best_add_candidates=[],
    )


def test_wm_action_items_anticipation_high_priority() -> None:
    states = {"AAPL": _wm_state("AAPL", TickerStage.ANTICIPATION)}
    items = _build_world_model_action_items(states, _pws())
    aapl = [i for i in items if i.get("ticker") == "AAPL"]
    assert len(aapl) == 1
    assert aapl[0]["priority"] == "high"
    assert aapl[0]["stage"] == "anticipation"
    assert aapl[0]["world_model_driven"] is True


def test_wm_action_items_extension_is_watch_not_buy() -> None:
    states = {"NVDA": _wm_state("NVDA", TickerStage.EXTENSION)}
    items = _build_world_model_action_items(states, _pws())
    nvda = [i for i in items if i.get("ticker") == "NVDA"]
    assert len(nvda) == 1
    assert nvda[0]["priority"] == "watch"
    assert "do not chase" in nvda[0]["action"].lower()


def test_wm_action_items_exhaustion_is_risk() -> None:
    states = {"MSFT": _wm_state("MSFT", TickerStage.EXHAUSTION)}
    items = _build_world_model_action_items(states, _pws())
    msft = [i for i in items if i.get("ticker") == "MSFT"]
    assert len(msft) == 1
    assert msft[0]["priority"] == "risk"


def test_wm_action_items_reason_contains_drivers() -> None:
    states = {"GOOGL": _wm_state("GOOGL", TickerStage.ANTICIPATION)}
    items = _build_world_model_action_items(states, _pws())
    googl = [i for i in items if i.get("ticker") == "GOOGL"][0]
    assert "pre_event_window" in googl["reason"]
    assert "dominant_drivers" in googl
    assert googl["dominant_drivers"] == ["pre_event_window"]


# R2-T8: Alpha-lab evidence binding tests
from mypeice.agents.investment.alpha_radar import _build_evidence_prompt_section


def test_evidence_prompt_includes_price_structure() -> None:
    candidate = {
        "ticker": "IONQ",
        "breakout_state": "breakout",
        "compression_state": "normal",
        "volume_ratio": 2.3,
        "price_volume_confirmation": True,
        "extension_risk": 30.0,
        "has_catalyst": True,
        "near_breakout": True,
    }
    section = _build_evidence_prompt_section(candidate)
    assert "breakout" in section.lower()
    assert "2.3" in section
    assert "volume" in section.lower()


def test_evidence_prompt_flags_missing_volume_confirmation() -> None:
    candidate = {
        "ticker": "XYZ",
        "breakout_state": "neutral",
        "volume_ratio": 0.8,
        "price_volume_confirmation": False,
        "extension_risk": 40.0,
        "has_catalyst": False,
        "near_breakout": False,
    }
    section = _build_evidence_prompt_section(candidate)
    # must mention low volume or lack of confirmation
    assert "0.8" in section or "no volume" in section.lower() or "skeptic" in section.lower()


def test_evidence_prompt_flags_high_extension_risk() -> None:
    candidate = {
        "ticker": "XYZ",
        "breakout_state": "neutral",
        "volume_ratio": 1.5,
        "price_volume_confirmation": True,
        "extension_risk": 75.0,
        "has_catalyst": False,
        "near_breakout": False,
    }
    section = _build_evidence_prompt_section(candidate)
    # must mention late-stage or the 75% value
    assert "75" in section or "late-stage" in section.lower() or "late stage" in section.lower()


# R2-T9 & R2-T10: Final scenario tests for extension and replay warning
from mypeice.agents.investment.interpreters.macro_interpreter import MacroInterpreter
from mypeice.agents.investment.interpreters.portfolio_interpreter import PortfolioInterpreter


def _extension_probes(ticker: str) -> dict:
    """Simulate a position that has run up 14% in 5 days — extension territory."""
    def s(probe, data, available=True):
        return ProbeSnapshot(probe_name=probe, ticker=ticker,
                             as_of="2026-06-02", data=data, available=available)
    return {
        "price": s("price_sensor", {"above_20dma": True, "above_50dma": True,
                                    "ret_20d": 0.18, "ret_5d": 0.14,
                                    "breakout_state": "neutral", "compression_state": "normal",
                                    "distance_to_20d_high_pct": -0.002}),
        "flow": s("flow_sensor", {"volume_ratio_1d": 0.85, "price_volume_confirmation": False}),
        "expectation": s("expectation_sensor", {
            "pre_event_window_active": False, "expectation_pressure": "neutral",
            "post_earnings_drift_window": False, "anticipation_score": 0.0,
        }),
        "portfolio_context": s("portfolio_context_sensor", {
            "can_add_risk": True, "must_reduce_risk": False, "is_core_holding": False,
            "weight_vs_target": 0.0, "pnl_cushion_pct": 20.0,
            "position_role": "watchlist", "current_weight": 0.03, "holding_days": 30,
        }),
        "event": s("event_sensor", {"active_events": [], "event_freshness": "stale"}),
        "macro": s("macro_sensor", {"macro_regime": "risk_on", "days_to_fomc": 20,
                                     "days_to_cpi": 10, "yield_headwind_flag": False}),
    }


def test_scenario_extension_recommendation_never_add() -> None:
    """Checklist item 3: recommendation must be DO_NOT_CHASE/HOLD_WATCH for extension, not ADD."""
    model = WorldModel()
    engine = DecisionEngine()
    probes = _extension_probes("IONQ")

    state = model.build_ticker_state("IONQ", probes, as_of="2026-06-02")
    assert state.stage == TickerStage.EXTENSION, f"Expected EXTENSION, got {state.stage}"

    pws = model.build_portfolio_state([state], macro_snap=probes["macro"])
    port_stance = PortfolioInterpreter().interpret(probes["portfolio_context"])
    macro_stance = MacroInterpreter().interpret(probes["macro"])
    rec = engine.recommend(state, pws, port_stance, macro_stance)

    assert rec.action not in (DecisionAction.ADD, DecisionAction.ADD_SMALL), (
        f"Should not ADD to extended position, got {rec.action}"
    )
    assert rec.action in (
        DecisionAction.DO_NOT_CHASE, DecisionAction.HOLD_WATCH, DecisionAction.HOLD
    )


def test_scenario_replay_warning_on_extension_add() -> None:
    """Checklist item 9: replay system flags chase on extension+add combo."""
    engine = DecisionEngine()
    ts = TickerWorldState(
        ticker="IONQ", as_of="2026-06-02", stage=TickerStage.EXTENSION,
        dominant_drivers=["overextended"], supporting_drivers=[],
        conflicting_drivers=[], missing_probes=[], confidence=0.5,
        explanation="test", risk_flags=["overextension_risk"],
        portfolio_role="watchlist", holding_horizon="short_term",
    )
    warning = engine.generate_replay_warning(ts, DecisionAction.ADD)
    assert warning["review_warning"] is True
    assert warning["known_mistake_pattern"] is not None
    # The warning text must be substantive — not a generic sentence
    assert len(warning["known_mistake_pattern"]) > 20
    assert (
        "chase" in warning["known_mistake_pattern"].lower()
        or "extend" in warning["known_mistake_pattern"].lower()
        or "peak" in warning["known_mistake_pattern"].lower()
    )
