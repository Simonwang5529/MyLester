"""src/v3/agents/investment/sip_paper_lane.py

SIP H1 paper lane — provisional, UNVALIDATED execution practice lane.

WHAT THIS IS FOR (read before touching the constants below):
  1. Exercising the execution pipeline end-to-end every day, so pipeline bugs
     surface NOW rather than on the day a validated strategy first needs it.
  2. Producing forward, PIT-clean execution-layer facts (fills, stops, holding
     periods, portfolio occupancy) that the H1 signal test does not produce.
  3. Trading practice for a human operator.

WHAT THIS IS NOT:
  It is NOT evidence of edge, and its results MUST NOT be used to pick an
  execution strategy or to tune the H1 verdict criteria. H1 is a
  pre-registered hypothesis with a frozen protocol (`sip_h1_eval.py`); this
  lane runs a single frozen default execution policy chosen a priori, and its
  P&L is descriptive only. Selecting a policy by looking at this lane's
  returns would be in-sample contamination of the very thing it exists to
  avoid. The execution-policy bake-off (candidates B0/B2/S2/... over a split
  sample with a holdout) is a SEPARATE, later exercise.

Every trade emitted here is tagged `execution_tier="provisional_unvalidated"`.

FROZEN EXECUTION POLICY (B2) — chosen a priori, not fitted:
  signal  : SIP finalist in the H1 signal cohort (close_location >= 0.67 AND
            close > VWAP — the definition lives in `sip_h1_eval.tag_cohorts`,
            not here). Ranked by RVOL desc, take the top DAILY_ENTRY_CAP.
  entry   : next trading day's OPEN.
  stop    : signal-day LOW - 0.1 * ATR   (ATR in dollars = atrp * close)
  exit    : stop hit, else the CLOSE of the 5th trading day after the signal
            date (matches H1's 5d primary horizon).
  sizing  : risk RISK_BUDGET_PCT of a FIXED notional per trade (no
            compounding — a compounding rule would be a free parameter), then
            capped at MAX_POSITION_PCT of notional.
  limits  : DAILY_ENTRY_CAP new positions/day, MAX_CONCURRENT open.

Paper only. This module never calls a broker, never mutates an account, and
never emits a live-trade instruction.
"""
from __future__ import annotations

import json
import logging
import math
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from v3.agents.investment.sip_h1_eval import tag_cohorts

log = logging.getLogger(__name__)

_ET = ZoneInfo("America/New_York")


def session_date(now: datetime) -> str:
    """The session the lane is currently trading, as an ET calendar date.

    The lane's clock CANNOT be the SIP ledger row's date: intraday, today's row
    does not exist yet (the scan writes it at 16:15), so the newest row is
    yesterday's. Filling and stopping out against yesterday's date would be a
    day-late paper trade.
    """
    return now.astimezone(_ET).strftime("%Y-%m-%d")


def _trading_days_since(bars: list[dict[str, Any]], signal_date: str) -> int:
    return len([b for b in bars if (b.get("date") or "") > signal_date])

_REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_STATE_PATH = _REPO_ROOT / "runtime" / "shadow_live" / "phase13" / "sip_paper_lane.json"
DEFAULT_LEDGER_PATH = _REPO_ROOT / "runtime" / "shadow_live" / "phase13" / "sip_universe_ledger.jsonl"

LANE = "sip_h1_b2"
PROTOCOL = "B2_atr_stop_5d_hold"
EXECUTION_TIER = "provisional_unvalidated"

PAPER_NOTIONAL = 10_000.0
RISK_BUDGET_PCT = 0.01  # $100 risked per trade at the frozen notional
MAX_POSITION_PCT = 0.25
STOP_ATR_MULT = 0.1
HOLD_TRADING_DAYS = 5  # counted from the SIGNAL date, matching H1's 5d horizon
MAX_CONCURRENT = 4
DAILY_ENTRY_CAP = 1

