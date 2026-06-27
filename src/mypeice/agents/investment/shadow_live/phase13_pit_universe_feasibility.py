from __future__ import annotations

import json
import re
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any


DEFAULT_HORIZONS = (5, 10, 21)
DEFAULT_MIN_EFFECTIVE_N = 20.0
DAILY_SELECTOR_RE = re.compile(r"daily_selector_(\d{4}-\d{2}-\d{2})(?:_|\.json)")
REJECTED_PATH_TOKENS = (
    "pool74",
    "pool_74",
    "current_universe",
    "candidate_selection_dataset",
    "daily_leader_filter_signal_rows",
    "full_agent_replay_2018_2026",
)


def build_pit_universe_feasibility_audit(
    roots: list[str | Path],
    *,
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
    min_effective_n: float = DEFAULT_MIN_EFFECTIVE_N,
) -> dict[str, Any]:
    source_records: list[dict[str, Any]] = []
    rejected_sources: list[dict[str, Any]] = []

    for path in _candidate_files(roots):
        classification = _classify_path(path)
        if classification["accepted"]:
            record = _daily_selector_record(path, classification)
            if record is not None:
                source_records.append(record)
            else:
                rejected_sources.append({
                    "path": str(path),
                    "reason": "unreadable_or_not_candidate_snapshot",
                    "source_type": classification["source_type"],
                })
        elif classification["reason"] != "irrelevant":
            rejected_sources.append({
                "path": str(path),
                "reason": classification["reason"],
                "source_type": classification["source_type"],
            })

    groups = _group_source_records(source_records)
    horizon_requirements = _horizon_requirements(
        horizons=horizons,
        min_effective_n=min_effective_n,
    )
    best_group = max(groups, key=lambda row: row["unique_day_count"], default=None)
    verdict = _verdict(best_group, horizon_requirements)
    return {
        "source": "phase13_pit_universe_feasibility_audit",
        "warning": "observation-only feasibility audit; no alpha or execution rule is promoted",
        "roots": [str(Path(root)) for root in roots],
        "accepted_source_count": len(source_records),
        "rejected_source_count": len(rejected_sources),
        "unique_pit_day_count": len({row["as_of"] for row in source_records}),
        "best_source": best_group,
        "source_groups": groups,
        "rejected_sources_sample": rejected_sources[:100],
        "horizon_requirements": horizon_requirements,
        "verdict": verdict,
        "evidence_grade": {
            "grade": "feasibility_only_not_edge_evidence",
            "promotion_status": "promotes_nothing",
            "source_contract": "point_in_time_candidate_snapshot_inventory",
            "claim_scope": "can_we_build_a_long_history_pit_universe_not_whether_leader_filter_has_edge",
            "limitations": [
                "does_not_measure_forward_alpha",
                "does_not_use_current_pool_as_historical_universe",
                "derived_attribution_datasets_are_rejected_as_universe_sources",
                "requires separate forward-return panel after PIT universe is chosen",
            ],
        },
    }


def _candidate_files(roots: list[str | Path]) -> list[Path]:
    out: list[Path] = []
    seen: set[Path] = set()
    for root_value in roots:
        root = Path(root_value)
        if not root.exists():
            continue
        paths = [root] if root.is_file() else root.rglob("*")
        for path in paths:
            if not path.is_file() or path.suffix.lower() not in {".json", ".csv", ".jsonl"}:
                continue
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            out.append(path)
    return sorted(out)


def _classify_path(path: Path) -> dict[str, Any]:
    text = str(path).lower()
    name = path.name.lower()
    for token in REJECTED_PATH_TOKENS:
        if token in text:
            return {
                "accepted": False,
                "reason": f"rejected_non_pit_or_derived_source:{token}",
                "source_type": "rejected_non_pit_source",
            }
    if "daily_selector_artifacts" in text and name.startswith("daily_selector_") and name.endswith(".json"):
        return {
            "accepted": True,
            "reason": "accepted_daily_selector_candidate_snapshot",
            "source_type": "daily_selector_artifact",
        }
    if name == "selection_trace.json":
        return {
            "accepted": False,
            "reason": "selection_trace_is_candidate_trace_not_long_history_universe_source",
            "source_type": "selection_trace",
        }
    if "daily_selector" in name and name.endswith(".json"):
        return {
            "accepted": False,
            "reason": "daily_selector_like_file_outside_daily_selector_artifacts",
            "source_type": "daily_selector_like",
        }
    return {"accepted": False, "reason": "irrelevant", "source_type": "unknown"}


