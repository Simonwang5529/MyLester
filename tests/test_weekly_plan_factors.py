from __future__ import annotations
from mypeice.agents.investment.weekly_plan import _active_evidence_profile


def _make_profile(ticker: str, interpretation: dict | None = None) -> dict:
    return _active_evidence_profile(
        ticker=ticker,
        catalyst_score=50.0,
        why_this_week="test setup",
        memory={},
        trend={"state": "mixed"},
        source="buy_plan",
        market_interpretation=interpretation or {},
    )


def test_thesis_directness_direct_ticker_normalizes_to_100() -> None:
    # NVDA is in _DIRECT_AI_INFRA_TICKERS → score 2.0 → normalized to 100.0
    profile = _make_profile("NVDA")
    assert profile["thesis_directness_score"] == 100.0


def test_thesis_directness_adjacent_ticker_normalizes_to_60() -> None:
    # VRT is in _ADJACENT_AI_INFRA_TICKERS → score 1.2 → normalized to 60.0
    profile = _make_profile("VRT")
    assert profile["thesis_directness_score"] == 60.0


def test_thesis_directness_indirect_ticker_normalizes_to_20() -> None:
    # OKLO is in _INDIRECT_AI_POWER_TICKERS → score 0.4 → normalized to 20.0
    profile = _make_profile("OKLO")
    assert profile["thesis_directness_score"] == 20.0


def test_thesis_directness_unknown_ticker_normalizes_to_0() -> None:
    # JPM is not in any list → score 0.0 → normalized to 0.0
    profile = _make_profile("JPM")
    assert profile["thesis_directness_score"] == 0.0


def test_confirmation_score_all_signals_present_normalizes_to_100() -> None:
    # price_reaction(1.0) + flow(1.0) + options(0.8) + consensus(0.7) + surprise(0.6) + positioning(0.4)
    # raw = 4.5, capped at 3.0 → normalized 3.0/3.0*100 = 100.0
    profile = _make_profile(
        "AAPL",
        interpretation={
            "inputs_used": {
                "has_price_reaction": True,
                "has_flow": True,
                "has_options": True,
                "has_consensus": True,
            },
            "surprise_profile": "positive_fundamental_positive_price_reaction",
            "positioning": "bullish",
        },
    )
    assert profile["confirmation_score"] == 100.0


def test_confirmation_score_price_and_flow_only_normalizes_to_67() -> None:
    # price_reaction(1.0) + flow(1.0) = 2.0 → 2.0/3.0*100 = 66.7
    profile = _make_profile(
        "AAPL",
        interpretation={
            "inputs_used": {"has_price_reaction": True, "has_flow": True},
        },
    )
    assert profile["confirmation_score"] == 66.7


def test_confirmation_score_no_signals_is_zero() -> None:
    profile = _make_profile("AAPL", interpretation={"inputs_used": {}})
    assert profile["confirmation_score"] == 0.0


def test_confirmation_score_is_in_0_100_range() -> None:
    profile = _make_profile("NVDA")
    assert 0.0 <= profile["confirmation_score"] <= 100.0


from mypeice.agents.investment.weekly_plan import _upside_quality_score


def test_upside_quality_confirmed_strong_momentum_is_above_60() -> None:
    score = _upside_quality_score(
        return_21d=0.12,
        entry_state="CONFIRMED",
        rotation_score=75.0,
    )
    assert score > 60.0


def test_upside_quality_invalid_negative_momentum_is_below_50() -> None:
    score = _upside_quality_score(
        return_21d=-0.08,
        entry_state="INVALID",
        rotation_score=35.0,
    )
    assert score < 50.0


def test_upside_quality_neutral_baseline_is_near_50() -> None:
    score = _upside_quality_score(
        return_21d=0.0,
        entry_state="PROBE",
        rotation_score=50.0,
    )
    assert 40.0 <= score <= 60.0


def test_upside_quality_is_clamped_0_100() -> None:
    score = _upside_quality_score(
        return_21d=0.99,
        entry_state="CONFIRMED",
        rotation_score=100.0,
    )
    assert 0.0 <= score <= 100.0

    score_low = _upside_quality_score(
        return_21d=-0.99,
        entry_state="INVALID",
        rotation_score=0.0,
    )
    assert 0.0 <= score_low <= 100.0
