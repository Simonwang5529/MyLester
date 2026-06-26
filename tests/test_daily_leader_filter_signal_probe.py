from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]


def _synthetic_panel(days: int = 110) -> list[dict]:
    rows = []
    tickers = ["QQQ", "LEAD1", "LEAD2", "BASE1", "BASE2", "LAG1", "LAG2"]
    start = date(2025, 10, 1)
    for day in range(days):
        row_date = (start + timedelta(days=day)).isoformat()
        for ticker in tickers:
            if ticker == "QQQ":
                close = 100 + day * 0.05
                volume = 10_000_000
            elif ticker.startswith("LEAD"):
                close = 20 * (1.06 ** day)
                volume = 5_000_000
            elif ticker.startswith("BASE"):
                close = 30 + day * 0.08
                volume = 2_000_000
            else:
                close = 40 - day * 0.03
                volume = 500_000
            rows.append(
                {
                    "ticker": ticker,
                    "date": row_date,
                    "open": close * 0.99,
                    "high": close * 1.01,
                    "low": close * 0.98,
                    "close": close,
                    "volume": volume,
                }
            )
    return rows


def test_daily_leader_filter_signal_probe_builds_signal_only_rows() -> None:
    from mypeice.agents.investment.shadow_live.daily_leader_filter_signal_probe import (
        build_daily_leader_filter_signal_probe,
    )

    probe = build_daily_leader_filter_signal_probe(
        _synthetic_panel(),
        start_date="2025-12-15",
        end_date="2025-12-26",
        min_effective_n=1.0,
        newey_west_lag_by_horizon={5: 0, 10: 0, 21: 0},
    )

    statuses = {row["leader_filter_status"] for row in probe["candidate_rows"]}

    assert probe["source"] == "daily_leader_filter_signal_probe"
    assert probe["evidence_grade"]["promotion_status"] == "promotes_nothing"
    assert "not_same_pipeline_as_lester_30m_shadow" in probe["evidence_grade"]["limitations"]
    assert "uses_daily_close_quote_proxy_not_intraday_snapshot_quote" in probe["evidence_grade"]["limitations"]
    assert {"pass", "fail"} <= statuses
    assert {"rs_score", "momentum", "liquidity_score"} <= set(probe["candidate_rows"][0])
    assert probe["leader_summary"]["leader_filter_instrumentation"]["pass_fail_row_count"] > 0
    assert probe["leader_summary"]["horizons"]["5"]["coverage"]["status"] == "evaluated"


def test_daily_leader_filter_signal_probe_cli_writes_artifacts(tmp_path: Path) -> None:
    panel_path = tmp_path / "panel.csv"
    output_dir = tmp_path / "daily_probe"
    rows = _synthetic_panel()
    with panel_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    result = subprocess.run(
        [
            sys.executable,
            str(_ROOT / "scripts" / "build_daily_leader_filter_signal_probe.py"),
            "--daily-panel",
            str(panel_path),
            "--start-date",
            "2025-12-15",
            "--end-date",
            "2025-12-26",
            "--output-dir",
            str(output_dir),
            "--min-effective-n",
            "1",
            "--newey-west-lag-5d",
            "0",
            "--newey-west-lag-10d",
            "0",
            "--newey-west-lag-21d",
            "0",
        ],
        check=True,
        cwd=_ROOT,
        env={"PYTHONPATH": f"{_ROOT}:{_ROOT / 'src'}", "PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
    )

    stdout = json.loads(result.stdout)
    payload = json.loads((output_dir / "daily_leader_filter_signal_probe.json").read_text(encoding="utf-8"))
    markdown = (output_dir / "daily_leader_filter_signal_probe.md").read_text(encoding="utf-8")
    rows_csv = (output_dir / "daily_leader_filter_signal_rows.csv").read_text(encoding="utf-8")

    assert stdout["row_count"] > 0
    assert payload["warning"] == "signal-only daily probe; not same-pipeline execution evidence"
    assert "Daily Leader Filter Signal Probe" in markdown
    assert "leader_filter_status" in rows_csv
    assert "rs_score" in rows_csv
