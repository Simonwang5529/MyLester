#!/usr/bin/env python3
"""
Phase 8.3 first real paper-only run acceptance.

This wrapper intentionally leaves Phase 8.2 strategy parameters and stale-price
policy unchanged. It selects the latest common yfinance close, appends one
paper-only day to the Phase 8.2 CSV logs, verifies CSV rebuild recovery, and
writes acceptance artifacts.
"""
from __future__ import annotations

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
from paper_trading_engine import run_paper_day  # noqa: E402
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
FINAL_PASS = "FIRST_REAL_PAPER_RUN_PASS"
FINAL_PASS_WITH_WARNINGS = "FIRST_REAL_PAPER_RUN_PASS_WITH_WARNINGS"
FINAL_BLOCKED = "FIRST_REAL_PAPER_RUN_BLOCKED"
FINAL_FAIL = "FIRST_REAL_PAPER_RUN_FAIL"


def _common_latest_date(
    prices: dict[str, dict[date, float]],
    required_symbols: list[str],
    max_allowed_age_days: int = 7,
) -> tuple[date, dict[str, Any]]:
    missing_series = [symbol for symbol in required_symbols if not prices.get(symbol)]
    if missing_series:
        raise RuntimeError(f"Missing required price series: {missing_series}")

    common_dates = set(prices[required_symbols[0]].keys())
    latest_by_symbol: dict[str, str] = {}
    for symbol in required_symbols:
        symbol_dates = set(prices[symbol].keys())
        common_dates &= symbol_dates
        latest_by_symbol[symbol] = max(symbol_dates).isoformat()

    if not common_dates:
        raise RuntimeError("No common close date across required symbols")

    latest_common = max(common_dates)
    age_days = (date.today() - latest_common).days
    valid = 0 <= age_days <= max_allowed_age_days
    return latest_common, {
        "latest_common_date": latest_common.isoformat(),
        "latest_by_symbol": latest_by_symbol,
        "age_days": age_days,
        "max_allowed_age_days": max_allowed_age_days,
        "valid": valid,
    }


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


def _classify_stale_price_block(
    risk_events: list[RiskEventRow],
    target_date: date,
    all_ticker_prices: dict[str, dict[date, float]],
) -> dict[str, Any]:
    stale_events = [event for event in risk_events if event.event_type == "STALE_PRICE"]
    if not stale_events:
        return {
            "fired": False,
            "tickers": [],
            "classification": "not_applicable",
            "recommendation": "No stale-price policy refinement required from this run.",
        }

    stale_tickers: list[str] = []
    for event in stale_events:
        marker = "Stale prices unchanged from prior day:"
        if marker in event.description:
            raw = event.description.split(marker, 1)[1].strip()
            try:
                parsed = json.loads(raw.replace("'", '"'))
                if isinstance(parsed, list):
                    stale_tickers.extend(str(item) for item in parsed)
            except json.JSONDecodeError:
                stale_tickers.append(raw)

    classifications: dict[str, str] = {}
    for ticker in sorted(set(stale_tickers)):
        dates = sorted(d for d in all_ticker_prices.get(ticker, {}) if d <= target_date)
        if len(dates) < 2:
            classifications[ticker] = "insufficient_history_or_feed_issue"
            continue
        prev_date = dates[-2]
        days_between = (target_date - prev_date).days
        classifications[ticker] = (
            "likely_valid_same_close_repeat"
            if days_between <= 4
            else "possible_feed_gap_or_stale_feed_issue"
        )

    if classifications and all(
        value == "likely_valid_same_close_repeat" for value in classifications.values()
    ):
        overall = "likely_valid_same_close_repeat"
    else:
        overall = "possible_feed_issue"

    return {
        "fired": True,
        "tickers": sorted(set(stale_tickers)),
        "classification": overall,
        "ticker_classification": classifications,
        "recommendation": (
            "Do not change stale-price policy inside Phase 8.3. Separately evaluate "
            "whether unchanged closes across adjacent valid sessions should warn first "
            "and block only after repeated ticker-level events."
        ),
    }


def _append_daily_logs(
    state_path: Path,
    order_path: Path,
    pnl_path: Path,
    risk_path: Path,
    state_row: DailyPaperStateRow,
    order_rows: list[DailyPaperOrderRow],
    pnl_row: DailyPaperPnLRow,
    risk_events: list[RiskEventRow],
) -> None:
    write_csv([state_row], state_path)
    write_csv(order_rows, order_path)
    write_csv([pnl_row], pnl_path)
    if risk_events:
        write_csv(risk_events, risk_path)
    else:
        write_csv(
            [
                RiskEventRow(
                    date=state_row.date,
                    event_type="DAILY_RISK_CHECK_COMPLETE",
                    severity="INFO",
                    description="All Phase 8.2 hard risk checks passed; no blocking risk events emitted.",
                    blocked=False,
                )
            ],
            risk_path,
        )


