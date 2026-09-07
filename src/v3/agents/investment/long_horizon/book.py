"""A paper book for the long-horizon lane.

Without one, HELD and WEAKENING were unreachable states: `is_held` came from
the av lane's ledger, so no long-horizon decision could ever produce a holding.
Seven of ten committee seats had nothing to draw from and half the action
vocabulary — ADD, TRIM_VALUATION, TRIM_THESIS, EXIT_INVALIDATED — could not
occur. The lane screened 2,344 companies a day and nothing received the answer.

Simulated fills, no broker, no orders. What it adds over the decision ledger is
the portfolio layer: concentration, how long a thesis was actually carried, and
what a book of these decisions would have been worth.

Two rules are policy rather than preference:

- No price stop. A thesis ends when it is invalidated, not when the quote
  moves; a stop would exit positions the evidence still supports and is
  explicitly out of scope for this lane.
- Fills are the next session's close. The lane runs after the close, so a
  decision cannot be executed at the bar it was computed from. Decisions queue
  as pending orders and the following run fills them at that run's price. This
  costs a day of latency and removes a look-ahead that would otherwise flatter
  every entry the lane makes.
"""

from __future__ import annotations

import fcntl
import json
import os
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .decision import ADD, EXIT_INVALIDATED, INITIATE, TRIM_THESIS, TRIM_VALUATION
from .state import SEATS

BOOK_FILE = "paper_book.json"
EVENTS_FILE = "book_events.jsonl"
LOCK_FILE = "paper_book.lock"

# A book that exists but will not parse is a damaged ledger, not an empty
# account. Returning Book() for it is what lets save_book overwrite real
# positions with a fresh $10k shell.
_DAMAGED = (
    "long-horizon book at {path} is damaged ({what}); refusing to continue with an "
    "empty book that would overwrite it. Inspect or restore the file."
)

# Trading days an unfilled opening may wait before its thesis is too old to act
# on. Not a rejection of the name: the next run re-evaluates it and may re-queue
# with a fresh zone.
ENTRY_EXPIRY_TRADING_DAYS = 5

NOTIONAL = 10_000.0
# Derived, not chosen: the seat structure can re-argue five holdings and two
# weakening ones each cycle. A book larger than its review capacity contains
# positions nobody is re-deciding.
MAX_CONCURRENT = SEATS["held_review"] + SEATS["weakening_review"]
TARGET_WEIGHT = 1.0 / MAX_CONCURRENT
# An opening buys the whole target weight; an ADD tops the name up to this
# ceiling and spends only the gap. Both used to spend a full target weight,
# so a second verdict on a name already owned doubled the book's exposure to
# it: on 2026-07-31 the committee asked for "an initial ~25% of the intended
# allocation" in MU and the book would have added 100% of a fresh tranche —
# 28.6% of notional in the most volatile name it holds, at 6.67% daily sigma
# against 2.7% for its book-mates.
#
# 1.5x rather than 2x because review is per name, not per dollar: one seat
# scrutinises a position whatever its size, and a name at two target weights
# carries two slots' risk under one seat's attention. This is the number to
# tune if adds should be bolder or meeker.
MAX_POSITION_WEIGHT = TARGET_WEIGHT * 1.5
# A trim is a half, not an exit: the thesis is weaker, not wrong.
TRIM_FRACTION = 0.5

OPENING_ACTIONS = (INITIATE, ADD)
CLOSING_ACTIONS = (EXIT_INVALIDATED,)
TRIMMING_ACTIONS = (TRIM_VALUATION, TRIM_THESIS)


def _same_direction(a: str, b: str) -> bool:
    """Do two actions point the same way — both reducing, or both adding?

    HOLD and WATCH are in neither group, so a decision that stops pointing
    anywhere still counts as a reversal and still cancels.
    """
    for group in (OPENING_ACTIONS, CLOSING_ACTIONS + TRIMMING_ACTIONS):
        if a in group and b in group:
            return True
    return False


