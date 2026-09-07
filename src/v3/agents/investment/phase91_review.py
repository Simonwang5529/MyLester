from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except Exception:
            continue
        if isinstance(payload, dict):
            rows.append(payload)
    return rows


def _read_csv(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def _index_by_date(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(row.get("date") or row.get("asof_date")): row for row in rows}


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _action_rank(action: str) -> int:
    order = {"BUY": 0, "SELL": 1, "REBALANCE": 2, "HOLD": 3, "BLOCKED": 4}
    return order.get(str(action).upper(), 9)


def _daily_trade_blotter(
    *,
    trade_ledger: list[dict[str, Any]],
    paper_orders: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if trade_ledger:
        for row in trade_ledger:
            action = str(row.get("action") or "").upper()
            old_weight = _as_float(row.get("old_weight"))
            new_weight = _as_float(row.get("new_weight"))
            weight_change = _as_float(row.get("weight_change"), new_weight - old_weight)
            rows.append(
                {
                    "date": row.get("date") or "",
                    "ticker": row.get("ticker") or "",
                    "action": action,
                    "old_weight": old_weight,
                    "new_weight": new_weight,
                    "weight_change": weight_change,
                    "shares_change": _as_float(row.get("shares_change")),
                    "price": _as_float(row.get("price")),
                    "notional_change": _as_float(row.get("notional_change")),
                    "portfolio_nav": _as_float(row.get("portfolio_nav")),
                    "risk_state": row.get("risk_state") or "",
                    "reason": row.get("reason") or "",
                    "blocked": "orders_blocked" in str(row.get("constraint_flags") or ""),
                }
            )
    else:
        for row in paper_orders:
            rows.append(
                {
                    "date": row.get("date") or "",
                    "ticker": row.get("ticker") or "",
                    "action": row.get("shadow_action") or "",
                    "old_weight": None,
                    "new_weight": _as_float(row.get("target_weight")),
                    "weight_change": None,
                    "shares_change": None,
                    "price": None,
                    "notional_change": None,
                    "portfolio_nav": None,
                    "risk_state": "",
                    "reason": row.get("block_reason") or "",
                    "blocked": row.get("blocked") or "",
                }
            )
    return sorted(rows, key=lambda row: (str(row.get("date")), _action_rank(str(row.get("action"))), str(row.get("ticker"))))


def _current_positions(position_history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    latest_by_ticker: dict[str, dict[str, Any]] = {}
    for row in position_history:
        ticker = str(row.get("ticker") or "")
        if not ticker:
            continue
        current = latest_by_ticker.get(ticker)
        if current is None or str(row.get("date") or "") >= str(current.get("date") or ""):
            latest_by_ticker[ticker] = row
    return sorted(
        latest_by_ticker.values(),
        key=lambda row: _as_float(row.get("market_value")),
        reverse=True,
    )


def _trade_summary(daily_trade_blotter: list[dict[str, Any]], current_positions: list[dict[str, Any]]) -> dict[str, Any]:
    action_counts: dict[str, int] = {}
    for row in daily_trade_blotter:
        action = str(row.get("action") or "UNKNOWN").upper()
        action_counts[action] = action_counts.get(action, 0) + 1
    buy_rows = [row for row in daily_trade_blotter if str(row.get("action")).upper() == "BUY"]
    sell_rows = [row for row in daily_trade_blotter if str(row.get("action")).upper() == "SELL"]
    latest_date = max((str(row.get("date") or "") for row in daily_trade_blotter), default="")
    latest_rows = [row for row in daily_trade_blotter if row.get("date") == latest_date]
    latest_material = [
        row
        for row in latest_rows
        if str(row.get("action")).upper() in {"BUY", "SELL", "REBALANCE", "BLOCKED"}
        and abs(_as_float(row.get("weight_change"))) > 1e-6
    ]
    return {
        "latest_date": latest_date,
        "action_counts": action_counts,
        "total_buy_orders": len(buy_rows),
        "total_sell_orders": len(sell_rows),
        "current_position_count": len([row for row in current_positions if _as_float(row.get("weight")) > 0]),
        "latest_material_trades": latest_material[:50],
        "top_current_positions": current_positions[:24],
    }


def build_phase91_review_bundle(repo_root: Path) -> dict[str, Any]:
    theme_root = repo_root / "mypeice_theme_engine"
    reports = theme_root / "reports"
    outputs = theme_root / "outputs"

    benchmark = _read_json(reports / "phase91_benchmark_accounts.json")
    random_baseline = _read_json(reports / "phase91_random_baseline.json")
    attribution = _read_json(reports / "phase91_extended_alpha_attribution.json")
    deviation = _read_json(reports / "phase9_daily_deviation_report.json")
    graduation = _read_json(reports / "phase9_graduation_dashboard.json")
    ledger = _read_jsonl(reports / "phase9_daily_paper_ledger.jsonl")

    paper_state = _read_csv(outputs / "phase82_daily_paper_state.csv")
    paper_orders = _read_csv(outputs / "phase82_daily_paper_orders.csv")
    paper_pnl = _read_csv(outputs / "phase82_daily_paper_pnl.csv")
    risk_events = _read_csv(outputs / "phase82_risk_event_log.csv")
    trade_ledger = _read_csv(repo_root / "phase85_trade_ledger.csv")
    position_history = _read_csv(repo_root / "phase85_position_history.csv")
    pnl_attribution = _read_csv(repo_root / "phase85_pnl_attribution.csv")
    decision_traces = _read_jsonl(repo_root / "phase85_decision_trace.jsonl")
    daily_trade_blotter = _daily_trade_blotter(
        trade_ledger=trade_ledger,
        paper_orders=paper_orders,
    )
    current_positions = _current_positions(position_history)
    trade_summary = _trade_summary(daily_trade_blotter, current_positions)

    benchmark_daily = benchmark.get("daily") if isinstance(benchmark.get("daily"), dict) else {}
    state_by_date = _index_by_date(paper_state)
    pnl_by_date = _index_by_date(paper_pnl)
    risk_by_date: dict[str, list[dict[str, Any]]] = {}
    for row in risk_events:
        risk_by_date.setdefault(str(row.get("date") or ""), []).append(row)

    daily_comparison: list[dict[str, Any]] = []
    for date_key in sorted(set(state_by_date) | set(pnl_by_date) | set(benchmark_daily)):
        state = state_by_date.get(date_key, {})
        pnl = pnl_by_date.get(date_key, {})
        bench = benchmark_daily.get(date_key, {}) if isinstance(benchmark_daily, dict) else {}
        daily_comparison.append(
            {
                "date": date_key,
                "primary_nav": _as_float(bench.get("primary_nav"), _as_float(pnl.get("paper_nav"))),
                "qqq_nav": _as_float(bench.get("qqq_nav")),
                "soxx_nav": _as_float(bench.get("soxx_nav")),
                "theme_nav": _as_float(bench.get("theme_nav")),
                "paper_daily_return_pct": _as_float(pnl.get("paper_daily_return_pct")),
                "paper_total_return_pct": _as_float(pnl.get("paper_total_return_pct")),
                "target_exposure": _as_float(state.get("target_exposure")),
                "cash_weight": _as_float(state.get("cash_weight")),
                "risk_state": state.get("risk_state") or "",
                "orders_blocked": state.get("orders_blocked") or "",
                "block_reason": state.get("block_reason") or "",
                "risk_events": "; ".join(row.get("description") or "" for row in risk_by_date.get(date_key, [])),
            }
        )

    summary = {
        "asof_date": benchmark.get("asof_date") or (daily_comparison[-1]["date"] if daily_comparison else None),
        "proof_status": "ALPHA_NOT_PROVEN",
        "primary_return": (benchmark.get("summary") or {}).get("primary_return"),
        "qqq_return": (benchmark.get("summary") or {}).get("qqq_return"),
        "soxx_return": (benchmark.get("summary") or {}).get("soxx_return"),
        "theme_return": (benchmark.get("summary") or {}).get("theme_return"),
        "random_mean": random_baseline.get("random_mean"),
        "random_p95": random_baseline.get("random_p95"),
        "random_p99": random_baseline.get("random_p99"),
        "primary_vs_random_p95": random_baseline.get("primary_vs_random_p95"),
        "deviation_verdict": deviation.get("final_verdict"),
        "graduation_verdict": graduation.get("graduation_verdict"),
        "paper_days": len(daily_comparison),
        "order_rows": len(paper_orders),
        "trade_rows": len(trade_ledger),
        "position_rows": len(position_history),
        "risk_event_rows": len(risk_events),
        "latest_material_trade_count": len(trade_summary["latest_material_trades"]),
        "current_position_count": trade_summary["current_position_count"],
    }
    if all(summary.get(key) is not None for key in ("primary_return", "qqq_return", "soxx_return", "theme_return", "random_p95")):
        primary = _as_float(summary["primary_return"])
        summary["proof_status"] = (
            "ALPHA_EVIDENCE_POSITIVE"
            if primary > _as_float(summary["qqq_return"])
            and primary > _as_float(summary["soxx_return"])
            and primary > _as_float(summary["theme_return"])
            and primary > _as_float(summary["random_p95"])
            else "ALPHA_NOT_PROVEN"
        )

    return {
        "summary": summary,
        "benchmark_accounts": benchmark,
        "random_baseline": random_baseline,
        "extended_attribution": attribution,
        "deviation_report": deviation,
        "graduation_dashboard": graduation,
        "daily_comparison": daily_comparison,
        "trade_summary": trade_summary,
        "daily_trade_blotter": daily_trade_blotter,
        "current_positions": current_positions,
        "paper_ledger": ledger,
        "paper_state": paper_state,
        "paper_orders": paper_orders,
        "paper_pnl": paper_pnl,
        "risk_events": risk_events,
        "trade_ledger": trade_ledger,
        "position_history": position_history,
        "pnl_attribution": pnl_attribution,
        "decision_traces": decision_traces,
    }
