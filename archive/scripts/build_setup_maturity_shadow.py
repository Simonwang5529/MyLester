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

from mypeice.agents.investment.prices import PriceService  # noqa: E402
from mypeice.agents.investment.setup_maturity_score import (  # noqa: E402
    build_setup_maturity_snapshot,
    write_setup_maturity_snapshot,
)

DEFAULT_UNIVERSE = _ROOT / "runtime" / "universe" / "current_universe.json"
DEFAULT_STAGE_ARTIFACT = _ROOT / "runtime" / "pool_intelligence" / "structural_stage_shadow.json"
DEFAULT_OUT = _ROOT / "runtime" / "pool_intelligence" / "setup_maturity_shadow.json"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build observation-only setup maturity shadow artifact.")
    parser.add_argument("--universe", default=str(DEFAULT_UNIVERSE))
    parser.add_argument("--stage-artifact", default=str(DEFAULT_STAGE_ARTIFACT))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--as-of", default=None)
    parser.add_argument("--lookback-days", type=int, default=420)
    parser.add_argument("--history-timeout-seconds", type=float, default=20.0)
    args = parser.parse_args()

    tickers = load_tickers_from_current_universe(args.universe)
    price_provider = PriceService(history_timeout_seconds=args.history_timeout_seconds)
    payload = build_setup_maturity_snapshot(
        tickers=tickers,
        price_provider=price_provider,
        stage_artifact_path=args.stage_artifact,
        as_of=args.as_of,
        benchmark=args.benchmark,
        lookback_days=args.lookback_days,
    )
    out = write_setup_maturity_snapshot(payload, args.out)
    print(
        json.dumps(
            {
                "artifact_name": payload["artifact_name"],
                "output_path": str(out),
                "ticker_count": len(payload["setups"]),
                "observation_only": payload["observation_only"],
                "selector_gate_enabled": payload["selector_gate_enabled"],
                "participates_in_recommendation": payload["participates_in_recommendation"],
                "label_counts": _label_counts(payload["setups"]),
            },
            indent=2,
            sort_keys=True,
        )
    )


def load_tickers_from_current_universe(path: str | Path) -> list[str]:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return []
    rows = payload.get("universe") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return []
    seen: set[str] = set()
    tickers: list[str] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        ticker = str(row.get("ticker") or "").upper().strip()
        if ticker and ticker not in seen:
            seen.add(ticker)
            tickers.append(ticker)
    return tickers


def _label_counts(rows: list[dict[str, object]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        label = str(row.get("setup_label") or "UNKNOWN")
        counts[label] = counts.get(label, 0) + 1
    return dict(sorted(counts.items()))


if __name__ == "__main__":
    main()
