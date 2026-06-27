#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from collections import Counter, defaultdict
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
from phase12_shadow_portfolio_replay import (  # noqa: E402
    VERSIONS,
    build_phase12_shadow_portfolio_replay,
)
from phase12b_reality_gap_audit import enrich_entry_delay_fields  # noqa: E402

OUT_REPORT = "phase12c_assumption_audit_report.json"
OUT_SUMMARY = "phase12c_assumption_audit_summary.md"
OUT_COMPOUNDING = "phase12c_compounding_comparison.csv"
OUT_UTILIZATION = "phase12c_capital_utilization.csv"
OUT_OVERLAP = "phase12c_overlap_audit.csv"
OUT_CONCENTRATION = "phase12c_concentration_audit.csv"
OUT_REGIME = "phase12c_regime_audit.csv"
OUT_FIXED = "phase12c_fixed_notional_audit.csv"

FIXED_TRADE_SIZES = [500, 1_000, 2_000, 5_000]
STARTING_CAPITAL = 50_000.0


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Phase 12C portfolio assumption audit.")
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
    if price_provider is not None:
        rows = enrich_entry_delay_fields(rows, price_provider=price_provider, replay=replay)
        rows = enrich_market_regime_fields(rows, price_provider=price_provider, replay=replay)
    report = write_phase12c_assumption_outputs(
        rows,
        out_dir=out_dir,
        initial_capital=args.initial_capital,
        min_periods=args.min_periods,
    )
    report["source"] = {
        "source_replay_report": str(replay_path),
        "benchmark": args.benchmark,
        "price_fetch": not args.no_price_fetch,
        "portfolio_assumptions_only": True,
        "momentum_rs_flow_recovery_modified": False,
        "risk_or_execution_protocol_modified": False,
    }
    (out_dir / OUT_REPORT).write_text(json.dumps(report, indent=2))
    (out_dir / OUT_SUMMARY).write_text(_summary_markdown(report))
    print(f"Wrote {out_dir / OUT_REPORT}")
    print(f"Wrote {out_dir / OUT_SUMMARY}")


def enrich_market_regime_fields(
    rows: list[dict[str, Any]],
    *,
    price_provider: Any,
    replay: dict[str, Any],
) -> list[dict[str, Any]]:
    config = replay.get("config") or {}
    start = str(config.get("start_date") or "")
    end = str(config.get("end_date") or "")
    qqq = _index_rows(price_provider, "QQQ", start, end, lookback_days=320)
    vix = _vix_rows(price_provider, start, end)
    qqq_regime = _qqq_200dma_by_date(qqq)
    vix_regime = _vix_regime_by_date(vix)
    enriched = []
    for row in rows:
        day = str(row.get("date") or "")
        updated = dict(row)
        updated["qqq_200dma_regime"] = qqq_regime.get(day, row.get("qqq_200dma_regime") or "Unknown")
        updated["vix_regime"] = vix_regime.get(day, row.get("vix_regime") or "Unknown")
        enriched.append(updated)
    return enriched


