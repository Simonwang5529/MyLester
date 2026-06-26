#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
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

OUT_REPORT = "phase12d_rank_weighted_report.json"
OUT_SUMMARY = "phase12d_rank_weighted_summary.md"
OUT_RANK = "phase12d_rank_calibration.csv"
OUT_MODELS = "phase12d_weight_model_comparison.csv"
OUT_FIXED = "phase12d_fixed_notional_ranked.csv"
OUT_INTERACTION = "phase12d_risk_protocol_rank_interaction.csv"

HOLDING_DAYS = 3
STARTING_CAPITAL = 50_000.0
WEIGHT_MODELS = {
    "equal_weight_top3": {"type": "pct", "weights": [1 / 3, 1 / 3, 1 / 3]},
    "rank_50_30_20": {"type": "pct", "weights": [0.50, 0.30, 0.20]},
    "rank_3_2_1": {"type": "pct", "weights": [0.50, 1 / 3, 1 / 6]},
    "fixed_7500_5000_2500": {"type": "fixed", "notionals": [7500.0, 5000.0, 2500.0]},
    "top1_only": {"type": "pct", "weights": [1.0]},
}
FIXED_NOTIONAL_MODELS = {
    "conservative": [2500.0, 1500.0, 1000.0],
    "moderate": [5000.0, 3000.0, 2000.0],
    "aggressive": [7500.0, 5000.0, 2500.0],
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Phase 12D rank-weighted portfolio audit.")
    parser.add_argument("--replay-report", default=str(_ROOT / "full_agent_replay_24m.json"))
    parser.add_argument("--out-dir", default=str(_ROOT))
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--initial-capital", type=float, default=100_000.0)
    parser.add_argument("--no-price-fetch", action="store_true")
    parser.add_argument("--min-periods", type=int, default=30)
    args = parser.parse_args()

    replay_path = Path(args.replay_report).expanduser().resolve()
    replay = load_json(replay_path)
    price_provider = None if args.no_price_fetch else PriceService(history_timeout_seconds=12.0)
    rows = build_phase9_replay_rows(replay, price_provider=price_provider, benchmark=args.benchmark)
    report = write_phase12d_rank_weighted_outputs(
        rows,
        out_dir=Path(args.out_dir).expanduser().resolve(),
        initial_capital=args.initial_capital,
        min_periods=args.min_periods,
    )
    report["source"] = {
        "source_replay_report": str(replay_path),
        "benchmark": args.benchmark,
        "price_fetch": not args.no_price_fetch,
        "portfolio_sizing_audit_only": True,
        "momentum_rs_flow_recovery_modified": False,
        "risk_or_execution_protocol_modified": False,
    }
    out_dir = Path(args.out_dir).expanduser().resolve()
    (out_dir / OUT_REPORT).write_text(json.dumps(report, indent=2))
    (out_dir / OUT_SUMMARY).write_text(_summary_markdown(report))
    print(f"Wrote {out_dir / OUT_REPORT}")
    print(f"Wrote {out_dir / OUT_SUMMARY}")


def build_phase12d_rank_weighted_audit(
    rows: list[dict[str, Any]],
    *,
    initial_capital: float = 100_000.0,
    min_periods: int = 30,
) -> dict[str, Any]:
    integrated = _integrated_rows(rows)
    ranked_periods = _ranked_periods(integrated)
    rank_calibration = _rank_calibration(ranked_periods)
    model_comparison = {
        name: _portfolio_model_metrics(ranked_periods, name=name, config=config, initial_capital=initial_capital)
        for name, config in WEIGHT_MODELS.items()
    }
    interaction = _risk_protocol_rank_interaction(ranked_periods)
    fixed_notional = {
        name: _fixed_notional_model(ranked_periods, notionals=notionals, starting_capital=STARTING_CAPITAL)
        for name, notionals in FIXED_NOTIONAL_MODELS.items()
    }
    rank_info = _rank_information(rank_calibration, model_comparison)
    return {
        "generated_from": "phase12d_rank_weighted_portfolio_audit",
        "objective": "Test whether Rank1/2/3 contains enough information to justify rank-weighted sizing.",
        "input_row_count": len(rows),
        "actionable_row_count": len(integrated),
        "period_count": len(ranked_periods),
        "rank_calibration": rank_calibration,
        "rank_information": rank_info,
        "equal_weight_baseline": model_comparison["equal_weight_top3"],
        "weight_model_comparison": model_comparison,
        "risk_protocol_rank_interaction": interaction,
        "capital_utilization": {
            name: {
                "average_capital_used": payload.get("avg_capital_used"),
                "peak_capital_used": payload.get("peak_capital_used"),
                "cash_pct": payload.get("cash_pct"),
            }
            for name, payload in model_comparison.items()
        },
        "fixed_notional_ranked": fixed_notional,
        "guardrails": {
            "momentum_modified": False,
            "rs_modified": False,
            "flow_modified": False,
            "recovery_modified": False,
            "risk_protocol_modified": False,
            "execution_protocol_modified": False,
        },
        "final_verdict": _verdict(rank_info, model_comparison, min_periods=min_periods, period_count=len(ranked_periods)),
    }


def write_phase12d_rank_weighted_outputs(
    rows: list[dict[str, Any]],
    *,
    out_dir: str | Path,
    initial_capital: float = 100_000.0,
    min_periods: int = 30,
) -> dict[str, Any]:
    output_dir = Path(out_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    report = build_phase12d_rank_weighted_audit(
        rows,
        initial_capital=initial_capital,
        min_periods=min_periods,
    )
    (output_dir / OUT_REPORT).write_text(json.dumps(report, indent=2))
    (output_dir / OUT_SUMMARY).write_text(_summary_markdown(report))
    _write_csv(output_dir / OUT_RANK, _rank_csv_rows(report))
    _write_csv(output_dir / OUT_MODELS, _model_csv_rows(report))
    _write_csv(output_dir / OUT_FIXED, _fixed_csv_rows(report))
    _write_csv(output_dir / OUT_INTERACTION, _interaction_csv_rows(report))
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


def _ranked_periods(rows: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_date[str(row.get("date") or "")].append(row)
    dates = sorted(day for day in by_date if day)
    selected_dates = dates[::HOLDING_DAYS]
    periods = []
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
        for idx, row in enumerate(ranked, start=1):
            row["rank_position"] = idx
        periods.append(ranked)
    return periods


def _rank_calibration(periods: list[list[dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    buckets = {"Rank1": [], "Rank2": [], "Rank3": [], "Rank4+": []}
    for period in periods:
        for row in period:
            rank = int(row.get("rank_position") or 999)
            bucket = f"Rank{rank}" if rank in {1, 2, 3} else "Rank4+"
            buckets[bucket].append(row)
    return {bucket: _path_metrics(rows) for bucket, rows in buckets.items()}


def _path_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    f1 = [_float(row.get("forward_1d")) for row in rows]
    f3 = [_float(row.get("forward_3d")) for row in rows]
    mfe = [_float(row.get("mfe")) for row in rows]
    mae = [_float(row.get("mae")) for row in rows]
    return {
        "count": len(rows),
        "forward_1d_alpha": _mean(f1),
        "forward_3d_alpha": _mean(f3),
        "hit_rate": _hit_rate(f3),
        "mfe": _mean(mfe),
        "mae": _mean(mae),
        "tail_loss_p10": _percentile(mae, 0.10),
    }


def _portfolio_model_metrics(
    periods: list[list[dict[str, Any]]],
    *,
    name: str,
    config: dict[str, Any],
    initial_capital: float,
) -> dict[str, Any]:
    nav = initial_capital
    curve = [nav]
    period_returns = []
    gross_profit = 0.0
    gross_loss = 0.0
    turnover_values = []
    capital_used = []
    prev_weights: dict[str, float] = {}
    trade_count = 0
    for period in periods:
        ranked = period[: len(config.get("weights") or config.get("notionals") or [])]
        weights = _weights_for_model(config, nav)
        current_weights: dict[str, float] = {}
        period_return = 0.0
        for idx, row in enumerate(ranked):
            base_weight = weights[idx]
            protocol_weight = _protocol_exposure_weight(row)
            capital_weight = round(base_weight * protocol_weight, 6)
            stopped = _protocol_stop_return(row)
            contribution = capital_weight * _float(stopped.get("net_return"))
            period_return += contribution
            current_weights[str(row.get("ticker") or "")] = capital_weight
            pnl = nav * contribution
            if pnl >= 0:
                gross_profit += pnl
            else:
                gross_loss += abs(pnl)
            trade_count += 1
        capital_used.append(sum(current_weights.values()))
        turnover_values.append(_turnover(prev_weights, current_weights))
        prev_weights = current_weights
        nav *= 1.0 + period_return
        curve.append(nav)
        period_returns.append(period_return)
    metrics = _portfolio_metrics(curve, period_returns, gross_profit=gross_profit, gross_loss=gross_loss)
    metrics.update(
        {
            "model": name,
            "turnover": _mean(turnover_values),
            "trade_count": trade_count,
            "avg_capital_used": _mean(capital_used),
            "peak_capital_used": round(max(capital_used), 6) if capital_used else None,
            "cash_pct": round(_mean([1.0 - min(1.0, value) for value in capital_used]) or 0.0, 6) if capital_used else None,
        }
    )
    return metrics


def _weights_for_model(config: dict[str, Any], nav: float) -> list[float]:
    if config["type"] == "pct":
        return [float(item) for item in config["weights"]]
    return [float(item) / nav if nav > 0 else 0.0 for item in config["notionals"]]


def _risk_protocol_rank_interaction(periods: list[list[dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for period in periods:
        for row in period[:3]:
            rank = int(row.get("rank_position") or 999)
            bucket = f"Rank{rank}:{row.get('risk_bucket') or 'unknown'}"
            grouped[bucket].append(row)
    return {bucket: _path_metrics(rows) for bucket, rows in sorted(grouped.items())}


def _fixed_notional_model(
    periods: list[list[dict[str, Any]]],
    *,
    notionals: list[float],
    starting_capital: float,
) -> dict[str, Any]:
    nav = starting_capital
    curve = [nav]
    returns = []
    gross_profit = gross_loss = 0.0
    trade_count = 0
    for period in periods:
        pnl = 0.0
        for idx, row in enumerate(period[: len(notionals)]):
            stopped = _protocol_stop_return(row)
            trade_pnl = notionals[idx] * _protocol_exposure_weight(row) * _float(stopped.get("net_return"))
            pnl += trade_pnl
            trade_count += 1
        if pnl >= 0:
            gross_profit += pnl
        else:
            gross_loss += abs(pnl)
        nav += pnl
        curve.append(nav)
        returns.append(pnl / starting_capital)
    metrics = _portfolio_metrics(curve, returns, gross_profit=gross_profit, gross_loss=gross_loss)
    return {
        "annualized_return": metrics.get("CAGR"),
        "Sharpe": metrics.get("Sharpe"),
        "max_drawdown": metrics.get("max_drawdown"),
        "worst_month": _worst_month(curve, periods),
        "profit_factor": metrics.get("profit_factor"),
        "total_return": metrics.get("total_return"),
        "trade_count": trade_count,
    }


def _rank_information(calibration: dict[str, dict[str, Any]], models: dict[str, dict[str, Any]]) -> dict[str, Any]:
    r1 = calibration["Rank1"].get("forward_3d_alpha")
    r2 = calibration["Rank2"].get("forward_3d_alpha")
    r3 = calibration["Rank3"].get("forward_3d_alpha")
    monotonic = _gt(r1, r2) and _gt(r2, r3)
    equal = models["equal_weight_top3"]
    weighted = models["rank_50_30_20"]
    weighted_beats_equal = (
        _gt(weighted.get("total_return"), equal.get("total_return"))
        and (weighted.get("Sharpe") or 0.0) >= (equal.get("Sharpe") or 0.0)
        and (weighted.get("max_drawdown") or -1.0) >= (equal.get("max_drawdown") or -1.0)
    )
    return {
        "rank1_gt_rank2_gt_rank3_3d": monotonic,
        "rank_50_30_20_beats_equal_without_worse_risk": weighted_beats_equal,
    }


def _verdict(
    rank_info: dict[str, Any],
    models: dict[str, dict[str, Any]],
    *,
    min_periods: int,
    period_count: int,
) -> str:
    if period_count < min_periods:
        return "RANK_INFORMATION_NOT_PROVEN"
    if rank_info["rank1_gt_rank2_gt_rank3_3d"] and rank_info["rank_50_30_20_beats_equal_without_worse_risk"]:
        return "RANK_INFORMATION_PASS"
    if rank_info["rank1_gt_rank2_gt_rank3_3d"] or _gt(models["rank_50_30_20"].get("total_return"), models["equal_weight_top3"].get("total_return")):
        return "RANK_INFORMATION_PARTIAL"
    return "RANK_INFORMATION_NOT_PROVEN"


def _portfolio_metrics(
    curve: list[float],
    returns: list[float],
    *,
    gross_profit: float,
    gross_loss: float,
) -> dict[str, Any]:
    total_return = curve[-1] / curve[0] - 1.0 if curve and curve[0] else 0.0
    years = max(1 / 252, len(returns) * HOLDING_DAYS / 252.0)
    cagr = (1.0 + total_return) ** (1.0 / years) - 1.0 if total_return > -1.0 else -1.0
    return {
        "total_return": round(total_return, 6),
        "CAGR": round(cagr, 6),
        "max_drawdown": _max_drawdown(curve),
        "Sharpe": _sharpe(returns),
        "profit_factor": round(gross_profit / gross_loss, 6) if gross_loss else None,
    }


def _worst_month(curve: list[float], periods: list[list[dict[str, Any]]]) -> float | None:
    month_nav: dict[str, float] = {}
    for idx, period in enumerate(periods[: len(curve) - 1], start=1):
        if not period:
            continue
        month_nav[str(period[0].get("date") or "")[:7]] = curve[idx]
    months = sorted(month_nav)
    returns = []
    for idx in range(1, len(months)):
        returns.append(month_nav[months[idx]] / month_nav[months[idx - 1]] - 1.0)
    return round(min(returns), 6) if returns else None


def _max_drawdown(curve: list[float]) -> float:
    if not curve:
        return 0.0
    peak = curve[0]
    max_dd = 0.0
    for nav in curve:
        peak = max(peak, nav)
        if peak:
            max_dd = min(max_dd, nav / peak - 1.0)
    return round(max_dd, 6)


def _sharpe(returns: list[float]) -> float | None:
    if len(returns) < 2:
        return None
    stdev = statistics.stdev(returns)
    if stdev == 0:
        return None
    return round(statistics.mean(returns) / stdev * (252.0 / HOLDING_DAYS) ** 0.5, 6)


def _turnover(previous: dict[str, float], current: dict[str, float]) -> float:
    tickers = set(previous) | set(current)
    return round(sum(abs(current.get(ticker, 0.0) - previous.get(ticker, 0.0)) for ticker in tickers), 6)


def _summary_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase 12D Rank Weighted Portfolio Audit",
        "",
        f"Final verdict: `{report['final_verdict']}`",
        "",
        "## Rank Calibration",
        "| Rank | Count | 3D Alpha | Hit Rate | MAE | Tail p10 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for rank in ("Rank1", "Rank2", "Rank3", "Rank4+"):
        row = report["rank_calibration"][rank]
        lines.append(
            f"| {rank} | {row.get('count')} | {_fmt(row.get('forward_3d_alpha'))} | "
            f"{_fmt(row.get('hit_rate'))} | {_fmt(row.get('mae'))} | {_fmt(row.get('tail_loss_p10'))} |"
        )
    lines.extend(["", "## Weight Models", "| Model | Return | CAGR | Sharpe | Max DD | Profit Factor | Turnover |", "|---|---:|---:|---:|---:|---:|---:|"])
    for model, row in report["weight_model_comparison"].items():
        lines.append(
            f"| {model} | {_fmt(row.get('total_return'))} | {_fmt(row.get('CAGR'))} | "
            f"{_fmt(row.get('Sharpe'))} | {_fmt(row.get('max_drawdown'))} | "
            f"{_fmt(row.get('profit_factor'))} | {_fmt(row.get('turnover'))} |"
        )
    lines.append("")
    lines.append("No Momentum/RS/Flow/Recovery scoring or Phase 10/11 protocol logic was modified.")
    return "\n".join(lines)


def _rank_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"rank_bucket": bucket, **payload} for bucket, payload in report["rank_calibration"].items()]


def _model_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(payload) for payload in report["weight_model_comparison"].values()]


def _fixed_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"model": model, **payload} for model, payload in report["fixed_notional_ranked"].items()]


def _interaction_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"rank_risk_bucket": bucket, **payload} for bucket, payload in report["risk_protocol_rank_interaction"].items()]


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("")
        return
    fieldnames = sorted({key for row in rows for key in row})
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _normalize(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    out["ticker"] = str(row.get("ticker") or "").upper()
    out["date"] = str(row.get("date") or row.get("as_of") or "")
    out["market_cap_bucket"] = str(row.get("market_cap_bucket") or "unknown")
    out["sector"] = str(row.get("sector") or "Unknown")
    return out


def _gt(left: Any, right: Any) -> bool:
    return left is not None and right is not None and float(left) > float(right)


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def _hit_rate(values: list[float]) -> float | None:
    return round(sum(1 for value in values if value > 0.0) / len(values), 6) if values else None


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = int((len(ordered) - 1) * percentile)
    return round(ordered[idx], 6)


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


if __name__ == "__main__":
    main()
