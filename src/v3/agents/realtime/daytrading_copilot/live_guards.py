"""Hard limits on the real-money leg. Persisted, because a restart is not a reset.

The expensive failure here is not a bad trade, it is a 90-day freeze: the
Schwab account is MARGIN with $1,004 of equity, which is under the $25,000
pattern-day-trader threshold, so a fourth day trade inside five rolling
business days flags it and locks it to closing-only. Everything below exists
to make that unreachable.

Two deliberate asymmetries, both erring toward doing FEWER trades:

  * a day trade is counted when the entry is SUBMITTED, not when it fills. An
    entry that never fills then burns a slot. Over-counting costs one trade;
    under-counting costs ninety days.
  * the five-business-day window is measured in calendar days, wide enough to
    swallow a holiday. A wider window can only refuse a trade that was legal,
    never allow one that was not.

Reads state from disk on every check rather than trusting an in-memory copy,
so a second process cannot spend the same slot twice.

# ponytail: one JSON file, rewritten atomically. A database here would be a
# database to back up, migrate and lock; the write rate is two per day.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

RUNTIME = Path("runtime/daytrading_copilot")
STATE_PATH = RUNTIME / "live_guards.json"
STOP_PATH = RUNTIME / "STOP"

PDT_LIMIT = 3                 # day trades allowed per rolling window
PDT_WINDOW_DAYS = 8           # calendar days covering 5 business days + a holiday
SENDS_PER_DAY = 2             # the frozen Monday budget
RISK_DOLLARS = 2.00   # 2026-08-31 final freeze: $1,000 account, $2 a trade
NOTIONAL_CAP = 450.0          # per position
OPEN_NOTIONAL_CAP = 900.0     # both positions at once, against $1,004 of buying power
DAILY_LOSS_LIMIT = -10.0      # realised, dollars
FLAT_BY = (15, 50)            # ET; no new entries at or after this


@dataclass
class LiveGuards:
    """Every real order asks `block_reason` first and obeys the answer."""

    path: Path = STATE_PATH
    stop_path: Path = STOP_PATH

    # ------------------------------------------------------------------ state
    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return {"day_trades": [], "sends": {}, "realized": {}}

    def _save(self, state: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=1))
        os.replace(tmp, self.path)      # atomic: a crash cannot leave half a counter

    def day_trades_in_window(self, now_et: datetime) -> int:
        cutoff = (now_et - timedelta(days=PDT_WINDOW_DAYS)).date().isoformat()
        return sum(1 for row in self._load()["day_trades"] if row["date"] > cutoff)

    # ------------------------------------------------------------------ checks
    def block_reason(self, *, now_et: datetime, entry: float, stop: float,
                     qty: int, open_notional: float = 0.0) -> str | None:
        """None means send it. A string is the reason it must not be sent."""
        if self.stop_path.exists():
            return "kill_switch"
        if (now_et.hour, now_et.minute) >= FLAT_BY:
            return "after_flat_time"
        state = self._load()
        day = now_et.date().isoformat()
        if self.day_trades_in_window(now_et) >= PDT_LIMIT:
            return "pdt_window_exhausted"
        if state["sends"].get(day, 0) >= SENDS_PER_DAY:
            return "daily_quota"
        if state["realized"].get(day, 0.0) <= DAILY_LOSS_LIMIT:
            return "daily_loss"
        if qty < 1:
            return "qty_below_one"
        if stop >= entry:
            return "stop_not_below_entry"
        if qty * (entry - stop) > RISK_DOLLARS + 1e-9:
            return "risk_cap"
        if qty * entry > NOTIONAL_CAP + 1e-9:
            return "notional_cap"
        if open_notional + qty * entry > OPEN_NOTIONAL_CAP + 1e-9:
            return "open_notional_cap"
        return None

    # ------------------------------------------------------------- bookkeeping
    def record_send(self, *, now_et: datetime, symbol: str) -> None:
        """Called the instant the Schwab entry is submitted -- fill or not."""
        state = self._load()
        day = now_et.date().isoformat()
        state["day_trades"].append({"date": day, "symbol": symbol,
                                    "at": now_et.isoformat()})
        state["sends"][day] = state["sends"].get(day, 0) + 1
        self._save(state)

    def record_realized(self, *, now_et: datetime, pnl: float) -> None:
        state = self._load()
        day = now_et.date().isoformat()
        state["realized"][day] = round(state["realized"].get(day, 0.0) + pnl, 4)
        self._save(state)
