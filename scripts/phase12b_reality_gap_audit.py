#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from datetime import date, datetime, timedelta, timezone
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

OUT_REPORT = "phase12b_reality_gap_report.json"
OUT_SUMMARY = "phase12b_reality_gap_summary.md"
OUT_COST = "phase12b_transaction_cost_results.csv"
OUT_DELAY = "phase12b_entry_delay_results.csv"
OUT_CAPACITY = "phase12b_capacity_results.csv"
OUT_LOOKAHEAD = "phase12b_lookahead_audit.csv"
OUT_SHADOW_LIVE = "phase12_shadow_live_log.csv"

COST_BPS = [0, 5, 10, 20, 50]
CAPACITY_DOLLARS = [1_000, 10_000, 50_000, 100_000]
ROUND_TRIP_MULTIPLIER = 2.0


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Phase 12B reality-gap audit.")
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
    report = write_phase12b_reality_gap_outputs(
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


def build_phase12b_reality_gap_audit(
    rows: list[dict[str, Any]],
    *,
    initial_capital: float = 100_000.0,
    min_periods: int = 30,
) -> dict[str, Any]:
    baseline = build_phase12_shadow_portfolio_replay(
        rows,
        initial_capital=initial_capital,
        min_periods=min_periods,
    )
    transaction_cost_results = _transaction_cost_results(rows, baseline=baseline, initial_capital=initial_capital, min_periods=min_periods)
    entry_delay_results = _entry_delay_results(rows, initial_capital=initial_capital, min_periods=min_periods)
    capacity_results = _capacity_results(rows, initial_capital=initial_capital, min_periods=min_periods)
    lookahead = _lookahead_audit(rows)
    final_verdict = _final_verdict(
        baseline,
        transaction_cost_results=transaction_cost_results,
        entry_delay_results=entry_delay_results,
        lookahead=lookahead,
    )
    return {
        "generated_from": "phase12b_reality_gap_audit",
        "objective": "Estimate how much of Phase 12 portfolio performance survives transaction costs, entry delay, capacity pressure, and ADD_ALLOWED lookahead checks.",
        "baseline_phase12": baseline,
        "transaction_cost_results": transaction_cost_results,
        "entry_delay_results": entry_delay_results,
        "capacity_results": capacity_results,
        "lookahead_audit": lookahead,
        "shadow_live": {
            "status": "initialized_log_only",
            "horizon_days": 30,
            "trading_enabled": False,
            "required_daily_fields": _shadow_live_headers(),
        },
        "guardrails": {
            "discovery_frozen": True,
            "flow_recovery_momentum_rs_frozen": True,
            "momentum_rs_flow_scoring_modified": False,
            "new_alpha_research_added": False,
            "broker_connected": False,
            "auto_ordering_enabled": False,
        },
        "final_verdict": final_verdict,
    }


def write_phase12b_reality_gap_outputs(
    rows: list[dict[str, Any]],
    *,
    out_dir: str | Path,
    initial_capital: float = 100_000.0,
    min_periods: int = 30,
) -> dict[str, Any]:
    output_dir = Path(out_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    report = build_phase12b_reality_gap_audit(
        rows,
        initial_capital=initial_capital,
        min_periods=min_periods,
    )
    (output_dir / OUT_REPORT).write_text(json.dumps(report, indent=2))
    (output_dir / OUT_SUMMARY).write_text(_summary_markdown(report))
    _write_csv(output_dir / OUT_COST, _cost_csv_rows(report))
    _write_csv(output_dir / OUT_DELAY, _delay_csv_rows(report))
    _write_csv(output_dir / OUT_CAPACITY, _capacity_csv_rows(report))
    _write_csv(output_dir / OUT_LOOKAHEAD, [report["lookahead_audit"]])
    _write_shadow_live_template(output_dir / OUT_SHADOW_LIVE)
    return report


def enrich_entry_delay_fields(
    rows: list[dict[str, Any]],
    *,
    price_provider: Any,
    replay: dict[str, Any],
) -> list[dict[str, Any]]:
    config = replay.get("config") or {}
    start_date = str(config.get("start_date") or "")
    end_date = str(config.get("end_date") or "")
    cache: dict[str, list[dict[str, Any]]] = {}
    enriched = []
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        as_of = str(row.get("date") or "")
        updated = dict(row)
        metrics = _delay_metrics_from_prices(
            ticker,
            as_of,
            price_provider=price_provider,
            price_cache=cache,
            start_date=start_date,
            end_date=end_date,
        )
        updated.update({key: value for key, value in metrics.items() if value is not None})
        enriched.append(updated)
    return enriched


def _transaction_cost_results(
    rows: list[dict[str, Any]],
    *,
    baseline: dict[str, Any],
    initial_capital: float,
    min_periods: int,
) -> dict[str, dict[str, Any]]:
    output: dict[str, dict[str, Any]] = {version: {} for version in VERSIONS}
    for bps in COST_BPS:
        adjusted = [_apply_transaction_cost(row, bps) for row in rows]
        report = build_phase12_shadow_portfolio_replay(
            adjusted,
            initial_capital=initial_capital,
            min_periods=min_periods,
        )
        for version in VERSIONS:
            payload = _compact_metrics(report["versions"][version]["metrics"])
            base_return = baseline["versions"][version]["metrics"].get("total_return")
            payload["return_retention"] = _ratio(payload.get("total_return"), base_return)
            payload["cost_bps"] = bps
            output[version][f"{bps}bps"] = payload
    return output


def _entry_delay_results(
    rows: list[dict[str, Any]],
    *,
    initial_capital: float,
    min_periods: int,
) -> dict[str, Any]:
    scenarios = {
        "same_day_close": rows,
        "t1_open": [_with_delay_fields(row, "t1_open") for row in rows],
        "t1_close": [_with_delay_fields(row, "t1_close") for row in rows],
    }
    return {
        name: build_phase12_shadow_portfolio_replay(
            scenario_rows,
            initial_capital=initial_capital,
            min_periods=min_periods,
        )
        for name, scenario_rows in scenarios.items()
    }


def _capacity_results(
    rows: list[dict[str, Any]],
    *,
    initial_capital: float,
    min_periods: int,
) -> dict[str, dict[str, Any]]:
    output: dict[str, dict[str, Any]] = {}
    for capital in CAPACITY_DOLLARS:
        adjusted = [_apply_capacity_impact(row, capital) for row in rows]
        report = build_phase12_shadow_portfolio_replay(
            adjusted,
            initial_capital=float(capital),
            min_periods=min_periods,
        )
        output[str(capital)] = {}
        for version in VERSIONS:
            metrics = _compact_metrics(report["versions"][version]["metrics"])
            metrics["capacity_penalty_trade_count"] = sum(
                1 for trade in report["versions"][version]["trades"] if _float(trade.get("capacity_impact_bps")) > 0
            )
            metrics["capacity_dollars"] = capital
            output[str(capital)][version] = metrics
    return output


def _lookahead_audit(rows: list[dict[str, Any]]) -> dict[str, Any]:
    actionable = [row for row in rows if row.get("short_horizon_state") == "ACTIONABLE_SMALL_TRADE"]
    add_rows = [row for row in actionable if str(row.get("small_trade_upgrade_state") or "") == "ADD_ALLOWED"]
    non_add = [row for row in actionable if str(row.get("small_trade_upgrade_state") or "") != "ADD_ALLOWED"]
    same_day_add_violations = sum(1 for row in actionable if bool(row.get("same_day_add_allowed")))
    missing_components = sum(
        1
        for row in add_rows
        if row.get("small_trade_upgrade_state") == "ADD_ALLOWED"
        and not _has_followthrough_source_fields(row)
    )
    verdict = "ADD_ALLOWED_POINT_IN_TIME_PASS" if same_day_add_violations == 0 else "ADD_ALLOWED_NEEDS_SOURCE_AUDIT"
    if missing_components:
        verdict = "ADD_ALLOWED_NEEDS_SOURCE_AUDIT"
    return {
        "add_allowed_count": len(add_rows),
        "non_add_actionable_count": len(non_add),
        "add_allowed_3d_alpha": _mean([_float(row.get("forward_3d")) for row in add_rows]),
        "non_add_3d_alpha": _mean([_float(row.get("forward_3d")) for row in non_add]),
        "add_allowed_hit_rate": _hit_rate([_float(row.get("forward_3d")) for row in add_rows]),
        "non_add_hit_rate": _hit_rate([_float(row.get("forward_3d")) for row in non_add]),
        "same_day_add_allowed_violation_count": same_day_add_violations,
        "missing_followthrough_source_field_count": missing_components,
        "required_followthrough_semantics": "positive 1D or 3D performance + positive RS + positive Flow + no risk violation",
        "lookahead_verdict": verdict,
    }


def _apply_transaction_cost(row: dict[str, Any], bps: int) -> dict[str, Any]:
    cost = ROUND_TRIP_MULTIPLIER * bps / 10_000.0
    adjusted = dict(row)
    for key in ("forward_1d", "forward_3d", "mfe"):
        if adjusted.get(key) is not None:
            adjusted[key] = round(_float(adjusted.get(key)) - cost, 6)
    if adjusted.get("mae") is not None:
        adjusted["mae"] = round(_float(adjusted.get("mae")) - cost, 6)
    adjusted["transaction_cost_bps"] = bps
    return adjusted


def _with_delay_fields(row: dict[str, Any], prefix: str) -> dict[str, Any]:
    adjusted = dict(row)
    for source, target in (
        (f"{prefix}_forward_3d", "forward_3d"),
        (f"{prefix}_mae", "mae"),
        (f"{prefix}_mfe", "mfe"),
    ):
        if adjusted.get(source) is not None:
            adjusted[target] = adjusted[source]
    adjusted["entry_delay_model"] = prefix
    return adjusted


def _apply_capacity_impact(row: dict[str, Any], capital: int) -> dict[str, Any]:
    adjusted = dict(row)
    adv = _float(row.get("avg_dollar_volume"), default=0.0)
    if adv <= 0:
        adv = _liquidity_score_to_adv(row.get("liquidity_score"))
    expected_notional = capital / max(1, int(VERSIONS["top3_equal_weight"]["topn"]))
    participation = expected_notional / adv if adv > 0 else 0.0
    impact_bps = max(0.0, (participation - 0.01) * 10_000.0 * 0.25)
    impact = impact_bps / 10_000.0
    for key in ("forward_1d", "forward_3d", "mfe"):
        if adjusted.get(key) is not None:
            adjusted[key] = round(_float(adjusted.get(key)) - impact, 6)
    if adjusted.get("mae") is not None:
        adjusted["mae"] = round(_float(adjusted.get("mae")) - impact, 6)
    adjusted["capacity_dollars"] = capital
    adjusted["capacity_impact_bps"] = round(impact_bps, 6)
    return adjusted


def _delay_metrics_from_prices(
    ticker: str,
    as_of: str,
    *,
    price_provider: Any,
    price_cache: dict[str, list[dict[str, Any]]],
    start_date: str,
    end_date: str,
) -> dict[str, Any]:
    rows = _price_rows(ticker, as_of, price_provider=price_provider, price_cache=price_cache, start_date=start_date, end_date=end_date)
    idx = None
    for i, row in enumerate(rows):
        if str(row.get("date") or "") <= as_of:
            idx = i
    if idx is None or idx + 4 >= len(rows):
        return {}
    result: dict[str, Any] = {}
    for prefix, entry_offset, entry_field in (("t1_open", 1, "open"), ("t1_close", 1, "close")):
        entry = _float(rows[idx + entry_offset].get(entry_field), default=0.0)
        exit_close = _float(rows[idx + entry_offset + 3].get("close"), default=0.0)
        if entry <= 0 or exit_close <= 0:
            continue
        path = rows[idx + entry_offset + 1 : idx + entry_offset + 4]
        highs = [_float(row.get("high"), default=0.0) for row in path if _float(row.get("high"), default=0.0) > 0]
        lows = [_float(row.get("low"), default=0.0) for row in path if _float(row.get("low"), default=0.0) > 0]
        result[f"{prefix}_forward_3d"] = round(exit_close / entry - 1.0, 6)
        result[f"{prefix}_mfe"] = round(max(highs) / entry - 1.0, 6) if highs else None
        result[f"{prefix}_mae"] = round(min(lows) / entry - 1.0, 6) if lows else None
    trailing = rows[max(0, idx - 19) : idx + 1]
    dollar_volume = [
        _float(row.get("close"), default=0.0) * _float(row.get("volume"), default=0.0)
        for row in trailing
        if _float(row.get("close"), default=0.0) > 0 and _float(row.get("volume"), default=0.0) > 0
    ]
    if dollar_volume:
        result["avg_dollar_volume"] = round(statistics.mean(dollar_volume), 2)
    return result


def _price_rows(
    ticker: str,
    as_of: str,
    *,
    price_provider: Any,
    price_cache: dict[str, list[dict[str, Any]]],
    start_date: str,
    end_date: str,
) -> list[dict[str, Any]]:
    if ticker in price_cache:
        return price_cache[ticker]
    try:
        start_base = date.fromisoformat(start_date) if start_date else date.fromisoformat(as_of)
        end_base = date.fromisoformat(end_date) if end_date else date.fromisoformat(as_of)
        today = datetime.now(timezone.utc).date()
        start = (start_base - timedelta(days=5)).isoformat()
        end = min(end_base + timedelta(days=45), today).isoformat()
        rows = price_provider.get_price_range(ticker, start, end)
    except Exception:
        rows = []
    price_cache[ticker] = sorted(rows, key=lambda row: str(row.get("date") or ""))
    return price_cache[ticker]


def _has_followthrough_source_fields(row: dict[str, Any]) -> bool:
    components = row.get("short_horizon_components")
    return bool(components) or row.get("forward_1d") is not None or row.get("forward_3d") is not None


def _compact_metrics(metrics: dict[str, Any]) -> dict[str, Any]:
    keys = ["total_return", "CAGR", "max_drawdown", "sharpe", "win_rate", "profit_factor", "turnover", "trade_count", "period_count"]
    return {key: metrics.get(key) for key in keys}


def _final_verdict(
    baseline: dict[str, Any],
    *,
    transaction_cost_results: dict[str, dict[str, Any]],
    entry_delay_results: dict[str, Any],
    lookahead: dict[str, Any],
) -> str:
    base_top3 = baseline["versions"]["top3_equal_weight"]["metrics"]
    cost50 = transaction_cost_results["top3_equal_weight"]["50bps"]
    delay_close = entry_delay_results["t1_close"]["versions"]["top3_equal_weight"]["metrics"]
    if lookahead["lookahead_verdict"] != "ADD_ALLOWED_POINT_IN_TIME_PASS":
        return "PHASE12B_REALITY_GAP_PARTIAL"
    if (cost50.get("total_return") or 0.0) > 0 and (delay_close.get("total_return") or 0.0) > 0:
        if (cost50.get("max_drawdown") or -1.0) >= (base_top3.get("max_drawdown") or -1.0) - 0.20:
            return "PHASE12B_REALITY_GAP_PASS"
    return "PHASE12B_REALITY_GAP_PARTIAL"


def _summary_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase 12B Reality Gap Audit",
        "",
        f"Final verdict: `{report['final_verdict']}`",
        "",
        "## Transaction Cost Stress",
        "| Version | 0bps | 5bps | 10bps | 20bps | 50bps |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for version, rows in report["transaction_cost_results"].items():
        lines.append(
            f"| {version} | "
            + " | ".join(_fmt_pct(rows[f"{bps}bps"].get("total_return")) for bps in COST_BPS)
            + " |"
        )
    lines.extend(["", "## Entry Delay", "| Scenario | Top1 Return | Top3 Return |", "|---|---:|---:|"])
    for scenario, payload in report["entry_delay_results"].items():
        lines.append(
            f"| {scenario} | {_fmt_pct(payload['versions']['top1_only']['metrics'].get('total_return'))} | "
            f"{_fmt_pct(payload['versions']['top3_equal_weight']['metrics'].get('total_return'))} |"
        )
    lines.extend([
        "",
        "## Lookahead",
        f"- ADD_ALLOWED verdict: `{report['lookahead_audit']['lookahead_verdict']}`",
        f"- Same-day add violations: `{report['lookahead_audit']['same_day_add_allowed_violation_count']}`",
        "",
        "Shadow-live log initialized only. No broker connection and no automatic trading.",
    ])
    return "\n".join(lines)


def _cost_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"version": version, "cost_bucket": bucket, **metrics}
        for version, buckets in report["transaction_cost_results"].items()
        for bucket, metrics in buckets.items()
    ]


