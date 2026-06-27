from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pandas as pd


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "build_phase12e_same_supply_snapshots.py"
_SPEC = importlib.util.spec_from_file_location("build_phase12e_same_supply_snapshots", _SCRIPT)
same_supply = importlib.util.module_from_spec(_SPEC)
sys.modules["build_phase12e_same_supply_snapshots"] = same_supply
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(same_supply)


def test_builds_30m_execution_ready_snapshots_from_phase12e_daily_top3(tmp_path: Path) -> None:
    input_dir = tmp_path / "phase12e" / "daily_selector_artifacts"
    input_dir.mkdir(parents=True)
    (input_dir / "daily_selector_2026-06-01.json").write_text(
        json.dumps(
            {
                "artifact_type": "phase12e_daily_selector",
                "selector_model": "top3_15pct",
                "as_of": "2026-06-01",
                "rows": [
                    {
                        "ticker": "AAA",
                        "rank": 1,
                        "entry_date": "2026-06-01",
                        "selected": True,
                        "first_cluster_flag": True,
                        "short_horizon_score": 91.0,
                        "risk_bucket": "normal",
                        "initial_position_pct": 0.15,
                        "add_allowed": True,
                        "same_day_add_allowed": False,
                        "add_semantics": "followthrough_only_not_entry_time_size_permission",
                        "raw_signal_source": "phase12e",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    histories = {
        "AAA": pd.DataFrame(
            [
                {"Open": 10.0, "High": 10.4, "Low": 9.8, "Close": 10.2, "Volume": 1000},
                {"Open": 10.2, "High": 10.8, "Low": 10.1, "Close": 10.6, "Volume": 1200},
            ],
            index=[
                pd.Timestamp("2026-06-01T13:30:00Z"),
                pd.Timestamp("2026-06-01T14:00:00Z"),
            ],
        )
    }

    report = same_supply.build_same_supply_snapshots(
        input_artifact_dir=input_dir,
        output_runtime_dir=tmp_path / "runtime",
        histories=histories,
    )

    snapshot_paths = sorted((tmp_path / "runtime" / "daily_selector_artifacts" / "snapshots").glob("*.json"))
    assert report["snapshots_written"] == 2
    assert [path.name for path in snapshot_paths] == [
        "daily_selector_2026-06-01_133000000000.json",
        "daily_selector_2026-06-01_140000000000.json",
    ]
    first = json.loads(snapshot_paths[0].read_text(encoding="utf-8"))
    assert first["generated_at"] == "2026-06-01T13:30:00+00:00"
    assert first["source_contract"]["candidate_supply"] == "phase12e_daily_top3_same_supply"
    assert [row["ticker"] for row in first["rows"]] == ["AAA"]
    row = first["rows"][0]
    assert row["signal_state"] == "ACTIONABLE_SMALL_TRADE"
    assert row["paper_trade_eligible"] is True
    assert row["entry_price"] > 0
    assert row["stop_price"] > 0
    assert row["liquidity_score"] is not None
