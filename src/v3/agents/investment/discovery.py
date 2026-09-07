"""Dynamic market universe builder.

Fetches live candidates from free public sources so the agent is not
limited to a hardcoded watchlist. The goal is a scored pool of 40-80
tickers refreshed on every discovery call.

Sources (no API key required):
- yfinance Screener: most_actives, day_gainers, growth_technology_stocks
- Yahoo Finance RSS trending tickers
- Google News RSS for cross-sector momentum themes
- Hardcoded seed list as a reliable fallback
"""
from __future__ import annotations

import logging
import re
from time import time
from urllib.parse import quote_plus
from xml.etree import ElementTree

import httpx

log = logging.getLogger(__name__)

# ── Seed list — always included as a floor ───────────────────────────────────
SEED_UNIVERSE: tuple[str, ...] = (
    # AI infrastructure
    "NVDA", "AMD", "AVGO", "ALAB", "CRDO", "SMCI",
    # AI software / cloud
    "MSFT", "GOOGL", "META", "AMZN", "CRM", "NOW", "SNOW",
    # Quantum / space / energy-tech
    "IONQ", "RGTI", "QBTS", "RKLB", "ASTS", "OKLO",
    # Health-tech
    "HIMS", "TEM", "CELH", "TMDX",
    # Fintech / emerging
    "NU", "APP", "RBRK",
    # AI data center cooling / power
    "VRT", "CLS", "EQIX",
    # ETFs as portfolio anchors
    "QQQ", "SOXX", "ARKK",
)

# Cross-sector emotion universe for dynamic candidates. This is intentionally
# broader than the AI/semiconductor core so premarket movers in biotech, crypto,
# fintech, space, nuclear/power, software, and consumer momentum can enter the
# weekly dynamic pool instead of living only on the morning scalping board.
EMOTION_DYNAMIC_UNIVERSE: tuple[str, ...] = (
    # AI infrastructure / semiconductors
    "NVDA", "AMD", "AVGO", "MRVL", "ARM", "SMCI", "ALAB", "CRDO", "ANET",
    "DELL", "VRT", "CLS", "COHR", "LITE", "GLW", "MPWR", "LSCC", "TER", "ONTO",
    # AI storage / memory
    "MU", "WDC", "PSTG",
    # Foundry
    "TSM",
    # Biotech / pharma
    "VKTX", "HIMS", "TEM", "TMDX", "RXRX", "SDGR", "PCVX", "CRSP", "BEAM", "NUVL",
    # Crypto / blockchain
    "COIN", "MSTR", "CLSK", "IREN",
    # Fintech / retail participation
    "SOFI", "AFRM", "UPST", "APP",
    # Quantum / space / defense
    "IONQ", "RGTI", "QBTS", "QUBT", "RKLB", "ASTS", "SPCX", "LUNR", "KTOS", "AVAV", "AXON",
    # Energy / power / nuclear
    "OKLO", "SMR", "CEG", "VST", "ETN", "PWR", "MYRG", "MOD", "FSLR", "ENPH",
    # Software / cyber / data
    "PLTR", "DDOG", "SNOW", "RBRK", "NET", "CRWD", "PANW", "ZS",
    # Consumer momentum / squeeze
    "TSLA", "CELH", "CAVA", "RDDT",
)

MOMENTUM_NEWS_THEMES: tuple[str, ...] = (
    "premarket biggest stock gainers",
    "premarket stock movers why moving",
    "biotech stock surges FDA trial data",
    "pharma stock surges FDA approval",
    "crypto miner stock surges bitcoin",
    "fintech stock surges retail traders",
    "quantum stock surges",
    "space stock surges launch contract",
    "nuclear stock surges AI power demand",
    "consumer stock short squeeze surges",
    "cybersecurity stock surges",
    "AI semiconductor stock surges",
)

