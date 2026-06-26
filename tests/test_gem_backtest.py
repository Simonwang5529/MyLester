"""Tests for GemBacktestService — walk-forward hidden-gem backtest.

Uses a deterministic price stub so tests are fast and reproducible.
The stub generates linear price series with per-ticker slopes so we can
predict which tickers score highest and verify the alpha maths.
"""
from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mypeice.agents.investment.gem_backtest import (
    GemBacktestService,
    _compute_weights,
    _late_stage_penalty,
    _score_as_of,
    _trend_entry_score,
)
from mypeice.api import main

# ── Price stub ────────────────────────────────────────────────────────────────

class _LinearPriceProvider:
    """Generates a linear price series starting at 100 with per-ticker slope.

    NVDA slope=3.0 → strong uptrend (high momentum score)
    MSFT slope=0.5 → mild uptrend
    QQQ  slope=0.2 → flat benchmark
    *    slope=0.1 → default (flat)
    """
    SLOPES: dict[str, float] = {"NVDA": 3.0, "MSFT": 0.5, "QQQ": 0.2}
    DAYS = 260   # ~1 trading year worth of rows

    def get_price_range(
        self, ticker: str, start_date: str, end_date: str
    ) -> list[dict[str, Any]]:
        from datetime import date, timedelta

        slope = self.SLOPES.get(ticker.upper(), 0.1)
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
        rows = []
        price = 100.0
        current = start
        day_idx = 0
        while current <= end:
            rows.append({
                "ticker": ticker.upper(),
                "date": current.isoformat(),
                "close": round(price + slope * day_idx, 4),
                "volume": 1_000_000.0,
            })
            current += timedelta(days=1)
            day_idx += 1
        return rows


# ── Unit tests ────────────────────────────────────────────────────────────────

def test_gem_backtest_returns_completed_status() -> None:
    svc = GemBacktestService(price_provider=_LinearPriceProvider())
    result = svc.run_walk_forward(
        universe=["NVDA", "MSFT", "GOOGL"],
        start_date="2025-01-01",
        end_date="2025-06-01",
        lookback_days=63,
        hold_days=21,
        rebalance_days=21,
        top_k=2,
        budget=10000,
        benchmark="QQQ",
        min_history_points=20,
    )
    assert result["status"] == "completed"
    assert result["periods_tested"] >= 1
    assert result["universe_size"] == 3


def test_gem_backtest_nvda_beats_flat_benchmark() -> None:
    """NVDA slope=3 >> QQQ slope=0.2, so strategy should have positive alpha."""
    svc = GemBacktestService(price_provider=_LinearPriceProvider())
    result = svc.run_walk_forward(
        universe=["NVDA", "MSFT"],
        start_date="2025-01-01",
        end_date="2025-09-01",
        lookback_days=63,
        hold_days=30,
        rebalance_days=30,
        top_k=1,
        budget=10000,
        benchmark="QQQ",
        min_history_points=20,
    )
    assert result["status"] == "completed"
    # NVDA grows faster than QQQ → positive total alpha
    assert result["alpha_vs_benchmark_pct"] > 0
    assert result["total_return_pct"] > result["benchmark_return_pct"]


def test_gem_backtest_hit_rate_in_valid_range() -> None:
    svc = GemBacktestService(price_provider=_LinearPriceProvider())
    result = svc.run_walk_forward(
        universe=["NVDA", "MSFT", "GOOGL"],
        start_date="2025-01-01",
        end_date="2025-09-01",
        lookback_days=63,
        hold_days=21,
        rebalance_days=21,
        top_k=2,
        budget=10000,
        benchmark="QQQ",
        min_history_points=20,
    )
    assert 0.0 <= result["hit_rate_pct"] <= 100.0
    assert 0.0 <= result["beat_benchmark_rate_pct"] <= 100.0


def test_gem_backtest_capital_compounds_correctly() -> None:
    svc = GemBacktestService(price_provider=_LinearPriceProvider())
    result = svc.run_walk_forward(
        universe=["NVDA"],
        start_date="2025-01-01",
        end_date="2025-09-01",
        lookback_days=63,
        hold_days=30,
        rebalance_days=30,
        top_k=1,
        budget=5000,
        benchmark="QQQ",
        min_history_points=20,
    )
    assert result["status"] == "completed"
    final = result["final_value"]
    total_pct = result["total_return_pct"]
    # final_value should be consistent with total_return_pct
    implied_final = 5000 * (1 + total_pct / 100)
    assert abs(final - implied_final) < 2.0  # within $2 rounding


