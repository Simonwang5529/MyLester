# tests/test_stage_outcome_evaluator.py
from __future__ import annotations
import pathlib, tempfile
from unittest.mock import MagicMock
import pytest
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_store import WorldModelStore
from mypeice.agents.investment.stage_outcome_evaluator import (
    StageOutcomeEvaluator,
    _score_outcome,
)


def _evaluator() -> tuple[StageOutcomeEvaluator, WorldModelStore]:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "test.db")
    wm_store = WorldModelStore(store=base)

    mock_price_svc = MagicMock()
    mock_price_svc.get_current_price.return_value = {"price": 105.0, "prev_close": 100.0}

    mock_world_model = MagicMock()

    evaluator = StageOutcomeEvaluator(
        wm_store=wm_store,
        price_service=mock_price_svc,
        world_model=mock_world_model,
    )
    return evaluator, wm_store


# ── _score_outcome unit tests ────────────────────────────────────────────────

def test_score_outcome_anticipation_to_confirmation_confirmed() -> None:
    assert _score_outcome("anticipation", "confirmation") == "confirmed"

def test_score_outcome_anticipation_to_anticipation_confirmed() -> None:
    assert _score_outcome("anticipation", "anticipation") == "confirmed"

def test_score_outcome_anticipation_to_extension_confirmed() -> None:
    assert _score_outcome("anticipation", "extension") == "confirmed"

def test_score_outcome_any_to_repair_invalidated() -> None:
    assert _score_outcome("anticipation", "repair") == "invalidated"
    assert _score_outcome("confirmation", "repair") == "invalidated"
    assert _score_outcome("extension", "repair") == "invalidated"

def test_score_outcome_any_to_exhaustion_invalidated() -> None:
    assert _score_outcome("confirmation", "exhaustion") == "invalidated"

def test_score_outcome_stage_unchanged_neutral_confirmed() -> None:
    assert _score_outcome("neutral", "neutral") == "confirmed"

def test_score_outcome_forward_move_drifted() -> None:
    assert _score_outcome("repair", "neutral") == "drifted"

def test_score_outcome_confirmation_to_neutral_drifted() -> None:
    assert _score_outcome("confirmation", "neutral") == "drifted"


# ── integration: evaluate_yesterday ─────────────────────────────────────────

def test_evaluate_yesterday_scores_unscored_analyses() -> None:
    evaluator, wm_store = _evaluator()

    aid = wm_store.save_analysis(
        ticker="NVDA", as_of="2026-06-02", stage="anticipation",
        confidence=0.75, decision="add_small",
        dominant_drivers=["pre_event_window"],
        probes={"price_probe": {"close": 100.0}},
        holding_horizon="swing_core", portfolio_role="core",
    )

    from mypeice.agents.investment.state_models import ProbeSnapshot, TickerStage, TickerWorldState
    mock_state = TickerWorldState(
        ticker="NVDA", as_of="2026-06-03", stage=TickerStage.CONFIRMATION,
        dominant_drivers=["catalyst_confirmed"], supporting_drivers=[],
        conflicting_drivers=[], missing_probes=[], confidence=0.8,
        explanation="catalyst hit", risk_flags=[], portfolio_role="core",
        holding_horizon="swing_core",
    )
    evaluator._world_model.build_ticker_state.return_value = mock_state

    results = evaluator.evaluate_yesterday(
        as_of_yesterday="2026-06-02",
        evaluated_at="2026-06-03",
    )
    assert len(results) == 1
    assert results[0]["outcome"] == "confirmed"
    assert results[0]["ticker"] == "NVDA"
    assert results[0]["stage_then"] == "anticipation"
    assert results[0]["stage_now"] == "confirmation"

    outcomes = wm_store.get_recent_outcomes(days=7)
    assert len(outcomes) == 1
    assert outcomes[0]["outcome"] == "confirmed"


def test_evaluate_yesterday_skips_already_scored() -> None:
    evaluator, wm_store = _evaluator()
    aid = wm_store.save_analysis(
        ticker="MSFT", as_of="2026-06-02", stage="extension",
        confidence=0.5, decision="do_not_chase",
        dominant_drivers=[], probes={},
        holding_horizon="long_term", portfolio_role="core",
    )
    wm_store.save_outcome(
        analysis_id=aid, evaluated_at="2026-06-03",
        stage_then="extension", stage_now="extension",
        outcome="confirmed", delta_price_pct=0.5, notes="",
    )
    results = evaluator.evaluate_yesterday(
        as_of_yesterday="2026-06-02",
        evaluated_at="2026-06-03",
    )
    assert len(results) == 0


