from __future__ import annotations

from datetime import date, datetime, timezone

from mypeice.satellite.insider.clusters import apply_universe_filter, detect_clusters
from mypeice.satellite.insider.models import InsiderPurchase, UniverseSnapshot


def _purchase(
    *,
    ticker: str = "ABCD",
    insider: str,
    role: str = "director",
    value: float = 75_000.0,
    transaction_date: str,
    accepted_at: str,
    accession: str,
) -> InsiderPurchase:
    return InsiderPurchase(
        ticker=ticker,
        cik="0000000001",
        insider_name=insider,
        role=role,
        transaction_code="P",
        transaction_date=date.fromisoformat(transaction_date),
        accepted_at=datetime.fromisoformat(accepted_at).replace(tzinfo=timezone.utc),
        shares=1000.0,
        price=75.0,
        value_usd=value,
        accession=accession,
        filing_url=f"https://www.sec.gov/Archives/{accession}.xml",
        is_officer_or_director=True,
        is_ten_percent_owner=False,
    )


def _cluster_purchases() -> list[InsiderPurchase]:
    return [
        _purchase(
            insider="A",
            transaction_date="2026-06-01",
            accepted_at="2026-06-10T20:01:00+00:00",
            accession="a1",
        ),
        _purchase(
            insider="B",
            transaction_date="2026-06-02",
            accepted_at="2026-06-11T20:01:00+00:00",
            accession="b1",
        ),
        _purchase(
            insider="C",
            transaction_date="2026-06-03",
            accepted_at="2026-06-12T20:01:00+00:00",
            accession="c1",
        ),
    ]


def test_detect_clusters_uses_filing_acceptance_date_as_asof() -> None:
    purchases = _cluster_purchases()
    metadata = {
        "ABCD": UniverseSnapshot(
            ticker="ABCD",
            market_cap=300_000_000.0,
            adv_dollar=1_000_000.0,
            sector_etf="XLK",
            sector_source="gics",
            sector_unknown=False,
        )
    }

    events = detect_clusters(purchases, asof=date(2026, 6, 12), metadata=metadata)

    assert len(events) == 1
    event = events[0]
    assert event.cluster_asof_date == date(2026, 6, 12)
    assert event.latest_purchase_date == date(2026, 6, 3)
    assert event.n_insiders == 3
    assert event.total_value_usd == 225_000.0
    assert event.cluster_value_bps_mcap == 7.5
    assert event.event_id.startswith("ABCD|2026-06-12|")


def test_detect_clusters_uses_third_distinct_insider_acceptance_date() -> None:
    purchases = [
        _purchase(
            insider="A",
            transaction_date="2026-06-01",
            accepted_at="2026-06-10T10:00:00+00:00",
            accession="a1",
        ),
        _purchase(
            insider="A",
            transaction_date="2026-06-02",
            accepted_at="2026-06-10T12:00:00+00:00",
            accession="a2",
        ),
        _purchase(
            insider="B",
            transaction_date="2026-06-03",
            accepted_at="2026-06-11T10:00:00+00:00",
            accession="b1",
        ),
        _purchase(
            insider="C",
            transaction_date="2026-06-04",
            accepted_at="2026-06-12T10:00:00+00:00",
            accession="c1",
        ),
    ]
    metadata = {
        "ABCD": UniverseSnapshot(
            ticker="ABCD",
            market_cap=300_000_000.0,
            adv_dollar=1_000_000.0,
            sector_etf="XLK",
            sector_source="gics",
            sector_unknown=False,
        )
    }

    assert detect_clusters(purchases, asof=date(2026, 6, 11), metadata=metadata) == []

    events = detect_clusters(purchases, asof=date(2026, 6, 12), metadata=metadata)

    assert len(events) == 1
    assert events[0].cluster_asof_date == date(2026, 6, 12)


def test_detect_clusters_source_timestamp_is_qualifying_third_insider_time() -> None:
    purchases = [
        _purchase(
            insider="A",
            transaction_date="2026-06-01",
            accepted_at="2026-06-10T10:00:00+00:00",
            accession="a1",
        ),
        _purchase(
            insider="B",
            transaction_date="2026-06-02",
            accepted_at="2026-06-11T10:00:00+00:00",
            accession="b1",
        ),
        _purchase(
            insider="C",
            transaction_date="2026-06-03",
            accepted_at="2026-06-12T10:00:00+00:00",
            accession="c1",
        ),
        _purchase(
            insider="D",
            transaction_date="2026-06-04",
            accepted_at="2026-06-12T20:00:00+00:00",
            accession="d1",
        ),
    ]
    metadata = {
        "ABCD": UniverseSnapshot(
            ticker="ABCD",
            market_cap=300_000_000.0,
            adv_dollar=1_000_000.0,
            sector_etf="XLK",
            sector_source="gics",
            sector_unknown=False,
        )
    }

    events = detect_clusters(purchases, asof=date(2026, 6, 12), metadata=metadata)

    assert len(events) == 1
    assert events[0].source_timestamp == "2026-06-12T10:00:00+00:00"


def test_detect_clusters_requires_metadata_for_event_detection() -> None:
    purchases = _cluster_purchases()

    events = detect_clusters(purchases, asof=date(2026, 6, 12), metadata=None)

    assert events == []


def test_apply_universe_filter_excludes_non_p_low_liquidity_and_ten_percent_owner() -> None:
    metadata = {
        "ABCD": UniverseSnapshot("ABCD", 300_000_000.0, 1_000_000.0, "XLK", "gics", False),
        "LOWV": UniverseSnapshot("LOWV", 300_000_000.0, 999_999.0, "XLI", "gics", False),
    }
    good = _purchase(
        insider="A",
        transaction_date="2026-06-01",
        accepted_at="2026-06-10T20:01:00+00:00",
        accession="a1",
    )
    non_p = _purchase(
        insider="B",
        transaction_date="2026-06-01",
        accepted_at="2026-06-10T20:01:00+00:00",
        accession="b1",
    )
    non_p = InsiderPurchase(**{**non_p.__dict__, "transaction_code": "M"})
    lowv = _purchase(
        ticker="LOWV",
        insider="C",
        transaction_date="2026-06-01",
        accepted_at="2026-06-10T20:01:00+00:00",
        accession="c1",
    )
    owner = _purchase(
        insider="D",
        transaction_date="2026-06-01",
        accepted_at="2026-06-10T20:01:00+00:00",
        accession="d1",
    )
    owner = InsiderPurchase(**{**owner.__dict__, "is_ten_percent_owner": True})

    result = apply_universe_filter([good, non_p, lowv, owner], metadata)

    assert result == [good]
