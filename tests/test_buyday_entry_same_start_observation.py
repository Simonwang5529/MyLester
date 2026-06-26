from __future__ import annotations

from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest

from scripts import run_buyday_entry_same_start_observation as runner
from scripts.compare_buyday_entry_paper_challenger import ANCHOR_FILE


@pytest.fixture
def stable_collector_health(monkeypatch):
    monkeypatch.setattr(
        runner,
        "_collector_health",
        lambda: {"label": runner.COLLECTOR_LABEL, "running": False, "launchctl_state": "not_loaded"},
    )


def test_same_start_observation_skips_outside_regular_session_without_writing_anchor(
    tmp_path,
    monkeypatch,
    stable_collector_health,
) -> None:
    baseline = tmp_path / "phase13"
    challenger = tmp_path / "phase13_buyday_green_rank2_no_chase"
    monkeypatch.setattr(runner, "BASELINE_DIR", baseline)
    monkeypatch.setattr(runner, "CHALLENGER_DIR", challenger)

    result = runner.run_same_start_observation(
        run_timestamp=datetime(2026, 6, 25, 4, 0, tzinfo=timezone.utc),
    )

    assert result["status"] == "skipped"
    assert result["reason"] == "outside_regular_session"
    assert result["next_observation_time"] == "2026-06-25T09:36:00-04:00"
    assert result["readiness"]["status"] == "waiting_for_regular_session"
    assert result["readiness"]["anchor"]["exists"] is False
    assert result["readiness"]["same_start_comparison"]["comparison_start"] is None
    assert not (challenger / ANCHOR_FILE).exists()
    assert not baseline.exists()


def test_same_start_observation_wait_calculation_before_open() -> None:
    ts = datetime(2026, 6, 25, 12, 0, tzinfo=timezone.utc)  # 8:00 ET Thursday

    next_open = runner._next_regular_session_open(ts)

    assert next_open.isoformat() == "2026-06-25T09:30:00-04:00"
    assert runner._seconds_until_regular_session_open(ts) == 90 * 60


def test_same_start_observation_wait_calculation_uses_open_buffer_for_completed_bar() -> None:
    ts = datetime(2026, 6, 25, 12, 0, tzinfo=timezone.utc)  # 8:00 ET Thursday

    next_observation = runner._next_regular_session_open(ts, buffer_minutes=6)

    assert next_observation.isoformat() == "2026-06-25T09:36:00-04:00"
    assert runner._seconds_until_regular_session_open(ts, buffer_minutes=6) == 96 * 60


def test_same_start_observation_wait_calculation_during_session() -> None:
    ts = datetime(2026, 6, 25, 14, 0, tzinfo=timezone.utc)  # 10:00 ET Thursday

    assert runner._regular_session_now(ts)
    assert runner._seconds_until_regular_session_open(ts) == 0
    assert runner._regular_session_close(ts).isoformat() == "2026-06-25T16:00:00-04:00"
    assert runner._seconds_until_regular_session_close(ts) == 6 * 60 * 60


def test_same_start_observation_wait_calculation_after_friday_close_skips_weekend() -> None:
    ts = datetime(2026, 6, 26, 21, 0, tzinfo=timezone.utc)  # 17:00 ET Friday

    next_open = runner._next_regular_session_open(ts)

    assert next_open.isoformat() == "2026-06-29T09:30:00-04:00"
    assert runner._seconds_until_regular_session_close(ts) == 0


def test_same_start_observation_anchor_is_preserved_across_repeated_runs(tmp_path, monkeypatch) -> None:
    baseline = tmp_path / "phase13"
    challenger = tmp_path / "phase13_buyday_green_rank2_no_chase"
    monkeypatch.setattr(runner, "BASELINE_DIR", baseline)
    monkeypatch.setattr(runner, "CHALLENGER_DIR", challenger)

    first = runner._ensure_anchor(
        challenger,
        run_timestamp=datetime(2026, 6, 25, 13, 35, tzinfo=timezone.utc),
    )
    second = runner._ensure_anchor(
        challenger,
        run_timestamp=datetime(2026, 6, 25, 14, 5, tzinfo=timezone.utc),
    )
    persisted = json.loads((challenger / ANCHOR_FILE).read_text(encoding="utf-8"))

    assert first["created"] is True
    assert second["created"] is False
    assert second["comparison_start"] == "2026-06-25T13:35:00+00:00"
    assert persisted["comparison_start"] == "2026-06-25T13:35:00+00:00"
    assert persisted["challenger_profile"] == "open_price_green_bar_rank2_no_chase_plus_buyday"
    assert persisted["challenger_open_price_entry_filter"] == "green_bar_rank2_no_chase_bypass"


