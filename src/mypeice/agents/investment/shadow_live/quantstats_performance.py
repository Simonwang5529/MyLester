from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any


DEFAULT_BENCHMARK = "QQQ"
DEFAULT_INITIAL_CAPITAL = 10_000.0


def build_phase13_quantstats_performance(
    *,
    runtime_dir: Path,
    output_dir: Path | None = None,
    benchmark: str = DEFAULT_BENCHMARK,
    initial_capital: float | None = None,
    start_date: date | str | None = None,
    generate_html: bool = True,
    include_benchmark: bool = True,
) -> dict[str, Any]:
    out_dir = output_dir or runtime_dir / "quantstats"
    out_dir.mkdir(parents=True, exist_ok=True)
    trades = _read_jsonl(runtime_dir / "shadow_paper_trades.jsonl")
    positions = _read_positions(runtime_dir / "shadow_positions.json")
    start_day = _parse_day(start_date)
    if start_day is not None:
        trades = [
            row for row in trades
            if (timestamp := _parse_timestamp(row.get("timestamp"))) is not None and timestamp.date() >= start_day
        ]
    starting_capital = _resolve_initial_capital(trades, positions, initial_capital)
    equity_rows = _daily_equity_rows(trades, positions, initial_capital=starting_capital, start_date=start_day)
    returns = _returns_from_equity(equity_rows, initial_capital=starting_capital)
    trade_metrics = _trade_level_metrics(trades)
    stop_audit = _stop_audit(positions)
    summary = {
        "available": bool(equity_rows),
        "engine_slug": "lester",
        "engine_name": "Lester Engine",
        "legacy_namespace": "phase13",
        "runtime_namespace": "runtime/shadow_live/phase13",
        "source": "phase13_shadow_live_paper_ledger",
        "runtime_dir": str(runtime_dir),
        "output_dir": str(out_dir),
        "benchmark": benchmark,
        "scope_start_date": start_day.isoformat() if start_day is not None else None,
        "initial_capital": round(starting_capital, 2),
        "start_date": equity_rows[0]["date"] if equity_rows else None,
        "end_date": equity_rows[-1]["date"] if equity_rows else None,
        "trading_days": len(equity_rows),
        "equity": equity_rows,
        "returns": returns,
        "summary_metrics": _summary_metrics(equity_rows, returns, trade_metrics, starting_capital),
        "trade_metrics": trade_metrics,
        "stop_audit": stop_audit,
        "quantstats": {
            "available": False,
            "html_report": None,
            "metrics_json": None,
            "message": "QuantStats was not run.",
        },
        "limitations": [
            "Uses persisted Phase13 paper-trade fills and current shadow_positions marks; it is not a broker statement.",
            "Daily returns are reconstructed from available ledger marks, not full intraday broker equity snapshots.",
            "Benchmark comparison is daily-close based when benchmark data is available.",
        ],
    }
    summary["benchmark_metrics"] = (
        _benchmark_metrics(benchmark, equity_rows)
        if include_benchmark
        else {"available": False, "benchmark": benchmark, "message": "Benchmark fetch disabled."}
    )
    if generate_html and returns:
        summary["quantstats"] = _run_quantstats(
            returns=returns,
            benchmark=benchmark,
            output_dir=out_dir,
            title=f"Phase13 Shadow Live vs {benchmark}",
        )
    summary_path = out_dir / "phase13_quantstats_summary.json"
    summary["summary_json"] = str(summary_path)
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    return summary


