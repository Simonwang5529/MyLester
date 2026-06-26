# Per-Ticker 3D Entry Window Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the global `entry_rebalance_days` modulo (a replay/start-date artifact) with a per-ticker 3-trading-day entry window anchored to the first day of each contiguous raw-top15 scan episode.

**Architecture:** Producer side writes `raw_scan_hit_today` / `scan_selected_today` onto each selector candidate row and preserves an episode's `selected_at` across days (window-continuity, no daily reset). Replay side reconstructs per-`(ticker, as_of)` episode `selected_at` from the full persisted artifact history, then gates entry candidates by `age_days < 3` before they reach the existing ORB/VWAP confirmation. Exit engine, portfolio gate, and ledger are untouched.

**Tech Stack:** Python 3, pandas, pytest. Spec: `docs/superpowers/specs/2026-06-13-per-ticker-3d-entry-window-design.md`.

---

## File Structure

- `src/mypeice/agents/investment/shadow_live/candidates.py` — add `_merge_candidate_window_episodes` pure helper; fix the `selected_at` daily-overwrite bug in `_resolve_phase12e_selector_lock`; emit `scan_selected_symbols` in the lock payload; annotate candidate rows with `raw_scan_hit_today` / `scan_selected_today`.
- `src/mypeice/agents/investment/shadow_live/daily_selector_artifact.py` — add the two new fields to the `_selector_row` allow-list.
- `scripts/run_phase13_artifact_shadow_replay.py` — add `_candidate_window_episodes` helper, `entry_window_mode` param + window gate + metadata + report counters; mark `entry_rebalance_days` deprecated in CLI help.
- `tests/test_candidate_window_episode.py` — new unit tests for the producer episode helper.
- `tests/test_phase13_artifact_shadow_replay.py` — extend with `entry_window_mode=per_ticker_3d` integration tests.
- `docs/superpowers/runbooks/2026-06-13-entry-window-sensitivity-sweep.md` — acceptance runbook.

**Window-continuity rule (locked, interpretation B):** a ticker stays in the SAME episode while its window is active (`age_days < 3`), even if it drops out of the raw scan and re-enters within the window. A new episode opens only when a raw scan hit occurs while no active episode exists. `active = age_days < 3` (entry on day 0/1/2; day 3 expired).

---

## Task 1: Producer episode helper (window-continuity)

**Files:**
- Modify: `src/mypeice/agents/investment/shadow_live/candidates.py`
- Test: `tests/test_candidate_window_episode.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_candidate_window_episode.py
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
    # AAA already active from 2026-05-01, re-scanned on 2026-05-04 (day 1) -> not reset
    windows, scan_selected = _merge_candidate_window_episodes(
        daily_scan_symbols=["AAA"],
        retained_symbols=["AAA"],
        symbol_windows={"AAA": {"selected_at": "2026-05-01", "review_window_trading_days": 3}},
        as_of=date(2026, 5, 4),
        lock_days=3,
    )
    assert windows["AAA"]["selected_at"] == "2026-05-01"
    assert scan_selected == set()  # not a new episode


def test_re_scan_after_expiry_opens_new_episode():
    # AAA's old window is not in retained (expired); re-scan opens a fresh episode today
    windows, scan_selected = _merge_candidate_window_episodes(
        daily_scan_symbols=["AAA"],
        retained_symbols=[],
        symbol_windows={"AAA": {"selected_at": "2026-04-28", "review_window_trading_days": 3}},
        as_of=date(2026, 5, 5),
        lock_days=3,
    )
    assert windows["AAA"]["selected_at"] == "2026-05-05"
    assert scan_selected == {"AAA"}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_candidate_window_episode.py -v`
Expected: FAIL with `ImportError: cannot import name '_merge_candidate_window_episodes'`

- [ ] **Step 3: Write minimal implementation**

Add to `candidates.py` (near `_candidate_lock_windows`, after line ~962):