def test_evaluate_yesterday_handles_price_service_error() -> None:
    evaluator, wm_store = _evaluator()
    wm_store.save_analysis(
        ticker="TSLA", as_of="2026-06-02", stage="repair",
        confidence=0.3, decision="hold",
        dominant_drivers=[], probes={"price_probe": {"close": 200.0}},
        holding_horizon="long_term", portfolio_role="core",
    )
    evaluator._price_service.get_current_price.side_effect = RuntimeError("network timeout")

    from mypeice.agents.investment.state_models import TickerStage, TickerWorldState
    mock_state = TickerWorldState(
        ticker="TSLA", as_of="2026-06-03", stage=TickerStage.REPAIR,
        dominant_drivers=[], supporting_drivers=[], conflicting_drivers=[],
        missing_probes=[], confidence=0.3, explanation="", risk_flags=[],
        portfolio_role="core", holding_horizon="long_term",
    )
    evaluator._world_model.build_ticker_state.return_value = mock_state

    results = evaluator.evaluate_yesterday(
        as_of_yesterday="2026-06-02",
        evaluated_at="2026-06-03",
    )
    assert len(results) == 1
    assert results[0]["delta_price_pct"] == 0.0


def test_evaluate_yesterday_skips_when_world_model_fails() -> None:
    evaluator, wm_store = _evaluator()
    wm_store.save_analysis(
        ticker="AAPL", as_of="2026-06-02", stage="anticipation",
        confidence=0.7, decision="hold",
        dominant_drivers=[], probes={},
        holding_horizon="swing_core", portfolio_role="core",
    )
    # World model fails completely
    evaluator._world_model.build_ticker_state.side_effect = RuntimeError("model unavailable")

    results = evaluator.evaluate_yesterday(
        as_of_yesterday="2026-06-02",
        evaluated_at="2026-06-03",
    )
    # Should return empty — analysis left unscored for retry
    assert len(results) == 0

    # Analysis must still be unscored (no outcome written)
    still_unscored = wm_store.get_unscored_analyses(before_date="2026-06-03")
    assert len(still_unscored) == 1


# ── _eval_pnl and _eval_event_judgment unit tests ───────────────────────────

from mypeice.agents.investment.stage_outcome_evaluator import _eval_event_judgment, _eval_pnl


def test_eval_pnl_add_positive() -> None:
    assert _eval_pnl("add", 3.5) == 3.5

def test_eval_pnl_trim_none() -> None:
    assert _eval_pnl("trim", 3.5) is None

def test_eval_pnl_hold_returns_delta() -> None:
    assert _eval_pnl("hold", -1.2) == -1.2

def test_eval_pnl_empty_decision_none() -> None:
    assert _eval_pnl("", 2.0) is None

def test_eval_event_judgment_no_events_returns_none() -> None:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "t.db")
    wm_store = WorldModelStore(store=base)
    result = _eval_event_judgment([], 2.0, wm_store, "2026-06-02")
    assert result is None

def test_eval_event_judgment_bullish_positive_delta_true() -> None:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "t.db")
    wm_store = WorldModelStore(store=base)
    eid, _ = wm_store.save_interpreted_event(
        as_of="2026-06-02", event_type="earnings", affected_tickers=["NVDA"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="NVDA beats", source_url="", raw_json={},
    )
    result = _eval_event_judgment([eid], 4.0, wm_store, "2026-06-02")
    assert result is True

def test_eval_event_judgment_bearish_positive_delta_false() -> None:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "t.db")
    wm_store = WorldModelStore(store=base)
    eid, _ = wm_store.save_interpreted_event(
        as_of="2026-06-02", event_type="macro_rates", affected_tickers=["QQQ"],
        direction="bearish", confidence="medium", time_horizon="1-2w",
        money_type="institutional", expected_mechanism="sector_rotation",
        invalidators=[], source_title="Fed hikes", source_url="", raw_json={},
    )
    result = _eval_event_judgment([eid], 1.5, wm_store, "2026-06-02")
    assert result is False
