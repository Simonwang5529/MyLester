"""Tests for AlphaRadarService — no network/LLM calls."""
from __future__ import annotations

import sys
from unittest.mock import MagicMock, patch

import pytest

from mypeice.agents.investment.alpha_radar import (
    DEFAULT_UNIVERSE,
    DISCOVERY_UNIVERSE,
    AlphaRadarService,
    _entry_quality_score,
    _intraday_trade_score,
    _normalize_intraday_display,
    _prediction_confidence_score,
    _rank_live_quote_tickers,
    _score_components,
    build_intraday_universe,
)


def test_score_components_return_dict() -> None:
    components = _score_components(
        momentum=15.0, volume_spike=18.0, news_sentiment=10.0,
        institutional_flow=12.0, earnings_surprise=8.0,
    )
    assert set(components.keys()) == {
        "momentum", "volume_spike", "news_sentiment",
        "institutional_flow", "earnings_surprise", "total",
    }


def test_score_total_is_sum_of_components() -> None:
    c = _score_components(10, 10, 10, 10, 10)
    assert c["total"] == 50


def test_score_clamps_to_100() -> None:
    c = _score_components(25, 25, 25, 25, 25)
    assert c["total"] == 100


def test_explosive_filter_excludes_large_cap() -> None:
    radar = AlphaRadarService()
    candidate = {
        "ticker": "BIGCO", "market_cap": 25_000_000_000,
        "volume_ratio": 2.5, "has_catalyst": True,
        "near_breakout": True, "revenue_growth_pct": 25.0,
    }
    assert radar._is_explosive_candidate(candidate) is False


def test_explosive_filter_includes_valid() -> None:
    radar = AlphaRadarService()
    candidate = {
        "ticker": "SMCO", "market_cap": 5_000_000_000,
        "volume_ratio": 2.5, "has_catalyst": True,
        "near_breakout": True, "revenue_growth_pct": 25.0,
        "entry_quality": 72.0, "extension_risk": 20.0,
        "intraday_score": 68.0,
        "prediction_confidence": 72.0,
    }
    assert radar._is_explosive_candidate(candidate) is True


def test_explosive_filter_requires_volume_spike() -> None:
    radar = AlphaRadarService()
    candidate = {
        "ticker": "SMCO", "market_cap": 5_000_000_000,
        "volume_ratio": 1.2,
        "has_catalyst": True, "near_breakout": True, "revenue_growth_pct": 25.0,
    }
    assert radar._is_explosive_candidate(candidate) is False


def test_explosive_filter_rejects_extended_setup() -> None:
    radar = AlphaRadarService()
    candidate = {
        "ticker": "HOT", "market_cap": 5_000_000_000,
        "volume_ratio": 2.5, "has_catalyst": True,
        "near_breakout": True, "revenue_growth_pct": 35.0,
        "entry_quality": 70.0, "extension_risk": 80.0,
    }
    assert radar._is_explosive_candidate(candidate) is False


def test_entry_quality_prefers_healthy_trend_over_chase() -> None:
    healthy = _entry_quality_score(
        momentum_1m_pct=14.0,
        volume_ratio=2.0,
        current_price=92.0,
        week52_high=100.0,
    )
    extended = _entry_quality_score(
        momentum_1m_pct=42.0,
        volume_ratio=2.0,
        current_price=100.0,
        week52_high=100.0,
    )
    assert healthy["entry_quality"] > extended["entry_quality"]
    assert extended["extension_risk"] > healthy["extension_risk"]


def test_intraday_score_prefers_tradeable_move_over_peak_chase() -> None:
    tradeable = _intraday_trade_score(
        intraday_change_pct=3.2,
        intraday_volume_ratio=2.1,
        day_range_position=0.74,
        extension_risk=15.0,
    )
    chased = _intraday_trade_score(
        intraday_change_pct=10.0,
        intraday_volume_ratio=3.0,
        day_range_position=0.99,
        extension_risk=20.0,
    )
    assert tradeable["intraday_score"] > chased["intraday_score"]
    assert chased["intraday_setup"] == "Do not chase"


