from __future__ import annotations

from mypeice.agents.investment.event_analyzers import analyze_event, analyzer_for
from mypeice.agents.investment.event_analyzers.base import GenericEventAnalyzer


# ── EarningsAnalyzer ─────────────────────────────────────────────────────────

def test_earnings_analyzer_flags_crowded_sell_the_news() -> None:
    result = analyze_event(
        {
            "event_type": "earnings_report",
            "direct_ticker": "AVGO",
            "affected_tickers": ["AVGO"],
            "theme": "AI Infrastructure",
            "title": "Broadcom beats EPS, raises guidance, AI revenue strong, stock sells off after-hours",
            "direction": "bullish",
            "confidence": "high",
        },
        {"price_reaction": "after-hours selloff", "expectation_level": "extreme"},
    )

    assert result["fundamental_quality"] == "strong"
    assert result["expectation_level"] == "extreme"
    assert result["reaction_type"] == "beat_and_raise_selloff"
    assert result["source_trade_quality"] == "poor_chase_risk"
    assert result["decision_hint"] == "do_not_chase_source_watch_sympathy"
    assert "NVDA" in result["sympathy_watchlist"]
    assert result["should_persist"] is True


def test_earnings_analyzer_positive_reaction() -> None:
    result = analyze_event(
        {
            "event_type": "earnings_report",
            "direct_ticker": "NVDA",
            "affected_tickers": ["NVDA"],
            "title": "Nvidia beats EPS, stock surges after hours",
            "direction": "bullish",
        },
        {"price_reaction": "gap up", "expectation_level": "normal"},
    )
    assert result["reaction_type"] == "positive_reaction"
    assert result["source_trade_quality"] == "watch_for_confirmation"


def test_earnings_analyzer_weak_fundamentals() -> None:
    result = analyze_event(
        {
            "event_type": "earnings_guidance",
            "direct_ticker": "XYZ",
            "affected_tickers": ["XYZ"],
            "title": "XYZ misses EPS, cuts guidance, stock falls",
            "direction": "bearish",
        },
        {},
    )
    assert result["fundamental_quality"] == "weak"
    assert result["surprise_quality"] == "negative_surprise"


def test_earnings_analyzer_unknown_expectation_defaults_watch() -> None:
    result = analyze_event(
        {
            "event_type": "earnings_report",
            "direct_ticker": "ABC",
            "affected_tickers": ["ABC"],
            "title": "ABC beats EPS",
            "direction": "bullish",
        },
        {},
    )
    assert result["expectation_level"] == "unknown"
    assert result["source_trade_quality"] == "watch_not_chase"


def test_earnings_analyzer_confidence_floored() -> None:
    result = analyze_event(
        {
            "event_type": "earnings_report",
            "direct_ticker": "XYZ",
            "affected_tickers": ["XYZ"],
            "title": "XYZ quarterly results",
            "confidence": 0.1,
        },
        {},
    )
    assert result["confidence"] >= 0.62


# ── AnalystRatingAnalyzer ────────────────────────────────────────────────────

def test_analyst_rating_upgrade_confirmation_trade_quality() -> None:
    result = analyze_event(
        {
            "event_type": "analyst_rating",
            "direct_ticker": "SMCI",
            "affected_tickers": ["SMCI"],
            "direction": "bullish",
            "title": "Analyst upgrades SMCI to outperform",
        },
        {},
    )
    assert result["money_type"] == "institutional"
    assert result["time_horizon"] == "1-2w"
    assert result["trade_quality"] == "watch_for_confirmation"


def test_analyst_rating_downgrade_risk_watch() -> None:
    result = analyze_event(
        {
            "event_type": "analyst_rating",
            "direct_ticker": "NVDA",
            "affected_tickers": ["NVDA"],
            "direction": "bearish",
            "title": "Analyst downgrades NVDA",
        },
        {},
    )
    assert result["trade_quality"] == "risk_watch"


def test_price_target_change_uses_analyst_analyzer() -> None:
    result = analyze_event(
        {
            "event_type": "price_target_change",
            "direct_ticker": "ANET",
            "affected_tickers": ["ANET"],
            "direction": "bullish",
        },
        {},
    )
    assert result["time_horizon"] == "1-2w"
    assert len(result["invalidators"]) >= 2


# ── RegulatoryAnalyzer ───────────────────────────────────────────────────────

def test_regulatory_analyzer_generalizes_beyond_avgo() -> None:
    result = analyze_event(
        {
            "event_type": "regulatory_action",
            "direct_ticker": "",
            "affected_tickers": ["NVDA", "AMD", "TSM"],
            "title": "Export controls tighten for advanced AI chips",
            "direction": "bearish",
            "confidence": "medium",
        }
    )

    assert result["money_type"] == "institutional"
    assert result["time_horizon"] == "1-3m"
    assert result["trade_quality"] == "risk_watch"


# ── SecFilingAnalyzer ────────────────────────────────────────────────────────

def test_sec_filing_shelf_offering_raises_dilution_risk() -> None:
    result = analyze_event(
        {
            "event_type": "shelf_offering",
            "direct_ticker": "RKLB",
            "affected_tickers": ["RKLB"],
            "title": "Rocket Lab files S-3 shelf offering",
            "direction": "bearish",
        },
        {},
    )
    assert result["trade_quality"] == "risk_watch"
    assert result["time_horizon"] == "1-2w"
    assert "dilution" in result["market_interpretation"].lower()


