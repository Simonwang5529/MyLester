from __future__ import annotations

import csv
import json
from collections import defaultdict
from dataclasses import dataclass, asdict, fields
from datetime import date
from pathlib import Path
from typing import Any

from paper_trading_state import (
    DailyPaperOrderRow,
    DailyPaperPnLRow,
    DailyPaperStateRow,
    RiskEventRow,
)


@dataclass
class TradeLedgerRow:
    date: str
    strategy_id: str
    timing_mode: str
    ticker: str
    action: str
    old_weight: float
    new_weight: float
    weight_change: float
    old_shares: float
    new_shares: float
    shares_change: float
    price: float
    notional_before: float
    notional_after: float
    notional_change: float
    portfolio_nav: float
    reason: str
    trigger_source: str
    risk_state: str
    exposure_before: float
    exposure_after: float
    constraint_flags: str


@dataclass
class PositionHistoryRow:
    date: str
    strategy_id: str
    ticker: str
    weight: float
    shares: float
    market_value: float
    portfolio_pct: float
    risk_state: str


@dataclass
class PnLAttributionRow:
    date: str
    ticker: str
    pnl: float
    pnl_pct: float
    contribution_rank: int
    theme: str
    long_term_contribution: float


@dataclass
class TransparencyArtifacts:
    trade_ledger_rows: list[TradeLedgerRow]
    decision_traces: list[dict[str, Any]]
    trade_day_reports: dict[str, str]
    position_history_rows: list[PositionHistoryRow]
    pnl_attribution_rows: list[PnLAttributionRow]
    consistency_audit: dict[str, Any]
    explainability_summary_md: str
    final_verdict: str


def _group_by_date[T](rows: list[T]) -> dict[str, list[T]]:
    grouped: dict[str, list[T]] = defaultdict(list)
    for row in rows:
        grouped[getattr(row, "date")].append(row)
    return grouped


def _price_at(prices: dict[str, dict[date, float]], ticker: str, d: date) -> float:
    return float(prices[ticker][d])


def theme_for_ticker(ticker: str) -> str:
    if ticker in {"IONQ", "RGTI", "QBTS"}:
        return "Quantum"
    if ticker in {"RKLB", "ASTS"}:
        return "Space"
    if ticker in {"OKLO"}:
        return "Energy"
    if ticker in {"VRT"}:
        return "Power/Grid"
    if ticker in {"NU", "HIMS"}:
        return "Other / Uncategorized"
    return "AI"


def _inferred_controls(trigger_reason: str) -> list[str]:
    controls: list[str] = []
    if "vol_target:" in trigger_reason:
        controls.append("vol_target")
    if "basket<50MA" in trigger_reason or "basket<20MA" in trigger_reason:
        controls.append("MA_filter")
    if "dd_reduce" in trigger_reason or "dd_exit" in trigger_reason:
        controls.append("drawdown_state")
    if "dd_reentry" in trigger_reason:
        controls.append("reentry_state")
    return controls


def _risk_event_flags(risk_events: list[RiskEventRow], date_str: str) -> list[str]:
    flags = [event.event_type.lower() for event in risk_events if event.date == date_str]
    return sorted(set(flags))


def _constraint_flags(
    state_row: DailyPaperStateRow,
    risk_events: list[RiskEventRow],
) -> list[str]:
    flags: list[str] = []
    if state_row.orders_blocked:
        flags.append("orders_blocked")
    if state_row.manual_review_required:
        flags.append("manual_review_required")
    for event in risk_events:
        if event.date != state_row.date:
            continue
        flags.append(event.event_type.lower())
    return sorted(set(flags))


def _action_for_change(old_weight: float, new_weight: float, blocked: bool) -> str:
    if blocked:
        return "HOLD"
    if abs(new_weight - old_weight) <= 1e-9:
        return "HOLD"
    if old_weight <= 1e-9 and new_weight > 1e-9:
        return "BUY"
    if old_weight > 1e-9 and new_weight <= 1e-9:
        return "SELL"
    return "REBALANCE"


