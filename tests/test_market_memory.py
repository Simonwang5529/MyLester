from __future__ import annotations

from mypeice.agents.investment.market_memory import MarketMemoryService
from mypeice.agents.investment.storage import InvestmentStore


def test_market_memory_saves_emotion_run_and_ticker_history(tmp_path) -> None:
    store = InvestmentStore(tmp_path / "memory.sqlite3")
    service = MarketMemoryService(store=store)

    saved = service.save_run(
        module="emotion_hunter",
        as_of="2026-06-03",
        payload={
            "as_of": "2026-06-03",
            "generated_at": "2026-06-03T14:00:00+00:00",
            "top_10_emotion_candidates": [
                {
                    "ticker": "MRVL",
                    "emotion_score": 81.8,
                    "trade_action": "watch_only",
                    "opportunity_stage": "Early",
                    "inputs": {"sector": "ai_semiconductors"},
                }
            ],
            "scan_completed_count": 12,
            "scan_requested_count": 20,
            "timed_out_tickers": ["AFRM"],
        },
    )

    assert saved["observations_saved"] == 1
    rows = service.ticker_history("MRVL", days=10)
    assert len(rows) == 1
    assert rows[0]["module"] == "emotion_hunter"
    assert rows[0]["score"] == 81.8
    assert rows[0]["action"] == "watch_only"
    assert rows[0]["stage"] == "Early"
    assert rows[0]["sector"] == "ai_semiconductors"

    runs = service.latest_runs(module="emotion_hunter")
    assert runs[0]["summary"]["top_tickers"] == ["MRVL"]
    assert runs[0]["summary"]["timed_out_tickers"] == ["AFRM"]


def test_market_memory_saves_market_story_events(tmp_path) -> None:
    store = InvestmentStore(tmp_path / "story-memory.sqlite3")
    service = MarketMemoryService(store=store)

    service.save_run(
        module="market_story",
        as_of="2026-06-03",
        payload={
            "as_of": "2026-06-03",
            "generated_at": "2026-06-03T15:00:00+00:00",
            "events": [
                {
                    "title": "Biotech stock jumps on FDA data",
                    "event_type": "trial_data",
                    "direction": "bullish",
                    "affected_tickers": ["VKTX"],
                    "impact_score": 70,
                }
            ],
        },
    )

    rows = service.ticker_history("VKTX", module="market_story")
    assert len(rows) == 1
    assert rows[0]["observation_type"] == "world_event"
    assert rows[0]["score"] == 70