```python
def _merge_candidate_window_episodes(
    *,
    daily_scan_symbols: list[str],
    retained_symbols: list[str],
    symbol_windows: dict[str, dict[str, Any]],
    as_of: date,
    lock_days: int,
) -> tuple[dict[str, dict[str, Any]], set[str]]:
    """Merge today's raw scan into per-ticker episode windows (window-continuity).

    A ticker already in ``retained_symbols`` keeps its existing ``selected_at``
    (no daily reset). A raw scan hit that is not retained opens a new episode
    anchored to ``as_of``. Returns the updated windows and the set of tickers
    that opened a new episode today (``scan_selected_today``).
    """
    retained_set = {str(t or "").upper() for t in retained_symbols}
    windows = dict(symbol_windows)
    scan_selected: set[str] = set()
    for raw_ticker in daily_scan_symbols:
        ticker = str(raw_ticker or "").upper()
        if not ticker:
            continue
        if ticker in retained_set:
            # active episode continues; do not reset selected_at
            continue
        windows[ticker] = {
            "selected_at": as_of.isoformat(),
            "review_window_trading_days": lock_days,
        }
        scan_selected.add(ticker)
    return windows, scan_selected
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_candidate_window_episode.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add tests/test_candidate_window_episode.py src/mypeice/agents/investment/shadow_live/candidates.py
git commit -m "feat(candidates): window-continuity episode merge helper"
```

---

## Task 2: Fix the selected_at daily-overwrite bug and emit scan_selected_symbols

**Files:**
- Modify: `src/mypeice/agents/investment/shadow_live/candidates.py:851-886`
- Test: `tests/test_candidate_window_episode.py`

Currently lines 859-863 unconditionally overwrite `selected_at` to today for every ticker in `daily_scan_symbols`, resetting a continuously-scanned ticker's 3D clock every day. Replace with the episode helper.

- [ ] **Step 1: Write the failing test**

```python
# append to tests/test_candidate_window_episode.py
import json
from mypeice.agents.investment.shadow_live import candidates as candidates_mod


def _rows(*tickers):
    return [{"ticker": t, "rank": i + 1, "selected": 1} for i, t in enumerate(tickers)]


def test_resolve_lock_preserves_selected_at_across_consecutive_days(tmp_path, monkeypatch):
    # Force a deterministic daily scan set regardless of internal ranking.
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
        selector_lock_path=lock_path, as_of="2026-05-04",  # 1 business day later
    )
    # selected_at NOT reset; AAA is retained, not a fresh episode
    assert day1["symbols"]["AAA"]["selected_at"] == "2026-05-01"
    assert day1["scan_selected_symbols"] == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_candidate_window_episode.py::test_resolve_lock_preserves_selected_at_across_consecutive_days -v`
Expected: FAIL — `day1["symbols"]["AAA"]["selected_at"]` is `"2026-05-04"` (the bug), or `KeyError: 'scan_selected_symbols'`.

- [ ] **Step 3: Write minimal implementation**

In `_resolve_phase12e_selector_lock`, replace the block at lines 859-866:

```python
    for ticker in daily_scan_symbols:
        symbol_windows[ticker] = {
            "selected_at": rebalance_as_of.isoformat(),
            "review_window_trading_days": lock_days,
        }
    for ticker in expired_symbols:
        if ticker not in daily_set:
            symbol_windows.pop(ticker, None)
```

with:

```python
    symbol_windows, scan_selected_symbols = _merge_candidate_window_episodes(
        daily_scan_symbols=daily_scan_symbols,
        retained_symbols=retained_symbols,
        symbol_windows=symbol_windows,
        as_of=rebalance_as_of,
        lock_days=lock_days,
    )
    for ticker in expired_symbols:
        if ticker not in daily_set:
            symbol_windows.pop(ticker, None)
```

Then add `"scan_selected_symbols": sorted(scan_selected_symbols),` to the `payload` dict (line ~867-878) so it is persisted and returned.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_candidate_window_episode.py -v`
Expected: PASS (5 passed)

- [ ] **Step 5: Run the existing candidate suite for regressions**

Run: `python -m pytest tests/test_phase13_current_cluster_backfill.py tests/test_audit_top15_candidate_window_attribution.py -q`
Expected: PASS (no regressions). If a test asserted the old daily-reset behavior, update it to expect preserved `selected_at` and note it in the commit.

- [ ] **Step 6: Commit**

```bash
git add tests/test_candidate_window_episode.py src/mypeice/agents/investment/shadow_live/candidates.py
git commit -m "fix(candidates): preserve episode selected_at, emit scan_selected_symbols"
```

---

## Task 3: Surface raw_scan_hit_today / scan_selected_today onto rows and artifact

**Files:**
- Modify: `src/mypeice/agents/investment/shadow_live/candidates.py:152-233`
- Modify: `src/mypeice/agents/investment/shadow_live/daily_selector_artifact.py:84-142`
- Test: `tests/test_candidate_window_episode.py`

- [ ] **Step 1: Write the failing test**

```python
# append to tests/test_candidate_window_episode.py
from mypeice.agents.investment.shadow_live.daily_selector_artifact import _selector_row