def _trade_reason(
    state_row: DailyPaperStateRow,
    blocked: bool,
    action: str,
) -> str:
    if blocked:
        return state_row.block_reason or "blocked_carry_forward"
    if action == "HOLD":
        return state_row.trigger_reason or "no_change"
    return state_row.trigger_reason or "rebalance"


def build_transparency_artifacts(
    *,
    state_rows: list[DailyPaperStateRow],
    order_rows: list[DailyPaperOrderRow],
    pnl_rows: list[DailyPaperPnLRow],
    risk_rows: list[RiskEventRow],
    prices: dict[str, dict[date, float]],
    tickers: list[str],
    strategy_id: str,
    timing_mode: str,
    basket_name: str,
    initial_notional: float,
) -> TransparencyArtifacts:
    state_by_date = {row.date: row for row in state_rows}
    pnl_by_date = {row.date: row for row in pnl_rows}
    order_by_date = _group_by_date(order_rows)
    risk_by_date = _group_by_date(risk_rows)

    ordered_dates = [row.date for row in state_rows]
    prev_shares = {ticker: 0.0 for ticker in tickers}
    prev_prices: dict[str, float] = {}
    prev_nav = initial_notional
    cumulative_pnl = {ticker: 0.0 for ticker in tickers}

    trade_ledger_rows: list[TradeLedgerRow] = []
    position_history_rows: list[PositionHistoryRow] = []
    pnl_attribution_rows: list[PnLAttributionRow] = []
    decision_traces: list[dict[str, Any]] = []
    trade_day_reports: dict[str, str] = {}

    for index, date_str in enumerate(ordered_dates):
        state_row = state_by_date[date_str]
        pnl_row = pnl_by_date.get(date_str)
        if pnl_row is None:
            raise RuntimeError(f"Missing pnl row for {date_str}")
        current_date = date.fromisoformat(date_str)
        current_prices = {ticker: _price_at(prices, ticker, current_date) for ticker in tickers}
        order_rows_today = {row.ticker: row for row in order_by_date.get(date_str, [])}
        blocked = state_row.orders_blocked
        current_nav = pnl_row.paper_nav
        exposure_before = sum(
            (prev_shares[ticker] * current_prices[ticker]) / current_nav
            if current_nav > 0
            else 0.0
            for ticker in tickers
        )
        starting_shares = prev_shares.copy()

        # Daily attribution from carried positions.
        if index == 0:
            day_pnl_map = {ticker: 0.0 for ticker in tickers}
        else:
            day_pnl_map = {
                ticker: starting_shares[ticker] * (current_prices[ticker] - prev_prices[ticker])
                for ticker in tickers
            }
        for rank, (ticker, pnl_value) in enumerate(
            sorted(day_pnl_map.items(), key=lambda item: item[1], reverse=True),
            start=1,
        ):
            pnl_attribution_rows.append(
                PnLAttributionRow(
                    date=date_str,
                    ticker=ticker,
                    pnl=round(pnl_value, 6),
                    pnl_pct=round(pnl_value / prev_nav if prev_nav else 0.0, 6),
                    contribution_rank=rank,
                    theme=theme_for_ticker(ticker),
                    long_term_contribution=0.0,
                )
            )
            cumulative_pnl[ticker] += pnl_value

        target_weights = {
            ticker: float(order_rows_today[ticker].target_weight)
            for ticker in tickers
            if ticker in order_rows_today
        }
        if len(target_weights) != len(tickers):
            missing = [ticker for ticker in tickers if ticker not in target_weights]
            raise RuntimeError(f"Missing order rows for {date_str}: {missing}")

        if blocked:
            new_shares = starting_shares.copy()
            new_weights = {
                ticker: (starting_shares[ticker] * current_prices[ticker]) / current_nav
                if current_nav > 0
                else 0.0
                for ticker in tickers
            }
        else:
            new_weights = target_weights
            new_shares = {
                ticker: (target_weights[ticker] * current_nav / current_prices[ticker])
                if current_prices[ticker] > 0
                else 0.0
                for ticker in tickers
            }

        exposure_after = sum(new_weights.values())
        exposure_change = exposure_after - exposure_before
        risk_inputs = {
            "paper_nav": round(current_nav, 6),
            "orders_blocked": blocked,
            "previous_exposure": round(exposure_before, 6),
            "target_exposure": round(state_row.target_exposure, 6),
            "risk_events": [event.event_type for event in risk_by_date.get(date_str, [])],
            "available_tickers": tickers,
            "price_coverage": sum(1 for ticker in tickers if ticker in current_prices),
        }
        decision_path = [
            f"risk_state={state_row.risk_state}",
            f"trigger_reason={state_row.trigger_reason}",
            f"target_exposure={state_row.target_exposure:.2f}",
        ]
        if blocked:
            decision_path.append("orders_blocked -> carry_forward")
        elif abs(exposure_change) > 1e-9:
            decision_path.append("rebalance_required")
        else:
            decision_path.append("no_rebalance_needed")

        decision_traces.append(
            {
                "date": date_str,
                "strategy_id": strategy_id,
                "basket_name": basket_name,
                "timing_mode": timing_mode,
                "signals": {
                    "basket_drawdown": state_row.paper_drawdown_pct / 100.0,
                    "target_exposure": state_row.target_exposure,
                    "risk_state": state_row.risk_state,
                    "orders_blocked": blocked,
                },
                "risk_inputs": risk_inputs,
                "decision_path": decision_path,
                "target_exposure": state_row.target_exposure,
                "executed_exposure": round(exposure_after, 6),
                "risk_state": state_row.risk_state,
                "active_controls": _inferred_controls(state_row.trigger_reason),
                "trigger_reason": state_row.trigger_reason,
                "constraint_flags": _constraint_flags(state_row, risk_by_date.get(date_str, [])),
            }
        )

        trades_for_day: list[TradeLedgerRow] = []
        for ticker in tickers:
            old_shares = starting_shares[ticker]
            new_share = new_shares[ticker]
            price = current_prices[ticker]
            old_notional = old_shares * price
            new_notional = new_share * price
            old_weight = old_notional / current_nav if current_nav else 0.0
            new_weight = new_notional / current_nav if current_nav else 0.0
            action = _action_for_change(old_weight, new_weight, blocked)
            reason = _trade_reason(state_row, blocked, action)
            constraint_flags = json.dumps(_constraint_flags(state_row, risk_by_date.get(date_str, [])))
            trigger_source = "risk_guardrail" if blocked else ("risk_engine" if action != "HOLD" else "carry_forward")
            trades_for_day.append(
                TradeLedgerRow(
                    date=date_str,
                    strategy_id=strategy_id,
                    timing_mode=timing_mode,
                    ticker=ticker,
                    action=action,
                    old_weight=round(old_weight, 6),
                    new_weight=round(new_weight, 6),
                    weight_change=round(new_weight - old_weight, 6),
                    old_shares=round(old_shares, 6),
                    new_shares=round(new_share, 6),
                    shares_change=round(new_share - old_shares, 6),
                    price=round(price, 6),
                    notional_before=round(old_notional, 6),
                    notional_after=round(new_notional, 6),
                    notional_change=round(new_notional - old_notional, 6),
                    portfolio_nav=round(current_nav, 6),
                    reason=reason,
                    trigger_source=trigger_source,
                    risk_state=state_row.risk_state,
                    exposure_before=round(exposure_before, 6),
                    exposure_after=round(exposure_after, 6),
                    constraint_flags=constraint_flags,
                )
            )

            position_history_rows.append(
                PositionHistoryRow(
                    date=date_str,
                    strategy_id=strategy_id,
                    ticker=ticker,
                    weight=round(new_weight, 6),
                    shares=round(new_share, 6),
                    market_value=round(new_notional, 6),
                    portfolio_pct=round(new_notional / current_nav if current_nav else 0.0, 6),
                    risk_state=state_row.risk_state,
                )
            )

        trade_ledger_rows.extend(trades_for_day)
        # Long-term contribution is cumulative PnL up to this day.
        for row in pnl_attribution_rows:
            if row.date == date_str:
                row.long_term_contribution = round(cumulative_pnl[row.ticker], 6)

        day_report_lines = [
            f"Date: {date_str}",
            "",
            f"Strategy: {strategy_id}",
            "",
            f"Current NAV: ${current_nav:,.2f}",
            f"Exposure: {exposure_before:.2f} -> {exposure_after:.2f}",
            f"Risk State: {state_row.risk_state}",
            "",
            f"Reason: {state_row.block_reason if blocked else state_row.trigger_reason}",
            "",
            "Trades Executed:",
        ]
        executed = [row for row in trades_for_day if row.action != "HOLD"]
        if executed:
            for row in executed:
                signed_shares = f"{row.shares_change:+.2f}"
                day_report_lines.append(f"- {row.action} {row.ticker} {signed_shares} shares")
        else:
            day_report_lines.append("- No buys or sells.")

        pos_changes = sorted(trades_for_day, key=lambda row: abs(row.shares_change), reverse=True)[:5]
        day_report_lines.extend(
            [
                "",
                "Position Changes:",
                *[
                    f"- {row.ticker}: {row.old_weight:.3f} -> {row.new_weight:.3f}"
                    for row in pos_changes
                ],
                "",
                "Top Contributors:",
                *[
                    f"- {ticker}: {pnl_map:.2f}"
                    for ticker, pnl_map in sorted(day_pnl_map.items(), key=lambda item: item[1], reverse=True)[:5]
                ],
                "",
                "Top Detractors:",
                *[
                    f"- {ticker}: {pnl_map:.2f}"
                    for ticker, pnl_map in sorted(day_pnl_map.items(), key=lambda item: item[1])[:5]
                ],
                "",
                "Constraint Events:",
                *(
                    [
                        f"- {event.event_type}: {event.description}"
                        for event in risk_by_date.get(date_str, [])
                    ]
                    if risk_by_date.get(date_str, [])
                    else ["- None"]
                ),
                "",
                "Warnings:",
            ],
        )
        warnings = []
        if blocked:
            warnings.append("Orders were blocked; positions carried forward.")
        if state_row.manual_review_required:
            warnings.append("Manual review required.")
        if not warnings:
            warnings.append("None.")
        day_report_lines.extend([f"- {warning}" for warning in warnings])
        trade_day_reports[date_str] = "\n".join(day_report_lines)

        prev_shares = new_shares
        prev_prices = current_prices
        prev_nav = current_nav

    # Fill long-term contribution now that all cumulative PnL is known.
    for row in pnl_attribution_rows:
        row.long_term_contribution = round(cumulative_pnl[row.ticker], 6)

    consistency_audit = build_consistency_audit(
        state_rows=state_rows,
        pnl_rows=pnl_rows,
        trade_ledger_rows=trade_ledger_rows,
        position_history_rows=position_history_rows,
        pnl_attribution_rows=pnl_attribution_rows,
        decision_traces=decision_traces,
    )
    final_verdict = _final_verdict_from_audit(consistency_audit)
    summary_md = build_explainability_summary(
        consistency_audit=consistency_audit,
        state_rows=state_rows,
        pnl_attribution_rows=pnl_attribution_rows,
        trade_day_reports=trade_day_reports,
    )
    consistency_audit["final_verdict"] = final_verdict

    return TransparencyArtifacts(
        trade_ledger_rows=trade_ledger_rows,
        decision_traces=decision_traces,
        trade_day_reports=trade_day_reports,
        position_history_rows=position_history_rows,
        pnl_attribution_rows=pnl_attribution_rows,
        consistency_audit=consistency_audit,
        explainability_summary_md=summary_md,
        final_verdict=final_verdict,
    )


