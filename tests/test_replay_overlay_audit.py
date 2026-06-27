from __future__ import annotations

import csv
import importlib.util
import json
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

_SPEC = importlib.util.spec_from_file_location(
    "audit_replay_overlays",
    _SCRIPTS / "audit_replay_overlays.py",
)
assert _SPEC and _SPEC.loader
audit = importlib.util.module_from_spec(_SPEC)
sys.modules["audit_replay_overlays"] = audit
_SPEC.loader.exec_module(audit)


def test_audit_artifacts_writes_overlay_csvs(tmp_path: Path) -> None:
    artifact = {
        "config": {
            "start_date": "2025-01-27",
            "end_date": "2026-01-26",
            "benchmark": "QQQ",
            "rebalance_days": 1,
            "initial_cash": 100000.0,
            "max_position_pct": 0.02,
            "news_window_days": 3,
            "universe": ["PLTR", "QQQ"],
        },
        "coverage": {},
        "blocked_deployments": [
            {
                "date": "2025-03-01",
                "ticker": "PLTR",
                "grade": "A",
                "score": 11.5,
                "thesis": "PLTR:price_only:grade_A:entry_CONFIRMED",
                "memory_features": {
                    "market_regime": "Risk Off",
                    "entry_state": "CONFIRMED",
                    "flow_gate": "probe_allowed",
                    "event_gate": "probe_allowed",
                },
            }
        ],
        "portfolio_curve": [
            {"date": "2025-01-01", "net_liquidation": 100000.0},
            {"date": "2025-01-02", "net_liquidation": 98000.0},
            {"date": "2025-01-03", "net_liquidation": 101000.0},
        ],
        "trades": [
            {
                "ticker": "PLTR",
                "entry_date": "2025-01-02",
                "exit_date": "2025-01-03",
                "exit_trigger": "hard_stop",
                "return_pct": -10.0,
                "alpha_pct": -8.0,
                "pnl": -200.0,
                "portfolio_contribution_pct": -0.002,
                "entry_rank": 1,
                "entry_reason": [
                    "ranked_score=11.5",
                    "grade=A",
                    "entry_state=CONFIRMED",
                    "market_regime=Neutral",
                    "flow_gate=probe_allowed",
                    "event_gate=probe_allowed",
                    "memory_action=allow",
                ],
                "exit_reason": "stop",
                "thesis": "PLTR:price_only:grade_A:entry_CONFIRMED",
            }
        ],
        "layer_metrics": {
            "portfolio": {"total_return": 0.05, "max_drawdown": -0.02},
            "deployment": {
                "blocked_count": 1,
                "failure_memory_audit": {
                    "per_block_audit": [
                        {
                            "ticker": "PLTR",
                            "blocked_date": "2025-03-01",
                            "would_have_entry_date": "2025-03-02",
                            "would_have_amount": 2000.0,
                            "memory_state": "risk_off_entry_block",
                            "would_have_alpha_10d": 0.02,
                            "would_have_alpha_20d": 0.12,
                            "alpha_saved_20d": -0.12,
                            "reason": "Risk Off entry filter blocked non-survivor Top1 setup.",
                        }
                    ]
                },
            },
            "ranking_quality_shadow_audit": {
                "switch_rate": 0.5,
                "avg_shadow_delta_20d": -0.1,
                "positive_switch_rate": 0.25,
                "missed_winner_count": 1,
                "switch_examples": [
                    {
                        "date": "2025-03-01",
                        "classification": "worsened",
                        "shadow_delta_20d_alpha": -0.2,
                        "raw_top1": {
                            "ticker": "PLTR",
                            "20d_alpha": 0.3,
                            "raw_score": 11.5,
                            "quality_adjusted_score": 7.0,
                            "extension_score": 80,
                            "rotation_alignment_score": 55,
                            "grade": "A",
                            "entry_state": "CONFIRMED",
                            "flow_gate": "probe_allowed",
                            "event_gate": "probe_allowed",
                            "ranking_quality_rules": ["extended_move_penalty"],
                        },
                        "quality_top1": {
                            "ticker": "QQQ",
                            "20d_alpha": 0.1,
                            "raw_score": 8.0,
                            "quality_adjusted_score": 8.0,
                            "extension_score": 5,
                            "rotation_alignment_score": 80,
                            "grade": "B",
                            "entry_state": "CONSTRUCTIVE",
                            "flow_gate": "validate_first",
                            "event_gate": "validate_first",
                            "ranking_quality_rules": [],
                        },
                        "attribution": {"raw_extension_bin": "60_100"},
                    }
                ],
            },
            "exit_attribution": {
                "by_trigger": {
                    "hard_stop": {
                        "exit_count": 1,
                        "future_20d_alpha": {"mean_alpha": 0.15},
                        "regret_20d": {"mean_alpha": 0.15},
                    }
                },
                "top_regret_exits": [
                    {
                        "ticker": "PLTR",
                        "exit_date": "2025-01-03",
                        "exit_trigger": "hard_stop",
                        "future_20d_alpha": 0.15,
                        "exit_reason": "stop",
                    }
                ],
            },
        },
    }
    artifact_path = tmp_path / "agent_v1_candidate_12mo_full_agent_noleak_test.json"
    artifact_path.write_text(json.dumps(artifact))

    result = audit.audit_artifacts([artifact_path], tmp_path / "out")

    assert result["summaries"][0]["risk_off_block"]["avg_would_have_alpha_20d"] == 0.12
    assert result["summaries"][0]["risk_off_block"]["missed_winner_count"] == 1
    risk_rows = list(csv.DictReader((tmp_path / "out/risk_off_block_audit.csv").open()))
    assert risk_rows[0]["block_outcome"] == "missed_winner"
    dd_rows = list(csv.DictReader((tmp_path / "out/drawdown_trade_audit.csv").open()))
    assert dd_rows[0]["market_regime"] == "Neutral"
    shadow_rows = list(csv.DictReader((tmp_path / "out/shadow_rerank_audit.csv").open()))
    assert shadow_rows[0]["classification"] == "worsened"
    comparison_rows = list(csv.DictReader((tmp_path / "out/variant_comparison.csv").open()))
    assert comparison_rows[0]["variant_hint"] == "baseline_candidate"
