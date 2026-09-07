"""src/v3/agents/investment/sip_h1_eval.py

Pre-registered H1 evaluator ("high-RVOL momentum continuation") for the SIP
universe ledger. Spec freeze commit 1c669a058. Frozen constants below live
ONLY here and in `sip_universe.py` — do not adjust without a new spec freeze.
Observation-only: feeds no gate, score, selector, or execution.

Reuses `breadth_eval`'s bootstrap machinery (do not duplicate the bootstrap).
"""
from __future__ import annotations

import random
from datetime import date, timedelta
from statistics import mean
from typing import Any

from v3.agents.investment.shadow_live.breadth_eval import (
    BOOTSTRAP_CI,
    BOOTSTRAP_RESAMPLES,
    bootstrap_diff_ci,
    nonoverlapping_indices,
)

CLOSE_LOCATION_MIN = 0.67
HORIZONS = (2, 5, 10)
PRIMARY_HORIZON = 5
NONOVERLAP_GAP = 5
N_EFF_MIN = 30
BOOTSTRAP_SEED = 20260713
SPEC_FREEZE_SHA = "1c669a058"

# Integrity amendment (spec freeze f763faaf8, 2026-07-16 — pre-registered while
# all accrued signal events' forward returns were still unmatured). Every
# behavioral change is conservative-direction only: harder to reach
# `effective`, never easier.
MIN_DISTINCT_DAYS = 15
DATA_INTEGRITY_DROP_MAX = 0.05
AMENDMENT_SPEC_SHA = "f763faaf8"
UNIVERSE_BOUNDARY = (
    "union(yahoo_screeners(most_actives, day_gainers, growth_technology_stocks),"
    " legacy_pool_cache, watchlist) intersect frozen SIP thresholds"
    " (sip_universe.py) — an attention-list feed, not the full market"
)


