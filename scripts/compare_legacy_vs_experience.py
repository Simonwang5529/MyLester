#!/usr/bin/env python3
"""Compare LEGACY against LEGACY + Experience on the real investment DB."""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mypeice.agents.investment.experience_comparison import compare_legacy_vs_experience
from mypeice.agents.investment.experience_walkforward import run_walkforward
from mypeice.agents.investment.storage import InvestmentStore


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Compare LEGACY vs LEGACY + Experience.")
    parser.add_argument("--db-path", default=os.getenv("MYPEICE_INVESTMENT_DB"), help="Optional SQLite path override.")
    parser.add_argument("--output-dir", default=".", help="Directory for the JSON report.")
    parser.add_argument(
        "--experience-mode",
        default="HYBRID",
        choices=("HYBRID", "NEXTGEN"),
        help="Which experience-enhanced mode to compare against LEGACY.",
    )
    return parser.parse_args()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")


def main() -> None:
    args = _parse_args()
    if not args.db_path:
        raise SystemExit("A database path is required. Pass --db-path or set MYPEICE_INVESTMENT_DB.")

    db_path = Path(args.db_path).expanduser().resolve()
    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    store = InvestmentStore(db_path=db_path)
    walkforward_results: dict[str, dict[str, Any]] = {}
    for window_name in ("3M", "6M", "12M", "18M"):
        walkforward_results[window_name] = run_walkforward(store=store, window_name=window_name)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "db_path": str(db_path),
        "experience_mode": args.experience_mode,
        "comparison": compare_legacy_vs_experience(
            walkforward_results,
            experience_mode=args.experience_mode,
        ),
        "window_results": walkforward_results,
    }

    out_path = output_dir / "legacy_vs_experience_comparison.json"
    _write_json(out_path, report)
    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main()
