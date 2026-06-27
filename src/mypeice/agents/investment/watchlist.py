"""Watchlist configuration — tickers and theme queries for the news pipeline.

Single source of truth for:
    CORE_HOLDINGS        — tickers always scanned (owned positions)
    GEM_WATCHLIST        — high-potential small-cap candidates to monitor
    SOURCE_EVENT_TICKERS — industry leaders/upstream tickers watched for read-through
    THEME_QUERIES        — theme → search queries mapping
    THEME_TICKER_MAP     — theme → likely-affected tickers

All of this is data, not logic. Update here and every downstream module
(EventCollector, EventClassifier, DailyBriefService) picks up the change.

Note: CORE_HOLDINGS reflects Simon's current portfolio. When positions change,
update this file or call get_live_holdings() which reads from the local DB.
"""
from __future__ import annotations

from typing import Any

# ── Core holdings (owned positions) ───────────────────────────────────────────

CORE_HOLDINGS: tuple[str, ...] = (
    "QQQ",   # 50% strategic weight, ETF anchor
    "NVDA",  # AI infrastructure leader
    "MSFT",  # Cloud + AI software
    "GOOGL", # Search + Cloud + AI
    "TSLA",  # Added per Step 31 — EV + energy + AI edge
)

# ── Gem watchlist (high-potential candidates to monitor, not yet owned) ────────

GEM_WATCHLIST: tuple[str, ...] = (
    # AI data-center / semiconductor interconnect
    "VRT",   "ALAB",  "CRDO",  "SMCI",
    # Space / satellite
    "RKLB",  "ASTS",
    # Quantum computing
    "IONQ",  "RGTI",  "QBTS",
    # Nuclear / energy / grid
    "OKLO",
    # Consumer health / biotech
    "HIMS",
    # AI software / enterprise
    "APP",   "RBRK",
)

# ── Source-event universe (industry-level read-through, not buy candidates) ───
#
# These tickers are monitored because their earnings, guidance, filings, and
# price reactions can reprice the whole AI/cloud/infrastructure chain.

SOURCE_EVENT_TICKERS: tuple[str, ...] = (
    # AI silicon / networking / semiconductor supply chain
    "AVGO", "NVDA", "MRVL", "AMD", "TSM", "MU", "ANET",
    # AI data-center capex / cloud demand
    "ORCL", "META", "AMZN", "MSFT", "GOOGL",
    # AI server, power, and infrastructure read-through
    "DELL", "HPE", "VRT", "SMCI",
)

# Source ticker → tickers whose decisions should consider the source event.
# Affected tickers are filtered against ALL_WATCHED_TICKERS downstream.
SOURCE_EVENT_READ_THROUGH: dict[str, list[str]] = {
    "AVGO": ["AVGO", "ALAB", "CRDO", "MRVL", "NVDA", "QQQ", "SMCI", "VRT"],
    "NVDA": ["NVDA", "ALAB", "CRDO", "AVGO", "AMD", "QQQ", "SMCI", "VRT"],
    "MRVL": ["MRVL", "CRDO", "ALAB", "AVGO", "QQQ"],
    "AMD": ["AMD", "NVDA", "AVGO", "QQQ"],
    "TSM": ["TSM", "NVDA", "AMD", "AVGO", "QQQ"],
    "MU": ["MU", "NVDA", "AMD", "AVGO", "QQQ"],
    "ANET": ["ANET", "CRDO", "ALAB", "AVGO", "QQQ"],
    "ORCL": ["ORCL", "MSFT", "GOOGL", "AMZN", "NVDA", "QQQ"],
    "META": ["META", "NVDA", "AVGO", "ALAB", "CRDO", "QQQ"],
    "AMZN": ["AMZN", "MSFT", "GOOGL", "NVDA", "AVGO", "QQQ"],
    "MSFT": ["MSFT", "GOOGL", "AMZN", "NVDA", "QQQ"],
    "GOOGL": ["GOOGL", "MSFT", "AMZN", "NVDA", "QQQ"],
    "DELL": ["DELL", "SMCI", "VRT", "NVDA", "AVGO", "QQQ"],
    "HPE": ["HPE", "SMCI", "VRT", "NVDA", "QQQ"],
    "VRT": ["VRT", "SMCI", "NVDA", "AVGO", "QQQ"],
    "SMCI": ["SMCI", "VRT", "NVDA", "AVGO", "QQQ"],
}

# ── Theme search queries ───────────────────────────────────────────────────────
# Each theme has multiple queries. Collector runs all of them.
# Format: list of (theme_key, query_string) tuples.

