"""Robust statistics and event features for the AV event selector (v1.1).

Spec §4-§6. Pure functions over already-loaded payloads; no I/O, no thresholds
baked in — thresholds live in AvSelectorConfig and are applied by av_selector.
Conventions: MAD z uses the 1.4826 normal-consistency constant; every function
returns None (never a fabricated number) when its inputs are insufficient.
"""

from __future__ import annotations

from statistics import median
from typing import Any

MAD_K = 1.4826
EPS = 1e-9


# --- robust statistics -------------------------------------------------------


def mad(values: list[float]) -> float:
    med = median(values)
    return median([abs(v - med) for v in values])


def robust_z(value: float, history: list[float], *, min_history: int, mad_floor: float = EPS) -> float | None:
    """(value - rolling_median) / max(1.4826*MAD, mad_floor); None if history too thin."""
    if len(history) < min_history:
        return None
    med = median(history)
    scale = max(MAD_K * mad(history), mad_floor)
    return (value - med) / scale


def empirical_percentile(value: float, history: list[float], *, min_history: int) -> float | None:
    """Fraction of |history| observations <= |value|. None if history too thin."""
    if len(history) < min_history:
        return None
    abs_hist = [abs(v) for v in history]
    return sum(1 for v in abs_hist if v <= abs(value)) / len(abs_hist)


def cross_section_percentile(value: float, peers: list[float]) -> float | None:
    """Percentile rank of |value| among today's |peers| (value included)."""
    if not peers:
        return None
    abs_peers = [abs(v) for v in peers]
    return sum(1 for v in abs_peers if v <= abs(value)) / len(abs_peers)


def mean_of_available(components: list[float | None]) -> float | None:
    """§4.9 — average only what exists; never zero-fill a missing component."""
    present = [c for c in components if c is not None]
    return sum(present) / len(present) if present else None


# --- trading-calendar helpers -------------------------------------------------


def expected_latest_trading_day(as_of: str, calendar: list[str]) -> str | None:
    """Most recent completed trading day at or before `as_of`."""
    on_or_before = [d for d in calendar if d <= as_of]
    return max(on_or_before) if on_or_before else None


def event_age_trading_days(event_day: str, as_of: str, calendar: list[str]) -> int | None:
    """Trading days elapsed from event_day to as_of (0 = same session)."""
    days = sorted(d for d in calendar if event_day <= d <= as_of)
    if not days or days[0] != event_day:
        # event fell on a non-trading day: age counts from the next session
        days = [event_day, *sorted(d for d in calendar if event_day < d <= as_of)]
    return len(days) - 1 if days else None


# --- T1: revision features (§4) ------------------------------------------------


def pick_fiscal_row(
    estimates: list[dict[str, Any]],
    *,
    as_of: str,
    horizon: str = "fiscal year",
) -> dict[str, Any] | None:
    """Nearest future fiscal period of the given horizon — explicit fiscal anchor,
    never a positional 'FY1' (§4.3)."""
    rows = [
        r
        for r in estimates
        if str(r.get("horizon") or "") == horizon
        and str(r.get("date") or "") >= as_of
        and r.get("eps_estimate_average") not in (None, "")
    ]
    rows.sort(key=lambda r: str(r.get("date")))
    return rows[0] if rows else None


def match_fiscal_row(
    estimates: list[dict[str, Any]],
    *,
    fiscal_date_ending: str,
    horizon: str = "fiscal year",
) -> dict[str, Any] | None:
    """Same fiscal_date_ending + horizon in another snapshot; None means the
    period rolled over — comparing across it would fake a revision (§4.3)."""
    for row in estimates:
        if (
            str(row.get("date") or "") == fiscal_date_ending
            and str(row.get("horizon") or "") == horizon
        ):
            return row
    return None


