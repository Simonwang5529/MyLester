from __future__ import annotations

from mypeice.agents.investment.execution_qualification import qualify_execution


def test_execution_qualification_keeps_risk_block_as_watch_only() -> None:
    result = qualify_execution(
        ticker="SNOW",
        as_of="2026-06-10",
        risk_output={
            "risk_verdict": "blocked",
            "risk_blocked": True,
            "risk_block_reason": "earnings_risk",
            "risk_touchability": "do_not_touch",
        },
        execution_inputs={
            "planned_amount": 500.0,
            "allocation_planned_amount": 500.0,
            "distance_to_upper_pct": 1.2,
        },
    )

    assert result["execution_status"] == "watch_only"
    assert result["actionable_today"] is False
    assert result["entry_status"] == "watch_only"
    assert result["entry_block_reason"] == "earnings_risk"
    assert result["planned_amount"] == 0.0


def test_execution_qualification_waits_when_price_is_too_far_from_zone() -> None:
    result = qualify_execution(
        ticker="PLTR",
        as_of="2026-06-10",
        risk_output={
            "risk_verdict": "allowed",
            "risk_blocked": False,
            "risk_block_reason": None,
            "risk_touchability": "touch_allowed",
            "risk_exposure_cap": None,
        },
        execution_inputs={
            "planned_amount": 600.0,
            "allocation_planned_amount": 600.0,
            "entry_zone": {"type": "scale_in_zone", "lower": 95.0, "upper": 100.0},
            "distance_to_upper_pct": 7.5,
        },
    )

    assert result["execution_status"] == "wait_pullback"
    assert result["actionable_today"] is False
    assert result["entry_status"] == "watch_only"
    assert result["entry_block_reason"] == "entry_zone_too_far"
    assert result["planned_amount"] == 0.0


def test_execution_qualification_applies_restricted_risk_cap_to_ready_setup() -> None:
    result = qualify_execution(
        ticker="NVDA",
        as_of="2026-06-10",
        risk_output={
            "risk_verdict": "restricted",
            "risk_blocked": False,
            "risk_block_reason": None,
            "risk_touchability": "touch_with_cap",
            "risk_exposure_cap": 0.005,
        },
        execution_inputs={
            "planned_amount": 1000.0,
            "allocation_planned_amount": 1000.0,
            "entry_zone": {"type": "scale_in_zone", "lower": 195.0, "upper": 200.0},
            "distance_to_upper_pct": 1.5,
            "account_value": 100_000.0,
            "first_tranche_pct": 0.25,
        },
    )

    assert result["execution_status"] == "ready_now"
    assert result["actionable_today"] is True
    assert result["entry_status"] == "buy_now"
    assert result["planned_amount"] == 500.0
    assert result["first_tranche_amount"] == 125.0


def test_execution_qualification_allows_clean_ready_setup() -> None:
    result = qualify_execution(
        ticker="AMZN",
        as_of="2026-06-10",
        risk_output={
            "risk_verdict": "allowed",
            "risk_blocked": False,
            "risk_block_reason": None,
            "risk_touchability": "touch_allowed",
            "risk_exposure_cap": None,
        },
        execution_inputs={
            "planned_amount": 800.0,
            "allocation_planned_amount": 800.0,
            "entry_zone": {"type": "scale_in_zone", "lower": 170.0, "upper": 175.0},
            "distance_to_upper_pct": 1.8,
            "first_tranche_pct": 0.35,
        },
    )

    assert result["execution_status"] == "ready_now"
    assert result["actionable_today"] is True
    assert result["entry_status"] == "buy_now"
    assert result["planned_amount"] == 800.0
    assert result["first_tranche_amount"] == 280.0


