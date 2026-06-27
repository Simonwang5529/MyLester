# Lester Engine External Research - 2026-06-17

This note maps the corrected Lester Engine flow to outside projects, papers, and GitHub repos that are useful for improving or correcting each major subsystem. The practical filter is: borrow contracts, validation ideas, and audit patterns; do not rewrite MYPEICE around a full external trading engine unless replay evidence says the current local path is the bottleneck.

## Executive Take

The strongest external pattern is not "better stock picker first." It is **research-to-paper/live parity**: one stable decision contract, deterministic replay, durable event logs, and explicit risk/protection layers.

Highest-value ideas to import:

1. Add a weight/intent contract between selector, portfolio gate, and paper execution, inspired by FinRL-X's weight-centric interface.
2. Make scheduler behavior explicit: max concurrent job instances, coalescing, misfire reporting, and heartbeat freshness.
3. Add Freqtrade-style protections: cooldown, stoploss guard, max-drawdown guard, and low-profit/weak-candidate lockouts.
4. Move paper execution artifacts toward event-sourced logs: quote event, signal event, gate event, paper fill, ledger mutation, report snapshot.
5. Add experiment/run tracking for replay variants: parameters, git SHA, artifact paths, metrics, and promotion verdict.

## 1. Daily Selector / Opportunity Supply

Current local contract:
- `latest_daily_selector_artifact.json` contains the larger candidate pool and stored rows.
- The selector lock is not simply Top3; it is daily scan Top3 plus retained 3-trading-day symbols.
- Prior repo evidence says fine-grained Opportunity ranking is weak; treat ranking as a coarse filter unless same-pipeline replay proves otherwise.

