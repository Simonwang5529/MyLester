"""Event-based revalidation of a committee entry authorization at fill time.

The swing packet is frozen and hashed, but the News Catalyst Analyst reads
LIVE news that is deliberately outside `input_hash` (packet.py, BUG-015). So a
verdict reached at 08:00 can be filled by the zone watcher at 15:30 on nothing
but a price touch, having never been re-checked against anything published in
between.

Two obvious fixes were considered and rejected (owner decision 2026-08-08):

- A fixed TTL (1h/2h/3h). The threshold is arbitrary and it mechanically
  reshapes fill rate by time of day — a morning verdict gets a full session,
  an afternoon one gets minutes — which contaminates EX001's execution
  comparison with an artefact of the clock.
- Folding live news into `input_hash`. That breaks the determinism of the
  numeric packet and causes unreplayable committee cache churn.

What this module does instead has no threshold in it. The watermark is the
decision's own instant (`decided_at`); the question asked at the moment price
first reaches the band is "has anything DETERMINISTICALLY material been
published about this ticker since the committee spoke". Not "is it old".

Outcomes, all recorded, none silent:

    AUTHORIZED                       nothing material since the watermark
    CANCELLED_NEW_INFORMATION        a material event landed; no entry today,
                                     the next committee run decides afresh
    NEWS_REVALIDATION_UNAVAILABLE    the check could not be performed; retry,
                                     and DO NOT enter until it succeeds

The committee is never re-run here. Re-judging mid-session would be a second
verdict from a different information set on a packet built from completed
daily bars, which is a different lane, not a safety check.

Classification is a keyword matcher over headlines, not a model: the rule has
to be deterministic and auditable, and a cancelled entry must be explainable
by pointing at a phrase.
# ponytail: keyword families over title+summary. The upgrade path if this
# proves too blunt is the vendor's own event taxonomy (AV `topics`), not an
# LLM — an LLM here would put a model back inside the safety layer.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

AUTHORIZED = "AUTHORIZED"
CANCELLED_NEW_INFORMATION = "CANCELLED_NEW_INFORMATION"
NEWS_REVALIDATION_UNAVAILABLE = "NEWS_REVALIDATION_UNAVAILABLE"

#: Families the owner named as deterministic thesis-invalidating events. Each
#: phrase is matched case-insensitively against title + summary.
MATERIAL_FAMILIES: dict[str, tuple[str, ...]] = {
    "earnings_or_guidance": (
        "earnings", "quarterly results", "q1 results", "q2 results", "q3 results",
        "q4 results", "guidance", "guides", "outlook cut", "outlook raised",
        "profit warning", "preannounce", "pre-announce", "revenue warning",
        "beats estimates", "misses estimates",
    ),
    "major_filing": (
        "8-k", "form 8-k", "10-q", "10-k", "restatement", "restates",
        "material weakness", "going concern", "delays filing", "late filing",
    ),
    "dilution": (
        "offering", "secondary offering", "public offering", "private placement",
        "convertible notes", "at-the-market", "atm program", "dilution",
        "share issuance", "equity raise", "shelf registration",
    ),
    "m_and_a": (
        "acquire", "acquisition", "merger", "to be acquired", "takeover",
        "buyout", "tender offer", "divest", "spin-off", "spinoff",
        "strategic alternatives",
    ),
    "regulatory_or_legal": (
        "sec investigation", "sec charges", "doj", "subpoena", "lawsuit",
        "class action", "antitrust", "fda", "recall", "injunction",
        "settlement", "fine", "probe", "sanction", "delisting",
    ),
    "executive_change": (
        "ceo steps down", "ceo resigns", "ceo departs", "cfo steps down",
        "cfo resigns", "cfo departs", "names new ceo", "names new cfo",
        "appoints ceo", "appoints cfo", "chief executive resign",
        "chief financial officer resign", "management shakeup",
    ),
}


def _instant(value: Any) -> datetime | None:
    """A tz-aware instant from an ISO string or AV's YYYYMMDDTHHMMSS, else None."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.strptime(text[:15], "%Y%m%dT%H%M%S")
        except ValueError:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def classify_headline(title: str, summary: str = "") -> str | None:
    """The material-event family this headline belongs to, or None.

    First match wins; families are ordered by how unambiguously they
    invalidate a 2-10 day swing thesis.
    """
    haystack = f"{title or ''} {summary or ''}".lower()
    for family, phrases in MATERIAL_FAMILIES.items():
        if any(phrase in haystack for phrase in phrases):
            return family
    return None


