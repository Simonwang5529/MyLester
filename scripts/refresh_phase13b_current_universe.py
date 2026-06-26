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

from mypeice.agents.investment.discovery import EMOTION_DYNAMIC_UNIVERSE, SEED_UNIVERSE  # noqa: E402
from mypeice.agents.investment.opportunity_scorecard_store import OpportunityScorecardStore  # noqa: E402
from mypeice.agents.investment.universe_bridge import (  # noqa: E402
    UniverseBridgeInputs,
    build_current_universe,
    load_current_universe,
    write_current_universe,
)

DEFAULT_OUT = _ROOT / "runtime" / "universe" / "current_universe.json"


def main() -> None:
    parser = argparse.ArgumentParser(description="Refresh Phase 13B current universe artifact.")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args()
    out = Path(args.out)
    previous = load_current_universe(out) or {}
    previous_rows = previous.get("universe") if isinstance(previous.get("universe"), list) else []
    payload = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=EMOTION_DYNAMIC_UNIVERSE,
            seed_universe=[*EMOTION_DYNAMIC_UNIVERSE, *SEED_UNIVERSE],
            price_panel_request_tickers=_previous_seen(previous_rows, "price_data_available"),
            quote_available_tickers=_previous_seen(previous_rows, "quote_available"),
            scorecard_tickers=[
                *(_previous_seen(previous_rows, "scorecard_seen")),
                *(_latest_scorecard_tickers()),
            ],
            shadow_live_tickers=_previous_seen(previous_rows, "shadow_live_seen"),
        )
    )
    write_current_universe(payload, out)
    print(json.dumps({**payload["coverage_report"], "output_path": str(out)}, indent=2, sort_keys=True))


def _previous_seen(rows: list[object], field: str) -> list[str]:
    return [
        str(row.get("ticker") or "").upper()
        for row in rows
        if isinstance(row, dict) and row.get(field) and row.get("ticker")
    ]


def _latest_scorecard_tickers() -> list[str]:
    try:
        rows = OpportunityScorecardStore().get_candidates()
    except Exception:
        return []
    return [str(row.get("ticker") or "").upper() for row in rows if row.get("ticker")]


if __name__ == "__main__":
    main()