@dataclass
class PendingOrder:
    """Decided after the close, fillable at the next one.

    `decided_bar` is the newest price bar the decision was computed from, which
    is not the same as the calendar date the run happened on: a midday run sees
    yesterday's close. Stamping the calendar date both overstated the
    decision's freshness and made the fill wait an extra session, because the
    look-ahead guard compares against it.
    """

    ticker: str
    action: str
    decided_date: str
    decided_bar: str = ""
    # The price band this opening may fill in, computed once here and never
    # recomputed: the band is defined against `decided_bar`'s close, so a poller
    # recomputing sigma each pass would move the zone under a live order and the
    # expiry clock would measure nothing stable. Absent on exits and on orders
    # queued before zones existed.
    zone: dict[str, Any] | None = None
    # Carried so the fill order can rank too. Queueing by score and then filling
    # whichever zone happened to be touched first is a lottery in the last place
    # it should be one: with more live orders than slots, this is what decides
    # which thesis gets the capital.
    priority_score: float | None = None
    # Overwritten each poll, never appended to the event log: at a 20-minute
    # cadence that would add ~60 rows a day to a file `read_events` reads whole.
    last_distance: float | None = None
    last_seen_price: float | None = None
    last_seen_at: str = ""
    # How many runs an exit has been unable to price. `prices` is built only from
    # the names screened this run, so an exit whose ticker leaves the universe
    # defers forever — the one order type the expiry clock does not cover.
    deferrals: int = 0
    # The conditions the opening decision pre-registered, carried to the fill.
    # Re-deriving them from tonight's features instead would mean the position
    # is judged against a rule that moves with the number it is meant to catch.
    kill_conditions: list[dict[str, Any]] = field(default_factory=list)
    # The newest filing behind the thesis this order acts on, so the fill can
    # refuse to open on fundamentals the market has already superseded.
    fundamentals_asof: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Position:
    ticker: str
    opened_date: str          # the decision date
    fill_date: str            # the session actually filled at
    fill_price: float
    shares: float
    cost_basis: float
    thesis_id: str | None = None
    adds: int = 0
    # Frozen at the opening fill and never rewritten by a later ADD: the first
    # thesis is the one being tested. Empty on positions opened before kill
    # conditions were evaluable — those keep their old behaviour rather than
    # inheriting a rule they were never opened under.
    kill_conditions: list[dict[str, Any]] = field(default_factory=list)
    # fundamentals_asof of the last filled trim. CPRI was halved five sessions
    # running on byte-identical evidence (52-decision review 2026-08-07): the
    # committee has no memory of yesterday, so the book keeps the receipt and
    # refuses a repeat trim until the evidence actually moves.
    last_trim_fundamentals: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _cost_mark(position: "Position") -> float:
    """Mark for a position with no price today: its average cost.

    NOT `fill_price` — that is the price of the OPEN and an `add` never updates
    it, so a position that was added into gets marked at a price it no longer
    paid. MU on 2026-08-10: opened 871.26, added 775.12, average cost 836.67;
    marked at the fill price a missing quote conjured $88.59 of unrealised
    profit, in the flattering direction. Average cost books zero P&L instead,
    which is the honest answer when nobody could price it.
    """
    return position.cost_basis / position.shares if position.shares else position.fill_price


@dataclass
class Book:
    notional: float = NOTIONAL
    cash: float = NOTIONAL
    positions: dict[str, Position] = field(default_factory=dict)
    pending: dict[str, PendingOrder] = field(default_factory=dict)
    realized_pnl: float = 0.0

    def gross_exposure(self, prices: dict[str, float]) -> float:
        return sum(p.shares * prices.get(t, _cost_mark(p)) for t, p in self.positions.items())

    def equity(self, prices: dict[str, float]) -> float:
        return self.cash + self.gross_exposure(prices)

    def to_dict(self) -> dict[str, Any]:
        return {
            "notional": self.notional,
            "cash": self.cash,
            "realized_pnl": self.realized_pnl,
            "positions": {t: p.to_dict() for t, p in sorted(self.positions.items())},
            "pending": {t: o.to_dict() for t, o in sorted(self.pending.items())},
        }


