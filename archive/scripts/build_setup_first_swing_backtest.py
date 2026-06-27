"""Build setup-first Lester swing backtest artifacts.

Evidence grade: same-pool daily-price setup-policy backtest. This is useful for
testing whether setup-first selection is directionally promising, but it is not
Phase13 promotion evidence and does not feed execution.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from mypeice.agents.investment.shadow_live.setup_first_swing_backtest import (
    run_setup_first_swing_backtest,
)

_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PANEL = _ROOT / "runtime" / "pool_intelligence" / "pool74_daily_prices_2024_2026.csv"
DEFAULT_UNIVERSE = _ROOT / "runtime" / "universe" / "current_universe.json"
DEFAULT_OUTPUT_DIR = (
    _ROOT / "runtime" / "lester_engine_backtests" / "setup_first_swing_backtest_v0"
)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--panel", default=str(DEFAULT_PANEL))
    parser.add_argument("--universe", default=str(DEFAULT_UNIVERSE))
    parser.add_argument("--start-date", default="2024-01-02")
    parser.add_argument("--end-date", default=None)
    parser.add_argument("--tier", default=None, help="filter universe_tier, e.g. CORE")
    parser.add_argument("--holding-days", default="5,10,21")
    parser.add_argument("--top-n", type=int, default=3)
    parser.add_argument("--min-n", type=int, default=30)
    parser.add_argument("--initial-capital", type=float, default=1_000_000.0)
    parser.add_argument(
        "--frequency",
        choices=("daily", "weekly", "non_overlapping", "both", "all"),
        default="all",
    )
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    return parser.parse_args()


def _load_universe(path: Path, tier: str | None) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text())
    rows = payload.get("universe") or []
    out: list[dict[str, Any]] = []
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        if not ticker:
            continue
        if tier and str(row.get("universe_tier") or "").upper() != tier.upper():
            continue
        out.append({**row, "ticker": ticker})
    return out


def _load_panel(path: Path) -> dict[str, list[dict[str, Any]]]:
    panel: dict[str, list[dict[str, Any]]] = defaultdict(list)
    with path.open() as handle:
        for row in csv.DictReader(handle):
            ticker = str(row.get("ticker") or "").upper()
            day = str(row.get("date") or "")[:10]
            close = row.get("close")
            if not ticker or not day or close in (None, ""):
                continue
            open_price = row.get("open") or close
            panel[ticker].append(
                {
                    "date": day,
                    "open": open_price,
                    "high": row.get("high") or close,
                    "low": row.get("low") or close,
                    "close": close,
                    "volume": row.get("volume"),
                }
            )
    for rows in panel.values():
        rows.sort(key=lambda r: r["date"])
    return dict(panel)


def _calendar(panel: dict[str, list[dict[str, Any]]]) -> list[str]:
    days: set[str] = set()
    for rows in panel.values():
        for row in rows:
            days.add(str(row.get("date"))[:10])
    return sorted(days)


def _parse_holding_days(value: str) -> tuple[int, ...]:
    out = tuple(int(x.strip()) for x in value.split(",") if x.strip())
    if not out:
        raise ValueError("--holding-days must include at least one integer")
    return out


def _decision_dates(
    panel: dict[str, list[dict[str, Any]]], start_date: str, end_date: str | None
) -> list[str]:
    return [
        day for day in _calendar(panel)
        if day >= start_date and (end_date is None or day <= end_date)
    ]


def _write_md(path: Path, artifact: dict[str, Any]) -> None:
    lines = [
        "# Setup-First Lester Swing Backtest v0",
        "",
        "Evidence grade: same-pool daily-price setup-policy backtest, not full Lester promotion evidence.",
        "",
        f"- panel: `{artifact['meta']['panel']}`",
        f"- universe: `{artifact['meta']['universe']}`",
        f"- window: `{artifact['meta']['start_date']}` -> `{artifact['meta']['end_date'] or 'latest'}`",
        f"- tier filter: `{artifact['meta']['tier'] or 'all'}`",
        f"- holding days: `{artifact['meta']['holding_days']}`",
        f"- top_n: `{artifact['meta']['top_n']}`",
        "",
        "Honest limits: conditional on today's pool; daily price-only setup proxy; no event/news/thesis inputs; no intraday router state; no broker sizing.",
        "",
    ]
    for frequency, report in artifact["reports"].items():
        label = {
            "daily": "Daily",
            "weekly": "True Weekly",
            "non_overlapping": "Non-Overlapping",
        }.get(frequency, frequency.title())
        lines.extend([f"## {label} Decision Schedule", ""])
        lines.append(
            f"- eligible_count: `{report.get('eligible_count')}`; input_decision_days: `{report.get('input_decision_days')}`"
        )
        lines.extend([
            "",
            "| holding | scheduled_decisions | stride | overlap | arm | total_return | max_drawdown | avg_gross_exposure | verdict | n | mean_diff | raw_iid_verdict | raw_n |",
            "|---|---:|---:|---|---|---:|---:|---:|---|---:|---:|---|---:|",
        ])
        for holding_key, block in report.get("by_holding_days", {}).items():
            schedule = block.get("schedule") or {}
            for arm_name in ("equal_weight_hold", "daily_momentum_topn", "setup_first_topn"):
                arm = block.get(arm_name) or {}
                metrics = arm.get("metrics") or {}
                verdict = arm.get("verdict_vs_full_pool") or {}
                raw_verdict = arm.get("raw_iid_verdict_vs_full_pool") or {}
                lines.append(
                    "| "
                    + " | ".join(
                        [
                            holding_key,
                            str(block.get("decision_days")),
                            str(schedule.get("stride_trading_days", "")),
                            str(schedule.get("overlapping_labels", "")),
                            arm_name,
                            str(metrics.get("total_return")),
                            str(metrics.get("max_drawdown")),
                            str(metrics.get("avg_gross_exposure", "")),
                            str(verdict.get("verdict", "benchmark")),
                            str(verdict.get("effective_n", "")),
                            str(verdict.get("mean_diff", "")),
                            str(raw_verdict.get("verdict", "")),
                            str(raw_verdict.get("effective_n", "")),
                        ]
                    )
                    + " |"
                )
        lines.append("")
    path.write_text("\n".join(lines) + "\n")


def main() -> None:
    args = _parse_args()
    panel = _load_panel(Path(args.panel))
    universe_rows = _load_universe(Path(args.universe), args.tier)
    decision_dates = _decision_dates(panel, args.start_date, args.end_date)
    holding_days = _parse_holding_days(args.holding_days)
    frequencies = (
        ("daily", "weekly", "non_overlapping")
        if args.frequency in ("all", "both")
        else (args.frequency,)
    )

    reports = {
        frequency: run_setup_first_swing_backtest(
            panel=panel,
            universe_rows=universe_rows,
            decision_dates=decision_dates,
            holding_days_grid=holding_days,
            top_n=args.top_n,
            initial_capital=args.initial_capital,
            min_n=args.min_n,
            frequency=frequency,
        )
        for frequency in frequencies
    }
    artifact = {
        "meta": {
            "panel": str(Path(args.panel)),
            "universe": str(Path(args.universe)),
            "start_date": args.start_date,
            "end_date": args.end_date,
            "tier": args.tier,
            "holding_days": holding_days,
            "top_n": args.top_n,
            "min_n": args.min_n,
            "initial_capital": args.initial_capital,
        },
        "reports": reports,
    }

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "setup_first_swing_backtest_latest.json"
    md_path = output_dir / "setup_first_swing_backtest_latest.md"
    json_path.write_text(json.dumps(artifact, indent=1))
    _write_md(md_path, artifact)
    summary = {
        "output_json": str(json_path),
        "output_md": str(md_path),
        "frequencies": list(frequencies),
        "holding_days": holding_days,
    }
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
