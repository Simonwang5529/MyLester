from __future__ import annotations

import hashlib
import json
import random
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from paper_trading_state import (
    DailyPaperOrderRow,
    DailyPaperPnLRow,
    DailyPaperStateRow,
    RiskEventRow,
)


PRIMARY_STRATEGY = "hybrid__vol20_basket50ma_dd10"
SHADOW_ONLY_STRATEGY = "hybrid__full_v2_aggressive"


def load_truth_registry(path: Path) -> dict[str, Any]:
    with path.open() as handle:
        return yaml.safe_load(handle)


def validate_strategy_freeze(registry: dict[str, Any]) -> dict[str, Any]:
    freeze = registry.get("strategy_freeze", {})
    primary = freeze.get("primary_strategy")
    shadow = freeze.get("shadow_only_strategy")
    no_param_changes = bool(freeze.get("no_parameter_changes_for_days") == 30)
    bug_fix_only = freeze.get("parameter_change_policy") == "bug_fixes_only"
    status = (
        "PASS"
        if primary == PRIMARY_STRATEGY
        and shadow == SHADOW_ONLY_STRATEGY
        and no_param_changes
        and bug_fix_only
        else "FAIL"
    )
    return {
        "status": status,
        "primary_strategy": primary,
        "shadow_only_strategy": shadow,
        "freeze_days": freeze.get("no_parameter_changes_for_days"),
        "parameter_change_policy": freeze.get("parameter_change_policy"),
    }


def _json_default(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _canonical_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, default=_json_default).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _last_ledger_record(ledger_path: Path) -> dict[str, Any] | None:
    if not ledger_path.exists():
        return None
    lines = [line for line in ledger_path.read_text().splitlines() if line.strip()]
    if not lines:
        return None
    return json.loads(lines[-1])


def append_daily_paper_ledger(
    *,
    ledger_path: Path,
    asof_date: str,
    timestamp: datetime,
    state_row: DailyPaperStateRow,
    order_rows: list[DailyPaperOrderRow],
    pnl_row: DailyPaperPnLRow,
    risk_events: list[RiskEventRow],
    rankings: list[dict[str, Any]],
    signals: dict[str, Any],
) -> dict[str, Any]:
    last_record = _last_ledger_record(ledger_path)
    previous_hash = "" if last_record is None else str(last_record["record_hash"])
    if last_record is not None and str(last_record.get("asof_date")) >= asof_date:
        raise RuntimeError(
            f"Append-only ledger requires increasing asof_date; last={last_record.get('asof_date')} new={asof_date}"
        )

    blocked_reasons = [
        event.description
        for event in risk_events
        if event.description
    ]
    record_without_hash = {
        "schema_version": "phase9_daily_paper_ledger_v1",
        "asof_date": asof_date,
        "timestamp": timestamp.isoformat(),
        "strategy_id": PRIMARY_STRATEGY,
        "timing_mode": signals.get("timing_mode", "live_safe"),
        "target_exposure": state_row.target_exposure,
        "cash_weight": state_row.cash_weight,
        "risk_state": state_row.risk_state,
        "orders_blocked": state_row.orders_blocked,
        "blocked_reasons": blocked_reasons,
        "state": asdict(state_row),
        "orders": [asdict(row) for row in order_rows],
        "pnl": asdict(pnl_row),
        "risk_events": [asdict(row) for row in risk_events],
        "rankings": rankings,
        "signals": signals,
        "previous_record_hash": previous_hash,
    }
    record = {
        **record_without_hash,
        "record_hash": _canonical_hash(record_without_hash),
    }
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("a") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")
    return record


def _ordered_list_check(expected: list[str], actual: list[str]) -> dict[str, Any]:
    if actual == expected:
        return {"status": "PASS", "expected": expected, "actual": actual}
    if set(actual) == set(expected):
        return {"status": "WARN", "expected": expected, "actual": actual}
    return {"status": "FAIL", "expected": expected, "actual": actual}


