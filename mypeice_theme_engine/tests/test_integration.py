from __future__ import annotations

import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from basket_builder import build_basket_index, build_equal_weight_basket_returns
from backtester import simulate_basket
from data_loader import get_trading_dates
from metrics import compute_metrics
from reporting import write_performance_summary
from risk_engine import compute_daily_risk_decisions
from shadow_portfolio import generate_shadow_log, generate_strategy_fingerprint


OUTPUTS_DIR = Path(__file__).parent.parent / "outputs"
TICKERS = [
    "NVDA", "AMD", "AVGO", "CRDO", "SMCI", "ALAB", "VRT",
    "MSFT", "GOOGL", "AAPL", "AMZN", "META",
    "TSLA", "PLTR", "APP", "RBRK", "NU", "HIMS",
    "IONQ", "RGTI", "QBTS", "RKLB", "ASTS", "OKLO",
]

STRATEGY_RULES = {
    "hybrid__full_v2_aggressive": {
        "vol_target": 0.30, "vol_window": 20,
        "trend_filter": "basket_gt_20ma", "on_fail_exposure": 0.50,
        "dd_reduce_threshold": -0.12, "dd_exit_threshold": -0.20,
        "dd_reduce_exposure": 0.50, "dd_exit_exposure": 0.0,
        "dd_reentry_days": 10, "dd_reentry_exposure": 1.0,
    },
    "hybrid__vol20_basket50ma_dd10": {
        "vol_target": 0.20, "vol_window": 40,
        "trend_filter": "basket_gt_50ma", "on_fail_exposure": 0.0,
        "dd_reduce_threshold": -0.08, "dd_exit_threshold": -0.12,
        "dd_reduce_exposure": 0.50, "dd_exit_exposure": 0.0,
        "dd_reentry_days": 10, "dd_reentry_exposure": 0.75,
    },
}


def _make_synthetic_price_data(
    tickers: list[str],
    n_days: int = 520,
    base: float = 100.0,
    trend: float = 0.0007,
    vol: float = 0.015,
    seed: int = 42,
) -> dict[str, dict[date, float]]:
    import random

    rng = random.Random(seed)
    start = date(2024, 1, 2)
    price_data: dict[str, dict[date, float]] = {}
    for offset, ticker in enumerate(tickers):
        price = base + offset
        ticker_prices: dict[date, float] = {}
        for i in range(n_days):
            day = start + timedelta(days=i)
            ret = trend + rng.gauss(0.0, vol)
            price = max(1.0, price * (1.0 + ret))
            ticker_prices[day] = round(price, 6)
        price_data[ticker] = ticker_prices
    return price_data


def test_full_pipeline_both_strategies(tmp_path):
    price_data = _make_synthetic_price_data(TICKERS)
    start = date(2024, 1, 2)
    end = start + timedelta(days=519)
    trading_dates = get_trading_dates(price_data, start, end)
    assert len(trading_dates) > 200

    basket_returns = build_equal_weight_basket_returns(TICKERS, price_data, trading_dates)
    basket_index = build_basket_index(basket_returns, trading_dates)

    for strategy_id, rules in STRATEGY_RULES.items():
        decisions = compute_daily_risk_decisions(
            trading_dates=trading_dates,
            basket_returns=basket_returns,
            basket_index=basket_index,
            rules=rules,
        )
        assert len(decisions) == len(trading_dates)
        assert all(0.0 <= d.target_exposure <= 1.0 for d in decisions)

        nav_curve, trades, exposure_log = simulate_basket(
            tickers=TICKERS,
            price_data=price_data,
            trading_dates=trading_dates,
            decisions=decisions,
            tc_bps=10,
            slip_bps=10,
            rebalance_freq="monthly",
        )
        assert len(nav_curve) == len(trading_dates)
        assert all(nav > 0 for _, nav in nav_curve)

        metrics = compute_metrics(strategy_id, nav_curve, trades, exposure_log, nav_curve)
        required_keys = [
            "total_return", "annualized_return", "max_drawdown", "sharpe_like",
            "sortino_like", "calmar", "worst_month", "best_month", "monthly_hit_rate",
            "exposure_ratio", "average_cash_ratio", "turnover",
            "upside_capture_vs_static", "downside_capture_vs_static",
            "return_retained_ratio", "drawdown_reduction_ratio",
            "top_5_day_contribution", "top_10_day_contribution", "top_5_ticker_contribution",
        ]
        for key in required_keys:
            assert key in metrics, f"{strategy_id}: missing {key}"

        shadow_rows = generate_shadow_log(strategy_id, "et_plus_energy", TICKERS, decisions, trading_dates)
        assert len(shadow_rows) == len(TICKERS) * len(trading_dates)
        assert {"target_weight", "trigger_reason", "rebalance_flag"}.issubset(shadow_rows[0].keys())

        out = tmp_path / f"{strategy_id}_summary.json"
        write_performance_summary([metrics], out)
        payload = json.loads(out.read_text())
        assert payload["strategies"][0]["strategy"] == strategy_id


def test_strategy_fingerprints_are_deterministic_and_committed():
    fp_path = OUTPUTS_DIR / "strategy_fingerprint.json"
    assert fp_path.exists(), "strategy_fingerprint.json must exist in outputs/"
    committed = json.loads(fp_path.read_text())
    committed_map = {row["strategy_id"]: row["fingerprint_hash"] for row in committed["strategies"]}

    generated = {}
    for strategy_id, rules in STRATEGY_RULES.items():
        fp = generate_strategy_fingerprint(
            strategy_id=strategy_id,
            phase="phase5_1_frozen",
            basket="et_plus_energy",
            rules=rules,
            rebalance_freq="monthly",
        )
        generated[strategy_id] = fp["fingerprint_hash"]
        fp2 = generate_strategy_fingerprint(
            strategy_id=strategy_id,
            phase="phase5_1_frozen",
            basket="et_plus_energy",
            rules=rules,
            rebalance_freq="monthly",
        )
        assert fp2["fingerprint_hash"] == fp["fingerprint_hash"]

    assert committed_map == generated


def test_risk_engine_accepts_no_pnl_inputs():
    import inspect
    from risk_engine import compute_daily_risk_decisions

    params = inspect.signature(compute_daily_risk_decisions).parameters
    forbidden = {"strategy_pnl", "cumulative_return", "portfolio_nav", "realized_strategy_performance"}
    assert not forbidden.intersection(params.keys())
