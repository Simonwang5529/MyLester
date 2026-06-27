#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
for path in (str(_SRC), str(_ROOT / "scripts")):
    if path not in sys.path:
        sys.path.insert(0, path)

from mypeice.agents.investment.engine_attribution_framework import (  # noqa: E402
    build_candidate_rows_from_replay,
    build_engine_ablation_report,
    build_engine_attribution_report,
    build_engine_contribution_matrix,
    load_json,
    write_json,
)
from mypeice.agents.investment.prices import PriceService  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Phase-4 opportunity-engine attribution reports.")
    parser.add_argument("--replay-report", default=str(_ROOT / "full_agent_replay_24m.json"))
    parser.add_argument("--out-dir", default=str(_ROOT))
    parser.add_argument(
        "--no-price-fetch",
        action="store_true",
        help="Skip forward-label price fetches. Candidate ledger will preserve scores and realized PnL only.",
    )
    args = parser.parse_args()

    replay_path = Path(args.replay_report).expanduser().resolve()
    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    report = load_json(replay_path)
    price_provider = None if args.no_price_fetch else PriceService(history_timeout_seconds=12.0)
    candidates = build_candidate_rows_from_replay(report, price_provider=price_provider)

    attribution = build_engine_attribution_report(candidates)
    ablation = build_engine_ablation_report(candidates)
    matrix = build_engine_contribution_matrix(candidates)

    source = {
        "source_replay_report": str(replay_path),
        "forward_label_method": "PriceService.get_price_range" if price_provider else "not_fetched",
        "ablation_method": "daily top-1 candidate selection by engine subset using forward_20d alpha",
        "realized_pnl_method": "joined replay deployments/trades back to same-date scorecard candidates",
    }
    attribution["source"] = source
    ablation["source"] = source
    matrix["source"] = source

    write_json(out_dir / "engine_attribution_report.json", attribution)
    write_json(out_dir / "engine_ablation_report.json", ablation)
    write_json(out_dir / "engine_contribution_matrix.json", matrix)

    print(f"Wrote {out_dir / 'engine_attribution_report.json'}")
    print(f"Wrote {out_dir / 'engine_ablation_report.json'}")
    print(f"Wrote {out_dir / 'engine_contribution_matrix.json'}")


if __name__ == "__main__":
    main()