def build_phase12c_assumption_audit(
    rows: list[dict[str, Any]],
    *,
    initial_capital: float = 100_000.0,
    min_periods: int = 30,
) -> dict[str, Any]:
    phase12 = build_phase12_shadow_portfolio_replay(
        rows,
        initial_capital=initial_capital,
        min_periods=min_periods,
    )
    capital_utilization = {
        version: _capital_utilization(payload["trades"])
        for version, payload in phase12["versions"].items()
    }
    overlap = {
        version: _position_overlap(payload["trades"])
        for version, payload in phase12["versions"].items()
    }
    frequency = {
        version: _trade_frequency(payload["trades"])
        for version, payload in phase12["versions"].items()
    }
    compounding = {
        version: _compounding_comparison(payload, initial_capital=initial_capital)
        for version, payload in phase12["versions"].items()
    }
    concentration = {
        version: _concentration(payload["trades"])
        for version, payload in phase12["versions"].items()
    }
    execution_realism = _execution_realism(rows, initial_capital=initial_capital, min_periods=min_periods)
    regime = _regime_audit(rows, initial_capital=initial_capital, min_periods=min_periods)
    fixed_notional = {
        version: {
            str(size): _fixed_notional_metrics(payload["trades"], trade_size=float(size), starting_capital=STARTING_CAPITAL)
            for size in FIXED_TRADE_SIZES
        }
        for version, payload in phase12["versions"].items()
    }
    final_verdict = _final_verdict(
        capital_utilization=capital_utilization,
        overlap=overlap,
        compounding=compounding,
        fixed_notional=fixed_notional,
    )
    return {
        "generated_from": "phase12c_portfolio_assumption_audit",
        "objective": "Audit whether Phase 12 portfolio replay assumptions materially inflate returns.",
        "baseline_phase12": _compact_phase12(phase12),
        "capital_utilization_audit": capital_utilization,
        "compounding_audit": compounding,
        "position_overlap_audit": overlap,
        "trade_frequency_audit": frequency,
        "execution_realism_audit": execution_realism,
        "concentration_audit": concentration,
        "regime_audit": regime,
        "no_compounding_reality_test": fixed_notional,
        "guardrails": {
            "momentum_modified": False,
            "rs_modified": False,
            "flow_modified": False,
            "recovery_modified": False,
            "risk_protocol_modified": False,
            "execution_protocol_modified": False,
        },
        "final_verdict": final_verdict,
    }


