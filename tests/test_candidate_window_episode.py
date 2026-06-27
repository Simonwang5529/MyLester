from datetime import date

from mypeice.agents.investment.shadow_live.candidates import _merge_candidate_window_episodes


def test_new_episode_sets_selected_at_today():
    windows, scan_selected = _merge_candidate_window_episodes(
        daily_scan_symbols=["AAA"],
        retained_symbols=[],
        symbol_windows={},
        as_of=date(2026, 5, 1),
        lock_days=3,
    )
    assert windows["AAA"]["selected_at"] == "2026-05-01"
    assert scan_selected == {"AAA"}


def test_retained_ticker_keeps_selected_at_not_reset():
    windows, scan_selected = _merge_candidate_window_episodes(
        daily_scan_symbols=["AAA"],
        retained_symbols=["AAA"],
        symbol_windows={"AAA": {"selected_at": "2026-05-01", "review_window_trading_days": 3}},
        as_of=date(2026, 5, 4),
        lock_days=3,
    )
    assert windows["AAA"]["selected_at"] == "2026-05-01"
    assert scan_selected == set()


def test_re_scan_after_expiry_opens_new_episode():
    windows, scan_selected = _merge_candidate_window_episodes(
        daily_scan_symbols=["AAA"],
        retained_symbols=[],
        symbol_windows={"AAA": {"selected_at": "2026-04-28", "review_window_trading_days": 3}},
        as_of=date(2026, 5, 5),
        lock_days=3,
    )
    assert windows["AAA"]["selected_at"] == "2026-05-05"
    assert scan_selected == {"AAA"}


import json
from mypeice.agents.investment.shadow_live import candidates as candidates_mod


def _rows(*tickers):
    return [{"ticker": t, "rank": i + 1, "selected": 1} for i, t in enumerate(tickers)]


def test_resolve_lock_preserves_selected_at_across_consecutive_days(tmp_path, monkeypatch):
    monkeypatch.setattr(
        candidates_mod, "_phase12e_top3_ordered_symbols",
        lambda rows, *, selector_mode: [str(r["ticker"]).upper() for r in rows],
    )
    lock_path = tmp_path / "lock.json"

    day0 = candidates_mod._resolve_phase12e_selector_lock(
        rows=_rows("AAA"), selector_mode="phase12e_topn_candidate_window",
        selector_lock_path=lock_path, as_of="2026-05-01",
    )
    assert day0["symbols"]["AAA"]["selected_at"] == "2026-05-01"
    assert day0["scan_selected_symbols"] == ["AAA"]

    day1 = candidates_mod._resolve_phase12e_selector_lock(
        rows=_rows("AAA"), selector_mode="phase12e_topn_candidate_window",
        selector_lock_path=lock_path, as_of="2026-05-04",
    )
    assert day1["symbols"]["AAA"]["selected_at"] == "2026-05-01"
    assert day1["scan_selected_symbols"] == []


from mypeice.agents.investment.shadow_live.daily_selector_artifact import _selector_row


def test_selector_row_allows_window_scan_fields():
    row = {"ticker": "AAA", "rank": 1, "raw_scan_hit_today": True, "scan_selected_today": True}
    clean = _selector_row(row)
    assert clean["raw_scan_hit_today"] is True
    assert clean["scan_selected_today"] is True
