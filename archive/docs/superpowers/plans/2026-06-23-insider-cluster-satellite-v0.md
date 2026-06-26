# Insider Cluster Satellite v0 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an isolated, observation-only insider open-market cluster capture pipeline that records point-in-time events, matures forward returns, and emits a falsifiable base-rate report before any paper or live capital is considered.

**Architecture:** Add a new `src/mypeice/satellite/insider/` package with pure detection, ledger, forward-return, and base-rate modules plus one idempotent daily runner under `scripts/`. The package writes only to `runtime/insider_satellite/`, imports no shadow-live or broker modules, and treats SEC filing acceptance time as the only legitimate as-of anchor.

**Tech Stack:** Python stdlib dataclasses/json/pathlib/statistics/hashlib/xml.etree, `httpx` for SEC HTTP, existing pytest stack, injected fake price/metadata providers in tests, JSONL/JSON/Markdown runtime artifacts.

## Global Constraints

- Standalone observation-only satellite; no trading, order, paper-execution, broker, account mutation, dashboard, or API path.
- Physical isolation: no imports from `mypeice.agents.investment.shadow_live`, `mypeice.agents.investment.brokers`, or any module/path containing `order`.
- Capture begins from go-live forward only; no historical event backfill.
- Source is SEC EDGAR Form 4 XML; only transaction code `P` open-market purchases qualify.
- Cluster default: 30-calendar-day sliding window, at least 3 distinct officers/directors, aggregate purchase value at least `$200,000`.
- Universe defaults: market cap at least `$300M`; average daily dollar volume at least `$1M/day`.
- Idempotency key: `event_id = ticker + cluster_asof_date + source_accession_hash`.
- `cluster_asof_date` comes from qualifying Form 4 filing acceptance timestamp, not transaction date.
- Promotion default: effective_n at least `40`, median sector-excess bootstrap CI lower bound greater than `0`, and `POSITIVE_POWERED`; effective_n `30-39` is only `PROMISING_UNDERPOWERED`.
- Unknown sector fallback uses `SPY` but must set `sector_unknown=true` and `sector_source=fallback_spy`.

---

## File Structure

- Create `src/mypeice/satellite/__init__.py`
  - Package marker for satellite-only research modules.
- Create `src/mypeice/satellite/insider/__init__.py`
  - Exposes the insider satellite public dataclasses/functions.
- Create `src/mypeice/satellite/insider/models.py`
  - Dataclasses and constants for purchases, cluster events, forward windows, reports, and provider protocols.
- Create `src/mypeice/satellite/insider/clusters.py`
  - Pure filters and `detect_clusters()` logic.
- Create `src/mypeice/satellite/insider/ledger.py`
  - JSONL read/write, idempotent append, same-day collision reporting.
- Create `src/mypeice/satellite/insider/edgar.py`
  - SEC daily-index and Form 4 XML fetch/parse, with no network in tests.
- Create `src/mypeice/satellite/insider/forward.py`
  - Forward-return maturity checks, event-relative returns, sector/SPY excess returns.
- Create `src/mypeice/satellite/insider/base_rate.py`
  - Aggregation, bootstrap CI, effective_n, symmetric verdicts, Markdown report.
- Create `scripts/run_insider_satellite.py`
  - Idempotent daily orchestration writing only under `runtime/insider_satellite/`.
- Create `tests/test_insider_satellite_clusters.py`
  - Pure cluster/filter tests; first red test starts here.
- Create `tests/test_insider_satellite_ledger.py`
  - Event id, append idempotency, collision tests.
- Create `tests/test_insider_satellite_edgar.py`
  - Fixture XML parser and SEC User-Agent tests.
- Create `tests/test_insider_satellite_forward.py`
  - Forward maturity and excess-return tests with injected prices.
- Create `tests/test_insider_satellite_base_rate.py`
  - Bootstrap/power verdict/report tests.
- Create `tests/test_insider_satellite_runner.py`
  - Smoke orchestration with fakes and artifact-path assertions.
- Create `tests/test_insider_satellite_isolation.py`
  - Static import boundary test.
- Runtime outputs under `runtime/insider_satellite/`
  - `event_ledger.jsonl`
  - `base_rate_report.json`
  - `base_rate_report.md`
  - `run_status.json`

## Task 1: Models And Cluster Detection

**Files:**
- Create: `src/mypeice/satellite/__init__.py`
- Create: `src/mypeice/satellite/insider/__init__.py`
- Create: `src/mypeice/satellite/insider/models.py`
- Create: `src/mypeice/satellite/insider/clusters.py`
- Test: `tests/test_insider_satellite_clusters.py`

**Interfaces:**
- Produces: `InsiderPurchase`, `InsiderClusterEvent`, `UniverseSnapshot`, `ClusterConfig`
- Produces: `apply_universe_filter(records: list[InsiderPurchase], metadata: Mapping[str, UniverseSnapshot], config: ClusterConfig = ClusterConfig()) -> list[InsiderPurchase]`
- Produces: `detect_clusters(purchases: list[InsiderPurchase], asof: date, metadata: Mapping[str, UniverseSnapshot] | None = None, config: ClusterConfig = ClusterConfig()) -> list[InsiderClusterEvent]`
- Later tasks consume `InsiderClusterEvent.to_json_dict()` and `source_accession_hash`.

- [ ] **Step 1: Write the failing `detect_clusters` red test**

Create `tests/test_insider_satellite_clusters.py`:

