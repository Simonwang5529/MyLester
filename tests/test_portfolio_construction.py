from __future__ import annotations

from typing import Any

from mypeice.agents.investment.portfolio_construction import (
    RANKING_MODE_HYBRID,
    RANKING_MODE_LEGACY,
    RANKING_MODE_NEXTGEN,
    build_active_portfolio_construction,
)

UNLIMITED_PROFILE = {
    "level": "unlimited",
    "monthly_deploy_pct": 1.0,
    "max_position_pct": 1.0,
}


def _probe_row(ticker: str, score: float, **overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "ticker": ticker,
        "decision": "probe_entry",
        "active_capital_status": "probe",
        "final_ranking_score": score,
        # Generous capital-plan amount so the risk budget, not the per-name
        # risk-layer ceiling, binds in most tests.
        "probe_amount": 50_000.0,
    }
    row.update(overrides)
    return row


def _by_ticker(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["ticker"]: row for row in report["opportunities"]}


def test_policy_audit_fields_are_exposed() -> None:
    report = build_active_portfolio_construction(
        opportunities=[_probe_row("ALAB", 90.0)],
        cash_available=1000.0,
        ranking_mode=RANKING_MODE_NEXTGEN,
        risk_profile=UNLIMITED_PROFILE,
    )

    assert report["allocation_policy"] == "eligible_top3_equal_weight_v1"
    assert report["sizing_basis"] == "equal_weight_after_eligibility"
    assert report["score_used_for"] == "eligibility_ordering_only"
    profile = report["allocation_profile"]
    assert profile["allocation_policy"] == "eligible_top3_equal_weight_v1"
    assert profile["sizing_basis"] == "equal_weight_after_eligibility"
    # Contract-stable keys kept for the dashboard.
    assert report["lane"] == "top3"
    assert report["lane_budget_multiplier"] == 1.0


def test_unequal_scores_among_selected_still_produce_equal_targets() -> None:
    report = build_active_portfolio_construction(
        opportunities=[
            _probe_row("ALAB", 95.0),
            _probe_row("AMD", 71.0),
            _probe_row("AVGO", 60.5),
        ],
        cash_available=3000.0,
        ranking_mode=RANKING_MODE_LEGACY,
        risk_profile=UNLIMITED_PROFILE,
    )

    by_ticker = _by_ticker(report)
    targets = [by_ticker[t]["construction_target_amount"] for t in ("ALAB", "AMD", "AVGO")]
    assert targets == [1000.0, 1000.0, 1000.0]


def test_confidence_inputs_do_not_change_target_weight() -> None:
    strong = {
        "capital_flow": {"score": 95.0},
        "evidence_profile": {"confirmation_score": 9.0, "signal_quality": "very_strong"},
        "confidence": 5.0,
    }
    weak = {
        "capital_flow": {"score": 10.0},
        "evidence_profile": {"confirmation_score": 0.5, "signal_quality": "generic_only"},
        "confidence": 0.1,
    }

    def run(extra: dict[str, Any]) -> float:
        report = build_active_portfolio_construction(
            opportunities=[
                _probe_row("ALAB", 80.0, **extra),
                _probe_row("AMD", 75.0),
            ],
            cash_available=2000.0,
            ranking_mode=RANKING_MODE_NEXTGEN,
            risk_profile=UNLIMITED_PROFILE,
        )
        return _by_ticker(report)["ALAB"]["construction_target_amount"]

    assert run(strong) == run(weak) == 1000.0


def test_risk_bucket_does_not_change_target_weight() -> None:
    def run(risk_bucket: str) -> list[float]:
        report = build_active_portfolio_construction(
            opportunities=[
                _probe_row("ALAB", 85.0, risk_bucket=risk_bucket),
                _probe_row("AMD", 75.0, risk_bucket="normal"),
            ],
            cash_available=2000.0,
            ranking_mode=RANKING_MODE_NEXTGEN,
            risk_profile=UNLIMITED_PROFILE,
        )
        by_ticker = _by_ticker(report)
        return [by_ticker[t]["construction_target_amount"] for t in ("ALAB", "AMD")]

    assert run("very_high_volatility_small_cap") == run("normal") == [1000.0, 1000.0]


def test_empty_eligible_set_produces_no_positions() -> None:
    report = build_active_portfolio_construction(
        opportunities=[
            _probe_row("ALAB", 90.0, decision="avoid"),
            _probe_row("AMD", 85.0, decision="watch_cash"),
            _probe_row("MSFT", 80.0, active_capital_status="observe"),
        ],
        cash_available=5000.0,
        ranking_mode=RANKING_MODE_NEXTGEN,
        risk_profile=UNLIMITED_PROFILE,
    )

    assert report["selected_count"] == 0
    assert all(
        row["construction_target_amount"] == 0.0
        and row["portfolio_construction"]["selected"] is False
        for row in report["opportunities"]
    )