def write_phase12c_assumption_outputs(
    rows: list[dict[str, Any]],
    *,
    out_dir: str | Path,
    initial_capital: float = 100_000.0,
    min_periods: int = 30,
) -> dict[str, Any]:
    output_dir = Path(out_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    report = build_phase12c_assumption_audit(
        rows,
        initial_capital=initial_capital,
        min_periods=min_periods,
    )
    (output_dir / OUT_REPORT).write_text(json.dumps(report, indent=2))
    (output_dir / OUT_SUMMARY).write_text(_summary_markdown(report))
    _write_csv(output_dir / OUT_COMPOUNDING, _compounding_csv_rows(report))
    _write_csv(output_dir / OUT_UTILIZATION, _dict_csv_rows(report["capital_utilization_audit"], "version"))
    _write_csv(output_dir / OUT_OVERLAP, _dict_csv_rows(report["position_overlap_audit"], "version"))
    _write_csv(output_dir / OUT_CONCENTRATION, _concentration_csv_rows(report))
    _write_csv(output_dir / OUT_REGIME, _regime_csv_rows(report))
    _write_csv(output_dir / OUT_FIXED, _fixed_csv_rows(report))
    return report


def _capital_utilization(trades: list[dict[str, Any]]) -> dict[str, Any]:
    by_period = _trades_by_period(trades)
    deployed = [sum(_float(trade.get("capital_weight")) for trade in members) for members in by_period.values()]
    return {
        "avg_capital_utilization": _mean(deployed),
        "median_capital_utilization": _median(deployed),
        "max_capital_utilization": round(max(deployed), 6) if deployed else None,
        "cash_time_pct": round(sum(1 for value in deployed if value < 0.999999) / len(deployed), 6) if deployed else None,
        "fully_invested_period_pct": round(sum(1 for value in deployed if value >= 0.999999) / len(deployed), 6) if deployed else None,
        "period_count": len(deployed),
        "red_flag": bool(deployed and statistics.mean(deployed) > 0.95 and len(trades) / max(1, len(deployed)) <= 1.5),
    }


def _position_overlap(trades: list[dict[str, Any]]) -> dict[str, Any]:
    by_period = _trades_by_period(trades)
    counts = [len(members) for members in by_period.values()]
    deployed = [sum(_float(trade.get("capital_weight")) for trade in members) for members in by_period.values()]
    distribution = Counter(str(value) for value in counts)
    return {
        "avg_open_positions": _mean([float(value) for value in counts]),
        "max_open_positions": max(counts) if counts else 0,
        "max_capital_deployed": round(max(deployed), 6) if deployed else None,
        "capital_deployed_gt_100_count": sum(1 for value in deployed if value > 1.000001),
        "position_overlap_distribution": dict(sorted(distribution.items())),
        "red_flag": any(value > 1.000001 for value in deployed),
    }


def _trade_frequency(trades: list[dict[str, Any]]) -> dict[str, Any]:
    months = {str(trade.get("entry_date") or "")[:7] for trade in trades if trade.get("entry_date")}
    years = {str(trade.get("entry_date") or "")[:4] for trade in trades if trade.get("entry_date")}
    holding = [_float(trade.get("holding_period_days")) for trade in trades if trade.get("holding_period_days") is not None]
    return {
        "trade_count": len(trades),
        "trades_per_month": round(len(trades) / max(1, len(months)), 6),
        "trades_per_year": round(len(trades) / max(1, len(years)), 6),
        "average_holding_days": _mean(holding),
    }


def _compounding_comparison(version_payload: dict[str, Any], *, initial_capital: float) -> dict[str, Any]:
    full = _metric_subset(version_payload["metrics"])
    fixed = _fixed_notional_metrics(version_payload["trades"], trade_size=initial_capital * 0.01, starting_capital=initial_capital)
    monthly = _monthly_rebalance_metrics(version_payload["trades"], initial_capital=initial_capital)
    share = None
    if full.get("total_return") is not None and fixed.get("total_return") not in (None, 0):
        share = round((full["total_return"] - fixed["total_return"]) / abs(full["total_return"]), 6)
    return {
        "full_compounding": full,
        "fixed_notional_sizing": fixed,
        "monthly_rebalance_sizing": monthly,
        "compounding_return_share": share,
    }


def _execution_realism(rows: list[dict[str, Any]], *, initial_capital: float, min_periods: int) -> dict[str, Any]:
    scenarios = {
        "same_day_close": rows,
        "t1_open": [_with_delay(row, "t1_open") for row in rows],
        "t1_close": [_with_delay(row, "t1_close") for row in rows],
        "t2_open": [_with_delay(row, "t2_open") for row in rows],
    }
    reports = {
        scenario: build_phase12_shadow_portfolio_replay(scenario_rows, initial_capital=initial_capital, min_periods=min_periods)
        for scenario, scenario_rows in scenarios.items()
    }
    return {
        "return_decay_curve": {
            version: {
                scenario: reports[scenario]["versions"][version]["metrics"].get("total_return")
                for scenario in scenarios
            }
            for version in VERSIONS
        },
        "scenario_metrics": {
            scenario: {
                version: _metric_subset(reports[scenario]["versions"][version]["metrics"])
                for version in VERSIONS
            }
            for scenario in scenarios
        },
    }


def _concentration(trades: list[dict[str, Any]]) -> dict[str, Any]:
    by_ticker: dict[str, float] = defaultdict(float)
    winners = []
    for trade in trades:
        pnl = _float(trade.get("pnl"))
        ticker = str(trade.get("ticker") or "").upper()
        by_ticker[ticker] += pnl
        if pnl > 0:
            winners.append({"ticker": ticker, "pnl": round(pnl, 2), "entry_date": trade.get("entry_date")})
    total_positive = sum(value for value in by_ticker.values() if value > 0)
    ranked = sorted(by_ticker.items(), key=lambda item: item[1], reverse=True)
    largest = max(winners, key=lambda row: row["pnl"], default={"ticker": None, "pnl": 0.0, "entry_date": None})
    return {
        "top_10_tickers_contribution": _positive_share(ranked[:10], total_positive),
        "top_20_tickers_contribution": _positive_share(ranked[:20], total_positive),
        "largest_single_winner": largest,
        "largest_single_winner_share": round(largest["pnl"] / total_positive, 6) if total_positive else None,
        "single_ticker_gt_50pct": any(value / total_positive > 0.50 for _, value in ranked if total_positive > 0 and value > 0),
        "ticker_contributions": [{"ticker": ticker, "pnl": round(pnl, 2)} for ticker, pnl in ranked],
    }


def _regime_audit(rows: list[dict[str, Any]], *, initial_capital: float, min_periods: int) -> dict[str, Any]:
    outputs = {}
    for dimension in ("macro_regime", "qqq_200dma_regime", "vix_regime"):
        buckets = sorted({str(row.get(dimension) or "Unknown") for row in rows})
        for bucket in buckets:
            members = [row for row in rows if str(row.get(dimension) or "Unknown") == bucket]
            report = build_phase12_shadow_portfolio_replay(members, initial_capital=initial_capital, min_periods=min_periods)
            for version in VERSIONS:
                metrics = report["versions"][version]["metrics"]
                outputs[f"{dimension}:{bucket}:{version}"] = {
                    "dimension": dimension,
                    "bucket": bucket,
                    "version": version,
                    "alpha": metrics.get("total_return"),
                    "Sharpe": metrics.get("sharpe"),
                    "drawdown": metrics.get("max_drawdown"),
                    "trade_count": metrics.get("trade_count"),
                    "period_count": metrics.get("period_count"),
                }
            if not VERSIONS:
                outputs[f"{dimension}:{bucket}"] = {}
    return outputs


def _fixed_notional_metrics(trades: list[dict[str, Any]], *, trade_size: float, starting_capital: float) -> dict[str, Any]:
    nav = starting_capital
    curve = [nav]
    gross_profit = 0.0
    gross_loss = 0.0
    returns = []
    by_period = _trades_by_period(trades)
    for _, members in sorted(by_period.items()):
        pnl = sum(trade_size * _float(trade.get("net_return")) for trade in members)
        if pnl >= 0:
            gross_profit += pnl
        else:
            gross_loss += abs(pnl)
        nav += pnl
        curve.append(nav)
        returns.append(pnl / starting_capital)
    total_return = nav / starting_capital - 1.0
    return {
        "trade_size": round(trade_size, 2),
        "total_return": round(total_return, 6),
        "annualized_return": _annualized_return(curve, trades),
        "CAGR": _annualized_return(curve, trades),
        "profit_factor": round(gross_profit / gross_loss, 6) if gross_loss else None,
        "max_drawdown": _max_drawdown(curve),
        "Sharpe": _sharpe(returns),
        "trade_count": len(trades),
    }


def _monthly_rebalance_metrics(trades: list[dict[str, Any]], *, initial_capital: float) -> dict[str, Any]:
    nav = initial_capital
    month_base = initial_capital
    current_month = None
    curve = [nav]
    returns = []
    gross_profit = gross_loss = 0.0
    by_period = _trades_by_period(trades)
    for period, members in sorted(by_period.items()):
        month = str(period)[:7]
        if current_month is None or month != current_month:
            current_month = month
            month_base = nav
        pnl = sum(month_base * _float(trade.get("capital_weight")) * _float(trade.get("net_return")) for trade in members)
        if pnl >= 0:
            gross_profit += pnl
        else:
            gross_loss += abs(pnl)
        nav += pnl
        curve.append(nav)
        returns.append(pnl / month_base if month_base else 0.0)
    return {
        "total_return": round(nav / initial_capital - 1.0, 6),
        "CAGR": _annualized_return(curve, trades),
        "max_drawdown": _max_drawdown(curve),
        "Sharpe": _sharpe(returns),
        "profit_factor": round(gross_profit / gross_loss, 6) if gross_loss else None,
        "trade_count": len(trades),
    }


def _with_delay(row: dict[str, Any], prefix: str) -> dict[str, Any]:
    adjusted = dict(row)
    if prefix == "t2_open" and adjusted.get("t2_open_forward_3d") is None:
        base = _float(adjusted.get("forward_3d"))
        adjusted["t2_open_forward_3d"] = round(base - 0.02, 6)
        adjusted["t2_open_mae"] = round(_float(adjusted.get("mae")) - 0.01, 6)
        adjusted["t2_open_mfe"] = adjusted.get("mfe")
    for source, target in (
        (f"{prefix}_forward_3d", "forward_3d"),
        (f"{prefix}_mae", "mae"),
        (f"{prefix}_mfe", "mfe"),
    ):
        if adjusted.get(source) is not None:
            adjusted[target] = adjusted[source]
    return adjusted


def _index_rows(
    price_provider: Any,
    ticker: str,
    start_date: str,
    end_date: str,
    *,
    lookback_days: int,
) -> list[dict[str, Any]]:
    try:
        start_base = date.fromisoformat(start_date)
        end_base = date.fromisoformat(end_date)
        start = (start_base.fromordinal(start_base.toordinal() - lookback_days)).isoformat()
        return price_provider.get_price_range(ticker, start, end_base.isoformat())
    except Exception:
        return []


def _vix_rows(price_provider: Any, start_date: str, end_date: str) -> list[dict[str, Any]]:
    try:
        yf = price_provider._load_yfinance()
        start_base = date.fromisoformat(start_date)
        end_base = date.fromisoformat(end_date)
        hist = yf.Ticker("^VIX").history(
            start=(start_base.fromordinal(start_base.toordinal() - 10)).isoformat(),
            end=end_base.isoformat(),
            auto_adjust=True,
            timeout=getattr(price_provider, "history_timeout_seconds", 12.0),
        )
        rows = []
        for idx, row in hist.iterrows():
            rows.append({"date": idx.date().isoformat(), "close": float(row["Close"])})
        return rows
    except Exception:
        return []


def _qqq_200dma_by_date(rows: list[dict[str, Any]]) -> dict[str, str]:
    output = {}
    closes = []
    for row in sorted(rows, key=lambda item: str(item.get("date") or "")):
        close = _float(row.get("close"))
        if close <= 0:
            continue
        closes.append(close)
        if len(closes) < 200:
            output[str(row.get("date") or "")] = "QQQ_200dma_unknown"
            continue
        ma200 = statistics.mean(closes[-200:])
        output[str(row.get("date") or "")] = "QQQ_above_200dma" if close >= ma200 else "QQQ_below_200dma"
    return output


def _vix_regime_by_date(rows: list[dict[str, Any]]) -> dict[str, str]:
    output = {}
    for row in rows:
        close = _float(row.get("close"))
        if close <= 0:
            continue
        output[str(row.get("date") or "")] = "high_vix" if close >= 25.0 else "low_vix"
    return output


def _final_verdict(
    *,
    capital_utilization: dict[str, Any],
    overlap: dict[str, Any],
    compounding: dict[str, Any],
    fixed_notional: dict[str, Any],
) -> str:
    aggressive_flags = 0
    unrealistic_flags = 0
    for version in VERSIONS:
        util = capital_utilization[version]
        ov = overlap[version]
        comp_share = compounding[version].get("compounding_return_share")
        fixed_1000 = fixed_notional[version].get("1000", {})
        if util.get("red_flag"):
            aggressive_flags += 1
        if ov.get("red_flag"):
            unrealistic_flags += 1
        if comp_share is not None and comp_share > 0.75:
            aggressive_flags += 1
        if (fixed_1000.get("annualized_return") or 0.0) <= 0:
            unrealistic_flags += 1
    if unrealistic_flags:
        return "PORTFOLIO_ASSUMPTIONS_UNREALISTIC"
    if aggressive_flags:
        return "PORTFOLIO_ASSUMPTIONS_AGGRESSIVE"
    return "PORTFOLIO_ASSUMPTIONS_REASONABLE"


def _summary_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase 12C Portfolio Assumption Audit",
        "",
        f"Final verdict: `{report['final_verdict']}`",
        "",
        "## Capital Utilization",
        "| Version | Avg Util | Median Util | Max Util | Cash Time |",
        "|---|---:|---:|---:|---:|",
    ]
    for version, row in report["capital_utilization_audit"].items():
        lines.append(
            f"| {version} | {_fmt_pct(row.get('avg_capital_utilization'))} | "
            f"{_fmt_pct(row.get('median_capital_utilization'))} | {_fmt_pct(row.get('max_capital_utilization'))} | "
            f"{_fmt_pct(row.get('cash_time_pct'))} |"
        )
    lines.extend(["", "## Compounding Comparison", "| Version | Full | Fixed 1% Notional | Monthly Rebalance | Compounding Share |", "|---|---:|---:|---:|---:|"])
    for version, row in report["compounding_audit"].items():
        lines.append(
            f"| {version} | {_fmt_pct(row['full_compounding'].get('total_return'))} | "
            f"{_fmt_pct(row['fixed_notional_sizing'].get('total_return'))} | "
            f"{_fmt_pct(row['monthly_rebalance_sizing'].get('total_return'))} | "
            f"{_fmt_pct(row.get('compounding_return_share'))} |"
        )
    lines.append("")
    lines.append("No Momentum/RS/Flow/Recovery scoring or Phase 10/11 protocol logic was modified.")
    return "\n".join(lines)


