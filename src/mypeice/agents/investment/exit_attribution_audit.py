from __future__ import annotations

import csv
import json
import math
import statistics
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Protocol

from mypeice.agents.investment.exit_engine import ExitEngine, ExitEngineConfig, ExitPosition


class PriceRangeProvider(Protocol):
    def get_price_range(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
    ) -> list[dict[str, Any]]: ...


@dataclass(frozen=True)
class ExitAuditEntry:
    ticker: str
    entry_date: str
    entry_price: float
    size_pct: float
    entry_rank: int | None = None
    exit_trigger: str | None = None
    exit_date: str | None = None
    exit_price: float | None = None
    benchmark_exit_price: float | None = None
    exit_reason: str | None = None
    position_role: str = "active_profit"
    event_type: str = "price_momentum"
    news_quality: str = "unknown"
    entry_state: str = "unknown"
    hold_days: int | None = None


def build_exit_attribution_audit(
    *,
    entries: list[dict[str, Any]],
    price_provider: PriceRangeProvider,
    benchmark: str,
    start_date: str,
    end_date: str,
    initial_capital: float | None = None,
    out_dir: str | Path | None = None,
) -> dict[str, Any]:
    normalized_entries = [_normalize_entry(row, initial_capital=initial_capital) for row in entries]
    policies = (
        "engine_exit",
        "fixed_3d_hold",
        "fixed_5d_hold",
        "fixed_10d_hold",
        "stop_loss_only",
        "no_dynamic_exit",
    )
    policy_rows = {
        policy: _evaluate_policy(
            normalized_entries,
            policy=policy,
            price_provider=price_provider,
            benchmark=benchmark,
            start_date=start_date,
            end_date=end_date,
        )
        for policy in policies
    }
    report = {
        "generated_from": "same_entry_exit_only_audit",
        "benchmark": benchmark.upper(),
        "date_range": {"start_date": start_date, "end_date": end_date},
        "entry_count": len(normalized_entries),
        "policies": {
            policy: _summarize_policy(rows, benchmark=benchmark.upper())
            for policy, rows in policy_rows.items()
        },
        "ranking": _rank_policies(policy_rows),
    }
    if out_dir is not None:
        _write_outputs(Path(out_dir), report, policy_rows)
    return report


def _normalize_entry(row: dict[str, Any], *, initial_capital: float | None) -> ExitAuditEntry:
    size_pct = _float_or_none(row.get("size_pct"))
    if size_pct is None:
        entry_value = _float_or_none(row.get("entry_value"))
        amount = _float_or_none(row.get("amount"))
        notional = entry_value if entry_value is not None else amount
        if notional is not None and initial_capital and initial_capital > 0:
            size_pct = notional / initial_capital
        else:
            size_pct = _float_or_none(row.get("weight")) or 0.0
    return ExitAuditEntry(
        ticker=str(row.get("ticker") or "").upper(),
        entry_date=str(row.get("entry_date") or row.get("date") or ""),
        entry_price=float(row.get("entry_price") or row.get("price") or 0.0),
        size_pct=float(size_pct or 0.0),
        entry_rank=_int_or_none(row.get("entry_rank")),
        exit_trigger=str(row.get("exit_trigger") or "") or None,
        exit_date=str(row.get("exit_date") or "") or None,
        exit_price=_float_or_none(row.get("exit_price")),
        benchmark_exit_price=_float_or_none(row.get("benchmark_exit_price")),
        exit_reason=str(row.get("exit_reason") or "") or None,
        position_role=str(row.get("position_role") or "active_profit"),
        event_type=str(row.get("event_type") or "price_momentum"),
        news_quality=str(row.get("news_quality") or "unknown"),
        entry_state=str(row.get("entry_state") or "unknown"),
        hold_days=_int_or_none(row.get("holding_days")),
    )


