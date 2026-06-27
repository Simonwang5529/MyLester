#!/usr/bin/env python3
"""Phase 12F — Equal-weight vs rank-weighted sizing comparison (12E style).

Reads an existing Phase 12E trade ledger (same signals, same protocol fields,
base 2% per name) and replays NAV under different intra-cluster weight schemes
with identical total exposure per period. This isolates the fine-rank sizing
question: does distributing the same capital by rank position beat equal
weight inside the eligible Top3 cluster?

Report-only. No production scoring or sizing changes.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]

OUT_REPORT = "phase12f_equal_vs_rank_weight_report.json"
OUT_SUMMARY = "phase12f_equal_vs_rank_weight_summary.md"

HOLDING_DAYS = 3
BASE_PCT = 0.02

# Intra-cluster weight schemes, normalized over the names present each period
# and scaled so total exposure equals n x BASE_PCT (identical to equal weight).
WEIGHT_SCHEMES: dict[str, list[float]] = {
    "equal_weight_v1": [1.0, 1.0, 1.0],
    "rank_50_30_20": [0.50, 0.30, 0.20],
    "nextgen_lane_44_32_24": [0.44, 0.32, 0.24],
    "legacy_lane_62_24_14": [0.62, 0.24, 0.14],
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Equal vs rank-weight 12E-style comparison.")
    parser.add_argument(
        "--ledger-report",
        default=str(_ROOT / "runtime" / "full_backtest_core48_pit_20260610" / "phase12e_percent_sizing_report.json"),
    )
    parser.add_argument("--ledger-model", default="top3_2pct")
    parser.add_argument("--base-pct", type=float, default=BASE_PCT)
    parser.add_argument("--out-dir", default=str(_ROOT / "runtime" / "full_backtest_core48_pit_20260610" / "equal_vs_rank_weight"))
    parser.add_argument("--initial-capital", type=float, default=50_000.0)
    args = parser.parse_args()

    with Path(args.ledger_report).expanduser().open() as fh:
        source = json.load(fh)
    rows = (source.get("trade_ledgers") or {}).get(args.ledger_model) or []
    report = build_equal_vs_rank_weight_report(
        rows,
        initial_capital=args.initial_capital,
        source_path=str(args.ledger_report),
        ledger_model=args.ledger_model,
        base_pct=args.base_pct,
    )
    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / OUT_REPORT).write_text(json.dumps(report, indent=2))
    (out_dir / OUT_SUMMARY).write_text(_summary_markdown(report))
    print(f"Wrote {out_dir / OUT_REPORT}")
    print(f"Wrote {out_dir / OUT_SUMMARY}")


def build_equal_vs_rank_weight_report(
    rows: list[dict[str, Any]],
    *,
    initial_capital: float = 50_000.0,
    source_path: str = "",
    ledger_model: str = "top3_2pct",
    base_pct: float = BASE_PCT,
) -> dict[str, Any]:
    periods = _periods_from_ledger(rows)
    comparison = {
        name: _run_weight_scheme(
            periods,
            scheme=weights,
            initial_capital=initial_capital,
            base_pct=base_pct,
        )
        for name, weights in WEIGHT_SCHEMES.items()
    }
    equal = comparison["equal_weight_v1"]["metrics"]
    deltas = {
        name: {
            "total_return_delta_vs_equal": round(
                payload["metrics"]["total_return"] - equal["total_return"], 6
            ),
            "sharpe_delta_vs_equal": _delta(payload["metrics"]["Sharpe"], equal["Sharpe"]),
            "max_drawdown_delta_vs_equal": round(
                payload["metrics"]["max_drawdown"] - equal["max_drawdown"], 6
            ),
        }
        for name, payload in comparison.items()
        if name != "equal_weight_v1"
    }
    return {
        "generated_from": "phase12f_equal_vs_rank_weight_replay",
        "objective": (
            "Quantify equal-weight vs rank-weighted intra-cluster sizing on the "
            "same signals with identical total exposure per period."
        ),
        "source": {
            "ledger_report": source_path,
            "ledger_model": ledger_model,
            "base_pct": base_pct,
            "holding_days": HOLDING_DAYS,
            "initial_capital": initial_capital,
        },
        "period_count": len(periods),
        "trade_count": sum(len(period) for period in periods),
        "weight_scheme_comparison": {
            name: payload["metrics"] for name, payload in comparison.items()
        },
        "rank_contribution": {
            name: payload["rank_contribution"] for name, payload in comparison.items()
        },
        "deltas_vs_equal_weight": deltas,
        "guardrails": {
            "report_only": True,
            "signals_modified": False,
            "protocol_modified": False,
            "total_exposure_matched_across_schemes": True,
        },
    }


def _periods_from_ledger(rows: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        day = str(row.get("entry_date") or "")
        if day:
            by_date[day].append(row)
    periods = []
    for day in sorted(by_date):
        period = sorted(by_date[day], key=lambda row: int(row.get("rank") or 99))
        periods.append(period)
    return periods


def _row_exposure_factor(row: dict[str, Any], *, base_pct: float = BASE_PCT) -> float:
    """Tranche/add structure relative to base sizing (protocol kept frozen)."""
    base = _float(row.get("base_position_pct"), default=base_pct) or base_pct
    effective = _float(row.get("effective_position_pct"))
    if effective is None or base <= 0:
        return 1.0
    return effective / base


def _scheme_position_pcts(scheme: list[float], n: int, *, base_pct: float = BASE_PCT) -> list[float]:
    """Per-rank position pct, normalized so total equals n x base_pct."""
    weights = scheme[:n]
    total = sum(weights)
    if total <= 0 or n <= 0:
        return [0.0] * n
    return [w / total * n * base_pct for w in weights]


def _run_weight_scheme(
    periods: list[list[dict[str, Any]]],
    *,
    scheme: list[float],
    initial_capital: float,
    base_pct: float = BASE_PCT,
) -> dict[str, Any]:
    nav = float(initial_capital)
    navs = [nav]
    period_returns: list[float] = []
    gross_profit = 0.0
    gross_loss = 0.0
    rank_pnl: dict[int, float] = defaultdict(float)
    rank_counts: dict[int, int] = defaultdict(int)
    start_day: str | None = None
    end_day: str | None = None

    for period in periods:
        n = len(period)
        pcts = _scheme_position_pcts(scheme, n, base_pct=base_pct)
        entry_nav = nav
        period_return = 0.0
        for idx, row in enumerate(period):
            net_return = _float(row.get("net_return"))
            if net_return is None:
                continue
            position_pct = pcts[idx] * _row_exposure_factor(row, base_pct=base_pct)
            contribution = position_pct * net_return
            period_return += contribution
            pnl = entry_nav * contribution
            rank = int(row.get("rank") or idx + 1)
            rank_pnl[rank] += pnl
            rank_counts[rank] += 1
            if pnl >= 0:
                gross_profit += pnl
            else:
                gross_loss += abs(pnl)
        day = str(period[0].get("entry_date") or "")
        start_day = start_day or day
        end_day = day or end_day
        nav *= 1.0 + period_return
        navs.append(nav)
        period_returns.append(period_return)

    total_return = nav / initial_capital - 1.0
    years = _years(start_day, end_day, period_count=len(period_returns))
    cagr = (
        (1.0 + total_return) ** (1.0 / years) - 1.0
        if years > 0 and total_return > -1.0
        else -1.0
    )
    return {
        "metrics": {
            "total_return": round(total_return, 6),
            "CAGR": round(cagr, 6),
            "Sharpe": _sharpe(period_returns),
            "max_drawdown": _max_drawdown(navs),
            "profit_factor": round(gross_profit / gross_loss, 6) if gross_loss else None,
            "period_count": len(period_returns),
            "final_nav": round(nav, 2),
        },
        "rank_contribution": {
            f"rank{rank}": {
                "trade_count": rank_counts[rank],
                "total_pnl": round(rank_pnl[rank], 2),
            }
            for rank in sorted(rank_counts)
        },
    }


def _years(start_day: str | None, end_day: str | None, *, period_count: int) -> float:
    start = _date(start_day)
    end = _date(end_day)
    if start and end and end > start:
        return (end - start).days / 365.25
    return max(1 / 252, period_count * HOLDING_DAYS / 252.0)


def _date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _sharpe(returns: list[float]) -> float | None:
    if len(returns) < 2:
        return None
    stdev = statistics.stdev(returns)
    if stdev == 0:
        return None
    return round(statistics.mean(returns) / stdev * math.sqrt(252.0 / HOLDING_DAYS), 6)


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


def _delta(left: float | None, right: float | None) -> float | None:
    if left is None or right is None:
        return None
    return round(left - right, 6)


def _float(value: Any, default: float | None = None) -> float | None:
    if value is None:
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if math.isnan(number) or math.isinf(number):
        return default
    return number


def _summary_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase 12F — Equal Weight vs Rank Weight (12E style)",
        "",
        f"- Source ledger: `{report['source']['ledger_report']}`",
        f"- Periods: `{report['period_count']}`, trades: `{report['trade_count']}`",
        "- Total exposure per period is identical across schemes; only the",
        "  intra-cluster distribution changes.",
        "",
        "| Scheme | Total Return | CAGR | Sharpe | Max DD | Profit Factor |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name, metrics in report["weight_scheme_comparison"].items():
        lines.append(
            f"| {name} | {metrics['total_return']:.2%} | {metrics['CAGR']:.2%} "
            f"| {metrics['Sharpe']} | {metrics['max_drawdown']:.2%} "
            f"| {metrics['profit_factor']} |"
        )
    lines += ["", "## Delta vs equal weight", ""]
    for name, delta in report["deltas_vs_equal_weight"].items():
        lines.append(
            f"- {name}: return {delta['total_return_delta_vs_equal']:+.2%}, "
            f"Sharpe {delta['sharpe_delta_vs_equal']:+}, "
            f"MaxDD {delta['max_drawdown_delta_vs_equal']:+.2%}"
        )
    return "\n".join(lines)


if __name__ == "__main__":
    main()
