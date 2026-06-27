from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from mypeice.satellite.insider.edgar import (
    SEC_DAILY_INDEX_URL,
    SEC_SUBMISSIONS_URL,
    fetch_form4,
    parse_form4_xml,
)

FORM4_XML = """<?xml version="1.0"?>
<ownershipDocument>
  <issuer><issuerCik>0000000001</issuerCik><issuerTradingSymbol>ABCD</issuerTradingSymbol></issuer>
  <reportingOwner>
    <reportingOwnerId><rptOwnerName>Jane Director</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship><isDirector>1</isDirector><isOfficer>0</isOfficer><isTenPercentOwner>0</isTenPercentOwner></reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <securityTitle><value>Common Stock</value></securityTitle>
      <transactionDate><value>2026-06-03</value></transactionDate>
      <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>1000</value></transactionShares>
        <transactionPricePerShare><value>75.5</value></transactionPricePerShare>
      </transactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
</ownershipDocument>
"""

FORM4_XML_WITH_ACCEPTANCE = """<?xml version="1.0"?>
<ownershipDocument>
  <acceptanceDatetime>20260612200100</acceptanceDatetime>
  <issuer><issuerCik>0000000001</issuerCik><issuerTradingSymbol>ABCD</issuerTradingSymbol></issuer>
  <reportingOwner>
    <reportingOwnerId><rptOwnerName>Jane Director</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship><isDirector>1</isDirector><isOfficer>0</isOfficer><isTenPercentOwner>0</isTenPercentOwner></reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <securityTitle><value>Common Stock</value></securityTitle>
      <transactionDate><value>2026-06-03</value></transactionDate>
      <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>1000</value></transactionShares>
        <transactionPricePerShare><value>75.5</value></transactionPricePerShare>
      </transactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
</ownershipDocument>
"""


def test_parse_form4_xml_extracts_open_market_purchase() -> None:
    rows = parse_form4_xml(
        FORM4_XML,
        filing_url="https://www.sec.gov/Archives/edgar/data/1/a1/form4.xml",
        accepted_at=datetime(2026, 6, 12, 20, 1, tzinfo=timezone.utc),
    )

    assert len(rows) == 1
    row = rows[0]
    assert row.ticker == "ABCD"
    assert row.cik == "0000000001"
    assert row.insider_name == "Jane Director"
    assert row.role == "director"
    assert row.transaction_code == "P"
    assert row.value_usd == 75_500.0
    assert row.is_officer_or_director is True
    assert row.is_ten_percent_owner is False


def test_parse_form4_xml_prefers_acceptance_datetime_from_xml() -> None:
    rows = parse_form4_xml(
        FORM4_XML_WITH_ACCEPTANCE,
        filing_url="https://www.sec.gov/Archives/edgar/data/1/a1/form4.xml",
        accepted_at=datetime(2026, 6, 12, 0, 0, tzinfo=timezone.utc),
    )

    assert rows[0].accepted_at == datetime(2026, 6, 12, 20, 1, tzinfo=timezone.utc)


def test_fetch_form4_requires_user_agent() -> None:
    with pytest.raises(ValueError, match="SEC User-Agent is required"):
        fetch_form4(date(2026, 6, 12), user_agent=None)


class _FakeResponse:
    def __init__(self, text: str, *, status_code: int = 200) -> None:
        self.text = text
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if not (200 <= self.status_code < 300):
            raise AssertionError(f"Unexpected status {self.status_code}")


class _FakeClient:
    def __init__(self, responses: dict[str, str | _FakeResponse]) -> None:
        self._responses = {
            k: v if isinstance(v, _FakeResponse) else _FakeResponse(v) for k, v in responses.items()
        }
        self.requests: list[str] = []
        self.closed = False
        self.headers = {}

    def get(self, url: str) -> _FakeResponse:
        self.requests.append(url)
        if url not in self._responses:
            raise AssertionError(f"Unexpected URL: {url}")
        return self._responses[url]

    def close(self) -> None:
        self.closed = True


