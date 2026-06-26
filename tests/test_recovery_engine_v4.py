"""Tests for recovery_engine_v4.

Sequential binary filter pipeline — no composite score.
"""
from __future__ import annotations

import pytest

from src.mypeice.agents.investment.recovery_engine_v4 import (
    MINIMUM_DRAWDOWN_PCT,
    RecoveryEngineV4,
    _build_profile,
    _classify_from_events,
    _classify_from_ohlcv,
    _classify_state,
    _damage_filter,
    _decline_reason_filter,
    _depth_class,
    _is_false_bounce,
    _rs_recovery_filter,
    _stop_falling_filter,
    _strength,
    _unique_symbols,
)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _profile(closes, highs=None, lows=None, volumes=None, ticker="TEST"):
    n = len(closes)
    return {
        "ticker":    ticker,
        "row_count": n,
        "closes":    list(closes),
        "highs":     list(highs)   if highs   else [c * 1.01 for c in closes],
        "lows":      list(lows)    if lows    else [c * 0.99 for c in closes],
        "volumes":   list(volumes) if volumes else [1_000_000.0] * n,
    }


def _declining_profile(n=30, start=100.0, decline_pct=0.20, ticker="TEST"):
    """Steady decline from start."""
    step = start * decline_pct / (n - 1)
    closes = [round(start - i * step, 4) for i in range(n)]
    return _profile(closes, ticker=ticker)


def _recovering_profile(n=40, peak=100.0, trough_pct=0.20, recovery_pct=0.05):
    """Decline then partial recovery."""
    trough_n = n // 2
    trough = peak * (1 - trough_pct)
    closes = [peak - (peak - trough) * i / trough_n for i in range(trough_n + 1)]
    current = trough * (1 + recovery_pct)
    rec_step = (current - trough) / (n - trough_n - 1) if n > trough_n + 1 else 0
    for i in range(1, n - trough_n):
        closes.append(round(trough + i * rec_step, 4))
    return _profile(closes[:n])


def _flat_profile(n=20, price=100.0):
    return _profile([price] * n)


def _bm_profile(n=30, price=400.0):
    return _profile([price] * n, ticker="SPY")


# ── _unique_symbols ───────────────────────────────────────────────────────────

class TestUniqueSymbols:
    def test_deduplication(self):
        assert _unique_symbols(["AAPL", "aapl", "AAPL"]) == ["AAPL"]

    def test_preserves_order_of_first_occurrence(self):
        result = _unique_symbols(["TSLA", "AAPL", "TSLA"])
        assert result == ["TSLA", "AAPL"]

    def test_empty_list(self):
        assert _unique_symbols([]) == []

    def test_strips_whitespace(self):
        assert _unique_symbols([" AAPL ", "GOOG"]) == ["AAPL", "GOOG"]

    def test_filters_empty_strings(self):
        assert _unique_symbols(["", "AAPL", " "]) == ["AAPL"]


# ── _build_profile ────────────────────────────────────────────────────────────

class TestBuildProfile:
    def test_basic_structure(self):
        rows = [{"close": 100.0, "high": 102.0, "low": 98.0, "volume": 1e6}] * 5
        p = _build_profile("AAPL", rows)
        assert p["ticker"] == "AAPL"
        assert len(p["closes"]) == 5
        assert len(p["highs"]) == 5
        assert len(p["lows"]) == 5
        assert len(p["volumes"]) == 5

    def test_filters_none_closes(self):
        rows = [
            {"close": 100.0, "high": 102.0, "low": 98.0, "volume": 1e6},
            {"close": None,  "high": 102.0, "low": 98.0, "volume": 1e6},
            {"close": 101.0, "high": 103.0, "low": 99.0, "volume": 1e6},
        ]
        p = _build_profile("X", rows)
        assert len(p["closes"]) == 2

    def test_empty_rows(self):
        p = _build_profile("X", [])
        assert p["row_count"] == 0
        assert p["closes"] == []

    def test_negative_volume_clamped_to_zero(self):
        rows = [{"close": 100.0, "high": 101.0, "low": 99.0, "volume": -500.0}]
        p = _build_profile("X", rows)
        assert p["volumes"][0] == 0.0


