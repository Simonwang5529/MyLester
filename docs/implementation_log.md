# Investment Agent Implementation Log

## 2026-06-08

### Step 59: Phase 4.5 Finalization Packaging

#### Scope check
- **Yes, this change set is in Phase 4.5 scope**: it archives research conclusions and baseline snapshot artifacts for system consolidation handoff and dashboard verification.

#### File-level purpose (Phase 4.5)
- `docs/research/conclusions/2026-06-factor-activation.md`:
  - Records factor activation results (6 factors validated active after code-path repair), evidence source, and decision outcome.
- `docs/research/conclusions/2026-06-alpha-validation.md`:
  - Captures current composite null-shuffle outcomes and supports the regression conclusion that the current composite is still weak under gate criteria.
- `docs/research/conclusions/2026-06-minimal-composite.md`:
  - Captures minimal composite performance, short/medium strengths, long-window weakness, and experiment-only designation rationale.
- `docs/research/conclusions/2026-06-regime-failure-audit.md`:
  - Documents bucket-by-bucket regime outcomes, root-cause findings, and why universe/theme decay is the primary bottleneck.
- `docs/architecture/known_findings.md`:
  - Condenses invariant production-state findings and the explicit next-step priority for Phase 5 universe rebuild.
- `research_snapshot_2026_06.json`:
  - Adds full-phase snapshot baseline with `report_provenance` (commit/hash, data window, report sources) for Phase 5 handoff and reproducibility.

#### Acceptance artifacts produced
- `research_snapshot_2026_06.json` now includes `report_provenance` with `commit_hash`, `data_window`, `generated_at`, and source map.
- Dashboard readout now has system research panels wired to `/research/dashboard-report` for factor/alpha/composite/regime/universe evidence.

## 2026-06-06

### Step 58: Backtest Risk-Off Overlay Calibration and Status Triage

#### Goal

Continue the production replay optimization workflow for risk governance and return-to-drawdown tradeoff, with focus on the 9M/12M windows and no-leakage backtest windows.

#### Status (as shared)

- World Model ✅
- Rotation ✅
- Opportunity Ranking ✅
- Risk-Off Overlay ✅
- Shakeout Guard 🟡
- Portfolio Construction 🟡
- Failure Memory ❌

#### What was done

- Fixed `run_replay` parameter plumbing so `risk_off_allow_weak_multiplier` is carried into portfolio execution:
  - `scripts/run_production_workflow_replay.py`
  - `_apply_portfolio_replay_day(...)` now receives and forwards `risk_off_allow_weak_multiplier`.
- Stabilized `run_production_workflow_replay.py` risk-off gate execution branch:
  - `_risk_off_entry_gate(...)` now cleanly supports three outcomes in Risk-Off regime:
    - `risk_off_entry_downsize`
    - `risk_off_entry_allow_weak`
    - `risk_off_survivor`
- Completed parameterized tests around new gate behavior:
  - `tests/test_production_workflow_replay_policy.py`
  - Added/updated tests for:
    - weak-threshold behavior
    - composite quality scoring
    - configurable `allow_weak_multiplier`
    - configurable downsize multiplier
- Added/updated overlay scan tool:
  - `scripts/grid_scan_risk_off.py`
  - Supports 3D scan over `downsize × weak_threshold × allow_weak`
  - Added default windows for `1M/3M/6M/9M/12M`
  - CSV / JSON output records `risk_off_allow_weak_multiplier` and all overlay audit metrics.

#### Observed outcomes

- 9M/12M windows still outperform short windows on the no-leakage sweep.
- 12M remains the practical production anchor (highest stable return with acceptable max drawdown under many parameter points).
- `risk-off` hard-blocking is effectively reduced; the main remaining risk remains:
  - Shakeout/entry sequencing quality needs tightening.
  - Portfolio construction sizing interactions remain partially uncalibrated.
  - Failure-memory hooks remain to be integrated into the same calibration sweep.

#### Command verification

- `pytest -q tests/test_production_workflow_replay_policy.py` (passes: 29 tests)
- `scripts/grid_scan_risk_off.py` runs with 3D search; outputs written to `/tmp/*.json` and `/tmp/*.csv` artifacts for 1M/3M/6M/9M/12M scans.

#### Next step

- Next work should focus on Portfolio Construction + Failure Memory calibration, because those are the two yellow/red blockers after overlay controls are stabilized.

## 2026-06-02

### Step 41: Alpha Discovery Agent (6-layer Theme-First Scanner)

#### Goal

Add a new "Alpha Discovery" dashboard section that answers one question:

> Where are new market themes forming over the next 6–24 months?

Not "what's hot today" — which *early-stage narratives* are accelerating before the crowd arrives. Themes first, then stocks.

#### Design Decisions

- **All 6 layers** implemented in one session (user asleep, granted full autonomy)
- **Data sources**: only free/available — Google News RSS (15 themes), yfinance for fundamentals
- **Score weights** deliberately constrain LLM news bias: 20% velocity · 25% revenue · 25% institutional · 20% price · 10% LLM
- **Velocity tracking**: SQLite snapshots — first run uses normalised absolute count, subsequent runs compute growth rate vs prior snapshot

#### Layer Summary

| Layer | Name | Implementation |
|-------|------|---------------|
| 1 | Theme Discovery | 15 fixed themes × 2 Google News RSS queries each |
| 2 | Narrative Velocity | SQLite snapshots; `(current/prev) - 1` growth rate |
| 3 | Supply Chain | LLM maps top 5 themes → beneficiary tickers; 7-theme hardcoded fallback |
| 4 | Institutional Detection | yfinance `heldPercentInstitutions`, analyst opinions, 52-week price range |
| 5 | Explosive Potential Score | Weighted composite 0-100 per candidate |
| 6 | Pre-Explosion Filter | mkt cap < $20B · rev > 30% · velocity > 2× · inst > 15% · price > 40% of 52w range |

#### New Files

- `src/mypeice/agents/investment/alpha_discovery.py` — full service (~860 lines)
- `tests/test_alpha_discovery.py` — 15 tests covering all layers
- `docs/superpowers/specs/2026-06-02-alpha-discovery-design.md` — design spec

#### Changed Files

- `src/mypeice/api/main.py` — import `AlphaDiscoveryService`, instantiate, add 2 routes
- `src/mypeice/web/index.html` — new `alpha-discovery-section` below validation
- `src/mypeice/web/static/dashboard.js` — `runAlphaDiscovery()`, `loadAlphaDiscovery()`, `renderAlphaDiscovery()`, `renderCandidateTable()`
- `src/mypeice/web/static/dashboard.css` — `.alpha-summary`, `.sub-head`, `.ticker-chip`

#### API

- `POST /investment/alpha-discovery/run` — full analysis (~30-60s), returns and caches AlphaReport
- `GET /investment/alpha-discovery/latest` — returns cached report (404 if no run yet)

#### Dashboard UI

- Section header with "Run Analysis" button + last-run timestamp
- Description line with score weights
- **Top Emerging Themes** table: theme name, velocity bar (colour-coded), 30d headline count, supply chain leader chips, sample headline
- **Pre-Explosion Candidates** table: ticker, themes, market cap, rev growth, institutional %, 1M momentum, composite score, rationale
- **All Scored Candidates** table: same columns, top 20

#### Verification

- `pytest`: 291 passed (276 pre-existing + 15 new)
- `ruff check`: 3 pre-existing errors in `main.py` only; `alpha_discovery.py` clean
- `mypy`: 1 pre-existing `thinking.py` double-source error; `alpha_discovery.py` clean
- `node --check dashboard.js`: passed

Status: **completed** — committed as `3c4c549`

---

## 2026-05-31

### Step 33: Simplified Weekly Plan Dashboard

#### Goal
Replace the crowded dashboard with one decision surface:

```text
What should I do this week after Schwab sync?
```

The user explicitly asked to remove nonessential dashboard sections and keep only:
- weekly plan
- Schwab connection/sync controls
- budget override
- operation suggestions
- current holdings

#### Implemented Backend
- Added `src/mypeice/agents/investment/weekly_plan.py`.
- Added `POST /investment/weekly-plan`.
- The weekly plan combines:
  - broker status and synced Schwab/mock cash
  - optional manual budget override
  - portfolio summary
  - dynamic-core target allocation
  - QQQ regime filter
  - core buy plan
  - small-cap alpha-lab candidates
  - risk flags
  - read-only broker guardrails

#### Weekly Plan Logic
- If `budget` is omitted, plan uses synced broker cash.
- If `sync_broker=true`, the endpoint syncs broker data first.
- If `reconcile_broker=true`, synced broker positions become local portfolio source of truth.
- Broker integration remains read-only; no trade execution is exposed.
- Core allocation uses dynamic-core targets when available.
- Alpha Lab is restricted to `GEM_WATCHLIST`, so large-cap/core candidates do not pollute small-cap discovery.
- Regime filter:
  - QQQ above 50-day average: alpha lab allowed.
  - QQQ below 50-day average: alpha lab cut in half.
  - QQQ below 200-day average: pause new alpha-lab buys.

#### Implemented Dashboard
- Replaced the previous multi-tool dashboard with a single weekly planning screen.
- Removed visible:
  - add-position form
  - quote panel
  - generic report buttons
  - hidden-gem standalone button
  - signal-lab standalone button
  - broad agent output panel
- Kept:
  - manual budget input
  - Schwab sync checkbox
  - broker reconciliation checkbox
  - Schwab status card
  - default weekly action
  - action list
  - core buy plan
  - alpha-lab watchlist
  - current positions
  - raw JSON details for debugging

#### Browser Verification
Verified locally at:

```text
http://127.0.0.1:8001
```

Observed weekly plan output:
- Schwab/mock connected in read-only mode.
- Broker cash: `$1,250.32`.
- Current portfolio value: `$39,251.64`.
- Regime: `risk_on`.
- Default action: `deploy_core_cash`.
- Core plan suggested dynamic-core buys.
- Alpha Lab candidates were restricted to small-cap/gem watchlist names (`ALAB`, `CRDO`, `RKLB`) after the cleanup.

#### Tests Added
- Added `tests/test_weekly_plan.py`.
- Covers broker-cash weekly plan generation.
- Covers manual budget overriding broker cash.

#### Verification
- `.venv/bin/python -m pytest -q`: 163 passed.
- `.venv/bin/ruff check .`: passed.
- `.venv/bin/mypy src/mypeice/agents/investment src/mypeice/api src/mypeice/agents/data`: passed.
- `node --check src/mypeice/web/static/dashboard.js`: passed.
- Browser smoke test: simplified dashboard loaded and generated a weekly plan.

Status: completed.

### Step 34: Floating Core and Floating Alpha-Lab Candidate Pools

#### Goal
Fix the design flaw that core holdings and small-cap candidates were still anchored to fixed lists. The correct design is:

```text
dynamic market universe
  → quality-gated core candidate pool
  → separate alpha-lab candidate pool
  → weekly plan
```

Fixed lists are now fallback floors, not the full search space.

#### Implemented
- `WeeklyPlanService` now accepts `MarketDiscoveryService`.
- `POST /investment/weekly-plan` now builds a dynamic universe before selecting core/gem candidates.
- Dynamic universe is sourced from the existing discovery layer:
  - yfinance screeners
  - Yahoo trending RSS
  - Google News theme RSS
  - seed list fallback
- Core candidate pool now floats from the dynamic universe.
- Core pool applies quality gates:
  - valid-looking ticker
  - not QQQ/SPY/SOXX/ARKK
  - not known alpha-lab/gem watchlist name
  - average price above `$5`
  - 20-day average dollar volume above `$1B`
  - market cap above `$50B`
- `DynamicCoreSelector` now ignores `data_quality != "ok"` rows before choosing top core names.
- Alpha Lab candidate pool now floats from the same dynamic universe but excludes:
  - owned positions
  - selected core names
  - core candidate pool names
  - QQQ/SPY/SOXX/ARKK
- `GEM_WATCHLIST` is still included as a fallback floor, not as the entire search set.

#### Why This Matters
This prevents two opposite mistakes:

1. Missing new leaders because they are not in a hardcoded list.
2. Letting noisy RSS tokens or speculative small caps become "core" holdings.

#### Smoke Result
Live weekly-plan smoke with free sources returned:

```text
dynamic_universe_n = 80
core_selected = QQQ, MU, AMD, CRWD, ORCL
gem_candidates = APPS, KEEL, TSEM
```

This proves both pools are now floating. It also shows the next improvement needed: ticker extraction from free news still produces noisy symbols, so the discovery layer should add stronger validation/caching.

#### Tests Updated
- `tests/test_weekly_plan.py` now verifies a newly discovered ticker enters the alpha-lab universe.
- It also verifies owned/core/QQQ symbols are excluded from alpha-lab candidates.
- Unit tests avoid live yfinance calls.

#### Verification
- `.venv/bin/python -m pytest -q`: 163 passed.
- `.venv/bin/ruff check .`: passed.
- `.venv/bin/mypy src/mypeice/agents/investment src/mypeice/api src/mypeice/agents/data`: passed.
- `node --check src/mypeice/web/static/dashboard.js`: passed.

