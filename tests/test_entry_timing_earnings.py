"""Tests for post-earnings breakout detection and entry_status mapping."""
from __future__ import annotations

import pytest

from mypeice.agents.investment.entry_timing import (
    EntryTimingService,
    _entry_zone,
    _entry_status_from_action,
    _post_earnings_breakout,
    _same_day_entry_plan,
)


def _make_earnings(ticker: str, days_until: int) -> dict:
    return {"ticker": ticker, "days_until": days_until, "next_earnings": "2026-06-05"}


def _make_price_row(
    open_: float,
    high: float,
    low: float,
    close: float,
    volume: float,
) -> dict:
    return {"open": open_, "high": high, "low": low, "close": close, "volume": volume}


class TestPostEarningsBreakout:
    TICKER = "AAPL"

    def _earnings(self, days_until: int = -1) -> list[dict]:
        return [_make_earnings(self.TICKER, days_until)]

    def test_post_earnings_breakout_true(self):
        # Build 20 baseline rows at vol=1_000_000, then today at vol=3_000_000
        # avg_vol over last 20 rows will include today → ~1_095_238 (19*1M + 3M)/20
        # volume_ratio = 3_000_000 / avg ≈ 2.74 ≥ 1.5 ✓
        # Use a separate prev row for gap calc; include 20 history rows + prev + today
        base_rows = [_make_price_row(99, 101, 98, 100, 1_000_000) for _ in range(20)]
        prev = _make_price_row(99, 101, 98, 100, 1_000_000)
        today = _make_price_row(101, 112, 100, 110, 3_000_000)
        # upper_quartile = 100 + 0.75*(112-100) = 109; close=110 >= 109 ✓
        # gap = 110/100 - 1 = 10% ≥ 3% ✓
        price_rows = base_rows + [prev, today]
        result = _post_earnings_breakout(self.TICKER, self._earnings(-1), price_rows)
        assert result["breakout"] is True
        assert result["gap_pct"] == pytest.approx(0.10, abs=0.01)
        assert result["strong_close"] is True
        assert result["days_since_earnings"] == 1

    def test_post_earnings_breakout_false_small_gap(self):
        # gap = 1% < 3%
        prev = _make_price_row(99, 101, 98, 100, 1_000_000)
        today = _make_price_row(100, 104, 100, 101, 2_000_000)
        result = _post_earnings_breakout(self.TICKER, self._earnings(-1), [prev, today])
        assert result["breakout"] is False
        assert "gap" in result["reason"]

    def test_post_earnings_breakout_false_weak_close(self):
        # gap=4% but close < upper_quartile
        prev = _make_price_row(99, 101, 98, 100, 1_000_000)
        # upper_quartile = 103 + 0.75*(110-103) = 108.25; close=104 < 108.25
        today = _make_price_row(101, 110, 103, 104, 2_500_000)
        result = _post_earnings_breakout(self.TICKER, self._earnings(-1), [prev, today])
        assert result["breakout"] is False
        assert result["strong_close"] is False

    def test_post_earnings_breakout_insufficient_data(self):
        result = _post_earnings_breakout(self.TICKER, self._earnings(-1), [])
        assert result["breakout"] is False
        assert result["reason"] == "insufficient price data"

    def test_post_earnings_breakout_no_recent_earnings(self):
        # days_until = -5 → days_since=5, not in [0,1,2]
        prev = _make_price_row(99, 101, 98, 100, 1_000_000)
        today = _make_price_row(101, 108, 100, 107, 2_700_000)
        result = _post_earnings_breakout(self.TICKER, self._earnings(-5), [prev, today])
        assert result["breakout"] is False
        assert "no recent earnings" in result["reason"]


class TestEntryStatusFromAction:
    def test_avoid_more_is_watch_only(self):
        assert _entry_status_from_action("avoid_more", {}) == "watch_only"

    def test_wait_earnings_is_watch_only(self):
        assert _entry_status_from_action("wait_earnings", {}) == "watch_only"

    def test_accumulate_is_buy_now(self):
        assert _entry_status_from_action("accumulate", {}) == "buy_now"

    def test_wait_pullback_is_buy_pullback(self):
        assert _entry_status_from_action("wait_pullback", {}) == "buy_pullback"

    def test_hold_is_hold_existing(self):
        assert _entry_status_from_action("hold", {}) == "hold_existing"

    def test_unknown_action_is_watch_only(self):
        assert _entry_status_from_action("start_small", {}) == "watch_only"