def _float_or_none(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


@contextmanager
def book_lock(directory: Path):
    """Exclusive access for the whole load-mutate-save-append section.

    `_write_atomic` prevents a torn file but not a lost update: two writers each
    load, mutate and save, and the later one discards the earlier one's fill
    without error. Once the intraday poller fills openings there are two writers
    on the same book, and a manual evening run can land inside RTH — that is not
    hypothetical, it happened the day this was written.

    The lock is a sibling file, never the book. flock identity is the inode and
    `os.replace` swaps the book's inode inside the critical section: A would lock
    inode 1, replace the path with inode 2, and B would then open the path, get
    inode 2, and acquire uncontended while A is still working.
    """
    path = Path(directory) / LOCK_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        os.close(handle)


def _write_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def load_book(directory: Path) -> Book:
    """A MISSING book reads as empty. A DAMAGED one raises.

    Half a book is worse than none: the missing positions do not error, they
    simply stop being reviewed. But that reasoning only holds for a file that
    was never written. A file that exists and will not parse is a damaged
    ledger, and returning Book() for it hands the caller a fresh empty account
    which `save_book` then writes over the damaged one — the positions are not
    merely unreviewed, they are gone. Atomic writes prevent a half-written
    file; they do not prevent a corrupted existing one.
    """
    path = Path(directory) / BOOK_FILE
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Book()
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            f"long-horizon book at {path} exists but is unreadable ({exc}); refusing to "
            f"continue with an empty book that would overwrite it. Inspect or restore the file."
        ) from exc
    if not isinstance(payload, dict):
        raise RuntimeError(_DAMAGED.format(path=path, what="top level is not an object"))
    positions = {}
    for ticker, row in (payload.get("positions") or {}).items():
        if not isinstance(row, dict):
            raise RuntimeError(_DAMAGED.format(path=path, what=f"position {ticker} is not an object"))
        try:
            positions[str(ticker).upper()] = Position(
                ticker=str(ticker).upper(),
                opened_date=str(row["opened_date"]),
                fill_date=str(row["fill_date"]),
                fill_price=float(row["fill_price"]),
                shares=float(row["shares"]),
                cost_basis=float(row["cost_basis"]),
                thesis_id=row.get("thesis_id"),
                adds=int(row.get("adds") or 0),
                kill_conditions=[c for c in (row.get("kill_conditions") or [])
                                 if isinstance(c, dict)],
                last_trim_fundamentals=str(row.get("last_trim_fundamentals") or ""),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError(_DAMAGED.format(path=path, what=f"position {ticker}: {exc}")) from exc
    pending = {}
    for ticker, row in (payload.get("pending") or {}).items():
        if not isinstance(row, dict):
            raise RuntimeError(_DAMAGED.format(path=path, what=f"pending {ticker} is not an object"))
        try:
            # Everything past the original four is read with `.get`: a row-level
            # KeyError here returns a fresh 10,000-cash book, which the caller
            # then saves. One legacy pending row must not be able to do that.
            zone = row.get("zone")
            pending[str(ticker).upper()] = PendingOrder(
                ticker=str(ticker).upper(),
                action=str(row["action"]),
                decided_date=str(row["decided_date"]),
                decided_bar=str(row.get("decided_bar") or ""),
                zone=zone if isinstance(zone, dict) else None,
                priority_score=_float_or_none(row.get("priority_score")),
                last_distance=_float_or_none(row.get("last_distance")),
                last_seen_price=_float_or_none(row.get("last_seen_price")),
                last_seen_at=str(row.get("last_seen_at") or ""),
                deferrals=int(row.get("deferrals") or 0),
                kill_conditions=[c for c in (row.get("kill_conditions") or [])
                                 if isinstance(c, dict)],
                fundamentals_asof=str(row.get("fundamentals_asof") or ""),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError(_DAMAGED.format(path=path, what=f"pending {ticker}: {exc}")) from exc
    return Book(
        notional=float(payload.get("notional") or NOTIONAL),
        cash=float(payload.get("cash", NOTIONAL)),
        positions=positions,
        pending=pending,
        realized_pnl=float(payload.get("realized_pnl") or 0.0),
    )


def save_book(directory: Path, book: Book, *, as_of: str) -> None:
    _write_atomic(Path(directory) / BOOK_FILE, book.to_dict() | {"as_of": as_of})


def append_events(directory: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    path = Path(directory) / EVENTS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True, default=str) + "\n")


def read_events(directory: Path) -> list[dict[str, Any]]:
    try:
        lines = (Path(directory) / EVENTS_FILE).read_text(encoding="utf-8").splitlines()
    except (FileNotFoundError, OSError):
        return []
    out = []
    for line in lines:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def _fill(prices: dict[str, tuple[str, float]], ticker: str) -> tuple[str, float] | None:
    """(bar_date, close) for a ticker, or None.

    The date rides with the price on purpose. Filling from a bare number let a
    stale cache re-introduce the look-ahead the queue exists to remove: if the
    newest close is still the decision date's, "the next session's price" is
    the same bar the decision was computed from.
    """
    bar = prices.get(ticker.upper())
    if not bar:
        return None
    day, price = bar
    return (day, price) if price and price > 0 else None


def _trading_days_between(
    calendar: list[str] | None, start: str, end: str
) -> int | None:
    """Sessions strictly after `start` up to and including `end`.

    None when the calendar cannot answer. Counted against the price calendar
    rather than the wall calendar: a long weekend is not two days of waiting.
    """
    if not calendar or not start:
        return None
    days = [d for d in calendar if start < d <= end]
    return len(days)


def apply_decisions(
    book: Book,
    decisions: list[dict[str, Any]],
    *,
    prices: dict[str, float],
    as_of: str,
    opening_budget: int,
    zones: dict[str, dict[str, Any]] | None = None,
    calendar: list[str] | None = None,
) -> tuple[Book, list[dict[str, Any]]]:
    """Fill what the last session decided, then queue what this one did.

    Exits and trims fill at this run's price. **Openings do not** — they carry a
    price zone and are filled by the intraday poller from a live quote inside
    it, because a fill reported hours after its price stopped existing is not a
    fill anyone could have taken. What happens here for an opening is queueing,
    cancellation and expiry.

    `zones` maps ticker to the stored entry zone for orders queued by this run;
    `calendar` is the session list the expiry clock counts against.

    Only admissible decisions queue. A decision the validator rejected is
    evidence that the committee wanted something, not permission to do it —
    the same rule the dashboard applies to what it displays.

    `opening_budget` caps new positions per session. That cap used to live in
    seat allocation, where it limited how many companies could be *read*; a
    budget on opening belongs where opening happens.
    """
    events: list[dict[str, Any]] = []

    def record(kind: str, ticker: str, **extra: Any) -> None:
        events.append({"as_of_date": as_of, "event": kind, "ticker": ticker} | extra)

    # A pending order is an intention, not a commitment. Between deciding and
    # filling, the lane re-ran: if today's decision of record for that name no
    # longer agrees, the order is cancelled rather than executed on yesterday's
    # view. Names absent from today's decisions keep their order — not being
    # re-screened is not a reversal.
    current = {str(r.get("ticker") or "").upper(): r for r in decisions}
    kept: dict[str, PendingOrder] = {}
    fillable: list[PendingOrder] = []
    for order in book.pending.values():
        today_row = current.get(order.ticker)
        if today_row is not None and _admissible(today_row):
            today_action = str(today_row.get("action"))
            if today_action != order.action and not _same_direction(today_action, order.action):
                record("cancelled", order.ticker, action=order.action,
                       reason=f"decision is now {today_row.get('action')}",
                       decided_date=order.decided_date)
                continue
            if today_action != order.action:
                # Same direction, different degree. Cancelling here reset the
                # order every day and the position never moved: a committee
                # alternating TRIM_THESIS and EXIT_INVALIDATED said "reduce"
                # every single session and sold nothing. The carried order
                # fills as decided — never more than the older, weaker verdict
                # authorised — and today's stronger one queues behind it.
                record("kept", order.ticker, action=order.action,
                       reason=f"decision is now {today_action}, same direction",
                       decided_date=order.decided_date)
        # Openings are the poller's to fill, from a live quote inside the zone.
        # Filling them here at the close would restore the whole defect: a price
        # reported hours after it stopped existing. The cancel check above still
        # runs for them — it is the guard the split most endangers, because a
        # pullback zone is reached preferentially by bad news.
        if order.action in OPENING_ACTIONS:
            elapsed = _trading_days_between(
                calendar, order.decided_bar or order.decided_date, as_of)
            if elapsed is not None and elapsed >= ENTRY_EXPIRY_TRADING_DAYS:
                record("expired", order.ticker, action=order.action,
                       reason=f"{elapsed} trading days without entering the zone",
                       decided_date=order.decided_date, zone=order.zone)
                continue
            kept[order.ticker] = order
            continue
        bar = _fill(prices, order.ticker)
        if bar is None:
            # `prices` holds only the names screened this run, so an exit whose
            # ticker leaves the universe defers forever. Counting the deferrals
            # is what makes that visible instead of one log line per run.
            order.deferrals += 1
            record("fill_deferred", order.ticker, action=order.action,
                   reason="no price", decided_date=order.decided_date,
                   deferrals=order.deferrals)
            kept[order.ticker] = order
            continue
        if bar[0] <= (order.decided_bar or order.decided_date):
            # The newest bar is the one the decision was computed from. Waiting
            # costs a day; filling here would be the look-ahead itself.
            record("fill_deferred", order.ticker, action=order.action,
                   reason=f"newest bar {bar[0]} is not after "
                          f"{order.decided_bar or order.decided_date}",
                   decided_date=order.decided_date)
            kept[order.ticker] = order
            continue
        fillable.append(order)
    book.pending = kept

    # Exits and trims first: they free both cash and a slot, so a session that
    # closes one thesis can fund the next on the same day.
    for order in fillable:
        if order.action not in CLOSING_ACTIONS + TRIMMING_ACTIONS:
            continue
        position = book.positions.get(order.ticker)
        if position is None:
            continue
        day, price = _fill(prices, order.ticker)
        fraction = 1.0 if order.action in CLOSING_ACTIONS else TRIM_FRACTION
        shares = position.shares * fraction
        basis = position.cost_basis * fraction
        proceeds = shares * price
        book.cash += proceeds
        book.realized_pnl += proceeds - basis
        held_days = _days_between(day, position.fill_date)
        if fraction >= 1.0:
            del book.positions[order.ticker]
        else:
            position.shares -= shares
            position.cost_basis -= basis
            # The receipt the repeat-trim guard checks at queue time.
            position.last_trim_fundamentals = order.fundamentals_asof or ""
        record("exit" if fraction >= 1.0 else "trim", order.ticker, price=price,
               fill_date=day, shares=shares, proceeds=proceeds, pnl=proceeds - basis,
               reason=order.action, decided_date=order.decided_date, held_days=held_days)

    # Highest priority first. The lane computes `priority_score` for every name
    # and then used to spend its scarcest resource — the opening budget — in
    # whatever order the decision ledger happened to iterate. On 2026-07-29 that
    # queued CSCO at 3.39, the *lowest* of five candidates, while ADI at 4.58 and
    # FIX at 4.59 never got a look; and two unactionable ADD rows sat at the front
    # of the queue pushing real candidates past the budget. A score that does not
    # decide anything is not a score.
    queued = 0
    for row in sorted(decisions, key=_queue_rank):
        if not _admissible(row):
            continue
        action = row.get("action")
        ticker = str(row.get("ticker") or "").upper()
        # Before the action filter, because a holding's decision is normally
        # HOLD and HOLD is filtered out below. A holding with no registered
        # conditions can never be invalidated — `breached_conditions` has
        # nothing to check — so it would sit in the book permanently
        # unfalsifiable. That is every position opened before conditions were
        # structured (CPRI, MU and Z as of 2026-08-05). Adopting tonight's is
        # weaker than a real pre-registration and is recorded as such, but
        # "checked against a rule written today" beats "never checked".
        # Adopted once: from then on the position has its own.
        if ticker in book.positions and not book.positions[ticker].kill_conditions:
            adopted = [c for c in (row.get("kill_conditions") or []) if isinstance(c, dict)]
            if adopted:
                book.positions[ticker].kill_conditions = adopted
                record("kill_conditions_adopted", ticker, action=action,
                       conditions=[c.get("label") for c in adopted],
                       reason="position predates structured kill conditions")
        if not ticker or action not in OPENING_ACTIONS + CLOSING_ACTIONS + TRIMMING_ACTIONS:
            continue
        held = ticker in book.positions
        if (action == INITIATE and held) or (action != INITIATE and not held):
            continue
        # A repeat trim on unmoved evidence is the committee re-discovering
        # yesterday's conclusion, not a new decision: CPRI went from full to
        # 1/32 in five sessions of TRIM_THESIS over a byte-identical packet.
        # Fires only when both sides carry a fundamentals date — an empty
        # stamp proves nothing either way. EXIT stays exempt: it is terminal,
        # and kill conditions can fire on data the fundamentals date never
        # reflects.
        if (action in TRIMMING_ACTIONS and held
                and str(row.get("fundamentals_asof") or "")
                and str(row.get("fundamentals_asof"))
                == book.positions[ticker].last_trim_fundamentals):
            record("queue_skipped", ticker, action=action,
                   reason="already trimmed on these fundamentals "
                          f"({row.get('fundamentals_asof')}); no new evidence")
            continue
        # Already queued is already decided. Re-queueing spends a slot to
        # rewrite an order that is unchanged — the prune above has already
        # cancelled it if today's decision disagrees — and rewriting it resets
        # `decided_bar`, which is what the entry expiry counts from.
        if ticker in book.pending:
            continue
        zone = None
        if action in OPENING_ACTIONS:
            if queued >= opening_budget:
                continue
            zone = (zones or {}).get(ticker)
            if zone is None:
                # No zone means no price this lane is willing to name, and the
                # poller is the only thing that fills openings now. Queueing it
                # anyway would be queueing an order nothing can ever execute.
                #
                # Only worth recording for a name this run actually screened. A
                # decision ledger read covers the whole day, so a partial run
                # would otherwise log a skip for every name it did not look at.
                if ticker in prices:
                    record("queue_skipped", ticker, action=action,
                           reason="no entry zone (too little history for sigma)")
                continue
            queued += 1
        bar = prices.get(ticker)
        book.pending[ticker] = PendingOrder(
            ticker, str(action), as_of, decided_bar=bar[0] if bar else "", zone=zone,
            priority_score=_float_or_none(row.get("priority_score")),
            kill_conditions=[c for c in (row.get("kill_conditions") or [])
                             if isinstance(c, dict)],
            fundamentals_asof=str(row.get("fundamentals_asof") or ""))
        record("queued", ticker, action=action, zone=zone)

    return book, events


def fill_opening(
    book: Book,
    order: PendingOrder,
    *,
    price: float,
    fill_date: str,
    as_of: str,
) -> tuple[Book, list[dict[str, Any]]]:
    """Open or add at `price`, enforcing the book's own caps and sizing.

    Public so the intraday poller calls it instead of copying it. Two
    implementations of position sizing in one paper book is how the numbers stop
    reconciling — and a copy that forgot `MAX_CONCURRENT` would put an eighth
    position in a book whose cap is derived from review capacity, or replace a
    held `Position` outright and discard its cost basis, `opened_date` and adds.
    """
    events: list[dict[str, Any]] = []

    def record(kind: str, **extra: Any) -> None:
        events.append(
            {"as_of_date": as_of, "event": kind, "ticker": order.ticker} | extra)

    ticker = order.ticker
    held = ticker in book.positions
    if (order.action == INITIATE and held) or (order.action == ADD and not held):
        record("fill_skipped", reason=f"{order.action} but held={held}",
               action=order.action, decided_date=order.decided_date)
        return book, events
    if order.action == INITIATE and len(book.positions) >= MAX_CONCURRENT:
        record("fill_skipped", reason=f"book full at {MAX_CONCURRENT}",
               action=order.action, decided_date=order.decided_date)
        return book, events
    if price <= 0:
        record("fill_skipped", reason=f"non-positive price {price}",
               action=order.action, decided_date=order.decided_date)
        return book, events
    # Sizing is against the original notional, so it does not compound with the
    # book's own performance. An opening takes the whole target weight; an add
    # takes only what is left below the per-name ceiling, measured on cost basis
    # rather than market value so a name cannot buy itself more room by falling.
    if held:
        room = book.notional * MAX_POSITION_WEIGHT - book.positions[ticker].cost_basis
    else:
        room = book.notional * TARGET_WEIGHT
    spend = min(room, book.cash)
    if spend <= 0:
        # Which constraint actually binds decides whether this order can ever
        # fill. No room is terminal: cost basis only falls on a trim, which
        # cannot happen between polls, so the ~20-minute poller re-skipped MU
        # 17 times on 2026-08-07 alone — and `queue` will not re-decide a name
        # while a pending exists, so the name was locked out of its own review
        # until entry expiry. Cancel it once instead.
        #
        # No cash is a deferral: an exit later in the same session frees cash.
        # The old code called both "at position ceiling" whenever the name was
        # held, which mislabelled a cash block on a held name as a size block.
        at_ceiling = room <= 0
        if at_ceiling:
            book.pending.pop(ticker, None)
        record("fill_skipped",
               reason="at position ceiling" if at_ceiling else "no cash",
               action=order.action, decided_date=order.decided_date,
               cancelled=at_ceiling)
        return book, events
    shares = spend / price
    book.cash -= spend
    if held:
        position = book.positions[ticker]
        position.shares += shares
        position.cost_basis += spend
        position.adds += 1
        record("add", price=price, fill_date=fill_date, shares=shares,
               spend=spend, decided_date=order.decided_date, zone=order.zone)
    else:
        book.positions[ticker] = Position(
            ticker=ticker, opened_date=order.decided_date, fill_date=fill_date,
            fill_price=price, shares=shares, cost_basis=spend,
            kill_conditions=list(order.kill_conditions),
        )
        record("open", price=price, fill_date=fill_date, shares=shares,
               spend=spend, decided_date=order.decided_date, zone=order.zone)
    book.pending.pop(ticker, None)
    return book, events


def _admissible(row: dict[str, Any]) -> bool:
    return row.get("admissible") is not False


def _queue_rank(row: dict[str, Any]) -> tuple[float, str]:
    """Highest priority first, ticker as a deterministic tiebreak.

    Negated because sorted() is ascending, and a missing score sorts last rather
    than first: a name the scorer could not rank must not outrank one it could.
    """
    score = row.get("priority_score")
    try:
        score = float(score)
    except (TypeError, ValueError):
        score = float("-inf")
    return (-score, str(row.get("ticker") or ""))


def _days_between(later: str, earlier: str) -> int:
    from datetime import date

    try:
        a = date(*(int(p) for p in later.split("-")))
        b = date(*(int(p) for p in earlier.split("-")))
    except (TypeError, ValueError):
        return 0
    return (a - b).days


def snapshot(
    book: Book,
    prices: dict[str, float],
    *,
    as_of: str,
    calendar: list[str] | None = None,
) -> dict[str, Any]:
    """What the page shows: the book marked to the latest close."""
    rows = []
    for ticker, position in sorted(book.positions.items()):
        mark = prices.get(ticker, _cost_mark(position))
        value = position.shares * mark
        rows.append({
            "ticker": ticker,
            "opened_date": position.opened_date,
            "fill_date": position.fill_date,
            "fill_price": position.fill_price,
            "shares": position.shares,
            "cost_basis": position.cost_basis,
            "mark": mark,
            "market_value": value,
            "unrealized": value - position.cost_basis,
            "unrealized_pct": (value / position.cost_basis - 1.0) if position.cost_basis else None,
            "weight": value / book.equity(prices) if book.equity(prices) else None,
            "held_days": _days_between(as_of, position.fill_date),
            "adds": position.adds,
        })
    # Openings no longer fill on the evening run, so a queue that shows nothing
    # is a lane that looks idle while it is in fact waiting. "Waiting" and
    # "stuck" have to be distinguishable without opening a file.
    waiting = []
    for ticker, order in sorted(book.pending.items()):
        zone = order.zone or {}
        mark = prices.get(ticker)
        low, high = zone.get("entry_low"), zone.get("entry_high")
        gap_pct = None
        if mark and high is not None:
            if low is not None and float(low) <= mark <= float(high):
                gap_pct = 0.0
            elif mark > float(high):
                gap_pct = mark / float(high) - 1.0
            elif low is not None:
                gap_pct = mark / float(low) - 1.0
        waiting.append({
            "ticker": ticker,
            "action": order.action,
            "decided_date": order.decided_date,
            "decided_bar": order.decided_bar,
            "entry_low": low,
            "entry_high": high,
            "demand": zone.get("demand"),
            "valuation_state": zone.get("valuation_state"),
            "sigma_capped": bool(zone.get("sigma_capped")),
            "mark": mark,
            "last_seen_price": order.last_seen_price,
            "last_seen_at": order.last_seen_at,
            "distance": order.last_distance,
            "distance_pct": gap_pct,
            "sessions_waited": _trading_days_between(
                sorted(calendar or []), order.decided_bar or order.decided_date, as_of),
            "expires_after": ENTRY_EXPIRY_TRADING_DAYS,
            "deferrals": order.deferrals,
        })

    equity = book.equity(prices)
    return {
        "available": True,
        "as_of": as_of,
        "notional": book.notional,
        "cash": book.cash,
        "equity": equity,
        "total_return_pct": equity / book.notional - 1.0 if book.notional else None,
        "realized_pnl": book.realized_pnl,
        "unrealized_pnl": sum(r["unrealized"] for r in rows),
        "slots_used": len(rows),
        "max_concurrent": MAX_CONCURRENT,
        "gross_exposure_pct": book.gross_exposure(prices) / equity if equity else None,
        "positions": rows,
        "waiting": waiting,
    }
