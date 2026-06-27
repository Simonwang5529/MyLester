#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
for path in (str(_SRC), str(_ROOT / "scripts")):
    if path not in sys.path:
        sys.path.insert(0, path)

from mypeice.agents.investment.engine_attribution_framework import load_json  # noqa: E402
from mypeice.agents.investment.prices import PriceService  # noqa: E402
from phase9_drawdown_attribution import build_phase9_replay_rows  # noqa: E402
from phase11_protocol_integration_audit import (  # noqa: E402
    _integrate_protocol_fields,
    _protocol_stop_return,
)

OUT_REPORT = "phase12e_percent_sizing_report.json"
OUT_SUMMARY = "phase12e_percent_sizing_summary.md"
OUT_MODELS = "phase12e_percent_model_comparison.csv"
OUT_EQUITY = "phase12e_percent_equity_curve.csv"
OUT_MONTHLY = "phase12e_percent_monthly_returns.csv"
OUT_TRADES = "phase12e_percent_trade_ledger.csv"

HOLDING_DAYS = 3
DEFAULT_INITIAL_CAPITAL = 50_000.0
PERCENT_MODELS = {
    "top3_1pct": 0.01,
    "top3_2pct": 0.02,
    "top3_3pct": 0.03,
    "top3_5pct": 0.05,
    "top3_15pct": 0.15,
    "top3_20pct": 0.20,
    "top3_25pct": 0.25,
}
TOPN = 3


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Phase 12E percent sizing replay.")
    parser.add_argument("--replay-report", default=str(_ROOT / "full_agent_replay_24m.json"))
    parser.add_argument("--out-dir", default=str(_ROOT))
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--initial-capital", type=float, default=DEFAULT_INITIAL_CAPITAL)
    parser.add_argument("--start-date", default=None)
    parser.add_argument("--end-date", default=None)
    parser.add_argument("--no-price-fetch", action="store_true")
    parser.add_argument("--min-periods", type=int, default=30)
    args = parser.parse_args()

    replay_path = Path(args.replay_report).expanduser().resolve()
    replay = load_json(replay_path)
    price_provider = None if args.no_price_fetch else PriceService(history_timeout_seconds=12.0)
    rows = build_phase9_replay_rows(replay, price_provider=price_provider, benchmark=args.benchmark)
    out_dir = Path(args.out_dir).expanduser().resolve()
    report = write_phase12e_percent_sizing_outputs(
        rows,
        out_dir=out_dir,
        initial_capital=args.initial_capital,
        start_date=args.start_date,
        end_date=args.end_date,
        min_periods=args.min_periods,
    )
    report["source"] = {
        "source_replay_report": str(replay_path),
        "benchmark": args.benchmark,
        "price_fetch": not args.no_price_fetch,
        "portfolio_sizing_audit_only": True,
        "broker_connected": False,
        "auto_ordering_enabled": False,
        "momentum_rs_flow_recovery_modified": False,
        "risk_or_execution_protocol_modified": False,
        "requested_start_date": args.start_date,
        "requested_end_date": args.end_date,
    }
    (out_dir / OUT_REPORT).write_text(json.dumps(report, indent=2))
    (out_dir / OUT_SUMMARY).write_text(_summary_markdown(report))
    print(f"Wrote {out_dir / OUT_REPORT}")
    print(f"Wrote {out_dir / OUT_SUMMARY}")