def test_prediction_confidence_prefers_clean_detectable_trend() -> None:
    clean = _prediction_confidence_score(
        entry_quality=74.0,
        extension_risk=18.0,
        intraday_score=70.0,
        intraday_change_pct=3.2,
        intraday_volume_ratio=2.0,
        avg_dollar_volume=50_000_000,
    )
    messy = _prediction_confidence_score(
        entry_quality=45.0,
        extension_risk=70.0,
        intraday_score=45.0,
        intraday_change_pct=8.0,
        intraday_volume_ratio=4.5,
        avg_dollar_volume=5_000_000,
    )
    assert clean["prediction_confidence"] > messy["prediction_confidence"]
    assert clean["confidence_label"] == "High confidence"
    assert messy["confidence_label"] == "Low confidence"


def test_prediction_confidence_caps_missing_volume_confirmation() -> None:
    no_volume = _prediction_confidence_score(
        entry_quality=85.0,
        extension_risk=0.0,
        intraday_score=70.0,
        intraday_change_pct=2.0,
        intraday_volume_ratio=0.7,
        avg_dollar_volume=50_000_000,
    )
    assert no_volume["prediction_confidence"] <= 48.0
    assert no_volume["confidence_label"] == "Low confidence"


def test_intraday_display_downgrades_low_entry_scalp() -> None:
    normalized = _normalize_intraday_display(
        {
            "intraday_setup": "Scalp ready",
            "action": "Trade pullback/reclaim only; take profits quickly.",
            "intraday_volume_ratio": 2.0,
        },
        {"entry_quality": 27.0},
        {"prediction_confidence": 72.0},
    )
    assert normalized["intraday_setup"] == "No clean entry"


def test_openai_analysis_fallback_returns_intraday_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    radar = AlphaRadarService()
    result = radar._openai_analysis({
        "ticker": "CRDO",
        "score": 80,
        "market_cap": 5_000_000_000,
        "volume_ratio": 2.0,
        "near_breakout": True,
        "entry_quality": 75.0,
        "extension_risk": 18.0,
        "intraday_setup": "Scalp ready",
        "intraday_score": 72.0,
        "intraday_change_pct": 3.0,
        "prediction_confidence": 82.0,
        "detection_notes": "clean trend, volume, and liquidity",
        "revenue_growth_pct": 30.0,
    })
    assert result["action"] == "SCALP_LONG"
    assert result["entry_trigger"]
    assert result["invalidation"]
    assert result["profit_plan"]


def test_build_intraday_universe_keeps_core_and_watchlist() -> None:
    universe = build_intraday_universe(["xyz"], now=0)
    assert DEFAULT_UNIVERSE[0] in universe
    assert "XYZ" in universe
    assert len(universe) == len(set(universe))


def test_build_intraday_universe_rotates_discovery_slice() -> None:
    first = build_intraday_universe(now=0)
    second = build_intraday_universe(now=900)
    core = set(DEFAULT_UNIVERSE)
    discovery_first = [
        ticker for ticker in first
        if ticker in DISCOVERY_UNIVERSE and ticker not in core
    ]
    discovery_second = [
        ticker for ticker in second
        if ticker in DISCOVERY_UNIVERSE and ticker not in core
    ]
    assert discovery_first != discovery_second
    assert len(discovery_first) <= 24


def test_rank_live_quote_tickers_prioritizes_positive_movers() -> None:
    ranked = _rank_live_quote_tickers(
        ["AAA", "BBB", "CCC", "DDD"],
        {
            "AAA": {"change_pct": -6.0, "volume": 10_000_000},
            "BBB": {"change_pct": 2.0, "volume": 1_000_000},
            "CCC": {"change_pct": 2.0, "volume": 5_000_000},
        },
    )
    assert ranked == ["CCC", "BBB", "AAA"]


@patch("mypeice.agents.investment.alpha_radar.AlphaRadarService._fetch_candidate_data")
def test_scan_returns_top_5(mock_fetch: MagicMock) -> None:
    mock_fetch.return_value = [
        {
            "ticker": f"T{i}", "score": 90 - i, "market_cap": 5e9,
            "volume_ratio": 2.5, "has_catalyst": True, "near_breakout": True,
            "revenue_growth_pct": 25.0, "current_price": 50.0, "week52_high": 55.0,
            "intraday_score": 50 + i,
            "prediction_confidence": 60 + i,
        }
        for i in range(10)
    ]
    radar = AlphaRadarService()
    with patch.object(radar, "_openai_analysis", side_effect=lambda c: c):
        results = radar.scan(universe=["T0", "T1", "T2", "T3", "T4", "T5"])
    assert len(results) <= 5
    # Real-time desk ranks by predictability/confidence first.
    assert results[0]["prediction_confidence"] >= results[-1]["prediction_confidence"]