class TestEarningsRiskEtfBypass:
    def test_etf_skip_flag_returns_none_level(self):
        from mypeice.agents.investment.entry_timing import _earnings_risk
        earnings = [{"ticker": "QQQ", "days_until": None, "skip_earnings": True, "asset_type": "etf"}]
        result = _earnings_risk("QQQ", earnings)
        assert result["level"] == "none"
        assert result.get("skip_earnings") is True

    def test_etf_by_asset_type_returns_none_level(self):
        from mypeice.agents.investment.entry_timing import _earnings_risk
        earnings = [{"ticker": "VTI", "days_until": None, "asset_type": "etf"}]
        result = _earnings_risk("VTI", earnings)
        assert result["level"] == "none"

    def test_known_etf_ticker_returns_none_level_even_without_event(self):
        from mypeice.agents.investment.entry_timing import _earnings_risk
        # QQQ is in _KNOWN_ETF_TICKERS — should short-circuit even with empty earnings list
        result = _earnings_risk("QQQ", [])
        assert result["level"] == "none"

    def test_normal_stock_no_event_still_unknown(self):
        from mypeice.agents.investment.entry_timing import _earnings_risk
        result = _earnings_risk("SMLL", [])
        assert result["level"] in ("unknown", "low")


class TestSummarizeRecommendations:
    def test_zero_planned_amount_excluded_from_summary(self):
        from mypeice.agents.investment.entry_timing import _summarize_recommendations
        recs = [
            {"ticker": "AMD", "action": "accumulate", "planned_amount": 0.0, "entry_blocked": False},
            {"ticker": "IBM", "action": "start_small", "planned_amount": 0.0, "entry_blocked": False},
        ]
        result = _summarize_recommendations(recs)
        assert "AMD" not in result
        assert "IBM" not in result

    def test_nonzero_planned_amount_included(self):
        from mypeice.agents.investment.entry_timing import _summarize_recommendations
        recs = [
            {"ticker": "NVDA", "action": "accumulate", "planned_amount": 500.0, "entry_blocked": False},
            {"ticker": "AMD", "action": "accumulate", "planned_amount": 0.0, "entry_blocked": False},
        ]
        result = _summarize_recommendations(recs)
        assert "NVDA" in result
        assert "AMD" not in result

    def test_all_zero_falls_through_to_no_signal(self):
        from mypeice.agents.investment.entry_timing import _summarize_recommendations
        recs = [
            {"ticker": "MU", "action": "accumulate", "planned_amount": 0.0, "entry_blocked": False},
        ]
        result = _summarize_recommendations(recs)
        assert "No fresh buy timing signal" in result or "Wait" in result

    def test_entry_blocked_tickers_excluded(self):
        from mypeice.agents.investment.entry_timing import _summarize_recommendations
        recs = [
            {"ticker": "TSLA", "action": "accumulate", "planned_amount": 1000.0, "entry_blocked": True},
            {"ticker": "NVDA", "action": "accumulate", "planned_amount": 500.0, "entry_blocked": False},
        ]
        result = _summarize_recommendations(recs)
        assert "NVDA" in result
        assert "TSLA" not in result


class TestRiskFlagOverride:
    def test_ticker_in_risk_flags_forces_avoid_more(self):
        from mypeice.agents.investment.entry_timing import _apply_risk_flag_override
        action, reasons = _apply_risk_flag_override(
            ticker="NVDA",
            action="accumulate",
            reasons=["Near 20-day low."],
            risk_flags=["NVDA exceeds the 20% max-position cap at 23.1% of portfolio value."],
        )
        assert action == "avoid_more"
        assert any("cap" in r.lower() or "overweight" in r.lower() or "exceed" in r.lower() for r in reasons)

    def test_ticker_not_in_risk_flags_unchanged(self):
        from mypeice.agents.investment.entry_timing import _apply_risk_flag_override
        action, reasons = _apply_risk_flag_override(
            ticker="AMD",
            action="accumulate",
            reasons=["Near 20-day low."],
            risk_flags=["NVDA exceeds the 20% max-position cap at 23.1% of portfolio value."],
        )
        assert action == "accumulate"

    def test_empty_risk_flags_unchanged(self):
        from mypeice.agents.investment.entry_timing import _apply_risk_flag_override
        action, reasons = _apply_risk_flag_override(
            ticker="NVDA",
            action="accumulate",
            reasons=[],
            risk_flags=[],
        )
        assert action == "accumulate"

    def test_already_avoid_more_unchanged(self):
        from mypeice.agents.investment.entry_timing import _apply_risk_flag_override
        action, reasons = _apply_risk_flag_override(
            ticker="NVDA",
            action="avoid_more",
            reasons=["Already overweight."],
            risk_flags=["NVDA exceeds the 20% max-position cap at 23.1% of portfolio value."],
        )
        assert action == "avoid_more"
        assert reasons == ["Already overweight."]  # not duplicated


