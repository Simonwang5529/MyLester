from __future__ import annotations

import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mypeice.agents.investment.experience_backfill import (
    compute_labeling_quality,
    run_backfill,
)
from mypeice.agents.investment.experience_replay import ExperienceReplayService
from mypeice.agents.investment.experience_walkforward import MODES, run_walkforward
from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.storage import InvestmentStore

_SQLITE_SIDECARES = ("-wal", "-shm", "-journal")


def backup_sqlite_database(
    db_path: str | Path,
    *,
    backup_dir: str | Path | None = None,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """Copy a SQLite database and any sidecar files to a timestamped backup."""
    source = Path(db_path).expanduser().resolve()
    if not source.exists():
        raise FileNotFoundError(f"SQLite database not found: {source}")

    stamp = timestamp or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target_dir = Path(backup_dir).expanduser().resolve() if backup_dir else source.parent
    target_dir.mkdir(parents=True, exist_ok=True)

    backup_base = target_dir / f"{source.name}.backup-{stamp}"
    copied_files: list[dict[str, Any]] = []

    def _copy(src: Path, dst: Path) -> None:
        shutil.copy2(src, dst)
        copied_files.append(
            {
                "source": str(src),
                "target": str(dst),
                "size_bytes": src.stat().st_size,
            }
        )

    _copy(source, backup_base)
    for suffix in _SQLITE_SIDECARES:
        sidecar = source.with_name(f"{source.name}{suffix}")
        if sidecar.exists():
            _copy(sidecar, backup_base.with_name(f"{backup_base.name}{suffix}"))

    return {
        "source_db": str(source),
        "backup_dir": str(target_dir),
        "backup_base": str(backup_base),
        "copied_files": copied_files,
    }


def build_experience_decision(
    summary_all_windows: dict[str, dict[str, Any]],
    *,
    coverage_pct: float,
    gate_open: bool,
) -> dict[str, Any]:
    """Return the conservative ranking decision for experience replay."""
    legacy = summary_all_windows.get("LEGACY", {})
    hybrid = summary_all_windows.get("HYBRID", {})
    nextgen = summary_all_windows.get("NEXTGEN", {})

    legacy_top1 = float(legacy.get("mean_top1_alpha") or 0.0)
    hybrid_top1 = float(hybrid.get("mean_top1_alpha") or 0.0)
    nextgen_top1 = float(nextgen.get("mean_top1_alpha") or 0.0)

    if not gate_open:
        recommendation = "KEEP_LEGACY_EXPERIENCE_RESEARCH_ONLY"
        rationale = (
            f"Labeling coverage is {coverage_pct:.2f}% which is below the 80% gate. "
            "Keep experience as research-only until coverage is materially higher."
        )
    elif hybrid_top1 > legacy_top1 + 0.005:
        recommendation = "ENABLE_HYBRID"
        rationale = (
            f"HYBRID mean Top1 alpha ({hybrid_top1:.4f}) exceeds LEGACY ({legacy_top1:.4f}) "
            "by a margin large enough to justify a cautious rollout. "
            "Enable HYBRID and keep NEXTGEN under review."
        )
    elif legacy_top1 > 0:
        recommendation = "KEEP_LEGACY_EXPERIENCE_RESEARCH_ONLY"
        rationale = (
            f"HYBRID ({hybrid_top1:.4f}) did not improve on LEGACY ({legacy_top1:.4f}) "
            "by a meaningful margin. "
            "Keep experience as research-only shadow signal."
        )
    else:
        recommendation = "INSUFFICIENT_DATA"
        rationale = "Top1 alpha is non-positive across all modes. Extend labeling before promoting any mode."

    return {
        "recommendation": recommendation,
        "rationale": rationale,
        "legacy_top1_alpha": round(legacy_top1, 6),
        "hybrid_top1_alpha": round(hybrid_top1, 6),
        "nextgen_top1_alpha": round(nextgen_top1, 6),
        "labeling_coverage_pct": round(coverage_pct, 2),
        "coverage_gate_open": gate_open,
    }


def run_experience_backfill_and_walkforward(
    *,
    store: InvestmentStore,
    price_provider: PriceService,
    benchmark: str = "QQQ",
    min_forward_days: int = 21,
    dry_run: bool = False,
    window_names: tuple[str, ...] = ("3M", "6M", "12M", "18M"),
) -> dict[str, Any]:
    """Run backfill, rebuild patterns, and layered walk-forward evaluation."""
    backfill_result = run_backfill(
        store=store,
        price_provider=price_provider,
        benchmark=benchmark,
        min_forward_days=min_forward_days,
        dry_run=dry_run,
    )
    quality = compute_labeling_quality(store)
    replay = ExperienceReplayService(store=store, min_labeling_coverage=0.80)

    if dry_run:
        rebuild_report: dict[str, Any] = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": "skipped",
            "dry_run": True,
            "no_rebuild": True,
        }
    else:
        rebuild_report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": "rebuilt",
            "rebuild": replay.rebuild_patterns(),
        }

    all_window_results: dict[str, dict[str, Any]] = {}
    aggregated_top1: dict[str, list[float]] = {mode: [] for mode in MODES}
    for window_name in window_names:
        result = run_walkforward(store=store, window_name=window_name)
        all_window_results[window_name] = result
        for mode in MODES:
            mean_top1 = (result.get("summary") or {}).get(mode, {}).get("mean_top1_alpha")
            if mean_top1 is not None:
                aggregated_top1[mode].append(float(mean_top1))

    aggregate_summary: dict[str, dict[str, Any]] = {}
    for mode in MODES:
        values = aggregated_top1[mode]
        aggregate_summary[mode] = {
            "mean_top1_alpha": round(sum(values) / len(values), 6) if values else None,
            "window_sizes_measured": len(values),
        }

    ranking_status = replay.ranking_status()
    decision = build_experience_decision(
        aggregate_summary,
        coverage_pct=float(ranking_status.get("labeling_coverage_pct") or 0.0),
        gate_open=bool(ranking_status.get("can_influence_ranking")),
    )

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "backfill": backfill_result,
        "quality": quality,
        "pattern_rebuild": rebuild_report,
        "window_results": all_window_results,
        "aggregate_summary": aggregate_summary,
        "ranking_status": ranking_status,
        "decision_rule_output": decision,
        "dry_run": dry_run,
        "benchmark": str(benchmark).upper(),
        "min_forward_days": int(min_forward_days),
    }
