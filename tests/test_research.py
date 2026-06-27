from __future__ import annotations

import json

from mypeice.agents.investment.earnings_analysis import (
    analyze_earnings_material,
    analyze_earnings_signal,
    extract_earnings_metrics,
    synthesize_earnings_take_with_llm,
)
from mypeice.agents.investment.research import ResearchService


def test_analyze_earnings_signal_detects_constructive_setup() -> None:
    items = [
        {
            "title": "NVDA beats estimates and raises guidance on strong AI demand",
            "summary": "Revenue beat expectations and management raised guidance with margin expansion.",
        },
        {
            "title": "Nvidia earnings call highlights data center demand",
            "summary": "Management cited strong demand and improved operating margin.",
        },
    ]

    result = analyze_earnings_signal(items, price_targets={"targetMeanPrice": 150.0})

    assert result["net_assessment"] == "constructive"
    assert result["coverage_level"] == "moderate"
    assert result["positives"]
    assert "guidance" in result["market_lens"].lower() or result["watch_items"]


def test_analyze_earnings_signal_detects_concerning_setup() -> None:
    items = [
        {
            "title": "Software company misses revenue and cuts guidance",
            "summary": "Management pointed to slowing demand and margin pressure after the quarter.",
        }
    ]

    result = analyze_earnings_signal(items)

    assert result["net_assessment"] == "concerning"
    assert result["negatives"]


def test_extract_earnings_metrics_from_release_text() -> None:
    metrics = extract_earnings_metrics(
        "Revenue was $22.1 billion. Adjusted EPS was $1.58. "
        "Revenue guidance was $23.0 billion. Gross margin was 68%."
    )

    assert metrics["revenue"] == 22_100_000_000
    assert metrics["eps"] == 1.58
    assert metrics["guidance_revenue"] == 23_000_000_000
    assert metrics["gross_margin_pct"] == 68


def test_analyze_earnings_material_compares_consensus() -> None:
    result = analyze_earnings_material(
        ticker="AVGO",
        text=(
            "Earnings results: revenue was $22.1 billion, adjusted EPS was $1.58, "
            "raises guidance on strong AI demand and margin expansion."
        ),
        consensus={"revenue": 22_000_000_000, "eps": 1.50},
    )

    assert result["expectation_delta"]["assessment"] == "above_expectation"
    assert result["expectation_delta"]["comparisons"]["eps"]["verdict"] == "beat"


def test_build_research_brief_includes_earnings_take() -> None:
    service = ResearchService()
    service.search_stock_news = lambda ticker, days=14, max_items=12: [  # type: ignore[method-assign]
        {
            "title": "AVGO beats estimates and raises guidance",
            "summary": "Broadcom cited AI demand and margin improvement.",
            "sentiment": "bullish",
        }
    ]
    service.search_analyst_recommendations = lambda ticker, max_items=10: {  # type: ignore[method-assign]
        "ticker": ticker.upper(),
        "price_targets": {"targetMeanPrice": 210.0},
        "evidence": [],
    }

    brief = service.build_research_brief("AVGO")

    assert "earnings_take" in brief
    assert brief["earnings_take"]["net_assessment"] == "constructive"
    assert "Earnings view is constructive" in brief["summary"]


def test_build_earnings_intelligence_fetches_materials_and_synthesizes(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    service = ResearchService()
    service.search_earnings_materials = lambda ticker, days=21, max_items=12: [  # type: ignore[method-assign]
        {
            "title": "AVGO earnings beat estimates and raises guidance",
            "summary": "Broadcom cited strong AI demand and margin expansion.",
            "sentiment": "bullish",
        }
    ]
    service.search_analyst_recommendations = lambda ticker, max_items=10: {  # type: ignore[method-assign]
        "ticker": ticker.upper(),
        "price_targets": {"targetMeanPrice": 210.0},
        "evidence": [],
    }

    intel = service.build_earnings_intelligence("AVGO")

    assert intel["ticker"] == "AVGO"
    assert intel["earnings_take"]["net_assessment"] == "constructive"
    assert intel["earnings_take"]["decision_bias"] == "hold"
    assert intel["earnings_take"]["llm_provider"] == "fallback"


def test_synthesize_earnings_take_fallback_has_decision_bias(monkeypatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    result = synthesize_earnings_take_with_llm(
        ticker="AVGO",
        base_take={
            "coverage_level": "moderate",
            "net_assessment": "concerning",
            "market_lens": "Weak guidance matters.",
            "expectation_delta": {"assessment": "below_expectation"},
        },
        evidence=[],
    )

    assert result["decision_bias"] == "trim"
    assert result["llm_provider"] == "fallback"


def test_synthesize_earnings_take_payload_uses_earnings_reader_lens(monkeypatch) -> None:
    captured: dict[str, str] = {}

    def fake_call(system: str, user: str, max_tokens: int = 512) -> str:
        captured["user"] = user
        return json.dumps(
            {
                "net_assessment": "constructive",
                "market_lens": "Guidance quality is improving.",
                "decision_bias": "hold",
                "confidence": "medium",
                "positives": ["Raised guidance"],
                "negatives": [],
                "watch_items": [],
                "llm_reasoning": "Evidence supports monitoring, not chasing.",
            }
        )

    monkeypatch.setattr("mypeice.agents.investment.earnings_analysis._call", fake_call)
    monkeypatch.setattr("mypeice.agents.investment.earnings_analysis._llm_provider", lambda: "test")

    result = synthesize_earnings_take_with_llm(
        ticker="AVGO",
        base_take={
            "coverage_level": "moderate",
            "net_assessment": "mixed",
            "market_lens": "Base read.",
        },
        evidence=[{"title": "AVGO raises guidance after earnings", "summary": "AI demand was strong."}],
    )

    assert result["llm_provider"] == "test"
    assert '"lens": "earnings_reader"' in captured["user"]