def _daily_selector_record(path: Path, classification: dict[str, Any]) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    rows = payload.get("rows")
    if not isinstance(rows, list):
        return None
    as_of = str(payload.get("as_of") or _date_from_name(path) or "")
    if not as_of:
        return None
    ticker_count = len({
        str(row.get("ticker") or "").upper()
        for row in rows
        if isinstance(row, dict) and str(row.get("ticker") or "").strip()
    })
    rows_with_active = sum(
        1 for row in rows
        if isinstance(row, dict) and isinstance(row.get("active_factor_values"), dict)
    )
    rows_with_leader = sum(
        1 for row in rows
        if isinstance(row, dict) and row.get("leader_filter_status") is not None
    )
    source_root = _source_root(path)
    return {
        "path": str(path),
        "source_root": source_root,
        "source_type": classification["source_type"],
        "as_of": as_of,
        "snapshot_timestamp": _snapshot_timestamp(path),
        "row_count": len(rows),
        "ticker_count": ticker_count,
        "candidate_count": _int_or_none(payload.get("candidate_count")) or len(rows),
        "pit_decision_fields_only": bool(payload.get("pit_decision_fields_only")),
        "forbidden_fields_removed": bool(payload.get("forbidden_fields_removed")),
        "rows_with_active_factor_values": rows_with_active,
        "rows_with_leader_filter_status": rows_with_leader,
    }


def _group_source_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        grouped[str(record["source_root"])].append(record)
    out: list[dict[str, Any]] = []
    for source_root, rows in sorted(grouped.items()):
        unique_days = sorted({str(row["as_of"]) for row in rows})
        candidate_counts = [_int_or_none(row.get("candidate_count")) for row in rows]
        candidate_counts = [value for value in candidate_counts if value is not None]
        active_rows = sum(int(row.get("rows_with_active_factor_values") or 0) for row in rows)
        total_rows = sum(int(row.get("row_count") or 0) for row in rows)
        leader_rows = sum(int(row.get("rows_with_leader_filter_status") or 0) for row in rows)
        out.append({
            "source_root": source_root,
            "source_type": "daily_selector_artifact",
            "unique_day_count": len(unique_days),
            "snapshot_count": len(rows),
            "start_date": unique_days[0] if unique_days else None,
            "end_date": unique_days[-1] if unique_days else None,
            "avg_candidate_count": round(statistics.fmean(candidate_counts), 2) if candidate_counts else 0.0,
            "min_candidate_count": min(candidate_counts) if candidate_counts else 0,
            "max_candidate_count": max(candidate_counts) if candidate_counts else 0,
            "active_factor_value_row_rate": round(active_rows / total_rows, 6) if total_rows else 0.0,
            "leader_filter_status_row_rate": round(leader_rows / total_rows, 6) if total_rows else 0.0,
            "pit_decision_fields_only_rate": round(
                sum(1 for row in rows if row.get("pit_decision_fields_only")) / len(rows),
                6,
            ) if rows else 0.0,
            "forbidden_fields_removed_rate": round(
                sum(1 for row in rows if row.get("forbidden_fields_removed")) / len(rows),
                6,
            ) if rows else 0.0,
            "sample_paths": [row["path"] for row in rows[:5]],
        })
    out.sort(key=lambda row: (-row["unique_day_count"], row["source_root"]))
    return out


def _horizon_requirements(
    *,
    horizons: tuple[int, ...],
    min_effective_n: float,
) -> dict[str, dict[str, Any]]:
    return {
        str(horizon): {
            "horizon": horizon,
            "min_effective_n": min_effective_n,
            "newey_west_lag_assumption": horizon,
            "required_unique_pit_days": int(min_effective_n * (horizon + 1)),
        }
        for horizon in horizons
    }


def _verdict(best_group: dict[str, Any] | None, horizon_requirements: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if best_group is None:
        return {
            "status": "NO_PIT_UNIVERSE_SOURCE_FOUND",
            "recommended_next_step": "park_long_history_edge_test_and_continue_forward_capture",
            "reason": "No accepted daily selector candidate snapshots were found.",
        }
    day_count = int(best_group.get("unique_day_count") or 0)
    ready = [
        horizon for horizon, requirement in horizon_requirements.items()
        if day_count >= int(requirement["required_unique_pit_days"])
    ]
    if not ready:
        return {
            "status": "PIT_SOURCE_AVAILABLE_BUT_NOT_POWERED",
            "recommended_next_step": "do_not_run_powered_null_yet",
            "reason": (
                f"Best PIT source has {day_count} unique days, below the shortest "
                f"required horizon gate of {min(r['required_unique_pit_days'] for r in horizon_requirements.values())} days."
            ),
            "ready_horizons": [],
        }
    return {
        "status": "PIT_SOURCE_AVAILABLE_FOR_POWERED_NULL",
        "recommended_next_step": "run_long_history_daily_live_formula_probe_on_best_pit_source",
        "reason": f"Best PIT source has {day_count} unique days.",
        "ready_horizons": ready,
    }


def _source_root(path: Path) -> str:
    parts = path.parts
    if "daily_selector_artifacts" in parts:
        idx = parts.index("daily_selector_artifacts")
        return str(Path(*parts[:idx + 1]))
    return str(path.parent)


def _date_from_name(path: Path) -> str | None:
    match = DAILY_SELECTOR_RE.search(path.name)
    return match.group(1) if match else None


def _snapshot_timestamp(path: Path) -> str | None:
    match = re.search(r"daily_selector_(\d{4}-\d{2}-\d{2})_([0-9]+)\.json$", path.name)
    if not match:
        return None
    return f"{match.group(1)}_{match.group(2)}"


def _int_or_none(value: Any) -> int | None:
    try:
        if value is None or value == "":
            return None
        return int(float(value))
    except Exception:
        return None