Status: completed.

### Step 32: Real YFinance Alpha Test Harness

#### Goal
Replace the earlier synthetic/approximate alpha experiment with a repeatable local test that uses real yfinance historical prices. The purpose is to answer:

```
Did price-only small-cap momentum signals produce real forward alpha vs QQQ,
and where did the method fail out-of-sample?
```

#### Implemented
- Added `src/mypeice/agents/investment/real_alpha_test.py`.
- Added `scripts/run_real_alpha_test.py`.
- Added `tests/test_real_alpha_test.py`.
- The test harness generates signals from historical price/volume data only:
  - `1_month_breakout`
  - `3_month_breakout`
  - `momentum_breakdown`
- The harness computes 1D / 5D / 20D / 60D forward returns and benchmark-adjusted alpha versus QQQ.
- Bearish breakdown alpha is direction-adjusted:
  - bullish signal alpha = ticker return - QQQ return
  - bearish signal alpha = QQQ return - ticker return
- The forward price window is capped at today's date so the script never requests future market data.
- Full JSON output is supported through `--json-out`.

#### Local Test Command

```bash
.venv/bin/python scripts/run_real_alpha_test.py \
  --start-date 2023-01-01 \
  --end-date 2026-05-31 \
  --frequency weekly \
  --json-out .local/real_alpha_report_2023_2026.json
```

#### Real Test Result

Period:

```text
2023-01-01 → 2026-05-31
frequency = weekly
benchmark = QQQ
universe = 24 tickers
rows = 1273
```

Signal ranking:

| Signal | n | Mean 20D alpha | p-value | 95% CI | Win rate |
|---|---:|---:|---:|---:|---:|
| 1-month breakout | 580 | +8.04% | 0.0000 | [+5.29%, +10.79%] | 61.21% |
| 3-month breakout | 532 | +6.32% | 0.0000 | [+3.61%, +9.03%] | 58.65% |
| Momentum breakdown | 161 | -6.05% | 0.0006 | [-9.52%, -2.58%] | 42.24% |

Walk-forward windows:

| Window | Train alpha | OOS alpha | Read |
|---|---:|---:|---|
| 2024-Q1 | +1.70% | +10.11% | strong |
| 2024-Q2 | +3.58% | +4.36% | positive |
| 2024-Q3 | +3.66% | +10.41% | strong |
| 2024-Q4 | +4.51% | +27.11% | exceptional speculative-growth regime |
| 2025-Q1 | +8.65% | -5.51% | failed |
| 2025-Q2 | +7.26% | +7.29% | recovered |
| 2025-Q3 | +7.26% | +2.12% | weak positive |
| 2025-Q4 | +6.52% | -3.05% | failed |

Alpha-lab simulation:

```text
start = $5,000
end = $12,273.02
return = +145.46%
trades = 171
win_rate = 62.0%
max_drawdown = 16.6%
```

#### Interpretation
The real-price result supports that breakout momentum contains useful alpha in this watchlist, but it is not stable every quarter. The two failed out-of-sample windows, 2025-Q1 and 2025-Q4, matter more than the headline return.

The practical conclusion:
- Use `1_month_breakout` and `3_month_breakout` as positive candidate filters.
- Do not use `momentum_breakdown` as a short/entry signal.
- Treat the alpha-lab simulation as an upper-bound research result until stop-loss, transaction costs, slippage, and live signal logging are integrated into the same harness.
- Keep the small-cap allocation capped and reviewed monthly.

#### Data Leakage Checks
- Signal features use closes and volume at or before `event_date`.
- Forward returns are calculated only after the signal row is created.
- Walk-forward windows train on earlier dates and evaluate later quarter windows.
- Current news, analyst targets, and future fundamentals are not used in this price-only test.

#### Additional Fixes
- Made `DailyBriefService` compatible with injected collectors that do not expose `core_tickers` or `coverage_report`.
- Cleaned ruff issues in newly added alpha/dynamic-core code without changing trading logic.

#### Verification
- `.venv/bin/python -m pytest -q`: 130 passed.
- `.venv/bin/ruff check .`: passed.
- `.venv/bin/mypy src/mypeice/agents/investment src/mypeice/api src/mypeice/agents/data`: passed.

Status: completed.

### Step 31: News Coverage Upgrade Proposal — Ticker + Theme Intelligence

#### Goal
Expand the agent's information-gathering layer beyond core portfolio tickers. The system should scan both:
1. Direct ticker news for owned positions and gem watchlist names.
2. Theme-level news that can affect multiple tickers before a specific ticker is mentioned.

Current limitation: the event engine mainly watches QQQ, NVDA, MSFT, GOOGL plus a small set of broad sector queries. That is not enough for small-cap discovery, because early signals often appear first as theme/newsflow rather than direct ticker headlines.

#### Proposed News Architecture

```
Core Holdings News
Gem Watchlist News
Theme News
Macro / Policy News
Regulatory / Filing News
Market Microstructure Signals
        ↓
EventClassifier
        ↓
ImpactEngine
        ↓
VerificationService
        ↓
Daily Brief + Gem Candidate Alerts + Backtest Signal Store
```

#### Ticker Groups

**Core holdings**
- QQQ
- NVDA
- MSFT
- GOOGL

**Gem watchlist**
- VRT
- RKLB
- IONQ
- ASTS
- APP
- RBRK
- CRDO
- ALAB
- RGTI
- QBTS
- OKLO
- HIMS

This list should remain configurable, not hardcoded permanently.

#### Theme Groups To Search

**AI infrastructure**
- Queries:
  - `AI data center power demand`
  - `AI infrastructure stocks`
  - `GPU supply chain`
  - `Blackwell demand`
  - `AI server cooling`
- Likely tickers:
  - NVDA, AVGO, VRT, SMCI, CLS, ALAB, CRDO

**Semiconductors**
- Queries:
  - `semiconductor stocks`
  - `chip stocks earnings`
  - `TSMC capacity`
  - `AI chip export controls`
  - `semiconductor equipment demand`
- Likely tickers:
  - NVDA, AMD, AVGO, CRDO, ALAB, SOXX

**Defense / military / aerospace**
- Queries:
  - `defense tech stocks`
  - `Pentagon space contract`
  - `satellite defense contract`
  - `missile defense space systems`
  - `geopolitical tensions defense spending`
- Likely tickers:
  - RKLB, ASTS, LMT, RTX, NOC, PLTR

**Space / satellite**
- Queries:
  - `satellite launch contract`
  - `space stocks`
  - `direct to device satellite`
  - `rocket launch backlog`
  - `NASA commercial contract`
- Likely tickers:
  - RKLB, ASTS, LUNR, PL, SPCE

**Quantum computing**
- Queries:
  - `quantum computing stocks`
  - `quantum chip breakthrough`
  - `government quantum funding`
  - `quantum computing contract`
- Likely tickers:
  - IONQ, RGTI, QBTS, QUBT

**Energy / nuclear / grid**
- Queries:
  - `AI power demand nuclear`
  - `small modular reactor stocks`
  - `data center electricity demand`
  - `grid infrastructure stocks`
  - `nuclear energy policy`
- Likely tickers:
  - OKLO, SMR, VRT, CEG, NEE, ETN

**Cloud / enterprise software**
- Queries:
  - `cloud revenue growth`
  - `Azure growth`
  - `Google Cloud growth`
  - `enterprise AI software`
  - `AI software monetization`
- Likely tickers:
  - MSFT, GOOGL, AMZN, SNOW, NOW, CRM, PLTR

**Consumer health / biotech / med-tech**
- Queries:
  - `digital health stocks`
  - `GLP-1 competition digital health`
  - `FDA approval small cap biotech`
  - `medtech growth stocks`
- Likely tickers:
  - HIMS, TEM, TMDX, CELH

**Fintech / emerging markets**
- Queries:
  - `fintech growth stocks`
  - `Brazil fintech earnings`
  - `Latin America digital bank`
  - `consumer credit fintech`
- Likely tickers:
  - NU, SOFI, AFRM, HOOD

**Cybersecurity**
- Queries:
  - `cybersecurity stocks`
  - `enterprise security breach`
  - `cloud security spending`
  - `zero trust security`
- Likely tickers:
  - CRWD, PANW, ZS, NET, S

**Macro risk**
- Queries:
  - `Federal Reserve rate cut`
  - `CPI inflation report`
  - `PPI inflation`
  - `10 year Treasury yield`
  - `nonfarm payrolls`
- Likely impact:
  - QQQ, MSFT, GOOGL, NVDA, high-duration growth stocks

**China / export control / geopolitics**
- Queries:
  - `China AI chip export controls`
  - `Taiwan semiconductor risk`
  - `US China technology restrictions`
  - `NVIDIA China export ban`
- Likely tickers:
  - NVDA, AMD, AVGO, QQQ, semiconductor names

#### Source Layers

**Free sources already available**
- Google News RSS
- Yahoo Finance RSS
- yfinance price, calendar, analyst target fields

**Next free/official sources to add**
- SEC EDGAR company filings
- SEC Form 4 insider trades
- Federal Reserve official releases
- BLS CPI/jobs releases
- FINRA short sale / short volume data
- Company investor relations RSS or press release pages where available

**Optional paid/API sources later**
- Brave Search API
- SerpAPI
- Benzinga / Finnhub / Polygon / Alpha Vantage
- Nasdaq Data Link
- Tiingo

#### Required Output Changes

Daily brief should show separate sections:

1. **Portfolio Impact**
   - Events directly affecting QQQ/NVDA/MSFT/GOOGL.

2. **Gem Watchlist Signals**
   - Events affecting VRT/RKLB/IONQ/ASTS/APP/RBRK/CRDO/ALAB/RGTI/QBTS/OKLO/HIMS.

3. **Theme Heatmap**
   - AI infrastructure
   - Semiconductors
   - Defense/aerospace
   - Space/satellite
   - Quantum
   - Energy/grid/nuclear
   - Cloud/software
   - Macro risk

4. **Verification Gaps**
   - Tickers/themes with only one source.
   - Tickers/themes with stale or low-quality sources.
   - Conflicting evidence.
   - Source failures.

#### Coverage Report

Every daily scan should produce a coverage object:

```json
{
  "scan_date": "YYYY-MM-DD",
  "tickers_scanned": ["QQQ", "NVDA", "MSFT", "GOOGL", "RKLB", "VRT"],
  "themes_scanned": ["ai_infrastructure", "semiconductor", "defense_aerospace"],
  "events_found": 42,
  "events_after_dedupe": 25,
  "source_failures": [],
  "zero_result_tickers": ["RBRK"],
  "low_confidence_themes": ["quantum"],
  "notes": ["Google News RSS returned limited results for some small-cap tickers."]
}
```

This matters because the agent must distinguish:
- "No important news exists."
- "The agent failed to find news."
- "News exists but is unverified."

#### Implementation Order

1. Add `watchlist.py`
   - `CORE_HOLDINGS`
   - `GEM_WATCHLIST`
   - `THEME_QUERIES`
   - `THEME_TICKER_MAP`

2. Upgrade `EventCollector`
   - Scan core holdings.
   - Scan gem watchlist.
   - Scan theme queries.
   - Return both `events` and `coverage_report`.

3. Upgrade `EventClassifier`
   - Add affected tickers from `THEME_TICKER_MAP`.
   - Expand categories for defense/aerospace, space/satellite, quantum, energy/grid, cybersecurity.

4. Upgrade `DailyBriefService`
   - Separate portfolio events and gem-watchlist events.
   - Include theme heatmap.
   - Save coverage report to DB.

5. Upgrade `VerificationService`
   - Require stronger verification before a theme-level event can influence a buy recommendation.
   - Let weak theme signals create alerts/watchlist notes, not buy actions.

6. Add tests
   - Theme query config exists.
   - Collector includes gem tickers.
   - Coverage report identifies zero-result tickers.
   - Classifier maps defense/space/quantum themes to relevant tickers.
   - Daily brief separates core portfolio vs gem watchlist.

#### Decision
This should be the next major information-layer build. It improves the agent's "eyes" before adding more trading logic. It does not guarantee better returns, but it reduces the chance that the agent misses early cross-sector events that matter to small-cap candidates.

Status: proposal written; implementation pending.

---

### Step 30: Gem Candidates Live Integration

#### Goal
Connect the backtest signal to the live system so Simon receives monthly gem picks automatically, without running a manual script.

#### Changes

**`gem_backtest.py` — `GemBacktestService.get_current_candidates()`**
New method. Scores the universe as-of today using the same price/volume momentum signal validated in the backtest. No simulation, no forward returns — just the scoring step. Returns top-N candidates with scores and feature breakdown. Strips `volatility_63d` from public output (internal scoring field). Supports `excluded_tickers` so owned positions are automatically filtered out.

**`scheduler.py`**
Market-close tasks now run gem scoring on the 1st of each month (cost control — avoids ~30 yfinance calls every weekday). Results passed to email digest.

