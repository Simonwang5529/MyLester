# MYPEICE System Architecture Review

**Date:** 2026-06-21  
**Scope:** whole-system architecture with emphasis on Lester Engine, legacy `phase13` code paths, shadow-live, replay, broker boundary, dashboard/audit evidence, and artifact contracts.  
**Method:** static code inspection, CodeGraph call-path review, runtime artifact inspection, existing architecture docs, and focused tests.  

## Executive Verdict

The system has the right high-level shape for a shadow-first investment agent:

```text
Discovery / universe / context
-> score and tier resolution
-> risk and execution qualification
-> shadow-live paper simulation
-> replay and audit artifacts
-> dashboard / human decision support
-> read-only broker sync
```

The strongest architectural property is broker safety. The Lester runtime path, still implemented under the legacy `phase13` namespace, is explicitly market-data-only. The Schwab client exposes no order placement method, and API/report payloads force `trading_enabled=false`, `schwab_order_endpoints_enabled=false`, and `account_mutation_enabled=false`.

The main weakness is not missing functionality. It is contract drift: key modules keep adding fields, fallback behavior, and artifact readers without one authoritative run manifest / schema. The dashboard can combine shadow reports, selector artifacts, quote caches, and audit artifacts produced at different wall-clock times. That is not automatically wrong across non-trading days, but the payload needs a trading-calendar-aware consistency contract so the UI can distinguish a valid no-session gap from a genuinely stale or mixed-run state.

## Evidence Sources

- Architecture docs: `docs/architecture.md`, `docs/superpowers/specs/2026-06-10-opportunity-engine-module-ownership-freeze.md`, `docs/phase13_shadow_live_runtime.md`.
- CodeGraph/code inspection:
  - `src/mypeice/api/main.py`
  - `src/mypeice/agents/investment/shadow_live/candidates.py`
  - `scripts/phase13_schwab_shadow_live.py`
  - `src/mypeice/agents/investment/shadow_live/paper_execution_simulator.py`
  - `src/mypeice/agents/investment/shadow_live/execution_gate.py`
  - `src/mypeice/agents/investment/shadow_live/schwab_market_data.py`
  - `src/mypeice/agents/investment/brokers/schwab.py`
  - `src/mypeice/agents/investment/opportunity_tier.py`
- Runtime artifacts:
  - `runtime/shadow_live/phase13/shadow_daily_report.json`
  - `runtime/shadow_live/phase13/latest_daily_selector_artifact.json`
  - `runtime/shadow_live/phase13/shadow_quote_cache.json`
  - `runtime/shadow_live/phase13/quantstats/phase13_quantstats_summary.json`
  - `runtime/lester_engine_backtests/candidate_forward_attribution/phase13_candidate_forward_attribution.json`
- Verification:
  - `PYTHONPATH=src:. .venv/bin/pytest -q tests/test_phase13_schwab_shadow_live.py tests/test_phase13_artifact_shadow_replay.py tests/test_layered_opportunity_shadow.py tests/test_exit_engine.py tests/test_phase13_candidate_forward_attribution.py tests/test_build_tier_audit_report_script.py`
  - Initial review result: `107 passed in 6.93s`.
  - After calendar-aware Lester freshness fix: `108 passed in 6.52s`.
  - After Lester read-only alias/API identity fix: `110 passed in 6.18s`.

## Current Lester Architecture

```mermaid
flowchart TD
  A["Universe / scorecard rows / Phase12E selector artifacts"] --> B["build_phase13_candidates"]
  B --> C["Lester profile: config + execution gate"]
  C --> D["run_phase13_snapshot"]
  D --> E["Market-data-only Schwab adapter"]
  D --> F["Setup maturity / open-price / VWAP / risk-off filters"]
  F --> G["PortfolioExecutionGate"]
  G --> H["simulate_shadow_run"]
  H --> I["shadow_signal_ledger.jsonl"]
  H --> J["shadow_paper_trades.jsonl"]
  H --> K["shadow_positions.json"]
  H --> L["shadow_daily_report.json"]
  L --> M["/investment/shadow-live/lester/report"]
  L --> N["/investment/shadow-live/lester/audit"]
  O["Replay / QuantStats / candidate attribution artifacts"] --> M
  O --> N
  P["Read-only Schwab account/positions"] --> Q["Broker dashboard surfaces"]
```

