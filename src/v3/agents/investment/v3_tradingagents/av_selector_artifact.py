"""Selector artifact serialization, hashing, and deterministic replay (§10).

rerun_hash covers everything decision-relevant and excludes only run identity
and wall-clock fields, so two runs over identical inputs must produce the same
rerun_hash — that is the §17 determinism invariant.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from v3.agents.investment.v3_tradingagents.av_event_models import (
    AV_SELECTOR_POLICY,
    utc_now_iso,
)

if TYPE_CHECKING:
    from v3.agents.investment.v3_tradingagents.av_event_models import (
        AvEvent,
        AvSelectorConfig,
        Rejection,
    )
    from v3.agents.investment.v3_tradingagents.av_selector import SelectorInputs

ARTIFACT_SCHEMA = "v3_av_selector_artifact_v1"
_VOLATILE_KEYS = {"run_id", "generated_at", "rerun_hash"}


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def rerun_hash(artifact: dict[str, Any]) -> str:
    stable = {k: v for k, v in artifact.items() if k not in _VOLATILE_KEYS}
    return sha256_hex(canonical_json(stable))


def build_artifact(
    *,
    inputs: "SelectorInputs",
    config: "AvSelectorConfig",
    eligible_events: list["AvEvent"],
    cooldown_suppressed: list["AvEvent"],
    hard_gate_rejected: list["Rejection"],
    data_unavailable: list["Rejection"],
    allocation: dict[str, Any],
) -> dict[str, Any]:
    eligible_sorted = sorted(
        eligible_events, key=lambda e: (-e.family_intensity_percentile, e.ticker)
    )
    family_summary: dict[str, dict[str, int]] = {}
    for event in eligible_sorted:
        row = family_summary.setdefault(
            event.primary_family, {"eligible": 0, "selected": 0}
        )
        row["eligible"] += 1
        if event.selected:
            row["selected"] += 1
    artifact: dict[str, Any] = {
        "schema_version": ARTIFACT_SCHEMA,
        "policy": AV_SELECTOR_POLICY,
        "selector_date": inputs.selector_date,
        "selector_cutoff_at": inputs.selector_cutoff_at,
        "universe_size": len(inputs.universe),
        "universe_hash": sha256_hex(canonical_json(inputs.universe)),
        "input_snapshot_hashes": dict(inputs.input_snapshot_hashes),
        "config": config.to_dict(),
        "operational_status": {
            "eligible_event_count": len(eligible_sorted),
            "cooldown_suppressed_count": len(cooldown_suppressed),
            "hard_gate_rejected_count": len(hard_gate_rejected),
            "data_unavailable_count": len(data_unavailable),
            "seat_utilization": (
                len(allocation["selected_events"]) / allocation["discovery_budget"]
                if allocation["discovery_budget"]
                else None
            ),
        },
        "portfolio_review": allocation["portfolio_review"],
        "portfolio_review_overflow": allocation["portfolio_review_overflow"],
        "discovery_budget": allocation["discovery_budget"],
        "eligible_events": [e.to_dict() for e in eligible_sorted],
        "selected_events": [e.to_dict() for e in allocation["selected_events"]],
        "not_selected_due_to_capacity": [
            e.to_dict() for e in allocation["not_selected_due_to_capacity"]
        ],
        "cooldown_suppressed": [e.to_dict() for e in cooldown_suppressed],
        "hard_gate_rejected": [r.to_dict() for r in hard_gate_rejected],
        "data_unavailable": [r.to_dict() for r in data_unavailable],
        "family_summary": family_summary,
    }
    artifact["rerun_hash"] = rerun_hash(artifact)
    artifact["run_id"] = f"{inputs.selector_date}-{artifact['rerun_hash'][:12]}"
    artifact["generated_at"] = utc_now_iso()
    return artifact


def write_artifact(path: Path, artifact: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(artifact, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def read_artifact(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def verify_artifact_invariants(artifact: dict[str, Any]) -> list[str]:
    """§17 artifact invariants; returns human-readable violations (empty = pass)."""
    violations: list[str] = []
    eligible_ids = {e["event_id"] for e in artifact.get("eligible_events") or []}
    for event in artifact.get("selected_events") or []:
        if event["event_id"] not in eligible_ids:
            violations.append(f"selected event {event['event_id']} missing from eligible pool")
    for event in artifact.get("not_selected_due_to_capacity") or []:
        if not event.get("selection_reason"):
            violations.append(f"unselected event {event['event_id']} has no reason")
    for pool in ("hard_gate_rejected", "data_unavailable"):
        for row in artifact.get(pool) or []:
            if not row.get("reason"):
                violations.append(f"{pool} row for {row.get('ticker')} has no reason")
    if artifact.get("rerun_hash") != rerun_hash(artifact):
        violations.append("rerun_hash does not match artifact contents")
    if not artifact.get("universe_hash"):
        violations.append("universe_hash missing")
    return violations
