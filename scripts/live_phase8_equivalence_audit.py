#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from mypeice.agents.investment.opportunity_tier import resolve_opportunity_tier  # noqa: E402


REQUIRED_METHOD_FIELDS = (
    "world_model_context",
    "active_factor_values",
    "tier_payload",
    "unified_score_payload",
    "short_horizon_components",
    "short_horizon_state",
)

TIER_COMPARE_FIELDS = (
    "short_horizon_state",
    "short_horizon_score",
    "short_horizon_components",
    "opportunity_mode",
    "opportunity_mode_eligible",
    "opportunity_tier",
    "opportunity_tier_reason",
    "small_trade_upgrade_state",
)

SELECTION_FEATURE_KEYS = (
    "momentum_3d_score",
    "rs_score",
    "adjusted_rs_score",
    "rs_delta_3d",
    "flow_score",
    "sector_flow_score",
    "momentum_score",
    "volatility_score",
    "liquidity_score",
    "event_score",
)


def load_selector_artifact_rows(selector_artifact_dir: str | Path) -> list[dict[str, Any]]:
    artifact_dir = Path(selector_artifact_dir)
    rows: list[dict[str, Any]] = []
    for path in sorted(artifact_dir.glob("daily_selector_*.json")):
        if not path.is_file():
            continue
        rows.extend(load_selector_artifact_file(path))
    return rows


def load_selector_artifact_file(selector_artifact_file: str | Path) -> list[dict[str, Any]]:
    path = Path(selector_artifact_file)
    payload = _read_json(path)
    rows: list[dict[str, Any]] = []
    for index, row in enumerate(payload.get("rows") or []):
        if not isinstance(row, dict):
            continue
        enriched = dict(row)
        enriched["artifact_path"] = str(path)
        enriched["artifact_as_of"] = payload.get("as_of")
        enriched["artifact_selector_model"] = payload.get("selector_model")
        enriched["artifact_source"] = payload.get("source")
        enriched["artifact_row_index"] = index
        rows.append(enriched)
    return rows


def audit_selector_rows(rows: list[dict[str, Any]], *, source_label: str) -> dict[str, Any]:
    core_universe = _derive_core_universe(rows)
    missing_required: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []
    semantic_warnings: list[dict[str, Any]] = []
    rows_audited = 0
    non_method_rows = 0

    for row in rows:
        if not isinstance(row, dict) or not row.get("ticker"):
            continue
        if _is_non_method_row(row):
            non_method_rows += 1
            continue
        rows_audited += 1
        row_id = _row_id(row)
        missing = [field for field in REQUIRED_METHOD_FIELDS if _missing(row.get(field))]
        if missing:
            missing_required.append({"row_id": row_id, "ticker": row.get("ticker"), "missing_fields": missing})
            continue

        contract = _contract_from_row(row)
        if not contract["can_recompute"]:
            missing_required.append(
                {
                    "row_id": row_id,
                    "ticker": row.get("ticker"),
                    "missing_fields": contract["missing_inputs"],
                }
            )
            continue

        recomputed = resolve_opportunity_tier(
            ticker=str(row.get("ticker") or ""),
            unified_score_output=contract["unified_score_output"],
            context_payload=contract["context_payload"],
            selection_features=contract["selection_features"],
            risk_inputs=contract["risk_inputs"],
            core_universe=core_universe,
        )
        persisted = contract["tier_payload"]
        for field in TIER_COMPARE_FIELDS:
            if not _values_equal(persisted.get(field), recomputed.get(field)):
                mismatches.append(
                    {
                        "row_id": row_id,
                        "ticker": row.get("ticker"),
                        "field": field,
                        "persisted": persisted.get(field),
                        "recomputed": recomputed.get(field),
                    }
                )
                break

        semantic_warnings.extend(_semantic_warnings(row=row, contract=contract, row_id=row_id))

    summary = {
        "source_label": source_label,
        "rows_seen": len(rows),
        "rows_audited": rows_audited,
        "non_method_rows": non_method_rows,
        "missing_required_field_rows": len(missing_required),
        "tier_recompute_mismatches": len(mismatches),
        "semantic_warning_rows": len({warning["row_id"] for warning in semantic_warnings}),
    }
    final_verdict = _final_verdict(summary=summary, warnings=semantic_warnings)
    return {
        "audit_type": "live_phase8_equivalence_audit",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "final_verdict": final_verdict,
        "summary": summary,
        "missing_required_fields": missing_required[:200],
        "mismatches": mismatches[:200],
        "semantic_warnings": semantic_warnings[:300],
        "required_method_fields": list(REQUIRED_METHOD_FIELDS),
        "tier_compare_fields": list(TIER_COMPARE_FIELDS),
    }