def build_phase12e_percent_sizing_replay(
    rows: list[dict[str, Any]],
    *,
    initial_capital: float = DEFAULT_INITIAL_CAPITAL,
    start_date: str | None = None,
    end_date: str | None = None,
    min_periods: int = 30,
) -> dict[str, Any]:
    integrated = _date_filtered(_integrated_rows(rows), start_date=start_date, end_date=end_date)
    periods = _ranked_periods(integrated)
    runs = {
        name: _run_percent_model(periods, model=name, base_pct=base_pct, initial_capital=initial_capital)
        for name, base_pct in PERCENT_MODELS.items()
    }
    comparison = {name: payload["metrics"] for name, payload in runs.items()}
    return {
        "generated_from": "phase12e_percent_sizing_replay",
        "objective": "Replay Top3 percent-of-current-NAV sizing models using frozen Phase 11 risk protocol fields.",
        "input_row_count": len(rows),
        "actionable_row_count": len(integrated),
        "period_count": len(periods),
        "initial_capital": float(initial_capital),
        "requested_window": {"start_date": start_date, "end_date": end_date},
        "effective_window": _effective_window(integrated),
        "topn": TOPN,
        "holding_period_days": HOLDING_DAYS,
        "percent_model_comparison": comparison,
        "monthly_returns": {name: payload["monthly_returns"] for name, payload in runs.items()},
        "equity_curves": {name: payload["equity_curve"] for name, payload in runs.items()},
        "trade_ledgers": {name: payload["trades"] for name, payload in runs.items()},
        "guardrails": {
            "portfolio_sizing_audit_only": True,
            "flow_recovery_momentum_rs_frozen": True,
            "momentum_rs_flow_modified": False,
            "recovery_modified": False,
            "risk_protocol": "risky_bucket_followthrough_protocol",
            "risk_protocol_modified": False,
            "execution_protocol_modified": False,
            "hard_filtered_very_high_volatility_or_small_cap": False,
            "large_or_pyramid_enabled": False,
            "broker_connected": False,
            "auto_ordering_enabled": False,
        },
        "final_verdict": _final_verdict(comparison, min_periods=min_periods, period_count=len(periods)),
    }


