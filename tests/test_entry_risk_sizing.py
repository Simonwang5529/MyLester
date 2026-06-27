from __future__ import annotations

import pandas as pd
import pytest

from mypeice.agents.investment.shadow_live.entry_risk_sizing import (
    annotate_entry_risk_rows,
    risk_sized_position_pct,
    stop_distance_pct,
)


# ---------------------------------------------------------------------------
# stop_distance_pct
# ---------------------------------------------------------------------------


def test_stop_distance_pct_basic_long():
    assert stop_distance_pct({"entry_price": 100.0, "stop_price": 90.0}) == pytest.approx(0.10)


def test_stop_distance_pct_missing_stop_returns_none():
    assert stop_distance_pct({"entry_price": 100.0}) is None
    assert stop_distance_pct({"entry_price": 100.0, "stop_price": None}) is None


def test_stop_distance_pct_invalid_stop_above_entry_returns_none():
    assert stop_distance_pct({"entry_price": 100.0, "stop_price": 110.0}) is None
    assert stop_distance_pct({"entry_price": 100.0, "stop_price": 100.0}) is None
    assert stop_distance_pct({"entry_price": 100.0, "stop_price": 0.0}) is None


# ---------------------------------------------------------------------------
# risk_sized_position_pct
# ---------------------------------------------------------------------------


def test_risk_sized_position_pct_reduces_for_wide_stop():
    # base 0.20, stop distance 0.10, budget 0.006 -> 0.006/0.10 = 0.06
    assert risk_sized_position_pct(0.20, 0.10, 0.006) == pytest.approx(0.06)


def test_risk_sized_position_pct_capped_at_base_for_tight_stop():
    # base 0.15, stop distance 0.03, budget 0.006 -> 0.006/0.03 = 0.20 -> capped 0.15
    assert risk_sized_position_pct(0.15, 0.03, 0.006) == pytest.approx(0.15)


def test_risk_sized_position_pct_missing_stop_returns_base():
    assert risk_sized_position_pct(0.20, None, 0.006) == pytest.approx(0.20)


def test_risk_sized_position_pct_clamps_to_min_when_positive_and_below_min():
    # very wide stop -> tiny size, clamped up to min_position_pct
    sized = risk_sized_position_pct(0.20, 0.50, 0.006, min_position_pct=0.02)
    assert sized == pytest.approx(0.02)


# ---------------------------------------------------------------------------
# annotate_entry_risk_rows
# ---------------------------------------------------------------------------


def _candidate(**overrides):
    base = {
        "ticker": "TST",
        "initial_probe_eligible": True,
        "signal_state": "ACTIONABLE_SMALL_TRADE",
        "deployment_class": "CORE_DEPLOYABLE",
        "entry_price": 100.0,
        "stop_price": 95.0,
    }
    base.update(overrides)
    return base


def _flat_history(price: float = 100.0, days: int = 20) -> pd.DataFrame:
    idx = pd.date_range("2026-05-01 09:30", periods=days * 13, freq="30min", tz="UTC")
    return pd.DataFrame(
        {
            "high": [price * 1.001] * len(idx),
            "low": [price * 0.999] * len(idx),
            "close": [price] * len(idx),
        },
        index=idx,
    )


def test_annotate_marks_entry_candidate_observed():
    rows = [_candidate()]
    out, summary = annotate_entry_risk_rows(
        rows,
        histories={},
        as_of="2026-05-22",
        base_core_pct=0.20,
        base_extended_pct=0.15,
        risk_budget_pct=0.006,
        high_vol_stop_distance_pct=0.10,
        high_vol_atr_pct=0.06,
        materialize_sizing=False,
    )
    assert out[0]["entry_risk_observed"] is True
    assert out[0]["entry_risk_stop_distance_pct"] == pytest.approx(0.05)
    assert summary["observed_count"] == 1


def test_annotate_skips_non_entry_rows():
    rows = [{"ticker": "EXIT", "execution_tier": "exit", "entry_price": 100.0, "stop_price": 90.0}]
    out, summary = annotate_entry_risk_rows(
        rows,
        histories={},
        as_of="2026-05-22",
        base_core_pct=0.20,
        base_extended_pct=0.15,
        risk_budget_pct=0.006,
        high_vol_stop_distance_pct=0.10,
        high_vol_atr_pct=0.06,
        materialize_sizing=False,
    )
    assert "entry_risk_observed" not in out[0]
    assert summary["observed_count"] == 0


