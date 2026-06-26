# Hypothesis Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Upgrade the World Model from a memory library into a verifiable opinion system — compressing raw events into structured facts, generating falsifiable hypotheses, and evaluating them against forward price data.

**Architecture:** Three new services layer on top of the existing WorldModelStore: `EventCompressionService` distills raw_observations + interpreted_events into ≤7 `compressed_facts` per day; `HypothesisTracker` owns a separate SQLite DB for hypotheses and their outcomes; `HypothesisEvaluator` runs daily to score active hypotheses against price data. The existing Advice Ledger is extended to link advice rows to the hypotheses that informed them.

**Tech Stack:** Python 3.14, SQLite (via existing InvestmentStore pattern), FastAPI (existing), vanilla JS dashboard (existing)

---

## File Map

| Action | Path | Responsibility |
|--------|------|----------------|
| Create | `src/mypeice/agents/investment/event_compression.py` | EventCompressionService: reads WorldModelStore, writes compressed_facts |
| Create | `src/mypeice/agents/investment/hypothesis_tracker.py` | HypothesisTracker: owns hypotheses + hypothesis_outcomes SQLite tables |
| Create | `src/mypeice/agents/investment/hypothesis_evaluator.py` | HypothesisEvaluator: daily rule-based scoring of active hypotheses |
| Create | `tests/test_event_compression.py` | Unit tests for EventCompressionService |
| Create | `tests/test_hypothesis_tracker.py` | Unit tests for HypothesisTracker CRUD |
| Create | `tests/test_hypothesis_evaluator.py` | Unit tests for HypothesisEvaluator |
| Modify | `src/mypeice/agents/investment/world_model_store.py` | Add compressed_facts + rs_snapshots tables and CRUD methods |
| Modify | `src/mypeice/agents/investment/agent_advice_ledger.py` | Add linked_hypothesis_ids column + migration |
| Modify | `src/mypeice/api/main.py` | Add /investment/hypotheses/* and /investment/compression/* endpoints |
| Modify | `src/mypeice/web/index.html` | Add hypotheses-panel section inside context view |
| Modify | `src/mypeice/web/static/dashboard.js` | Render hypotheses panel (fetch + render cards) |
| Modify | `src/mypeice/web/static/dashboard.css` | Hypothesis card styles |

---

## Task 1: Add `compressed_facts` table to WorldModelStore

**Files:**
- Modify: `src/mypeice/agents/investment/world_model_store.py`
- Test: `tests/test_world_model_store.py` (append to existing file)

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_world_model_store.py`:

```python
# ── compressed_facts ────────────────────────────────────────────────────────

def test_save_compressed_fact_returns_id() -> None:
    s = _store()
    fact_id = s.save_compressed_fact(
        as_of="2026-06-04",
        fact_type="single_name_shock",
        title="AVGO-specific reset, not broad AI unwind",
        summary="AVGO fell 14% on earnings miss; NVDA flat and QQQ risk-on.",
        affected_tickers=["AVGO", "NVDA", "QQQ"],
        evidence_event_ids=[],
        evidence_observation_ids=[],
        price_evidence={"AVGO": -14.0, "NVDA": 0.2, "QQQ": 0.5},
        confidence="moderate",
        materiality="high",
        market_channel="price",
    )
    assert isinstance(fact_id, str) and len(fact_id) == 16

def test_save_compressed_fact_deduplicates() -> None:
    s = _store()
    kwargs = dict(
        as_of="2026-06-04",
        fact_type="single_name_shock",
        title="AVGO-specific reset",
        summary="Test",
        affected_tickers=["AVGO"],
        evidence_event_ids=[],
        evidence_observation_ids=[],
        price_evidence={},
        confidence="low",
        materiality="low",
        market_channel="price",
    )
    id1 = s.save_compressed_fact(**kwargs)
    id2 = s.save_compressed_fact(**kwargs)
    assert id1 == id2

def test_get_compressed_facts_for_date() -> None:
    s = _store()
    s.save_compressed_fact(
        as_of="2026-06-04",
        fact_type="sector_dispersion",
        title="Software holds leadership",
        summary="IGV flat while SMH -3%",
        affected_tickers=["IGV", "SMH"],
        evidence_event_ids=[],
        evidence_observation_ids=[],
        price_evidence={"IGV": 0.0, "SMH": -3.0},
        confidence="high",
        materiality="high",
        market_channel="rs",
    )
    facts = s.get_compressed_facts_for_date("2026-06-04")
    assert len(facts) == 1
    assert facts[0]["title"] == "Software holds leadership"
    assert "IGV" in facts[0]["affected_tickers"]
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd /Users/simonwang/Desktop/MYPEICE
source .venv/bin/activate
pytest tests/test_world_model_store.py::test_save_compressed_fact_returns_id -v
```
Expected: `AttributeError: 'WorldModelStore' object has no attribute 'save_compressed_fact'`

- [ ] **Step 3: Add `compressed_facts` table + methods to WorldModelStore**

In `src/mypeice/agents/investment/world_model_store.py`, add the following inside `_ensure_schema` (after the existing `sympathy_edges` block):

```python
            conn.execute("""
                CREATE TABLE IF NOT EXISTS compressed_facts (
                    id                       TEXT PRIMARY KEY,
                    as_of                    TEXT NOT NULL,
                    fact_type                TEXT NOT NULL,
                    title                    TEXT NOT NULL,
                    summary                  TEXT NOT NULL DEFAULT '',
                    affected_tickers_json    TEXT NOT NULL DEFAULT '[]',
                    evidence_event_ids_json  TEXT NOT NULL DEFAULT '[]',
                    evidence_obs_ids_json    TEXT NOT NULL DEFAULT '[]',
                    price_evidence_json      TEXT NOT NULL DEFAULT '{}',
                    confidence               TEXT NOT NULL DEFAULT 'low',
                    materiality              TEXT NOT NULL DEFAULT 'low',
                    market_channel           TEXT NOT NULL DEFAULT 'price',
                    created_at               TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_compressed_facts_as_of
                ON compressed_facts(as_of DESC)
            """)
```

Then add these methods to the `WorldModelStore` class (after `get_recent_outcomes`):

```python
    # ── compressed_facts ──────────────────────────────────────────────────────

    def save_compressed_fact(
        self,
        *,
        as_of: str,
        fact_type: str,
        title: str,
        summary: str,
        affected_tickers: list[str],
        evidence_event_ids: list[str],
        evidence_observation_ids: list[str],
        price_evidence: dict[str, Any],
        confidence: str,
        materiality: str,
        market_channel: str,
    ) -> str:
        key = f"{as_of}|{fact_type}|{title}"
        fact_id = hashlib.sha256(key.encode()).hexdigest()[:16]
        created_at = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO compressed_facts
                    (id, as_of, fact_type, title, summary,
                     affected_tickers_json, evidence_event_ids_json,
                     evidence_obs_ids_json, price_evidence_json,
                     confidence, materiality, market_channel, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fact_id, as_of, fact_type, title, summary,
                    json.dumps([t.upper() for t in affected_tickers]),
                    json.dumps(evidence_event_ids),
                    json.dumps(evidence_observation_ids),
                    json.dumps(price_evidence),
                    confidence, materiality, market_channel, created_at,
                ),
            )
        return fact_id

    def get_compressed_facts_for_date(self, as_of: str) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, as_of, fact_type, title, summary,
                       affected_tickers_json, evidence_event_ids_json,
                       evidence_obs_ids_json, price_evidence_json,
                       confidence, materiality, market_channel, created_at
                FROM compressed_facts
                WHERE as_of = ?
                ORDER BY materiality DESC, created_at DESC
                """,
                (as_of,),
            ).fetchall()
        result = []
        for r in rows:
            d = self.store.row_to_dict(r)
            d["affected_tickers"] = json.loads(d.pop("affected_tickers_json"))
            d["evidence_event_ids"] = json.loads(d.pop("evidence_event_ids_json"))
            d["evidence_observation_ids"] = json.loads(d.pop("evidence_obs_ids_json"))
            d["price_evidence"] = json.loads(d.pop("price_evidence_json"))
            result.append(d)
        return result

    def get_compressed_facts_range(
        self, *, from_date: str, to_date: str
    ) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, as_of, fact_type, title, summary,
                       affected_tickers_json, evidence_event_ids_json,
                       evidence_obs_ids_json, price_evidence_json,
                       confidence, materiality, market_channel, created_at
                FROM compressed_facts
                WHERE as_of >= ? AND as_of <= ?
                ORDER BY as_of DESC, materiality DESC
                """,
                (from_date, to_date),
            ).fetchall()
        result = []
        for r in rows:
            d = self.store.row_to_dict(r)
            d["affected_tickers"] = json.loads(d.pop("affected_tickers_json"))
            d["evidence_event_ids"] = json.loads(d.pop("evidence_event_ids_json"))
            d["evidence_observation_ids"] = json.loads(d.pop("evidence_obs_ids_json"))
            d["price_evidence"] = json.loads(d.pop("price_evidence_json"))
            result.append(d)
        return result
```

- [ ] **Step 4: Run the tests to verify they pass**

```bash
pytest tests/test_world_model_store.py::test_save_compressed_fact_returns_id tests/test_world_model_store.py::test_save_compressed_fact_deduplicates tests/test_world_model_store.py::test_get_compressed_facts_for_date -v
```
Expected: 3 PASSED

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/world_model_store.py tests/test_world_model_store.py
git commit -m "feat(world-model): add compressed_facts table + CRUD to WorldModelStore"
```

---

## Task 2: Add `rs_snapshots` table to WorldModelStore

**Files:**
- Modify: `src/mypeice/agents/investment/world_model_store.py`
- Test: `tests/test_world_model_store.py` (append)

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_world_model_store.py`:

```python
# ── rs_snapshots ────────────────────────────────────────────────────────────

def test_save_rs_snapshot_returns_row_count() -> None:
    s = _store()
    rows = [
        {"ticker": "NVDA", "rs_1d": 2.1, "rs_5d": 4.3, "rs_score": 72.0,
         "rs_status": "strong", "change_pct": 3.0, "rank": 1, "percentile": 95.0},
        {"ticker": "AVGO", "rs_1d": -5.2, "rs_5d": -8.0, "rs_score": 22.0,
         "rs_status": "rejected", "change_pct": -6.0, "rank": 10, "percentile": 5.0},
    ]
    saved = s.save_rs_snapshots("2026-06-04", "QQQ", rows)
    assert saved == 2

def test_get_rs_snapshot_for_date() -> None:
    s = _store()
    rows = [
        {"ticker": "NVDA", "rs_1d": 2.1, "rs_5d": 4.3, "rs_score": 72.0,
         "rs_status": "strong", "change_pct": 3.0, "rank": 1, "percentile": 95.0},
    ]
    s.save_rs_snapshots("2026-06-04", "QQQ", rows)
    snaps = s.get_rs_snapshots_for_date("2026-06-04")
    assert len(snaps) == 1
    assert snaps[0]["ticker"] == "NVDA"
    assert snaps[0]["rs_status"] == "strong"
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pytest tests/test_world_model_store.py::test_save_rs_snapshot_returns_row_count -v
```
Expected: `AttributeError: 'WorldModelStore' object has no attribute 'save_rs_snapshots'`

- [ ] **Step 3: Add `rs_snapshots` table + methods**

In `_ensure_schema` (after the `compressed_facts` block), add:

```python
            conn.execute("""
                CREATE TABLE IF NOT EXISTS rs_snapshots (
                    id          TEXT PRIMARY KEY,
                    as_of       TEXT NOT NULL,
                    benchmark   TEXT NOT NULL DEFAULT 'QQQ',
                    ticker      TEXT NOT NULL,
                    change_pct  REAL NOT NULL DEFAULT 0.0,
                    rs_1d       REAL NOT NULL DEFAULT 0.0,
                    rs_5d       REAL,
                    rs_score    REAL NOT NULL DEFAULT 50.0,
                    rs_status   TEXT NOT NULL DEFAULT 'neutral',
                    rank        INTEGER NOT NULL DEFAULT 0,
                    percentile  REAL NOT NULL DEFAULT 50.0,
                    created_at  TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_rs_snapshots_date
                ON rs_snapshots(as_of DESC, ticker)
            """)
```

Add to `WorldModelStore` class:

```python
    # ── rs_snapshots ──────────────────────────────────────────────────────────

    def save_rs_snapshots(
        self,
        as_of: str,
        benchmark: str,
        rows: list[dict[str, Any]],
    ) -> int:
        created_at = datetime.now(timezone.utc).isoformat()
        with self.store.connect() as conn:
            before = conn.total_changes
            for row in rows:
                ticker = str(row["ticker"]).upper()
                snap_id = hashlib.sha256(
                    f"{as_of}|{benchmark}|{ticker}".encode()
                ).hexdigest()[:16]
                conn.execute(
                    """
                    INSERT OR REPLACE INTO rs_snapshots
                        (id, as_of, benchmark, ticker, change_pct,
                         rs_1d, rs_5d, rs_score, rs_status, rank, percentile, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snap_id, as_of, benchmark.upper(), ticker,
                        float(row.get("change_pct") or 0.0),
                        float(row.get("rs_1d") or 0.0),
                        row.get("rs_5d"),
                        float(row.get("rs_score") or 50.0),
                        str(row.get("rs_status") or "neutral"),
                        int(row.get("rank") or 0),
                        float(row.get("percentile") or 50.0),
                        created_at,
                    ),
                )
            return conn.total_changes - before

    def get_rs_snapshots_for_date(
        self, as_of: str, *, benchmark: str = "QQQ"
    ) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, as_of, benchmark, ticker, change_pct,
                       rs_1d, rs_5d, rs_score, rs_status, rank, percentile
                FROM rs_snapshots
                WHERE as_of = ? AND benchmark = ?
                ORDER BY rank ASC
                """,
                (as_of, benchmark.upper()),
            ).fetchall()
        return [self.store.row_to_dict(r) for r in rows]
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/test_world_model_store.py::test_save_rs_snapshot_returns_row_count tests/test_world_model_store.py::test_get_rs_snapshot_for_date -v
```
Expected: 2 PASSED

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/world_model_store.py tests/test_world_model_store.py
git commit -m "feat(world-model): add rs_snapshots table + CRUD to WorldModelStore"
```

---

## Task 3: EventCompressionService

The service reads `interpreted_events` and `price_bars_cache` for a given date, groups high-materiality signals, merges overlapping tickers, and writes ≤7 `compressed_facts` per day. It is rule-based — no LLM.

**Files:**
- Create: `src/mypeice/agents/investment/event_compression.py`
- Create: `tests/test_event_compression.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_event_compression.py`:

```python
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
    result = svc.compress_day("2026-06-04")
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
    result = svc.compress_day("2026-06-04")
    facts = s.get_compressed_facts_for_date("2026-06-04")
    for f in facts:
        assert f["materiality"] != "high"
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pytest tests/test_event_compression.py -v
```
Expected: `ModuleNotFoundError: No module named 'mypeice.agents.investment.event_compression'`

- [ ] **Step 3: Implement EventCompressionService**

Create `src/mypeice/agents/investment/event_compression.py`:

```python
from __future__ import annotations

from typing import Any

from mypeice.agents.investment.world_model_store import WorldModelStore

MAX_FACTS_PER_DAY = 7

_MATERIALITY_TIER_RANK = {"tier1": 3, "tier2": 2, "tier3": 1}
_CONFIDENCE_RANK = {"high": 3, "moderate": 2, "low": 1}

_FACT_TYPE_MAP = {
    "earnings_miss": "single_name_shock",
    "earnings_beat": "single_name_shock",
    "earnings_guidance_cut": "single_name_shock",
    "earnings_guidance_raise": "single_name_shock",
    "macro_data": "macro_shift",
    "fed_commentary": "macro_shift",
    "sector_rotation": "relative_strength_rotation",
    "rs_dispersion": "sector_dispersion",
}


class EventCompressionService:
    """Compress raw interpreted_events into ≤7 high-density compressed_facts per day."""

    def __init__(self, wm_store: WorldModelStore) -> None:
        self.wm_store = wm_store

    def compress_day(self, as_of: str) -> dict[str, Any]:
        events = self.wm_store.get_events_for_date(as_of)
        if not events:
            return {"as_of": as_of, "facts_saved": 0, "facts": []}

        scored = sorted(
            events,
            key=lambda e: (
                _MATERIALITY_TIER_RANK.get(e.get("materiality_tier", "tier3"), 1),
                _CONFIDENCE_RANK.get(e.get("confidence", "low"), 1),
            ),
            reverse=True,
        )

        groups = _group_events(scored)
        candidate_facts = [_group_to_fact(g, as_of) for g in groups[:MAX_FACTS_PER_DAY]]

        saved_ids = []
        for fact in candidate_facts:
            fact_id = self.wm_store.save_compressed_fact(
                as_of=fact["as_of"],
                fact_type=fact["fact_type"],
                title=fact["title"],
                summary=fact["summary"],
                affected_tickers=fact["affected_tickers"],
                evidence_event_ids=fact["evidence_event_ids"],
                evidence_observation_ids=[],
                price_evidence={},
                confidence=fact["confidence"],
                materiality=fact["materiality"],
                market_channel=fact["market_channel"],
            )
            saved_ids.append(fact_id)

        facts = self.wm_store.get_compressed_facts_for_date(as_of)
        return {
            "as_of": as_of,
            "facts_saved": len(saved_ids),
            "facts": facts,
        }


# ── internal helpers ──────────────────────────────────────────────────────────

def _group_events(events: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group events by shared tickers or same event_type on the same day."""
    groups: list[list[dict[str, Any]]] = []
    used: set[str] = set()

    for event in events:
        if event["id"] in used:
            continue
        group = [event]
        used.add(event["id"])
        event_tickers = set(event.get("affected_tickers") or [])
        event_type = event.get("event_type", "")

        for other in events:
            if other["id"] in used:
                continue
            other_tickers = set(other.get("affected_tickers") or [])
            same_type = other.get("event_type", "") == event_type
            overlap = bool(event_tickers & other_tickers)
            if overlap or same_type:
                group.append(other)
                used.add(other["id"])
        groups.append(group)

    return groups


def _group_to_fact(group: list[dict[str, Any]], as_of: str) -> dict[str, Any]:
    anchor = group[0]
    all_tickers: list[str] = []
    for e in group:
        all_tickers.extend(e.get("affected_tickers") or [])
    tickers = list(dict.fromkeys(all_tickers))  # dedup, preserve order

    event_type = anchor.get("event_type", "unknown")
    fact_type = _FACT_TYPE_MAP.get(event_type, "single_name_shock")
    if len(tickers) > 2:
        fact_type = "sector_dispersion"

    confidence = anchor.get("confidence", "low")
    materiality_tier = anchor.get("materiality_tier", "tier3")
    materiality = {"tier1": "high", "tier2": "medium", "tier3": "low"}.get(
        materiality_tier, "low"
    )
    direction = anchor.get("direction", "neutral")
    mechanism = anchor.get("expected_mechanism", "")
    title = _build_title(tickers, event_type, direction, mechanism)
    summary = _build_summary(group, tickers, direction)

    return {
        "as_of": as_of,
        "fact_type": fact_type,
        "title": title,
        "summary": summary,
        "affected_tickers": tickers[:10],
        "evidence_event_ids": [e["id"] for e in group],
        "confidence": confidence,
        "materiality": materiality,
        "market_channel": anchor.get("market_channel", "price"),
    }


def _build_title(
    tickers: list[str], event_type: str, direction: str, mechanism: str
) -> str:
    ticker_str = "/".join(tickers[:3])
    if mechanism:
        return f"{ticker_str}: {mechanism[:80]}"
    return f"{ticker_str} {event_type} ({direction})"


def _build_summary(
    group: list[dict[str, Any]], tickers: list[str], direction: str
) -> str:
    lines = [f"Direction: {direction}. Tickers: {', '.join(tickers[:5])}."]
    for e in group[:3]:
        src = e.get("source_title", "")
        if src:
            lines.append(f"- {src[:100]}")
    return " ".join(lines)
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/test_event_compression.py -v
```
Expected: 4 PASSED

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/event_compression.py tests/test_event_compression.py
git commit -m "feat(compression): add EventCompressionService with rule-based daily fact compression"
```

---

## Task 4: HypothesisTracker DB + CRUD

**Files:**
- Create: `src/mypeice/agents/investment/hypothesis_tracker.py`
- Create: `tests/test_hypothesis_tracker.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_hypothesis_tracker.py`:

```python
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
                      "NVDA breaks down below SMH"],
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
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pytest tests/test_hypothesis_tracker.py -v
```
Expected: `ModuleNotFoundError: No module named 'mypeice.agents.investment.hypothesis_tracker'`

- [ ] **Step 3: Implement HypothesisTracker**

Create `src/mypeice/agents/investment/hypothesis_tracker.py`:

```python
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator

DEFAULT_HYPOTHESIS_DB_PATH = Path.home() / ".mypeice" / "hypothesis_tracker.sqlite3"

VALID_STATUSES = {"active", "confirmed", "invalidated", "expired"}


class HypothesisTracker:
    """Owns hypotheses and their evaluation outcomes in a dedicated SQLite DB."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        env_path = os.getenv("MYPEICE_HYPOTHESIS_DB")
        self.db_path = Path(db_path or env_path or DEFAULT_HYPOTHESIS_DB_PATH)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._ensure_schema()

    @contextmanager
    def connect(self) -> Generator[sqlite3.Connection, None, None]:
        conn = sqlite3.connect(str(self.db_path), timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ── hypotheses ────────────────────────────────────────────────────────────

    def create_hypothesis(
        self,
        *,
        as_of: str,
        title: str,
        thesis: str,
        affected_tickers: list[str],
        linked_fact_ids: list[str],
        linked_event_ids: list[str],
        evidence: dict[str, Any],
        expected_window_days: int,
        expected_direction: str,
        confidence: str,
        invalidators: list[str],
        created_by: str,
    ) -> str:
        key = f"{as_of}|{title}"
        hyp_id = hashlib.sha256(key.encode()).hexdigest()[:16]
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO hypotheses
                    (id, as_of, title, thesis, affected_tickers_json,
                     linked_fact_ids_json, linked_event_ids_json,
                     evidence_json, expected_window_days, expected_direction,
                     confidence, invalidators_json, status, created_by,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)
                """,
                (
                    hyp_id, as_of, title, thesis,
                    json.dumps([t.upper() for t in affected_tickers]),
                    json.dumps(linked_fact_ids),
                    json.dumps(linked_event_ids),
                    json.dumps(evidence),
                    int(expected_window_days),
                    expected_direction,
                    confidence,
                    json.dumps(invalidators),
                    created_by, now, now,
                ),
            )
        return hyp_id

    def get_active_hypotheses(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM hypotheses
                WHERE status = 'active'
                ORDER BY as_of DESC, created_at DESC
                """
            ).fetchall()
        return [_decode_hypothesis(dict(r)) for r in rows]

    def list_hypotheses(
        self,
        *,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM hypotheses WHERE status=? ORDER BY as_of DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM hypotheses ORDER BY as_of DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [_decode_hypothesis(dict(r)) for r in rows]

    def get_hypothesis(self, hyp_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM hypotheses WHERE id=?", (hyp_id,)
            ).fetchone()
        return _decode_hypothesis(dict(row)) if row else None

    def update_hypothesis_status(
        self, hyp_id: str, *, status: str
    ) -> None:
        if status not in VALID_STATUSES:
            raise ValueError(f"status must be one of {VALID_STATUSES}, got {status!r}")
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            conn.execute(
                "UPDATE hypotheses SET status=?, updated_at=? WHERE id=?",
                (status, now, hyp_id),
            )

    # ── hypothesis_outcomes ───────────────────────────────────────────────────

    def save_hypothesis_outcome(
        self,
        *,
        hypothesis_id: str,
        evaluated_at: str,
        horizon_days: int,
        result: str,
        price_evidence: dict[str, Any],
        rs_evidence: dict[str, Any],
        invalidator_triggered: bool,
        conclusion: str,
    ) -> str:
        outcome_id = hashlib.sha256(
            f"{hypothesis_id}|{evaluated_at}|{horizon_days}".encode()
        ).hexdigest()[:16]
        with self.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO hypothesis_outcomes
                    (id, hypothesis_id, evaluated_at, horizon_days, result,
                     price_evidence_json, rs_evidence_json,
                     invalidator_triggered, conclusion)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    outcome_id, hypothesis_id, evaluated_at, int(horizon_days),
                    result,
                    json.dumps(price_evidence),
                    json.dumps(rs_evidence),
                    1 if invalidator_triggered else 0,
                    conclusion,
                ),
            )
        return outcome_id

    def get_outcomes_for_hypothesis(
        self, hyp_id: str
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, hypothesis_id, evaluated_at, horizon_days, result,
                       price_evidence_json, rs_evidence_json,
                       invalidator_triggered, conclusion
                FROM hypothesis_outcomes
                WHERE hypothesis_id=?
                ORDER BY evaluated_at DESC
                """,
                (hyp_id,),
            ).fetchall()
        result = []
        for r in rows:
            d = dict(r)
            d["price_evidence"] = json.loads(d.pop("price_evidence_json"))
            d["rs_evidence"] = json.loads(d.pop("rs_evidence_json"))
            d["invalidator_triggered"] = bool(d["invalidator_triggered"])
            result.append(d)
        return result

    def get_unevaluated_hypotheses(
        self, *, horizon_days: int, before_date: str
    ) -> list[dict[str, Any]]:
        """Return active hypotheses whose window has elapsed but lack an outcome for horizon_days."""
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT h.* FROM hypotheses h
                WHERE h.status = 'active'
                  AND date(h.as_of, '+' || h.expected_window_days || ' days') <= ?
                  AND h.id NOT IN (
                      SELECT hypothesis_id FROM hypothesis_outcomes
                      WHERE horizon_days = ?
                  )
                ORDER BY h.as_of ASC
                """,
                (before_date, horizon_days),
            ).fetchall()
        return [_decode_hypothesis(dict(r)) for r in rows]

    # ── schema ────────────────────────────────────────────────────────────────

    def _ensure_schema(self) -> None:
        with self.connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS hypotheses (
                    id                    TEXT PRIMARY KEY,
                    as_of                 TEXT NOT NULL,
                    title                 TEXT NOT NULL,
                    thesis                TEXT NOT NULL DEFAULT '',
                    affected_tickers_json TEXT NOT NULL DEFAULT '[]',
                    linked_fact_ids_json  TEXT NOT NULL DEFAULT '[]',
                    linked_event_ids_json TEXT NOT NULL DEFAULT '[]',
                    evidence_json         TEXT NOT NULL DEFAULT '{}',
                    expected_window_days  INTEGER NOT NULL DEFAULT 5,
                    expected_direction    TEXT NOT NULL DEFAULT 'outperform',
                    confidence            TEXT NOT NULL DEFAULT 'low',
                    invalidators_json     TEXT NOT NULL DEFAULT '[]',
                    status                TEXT NOT NULL DEFAULT 'active',
                    created_by            TEXT NOT NULL DEFAULT '',
                    created_at            TEXT NOT NULL,
                    updated_at            TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_hypotheses_status_date
                ON hypotheses(status, as_of DESC)
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS hypothesis_outcomes (
                    id                  TEXT PRIMARY KEY,
                    hypothesis_id       TEXT NOT NULL,
                    evaluated_at        TEXT NOT NULL,
                    horizon_days        INTEGER NOT NULL DEFAULT 5,
                    result              TEXT NOT NULL DEFAULT 'pending',
                    price_evidence_json TEXT NOT NULL DEFAULT '{}',
                    rs_evidence_json    TEXT NOT NULL DEFAULT '{}',
                    invalidator_triggered INTEGER NOT NULL DEFAULT 0,
                    conclusion          TEXT NOT NULL DEFAULT ''
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_hypothesis_outcomes_hyp_id
                ON hypothesis_outcomes(hypothesis_id)
            """)


# ── helpers ───────────────────────────────────────────────────────────────────

def _decode_hypothesis(d: dict[str, Any]) -> dict[str, Any]:
    d["affected_tickers"] = json.loads(d.pop("affected_tickers_json", "[]"))
    d["linked_fact_ids"] = json.loads(d.pop("linked_fact_ids_json", "[]"))
    d["linked_event_ids"] = json.loads(d.pop("linked_event_ids_json", "[]"))
    d["evidence"] = json.loads(d.pop("evidence_json", "{}"))
    d["invalidators"] = json.loads(d.pop("invalidators_json", "[]"))
    return d
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/test_hypothesis_tracker.py -v
```
Expected: 4 PASSED

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/hypothesis_tracker.py tests/test_hypothesis_tracker.py
git commit -m "feat(hypothesis): add HypothesisTracker with hypotheses + outcomes tables"
```

---

## Task 5: Auto-generate hypothesis candidates from compressed facts

`EventCompressionService.compress_day` should optionally write hypothesis candidates into `HypothesisTracker` when it finds high-materiality compressed facts.

**Files:**
- Modify: `src/mypeice/agents/investment/event_compression.py`
- Modify: `tests/test_event_compression.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_event_compression.py`:

```python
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
    svc.compress_day("2026-06-04")
    active = tracker.get_active_hypotheses()
    assert len(active) >= 1
    assert active[0]["created_by"] == "event_compression"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_event_compression.py::test_compress_writes_hypothesis_candidates_for_high_materiality -v
```
Expected: TypeError (EventCompressionService doesn't accept hypothesis_tracker)

- [ ] **Step 3: Update EventCompressionService to accept optional HypothesisTracker**

In `src/mypeice/agents/investment/event_compression.py`:

Replace the `__init__` and `compress_day` methods:

```python
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mypeice.agents.investment.world_model_store import WorldModelStore

if TYPE_CHECKING:
    from mypeice.agents.investment.hypothesis_tracker import HypothesisTracker

MAX_FACTS_PER_DAY = 7

_MATERIALITY_TIER_RANK = {"tier1": 3, "tier2": 2, "tier3": 1}
_CONFIDENCE_RANK = {"high": 3, "moderate": 2, "low": 1}

_FACT_TYPE_MAP = {
    "earnings_miss": "single_name_shock",
    "earnings_beat": "single_name_shock",
    "earnings_guidance_cut": "single_name_shock",
    "earnings_guidance_raise": "single_name_shock",
    "macro_data": "macro_shift",
    "fed_commentary": "macro_shift",
    "sector_rotation": "relative_strength_rotation",
    "rs_dispersion": "sector_dispersion",
}

_EXPECTED_DIRECTION_MAP = {
    "bullish": "outperform",
    "bearish": "underperform",
    "neutral": "neutral",
}


class EventCompressionService:
    """Compress raw interpreted_events into ≤7 high-density compressed_facts per day."""

    def __init__(
        self,
        wm_store: WorldModelStore,
        hypothesis_tracker: HypothesisTracker | None = None,
    ) -> None:
        self.wm_store = wm_store
        self.hypothesis_tracker = hypothesis_tracker

    def compress_day(self, as_of: str) -> dict[str, Any]:
        events = self.wm_store.get_events_for_date(as_of)
        if not events:
            return {"as_of": as_of, "facts_saved": 0, "hypotheses_created": 0, "facts": []}

        scored = sorted(
            events,
            key=lambda e: (
                _MATERIALITY_TIER_RANK.get(e.get("materiality_tier", "tier3"), 1),
                _CONFIDENCE_RANK.get(e.get("confidence", "low"), 1),
            ),
            reverse=True,
        )

        groups = _group_events(scored)
        candidate_facts = [_group_to_fact(g, as_of) for g in groups[:MAX_FACTS_PER_DAY]]

        saved_fact_ids = []
        hypotheses_created = 0
        for fact in candidate_facts:
            fact_id = self.wm_store.save_compressed_fact(
                as_of=fact["as_of"],
                fact_type=fact["fact_type"],
                title=fact["title"],
                summary=fact["summary"],
                affected_tickers=fact["affected_tickers"],
                evidence_event_ids=fact["evidence_event_ids"],
                evidence_observation_ids=[],
                price_evidence={},
                confidence=fact["confidence"],
                materiality=fact["materiality"],
                market_channel=fact["market_channel"],
            )
            saved_fact_ids.append(fact_id)

            if (
                self.hypothesis_tracker is not None
                and fact["materiality"] == "high"
                and fact["confidence"] in ("high", "moderate")
            ):
                self._create_hypothesis_candidate(fact, fact_id, as_of)
                hypotheses_created += 1

        facts = self.wm_store.get_compressed_facts_for_date(as_of)
        return {
            "as_of": as_of,
            "facts_saved": len(saved_fact_ids),
            "hypotheses_created": hypotheses_created,
            "facts": facts,
        }

    def _create_hypothesis_candidate(
        self, fact: dict[str, Any], fact_id: str, as_of: str
    ) -> None:
        assert self.hypothesis_tracker is not None
        direction = _EXPECTED_DIRECTION_MAP.get(
            fact.get("direction", "neutral"), "neutral"
        )
        invalidators = _default_invalidators(fact)
        self.hypothesis_tracker.create_hypothesis(
            as_of=as_of,
            title=fact["title"],
            thesis=fact["summary"],
            affected_tickers=fact["affected_tickers"],
            linked_fact_ids=[fact_id],
            linked_event_ids=fact["evidence_event_ids"],
            evidence={},
            expected_window_days=5,
            expected_direction=direction,
            confidence=fact["confidence"],
            invalidators=invalidators,
            created_by="event_compression",
        )
```

Also update the module-level imports at the top of the file (before class definition):

```python
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mypeice.agents.investment.world_model_store import WorldModelStore

if TYPE_CHECKING:
    from mypeice.agents.investment.hypothesis_tracker import HypothesisTracker
```

And add these helpers at the bottom of the file (after `_build_summary`):

```python
def _default_invalidators(fact: dict[str, Any]) -> list[str]:
    tickers = fact.get("affected_tickers", [])
    ticker_str = "/".join(tickers[:2])
    if fact.get("fact_type") == "single_name_shock":
        return [
            f"{ticker_str} fully recovers within 2 sessions",
            "Sector or market context reverses sharply",
        ]
    if fact.get("fact_type") == "sector_dispersion":
        return [
            "Dispersion collapses — laggards reverse with volume",
            "Leaders sell off on heavy distribution",
        ]
    return [f"{ticker_str} reverses the move within 3 sessions"]
```

- [ ] **Step 4: Run all event_compression tests**

```bash
pytest tests/test_event_compression.py -v
```
Expected: 5 PASSED

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/event_compression.py tests/test_event_compression.py
git commit -m "feat(compression): auto-generate hypothesis candidates for high-materiality facts"
```

---

## Task 6: HypothesisEvaluator (daily rule-based scoring)

**Files:**
- Create: `src/mypeice/agents/investment/hypothesis_evaluator.py`
- Create: `tests/test_hypothesis_evaluator.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_hypothesis_evaluator.py`:

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pytest tests/test_hypothesis_evaluator.py -v
```
Expected: `ModuleNotFoundError: No module named 'mypeice.agents.investment.hypothesis_evaluator'`

- [ ] **Step 3: Implement HypothesisEvaluator**

Create `src/mypeice/agents/investment/hypothesis_evaluator.py`:

```python
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from mypeice.agents.investment.hypothesis_tracker import HypothesisTracker

HORIZONS = (5, 10)


class HypothesisEvaluator:
    """Daily rule-based evaluator for active hypotheses."""

    def __init__(
        self,
        tracker: HypothesisTracker,
        price_service: Any,
        *,
        benchmark: str = "QQQ",
    ) -> None:
        self.tracker = tracker
        self.price_service = price_service
        self.benchmark = benchmark.upper()

    def run_daily_evaluation(self, *, as_of: str) -> dict[str, Any]:
        evaluated = 0
        skipped = 0
        errors: list[dict[str, Any]] = []

        for horizon in HORIZONS:
            eligible = self.tracker.get_unevaluated_hypotheses(
                horizon_days=horizon, before_date=as_of
            )
            for hyp in eligible:
                try:
                    result = self.evaluate_hypothesis(
                        hyp["id"], as_of=as_of, horizon_days=horizon
                    )
                    if result["result"] != "pending":
                        evaluated += 1
                    else:
                        skipped += 1
                except Exception as exc:
                    errors.append({"hypothesis_id": hyp["id"], "error": str(exc)})
                    skipped += 1

        return {
            "as_of": as_of,
            "evaluated": evaluated,
            "skipped": skipped,
            "errors": errors,
        }

    def evaluate_hypothesis(
        self,
        hyp_id: str,
        *,
        as_of: str,
        horizon_days: int | None = None,
    ) -> dict[str, Any]:
        hyp = self.tracker.get_hypothesis(hyp_id)
        if hyp is None:
            return {"hypothesis_id": hyp_id, "result": "pending", "error": "not_found"}

        window = horizon_days or hyp["expected_window_days"]
        signal_day = date.fromisoformat(str(hyp["as_of"])[:10])
        eval_day = date.fromisoformat(as_of[:10])

        # Gather price returns for each affected ticker
        tickers = hyp.get("affected_tickers") or []
        price_evidence: dict[str, float] = {}
        for ticker in tickers:
            ret = _return_over_window(self.price_service, ticker, signal_day, eval_day)
            if ret is not None:
                price_evidence[ticker] = ret

        benchmark_ret = _return_over_window(
            self.price_service, self.benchmark, signal_day, eval_day
        )

        result = _classify_result(
            hyp["expected_direction"],
            tickers,
            price_evidence,
            benchmark_ret,
        )
        conclusion = _build_conclusion(hyp, price_evidence, benchmark_ret, result)

        outcome_id = self.tracker.save_hypothesis_outcome(
            hypothesis_id=hyp_id,
            evaluated_at=as_of,
            horizon_days=window,
            result=result,
            price_evidence=price_evidence,
            rs_evidence={},
            invalidator_triggered=(result == "invalidated"),
            conclusion=conclusion,
        )

        if result in ("confirmed", "invalidated"):
            self.tracker.update_hypothesis_status(hyp_id, status=result)

        return {
            "hypothesis_id": hyp_id,
            "outcome_id": outcome_id,
            "result": result,
            "price_evidence": price_evidence,
            "benchmark_return": benchmark_ret,
            "conclusion": conclusion,
        }


# ── helpers ───────────────────────────────────────────────────────────────────

def _return_over_window(
    price_service: Any,
    ticker: str,
    signal_day: date,
    eval_day: date,
) -> float | None:
    end = eval_day + timedelta(days=2)
    try:
        rows = price_service.get_price_range(
            ticker, signal_day.isoformat(), end.isoformat()
        )
    except Exception:
        return None
    if not rows:
        return None
    closes = [float(r["close"]) for r in rows if r.get("close")]
    if len(closes) < 2:
        return None
    return round((closes[-1] - closes[0]) / closes[0] * 100, 3)


def _classify_result(
    expected_direction: str,
    tickers: list[str],
    price_evidence: dict[str, float],
    benchmark_ret: float | None,
) -> str:
    if not price_evidence:
        return "pending"

    rets = list(price_evidence.values())
    avg_ret = sum(rets) / len(rets)
    bm = benchmark_ret or 0.0

    if expected_direction == "outperform":
        if avg_ret > bm + 1.0:
            return "confirmed"
        if avg_ret < bm - 2.0:
            return "invalidated"
        return "pending"

    if expected_direction == "underperform":
        if avg_ret < bm - 1.0:
            return "confirmed"
        if avg_ret > bm + 2.0:
            return "invalidated"
        return "pending"

    return "pending"


def _build_conclusion(
    hyp: dict[str, Any],
    price_evidence: dict[str, float],
    benchmark_ret: float | None,
    result: str,
) -> str:
    tickers = hyp.get("affected_tickers", [])
    bm = f"QQQ {benchmark_ret:+.1f}%" if benchmark_ret is not None else "QQQ N/A"
    parts = [f"Result: {result}. {bm}."]
    for ticker in tickers[:4]:
        ret = price_evidence.get(ticker)
        if ret is not None:
            parts.append(f"{ticker} {ret:+.1f}%.")
    return " ".join(parts)
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/test_hypothesis_evaluator.py -v
```
Expected: 3 PASSED

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/hypothesis_evaluator.py tests/test_hypothesis_evaluator.py
git commit -m "feat(hypothesis): add HypothesisEvaluator with rule-based daily scoring"
```

---

## Task 7: Advice Ledger — add `linked_hypothesis_ids` column

**Files:**
- Modify: `src/mypeice/agents/investment/agent_advice_ledger.py`
- Modify: `tests/test_agent_advice_ledger.py`

- [ ] **Step 1: Write the failing test**

Look at the existing test file for context. Read the first 30 lines of `tests/test_agent_advice_ledger.py`. Then append a test that verifies `linked_hypothesis_ids` survives a round-trip.

Add to the end of `tests/test_agent_advice_ledger.py`:

```python
def test_record_weekly_plan_with_linked_hypothesis_ids() -> None:
    """linked_hypothesis_ids persists in the advice row."""
    import pathlib, tempfile
    from mypeice.agents.investment.agent_advice_ledger import AgentAdviceLedger

    d = tempfile.mkdtemp()
    ledger = AgentAdviceLedger(db_path=pathlib.Path(d) / "ledger.db")
    plan = {
        "as_of": "2026-06-04",
        "generated_at": "2026-06-04T10:00:00Z",
        "regime": "risk_on",
        "actions": [
            {
                "ticker": "NVDA",
                "action": "hold",
                "allowed_action": "hold",
                "rank": 1,
                "planned_amount": 5000.0,
                "score": 80.0,
                "price_at_signal": 120.0,
                "confidence": "high",
                "theme": "AI_infra",
                "event_ids": [],
                "evidence": {},
                "features": {},
                "linked_hypothesis_ids": ["abc123", "def456"],
            }
        ],
    }
    ledger.record_weekly_plan(plan)
    rows = ledger.latest(limit=10)
    nvda_row = next((r for r in rows if r["ticker"] == "NVDA"), None)
    assert nvda_row is not None
    assert "abc123" in (nvda_row.get("linked_hypothesis_ids") or [])
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_agent_advice_ledger.py::test_record_weekly_plan_with_linked_hypothesis_ids -v
```
Expected: AssertionError (linked_hypothesis_ids not present or empty)

- [ ] **Step 3: Add `linked_hypothesis_ids` column + migration**

In `src/mypeice/agents/investment/agent_advice_ledger.py`, find the `_migrate` method (it creates `agent_advice_actions`). In the CREATE TABLE statement for `agent_advice_actions`, add `linked_hypothesis_ids_json TEXT NOT NULL DEFAULT '[]'` as the last column before the closing paren.

Then in the migration block (where other `ALTER TABLE` calls are made), add:

```python
            for col_def in [
                "linked_hypothesis_ids_json TEXT NOT NULL DEFAULT '[]'",
            ]:
                try:
                    conn.execute(
                        f"ALTER TABLE agent_advice_actions ADD COLUMN {col_def}"
                    )
                except Exception:
                    pass
```

Then find `_extract_advice_rows` (or the function that builds each advice row dict) and add this to the row-building logic. Look for where `rotation_status` and `rs_status` are set in the row dict, and add after them:

```python
                "linked_hypothesis_ids": row.get("linked_hypothesis_ids") or [],
```

In `record_weekly_plan`, find the `INSERT INTO agent_advice_actions` statement. Add `linked_hypothesis_ids_json` to the column list and `?` placeholder. Add to the values list:

```python
                        json.dumps(row.get("linked_hypothesis_ids") or [], default=str),
```

Also update the `ON CONFLICT DO UPDATE SET` clause to include:

```python
                        linked_hypothesis_ids_json=excluded.linked_hypothesis_ids_json,
```

In `_decode_row`, add:

```python
    lh = d.pop("linked_hypothesis_ids_json", "[]")
    d["linked_hypothesis_ids"] = json.loads(lh) if isinstance(lh, str) else (lh or [])
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/test_agent_advice_ledger.py -v
```
Expected: All tests pass (including the new one)

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/agent_advice_ledger.py tests/test_agent_advice_ledger.py
git commit -m "feat(ledger): add linked_hypothesis_ids column to agent_advice_actions"
```

---

## Task 8: API endpoints — compression trigger + hypothesis CRUD

**Files:**
- Modify: `src/mypeice/api/main.py`

Add the following imports and singletons. Near the top of `main.py` where other services are instantiated (around line 120), add:

```python
from mypeice.agents.investment.event_compression import EventCompressionService
from mypeice.agents.investment.hypothesis_tracker import HypothesisTracker
from mypeice.agents.investment.hypothesis_evaluator import HypothesisEvaluator
```

And near the singleton declarations (after `rs_engine = ...`):

```python
_wm_store = WorldModelStore()
_hypothesis_tracker = HypothesisTracker()
_compression_service = EventCompressionService(
    wm_store=_wm_store,
    hypothesis_tracker=_hypothesis_tracker,
)
_hypothesis_evaluator = HypothesisEvaluator(
    tracker=_hypothesis_tracker,
    price_service=price_service,
)
```

- [ ] **Step 1: Add `POST /investment/compression/compress-day`**

Add to `main.py` after the existing `/investment/market/relative-strength` endpoint:

```python
@app.post("/investment/compression/compress-day")
async def compress_day(as_of: str | None = None):
    target = as_of or datetime.now(timezone.utc).date().isoformat()
    try:
        result = _compression_service.compress_day(target)
        return result
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/investment/compression/facts")
async def get_compressed_facts(as_of: str | None = None):
    target = as_of or datetime.now(timezone.utc).date().isoformat()
    try:
        facts = _wm_store.get_compressed_facts_for_date(target)
        return {"as_of": target, "facts": facts, "count": len(facts)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
```

- [ ] **Step 2: Add hypothesis endpoints**

```python
@app.get("/investment/hypotheses")
async def list_hypotheses(status: str | None = None, limit: int = 50):
    try:
        hypotheses = _hypothesis_tracker.list_hypotheses(status=status, limit=limit)
        return {"hypotheses": hypotheses, "count": len(hypotheses)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/investment/hypotheses/active")
async def get_active_hypotheses():
    try:
        hypotheses = _hypothesis_tracker.get_active_hypotheses()
        return {"hypotheses": hypotheses, "count": len(hypotheses)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/investment/hypotheses/{hyp_id}")
async def get_hypothesis(hyp_id: str):
    hyp = _hypothesis_tracker.get_hypothesis(hyp_id)
    if hyp is None:
        raise HTTPException(status_code=404, detail="Hypothesis not found")
    outcomes = _hypothesis_tracker.get_outcomes_for_hypothesis(hyp_id)
    return {**hyp, "outcomes": outcomes}


@app.post("/investment/hypotheses/{hyp_id}/status")
async def update_hypothesis_status(hyp_id: str, status: str):
    try:
        _hypothesis_tracker.update_hypothesis_status(hyp_id, status=status)
        return {"updated": hyp_id, "status": status}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/investment/hypotheses/evaluate")
async def evaluate_hypotheses(as_of: str | None = None):
    target = as_of or datetime.now(timezone.utc).date().isoformat()
    try:
        summary = _hypothesis_evaluator.run_daily_evaluation(as_of=target)
        return summary
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
```

- [ ] **Step 3: Verify the server starts cleanly**

```bash
cd /Users/simonwang/Desktop/MYPEICE
source .venv/bin/activate
python -c "from mypeice.api.main import app; print('OK')"
```
Expected: `OK`

- [ ] **Step 4: Run full test suite to check for regressions**

```bash
pytest tests/ -x -q
```
Expected: all tests pass

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/api/main.py
git commit -m "feat(api): add /investment/compression/* and /investment/hypotheses/* endpoints"
```

---

## Task 9: Dashboard — Hypotheses panel (HTML + CSS)

**Files:**
- Modify: `src/mypeice/web/index.html`
- Modify: `src/mypeice/web/static/dashboard.css`

The context view already has `worldMemoryBoard`. We add a `hypotheses-panel` section above it.

- [ ] **Step 1: Add HTML section to context view**

In `src/mypeice/web/index.html`, find the `id="worldMemoryBoard"` element and its parent label. Insert before that block:

```html
<!-- Hypotheses Panel -->
<div id="hypotheses-panel" class="section-block" style="display:none;">
  <div class="section-header">
    <span id="hypotheses-panel-label" class="section-label">System Beliefs</span>
    <button id="hypotheses-refresh-btn" class="mini-btn">Refresh</button>
    <button id="hypotheses-evaluate-btn" class="mini-btn secondary">Evaluate</button>
  </div>
  <div id="compressed-facts-board" class="hypothesis-facts-board"></div>
  <div id="hypotheses-board" class="hypotheses-board"></div>
</div>
```

- [ ] **Step 2: Add CSS for hypothesis cards**

In `src/mypeice/web/static/dashboard.css`, append:

```css
/* ── Hypothesis Panel ─────────────────────────────────────────────────────── */
.hypotheses-board {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 12px;
}