def test_selector_row_allows_window_scan_fields():
    row = {"ticker": "AAA", "rank": 1, "raw_scan_hit_today": True, "scan_selected_today": True}
    clean = _selector_row(row)
    assert clean["raw_scan_hit_today"] is True
    assert clean["scan_selected_today"] is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_candidate_window_episode.py::test_selector_row_allows_window_scan_fields -v`
Expected: FAIL — keys dropped by the allow-list (`KeyError`).

- [ ] **Step 3: Write minimal implementation**

(a) In `daily_selector_artifact.py`, add to the `allowed` set in `_selector_row` (alphabetically near the others):

```python
        "raw_scan_hit_today",
        "scan_selected_today",
```

(b) In `candidates.py` `build_phase13_candidates`, compute the scan/episode sets once before the row loop (after `selector_lock` is resolved at line ~135-141):

```python
    daily_scan_set = {
        str(t or "").upper() for t in (selector_lock.get("daily_scan_symbols") or [])
    }
    scan_selected_set = {
        str(t or "").upper() for t in (selector_lock.get("scan_selected_symbols") or [])
    }
```

Then inside the row loop, next to `daily_selected = (...)` at line 229-233, add:

```python
        raw_scan_hit_today = ticker in daily_scan_set
        scan_selected_today = ticker in scan_selected_set
```

and include both keys in the candidate row dict that is appended to `candidates` (alongside `daily_selected`).

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_candidate_window_episode.py -v`
Expected: PASS (6 passed)

- [ ] **Step 5: Commit**

```bash
git add tests/test_candidate_window_episode.py src/mypeice/agents/investment/shadow_live/candidates.py src/mypeice/agents/investment/shadow_live/daily_selector_artifact.py
git commit -m "feat(candidates): surface raw_scan_hit_today/scan_selected_today on rows + artifact"
```

---

## Task 4: Replay episode reconstruction from full artifact history

**Files:**
- Modify: `scripts/run_phase13_artifact_shadow_replay.py`
- Test: `tests/test_phase13_artifact_shadow_replay.py`

