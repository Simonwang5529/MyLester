"""Buy-set policy race harness.

Compares daily buy-set policies over a fixed eligible pool on one shared
split-adjusted close panel. All arms use the same execution convention by
construction (same price spine), isolating the only variable that matters:
*who do we buy*.

Observation-only research harness. Does not route orders, size positions, or
feed any production ranking gate.
"""
from __future__ import annotations

import math
import statistics
from typing import Any

from collections.abc import Callable

from mypeice.agents.investment.shadow_live.opportunity_state_snapshot import (
    classify_opportunity_state,
)
from mypeice.agents.investment.shadow_live.pool_buy_hold_baseline import (
    compute_equal_weight_buy_hold,
)

Panel = dict[str, list[dict[str, Any]]]
SETUP_FAMILY_PRIORITY_V1: tuple[str, ...] = (
    "stage2_pullback",
    "momentum_breakout",
    "theme_rotation",
    "episodic_pivot",
)


def _calendar(panel: Panel) -> list[str]:
    days: set[str] = set()
    for series in panel.values():
        for row in series:
            days.add(str(row.get("date"))[:10])
    return sorted(days)


def _price_on(series: list[dict[str, Any]], day: str, field: str) -> float | None:
    for row in series:
        if str(row.get("date"))[:10] == day:
            try:
                value = float(row.get(field))
            except (TypeError, ValueError):
                return None
            return value if value > 0.0 else None
    return None


def cohort_basket_return(
    *,
    panel: Panel,
    tickers: list[str],
    decision_date: str,
    holding_days: int,
    calendar: list[str] | None = None,
) -> float | None:
    """Equal-weight basket return primitive: enter at the next trading day's
    OPEN after the decision date, exit at the CLOSE of the holding_days-th
    trading day. Returns None if the window or prices are unavailable."""
    calendar = calendar if calendar is not None else _calendar(panel)
    window = _cohort_window(decision_date, holding_days, calendar)
    if window is None:
        return None
    entry_day, exit_day = window
    legs: list[float] = []
    for ticker in tickers:
        series = panel.get(str(ticker).upper()) or []
        entry = _price_on(series, entry_day, "open")
        exit_close = _price_on(series, exit_day, "close")
        if entry is None or exit_close is None:
            continue
        legs.append(exit_close / entry - 1.0)
    if not legs:
        return None
    return round(sum(legs) / len(legs), 10)


def _cohort_window(
    decision_date: str, holding_days: int, calendar: list[str]
) -> tuple[str, str] | None:
    later = [day for day in calendar if day > decision_date]
    if len(later) < holding_days:
        return None
    return later[0], later[holding_days - 1]


def _build_cohort(
    panel: Panel,
    tickers: list[str],
    decision_date: str,
    holding_days: int,
    calendar: list[str],
    slice_capital: float,
) -> dict[str, Any] | None:
    window = _cohort_window(decision_date, holding_days, calendar)
    if window is None:
        return None
    entry_day, exit_day = window
    valid = [
        t for t in tickers if _price_on(panel.get(t) or [], entry_day, "open") is not None
    ]
    if not valid:
        return None
    per_name = slice_capital / len(valid)
    shares = {
        t: per_name / _price_on(panel.get(t) or [], entry_day, "open")  # type: ignore[operator]
        for t in valid
    }
    return {
        "entry_day": entry_day,
        "exit_day": exit_day,
        "shares": shares,
        "slice": slice_capital,
        "last_close": {t: _price_on(panel.get(t) or [], entry_day, "open") for t in valid},
    }


def _cohort_market_value(cohort: dict[str, Any], panel: Panel, day: str) -> float:
    value = 0.0
    for ticker, sh in cohort["shares"].items():
        close = _price_on(panel.get(ticker) or [], day, "close")
        if close is not None:
            cohort["last_close"][ticker] = close
        value += sh * cohort["last_close"][ticker]
    return value


