from __future__ import annotations

import pathlib
import tempfile

from mypeice.agents.investment.outcome_calibrator import OutcomeCalibrator
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_store import WorldModelStore


def _wm_with_outcomes() -> WorldModelStore:
    db_path = pathlib.Path(tempfile.mkdtemp()) / "t.db"
    wm = WorldModelStore(store=InvestmentStore(db_path=db_path))
    for ticker, stage, decision, stage_now, delta, judgment_correct, pnl in [
        ("NVDA", "anticipation", "add", "confirmation", 5.0, True, 5.0),
        ("AAPL", "anticipation", "add", "confirmation", 3.0, True, 3.0),
        ("MSFT", "anticipation", "add", "repair", -2.0, False, -2.0),
        ("TSLA", "neutral", "hold_watch", "neutral", 1.5, None, None),
    ]:
        analysis_id = wm.save_analysis(
            ticker=ticker,
            as_of="2026-06-02",
            stage=stage,
            confidence=0.7,
            decision=decision,
            dominant_drivers=[],
            probes={},
            holding_horizon="swing_core",
            portfolio_role="core",
        )
        wm.save_outcome(
            analysis_id=analysis_id,
            evaluated_at="2026-06-03",
            stage_then=stage,
            stage_now=stage_now,
            outcome="confirmed" if stage_now not in {"repair", "exhaustion"} else "invalidated",
            delta_price_pct=delta,
            notes="",
            event_judgment_correct=judgment_correct,
            pnl_if_acted=pnl,
            invalidator_triggered=None,
        )
    return wm


def test_overall_accuracy_returns_required_keys() -> None:
    calibrator = OutcomeCalibrator(_wm_with_outcomes())
    result = calibrator.overall_accuracy(days_back=30)
    assert "n_total" in result
    assert "n_with_judgment" in result
    assert "n_correct_direction" in result
    assert "accuracy_pct" in result


def test_overall_accuracy_values() -> None:
    calibrator = OutcomeCalibrator(_wm_with_outcomes())
    result = calibrator.overall_accuracy(days_back=30)
    assert result["n_total"] >= 4
    assert result["n_with_judgment"] == 3
    assert result["n_correct_direction"] == 2
    assert abs(result["accuracy_pct"] - 66.67) < 1.0


def test_stats_by_decision_returns_list() -> None:
    calibrator = OutcomeCalibrator(_wm_with_outcomes())
    stats = calibrator.stats_by_decision(days_back=30)
    assert isinstance(stats, list)
    assert len(stats) >= 1
    for row in stats:
        assert "decision" in row
        assert "n_total" in row
        assert "avg_pnl" in row
        assert "win_rate_pct" in row


def test_stats_by_decision_add_positive_pnl() -> None:
    calibrator = OutcomeCalibrator(_wm_with_outcomes())
    stats = calibrator.stats_by_decision(days_back=30)
    add_row = next((row for row in stats if row["decision"] == "add"), None)
    assert add_row is not None
    assert add_row["n_total"] >= 3
    assert add_row["avg_pnl"] is not None
    assert add_row["avg_pnl"] > 0
