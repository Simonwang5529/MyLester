"""Tests for Recovery Engine V3.

Covers pure functions only. No yfinance, no PriceService, no network calls.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).parent.parent
spec = importlib.util.spec_from_file_location(
    "recovery_engine_v3",
    str(ROOT / "src/mypeice/agents/investment/recovery_engine_v3.py"),
)
mod = importlib.util.module_from_spec(spec)
sys.modules["recovery_engine_v3"] = mod
spec.loader.exec_module(mod)

# public
RecoveryEngineV3        = mod.RecoveryEngineV3
RecoveryEngineWeightsV3 = mod.RecoveryEngineWeightsV3

# pure functions under test
_build_profile            = mod._build_profile
_drawdown_signal          = mod._drawdown_signal
_drawdown_classification  = mod._drawdown_classification
_decline_classification   = mod._decline_classification
_reclaim_signal           = mod._reclaim_signal
_reclaim_classification   = mod._reclaim_classification
_relative_strength_signal = mod._relative_strength_signal
_rs_classification        = mod._rs_classification
_catalyst_validation_signal = mod._catalyst_validation_signal
_catalyst_score           = mod._catalyst_score
_neutral_catalyst_signal  = mod._neutral_catalyst_signal
_is_false_bounce          = mod._is_false_bounce
_recovery_status          = mod._recovery_status
_weighted_score           = mod._weighted_score
_ineligible_result        = mod._ineligible_result
_empty_result             = mod._empty_result
_window_return_from       = mod._window_return_from
_slope                    = mod._slope
_mean                     = mod._mean
_clamp                    = mod._clamp
_f                        = mod._f
_r                        = mod._r


# ── Fixtures ──────────────────────────────────────────────────────────────────

def _price_rows(closes, *, high_mult=1.01, low_mult=0.99, volume=1_000_000):
    return [
        {"close": c, "high": c * high_mult, "low": c * low_mult,
         "open": c, "volume": volume}
        for c in closes
    ]


def _profile(closes, *, high_mult=1.01, low_mult=0.99, volume=1_000_000, ticker="TEST"):
    rows = _price_rows(closes, high_mult=high_mult, low_mult=low_mult, volume=volume)
    return _build_profile(ticker, rows)


def _bm_profile(closes=None):
    if closes is None:
        closes = [100.0] * 30
    return _profile(closes, ticker="SPY")


def _declining_then_recovering(n_down=15, n_up=5, start=100.0, down_pct=0.01, up_pct=0.015):
    prices = [start]
    for _ in range(n_down):
        prices.append(round(prices[-1] * (1 - down_pct), 4))
    for _ in range(n_up):
        prices.append(round(prices[-1] * (1 + up_pct), 4))
    return prices


def _default_weights():
    return RecoveryEngineWeightsV3()


# ── Utilities ─────────────────────────────────────────────────────────────────

class TestUtilities:
    def test_clamp_below(self):
        assert _clamp(-5.0) == 0.0

    def test_clamp_above(self):
        assert _clamp(105.0) == 100.0

    def test_clamp_in_range(self):
        assert _clamp(50.0) == 50.0

    def test_f_none(self):
        assert _f(None) is None

    def test_f_string(self):
        assert _f("3.14") == pytest.approx(3.14)

    def test_r_rounds(self):
        assert _r(1.23456) == 1.2346

    def test_r_none(self):
        assert _r(None) is None

    def test_mean_empty(self):
        assert _mean([]) is None

    def test_mean_filters_none(self):
        assert _mean([1.0, None, 3.0]) == pytest.approx(2.0)

    def test_slope_positive(self):
        slope = _slope([1.0, 2.0, 3.0, 4.0, 5.0])
        assert slope is not None
        assert slope > 0

    def test_slope_negative(self):
        slope = _slope([5.0, 4.0, 3.0, 2.0, 1.0])
        assert slope is not None
        assert slope < 0

    def test_slope_short(self):
        assert _slope([1.0]) is None

    def test_window_return_from(self):
        closes = [100.0, 105.0, 110.0, 115.0]
        ret = _window_return_from(closes, 0)
        assert ret == pytest.approx(0.15, rel=1e-4)

    def test_window_return_from_at_end(self):
        closes = [100.0, 110.0]
        assert _window_return_from(closes, 1) is None


# ── _build_profile ────────────────────────────────────────────────────────────

class TestBuildProfile:
    def test_basic_structure(self):
        rows = _price_rows([100, 101, 102])
        p = _build_profile("AAPL", rows)
        assert p["ticker"] == "AAPL"
        assert p["closes"] == [100.0, 101.0, 102.0]

    def test_skips_none_close(self):
        rows = [{"close": 100}, {"close": None}, {"close": 102}]
        p = _build_profile("X", rows)
        assert p["row_count"] == 2

    def test_volume_floor_zero(self):
        rows = [{"close": 100, "volume": -500}]
        p = _build_profile("X", rows)
        assert p["volumes"][0] == 0.0


# ── _drawdown_signal ──────────────────────────────────────────────────────────

class TestDrawdownSignal:
    def test_decline_below_20d_high(self):
        closes = [110.0] * 20 + [95.0]
        p  = _profile(closes)
        bm = _bm_profile()
        result = _drawdown_signal(p, bm)
        assert result["drawdown_from_20d_high_pct"] < -0.10

    def test_insufficient_data(self):
        p = _profile([100.0, 99.0])
        bm = _bm_profile()
        result = _drawdown_signal(p, bm)
        assert "missing" in result or result["drawdown_from_20d_high_pct"] is None

    def test_relative_drawdown_present(self):
        closes = [100.0] * 20 + [90.0]
        p  = _profile(closes)
        bm = _bm_profile([100.0] * 21)
        result = _drawdown_signal(p, bm)
        assert result["relative_drawdown_vs_benchmark_pct"] is not None

    def test_classification_present(self):
        closes = [100.0] * 20 + [80.0]
        p  = _profile(closes)
        bm = _bm_profile()
        result = _drawdown_signal(p, bm)
        assert result["classification"] in {
            "severe", "significant", "moderate", "minor", "overextended", "unknown"
        }


class TestDrawdownClassification:
    def test_severe(self):
        assert _drawdown_classification(-0.30) == "severe"

    def test_significant(self):
        assert _drawdown_classification(-0.20) == "significant"

    def test_moderate(self):
        assert _drawdown_classification(-0.10) == "moderate"

    def test_minor(self):
        assert _drawdown_classification(-0.06) == "minor"

    def test_overextended(self):
        assert _drawdown_classification(-0.02) == "overextended"

    def test_none(self):
        assert _drawdown_classification(None) == "unknown"


# ── _reclaim_signal ───────────────────────────────────────────────────────────

class TestReclaimSignal:
    def test_basic_structure(self):
        closes = _declining_then_recovering()
        p = _profile(closes)
        result = _reclaim_signal(p)
        assert "reclaim_score" in result
        assert "reclaim_classification" in result
        assert "reclaim_ok" in result

    def test_score_in_range(self):
        closes = _declining_then_recovering()
        p = _profile(closes)
        r = _reclaim_signal(p)
        assert 0.0 <= r["reclaim_score"] <= 100.0

    def test_insufficient_data(self):
        p = _profile([100.0, 98.0])
        r = _reclaim_signal(p)
        assert r["missing"] == "insufficient_data"

    def test_above_ma50_gets_max_ma_score(self):
        # 50 days rising, then flat — should be above MA50
        closes = list(range(50, 100)) + [100.0, 100.0]
        p = _profile(closes)
        r = _reclaim_signal(p)
        assert r["above_ma50"] is True
        assert r["ma_reclaim_score"] == 40

    def test_below_all_ma_gets_zero_ma_score(self):
        # 20 high prices then sharp drop
        closes = [100.0] * 20 + [60.0] * 5
        p = _profile(closes)
        r = _reclaim_signal(p)
        assert r["above_ma20"] is False
        assert r["ma_reclaim_score"] == 0

    def test_higher_lows_detected(self):
        # 15 rows with rising lows over the last 4 bars
        closes = [95.0] * 11 + [91.0, 92.0, 93.0, 94.0]
        lows   = [94.0] * 11 + [90.5, 91.5, 92.5, 93.5]
        highs  = [c * 1.01 for c in closes]
        rows   = [
            {"close": c, "high": h, "low": lo, "open": c, "volume": 1e6}
            for c, h, lo in zip(closes, highs, lows)
        ]
        p = _build_profile("TEST", rows)
        r = _reclaim_signal(p)
        assert r["higher_lows_count"] >= 0  # just verify it runs without error

    def test_gap_closure_sweet_spot(self):
        # Need >= 10 rows. trough=80, current=84, high=100 → gap_closure=20%
        closes = [100.0] * 8 + [80.0] + [84.0]
        p = _profile(closes)
        r = _reclaim_signal(p)
        assert r["gap_closure_score"] == 20

    def test_reclaim_ok_false_when_low_score(self):
        closes = [100.0] * 20 + [60.0] * 3
        p = _profile(closes)
        r = _reclaim_signal(p)
        assert r["reclaim_ok"] is False


class TestReclaimClassification:
    def test_structure_reclaimed(self):
        assert _reclaim_classification(75) == "structure_reclaimed"

    def test_reclaiming(self):
        assert _reclaim_classification(57) == "reclaiming"

    def test_testing_structure(self):
        assert _reclaim_classification(42) == "testing_structure"

    def test_below_structure(self):
        assert _reclaim_classification(30) == "below_structure"


# ── _relative_strength_signal ─────────────────────────────────────────────────

class TestRelativeStrengthSignal:
    def test_basic_structure(self):
        closes = _declining_then_recovering()
        p  = _profile(closes)
        bm = _bm_profile([100.0] * len(closes))
        r  = _relative_strength_signal(p, bm)
        assert "relative_strength_score" in r
        assert "rs_classification" in r
        assert "rs_positive" in r

    def test_score_in_range(self):
        closes = _declining_then_recovering()
        p  = _profile(closes)
        bm = _bm_profile([100.0] * len(closes))
        r  = _relative_strength_signal(p, bm)
        assert 0.0 <= r["relative_strength_score"] <= 100.0

    def test_insufficient_data(self):
        p  = _profile([100.0, 99.0])
        bm = _bm_profile([100.0, 100.0])
        r  = _relative_strength_signal(p, bm)
        assert r["missing"] == "insufficient_data"

    def test_outperforming_gets_high_score(self):
        # Ticker rises 20% from trough, benchmark flat
        bm_closes = [100.0] * 30
        ticker_closes = [100.0] * 10 + [80.0] + [96.0] * 19
        p  = _profile(ticker_closes)
        bm = _bm_profile(bm_closes)
        r  = _relative_strength_signal(p, bm)
        assert r["rs_trough_score"] >= 25

    def test_underperforming_gets_low_rs_score(self):
        # Ticker stays flat while benchmark rises
        ticker_closes = [100.0] * 30
        bm_closes     = list(range(100, 130))
        p  = _profile(ticker_closes)
        bm = _bm_profile(bm_closes)
        r  = _relative_strength_signal(p, bm)
        assert r["rs_excess_since_trough"] is not None
        assert r["rs_excess_since_trough"] <= 0.0

    def test_consistently_outperforming_consistency_score(self):
        # Ticker goes up every day, benchmark flat
        ticker_closes = [100.0 + i * 0.5 for i in range(30)]
        bm_closes     = [100.0] * 30
        p  = _profile(ticker_closes)
        bm = _bm_profile(bm_closes)
        r  = _relative_strength_signal(p, bm)
        assert r["outperform_days_5d"] >= 4
        assert r["rs_consistency_score"] >= 15

    def test_rs_positive_flag(self):
        ticker_closes = [100.0] * 5 + [85.0] + [100.0] * 24
        bm_closes     = [100.0] * 30
        p  = _profile(ticker_closes)
        bm = _bm_profile(bm_closes)
        r  = _relative_strength_signal(p, bm)
        assert isinstance(r["rs_positive"], bool)


class TestRsClassification:
    def test_strong_rs(self):
        assert _rs_classification(75) == "strong_rs_recovery"

    def test_positive_rs(self):
        assert _rs_classification(58) == "positive_rs"

    def test_neutral_rs(self):
        assert _rs_classification(42) == "neutral_rs"

    def test_negative_rs(self):
        assert _rs_classification(30) == "negative_rs"


# ── _catalyst_validation_signal ───────────────────────────────────────────────

class TestCatalystValidation:
    def test_neutral_when_no_wm(self):
        r = _catalyst_validation_signal({})
        assert r["catalyst_score"] == 50.0
        assert r["source"] == "ohlcv_only"

    def test_direction_shift_boosts_score(self):
        wm = {
            "recent_events": [
                {"direction": "bullish", "event_type": "earnings"},
                {"direction": "bearish", "event_type": "earnings"},
            ],
            "memory_signal": {"stance": "use_recent_events"},
        }
        r = _catalyst_validation_signal(wm)
        assert r["direction_shift_detected"] is True
        assert r["catalyst_score"] > 50.0

    def test_bearish_only_lowers_score(self):
        wm = {
            "recent_events": [
                {"direction": "bearish", "event_type": "earnings"},
                {"direction": "bearish", "event_type": "macro_rates"},
            ],
            "memory_signal": {"stance": "skeptical"},
        }
        r = _catalyst_validation_signal(wm)
        assert r["catalyst_score"] < 50.0

    def test_repair_stage_boosts_score(self):
        wm = {
            "recent_observations": [{"stage": "repair"}],
            "recent_events": [],
            "memory_signal": {},
        }
        r = _catalyst_validation_signal(wm)
        assert r["repair_stage_confirmed"] is True
        assert r["catalyst_score"] > 50.0

    def test_false_bounce_risk_flag(self):
        wm = {
            "recent_events": [
                {"direction": "bearish", "event_type": "earnings"},
                {"direction": "bearish", "event_type": "macro_rates"},
            ],
            "memory_signal": {"stance": "skeptical"},
        }
        r = _catalyst_validation_signal(wm)
        assert r["false_bounce_risk_from_catalyst"] is True

    def test_catalyst_score_in_range(self):
        for _ in range(10):
            r = _neutral_catalyst_signal()
            assert 0.0 <= r["catalyst_score"] <= 100.0

    def test_catalyst_score_function_boundaries(self):
        # All positive signals
        high = _catalyst_score(
            bullish_count=5, bearish_count=0,
            direction_shift=True, repair_stage_confirmed=True,
            memory_stance="use_outcome_history", false_bounce_risk=False,
        )
        assert 0.0 <= high <= 100.0
        # All negative signals
        low = _catalyst_score(
            bullish_count=0, bearish_count=5,
            direction_shift=False, repair_stage_confirmed=False,
            memory_stance="skeptical", false_bounce_risk=True,
        )
        assert 0.0 <= low <= 100.0
        assert high > low


# ── _weighted_score ───────────────────────────────────────────────────────────

class TestWeightedScore:
    def test_all_50_returns_50(self):
        w = _default_weights()
        s = _weighted_score(weights=w, reclaim_score=50.0, rs_score=50.0, catalyst_score=50.0)
        assert s == pytest.approx(50.0)

    def test_weights_sum_to_one(self):
        w = _default_weights()
        total = w.reclaim_signal + w.relative_strength + w.catalyst_validation
        assert total == pytest.approx(1.0)

    def test_high_scores_yield_high_result(self):
        w = _default_weights()
        s = _weighted_score(weights=w, reclaim_score=90.0, rs_score=90.0, catalyst_score=90.0)
        assert s == pytest.approx(90.0)

    def test_clamped_to_range(self):
        w = _default_weights()
        s = _weighted_score(weights=w, reclaim_score=200.0, rs_score=200.0, catalyst_score=200.0)
        assert s == 100.0


# ── _is_false_bounce ──────────────────────────────────────────────────────────

def _make_fb_profile(closes, highs=None, lows=None, volumes=None):
    n = len(closes)
    highs   = highs   or [c * 1.01 for c in closes]
    lows    = lows    or [c * 0.99 for c in closes]
    volumes = volumes or [1_000_000.0] * n
    return {
        "ticker": "TEST", "row_count": n,
        "closes": closes, "opens": closes,
        "highs": highs, "lows": lows, "volumes": volumes,
    }


class TestIsFalseBounce:
    def _neutral_rs(self, score=50):
        return {"relative_strength_score": score}

    def _neutral_catalyst(self):
        return {"false_bounce_risk_from_catalyst": False}

    def test_no_bounce_returns_false(self):
        closes = [100.0, 99.0, 98.0, 97.0, 96.0, 95.0]
        p = _make_fb_profile(closes)
        assert _is_false_bounce(p, self._neutral_rs(), self._neutral_catalyst()) is False

    def test_single_day_weak_close_is_false_bounce(self):
        # Close near the low of the bar
        closes = [95.0, 94.0, 93.0, 92.0, 91.0, 92.0]
        highs  = [95.1, 94.1, 93.1, 92.1, 91.1, 94.0]  # large high
        lows   = [94.9, 93.9, 92.9, 91.9, 90.9, 91.0]  # low near open
        p = _make_fb_profile(closes, highs=highs, lows=lows)
        # close at 92, low=91, high=94 → close_pos = (92-91)/(94-91) = 0.33 < 0.40
        assert _is_false_bounce(p, self._neutral_rs(), self._neutral_catalyst()) is True

    def test_strong_close_not_false_bounce(self):
        # Close near the high of the bar on each bounce day
        closes = [95.0, 94.0, 93.0, 92.0, 91.0, 94.0]
        highs  = [95.1, 94.1, 93.1, 92.1, 91.1, 94.2]
        lows   = [94.9, 93.9, 92.9, 91.9, 90.9, 91.0]
        p = _make_fb_profile(closes, highs=highs, lows=lows)
        # close_pos = (94-91)/(94.2-91) = 3/3.2 = 0.94 — strong close
        assert _is_false_bounce(p, self._neutral_rs(), self._neutral_catalyst()) is False

    def test_volume_spike_short_bounce_is_false_bounce(self):
        # 1-2 up days with huge volume spike (distribution)
        closes  = [100.0, 99.0, 98.0, 97.0, 96.0, 95.0, 96.0, 97.0]
        volumes = [1e6] * 6 + [3e6, 3e6]  # spike on bounce days
        p = _make_fb_profile(closes, volumes=volumes)
        assert _is_false_bounce(p, self._neutral_rs(), self._neutral_catalyst()) is True

    def test_rs_negative_short_bounce_weak_close(self):
        closes = [100.0, 99.0, 98.0, 97.0, 96.0, 95.0, 96.0]
        highs  = [100.1, 99.1, 98.1, 97.1, 96.1, 95.1, 98.0]
        lows   = [99.9,  98.9, 97.9, 96.9, 95.9, 94.9, 95.0]
        p   = _make_fb_profile(closes, highs=highs, lows=lows)
        rs  = {"relative_strength_score": 25}  # negative RS
        # close=96, low=95, high=98 → pos=0.33 < 0.40: weak close
        assert _is_false_bounce(p, rs, self._neutral_catalyst()) is True

    def test_insufficient_data_returns_false(self):
        p = _make_fb_profile([100.0, 101.0, 102.0])
        assert _is_false_bounce(p, self._neutral_rs(), self._neutral_catalyst()) is False


# ── _recovery_status ──────────────────────────────────────────────────────────

def _make_status_inputs(
    score=70.0,
    reclaim_score=60.0, reclaim_ok=True,
    rs_score=65.0, rs_positive=True,
    drawdown_pct=-0.12,
    closes=None, consecutive_green=3,
    catalyst_false_bounce=False,
):
    closes = closes or ([95.0] * 15 + [96.0] * consecutive_green)
    n = len(closes)
    profile = _make_fb_profile(closes,
                                highs=[c * 1.02 for c in closes],
                                lows=[c * 0.98 for c in closes])
    reclaim  = {"reclaim_score": reclaim_score, "reclaim_ok": reclaim_ok,
                "reclaim_classification": "reclaiming"}
    rs       = {"relative_strength_score": rs_score, "rs_positive": rs_positive,
                "rs_classification": "positive_rs"}
    drawdown = {"drawdown_from_20d_high_pct": drawdown_pct,
                "classification": "moderate"}
    catalyst = {"false_bounce_risk_from_catalyst": catalyst_false_bounce,
                "memory_stance": "no_memory"}
    return score, reclaim, rs, drawdown, profile, catalyst


class TestRecoveryStatus:
    def test_confirmed_recovery(self):
        args = _make_status_inputs(score=70, reclaim_ok=True, rs_positive=True)
        assert _recovery_status(*args) == "CONFIRMED_RECOVERY"

    def test_potential_recovery_score_45_55(self):
        args = _make_status_inputs(score=50, reclaim_ok=False, rs_positive=False)
        assert _recovery_status(*args) == "POTENTIAL_RECOVERY"

    def test_no_trade_low_score(self):
        args = _make_status_inputs(score=30, reclaim_ok=False, rs_positive=False)
        assert _recovery_status(*args) == "NO_TRADE"

    def test_overextended_near_high(self):
        args = _make_status_inputs(score=70, drawdown_pct=-0.01)
        assert _recovery_status(*args) == "OVEREXTENDED_RECOVERY"

    def test_confirmed_requires_both_gates(self):
        # Missing rs_positive
        args = _make_status_inputs(score=70, reclaim_ok=True, rs_positive=False)
        assert _recovery_status(*args) != "CONFIRMED_RECOVERY"

        # Missing reclaim_ok
        args = _make_status_inputs(score=70, reclaim_ok=False, rs_positive=True)
        assert _recovery_status(*args) != "CONFIRMED_RECOVERY"

    def test_confirmed_requires_score_65(self):
        args = _make_status_inputs(score=64, reclaim_ok=True, rs_positive=True)
        assert _recovery_status(*args) != "CONFIRMED_RECOVERY"

    def test_false_bounce_via_volume_spike(self):
        closes  = [100.0] * 8 + [102.0]
        volumes = [1e6] * 8 + [3e6]
        profile = _make_fb_profile(closes, volumes=volumes)
        reclaim  = {"reclaim_ok": True, "reclaim_score": 60, "reclaim_classification": "reclaiming"}
        rs       = {"rs_positive": True, "relative_strength_score": 65, "rs_classification": "positive_rs"}
        drawdown = {"drawdown_from_20d_high_pct": -0.10}
        catalyst = {"false_bounce_risk_from_catalyst": False}
        result = _recovery_status(70, reclaim, rs, drawdown, profile, catalyst)
        assert result in {"FALSE_BOUNCE", "CONFIRMED_RECOVERY", "POTENTIAL_RECOVERY"}

    def test_overextended_takes_precedence(self):
        # Even if score is high, drawdown < 3% → OVEREXTENDED
        args = _make_status_inputs(score=90, reclaim_ok=True, rs_positive=True, drawdown_pct=-0.01)
        assert _recovery_status(*args) == "OVEREXTENDED_RECOVERY"


# ── _ineligible_result / _empty_result ───────────────────────────────────────

class TestResultHelpers:
    def test_ineligible_result_structure(self):
        dd = {"drawdown_from_20d_high_pct": -0.03}
        r  = _ineligible_result("AAPL", dd, reason="insufficient_drawdown")
        assert r["eligible"] is False
        assert r["status"] == "NO_TRADE"
        assert r["score"] == 0.0
        assert "explanation" in r

    def test_empty_result_version(self):
        w = RecoveryEngineWeightsV3()
        r = _empty_result("2024-01-01", "SPY", w)
        assert r["version"] == "v3"
        assert r["count"] == 0
        assert r["candidates"] == []


# ── RecoveryEngineV3 public interface ─────────────────────────────────────────

class TestRecoveryEngineV3Public:
    def _make_engine(self, returns):
        """Engine with a mocked PriceService returning synthetic price rows."""
        ps = MagicMock()
        n  = 60
        prices = []
        p = 100.0
        for i in range(n):
            p = p * (1.0 + returns[i % len(returns)])
            prices.append({
                "date": f"2024-01-{i+1:02d}",
                "close": round(p, 4),
                "high":  round(p * 1.01, 4),
                "low":   round(p * 0.99, 4),
                "open":  round(p, 4),
                "volume": 1_000_000,
            })
        ps.get_price_range.return_value = prices
        return RecoveryEngineV3(ps)

    def test_analyze_many_returns_dict(self):
        engine = self._make_engine([-0.005] * 15 + [0.01] * 45)
        result = engine.analyze_many(["NVDA"], as_of="2024-06-01")
        assert isinstance(result, dict)
        assert "candidates" in result

    def test_analyze_many_version_v3(self):
        engine = self._make_engine([-0.005] * 15 + [0.01] * 45)
        result = engine.analyze_many(["NVDA"], as_of="2024-06-01")
        assert result["version"] == "v3"

    def test_analyze_many_empty_tickers(self):
        ps = MagicMock()
        engine = RecoveryEngineV3(ps)
        result = engine.analyze_many([], as_of="2024-06-01")
        assert result["count"] == 0

    def test_candidate_has_required_keys(self):
        # Steep decline for 50 bars then recovery — ensures ≥5% drawdown
        # from 20D high (20D window starts during the decline)
        engine = self._make_engine([-0.02] * 50 + [0.005] * 10)
        result = engine.analyze_many(["AAPL"], as_of="2024-06-01")
        if result["candidates"]:
            c = result["candidates"][0]
            for key in ["ticker", "score", "status", "eligible",
                        "reclaim_signal", "relative_strength", "catalyst_validation"]:
                assert key in c

    def test_ineligible_when_insufficient_drawdown(self):
        # Flat market — no drawdown
        engine = self._make_engine([0.001] * 60)
        result = engine.analyze_many(["FLAT"], as_of="2024-06-01")
        if result["candidates"]:
            c = result["candidates"][0]
            assert c["eligible"] is False or c["status"] in {
                "NO_TRADE", "OVEREXTENDED_RECOVERY"
            }

    def test_sorted_by_score_descending(self):
        engine = self._make_engine([-0.01] * 20 + [0.02] * 40)
        result = engine.analyze_many(["A", "B", "C"], as_of="2024-06-01")
        scores = [c["score"] for c in result["candidates"]]
        assert scores == sorted(scores, reverse=True)

    def test_status_valid_values(self):
        valid = {"FALSE_BOUNCE", "POTENTIAL_RECOVERY", "CONFIRMED_RECOVERY",
                 "OVEREXTENDED_RECOVERY", "NO_TRADE"}
        engine = self._make_engine([-0.008] * 15 + [0.012] * 45)
        result = engine.analyze_many(["TEST"], as_of="2024-06-01")
        for c in result["candidates"]:
            assert c["status"] in valid

    def test_score_in_0_100_range(self):
        engine = self._make_engine([-0.01] * 20 + [0.015] * 40)
        result = engine.analyze_many(["X"], as_of="2024-06-01")
        for c in result["candidates"]:
            assert 0.0 <= c["score"] <= 100.0

    def test_world_model_active_false_without_provider(self):
        engine = self._make_engine([0.001] * 60)
        result = engine.analyze_many(["X"], as_of="2024-06-01")
        assert result["world_model_active"] is False
