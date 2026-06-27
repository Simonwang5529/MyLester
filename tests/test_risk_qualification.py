from __future__ import annotations

from mypeice.agents.investment.risk_qualification import qualify_opportunity_risk


def test_risk_qualification_blocks_high_earnings_risk() -> None:
    result = qualify_opportunity_risk(
        ticker="SNOW",
        as_of="2026-06-10",
        unified_score_output={
            "grade": "A",
            "ranking_score": 71.0,
        },
        context_payload={
            "market_regime": "Neutral",
        },
        selection_features={
            "liquidity_score": 68.0,
            "session_state": "regular_intraday",
        },
        risk_inputs={
            "earnings_risk": {"level": "high", "reason": "Earnings in 1 day."},
            "macro_risk": {"level": "low", "reason": "none"},
            "current_weight_pct": 0.01,
            "max_position_pct": 0.10,
        },
    )

    assert result["risk_verdict"] == "blocked"
    assert result["risk_touchability"] == "do_not_touch"
    assert result["risk_blocked"] is True
    assert result["risk_block_reason"] == "earnings_risk"
    assert "actionable_today" not in result
    assert "planned_amount" not in result


def test_risk_qualification_restricts_risk_off_without_invalidating_opportunity() -> None:
    result = qualify_opportunity_risk(
        ticker="PLTR",
        as_of="2026-06-10",
        unified_score_output={
            "grade": "A",
            "ranking_score": 76.0,
        },
        context_payload={
            "market_regime": "Risk Off",
        },
        selection_features={
            "liquidity_score": 72.0,
            "session_state": "regular_intraday",
        },
        risk_inputs={
            "earnings_risk": {"level": "low", "reason": "Earnings are 20 days away."},
            "macro_risk": {"level": "medium", "reason": "Macro event cluster active."},
            "current_weight_pct": 0.0,
            "max_position_pct": 0.10,
        },
    )

    assert result["risk_verdict"] == "restricted"
    assert result["risk_touchability"] == "touch_with_cap"
    assert result["risk_cap_mode"] == "capital_preservation"
    assert result["risk_blocked"] is False
    assert result["risk_block_reason"] is None
    assert result["risk_exposure_cap"] == 0.005


def test_risk_qualification_blocks_concentration_breach() -> None:
    result = qualify_opportunity_risk(
        ticker="NVDA",
        as_of="2026-06-10",
        unified_score_output={
            "grade": "S",
            "ranking_score": 88.0,
        },
        context_payload={
            "market_regime": "Risk On",
        },
        selection_features={
            "liquidity_score": 90.0,
            "session_state": "regular_intraday",
        },
        risk_inputs={
            "earnings_risk": {"level": "low", "reason": "Earnings are 25 days away."},
            "macro_risk": {"level": "low", "reason": "none"},
            "current_weight_pct": 0.14,
            "max_position_pct": 0.10,
        },
    )

    assert result["risk_verdict"] == "blocked"
    assert result["risk_block_reason"] == "portfolio_concentration_risk"
    assert "portfolio_concentration_risk" in result["risk_reasons"]


def test_risk_qualification_allows_clean_setup() -> None:
    result = qualify_opportunity_risk(
        ticker="AMZN",
        as_of="2026-06-10",
        unified_score_output={
            "grade": "B",
            "ranking_score": 62.0,
        },
        context_payload={
            "market_regime": "Neutral",
        },
        selection_features={
            "liquidity_score": 75.0,
            "session_state": "regular_intraday",
        },
        risk_inputs={
            "earnings_risk": {"level": "low", "reason": "Earnings are 18 days away."},
            "macro_risk": {"level": "low", "reason": "none"},
            "current_weight_pct": 0.0,
            "max_position_pct": 0.10,
        },
    )

    assert result["risk_verdict"] == "allowed"
    assert result["risk_touchability"] == "touch_allowed"
    assert result["risk_blocked"] is False
    assert result["risk_block_reason"] is None


def test_risk_qualification_marks_daily_active_profit_when_3d_rs_flow_are_positive() -> None:
    result = qualify_opportunity_risk(
        ticker="META",
        as_of="2026-06-10",
        unified_score_output={
            "grade": "B",
            "ranking_score": 63.0,
        },
        context_payload={
            "market_regime": "Neutral",
            "catalyst_score": 50.0,
            "event_ids": [],
        },
        selection_features={
            "liquidity_score": 75.0,
            "session_state": "regular_intraday",
            "rs_score": 61.0,
            "adjusted_rs_score": 63.0,
            "rs_delta_3d": 3,
            "sector_flow_score": 58.0,
            "momentum_3d_score": 62.0,
        },
        risk_inputs={
            "earnings_risk": {"level": "low", "reason": "none"},
            "macro_risk": {"level": "low", "reason": "none"},
            "current_weight_pct": 0.0,
            "max_position_pct": 0.10,
        },
    )

    assert result["risk_verdict"] == "allowed"
    assert result["opportunity_mode"] == "DAILY_ACTIVE_PROFIT"
    assert result["opportunity_mode_eligible"] is True
    assert result["opportunity_mode_sizing_rule"] == "small_tactical"
    assert result["opportunity_tier"] == "TIER_2_DAILY_TRADE"
    assert result["position_permission"] == "SMALL"
    assert result["risk_grade"] == "LOW"