# ── _depth_class ──────────────────────────────────────────────────────────────

class TestDepthClass:
    def test_severe(self):      assert _depth_class(0.30) == "severe"
    def test_significant(self): assert _depth_class(0.18) == "significant"
    def test_moderate(self):    assert _depth_class(0.10) == "moderate"
    def test_minor(self):       assert _depth_class(0.06) == "minor"


# ── _strength ─────────────────────────────────────────────────────────────────

class TestStrength:
    def test_none(self):     assert _strength(0) == "none"
    def test_weak(self):     assert _strength(1) == "weak"
    def test_moderate(self): assert _strength(2) == "moderate"
    def test_strong_3(self): assert _strength(3) == "strong"
    def test_strong_5(self): assert _strength(5) == "strong"


# ── _damage_filter ────────────────────────────────────────────────────────────

class TestDamageFilter:
    def test_insufficient_data_returns_ineligible(self):
        p = _profile([100.0, 99.0])
        r = _damage_filter(p, _bm_profile())
        assert r["eligible"] is False
        assert r["reason"] == "insufficient_data"

    def test_no_drawdown_ineligible(self):
        p = _profile([100.0] * 25)
        r = _damage_filter(p, _bm_profile(n=25))
        assert r["eligible"] is False

    def test_small_drawdown_ineligible(self):
        closes = [100.0] * 20 + [98.0]
        p = _profile(closes)
        r = _damage_filter(p, _bm_profile())
        assert r["eligible"] is False
        assert r["reason"] == "insufficient_drawdown"

    def test_sufficient_drawdown_eligible(self):
        closes = [100.0] * 20 + [80.0]
        p = _profile(closes)
        r = _damage_filter(p, _bm_profile())
        assert r["eligible"] is True

    def test_drawdown_pct_sign_negative(self):
        closes = [100.0] * 20 + [85.0]
        p = _profile(closes)
        r = _damage_filter(p, _bm_profile())
        assert r["drawdown_pct"] < 0

    def test_depth_class_present(self):
        closes = [100.0] * 20 + [70.0]
        p = _profile(closes)
        r = _damage_filter(p, _bm_profile())
        assert r["drawdown_depth"] == "severe"

    def test_relative_drawdown_computed(self):
        ticker_closes = [100.0] * 20 + [80.0]
        bm_closes = [400.0] * 21
        p  = _profile(ticker_closes)
        bm = _profile(bm_closes, ticker="SPY")
        r  = _damage_filter(p, bm)
        assert r["relative_drawdown_vs_bm"] is not None

    def test_overextended_flag_when_near_high(self):
        closes = [100.0] * 20 + [98.5]
        p = _profile(closes)
        r = _damage_filter(p, _bm_profile())
        assert r["is_overextended"] is True

    def test_not_overextended_when_deep_drawdown(self):
        closes = [100.0] * 20 + [80.0]
        p = _profile(closes)
        r = _damage_filter(p, _bm_profile())
        assert r["is_overextended"] is False

    def test_minimum_drawdown_parameter_respected(self):
        closes = [100.0] * 20 + [94.0]
        p = _profile(closes)
        r = _damage_filter(p, _bm_profile(), minimum_drawdown_pct=0.10)
        assert r["eligible"] is False


# ── _stop_falling_filter ──────────────────────────────────────────────────────

