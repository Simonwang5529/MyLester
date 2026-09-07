"""src/v3/agents/investment/sip_universe.py

Stocks-in-play (SIP) universe screen: frozen constants, screen math, and
ledger. Part of the Swing Platform V2 pre-registered protocol (spec freeze
commits 5333a9194 + 1c669a058). Constants below are frozen to spec — do not
adjust without a new spec freeze commit.

Pure stdlib only.
"""
from __future__ import annotations

import json
import statistics
from datetime import date, timedelta
from pathlib import Path
from typing import Any

RVOL_MIN = 2.0
PRICE_MIN = 10.0
DOLLAR_VOL_MIN = 50_000_000
ATRP_MIN = 0.03
UNIVERSE_CAP = 20

SPEC_FREEZE_SHA = "1c669a058"

# Catalyst capture Stage 0 (spec freeze f1a4b268a). OBSERVATIONAL ONLY: these
# feed no gate, score, selector, or the paper lane — the parent spec forbids
# catalyst-driven filters in V2.
GAP_CATALYST_MIN = 0.04
CATALYST_SPEC_SHA = "f1a4b268a"


def rvol(volumes: list[float]) -> float | None:
    """Last volume vs mean of the prior 20. Needs >= 21 values."""
    if len(volumes) < 21:
        return None
    prior_mean = statistics.mean(volumes[-21:-1])
    if prior_mean == 0:
        return None
    return volumes[-1] / prior_mean


def atr_pct(bars: list[dict]) -> float | None:
    """14-bar ATR (true range with prior close) / last close. Needs >= 15 bars."""
    if len(bars) < 15:
        return None
    window = bars[-15:]
    true_ranges = []
    for prior, bar in zip(window[:-1], window[1:]):
        tr = max(
            bar["high"] - bar["low"],
            abs(bar["high"] - prior["close"]),
            abs(bar["low"] - prior["close"]),
        )
        true_ranges.append(tr)
    last_close = bars[-1]["close"]
    if last_close == 0:
        return None
    return statistics.mean(true_ranges) / last_close


def avg_dollar_vol(bars: list[dict]) -> float | None:
    """mean(close*volume) over last 20 bars."""
    if len(bars) < 20:
        return None
    window = bars[-20:]
    return statistics.mean(bar["close"] * bar["volume"] for bar in window)


def session_vwap(intraday_bars: list[dict]) -> float | None:
    """cum(typical*volume)/cum(volume); typical=(high+low+close)/3."""
    total_volume = 0.0
    total_typical_volume = 0.0
    for bar in intraday_bars:
        typical = (bar["high"] + bar["low"] + bar["close"]) / 3
        total_typical_volume += typical * bar["volume"]
        total_volume += bar["volume"]
    if total_volume <= 0:
        return None
    return total_typical_volume / total_volume


def passes_screen(m: dict) -> bool:
    """m has rvol, close, dollar_vol, atrp; all four frozen thresholds, inclusive."""
    rvol_v, close_v, dollar_vol_v, atrp_v = m.get("rvol"), m.get("close"), m.get("dollar_vol"), m.get("atrp")
    if None in (rvol_v, close_v, dollar_vol_v, atrp_v):
        return False
    return (
        rvol_v >= RVOL_MIN
        and close_v >= PRICE_MIN
        and dollar_vol_v >= DOLLAR_VOL_MIN
        and atrp_v >= ATRP_MIN
    )


def _float(x: Any) -> float | None:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def gap_pct(bars: list[dict[str, Any]]) -> float | None:
    """Overnight gap: T open vs T-1 close. Needs >= 2 bars."""
    if len(bars) < 2:
        return None
    prior = _float(bars[-2].get("close"))
    op = _float(bars[-1].get("open"))
    return op / prior - 1 if prior else None


def day_return(bars: list[dict[str, Any]]) -> float | None:
    """T close vs T-1 close. Needs >= 2 bars."""
    if len(bars) < 2:
        return None
    prior = _float(bars[-2].get("close"))
    cl = _float(bars[-1].get("close"))
    return cl / prior - 1 if prior else None


def trailing_ret(bars: list[dict[str, Any]], n: int) -> float | None:
    """T close vs close n bars back. Needs >= n+1 bars."""
    if len(bars) < n + 1:
        return None
    base = _float(bars[-(n + 1)].get("close"))
    cl = _float(bars[-1].get("close"))
    return cl / base - 1 if base else None


