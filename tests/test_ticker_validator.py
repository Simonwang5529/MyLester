from __future__ import annotations
import pytest
from mypeice.agents.investment.ticker_validator import TickerValidator


@pytest.fixture
def v() -> TickerValidator:
    return TickerValidator()


def test_blocks_media_outlets(v: TickerValidator) -> None:
    for sym in ["FDA", "CNN", "WSJ", "NBC", "ABC", "SEC", "FTC"]:
        assert v.is_valid(sym) is False, f"{sym} should be blocked"


def test_blocks_financial_acronyms(v: TickerValidator) -> None:
    for sym in ["IPO", "ETF", "GDP", "CPI", "EPS", "CEO", "ESG"]:
        assert v.is_valid(sym) is False, f"{sym} should be blocked"


def test_blocks_country_currency_codes(v: TickerValidator) -> None:
    for sym in ["USD", "EUR", "USA", "ASEAN", "CHIPS"]:
        assert v.is_valid(sym) is False, f"{sym} should be blocked"


def test_blocks_known_false_positives(v: TickerValidator) -> None:
    for sym in ["TSMC", "KLA"]:
        assert v.is_valid(sym) is False, f"{sym} should be blocked"


def test_allows_known_valid_tickers(v: TickerValidator) -> None:
    for sym in ["AAPL", "NVDA", "ASTS", "CRDO", "GOOGL", "MSFT", "TSLA"]:
        assert v.is_valid(sym) is True, f"{sym} should be valid"


def test_blocks_lowercase(v: TickerValidator) -> None:
    assert v.is_valid("aapl") is False


def test_blocks_symbols_with_numbers(v: TickerValidator) -> None:
    assert v.is_valid("AA1") is False


def test_blocks_empty_and_too_long(v: TickerValidator) -> None:
    assert v.is_valid("") is False
    assert v.is_valid("TOOLONG") is False


def test_filter_list(v: TickerValidator) -> None:
    mixed = ["NVDA", "FDA", "ASTS", "CNN", "MSFT"]
    result = v.filter(mixed)
    assert result == ["NVDA", "ASTS", "MSFT"]
