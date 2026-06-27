#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

from mypeice.agents.investment.layered_opportunity_shadow import (
    DEFAULT_SHADOW_OUTPUT_PATH,
    LEGACY_SHADOW_OUTPUT_PATH,
)

OUT_SHADOW_LIVE = "phase12_shadow_live_log.csv"


def main() -> None:
    parser = argparse.ArgumentParser(description="Append Phase 12 shadow-live actionable observations.")
    parser.add_argument("--shadow-output")
    parser.add_argument("--out", default=OUT_SHADOW_LIVE)
    args = parser.parse_args()

    shadow_path = _resolve_shadow_output_path(args.shadow_output)
    output_path = Path(args.out).expanduser().resolve()
    shadow_output = json.loads(shadow_path.read_text()) if shadow_path.exists() else {"candidates": []}
    result = append_shadow_live_observations(shadow_output, output_path=output_path)
    print(json.dumps(result, indent=2))


def _resolve_shadow_output_path(path_arg: str | None) -> Path:
    if path_arg:
        return Path(path_arg).expanduser().resolve()
    default_path = DEFAULT_SHADOW_OUTPUT_PATH.expanduser().resolve()
    if default_path.exists():
        return default_path
    return LEGACY_SHADOW_OUTPUT_PATH.expanduser().resolve()


def append_shadow_live_observations(
    shadow_output: dict[str, Any],
    *,
    output_path: str | Path = OUT_SHADOW_LIVE,
) -> dict[str, Any]:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = _existing_keys(path)
    rows = []
    as_of = str(shadow_output.get("as_of") or "")
    for candidate in shadow_output.get("candidates") or []:
        score = candidate.get("unified_score_payload") or {}
        execution = candidate.get("execution_qualification_payload") or {}
        if score.get("short_horizon_state") != "ACTIONABLE_SMALL_TRADE":
            continue
        ticker = str(candidate.get("ticker") or "").upper()
        key = (as_of, ticker)
        if key in existing:
            continue
        rows.append(
            {
                "date": as_of,
                "ticker": ticker,
                "actionable": True,
                "short_horizon_score": score.get("short_horizon_score"),
                "risk_bucket": execution.get("risk_bucket"),
                "add_allowed": bool(execution.get("add_allowed")),
                "same_day_add_allowed": bool(execution.get("same_day_add_allowed")),
                "initial_tranche_multiplier": execution.get("initial_tranche_multiplier"),
                "protocol_name": execution.get("protocol_name"),
                "observed_entry_price": "",
                "realized_forward_1d": "",
                "realized_forward_3d": "",
                "mae_3d": "",
                "mfe_3d": "",
                "notes": "shadow_only_no_trade",
            }
        )
    _append_rows(path, rows)
    return {
        "output_path": str(path),
        "candidate_count": len(shadow_output.get("candidates") or []),
        "appended_count": len(rows),
        "trading_enabled": False,
    }


def _existing_keys(path: Path) -> set[tuple[str, str]]:
    if not path.exists() or path.stat().st_size == 0:
        return set()
    with path.open(newline="") as fh:
        return {
            (str(row.get("date") or ""), str(row.get("ticker") or "").upper())
            for row in csv.DictReader(fh)
        }


def _append_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    headers = _headers()
    needs_header = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=headers)
        if needs_header:
            writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in headers})


def _headers() -> list[str]:
    return [
        "date",
        "ticker",
        "actionable",
        "short_horizon_score",
        "risk_bucket",
        "add_allowed",
        "same_day_add_allowed",
        "initial_tranche_multiplier",
        "protocol_name",
        "observed_entry_price",
        "realized_forward_1d",
        "realized_forward_3d",
        "mae_3d",
        "mfe_3d",
        "notes",
    ]


if __name__ == "__main__":
    main()
