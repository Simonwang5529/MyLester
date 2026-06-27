from __future__ import annotations
import pathlib, tempfile
from unittest.mock import MagicMock
from mypeice.agents.investment.hypothesis_tracker import HypothesisTracker
from mypeice.agents.investment.hypothesis_evaluator import HypothesisEvaluator


def _tracker() -> HypothesisTracker:
    d = tempfile.mkdtemp()
    return HypothesisTracker(db_path=pathlib.Path(d) / "hyp.db")


def _mock_price_service(price_map: dict[str, list[dict]]):
    svc = MagicMock()
    svc.get_price_range.side_effect = lambda ticker, start, end: price_map.get(ticker, [])
    return svc


def test_evaluate_confirmed_outperform() -> None:
    t = _tracker()
    hyp_id = t.create_hypothesis(
        as_of="2026-06-02",
        title="NVDA outperforms AVGO",
        thesis="Internal AI rotation",
        affected_tickers=["NVDA", "AVGO"],
        linked_fact_ids=[],
        linked_event_ids=[],
        evidence={},
        expected_window_days=5,
        expected_direction="outperform",
        confidence="moderate",
        invalidators=["AVGO fully recovers"],
        created_by="test",
    )
    prices = {
        "NVDA": [
            {"date": "2026-06-02", "close": 100.0},
            {"date": "2026-06-03", "close": 101.0},
            {"date": "2026-06-04", "close": 102.0},
            {"date": "2026-06-05", "close": 103.0},
            {"date": "2026-06-06", "close": 102.5},
            {"date": "2026-06-09", "close": 102.1},  # +2.1%
        ],
        "AVGO": [
            {"date": "2026-06-02", "close": 200.0},
            {"date": "2026-06-03", "close": 196.0},
            {"date": "2026-06-04", "close": 194.0},
            {"date": "2026-06-05", "close": 192.0},
            {"date": "2026-06-06", "close": 191.0},
            {"date": "2026-06-09", "close": 193.2},  # -3.4%
        ],
        "QQQ": [
            {"date": "2026-06-02", "close": 500.0},
            {"date": "2026-06-09", "close": 504.0},  # +0.8%
        ],
    }
    evaluator = HypothesisEvaluator(
        tracker=t,
        price_service=_mock_price_service(prices),
        benchmark="QQQ",
    )
    result = evaluator.evaluate_hypothesis(hyp_id, as_of="2026-06-09")
    assert result["result"] == "confirmed"
    assert result["hypothesis_id"] == hyp_id


def test_evaluate_invalidated_when_laggard_recovers() -> None:
    t = _tracker()
    hyp_id = t.create_hypothesis(
        as_of="2026-06-02",
        title="AVGO should underperform",
        thesis="Earnings miss",
        affected_tickers=["AVGO"],
        linked_fact_ids=[],
        linked_event_ids=[],
        evidence={},
        expected_window_days=5,
        expected_direction="underperform",
        confidence="high",
        invalidators=["AVGO recovers fully"],
        created_by="test",
    )
    prices = {
        "AVGO": [
            {"date": "2026-06-02", "close": 180.0},
            {"date": "2026-06-09", "close": 195.0},  # +8.3% — recovered and exceeded
        ],
        "QQQ": [
            {"date": "2026-06-02", "close": 500.0},
            {"date": "2026-06-09", "close": 502.0},  # +0.4%
        ],
    }
    evaluator = HypothesisEvaluator(
        tracker=t,
        price_service=_mock_price_service(prices),
        benchmark="QQQ",
    )
    result = evaluator.evaluate_hypothesis(hyp_id, as_of="2026-06-09")
    assert result["result"] == "invalidated"


def test_run_daily_evaluation_updates_eligible_hypotheses() -> None:
    t = _tracker()
    t.create_hypothesis(
        as_of="2026-05-28",
        title="Old hypothesis past window",
        thesis="Test",
        affected_tickers=["MSFT"],
        linked_fact_ids=[],
        linked_event_ids=[],
        evidence={},
        expected_window_days=5,
        expected_direction="outperform",
        confidence="low",
        invalidators=[],
        created_by="test",
    )
    prices = {
        "MSFT": [
            {"date": "2026-05-28", "close": 400.0},
            {"date": "2026-06-04", "close": 412.0},
        ],
        "QQQ": [
            {"date": "2026-05-28", "close": 500.0},
            {"date": "2026-06-04", "close": 503.0},
        ],
    }
    evaluator = HypothesisEvaluator(
        tracker=t,
        price_service=_mock_price_service(prices),
        benchmark="QQQ",
    )
    summary = evaluator.run_daily_evaluation(as_of="2026-06-04")
    assert summary["evaluated"] >= 1
