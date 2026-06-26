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

from mypeice.agents.investment.shadow_live.candidates import (  # noqa: E402
    PHASE12E_3D_TOP3_SELECTOR,
    PHASE12E_OLD_SATURATION_CAP_V2_SELECTOR,
    PHASE12E_SELECTOR_MODES,
    build_phase13_candidates,
)
from mypeice.agents.investment.shadow_live.daily_selector_artifact import write_live_daily_selector_artifact  # noqa: E402

DEFAULT_OUT = _ROOT / "runtime" / "shadow_live" / "phase13" / "phase13_candidates.json"
DEFAULT_UNIVERSE = _ROOT / "runtime" / "universe" / "current_universe.json"
DEFAULT_SELECTOR_LOCK = _ROOT / "runtime" / "shadow_live" / "phase13" / "phase12e_3d_selector_lock.json"
DEFAULT_V2_SELECTOR_LOCK = (
    _ROOT
    / "runtime"
    / "shadow_live"
    / "phase13"
    / "phase12e_old_saturation_cap_v2_selector_lock.json"
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Phase 13 shadow-live candidates from stored evidence.")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--include-diagnostics", action="store_true")
    parser.add_argument("--current-universe", default=str(DEFAULT_UNIVERSE))
    parser.add_argument(
        "--selector-mode",
        choices=["first_cluster", PHASE12E_3D_TOP3_SELECTOR, PHASE12E_OLD_SATURATION_CAP_V2_SELECTOR],
        default=PHASE12E_3D_TOP3_SELECTOR,
    )
    parser.add_argument("--selector-lock-path", default=str(DEFAULT_SELECTOR_LOCK))
    parser.add_argument("--as-of", default=None)
    args = parser.parse_args()
    selector_lock_path = args.selector_lock_path
    if (
        args.selector_mode == PHASE12E_OLD_SATURATION_CAP_V2_SELECTOR
        and args.selector_lock_path == str(DEFAULT_SELECTOR_LOCK)
    ):
        selector_lock_path = str(DEFAULT_V2_SELECTOR_LOCK)
    result = build_phase13_candidates(
        limit=args.limit,
        include_diagnostics=args.include_diagnostics,
        current_universe=args.current_universe,
        selector_mode=args.selector_mode,
        selector_lock_path=selector_lock_path if args.selector_mode in PHASE12E_SELECTOR_MODES else None,
        as_of=args.as_of,
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result["candidates"], indent=2, sort_keys=True), encoding="utf-8")
    artifact_path = write_live_daily_selector_artifact(result, out.parent, selector_model=result.get("selector_model", args.selector_mode))
    print(json.dumps({**result, "output_path": str(out), "daily_selector_artifact": str(artifact_path)}, indent=2, sort_keys=True))

if __name__ == "__main__":
    main()
