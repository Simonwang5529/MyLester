#!/usr/bin/env python3
"""Buy-set policy race v0 — first 33-day report.

Same eligible pool, same window, same execution + laddered NAV accounting across
all arms. The only variable is WHO we buy:

  - equal_weight_hold     : own the eligible pool, do nothing (BH-full-pool)
  - old_selector_topn     : the old selector's own daily top-N pick
  - ai_infra_actionable   : pure AI-Infra binary selector (router actionable_now)
  - lester_v1_setup_family: setup-family priority gate + setup quality sorter (optional)

Optional v1 mode adds benchmark comparisons (QQQ, SMH, AI infra池, AI infra前10)
in the same report when --use-v1-setup-family is enabled.

Honest limits: conditional on TODAY's eligible pool (survivorship); split-adjusted
close; historical selector artifacts are daily-decision, not intraday PIT.
Report-only research harness — no order routing, no sizing, no production gate.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from mypeice.agents.investment.shadow_live.buyset_race import run_buyset_race
from mypeice.agents.investment.shadow_live.pool_buy_hold_baseline import (
    compute_equal_weight_buy_hold,
)
from mypeice.agents.investment.shadow_live.opportunity_state_snapshot_artifacts import (
    load_market_regime_for_as_of,
)

_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PANEL_RUNTIME = (
    _ROOT / "runtime" / "pool_intelligence" / "pool74_daily_prices_2024_2026.csv"
)
DEFAULT_PANEL_ARCHIVE = (
    _ROOT / "archive" / "pool_intelligence" / "pool74_daily_prices_2024_2026.csv"
)
DEFAULT_PANEL = DEFAULT_PANEL_RUNTIME
DEFAULT_UNIVERSE = _ROOT / "runtime" / "universe" / "current_universe.json"
DEFAULT_SELECTOR_DIR = (
    _ROOT
    / "runtime"
    / "lester_engine_backtests"
    / "20260505_around10_to_20260616_30m_vwap_only_richinputs"
    / "daily_selector_artifacts"
)
DEFAULT_REGIME = (
    _ROOT
    / "runtime"
    / "lester_engine_backtests"
    / "price_only_pullback_regime_check_v0"
    / "price_only_pullback_regime_check.json"
)
DEFAULT_OUT = _ROOT / "runtime" / "lester_engine_backtests" / "buyset_policy_race_v0"
DEFAULT_SETUP_FAMILY_PRIORITY = "stage2_pullback,momentum_breakout,theme_rotation,episodic_pivot"


def _load_panel(path: Path) -> dict[str, list[dict[str, Any]]]:
    panel: dict[str, list[dict[str, Any]]] = defaultdict(list)
    with path.open() as handle:
        for row in csv.DictReader(handle):
            ticker = str(row.get("ticker") or "").upper()
            day = str(row.get("date") or "")[:10]
            if not ticker or not day:
                continue
            panel[ticker].append(
                {"date": day, "open": row.get("open"), "close": row.get("close")}
            )
    for rows in panel.values():
        rows.sort(key=lambda r: r["date"])
    return dict(panel)


def _resolve_panel_path(*candidates: Path) -> Path:
    for path in candidates:
        if path.exists():
            return path
    raise FileNotFoundError(
        "No price panel found. Checked: " + ", ".join(str(path) for path in candidates)
    )


def _load_selector_rows(selector_dir: Path) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for path in sorted(selector_dir.glob("daily_selector_*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        as_of = str(payload.get("as_of") or path.stem[-10:])[:10]
        out[as_of] = list(payload.get("rows") or [])
    return out


def _is_ai_infra(row: dict[str, Any]) -> bool:
    reason = str(row.get("core_reason") or "").lower()
    return "ai" in reason


def _ai_infra_tickers(rows: list[dict[str, Any]]) -> list[str]:
    return sorted(
        {
            str(row.get("ticker") or "").upper()
            for row in rows
            if row.get("ticker")
            and _is_ai_infra(row)
            and row.get("paper_trade_eligible") is not False
            and row.get("watch_only") is not True
            and row.get("price_data_available") is not False
        }
    )


def _compare_series(a: float | None, b: float | None) -> float | None:
    if a is None or b is None:
        return None
    return round(a - b, 10)


def _run_benchmark_bh(
    *,
    panel: dict[str, list[dict[str, Any]]],
    tickers: list[str],
    window: dict[str, str],
    initial_capital: float,
) -> dict[str, Any]:
    if not tickers:
        return {
            "status": "missing_tickers",
            "tickers": [],
            "metrics": {
                "total_return": None,
                "max_drawdown": None,
                "n_days": 0,
            },
        }
    result = compute_equal_weight_buy_hold(
        panel=panel,
        tickers=tickers,
        start_date=window["start"],
        end_date=window["end"],
        initial_capital=initial_capital,
    )
    status = "ok" if result["included_tickers"] else "no_start_price_for_all_tickers"
    metrics = result["metrics"]
    metrics["included_tickers"] = len(result["included_tickers"])
    metrics["excluded_tickers"] = len(result["excluded_tickers"])
    return {
        "status": status,
        "tickers": tickers,
        "metrics": metrics,
    }


def _build_v1_benchmarks(
    report: dict[str, Any],
    *,
    panel: dict[str, list[dict[str, Any]]],
    universe_rows: list[dict[str, Any]],
    initial_capital: float,
) -> list[dict[str, Any]]:
    window = report["window"]
    benchmarks: list[dict[str, Any]] = []
    qqq = _run_benchmark_bh(panel=panel, tickers=["QQQ"], window=window, initial_capital=initial_capital)
    benchmarks.append(
        {
            "name": "QQQ",
            "type": "single_ticker_bh",
            "benchmark": qqq,
            "available": "QQQ" in panel,
        }
    )

    smh_available = "SMH" in panel
    smh = _run_benchmark_bh(panel=panel, tickers=["SMH"], window=window, initial_capital=initial_capital)
    benchmarks.append({"name": "SMH", "type": "single_ticker_bh", "benchmark": smh, "available": smh_available})

    ai_pool = _ai_infra_tickers(universe_rows)
    ai_pool_bh = _run_benchmark_bh(panel=panel, tickers=ai_pool, window=window, initial_capital=initial_capital)
    benchmarks.append(
        {
            "name": "AI infra equal-weight pool",
            "type": "ai_pool_bh",
            "benchmark": ai_pool_bh,
            "available": bool(ai_pool),
            "tickers": ai_pool,
        }
    )
    top10 = ai_pool[:10]
    ai_top10_bh = _run_benchmark_bh(panel=panel, tickers=top10, window=window, initial_capital=initial_capital)
    benchmarks.append(
        {
            "name": "AI infra top 10",
            "type": "ai_top10_bh",
            "benchmark": ai_top10_bh,
            "available": bool(top10),
            "tickers": top10,
        }
    )
    return benchmarks


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel", default=str(DEFAULT_PANEL))
    parser.add_argument(
        "--fallback-panel",
        default=str(DEFAULT_PANEL_ARCHIVE),
        help="fallback panel if --panel does not exist",
    )
    parser.add_argument("--universe", default=str(DEFAULT_UNIVERSE))
    parser.add_argument("--selector-dir", default=str(DEFAULT_SELECTOR_DIR))
    parser.add_argument("--regime-report", default=str(DEFAULT_REGIME))
    parser.add_argument("--holding-days", type=int, default=5)
    parser.add_argument("--top-n", type=int, default=3)
    parser.add_argument(
        "--use-v1-setup-family",
        action="store_true",
        default=False,
        help="add v1 setup-family-first arm to the race",
    )
    parser.add_argument(
        "--setup-family-priority",
        default=DEFAULT_SETUP_FAMILY_PRIORITY,
        help="comma-separated setup-family priority for v1 arm",
    )
    parser.add_argument("--min-n", type=int, default=30)
    parser.add_argument("--initial-capital", type=float, default=1_000_000.0)
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT))
    args = parser.parse_args()

    panel = _load_panel(_resolve_panel_path(Path(args.panel), Path(args.fallback_panel)))
    universe_rows = json.loads(Path(args.universe).read_text()).get("universe") or []
    selector_rows_by_date = _load_selector_rows(Path(args.selector_dir))
    setup_priority = tuple(
        item.strip() for item in args.setup_family_priority.split(",") if item.strip()
    ) or ("stage2_pullback", "momentum_breakout", "theme_rotation", "episodic_pivot")

    regime_path = Path(args.regime_report)
    regime_by_date = {
        day: regime
        for day in selector_rows_by_date
        if (regime := load_market_regime_for_as_of(regime_path, day))
    }

    report = run_buyset_race(
        panel=panel,
        selector_rows_by_date=selector_rows_by_date,
        universe_rows=universe_rows,
        holding_days=args.holding_days,
        top_n=args.top_n,
        regime_by_date=regime_by_date,
        initial_capital=args.initial_capital,
        min_n=args.min_n,
        include_setup_family=args.use_v1_setup_family,
        setup_family_priority=setup_priority,
    )
    if args.use_v1_setup_family:
        report["benchmarks"] = _build_v1_benchmarks(
            report,
            panel=panel,
            universe_rows=universe_rows,
            initial_capital=args.initial_capital,
        )
        # system-of-the-day comparison is the v1 lane when present
        system = report["arms"].get("lester_v1_setup_family")
        if system is not None:
            system_total = system["metrics"].get("total_return")
            for block in report["benchmarks"]:
                bm = block["benchmark"]["metrics"]
                block["system_vs_benchmark_total_return"] = _compare_series(
                    system_total, bm.get("total_return")
                )

    report["sources"] = {
        "panel": str(Path(args.panel)),
        "universe": str(Path(args.universe)),
        "selector_dir": str(Path(args.selector_dir)),
        "regime_report": str(regime_path) if regime_path.exists() else None,
        "resolved_panel": str(_resolve_panel_path(Path(args.panel), Path(args.fallback_panel))),
        "use_v1_setup_family": args.use_v1_setup_family,
    }

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "buyset_policy_race_v0.json").write_text(json.dumps(report, indent=2))
    (out_dir / "buyset_policy_race_v0.md").write_text(_markdown(report))
    print(f"Wrote {out_dir / 'buyset_policy_race_v0.json'}")
    print(_markdown(report))


def _fmt(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def _markdown(report: dict[str, Any]) -> str:
    w = report["window"]
    system_name = (
        "lester_v1_setup_family"
        if "lester_v1_setup_family" in report["arms"]
        else "old_selector_topn"
    )
    system = report["arms"][system_name]
    system_metrics = system["metrics"]
    lines = [
        "# Buy-set Policy Race v0",
        "",
        f"- window: `{w['start']}` → `{w['end']}` ({report['decision_days']} decision days)",
        f"- eligible pool: `{report['eligible_count']}` | holding_days: `{report['execution']['holding_days']}` | top_n: `{report['top_n']}`",
        f"- execution: `{report['execution']['entry']}`, `{report['execution']['accounting']}`",
        f"- honest limits: {report['honest_limits']}",
        "",
        "## Arms",
        "",
        "| arm | total_ret | CAGR | maxDD | Sharpe | util | empty_d | avg_cohorts | verdict vs full-pool |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for name, arm in report["arms"].items():
        m = arm["metrics"]
        v = (arm.get("verdict_vs_full_pool") or {}).get("verdict", "—")
        n = (arm.get("verdict_vs_full_pool") or {}).get("effective_n", "")
        lines.append(
            f"| {name} | {_fmt(m.get('total_return'))} | {_fmt(m.get('cagr'))} | "
            f"{_fmt(m.get('max_drawdown'))} | {_fmt(m.get('sharpe'))} | "
            f"{_fmt(m.get('capital_utilization_rate'))} | {_fmt(m.get('empty_days'))} | "
            f"{_fmt(m.get('avg_active_cohorts'))} | {v}{f' (n={n})' if n != '' else ''} |"
        )
    lines.extend(["", "## Found-better-names vs broke-the-basket (BH-buyset)", "",
                  "| arm | arm total_ret | BH-buyset total_ret | names_ever_bought |",
                  "|---|---:|---:|---:|"])
    for name in ("old_selector_topn", "ai_infra_actionable", "lester_v1_setup_family"):
        if name not in report["arms"]:
            continue
        arm = report["arms"][name]
        bh = arm.get("bh_buyset") or {}
        lines.append(
            f"| {name} | {_fmt(arm['metrics'].get('total_return'))} | "
            f"{_fmt(bh.get('total_return'))} | {arm.get('names_ever_bought')} |"
        )
    if "benchmarks" in report:
        lines.extend([
            "",
            "## System (v1 when enabled) vs Buy-and-Hold Benchmarks",
            "",
            "| benchmark | benchmark_window | benchmark_total_ret | system_total_ret | system - benchmark | status |",
            "|---|---|---:|---:|---:|---|",
        ])
        for block in report["benchmarks"]:
            bm = block["benchmark"]["metrics"]
            status = block["benchmark"].get("status")
            lines.append(
                "| "
                + " | ".join(
                    [
                        block["name"],
                        f"{w['start']} -> {w['end']}",
                        _fmt(bm.get("total_return")),
                        _fmt(system_metrics.get("total_return")),
                        _fmt(block.get("system_vs_benchmark_total_return")),
                        str(status),
                    ]
                )
                + " |"
            )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
