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
    "phase12_shadow_live_recorder",
    _SCRIPTS / "phase12_shadow_live_recorder.py",
)
assert _SPEC and _SPEC.loader
recorder = importlib.util.module_from_spec(_SPEC)
sys.modules["phase12_shadow_live_recorder"] = recorder
_SPEC.loader.exec_module(recorder)


def test_shadow_live_recorder_appends_actionable_candidates_without_trading(tmp_path) -> None:
    shadow_output = {
        "as_of": "2026-06-10",
        "candidates": [
            {
                "ticker": "AAA",
                "unified_score_payload": {
                    "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                    "short_horizon_score": 82.5,
                    "small_trade_upgrade_state": "ADD_ALLOWED",
                },
                "execution_qualification_payload": {
                    "risk_bucket": "normal",
                    "add_allowed": True,
                    "same_day_add_allowed": False,
                    "initial_tranche_multiplier": 1.0,
                    "protocol_name": "risky_bucket_followthrough_protocol",
                },
            },
            {
                "ticker": "BBB",
                "unified_score_payload": {"short_horizon_state": "WATCH"},
                "execution_qualification_payload": {},
            },
        ],
    }
    source = tmp_path / "shadow_output.json"
    log = tmp_path / "phase12_shadow_live_log.csv"
    source.write_text(json.dumps(shadow_output))

    result = recorder.append_shadow_live_observations(shadow_output, output_path=log)

    assert result["appended_count"] == 1
    with log.open() as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 1
    assert rows[0]["ticker"] == "AAA"
    assert rows[0]["actionable"] == "True"
    assert rows[0]["add_allowed"] == "True"
    assert rows[0]["realized_forward_3d"] == ""


def test_shadow_live_recorder_does_not_duplicate_same_date_ticker(tmp_path) -> None:
    shadow_output = {
        "as_of": "2026-06-10",
        "candidates": [
            {
                "ticker": "AAA",
                "unified_score_payload": {"short_horizon_state": "ACTIONABLE_SMALL_TRADE"},
                "execution_qualification_payload": {"protocol_name": "risky_bucket_followthrough_protocol"},
            },
        ],
    }
    log = tmp_path / "phase12_shadow_live_log.csv"

    recorder.append_shadow_live_observations(shadow_output, output_path=log)
    result = recorder.append_shadow_live_observations(shadow_output, output_path=log)

    assert result["appended_count"] == 0
    with log.open() as fh:
        assert len(list(csv.DictReader(fh))) == 1


def test_resolve_shadow_output_prefers_runtime_default(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    runtime_output = tmp_path / "runtime" / "shadow_live" / "shadow_output.json"
    legacy_output = tmp_path / "shadow_output.json"
    runtime_output.parent.mkdir(parents=True)
    runtime_output.write_text("{}")
    legacy_output.write_text("{}")

    assert recorder._resolve_shadow_output_path(None) == runtime_output


def test_resolve_shadow_output_falls_back_to_legacy_root_output(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    legacy_output = tmp_path / "shadow_output.json"
    legacy_output.write_text("{}")

    assert recorder._resolve_shadow_output_path(None) == legacy_output
