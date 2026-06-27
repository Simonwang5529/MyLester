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
    build_mode_short_horizon_report,
    build_phase5_short_horizon_summary,
    build_refresh_cadence_backtest_report,
    build_short_horizon_engine_decay_report,
    build_topn_short_horizon_report,
    load_json,
    write_json,
)
from mypeice.agents.investment.prices import PriceService  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Phase-5 short-horizon engine mode split reports.")
    parser.add_argument("--replay-report", default=str(_ROOT / "full_agent_replay_24m.json"))
    parser.add_argument("--out-dir", default=str(_ROOT))
    parser.add_argument(
        "--no-price-fetch",
        action="store_true",
        help="Skip forward-label price fetches. Reports will show incomplete forward-label coverage.",
    )
    args = parser.parse_args()

    replay_path = Path(args.replay_report).expanduser().resolve()
    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    replay = load_json(replay_path)
    price_provider = None if args.no_price_fetch else PriceService(history_timeout_seconds=12.0)
    candidates = build_candidate_rows_from_replay(replay, price_provider=price_provider)

    decay = build_short_horizon_engine_decay_report(candidates)
    modes = build_mode_short_horizon_report(candidates)
    cadence = build_refresh_cadence_backtest_report(candidates)
    topn = build_topn_short_horizon_report(candidates)
    summary = build_phase5_short_horizon_summary(decay, modes, cadence)

    source = {
        "source_replay_report": str(replay_path),
        "forward_label_method": "PriceService.get_price_range" if price_provider else "not_fetched",
        "primary_horizons": ["forward_1d", "forward_2d", "forward_3d"],
        "secondary_horizons": ["forward_5d", "forward_10d"],
        "diagnostic_horizon": "forward_20d",
        "primary_scoring_rule": "20D is never used as primary score in Phase-5 reports.",
    }
    for report in (decay, modes, cadence, topn, summary):
        report["source"] = source

    write_json(out_dir / "short_horizon_engine_decay_report.json", decay)
    write_json(out_dir / "mode_short_horizon_report.json", modes)
    write_json(out_dir / "refresh_cadence_backtest_report.json", cadence)
    write_json(out_dir / "topn_short_horizon_report.json", topn)
    write_json(out_dir / "phase5_short_horizon_summary.json", summary)

    print(f"Wrote {out_dir / 'short_horizon_engine_decay_report.json'}")
    print(f"Wrote {out_dir / 'mode_short_horizon_report.json'}")
    print(f"Wrote {out_dir / 'refresh_cadence_backtest_report.json'}")
    print(f"Wrote {out_dir / 'topn_short_horizon_report.json'}")
    print(f"Wrote {out_dir / 'phase5_short_horizon_summary.json'}")


if __name__ == "__main__":
    main()
