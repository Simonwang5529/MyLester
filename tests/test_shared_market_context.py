from __future__ import annotations

from mypeice.agents.investment.shared_market_context import (
    apply_reasoning_lens,
    build_shared_market_context,
    summarize_shared_events,
)


def test_shared_market_context_summarizes_common_event_facts() -> None:
    context = build_shared_market_context(
        as_of="2026-06-03",
        events=[
            {
                "title": "Marvell surges after Nvidia CEO endorsement",
                "source": "Reuters",
                "event_type": "authority_catalyst",
                "direction": "bullish",
                "affected_tickers": ["MRVL", "NVDA"],
                "theme": "ai_semiconductors",
            },
            {
                "title": "Biotech name jumps on trial data",
                "source": "PRNewswire",
                "event_type": "trial_data",
                "direction": "bullish",
                "affected_tickers": ["VKTX"],
                "theme": "biotech_pharma",
            },
        ],
    )

    payload = context.to_dict()
    assert payload["event_summary"]["ticker_counts"]["MRVL"] == 1
    assert payload["event_summary"]["theme_counts"]["ai_semiconductors"] == 1
    assert payload["event_summary"]["theme_counts"]["biotech_pharma"] == 1


def test_reasoning_lenses_share_facts_but_change_objective() -> None:
    context = build_shared_market_context(
        as_of="2026-06-03",
        emotion={
            "best_3_opportunities": [{"ticker": "MRVL", "emotion_score": 81.8}],
            "timed_out_tickers": ["AFRM"],
        },
    )

    story = apply_reasoning_lens(context, "market_story")
    emotion = apply_reasoning_lens(context, "emotion_hunter")
    dynamic = apply_reasoning_lens(context, "dynamic_sleeve")

    assert story["shared_context"]["emotion"]["best_3_opportunities"][0]["ticker"] == "MRVL"
    assert story["objective"] != emotion["objective"]
    assert dynamic["shared_context"] == emotion["shared_context"]
    assert "Do not provide buy/sell/position-sizing instructions." in story["hard_rules"]
    assert "Always rank the strongest candidates, but trade action may be stand_down." in emotion["hard_rules"]


def test_shared_context_marks_recent_concentrated_portfolio_as_cooldown() -> None:
    context = build_shared_market_context(
        as_of="2026-06-03",
        portfolio={
            "total_value": 24_000,
            "cash_available": 15_000,
            "positions": [
                {"ticker": "NVDA", "weight": 0.3167, "holding_days": 1},
                {"ticker": "QQQ", "weight": 0.2367, "holding_days": 1},
                {"ticker": "GOOGL", "weight": 0.2251, "holding_days": 1},
            ],
        },
    )

    state = context.to_dict()["portfolio"]["portfolio_state"]
    assert state["cooling_state"] == "cooldown"
    assert set(state["overweight_tickers"]) == {"NVDA", "QQQ", "GOOGL"}
    assert "large_cash_balance_should_not_override_risk_cooldown" in state["cooling_reasons"]


def test_summarize_shared_events_handles_empty_input() -> None:
    assert summarize_shared_events([])["event_count"] == 0


def test_shared_context_preserves_interpreted_event_source_fields() -> None:
    context = build_shared_market_context(
        as_of="2026-06-03",
        events=[
            {
                "id": "evt_1",
                "as_of": "2026-06-03",
                "event_type": "earnings_guidance",
                "affected_tickers": ["ALAB", "CRDO"],
                "direction": "bullish",
                "confidence": "medium",
                "time_horizon": "1_4_weeks",
                "money_type": "active_profit",
                "expected_mechanism": "AI networking demand read-through.",
                "source_title": "Company raises AI networking outlook",
                "source_url": "https://example.com/alab",
            }
        ],
    )

    payload = context.to_dict()
    event = payload["events"][0]
    assert event["title"] == "Company raises AI networking outlook"
    assert event["source_title"] == "Company raises AI networking outlook"
    assert event["source_url"] == "https://example.com/alab"
    assert event["published_at"] == "2026-06-03"
    assert event["expected_mechanism"] == "AI networking demand read-through."
    assert payload["event_summary"]["source_counts"] == {"interpreted_events": 1}