# Keyword → ticker extraction from news text
_TICKER_PATTERN = re.compile(r"\b([A-Z]{2,5})\b")
_IGNORED_WORDS = frozenset(
    {
        # Articles / prepositions / conjunctions
        "A", "AN", "THE", "AND", "OR", "IN", "ON", "AT", "IS", "ARE",
        "BY", "FOR", "OF", "TO", "DO", "AS", "UP", "IF", "IT",
        "BE", "NO", "SO", "WE", "HE", "SHE", "YOU", "HAS", "HAD",
        "NOT", "BUT", "CAN", "TOO", "OUT", "HOW", "WHY",
        "ITS", "OUR", "OWN", "OFF", "ALL", "NOW",
        # Business / financial abbreviations (not stock tickers)
        "CEO", "CFO", "COO", "CTO", "CMO", "IPO", "ETF", "SEC",
        "FED", "GDP", "EPS", "ROI", "ROE", "FCF", "IRR", "NPV",
        "EBIT", "EBITDA", "YOY", "QOQ", "YTD", "MOM", "AUM",
        "PE", "PB", "PS", "NII", "NAV",
        "INC", "LLC", "LTD", "PLC", "LP", "GP", "JV",
        # Stock market / exchange names
        "NYSE", "NASDAQ", "CNBC", "DOW", "DJIA", "SPX", "VIX",
        "SGX", "TSX", "LSE", "ASX",
        # Geographic / regulatory
        "US", "EU", "UK", "UN", "IMF", "WHO", "WTO", "OECD",
        "USD", "EUR", "GBP", "JPY", "CNY", "CHF",
        "EMEA", "APAC", "ASEAN", "LATAM", "MENA",
        # Media outlets (commonly appear as all-caps in headlines)
        "CNN", "NPR", "WSJ", "BBC", "ABC", "CBS", "NBC", "PBS",
        "FOX", "VOA", "AOL", "BNN", "CNET",
        # Technology / industry terms (not tickers)
        "AI", "ML", "API", "SDK", "ERP", "CRM",
        "AR", "VR", "XR", "PC", "OS", "DB", "OT",
        "EV", "ICE", "BEV", "PHEV", "HEV",
        "SMR", "LNG", "LPG", "GHG", "ESG",
        "CHIPS", "TSMC",   # CHIPS Act; TSMC = TSM on yfinance
        "NODX",            # Singapore stat (non-oil domestic exports)
        "MAHA",            # "Make America Healthy Again" slogan
        # Calendar / period labels
        "Q1", "Q2", "Q3", "Q4", "H1", "H2", "FY",
        "JAN", "FEB", "MAR", "APR", "MAY", "JUN",
        "JUL", "AUG", "SEP", "OCT", "NOV", "DEC",
        # Generic adjectives / verbs common in headlines
        "TOP", "BIG", "HOT", "KEY", "NEW", "OLD", "LOW", "HIGH",
        "CUT", "BUY", "GET", "USE", "SET", "PAY", "RUN", "HIT",
        "ADD", "SAY", "SAYS", "SAID", "MOVE", "RISE", "FALL",
        "DEAL", "PLAN", "GROW", "FIRM", "BANK", "FUND",
        "COST", "MARK", "LEAD", "HEAD", "NEXT", "LAST", "JUST",
        # Korean / Asian company abbreviations that confuse the regex
        "SK",    # SK Hynix is "000660.KS" not "SK"
        "KLA",   # KLA Corporation is "KLAC" not "KLA"
        # Synced from weekly_plan._DYNAMIC_TICKER_BLOCKLIST — terms that slip
        # through screeners or RSS but are never US equity tickers
        "FDA",   # Food & Drug Administration
        "DRAM",  # memory type, not a ticker
        "EPYC",  # AMD CPU brand
        "FOMO",  # "fear of missing out"
        "IFX",   # Infineon — trades in Germany, not on US exchanges
        "KOSPI", # Korean stock index
        "NFP",   # Non-Farm Payrolls
        "ASSET", # generic term
        "XTRA",  # Deutsche Börse trading system
        "XLK",   # kept in weekly_plan blocklist for dynamic-universe filtering
    }
)


