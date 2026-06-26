from __future__ import annotations
import pathlib, tempfile
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_store import WorldModelStore
from mypeice.agents.investment.event_lifecycle import (
    EventLifecycleManager,
    _compute_expires_at,
    _compute_half_life,
)


def _wm() -> WorldModelStore:
    d = tempfile.mkdtemp()
    return WorldModelStore(store=InvestmentStore(db_path=pathlib.Path(d) / "t.db"))


def test_compute_expires_at_intraday() -> None:
    assert _compute_expires_at("2026-06-03", "intraday") == "2026-06-04"

def test_compute_expires_at_1_2d() -> None:
    assert _compute_expires_at("2026-06-03", "1-2d") == "2026-06-05"

def test_compute_expires_at_1_2w() -> None:
    assert _compute_expires_at("2026-06-03", "1-2w") == "2026-06-17"

def test_compute_expires_at_1_3m() -> None:
    assert _compute_expires_at("2026-06-03", "1-3m") == "2026-09-01"

def test_compute_half_life_intraday() -> None:
    assert _compute_half_life("intraday") == 0.5

def test_compute_half_life_1_2d() -> None:
    assert _compute_half_life("1-2d") == 2.0

def test_compute_half_life_1_2w() -> None:
    assert _compute_half_life("1-2w") == 7.0

def test_compute_half_life_1_3m() -> None:
    assert _compute_half_life("1-3m") == 21.0


def test_saved_event_has_lifecycle_fields() -> None:
    wm = _wm()
    eid, _ = wm.save_interpreted_event(
        as_of="2026-06-03", event_type="earnings", affected_tickers=["NVDA"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="NVDA beats", source_url="", raw_json={},
    )
    events = wm.get_events_for_date("2026-06-03")
    assert len(events) == 1
    ev = events[0]
    assert ev["lifecycle_state"] == "fresh"
    assert ev["expires_at"] == "2026-06-05"
    assert abs(ev["half_life_days"] - 2.0) < 0.01
    assert ev["invalidated_at"] is None
    assert ev["invalidated_by_event_id"] is None


def test_mark_stale_events_updates_state() -> None:
    wm = _wm()
    wm.save_interpreted_event(
        as_of="2026-06-01", event_type="earnings", affected_tickers=["AAPL"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="AAPL beats", source_url="", raw_json={},
    )
    mgr = EventLifecycleManager(wm)
    count = mgr.mark_stale_events(as_of="2026-06-05")
    assert count >= 1
    events = wm.get_events_for_date("2026-06-01")
    assert events[0]["lifecycle_state"] == "stale"


def test_invalidate_event() -> None:
    wm = _wm()
    eid1, _ = wm.save_interpreted_event(
        as_of="2026-06-03", event_type="earnings", affected_tickers=["TSLA"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="TSLA beats", source_url="", raw_json={},
    )
    eid2, _ = wm.save_interpreted_event(
        as_of="2026-06-04", event_type="earnings", affected_tickers=["TSLA"],
        direction="bearish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_down",
        invalidators=[], source_title="TSLA guidance cut", source_url="", raw_json={},
    )
    mgr = EventLifecycleManager(wm)
    mgr.invalidate_event(eid1, invalidated_by=eid2, as_of="2026-06-04")
    events = wm.get_events_for_date("2026-06-03")
    ev = events[0]
    assert ev["lifecycle_state"] == "invalidated"
    assert ev["invalidated_at"] is not None
    assert ev["invalidated_by_event_id"] == eid2


def test_get_active_events_excludes_stale() -> None:
    wm = _wm()
    wm.save_interpreted_event(
        as_of="2026-06-01", event_type="macro_rates", affected_tickers=["QQQ"],
        direction="bearish", confidence="medium", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="drift_down",
        invalidators=[], source_title="Fed hikes", source_url="", raw_json={},
    )
    wm.save_interpreted_event(
        as_of="2026-06-03", event_type="earnings", affected_tickers=["QQQ"],
        direction="bullish", confidence="high", time_horizon="1-2d",
        money_type="institutional", expected_mechanism="gap_up",
        invalidators=[], source_title="Tech beats", source_url="", raw_json={},
    )
    mgr = EventLifecycleManager(wm)
    mgr.mark_stale_events(as_of="2026-06-05")
    active = wm.get_active_events_for_tickers(["QQQ"], as_of="2026-06-05")
    assert len(active) == 1
    assert active[0]["as_of"] == "2026-06-03"