def tag_cohorts(row: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Split one ledger row's tickers into (signal, control).

    Signal: close_location = (close-low)/(high-low) >= CLOSE_LOCATION_MIN AND
    close > vwap. Control: same-row members that fail that test. Any ticker
    missing high/low/close/vwap, or with high == low, is excluded from BOTH.
    """
    signal: list[str] = []
    control: list[str] = []
    for t in row.get("tickers") or []:
        high, low, close, vwap = t.get("high"), t.get("low"), t.get("close"), t.get("vwap")
        if None in (high, low, close, vwap) or high == low:
            continue
        close_location = (close - low) / (high - low)
        if close_location >= CLOSE_LOCATION_MIN and close > vwap:
            signal.append(t["ticker"])
        else:
            control.append(t["ticker"])
    return signal, control


def dedup_nonoverlap(
    events: list[tuple[str, str]], axis_index: dict[str, int]
) -> list[tuple[str, str]]:
    """Per-ticker chronological, keep entries >= NONOVERLAP_GAP QQQ-axis days apart.

    Reuses breadth_eval's generic greedy gap logic per ticker group. An event
    whose date isn't on the axis can't be gap-compared and is dropped (it will
    also fail forward-return attachment).
    """
    by_ticker: dict[str, list[int]] = {}
    for ticker, dt in events:
        idx = axis_index.get(dt)
        if idx is None:
            continue
        by_ticker.setdefault(ticker, []).append(idx)
    idx_to_date = {idx: dt for dt, idx in axis_index.items()}
    kept: list[tuple[str, str]] = []
    for ticker, idxs in by_ticker.items():
        for idx in nonoverlapping_indices(idxs, gap=NONOVERLAP_GAP):
            kept.append((ticker, idx_to_date[idx]))
    return kept


def _by_day(events: list[tuple[str, float]]) -> dict[str, list[float]]:
    grouped: dict[str, list[float]] = {}
    for day, ret in events:
        grouped.setdefault(day, []).append(ret)
    return grouped


def _cluster_diffs(
    signal_by_day: dict[str, list[float]], control_by_day: dict[str, list[float]]
) -> list[float] | None:
    """Sorted day-cluster bootstrap diffs for the event-pooled mean difference
    (amendment f763faaf8): within each cohort independently, resample its
    distinct dates with replacement and pool ALL events of each drawn date.
    Same seed / resamples as the parent spec. With one event per date this
    reduces exactly to the event-iid bootstrap.
    """
    if not signal_by_day or not control_by_day:
        return None
    rng = random.Random(BOOTSTRAP_SEED)
    signal_days = list(signal_by_day)
    control_days = list(control_by_day)
    diffs: list[float] = []
    for _ in range(BOOTSTRAP_RESAMPLES):
        s = [r for d in rng.choices(signal_days, k=len(signal_days)) for r in signal_by_day[d]]
        c = [r for d in rng.choices(control_days, k=len(control_days)) for r in control_by_day[d]]
        diffs.append(mean(s) - mean(c))
    diffs.sort()
    return diffs


def _quantile_ci(diffs: list[float], ci: float) -> tuple[float, float]:
    """Two-sided quantile CI over pre-sorted bootstrap diffs — the same index
    math the parent spec used at BOOTSTRAP_CI, now for any level (the H2
    family's Bonferroni-corrected level reads a second pair of quantiles off
    the SAME resamples; d62be3461)."""
    lo_idx = int((1 - ci) / 2 * BOOTSTRAP_RESAMPLES)
    hi_idx = min(BOOTSTRAP_RESAMPLES - 1, int((1 + ci) / 2 * BOOTSTRAP_RESAMPLES) - 1)
    return diffs[lo_idx], diffs[hi_idx]


def _cluster_diff_ci(
    signal_by_day: dict[str, list[float]], control_by_day: dict[str, list[float]]
) -> tuple[float | None, float | None]:
    """The parent spec's CI at BOOTSTRAP_CI (kept for exact-behavior reuse)."""
    diffs = _cluster_diffs(signal_by_day, control_by_day)
    if diffs is None:
        return None, None
    return _quantile_ci(diffs, BOOTSTRAP_CI)


def _verdict(
    signal_events: list[tuple[str, float]],
    control_events: list[tuple[str, float]],
    *,
    n_missing_signal: int = 0,
    n_missing_control: int = 0,
    direction: str = "up",
    family_ci: float | None = None,
) -> dict[str, Any]:
    """Three-value(+integrity) verdict, flipped for H1's directionality:
    effective means signal beats control (continuation), so the FULL primary
    CI of (signal - control) must sit above zero.

    Amendment f763faaf8 — frozen gate order:
      1. n_eff < N_EFF_MIN or control empty      -> inconclusive-underpowered
      2. signal distinct days < MIN_DISTINCT_DAYS -> inconclusive-underpowered
      3. signal missing-frac > DATA_INTEGRITY_DROP_MAX
                                                 -> inconclusive-data-integrity
      4. day-cluster CI low > 0 -> effective, else ineffective
    The event-iid CI is reported as a diagnostic; it decides nothing. Control
    missing events are reported, never gated (a vanished control crash only
    makes `effective` harder — already conservative).

    Registered-hypothesis parameterization (2bcd8792f + d62be3461); H1's
    defaults leave its output byte-identical:
      direction="down" flips step 4 to CI high < 0 (a pre-registered fade).
      family_ci adds the Bonferroni-corrected CI off the SAME resamples;
      `effective` then requires the CORRECTED CI clear in-direction, while
      clearing only the nominal CI reports `nominal-effective`.
    """
    signal_fwd = [r for _, r in signal_events]
    control_fwd = [r for _, r in control_events]
    signal_by_day = _by_day(signal_events)
    control_by_day = _by_day(control_events)
    n_eff = len(signal_fwd)
    mature_signal = n_eff + n_missing_signal
    result: dict[str, Any] = {
        "verdict": None,
        "underpowered_reason": None,
        "n_eff": n_eff,
        "n_control": len(control_fwd),
        "n_distinct_days_signal": len(signal_by_day),
        "n_distinct_days_control": len(control_by_day),
        "n_missing_signal": n_missing_signal,
        "n_missing_control": n_missing_control,
        "ci_low": None,
        "ci_high": None,
        "ci_iid_low": None,
        "ci_iid_high": None,
        "signal_mean": mean(signal_fwd) if signal_fwd else None,
        "control_mean": mean(control_fwd) if control_fwd else None,
    }
    if n_eff < N_EFF_MIN or not control_fwd:
        result["verdict"] = "inconclusive-underpowered"
        result["underpowered_reason"] = "n_eff"
        return result
    if len(signal_by_day) < MIN_DISTINCT_DAYS:
        result["verdict"] = "inconclusive-underpowered"
        result["underpowered_reason"] = "distinct_days"
        return result
    if mature_signal and n_missing_signal / mature_signal > DATA_INTEGRITY_DROP_MAX:
        result["verdict"] = "inconclusive-data-integrity"
        return result
    diffs = _cluster_diffs(signal_by_day, control_by_day)
    lo, hi = (None, None) if diffs is None else _quantile_ci(diffs, BOOTSTRAP_CI)
    result["ci_low"], result["ci_high"] = lo, hi
    result["ci_iid_low"], result["ci_iid_high"] = bootstrap_diff_ci(
        signal_fwd, control_fwd, seed=BOOTSTRAP_SEED
    )

    def _clears(low: float | None, high: float | None) -> bool:
        if direction == "down":
            return high is not None and high < 0
        return low is not None and low > 0

    if family_ci is None:
        result["verdict"] = "effective" if _clears(lo, hi) else "ineffective"
        return result
    fam_lo, fam_hi = (None, None) if diffs is None else _quantile_ci(diffs, family_ci)
    result["ci_family_low"], result["ci_family_high"] = fam_lo, fam_hi
    result["family_ci_level"] = family_ci
    if _clears(fam_lo, fam_hi):
        result["verdict"] = "effective"
    elif _clears(lo, hi):
        result["verdict"] = "nominal-effective"
    else:
        result["verdict"] = "ineffective"
    return result


def _catalyst_fields(
    ticker_row: dict[str, Any], backfill_entry: dict[str, Any] | None
) -> tuple[bool | None, str]:
    """(earnings_window, catalyst_family) for one event — scan-time fields
    first, the backfill sidecar for pre-capture rows, honest unknowns last.
    Membership is never recomputed from later knowledge here (f1a4b268a).
    """
    if "catalyst_family" in ticker_row:
        return ticker_row.get("earnings_window"), ticker_row.get("catalyst_family") or "unclassified"
    if backfill_entry:
        return (
            backfill_entry.get("earnings_window"),
            backfill_entry.get("catalyst_family") or "unclassified",
        )
    return None, "unclassified"


def _catalyst_slices(
    primary: dict[str, list[tuple[str, str, float]]],
    catalyst_map: dict[tuple[str, str], tuple[bool | None, str]],
) -> dict[str, Any]:
    """Pre-registered DESCRIPTIVE slices (f1a4b268a) of the primary-horizon
    events by earnings_window and catalyst_family. No verdict semantics —
    underpowered by construction; hypothesis generation for H2 only.
    """
    def _bucket(events: list[float]) -> dict[str, Any]:
        return {"n": len(events), "mean": mean(events) if events else None}

    window_returns: dict[str, dict[str, list[float]]] = {
        k: {"signal": [], "control": []} for k in ("true", "false", "null")
    }
    family_returns: dict[str, dict[str, list[float]]] = {}
    for cohort, events in primary.items():
        for ticker, day, value in events:
            window, family = catalyst_map.get((day, ticker), (None, "unclassified"))
            window_key = "null" if window is None else str(bool(window)).lower()
            window_returns[window_key][cohort].append(value)
            family_returns.setdefault(family, {"signal": [], "control": []})[cohort].append(value)
    return {
        "note": "descriptive only (f1a4b268a); no verdict semantics",
        "earnings_window": {
            key: {cohort: _bucket(vals) for cohort, vals in cohorts.items()}
            for key, cohorts in window_returns.items()
        },
        "catalyst_family": {
            family: {cohort: _bucket(vals) for cohort, vals in cohorts.items()}
            for family, cohorts in sorted(family_returns.items())
        },
    }


def evaluate_hypothesis(
    rows: list[dict[str, Any]],
    *,
    price_service: Any,
    tagger: Any,
    provenance: dict[str, Any],
    direction: str = "up",
    family_ci: float | None = None,
    catalyst_backfill: dict[str, dict[str, dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """The generic registered-hypothesis pipeline (2bcd8792f + d62be3461):
    tag cohorts via `tagger(row) -> (signal, control)`, dedup non-overlap,
    attach forward returns on the QQQ trading-day axis (priced at evaluation
    time, forward-only), and emit the verdict on the primary horizon in the
    pre-registered `direction`, family-corrected when `family_ci` is set.
    `provenance` leads every report (spec shas, universe boundary, id).
    Statistics constants are H1's, frozen — parameterizing the cohort split
    and direction is the ONLY generalization.

    `catalyst_backfill`: {date: {ticker: {earnings_window, catalyst_family}}}
    from the Stage-0 sidecar, supplying catalyst membership for rows written
    before capture landed (the ledger itself is never mutated).
    """
    signal_events: list[tuple[str, str]] = []
    control_events: list[tuple[str, str]] = []
    excluded_total = 0
    catalyst_map: dict[tuple[str, str], tuple[bool | None, str]] = {}
    for row in rows:
        sig, ctl = tagger(row)
        row_date = row.get("date")
        signal_events.extend((t, row_date) for t in sig)
        control_events.extend((t, row_date) for t in ctl)
        excluded_total += len(row.get("tickers") or []) - len(sig) - len(ctl)
        backfill_row = (catalyst_backfill or {}).get(row_date) or {}
        for t in row.get("tickers") or []:
            catalyst_map[(row_date, t["ticker"])] = _catalyst_fields(
                t, backfill_row.get(t["ticker"])
            )

    _zero_attachment = {"ok": 0, "imputed_terminal": 0, "missing": 0, "immature": 0}
    base: dict[str, Any] = {
        **provenance,
        "primary_horizon": PRIMARY_HORIZON,
        "n_eff_min": N_EFF_MIN,
        "rows_evaluated": len(rows),
        "signal_events_total": len(signal_events),
        "control_events_total": len(control_events),
        "excluded_total": excluded_total,
    }

    if not signal_events and not control_events:
        return {**base, **_verdict([], [], direction=direction, family_ci=family_ci),
                 "signal_events_deduped": 0,
                 "control_events_deduped": 0, "horizons": {},
                 "forward_attachment": {"signal": dict(_zero_attachment),
                                        "control": dict(_zero_attachment)},
                 "catalyst_slices": _catalyst_slices(
                     {"signal": [], "control": []}, catalyst_map)}

    dates = [d for _, d in (*signal_events, *control_events)]
    span_start = min(dates)
    # Clamp to today: PriceService fail-closes on future end dates, and an
    # unclamped span (last event + horizon padding) is ALWAYS in the future
    # while events are accruing — which silently emptied the QQQ axis and
    # dropped every event as off-axis. Recent events simply attach as
    # `immature` until the axis grows past their horizon.
    padded_end = date.fromisoformat(max(dates)) + timedelta(days=max(HORIZONS) * 2 + 10)
    span_end = min(padded_end, date.today()).isoformat()

    try:
        qqq = price_service.get_price_range("QQQ", span_start, span_end)
    except Exception:
        qqq = []
    axis = [r["date"] for r in qqq]
    axis_index = {d: i for i, d in enumerate(axis)}

    signal_keep = dedup_nonoverlap(signal_events, axis_index)
    control_keep = dedup_nonoverlap(control_events, axis_index)

    tickers = {t for t, _ in (*signal_keep, *control_keep)}
    closes: dict[str, dict[str, float]] = {}
    for ticker in tickers:
        try:
            rng = price_service.get_price_range(ticker, span_start, span_end)
        except Exception:
            continue  # failed fetch drops the ticker from forward attachment
        closes[ticker] = {r["date"]: r["close"] for r in rng}

    def forward(ticker: str, entry_date: str, horizon: int) -> tuple[float | None, str]:
        """(return, status) — statuses per amendment f763faaf8:
        ok / imputed_terminal (delist/halt carry-forward of the last close in
        [base, future]) / immature (axis too short — not a data defect) /
        missing (no series or no base close at evaluation time).
        """
        idx = axis_index.get(entry_date)
        if idx is None:
            return None, "missing"  # unreachable post-dedup; defensive
        fut = idx + horizon
        if fut >= len(axis):
            return None, "immature"
        base_date, future_date = axis[idx], axis[fut]
        prices = closes.get(ticker)
        if not prices or not prices.get(base_date):
            return None, "missing"
        if future_date in prices:
            return prices[future_date] / prices[base_date] - 1.0, "ok"
        carry = max((d for d in prices if base_date <= d <= future_date), default=None)
        if carry is None:
            return None, "missing"
        return prices[carry] / prices[base_date] - 1.0, "imputed_terminal"

    horizons: dict[str, Any] = {}
    for h in HORIZONS:
        sig_fwd = [v for t, d in signal_keep if (v := forward(t, d, h)[0]) is not None]
        ctl_fwd = [v for t, d in control_keep if (v := forward(t, d, h)[0]) is not None]
        horizons[str(h)] = {
            "signal_mean": mean(sig_fwd) if sig_fwd else None,
            "control_mean": mean(ctl_fwd) if ctl_fwd else None,
            "n_signal": len(sig_fwd),
            "n_control": len(ctl_fwd),
        }

    # Primary horizon: attach with full status accounting (the integrity gate's
    # inputs). Events with returns keep their DATE so the cluster bootstrap can
    # group them by session.
    attachment = {"signal": dict(_zero_attachment), "control": dict(_zero_attachment)}
    primary: dict[str, list[tuple[str, str, float]]] = {"signal": [], "control": []}
    for cohort, kept in (("signal", signal_keep), ("control", control_keep)):
        for ticker, d in kept:
            value, status = forward(ticker, d, PRIMARY_HORIZON)
            attachment[cohort][status] += 1
            if value is not None:
                primary[cohort].append((ticker, d, value))

    return {
        **base,
        **_verdict(
            [(d, v) for _, d, v in primary["signal"]],
            [(d, v) for _, d, v in primary["control"]],
            n_missing_signal=attachment["signal"]["missing"],
            n_missing_control=attachment["control"]["missing"],
            direction=direction,
            family_ci=family_ci,
        ),
        "signal_events_deduped": len(signal_keep),
        "control_events_deduped": len(control_keep),
        "horizons": horizons,
        "forward_attachment": attachment,
        "catalyst_slices": _catalyst_slices(primary, catalyst_map),
    }


def evaluate_h1(
    rows: list[dict[str, Any]],
    *,
    price_service: Any,
    catalyst_backfill: dict[str, dict[str, dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """H1 (1c669a058 + f763faaf8), exactly as before the generalization: the
    generic pipeline at H1's frozen parameterization — `tag_cohorts`, "up",
    no family correction, the keyhole universe-boundary provenance.
    """
    return evaluate_hypothesis(
        rows,
        price_service=price_service,
        tagger=tag_cohorts,
        provenance={
            "spec_freeze_sha": SPEC_FREEZE_SHA,
            "amendment_spec_sha": AMENDMENT_SPEC_SHA,
            "universe_boundary": UNIVERSE_BOUNDARY,
        },
        catalyst_backfill=catalyst_backfill,
    )