def test_same_start_observation_status_only_is_read_only(tmp_path, monkeypatch, stable_collector_health) -> None:
    baseline = tmp_path / "phase13"
    challenger = tmp_path / "phase13_buyday_green_rank2_no_chase"
    audit_path = tmp_path / "buyday_entry_relaxation_audit.json"
    audit_path.write_text(
        json.dumps(
            {
                "status": "paper_challenger_only",
                "verdict": {
                    "live_profile_sweep_best_policy": "open_price_green_bar_rank2_no_chase_plus_buyday",
                    "live_profile_sweep_tested_windows": 3,
                    "live_profile_sweep_positive_windows": 3,
                    "live_profile_sweep_negative_windows": 0,
                    "live_profile_sweep_min_return_pp_vs_current": 0.91,
                    "live_profile_sweep_avg_return_pp_vs_current": 2.02,
                    "live_profile_sweep_worst_challenger_only_episode_pnl": -93.51,
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(runner, "BASELINE_DIR", baseline)
    monkeypatch.setattr(runner, "CHALLENGER_DIR", challenger)
    monkeypatch.setattr(runner, "DEFAULT_OUTPUT_JSON", audit_path)

    status = runner.build_status(
        now=datetime(2026, 6, 25, 12, 0, tzinfo=timezone.utc),
        open_buffer_minutes=6,
    )

    assert status["status"] == "waiting_for_regular_session"
    assert status["regular_session"] is False
    assert status["next_observation_time"] == "2026-06-25T09:36:00-04:00"
    assert status["anchor"]["exists"] is False
    assert status["collector"]["running"] is False
    assert status["policy_contract"]["baseline"]["buyday_entry_engine"] == "vwap_only"
    assert status["policy_contract"]["challenger"]["profile"] == "open_price_green_bar_rank2_no_chase_plus_buyday"
    assert status["policy_contract"]["challenger"]["open_price_entry_filter"] == "green_bar_rank2_no_chase_bypass"
    assert status["policy_contract"]["challenger"]["green_reclaim_rank_limit"] == 2
    assert status["policy_contract"]["challenger"]["green_reclaim_reject_chasing"] is True
    assert status["policy_contract"]["broker_order_mutation"] is False
    assert status["relaxation_audit"]["best_policy"] == "open_price_green_bar_rank2_no_chase_plus_buyday"
    assert status["relaxation_audit"]["tested_windows"] == 3
    assert status["relaxation_audit"]["min_return_pp_vs_current"] == 0.91
    assert status["relaxation_audit"]["worst_challenger_only_episode_pnl"] == -93.51
    assert "run_buyday_entry_same_start_observation.py" in status["recommended_command"]
    assert not baseline.exists()
    assert not challenger.exists()


def test_same_start_observation_status_requires_anchor_before_comparison_start(
    tmp_path,
    monkeypatch,
    stable_collector_health,
) -> None:
    baseline = tmp_path / "phase13"
    challenger = tmp_path / "phase13_buyday_green_rank2_no_chase"
    monkeypatch.setattr(runner, "BASELINE_DIR", baseline)
    monkeypatch.setattr(runner, "CHALLENGER_DIR", challenger)
    challenger.mkdir(parents=True)
    (challenger / "shadow_run_events.jsonl").write_text(
        json.dumps({"timestamp": "2026-06-25T03:45:00+00:00", "event_type": "after_hours_smoke"}) + "\n",
        encoding="utf-8",
    )

    status = runner.build_status(
        now=datetime(2026, 6, 25, 12, 0, tzinfo=timezone.utc),
        open_buffer_minutes=6,
    )

    assert status["anchor"]["exists"] is False
    assert status["same_start_comparison"]["comparison_start"] is None
    assert status["same_start_comparison"]["comparison_start_source"] == "missing_buyday_entry_same_start_anchor.json"
    assert status["same_start_comparison"]["interpretation"] == "same_start_unavailable"


def test_same_start_observation_status_exposes_latest_blockers(
    tmp_path,
    monkeypatch,
    stable_collector_health,
) -> None:
    baseline = tmp_path / "phase13"
    challenger = tmp_path / "phase13_buyday_green_rank2_no_chase"
    monkeypatch.setattr(runner, "BASELINE_DIR", baseline)
    monkeypatch.setattr(runner, "CHALLENGER_DIR", challenger)
    (challenger / ANCHOR_FILE).parent.mkdir(parents=True)
    (challenger / ANCHOR_FILE).write_text(
        json.dumps({"comparison_start": "2026-06-25T13:35:00+00:00"}),
        encoding="utf-8",
    )
    (challenger / "shadow_daily_report.json").write_text(
        json.dumps(
            {
                "run_id": "2026-06-25T14:00:00+00:00",
                "daily_verdict": "SHADOW_BLOCKED",
                "blocker_attribution": {
                    "blocked_total": 1,
                    "by_reason": {"not_actionable_small_trade": 1},
                    "by_stage": {"simulator_eligibility": 1},
                    "rows": [
                        {
                            "ticker": "CRDO",
                            "rank": 2,
                            "signal_state": "WATCH",
                            "execution_tier": "probe",
                            "blocker_stage": "simulator_eligibility",
                            "blocked_reason": "not_actionable_small_trade",
                        }
                    ],
                },
                "buyday_entry_engine": "vwap_or_green_reclaim",
                "buyday_entry_engine_confirmed": 0,
                "buyday_entry_engine_blocked": 0,
            }
        ),
        encoding="utf-8",
    )

    status = runner.build_status(now=datetime(2026, 6, 25, 14, 0, tzinfo=timezone.utc))

    blockers = status["same_start_comparison"]["latest_blockers"]["challenger"]
    assert blockers["blocked_total"] == 1
    assert blockers["by_reason"] == {"not_actionable_small_trade": 1}
    assert blockers["top_blocked"][0]["ticker"] == "CRDO"
    bottleneck = status["same_start_comparison"]["latest_buyday_bottlenecks"]["challenger"]
    assert bottleneck["status"] == "upstream_pre_buyday_or_simulator_eligibility"
    assert bottleneck["buyday_entry_engine"] == "vwap_or_green_reclaim"
    assert bottleneck["upstream_by_reason"] == {"not_actionable_small_trade": 1}


def test_snapshot_summary_prefers_written_daily_report(tmp_path) -> None:
    output_dir = tmp_path / "phase13"
    output_dir.mkdir()
    (output_dir / "shadow_daily_report.json").write_text(
        json.dumps(
            {
                "daily_verdict": "SHADOW_BLOCKED",
                "buyday_entry_engine": "vwap_or_green_reclaim",
                "open_price_entry_filter": "green_bar_rank2_no_chase_bypass",
                "buyday_entry_engine_confirmed": 2,
                "buyday_entry_engine_blocked": 7,
                "green_reclaim_rank_limit": 2,
                "green_reclaim_reject_chasing": True,
                "paper_trades_opened": 1,
                "paper_trades_closed": 0,
            }
        ),
        encoding="utf-8",
    )

    summary = runner._snapshot_summary(
        output_dir,
        {
            "daily_verdict": None,
            "buyday_entry_engine_confirmed": None,
            "paper_trades_opened": None,
        },
    )

    assert summary["daily_verdict"] == "SHADOW_BLOCKED"
    assert summary["buyday_entry_engine"] == "vwap_or_green_reclaim"
    assert summary["open_price_entry_filter"] == "green_bar_rank2_no_chase_bypass"
    assert summary["confirmed"] == 2
    assert summary["blocked"] == 7
    assert summary["green_reclaim_rank_limit"] == 2
    assert summary["green_reclaim_reject_chasing"] is True
    assert summary["paper_trades_opened"] == 1
    assert summary["paper_trades_closed"] == 0


def test_collector_health_parses_running_launchagent(monkeypatch, tmp_path) -> None:
    stderr_path = tmp_path / "collector.err"
    stderr_path.write_text("warn", encoding="utf-8")
    monkeypatch.setattr(runner, "COLLECTOR_STDOUT", tmp_path / "collector.log")
    monkeypatch.setattr(runner, "COLLECTOR_STDERR", stderr_path)

    def fake_run(*_args, **_kwargs):
        return SimpleNamespace(
            returncode=0,
            stdout="""
state = active
pid = 12345
""",
            stderr="",
        )

    monkeypatch.setattr(runner.subprocess, "run", fake_run)

    health = runner._collector_health()

    assert health["running"] is True
    assert health["pid"] == 12345
    assert health["launchctl_state"] == "active"
    assert health["stderr_bytes"] == 4


def test_collector_health_reports_not_loaded(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(runner, "COLLECTOR_STDOUT", tmp_path / "collector.log")
    monkeypatch.setattr(runner, "COLLECTOR_STDERR", tmp_path / "collector.err")

    def fake_run(*_args, **_kwargs):
        return SimpleNamespace(returncode=113, stdout="", stderr="service not found")

    monkeypatch.setattr(runner.subprocess, "run", fake_run)

    health = runner._collector_health()

    assert health["running"] is False
    assert health["launchctl_state"] == "not_loaded"
    assert health["error"] == "service not found"