def test_risk_qualification_ignores_forced_significant_mode_during_phase8_freeze() -> None:
    result = qualify_opportunity_risk(
        ticker="SNOW",
        as_of="2026-06-10",
        unified_score_output={
            "grade": "A",
            "ranking_score": 72.0,
            "opportunity_mode": "SIGNIFICANT_OPPORTUNITY",
        },
        context_payload={
            "market_regime": "Neutral",
            "catalyst_score": 50.0,
            "event_ids": [],
        },
        selection_features={
            "liquidity_score": 75.0,
            "session_state": "regular_intraday",
            "rs_score": 70.0,
            "adjusted_rs_score": 72.0,
            "sector_flow_score": 66.0,
            "momentum_3d_score": 68.0,
        },
        risk_inputs={
            "earnings_risk": {"level": "low", "reason": "none"},
            "macro_risk": {"level": "low", "reason": "none"},
            "current_weight_pct": 0.0,
            "max_position_pct": 0.10,
        },
    )

    assert result["risk_verdict"] == "allowed"
    assert result["risk_block_reason"] is None
    assert result["opportunity_mode"] == "DAILY_ACTIVE_PROFIT"
    assert result["opportunity_mode_eligible"] is True
    assert result["opportunity_tier"] == "TIER_2_DAILY_TRADE"
    assert result["position_permission"] == "SMALL"


def test_risk_qualification_freezes_core_significant_opportunity_to_small_daily_trade() -> None:
    result = qualify_opportunity_risk(
        ticker="NVDA",
        as_of="2026-06-10",
        unified_score_output={
            "grade": "A",
            "ranking_score": 82.0,
        },
        context_payload={
            "market_regime": "Risk On",
            "catalyst_present": True,
            "catalyst_score": 70.0,
            "event_ids": ["evt-1"],
        },
        selection_features={
            "liquidity_score": 85.0,
            "session_state": "regular_intraday",
            "adjusted_rs_score": 78.0,
            "sector_flow_score": 72.0,
            "momentum_3d_score": 75.0,
        },
        risk_inputs={
            "earnings_risk": {"level": "low", "reason": "none"},
            "macro_risk": {"level": "low", "reason": "none"},
            "current_weight_pct": 0.0,
            "max_position_pct": 0.10,
        },
    )

    assert result["risk_verdict"] == "allowed"
    assert result["opportunity_tier"] == "TIER_2_DAILY_TRADE"
    assert result["opportunity_mode"] == "DAILY_ACTIVE_PROFIT"
    assert result["short_horizon_state"] == "ACTIONABLE_SMALL_TRADE"
    assert result["position_permission"] == "SMALL"
    assert result["max_position_pct"] == 0.01
    assert result["core_universe_flag"] is True


def test_risk_qualification_freezes_systemic_pullback_permission() -> None:
    result = qualify_opportunity_risk(
        ticker="QQQ",
        as_of="2026-06-10",
        unified_score_output={
            "grade": "B",
            "ranking_score": 68.0,
        },
        context_payload={
            "market_regime": "Risk Off",
            "event_ids": [],
        },
        selection_features={
            "liquidity_score": 92.0,
            "session_state": "regular_intraday",
            "adjusted_rs_score": 58.0,
            "sector_flow_score": 56.0,
            "momentum_3d_score": 60.0,
        },
        risk_inputs={
            "earnings_risk": {"level": "low", "reason": "none"},
            "macro_risk": {"level": "medium", "reason": "panic, but not broken"},
            "current_weight_pct": 0.0,
            "max_position_pct": 0.30,
            "systemic_pullback_inputs": {
                "spy_drawdown_pct": 16.0,
                "qqq_drawdown_pct": 18.0,
                "recovery_evidence": True,
                "macro_structurally_broken": False,
            },
        },
    )

    assert result["opportunity_tier"] == "TIER_2_DAILY_TRADE"
    assert result["opportunity_mode"] == "DAILY_ACTIVE_PROFIT"
    assert result["short_horizon_state"] in {"TRADE_CANDIDATE", "ACTIONABLE_SMALL_TRADE"}
    assert result["pullback_ladder_stage"] == 4
    assert result["position_permission"] == "SMALL"
    assert result["risk_verdict"] == "restricted"
