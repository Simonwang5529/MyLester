"""EX005 v0.2: event-time paired options observer (0.50Δ vs 0.65Δ, same expiry).

Frozen design (experiments/EX005_option_delta_ab.yaml, 2026-08-08): a 60-second
observer scans the append-only equity trade log; a new BUY fill triggers ONE
chain call from which both arms are picked out of the SAME response and the
SAME expiration; a new SELL fill triggers one exit snapshot for the two stored
contracts. Primary outcome is the crossable proxy ROC = exit_bid/entry_ask - 1.

Pairing contract, enforced here rather than in analysis:
  - both legs share expiration, entry snapshot, and exit snapshot;
  - the two target deltas must resolve to distinct contracts;
  - a leg without a legal bid/ask makes the whole pair incomplete — no fill-in;
  - entry/exit snapshot skew and quote age beyond 120s mark the capture, and
    the evaluation gate (>=30 complete pairs, >=90% capture coverage) reads
    those marks; nothing is silently dropped.

The v0.1 daily ledger (options_shadow_ledger.py, 15:50 ET) keeps running as
descriptive telemetry; its rows never join this confirmatory cohort.

This module is pure logic over dicts; all I/O lives in
scripts/options_ab_observer.py, the ledger's only writer.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from v3.agents.investment.layer2_data_sources import _flatten_option_map, _option_mid

from .adhoc_shadow_ledger import _read_json, _write_atomic  # noqa: F401  (re-export for the script)

MIN_DTE_DAYS = 21
MAX_DTE_DAYS = 75
TARGET_DELTAS = (0.50, 0.65)
MAX_SKEW_SECONDS = 120.0
CAPTURED = "CAPTURED"


def empty_ledger() -> dict[str, Any]:
    return {"cursor": None, "pending_open": {}, "open": {}, "pending_exit": {}, "closed": []}


def read_ledger(path) -> dict[str, Any]:
    payload = _read_json(path)
    if not isinstance(payload, dict):
        return empty_ledger()
    for key, default in empty_ledger().items():
        payload.setdefault(key, default)
    return payload


def scan_trade_events(ledger: dict[str, Any], trade_rows: list[dict[str, Any]]) -> bool:
    """Fold new BUY/SELL fills into pending_open / pending_exit. True if changed.

    First run only sets the cursor: an event-time capture cannot be performed
    retroactively, so history is out of scope by construction.

    The cursor counts CONSUMED ROWS, not timestamps. A timestamp cursor drops
    every event that shares a second with one already folded in — the trade log
    has four such groups already (2026-07-09 BEAM SELL + AMD BUY among them),
    so an equity BUY simultaneous with any other fill would never be observed.
    Sorting is stable and the log is append-only, so `rows[cursor:]` is exactly
    the unprocessed tail.
    # ponytail: a truncated/rotated log makes the cursor over-count, which
    # captures nothing rather than double-capturing; revisit if the log rotates.
    """
    rows = sorted(
        (r for r in trade_rows if r.get("timestamp") and r.get("ticker")),
        key=lambda r: str(r["timestamp"]),
    )
    if not isinstance(ledger["cursor"], int):
        ledger["cursor"] = len(rows)
        return True
    consumed = int(ledger["cursor"])
    changed = False
    for row in rows[consumed:]:
        ledger["cursor"] = int(ledger["cursor"]) + 1
        changed = True
        ticker = str(row["ticker"]).upper()
        ts = str(row["timestamp"])
        side = str(row.get("side") or "").upper()
        event = {
            "equity_event_at": ts,
            "equity_price": row.get("simulated_fill_price"),
            "equity_reason": row.get("exit_reason") or row.get("entry_source"),
        }
        if side == "BUY":
            # An add to an already-open observation keeps the original pair.
            if ticker not in ledger["open"] and ticker not in ledger["pending_open"]:
                ledger["pending_open"][ticker] = event
        elif side == "SELL":
            if ticker in ledger["pending_open"]:
                del ledger["pending_open"][ticker]  # round-tripped before capture
            elif ticker in ledger["open"] and ticker not in ledger["pending_exit"]:
                ledger["pending_exit"][ticker] = event
    return changed


def _float(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out else None


def _leg(contract_row: dict[str, Any], target_delta: float, now: datetime) -> dict[str, Any]:
    c = contract_row["option"]
    bid, ask = _float(c.get("bid")), _float(c.get("ask"))
    mid = _option_mid(c)
    quote_ms = _float(c.get("quoteTimeInLong"))
    quote_age = (
        max(0.0, now.timestamp() - quote_ms / 1000.0) if quote_ms and quote_ms > 0 else None
    )
    return {
        "option_symbol": c.get("symbol"),
        "strike": contract_row["strike"],
        "expiration": contract_row["expiration"],
        "target_delta": target_delta,
        "delta": _float(c.get("delta")),
        "gamma": _float(c.get("gamma")),
        "theta": _float(c.get("theta")),
        "vega": _float(c.get("vega")),
        "iv": _float(c.get("volatility")),
        "bid": bid,
        "ask": ask,
        "mid": mid,
        "spread_pct": round((ask - bid) / mid, 4) if bid is not None and ask and mid else None,
        "quote_age_seconds": round(quote_age, 1) if quote_age is not None else None,
        "open_interest": _float(c.get("openInterest")),
        "volume": _float(c.get("totalVolume")),
    }


def leg_problem(leg: dict[str, Any]) -> str | None:
    """Why this leg is not a legal quote, or None. Used on BOTH entry and exit.

    An absent quote timestamp is a problem, not a pass. The frozen pairing rule
    is "quote age <= 120s"; a leg with no timestamp cannot be shown to satisfy
    it, and a check that silently accepts unknown freshness is the same
    unfailable check the packet's PIT blockers were rewritten to remove. It
    gets its own reason string so a systematic vendor gap shows up in the
    ledger as `no_quote_timestamp` rather than as a mysterious low capture rate.
    """
    if leg["bid"] is None or leg["bid"] <= 0:
        return "no_legal_bid"
    if leg["ask"] is None or leg["ask"] <= 0 or leg["ask"] < leg["bid"]:
        return "no_legal_ask"
    if leg["quote_age_seconds"] is None:
        return "no_quote_timestamp"
    if leg["quote_age_seconds"] > MAX_SKEW_SECONDS:
        return "stale_quote"
    return None


def legs_problem(legs: dict[str, dict[str, Any]] | None) -> str | None:
    """First illegality across a whole pair, or None. Either leg kills the pair."""
    if not legs:
        return "missing_legs"
    for leg in legs.values():
        problem = leg_problem(leg)
        if problem:
            return f"{problem}:{leg.get('option_symbol')}"
    return None


def pick_delta_pair(
    chain: dict[str, Any], *, today: date, now: datetime
) -> tuple[dict[str, Any] | None, str | None]:
    """(pair, None) on success, (None, reason) when no legal pair exists.

    One expiration for both legs: the nearest one at or past MIN_DTE with at
    least one usable contract. Delta comes from the same chain response, so
    both legs share one snapshot instant by construction.
    """
    underlying = _float(chain.get("underlyingPrice"))
    if not underlying or underlying <= 0:
        return None, "no_underlying_price"
    min_exp = (today + timedelta(days=MIN_DTE_DAYS)).isoformat()
    max_exp = (today + timedelta(days=MAX_DTE_DAYS)).isoformat()
    rows = [
        r
        for r in _flatten_option_map(chain.get("callExpDateMap") or {})
        if min_exp <= r["expiration"] <= max_exp
        # -999 is Schwab's null; a call's delta lives in (0, 1)
        and (d := _float(r["option"].get("delta"))) is not None
        and 0.02 < d < 0.98
    ]
    if not rows:
        return None, "no_contracts_with_delta_in_window"
    expiration = min(r["expiration"] for r in rows)
    in_exp = [r for r in rows if r["expiration"] == expiration]
    legs: dict[str, dict[str, Any]] = {}
    for target in TARGET_DELTAS:
        pick = min(in_exp, key=lambda r: abs(_float(r["option"].get("delta")) - target))
        legs[f"{target:.2f}"] = _leg(pick, target, now)
    if legs["0.50"]["option_symbol"] == legs["0.65"]["option_symbol"]:
        return None, "targets_resolve_to_same_contract"
    problem = legs_problem(legs)
    if problem:
        return None, problem
    dte = (date.fromisoformat(expiration) - today).days
    return {
        "expiration": expiration,
        "dte_at_entry": dte,
        "underlying_mark": round(underlying, 4),
        "legs": legs,
    }, None


def skew_seconds(equity_event_at: str, snapshot_at: datetime) -> float | None:
    try:
        event = datetime.fromisoformat(str(equity_event_at))
    except ValueError:
        return None
    if event.tzinfo is None:
        event = event.replace(tzinfo=timezone.utc)
    return abs((snapshot_at - event).total_seconds())


def capture_status(skew: float | None) -> tuple[str, str | None]:
    if skew is None:
        return "UNKNOWN_SKEW", "equity timestamp unparseable"
    if skew > MAX_SKEW_SECONDS:
        return "EXCEEDED_SKEW", f"snapshot {skew:.0f}s after equity event (> {MAX_SKEW_SECONDS:.0f}s)"
    return CAPTURED, None


def leg_roc_crossed(entry_leg: dict[str, Any], exit_leg: dict[str, Any]) -> float | None:
    """Crossable proxy: buy the entry ask, sell the exit bid. The frozen primary."""
    entry_ask, exit_bid = _float(entry_leg.get("ask")), _float(exit_leg.get("bid"))
    if not entry_ask or entry_ask <= 0 or exit_bid is None:
        return None
    return round(exit_bid / entry_ask - 1.0, 6)


def leg_roc_mid(entry_leg: dict[str, Any], exit_leg: dict[str, Any]) -> float | None:
    entry_mid, exit_mid = _float(entry_leg.get("mid")), _float(exit_leg.get("mid"))
    if not entry_mid or entry_mid <= 0 or exit_mid is None:
        return None
    return round(exit_mid / entry_mid - 1.0, 6)


def pair_capture_status(row: dict[str, Any]) -> tuple[str, str | None]:
    """Is this closed row a complete pair? One rule, one place, both snapshots.

    Written as a function rather than inline at the write site because the
    first version stamped CAPTURED whenever no ROC was None — and an exit leg
    quoted at bid=0 produces ROC = -100%, which is not None. A pair is complete
    only if BOTH snapshots were legal quotes inside the skew budget; anything
    else is INCOMPLETE_PAIR and stays out of the confirmatory cohort.
    """
    entry_problem = legs_problem(row.get("legs"))
    if entry_problem:
        return "INCOMPLETE_PAIR", f"entry {entry_problem}"
    exit_problem = legs_problem(row.get("exit_legs"))
    if exit_problem:
        return "INCOMPLETE_PAIR", f"exit {exit_problem}"
    for side in ("entry_capture_status", "exit_capture_status"):
        if row.get(side) != CAPTURED:
            return "INCOMPLETE_PAIR", f"{side}={row.get(side)}: {row.get(side.replace('status', 'reason'))}"
    roc = row.get("roc_crossed") or {}
    if set(roc) != {f"{d:.2f}" for d in TARGET_DELTAS} or any(v is None for v in roc.values()):
        return "INCOMPLETE_PAIR", f"roc_crossed incomplete: {roc}"
    return CAPTURED, None
