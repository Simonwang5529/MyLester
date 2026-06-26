from __future__ import annotations

import pathlib
import tempfile

from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_context import WorldModelContextProvider
from mypeice.agents.investment.world_model_store import WorldModelStore


def _store() -> WorldModelStore:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "test.db")
    return WorldModelStore(store=base)


def test_ticker_context_combines_events_observations_and_outcomes() -> None:
    store = _store()
    event_id, _ = store.save_interpreted_event(
        as_of="2026-06-03",
        event_type="earnings",
        affected_tickers=["NVDA"],
        direction="bullish",
        confidence="high",
        time_horizon="1-2d",
        money_type="institutional",
        expected_mechanism="gap_up",
        invalidators=["price fails to hold event high"],
        source_title="NVDA beats",
        source_url="",
        raw_json={},
    )
    store.save_observation(
        source_type="news",
        ticker="NVDA",
        published_at="2026-06-03T09:00:00Z",
        source="Reuters",
        title="NVDA beats",
        url="",
        author="",
        raw_text="",
        summary="",
        tickers_mentioned=["NVDA"],
        credibility_score=0.8,
        sentiment="bullish",
        raw_json={},
    )
    analysis_id = store.save_analysis(
        ticker="NVDA",
        as_of="2026-06-02",
        stage="anticipation",
        confidence=0.8,
        decision="add",
        dominant_drivers=["pre_event_window"],
        probes={},
        holding_horizon="swing_core",
        portfolio_role="core",
        interpreted_event_ids=[event_id],
    )
    store.save_outcome(
        analysis_id=analysis_id,
        evaluated_at="2026-06-03",
        stage_then="anticipation",
        stage_now="confirmation",
        outcome="confirmed",
        delta_price_pct=3.2,
        notes="",
        event_judgment_correct=True,
        pnl_if_acted=3.2,
        invalidator_triggered=False,
    )

    context = WorldModelContextProvider(store).ticker_context(
        "NVDA",
        as_of="2026-06-03",
    )

    assert context["ticker"] == "NVDA"
    assert context["recent_events"][0]["id"] == event_id
    assert context["recent_observations"][0]["source_type"] == "news"
    assert context["event_track_record"]["sample_size"] == 1
    assert context["event_track_record"]["event_judgment_accuracy"] == 1.0
    assert context["memory_signal"]["stance"] == "use_recent_events"


def test_bulk_context_keys_by_uppercase_ticker() -> None:
    store = _store()
    context = WorldModelContextProvider(store).bulk_context(["nvda"], as_of="2026-06-03")

    assert "NVDA" in context
    assert context["NVDA"]["memory_signal"]["stance"] == "no_memory"


def test_entry_timing_shared_context_includes_wm_events() -> None:
    """EntryTimingService must pass persisted interpreted_events to shared_context.

    Without wm_store wired in, shared_context.events is always [] and
    event_count = 0 even when the world model has relevant events.
    """
    import pathlib
    import tempfile
    from unittest.mock import MagicMock

    from mypeice.agents.investment.entry_timing import EntryTimingService
    from mypeice.agents.investment.storage import InvestmentStore
    from mypeice.agents.investment.world_model_store import WorldModelStore

    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "test.db")
    wm = WorldModelStore(store=base)

    wm.save_interpreted_event(
        as_of="2026-06-03",
        event_type="earnings_report",
        affected_tickers=["NVDA"],
        direction="bullish",
        confidence="high",
        time_horizon="1-2d",
        money_type="institutional",
        expected_mechanism="Beat and raise, AI demand confirmed.",
        invalidators=["Price fails to hold event high"],
        source_title="NVDA Q1 beat",
        source_url="",
        raw_json={},
    )

    mock_price = MagicMock()
    mock_price.get_price_range.return_value = []

    mock_alloc = MagicMock()
    mock_alloc.recommend_allocation.return_value = {
        "allocation_rows": [{"ticker": "NVDA", "current_weight": 0.1, "target_weight": 0.15, "gap": 0.05}],
        "buy_plan": [],
        "risk_flags": [],
    }

    mock_portfolio = MagicMock()
    mock_portfolio.get_portfolio_summary.return_value = {
        "total_value": 10_000,
        "total_pnl_pct": 2.5,
        "positions": [],
    }
    mock_portfolio.get_positions.return_value = []

    mock_earnings = MagicMock()
    mock_earnings.full_calendar.return_value = {"portfolio_earnings": [], "macro_events": []}

    svc = EntryTimingService(
        portfolio_service=mock_portfolio,
        price_service=mock_price,
        allocation_service=mock_alloc,
        earnings_service=mock_earnings,
        wm_store=wm,
    )

    result = svc.evaluate_candidates(
        allocation={
            "allocation_rows": [{"ticker": "NVDA", "current_weight": 0.1, "target_weight": 0.15, "gap": 0.05}],
            "buy_plan": [],
            "risk_flags": [],
        },
    )

    # The reasoning_lens shared_context inside each ticker advice must have events
    nvda_advice = result.get("NVDA", {})
    lens = nvda_advice.get("reasoning_lens", {})
    shared = lens.get("shared_context", {})
    event_count = shared.get("event_summary", {}).get("event_count", 0)
    assert event_count > 0, (
        f"EntryTimingService with wm_store must surface persisted events in shared_context, "
        f"got event_count={event_count}. shared_context={shared}"
    )