def test_annotate_high_volatility_by_stop_distance():
    rows = [_candidate(entry_price=100.0, stop_price=85.0)]  # 0.15 distance
    out, _ = annotate_entry_risk_rows(
        rows,
        histories={},
        as_of="2026-05-22",
        base_core_pct=0.20,
        base_extended_pct=0.15,
        risk_budget_pct=0.006,
        high_vol_stop_distance_pct=0.10,
        high_vol_atr_pct=0.06,
        materialize_sizing=False,
    )
    assert out[0]["entry_risk_high_volatility"] is True
    assert any("stop_distance" in reason for reason in out[0]["entry_risk_reasons"])


def test_annotate_high_volatility_by_gap():
    rows = [_candidate(entry_gap_pct=0.05)]
    out, _ = annotate_entry_risk_rows(
        rows,
        histories={},
        as_of="2026-05-22",
        base_core_pct=0.20,
        base_extended_pct=0.15,
        risk_budget_pct=0.006,
        high_vol_stop_distance_pct=0.10,
        high_vol_atr_pct=0.06,
        materialize_sizing=False,
    )
    assert out[0]["entry_risk_high_volatility"] is True
    assert any("gap" in reason for reason in out[0]["entry_risk_reasons"])


def test_annotate_missing_stop_sets_flag_and_no_materialized_size():
    rows = [_candidate(stop_price=None)]
    out, summary = annotate_entry_risk_rows(
        rows,
        histories={},
        as_of="2026-05-22",
        base_core_pct=0.20,
        base_extended_pct=0.15,
        risk_budget_pct=0.006,
        high_vol_stop_distance_pct=0.10,
        high_vol_atr_pct=0.06,
        materialize_sizing=True,
    )
    assert out[0]["entry_risk_missing_stop"] is True
    # cannot size without a stop -> no override written, observed pct falls back to base
    assert "entry_risk_position_pct" not in out[0]
    assert out[0]["entry_risk_position_pct_observed"] == pytest.approx(0.20)
    assert summary["missing_stop_count"] == 1


def test_annotate_materializes_sizing_override():
    rows = [_candidate(entry_price=100.0, stop_price=90.0)]  # 0.10 distance -> 0.06 sized
    out, summary = annotate_entry_risk_rows(
        rows,
        histories={},
        as_of="2026-05-22",
        base_core_pct=0.20,
        base_extended_pct=0.15,
        risk_budget_pct=0.006,
        high_vol_stop_distance_pct=0.10,
        high_vol_atr_pct=0.06,
        materialize_sizing=True,
    )
    assert out[0]["entry_risk_position_pct"] == pytest.approx(0.06)
    assert out[0]["entry_risk_position_pct_materialized"] == pytest.approx(0.06)
    assert summary["materialized_count"] == 1


def test_annotate_extended_uses_extended_base_pct():
    rows = [_candidate(deployment_class="EXTENDED_ALPHA_QUALIFIED", stop_price=98.0)]  # tight stop
    out, _ = annotate_entry_risk_rows(
        rows,
        histories={},
        as_of="2026-05-22",
        base_core_pct=0.20,
        base_extended_pct=0.15,
        risk_budget_pct=0.006,
        high_vol_stop_distance_pct=0.10,
        high_vol_atr_pct=0.06,
        materialize_sizing=True,
    )
    # tight 0.02 stop -> sized 0.30 capped to extended base 0.15
    assert out[0]["entry_risk_position_pct"] == pytest.approx(0.15)


def test_annotate_high_volatility_by_atr_from_history():
    # day range ~12% -> atr_pct above 0.06 threshold
    idx = pd.date_range("2026-05-01 09:30", periods=20 * 13, freq="30min", tz="UTC")
    highs, lows, closes = [], [], []
    for d in range(20):
        for _ in range(13):
            highs.append(106.0)
            lows.append(94.0)
            closes.append(100.0)
    hist = pd.DataFrame({"high": highs, "low": lows, "close": closes}, index=idx)
    rows = [_candidate(stop_price=99.0)]  # tight stop so only ATR triggers
    out, _ = annotate_entry_risk_rows(
        rows,
        histories={"TST": hist},
        as_of="2026-05-25",
        base_core_pct=0.20,
        base_extended_pct=0.15,
        risk_budget_pct=0.006,
        high_vol_stop_distance_pct=0.10,
        high_vol_atr_pct=0.06,
        materialize_sizing=False,
    )
    assert out[0]["entry_risk_atr_pct"] is not None
    assert out[0]["entry_risk_atr_pct"] >= 0.06
    assert out[0]["entry_risk_high_volatility"] is True
    assert any("atr" in reason for reason in out[0]["entry_risk_reasons"])
