from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

_SPEC = importlib.util.spec_from_file_location(
    "pit_phase_report_diff",
    _SCRIPTS / "pit_phase_report_diff.py",
)
assert _SPEC and _SPEC.loader
pit_diff = importlib.util.module_from_spec(_SPEC)
sys.modules["pit_phase_report_diff"] = pit_diff
_SPEC.loader.exec_module(pit_diff)


def _write_report(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=2))


def _phase8_report(top1: float, top3: float, top5: float, small: float) -> dict:
    return {
        "topn_results": {
            "top1": {"forward_3d_alpha": top1},
            "top3": {"forward_3d_alpha": top3},
            "top5": {"forward_3d_alpha": top5},
        },
        "small_trade_risk": {"forward_3d_alpha": small},
    }


def _phase10_report(baseline: float, follow: float, risky: float) -> dict:
    return {
        "policy_comparison": {
            "baseline": {"weighted_3d_alpha": baseline, "stop_hit_rate": 0.5},
            "followthrough_only_add": {"weighted_3d_alpha": follow, "alpha_retention": 1.2},
            "risky_bucket_followthrough_protocol": {"weighted_3d_alpha": risky, "alpha_retention": 0.9},
        }
    }


def _phase11_report(baseline: float, protocol: float) -> dict:
    return {
        "risk_improvement": {
            "baseline": {"weighted_3d_alpha": baseline},
            "protocol_adjusted": {"weighted_3d_alpha": protocol, "alpha_retention": 0.8},
        }
    }


def _phase12e_report(cagr_1: float, cagr_25: float) -> dict:
    return {
        "percent_model_comparison": {
            "top3_1pct": {"total_return": 0.1, "CAGR": cagr_1, "Sharpe": 2.0},
            "top3_25pct": {"total_return": 1.0, "CAGR": cagr_25, "Sharpe": 2.0},
        }
    }


def test_build_pit_phase_report_diff_compares_phase8_alpha_decay_and_phase12e_growth_curve(tmp_path: Path) -> None:
    baseline_dir = tmp_path / "baseline"
    pit_dir = tmp_path / "pit"
    baseline_dir.mkdir()
    pit_dir.mkdir()

    _write_report(
        baseline_dir / "phase8_short_horizon_replay_report.json",
        _phase8_report(0.026821, 0.015739, 0.0118, 0.011419),
    )
    _write_report(
        pit_dir / "phase8_short_horizon_replay_report.json",
        _phase8_report(0.042903, 0.02388, 0.018394, 0.018197),
    )
    _write_report(
        baseline_dir / "phase10_risk_policy_report.json",
        _phase10_report(0.011412, 0.015325, 0.013413),
    )
    _write_report(
        pit_dir / "phase10_risk_policy_report.json",
        _phase10_report(0.018197, 0.020234, 0.017388),
    )
    _write_report(
        baseline_dir / "phase11_protocol_integration_report.json",
        _phase11_report(0.011413, 0.021658),
    )
    _write_report(
        pit_dir / "phase11_protocol_integration_report.json",
        _phase11_report(0.018197, 0.027723),
    )
    _write_report(
        baseline_dir / "phase12e_percent_sizing_report.json",
        _phase12e_report(0.013987, 0.38428),
    )
    _write_report(
        pit_dir / "phase12e_percent_sizing_report.json",
        _phase12e_report(0.08183, 5.13322),
    )

    diff = pit_diff.build_pit_phase_report_diff(baseline_dir=baseline_dir, pit_dir=pit_dir)

    assert diff["phases"]["phase8"]["metrics"]["top1_forward_3d_alpha"]["delta"] == 0.016082
    assert diff["phases"]["phase8"]["alpha_decay"]["top1_minus_top5"]["pit"] == 0.024509
    assert diff["phases"]["phase10"]["metrics"]["baseline_weighted_3d_alpha"]["delta"] == 0.006785
    assert diff["phases"]["phase11"]["metrics"]["protocol_weighted_3d_alpha"]["delta"] == 0.006065
    assert diff["phases"]["phase12e"]["metrics"]["top3_1pct_CAGR"]["delta"] == 0.067843
    assert diff["phases"]["phase12e"]["metrics"]["top3_25pct_CAGR"]["delta"] == 4.74894


def test_build_pit_phase_report_diff_resolves_nested_phase_directories(tmp_path: Path) -> None:
    baseline_dir = tmp_path / "baseline"
    pit_dir = tmp_path / "pit"
    (baseline_dir / "phase8").mkdir(parents=True)
    (pit_dir / "phase8").mkdir(parents=True)

    _write_report(
        baseline_dir / "phase8" / "phase8_short_horizon_replay_report.json",
        _phase8_report(0.01, 0.005, 0.001, 0.0),
    )
    _write_report(
        pit_dir / "phase8" / "phase8_short_horizon_replay_report.json",
        _phase8_report(0.02, 0.01, 0.005, 0.002),
    )

    diff = pit_diff.build_pit_phase_report_diff(baseline_dir=baseline_dir, pit_dir=pit_dir)

    assert diff["phases"]["phase8"]["baseline_report"].endswith("baseline/phase8/phase8_short_horizon_replay_report.json")
    assert diff["phases"]["phase8"]["pit_report"].endswith("pit/phase8/phase8_short_horizon_replay_report.json")