def run_daily_buyset_nav(
    *,
    panel: Panel,
    buyset_by_date: dict[str, list[str]],
    holding_days: int = 5,
    initial_capital: float = 1_000_000.0,
    slice_fraction: float | None = None,
) -> dict[str, Any]:
    """Laddered-book NAV: each decision day deploys ``slice_fraction`` of capital
    to its equal-weight buy-set, held holding_days trading days.

    Default slice_fraction = 1/holding_days — for DAILY (overlapping) decisions
    this keeps gross exposure capped near 1x. For NON-overlapping (strided)
    decisions, pass slice_fraction=1.0 so each rotating cohort is fully invested
    and therefore comparable to a fully-invested equal-weight hold (otherwise the
    arm looks bad purely from idle cash, not selection)."""
    calendar = _calendar(panel)
    fraction = slice_fraction if slice_fraction is not None else 1.0 / holding_days
    slice_capital = initial_capital * fraction

    cohorts: list[dict[str, Any]] = []
    empty_days = 0
    for decision_date in sorted(buyset_by_date):
        tickers = [str(t).upper() for t in (buyset_by_date.get(decision_date) or []) if t]
        cohort = (
            _build_cohort(panel, tickers, decision_date, holding_days, calendar, slice_capital)
            if tickers
            else None
        )
        if cohort is None:
            empty_days += 1
        else:
            cohorts.append(cohort)

    if not cohorts:
        return {
            "metrics": _empty_metrics(empty_days),
            "equity_curve": [],
        }

    sim_start = min(c["entry_day"] for c in cohorts)
    sim_end = max(c["exit_day"] for c in cohorts)
    sim_days = [day for day in calendar if sim_start <= day <= sim_end]

    cash = initial_capital
    open_cohorts: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []
    gross_fracs: list[float] = []
    active_counts: list[int] = []
    peak_gross = 0.0

    for day in sim_days:
        for cohort in cohorts:
            if cohort["entry_day"] == day:
                cash -= cohort["slice"]
                open_cohorts.append(cohort)
        gross = sum(_cohort_market_value(c, panel, day) for c in open_cohorts)
        nav = cash + gross
        equity_curve.append({"date": day, "value": round(nav, 6)})
        gross_fracs.append(gross / nav if nav > 0.0 else 0.0)
        active_counts.append(len(open_cohorts))
        peak_gross = max(peak_gross, gross)
        still_open: list[dict[str, Any]] = []
        for cohort in open_cohorts:
            if cohort["exit_day"] == day:
                cash += _cohort_market_value(cohort, panel, day)
            else:
                still_open.append(cohort)
        open_cohorts = still_open

    values = [point["value"] for point in equity_curve]
    metrics = _nav_metrics(values, initial_capital)
    avg_active = sum(active_counts) / len(active_counts) if active_counts else 0.0
    metrics.update(
        {
            "empty_days": empty_days,
            "avg_active_cohorts": round(avg_active, 6),
            "capital_utilization_rate": round(avg_active / holding_days, 6),
            "avg_gross_exposure": round(sum(gross_fracs) / len(gross_fracs), 6)
            if gross_fracs
            else 0.0,
            "peak_gross_exposure": round(peak_gross, 6),
        }
    )
    return {"metrics": metrics, "equity_curve": equity_curve}


def curve_metrics(
    values: list[float],
    *,
    initial_capital: float,
    periods_per_year: int = 252,
) -> dict[str, Any]:
    """One uniform metric formula applied identically to every arm's equity
    curve (buy-hold and laddered alike) so the comparison is apples-to-apples."""
    if not values:
        return {"total_return": None, "n_days": 0}
    total_return = round(values[-1] / initial_capital - 1.0, 10) if initial_capital else None
    n_days = len(values)
    cagr = (
        round((values[-1] / initial_capital) ** (periods_per_year / n_days) - 1.0, 10)
        if initial_capital and values[-1] > 0 and n_days > 0
        else None
    )
    daily = [
        values[i] / values[i - 1] - 1.0
        for i in range(1, n_days)
        if values[i - 1] > 0.0
    ]
    peak = values[0]
    max_drawdown = 0.0
    for value in values:
        peak = max(peak, value)
        if peak > 0.0:
            max_drawdown = min(max_drawdown, value / peak - 1.0)
    sharpe = None
    sortino = None
    if len(daily) >= 2:
        mean = statistics.fmean(daily)
        std = statistics.pstdev(daily)
        downside = statistics.pstdev([min(0.0, r) for r in daily])
        ann = math.sqrt(periods_per_year)
        sharpe = round(mean / std * ann, 10) if std > 0 else None
        sortino = round(mean / downside * ann, 10) if downside > 0 else None
    return {
        "total_return": total_return,
        "cagr": cagr,
        "max_drawdown": round(max_drawdown, 10),
        "sharpe": sharpe,
        "sortino": sortino,
        "up_day_rate": round(sum(1 for r in daily if r > 0) / len(daily), 6) if daily else None,
        "n_days": n_days,
    }


