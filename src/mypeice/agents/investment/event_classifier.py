"""Event classifier — maps raw news items to structured event types.

Fully rule-based (no LLM). Designed to be fast and deterministic so the
impact engine can rely on consistent categories.

Outputs per raw event:
  event_type   : one of EVENT_TYPES
  direction    : bullish | bearish | neutral
  affected_tickers : list of portfolio tickers materially affected
  confidence   : high | medium | low
"""
from __future__ import annotations

import re
from typing import Any

from mypeice.agents.investment.watchlist import (
    ALL_WATCHED_TICKERS,
    SOURCE_EVENT_READ_THROUGH,
    THEME_TICKER_MAP,
)

# ── Event type registry ────────────────────────────────────────────────────────

EVENT_TYPES = (
    "earnings",
    "analyst_price_target",
    "analyst_rating",
    "sec_filing",
    "insider_trade",
    "macro_rates",
    "macro_inflation",
    "macro_jobs",
    "regulation",
    "product_launch",
    "competition",
    "supply_chain",
    "litigation",
    "valuation",
    "short_pressure",
    "general_news",
)

# Each entry: (event_type, [keyword patterns])
_TYPE_RULES: list[tuple[str, list[str]]] = [
    ("earnings", [
        r"\bearnings\b", r"\beps\b", r"\brevenue\b", r"\bquarterly results?\b",
        r"\beat estimates?\b", r"\bmissed? estimates?\b", r"\bguidance\b",
        r"\bearnings date\b", r"\bearnings report\b",
    ]),
    ("analyst_price_target", [
        r"\bprice target\b", r"\btarget price\b", r"\braises? target\b",
        r"\blowers? target\b", r"\bcuts? target\b", r"\bincreases? target\b",
        r"\bpt (raised?|lowered?|cut|increased?)\b",
    ]),
    ("analyst_rating", [
        r"\bupgrad\w+\b", r"\bdowngrad\w+\b", r"\boverweight\b",
        r"\bunderweight\b", r"\bbuy rating\b", r"\bsell rating\b",
        r"\bneutral rating\b", r"\binitiat\w+ coverage\b", r"\boutperform\b",
        r"\bunderperform\b",
    ]),
    ("insider_trade", [
        r"\binsider (buy|sell|trade|purchase)\b", r"\bform 4\b",
        r"\bceo (buy|sell|purchase)\b", r"\bcfo (buy|sell)\b",
        r"\bexecutive (buy|sell)\b", r"\binsider ownership\b",
    ]),
    ("sec_filing", [
        r"\b8-k\b", r"\b10-q\b", r"\b10-k\b", r"\bsec filing\b",
        r"\bsec disclosure\b", r"\bproxy statement\b", r"\bsec investigation\b",
    ]),
    ("macro_rates", [
        r"\bfederal reserve\b", r"\bfed (rate|meeting|decision|minutes|pivot|hike|cut)\b",
        r"\bfomc\b", r"\binterest rate\b", r"\brate (hike|cut|pause|hold)\b",
        r"\bbond yield\b", r"\b10.year treasury\b",
    ]),
    ("macro_inflation", [
        r"\bcpi\b", r"\bppi\b", r"\bconsumer price index\b", r"\bproducer price\b",
        r"\binflation (data|report|reading|expectation)\b",
        r"\bcore inflation\b", r"\bpce\b",
    ]),
    ("macro_jobs", [
        r"\bjobs report\b", r"\bnonfarm payroll\b", r"\bunemployment (rate|data)\b",
        r"\bjobless claims\b", r"\blabor market\b", r"\bpayroll\b",
    ]),
    ("regulation", [
        r"\bantitrust\b", r"\bftc\b", r"\bdoj\b", r"\bregulat\w+\b",
        r"\bban\b", r"\brestrict\w+\b", r"\bexport (control|restriction|ban)\b",
        r"\bsubpoena\b", r"\bcongress\b", r"\blegislat\w+\b",
    ]),
    ("product_launch", [
        r"\blaunch\w*\b", r"\bunveil\w*\b", r"\bannounce\w* (new|product|chip|model)\b",
        r"\bnew (product|chip|model|service|feature)\b",
        r"\breleases?\b",
    ]),
    ("competition", [
        r"\bmarket share\b", r"\bcompetitor\b", r"\brival\b",
        r"\bbeats? (apple|amazon|google|meta|nvidia|microsoft|amd|intel)\b",
        r"\blooses? ground\b",
    ]),
    ("supply_chain", [
        r"\bsupply chain\b", r"\bsupplier\b", r"\bsemiconductor shortage\b",
        r"\btsmc\b", r"\bwafer\b", r"\bmanufacturing\b", r"\bfab\b",
    ]),
    ("litigation", [
        r"\blawsuit\b", r"\bsettlement\b", r"\bcourt\b", r"\blegal action\b",
        r"\bclass action\b", r"\bdamages\b", r"\bjudgment\b",
    ]),
    ("valuation", [
        r"\bpe ratio\b", r"\bovervalued\b", r"\bundervalued\b",
        r"\bfair value\b", r"\bdcf\b", r"\bmarket cap\b", r"\bvaluation\b",
    ]),
    ("short_pressure", [
        r"\bshort interest\b", r"\bshort seller\b", r"\bshort volume\b",
        r"\bshort squeeze\b", r"\bput options?\b", r"\bbear case\b",
    ]),
]