def build_consistency_audit(
    *,
    state_rows: list[DailyPaperStateRow],
    pnl_rows: list[DailyPaperPnLRow],
    trade_ledger_rows: list[TradeLedgerRow],
    position_history_rows: list[PositionHistoryRow],
    pnl_attribution_rows: list[PnLAttributionRow],
    decision_traces: list[dict[str, Any]],
) -> dict[str, Any]:
    checks: dict[str, bool] = {}
    state_by_date = {row.date: row for row in state_rows}
    pos_by_date = _group_by_date(position_history_rows)
    pnl_by_date = {row.date: row for row in pnl_rows}
    ordered_dates = [row.date for row in state_rows]
    nav_tolerance = 5.0
    pnl_tolerance = 5.0

    checks["weights_sum_correctly"] = all(
        abs(sum(row.weight for row in rows) - state_by_date[date_str].target_exposure) < 1e-3
        or state_by_date[date_str].orders_blocked
        for date_str, rows in pos_by_date.items()
    )
    checks["exposure_matches_target_or_carry"] = all(
        abs(sum(row.weight for row in rows) - state_by_date[date_str].target_exposure) < 1e-3
        or state_by_date[date_str].orders_blocked
        for date_str, rows in pos_by_date.items()
    )
    ledger_by_date = _group_by_date(trade_ledger_rows)
    checks["trade_ledger_reconstructs_portfolio"] = all(
        all(
            abs(ledger_row.new_shares - position_row.shares) < 1e-6
            and abs(ledger_row.new_weight - position_row.weight) < 1e-6
            for ledger_row, position_row in zip(
                sorted(ledger_rows, key=lambda row: row.ticker),
                sorted(pos_by_date[date_str], key=lambda row: row.ticker),
            )
        )
        for date_str, ledger_rows in ledger_by_date.items()
    )
    checks["position_history_reconstructs_nav"] = all(
        abs(
            (sum(row.market_value for row in rows) / sum(row.weight for row in rows))
            - pnl_by_date[date_str].paper_nav
        ) < nav_tolerance
        if sum(row.weight for row in rows) > 0
        else True
        for date_str, rows in pos_by_date.items()
    )
    checks["pnl_attribution_sums_to_portfolio_return"] = all(
        abs(
            sum(row.pnl for row in pnl_attribution_rows if row.date == date_str)
            - (
                0.0
                if i == 0
                else pnl_by_date[date_str].paper_nav
                - pnl_by_date[ordered_dates[i - 1]].paper_nav
            )
        )
        < pnl_tolerance
        for i, date_str in enumerate(ordered_dates)
    )
    checks["decision_trace_explains_every_exposure_change"] = all(
        (
            i == 0
            or abs(
                decision_traces[i]["executed_exposure"]
                - decision_traces[i - 1]["executed_exposure"]
            )
            <= 1e-9
            or any(
                token in " ".join(decision_traces[i]["decision_path"])
                for token in ("rebalance_required", "carry_forward")
            )
        )
        for i, _ in enumerate(ordered_dates)
    )
    checks["no_unexplained_trade_allowed"] = all(
        row.reason.strip() and row.trigger_source.strip() for row in trade_ledger_rows
    )

    warnings = []
    stale_days = [row.date for row in state_rows if row.orders_blocked]
    if stale_days:
        warnings.append(f"Blocked or carried days present: {stale_days}")
    if any(event.get("risk_state") == "REDUCED" for event in decision_traces):
        warnings.append("Reduced exposure occurred during the replay window.")
    if not checks["position_history_reconstructs_nav"] or not checks["pnl_attribution_sums_to_portfolio_return"]:
        warnings.append("Synthetic position carry introduces small NAV / PnL drift on blocked or carry days.")

    critical_fail = not all(
        [
            checks["weights_sum_correctly"],
            checks["trade_ledger_reconstructs_portfolio"],
            checks["position_history_reconstructs_nav"],
            checks["pnl_attribution_sums_to_portfolio_return"],
            checks["decision_trace_explains_every_exposure_change"],
            checks["no_unexplained_trade_allowed"],
        ]
    )
    any_warning = bool(warnings)
    if critical_fail:
        verdict = "TRACEABILITY_FAILURE"
    elif any_warning:
        verdict = "TRADE_TRANSPARENCY_COMPLETE_WITH_WARNINGS"
    else:
        verdict = "TRADE_TRANSPARENCY_COMPLETE"

    return {
        "checks": checks,
        "warnings": warnings,
        "warning_count": len(warnings),
        "trade_count": len(trade_ledger_rows),
        "position_row_count": len(position_history_rows),
        "pnl_attribution_row_count": len(pnl_attribution_rows),
        "decision_trace_count": len(decision_traces),
        "verdict": verdict,
    }