## What Is Good

### 1. Broker Boundary Is Strong

`SchwabBrokerClient` is documented and implemented as read-only. It provides OAuth, account reads, positions, balances, transactions, market data, and price history, but no order placement methods.

`SchwabMarketDataAdapter` narrows Lester to quotes/history, and `ensure_market_data_only()` rejects clients exposing `place_order`, `replace_order`, `cancel_order`, `submit_order`, `create_order`, or `mutate_account`.

The Lester report route, currently exposed at the legacy `phase13` URL, also overwrites report payload flags to:

- `trading_enabled = False`
- `schwab_order_endpoints_enabled = False`
- `account_mutation_enabled = False`

Conclusion: current evidence supports “shadow/paper only,” not autonomous live trading.

### 2. Lester Has a Real Operational Spine

`run_phase13_snapshot()` has a concrete sequence:

1. acquire run lock
2. load ledger
3. fetch/merge quote cache
4. update open-position marks
5. apply setup maturity
6. apply open-price and buyday entry filters
7. apply risk-off pause
8. review exits
9. apply portfolio execution gate
10. simulate paper run
11. append signal/trade/outcome/event logs
12. write `shadow_daily_report.json`

This is a workable production-style spine for shadow-live observation.

### 3. Replay/Audit Culture Is Embedded

The repo already has same-pipeline replay scripts, QuantStats artifact generation, candidate forward attribution, audit endpoints, and focused tests. The architecture is not just a UI over ad hoc signals.

### 4. Existing Docs State the Correct Ownership Model

The module ownership freeze correctly defines:

```text
Discovery -> Context -> Unified Score -> Risk Qualification -> Execution Qualification
```

That model is still the right target. The current implementation partially follows it, but not cleanly enough.

## Findings

### P0: Runtime Freshness Contract Is Not Trading-Calendar-Aware

Current runtime evidence shows different wall-clock timestamps:

- `shadow_daily_report.json` run id: `2026-06-19T02:55:28.240172+00:00`
- `shadow_quote_cache.json` last update: `2026-06-19T02:55:28.240172+00:00`
- `latest_daily_selector_artifact.json` generated at: `2026-06-21T13:39:23.594207+00:00`

This is not automatically stale. `2026-06-19` was Juneteenth and U.S. equities were closed, and `2026-06-20` / `2026-06-21` were the weekend. Since there was no regular U.S. equity session between the report and the selector artifact, the wall-clock gap by itself is not evidence that Lester missed live trading decisions.

The architecture risk is narrower but still important: the API report route reads `shadow_daily_report.json`, then dynamically adds latest selector, QuantStats, candidate attribution, quote cache summary, winner-floor backtest, current universe, and freshness fields. Without a trading calendar and run-manifest contract, the dashboard cannot clearly tell the difference between:

- valid no-session carry-forward,
- quote cache stale during an open session,
- selector artifact newer than the shadow decision run,
- audit artifact generated from a different replay/run lineage.

This matters because the page can be technically truthful field-by-field while ambiguous as one combined decision surface.

Recommendation:

- Partial fix implemented after this review: `_phase13_shadow_snapshot_freshness()` now recognizes U.S. equity regular-session holidays/weekends and returns `no_regular_session_since_report` for the 2026-06-19 Juneteenth plus weekend carry-forward case.
- Partial fix implemented after this review: read-only Lester aliases now exist at `/investment/shadow-live/lester/report` and `/investment/shadow-live/lester/audit`; legacy `/investment/shadow-live/phase13/...` routes remain compatible.
- Create a Lester run manifest, stored at the current legacy path as `runtime/shadow_live/phase13/lester_run_manifest.json` or `phase13_run_manifest.json`, written atomically by `run_phase13_snapshot()`.
- Every attached artifact must declare `source_run_id`, `generated_at`, `input_paths`, and `artifact_contract`.
- `/report` and `/audit` should return a top-level `data_consistency` block:
  - `run_id`
  - `market_calendar`
  - `last_regular_session`
  - `next_regular_session`
  - `shadow_report_age`
  - `selector_artifact_age`
  - `quote_cache_age`
  - `attached_artifact_ages`
  - `no_session_gap: true/false`
  - `consistent: true/false`
  - `blocking_reason`
- Dashboard should visually treat open-session stale payloads as stale. For weekends/holidays, it should show a valid no-session carry-forward state instead of implying a failed Lester refresh.

### P1: `build_phase13_candidates()` Owns Too Many Layers

`build_phase13_candidates()` currently handles selector mode, selector lock, raw signals, universe eligibility, freshness guards, tier payload passthrough, deployment class, diagnostic rows, dynamic universe bridge rows, initial probe mapping, and quote-request construction.

That violates the spirit of the ownership freeze. It is doing adapter work, selector work, eligibility work, deployment classification, and diagnostic UI shaping in one 1,480-line file.

Recommendation:

- Split into four contracts:
  - `SelectorSnapshot`: selected symbols, ranks, as-of, lock status, freshness.
  - `ExecutionCandidate`: normalized fields required by shadow execution.
  - `DeploymentEligibility`: core/extended/watch-only/paper-trade eligibility.
  - `CandidateDiagnostics`: skipped/diagnostic rows for dashboard only.
- Keep `build_phase13_candidates()` as orchestration only.
- Add schema tests that assert each contract has stable required fields and no forbidden ownership fields.

### P1: Profile Configuration Is Scattered

Lester defaults live across:

- `lester_engine_profile.py`
- `ShadowLiveConfig`
- `PortfolioExecutionGate`
- `phase13_shadow_live_run()` parameters
- replay CLI flags
- runtime profile artifact

The current `lester_engine_profile_payload()` is useful, but it is a descriptive payload, not the authoritative manifest that every path consumes.

Recommendation:

- Promote Lester profile to an authoritative `LesterProfile` object or JSON manifest.
- Both live shadow and replay should load the same profile manifest.
- Include config hash in reports/replay outputs.
- Fail replay/live comparison if profile hashes differ.

### P1: API Main Is Too Large and Too Stateful

`src/mypeice/api/main.py` is 5,660 lines and owns service construction, dashboard routing, broker status, shadow-live report/audit assembly, scorecard building, and many helper readers.

This is now an architecture bottleneck. It makes dashboard behavior harder to review and increases the chance that “just add one summary card” turns into hidden business logic.

Recommendation:

- Move Lester report/audit assembly into `mypeice.agents.investment.shadow_live.api_payloads`.
- Move artifact readers into `shadow_live/artifact_registry.py`.
- Keep FastAPI route functions thin: validate inputs, call service, return payload.

### P1: Audit Artifacts Need Stronger Shape Versioning

QuantStats and candidate forward attribution are good additions, but they are currently read as “whatever dict is present at this path.” The candidate forward attribution reader only validates that JSON is a dict.

Recommendation:

- Require `source_contract` / `artifact_contract` on every audit artifact.
- Validate required keys on read.
- Return `available=false` when a known artifact is stale relative to the current run manifest.
- Include `limitations` in the dashboard, but do not let limitations substitute for schema checks.

### P2: Replay-Only vs Shadow-Live Boundaries Are Mostly Clear But Not Enforced By Type

Winner-floor, candidate forward attribution, ORB/VWAP challenger, and setup maturity are correctly treated as observation/replay-only in current docs and payloads. But this is enforced by conventions and labels, not by hard typed boundaries.

Recommendation:

- Define `ObservationOnlyArtifact` and `ExecutionAffectingRule` contracts.
- Require a promotion checklist before any observation-only artifact can feed an execution gate.
- Dashboard should label “audit-only,” “observation-only,” “paper-affecting,” and “execution-affecting” from the contract, not hand-authored text.

### P2: Generated Artifacts Are Leaking Into Git State

The current worktree includes many modified generated dashboard JSON files and runtime files. Some runtime outputs are expected to be untracked/dirty during work, but the boundary is not clean enough.

This is not a trading logic bug, but it makes architecture review and releases harder because source changes and generated evidence are mixed.

Recommendation:

- Re-audit `.gitignore` against runtime and generated dashboard artifacts.
- Preserve canonical evidence intentionally, but move volatile outputs out of tracked paths or into a clearly named evidence snapshot directory.
- Add a script: `scripts/check_artifact_hygiene.py` that reports tracked generated files modified by a normal dashboard/shadow run.

### P2: Dashboard Is Doing Presentation Over a Semantically Dense Payload

`dashboard.js` is not huge compared with the backend, but it is receiving very dense, mixed-purpose payloads. The frontend has to interpret QuantStats, audit, trade summaries, candidate attribution, stale states, and broker UX.

Recommendation:

- Backend should provide display-ready sections with stable names and status levels.
- Frontend should render sections, not infer business meaning.
- Use one status vocabulary: `current`, `stale`, `missing`, `mixed_age`, `observation_only`, `paper_only`, `blocked`.

## Recommended Refactor Roadmap

### Step 1: Lester Run Manifest and Calendar-Aware Freshness Gate

Highest leverage. No trading behavior change.

Deliverables:

- `LesterRunManifest`
- writer in `run_phase13_snapshot()`
- reader in report/audit routes
- top-level `data_consistency`
- tests for holiday/weekend no-session carry-forward and open-session stale selector/report/artifact states

### Step 2: Artifact Registry

Move hardcoded artifact path logic out of `api/main.py`.

Deliverables:

- `shadow_live/artifact_registry.py`
- `ArtifactDescriptor`
- contract validation for QuantStats, candidate attribution, winner-floor, selector artifact, quote cache
- stale/missing/invalid statuses

### Step 3: Candidate Builder Split

Do after the manifest is in place, because candidate refactor is higher risk.

Deliverables:

- `selector_snapshot.py`
- `execution_candidate.py`
- `deployment_eligibility.py`
- `candidate_diagnostics.py`
- contract tests around stale selector rows, extended watch-only rows, dynamic bridge rows, and initial probe mapping

### Step 4: Lester Profile Manifest

Make replay/live parity stronger.

Deliverables:

- one profile object consumed by live and replay
- `profile_hash` in replay outputs and shadow reports
- test that default live profile equals replay default unless explicitly overridden

### Step 5: API Route Thinning

Do this last, after contracts exist.

Deliverables:

- `LesterReportService`
- `LesterAuditService`
- route tests assert unchanged public payload shape

## Non-Recommendations

Do not rewrite the whole system around a new framework. The current architecture is messy because it has accumulated validated layers, not because the fundamental design is wrong.

Do not promote observation-only layers into gates as part of cleanup. Architecture cleanup should reduce ambiguity first; behavior promotion still needs same-pipeline replay evidence.

Do not make dashboard compute heavy attribution live. Keep attribution as fixed artifacts, but add contract validation and freshness metadata.

## Current Verification Status

Focused test suite passed:

```text
110 passed in 6.18s
```

First test run with `PYTHONPATH=src` failed because `scripts` was not importable. The correct repo invocation for these tests is:

```bash
PYTHONPATH=src:. .venv/bin/pytest -q ...
```

## Bottom Line

MYPEICE is architecturally viable as a shadow-first investment research and paper-execution system. The broker safety layer is better than the evidence/UI consistency layer.

The smartest next move is not more alpha logic. It is a Lester run manifest plus artifact registry, with trading-calendar-aware freshness, so every dashboard/audit claim can be traced to a specific run, profile, input set, freshness state, and contract version.
