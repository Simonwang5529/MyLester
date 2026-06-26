"""Tests for TradingDeskService and TradePlanGenerator."""
from __future__ import annotations
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
import pytest
from mypeice.agents.investment.trading_desk import (
    TradingDeskService,
    _event_boost,
    _event_signal_label,
    _normalize_operator_feed,
    _position_to_intraday_candidate,
)


def test_event_boost_bullish_earnings():
    memory = {"stance": "use_recent_events"}
    events = [{"id": "evt1", "as_of": "2026-06-03", "affected_tickers": ["NVDA"],
               "event_type": "earnings", "direction": "bullish",
               "money_type": "institutional", "time_horizon": "1-2d"}]
    boost, ctx = _event_boost(memory, events)
    assert boost == 15.0
    assert ctx is not None
    assert ctx["event_id"] == "evt1"
    assert ctx["event_type"] == "earnings"
    assert ctx["direction"] == "bullish"


def test_event_boost_bearish_earnings():
    memory = {"stance": "use_recent_events"}
    events = [{"id": "evt1", "as_of": "2026-06-03", "affected_tickers": ["NVDA"],
               "event_type": "earnings", "direction": "bearish",
               "money_type": "institutional", "time_horizon": "1-2d"}]
    boost, ctx = _event_boost(memory, events)
    assert boost == -10.0
    assert ctx is not None


def test_event_boost_no_stance():
    memory = {"stance": "no_memory"}
    events = [{"id": "evt1", "as_of": "2026-06-03", "affected_tickers": ["NVDA"],
               "event_type": "earnings", "direction": "bullish"}]
    boost, ctx = _event_boost(memory, events)
    assert boost == 0.0
    assert ctx is None


def test_event_boost_irrelevant_event_type():
    memory = {"stance": "use_recent_events"}
    events = [{"id": "evt1", "as_of": "2026-06-03", "affected_tickers": ["NVDA"],
               "event_type": "general_news", "direction": "bullish"}]
    boost, ctx = _event_boost(memory, events)
    assert boost == 0.0
    assert ctx is None


def test_event_boost_rejects_unpersisted_event_context():
    memory = {"stance": "use_recent_events"}
    events = [{"event_type": "earnings", "direction": "bullish"}]
    boost, ctx = _event_boost(memory, events)
    assert boost == 0.0
    assert ctx is None


def test_event_signal_label_earnings_bullish():
    ctx = {"event_type": "earnings", "direction": "bullish"}
    assert _event_signal_label(ctx) == "EARNINGS_CATALYST"


def test_event_signal_label_earnings_bearish():
    ctx = {"event_type": "earnings", "direction": "bearish"}
    assert _event_signal_label(ctx) == "EARNINGS_RISK"


def test_event_signal_label_analyst_upgrade():
    ctx = {"event_type": "analyst_rating", "direction": "bullish"}
    assert _event_signal_label(ctx) == "ANALYST_UPGRADE"


def test_event_signal_label_analyst_downgrade():
    ctx = {"event_type": "analyst_rating", "direction": "bearish"}
    assert _event_signal_label(ctx) == "ANALYST_DOWNGRADE"


def test_event_signal_label_sympathy():
    ctx = {"event_type": "sympathy_move", "direction": "bullish"}
    assert _event_signal_label(ctx) == "SYMPATHY_MOVE"


def test_event_signal_label_none():
    assert _event_signal_label(None) is None


def test_event_signal_label_earnings_report_type():
    """Regression: stored event_type is earnings_report, not earnings."""
    ctx = {"event_type": "earnings_report", "direction": "bullish"}
    assert _event_signal_label(ctx) == "EARNINGS_CATALYST"


def test_event_signal_label_earnings_guidance_type():
    ctx = {"event_type": "earnings_guidance", "direction": "bearish"}
    assert _event_signal_label(ctx) == "EARNINGS_RISK"


def test_position_to_intraday_candidate_event_boost_applied():
    position = {
        "ticker": "AVGO",
        "intraday_score": 50.0,
        "intraday_confidence": 65.0,
        "intraday_action": "WATCH_TRIGGER",
        "pnl_pct": 2.0,
        "change_pct": 1.5,
        "volume_ratio": 1.8,
        "world_model_context": {
            "memory_signal": {"stance": "use_recent_events"},
            "recent_events": [
                {"id": "evt1", "as_of": "2026-06-03", "affected_tickers": ["AVGO"],
                 "event_type": "earnings", "direction": "bullish",
                 "money_type": "institutional", "time_horizon": "1-2d"}
            ],
        },
    }
    result = _position_to_intraday_candidate(position)
    assert result["score"] > 50.0, "Bullish earnings boost should raise score"
    assert result["event_context"] is not None
    assert result["event_signal"] == "EARNINGS_CATALYST"