def test_gem_backtest_rejects_invalid_params() -> None:
    svc = GemBacktestService(price_provider=_LinearPriceProvider())
    with pytest.raises(ValueError, match="start_date must be before end_date"):
        svc.run_walk_forward(
            start_date="2025-09-01",
            end_date="2025-01-01",
        )
    with pytest.raises(ValueError):
        svc.run_walk_forward(
            start_date="2025-01-01",
            end_date="2025-09-01",
            lookback_days=5,  # too short
        )


def test_gem_backtest_insufficient_data_status() -> None:
    class EmptyProvider:
        def get_price_range(self, ticker, start_date, end_date):
            return []

    svc = GemBacktestService(price_provider=EmptyProvider())  # type: ignore[arg-type]
    result = svc.run_walk_forward(
        universe=["NVDA", "MSFT"],
        start_date="2025-01-01",
        end_date="2025-06-01",
    )
    assert result["status"] == "insufficient_data"


def test_score_as_of_ranks_high_slope_ticker_above_low() -> None:
    """_score_as_of should give NVDA-like slope a higher score than flat ticker."""
    from datetime import date, timedelta

    def _make_rows(ticker: str, slope: float, n: int = 100) -> list[dict[str, Any]]:
        start = date(2025, 1, 1)
        return [
            {
                "ticker": ticker,
                "date": (start + timedelta(days=i)).isoformat(),
                "close": round(100 + slope * i, 4),
                "volume": 500_000.0,
            }
            for i in range(n)
        ]

    decision = date(2025, 4, 1)
    high_slope = _make_rows("HIGH", 2.5)
    flat = _make_rows("FLAT", 0.01)

    score_high = _score_as_of(high_slope, decision, min_history_points=20)
    score_flat = _score_as_of(flat, decision, min_history_points=20)

    assert score_high is not None
    assert score_flat is not None
    assert score_high["score"] > score_flat["score"]


def test_late_stage_penalty_rises_for_overextended_setup() -> None:
    extended = _late_stage_penalty(ret_21=0.42, ret_63=1.20, price_vs_52w_high=0.998)
    early = _late_stage_penalty(ret_21=0.12, ret_63=0.28, price_vs_52w_high=0.91)
    assert extended > early


def test_trend_entry_score_prefers_in_trend_not_at_top() -> None:
    healthy = _trend_entry_score(
        ret_21=0.14,
        ret_63=0.36,
        price_vs_52w_high=0.93,
        range_position_252=0.78,
        volume_trend=0.25,
        drawdown_63=-0.08,
    )
    exhausted = _trend_entry_score(
        ret_21=0.38,
        ret_63=1.05,
        price_vs_52w_high=0.999,
        range_position_252=0.98,
        volume_trend=0.40,
        drawdown_63=-0.04,
    )
    assert healthy > exhausted


