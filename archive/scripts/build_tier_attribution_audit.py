#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
for path in (str(_SRC), str(_ROOT / "scripts")):
    if path not in sys.path:
        sys.path.insert(0, path)

from build_tier_replay_audit import build_tier_replay_rows  # noqa: E402
from mypeice.agents.investment.engine_attribution_framework import load_json  # noqa: E402
from mypeice.agents.investment.prices import PriceService  # noqa: E402
from mypeice.agents.investment.tier_attribution_framework import (  # noqa: E402
    write_tier_attribution_outputs,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Phase-7 tier attribution audit.")
    parser.add_argument("--replay-report", default=str(_ROOT / "full_agent_replay_24m.json"))
    parser.add_argument("--out-dir", default=str(_ROOT))
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--no-price-fetch", action="store_true")
    args = parser.parse_args()

    replay_path = Path(args.replay_report).expanduser().resolve()
    out_dir = Path(args.out_dir).expanduser().resolve()
    replay = load_json(replay_path)
    price_provider = None if args.no_price_fetch else PriceService(history_timeout_seconds=12.0)
    rows = build_tier_replay_rows(replay, price_provider=price_provider, benchmark=args.benchmark)
    report = write_tier_attribution_outputs(rows, out_dir=out_dir)
    report["source"] = {
        "source_replay_report": str(replay_path),
        "price_fetch": not args.no_price_fetch,
        "benchmark": args.benchmark,
        "production_outputs_modified": False,
        "tier_thresholds_changed": False,
        "purpose": "explain why TIER_1 underperformed TIER_2; no threshold tuning",
    }
    (out_dir / "tier_attribution_report.json").write_text(json.dumps(report, indent=2))
    print(f"Wrote {out_dir / 'tier_attribution_report.json'}")
    print(f"Wrote {out_dir / 'tier_attribution_summary.md'}")


if __name__ == "__main__":
    main()
