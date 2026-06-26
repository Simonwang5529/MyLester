from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

from mypeice.agents.investment.opportunity_tier import resolve_opportunity_tier


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

_SPEC = importlib.util.spec_from_file_location(
    "live_phase8_equivalence_audit",
    _SCRIPTS / "live_phase8_equivalence_audit.py",
)
assert _SPEC and _SPEC.loader
audit = importlib.util.module_from_spec(_SPEC)
sys.modules["live_phase8_equivalence_audit"] = audit
_SPEC.loader.exec_module(audit)


def _selector_row(ticker: str = "CELH") -> dict:
    selection_features = {
        "momentum_3d_score": 82.0,
        "rs_score": 81.0,
        "rs_delta_3d": 0.04,
        "flow_score": 76.0,
        "momentum_score": 70.0,
        "volatility_score": 66.0,
        "liquidity_score": 75.0,
    }
    unified = {
        "ranking_score": 79.0,
        "opportunity_score": 79.0,
        **selection_features,
    }
    context = {
        "market_regime": "Neutral",
        "catalyst_present": False,
        "catalyst_score": 50.0,
        "event_ids": [],
        "adverse_event": False,
    }
    tier = resolve_opportunity_tier(
        ticker=ticker,
        unified_score_output=unified,
        context_payload=context,
        selection_features=selection_features,
        risk_inputs={},
        core_universe={ticker},
    )
    return {
        "ticker": ticker,
        "rank": 1,
        "selector_rank": 1,
        "universe_tier": "CORE",
        "short_horizon_state": tier["short_horizon_state"],
        "short_horizon_score": tier["short_horizon_score"],
        "short_horizon_components": tier["short_horizon_components"],
        "opportunity_mode": tier["opportunity_mode"],
        "opportunity_tier": tier["opportunity_tier"],
        "tier_payload": tier,
        "unified_score_payload": {**unified, **tier},
        "world_model_context": {"market_regime": "Neutral", "recent_events": [], "context_flags": []},
        "active_factor_values": {
            "momentum": selection_features["momentum_3d_score"],
            "rs_score": selection_features["rs_score"],
            "flow_score": selection_features["flow_score"],
            "liquidity": selection_features["liquidity_score"],
            "volatility_score": selection_features["volatility_score"],
            "event_quality": 50.0,
        },
    }


def test_selector_artifact_row_recomputes_phase8_tier() -> None:
    report = audit.audit_selector_rows([_selector_row()], source_label="unit")

    assert report["final_verdict"] == "PASS"
    assert report["summary"]["rows_audited"] == 1
    assert report["summary"]["tier_recompute_mismatches"] == 0
    assert report["summary"]["missing_required_field_rows"] == 0


def test_selector_artifact_row_fails_when_persisted_tier_drifts() -> None:
    row = _selector_row()
    row["tier_payload"] = dict(row["tier_payload"], short_horizon_score=12.34)

    report = audit.audit_selector_rows([row], source_label="unit")

    assert report["final_verdict"] == "FAIL"
    assert report["summary"]["tier_recompute_mismatches"] == 1
    assert report["mismatches"][0]["field"] == "short_horizon_score"


def test_selector_artifact_row_fails_when_method_inputs_are_missing() -> None:
    row = _selector_row()
    row.pop("world_model_context")
    row.pop("active_factor_values")

    report = audit.audit_selector_rows([row], source_label="unit")

    assert report["final_verdict"] == "FAIL"
    assert report["summary"]["missing_required_field_rows"] == 1
    assert "world_model_context" in report["missing_required_fields"][0]["missing_fields"]
    assert "active_factor_values" in report["missing_required_fields"][0]["missing_fields"]


def test_load_selector_artifacts_reads_all_daily_rows(tmp_path: Path) -> None:
    artifact_dir = tmp_path / "daily_selector_artifacts"
    artifact_dir.mkdir()
    (artifact_dir / "daily_selector_2026-06-12.json").write_text(
        json.dumps({"as_of": "2026-06-12", "rows": [_selector_row("CELH"), _selector_row("ARM")]}),
        encoding="utf-8",
    )

    rows = audit.load_selector_artifact_rows(artifact_dir)

    assert [row["ticker"] for row in rows] == ["CELH", "ARM"]
    assert all(row["artifact_as_of"] == "2026-06-12" for row in rows)


def test_load_selector_artifact_file_reads_one_payload(tmp_path: Path) -> None:
    artifact = tmp_path / "latest_daily_selector_artifact.json"
    artifact.write_text(
        json.dumps({"as_of": "2026-06-12", "selector_model": "unit", "rows": [_selector_row("CELH")]}),
        encoding="utf-8",
    )

    rows = audit.load_selector_artifact_file(artifact)

    assert len(rows) == 1
    assert rows[0]["ticker"] == "CELH"
    assert rows[0]["artifact_selector_model"] == "unit"