**`email_digest.py`**
`send_daily_digest()` accepts new `gem_candidates` parameter. Added `_build_gem_section()`: renders a "This Month's Gem Candidates" table (Ticker / Score / 63d Momentum / 63d Volatility / 63d MaxDD) with colour-coded scores. Section only appears on 1st-of-month emails when candidates are present.

**`main.py` — `GET /investment/gems/candidates`**
New endpoint. Returns current top momentum candidates without running a full backtest. Query params: `top_n`, `lookback_days`, `exclude_owned`. Useful for quick manual checks and the dashboard "Find Gems" button.

#### Tests Added (5 new → 27 total in test_gem_backtest.py)
`test_get_current_candidates_returns_scored_list`, `test_get_current_candidates_excludes_owned`, `test_gem_candidates_api_endpoint`, `test_email_digest_gem_section_renders`, `test_email_digest_gem_section_empty_when_no_candidates`

#### Verification
- `pytest tests/`: **83 passed** (was 77)

Status: completed.

---

### Step 29: Risk-Control Backtest Review and Fixes

#### Context
Simon added the Step 28 risk-control implementation for `GemBacktestService`, including stop-loss, inverse-volatility sizing, position caps, transaction/slippage assumptions, risk metrics, and scenario comparison. This step reviews that work, fixes correctness issues, and runs live scenario checks.

#### Review Findings
- The Step 28 implementation was directionally correct and substantially complete.
- Full test suite initially passed, but quality gates still found issues:
  - Ruff: missing `strict=` in a `zip()`.
  - Ruff: local imports in tests needed sorting.
  - Mypy: `run_scenarios()` used broad `**shared, **params` dict expansion that mypy could not type safely.
- A more important logic issue existed in `max_position_weight`:
  - If a user set a low cap such as `0.10`, `_compute_weights()` could cap the weights but `_run_period()` then renormalized remaining picks back to 100%.
  - That silently broke the meaning of “single stock max 10%”.

#### Fixes Made
- Added `strict=True` to candidate/weight zip.
- Rewrote `run_scenarios()` to pass arguments explicitly instead of broad dict expansion.
- Cleaned test imports.
- Changed capped weighting so if `cap * selected_positions < 1`, the remainder stays as cash instead of being forced back into stocks.
- Removed the post-pick weight renormalization that violated position caps.
- Added `cash_weight` and `turnover_pct` to each period.
- Changed `total_cost_paid` to estimated dollar cost based on starting capital and cost drag, rather than a raw fraction.
- Changed stop-loss trigger to use intraperiod `low` when available, falling back to `close` when only close data exists.
- Added `test_low_position_cap_leaves_remainder_in_cash`.
- Tightened `test_max_consecutive_picks_excludes_repeated_ticker` so max run must be `<= max_consecutive_picks`, not `<= max_consecutive_picks + 1`.

#### Live Scenario Check: 14-Ticker Universe
Universe: `NVDA, MSFT, GOOGL, RKLB, IONQ, ASTS, CRDO, HIMS, NU, APP, RBRK, OKLO, VRT, ALAB`.

2023-06-01 to 2024-06-01:
- Baseline: `+60.12%`, max drawdown `-23.39%`.
- Stop-loss 15%: `+53.93%`, max drawdown `-14.93%`, stops fired `10`.
- Vol-sizing: `+80.04%`, max drawdown `-17.92%`.
- Full controls: `+65.09%`, max drawdown `-9.84%`, stops fired `9`, estimated costs `$291.50`.

2024-06-01 to 2025-06-01:
- Baseline: `+202.88%`, max drawdown `-42.92%`.
- Stop-loss 15%: `+28.97%`, max drawdown `-46.11%`, stops fired `23`.
- Vol-sizing: `+172.82%`, max drawdown `-40.10%`.
- Full controls: `+52.33%`, max drawdown `-42.44%`, stops fired `21`, estimated costs `$333.54`.

#### Interpretation
Risk controls are now technically wired, but the scenario results show why fixed stop-loss should not be blindly deployed. A 15% stop helped 2023-2024 drawdown, but badly reduced 2024-2025 returns by stopping out volatile winners before recovery. Inverse-volatility sizing looked more robust across both windows than fixed stop-loss alone.

The next research step should be parameter sweep / robustness testing:
- Stop-loss grid: none, 10%, 15%, 20%, 25%, trailing.
- Position cap grid: 10%, 15%, 20%, 33%, 50%.
- Sizing: equal vs inverse-volatility.
- Objective: maximize risk-adjusted return across both periods, not single-period return.

#### Verification
- `pytest`: 78 passed.
- `pytest tests/test_gem_backtest.py`: 19 passed.
- `ruff check .`: passed.
- `mypy src/mypeice/agents/investment src/mypeice/api src/mypeice/agents/data`: passed.
- API smoke `POST /investment/gems/backtest/scenarios`: returned all four scenarios successfully.

Status: completed. Next recommended build: parameter sweep / robustness optimizer.

---

### Step 27: Strategy Review After Two Hidden-Gem Backtests

#### Context
Simon requested a broader review after the 2023-2024 and 2024-2025 hidden-gem walk-forward tests. The key question is not whether the backtest can produce high returns, but whether the signal is robust enough to justify the next engineering step.

#### Evidence Reviewed
- Local implementation log and current `GemBacktestService`.
- Current test coverage in `tests/test_gem_backtest.py`.
- `OptimizationService` inverse-volatility implementation.
- `SignalBacktestService` event-alpha validation.
- External literature on cross-sectional momentum, time-series momentum, volatility-managed portfolios, stop-loss rules, momentum crashes, look-ahead bias, and survivorship bias.

#### Current Findings
- The price/volume signal has encouraging evidence:
  - 2023-2024: `+60.13%` vs QQQ `+28.89%`.
  - 2024-2025 compact 14-name universe: `+202.91%` vs QQQ `+15.26%`.
  - Beat-Q rate stayed near `58-61%` across both windows.
- The current test does not show direct future-return leakage inside the scoring loop:
  - Each decision date uses prior price/volume data only.
  - Current news and current analyst targets are excluded from historical scoring.
- The biggest remaining methodological weakness is universe bias:
  - The tested universe is still known today.
  - This creates hindsight/survivorship bias even if the price features themselves are walk-forward.
- The biggest practical risk is left-tail exposure:
  - Equal-weight top-3 sizing gave high-volatility names the same capital as steadier names.
  - ASTS `-50.3%` in one 2023 period created a portfolio-level `-16.47%` month.
- The current backtest has no execution realism:
  - No stop-loss.
  - No volatility-adjusted sizing.
  - No transaction costs/slippage.
  - No max consecutive selection cap.
  - No drawdown, Sharpe, Calmar, exposure, or turnover summary.

#### Decision
Next engineering step should be risk-modeling inside `GemBacktestService`, not more live-news features. The first build should add parameterized stop-loss, volatility-adjusted sizing, max single-name weight, transaction cost/slippage assumptions, and risk metrics. Only after that should the agent suggest live satellite allocations.

#### Proposed Next Build
1. Add `stop_loss_pct` and simulate intra-period low-price exits.
2. Add `position_sizing = equal | inverse_volatility` and cap weights.
3. Add `max_position_weight` and `max_consecutive_picks`.
4. Add `transaction_cost_bps` and `slippage_bps`.
5. Add risk metrics: max drawdown, worst period, volatility, Sharpe-like ratio, Calmar-like ratio, turnover.
6. Add scenario comparison endpoint/output so Simon can compare baseline vs stop-loss vs vol-sizing.

#### Verification
- `pytest`: 68 passed.
- `ruff check .`: passed.
- `mypy src/mypeice/agents/investment src/mypeice/api src/mypeice/agents/data`: passed.

Status: review completed; implementation not started in this step.

---

### Step 28: GemBacktest Risk Controls — Stop-Loss, Vol-Sizing, Position Caps, Costs, Scenarios

#### Motivation
Out-of-sample validation (Step 27 review, 2023-2024 backtest) confirmed the momentum signal has real evidence. But the December 2023 period exposed the core weakness: ASTS -50.3% in one window, equal-weighting, no stop-loss — one bad pick erased three months of gains. Per Lo/Remorov 2017, stop-loss thresholds should be parameterised rather than hard-coded to avoid over-optimising on historical data.

#### Changes to `gem_backtest.py`

New parameters on `run_walk_forward()` (all optional, backward-compatible defaults):

| Parameter | Default | Effect |
|-----------|---------|--------|
| `stop_loss_pct` | `None` | Exit if intra-period drawdown from entry exceeds this fraction. |
| `position_sizing` | `"equal"` | `"equal"` or `"inverse_volatility"`. Volatility already computed by `_score_as_of`. |
| `max_position_weight` | `1.0` | Hard cap per position with iterative redistribution. |
| `max_consecutive_picks` | `None` | Exclude a ticker after N consecutive selections. |
| `transaction_cost_bps` | `0.0` | One-way cost × 2 per round-trip. |
| `slippage_bps` | `0.0` | One-way slippage × 2 per round-trip. |

New risk metric fields in output: `max_drawdown_pct`, `worst_period_return_pct`, `annualized_volatility_pct`, `sharpe_ratio`, `calmar_ratio`, `total_turnover_pct`, `stops_fired`, `total_cost_paid`.

Picks now report both `return_pct` (gross) and `return_pct_net` (after costs).

#### New method: `run_scenarios()`
Four preset scenarios for side-by-side comparison:
- `baseline` — equal-weight, no stop, no costs
- `stop_loss_15` — 15% stop-loss only
- `vol_sizing` — inverse-volatility sizing + 50% position cap
- `full_controls` — stop 15% + vol-sizing + max_consecutive 4 + 10bps round-trip cost

New endpoint: `POST /investment/gems/backtest/scenarios`

#### Tests Added (9 new → 18 total in test_gem_backtest.py)
`test_risk_metrics_present`, `test_stop_loss_fires_on_declining_ticker`, `test_stop_loss_limits_worst_period`, `test_inverse_volatility_sizing_reduces_high_vol_weight`, `test_max_position_weight_cap_enforced`, `test_max_consecutive_picks_excludes_repeated_ticker`, `test_transaction_costs_reduce_net_return`, `test_run_scenarios_returns_four_scenarios`, `test_scenarios_api_endpoint`

#### Verification
- `pytest tests/`: **77 passed** (was 68)

Status: completed.

---

### Step 26: GemBacktestService Tests + Cleanup

#### Context
The user requested a walk-forward backtest on 1-year historical data to measure hidden-gem discovery hit rate and alpha. `GemBacktestService` was already fully implemented in `gem_backtest.py` (walk-forward, multi-period, momentum/volatility/drawdown scoring, capital simulation, benchmark comparison). A redundant `DiscoveryBacktestService` was created in parallel and removed.

#### Cleanup
- Removed stale `from mypeice.agents.investment.discovery_backtest import DiscoveryBacktestService` import from `main.py`.
- `discovery_backtest.py` cleared to a stub comment pointing at `gem_backtest.py`.

#### Tests Added (`tests/test_gem_backtest.py` — 9 new tests)
All tests use `_LinearPriceProvider`: a deterministic stub that generates linear price series with per-ticker slopes (NVDA=3.0, MSFT=0.5, QQQ=0.2). This makes forward returns predictable without network calls.

- `test_gem_backtest_returns_completed_status` — basic end-to-end run
- `test_gem_backtest_nvda_beats_flat_benchmark` — NVDA slope >> QQQ slope → positive alpha confirmed
- `test_gem_backtest_hit_rate_in_valid_range` — hit_rate and beat_benchmark_rate both in [0, 100]
- `test_gem_backtest_capital_compounds_correctly` — `final_value` is consistent with `total_return_pct` within $2 rounding
- `test_gem_backtest_rejects_invalid_params` — start > end and lookback < 30 both raise ValueError
- `test_gem_backtest_insufficient_data_status` — empty price provider returns `status: insufficient_data`
- `test_score_as_of_ranks_high_slope_ticker_above_low` — unit test for the core scoring function
- `test_gem_backtest_api_endpoint` — `POST /investment/gems/backtest` returns 200 with correct shape
- `test_gem_backtest_top_ticker_stats_present` — `top_ticker_stats` has required fields

#### Live Curl Test
Command:

```bash
curl -X POST http://127.0.0.1:8000/investment/gems/backtest \
  -H 'Content-Type: application/json' \
  -d '{"start_date": "2024-06-01", "end_date": "2025-06-01", "top_k": 3, "hold_days": 30}'
```

Returned:
- `status`: completed
- `periods_tested`: 12
- `universe_size`: 29
- `final_value`: `$118,613.52` from `$10,000`
- `total_return_pct`: `1086.14%`
- `QQQ benchmark_return_pct`: `15.26%`
- `alpha_vs_benchmark_pct`: `1070.87%`
- `hit_rate_pct`: `61.11%`
- `beat_benchmark_rate_pct`: `58.33%`
- strongest repeated historical picks: RGTI, RKLB, QBTS, APP, IONQ, ASTS

