# Lineage Audit: future_*_alpha and pnl

Generated: 2026-06-08T02:11:20Z

## Executive Verdict
- **Strict field-surface check:** `FAIL_WITH_EXPLAINED_EXCEPTIONS`
- **Decision-formula safety check:** `PASS`
- Source artifact: [lineage_readwrite_audit_2026-06-08.json](/Users/simonwang/Desktop/MYPEICE/lineage_readwrite_audit_2026-06-08.json)

## 1) Exact read/write map for target fields

### field: `future_5d_alpha`
- Reads/Writes found mostly in:
  - `scripts/run_production_workflow_replay.py` (audit/shadow/memory sync paths)
  - `src/mypeice/agents/investment/experience_replay.py` (pattern/outcome persistence)
- No reads in:
  - `src/mypeice/agents/investment/portfolio_construction.py`
  - scoring math in `src/mypeice/agents/investment/weekly_plan.py`
  - deployment execution decision branches that gate/size/deploy in `scripts/run_production_workflow_replay.py`

### field: `future_10d_alpha`
- Same as `future_5d_alpha`: same module distribution.

### field: `future_20d_alpha`
- Same as `future_10d_alpha`.
- **Only notable ranking-path reads:**
  - `scripts/run_production_workflow_replay.py:1663` and `:1676` inside `_enrich_replay_ranking_row` while populating
    - `row["experience_replay_probe"]["future_20d_alpha"]`
    - `row["pattern_expectation"]["future_20d_alpha"]`
  - These are metadata/audit fields, not part of score/size/deploy formulas.

### field: `pnl`
- Read only in post-trade attribution/reporting functions:
  - `_contribution_analysis`, `_trade_attribution_analysis`, `print_report`
- Writes occur when constructing trade rows during execution close path.
- Not used in ranking/size/deploy logic.

## 2) Why this is safe for decision formulas
- Ranking formula path: `_score_opportunities_for_day` -> `_apply_replay_ranking_mode` -> `_enrich_replay_ranking_row` -> `_ranking_payload_for_mode`.
- In formula inputs, ranking uses:
  - `active_factor_values`
  - `capital_flow`, `evidence_profile`, memory gate results (`failure_memory_gate`, `active_ranking_score`, `active_ranking_score_replay_delta`, pattern confidence/score)
  - **not** `future_*_alpha` or `pnl`.
- Sizing/deployment/execution paths in `portfolio_construction.py`, `_apply_portfolio_replay_day`, and execution close block do not read future_alpha/pnl as decision inputs; `pnl` is only generated after close.

## 3) Indirect channel (important)
- `future_*_alpha` is still used to build/update experience memory:
  - `_apply_portfolio_replay_day` appends `memory_interventions` with future_* fields when enabled.
  - `_sync_experience_patterns_for_day`/`_record_experience_pattern` update pattern stats.
  - `_enrich_replay_ranking_row` uses pattern confidence/averages (metadata) to compute replay score deltas.
- So there is an **indirect effect** path through memory, but not direct formula reads.

## 4) Randomized-label replay (6M) investigation
- Baseline: `shuffle_control_replay_6m.json`
- Shuffled: `shuffle_test_replay_6m.json`

Observed counts:
- `scorecard_rows`: 2976/2976
- `deployments`: 75/75
- `trades`: 70/70
- `portfolio_curve`: 124/124

Why alpha stays identical:
- All rows maintain same count/order and same key fields.
- Row-level deltas are almost entirely in `future_*_alpha` + `future_return`.
- `score` / `ranking_score` / `final_ranking_score` / `active_ranking_score` largely unchanged.
- Trade list fields are identical except tiny floating point variance in one `benchmark_return` (same execution path).
- `portfolio_curve` diff count: 0

Reasonable interpretation:
- Randomizing labels changed only labeled-outcome fields and had negligible effect on ranking gates/sizing gates/deployment, so returns were expectedly stable.

## 5) Root-cause hypothesis for future-label identity
- In replay loop, label shuffle is applied after scoring and before ranking enrichment:
  1) `_score_opportunities_for_day`
  2) `_append_future_label_fields` (if enabled)
  3) `_apply_replay_ranking_mode`
- Because active scoring and sizing is mostly anchored in non-label features and hard gates, label contamination does not materially propagate unless memory-dependent learning path is active and sensitive enough.