class TestDecideActionEarningsUnknown:
    def _good_technicals(self) -> dict:
        return {
            "available": True,
            "distance_to_20d_low_pct": 1.0,
            "distance_to_20d_high_pct": -15.0,
            "distance_to_50d_avg_pct": 3.0,
            "momentum_score": 0.5,
            "rs_score": 0.5,
        }

    def _strong_trend_technicals(self) -> dict:
        return {
            "available": True,
            "distance_to_20d_low_pct": 12.0,
            "distance_to_20d_high_pct": -1.0,
            "distance_to_50d_avg_pct": 10.0,
            "momentum_score": 0.95,
            "rs_score": 0.95,
        }

    def _row(self) -> dict:
        return {"action": "buy", "gap": 500.0, "ticker": "XYZ"}

    def test_unknown_earnings_caps_at_start_small(self):
        from mypeice.agents.investment.entry_timing import _decide_action
        earnings_risk = {"level": "unknown", "reason": "No upcoming earnings date found."}
        macro_risk = {"level": "normal", "reason": "No macro event."}
        action, reasons = _decide_action(self._row(), self._good_technicals(), earnings_risk, macro_risk)
        assert action == "start_small"
        assert any("unknown" in r.lower() or "earnings timing" in r.lower() for r in reasons)

    def test_known_low_earnings_allows_accumulate(self):
        from mypeice.agents.investment.entry_timing import _decide_action
        earnings_risk = {"level": "low", "reason": "Earnings 45d away."}
        macro_risk = {"level": "normal", "reason": "No macro event."}
        action, _ = _decide_action(self._row(), self._good_technicals(), earnings_risk, macro_risk)
        assert action == "accumulate"

    def test_unknown_earnings_blocks_strong_trend_chase(self):
        from mypeice.agents.investment.entry_timing import _decide_action
        earnings_risk = {"level": "unknown", "reason": "No upcoming earnings date found."}
        macro_risk = {"level": "normal", "reason": "No macro event."}
        action, reasons = _decide_action(
            self._row(),
            self._strong_trend_technicals(),
            earnings_risk,
            macro_risk,
        )
        assert action == "start_small"
        assert any("unknown" in r.lower() or "avoid a full-size" in r.lower() for r in reasons)

    def test_etf_none_level_allows_accumulate(self):
        from mypeice.agents.investment.entry_timing import _decide_action
        earnings_risk = {"level": "none", "reason": "QQQ is an ETF.", "skip_earnings": True}
        macro_risk = {"level": "normal", "reason": "No macro event."}
        row = {"action": "buy", "gap": 500.0, "ticker": "QQQ"}
        action, _ = _decide_action(row, self._good_technicals(), earnings_risk, macro_risk)
        assert action == "accumulate"


class TestSameDayEntryPlan:
    def test_far_above_swing_zone_is_not_same_day_actionable(self):
        technicals = {
            "available": True,
            "latest": 478.0,
            "avg20": 430.0,
            "low20": 411.0,
        }
        zone = _entry_zone(technicals)
        plan = _same_day_entry_plan("start_small", technicals, zone)
        assert zone["actionable_today"] is False
        assert zone["timeframe"] == "swing_pullback"
        assert plan["actionable_today"] is False
        assert plan["today_action"] == "not_today"
        assert "Do not buy today" in plan["today_trigger"]

    def test_near_entry_zone_allows_same_day_starter(self):
        technicals = {
            "available": True,
            "latest": 102.0,
            "avg20": 100.0,
            "low20": 95.0,
        }
        zone = _entry_zone(technicals)
        plan = _same_day_entry_plan("start_small", technicals, zone)
        assert zone["actionable_today"] is True
        assert plan["actionable_today"] is True
        assert plan["today_action"] == "start_small"


class _StubPortfolioService:
    def get_portfolio_summary(self, refresh_prices: bool = True) -> dict:
        return {"total_value": 10_000.0, "total_pnl_pct": 1.0, "positions": []}


