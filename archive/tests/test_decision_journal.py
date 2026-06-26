from mypeice.agents.investment.shadow_live.decision_journal import (
    build_decision_journal_entry,
    upsert_journal_entry,
)


def _snapshot():
    return {
        "as_of": "2026-06-16",
        "market_regime": "risk_on",
        "router_queue_counts": {
            "entry_ready_pullback": 1,
            "extended_do_not_chase": 2,
            "no_current_edge": 1,
        },
        "theme_queue_summary": {"compute": {"extended_do_not_chase": 2}},
        "rows": [
            {"ticker": "NVDA", "router_queue": "entry_ready_pullback"},
            {"ticker": "AVGO", "router_queue": "extended_do_not_chase"},
            {"ticker": "ANET", "router_queue": "extended_do_not_chase"},
            {"ticker": "TEM", "router_queue": "no_current_edge"},
        ],
    }


def test_entry_captures_engine_view_and_empty_human_slot():
    entry = build_decision_journal_entry(
        snapshot_report=_snapshot(), captured_at="2026-06-16T21:00:00+00:00"
    )
    assert entry["as_of"] == "2026-06-16"
    ev = entry["engine_view"]
    assert ev["market_regime"] == "risk_on"
    assert ev["entry_ready_pullback"] == ["NVDA"]
    assert ev["extended_do_not_chase_count"] == 2
    assert ev["router_queue_counts"]["extended_do_not_chase"] == 2
    # human slot present but empty — to be filled forward by the human
    assert entry["human_decision"] == {
        "action": None,
        "rationale": None,
        "engine_influenced": None,
        "notes": None,
    }


def test_upsert_appends_new_as_of():
    e1 = build_decision_journal_entry(snapshot_report=_snapshot(), captured_at="t1")
    snap2 = {**_snapshot(), "as_of": "2026-06-17"}
    e2 = build_decision_journal_entry(snapshot_report=snap2, captured_at="t2")
    out = upsert_journal_entry(entries=[e1], new_entry=e2)
    assert [e["as_of"] for e in out] == ["2026-06-16", "2026-06-17"]


def test_upsert_refreshes_engine_view_when_human_slot_unfilled():
    e1 = build_decision_journal_entry(snapshot_report=_snapshot(), captured_at="t1")
    refreshed_snap = {**_snapshot(), "market_regime": "risk_off"}
    e1b = build_decision_journal_entry(snapshot_report=refreshed_snap, captured_at="t2")
    out = upsert_journal_entry(entries=[e1], new_entry=e1b)
    assert len(out) == 1
    assert out[0]["engine_view"]["market_regime"] == "risk_off"  # refreshed
    assert out[0]["human_decision"]["action"] is None


def test_upsert_never_overwrites_filled_human_decision():
    e1 = build_decision_journal_entry(snapshot_report=_snapshot(), captured_at="t1")
    e1["human_decision"]["action"] = "bought NVDA probe"
    e1["human_decision"]["rationale"] = "entry_ready pullback in risk_on"
    refreshed_snap = {**_snapshot(), "market_regime": "risk_off"}
    e1b = build_decision_journal_entry(snapshot_report=refreshed_snap, captured_at="t2")
    out = upsert_journal_entry(entries=[e1], new_entry=e1b)
    assert len(out) == 1
    # forward-only: a recorded human decision is never rewritten or its engine_view changed
    assert out[0]["human_decision"]["action"] == "bought NVDA probe"
    assert out[0]["engine_view"]["market_regime"] == "risk_on"