# Event type base weights (for impact scoring)
EVENT_TYPE_WEIGHT: dict[str, int] = {
    "earnings": 30,
    "sec_filing": 28,
    "insider_trade": 24,
    "macro_rates": 26,
    "macro_inflation": 24,
    "macro_jobs": 20,
    "analyst_price_target": 22,
    "analyst_rating": 20,
    "regulation": 25,
    "litigation": 22,
    "product_launch": 18,
    "competition": 16,
    "supply_chain": 18,
    "short_pressure": 18,
    "valuation": 12,
    "general_news": 5,
}

# Legacy alias kept for any existing callers; prefer ALL_WATCHED_TICKERS.
ALL_PORTFOLIO_TICKERS: frozenset[str] = ALL_WATCHED_TICKERS

# Cross-impact keywords: if the text mentions these, add extra tickers.
# Only tickers that are in ALL_WATCHED_TICKERS will actually be emitted.
_CROSS_IMPACT_RULES: list[tuple[str, list[str]]] = [
    (r"\bnvidia\b|\bnvda\b|\bgpu\b|\bblackwell\b|\bhopper\b|\bcuda\b",
     ["NVDA", "QQQ", "ALAB", "CRDO", "VRT"]),
    (r"\bmicrosoft\b|\bmsft\b|\bazure\b|\bcopilot\b|\bbing\b", ["MSFT", "QQQ"]),
    (r"\bgoogle\b|\bgoogl\b|\balphabit\b|\bgoogle cloud\b|\bgemini\b|\byoutube\b",
     ["GOOGL", "QQQ"]),
    (r"\btesla\b|\btsla\b|\belon musk\b|\boptimus\b|\bfsd\b", ["TSLA", "QQQ"]),
    (r"\bqqq\b|\bnasdaq\b|\btech sector\b|\btech stocks?\b", ["QQQ"]),
    (r"\bai chip\b|\bai semiconductor\b|\bai accelerator\b", ["NVDA", "QQQ", "MSFT", "AMD"]),
    (r"\b(broadcom|avgo)\b.*\b(earnings|guidance|ai|custom silicon|networking|ethernet)\b"
     r"|\b(custom silicon|ai networking|ethernet switching)\b",
     ["AVGO", "ALAB", "CRDO", "MRVL", "NVDA", "QQQ"]),
    (r"\binterest rate\b|\bfed rate\b|\bfomc\b|\btreasury yield\b",
     ["QQQ", "MSFT", "GOOGL", "NVDA", "TSLA"]),
    (r"\bexport (ban|restriction|control)\b", ["NVDA", "QQQ", "AMD"]),
    (r"\bantitrust\b.*\bgoogle\b|\bgoogle\b.*\bantitrust\b", ["GOOGL", "QQQ"]),
    (r"\brocket lab\b|\brklb\b", ["RKLB"]),
    (r"\basts\b|\bast spacemobile\b", ["ASTS"]),
    (r"\bionq\b|\brgti\b|\bqbts\b|\bquantum computing\b", ["IONQ", "RGTI", "QBTS"]),
    (r"\boklo\b|\bnuclear (energy|power|smr)\b|\bsmall modular reactor\b", ["OKLO"]),
    (r"\bhims\b|\bhims & hers\b|\bglp.1\b|\bweight.?loss drug\b", ["HIMS"]),
    (r"\bvertiv\b|\bvrt\b", ["VRT"]),
    (r"\bruby\b|\brbrk\b", ["RBRK"]),
    (r"\bapplovin\b|\bapp\b", ["APP"]),
]