def test_fetch_form4_downloads_only_form4_rows_from_daily_index() -> None:
    day = date(2026, 6, 12)
    quarter = (day.month - 1) // 3 + 1
    index_url = SEC_DAILY_INDEX_URL.format(
        year=day.year, quarter=quarter, yyyymmdd=day.strftime("%Y%m%d")
    )
    form4_url = "https://www.sec.gov/Archives/edgar/data/0000000001/a1/form4.xml"
    submissions_url = SEC_SUBMISSIONS_URL.format(cik_padded="0000000001")

    responses = {
        index_url: (
            "Description    Last Updated 2026-06-12 23:59:59\n"
            "CIK|Name|Form Type|Date Filed|Date Reported|File Name\n"
            "Header line\n"
            "0000000001 COMPANY A 4 2026-06-12 2026-06-12 "
            "edgar/data/0000000001/a1/form4.xml\n"
            "0000000002 COMPANY B 8-K 2026-06-12 2026-06-12 "
            "edgar/data/0000000002/a2/nonform.xml\n"
        ),
        form4_url: FORM4_XML,
    }
    client = _FakeClient(responses)

    rows = fetch_form4(day, client=client, user_agent="test@example.com")

    assert client.requests == [index_url, form4_url, submissions_url]
    assert len(rows) == 1
    assert rows[0].transaction_code == "P"
    assert rows[0].ticker == "ABCD"
    assert rows[0].insider_name == "Jane Director"
    assert rows[0].accepted_at == datetime(2026, 6, 12, 0, 0, tzinfo=timezone.utc)


def test_fetch_form4_parses_sec_fixed_width_form_index_rows() -> None:
    day = date(2025, 6, 16)
    quarter = (day.month - 1) // 3 + 1
    index_url = SEC_DAILY_INDEX_URL.format(
        year=day.year, quarter=quarter, yyyymmdd=day.strftime("%Y%m%d")
    )
    form4_url = "https://www.sec.gov/Archives/edgar/data/933972/0001654954-25-007051.txt"
    submissions_url = SEC_SUBMISSIONS_URL.format(cik_padded="0000933972")
    client = _FakeClient(
        {
            index_url: (
                "Form Type   Company Name                                                  CIK"
                "         Date Filed  File Name\n"
                "4                374Water Inc.                                                 "
                "933972      20250616    edgar/data/933972/0001654954-25-007051.txt\n"
            ),
            submissions_url: (
                '{"filings":{"recent":{"accessionNumber":["0001654954-25-007051"],'
                '"acceptanceDateTime":["2025-06-16T20:01:00Z"]}}}'
            ),
            form4_url: FORM4_XML,
        }
    )

    rows = fetch_form4(day, client=client, user_agent="test@example.com")

    assert client.requests == [index_url, form4_url, submissions_url]
    assert len(rows) == 1
    assert rows[0].accession == "0001654954-25-007051"
    assert rows[0].accepted_at == datetime(2025, 6, 16, 20, 1, tzinfo=timezone.utc)


def test_fetch_form4_uses_filing_acceptance_header_without_submissions_request() -> None:
    day = date(2025, 6, 16)
    quarter = (day.month - 1) // 3 + 1
    index_url = SEC_DAILY_INDEX_URL.format(
        year=day.year, quarter=quarter, yyyymmdd=day.strftime("%Y%m%d")
    )
    form4_url = "https://www.sec.gov/Archives/edgar/data/933972/0001654954-25-007051.txt"
    filing_text = (
        "<SEC-DOCUMENT>0001654954-25-007051.txt\n"
        "<ACCEPTANCE-DATETIME>20250616173109\n"
        "<XML>\n"
        f"{FORM4_XML}\n"
        "</XML>\n"
        "</SEC-DOCUMENT>\n"
    )
    client = _FakeClient(
        {
            index_url: (
                "4                374Water Inc.                                                 "
                "933972      20250616    edgar/data/933972/0001654954-25-007051.txt\n"
            ),
            form4_url: filing_text,
        }
    )

    rows = fetch_form4(day, client=client, user_agent="test@example.com")

    assert client.requests == [index_url, form4_url]
    assert len(rows) == 1
    assert rows[0].accepted_at == datetime(2025, 6, 16, 17, 31, 9, tzinfo=timezone.utc)


