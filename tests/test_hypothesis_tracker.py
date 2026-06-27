from __future__ import annotations
import pathlib, tempfile
from mypeice.agents.investment.hypothesis_tracker import HypothesisTracker


def _tracker() -> HypothesisTracker:
    d = tempfile.mkdtemp()
    return HypothesisTracker(db_path=pathlib.Path(d) / "hyp.db")


def test_create_hypothesis_returns_id() -> None:
    t = _tracker()
    hyp_id = t.create_hypothesis(
        as_of="2026-06-04",
        title="AI rotating internally: infra → platform",
        thesis="AVGO's reset is company-specific; NVDA/META/MSFT should absorb "
               "capital that exits AVGO.",
        affected_tickers=["AVGO", "NVDA", "META", "MSFT"],
        linked_fact_ids=["abc123"],
        linked_event_ids=[],
        evidence={"AVGO": -14.0, "NVDA": 0.2},
        expected_window_days=5,
        expected_direction="outperform",
        confidence="moderate",
        invalidators=["AVGO fully recovers RS in 2 sessions",
                      "NVDA breaks down with semis"],
        created_by="weekly_plan",
    )
    assert isinstance(hyp_id, str) and len(hyp_id) == 16


def test_get_active_hypotheses_returns_created_hypothesis() -> None:
    t = _tracker()
    t.create_hypothesis(
        as_of="2026-06-04",
        title="Software holding leadership",
        thesis="IGV stayed flat while SMH fell 3%; software demand resilient.",
        affected_tickers=["IGV", "SMH"],
        linked_fact_ids=[],
        linked_event_ids=[],
        evidence={},
        expected_window_days=5,
        expected_direction="outperform",
        confidence="high",
        invalidators=["IGV sells off > 3% on volume"],
        created_by="event_compression",
    )
    active = t.get_active_hypotheses()
    assert len(active) == 1
    assert active[0]["status"] == "active"
    assert "IGV" in active[0]["affected_tickers"]


def test_update_hypothesis_status() -> None:
    t = _tracker()
    hyp_id = t.create_hypothesis(
        as_of="2026-06-04",
        title="Test hypothesis",
        thesis="Test",
        affected_tickers=["AAPL"],
        linked_fact_ids=[],
        linked_event_ids=[],
        evidence={},
        expected_window_days=5,
        expected_direction="outperform",
        confidence="low",
        invalidators=[],
        created_by="test",
    )
    t.update_hypothesis_status(hyp_id, status="confirmed")
    hyps = t.get_active_hypotheses()
    assert len(hyps) == 0
    all_hyps = t.list_hypotheses(status="confirmed")
    assert any(h["id"] == hyp_id for h in all_hyps)


def test_save_hypothesis_outcome() -> None:
    t = _tracker()
    hyp_id = t.create_hypothesis(
        as_of="2026-06-04",
        title="NVDA outperforms AVGO",
        thesis="Internal AI rotation",
        affected_tickers=["NVDA", "AVGO"],
        linked_fact_ids=[],
        linked_event_ids=[],
        evidence={},
        expected_window_days=5,
        expected_direction="outperform",
        confidence="moderate",
        invalidators=[],
        created_by="test",
    )
    t.save_hypothesis_outcome(
        hypothesis_id=hyp_id,
        evaluated_at="2026-06-09",
        horizon_days=5,
        result="confirmed",
        price_evidence={"NVDA": 2.1, "AVGO": -3.4},
        rs_evidence={"NVDA": "strong", "AVGO": "rejected"},
        invalidator_triggered=False,
        conclusion="NVDA outperformed AVGO by 5.5ppt over 5 days as expected.",
    )
    outcomes = t.get_outcomes_for_hypothesis(hyp_id)
    assert len(outcomes) == 1
    assert outcomes[0]["result"] == "confirmed"


def test_pending_outcome_does_not_block_re_evaluation() -> None:
    t = _tracker()
    hyp_id = t.create_hypothesis(
        as_of="2026-05-28",
        title="Re-eval test",
        thesis="Should be re-evaluated after pending",
        affected_tickers=["AAPL"],
        linked_fact_ids=[],
        linked_event_ids=[],
        evidence={},
        expected_window_days=5,
        expected_direction="outperform",
        confidence="low",
        invalidators=[],
        created_by="test",
    )
    # Save a pending outcome (price data unavailable)
    t.save_hypothesis_outcome(
        hypothesis_id=hyp_id,
        evaluated_at="2026-06-02",
        horizon_days=5,
        result="pending",
        price_evidence={},
        rs_evidence={},
        invalidator_triggered=False,
        conclusion="Price data unavailable.",
    )
    # Should still appear as unevaluated — pending doesn't count as resolved
    unevaluated = t.get_unevaluated_hypotheses(horizon_days=5, before_date="2026-06-04")
    assert any(h["id"] == hyp_id for h in unevaluated)


def test_ten_day_horizon_waits_ten_days_not_expected_window() -> None:
    t = _tracker()
    hyp_id = t.create_hypothesis(
        as_of="2026-06-01",
        title="Ten day horizon",
        thesis="Should not evaluate 10d on day 5",
        affected_tickers=["NVDA"],
        linked_fact_ids=[],
        linked_event_ids=[],
        evidence={},
        expected_window_days=5,
        expected_direction="outperform",
        confidence="low",
        invalidators=[],
        created_by="test",
    )
    early = t.get_unevaluated_hypotheses(horizon_days=10, before_date="2026-06-06")
    ready = t.get_unevaluated_hypotheses(horizon_days=10, before_date="2026-06-11")
    assert all(h["id"] != hyp_id for h in early)
    assert any(h["id"] == hyp_id for h in ready)