class EventClassifier:
    """Classify a raw event dict into structured fields."""

    def classify(self, raw_event: dict[str, Any]) -> dict[str, Any]:
        """Add event_type, direction, affected_tickers, confidence to a raw event dict.

        Returns a new dict (does not mutate input).
        """
        text = _combined_text(raw_event)
        event_type = self._detect_type(text, raw_event)
        direction = self._detect_direction(text, raw_event)
        affected = self._detect_affected_tickers(text, raw_event)
        confidence = self._detect_confidence(text, event_type, raw_event)

        return {
            **raw_event,
            "event_type": event_type,
            "direction": direction,
            "affected_tickers": affected,
            "confidence": confidence,
            "type_weight": EVENT_TYPE_WEIGHT.get(event_type, 5),
        }

    def classify_many(self, raw_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [self.classify(e) for e in raw_events]

    # ── Internal ───────────────────────────────────────────────────────────────

    @staticmethod
    def _detect_type(text: str, raw: dict[str, Any]) -> str:
        # Earnings calendar synthetic events are pre-labelled
        if raw.get("collection_source") == "earnings_calendar":
            return "earnings"

        lower = text.lower()
        for event_type, patterns in _TYPE_RULES:
            if any(re.search(p, lower) for p in patterns):
                return event_type
        return "general_news"

    @staticmethod
    def _detect_direction(text: str, raw: dict[str, Any]) -> str:
        # Use existing ResearchService sentiment if present
        existing = raw.get("sentiment")
        if existing in ("bullish", "bearish"):
            return existing

        # Earnings calendar: upcoming = neutral, just_reported = use sentiment later
        if raw.get("collection_source") == "earnings_calendar":
            return "neutral"

        from mypeice.agents.investment.research import ResearchService
        return ResearchService._classify_text(text)  # noqa: SLF001

    @staticmethod
    def _detect_affected_tickers(text: str, raw: dict[str, Any]) -> list[str]:
        tickers: set[str] = set()

        # Primary ticker from collection (always include if it's in our universe)
        primary = raw.get("primary_ticker")
        if primary and primary in ALL_WATCHED_TICKERS:
            tickers.add(primary)

        # Theme lookup via THEME_TICKER_MAP (watchlist.py single source of truth)
        theme = raw.get("sector_theme")
        if theme and theme in THEME_TICKER_MAP:
            tickers.update(THEME_TICKER_MAP[theme])

        # Cross-impact keyword rules (filter to watched universe)
        lower = text.lower()
        for pattern, extra_tickers in _CROSS_IMPACT_RULES:
            if re.search(pattern, lower):
                tickers.update(t for t in extra_tickers if t in ALL_WATCHED_TICKERS)

        event_type = EventClassifier._detect_type(text, raw)
        if _is_read_through_event(event_type):
            for t in SOURCE_EVENT_READ_THROUGH.get(str(primary or "").upper(), []):
                if t in ALL_WATCHED_TICKERS:
                    tickers.add(t)

        # Broad macro / regulation events affect all core tickers
        if not tickers and raw.get("collection_source") in ("theme_rss", "sector_rss"):
            theme = raw.get("sector_theme", "")
            if "macro" in theme or "regulation" in theme or "geopolit" in theme:
                tickers.update(THEME_TICKER_MAP.get("macro_risk", []))

        return sorted(tickers)

    @staticmethod
    def _detect_confidence(text: str, event_type: str, raw: dict[str, Any]) -> str:
        # Earnings calendar from yfinance is reliable
        if raw.get("collection_source") == "earnings_calendar":
            return "high"
        # SEC/regulatory/insider events are explicit
        if event_type in ("sec_filing", "insider_trade", "regulation", "litigation"):
            return "medium"
        # Macro events: depends on source
        if event_type in ("macro_rates", "macro_inflation", "macro_jobs"):
            return "medium"
        # Analyst events: low-medium (often rumour)
        if event_type in ("analyst_price_target", "analyst_rating"):
            return "low"
        return "low"


# ── Helpers ────────────────────────────────────────────────────────────────────

def _combined_text(raw: dict[str, Any]) -> str:
    return f"{raw.get('title', '')} {raw.get('summary', '')}"


def _is_read_through_event(event_type: str) -> bool:
    return event_type in {
        "earnings",
        "sec_filing",
        "analyst_price_target",
        "analyst_rating",
        "product_launch",
        "supply_chain",
        "competition",
    }