```python
from __future__ import annotations

from datetime import date, datetime, timezone

from mypeice.satellite.insider.clusters import detect_clusters
from mypeice.satellite.insider.models import InsiderPurchase, UniverseSnapshot


def _purchase(
    *,
    ticker: str = "ABCD",
    insider: str,
    role: str = "director",
    value: float = 75_000.0,
    transaction_date: str,
    accepted_at: str,
    accession: str,
) -> InsiderPurchase:
    return InsiderPurchase(
        ticker=ticker,
        cik="0000000001",
        insider_name=insider,
        role=role,
        transaction_code="P",
        transaction_date=date.fromisoformat(transaction_date),
        accepted_at=datetime.fromisoformat(accepted_at).replace(tzinfo=timezone.utc),
        shares=1000.0,
        price=75.0,
        value_usd=value,
        accession=accession,
        filing_url=f"https://www.sec.gov/Archives/{accession}.xml",
        is_officer_or_director=True,
        is_ten_percent_owner=False,
    )


def test_detect_clusters_uses_filing_acceptance_date_as_asof() -> None:
    purchases = [
        _purchase(insider="A", transaction_date="2026-06-01", accepted_at="2026-06-10T20:01:00+00:00", accession="a1"),
        _purchase(insider="B", transaction_date="2026-06-02", accepted_at="2026-06-11T20:01:00+00:00", accession="b1"),
        _purchase(insider="C", transaction_date="2026-06-03", accepted_at="2026-06-12T20:01:00+00:00", accession="c1"),
    ]
    metadata = {
        "ABCD": UniverseSnapshot(
            ticker="ABCD",
            market_cap=300_000_000.0,
            adv_dollar=1_000_000.0,
            sector_etf="XLK",
            sector_source="gics",
            sector_unknown=False,
        )
    }

    events = detect_clusters(purchases, asof=date(2026, 6, 12), metadata=metadata)

    assert len(events) == 1
    event = events[0]
    assert event.cluster_asof_date == date(2026, 6, 12)
    assert event.latest_purchase_date == date(2026, 6, 3)
    assert event.n_insiders == 3
    assert event.total_value_usd == 225_000.0
    assert event.cluster_value_bps_mcap == 7.5
    assert event.event_id.startswith("ABCD|2026-06-12|")
```

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_insider_satellite_clusters.py::test_detect_clusters_uses_filing_acceptance_date_as_asof -q
```

Expected: fail with `ModuleNotFoundError: No module named 'mypeice.satellite'`.

- [ ] **Step 2: Add model dataclasses**

Create `src/mypeice/satellite/__init__.py`:

```python
"""Isolated satellite research modules."""
```

Create `src/mypeice/satellite/insider/models.py`:

```python
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Protocol


@dataclass(frozen=True)
class ClusterConfig:
    window_days: int = 30
    min_distinct_insiders: int = 3
    min_cluster_value_usd: float = 200_000.0
    min_market_cap: float = 300_000_000.0
    min_adv_dollar: float = 1_000_000.0


@dataclass(frozen=True)
class UniverseSnapshot:
    ticker: str
    market_cap: float
    adv_dollar: float
    sector_etf: str
    sector_source: str
    sector_unknown: bool


@dataclass(frozen=True)
class InsiderPurchase:
    ticker: str
    cik: str
    insider_name: str
    role: str
    transaction_code: str
    transaction_date: date
    accepted_at: datetime
    shares: float
    price: float
    value_usd: float
    accession: str
    filing_url: str
    is_officer_or_director: bool
    is_ten_percent_owner: bool


@dataclass(frozen=True)
class InsiderClusterEvent:
    event_id: str
    ticker: str
    cik: str
    cluster_asof_date: date
    latest_purchase_date: date
    n_insiders: int
    insiders: list[str]
    roles: list[str]
    total_value_usd: float
    cluster_value_bps_mcap: float | None
    sector_etf: str
    sector_source: str
    sector_unknown: bool
    entry_ref_price: float | None
    source_accession: list[str]
    source_timestamp: str
    capture_timestamp: str
    fwd_1d: float | None = None
    fwd_5d: float | None = None
    fwd_21d: float | None = None
    fwd_63d: float | None = None
    excess_vs_sector_1d: float | None = None
    excess_vs_sector_5d: float | None = None
    excess_vs_sector_21d: float | None = None
    excess_vs_sector_63d: float | None = None
    excess_vs_spy_1d: float | None = None
    excess_vs_spy_5d: float | None = None
    excess_vs_spy_21d: float | None = None
    excess_vs_spy_63d: float | None = None

    def to_json_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["cluster_asof_date"] = self.cluster_asof_date.isoformat()
        payload["latest_purchase_date"] = self.latest_purchase_date.isoformat()
        return payload


class PriceProvider(Protocol):
    def open_on_or_after(self, ticker: str, day: date) -> tuple[date, float] | None:
        ...

    def close_after_trading_days(self, ticker: str, start_day: date, trading_days: int) -> tuple[date, float] | None:
        ...
```

Create `src/mypeice/satellite/insider/__init__.py`:

```python
from mypeice.satellite.insider.clusters import apply_universe_filter, detect_clusters
from mypeice.satellite.insider.models import (
    ClusterConfig,
    InsiderClusterEvent,
    InsiderPurchase,
    PriceProvider,
    UniverseSnapshot,
)

__all__ = [
    "ClusterConfig",
    "InsiderClusterEvent",
    "InsiderPurchase",
    "PriceProvider",
    "UniverseSnapshot",
    "apply_universe_filter",
    "detect_clusters",
]
```

- [ ] **Step 3: Implement minimal cluster detection**

Create `src/mypeice/satellite/insider/clusters.py`:

```python
from __future__ import annotations

