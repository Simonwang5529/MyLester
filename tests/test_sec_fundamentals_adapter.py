from __future__ import annotations

from mypeice.agents.investment.sec_fundamentals_adapter import (
    _parse_sec_ticker_cik_map,
    _result_from_companyfacts,
)


def _fact(tag_val: float, *, fy: int, tag_form: str = "10-K", filed: str | None = None):
    return {
        "fy": fy,
        "fp": "FY",
        "form": tag_form,
        "filed": filed or f"{fy + 1}-02-15",
        "end": f"{fy}-12-31",
        "val": tag_val,
    }


def _companyfacts_payload() -> dict:
    return {
        "facts": {
            "us-gaap": {
                "RevenueFromContractWithCustomerExcludingAssessedTax": {
                    "units": {"USD": [_fact(1000, fy=2025), _fact(800, fy=2024)]}
                },
                "GrossProfit": {
                    "units": {"USD": [_fact(620, fy=2025)]}
                },
                "EarningsPerShareDiluted": {
                    "units": {"USD/shares": [_fact(5.0, fy=2025), _fact(4.0, fy=2024)]}
                },
                "NetCashProvidedByUsedInOperatingActivities": {
                    "units": {"USD": [_fact(330, fy=2025)]}
                },
                "PaymentsToAcquirePropertyPlantAndEquipment": {
                    "units": {"USD": [_fact(80, fy=2025)]}
                },
                "Assets": {
                    "units": {"USD": [_fact(2000, fy=2025)]}
                },
                "LongTermDebtCurrent": {
                    "units": {"USD": [_fact(100, fy=2025)]}
                },
                "LongTermDebtNoncurrent": {
                    "units": {"USD": [_fact(300, fy=2025)]}
                },
                "LongTermDebt": {
                    "units": {"USD": [_fact(999, fy=2025)]}
                },
            }
        }
    }


def test_parse_sec_ticker_cik_map_zero_pads() -> None:
    data = {"0": {"ticker": "NVDA", "cik_str": 1045810}}

    assert _parse_sec_ticker_cik_map(data) == {"NVDA": "0001045810"}


def test_result_from_companyfacts_extracts_core_fundamental_fields() -> None:
    result = _result_from_companyfacts(
        "NVDA",
        "0001045810",
        _companyfacts_payload(),
        as_of="2026-06-06",
    )

    fundamentals = result.fundamentals
    assert fundamentals.revenue_growth_ttm == 25.0
    assert fundamentals.eps_growth_ttm == 25.0
    assert fundamentals.gross_margin == 62.0
    assert fundamentals.fcf_margin == 25.0
    assert fundamentals.debt_ratio == 0.2
    assert "fundamentals.fcf_growth_ttm" in result.missing_fields
    assert result.source_refs[0].source_type == "sec.companyfacts"
