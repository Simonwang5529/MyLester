#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OLD_ARTIFACT_DIR = (
    _ROOT
    / "runtime"
    / "shadow_live"
    / "phase12e_bridge_validation_60d_e3_cap15_judgment30_equity"
    / "daily_selector_artifacts"
)
DEFAULT_LIVE_RUNTIME_DIR = _ROOT / "runtime" / "shadow_live" / "phase13"
DEFAULT_OUTPUT = _ROOT / "runtime" / "shadow_live" / "phase12e_selector_live_equivalence_audit.json"

OLD_PHASE12E_SELECTOR_MODELS = {
    "top3_15pct",
    "phase12e_daily_selector",
    "phase12e_original_daily_top3",
    "phase12e_original_daily_top3_same_supply",
    "phase12e_3d_top3",
}
OLD_PHASE12E_RAW_SOURCES = {
    "phase12e",
    "phase12e_daily_selector",
    "phase12e_daily_selector_artifact",
    "phase12e_original_formula_30m",
    "live_phase12e_3d_top3_selector",
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit whether live/shadow selector artifacts reproduce old Phase12E daily top3 supply.")
    parser.add_argument("--old-phase12e-artifact-dir", default=str(DEFAULT_OLD_ARTIFACT_DIR))
    parser.add_argument("--live-runtime-dir", default=str(DEFAULT_LIVE_RUNTIME_DIR))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args()
    report = build_selector_equivalence_audit(
        old_phase12e_artifact_dir=Path(args.old_phase12e_artifact_dir),
        live_runtime_dir=Path(args.live_runtime_dir),
        output_path=Path(args.output),
    )
    print(json.dumps(_compact(report, output_path=Path(args.output)), indent=2, sort_keys=True))
    return 0


def build_selector_equivalence_audit(
    *,
    old_phase12e_artifact_dir: Path,
    live_runtime_dir: Path,
    output_path: Path,
) -> dict[str, Any]:
    old_by_day = _load_old_top3_by_day(old_phase12e_artifact_dir)
    live_by_day = _load_live_selected_by_day(live_runtime_dir)
    matched_days = sorted(set(old_by_day) & set(live_by_day))
    daily_results: list[dict[str, Any]] = []
    model_counter: Counter[str] = Counter()
    raw_source_counter: Counter[str] = Counter()

    for day in matched_days:
        old = old_by_day[day]
        live = live_by_day[day]
        model_counter.update(live["selector_models"])
        raw_source_counter.update(live["raw_signal_sources"])
        live_top3 = live["selected_top3"]
        overlap = sorted(set(old["top3"]) & set(live_top3))
        daily_results.append(
            {
                "date": day,
                "old_top3": old["top3"],
                "live_selected_top3": live_top3,
                "exact_match": old["top3"] == live_top3,
                "overlap_count": len(overlap),
                "overlap": overlap,
                "latest_live_snapshot": live.get("latest_snapshot"),
                "selector_models": live["selector_models"],
                "raw_signal_sources": live["raw_signal_sources"],
            }
        )

    exact_days = sum(1 for row in daily_results if row["exact_match"])
    overlap_total = sum(row["overlap_count"] for row in daily_results)
    possible_overlap = sum(len(row["old_top3"]) for row in daily_results)
    blocking_reasons = _blocking_reasons(
        old_days=len(old_by_day),
        live_days=len(live_by_day),
        matched_days=len(matched_days),
        exact_days=exact_days,
        daily_results=daily_results,
        model_counter=model_counter,
        raw_source_counter=raw_source_counter,
    )
    verdict = "PASS_REPRODUCES_OLD_PHASE12E_SELECTOR" if not blocking_reasons else "FAIL_NOT_REPRODUCING_OLD_PHASE12E_SELECTOR"
    report = {
        "artifact": "phase12e_selector_live_equivalence_audit",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "old_phase12e_artifact_dir": str(old_phase12e_artifact_dir),
        "live_runtime_dir": str(live_runtime_dir),
        "verdict": verdict,
        "blocking_reasons": blocking_reasons,
        "summary": {
            "old_days": len(old_by_day),
            "live_days": len(live_by_day),
            "matched_days": len(matched_days),
            "exact_top3_match_days": exact_days,
            "exact_top3_match_rate": round(exact_days / len(matched_days), 6) if matched_days else 0.0,
            "top3_overlap_rate": round(overlap_total / possible_overlap, 6) if possible_overlap else 0.0,
            "selector_models": dict(model_counter),
            "raw_signal_sources": dict(raw_source_counter),
        },
        "interpretation": _interpretation(verdict),
        "daily_results": daily_results,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    output_path.with_suffix(".md").write_text(_markdown(report), encoding="utf-8")
    return report


def _load_old_top3_by_day(path: Path) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for file in sorted(path.glob("daily_selector_*.json")):
        if file.name == "daily_selector_latest.json":
            continue
        payload = _read_json(file)
        day = str(payload.get("as_of") or _date_from_name(file))
        rows = [row for row in payload.get("rows") or [] if isinstance(row, dict) and row.get("ticker")]
        ranked = sorted(rows, key=lambda row: int(row.get("rank") or 9999))
        top3 = [str(row.get("ticker") or "").upper() for row in ranked[:3]]
        out[day] = {
            "selector_model": payload.get("selector_model"),
            "top3": top3,
            "path": str(file),
        }
    return out


def _load_live_selected_by_day(runtime_dir: Path) -> dict[str, dict[str, Any]]:
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    paths = sorted(snapshot_dir.glob("daily_selector_*.json"))
    if not paths:
        paths = sorted((runtime_dir / "daily_selector_artifacts").glob("daily_selector_*.json"))
    latest_by_day: dict[str, dict[str, Any]] = {}
    for path in paths:
        if path.name == "daily_selector_latest.json":
            continue
        payload = _read_json(path)
        day = str(payload.get("as_of") or _date_from_name(path))
        generated_at = str(payload.get("generated_at") or "")
        current = latest_by_day.get(day)
        if current is not None and str(current.get("generated_at") or "") > generated_at:
            continue
        rows = [row for row in payload.get("rows") or [] if isinstance(row, dict) and row.get("ticker")]
        selected = [
            row
            for row in rows
            if bool(row.get("daily_selected") or row.get("selected"))
            or str(row.get("signal_state") or row.get("shadow_signal_state") or "") == "ACTIONABLE_SMALL_TRADE"
        ]
        selected_ranked = sorted(selected, key=lambda row: int(row.get("rank") or row.get("selector_rank") or 9999))
        latest_by_day[day] = {
            "generated_at": generated_at,
            "latest_snapshot": str(path),
            "selected_top3": [str(row.get("ticker") or "").upper() for row in selected_ranked[:3]],
            "selector_models": sorted({str(payload.get("selector_model") or payload.get("source") or "")}),
            "raw_signal_sources": sorted(
                {
                    str(row.get("raw_signal_source") or row.get("selector_source") or "")
                    for row in selected_ranked
                    if row.get("raw_signal_source") or row.get("selector_source")
                }
            ),
        }
    return latest_by_day


def _blocking_reasons(
    *,
    old_days: int,
    live_days: int,
    matched_days: int,
    exact_days: int,
    daily_results: list[dict[str, Any]],
    model_counter: Counter[str],
    raw_source_counter: Counter[str],
) -> list[str]:
    reasons: list[str] = []
    if old_days == 0:
        reasons.append("missing_old_phase12e_artifacts")
    if live_days == 0:
        reasons.append("missing_live_selector_snapshots")
    if matched_days == 0 and old_days and live_days:
        reasons.append("no_overlapping_dates")
    if matched_days and exact_days != matched_days:
        reasons.append("top3_selection_mismatch")
    observed_models = {model for model in model_counter if model}
    if observed_models and not observed_models <= OLD_PHASE12E_SELECTOR_MODELS:
        reasons.append("selector_model_mismatch")
    observed_sources = {source for source in raw_source_counter if source}
    if observed_sources and not observed_sources <= OLD_PHASE12E_RAW_SOURCES:
        reasons.append("raw_signal_source_mismatch")
    if any(len(row["live_selected_top3"]) < len(row["old_top3"]) for row in daily_results):
        reasons.append("live_selected_count_below_old_top3")
    return reasons


def _interpretation(verdict: str) -> str:
    if verdict == "PASS_REPRODUCES_OLD_PHASE12E_SELECTOR":
        return "The audited live/runtime selector snapshots reproduce the old Phase12E daily top3 supply on overlapping dates."
    return (
        "The audited live/runtime selector snapshots do not reproduce the old Phase12E daily top3 supply. "
        "The historical 18.66% lane should remain a strong research/same-supply validation result, not proof that the current live selector is deploying the same method."
    )


def _compact(report: dict[str, Any], *, output_path: Path) -> dict[str, Any]:
    return {
        "verdict": report["verdict"],
        "blocking_reasons": report["blocking_reasons"],
        "summary": report["summary"],
        "output": str(output_path),
    }


def _markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase12E Selector Live Equivalence Audit",
        "",
        f"- verdict: `{report['verdict']}`",
        f"- blocking_reasons: `{report['blocking_reasons']}`",
        f"- old_days: `{report['summary']['old_days']}`",
        f"- live_days: `{report['summary']['live_days']}`",
        f"- matched_days: `{report['summary']['matched_days']}`",
        f"- exact_top3_match_rate: `{report['summary']['exact_top3_match_rate']}`",
        f"- top3_overlap_rate: `{report['summary']['top3_overlap_rate']}`",
        "",
        "## Daily Results",
    ]
    for row in report["daily_results"]:
        lines.append(
            f"- `{row['date']}` old={row['old_top3']} live={row['live_selected_top3']} overlap={row['overlap_count']}"
        )
    return "\n".join(lines) + "\n"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _date_from_name(path: Path) -> str:
    parts = path.stem.split("_")
    for part in parts:
        if len(part) == 10 and part[4] == "-" and part[7] == "-":
            return part
    return ""


if __name__ == "__main__":
    raise SystemExit(main())
