# Insider Cluster Satellite v0 — Design Spec

- **Date:** 2026-06-23
- **Status:** Approved design, pre-implementation
- **Owner:** simonwang
- **Scope:** A standalone, observation-only event-driven universe (satellite) that selects names by insider open-market cluster buying, captures them forward, and accumulates a falsifiable base rate. It is physically isolated from the AI-infra shadow-live ("Core") book.

## 1. Why this exists (context)

The Core book is an AI-infrastructure sector-beta basket sourced from a ChatGPT prompt ("names that could rise over 3–5 years"). It is a multi-year beta bet, not a demonstrated stock-selection edge — the owner has no track record of picking winners, and intra-pool selection has already been shown to have `NO_POSITIVE_EDGE` with harmful rotation.

This satellite is **not** an overlay on the Core beta. It is a separate, small second book whose v0 goal is **not "event alpha"** but:

> Build the first reproducible, point-in-time-clean, **falsifiable** universe-selection process the owner has ever had, and measure it forward before risking any capital.

Honest expected floor: the process most likely proves it has **no tradeable edge**. That is still a successful v0, because for the first time the selection process can be measured and rejected on evidence rather than hindsight.

### Hard boundaries (non-negotiable)
- **Separate book.** Different risk structure (illiquidity, gap risk, slow signal). Never merged into shadow-live.
- **Observation-only.** The ledger feeds no buy/sell decision. The promotion verdict is a report a human reads, not a wired signal.
- **Forward-capture only.** No backtest claims. No historical event backfill — capturing restated/after-the-fact data re-creates the same hindsight contamination as the Core pool.
- **Physical isolation.** Zero imports from `mypeice.agents.investment.shadow_live` or any broker/order module. Enforced by a test.

## 2. Signal definition

- **Source:** SEC EDGAR Form 4 filings, transaction code `P` (open-market purchases) only.
- **Cluster:** within a 30-calendar-day sliding window, **≥3 distinct insiders** (officers/directors) with code-`P` purchases in the same issuer.
- **Excluded:** option exercises and other non-`P` codes; 10% beneficial owners / institutional filers (officers and directors only count toward the cluster).
- **Aggregate dollar floor (v0 default, tunable):** total cluster purchase value ≥ **$200,000**.
- **Universe filters (v0 defaults, tunable):**
  - Market cap ≥ **$300M** (exclude nano/micro junk; keep small caps, where insider edge is strongest).
  - Average daily dollar volume ≥ **$1M** (ensure the name is at least minimally observable/tradeable if later promoted).

## 3. Components (single-purpose, isolation-first)

Pure logic lives in a new package `src/mypeice/satellite/insider/`. The daily runner lives in `scripts/`. All artifacts are written only under `runtime/insider_satellite/`.

| Unit | Responsibility | Depends on | Testability |
|---|---|---|---|
| `fetch_form4(date)` | Pull EDGAR daily-index for a date, filter form type 4, download Form 4 XML, normalize to records | EDGAR HTTP (mandatory `User-Agent`) | Fixture XML, no network |
| `apply_universe_filter(records)` | Market-cap floor + ADV floor; drop 10% owners / institutional filers / non-`P` codes | None | Pure |
| `detect_clusters(purchases, asof)` | 30-day sliding window grouped by issuer; emit event when ≥3 distinct insiders and aggregate value ≥ floor | None | Pure, deterministic |
| `append_ledger(events)` | Idempotent append to `event_ledger.jsonl`, deduped by `event_id` (= `ticker + cluster_asof_date + source_accession_hash`) | Filesystem | Pure logic + tmp file |
| `backfill_forward(ledger, price_fetcher, asof)` | For events whose 1/5/21/63-trading-day windows have matured, compute event-relative return + excess vs sector ETF and SPY | Injected `price_fetcher` | Injected fake fetcher |
| `compute_base_rate(ledger)` | Aggregate matured events → per-window mean/median/hit-rate + **symmetric power verdict** | None | Pure |
| `scripts/run_insider_satellite.py` | Orchestrate ingest → filter → detect → append → backfill → report; fully idempotent / re-runnable | All above | Smoke |

## 4. Data flow

```
EDGAR daily-index
  → fetch_form4
  → normalize
  → apply_universe_filter
  → 30-day rolling purchase store
  → detect_clusters
  → event_ledger.jsonl
  → (subsequent days) backfill_forward
  → base_rate_report.{json,md}
  → human reads promotion gate
```

## 5. Ledger schema

`runtime/insider_satellite/event_ledger.jsonl` — one event per line:

```
event_id            # ticker + cluster_asof_date + source_accession_hash  (idempotency key)
ticker / cik
cluster_asof_date   # date the 3rd distinct insider's qualifying Form 4 became PIT-visible to the system
latest_purchase_date # latest transaction date among purchases in the cluster; never used as the as-of trigger
n_insiders / insiders[] / roles[]
total_value_usd
cluster_value_bps_mcap # total_value_usd / market_cap, in basis points, for size normalization
sector_etf          # mapped SPDR sector ETF
sector_source       # gics | classification_cache | fallback_spy
sector_unknown      # true when sector_etf fallback is SPY because sector is unknown
entry_ref_price     # open price on detection date or later — NEVER a pre-filing price
source_accession[]  # original EDGAR filing URLs
source_timestamp    # filing acceptance datetime (PIT anchor)
capture_timestamp
fwd_1d / fwd_5d / fwd_21d / fwd_63d                # null until matured
excess_vs_sector_1d/5d/21d/63d                     # null until matured
excess_vs_spy_1d/5d/21d/63d                        # null until matured
```

### Sector ETF mapping
Map the issuer's GICS sector → SPDR sector ETF (`XLK`, `XLF`, `XLE`, `XLV`, `XLI`, `XLY`, `XLP`, `XLU`, `XLB`, `XLRE`, `XLC`). Fallback to `SPY` when sector is unknown, but mark `sector_unknown=true` and `sector_source=fallback_spy` so sector-adjusted statistics can disclose how many events were really market-adjusted.

## 6. PIT discipline (baked in)

- `source_timestamp` = filing acceptance datetime; this is the only legitimate "as-of" anchor.
- `cluster_asof_date` is derived from the qualifying filing acceptance timestamp, not from the insider transaction date.
- `entry_ref_price` is taken on the detection date or later — never before the filing.
- Forward returns are measured strictly after detection.
- No restated data is used; no historical events are backfilled. Capture begins only from the go-live date forward.

## 7. Promotion gate (observation → candidate paper capital)

`compute_base_rate` emits `runtime/insider_satellite/base_rate_report.{json,md}` with, per window:
- mean / median excess return vs sector ETF and vs SPY
- hit rate
- effective_n and a two-sided confidence interval
- a **symmetric power verdict** ∈ `{POSITIVE_POWERED, NEGATIVE_POWERED, POWERED_NULL, PROMISING_UNDERPOWERED, INSUFFICIENT_POWER}` — both positive and negative conclusions must be powered before they count (the lesson from the Core selection-edge work).

Median significance uses a bootstrap confidence interval over event-level median excess return. Verdict ladder:
- effective_n ≥ **40** and CI low > 0 → `POSITIVE_POWERED`
- effective_n ≥ **40** and CI high < 0 → `NEGATIVE_POWERED`
- effective_n ≥ **40** and CI straddles 0 → `POWERED_NULL` (adequate power, no edge found — a basis to **kill**, explicitly distinct from "insufficient power / keep collecting")
- effective_n **30-39** and CI low > 0 → `PROMISING_UNDERPOWERED` (cannot promote)
- otherwise → `INSUFFICIENT_POWER`

**Promotion requires:** a `POSITIVE_POWERED` verdict (effective_n ≥ 40 AND median sector-excess bootstrap CI lower bound > 0). Otherwise the satellite stays in observation, or is killed. No capital — even paper — moves before this gate passes.

## 8. Error handling

- **Network failure:** fail-open — log and skip the day; do not crash. The runner is idempotent, so skipped days backfill on a later run.
- **Malformed XML:** skip and count; never abort the batch.
- **Missing price data:** leave the affected window `null`, retry next run; never substitute a proxy value.
- **Idempotency / cluster identity:** a cluster's identity is `(ticker, cluster_asof_date)`, not the full `event_id` (which carries an accession_hash that shifts when a re-run re-detects the same cluster with a refined filing set). Exact `event_id` matches replace in place; a same-identity event with a different `event_id` **merges** into the existing row (union of accessions, refined `event_id` adopted) and is surfaced as a `merged` collision — never appended as a second row. So one cluster maps to exactly one ledger row.
- **Gate double-count defense:** `compute_base_rate` additionally de-dupes input rows by `(ticker, cluster_asof_date)` (keeping the latest) before counting, so even a manually-edited or otherwise duplicated ledger cannot inflate `effective_n`.

## 9. Testing

- Unit tests with fixtures: `detect_clusters`, `apply_universe_filter`, excess-return math, power calculation.
- `fetch_form4` tested against a saved Form 4 XML fixture — no network in tests.
- Runner smoke test with injected fakes.
- `test_isolation`: assert the `satellite/insider` package imports nothing from `mypeice.agents.investment.shadow_live` and nothing from any broker/order module.
- TDD: start with the red test for `detect_clusters`.

## 10. Explicitly out of scope for v0

- Any trading, order, or paper-execution path.
- Dashboard / API surfacing.
- Other event classes (post-earnings drift, M&A spread). v0 proves the pipeline on one class first.
- Reusing `event_analyzers/insider.py` or the Core tier pipeline (rejected: would couple the two books).