Objective caveat: this result is evidence that the scoring engine can find historical momentum clusters, not proof of a deployable strategy. It still uses the current seed universe, which creates survivorship/look-ahead universe bias; it also compounds capital aggressively into top names without transaction costs, bid/ask spread, slippage, liquidity caps, short-term tax effects, or gap/halt risk.

#### Out-of-Sample Validation: 2023-06-01 to 2024-06-01
Same 14-ticker universe and same parameters as Simon's compact 2024-2025 test:
- `top_k`: 3
- `hold_days`: 30
- `rebalance_days`: 30
- `lookback_days`: 126
- `budget`: `$10,000`
- `benchmark`: QQQ

Returned:
- `status`: completed
- `periods_tested`: 12
- `final_value`: `$16,013.03`
- `total_return_pct`: `60.13%`
- `QQQ benchmark_return_pct`: `28.89%`
- `alpha_vs_benchmark_pct`: `31.24%`
- `hit_rate_pct`: `66.67%`
- `beat_benchmark_rate_pct`: `61.11%`
- strongest contributors: VRT, NVDA, APP, CRDO
- major weak picks: ASTS, OKLO, RKLB, HIMS

Interpretation: the signal still had positive out-of-sample alpha in 2023-2024, but the magnitude was far smaller than 2024-2025. That supports the idea that the price/volume momentum score has useful signal, while also showing the 2024-2025 result was inflated by a very favorable speculative-growth regime.

#### Verification
- `pytest`: **68 passed** (was 59)
- `ruff check .`: passed
- `mypy src/mypeice/agents/investment src/mypeice/api src/mypeice/agents/data`: passed

Status: completed.

---

### Step 25: Real Schwab OAuth + Dashboard/Email/Scheduler Completion

#### Goal
Complete the missing bridge from the mock Schwab pipeline to a real read-only Schwab account connection, while keeping trading disabled.

#### Implemented
- Added `SchwabBrokerClient` in `src/mypeice/agents/investment/brokers/schwab.py`.
- Supports OAuth authorization URL creation, code exchange, local token storage, token refresh, account discovery, positions, balances, and recent transactions.
- Tokens are saved to `~/.mypeice/schwab_tokens.json` by default and chmodded to `0600` when possible.
- `main.py` now selects real Schwab only when `SCHWAB_USE_REAL=1`; otherwise it keeps the deterministic mock client.
- Added Schwab OAuth endpoints:
  - `GET /investment/broker/schwab/auth/start`
  - `GET /investment/broker/schwab/auth/callback`
- Added Dashboard broker controls:
  - `Connect Schwab`
  - `Sync Now`
  - `Reconcile`
- Added broker account snapshot to daily email digest.
- Updated market-close scheduler so it syncs broker data, reconciles local portfolio, snapshots portfolio state, generates daily brief, and sends digest in that order.
- Updated `.env.example` and `README.md` with required Schwab environment variables and callback instructions.

#### Safety Rules
- No trade/order endpoints were added.
- Broker layer remains read-only.
- `SCHWAB_USE_REAL=1` is required before real Schwab data replaces the mock client.
- If OAuth credentials are missing, `/investment/broker/schwab/auth/start` returns a clear setup error.

#### What Simon Still Needs To Provide
- Schwab Developer app approval for Trader API access.
- `SCHWAB_APP_KEY`
- `SCHWAB_APP_SECRET`
- Exact callback URL registered in Schwab Developer portal:
  `http://127.0.0.1:8000/investment/broker/schwab/auth/callback`
  or an HTTPS tunnel URL with the same callback path if Schwab requires HTTPS.

#### Tests Added
- `test_schwab_client_builds_authorization_url`
- `test_schwab_client_saves_token_status_without_exposing_secret`
- `test_email_digest_includes_broker_snapshot`

#### Verification
- `pytest`: 59 passed.
- `ruff check .`: passed.
- `mypy src/mypeice/agents/investment src/mypeice/api src/mypeice/agents/data`: passed.
- `node --check src/mypeice/web/static/dashboard.js`: passed.
- API smoke:
  - `/health`: OK.
  - `/investment/broker/status`: mock broker connected, 4 positions, cash `$1,250.32`.
  - `/investment/broker/sync`: completed, 8 records synced.
  - `/investment/broker/positions`: QQQ, NVDA, MSFT, GOOGL returned.
  - `/investment/broker/balance`: cash/buying power returned.
  - `/investment/broker/schwab/auth/start`: returns setup error when Schwab env vars are missing.
- Browser verification:
  - Dashboard Broker Sync section is visible.
  - `Sync Now` renders broker panel with 4 positions and `$1,250.32` cash.
  - No horizontal overflow detected.

Status: completed pending real Schwab app credentials.

---

### Step 24: Schwab Broker Integration Phase 1 (Mock Client)

#### Goal
Enable read-only brokerage account sync as the foundation for replacing manual position entry with real broker data. Phase 1 uses a deterministic mock client — no OAuth or network calls — to build and validate the full data pipeline before connecting to the real Schwab API.

#### Architecture

```
MockBrokerClient  →  BrokerIntegrationAgent  →  SQLite (5 new tables)
                            ↓
                    PortfolioService.set_position()
                    (reconcile broker holdings into local portfolio)
```

New files:
- `src/mypeice/agents/investment/brokers/base.py` — abstract `BrokerClient` protocol + dataclasses (`BrokerAccount`, `BrokerPosition`, `BrokerBalance`, `BrokerTransaction`)
- `src/mypeice/agents/investment/brokers/mock.py` — `MockBrokerClient` with Simon's real 4 holdings (QQQ, NVDA, MSFT, GOOGL), accepts optional `current_prices` override for tests
- `src/mypeice/agents/investment/broker_integration.py` — `BrokerIntegrationAgent`: sync, reconcile, status; creates 5 DB tables lazily

New DB tables: `broker_accounts`, `broker_positions`, `broker_cash_balances`, `broker_transactions`, `broker_sync_log`.

#### New API Endpoints
- `GET /investment/broker/status` — connection status, last sync, cash/buying power
- `POST /investment/broker/sync` — full sync: accounts → positions → balances → transactions
- `GET /investment/broker/positions` — last synced positions
- `GET /investment/broker/balance` — last synced cash/buying power
- `GET /investment/broker/transactions?ticker=&year=` — synced trade ledger
- `POST /investment/broker/reconcile` — push broker positions into PortfolioService

#### Safety Rules Enforced
- `trading_disabled: true` in all status responses
- No order placement endpoints exist
- Full account numbers never stored — only masked `account_id_hash`
- Sync failures never crash the dashboard (each sub-step captured independently)

#### Phase 2 Path
Swap `MockBrokerClient` for `SchwabBrokerClient` (OAuth) in `main.py` without changing any other code. The abstract `BrokerClient` protocol ensures a clean swap.

#### Tests Added
- `test_mock_broker_client_returns_four_positions`
- `test_mock_broker_current_price_override`
- `test_broker_integration_agent_sync_and_status`
- `test_broker_integration_reconcile_updates_portfolio`
- `test_broker_integration_no_full_account_number_stored`

Status: completed.

---

### Step 23: Monthly Target Guardrail Fix

#### Problem
The default monthly return target was hardcoded at 10% with a `max(0.10, ...)` floor, meaning any user-provided target below 10% was silently bumped up. 10% per month compounds to over 200% annually — unrealistic as a default and misleading as a planning figure.

#### Changes
- `chat.py` `_extract_monthly_target_return()`: removed `max(0.10, ...)` floor. New default is `0.015` (1.5%/month ≈ 19.6% annualised).
- `chat.py` `_handle_allocation()`: now computes and returns `annual_equivalent_pct` and `target_label` (`"base-case"` / `"aggressive"` / `"experimental / high-risk"` for > 3%/month).
- `report.py` `generate_current_report()`: default changed from `0.10` to `0.015`, `max(0.10, ...)` removed. `annual_equivalent_pct` added to allocation output. `risk_note` now references QQQ outperformance as the real benchmark.
- `main.py` `InvestmentReportRequest`: default updated to `0.015`.

#### New Framing
> Primary benchmark: QQQ. Realistic goal: outperform QQQ by 5–10 pp/year. 10%/month targets are labelled "experimental / high-risk".

#### Tests Updated and Added
- `test_chat_routes_research_and_action`: assertions updated to 1.5% default
- `test_report_service_generates_current_report_and_hidden_gems`: assertions updated; now checks `"QQQ"` in `risk_note`
- `test_monthly_target_default_is_realistic` — default is 0.015
- `test_monthly_target_no_longer_floored_at_10_pct` — 2% stays as 2%
- `test_report_default_monthly_target_is_1_5_pct` — introspects function signature
- `test_report_annual_equivalent_in_output` — 1.5%/month → ~19.6% annualised

#### Verification
- `pytest tests/`: **56 passed** (was 47)

Status: completed.

---

### Step 22: QQQ Benchmark Comparison

#### Background
The original proposal stated "always compare portfolio performance to QQQ as the benchmark." Snapshot history and period returns existed since Step 13, but there was no service to fetch QQQ price history and compute alpha.

#### New Service — `BenchmarkService` (`benchmark.py`)

Compares portfolio period returns against any benchmark ticker (default: QQQ) across six periods: 1W, 1M, 3M, 6M, YTD, and since-inception.

For each period:
- Fetches benchmark open/close prices via `PriceService.get_price_range()`
- Computes benchmark return %
- Reads portfolio return % from `SnapshotService.performance_summary()`
- Calculates alpha = portfolio return − benchmark return
- Sets `outperformed: true/false`

Returns a plain-language `verdict` based on inception alpha (e.g. "Portfolio is beating QQQ by +5.00% since inception.").

#### New Endpoint — `GET /investment/benchmark`

```
GET /investment/benchmark           → compare vs QQQ
GET /investment/benchmark?benchmark=SPY  → compare vs SPY
```

Returns the full period comparison table. Requires at least one daily snapshot.

#### Monthly Email Updated

`send_monthly_report()` now accepts a `benchmark` dict and renders a "vs QQQ Benchmark" table in the monthly email with Portfolio / QQQ / Alpha columns per period.

#### Other Fixes
- Log step numbering corrected: previous code review steps renumbered to 20 and 21.
- `pytz>=2024.1` added to `pyproject.toml` (was a runtime dependency without a declared pin).

#### Tests Added
- `test_benchmark_service_computes_alpha` — all periods get correct alpha against stub 10% benchmark
- `test_benchmark_service_returns_error_without_tracking_history` — graceful empty-history path
- `test_benchmark_monthly_email_includes_alpha_table` — HTML contains "vs QQQ Benchmark" and alpha values

#### Verification
- `pytest tests/`: **37 passed** (was 34)

Status: completed.

### Step 11: Market Events to Portfolio Impact MVP
Goal: turn daily news scanning into a portfolio-specific action brief.

Existing code found:
- `event_collector.py` already collects ticker RSS, sector/macro RSS, and earnings-window events.
- `event_classifier.py` already maps raw events into event types, direction, affected tickers, and confidence.
- `impact_engine.py` already scores events and applies portfolio rules.
- `daily_brief.py` already generated a brief, but it was not fully wired into API/dashboard/email.

Implemented backend:
- Added `DailyBriefService` export and API wiring.
- Added `POST /investment/daily-brief/generate`.
- Added `GET /investment/daily-brief/latest`.
- Added `GET /investment/daily-brief/history`.
- Added `market_events` and `event_impacts` tables owned by `DailyBriefService`.
- Fixed `get_latest()` so it reads `allocation_json` from the correct column instead of `alerts_json`.
- Fixed zero-budget allocation behavior so `budget=0` does not emit a misleading buy plan.

Implemented scheduler/email/dashboard:
- Market-close scheduler now generates a daily action brief before sending the email.
- Daily digest email now includes a `Market Events -> Portfolio Impact` section.
- Dashboard now has a `Daily Brief` button.
- Dashboard renders default action, important events, affected tickers, impact scores, ticker-level action, and suggested alerts.

Verification:
- Added `tests/test_investment_daily_brief.py`.
- `pytest`: 44 passed.
- `ruff check .`: passed.
- `mypy src/mypeice/agents/investment src/mypeice/api src/mypeice/agents/data`: passed.
- `node --check src/mypeice/web/static/dashboard.js`: passed.
- Live API smoke test generated a brief with `default_action=caution`, 2 top events, `cash_deployed=0`, and empty buy plan for `budget=0`.
- Browser verification confirmed the Daily Brief button appears, Market Events and Important Events render, and there is no horizontal overflow.

Status: completed.

### Step 9: Add Verification Agent for Evidence Cross-Checks
Goal: prevent weak, stale, duplicated, or conflicting news from directly driving buy/sell actions.

