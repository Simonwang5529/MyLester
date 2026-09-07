"""Decision-time Alpha Vantage fetches for the swing lane, disk-cached.

Follows the `_event_day_bars` contract: the decision path fetches once and
writes the cache; the input-hash path is read-only (fetch=False). A failed or
not-yet-published fetch caches nothing so a later run retries, and the packet
honestly reports the block as absent.

Two endpoints the paid plan carries that the lane never used (AV data audit,
2026-08-26):

- EARNINGS_CALL_TRANSCRIPT — the actual guidance language. The packet's
  `guidance` field has been null on 100% of events ever seen; committees
  argued "no guidance" on names whose calls raised guidance out loud.
- HISTORICAL_OPTIONS — prior-session chains with IV/greeks. 208-transcript
  audit: squeeze/expectation debates ran on zero options input every time.
"""

from __future__ import annotations

import json
import os
from datetime import date as _date
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[5]
_DEFAULT_AV_CACHE = _REPO_ROOT / "runtime" / "pit_data" / "av_cache"


def _cache_dir() -> Path:
    return Path(os.getenv("MYPEICE_AV_CACHE_DIR", str(_DEFAULT_AV_CACHE)))


def _read(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return None


def _av_json(function: str, params: dict[str, str]) -> dict[str, Any] | None:
    """One AV call via the vendored client; None on any failure (fail-open to
    'data absent', never to a stale or partial payload)."""
    try:
        from v3.vendor.tradingagents_swing.dataflows.alpha_vantage_common import (
            _make_api_request,
        )

        raw = _make_api_request(function, dict(params))
    except Exception:
        return None
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


# --- earnings call transcript ---------------------------------------------------


def fiscal_quarter_label(fiscal_date_ending: str) -> str | None:
    """"2026-06-30" -> "2026Q2" (AV's transcript quarter key)."""
    s = str(fiscal_date_ending or "")[:10]
    try:
        y, m = int(s[0:4]), int(s[5:7])
    except (ValueError, IndexError):
        return None
    if not 1 <= m <= 12:
        return None
    return f"{y}Q{(m - 1) // 3 + 1}"


def transcript_text(payload: dict[str, Any], *, max_chars: int = 60_000) -> str:
    """Flatten AV's transcript rows to "SPEAKER (title): content" lines.

    Truncated at max_chars with an explicit marker — a silently clipped call
    reads as "management stopped talking", which is exactly the wrong signal.
    """
    rows = payload.get("transcript") or []
    lines = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        speaker = str(r.get("speaker") or "?")
        title = str(r.get("title") or "").strip()
        head = f"{speaker} ({title})" if title else speaker
        lines.append(f"{head}: {str(r.get('content') or '').strip()}")
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n[... transcript truncated for length ...]"
    return text


def transcript_matches_period(payload: dict[str, Any], fiscal_date_ending: str) -> bool:
    """Does the call actually discuss the event's period?

    AV echoes whatever quarter you ask for and can serve an OLD call for
    offset-fiscal companies (BJ 2026-08: requested 2026Q3, got the fiscal
    2024-'25 Q3 call). The payload carries no date, but a call's opening
    always names its period — require the event's fiscal year (or the next,
    for forward-named fiscal years) in the first stretch of text.
    """
    try:
        year = int(str(fiscal_date_ending)[:4])
    except (TypeError, ValueError):
        return False
    head = transcript_text(payload, max_chars=4_000)
    return str(year) in head or str(year + 1) in head


def earnings_call_transcript(
    ticker: str, fiscal_date_ending: str, *, fetch: bool
) -> dict[str, Any] | None:
    """The event quarter's call transcript, cached per (ticker, quarter).

    PIT-safe for this lane by construction: the call happens on the report
    date and the lane decides on later sessions. AV publishes with a lag, so
    an empty response caches nothing and the next run retries; a WRONG-period
    response caches a rejection marker so it is not refetched daily.
    """
    quarter = fiscal_quarter_label(fiscal_date_ending)
    if not quarter:
        return None
    path = _cache_dir() / f"transcript_{ticker.upper()}_{quarter}.json"
    cached = _read(path)
    if isinstance(cached, dict):
        if cached.get("rejected"):
            return None
        if cached.get("transcript"):
            return cached
    if not fetch:
        return None
    payload = _av_json(
        "EARNINGS_CALL_TRANSCRIPT", {"symbol": ticker.upper(), "quarter": quarter}
    )
    if not payload or not payload.get("transcript"):
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    if not transcript_matches_period(payload, fiscal_date_ending):
        path.write_text(
            json.dumps({"symbol": ticker.upper(), "quarter": quarter,
                        "rejected": "period_mismatch"}, ensure_ascii=False),
            encoding="utf-8",
        )
        return None
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return payload


# --- options chain summary ------------------------------------------------------


def summarize_chain(rows: list[dict[str, Any]], trading_date: str) -> dict[str, Any] | None:
    """ATM IV / implied move / put-call OI from one session's chain.

    Nearest expiry at least 5 calendar days out (an expiry inside the spread's
    own settlement noise prices pin risk, not the event); ATM = the call whose
    delta is closest to 0.50, with the same-strike put for the straddle.
    """

    def _f(v: Any) -> float | None:
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    try:
        anchor = _date.fromisoformat(str(trading_date)[:10])
    except ValueError:
        return None
    by_exp: dict[str, list[dict[str, Any]]] = {}
    put_oi = call_oi = 0.0
    for r in rows:
        if not isinstance(r, dict):
            continue
        exp = str(r.get("expiration") or "")
        oi = _f(r.get("open_interest")) or 0.0
        kind = str(r.get("type") or "").lower()
        if kind == "put":
            put_oi += oi
        elif kind == "call":
            call_oi += oi
        by_exp.setdefault(exp, []).append(r)
    candidates = []
    for exp in by_exp:
        try:
            dte = (_date.fromisoformat(exp) - anchor).days
        except ValueError:
            continue
        if dte >= 5:
            candidates.append((dte, exp))
    if not candidates:
        return None
    dte, exp = min(candidates)
    calls = [
        r for r in by_exp[exp]
        if str(r.get("type") or "").lower() == "call" and _f(r.get("delta")) is not None
    ]
    if not calls:
        return None
    atm_call = min(calls, key=lambda r: abs(_f(r.get("delta")) - 0.5))
    strike = _f(atm_call.get("strike"))
    if not strike:
        return None
    atm_put = next(
        (
            r for r in by_exp[exp]
            if str(r.get("type") or "").lower() == "put" and _f(r.get("strike")) == strike
        ),
        None,
    )
    ivs = [v for v in (_f(atm_call.get("implied_volatility")),
                       _f((atm_put or {}).get("implied_volatility"))) if v]
    straddle = (_f(atm_call.get("mark")) or 0.0) + (_f((atm_put or {}).get("mark")) or 0.0)
    return {
        "chain_date": str(atm_call.get("date") or ""),
        "expiry": exp,
        "dte": dte,
        "atm_strike": strike,
        "atm_iv": round(sum(ivs) / len(ivs), 4) if ivs else None,
        "implied_move_pct": round(straddle / strike, 4) if straddle and atm_put else None,
        "put_call_oi_ratio": round(put_oi / call_oi, 3) if call_oi else None,
    }


def options_summary(ticker: str, trading_date: str, *, fetch: bool) -> dict[str, Any] | None:
    """Prior-session EOD chain summary, cached per (trading_date, ticker).

    AV's HISTORICAL_OPTIONS without a date parameter returns the previous
    session — exactly the settled chain a premarket decision may see. Only the
    computed summary is cached; a full chain is megabytes of strikes the
    committee would never read.
    """
    path = _cache_dir() / f"optsum_{str(trading_date)[:10]}_{ticker.upper()}.json"
    cached = _read(path)
    if isinstance(cached, dict):
        return cached
    if not fetch:
        return None
    payload = _av_json("HISTORICAL_OPTIONS", {"symbol": ticker.upper()})
    rows = (payload or {}).get("data") or []
    summary = summarize_chain(rows, trading_date) if rows else None
    if summary is None:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
    return summary