def test_fetch_form4_uses_submissions_acceptance_datetime_when_available() -> None:
    day = date(2026, 6, 12)
    quarter = (day.month - 1) // 3 + 1
    index_url = SEC_DAILY_INDEX_URL.format(
        year=day.year, quarter=quarter, yyyymmdd=day.strftime("%Y%m%d")
    )
    filing_path = "edgar/data/0000000001/000000000126000001/form4.xml"
    form4_url = "https://www.sec.gov/Archives/edgar/data/0000000001/000000000126000001/form4.xml"
    submissions_url = SEC_SUBMISSIONS_URL.format(cik_padded="0000000001")
    client = _FakeClient(
        {
            index_url: (
                "CIK|Name|Form Type|Date Filed|Date Reported|File Name\n"
                f"0000000001|COMPANY A|4|2026-06-12|2026-06-12|{filing_path}\n"
            ),
            submissions_url: (
                '{"filings":{"recent":{"accessionNumber":["0000000001-26-000001"],'
                '"acceptanceDateTime":["2026-06-12T20:01:00Z"]}}}'
            ),
            form4_url: FORM4_XML,
        }
    )

    rows = fetch_form4(day, client=client, user_agent="test@example.com")

    assert client.requests == [index_url, form4_url, submissions_url]
    assert rows[0].accepted_at == datetime(2026, 6, 12, 20, 1, tzinfo=timezone.utc)


def test_fetch_form4_handles_xsl_subdirectory_accession_paths() -> None:
    day = date(2026, 6, 12)
    quarter = (day.month - 1) // 3 + 1
    index_url = SEC_DAILY_INDEX_URL.format(
        year=day.year, quarter=quarter, yyyymmdd=day.strftime("%Y%m%d")
    )
    filing_path = "edgar/data/0000000001/000000000126000001/xslF345X05/form4.xml"
    form4_url = (
        "https://www.sec.gov/Archives/edgar/data/0000000001/000000000126000001/xslF345X05/form4.xml"
    )
    submissions_url = SEC_SUBMISSIONS_URL.format(cik_padded="0000000001")
    client = _FakeClient(
        {
            index_url: (
                "CIK|Name|Form Type|Date Filed|Date Reported|File Name\n"
                f"0000000001|COMPANY A|4|2026-06-12|2026-06-12|{filing_path}\n"
            ),
            submissions_url: (
                '{"filings":{"recent":{"accessionNumber":["0000000001-26-000001"],'
                '"acceptanceDateTime":["2026-06-12T20:01:00Z"]}}}'
            ),
            form4_url: FORM4_XML,
        }
    )

    rows = fetch_form4(day, client=client, user_agent="test@example.com")

    assert rows[0].accession == "000000000126000001"
    assert rows[0].accepted_at == datetime(2026, 6, 12, 20, 1, tzinfo=timezone.utc)


def test_fetch_form4_returns_empty_on_daily_index_failure() -> None:
    day = date(2026, 6, 12)
    quarter = (day.month - 1) // 3 + 1
    index_url = SEC_DAILY_INDEX_URL.format(
        year=day.year, quarter=quarter, yyyymmdd=day.strftime("%Y%m%d")
    )
    client = _FakeClient({index_url: _FakeResponse("", status_code=503)})

    rows = fetch_form4(day, client=client, user_agent="test@example.com")

    assert rows == []


def test_fetch_form4_skips_bad_filing_and_keeps_good_rows() -> None:
    day = date(2026, 6, 12)
    quarter = (day.month - 1) // 3 + 1
    index_url = SEC_DAILY_INDEX_URL.format(
        year=day.year, quarter=quarter, yyyymmdd=day.strftime("%Y%m%d")
    )
    good_url = "https://www.sec.gov/Archives/edgar/data/0000000001/good/form4.xml"
    bad_url = "https://www.sec.gov/Archives/edgar/data/0000000002/bad/form4.xml"
    client = _FakeClient(
        {
            index_url: (
                "CIK|Name|Form Type|Date Filed|Date Reported|File Name\n"
                "0000000001|COMPANY A|4|2026-06-12|2026-06-12|"
                "edgar/data/0000000001/good/form4.xml\n"
                "0000000002|COMPANY B|4|2026-06-12|2026-06-12|"
                "edgar/data/0000000002/bad/form4.xml\n"
            ),
            good_url: FORM4_XML,
            bad_url: "<ownershipDocument>",
        }
    )

    rows = fetch_form4(day, client=client, user_agent="test@example.com")

    assert len(rows) == 1
    assert rows[0].ticker == "ABCD"