def test_position_to_intraday_candidate_no_event_no_boost():
    position = {
        "ticker": "NVDA",
        "intraday_score": 50.0,
        "intraday_confidence": 60.0,
        "intraday_action": "WAIT",
        "pnl_pct": 1.0,
        "change_pct": 0.5,
        "volume_ratio": 1.1,
        "world_model_context": {},
    }
    result = _position_to_intraday_candidate(position)
    assert result["score"] == 50.0
    assert result["event_context"] is None
    assert result["event_signal"] is None


@pytest.fixture
def mock_portfolio_service() -> MagicMock:
    svc = MagicMock()
    svc.get_portfolio_summary.return_value = {
        "total_value": 45800.0,
        "total_pnl": 820.0,
        "total_pnl_pct": 1.83,
        "positions": [],
    }
    svc.get_portfolio.return_value = [
        {
            "ticker": "NVDA",
            "shares": 2.0,
            "avg_cost": 200.0,
            "current_price": 224.30,
            "unrealized_pnl_pct": 12.15,
            "unrealized_pnl": 243.0,
        }
    ]
    return svc


@pytest.fixture
def mock_broker_agent() -> MagicMock:
    agent = MagicMock()
    agent.get_balance.return_value = {"cash_available": 19101.0}
    agent.get_status.return_value = {"connected": True}
    return agent


@pytest.fixture
def desk(mock_portfolio_service: MagicMock, mock_broker_agent: MagicMock) -> TradingDeskService:
    return TradingDeskService(
        portfolio_service=mock_portfolio_service,
        broker_agent=mock_broker_agent,
    )


def test_get_portfolio_summary_keys(desk: TradingDeskService) -> None:
    result = desk.get_portfolio_summary()
    for key in ["portfolio_value", "pnl_today_pct", "cash", "regime", "risk_level"]:
        assert key in result, f"Missing key: {key}"


def test_get_portfolio_summary_values(desk: TradingDeskService) -> None:
    price_data = {"NVDA": {"price": 224.30, "change_pct": 1.8, "volume": 50_000_000,
                           "avg_volume": 45_000_000}}
    trend = {"available": False, "trend_label": "Unknown", "trend_signal": "unknown"}
    with patch.object(desk, "_fetch_price_data", return_value=price_data), \
         patch.object(desk, "_get_short_term_trend", return_value=trend):
        result = desk.get_portfolio_summary()
    assert result["portfolio_value"] == pytest.approx(448.6)
    assert result["cash"] == 19101.0


def test_get_live_positions_returns_ai_verdict(desk: TradingDeskService) -> None:
    price_data = {"NVDA": {"price": 224.30, "change_pct": 1.8, "volume": 50_000_000,
                           "avg_volume": 45_000_000}}
    trend = {
        "available": True,
        "trend_label": "1-2W Uptrend",
        "trend_signal": "uptrend_confirmed",
        "week_change_pct": 4.2,
        "two_week_change_pct": 7.8,
        "is_week_uptrend": True,
        "is_two_week_uptrend": True,
        "trend_reason": "Price is rising over both 5d and 10d windows.",
    }
    with patch.object(desk, "_fetch_price_data", return_value=price_data), \
         patch.object(desk, "_get_short_term_trend", return_value=trend):
        positions = desk.get_live_positions()
    assert len(positions) == 1
    pos = positions[0]
    assert pos["ticker"] == "NVDA"
    assert pos["ai_verdict"] in {"HOLD", "WATCH", "REVIEW", "TRIM", "HOLD_UPTREND", "HOLD_REVIEW"}
    assert pos["intraday_action"] in {"SCALP_LONG", "WATCH_TRIGGER", "WAIT"}
    assert pos["intraday_score"] > 0
    assert "intraday_confidence" in pos
    assert pos["pnl_pct"] == pytest.approx(12.15)
    assert pos["market_value"] == pytest.approx(448.6)
    assert pos["short_term_trend"]["is_week_uptrend"] is True
    assert pos["short_term_trend"]["is_two_week_uptrend"] is True