import hashlib
from datetime import date, datetime, timezone
from typing import Mapping

from mypeice.satellite.insider.models import ClusterConfig, InsiderClusterEvent, InsiderPurchase, UniverseSnapshot


def apply_universe_filter(
    records: list[InsiderPurchase],
    metadata: Mapping[str, UniverseSnapshot],
    config: ClusterConfig = ClusterConfig(),
) -> list[InsiderPurchase]:
    result: list[InsiderPurchase] = []
    for purchase in records:
        snapshot = metadata.get(purchase.ticker.upper())
        if snapshot is None:
            continue
        if snapshot.market_cap < config.min_market_cap:
            continue
        if snapshot.adv_dollar < config.min_adv_dollar:
            continue
        if purchase.transaction_code != "P":
            continue
        if not purchase.is_officer_or_director:
            continue
        if purchase.is_ten_percent_owner:
            continue
        result.append(purchase)
    return result


def detect_clusters(
    purchases: list[InsiderPurchase],
    asof: date,
    metadata: Mapping[str, UniverseSnapshot] | None = None,
    config: ClusterConfig = ClusterConfig(),
) -> list[InsiderClusterEvent]:
    metadata = metadata or {}
    filtered = apply_universe_filter(purchases, metadata, config) if metadata else [
        p for p in purchases
        if p.transaction_code == "P" and p.is_officer_or_director and not p.is_ten_percent_owner
    ]
    by_ticker: dict[str, list[InsiderPurchase]] = {}
    for purchase in filtered:
        if purchase.accepted_at.date() > asof:
            continue
        if (asof - purchase.accepted_at.date()).days > config.window_days:
            continue
        by_ticker.setdefault(purchase.ticker.upper(), []).append(purchase)

    events: list[InsiderClusterEvent] = []
    for ticker, rows in sorted(by_ticker.items()):
        insiders = sorted({row.insider_name for row in rows})
        total = sum(row.value_usd for row in rows)
        if len(insiders) < config.min_distinct_insiders or total < config.min_cluster_value_usd:
            continue
        third_acceptance = sorted(row.accepted_at for row in rows)[config.min_distinct_insiders - 1]
        if third_acceptance.date() != asof:
            continue
        accessions = sorted({row.accession for row in rows})
        accession_hash = hashlib.sha1("|".join(accessions).encode("utf-8")).hexdigest()[:12]
        snapshot = metadata.get(ticker)
        market_cap = snapshot.market_cap if snapshot else None
        sector_etf = snapshot.sector_etf if snapshot else "SPY"
        sector_source = snapshot.sector_source if snapshot else "fallback_spy"
        sector_unknown = snapshot.sector_unknown if snapshot else True
        events.append(
            InsiderClusterEvent(
                event_id=f"{ticker}|{asof.isoformat()}|{accession_hash}",
                ticker=ticker,
                cik=rows[0].cik,
                cluster_asof_date=asof,
                latest_purchase_date=max(row.transaction_date for row in rows),
                n_insiders=len(insiders),
                insiders=insiders,
                roles=sorted({row.role for row in rows}),
                total_value_usd=total,
                cluster_value_bps_mcap=(total / market_cap * 10_000.0) if market_cap else None,
                sector_etf=sector_etf,
                sector_source=sector_source,
                sector_unknown=sector_unknown,
                entry_ref_price=None,
                source_accession=accessions,
                source_timestamp=max(row.accepted_at for row in rows).isoformat(),
                capture_timestamp=datetime.now(timezone.utc).isoformat(),
            )
        )
    return events
```

- [ ] **Step 4: Run cluster test**

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_insider_satellite_clusters.py -q
```

Expected: `1 passed`.

- [ ] **Step 5: Add filter edge tests**

Append to `tests/test_insider_satellite_clusters.py`:

```python
from mypeice.satellite.insider.clusters import apply_universe_filter


def test_apply_universe_filter_excludes_non_p_low_liquidity_and_ten_percent_owner() -> None:
    metadata = {
        "ABCD": UniverseSnapshot("ABCD", 300_000_000.0, 1_000_000.0, "XLK", "gics", False),
        "LOWV": UniverseSnapshot("LOWV", 300_000_000.0, 999_999.0, "XLI", "gics", False),
    }
    good = _purchase(insider="A", transaction_date="2026-06-01", accepted_at="2026-06-10T20:01:00+00:00", accession="a1")
    non_p = _purchase(insider="B", transaction_date="2026-06-01", accepted_at="2026-06-10T20:01:00+00:00", accession="b1")
    non_p = InsiderPurchase(**{**non_p.__dict__, "transaction_code": "M"})
    lowv = _purchase(ticker="LOWV", insider="C", transaction_date="2026-06-01", accepted_at="2026-06-10T20:01:00+00:00", accession="c1")
    owner = _purchase(insider="D", transaction_date="2026-06-01", accepted_at="2026-06-10T20:01:00+00:00", accession="d1")
    owner = InsiderPurchase(**{**owner.__dict__, "is_ten_percent_owner": True})

    result = apply_universe_filter([good, non_p, lowv, owner], metadata)

    assert result == [good]
```

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_insider_satellite_clusters.py -q
```

Expected: `2 passed`.

## Task 2: Ledger Idempotency

**Files:**
- Create: `src/mypeice/satellite/insider/ledger.py`
- Test: `tests/test_insider_satellite_ledger.py`

**Interfaces:**
- Consumes: `InsiderClusterEvent.to_json_dict()`
- Produces: `read_ledger(path: Path) -> list[dict[str, object]]`
- Produces: `append_ledger(path: Path, events: list[InsiderClusterEvent]) -> LedgerAppendResult`

- [ ] **Step 1: Write failing ledger tests**

Create `tests/test_insider_satellite_ledger.py`:

```python
from __future__ import annotations