def material_events(articles: list[dict[str, Any]], *, since: datetime) -> list[dict[str, Any]]:
    """Articles published strictly after `since` that carry a material event.

    Strictly after: an article the committee itself read is the reason it
    decided what it decided, and re-reading it is not new information. An
    article with no usable timestamp is skipped rather than assumed recent —
    the vendor stamps every row, so a missing one is a parse problem, and
    treating it as new would cancel entries on a formatting change.
    """
    out: list[dict[str, Any]] = []
    for article in articles or []:
        published = _instant(article.get("time_published") or article.get("published_at"))
        if published is None or published <= since:
            continue
        family = classify_headline(
            str(article.get("title") or ""), str(article.get("summary") or "")
        )
        if family is None:
            continue
        out.append({
            "family": family,
            "title": str(article.get("title") or "")[:300],
            "source": str(article.get("source") or ""),
            "published_at": published.isoformat(),
            "url": str(article.get("url") or ""),
        })
    return out


def revalidate_entry(
    ticker: str,
    *,
    decided_at: Any,
    fetch_articles: Callable[[str, datetime], list[dict[str, Any]]],
) -> dict[str, Any]:
    """Is this authorization still good at fill time? One fetch, no model.

    `fetch_articles(ticker, since)` returns vendor rows or raises. A raise —
    quota, network, auth — is NOT permission: it becomes
    NEWS_REVALIDATION_UNAVAILABLE and the caller must not enter. An
    unparseable `decided_at` is the same answer for the same reason: with no
    watermark there is no window to check, so nothing can be shown to be
    unchanged.
    """
    since = _instant(decided_at)
    if since is None:
        return {
            "status": NEWS_REVALIDATION_UNAVAILABLE,
            "reason": f"no usable decided_at watermark ({decided_at!r})",
            "events": [],
        }
    try:
        articles = fetch_articles(ticker, since)
    except Exception as exc:  # vendor quota / network / auth
        return {
            "status": NEWS_REVALIDATION_UNAVAILABLE,
            "reason": f"{type(exc).__name__}: {exc}",
            "events": [],
            "watermark": since.isoformat(),
        }
    events = material_events(articles, since=since)
    if events:
        return {
            "status": CANCELLED_NEW_INFORMATION,
            "reason": "; ".join(f"{e['family']}: {e['title']}" for e in events[:3]),
            "events": events,
            "watermark": since.isoformat(),
            "articles_since_watermark": len(articles or []),
        }
    return {
        "status": AUTHORIZED,
        "reason": "",
        "events": [],
        "watermark": since.isoformat(),
        "articles_since_watermark": len(articles or []),
    }


def fetch_av_articles(ticker: str, since: datetime) -> list[dict[str, Any]]:
    """Live NEWS_SENTIMENT rows for one ticker since `since`.

    Reuses the vendored request plumbing, including its hidden-quota guard: an
    Alpha Vantage abuse response is a bare `{}` with no "feed" key, which reads
    as "no news" if passed through. That guard raises, which is what turns a
    throttled account into NEWS_REVALIDATION_UNAVAILABLE instead of a silent
    authorization.
    """
    import json as _json

    from v3.vendor.tradingagents_swing.dataflows.alpha_vantage_common import (
        AlphaVantageRateLimitError,
        _make_api_request,
    )

    payload = _make_api_request("NEWS_SENTIMENT", {
        "tickers": ticker.upper(),
        "time_from": since.astimezone(timezone.utc).strftime("%Y%m%dT%H%M"),
        "sort": "LATEST",
    })
    if isinstance(payload, str):
        payload = _json.loads(payload)
    if not isinstance(payload, dict) or "feed" not in payload:
        raise AlphaVantageRateLimitError(
            "NEWS_SENTIMENT returned a payload without 'feed' — hidden quota signature"
        )
    return [row for row in (payload.get("feed") or []) if isinstance(row, dict)]