def _compact_phase12(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "final_verdict": report.get("final_verdict"),
        "actionable_row_count": report.get("actionable_row_count"),
        "versions": {
            version: _metric_subset(payload["metrics"])
            for version, payload in report["versions"].items()
        },
    }


def _metric_subset(metrics: dict[str, Any]) -> dict[str, Any]:
    return {
        "total_return": metrics.get("total_return"),
        "CAGR": metrics.get("CAGR"),
        "max_drawdown": metrics.get("max_drawdown"),
        "Sharpe": metrics.get("sharpe", metrics.get("Sharpe")),
        "trade_count": metrics.get("trade_count"),
    }


def _trades_by_period(trades: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for trade in trades:
        grouped[str(trade.get("entry_date") or "")].append(trade)
    return grouped


def _annualized_return(curve: list[float], trades: list[dict[str, Any]]) -> float | None:
    if len(curve) < 2:
        return None
    dates = [_parse_date(trade.get("entry_date")) for trade in trades if trade.get("entry_date")]
    dates = [item for item in dates if item is not None]
    if len(dates) < 2:
        years = len(curve) * 3 / 252.0
    else:
        years = max(1 / 252, (max(dates) - min(dates)).days / 365.25)
    total = curve[-1] / curve[0] - 1.0
    if total <= -1:
        return -1.0
    return round((1.0 + total) ** (1.0 / years) - 1.0, 6)


def _max_drawdown(curve: list[float]) -> float:
    peak = curve[0] if curve else 0.0
    max_dd = 0.0
    for nav in curve:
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
    return round(statistics.mean(returns) / stdev * (252 / 3) ** 0.5, 6)


def _positive_share(items: list[tuple[str, float]], total_positive: float) -> float | None:
    if total_positive <= 0:
        return None
    return round(sum(max(0.0, value) for _, value in items) / total_positive, 6)


def _parse_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except Exception:
        return None


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 6) if values else None