def dist_from_high_pct(bars: list[dict[str, Any]], n: int) -> float | None:
    """T close vs max high over the last n bars. Needs >= n bars."""
    if len(bars) < n:
        return None
    highs = [_float(b.get("high")) for b in bars[-n:]]
    highs = [h for h in highs if h is not None]
    if not highs:
        return None
    hh = max(highs)
    cl = _float(bars[-1].get("close"))
    return cl / hh - 1 if hh else None


def _prev_weekday(d: date) -> date:
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def _next_weekday(d: date) -> date:
    d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def earnings_in_window(
    *,
    row_date: str,
    prior_session: str | None,
    earnings_last: str | None,
    earnings_next: str | None,
) -> bool:
    """The parent spec's "earnings within ±1 session", frozen (f1a4b268a):
    true iff a known earnings date falls in [prior_session, next_weekday].
    `prior_session` falls back to the previous weekday when bars aren't
    available (backfill); next session is always the next-weekday
    approximation (holidays: acknowledged, uniform). Callers pass fetch
    FAILURES as window=None themselves — both dates None here means a
    successful lookup found nothing, which is honestly False.
    """
    d = date.fromisoformat(row_date)
    lo = prior_session or _prev_weekday(d).isoformat()
    hi = _next_weekday(d).isoformat()
    return any(e is not None and lo <= e <= hi for e in (earnings_last, earnings_next))


def catalyst_family(*, gap_pct: float | None, earnings_window: bool | None) -> str:
    """Frozen observational taxonomy (f1a4b268a) — the trade-family split a
    professional makes in the first second: an earnings crash and a no-news
    breakout are different animals even at identical RVOL. Unknown inputs are
    never allowed to masquerade as a family.
    """
    if gap_pct is None or earnings_window is None:
        return "unclassified"
    if earnings_window:
        if gap_pct <= -GAP_CATALYST_MIN:
            return "earnings_gap_down"
        if gap_pct >= GAP_CATALYST_MIN:
            return "earnings_gap_up"
        return "earnings_other"
    if gap_pct >= GAP_CATALYST_MIN:
        return "news_gap_up"
    if gap_pct <= -GAP_CATALYST_MIN:
        return "news_gap_down"
    return "intraday_surge"


def market_cap_bucket(mc: float | None) -> str | None:
    """Frozen edges: micro <$300M, small <$2B, mid <$10B, large <$200B, mega >=$200B."""
    if mc is None:
        return None
    if mc < 300_000_000:
        return "micro"
    if mc < 2_000_000_000:
        return "small"
    if mc < 10_000_000_000:
        return "mid"
    if mc < 200_000_000_000:
        return "large"
    return "mega"


def screen_fail_reason(m: dict[str, Any]) -> str:
    """First frozen threshold m fails, checked in the same order as passes_screen."""
    rvol_v, close_v = m.get("rvol"), m.get("close")
    dv, atrp_v = m.get("dollar_vol"), m.get("atrp")
    if rvol_v is None or rvol_v < RVOL_MIN:
        return "rvol"
    if close_v is None or close_v < PRICE_MIN:
        return "price"
    if dv is None or dv < DOLLAR_VOL_MIN:
        return "dollar_vol"
    if atrp_v is None or atrp_v < ATRP_MIN:
        return "atrp"
    return "none"


def rank_and_cap(rows: list[dict]) -> list[dict]:
    """Sort by rvol desc, take UNIVERSE_CAP."""
    return sorted(rows, key=lambda r: r.get("rvol") or 0, reverse=True)[:UNIVERSE_CAP]


def build_sip_ledger_row(
    *,
    date: str,
    tickers: list[dict],
    source_counts: dict,
    scan_time: str,
    bootstrap: bool = False,
) -> dict:
    return {
        "date": date,
        "tickers": tickers,
        "source_counts": source_counts,
        "scan_time": scan_time,
        "bootstrap": bootstrap,
        "spec_freeze_sha": SPEC_FREEZE_SHA,
    }


def record_sip_row(ledger_path: Path, row: dict) -> bool:
    """Append one row unless this date is already present. Returns True if appended."""
    ledger_path = Path(ledger_path)
    date = row.get("date")
    existing = ledger_path.read_text() if ledger_path.exists() else ""
    for line in existing.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            if json.loads(line).get("date") == date:
                return False
        except json.JSONDecodeError:
            continue  # corrupt/truncated line must not stall future appends
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    # ponytail: a prior truncated write (no trailing newline) would otherwise
    # merge with this append onto one physical line; force a fresh line.
    prefix = "\n" if existing and not existing.endswith("\n") else ""
    with ledger_path.open("a", encoding="utf-8") as handle:
        handle.write(prefix + json.dumps(row) + "\n")
    return True