def write_phase12e_percent_sizing_outputs(
    rows: list[dict[str, Any]],
    *,
    out_dir: str | Path,
    initial_capital: float = DEFAULT_INITIAL_CAPITAL,
    start_date: str | None = None,
    end_date: str | None = None,
    min_periods: int = 30,
) -> dict[str, Any]:
    output_dir = Path(out_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    report = build_phase12e_percent_sizing_replay(
        rows,
        initial_capital=initial_capital,
        start_date=start_date,
        end_date=end_date,
        min_periods=min_periods,
    )
    (output_dir / OUT_REPORT).write_text(json.dumps(report, indent=2))
    (output_dir / OUT_SUMMARY).write_text(_summary_markdown(report))
    _write_csv(output_dir / OUT_MODELS, _model_csv_rows(report))
    _write_csv(output_dir / OUT_EQUITY, _equity_csv_rows(report))
    _write_csv(output_dir / OUT_MONTHLY, _monthly_csv_rows(report))
    _write_csv(output_dir / OUT_TRADES, _trade_csv_rows(report))
    return report


def _integrated_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output = []
    for row in rows:
        if row.get("short_horizon_state") != "ACTIONABLE_SMALL_TRADE":
            continue
        if row.get("forward_3d") is None or row.get("mae") is None:
            continue
        output.append(_integrate_protocol_fields(_normalize(row), shadow_protocols={}))
    return output


def _date_filtered(rows: list[dict[str, Any]], *, start_date: str | None, end_date: str | None) -> list[dict[str, Any]]:
    if not start_date and not end_date:
        return rows
    filtered = []
    for row in rows:
        day = str(row.get("date") or "")
        if start_date and day < start_date:
            continue
        if end_date and day > end_date:
            continue
        filtered.append(row)
    return filtered


def _effective_window(rows: list[dict[str, Any]]) -> dict[str, str | None]:
    dates = sorted({str(row.get("date") or "") for row in rows if row.get("date")})
    return {"start_date": dates[0] if dates else None, "end_date": dates[-1] if dates else None}


def _ranked_periods(rows: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_date[str(row.get("date") or "")].append(row)
    all_dates = sorted(day for day in by_date if day)
    selected_dates = all_dates[::HOLDING_DAYS]
    periods: list[list[dict[str, Any]]] = []
    for day in selected_dates:
        ranked = sorted(
            by_date[day],
            key=lambda row: (
                _float(row.get("short_horizon_score")),
                -_float(row.get("final_rank"), default=999999.0),
                str(row.get("ticker") or ""),
            ),
            reverse=True,
        )
        periods.append(ranked[:TOPN])
    return periods


def _run_percent_model(
    periods: list[list[dict[str, Any]]],
    *,
    model: str,
    base_pct: float,
    initial_capital: float,
) -> dict[str, Any]:
    nav = float(initial_capital)
    equity_curve = [{"date": _period_date(periods[0]) if periods else "", "nav": round(nav, 2), "period_return": 0.0}]
    period_returns: list[float] = []
    trades: list[dict[str, Any]] = []
    gross_profit = 0.0
    gross_loss = 0.0
    capital_used_values: list[float] = []
    turnover_values: list[float] = []
    previous_weights: dict[str, float] = {}

    for period in periods:
        current_weights: dict[str, float] = {}
        period_return = 0.0
        entry_nav = nav
        entry_day = _period_date(period)
        for rank, row in enumerate(period, start=1):
            sizing = _position_sizing(row, base_pct=base_pct)
            stopped = _protocol_stop_return(row)
            trade_return = _float(stopped.get("net_return"))
            contribution = sizing["effective_position_pct"] * trade_return
            period_return += contribution
            ticker = str(row.get("ticker") or "").upper()
            current_weights[ticker] = sizing["total_position_pct"]
            pnl = entry_nav * contribution
            if pnl >= 0:
                gross_profit += pnl
            else:
                gross_loss += abs(pnl)
            trades.append(
                {
                    "model": model,
                    "entry_date": entry_day,
                    "ticker": ticker,
                    "rank": rank,
                    "short_horizon_score": row.get("short_horizon_score"),
                    "risk_bucket": row.get("risk_bucket"),
                    "initial_tranche_multiplier": sizing["initial_tranche_multiplier"],
                    "base_position_pct": round(base_pct, 6),
                    "initial_position_pct": sizing["initial_position_pct"],
                    "add_position_pct": sizing["add_position_pct"],
                    "effective_position_pct": sizing["effective_position_pct"],
                    "total_position_pct": sizing["total_position_pct"],
                    "add_allowed": bool(row.get("add_allowed")),
                    "same_day_add_allowed": bool(row.get("same_day_add_allowed")),
                    "add_semantics": "followthrough_only_not_entry_time_size_permission",
                    "forward_3d": row.get("forward_3d"),
                    "mae": row.get("mae"),
                    "mfe": row.get("mfe"),
                    "net_return": round(trade_return, 6),
                    "stopped": bool(stopped.get("stop_hit")),
                    "pnl": round(pnl, 2),
                }
            )
        capital_used_values.append(sum(current_weights.values()))
        turnover_values.append(_turnover(previous_weights, current_weights))
        previous_weights = current_weights
        nav *= 1.0 + period_return
        period_returns.append(period_return)
        equity_curve.append({"date": entry_day, "nav": round(nav, 2), "period_return": round(period_return, 6)})

    metrics = _metrics(
        equity_curve,
        period_returns=period_returns,
        gross_profit=gross_profit,
        gross_loss=gross_loss,
        initial_capital=initial_capital,
    )
    avg_capital_used = _mean(capital_used_values)
    peak_capital_used = round(max(capital_used_values), 6) if capital_used_values else None
    metrics.update(
        {
            "model": model,
            "base_position_pct": round(base_pct, 6),
            "trade_count": len(trades),
            "avg_capital_used": avg_capital_used,
            "peak_capital_used": peak_capital_used,
            "cash_pct": round(_mean([1.0 - min(1.0, value) for value in capital_used_values]) or 0.0, 6)
            if capital_used_values
            else None,
            "capital_constraint": _capital_constraint(peak_capital_used),
            "turnover": _mean(turnover_values),
            "average_holding_period": HOLDING_DAYS if trades else None,
        }
    )
    return {
        "metrics": metrics,
        "monthly_returns": _monthly_returns(equity_curve),
        "equity_curve": equity_curve,
        "trades": trades,
    }


def _position_sizing(row: dict[str, Any], *, base_pct: float) -> dict[str, float]:
    initial_multiplier = max(0.0, min(1.0, _float(row.get("initial_tranche_multiplier"), default=1.0)))
    initial = round(base_pct * initial_multiplier, 6)
    add = round(base_pct, 6) if bool(row.get("add_allowed")) else 0.0
    total = round(initial + add, 6)
    return {
        "initial_tranche_multiplier": round(initial_multiplier, 6),
        "initial_position_pct": initial,
        "add_position_pct": add,
        "total_position_pct": total,
        "effective_position_pct": total,
    }


def _metrics(
    equity_curve: list[dict[str, Any]],
    *,
    period_returns: list[float],
    gross_profit: float,
    gross_loss: float,
    initial_capital: float,
) -> dict[str, Any]:
    navs = [float(row["nav"]) for row in equity_curve]
    total_return = navs[-1] / initial_capital - 1.0 if navs else 0.0
    start = _date(equity_curve[0]["date"]) if equity_curve else None
    end = _date(equity_curve[-1]["date"]) if equity_curve else None
    years = ((end - start).days / 365.25) if start and end and end > start else max(1 / 252, len(period_returns) * HOLDING_DAYS / 252.0)
    cagr = (1.0 + total_return) ** (1.0 / years) - 1.0 if years > 0 and total_return > -1.0 else -1.0
    return {
        "total_return": round(total_return, 6),
        "CAGR": round(cagr, 6),
        "monthly_compounded_return": round((1.0 + cagr) ** (1.0 / 12.0) - 1.0, 6) if cagr > -1.0 else -1.0,
        "max_drawdown": _max_drawdown(navs),
        "Sharpe": _sharpe(period_returns),
        "profit_factor": round(gross_profit / gross_loss, 6) if gross_loss else None,
        "period_count": len(period_returns),
    }


def _monthly_returns(equity_curve: list[dict[str, Any]]) -> dict[str, float]:
    month_nav: dict[str, float] = {}
    for row in equity_curve:
        if row.get("date"):
            month_nav[str(row["date"])[:7]] = float(row["nav"])
    months = sorted(month_nav)
    output: dict[str, float] = {}
    for idx in range(1, len(months)):
        output[months[idx]] = round(month_nav[months[idx]] / month_nav[months[idx - 1]] - 1.0, 6)
    return output


def _final_verdict(comparison: dict[str, dict[str, Any]], *, min_periods: int, period_count: int) -> str:
    if period_count < min_periods:
        return "PHASE12E_SAMPLE_LIMITED"
    viable = [
        model
        for model, row in comparison.items()
        if (row.get("CAGR") or 0.0) > 0.0
        and (row.get("Sharpe") or 0.0) > 0.0
        and (row.get("max_drawdown") or -1.0) > -0.25
        and (row.get("peak_capital_used") or 1.0) <= 0.40
    ]
    if "top3_2pct" in viable and len(viable) >= 2:
        return "PHASE12E_PERCENT_SIZING_PASS"
    if viable:
        return "PHASE12E_PERCENT_SIZING_PARTIAL"
    return "PHASE12E_PERCENT_SIZING_FAIL"


def _model_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(payload) for payload in report["percent_model_comparison"].values()]


def _equity_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for model, curve in report["equity_curves"].items():
        for row in curve:
            rows.append({"model": model, **row})
    return rows


def _monthly_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    months = sorted({month for payload in report["monthly_returns"].values() for month in payload})
    rows = []
    for month in months:
        row = {"month": month}
        for model, payload in report["monthly_returns"].items():
            row[model] = payload.get(month)
        rows.append(row)
    return rows


def _trade_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(trade) for trades in report["trade_ledgers"].values() for trade in trades]


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("")
        return
    fieldnames = sorted({key for row in rows for key in row})
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _summary_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase 12E Percent Sizing Replay",
        "",
        f"Final verdict: `{report['final_verdict']}`",
        f"Initial capital: `${report['initial_capital']:,.0f}`",
        f"Requested window: `{report['requested_window'].get('start_date')}` to `{report['requested_window'].get('end_date')}`",
        f"Effective window: `{report['effective_window'].get('start_date')}` to `{report['effective_window'].get('end_date')}`",
        f"Actionable rows: `{report['actionable_row_count']}`",
        "",
        "| Model | Base % | Total Return | CAGR | Monthly | Sharpe | Max DD | Avg Capital | Peak Capital | Capital Constraint | Profit Factor |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|",
    ]
    for model, row in report["percent_model_comparison"].items():
        lines.append(
            f"| {model} | {_fmt_pct(row.get('base_position_pct'))} | {_fmt_pct(row.get('total_return'))} | "
            f"{_fmt_pct(row.get('CAGR'))} | {_fmt_pct(row.get('monthly_compounded_return'))} | "
            f"{_fmt(row.get('Sharpe'))} | {_fmt_pct(row.get('max_drawdown'))} | "
            f"{_fmt_pct(row.get('avg_capital_used'))} | {_fmt_pct(row.get('peak_capital_used'))} | "
            f"{row.get('capital_constraint') or ''} | "
            f"{_fmt(row.get('profit_factor'))} |"
        )
    lines.append("")
    lines.append("This audit changes only portfolio percent sizing. Momentum, RS, Flow, Recovery, and Phase 10/11 protocol logic remain frozen.")
    return "\n".join(lines)