def test_execution_qualification_caps_daily_active_profit_as_small_tactical_trade() -> None:
    result = qualify_execution(
        ticker="META",
        as_of="2026-06-10",
        risk_output={
            "risk_verdict": "allowed",
            "risk_blocked": False,
            "risk_block_reason": None,
            "risk_touchability": "touch_allowed",
            "risk_exposure_cap": None,
            "opportunity_mode": "DAILY_ACTIVE_PROFIT",
            "opportunity_mode_eligible": True,
        },
        execution_inputs={
            "planned_amount": 1200.0,
            "allocation_planned_amount": 1200.0,
            "entry_zone": {"type": "scale_in_zone", "lower": 195.0, "upper": 200.0},
            "distance_to_upper_pct": 1.5,
            "account_value": 100_000.0,
            "first_tranche_pct": 0.35,
        },
    )

    assert result["execution_status"] == "ready_now"
    assert result["opportunity_mode"] == "DAILY_ACTIVE_PROFIT"
    assert result["mode_sizing_rule"] == "small_tactical"
    assert result["mode_exposure_cap"] == 0.0025
    assert result["planned_amount"] == 250.0
    assert result["first_tranche_pct"] == 0.2
    assert result["first_tranche_amount"] == 50.0


def test_execution_qualification_reduces_risky_bucket_initial_tranche_without_filtering() -> None:
    result = qualify_execution(
        ticker="IONQ",
        as_of="2026-06-10",
        risk_output={
            "risk_verdict": "allowed",
            "risk_blocked": False,
            "risk_block_reason": None,
            "risk_touchability": "touch_allowed",
            "risk_exposure_cap": None,
            "opportunity_mode": "DAILY_ACTIVE_PROFIT",
            "opportunity_mode_eligible": True,
            "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
            "small_trade_upgrade_state": "ADD_NOT_ALLOWED",
            "volatility_bucket": "very_high",
            "market_cap_bucket": "small_cap",
        },
        execution_inputs={
            "planned_amount": 1200.0,
            "allocation_planned_amount": 1200.0,
            "entry_zone": {"type": "scale_in_zone", "lower": 19.0, "upper": 20.0},
            "distance_to_upper_pct": 1.5,
            "account_value": 100_000.0,
            "first_tranche_pct": 0.35,
        },
    )

    assert result["execution_status"] == "ready_now"
    assert result["protocol_name"] == "risky_bucket_followthrough_protocol"
    assert result["risk_bucket"] == "very_high_volatility_small_cap"
    assert result["initial_tranche_multiplier"] == 0.25
    assert result["add_allowed"] is False
    assert result["same_day_add_allowed"] is False
    assert result["invalidation_stop_type"] == "wide_fixed_invalidation_stop"
    assert result["planned_amount"] == 250.0
    assert result["first_tranche_pct"] == 0.05
    assert result["first_tranche_amount"] == 12.5


def test_execution_qualification_treats_add_allowed_as_followthrough_observation_only() -> None:
    result = qualify_execution(
        ticker="META",
        as_of="2026-06-10",
        risk_output={
            "risk_verdict": "allowed",
            "risk_blocked": False,
            "risk_block_reason": None,
            "risk_touchability": "touch_allowed",
            "risk_exposure_cap": None,
            "opportunity_mode": "DAILY_ACTIVE_PROFIT",
            "opportunity_mode_eligible": True,
            "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
            "small_trade_upgrade_state": "ADD_ALLOWED",
            "volatility_bucket": "medium",
            "market_cap_bucket": "large_cap",
        },
        execution_inputs={
            "planned_amount": 1200.0,
            "allocation_planned_amount": 1200.0,
            "entry_zone": {"type": "scale_in_zone", "lower": 195.0, "upper": 200.0},
            "distance_to_upper_pct": 1.5,
            "account_value": 100_000.0,
            "first_tranche_pct": 0.35,
        },
    )

    assert result["execution_status"] == "ready_now"
    assert result["protocol_name"] == "risky_bucket_followthrough_protocol"
    assert result["risk_bucket"] == "normal"
    assert result["initial_tranche_multiplier"] == 1.0
    assert result["add_allowed"] is True
    assert result["same_day_add_allowed"] is False
    assert result["invalidation_stop_type"] == "standard_fixed_invalidation_stop"
    assert result["planned_amount"] == 250.0
    assert result["first_tranche_pct"] == 0.2
    assert result["first_tranche_amount"] == 50.0


