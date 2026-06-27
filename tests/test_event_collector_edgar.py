from __future__ import annotations

from datetime import date

from mypeice.agents.investment.event_collector import (
    _edgar_items_from_recent,
    _parse_sec_ticker_cik_map,
    _sec_archive_url,
)


def test_parse_sec_ticker_cik_map_zero_pads_ciks() -> None:
    data = {
        "0": {"cik_str": 1045810, "ticker": "NVDA", "title": "NVIDIA CORP"},
        "1": {"cik_str": 789019, "ticker": "MSFT", "title": "MICROSOFT CORP"},
    }

    assert _parse_sec_ticker_cik_map(data) == {
        "NVDA": "0001045810",
        "MSFT": "0000789019",
    }


def test_edgar_items_from_recent_filters_by_filing_date_and_form() -> None:
    recent = {
        "form": ["4", "8-K", "8-K", "10-Q"],
        "filingDate": ["2026-05-29", "2026-05-20", "2022-11-16", "2026-05-15"],
        "reportDate": ["2026-05-27", "2026-05-20", "2022-11-15", "2026-04-30"],
        "accessionNumber": [
            "0001818224-26-000004",
            "0001045810-26-000051",
            "0001045810-22-000123",
            "0001045810-26-000044",
        ],
        "primaryDocument": [
            "xslF345X06/wk-form4_1780087807.xml",
            "nvda-20260520.htm",
            "nvda-20221116.htm",
            "nvda-20260515.htm",
        ],
        "items": ["", "2.02,9.01", "5.02", ""],
    }

    items, warnings = _edgar_items_from_recent(
        ticker="NVDA",
        cik="0001045810",
        recent=recent,
        form_type="8-K",
        event_type="sec_filing",
        source_label="edgar_8k",
        cutoff=date(2026, 5, 1),
        max_items=5,
    )

    assert len(items) == 1
    assert items[0]["filing_date"] == "2026-05-20"
    assert items[0]["sec_items"] == "2.02,9.01"
    assert items[0]["published_at"] == "2026-05-20T00:00:00+00:00"
    assert "2022" not in items[0]["summary"]
    assert warnings == {"stale_filing_date": 1}


def test_edgar_form4_items_are_marked_as_insider_trades() -> None:
    recent = {
        "form": ["4"],
        "filingDate": ["2026-05-29"],
        "reportDate": ["2026-05-27"],
        "accessionNumber": ["0001818224-26-000004"],
        "primaryDocument": ["xslF345X06/wk-form4_1780087807.xml"],
        "items": [""],
    }

    items, warnings = _edgar_items_from_recent(
        ticker="NVDA",
        cik="0001045810",
        recent=recent,
        form_type="4",
        event_type="insider_trade",
        source_label="edgar_form4",
        cutoff=date(2026, 5, 1),
        max_items=5,
    )

    assert len(items) == 1
    assert items[0]["event_type"] == "insider_trade"
    assert items[0]["collection_source"] == "edgar_form4"
    assert items[0]["report_date"] == "2026-05-27"
    assert warnings == {}


def test_edgar_freshness_guard_warns_on_missing_dates() -> None:
    recent = {
        "form": ["8-K", "8-K"],
        "filingDate": ["", "2026-05-20"],
        "reportDate": ["", "2026-05-20"],
        "accessionNumber": ["", "0001045810-26-000051"],
        "primaryDocument": ["", "nvda-20260520.htm"],
        "items": ["", "2.02,9.01"],
    }

    items, warnings = _edgar_items_from_recent(
        ticker="NVDA",
        cik="0001045810",
        recent=recent,
        form_type="8-K",
        event_type="sec_filing",
        source_label="edgar_8k",
        cutoff=date(2026, 5, 1),
        max_items=5,
    )

    assert len(items) == 1
    assert items[0]["filing_date"] == "2026-05-20"
    assert warnings == {"missing_filing_date": 1}


def test_sec_archive_url_uses_accession_path() -> None:
    assert _sec_archive_url(
        "0001045810",
        "0001045810-26-000051",
        "nvda-20260520.htm",
    ) == (
        "https://www.sec.gov/Archives/edgar/data/"
        "1045810/000104581026000051/nvda-20260520.htm"
    )
