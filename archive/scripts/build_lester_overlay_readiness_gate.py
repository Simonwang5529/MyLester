#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mypeice.agents.investment.shadow_live.lester_overlay_readiness_gate import (  # noqa: E402
    build_lester_overlay_readiness_gate,
    render_lester_overlay_readiness_markdown,
)


DEFAULT_PIT_AUDIT = (
    _ROOT
    / "runtime"
    / "lester_engine_backtests"
    / "pit_universe_feasibility_audit"
    / "pit_universe_feasibility_audit.json"
)
DEFAULT_BUY_HOLD = (
    _ROOT
    / "runtime"
    / "lester_engine_backtests"
    / "pool74_buy_hold_baseline"
    / "pool74_buy_hold_baseline.json"
)
DEFAULT_SIGNAL_ONLY = (
    _ROOT
    / "runtime"
    / "lester_engine_backtests"
    / "setup_family_daily_signal_20260102_20260514"
    / "candidate_selection_dataset_signal_only.csv"
)
DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "lester_engine_backtests" / "lester_overlay_readiness_gate"


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build the Lester overlay provenance/readiness gate.")
    parser.add_argument("--pit-audit", default=str(DEFAULT_PIT_AUDIT))
    parser.add_argument("--buy-hold", default=str(DEFAULT_BUY_HOLD))
    parser.add_argument("--signal-only", default=str(DEFAULT_SIGNAL_ONLY))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    return parser.parse_args()


def _price_panel_summary(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    curve = payload.get("equity_curve") or []
    dates = sorted({str(row.get("date") or "")[:10] for row in curve if row.get("date")})
    return {
        "source": _relative(path),
        "start_date": dates[0] if dates else None,
        "end_date": dates[-1] if dates else None,
        "n_days": len(dates),
    }


def _signal_only_summary(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    dates: set[str] = set()
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            day = str(row.get("as_of") or row.get("date") or row.get("timestamp") or "")[:10]
            if day:
                dates.add(day)
    ordered = sorted(dates)
    return {
        "path": _relative(path),
        "start_date": ordered[0] if ordered else None,
        "end_date": ordered[-1] if ordered else None,
        "n_days": len(ordered),
    }


def _relative(path: Path) -> str:
    resolved = path.expanduser().resolve()
    return str(resolved.relative_to(_ROOT) if resolved.is_relative_to(_ROOT) else resolved)


def main() -> None:
    args = _parse_args()
    pit_audit_path = Path(args.pit_audit).expanduser().resolve()
    buy_hold_path = Path(args.buy_hold).expanduser().resolve()
    signal_only_path = Path(args.signal_only).expanduser().resolve()
    output_dir = Path(args.output_dir).expanduser().resolve()

    signal_only = _signal_only_summary(signal_only_path)
    report = build_lester_overlay_readiness_gate(
        pit_audit=json.loads(pit_audit_path.read_text(encoding="utf-8")),
        price_panel_summary=_price_panel_summary(buy_hold_path),
        signal_only_sources=[signal_only] if signal_only else [],
    )
    report["sources"] = {
        "pit_audit": _relative(pit_audit_path),
        "pool_buy_hold": _relative(buy_hold_path),
        "signal_only": _relative(signal_only_path) if signal_only_path.exists() else None,
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "lester_overlay_readiness_gate.json"
    md_path = output_dir / "lester_overlay_readiness_gate.md"
    json_path.write_text(json.dumps(report, indent=1), encoding="utf-8")
    md_path.write_text(render_lester_overlay_readiness_markdown(report), encoding="utf-8")

    print(json.dumps({
        "output_dir": str(output_dir),
        "status": report["verdict"]["status"],
        "claim_gates": {
            name: {
                "provenance_tag": gate["provenance_tag"],
                "allowed": gate["allowed"],
                "usable_days": gate["usable_days"],
            }
            for name, gate in report["claim_gates"].items()
        },
    }, indent=1))


if __name__ == "__main__":
    main()