def test_get_live_positions_includes_world_model_context(desk: TradingDeskService) -> None:
    provider = MagicMock()
    provider.bulk_context.return_value = {
        "NVDA": {
            "memory_signal": {"stance": "use_recent_events"},
            "event_track_record": {"sample_size": 1},
        }
    }
    price_data = {"NVDA": {"price": 224.30, "change_pct": 1.8, "volume": 50_000_000,
                           "avg_volume": 45_000_000}}
    desk.set_world_model_context_provider(provider)
    with patch.object(desk, "_fetch_price_data", return_value=price_data):
        positions = desk.get_live_positions()

    provider.bulk_context.assert_called_once_with(["NVDA"])
    assert positions[0]["world_model_context"]["memory_signal"]["stance"] == "use_recent_events"


def test_ai_verdict_watch_on_big_drop(desk: TradingDeskService) -> None:
    price_data = {"NVDA": {"price": 200.0, "change_pct": -6.5, "volume": 90_000_000,
                           "avg_volume": 45_000_000}}
    with patch.object(desk, "_fetch_price_data", return_value=price_data):
        positions = desk.get_live_positions()
    assert positions[0]["ai_verdict"] in {"WATCH", "REVIEW"}
    assert positions[0]["intraday_action"] in {"CUT_RISK", "AVOID_LONG"}


def test_intraday_action_rejects_chasing_extended_move(desk: TradingDeskService) -> None:
    price_data = {"NVDA": {"price": 245.0, "change_pct": 9.5, "volume": 120_000_000,
                           "avg_volume": 45_000_000}}
    with patch.object(desk, "_fetch_price_data", return_value=price_data):
        positions = desk.get_live_positions()
    assert positions[0]["intraday_action"] == "DO_NOT_CHASE"


def test_intraday_action_requires_clean_predictable_setup(desk: TradingDeskService) -> None:
    price_data = {"NVDA": {"price": 207.0, "change_pct": 3.5, "volume": 90_000_000,
                           "avg_volume": 45_000_000}}
    with patch.object(desk, "_fetch_price_data", return_value=price_data):
        positions = desk.get_live_positions()
    assert positions[0]["intraday_action"] == "SCALP_LONG"
    assert positions[0]["intraday_confidence"] >= 70


def test_intraday_action_does_not_scalp_chaotic_volume(desk: TradingDeskService) -> None:
    price_data = {"NVDA": {"price": 207.0, "change_pct": 3.5, "volume": 210_000_000,
                           "avg_volume": 45_000_000}}
    with patch.object(desk, "_fetch_price_data", return_value=price_data):
        positions = desk.get_live_positions()
    assert positions[0]["intraday_action"] == "WATCH_TRIGGER"
    assert positions[0]["intraday_confidence"] < 70


def test_intraday_action_marks_losing_position_bounce_as_repair(desk: TradingDeskService) -> None:
    price_data = {"NVDA": {"price": 180.0, "change_pct": 12.0, "volume": 120_000_000,
                           "avg_volume": 45_000_000}}
    with patch.object(desk, "_fetch_price_data", return_value=price_data):
        positions = desk.get_live_positions()
    assert positions[0]["intraday_action"] == "RELIEF_BOUNCE"
    assert "Do not add" in positions[0]["intraday_plan"]


def test_compute_alerts_price_spike(desk: TradingDeskService) -> None:
    price_data = {"NVDA": {"price": 240.0, "change_pct": 7.3, "volume": 50_000_000,
                           "avg_volume": 45_000_000}}
    with patch.object(desk, "_fetch_price_data", return_value=price_data):
        alerts = desk.compute_alerts(["NVDA"])
    assert any(a["ticker"] == "NVDA" and a["type"] == "price" for a in alerts)


def test_compute_alerts_volume_spike(desk: TradingDeskService) -> None:
    price_data = {"NVDA": {"price": 225.0, "change_pct": 0.5, "volume": 150_000_000,
                           "avg_volume": 45_000_000}}
    with patch.object(desk, "_fetch_price_data", return_value=price_data):
        alerts = desk.compute_alerts(["NVDA"])
    assert any(a["ticker"] == "NVDA" and a["type"] == "volume" for a in alerts)


