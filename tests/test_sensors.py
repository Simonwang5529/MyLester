from __future__ import annotations
import pytest
from unittest.mock import MagicMock
from mypeice.agents.investment.sensors.price_sensor import PriceSensor, _compute_price_data
from mypeice.agents.investment.state_models import ProbeSnapshot


def _make_rows(closes: list[float], volumes: list[int] | None = None) -> list[dict]:
    vols = volumes or [1_000_000] * len(closes)
    return [
        {"date": f"2026-0{(i // 28) + 1}-{(i % 28) + 1:02d}",
         "open": c * 0.99, "high": c * 1.01, "low": c * 0.98,
         "close": c, "volume": v}
        for i, (c, v) in enumerate(zip(closes, vols))
    ]


def test_price_sensor_returns_probe_snapshot() -> None:
    rows = _make_rows([100.0] * 60)
    svc = MagicMock()
    svc.get_price_range.return_value = rows
    sensor = PriceSensor(price_service=svc)
    snap = sensor.observe("AAPL", as_of="2026-06-02")
    assert isinstance(snap, ProbeSnapshot)
    assert snap.probe_name == "price_sensor"
    assert snap.ticker == "AAPL"
    assert snap.available is True


def test_price_sensor_computes_ret_5d() -> None:
    # last close 110, 6 rows back close 100 → ret_5d = 0.10
    closes = [100.0] * 55 + [100.0, 102.0, 104.0, 106.0, 108.0, 110.0]
    rows = _make_rows(closes)
    snap = PriceSensor(MagicMock(get_price_range=MagicMock(return_value=rows))).observe("AAPL")
    assert snap.data["ret_5d"] == pytest.approx(0.1, abs=0.001)


def test_price_sensor_above_20dma_true() -> None:
    # last 20 closes: [100.0] * 19 + [120.0] → ma20 = 100.95, last = 120.0 > ma20
    closes = [100.0] * 40 + [100.0] * 19 + [120.0]
    rows = _make_rows(closes)
    snap = PriceSensor(MagicMock(get_price_range=MagicMock(return_value=rows))).observe("AAPL")
    assert snap.data["above_20dma"] is True


def test_price_sensor_above_20dma_false() -> None:
    closes = [110.0] * 40 + [90.0] * 20
    rows = _make_rows(closes)
    snap = PriceSensor(MagicMock(get_price_range=MagicMock(return_value=rows))).observe("AAPL")
    assert snap.data["above_20dma"] is False


def test_price_sensor_insufficient_data_returns_unavailable() -> None:
    svc = MagicMock()
    svc.get_price_range.return_value = _make_rows([100.0] * 3)
    snap = PriceSensor(price_service=svc).observe("AAPL")
    assert snap.available is False
    assert snap.error is not None


def test_price_sensor_exception_returns_unavailable() -> None:
    svc = MagicMock()
    svc.get_price_range.side_effect = RuntimeError("yfinance down")
    snap = PriceSensor(price_service=svc).observe("AAPL")
    assert snap.available is False
    assert "yfinance down" in snap.error


def test_compute_price_data_breakout_state() -> None:
    # price near 20d high → breakout
    closes = [100.0] * 40 + [105.0] * 19 + [105.5]
    rows = _make_rows(closes)
    data = _compute_price_data(rows)
    assert data["breakout_state"] == "breakout"


def test_compute_price_data_compression() -> None:
    # tight range (< 5% spread over 20d)
    closes = [100.0] * 40 + [100.5] * 10 + [100.3] * 10
    rows = _make_rows(closes)
    data = _compute_price_data(rows)
    assert data["compression_state"] == "compressed"


# Portfolio Context Sensor Tests
from mypeice.agents.investment.sensors.portfolio_context_sensor import PortfolioContextSensor

_STRATEGIC_TARGETS = {"QQQ": 0.40, "NVDA": 0.25, "MSFT": 0.20, "GOOGL": 0.15}

def _make_portfolio_summary(ticker: str, weight: float, pnl_pct: float,
                             holding_days: int = 90) -> dict:
    return {
        "total_value": 100_000.0,
        "positions": [{
            "ticker": ticker,
            "weight": weight,
            "weight_pct": weight * 100,
            "pnl_pct": pnl_pct,
            "holding_days": holding_days,
            "current_value": 100_000.0 * weight,
        }],
    }


