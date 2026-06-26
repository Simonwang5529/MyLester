#!/usr/bin/env python3
"""Audit whether replay exits protected capital or cut winners early."""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import pandas as pd

try:
    from scripts.last_week_shadowlive_30m_backtest import _fetch_30m_history
except ModuleNotFoundError:  # pragma: no cover - direct script execution path
    from last_week_shadowlive_30m_backtest import _fetch_30m_history


HORIZONS = (1, 3, 5)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    report = json.loads(args.report.read_text(encoding="utf-8"))
    histories = _load_histories_for_report(report)
    audit = build_exit_attribution(report, histories)
    write_outputs(audit, args.output_dir)
    print(json.dumps(audit["summary"], indent=2, sort_keys=True))


def build_exit_attribution(report: dict[str, Any], histories: dict[str, pd.DataFrame]) -> dict[str, Any]:
    exits = [trade for trade in report.get("trades", []) if str(trade.get("side") or "").upper() == "SELL"]
    rows = [audit_exit_trade(trade, histories.get(str(trade.get("ticker") or "").upper())) for trade in exits]
    rows = [row for row in rows if row is not None]
    return {
        "source_report": report.get("runtime_dir"),
        "summary": summarize_rows(rows, report),
        "trigger_summary": summarize_by_trigger(rows),
        "rows": rows,
    }


def audit_exit_trade(trade: dict[str, Any], history: pd.DataFrame | None) -> dict[str, Any] | None:
    ticker = str(trade.get("ticker") or "").upper()
    exit_ts = _timestamp(trade.get("timestamp"))
    entry_ts = _timestamp(trade.get("entry_timestamp"))
    if not ticker or exit_ts is None:
        return None
    exit_price = _float_or_none(trade.get("simulated_fill_price"))
    entry_price = _float_or_none(trade.get("entry_fill_price") or trade.get("entry_price"))
    quantity = _float_or_none(trade.get("quantity")) or 0.0
    actual_pnl = _float_or_none(trade.get("realized_pnl"))
    if exit_price is None or entry_price is None or actual_pnl is None:
        return None
    frame = _normalized_history(history)
    result: dict[str, Any] = {
        "ticker": ticker,
        "exit_timestamp": exit_ts.isoformat(),
        "entry_timestamp": entry_ts.isoformat() if entry_ts is not None else None,
        "exit_trigger": str(trade.get("exit_trigger") or "unknown"),
        "exit_decision": str(trade.get("exit_decision") or ""),
        "quantity": quantity,
        "entry_price": round(entry_price, 6),
        "exit_price": round(exit_price, 6),
        "actual_realized_pnl": round(actual_pnl, 6),
        "actual_realized_return": round(_return(entry_price, exit_price), 6),
    }
    if frame.empty:
        result["history_available"] = False
        return result
    held_path = frame.loc[(frame.index >= (entry_ts or exit_ts)) & (frame.index <= exit_ts)]
    if not held_path.empty:
        result["mae_before_exit"] = round(min(_return(entry_price, float(v)) for v in held_path["low"]), 6)
        result["mfe_before_exit"] = round(max(_return(entry_price, float(v)) for v in held_path["high"]), 6)
    future = frame.loc[frame.index > exit_ts]
    result["history_available"] = True
    for days in HORIZONS:
        future_row = _row_after_trading_days(future, exit_ts, days)
        _attach_counterfactual(result, f"hold_{days}d", future_row, entry_price, actual_pnl, quantity)
    final_row = future.iloc[-1] if not future.empty else None
    _attach_counterfactual(result, "hold_to_end", final_row, entry_price, actual_pnl, quantity)
    return result


def summarize_rows(rows: list[dict[str, Any]], report: dict[str, Any]) -> dict[str, Any]:
    summary = {
        "exit_count": len(rows),
        "report_total_return": report.get("metrics", {}).get("portfolio_total_return"),
        "report_max_drawdown": report.get("metrics", {}).get("portfolio_max_drawdown"),
        "actual_realized_pnl": round(sum(float(row.get("actual_realized_pnl") or 0.0) for row in rows), 6),
    }
    for key in ["hold_1d", "hold_3d", "hold_5d", "hold_to_end"]:
        deltas = [float(row[f"{key}_delta_vs_actual"]) for row in rows if row.get(f"{key}_delta_vs_actual") is not None]
        if not deltas:
            continue
        summary[f"{key}_net_delta_vs_actual"] = round(sum(deltas), 6)
        summary[f"{key}_exit_hurt_count"] = sum(1 for value in deltas if value > 0)
        summary[f"{key}_exit_helped_count"] = sum(1 for value in deltas if value < 0)
    return summary