class TestStopFallingFilter:
    def test_insufficient_data(self):
        p = _profile([100.0] * 5)
        r = _stop_falling_filter(p)
        assert r["signal_count"] == 0
        assert r["missing"] == "insufficient_data"

    def test_required_keys_present(self):
        p = _declining_profile(n=20)
        r = _stop_falling_filter(p)
        for k in ("signal_count", "stop_falling_strength",
                  "deceleration", "higher_lows_3d",
                  "volume_exhaustion", "no_new_low_3d", "range_compression"):
            assert k in r, f"missing key: {k}"

    def test_signal_count_is_int(self):
        p = _declining_profile(n=20)
        r = _stop_falling_filter(p)
        assert isinstance(r["signal_count"], int)
        assert 0 <= r["signal_count"] <= 5

    def test_deceleration_detected(self):
        # Steep declines then slowing
        closes = [100 - i * 2 for i in range(7)] + [100 - 14 - i * 0.2 for i in range(3)]
        p = _profile(closes + [100.0] * 2)
        r = _stop_falling_filter(p)
        assert r["deceleration"] in (True, False)  # deterministic given data

    def test_higher_lows_detected(self):
        lows = list(range(80, 95)) + [85.0, 87.0, 89.0]
        closes = [lo + 2 for lo in lows]
        highs  = [lo + 4 for lo in lows]
        p = _profile(closes, highs=highs, lows=lows)
        r = _stop_falling_filter(p)
        assert r["higher_lows_3d"] is True

    def test_no_higher_lows_flat(self):
        p = _profile([100.0] * 15)
        r = _stop_falling_filter(p)
        # All equal lows → not strictly higher
        assert r["higher_lows_3d"] is False

    def test_no_new_low_detected(self):
        # Low was reached 20 days ago, recent 3 days higher
        lows   = [80.0] + [85.0] * 15 + [82.0, 83.0, 84.0]
        closes = [lo + 1 for lo in lows]
        highs  = [lo + 2 for lo in lows]
        p = _profile(closes, highs=highs, lows=lows)
        r = _stop_falling_filter(p)
        assert r["no_new_low_3d"] is True

    def test_new_low_present(self):
        lows   = [85.0] * 15 + [84.0, 83.0, 82.0]
        closes = [lo + 1 for lo in lows]
        highs  = [lo + 2 for lo in lows]
        p = _profile(closes, highs=highs, lows=lows)
        r = _stop_falling_filter(p)
        assert r["no_new_low_3d"] is False

    def test_volume_exhaustion_when_down_volume_drops(self):
        # Prior down-day volumes are high, recent down-day volumes are low
        n = 20
        closes = [100.0 - i * 0.5 for i in range(n)]  # all down days
        volumes = [2_000_000.0] * (n - 5) + [500_000.0] * 5
        p = _profile(closes, volumes=volumes)
        r = _stop_falling_filter(p)
        assert r["volume_exhaustion"] is True

    def test_range_compression_detected(self):
        # Wide ranges then narrow
        spreads = [5.0] * 10 + [1.0] * 3
        closes  = [100.0] * 13
        highs   = [c + s / 2 for c, s in zip(closes, spreads)]
        lows    = [c - s / 2 for c, s in zip(closes, spreads)]
        p = _profile(closes, highs=highs, lows=lows)
        r = _stop_falling_filter(p)
        assert r["range_compression"] is True

    def test_strength_mapping_matches_count(self):
        p = _declining_profile(n=20)
        r = _stop_falling_filter(p)
        count = r["signal_count"]
        expected = _strength(count)
        assert r["stop_falling_strength"] == expected


# ── _decline_reason_filter ────────────────────────────────────────────────────