def _period_date(period: list[dict[str, Any]]) -> str:
    return str(period[0].get("date") or "") if period else ""


def _capital_constraint(peak_capital_used: float | None) -> str:
    if peak_capital_used is None:
        return "no_trades"
    if peak_capital_used > 1.0:
        return "requires_leverage_or_margin"
    return "cash_account_feasible"


def _normalize(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    out["ticker"] = str(row.get("ticker") or "").upper()
    out["date"] = str(row.get("date") or row.get("as_of") or "")
    out["volatility_bucket"] = str(row.get("volatility_bucket") or "unknown")
    out["market_cap_bucket"] = str(row.get("market_cap_bucket") or "unknown")
    out["sector"] = str(row.get("sector") or "Unknown")
    return out


def _date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except Exception:
        return None


def _max_drawdown(navs: list[float]) -> float:
    if not navs:
        return 0.0
    peak = navs[0]
    max_dd = 0.0
    for nav in navs:
        peak = max(peak, nav)
        if peak > 0:
            max_dd = min(max_dd, nav / peak - 1.0)
    return round(max_dd, 6)


def _sharpe(returns: list[float]) -> float | None:
    if len(returns) < 2:
        return None
    stdev = statistics.stdev(returns)
    if stdev == 0:
        return None
    return round(statistics.mean(returns) / stdev * math.sqrt(252.0 / HOLDING_DAYS), 6)


def _turnover(previous: dict[str, float], current: dict[str, float]) -> float:
    tickers = set(previous) | set(current)
    return round(sum(abs(current.get(ticker, 0.0) - previous.get(ticker, 0.0)) for ticker in tickers), 6)


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def _float(value: Any, *, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except Exception:
        return default


def _fmt(value: Any) -> str:
    if value is None:
        return ""
    return f"{_float(value):.6f}"


def _fmt_pct(value: Any) -> str:
    if value is None:
        return ""
    return f"{_float(value) * 100:.2f}%"


if __name__ == "__main__":
    main()
