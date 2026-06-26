from __future__ import annotations

from mypeice.agents.investment.market_interpretation_engine import MarketInterpretationEngine


def test_interprets_ai_infrastructure_without_trade_advice() -> None:
    engine = MarketInterpretationEngine()

    result = engine.interpret_ticker(
        "AVGO",
        as_of="2026-06-03",
        events=[
            {
                "event_type": "earnings",
                "direction": "bullish",
                "source_title": "AVGO earnings show AI custom silicon and networking demand",
                "affected_tickers": ["AVGO"],
            },
            {
                "event_type": "general_news",
                "direction": "bullish",
                "source_title": "Hyperscaler data center capex rises",
                "affected_tickers": ["AVGO"],
            },
        ],
    )

    assert result["layer"] == "market_interpretation"
    assert result["objective"].startswith("Explain how the market")
    assert result["narrative"] == "AI Infrastructure"
    assert result["expectation"] == "high"
    assert result["risk"] in {"high", "extreme"}
    assert "options_expected_move" in result["missing_probes"]
    assert "trade" not in result


def test_source_event_ticker_uses_ai_infrastructure_narrative() -> None:
    engine = MarketInterpretationEngine()

    result = engine.interpret_ticker(
        "ORCL",
        as_of="2026-06-03",
        events=[
            {
                "event_type": "earnings",
                "direction": "bullish",
                "source_title": "Oracle cloud demand rises on AI data center bookings",
                "affected_tickers": ["ORCL"],
            }
        ],
    )

    assert result["narrative"] == "AI Infrastructure"


def test_detects_positive_fundamental_negative_price_reaction() -> None:
    engine = MarketInterpretationEngine()

    result = engine.interpret_ticker(
        "CRDO",
        as_of="2026-06-03",
        events=[
            {
                "event_type": "earnings",
                "direction": "bullish",
                "source_title": "CRDO beat and raised guidance",
                "affected_tickers": ["CRDO"],
            }
        ],
        price_reaction={"reaction_pct": -12},
    )

    assert result["surprise_profile"] == "positive_fundamental_negative_price_reaction"
    assert "market rejected" in result["market_view"]


def test_derives_price_reaction_from_event_raw_json() -> None:
    """interpret_ticker must derive price_reaction from event_analysis.reaction_type in raw_json.

    Without an explicit price_reaction argument, surprise_profile should be
    inferred from persisted event analysis rather than always returning 'not_measured'.
    """
    import json

    engine = MarketInterpretationEngine()

    result = engine.interpret_ticker(
        "AVGO",
        as_of="2026-06-03",
        events=[
            {
                "event_type": "earnings_report",
                "direction": "bullish",
                "source_title": "AVGO beats and raises — stock sells off after-hours",
                "affected_tickers": ["AVGO"],
                "raw_json": json.dumps({
                    "event_analysis": {
                        "reaction_type": "beat_and_raise_selloff",
                        "expectation_context": "expectation_level=extreme",
                        "fundamental_quality": "strong",
                    }
                }),
            }
        ],
        # price_reaction NOT passed — must be derived from raw_json
    )

    assert result["surprise_profile"] != "not_measured", (
        "surprise_profile must be derived from event_analysis.reaction_type, "
        f"not return 'not_measured' when raw_json contains reaction_type. Got: {result['surprise_profile']!r}"
    )
    assert result["expectation"] != "unknown", (
        "expectation must be derived from event_analysis.expectation_context, "
        f"got: {result['expectation']!r}"
    )


def test_derives_consensus_from_event_raw_json() -> None:
    """interpret_ticker must derive consensus expectation_level from event_analysis.expectation_context."""
    import json

    engine = MarketInterpretationEngine()

    result = engine.interpret_ticker(
        "NVDA",
        as_of="2026-06-03",
        events=[
            {
                "event_type": "earnings_report",
                "direction": "bullish",
                "affected_tickers": ["NVDA"],
                "raw_json": json.dumps({
                    "event_analysis": {
                        "expectation_context": "expectation_level=high",
                        "reaction_type": "positive_reaction",
                    }
                }),
            }
        ],
    )

    # With expectation_level=high from event, should not be "unknown"
    assert result["expectation"] in {"high", "unknown_high_risk", "elevated", "normal", "low"}, (
        f"expectation derived from raw_json should be a real level, got: {result['expectation']!r}"
    )
    assert result["expectation"] != "unknown", (
        "expectation must not be 'unknown' when event_analysis.expectation_context is present"
    )


def test_bulk_interpret_batches_world_model_reads() -> None:
    from unittest.mock import MagicMock

    store = MagicMock()
    store.get_events_for_tickers.return_value = []
    store.get_observations_for_tickers.return_value = {"NVDA": [], "AMD": []}
    engine = MarketInterpretationEngine(wm_store=store)

    result = engine.bulk_interpret(["NVDA", "AMD"], as_of="2026-06-03")

    store.get_events_for_tickers.assert_called_once_with(
        ["NVDA", "AMD"],
        as_of="2026-06-03",
        days_back=7,
    )
    store.get_observations_for_tickers.assert_called_once_with(
        ["NVDA", "AMD"],
        limit=20,
    )
    assert set(result) == {"NVDA", "AMD"}


def test_expected_move_and_flow_inputs_are_used() -> None:
    engine = MarketInterpretationEngine()

    result = engine.interpret_ticker(
        "AVGO",
        as_of="2026-06-03",
        events=[{"event_type": "earnings", "direction": "bullish", "affected_tickers": ["AVGO"]}],
        options={"expected_move_pct": 8.5},
        flow={"put_call_ratio": 0.5},
    )

    assert result["expected_move"] == "+/-8.5%"
    assert result["expected_move_pct"] == 8.5
    assert result["positioning"] == "bullish"
    assert "options_expected_move" not in result["missing_probes"]