def _weight_check(expected: dict[str, float], actual: dict[str, float]) -> dict[str, Any]:
    tickers = sorted(set(expected) | set(actual))
    diffs = {
        ticker: round(float(actual.get(ticker, 0.0)) - float(expected.get(ticker, 0.0)), 6)
        for ticker in tickers
    }
    max_abs_diff = max((abs(value) for value in diffs.values()), default=0.0)
    return {
        "status": "PASS" if max_abs_diff <= 0.01 else "FAIL",
        "max_abs_weight_diff": round(max_abs_diff, 6),
        "diffs": diffs,
    }


def _exact_check(expected: Any, actual: Any) -> dict[str, Any]:
    return {
        "status": "PASS" if actual == expected else "FAIL",
        "expected": expected,
        "actual": actual,
    }


def build_live_vs_backtest_deviation_report(
    *,
    asof_date: str,
    expected: dict[str, Any],
    actual: dict[str, Any],
) -> dict[str, Any]:
    checks = {
        "universe": _ordered_list_check(
            list(expected.get("universe", [])),
            list(actual.get("universe", [])),
        ),
        "ranking": _ordered_list_check(
            list(expected.get("top_rankings", [])),
            list(actual.get("top_rankings", [])),
        ),
        "position_sizing": _weight_check(
            dict(expected.get("target_weights", {})),
            dict(actual.get("target_weights", {})),
        ),
        "risk_state": _exact_check(expected.get("risk_state"), actual.get("risk_state")),
        "execution_timing": _exact_check(
            expected.get("execution_timing"),
            actual.get("execution_timing"),
        ),
        "rebalance_semantics": _exact_check(
            expected.get("rebalance_semantics"),
            actual.get("rebalance_semantics"),
        ),
    }
    statuses = [check["status"] for check in checks.values()]
    if "FAIL" in statuses:
        verdict = "DEVIATION_REVIEW_REQUIRED"
    elif "WARN" in statuses:
        verdict = "DEVIATION_WARN"
    else:
        verdict = "DEVIATION_PASS"
    return {
        "schema_version": "phase9_live_vs_backtest_deviation_v1",
        "asof_date": asof_date,
        "checks": checks,
        "final_verdict": verdict,
    }


def build_alpha_attribution(
    *,
    portfolio_return: float,
    market_return: float,
    beta: float,
    sector_allocation_return: float,
    theme_exposure_return: float,
    stock_selection_return: float,
) -> dict[str, float | str]:
    market_beta = market_return * beta
    residual = (
        portfolio_return
        - market_beta
        - sector_allocation_return
        - theme_exposure_return
        - stock_selection_return
    )
    return {
        "schema_version": "phase9_alpha_attribution_v1",
        "portfolio_return": round(portfolio_return, 6),
        "market_beta": round(market_beta, 6),
        "sector_allocation": round(sector_allocation_return, 6),
        "theme_exposure": round(theme_exposure_return, 6),
        "stock_selection_alpha": round(stock_selection_return, 6),
        "residual": round(residual, 6),
    }


def _price_value(price_panel: dict[str, Any], ticker: str, date_str: str) -> float | None:
    series = price_panel.get(ticker, {})
    if date_str in series:
        return float(series[date_str])
    for key, value in series.items():
        if hasattr(key, "isoformat") and key.isoformat() == date_str:
            return float(value)
    return None


def _nav_series_from_prices(
    *,
    price_panel: dict[str, Any],
    ticker: str,
    dates: list[str],
    initial_nav: float,
) -> dict[str, float | None]:
    if not dates:
        return {}
    start_price = _price_value(price_panel, ticker, dates[0])
    if not start_price:
        return {date_str: None for date_str in dates}
    return {
        date_str: round(initial_nav * (_price_value(price_panel, ticker, date_str) or start_price) / start_price, 4)
        for date_str in dates
    }


