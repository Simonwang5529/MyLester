from __future__ import annotations

from mypeice.agents.investment.event_detection import EventDetector


# ── Existing coverage ────────────────────────────────────────────────────────

def test_detects_earnings_guidance() -> None:
    event = EventDetector().detect(
        {
            "ticker": "AVGO",
            "title": "Broadcom Q2 results beat EPS estimates and guidance improves",
            "summary": "AI revenue was strong.",
        }
    )
    # "guidance" rule fires before "earnings_report" rule — both are present
    assert event["event_type"] == "earnings_guidance"
    assert event["direct_ticker"] == "AVGO"
    assert event["requires_deep_analysis"] is True
    assert event["time_sensitivity"] == "high"


def test_detects_analyst_rating() -> None:
    event = EventDetector().detect(
        {"ticker": "SMCI", "title": "Analyst upgrades SMCI to outperform"}
    )
    assert event["event_type"] == "analyst_rating"


def test_detects_shelf_offering() -> None:
    event = EventDetector().detect(
        {"ticker": "RKLB", "title": "Company files S-3 shelf offering"}
    )
    assert event["event_type"] == "shelf_offering"


def test_detects_macro_release() -> None:
    event = EventDetector().detect(
        {"title": "CPI comes in cooler than expected", "sector_theme": "macro_risk"}
    )
    assert event["event_type"] == "macro_release"
    assert event["theme"] == "macro_risk"


# ── Additional event-type coverage ──────────────────────────────────────────

def test_detects_earnings_report_no_guidance() -> None:
    event = EventDetector().detect(
        {"ticker": "NVDA", "title": "Nvidia Q3 earnings beat EPS expectations"}
    )
    assert event["event_type"] == "earnings_report"
    assert event["requires_deep_analysis"] is True
    assert event["time_sensitivity"] == "high"


def test_detects_insider_buy() -> None:
    event = EventDetector().detect(
        {"ticker": "AAPL", "title": "Insider purchase reported: Form 4 buy filed"}
    )
    assert event["event_type"] == "insider_buy"
    assert event["time_sensitivity"] == "medium"


def test_detects_insider_sell() -> None:
    event = EventDetector().detect(
        {"ticker": "TSLA", "title": "Insider sell recorded in latest Form 4 filing"}
    )
    assert event["event_type"] == "insider_sell"
    assert event["time_sensitivity"] == "medium"


def test_detects_fed_speech() -> None:
    event = EventDetector().detect(
        {"title": "Powell FOMC remarks signal pause in rate hikes"}
    )
    assert event["event_type"] == "fed_speech"
    assert event["time_sensitivity"] == "high"


def test_detects_price_reaction_anomaly() -> None:
    event = EventDetector().detect(
        {"ticker": "MSTR", "title": "MicroStrategy stock gaps up 12% on bitcoin rally"}
    )
    assert event["event_type"] == "price_reaction_anomaly"
    assert event["time_sensitivity"] == "high"


def test_detects_product_launch() -> None:
    event = EventDetector().detect(
        {"ticker": "NVDA", "title": "Nvidia unveils Blackwell Ultra new chip architecture"}
    )
    assert event["event_type"] == "product_launch"
    assert event["time_sensitivity"] == "low"


def test_detects_regulatory_action() -> None:
    event = EventDetector().detect(
        {"title": "US Department of Commerce tightens export controls on advanced AI chips"}
    )
    assert event["event_type"] == "regulatory_action"
    assert event["time_sensitivity"] == "medium"


def test_detects_general_news_fallback() -> None:
    event = EventDetector().detect(
        {"ticker": "XYZ", "title": "Company announces new CEO appointment"}
    )
    assert event["event_type"] == "general_news"
    assert event["requires_deep_analysis"] is False
    assert event["time_sensitivity"] == "low"


def test_detects_sec_filing() -> None:
    event = EventDetector().detect(
        {"ticker": "AAPL", "title": "Apple files 10-Q quarterly report with SEC"}
    )
    assert event["event_type"] == "sec_filing"


# ── Output structure ─────────────────────────────────────────────────────────

def test_detect_returns_all_required_fields() -> None:
    result = EventDetector().detect(
        {"ticker": "NVDA", "title": "Nvidia earnings beat"}
    )
    required = {
        "event_type", "canonical_event_type", "direct_ticker", "affected_tickers",
        "theme", "requires_deep_analysis", "time_sensitivity", "market_session",
        "direction", "confidence",
    }
    assert required <= result.keys()


def test_direct_ticker_falls_back_to_affected() -> None:
    # Classifier returns sorted tickers; just verify the fallback is non-empty
    # and comes from the affected set when no explicit ticker key is provided.
    event = EventDetector().detect(
        {
            "title": "AI chip demand surges",
            "affected_tickers": ["NVDA", "AMD"],
        }
    )
    assert event["direct_ticker"] in {"NVDA", "AMD"}


def test_theme_label_inferred_from_text() -> None:
    event = EventDetector().detect(
        {"title": "Semiconductor demand driven by AI GPU orders remains strong"}
    )
    assert event["theme"] == "AI Infrastructure"


def test_theme_label_macro_from_text() -> None:
    event = EventDetector().detect(
        {"title": "Fed hints at rate cut as inflation moderates"}
    )
    assert event["theme"] == "Macro"


def test_market_session_explicit_field() -> None:
    event = EventDetector().detect(
        {"ticker": "AVGO", "title": "Broadcom reports earnings", "market_session": "after_hours"}
    )
    assert event["market_session"] == "after_hours"


def test_market_session_pre_market_from_timestamp() -> None:
    event = EventDetector().detect(
        {
            "ticker": "AVGO",
            "title": "Broadcom reports earnings",
            "published_at": "2026-06-03T08:00:00+00:00",
        }
    )
    assert event["market_session"] == "pre_market"


def test_market_session_after_hours_from_timestamp() -> None:
    event = EventDetector().detect(
        {
            "ticker": "AVGO",
            "title": "Broadcom reports earnings",
            "published_at": "2026-06-03T21:00:00+00:00",
        }
    )
    assert event["market_session"] == "after_hours"


def test_market_session_unknown_when_no_timestamp() -> None:
    event = EventDetector().detect(
        {"ticker": "AVGO", "title": "Broadcom reports earnings"}
    )
    assert event["market_session"] == "unknown"