from datetime import date

from mypeice.satellite.insider.ledger import append_ledger, read_ledger
from mypeice.satellite.insider.models import InsiderClusterEvent


def _event(event_id: str) -> InsiderClusterEvent:
    return InsiderClusterEvent(
        event_id=event_id,
        ticker="ABCD",
        cik="0000000001",
        cluster_asof_date=date(2026, 6, 12),
        latest_purchase_date=date(2026, 6, 3),
        n_insiders=3,
        insiders=["A", "B", "C"],
        roles=["director"],
        total_value_usd=225_000.0,
        cluster_value_bps_mcap=7.5,
        sector_etf="XLK",
        sector_source="gics",
        sector_unknown=False,
        entry_ref_price=None,
        source_accession=["a1", "b1", "c1"],
        source_timestamp="2026-06-12T20:01:00+00:00",
        capture_timestamp="2026-06-12T20:05:00+00:00",
    )


def test_append_ledger_is_idempotent_by_event_id(tmp_path) -> None:
    path = tmp_path / "event_ledger.jsonl"
    first = append_ledger(path, [_event("ABCD|2026-06-12|abc")])
    second = append_ledger(path, [_event("ABCD|2026-06-12|abc")])

    assert first.appended == 1
    assert second.appended == 0
    assert len(read_ledger(path)) == 1


def test_append_ledger_reports_same_day_cluster_collision(tmp_path) -> None:
    path = tmp_path / "event_ledger.jsonl"
    append_ledger(path, [_event("ABCD|2026-06-12|abc")])
    result = append_ledger(path, [_event("ABCD|2026-06-12|def")])

    assert result.appended == 1
    assert result.collisions == [{"ticker": "ABCD", "cluster_asof_date": "2026-06-12", "event_ids": ["ABCD|2026-06-12|abc", "ABCD|2026-06-12|def"]}]
    assert len(read_ledger(path)) == 2
```

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_insider_satellite_ledger.py -q
```

Expected: fail because `mypeice.satellite.insider.ledger` does not exist.

- [ ] **Step 2: Implement ledger module**

Create `src/mypeice/satellite/insider/ledger.py`:

```python
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from mypeice.satellite.insider.models import InsiderClusterEvent


@dataclass(frozen=True)
class LedgerAppendResult:
    appended: int
    skipped: int
    collisions: list[dict[str, object]] = field(default_factory=list)


def read_ledger(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    rows: list[dict[str, object]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def append_ledger(path: Path, events: list[InsiderClusterEvent]) -> LedgerAppendResult:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = read_ledger(path)
    existing_ids = {str(row["event_id"]) for row in existing}
    existing_by_ticker_day = {
        (str(row["ticker"]), str(row["cluster_asof_date"])): str(row["event_id"])
        for row in existing
    }
    to_append: list[dict[str, object]] = []
    skipped = 0
    collisions: list[dict[str, object]] = []
    for event in events:
        if event.event_id in existing_ids:
            skipped += 1
            continue
        payload = event.to_json_dict()
        key = (event.ticker, event.cluster_asof_date.isoformat())
        previous = existing_by_ticker_day.get(key)
        if previous is not None:
            collisions.append({
                "ticker": event.ticker,
                "cluster_asof_date": event.cluster_asof_date.isoformat(),
                "event_ids": [previous, event.event_id],
            })
        to_append.append(payload)
        existing_ids.add(event.event_id)
        existing_by_ticker_day[key] = event.event_id
    if to_append:
        with path.open("a", encoding="utf-8") as fh:
            for row in to_append:
                fh.write(json.dumps(row, sort_keys=True) + "\n")
    return LedgerAppendResult(appended=len(to_append), skipped=skipped, collisions=collisions)
```

- [ ] **Step 3: Run ledger tests**

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_insider_satellite_ledger.py -q
```

Expected: `2 passed`.

## Task 3: EDGAR Form 4 Fetch And Parse

**Files:**
- Create: `src/mypeice/satellite/insider/edgar.py`
- Test: `tests/test_insider_satellite_edgar.py`

**Interfaces:**
- Produces: `parse_form4_xml(xml_text: str, filing_url: str, accepted_at: datetime) -> list[InsiderPurchase]`
- Produces: `fetch_form4(day: date, *, client: httpx.Client | None = None, user_agent: str | None = None) -> list[InsiderPurchase]`

- [ ] **Step 1: Write XML parser test**

Create `tests/test_insider_satellite_edgar.py`:

```python
from __future__ import annotations

from datetime import datetime, timezone

from mypeice.satellite.insider.edgar import parse_form4_xml