def _equal_weight_nav_series(
    *,
    price_panel: dict[str, Any],
    tickers: list[str],
    dates: list[str],
    initial_nav: float,
) -> dict[str, float | None]:
    if not dates or not tickers:
        return {}
    start_date = dates[0]
    start_prices = {
        ticker: _price_value(price_panel, ticker, start_date)
        for ticker in tickers
    }
    valid = [ticker for ticker, price in start_prices.items() if price and price > 0]
    if not valid:
        return {date_str: None for date_str in dates}
    result: dict[str, float | None] = {}
    for date_str in dates:
        relatives = []
        for ticker in valid:
            current = _price_value(price_panel, ticker, date_str)
            start = start_prices[ticker]
            if current is not None and start:
                relatives.append(current / start)
        result[date_str] = round(initial_nav * sum(relatives) / len(relatives), 4) if relatives else None
    return result


def _return_from_nav(nav_by_date: dict[str, float | None], dates: list[str]) -> float | None:
    if not dates:
        return None
    start = nav_by_date.get(dates[0])
    end = nav_by_date.get(dates[-1])
    if not start or end is None:
        return None
    return round(end / start - 1.0, 6)


def build_benchmark_accounts(
    *,
    pnl_rows: list[DailyPaperPnLRow],
    price_panel: dict[str, Any],
    theme_tickers: list[str],
    initial_nav: float = 10_000.0,
) -> dict[str, Any]:
    dates = [row.date for row in pnl_rows]
    primary_nav = {row.date: row.paper_nav for row in pnl_rows}
    qqq_nav = _nav_series_from_prices(
        price_panel=price_panel,
        ticker="QQQ",
        dates=dates,
        initial_nav=initial_nav,
    )
    soxx_nav = _nav_series_from_prices(
        price_panel=price_panel,
        ticker="SOXX",
        dates=dates,
        initial_nav=initial_nav,
    )
    theme_nav = _equal_weight_nav_series(
        price_panel=price_panel,
        tickers=theme_tickers,
        dates=dates,
        initial_nav=initial_nav,
    )
    daily = {
        date_str: {
            "primary_nav": round(primary_nav[date_str], 4),
            "qqq_nav": qqq_nav.get(date_str),
            "soxx_nav": soxx_nav.get(date_str),
            "theme_nav": theme_nav.get(date_str),
        }
        for date_str in dates
    }
    primary_return = (
        round(primary_nav[dates[-1]] / primary_nav[dates[0]] - 1.0, 6)
        if dates and primary_nav[dates[0]]
        else None
    )
    return {
        "schema_version": "phase91_benchmark_accounts_v1",
        "asof_date": dates[-1] if dates else None,
        "accounts": {
            "A_PRIMARY": PRIMARY_STRATEGY,
            "B_QQQ": "100% QQQ",
            "C_SOXX": "100% SOXX",
            "D_THEME_EQUAL_WEIGHT": theme_tickers,
        },
        "daily": daily,
        "summary": {
            "primary_return": primary_return,
            "qqq_return": _return_from_nav(qqq_nav, dates),
            "soxx_return": _return_from_nav(soxx_nav, dates),
            "theme_return": _return_from_nav(theme_nav, dates),
        },
    }


def build_extended_alpha_attribution(
    *,
    total_return: float,
    market_return: float,
    market_beta: float,
    qqq_return: float,
    qqq_beta: float,
    sector_beta_return: float,
    theme_exposure_return: float,
    risk_overlay_return: float,
    stock_selection_return: float,
) -> dict[str, float | str]:
    market_component = market_return * market_beta
    qqq_component = qqq_return * qqq_beta
    residual = (
        total_return
        - market_component
        - qqq_component
        - sector_beta_return
        - theme_exposure_return
        - risk_overlay_return
        - stock_selection_return
    )
    return {
        "schema_version": "phase91_extended_alpha_attribution_v1",
        "total_return": round(total_return, 6),
        "market_beta": round(market_component, 6),
        "qqq_beta": round(qqq_component, 6),
        "sector_beta": round(sector_beta_return, 6),
        "theme_exposure": round(theme_exposure_return, 6),
        "risk_overlay": round(risk_overlay_return, 6),
        "stock_selection": round(stock_selection_return, 6),
        "residual": round(residual, 6),
    }


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * percentile))))
    return ordered[idx]


