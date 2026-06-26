from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "phase13_unified_shadow_live_replay.py"
_SPEC = importlib.util.spec_from_file_location("phase13_unified_shadow_live_replay", _SCRIPT)
phase13_unified_replay = importlib.util.module_from_spec(_SPEC)
sys.modules["phase13_unified_shadow_live_replay"] = phase13_unified_replay
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(phase13_unified_replay)


def test_unified_replay_reads_persisted_daily_selector_artifacts_as_supply(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "phase13"
    artifact_dir = runtime_dir / "daily_selector_artifacts"
    artifact_dir.mkdir(parents=True)
    (runtime_dir / "shadow_signal_ledger.jsonl").write_text("", encoding="utf-8")
    (runtime_dir / "shadow_paper_trades.jsonl").write_text("", encoding="utf-8")
    (runtime_dir / "shadow_positions.json").write_text(json.dumps({"open_positions": {}}), encoding="utf-8")

    (artifact_dir / "daily_selector_2026-06-12.json").write_text(
        json.dumps(
            {
                "artifact_type": "phase13_live_daily_selector",
                "as_of": "2026-06-12",
                "generated_at": "2026-06-12T14:30:00+00:00",
                "rows": [
                    {
                        "ticker": "CELH",
                        "rank": 4,
                        "daily_selected": True,
                        "selector_source": "phase13_live_daily_selector_artifact",
                        "net_return": 0.99,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    report = phase13_unified_replay.build_unified_shadow_live_replay_report(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
    )

    supply = report["candidate_supply"]
    assert supply["source"] == "persisted_daily_selector_artifacts"
    assert supply["candidate_rows"] == 1
    assert supply["tickers"] == ["CELH"]
    assert supply["artifacts"][0]["path"].endswith("daily_selector_2026-06-12.json")
    assert "net_return" not in supply["rows"][0]


def test_unified_replay_prefers_append_only_selector_snapshots_over_daily_overwrite(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "phase13"
    artifact_dir = runtime_dir / "daily_selector_artifacts"
    snapshot_dir = artifact_dir / "snapshots"
    snapshot_dir.mkdir(parents=True)
    (runtime_dir / "shadow_signal_ledger.jsonl").write_text("", encoding="utf-8")
    (runtime_dir / "shadow_paper_trades.jsonl").write_text("", encoding="utf-8")

    daily_payload = {
        "artifact_type": "phase13_live_daily_selector",
        "as_of": "2026-06-12",
        "generated_at": "2026-06-12T20:00:00+00:00",
        "rows": [{"ticker": "DAILY_ONLY", "rank": 1}],
    }
    snapshot_payload = {
        "artifact_type": "phase13_live_daily_selector",
        "as_of": "2026-06-12",
        "generated_at": "2026-06-12T14:30:00+00:00",
        "rows": [{"ticker": "SNAPSHOT_ONLY", "rank": 1}],
    }
    (artifact_dir / "daily_selector_2026-06-12.json").write_text(json.dumps(daily_payload), encoding="utf-8")
    (snapshot_dir / "daily_selector_2026-06-12_143000000000.json").write_text(json.dumps(snapshot_payload), encoding="utf-8")

    report = phase13_unified_replay.build_unified_shadow_live_replay_report(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
    )

    supply = report["candidate_supply"]
    assert supply["candidate_rows"] == 1
    assert supply["tickers"] == ["SNAPSHOT_ONLY"]
    assert supply["artifacts"][0]["path"].endswith("snapshots/daily_selector_2026-06-12_143000000000.json")
