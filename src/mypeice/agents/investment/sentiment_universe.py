from __future__ import annotations

from mypeice.agents.investment.watchlist import SOURCE_EVENT_TICKERS

TIER1_SENTIMENT: list[str] = ["TSLA", "PLTR", "CRDO", "COIN", "ARM", "SMCI", "WULF"]
_TIER2_EVENT_PRIORITY: tuple[str, ...] = ("AVGO", "AMD", "MRVL", "ORCL", "NVDA", "META")
TIER2_EVENT: list[str] = [
    ticker for ticker in _TIER2_EVENT_PRIORITY
    if ticker in set(SOURCE_EVENT_TICKERS)
]
TIER3_PROXY: list[str] = ["QQQ", "SOXX", "SMH"]

# Tier1 + Tier2 are tradable; Tier3 is confirmation-only
FULL_TRADABLE_UNIVERSE: list[str] = list(dict.fromkeys(TIER1_SENTIMENT + TIER2_EVENT))
