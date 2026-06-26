#!/usr/bin/env python
"""Backfill experience_replay from historical replay JSON artifacts."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from mypeice.agents.investment.experience_replay import ExperienceReplayService
from mypeice.agents.investment.storage import InvestmentStore


def _load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _iter_history_files(pathspecs: list[str]) -> list[Path]:
    files: list[Path] = []
    for pathspec in pathspecs:
        path = Path(pathspec).expanduser()
        if path.is_dir():
            files.extend(sorted(path.glob("**/*.json")))
            continue
        matches = sorted(Path(".").glob(str(path)))
        if not matches:
            matches = [path]
        files.extend(matches)
    unique: list[Path] = []
    seen = set()
    for file in files:
        file = file.expanduser().resolve()
        if not file.exists():
            continue
        if file not in seen:
            unique.append(file)
            seen.add(file)
    return unique


def run_import(
    *,
    files: list[Path],
    db_path: str | None,
    buffer_limit: int,
    dry_run: bool,
) -> dict[str, Any]:
    store = InvestmentStore(db_path=db_path)
    service = ExperienceReplayService(store=store, buffer_limit=buffer_limit)
    total = 0
    saved = 0
    updated = 0
    skipped = 0
    errors: list[dict[str, str]] = []

    for file in files:
        try:
            payload = _load_json(file)
        except Exception as exc:
            errors.append({"file": str(file), "error": f"load_json_failed:{exc}"})
            continue
        scorecard_rows = payload.get("scorecard_rows") or []
        trades = payload.get("trades") or []
        world_snapshots = payload.get("world_snapshots") or []
        result = service.ingest_scorecard_rows(
            scorecard_rows=list(scorecard_rows),
            trades=list(trades),
            world_snapshots=list(world_snapshots),
            source=file.stem,
            dry_run=dry_run,
            rebuild_patterns=False,
        )
        total += int(result.get("saved", 0) or 0) + int(result.get("updated", 0) or 0)
        saved += int(result.get("saved", 0))
        updated += int(result.get("updated", 0))
        skipped += int(result.get("skipped", 0))
    if dry_run:
        final_patterns = {"agent": "experience_replay", "status": "dry_run"}
        ranking_status = service.ranking_status()
    else:
        final_patterns = service.rebuild_patterns()
        ranking_status = service.ranking_status()
    return {
        "status": "ok" if not errors else "partial",
        "files": len(files),
        "errors": errors,
        "total_processed": total,
        "saved": saved,
        "updated": updated,
        "skipped": skipped,
        "ranking_status": ranking_status,
        "patterns": final_patterns,
        "dry_run": dry_run,
        "buffer_limit": buffer_limit,
        "db_path": str(store.db_path),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Import historical scorecard rows into experience_replay.",
    )
    parser.add_argument(
        "--files",
        action="append",
        required=False,
        help="Glob or path to source JSON file. Can be repeated.",
    )
    parser.add_argument(
        "--history-dir",
        default="tmp",
        help="Directory to scan when no --files is provided.",
    )
    parser.add_argument(
        "--db-path",
        default=os.getenv("MYPEICE_INVESTMENT_DB"),
        help="Optional SQLite DB path override.",
    )
    parser.add_argument("--buffer-limit", type=int, default=100000, help="experience_replay buffer size.")
    parser.add_argument("--dry-run", action="store_true", help="Parse files and report but do not write.")
    args = parser.parse_args()

    files = args.files or [f"{args.history_dir}/*.json"]
    resolved = _iter_history_files(files)
    report = run_import(
        files=resolved,
        db_path=args.db_path,
        buffer_limit=args.buffer_limit,
        dry_run=args.dry_run,
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
