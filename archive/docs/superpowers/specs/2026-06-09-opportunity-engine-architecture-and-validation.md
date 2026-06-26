# Opportunity Engine Architecture And Validation

**Date:** 2026-06-09  
**Status:** Formal architecture and validation baseline  
**Goal:** Define what the Opportunity Engine is responsible for, what each sub-engine is responsible for, and how each layer must be validated without forcing every module to justify itself by standalone return.

---

## Core Position

The `Opportunity Engine` is the system that turns market observations into actionable opportunities. It is not one score and it is not one model.

It is composed of specialized sub-engines:

- `Flow Engine`
- `Recovery Engine`
- `Catalyst Engine`
- `Macro Engine`
- `Event Engine`
- `Risk Engine`
- `Execution Engine`

The key rule is:

> Only the full Opportunity Engine should be judged primarily by realized trading return.  
> Individual sub-engines should be judged first by whether they perform their own role correctly.

This prevents a structural mistake:

> A discovery layer should not be rejected only because a later risk or execution layer failed to monetize what it found.

---

## System Objective

The Opportunity Engine exists to answer:

1. Where are the real opportunities in the market right now?
2. Why are they happening?
3. Which of them are safe enough to engage?
4. How should the system enter them?

This implies a staged decision chain rather than a single-factor optimization.

---

## Module Responsibilities

### Flow Engine

Responsibility:

- Detect unusual capital flow, leadership, momentum expansion, relative volume expansion, and intraday participation anomalies.
- Surface candidate opportunities early.

Not responsible for:

- Final trade approval
- Long-horizon alpha proof
- Cross-sectional 10D/20D factor ranking proof
- Entry timing optimization

The `Flow Engine` is a discovery layer, not a final return layer.

### Recovery Engine

Responsibility:

- Detect oversold names that are entering credible repair or rebound regimes.
- Surface recovery candidates before the repair is obvious.

Not responsible for:

- Explaining macro causes
- Approving trade size
- Final execution quality

### Catalyst Engine

Responsibility:

- Explain why the move may be happening.
- Convert raw movement into event-backed or thesis-backed context.
- Distinguish random price movement from catalyst-linked movement where possible.

Not responsible for:

- Discovering every opportunity on its own
- Enforcing trade safety
- Producing final return

### Macro Engine

Responsibility:

- Describe the current environment and what kinds of trades are structurally supported.
- Provide regime context, for example risk-on, risk-off, defensives, cyclicals, AI leadership, rate-sensitive weakness.

Not responsible for:

- Picking exact entries
- Replacing opportunity discovery

### Event Engine

Responsibility:

- Capture scheduled and unscheduled event context such as earnings, CPI, FOMC, guidance, product launches, regulatory shocks, or other event-driven state changes.

Not responsible for:

- Final trade decision
- Intraday execution timing

### Risk Engine

Responsibility:

- Decide whether a surfaced opportunity is safe enough to touch.
- Suppress chase-prone, broken-structure, or context-invalid setups.

Not responsible for:

- Discovering opportunities from scratch
- Explaining catalysts
- Optimizing execution quality after approval

### Execution Engine

Responsibility:

- Convert an approved opportunity into a good entry path.
- Control entry timing, adds, reductions, and path-dependent execution quality.

Not responsible for:

- Discovery coverage
- Long-horizon thesis construction

---

## Decision Chain

The intended decision chain is:

`Market Reality -> Discovery -> Explanation -> Context Filter -> Risk Filter -> Execution`

More concretely:

1. `Flow / Recovery`
   - What is moving or repairing?
   - What deserves attention?

2. `Catalyst / Event`
   - Why is it moving?
   - Is there a concrete explanation or propagation path?

3. `Macro`
   - Does the current regime support this class of opportunity?

4. `Risk`
   - Is it structurally safe enough to engage?

5. `Execution`
   - How should the system enter?

This means a failure in final return can come from multiple places:

- discovery failure
- explanation failure
- regime mismatch
- risk overblocking or underblocking
- execution failure

The architecture must not collapse all of these into “Flow was wrong.”

---

## Validation Framework

Each sub-engine must be validated using the metric that matches its responsibility.

| Engine | Primary validation question | Primary metric |
|---|---|---|
| Flow | Did it detect real short-term opportunities? | Recall, lead time, ranking recall |
| Recovery | Did it detect real repair/rebound opportunities? | Recall, lead time |
| Catalyst | Did it explain meaningful opportunities correctly enough to improve actionability? | Explainability, incremental usefulness |
| Macro | Did it provide context that improved filtering and deployment? | Regime usefulness, downstream lift |
| Event | Did event context meaningfully improve understanding and routing? | Event attribution usefulness |
| Risk | Did it suppress bad trades without destroying too many good ones? | Precision, false-positive suppression, blocked-good-opportunity rate |
| Execution | Did it enter approved opportunities efficiently? | Entry quality, slippage, realized return conditional on approval |
| Opportunity Engine overall | Did the whole system convert opportunities into profitable decisions? | Portfolio return, risk-adjusted return, contribution analysis |