def write_report(report: dict[str, Any], out_dir: str | Path) -> tuple[Path, Path]:
    output_dir = Path(out_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "live_phase8_equivalence_audit.json"
    md_path = output_dir / "live_phase8_equivalence_audit.md"
    json_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    md_path.write_text(_markdown_report(report), encoding="utf-8")
    return json_path, md_path


def _contract_from_row(row: dict[str, Any]) -> dict[str, Any]:
    payload = row.get("phase8_live_selector_payload")
    if isinstance(payload, dict):
        unified = payload.get("unified_score_payload") or row.get("unified_score_payload") or {}
        context = payload.get("context_payload") or row.get("context_payload") or {}
        selection = payload.get("selection_features") or _selection_features_from_row(row)
        risk = payload.get("risk_inputs") or row.get("risk_inputs") or {}
        tier = payload.get("tier_payload") or row.get("tier_payload") or {}
    else:
        unified = row.get("unified_score_payload") or {}
        selection = row.get("selection_features") or row.get("phase12e_formula_inputs") or _selection_features_from_row(row)
        context = row.get("context_payload") or _context_from_row(row)
        risk = row.get("risk_inputs") or {}
        tier = row.get("tier_payload") or {}

    missing_inputs = []
    if not isinstance(unified, dict) or not unified:
        missing_inputs.append("unified_score_payload")
        unified = {}
    if not isinstance(selection, dict) or not selection:
        missing_inputs.append("selection_features")
        selection = {}
    if not isinstance(context, dict) or not context:
        missing_inputs.append("context_payload")
        context = {}
    if not isinstance(risk, dict):
        missing_inputs.append("risk_inputs")
        risk = {}
    if not isinstance(tier, dict) or not tier:
        missing_inputs.append("tier_payload")
        tier = {}

    return {
        "can_recompute": not missing_inputs,
        "missing_inputs": missing_inputs,
        "unified_score_output": unified,
        "selection_features": selection,
        "context_payload": context,
        "risk_inputs": risk,
        "tier_payload": tier,
        "source_contract": "phase8_live_selector_payload" if isinstance(payload, dict) else "row_payload",
    }


def _selection_features_from_row(row: dict[str, Any]) -> dict[str, Any]:
    unified = row.get("unified_score_payload") or {}
    features: dict[str, Any] = {}
    for key in SELECTION_FEATURE_KEYS:
        if key in row:
            features[key] = row.get(key)
        elif isinstance(unified, dict) and key in unified:
            features[key] = unified.get(key)
    return features


def _context_from_row(row: dict[str, Any]) -> dict[str, Any]:
    world = row.get("world_model_context") or {}
    active = row.get("active_factor_values") or {}
    recent_events = world.get("recent_events") if isinstance(world, dict) else []
    return {
        "market_regime": (world or {}).get("market_regime") or row.get("market_regime") or "Neutral",
        "catalyst_present": bool(recent_events),
        "catalyst_score": (active or {}).get("event_quality", 50.0),
        "event_ids": recent_events or [],
        "adverse_event": bool((world or {}).get("adverse_event")),
    }


def _semantic_warnings(row: dict[str, Any], contract: dict[str, Any], row_id: str) -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []
    selector_model = str(row.get("artifact_selector_model") or row.get("selector_model") or "").lower()
    source = str(row.get("artifact_source") or row.get("source") or row.get("selector_source") or "").lower()
    raw_signal_source = str(row.get("raw_signal_source") or "").lower()
    if "phase12e" in selector_model or "backfill" in source or "legacy" in source:
        warnings.append(
            {
                "row_id": row_id,
                "ticker": row.get("ticker"),
                "warning": "legacy_normalized_source",
                "detail": "Method inputs are normalized from replay/backfill artifacts, not a live persisted scorecard capture.",
            }
        )
    if contract["source_contract"] == "row_payload" and raw_signal_source and raw_signal_source != "live_phase8_selector":
        warnings.append(
            {
                "row_id": row_id,
                "ticker": row.get("ticker"),
                "warning": "not_live_phase8_selector_source",
                "detail": f"raw_signal_source={row.get('raw_signal_source')}",
            }
        )
    active = row.get("active_factor_values") or {}
    selection = contract.get("selection_features") or {}
    factor_mappings = (
        ("momentum", ("momentum_3d_score",)),
        ("rs_score", ("adjusted_rs_score", "rs_score")),
        ("flow_score", ("flow_score", "sector_flow_score")),
        ("liquidity", ("liquidity_score",)),
    )
    for factor_key, selection_keys in factor_mappings:
        expected = _first_present_value(selection, selection_keys)
        if factor_key in active and expected is not None and not _values_equal(active.get(factor_key), expected):
            warnings.append(
                {
                    "row_id": row_id,
                    "ticker": row.get("ticker"),
                    "warning": "active_factor_selection_drift",
                    "detail": f"{factor_key}={active.get(factor_key)} != selection={expected}",
                }
            )
            break
    return warnings


def _derive_core_universe(rows: list[dict[str, Any]]) -> set[str]:
    core: set[str] = set()
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        tier_payload = row.get("tier_payload") or {}
        if str(row.get("universe_tier") or "").upper() == "CORE" or tier_payload.get("core_universe_flag") is True:
            core.add(ticker)
    return core


def _is_non_method_row(row: dict[str, Any]) -> bool:
    return (
        row.get("protocol_name") == "dynamic_universe_bridge"
        and not row.get("raw_signal_source")
        and not row.get("tier_payload")
        and not row.get("short_horizon_state")
    )


def _final_verdict(*, summary: dict[str, Any], warnings: list[dict[str, Any]]) -> str:
    if summary["missing_required_field_rows"] or summary["tier_recompute_mismatches"]:
        return "FAIL"
    warning_names = {warning.get("warning") for warning in warnings}
    if warning_names & {"legacy_normalized_source", "not_live_phase8_selector_source"}:
        return "PARTIAL"
    return "PASS"


def _values_equal(left: Any, right: Any) -> bool:
    if isinstance(left, (int, float)) or isinstance(right, (int, float)):
        try:
            return abs(float(left) - float(right)) <= 0.01
        except Exception:
            return False
    if isinstance(left, dict) and isinstance(right, dict):
        keys = set(left) | set(right)
        return all(_values_equal(left.get(key), right.get(key)) for key in keys)
    if isinstance(left, list) and isinstance(right, list):
        return left == right
    return left == right


def _first_present_value(source: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = source.get(key)
        if value is not None:
            return value
    return None


def _missing(value: Any) -> bool:
    return value is None or value == {} or value == []


def _row_id(row: dict[str, Any]) -> str:
    return "|".join(
        str(part)
        for part in (
            row.get("artifact_as_of") or row.get("as_of") or "?",
            row.get("ticker") or "?",
            row.get("rank") or row.get("selector_rank") or row.get("artifact_row_index") or "?",
        )
    )


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"failed to read JSON artifact {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise SystemExit(f"expected JSON object at {path}")
    return payload


def _markdown_report(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        "# Live Phase8 Equivalence Audit",
        "",
        f"- final_verdict: {report['final_verdict']}",
        f"- rows_audited: {summary['rows_audited']}",
        f"- non_method_rows: {summary['non_method_rows']}",
        f"- missing_required_field_rows: {summary['missing_required_field_rows']}",
        f"- tier_recompute_mismatches: {summary['tier_recompute_mismatches']}",
        f"- semantic_warning_rows: {summary['semantic_warning_rows']}",
    ]
    if report["mismatches"]:
        lines += ["", "## First mismatches"]
        for row in report["mismatches"][:20]:
            lines.append(f"- {row['row_id']} {row['ticker']} {row['field']}: {row['persisted']} != {row['recomputed']}")
    if report["missing_required_fields"]:
        lines += ["", "## Missing required fields"]
        for row in report["missing_required_fields"][:20]:
            lines.append(f"- {row['row_id']} {row['ticker']}: {', '.join(row['missing_fields'])}")
    if report["semantic_warnings"]:
        lines += ["", "## Semantic warnings"]
        for row in report["semantic_warnings"][:20]:
            lines.append(f"- {row['row_id']} {row['ticker']} {row['warning']}: {row['detail']}")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit live/replay Phase8 selector method equivalence.")
    selector_group = parser.add_mutually_exclusive_group(required=True)
    selector_group.add_argument("--selector-artifact-dir", help="Directory containing daily_selector_*.json artifacts.")
    selector_group.add_argument("--selector-artifact-file", help="Single daily selector artifact JSON file.")
    parser.add_argument("--out-dir", required=True, help="Directory to write the audit report.")
    parser.add_argument("--source-label", default="selector_artifacts")
    args = parser.parse_args(argv)

    if args.selector_artifact_file:
        rows = load_selector_artifact_file(args.selector_artifact_file)
    else:
        rows = load_selector_artifact_rows(args.selector_artifact_dir)
    report = audit_selector_rows(rows, source_label=args.source_label)
    json_path, md_path = write_report(report, args.out_dir)
    print(
        json.dumps(
            {
                "final_verdict": report["final_verdict"],
                "summary": report["summary"],
                "json_path": str(json_path),
                "md_path": str(md_path),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if report["final_verdict"] in {"PASS", "PARTIAL"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
