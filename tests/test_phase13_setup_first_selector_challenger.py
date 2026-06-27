from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "build_phase13_setup_first_selector_challenger.py"
_SPEC = importlib.util.spec_from_file_location("build_phase13_setup_first_selector_challenger", _SCRIPT)
challenger = importlib.util.module_from_spec(_SPEC)
sys.modules["build_phase13_setup_first_selector_challenger"] = challenger
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(challenger)


def _row(ticker: str, selected: bool = False) -> dict:
    return {
        "ticker": ticker,
        "daily_selected": selected,
        "daily_eligible": selected,
        "selector_rank": 1 if selected else 99,
        "rank": 1 if selected else 99,
        "rank_overall": 1 if selected else 99,
        "initial_probe_eligible": selected,
        "initial_probe_block_reason": None if selected else "not_daily_selected",
        "signal_state": "ACTIONABLE_SMALL_TRADE" if selected else "WATCH",
        "execution_tier": "initial_probe" if selected else "watch",
    }


def test_rewrite_setup_first_selector_payload_replaces_daily_selected_only() -> None:
    days = [f"2026-05-{d:02d}" for d in (1, 4, 5, 6, 7, 8, 11, 12, 13, 14, 15)]
    panel = {
        "AAA": [{"date": d, "open": 100 + i, "close": 100 + i} for i, d in enumerate(days)],
        "BBB": [{"date": d, "open": 80, "close": 80} for d in days],
    }
    payload = {
        "as_of": "2026-05-15",
        "generated_at": "2026-05-15T19:30:00+00:00",
        "rows": [_row("AAA", selected=False), _row("BBB", selected=True)],
    }
    rewritten, summary = challenger.rewrite_setup_first_selector_payload(
        payload, panel=panel, top_n=1
    )

    by_ticker = {row["ticker"]: row for row in rewritten["rows"]}
    assert by_ticker["AAA"]["daily_selected"] is True
    assert by_ticker["AAA"]["initial_probe_eligible"] is True
    assert by_ticker["AAA"]["initial_probe_block_reason"] is None
    assert by_ticker["AAA"]["setup_first_challenger_original"]["daily_selected"] is False
    assert by_ticker["BBB"]["daily_selected"] is False
    assert by_ticker["BBB"]["initial_probe_block_reason"] == "not_daily_selected"
    assert rewritten["selector_model"] == "phase13_setup_first_selector_challenger_v0"
    assert summary["selected_count"] == 1


def test_build_runtime_writes_root_and_snapshot_artifacts(tmp_path: Path) -> None:
    source = tmp_path / "source"
    artifacts = source / "daily_selector_artifacts"
    snapshots = artifacts / "snapshots"
    snapshots.mkdir(parents=True)
    root_payload = {
        "as_of": "2026-05-15",
        "generated_at": "2026-05-15T19:30:00+00:00",
        "rows": [_row("AAA"), _row("BBB", selected=True)],
    }
    (artifacts / "daily_selector_2026-05-15.json").write_text(
        challenger.json.dumps(root_payload), encoding="utf-8"
    )
    (snapshots / "daily_selector_2026-05-15_153000000000.json").write_text(
        challenger.json.dumps(root_payload), encoding="utf-8"
    )
    panel_path = tmp_path / "panel.csv"
    panel_path.write_text(
        "ticker,date,open,high,low,close,volume\n"
        "AAA,2026-05-01,100,100,100,100,1\n"
        "AAA,2026-05-04,105,105,105,105,1\n"
        "AAA,2026-05-05,110,110,110,110,1\n"
        "AAA,2026-05-06,115,115,115,115,1\n"
        "AAA,2026-05-07,120,120,120,120,1\n"
        "AAA,2026-05-08,118,118,118,118,1\n"
        "AAA,2026-05-11,116,116,116,116,1\n"
        "AAA,2026-05-12,115,115,115,115,1\n"
        "AAA,2026-05-13,114,114,114,114,1\n"
        "AAA,2026-05-14,113,113,113,113,1\n"
        "AAA,2026-05-15,112,112,112,112,1\n"
        "BBB,2026-05-15,80,80,80,80,1\n",
        encoding="utf-8",
    )

    out = tmp_path / "out"
    report = challenger.build_setup_first_selector_challenger_runtime(
        source_runtime_dir=source,
        output_runtime_dir=out,
        daily_panel_path=panel_path,
        start_date="2026-05-01",
        end_date="2026-05-31",
        top_n=1,
    )

    assert report["artifact_file_count"] == 2
    assert (out / "daily_selector_artifacts" / "daily_selector_2026-05-15.json").exists()
    assert (
        out
        / "daily_selector_artifacts"
        / "snapshots"
        / "daily_selector_2026-05-15_153000000000.json"
    ).exists()
    assert (out / "setup_first_selector_challenger_report.json").exists()


