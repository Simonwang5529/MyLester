from __future__ import annotations

from mypeice.agents.investment.models import PriceQuote
from mypeice.agents.investment.prices import PriceService


def test_price_quote_has_intraday_fields():
    q = PriceQuote(
        ticker="NVDA",
        price=100.0,
        change_pct=1.5,
        volume=5_000_000,
        timestamp="2026-06-04",
    )
    assert q.high is None
    assert q.low is None
    assert q.open_price is None
    assert q.avg_volume_20d is None


def test_price_quote_with_intraday_fields():
    q = PriceQuote(
        ticker="NVDA",
        price=110.0,
        change_pct=1.5,
        volume=5_000_000,
        timestamp="2026-06-04",
        high=115.0,
        low=108.0,
        open_price=109.0,
        avg_volume_20d=4_000_000,
    )
    assert q.high == 115.0
    assert q.low == 108.0
    assert q.open_price == 109.0
    assert q.avg_volume_20d == 4_000_000


def test_price_quote_dict_includes_all_fields():
    q = PriceQuote(
        ticker="NVDA",
        price=110.0,
        change_pct=1.5,
        volume=5_000_000,
        timestamp="2026-06-04",
        high=115.0,
        low=108.0,
        open_price=109.0,
        avg_volume_20d=4_000_000,
    )
    d = q.__dict__
    assert "high" in d
    assert "low" in d
    assert "open_price" in d
    assert "avg_volume_20d" in d


def test_price_service_prefers_live_quote_provider(monkeypatch):
    called = {"yfinance": False}

    def provider(symbol: str) -> dict:
        return {
            "ticker": symbol,
            "price": 214.65,
            "change_pct": -1.85,
            "volume": 7_089_823,
            "timestamp": "2026-06-05T13:22:18.715000+00:00",
            "source": "schwab_market_data",
        }

    service = PriceService(live_quote_provider=provider)

    def fail_yfinance():
        called["yfinance"] = True
        raise AssertionError("yfinance should not be used when live quote is available")

    monkeypatch.setattr(service, "_load_yfinance", fail_yfinance)
    quote = service.get_current_price("nvda")

    assert called["yfinance"] is False
    assert quote["ticker"] == "NVDA"
    assert quote["price"] == 214.65
    assert quote["change_pct"] == -1.85
    assert quote["timestamp"] == "2026-06-05T13:22:18.715000+00:00"
    assert quote["source"] == "schwab_market_data"


def test_price_service_uses_batch_live_quote_provider(monkeypatch):
    calls = {"batch": 0, "yfinance": False}

    def provider(symbols: list[str]) -> dict[str, dict]:
        calls["batch"] += 1
        return {
            symbol: {
                "ticker": symbol,
                "price": 100.0 + idx,
                "change_pct": idx,
                "volume": 1_000_000,
                "timestamp": "2026-06-05T13:30:00+00:00",
                "source": "schwab_market_data",
            }
            for idx, symbol in enumerate(symbols)
        }

    service = PriceService(live_quotes_provider=provider)

    def fail_yfinance():
        calls["yfinance"] = True
        raise AssertionError("yfinance should not be used for batch live quotes")

    monkeypatch.setattr(service, "_load_yfinance", fail_yfinance)
    rows = service.get_current_prices(["nvda", "meta"])

    assert calls == {"batch": 1, "yfinance": False}
    assert rows["NVDA"]["price"] == 100.0
    assert rows["META"]["price"] == 101.0