POLICY_FREEZE = {
    "lane": LANE,
    "protocol": PROTOCOL,
    "paper_notional": PAPER_NOTIONAL,
    "risk_budget_pct": RISK_BUDGET_PCT,
    "max_position_pct": MAX_POSITION_PCT,
    "stop_atr_mult": STOP_ATR_MULT,
    "hold_trading_days": HOLD_TRADING_DAYS,
    "max_concurrent": MAX_CONCURRENT,
    "daily_entry_cap": DAILY_ENTRY_CAP,
}


def is_enabled() -> bool:
    """Off switch for a lane whose only outward side-effect is email."""
    return os.getenv("MYPEICE_SIP_PAPER_LANE_ENABLED", "1").strip().lower() in {"1", "true", "yes", "on"}


# ── Pure policy math ─────────────────────────────────────────────────────────


def stop_price(*, low: float | None, close: float | None, atrp: float | None) -> float | None:
    """Signal-day low minus STOP_ATR_MULT dollar-ATRs. None if unpriceable."""
    if low is None or close is None or atrp is None:
        return None
    stop = low - STOP_ATR_MULT * (atrp * close)
    return stop if stop > 0 else None


def position_shares(*, entry: float, stop: float) -> int:
    """Risk-budget shares, capped by MAX_POSITION_PCT. 0 when the stop is not
    below entry (a gap through the stop before the fill) or the cap rounds to
    nothing."""
    risk_per_share = entry - stop
    if risk_per_share <= 0 or entry <= 0:
        return 0
    by_risk = math.floor((RISK_BUDGET_PCT * PAPER_NOTIONAL) / risk_per_share)
    by_cap = math.floor((MAX_POSITION_PCT * PAPER_NOTIONAL) / entry)
    return max(0, min(by_risk, by_cap))


def signal_candidates(row: dict[str, Any]) -> list[dict[str, Any]]:
    """Today's H1 signal cohort from one SIP ledger row, ranked by RVOL desc.

    Cohort membership is `sip_h1_eval.tag_cohorts` — the frozen H1 definition.
    Reusing it means the lane can never drift from the hypothesis it practises.
    """
    signal_tickers, _control = tag_cohorts(row)
    if not signal_tickers:
        return []
    by_ticker = {t["ticker"]: t for t in (row.get("tickers") or [])}
    out: list[dict[str, Any]] = []
    for ticker in signal_tickers:
        t = by_ticker.get(ticker)
        if t is None:
            continue
        stop = stop_price(low=t.get("low"), close=t.get("close"), atrp=t.get("atrp"))
        if stop is None:
            continue
        out.append(
            {
                "ticker": ticker,
                "signal_date": row["date"],
                "signal_close": t["close"],
                "signal_low": t["low"],
                "atrp": t["atrp"],
                "rvol": t["rvol"],
                "stop": stop,
            }
        )
    out.sort(key=lambda c: c.get("rvol") or 0, reverse=True)
    return out


def exit_decision(
    *, bar: dict[str, Any], stop: float, days_since_signal: int
) -> tuple[float, str] | None:
    """(fill_price, reason) or None to hold. Checked in worst-case order: a gap
    through the stop fills at the open, not at the (unreachable) stop price.

    The CLOSE-cycle exit. Also the backstop for a stop that the intraday cycle
    could not see: a breach that happened and reverted between two cadence
    ticks leaves no trace in a live quote, but it is still in the day's LOW.
    """
    op, low, close = bar.get("open"), bar.get("low"), bar.get("close")
    if op is not None and op <= stop:
        return float(op), "stop_gap"
    if low is not None and low <= stop:
        return float(stop), "stop"
    if days_since_signal >= HOLD_TRADING_DAYS and close is not None:
        return float(close), "time_exit"
    return None


BAD_OPEN_TOLERANCE = 0.05  # live-vs-open divergence that demands explanation