def test_portfolio_context_core_holding() -> None:
    summary = _make_portfolio_summary("NVDA", 0.25, 15.0)
    sensor = PortfolioContextSensor(strategic_targets=_STRATEGIC_TARGETS)
    snap = sensor.observe("NVDA", portfolio_summary=summary, as_of="2026-06-02")
    assert snap.available is True
    assert snap.data["is_core_holding"] is True
    assert snap.data["current_weight"] == pytest.approx(0.25, abs=0.001)


def test_portfolio_context_not_held() -> None:
    summary = _make_portfolio_summary("NVDA", 0.25, 15.0)
    sensor = PortfolioContextSensor(strategic_targets=_STRATEGIC_TARGETS)
    snap = sensor.observe("TSLA", portfolio_summary=summary, as_of="2026-06-02")
    assert snap.data["is_core_holding"] is False
    assert snap.data["current_weight"] == 0.0
    assert snap.data["position_role"] == "candidate"


def test_portfolio_context_non_core_holding_is_active_profit() -> None:
    summary = _make_portfolio_summary("RKLB", 0.12, 18.0, holding_days=20)
    sensor = PortfolioContextSensor(strategic_targets=_STRATEGIC_TARGETS)
    snap = sensor.observe("RKLB", portfolio_summary=summary, as_of="2026-06-02")
    assert snap.data["is_core_holding"] is False
    assert snap.data["position_role"] == "active_profit"


def test_portfolio_context_overweight_cannot_add() -> None:
    # NVDA target 25%, current 30% → overweight → can_add_risk = False
    summary = _make_portfolio_summary("NVDA", 0.30, 20.0)
    sensor = PortfolioContextSensor(strategic_targets=_STRATEGIC_TARGETS)
    snap = sensor.observe("NVDA", portfolio_summary=summary, as_of="2026-06-02")
    assert snap.data["can_add_risk"] is False
    assert snap.data["weight_vs_target"] == pytest.approx(0.05, abs=0.001)


def test_portfolio_context_underweight_can_add() -> None:
    # NVDA target 25%, current 18% → underweight → can_add_risk = True
    summary = _make_portfolio_summary("NVDA", 0.18, 5.0)
    sensor = PortfolioContextSensor(strategic_targets=_STRATEGIC_TARGETS)
    snap = sensor.observe("NVDA", portfolio_summary=summary, as_of="2026-06-02")
    assert snap.data["can_add_risk"] is True


def test_portfolio_context_must_reduce_large_pnl() -> None:
    # pnl cushion > 50% → must_reduce_risk = True
    summary = _make_portfolio_summary("NVDA", 0.25, 60.0)
    sensor = PortfolioContextSensor(strategic_targets=_STRATEGIC_TARGETS)
    snap = sensor.observe("NVDA", portfolio_summary=summary, as_of="2026-06-02")
    assert snap.data["must_reduce_risk"] is True


# Expectation Sensor Tests
from mypeice.agents.investment.sensors.expectation_sensor import ExpectationSensor


def _make_earnings_result(ticker: str, days_until: int | None) -> dict:
    return {
        "ticker": ticker,
        "next_earnings": "2026-06-15" if days_until is not None else None,
        "days_until": days_until,
        "skip_earnings": days_until is None,
    }


def test_expectation_pre_event_window_active() -> None:
    earnings_svc = MagicMock()
    earnings_svc.get_earnings_date.return_value = _make_earnings_result("AAPL", 12)
    sensor = ExpectationSensor(earnings_service=earnings_svc)
    snap = sensor.observe("AAPL", as_of="2026-06-02")
    assert snap.data["pre_event_window_active"] is True
    assert snap.data["days_to_key_event"] == 12
    assert snap.data["event_type"] == "earnings"


def test_expectation_no_event_window() -> None:
    earnings_svc = MagicMock()
    earnings_svc.get_earnings_date.return_value = _make_earnings_result("AAPL", 60)
    sensor = ExpectationSensor(earnings_service=earnings_svc)
    snap = sensor.observe("AAPL", as_of="2026-06-02")
    assert snap.data["pre_event_window_active"] is False


def test_expectation_post_earnings_drift_window() -> None:
    earnings_svc = MagicMock()
    earnings_svc.get_earnings_date.return_value = {
        "ticker": "AAPL", "next_earnings": None, "days_until": None,
        "skip_earnings": False, "days_since_last_earnings": 3,
    }
    sensor = ExpectationSensor(earnings_service=earnings_svc)
    snap = sensor.observe("AAPL", as_of="2026-06-02")
    assert snap.data["post_earnings_drift_window"] is True
    assert snap.data["days_since_last_earnings"] == 3


