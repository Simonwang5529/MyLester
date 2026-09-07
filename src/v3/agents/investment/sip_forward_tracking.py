"""src/v3/agents/investment/sip_forward_tracking.py

T+1 forward-tracking capture for the SIP universe ledger. Class A.3 of the
H1 v2 covariate-capture spec (spec freeze 434c6e873,
docs/superpowers/specs/2026-07-13-h1-eval-protocol-v2-design.md). CAPTURE
ONLY: stores the T+1 executable-window raw material so a later H1B analysis
can ask "does the alpha survive to a real T+1 fill?" — it does NOT define
an entry rule, compute a verdict, or feed any gate/score/selector.

Every finalist in the prior session's ledger row is tracked (signal AND
control cohorts both need forward data for H1B's conditional comparison).

Pure stdlib only.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

from v3.agents.investment.sip_universe import session_vwap

SPEC_FREEZE_SHA = "434c6e873"

# Calendar days scanned past signal_date for the first T+1 daily bar; covers
# ordinary weekends plus multi-day holiday weekends without over-fetching.
_T1_LOOKAHEAD_DAYS = 10


def build_forward_row(
    *,
    signal_date: str,
    ticker: str,
    t_close: float | None,
    t1_daily: dict[str, Any] | None,
    t1_intraday: list[dict[str, Any]],
) -> dict[str, Any]:
    """Pure T+1 field computation. Null fields when t1_daily is None (no T+1
    bar exists yet: weekend/holiday/next-day-not-closed) — never inferred.
    """
    t1_open = t1_daily.get("open") if t1_daily else None
    t1_high = t1_daily.get("high") if t1_daily else None
    t1_low = t1_daily.get("low") if t1_daily else None
    t1_close = t1_daily.get("close") if t1_daily else None

    t1_gap_pct = t1_open / t_close - 1 if (t1_open is not None and t_close) else None
    t1_open_to_close_ret = (
        t1_close / t1_open - 1 if (t1_close is not None and t1_open) else None
    )
    t1_session_vwap = session_vwap(t1_intraday) if t1_intraday else None

    return {
        "signal_date": signal_date,
        "ticker": ticker,
        "t_close": t_close,
        "t1_open": t1_open,
        "t1_gap_pct": t1_gap_pct,
        "t1_session_vwap": t1_session_vwap,
        "t1_open_to_close_ret": t1_open_to_close_ret,
        "t1_high": t1_high,
        "t1_low": t1_low,
        "t1_close": t1_close,
        "t1_first_vwap_reclaim_price": _first_vwap_reclaim(t1_intraday, t1_session_vwap),
        "t1_fetch_failed": False,
        "spec_freeze_sha": SPEC_FREEZE_SHA,
    }


def _first_vwap_reclaim(bars: list[dict[str, Any]], vwap: float | None) -> float | None:
    """First bar close crossing from <=vwap to >vwap; needs a preceding
    at-or-below bar (a session that opens above vwap hasn't "reclaimed" it)."""
    if not bars or vwap is None:
        return None
    was_at_or_below = False
    for bar in bars:
        close = bar.get("close")
        if close is None:
            continue
        if close > vwap and was_at_or_below:
            return close
        was_at_or_below = close <= vwap
    return None


def _existing_keys(tracking_path: Path) -> set[tuple[str, str]]:
    """(signal_date, ticker) keys already recorded. Corrupt-line tolerant."""
    if not tracking_path.exists():
        return set()
    keys: set[tuple[str, str]] = set()
    for line in tracking_path.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue  # corrupt/truncated line must not stall future appends
        sig_date, ticker = parsed.get("signal_date"), parsed.get("ticker")
        if sig_date is not None and ticker is not None:
            keys.add((sig_date, ticker))
    return keys


def record_forward_rows(
    tracking_path: Path,
    prior_row: dict[str, Any],
    *,
    price_service: Any,
    intraday_fetcher: Callable[[str], list[dict]],
) -> int:
    """For every finalist in prior_row, fetch its T+1 daily bar + T+1 30m
    session and append one forward-tracking row unless (signal_date, ticker)
    is already recorded. Fetch failures are tolerant: skip that ticker, do
    not abort. Returns the number of rows appended this call.
    """
    tracking_path = Path(tracking_path)
    signal_date = prior_row.get("date")
    finalists = prior_row.get("tickers") or []
    if not signal_date or not finalists:
        return 0

    existing = _existing_keys(tracking_path)
    new_lines: list[str] = []
    for finalist in finalists:
        ticker = finalist.get("ticker")
        if not ticker or (signal_date, ticker) in existing:
            continue

        start = (date.fromisoformat(signal_date) + timedelta(days=1)).isoformat()
        end = (date.fromisoformat(signal_date) + timedelta(days=_T1_LOOKAHEAD_DAYS)).isoformat()
        try:
            daily_bars = price_service.get_price_range(ticker, start, end)
            future_bars = sorted(
                (b for b in daily_bars if b.get("date") and b["date"] > signal_date),
                key=lambda b: b["date"],
            )
            t1_daily = future_bars[0] if future_bars else None
            session_bars: list[dict] = []
            if t1_daily is not None:
                intraday_bars = intraday_fetcher(ticker) or []
                t1_date = t1_daily.get("date")
                session_bars = [b for b in intraday_bars if b.get("date") == t1_date]
            fetch_failed = False
        except Exception:
            # Tolerant but VISIBLE: never drop a finalist. Write a null-filled
            # row flagged t1_fetch_failed so a later H1B reader can tell "T+1
            # fetch failed" apart from "was never a finalist" — one-shot
            # tracking means a dropped ticker is invisible forever.
            t1_daily, session_bars, fetch_failed = None, [], True

        row = build_forward_row(
            signal_date=signal_date,
            ticker=ticker,
            t_close=finalist.get("close"),
            t1_daily=t1_daily,
            t1_intraday=session_bars,
        )
        row["t1_fetch_failed"] = fetch_failed
        new_lines.append(json.dumps(row))

    if new_lines:
        tracking_path.parent.mkdir(parents=True, exist_ok=True)
        existing_text = tracking_path.read_text() if tracking_path.exists() else ""
        # ponytail: a prior truncated write (no trailing newline) would otherwise
        # merge with this append onto one physical line; force a fresh line.
        prefix = "\n" if existing_text and not existing_text.endswith("\n") else ""
        with tracking_path.open("a", encoding="utf-8") as handle:
            handle.write(prefix + "\n".join(new_lines) + "\n")
    return len(new_lines)
