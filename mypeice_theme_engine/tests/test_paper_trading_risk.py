import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from paper_trading_risk import (
    assess_drawdown_level,
    check_drawdown_risk,
    check_exposure_jump,
    check_price_validity,
    check_shadow_verdict,
    check_weight_sum,
    run_all_risk_checks,
)


def test_drawdown_level_ok():
    assert assess_drawdown_level(-9.9) == "OK"
    assert assess_drawdown_level(0.0) == "OK"


def test_drawdown_level_warning():
    assert assess_drawdown_level(-10.0) == "WARNING"
    assert assess_drawdown_level(-14.9) == "WARNING"


def test_drawdown_level_risk_review():
    assert assess_drawdown_level(-15.0) == "PAPER_RISK_REVIEW"
    assert assess_drawdown_level(-19.9) == "PAPER_RISK_REVIEW"


def test_drawdown_level_stop():
    assert assess_drawdown_level(-20.0) == "PAPER_STOP_CONDITION"
    assert assess_drawdown_level(-30.0) == "PAPER_STOP_CONDITION"


def test_shadow_verdict_valid_states_not_blocked():
    for state in ("FULL", "REDUCED", "CASH", "REENTRY"):
        blocked, event = check_shadow_verdict(state, "2026-06-09")
        assert not blocked
        assert event is None


def test_shadow_verdict_invalid_state_blocks():
    blocked, event = check_shadow_verdict("UNKNOWN", "2026-06-09")
    assert blocked
    assert event is not None
    assert event.event_type == "INVALID_SHADOW_VERDICT"
    assert event.severity == "BLOCK"
    assert event.blocked is True


def test_price_validity_all_present_not_blocked():
    prices = {"NVDA": 150.0, "AMD": 80.0}
    blocked, events = check_price_validity(prices, ["NVDA", "AMD"], "2026-06-09")
    assert not blocked
    assert events == []


def test_price_validity_missing_ticker_blocks():
    prices = {"NVDA": 150.0}
    blocked, events = check_price_validity(prices, ["NVDA", "AMD"], "2026-06-09")
    assert blocked
    assert len(events) == 1
    assert events[0].event_type == "MISSING_PRICE"
    assert events[0].blocked is True


def test_price_validity_zero_price_blocks():
    prices = {"NVDA": 150.0, "AMD": 0.0}
    blocked, events = check_price_validity(prices, ["NVDA", "AMD"], "2026-06-09")
    assert blocked
    assert events[0].event_type == "MISSING_PRICE"


def test_price_validity_stale_price_blocks():
    prices = {"NVDA": 150.0, "AMD": 80.0}
    prev = {"NVDA": 150.0, "AMD": 80.0}
    blocked, events = check_price_validity(
        prices, ["NVDA", "AMD"], "2026-06-09", prev_prices=prev
    )
    assert blocked
    assert any(e.event_type == "STALE_PRICE" for e in events)


def test_price_validity_no_stale_check_on_day_0():
    prices = {"NVDA": 150.0}
    blocked, events = check_price_validity(
        prices, ["NVDA"], "2026-06-09", prev_prices=None
    )
    assert not blocked
    assert events == []


def test_weight_sum_ok():
    weights = {"NVDA": 0.25, "AMD": 0.25, "AVGO": 0.25, "AAPL": 0.25}
    blocked, event = check_weight_sum(weights, 1.0, "2026-06-09")
    assert not blocked
    assert event is None


def test_weight_sum_failure_blocks():
    weights = {"NVDA": 0.25, "AMD": 0.25}
    blocked, event = check_weight_sum(weights, 1.0, "2026-06-09", tolerance=0.01)
    assert blocked
    assert event is not None
    assert event.event_type == "WEIGHT_SUM_FAILURE"


def test_weight_sum_within_tolerance_ok():
    weights = {"NVDA": 0.500, "AMD": 0.501}
    blocked, event = check_weight_sum(weights, 1.0, "2026-06-09", tolerance=0.01)
    assert not blocked
    assert event is None