def verdict_three_value(
    diffs: list[float],
    *,
    min_n: int = 30,
    z: float = 1.96,
) -> dict[str, Any]:
    """Symmetric power gate on paired per-decision-day differences (arm minus
    benchmark). Returns one of underpowered / powered_win / powered_loss /
    powered_no_edge — a positive AND a negative conclusion both require power."""
    n = len(diffs)
    clean = [d for d in diffs if d is not None]
    if len(clean) < min_n:
        return {"verdict": "underpowered", "effective_n": len(clean), "t_stat": None}
    mean = statistics.fmean(clean)
    std = statistics.pstdev(clean)
    t_stat = mean / (std / math.sqrt(len(clean))) if std > 0 else 0.0
    if t_stat >= z:
        verdict = "powered_win"
    elif t_stat <= -z:
        verdict = "powered_loss"
    else:
        verdict = "powered_no_edge"
    return {
        "verdict": verdict,
        "effective_n": len(clean),
        "t_stat": round(t_stat, 6),
        "mean_diff": round(mean, 10),
    }


def _empty_metrics(empty_days: int) -> dict[str, Any]:
    return {
        "total_return": None,
        "max_drawdown": None,
        "n_days": 0,
        "empty_days": empty_days,
        "avg_active_cohorts": 0.0,
        "capital_utilization_rate": 0.0,
        "avg_gross_exposure": 0.0,
        "peak_gross_exposure": 0.0,
    }


def _nav_metrics(values: list[float], initial_capital: float) -> dict[str, Any]:
    if not values:
        return {"total_return": None, "max_drawdown": None, "n_days": 0}
    total_return = round(values[-1] / initial_capital - 1.0, 10) if initial_capital else None
    peak = values[0]
    max_drawdown = 0.0
    for value in values:
        peak = max(peak, value)
        if peak > 0.0:
            max_drawdown = min(max_drawdown, value / peak - 1.0)
    return {
        "total_return": total_return,
        "max_drawdown": round(max_drawdown, 10),
        "n_days": len(values),
    }


def selector_topn_buyset(rows: list[dict[str, Any]], *, n: int = 3) -> list[str]:
    """Arm 2 — faithfully reproduce the old selector's own pick for the day:
    names it flagged daily_selected, ordered by selector_rank, capped at N."""
    selected = [
        row
        for row in rows
        if row.get("daily_selected") is True and row.get("ticker")
    ]
    selected.sort(key=lambda row: _rank_key(row.get("selector_rank")))
    return [str(row["ticker"]).upper() for row in selected[:n]]


