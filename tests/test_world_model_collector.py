from __future__ import annotations
import pathlib, tempfile
from unittest.mock import MagicMock, patch
import pytest
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_store import WorldModelStore
from mypeice.agents.investment.world_model_collector import WorldModelCollector, MACRO_ETFS


def _collector(extra_tickers: list[str] | None = None) -> tuple[WorldModelCollector, WorldModelStore]:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "test.db")
    wm_store = WorldModelStore(store=base)

    mock_portfolio = MagicMock()
    mock_portfolio.get_positions.return_value = [
        {"ticker": "NVDA"}, {"ticker": "MSFT"},
    ]
    mock_event_collector = MagicMock()
    mock_event_collector.collect_all.return_value = [
        {"ticker": "NVDA", "published_at": "2026-06-03T09:00:00Z",
         "title": "NVDA beats estimates", "source": "Reuters", "direction": "bullish"},
    ]
    collector = WorldModelCollector(
        wm_store=wm_store,
        portfolio_service=mock_portfolio,
        event_collector=mock_event_collector,
        extra_tickers=extra_tickers or [],
    )
    return collector, wm_store


def test_macro_etfs_constant() -> None:
    assert "QQQ" in MACRO_ETFS
    assert "SPY" in MACRO_ETFS


def test_get_universe_includes_portfolio_tickers() -> None:
    collector, _ = _collector()
    universe = collector.get_universe()
    assert "NVDA" in universe
    assert "MSFT" in universe


def test_get_universe_includes_macro_etfs() -> None:
    collector, _ = _collector()
    universe = collector.get_universe()
    for etf in ["QQQ", "SPY"]:
        assert etf in universe


def test_get_universe_includes_gem_watchlist() -> None:
    collector, _ = _collector()
    universe = collector.get_universe()
    assert "CRDO" in universe  # from GEM_WATCHLIST


def test_get_universe_includes_source_event_tickers() -> None:
    collector, _ = _collector()
    universe = collector.get_universe()
    assert "AVGO" in universe


def test_get_universe_includes_extra_tickers() -> None:
    collector, _ = _collector(extra_tickers=["MRVL", "VKTX"])
    universe = collector.get_universe()
    assert "MRVL" in universe
    assert "VKTX" in universe


def test_get_universe_no_duplicates() -> None:
    collector, _ = _collector()
    universe = collector.get_universe()
    assert len(universe) == len(set(universe))


def test_collect_news_saves_to_store() -> None:
    collector, wm_store = _collector()
    result = collector.collect_news(["NVDA"])
    assert result["events_saved"] >= 1
    news = wm_store.get_news("NVDA")
    assert len(news) >= 1
    assert news[0]["ticker"] == "NVDA"


def test_backfill_bars_calls_yfinance() -> None:
    collector, wm_store = _collector()
    mock_yf_rows = [
        {"bar_time": "2026-05-01T09:30:00", "open": 800.0, "high": 805.0,
         "low": 798.0, "close": 803.0, "volume": 5_000_000},
        {"bar_time": "2026-05-01T10:00:00", "open": 803.0, "high": 807.0,
         "low": 801.0, "close": 806.0, "volume": 4_500_000},
    ]
    with patch.object(collector, "_fetch_30m_bars", return_value=(mock_yf_rows, None)) as mock_fetch:
        result = collector.backfill_bars(from_date="2026-05-01", tickers=["NVDA"])
    mock_fetch.assert_called_once_with("NVDA", from_date="2026-05-01", to_date=None)
    assert result["bars_saved"]["NVDA"] == 2
    assert wm_store.latest_bar_time("NVDA") == "2026-05-01T10:00:00"


def test_refresh_bars_skips_if_current() -> None:
    collector, wm_store = _collector()
    from datetime import datetime, timezone
    today = datetime.now(timezone.utc).date().isoformat()
    bar_time = f"{today}T15:30:00"
    wm_store.upsert_bars("MSFT", [{"bar_time": bar_time, "open": 400.0, "high": 401.0,
                                    "low": 399.0, "close": 400.5, "volume": 1_000_000}])
    with patch.object(collector, "_fetch_30m_bars", return_value=([], None)) as mock_fetch:
        collector.refresh_bars(tickers=["MSFT"])
    assert mock_fetch.called


def test_collect_all_returns_summary() -> None:
    collector, _ = _collector()
    mock_rows = [
        {"bar_time": "2026-06-03T09:30:00", "open": 100.0, "high": 101.0,
         "low": 99.0, "close": 100.5, "volume": 1_000_000},
    ]
    with patch.object(collector, "_fetch_30m_bars", return_value=(mock_rows, None)):
        result = collector.collect_all()
    assert "tickers" in result
    assert "bars_saved" in result
    assert "events_saved" in result