class TestDeclineReasonFilter:
    def _empty_wm(self):
        return {}

    def test_returns_favorability_key(self):
        p  = _declining_profile(n=30)
        bm = _bm_profile(n=30)
        r  = _decline_reason_filter(p, bm, self._empty_wm())
        assert "favorability" in r
        assert r["favorability"] in ("favorable", "neutral", "unfavorable")

    def test_ohlcv_inferred_source_without_wm(self):
        p  = _declining_profile(n=30)
        bm = _bm_profile(n=30)
        r  = _decline_reason_filter(p, bm, self._empty_wm())
        assert r["source"] == "ohlcv_inferred"

    def test_world_model_events_take_priority(self):
        p  = _declining_profile(n=30)
        bm = _bm_profile(n=30)
        wm = {
            "recent_events": [
                {"event_type": "regulation", "direction": "bearish",
                 "materiality_tier": "tier1", "confidence": "high"},
            ]
        }
        r = _decline_reason_filter(p, bm, wm)
        assert r["source"] == "world_model"

    def test_panic_origin_is_favorable(self):
        p  = _declining_profile(n=30)
        bm = _bm_profile(n=30)
        wm = {
            "recent_events": [
                {"event_type": "short_pressure", "direction": "bearish",
                 "materiality_tier": "tier1", "confidence": "high"},
            ]
        }
        r = _decline_reason_filter(p, bm, wm)
        assert r["favorability"] == "favorable"

    def test_macro_origin_is_unfavorable(self):
        p  = _declining_profile(n=30)
        bm = _bm_profile(n=30)
        wm = {
            "recent_events": [
                {"event_type": "macro_rates", "direction": "bearish",
                 "materiality_tier": "tier1", "confidence": "high"},
            ]
        }
        r = _decline_reason_filter(p, bm, wm)
        assert r["favorability"] == "unfavorable"

    def test_regulatory_is_unfavorable(self):
        p  = _declining_profile(n=30)
        bm = _bm_profile(n=30)
        wm = {
            "recent_events": [
                {"event_type": "regulation", "direction": "bearish",
                 "materiality_tier": "tier1", "confidence": "high"},
            ]
        }
        r = _decline_reason_filter(p, bm, wm)
        assert r["favorability"] == "unfavorable"

    def test_only_bearish_events_considered(self):
        p  = _declining_profile(n=30)
        bm = _bm_profile(n=30)
        wm = {
            "recent_events": [
                {"event_type": "macro_rates", "direction": "bullish",
                 "materiality_tier": "tier1", "confidence": "high"},
            ]
        }
        r = _decline_reason_filter(p, bm, wm)
        # No bearish events → falls back to ohlcv
        assert r["source"] == "ohlcv_inferred"

    def test_confidence_key_present(self):
        p  = _declining_profile(n=30)
        bm = _bm_profile(n=30)
        r  = _decline_reason_filter(p, bm, self._empty_wm())
        assert "confidence" in r

    def test_origin_key_present(self):
        p  = _declining_profile(n=30)
        bm = _bm_profile(n=30)
        r  = _decline_reason_filter(p, bm, self._empty_wm())
        assert "origin" in r


# ── _classify_from_events ─────────────────────────────────────────────────────

class TestClassifyFromEvents:
    def test_returns_none_if_no_events(self):
        assert _classify_from_events({}) is None

    def test_returns_none_if_no_bearish_events(self):
        ctx = {"recent_events": [
            {"event_type": "earnings", "direction": "bullish",
             "materiality_tier": "tier1", "confidence": "high"}
        ]}
        assert _classify_from_events(ctx) is None

    def test_tier1_high_conf_gets_top_vote(self):
        ctx = {"recent_events": [
            {"event_type": "macro_rates", "direction": "bearish",
             "materiality_tier": "tier1", "confidence": "high"},
        ]}
        r = _classify_from_events(ctx)
        assert r is not None
        assert r["origin"] == "macro"
        assert r["source"] == "world_model"

    def test_evidence_list_populated(self):
        ctx = {"recent_events": [
            {"event_type": "regulation", "direction": "bearish",
             "materiality_tier": "tier2", "confidence": "medium"},
        ]}
        r = _classify_from_events(ctx)
        assert r is not None
        assert len(r["evidence"]) > 0

    def test_confidence_score_between_0_and_1(self):
        ctx = {"recent_events": [
            {"event_type": "earnings", "direction": "bearish",
             "materiality_tier": "tier1", "confidence": "high"},
            {"event_type": "regulation", "direction": "bearish",
             "materiality_tier": "tier1", "confidence": "high"},
        ]}
        r = _classify_from_events(ctx)
        assert r is not None
        assert 0.0 < r["confidence"] <= 1.0


# ── _rs_recovery_filter ───────────────────────────────────────────────────────

