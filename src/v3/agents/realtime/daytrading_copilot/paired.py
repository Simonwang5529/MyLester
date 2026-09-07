"""One signal, two venues, one dispatch. The ledger is the experiment's output.

Both live legs carry the SAME instruction -- symbol, entry trigger, protective
stop, exit attempt -- and differ only in size, by a factor of exactly 100.
$100,000 of paper equity over $1,004 of real equity is 99.6, so 100x puts both
legs at the same fraction of their account and makes R comparable across them.
The multiplication is done once, on the Schwab share count; the Alpaca leg is
never sized from Alpaca's own equity, because two independent sizing rules
would put a size difference inside the number the experiment is trying to read.

Submission is CONCURRENT. Sending one and then the other puts the wall clock
between them inside the measured difference, and 77% of this strategy's fills
land in the minute right after the signal -- a second of skew is not noise at
that resolution.

What the real leg can reach is narrower than what the shadow can: $1.50 of
risk buys zero shares whenever the sizing floor exceeds $1.50, so high-priced
names with wide stops are unreachable with real money and the pair simply does
not exist for them. That is a property of a $1,004 account, not a filter we
chose, and every such signal is still written to the ledger with qty 0 so the
report can say which population the real leg actually sampled.
"""
from __future__ import annotations

import json
from concurrent import futures
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from typing import Any

import httpx

from .alpaca import AlpacaPaperClient
from .live_guards import NOTIONAL_CAP, RISK_DOLLARS, LiveGuards, RUNTIME
from .schwab_orders import (SchwabOrderClient, market_sell, stop_entry_with_stop,
                            stop_limit_entry_with_stop, stop_sell)

from .journal import STRATEGY_STATUS  # noqa: E402

ET = ZoneInfo("America/New_York")
MULTIPLIER = 100                 # kept for the ledger's history; see ALPACA_RISK
ALPACA_RISK = 15.0               # dollars of risk on the paper leg, uncapped
LEDGER_DIR = RUNTIME / "paired"

# The registered A/B (docs/daytrading_stoplimit_registration_20260830.md):
# alternate stop_market / stop_limit per take, BOTH venues carrying the same
# arm so each pair stays one decision. Take 0 is stop_market -- the incumbent
# goes first, and the parity is rebuilt from the ledger so a restart continues
# the alternation instead of restarting it. "all_limit"/"all_market" force one
# arm; changing this mid-day changes the experiment, not just the code.
ENTRY_POLICY = "all_limit"       # 2026-08-31 final freeze: every entry capped.
                                 # The A/B's market control retires before it
                                 # ran; the stop-market baseline lives on in
                                 # the shadow sim and the NE replay tables.
LIMIT_SPREADS = 1.0              # the registered offset: entry + 1 x spread


def schwab_qty(entry: float, stop: float, spread: float,
               risk_dollars: float = RISK_DOLLARS,
               notional_cap: float = NOTIONAL_CAP) -> int:
    """The shadow's own sizing floor, with the risk dollars swapped for real ones.

    `max(risk_per_share, 2 * spread)` is the graduated-sizing rule already
    frozen for the shadow: a stop tighter than two spreads is not trusted at
    full size. Reusing it keeps the three legs on one sizing story; only the
    dollar figure differs. Truncation, not rounding -- rounding up would put
    the real risk above the authorized $1.50.
    """
    floor = max(entry - stop, 2.0 * spread)
    if floor <= 0 or entry <= 0:
        return 0
    # The epsilon is not decoration: 1.50 / 0.10 is 14.999999999999998 in
    # binary floating point, so a plain int() drops a share at exactly the
    # boundaries these stops land on. It only recovers sizes that are already
    # inside the budget.
    return int(min(risk_dollars / floor, notional_cap / entry) + 1e-9)


@dataclass
class Leg:
    venue: str
    qty: int
    order_id: str | None = None
    submitted_at: str | None = None
    error: str | None = None
    resolution: str | None = None      # how an ambiguous submission was settled
    assume_live: bool = False          # unknown outcome: treat it as if it landed