def _evaluate_policy(
    entries: list[ExitAuditEntry],
    *,
    policy: str,
    price_provider: PriceRangeProvider,
    benchmark: str,
    start_date: str,
    end_date: str,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for entry in entries:
        ticker_rows = _get_price_rows(price_provider, entry.ticker, entry.entry_date, end_date)
        bench_rows = _get_price_rows(price_provider, benchmark, entry.entry_date, end_date)
        if not ticker_rows:
            continue
        result = _simulate_exit(
            entry,
            policy=policy,
            ticker_rows=ticker_rows,
            bench_rows=bench_rows,
        )
        rows.append(result)
    return rows


def _simulate_exit(
    entry: ExitAuditEntry,
    *,
    policy: str,
    ticker_rows: list[dict[str, Any]],
    bench_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    entry_date = date.fromisoformat(entry.entry_date)
    prices = _sort_price_rows(ticker_rows)
    bench_prices = _sort_price_rows(bench_rows)
    entry_row = _first_on_or_after(prices, entry_date)
    bench_entry_row = _first_on_or_after(bench_prices, entry_date) if bench_prices else None
    if entry_row is None:
        return _result_row(entry, policy, math.nan, None, None, None, None, None)

    if policy == "engine_exit":
        return _simulate_engine_exit(entry, prices, bench_prices, bench_entry_row)

    if policy == "no_dynamic_exit":
        final_row = prices[-1]
        bench_final = bench_prices[-1] if bench_prices else None
        return _result_row(
            entry,
            policy,
            _return(float(entry_row["close"]), float(final_row["close"])),
            str(final_row["date"]),
            float(final_row["close"]),
            float(bench_entry_row["close"]) if bench_entry_row else None,
            float(bench_final["close"]) if bench_final else None,
            None,
        )

    if policy.startswith("fixed_") and policy.endswith("_hold"):
        hold_token = policy.removeprefix("fixed_").removesuffix("_hold")
        hold_days = int(hold_token.removesuffix("d"))
        exit_index = min(len(prices) - 1, _row_index(prices, entry_row) + hold_days)
        exit_row = prices[exit_index]
        bench_exit = bench_prices[min(len(bench_prices) - 1, exit_index)] if bench_prices else None
        return _result_row(
            entry,
            policy,
            _return(float(entry_row["close"]), float(exit_row["close"])),
            str(exit_row["date"]),
            float(exit_row["close"]),
            float(bench_entry_row["close"]) if bench_entry_row else None,
            float(bench_exit["close"]) if bench_exit else None,
            None,
        )

    if policy == "stop_loss_only":
        stop_price = float(entry.entry_price) * 0.90
        for row in prices[_row_index(prices, entry_row) :]:
            if float(row["low"]) <= stop_price:
                bench_exit = _bench_at_or_before(bench_prices, date.fromisoformat(str(row["date"])))
                return _result_row(
                    entry,
                    policy,
                    _return(float(entry_row["close"]), stop_price),
                    str(row["date"]),
                    stop_price,
                    float(bench_entry_row["close"]) if bench_entry_row else None,
                    float(bench_exit["close"]) if bench_exit else None,
                    "hard_stop",
                )
        final_row = prices[-1]
        bench_final = bench_prices[-1] if bench_prices else None
        return _result_row(
            entry,
            policy,
            _return(float(entry_row["close"]), float(final_row["close"])),
            str(final_row["date"]),
            float(final_row["close"]),
            float(bench_entry_row["close"]) if bench_entry_row else None,
            float(bench_final["close"]) if bench_final else None,
            "fixed_window",
        )

    raise ValueError(f"Unknown policy: {policy}")


def _simulate_engine_exit(
    entry: ExitAuditEntry,
    prices: list[dict[str, Any]],
    bench_prices: list[dict[str, Any]],
    bench_entry_row: dict[str, Any] | None,
) -> dict[str, Any]:
    engine = ExitEngine(ExitEngineConfig())
    entry_date = date.fromisoformat(entry.entry_date)
    entry_row = _first_on_or_after(prices, entry_date)
    assert entry_row is not None
    entry_idx = _row_index(prices, entry_row)
    existing_stop: float | None = None
    profit_protection_taken = False
    position = ExitPosition(
        ticker=entry.ticker,
        entry_date=entry_date,
        entry_price=float(entry_row["close"]),
        shares=1.0,
        event_type=entry.event_type,
        news_quality=entry.news_quality,
        entry_state=entry.entry_state,
        position_role=entry.position_role,
        max_holding_days=60,
    )
    for idx in range(entry_idx, len(prices)):
        row = prices[idx]
        current_date = date.fromisoformat(str(row["date"]))
        path_so_far = prices[entry_idx : idx + 1]
        bench_so_far = [b for b in bench_prices if date.fromisoformat(str(b["date"])) <= current_date]
        decision = engine.evaluate(
            position,
            price_path=path_so_far,
            benchmark_path=bench_so_far,
            existing_stop=existing_stop,
            profit_protection_taken=profit_protection_taken,
        )
        if decision.new_stop is not None:
            existing_stop = decision.new_stop
        if decision.trigger == "profit_protection":
            profit_protection_taken = True
            continue
        if decision.decision in {"sell", "time_exit"}:
            bench_exit = _bench_at_or_before(bench_prices, current_date)
            return _result_row(
                entry,
                "engine_exit",
                _return(float(entry_row["close"]), float(row["close"])),
                str(row["date"]),
                float(row["close"]),
                float(bench_entry_row["close"]) if bench_entry_row else None,
                float(bench_exit["close"]) if bench_exit else None,
                decision.trigger,
            )
    final_row = prices[-1]
    bench_final = bench_prices[-1] if bench_prices else None
    return _result_row(
        entry,
        "engine_exit",
        _return(float(entry_row["close"]), float(final_row["close"])),
        str(final_row["date"]),
        float(final_row["close"]),
        float(bench_entry_row["close"]) if bench_entry_row else None,
        float(bench_final["close"]) if bench_final else None,
        "max_holding_exit",
    )


def _result_row(
    entry: ExitAuditEntry,
    policy: str,
    trade_return: float,
    exit_date: str | None,
    exit_price: float | None,
    benchmark_entry_price: float | None,
    benchmark_exit_price: float | None,
    exit_trigger: str | None,
) -> dict[str, Any]:
    benchmark_return = None
    alpha = None
    if benchmark_entry_price is not None and benchmark_exit_price is not None:
        benchmark_return = _return(benchmark_entry_price, benchmark_exit_price)
        alpha = trade_return - benchmark_return
    return {
        "policy": policy,
        "ticker": entry.ticker,
        "entry_date": entry.entry_date,
        "entry_price": round(entry.entry_price, 4),
        "exit_date": exit_date,
        "exit_price": round(exit_price, 4) if exit_price is not None else None,
        "benchmark_entry_price": round(benchmark_entry_price, 4) if benchmark_entry_price is not None else None,
        "benchmark_exit_price": round(benchmark_exit_price, 4) if benchmark_exit_price is not None else None,
        "trade_return": round(trade_return, 6) if not math.isnan(trade_return) else None,
        "benchmark_return": round(benchmark_return, 6) if benchmark_return is not None else None,
        "alpha": round(alpha, 6) if alpha is not None else None,
        "exit_trigger": exit_trigger,
        "entry_rank": entry.entry_rank,
        "size_pct": round(entry.size_pct, 4),
    }


def _summarize_policy(rows: list[dict[str, Any]], *, benchmark: str) -> dict[str, Any]:
    trade_returns = [float(r["trade_return"]) for r in rows if r.get("trade_return") is not None]
    alphas = [float(r["alpha"]) for r in rows if r.get("alpha") is not None]
    wins = [r for r in rows if (r.get("trade_return") or 0.0) > 0.0]
    losses = [r for r in rows if (r.get("trade_return") or 0.0) < 0.0]
    exposure_days = _avg(
        [
            (_days_between(r["entry_date"], r["exit_date"]) if r.get("exit_date") else 0)
            for r in rows
        ]
    )
    capital_turnover = _sum(float(r.get("size_pct") or 0.0) for r in rows)
    return {
        "benchmark": benchmark,
        "trade_count": len(rows),
        "mean_alpha": round(_avg(alphas), 6),
        "median_alpha": round(_median(alphas), 6),
        "avg_win": round(_avg([float(r["trade_return"]) for r in wins if r.get("trade_return") is not None]), 6),
        "avg_loss": round(_avg([float(r["trade_return"]) for r in losses if r.get("trade_return") is not None]), 6),
        "profit_factor": round(_profit_factor(rows), 6),
        "max_loss": round(min(trade_returns), 6) if trade_returns else None,
        "max_dd": round(_max_drawdown(trade_returns), 6),
        "exposure_days": round(exposure_days, 2),
        "capital_turnover": round(capital_turnover, 4),
        "win_rate": round(len(wins) / len(rows), 4) if rows else 0.0,
    }


def _rank_policies(policy_rows: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    ranking = []
    for policy, rows in policy_rows.items():
        summary = _summarize_policy(rows, benchmark="")
        ranking.append(
            {
                "policy": policy,
                "mean_alpha": summary["mean_alpha"],
                "max_dd": summary["max_dd"],
                "trade_count": summary["trade_count"],
            }
        )
    return sorted(ranking, key=lambda r: (r["mean_alpha"], -r["max_dd"]), reverse=True)


def _write_outputs(out_dir: Path, report: dict[str, Any], policy_rows: dict[str, list[dict[str, Any]]]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "exit_attribution_audit.json").write_text(json.dumps(report, indent=2, sort_keys=True))
    for policy, rows in policy_rows.items():
        with (out_dir / f"exit_attribution_{policy}.csv").open("w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else ["policy"])
            writer.writeheader()
            writer.writerows(rows)


def _get_price_rows(provider: PriceRangeProvider, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
    return provider.get_price_range(ticker, start_date, end_date) or []


def _sort_price_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda row: str(row.get("date") or ""))


def _first_on_or_after(rows: list[dict[str, Any]], as_of: date) -> dict[str, Any] | None:
    for row in rows:
        try:
            if date.fromisoformat(str(row["date"])) >= as_of:
                return row
        except Exception:
            continue
    return None


def _bench_at_or_before(rows: list[dict[str, Any]], as_of: date) -> dict[str, Any] | None:
    best = None
    for row in rows:
        try:
            row_date = date.fromisoformat(str(row["date"]))
        except Exception:
            continue
        if row_date <= as_of:
            best = row
        else:
            break
    return best


def _row_index(rows: list[dict[str, Any]], row: dict[str, Any]) -> int:
    for idx, candidate in enumerate(rows):
        if candidate is row:
            return idx
    target = str(row.get("date") or "")
    for idx, candidate in enumerate(rows):
        if str(candidate.get("date") or "") == target:
            return idx
    raise ValueError("row not found")


def _days_between(start: str, end: str | None) -> int:
    if not end:
        return 0
    try:
        return (date.fromisoformat(end) - date.fromisoformat(start)).days
    except Exception:
        return 0


def _profit_factor(rows: list[dict[str, Any]]) -> float:
    gains = sum(float(r["trade_return"]) for r in rows if (r.get("trade_return") or 0.0) > 0.0)
    losses = abs(sum(float(r["trade_return"]) for r in rows if (r.get("trade_return") or 0.0) < 0.0))
    if losses == 0.0:
        return float("inf") if gains > 0.0 else 0.0
    return gains / losses


def _max_drawdown(returns: list[float]) -> float:
    if not returns:
        return 0.0
    equity = 1.0
    peak = 1.0
    worst = 0.0
    for value in returns:
        equity *= 1.0 + value
        peak = max(peak, equity)
        if peak > 0:
            worst = min(worst, (equity - peak) / peak)
    return worst


def _avg(values: list[float]) -> float:
    return statistics.mean(values) if values else 0.0


def _median(values: list[float]) -> float:
    return statistics.median(values) if values else 0.0


def _sum(values: Any) -> float:
    return float(sum(values))


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None


def _int_or_none(value: Any) -> int | None:
    try:
        if value is None:
            return None
        return int(value)
    except Exception:
        return None


def _return(start: float, end: float) -> float:
    if start == 0:
        return 0.0
    return (end - start) / start
