"""What price this lane is willing to open at.

The book used to fill an opening at the next session's close, computed by a run
that happens after that close. As accounting that is sound — one bar for
everyone, no look-ahead. As a trading system it reports a fill nobody could
have taken.

So an opening carries a price zone, computed once at queue time and stored on
the order, and an intraday poller fills it only from a live quote inside that
zone.

How much discount to demand is decided by valuation and nothing else. The
committee does not get a vote: `parse_committee_fields` can only return the four
sections the installed PM prompt emits, so an `entry_urgency` field would have
silently defaulted — the same wall `falsifier` and `confidence` already hit.
Deriving from valuation is also the safer half of the trade. A model-stated
intent capped by valuation would have constrained only greed, which costs
nothing when it fails to fill, while leaving `AT_MARKET` available in every
band including EXTREME — the one case that costs real money.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import erf, sqrt
from statistics import fmean, stdev

AT_MARKET = "AT_MARKET"
MODEST = "MODEST"
DEEP = "DEEP"

# The cheaper a name already is, the less discount it may demand. A DEEP demand
# on an EXTREME name that never fills is the right answer, not a malfunction:
# not owning a 95th-percentile valuation is the outcome.
#
# UNKNOWN is a hot path, not a defensive default. REQUIRED_FOR_OPENING makes a
# missing peer percentile fatal for INITIATE, but `next_state` short-circuits on
# is_held before the gate branch and `map_action` turns a Buy on a held name
# into ADD with no gate check — so a held name that loses its forward P/E lands
# here. MODEST because with no reasonableness check, neither the deepest
# discount (may never fill) nor forced market entry (buys at an unassessed
# price) is defensible.
DEMAND_BY_VALUATION = {
    "CHEAP": AT_MARKET,
    "FAIR": AT_MARKET,
    "FULL": MODEST,
    "EXTREME": DEEP,
    "UNKNOWN": MODEST,
}

# Zone edges in multiples of sigma, relative to the decision bar's close. None
# is an open side.
#
# AT_MARKET keeps a ceiling rather than being unconditional: a thesis priced off
# C should not execute far above C because the name gapped. It is not imported
# from the swing lane's no-chase rule, whose record is 0 for 4 — every
# interception it made was a false positive on a pullback plan.
#
# Reachability, by first passage rather than by comparing an edge to a
# five-session stdev: P(min <= -a*sigma within 5 sessions) = 2*Phi(-a/sqrt(5)),
# so MODEST's near edge at 0.5 sigma touches ~82% of the time, 2.0 sigma ~37%,
# and 5.0 sigma ~2.5%. Sigma-scaling makes those name-independent, which is the
# real argument for the design. Intraday polling raises all three.
ZONE_SIGMA = {
    AT_MARKET: (None, +1.0),
    MODEST: (-2.0, -0.5),
    DEEP: (-5.0, -2.0),
}

SIGMA_LOOKBACK = 20

# A percent sanity cap, expressed as a ceiling on the sigma used for geometry.
# At MU's real 5.8% daily sigma, DEEP would span -11.6% to -29% of the close:
# that is not a valuation discount, it is a different company, and nothing
# re-reads the evidence between queueing and filling. Capping sigma keeps the
# band proportions and bounds the deepest edge at 5 x 3% = 15%.
MAX_ZONE_SIGMA = 0.03


@dataclass(frozen=True)
class EntryZone:
    """The price band an opening may fill in, and why it is that band.

    `low is None` is an open floor (AT_MARKET). Stored on the pending order
    rather than recomputed: the band is defined against the decision bar's
    close, so a poller recomputing sigma each pass would move the zone under a
    live order and the five-day clock would measure nothing stable.
    """

    demand: str
    valuation_state: str
    low: float | None
    high: float
    sigma: float
    sigma_capped: bool
    # The decision bar's close. Kept so the fill can ask *how* price got here,
    # not only where it is: a zone reached by a slow slide is the pullback this
    # lane wants, and one reached by an overnight gap is news the committee
    # never saw.
    close: float | None = None

    def contains(self, price: float) -> bool:
        if price <= 0:
            return False
        if price > self.high:
            return False
        return self.low is None or price >= self.low

    def distance_to(self, price: float) -> float:
        """How far price is from the nearest edge; 0 when inside."""
        if self.contains(price):
            return 0.0
        if price > self.high:
            return price - self.high
        return (self.low or 0.0) - price

    def to_dict(self) -> dict[str, object]:
        return {
            "demand": self.demand,
            "valuation_state": self.valuation_state,
            "entry_low": self.low,
            "entry_high": self.high,
            "sigma": self.sigma,
            "sigma_capped": self.sigma_capped,
            "close": self.close,
        }


def daily_return_sigma(closes: dict[str, float], *, lookback: int = SIGMA_LOOKBACK) -> float | None:
    """Stdev of daily returns over the trailing `lookback` sessions.

    None when there is not enough history to measure — the caller must not
    invent a zone from a sigma it does not have.
    """
    series = [closes[day] for day in sorted(closes)][-(lookback + 1):]
    if len(series) < 3:
        return None
    rets = [
        (b / a) - 1.0
        for a, b in zip(series, series[1:], strict=False)
        if a and a > 0 and b and b > 0
    ]
    if len(rets) < 2:
        return None
    sigma = stdev(rets)
    # A dead-flat window would produce a zero-width zone that only an exact
    # tick can fill; fall back to the mean absolute move.
    return sigma if sigma > 0 else (fmean(abs(r) for r in rets) or None)


def build_entry_zone(
    *,
    close: float,
    valuation_state: str,
    sigma: float,
    max_zone_sigma: float = MAX_ZONE_SIGMA,
) -> EntryZone:
    demand = DEMAND_BY_VALUATION.get(str(valuation_state).upper(), MODEST)
    capped = sigma > max_zone_sigma
    effective = min(sigma, max_zone_sigma)
    low_mult, high_mult = ZONE_SIGMA[demand]
    return EntryZone(
        demand=demand,
        valuation_state=str(valuation_state).upper(),
        low=None if low_mult is None else close * (1.0 + low_mult * effective),
        high=close * (1.0 + high_mult * effective),
        sigma=effective,
        sigma_capped=capped,
        close=close,
    )


# An order whose zone price can no longer plausibly reach in the life it has
# left is not patience, it is a slot nobody can use. Below this touch
# probability the order is cancelled and the name goes back to being re-decided
# with a zone built off a current close.
MIN_TOUCH_PROBABILITY = 0.20


def touch_probability(zone: EntryZone, price: float, sessions_left: int) -> float:
    """Chance price reaches the zone within `sessions_left` sessions.

    First passage for a driftless walk: P(min <= -a*sigma) = 2*Phi(-a/sqrt(n)).
    Comparing a zone edge to an n-session standard deviation answers nothing —
    it is the probability of *touching* that decides whether an order is alive.

    Tightens on its own as the clock runs down, which is the point: a zone 2
    sigma away is a fair bet with five sessions left and a dead one with one.
    """
    if sessions_left <= 0 or price <= 0 or zone.sigma <= 0:
        return 0.0
    if zone.contains(price):
        return 1.0
    gap = zone.distance_to(price) / (zone.sigma * price)
    return 2.0 * (0.5 * (1.0 + erf(-gap / sqrt(2.0 * sessions_left))))


def _opt_float(value: object) -> float | None:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


# A one-session move this large is not drift. Normalising by sqrt(sessions) is
# what separates the two: a 2.5-sigma gap in a night scores 2.5, while the same
# 2.5 sigma accumulated over a week scores 1.1.
NEWS_MOVE_SIGMA = 2.0


def moved_like_news(zone: EntryZone, price: float, sessions_elapsed: int) -> bool:
    """Did price reach this zone by repricing rather than by drifting?

    The zone means "the same company, cheaper". An overnight gap into it means
    "a different company, repriced" — and the committee approved a thesis against
    the close this zone was built from, without the news that moved it. Filling
    anyway buys the falling knife and books it as a discount, which is the
    counterparty this repo's own forced-seller work found to be losing.

    Unknown close or zero sessions reads as False: this refuses fills, so it must
    not refuse them on absent evidence.
    """
    if zone.close is None or zone.close <= 0 or zone.sigma <= 0 or price <= 0:
        return False
    sessions = max(int(sessions_elapsed), 1)
    move = abs(price / zone.close - 1.0) / zone.sigma
    return (move / sqrt(sessions)) > NEWS_MOVE_SIGMA


def zone_from_dict(payload: dict[str, object]) -> EntryZone | None:
    """Rebuild a stored zone, or None when the order predates zones.

    Read with `.get` throughout on purpose: `load_book` turns any row-level
    KeyError into a fresh 10,000-cash book, so a strict read here would let one
    legacy pending row silently zero the entire book on the next write.
    """
    high = payload.get("entry_high")
    if high is None:
        return None
    try:
        low = payload.get("entry_low")
        return EntryZone(
            demand=str(payload.get("demand") or MODEST),
            valuation_state=str(payload.get("valuation_state") or "UNKNOWN"),
            low=None if low is None else float(low),
            high=float(high),
            sigma=float(payload.get("sigma") or 0.0),
            sigma_capped=bool(payload.get("sigma_capped")),
            close=_opt_float(payload.get("close")),
        )
    except (TypeError, ValueError):
        return None
