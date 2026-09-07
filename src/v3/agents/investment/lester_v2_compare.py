from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_ARTIFACT_AGE_DAYS = 3


def build_lester_v2_shadow_compare(runtime_root: Path, *, now: datetime | None = None) -> dict[str, Any]:
    base = runtime_root / "lester_v2_shadow"
    selector = _read_json(base / "selector_shadow" / "lester_v2_selector_shadow.json")
    disagreement = _read_json(base / "disagreement_reports" / "lester_v2_disagreement_shadow.json")
    replacement = _read_json(base / "replacement_queue" / "lester_v2_replacement_shadow.json")
    artifacts = {
        "selector_shadow": bool(selector),
        "disagreement_shadow": bool(disagreement),
        "replacement_shadow": bool(replacement),
    }
    as_of_by_artifact = {
        "selector_shadow": _artifact_as_of(selector),
        "disagreement_shadow": _artifact_as_of(disagreement),
        "replacement_shadow": _artifact_as_of(replacement),
    }
    rows = _joined_rows(selector, disagreement, replacement)
    return {
        "available": all(artifacts.values()),
        "status": "ready" if all(artifacts.values()) and rows else "missing",
        "mode": "observe",
        "observation_only": True,
        "v1_selector_unchanged": True,
        "as_of_by_artifact": as_of_by_artifact,
        "freshness_warnings": _freshness_warnings(as_of_by_artifact, now=now or datetime.now(timezone.utc)),
        "promotion_gate": (replacement.get("promotion_gate") if isinstance(replacement, dict) else None)
        or {"status": "defined_disabled", "may_affect_selector": False, "may_affect_execution": False},
        "artifact_presence": artifacts,
        "run_id": selector.get("run_id") or disagreement.get("run_id") or replacement.get("run_id"),
        "as_of": _first_as_of(selector, disagreement, replacement),
        "row_count": len(rows),
        "replacement_pair_count": replacement.get("propose_replace_count", 0) if isinstance(replacement, dict) else 0,
        "rows": rows,
    }


def _joined_rows(selector: dict[str, Any], disagreement: dict[str, Any], replacement: dict[str, Any]) -> list[dict[str, Any]]:
    selector_rows = [row for row in selector.get("rows") or [] if isinstance(row, dict)]
    disagreement_by_ticker = {
        str(row.get("ticker") or "").upper(): row
        for row in disagreement.get("rows") or []
        if isinstance(row, dict)
    }
    replacement_by_ticker = _replacement_by_ticker(replacement)
    rows = []
    for selector_row in selector_rows:
        ticker = str(selector_row.get("ticker") or "").upper()
        if not ticker:
            continue
        v1 = selector_row.get("v1_selector_state") or {}
        v2 = selector_row.get("v2_selector_shadow") or {}
        disagreement_row = disagreement_by_ticker.get(ticker, {})
        reasoning = disagreement_row.get("v2_reasoning_verdict") or {}
        disagreement_detail = disagreement_row.get("disagreement") or {}
        replacement_detail = replacement_by_ticker.get(ticker)
        rows.append(
            {
                "ticker": ticker,
                "v1_rank": v1.get("selector_rank", v1.get("rank")),
                "v1_score": v1.get("selector_score", v1.get("score")),
                "v1_daily_selected": bool(v1.get("daily_selected")),
                "v1_final_action": v1.get("final_action"),
                "v1_primary_blocker": v1.get("blocked_reason"),
                "v1_selector_lock_role": v1.get("selector_lock_role"),
                "setup_family": v1.get("setup_family"),
                "setup_quality_score": v1.get("setup_quality_score"),
                "setup_subtype": v1.get("setup_subtype"),
                "router_setup_state": v1.get("router_setup_state"),
                "setupfamily_audit": v2.get("setupfamily_audit") or {},
                "selector_shadow_verdict": v2.get("selector_shadow_verdict"),
                "research_support_score": v2.get("research_support_score"),
                "research_risk_score": v2.get("research_risk_score"),
                "v2_agreement": reasoning.get("agreement"),
                "research_support": reasoning.get("research_support"),
                "valuation_tier": v2.get("valuation_tier"),
                "dominant_side": v2.get("dominant_debate_side"),
                "horizon_alignment": v2.get("horizon_alignment"),
                "why_disagree": disagreement_detail.get("why_disagree") or [],
                "missing_evidence": disagreement_detail.get("missing_evidence") or [],
                "replacement_verdict": replacement_detail.get("replacement_verdict") if replacement_detail else "keep_v1",
                "replacement_pair": replacement_detail.get("replacement_pair") if replacement_detail else None,
                "replacement_role": replacement_detail.get("replacement_role") if replacement_detail else None,
                "shadow_only": True,
            }
        )
    return rows


def _replacement_by_ticker(replacement: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for row in replacement.get("rows") or []:
        if not isinstance(row, dict):
            continue
        selected = row.get("selected_a") or {}
        challenger = row.get("challenger_b") or {}
        selected_ticker = str(selected.get("ticker") or "").upper()
        challenger_ticker = str(challenger.get("ticker") or "").upper()
        pair = None
        if challenger_ticker and selected_ticker:
            pair = f"{challenger_ticker} challenges {selected_ticker}"
        elif challenger_ticker:
            pair = f"{challenger_ticker} challenges V1"
        elif selected_ticker:
            pair = f"V2 challenges {selected_ticker}"
        if selected_ticker:
            out[selected_ticker] = {
                "replacement_verdict": row.get("replacement_verdict"),
                "replacement_pair": pair,
                "replacement_role": "selected_a",
            }
        if challenger_ticker:
            out[challenger_ticker] = {
                "replacement_verdict": row.get("replacement_verdict"),
                "replacement_pair": pair,
                "replacement_role": "challenger_b",
            }
    return out


def _artifact_as_of(payload: dict[str, Any]) -> Any:
    if payload.get("as_of"):
        return payload.get("as_of")
    rows = payload.get("rows")
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return rows[0].get("as_of")
    return None


def _freshness_warnings(as_of_by_artifact: dict[str, Any], *, now: datetime) -> list[str]:
    warnings: list[str] = []
    dates = {}
    for name, value in as_of_by_artifact.items():
        parsed = _parse_iso_date(value)
        if parsed is None:
            continue
        dates[name] = parsed
        age_days = (now.date() - parsed).days
        if age_days > MAX_ARTIFACT_AGE_DAYS:
            warnings.append(f"artifact_stale:{name}:{age_days}d")
    if len(set(dates.values())) > 1:
        warnings.append("artifact_as_of_mismatch")
    return warnings


def _parse_iso_date(value: Any):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _first_as_of(*payloads: dict[str, Any]) -> Any:
    for payload in payloads:
        if payload.get("as_of"):
            return payload.get("as_of")
        rows = payload.get("rows")
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            return rows[0].get("as_of")
    return None


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}