Implemented backend service:
- Added `VerificationService` in `src/mypeice/agents/investment/verification.py`.
- Scores sources by tier: official/regulatory, major financial press, secondary/aggregator, unknown.
- Deduplicates evidence by URL or normalized title/source.
- Tracks freshness, stale sources, unknown publication dates, and independent source count.
- Detects bullish/bearish sentiment conflicts across sources.
- Produces explicit `allowed_actions` and `blocked_actions`; low-confidence or conflicting evidence blocks buy/sell actions.

Implemented API:
- Added `POST /investment/verify-event` for checking any claim plus supplied sources.
- Added `GET /investment/verified-research/{ticker}` to run current research and attach a verification report.

Regression and cleanup:
- Added `tests/test_investment_verification.py` covering high-confidence confirmation, stale/low-quality blocking, conflict detection, and API behavior.
- Fixed small existing lint/type issues in benchmark, daily brief, event modules, scheduler, and data chat so quality gates stay clean.

Verification:
- `pytest`: 41 passed.
- `ruff check .`: passed.
- `mypy src/mypeice/agents/investment src/mypeice/api src/mypeice/agents/data`: passed.

Status: completed.

---

### Step 21: Scheduler Timezone Fix + Monthly Report Email

#### Bug Fixed — Scheduler local-time assumption (`scheduler.py`)

The `schedule` library interprets time strings as local machine time. The old code passed `"16:05"` directly, so tasks would fire at the wrong wall-clock time whenever Simon's Mac is in a non-ET timezone (traveling, VPN, etc.).

Fix: added `_et_hhmm(hour, minute)` which reads the current ET UTC offset via `pytz` and converts to the UTC equivalent before handing the string to `schedule`. The scheduler now fires at the correct ET time regardless of where the machine is. `pytz` added to `requirements` (already in `.venv`); falls back gracefully to a hardcoded UTC-4 if `pytz` is missing.

#### New Feature — Monthly Report Email

Added `send_monthly_report()` to `EmailDigestService`. Fires automatically inside `run_market_close_tasks()` when `_now_et().day == 1`.

The monthly email includes:
- Portfolio value + all-time unrealized P&L
- Per-position table
- Period performance (1-month, 3-month, since-inception) from snapshot history
- Year-to-date realized P&L (FIFO, cross-year correct after Step 18 fix)
- YTD dividend income + 10% China treaty withholding estimate
- Goal tracker: projected final value vs $200,000 target + required annual return

#### New Feature — `GET /investment/scheduler/status`

Returns the expected UTC fire times for all scheduled jobs and the current ET wall-clock time. Useful for verifying the schedule before starting the scheduler process. Example response:
```json
{
  "now_et": "2026-05-31 16:30:00 EDT",
  "utc_offset_hours": -4.0,
  "scheduled_jobs": [
    {"name": "morning_briefing", "et_time": "09:25", "utc_time": "13:25", "days": "Mon–Fri"},
    {"name": "market_close_digest", "et_time": "16:05", "utc_time": "20:05", "days": "Mon–Fri"},
    {"name": "monthly_report", "et_time": "16:05", "utc_time": "20:05", "days": "1st of each month"}
  ]
}
```

#### Tests Added

- `test_scheduler_et_hhmm_returns_valid_time_string` — output is a valid HH:MM
- `test_scheduler_now_et_has_timezone` — datetime is tz-aware, offset is -4 or -5
- `test_email_digest_monthly_report_not_sent_when_unconfigured` — returns `sent=False` with clear message
- `test_email_digest_monthly_report_builds_html` — HTML contains portfolio value, tickers, goal tracker

#### Verification

- `pytest tests/`: **34 passed** (was 30)
- `GET /investment/scheduler/status` verified importable

Status: completed.

---

### Step 20: Bug Fixes (FIFO Cost Basis, Position Averaging, SEC Fee Constant) + CSV Export

#### Bug Fixes

**Bug 1 — FIFO cross-year cost basis (`trades.py`)**

`realized_pnl_summary(year=2026)` was fetching buys filtered to 2026 only. Shares bought in 2025 and sold in 2026 received a cost basis of $0, inflating reported gains. Fix: buys are now always fetched for all time regardless of the year parameter. Only sells are year-filtered.

**Bug 2 — `add_position` overwrote instead of averaging (`portfolio.py`)**

The upsert unconditionally replaced `shares` and `avg_cost`. Buying a second lot of NVDA silently discarded the first lot's cost basis. Fix: `add_position` now reads the existing row and computes a weighted average:

```
new_avg_cost = (old_shares * old_avg_cost + new_shares * new_avg_cost) / (old_shares + new_shares)
```

The original `buy_date` (first lot) is preserved. A new `set_position` method was added for the rare case of hard-overriding a position (correcting a data entry error).

**Bug 3 — `SEC_FEE_RATE` duplicated in `calculator.py` and `trades.py`**

Moved to a new `src/mypeice/agents/investment/constants.py`. Both files now import from there. Any future fee-schedule change is a one-line edit.

#### New Feature — CSV Export

Added `src/mypeice/agents/investment/export.py` with `ExportService`:

- `portfolio_csv(refresh_prices)` — positions with live P&L columns
- `trades_csv(ticker, year)` — full trade ledger, filterable
- `realized_pnl_csv(year)` — FIFO realized gain/loss report

Three new API endpoints:

- `GET /investment/export/portfolio` → `portfolio.csv`
- `GET /investment/export/trades?ticker=NVDA&year=2026` → filtered trade CSV
- `GET /investment/export/realized-pnl?year=2026` → realized P&L CSV

All endpoints respond with `Content-Disposition: attachment` so browsers download directly. No external dependencies — stdlib `csv` module only.

#### Tests Added

- `test_add_position_averages_cost_on_second_buy` — two buys produce correct weighted average
- `test_set_position_hard_replaces` — verifies override path is distinct
- `test_realized_pnl_cross_year_cost_basis` — 2025 buy / 2026 sell has correct $500 cost basis
- `test_export_service_portfolio_csv` — CSV has correct header and ticker row
- `test_export_service_trades_csv` — header + 2 trade rows for buy+sell
- `test_export_service_realized_pnl_csv_empty` — empty table returns header-only CSV

#### Verification

- `pytest tests/`: **30 passed** (was 24)
- All new bug-regression tests confirm the fixes prevent regressions

Status: completed.

---

## 2026-05-30

### Step 1: Start Phase B Optimization Work
Goal: move the Calculation Agent from fixed target-weight gaps toward a risk-aware allocation engine.

Planned scope:
- Add an `OptimizationService`.
- Use historical daily prices for target tickers.
- Calculate daily returns, volatility, and a simple risk-aware weight.
- Blend strategic weights with risk-aware weights.
- Keep recommendations explainable and constrained.

Reasoning:
- Pure return maximization is too fragile for a small concentrated tech portfolio.
- A first robust optimizer should be understandable and testable before adding Black-Litterman or CVaR.

Status: completed.

### Step 18: Add Daily Action Plan to Email Digest
Goal: support Simon's workflow: enter a budget for allocation now, and receive a daily action recommendation.

Current capability:
- Dashboard/API can already accept a budget and return a cash allocation plan.
- `/investment/think` uses `gpt-4o-mini` by default and can call allocation/portfolio tools.

Implemented:
- Added `action_plan` support to `EmailDigestService`.
- Daily digest now includes a `Daily Action Plan` section with:
  - allocation recommendation,
  - buy plan rows,
  - risk flags.
- Scheduler now computes an allocation action plan during market-close tasks.
- Added `.env` setting:
  - `DAILY_ACTION_BUDGET=0`
- If Simon wants the daily recommendation to assume new investable cash, set for example:
  - `DAILY_ACTION_BUDGET=5000`

Verification:
- `pytest`: 24 passed.
- `ruff`: all checks passed.
- `mypy src/mypeice/agents/investment`: no issues.
- Email HTML smoke test confirmed `Daily Action Plan` renders.

Remaining setup:
- To receive daily emails, configure Gmail/SMTP app-password fields:
  - `DIGEST_SMTP_USER`
  - `DIGEST_SMTP_PASS`
- Then run the scheduler process:
  - `set -a; source .env; set +a; python -m mypeice.agents.investment.scheduler`

Status: completed, daily email delivery needs SMTP credentials.

### Step 19: Configure Gmail SMTP and Send Test Digest
Goal: verify that the daily email digest can actually be delivered.

Actions:
- Added Gmail SMTP sender settings to local `.env`.
- Used Gmail app password, not the normal Gmail login password.
- Sent a test daily digest using the current portfolio summary, goal tracker, and daily action plan.

Result:
- Email send returned `sent=True`.
- Recipient: `xw5529@gmail.com`.
- Subject: `[MYPEICE] $36,159 | +0.00% | 2026-05-31`.

Status: completed.

### Step 15: Start System With Real Holdings
Goal: run the dashboard locally and load Simon's four real portfolio positions.

Setup:
- Reinstalled the project in editable mode with dev dependencies.
- Added `anthropic`, `openai`, and `schedule` to project dependencies.
- Created `.env` with:
  - `APP_ENV=dev`
  - `REQUEST_TIMEOUT_SECONDS=8`
  - `DIGEST_EMAIL_TO=xw5529@gmail.com`
  - empty `ANTHROPIC_API_KEY` and `OPENAI_API_KEY` fields for Simon to fill.
- Started uvicorn with `.env` loaded:
  - `http://127.0.0.1:8000`

Loaded holdings through `/investment/chat`:
- `30 QQQ @ 661`, bought `2026-04-29`
- `31 NVDA @ 209`, bought `2026-04-29`
- `15 MSFT @ 424`, bought `2026-04-29`
- `10 GOOGL @ 349`, bought `2026-04-29`

Live portfolio check:
- Total cost: `$36,159.00`
- Live value: `$39,251.64`
- Unrealized P&L: `$3,092.64`
- Unrealized return: `8.55%`
- Top performer: `QQQ`
- Weakest performer: `NVDA`

Allocation smoke test:
- Request: `我有5000美元要投，给我分配方案`
- Recommended cash deployment:
  - NVDA: `$1,814.80`
  - MSFT: `$1,360.96`
  - GOOGL: `$1,824.24`
- QQQ excluded because it is already above blended target weight.
- Monthly target profit at 10% target: `$500.00`

Orchestrator smoke test:
- Endpoint `/investment/think` is reachable.
- It currently returns `ANTHROPIC_API_KEY not set`, which is expected until Simon fills `.env`.

Verification:
- `pytest`: 24 passed.
- `ruff`: all checks passed.
- `mypy src/mypeice/agents/investment`: no issues.

Status: completed, except real LLM orchestration requires a real API key.

### Step 16: Configure API Keys and Test LLM Orchestrator
Goal: load Simon's Claude/OpenAI keys into local `.env` and verify `/investment/think`.

Actions:
- Added provided Anthropic and OpenAI API keys to `.env`.
- Restarted uvicorn with `.env` loaded.
- Confirmed `/health` is OK.
- Tested default Claude orchestrator through `/investment/think`.
- Tested OpenAI fallback with `model=gpt-4o-mini`.

Results:
- Claude key is recognized, but Anthropic returned a billing error:
  - credit balance is too low to access the Anthropic API.
- OpenAI key is recognized, but OpenAI returned:
  - insufficient quota.
- The endpoint and key loading are working; account billing/quota must be fixed before real LLM reasoning can run.

Security note:
- `.env` is gitignored.
- API keys should not be pasted into public places; rotate keys if there is any concern about exposure.

Status: blocked by provider billing/quota, not by local code.

### Step 17: Switch Default Orchestrator to OpenAI Mini
Goal: use the cheaper OpenAI model by default after Simon added API credits.

Actions:
- Added `ORCHESTRATOR_MODEL=gpt-4o-mini` to `.env`.
- Restarted uvicorn with `.env` loaded.
- Tested `/investment/think` without passing a model override.

Result:
- `/investment/think` successfully used `gpt-4o-mini`.
- The orchestrator called tools:
  - `recommend_allocation`
  - `get_portfolio_summary`
- Returned recommendation:
  - Allocate `$5000` toward NVDA, MSFT, and GOOGL.
  - Avoid adding to QQQ because it is already overweight.
  - Confidence: medium.

Status: completed.

### Step 14: Address Objective Review Findings
Goal: fix the review items that affect correctness, performance, or maintainability.

Fixed:
- `report.py`: hidden-gem owned ticker filtering now calls `get_portfolio_summary(refresh_prices=False)` so discovery does not refresh all existing holdings just to exclude owned tickers.
- `research.py`: sentiment classifier now strips negated keyword phrases before scoring, so headlines like "fails to rally" no longer create a false bullish signal.
- `storage.py`: stopped creating unused `trades` and `alerts` tables. Existing local DBs are not destructively migrated, but new DBs only create the live `positions` table.
- `discovery.py`: removed dead `_fetch_yfinance_screener_legacy` branch that relied on nonexistent `yfinance.get_most_traded`.
- `prices.py`: added a 60-second current-price TTL cache to reduce repeated yfinance calls.
- `prices.py`: switched yfinance history calls to `auto_adjust=True` to reduce split-adjustment errors in historical/hypothetical calculations.
- `optimization.py`: added warnings for missing/thin history and high average pairwise correlation, documenting the inverse-volatility limitation.
- `discovery.py` / `report.py`: reduced live discovery timeout and capped the number of candidates scored per request so the dashboard returns promptly instead of scoring a 60-name universe serially.
- `pyproject.toml`: pinned `mypy>=1.10.0,<2.1`.
- `portfolio.py`: added return type annotation to `_parse_iso_date`.
- `chat.py`: added simple natural-language date parsing for phrases like `6 months ago` and `last November`.