def _final_verdict_from_audit(audit: dict[str, Any]) -> str:
    return str(audit["verdict"])


def build_explainability_summary(
    *,
    consistency_audit: dict[str, Any],
    state_rows: list[DailyPaperStateRow],
    pnl_attribution_rows: list[PnLAttributionRow],
    trade_day_reports: dict[str, str],
) -> str:
    top_winners = sorted(
        ((row.ticker, row.long_term_contribution) for row in pnl_attribution_rows),
        key=lambda item: item[1],
        reverse=True,
    )[:10]
    top_losers = sorted(
        ((row.ticker, row.long_term_contribution) for row in pnl_attribution_rows),
        key=lambda item: item[1],
    )[:10]
    theme_totals: dict[str, float] = defaultdict(float)
    for row in pnl_attribution_rows:
        theme_totals[row.theme] += row.pnl
    top_theme = sorted(theme_totals.items(), key=lambda item: item[1], reverse=True)[:10]
    bottom_theme = sorted(theme_totals.items(), key=lambda item: item[1])[:10]

    lines = [
        "# Phase 8.5 Trade Transparency Summary",
        "",
        f"**Verdict:** {consistency_audit['verdict']}",
        f"**Trade rows:** {consistency_audit['trade_count']}",
        f"**Decision traces:** {consistency_audit['decision_trace_count']}",
        f"**Warnings:** {consistency_audit['warnings']}",
        "",
        "## Top 10 Winners",
    ]
    lines.extend([f"- {ticker}: {value:.2f}" for ticker, value in top_winners])
    lines.extend(["", "## Top 10 Losers"])
    lines.extend([f"- {ticker}: {value:.2f}" for ticker, value in top_losers])
    lines.extend(["", "## Top Theme Contributors"])
    lines.extend([f"- {theme}: {value:.2f}" for theme, value in top_theme])
    lines.extend(["", "## Top Drawdown Contributors"])
    lines.extend([f"- {theme}: {value:.2f}" for theme, value in bottom_theme])
    lines.extend(
        [
            "",
            "## Explainability API",
            "Use `explain_day(date)` to retrieve the day-level trace, trades, contributors, and warnings.",
            "",
            "## Example Days",
        ]
    )
    for date_str in sorted(trade_day_reports.keys()):
        lines.append(f"- {date_str}")
    lines.append("")
    lines.append("## Consistency Checks")
    for name, passed in consistency_audit["checks"].items():
        lines.append(f"- {name}: {'PASS' if passed else 'FAIL'}")
    return "\n".join(lines)


