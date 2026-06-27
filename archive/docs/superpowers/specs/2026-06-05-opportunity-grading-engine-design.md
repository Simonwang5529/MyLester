# Dynamic Opportunity Grading Engine - Design

**Date:** 2026-06-05
**Goal:** Produce one daily S/A/B/C opportunity scorecard that answers whether capital should be deployed today, into which names, and at what size, without locking the system to a fixed watchlist.

---

## Core Principle

The scorecard must not start from "the usual 5-10 tickers." It must start from a dynamically assembled candidate universe, then grade every candidate using the same evidence contract.

Fixed ticker lists are allowed only as:

- seed lists for cheap recurring scans
- current holdings context
- manual risk-budget overrides
- source-event read-through anchors

They are not allowed to be the full candidate universe, the final eligible universe, or the reason a ticker receives a better grade.

The system should behave like multiple probes over the market: price leadership, event context, relative strength, current holdings, sympathy chains, alpha radar, world-model events, and liquidity should each contribute evidence. A candidate should enter the scorecard because current evidence justifies it, not because it was already on a preferred list.

Small, less-famous names are especially important. Real breakout opportunities often appear before they become consensus names: volume changes first, event chains become visible, relative strength turns up, and only later does the market narrative become obvious. The design must therefore allow an unfamiliar ticker to enter as a B/probe candidate when several independent probes agree, even if it is not yet suitable for A/S sizing.

---

## Problem

The existing system can produce ranked candidates, watch-only names, and alpha scores, but it still leaves the real decision unclear:

> Is today's opportunity strong enough to deploy capital, and how much should be used?

The old "3 candidates" style is too narrow. A better daily output must:

- discover candidates dynamically
- compare current holdings, known watchlist names, and newly surfaced names on the same scale
- separate long-term core holdings from one-week tactical trades
- enforce sleeve and loss-risk limits
- record both selected and not-selected candidates for later attribution
- explain what is missing before a candidate can be upgraded

---

## Architecture

Use three layers, not one fixed score function.

```
CandidateUniverseBuilder
    -> gathers all possible tickers from dynamic sources

EvidenceBuilder
    -> builds one normalized evidence record per ticker

OpportunityGrader
    -> assigns grade, size, reason, and rejection/upgrade path
```

### New or revised modules

- `candidate_universe_builder.py`
  - Builds the dynamic candidate pool.
  - Pure orchestration; no grading.

- `opportunity_grader.py`
  - Pure grading and sizing logic.
  - No data fetching.

- `portfolio_sleeves.py`
  - Risk-budget and sizing rules only.
  - Must not be used as the candidate source.

- `opportunity_scorecard_store.py`
  - Persists scorecards and candidate snapshots.

---

## Candidate Universe

The daily universe should be the union of several sources. Each source contributes tickers plus source metadata.

| Source | Purpose | Examples |
|---|---|---|
| Current holdings | Existing exposure and core context | live portfolio DB, QQQ, NVDA if held |
| Dynamic core selector | Monthly/quarterly large-cap leadership | dynamic core score pool |
| Alpha radar | Intraday/small-mid cap explosive candidates | volume breakout, catalyst, momentum |
| Rotating discovery pool | Prevent tunnel vision | sampled discovery names |
| World model events | Recent meaningful interpreted events | `interpreted_events.affected_tickers` |
| Source-event read-through | Sympathy candidates from leaders | AVGO earnings -> CRDO/ALAB/MRVL |
| Theme events | Market-wide thesis propagation | AI power, quantum, defense, cybersecurity |
| Manual watchlist | User priority and known interests | user-added Trading Desk watchlist |
| Market movers | New leadership not already known | high relative volume / gap / RS movers |
| Obscure breakout probes | Small-name opportunities before consensus | unknown ticker with volume, catalyst, RS turn, clean stop |

### Required behavior

- A ticker not present in any fixed list can still enter the scorecard if current evidence is strong.
- Fixed watchlists can increase scan priority, but not grade.
- Unknown tickers default to active/probe risk sizing only after liquidity and quality checks.
- The universe builder must return metadata showing why each ticker was included.
- Small-name candidates should not be discarded for being unfamiliar. They should be capped by evidence quality, liquidity, volatility, and stop definition.

Example:

```python
@dataclass(frozen=True)
class CandidateSource:
    source: str
    reason: str
    confidence: float

@dataclass(frozen=True)
class CandidateSeed:
    ticker: str
    sources: list[CandidateSource]
```

---

## Evidence Contract

Every candidate should be transformed into a single comparable evidence record before grading.

```python
@dataclass(frozen=True)
class OpportunityEvidence:
    ticker: str
    sources: list[CandidateSource]

    portfolio_role: str          # core_holding | active_holding | watchlist | new_candidate
    holding_horizon: str         # months | weeks | days | not_held
    current_weight_pct: float

    market_regime: str           # risk_on | neutral | risk_off
    session_state: str           # premarket | opening_window | regular_intraday | late_day | closed

    rs_rank: int | None
    rs_class: str                # protected | strong | neutral | weak | rejected
    rs_score: float | None
    trend_1w_pct: float | None
    trend_1m_pct: float | None

    planner_label: str           # long_candidate | watch_only | avoid | unavailable
    entry_state: str             # invalid | constructive | probe | confirmed | scale
    alpha_score: float | None
    prediction_confidence: float | None

    catalyst_score: float        # 0-100
    catalyst_freshness_hours: float | None
    catalyst_type: str           # earnings | guidance | sector_readthrough | macro | technical | none
    event_ids: list[str]

    liquidity_score: float       # 0-100
    avg_dollar_volume: float | None
    volatility_score: float      # 0-100, higher means cleaner/risk-manageable

    entry_price: float | None
    stop_price: float | None
```

No candidate should be graded from a partial ticker-only record. If evidence is missing, the grade should be capped and the missing fields must be named.

---

## Portfolio Sleeves

Sleeves are risk rules, not candidate lists.

### Correct responsibility

`portfolio_sleeves.py` should answer:

- How large can this position be?
- Is it core, active, or probe risk?
- What is the max single-position cap?
- Does current exposure already exceed the sleeve budget?

It should not answer:

- Should this ticker be considered?
- Is this ticker better than another ticker?
- Is this ticker allowed to appear in the scorecard?

### Dynamic sleeve classification

Sleeve assignment should use both configured overrides and evidence.

```python
@dataclass(frozen=True)
class SleeveRule:
    name: str
    target_pct: float
    max_single_position_pct: float
    default_grade_cap: str | None

@dataclass(frozen=True)
class SleeveAssignment:
    sleeve: str
    reason: str
    max_single_position_pct: float
```

Classification order:

1. If ticker is currently held, use portfolio role and existing book.
2. If a user override exists, apply it but still record the override.
3. If evidence supports durable mega/large-cap leadership, classify as `core_book_candidate`.
4. If evidence supports liquid tactical trade, classify as `active_book`.
5. If evidence is high-upside but volatile, thin, early, or small-cap, classify as `probe_lab`.
6. If evidence is insufficient, classify as `watch_only`.

Configured ticker membership can exist as an override file or DB table, but the default path must be dynamic.

---

## Grade Definitions

Grades represent actionability today, not company quality.

### S - Exceptional Deployment Opportunity

Rare. Expected frequency: 2-5 per year.

Target size: 12-20% of account, capped by sleeve exposure and max-loss rule.

All must be true:

1. Market regime is `risk_on`.
2. Tech/main theme confirmation is positive: QQQ/SMH/sector proxy confirms, not diverges.
3. Candidate is top-tier relative strength: `protected` or `strong`, rank #1-#2 among today's dynamic candidate set.
4. Catalyst is explicit, fresh, and material.
5. Entry state is `confirmed` or `scale`.
6. Liquidity is strong enough for the proposed size.
7. No unresolved high-severity contra evidence exists in the world model.

S is not "NVDA because NVDA is familiar." S is "today's evidence says this is one of the rare moments where concentrated deployment is justified."

### A - Main Attack Opportunity

Strong but not exceptional.

Target size: 5-10% of account, capped by sleeve exposure and max-loss rule.

Must be true:

1. Market regime is `risk_on` or `neutral`.
2. RS class is `strong` or `protected`.
3. Planner label is `long_candidate` or entry state is `confirmed`.
4. Catalyst or price/flow confirmation is present.
5. Liquidity and stop-distance support the proposed position size.

A can be a current holding, known watchlist name, or newly discovered ticker.