def test_one_two_three_eligible_names_split_budget_equally() -> None:
    def run(tickers: list[str]) -> dict[str, float]:
        report = build_active_portfolio_construction(
            opportunities=[
                _probe_row(ticker, 90.0 - idx) for idx, ticker in enumerate(tickers)
            ],
            cash_available=3000.0,
            ranking_mode=RANKING_MODE_LEGACY,
            risk_profile=UNLIMITED_PROFILE,
        )
        return {
            ticker: row["construction_target_amount"]
            for ticker, row in _by_ticker(report).items()
        }

    assert run(["ALAB"]) == {"ALAB": 3000.0}
    assert run(["ALAB", "AMD"]) == {"ALAB": 1500.0, "AMD": 1500.0}
    assert run(["ALAB", "AMD", "AVGO"]) == {
        "ALAB": 1000.0,
        "AMD": 1000.0,
        "AVGO": 1000.0,
    }


def test_fourth_eligible_name_is_truncated_not_sized() -> None:
    report = build_active_portfolio_construction(
        opportunities=[
            _probe_row("ALAB", 90.0),
            _probe_row("AMD", 85.0),
            _probe_row("AVGO", 80.0),
            _probe_row("MSFT", 75.0),
        ],
        cash_available=3000.0,
        ranking_mode=RANKING_MODE_HYBRID,
        risk_profile=UNLIMITED_PROFILE,
    )

    by_ticker = _by_ticker(report)
    assert report["selected_count"] == 3
    assert by_ticker["MSFT"]["portfolio_construction"]["selected"] is False
    assert by_ticker["MSFT"]["construction_target_amount"] == 0.0
    assert by_ticker["ALAB"]["construction_target_amount"] == 1000.0


def test_per_position_cap_limits_equal_share() -> None:
    report = build_active_portfolio_construction(
        opportunities=[
            _probe_row("ALAB", 90.0),
            _probe_row("AMD", 88.0),
        ],
        cash_available=5000.0,
        ranking_mode=RANKING_MODE_LEGACY,
        total_equity=10_000.0,
        risk_profile={
            "level": "test",
            "monthly_deploy_pct": 1.0,
            "max_position_pct": 0.10,
        },
    )

    by_ticker = _by_ticker(report)
    # Equal share would be 2500 but the 10% position cap holds it to 1000.
    assert by_ticker["ALAB"]["portfolio_construction"]["target_amount"] == 1000.0
    assert by_ticker["AMD"]["portfolio_construction"]["target_amount"] == 1000.0


def test_risk_budget_ceiling_limits_deployment() -> None:
    report = build_active_portfolio_construction(
        opportunities=[
            _probe_row("ALAB", 90.0),
            _probe_row("AMD", 88.0),
        ],
        cash_available=10_000.0,
        ranking_mode=RANKING_MODE_NEXTGEN,
        total_equity=10_000.0,
        risk_profile={
            "level": "test",
            "monthly_deploy_pct": 0.20,
            "max_position_pct": 1.0,
        },
    )

    by_ticker = _by_ticker(report)
    # Deploy ceiling = 2000 across 2 names → 1000 each, rest stays in cash.
    assert by_ticker["ALAB"]["construction_target_amount"] == 1000.0
    assert by_ticker["AMD"]["construction_target_amount"] == 1000.0
    assert report["unallocated_cash"] == 8000.0


def test_risk_layer_ceiling_caps_equal_share_without_score_scaling() -> None:
    def run(score: float) -> float:
        report = build_active_portfolio_construction(
            opportunities=[
                # Deployment throttle granted only $250 to this name.
                _probe_row("ALAB", score, probe_amount=250.0),
                _probe_row("AMD", 75.0),
            ],
            cash_available=2000.0,
            ranking_mode=RANKING_MODE_NEXTGEN,
            risk_profile=UNLIMITED_PROFILE,
        )
        return _by_ticker(report)["ALAB"]["construction_target_amount"]

    # Equal share would be 1000 but the risk-layer ceiling holds it to 250,
    # and the ranking score does not scale that ceiling.
    assert run(95.0) == run(60.0) == 250.0