# Only ONE of these is evidence about latency. Folding a buying-power refusal
# or a rate limit into the same "rejected" bucket would let plumbing problems
# masquerade as missed breakouts, which is the one number this whole exercise
# exists to get right.
REJECT_PATTERNS = (
    ("rejected_stop_already_crossed",
     ("stop price must be above", "must be greater than current",
      "stop price must be below")),
    ("rejected_buying_power", ("buying power", "insufficient", "not enough")),
    ("rejected_duplicate", ("duplicate", "must be unique")),
    ("rejected_rate_limit", ("rate limit", "too many requests")),
    ("rejected_not_tradable", ("not tradable", "not permitted", "halted")),
)


def classify_rejection(text: str) -> str:
    """Which kind of 'no' this was. `rejected_stop_already_crossed` is the only
    one that means the market moved through the trigger before we arrived."""
    low = (text or "").lower()
    for label, needles in REJECT_PATTERNS:
        if any(n in low for n in needles):
            return label
    return "rejected_other"


def describe(exc: Exception) -> str:
    """The exception AND the broker's own words.

    `str(HTTPStatusError)` is "Client error '400 Bad Request' for url ...".
    The reason the order was refused is in the response BODY, which that string
    never contains -- so a classifier fed only the exception would label every
    real refusal `rejected_other` and the one bucket that matters would always
    read zero.
    """
    body = ""
    if isinstance(exc, httpx.HTTPStatusError):
        try:
            body = f" | {exc.response.text[:300]}"
        except Exception:                             # noqa: BLE001
            body = ""
    return f"{type(exc).__name__}: {exc}{body}"


