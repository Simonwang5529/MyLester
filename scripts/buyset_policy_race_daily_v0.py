#!/usr/bin/env python3
"""Buy-set policy race — daily-feature powered variant (option B).

Backfills the race across the full daily price history (2024->now) using a
transparent daily light selector (multi-horizon momentum / relative-strength
composite). This is the version that can reach statistical power, answering the
core question: does any simple selection beat owning the eligible pool?

Sweeps holding_days {5,10,20} so the same run also answers the "good picks /
bad holding" question from the 30m study (option C): does longer holding recover
the basket's return?

Honest limits: conditional on TODAY's eligible pool (survivorship); split-adj
close; the AI-Infra router arm is NOT included here (it needs rich inputs absent
from a daily panel) — it stays in the 6-week 30m study, accumulated forward.
Report-only research harness.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from mypeice.agents.investment.shadow_live.buyset_race import run_daily_feature_race

_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PANEL = _ROOT / "runtime" / "pool_intelligence" / "pool74_daily_prices_2024_2026.csv"
DEFAULT_UNIVERSE = _ROOT / "runtime" / "universe" / "current_universe.json"
DEFAULT_OUT = _ROOT / "runtime" / "lester_engine_backtests" / "buyset_policy_race_daily_v0"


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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel", default=str(DEFAULT_PANEL))
    parser.add_argument("--universe", default=str(DEFAULT_UNIVERSE))
    parser.add_argument("--start", default="2024-02-01")
    parser.add_argument("--end", default=None)
    parser.add_argument("--top-n", type=int, default=3)
    parser.add_argument("--min-n", type=int, default=30)
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT))
    args = parser.parse_args()

    panel = _load_panel(Path(args.panel))
    universe_rows = json.loads(Path(args.universe).read_text()).get("universe") or []
    all_days = sorted({row["date"] for series in panel.values() for row in series})
    decision_dates = [
        d for d in all_days if d >= args.start and (args.end is None or d <= args.end)
    ]

    report = run_daily_feature_race(
        panel=panel,
        universe_rows=universe_rows,
        decision_dates=decision_dates,
        top_n=args.top_n,
        min_n=args.min_n,
    )
    report["sources"] = {"panel": str(Path(args.panel)), "universe": str(Path(args.universe))}

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "buyset_policy_race_daily_v0.json").write_text(json.dumps(report, indent=2))
    (out_dir / "buyset_policy_race_daily_v0.md").write_text(_markdown(report))
    print(_markdown(report))
    print(f"\nWrote {out_dir / 'buyset_policy_race_daily_v0.json'}")


def _fmt(value: Any) -> str:
    return f"{value:.4f}" if isinstance(value, float) else str(value)


def _markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Buy-set Policy Race — Daily-Feature Powered (option B + C)",
        "",
        f"- selector: `{report['selector']}`",
        f"- eligible: `{report['eligible_count']}` | top_n: `{report['top_n']}`",
        f"- honest limits: {report['honest_limits']}",
        "",
        "## Selector top-N vs own-the-pool, by holding horizon (C: does longer holding recover return?)",
        "",
        "| holding | window | n | selector ret | equal-wt ret | selector–pool | selector Sharpe | BH-buyset ret | verdict (n) |",
        "|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for key, block in report["by_holding_days"].items():
        sel = block["daily_selector_topn"]
        ew = block["equal_weight_hold"]
        v = sel.get("verdict_vs_full_pool") or {}
        sm = sel["metrics"]
        bh = sel.get("bh_buyset") or {}
        w = block["window"]
        spread = (
            sm.get("total_return") - ew["metrics"].get("total_return")
            if sm.get("total_return") is not None and ew["metrics"].get("total_return") is not None
            else None
        )
        lines.append(
            f"| {key} | {w['start']}→{w['end']} | {block['decision_days']} | "
            f"{_fmt(sm.get('total_return'))} | {_fmt(ew['metrics'].get('total_return'))} | "
            f"{_fmt(spread)} | {_fmt(sm.get('sharpe'))} | {_fmt(bh.get('total_return'))} | "
            f"{v.get('verdict','—')} (n={v.get('effective_n','')}, t={_fmt(v.get('t_stat'))}) |"
        )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