Pure helper: given snapshots ordered by `as_of`, produce `selected_at` per `(ticker, as_of)` using window-continuity, sourced from `scan_selected_today` (legacy fallback: first day of a contiguous `rank <= 15` run in the day's first snapshot).

> **HARD CONSTRAINT — episode timeline, not ticker-level first_selected_at.** The output is keyed by `(ticker, as_of)` and the SAME ticker can have DIFFERENT `selected_at` values on different days as episodes expire and reopen. Do NOT collapse this to a single per-ticker `first_selected_at` map — that would permanently ban a ticker after its first episode expires and is explicitly wrong (see spec, "Why `selected_at` must use full artifact history"). The reopen assertion in Step 1 (`episodes[("BBB", "2026-05-06")] == "2026-05-06"`, NOT BBB's first-seen `2026-05-01`) is the guard against this degradation and MUST stay green.

- [ ] **Step 1: Write the failing test**

```python
# append to tests/test_phase13_artifact_shadow_replay.py
def test_candidate_window_episodes_preserve_and_reopen():
    # AAA: scanned d0 (new), retained d1 (not re-scanned), re-scanned d2 within window -> same episode.
    # BBB: scanned d0, expires, re-scanned d3 -> new episode.
    snapshots = [
        {"as_of": "2026-05-01", "rows": [
            {"ticker": "AAA", "rank": 1, "scan_selected_today": True},
            {"ticker": "BBB", "rank": 2, "scan_selected_today": True}]},
        {"as_of": "2026-05-04", "rows": [
            {"ticker": "AAA", "rank": 1, "scan_selected_today": False}]},
        {"as_of": "2026-05-05", "rows": [
            {"ticker": "AAA", "rank": 1, "scan_selected_today": False}]},
        {"as_of": "2026-05-06", "rows": [
            {"ticker": "BBB", "rank": 1, "scan_selected_today": True}]},
    ]
    trading_days = ["2026-05-01", "2026-05-04", "2026-05-05", "2026-05-06"]
    episodes = artifact_replay._candidate_window_episodes(snapshots, trading_days, review_days=3)
    assert episodes[("AAA", "2026-05-05")] == "2026-05-01"   # day 2, still same episode
    assert episodes[("BBB", "2026-05-06")] == "2026-05-06"   # reopened after expiry
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_phase13_artifact_shadow_replay.py::test_candidate_window_episodes_preserve_and_reopen -v`
Expected: FAIL — `AttributeError: module ... has no attribute '_candidate_window_episodes'`

- [ ] **Step 3: Write minimal implementation**

Add to `run_phase13_artifact_shadow_replay.py`:

```python
def _candidate_window_episodes(
    snapshots: list[dict[str, Any]],
    trading_days: list[str],
    *,
    review_days: int = 3,
) -> dict[tuple[str, str], str]:
    """Per-(ticker, as_of) episode selected_at using window-continuity.

    A scan_selected_today hit opens an episode only when no active episode
    exists (age_days >= review_days expires the prior one). selected_at is
    carried forward across days within the active window.
    """
    rows_by_day: dict[str, dict[str, dict[str, Any]]] = {}
    for snapshot in snapshots:
        as_of = str(snapshot.get("as_of") or "")
        if not as_of:
            continue
        for row in snapshot.get("rows") or []:
            ticker = str(row.get("ticker") or "").upper()
            if ticker:
                rows_by_day.setdefault(as_of, {})[ticker] = row
    tickers = {t for day in rows_by_day.values() for t in day}
    episodes: dict[tuple[str, str], str] = {}
    for ticker in tickers:
        selected_at: str | None = None
        for as_of in trading_days:
            if selected_at is not None and _trading_days_elapsed(selected_at, as_of, trading_days) >= review_days:
                selected_at = None
            row = rows_by_day.get(as_of, {}).get(ticker)
            if row is not None and _is_scan_selected(row, as_of, rows_by_day, trading_days, ticker) and selected_at is None:
                selected_at = as_of
            if selected_at is not None:
                episodes[(ticker, as_of)] = selected_at
    return episodes


def _is_scan_selected(
    row: dict[str, Any],
    as_of: str,
    rows_by_day: dict[str, dict[str, dict[str, Any]]],
    trading_days: list[str],
    ticker: str,
) -> bool:
    if "scan_selected_today" in row:
        return bool(row.get("scan_selected_today"))
    # Legacy fallback: raw scan hit = rank <= 15; episode opens when prior trading
    # day was not a raw scan hit.
    if not _legacy_raw_scan_hit(row):
        return False
    idx = trading_days.index(as_of) if as_of in trading_days else 0
    if idx == 0:
        return True
    prev = trading_days[idx - 1]
    prev_row = rows_by_day.get(prev, {}).get(ticker)
    return not (prev_row is not None and _legacy_raw_scan_hit(prev_row))


def _legacy_raw_scan_hit(row: dict[str, Any]) -> bool:
    try:
        return int(row.get("rank") or 999999) <= 15
    except (TypeError, ValueError):
        return False
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_phase13_artifact_shadow_replay.py::test_candidate_window_episodes_preserve_and_reopen -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add scripts/run_phase13_artifact_shadow_replay.py tests/test_phase13_artifact_shadow_replay.py
git commit -m "feat(replay): reconstruct per-ticker window episodes from artifact history"
```

---

## Task 5: entry_window_mode gate + metadata + report counters

**Files:**
- Modify: `scripts/run_phase13_artifact_shadow_replay.py:120-260` (signature, loop, report) and CLI (`:55,:111`)
- Test: `tests/test_phase13_artifact_shadow_replay.py`

- [ ] **Step 1: Write the failing test**

```python
# append to tests/test_phase13_artifact_shadow_replay.py
def test_entry_window_mode_blocks_expired_candidate(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    base = {
        "ticker": "AAA", "rank": 1, "daily_selected": True, "initial_probe_eligible": True,
        "signal_state": "ACTIONABLE_SMALL_TRADE", "protocol_name": "risky_bucket_followthrough_protocol",
        "deployment_class": "CORE_DEPLOYABLE", "paper_trade_eligible": True, "watch_only": False,
        "top3_eligible": True, "actionable_eligible": True, "entry_price": 100.0, "stop_price": 94.0,
        "liquidity_score": 80,
    }
    # AAA opens its episode on day 0 and stays scanned; by day 3 it is expired (age_days >= 3).
    days = ["2026-05-01", "2026-05-04", "2026-05-05", "2026-05-06"]
    for i, day in enumerate(days):
        row = {**base, "scan_selected_today": i == 0, "raw_scan_hit_today": True}
        (snapshot_dir / f"daily_selector_{day}_143000000000.json").write_text(
            json.dumps({"as_of": day, "generated_at": f"{day}T14:30:00+00:00", "rows": [row]}),
            encoding="utf-8",
        )
    # ORB/VWAP would confirm every day (rising bars), so any opened trade must be window-gated.
    bars = []
    idx = []
    for day in days:
        bars += [
            {"Close": 100.0, "Open": 100.0, "High": 100.0, "Low": 99.0, "Volume": 1000},
            {"Close": 102.0, "Open": 100.0, "High": 102.0, "Low": 99.0, "Volume": 2000},
        ]
        idx += [pd.Timestamp(f"{day}T14:30:00Z"), pd.Timestamp(f"{day}T15:00:00Z")]
    histories = {"AAA": pd.DataFrame(bars, index=idx)}

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir, output_dir=tmp_path / "out", histories=histories,
        buyday_entry_engine="orb_vwap", entry_window_mode="per_ticker_3d",
    )
    assert report["entry_window_mode"] == "per_ticker_3d"
    assert report["candidate_window_expired_blocked"] >= 1
    # Entry only allowed on day 0/1/2; never on day 3 (2026-05-06).
    buy_days = {str(t.get("run_timestamp") or t.get("timestamp") or "")[:10]
                for t in report["trades"] if t["side"] == "BUY"}
    assert "2026-05-06" not in buy_days
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_phase13_artifact_shadow_replay.py::test_entry_window_mode_blocks_expired_candidate -v`
Expected: FAIL — `run_artifact_shadow_replay() got an unexpected keyword argument 'entry_window_mode'`

- [ ] **Step 3: Write minimal implementation**

(a) Add `entry_window_mode: str | None = None,` to the `run_artifact_shadow_replay` signature (after line 129).

(b) After `trading_days = sorted(...)` (line 146), build the episode map and a counter:

```python
    window_episodes = (
        _candidate_window_episodes(snapshots, trading_days, review_days=3)
        if entry_window_mode == "per_ticker_3d"
        else {}
    )
    candidate_window_expired_blocked = 0
```

(c) In the loop, BEFORE the `if entry_rebalance_days ... elif buyday_entry_engine` block (line 188), insert the window gate so expired/duplicate candidates never reach ORB/VWAP:

```python
        if entry_window_mode == "per_ticker_3d":
            rows_for_entry, win_blocked = _apply_entry_window_gate(
                rows_for_entry,
                as_of=as_of,
                trading_days=trading_days,
                episodes=window_episodes,
                review_days=3,
                open_tickers=set(ledger.open_positions.keys()),
            )
            candidate_window_expired_blocked += win_blocked
```

(d) Add the gate helper:

```python
def _apply_entry_window_gate(
    rows: list[dict[str, Any]],
    *,
    as_of: str,
    trading_days: list[str],
    episodes: dict[tuple[str, str], str],
    review_days: int,
    open_tickers: set[str],
) -> tuple[list[dict[str, Any]], int]:
    out: list[dict[str, Any]] = []
    blocked = 0
    for row in rows:
        if not _entry_candidate(row):
            out.append(row)
            continue
        ticker = str(row.get("ticker") or "").upper()
        if ticker in open_tickers:
            out.append(_block_window(row, "candidate_window_duplicate_open"))
            continue
        selected_at = episodes.get((ticker, as_of))
        age_days = _trading_days_elapsed(selected_at, as_of, trading_days) if selected_at else None
        if selected_at is None or age_days is None or age_days >= review_days:
            blocked += 1
            clone = _block_window(row, "candidate_window_expired")
            clone["stale_candidate"] = True
            out.append(clone)
            continue
        clone = dict(row)
        clone["candidate_window_selected_at"] = selected_at
        clone["candidate_window_age_days"] = age_days
        clone["candidate_window_review_days"] = review_days
        clone["candidate_window_is_new"] = age_days == 0
        clone["candidate_window_expires_at"] = _add_trading_days(selected_at, review_days, trading_days)
        out.append(clone)
    return out, blocked


def _block_window(row: dict[str, Any], reason: str) -> dict[str, Any]:
    clone = dict(row)
    clone["initial_probe_eligible"] = False
    clone["signal_state"] = "WATCH"
    clone["execution_tier"] = "watch"
    clone["mapping_block_reason"] = reason
    clone["initial_probe_block_reason"] = reason
    return clone


def _add_trading_days(start: str, n: int, trading_days: list[str]) -> str | None:
    if start not in trading_days:
        return None
    idx = trading_days.index(start) + n
    return trading_days[idx] if idx < len(trading_days) else None
```

(e) Add to the `report` dict (near line 244):

```python
        "entry_window_mode": entry_window_mode,
        "candidate_window_expired_blocked": candidate_window_expired_blocked,
```

and the same two keys to `_compact_report` (line ~521-536).

(f) CLI: add `--entry-window-mode` (choices `per_ticker_3d`) at line ~55 and pass `entry_window_mode=args.entry_window_mode` at line ~111. Update the `--entry-rebalance-days` help string to append `" (DEPRECATED: start-date artifact; use --entry-window-mode per_ticker_3d)"`.

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_phase13_artifact_shadow_replay.py::test_entry_window_mode_blocks_expired_candidate -v`
Expected: PASS

- [ ] **Step 5: Run the full replay suite for regressions**

Run: `python -m pytest tests/test_phase13_artifact_shadow_replay.py -q`
Expected: PASS (existing `entry_rebalance_days` tests still pass — that path is untouched).

- [ ] **Step 6: Commit**

```bash
git add scripts/run_phase13_artifact_shadow_replay.py tests/test_phase13_artifact_shadow_replay.py
git commit -m "feat(replay): per_ticker_3d entry window gate, metadata, deprecate entry_rebalance_days"
```

---

## Task 6: Start-date sensitivity sweep acceptance

**Files:**
- Create: `docs/superpowers/runbooks/2026-06-13-entry-window-sensitivity-sweep.md`

This task produces evidence, not code. It is the acceptance gate from the spec.

- [ ] **Step 1: Write the runbook**

Create `docs/superpowers/runbooks/2026-06-13-entry-window-sensitivity-sweep.md` containing:
- The exact command to run the replay per start date with `--entry-window-mode per_ticker_3d` and `--buyday-entry-engine orb_vwap` (no `--entry-rebalance-days`), for each of `2026-04-29, 2026-04-30, 2026-05-01, 2026-05-04, 2026-05-05`.
- A results table template: start_date, PF, max DD, paper_trades_opened, candidate_window_expired_blocked, return%.
- The acceptance checklist (copied verbatim from the spec Acceptance section).

- [ ] **Step 2: Run the sweep**

Run the replay for all five start dates. Record PF, DD, opened trades, return% per the table.

- [ ] **Step 3: Evaluate against acceptance**

Confirm: no `-15%`-style anchor collapse on any start date; PF not propped by a single start date; DD in an explainable range; `paper_trades_opened` does not swing wildly by start date. Record the sensitivity median/range. Keep 05-01 only as an optimistic run.

- [ ] **Step 4: Commit**

```bash
git add docs/superpowers/runbooks/2026-06-13-entry-window-sensitivity-sweep.md
git commit -m "docs(replay): entry-window start-date sensitivity sweep results"
```

If acceptance fails, STOP and report — do not proceed to shadow-live observation.

---

## Self-Review Notes

- **Spec coverage:** producer field write (Task 3) ✓; backfill episode preservation (Tasks 1-2, the overwrite-bug fix) ✓; `entry_window_mode=per_ticker_3d` (Task 5) ✓; expired candidates excluded from ORB/VWAP (Task 5 gate runs before `_apply_buyday_entry_engine`) ✓; metadata fields (Task 5) ✓; legacy `rank<=15` fallback, audit-only (Task 4 `_legacy_raw_scan_hit`) ✓; sensitivity sweep (Task 6) ✓; `active = age_days < 3` boundary (Task 5 gate `age_days >= review_days` blocks day 3) ✓; window-continuity interpretation B (Tasks 1 & 4) ✓.
- **Naming consistency:** `_merge_candidate_window_episodes`, `_candidate_window_episodes`, `_apply_entry_window_gate`, `candidate_window_expired_blocked`, `scan_selected_today`, `raw_scan_hit_today`, `entry_window_mode` used identically across tasks.
- **Unchanged surfaces:** ExitEngine, portfolio gate, ledger, `_lifecycle_review_exit_candidates` — no task modifies them.