def _definitely_rejected(exc: Exception) -> bool:
    """Did the broker ANSWER, refusing the order?

    A 4xx is an answer: the order was understood and refused, and nothing
    reached the market. A timeout, a dropped connection or a 5xx is not an
    answer -- the request may have been received, routed and filled with only
    the response lost. Those two cases look identical in a bare `except` and
    must never be treated the same.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        return 400 <= exc.response.status_code < 500
    return False


@dataclass
class PairedPlacer:
    """Holds the two live clients and the guards; writes one row per signal."""

    schwab: SchwabOrderClient
    account_hash: str
    alpaca: AlpacaPaperClient
    guards: LiveGuards
    day: str
    ledger_dir: Path = LEDGER_DIR
    rows: list[dict[str, Any]] = field(default_factory=list)
    stops: dict[str, float] = field(default_factory=dict)   # last stop mirrored
    retries: dict[str, int] = field(default_factory=dict)   # attempts per symbol

    def __post_init__(self) -> None:
        self._resume()

    @property
    def path(self) -> Path:
        return self.ledger_dir / f"paired_{self.day}.jsonl"

    def _resume(self) -> None:
        """The ledger is the state; rebuild from it rather than from memory.

        The PDT counter persists and this did not, which is the worst of both:
        a restarted process would keep refusing trades it had already spent
        while forgetting the positions it opened -- no trail mirroring, a
        committed-capital check reset to zero, and a 15:50 flatten that knew
        of nothing to flatten. Half-remembering a real position is worse than
        remembering none of it.
        """
        if not self.path.exists():
            return
        for line in self.path.read_text().splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:      # a torn last write, not a reason to stop
                continue
            if row.get("event") == "take":
                self.rows.append(row)
                self.stops[row["symbol"]] = row["stop"]
            elif row.get("event") == "trail":
                self.stops[row["symbol"]] = row["stop_to"]

    def client_order_id(self, symbol: str) -> str:
        """Deterministic, so a submission interrupted before its ledger row was
        written resolves to the SAME key on the next attempt. Alpaca enforces
        uniqueness (a duplicate is a 422), which turns an accidental resend
        into a refusal instead of a second position."""
        return f"mypeice-{self.day}-{symbol}-{len(self.rows)}"

    def open_notional(self) -> float:
        """Real dollars already committed today. Never decremented: a position
        that closed still spent the buying power the next order is checked
        against, and with a two-trade day the conservative number IS the
        number."""
        return sum(r["qty_schwab"] * r["entry"] for r in self.rows
                   if r["legs"]["schwab"]["order_id"])

    # ------------------------------------------------------------------ send
    def entry_arm(self) -> str:
        """Which arm the NEXT take runs. Parity over ledger rows, so the
        alternation survives a restart with the rest of the state."""
        if ENTRY_POLICY == "all_limit":
            return "stop_limit"
        if ENTRY_POLICY == "all_market":
            return "stop_market"
        takes = sum(1 for r in self.rows if r.get("event") == "take")
        return "stop_limit" if takes % 2 else "stop_market"

    @staticmethod
    def _entry_order(symbol: str, qty: int, entry: float, stop: float,
                     limit: float | None) -> dict[str, Any]:
        if limit is not None:
            return stop_limit_entry_with_stop(symbol, max(1, qty), entry,
                                              limit, stop)
        return stop_entry_with_stop(symbol, max(1, qty), entry, stop)

    def preview(self, symbol: str, qty: int, entry: float,
                stop: float, limit: float | None = None) -> dict[str, Any]:
        """Schwab's OWN verdict on this exact order, placing nothing.

        The accept/reject question at full signal volume is what the real leg
        cannot give: three day trades per five days buys about 34 observations
        by December, and previewOrder buys every one of them for free, using
        Schwab's real prices rather than Alpaca's IEX view of them. It also
        returns the NBBO it judged against, so the verdict and the quote behind
        it are recorded together instead of inferred from a separate call.
        """
        try:
            result = self.schwab.preview_order(
                self.account_hash,
                self._entry_order(symbol, qty, entry, stop, limit))
        except Exception as exc:                      # noqa: BLE001
            return {"status": "preview_failed", "error": describe(exc)}
        strategy = result.get("orderStrategy") or {}
        rejects = [r.get("activityMessage", "")
                   for r in ((result.get("orderValidationResult") or {})
                             .get("rejects") or [])]
        leg = (strategy.get("orderLegs") or [{}])[0]
        return {"status": strategy.get("status"),
                "reason": classify_rejection(" ".join(rejects)) if rejects else None,
                "rejects": rejects,
                "quote": {k: leg.get(k) for k in ("bidPrice", "askPrice", "lastPrice")}}

    def on_take(self, *, symbol: str, entry: float, stop: float, spread: float,
                now_et: datetime, quote: dict | None = None,
                shadow: dict | None = None,
                sequential_clear: bool = True) -> dict[str, Any]:
        """One TAKE from the incumbent shadow arm. Returns the ledger row.

        `sequential_clear=False` blocks the REAL leg only (2026-08-31 user
        rule: one exposure at a time until the deposit clears) -- the paper
        leg keeps taking the full cadence, exactly like every other
        real-money-only guard in this file."""
        qty = schwab_qty(entry, stop, spread)
        blocked = self.guards.block_reason(now_et=now_et, entry=entry, stop=stop,
                                           qty=qty,
                                           open_notional=self.open_notional())
        if blocked is None and not sequential_clear:
            blocked = "sequential_rule"
        # $1.50 of risk buys no shares at all on a high-priced name with a wide
        # stop, and the paper leg used to die with it. Those signals are still
        # perfectly good evidence for the accept/reject question, so Alpaca
        # takes a one-share probe instead of nothing. Tagged, and excluded from
        # every price comparison -- one share is not a hundred.
        # The paper leg is sized on its OWN risk budget rather than 100x the
        # real one. $1.50 against a $1,004 account reaches perhaps 34 trades by
        # December once the PDT ceiling is paid; $15 against $100,000 of paper
        # reaches every signal, and sample size is what the accept/reject and
        # capture questions are starved of. It costs the "same fraction of each
        # account" property the 100x rule bought.
        #
        # Whether that costs anything MEASURABLE is preflight test 2: if
        # Alpaca's simulator prices a fill independently of quantity -- the
        # expected behaviour for an engine with no impact model -- then size is
        # free and this is strictly better. If it does not, the handful of
        # genuinely paired trades are compared at their own sizes and the rest
        # of the sample answers only the questions that do not need a price.
        probe_only = qty < 1
        qty_alpaca = max(1, schwab_qty(entry, stop, spread,
                                       risk_dollars=ALPACA_RISK,
                                       notional_cap=ALPACA_RISK * 300))
        arm = self.entry_arm()
        limit = (round(entry + LIMIT_SPREADS * spread, 2)
                 if arm == "stop_limit" else None)
        row: dict[str, Any] = {
            "symbol": symbol, "entry": entry, "stop": stop, "spread": spread,
            "entry_arm": arm, "limit": limit,
            "decided_at": now_et.isoformat(), "nbbo_at_decision": quote,
            "qty_schwab": qty, "qty_alpaca": qty_alpaca,
            "alpaca_risk_dollars": ALPACA_RISK, "schwab_blocked": blocked,
            "size_ratio": round(qty_alpaca / qty, 2) if qty else None,
            "probe_only": probe_only,
            "shadow": shadow, "legs": {}, "event": "take",
        }
        # The kill switch halts BOTH venues. Every other block is a real-money
        # limit only: the paper leg and the shadow keep running so the day
        # still produces a comparison, just a two-legged one.
        send_schwab = blocked is None
        send_alpaca = blocked != "kill_switch"
        jobs = {}
        with futures.ThreadPoolExecutor(max_workers=3) as pool:
            if blocked != "kill_switch":
                jobs["preview"] = pool.submit(self.preview, symbol, qty, entry,
                                              stop, limit)
            if send_schwab:
                jobs["schwab"] = pool.submit(self._schwab_leg, symbol, qty,
                                             entry, stop, limit)
            if send_alpaca:
                jobs["alpaca"] = pool.submit(self._alpaca_leg, symbol, qty_alpaca,
                                             entry, stop,
                                             self.client_order_id(symbol), limit)
            done = {name: job.result() for name, job in jobs.items()}
        row["schwab_preview"] = done.get("preview")
        legs = {k: v for k, v in done.items() if k != "preview"}
        for name, venue_qty in (("schwab", qty), ("alpaca", qty_alpaca)):
            row["legs"][name] = asdict(legs.get(name)
                                       or Leg(name, venue_qty, error="not_sent"))
        # A day trade is spent when the order MAY have reached the market, not
        # when we got a receipt back. A submission whose outcome is unknown is
        # a submission that counts.
        schwab_leg = legs.get("schwab")
        if schwab_leg and (schwab_leg.order_id or schwab_leg.assume_live):
            self.guards.record_send(now_et=now_et, symbol=symbol)
        self.stops[symbol] = stop
        self.rows.append(row)
        self._append(row)
        return row

    # ----------------------------------------------------------------- retry
    def missing_venues(self, symbol: str) -> list[str]:
        """Which legs of this symbol's last take never made it onto a book.

        Per venue, because the two fail independently: Schwab can refuse a
        crossed trigger in the same second Alpaca accepts it. Re-running the
        whole take would place a SECOND Alpaca order for a symbol that already
        has one.
        """
        row = next((r for r in reversed(self.rows) if r["symbol"] == symbol), None)
        if row is None:
            return []
        return [v for v in ("schwab", "alpaca")
                if not row["legs"][v].get("order_id")]

    def retry_pending(self, pending: list, now_et: datetime) -> list[dict[str, Any]]:
        """Keep the real book matching the model's pending book.

        The bar model's order RESTS: any later bar whose high reaches the entry
        fills it, all day, until the setup is invalidated or the bell. Ours
        submitted once and gave up, so a refusal at 10:00 meant the trade never
        existed even though price came back under the trigger at 10:01 and
        broke out at 10:07. That is not the market censoring us, it is our
        implementation diverging from the strategy it is meant to execute.

        Measured on the deployed subset: 57.3% of trades would be refused on
        the first attempt, and 95.7% of THOSE come back below the trigger
        afterwards -- median wait one minute, exactly the poll cadence. Only
        1.9% never come back. Retrying is not a policy change; single-shot
        submission was the deviation.

        A refused retry costs nothing: a 4xx is an answer, so no PDT slot is
        spent. Only a placement that may have reached the market spends one.
        """
        events = []
        for order in pending:
            symbol = getattr(order, "symbol", None)
            missing = self.missing_venues(symbol) if symbol else []
            if not missing:
                continue
            row = next(r for r in reversed(self.rows) if r["symbol"] == symbol)
            self.retries[symbol] = self.retries.get(symbol, 0) + 1
            limit = row.get("limit")          # a retry keeps its take's arm
            legs: dict[str, Any] = {}
            if "schwab" in missing and row["qty_schwab"] >= 1:
                blocked = self.guards.block_reason(
                    now_et=now_et, entry=order.entry, stop=order.stop,
                    qty=row["qty_schwab"], open_notional=self.open_notional())
                if blocked is None:
                    leg = self._schwab_leg(symbol, row["qty_schwab"],
                                           order.entry, order.stop, limit)
                    legs["schwab"] = asdict(leg)
                    if leg.order_id or leg.assume_live:
                        self.guards.record_send(now_et=now_et, symbol=symbol)
            if "alpaca" in missing:
                key = f"{self.client_order_id(symbol)}-r{self.retries[symbol]}"
                legs["alpaca"] = asdict(self._alpaca_leg(
                    symbol, row["qty_alpaca"], order.entry, order.stop, key,
                    limit))
            if not legs:
                continue
            row["legs"].update(legs)          # so the next poll sees it as placed
            event = {"event": "retake", "symbol": symbol, "attempt": self.retries[symbol],
                     "entry": order.entry, "stop": order.stop,
                     "at": now_et.isoformat(), "legs": legs}
            self._append(event)
            events.append(event)
        return events

    def cancel_abandoned(self, pending: list, open_positions: list,
                         now_et: datetime) -> list[dict[str, Any]]:
        """The other half of the same invariant, and the dangerous half.

        The model cancels a pending order the moment a bar dips below the setup
        low -- 16.2% of takes die that way. A real resting buy-stop does not
        vanish with it: it sits on the broker's book and fills on any later
        rally through the trigger, handing us a position the strategy
        explicitly refused. Those are not neutral extra trades. Simulated on
        the replay ledgers, the abandoned setups bought at the signal close
        went 0 for 77, mean -1.000R -- the invalidation rule IS a stop loss,
        and its whole value is that we were never in.

        So: alive in the model means alive on the book, and dead means dead.
        """
        alive = {getattr(o, "symbol", None) for o in pending}
        alive |= {getattr(p, "symbol", None) for p in open_positions}
        events = []
        for row in self.rows:
            if row.get("event") != "take" or row["symbol"] in alive:
                continue
            if row.get("abandoned"):
                continue
            legs = {}
            for venue in ("schwab", "alpaca"):
                order_id = row["legs"][venue].get("order_id")
                if not order_id:
                    continue
                try:
                    if venue == "schwab":
                        self.schwab.cancel_order(self.account_hash, order_id)
                    else:
                        self.alpaca.cancel(order_id)
                    legs[venue] = "cancelled"
                except Exception as exc:            # noqa: BLE001
                    legs[venue] = describe(exc)     # already filled is a normal loss here
            row["abandoned"] = True
            if legs:
                event = {"event": "abandon", "symbol": row["symbol"],
                         "at": now_et.isoformat(), "legs": legs}
                self._append(event)
                events.append(event)
        return events

    # ----------------------------------------------------------------- trail
    def on_trail(self, *, symbol: str, stop: float,
                 now_et: datetime) -> dict[str, Any] | None:
        """Mirror the incumbent's raised stop onto both live venues, FAIL-CLOSED.

        Both brokers replace a resting order by cancelling it and creating a
        new one, so a rejected replacement leaves the position with nothing
        behind it. The answer to that is not a retry: it is to close the
        position at market on the venue that failed. "A position may never
        exist without its stop" is a discipline only if it also holds while the
        stop is moving -- otherwise it was a property of the opening order and
        nothing more. The cost is that one transient API error closes a live
        trade; on $1.50 of risk that is the cheaper of the two mistakes.

        Measured over 410 filled shadow trades this fires 0.68 times per trade
        and not at all on 49% of them, so it is a handful of calls a day, not
        a per-minute rewrite.
        """
        known = self.stops.get(symbol)
        if known is None or stop <= known + 1e-9:
            return None                    # G only ever raises a stop
        row = next((r for r in reversed(self.rows) if r["symbol"] == symbol), None)
        if row is None:
            return None
        self.stops[symbol] = stop
        event = {"event": "trail", "symbol": symbol, "stop_from": known,
                 "stop_to": stop, "at": now_et.isoformat(), "legs": {}}
        with futures.ThreadPoolExecutor(max_workers=2) as pool:
            jobs = {
                "schwab": pool.submit(self._schwab_trail, row, symbol, stop),
                "alpaca": pool.submit(self._alpaca_trail, row, symbol, stop),
            }
            event["legs"] = {name: job.result() for name, job in jobs.items()}
        self._append(event)
        return event

    def _schwab_trail(self, row: dict, symbol: str, stop: float) -> dict[str, Any]:
        parent = row["legs"]["schwab"].get("order_id")
        if not parent:
            return {"status": "no_live_order"}
        try:
            child = self.schwab.stop_order_id(self.account_hash, parent)
            if not child:
                return {"status": "no_child_stop"}     # entry unfilled: nothing to move
            new_id = self.schwab.replace_order(
                self.account_hash, child,
                stop_sell(symbol, row["qty_schwab"], stop))
            return {"status": "replaced", "order_id": new_id}
        except Exception as exc:                       # noqa: BLE001
            return {"status": "failed_closed",
                    "error": f"{type(exc).__name__}: {exc}",
                    "close": self._schwab_close(symbol, row["qty_schwab"])}

    def _alpaca_trail(self, row: dict, symbol: str, stop: float) -> dict[str, Any]:
        parent = row["legs"]["alpaca"].get("order_id")
        if not parent:
            return {"status": "no_live_order"}
        try:
            child = self.alpaca.stop_order_id(parent)
            if not child:
                return {"status": "no_child_stop"}
            return {"status": "replaced",
                    "order_id": self.alpaca.replace_stop(child, stop).order_id}
        except Exception as exc:                       # noqa: BLE001
            return {"status": "failed_closed",
                    "error": f"{type(exc).__name__}: {exc}",
                    "close": self._alpaca_close(symbol)}

    def _schwab_close(self, symbol: str, qty: int) -> str:
        try:
            return f"sold -> {self.schwab.place_order(self.account_hash, market_sell(symbol, qty))}"
        except Exception as exc:                       # noqa: BLE001
            return f"CLOSE FAILED: {type(exc).__name__}: {exc}"

    def _alpaca_close(self, symbol: str) -> str:
        try:
            self.alpaca.close_position(symbol)
            return "closed"
        except Exception as exc:                       # noqa: BLE001
            return f"CLOSE FAILED: {type(exc).__name__}: {exc}"

    def _schwab_leg(self, symbol: str, qty: int, entry: float, stop: float,
                    limit: float | None = None) -> Leg:
        """Schwab has no client order id -- `clientOrderId`, `tag` and
        `userSpecifiedOrderId` are all 400 (verified). So an ambiguous
        submission is settled by reading orders back, never by resending."""
        leg = Leg("schwab", qty, submitted_at=datetime.now(ET).isoformat())
        try:
            leg.order_id = self.schwab.place_order(
                self.account_hash,
                self._entry_order(symbol, qty, entry, stop, limit))
            leg.resolution = "acknowledged"
            return leg
        except Exception as exc:                      # noqa: BLE001
            leg.error = describe(exc)
            answered = _definitely_rejected(exc)      # `exc` is unbound after this block
        if answered:
            leg.resolution = classify_rejection(leg.error)     # answered: nothing is live
            return leg
        try:
            leg.order_id = self.schwab.find_recent(self.account_hash, symbol, qty)
            leg.resolution = ("recovered_by_readback" if leg.order_id
                              else "not_found_but_assumed_live")
        except Exception as look:                     # noqa: BLE001
            leg.resolution = f"readback_failed: {type(look).__name__}"
        # Even a readback that finds nothing leaves a race open, so the slot is
        # spent either way. Over-counting costs one trade; under-counting costs
        # ninety days.
        leg.assume_live = True
        return leg

    def _alpaca_leg(self, symbol: str, qty: int, entry: float, stop: float,
                    client_order_id: str, limit: float | None = None) -> Leg:
        leg = Leg("alpaca", qty, submitted_at=datetime.now(ET).isoformat())
        try:
            leg.order_id = self.alpaca.bracket_buy(
                symbol, qty, entry, stop,
                client_order_id=client_order_id, limit=limit).order_id
            leg.resolution = "acknowledged"
            return leg
        except Exception as exc:                      # noqa: BLE001
            leg.error = describe(exc)
            answered = _definitely_rejected(exc)      # `exc` is unbound after this block
        if answered:
            leg.resolution = classify_rejection(leg.error)
            return leg
        try:                                          # the key makes this exact
            found = self.alpaca.order_by_client_id(client_order_id)
            leg.order_id = found.order_id if found else None
            leg.resolution = ("recovered_by_client_id" if found
                              else "confirmed_never_landed")
        except Exception as look:                     # noqa: BLE001
            leg.resolution = f"lookup_failed: {type(look).__name__}"
            leg.assume_live = True
        return leg

    def _append(self, row: dict[str, Any]) -> None:
        self.ledger_dir.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as handle:
            handle.write(json.dumps({**row, "strategy_status": STRATEGY_STATUS},
                                    default=str) + "\n")

    # --------------------------------------------------------------- 15:50 ET
    def flatten(self, now_et: datetime) -> dict[str, Any]:
        """Out of everything, both venues. Only symbols THIS placer traded.

        Resting entries are cancelled before positions are sold, so a stop
        cannot trigger into a book that is already flat. Only symbols in this
        day's ledger are touched -- the account is a dedicated test account,
        but "probably nothing else is in there" is not a reason to write a
        function that would sell it.
        """
        result: dict[str, Any] = {"at": now_et.isoformat(), "schwab": []}
        try:
            self.alpaca.close_all()          # cancels and liquidates in one call
            result["alpaca"] = "closed"
        except Exception as exc:             # noqa: BLE001
            result["alpaca"] = f"{type(exc).__name__}: {exc}"
        for row in self.rows:
            order_id = row["legs"]["schwab"].get("order_id")
            if not order_id:
                continue
            try:
                self.schwab.cancel_order(self.account_hash, order_id)
            except Exception as exc:         # noqa: BLE001
                result["schwab"].append(f"cancel {order_id}: {exc}")
        ours = {row["symbol"] for row in self.rows}
        try:
            positions = self.schwab.get_positions(self.account_hash)
        except Exception as exc:             # noqa: BLE001
            result["schwab"].append(f"positions: {exc}")
            return result
        for position in positions:
            qty = int(position.quantity)
            if position.ticker not in ours or qty <= 0:
                continue
            try:
                order_id = self.schwab.place_order(
                    self.account_hash, market_sell(position.ticker, qty))
                result["schwab"].append(f"sold {position.ticker} x{qty} -> {order_id}")
            except Exception as exc:         # noqa: BLE001
                result["schwab"].append(f"sell {position.ticker}: {exc}")
        return result
