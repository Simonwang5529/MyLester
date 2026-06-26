from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "build_no_world_selector_artifacts.py"
_SPEC = importlib.util.spec_from_file_location("build_no_world_selector_artifacts", _SCRIPT)
no_world = importlib.util.module_from_spec(_SPEC)
sys.modules["build_no_world_selector_artifacts"] = no_world
assert _SPEC.loader is not None
_SPEC.loader.exec_module(no_world)


def _row() -> dict:
    return {
        "ticker": "AAA",
        "rank": 1,
        "selector_rank": 1,
        "daily_selected": True,
        "signal_state": "ACTIONABLE_SMALL_TRADE",
        "protocol_name": "risky_bucket_followthrough_protocol",
        "entry_price": 100.0,
        "stop_price": 95.0,
        "liquidity_score": 80.0,
        "world_model_context": {"market_regime": "Risk On", "recent_events": [{"id": "evt-1"}]},
        "context_payload": {"catalyst_present": True, "event_ids": ["evt-1"], "catalyst_score": 90.0},
        "selection_features": {
            "momentum_3d_score": 82.0,
            "rs_score": 81.0,
            "flow_score": 77.0,
            "liquidity_score": 80.0,
            "volatility_score": 70.0,
            "event_score": 90.0,
        },
        "unified_score_payload": {
            "ranking_score": 79.0,
            "momentum_3d_score": 82.0,
            "rs_score": 81.0,
            "flow_score": 77.0,
            "liquidity_score": 80.0,
            "volatility_score": 70.0,
            "event_score": 90.0,
            "thesis_score": 88.0,
        },
        "active_factor_values": {
            "momentum": 82.0,
            "rs_score": 81.0,
            "flow_score": 77.0,
            "liquidity": 80.0,
            "volatility_score": 70.0,
            "event_quality": 90.0,
        },
        "tier_payload": {"short_horizon_state": "ACTIONABLE_SMALL_TRADE", "short_horizon_score": 99.0},
        "raw_signal_source": "with_world_test",
    }


def test_normalize_row_disables_world_event_thesis_inputs() -> None:
    row = no_world.normalize_no_world_row(_row())

    assert row["raw_signal_source"] == "no_world_price_flow_selector"
    assert row["world_model_context_disabled"] is True
    assert "world_model_context" not in row
    assert "context_payload" not in row
    assert "phase8_live_selector_payload" not in row
    assert row["selection_features"]["event_score"] == 0.0
    assert "thesis_score" not in row["unified_score_payload"]
    assert row["active_factor_values"]["event_quality"] == 0.0
    assert row["tier_payload"]["short_horizon_state"] == row["short_horizon_state"]
    assert row["tier_payload"]["short_horizon_score"] == row["short_horizon_score"]


def test_build_no_world_artifacts_preserves_snapshot_shape(tmp_path: Path) -> None:
    input_dir = tmp_path / "in"
    snapshot_dir = input_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    payload = {
        "artifact_type": "phase13_live_daily_selector",
        "as_of": "2026-06-10",
        "generated_at": "2026-06-10T13:30:00+00:00",
        "selector_model": "with_world",
        "source": "unit",
        "rows": [_row()],
    }
    (snapshot_dir / "daily_selector_2026-06-10_133000000000.json").write_text(json.dumps(payload), encoding="utf-8")

    report = no_world.build_no_world_selector_artifacts(input_dir=input_dir, output_dir=tmp_path / "out")

    out_snapshot = tmp_path / "out" / "daily_selector_artifacts" / "snapshots" / "daily_selector_2026-06-10_133000000000.json"
    out_daily = tmp_path / "out" / "daily_selector_artifacts" / "daily_selector_2026-06-10.json"
    out_payload = json.loads(out_snapshot.read_text())
    assert report["source"] == "no_world_price_flow_selector_artifacts"
    assert report["snapshots_written"] == 1
    assert out_daily.exists()
    assert out_payload["selector_model"] == "no_world_price_flow_selector"
    assert out_payload["rows"][0]["world_model_context_disabled"] is True
