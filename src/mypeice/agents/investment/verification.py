from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse


class VerificationService:
    """Cross-check market evidence before it can drive trading actions."""

    def verify_claim(
        self,
        claim: str,
        sources: list[dict[str, Any]],
        ticker: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        checked_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        normalized = [self._normalize_source(source, checked_at) for source in sources]
        unique_sources = self._dedupe_sources(normalized)
        independent_count = len({source["independent_key"] for source in unique_sources})
        fresh_count = sum(1 for source in unique_sources if source["freshness"] == "fresh")
        stale_count = sum(1 for source in unique_sources if source["freshness"] == "stale")
        unknown_date_count = sum(
            1 for source in unique_sources if source["freshness"] == "unknown"
        )
        avg_quality = _average([float(source["quality_score"]) for source in unique_sources])
        conflict = self._detect_conflict(unique_sources)
        status, confidence = self._classify(
            unique_count=len(unique_sources),
            independent_count=independent_count,
            fresh_count=fresh_count,
            avg_quality=avg_quality,
            conflict=conflict,
        )
        allowed, blocked = self._actions_for(confidence, conflict)
        return {
            "agent": "verification",
            "claim": claim.strip(),
            "ticker": ticker.upper() if ticker else None,
            "checked_at": checked_at.isoformat(),
            "verification_status": status,
            "confidence": confidence,
            "source_quality_score": round(avg_quality, 2),
            "independent_source_count": independent_count,
            "source_count": len(unique_sources),
            "fresh_source_count": fresh_count,
            "stale_source_count": stale_count,
            "unknown_date_source_count": unknown_date_count,
            "supporting_sources": [
                self._public_source_summary(source) for source in unique_sources
            ],
            "conflicts": conflict["details"],
            "allowed_actions": allowed,
            "blocked_actions": blocked,
            "notes": self._notes(
                unique_sources=unique_sources,
                independent_count=independent_count,
                fresh_count=fresh_count,
                stale_count=stale_count,
                unknown_date_count=unknown_date_count,
                conflict=conflict,
            ),
        }

    def verify_coverage(
        self,
        ticker: str,
        collected_events: list[dict[str, Any]],
        coverage_report: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Return a structured coverage verdict for one ticker.

        Explicitly distinguishes four states so the agent never just says
        "no news" without knowing *why*:

          truly_no_news       — sources reachable, returned results, but none
                                matched the ticker (clean quiet day)
          source_failure      — at least one feed for this ticker errored out;
                                absence of news may be an artifact of the failure
          insufficient_evidence — found events but quality/count too low to act
          conflicting_signals — bullish and bearish signals both present

        Args:
            ticker: The ticker being checked.
            collected_events: All events from EventCollector.collect_all() that
                have primary_ticker == ticker or ticker in affected_tickers.
            coverage_report: The EventCollector.coverage_report dict. Used to
                determine whether source failures explain missing results.
        """
        ticker = ticker.upper()
        report = coverage_report or {}
        per_source = report.get("per_source", {})

        # Did the ticker-specific feed fail?
        ticker_key = f"ticker:{ticker}"
        ticker_entry = per_source.get(ticker_key, {})
        feed_failed = ticker_entry.get("status", "").startswith("error")
        feed_empty = ticker_entry.get("status") == "empty"

        # Events that directly mention or affect this ticker
        relevant = [
            ev for ev in collected_events
            if ev.get("primary_ticker") == ticker
            or ticker in (ev.get("affected_tickers") or [])
        ]

        if not relevant:
            if feed_failed:
                verdict = "source_failure"
                explanation = (
                    f"RSS feed for {ticker} returned an error "
                    f"({ticker_entry.get('status')}). "
                    "Absence of news may be a collection artifact, not a quiet day."
                )
            elif feed_empty:
                verdict = "truly_no_news"
                explanation = (
                    f"Feed for {ticker} was reachable and returned no items. "
                    "Likely a genuinely quiet day."
                )
            else:
                verdict = "truly_no_news"
                explanation = (
                    f"No events collected for {ticker}. "
                    "Feed status unknown — treat as tentatively quiet."
                )
        else:
            bullish = [e for e in relevant if e.get("direction") == "bullish"]
            bearish = [e for e in relevant if e.get("direction") == "bearish"]
            high_quality = [
                e for e in relevant
                if e.get("confidence") in ("high", "medium")
            ]

            if bullish and bearish:
                verdict = "conflicting_signals"
                explanation = (
                    f"Found {len(bullish)} bullish and {len(bearish)} bearish events "
                    f"for {ticker}. Do not treat as a clean directional signal."
                )
            elif not high_quality:
                verdict = "insufficient_evidence"
                explanation = (
                    f"Found {len(relevant)} event(s) for {ticker} but all are "
                    "low-confidence. Not enough to drive a trading action."
                )
            else:
                verdict = "sufficient"
                explanation = (
                    f"Found {len(high_quality)} medium/high-confidence event(s) for {ticker}."
                )

        # Count failed theme feeds that could affect this ticker
        failed_theme_feeds = [
            v for k, v in per_source.items()
            if k.startswith("theme:") and v["status"].startswith("error")
        ]

        return {
            "ticker": ticker,
            "verdict": verdict,
            "explanation": explanation,
            "event_count": len(relevant),
            "bullish_count": sum(1 for e in relevant if e.get("direction") == "bullish"),
            "bearish_count": sum(1 for e in relevant if e.get("direction") == "bearish"),
            "high_confidence_count": sum(
                1 for e in relevant if e.get("confidence") in ("high", "medium")
            ),
            "ticker_feed_status": ticker_entry.get("status", "unknown"),
            "failed_theme_feeds": len(failed_theme_feeds),
            "action_permitted": verdict in ("sufficient", "conflicting_signals"),
        }

    def verify_research_brief(self, brief: dict[str, Any]) -> dict[str, Any]:
        ticker = str(brief.get("ticker") or "").upper() or None
        claim = str(brief.get("summary") or f"Research signal for {ticker or 'ticker'}")
        analyst = brief.get("analyst_recommendations", {})
        evidence: list[dict[str, Any]] = []
        evidence.extend(brief.get("news", []) or [])
        if isinstance(analyst, dict):
            evidence.extend(analyst.get("evidence", []) or [])
        return self.verify_claim(claim=claim, sources=evidence, ticker=ticker)

    def _normalize_source(
        self,
        source: dict[str, Any],
        checked_at: datetime,
    ) -> dict[str, Any]:
        title = str(source.get("title") or "").strip()
        source_name = str(source.get("source") or "").strip()
        url = str(source.get("url") or "").strip()
        domain = _domain(url)
        tier, quality_score, quality_label = self._quality(source_name, domain, url)
        published_at = _parse_datetime(source.get("published_at"))
        source_type = str(source.get("source_type") or "").lower()
        stale_after = timedelta(days=45 if "analyst" in source_type else 7)
        freshness = "unknown"
        age_days = None
        if published_at is not None:
            age_days = max((checked_at - published_at).days, 0)
            freshness = "stale" if checked_at - published_at > stale_after else "fresh"
        return {
            "title": title,
            "source": source_name or domain or "unknown",
            "url": url,
            "domain": domain,
            "published_at": None if published_at is None else published_at.isoformat(),
            "age_days": age_days,
            "freshness": freshness,
            "sentiment": str(source.get("sentiment") or "neutral").lower(),
            "summary": str(source.get("summary") or "").strip(),
            "source_type": source_type,
            "quality_tier": tier,
            "quality_label": quality_label,
            "quality_score": quality_score,
            "independent_key": _independent_key(source_name, domain),
            "dedupe_key": _dedupe_key(title, url, source_name, domain),
        }

    @staticmethod
    def _dedupe_sources(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen: set[str] = set()
        unique: list[dict[str, Any]] = []
        for source in sources:
            key = str(source["dedupe_key"])
            if key in seen:
                continue
            seen.add(key)
            unique.append(source)
        return unique

    @staticmethod
    def _quality(source_name: str, domain: str, url: str) -> tuple[int, float, str]:
        haystack = f"{source_name} {domain} {url}".lower()
        tier1 = (
            "sec.gov",
            "investor.",
            "ir.",
            "nasdaq.com",
            "nyse.com",
            "federalreserve.gov",
            "bls.gov",
            "finra.org",
        )
        tier2 = (
            "reuters",
            "ap news",
            "bloomberg",
            "wsj",
            "cnbc",
            "marketwatch",
            "barron",
            "financial times",
            "ft.com",
        )
        tier3 = (
            "yahoo",
            "google news",
            "seeking alpha",
            "motley fool",
            "tipranks",
            "marketbeat",
            "stock titan",
            "gurufocus",
        )
        if any(token in haystack for token in tier1):
            return 1, 1.0, "official_or_regulatory"
        if any(token in haystack for token in tier2):
            return 2, 0.8, "major_financial_press"
        if any(token in haystack for token in tier3):
            return 3, 0.55, "aggregator_or_secondary"
        return 4, 0.3, "unknown_or_low_context"

    @staticmethod
    def _detect_conflict(sources: list[dict[str, Any]]) -> dict[str, Any]:
        bullish = [source for source in sources if source["sentiment"] == "bullish"]
        bearish = [source for source in sources if source["sentiment"] == "bearish"]
        if not bullish or not bearish:
            return {"has_conflict": False, "details": []}
        return {
            "has_conflict": True,
            "details": [
                {
                    "type": "sentiment_conflict",
                    "bullish_sources": [source["source"] for source in bullish[:3]],
                    "bearish_sources": [source["source"] for source in bearish[:3]],
                    "message": (
                        "Bullish and bearish sources both exist; "
                        "do not treat this as a clean signal."
                    ),
                }
            ],
        }

    @staticmethod
    def _classify(
        unique_count: int,
        independent_count: int,
        fresh_count: int,
        avg_quality: float,
        conflict: dict[str, Any],
    ) -> tuple[str, str]:
        if unique_count == 0:
            return "unverified", "low"
        if conflict["has_conflict"]:
            if independent_count >= 2 and fresh_count >= 1 and avg_quality >= 0.55:
                return "mixed", "medium"
            return "mixed", "low"
        if independent_count >= 2 and fresh_count >= 2 and avg_quality >= 0.65:
            return "confirmed", "high"
        if independent_count >= 1 and fresh_count >= 1 and avg_quality >= 0.45:
            return "weak", "medium"
        return "weak", "low"

    @staticmethod
    def _actions_for(confidence: str, conflict: dict[str, Any]) -> tuple[list[str], list[str]]:
        allowed = ["watch", "set_alert"]
        blocked = ["auto_trade"]
        if confidence == "high" and not conflict["has_conflict"]:
            allowed.extend(["consider_buy_if_underweight", "consider_trim_if_overweight"])
            return allowed, blocked
        blocked.extend(["buy", "sell"])
        if conflict["has_conflict"]:
            blocked.append("increase_position_based_on_this_signal")
        return allowed, blocked

    @staticmethod
    def _public_source_summary(source: dict[str, Any]) -> dict[str, Any]:
        return {
            "title": source["title"],
            "source": source["source"],
            "url": source["url"],
            "published_at": source["published_at"],
            "freshness": source["freshness"],
            "quality_tier": source["quality_tier"],
            "quality_label": source["quality_label"],
            "sentiment": source["sentiment"],
        }

    @staticmethod
    def _notes(
        unique_sources: list[dict[str, Any]],
        independent_count: int,
        fresh_count: int,
        stale_count: int,
        unknown_date_count: int,
        conflict: dict[str, Any],
    ) -> list[str]:
        notes: list[str] = []
        if not unique_sources:
            notes.append("No usable evidence was supplied.")
        if independent_count < 2:
            notes.append("Evidence is not independently confirmed by at least two sources.")
        if fresh_count == 0 and unique_sources:
            notes.append("No fresh evidence was found.")
        if stale_count:
            notes.append(f"{stale_count} source(s) are stale for this signal type.")
        if unknown_date_count:
            notes.append(f"{unknown_date_count} source(s) have no publication date.")
        if conflict["has_conflict"]:
            notes.append("Conflicting evidence found; block buy/sell decisions from this signal.")
        return notes


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _domain(url: str) -> str:
    if not url:
        return ""
    parsed = urlparse(url)
    return parsed.netloc.lower().removeprefix("www.")


def _independent_key(source_name: str, domain: str) -> str:
    key = source_name.strip().lower() or domain.strip().lower() or "unknown"
    key = re.sub(r"\b(inc|llc|ltd|corp|corporation|news)\b", "", key)
    key = re.sub(r"[^a-z0-9.]+", " ", key)
    return re.sub(r"\s+", " ", key).strip() or "unknown"


def _dedupe_key(title: str, url: str, source_name: str, domain: str) -> str:
    if url:
        return f"url:{url.lower()}"
    normalized_title = re.sub(r"\W+", " ", title.lower()).strip()
    return f"title:{normalized_title}|source:{_independent_key(source_name, domain)}"


def _average(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0