THEME_QUERIES: list[tuple[str, str]] = [
    # AI infrastructure
    ("ai_infrastructure", "AI data center power demand"),
    ("ai_infrastructure", "AI infrastructure stocks GPU supply"),
    ("ai_infrastructure", "Blackwell AI chip demand NVIDIA"),
    ("ai_infrastructure", "AI server cooling liquid cooling"),
    # Semiconductors
    ("semiconductors", "semiconductor stocks chip earnings"),
    ("semiconductors", "TSMC capacity AI chip export controls"),
    ("semiconductors", "semiconductor equipment demand ASML"),
    # Defense / military / aerospace
    ("defense_aerospace", "defense tech stocks Pentagon contract"),
    ("defense_aerospace", "satellite defense contract military space"),
    ("defense_aerospace", "geopolitical tensions defense spending"),
    # Space / satellite
    ("space_satellite", "satellite launch contract commercial space"),
    ("space_satellite", "direct to device satellite LEO broadband"),
    ("space_satellite", "NASA commercial contract rocket launch"),
    # Quantum computing
    ("quantum", "quantum computing breakthrough stocks"),
    ("quantum", "government quantum funding contract"),
    # Energy / nuclear / grid
    ("energy_nuclear", "AI power demand nuclear small modular reactor"),
    ("energy_nuclear", "data center electricity demand grid infrastructure"),
    ("energy_nuclear", "nuclear energy policy SMR approval"),
    # Cloud / enterprise software
    ("cloud_software", "Azure Google Cloud AWS revenue growth"),
    ("cloud_software", "enterprise AI software monetization"),
    ("cloud_software", "SaaS growth AI productivity"),
    # Consumer health / biotech
    ("health_biotech", "digital health stocks GLP-1 competition"),
    ("health_biotech", "FDA approval small cap biotech medtech"),
    # Fintech / emerging markets
    ("fintech_em", "fintech growth stocks Brazil Latin America digital bank"),
    ("fintech_em", "consumer credit fintech neobank earnings"),
    # Cybersecurity
    ("cybersecurity", "cybersecurity stocks enterprise security breach"),
    ("cybersecurity", "cloud security zero trust spending"),
    # Macro risk
    ("macro_risk", "Federal Reserve rate cut FOMC interest rate"),
    ("macro_risk", "CPI inflation PPI consumer price index"),
    ("macro_risk", "nonfarm payrolls jobs report unemployment"),
    # China / export control / geopolitics
    ("geopolitics", "China AI chip export controls NVIDIA ban"),
    ("geopolitics", "Taiwan semiconductor risk US China technology"),
    ("geopolitics", "trade war tariff technology sector"),
]

# ── Theme → likely-affected tickers ───────────────────────────────────────────
# Used by EventClassifier to enrich affected_tickers for theme-level events.

THEME_TICKER_MAP: dict[str, list[str]] = {
    "ai_infrastructure":  ["NVDA", "AVGO", "VRT", "SMCI", "ALAB", "CRDO", "AMD"],
    "semiconductors":     ["NVDA", "AMD", "AVGO", "CRDO", "ALAB", "SOXX", "QCOM", "MRVL"],
    "defense_aerospace":  ["RKLB", "ASTS", "PLTR", "LMT", "RTX", "NOC"],
    "space_satellite":    ["RKLB", "ASTS", "LUNR"],
    "quantum":            ["IONQ", "RGTI", "QBTS", "QUBT"],
    "energy_nuclear":     ["OKLO", "SMR", "VRT", "CEG", "NEE", "ETN"],
    "cloud_software":     ["MSFT", "GOOGL", "AMZN", "SNOW", "NOW", "CRM", "PLTR"],
    "health_biotech":     ["HIMS", "TEM", "TMDX", "CELH"],
    "fintech_em":         ["NU", "SOFI", "AFRM", "HOOD"],
    "cybersecurity":      ["CRWD", "PANW", "ZS", "NET", "S"],
    "macro_risk":         ["QQQ", "MSFT", "GOOGL", "NVDA", "TSLA"],
    "geopolitics":        ["NVDA", "AMD", "AVGO", "QQQ", "TSLA"],
}

# ── All tickers ever monitored (union of above) ────────────────────────────────

ALL_WATCHED_TICKERS: frozenset[str] = frozenset(
    list(CORE_HOLDINGS)
    + list(GEM_WATCHLIST)
    + list(SOURCE_EVENT_TICKERS)
    + [t for tickers in THEME_TICKER_MAP.values() for t in tickers]
)


# ── Live holdings helper ───────────────────────────────────────────────────────

def get_live_holdings(store: Any | None = None) -> list[str]:
    """Return owned tickers from the local portfolio DB.

    Falls back to CORE_HOLDINGS if the DB is unavailable or empty.
    """
    try:
        from mypeice.agents.investment.storage import InvestmentStore
        db = store or InvestmentStore()
        with db.connect() as conn:
            rows = conn.execute(
                "SELECT ticker FROM positions ORDER BY ticker"
            ).fetchall()
        tickers = [r["ticker"] for r in rows]
        return tickers if tickers else list(CORE_HOLDINGS)
    except Exception:
        return list(CORE_HOLDINGS)