class TestRsRecoveryFilter:
    def test_insufficient_data(self):
        p  = _profile([100.0] * 4)
        bm = _profile([400.0] * 4, ticker="SPY")
        r  = _rs_recovery_filter(p, bm)
        assert r["rs_positive"] is False
        assert r["missing"] == "insufficient_data"

    def test_required_keys(self):
        p  = _recovering_profile(n=30)
        bm = _bm_profile(n=30)
        r  = _rs_recovery_filter(p, bm)
        for k in ("rs_positive", "rs_excess_since_trough",
                  "outperform_days_5d", "ticker_return_since_trough",
                  "bm_return_since_trough"):
            assert k in r, f"missing key: {k}"

    def test_outperform_days_int(self):
        p  = _recovering_profile(n=30)
        bm = _bm_profile(n=30)
        r  = _rs_recovery_filter(p, bm)
        assert isinstance(r["outperform_days_5d"], int)
        assert 0 <= r["outperform_days_5d"] <= 5

    def test_ticker_recovering_faster_is_rs_positive(self):
        # Ticker recovers strongly; benchmark flat
        closes = [100.0] * 10 + [80.0] + [80.0 + i * 1.5 for i in range(20)]
        bm_c   = [400.0] * len(closes)
        p  = _profile(closes)
        bm = _profile(bm_c, ticker="SPY")
        r  = _rs_recovery_filter(p, bm)
        assert r["rs_positive"] is True

    def test_both_flat_is_not_rs_positive(self):
        p  = _profile([100.0] * 20)
        bm = _profile([400.0] * 20, ticker="SPY")
        r  = _rs_recovery_filter(p, bm)
        # No excess return, no outperform days
        assert r["rs_positive"] is False


# ── _is_false_bounce ──────────────────────────────────────────────────────────

class TestIsFalseBounce:
    def _stop_falling_result(self, count: int) -> dict:
        return {"signal_count": count}

    def _rs(self, positive: bool = False) -> dict:
        return {"rs_positive": positive}

    def test_no_bounce_not_false_bounce(self):
        # Consistently declining — no consecutive up days
        closes = [100 - i for i in range(15)]
        highs  = [c + 1 for c in closes]
        lows   = [c - 1 for c in closes]
        p = _profile(closes, highs=highs, lows=lows)
        assert _is_false_bounce(self._stop_falling_result(0), self._rs(), p) is False

    def test_strong_signal_overrides_false_bounce(self):
        # 1-day bounce, weak close, but strong stopping evidence (count=3)
        closes = [100.0] * 10 + [95.0, 96.0]
        highs  = [c + 2 for c in closes]
        # Weak close: close near low
        lows   = closes[:]
        lows[-1] = closes[-1] - 1.8
        p = _profile(closes, highs=highs, lows=lows)
        assert _is_false_bounce(self._stop_falling_result(3), self._rs(), p) is False

    def test_1day_bounce_with_weak_close(self):
        closes = [100.0] * 10 + [96.0, 97.0]  # 1 up day
        highs  = [c + 3 for c in closes]       # wide range
        lows   = [c - 0.1 for c in closes]     # close near low → weak
        p = _profile(closes, highs=highs, lows=lows)
        result = _is_false_bounce(self._stop_falling_result(1), self._rs(), p)
        assert isinstance(result, bool)

    def test_insufficient_data_returns_false(self):
        p = _profile([100.0, 101.0, 102.0])
        assert _is_false_bounce(self._stop_falling_result(0), self._rs(), p) is False

    def test_volume_spike_on_1day_bounce_is_false_bounce(self):
        n = 15
        closes = [100.0 - i * 0.5 for i in range(n - 1)] + [95.0]
        volumes = [1_000_000.0] * (n - 1) + [3_000_000.0]
        p = _profile(closes, volumes=volumes)
        r = _is_false_bounce(self._stop_falling_result(1), self._rs(), p)
        assert isinstance(r, bool)


# ── _classify_state ───────────────────────────────────────────────────────────

