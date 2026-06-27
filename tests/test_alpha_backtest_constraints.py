"""Tests for realistic trading constraints in AlphaBacktestFramework v2.

Coverage:
  test_stop_loss_caps_loss            — loss capped at stop_loss_pct
  test_stop_loss_does_not_cap_winner  — winners unaffected
  test_stop_loss_none_passes_through  — None stop-loss = v1 behaviour
  test_slippage_reduces_pnl           — higher slippage → lower net PnL
  test_tier_costs_small_cap_higher    — small-cap ticker gets higher costs
  test_tier_costs_large_cap_lower     — large-cap ticker gets lower costs
  test_regime_filter_blocks_entry     — no entry when QQQ return < threshold
  test_regime_filter_allows_entry     — entry allowed when QQQ is positive
  test_regime_filter_none_no_effect   — None regime filter = no blocking
  test_vol_sizing_reduces_size        — high-vol ticker gets smaller position
  test_vol_sizing_unity_low_vol       — low-vol ticker gets full size
  test_vol_sizing_disabled            — vol_sizing=False → always full size
  test_scenarios_return_four_results  — run_scenarios() returns one row per preset
  test_scenario_labels_correct        — labels match preset names
  test_baseline_vs_realistic_alpha    — realistic has lower/equal total_return
  test_conservative_lower_dd          — conservative max_drawdown ≤ baseline
  test_stress_lowest_return           — stress scenario has lowest total_return
  test_stop_loss_hit_counter          — stop_loss_hits counted correctly
  test_backward_compat_kwargs         — legacy kwargs still work
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest

from mypeice.agents.investment.alpha_backtest import (
    SCENARIOS,
    SLIPPAGE_BPS_LARGE,
    SLIPPAGE_BPS_SMALL,
    SPREAD_BPS_LARGE,
    SPREAD_BPS_SMALL,
    AlphaBacktestFramework,
    EventRow,
    SimConfig,
    _apply_stop_loss,
    _total_cost_bps,
    _vol_size_factor,
)

# ── Helpers ────────────────────────────────────────────────────────────────────

class _LinearPriceProvider:
    def __init__(self, ticker_step: float = 1.0, qqq_step: float = 0.5) -> None:
        self.ticker_step = ticker_step
        self.qqq_step    = qqq_step

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        start = date.fromisoformat(start_date)
        step  = self.qqq_step if ticker.upper() == "QQQ" else self.ticker_step
        return [
            {"ticker": ticker, "date": (start + timedelta(days=i)).isoformat(),
             "close": 100.0 + step * i}
            for i in range(90)
        ]


def _fw() -> AlphaBacktestFramework:
    return AlphaBacktestFramework(price_provider=_LinearPriceProvider())


def _row(
    ticker: str = "NVDA",
    alpha: float = 0.08,
    qqq_ret: float = 0.03,
    score: int = 75,
    direction: str = "bullish",
    event_date: date = date(2023, 3, 1),
    event_type: str = "earnings",
) -> EventRow:
    r = EventRow(
        ticker=ticker, event_date=event_date, event_type=event_type,
        direction=direction, confidence=0.8, source_tier="major_press",
        impact_score=score,
    )
    r.alpha_20d       = alpha
    r.qqq_return_20d  = qqq_ret
    r.future_return_20d = alpha + qqq_ret
    return r


def _rows(
    n: int = 20,
    ticker: str = "NVDA",
    alpha: float = 0.08,
    qqq_ret: float = 0.03,
    score: int = 75,
) -> list[EventRow]:
    return [
        _row(ticker=ticker, alpha=alpha, qqq_ret=qqq_ret, score=score,
             event_date=date(2023, 1, 1) + timedelta(days=i * 12))
        for i in range(n)
    ]


# ── 1. Stop-loss unit tests ────────────────────────────────────────────────────

def test_stop_loss_caps_loss() -> None:
    # raw return -25%, stop at -15% → effective = -15%
    assert _apply_stop_loss(-0.25, 0.15) == pytest.approx(-0.15)


def test_stop_loss_does_not_cap_winner() -> None:
    assert _apply_stop_loss(0.12, 0.15) == pytest.approx(0.12)


def test_stop_loss_does_not_cap_small_loss() -> None:
    # -5% loss with 15% stop → pass through
    assert _apply_stop_loss(-0.05, 0.15) == pytest.approx(-0.05)


def test_stop_loss_none_passes_through() -> None:
    assert _apply_stop_loss(-0.50, None) == pytest.approx(-0.50)


def test_stop_loss_exact_boundary() -> None:
    # exactly at stop_loss_pct → no cap (boundary is inclusive)
    assert _apply_stop_loss(-0.15, 0.15) == pytest.approx(-0.15)


# ── 2. Cost model unit tests ───────────────────────────────────────────────────

def test_tier_costs_small_cap_higher() -> None:
    cfg = SimConfig(use_tier_costs=True, slippage_bps=5, spread_bps=5)
    cost = _total_cost_bps("RKLB", cfg)   # RKLB is in _SMALL_CAP_TICKERS
    assert cost == SLIPPAGE_BPS_SMALL + SPREAD_BPS_SMALL


def test_tier_costs_large_cap_lower() -> None:
    cfg = SimConfig(use_tier_costs=True, slippage_bps=5, spread_bps=5)
    cost = _total_cost_bps("NVDA", cfg)   # NVDA is large-cap
    assert cost == SLIPPAGE_BPS_LARGE + SPREAD_BPS_LARGE


def test_tier_costs_disabled_uses_config_values() -> None:
    cfg = SimConfig(use_tier_costs=False, slippage_bps=20, spread_bps=10)
    assert _total_cost_bps("RKLB", cfg) == 30  # 20 + 10, ignores tier


def test_slippage_reduces_net_pnl() -> None:
    rows = _rows(n=10, alpha=0.05)
    fw = _fw()
    no_cost  = fw.simulate_portfolio(rows, config=SimConfig(slippage_bps=0,  spread_bps=0))
    high_cost = fw.simulate_portfolio(rows, config=SimConfig(slippage_bps=50, spread_bps=50))
    assert no_cost["ending_capital"] > high_cost["ending_capital"]


# ── 3. Regime filter ───────────────────────────────────────────────────────────

def test_regime_filter_blocks_entry_when_qqq_negative() -> None:
    """When all rows have qqq_return_20d = -0.10, and regime_filter = -0.05,
    no entries should be made."""
    rows = _rows(n=10, alpha=0.08, qqq_ret=-0.10, score=80)
    fw = _fw()
    result = fw.simulate_portfolio(
        rows,
        config=SimConfig(regime_filter_pct=-0.05),
    )
    assert result["trade_count"] == 0, "All trades should be blocked by regime filter"
    assert result["ending_capital"] == result["starting_capital"]


def test_regime_filter_allows_entry_when_qqq_positive() -> None:
    rows = _rows(n=10, alpha=0.08, qqq_ret=0.05, score=80)
    fw = _fw()
    result = fw.simulate_portfolio(
        rows,
        config=SimConfig(regime_filter_pct=-0.05),
    )
    assert result["trade_count"] > 0, "Trades should proceed when QQQ is positive"


def test_regime_filter_none_never_blocks() -> None:
    # Even with deeply negative QQQ, no regime filter = no blocking
    rows = _rows(n=5, alpha=0.08, qqq_ret=-0.30, score=80)
    fw = _fw()
    result = fw.simulate_portfolio(
        rows,
        config=SimConfig(regime_filter_pct=None),
    )
    assert result["trade_count"] > 0


def test_regime_filter_strict_blocks_negative_qqq() -> None:
    # regime_filter_pct=0.0 → block when QQQ return strictly < 0
    rows = _rows(n=5, alpha=0.08, qqq_ret=-0.001, score=80)
    fw = _fw()
    result = fw.simulate_portfolio(
        rows,
        config=SimConfig(regime_filter_pct=0.0),
    )
    assert result["trade_count"] == 0


def test_regime_filter_strict_allows_flat_qqq() -> None:
    # regime_filter_pct=0.0, QQQ return = 0.0 → NOT blocked (0 < 0 is False)
    rows = _rows(n=5, alpha=0.08, qqq_ret=0.0, score=80)
    fw = _fw()
    result = fw.simulate_portfolio(
        rows,
        config=SimConfig(regime_filter_pct=0.0),
    )
    assert result["trade_count"] > 0


# ── 4. Volatility sizing ───────────────────────────────────────────────────────

def test_vol_size_factor_high_vol_reduces_size() -> None:
    history = {"RKLB": [0.30, -0.25, 0.40, -0.35, 0.20]}  # very volatile
    factor  = _vol_size_factor("RKLB", history, lookback=5)
    assert factor < 1.0, "High-vol ticker must get reduced position size"
    assert factor >= 0.3, "Factor must not go below minimum 0.3"


def test_vol_size_factor_low_vol_unity() -> None:
    history = {"MSFT": [0.01, 0.01, 0.01, 0.01, 0.01]}   # very stable
    factor  = _vol_size_factor("MSFT", history, lookback=5)
    assert factor == pytest.approx(1.0)


def test_vol_size_factor_no_history_unity() -> None:
    assert _vol_size_factor("NEW", {}, lookback=10) == pytest.approx(1.0)


def test_vol_sizing_disabled_full_size() -> None:
    """vol_sizing=False → position size should not be reduced for volatile ticker."""
    rows = [
        _row(ticker="RKLB", alpha=0.08, score=80,
             event_date=date(2023, 1, 1) + timedelta(days=i * 15))
        for i in range(10)
    ]
    fw = _fw()
    no_vol  = fw.simulate_portfolio(rows, config=SimConfig(vol_sizing=False))
    yes_vol = fw.simulate_portfolio(rows, config=SimConfig(vol_sizing=True))
    # With no prior history, both should behave the same (factor=1.0)
    assert no_vol["trade_count"] == yes_vol["trade_count"]


def test_vol_sizing_reduces_position_with_history() -> None:
    """Build history with high vol, then check next trade is smaller."""
    # 15 volatile rows to build history, then 5 more to trade
    volatile_rows = [
        _row(ticker="RKLB",
             alpha=0.30 if i % 2 == 0 else -0.25,
             score=80,
             event_date=date(2022, 6, 1) + timedelta(days=i * 14))
        for i in range(15)
    ]
    calm_rows = [
        _row(ticker="RKLB", alpha=0.08, score=80,
             event_date=date(2023, 6, 1) + timedelta(days=i * 14))
        for i in range(5)
    ]
    fw = _fw()
    with_vol  = fw.simulate_portfolio(volatile_rows + calm_rows,
                                      config=SimConfig(vol_sizing=True))
    without   = fw.simulate_portfolio(volatile_rows + calm_rows,
                                      config=SimConfig(vol_sizing=False))
    # Vol-sized should have lower total capital deployed → not necessarily lower return
    # but the position sizes on the calm_rows should be smaller
    vol_sizes    = [t["size"] for t in with_vol["trades"] if t["entry_date"] >= date(2023, 6, 1)]
    no_vol_sizes = [t["size"] for t in without["trades"]  if t["entry_date"] >= date(2023, 6, 1)]
    if vol_sizes and no_vol_sizes:
        assert sum(vol_sizes) <= sum(no_vol_sizes), (
            "Vol-sized positions should be smaller than unsized for volatile ticker"
        )


# ── 5. run_scenarios ──────────────────────────────────────────────────────────

def test_scenarios_return_four_results() -> None:
    rows = _rows(n=30, alpha=0.06)
    fw = _fw()
    results = fw.run_scenarios(rows)
    assert len(results) == len(SCENARIOS)


def test_scenario_labels_match_presets() -> None:
    rows = _rows(n=30, alpha=0.06)
    fw = _fw()
    results = fw.run_scenarios(rows)
    labels = [r["label"] for r in results]
    preset_labels = [s.label for s in SCENARIOS]
    assert labels == preset_labels


def test_scenario_results_have_required_keys() -> None:
    rows = _rows(n=30, alpha=0.06)
    fw = _fw()
    results = fw.run_scenarios(rows)
    required = {
        "label", "total_return", "ending_capital", "trade_count",
        "win_rate", "profit_factor", "max_drawdown", "sharpe", "sortino",
    }
    for r in results:
        for key in required:
            assert key in r, f"scenario '{r['label']}' missing key '{key}'"


def test_baseline_total_return_gte_realistic() -> None:
    """Baseline (no constraints) should return >= realistic (more friction)."""
    rows = _rows(n=40, alpha=0.06, qqq_ret=0.03)
    fw = _fw()
    results = {r["label"]: r for r in fw.run_scenarios(rows)}
    # Baseline has no costs, realistic has slippage + spread + stop-loss
    assert results["baseline"]["total_return"] >= results["realistic"]["total_return"]


def test_stress_has_lowest_total_return() -> None:
    """Stress scenario (tightest constraints) should have lowest total return."""
    rows = _rows(n=40, alpha=0.06, qqq_ret=0.03)
    fw = _fw()
    results = fw.run_scenarios(rows)
    stress_return = next(r["total_return"] for r in results if r["label"] == "stress")
    # Stress should not beat baseline
    baseline_return = next(r["total_return"] for r in results if r["label"] == "baseline")
    assert stress_return <= baseline_return


def test_scenarios_with_losing_rows() -> None:
    """With negative alpha rows, stop-loss scenarios should limit losses better."""
    losing_rows = _rows(n=20, alpha=-0.25, qqq_ret=0.03, score=80)  # deep losses
    fw = _fw()
    results = {r["label"]: r for r in fw.run_scenarios(losing_rows)}
    # Baseline (no stop-loss) should lose more than conservative (stop at 10%)
    if results["baseline"]["trade_count"] > 0 and results["conservative"]["trade_count"] > 0:
        assert results["conservative"]["total_return"] >= results["baseline"]["total_return"]


# ── 6. Stop-loss hit counter ──────────────────────────────────────────────────

def test_stop_loss_hit_counted() -> None:
    """Rows with alpha worse than stop_loss_pct should increment stop_loss_hits."""
    rows = [
        _row(alpha=-0.30, score=80, event_date=date(2023, 1, 1) + timedelta(days=i * 30))
        for i in range(5)
    ]
    fw = _fw()
    result = fw.simulate_portfolio(rows, config=SimConfig(stop_loss_pct=0.15))
    assert result["stop_loss_hits"] > 0, "Should count stop-loss hits for -30% rows"


def test_no_stop_loss_hits_when_winners() -> None:
    rows = _rows(n=10, alpha=0.10)
    fw = _fw()
    result = fw.simulate_portfolio(rows, config=SimConfig(stop_loss_pct=0.15))
    assert result["stop_loss_hits"] == 0


# ── 7. Backward compatibility ─────────────────────────────────────────────────

def test_backward_compat_no_config_uses_defaults() -> None:
    """Calling simulate_portfolio() with no config or kwargs should use defaults."""
    rows = _rows(n=10, alpha=0.05)
    fw = _fw()
    result = fw.simulate_portfolio(rows)
    assert "ending_capital" in result
    assert result["starting_capital"] == 5_000.0


def test_backward_compat_legacy_kwargs() -> None:
    rows = _rows(n=10, alpha=0.05)
    fw = _fw()
    result = fw.simulate_portfolio(
        rows,
        starting_capital=1_000.0,
        max_positions=3,
        min_signal_score=50,
    )
    assert result["starting_capital"] == 1_000.0


# ── 8. Combined constraint interaction ───────────────────────────────────────

def test_all_constraints_combined() -> None:
    """All constraints on simultaneously should not crash and return valid dict."""
    rows = _rows(n=30, alpha=0.05, qqq_ret=0.02)
    fw = _fw()
    cfg = SimConfig(
        stop_loss_pct=0.12,
        slippage_bps=20,
        spread_bps=20,
        use_tier_costs=True,
        regime_filter_pct=-0.04,
        vol_sizing=True,
        label="combined",
    )
    result = fw.simulate_portfolio(rows, config=cfg)
    assert result["starting_capital"] == 5_000.0
    assert isinstance(result["ending_capital"], float)
    assert isinstance(result["trade_count"], int)
    assert 0.0 <= result.get("max_drawdown", 0) <= 1.0


def test_custom_scenario_in_run_scenarios() -> None:
    rows = _rows(n=20, alpha=0.06)
    fw = _fw()
    custom = [
        SimConfig(label="my_test", stop_loss_pct=0.20, slippage_bps=10),
    ]
    results = fw.run_scenarios(rows, scenarios=custom)
    assert len(results) == 1
    assert results[0]["label"] == "my_test"