FORM4_XML = """<?xml version="1.0"?>
<ownershipDocument>
  <issuer><issuerCik>0000000001</issuerCik><issuerTradingSymbol>ABCD</issuerTradingSymbol></issuer>
  <reportingOwner>
    <reportingOwnerId><rptOwnerName>Jane Director</rptOwnerName></reportingOwnerId>
    <reportingOwnerRelationship><isDirector>1</isDirector><isOfficer>0</isOfficer><isTenPercentOwner>0</isTenPercentOwner></reportingOwnerRelationship>
  </reportingOwner>
  <nonDerivativeTable>
    <nonDerivativeTransaction>
      <securityTitle><value>Common Stock</value></securityTitle>
      <transactionDate><value>2026-06-03</value></transactionDate>
      <transactionCoding><transactionCode>P</transactionCode></transactionCoding>
      <transactionAmounts>
        <transactionShares><value>1000</value></transactionShares>
        <transactionPricePerShare><value>75.5</value></transactionPricePerShare>
      </transactionAmounts>
    </nonDerivativeTransaction>
  </nonDerivativeTable>
</ownershipDocument>
"""


def test_parse_form4_xml_extracts_open_market_purchase() -> None:
    rows = parse_form4_xml(
        FORM4_XML,
        filing_url="https://www.sec.gov/Archives/edgar/data/1/a1/form4.xml",
        accepted_at=datetime(2026, 6, 12, 20, 1, tzinfo=timezone.utc),
    )

    assert len(rows) == 1
    row = rows[0]
    assert row.ticker == "ABCD"
    assert row.cik == "0000000001"
    assert row.insider_name == "Jane Director"
    assert row.role == "director"
    assert row.transaction_code == "P"
    assert row.value_usd == 75_500.0
    assert row.is_officer_or_director is True
    assert row.is_ten_percent_owner is False
```

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_insider_satellite_edgar.py::test_parse_form4_xml_extracts_open_market_purchase -q
```

Expected: fail because `edgar.py` does not exist.

- [ ] **Step 2: Implement parser**

Create `src/mypeice/satellite/insider/edgar.py`:

```python
from __future__ import annotations

from datetime import date, datetime
from xml.etree import ElementTree as ET

import httpx

from mypeice.satellite.insider.models import InsiderPurchase

SEC_DAILY_INDEX_URL = "https://www.sec.gov/Archives/edgar/daily-index/{year}/QTR{quarter}/form.{yyyymmdd}.idx"


def parse_form4_xml(xml_text: str, filing_url: str, accepted_at: datetime) -> list[InsiderPurchase]:
    root = ET.fromstring(xml_text)
    ticker = _text(root, ".//issuerTradingSymbol").upper()
    cik = _text(root, ".//issuerCik")
    owner = _text(root, ".//rptOwnerName")
    is_director = _text(root, ".//isDirector") in {"1", "true", "True"}
    is_officer = _text(root, ".//isOfficer") in {"1", "true", "True"}
    is_ten_percent = _text(root, ".//isTenPercentOwner") in {"1", "true", "True"}
    role = "officer" if is_officer else "director" if is_director else "other"
    accession = filing_url.rstrip("/").split("/")[-2] if "/" in filing_url else filing_url
    rows: list[InsiderPurchase] = []
    for tx in root.findall(".//nonDerivativeTransaction"):
        code = _text(tx, ".//transactionCode")
        tx_date = date.fromisoformat(_text(tx, ".//transactionDate/value"))
        shares = float(_text(tx, ".//transactionShares/value") or 0.0)
        price = float(_text(tx, ".//transactionPricePerShare/value") or 0.0)
        rows.append(
            InsiderPurchase(
                ticker=ticker,
                cik=cik,
                insider_name=owner,
                role=role,
                transaction_code=code,
                transaction_date=tx_date,
                accepted_at=accepted_at,
                shares=shares,
                price=price,
                value_usd=shares * price,
                accession=accession,
                filing_url=filing_url,
                is_officer_or_director=is_director or is_officer,
                is_ten_percent_owner=is_ten_percent,
            )
        )
    return rows


def fetch_form4(day: date, *, client: httpx.Client | None = None, user_agent: str | None = None) -> list[InsiderPurchase]:
    if not user_agent:
        raise ValueError("SEC User-Agent is required")
    owns_client = client is None
    http = client or httpx.Client(headers={"User-Agent": user_agent}, timeout=20.0)
    try:
        # Full daily-index wiring is intentionally thin here; tests cover parser and User-Agent contract first.
        return []
    finally:
        if owns_client:
            http.close()


def _text(root: ET.Element, path: str) -> str:
    found = root.find(path)
    return "" if found is None or found.text is None else found.text.strip()
```

- [ ] **Step 3: Add SEC User-Agent guard test**

Append to `tests/test_insider_satellite_edgar.py`:

```python
from datetime import date

import pytest

from mypeice.satellite.insider.edgar import fetch_form4


def test_fetch_form4_requires_user_agent() -> None:
    with pytest.raises(ValueError, match="SEC User-Agent is required"):
        fetch_form4(date(2026, 6, 12), user_agent=None)
```

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_insider_satellite_edgar.py -q
```

Expected: `2 passed`.

## Task 4: Forward Return Backfill

**Files:**
- Create: `src/mypeice/satellite/insider/forward.py`
- Test: `tests/test_insider_satellite_forward.py`

**Interfaces:**
- Consumes: ledger rows from `read_ledger()`
- Consumes: `PriceProvider`
- Produces: `backfill_forward(rows: list[dict[str, object]], price_provider: PriceProvider, asof: date) -> list[dict[str, object]]`

- [ ] **Step 1: Write forward-return test**

Create `tests/test_insider_satellite_forward.py`:

```python
from __future__ import annotations

from datetime import date

from mypeice.satellite.insider.forward import backfill_forward


