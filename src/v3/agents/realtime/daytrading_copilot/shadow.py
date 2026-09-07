"""Shadow execution book: signal -> order -> fill -> trail -> exit, auditable.

The Phase A contract (docs/daytrading_deployment_freeze_20260829.md): one
chain from the decision to the exit, every link a ledger row, the same class
driven by replayed cache bars or by the live stream. Pure on purpose -- bars,
quotes and scores arrive as arguments; nothing here fetches, and nothing here
fits. The frozen ranker bundle is loaded elsewhere and only its OUTPUT (the
deploy score) enters.

Execution semantics are the walk's, restated once:
  * an order placed on the signal bar may fill from the NEXT bar on
  * a bar below `invalidate_below` while pending cancels the order
  * within a bar the adverse event resolves first: stop before target
  * management is G -- at 1R the stop becomes the confirmed-pivot trail
Bar-model fills price at the order level; the quote at each transition is
recorded beside them UNJUDGED. The gap between the two IS the Phase A
measurement, so the book must never "correct" one with the other.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import levels as levels_mod

PIVOT_LOOKBACK = 2
ET = ZoneInfo("America/New_York")
logger = logging.getLogger(__name__)

_TABLE_PATH = Path("runtime/daytrading_copilot/spread_table.json")


def load_spread_table(path: Path, today: str
                      ) -> tuple[list[tuple[float, float]] | None, str]:
    """The measured table, or None and the reason -- never None in silence.

    This used to expect a list of {max_price, spread} while the snapshot
    script wrote a dict of band -> {n, median, mean, p90, median_price}. The
    mismatch raised, the raise was swallowed, and the D gate quietly ran on the
    1c/2c/3c guess the table exists to replace. Every net figure the table was
    meant to unlock stayed unlocked-for, with nothing on screen to say so. So
    the reason travels with the result now, and the runner prints it.

    A table from another DAY is refused. Quotes taken outside the session are
    not wide, they are meaningless -- the file on disk after Saturday's run put
    the $50-100 band at $1.835 against a real spread near two cents, and
    `2 x spread` feeds the D gate's floor directly. A stale table does not make
    the gate conservative; it closes it, and the symptom is a silent day.

    `median`, not p90: the live path prices a setup off the instantaneous full
    spread of its own quote, so the table has to answer the same question.
    Conservatism belongs in the measurement, not in a quantile chosen for it.
    """
    if not path.exists():
        return None, f"no spread table at {path}; banded proxy (1c/2c/3c)"
    try:
        raw = json.loads(path.read_text())
        stamp = str(raw.get("as_of", ""))
        as_of = stamp[:10]
        if as_of != today:
            return None, (f"spread table is from {as_of or '?'}, not {today} -- "
                          f"IGNORED; banded proxy (1c/2c/3c)")
        taken = datetime.fromisoformat(stamp)
        if not (taken.weekday() < 5
                and (9, 30) <= (taken.hour, taken.minute) < (16, 0)):
            return None, (f"spread table was taken {taken:%a %H:%M} ET, outside "
                          f"the session -- IGNORED; banded proxy (1c/2c/3c)")
        table = sorted((float(band.split("-")[1]), float(row["median"]))
                       for band, row in (raw["bands"] or {}).items())
        if not table:
            return None, "spread table has no bands; banded proxy (1c/2c/3c)"
        return table, (f"MEASURED spread table {as_of}, {len(table)} bands, "
                       f"{raw.get('passes', '?')} pass(es)")
    except Exception as exc:            # noqa: BLE001 -- the reason is the point
        return None, (f"spread table UNREADABLE ({type(exc).__name__}: {exc}); "
                      f"banded proxy (1c/2c/3c)")


# Read ONCE at import: a table that changes under a running session would
# silently redefine which setups the D gate calls tradeable, and a population
# that shifts mid-run is not a population.
_MEASURED, SPREAD_SOURCE = load_spread_table(
    _TABLE_PATH, datetime.now(ET).date().isoformat())
if _MEASURED is None:
    logger.warning("%s", SPREAD_SOURCE)


def _spread_proxy(price: float) -> float:
    """Half-spread source of truth for sizing, the D gate floor and zone tags.

    Falls back to the banded guess (1c / 2c / 3c) when no measured table is
    present. That guess books EVERY name from $30 to $350 at three cents,
    which is why the measured table exists -- and why this returns the
    measurement the moment one is on disk, rather than making four call sites
    each remember to look for it.
    """
    if _MEASURED:
        for ceiling, spread in _MEASURED:
            if price <= ceiling:
                return spread
        return _MEASURED[-1][1]        # above the table's top band
    return 0.01 if price <= 10 else (0.02 if price <= 30 else 0.03)       # matches the frozen G management exactly


def _confirmed_pivot(bars: list[dict], index: int, floor: float) -> float:
    """Highest confirmed swing low usable at `index`, never below `floor`."""
    best = floor
    for position in levels_mod.pivot_lows(bars[: index + 1], PIVOT_LOOKBACK):
        if position + PIVOT_LOOKBACK <= index:
            best = max(best, bars[position]["low"])
    return best


@dataclass
class ShadowConfig:
    """Defaults ARE the incumbent arm. Every field below the cap is off unless
    an arm asks for it, so adding arms cannot change what the incumbent does."""

    deploy_threshold: float
    cap_per_day: int | None = 15       # None = no cap (final config)
    risk_dollars: float = 35.0
    notional_cap: float = 35_000.0     # pending ratification; caps shares, not trades
    name: str = "incumbent"            # ledger tag; arms share one ledger schema
    min_price: float = 0.0
    max_price: float = float("inf")
    min_room_r: float | None = None    # H3 room gate; needs room_r in context
    require_d_stop: bool = False       # D gate: no support level -> no trade
    selection: str = "incumbent"       # "incumbent" | "video"; see _video_status


VIDEO_FIELDS = (
    "video_valid", "trend_valid", "first_pullback", "pullback_depth",
    "reference_ma", "soft_body_ratio", "volume_ratio", "entry_bar_type",
    "entry_extension_atr", "setup_ordinal",
)


def video_context(setup: Any, execution_atr: float) -> dict[str, Any]:
    """A `VideoSetup` as the context dict `on_signal` reads under `video`.

    READ off the detector, never recomputed. A depth or a body ratio derived a
    second time here would be a second definition of the number the detector
    actually judged the setup on, and the whole point of the arm is that its
    verdict can be audited against what it used.

    `execution_atr` is the ENTRY timeframe's ATR, not the setup timeframe's.
    It exists for one thing -- the noise floor below which a stop is not
    executable -- and naming it after the layer that owns it is what stops a
    caller from handing over the 5m ATR and quietly turning a feasibility gate
    into a setup-quality filter three times too wide.
    """
    return {
        "video_valid": True,
        "trend_valid": setup.trend_valid,
        # Always True by construction: the detector LOCKS at the touch, so a
        # later dip off the same advance is pullback #2 and never reaches here.
        # Emitted anyway, because a guarantee nobody can read is not auditable.
        "first_pullback": setup.pullback_id == 1,
        "pullback_depth": setup.pullback_depth,
        "reference_ma": setup.reference_ma,
        "soft_body_ratio": setup.body_ratio,
        "volume_ratio": setup.volume_ratio,
        "entry_bar_type": setup.entry_bar_type,
        "entry_extension_atr": setup.entry_extension_atr,
        "setup_ordinal": setup.setup_ordinal,
        "video_reasons": list(setup.reasons),
        "execution_atr": execution_atr,
    }


def _video_status(context: dict[str, Any], entry: float, stop: float,
                  spread: float, min_price: float, max_price: float
                  ) -> tuple[str, list[str]]:
    """VIDEO_SELECTION. The detector IS the quality bar; execution only vetoes.

    There is no ranking score here, no weighted combination and no threshold
    read back out of a PnL column, because there is nothing left to grade.
    Everything the course calls A+ -- an established uptrend, the FIRST pullback
    off the impulse, a 40-60% controlled retrace, bodies softer than the thrust's,
    no bearish expansion bar, a rising average HELD rather than touched, and a
    narrow / resting / doji / bottoming / reversal entry bar with the buy stop
    directly above THAT bar -- is a must-have inside
    `detect_video_first_pullbacks`. A setup that arrives here has passed all of
    them, so selection's only remaining question is production feasibility.

    And feasibility may only PASS a trade. Under the D ruling the entry and the
    stop come from one structure -- the video entry bar's high and that
    pullback's own invalidation -- so when the resulting risk sits inside the
    execution noise the answer is "not this trade", never "find a tighter
    support". The floor is D's own, `max(0.5 x ATR, 2 x spread)`, reused rather
    than re-derived: it is the same question about the same tape.

    Deliberately NOT gates, and each for the same reason -- naming a number the
    course does not name is the fitting this arm exists to avoid:

      * `entry_extension_atr`. "Do not buy multiple ATR from the pullback low"
        is a real rule with no constant behind it. The detector already refuses
        an entry bar wider than the impulse's mean range, which is the course's
        own bound on how far the trigger can sit above the structure; the
        measurement is emitted so the gap can be argued from data later.
      * `volume_ratio`. §8 says selling volume PREFERABLY contracts, and the
        cache leaves it None often enough that gating on it would silently
        select for data coverage.
      * `setup_ordinal`. Freshness is honoured by ARRIVAL: signals reach the
        book in bar order and the day's capacity fills first-come, so #1 is
        taken before #3 without anyone choosing a cutoff. The ordinal rides
        along so a later, pre-registered study can ask whether it should.
    """
    if not context.get("video_valid"):
        return "PASS_NOT_VIDEO", ["no VIDEO_FIRST_PULLBACK at this bar"]
    reasons = list(context.get("video_reasons") or ())
    extension = context.get("entry_extension_atr")
    reasons.append(
        f"freshness: session setup #{context.get('setup_ordinal')}, "
        f"first pullback off its own impulse={context.get('first_pullback')}, "
        f"entry {extension if extension is None else round(extension, 2)} ATR "
        f"above the pullback low")
    if not min_price <= entry <= max_price:
        return "PASS_PRICE_BAND", reasons + [
            f"feasibility: {entry:.2f} outside the tradeable band "
            f"[{min_price:g}, {max_price:g}]"]
    risk = entry - stop
    floor = max(0.5 * (context.get("execution_atr") or 0.0), 2.0 * spread)
    if risk < floor:
        return "PASS_TOO_TIGHT", reasons + [
            f"feasibility: structural risk {risk:.4f} is inside the execution "
            f"floor {floor:.4f} (max of 0.5 ATR, 2x spread) -- PASSED, not "
            f"re-stopped at another support"]
    return "SELECTED", reasons + [
        f"feasibility: structural risk {risk:.4f} clears the execution floor "
        f"{floor:.4f}"]


@dataclass
class _Order:
    symbol: str
    signal_minute: int
    entry: float
    stop: float
    invalidate_below: float
    record: dict[str, Any]


@dataclass
class _Position:
    symbol: str
    fill_minute: int
    entry: float
    stop: float          # live stop; rises with the trail
    shares: float
    reached_1r: bool = False
    record: dict[str, Any] = field(default_factory=dict)


class ShadowBook:
    """One trading day. Feed it decisions and minutes; read the ledger."""

    def __init__(self, config: ShadowConfig) -> None:
        self.config = config
        self.taken = 0
        self.pending: list[_Order] = []
        self.open: list[_Position] = []
        self.ledger: list[dict[str, Any]] = []

    # ------------------------------------------------------------- decisions
    def on_signal(self, symbol: str, minute: int, plan: Any, score: float,
                  quote: dict[str, Any] | None, invalidate_below: float,
                  context: dict[str, Any] | None = None,
                  d_stop: float | None = None) -> None:
        """One ranked signal. TAKE/PASS is decided here and logged either way:
        a PASS the replay disagrees with is a logic mismatch too.

        `d_stop` is the D geometry (support level minus its buffer) computed by
        the CALLER -- this class stays pure, so it never reaches for bars to
        find a structure. Under `require_d_stop`, a None means the D gate found
        no level clearing its floor, which is a skip, not a wider stop."""
        stop = plan.stop
        # Hoisted above the gate so the VIDEO arm's execution floor can read it.
        # A property of the price and the quote alone, so moving it changes
        # nothing for the incumbent, whose own use of it is below and unedited.
        live = (quote and quote.get("ask") and quote.get("bid")
                and quote["ask"] > quote["bid"])
        spread = (quote["ask"] - quote["bid"]) if live else _spread_proxy(plan.entry)
        status: str | None = None
        reasons: list[str] = []
        if self.config.selection == "video":
            # The whole arm, in one branch: no room_r_v2, no deploy score, no
            # d_stop. Reading any of them here is what would make this a second
            # dressing of the incumbent instead of an independent arm.
            status, reasons = _video_status(
                context or {}, plan.entry, stop, spread,
                self.config.min_price, self.config.max_price)
            if status == "SELECTED" and not take_allowed(self):
                status = "PASS_DAY_CAP"
                reasons.append(f"capacity: the day's {self.config.cap_per_day} "
                               f"slots were filled by earlier setups")
            take = status == "SELECTED"
            reject = None if take else status
        else:
            reject = None
            if not self.config.min_price <= plan.entry <= self.config.max_price:
                reject = "price_band"
            elif self.config.require_d_stop:
                if d_stop is None:
                    reject = "d_gate"      # no evidenced support above the floor
                else:
                    stop = d_stop          # D REPLACES the technical stop
            if reject is None and self.config.min_room_r is not None:
                room_r = (context or {}).get("room_r_v2")
                if room_r is None or room_r < self.config.min_room_r:
                    reject = "room"
            take = (reject is None and score >= self.config.deploy_threshold
                    and take_allowed(self))
        risk = plan.entry - stop
        # Graduated sizing (user ruling 2026-08-29): a stop inside 2x the live
        # spread is not skipped and not trusted -- its DOLLAR risk shrinks by
        # risk/(2*spread), so a 1c stop against a 3c floor bets ~$11.7 of the
        # $35. Full size only when the stop clears the floor. Live spread from
        # the decision quote; the banded proxy is the offline fallback.
        sizing_floor = max(risk, 2.0 * spread)
        shares = self.config.risk_dollars / sizing_floor if risk > 0 else 0.0
        shares = min(shares, self.config.notional_cap / plan.entry)
        record = {
            "arm": self.config.name,
            "symbol": symbol, "signal_minute": minute,
            "planned_entry": plan.entry, "technical_stop": stop,
            "walk_stop": plan.stop, "d_stop": d_stop, "rejected_by": reject,
            "risk_per_share": risk, "shares": round(shares, 4),
            "dollar_risk": round(shares * risk, 2),
            "sizing_factor": round(min(1.0, risk / (2.0 * spread)), 3) if risk > 0 else 0.0,
            # The friction term, per trade, in the same unit as everything
            # else. Round trip at a half-spread each side is `spread / risk`,
            # and risk per share scales with price while the spread does not --
            # so the same three cents is 0.75R on a $15 name and 0.26R on a
            # $200 one. That ratio is 6x any difference between the arms, and
            # it is arithmetic rather than statistics: the band question can be
            # settled from it in a morning, where ranking the arms on returns
            # needs years. `spread_source` is recorded because a cost computed
            # from the banded guess and one measured from the book are not the
            # same number, and only one of them can settle anything.
            "spread_at_decision": round(spread, 5),
            "spread_source": "quote" if live else ("table" if _MEASURED else "proxy"),
            "spread_cost_r": round(spread / risk, 4) if risk > 0 else None,
            "score": score, "decision": "TAKE" if take else "PASS",
            # None on the incumbent, which has no such concept -- a column of
            # "SELECTED" beside every incumbent row would read as agreement
            # between two arms that never asked the same question.
            "video_selection_status": status,
            "selection_reasons": reasons,
            "quote_at_decision": quote, **(context or {}),
        }
        if take:
            self.taken += 1
            self.pending.append(_Order(symbol, minute, plan.entry, stop,
                                       invalidate_below, record))
        else:
            self.ledger.append(record)      # PASSes close immediately

    # --------------------------------------------------------------- minutes
    def on_minute(self, minute: int, bars_by_symbol: dict[str, list[dict]],
                  quotes: dict[str, dict] | None = None) -> None:
        """One completed 1m bar per symbol. Orders first (a fill this minute
        is then managed from the NEXT minute -- walk's own convention: the
        fill bar cannot also trail), then open positions."""
        quotes = quotes or {}
        still_pending: list[_Order] = []
        for order in self.pending:
            bars = bars_by_symbol.get(order.symbol)
            bar = bars[minute] if bars and minute < len(bars) else None
            if bar is None or minute <= order.signal_minute:
                still_pending.append(order)
                continue
            if bar["low"] < order.invalidate_below:
                self.ledger.append({**order.record, "outcome": "cancelled",
                                    "cancel_minute": minute})
                continue
            if bar["high"] >= order.entry:
                self.open.append(_Position(
                    symbol=order.symbol, fill_minute=minute,
                    entry=order.entry, stop=order.stop,
                    shares=order.record["shares"],
                    record={**order.record, "fill_minute": minute,
                            "hypothetical_fill": order.entry,
                            "quote_at_fill": quotes.get(order.symbol),
                            "trail_updates": []},
                ))
                continue
            still_pending.append(order)
        self.pending = still_pending

        still_open: list[_Position] = []
        for position in self.open:
            bars = bars_by_symbol.get(position.symbol)
            bar = bars[minute] if bars and minute < len(bars) else None
            if bar is None or minute <= position.fill_minute:
                still_open.append(position)
                continue
            risk = position.entry - position.record["technical_stop"]
            # stop first, always -- the adverse resolution
            if bar["low"] <= position.stop:
                self._close(position, minute, position.stop,
                            quotes.get(position.symbol))
                continue
            if not position.reached_1r and bar["high"] >= position.entry + risk:
                position.reached_1r = True
            if position.reached_1r:
                trailed = _confirmed_pivot(bars, minute, position.stop)
                if trailed > position.stop:
                    position.stop = trailed
                    position.record["trail_updates"].append(
                        {"minute": minute, "stop": trailed})
            still_open.append(position)
        self.open = still_open

    def close_at_bell(self, minute: int, bars_by_symbol: dict[str, list[dict]],
                      quotes: dict[str, dict] | None = None) -> None:
        for order in self.pending:
            self.ledger.append({**order.record, "outcome": "expired_unfilled"})
        self.pending = []
        for position in list(self.open):
            bars = bars_by_symbol.get(position.symbol) or []
            last = bars[min(minute, len(bars) - 1)]["close"] if bars else position.entry
            self._close(position, minute, last, (quotes or {}).get(position.symbol),
                        outcome="bell")
        self.open = []

    def _close(self, position: _Position, minute: int, price: float,
               quote: dict | None, outcome: str = "trail_stop") -> None:
        risk = position.entry - position.record["technical_stop"]
        position.record.update({
            "outcome": outcome, "exit_minute": minute,
            "exit_trigger_price": price,
            "hypothetical_exit_fill": price,
            "quote_at_exit": quote,
            "realized_r": (price - position.entry) / risk,
        })
        self.ledger.append(position.record)
        self.open.remove(position)


def take_allowed(book: ShadowBook) -> bool:
    cap = book.config.cap_per_day
    return cap is None or book.taken < cap