def build_random_baseline(
    *,
    primary_return: float,
    price_panel: dict[str, Any],
    candidate_pool: list[str],
    start_date: str,
    end_date: str,
    picks_per_trial: int = 10,
    trials: int = 100,
    seed: int = 42,
) -> dict[str, Any]:
    valid_candidates = [
        ticker
        for ticker in candidate_pool
        if (_price_value(price_panel, ticker, start_date) or 0) > 0
        and (_price_value(price_panel, ticker, end_date) or 0) > 0
    ]
    if len(valid_candidates) < picks_per_trial:
        raise RuntimeError(
            f"Random baseline needs at least {picks_per_trial} valid candidates; found {len(valid_candidates)}"
        )
    rng = random.Random(seed)
    returns: list[float] = []
    for _ in range(trials):
        sample = rng.sample(valid_candidates, picks_per_trial)
        sample_returns = [
            (_price_value(price_panel, ticker, end_date) or 0)
            / (_price_value(price_panel, ticker, start_date) or 1)
            - 1.0
            for ticker in sample
        ]
        returns.append(sum(sample_returns) / len(sample_returns))
    random_mean = sum(returns) / len(returns) if returns else 0.0
    random_p95 = _percentile(returns, 0.95)
    random_p99 = _percentile(returns, 0.99)
    return {
        "schema_version": "phase91_random_baseline_v1",
        "primary_return": round(primary_return, 6),
        "random_mean": round(random_mean, 6),
        "random_p95": round(random_p95, 6),
        "random_p99": round(random_p99, 6),
        "primary_vs_random_mean": "PASS" if primary_return > random_mean else "FAIL",
        "primary_vs_random_p95": "PASS" if primary_return > random_p95 else "FAIL",
        "primary_vs_random_p99": "PASS" if primary_return > random_p99 else "FAIL",
        "trials": trials,
        "picks_per_trial": picks_per_trial,
        "candidate_count": len(valid_candidates),
        "seed": seed,
    }


def build_graduation_dashboard(
    *,
    state_rows: list[DailyPaperStateRow],
    pnl_rows: list[DailyPaperPnLRow],
    risk_rows: list[RiskEventRow],
    deviation_reports: list[dict[str, Any]],
    attribution_reports: list[dict[str, Any]],
    min_days: int = 30,
) -> dict[str, Any]:
    trading_days = len({row.date for row in state_rows})
    blocked_days = sum(1 for row in state_rows if row.orders_blocked)
    latest_nav = pnl_rows[-1].paper_nav if pnl_rows else 0.0
    max_drawdown = min((row.paper_drawdown_pct for row in state_rows), default=0.0)
    deviation_review_count = sum(
        1
        for report in deviation_reports
        if report.get("final_verdict") == "DEVIATION_REVIEW_REQUIRED"
    )
    risk_block_count = sum(1 for row in risk_rows if row.blocked)
    stable = (
        trading_days >= min_days
        and blocked_days == 0
        and deviation_review_count == 0
        and risk_block_count == 0
    )
    return {
        "schema_version": "phase9_graduation_dashboard_v1",
        "graduation_verdict": "PAPER_GRADUATION_REVIEW_READY" if stable else "PAPER_TRADING_BLOCKED",
        "review_windows": {
            "30d": {"eligible": trading_days >= 30, "observed_days": trading_days},
            "60d": {"eligible": trading_days >= 60, "observed_days": trading_days},
            "90d": {"eligible": trading_days >= 90, "observed_days": trading_days},
        },
        "paper_stability": {
            "trading_days": trading_days,
            "blocked_days": blocked_days,
            "latest_nav": round(latest_nav, 4),
            "max_drawdown_pct": round(max_drawdown, 4),
        },
        "audit_health": {
            "risk_block_count": risk_block_count,
            "deviation_review_required_count": deviation_review_count,
        },
        "deviation_metrics": {
            "report_count": len(deviation_reports),
            "latest_verdict": deviation_reports[-1].get("final_verdict") if deviation_reports else "NO_REPORTS",
        },
        "alpha_attribution_metrics": {
            "report_count": len(attribution_reports),
            "latest": attribution_reports[-1] if attribution_reports else {},
        },
    }


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")


