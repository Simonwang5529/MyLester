#!/usr/bin/env python3
"""Build a shareable failure-memory replay dataset package."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_float(value: Any, default: Any = None) -> Any:
    try:
        if value is None:
            return default
        if isinstance(value, (int, float)):
            return float(value)
        return float(value)
    except (TypeError, ValueError):
        return default


def summarize_result(path: Path) -> Dict[str, Any]:
    """Extract a compact summary from a replay JSON for quick browsing."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"path": str(path), "parse_error": "failed_to_load_json"}

    cfg = data.get("config", {}) if isinstance(data, dict) else {}
    lm = data.get("layer_metrics", {}) if isinstance(data, dict) else {}
    deploy = lm.get("deployment", {})
    trade = deploy.get("trade_metrics", {})
    portfolio = lm.get("portfolio", {})

    return {
        "path": str(path),
        "config": {
            "start_date": cfg.get("start_date"),
            "end_date": cfg.get("end_date"),
            "max_position_pct": cfg.get("max_position_pct"),
            "profile": cfg.get("profile"),
        },
        "metrics": {
            "total_return": safe_float(portfolio.get("total_return")),
            "max_drawdown": safe_float(portfolio.get("max_drawdown")),
            "median_return": safe_float(trade.get("median_return")),
            "mean_alpha": safe_float(trade.get("mean_alpha")),
            "win_rate": safe_float(trade.get("win_rate")),
            "hard_stop": safe_float(trade.get("hard_stop")),
            "hard_stop_ratio": safe_float(trade.get("hard_stop_ratio")),
        },
        "failure_memory": {
            "blocked_count": safe_float((deploy.get("failure_memory_audit", {}) or {}).get("blocked_count")),
            "alpha_saved_20d": safe_float((deploy.get("failure_memory_audit", {}) or {}).get("alpha_saved_20d")),
            "alpha_lost_20d": safe_float((deploy.get("failure_memory_audit", {}) or {}).get("alpha_lost_20d")),
        },
        "memory_action": (deploy.get("memory_action_audit", {}).get("by_action", {}))
        if isinstance(deploy.get("memory_action_audit"), dict)
        else {},
        "shakeout": deploy.get("shakeout_guard", {}),
        "memory_intervention_audit": {
            "sample_size": safe_float(
                (deploy.get("memory_intervention_audit", {}) or {}).get("sample_size")
            ),
            "blocked_count": safe_float(
                (deploy.get("memory_intervention_audit", {}) or {}).get("blocked_count")
            ),
            "memory_saved_alpha": safe_float(
                (deploy.get("memory_intervention_audit", {}) or {}).get("memory_saved_alpha")
            ),
            "memory_lost_alpha": safe_float(
                (deploy.get("memory_intervention_audit", {}) or {}).get("memory_lost_alpha")
            ),
            "missed_winner_count": safe_float(
                (deploy.get("memory_intervention_audit", {}) or {}).get("missed_winner_count")
            ),
        },
        "memory_intervention_example_count": safe_float(
            len((deploy.get("memory_intervention_examples") or []))
        ),
    }