Added tests:
- Discovery ticker validation.
- Discovery deduplication and max cap.
- Discovery fallback to seed universe when live sources fail.
- Sentiment negation.
- Hidden-gem owned ticker filtering without portfolio price refresh.
- Storage schema no longer creates dead tables.
- PriceService current-price cache and adjusted yfinance history calls.
- Relative date parsing smoke check.

Verification:
- `pytest`: 24 passed.
- `ruff`: all checks passed.
- `mypy src/mypeice/agents/investment`: no issues.
- Restarted local dashboard server.
- Live `GET /investment/discovery/hidden-gems?limit=2` returned candidates within the request timeout.
- Live `POST /investment/report` returned a report with portfolio, allocation, optimization warnings, and hidden-gem candidates.

Status: completed.

### Step 13: Add Current Report and Hidden-Gem Discovery
Goal: add a functional report generator and a discovery module for smaller, under-followed opportunities.

Implemented backend:
- Added `ReportService` in `src/mypeice/agents/investment/report.py`.
- The report combines:
  - Current portfolio summary.
  - Budget-based allocation plan.
  - Default monthly target return, floored at 10%.
  - Goal tracker against `$200,000` over 10 years.
  - Hidden-gem discovery shortlist.
- Added hidden-gem scoring across a default watchlist.
- Score uses live quote data, 90-day momentum, analyst target upside, public-source sentiment counts, and warnings for missing data.
- Added explicit risk note: 10% monthly return is a planning target, not a guaranteed or normal assumption.

Implemented API:
- Added `POST /investment/report`.
- Added `GET /investment/discovery/hidden-gems`.

Implemented dashboard:
- Added `Report & Discovery` tool.
- Added `Generate Report` button.
- Added `Find Hidden Gems` button.
- Added readable report and hidden-gem panels with score, price, 90-day momentum, analyst upside, signal, reason, and evidence links.

Verification:
- `pytest`: 17 passed.
- `ruff`: all checks passed.
- `mypy src/mypeice/agents/investment`: no issues.
- Live API `POST /investment/report` returned a current report with portfolio, allocation, goal tracker, and hidden-gem candidates.
- Live API `GET /investment/discovery/hidden-gems?limit=3` returned scored candidates with evidence links.
- Browser check confirmed:
  - `Generate Report` renders `Current Report`.
  - `Find Hidden Gems` renders `Hidden-Gem Discovery`.
  - Evidence and score columns are visible.
  - Horizontal overflow is false.
  - Screenshot saved to `.local/investment_dashboard_report_hidden_gems.png`.

Status: completed.

### Step 12: Remove Chat UI and Make Budget Allocation Primary
User requirement:
- Remove the chatbox.
- Keep only functional controls.
- User enters a budget.
- Agent returns an allocation plan.
- Default monthly target return should be at least `10%`.

Changes:
- Removed the visible chat panel and textarea from the dashboard.
- Kept the backend Coordinator Agent so functional controls can still route through the same logic.
- Added `Budget` and `Monthly Target (%)` inputs under `Allocate Cash`.
- Monthly target input defaults to `10` and has a minimum of `10`.
- Allocation responses now include:
  - `monthly_target_return_pct`
  - `monthly_target_profit`
- The Allocation panel now displays:
  - Budget
  - Monthly Target
  - Target Monthly Profit

Bug fixed:
- `我有5000美元要投，给我分配方案` now correctly parses `$5000` as budget.

Live API verification:
- Request: `我有5000美元要投，给我分配方案`
- `cash_available`: `$5000.00`
- `monthly_target_return_pct`: `10.0`
- `monthly_target_profit`: `$500.00`

Browser verification:
- Chat heading: false.
- Textarea present: false.
- Allocate Cash visible: true.
- Budget visible: true.
- Monthly Target visible: true.
- Target Monthly Profit visible: true.
- `$500.00` target monthly profit visible.
- Horizontal overflow: false.
- Screenshot saved to `.local/investment_dashboard_budget_only.png`.

Status: completed.

### Step 11: Make Cash Allocation The Primary User Flow
Issue found:
- Chinese request `我有5000美元要投，给我分配方案` was routed to allocation, but the cash amount was not parsed.
- The response therefore used `cash_available=0`, which is wrong for the core product workflow.

Fixes:
- Added `_extract_cash_amount` to parse:
  - `$5000`
  - `5000 usd`
  - `5000 dollars`
  - `5000美元`
  - `5000美金`
  - Chinese labels such as `资金`, `本金`, `投入`, `投资`
- Added a dedicated dashboard `Allocate Cash` form.
- The form sends `best allocation with $X cash` to the same Coordinator Agent.
- Added regression test for `我有5000美元要投，给我分配方案`.

Status: implemented, pending verification.

Verification:
- Automated checks:
  - `pytest`: 16 passed.
  - `ruff`: all checks passed.
  - `mypy src/mypeice/agents/investment`: no issues.
- Live API check with `我有5000美元要投，给我分配方案`:
  - `cash_available`: `$5000.00`
  - `cash_deployed`: `$5000.00`
  - Buy plan:
    - QQQ: `$2540.45`, about `3.4409` shares
    - MSFT: `$1379.50`, about `3.0639` shares
    - GOOGL: `$1080.05`, about `2.8397` shares
- Browser check:
  - `Allocate Cash` form visible.
  - `Buy Plan` visible.
  - `cash_capped` plan visible.
  - No horizontal overflow.
  - Screenshot saved to `.local/investment_dashboard_allocate_cash.png`.

Status: completed.

### Step 10: Address Review Feedback
Implemented review follow-ups:
- Added `excluded_from_buy_plan` so the agent explains why a ticker is not receiving new cash.
- Added underweight-only minimum cash floor logic for cash-capped buy plans.
- Added explicit optimizer blend logging:
  - `strategic_weight`
  - `risk_weight`
  - `blend_description`
- Added `project_to_goal` for Simon's `$200,000` target tracking.
- Added `generate_nra_tax_summary` for capital gains plus dividend withholding estimates.
- Added dashboard rendering for:
  - not-buying-now reasons
  - risk blend ratio
  - goal tracker
  - NRA tax estimate

Design decision:
- Do not force-buy an already overweight ticker. The live dev portfolio had NVDA as the only holding, so the correct action is to avoid adding more NVDA until other target holdings catch up.

Live checks:
- `investment/research/NVDA` returned current public-source evidence with first source `Yahoo Finance` dated `2026-05-29T19:46:02+00:00`.
- Research API key status showed `brave_search=false`, `serpapi=false`, confirming current research uses no-key live public sources.
- `what should I do with NVDA with $1000 cash` now includes:
  - excluded ticker: NVDA
  - reason: already above blended target weight
  - blend: `70% strategic target + 30% inverse-volatility risk target`
- `nra tax summary gains 5000 dividends 100` returned estimated total federal tax `$10.00`.
- `am I on track to 200k in 10 years monthly 500` returned projected value `$117,522.71` and required annual return `21.64%`.

Automated checks:
- `pytest`: 16 passed.
- `ruff`: all checks passed.
- `mypy src/mypeice/agents/investment`: no issues.

Status: completed.

### Step 9: Review Follow-Up Scope
Review points accepted:
- Make it explicit why NVDA may receive no new cash in a buy plan.
- Add an underweight-only cash floor so strategic tickers are not starved by risk weighting when they are below target.
- Log the optimizer blend ratio clearly.
- Record that Research Agent calls live sources on each request.
- Add Simon-specific NRA tax and goal-tracker functionality.

Design correction:
- Do not force-buy a ticker that is already overweight. In the live dev portfolio, NVDA was already the only holding, so zero new NVDA cash was correct. The fix is to expose the reason and apply any minimum floor only to underweight tickers.

Status: in progress.

### Step 2: Choose First Optimization Method
Decision: implement the first optimizer with standard Python instead of adding a large optimization dependency immediately.

Chosen method:
- Fetch historical close prices through the existing price provider.
- Calculate daily returns.
- Calculate annualized volatility.
- Produce inverse-volatility risk-aware weights.
- Blend strategic target weights with risk-aware weights.

Why:
- It is transparent and testable.
- It avoids overfitting expected returns.
- It gives the Calculation Agent a risk-aware correction without pretending to know future returns.

Status: completed.

### Step 3: Add OptimizationService
Implemented `src/mypeice/agents/investment/optimization.py`.

What it does:
- Pulls historical close prices from the configured price provider.
- Converts close prices to daily returns.
- Calculates annualized volatility.
- Creates inverse-volatility risk-aware weights.
- Blends strategic weights with risk-aware weights.
- Reports average pairwise correlation and data coverage.

Current method name: `inverse_volatility_blend`.

Status: completed.

### Step 4: Integrate Optimizer Into AllocationService
Changed `AllocationService` so it can receive an `OptimizationService`.

Behavior:
- If optimizer is configured and history is available, allocation uses `blended_weights`.
- If optimizer is missing or fails, allocation falls back to strategic weights.
- API wiring now creates `OptimizationService(price_provider=price_service)`.

Status: completed.

### Step 5: Fix Integration Design
Issue found during tests:
- `OptimizationService` imported default weights from `allocation.py`.
- `AllocationService` imported `OptimizationService`.
- That created a circular import.

Fix:
- Moved `DEFAULT_TARGET_WEIGHTS` into `src/mypeice/agents/investment/config.py`.
- Both allocation and optimization now import from config.

Status: completed.

### Step 6: Verify Phase B
Automated checks:
- `pytest`: 15 passed.
- `ruff`: all checks passed.
- `mypy src/mypeice/agents/investment`: no issues.

Live API check:
- Request: `best allocation with $1000 cash`
- Optimization method: `inverse_volatility_blend`
- Average correlation: `0.392`
- Annualized volatility:
  - QQQ: `0.1599`
  - NVDA: `0.3361`
  - MSFT: `0.2458`
  - GOOGL: `0.2904`
- Blended weights:
  - QQQ: `0.3921`
  - NVDA: `0.2283`
  - MSFT: `0.2129`
  - GOOGL: `0.1667`
- Cash-capped buy plan:
  - QQQ: `$508.09`, about `0.6882` shares
  - MSFT: `$275.90`, about `0.6128` shares
  - GOOGL: `$216.01`, about `0.5679` shares

Interpretation:
- NVDA receives a lower target than the original 25% strategic weight because its historical volatility is higher.
- QQQ stays near 40% because it is the lowest-volatility target in the current set.
- The plan still respects the available `$1000` cash cap.

Status: completed.

### Next Step
Improve the dashboard presentation so the Agent Output section shows:
- Research evidence.
- Optimization method.
- Risk-aware weights.
- Cash-capped buy plan.

Currently this information exists in JSON, but it should be easier to read in the dashboard.

### Step 7: Start Dashboard Result Presentation
Goal: make the dashboard readable without opening raw JSON.

Implemented frontend structure:
- Added `agent-summary` for the plain-language answer.
- Added `agent-panels` for structured result cards.
- Kept raw JSON inside a collapsible details block.

Implemented frontend rendering:
- Research Agent panel with sentiment, source counts, analyst targets, and recent evidence links.
- Calculation Agent panel with buy plan, risk flags, and allocation gaps.
- Optimization Engine panel with method, blend settings, average correlation, weights, and volatility.
- Exposed `window.mypeiceDashboard.renderAgentResult` for browser verification.
- Added `?message=...` dashboard auto-run support for repeatable demos and browser verification.

Status: implemented, pending browser verification.

### Step 8: Browser Verification and Display Fix
Browser checks:
- `best allocation with $1000 cash` rendered Calculation Agent and Optimization Engine panels.
- No horizontal overflow on desktop.
- `what should I do with NVDA with $1000 cash` rendered Research Agent and Calculation Agent panels.

Issue found:
- For combined action responses, Optimization Engine data lives under `calculation.allocation.optimization`.
- The first frontend pass only looked for `calculation.optimization`, so Optimization Engine was missing on combined action requests.

Fix:
- Updated `renderReadableAgentResult` to render `calculation.allocation.optimization`.

Final browser recheck:
- Request: `what should I do with NVDA with $1000 cash`
- Rendered panels:
  - Research Agent
  - Calculation Agent
  - Optimization Engine
- Confirmed visible sections:
  - Recent Evidence
  - Buy Plan
  - Optimization Engine
- Horizontal overflow: false.
- Screenshot saved to `.local/investment_dashboard_combined_panels.png`.

Status: completed.

### Step 12: Market Events to Portfolio Impact MVP
Goal: turn daily news scanning into a portfolio-specific action brief.