### B - Probe

Small deployment or simulated deployment.

Target size: 0.5-2% of account.

Any of the following can qualify:

- AlphaRadar score >= 60 with fresh catalyst and acceptable liquidity.
- Entry state is `probe` but not yet confirmed.
- Candidate has strong catalyst evidence but RS/trend is still developing.
- Setup is promising but market regime is risk-off.
- New candidate has enough evidence to test, but not enough history for active-book size.
- Small, less-famous ticker is simultaneously detected by several probes: unusual volume, fresh catalyst, improving RS, source-event read-through, and a definable stop.

Probe is still a real action in paper-account and tracking systems. It must be persisted and evaluated later.

### C - Watch Only

No capital deployment.

Reasons include:

- weak or rejected RS
- missing catalyst
- poor liquidity
- no clean entry state
- overextended move
- high contra evidence
- insufficient evidence freshness

C candidates remain useful because they show what the system saw and rejected.

---

## Hard Gates

Hard gates apply after grade is estimated and before size is finalized.

| Gate | Condition | Effect |
|---|---|---|
| Opening window | Session is `opening_window` | Cap at B unless S evidence is exceptional and stop is defined |
| Probe cap | Sleeve is `probe_lab` | Max 2% account |
| Max loss | Loss to stop exceeds 0.5% account | Reduce size until compliant |
| Liquidity | Avg dollar volume too low | Cap at B or C |
| Missing stop | No stop price for deployable grade | Cap at C, except watch-only |
| Contra evidence | Recent high-confidence negative event | Cap at B or C |
| Existing exposure | Already overweight in sleeve/ticker | Reduce size or watch only |
| Stale evidence | Catalyst/price data too old | Cap grade and request refresh |

Sizing:

```python
max_loss_usd = account_value * 0.005
stop_distance = abs(entry_price - stop_price)
max_shares_by_loss = max_loss_usd / stop_distance
max_position_by_loss = max_shares_by_loss * entry_price
target_position_usd = grade_target_pct * account_value
recommended_usd = min(target_position_usd, max_position_by_loss, sleeve_cap_usd)
```

---

## Scorecard Output

```python
@dataclass(frozen=True)
class GradedOpportunity:
    ticker: str
    grade: str                    # S | A | B | C
    action: str                   # deploy | probe | watch | avoid
    sleeve: str
    target_position_pct: float
    max_loss_pct: float

    rs_rank: int | None
    rs_class: str
    alpha_score: float | None
    catalyst_score: float
    liquidity_score: float

    sources: list[CandidateSource]
    event_ids: list[str]
    rules_fired: list[str]

    why: list[str]
    why_not_higher: str
    missing_evidence: list[str]
    contra_evidence: list[str]

@dataclass(frozen=True)
class OpportunityScorecard:
    as_of: str
    generated_at: str
    account_value: float
    market_regime: str
    session_state: str

    day_verdict: str              # S_opportunity | A_opportunity | B_only | watch_day
    top_action: GradedOpportunity | None

    s_opportunities: list[GradedOpportunity]
    a_opportunities: list[GradedOpportunity]
    b_opportunities: list[GradedOpportunity]
    c_watch: list[GradedOpportunity]

    full_candidate_count: int
    selected_count: int
    rejected_count: int
    universe_sources: dict[str, int]
    rs_ranking: list[dict]
    rules_fired: list[str]
```

---

## Persistence

Persist both the final scorecard and the full candidate funnel.

### `opportunity_scorecards`

```sql
CREATE TABLE opportunity_scorecards (
    id          TEXT PRIMARY KEY,
    as_of       TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    scorecard_json TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX ix_opp_scorecards_as_of ON opportunity_scorecards(as_of);
```

### `opportunity_candidate_snapshots`

```sql
CREATE TABLE opportunity_candidate_snapshots (
    id              TEXT PRIMARY KEY,
    scorecard_id    TEXT NOT NULL,
    as_of           TEXT NOT NULL,
    ticker          TEXT NOT NULL,
    selected        INTEGER NOT NULL,
    grade           TEXT NOT NULL,
    action          TEXT NOT NULL,
    sleeve          TEXT NOT NULL,
    rank_overall    INTEGER,
    score_json      TEXT NOT NULL,
    evidence_json   TEXT NOT NULL,
    rules_json      TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
CREATE INDEX ix_opp_candidates_as_of_ticker
    ON opportunity_candidate_snapshots(as_of, ticker);
```

