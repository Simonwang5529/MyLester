from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "build_shadow_replay_method_comparison.py"
_SPEC = importlib.util.spec_from_file_location("build_shadow_replay_method_comparison", _SCRIPT)
comparison = importlib.util.module_from_spec(_SPEC)
sys.modules["build_shadow_replay_method_comparison"] = comparison
assert _SPEC.loader is not None
_SPEC.loader.exec_module(comparison)


def test_build_comparison_keeps_simplified_and_full_method_lanes(tmp_path: Path) -> None:
    dashboard = {
        "replay_method_comparison": {
            "simplified_e3_dashboard_validation": {
                "portfolio_return": 0.186567,
                "final_equity": 11865.671223,
                "max_drawdown": -0.038006,
                "max_gross_exposure_pct": 0.614559,
                "source_report": "simplified.json",
                "window": {"start": "2026-04-13", "end": "2026-06-11"},
            }
        }
    }
    full = {
        "source_contract": {"candidate_supply": "persisted_daily_selector_artifact_snapshots"},
        "snapshot_count": 390,
        "candidate_rows": 28088,
        "paper_trades_opened": 33,
        "paper_trades_closed": 28,
        "metrics": {
            "portfolio_initial_capital": 10000.0,
            "portfolio_final_equity": 10140.031124,
            "portfolio_total_return": 0.014003,
            "net_realized_pnl": 160.719614,
            "portfolio_max_drawdown": -0.118215,
            "portfolio_max_gross_exposure_pct": 0.728078,
            "profit_factor": 1.0381,
            "win_rate": 0.4286,
        },
    }
    audit = {"final_verdict": "PARTIAL", "summary": {"tier_recompute_mismatches": 0}}

    report = comparison.build_comparison_report(
        dashboard_payload=dashboard,
        full_method_report=full,
        equivalence_audit=audit,
    )

    assert report["return_gap"]["full_method_minus_simplified"] == -0.172564
    assert report["lanes"][0]["lane_id"] == "simplified_e3_dashboard_validation"
    assert report["lanes"][1]["lane_id"] == "full_method_normalized_shadow_live_replay"
    assert report["noise_assessment"]["status"] == "POSSIBLE_BUT_NOT_PROVEN"
    assert report["shadow_policy"]["active_lanes"] == [
        "simplified_e3_dashboard_validation",
        "full_method_normalized_shadow_live_replay",
    ]
    assert report["world_context_tracking"]["status"] == "TRACK_WITH_WORLD_AND_NO_WORLD"
    assert report["world_context_tracking"]["lanes"][0]["lane_id"] == "with_world_live_shadow"
    assert report["world_context_tracking"]["lanes"][0]["historical_backtest_status"] == "NOT_AVAILABLE_YET"
    assert report["world_context_tracking"]["lanes"][1]["lane_id"] == "no_world_price_flow_simplified"
    assert report["world_context_tracking"]["lanes"][1]["portfolio_return"] == 0.186567
    assert report["world_context_tracking"]["lanes"][2]["lane_id"] == "no_world_price_flow_strict_execution"
    assert report["world_context_tracking"]["lanes"][2]["portfolio_return"] == 0.014003


def test_dashboard_payload_is_updated_with_comparison(tmp_path: Path) -> None:
    dashboard_path = tmp_path / "phase12e_bridge_validation.json"
    full_path = tmp_path / "full.json"
    audit_path = tmp_path / "audit.json"
    out_path = tmp_path / "comparison.json"
    dashboard_path.write_text(
        json.dumps(
            {
                "replay_method_comparison": {
                    "simplified_e3_dashboard_validation": {
                        "portfolio_return": 0.10,
                        "final_equity": 11000.0,
                        "source_report": "simplified.json",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    full_path.write_text(
        json.dumps(
            {
                "metrics": {
                    "portfolio_initial_capital": 10000.0,
                    "portfolio_final_equity": 10100.0,
                    "portfolio_total_return": 0.01,
                },
                "paper_trades_opened": 3,
                "paper_trades_closed": 2,
            }
        ),
        encoding="utf-8",
    )
    audit_path.write_text(json.dumps({"final_verdict": "PARTIAL"}), encoding="utf-8")

    report = comparison.write_comparison_outputs(
        dashboard_path=dashboard_path,
        full_method_report_path=full_path,
        equivalence_audit_path=audit_path,
        output_path=out_path,
        update_dashboard=True,
    )

    updated = json.loads(dashboard_path.read_text())
    assert out_path.exists()
    assert updated["shadow_validation_lanes"]["status"] == "DUAL_TRACK_SHADOW_VALIDATION"
    assert updated["shadow_validation_lanes"]["return_gap"] == report["return_gap"]
    assert updated["world_context_tracking_lanes"]["status"] == "TRACK_WITH_WORLD_AND_NO_WORLD"
