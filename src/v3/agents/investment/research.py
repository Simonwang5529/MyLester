from __future__ import annotations

import html
import json
import os
import re
from pathlib import Path
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote_plus, urlparse
from xml.etree import ElementTree

import httpx

from v3.agents.investment.earnings_analysis import (
    analyze_earnings_signal,
    synthesize_earnings_take_with_llm,
)
from v3.agents.investment.prices import _normalize_ticker


class ResearchService:
    """Collect public stock research from no-key sources first."""

    def __init__(self, timeout_seconds: float = 10.0) -> None:
        self.timeout_seconds = timeout_seconds

    def search_stock_news(
        self,
        ticker: str,
        days: int = 14,
        max_items: int = 12,
    ) -> list[dict[str, Any]]:
        symbol = _normalize_ticker(ticker)
        queries = [
            (
                "google_news",
                f"https://news.google.com/rss/search?q={quote_plus(symbol + ' stock news')}"
                "&hl=en-US&gl=US&ceid=US:en",
            ),
            (
                "yahoo_finance",
                "https://feeds.finance.yahoo.com/rss/2.0/headline?"
                f"s={quote_plus(symbol)}&region=US&lang=en-US",
            ),
        ]
        items = self._collect_rss_items(queries, days=days)
        items.extend(self._load_external_stock_news(symbol, days=days))
        return self._dedupe_items(items, max_items=max_items)

    def _load_external_stock_news(self, ticker: str, *, days: int) -> list[dict[str, Any]]:
        """Load locally captured broker/UI news, such as Schwab news exports.

        This keeps the core pipeline stable even when a broker exposes news only
        through a webpage rather than an official API.
        """
        base_dir = os.getenv("MYPEICE_EXTERNAL_NEWS_DIR")
        if not base_dir:
            return []
        path = Path(base_dir).expanduser() / f"{ticker.upper()}.json"
        if not path.exists():
            return []
        try:
            payload = json.loads(path.read_text())
        except Exception:
            return []
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        items: list[dict[str, Any]] = []
        for raw in payload if isinstance(payload, list) else []:
            published_at = _parse_any_datetime(raw.get("published_at"))
            if published_at is not None and published_at < cutoff:
                continue
            title = _clean_text(str(raw.get("title") or ""))
            if not title:
                continue
            source = _clean_text(str(raw.get("source") or "schwab_news")) or "schwab_news"
            summary = _clean_text(str(raw.get("summary") or ""))
            items.append(
                {
                    "title": title,
                    "source": source,
                    "url": str(raw.get("url") or ""),
                    "published_at": None if published_at is None else published_at.isoformat(),
                    "summary": summary[:500],
                    "source_type": "schwab_news",
                    "sentiment": self._classify_text(f"{title} {summary}"),
                }
            )
        return items

    def search_analyst_recommendations(self, ticker: str, max_items: int = 10) -> dict[str, Any]:
        symbol = _normalize_ticker(ticker)
        targets = self._fetch_yfinance_targets(symbol)
        queries = [
            (
                "google_news_analyst",
                "https://news.google.com/rss/search?q="
                f"{quote_plus(symbol + ' analyst price target rating upgrade downgrade')}"
                "&hl=en-US&gl=US&ceid=US:en",
            )
        ]
        evidence = self._dedupe_items(
            self._collect_rss_items(queries, days=45),
            max_items=max_items,
        )
        return {
            "ticker": symbol,
            "price_targets": targets,
            "evidence": evidence,
            "source_note": (
                "Uses yfinance analyst fields when available plus public news RSS. "
                "Add Brave or SerpAPI keys later for broader search coverage."
            ),
        }

    def search_earnings_materials(
        self,
        ticker: str,
        days: int = 21,
        max_items: int = 12,
    ) -> list[dict[str, Any]]:
        symbol = _normalize_ticker(ticker)
        query = (
            f"{symbol} earnings results guidance revenue EPS margin "
            "conference call transcript investor relations"
        )
        feeds = [
            (
                "google_news_earnings",
                f"https://news.google.com/rss/search?q={quote_plus(query)}"
                "&hl=en-US&gl=US&ceid=US:en",
            ),
            (
                "yahoo_finance",
                "https://feeds.finance.yahoo.com/rss/2.0/headline?"
                f"s={quote_plus(symbol)}&region=US&lang=en-US",
            ),
        ]
        items = self._collect_rss_items(feeds, days=days)
        items.extend(self._load_external_stock_news(symbol, days=days))
        return self._dedupe_items(items, max_items=max_items)

    def build_earnings_intelligence(
        self,
        ticker: str,
        *,
        market_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        symbol = _normalize_ticker(ticker)
        earnings_items = self.search_earnings_materials(symbol)
        analyst = self.search_analyst_recommendations(symbol)
        evidence = self._dedupe_items(earnings_items + analyst["evidence"], max_items=14)
        base_take = analyze_earnings_signal(
            evidence,
            price_targets=analyst.get("price_targets"),
            consensus=_consensus_from_yfinance_targets(analyst.get("price_targets", {})),
        )
        take = synthesize_earnings_take_with_llm(
            ticker=symbol,
            base_take=base_take,
            evidence=evidence,
            market_context=market_context,
        )
        return {
            "ticker": symbol,
            "earnings_take": take,
            "evidence": evidence,
            "analyst_recommendations": analyst,
            "source_note": "Automatically fetched from public RSS/news and analyst fields; LLM synthesis is used when configured.",
        }

    def build_research_brief(self, ticker: str) -> dict[str, Any]:
        symbol = _normalize_ticker(ticker)
        news = self.search_stock_news(symbol)
        analyst = self.search_analyst_recommendations(symbol)
        all_items = news + analyst["evidence"]
        sentiment = self._score_sentiment(all_items)
        earnings_take = analyze_earnings_signal(
            all_items,
            price_targets=analyst.get("price_targets"),
            consensus=_consensus_from_yfinance_targets(analyst.get("price_targets", {})),
        )
        return {
            "agent": "research",
            "ticker": symbol,
            "summary": self._summarize(symbol, sentiment, news, analyst, earnings_take),
            "sentiment": sentiment,
            "earnings_take": earnings_take,
            "news": news,
            "analyst_recommendations": analyst,
            "api_key_status": {
                "brave_search": bool(os.getenv("BRAVE_API_KEY")),
                "serpapi": bool(os.getenv("SERPAPI_KEY")),
            },
        }

    def _fetch_yfinance_targets(self, ticker: str) -> dict[str, Any]:
        _apt_map = {
            "mean": "targetMeanPrice",
            "median": "targetMedianPrice",
            "low": "targetLowPrice",
            "high": "targetHighPrice",
        }
        try:
            import yfinance as yf  # type: ignore[import-untyped]

            stock = yf.Ticker(ticker)
            apt = getattr(stock, "analyst_price_targets", None)
            if isinstance(apt, dict) and apt:
                normalized = {_apt_map[k]: _safe_float(v) for k, v in apt.items() if k in _apt_map}
                if normalized.get("targetMeanPrice") is not None:
                    normalized["target_source"] = "yfinance_analyst_price_targets"
                    return normalized
            info = getattr(stock, "info", {}) or {}
            keys = ("targetLowPrice", "targetMeanPrice", "targetMedianPrice", "targetHighPrice")
            result = {key: _safe_float(info.get(key)) for key in keys if info.get(key) is not None}
            if result:
                result["target_source"] = "yfinance_info_fallback"
            return result
        except Exception as exc:
            return {"warning": f"Could not load yfinance analyst targets: {exc}"}

    def _collect_rss_items(self, feeds: list[tuple[str, str]], days: int) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        with httpx.Client(timeout=self.timeout_seconds, follow_redirects=True) as client:
            for source_type, url in feeds:
                try:
                    response = client.get(url)
                    response.raise_for_status()
                    items.extend(self._parse_rss(response.text, source_type, cutoff))
                except Exception as exc:
                    items.append(
                        {
                            "title": f"{source_type} unavailable",
                            "source": source_type,
                            "url": url,
                            "published_at": None,
                            "summary": str(exc),
                            "source_type": source_type,
                            "sentiment": "neutral",
                        }
                    )
        return items

    def _parse_rss(
        self,
        xml_text: str,
        source_type: str,
        cutoff: datetime,
    ) -> list[dict[str, Any]]:
        root = ElementTree.fromstring(xml_text)
        items: list[dict[str, Any]] = []
        for item in root.findall(".//item"):
            title = _clean_text(item.findtext("title"))
            link = item.findtext("link") or ""
            published_at = _parse_rss_date(item.findtext("pubDate"))
            if published_at is not None and published_at < cutoff:
                continue
            summary = _clean_text(item.findtext("description"))
            source = item.findtext("source") or _domain(link) or source_type
            items.append(
                {
                    "title": title,
                    "source": source,
                    "url": link,
                    "published_at": None if published_at is None else published_at.isoformat(),
                    "summary": summary[:500],
                    "source_type": source_type,
                    "sentiment": self._classify_text(f"{title} {summary}"),
                }
            )
        return items

    @staticmethod
    def _dedupe_items(items: list[dict[str, Any]], max_items: int) -> list[dict[str, Any]]:
        seen: set[str] = set()
        deduped: list[dict[str, Any]] = []
        for item in items:
            key = re.sub(r"\W+", " ", str(item.get("title", "")).lower()).strip()
            if not key or key in seen:
                continue
            seen.add(key)
            deduped.append(item)
            if len(deduped) >= max_items:
                break
        return deduped

    def _score_sentiment(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        counts = {"bullish": 0, "bearish": 0, "neutral": 0}
        for item in items:
            counts[item.get("sentiment", "neutral")] += 1
        net_score = counts["bullish"] - counts["bearish"]
        if net_score >= 2:
            label = "bullish"
        elif net_score <= -2:
            label = "bearish"
        else:
            label = "mixed"
        return {"label": label, "counts": counts, "net_score": net_score}

    @staticmethod
    def _classify_text(text: str) -> str:
        lowered = text.lower()
        bullish = ("upgrade", "beat", "surge", "rally", "bull", "raises", "buy", "outperform")
        bearish = (
            "downgrade",
            "miss",
            "fall",
            "drop",
            "bear",
            "cuts",
            "sell",
            "underperform",
            "fail",
            "fails",
            "failed",
        )
        clean = _strip_negated_keywords(lowered, bullish + bearish)
        bull_score = sum(1 for word in bullish if re.search(rf"\b{re.escape(word)}\w*\b", clean))
        bear_score = sum(1 for word in bearish if re.search(rf"\b{re.escape(word)}\w*\b", clean))
        if bull_score > bear_score:
            return "bullish"
        if bear_score > bull_score:
            return "bearish"
        return "neutral"

    @staticmethod
    def _summarize(
        ticker: str,
        sentiment: dict[str, Any],
        news: list[dict[str, Any]],
        analyst: dict[str, Any],
        earnings_take: dict[str, Any],
    ) -> str:
        target = analyst.get("price_targets", {}).get("targetMeanPrice")
        target_text = f" Mean target from yfinance fields: ${target:.2f}." if target else ""
        earnings_text = ""
        if earnings_take.get("coverage_level") != "limited":
            earnings_text = (
                f" Earnings view is {earnings_take.get('net_assessment', 'unclear')}. "
                f"{earnings_take.get('market_lens', '')}"
            )
        return (
            f"{ticker} research brief: public-source signal is {sentiment['label']} "
            f"from {len(news)} recent news items and {len(analyst.get('evidence', []))} "
            f"analyst-related items.{target_text}{earnings_text}"
        )


def _safe_float(value: Any) -> float | None:
    try:
        return None if value is None else round(float(value), 4)
    except (TypeError, ValueError):
        return None


def _consensus_from_yfinance_targets(targets: dict[str, Any]) -> dict[str, Any]:
    # yfinance target fields are price expectations, not earnings consensus.
    # Keep the hook explicit so future EPS/revenue consensus data can plug in cleanly.
    return {}


def _clean_text(value: str | None) -> str:
    text = html.unescape(value or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _strip_negated_keywords(text: str, keywords: tuple[str, ...]) -> str:
    clean = text
    negators = r"(?:no|not|never|without|fail\w*|lack\w*|below)"
    for keyword in keywords:
        clean = re.sub(
            rf"\b{negators}\s+(?:\w+\s+){{0,3}}{re.escape(keyword)}\w*\b",
            " ",
            clean,
        )
    return clean


def _parse_rss_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _parse_any_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return _parse_rss_date(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _domain(url: str) -> str | None:
    host = urlparse(url).netloc
    return host.removeprefix("www.") if host else None