def test_fetch_form4_respects_max_filings_limit() -> None:
    day = date(2026, 6, 12)
    quarter = (day.month - 1) // 3 + 1
    index_url = SEC_DAILY_INDEX_URL.format(
        year=day.year, quarter=quarter, yyyymmdd=day.strftime("%Y%m%d")
    )
    first_url = "https://www.sec.gov/Archives/edgar/data/0000000001/first/form4.xml"
    second_url = "https://www.sec.gov/Archives/edgar/data/0000000002/second/form4.xml"
    first_submissions_url = SEC_SUBMISSIONS_URL.format(cik_padded="0000000001")
    client = _FakeClient(
        {
            index_url: (
                "CIK|Name|Form Type|Date Filed|Date Reported|File Name\n"
                "0000000001|COMPANY A|4|2026-06-12|2026-06-12|"
                "edgar/data/0000000001/first/form4.xml\n"
                "0000000002|COMPANY B|4|2026-06-12|2026-06-12|"
                "edgar/data/0000000002/second/form4.xml\n"
            ),
            first_url: FORM4_XML,
        }
    )

    rows = fetch_form4(
        day,
        client=client,
        user_agent="test@example.com",
        max_filings=1,
    )

    assert len(rows) == 1
    assert client.requests == [index_url, first_url, first_submissions_url]
    assert second_url not in client.requests


def test_parse_form4_xml_extracts_ownership_doc_from_sgml_full_submission() -> None:
    # The form.idx "File Name" column points at the FULL submission .txt, which
    # wraps the Form 4 XML in an SGML <XML>...</XML> block. Parsing the raw .txt
    # as XML raises, and fetch_form4 would silently drop every real filing. The
    # parser must extract the embedded ownershipDocument first.
    txt = (
        "<SEC-DOCUMENT>0001234567-25-000123.txt : 20250616\n"
        "<SEC-HEADER>0001234567-25-000123.hdr.sgml : 20250616\n"
        "ACCESSION NUMBER:\t\t0001234567-25-000123\n"
        "</SEC-HEADER>\n"
        "<DOCUMENT>\n<TYPE>4\n<SEQUENCE>1\n<FILENAME>form4.xml\n<TEXT>\n"
        "<XML>\n"
        '<?xml version="1.0"?>\n'
        "<ownershipDocument>\n"
        "  <issuerTradingSymbol>ABCD</issuerTradingSymbol>\n"
        "  <issuerCik>0001234567</issuerCik>\n"
        "  <rptOwnerName>DOE JANE</rptOwnerName>\n"
        "  <isDirector>1</isDirector>\n"
        "  <nonDerivativeTransaction>\n"
        "    <transactionCode>P</transactionCode>\n"
        "    <transactionDate><value>2025-06-13</value></transactionDate>\n"
        "    <transactionShares><value>1000</value></transactionShares>\n"
        "    <transactionPricePerShare><value>50</value></transactionPricePerShare>\n"
        "  </nonDerivativeTransaction>\n"
        "</ownershipDocument>\n"
        "</XML>\n</TEXT>\n</DOCUMENT>\n</SEC-DOCUMENT>\n"
    )
    rows = parse_form4_xml(
        txt,
        filing_url="https://www.sec.gov/Archives/edgar/data/1234567/0001234567-25-000123.txt",
        accepted_at=datetime(2025, 6, 16, tzinfo=timezone.utc),
    )
    assert len(rows) == 1
    assert rows[0].ticker == "ABCD"
    assert rows[0].transaction_code == "P"
    assert rows[0].value_usd == 50_000.0
