"""Setup-first Lester swing backtest.

Observation-only research harness for the proposed setup-first Lester frame.
It uses only daily OHLC prices available as of each decision day, then reuses
the existing buy-set race accounting for next-open entry, fixed holding windows,
paired full-pool diffs, and symmetric power verdicts.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from mypeice.agents.investment.shadow_live.buyset_race import (
    Panel,
    _calendar,
    _price_on,
    _race_window,
    cohort_basket_return,
    curve_metrics,
    daily_selector_buyset,
    run_daily_buyset_nav,
    verdict_three_value,
)
from mypeice.agents.investment.shadow_live.pool_buy_hold_baseline import (
    compute_equal_weight_buy_hold,
)

SETUP_PRIORITY: tuple[str, ...] = (
    "stage2_pullback",
    "momentum_breakout",
    "theme_rotation",
)


def classify_price_setup(
    panel: Panel,
    ticker: str,
    as_of: str,
    *,
    calendar: list[str] | None = None,
) -> dict[str, Any]:
    """Classify one ticker into a price-only setup family as of ``as_of``.

    This is intentionally transparent and low ambition: it is a backfillable
    daily-price proxy for setup research, not Lester's production router.
    """
    ticker = str(ticker).upper()
    calendar = calendar if calendar is not None else _calendar(panel)
    upto_days = [day for day in calendar if day <= as_of]
    if not upto_days:
        return _setup_state(ticker, as_of, "insufficient_history", None, 0.0)
    as_of = upto_days[-1]
    idx = calendar.index(as_of)
    series = panel.get(ticker) or []
    close = _price_on(series, as_of, "close")
    if close is None:
        return _setup_state(ticker, as_of, "insufficient_history", None, 0.0)

    lookback_days = calendar[max(0, idx - 20) : idx + 1]
    closes = [_price_on(series, day, "close") for day in lookback_days]
    closes = [value for value in closes if value is not None and value > 0.0]
    if len(closes) < 6:
        return _setup_state(ticker, as_of, "insufficient_history", close, 0.0)

    peak = max(closes)
    drawdown = close / peak - 1.0 if peak > 0.0 else 0.0
    start = closes[0]
    trend_return = close / start - 1.0 if start > 0.0 else 0.0
    short_return = close / closes[-4] - 1.0 if len(closes) >= 4 and closes[-4] > 0 else 0.0

    if trend_return > 0.18 and drawdown > -0.025:
        # Strong near-high extension is useful context, but not an actionable
        # setup-first buy family by default because it risks chasing.
        score = trend_return + max(short_return, 0.0)
        family = "extended_momentum_risk"
    elif trend_return > 0.06 and -0.14 <= drawdown <= -0.025:
        # A constructive pullback wants a prior advance and enough cooling-off
        # to avoid chasing the exact high. Score is only an intra-family sorter.
        score = trend_return + min(abs(drawdown), 0.14) - max(0.0, -short_return) * 0.25
        family = "stage2_pullback"
    elif trend_return > 0.08 and drawdown > -0.02 and short_return > 0.0:
        score = trend_return + short_return
        family = "momentum_breakout"
    elif trend_return > 0.03 and drawdown > -0.08:
        score = trend_return - abs(drawdown) * 0.5
        family = "theme_rotation"
    else:
        score = trend_return - abs(drawdown)
        family = "no_current_edge"

    return _setup_state(ticker, as_of, family, close, score, drawdown, trend_return)


def setup_first_buyset(
    candidates: list[dict[str, Any]],
    *,
    n: int = 3,
    setup_priority: tuple[str, ...] = SETUP_PRIORITY,
) -> list[str]:
    """Pick names by setup family first, score second."""
    priority = {family: i for i, family in enumerate(setup_priority)}
    scored: list[tuple[int, float, str]] = []
    for row in candidates:
        ticker = str(row.get("ticker") or "").upper()
        family = str(row.get("setup_family") or "")
        if not ticker or family not in priority:
            continue
        try:
            score = float(row.get("setup_score") or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        scored.append((priority[family], -score, ticker))
    scored.sort()
    return [ticker for _, _, ticker in scored[:n]]


def run_setup_first_swing_backtest(
    *,
    panel: Panel,
    universe_rows: list[dict[str, Any]],
    decision_dates: list[str],
    holding_days_grid: tuple[int, ...] = (5, 10, 21),
    top_n: int = 3,
    initial_capital: float = 1_000_000.0,
    min_n: int = 30,
    frequency: str = "daily",
) -> dict[str, Any]:
    """Run the setup-first daily-price policy against the full pool baseline."""
    calendar = _calendar(panel)
    decision_dates = [d for d in sorted(set(decision_dates)) if d in calendar]
    eligible = _eligible_tickers(universe_rows, panel)
    eligible_set = set(eligible)

    by_holding: dict[str, Any] = {}
    for holding_days in holding_days_grid:
        dd = _decision_schedule(decision_dates, holding_days, frequency)
        if not dd:
            continue
        stride = _schedule_stride(holding_days, frequency)
        overlaps = stride < holding_days
        window = _race_window(dd, holding_days, calendar)
        full_pool = _buy_hold_arm(panel, eligible, window, initial_capital)

        setup_candidates_by_date = {
            day: [
                classify_price_setup(panel, ticker, day, calendar=calendar)
                for ticker in eligible
            ]
            for day in dd
        }
        setup_buysets = {
            day: [t for t in setup_first_buyset(rows, n=top_n) if t in eligible_set]
            for day, rows in setup_candidates_by_date.items()
        }
        momentum_buysets = {
            day: [
                t
                for t in daily_selector_buyset(
                    panel, day, eligible=eligible, n=top_n, calendar=calendar
                )
                if t in eligible_set
            ]
            for day in dd
        }

        slice_fraction = min(1.0, stride / holding_days)
        setup_arm = _laddered_arm(
            panel, setup_buysets, holding_days, initial_capital, setup_candidates_by_date,
            eligible, dd, calendar, min_n, slice_fraction=slice_fraction,
        )
        momentum_arm = _laddered_arm(
            panel, momentum_buysets, holding_days, initial_capital, {}, eligible, dd,
            calendar, min_n, slice_fraction=slice_fraction,
        )
        if overlaps:
            setup_arm = _mark_overlapping_window_verdict(setup_arm, holding_days, stride)
            momentum_arm = _mark_overlapping_window_verdict(momentum_arm, holding_days, stride)

        by_holding[f"holding_{holding_days}d"] = {
            "window": {"start": window[0], "end": window[1]},
            "decision_days": len(dd),
            "schedule": {
                "frequency": frequency,
                "stride_trading_days": stride,
                "overlapping_labels": overlaps,
            },
            "equal_weight_hold": full_pool,
            "daily_momentum_topn": momentum_arm,
            "setup_first_topn": setup_arm,
        }

    return {
        "contract": "setup_first_swing_backtest_v0",
        "evidence_grade": "same_pool_price_setup_policy_backtest_not_full_lester_promotion",
        "selector": "price_only_setup_family_first_score_tiebreaker",
        "arms": ["equal_weight_hold", "daily_momentum_topn", "setup_first_topn"],
        "execution": {
            "entry": "next_trading_day_open",
            "weighting": "equal_weight_within_buyset",
            "accounting": "existing_buyset_race_laddered_book",
            "frequency": frequency,
        },
        "honest_limits": (
            "not_full_lester_promotion; conditional on TODAY's eligible pool "
            "(survivorship); daily price-only setup proxy; no news/event/thesis "
            "features; no intraday 30m router state; no broker sizing"
        ),
        "eligible_count": len(eligible),
        "input_decision_days": len(decision_dates),
        "top_n": top_n,
        "by_holding_days": by_holding,
    }


def _setup_state(
    ticker: str,
    as_of: str,
    family: str,
    close: float | None,
    score: float,
    drawdown: float | None = None,
    trend_return: float | None = None,
) -> dict[str, Any]:
    return {
        "ticker": ticker,
        "as_of": as_of,
        "setup_family": family,
        "setup_score": round(score, 10),
        "close": close,
        "drawdown_from_20d_high": round(drawdown, 10) if drawdown is not None else None,
        "trend_return": round(trend_return, 10) if trend_return is not None else None,
    }


def _eligible_tickers(universe_rows: list[dict[str, Any]], panel: Panel) -> list[str]:
    out: list[str] = []
    for row in universe_rows:
        ticker = str(row.get("ticker") or "").upper()
        if not ticker or ticker not in panel:
            continue
        if not row.get("paper_trade_eligible", True):
            continue
        if row.get("watch_only") is True:
            continue
        if row.get("price_data_available") is False:
            continue
        out.append(ticker)
    return sorted(set(out))


def _decision_schedule(
    decision_dates: list[str], holding_days: int, frequency: str
) -> list[str]:
    if frequency == "non_overlapping":
        return decision_dates[::holding_days]
    if frequency == "weekly":
        return decision_dates[::5]
    if frequency == "daily":
        return decision_dates
    raise ValueError(f"Unsupported frequency: {frequency}")


def _schedule_stride(holding_days: int, frequency: str) -> int:
    if frequency == "daily":
        return 1
    if frequency == "weekly":
        return 5
    if frequency == "non_overlapping":
        return holding_days
    raise ValueError(f"Unsupported frequency: {frequency}")


def _buy_hold_arm(
    panel: Panel, eligible: list[str], window: tuple[str, str], initial_capital: float
) -> dict[str, Any]:
    result = compute_equal_weight_buy_hold(
        panel=panel,
        tickers=eligible,
        start_date=window[0],
        end_date=window[1],
        initial_capital=initial_capital,
    )
    values = [point["value"] for point in result["equity_curve"]]
    return {
        "role": "benchmark_bh_full_pool",
        "metrics": curve_metrics(values, initial_capital=initial_capital),
        "included_count": len(result["included_tickers"]),
    }


def _laddered_arm(
    panel: Panel,
    buyset_by_date: dict[str, list[str]],
    holding_days: int,
    initial_capital: float,
    candidates_by_date: dict[str, list[dict[str, Any]]],
    eligible: list[str],
    decision_dates: list[str],
    calendar: list[str],
    min_n: int,
    *,
    slice_fraction: float | None = None,
) -> dict[str, Any]:
    nav = run_daily_buyset_nav(
        panel=panel,
        buyset_by_date=buyset_by_date,
        holding_days=holding_days,
        initial_capital=initial_capital,
        slice_fraction=slice_fraction,
    )
    values = [point["value"] for point in nav["equity_curve"]]
    metrics = curve_metrics(values, initial_capital=initial_capital)
    for key in (
        "empty_days",
        "avg_active_cohorts",
        "capital_utilization_rate",
        "avg_gross_exposure",
        "peak_gross_exposure",
    ):
        metrics[key] = nav["metrics"].get(key)
    if slice_fraction is not None:
        metrics["scheduled_slice_fraction"] = slice_fraction
        metrics["exposure_note"] = (
            "non_overlapping_schedule_uses_full_slice; avg_gross_exposure is the "
            "cleaner exposure read than the legacy daily capital_utilization_rate"
        )
    diffs = _paired_diffs_vs_full_pool(
        panel, buyset_by_date, eligible, decision_dates, holding_days, calendar
    )
    family_counts = Counter(
        row.get("setup_family")
        for rows in candidates_by_date.values()
        for row in rows
        if row.get("setup_family")
    )
    ever_bought = sorted({t for names in buyset_by_date.values() for t in names})
    return {
        "metrics": metrics,
        "names_ever_bought": len(ever_bought),
        "setup_family_counts": dict(sorted(family_counts.items())),
        "verdict_vs_full_pool": verdict_three_value(diffs, min_n=min_n),
    }


def _mark_overlapping_window_verdict(
    arm: dict[str, Any], holding_days: int, stride: int
) -> dict[str, Any]:
    raw = dict(arm.get("verdict_vs_full_pool") or {})
    raw_n = raw.get("effective_n")
    try:
        conservative_n = int(int(raw_n) * stride / holding_days)
    except (TypeError, ValueError):
        conservative_n = None
    guarded = {
        "verdict": "overlapping_window_not_independent",
        "effective_n": conservative_n,
        "raw_effective_n": raw_n,
        "holding_days": holding_days,
        "stride_trading_days": stride,
        "overlap_warning": (
            "decision labels overlap across the holding window; iid t-stat "
            "is retained only as audit, not as powered evidence"
        ),
    }
    out = dict(arm)
    out["raw_iid_verdict_vs_full_pool"] = raw
    out["verdict_vs_full_pool"] = guarded
    return out


def _paired_diffs_vs_full_pool(
    panel: Panel,
    buyset_by_date: dict[str, list[str]],
    eligible: list[str],
    decision_dates: list[str],
    holding_days: int,
    calendar: list[str],
) -> list[float]:
    diffs: list[float] = []
    for day in decision_dates:
        bench = cohort_basket_return(
            panel=panel,
            tickers=eligible,
            decision_date=day,
            holding_days=holding_days,
            calendar=calendar,
        )
        if bench is None:
            continue
        arm = cohort_basket_return(
            panel=panel,
            tickers=buyset_by_date.get(day) or [],
            decision_date=day,
            holding_days=holding_days,
            calendar=calendar,
        )
        diffs.append((arm if arm is not None else 0.0) - bench)
    return diffs
