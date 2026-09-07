from __future__ import annotations
import re

_BLOCKLIST: frozenset[str] = frozenset({
    # Media outlets
    "CNN", "CBS", "ABC", "NBC", "PBS", "NPR", "WSJ", "NYT", "BBC", "FOX",
    "CNBC", "MSNBC",
    # Regulatory / government
    "FDA", "SEC", "FTC", "DOJ", "DOD", "EPA", "CIA", "FBI", "NSA", "FCC",
    "CFTC", "FDIC", "FINRA", "IRS", "CBO", "OMB", "HHS",
    # International bodies
    "NATO", "WHO", "IMF", "WTO", "UN", "EU", "ECB", "OPEC", "ASEAN",
    # Financial jargon
    "IPO", "ETF", "REIT", "SPX", "SPY", "VIX", "DJIA", "GDP", "CPI",
    "PPI", "PCE", "ISM", "PMI", "ADP", "NFP", "QE", "QT",
    "EPS", "PE", "PEG", "ROI", "ROE", "EBIT", "EBITDA", "FCF",
    "ESG",
    # Corporate titles / generic
    "CEO", "CFO", "CTO", "COO", "CLO", "CMO", "VP",
    # Countries / currencies
    "USD", "EUR", "GBP", "JPY", "CNY", "CAD", "AUD", "CHF",
    "USA", "UK", "EU", "US",
    # Legislation / policies
    "CHIPS", "CFPB",
    # Known false positives from news headlines
    "TSMC",   # trades as TSM in the US
    "KLA",    # KLA Corp trades as KLAC
    "AI",     # too generic
    "EV",
    "ML",
    "AR",
    "VR",
    "IOT",
    "SAAS",
})

_PATTERN = re.compile(r'^[A-Z]{1,5}$')


class TickerValidator:
    """Filters raw symbol strings to likely-valid US equity tickers."""

    def is_valid(self, symbol: str) -> bool:
        s = symbol.strip()
        if not _PATTERN.match(s):
            return False
        if s in _BLOCKLIST:
            return False
        return True

    def filter(self, symbols: list[str]) -> list[str]:
        return [s for s in symbols if self.is_valid(s)]
