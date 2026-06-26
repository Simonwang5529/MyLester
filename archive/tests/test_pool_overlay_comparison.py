import pytest

from mypeice.agents.investment.shadow_live.pool_overlay_comparison import (
    compare_lester_overlay_to_buy_hold,
    render_overlay_comparison_markdown,
)


def test_overlay_comparison_uses_common_dates_and_rebases_each_curve():
    buy_hold = {
        "equity_curve": [
            {"date": "2026-01-01", "value": 100.0},
            {"date": "2026-01-02", "value": 110.0},
            {"date": "2026-01-03", "value": 121.0},
        ]
    }
    lester_report = {
        "metrics": {
            "portfolio_daily_equity_curve": [
                {"date": "2026-01-02", "equity": 10_000.0, "gross_exposure": 0.0},
                {"date": "2026-01-03", "equity": 10_500.0, "gross_exposure": 4_000.0},
                {"date": "2026-01-04", "equity": 10_700.0, "gross_exposure": 5_000.0},
            ]
        }
    }

    report = compare_lester_overlay_to_buy_hold(
        buy_hold=buy_hold,
        lester_report=lester_report,
        buy_hold_source="buy_hold.json",
        lester_source="lester.json",
    )

    assert report["window"] == {
        "start_date": "2026-01-02",
        "end_date": "2026-01-03",
        "common_days": 2,
    }
    assert report["strategies"]["pool_equal_weight_buy_hold"]["metrics"]["total_return"] == pytest.approx(0.10)
    assert report["strategies"]["lester_current_baseline"]["metrics"]["total_return"] == pytest.approx(0.05)
    assert report["deltas"]["lester_minus_buy_hold"]["total_return"] == pytest.approx(-0.05)


def test_lester_exposure_days_count_only_days_with_gross_exposure():
    buy_hold = {
        "equity_curve": [
            {"date": "2026-01-01", "value": 100.0},
            {"date": "2026-01-02", "value": 101.0},
            {"date": "2026-01-03", "value": 102.0},
        ]
    }
    lester_report = {
        "metrics": {
            "portfolio_daily_equity_curve": [
                {"date": "2026-01-01", "equity": 10_000.0, "gross_exposure": 0.0},
                {"date": "2026-01-02", "equity": 10_100.0, "gross_exposure": 0.0},
                {"date": "2026-01-03", "equity": 10_200.0, "gross_exposure": 3_500.0},
            ]
        }
    }

    report = compare_lester_overlay_to_buy_hold(
        buy_hold=buy_hold,
        lester_report=lester_report,
        buy_hold_source="buy_hold.json",
        lester_source="lester.json",
    )

    assert report["strategies"]["pool_equal_weight_buy_hold"]["metrics"]["exposure_days"] == 3
    assert report["strategies"]["lester_current_baseline"]["metrics"]["exposure_days"] == 1
    assert report["strategies"]["lester_current_baseline"]["metrics"]["exposure_day_pct"] == pytest.approx(1 / 3)


def test_render_markdown_includes_window_metrics_and_guardrail():
    report = {
        "window": {"start_date": "2026-01-01", "end_date": "2026-01-03", "common_days": 3},
        "strategies": {
            "pool_equal_weight_buy_hold": {
                "metrics": {"total_return": 0.10, "max_drawdown": -0.02, "exposure_day_pct": 1.0}
            },
            "lester_current_baseline": {
                "metrics": {"total_return": 0.07, "max_drawdown": -0.01, "exposure_day_pct": 0.5}
            },
        },
        "deltas": {"lester_minus_buy_hold": {"total_return": -0.03, "max_drawdown": 0.01}},
        "interpretation_guardrail": "Use for timing/risk-overlay evidence, not broad-market alpha claims.",
    }

    markdown = render_overlay_comparison_markdown(report)

    assert "# Lester Overlay vs Pool Buy-Hold" in markdown
    assert "`2026-01-01` -> `2026-01-03`" in markdown
    assert "| pool_equal_weight_buy_hold | 0.1 | -0.02 | None | None | None | None | 1.0 |" in markdown
    assert "not broad-market alpha claims" in markdown
