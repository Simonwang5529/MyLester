from __future__ import annotations

import json

from mypeice.agents.investment.event_reasoner import EventReasoner


_FULL_PAYLOAD = {
    "raw_observations": [{"title": "AVGO earnings"}],
    "detected_event": {"event_type": "earnings_report", "affected_tickers": ["AVGO"]},
    "analyzer_output": {
        "market_interpretation": "Strong print, but crowded expectation risk remains.",
        "expectation_context": "expectation_level=extreme",
        "confidence": 0.72,
        "should_persist": True,
    },
    "market_data": {"reaction": "selloff"},
    "portfolio_context": {"positions": []},
    "world_model_memory": {"recent_events": []},
}


# ── Fallback path (no LLM) ───────────────────────────────────────────────────

def test_event_reasoner_fallback_lists_missing_data_and_persist_flag() -> None:
    result = EventReasoner().reason(
        {
            "detected_event": {"event_type": "earnings_report", "affected_tickers": ["AVGO"]},
            "analyzer_output": {
                "market_interpretation": "Strong print, but crowded expectation risk remains.",
                "confidence": 0.72,
                "should_persist": True,
            },
        }
    )

    assert "crowded expectation" in result["interpretation"]
    assert "raw_observations" in result["missing_data"]
    assert "market_data" in result["missing_data"]
    assert result["should_persist"] is True
    assert 0 <= result["confidence"] <= 1


def test_no_missing_data_when_all_fields_present() -> None:
    result = EventReasoner().reason(_FULL_PAYLOAD)
    # expectation_context is present → should not be in missing_data
    assert "raw_observations" not in result["missing_data"]
    assert "market_data" not in result["missing_data"]
    assert "expectation_context" not in result["missing_data"]


def test_confidence_penalized_by_missing_fields() -> None:
    full = EventReasoner().reason(_FULL_PAYLOAD)
    sparse = EventReasoner().reason(
        {
            "detected_event": {"event_type": "earnings_report", "affected_tickers": ["AVGO"]},
            "analyzer_output": {"confidence": 0.72},
        }
    )
    assert full["confidence"] > sparse["confidence"]


def test_should_persist_true_when_affected_tickers_present() -> None:
    result = EventReasoner().reason(
        {
            "detected_event": {"event_type": "macro_release", "affected_tickers": ["SPY", "QQQ"]},
            "analyzer_output": {},
        }
    )
    assert result["should_persist"] is True


def test_should_persist_false_when_no_tickers_and_no_flag() -> None:
    result = EventReasoner().reason(
        {
            "detected_event": {"event_type": "general_news", "affected_tickers": []},
            "analyzer_output": {"should_persist": False},
        }
    )
    assert result["should_persist"] is False


# ── LLM path ─────────────────────────────────────────────────────────────────

def test_event_reasoner_removes_order_language_from_llm_output() -> None:
    def fake_llm(_messages):
        return json.dumps(
            {
                "interpretation": "Buy AVGO now with a market order.",
                "reasoning_steps": ["Buy the stock", "Expectation was crowded"],
                "assumptions": [],
                "missing_data": [],
                "confidence": 0.9,
                "should_persist": True,
            }
        )

    result = EventReasoner(llm_call=fake_llm).reason(
        {
            "raw_observations": [{"title": "AVGO earnings"}],
            "detected_event": {"event_type": "earnings_report", "affected_tickers": ["AVGO"]},
            "analyzer_output": {"market_interpretation": "No order language here.", "confidence": 0.7},
            "market_data": {"reaction": "selloff"},
            "portfolio_context": {"positions": []},
            "world_model_memory": {"recent_events": []},
        }
    )

    assert "Buy AVGO" not in result["interpretation"]
    assert all("Buy" not in step for step in result["reasoning_steps"])


def test_order_language_sell_detected() -> None:
    def fake_llm(_messages):
        return json.dumps(
            {
                "interpretation": "Sell NVDA into strength.",
                "reasoning_steps": ["Sell the position"],
                "assumptions": [],
                "missing_data": [],
                "confidence": 0.8,
                "should_persist": True,
            }
        )

    result = EventReasoner(llm_call=fake_llm).reason(_FULL_PAYLOAD)
    assert "Sell NVDA" not in result["interpretation"]


def test_order_language_short_detected() -> None:
    def fake_llm(_messages):
        return json.dumps(
            {
                "interpretation": "Short the position before close.",
                "reasoning_steps": ["Short NVDA"],
                "assumptions": [],
                "missing_data": [],
                "confidence": 0.8,
                "should_persist": True,
            }
        )

    result = EventReasoner(llm_call=fake_llm).reason(_FULL_PAYLOAD)
    assert "Short the position" not in result["interpretation"]


def test_order_language_trailing_punctuation_detected() -> None:
    """Regression: 'sell.' (no trailing space) must still be caught."""
    def fake_llm(_messages):
        return json.dumps(
            {
                "interpretation": "You should sell.",
                "reasoning_steps": ["Consider to sell."],
                "assumptions": [],
                "missing_data": [],
                "confidence": 0.8,
                "should_persist": True,
            }
        )

    result = EventReasoner(llm_call=fake_llm).reason(_FULL_PAYLOAD)
    # sell. is now caught by regex word boundary — interpretation replaced by fallback
    assert "You should sell." not in result["interpretation"]


def test_llm_invalid_json_falls_back_gracefully() -> None:
    def fake_llm(_messages):
        return "this is not json at all {{{{"

    result = EventReasoner(llm_call=fake_llm).reason(_FULL_PAYLOAD)
    assert result["interpretation"]
    assert isinstance(result["reasoning_steps"], list)
    assert isinstance(result["missing_data"], list)
    assert 0 <= result["confidence"] <= 1


def test_llm_exception_falls_back_gracefully() -> None:
    def fake_llm(_messages):
        raise RuntimeError("LLM unavailable")

    result = EventReasoner(llm_call=fake_llm).reason(_FULL_PAYLOAD)
    assert result["interpretation"]
    assert result["should_persist"] is True


def test_llm_missing_fields_merged_from_fallback() -> None:
    def fake_llm(_messages):
        return json.dumps(
            {
                "interpretation": "Earnings print showed strong AI demand.",
                "reasoning_steps": [],
                # missing: assumptions, missing_data, confidence, should_persist
            }
        )

    result = EventReasoner(llm_call=fake_llm).reason(_FULL_PAYLOAD)
    assert result["interpretation"] == "Earnings print showed strong AI demand."
    assert isinstance(result["assumptions"], list)
    assert isinstance(result["missing_data"], list)
    assert 0 <= result["confidence"] <= 1