def test_no_alert_on_normal_conditions(desk: TradingDeskService) -> None:
    price_data = {"NVDA": {"price": 225.0, "change_pct": 0.5, "volume": 46_000_000,
                           "avg_volume": 45_000_000}}
    with patch.object(desk, "_fetch_price_data", return_value=price_data):
        alerts = desk.compute_alerts(["NVDA"])
    assert alerts == []


def test_position_intraday_radar_uses_current_holdings(desk: TradingDeskService) -> None:
    price_data = {"NVDA": {"price": 207.0, "change_pct": 3.5, "volume": 90_000_000,
                           "avg_volume": 45_000_000}}
    with patch.object(desk, "_fetch_price_data", return_value=price_data), \
         patch.object(desk, "_get_short_term_trend", return_value={"available": False}):
        radar = desk.get_position_intraday_radar()
    assert len(radar) == 1
    candidate = radar[0]
    assert candidate["ticker"] == "NVDA"
    assert candidate["intraday_setup"] == "Scalp ready"
    assert candidate["prediction_confidence"] >= 70
    assert candidate["entry_trigger"]
    assert candidate["invalidation"]
    assert candidate["profit_plan"]


def test_position_intraday_radar_marks_losing_bounce_as_repair(desk: TradingDeskService) -> None:
    price_data = {"NVDA": {"price": 180.0, "change_pct": 12.0, "volume": 120_000_000,
                           "avg_volume": 45_000_000}}
    with patch.object(desk, "_fetch_price_data", return_value=price_data), \
         patch.object(desk, "_get_short_term_trend", return_value={"available": False}):
        radar = desk.get_position_intraday_radar()
    assert radar[0]["intraday_setup"] == "Relief bounce"
    assert radar[0]["size_bias"] == "defensive / no add"


def test_long_term_holding_marks_uptrend_when_last_two_weeks_are_rising(
    desk: TradingDeskService,
    mock_portfolio_service: MagicMock,
) -> None:
    mock_portfolio_service.get_portfolio.return_value = [
        {
            "ticker": "QQQ",
            "shares": 5.0,
            "avg_cost": 400.0,
            "current_price": 430.0,
            "unrealized_pnl_pct": 7.5,
            "unrealized_pnl": 150.0,
            "holding_days": 420,
        }
    ]
    price_data = {"QQQ": {"price": 430.0, "change_pct": 0.6, "volume": 38_000_000, "avg_volume": 32_000_000}}
    trend = {
        "available": True,
        "trend_label": "1-2W Uptrend",
        "trend_signal": "uptrend_confirmed",
        "week_change_pct": 2.4,
        "two_week_change_pct": 4.9,
        "is_week_uptrend": True,
        "is_two_week_uptrend": True,
        "trend_reason": "Price is rising over both 5d and 10d windows.",
    }
    with patch.object(desk, "_fetch_price_data", return_value=price_data), \
         patch.object(desk, "_get_short_term_trend", return_value=trend):
        positions = desk.get_live_positions()
    assert positions[0]["holding_horizon"] == "long_term"
    assert positions[0]["ai_verdict"] == "HOLD_UPTREND"
    assert positions[0]["short_term_trend"]["trend_signal"] == "uptrend_confirmed"


def test_long_term_holding_marks_review_when_last_two_weeks_are_falling(
    desk: TradingDeskService,
    mock_portfolio_service: MagicMock,
) -> None:
    mock_portfolio_service.get_portfolio.return_value = [
        {
            "ticker": "QQQ",
            "shares": 5.0,
            "avg_cost": 400.0,
            "current_price": 392.0,
            "unrealized_pnl_pct": -2.0,
            "unrealized_pnl": -40.0,
            "holding_days": 420,
        }
    ]
    price_data = {"QQQ": {"price": 392.0, "change_pct": -0.8, "volume": 38_000_000, "avg_volume": 32_000_000}}
    trend = {
        "available": True,
        "trend_label": "1-2W Downtrend",
        "trend_signal": "downtrend",
        "week_change_pct": -3.1,
        "two_week_change_pct": -5.7,
        "is_week_uptrend": False,
        "is_two_week_uptrend": False,
        "trend_reason": "Price is falling over both 5d and 10d windows.",
    }
    with patch.object(desk, "_fetch_price_data", return_value=price_data), \
         patch.object(desk, "_get_short_term_trend", return_value=trend):
        positions = desk.get_live_positions()
    assert positions[0]["holding_horizon"] == "long_term"
    assert positions[0]["ai_verdict"] == "HOLD_REVIEW"


