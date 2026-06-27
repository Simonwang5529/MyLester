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
    _protocol_exposure_weight,
    _protocol_stop_return,
)

OUT_REPORT = "phase12_shadow_portfolio_report.json"
OUT_SUMMARY = "phase12_shadow_portfolio_summary.md"
OUT_EQUITY = "phase12_equity_curve.csv"
OUT_MONTHLY = "phase12_monthly_returns.csv"
OUT_TRADES = "phase12_trades.csv"

HOLDING_DAYS = 3
VERSIONS = {
    "top1_only": {"topn": 1, "label": "Version A - Strict Top1 Only"},
    "top3_equal_weight": {"topn": 3, "label": "Version B - Top3 Equal Weight"},
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Phase 12 shadow portfolio replay.")
    parser.add_argument("--replay-report", default=str(_ROOT / "full_agent_replay_24m.json"))
    parser.add_argument("--out-dir", default=str(_ROOT))
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--initial-capital", type=float, default=100_000.0)
    parser.add_argument("--no-price-fetch", action="store_true")
    parser.add_argument("--min-periods", type=int, default=30)
    args = parser.parse_args()

    replay_path = Path(args.replay_report).expanduser().resolve()
    out_dir = Path(args.out_dir).expanduser().resolve()
    replay = load_json(replay_path)
    price_provider = None if args.no_price_fetch else PriceService(history_timeout_seconds=12.0)
    rows = build_phase9_replay_rows(replay, price_provider=price_provider, benchmark=args.benchmark)
    report = write_phase12_shadow_portfolio_outputs(
        rows,
        out_dir=out_dir,
        initial_capital=args.initial_capital,
        min_periods=args.min_periods,
    )
    report["source"] = {
        "source_replay_report": str(replay_path),
        "benchmark": args.benchmark,
        "price_fetch": not args.no_price_fetch,
        "broker_connected": False,
        "auto_ordering_enabled": False,
        "discovery_parameters_modified": False,
        "momentum_rs_flow_scoring_modified": False,
    }
    (out_dir / OUT_REPORT).write_text(json.dumps(report, indent=2))
    (out_dir / OUT_SUMMARY).write_text(_summary_markdown(report))
    print(f"Wrote {out_dir / OUT_REPORT}")
    print(f"Wrote {out_dir / OUT_SUMMARY}")


def build_phase12_shadow_portfolio_replay(
    rows: list[dict[str, Any]],
    *,
    initial_capital: float = 100_000.0,
    min_periods: int = 30,
) -> dict[str, Any]:
    integrated = _integrated_actionable_rows(rows)
    versions = {
        version_name: _run_version(
            integrated,
            version_name=version_name,
            topn=int(config["topn"]),
            initial_capital=initial_capital,
        )
        for version_name, config in VERSIONS.items()
    }
    final_verdict = _final_verdict(versions, min_periods=min_periods)
    return {
        "generated_from": "phase12_shadow_portfolio_replay",
        "objective": "Replay portfolio equity curves using frozen Phase 11 short-horizon protocol rules.",
        "input_row_count": len(rows),
        "actionable_row_count": len(integrated),
        "holding_period_days": HOLDING_DAYS,
        "versions": versions,
        "guardrails": {
            "discovery_frozen": True,
            "flow_recovery_momentum_rs_frozen": True,
            "momentum_rs_flow_scoring_modified": False,
            "risk_protocol": "risky_bucket_followthrough_protocol",
            "large_or_pyramid_enabled": False,
            "tier_1_or_tier_0_reenabled": False,
            "broker_connected": False,
            "auto_ordering_enabled": False,
        },
        "final_verdict": final_verdict,
    }


def write_phase12_shadow_portfolio_outputs(
    rows: list[dict[str, Any]],
    *,
    out_dir: str | Path,
    initial_capital: float = 100_000.0,
    min_periods: int = 30,
) -> dict[str, Any]:
    output_dir = Path(out_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    report = build_phase12_shadow_portfolio_replay(
        rows,
        initial_capital=initial_capital,
        min_periods=min_periods,
    )
    (output_dir / OUT_REPORT).write_text(json.dumps(report, indent=2))
    (output_dir / OUT_SUMMARY).write_text(_summary_markdown(report))
    _write_csv(output_dir / OUT_EQUITY, _equity_csv_rows(report))
    _write_csv(output_dir / OUT_MONTHLY, _monthly_csv_rows(report))
    _write_csv(output_dir / OUT_TRADES, _trade_csv_rows(report))
    return report


def _integrated_actionable_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized = []
    for row in rows:
        if row.get("short_horizon_state") != "ACTIONABLE_SMALL_TRADE":
            continue
        if row.get("forward_3d") is None or row.get("mae") is None:
            continue
        integrated = _integrate_protocol_fields(_normalize_row(row), shadow_protocols={})
        normalized.append(integrated)
    return normalized


def _run_version(
    rows: list[dict[str, Any]],
    *,
    version_name: str,
    topn: int,
    initial_capital: float,
) -> dict[str, Any]:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_date[str(row.get("date") or "")].append(row)
    all_dates = sorted(day for day in by_date if day)
    selected_dates = all_dates[::HOLDING_DAYS]

    nav = float(initial_capital)
    equity_curve = [{"date": all_dates[0] if all_dates else "", "nav": round(nav, 2), "daily_return": 0.0}]
    trades: list[dict[str, Any]] = []
    period_returns: list[float] = []
    previous_weights: dict[str, float] = {}
    turnover_values: list[float] = []
    gross_positive = 0.0
    gross_negative = 0.0

    for period_idx, entry_day in enumerate(selected_dates):
        exit_idx = min(period_idx * HOLDING_DAYS + HOLDING_DAYS, len(all_dates) - 1)
        exit_day = all_dates[exit_idx] if all_dates else entry_day
        ranked = _rank_candidates(by_date.get(entry_day, []))[:topn]
        if not ranked:
            continue
        slot_weight = 1.0 / topn
        current_weights: dict[str, float] = {}
        period_return = 0.0
        period_nav = nav
        for rank, row in enumerate(ranked, start=1):
            protocol_weight = _protocol_exposure_weight(row)
            capital_weight = round(slot_weight * protocol_weight, 6)
            stopped = _protocol_stop_return(row)
            trade_return = float(stopped["net_return"])
            contribution = capital_weight * trade_return
            period_return += contribution
            ticker = str(row.get("ticker") or "").upper()
            current_weights[ticker] = capital_weight
            pnl = period_nav * contribution
            if pnl >= 0:
                gross_positive += pnl
            else:
                gross_negative += abs(pnl)
            trades.append(
                {
                    "version": version_name,
                    "entry_date": entry_day,
                    "exit_date": exit_day,
                    "ticker": ticker,
                    "rank": rank,
                    "short_horizon_score": row.get("short_horizon_score"),
                    "risk_bucket": row.get("risk_bucket"),
                    "add_allowed": bool(row.get("add_allowed")),
                    "slot_weight": round(slot_weight, 6),
                    "protocol_exposure_weight": round(protocol_weight, 6),
                    "capital_weight": capital_weight,
                    "forward_3d": row.get("forward_3d"),
                    "mae": row.get("mae"),
                    "mfe": row.get("mfe"),
                    "net_return": round(trade_return, 6),
                    "stopped": bool(stopped["stop_hit"]),
                    "pnl": round(pnl, 2),
                    "holding_period_days": HOLDING_DAYS,
                    "capacity_impact_bps": row.get("capacity_impact_bps"),
                    "transaction_cost_bps": row.get("transaction_cost_bps"),
                    "entry_delay_model": row.get("entry_delay_model"),
                }
            )
        turnover_values.append(_portfolio_turnover(previous_weights, current_weights))
        previous_weights = current_weights
        nav *= 1.0 + period_return
        period_returns.append(period_return)
        equity_curve.append({
            "date": exit_day,
            "nav": round(nav, 2),
            "daily_return": round(period_return, 6),
        })

    monthly_returns = _monthly_returns(equity_curve)
    metrics = _portfolio_metrics(
        equity_curve,
        period_returns=period_returns,
        trades=trades,
        turnover_values=turnover_values,
        gross_positive=gross_positive,
        gross_negative=gross_negative,
        initial_capital=initial_capital,
    )
    return {
        "label": VERSIONS[version_name]["label"],
        "config": {
            "topn": topn,
            "selection": "highest short_horizon_score among ACTIONABLE_SMALL_TRADE",
            "weighting": "equal slot weight multiplied by Phase 11 protocol exposure weight",
            "holding_period_days": HOLDING_DAYS,
            "rebalance_cadence_days": HOLDING_DAYS,
        },
        "metrics": metrics,
        "monthly_returns": monthly_returns,
        "equity_curve": equity_curve,
        "trades": trades,
    }


def _rank_candidates(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        rows,
        key=lambda row: (
            _float(row.get("short_horizon_score")),
            -_float(row.get("final_rank"), default=999999.0),
            str(row.get("ticker") or ""),
        ),
        reverse=True,
    )


def _portfolio_metrics(
    equity_curve: list[dict[str, Any]],
    *,
    period_returns: list[float],
    trades: list[dict[str, Any]],
    turnover_values: list[float],
    gross_positive: float,
    gross_negative: float,
    initial_capital: float,
) -> dict[str, Any]:
    navs = [float(row["nav"]) for row in equity_curve]
    total_return = navs[-1] / initial_capital - 1.0 if navs else 0.0
    start = _date(equity_curve[0]["date"]) if equity_curve else None
    end = _date(equity_curve[-1]["date"]) if equity_curve else None
    years = ((end - start).days / 365.25) if start and end and end > start else 0.0
    cagr = (1 + total_return) ** (1 / years) - 1 if years > 0 and total_return > -1 else 0.0
    trade_returns = [float(trade["net_return"]) for trade in trades]
    return {
        "total_return": round(total_return, 6),
        "total_return_pct": round(total_return * 100, 4),
        "CAGR": round(cagr, 6),
        "CAGR_pct": round(cagr * 100, 4),
        "max_drawdown": _max_drawdown(navs),
        "max_drawdown_pct": round(_max_drawdown(navs) * 100, 4),
        "sharpe": _annualized_sharpe(period_returns, HOLDING_DAYS),
        "win_rate": round(sum(1 for value in trade_returns if value > 0) / len(trade_returns), 6) if trade_returns else None,
        "profit_factor": round(gross_positive / gross_negative, 6) if gross_negative > 0 else None,
        "turnover": _mean(turnover_values),
        "average_holding_period": HOLDING_DAYS if trades else None,
        "trade_count": len(trades),
        "period_count": len(period_returns),
        "positive_period_rate": round(sum(1 for value in period_returns if value > 0) / len(period_returns), 6) if period_returns else None,
    }


def _monthly_returns(equity_curve: list[dict[str, Any]]) -> dict[str, float]:
    month_nav: dict[str, float] = {}
    for row in equity_curve:
        if not row.get("date"):
            continue
        month_nav[str(row["date"])[:7]] = float(row["nav"])
    months = sorted(month_nav)
    output: dict[str, float] = {}
    for idx in range(1, len(months)):
        prev_month = months[idx - 1]
        month = months[idx]
        output[month] = round(month_nav[month] / month_nav[prev_month] - 1.0, 6)
    return output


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


def _annualized_sharpe(returns: list[float], cadence_days: int) -> float | None:
    if len(returns) < 2:
        return None
    stdev = statistics.stdev(returns)
    if stdev == 0:
        return None
    periods_per_year = 252.0 / cadence_days
    return round(statistics.mean(returns) / stdev * math.sqrt(periods_per_year), 6)


def _portfolio_turnover(previous: dict[str, float], current: dict[str, float]) -> float:
    tickers = set(previous) | set(current)
    return round(sum(abs(current.get(ticker, 0.0) - previous.get(ticker, 0.0)) for ticker in tickers), 6)


def _final_verdict(versions: dict[str, Any], *, min_periods: int) -> str:
    if any((payload["metrics"].get("period_count") or 0) < min_periods for payload in versions.values()):
        return "PHASE12_SAMPLE_LIMITED"
    profitable = [
        name
        for name, payload in versions.items()
        if (payload["metrics"].get("total_return") or 0.0) > 0
        and (payload["metrics"].get("max_drawdown") or -1.0) > -0.35
    ]
    if len(profitable) == len(versions):
        return "PHASE12_SHADOW_PORTFOLIO_PASS"
    if profitable:
        return "PHASE12_SHADOW_PORTFOLIO_PARTIAL"
    return "PHASE12_SHADOW_PORTFOLIO_FAIL"


def _summary_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase 12 Shadow Portfolio Replay",
        "",
        f"Final verdict: `{report['final_verdict']}`",
        f"Actionable rows: `{report['actionable_row_count']}`",
        f"Holding period: `{report['holding_period_days']} trading days`",
        "",
        "| Version | Total Return | CAGR | Max DD | Sharpe | Win Rate | Profit Factor | Turnover | Avg Hold | Trades |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, payload in report["versions"].items():
        metrics = payload["metrics"]
        lines.append(
            f"| {name} | {_fmt_pct(metrics.get('total_return'))} | {_fmt_pct(metrics.get('CAGR'))} | "
            f"{_fmt_pct(metrics.get('max_drawdown'))} | {_fmt(metrics.get('sharpe'))} | "
            f"{_fmt_pct(metrics.get('win_rate'))} | {_fmt(metrics.get('profit_factor'))} | "
            f"{_fmt(metrics.get('turnover'))} | {_fmt(metrics.get('average_holding_period'))} | "
            f"{metrics.get('trade_count')} |"
        )
    lines.extend([
        "",
        "Discovery, Flow, Recovery, Momentum, and RS are frozen. This replay changes no scoring parameters and connects no broker.",
    ])
    return "\n".join(lines)


def _equity_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for version, payload in report["versions"].items():
        for row in payload["equity_curve"]:
            rows.append({"version": version, **row})
    return rows


def _monthly_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    months = sorted({month for payload in report["versions"].values() for month in payload["monthly_returns"]})
    rows = []
    for month in months:
        row = {"month": month}
        for version, payload in report["versions"].items():
            row[version] = payload["monthly_returns"].get(month)
        rows.append(row)
    return rows


def _trade_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(trade) for payload in report["versions"].values() for trade in payload["trades"]]


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("")
        return
    fieldnames = sorted({key for row in rows for key in row})
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(row)
    normalized["ticker"] = str(row.get("ticker") or "").upper()
    normalized["date"] = str(row.get("date") or row.get("as_of") or "")
    normalized["market_cap_bucket"] = str(row.get("market_cap_bucket") or "unknown")
    normalized["sector"] = str(row.get("sector") or "Unknown")
    return normalized


def _date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except Exception:
        return None


def _float(value: Any, *, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except Exception:
        return default


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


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
