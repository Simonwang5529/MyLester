"""Event collector — fetches raw news and macro events for portfolio tickers.

Builds on ResearchService's RSS/yfinance layer. Returns a flat list of raw
event dicts ready for event_classifier.py to classify and score.

Sources (no API key required):
  - Google News RSS per ticker (core holdings + gem watchlist)
  - Google News RSS for sector/macro theme queries
  - yfinance earnings calendar (for upcoming earnings windows)

Coverage tracking:
  Every source attempt is recorded in self.coverage_report so the caller can
  distinguish between "no news", "source failed", "found but weak", etc.
"""
from __future__ import annotations

import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote_plus

import httpx

from mypeice.agents.investment.earnings import EarningsService
from mypeice.agents.investment.research import ResearchService
from mypeice.agents.investment.watchlist import (
    GEM_WATCHLIST,
    SOURCE_EVENT_TICKERS,
    THEME_QUERIES,
    get_live_holdings,
)

_SEC_USER_AGENT = "mypeice-agent/1.0 investment-research contact@example.com"
_SEC_TICKER_CIK_CACHE: dict[str, str] | None = None


class EventCollector:
    """Collect raw news events for portfolio tickers and macro themes.

    Args:
        core_tickers: Owned tickers (layer 1 — high priority). If None,
            reads live holdings from the portfolio DB, falling back to
            watchlist.CORE_HOLDINGS.
        watchlist_tickers: Small-cap / theme candidates (layer 1 — secondary).
            Defaults to watchlist.GEM_WATCHLIST.
        source_event_tickers: Industry leaders/upstream tickers scanned for
            read-through events even when not held or trade candidates.
        store: Optional InvestmentStore — passed through to get_live_holdings().
        timeout_seconds: HTTP timeout per request.
        days_back: How many days of news to collect.
        max_per_source: Max items per RSS feed / query.
        earnings_window_days: Include earnings events this many days before/after today.
    """

    def __init__(
        self,
        core_tickers: tuple[str, ...] | list[str] | None = None,
        watchlist_tickers: tuple[str, ...] | list[str] = GEM_WATCHLIST,
        source_event_tickers: tuple[str, ...] | list[str] = SOURCE_EVENT_TICKERS,
        store: Any | None = None,
        timeout_seconds: float = 8.0,
        days_back: int = 2,
        max_per_source: int = 8,
        earnings_window_days: int = 7,
        earnings_service: EarningsService | None = None,
    ) -> None:
        self.core_tickers: list[str] = (
            list(core_tickers) if core_tickers is not None
            else get_live_holdings(store)
        )
        self.watchlist_tickers: list[str] = list(watchlist_tickers)
        self.source_event_tickers: list[str] = list(source_event_tickers)
        self.timeout_seconds = timeout_seconds
        self.days_back = days_back
        self.max_per_source = max_per_source
        self.earnings_window_days = earnings_window_days
        self._earnings = earnings_service or EarningsService(timeout_seconds=timeout_seconds)
        self._research = ResearchService(timeout_seconds=timeout_seconds)
        # Populated during collect_all(); callers can inspect after the call.
        self.coverage_report: dict[str, Any] = {}
        self._event_cache: list[dict[str, Any]] | None = None
        self._cache_lock = threading.Lock()

    # ── Public API ─────────────────────────────────────────────────────────────

    def collect_all(self) -> list[dict[str, Any]]:
        """Collect ticker news + theme news + earnings. Returns deduplicated events.

        Results are cached per instance so repeated calls (e.g. from multiple
        EventSensor.observe() calls on the same collector) only fetch once.
        Thread-safe via an internal lock.
        """
        with self._cache_lock:
            if self._event_cache is None:
                self._event_cache = self._fetch_all()
            return list(self._event_cache)

    def _fetch_all(self) -> list[dict[str, Any]]:
        """Internal: perform the actual multi-source fetch (called once per instance)."""
        events: list[dict[str, Any]] = []
        coverage: dict[str, dict[str, Any]] = {}

        # Layer 1a: Core holdings (high-priority tickers)
        for ticker in self.core_tickers:
            items, status = self._collect_ticker_news_tracked(ticker, tier="core")
            events.extend(items)
            coverage[f"ticker:{ticker}"] = {
                "tier": "core", "status": status, "count": len(items),
            }

        # Layer 1b: Gem watchlist (small-cap candidates)
        for ticker in self.watchlist_tickers:
            items, status = self._collect_ticker_news_tracked(ticker, tier="watchlist")
            events.extend(items)
            coverage[f"ticker:{ticker}"] = {
                "tier": "watchlist", "status": status, "count": len(items),
            }

        # Layer 1c: Source-event universe (industry leaders/upstream read-through)
        for ticker in self._source_event_only_tickers():
            items, status = self._collect_ticker_news_tracked(ticker, tier="source_event")
            events.extend(items)
            coverage[f"source_event:{ticker}"] = {
                "tier": "source_event", "status": status, "count": len(items),
            }

        # Layer 2: Theme / sector queries
        theme_items, theme_coverage = self._collect_theme_news()
        events.extend(theme_items)
        coverage.update(theme_coverage)

        # Earnings calendar for holdings and source-event tickers
        earnings, earnings_status = self._collect_earnings_events()
        events.extend(earnings)
        coverage["earnings_calendar"] = {
            "tier": "source_event", "status": earnings_status, "count": len(earnings),
        }

        # Layer 3: SEC EDGAR 8-K + Form 4 for watched tickers
        edgar_items, edgar_coverage = self._collect_edgar_signals()
        events.extend(edgar_items)
        coverage.update(edgar_coverage)

        # Layer 4: Specialised theme RSS (arXiv, SpaceNews, NRC, FAA)
        spec_items, spec_coverage = self._collect_specialized_rss()
        events.extend(spec_items)
        coverage.update(spec_coverage)

        deduped = _global_dedupe(events)
        self.coverage_report = _build_coverage_summary(coverage, deduped)
        return deduped

    def collect_ticker_news(self, ticker: str) -> list[dict[str, Any]]:
        """Collect news for a single ticker (convenience method)."""
        items, _ = self._collect_ticker_news_tracked(ticker, tier="adhoc")
        return items

    def collect_macro_events(self) -> list[dict[str, Any]]:
        """Collect theme/sector news only (convenience method)."""
        items, _ = self._collect_theme_news()
        return items

    # ── Internal ───────────────────────────────────────────────────────────────

    def _source_event_only_tickers(self) -> list[str]:
        existing = {t.upper() for t in [*self.core_tickers, *self.watchlist_tickers]}
        return [
            t.upper()
            for t in self.source_event_tickers
            if t.upper() not in existing
        ]

    def _earnings_tickers(self) -> list[str]:
        return list(dict.fromkeys(
            t.upper() for t in [*self.core_tickers, *self.source_event_tickers]
        ))

    def _edgar_watched_tickers(self) -> list[str]:
        return list(dict.fromkeys(
            t.upper()
            for t in [*self.core_tickers, *self.watchlist_tickers, *self.source_event_tickers]
        ))

    def _collect_ticker_news_tracked(
        self, ticker: str, tier: str
    ) -> tuple[list[dict[str, Any]], str]:
        """Fetch RSS news for one ticker. Returns (items, status_string)."""
        try:
            items = self._research.search_stock_news(
                ticker, days=self.days_back, max_items=self.max_per_source
            )
            for item in items:
                item["primary_ticker"] = ticker.upper()
                item["collection_source"] = "ticker_rss"
                item["ticker_tier"] = tier
            return items, "ok" if items else "empty"
        except Exception as exc:
            return [], f"error:{type(exc).__name__}"

    def _collect_theme_news(
        self,
    ) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        """Fetch Google News RSS for every THEME_QUERIES entry.

        Returns (all_items, coverage_dict_keyed_by_theme_query).
        """
        cutoff = datetime.now(timezone.utc) - timedelta(days=self.days_back)
        items: list[dict[str, Any]] = []
        coverage: dict[str, dict[str, Any]] = {}

        with httpx.Client(timeout=self.timeout_seconds, follow_redirects=True) as client:
            for theme, query in THEME_QUERIES:
                key = f"theme:{theme}:{query[:40]}"
                url = (
                    "https://news.google.com/rss/search?"
                    f"q={quote_plus(query)}&hl=en-US&gl=US&ceid=US:en"
                )
                try:
                    resp = client.get(url)
                    resp.raise_for_status()
                    parsed = self._research._parse_rss(resp.text, "google_news", cutoff)  # noqa: SLF001
                    batch = parsed[: self.max_per_source]
                    for item in batch:
                        item["primary_ticker"] = None
                        item["collection_source"] = "theme_rss"
                        item["sector_theme"] = theme
                    items.extend(batch)
                    coverage[key] = {
                        "tier": "theme", "theme": theme,
                        "status": "ok" if batch else "empty",
                        "count": len(batch),
                    }
                except Exception as exc:
                    coverage[key] = {
                        "tier": "theme", "theme": theme,
                        "status": f"error:{type(exc).__name__}",
                        "count": 0,
                    }

        return items, coverage

    def _collect_earnings_events(
        self,
    ) -> tuple[list[dict[str, Any]], str]:
        """Return upcoming/recent earnings dates as synthetic events."""
        events: list[dict[str, Any]] = []

        for ticker in self._earnings_tickers():
            try:
                item = self._earnings.get_earnings_date(ticker)
                ed = item.get("next_earnings")
                delta = item.get("days_until")
                if ed is None or delta is None:
                    continue
                if abs(int(delta)) > self.earnings_window_days:
                    continue
                direction = "upcoming" if int(delta) >= 0 else "just_reported"
                events.append({
                    "title": f"{ticker} earnings {direction}: {ed}",
                    "source": "yfinance_calendar",
                    "url": f"https://finance.yahoo.com/quote/{ticker}",
                    "published_at": datetime.now(timezone.utc).isoformat(),
                    "summary": (
                        f"{ticker} earnings date is {ed} "
                        f"({abs(int(delta))} days {'away' if int(delta) >= 0 else 'ago'})."
                    ),
                    "sentiment": "neutral",
                    "primary_ticker": ticker,
                    "collection_source": "earnings_calendar",
                    "sector_theme": None,
                    "earnings_days_delta": int(delta),
                })
            except Exception:
                continue

        return events, "ok" if events else "empty"

    def _collect_edgar_signals(
        self,
    ) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        """Fetch recent SEC EDGAR 8-K and Form 4 filings for watched tickers.

        Uses SEC EDGAR submissions API — completely free, no API key.
        8-K = material corporate events (earnings, deals, leadership changes).
        Form 4 = insider buy/sell transactions (strong leading signal).
        """
        all_items: list[dict[str, Any]] = []
        coverage: dict[str, dict[str, Any]] = {}
        watched = self._edgar_watched_tickers()
        cutoff = (datetime.now(timezone.utc) - timedelta(days=self.days_back + 1)).date()
        forms = [
            ("8-K", "sec_filing", "edgar_8k"),
            ("4", "insider_trade", "edgar_form4"),
        ]

        headers = {"User-Agent": _SEC_USER_AGENT}
        with httpx.Client(
            timeout=self.timeout_seconds,
            follow_redirects=True,
            headers=headers,
        ) as client:
            try:
                cik_map = _sec_ticker_cik_map(client)
            except Exception as exc:
                for ticker in watched:
                    for form_type, _, _ in forms:
                        coverage[f"edgar:{ticker}:{form_type}"] = {
                            "tier": "edgar",
                            "status": f"error:{type(exc).__name__}",
                            "count": 0,
                        }
                return [], coverage

            for ticker in watched:
                cik = cik_map.get(ticker)
                if cik is None:
                    for form_type, _, _ in forms:
                        coverage[f"edgar:{ticker}:{form_type}"] = {
                            "tier": "edgar",
                            "status": "error:CIKNotFound",
                            "count": 0,
                        }
                    continue

                try:
                    resp = client.get(f"https://data.sec.gov/submissions/CIK{cik}.json")
                    resp.raise_for_status()
                    recent = resp.json().get("filings", {}).get("recent", {})
                except Exception as exc:
                    for form_type, _, _ in forms:
                        coverage[f"edgar:{ticker}:{form_type}"] = {
                            "tier": "edgar",
                            "status": f"error:{type(exc).__name__}",
                            "count": 0,
                        }
                    continue

                for form_type, event_type, source_label in forms:
                    items, warnings = _edgar_items_from_recent(
                        ticker=ticker,
                        cik=cik,
                        recent=recent,
                        form_type=form_type,
                        event_type=event_type,
                        source_label=source_label,
                        cutoff=cutoff,
                        max_items=self.max_per_source,
                    )
                    all_items.extend(items)
                    coverage[f"edgar:{ticker}:{form_type}"] = {
                        "tier": "edgar",
                        "status": "ok" if items else "empty",
                        "count": len(items),
                        "warnings": warnings,
                    }

        return all_items, coverage

    def _collect_specialized_rss(
        self,
    ) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
        """Fetch specialised theme RSS feeds that provide 1-4 week advance signals.

        These feed types carry information BEFORE it appears in mainstream news:
          - arXiv cs.AI / q-ph  : AI + quantum research (signals AI infrastructure,
                                   quantum computing breakthroughs)
          - SpaceNews            : launch contracts, satellite awards (RKLB, ASTS)
          - NRC.gov news         : nuclear licence approvals (OKLO, SMR)
          - FAA launch licences  : launch window approvals (RKLB)

        All free, no authentication required.
        """
        cutoff = datetime.now(timezone.utc) - timedelta(days=max(self.days_back, 3))
        all_items: list[dict[str, Any]] = []
        coverage: dict[str, dict[str, Any]] = {}

        SPECIALIZED_FEEDS: list[tuple[str, str, str | None]] = [
            # (feed_url, theme_key, sector_theme)
            ("https://arxiv.org/rss/cs.AI",
             "arxiv:cs.AI", "ai_infrastructure"),
            ("https://arxiv.org/rss/quant-ph",
             "arxiv:quant-ph", "quantum"),
            ("https://spacenews.com/feed/",
             "spacenews", "space_satellite"),
            ("https://www.nrc.gov/reading-rm/doc-collections/news/news.rss",
             "nrc_news", "energy_nuclear"),
            ("https://www.faa.gov/newsroom/press_releases/media/press_releases.rss",
             "faa_releases", "space_satellite"),
            ("https://www.datacenterknowledge.com/feed",
             "datacenter_knowledge", "ai_infrastructure"),
        ]

        with httpx.Client(timeout=self.timeout_seconds, follow_redirects=True) as client:
            for feed_url, feed_key, theme in SPECIALIZED_FEEDS:
                try:
                    resp = client.get(
                        feed_url,
                        headers={"User-Agent": "mypeice-agent/1.0 (investment research)"},
                    )
                    resp.raise_for_status()
                    parsed = self._research._parse_rss(resp.text, feed_key, cutoff)  # noqa: SLF001
                    batch = parsed[: self.max_per_source]
                    for item in batch:
                        item["primary_ticker"] = None
                        item["collection_source"] = "specialized_rss"
                        item["sector_theme"] = theme
                        item["feed_key"] = feed_key
                    all_items.extend(batch)
                    coverage[f"spec:{feed_key}"] = {
                        "tier": "specialized", "theme": theme,
                        "status": "ok" if batch else "empty",
                        "count": len(batch),
                    }
                except Exception as exc:
                    coverage[f"spec:{feed_key}"] = {
                        "tier": "specialized", "theme": theme or "unknown",
                        "status": f"error:{type(exc).__name__}",
                        "count": 0,
                    }

        return all_items, coverage


