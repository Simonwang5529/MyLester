"""News as thesis evidence, never as an admission reason.

In the event lane news volume is a trigger: an unusual cluster of coverage is
itself the signal. Carrying that across would be a mistake, because heavy
coverage mostly tracks size, crowding and media attention — all of which argue
that less is left unpriced, not more. A long-horizon candidate is admitted on
fundamentals and estimates; news only moves the confidence in a thesis that
already exists.

So this module deliberately cannot promote anything. It classifies an article
against a held thesis and returns a confidence delta and, at most, a review
trigger. `can_admit` is a constant False, asserted by a test, because the
temptation to relax it later is exactly what the separation exists to prevent.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CONFIRMING = "thesis_confirming"
WEAKENING = "thesis_weakening"
INVALIDATING = "thesis_invalidating"
ALREADY_PRICED = "already_priced"
NOISE = "noise"
UNKNOWN = "unknown"

CLASSES = (CONFIRMING, WEAKENING, INVALIDATING, ALREADY_PRICED, NOISE, UNKNOWN)

# News can never admit a company to the lane, only adjust one already there.
can_admit = False

# Confidence moves are small and asymmetric: a confirming headline is weak
# evidence because companies publicise good news, while a guidance cut is
# strong because they do not volunteer bad news.
DELTA = {
    CONFIRMING: 0.05,
    WEAKENING: -0.15,
    INVALIDATING: -0.50,
    ALREADY_PRICED: 0.0,
    NOISE: 0.0,
    UNKNOWN: 0.0,
}

_INVALIDATING = re.compile(
    r"(going concern|restat(e|ement)|accounting (probe|investigation|irregular)"
    r"|delist|bankrupt|chapter 11|ceo (resign|steps down|ousted)|cfo (resign|steps down)"
    r"|sec (probe|investigation|subpoena)|withdraw(s|n)? guidance)",
    re.I,
)
_WEAKENING = re.compile(
    r"(cuts? (guidance|outlook|forecast)|lower(s|ed)? (guidance|outlook|target)"
    r"|miss(es|ed)? (estimates|expectations)|downgrade|margin (pressure|compression)"
    r"|order (cancellation|delay)|loses? (a )?(major |key )?(customer|contract)"
    r"|layoff|recall|warns?)",
    re.I,
)
_CONFIRMING = re.compile(
    r"(raise[sd]? (guidance|outlook|forecast)|beat(s|ing)? (estimates|expectations)"
    r"|upgrade|record (revenue|backlog|bookings)|wins? (a )?(major |large )?(contract|order)"
    r"|expands? (margin|capacity)|new (design win|customer))",
    re.I,
)


@dataclass
class ThesisUpdate:
    ticker: str
    classification: str
    confidence_delta: float
    review_trigger: str | None = None
    matched: list[str] = field(default_factory=list)
    can_admit: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ticker": self.ticker,
            "classification": self.classification,
            "confidence_delta": self.confidence_delta,
            "review_trigger": self.review_trigger,
            "matched": self.matched,
            "can_admit": self.can_admit,
        }


def classify(
    ticker: str,
    headline: str,
    *,
    day_move_excess: float | None = None,
    has_thesis: bool = True,
) -> ThesisUpdate:
    """Classify one headline against an existing thesis.

    `day_move_excess` is the same day's sector-adjusted move. A weakening
    headline the market has already absorbed is priced, not new — which is the
    distinction that keeps the lane from reacting twice to one event.
    """
    if not has_thesis:
        # nothing to update, and news may not create a candidate
        return ThesisUpdate(ticker, NOISE, 0.0, matched=[])

    text = str(headline or "")
    if _INVALIDATING.search(text):
        return ThesisUpdate(
            ticker, INVALIDATING, DELTA[INVALIDATING],
            review_trigger="immediate thesis review",
            matched=[m.group(0) for m in _INVALIDATING.finditer(text)],
        )
    if _WEAKENING.search(text):
        matched = [m.group(0) for m in _WEAKENING.finditer(text)]
        if day_move_excess is not None and day_move_excess <= -0.05:
            return ThesisUpdate(ticker, ALREADY_PRICED, DELTA[ALREADY_PRICED],
                                review_trigger="next scheduled review", matched=matched)
        return ThesisUpdate(ticker, WEAKENING, DELTA[WEAKENING],
                            review_trigger="thesis review", matched=matched)
    if _CONFIRMING.search(text):
        matched = [m.group(0) for m in _CONFIRMING.finditer(text)]
        if day_move_excess is not None and day_move_excess >= 0.05:
            return ThesisUpdate(ticker, ALREADY_PRICED, DELTA[ALREADY_PRICED], matched=matched)
        return ThesisUpdate(ticker, CONFIRMING, DELTA[CONFIRMING], matched=matched)
    return ThesisUpdate(ticker, UNKNOWN, DELTA[UNKNOWN])


def apply_updates(
    ticker: str, headlines: list[str], *, day_move_excess: float | None = None
) -> dict[str, Any]:
    """Fold a day's coverage into one adjustment.

    Volume is reported but never summed into the delta: ten confirming
    headlines about one event are one event, and treating them as ten would
    make crowded names look better than quiet ones for no reason connected to
    the business.
    """
    updates = [classify(ticker, h, day_move_excess=day_move_excess) for h in headlines]
    worst = min(
        (u for u in updates), key=lambda u: u.confidence_delta, default=None
    )
    best = max((u for u in updates), key=lambda u: u.confidence_delta, default=None)
    # a single invalidating item outweighs any amount of good news
    dominant = worst if worst and worst.confidence_delta < 0 else best
    return {
        "ticker": ticker,
        "article_count": len(headlines),
        "classification": dominant.classification if dominant else NOISE,
        "confidence_delta": dominant.confidence_delta if dominant else 0.0,
        "review_trigger": dominant.review_trigger if dominant else None,
        "counts": {
            name: sum(1 for u in updates if u.classification == name) for name in CLASSES
        },
        "can_admit": False,
    }


CACHE_GLOB = "news_{as_of}_{ticker}.json"


def read_headlines(cache_dir: Path, ticker: str, as_of: str) -> list[str]:
    """Headlines Alpha Vantage returned for one name on one day.

    A payload with no `feed` is an error response, not a quiet day. Alpha
    Vantage errors are valid JSON, so for months the cache held nothing but
    "Invalid inputs" and every consumer would have read it as no news.
    """
    path = Path(cache_dir) / CACHE_GLOB.format(as_of=as_of, ticker=str(ticker).upper())
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return []
    feed = payload.get("feed")
    if not isinstance(feed, list):
        return []
    return [str(item.get("title") or "") for item in feed if isinstance(item, dict)]


def signal_for(
    cache_dir: Path, ticker: str, as_of: str, *, day_move_excess: float | None = None
) -> str | None:
    """The classification the review gate should see, or None for no coverage.

    Only the two adverse classes reach the gate. Confirming news does not buy a
    committee seat: companies publicise good news, and a seat spent on it learns
    nothing the thesis did not already assume.
    """
    headlines = read_headlines(cache_dir, ticker, as_of)
    if not headlines:
        return None
    verdict = apply_updates(ticker, headlines, day_move_excess=day_move_excess)
    classification = verdict.get("classification")
    return classification if classification in (WEAKENING, INVALIDATING) else None