### Hard rule

Do not force all modules to answer the same question.

Examples:

- `Flow` should not be judged mainly as a 20D ranking factor.
- `Risk` should not be judged mainly on raw recall.
- `Execution` should not be judged mainly on discovery coverage.

---

## Flow Engine Validation Standard

### Correct validation objective

`Flow` is a `1-3 trading day short-term opportunity radar`.

It should be validated as a discovery layer:

- did it see the opportunity?
- did it see it early enough?
- did it rank it high enough to matter?

It should not be validated first as:

- a standalone long-horizon alpha engine
- a cross-sectional 10D or 20D factor
- a final trade approval engine

### Primary horizons

Hard validation horizons:

- `T+1 return / alpha`
- `T+3 return / alpha`
- `3D MFE`
- `3D MAE`
- `3D hit rate`
  - max return `>= +2%`
  - max return `>= +3%`

Diagnostic only:

- `T+5 return / alpha`

Not hard-gated:

- `10D`
- `20D`

### Discovery states

For coverage validation, detection counts as success when the opportunity was surfaced into any actionable pre-risk discovery state:

- `WATCH`
- `SETUP`
- `MOMENTUM_WATCH`
- `ENTRY_ALLOWED`

For discovery recall, these should count as misses:

- `NO_TRADE`
- pure late detection after the move is largely complete
- no signal at all

`EXTENDED_RISK` requires explicit handling:

- if the system had already surfaced the name before extension, count it as discovered
- if the only time it appears is after the move is already extended, classify as `late_detection`, not true early discovery

---

## Flow Opportunity Coverage Audit V2

This is the formal V2 validation standard for `Flow`.

### Step 1: Define ground truth

Build a realized opportunity set from actual forward outcomes over a rolling evaluation window, for example the last 30 trading days.

Ground truth must be defined in two scopes:

1. `watchlist ground truth`
   - What did Flow miss inside the names it was already supposed to monitor?

2. `broad-universe ground truth`
   - What did the market do that Flow could not discover because the name never entered the coverage universe?

Do not mix these two. Otherwise scanner failure and universe failure become indistinguishable.

### Step 2: Define realized winners

For each trading day:

- rank names by forward `3D alpha`
- save:
  - `Top10`
  - `Top20`
  - `Top50`
- also save threshold-defined realized opportunities, for example:
  - `future_3d_alpha > 5%`

This creates the daily ground-truth winner set.

### Step 3: Measure opportunity discovery recall

For the realized opportunity set, ask:

> Before or during the relevant opportunity window, did Flow place the name into `WATCH`, `SETUP`, or `MOMENTUM_WATCH`?

Output:

- opportunity count
- detected count
- missed count
- recall

Primary metric:

- `3D opportunity discovery recall`

### Step 4: Measure lead time

Discovery is not enough if it arrives too late.

For each realized opportunity:

- record the first time Flow discovered it
- compare discovery time with the opportunity window

Required outputs:

- average lead time in trading days
- same-day detection rate
- `T-1` detection rate
- `T-2+` detection rate
- late-detection count

Late detection must be reported separately from clean misses.

### Step 5: Measure ranking recall

Flow must not only see winners. It must rank them high enough to matter operationally.

Required outputs:

- `Top10 realized winners recalled by Flow TopN`
- `Top20 realized winners recalled by Flow TopN`
- `Top50 realized winners recalled by Flow TopN`

At minimum report:

- `Top10 recall inside Flow Top20`
- `Top20 recall inside Flow Top50`
- `Top50 recall inside Flow Top100` or the maximum tracked candidate pool

### Step 6: Miss taxonomy

Every miss must be classified into one of the following buckets:

- `not_in_universe`
- `no_signal`
- `below_watch_threshold`
- `late_detection`
- `risk_gate_only_after_extension`
- `bad_sector_mapping`
- `missing_intraday_data`

This is mandatory. A low recall number without decomposition is not actionable.

### Step 7: Incremental information test

Flow is not isolated inside the final system.

The audit must measure what happens as additional layers are added:

1. `Flow alone`
2. `Flow + Catalyst`
3. `Flow + Catalyst + Risk`

Compare:

- recall
- precision
- discovered opportunity count
- false positive count

This answers whether `Flow` contributes useful discovery before the rest of the system filters it.

---

## Flow Success Standard

Initial success criterion:

- `3D opportunity discovery recall > 70%`

But this must always be reported with explicit scope:

- universe
- replay window
- lead-time rule
- realized opportunity definition

Example:

> `Flow 3D discovery recall = 76% on watchlist universe, 30-trading-day window, counting detection by T-1 or earlier.`

Without scope, the number is not trustworthy.

---

## Recovery, Risk, And Execution Validation

### Recovery

Validate as a discovery layer for repair setups:

- rebound recall
- lead time before repair
- false repair rate

### Risk

Validate as a filter:

- precision on approved trades
- good-opportunity block rate
- bad-opportunity suppression rate

Risk should answer:

> When it says no, was it right often enough?  
> When it says yes, did it preserve quality?

