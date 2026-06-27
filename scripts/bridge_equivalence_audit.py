#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

OUT_REPORT = "bridge_equivalence_report.json"
OUT_SUMMARY = "bridge_equivalence_summary.md"
OUT_DIFF_CSV = "bridge_diff_candidates.csv"
ACTIONABLE_STATE = "ACTIONABLE_SMALL_TRADE"
REQUIRED_EXECUTION_PAYLOAD_KEYS = [
    "execution_status",
    "actionable_today",
    "entry_status",
    "entry_blocked",
    "entry_zone",
    "planned_amount",
    "allocation_planned_amount",
    "first_tranche_pct",
    "first_tranche_amount",
    "risk_bucket",
    "protocol_name",
    "same_day_plan",
]


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare replay short-horizon selector vs production layered shadow pipeline.")
    parser.add_argument("--replay-json", required=True, help="JSON file containing replay-style rows or {rows:[...]}.")
    parser.add_argument("--production-json", required=True, help="JSON file containing layered shadow candidates or {candidates:[...]}.")
    parser.add_argument("--out-dir", default=str(_ROOT))
    parser.add_argument("--as-of", default=None)
    args = parser.parse_args()

    replay_rows = _load_rows(Path(args.replay_json), preferred_key="rows")
    production_rows = _load_rows(Path(args.production_json), preferred_key="candidates")
    report = write_bridge_equivalence_outputs(
        replay_rows,
        production_rows,
        out_dir=args.out_dir,
        as_of=args.as_of,
    )
    print(json.dumps({"final_verdict": report["final_verdict"], "out_dir": str(Path(args.out_dir).resolve())}, indent=2))


def build_bridge_equivalence_report(
    replay_rows: list[dict[str, Any]],
    production_rows: list[dict[str, Any]],
    *,
    as_of: str | None = None,
) -> dict[str, Any]:
    replay = _normalize_rows(replay_rows, source="replay")
    production = _normalize_rows(production_rows, source="production")
    if as_of:
        replay = [row for row in replay if row["as_of"] == as_of]
        production = [row for row in production if row["as_of"] == as_of]

    replay_by_ticker = {row["ticker"]: row for row in replay if row["ticker"]}
    production_by_ticker = {row["ticker"]: row for row in production if row["ticker"]}

    candidate_overlap = _overlap(set(replay_by_ticker), set(production_by_ticker))
    replay_actionable = {row["ticker"] for row in replay if row["is_actionable"]}
    production_actionable = {row["ticker"] for row in production if row["is_actionable"]}
    actionable_overlap = _overlap(replay_actionable, production_actionable)
    replay_top3 = {row["ticker"] for row in replay if row["is_top3"]}
    production_top3 = {row["ticker"] for row in production if row["is_top3"]}
    top3_overlap = _overlap(replay_top3, production_top3)

    common_tickers = sorted(set(replay_by_ticker) & set(production_by_ticker))
    protocol_mismatches = [
        _diff_row(replay_by_ticker[ticker], production_by_ticker[ticker], mismatch_type="protocol")
        for ticker in common_tickers
        if _norm(replay_by_ticker[ticker].get("protocol_name")) != _norm(production_by_ticker[ticker].get("protocol_name"))
    ]
    risk_mismatches = [
        _diff_row(replay_by_ticker[ticker], production_by_ticker[ticker], mismatch_type="risk_bucket")
        for ticker in common_tickers
        if _norm(replay_by_ticker[ticker].get("risk_bucket")) != _norm(production_by_ticker[ticker].get("risk_bucket"))
    ]
    execution_missing = [
        row for row in production if row["missing_execution_payload_fields"]
    ]
    diff_rows = _candidate_diff_rows(replay_by_ticker, production_by_ticker)
    thresholds = {
        "actionable_overlap_min": 0.80,
        "top3_overlap_min": 0.70,
        "protocol_assignment_mismatch_max": 0,
        "missing_execution_payload_max": 0,
    }
    gates = {
        "actionable_overlap_pass": actionable_overlap["jaccard"] >= thresholds["actionable_overlap_min"],
        "top3_overlap_pass": top3_overlap["jaccard"] >= thresholds["top3_overlap_min"],
        "protocol_assignment_mismatch_pass": len(protocol_mismatches) <= thresholds["protocol_assignment_mismatch_max"],
        "missing_execution_payload_pass": len(execution_missing) <= thresholds["missing_execution_payload_max"],
    }
    final_pass = all(gates.values())
    return {
        "generated_from": "bridge_equivalence_audit",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "as_of": as_of,
        "audit_only": True,
        "production_outputs_modified": False,
        "input_counts": {
            "replay_rows": len(replay),
            "production_rows": len(production),
            "common_tickers": len(common_tickers),
        },
        "thresholds": thresholds,
        "candidate_overlap": candidate_overlap,
        "actionable_overlap": actionable_overlap,
        "top3_overlap": top3_overlap,
        "protocol_assignment": {
            "mismatch_count": len(protocol_mismatches),
            "mismatches": protocol_mismatches,
        },
        "risk_bucket_overlap": {
            "mismatch_count": len(risk_mismatches),
            "match_rate": _match_rate(len(common_tickers), len(risk_mismatches)),
            "mismatches": risk_mismatches,
        },
        "execution_payload_completeness": {
            "missing_count": len(execution_missing),
            "missing_rows": [
                {
                    "ticker": row["ticker"],
                    "rank": row["rank"],
                    "missing_fields": row["missing_execution_payload_fields"],
                }
                for row in execution_missing
            ],
        },
        "gates": gates,
        "final_verdict": "BRIDGE_EQUIVALENCE_PASS" if final_pass else "BRIDGE_EQUIVALENCE_FAIL",
        "diff_rows": diff_rows,
    }


