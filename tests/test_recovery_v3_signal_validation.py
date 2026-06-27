"""Tests for recovery_v3_signal_validation.py.

Tests cover pure functions only — no yfinance, no PriceService, no network calls.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
spec = importlib.util.spec_from_file_location(
    "recovery_v3_signal_validation",
    str(ROOT / "scripts" / "recovery_v3_signal_validation.py"),
)
mod = importlib.util.module_from_spec(spec)
sys.modules["recovery_v3_signal_validation"] = mod
spec.loader.exec_module(mod)

compute_cr_precision       = mod.compute_cr_precision
compute_fb_precision       = mod.compute_fb_precision
compute_potential_stats    = mod.compute_potential_stats
compute_overextended_stats = mod.compute_overextended_stats
compute_score_monotonicity = mod.compute_score_monotonicity
compute_signal_deciles     = mod.compute_signal_deciles
compare_to_v2_baseline     = mod.compare_to_v2_baseline
build_validation_report    = mod.build_validation_report
build_verdict              = mod.build_verdict
_count_by_status           = mod._count_by_status
_mean                      = mod._mean
_r                         = mod._r
MIN_CR_ROWS                = mod.MIN_CR_ROWS
MIN_FB_ROWS                = mod.MIN_FB_ROWS
CONFIRMED_PRECISION_GATE   = mod.CONFIRMED_PRECISION_GATE
FB_PRECISION_GATE          = mod.FB_PRECISION_GATE


# ── Fixtures ──────────────────────────────────────────────────────────────────

def _row(
    status="CONFIRMED_RECOVERY",
    score=70.0,
    reclaim_score=60.0,
    rs_score=65.0,
    catalyst_score=50.0,
    reclaim_ok=True,
    rs_positive=True,
    f3=0.02,
    f1=0.01,
    f5=0.03,
    alpha=0.005,
    gap_closure_pct=0.20,
    rs_excess=0.03,
    origin="panic",
    ticker="AAAA",
    date="2024-01-01",
):
    return {
        "ticker":                 ticker,
        "date":                   date,
        "status":                 status,
        "score":                  score,
        "reclaim_score":          reclaim_score,
        "rs_score":               rs_score,
        "catalyst_score":         catalyst_score,
        "reclaim_ok":             reclaim_ok,
        "rs_positive":            rs_positive,
        "reclaim_classification": "reclaiming",
        "rs_classification":      "positive_rs",
        "gap_closure_pct":        gap_closure_pct,
        "rs_excess_since_trough": rs_excess,
        "decline_origin":         origin,
        "decline_source":         "ohlcv_inferred",
        "future_1d_return":       f1,
        "future_3d_return":       f3,
        "future_5d_return":       f5,
        "future_3d_alpha":        alpha,
    }


def _cr_rows(n=25, precision=0.70):
    rows = []
    for i in range(n):
        ret = 0.02 if i < int(n * precision) else -0.02
        rows.append(_row(status="CONFIRMED_RECOVERY", f3=ret))
    return rows


def _fb_rows(n=20, decline_rate=0.70):
    rows = []
    for i in range(n):
        ret = -0.02 if i < int(n * decline_rate) else 0.02
        rows.append(_row(status="FALSE_BOUNCE", score=30.0, f3=ret))
    return rows


def _monotonic_rows(n_per_bucket=8):
    """Rows where up_rate increases with score — perfectly monotonic."""
    rows = []
    for bucket_i, (lo, hi) in enumerate(mod.SCORE_BUCKETS_ACTIVE):
        score = (lo + hi) / 2 if hi < 101 else 90.0
        # Each higher bucket has more up rows
        up_frac = 0.30 + bucket_i * 0.15
        for j in range(n_per_bucket):
            ret = 0.02 if j < int(n_per_bucket * up_frac) else -0.02
            rows.append(_row(
                status="CONFIRMED_RECOVERY" if score >= 65 else "POTENTIAL_RECOVERY",
                score=score, f3=ret,
            ))
    return rows


def _full_rows():
    return _cr_rows(25, 0.70) + _fb_rows(20, 0.70)


# ── Helpers ───────────────────────────────────────────────────────────────────

class TestHelpers:
    def test_mean_basic(self):
        assert _mean([1.0, 2.0, 3.0]) == 2.0

    def test_mean_empty(self):
        assert _mean([]) is None

    def test_mean_filters_none(self):
        assert _mean([1.0, None, 3.0]) == 2.0

    def test_r_rounds(self):
        assert _r(1.234567) == 1.2346

    def test_r_none(self):
        assert _r(None) is None


# ── compute_cr_precision ──────────────────────────────────────────────────────

class TestComputeCrPrecision:
    def test_basic_precision(self):
        rows = _cr_rows(n=25, precision=0.80)
        r = compute_cr_precision(rows)
        assert r["up_rate_3d"] == pytest.approx(0.80, abs=0.05)

    def test_count_matches(self):
        rows = _cr_rows(n=25)
        r = compute_cr_precision(rows)
        assert r["count"] == 25

    def test_passes_gate_above_60(self):
        rows = _cr_rows(n=25, precision=0.70)
        r = compute_cr_precision(rows)
        assert r["passes_gate"] is True

    def test_fails_gate_below_60(self):
        rows = _cr_rows(n=25, precision=0.50)
        r = compute_cr_precision(rows)
        assert r["passes_gate"] is False

    def test_sample_inadequate_below_min(self):
        rows = _cr_rows(n=MIN_CR_ROWS - 1, precision=0.80)
        r = compute_cr_precision(rows)
        assert r["passes_gate"] is False
        assert r["sample_adequate"] is False

    def test_sample_adequate_at_min(self):
        rows = _cr_rows(n=MIN_CR_ROWS, precision=0.70)
        r = compute_cr_precision(rows)
        assert r["sample_adequate"] is True

    def test_empty_rows(self):
        r = compute_cr_precision([])
        assert r["count"] == 0
        assert r["up_rate_3d"] is None
        assert r["passes_gate"] is False

    def test_non_cr_rows_ignored(self):
        rows = _cr_rows(n=25, precision=0.70) + _fb_rows(n=10)
        r = compute_cr_precision(rows)
        assert r["count"] == 25

    def test_avg_return_present(self):
        rows = _cr_rows(n=25)
        r = compute_cr_precision(rows)
        assert r["avg_return_3d"] is not None

    def test_gate_threshold_present(self):
        r = compute_cr_precision([])
        assert r["gate_threshold"] == CONFIRMED_PRECISION_GATE


# ── compute_fb_precision ──────────────────────────────────────────────────────

class TestComputeFbPrecision:
    def test_basic_decline_rate(self):
        rows = _fb_rows(n=20, decline_rate=0.75)
        r = compute_fb_precision(rows)
        assert r["continued_decline_rate_3d"] == pytest.approx(0.75, abs=0.06)

    def test_count_matches(self):
        rows = _fb_rows(n=20)
        r = compute_fb_precision(rows)
        assert r["count"] == 20

    def test_passes_gate_above_60(self):
        rows = _fb_rows(n=20, decline_rate=0.75)
        r = compute_fb_precision(rows)
        assert r["passes_gate"] is True

    def test_fails_gate_below_60(self):
        rows = _fb_rows(n=20, decline_rate=0.45)
        r = compute_fb_precision(rows)
        assert r["passes_gate"] is False

    def test_sample_inadequate_below_min(self):
        rows = _fb_rows(n=MIN_FB_ROWS - 1, decline_rate=0.75)
        r = compute_fb_precision(rows)
        assert r["passes_gate"] is False
        assert r["sample_adequate"] is False

    def test_empty_rows(self):
        r = compute_fb_precision([])
        assert r["count"] == 0
        assert r["continued_decline_rate_3d"] is None
        assert r["passes_gate"] is False

    def test_all_positive_returns_zero_decline_rate(self):
        rows = [_row(status="FALSE_BOUNCE", f3=0.03) for _ in range(20)]
        r = compute_fb_precision(rows)
        assert r["continued_decline_rate_3d"] == 0.0

    def test_all_negative_returns_full_decline_rate(self):
        rows = [_row(status="FALSE_BOUNCE", f3=-0.03) for _ in range(20)]
        r = compute_fb_precision(rows)
        assert r["continued_decline_rate_3d"] == 1.0


# ── compute_potential_stats ───────────────────────────────────────────────────

class TestComputePotentialStats:
    def test_counts_potential_only(self):
        rows = [
            _row(status="POTENTIAL_RECOVERY", f3=0.01),
            _row(status="CONFIRMED_RECOVERY", f3=0.02),
        ]
        r = compute_potential_stats(rows)
        assert r["count"] == 1

    def test_empty(self):
        r = compute_potential_stats([])
        assert r["count"] == 0
        assert r["up_rate_3d"] is None

    def test_up_rate_between_0_and_1(self):
        rows = [_row(status="POTENTIAL_RECOVERY", f3=0.01 if i < 5 else -0.01)
                for i in range(10)]
        r = compute_potential_stats(rows)
        assert 0.0 <= r["up_rate_3d"] <= 1.0


# ── compute_overextended_stats ────────────────────────────────────────────────

class TestComputeOverextendedStats:
    def test_counts_oe_only(self):
        rows = [
            _row(status="OVEREXTENDED_RECOVERY", f3=0.005),
            _row(status="CONFIRMED_RECOVERY", f3=0.02),
        ]
        r = compute_overextended_stats(rows)
        assert r["count"] == 1

    def test_empty(self):
        r = compute_overextended_stats([])
        assert r["count"] == 0


# ── compute_score_monotonicity ────────────────────────────────────────────────

class TestComputeScoreMonotonicity:
    def test_perfectly_monotonic(self):
        rows = _monotonic_rows(n_per_bucket=10)
        r = compute_score_monotonicity(rows)
        assert r["monotonicity_score"] >= 0.80

    def test_below_45_excluded(self):
        low_score = [_row(status="FALSE_BOUNCE", score=20.0, f3=-0.02) for _ in range(10)]
        high_score = _monotonic_rows(5)
        r = compute_score_monotonicity(low_score + high_score)
        # Low-score rows should not appear in buckets
        for lo, hi in mod.SCORE_BUCKETS_ACTIVE:
            label = f"{lo}-{hi if hi < 101 else '+'}"
            bucket = r["buckets"].get(label, {})
            if lo < 45:
                assert bucket.get("count", 0) == 0

    def test_monotonicity_score_between_0_and_1(self):
        rows = _full_rows()
        r = compute_score_monotonicity(rows)
        assert 0.0 <= r["monotonicity_score"] <= 1.0

    def test_v2_baseline_present(self):
        rows = _full_rows()
        r = compute_score_monotonicity(rows)
        assert "v2_monotonicity" in r
        assert r["v2_monotonicity"] == pytest.approx(3 / 7, rel=1e-4)

    def test_improvement_vs_v2_signed(self):
        rows = _full_rows()
        r = compute_score_monotonicity(rows)
        assert r["improvement_vs_v2"] == pytest.approx(
            r["monotonicity_score"] - 3 / 7, abs=1e-4
        )

    def test_bucket_keys_present(self):
        rows = _monotonic_rows(5)
        r = compute_score_monotonicity(rows)
        for lo, hi in mod.SCORE_BUCKETS_ACTIVE:
            label = f"{lo}-{hi if hi < 101 else '+'}"
            assert label in r["buckets"]

    def test_empty_rows(self):
        r = compute_score_monotonicity([])
        assert r["monotonicity_score"] == 0.0

    def test_up_rates_align_with_buckets(self):
        rows = _monotonic_rows(10)
        r = compute_score_monotonicity(rows)
        # Each up_rate in the list should correspond to a reliable bucket
        assert len(r["up_rates"]) >= 1


# ── compute_signal_deciles ────────────────────────────────────────────────────

class TestComputeSignalDeciles:
    def _score_rows(self, signal_key, n_per_bucket=5):
        rows = []
        for i, (lo, hi) in enumerate(mod.SIGNAL_BUCKETS):
            score = (lo + hi) / 2
            up_frac = 0.30 + i * 0.15
            for j in range(n_per_bucket):
                ret = 0.02 if j < int(n_per_bucket * up_frac) else -0.02
                rows.append(_row(**{signal_key: score, "f3": ret}))
        return rows

    def test_reclaim_deciles_structure(self):
        rows = self._score_rows("reclaim_score")
        r = compute_signal_deciles(rows, "reclaim")
        assert r["signal"] == "reclaim"
        assert "buckets" in r
        assert "monotonicity_score" in r

    def test_rs_deciles_structure(self):
        rows = self._score_rows("rs_score")
        r = compute_signal_deciles(rows, "rs")
        assert r["signal"] == "rs"

    def test_invalid_signal_raises(self):
        with pytest.raises(AssertionError):
            compute_signal_deciles([], "repair_signal")

    def test_bucket_keys_present(self):
        rows = self._score_rows("reclaim_score")
        r = compute_signal_deciles(rows, "reclaim")
        for lo, hi in mod.SIGNAL_BUCKETS:
            assert f"{lo}-{hi}" in r["buckets"]

    def test_monotonicity_range(self):
        rows = self._score_rows("rs_score", n_per_bucket=8)
        r = compute_signal_deciles(rows, "rs")
        assert 0.0 <= r["monotonicity_score"] <= 1.0

    def test_empty_rows(self):
        r = compute_signal_deciles([], "reclaim")
        assert all(
            r["buckets"][f"{lo}-{hi}"].get("count", 0) == 0
            for lo, hi in mod.SIGNAL_BUCKETS
        )

    def test_up_rate_between_0_and_1(self):
        rows = self._score_rows("reclaim_score", 10)
        r = compute_signal_deciles(rows, "reclaim")
        for bucket in r["buckets"].values():
            if bucket.get("count", 0) > 0:
                assert 0.0 <= bucket["up_rate_3d"] <= 1.0


# ── compare_to_v2_baseline ────────────────────────────────────────────────────

class TestCompareToV2Baseline:
    def test_uses_fallback_when_no_csv(self):
        rows = _cr_rows(n=30, precision=0.70)
        r = compare_to_v2_baseline(rows, v2_csv_path=None)
        assert r["v2_source"] == "hardcoded_fallback"
        assert r["v2_cr_precision"] == pytest.approx(0.383, abs=0.01)

    def test_v3_precision_computed(self):
        rows = _cr_rows(n=30, precision=0.70)
        r = compare_to_v2_baseline(rows, v2_csv_path=None)
        assert r["v3_cr_precision"] == pytest.approx(0.70, abs=0.05)
        assert r["v3_cr_count"] == 30

    def test_lift_is_difference(self):
        rows = _cr_rows(n=30, precision=0.70)
        r = compare_to_v2_baseline(rows, v2_csv_path=None)
        assert r["precision_lift"] == pytest.approx(
            r["v3_cr_precision"] - r["v2_cr_precision"], abs=1e-5
        )

    def test_exceeds_v2_flag_true(self):
        rows = _cr_rows(n=30, precision=0.70)
        r = compare_to_v2_baseline(rows, v2_csv_path=None)
        assert r["v3_exceeds_v2"] is True

    def test_exceeds_v2_flag_false_when_worse(self):
        rows = _cr_rows(n=30, precision=0.20)
        r = compare_to_v2_baseline(rows, v2_csv_path=None)
        assert r["v3_exceeds_v2"] is False

    def test_meets_60pct_gate_true(self):
        rows = _cr_rows(n=30, precision=0.70)
        r = compare_to_v2_baseline(rows, v2_csv_path=None)
        assert r["v3_meets_60pct_gate"] is True

    def test_meets_60pct_gate_false(self):
        rows = _cr_rows(n=30, precision=0.50)
        r = compare_to_v2_baseline(rows, v2_csv_path=None)
        assert r["v3_meets_60pct_gate"] is False

    def test_nonexistent_csv_falls_back(self, tmp_path):
        path = tmp_path / "nonexistent.csv"
        rows = _cr_rows(n=30, precision=0.70)
        r = compare_to_v2_baseline(rows, v2_csv_path=path)
        assert r["v2_source"] == "hardcoded_fallback"

    def test_empty_v3_rows(self):
        r = compare_to_v2_baseline([], v2_csv_path=None)
        assert r["v3_cr_precision"] is None
        assert r["v3_cr_count"] == 0


# ── build_validation_report ───────────────────────────────────────────────────

class TestBuildValidationReport:
    def test_required_top_level_keys(self):
        rows = _full_rows()
        report = build_validation_report(rows)
        for key in [
            "total_rows", "status_counts", "confirmed_recovery",
            "false_bounce", "potential_recovery", "overextended_recovery",
            "score_monotonicity", "reclaim_signal_deciles", "rs_signal_deciles",
            "v2_comparison", "verdict",
        ]:
            assert key in report

    def test_total_rows_correct(self):
        rows = _full_rows()
        report = build_validation_report(rows)
        assert report["total_rows"] == len(rows)

    def test_verdict_populated(self):
        rows = _full_rows()
        report = build_validation_report(rows)
        assert report["verdict"]["verdict"] in {
            "PASS", "PARTIAL_CR", "PARTIAL_FB", "FAIL", "SAMPLE_LIMITED"
        }

    def test_empty_rows_does_not_crash(self):
        report = build_validation_report([])
        assert report["total_rows"] == 0

    def test_all_signals_in_deciles(self):
        rows = _full_rows()
        report = build_validation_report(rows)
        assert "buckets" in report["reclaim_signal_deciles"]
        assert "buckets" in report["rs_signal_deciles"]


# ── build_verdict ─────────────────────────────────────────────────────────────

class TestBuildVerdict:
    def _make_report(self, cr_prec, fb_prec, cr_n=25, fb_n=20):
        cr_adequate = cr_n >= MIN_CR_ROWS
        fb_adequate = fb_n >= MIN_FB_ROWS
        return {
            "confirmed_recovery": {
                "up_rate_3d":      cr_prec,
                "count":           cr_n,
                "passes_gate":     cr_prec is not None and cr_prec > CONFIRMED_PRECISION_GATE and cr_adequate,
                "sample_adequate": cr_adequate,
            },
            "false_bounce": {
                "continued_decline_rate_3d": fb_prec,
                "count":           fb_n,
                "passes_gate":     fb_prec is not None and fb_prec > FB_PRECISION_GATE and fb_adequate,
                "sample_adequate": fb_adequate,
            },
        }

    def test_pass_when_both_pass(self):
        report = self._make_report(0.70, 0.70)
        v = build_verdict(report)
        assert v["verdict"] == "PASS"
        assert v["proceed_to_next_layer"] is True

    def test_partial_cr_when_only_cr_passes(self):
        report = self._make_report(0.70, 0.45)
        v = build_verdict(report)
        assert v["verdict"] == "PARTIAL_CR"
        assert v["proceed_to_next_layer"] is False

    def test_partial_fb_when_only_fb_passes(self):
        report = self._make_report(0.45, 0.70)
        v = build_verdict(report)
        assert v["verdict"] == "PARTIAL_FB"
        assert v["proceed_to_next_layer"] is False

    def test_fail_when_neither_passes(self):
        report = self._make_report(0.45, 0.45)
        v = build_verdict(report)
        assert v["verdict"] == "FAIL"
        assert v["proceed_to_next_layer"] is False

    def test_sample_limited_when_cr_small(self):
        report = self._make_report(0.70, 0.70, cr_n=MIN_CR_ROWS - 1)
        v = build_verdict(report)
        assert v["verdict"] == "SAMPLE_LIMITED"
        assert v["proceed_to_next_layer"] is False

    def test_sample_limited_when_fb_small(self):
        report = self._make_report(0.70, 0.70, fb_n=MIN_FB_ROWS - 1)
        v = build_verdict(report)
        assert v["verdict"] == "SAMPLE_LIMITED"

    def test_message_non_empty(self):
        report = self._make_report(0.70, 0.70)
        v = build_verdict(report)
        assert isinstance(v["message"], str)
        assert len(v["message"]) > 10

    def test_required_keys_present(self):
        report = self._make_report(0.70, 0.70)
        v = build_verdict(report)
        for key in [
            "verdict", "proceed_to_next_layer", "cr_passes",
            "fb_passes", "cr_adequate", "fb_adequate", "message",
        ]:
            assert key in v

    def test_exactly_60pct_cr_fails_gate(self):
        # Gate is strictly > 60%, so exactly 60% should fail
        report = self._make_report(0.60, 0.70)
        v = build_verdict(report)
        assert v["cr_passes"] is False

    def test_above_60pct_passes(self):
        report = self._make_report(0.601, 0.70)
        v = build_verdict(report)
        assert v["cr_passes"] is True


# ── _count_by_status ──────────────────────────────────────────────────────────

class TestCountByStatus:
    def test_counts_each_status(self):
        rows = (
            [_row(status="CONFIRMED_RECOVERY")] * 3
            + [_row(status="FALSE_BOUNCE")] * 2
            + [_row(status="POTENTIAL_RECOVERY")] * 1
        )
        counts = _count_by_status(rows)
        assert counts["CONFIRMED_RECOVERY"] == 3
        assert counts["FALSE_BOUNCE"] == 2
        assert counts["POTENTIAL_RECOVERY"] == 1

    def test_empty_rows(self):
        assert _count_by_status([]) == {}
