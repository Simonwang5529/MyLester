from __future__ import annotations

import json
import pathlib
import tempfile

import pytest

from mypeice.agents.investment.market_story import MarketStoryService
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_store import WorldModelStore


def _wm_store() -> WorldModelStore:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "test.db")
    return WorldModelStore(store=base)


def test_market_story_generates_markdown_and_json(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "mypeice.agents.investment.market_story.call_llm",
        lambda *args, **kwargs: "今天市场主线是 AI 财报和资金情绪，交易上需要等确认。",
    )
    service = MarketStoryService(artifact_dir=tmp_path, wm_store=_wm_store())

    result = service.generate(
        as_of="2026-06-03",
        portfolio_summary={
            "total_value": 40000,
            "positions": [{"ticker": "NVDA"}, {"ticker": "AVGO"}],
        },
        scored_events=[
            {
                "title": "AVGO reports earnings",
                "source": "example",
                "event_type": "earnings",
                "direction": "bullish",
                "impact_score": 82,
                "affected_tickers": ["AVGO"],
            },
            {
                "title": "AVGO earnings report shows stronger AI infrastructure demand",
                "source": "second example",
                "event_type": "earnings",
                "direction": "bullish",
                "impact_score": 78,
                "affected_tickers": ["AVGO"],
            },
            {
                "title": "Treasury yields fall after inflation data",
                "source": "example",
                "event_type": "macro_inflation",
                "direction": "neutral",
                "impact_score": 64,
                "affected_tickers": ["QQQ"],
            },
        ],
        coverage_report={"source_status_counts": {"ok": 2}, "total_sources": 2, "total_events": 2},
    )

    md_path = tmp_path / "2026-06-03.md"
    json_path = tmp_path / "2026-06-03.json"
    assert result["download_markdown_url"].endswith("/2026-06-03?format=markdown")
    assert md_path.exists()
    assert json_path.exists()
    markdown = md_path.read_text(encoding="utf-8")
    assert "Market Story - 2026-06-03" in markdown
    assert "AVGO reports earnings" in markdown
    assert "Captured Facts" in markdown
    assert "Top Story Clusters" in markdown
    assert "Morning Trade Candidates" not in markdown
    assert "Portfolio Decisions" not in markdown
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["scope"] == "objective_world_event_story"
    assert payload["event_summary"]["event_count"] == 3
    assert payload["event_summary"]["story_cluster_count"] == 2
    assert payload["events"][0]["title"] == "AVGO reports earnings"
    assert payload["story_clusters"][0]["event_count"] == 2
    assert len(payload["story_clusters"][0]["evidence"]) == 2
    assert payload["market_interpretation"]["layer"] == "market_interpretation"
    assert payload["market_interpretation"]["ticker_interpretations"]["AVGO"]["narrative"] == "AI Infrastructure"
    assert payload["portfolio_context"]["position_tickers"][0] == "NVDA"


def test_market_story_latest_and_safe_path(tmp_path):
    service = MarketStoryService(artifact_dir=tmp_path, wm_store=_wm_store())
    service.generate(as_of="2026-06-03", scored_events=[])

    latest = service.latest()
    assert latest is not None
    assert latest["story_id"] == "2026-06-03"
    with pytest.raises(FileNotFoundError):
        service.path_for("../2026-06-03", "markdown")


def test_generate_persists_high_signal_events_to_wm_store(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "mypeice.agents.investment.market_story.call_llm",
        lambda *args, **kwargs: "narrative",
    )
    wm = _wm_store()
    service = MarketStoryService(artifact_dir=tmp_path, wm_store=wm)

    service.generate(
        as_of="2026-06-03",
        scored_events=[
            {
                "title": "AVGO earnings beat",
                "event_type": "earnings",
                "direction": "bullish",
                "impact_score": 82,
                "affected_tickers": ["AVGO"],
                "url": "https://example.com/avgo",
            },
        ],
    )

    events = wm.get_events_for_tickers(["AVGO"], as_of="2026-06-03", days_back=0)
    assert len(events) == 1
    assert events[0]["event_type"] == "earnings"
    assert events[0]["direction"] == "bullish"
    assert events[0]["confidence"] == "high"
    observations = wm.get_observations("AVGO", limit=5)
    assert len(observations) == 1
    assert observations[0]["source_type"] == "market_story"


def test_generate_persists_non_avgo_market_moving_events(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "mypeice.agents.investment.market_story.call_llm",
        lambda *args, **kwargs: "narrative",
    )
    wm = _wm_store()
    service = MarketStoryService(artifact_dir=tmp_path, wm_store=wm)

    service.generate(
        as_of="2026-06-03",
        scored_events=[
            {
                "title": "Export controls tighten for advanced AI chips",
                "event_type": "regulation",
                "direction": "bearish",
                "impact_score": 88,
                "affected_tickers": ["NVDA", "AMD", "TSM"],
                "summary": "Policy risk can compress near-term semiconductor risk appetite.",
            },
        ],
    )

    events = wm.get_events_for_tickers(["TSM"], as_of="2026-06-03", days_back=0)
    assert len(events) == 1
    assert events[0]["event_type"] == "regulation"
    assert events[0]["direction"] == "bearish"
    assert "Regulatory action" in events[0]["expected_mechanism"]
    assert wm.get_observations("NVDA", limit=5)
    assert wm.get_observations("AMD", limit=5)
    assert wm.get_observations("TSM", limit=5)