def test_exposure_jump_small_not_flagged():
    blocked, event = check_exposure_jump(1.0, 0.8, "2026-06-09", threshold_pp=0.25)
    assert not blocked
    assert event is None


def test_exposure_jump_large_flagged():
    blocked, event = check_exposure_jump(1.0, 0.5, "2026-06-09", threshold_pp=0.25)
    assert blocked
    assert event is not None
    assert event.event_type == "EXPOSURE_JUMP"
    assert event.blocked is False


def test_exposure_jump_exactly_at_threshold_not_flagged():
    blocked, event = check_exposure_jump(1.0, 0.75, "2026-06-09", threshold_pp=0.25)
    assert not blocked
    assert event is None


def test_drawdown_risk_no_events_when_ok():
    events = check_drawdown_risk(-5.0, "2026-06-09")
    assert events == []


def test_drawdown_risk_warning_event():
    events = check_drawdown_risk(-10.0, "2026-06-09")
    assert len(events) == 1
    assert events[0].event_type == "DRAWDOWN_WARNING"
    assert events[0].blocked is False


def test_drawdown_risk_review_event():
    events = check_drawdown_risk(-15.0, "2026-06-09")
    assert len(events) == 1
    assert events[0].event_type == "DRAWDOWN_RISK_REVIEW"


def test_drawdown_stop_event():
    events = check_drawdown_risk(-20.0, "2026-06-09")
    assert len(events) == 1
    assert events[0].event_type == "DRAWDOWN_STOP"
    assert events[0].severity == "STOP"


def test_run_all_checks_clean_day():
    prices = {"NVDA": 150.0, "AMD": 80.0}
    weights = {"NVDA": 0.375, "AMD": 0.375}
    blocked, manual_review, events = run_all_risk_checks(
        date_str="2026-06-09",
        risk_state="REDUCED",
        prices=prices,
        required_tickers=["NVDA", "AMD"],
        weights=weights,
        target_exposure=0.75,
        prev_exposure=0.75,
        paper_drawdown_pct=-5.0,
    )
    assert not blocked
    assert not manual_review
    assert events == []


def test_run_all_checks_missing_price_blocks():
    prices = {"NVDA": 150.0}
    weights = {"NVDA": 0.375, "AMD": 0.375}
    blocked, manual_review, events = run_all_risk_checks(
        date_str="2026-06-09",
        risk_state="FULL",
        prices=prices,
        required_tickers=["NVDA", "AMD"],
        weights=weights,
        target_exposure=0.75,
        prev_exposure=0.75,
        paper_drawdown_pct=-5.0,
    )
    assert blocked
    assert not manual_review
    assert any(e.event_type == "MISSING_PRICE" for e in events)


def test_run_all_checks_large_jump_manual_review():
    prices = {"NVDA": 150.0, "AMD": 80.0}
    weights = {"NVDA": 0.0, "AMD": 0.0}
    blocked, manual_review, events = run_all_risk_checks(
        date_str="2026-06-09",
        risk_state="CASH",
        prices=prices,
        required_tickers=["NVDA", "AMD"],
        weights=weights,
        target_exposure=0.0,
        prev_exposure=1.0,
        paper_drawdown_pct=-5.0,
        exposure_jump_threshold_pp=0.25,
    )
    assert not blocked
    assert manual_review
    assert any(e.event_type == "EXPOSURE_JUMP" for e in events)


def test_run_all_checks_drawdown_risk_review_triggers_manual():
    prices = {"NVDA": 150.0}
    weights = {"NVDA": 1.0}
    blocked, manual_review, events = run_all_risk_checks(
        date_str="2026-06-09",
        risk_state="FULL",
        prices=prices,
        required_tickers=["NVDA"],
        weights=weights,
        target_exposure=1.0,
        prev_exposure=1.0,
        paper_drawdown_pct=-15.0,
    )
    assert not blocked
    assert manual_review
    assert any(e.event_type == "DRAWDOWN_RISK_REVIEW" for e in events)