def generate_phase9_outputs(
    *,
    output_dir: Path,
    state_rows: list[DailyPaperStateRow],
    order_rows: list[DailyPaperOrderRow],
    pnl_rows: list[DailyPaperPnLRow],
    risk_rows: list[RiskEventRow],
    expected_backtest_semantics: dict[str, Any],
    actual_live_semantics: dict[str, Any],
    beta: float,
    market_return: float,
    sector_allocation_return: float,
    theme_exposure_return: float,
    stock_selection_return: float,
) -> dict[str, Path]:
    if not state_rows or not pnl_rows:
        raise RuntimeError("Phase 9 output generation requires at least one state and pnl row.")

    ledger_path = output_dir / "phase9_daily_paper_ledger.jsonl"
    last_record = _last_ledger_record(ledger_path)
    last_ledger_date = str(last_record.get("asof_date")) if last_record else ""

    orders_by_date: dict[str, list[DailyPaperOrderRow]] = {}
    for row in order_rows:
        orders_by_date.setdefault(row.date, []).append(row)
    pnl_by_date = {row.date: row for row in pnl_rows}
    risk_by_date: dict[str, list[RiskEventRow]] = {}
    for row in risk_rows:
        risk_by_date.setdefault(row.date, []).append(row)

    for state in sorted(state_rows, key=lambda row: row.date):
        if last_ledger_date and state.date <= last_ledger_date:
            continue
        pnl = pnl_by_date.get(state.date)
        if pnl is None:
            raise RuntimeError(f"Missing PnL row for {state.date}")
        today_orders = orders_by_date.get(state.date, [])
        rankings = [
            {"rank": idx + 1, "ticker": row.ticker, "target_weight": row.target_weight}
            for idx, row in enumerate(
                sorted(today_orders, key=lambda row: row.target_weight, reverse=True)
            )
        ]
        append_daily_paper_ledger(
            ledger_path=ledger_path,
            asof_date=state.date,
            timestamp=datetime.now(timezone.utc),
            state_row=state,
            order_rows=today_orders,
            pnl_row=pnl,
            risk_events=risk_by_date.get(state.date, []),
            rankings=rankings,
            signals={"timing_mode": "live_safe", "risk_state": state.risk_state},
        )

    latest_pnl = pnl_rows[-1]
    first_pnl = pnl_rows[0]
    portfolio_return = (
        latest_pnl.paper_nav / first_pnl.paper_nav - 1.0
        if first_pnl.paper_nav
        else 0.0
    )
    deviation_report = build_live_vs_backtest_deviation_report(
        asof_date=state_rows[-1].date,
        expected=expected_backtest_semantics,
        actual=actual_live_semantics,
    )
    alpha_attribution = build_alpha_attribution(
        portfolio_return=portfolio_return,
        market_return=market_return,
        beta=beta,
        sector_allocation_return=sector_allocation_return,
        theme_exposure_return=theme_exposure_return,
        stock_selection_return=stock_selection_return,
    )
    graduation_dashboard = build_graduation_dashboard(
        state_rows=state_rows,
        pnl_rows=pnl_rows,
        risk_rows=risk_rows,
        deviation_reports=[deviation_report],
        attribution_reports=[alpha_attribution],
        min_days=30,
    )

    deviation_path = output_dir / "phase9_daily_deviation_report.json"
    attribution_path = output_dir / "phase9_alpha_attribution_report.json"
    dashboard_path = output_dir / "phase9_graduation_dashboard.json"
    _write_json(deviation_path, deviation_report)
    _write_json(attribution_path, alpha_attribution)
    _write_json(dashboard_path, graduation_dashboard)
    return {
        "ledger": ledger_path,
        "deviation_report": deviation_path,
        "alpha_attribution_report": attribution_path,
        "graduation_dashboard": dashboard_path,
    }