def summarize_by_trigger(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[str(row.get("exit_trigger") or "unknown")].append(row)
    out: list[dict[str, Any]] = []
    for trigger, items in sorted(grouped.items()):
        record = {
            "exit_trigger": trigger,
            "count": len(items),
            "actual_realized_pnl": round(sum(float(row.get("actual_realized_pnl") or 0.0) for row in items), 6),
            "avg_actual_return": round(sum(float(row.get("actual_realized_return") or 0.0) for row in items) / len(items), 6),
        }
        for key in ["hold_1d", "hold_3d", "hold_5d", "hold_to_end"]:
            deltas = [float(row[f"{key}_delta_vs_actual"]) for row in items if row.get(f"{key}_delta_vs_actual") is not None]
            if deltas:
                record[f"{key}_net_delta_vs_actual"] = round(sum(deltas), 6)
                record[f"{key}_exit_hurt_count"] = sum(1 for value in deltas if value > 0)
                record[f"{key}_exit_helped_count"] = sum(1 for value in deltas if value < 0)
        out.append(record)
    return out


def write_outputs(audit: dict[str, Any], output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "exit_engine_attribution_report.json").write_text(
        json.dumps(audit, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    rows = audit["rows"]
    if rows:
        fields = sorted({key for row in rows for key in row.keys()})
        with (output_dir / "exit_engine_attribution_rows.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
    (output_dir / "exit_engine_attribution_summary.md").write_text(_markdown(audit), encoding="utf-8")


def _markdown(audit: dict[str, Any]) -> str:
    summary = audit["summary"]
    lines = [
        "# Exit Engine Attribution Audit",
        "",
        f"- exit_count: `{summary.get('exit_count')}`",
        f"- actual_realized_pnl: `{summary.get('actual_realized_pnl')}`",
        f"- hold_3d_net_delta_vs_actual: `{summary.get('hold_3d_net_delta_vs_actual')}`",
        f"- hold_to_end_net_delta_vs_actual: `{summary.get('hold_to_end_net_delta_vs_actual')}`",
        "",
        "## By Trigger",
        "",
    ]
    for row in audit["trigger_summary"]:
        lines.append(
            "- `{exit_trigger}` count={count} actual_pnl={actual_realized_pnl} "
            "hold_3d_delta={hold_3d_net_delta_vs_actual} hold_to_end_delta={hold_to_end_net_delta_vs_actual}".format(
                **{**{"hold_3d_net_delta_vs_actual": None, "hold_to_end_net_delta_vs_actual": None}, **row}
            )
        )
    return "\n".join(lines) + "\n"


def _load_histories_for_report(report: dict[str, Any]) -> dict[str, pd.DataFrame]:
    trades = report.get("trades") or []
    tickers = sorted({str(trade.get("ticker") or "").upper() for trade in trades if trade.get("ticker")})
    timestamps = [_timestamp(trade.get("timestamp")) for trade in trades]
    timestamps = [ts for ts in timestamps if ts is not None]
    if not tickers or not timestamps:
        return {}
    start = min(timestamps).date().isoformat()
    end = (max(timestamps) + pd.Timedelta(days=7)).date().isoformat()
    return _fetch_30m_history(tickers, start, end)


def _normalized_history(history: pd.DataFrame | None) -> pd.DataFrame:
    if history is None or history.empty:
        return pd.DataFrame()
    frame = history.copy()
    frame.columns = [str(column).lower() for column in frame.columns]
    frame.index = pd.to_datetime(frame.index, utc=True, errors="coerce")
    frame = frame.loc[~frame.index.isna()].sort_index()
    required = {"close", "high", "low"}
    if not required.issubset(set(frame.columns)):
        return pd.DataFrame()
    return frame


def _row_after_trading_days(future: pd.DataFrame, exit_ts: pd.Timestamp, trading_days: int) -> pd.Series | None:
    if future.empty:
        return None
    dates = sorted({ts.date() for ts in future.index if ts.date() > exit_ts.date()})
    if len(dates) >= trading_days:
        target = dates[trading_days - 1]
        rows = future.loc[future.index.date == target]
        return rows.iloc[-1] if not rows.empty else None
    return None


def _attach_counterfactual(
    result: dict[str, Any],
    prefix: str,
    row: pd.Series | None,
    entry_price: float,
    actual_pnl: float,
    quantity: float,
) -> None:
    if row is None:
        return
    price = float(row["close"])
    pnl = (price - entry_price) * quantity
    result[f"{prefix}_timestamp"] = row.name.isoformat()
    result[f"{prefix}_price"] = round(price, 6)
    result[f"{prefix}_pnl"] = round(pnl, 6)
    result[f"{prefix}_return"] = round(_return(entry_price, price), 6)
    result[f"{prefix}_delta_vs_actual"] = round(pnl - actual_pnl, 6)


def _timestamp(value: Any) -> pd.Timestamp | None:
    ts = pd.to_datetime(value, utc=True, errors="coerce")
    return None if pd.isna(ts) else ts


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _return(entry: float, price: float) -> float:
    if entry <= 0:
        return 0.0
    return price / entry - 1.0


if __name__ == "__main__":
    main()
