"""AV sector label -> SPDR sector ETF.

Lived in `scripts/v3_decision_outcome_audit.py` alone until the swing packet
needed the same mapping to classify a candidate's sector regime. Importing a
script from `src/` is backwards, and a second copy is a second thing to keep
in step, so it moved here and both read it.
"""

from __future__ import annotations

SECTOR_ETF = {
    "TECHNOLOGY": "XLK",
    "HEALTHCARE": "XLV",
    "INDUSTRIALS": "XLI",
    "FINANCIAL SERVICES": "XLF",
    "COMMUNICATION SERVICES": "XLC",
    "CONSUMER CYCLICAL": "XLY",
    "CONSUMER DEFENSIVE": "XLP",
    "UTILITIES": "XLU",
    "BASIC MATERIALS": "XLB",
    "ENERGY": "XLE",
    "REAL ESTATE": "XLRE",
}

#: A name whose sector does not map to a SPDR gets the broad market, so its
#: regime is still measured rather than reported as never-looked-at.
MARKET_FALLBACK = "SPY"


def etf_for_sector(sector: str | None) -> str:
    return SECTOR_ETF.get(str(sector or "").strip().upper(), MARKET_FALLBACK)