# ── Helpers ────────────────────────────────────────────────────────────────────

def _sec_ticker_cik_map(client: httpx.Client) -> dict[str, str]:
    """Return SEC ticker -> zero-padded CIK map, cached per process."""
    global _SEC_TICKER_CIK_CACHE
    if _SEC_TICKER_CIK_CACHE is not None:
        return _SEC_TICKER_CIK_CACHE

    resp = client.get("https://www.sec.gov/files/company_tickers.json")
    resp.raise_for_status()
    _SEC_TICKER_CIK_CACHE = _parse_sec_ticker_cik_map(resp.json())
    return _SEC_TICKER_CIK_CACHE


def _parse_sec_ticker_cik_map(data: Any) -> dict[str, str]:
    if not isinstance(data, dict):
        return {}
    out: dict[str, str] = {}
    for row in data.values():
        if not isinstance(row, dict):
            continue
        ticker = str(row.get("ticker") or "").upper()
        cik = row.get("cik_str")
        if ticker and cik is not None:
            out[ticker] = str(cik).zfill(10)
    return out


def _edgar_items_from_recent(
    *,
    ticker: str,
    cik: str,
    recent: dict[str, Any],
    form_type: str,
    event_type: str,
    source_label: str,
    cutoff: date,
    max_items: int,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    items: list[dict[str, Any]] = []
    warnings = {"missing_filing_date": 0, "stale_filing_date": 0}
    forms = recent.get("form", [])
    filing_dates = recent.get("filingDate", [])
    accession_numbers = recent.get("accessionNumber", [])
    primary_docs = recent.get("primaryDocument", [])
    report_dates = recent.get("reportDate", [])
    filing_items = recent.get("items", [])

    for idx, form in enumerate(forms):
        if form != form_type:
            continue
        filed = _recent_list_value(filing_dates, idx)
        filed_date = _parse_iso_date(filed)
        if filed_date is None:
            warnings["missing_filing_date"] += 1
            continue
        if filed_date < cutoff:
            warnings["stale_filing_date"] += 1
            continue

        accession = _recent_list_value(accession_numbers, idx)
        primary_doc = _recent_list_value(primary_docs, idx)
        report_date = _recent_list_value(report_dates, idx)
        sec_items = _recent_list_value(filing_items, idx)
        url = _sec_archive_url(cik, accession, primary_doc)
        summary_parts = [f"{ticker} filed {form} on {filed}."]
        if form == "8-K" and sec_items:
            summary_parts.append(f"Items: {sec_items}.")
        if report_date:
            summary_parts.append(f"Report date: {report_date}.")

        items.append({
            "title":             f"{ticker} {form} filing",
            "source":            "SEC EDGAR",
            "url":               url,
            "published_at":      f"{filed}T00:00:00+00:00",
            "summary":           " ".join(summary_parts),
            "sentiment":         "neutral",
            "primary_ticker":    ticker.upper(),
            "collection_source": source_label,
            "sector_theme":      None,
            "event_type":        event_type,
            "source_tier":       "official_or_regulatory",
            "filing_date":       filed,
            "report_date":       report_date or None,
            "sec_form":          form,
            "sec_items":         sec_items or None,
            "accession_number":  accession or None,
        })
        if len(items) >= max_items:
            break

    warnings = {key: value for key, value in warnings.items() if value}
    return items, warnings


def _recent_list_value(values: Any, idx: int) -> str:
    if not isinstance(values, list) or idx >= len(values):
        return ""
    value = values[idx]
    return "" if value is None else str(value)


def _parse_iso_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _sec_archive_url(cik: str, accession: str, primary_doc: str) -> str:
    if not accession or not primary_doc:
        return (
            "https://www.sec.gov/cgi-bin/browse-edgar"
            f"?action=getcompany&CIK={cik}&owner=include&count=10"
        )
    cik_int = str(int(cik))
    accession_no_dash = accession.replace("-", "")
    return (
        "https://www.sec.gov/Archives/edgar/data/"
        f"{cik_int}/{accession_no_dash}/{primary_doc}"
    )


def _global_dedupe(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate across all sources by normalised title."""
    import re
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for ev in events:
        key = re.sub(r"\W+", " ", str(ev.get("title", "")).lower()).strip()[:120]
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(ev)
    return out


def _build_coverage_summary(
    coverage: dict[str, dict[str, Any]],
    deduped_events: list[dict[str, Any]],
) -> dict[str, Any]:
    """Aggregate per-source coverage into a summary dict.

    The summary explicitly distinguishes:
      - sources_ok          : fetched and returned ≥1 item
      - sources_empty       : fetched successfully but 0 items (truly no news)
      - sources_failed      : HTTP/network error (source unreachable, not empty)
      - total_events_before_dedupe: raw count before dedup
      - total_events_after_dedupe : final event count
    """
    ok = [k for k, v in coverage.items() if v["status"] == "ok"]
    empty = [k for k, v in coverage.items() if v["status"] == "empty"]
    failed = [k for k, v in coverage.items() if v["status"].startswith("error")]
    warning_sources = [
        {"source": k, "warnings": v["warnings"]}
        for k, v in coverage.items()
        if v.get("warnings")
    ]
    total_raw = sum(v["count"] for v in coverage.values())

    return {
        "sources_ok": len(ok),
        "sources_empty": len(empty),
        "sources_failed": len(failed),
        "total_events_raw": total_raw,
        "total_events_deduped": len(deduped_events),
        "failed_sources": [
            {"source": k, "error": coverage[k]["status"]} for k in failed
        ],
        "warning_sources": warning_sources,
        "empty_sources": empty,
        "per_source": coverage,
    }
