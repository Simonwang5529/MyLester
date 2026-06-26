"""Replay-only entry-cohort risk annotation and sizing.

This module computes per-candidate entry risk evidence (hard-stop distance,
30m-bar ATR proxy, high-volatility labels) and an optional risk-budget position
size. It is intentionally side-effect free and does not change live shadow
execution: the replay driver decides whether to materialize the override.

Nothing here calls a broker, mutates an account, or alters live profile
defaults. See docs/superpowers/plans/2026-06-22-lester-entry-risk-challengers.md.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

# Default lookback (trading days) for the daily true-range ATR proxy.
_ATR_PROXY_DAYS = 14
_ATR_PROXY_MIN_DAYS = 5


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out:  # NaN
        return None
    return out


def _is_entry_candidate(row: dict[str, Any]) -> bool:
    """Mirror of the replay driver's entry-candidate predicate.

    Kept local to avoid importing the script module (and a circular import).
    """
    if str(row.get("execution_tier") or "").lower() == "exit":
        return False
    return bool(row.get("initial_probe_eligible")) or str(row.get("signal_state") or "") == "ACTIONABLE_SMALL_TRADE"


def stop_distance_pct(candidate: dict[str, Any]) -> float | None:
    """Long-only hard-stop distance as a fraction of entry price.

    Returns ``None`` when the entry or stop is missing/invalid, the stop is at
    or above entry, or the distance collapses to zero.
    """
    entry = _float_or_none(candidate.get("entry_price"))
    stop = _float_or_none(candidate.get("stop_price"))
    if entry is None or stop is None or entry <= 0 or stop <= 0:
        return None
    if stop >= entry:
        return None
    distance = (entry - stop) / entry
    if distance <= 0:
        return None
    return distance


def risk_sized_position_pct(
    base_pct: float,
    stop_distance: float | None,
    risk_budget_pct: float,
    min_position_pct: float = 0.02,
) -> float:
    """Risk-budget position size capped by the base (profile) position pct.

    ``base_pct`` is the deployment-class default (e.g. 20% core / 15% extended).
    When the stop distance is unknown we cannot size on risk, so we fall back to
    the base pct unchanged. Otherwise size = ``risk_budget_pct / stop_distance``,
    never above ``base_pct``, and clamped up to ``min_position_pct`` only when the
    computed value is positive but below the floor.
    """
    if stop_distance is None or stop_distance <= 0:
        return base_pct
    sized = risk_budget_pct / stop_distance
    pct = min(base_pct, sized)
    if 0.0 < pct < min_position_pct:
        pct = min_position_pct
    return pct


def _atr_pct_from_history(
    history: pd.DataFrame | None,
    as_of: str,
    *,
    days: int = _ATR_PROXY_DAYS,
) -> float | None:
    """Daily true-range ATR proxy (fraction of last close) from 30m bars.

    Aggregates the intraday bars up to and including ``as_of`` into daily
    OHLC, then averages the recent true ranges. Returns ``None`` when there is
    not enough completed-day history.
    """
    if history is None or history.empty:
        return None
    df = history
    if not isinstance(df.index, pd.DatetimeIndex):
        return None
    try:
        cutoff = pd.Timestamp(as_of)
    except (TypeError, ValueError):
        return None
    if cutoff.tzinfo is None and df.index.tz is not None:
        cutoff = cutoff.tz_localize(df.index.tz)
    # Keep bars on/before the as_of trading day (inclusive of that whole day).
    upper = cutoff + pd.Timedelta(days=1)
    if df.index.tz is not None and upper.tzinfo is None:
        upper = upper.tz_localize(df.index.tz)
    df = df[df.index < upper]
    if df.empty:
        return None

    cols = {c.lower(): c for c in df.columns}
    high_col = cols.get("high")
    low_col = cols.get("low")
    close_col = cols.get("close")
    if close_col is None:
        return None

    daily = pd.DataFrame(index=pd.Index(sorted(set(df.index.date))))
    grouped = df.groupby(df.index.date)
    daily["high"] = grouped[high_col].max() if high_col else grouped[close_col].max()
    daily["low"] = grouped[low_col].min() if low_col else grouped[close_col].min()
    daily["close"] = grouped[close_col].last()
    daily = daily.dropna()
    if len(daily) < _ATR_PROXY_MIN_DAYS:
        return None

    prior_close = daily["close"].shift(1)
    true_range = pd.concat(
        [
            daily["high"] - daily["low"],
            (daily["high"] - prior_close).abs(),
            (daily["low"] - prior_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    true_range = true_range.dropna()
    if true_range.empty:
        return None
    window = true_range.tail(days)
    last_close = _float_or_none(daily["close"].iloc[-1])
    if not last_close:
        return None
    atr = float(window.mean())
    return atr / last_close


def annotate_entry_risk_rows(
    rows: list[dict[str, Any]],
    *,
    histories: dict[str, pd.DataFrame],
    as_of: str,
    base_core_pct: float,
    base_extended_pct: float,
    risk_budget_pct: float,
    high_vol_stop_distance_pct: float,
    high_vol_atr_pct: float,
    materialize_sizing: bool,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Annotate entry candidates with risk evidence and optional sizing.

    Non-entry rows pass through untouched. Entry candidates get
    ``entry_risk_*`` evidence fields; when ``materialize_sizing`` is True and a
    stop distance can be computed, ``entry_risk_position_pct`` is set for the
    paper execution simulator to honor. Returns the (possibly cloned) rows and a
    summary dict.
    """
    out: list[dict[str, Any]] = []
    observed_count = 0
    high_vol_count = 0
    materialized_count = 0
    missing_stop_count = 0
    observed_pct_sum = 0.0
    materialized_pct_sum = 0.0
    reason_counts: dict[str, int] = {}

    for row in rows:
        if not _is_entry_candidate(row):
            out.append(row)
            continue

        ticker = str(row.get("ticker") or "").upper()
        clone = dict(row)
        observed_count += 1

        is_extended = str(row.get("deployment_class") or "").upper() == "EXTENDED_ALPHA_QUALIFIED"
        base_pct = float(base_extended_pct if is_extended else base_core_pct)

        distance = stop_distance_pct(row)
        atr_pct = _atr_pct_from_history(histories.get(ticker), as_of)
        gap_pct = _float_or_none(row.get("entry_gap_pct"))

        reasons: list[str] = []
        high_volatility = False
        if distance is not None and distance >= high_vol_stop_distance_pct:
            high_volatility = True
            reasons.append(f"wide_stop_distance>={high_vol_stop_distance_pct:g}")
        if atr_pct is not None and atr_pct >= high_vol_atr_pct:
            high_volatility = True
            reasons.append(f"atr_pct>={high_vol_atr_pct:g}")
        if gap_pct is not None and gap_pct >= 0.04:
            high_volatility = True
            reasons.append("entry_gap_pct>=0.04")

        observed_pct = risk_sized_position_pct(base_pct, distance, risk_budget_pct)

        clone["entry_risk_observed"] = True
        clone["entry_risk_stop_distance_pct"] = round(distance, 6) if distance is not None else None
        clone["entry_risk_atr_pct"] = round(atr_pct, 6) if atr_pct is not None else None
        clone["entry_risk_high_volatility"] = high_volatility
        clone["entry_risk_position_pct_observed"] = round(observed_pct, 6)
        clone["entry_risk_reasons"] = reasons

        observed_pct_sum += observed_pct
        if high_volatility:
            high_vol_count += 1
        for reason in reasons:
            reason_counts[reason] = reason_counts.get(reason, 0) + 1

        if distance is None:
            clone["entry_risk_missing_stop"] = True
            missing_stop_count += 1
        else:
            clone["entry_risk_missing_stop"] = False

        if materialize_sizing and distance is not None:
            clone["entry_risk_position_pct"] = round(observed_pct, 6)
            clone["entry_risk_position_pct_materialized"] = round(observed_pct, 6)
            materialized_count += 1
            materialized_pct_sum += observed_pct

        out.append(clone)

    summary = {
        "observed_count": observed_count,
        "high_volatility_count": high_vol_count,
        "materialized_count": materialized_count,
        "missing_stop_count": missing_stop_count,
        "avg_observed_position_pct": round(observed_pct_sum / observed_count, 6) if observed_count else 0.0,
        "avg_materialized_position_pct": (
            round(materialized_pct_sum / materialized_count, 6) if materialized_count else 0.0
        ),
        "reason_counts": dict(sorted(reason_counts.items())),
    }
    return out, summary