def _delay_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for scenario, payload in report["entry_delay_results"].items():
        for version, version_payload in payload["versions"].items():
            rows.append({"scenario": scenario, "version": version, **_compact_metrics(version_payload["metrics"])})
    return rows


def _capacity_csv_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"capacity": capacity, "version": version, **metrics}
        for capacity, versions in report["capacity_results"].items()
        for version, metrics in versions.items()
    ]


def _write_shadow_live_template(path: Path) -> None:
    if path.exists() and path.stat().st_size > 0:
        return
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=_shadow_live_headers())
        writer.writeheader()


def _shadow_live_headers() -> list[str]:
    return [
        "date",
        "ticker",
        "actionable",
        "short_horizon_score",
        "risk_bucket",
        "add_allowed",
        "same_day_add_allowed",
        "initial_tranche_multiplier",
        "protocol_name",
        "observed_entry_price",
        "realized_forward_1d",
        "realized_forward_3d",
        "mae_3d",
        "mfe_3d",
        "notes",
    ]


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("")
        return
    fieldnames = sorted({key for row in rows for key in row})
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _liquidity_score_to_adv(value: Any) -> float:
    score = max(0.0, min(100.0, _float(value, default=50.0)))
    return 100_000 + score / 100.0 * 20_000_000


def _float(value: Any, *, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except Exception:
        return default


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def _hit_rate(values: list[float]) -> float | None:
    return round(sum(1 for value in values if value > 0) / len(values), 6) if values else None


def _ratio(left: Any, right: Any) -> float | None:
    denominator = _float(right)
    if denominator == 0:
        return None
    return round(_float(left) / denominator, 6)


def _fmt_pct(value: Any) -> str:
    if value is None:
        return ""
    return f"{_float(value) * 100:.2f}%"


if __name__ == "__main__":
    main()