class _StubPriceService:
    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict]:
        return [{"date": "2026-06-01", "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000}] * 90


class _FarAboveEntryZonePriceService:
    """Prices that produce action=start_small but actionable_today=False.

    Shape: 40 rows at 100, 32 rows at 110 (peak), 17 rows at 88 (trough), 1 row at 102 (recovery).
    avg20 ≈ 90.9 (2×110 + 17×88 + 102) / 20
    avg50 ≈ 102 (stable, so dist_50 ≈ 0% < 8%)
    high20 = 110  → dist_high ≈ -7% < -3%  (not near high)
    low20  = 88   → dist_low  ≈ 16% > 3%   (not near low)
    Falls to third branch → action = "start_small"
    distance_to_upper_pct = (102/90.9-1)*100 ≈ 12% > 3% → actionable_today = False
    entry_status_from_action("start_small") = "watch_only" → planned_amount zeroed.
    """
    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict]:
        rows = [
            {"date": f"2025-10-{(i % 28) + 1:02d}", "close": 100.0, "open": 100.0, "high": 100.5, "low": 99.5, "volume": 1_000}
            for i in range(40)
        ]
        rows += [
            {"date": f"2025-12-{(i % 28) + 1:02d}", "close": 110.0, "open": 110.0, "high": 111.0, "low": 109.0, "volume": 1_000}
            for i in range(32)
        ]
        rows += [
            {"date": f"2026-05-{(i % 28) + 1:02d}", "close": 88.0, "open": 88.0, "high": 88.5, "low": 87.5, "volume": 1_000}
            for i in range(17)
        ]
        rows.append({"date": "2026-06-03", "close": 102.0, "open": 101.0, "high": 103.0, "low": 100.0, "volume": 1_200})
        return rows


class _StubAllocationService:
    def recommend_allocation(self, *args, **kwargs) -> dict:
        return {
            "allocation_rows": [
                {
                    "ticker": "AMD",
                    "action": "buy",
                    "current_weight": 0.0,
                    "target_weight": 0.1,
                    "gap": 1000.0,
                }
            ],
            "buy_plan": [],
            "risk_flags": [],
            "recommendation": "",
        }


class _AllocatedStubAllocationService:
    def __init__(self, *, risk_flags: list[str] | None = None) -> None:
        self.risk_flags = risk_flags or []

    def recommend_allocation(self, *args, **kwargs) -> dict:
        return {
            "allocation_rows": [
                {
                    "ticker": "AMD",
                    "action": "buy",
                    "current_weight": 0.0,
                    "target_weight": 0.1,
                    "gap": 1000.0,
                }
            ],
            "buy_plan": [{"ticker": "AMD", "amount": 1000.0, "estimated_shares": 10}],
            "risk_flags": self.risk_flags,
            "recommendation": "",
        }


class _StubEarningsService:
    def full_calendar(self, portfolio_tickers: list[str], days_ahead: int = 60) -> dict:
        return {"portfolio_earnings": [], "macro_events": []}


def test_refresh_downgrades_zero_planned_amount_to_watch_only(tmp_path):
    from mypeice.agents.investment.storage import InvestmentStore

    svc = EntryTimingService(
        portfolio_service=_StubPortfolioService(),  # type: ignore[arg-type]
        price_service=_StubPriceService(),  # type: ignore[arg-type]
        allocation_service=_StubAllocationService(),  # type: ignore[arg-type]
        earnings_service=_StubEarningsService(),  # type: ignore[arg-type]
        store=InvestmentStore(tmp_path / "entry.sqlite3"),
    )
    result = svc.refresh(refresh_prices=False)
    rec = result["recommendations"][0]
    assert rec["ticker"] == "AMD"
    assert rec["planned_amount"] == 0.0
    assert rec["action"] == "watch"
    assert rec["entry_status"] == "watch_only"
    assert rec["entry_block_reason"] == "no_buy_plan"


def test_refresh_zeroes_amount_when_risk_flag_forces_avoid_more(tmp_path):
    from mypeice.agents.investment.storage import InvestmentStore

    svc = EntryTimingService(
        portfolio_service=_StubPortfolioService(),  # type: ignore[arg-type]
        price_service=_StubPriceService(),  # type: ignore[arg-type]
        allocation_service=_AllocatedStubAllocationService(
            risk_flags=["AMD exceeds the 20% max-position cap at 23.1% of portfolio value."]
        ),  # type: ignore[arg-type]
        earnings_service=_StubEarningsService(),  # type: ignore[arg-type]
        store=InvestmentStore(tmp_path / "entry.sqlite3"),
    )

    rec = svc.refresh(refresh_prices=False)["recommendations"][0]

    assert rec["action"] == "avoid_more"
    assert rec["entry_status"] == "watch_only"
    assert rec["planned_amount"] == 0.0
    assert rec["first_tranche_amount"] == 0.0
    assert rec["allocation_planned_amount"] == 1000.0


def test_refresh_zeroes_amount_when_same_day_plan_is_watch_only(tmp_path):
    from mypeice.agents.investment.storage import InvestmentStore

    svc = EntryTimingService(
        portfolio_service=_StubPortfolioService(),  # type: ignore[arg-type]
        price_service=_FarAboveEntryZonePriceService(),  # type: ignore[arg-type]
        allocation_service=_AllocatedStubAllocationService(),  # type: ignore[arg-type]
        earnings_service=_StubEarningsService(),  # type: ignore[arg-type]
        store=InvestmentStore(tmp_path / "entry.sqlite3"),
    )

    rec = svc.refresh(refresh_prices=False)["recommendations"][0]

    assert rec["action"] in {"start_small", "accumulate"}
    assert rec["entry_status"] == "watch_only"
    assert rec["same_day_plan"]["actionable_today"] is False
    assert rec["planned_amount"] == 0.0
    assert rec["first_tranche_amount"] == 0.0
    assert rec["allocation_planned_amount"] == 1000.0
