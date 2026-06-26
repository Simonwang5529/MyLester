#!/usr/bin/env python3
"""
Phase 8.4 daily paper ops automation.

This is the repeatable paper-only operating layer on top of Phase 8.3.
It selects the latest common close date, prevents duplicate appends by
default, supports controlled backfill, and keeps broker/live execution off.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

from phase82_paper_trading_runner import (  # noqa: E402
    BASE_DIR,
    engine_config_from_config,
    fetch_prices,
    load_basket_tickers,
    load_config,
    load_strategy_rules,
    rebuild_session_from_csv,
)
from paper_trading_engine import PaperTradingSession, run_paper_day  # noqa: E402
from paper_trading_reports import (  # noqa: E402
    compute_graduation_verdict,
    generate_monthly_review,
    generate_weekly_review,
)
from paper_trading_state import (  # noqa: E402
    DailyPaperOrderRow,
    DailyPaperPnLRow,
    DailyPaperStateRow,
    RiskEventRow,
    read_csv_rows,
    write_csv,
)


REQUIRED_PRIMARY = "hybrid__vol20_basket50ma_dd10"
REQUIRED_SHADOW = "hybrid__full_v2_aggressive"
ORDER_DESTINATION = "paper_csv_only"

DAILY_READY = "DAILY_PAPER_OPS_READY"
DAILY_READY_WARNINGS = "DAILY_PAPER_OPS_READY_WITH_WARNINGS"
DAILY_BLOCKED = "DAILY_PAPER_OPS_BLOCKED"
DAILY_FAIL = "DAILY_PAPER_OPS_FAIL"

DAILY_ACCEPTED = "PAPER_DAY_ACCEPTED"
DAILY_ALREADY_EXISTS = "PAPER_DAY_ALREADY_EXISTS"
DAILY_ABORTED_GUARDRAIL = "PAPER_RUN_ABORTED_LIVE_GUARDRAIL"
DAILY_BLOCKED_NO_COMMON_CLOSE = "PAPER_DAY_BLOCKED_NO_COMMON_CLOSE"
DAILY_BLOCKED_MISSING_PRICES = "PAPER_DAY_BLOCKED_MISSING_PRICES"


def _row_dates(path: Path) -> list[date]:
    return [date.fromisoformat(row.date) for row in read_csv_rows(path, DailyPaperStateRow)]


def _all_dates(price_data: dict[str, dict[date, float]]) -> set[date]:
    all_dates: set[date] = set()
    for series in price_data.values():
        all_dates.update(series.keys())
    return all_dates


def select_latest_common_close(
    price_data: dict[str, dict[date, float]],
    required_tickers: list[str],
) -> dict[str, Any]:
    missing_tickers = [ticker for ticker in required_tickers if not price_data.get(ticker)]
    raw_latest_dates_by_ticker: dict[str, str | None] = {}
    common_dates: set[date] | None = None

    for ticker in required_tickers:
        series = price_data.get(ticker, {})
        if series:
            ticker_dates = set(series.keys())
            raw_latest_dates_by_ticker[ticker] = max(ticker_dates).isoformat()
            common_dates = ticker_dates if common_dates is None else common_dates & ticker_dates
        else:
            raw_latest_dates_by_ticker[ticker] = None

    if missing_tickers:
        raise RuntimeError(f"Missing required tickers: {missing_tickers}")
    if not common_dates:
        raise RuntimeError("No common close date across required tickers")

    selected_close_date = max(common_dates)
    union_dates = _all_dates(price_data)
    excluded_dates_due_to_missing_prices = sorted(
        d.isoformat()
        for d in union_dates
        if d not in common_dates and d >= min(union_dates) and d <= max(union_dates)
    )

    return {
        "selected_close_date": selected_close_date.isoformat(),
        "selected_close_date_obj": selected_close_date,
        "raw_latest_dates_by_ticker": raw_latest_dates_by_ticker,
        "excluded_dates_due_to_missing_prices": excluded_dates_due_to_missing_prices,
        "missing_tickers_if_any": missing_tickers,
    }


def select_common_dates_in_range(
    price_data: dict[str, dict[date, float]],
    required_tickers: list[str],
    start_date: date,
    end_date: date,
) -> list[date]:
    selected = select_latest_common_close(price_data, required_tickers)
    # `selected` is only used here for validation side-effects; the common set is recomputed below.
    del selected
    common_dates: set[date] | None = None
    for ticker in required_tickers:
        ticker_dates = set(price_data.get(ticker, {}).keys())
        common_dates = ticker_dates if common_dates is None else common_dates & ticker_dates
    if not common_dates:
        return []
    return sorted(d for d in common_dates if start_date <= d <= end_date)


def _stale_price_status(
    risk_events: list[RiskEventRow],
    required_tickers: list[str],
) -> dict[str, Any]:
    stale_events = [event for event in risk_events if event.event_type == "STALE_PRICE"]
    stale_tickers: list[str] = []
    for event in stale_events:
        marker = "Stale prices unchanged from prior day:"
        if marker not in event.description:
            continue
        raw = event.description.split(marker, 1)[1].strip()
        try:
            parsed = json.loads(raw.replace("'", '"'))
        except json.JSONDecodeError:
            parsed = []
        if isinstance(parsed, list):
            stale_tickers.extend(str(item) for item in parsed)

    stale_tickers = sorted(set(stale_tickers))
    stale_count = len(stale_tickers)
    universe = len(required_tickers) or 1
    stale_pct = round(stale_count / universe, 4)

    if stale_count == 0:
        classification = "no_stale_detected"
        recommendation = "No stale-price policy change needed."
    elif stale_count == 1:
        classification = "isolated_same_close_repeat"
        recommendation = (
            "Treat as likely a legitimate same-close repeat unless this repeats; "
            "keep the current hard block in place for now."
        )
    elif stale_pct < 0.5:
        classification = "multiple_same_close_repeat"
        recommendation = (
            "Multiple tickers repeated the prior close; review feed quality, but do "
            "not relax the policy in Phase 8.4."
        )
    elif stale_pct >= 0.5:
        classification = "broad_feed_stale_suspected"
        recommendation = (
            "This looks like a feed-wide stale event; keep the hard block and "
            "inspect the data source."
        )
    else:
        classification = "unknown"
        recommendation = "Inspect raw feed before changing stale policy."

    return {
        "stale_tickers": stale_tickers,
        "stale_count": stale_count,
        "stale_pct_of_universe": stale_pct,
        "classification": classification,
        "recommendation": recommendation,
        "fired": bool(stale_events),
        "raw_event_count": len(stale_events),
    }


def _guardrail_status(config: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
    broker = config.get("broker_connection", "none")
    live = bool(config.get("live_trading_enabled", False))
    order_destination = config.get("order_destination", ORDER_DESTINATION)
    ok = broker in (None, "none", "NONE") and not live and order_destination == ORDER_DESTINATION
    details = {
        "broker_connection": broker,
        "live_trading_enabled": live,
        "order_destination": order_destination,
    }
    if ok:
        return True, "DISABLED", details
    return False, "ABORTED", details


def _latest_existing_date(state_path: Path) -> date | None:
    dates = _row_dates(state_path)
    return max(dates) if dates else None


def _prices_for_day(
    price_data: dict[str, dict[date, float]],
    symbols: list[str],
    target_date: date,
) -> dict[str, float]:
    return {
        symbol: price_data.get(symbol, {})[target_date]
        for symbol in symbols
        if target_date in price_data.get(symbol, {})
    }


def _summary_info_event(date_str: str, text: str) -> RiskEventRow:
    return RiskEventRow(
        date=date_str,
        event_type="DAILY_OPS_SUMMARY",
        severity="INFO",
        description=text,
        blocked=False,
    )


def _json_safe_selection(selection: dict[str, Any]) -> dict[str, Any]:
    safe = dict(selection)
    selected = safe.get("selected_close_date_obj")
    if hasattr(selected, "isoformat"):
        safe["selected_close_date_obj"] = selected.isoformat()
    return safe


def _append_outputs(
    state_path: Path,
    order_path: Path,
    pnl_path: Path,
    risk_path: Path,
    state_row: DailyPaperStateRow,
    order_rows: list[DailyPaperOrderRow],
    pnl_row: DailyPaperPnLRow,
    risk_events: list[RiskEventRow],
    stale_status: dict[str, Any],
) -> None:
    write_csv([state_row], state_path)
    write_csv(order_rows, order_path)
    write_csv([pnl_row], pnl_path)
    if risk_events:
        write_csv(risk_events, risk_path)
    write_csv(
        [
            _summary_info_event(
                state_row.date,
                (
                    f"selected_close_date={state_row.date}; "
                    f"stale_classification={stale_status['classification']}; "
                    f"duplicate_day_status=appended"
                ),
            )
        ],
        risk_path,
    )


def _read_last_rows(
    state_path: Path, pnl_path: Path, risk_path: Path
) -> tuple[DailyPaperStateRow | None, DailyPaperPnLRow | None, list[RiskEventRow]]:
    state_rows = read_csv_rows(state_path, DailyPaperStateRow)
    pnl_rows = read_csv_rows(pnl_path, DailyPaperPnLRow)
    risk_rows = read_csv_rows(risk_path, RiskEventRow)
    return (
        state_rows[-1] if state_rows else None,
        pnl_rows[-1] if pnl_rows else None,
        risk_rows,
    )


def _write_report_files(report: dict[str, Any], backfill: bool = False) -> None:
    report_path = BASE_DIR.parent / "phase84_daily_ops_report.json"
    summary_path = BASE_DIR.parent / "phase84_daily_ops_summary.md"
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")

    lines = [
        "# Phase 8.4 Daily Paper Ops Summary",
        "",
        f"**Final verdict:** {report['final_verdict']}",
        f"**Selected close date:** {report['selected_close_date']}",
        f"**Strategy:** {report['strategy_id']}",
        f"**Timing mode:** {report['timing_mode']}",
        "",
        "## Console Verdict",
        f"- Date: {report['selected_close_date']}",
        f"- NAV: {report['current_nav']:.2f}",
        f"- Exposure: {report['executed_exposure']:.4f}",
        f"- Cash: {report['cash_weight']:.4f}",
        f"- Risk state: {report['risk_state']}",
        f"- Orders blocked: {report['orders_blocked']}",
        f"- Daily verdict: {report['daily_verdict']}",
        f"- Duplicate day status: {report['duplicate_day_status']}",
        f"- Stale price status: {report['stale_price_status']['classification']}",
        f"- Broker guardrail: {report['broker_live_guardrail_status']}",
    ]

    if backfill and "backfill_summary" in report:
        backfill_path = BASE_DIR.parent / "phase84_backfill_summary.md"
        b = report["backfill_summary"]
        backfill_lines = [
            "# Phase 8.4 Backfill Summary",
            "",
            f"**Requested start:** {b['requested_start']}",
            f"**Requested end:** {b['requested_end']}",
            f"**Processed dates:** {b['processed_dates']}",
            f"**Skipped duplicate dates:** {b['skipped_duplicate_dates']}",
            f"**Blocked dates:** {b['blocked_dates']}",
            f"**Accepted dates:** {b['accepted_dates']}",
            f"**Final paper NAV:** {b['final_paper_nav']:.2f}",
            f"**Final exposure:** {b['final_exposure']:.4f}",
            f"**Warnings:** {b['warnings']}",
        ]
        backfill_path.write_text("\n".join(backfill_lines) + "\n")

    summary_path.write_text("\n".join(lines) + "\n")


def _format_console_verdict(report: dict[str, Any]) -> str:
    return "\n".join(
        [
            f"DATE: {report['selected_close_date']}",
            f"STRATEGY: {report['strategy_id']}",
            f"NAV: {report['current_nav']:.2f}",
            f"EXPOSURE: {report['executed_exposure']:.4f}",
            f"CASH: {report['cash_weight']:.4f}",
            f"RISK_STATE: {report['risk_state']}",
            f"ORDERS_BLOCKED: {report['orders_blocked']}",
            f"VERDICT: {report['daily_verdict']}",
            f"STALE_PRICE: {report['stale_price_status']['classification']}",
            f"DUPLICATE_DAY: {report['duplicate_day_status']}",
            f"BROKER: {report['broker_live_guardrail_status']}",
            f"LIVE_TRADING: {report['live_trading_status']}",
        ]
    )


def _truncate_outputs(paths: list[Path]) -> None:
    for path in paths:
        path.unlink(missing_ok=True)


def _run_one_day(
    *,
    selected_date: date,
    config: dict[str, Any],
    strategy_rules: dict[str, Any],
    tickers: list[str],
    benchmarks: list[str],
    ticker_prices: dict[str, dict[date, float]],
    benchmark_prices: dict[str, dict[date, float]],
    state_path: Path,
    order_path: Path,
    pnl_path: Path,
    risk_path: Path,
    force_rerun: bool,
    existing_dates: set[date],
    stale_reference_prices: dict[str, dict[date, float]],
    session: PaperTradingSession,
    existing_max_date: date | None,
) -> tuple[dict[str, Any], PaperTradingSession | None]:
    selected_close_price_data = {**ticker_prices, **benchmark_prices}
    selection = select_latest_common_close(selected_close_price_data, tickers)
    selected_close_date = selection["selected_close_date_obj"]
    selection_json = _json_safe_selection(selection)
    duplicate_day = selected_close_date in existing_dates
    if (
        existing_max_date is not None
        and selected_close_date < existing_max_date
        and not duplicate_day
        and not force_rerun
    ):
        stale_status = _stale_price_status([], tickers)
        report = {
            "selected_close_date": selection["selected_close_date"],
            "strategy_id": REQUIRED_PRIMARY,
            "timing_mode": config["timing_mode"],
            "current_nav": session.paper_nav,
            "executed_exposure": session.previous_signal_exposure,
            "cash_weight": round(1.0 - session.previous_signal_exposure, 4),
            "risk_state": "BLOCKED",
            "orders_blocked": True,
            "daily_verdict": DAILY_BLOCKED_NO_COMMON_CLOSE,
            "stale_price_status": stale_status,
            "duplicate_day_status": "older_than_existing_log",
            "broker_live_guardrail_status": "DISABLED",
            "live_trading_status": "DISABLED",
            "final_verdict": DAILY_BLOCKED,
            "price_selection": selection_json,
            "daily_result": {},
            "risk_events": [],
            "review_generation": {},
            "guardrails": {
                "broker_connection": config["broker_connection"],
                "live_trading_enabled": config["live_trading_enabled"],
                "order_destination": ORDER_DESTINATION,
            },
        }
        return report, None

    if duplicate_day and not force_rerun:
        current_state, current_pnl, current_risk = _read_last_rows(state_path, pnl_path, risk_path)
        current_nav = current_pnl.paper_nav if current_pnl else config["paper_portfolio"]["initial_notional"]
        current_exposure = current_state.target_exposure if current_state else 1.0
        current_cash = current_state.cash_weight if current_state else 0.0
        current_risk_state = current_state.risk_state if current_state else "FULL"
        stale_status = _stale_price_status([], tickers)
        report = {
            "selected_close_date": selection["selected_close_date"],
            "strategy_id": strategy_rules and REQUIRED_PRIMARY or REQUIRED_PRIMARY,
            "timing_mode": config["timing_mode"],
            "current_nav": current_nav,
            "executed_exposure": current_exposure,
            "cash_weight": current_cash,
            "risk_state": current_risk_state,
            "orders_blocked": False if current_state is None else current_state.orders_blocked,
            "daily_verdict": DAILY_ALREADY_EXISTS,
            "stale_price_status": stale_status,
            "duplicate_day_status": "already_exists",
            "broker_live_guardrail_status": "DISABLED",
            "live_trading_status": "DISABLED",
            "final_verdict": DAILY_READY_WARNINGS,
            "price_selection": selection_json,
            "daily_result": {},
            "risk_events": [],
            "review_generation": {
                "weekly": {"generated": False, "reason": "duplicate_day_noop"},
                "monthly": {"generated": False, "reason": "duplicate_day_noop"},
            },
            "guardrails": {
                "broker_connection": config["broker_connection"],
                "live_trading_enabled": config["live_trading_enabled"],
                "order_destination": ORDER_DESTINATION,
            },
        }
        return report, None

    today_ticker_prices = _prices_for_day(ticker_prices, tickers, selected_close_date)
    today_benchmark_prices = _prices_for_day(benchmark_prices, benchmarks, selected_close_date)
    if len(today_ticker_prices) != len(tickers):
        report = {
            "selected_close_date": selection["selected_close_date"],
            "strategy_id": REQUIRED_PRIMARY,
            "timing_mode": config["timing_mode"],
            "current_nav": session.paper_nav,
            "executed_exposure": session.previous_signal_exposure,
            "cash_weight": round(1.0 - session.previous_signal_exposure, 4),
            "risk_state": "BLOCKED",
            "orders_blocked": True,
            "daily_verdict": DAILY_BLOCKED_MISSING_PRICES,
            "stale_price_status": _stale_price_status([], tickers),
            "duplicate_day_status": "not_applicable",
            "broker_live_guardrail_status": "DISABLED",
            "live_trading_status": "DISABLED",
            "final_verdict": DAILY_BLOCKED,
            "price_selection": selection_json,
            "daily_result": {},
            "risk_events": [],
            "review_generation": {
                "weekly": {"generated": False, "reason": "missing_prices"},
                "monthly": {"generated": False, "reason": "missing_prices"},
            },
            "guardrails": {
                "broker_connection": config["broker_connection"],
                "live_trading_enabled": config["live_trading_enabled"],
                "order_destination": ORDER_DESTINATION,
            },
        }
        return report, None

    state_row, order_rows, pnl_row, risk_events, session = run_paper_day(
        today=selected_close_date,
        ticker_prices=today_ticker_prices,
        benchmark_prices=today_benchmark_prices,
        session=session,
        tickers=tickers,
        strategy_rules=strategy_rules,
        strategy_name=REQUIRED_PRIMARY,
        config=engine_config_from_config(config),
    )

    stale_status = _stale_price_status(risk_events, tickers)
    _append_outputs(
        state_path, order_path, pnl_path, risk_path, state_row, order_rows, pnl_row, risk_events, stale_status
    )

    all_state = read_csv_rows(state_path, DailyPaperStateRow)
    all_pnl = read_csv_rows(pnl_path, DailyPaperPnLRow)
    all_risk = read_csv_rows(risk_path, RiskEventRow)
    review_generation = {
        "rows_available": len(all_pnl),
        "weekly": {"generated": False, "reason": "requires_at_least_5_rows"},
        "monthly": {"generated": False, "reason": "requires_at_least_20_rows"},
    }
    if len(all_pnl) >= 5:
        week_start = selected_close_date - timedelta(days=selected_close_date.weekday())
        week_end = week_start + timedelta(days=4)
        weekly_path = BASE_DIR / config["outputs"]["weekly_review"]
        weekly_path.parent.mkdir(parents=True, exist_ok=True)
        weekly_path.write_text(
            generate_weekly_review(all_state, all_pnl, all_risk, week_start, week_end)
        )
        review_generation["weekly"] = {"generated": True, "path": str(weekly_path.relative_to(BASE_DIR))}
    if len(all_pnl) >= 20:
        monthly_path = BASE_DIR / config["outputs"]["monthly_review"]
        monthly_path.parent.mkdir(parents=True, exist_ok=True)
        monthly_path.write_text(
            generate_monthly_review(all_state, all_pnl, all_risk, selected_close_date.replace(day=1))
        )
        review_generation["monthly"] = {"generated": True, "path": str(monthly_path.relative_to(BASE_DIR))}

    daily_verdict = DAILY_ACCEPTED
    warnings_present = bool(risk_events) or stale_status["fired"]
    final_verdict = DAILY_READY_WARNINGS if warnings_present else DAILY_READY

    report = {
        "selected_close_date": selection["selected_close_date"],
        "strategy_id": REQUIRED_PRIMARY,
        "timing_mode": config["timing_mode"],
        "current_nav": pnl_row.paper_nav,
        "executed_exposure": state_row.target_exposure,
        "cash_weight": state_row.cash_weight,
        "risk_state": state_row.risk_state,
        "orders_blocked": state_row.orders_blocked,
        "daily_verdict": daily_verdict,
        "stale_price_status": stale_status,
        "duplicate_day_status": "appended",
        "broker_live_guardrail_status": "DISABLED",
        "live_trading_status": "DISABLED",
        "final_verdict": final_verdict,
        "price_selection": selection_json,
        "daily_result": {
            "state_row": state_row.__dict__,
            "pnl_row": pnl_row.__dict__,
            "risk_events": [event.__dict__ for event in risk_events],
        },
        "risk_events": [event.__dict__ for event in risk_events],
        "review_generation": review_generation,
        "guardrails": {
            "broker_connection": config["broker_connection"],
            "live_trading_enabled": config["live_trading_enabled"],
            "order_destination": ORDER_DESTINATION,
        },
    }
    return report, session


def _run_backfill(
    *,
    config: dict[str, Any],
    strategy_rules: dict[str, Any],
    tickers: list[str],
    benchmarks: list[str],
    ticker_prices: dict[str, dict[date, float]],
    benchmark_prices: dict[str, dict[date, float]],
    start_date: date,
    end_date: date,
    force_rerun: bool,
    rebuild: bool,
    state_path: Path,
    order_path: Path,
    pnl_path: Path,
    risk_path: Path,
) -> tuple[dict[str, Any], PaperTradingSession]:
    if rebuild:
        _truncate_outputs([state_path, order_path, pnl_path, risk_path])

    selected_dates = select_common_dates_in_range(ticker_prices, tickers, start_date, end_date)
    existing_dates = set(_row_dates(state_path))
    existing_max = max(existing_dates) if existing_dates else None

    session = rebuild_session_from_csv(
        state_path,
        config,
        tickers,
        benchmarks,
        strategy_rules,
        ticker_prices,
        benchmark_prices,
    )

    processed_dates = [d.isoformat() for d in select_common_dates_in_range(ticker_prices, tickers, start_date, end_date)]
    skipped_duplicate_dates: list[str] = []
    blocked_dates: list[str] = []
    accepted_dates: list[str] = []
    warnings: list[str] = []
    duplicate_status = "append_only"
    last_report: dict[str, Any] | None = None

    for run_date in selected_dates:
        if not rebuild and existing_max is not None and run_date <= existing_max and run_date not in existing_dates:
            blocked_dates.append(run_date.isoformat())
            warnings.append(
                f"{run_date.isoformat()}: falls on or before the latest appended paper date; use --rebuild to import historical rows"
            )
            continue
        if run_date in existing_dates and not force_rerun:
            skipped_duplicate_dates.append(run_date.isoformat())
            continue

        today_ticker_prices = _prices_for_day(ticker_prices, tickers, run_date)
        today_benchmark_prices = _prices_for_day(benchmark_prices, benchmarks, run_date)
        if len(today_ticker_prices) != len(tickers):
            blocked_dates.append(run_date.isoformat())
            warnings.append(f"{run_date.isoformat()}: missing required prices")
            continue

        state_row, order_rows, pnl_row, risk_events, session = run_paper_day(
            today=run_date,
            ticker_prices=today_ticker_prices,
            benchmark_prices=today_benchmark_prices,
            session=session,
            tickers=tickers,
            strategy_rules=strategy_rules,
            strategy_name=REQUIRED_PRIMARY,
            config=engine_config_from_config(config),
        )

        stale_status = _stale_price_status(risk_events, tickers)
        _append_outputs(
            state_path, order_path, pnl_path, risk_path, state_row, order_rows, pnl_row, risk_events, stale_status
        )
        accepted_dates.append(run_date.isoformat())
        if state_row.orders_blocked:
            blocked_dates.append(run_date.isoformat())

        last_report = {
            "selected_close_date": run_date.isoformat(),
            "strategy_id": REQUIRED_PRIMARY,
            "timing_mode": config["timing_mode"],
            "current_nav": pnl_row.paper_nav,
            "executed_exposure": state_row.target_exposure,
            "cash_weight": state_row.cash_weight,
            "risk_state": state_row.risk_state,
            "orders_blocked": state_row.orders_blocked,
            "daily_verdict": DAILY_ACCEPTED,
            "stale_price_status": stale_status,
            "duplicate_day_status": "appended",
            "broker_live_guardrail_status": "DISABLED",
            "live_trading_status": "DISABLED",
            "risk_events": [event.__dict__ for event in risk_events],
        }

    all_state = read_csv_rows(state_path, DailyPaperStateRow)
    all_pnl = read_csv_rows(pnl_path, DailyPaperPnLRow)
    all_risk = read_csv_rows(risk_path, RiskEventRow)
    review_generation = {"weekly": {"generated": False, "reason": "requires_at_least_5_rows"}, "monthly": {"generated": False, "reason": "requires_at_least_20_rows"}}
    if len(all_pnl) >= 5:
        week_start = end_date - timedelta(days=end_date.weekday())
        week_end = week_start + timedelta(days=4)
        weekly_path = BASE_DIR / config["outputs"]["weekly_review"]
        weekly_path.parent.mkdir(parents=True, exist_ok=True)
        weekly_path.write_text(
            generate_weekly_review(all_state, all_pnl, all_risk, week_start, week_end)
        )
        review_generation["weekly"] = {"generated": True, "path": str(weekly_path.relative_to(BASE_DIR))}
    if len(all_pnl) >= 20:
        monthly_path = BASE_DIR / config["outputs"]["monthly_review"]
        monthly_path.parent.mkdir(parents=True, exist_ok=True)
        monthly_path.write_text(
            generate_monthly_review(all_state, all_pnl, all_risk, end_date.replace(day=1))
        )
        review_generation["monthly"] = {"generated": True, "path": str(monthly_path.relative_to(BASE_DIR))}

    if last_report is None:
        current_state, current_pnl, _ = _read_last_rows(state_path, pnl_path, risk_path)
        last_report = {
            "selected_close_date": end_date.isoformat(),
            "strategy_id": REQUIRED_PRIMARY,
            "timing_mode": config["timing_mode"],
            "current_nav": current_pnl.paper_nav if current_pnl else config["paper_portfolio"]["initial_notional"],
            "executed_exposure": current_state.target_exposure if current_state else 1.0,
            "cash_weight": current_state.cash_weight if current_state else 0.0,
            "risk_state": current_state.risk_state if current_state else "FULL",
            "orders_blocked": current_state.orders_blocked if current_state else False,
            "daily_verdict": DAILY_ALREADY_EXISTS,
            "stale_price_status": _stale_price_status([], tickers),
            "duplicate_day_status": "no_new_rows",
            "broker_live_guardrail_status": "DISABLED",
            "live_trading_status": "DISABLED",
            "risk_events": [],
        }

    backfill_summary = {
        "requested_start": start_date.isoformat(),
        "requested_end": end_date.isoformat(),
        "processed_dates": processed_dates,
        "skipped_duplicate_dates": skipped_duplicate_dates,
        "blocked_dates": blocked_dates,
        "accepted_dates": accepted_dates,
        "final_paper_nav": all_pnl[-1].paper_nav if all_pnl else config["paper_portfolio"]["initial_notional"],
        "final_exposure": all_state[-1].target_exposure if all_state else 1.0,
        "warnings": warnings,
    }

    final_verdict = DAILY_READY_WARNINGS if (skipped_duplicate_dates or blocked_dates or warnings) else DAILY_READY
    last_report["final_verdict"] = final_verdict
    last_report["review_generation"] = review_generation
    last_report["backfill_summary"] = backfill_summary
    last_report["guardrails"] = {
        "broker_connection": config["broker_connection"],
        "live_trading_enabled": config["live_trading_enabled"],
        "order_destination": ORDER_DESTINATION,
    }
    return last_report, session


def main() -> None:
    parser = argparse.ArgumentParser(description="Phase 8.4 daily paper ops automation")
    parser.add_argument(
        "--force-rerun",
        action="store_true",
        help="Append even if the selected close date already exists.",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Explicit rebuild mode for backfill; truncates phase 8.2 CSV logs before replay.",
    )
    parser.add_argument(
        "--backfill-start",
        help="Backfill start date YYYY-MM-DD.",
    )
    parser.add_argument(
        "--backfill-end",
        help="Backfill end date YYYY-MM-DD.",
    )
    args = parser.parse_args()

    try:
        config = load_config()
        guardrail_ok, guardrail_status, guardrail_details = _guardrail_status(config)
        if not guardrail_ok:
            report = {
                "selected_close_date": None,
                "strategy_id": REQUIRED_PRIMARY,
                "timing_mode": config.get("timing_mode", "live_safe"),
                "current_nav": 0.0,
                "executed_exposure": 0.0,
                "cash_weight": 1.0,
                "risk_state": "BLOCKED",
                "orders_blocked": True,
                "daily_verdict": DAILY_ABORTED_GUARDRAIL,
                "stale_price_status": _stale_price_status([], []),
                "duplicate_day_status": "not_applicable",
                "broker_live_guardrail_status": guardrail_status,
                "live_trading_status": "DISABLED" if not bool(config.get("live_trading_enabled", False)) else "ENABLED",
                "final_verdict": DAILY_BLOCKED,
                "guardrails": guardrail_details,
                "price_selection": {},
                "risk_events": [],
                "review_generation": {},
            }
            _write_report_files(report)
            print(_format_console_verdict(report))
            return

        if config.get("timing_mode") != "live_safe":
            raise RuntimeError("Phase 8.4 requires timing_mode=live_safe")
        if config.get("live_trading_enabled", False):
            raise RuntimeError("live_trading_enabled must remain false")
        if config.get("broker_connection") not in (None, "none", "NONE"):
            raise RuntimeError("broker_connection must remain none")

        strategy_name = config["primary_strategy"]["name"]
        shadow_name = config["shadow_strategy"]["name"]
        if strategy_name != REQUIRED_PRIMARY or config["primary_strategy"]["role"] != "PRIMARY":
            raise RuntimeError("Phase 8.4 requires hybrid__vol20_basket50ma_dd10 as primary")
        if shadow_name != REQUIRED_SHADOW or config["shadow_strategy"]["role"] != "SHADOW_ONLY":
            raise RuntimeError("full_v2 must remain shadow-only")
        if float(config["shadow_strategy"].get("paper_allocation_pct", 0.0)) != 0.0:
            raise RuntimeError("full_v2 paper allocation must remain 0")

        strategy_rules = load_strategy_rules(strategy_name)
        tickers = load_basket_tickers(config["basket"])
        benchmarks = list(config["benchmarks"])
        state_path = BASE_DIR / config["outputs"]["daily_paper_state"]
        order_path = BASE_DIR / config["outputs"]["daily_paper_orders"]
        pnl_path = BASE_DIR / config["outputs"]["daily_paper_pnl"]
        risk_path = BASE_DIR / config["outputs"]["risk_event_log"]

        force_rebuild_mode = bool(args.rebuild)
        if force_rebuild_mode and not (args.backfill_start and args.backfill_end):
            raise RuntimeError("--rebuild may only be used with --backfill-start/--backfill-end")

        latest_allowed_end = date.fromisoformat(args.backfill_end) if args.backfill_end else date.today()
        existing_dates = set(_row_dates(state_path))
        start_for_fetch = min(existing_dates) if existing_dates else latest_allowed_end
        if args.backfill_start:
            backfill_start = date.fromisoformat(args.backfill_start)
            backfill_end = date.fromisoformat(args.backfill_end)
            if backfill_start > backfill_end:
                raise RuntimeError("--backfill-start must be on or before --backfill-end")
            start_for_fetch = min(start_for_fetch, backfill_start)
            ticker_prices, benchmark_prices = fetch_prices(
                tickers,
                benchmarks,
                start_for_fetch,
                backfill_end,
                warmup_days=int(config.get("data", {}).get("warmup_days", 180)),
            )
            report, _ = _run_backfill(
                config=config,
                strategy_rules=strategy_rules,
                tickers=tickers,
                benchmarks=benchmarks,
                ticker_prices=ticker_prices,
                benchmark_prices=benchmark_prices,
                start_date=backfill_start,
                end_date=backfill_end,
                force_rerun=bool(args.force_rerun),
                rebuild=force_rebuild_mode,
                state_path=state_path,
                order_path=order_path,
                pnl_path=pnl_path,
                risk_path=risk_path,
            )
            _write_report_files(report, backfill=True)
            print(_format_console_verdict(report))
            return

        ticker_prices, benchmark_prices = fetch_prices(
            tickers,
            benchmarks,
            start_for_fetch,
            latest_allowed_end,
            warmup_days=int(config.get("data", {}).get("warmup_days", 180)),
        )
        selection = select_latest_common_close(ticker_prices, tickers)
        selected_close_date = selection["selected_close_date_obj"]
        session = rebuild_session_from_csv(
            state_path,
            config,
            tickers,
            benchmarks,
            strategy_rules,
            ticker_prices,
            benchmark_prices,
        )
        report, _ = _run_one_day(
            selected_date=selected_close_date,
            config=config,
            strategy_rules=strategy_rules,
            tickers=tickers,
            benchmarks=benchmarks,
            ticker_prices=ticker_prices,
            benchmark_prices=benchmark_prices,
            state_path=state_path,
            order_path=order_path,
            pnl_path=pnl_path,
            risk_path=risk_path,
            force_rerun=bool(args.force_rerun),
            existing_dates=existing_dates,
            stale_reference_prices=ticker_prices,
            session=session,
            existing_max_date=_latest_existing_date(state_path),
        )
        _write_report_files(report)
        print(_format_console_verdict(report))

    except Exception as exc:  # pragma: no cover - CLI safety net
        report = {
            "selected_close_date": None,
            "strategy_id": REQUIRED_PRIMARY,
            "timing_mode": "live_safe",
            "current_nav": 0.0,
            "executed_exposure": 0.0,
            "cash_weight": 1.0,
            "risk_state": "BLOCKED",
            "orders_blocked": True,
            "daily_verdict": DAILY_BLOCKED_NO_COMMON_CLOSE,
            "stale_price_status": _stale_price_status([], []),
            "duplicate_day_status": "not_applicable",
            "broker_live_guardrail_status": "DISABLED",
            "live_trading_status": "DISABLED",
            "final_verdict": DAILY_FAIL,
            "error": str(exc),
            "guardrails": {
                "broker_connection": "unknown",
                "live_trading_enabled": "unknown",
                "order_destination": ORDER_DESTINATION,
            },
        }
        _write_report_files(report)
        print(_format_console_verdict(report))
        raise


if __name__ == "__main__":
    main()