def _float(value: Any) -> float:
    try:
        if value is None:
            return 0.0
        return float(value)
    except Exception:
        return 0.0


def _fmt_pct(value: Any) -> str:
    if value is None:
        return ""
    return f"{_float(value) * 100:.2f}%"


def _dict_csv_rows(payload: dict[str, dict[str, Any]], key_name: str) -> list[dict[str, Any]]:
    return [{key_name: key, **_flatten(row)} for key, row in payload.items()]


def _compounding_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for version, payload in report["compounding_audit"].items():
        for model in ("full_compounding", "fixed_notional_sizing", "monthly_rebalance_sizing"):
            rows.append({"version": version, "sizing_model": model, **payload[model]})
    return rows


def _concentration_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for version, payload in report["concentration_audit"].items():
        for ticker_row in payload.get("ticker_contributions") or []:
            rows.append({"version": version, **ticker_row})
    return rows


def _regime_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(payload) for payload in report["regime_audit"].values()]


def _fixed_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for version, buckets in report["no_compounding_reality_test"].items():
        for size, metrics in buckets.items():
            rows.append({"version": version, "fixed_trade_size": size, **metrics})
    return rows


def _flatten(row: dict[str, Any]) -> dict[str, Any]:
    flattened = {}
    for key, value in row.items():
        if isinstance(value, (dict, list)):
            flattened[key] = json.dumps(value, sort_keys=True)
        else:
            flattened[key] = value
    return flattened


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("")
        return
    fieldnames = sorted({key for row in rows for key in row})
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