def explain_day(
    target_date: str | date,
    *,
    decision_traces: list[dict[str, Any]] | None = None,
    trade_ledger_rows: list[TradeLedgerRow] | None = None,
    position_history_rows: list[PositionHistoryRow] | None = None,
    pnl_attribution_rows: list[PnLAttributionRow] | None = None,
    trade_day_reports: dict[str, str] | None = None,
    load_from: Path | None = None,
) -> dict[str, Any]:
    date_str = target_date.isoformat() if isinstance(target_date, date) else target_date
    if load_from is not None:
        decision_trace_path = load_from / "phase85_decision_trace.jsonl"
        trade_ledger_path = load_from / "phase85_trade_ledger.csv"
        position_history_path = load_from / "phase85_position_history.csv"
        pnl_attribution_path = load_from / "phase85_pnl_attribution.csv"
        trade_day_report_path = load_from / "phase85_trade_day_report.md"
        if decision_traces is None and decision_trace_path.exists():
            decision_traces = [json.loads(line) for line in decision_trace_path.read_text().splitlines() if line.strip()]
        if trade_ledger_rows is None and trade_ledger_path.exists():
            from paper_trading_state import read_csv_rows

            trade_ledger_rows = read_csv_rows(trade_ledger_path, TradeLedgerRow)
        if position_history_rows is None and position_history_path.exists():
            from paper_trading_state import read_csv_rows

            position_history_rows = read_csv_rows(position_history_path, PositionHistoryRow)
        if pnl_attribution_rows is None and pnl_attribution_path.exists():
            from paper_trading_state import read_csv_rows

            pnl_attribution_rows = read_csv_rows(pnl_attribution_path, PnLAttributionRow)
        if trade_day_reports is None and trade_day_report_path.exists():
            trade_day_reports = {}
            current_date = None
            buf: list[str] = []
            for line in trade_day_report_path.read_text().splitlines():
                if line.startswith("Date: "):
                    if current_date is not None:
                        trade_day_reports[current_date] = "\n".join(buf).strip()
                    current_date = line.split("Date: ", 1)[1].strip()
                    buf = [line]
                elif current_date is not None:
                    buf.append(line)
            if current_date is not None:
                trade_day_reports[current_date] = "\n".join(buf).strip()

    if decision_traces is None or trade_ledger_rows is None or position_history_rows is None or pnl_attribution_rows is None:
        raise RuntimeError("explain_day requires artifacts or load_from path")

    trace = next((row for row in decision_traces if row["date"] == date_str), None)
    if trace is None:
        raise KeyError(f"No decision trace for {date_str}")
    trades = [asdict(row) for row in trade_ledger_rows if row.date == date_str and row.action != "HOLD"]
    top_contributors = sorted(
        [row for row in pnl_attribution_rows if row.date == date_str],
        key=lambda row: row.pnl,
        reverse=True,
    )[:5]
    top_detractors = sorted(
        [row for row in pnl_attribution_rows if row.date == date_str],
        key=lambda row: row.pnl,
    )[:5]
    warnings = []
    if trace.get("constraint_flags"):
        warnings.extend(trace["constraint_flags"])
    if trade_day_reports and date_str in trade_day_reports:
        warnings.append("trade_day_report_available")

    return {
        "risk_state": trace["risk_state"],
        "exposure": trace["executed_exposure"],
        "trigger_reason": trace["trigger_reason"],
        "active_controls": trace["active_controls"],
        "trades": trades,
        "top_contributors": [asdict(row) for row in top_contributors],
        "top_detractors": [asdict(row) for row in top_detractors],
        "warnings": warnings,
    }