def test_sec_filing_regular_not_dilution() -> None:
    result = analyze_event(
        {
            "event_type": "sec_filing",
            "direct_ticker": "AAPL",
            "affected_tickers": ["AAPL"],
            "title": "Apple files 10-K annual report",
            "direction": "neutral",
        },
        {},
    )
    assert result["trade_quality"] == "read_before_trade"
    assert result["time_horizon"] == "1-3m"


# ── MacroAnalyzer ────────────────────────────────────────────────────────────

def test_macro_analyzer_has_1_3m_time_horizon() -> None:
    result = analyze_event(
        {
            "event_type": "macro_release",
            "affected_tickers": [],
            "title": "CPI surprise: inflation hotter than expected",
            "direction": "bearish",
        },
        {},
    )
    assert result["time_horizon"] == "1-3m"
    assert result["trade_quality"] == "index_regime_watch"
    assert result["money_type"] == "institutional"


def test_fed_speech_uses_macro_analyzer() -> None:
    result = analyze_event(
        {
            "event_type": "fed_speech",
            "affected_tickers": [],
            "title": "Powell: rates will stay higher for longer",
            "direction": "bearish",
        },
        {},
    )
    assert result["time_horizon"] == "1-3m"


# ── InsiderAnalyzer ──────────────────────────────────────────────────────────

def test_insider_buy_constructive_watch() -> None:
    result = analyze_event(
        {
            "event_type": "insider_buy",
            "direct_ticker": "AAPL",
            "affected_tickers": ["AAPL"],
            "title": "CEO purchases 10,000 shares",
            "direction": "bullish",
        },
        {},
    )
    assert result["money_type"] == "smart_money"
    assert result["trade_quality"] == "constructive_watch"
    assert result["time_horizon"] == "1-3m"


def test_insider_sell_supply_risk() -> None:
    result = analyze_event(
        {
            "event_type": "insider_sell",
            "direct_ticker": "TSLA",
            "affected_tickers": ["TSLA"],
            "title": "Musk sells $2B in TSLA shares",
            "direction": "bearish",
        },
        {},
    )
    assert result["trade_quality"] == "supply_risk_watch"


# ── ProductLaunchAnalyzer ────────────────────────────────────────────────────

def test_product_launch_watch_for_adoption_evidence() -> None:
    result = analyze_event(
        {
            "event_type": "product_launch",
            "direct_ticker": "NVDA",
            "affected_tickers": ["NVDA"],
            "title": "Nvidia unveils Blackwell GPU",
            "direction": "bullish",
        },
        {},
    )
    assert result["trade_quality"] == "watch_for_adoption_evidence"
    assert result["time_horizon"] == "1-2w"


# ── SocialSentimentAnalyzer ──────────────────────────────────────────────────

def test_social_sentiment_high_volatility_watch() -> None:
    result = analyze_event(
        {
            "event_type": "social_sentiment_spike",
            "direct_ticker": "GME",
            "affected_tickers": ["GME"],
            "title": "WallStreetBets activity spikes on GME again",
            "direction": "bullish",
        },
        {},
    )
    assert result["trade_quality"] == "high_volatility_watch"
    assert result["money_type"] == "retail_or_fast_money"
    assert result["time_horizon"] == "intraday_to_1-2d"


def test_price_reaction_anomaly_uses_social_analyzer() -> None:
    result = analyze_event(
        {
            "event_type": "price_reaction_anomaly",
            "direct_ticker": "MSTR",
            "affected_tickers": ["MSTR"],
            "title": "MSTR gaps up 15% with no news",
            "direction": "bullish",
        },
        {},
    )
    assert result["time_horizon"] == "intraday_to_1-2d"


# ── GenericEventAnalyzer fallback ────────────────────────────────────────────

def test_generic_analyzer_used_for_unknown_type() -> None:
    result = analyze_event(
        {
            "event_type": "unknown_exotic_event",
            "affected_tickers": ["XYZ"],
            "direction": "neutral",
        },
        {},
    )
    assert result["event_type"] == "unknown_exotic_event"
    assert result["should_persist"] is True  # affected_tickers present


def test_generic_analyzer_no_affected_tickers_no_persist() -> None:
    result = analyze_event(
        {
            "event_type": "general_news",
            "affected_tickers": [],
            "direction": "neutral",
        },
        {},
    )
    assert result["should_persist"] is False


# ── Dispatcher ───────────────────────────────────────────────────────────────

def test_analyzer_dispatcher_returns_correct_types() -> None:
    from mypeice.agents.investment.event_analyzers.earnings import EarningsAnalyzer
    from mypeice.agents.investment.event_analyzers.macro import MacroAnalyzer
    from mypeice.agents.investment.event_analyzers.regulatory import RegulatoryAnalyzer

    assert isinstance(analyzer_for("earnings_report"), EarningsAnalyzer)
    assert isinstance(analyzer_for("earnings_guidance"), EarningsAnalyzer)
    assert isinstance(analyzer_for("macro_release"), MacroAnalyzer)
    assert isinstance(analyzer_for("fed_speech"), MacroAnalyzer)
    assert isinstance(analyzer_for("regulatory_action"), RegulatoryAnalyzer)
    assert isinstance(analyzer_for("nonexistent_type"), GenericEventAnalyzer)