def test_generate_skips_low_score_events(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "mypeice.agents.investment.market_story.call_llm",
        lambda *args, **kwargs: "narrative",
    )
    wm = _wm_store()
    service = MarketStoryService(artifact_dir=tmp_path, wm_store=wm)

    service.generate(
        as_of="2026-06-03",
        scored_events=[
            {
                "title": "Minor rumour",
                "event_type": "general_news",
                "direction": "neutral",
                "impact_score": 20,  # below threshold
                "affected_tickers": ["AAPL"],
            },
        ],
    )

    events = wm.get_events_for_tickers(["AAPL"], as_of="2026-06-03", days_back=0)
    assert len(events) == 0


def test_generate_skips_tickerless_events(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "mypeice.agents.investment.market_story.call_llm",
        lambda *args, **kwargs: "narrative",
    )
    wm = _wm_store()
    service = MarketStoryService(artifact_dir=tmp_path, wm_store=wm)

    service.generate(
        as_of="2026-06-03",
        scored_events=[
            {
                "title": "Fed raises rates",
                "event_type": "macro_rates",
                "direction": "bearish",
                "impact_score": 85,
                "affected_tickers": [],  # no ticker
            },
        ],
    )

    with wm.store.connect() as conn:
        count = conn.execute("SELECT COUNT(*) FROM interpreted_events").fetchone()[0]
    assert count == 0


def test_generate_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "mypeice.agents.investment.market_story.call_llm",
        lambda *args, **kwargs: "narrative",
    )
    wm = _wm_store()
    service = MarketStoryService(artifact_dir=tmp_path, wm_store=wm)
    events = [
        {
            "title": "NVDA data center demand",
            "event_type": "earnings",
            "direction": "bullish",
            "impact_score": 75,
            "affected_tickers": ["NVDA"],
        }
    ]
    service.generate(as_of="2026-06-03", scored_events=events)
    service.generate(as_of="2026-06-03", scored_events=events)

    rows = wm.get_events_for_tickers(["NVDA"], as_of="2026-06-03", days_back=0)
    assert len(rows) == 1  # deduped, not doubled


def test_generate_persists_important_event_with_low_score(tmp_path, monkeypatch):
    """Earnings/regulatory events must be persisted even if impact_score < 30.

    The score filter is for general news only; events with requires_deep_analysis=True
    (earnings, regulatory, analyst, etc.) should always be persisted.
    """
    monkeypatch.setattr(
        "mypeice.agents.investment.market_story.call_llm",
        lambda *args, **kwargs: "narrative",
    )
    wm = _wm_store()
    service = MarketStoryService(artifact_dir=tmp_path, wm_store=wm)

    service.generate(
        as_of="2026-06-03",
        scored_events=[
            {
                "title": "AVGO Q2 earnings beat EPS estimates and guidance improves",
                "event_type": "earnings_report",
                "direction": "bullish",
                "impact_score": 22,  # below 30 threshold — should still persist
                "affected_tickers": ["AVGO"],
            },
        ],
    )

    events = wm.get_events_for_tickers(["AVGO"], as_of="2026-06-03", days_back=0)
    assert len(events) == 1, (
        "earnings_report is requires_deep_analysis — must be persisted regardless of score"
    )
    assert events[0]["direction"] == "bullish"


def test_generate_still_skips_low_score_general_news(tmp_path, monkeypatch):
    """general_news with low score is still filtered — the fix is additive, not removing existing gate."""
    monkeypatch.setattr(
        "mypeice.agents.investment.market_story.call_llm",
        lambda *args, **kwargs: "narrative",
    )
    wm = _wm_store()
    service = MarketStoryService(artifact_dir=tmp_path, wm_store=wm)

    service.generate(
        as_of="2026-06-03",
        scored_events=[
            {
                "title": "Some minor rumour with no tickers",
                "event_type": "general_news",
                "direction": "neutral",
                "impact_score": 22,
                "affected_tickers": ["AAPL"],
            },
        ],
    )

    events = wm.get_events_for_tickers(["AAPL"], as_of="2026-06-03", days_back=0)
    assert len(events) == 0, "general_news with score < 30 should not be persisted"


def test_generate_metadata_includes_events_persisted(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "mypeice.agents.investment.market_story.call_llm",
        lambda *args, **kwargs: "narrative",
    )
    wm = _wm_store()
    service = MarketStoryService(artifact_dir=tmp_path, wm_store=wm)
    result = service.generate(
        as_of="2026-06-03",
        scored_events=[
            {
                "title": "CRDO sympathy trade",
                "event_type": "sympathy_move",
                "direction": "bullish",
                "impact_score": 60,
                "affected_tickers": ["CRDO"],
            }
        ],
    )
    assert "events_persisted" in result
    assert result["events_persisted"] == 1
