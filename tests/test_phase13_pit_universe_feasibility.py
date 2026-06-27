from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from mypeice.agents.investment.shadow_live.phase13_pit_universe_feasibility import (
    build_pit_universe_feasibility_audit,
)


_ROOT = Path(__file__).resolve().parents[1]


def _write_daily_selector(path: Path, as_of: str, tickers: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "artifact_type": "daily_selector",
                "as_of": as_of,
                "candidate_count": len(tickers),
                "pit_decision_fields_only": True,
                "forbidden_fields_removed": True,
                "rows": [
                    {
                        "ticker": ticker,
                        "active_factor_values": {"rs_score": 80.0, "momentum": 70.0, "liquidity": 55.0},
                        "leader_filter_status": "pass" if idx == 0 else "fail",
                    }
                    for idx, ticker in enumerate(tickers)
                ],
            }
        ),
        encoding="utf-8",
    )


def test_pit_universe_audit_accepts_daily_selector_artifacts_and_rejects_static_sources(tmp_path: Path) -> None:
    pit_root = tmp_path / "runtime" / "shadow_live" / "phase13" / "daily_selector_artifacts"
    _write_daily_selector(pit_root / "daily_selector_2026-01-02.json", "2026-01-02", ["AAA", "BBB"])
    _write_daily_selector(pit_root / "snapshots" / "daily_selector_2026-01-02_153000000000.json", "2026-01-02", ["AAA"])
    _write_daily_selector(pit_root / "daily_selector_2026-01-05.json", "2026-01-05", ["CCC"])

    static_pool = tmp_path / "runtime" / "pool_intelligence" / "pool74_daily_prices_2024_2026.csv"
    static_pool.parent.mkdir(parents=True)
    static_pool.write_text("ticker,date,close\nAAA,2026-01-02,10\n", encoding="utf-8")
    derived = tmp_path / "runtime" / "candidate_selection_dataset.csv"
    derived.write_text("as_of,ticker,fwd_21d_alpha_vs_qqq\n2026-01-02,AAA,0.1\n", encoding="utf-8")

    payload = build_pit_universe_feasibility_audit([tmp_path / "runtime"], min_effective_n=1.0)

    assert payload["accepted_source_count"] == 3
    assert payload["unique_pit_day_count"] == 2
    assert payload["best_source"]["unique_day_count"] == 2
    assert payload["best_source"]["active_factor_value_row_rate"] == 1.0
    assert payload["verdict"]["status"] == "PIT_SOURCE_AVAILABLE_BUT_NOT_POWERED"
    rejected_reasons = {row["reason"] for row in payload["rejected_sources_sample"]}
    assert any("pool74" in reason for reason in rejected_reasons)
    assert any("candidate_selection_dataset" in reason for reason in rejected_reasons)


def test_pit_universe_audit_marks_short_horizon_ready_when_day_gate_is_met(tmp_path: Path) -> None:
    pit_root = tmp_path / "runtime" / "shadow_live" / "phase13" / "daily_selector_artifacts"
    for day in range(6):
        _write_daily_selector(
            pit_root / f"daily_selector_2026-01-{day + 1:02d}.json",
            f"2026-01-{day + 1:02d}",
            ["AAA", "BBB"],
        )

    payload = build_pit_universe_feasibility_audit(
        [tmp_path / "runtime"],
        horizons=(1, 5),
        min_effective_n=1.0,
    )

    assert payload["verdict"]["status"] == "PIT_SOURCE_AVAILABLE_FOR_POWERED_NULL"
    assert payload["verdict"]["ready_horizons"] == ["1", "5"]
    assert payload["horizon_requirements"]["5"]["required_unique_pit_days"] == 6


def test_pit_universe_audit_cli_writes_json_and_markdown(tmp_path: Path) -> None:
    runtime = tmp_path / "runtime"
    pit_root = runtime / "shadow_live" / "phase13" / "daily_selector_artifacts"
    _write_daily_selector(pit_root / "daily_selector_2026-01-02.json", "2026-01-02", ["AAA"])
    output_dir = tmp_path / "out"

    result = subprocess.run(
        [
            sys.executable,
            str(_ROOT / "scripts" / "build_phase13_pit_universe_feasibility_audit.py"),
            "--root",
            str(runtime),
            "--output-dir",
            str(output_dir),
            "--min-effective-n",
            "1",
            "--horizon",
            "1",
        ],
        check=True,
        cwd=_ROOT,
        env={"PYTHONPATH": f"{_ROOT}:{_ROOT / 'src'}", "PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
    )

    stdout = json.loads(result.stdout)
    payload = json.loads((output_dir / "pit_universe_feasibility_audit.json").read_text(encoding="utf-8"))
    markdown = (output_dir / "pit_universe_feasibility_audit.md").read_text(encoding="utf-8")

    assert stdout["accepted_source_count"] == 1
    assert payload["source"] == "phase13_pit_universe_feasibility_audit"
    assert "Phase13 PIT Universe Feasibility Audit" in markdown