def test_execution_qualification_keeps_significant_opportunity_on_confluence_sizing() -> None:
    result = qualify_execution(
        ticker="NVDA",
        as_of="2026-06-10",
        risk_output={
            "risk_verdict": "allowed",
            "risk_blocked": False,
            "risk_block_reason": None,
            "risk_touchability": "touch_allowed",
            "risk_exposure_cap": None,
            "opportunity_mode": "SIGNIFICANT_OPPORTUNITY",
            "opportunity_mode_eligible": True,
        },
        execution_inputs={
            "planned_amount": 1200.0,
            "allocation_planned_amount": 1200.0,
            "entry_zone": {"type": "scale_in_zone", "lower": 195.0, "upper": 200.0},
            "distance_to_upper_pct": 1.5,
            "account_value": 100_000.0,
            "first_tranche_pct": 0.35,
        },
    )

    assert result["execution_status"] == "ready_now"
    assert result["opportunity_mode"] == "SIGNIFICANT_OPPORTUNITY"
    assert result["mode_sizing_rule"] == "confluence"
    assert result["mode_exposure_cap"] is None
    assert result["planned_amount"] == 1200.0
    assert result["first_tranche_pct"] == 0.35
    assert result["first_tranche_amount"] == 420.0


def test_execution_qualification_consumes_position_permission_without_changing_tier() -> None:
    result = qualify_execution(
        ticker="NVDA",
        as_of="2026-06-10",
        risk_output={
            "risk_verdict": "allowed",
            "risk_blocked": False,
            "risk_block_reason": None,
            "risk_touchability": "touch_allowed",
            "risk_exposure_cap": None,
            "opportunity_mode": "SIGNIFICANT_OPPORTUNITY",
            "opportunity_mode_eligible": True,
            "opportunity_tier": "TIER_1_SIGNIFICANT",
            "position_permission": "LARGE",
            "max_position_pct": 0.05,
            "risk_grade": "LOW",
        },
        execution_inputs={
            "planned_amount": 8000.0,
            "allocation_planned_amount": 8000.0,
            "entry_zone": {"type": "scale_in_zone", "lower": 195.0, "upper": 200.0},
            "distance_to_upper_pct": 1.5,
            "account_value": 100_000.0,
            "first_tranche_pct": 0.35,
        },
    )

    assert result["execution_status"] == "ready_now"
    assert result["opportunity_tier"] == "TIER_1_SIGNIFICANT"
    assert result["position_permission"] == "LARGE"
    assert result["max_position_pct"] == 0.05
    assert result["planned_amount"] == 5000.0
    assert result["first_tranche_amount"] == 1750.0


def test_execution_qualification_keeps_watch_tier_as_watch_only_even_with_micro_permission() -> None:
    result = qualify_execution(
        ticker="SNOW",
        as_of="2026-06-10",
        risk_output={
            "risk_verdict": "allowed",
            "risk_blocked": False,
            "risk_block_reason": None,
            "risk_touchability": "touch_allowed",
            "risk_exposure_cap": None,
            "opportunity_tier": "TIER_3_WATCH",
            "position_permission": "MICRO",
            "max_position_pct": 0.001,
            "risk_grade": "LOW",
        },
        execution_inputs={
            "planned_amount": 300.0,
            "allocation_planned_amount": 300.0,
            "entry_zone": {"type": "scale_in_zone", "lower": 95.0, "upper": 100.0},
            "distance_to_upper_pct": 1.5,
            "account_value": 100_000.0,
            "first_tranche_pct": 0.25,
        },
    )

    assert result["execution_status"] == "watch_only"
    assert result["actionable_today"] is False
    assert result["entry_block_reason"] == "opportunity_tier_watch_only"
    assert result["position_permission"] == "MICRO"
    assert result["planned_amount"] == 0.0