### Execution

Validate conditional on already-approved opportunities:

- realized entry quality
- slippage versus reference entry
- adverse excursion after entry
- realized return after execution

Execution should not be blamed for upstream discovery misses, and Flow should not be blamed for poor execution.

---

## Whole-System Validation

Only the full Opportunity Engine should be held primarily responsible for realized trading performance.

Whole-system validation should include:

- realized return
- alpha versus benchmark
- Sharpe / Sortino
- drawdown
- contribution by ticker
- contribution by engine decision stage

The final question is:

> Did the full chain discover, explain, filter, and execute opportunities well enough to make money?

That is a valid system-level question. It is not a valid first question for every sub-engine.

---

## Non-Goals

The following are explicitly not the primary validation targets for `Flow`:

- proving `Flow` as a standalone 10D alpha engine
- proving `Flow` as a standalone 20D cross-sectional ranking factor
- asking whether `Flow` alone should approve trades
- asking whether a `Flow Score` directly maps to final profitability without the rest of the decision chain

---

## Immediate Implementation Direction

The next implementation priority for `Flow` should be:

1. replace pure return-first evaluation with `Opportunity Coverage Audit V2`
2. separate `watchlist recall` from `broad-universe recall`
3. add `lead time` and `ranking recall`
4. add `Flow alone -> Flow + Catalyst -> Flow + Catalyst + Risk` incremental tests
5. keep `5D` diagnostic only
6. remove `10D/20D` from hard gate logic for Flow validation

If Flow recall fails, do not tune entry thresholds first.

If Flow recall passes but final outcomes remain weak, investigate:

- Risk calibration
- Execution quality
- downstream integration failures

---

## Flow Intelligence Engine: STABLE Decision

**Decision**

Flow Intelligence Engine enters `STABLE` state.

**Reasons:**

1. Detection audit framework exists.
2. Coverage audit framework exists.
3. Replay framework exists.
4. Remaining blockers are primarily sample-size and data-source limitations.
5. Additional Flow development is unlikely to change architecture.

**Actions:**

1. Keep forward ledger collection active.
2. Continue passive replay collection.
3. Do not expand Flow scope.
4. Do not integrate into production ranking.
5. Freeze threshold tuning.

---

## Recovery Engine

### Objective

The `Recovery Engine` is the second discovery layer in the Opportunity Engine.

Where `Flow` detects names that are accelerating upward or exhibiting unusual participation, `Recovery` detects names that are **repairing** after damage.

The Recovery Engine must answer:

> "Is this decline still happening, or has capital started returning?"

### Target opportunity classes

- Panic selloffs: indiscriminate selling disconnected from fundamental change
- Oversold dislocations: price has moved beyond what structure supports
- Mean-reversion opportunities: price far from reference equilibrium with early evidence of return
- Capital returning after drawdowns: accumulation pattern emerging after sustained weakness

### Primary horizons

Hard validation horizons:

- `T+1 return / alpha`
- `T+3 return / alpha`
- `3D MFE`
- `3D MAE`
- `3D hit rate`
  - max return `>= +2%`
  - max return `>= +3%`

Diagnostic only:

- `T+5 return / alpha`

Not hard-gated:

- `10D`
- `20D`

### Responsibilities

**Recovery Engine is responsible for:**

- Detecting names entering credible repair or rebound regimes
- Surfacing recovery candidates before the repair becomes obvious to the market
- Distinguishing genuine repair from continued deterioration
- Providing lead time ahead of the visible recovery move

**Recovery Engine is not responsible for:**

- Explaining macro causes of the original decline
- Approving trade size or position limits
- Final execution quality
- Regime-level context (delegated to Macro Engine)

### Validation standard

Validate as a discovery layer for repair setups:

| Metric | Description |
|---|---|
| Rebound recall | Did it detect real repair/rebound opportunities before they were obvious? |
| Lead time before repair | How early did it surface the candidate relative to the recovery move? |
| False repair rate | How often did it surface names that continued to decline? |

Primary metric: `3D rebound discovery recall`

### Discovery states

Detection counts as success when the opportunity was surfaced into any actionable pre-risk state before the primary recovery move began:

- `WATCH`
- `SETUP`
- `RECOVERY_WATCH`
- `ENTRY_ALLOWED`

Late detection after the recovery is already visible in price counts as `late_detection`, not early discovery.

### Miss taxonomy

Every miss must be classified:

- `not_in_universe`
- `no_signal`
- `below_watch_threshold`
- `late_detection`
- `continued_deterioration_misclassified`
- `missing_intraday_data`
- `macro_regime_conflict`

### Relationship to Flow Engine

`Flow` and `Recovery` are parallel discovery layers. They surface different opportunity classes from the same market:

| Layer | Surface condition | Signal direction |
|---|---|---|
| Flow | Acceleration, unusual participation, leadership expansion | Upward momentum |
| Recovery | Repair, rebound, oversold dislocation | Reversal from weakness |

Both feed the same downstream chain: `Catalyst -> Macro -> Risk -> Execution`.

Neither approves trades on its own.