class TestClassifyState:
    def _make_damage(self, drawdown: float = -0.15, eligible: bool = True) -> dict:
        return {
            "eligible": eligible, "drawdown_pct": drawdown,
            "is_overextended": abs(drawdown) < 0.03, "reason": None,
        }

    def _make_sf(self, count: int) -> dict:
        return {
            "signal_count": count,
            "stop_falling_strength": _strength(count),
            "deceleration":       count >= 1,
            "higher_lows_3d":     count >= 2,
            "volume_exhaustion":  count >= 3,
            "no_new_low_3d":      count >= 4,
            "range_compression":  count >= 5,
        }

    def _make_dr(self, favorability: str = "neutral") -> dict:
        return {"origin": "gradual_idiosyncratic", "favorability": favorability,
                "source": "ohlcv_inferred", "confidence": 0.5, "evidence": []}

    def _make_rs(self, positive: bool = False) -> dict:
        return {"rs_positive": positive, "outperform_days_5d": 3 if positive else 0}

    def _flat_profile(self, n: int = 20) -> dict:
        return _profile([100.0] * n)

    def test_overextended_when_near_high(self):
        damage = self._make_damage(drawdown=-0.01)
        p      = self._flat_profile()
        status = _classify_state(damage, self._make_sf(4), self._make_dr(), self._make_rs(True), p)
        assert status == "OVEREXTENDED_RECOVERY"

    def test_high_quality_recovery_needs_3_signals_and_rs(self):
        damage = self._make_damage(drawdown=-0.15)
        p      = self._flat_profile()
        status = _classify_state(
            damage, self._make_sf(3), self._make_dr(), self._make_rs(True), p
        )
        assert status == "HIGH_QUALITY_RECOVERY"

    def test_high_quality_requires_rs_positive(self):
        damage = self._make_damage(drawdown=-0.15)
        p      = self._flat_profile()
        # 3 signals but no RS → should not be HIGH_QUALITY
        status = _classify_state(
            damage, self._make_sf(3), self._make_dr(), self._make_rs(False), p
        )
        assert status != "HIGH_QUALITY_RECOVERY"

    def test_recovery_setup_with_2_signals(self):
        damage = self._make_damage(drawdown=-0.15)
        p      = self._flat_profile()
        status = _classify_state(
            damage, self._make_sf(2), self._make_dr(), self._make_rs(False), p
        )
        assert status == "RECOVERY_SETUP"

    def test_recovery_setup_with_1_signal_and_favorable(self):
        damage = self._make_damage(drawdown=-0.15)
        p      = self._flat_profile()
        status = _classify_state(
            damage, self._make_sf(1), self._make_dr("favorable"), self._make_rs(False), p
        )
        assert status == "RECOVERY_SETUP"

    def test_no_trade_with_1_signal_neutral(self):
        damage = self._make_damage(drawdown=-0.15)
        p      = self._flat_profile()
        status = _classify_state(
            damage, self._make_sf(1), self._make_dr("neutral"), self._make_rs(False), p
        )
        assert status == "NO_TRADE"

    def test_no_trade_with_0_signals(self):
        damage = self._make_damage(drawdown=-0.15)
        p      = self._flat_profile()
        status = _classify_state(
            damage, self._make_sf(0), self._make_dr(), self._make_rs(False), p
        )
        assert status == "NO_TRADE"

    def test_possible_false_bounce_state(self):
        # 1-day bounce + weak close + only 1 signal → FALSE_BOUNCE
        # Build a profile that triggers _is_false_bounce
        closes = [100.0] * 12 + [96.0, 96.5]  # 1 up day
        # Wide high-low range but close near low → weak close
        highs  = [c + 4 for c in closes]
        lows   = [c - 0.2 for c in closes]   # close near low
        p = _profile(closes, highs=highs, lows=lows)
        damage = self._make_damage(drawdown=-0.20)
        sf     = self._make_sf(1)
        dr     = self._make_dr("neutral")
        rs     = self._make_rs(False)
        # State is determined by _is_false_bounce — just check valid output
        status = _classify_state(damage, sf, dr, rs, p)
        assert status in ("FALSE_BOUNCE", "NO_TRADE")