def _maybe_generate_reviews(
    config: dict[str, Any],
    target_date: date,
    state_path: Path,
    pnl_path: Path,
    risk_path: Path,
) -> dict[str, Any]:
    state_rows = read_csv_rows(state_path, DailyPaperStateRow)
    pnl_rows = read_csv_rows(pnl_path, DailyPaperPnLRow)
    risk_rows = read_csv_rows(risk_path, RiskEventRow)
    review_status: dict[str, Any] = {
        "rows_available": len(pnl_rows),
        "weekly": {"generated": False, "reason": "requires_at_least_5_rows"},
        "monthly": {"generated": False, "reason": "requires_at_least_20_rows"},
    }

    if len(pnl_rows) >= 5:
        week_start = target_date - timedelta(days=target_date.weekday())
        week_end = week_start + timedelta(days=4)
        weekly_path = BASE_DIR / config["outputs"]["weekly_review"]
        weekly_path.parent.mkdir(parents=True, exist_ok=True)
        weekly_path.write_text(
            generate_weekly_review(state_rows, pnl_rows, risk_rows, week_start, week_end)
        )
        review_status["weekly"] = {
            "generated": True,
            "path": str(weekly_path.relative_to(BASE_DIR)),
        }

    if len(pnl_rows) >= 20:
        monthly_path = BASE_DIR / config["outputs"]["monthly_review"]
        monthly_path.parent.mkdir(parents=True, exist_ok=True)
        monthly_path.write_text(
            generate_monthly_review(
                state_rows, pnl_rows, risk_rows, target_date.replace(day=1)
            )
        )
        review_status["monthly"] = {
            "generated": True,
            "path": str(monthly_path.relative_to(BASE_DIR)),
        }

    return review_status


def _write_summary(report: dict[str, Any], path: Path) -> None:
    checks = report["checks"]
    lines = [
        "# Phase 8.3 First Real Paper-Only Run Acceptance",
        "",
        f"**Final verdict:** {report['final_verdict']}",
        f"**Run timestamp:** {report['run_timestamp']}",
        f"**Latest price date:** {report['latest_price_date']}",
        f"**Strategy:** {report['strategy']['primary']} (PRIMARY)",
        f"**Timing mode:** {report['timing_mode']}",
        "",
        "## Acceptance Checks",
    ]
    for name, value in checks.items():
        lines.append(f"- {name}: {'PASS' if value else 'FAIL'}")

    lines.extend(
        [
            "",
            "## Daily Result",
            f"- Paper NAV: ${report['daily_result']['paper_nav']:,.2f}",
            f"- Target exposure: {report['daily_result']['target_exposure']:.2%}",
            f"- Risk state: {report['daily_result']['risk_state']}",
            f"- Orders blocked: {report['daily_result']['orders_blocked']}",
            f"- Daily verdict: {report['daily_acceptance_verdict']}",
            f"- 30-day graduation verdict: {report['graduation_verdict']}",
            "",
            "## Stale-Price Special Check",
            f"- Fired: {report['stale_price_check']['fired']}",
            f"- Classification: {report['stale_price_check']['classification']}",
            f"- Tickers: {report['stale_price_check']['tickers']}",
            f"- Recommendation: {report['stale_price_check']['recommendation']}",
            "",
            "## Review Generation",
            f"- Weekly: {report['review_generation']['weekly']}",
            f"- Monthly: {report['review_generation']['monthly']}",
            "",
            "## Guardrail Confirmation",
            "- Broker connection was not enabled.",
            "- Live trading was not enabled.",
            "- Orders are paper-only CSV rows.",
            "- `hybrid__full_v2_aggressive` remains shadow-only.",
        ]
    )
    path.write_text("\n".join(lines) + "\n")