def test_validate_first_can_enter_deployment_when_signal_is_strong() -> None:
    report = build_active_portfolio_construction(
        opportunities=[
            {
                "ticker": "ALAB",
                "decision": "probe_entry",
                "active_capital_status": "validate_first",
                "entry_state": "CONSTRUCTIVE",
                "final_ranking_score": 58.0,
                "amount": 4_000.0,
            },
            {
                "ticker": "AMD",
                "decision": "watch_cash",
                "active_capital_status": "validate_first",
                "final_ranking_score": 50.0,
                "amount": 1_000.0,
            },
        ],
        cash_available=10_000.0,
        ranking_mode=RANKING_MODE_NEXTGEN,
        risk_profile=UNLIMITED_PROFILE,
    )

    by_ticker = _by_ticker(report)
    assert by_ticker["ALAB"]["construction_target_amount"] > 0.0
    assert by_ticker["ALAB"]["portfolio_construction"]["selected"] is True
    assert by_ticker["AMD"]["portfolio_construction"]["selected"] is False
    assert by_ticker["AMD"]["construction_target_amount"] == 0.0


def test_constructive_small_probe_appends_observation_sized_probe() -> None:
    watch_row = {
        "ticker": "HIMS",
        "decision": "validate_entry",
        "active_capital_status": "validate_first",
        "entry_state": "CONSTRUCTIVE",
        "final_ranking_score": 52.0,
        "amount": 1_000.0,
    }
    base_kwargs: dict[str, Any] = {
        "opportunities": [_probe_row("ALAB", 90.0), dict(watch_row)],
        "cash_available": 2000.0,
        "ranking_mode": RANKING_MODE_NEXTGEN,
        "risk_profile": UNLIMITED_PROFILE,
    }

    without_flag = build_active_portfolio_construction(**base_kwargs)
    with_flag = build_active_portfolio_construction(
        **base_kwargs,
        constructive_small_probe=True,
        constructive_probe_multiplier=0.25,
    )

    off_row = _by_ticker(without_flag)["HIMS"]
    on_row = _by_ticker(with_flag)["HIMS"]
    anchor = _by_ticker(with_flag)["ALAB"]
    # Off by default: no probe position.
    assert off_row["construction_target_amount"] == 0.0
    # Flag on: observation-sized, strictly below the equal-weight share.
    assert 0.0 < on_row["construction_target_amount"] < anchor["construction_target_amount"]
    assert on_row["portfolio_construction"]["sizing_info"]["constructive_small_probe"] is True


def test_allocation_reason_present_for_selection_and_rejection() -> None:
    report = build_active_portfolio_construction(
        opportunities=[
            _probe_row("ALAB", 82.0),
            _probe_row("AMD", 76.0),
            _probe_row("AVGO", 70.0),
            _probe_row("MSFT", 64.0),
        ],
        cash_available=400.0,
        ranking_mode=RANKING_MODE_LEGACY,
        risk_profile=UNLIMITED_PROFILE,
    )
    for row in report["opportunities"]:
        construction = row["portfolio_construction"]
        assert "allocation_rationale" in construction
        assert construction["allocation_rationale"]["risk_profile_version"] == RANKING_MODE_LEGACY
        assert "reason" in construction


def test_constructor_risk_profile_fields_are_exposed() -> None:
    report = build_active_portfolio_construction(
        opportunities=[_probe_row("ALAB", 90.0, probe_amount=180.0)],
        cash_available=500.0,
        ranking_mode=RANKING_MODE_LEGACY,
        total_equity=8_000.0,
        risk_profile={
            "level": "test",
            "monthly_deploy_pct": 0.05,
            "max_position_pct": 0.20,
        },
    )

    profile = report["allocation_profile"]
    assert profile["risk_profile_level"] == "test"
    assert profile["monthly_deploy_pct"] == 0.05
    assert profile["risk_profile_max_position_pct"] == 0.20


def test_allocation_profile_selected_count_reflects_real_allocation() -> None:
    report = build_active_portfolio_construction(
        opportunities=[
            _probe_row("ALAB", 82.0, probe_amount=30.0),
            _probe_row("AMD", 78.0, probe_amount=30.0),
            _probe_row("AVGO", 76.0, probe_amount=30.0),
        ],
        cash_available=40.0,
        ranking_mode=RANKING_MODE_HYBRID,
        total_equity=20_000.0,
        risk_profile={
            "level": "defensive",
            "monthly_deploy_pct": 1.0,
            "max_position_pct": 1.0,
        },
    )

    profile = report["allocation_profile"]
    assert profile["selected_count"] == sum(
        1
        for row in report["opportunities"]
        if row["portfolio_construction"]["selected"]
        and float(row["portfolio_construction"]["target_amount"]) > 0.0
    )
    assert report["selected_count"] == profile["selected_count"]