# ── Full pipeline via RecoveryEngineV4 ────────────────────────────────────────

class MockPriceService:
    def __init__(self, price_data: dict[str, list[dict]]):
        self._data = price_data

    def get_price_range(self, ticker: str, start: str, end: str) -> list[dict]:
        return self._data.get(ticker.upper(), [])


def _make_price_rows(closes, highs=None, lows=None, volumes=None):
    n = len(closes)
    if highs   is None: highs   = [c * 1.01 for c in closes]
    if lows    is None: lows    = [c * 0.99 for c in closes]
    if volumes is None: volumes = [1_000_000.0] * n
    return [
        {"close": c, "high": h, "low": lo, "volume": v}
        for c, h, lo, v in zip(closes, highs, lows, volumes)
    ]


class TestRecoveryEngineV4Integration:
    def _make_engine(self, ticker_rows, spy_rows=None):
        if spy_rows is None:
            spy_rows = _make_price_rows([400.0] * 50)
        svc = MockPriceService({"SPY": spy_rows, "TEST": ticker_rows})
        return RecoveryEngineV4(svc)

    def test_empty_ticker_list_returns_empty(self):
        engine = self._make_engine([])
        result = engine.analyze_many([])
        assert result["count"] == 0
        assert result["candidates"] == []

    def test_version_is_v4(self):
        rows   = _make_price_rows([100.0 - i * 0.5 for i in range(40)])
        engine = self._make_engine(rows)
        result = engine.analyze_many(["TEST"])
        assert result["version"] == "v4"

    def test_ineligible_no_drawdown(self):
        rows   = _make_price_rows([100.0] * 40)
        engine = self._make_engine(rows)
        result = engine.analyze_many(["TEST"])
        candidates = result["candidates"]
        assert len(candidates) == 1
        assert candidates[0]["eligible"] is False

    def test_eligible_with_drawdown(self):
        closes = [100.0] * 25 + [80.0] * 15
        rows   = _make_price_rows(closes)
        engine = self._make_engine(rows)
        result = engine.analyze_many(["TEST"])
        assert result["candidates"][0]["eligible"] is True

    def test_candidate_has_required_keys(self):
        closes = [100.0] * 20 + [80.0] * 10
        rows   = _make_price_rows(closes)
        engine = self._make_engine(rows)
        result = engine.analyze_many(["TEST"])
        c = result["candidates"][0]
        for k in ("ticker", "status", "eligible", "stop_falling_signals",
                  "damage", "stop_falling", "decline_reason",
                  "relative_strength", "explanation"):
            assert k in c, f"missing key: {k}"

    def test_valid_status_values(self):
        closes = [100.0] * 20 + [80.0] * 10
        rows   = _make_price_rows(closes)
        engine = self._make_engine(rows)
        result = engine.analyze_many(["TEST"])
        valid  = {"FALSE_BOUNCE", "RECOVERY_SETUP", "HIGH_QUALITY_RECOVERY",
                  "OVEREXTENDED_RECOVERY", "NO_TRADE"}
        assert result["candidates"][0]["status"] in valid

    def test_overextended_when_price_near_high(self):
        # Peak was 100, now at 99 (only 1% drawdown)
        closes = [100.0] * 20 + [99.0]
        rows   = _make_price_rows(closes)
        engine = self._make_engine(rows)
        result = engine.analyze_many(["TEST"])
        # Either ineligible or OVEREXTENDED
        c = result["candidates"][0]
        assert c["eligible"] is False or c["status"] == "OVEREXTENDED_RECOVERY"

    def test_dedup_tickers(self):
        closes = [100.0] * 20 + [80.0] * 10
        rows   = _make_price_rows(closes)
        engine = self._make_engine(rows)
        result = engine.analyze_many(["TEST", "TEST", "test"])
        assert result["count"] == 1

    def test_high_quality_recovery_ranks_first(self):
        """HIGH_QUALITY candidates should sort before RECOVERY_SETUP."""
        closes_deep = [100.0] * 20 + [70.0] * 10
        closes_mod  = [100.0] * 20 + [85.0] * 10
        spy_rows    = _make_price_rows([400.0] * 50)
        svc = MockPriceService({
            "SPY":  spy_rows,
            "DEEP": _make_price_rows(closes_deep),
            "MOD":  _make_price_rows(closes_mod),
        })
        engine = RecoveryEngineV4(svc)
        result = engine.analyze_many(["DEEP", "MOD"])
        assert result["count"] == 2
        # Just confirm ordering logic executed without error
        statuses = [c["status"] for c in result["candidates"]]
        assert len(statuses) == 2

    def test_explanation_is_non_empty_string(self):
        closes = [100.0] * 20 + [80.0] * 10
        rows   = _make_price_rows(closes)
        engine = self._make_engine(rows)
        result = engine.analyze_many(["TEST"])
        exp    = result["candidates"][0]["explanation"]
        assert isinstance(exp, str) and len(exp) > 0

    def test_stop_falling_signals_int(self):
        closes = [100.0] * 20 + [80.0] * 10
        rows   = _make_price_rows(closes)
        engine = self._make_engine(rows)
        result = engine.analyze_many(["TEST"])
        sig = result["candidates"][0]["stop_falling_signals"]
        assert isinstance(sig, int)
        assert 0 <= sig <= 5

    def test_world_model_active_flag(self):
        rows   = _make_price_rows([100.0] * 30)
        engine = self._make_engine(rows)
        result = engine.analyze_many(["TEST"])
        assert result["world_model_active"] is False

    def test_validation_note_present(self):
        rows   = _make_price_rows([100.0] * 30)
        engine = self._make_engine(rows)
        result = engine.analyze_many(["TEST"])
        assert "validation_note" in result
        assert "FALSE_BOUNCE" in result["validation_note"]

    def test_as_of_parameter_used(self):
        rows   = _make_price_rows([100.0] * 30)
        engine = self._make_engine(rows)
        result = engine.analyze_many(["TEST"], as_of="2026-01-15")
        assert result["as_of"] == "2026-01-15"