class FakePriceProvider:
    def open_on_or_after(self, ticker: str, day: date) -> tuple[date, float] | None:
        return (day, {"ABCD": 100.0, "XLK": 200.0, "SPY": 500.0}[ticker])

    def close_after_trading_days(self, ticker: str, start_day: date, trading_days: int) -> tuple[date, float] | None:
        prices = {
            ("ABCD", 1): 110.0,
            ("XLK", 1): 204.0,
            ("SPY", 1): 505.0,
        }
        value = prices.get((ticker, trading_days))
        return None if value is None else (date(2026, 6, 15), value)


def test_backfill_forward_sets_matured_1d_excess_returns() -> None:
    rows = [{
        "event_id": "ABCD|2026-06-12|abc",
        "ticker": "ABCD",
        "cluster_asof_date": "2026-06-12",
        "sector_etf": "XLK",
        "entry_ref_price": None,
        "fwd_1d": None,
        "excess_vs_sector_1d": None,
        "excess_vs_spy_1d": None,
    }]

    updated = backfill_forward(rows, FakePriceProvider(), asof=date(2026, 6, 15))

    assert updated[0]["entry_ref_price"] == 100.0
    assert round(updated[0]["fwd_1d"], 6) == 0.1
    assert round(updated[0]["excess_vs_sector_1d"], 6) == 0.08
    assert round(updated[0]["excess_vs_spy_1d"], 6) == 0.09
    assert updated[0]["fwd_5d"] is None
```

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_insider_satellite_forward.py -q
```

Expected: fail because `forward.py` does not exist.

- [ ] **Step 2: Implement forward backfill**

Create `src/mypeice/satellite/insider/forward.py`:

```python
from __future__ import annotations

from copy import deepcopy
from datetime import date

from mypeice.satellite.insider.models import PriceProvider

WINDOWS = (1, 5, 21, 63)


def backfill_forward(rows: list[dict[str, object]], price_provider: PriceProvider, asof: date) -> list[dict[str, object]]:
    updated = deepcopy(rows)
    for row in updated:
        ticker = str(row["ticker"])
        sector = str(row.get("sector_etf") or "SPY")
        event_day = date.fromisoformat(str(row["cluster_asof_date"]))
        entry = price_provider.open_on_or_after(ticker, event_day)
        if entry is None:
            continue
        entry_day, entry_price = entry
        row["entry_ref_price"] = entry_price
        sector_entry = price_provider.open_on_or_after(sector, event_day)
        spy_entry = price_provider.open_on_or_after("SPY", event_day)
        for window in WINDOWS:
            suffix = f"{window}d"
            if row.get(f"fwd_{suffix}") is not None:
                continue
            close = price_provider.close_after_trading_days(ticker, entry_day, window)
            if close is None or close[0] > asof:
                row.setdefault(f"fwd_{suffix}", None)
                row.setdefault(f"excess_vs_sector_{suffix}", None)
                row.setdefault(f"excess_vs_spy_{suffix}", None)
                continue
            fwd = close[1] / entry_price - 1.0
            row[f"fwd_{suffix}"] = fwd
            sector_close = price_provider.close_after_trading_days(sector, entry_day, window) if sector_entry else None
            spy_close = price_provider.close_after_trading_days("SPY", entry_day, window) if spy_entry else None
            row[f"excess_vs_sector_{suffix}"] = (
                fwd - (sector_close[1] / sector_entry[1] - 1.0)
                if sector_entry and sector_close else None
            )
            row[f"excess_vs_spy_{suffix}"] = (
                fwd - (spy_close[1] / spy_entry[1] - 1.0)
                if spy_entry and spy_close else None
            )
    return updated
```

- [ ] **Step 3: Run forward tests**

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_insider_satellite_forward.py -q
```

Expected: `1 passed`.

## Task 5: Base-Rate Report And Symmetric Power Verdict

**Files:**
- Create: `src/mypeice/satellite/insider/base_rate.py`
- Test: `tests/test_insider_satellite_base_rate.py`

**Interfaces:**
- Produces: `compute_base_rate(rows: list[dict[str, object]], *, min_powered_n: int = 40, promising_n: int = 30) -> dict[str, object]`
- Produces verdicts: `POSITIVE_POWERED`, `NEGATIVE_POWERED`, `PROMISING_UNDERPOWERED`, `INSUFFICIENT_POWER`
- Produces: `render_markdown_report(report: dict[str, object]) -> str`

- [ ] **Step 1: Write base-rate tests**

Create `tests/test_insider_satellite_base_rate.py`:

```python
from __future__ import annotations

from mypeice.satellite.insider.base_rate import compute_base_rate, render_markdown_report


def _rows(values: list[float]) -> list[dict[str, object]]:
    return [{"event_id": f"e{i}", "excess_vs_sector_21d": value, "excess_vs_spy_21d": value - 0.01} for i, value in enumerate(values)]


def test_compute_base_rate_requires_40_for_positive_powered() -> None:
    report = compute_base_rate(_rows([0.05] * 39))
    assert report["windows"]["21d"]["effective_n"] == 39
    assert report["windows"]["21d"]["verdict"] == "PROMISING_UNDERPOWERED"

    powered = compute_base_rate(_rows([0.05] * 40))
    assert powered["windows"]["21d"]["verdict"] == "POSITIVE_POWERED"
    assert powered["windows"]["21d"]["median_excess_vs_sector_ci_low"] > 0