This table is required. Without rejected/not-selected candidates, later attribution cannot tell whether the system selected well or merely got lucky.

---

## Data Flow

```
1. CandidateUniverseBuilder.build()
   -> returns dynamic CandidateSeed list

2. EvidenceBuilder.build_many(seeds)
   -> adds RS, AlphaRadar, planner, world-model, catalyst, liquidity, holdings, and session evidence

3. OpportunityGrader.grade(evidence_records, account_context)
   -> assigns S/A/B/C, action, size, gates, and explanations

4. OpportunityScorecardStore.save(scorecard, full_candidate_snapshots)
   -> persists selected and rejected candidates

5. API and dashboard read latest scorecard
```

The grader should stay pure. Fetching belongs in the universe/evidence builders.

---

## Market Regime

V1 can use the existing simple proxy:

- `risk_on`: QQQ day change > 0 and QQQ > 20-day SMA
- `risk_off`: QQQ day change < -1% or QQQ is more than 2% below 20-day SMA
- `neutral`: everything else

But the interface should allow adding:

- VIX
- breadth
- SMH/SOXX semiconductor confirmation
- style rotation
- rate/macro event risk

Do not bake QQQ-only logic into the grade rules forever.

---

## API

```
GET /investment/opportunity-scorecard
  ?date=YYYY-MM-DD
  ?refresh=false
```

Response:

```json
{
  "scorecard": {},
  "candidate_count": 48,
  "generated_at": "2026-06-05T09:05:00-04:00"
}
```

Also expose the full funnel for debugging:

```
GET /investment/opportunity-scorecard/candidates?date=YYYY-MM-DD
```

This should return selected and rejected candidates with evidence summaries.

---

## Dashboard

The dashboard should show:

- day verdict
- top action
- S/A/B/C grouped candidates
- recommended size and max-loss size
- why / why not higher
- rules fired
- candidate source counts
- "newly discovered today" names
- rejected high-interest names with one-line reason

Avoid a dashboard that only shows the winners. The system needs to reveal what it evaluated and rejected.

---

## Tests

Required tests:

- A ticker outside all fixed lists can enter the scorecard when evidence is strong.
- Sleeve membership does not create candidate eligibility by itself.
- Unknown ticker with strong evidence is not dropped.
- Unknown small-name ticker with multi-probe evidence receives B/probe instead of being filtered out for unfamiliarity.
- Probe cap always limits size to <= 2%.
- Missing stop price caps deployable grades to C.
- S requires all exceptional conditions.
- A is allowed for current holdings and newly discovered candidates.
- Risk-off market caps long candidates to B unless explicitly configured otherwise.
- Candidate snapshots persist selected and not-selected rows.
- Universe builder returns source metadata for every ticker.
- `AlphaRadarService.scan()` default path includes dynamic discovery or callers must pass the unified dynamic universe consistently.

---

## Implementation Order

1. Refactor `portfolio_sleeves.py` so fixed tickers are overrides, not the source of truth.
2. Add `candidate_universe_builder.py`.
3. Add `OpportunityEvidence` and evidence builder.
4. Implement pure `OpportunityGrader`.
5. Persist scorecard plus full candidate snapshots.
6. Add API endpoint and dashboard panel.
7. Add attribution query comparing selected vs not-selected outcomes.

---

## Non-Negotiables

- No final scorecard may be generated from only hardcoded ticker lists.
- Every candidate must carry source metadata.
- Every deployable grade must have entry, stop, and max-loss sizing.
- Every meaningful candidate decision must be persisted.
- Core holdings and tactical trades must keep separate horizons.
- A familiar ticker does not deserve a higher grade because it is familiar.
- A new ticker does not deserve exclusion because it is new.
- Small-name breakout candidates should be captured early, sized small, persisted, and evaluated later.

---

## Out of Scope For V1

- Automatic live order placement
- Options strategies
- Short trades
- Fully continuous intraday re-grading
- Premium LLM analysis for every candidate by default

V1 should be deterministic and cheap by default. LLM synthesis can explain the top few candidates after the deterministic funnel has done the hard filtering.