def read_phase13_quantstats_summary(runtime_dir: Path) -> dict[str, Any]:
    summary_path = runtime_dir / "quantstats" / "phase13_quantstats_summary.json"
    if not summary_path.exists():
        return {
            "available": False,
            "message": "Phase13 QuantStats performance artifact has not been generated yet.",
            "expected_path": str(summary_path),
        }
    try:
        payload = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {
            "available": False,
            "message": "Phase13 QuantStats performance artifact is not valid JSON.",
            "expected_path": str(summary_path),
        }
    if not isinstance(payload, dict):
        return {
            "available": False,
            "message": "Phase13 QuantStats performance artifact has an unexpected shape.",
            "expected_path": str(summary_path),
        }
    return payload


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _read_positions(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    raw = payload.get("open_positions") if isinstance(payload, dict) else None
    if not isinstance(raw, dict):
        return {}
    return {
        str(ticker).upper(): dict(row)
        for ticker, row in raw.items()
        if isinstance(row, dict)
    }


def _resolve_initial_capital(
    trades: list[dict[str, Any]],
    positions: dict[str, dict[str, Any]],
    initial_capital: float | None,
) -> float:
    if initial_capital is not None and initial_capital > 0:
        return float(initial_capital)
    candidates: list[float] = []
    for row in trades:
        parsed = _float_or_none(row.get("paper_account_notional"))
        if parsed is not None and parsed > 0:
            candidates.append(parsed)
    for row in positions.values():
        parsed = _float_or_none(row.get("paper_account_notional"))
        if parsed is not None and parsed > 0:
            candidates.append(parsed)
    return candidates[-1] if candidates else DEFAULT_INITIAL_CAPITAL


def _daily_equity_rows(
    trades: list[dict[str, Any]],
    positions: dict[str, dict[str, Any]],
    *,
    initial_capital: float,
    start_date: date | None = None,
) -> list[dict[str, Any]]:
    events = sorted(
        (row for row in trades if _parse_timestamp(row.get("timestamp")) is not None),
        key=lambda row: _parse_timestamp(row.get("timestamp")) or datetime.min.replace(tzinfo=timezone.utc),
    )
    marks_by_day = _marks_by_day(positions, start_date=start_date)
    days = _covered_days(events, marks_by_day, start_date=start_date)
    if not days:
        return []

    cash = float(initial_capital)
    open_lots: dict[str, dict[str, float]] = {}
    latest_mark: dict[str, float] = {}
    event_idx = 0
    rows: list[dict[str, Any]] = []
    for day in days:
        while event_idx < len(events):
            timestamp = _parse_timestamp(events[event_idx].get("timestamp"))
            if timestamp is None or timestamp.date() > day:
                break
            trade = events[event_idx]
            event_idx += 1
            ticker = str(trade.get("ticker") or "").upper()
            side = str(trade.get("side") or "").upper()
            quantity = _float_or_none(trade.get("quantity")) or 0.0
            fill = _float_or_none(trade.get("simulated_fill_price") or trade.get("fill_price")) or 0.0
            if not ticker or quantity <= 0 or fill <= 0:
                continue
            latest_mark[ticker] = fill
            if side == "BUY":
                cash -= quantity * fill
                lot = open_lots.setdefault(ticker, {"quantity": 0.0, "cost": 0.0})
                lot["quantity"] += quantity
                lot["cost"] += quantity * fill
            elif side == "SELL":
                cash += quantity * fill
                lot = open_lots.get(ticker)
                if lot:
                    avg_cost = lot["cost"] / lot["quantity"] if lot["quantity"] > 0 else 0.0
                    sold = min(quantity, lot["quantity"])
                    lot["quantity"] -= sold
                    lot["cost"] -= sold * avg_cost
                    if lot["quantity"] <= 1e-9:
                        open_lots.pop(ticker, None)
        for ticker, mark in marks_by_day.get(day, {}).items():
            latest_mark[ticker] = mark
        market_value = sum(
            lot["quantity"] * latest_mark.get(ticker, lot["cost"] / lot["quantity"] if lot["quantity"] else 0.0)
            for ticker, lot in open_lots.items()
            if lot["quantity"] > 0
        )
        equity = cash + market_value
        rows.append(
            {
                "date": day.isoformat(),
                "cash": round(cash, 6),
                "market_value": round(market_value, 6),
                "equity": round(equity, 6),
                "open_position_count": sum(1 for lot in open_lots.values() if lot["quantity"] > 0),
            }
        )
    return rows


def _marks_by_day(positions: dict[str, dict[str, Any]], *, start_date: date | None = None) -> dict[date, dict[str, float]]:
    marks: dict[date, dict[str, float]] = defaultdict(dict)
    for ticker, row in positions.items():
        path = row.get("mark_path")
        if not isinstance(path, list):
            continue
        for point in path:
            if not isinstance(point, dict):
                continue
            timestamp = _parse_timestamp(point.get("date"))
            close = _float_or_none(point.get("close"))
            if timestamp is None or close is None:
                continue
            if start_date is not None and timestamp.date() < start_date:
                continue
            marks[timestamp.date()][str(ticker).upper()] = close
    return dict(marks)


def _covered_days(
    events: list[dict[str, Any]],
    marks_by_day: dict[date, dict[str, float]],
    *,
    start_date: date | None = None,
) -> list[date]:
    days = set(marks_by_day)
    for row in events:
        timestamp = _parse_timestamp(row.get("timestamp"))
        if timestamp is not None:
            days.add(timestamp.date())
    if not days:
        return []
    start = min(days)
    if start_date is not None:
        start = max(start, start_date)
    end = max(days)
    out: list[date] = []
    current = start
    while current <= end:
        if current.weekday() < 5:
            out.append(current)
        current += timedelta(days=1)
    return out


def _returns_from_equity(equity_rows: list[dict[str, Any]], *, initial_capital: float) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    previous = float(initial_capital)
    for row in equity_rows:
        equity = float(row["equity"])
        daily_return = equity / previous - 1.0 if previous > 0 else 0.0
        rows.append({"date": row["date"], "return": round(daily_return, 8)})
        previous = equity
    return rows


def _summary_metrics(
    equity_rows: list[dict[str, Any]],
    returns: list[dict[str, Any]],
    trade_metrics: dict[str, Any],
    initial_capital: float,
) -> dict[str, Any]:
    if not equity_rows:
        return {}
    final_equity = float(equity_rows[-1]["equity"])
    values = [float(row["return"]) for row in returns]
    total_return = final_equity / initial_capital - 1.0 if initial_capital > 0 else 0.0
    mean_return = sum(values) / len(values) if values else 0.0
    stdev = _sample_stdev(values)
    downside = _sample_stdev([min(0.0, value) for value in values])
    max_drawdown = _max_drawdown([float(row["equity"]) for row in equity_rows])
    sharpe = (mean_return / stdev * math.sqrt(252)) if stdev > 0 else None
    sortino = (mean_return / downside * math.sqrt(252)) if downside > 0 else None
    calmar = (total_return / abs(max_drawdown)) if max_drawdown < 0 else None
    return {
        "final_equity": round(final_equity, 6),
        "total_return": round(total_return, 6),
        "total_pnl": round(final_equity - initial_capital, 6),
        "daily_mean_return": round(mean_return, 8),
        "daily_volatility": round(stdev, 8),
        "sharpe": None if sharpe is None else round(sharpe, 6),
        "sortino": None if sortino is None else round(sortino, 6),
        "calmar": None if calmar is None else round(calmar, 6),
        "max_drawdown": round(max_drawdown, 6),
        "win_rate": trade_metrics.get("win_rate"),
        "avg_win": trade_metrics.get("avg_win"),
        "avg_loss": trade_metrics.get("avg_loss"),
        "profit_factor": trade_metrics.get("profit_factor"),
    }


def _trade_level_metrics(trades: list[dict[str, Any]]) -> dict[str, Any]:
    sells = [row for row in trades if str(row.get("side") or "").upper() == "SELL"]
    realized = [
        value
        for value in (_float_or_none(row.get("realized_pnl")) for row in sells)
        if value is not None
    ]
    wins = [value for value in realized if value > 0]
    losses = [value for value in realized if value < 0]
    captures = [
        value
        for value in (_float_or_none(row.get("exit_capture_ratio")) for row in sells)
        if value is not None
    ]
    mfe = [
        value
        for value in (_float_or_none(row.get("peak_return_during_hold")) for row in sells)
        if value is not None
    ]
    return {
        "closed_trade_count": len(realized),
        "sell_event_count": len(sells),
        "win_count": len(wins),
        "loss_count": len(losses),
        "win_rate": round(len(wins) / len(realized), 6) if realized else None,
        "avg_win": round(sum(wins) / len(wins), 6) if wins else None,
        "avg_loss": round(sum(losses) / len(losses), 6) if losses else None,
        "profit_factor": round(sum(wins) / abs(sum(losses)), 6) if losses else None,
        "mean_exit_capture_ratio": round(sum(captures) / len(captures), 6) if captures else None,
        "mean_peak_return_during_hold": round(sum(mfe) / len(mfe), 6) if mfe else None,
        "realized_pnl": round(sum(realized), 6),
    }


def _stop_audit(positions: dict[str, dict[str, Any]]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    mismatched: list[str] = []
    trailing_active_count = 0
    protected_count = 0
    stale_hard_stop_count = 0
    for ticker, row in sorted(positions.items()):
        if not isinstance(row, dict):
            continue
        hard_stop = _float_or_none(row.get("hard_stop_price"))
        effective_stop = _float_or_none(row.get("effective_stop_price"))
        reported_stop = _float_or_none(row.get("stop_price"))
        entry_price = _float_or_none(row.get("entry_price"))
        current_mark = _float_or_none(row.get("current_mark"))
        trailing_active = bool(row.get("trailing_activated") or row.get("profit_protection_taken") or row.get("trailing_stop"))
        canonical_stop = effective_stop if effective_stop is not None else reported_stop
        stop_matches_effective = (
            effective_stop is None
            or reported_stop is not None
            and abs(reported_stop - effective_stop) <= 1e-6
        )
        if not stop_matches_effective:
            mismatched.append(str(ticker))
        if trailing_active:
            trailing_active_count += 1
        if effective_stop is not None and entry_price is not None and effective_stop >= entry_price:
            protected_count += 1
        if hard_stop is not None and canonical_stop is not None and canonical_stop > hard_stop:
            stale_hard_stop_count += 1
        rows.append(
            {
                "ticker": str(ticker),
                "quantity": _round_or_none(_float_or_none(row.get("quantity"))),
                "entry_price": _round_or_none(entry_price),
                "current_mark": _round_or_none(current_mark),
                "hard_stop_price": _round_or_none(hard_stop),
                "effective_stop_price": _round_or_none(effective_stop),
                "stop_price": _round_or_none(reported_stop),
                "canonical_stop_price": _round_or_none(canonical_stop),
                "stop_price_source": row.get("stop_price_source"),
                "stop_matches_effective": stop_matches_effective,
                "trailing_activated": trailing_active,
                "profit_protection_taken": bool(row.get("profit_protection_taken")),
                "stop_lift_from_hard": (
                    _round_or_none(canonical_stop - hard_stop)
                    if canonical_stop is not None and hard_stop is not None
                    else None
                ),
                "mark_to_stop_gap_pct": (
                    round(current_mark / canonical_stop - 1.0, 6)
                    if current_mark is not None and canonical_stop is not None and canonical_stop > 0
                    else None
                ),
            }
        )
    return {
        "available": bool(rows),
        "source": "shadow_positions",
        "open_position_count": len(rows),
        "trailing_active_count": trailing_active_count,
        "profit_protected_count": protected_count,
        "stale_hard_stop_count": stale_hard_stop_count,
        "stop_price_mismatch_count": len(mismatched),
        "mismatched_tickers": mismatched,
        "positions": rows,
        "interpretation": (
            "stop_price matches effective_stop_price for all audited open positions."
            if not mismatched
            else "Some open positions report a stop_price that differs from effective_stop_price."
        ),
    }


def _benchmark_metrics(benchmark: str, equity_rows: list[dict[str, Any]]) -> dict[str, Any]:
    if len(equity_rows) < 1:
        return {"available": False, "benchmark": benchmark, "message": "No strategy dates available."}
    try:
        import yfinance as yf  # type: ignore[import-untyped]
    except Exception as exc:
        return {"available": False, "benchmark": benchmark, "message": f"yfinance unavailable: {exc}"}
    start = date.fromisoformat(str(equity_rows[0]["date"]))
    end = date.fromisoformat(str(equity_rows[-1]["date"])) + timedelta(days=1)
    try:
        frame = yf.download(benchmark, start=start.isoformat(), end=end.isoformat(), progress=False, auto_adjust=True)
    except Exception as exc:
        return {"available": False, "benchmark": benchmark, "message": f"benchmark download failed: {exc}"}
    if frame is None or frame.empty:
        return {"available": False, "benchmark": benchmark, "message": "benchmark download returned no rows."}
    close = frame["Close"]
    if hasattr(close, "columns"):
        close = close.iloc[:, 0]
    values = [float(value) for value in close.dropna().tolist()]
    if len(values) < 1:
        return {"available": False, "benchmark": benchmark, "message": "benchmark close series is empty."}
    total_return = values[-1] / values[0] - 1.0 if values[0] else 0.0
    return {
        "available": True,
        "benchmark": benchmark,
        "start_date": start.isoformat(),
        "end_date": equity_rows[-1]["date"],
        "total_return": round(total_return, 6),
        "start_close": round(values[0], 6),
        "end_close": round(values[-1], 6),
    }


def _run_quantstats(
    *,
    returns: list[dict[str, Any]],
    benchmark: str,
    output_dir: Path,
    title: str,
) -> dict[str, Any]:
    try:
        import pandas as pd  # type: ignore[import-untyped]
        import quantstats as qs  # type: ignore[import-untyped]
    except Exception as exc:
        return {
            "available": False,
            "html_report": None,
            "metrics_json": None,
            "message": f"QuantStats unavailable: {exc}",
        }
    series = pd.Series(
        [float(row["return"]) for row in returns],
        index=pd.to_datetime([row["date"] for row in returns]),
        name="phase13_shadow_live",
    )
    series = series.sort_index()
    if series.empty:
        return {
            "available": False,
            "html_report": None,
            "metrics_json": None,
            "message": "Return series is empty.",
        }
    html_path = output_dir / "phase13_quantstats_report.html"
    metrics_path = output_dir / "phase13_quantstats_metrics.json"
    try:
        metrics = qs.reports.metrics(series, benchmark=benchmark, mode="full", display=False)
        metrics_path.write_text(metrics.to_json(orient="split", date_format="iso"), encoding="utf-8")
        qs.reports.html(
            series,
            benchmark=benchmark,
            title=title,
            output=str(html_path),
            compounded=True,
            periods_per_year=252,
            match_dates=True,
        )
    except Exception as exc:
        return {
            "available": False,
            "html_report": None,
            "metrics_json": str(metrics_path) if metrics_path.exists() else None,
            "message": f"QuantStats report generation failed: {exc}",
        }
    return {
        "available": True,
        "html_report": str(html_path),
        "metrics_json": str(metrics_path),
        "message": "QuantStats report generated.",
    }


def _parse_timestamp(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    if "T" not in text:
        try:
            return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _parse_day(value: date | str | None) -> date | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _round_or_none(value: float | None, digits: int = 6) -> float | None:
    return None if value is None else round(value, digits)


def _sample_stdev(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / (len(values) - 1)
    return math.sqrt(variance)


def _max_drawdown(equity: list[float]) -> float:
    peak: float | None = None
    worst = 0.0
    for value in equity:
        peak = value if peak is None else max(peak, value)
        if peak and peak > 0:
            worst = min(worst, value / peak - 1.0)
    return worst