def write_bridge_equivalence_outputs(
    replay_rows: list[dict[str, Any]],
    production_rows: list[dict[str, Any]],
    *,
    out_dir: str | Path,
    as_of: str | None = None,
) -> dict[str, Any]:
    output_dir = Path(out_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    report = build_bridge_equivalence_report(replay_rows, production_rows, as_of=as_of)
    (output_dir / OUT_REPORT).write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    (output_dir / OUT_SUMMARY).write_text(_summary_markdown(report), encoding="utf-8")
    _write_diff_csv(output_dir / OUT_DIFF_CSV, report["diff_rows"])
    return report


def _normalize_rows(rows: list[dict[str, Any]], *, source: str) -> list[dict[str, Any]]:
    normalized = [_normalize_row(row, source=source, fallback_rank=idx + 1) for idx, row in enumerate(rows)]
    if any(row["rank"] is None for row in normalized):
        ranked = sorted(normalized, key=lambda row: (-_float(row.get("score"), 0.0), row["ticker"]))
        rank_by_ticker = {row["ticker"]: idx + 1 for idx, row in enumerate(ranked)}
        for row in normalized:
            row["rank"] = rank_by_ticker.get(row["ticker"])
    for row in normalized:
        row["is_top3"] = row["rank"] is not None and int(row["rank"]) <= 3
    return normalized


def _normalize_row(row: dict[str, Any], *, source: str, fallback_rank: int) -> dict[str, Any]:
    execution = _dict(row.get("execution_qualification_payload") or row.get("execution_payload") or row.get("execution"))
    risk = _dict(row.get("risk_qualification_payload") or row.get("risk_payload") or row.get("risk_output"))
    unified = _dict(row.get("unified_score_payload") or row.get("score_payload") or row.get("score"))
    provenance = _dict(row.get("decision_provenance"))
    ticker = str(row.get("ticker") or execution.get("ticker") or unified.get("ticker") or "").upper()
    state = str(
        row.get("short_horizon_state")
        or row.get("signal_state")
        or unified.get("short_horizon_state")
        or risk.get("short_horizon_state")
        or ""
    ).upper()
    protocol = (
        row.get("protocol_name")
        or execution.get("protocol_name")
        or provenance.get("execution_protocol")
    )
    risk_bucket = (
        row.get("risk_bucket")
        or execution.get("risk_bucket")
        or risk.get("risk_bucket")
        or provenance.get("risk_bucket")
    )
    rank = _first_int(
        row.get("rank"),
        row.get("final_rank"),
        row.get("rank_overall"),
        row.get("short_horizon_rank"),
        row.get("daily_rank"),
    )
    score = _first_float(
        row.get("short_horizon_score"),
        row.get("score"),
        row.get("ranking_score"),
        unified.get("short_horizon_score"),
        unified.get("ranking_score"),
        unified.get("opportunity_score"),
    )
    missing_execution_fields = []
    if source == "production":
        missing_execution_fields = [
            key for key in REQUIRED_EXECUTION_PAYLOAD_KEYS if key not in execution
        ]
    return {
        "source": source,
        "as_of": str(row.get("date") or row.get("as_of") or execution.get("as_of") or ""),
        "ticker": ticker,
        "rank": rank if rank is not None else fallback_rank,
        "score": score,
        "short_horizon_state": state,
        "is_actionable": state == ACTIONABLE_STATE,
        "is_top3": False,
        "protocol_name": protocol,
        "risk_bucket": risk_bucket,
        "execution_status": execution.get("execution_status") or row.get("execution_status"),
        "missing_execution_payload_fields": missing_execution_fields,
    }


def _candidate_diff_rows(
    replay_by_ticker: dict[str, dict[str, Any]],
    production_by_ticker: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for ticker in sorted(set(replay_by_ticker) | set(production_by_ticker)):
        replay = replay_by_ticker.get(ticker, {})
        production = production_by_ticker.get(ticker, {})
        rows.append({
            "ticker": ticker,
            "in_replay": bool(replay),
            "in_production": bool(production),
            "replay_rank": replay.get("rank"),
            "production_rank": production.get("rank"),
            "replay_actionable": replay.get("is_actionable"),
            "production_actionable": production.get("is_actionable"),
            "replay_top3": replay.get("is_top3"),
            "production_top3": production.get("is_top3"),
            "replay_protocol_name": replay.get("protocol_name"),
            "production_protocol_name": production.get("protocol_name"),
            "replay_risk_bucket": replay.get("risk_bucket"),
            "production_risk_bucket": production.get("risk_bucket"),
            "production_execution_status": production.get("execution_status"),
            "missing_execution_payload_fields": "|".join(production.get("missing_execution_payload_fields") or []),
        })
    return rows


def _diff_row(replay: dict[str, Any], production: dict[str, Any], *, mismatch_type: str) -> dict[str, Any]:
    return {
        "ticker": replay["ticker"],
        "mismatch_type": mismatch_type,
        "replay_value": replay.get(mismatch_type if mismatch_type != "protocol" else "protocol_name"),
        "production_value": production.get(mismatch_type if mismatch_type != "protocol" else "protocol_name"),
    }


def _overlap(left: set[str], right: set[str]) -> dict[str, Any]:
    intersection = sorted(left & right)
    union = sorted(left | right)
    return {
        "replay_count": len(left),
        "production_count": len(right),
        "intersection_count": len(intersection),
        "union_count": len(union),
        "jaccard": round(len(intersection) / len(union), 6) if union else 1.0,
        "replay_coverage": round(len(intersection) / len(left), 6) if left else 1.0,
        "production_coverage": round(len(intersection) / len(right), 6) if right else 1.0,
        "intersection": intersection,
        "only_replay": sorted(left - right),
        "only_production": sorted(right - left),
    }


def _match_rate(common_count: int, mismatch_count: int) -> float:
    if common_count <= 0:
        return 1.0
    return round((common_count - mismatch_count) / common_count, 6)


def _summary_markdown(report: dict[str, Any]) -> str:
    gates = report["gates"]
    lines = [
        "# Bridge Equivalence Audit",
        "",
        f"Final verdict: **{report['final_verdict']}**",
        "",
        "## Gates",
        f"- ACTIONABLE overlap: {report['actionable_overlap']['jaccard']:.2%} ({'PASS' if gates['actionable_overlap_pass'] else 'FAIL'})",
        f"- Top3 overlap: {report['top3_overlap']['jaccard']:.2%} ({'PASS' if gates['top3_overlap_pass'] else 'FAIL'})",
        f"- Protocol assignment mismatches: {report['protocol_assignment']['mismatch_count']} ({'PASS' if gates['protocol_assignment_mismatch_pass'] else 'FAIL'})",
        f"- Missing execution payload rows: {report['execution_payload_completeness']['missing_count']} ({'PASS' if gates['missing_execution_payload_pass'] else 'FAIL'})",
        "",
        "## Overlap",
        f"- Candidate overlap: {report['candidate_overlap']['jaccard']:.2%}",
        f"- Risk bucket match rate: {report['risk_bucket_overlap']['match_rate']:.2%}",
        "",
        "## Outputs",
        f"- `{OUT_REPORT}`",
        f"- `{OUT_SUMMARY}`",
        f"- `{OUT_DIFF_CSV}`",
    ]
    return "\n".join(lines) + "\n"


def _write_diff_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fieldnames = [
        "ticker",
        "in_replay",
        "in_production",
        "replay_rank",
        "production_rank",
        "replay_actionable",
        "production_actionable",
        "replay_top3",
        "production_top3",
        "replay_protocol_name",
        "production_protocol_name",
        "replay_risk_bucket",
        "production_risk_bucket",
        "production_execution_status",
        "missing_execution_payload_fields",
    ]
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({name: row.get(name, "") for name in fieldnames})


def _load_rows(path: Path, *, preferred_key: str) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in (preferred_key, "rows", "candidates", "scorecard_rows"):
            value = payload.get(key)
            if isinstance(value, list):
                rows = [dict(row) for row in value if isinstance(row, dict)]
                if payload.get("as_of"):
                    for row in rows:
                        row.setdefault("as_of", payload.get("as_of"))
                return rows
    raise ValueError(f"Could not find rows in {path}")


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _norm(value: Any) -> str:
    return str(value or "").strip().lower()


def _first_int(*values: Any) -> int | None:
    for value in values:
        try:
            if value is not None and str(value) != "":
                return int(value)
        except (TypeError, ValueError):
            continue
    return None


def _first_float(*values: Any) -> float | None:
    for value in values:
        try:
            if value is not None and str(value) != "":
                return float(value)
        except (TypeError, ValueError):
            continue
    return None


def _float(value: Any, default: float) -> float:
    parsed = _first_float(value)
    return default if parsed is None else parsed


if __name__ == "__main__":
    main()