class MarketDiscoveryService:
    """Builds a dynamic universe of tickers from live sources."""

    def __init__(self, timeout_seconds: float = 4.0) -> None:
        self.timeout_seconds = timeout_seconds
        self._ticker_validation_cache: dict[str, tuple[float, bool]] = {}

    def build_universe(self, max_tickers: int = 60) -> list[str]:
        """Return a deduplicated list of up to max_tickers tickers.

        Priority order:
        1. First slice of live movers/trending tickers
        2. Cross-sector emotion universe
        3. Remaining live movers and cross-sector news hits
        4. Seed list
        """
        live_candidates: list[str] = []
        live_candidates.extend(self._fetch_yfinance_screener())
        live_candidates.extend(self._fetch_yahoo_trending_rss())

        news_candidates: list[str] = []
        for theme in MOMENTUM_NEWS_THEMES:
            news_candidates.extend(self._extract_tickers_from_news_rss(theme, days=7))

        live_front = max(8, min(18, max_tickers // 3))
        candidates: list[str] = []
        candidates.extend(live_candidates[:live_front])
        candidates.extend(_interleaved_emotion_dynamic_universe())
        candidates.extend(live_candidates[live_front:])
        candidates.extend(news_candidates)
        candidates.extend(SEED_UNIVERSE)

        return self._deduplicate_validated(candidates, max_tickers)

    def _fetch_yfinance_screener(self) -> list[str]:
        tickers: list[str] = []
        screens = ("most_actives", "day_gainers", "growth_technology_stocks")
        try:
            import yfinance as yf  # type: ignore[import-untyped]

            for screen in screens:
                try:
                    result = yf.screen(screen, count=20)
                    quotes = (result or {}).get("quotes") or []
                    for q in quotes:
                        sym = (q.get("symbol") or "").strip().upper()
                        if _valid_ticker(sym):
                            tickers.append(sym)
                except Exception as exc:
                    # Tolerant but VISIBLE. A silently-swallowed failure here
                    # returns [] and quietly strips the market-wide mover feed
                    # from every caller (SIP scan, opportunity discovery) —
                    # which is exactly how the yfinance 1.4.x removal of
                    # `yf.Screener` went unnoticed.
                    log.warning("yfinance screen %r failed: %s", screen, exc)
                    continue
        except ImportError:
            pass
        if not tickers:
            log.warning("yfinance screener returned no tickers across %s", list(screens))
        return tickers

    def _fetch_yahoo_trending_rss(self) -> list[str]:
        """Yahoo Finance trending-ticker RSS — returns ticker symbols directly."""
        tickers: list[str] = []
        url = (
            "https://feeds.finance.yahoo.com/rss/2.0/trendingbeta"
            "?region=US&lang=en-US"
        )
        try:
            with httpx.Client(timeout=self.timeout_seconds, follow_redirects=True) as client:
                resp = client.get(url)
                resp.raise_for_status()
                root = ElementTree.fromstring(resp.text)
                for item in root.findall(".//item"):
                    # Yahoo trending RSS puts the ticker in <title>
                    title = (item.findtext("title") or "").strip().upper()
                    sym = title.split()[0] if title else ""
                    if _valid_ticker(sym):
                        tickers.append(sym)
                    # Also scan the link for /quote/TICKER/
                    link = item.findtext("link") or ""
                    m = re.search(r"/quote/([A-Z]{1,5})/", link)
                    if m and _valid_ticker(m.group(1)):
                        tickers.append(m.group(1))
        except Exception:
            pass
        return tickers

    def _extract_tickers_from_news_rss(self, theme: str, days: int = 7) -> list[str]:
        """Extract mentioned tickers from a Google News RSS feed for a theme."""
        tickers: list[str] = []
        url = (
            "https://news.google.com/rss/search"
            f"?q={quote_plus(theme)}&hl=en-US&gl=US&ceid=US:en"
        )
        try:
            with httpx.Client(timeout=self.timeout_seconds, follow_redirects=True) as client:
                resp = client.get(url)
                resp.raise_for_status()
                root = ElementTree.fromstring(resp.text)
                for item in root.findall(".//item"):
                    text = (
                        (item.findtext("title") or "")
                        + " "
                        + (item.findtext("description") or "")
                    )
                    for match in _TICKER_PATTERN.findall(text):
                        if _valid_ticker(match):
                            tickers.append(match)
        except Exception:
            pass
        return tickers

    def validate_ticker(self, symbol: str) -> bool:
        clean = symbol.strip().upper()
        if not _valid_ticker(clean):
            return False
        cached = self._ticker_validation_cache.get(clean)
        now = time()
        if cached is not None and now - cached[0] < 900:
            return cached[1]
        valid = self._validate_ticker_live(clean)
        self._ticker_validation_cache[clean] = (now, valid)
        return valid

    def _validate_ticker_live(self, symbol: str) -> bool:
        try:
            import yfinance as yf  # type: ignore[import-untyped]

            fast_info = yf.Ticker(symbol).fast_info
            last_price = _fast_info_value(fast_info, "lastPrice")
            exchange = _fast_info_value(fast_info, "exchange")
            quote_type = str(_fast_info_value(fast_info, "quoteType") or "").lower()
            return (
                last_price is not None
                and float(last_price) > 0
                and bool(exchange)
                and quote_type not in {"", "none", "unknown"}
            )
        except Exception:
            return False

    def _deduplicate_validated(self, tickers: list[str], max_tickers: int) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for ticker in tickers:
            clean = ticker.strip().upper()
            if clean in seen or not clean:
                continue
            seen.add(clean)
            if not self.validate_ticker(clean):
                continue
            result.append(clean)
            if len(result) >= max_tickers:
                break
        return result

    def get_sector_leaders(self) -> dict[str, list[str]]:
        """Return a curated map of sector → top tickers for context."""
        return {
            "AI_infrastructure": ["NVDA", "AMD", "AVGO", "ALAB", "CRDO"],
            "AI_software": ["MSFT", "GOOGL", "CRM", "NOW", "SNOW", "PLTR"],
            "cloud": ["AMZN", "GOOGL", "MSFT", "EQIX", "NET"],
            "semiconductor": ["NVDA", "AMD", "AVGO", "QCOM", "MRVL", "TSM", "SOXX"],
            "quantum": ["IONQ", "RGTI", "QBTS", "QUBT"],
            "space": ["RKLB", "ASTS", "SPCX", "SPCE"],
            "clean_energy": ["OKLO", "SMR", "FSLR", "ENPH"],
            "biotech": ["TEM", "HIMS", "TMDX", "CELH"],
            "fintech": ["SOFI", "AFRM", "UPST", "APP"],
            "data_center_power": ["VRT", "CLS", "EQIX", "DLR"],
        }


# ── Helpers ───────────────────────────────────────────────────────────────────

def _valid_ticker(sym: str) -> bool:
    """Cheap filter: 2-5 uppercase letters, not a noise word."""
    if not sym or not re.fullmatch(r"[A-Z]{2,5}", sym):
        return False
    if sym in _IGNORED_WORDS:
        return False
    return True


def _interleaved_emotion_dynamic_universe() -> list[str]:
    sectors: list[tuple[str, ...]] = [
        ("NVDA", "AMD", "AVGO", "MRVL", "ARM", "SMCI", "ALAB", "CRDO", "ANET",
         "DELL", "VRT", "CLS", "MPWR", "LSCC", "TER", "ONTO"),
        ("VKTX", "HIMS", "TEM", "TMDX", "RXRX", "SDGR", "PCVX", "CRSP", "BEAM", "NUVL"),
        ("COIN", "MSTR", "CLSK", "IREN"),
        ("SOFI", "AFRM", "UPST", "APP"),
        ("IONQ", "RGTI", "QBTS", "QUBT", "RKLB", "ASTS", "LUNR", "KTOS", "AVAV", "AXON"),
        ("OKLO", "SMR", "CEG", "VST", "ETN", "PWR", "FSLR", "ENPH"),
        ("PLTR", "DDOG", "SNOW", "RBRK", "NET", "CRWD", "PANW", "ZS"),
        ("TSLA", "CELH", "CAVA", "RDDT"),
    ]
    result: list[str] = []
    max_len = max(len(sector) for sector in sectors)
    for index in range(max_len):
        for sector in sectors:
            if index < len(sector):
                result.append(sector[index])
    return _deduplicate(result, max_tickers=len(EMOTION_DYNAMIC_UNIVERSE))


def _deduplicate(tickers: list[str], max_tickers: int) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for t in tickers:
        clean = t.strip().upper()
        if clean and clean not in seen:
            seen.add(clean)
            result.append(clean)
            if len(result) >= max_tickers:
                break
    return result


def _fast_info_value(fast_info: object, key: str) -> object | None:
    if isinstance(fast_info, dict):
        return fast_info.get(key)
    snake_key = re.sub(r"(?<!^)(?=[A-Z])", "_", key).lower()
    return getattr(fast_info, key, getattr(fast_info, snake_key, None))


def fetch_dynamic_universe(max_tickers: int = 60) -> list[str]:
    """Module-level convenience wrapper."""
    return MarketDiscoveryService().build_universe(max_tickers=max_tickers)