def test_expectation_sensor_error_returns_unavailable() -> None:
    earnings_svc = MagicMock()
    earnings_svc.get_earnings_date.side_effect = RuntimeError("network")
    snap = ExpectationSensor(earnings_service=earnings_svc).observe("AAPL")
    assert snap.available is False


# Flow Sensor Tests
from mypeice.agents.investment.sensors.flow_sensor import FlowSensor


def test_flow_sensor_volume_ratio_high() -> None:
    # Last day volume 3x the 20d average
    vols = [1_000_000] * 20 + [3_000_000]
    rows = _make_rows([100.0] * 21, volumes=vols)
    svc = MagicMock(get_price_range=MagicMock(return_value=rows))
    snap = FlowSensor(price_service=svc).observe("AAPL")
    assert snap.data["volume_ratio_1d"] == pytest.approx(3.0, abs=0.1)


def test_flow_sensor_price_volume_confirmation_bullish() -> None:
    # Price up + volume above average → confirmed
    vols = [1_000_000] * 20 + [2_000_000]
    closes = [100.0] * 20 + [102.0]
    rows = _make_rows(closes, volumes=vols)
    svc = MagicMock(get_price_range=MagicMock(return_value=rows))
    snap = FlowSensor(price_service=svc).observe("AAPL")
    assert snap.data["price_volume_confirmation"] is True


def test_flow_sensor_unavailable_on_error() -> None:
    svc = MagicMock()
    svc.get_price_range.side_effect = RuntimeError("timeout")
    snap = FlowSensor(price_service=svc).observe("AAPL")
    assert snap.available is False


# Event Sensor Tests
from mypeice.agents.investment.sensors.event_sensor import EventSensor


def test_event_sensor_returns_fresh_events() -> None:
    collector = MagicMock()
    collector.collect_all.return_value = [
        {"ticker": "AAPL", "event_type": "earnings", "direction": "bullish",
         "published": "2026-06-02T10:00:00Z", "title": "AAPL beats estimates"},
    ]
    sensor = EventSensor(event_collector=collector)
    snap = sensor.observe("AAPL", as_of="2026-06-02")
    assert snap.available is True
    assert len(snap.data["active_events"]) == 1
    assert snap.data["event_freshness"] == "fresh"


def test_event_sensor_filters_by_ticker() -> None:
    collector = MagicMock()
    collector.collect_all.return_value = [
        {"ticker": "MSFT", "event_type": "earnings", "direction": "bullish",
         "published": "2026-06-02T10:00:00Z"},
        {"ticker": "AAPL", "event_type": "product_launch", "direction": "bullish",
         "published": "2026-06-01T10:00:00Z"},
    ]
    snap = EventSensor(event_collector=collector).observe("AAPL", as_of="2026-06-02")
    assert all(e["ticker"] == "AAPL" for e in snap.data["active_events"])


def test_event_sensor_error_returns_unavailable() -> None:
    collector = MagicMock()
    collector.collect_all.side_effect = RuntimeError("RSS timeout")
    snap = EventSensor(event_collector=collector).observe("AAPL")
    assert snap.available is False


# Macro Sensor Tests
from mypeice.agents.investment.sensors.macro_sensor import MacroSensor


def test_macro_sensor_risk_on_regime() -> None:
    # QQQ above all MAs — 200 rows needed for MA200 + MA50
    qqq_rows = _make_rows([400.0] * 200 + [420.0] * 10)
    price_svc = MagicMock(get_price_range=MagicMock(return_value=qqq_rows))
    sensor = MacroSensor(price_service=price_svc)
    snap = sensor.observe(as_of="2026-06-02")
    assert snap.data["macro_regime"] == "risk_on"
    assert isinstance(snap.data["days_to_fomc"], (int, type(None)))
    assert isinstance(snap.data["days_to_cpi"], (int, type(None)))


def test_macro_sensor_defensive_regime() -> None:
    # QQQ crashes below all MAs
    qqq_rows = _make_rows([420.0] * 200 + [350.0] * 10)
    price_svc = MagicMock(get_price_range=MagicMock(return_value=qqq_rows))
    sensor = MacroSensor(price_service=price_svc)
    snap = sensor.observe(as_of="2026-06-02")
    assert snap.data["macro_regime"] == "defensive"
