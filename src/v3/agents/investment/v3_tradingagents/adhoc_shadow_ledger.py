"""A second, isolated paper book for tickers the user explicitly tracks out of
an ad-hoc swing committee run.

This never touches `v3_daily_decisions.json`, `shadow_positions.json`, or the
zone-entry queue the real lane consumes (`zone_entry_queue.json`) — those
carry the account's actual capital caps (single-name %, max new buys/day),
and an ad-hoc pick competing for that capacity was explicitly ruled out. This
ledger has no caps: it exists purely to answer "if I'd acted on this ad-hoc
read, would it have filled, and how would it be doing" for names the user
picked, not for every ticker anyone ever ran through the committee for
curiosity — recording is opt-in (`track=True` on the ad-hoc call).

Three buckets, one file:

    watching: ticker -> {entry_low, entry_high, stop, target, added_at,
                          pending_exit (bool)}
    open:     ticker -> {entry_low, entry_high, stop, target, fill_price,
                          opened_at, mark, mark_at}
    closed:   [{...open fields..., exit_price, exit_reason, closed_at}]

`scripts/adhoc_shadow_ledger_daily_check.py` is the only writer once a ticker
is recorded: it moves watching -> open on a zone cross and open -> closed on
a stop/target/committee-exit, once a day, against a live quote.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[5]
DEFAULT_LEDGER_PATH = _REPO_ROOT / "runtime" / "swing" / "adhoc_shadow_ledger.json"


def ledger_path() -> Path:
    return Path(os.getenv("MYPEICE_ADHOC_SHADOW_LEDGER", str(DEFAULT_LEDGER_PATH)))


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return None


def _write_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def read_ledger(path: Path | None = None) -> dict[str, Any]:
    payload = _read_json(path or ledger_path())
    if not isinstance(payload, dict):
        return {"watching": {}, "open": {}, "closed": []}
    payload.setdefault("watching", {})
    payload.setdefault("open", {})
    payload.setdefault("closed", [])
    return payload


def record_adhoc_decision(
    ticker: str,
    swing_decision: dict[str, Any],
    lane_decision: str,
    *,
    now_iso: str,
    path: Path | None = None,
    today_session: dict[str, Any] | None = None,
) -> str | None:
    """Add or update this ticker from a tracked ad-hoc swing run.

    Returns the bucket the ticker ended up in ("watching", "open" pending-exit,
    "rejected_stop_already_breached", or None for "nothing to record"). A
    decision with no entry zone and no exit signal is not an omission — most
    NO_TRADE/HOLD reads have nothing to watch, same as the real lane's own
    `_zones_from_decisions` skip.

    `today_session` (the packet's live intraday summary, when the run used
    `live_intraday`) guards against a real failure mode: the committee's
    prose can correctly read the live tape while its final numeric stop
    still gets synthesized from a different analyst's proposal than the one
    that set the entry zone (2026-08-05 PBF: entry 64.10-64.25, stop 63.35,
    while today's intraday low had already printed 62.955 — the stop had
    already been breached before the position would even exist). A stop
    that today's tape already crossed protects nothing; recording it as
    "watching" would track a trade whose own risk control already failed.
    """
    ticker = ticker.upper()
    ledger = read_ledger(path)
    watching = ledger["watching"]
    open_book = ledger["open"]

    if lane_decision == "SELL" or str(swing_decision.get("action") or "").startswith("EXIT"):
        # An exit read on a name we're tracking: don't guess a price here,
        # the daily check has the live quote. Watching-only entries with no
        # position yet just drop — there is nothing to exit from.
        if ticker in open_book:
            open_book[ticker]["pending_exit"] = True
            _write_atomic(path or ledger_path(), ledger)
            return "open"
        watching.pop(ticker, None)
        _write_atomic(path or ledger_path(), ledger)
        return None

    low = swing_decision.get("entry_low")
    high = swing_decision.get("entry_high")
    if low is None or high is None:
        return None

    stop = swing_decision.get("stop_price")
    if stop is not None and today_session:
        seen_prices = [p for p in (today_session.get("low"), today_session.get("last")) if p is not None]
        if seen_prices and min(seen_prices) <= float(stop):
            watching.pop(ticker, None)
            _write_atomic(path or ledger_path(), ledger)
            return "rejected_stop_already_breached"

    entry = watching.get(ticker, {})
    entry.update(
        {
            "entry_low": float(low),
            "entry_high": float(high),
            "stop": stop,
            "target": swing_decision.get("target_price"),
            "added_at": entry.get("added_at", now_iso),
            "updated_at": now_iso,
        }
    )
    watching[ticker] = entry
    _write_atomic(path or ledger_path(), ledger)
    return "watching"