@patch("mypeice.agents.investment.alpha_radar.AlphaRadarService._fetch_candidate_data")
def test_scan_can_skip_llm_enrichment_for_scorecard(mock_fetch: MagicMock) -> None:
    mock_fetch.return_value = [
        {
            "ticker": "FAST",
            "score": 80,
            "market_cap": 5e9,
            "volume_ratio": 2.5,
            "has_catalyst": True,
            "near_breakout": True,
            "revenue_growth_pct": 25.0,
            "current_price": 50.0,
            "week52_high": 55.0,
            "intraday_score": 70,
            "prediction_confidence": 80,
            "entry_quality": 75,
        }
    ]
    radar = AlphaRadarService()
    with patch.object(radar, "_openai_analysis", side_effect=AssertionError("no LLM")):
        results = radar.scan(universe=["FAST"], enrich=False)
    assert results[0]["ticker"] == "FAST"


@patch("mypeice.agents.investment.alpha_radar.AlphaRadarService._fetch_candidate_data")
def test_scan_uses_cache(mock_fetch: MagicMock) -> None:
    mock_fetch.return_value = []
    radar = AlphaRadarService()
    with patch.object(radar, "_openai_analysis", side_effect=lambda c: c):
        radar.scan()
        radar.scan()
    assert mock_fetch.call_count == 1  # second call hit cache


@patch("mypeice.agents.investment.alpha_radar.AlphaRadarService._fetch_candidate_data")
def test_scan_cache_is_scoped_to_universe(mock_fetch: MagicMock) -> None:
    mock_fetch.return_value = []
    radar = AlphaRadarService()
    with patch.object(radar, "_openai_analysis", side_effect=lambda c: c):
        radar.scan(universe=["AAA"])
        radar.scan(universe=["BBB"])
        radar.scan(universe=["AAA"])
    assert mock_fetch.call_count == 2


def test_fetch_candidate_data_skips_ticker_without_live_quote(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    radar = AlphaRadarService(live_quote_provider=lambda tickers: {})

    class FailingYF:
        def Ticker(self, symbol: str):  # noqa: N802
            raise AssertionError("yfinance should not be called without a live quote")

    monkeypatch.setitem(sys.modules, "yfinance", FailingYF())
    assert radar._fetch_candidate_data(["BAD"]) == []


def test_fetch_candidate_data_uses_live_quote_for_intraday_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pd = pytest.importorskip("pandas")

    dates = pd.date_range("2026-03-01", periods=40, freq="D")
    hist = pd.DataFrame(
        {
            "Open": [90.0 + i for i in range(40)],
            "High": [95.0 + i for i in range(40)],
            "Low": [85.0 + i for i in range(40)],
            "Close": [90.0 + i for i in range(40)],
            "Volume": [1_000_000 for _ in range(40)],
        },
        index=dates,
    )

    class FakeTicker:
        info = {
            "marketCap": 5_000_000_000,
            "fiftyTwoWeekHigh": 150.0,
            "revenueGrowth": 0.3,
            "recommendationKey": "buy",
            "targetMeanPrice": 160.0,
            "numberOfAnalystOpinions": 8,
            "heldPercentInstitutions": 0.5,
            "trailingEps": 1.0,
            "forwardEps": 1.4,
        }
        recommendations = None

        def history(self, **kwargs):
            assert kwargs.get("interval") != "15m"
            return hist

    class FakeYF:
        def Ticker(self, symbol: str):  # noqa: N802
            assert symbol == "GOOD"
            return FakeTicker()

    def live_quotes(tickers: list[str]) -> dict[str, dict]:
        assert tickers == ["GOOD"]
        return {
            "GOOD": {
                "price": 145.0,
                "change_pct": 4.2,
                "volume": 2_500_000,
                "previous_close": 139.16,
                "timestamp": "2026-06-05T13:31:00+00:00",
                "source": "schwab_market_data",
            }
        }

    monkeypatch.setitem(sys.modules, "yfinance", FakeYF())
    radar = AlphaRadarService(live_quote_provider=live_quotes)
    rows = radar._fetch_candidate_data(["GOOD"])

    assert len(rows) == 1
    row = rows[0]
    assert row["ticker"] == "GOOD"
    assert row["current_price"] == 145.0
    assert row["price_source"] == "schwab_market_data"
    assert row["price_timestamp"] == "2026-06-05T13:31:00+00:00"
    assert row["intraday_change_pct"] == 4.2
    assert row["volume_ratio"] == 2.5
