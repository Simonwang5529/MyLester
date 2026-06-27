#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mypeice.agents.investment.shadow_live.quantstats_performance import (  # noqa: E402
    DEFAULT_BENCHMARK,
    build_phase13_quantstats_performance,
)


DEFAULT_RUNTIME_DIR = _ROOT / "runtime" / "shadow_live" / "phase13"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Phase13 shadow-live QuantStats performance artifacts.")
    parser.add_argument("--runtime-dir", default=str(DEFAULT_RUNTIME_DIR))
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--benchmark", default=DEFAULT_BENCHMARK)
    parser.add_argument("--initial-capital", type=float, default=None)
    parser.add_argument("--start-date", default=None)
    parser.add_argument("--no-html", action="store_true")
    parser.add_argument("--no-benchmark", action="store_true")
    args = parser.parse_args()

    runtime_dir = Path(args.runtime_dir)
    output_dir = Path(args.output_dir) if args.output_dir else None
    report = build_phase13_quantstats_performance(
        runtime_dir=runtime_dir,
        output_dir=output_dir,
        benchmark=args.benchmark,
        initial_capital=args.initial_capital,
        start_date=args.start_date,
        generate_html=not args.no_html,
        include_benchmark=not args.no_benchmark,
    )
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
