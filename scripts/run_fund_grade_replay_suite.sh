#!/usr/bin/env bash
set -euo pipefail

BASE_DATE_START="2025-01-27"
BASE_DATE_END="2026-01-26"
BENCHMARK="QQQ"
REBALANCE_DAYS=1
INITIAL_CASH=100000
MAX_POSITION_PCT=0.02
NEWS_WINDOW=3
UNIVERSE="NVDA,MSFT,GOOGL,TSLA,PLTR,AMD,AVGO,AAPL,AMZN,META,VRT,ALAB,CRDO,SMCI,RKLB,ASTS,IONQ,RGTI,QBTS,OKLO,HIMS,APP,RBRK,NU"
RECORD_DIR="tmp/fund_research_suite"
mkdir -p "$RECORD_DIR"

BASE_ARGS=(
  env
  PYTHONPATH=src
  .venv/bin/python
  scripts/run_production_workflow_replay.py
  --start-date "$BASE_DATE_START"
  --end-date "$BASE_DATE_END"
  --benchmark "$BENCHMARK"
  --rebalance-days "$REBALANCE_DAYS"
  --initial-cash "$INITIAL_CASH"
  --max-position-pct "$MAX_POSITION_PCT"
  --news-window-days "$NEWS_WINDOW"
  --max-tickers 24
  --universe "$UNIVERSE"
)

run_case() {
  local label="$1"
  shift
  local out_json="$RECORD_DIR/${label}.json"
  local log_file="$RECORD_DIR/${label}.log"

  echo "=== RUN ${label} ===" | tee -a "$log_file"
  "${BASE_ARGS[@]}" "$@" --json-out "$out_json" | tee -a "$log_file"
  local summary_json="$RECORD_DIR/${label}_summary.json"
  if jq -e 'has("layer_metrics")' "$out_json" >/dev/null; then
    jq -c --arg scenario "$label" '{
      scenario: $scenario,
      mode: (.config.mode // "single_replay"),
      start_date: .config.start_date,
      end_date: .config.end_date,
      deployment_rank_cap: .config.policy.deployment_rank_cap,
      failure_memory: .config.policy.failure_memory,
      strict_failure_memory_block: .config.policy.strict_failure_memory_block,
      exit_mode: .config.policy.exit_mode,
      risk_off_entry_filter: .config.policy.risk_off_entry_filter,
      max_position_pct: .config.max_position_pct,
      portfolio_total_return: .layer_metrics.portfolio.total_return,
      portfolio_max_drawdown: .layer_metrics.portfolio.max_drawdown,
      sharpe_daily: .layer_metrics.portfolio.sharpe_daily,
      sortino_daily: .layer_metrics.portfolio.sortino_daily,
      deployment_count: .layer_metrics.deployment.deployment_count,
      blocked_count: .layer_metrics.deployment.blocked_count,
      trade_count: .layer_metrics.deployment.trade_metrics.trade_count,
      trade_median_return: .layer_metrics.deployment.trade_metrics.median_return,
      trade_mean_return: .layer_metrics.deployment.trade_metrics.mean_return,
      trade_mean_alpha: .layer_metrics.deployment.trade_metrics.mean_alpha,
      trade_win_rate: .layer_metrics.deployment.trade_metrics.win_rate,
      hard_stop: .layer_metrics.deployment.trade_metrics.exit_trigger_counts.hard_stop,
      market_failure: .layer_metrics.deployment.trade_metrics.exit_trigger_counts.market_failure,
      time_stop: .layer_metrics.deployment.trade_metrics.exit_trigger_counts.time_stop,
      trailing_stop: .layer_metrics.deployment.trade_metrics.exit_trigger_counts.trailing_stop,
      failure_blocked_count: .layer_metrics.failure_memory_audit.blocked_count,
      failure_avg_blocked_alpha_20d: .layer_metrics.failure_memory_audit.avg_blocked_alpha_20d,
      failure_avg_alpha_saved_20d: .layer_metrics.failure_memory_audit.avg_alpha_saved_20d,
      failure_positive_save_rate_20d: .layer_metrics.failure_memory_audit.positive_save_rate_20d,
      mem_allow_count: (.layer_metrics.deployment.memory_action_audit.by_action.allow.count // 0),
      mem_allow_reduced_count: (.layer_metrics.deployment.memory_action_audit.by_action.allow_reduced.count // 0),
      mem_block_count: (.layer_metrics.deployment.memory_action_audit.by_action.block.count // 0),
      shakeout_events: .layer_metrics.shakeout_guard.event_count,
      shakeout_20d_mean_alpha: .layer_metrics.shakeout_guard.future_20d_alpha.mean_alpha
    }' "$out_json" > "$summary_json"
  else
    jq -c --arg scenario "$label" '{
      scenario: $scenario,
      mode: "walk_forward_matrix",
      start_date: .config.start_date,
      end_date: .config.end_date,
      summary: .summary,
      matrix: [ .matrix[] | {train_months: .train_months, test_months: .test_months, step_months: .step_months, window_count: .summary.window_count, positive_window_rate: .summary.positive_window_rate, mean_return: .summary.mean_return, worst_return: .summary.worst_return, worst_max_drawdown: .summary.worst_max_drawdown} ]
    }' "$out_json" > "$summary_json"
  fi
  cat "$summary_json" >> "$RECORD_DIR/summary.jsonl"
}

: > "$RECORD_DIR/summary.jsonl"

run_case "baseline_agent_v1_candidate" --profile agent_v1_candidate
run_case "candidate_no_failure_memory" --regime-calibration --risk-off-entry-filter --risk-off-downsize-multiplier 0.55 --risk-off-weak-threshold 0.45 --risk-off-allow-weak-multiplier 0.35 --deployment-rank-cap 1 --hard-stop-shakeout-guard
run_case "candidate_strict_failure" --regime-calibration --failure-memory --strict-failure-memory-block --risk-off-entry-filter --risk-off-downsize-multiplier 0.55 --risk-off-weak-threshold 0.45 --risk-off-allow-weak-multiplier 0.35 --deployment-rank-cap 1 --hard-stop-shakeout-guard
run_case "candidate_relaxed_exit" --profile agent_v1_candidate --exit-mode relaxed_engine
run_case "candidate_catastrophic_hold" --profile agent_v1_candidate --exit-mode catastrophic_hold --catastrophic-stop-pct 0.20
run_case "candidate_maxpos_015" --profile agent_v1_candidate --max-position-pct 0.015
run_case "candidate_maxpos_025" --profile agent_v1_candidate --max-position-pct 0.025
run_case "candidate_no_shakeout_guard" --profile agent_v1_candidate

run_case "walk_forward_matrix_agent_v1_candidate" --walk-forward-matrix --holdout-ratio 0.25 --profile agent_v1_candidate

jq -s 'sort_by((.portfolio_total_return // -9999999999) * -1) | .[]' "$RECORD_DIR/summary.jsonl" \
  | tee "$RECORD_DIR/summary_pretty.ndjson"

cat "$RECORD_DIR/summary_pretty.ndjson"