def _extract_memory_intervention_examples(path: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []

    if not isinstance(data, dict):
        return []

    deployment = data.get("layer_metrics", {}).get("deployment", {})
    if not isinstance(deployment, dict):
        return []

    examples = deployment.get("memory_intervention_examples")
    if isinstance(examples, list):
        return [row for row in examples if isinstance(row, dict)]

    fallback = (deployment.get("memory_intervention_audit", {}) or {}).get("rows")
    if isinstance(fallback, list):
        return [row for row in fallback if isinstance(row, dict)]
    return []


def _build_memory_intervention_sqlite(
    source_files: list[Path],
    sqlite_path: Path,
) -> None:
    if not source_files:
        return

    conn = sqlite3.connect(sqlite_path)
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS memory_intervention_examples (
                run_id TEXT NOT NULL,
                run_file TEXT NOT NULL,
                run_profile TEXT,
                run_start_date TEXT,
                run_end_date TEXT,
                run_max_position_pct REAL,
                row_idx INTEGER NOT NULL,
                ticker TEXT,
                raw_rank INTEGER,
                memory_rank INTEGER,
                raw_score REAL,
                memory_adjusted_score REAL,
                memory_action TEXT,
                would_block INTEGER,
                memory_adjustment REAL,
                context_key TEXT,
                future_5d_alpha REAL,
                future_10d_alpha REAL,
                future_20d_alpha REAL,
                entry_date TEXT,
                would_have_entry_date TEXT,
                entry_rank_bucket TEXT,
                entry_quality_bucket TEXT,
                extension_bucket TEXT,
                regime TEXT,
                thesis TEXT,
                grade TEXT,
                memory_state TEXT,
                PRIMARY KEY (run_id, row_idx)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_mi_ctx ON memory_intervention_examples(context_key)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_mi_ticker ON memory_intervention_examples(ticker)")

        inserted = 0
        for run_file in source_files:
            try:
                data = json.loads(run_file.read_text(encoding="utf-8"))
            except Exception:
                continue

            cfg = data.get("config", {}) if isinstance(data, dict) else {}
            examples = _extract_memory_intervention_examples(run_file)
            if not examples:
                continue

            run_id = f"{cfg.get('profile') or ''}|{cfg.get('start_date') or ''}|{cfg.get('end_date') or ''}|{run_file.name}"
            for idx, item in enumerate(examples):
                conn.execute(
                    """
                    INSERT OR REPLACE INTO memory_intervention_examples (
                        run_id, run_file, run_profile, run_start_date, run_end_date,
                        run_max_position_pct, row_idx, ticker, raw_rank, memory_rank,
                        raw_score, memory_adjusted_score, memory_action, would_block,
                        memory_adjustment, context_key, future_5d_alpha, future_10d_alpha,
                        future_20d_alpha, entry_date, would_have_entry_date, entry_rank_bucket,
                        entry_quality_bucket, extension_bucket, regime, thesis, grade, memory_state
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        run_id,
                        str(run_file),
                        cfg.get("profile"),
                        cfg.get("start_date"),
                        cfg.get("end_date"),
                        safe_float(cfg.get("max_position_pct")),
                        idx,
                        item.get("ticker"),
                        item.get("raw_rank"),
                        item.get("memory_rank"),
                        safe_float(item.get("raw_score")),
                        safe_float(item.get("memory_adjusted_score")),
                        item.get("memory_action"),
                        1 if bool(item.get("would_block") or item.get("memory_would_block")) else 0,
                        safe_float(item.get("memory_adjustment")),
                        item.get("context_key"),
                        safe_float(item.get("future_5d_alpha")),
                        safe_float(item.get("future_10d_alpha")),
                        safe_float(item.get("future_20d_alpha")),
                        item.get("entry_date"),
                        item.get("would_have_entry_date"),
                        item.get("entry_rank_bucket"),
                        item.get("entry_quality_bucket"),
                        item.get("extension_bucket"),
                        item.get("regime"),
                        item.get("thesis"),
                        item.get("grade"),
                        item.get("memory_state"),
                    ),
                )
                inserted += 1
        conn.commit()
        print(f"Memory intervention table exported: {sqlite_path} ({inserted} rows)")
    finally:
        conn.close()


def build_bundle(source_dir: Path, patterns: List[str], out_dir: Path, name: str, include_non_json: bool, create_zip: bool) -> Path:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    bundle_dir = out_dir / f"{name}_{ts}"
    bundle_dir.mkdir(parents=True, exist_ok=True)

    matched: List[Path] = []
    for pattern in patterns:
        matched.extend(sorted(source_dir.glob(pattern)))

    if include_non_json:
        extras = [
            p
            for p in source_dir.glob("**/*")
            if p.is_file() and p.suffix in {".csv", ".ndjson", ".log", ".txt", ".md"}
        ]
        matched.extend(extras)

    # dedupe
    seen = set()
    files: List[Path] = []
    for p in matched:
        if str(p) in seen:
            continue
        seen.add(str(p))
        files.append(p)

    if not files:
        raise SystemExit(f"No files matched patterns: {patterns}")

    summary_rows: List[Dict[str, Any]] = []
    for path in files:
        rel = path.name
        target = bundle_dir / rel
        shutil.copy2(path, target)

        row = {
            "file": rel,
            "size_bytes": path.stat().st_size,
            "sha256": sha256_file(path),
            "source_path": str(path),
        }
        if path.suffix.lower() == ".json":
            row["preview"] = summarize_result(path)
        summary_rows.append(row)

    manifest = {
        "exported_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_dir": str(source_dir),
        "patterns": patterns,
        "include_non_json": include_non_json,
        "file_count": len(summary_rows),
        "files": summary_rows,
    }
    manifest_path = bundle_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    readme = """# Failure Memory Replay Dataset

This bundle contains replay artifacts for failure-memory experiments.

How to inspect:

- `manifest.json`: summary + hash for each copied file.
- JSON files: replay output with full raw results for each run.

Fields in `preview`:
- `config`: start/end dates, profile, max_position_pct.
- `metrics`: total_return, max_drawdown, median_return, mean_alpha, win_rate, hard_stop, hard_stop_ratio.
- `failure_memory`: blocked_count, alpha_saved_20d, alpha_lost_20d.
- `memory_intervention_audit`: sample_size, blocked_count, memory_saved_alpha, memory_lost_alpha, missed_winner_count.
- `memory_intervention_example_count`: number of per-candidate intervention rows included for this run.

SQLite export (when `--memory-intervention-sqlite` is set):
- `memory_intervention_examples` table with per-candidate rows (ticker/context/scores/5d/10d/20d alpha).
"""
    (bundle_dir / "README.md").write_text(readme, encoding="utf-8")

    if create_zip:
        zip_path = bundle_dir.with_suffix(".zip")
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for path in bundle_dir.rglob("*"):
                if path.is_file():
                    zf.write(path, arcname=path.relative_to(bundle_dir))
        # Keep directory for traceability and return zip for download.
        print(f"Bundle exported to: {zip_path}")
        return zip_path

    print(f"Bundle exported to: {bundle_dir}")
    return bundle_dir


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Export failure-memory backtest outputs as a download-ready dataset.")
    parser.add_argument(
        "--source-dir",
        default="tmp",
        help="Directory containing replay outputs (default: tmp)",
    )
    parser.add_argument(
        "--pattern",
        action="append",
        default=None,
        help="Glob pattern under source-dir (repeatable).",
    )
    parser.add_argument("--out-dir", default="tmp", help="Where to write the exported bundle.")
    parser.add_argument("--name", default="failure_memory_dataset", help="Bundle name prefix.")
    parser.add_argument("--include-non-json", action="store_true", help="Also include csv/log/ndjson/md/txt files")
    parser.add_argument("--no-zip", action="store_true", help="Keep uncompressed folder only.")
    parser.add_argument("--only", help="Comma-separated explicit file names to include from source-dir; overrides patterns.")
    parser.add_argument(
        "--memory-intervention-sqlite",
        help="Export memory_intervention_examples into this sqlite file.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    source_dir = Path(args.source_dir).expanduser().resolve()
    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.only:
        file_names = [p.strip() for p in args.only.split(",") if p.strip()]
        files = [source_dir / p for p in file_names]
        build_files = []
        for path in files:
            if not path.exists():
                raise SystemExit(f"Missing file: {path}")
            if not path.is_file():
                raise SystemExit(f"Not a file: {path}")
            build_files.append(path)
        matched = build_files
    else:
        patterns = args.pattern or ["fm_*.json"]

    if args.only:
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        bundle_dir = out_dir / f"{args.name}_{ts}"
        bundle_dir.mkdir(parents=True, exist_ok=True)

        summary_rows: List[Dict[str, Any]] = []
        for path in matched:
            target = bundle_dir / path.name
            shutil.copy2(path, target)
            row = {
                "file": path.name,
                "size_bytes": path.stat().st_size,
                "sha256": sha256_file(path),
                "source_path": str(path),
            }
            if path.suffix.lower() == ".json":
                row["preview"] = summarize_result(path)
            summary_rows.append(row)

        manifest = {
            "exported_at_utc": datetime.now(timezone.utc).isoformat(),
            "source_dir": str(source_dir),
            "patterns": ["--only"],
            "include_non_json": args.include_non_json,
            "file_count": len(summary_rows),
            "files": summary_rows,
        }
        (bundle_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        readme = "# Failure Memory Replay Dataset\n\nExplicit file selection via `--only`.\n"
        (bundle_dir / "README.md").write_text(readme, encoding="utf-8")

        if args.no_zip:
            print(f"Bundle exported to: {bundle_dir}")
            if args.memory_intervention_sqlite:
                _build_memory_intervention_sqlite(matched, Path(args.memory_intervention_sqlite))
            return
        zip_path = bundle_dir.with_suffix(".zip")
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for p in bundle_dir.rglob("*"):
                if p.is_file():
                    zf.write(p, arcname=p.relative_to(bundle_dir))
        print(f"Bundle exported to: {zip_path}")
        if args.memory_intervention_sqlite:
            _build_memory_intervention_sqlite(matched, Path(args.memory_intervention_sqlite))
        return

    build_bundle(
        source_dir=source_dir,
        patterns=patterns,
        out_dir=out_dir,
        name=args.name,
        include_non_json=args.include_non_json,
        create_zip=not args.no_zip,
    )

    if args.memory_intervention_sqlite:
        all_json: List[Path] = []
        for pattern in patterns:
            all_json.extend(sorted(source_dir.glob(pattern)))
        all_json = sorted(set(all_json))
        _build_memory_intervention_sqlite(all_json, Path(args.memory_intervention_sqlite))


if __name__ == "__main__":
    main()
