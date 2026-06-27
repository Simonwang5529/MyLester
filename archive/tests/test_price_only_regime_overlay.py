import pytest

from mypeice.agents.investment.shadow_live.price_only_regime_overlay import (
    apply_price_only_cash_overlay,
    build_moving_average_regime,
    render_price_only_regime_overlay_markdown,
)


def test_cash_overlay_uses_prior_day_signal_to_avoid_same_day_lookahead():
    buy_hold = {
        "equity_curve": [
            {"date": "2024-01-02", "value": 100.0},
            {"date": "2024-01-03", "value": 90.0},
            {"date": "2024-01-04", "value": 81.0},
            {"date": "2024-01-05", "value": 89.1},
        ]
    }
    regime = [
        {"date": "2024-01-02", "exposure": 1.0},
        {"date": "2024-01-03", "exposure": 0.0},
        {"date": "2024-01-04", "exposure": 0.0},
        {"date": "2024-01-05", "exposure": 1.0},
    ]

    report = apply_price_only_cash_overlay(
        buy_hold=buy_hold,
        regime=regime,
        buy_hold_source="buy_hold.json",
        regime_source="qqq_3dma.csv",
    )

    overlay_curve = report["strategies"]["price_only_regime_cash_overlay"]["equity_curve"]
    assert [row["value"] for row in overlay_curve] == pytest.approx([
        100.0,
        90.0,  # day2 still takes day1 risk-on exposure
        90.0,  # day3 uses day2 risk-off exposure
        90.0,  # day4 uses day3 risk-off exposure
    ])
    assert report["strategies"]["pool_equal_weight_buy_hold"]["metrics"]["total_return"] == pytest.approx(-0.109)
    assert report["strategies"]["price_only_regime_cash_overlay"]["metrics"]["total_return"] == pytest.approx(-0.10)
    assert report["strategies"]["price_only_regime_cash_overlay"]["metrics"]["exposure_day_pct"] == pytest.approx(0.5)
    assert report["deltas"]["overlay_minus_buy_hold"]["max_drawdown"] > 0.0


def test_moving_average_regime_marks_risk_off_when_index_close_is_below_average():
    rows = [
        {"date": "2024-01-02", "close": 10.0},
        {"date": "2024-01-03", "close": 12.0},
        {"date": "2024-01-04", "close": 8.0},
        {"date": "2024-01-05", "close": 13.0},
    ]

    regime = build_moving_average_regime(rows, lookback_days=3)

    assert regime[0]["signal_state"] == "warming_up"
    assert regime[2]["moving_average"] == pytest.approx(10.0)
    assert regime[2]["signal_state"] == "risk_off"
    assert regime[2]["exposure"] == 0.0
    assert regime[3]["signal_state"] == "risk_on"
    assert regime[3]["exposure"] == 1.0


def test_cash_timing_attribution_reports_underlying_return_while_overlay_is_in_cash():
    buy_hold = {
        "equity_curve": [
            {"date": "2024-01-02", "value": 100.0},
            {"date": "2024-01-03", "value": 110.0},
            {"date": "2024-01-04", "value": 121.0},
        ]
    }
    regime = [
        {"date": "2024-01-02", "exposure": 0.0},
        {"date": "2024-01-03", "exposure": 0.0},
        {"date": "2024-01-04", "exposure": 1.0},
    ]

    report = apply_price_only_cash_overlay(
        buy_hold=buy_hold,
        regime=regime,
        buy_hold_source="buy_hold.json",
        regime_source="qqq_3dma.csv",
    )

    attribution = report["cash_timing_attribution"]
    assert attribution["applied_cash_days"] == 2
    assert attribution["buy_hold_return_while_overlay_in_cash"] == pytest.approx(0.21)
    assert attribution["overlay_return_while_in_cash"] == pytest.approx(0.0)
    assert attribution["cash_timing_interpretation"] == "cash_missed_upside"


