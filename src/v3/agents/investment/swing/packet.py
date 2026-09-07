"""CandidatePacket: every number the swing committee is given, frozen.

The packet is the whole point of the design. Every number in it is computed by
deterministic code from the AV point-in-time cache; the committee reads it and
may argue about what it means, but has no tool with which to change it and no
schema field in which to restate it. That is why the analyst output schemas in
`committee.py` contain enums and prose and not one float — "the LLM cannot
overwrite numeric fields" is enforced by there being nowhere to write them,
not by a validator that hopes to catch it afterwards.

**The packet is not the committee's only input.** The News Catalyst Analyst
keeps a live `get_news` tool (`graph/trading_graph.py::_create_tool_nodes`,
where the other four analysts have none), and it is deliberately *not* bounded
by `as_of_timestamp`: its prompt is told to treat the trading date as "now", it
routes to the vendored `news_data` vendor, and it fetches at decision time.

That is a chosen trade, not an oversight (BUG-015, resolved 2026-08-01 in favour
of keeping it live). On a live run no future news exists yet, so the analyst
simply reads fresher headlines than the selector did, which is an advantage for
a desk deciding intraday. Two things follow, and both are the price:

- **An intraday replay is not deterministic and can see past its own decision.**
  The tool's window is whole-day-inclusive, so replaying an 11:06 decision
  admits that evening's headlines. Any backtest over this lane is measuring a
  committee that knew more than the one that traded.
- **`input_hash` below covers the packet, not the input set.** What it does
  guarantee is that a decision cached against these numbers is dropped when the
  numbers move (`lane.py::config_fingerprint`, `input_fingerprint`). What it
  cannot guarantee is that re-running reproduces the verdict.

`input_hash` covers every decision-relevant field *in the packet*, so re-running
a day over the same cache must produce the same hash. That is the replay
invariant the AV selector already holds itself to
(`av_selector_artifact.rerun_hash`), and this reuses its canonical-JSON helpers
rather than inventing a second hashing rule.

A field that cannot be shown to be as-of safe is not silently dropped and not
defaulted to zero. `pit_blockers()` names it, and the lane turns a non-empty
list into `NO_TRADE / PIT_UNVERIFIED` (spec §12). A packet that cannot prove
its own timestamps is not a weaker signal, it is not a signal.

Spec: docs/swing_agent_architecture_audit.md, sections 3-4.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from v3.agents.investment.v3_tradingagents.av_selector_artifact import (
    canonical_json,
    sha256_hex,
)

SWING_POLICY = "v3_swing_committee_v1"

# Blocker reasons. Typed, never a generic "bad data" — the AV selector learned
# that lesson in its §8.3 and the same rule applies here.
PIT_UNVERIFIED = "PIT_UNVERIFIED"
MISSING_CRITICAL_FIELD = "MISSING_CRITICAL_FIELD"
STALE_EVENT = "STALE_EVENT"

BreakoutState = Literal["NONE", "TESTING", "CONFIRMED"]
PullbackState = Literal["NONE", "SHALLOW", "DEEP"]
ExtensionState = Literal["NORMAL", "EXTENDED", "EXTREME"]
Regime = Literal["RISK_ON", "NEUTRAL", "RISK_OFF", "UNKNOWN"]
VixRegime = Literal["LOW", "NORMAL", "ELEVATED", "STRESS", "UNKNOWN"]
BreadthState = Literal["EXPANDING", "NEUTRAL", "CONTRACTING", "UNKNOWN"]


def _instant(value: str | None) -> datetime | None:
    """A timestamp with a time of day, or None for a bare date / unparseable text.

    Returning None for `"2026-07-29"` is the point: a date is not an instant,
    and pretending otherwise is what made the old check unfailable.
    """
    text = str(value or "").strip()
    if len(text) <= 10:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _day(value: str | None) -> str:
    return str(value or "")[:10]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class EventEvidence(_Frozen):
    """What the event was, in the terms the selector already measured it in.

    Every field is optional because the honest answer for most of them, most of
    the time, is that the vendor does not carry it. `guidance_before` /
    `guidance_after` in particular are null on the overwhelming majority of AV
    earnings rows; a packet that faked them would be inventing the single
    variable the bear case leans on hardest.
    """

    consensus_before_event: float | None = None
    actual_value: float | None = None
    surprise_pct: float | None = None
    guidance_before: str | None = None
    guidance_after: str | None = None
    analyst_revision_breadth: float | None = None
    event_novelty: float | None = None
    event_materiality: float | None = None
    duplicate_cluster_count: int | None = None
    # Family-specific magnitudes. Each family's defining measurement must ride
    # along, or the committee judges that family blind: on 2026-07-31 a -1.58
    # scaled-delta revision shock (WGS) rendered as an all-n/a evidence card
    # and the committee correctly reported "the catalyst does not exist in the
    # data". News events were worse — their one mapped field read a key the
    # selector never emits, so every news evidence card was blank.
    consensus_eps_now: float | None = None
    consensus_eps_baseline: float | None = None
    consensus_delta_scaled: float | None = None
    revision_velocity: float | None = None
    revision_participation: float | None = None
    # Breadth alone is ambiguous in the way that matters most: 0.0 means both
    # "nobody revised" and "as many up as down", and WGS (2026-07-31) was the
    # former — a -1.58 scaled delta with zero analysts moving. The raw counts
    # and the coverage they came from separate the two readings.
    revision_up_7d: float | None = None
    revision_down_7d: float | None = None
    analyst_count: float | None = None
    revision_window_days: float | None = None
    # False when the base is near zero or crosses sign, which is exactly when
    # the scaled delta looks most dramatic and means least (WGS: +0.11 -> -0.064).
    revision_pct_meaningful: bool | None = None
    sue: float | None = None
    # Raw SUE is price-scaled and lands in 0.001-0.01 for nearly every print,
    # so every seat read every surprise as "small" (208-transcript audit
    # 2026-08-24: the one genuinely large SUE, TME at 0.17, was waved off with
    # the same words). The percentile among the same day's earnings candidates
    # is the number that actually ranks.
    sue_xs_pct: float | None = None
    # BMO vs AMC decides whether the event-day bar is the reaction bar at all.
    earnings_report_time: str | None = None
    news_weighted_article_count: float | None = None
    news_unique_sources: int | None = None
    news_weighted_sentiment: float | None = None
    news_top_source_share: float | None = None
    news_relevance_mass: float | None = None
    news_sentiment_dispersion: float | None = None
    # Tetlock staleness(0-1):今日簇代表标题 vs trailing-10 历史标题的最大相似度。
    # 高=回锅肉(过度反应易反转),低=新信息。selector 真实生产(2026-08),
    # 与 event_novelty 的幽灵字段教训不同——渲染前生产者已存在。
    news_staleness: float | None = None


class PriceStructure(_Frozen):
    """The event-day tape. OHLCV is required; everything derived may be absent.

    The five OHLCV fields are the critical set: a packet missing one of them
    cannot support an entry zone, a stop, or a reward/risk ratio, so
    `missing_critical_fields()` blocks rather than letting the committee
    reason around the hole.
    """

    prior_close: float
    open: float
    high: float
    low: float
    close: float
    volume: float

    # The decision-day tape. OHLCV above describes the EVENT-day bar (day0),
    # which for an event up to 3 trading days old is a different session from
    # the one the decision executes into. Every reviewed plan drawn only on the
    # event bar aged badly: MSFT 07-31 planned entry 432-438 while the decision
    # day never traded below 449; TEVA's target had printed through days
    # earlier. These two fields are the newest settled bar at or before as_of —
    # the gate evaluates reachability/no-chase/targets against them, and they
    # equal (bar_date, close) when the event is same-day.
    current_bar_date: str | None = None
    current_close: float | None = None

    gap_pct: float | None = None
    atr_14: float | None = None
    atr_pct: float | None = None
    volume_zscore: float | None = None
    dollar_volume: float | None = None
    close_location_value: float | None = None
    # Event-day volume-weighted price as a level, plus the close's distance
    # from it — the committee reasoned around "VWAP: n/a" from day one.
    day_vwap: float | None = None
    distance_from_vwap: float | None = None
    distance_from_ema20_atr: float | None = None

    relative_strength_spy_1d: float | None = None
    relative_strength_spy_5d: float | None = None
    relative_strength_spy_20d: float | None = None
    relative_strength_sector_1d: float | None = None
    relative_strength_sector_5d: float | None = None
    relative_strength_sector_20d: float | None = None

    # The absolute level, not just the distance: the 2026-08-03 PBF committee
    # had only the percentage and hand-derived 68.33 from close/1.06981 — a
    # level that then anchored the whole trade plan.
    prior_20d_high: float | None = None
    prior_20d_high_distance: float | None = None
    breakout_state: BreakoutState = "NONE"
    pullback_state: PullbackState = "NONE"
    extension_state: ExtensionState = "NORMAL"


class MarketContext(_Frozen):
    """Regime, as classified the same day. UNKNOWN is a real answer here.

    A missing regime reads UNKNOWN rather than NEUTRAL on purpose: NEUTRAL is a
    measurement, UNKNOWN is the absence of one, and a risk gate that cannot tell
    them apart will treat "we did not look" as "conditions are fine".
    """

    spy_regime: Regime = "UNKNOWN"
    qqq_regime: Regime = "UNKNOWN"
    sector_etf: str | None = None
    sector_regime: Regime = "UNKNOWN"
    vix_regime: VixRegime = "UNKNOWN"
    breadth_state: BreadthState = "UNKNOWN"
    # Watched mega-cap reports inside the next ~week ("NVDA 2026-08-26"), a
    # tape-wide beta event no candidate-level field can carry. None means no
    # forward calendar was loaded (UNKNOWN); [] means the calendar was read
    # and none of the watched names report inside the window.
    upcoming_megacap_earnings: list[str] | None = None
    # The other names the selector put up TODAY, as "TICKER(family)". Every
    # committee judged its name in isolation while the whole slate was one
    # correlated story — 2026-08-19's five semiconductor candidates were one
    # panel selloff, not five theses (208-transcript audit 2026-08-24). None
    # means the slate was not loaded; [] means this name stood alone.
    slate_peers: list[str] | None = None


class OptionsContext(_Frozen):
    """Prior-session EOD option-chain summary (AV HISTORICAL_OPTIONS).

    208-transcript audit: every squeeze / "is the move priced in" debate ran
    on zero options input. ATM IV and the straddle-implied move are the two
    numbers that answer "what does the market expect", and put/call OI is the
    one positioning fact that is not a StockTwits anecdote.
    """

    chain_date: str | None = None
    expiry: str | None = None
    dte: int | None = None
    atm_strike: float | None = None
    atm_iv: float | None = None
    implied_move_pct: float | None = None
    put_call_oi_ratio: float | None = None


class CandidatePacket(_Frozen):
    """One upstream candidate, as of one timestamp, with its provenance attached.

    `as_of_timestamp` is the decision cutoff, not a convenience label: every
    timestamp inside the packet is checked against it, which is the whole
    defence against the upstream framework's habit of treating a bare date as
    "now" and reading its own entry bar's close.
    """

    ticker: str
    as_of_timestamp: str
    policy_version: str = SWING_POLICY
    selector_policy: str
    setup_family: str
    event_id: str
    event_type: str
    event_timestamp: str
    source_publication_timestamps: list[str] = Field(default_factory=list)
    # The session the selector's §2.1/§5.2 rules cleared this event for. It is
    # the only proof available for a source the vendor dates but does not
    # timestamp — an earnings report is "2026-07-29", and no clock comparison
    # can say whether that was 07:00 or 16:05.
    lane_eligible_at: str | None = None
    event_age_trading_days: int | None = None
    # This name's NEXT report after the decision cutoff, from the same source
    # the safety gate's effective_holding_days uses (EARNINGS_CALENDAR archive,
    # then the cadence estimate — a PEAD name just reported, so its next print
    # sits at AV's 3-month horizon edge and the calendar alone misses ~half).
    # One source, so the fact sheet and the gate never name two dates.
    next_report_date: str | None = None

    evidence: EventEvidence
    price: PriceStructure
    market: MarketContext
    # None = no chain was available (thinly-optioned name, fetch failure);
    # the renderer omits the block rather than printing a wall of n/a.
    options: OptionsContext | None = None

    @property
    def input_hash(self) -> str:
        """Covers every decision-relevant field. Two runs over one cache must match."""
        return sha256_hex(canonical_json(self.model_dump(mode="json")))

    def missing_critical_fields(self) -> list[str]:
        """Derived price fields an entry cannot be built without.

        OHLCV is enforced by the type system. ATR is not, and it is the one
        derived field the whole plan geometry hangs off, so it is checked here.
        """
        missing = []
        if self.price.atr_14 is None or self.price.atr_14 <= 0:
            missing.append("price.atr_14")
        return missing

    def pit_blockers(self) -> list[str]:
        """Every reason this packet cannot be shown to be as-of safe.

        Empty means safe. The lane converts non-empty into NO_TRADE with the
        listed reasons; it never proceeds on a partial proof.

        Two kinds of source, two kinds of proof, because the vendor gives two
        kinds of stamp. A news article carries a real instant, so it is compared
        against the real cutoff. An earnings report carries a bare date, and
        `"2026-07-29" > "2026-07-29T15:06:27"` is False for every cutoff on that
        day — a string compare cannot fail, so it proves nothing. What proves a
        dated source is the selector's own §2.1/§5.2 eligibility rule, and its
        answer travels with the packet as `lane_eligible_at`.

        Every clause here has fired against real 2026-07-31 events under test.
        The previous version could not fail: the cutoff was end-of-day UTC ~12
        hours after the decision, the sources were bare dates, and the one
        entry in the list was the selector's own run time compared against
        itself.
        """
        problems: list[str] = []
        cutoff = _instant(self.as_of_timestamp)
        if cutoff is None:
            return [f"as_of_timestamp {self.as_of_timestamp!r} is not an instant"]

        # Same two-kinds-of-stamp rule: an event with a clock is held to the
        # clock, an event with only a date is held to the day.
        event_at = _instant(self.event_timestamp)
        if (
            event_at > cutoff
            if event_at is not None
            else _day(self.event_timestamp) > _day(self.as_of_timestamp)
        ):
            problems.append(
                f"event_timestamp {self.event_timestamp} is after as_of {self.as_of_timestamp}"
            )

        dated, stamped = [], []
        for source in self.source_publication_timestamps:
            (stamped if _instant(source) else dated).append(source)
        late = [t for t in stamped if (_instant(t) or cutoff) > cutoff]
        if late:
            problems.append(f"source published after cutoff: {sorted(late)}")

        if not self.source_publication_timestamps:
            problems.append("no source_publication_timestamps to verify against")
        elif dated:
            # A date-only source is only as safe as the session it was cleared
            # for. No clearance, or one that lands after this decision's day,
            # and the packet cannot show the information was public in time.
            if not self.lane_eligible_at:
                problems.append(
                    f"date-only source {sorted(dated)} with no lane_eligible_at to prove it"
                )
            elif _day(self.lane_eligible_at) > _day(self.as_of_timestamp):
                problems.append(
                    f"lane_eligible_at {self.lane_eligible_at} is after as_of "
                    f"{self.as_of_timestamp}"
                )
        return problems

    def blockers(self, *, max_event_age_trading_days: int) -> list[str]:
        """All admissibility blockers, typed. Empty means the packet may proceed."""
        problems = [f"{PIT_UNVERIFIED}: {reason}" for reason in self.pit_blockers()]
        problems += [f"{MISSING_CRITICAL_FIELD}: {name}" for name in self.missing_critical_fields()]
        age = self.event_age_trading_days
        if age is not None and age > max_event_age_trading_days:
            problems.append(
                f"{STALE_EVENT}: event_age_trading_days={age} > {max_event_age_trading_days}"
            )
        return problems