External references:
- [Microsoft Qlib](https://github.com/microsoft/qlib) is an AI-oriented quant research platform for exploring ideas through production-style quant workflows.
- [FinRL-X GitHub](https://github.com/AI4Finance-Foundation/FinRL-Trading) and [FinRL-X paper](https://arxiv.org/html/2603.21330v1) emphasize a modular pipeline with stock selection, allocation, timing, and risk overlay under one execution-consistent interface.
- [OpenBB](https://github.com/OpenBB-finance/OpenBB) is useful as a data integration pattern: connect once, consume in Python, dashboards, REST, and agent surfaces.

What to borrow:
- Split selector output into `candidate_set`, `selection_reason`, `candidate_window`, and `target_intent`.
- Add a stable `decision_contract_version` to selector artifacts.
- Promote selector changes only by same-pipeline replay, selected-vs-rejected analysis, and start-date sensitivity.

Correction to our current mental model:
- Do not keep optimizing selector score as if it is a trustworthy total ordering. The external systems that scale well separate selection from allocation/timing/risk.

Candidate GitHub to inspect:
- `microsoft/qlib`: feature pipelines, dataset handlers, experiment workflow.
- `AI4Finance-Foundation/FinRL-Trading`: module boundaries and target-weight interface.
- `OpenBB-finance/OpenBB`: data provider abstractions.

## 2. Snapshot Trigger / Scheduler / API Boundary

Current local contract:
- Manual/scheduled run is `POST /investment/shadow-live/phase13/run`.
- Quote refresh is separate.
- The system must remain paper-only and Schwab market-data-only unless manually confirmed.

External references:
- [APScheduler GitHub](https://github.com/agronholm/apscheduler) describes a Python scheduler/job queue that can scale from trivial single-process jobs to shared-store workers.
- [APScheduler user guide](https://apscheduler.readthedocs.io/en/3.x/userguide.html) explicitly covers max concurrent job instances, misfires, and coalescing.

What to borrow:
- Add explicit scheduler metadata to every snapshot: `scheduled_for`, `started_at`, `finished_at`, `trigger_source`, `job_instance_id`, `misfire_state`, `coalesced`.
- Enforce no overlapping decision job instances.
- Add a dashboard lane for "last decision pass freshness" and "last quote refresh freshness" separately.

Correction:
- A 30m snapshot label is not enough. The operational contract needs missed-run behavior and no-overlap guarantees, especially if broker/API latency grows.

Candidate GitHub to inspect:
- `agronholm/apscheduler`: persistent job stores and execution policy.

## 3. Runtime Inputs: Market Data, Ledger, Filings, News

Current local contract:
- Schwab quotes feed current bid/ask/last/mark/open.
- `shadow_positions.json` is the open-position ledger.
- Current code enforces market-data-only Schwab access.

External references:
- [Schwab Developer Portal](https://developer.schwab.com/products/trader-api--individual) remains the primary official source for Trader API capabilities.
- [Alpaca-py](https://alpaca.markets/sdks/python/) is not a Schwab replacement, but its docs cleanly separate market data, paper trading, and trading APIs.
- [sec-edgar-downloader](https://github.com/jadchaar/sec-edgar-downloader) supports ticker/CIK-based SEC filing downloads and can pull specific forms such as 8-K.
- [OpenBB](https://github.com/OpenBB-finance/OpenBB) is useful for provider-normalization ideas.

What to borrow:
- Treat every quote batch as a persisted input snapshot with provider, request ids, quote time, received time, and freshness.
- Keep ledger mutations separate from raw quote snapshots.
- For news/filings, favor SEC EDGAR and source-preserved RSS/news records over opaque summarization.

Correction:
- `shadow_positions.json` is okay as a small paper ledger, but it should not be the only audit source. Keep immutable event rows so ledger state can be rebuilt.

Candidate GitHub to inspect:
- `jadchaar/sec-edgar-downloader`
- `OpenBB-finance/OpenBB`
- `alpacahq/alpaca-py` as a paper-trading interface reference, not as a broker migration target.

## 4. Open-Position Exit Review

Current local contract:
- Exit review runs before new entries.
- Rules include hard stop, thesis invalidation, market failure, profit protection/trailing, and 21d time stop.

External references:
- [Freqtrade protections](https://www.freqtrade.io/en/2021.9/includes/protections/) include stoploss guard, max drawdown, low-profit pair locks, and cooldown periods.
- [Freqtrade advanced stoploss docs](https://www.freqtrade.io/en/2021.8/strategy-advanced/) cover time-based, pair-specific, stepped, and trailing stop logic, with monotonic stop behavior.
- [Backtrader](https://www.backtrader.com/) is useful for order/strategy/analyzer concepts but is less directly aligned with the current paper-only workflow.

What to borrow:
- Add explicit exit precedence documentation and tests: hard stop before thesis before market failure before profit/time/trailing.
- Add a monotonic stop rule: profit-raised stops should not move backward unless explicitly reset by a rule.
- Add "exit decision replay trace" that records the evaluated evidence and why each higher-priority exit did not fire.

Correction:
- A single time-stop label hides important behavior. It should say: time stop sells if return is not enough; otherwise trims. This matters for replay interpretation.

Candidate GitHub to inspect:
- `freqtrade/freqtrade`: protections and stoploss semantics.
- `mementum/backtrader`: analyzers/order lifecycle ideas.

## 5. New-Entry Filters, Risk-Off, Portfolio Gate

Current local contract:
- Setup maturity is observation-only but can soft-block insufficient data and stage-4 decline.
- Open-price filter requires current mark above the day's open when open price is available.
- VWAP-only buyday engine requires intraday close above VWAP.
- Long-term QQQ 200DMA risk-off pauses entries; short-term risk-off reduces size/buys; warning alone does not pause.
- Execution gate targets 1 new buy/day, cap3, max gross 45%, but simulator still applies duplicate/session/quote checks.

External references:
- [FinRL-X](https://arxiv.org/html/2603.21330v1) separates stock selection, allocation, timing adjustment, and portfolio-level risk overlay.
- [PyPortfolioOpt](https://github.com/PyPortfolio/PyPortfolioOpt) provides efficient frontier, Black-Litterman, shrinkage, and HRP allocation primitives.
- [Riskfolio-Lib](https://github.com/dcajasn/Riskfolio-Lib) provides risk-centric portfolio optimization on Pandas/CVXPY.
- [skfolio](https://github.com/skfolio/skfolio) is especially relevant because it highlights cross-validation, stress testing, and leakage/overfitting risk in portfolio models.

What to borrow:
- Express each candidate as a desired target weight or target-notional intent after entry filters.
- Add a portfolio guard report: current gross, projected gross, concentration, cash buffer, symbol cooldown, same-day duplicate, and risk-off mode.
- Add protection rules beyond QQQ: repeated stopouts, max drawdown in paper ledger, and low-profit ticker cooldown.

Correction:
- `max_concurrent=3` should not be narrated as the only hard execution constraint. It is one portfolio target/guard among quote freshness, session, duplicate-open, cooldown, rank/cluster permissions, and simulator eligibility.

Candidate GitHub to inspect:
- `PyPortfolio/PyPortfolioOpt`
- `dcajasn/Riskfolio-Lib`
- `skfolio/skfolio`
- `freqtrade/freqtrade`

## 6. Paper Execution, Fill Simulation, Ledger Mutation

Current local contract:
- `simulate_shadow_run()` logs all candidates, creates paper BUY/SELL rows, and mutates the shadow ledger.
- BUY fill is ask plus slippage; SELL fill is bid minus slippage.
- No real order is sent.

External references:
- [NautilusTrader](https://nautilustrader.io/) is the strongest architecture reference here: event-driven core, research-to-live parity, deterministic replay, durable event logs.
- [QuantConnect Lean](https://github.com/quantconnect/lean) is a mature open-source engine covering backtesting and live algorithm deployment across markets.
- [FinRL-X](https://github.com/AI4Finance-Foundation/FinRL-Trading) uses deployment-consistent paper/live execution concepts with broker integration and pre-trade risk checks.

What to borrow:
- Introduce event types: `QuoteSnapshot`, `CandidateSnapshot`, `GateDecision`, `PaperFill`, `LedgerMutation`, `ExitReview`, `DailyReport`.
- Make each paper fill reconstructible from a quote event and decision event.
- Track slippage model version and quote side used for every fill.

Correction:
- JSONL append is useful, but the system should converge toward event replay, not just latest-state JSON. Otherwise future disagreements about why a trade existed will be harder than necessary.

Candidate GitHub to inspect:
- `nautechsystems/nautilus_trader`
- `quantconnect/lean`
- `AI4Finance-Foundation/FinRL-Trading`

## 7. Outputs, Dashboard, Audit, Human Decision

Current local contract:
- Dashboard reads `GET /investment/shadow-live/phase13/report`.
- Human decision is required for any real Schwab order.
- Outputs include signal ledger, paper trades, positions, and daily report.

External references:
- [QuantStats](https://github.com/ranaroussi/quantstats) generates portfolio risk/performance metrics, plots, and reports.
- [MLflow Tracking](https://mlflow.org/docs/latest/ml/tracking/) logs parameters, code versions, metrics, and artifacts for experiment runs.
- [OpenTelemetry](https://opentelemetry.io/) provides traces, metrics, and logs with shared context.

What to borrow:
- Add a replay/run registry: parameters, git SHA, input artifact hashes, output artifact paths, metrics, verdict.
- Add a dashboard "why not trade" table grouped by blocker.
- Add correlation ids across FastAPI request, selector artifact, quote batch, simulator run, ledger mutation, and dashboard report.
- Add QuantStats-style tear sheets for paper strategy performance, but keep them subordinate to same-pipeline replay evidence.

Correction:
- Dashboard should not just display current recommendations. It should expose freshness, blocker attribution, replay provenance, and whether the current evidence is same-pipeline replay, shadow-live, or static inspection.

Candidate GitHub to inspect:
- `ranaroussi/quantstats`
- `mlflow/mlflow`
- `open-telemetry/opentelemetry-python`

## Prioritized Backlog

### P0 - Correctness / Audit

1. Add immutable event log next to current JSONL files.
2. Add scheduler freshness/misfire/no-overlap metadata.
3. Add exit precedence trace and tests.
4. Add selector artifact contract version and selected-vs-retained fields in dashboard.

### P1 - Risk / Portfolio

1. Add Freqtrade-style protections: cooldown, stoploss guard, max paper drawdown guard.
2. Add target-weight or target-notional interface between candidate and portfolio gate.
3. Add gross/concentration/cash projection to every blocked/allowed gate row.

### P2 - Research Velocity

1. Add MLflow-like local run registry for replay variants.
2. Add QuantStats tear sheet generation for paper ledger.
3. Add SEC EDGAR ingestion for 8-K/Form 4/source events, with URL/timestamp provenance.

## What Not To Do Yet

- Do not migrate the whole engine to Lean/NautilusTrader now. They are valuable references, but a rewrite would likely cost more than targeted imports of event logs, replay contracts, and risk guards.
- Do not use RL/LLM frameworks to replace the selector until same-pipeline replay shows the current bottleneck is actually ranking model quality rather than allocation, entry timing, exit logic, or slot arbitration.
- Do not connect live order endpoints while the paper/shadow audit surface is still evolving.
