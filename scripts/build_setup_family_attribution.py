from __future__ import annotations

import argparse
import json
from pathlib import Path

from mypeice.agents.investment.shadow_live.setup_family_attribution import (
    build_setup_family_attribution,
)


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PANEL = ROOT / "archive" / "pool_intelligence" / "pool74_daily_prices_2024_2026.csv"
DEFAULT_OUTPUT = (
    ROOT
    / "runtime"
    / "lester_engine_backtests"
    / "setup_family_attribution_v1"
    / "setup_family_attribution_latest.json"
)
DEFAULT_SELECTOR_DIRS = {
    "price_listed": ROOT
    / "runtime"
    / "shadow_live"
    / "phase13_setup_first_fresh_pool74_price_listed_20260102_20260622"
    / "daily_selector_artifacts",
    "pit_confirmed": ROOT
    / "runtime"
    / "shadow_live"
    / "phase13_setup_first_fresh_pool74_pit_confirmed_20260102_20260622"
    / "daily_selector_artifacts",
}


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--daily-panel", default=str(DEFAULT_PANEL))
    parser.add_argument("--output-json", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--min-n", type=int, default=30)
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    report = build_setup_family_attribution(
        daily_panel_path=Path(args.daily_panel),
        selector_dirs=DEFAULT_SELECTOR_DIRS,
        output_json_path=Path(args.output_json),
        min_n=args.min_n,
    )
    print(
        json.dumps(
            {
                "source_contract": report["source_contract"],
                "output_json": str(Path(args.output_json)),
                "runs": [
                    {
                        "membership_mode": run["membership_mode"],
                        "selector_day_count": run["selector_day_count"],
                        "window": run["window"],
                    }
                    for run in report["runs"]
                ],
            },
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