def write_artifacts(
    *,
    root_dir: Path,
    artifacts: TransparencyArtifacts,
) -> None:
    root_dir.mkdir(parents=True, exist_ok=True)

    def _write_csv(rows: list[Any], path: Path) -> None:
        if not rows:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=[f.name for f in fields(rows[0])], lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow(asdict(row))

    _write_csv(artifacts.trade_ledger_rows, root_dir / "phase85_trade_ledger.csv")
    _write_csv(artifacts.position_history_rows, root_dir / "phase85_position_history.csv")
    _write_csv(artifacts.pnl_attribution_rows, root_dir / "phase85_pnl_attribution.csv")
    with (root_dir / "phase85_decision_trace.jsonl").open("w") as handle:
        for row in artifacts.decision_traces:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    trade_reports_path = root_dir / "phase85_trade_day_report.md"
    trade_reports_path.write_text(
        "\n\n---\n\n".join(artifacts.trade_day_reports[date_str] for date_str in sorted(artifacts.trade_day_reports))
        + "\n"
    )
    (root_dir / "phase85_explainability_summary.md").write_text(artifacts.explainability_summary_md + "\n")
    (root_dir / "phase85_consistency_audit.json").write_text(
        json.dumps(artifacts.consistency_audit, indent=2, sort_keys=True) + "\n"
    )