def suspect_open_print(
    *, today_bar: dict[str, Any], prev_bar: dict[str, Any] | None, live: float
) -> bool:
    """True when the partial daily bar's open cannot be trusted for a fill.

    2026-07-17 production incident: at the 09:35 tick the vendor's partial
    daily bar carried the PRIOR session's open as today's while the live
    quote traded ~13% higher — the lane "filled" at a price nobody could get.
    Two suspect signatures, either defers the fill to a later tick / the
    close cycle (which uses the settled bar):

    - open outside its own [low, high] (0.1% float slack) — the inconsistent
      shape the corrected bar actually showed (O < L);
    - open equal to the prior session's open (±0.1%) while the live quote is
      more than BAD_OPEN_TOLERANCE away — the stale relabeled-bar signature.

    A real fast move since a real open is NOT suspect: the bar's own range
    contains the tape and the open does not match yesterday's print.
    """
    o = today_bar.get("open")
    if o is None:
        return True
    o = float(o)
    low, high = today_bar.get("low"), today_bar.get("high")
    if low is not None and high is not None and not (float(low) * 0.999 <= o <= float(high) * 1.001):
        return True
    prev_open = (prev_bar or {}).get("open")
    if prev_open and abs(o / float(prev_open) - 1) <= 0.001 and abs(o / live - 1) > BAD_OPEN_TOLERANCE:
        return True
    return False


_EXIT_FILL_SOURCE = {
    "stop_intraday": "live_quote",  # market exit at the observed price
    "stop_gap": "daily_open",  # gapped through — filled at the open
    "stop": "daily_stop",  # backstop: breach seen only in the day's low
    "time_exit": "daily_close",
}


def _exit_fill_source(reason: str) -> str:
    return _EXIT_FILL_SOURCE.get(reason, "unknown")


def intraday_exit(*, price: float, stop: float) -> tuple[float, str] | None:
    """(fill_price, reason) or None to hold — the LIVE stop check.

    Fills at the observed price, NOT at the stop. A stop seen breached on a
    15-minute cadence is a market exit, and the gap between `stop` and `price`
    is real slippage — exactly the execution-layer fact this lane exists to
    record. Filling at `stop` here would fabricate a better price than a human
    watching the same cadence could ever get.

    No time_exit: the 5th-day exit is a CLOSING price, so it belongs to the
    close cycle and cannot be anticipated intraday.
    """
    if price <= stop:
        return price, "stop_intraday"
    return None


# ── State ────────────────────────────────────────────────────────────────────


def _empty_state() -> dict[str, Any]:
    return {
        "lane": LANE,
        "policy": POLICY_FREEZE,
        "execution_tier": EXECUTION_TIER,
        "pending": [],
        "open": {},
        "closed": [],
        "processed_dates": [],
    }


def load_state(path: Path) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        return _empty_state()
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        log.warning("SIP paper lane state unreadable at %s; starting empty", path)
        return _empty_state()
    base = _empty_state()
    base.update(state)
    base["policy"] = POLICY_FREEZE  # constants are the source of truth, not the file
    return base


