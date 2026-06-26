"""Build the Lester-vs-pool buy-hold overlay comparison artifact.

This is a replay-side benchmark report. It aligns an existing Lester replay
equity curve with the pool equal-weight buy-hold artifact on common dates and
recomputes timing/risk metrics inside that shared window.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from mypeice.agents.investment.shadow_live.pool_overlay_comparison import (
    compare_lester_overlay_to_buy_hold,
    render_overlay_comparison_markdown,
)

_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BUY_HOLD = (
    _ROOT
    / "runtime"
    / "lester_engine_backtests"
    / "pool74_buy_hold_baseline"
    / "pool74_buy_hold_baseline.json"
)
DEFAULT_LESTER_REPORT = (
    _ROOT
    / "runtime"
    / "lester_engine_backtests"
    / "20260505_around10_to_20260616_30m_vwap_only_richinputs"
    / "current_default_gate"
    / "2026-05-05"
    / "phase13_artifact_shadow_replay_report.json"
)
DEFAULT_OUTPUT_DIR = (
    _ROOT / "runtime" / "lester_engine_backtests" / "pool74_lester_overlay_comparison"
)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--buy-hold", default=str(DEFAULT_BUY_HOLD))
    parser.add_argument("--lester-report", default=str(DEFAULT_LESTER_REPORT))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    buy_hold_path = Path(args.buy_hold).expanduser().resolve()
    lester_path = Path(args.lester_report).expanduser().resolve()
    output_dir = Path(args.output_dir).expanduser().resolve()

    buy_hold = json.loads(buy_hold_path.read_text())
    lester_report = json.loads(lester_path.read_text())
    report = compare_lester_overlay_to_buy_hold(
        buy_hold=buy_hold,
        lester_report=lester_report,
        buy_hold_source=str(buy_hold_path.relative_to(_ROOT) if buy_hold_path.is_relative_to(_ROOT) else buy_hold_path),
        lester_source=str(lester_path.relative_to(_ROOT) if lester_path.is_relative_to(_ROOT) else lester_path),
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "pool74_lester_overlay_comparison.json"
    md_path = output_dir / "pool74_lester_overlay_comparison.md"
    json_path.write_text(json.dumps(report, indent=1), encoding="utf-8")
    md_path.write_text(render_overlay_comparison_markdown(report), encoding="utf-8")

    print(json.dumps({
        "output_dir": str(output_dir),
        "window": report["window"],
        "deltas": report["deltas"]["lester_minus_buy_hold"],
    }, indent=1))


if __name__ == "__main__":
    main()
