from __future__ import annotations

import csv
import json
from pathlib import Path

import importlib.util
import sys

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "phase13d_shadow_live_validation.py"
_SPEC = importlib.util.spec_from_file_location("phase13d_shadow_live_validation", _SCRIPT)
phase13d = importlib.util.module_from_spec(_SPEC)
sys.modules["phase13d_shadow_live_validation"] = phase13d
assert _SPEC.loader is not None
_SPEC.loader.exec_module(phase13d)


def test_phase13d_writes_shadow_live_validation_outputs(tmp_path: Path) -> None:
    _write_jsonl(
        tmp_path / "shadow_signal_ledger.jsonl",
        [
            _signal("2026-06-01T14:30:00+00:00", "AAA", 1, "ACTIONABLE_SMALL_TRADE", True, "Risk On"),
            _signal("2026-06-01T14:45:00+00:00", "BBB", 2, "ACTIONABLE_SMALL_TRADE", False, "Risk On"),
            _signal("2026-06-02T14:30:00+00:00", "CCC", 3, "WATCH", False, "Risk Off"),
        ],
    )
    _write_jsonl(
        tmp_path / "shadow_paper_trades.jsonl",
        [
            {
                "paper_trade_id": "t1",
                "signal_ledger_id": "s-AAA",
                "timestamp": "2026-06-01T14:30:00+00:00",
                "ticker": "AAA",
                "rank": 1,
                "rank_bucket": "RANK1",
                "signal_state": "ACTIONABLE_SMALL_TRADE",
                "add_allowed": True,
                "market_regime": "Risk On",
                "simulated_fill_price": 101.0,
                "paper_trade_created": True,
            }
        ],
    )
    _write_jsonl(
        tmp_path / "shadow_forward_outcomes.jsonl",
        [
            {
                "paper_trade_id": "t1",
                "signal_ledger_id": "s-AAA",
                "ticker": "AAA",
                "forward_1d_state": "REALIZED",
                "forward_1d_return": 0.02,
                "forward_3d_state": "REALIZED",
                "forward_3d_return": 0.04,
                "mae_3d": -0.01,
                "mfe_3d": 0.06,
            }
        ],
    )

    report = phase13d.write_phase13d_outputs(tmp_path, output_dir=tmp_path / "out")

    assert report["phase"] == "Phase 13D"
    assert report["engine_freeze"]["status"] == "ENGINE_FREEZE_30D"
    assert report["daily_summary"]["signals_generated"] == 3
    assert report["daily_summary"]["paper_trades_opened"] == 1
    assert report["weekly_summary"]["actionable_count"] == 2
    assert report["weekly_summary"]["add_allowed_count"] == 1
    assert report["weekly_summary"]["hit_rate_3d"] == 1.0
    assert report["final_verdict"] == "SHADOW_LIVE_SAMPLE_LIMITED"

    for name in [
        "phase13d_shadow_live_report.json",
        "phase13d_weekly_report.md",
        "phase13d_rank_calibration.csv",
        "phase13d_regime_split.csv",
        "phase13d_add_allowed_audit.csv",
        "phase13d_execution_decay.csv",
    ]:
        assert (tmp_path / "out" / name).exists()

    with (tmp_path / "out" / "phase13d_rank_calibration.csv").open() as fh:
        rank_rows = list(csv.DictReader(fh))
    assert rank_rows[0]["rank_bucket"] == "RANK1"
    assert rank_rows[0]["forward_3d_alpha"] == "0.04"


def _signal(
    timestamp: str,
    ticker: str,
    rank: int,
    state: str,
    add_allowed: bool,
    regime: str,
) -> dict:
    return {
        "signal_ledger_id": f"s-{ticker}",
        "timestamp": timestamp,
        "ticker": ticker,
        "rank": rank,
        "rank_bucket": f"RANK{rank}" if rank <= 3 else "OUTSIDE_TOP3",
        "signal_state": state,
        "add_allowed": add_allowed,
        "bid": 100.0,
        "ask": 101.0,
        "simulated_entry_price": 101.1 if state == "ACTIONABLE_SMALL_TRADE" else None,
        "risk_bucket": "normal",
        "market_regime": regime,
        "protocol_name": "risky_bucket_followthrough_protocol",
    }


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