def save_state(path: Path, state: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")


def _latest_ledger_row(ledger_path: Path) -> dict[str, Any] | None:
    path = Path(ledger_path)
    if not path.exists():
        return None
    last: dict[str, Any] | None = None
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            last = json.loads(line)
        except json.JSONDecodeError:
            continue
    return last


def _summarize(state: dict[str, Any], marks: dict[str, float]) -> dict[str, Any]:
    closed = state["closed"]
    realized = sum(float(t.get("realized_pnl") or 0.0) for t in closed)
    wins = sum(1 for t in closed if float(t.get("realized_pnl") or 0.0) > 0)
    unrealized = 0.0
    for ticker, pos in state["open"].items():
        mark = marks.get(ticker)
        if mark is not None:
            unrealized += (mark - pos["entry_price"]) * pos["shares"]
    return {
        "notional": PAPER_NOTIONAL,
        "realized_pnl": round(realized, 2),
        "unrealized_pnl": round(unrealized, 2),
        "equity": round(PAPER_NOTIONAL + realized + unrealized, 2),
        "open_positions": len(state["open"]),
        "pending_entries": len(state["pending"]),
        "closed_trades": len(closed),
        "wins": wins,
        "losses": len(closed) - wins,
    }


# ── Daily run ────────────────────────────────────────────────────────────────


def run_paper_lane(
    *,
    state_path: Path = DEFAULT_STATE_PATH,
    ledger_path: Path = DEFAULT_LEDGER_PATH,
    price_service: Any = None,
    now: datetime | None = None,
    notifier: Any = None,
    intraday: bool = False,
) -> dict[str, Any]:
    """One lane cycle. The lane runs on TWO cadences, because its three actions
    become knowable at three different times:

      intraday=True   (09:35 -> 15:30 ET, every cadence tick)
        1. fill pending entries at today's OPEN — knowable from 09:30, so the
           trade is recorded and emailed the morning it happens rather than
           6.5 hours later at the close.
        2. stop out open positions against the LIVE quote.
        (No signal step: H1 is a closing-strength fact; it does not exist yet.)

      intraday=False  (16:15 ET, inside the SIP scan job)
        1. fill any entry the intraday cycle missed (failed tick, late bar).
        2. exit on the daily bar: the 5th-day time exit, plus the stop BACKSTOP
           for a breach that reverted between two cadence ticks.
        3. queue today's signal for tomorrow's open.

    Idempotency is per-ACTION, not per-day, so a cycle can safely run 15x a
    day: a filled entry leaves `pending`, a closed position leaves `open`, and
    only the signal queue — the one action that must happen exactly once per
    session — is guarded by `processed_dates`.

    The frozen B2 protocol is UNCHANGED by the cadence: entry is still the next
    day's open, the stop is still signal-day low - 0.1*ATR, the exit is still
    the 5th day's close. Only the FIDELITY of the fill changes, and only toward
    what a real operator watching the same cadence would actually get.

    Returns a run report (also the dashboard artifact).
    """
    if price_service is None:
        from v3.agents.investment.prices import PriceService

        price_service = PriceService()
    now = now or datetime.now(timezone.utc)
    today = session_date(now)

    row = _latest_ledger_row(ledger_path)
    if not intraday and (not row or not row.get("date")):
        return {"skipped": "no_sip_ledger_row"}

    state = load_state(state_path)

    trades: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    bars_by_ticker: dict[str, list[dict[str, Any]]] = {}

    def _bars(ticker: str, since: str) -> list[dict[str, Any]]:
        if ticker not in bars_by_ticker:
            try:
                bars_by_ticker[ticker] = price_service.get_price_range(ticker, since, today) or []
            except Exception as exc:
                log.warning("SIP paper lane: price fetch failed for %s: %s", ticker, exc)
                bars_by_ticker[ticker] = []
        return bars_by_ticker[ticker]

    # 1. Fill pending entries at today's open.
    still_pending: list[dict[str, Any]] = []
    for pending in state["pending"]:
        ticker = pending["ticker"]
        # LOOK-AHEAD GUARD. The signal is known only at its own close; the
        # protocol fills at the NEXT session's open. A cycle running on the
        # signal day itself (a double-fired scheduler, a restart, a manual
        # run) must NOT fill at today's open — that price is hours before the
        # signal existed. Carry it; a strictly later session fills it.
        if pending["signal_date"] >= today:
            notes.append({"ticker": ticker, "event": "entry_deferred", "reason": "signal_day"})
            still_pending.append(pending)
            continue
        bars = _bars(ticker, pending["signal_date"])
        today_bar = next((b for b in bars if b.get("date") == today), None)
        if today_bar is None:
            # No bar for the consensus session (halt/stale feed). Do not
            # fabricate a fill; carry the entry to the next session.
            notes.append({"ticker": ticker, "event": "entry_deferred", "reason": "no_bar_today"})
            still_pending.append(pending)
            continue
        if intraday:
            # Validate the partial bar's open against the live tape before
            # trusting it (see suspect_open_print). No quote => cannot
            # validate => defer; the close cycle fills from the settled bar.
            try:
                live = (price_service.get_current_price(ticker) or {}).get("price")
            except Exception:
                live = None
            if live is None:
                notes.append({"ticker": ticker, "event": "entry_deferred", "reason": "quote_unavailable"})
                still_pending.append(pending)
                continue
            prev_bar = next((b for b in reversed(bars) if (b.get("date") or "") < today), None)
            if suspect_open_print(today_bar=today_bar, prev_bar=prev_bar, live=float(live)):
                notes.append({"ticker": ticker, "event": "entry_deferred", "reason": "suspect_open_print"})
                still_pending.append(pending)
                continue
        if len(state["open"]) >= MAX_CONCURRENT:
            notes.append({"ticker": ticker, "event": "entry_dropped", "reason": "max_concurrent"})
            continue
        entry = float(today_bar["open"])
        stop = float(pending["stop"])
        shares = position_shares(entry=entry, stop=stop)
        if shares < 1:
            reason = "gap_below_stop" if entry <= stop else "size_zero"
            notes.append({"ticker": ticker, "event": "entry_dropped", "reason": reason})
            continue
        state["open"][ticker] = {
            **pending,
            "entry_date": today,
            "entry_price": entry,
            "shares": shares,
            "risk_dollars": round((entry - stop) * shares, 2),
        }
        trades.append(
            {
                "side": "BUY",
                "ticker": ticker,
                "quantity": shares,
                "simulated_fill_price": entry,
                "fill_price_source": "daily_open",
                "target_notional": round(entry * shares, 2),
                "stop_price": round(stop, 4),
                "signal_date": pending["signal_date"],
                "rvol": pending.get("rvol"),
                "paper_account_lane": LANE,
                "selector_policy": "sip_h1_close_strength",
                "protocol_name": PROTOCOL,
                "execution_tier": EXECUTION_TIER,
                "timestamp": now.isoformat(),
            }
        )
    state["pending"] = still_pending

    # 2. Manage open positions (including one opened moments ago in step 1 —
    #    the stop is live from the fill, so an entry-day stop-out is real).
    #    Intraday: against the live quote. Close: against the daily bar, which
    #    also backstops any stop the cadence could not see.
    quotes: dict[str, float] = {}
    for ticker in list(state["open"].keys()):
        pos = state["open"][ticker]
        stop = float(pos["stop"])
        if intraday:
            try:
                quote = price_service.get_current_price(ticker)
            except Exception as exc:
                log.warning("SIP paper lane: quote failed for %s: %s", ticker, exc)
                notes.append({"ticker": ticker, "event": "unmanaged", "reason": "quote_failed"})
                continue
            price = quote.get("price")
            if price is None:
                notes.append({"ticker": ticker, "event": "unmanaged", "reason": "no_quote"})
                continue
            quotes[ticker] = float(price)
            decision = intraday_exit(price=float(price), stop=stop)
            if decision is None:
                continue
            # Only now is the (slower) bar fetch worth it, to date the holding.
            days_since_signal = _trading_days_since(_bars(ticker, pos["signal_date"]), pos["signal_date"])
        else:
            bars = _bars(ticker, pos["signal_date"])
            today_bar = next((b for b in bars if b.get("date") == today), None)
            if today_bar is None:
                notes.append({"ticker": ticker, "event": "unmanaged", "reason": "no_bar_today"})
                continue
            days_since_signal = _trading_days_since(bars, pos["signal_date"])
            decision = exit_decision(
                bar=today_bar, stop=stop, days_since_signal=days_since_signal
            )
            if decision is None:
                continue
        exit_price, reason = decision
        pnl = (exit_price - pos["entry_price"]) * pos["shares"]
        ret = (exit_price / pos["entry_price"] - 1) if pos["entry_price"] else 0.0
        closed = {
            **pos,
            "exit_date": today,
            "exit_price": exit_price,
            "exit_reason": reason,
            "days_since_signal": days_since_signal,
            "realized_pnl": round(pnl, 2),
            "realized_return": ret,
        }
        state["closed"].append(closed)
        del state["open"][ticker]
        trades.append(
            {
                "side": "SELL",
                "ticker": ticker,
                "quantity": pos["shares"],
                "simulated_fill_price": exit_price,
                "fill_price_source": _exit_fill_source(reason),
                "exit_reason": reason,
                "exit_trigger": reason,
                "realized_pnl": round(pnl, 2),
                "realized_return": ret,
                "entry_price": pos["entry_price"],
                "signal_date": pos["signal_date"],
                "paper_account_lane": LANE,
                "selector_policy": "sip_h1_close_strength",
                "protocol_name": PROTOCOL,
                "execution_tier": EXECUTION_TIER,
                "timestamp": now.isoformat(),
            }
        )

    # 3. Queue today's signal for tomorrow's open. CLOSE CYCLE ONLY, and the
    #    one action that must happen exactly once per session — hence the only
    #    thing `processed_dates` still guards. A stale row (the 16:15 scan
    #    failed, so the newest row is yesterday's) must never be re-queued as
    #    today's signal.
    prev_run = state.get("last_run") or {}
    signal_cohort: list[str] = list(prev_run.get("signal_cohort") or [])
    sip_finalists: int = int(prev_run.get("sip_finalists") or 0)
    if not intraday:
        if (row or {}).get("date") != today:
            notes.append({"event": "signal_skipped", "reason": "no_ledger_row_for_today"})
        elif today in state["processed_dates"]:
            notes.append({"event": "signal_skipped", "reason": "already_queued"})
        else:
            candidates = signal_candidates(row)
            capacity = MAX_CONCURRENT - len(state["open"]) - len(state["pending"])
            held = set(state["open"]) | {p["ticker"] for p in state["pending"]}
            queued = 0
            for candidate in candidates:
                if queued >= DAILY_ENTRY_CAP or capacity <= 0:
                    break
                if candidate["ticker"] in held:
                    continue
                state["pending"].append(candidate)
                queued += 1
                capacity -= 1
            for candidate in candidates[queued:]:
                notes.append(
                    {
                        "ticker": candidate["ticker"],
                        "event": "signal_not_taken",
                        "reason": "daily_cap" if queued >= DAILY_ENTRY_CAP else "no_capacity",
                    }
                )
            state["processed_dates"] = sorted({*state["processed_dates"], today})
            signal_cohort = [c["ticker"] for c in candidates]
            sip_finalists = len(row.get("tickers") or [])

    # Mark to market: live quotes intraday (so the dashboard's unrealized P&L
    # moves with the tape), today's close after the close.
    if intraday:
        marks = {t: p for t, p in quotes.items() if t in state["open"]}
    else:
        marks = {
            ticker: float(bar["close"])
            for ticker in state["open"]
            for bar in [
                next((b for b in bars_by_ticker.get(ticker, []) if b.get("date") == today), None)
            ]
            if bar is not None and bar.get("close") is not None
        }
    state["summary"] = _summarize(state, marks)
    state["last_run"] = {
        "date": today,
        "cycle": "intraday" if intraday else "close",
        "run_at": now.isoformat(),
        "trades": trades,
        "notes": notes,
        "signal_cohort": signal_cohort,
        "sip_finalists": sip_finalists,
    }
    save_state(state_path, state)

    # 4. Notify. Email failures must never lose the recorded trade above.
    email_results: list[dict[str, Any]] = []
    if trades:
        if notifier is None:
            from v3.agents.investment.shadow_live.trade_email_notification import (
                ShadowTradeEmailNotifier,
            )

            notifier = ShadowTradeEmailNotifier()
        try:
            email_results = notifier.send_trade_notifications(
                trades, run_timestamp=now, daily_report=state["summary"]
            )
        except Exception as exc:
            log.warning("SIP paper lane: trade email failed: %s", exc, exc_info=True)
            email_results = [{"sent": False, "error": str(exc)}]
        state["last_run"]["email_results"] = email_results
        save_state(state_path, state)

    return state["last_run"] | {"summary": state["summary"]}
