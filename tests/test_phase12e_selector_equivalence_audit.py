from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "audit_phase12e_selector_live_equivalence.py"
_SPEC = importlib.util.spec_from_file_location("audit_phase12e_selector_live_equivalence", _SCRIPT)
audit = importlib.util.module_from_spec(_SPEC)
sys.modules["audit_phase12e_selector_live_equivalence"] = audit
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(audit)


def test_audit_fails_when_live_selector_uses_phase8_not_old_phase12e_top3(tmp_path: Path) -> None:
    old_dir = tmp_path / "old"
    old_dir.mkdir()
    (old_dir / "daily_selector_2026-06-01.json").write_text(
        json.dumps(
            {
                "selector_model": "top3_15pct",
                "as_of": "2026-06-01",
                "rows": [
                    {"ticker": "AAA", "rank": 1, "short_horizon_score": 90.0},
                    {"ticker": "BBB", "rank": 2, "short_horizon_score": 80.0},
                    {"ticker": "CCC", "rank": 3, "short_horizon_score": 70.0},
                ],
            }
        ),
        encoding="utf-8",
    )
    live_dir = tmp_path / "live" / "daily_selector_artifacts" / "snapshots"
    live_dir.mkdir(parents=True)
    (live_dir / "daily_selector_2026-06-01_133000000000.json").write_text(
        json.dumps(
            {
                "selector_model": "phase8_live_resolve_opportunity_tier",
                "as_of": "2026-06-01",
                "generated_at": "2026-06-01T13:30:00+00:00",
                "rows": [
                    {
                        "ticker": "DDD",
                        "rank": 1,
                        "daily_selected": True,
                        "short_horizon_score": 95.0,
                        "raw_signal_source": "live_phase8_selector",
                    },
                    {
                        "ticker": "AAA",
                        "rank": 2,
                        "daily_selected": True,
                        "short_horizon_score": 90.0,
                        "raw_signal_source": "live_phase8_selector",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    report = audit.build_selector_equivalence_audit(
        old_phase12e_artifact_dir=old_dir,
        live_runtime_dir=tmp_path / "live",
        output_path=tmp_path / "audit.json",
    )

    assert report["verdict"] == "FAIL_NOT_REPRODUCING_OLD_PHASE12E_SELECTOR"
    assert report["summary"]["matched_days"] == 1
    assert report["summary"]["exact_top3_match_days"] == 0
    assert report["daily_results"][0]["old_top3"] == ["AAA", "BBB", "CCC"]
    assert report["daily_results"][0]["live_selected_top3"] == ["DDD", "AAA"]
    assert "selector_model_mismatch" in report["blocking_reasons"]


def test_audit_passes_when_live_snapshot_replays_old_phase12e_top3(tmp_path: Path) -> None:
    old_dir = tmp_path / "old"
    old_dir.mkdir()
    (old_dir / "daily_selector_2026-06-01.json").write_text(
        json.dumps(
            {
                "selector_model": "top3_15pct",
                "as_of": "2026-06-01",
                "rows": [
                    {"ticker": "AAA", "rank": 1, "short_horizon_score": 90.0},
                    {"ticker": "BBB", "rank": 2, "short_horizon_score": 80.0},
                    {"ticker": "CCC", "rank": 3, "short_horizon_score": 70.0},
                ],
            }
        ),
        encoding="utf-8",
    )
    live_dir = tmp_path / "live" / "daily_selector_artifacts" / "snapshots"
    live_dir.mkdir(parents=True)
    (live_dir / "daily_selector_2026-06-01_133000000000.json").write_text(
        json.dumps(
            {
                "selector_model": "phase12e_original_daily_top3",
                "as_of": "2026-06-01",
                "generated_at": "2026-06-01T13:30:00+00:00",
                "rows": [
                    {"ticker": "AAA", "rank": 1, "daily_selected": True, "raw_signal_source": "phase12e_daily_selector"},
                    {"ticker": "BBB", "rank": 2, "daily_selected": True, "raw_signal_source": "phase12e_daily_selector"},
                    {"ticker": "CCC", "rank": 3, "daily_selected": True, "raw_signal_source": "phase12e_daily_selector"},
                ],
            }
        ),
        encoding="utf-8",
    )

    report = audit.build_selector_equivalence_audit(
        old_phase12e_artifact_dir=old_dir,
        live_runtime_dir=tmp_path / "live",
        output_path=tmp_path / "audit.json",
    )

    assert report["verdict"] == "PASS_REPRODUCES_OLD_PHASE12E_SELECTOR"
    assert report["blocking_reasons"] == []