Existing code found:
- `event_collector.py` already collects ticker RSS, sector/macro RSS, and earnings-window events.
- `event_classifier.py` already maps raw events into event types, direction, affected tickers, and confidence.
- `impact_engine.py` already scores events and applies portfolio rules.
- `daily_brief.py` already generated a brief, but it was not fully wired into API/dashboard/email.

Implemented backend:
- Added `DailyBriefService` export and API wiring.
- Added `POST /investment/daily-brief/generate`.
- Added `GET /investment/daily-brief/latest`.
- Added `GET /investment/daily-brief/history`.
- Added `market_events` and `event_impacts` tables owned by `DailyBriefService`.
- Fixed `get_latest()` so it reads `allocation_json` from the correct column instead of `alerts_json`.
- Fixed zero-budget allocation behavior so `budget=0` does not emit a misleading buy plan.

Implemented scheduler/email/dashboard:
- Market-close scheduler now generates a daily action brief before sending the email.
- Daily digest email now includes a `Market Events -> Portfolio Impact` section.
- Dashboard now has a `Daily Brief` button.
- Dashboard renders default action, important events, affected tickers, impact scores, ticker-level action, and suggested alerts.

Verification:
- Added `tests/test_investment_daily_brief.py`.
- `pytest`: 44 passed.
- `ruff check .`: passed.
- `mypy src/mypeice/agents/investment src/mypeice/api src/mypeice/agents/data`: passed.
- `node --check src/mypeice/web/static/dashboard.js`: passed.
- Live API smoke test generated a brief with `default_action=caution`, 2 top events, `cash_deployed=0`, and empty buy plan for `budget=0`.
- Browser verification confirmed the Daily Brief button appears, Market Events and Important Events render, and there is no horizontal overflow.

Status: completed.


# Investment Agent Next Phase: News Signal Backtesting & Alpha Validation

## Goal

Build a backtesting and validation layer that tests whether news/event signals actually predict future stock returns.

Current system already collects market events, classifies them, verifies evidence, maps them to portfolio impact, and compares portfolio performance against QQQ. The next step is to avoid subjective news-driven trading and create a measurable alpha engine.

---

## Core Problem

Right now the agent can say:

> This news is bullish/bearish and may affect NVDA, MSFT, GOOGL, or QQQ.

But it does not yet answer:

> Historically, when this type of event happened, did the stock outperform QQQ over the next 1 day, 5 days, 20 days, or 60 days?

This new module should convert news into testable trading signals.

---

## New Module: SignalBacktestService

Suggested file:

text src/mypeice/agents/investment/signal_backtest.py

### Responsibilities

For each stored market event:

1. Read event timestamp, ticker, event type, direction, confidence, and source quality.
2. Fetch historical prices for:
- affected ticker
- QQQ benchmark
- optionally SPY benchmark
3. Compute forward returns after the event:
- 1D
- 3D
- 5D
- 20D
- 60D
4. Compute benchmark-adjusted alpha:
- ticker forward return minus QQQ forward return
5. Aggregate results by:
- ticker
- event type
- sentiment direction
- confidence bucket
- source quality tier
6. Return statistics:
- average return
- median return
- win rate
- average alpha
- max drawdown after signal
- number of observations
- confidence interval if sample size is large enough

---

## Suggested Database Tables

### 1. signal_backtests

sql CREATE TABLE IF NOT EXISTS signal_backtests ( id INTEGER PRIMARY KEY AUTOINCREMENT, event_id INTEGER NOT NULL, ticker TEXT NOT NULL, event_type TEXT, direction TEXT, confidence REAL, source_tier TEXT, event_time TEXT NOT NULL, return_1d REAL, return_3d REAL, return_5d REAL, return_20d REAL, return_60d REAL, qqq_return_1d REAL, qqq_return_3d REAL, qqq_return_5d REAL, qqq_return_20d REAL, qqq_return_60d REAL, alpha_1d REAL, alpha_3d REAL, alpha_5d REAL, alpha_20d REAL, alpha_60d REAL, created_at TEXT NOT NULL );

### 2. Optional: signal_summary_stats

sql CREATE TABLE IF NOT EXISTS signal_summary_stats ( id INTEGER PRIMARY KEY AUTOINCREMENT, ticker TEXT, event_type TEXT, direction TEXT, source_tier TEXT, horizon TEXT, sample_size INTEGER, avg_return REAL, median_return REAL, win_rate REAL, avg_alpha REAL, median_alpha REAL, alpha_win_rate REAL, updated_at TEXT NOT NULL );

---

## Signal Definition

Each event should become one or more signal rows.

Example:

json { "ticker": "NVDA", "event_type": "product_launch", "direction": "bullish", "confidence": 0.82, "source_tier": "major_financial_press", "event_time": "2026-05-31T14:30:00Z" }

The system should then calculate:

text NVDA return after 1D, 3D, 5D, 20D, 60D QQQ return over same windows Alpha = NVDA return - QQQ return

---

## API Endpoints

### 1. Run backtest for all stored events

http POST /investment/signals/backtest

Optional body:

json { "benchmark": "QQQ", "min_confidence": 0.5, "start_date": "2024-01-01", "end_date": "2026-05-31" }

Returns:

json { "status": "completed", "events_processed": 120, "signals_created": 95, "benchmark": "QQQ" }

---

### 2. Get summary stats

http GET /investment/signals/summary

Query params:

text ticker=NVDA event_type=earnings_beat direction=bullish benchmark=QQQ

Returns grouped performance table.

---

### 3. Get signal ranking

http GET /investment/signals/ranking

Purpose:

Rank event types by historical alpha.

Example output:

json [ { "event_type": "earnings_beat", "direction": "bullish", "horizon": "20D", "sample_size": 34, "avg_alpha": 0.041, "win_rate": 0.68 }, { "event_type": "analyst_upgrade", "direction": "bullish", "horizon": "5D", "sample_size": 22, "avg_alpha": 0.018, "win_rate": 0.59 } ]

---

## Dashboard Additions

Add a new dashboard section:

text Signal Alpha Lab

Components:

1. Button: Run Signal Backtest
2. Filter:
- ticker
- event type
- direction
- horizon
- benchmark
3. Table:
- event type
- direction
- sample size
- avg return
- avg alpha
- win rate
- recommended use
4. Warning label:
- “Small sample size” if n < 20
- “Weak signal” if alpha is near zero
- “Unstable signal” if high variance

---

## Decision Rules

The agent should not recommend trades from a news signal unless:

text sample_size >= 20 average alpha > 0 alpha win rate > 55% source verification is not blocked event is not stale

If conditions are not met, return:

text Signal observed, but historical evidence is insufficient for a buy/sell recommendation.

---

## Important Guardrail

Remove or downgrade the current default monthly target of 10%.

Reason:

10% monthly return compounds to more than 200% annually, which is unrealistic for a long-term investment system.

Replace with:

text Primary benchmark: QQQ Target: outperform QQQ by 5–10 percentage points annually

The system can still display aggressive experimental returns, but they should be clearly labeled:

text Experimental / high-risk target, not base-case expectation.

---

## Phase 2: Market Reaction Layer

After basic signal backtesting works, add a reaction-based feature set.

Instead of only checking the news text, measure how the market reacted immediately after the news.

For each event, collect:

text price move after 30 minutes price move after 1 day volume spike relative volume gap up/down intraday reversal option implied volatility change if available

Hypothesis:

The best opportunities may occur when news is strong but price reaction is weak, or when volume confirms institutional buying.

Example signal:

text Bullish news + high confidence + volume spike + small price move

This may indicate delayed market pricing.

---

## Phase 3: Alternative Data

Add non-news data sources:

1. Google Trends
2. Reddit mentions
3. X/Twitter mentions
4. GitHub activity
5. App Store rankings
6. Job posting growth
7. Web traffic if available

Purpose:

Find signals before they appear in mainstream financial news.

---

## Testing Requirements

Add tests for:

1. Forward return calculation
2. Alpha calculation vs QQQ
3. Missing price data handling
4. Event with stale source should not generate trade recommendation
5. Small sample size warning
6. Signal ranking order
7. Dashboard rendering without horizontal overflow

---

## Expected Outcome

After this phase, the system should answer:

text Historically, this type of news has produced +2.4% average 20-day alpha vs QQQ with a 62% win rate across 31 observations.

Instead of only saying:

text This news looks bullish.

That is the key shift from news summarization to data-driven alpha validation.


the second part is
# Investment Agent Next Phase: Schwab Broker Integration Agent

## Goal

Add a read-only Schwab integration layer to automatically sync real brokerage account data into the local Investment Agent system.

The current system already supports manual portfolio positions, local dashboard, allocation recommendations, daily brief, benchmark comparison, email digest, and event-driven portfolio impact analysis. The next improvement is to stop manually entering holdings and instead sync actual Schwab account data into the local portfolio database.

---

## Core Principle

Start with read-only account sync.

Do not implement automatic order placement in the first phase.

Allowed in Phase 1:

text Read account balances Read positions Read transactions Read orders Read realized/unrealized P&L if available Sync positions into local DB Generate portfolio report Generate benchmark comparison Generate tax/performance summaries

Not allowed in Phase 1:

text Place trades Cancel orders Modify orders Auto-buy from signals Auto-sell from signals

Reason:

The current alpha engine is still experimental. Execution should stay manual until the signal validation framework is statistically tested.

---

## New Agent Name

Suggested name:

text BrokerIntegrationAgent

Suggested service file:

text src/mypeice/agents/investment/broker_integration.py

Suggested Schwab-specific adapter:

text src/mypeice/agents/investment/brokers/schwab.py

Suggested interface file:

text src/mypeice/agents/investment/brokers/base.py

---

## Architecture

text Schwab API ↓ SchwabBrokerClient ↓ BrokerIntegrationAgent ↓ Local SQLite DB ↓ PortfolioService / TradeService / BenchmarkService ↓ Dashboard / Email Digest / Daily Brief / Signal Alpha Lab

The broker adapter should be separated from the agent so that future brokers can be added:

text Schwab Fidelity Robinhood Interactive Brokers Manual CSV import

---

## Data Flow

### 1. Authentication

Use OAuth if Schwab API credentials are available.

Store credentials locally in .env:

env SCHWAB_CLIENT_ID= SCHWAB_CLIENT_SECRET= SCHWAB_REDIRECT_URI=http://127.0.0.1:8765/callback SCHWAB_ACCOUNT_HASH=

Never commit secrets.

Add .env.example with blank values only.

Token storage:

text .local/secrets/schwab_token.json

This file should be gitignored.

Token file should include:

json { "access_token": "...", "refresh_token": "...", "expires_at": "2026-05-31T20:00:00Z", "scope": "readonly" }

---

## New Database Tables

### 1. broker_accounts

sql CREATE TABLE IF NOT EXISTS broker_accounts ( id INTEGER PRIMARY KEY AUTOINCREMENT, broker TEXT NOT NULL, account_id_hash TEXT NOT NULL, account_type TEXT, display_name TEXT, currency TEXT DEFAULT 'USD', is_active INTEGER DEFAULT 1, last_synced_at TEXT, created_at TEXT NOT NULL );

### 2. broker_positions

sql CREATE TABLE IF NOT EXISTS broker_positions ( id INTEGER PRIMARY KEY AUTOINCREMENT, broker TEXT NOT NULL, account_id_hash TEXT NOT NULL, ticker TEXT NOT NULL, quantity REAL NOT NULL, market_value REAL, average_cost REAL, current_price REAL, unrealized_pnl REAL, unrealized_pnl_pct REAL, asset_type TEXT, synced_at TEXT NOT NULL, UNIQUE(broker, account_id_hash, ticker) );

### 3. broker_cash_balances

sql CREATE TABLE IF NOT EXISTS broker_cash_balances ( id INTEGER PRIMARY KEY AUTOINCREMENT, broker TEXT NOT NULL, account_id_hash TEXT NOT NULL, cash_available REAL, cash_settled REAL, buying_power REAL, margin_buying_power REAL, currency TEXT DEFAULT 'USD', synced_at TEXT NOT NULL, UNIQUE(broker, account_id_hash) );

### 4. broker_transactions

sql CREATE TABLE IF NOT EXISTS broker_transactions ( id INTEGER PRIMARY KEY AUTOINCREMENT, broker TEXT NOT NULL, account_id_hash TEXT NOT NULL, transaction_id TEXT NOT NULL, ticker TEXT, transaction_type TEXT, quantity REAL, price REAL, amount REAL, fees REAL, transaction_time TEXT, raw_json TEXT, synced_at TEXT NOT NULL, UNIQUE(broker, account_id_hash, transaction_id) );

### 5. broker_sync_log

sql CREATE TABLE IF NOT EXISTS broker_sync_log ( id INTEGER PRIMARY KEY AUTOINCREMENT, broker TEXT NOT NULL, sync_type TEXT NOT NULL, status TEXT NOT NULL, message TEXT, started_at TEXT NOT NULL, finished_at TEXT, records_synced INTEGER DEFAULT 0 );

