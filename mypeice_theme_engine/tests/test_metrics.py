from datetime import date, timedelta
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from metrics import compute_metrics


def test_total_return_positive_nav():
    nav_curve = [(date(2024, 1, 1), 100_000.0), (date(2024, 12, 31), 150_000.0)]
    baseline = [(date(2024, 1, 1), 100_000.0), (date(2024, 12, 31), 120_000.0)]
    result = compute_metrics("test", nav_curve, [], [], baseline)
    assert abs(result["total_return"] - 0.5) < 1e-6


def test_max_drawdown_captures_worst():
    nav_curve = [
        (date(2024, 1, 1), 100_000.0),
        (date(2024, 2, 1), 120_000.0),
        (date(2024, 3, 1), 90_000.0),   # drawdown from 120k = -25%
        (date(2024, 4, 1), 110_000.0),
    ]
    baseline = nav_curve
    result = compute_metrics("test", nav_curve, [], [], baseline)
    assert abs(result["max_drawdown"] - (-0.25)) < 1e-6


def test_monthly_hit_rate_all_positive():
    nav_curve = []
    nav = 100_000.0
    for i in range(13):
        if i < 12:
            d = date(2024, 1 + i, 1)
        else:
            d = date(2025, 1, 1)
        nav_curve.append((d, nav))
        nav *= 1.02
    baseline = nav_curve
    result = compute_metrics("test", nav_curve, [], [], baseline)
    assert result["monthly_hit_rate"] == 1.0


def test_exposure_ratio_from_log():
    nav_curve = [(date(2024, 1, d), 100_000.0) for d in range(1, 4)]
    baseline = nav_curve
    exposure_log = [
        {"date": "2024-01-01", "exposure": 0.5},
        {"date": "2024-01-02", "exposure": 1.0},
        {"date": "2024-01-03", "exposure": 0.0},
    ]
    result = compute_metrics("test", nav_curve, [], exposure_log, baseline)
    assert abs(result["exposure_ratio"] - 0.5) < 1e-6


def test_required_keys_present():
    nav_curve = [(date(2024, 1, 1) + timedelta(days=i), 100_000.0 * (1.001 ** i)) for i in range(400)]
    baseline = nav_curve
    exposure_log = [{"date": d.isoformat(), "exposure": 0.8} for d, _ in nav_curve]
    result = compute_metrics("test", nav_curve, [], exposure_log, baseline)
    required = [
        "total_return", "annualized_return", "max_drawdown", "sharpe_like",
        "sortino_like", "calmar", "worst_month", "monthly_hit_rate",
        "exposure_ratio", "average_cash_ratio", "turnover",
        "upside_capture_vs_static", "downside_capture_vs_static",
        "return_retained_ratio", "drawdown_reduction_ratio",
        "top_5_day_contribution", "top_10_day_contribution", "top_5_ticker_contribution",
    ]
    for key in required:
        assert key in result, f"Missing metric: {key}"


def test_metrics_use_exposure_for_return_when_present():
    nav_curve = [(date(2024, 1, d), 100_000.0) for d in range(1, 4)]
    baseline = nav_curve
    exposure_log = [
        {"date": "2024-01-01", "exposure": 1.0, "exposure_for_return": 0.25},
        {"date": "2024-01-02", "exposure": 1.0, "exposure_for_return": 0.50},
        {"date": "2024-01-03", "exposure": 1.0, "exposure_for_return": 0.75},
    ]
    result = compute_metrics("test", nav_curve, [], exposure_log, baseline)
    assert abs(result["exposure_ratio"] - 0.5) < 1e-6