def test_fresh_pool74_mode_builds_artifacts_without_source_snapshots(tmp_path: Path) -> None:
    panel_path = tmp_path / "panel.csv"
    panel_path.write_text(
        "ticker,date,open,high,low,close,volume\n"
        "AAA,2026-05-01,100,100,100,100,1000000\n"
        "AAA,2026-05-04,104,104,104,104,1000000\n"
        "AAA,2026-05-05,108,108,108,108,1000000\n"
        "AAA,2026-05-06,112,112,112,112,1000000\n"
        "AAA,2026-05-07,116,116,116,116,1000000\n"
        "AAA,2026-05-08,120,120,120,120,1000000\n"
        "AAA,2026-05-11,118,118,118,118,1000000\n"
        "AAA,2026-05-12,116,116,116,116,1000000\n"
        "AAA,2026-05-13,115,115,115,115,1000000\n"
        "AAA,2026-05-14,114,114,114,114,1000000\n"
        "AAA,2026-05-15,113,113,113,113,1000000\n"
        "BBB,2026-05-01,80,80,80,80,1000000\n"
        "BBB,2026-05-04,80,80,80,80,1000000\n"
        "BBB,2026-05-05,80,80,80,80,1000000\n"
        "BBB,2026-05-06,80,80,80,80,1000000\n"
        "BBB,2026-05-07,80,80,80,80,1000000\n"
        "BBB,2026-05-08,80,80,80,80,1000000\n"
        "BBB,2026-05-11,80,80,80,80,1000000\n"
        "BBB,2026-05-12,80,80,80,80,1000000\n"
        "BBB,2026-05-13,80,80,80,80,1000000\n"
        "BBB,2026-05-14,80,80,80,80,1000000\n"
        "BBB,2026-05-15,80,80,80,80,1000000\n",
        encoding="utf-8",
    )
    universe_path = tmp_path / "universe.json"
    universe_path.write_text(
        challenger.json.dumps(
            {
                "universe": [
                    {"ticker": "AAA", "paper_trade_eligible": True, "watch_only": False},
                    {"ticker": "BBB", "paper_trade_eligible": True, "watch_only": False},
                ]
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "fresh"

    report = challenger.build_setup_first_selector_challenger_runtime(
        source_runtime_dir=tmp_path / "unused",
        output_runtime_dir=out,
        daily_panel_path=panel_path,
        universe_path=universe_path,
        start_date="2026-05-15",
        end_date="2026-05-15",
        top_n=1,
        supply_mode="fresh_pool74",
    )

    assert report["supply_mode"] == "fresh_pool74"
    assert report["available_selector_day_count"] == 1
    daily = out / "daily_selector_artifacts" / "daily_selector_2026-05-15.json"
    assert daily.exists()
    payload = challenger.json.loads(daily.read_text())
    selected = [row for row in payload["rows"] if row["daily_selected"] is True]
    assert [row["ticker"] for row in selected] == ["AAA"]
    assert selected[0]["entry_price"] == 113
    assert selected[0]["stop_price"] == 101.7


def test_fresh_pool74_mode_filters_candidates_by_membership_timeline(tmp_path: Path) -> None:
    panel_path = tmp_path / "panel.csv"
    panel_path.write_text(
        "ticker,date,open,high,low,close,volume\n"
        "AAA,2026-05-01,100,100,100,100,1000000\n"
        "AAA,2026-05-04,104,104,104,104,1000000\n"
        "AAA,2026-05-05,108,108,108,108,1000000\n"
        "AAA,2026-05-06,112,112,112,112,1000000\n"
        "AAA,2026-05-07,116,116,116,116,1000000\n"
        "AAA,2026-05-08,120,120,120,120,1000000\n"
        "AAA,2026-05-11,118,118,118,118,1000000\n"
        "AAA,2026-05-12,116,116,116,116,1000000\n"
        "AAA,2026-05-13,115,115,115,115,1000000\n"
        "AAA,2026-05-14,114,114,114,114,1000000\n"
        "AAA,2026-05-15,113,113,113,113,1000000\n"
        "BBB,2026-05-01,80,80,80,80,1000000\n"
        "BBB,2026-05-04,84,84,84,84,1000000\n"
        "BBB,2026-05-05,88,88,88,88,1000000\n"
        "BBB,2026-05-06,92,92,92,92,1000000\n"
        "BBB,2026-05-07,96,96,96,96,1000000\n"
        "BBB,2026-05-08,100,100,100,100,1000000\n"
        "BBB,2026-05-11,102,102,102,102,1000000\n"
        "BBB,2026-05-12,104,104,104,104,1000000\n"
        "BBB,2026-05-13,106,106,106,106,1000000\n"
        "BBB,2026-05-14,108,108,108,108,1000000\n"
        "BBB,2026-05-15,110,110,110,110,1000000\n",
        encoding="utf-8",
    )
    universe_path = tmp_path / "universe.json"
    universe_path.write_text(
        challenger.json.dumps(
            {
                "universe": [
                    {"ticker": "AAA", "paper_trade_eligible": True, "watch_only": False},
                    {"ticker": "BBB", "paper_trade_eligible": True, "watch_only": False},
                ]
            }
        ),
        encoding="utf-8",
    )
    membership_path = tmp_path / "membership.json"
    membership_path.write_text(
        challenger.json.dumps(
            {
                "tickers": [
                    {
                        "ticker": "AAA",
                        "membership_start_by_mode": {"pit_confirmed": "2026-05-01"},
                    },
                    {
                        "ticker": "BBB",
                        "membership_start_by_mode": {"pit_confirmed": "2026-05-16"},
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "fresh_pit"

    report = challenger.build_setup_first_selector_challenger_runtime(
        source_runtime_dir=tmp_path / "unused",
        output_runtime_dir=out,
        daily_panel_path=panel_path,
        universe_path=universe_path,
        membership_timeline_path=membership_path,
        membership_mode="pit_confirmed",
        start_date="2026-05-15",
        end_date="2026-05-15",
        top_n=1,
        supply_mode="fresh_pool74",
    )

    assert report["membership_mode"] == "pit_confirmed"
    daily = out / "daily_selector_artifacts" / "daily_selector_2026-05-15.json"
    payload = challenger.json.loads(daily.read_text())
    assert [row["ticker"] for row in payload["rows"]] == ["AAA"]