def main() -> None:
    config = load_config()
    strategy = config["primary_strategy"]
    shadow = config["shadow_strategy"]
    if config.get("timing_mode") != "live_safe":
        raise RuntimeError("Phase 8.3 requires timing_mode=live_safe")
    if config.get("live_trading_enabled", False):
        raise RuntimeError("live_trading_enabled must remain false")
    if config.get("broker_connection") not in (None, "none", "NONE"):
        raise RuntimeError("broker_connection must remain none")
    if strategy.get("name") != REQUIRED_PRIMARY or strategy.get("role") != "PRIMARY":
        raise RuntimeError("Phase 8.3 requires vol20 as the only primary strategy")
    if shadow.get("name") != REQUIRED_SHADOW or shadow.get("role") != "SHADOW_ONLY":
        raise RuntimeError("full_v2 must remain shadow-only")
    if float(shadow.get("paper_allocation_pct", 0.0)) != 0.0:
        raise RuntimeError("full_v2 paper allocation must remain 0")

    strategy_rules = load_strategy_rules(REQUIRED_PRIMARY)
    tickers = load_basket_tickers(config["basket"])
    benchmarks = list(config["benchmarks"])
    required_symbols = tickers + benchmarks
    state_path = BASE_DIR / config["outputs"]["daily_paper_state"]
    order_path = BASE_DIR / config["outputs"]["daily_paper_orders"]
    pnl_path = BASE_DIR / config["outputs"]["daily_paper_pnl"]
    risk_path = BASE_DIR / config["outputs"]["risk_event_log"]

    previous_state_rows = read_csv_rows(state_path, DailyPaperStateRow)
    start_date = (
        date.fromisoformat(previous_state_rows[0].date)
        if previous_state_rows
        else date.today()
    )
    warmup_days = int(config.get("data", {}).get("warmup_days", 180))
    ticker_prices, benchmark_prices = fetch_prices(
        tickers, benchmarks, start_date, date.today(), warmup_days=warmup_days
    )
    all_prices = {**ticker_prices, **benchmark_prices}
    target_date, price_date_check = _common_latest_date(all_prices, required_symbols)
    if not price_date_check["valid"]:
        raise RuntimeError(f"Latest common price date is not valid: {price_date_check}")
    if any(row.date == target_date.isoformat() for row in previous_state_rows):
        raise RuntimeError(
            f"Phase 8.3 first real paper row already exists for {target_date.isoformat()}"
        )

    session = rebuild_session_from_csv(
        state_path,
        config,
        tickers,
        benchmarks,
        strategy_rules,
        ticker_prices,
        benchmark_prices,
    )
    pre_run_session = {
        "paper_nav": round(session.paper_nav, 4),
        "paper_peak_nav": round(session.paper_peak_nav, 4),
        "trading_day_index": session.trading_day_index,
        "dates_rebuilt": [d.isoformat() for d in session.dates_history],
    }

    today_ticker_prices = _prices_for_day(ticker_prices, tickers, target_date)
    today_benchmark_prices = _prices_for_day(benchmark_prices, benchmarks, target_date)
    state_row, order_rows, pnl_row, risk_events, _ = run_paper_day(
        today=target_date,
        ticker_prices=today_ticker_prices,
        benchmark_prices=today_benchmark_prices,
        session=session,
        tickers=tickers,
        strategy_rules=strategy_rules,
        strategy_name=REQUIRED_PRIMARY,
        config=engine_config_from_config(config),
    )

    _append_daily_logs(
        state_path, order_path, pnl_path, risk_path, state_row, order_rows, pnl_row, risk_events
    )

    rebuilt_after = rebuild_session_from_csv(
        state_path,
        config,
        tickers,
        benchmarks,
        strategy_rules,
        ticker_prices,
        benchmark_prices,
    )
    recovered_state_rows = read_csv_rows(state_path, DailyPaperStateRow)
    recovery_ok = (
        bool(recovered_state_rows)
        and recovered_state_rows[-1].date == state_row.date
        and round(rebuilt_after.paper_nav, 4) == round(pnl_row.paper_nav, 4)
        and rebuilt_after.trading_day_index == state_row.trading_day_index + 1
    )

    all_state = read_csv_rows(state_path, DailyPaperStateRow)
    all_pnl = read_csv_rows(pnl_path, DailyPaperPnLRow)
    all_risk = read_csv_rows(risk_path, RiskEventRow)
    review_generation = _maybe_generate_reviews(
        config, target_date, state_path, pnl_path, risk_path
    )
    graduation_verdict = compute_graduation_verdict(all_state, all_pnl, all_risk)
    stale_check = _classify_stale_price_block(risk_events, target_date, ticker_prices)
    hard_event_types = {
        "MISSING_PRICE",
        "INVALID_SHADOW_VERDICT",
        "WEIGHT_SUM_FAILURE",
    }
    hard_fail_events = [event for event in risk_events if event.event_type in hard_event_types]

    checks = {
        "latest_price_date_valid": bool(price_date_check["valid"]),
        "no_missing_required_tickers": len(today_ticker_prices) == len(tickers),
        "no_invalid_exposure_decision": state_row.risk_state
        in {"FULL", "REDUCED", "CASH", "REENTRY"},
        "no_target_weight_sum_failure": not any(
            event.event_type == "WEIGHT_SUM_FAILURE" for event in risk_events
        ),
        "no_accidental_broker_path": config.get("broker_connection") in (None, "none", "NONE"),
        "no_live_order_path": not bool(config.get("live_trading_enabled", False)),
        "paper_nav_initializes_or_resumes": pnl_row.paper_nav > 0
        and pre_run_session["paper_nav"] > 0,
        "orders_are_paper_only": all(
            row.strategy_name == REQUIRED_PRIMARY
            and row.shadow_action in {"BUY", "SELL", "HOLD", "BLOCKED"}
            for row in order_rows
        ),
        "risk_events_logged": risk_path.exists()
        and bool(read_csv_rows(risk_path, RiskEventRow)),
        "daily_verdict_produced": bool(graduation_verdict),
        "csv_session_recovery_ok": recovery_ok,
        "full_v2_remains_shadow_only": shadow.get("role") == "SHADOW_ONLY"
        and float(shadow.get("paper_allocation_pct", 0.0)) == 0.0,
    }

    if hard_fail_events:
        final_verdict = FINAL_FAIL
    elif state_row.orders_blocked:
        final_verdict = FINAL_BLOCKED
    elif not all(checks.values()) or risk_events or stale_check["fired"]:
        final_verdict = FINAL_PASS_WITH_WARNINGS
    else:
        final_verdict = FINAL_PASS
    daily_acceptance_verdict = (
        "PAPER_DAY_BLOCKED" if state_row.orders_blocked else "PAPER_DAY_ACCEPTED"
    )

    report = {
        "phase": "8.3",
        "name": "first_real_paper_only_run_acceptance",
        "run_timestamp": datetime.now().isoformat(timespec="seconds"),
        "final_verdict": final_verdict,
        "daily_acceptance_verdict": daily_acceptance_verdict,
        "graduation_verdict": graduation_verdict,
        "timing_mode": config["timing_mode"],
        "latest_price_date": target_date.isoformat(),
        "price_date_check": price_date_check,
        "strategy": {
            "primary": strategy["name"],
            "primary_role": strategy["role"],
            "shadow": shadow["name"],
            "shadow_role": shadow["role"],
            "shadow_paper_allocation_pct": shadow["paper_allocation_pct"],
        },
        "guardrails": {
            "live_trading_enabled": config["live_trading_enabled"],
            "broker_connection": config["broker_connection"],
            "broker_path_touched": False,
            "live_order_path_touched": False,
        },
        "daily_result": {
            "date": state_row.date,
            "paper_nav": pnl_row.paper_nav,
            "paper_daily_return_pct": pnl_row.paper_daily_return_pct,
            "paper_total_return_pct": pnl_row.paper_total_return_pct,
            "target_exposure": state_row.target_exposure,
            "cash_weight": state_row.cash_weight,
            "risk_state": state_row.risk_state,
            "trigger_reason": state_row.trigger_reason,
            "orders_blocked": state_row.orders_blocked,
            "block_reason": state_row.block_reason,
            "manual_review_required": state_row.manual_review_required,
            "order_count": len(order_rows),
            "risk_event_count": len(risk_events),
            "risk_events": [event.__dict__ for event in risk_events],
        },
        "stale_price_check": stale_check,
        "pre_run_recovered_session": pre_run_session,
        "post_run_recovery": {
            "ok": recovery_ok,
            "rebuilt_paper_nav": round(rebuilt_after.paper_nav, 4),
            "rebuilt_trading_day_index": rebuilt_after.trading_day_index,
        },
        "review_generation": review_generation,
        "checks": checks,
        "outputs": {
            "daily_paper_state": str(state_path.relative_to(BASE_DIR)),
            "daily_paper_orders": str(order_path.relative_to(BASE_DIR)),
            "daily_paper_pnl": str(pnl_path.relative_to(BASE_DIR)),
            "risk_event_log": str(risk_path.relative_to(BASE_DIR)),
            "acceptance_report_json": "phase83_first_real_paper_run_report.json",
            "acceptance_summary_md": "phase83_first_real_paper_run_summary.md",
        },
    }

    repo_dir = BASE_DIR.parent
    report_path = repo_dir / "phase83_first_real_paper_run_report.json"
    summary_path = repo_dir / "phase83_first_real_paper_run_summary.md"
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    _write_summary(report, summary_path)

    print(f"final_verdict={final_verdict}")
    print(f"latest_price_date={target_date.isoformat()}")
    print(f"paper_nav={pnl_row.paper_nav:.2f}")
    print(f"orders_blocked={state_row.orders_blocked}")
    print(f"risk_events={len(risk_events)}")
    print(f"recovery_ok={recovery_ok}")
    print(f"report={report_path}")
    print(f"summary={summary_path}")


if __name__ == "__main__":
    main()