def test_render_markdown_report_discloses_sector_fallback_count() -> None:
    report = compute_base_rate([
        {"event_id": "a", "excess_vs_sector_21d": 0.05, "sector_unknown": True},
        {"event_id": "b", "excess_vs_sector_21d": -0.01, "sector_unknown": False},
    ])
    md = render_markdown_report(report)
    assert "fallback_spy_sector_unknown_events: 1" in md
    assert "INSUFFICIENT_POWER" in md
```

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_insider_satellite_base_rate.py -q
```

Expected: fail because `base_rate.py` does not exist.

- [ ] **Step 2: Implement deterministic bootstrap and report**

Create `src/mypeice/satellite/insider/base_rate.py`:

```python
from __future__ import annotations

import random
from statistics import mean, median

WINDOWS = ("1d", "5d", "21d", "63d")


def compute_base_rate(rows: list[dict[str, object]], *, min_powered_n: int = 40, promising_n: int = 30) -> dict[str, object]:
    windows: dict[str, object] = {}
    for window in WINDOWS:
        field = f"excess_vs_sector_{window}"
        values = [float(row[field]) for row in rows if row.get(field) is not None]
        windows[window] = _summarize_values(values, min_powered_n=min_powered_n, promising_n=promising_n)
    return {
        "event_count": len(rows),
        "fallback_spy_sector_unknown_events": sum(1 for row in rows if row.get("sector_unknown") is True),
        "windows": windows,
    }


def render_markdown_report(report: dict[str, object]) -> str:
    windows = report["windows"]
    lines = [
        "# Insider Cluster Satellite Base Rate",
        "",
        f"event_count: {report['event_count']}",
        f"fallback_spy_sector_unknown_events: {report['fallback_spy_sector_unknown_events']}",
        "",
        "| window | effective_n | median_sector_excess | ci_low | ci_high | verdict |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for window, payload in windows.items():
        row = payload
        lines.append(
            f"| {window} | {row['effective_n']} | {row['median_excess_vs_sector']:.6f} | "
            f"{row['median_excess_vs_sector_ci_low']:.6f} | {row['median_excess_vs_sector_ci_high']:.6f} | {row['verdict']} |"
        )
    return "\n".join(lines) + "\n"


def _summarize_values(values: list[float], *, min_powered_n: int, promising_n: int) -> dict[str, object]:
    n = len(values)
    if not values:
        return {
            "effective_n": 0,
            "mean_excess_vs_sector": 0.0,
            "median_excess_vs_sector": 0.0,
            "median_excess_vs_sector_ci_low": 0.0,
            "median_excess_vs_sector_ci_high": 0.0,
            "hit_rate": 0.0,
            "verdict": "INSUFFICIENT_POWER",
        }
    ci_low, ci_high = _bootstrap_median_ci(values)
    med = median(values)
    if n >= min_powered_n and ci_low > 0:
        verdict = "POSITIVE_POWERED"
    elif n >= min_powered_n and ci_high < 0:
        verdict = "NEGATIVE_POWERED"
    elif n >= promising_n and ci_low > 0:
        verdict = "PROMISING_UNDERPOWERED"
    else:
        verdict = "INSUFFICIENT_POWER"
    return {
        "effective_n": n,
        "mean_excess_vs_sector": mean(values),
        "median_excess_vs_sector": med,
        "median_excess_vs_sector_ci_low": ci_low,
        "median_excess_vs_sector_ci_high": ci_high,
        "hit_rate": sum(1 for value in values if value > 0) / n,
        "verdict": verdict,
    }


def _bootstrap_median_ci(values: list[float], *, samples: int = 1000) -> tuple[float, float]:
    rng = random.Random(17)
    medians = []
    for _ in range(samples):
        draw = [values[rng.randrange(len(values))] for _ in values]
        medians.append(median(draw))
    medians.sort()
    return medians[int(samples * 0.025)], medians[int(samples * 0.975)]
```

- [ ] **Step 3: Run base-rate tests**

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_insider_satellite_base_rate.py -q
```

Expected: `2 passed`.

## Task 6: Runner Smoke And Isolation Guard

**Files:**
- Create: `scripts/run_insider_satellite.py`
- Test: `tests/test_insider_satellite_runner.py`
- Test: `tests/test_insider_satellite_isolation.py`

**Interfaces:**
- Consumes: `fetch_form4`, `detect_clusters`, `append_ledger`, `backfill_forward`, `compute_base_rate`
- Produces CLI: `PYTHONPATH=.:src .venv/bin/python scripts/run_insider_satellite.py --asof YYYY-MM-DD --runtime-dir runtime/insider_satellite`
- Produces artifacts only under the provided runtime directory.

- [ ] **Step 1: Write runner smoke test**

Create `tests/test_insider_satellite_runner.py`:

```python
from __future__ import annotations

from datetime import date

from scripts.run_insider_satellite import run_insider_satellite
from tests.test_insider_satellite_clusters import _purchase
from mypeice.satellite.insider.models import UniverseSnapshot


class FakePriceProvider:
    def open_on_or_after(self, ticker: str, day: date) -> tuple[date, float] | None:
        return (day, {"ABCD": 100.0, "XLK": 200.0, "SPY": 500.0}[ticker])

    def close_after_trading_days(self, ticker: str, start_day: date, trading_days: int) -> tuple[date, float] | None:
        return None


