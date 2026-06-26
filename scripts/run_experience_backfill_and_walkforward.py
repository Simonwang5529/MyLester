#!/usr/bin/env python3
"""Safely run experience backfill, rebuild patterns, and walk-forward validation."""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mypeice.agents.investment.experience_workflow import (
    backup_sqlite_database,
    run_experience_backfill_and_walkforward,
)
from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.storage import InvestmentStore


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Backfill experience labels, rebuild patterns, and run walk-forward validation."
    )
    parser.add_argument("--db-path", default=os.getenv("MYPEICE_INVESTMENT_DB"), help="Optional SQLite path override.")
    parser.add_argument("--benchmark", default="QQQ", help="Benchmark ticker for alpha calculations.")
    parser.add_argument(
        "--min-forward-days",
        type=int,
        default=21,
        help="Only label rows older than this many days.",
    )
    parser.add_argument("--output-dir", default=".", help="Directory for the JSON reports.")
    parser.add_argument("--backup-dir", default=None, help="Optional directory for the SQLite backup copy.")
    parser.add_argument("--dry-run", action="store_true", help="Compute outputs but do not write backfill changes.")
    parser.add_argument("--no-backup", action="store_true", help="Skip creating a SQLite backup before writes.")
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

    backup_report: dict[str, Any] | None = None
    if not args.dry_run and not args.no_backup:
        backup_report = backup_sqlite_database(db_path, backup_dir=args.backup_dir)

    store = InvestmentStore(db_path=db_path)
    price_service = PriceService()
    report = run_experience_backfill_and_walkforward(
        store=store,
        price_provider=price_service,
        benchmark=args.benchmark,
        min_forward_days=args.min_forward_days,
        dry_run=args.dry_run,
    )
    report["backup"] = backup_report

    timestamp = datetime.now(timezone.utc).isoformat()
    label_report = {
        "generated_at": timestamp,
        "backfill": report["backfill"],
        "quality": report["quality"],
        "dry_run": args.dry_run,
        "benchmark": str(args.benchmark).upper(),
        "backup": backup_report,
    }
    walkforward_report = {
        "generated_at": timestamp,
        "window_results": report["window_results"],
        "aggregate_summary": report["aggregate_summary"],
        "ranking_status": report["ranking_status"],
        "decision_rule_output": report["decision_rule_output"],
        "dry_run": args.dry_run,
        "benchmark": str(args.benchmark).upper(),
        "min_forward_days": int(args.min_forward_days),
        "backup": backup_report,
    }

    _write_json(output_dir / "experience_labeling_report.json", label_report)
    _write_json(output_dir / "experience_patterns_rebuilt.json", report["pattern_rebuild"])
    _write_json(output_dir / "ranking_mode_walkforward_after_experience_backfill.json", walkforward_report)
    _write_json(output_dir / "experience_backfill_walkforward_report.json", report)

    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main()