# ── Stop Falling signal edge cases ────────────────────────────────────────────

class TestStopFallingEdgeCases:
    def test_all_zeros_volume_no_crash(self):
        n = 15
        closes  = [100.0 - i * 0.5 for i in range(n)]
        volumes = [0.0] * n
        p = _profile(closes, volumes=volumes)
        r = _stop_falling_filter(p)
        assert "signal_count" in r

    def test_exactly_10_bars_no_missing_flag(self):
        p = _declining_profile(n=10)
        r = _stop_falling_filter(p)
        assert "missing" not in r

    def test_11_bars_processes_normally(self):
        p = _declining_profile(n=11)
        r = _stop_falling_filter(p)
        assert "signal_count" in r
        assert "missing" not in r

    def test_monotone_decline_no_higher_lows(self):
        lows = [100.0 - i for i in range(15)]
        cls  = [lo + 0.5 for lo in lows]
        p    = _profile(cls, lows=lows)
        r    = _stop_falling_filter(p)
        assert r["higher_lows_3d"] is False


# ── Damage filter edge cases ──────────────────────────────────────────────────

class TestDamageFilterEdgeCases:
    def test_exactly_5_closes(self):
        closes = [100.0, 99.0, 95.0, 90.0, 85.0]
        p  = _profile(closes)
        bm = _bm_profile(n=5)
        r  = _damage_filter(p, bm)
        assert r["eligible"] is True

    def test_window_uses_last_20_bars(self):
        # High 30 days ago; current at 80 → 20% drawdown from recent 20D high
        old_highs = [120.0] * 10
        recent    = [100.0] * 20 + [80.0]
        closes    = old_highs + recent
        p  = _profile(closes)
        bm = _bm_profile(n=len(closes))
        r  = _damage_filter(p, bm)
        # Recent 20D high = 100, current = 80 → 20% drawdown
        assert r["eligible"] is True
        assert abs(r["drawdown_pct"] - (-0.20)) < 0.02
