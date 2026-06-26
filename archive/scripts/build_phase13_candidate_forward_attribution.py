#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path

from mypeice.agents.investment.shadow_live.candidate_forward_attribution import (
    DEFAULT_HORIZONS,
    build_candidate_forward_attribution,
)


_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_WALKFORWARD_ROOT = _ROOT / "runtime" / "lester_engine_backtests" / "momentum_52w_walkforward_attribution_expanded"
_DEFAULT_REPORTS = (
    _DEFAULT_WALKFORWARD_ROOT / "richinputs_20260501_20260617" / "score_momentum_52w" / "phase13_artifact_shadow_replay_report.json",
    _DEFAULT_WALKFORWARD_ROOT / "dense_to_20260616" / "score_momentum_52w" / "phase13_artifact_shadow_replay_report.json",
    _DEFAULT_WALKFORWARD_ROOT / "current_cluster_backfill_20260501_20260612" / "score_momentum_52w" / "phase13_artifact_shadow_replay_report.json",
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Phase13 candidate selected-vs-rejected forward attribution.")
    parser.add_argument("--report", action="append", default=[], help="Replay report path. Repeatable. Defaults to current walk-forward overlay reports.")
    parser.add_argument(
        "--price-panel",
        default=str(_ROOT / "runtime" / "pool_intelligence" / "pool74_daily_prices_2024_2026.csv"),
    )
    parser.add_argument(
        "--output-dir",
        default=str(_ROOT / "runtime" / "lester_engine_backtests" / "candidate_forward_attribution"),
    )
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--horizon", action="append", type=int, default=[], help="Forward horizon in trading days. Repeatable.")
    args = parser.parse_args()

    report_paths = [Path(path) for path in args.report] if args.report else list(_DEFAULT_REPORTS)
    horizons = tuple(args.horizon) if args.horizon else DEFAULT_HORIZONS
    payload = build_candidate_forward_attribution(
        report_paths=report_paths,
        price_panel_path=Path(args.price_panel),
        output_dir=Path(args.output_dir),
        horizons=horizons,
        benchmark=args.benchmark,
    )
    print(json.dumps({
        "available": payload.get("available"),
        "candidate_count": payload.get("candidate_count"),
        "priced_candidate_count": payload.get("priced_candidate_count"),
        "coverage_rate": payload.get("coverage_rate"),
        "selected_vs_rejected": payload.get("selected_vs_rejected"),
        "interpretation": payload.get("interpretation"),
    }, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
