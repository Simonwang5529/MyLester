from __future__ import annotations

from datetime import date, datetime, timezone

from mypeice.satellite.insider.adapters import (
    AdapterConfig,
    RangePriceProvider,
    build_universe_metadata,
    sector_to_spdr,
)
from mypeice.satellite.insider.models import InsiderPurchase


def _purchase(ticker: str) -> InsiderPurchase:
    return InsiderPurchase(
        ticker=ticker,
        cik="0000000001",
        insider_name="Jane Director",
        role="director",
        transaction_code="P",
        transaction_date=date(2026, 6, 3),
        accepted_at=datetime(2026, 6, 12, 20, 1, tzinfo=timezone.utc),
        shares=1000.0,
        price=75.0,
        value_usd=75_000.0,
        accession="a1",
        filing_url="https://www.sec.gov/Archives/a1.xml",
        is_officer_or_director=True,
        is_ten_percent_owner=False,
    )


def test_sector_to_spdr_maps_gics_and_unknown_falls_back_to_spy() -> None:
    assert sector_to_spdr("Information Technology") == ("XLK", "gics", False)
    assert sector_to_spdr("Unknown Sector") == ("SPY", "fallback_spy", True)


def test_build_universe_metadata_uses_read_only_market_data_sources() -> None:
    metadata = build_universe_metadata(
        [_purchase("ABCD"), _purchase("LOWV"), _purchase("NOCAP")],
        config=AdapterConfig(min_market_cap=300_000_000.0, min_adv_dollar=1_000_000.0),
        quote_provider=lambda ticker: {
            "ABCD": {"price": 20.0, "avg_volume_20d": 100_000},
            "LOWV": {"price": 2.0, "avg_volume_20d": 100_000},
            "NOCAP": {"price": 20.0, "avg_volume_20d": 100_000},
        }.get(ticker),
        profile_provider=lambda ticker: {
            "ABCD": {"market_cap": 400_000_000.0, "sector": "Information Technology"},
            "LOWV": {"market_cap": 400_000_000.0, "sector": "Industrials"},
        }.get(ticker),
    )

    assert list(metadata) == ["ABCD"]
    assert metadata["ABCD"].market_cap == 400_000_000.0
    assert metadata["ABCD"].adv_dollar == 2_000_000.0
    assert metadata["ABCD"].sector_etf == "XLK"
    assert metadata["ABCD"].sector_unknown is False


def test_build_universe_metadata_skips_records_that_can_never_form_cluster() -> None:
    calls: list[tuple[str, str]] = []
    good = _purchase("GOOD")
    non_p = InsiderPurchase(**{**_purchase("NONP").__dict__, "transaction_code": "F"})
    other_role = InsiderPurchase(
        **{**_purchase("OTHR").__dict__, "is_officer_or_director": False}
    )
    ten_percent = InsiderPurchase(
        **{**_purchase("TENP").__dict__, "is_ten_percent_owner": True}
    )

    def quote_provider(ticker: str) -> dict[str, object]:
        calls.append(("quote", ticker))
        return {"price": 20.0, "avg_volume_20d": 100_000}

    def profile_provider(ticker: str) -> dict[str, object]:
        calls.append(("profile", ticker))
        return {"market_cap": 400_000_000.0, "sector": "Information Technology"}

    metadata = build_universe_metadata(
        [good, non_p, other_role, ten_percent],
        config=AdapterConfig(min_market_cap=300_000_000.0, min_adv_dollar=1_000_000.0),
        quote_provider=quote_provider,
        profile_provider=profile_provider,
    )

    assert list(metadata) == ["GOOD"]
    assert calls == [("quote", "GOOD"), ("profile", "GOOD")]


class _RangeSource:
    def get_price_range(
        self, ticker: str, start_date: str, end_date: str
    ) -> list[dict[str, object]]:
        assert ticker == "ABCD"
        assert start_date == "2026-06-12"
        assert end_date == "2026-09-18"
        return [
            {"date": "2026-06-12", "open": 10.0, "close": 11.0},
            {"date": "2026-06-15", "open": 11.0, "close": 12.0},
            {"date": "2026-06-16", "open": 12.0, "close": 13.0},
        ]


def test_range_price_provider_uses_price_range_rows() -> None:
    provider = RangePriceProvider(_RangeSource())

    assert provider.open_on_or_after("ABCD", date(2026, 6, 12)) == (date(2026, 6, 12), 10.0)
    assert provider.close_after_trading_days("ABCD", date(2026, 6, 12), 2) == (
        date(2026, 6, 16),
        13.0,
    )
