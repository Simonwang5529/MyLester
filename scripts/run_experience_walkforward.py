#!/usr/bin/env python3
"""Run layered experience walk-forward validation across all window sizes."""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mypeice.agents.investment.experience_replay import ExperienceReplayService
from mypeice.agents.investment.experience_walkforward import MODES, run_walkforward
from mypeice.agents.investment.experience_workflow import build_experience_decision
from mypeice.agents.investment.storage import InvestmentStore


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run experience replay walk-forward validation.")
    parser.add_argument("--output-dir", default=".", help="Directory for the JSON report.")
    parser.add_argument("--db-path", default=os.getenv("MYPEICE_INVESTMENT_DB"), help="Optional SQLite path override.")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    store = InvestmentStore(db_path=args.db_path)
    replay = ExperienceReplayService(store=store, min_labeling_coverage=0.80)
    all_window_results: dict[str, dict[str, Any]] = {}
    aggregated_top1: dict[str, list[float]] = {mode: [] for mode in MODES}

    for window_name in ("3M", "6M", "12M", "18M"):
        result = run_walkforward(store=store, window_name=window_name)
        all_window_results[window_name] = result
        for mode in MODES:
            mean_top1 = (result.get("summary") or {}).get(mode, {}).get("mean_top1_alpha")
            if mean_top1 is not None:
                aggregated_top1[mode].append(float(mean_top1))

    aggregate_summary: dict[str, dict[str, Any]] = {}
    for mode in MODES:
        values = aggregated_top1[mode]
        aggregate_summary[mode] = {
            "mean_top1_alpha": round(sum(values) / len(values), 6) if values else None,
            "window_sizes_measured": len(values),
        }

    ranking_status = replay.ranking_status()
    decision = build_experience_decision(
        aggregate_summary,
        coverage_pct=float(ranking_status.get("labeling_coverage_pct") or 0.0),
        gate_open=bool(ranking_status.get("can_influence_ranking")),
    )
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "window_results": all_window_results,
        "aggregate_summary": aggregate_summary,
        "ranking_status": ranking_status,
        "decision_rule_output": decision,
    }
    out_path = output_dir / "ranking_mode_walkforward_after_experience_backfill.json"
    out_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main()
