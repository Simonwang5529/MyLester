from __future__ import annotations

import json
from pathlib import Path

from mypeice.agents.investment.replay_harness import (
    ReplayHarness,
    replay_day_summary,
)


def test_replay_harness_runs_full_simulated_day() -> None:
    fixture = _load_fixture("replay_20d.json")
    harness = ReplayHarness.build(
        series_by_ticker=fixture["series_by_ticker"],
        briefs=fixture["briefs"],
    )

    result = replay_day_summary(harness, fixture["events"])

    assert result["classified_count"] == 2
    assert result["verification"]["ticker"] == "NVDA"
    assert result["chat_research"]["intent"] == "research"
    assert result["chat_action"]["intent"] == "allocation"
    assert result["report"]["agent"] == "report"
    assert result["orchestrator"]["action"] in {"buy", "hold", "sell", "wait", "set_alert", "rebalance", "no_action"}
    assert "candidates" in result["gem_candidates"]
    assert isinstance(result["signal_summary"], list)
    assert result["trace_count"] == 1


def test_replay_harness_is_deterministic() -> None:
    fixture = _load_fixture("replay_20d.json")
    harness = ReplayHarness.build(
        series_by_ticker=fixture["series_by_ticker"],
        briefs=fixture["briefs"],
    )

    first = replay_day_summary(harness, fixture["events"])
    second = replay_day_summary(harness, fixture["events"])

    assert first["chat_research"]["data"]["ticker"] == second["chat_research"]["data"]["ticker"]
    assert first["orchestrator"]["summary"] == second["orchestrator"]["summary"]
    assert first["report"]["allocation"]["monthly_target_return_pct"] == second["report"]["allocation"]["monthly_target_return_pct"]


def _load_fixture(name: str) -> dict[str, object]:
    path = Path(__file__).resolve().parent / "fixtures" / name
    return json.loads(path.read_text())
