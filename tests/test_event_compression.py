from __future__ import annotations
import pathlib, tempfile
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_store import WorldModelStore
from mypeice.agents.investment.event_compression import EventCompressionService


def _store() -> WorldModelStore:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "test.db")
    return WorldModelStore(store=base)


def test_compress_empty_events_returns_empty_facts() -> None:
    s = _store()
    svc = EventCompressionService(wm_store=s)
    result = svc.compress_day("2026-06-04")
    assert result["facts_saved"] == 0
    assert result["facts"] == []


def test_compress_single_high_materiality_event() -> None:
    s = _store()
    s.save_interpreted_event(
        as_of="2026-06-04",
        event_type="earnings_miss",
        affected_tickers=["AVGO"],
        direction="bearish",
        confidence="high",
        time_horizon="1-2w",
        money_type="risk_off_single_name",
        expected_mechanism="AVGO missed revenue guidance",
        invalidators=["AVGO fully recovers in 2 sessions"],
        source_title="AVGO Q2 Earnings Miss",
        source_url="",
        raw_json={},
        materiality_tier="tier1",
        market_channel="price",
    )
    svc = EventCompressionService(wm_store=s)
    result = svc.compress_day("2026-06-04")
    assert result["facts_saved"] >= 1
    facts = s.get_compressed_facts_for_date("2026-06-04")
    assert any("AVGO" in f["affected_tickers"] for f in facts)


def test_compress_caps_at_seven_facts() -> None:
    s = _store()
    for i in range(20):
        s.save_interpreted_event(
            as_of="2026-06-04",
            event_type=f"type_{i}",
            affected_tickers=[f"T{i:02d}"],
            direction="bullish",
            confidence="high",
            time_horizon="1-2w",
            money_type="risk_on",
            expected_mechanism=f"Event {i}",
            invalidators=[],
            source_title=f"Event {i}",
            source_url="",
            raw_json={},
            materiality_tier="tier1",
            market_channel="price",
        )
    svc = EventCompressionService(wm_store=s)
    svc.compress_day("2026-06-04")
    facts = s.get_compressed_facts_for_date("2026-06-04")
    assert len(facts) <= 7


def test_compress_low_materiality_events_only_produces_low_materiality_facts() -> None:
    s = _store()
    for i in range(3):
        s.save_interpreted_event(
            as_of="2026-06-04",
            event_type="general_news",
            affected_tickers=[f"T{i:02d}"],
            direction="neutral",
            confidence="low",
            time_horizon="1-2w",
            money_type="unknown",
            expected_mechanism="general news",
            invalidators=[],
            source_title=f"News {i}",
            source_url="",
            raw_json={},
            materiality_tier="tier3",
            market_channel="price",
        )
    svc = EventCompressionService(wm_store=s)
    svc.compress_day("2026-06-04")
    facts = s.get_compressed_facts_for_date("2026-06-04")
    for f in facts:
        assert f["materiality"] != "high"


def test_compress_writes_hypothesis_candidates_for_high_materiality() -> None:
    import pathlib, tempfile
    from mypeice.agents.investment.hypothesis_tracker import HypothesisTracker

    s = _store()
    d = tempfile.mkdtemp()
    tracker = HypothesisTracker(db_path=pathlib.Path(d) / "hyp.db")
    s.save_interpreted_event(
        as_of="2026-06-04",
        event_type="earnings_miss",
        affected_tickers=["AVGO"],
        direction="bearish",
        confidence="high",
        time_horizon="1-2w",
        money_type="risk_off_single_name",
        expected_mechanism="AVGO missed revenue guidance on AI inference",
        invalidators=["AVGO recovers full loss"],
        source_title="AVGO Q2 Miss",
        source_url="",
        raw_json={},
        materiality_tier="tier1",
        market_channel="price",
    )
    svc = EventCompressionService(wm_store=s, hypothesis_tracker=tracker)
    result = svc.compress_day("2026-06-04")
    active = tracker.get_active_hypotheses()
    assert len(active) >= 1
    assert active[0]["created_by"] == "event_compression"
    assert result["hypotheses_created"] >= 1


def test_compress_persists_direction_in_fact() -> None:
    s = _store()
    s.save_interpreted_event(
        as_of="2026-06-04",
        event_type="earnings_miss",
        affected_tickers=["AVGO"],
        direction="bearish",
        confidence="high",
        time_horizon="1-2w",
        money_type="risk_off_single_name",
        expected_mechanism="AVGO missed guidance",
        invalidators=[],
        source_title="AVGO miss",
        source_url="",
        raw_json={},
        materiality_tier="tier1",
        market_channel="price",
    )
    svc = EventCompressionService(wm_store=s)
    svc.compress_day("2026-06-04")
    facts = s.get_compressed_facts_for_date("2026-06-04")
    assert len(facts) >= 1
    assert facts[0]["direction"] == "bearish"