---

## Broker Client Interface

Create an abstract broker interface:

python class BrokerClient: def authenticate(self) -> bool: ... def refresh_token_if_needed(self) -> None: ... def get_accounts(self) -> list[BrokerAccount]: ... def get_positions(self, account_id_hash: str) -> list[BrokerPosition]: ... def get_balances(self, account_id_hash: str) -> BrokerBalance: ... def get_transactions( self, account_id_hash: str, start_date: str | None = None, end_date: str | None = None, ) -> list[BrokerTransaction]: ...

Schwab implementation should conform to this interface.

---

## BrokerIntegrationAgent Responsibilities

### 1. Sync accounts

python sync_accounts()

Fetch linked brokerage accounts and store account metadata.

### 2. Sync positions

python sync_positions(account_id_hash=None)

Fetch current positions and upsert them into broker_positions.

### 3. Sync balances

python sync_balances(account_id_hash=None)

Fetch cash, settled cash, buying power, and margin buying power.

### 4. Sync transactions

python sync_transactions(start_date=None, end_date=None)

Fetch recent transactions and store normalized trade/dividend/deposit/withdrawal records.

### 5. Reconcile local portfolio

python reconcile_to_portfolio()

Use Schwab positions as source of truth and update existing local positions table.

Important behavior:

text If broker sync is enabled, Schwab positions should override manually entered positions. Manual positions should remain available only when broker sync is disabled.

---

## API Endpoints

### 1. Start Schwab OAuth

http GET /investment/broker/schwab/auth/start

Returns authorization URL.

### 2. OAuth callback

http GET /investment/broker/schwab/auth/callback

Stores tokens locally.

### 3. Sync all broker data

http POST /investment/broker/sync

Body:

json { "broker": "schwab", "sync_positions": true, "sync_balances": true, "sync_transactions": true }

### 4. Get sync status

http GET /investment/broker/status

Returns:

json { "broker": "schwab", "connected": true, "last_synced_at": "2026-05-31T16:10:00Z", "positions_count": 4, "cash_available": 1250.32 }

### 5. Get broker positions

http GET /investment/broker/positions

### 6. Reconcile broker data into portfolio

http POST /investment/broker/reconcile

Expected response:

json { "status": "completed", "positions_updated": 4, "source": "schwab" }

---

## Dashboard Additions

Add a new dashboard section:

text Broker Sync

Components:

1. Button: Connect Schwab
2. Button: Sync Now
3. Button: Reconcile to Portfolio
4. Status card:
- Connected / not connected
- Last sync time
- Number of synced positions
- Cash available
- Buying power
5. Broker holdings table:
- ticker
- quantity
- average cost
- current price
- market value
- unrealized P&L
6. Warning label:
- “Read-only mode enabled”
- “Trading disabled”

---

## Scheduler Integration

Add daily scheduled sync before daily brief generation.

Suggested order:

text 1. Sync broker positions 2. Sync balances 3. Sync recent transactions 4. Reconcile local portfolio 5. Refresh price data 6. Generate daily brief 7. Send email digest

Suggested schedule:

text Market open sync: 09:25 ET Market close sync: 16:05 ET Monthly report sync: first day of month before report

---

## Email Digest Additions

Add a small section:

text Broker Account Snapshot

Include:

text Broker: Schwab Portfolio value Cash available Buying power Daily P&L if available Unrealized P&L Last synced at

If sync fails:

text Broker sync failed. Portfolio report used last available local data.

---

## Safety Rules

### Rule 1: Read-only by default

No trade execution endpoints in Phase 1.

### Rule 2: Manual confirmation required

Even in future phases, every trade should require explicit user confirmation.

### Rule 3: No signal-to-order automation

The alpha signal engine may produce:

text watch small add hold trim manually

But it should not directly create orders.

### Rule 4: Sync failure should not break dashboard

If Schwab API fails, use last local snapshot and show warning.

### Rule 5: Never expose full account number

Only store and display hashed or masked account identifiers.

---

## Token-Saving Benefit

This integration should reduce token usage because the LLM no longer needs full portfolio text pasted into prompts.

Instead of sending:

text I own 30 QQQ at 661, 31 NVDA at 209, 15 MSFT at 424...

The system can send the LLM a compressed portfolio summary:

json { "portfolio_value": 39251.64, "cash_available": 1250.32, "positions": [ {"ticker": "QQQ", "weight": 0.50, "unrealized_return": 0.08}, {"ticker": "NVDA", "weight": 0.17, "unrealized_return": -0.02}, {"ticker": "MSFT", "weight": 0.16, "unrealized_return": 0.06}, {"ticker": "GOOGL", "weight": 0.09, "unrealized_return": 0.04} ] }

The LLM should only receive summary-level data unless detailed reasoning is required.

---

## Testing Requirements

Add tests for:

1. Schwab client token refresh logic
2. Sync positions success path
3. Sync balances success path
4. Sync transactions deduplication
5. API failure fallback
6. Local portfolio reconciliation
7. No full account number stored
8. Dashboard rendering
9. Scheduler sync before daily brief
10. Email digest shows broker snapshot
11. Read-only mode blocks trading endpoints

---

## Implementation Phases

### Phase 1: Manual mock broker client

Before using real Schwab API, implement a mock broker client with fake data.

Purpose:

text Test database schema, dashboard rendering, reconciliation, and scheduler behavior without OAuth complexity.

### Phase 2: Real Schwab OAuth

Implement Schwab OAuth and token refresh.

### Phase 3: Real position and balance sync

Fetch real holdings and cash balances.

### Phase 4: Transaction sync

Fetch trades, dividends, deposits, and withdrawals.

### Phase 5: Portfolio reconciliation

Make Schwab synced holdings the source of truth.

### Phase 6: Performance and tax reports

Use real broker transactions to improve:

text realized P&L dividend income NRA tax estimate monthly report benchmark comparison

---

## Expected Outcome

After implementation, the system should support this workflow:

text Open dashboard Click Sync Schwab Agent pulls real positions and balances Portfolio updates automatically Daily Brief uses real holdings Benchmark comparison uses real portfolio Email digest reflects actual account data LLM receives only compressed summaries

This turns the project from a manual portfolio tracker into a real local investment operating system.

---

### Step 13: Signal Backtest and Alpha Validation MVP
Goal: make news/event signals measurable instead of subjective.

Implemented backend:
- Added `SignalBacktestService` in `src/mypeice/agents/investment/signal_backtest.py`.
- Reads stored `market_events` and `event_impacts`.
- Fetches forward prices for affected tickers and benchmark ticker.
- Computes forward returns for 1D, 3D, 5D, 20D, and 60D.
- Computes benchmark-adjusted alpha versus QQQ by default.
- Stores results in `signal_backtests`.
- Aggregates summary stats by ticker, event type, and direction.
- Ranks historical signals by average alpha and alpha win rate.
- Adds small-sample and weak-signal warnings.

Implemented API:
- `POST /investment/signals/backtest`
- `GET /investment/signals/summary`
- `GET /investment/signals/ranking`

Implemented dashboard:
- Added `Signal Alpha Lab` button.
- Renders events processed, signals created, skipped signals, benchmark, average return, average alpha, alpha win rate, recommended use, and warning.

Guardrail:
- Current-day events are skipped when there is no future price data yet. This avoids fake backtests from incomplete forward windows.

Verification:
- Added `tests/test_investment_signal_backtest.py`.
- `pytest`: 47 passed.
- `ruff check .`: passed.
- `mypy src/mypeice/agents/investment src/mypeice/api src/mypeice/agents/data`: passed.
- `node --check src/mypeice/web/static/dashboard.js`: passed.
- Live API smoke test ran successfully; current stored events were skipped because they are too recent for forward returns.
- Browser verification confirmed the Signal Alpha Lab button, results table, and no horizontal overflow.

Status: completed.

---

## Item 12 — Confidence Sizing Engine

**Date**: 2026-06-07

**Motivation**: Walk-forward analysis revealed an 8.34% sizing gap (Top1 Alpha 9.26% vs Portfolio Return 0.90% in 6M/3M config). The legacy `_size_scale_from_score` function applied a linear 0.50–1.0× factor to probe_amount, which systematically under-deployed capital for high-conviction NEXTGEN tickets (scores 48–54 all got 0.50×). The new engine maps a composite confidence score to discrete multiplier bands (0×/1×/2×/4×), allowing conviction-weighted scaling up to 4× probe_amount.

**Implementation**:

New constants in `portfolio_construction.py`:
- `_RANKING_CALIBRATION`: mode-specific (lo, hi) bounds for normalising raw ranking score to 0–100 — NEXTGEN (42, 65), HYBRID (45, 78), LEGACY (50, 90).
- `_SIZING_BANDS`: threshold → (label, multiplier) — full_conviction (≥72) → 4×, standard (≥58) → 2×, probe (≥42) → 1×, blocked (0×).
- `_SIGNAL_QUALITY_BONUS`: adjustments to evidence score by signal quality string (–25 to +20 pts).

New functions:
- `_calibrate_ranking_score(raw, mode)`: normalises raw score to [0, 100] using mode-specific calibration bounds.
- `_compute_sizing_confidence(row, *, ranking_mode)`: computes composite confidence = 0.40×flow_score + 0.30×evidence_score + 0.30×ranking_calibrated. Returns dict with band, probe_multiplier, and breakdown.
- `_confidence_sized_request(row, *, ranking_mode, max_position_dollars)`: applies band multiplier to probe_amount (capped at max_active_amount). scale_candidate status bypasses band logic and uses max_active_amount with legacy factor cap.

Updated callers:
- `_requested_amount_with_cap`: accepts optional `ranking_mode`; delegates to `_confidence_sized_request` when provided, falls back to legacy `_apply_score_based_size_factor` otherwise.
- `build_active_portfolio_construction`: passes `normalized_mode` into both the `requested_budget` sum and per-row sizing. Per-row loop now calls `_confidence_sized_request` directly and attaches `sizing_info` to each `portfolio_construction` dict.
- Top-level output now includes `sizing_engine` summary with `band_distribution` and `avg_composite_confidence` across selected positions.

**Test updates** (`tests/test_portfolio_construction.py`):
- Updated `test_score_difference_scales_requested_amount_within_construction` to provide `capital_flow` and `evidence_profile` data so tickers land in different confidence bands. Assertions now verify band-level differentiation and `sizing_info` presence rather than expecting continuous linear ordering within the same band (old legacy behavior).

**Verification**:
- `pytest tests/test_portfolio_construction.py`: 11 passed.
- `pytest tests/ --ignore=tests/test_production_workflow_replay_policy.py`: 1111 passed.

**Status**: completed.

---

## Item 13 — Safe Experience Backfill + Walk-forward Workflow

**Date**: 2026-06-07

**Motivation**: The experience backfill and walk-forward flow was already working in isolation, but the real-db execution still required manual steps: make a backup, run the backfill, rebuild patterns, then run the four-window walk-forward pass. That made the safest path easy to get wrong or skip.

**Implementation**:

New shared workflow module in `experience_workflow.py`:
- `backup_sqlite_database(db_path, backup_dir=None, timestamp=None)`: copies the SQLite DB plus any `-wal` / `-shm` / `-journal` sidecars into a timestamped backup.
- `build_experience_decision(...)`: centralized conservative decision rule for the walk-forward report.
- `run_experience_backfill_and_walkforward(...)`: runs backfill, labeling-quality checks, pattern rebuild, and all four walk-forward window specs in one call.

New one-click script:
- `scripts/run_experience_backfill_and_walkforward.py`
- Defaults to a real-db run with automatic backup unless `--dry-run` or `--no-backup` is set.
- Writes four artifacts:
  - `experience_labeling_report.json`
  - `experience_patterns_rebuilt.json`
  - `ranking_mode_walkforward_after_experience_backfill.json`
  - `experience_backfill_walkforward_report.json`

Refactor:
- `scripts/run_experience_walkforward.py` now reuses `build_experience_decision(...)` from the shared workflow module so the conservative decision rule stays in one place.

Tests:
- Added `tests/test_experience_workflow.py` for backup copying and combined workflow orchestration.

**Verification**:
- `PYTHONPATH=src .venv/bin/python -m pytest tests/test_experience_workflow.py tests/test_experience_backfill.py tests/test_experience_walkforward.py -q`: 29 passed.
- `PYTHONPATH=src .venv/bin/python scripts/run_experience_backfill_and_walkforward.py --db-path /Users/simonwang/.mypeice/investment_agent.sqlite3 --output-dir /tmp/mypeice_experience_workflow_smoke`: passed on the real DB.
- Real-db smoke output confirmed:
  - backup created at `/Users/simonwang/.mypeice/investment_agent.sqlite3.backup-20260607T180044Z`
  - backfill was idempotent and skipped because the DB was already fully labeled
  - coverage remained `100.0%`
  - walk-forward recommendation remained `KEEP_LEGACY_EXPERIENCE_RESEARCH_ONLY`

**Status**: completed.