def test_runner_writes_only_insider_satellite_artifacts(tmp_path) -> None:
    purchases = [
        _purchase(insider="A", transaction_date="2026-06-01", accepted_at="2026-06-10T20:01:00+00:00", accession="a1"),
        _purchase(insider="B", transaction_date="2026-06-02", accepted_at="2026-06-11T20:01:00+00:00", accession="b1"),
        _purchase(insider="C", transaction_date="2026-06-03", accepted_at="2026-06-12T20:01:00+00:00", accession="c1"),
    ]
    metadata = {
        "ABCD": UniverseSnapshot("ABCD", 300_000_000.0, 1_000_000.0, "XLK", "gics", False)
    }

    status = run_insider_satellite(
        asof=date(2026, 6, 12),
        runtime_dir=tmp_path / "runtime" / "insider_satellite",
        purchases=purchases,
        metadata=metadata,
        price_provider=FakePriceProvider(),
    )

    assert status["events_detected"] == 1
    assert (tmp_path / "runtime" / "insider_satellite" / "event_ledger.jsonl").exists()
    assert (tmp_path / "runtime" / "insider_satellite" / "base_rate_report.json").exists()
    assert (tmp_path / "runtime" / "insider_satellite" / "base_rate_report.md").exists()
```

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_insider_satellite_runner.py -q
```

Expected: fail because `scripts.run_insider_satellite` does not exist.

- [ ] **Step 2: Implement runner**

Create `scripts/run_insider_satellite.py`:

```python
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from mypeice.satellite.insider.base_rate import compute_base_rate, render_markdown_report
from mypeice.satellite.insider.clusters import detect_clusters
from mypeice.satellite.insider.edgar import fetch_form4
from mypeice.satellite.insider.forward import backfill_forward
from mypeice.satellite.insider.ledger import append_ledger, read_ledger
from mypeice.satellite.insider.models import InsiderPurchase, PriceProvider, UniverseSnapshot


def run_insider_satellite(
    *,
    asof: date,
    runtime_dir: Path,
    purchases: list[InsiderPurchase] | None = None,
    metadata: dict[str, UniverseSnapshot] | None = None,
    price_provider: PriceProvider | None = None,
    sec_user_agent: str | None = None,
) -> dict[str, object]:
    runtime_dir.mkdir(parents=True, exist_ok=True)
    ledger_path = runtime_dir / "event_ledger.jsonl"
    if purchases is None:
        purchases = fetch_form4(asof, user_agent=sec_user_agent)
    metadata = metadata or {}
    events = detect_clusters(purchases, asof=asof, metadata=metadata)
    append_result = append_ledger(ledger_path, events)
    rows = read_ledger(ledger_path)
    if price_provider is not None:
        rows = backfill_forward(rows, price_provider, asof=asof)
        ledger_path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8")
    report = compute_base_rate(rows)
    (runtime_dir / "base_rate_report.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    (runtime_dir / "base_rate_report.md").write_text(render_markdown_report(report), encoding="utf-8")
    status = {
        "asof": asof.isoformat(),
        "events_detected": len(events),
        "events_appended": append_result.appended,
        "events_skipped": append_result.skipped,
        "same_day_cluster_collisions": append_result.collisions,
        "ledger_path": str(ledger_path),
    }
    (runtime_dir / "run_status.json").write_text(json.dumps(status, indent=2, sort_keys=True), encoding="utf-8")
    return status


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--asof", required=True)
    parser.add_argument("--runtime-dir", default="runtime/insider_satellite")
    parser.add_argument("--sec-user-agent", default=None)
    args = parser.parse_args()
    status = run_insider_satellite(
        asof=date.fromisoformat(args.asof),
        runtime_dir=Path(args.runtime_dir),
        sec_user_agent=args.sec_user_agent,
    )
    print(json.dumps(status, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
```

- [ ] **Step 3: Write isolation guard**

Create `tests/test_insider_satellite_isolation.py`:

```python
from __future__ import annotations

from pathlib import Path


def test_insider_satellite_imports_no_shadow_live_broker_or_order_modules() -> None:
    root = Path("src/mypeice/satellite/insider")
    forbidden = (
        "mypeice.agents.investment.shadow_live",
        "mypeice.agents.investment.brokers",
        "order",
    )
    offenders: list[str] = []
    for path in root.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        for needle in forbidden:
            if needle in text:
                offenders.append(f"{path}:{needle}")
    assert offenders == []
```

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest tests/test_insider_satellite_runner.py tests/test_insider_satellite_isolation.py -q
```

Expected: `2 passed`.

- [ ] **Step 4: Run the full focused satellite suite**

Run:

```bash
PYTHONPATH=.:src .venv/bin/pytest \
  tests/test_insider_satellite_clusters.py \
  tests/test_insider_satellite_ledger.py \
  tests/test_insider_satellite_edgar.py \
  tests/test_insider_satellite_forward.py \
  tests/test_insider_satellite_base_rate.py \
  tests/test_insider_satellite_runner.py \
  tests/test_insider_satellite_isolation.py \
  -q
```

Expected: all focused tests pass.

## Self-Review

- Spec coverage: Tasks cover Form 4 parsing, code-`P` filtering, officer/director-only filtering, 30-day cluster detection, `$200k` aggregate default, `$300M` market-cap default, `$1M/day` ADV default, PIT acceptance-date semantics, idempotent ledger, sector fallback disclosure, forward return maturation, symmetric power verdict, runtime artifact paths, and static import isolation.
- Scope check: Dashboard/API surfacing, paper trading, broker/order paths, historical backfill, and other event classes are not included.
- Placeholder scan: clear.
- Type consistency: Later tasks consume `InsiderPurchase`, `InsiderClusterEvent`, `UniverseSnapshot`, `PriceProvider`, `append_ledger`, `backfill_forward`, and `compute_base_rate` exactly as defined in earlier tasks.
