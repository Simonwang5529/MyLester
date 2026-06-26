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
    "phase13a_universe_coverage_audit",
    _SCRIPTS / "phase13a_universe_coverage_audit.py",
)
assert _SPEC and _SPEC.loader
phase13a = importlib.util.module_from_spec(_SPEC)
sys.modules["phase13a_universe_coverage_audit"] = phase13a
_SPEC.loader.exec_module(phase13a)


def _price_rows() -> list[dict]:
    rows = []
    dates = ["2026-06-01", "2026-06-02", "2026-06-03", "2026-06-04", "2026-06-05", "2026-06-08", "2026-06-09"]
    series = {
        "AAA": [10, 10.5, 11, 12, 13, 14, 15],
        "BBB": [20, 19, 18, 17, 17.5, 18, 19],
        "CCC": [5, 5.1, 5.2, 5.5, 8.0, 8.1, 8.2],
        "MRVL": [50, 51, 52, 53, 54, 55, 56],
    }
    volumes = {
        "AAA": [100, 100, 100, 100, 100, 100, 100],
        "BBB": [100, 100, 100, 100, 100, 100, 100],
        "CCC": [100, 100, 100, 100, 500, 100, 100],
        "MRVL": [100, 100, 100, 100, 100, 100, 100],
    }
    for ticker, closes in series.items():
        for idx, close in enumerate(closes):
            rows.append({
                "ticker": ticker,
                "date": dates[idx],
                "close": str(close),
                "volume": str(volumes[ticker][idx]),
            })
    return rows


def _candidate_rows() -> list[dict]:
    return [
        {"date": "2026-06-01", "ticker": "AAA", "sources": [{"source": "alpha_radar"}]},
        {"date": "2026-06-01", "ticker": "BBB", "sources": [{"source": "watchlist"}]},
        {"date": "2026-06-04", "ticker": "AAA", "sources": [{"source": "alpha_radar"}]},
    ]


def test_phase13a_reports_winner_breakout_event_taxonomy_and_mrvl(tmp_path: Path) -> None:
    report = phase13a.write_phase13a_outputs(
        _price_rows(),
        _candidate_rows(),
        event_rows=[{"checkpoint_date": "2026-06-04", "ticker": "CCC", "coarse_event_type": "earnings"}],
        out_dir=tmp_path,
        lookback_days=10,
        as_of="2026-06-09",
    )

    assert report["coverage"]["market_winner_top20_3d"]["total"] > 0
    assert report["coverage"]["breakout"]["total"] == 1
    assert report["coverage"]["breakout"]["covered"] == 0
    assert report["coverage"]["event"]["total"] == 1
    assert report["coverage"]["event"]["covered"] == 0
    assert report["missed_opportunity_taxonomy"]["Radar Missing"] >= 1
    mrvl = {row["layer"]: row for row in report["mrvl_case_study"]}
    assert mrvl["candidate_universe_builder_emotion_universe"]["status"] == "FOUND"
    assert mrvl["scorecard"]["status"] == "MISSING"
    assert report["final_verdict"] in {
        "UNIVERSE_COVERAGE_PASS",
        "UNIVERSE_COVERAGE_PARTIAL",
        "UNIVERSE_COVERAGE_FAIL",
    }

    for name in [
        "phase13a_universe_coverage_report.json",
        "phase13a_universe_coverage_summary.md",
        "phase13a_market_winner_coverage.csv",
        "phase13a_breakout_coverage.csv",
        "phase13a_event_coverage.csv",
        "phase13a_missed_opportunity_taxonomy.csv",
        "phase13a_universe_source_contribution.csv",
        "phase13a_mrvl_case_study.csv",
    ]:
        assert (tmp_path / name).exists()
    written = json.loads((tmp_path / "phase13a_universe_coverage_report.json").read_text())
    assert written["final_verdict"] == report["final_verdict"]
    with (tmp_path / "phase13a_universe_source_contribution.csv").open() as fh:
        sources = {row["source"] for row in csv.DictReader(fh)}
    assert {"alpha_radar", "watchlist"}.issubset(sources)