def _rank_key(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float("inf")


def _float_or_none(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _setup_family_quality(row: dict[str, Any]) -> float:
    quality = _float_or_none(
        row.get("setup_quality_score")
        or row.get("setup_first_challenger_setup_score")
        or row.get("setup_score")
    )
    if quality is not None:
        return quality

    raw_score = _float_or_none(row.get("selection_score_v2") or row.get("selector_score"))
    if raw_score is None:
        return 0.0
    return raw_score / 100.0 if raw_score > 1.0 else raw_score


def setup_family_v1_buyset(
    rows: list[dict[str, Any]],
    *,
    n: int = 3,
    setup_priority: tuple[str, ...] = SETUP_FAMILY_PRIORITY_V1,
) -> list[str]:
    """Arm v1: setup-family first, score second.

    Supports both canonical v1 artifacts (`setup_family`, `setup_quality_score`) and
    `setup_first_challenger_*` suffixed artifacts produced in archive challenger
    replay replays.
    """
    priority = {family: i for i, family in enumerate(setup_priority)}
    candidates: list[tuple[int, float, float, str]] = []
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        if not ticker:
            continue
        family = str(
            row.get("setup_family") or row.get("setup_first_challenger_setup_family") or ""
        ).strip()
        if not family or family not in priority:
            continue
        rank = _float_or_none(row.get("selector_rank") or row.get("rank") or row.get("rank_overall"))
        if rank is None:
            rank = float("inf")
        candidates.append((priority[family], -_setup_family_quality(row), float(rank), ticker))
    candidates.sort()
    return [ticker for _, _, _, ticker in candidates[:n]]


def daily_momentum_composite(
    panel: Panel,
    ticker: str,
    as_of: str,
    *,
    calendar: list[str] | None = None,
    lookbacks: tuple[int, ...] = (3, 5, 21),
    weights: tuple[float, ...] = (0.5, 0.3, 0.2),
) -> float | None:
    """Transparent PIT daily selection score: a weighted blend of multi-horizon
    close-to-close returns, using only closes up to ``as_of``. Cross-sectional
    ranking by this score is equivalent to relative strength (subtracting the
    same-day pool mean does not change the ranking)."""
    calendar = calendar if calendar is not None else _calendar(panel)
    if as_of not in calendar:
        upto = [d for d in calendar if d <= as_of]
        if not upto:
            return None
        as_of = upto[-1]
    idx = calendar.index(as_of)
    series = panel.get(str(ticker).upper()) or []
    now = _price_on(series, as_of, "close")
    if now is None:
        return None
    score = 0.0
    used = 0.0
    for lb, w in zip(lookbacks, weights):
        if idx - lb < 0:
            continue
        past = _price_on(series, calendar[idx - lb], "close")
        if past is None or past <= 0.0:
            continue
        score += w * (now / past - 1.0)
        used += w
    if used <= 0.0:
        return None
    return round(score, 10)


def daily_selector_buyset(
    panel: Panel,
    as_of: str,
    *,
    eligible: list[str],
    n: int,
    calendar: list[str] | None = None,
) -> list[str]:
    """Arm 2/4 on daily features — top-N eligible names by the daily momentum
    composite as of the decision day. Backfillable to the full daily history."""
    calendar = calendar if calendar is not None else _calendar(panel)
    scored: list[tuple[float, str]] = []
    for ticker in eligible:
        score = daily_momentum_composite(panel, ticker, as_of, calendar=calendar)
        if score is not None:
            scored.append((score, str(ticker).upper()))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return [ticker for _, ticker in scored[:n]]


def actionable_now_buyset(
    rows: list[dict[str, Any]],
    *,
    market_regime: str | None = None,
    classifier: Callable[..., dict[str, Any]] = classify_opportunity_state,
) -> list[str]:
    """Arm 3 — pure AI-Infra binary selector: buy the names the opportunity-state
    router classifies as ``actionable_now``.

    PIT discipline: the classifier is called WITHOUT a setup_maturity override, so
    it relies on the PIT setup-maturity values already carried in each selector
    row (per the snapshot audit) rather than the static current-day file.
    """
    out: list[str] = []
    for row in rows:
        if not row.get("ticker"):
            continue
        state = classifier(row, market_regime=market_regime)
        if state.get("router_queue") == "actionable_now":
            out.append(str(state.get("ticker") or row["ticker"]).upper())
    return out


def _eligible_tickers(universe_rows: list[dict[str, Any]], panel: Panel) -> list[str]:
    out: list[str] = []
    for row in universe_rows:
        ticker = str(row.get("ticker") or "").upper()
        if not ticker or ticker not in panel:
            continue
        if not row.get("paper_trade_eligible"):
            continue
        if row.get("watch_only") is True:
            continue
        if row.get("price_data_available") is False:
            continue
        out.append(ticker)
    return out


def run_buyset_race(
    *,
    panel: Panel,
    selector_rows_by_date: dict[str, list[dict[str, Any]]],
    universe_rows: list[dict[str, Any]],
    holding_days: int = 5,
    top_n: int = 3,
    regime_by_date: dict[str, str] | None = None,
    initial_capital: float = 1_000_000.0,
    min_n: int = 30,
    include_setup_family: bool = False,
    setup_family_priority: tuple[str, ...] = SETUP_FAMILY_PRIORITY_V1,
) -> dict[str, Any]:
    """Buy-set policy race: same eligible pool, same window, same execution and
    NAV accounting across all arms — the only variable is *who do we buy*."""
    calendar = _calendar(panel)
    eligible = _eligible_tickers(universe_rows, panel)
    eligible_set = set(eligible)
    regime_by_date = regime_by_date or {}
    decision_dates = sorted(selector_rows_by_date)

    old_sel: dict[str, list[str]] = {}
    ai_actionable: dict[str, list[str]] = {}
    setup_family_sel: dict[str, list[str]] = {}
    for day in decision_dates:
        rows = selector_rows_by_date[day]
        old_sel[day] = [t for t in selector_topn_buyset(rows, n=top_n) if t in eligible_set]
        ai_actionable[day] = [
            t
            for t in actionable_now_buyset(rows, market_regime=regime_by_date.get(day))
            if t in eligible_set
        ]
        if include_setup_family:
            setup_family_sel[day] = [
                t
                for t in setup_family_v1_buyset(
                    rows, n=top_n, setup_priority=setup_family_priority
                )
                if t in eligible_set
            ]

    # buy-hold window spans the first cohort entry to the last cohort exit
    window = _race_window(decision_dates, holding_days, calendar)
    bh_full = _buy_hold_arm(panel, eligible, window, initial_capital)

    arms: dict[str, Any] = {
        "equal_weight_hold": bh_full,
        "old_selector_topn": _laddered_arm(
            panel, old_sel, holding_days, initial_capital, window, eligible_set
        ),
        "ai_infra_actionable": _laddered_arm(
            panel, ai_actionable, holding_days, initial_capital, window, eligible_set
        ),
    }
    if include_setup_family:
        arms["lester_v1_setup_family"] = _laddered_arm(
            panel, setup_family_sel, holding_days, initial_capital, window, eligible_set
        )

    # symmetric power verdict: arm vs own the whole pool, paired per decision day
    for name, buyset in (("old_selector_topn", old_sel), ("ai_infra_actionable", ai_actionable)):
        diffs = _paired_diffs_vs_full_pool(
            panel, buyset, eligible, decision_dates, holding_days, calendar
        )
        arms[name]["verdict_vs_full_pool"] = verdict_three_value(diffs, min_n=min_n)
    if include_setup_family:
        diffs = _paired_diffs_vs_full_pool(
            panel,
            setup_family_sel,
            eligible,
            decision_dates,
            holding_days,
            calendar,
        )
        arms["lester_v1_setup_family"]["verdict_vs_full_pool"] = verdict_three_value(
            diffs, min_n=min_n
        )

    return {
        "contract": "buyset_policy_race_v0",
        "setup_family": {
            "enabled": include_setup_family,
            "priority": list(setup_family_priority),
        },
        "execution": {
            "entry": "next_trading_day_open",
            "holding_days": holding_days,
            "accounting": "laddered_book_1_over_holding_days_per_day",
            "weighting": "equal_weight_within_buyset",
        },
        "honest_limits": (
            "conditional on TODAY's eligible pool (survivorship); split-adj close; "
            "historical selector artifacts are daily-decision, not intraday PIT"
        ),
        "window": {"start": window[0], "end": window[1]},
        "eligible_count": len(eligible),
        "decision_days": len(decision_dates),
        "top_n": top_n,
        "arms": arms,
    }


def run_daily_feature_race(
    *,
    panel: Panel,
    universe_rows: list[dict[str, Any]],
    decision_dates: list[str],
    holding_days_grid: tuple[int, ...] = (5, 10, 20),
    top_n: int = 3,
    initial_capital: float = 1_000_000.0,
    min_n: int = 30,
) -> dict[str, Any]:
    """Powered daily-feature race, backfillable across the full daily history.

    Only the daily light selector (a transparent multi-horizon momentum / RS
    composite) is run historically — the AI-Infra router needs rich inputs the
    daily panel cannot reconstruct, so it stays in the 6-week 30m study. Sweeps
    holding_days so the selector-vs-equal-weight verdict AND the
    'good picks / bad holding' question are answered at one shot.
    """
    calendar = _calendar(panel)
    eligible = _eligible_tickers(universe_rows, panel)
    eligible_set = set(eligible)
    decision_dates = [d for d in sorted(set(decision_dates)) if d in calendar]

    by_holding: dict[str, Any] = {}
    for holding_days in holding_days_grid:
        # non-overlapping cohorts -> independent samples -> honest power gate
        dd = decision_dates[::holding_days]
        buyset_by_date = {
            day: [
                t
                for t in daily_selector_buyset(
                    panel, day, eligible=eligible, n=top_n, calendar=calendar
                )
                if t in eligible_set
            ]
            for day in dd
        }
        window = _race_window(dd, holding_days, calendar)
        # strided cohorts do not overlap -> fully invest each rotating cohort so
        # the comparison to a fully-invested equal-weight hold is apples-to-apples
        selector_arm = _laddered_arm(
            panel, buyset_by_date, holding_days, initial_capital, window, eligible_set,
            slice_fraction=1.0,
        )
        diffs = _paired_diffs_vs_full_pool(
            panel, buyset_by_date, eligible, dd, holding_days, calendar
        )
        selector_arm["verdict_vs_full_pool"] = verdict_three_value(diffs, min_n=min_n)
        by_holding[f"holding_{holding_days}d"] = {
            "equal_weight_hold": _buy_hold_arm(panel, eligible, window, initial_capital),
            "daily_selector_topn": selector_arm,
            "decision_days": len(dd),
            "window": {"start": window[0], "end": window[1]},
        }

    return {
        "contract": "buyset_policy_race_daily_v0",
        "selector": "daily_multi_horizon_momentum_composite (light, ~RS-equivalent)",
        "execution": {"entry": "next_trading_day_open", "weighting": "equal_weight_within_buyset",
                      "accounting": "laddered_book_1_over_holding_days_per_day"},
        "honest_limits": (
            "conditional on TODAY's eligible pool (survivorship); split-adj close; "
            "AI-Infra arm excluded (needs rich inputs absent from daily panel)"
        ),
        "eligible_count": len(eligible),
        "decision_days": len(decision_dates),
        "top_n": top_n,
        "by_holding_days": by_holding,
    }


def _race_window(
    decision_dates: list[str], holding_days: int, calendar: list[str]
) -> tuple[str, str]:
    first = _cohort_window(decision_dates[0], holding_days, calendar)
    last = _cohort_window(decision_dates[-1], holding_days, calendar)
    start = first[0] if first else decision_dates[0]
    end = last[1] if last else decision_dates[-1]
    return start, end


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
    window: tuple[str, str],
    eligible_set: set[str],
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
    # BH-buyset: own the names this arm ever bought, held over the window —
    # separates "found better names" from "execution broke a fine basket"
    ever_bought = sorted({t for names in buyset_by_date.values() for t in names})
    bh_buyset = _buy_hold_arm(panel, ever_bought, window, initial_capital) if ever_bought else None
    return {
        "metrics": metrics,
        "names_ever_bought": len(ever_bought),
        "bh_buyset": bh_buyset["metrics"] if bh_buyset else None,
    }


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
            panel=panel, tickers=eligible, decision_date=day,
            holding_days=holding_days, calendar=calendar,
        )
        if bench is None:
            continue
        names = buyset_by_date.get(day) or []
        arm = cohort_basket_return(
            panel=panel, tickers=names, decision_date=day,
            holding_days=holding_days, calendar=calendar,
        )
        # empty buy-set = held cash for that slice -> 0 return vs the pool's move
        diffs.append((arm if arm is not None else 0.0) - bench)
    return diffs


def race_buyset(
    *,
    panel: Panel,
    eligible_tickers: list[str],
    start_date: str,
    end_date: str | None = None,
    arms: tuple[str, ...] = ("equal_weight_hold",),
    initial_capital: float = 1_000_000.0,
) -> dict[str, Any]:
    arm_reports: dict[str, Any] = {}
    for arm in arms:
        if arm == "equal_weight_hold":
            arm_reports[arm] = _equal_weight_hold_arm(
                panel=panel,
                eligible_tickers=eligible_tickers,
                start_date=start_date,
                end_date=end_date,
                initial_capital=initial_capital,
            )
        else:
            raise ValueError(f"Unknown arm: {arm}")
    return {"arms": arm_reports}


def _equal_weight_hold_arm(
    *,
    panel: Panel,
    eligible_tickers: list[str],
    start_date: str,
    end_date: str | None,
    initial_capital: float,
) -> dict[str, Any]:
    """Arm 1 — own the eligible pool, do nothing. Delegates to the trusted
    buy-hold engine so its numbers are identical to the north-star baseline."""
    result = compute_equal_weight_buy_hold(
        panel=panel,
        tickers=eligible_tickers,
        start_date=start_date,
        end_date=end_date,
        initial_capital=initial_capital,
    )
    return {
        "equity_curve": result["equity_curve"],
        "metrics": result["metrics"],
        "included_tickers": result["included_tickers"],
        "excluded_tickers": result["excluded_tickers"],
    }