def test_ai_feed_fallback_is_operator_focused(desk: TradingDeskService, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    position = {
        "ticker": "NVDA",
        "intraday_action": "WATCH_TRIGGER",
        "intraday_reason": "Tape is improving, but it still needs breakout confirmation.",
        "intraday_confidence": 52,
        "change_pct": 1.8,
    }
    candidate = {
        "ticker": "CRDO",
        "prediction_confidence": 82,
        "intraday_score": 70,
        "intraday_setup": "Scalp ready",
        "confidence_label": "High confidence",
        "detection_notes": "clean trend, volume, and liquidity",
    }
    feed = desk.get_ai_feed([position], [candidate])
    assert feed
    assert {"type", "ticker", "decision", "trigger", "invalidation", "profit_plan"} <= set(feed[0])
    assert any(item["type"] == "intraday" and item["ticker"] == "CRDO" for item in feed)


def test_operator_feed_rewrites_stale_model_timestamps() -> None:
    generated_at = datetime(2026, 6, 4, 22, 2, tzinfo=timezone.utc)
    feed = _normalize_operator_feed(
        [
            {
                "type": "position",
                "time": "2024-06-12T10:30:00Z",
                "ticker": "AMZN",
                "decision": "WAIT",
            }
        ],
        generated_at=generated_at,
    )

    assert feed[0]["time"] == "2026-06-04T22:02:00Z"
    assert feed[0]["generated_at"] == "2026-06-04T22:02:00Z"
    assert feed[0]["original_time"] == "2024-06-12T10:30:00Z"
    assert feed[0]["session_mode"] == "after_hours"
    assert feed[0]["session_verdict"] == "defer_to_next_open"
    assert feed[0]["next_execution_window"] == "regular_intraday"
    assert feed[0]["time_window"] == "Next regular session after open confirmation"


# ── TradePlanGenerator ────────────────────────────────────────────────────────

from mypeice.agents.investment.trade_plan import TradePlanGenerator


def test_trade_plan_entry_below_current() -> None:
    gen = TradePlanGenerator()
    plan = gen.generate("ASTS", current_price=38.20, week52_high=45.0)
    assert plan["entry_zone_low"] < 38.20
    assert plan["entry_zone_high"] <= 38.20


def test_trade_plan_stop_loss_below_entry() -> None:
    gen = TradePlanGenerator()
    plan = gen.generate("ASTS", current_price=38.20, week52_high=45.0)
    assert plan["stop_loss"] < plan["entry_zone_low"]


def test_trade_plan_target_above_current() -> None:
    gen = TradePlanGenerator()
    plan = gen.generate("ASTS", current_price=38.20, week52_high=45.0)
    assert plan["target"] > 38.20


def test_trade_plan_add_zone_above_52w_high() -> None:
    gen = TradePlanGenerator()
    plan = gen.generate("ASTS", current_price=38.20, week52_high=45.0)
    assert plan["add_zone"] > 45.0


def test_trade_plan_required_keys() -> None:
    gen = TradePlanGenerator()
    plan = gen.generate("ASTS", current_price=38.20, week52_high=45.0)
    for key in ["ticker", "current_price", "entry_zone_low", "entry_zone_high",
                "add_zone", "stop_loss", "target", "risk_reward"]:
        assert key in plan, f"Missing key: {key}"


def test_intraday_trade_plan_is_same_day_with_tight_stop() -> None:
    gen = TradePlanGenerator()
    plan = gen.generate_intraday(
        "ASTS",
        current_price=38.20,
        change_pct=3.0,
        volume_ratio=2.0,
        day_high=39.0,
        day_low=37.0,
    )
    assert plan["trade_style"] == "intraday"
    assert plan["no_overnight"] is True
    assert plan["time_stop_minutes"] == 45
    assert plan["stop_loss"] < plan["entry_zone_low"]
    assert plan["target_1"] > 38.20


def test_intraday_trade_plan_rejects_chase() -> None:
    gen = TradePlanGenerator()
    plan = gen.generate_intraday("HOT", current_price=20.0, change_pct=9.0, volume_ratio=3.0)
    assert plan["action"] == "DO_NOT_CHASE"
