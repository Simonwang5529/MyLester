from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "normalize_legacy_selector_artifacts_to_phase13.py"
_SPEC = importlib.util.spec_from_file_location("normalize_legacy_selector_artifacts_to_phase13", _SCRIPT)
normalizer = importlib.util.module_from_spec(_SPEC)
sys.modules["normalize_legacy_selector_artifacts_to_phase13"] = normalizer
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(normalizer)


def test_legacy_daily_selector_artifact_is_normalized_to_phase13_shadow_live_snapshots(tmp_path: Path) -> None:
    legacy_dir = tmp_path / "legacy" / "daily_selector_artifacts"
    legacy_dir.mkdir(parents=True)
    (legacy_dir / "daily_selector_2026-05-05.json").write_text(
        json.dumps(
            {
                "artifact_type": "phase12e_daily_selector",
                "selector_model": "top3_2pct",
                "as_of": "2026-05-05",
                "rows": [
                    {
                        "ticker": "AFRM",
                        "rank": 1,
                        "selected": True,
                        "first_cluster_flag": True,
                        "short_horizon_score": 82.72,
                        "risk_bucket": "normal",
                        "initial_position_pct": 0.02,
                        "add_position_pct": 0.0,
                        "add_allowed": False,
                        "raw_signal_source": "phase12e",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    reference_path = tmp_path / "phase13_candidates.json"
    reference_path.write_text(
        json.dumps(
            [
                {
                    "ticker": "AFRM",
                    "entry_price": 70.0,
                    "stop_price": 66.5,
                    "liquidity_score": 75.0,
                    "universe_tier": "CORE",
                    "paper_trade_eligible": True,
                    "watch_only": False,
                    "top3_eligible": True,
                    "actionable_eligible": True,
                }
            ]
        ),
        encoding="utf-8",
    )

    report = normalizer.normalize_legacy_selector_artifacts(
        input_dir=legacy_dir,
        output_dir=tmp_path / "phase13_capture",
        reference_candidates_path=reference_path,
    )

    snapshots = sorted((tmp_path / "phase13_capture" / "daily_selector_artifacts" / "snapshots").glob("daily_selector_2026-05-05_*.json"))
    assert report["source"] == "legacy_daily_selector_artifacts_normalized_to_phase13_shadow_live"
    assert report["input_artifact_count"] == 1
    assert report["selector_snapshot_count"] == 13
    assert len(snapshots) == 13
    payload = json.loads(snapshots[0].read_text(encoding="utf-8"))
    row = payload["rows"][0]
    assert payload["artifact_type"] == "phase13_live_daily_selector"
    assert payload["source"] == "legacy_daily_selector_artifacts_normalized_to_shadow_live"
    assert row["selector_source"] == "legacy_phase12e_daily_selector_normalized_to_phase13"
    assert row["daily_selected"] is True
    assert "selected" not in row
    assert row["raw_signal_source"] == "phase12e_raw_signal"
    assert row["signal_state"] == "ACTIONABLE_SMALL_TRADE"
    assert row["protocol_name"] == "risky_bucket_followthrough_protocol"
    assert row["entry_price"] == 70.0
    assert row["stop_price"] == 66.5
    assert row["liquidity_score"] == 75.0