def test_gem_backtest_api_endpoint(monkeypatch) -> None:
    svc = GemBacktestService(price_provider=_LinearPriceProvider())
    monkeypatch.setattr(main, "gem_backtest_service", svc)
    client = TestClient(main.app)

    resp = client.post(
        "/investment/gems/backtest",
        json={
            "universe": ["NVDA", "MSFT"],
            "start_date": "2025-01-01",
            "end_date": "2025-06-01",
            "lookback_days": 63,
            "hold_days": 21,
            "rebalance_days": 21,
            "top_k": 1,
            "budget": 10000,
            "benchmark": "QQQ",
            "min_history_points": 20,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["agent"] == "gem_backtest"
    assert body["status"] in {"completed", "insufficient_data"}
    assert "warnings" in body


def test_gem_backtest_top_ticker_stats_present() -> None:
    svc = GemBacktestService(price_provider=_LinearPriceProvider())
    result = svc.run_walk_forward(
        universe=["NVDA", "MSFT", "GOOGL"],
        start_date="2025-01-01",
        end_date="2025-09-01",
        lookback_days=63,
        hold_days=30,
        rebalance_days=30,
        top_k=2,
        budget=10000,
        benchmark="QQQ",
        min_history_points=20,
    )
    if result["status"] == "completed":
        stats = result["top_ticker_stats"]
        assert isinstance(stats, list)
        for row in stats:
            assert "ticker" in row
            assert "avg_alpha_pct" in row
            assert "times_selected" in row


# ── Risk control tests ────────────────────────────────────────────────────────

_SHARED = dict(
    universe=["NVDA", "MSFT", "GOOGL"],
    start_date="2025-01-01",
    end_date="2025-09-01",
    lookback_days=63,
    hold_days=30,
    rebalance_days=30,
    top_k=2,
    budget=10000,
    benchmark="QQQ",
    min_history_points=20,
)


def test_risk_metrics_present() -> None:
    """New risk metric fields must be present in every completed result."""
    svc = GemBacktestService(price_provider=_LinearPriceProvider())
    result = svc.run_walk_forward(**_SHARED)
    assert result["status"] == "completed"
    for field in (
        "max_drawdown_pct", "worst_period_return_pct",
        "annualized_volatility_pct", "sharpe_ratio",
        "calmar_ratio", "total_turnover_pct",
        "stops_fired", "total_cost_paid",
    ):
        assert field in result, f"missing field: {field}"
    assert result["max_drawdown_pct"] <= 0   # drawdown is always ≤ 0
    assert result["stops_fired"] == 0        # no stop-loss configured


def test_stop_loss_fires_on_declining_ticker() -> None:
    """With a very tight stop (1%), a declining ticker should trigger the stop."""
    from datetime import date, timedelta

    class DecliningProvider:
        """CRASH drops 5% per day; QQQ stays flat."""
        def get_price_range(self, ticker, start_date, end_date):
            start = date.fromisoformat(start_date)
            end = date.fromisoformat(end_date)
            rows = []
            current = start
            day = 0
            while current <= end:
                if ticker.upper() == "CRASH":
                    price = max(1.0, 100.0 * (0.95 ** day))
                else:
                    price = 100.0
                rows.append({"ticker": ticker.upper(), "date": current.isoformat(),
                              "close": round(price, 4), "volume": 500_000.0})
                current += timedelta(days=1)
                day += 1
            return rows

    svc = GemBacktestService(price_provider=DecliningProvider())
    result = svc.run_walk_forward(
        universe=["CRASH"],
        start_date="2025-04-01",
        end_date="2025-09-01",
        lookback_days=63,
        hold_days=30,
        rebalance_days=30,
        top_k=1,
        budget=5000,
        benchmark="QQQ",
        min_history_points=20,
        stop_loss_pct=0.01,   # 1% stop — should fire immediately on a -5%/day ticker
    )
    if result["status"] == "completed":
        assert result["stops_fired"] > 0


def test_exit_engine_backtest_records_exit_attribution() -> None:
    class PostEntryDropProvider:
        def get_price_range(self, ticker, start_date, end_date):
            from datetime import date, timedelta

            start = date.fromisoformat(start_date)
            end = date.fromisoformat(end_date)
            rows = []
            current = start
            while current <= end:
                if ticker.upper() == "DROP" and current >= date(2025, 4, 5):
                    price = 91.0
                else:
                    price = 100.0
                rows.append({
                    "ticker": ticker.upper(),
                    "date": current.isoformat(),
                    "close": price,
                    "low": price,
                    "high": price,
                    "volume": 500_000.0,
                })
                current += timedelta(days=1)
            return rows

    svc = GemBacktestService(price_provider=PostEntryDropProvider())
    result = svc.run_walk_forward(
        universe=["DROP"],
        start_date="2025-04-01",
        end_date="2025-05-20",
        lookback_days=30,
        hold_days=10,
        rebalance_days=10,
        top_k=1,
        budget=5000,
        benchmark="QQQ",
        min_history_points=20,
        exit_engine_enabled=True,
    )
    assert result["status"] == "completed"
    pick = result["periods"][0]["picks"][0]
    assert pick["exit_trigger"] == "hard_stop"
    assert pick["exit_decision"] == "sell"
    assert pick["stop_fired"] is True
    assert pick["holding_days"] is not None
    assert result["exit_trigger_counts"]["hard_stop"] >= 1


def test_stop_loss_limits_worst_period() -> None:
    """Stop-loss should make worst_period_return_pct less negative than baseline."""
    svc = GemBacktestService(price_provider=_LinearPriceProvider())
    baseline = svc.run_walk_forward(**_SHARED)
    with_stop = svc.run_walk_forward(**_SHARED, stop_loss_pct=0.30)
    if baseline["status"] == "completed" and with_stop["status"] == "completed":
        # worst period with stop ≥ worst period without (or equal if no stops fired)
        assert with_stop["worst_period_return_pct"] >= baseline["worst_period_return_pct"] - 0.01


def test_inverse_volatility_sizing_reduces_high_vol_weight() -> None:
    """Inverse-vol sizing should give NVDA (steep slope = high vol) less weight than equal."""
    # Simulate two candidates: high-vol and low-vol
    high_vol = {"ticker": "NVDA", "score": 80.0, "volatility_63d": 0.03}
    low_vol  = {"ticker": "MSFT", "score": 70.0, "volatility_63d": 0.01}

    weights = _compute_weights(
        [high_vol, low_vol], {}, date(2025, 1, 1),
        method="inverse_volatility", max_weight=1.0
    )
    # low_vol should get higher weight
    assert weights[1] > weights[0]
    assert abs(sum(weights) - 1.0) < 1e-6


def test_max_position_weight_cap_enforced() -> None:
    """No weight should exceed max_position_weight."""
    candidates = [
        {"ticker": "A", "score": 90.0, "volatility_63d": 1e-6},  # would be huge inverse-vol
        {"ticker": "B", "score": 70.0, "volatility_63d": 0.02},
        {"ticker": "C", "score": 60.0, "volatility_63d": 0.03},
    ]
    cap = 0.50
    weights = _compute_weights(
        candidates, {}, date(2025, 1, 1),
        method="inverse_volatility", max_weight=cap
    )
    for w in weights:
        assert w <= cap + 1e-6


def test_max_consecutive_picks_excludes_repeated_ticker() -> None:
    """A ticker that has been picked max_consecutive_picks times should be excluded."""
    svc = GemBacktestService(price_provider=_LinearPriceProvider())
    result = svc.run_walk_forward(
        **_SHARED,
        max_consecutive_picks=2,
    )
    if result["status"] != "completed":
        return
    # Verify no ticker appears more than 2 consecutive times in picks
    selected_by_period = [
        {p["ticker"] for p in period["picks"]} for period in result["periods"]
    ]
    for ticker in {t for s in selected_by_period for t in s}:
        consecutive = 0
        max_run = 0
        for s in selected_by_period:
            if ticker in s:
                consecutive += 1
                max_run = max(max_run, consecutive)
            else:
                consecutive = 0
        assert max_run <= 2, f"{ticker} exceeded max_consecutive_picks=2"


def test_low_position_cap_leaves_remainder_in_cash() -> None:
    """If cap * positions < 100%, the backtest should hold the remainder as cash."""
    svc = GemBacktestService(price_provider=_LinearPriceProvider())
    result = svc.run_walk_forward(
        **_SHARED,
        max_position_weight=0.10,
    )
    assert result["status"] == "completed"
    first_period = result["periods"][0]
    assert first_period["cash_weight"] == pytest.approx(0.80)
    assert all(pick["weight"] <= 0.10 for pick in first_period["picks"])


def test_transaction_costs_reduce_net_return() -> None:
    """Adding transaction costs should lower total return."""
    svc = GemBacktestService(price_provider=_LinearPriceProvider())
    no_cost = svc.run_walk_forward(**_SHARED)
    with_cost = svc.run_walk_forward(**_SHARED, transaction_cost_bps=20, slippage_bps=10)
    if no_cost["status"] == "completed" and with_cost["status"] == "completed":
        assert with_cost["total_return_pct"] <= no_cost["total_return_pct"]
        assert with_cost["total_cost_paid"] > 0


def test_run_scenarios_returns_four_scenarios() -> None:
    """run_scenarios() should return exactly 4 preset scenarios."""
    svc = GemBacktestService(price_provider=_LinearPriceProvider())
    result = svc.run_scenarios(**_SHARED)
    assert result["agent"] == "gem_backtest_scenarios"
    assert len(result["comparison"]) == 4
    names = {s["scenario"] for s in result["comparison"]}
    assert names == {"baseline", "stop_loss_15", "vol_sizing", "full_controls"}


def test_scenarios_api_endpoint(monkeypatch) -> None:
    svc = GemBacktestService(price_provider=_LinearPriceProvider())
    monkeypatch.setattr(main, "gem_backtest_service", svc)
    client = TestClient(main.app)
    resp = client.post(
        "/investment/gems/backtest/scenarios",
        json={
            "universe": ["NVDA", "MSFT"],
            "start_date": "2025-01-01",
            "end_date": "2025-06-01",
            "lookback_days": 63,
            "hold_days": 21,
            "rebalance_days": 21,
            "top_k": 1,
            "min_history_points": 20,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["agent"] == "gem_backtest_scenarios"
    assert len(body["comparison"]) == 4


# ── get_current_candidates + live API endpoint ────────────────────────────────

def test_get_current_candidates_returns_scored_list() -> None:
    """get_current_candidates() should score the universe and return top_n candidates."""
    svc = GemBacktestService(price_provider=_LinearPriceProvider())
    result = svc.get_current_candidates(
        universe=["NVDA", "MSFT", "GOOGL"],
        top_n=2,
        lookback_days=63,
        min_history_points=20,
    )
    assert "candidates" in result
    assert "as_of" in result
    assert result["top_n"] == 2
    # With enough history, should score at least 1 ticker
    if result["scored_count"] > 0:
        assert len(result["candidates"]) <= 2
        for c in result["candidates"]:
            assert "ticker" in c
            assert "score" in c
            assert "features" in c
            # volatility_63d should be stripped from public output
            assert "volatility_63d" not in c


def test_get_current_candidates_excludes_owned() -> None:
    """excluded_tickers should not appear in candidates."""
    svc = GemBacktestService(price_provider=_LinearPriceProvider())
    result = svc.get_current_candidates(
        universe=["NVDA", "MSFT", "GOOGL"],
        top_n=5,
        lookback_days=63,
        min_history_points=20,
        excluded_tickers={"NVDA"},
    )
    tickers = [c["ticker"] for c in result["candidates"]]
    assert "NVDA" not in tickers


def test_gem_candidates_api_endpoint(monkeypatch) -> None:
    """GET /investment/gems/candidates should return scored candidates."""
    svc = GemBacktestService(price_provider=_LinearPriceProvider())
    monkeypatch.setattr(main, "gem_backtest_service", svc)
    client = TestClient(main.app)

    resp = client.get("/investment/gems/candidates?top_n=3&lookback_days=63&exclude_owned=false")
    assert resp.status_code == 200
    body = resp.json()
    assert "candidates" in body
    assert "as_of" in body
    assert body["top_n"] == 3


def test_email_digest_gem_section_renders() -> None:
    """_build_gem_section should render a table when candidates are present."""
    from mypeice.agents.investment.email_digest import EmailDigestService

    svc = EmailDigestService()
    gem_data = {
        "as_of": "2026-06-01",
        "candidates": [
            {
                "ticker": "RKLB",
                "score": 72.5,
                "features": {
                    "momentum_63d_pct": 28.4,
                    "volatility_63d_pct": 55.2,
                    "max_drawdown_63d_pct": -12.3,
                },
            },
        ],
    }
    html = svc._build_gem_section(gem_data)  # noqa: SLF001
    assert "RKLB" in html
    assert "72.5" in html
    assert "Gem Candidates" in html
    assert "28.4" in html


def test_email_digest_gem_section_empty_when_no_candidates() -> None:
    from mypeice.agents.investment.email_digest import EmailDigestService

    svc = EmailDigestService()
    assert svc._build_gem_section(None) == ""  # noqa: SLF001
    assert svc._build_gem_section({"candidates": []}) == ""  # noqa: SLF001
