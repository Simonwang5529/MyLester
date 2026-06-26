#!/usr/bin/env python3
"""Batch outcome labeling for experience_replay rows.

Usage:
  uv run python scripts/backfill_experience_outcomes.py
  uv run python scripts/backfill_experience_outcomes.py --dry-run
  uv run python scripts/backfill_experience_outcomes.py --benchmark SPY --min-forward-days 30
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from mypeice.agents.investment.experience_backfill import (
    compute_labeling_quality,
    run_backfill,
)
from mypeice.agents.investment.experience_replay import ExperienceReplayService
from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.storage import InvestmentStore


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Batch-label experience_replay outcomes")
    p.add_argument("--benchmark",        default="QQQ",  help="Benchmark ticker (default: QQQ)")
    p.add_argument("--min-forward-days", type=int, default=21, help="Min age of rows to label")
    p.add_argument("--dry-run",          action="store_true", help="Compute but do not write")
    p.add_argument("--output-dir",       default=".", help="Directory for JSON output files")
    p.add_argument("--no-rebuild",       action="store_true", help="Skip pattern rebuild after labeling")
    return p.parse_args()


def main() -> None:
    args = _parse_args()
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    store         = InvestmentStore()
    price_service = PriceService()

    print(f"[backfill] Starting — benchmark={args.benchmark}, min_forward_days={args.min_forward_days}, dry_run={args.dry_run}")

    # Phase 1: Label
    label_result = run_backfill(
        store=store,
        price_provider=price_service,
        benchmark=args.benchmark,
        min_forward_days=args.min_forward_days,
        dry_run=args.dry_run,
    )
    print(f"[backfill] Labeled: {label_result['labeled']:,}  Skipped: {label_result['skipped']:,}  Tickers: {label_result['tickers_processed']}")

    # Phase 2: Quality gate
    quality = compute_labeling_quality(store)
    print(f"[backfill] Coverage: {quality['coverage_pct']:.1f}%  Gate open: {quality['gate_open']}")

    labeling_report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "backfill": label_result,
        "quality": quality,
    }
    labeling_path = output_dir / "experience_labeling_report.json"
    if not args.dry_run:
        labeling_path.write_text(json.dumps(labeling_report, indent=2, default=str))
        print(f"[backfill] Wrote {labeling_path}")

    # Phase 3: Rebuild patterns
    if not args.dry_run and not args.no_rebuild:
        svc = ExperienceReplayService(store=store)
        rebuild = svc.rebuild_patterns()
        print(f"[backfill] Patterns rebuilt: {rebuild['pattern_count']} patterns from {rebuild['sample_count']:,} samples")
        patterns_path = output_dir / "experience_patterns_rebuilt.json"
        patterns_path.write_text(json.dumps({"generated_at": labeling_report["generated_at"], "rebuild": rebuild}, indent=2))
        print(f"[backfill] Wrote {patterns_path}")
    else:
        print("[backfill] Skipping pattern rebuild (dry_run or --no-rebuild)")

    if not quality["gate_open"]:
        print(f"\n⚠  Coverage is {quality['coverage_pct']:.1f}% — below 80% gate. Do not enable experience ranking yet.")
    else:
        print(f"\n✓  Coverage {quality['coverage_pct']:.1f}% exceeds 80% gate. Ready for walk-forward validation.")


if __name__ == "__main__":
    main()
