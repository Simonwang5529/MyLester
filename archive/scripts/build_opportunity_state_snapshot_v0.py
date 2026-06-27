#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mypeice.agents.investment.shadow_live.opportunity_state_snapshot_artifacts import (  # noqa: E402
    DEFAULT_OUTPUT_DIR,
    DEFAULT_POOL_DAILY_PRICES,
    DEFAULT_REGIME_REPORT,
    DEFAULT_SELECTOR_DIR,
    DEFAULT_SETUP_MATURITY,
    DEFAULT_THEME_METADATA,
    DEFAULT_UNIVERSE,
    build_snapshot_report,
    write_snapshot_report,
)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build observation-only opportunity state snapshot v0.")
    parser.add_argument("--selector-artifact", default=None)
    parser.add_argument("--selector-dir", default=str(DEFAULT_SELECTOR_DIR))
    parser.add_argument("--universe", default=str(DEFAULT_UNIVERSE))
    parser.add_argument("--theme-metadata", default=str(DEFAULT_THEME_METADATA))
    parser.add_argument("--setup-maturity", default=str(DEFAULT_SETUP_MATURITY))
    parser.add_argument("--pool-daily-prices", default=str(DEFAULT_POOL_DAILY_PRICES))
    parser.add_argument("--regime-report", default=str(DEFAULT_REGIME_REPORT))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    return parser.parse_args()

def main() -> None:
    args = _parse_args()
    output_dir = Path(args.output_dir).expanduser().resolve()
    report = build_snapshot_report(
        selector_artifact=args.selector_artifact,
        selector_dir=args.selector_dir,
        universe=args.universe,
        theme_metadata=args.theme_metadata,
        setup_maturity=args.setup_maturity,
        pool_daily_prices=args.pool_daily_prices,
        regime_report=args.regime_report,
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    write_snapshot_report(report, output_dir=output_dir)
    as_of = str(report["as_of"])
    print(json.dumps({
        "output_dir": str(output_dir),
        "as_of": as_of,
        "coverage": report["coverage"],
        "router_queue_counts": report["router_queue_counts"],
    }, indent=1))


if __name__ == "__main__":
    main()