.hypothesis-card {
  background: var(--card-bg, #1a1a2e);
  border: 1px solid var(--border-color, #2a2a4a);
  border-radius: 8px;
  padding: 12px 16px;
}

.hypothesis-card.confirmed {
  border-left: 3px solid #22c55e;
}

.hypothesis-card.invalidated {
  border-left: 3px solid #ef4444;
}

.hypothesis-card.active {
  border-left: 3px solid #3b82f6;
}

.hypothesis-card.expired {
  border-left: 3px solid #6b7280;
}

.hypothesis-card-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary, #e2e8f0);
  margin-bottom: 4px;
}

.hypothesis-card-meta {
  font-size: 11px;
  color: var(--text-muted, #94a3b8);
  margin-bottom: 6px;
}

.hypothesis-card-tickers {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-bottom: 6px;
}

.hypothesis-ticker-chip {
  background: var(--chip-bg, #2a2a4a);
  border-radius: 4px;
  padding: 2px 6px;
  font-size: 10px;
  font-weight: 600;
  color: var(--text-secondary, #cbd5e1);
}

.hypothesis-invalidators {
  font-size: 10px;
  color: var(--text-muted, #94a3b8);
}

.hypothesis-invalidators li {
  list-style: none;
  padding-left: 8px;
}

.hypothesis-invalidators li::before {
  content: "⚠ ";
}

.hypothesis-facts-board {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 12px;
}

.fact-row {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: 12px;
  padding: 6px 8px;
  background: var(--subtle-bg, #12122a);
  border-radius: 6px;
}

.fact-materiality-high { color: #f59e0b; font-weight: 700; }
.fact-materiality-medium { color: #60a5fa; }
.fact-materiality-low { color: #94a3b8; }
```

- [ ] **Step 3: Commit**

```bash
git add src/mypeice/web/index.html src/mypeice/web/static/dashboard.css
git commit -m "feat(dashboard): add hypotheses panel HTML and CSS to context view"
```

---

## Task 10: Dashboard — Hypotheses panel (JavaScript)

**Files:**
- Modify: `src/mypeice/web/static/dashboard.js`

- [ ] **Step 1: Add DOM references**

Near the top of `dashboard.js` where other `const` references are declared, add:

```javascript
const hypothesesPanel = document.getElementById("hypotheses-panel");
const hypothesesPanelLabel = document.getElementById("hypotheses-panel-label");
const hypothesesRefreshBtn = document.getElementById("hypotheses-refresh-btn");
const hypothesesEvaluateBtn = document.getElementById("hypotheses-evaluate-btn");
const compressedFactsBoard = document.getElementById("compressed-facts-board");
const hypothesesBoard = document.getElementById("hypotheses-board");
```

- [ ] **Step 2: Add fetch + render functions**

Add these functions (before or after the existing `worldMemory` functions — keep related things together):

```javascript
async function refreshHypotheses() {
  if (!hypothesesPanel) return;
  hypothesesPanel.style.display = "block";
  if (hypothesesPanelLabel) {
    hypothesesPanelLabel.textContent = "System Beliefs (loading…)";
  }

  const today = new Date().toISOString().slice(0, 10);

  try {
    const [factsResp, hypsResp] = await Promise.all([
      fetch(`/investment/compression/facts?as_of=${today}`),
      fetch("/investment/hypotheses/active"),
    ]);
    const factsData = await factsResp.json();
    const hypsData = await hypsResp.json();

    renderCompressedFacts(factsData.facts || []);
    renderHypotheses(hypsData.hypotheses || []);

    const count = (hypsData.hypotheses || []).length;
    if (hypothesesPanelLabel) {
      hypothesesPanelLabel.textContent = `System Beliefs — ${count} active hypothesis${count !== 1 ? "es" : ""}`;
    }
  } catch (e) {
    if (hypothesesPanelLabel) {
      hypothesesPanelLabel.textContent = "System Beliefs (error)";
    }
  }
}

function renderCompressedFacts(facts) {
  if (!compressedFactsBoard) return;
  if (!facts.length) {
    compressedFactsBoard.innerHTML = '<span style="color:#94a3b8;font-size:12px">No compressed facts for today.</span>';
    return;
  }
  compressedFactsBoard.innerHTML = facts.map(f => {
    const cls = `fact-materiality-${f.materiality || "low"}`;
    const tickers = (f.affected_tickers || []).slice(0, 4).join(", ");
    return `<div class="fact-row">
      <span class="${cls}">${f.materiality?.toUpperCase() || "LOW"}</span>
      <span style="flex:1">${escHtml(f.title)}</span>
      <span style="color:#94a3b8;font-size:10px">${escHtml(tickers)}</span>
    </div>`;
  }).join("");
}

function renderHypotheses(hypotheses) {
  if (!hypothesesBoard) return;
  if (!hypotheses.length) {
    hypothesesBoard.innerHTML = '<span style="color:#94a3b8;font-size:12px">No active hypotheses.</span>';
    return;
  }
  hypothesesBoard.innerHTML = hypotheses.map(h => {
    const tickers = (h.affected_tickers || []).slice(0, 6)
      .map(t => `<span class="hypothesis-ticker-chip">${escHtml(t)}</span>`).join("");
    const invalidators = (h.invalidators || []).slice(0, 3)
      .map(inv => `<li>${escHtml(inv)}</li>`).join("");
    return `<div class="hypothesis-card ${h.status || "active"}">
      <div class="hypothesis-card-title">${escHtml(h.title)}</div>
      <div class="hypothesis-card-meta">
        ${escHtml(h.as_of)} · ${escHtml(h.confidence)} confidence ·
        ${escHtml(h.expected_direction)} · ${h.expected_window_days}d window
      </div>
      <div class="hypothesis-card-tickers">${tickers}</div>
      ${invalidators ? `<ul class="hypothesis-invalidators">${invalidators}</ul>` : ""}
    </div>`;
  }).join("");
}

function escHtml(str) {
  if (str == null) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}
```

- [ ] **Step 3: Wire up buttons and auto-load**

Find where the context view is loaded (look for `worldMemoryLabel` or the section that runs when `currentDashboardView() === "context"`). In that section, after calling any existing context-refresh functions, add:

```javascript
refreshHypotheses();
```

Wire up the buttons (add after the DOM refs block):

```javascript
if (hypothesesRefreshBtn) {
  hypothesesRefreshBtn.addEventListener("click", refreshHypotheses);
}
if (hypothesesEvaluateBtn) {
  hypothesesEvaluateBtn.addEventListener("click", async () => {
    hypothesesEvaluateBtn.disabled = true;
    hypothesesEvaluateBtn.textContent = "Evaluating…";
    try {
      const resp = await fetch("/investment/hypotheses/evaluate", { method: "POST" });
      const data = await resp.json();
      alert(`Evaluated ${data.evaluated} hypotheses. Skipped: ${data.skipped}.`);
      await refreshHypotheses();
    } finally {
      hypothesesEvaluateBtn.disabled = false;
      hypothesesEvaluateBtn.textContent = "Evaluate";
    }
  });
}
```

- [ ] **Step 4: Test the panel in a browser**

Start the server and navigate to the context view:

```bash
cd /Users/simonwang/Desktop/MYPEICE
source .venv/bin/activate
uvicorn mypeice.api.main:app --reload --port 8000
```

Open the dashboard at `http://localhost:8000/dashboard/context`. Verify:
- "System Beliefs" section appears
- "Refresh" button fetches `/investment/compression/facts` and `/investment/hypotheses/active`
- No JS console errors
- With no data: shows "No compressed facts for today" and "No active hypotheses"

- [ ] **Step 5: Stop the server and commit**

```bash
git add src/mypeice/web/static/dashboard.js
git commit -m "feat(dashboard): render compressed facts and active hypotheses in context view"
```

---

## Task 11: Scheduler wiring (optional daily automation)

**Files:**
- Modify: `src/mypeice/agents/investment/scheduler.py`

- [ ] **Step 1: Read the scheduler to understand the existing job pattern**

```bash
head -80 src/mypeice/agents/investment/scheduler.py
```

- [ ] **Step 2: Add compression + evaluation jobs**

Find where existing daily jobs are registered (e.g., `schedule.every().day.at("...")`). Add after them:

```python
    schedule.every().day.at("18:30").do(_run_compression_and_evaluate)
```

Add the job function near other job functions in the file:

```python
def _run_compression_and_evaluate() -> None:
    from mypeice.agents.investment.world_model_store import WorldModelStore
    from mypeice.agents.investment.event_compression import EventCompressionService
    from mypeice.agents.investment.hypothesis_tracker import HypothesisTracker
    from mypeice.agents.investment.hypothesis_evaluator import HypothesisEvaluator
    from mypeice.agents.investment.prices import PriceService
    from datetime import date

    as_of = date.today().isoformat()
    wm = WorldModelStore()
    tracker = HypothesisTracker()
    svc = EventCompressionService(wm_store=wm, hypothesis_tracker=tracker)
    compress_result = svc.compress_day(as_of)

    evaluator = HypothesisEvaluator(tracker=tracker, price_service=PriceService())
    eval_result = evaluator.run_daily_evaluation(as_of=as_of)

    print(
        f"[scheduler] compression: {compress_result['facts_saved']} facts, "
        f"{compress_result.get('hypotheses_created', 0)} hypotheses created. "
        f"evaluation: {eval_result['evaluated']} evaluated."
    )
```

- [ ] **Step 3: Commit**

```bash
git add src/mypeice/agents/investment/scheduler.py
git commit -m "feat(scheduler): add daily compression + hypothesis evaluation jobs at 18:30"
```

---

## Self-Review

### Spec coverage check

| Spec requirement | Task covering it |
|-----------------|-----------------|
| `compressed_facts` table with all columns | Task 1 |
| ≤7 facts per day, evidence-linked | Task 3 |
| `hypotheses` table with all columns from spec | Task 4 |
| `hypothesis_outcomes` table | Task 4 |
| Hypothesis statuses: active/confirmed/invalidated/expired | Task 4 |
| Auto-generate hypothesis candidates from compressed facts | Task 5 |
| RS snapshots persisted as evidence source | Task 2 |
| RS evidence in EventCompression (foundation) | Task 2 + Task 3 schema |
| Daily HypothesisEvaluator with 1d/5d/10d horizons | Task 6 |
| Advice Ledger `linked_hypothesis_ids` | Task 7 |
| API endpoints for compression + hypotheses | Task 8 |
| Dashboard "System Beliefs" panel with facts + hypothesis cards | Tasks 9–10 |
| Daily scheduler job | Task 11 |
| WeeklyPlan slim-down | **Deferred** — spec says "don't need big refactor yet" |

### Gaps noticed and addressed

- **RS evidence in EventCompression**: The spec says RS snapshots should feed into fact generation. Task 2 adds `rs_snapshots` persistence, but `EventCompressionService` in Task 3 doesn't yet query RS data — it only reads `interpreted_events`. This is acceptable for MVP (the spec says "接入 Relative Strength evidence" is step 4). The RS snapshots table exists; the integration is a follow-up that can be wired by calling `wm_store.get_rs_snapshots_for_date(as_of)` inside `compress_day` and annotating facts whose affected tickers appear as leaders/laggards.

- **`expected_direction` in fact dict**: Task 5's `_group_to_fact` returns a dict but the original Task 3 version doesn't include `direction` — added it via `_EXPECTED_DIRECTION_MAP`. Verify `_group_to_fact` includes `"direction": anchor.get("direction", "neutral")` in the returned dict.

- **`escHtml` may already exist**: Check if `dashboard.js` already defines `escHtml`. If it does, remove the duplicate definition in Task 10.

### Type/name consistency

- `hypothesis_tracker.py`: `create_hypothesis` returns `str` (16-char hex id) ✓
- `event_compression.py`: `EventCompressionService(wm_store, hypothesis_tracker=None)` ✓
- `hypothesis_evaluator.py`: `run_daily_evaluation(as_of=)` ✓, `evaluate_hypothesis(hyp_id, as_of=)` ✓
- `world_model_store.py`: `save_compressed_fact(...)` returns `str` ✓, `save_rs_snapshots(...)` returns `int` ✓
- API: `GET /investment/hypotheses/active` returns `{hypotheses: [...], count: int}` — matched in JS fetch ✓
- API: `GET /investment/compression/facts?as_of=` returns `{as_of, facts, count}` — matched in JS fetch ✓

### Placeholder scan

No TBD/TODO/fill-in-later patterns found in the plan above.