def _num(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out


def revision_features(
    *,
    current_row: dict[str, Any],
    baseline_eps: float,
    price: float,
    snapshot_gap_days: float,
    scale_floor: float,
    mover_row: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Deltas of the consensus EPS vs an aligned baseline (§4.4).

    Near-zero / sign-crossing bases invalidate the relative percentage; the
    absolute and price-scaled deltas remain the usable magnitudes.
    """
    eps_now = _num(current_row.get("eps_estimate_average"))
    if eps_now is None or price <= 0 or snapshot_gap_days <= 0:
        return None
    delta_abs = eps_now - baseline_eps
    pct_valid = abs(baseline_eps) >= scale_floor and (eps_now * baseline_eps) > 0
    delta_scaled = delta_abs / max(abs(baseline_eps), scale_floor)
    features: dict[str, Any] = {
        "eps_now": eps_now,
        "eps_baseline": baseline_eps,
        "delta_abs": delta_abs,
        "delta_scaled": delta_scaled,
        "delta_price_scaled": delta_abs / price,
        "relative_pct_valid": pct_valid,
        "revision_velocity": delta_scaled / snapshot_gap_days,
        "snapshot_gap_days": snapshot_gap_days,
    }
    # Mover counts come from `mover_row` (the nearest fiscal-QUARTER row) when
    # the caller supplies one: the vendor's fiscal-YEAR rows carry a dead 7d
    # down-count (0 positive values across the whole cache, 07-21..08-25,
    # while the same rows' up_7d populates) — quarterly rows carry both sides
    # fine, and the analysts revising the quarter are the ones moving the
    # consensus this family measures. The FY row keeps the consensus math.
    src = mover_row or current_row
    up = _num(src.get("eps_estimate_revision_up_trailing_7_days")) or 0.0
    # On an FY-only fallback the down field is still dead vendor-side:
    # `or 0.0` made breadth degenerate to 1.0 whenever anyone revised up, and
    # committees read "breadth 1.0 / 0 down" as unanimous endorsement on names
    # whose consensus was falling (FLNC/IONQ/SHAZ, 208-transcript audit).
    down_raw = _num(src.get("eps_estimate_revision_down_trailing_7_days"))
    down = down_raw or 0.0
    coverage = _num(src.get("eps_estimate_analyst_count"))
    features["analyst_count"] = coverage
    features["revision_up_7d"] = up
    features["revision_down_7d"] = down_raw
    # §4.5 — breadth/participation are about who moved, never the coverage count.
    # An unknown down-count makes net breadth unknowable; participation with
    # down=0 is still a defensible lower bound ("at least this share moved").
    features["revision_breadth"] = (
        (up - down) / max(up + down, 1.0) if down_raw is not None else None
    )
    features["revision_participation"] = (up + down) / max(coverage or 0.0, 1.0)
    rev_now = _num(current_row.get("revenue_estimate_average"))
    features["revenue_now"] = rev_now
    return features


def revenue_delta_scaled(
    current_row: dict[str, Any], baseline_revenue: float | None, scale_floor: float = 1.0
) -> float | None:
    rev_now = _num(current_row.get("revenue_estimate_average"))
    if rev_now is None or baseline_revenue is None or abs(baseline_revenue) < scale_floor:
        return None
    return (rev_now - baseline_revenue) / abs(baseline_revenue)


# --- T2: earnings features (§5) -------------------------------------------------


def standardized_unexpected_earnings(
    *, actual_eps: float | None, consensus_eps: float | None, price: float | None
) -> float | None:
    if actual_eps is None or consensus_eps is None or not price or price <= 0:
        return None
    return (actual_eps - consensus_eps) / max(price, EPS)


def filing_completeness_score(report_row: dict[str, Any]) -> float:
    """ponytail: proxy score — fraction of populated report fields; a real
    filing-parse (guidance/margins/cash flow) upgrades this when the filing
    adapter lands."""
    fields = ("reportedEPS", "estimatedEPS", "surprise", "surprisePercentage", "reportedDate")
    present = sum(1 for f in fields if report_row.get(f) not in (None, "", "None"))
    return present / len(fields)


def daily_closes_and_volumes(
    daily_payload: dict[str, Any],
) -> tuple[list[str], dict[str, float], dict[str, float], dict[str, float]]:
    """(sorted dates, raw close, adjusted close, raw dollar volume) from a cached
    TIME_SERIES_DAILY_ADJUSTED payload."""
    series_key = next((k for k in daily_payload if "Time Series" in k), None)
    rows = daily_payload.get(series_key) or {}
    dates = sorted(rows)
    raw_close: dict[str, float] = {}
    adj_close: dict[str, float] = {}
    dollar_vol: dict[str, float] = {}
    for d in dates:
        bar = rows[d]
        rc = _num(bar.get("4. close"))
        ac = _num(bar.get("5. adjusted close"))
        vol = _num(bar.get("6. volume"))
        if rc is None or ac is None or vol is None:
            continue
        raw_close[d] = rc
        adj_close[d] = ac
        dollar_vol[d] = rc * vol
    return dates, raw_close, adj_close, dollar_vol


def day0_return(adj_close: dict[str, float], dates: list[str], day0: str) -> float | None:
    if day0 not in adj_close:
        return None
    prior = [d for d in dates if d < day0 and d in adj_close]
    if not prior:
        return None
    prev = adj_close[prior[-1]]
    return adj_close[day0] / prev - 1.0 if prev > 0 else None


def dollar_volume_z(
    dollar_vol: dict[str, float], dates: list[str], day0: str, *, lookback: int = 60
) -> float | None:
    if day0 not in dollar_vol:
        return None
    prior = [dollar_vol[d] for d in dates if d < day0 and d in dollar_vol][-lookback:]
    return robust_z(dollar_vol[day0], prior, min_history=20, mad_floor=1.0)


def median_dollar_volume(
    dollar_vol: dict[str, float], dates: list[str], *, as_of: str, window: int = 20
) -> float | None:
    vals = [dollar_vol[d] for d in dates if d <= as_of and d in dollar_vol][-window:]
    if len(vals) < window:
        return None
    return median(vals)