def test_regime_conditional_attribution_separates_premium_from_payout():
    buy_hold = {
        "equity_curve": [
            {"date": "2024-01-02", "value": 100.0},
            {"date": "2024-01-03", "value": 110.0},
            {"date": "2024-01-04", "value": 99.0},
            {"date": "2024-01-05", "value": 118.8},
        ]
    }
    regime = [
        {"date": "2024-01-02", "signal_state": "risk_on", "exposure": 1.0},
        {"date": "2024-01-03", "signal_state": "risk_off", "exposure": 0.0},
        {"date": "2024-01-04", "signal_state": "risk_off", "exposure": 0.0},
        {"date": "2024-01-05", "signal_state": "risk_on", "exposure": 1.0},
    ]

    report = apply_price_only_cash_overlay(
        buy_hold=buy_hold,
        regime=regime,
        buy_hold_source="buy_hold.json",
        regime_source="qqq_3dma.csv",
    )

    attribution = report["regime_conditional_attribution"]
    assert attribution["buckets"]["risk_on"]["period_count"] == 1
    assert attribution["buckets"]["risk_on"]["buy_hold_return"] == pytest.approx(0.10)
    assert attribution["buckets"]["risk_on"]["overlay_return"] == pytest.approx(0.10)
    assert attribution["buckets"]["risk_off"]["period_count"] == 2
    assert attribution["buckets"]["risk_off"]["buy_hold_return"] == pytest.approx(0.08)
    assert attribution["buckets"]["risk_off"]["overlay_return"] == pytest.approx(0.0)
    assert attribution["insurance_summary"]["up_regime_premium"] == pytest.approx(0.0)
    assert attribution["insurance_summary"]["down_regime_payout"] == pytest.approx(-0.08)
    assert attribution["insurance_summary"]["insurance_interpretation"] == "negative_payout_in_down_regime"


def test_render_price_only_overlay_markdown_states_scope_and_metrics():
    report = {
        "source_contract": "price_only_regime_overlay_v1",
        "window": {"start_date": "2024-01-02", "end_date": "2024-01-05", "common_days": 4},
        "strategies": {
            "pool_equal_weight_buy_hold": {
                "metrics": {"total_return": -0.109, "max_drawdown": -0.19, "annualized_vol": 0.8, "exposure_day_pct": 1.0}
            },
            "price_only_regime_cash_overlay": {
                "metrics": {"total_return": -0.10, "max_drawdown": -0.10, "annualized_vol": 0.4, "exposure_day_pct": 0.5}
            },
        },
        "deltas": {"overlay_minus_buy_hold": {"total_return": 0.009, "max_drawdown": 0.09}},
        "cash_timing_attribution": {
            "applied_cash_days": 2,
            "buy_hold_return_while_overlay_in_cash": 0.21,
            "overlay_return_while_in_cash": 0.0,
            "cash_timing_interpretation": "cash_missed_upside",
        },
        "regime_conditional_attribution": {
            "buckets": {
                "risk_on": {
                    "period_count": 2,
                    "buy_hold_return": 0.25,
                    "overlay_return": 0.25,
                    "overlay_minus_buy_hold": 0.0,
                },
                "risk_off": {
                    "period_count": 2,
                    "buy_hold_return": 0.21,
                    "overlay_return": 0.0,
                    "overlay_minus_buy_hold": -0.21,
                },
            },
            "insurance_summary": {
                "up_regime_premium": 0.0,
                "down_regime_payout": -0.21,
                "insurance_interpretation": "negative_payout_in_down_regime",
            },
        },
        "interpretation_guardrail": "This is price-only regime/cash timing evidence, not full Lester selection evidence.",
    }

    markdown = render_price_only_regime_overlay_markdown(report)

    assert "# Price-Only Regime Overlay vs Pool Buy-Hold" in markdown
    assert "2024-01-02" in markdown
    assert "not full Lester selection evidence" in markdown
    assert "| price_only_regime_cash_overlay | -0.1 | -0.1 |" in markdown
    assert "## Cash Timing Attribution" in markdown
    assert "cash_missed_upside" in markdown
    assert "## Regime Conditional Attribution" in markdown
    assert "negative_payout_in_down_regime" in markdown
