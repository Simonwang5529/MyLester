# Lester v1 选股流程图(setup-family-first paper lane)

本图描述 `lester_v1` paper lane 从 API 调度到信号落盘的真实代码路径,已按 `scripts/phase13_schwab_shadow_live.py` 校正。

> 观察/回放语义:本 lane 不下 broker 单,仅写独立纸面账本用于与 `lester_v0` 同台赛马。

```mermaid
flowchart TD
  A["run_phase13 API 调度"] --> B["build_phase13_candidates(current_universe_path)"]
  B --> C["读 /runtime/universe/current_universe.json (pool74)"]
  C --> D["candidate_universe_builder 聚合 74 池子去重"]
  D --> E["_eligibility_fields / _universe_payload 注入元数据"]
  E --> F["eligible 预筛选 + deployment_class 映射"]
  F --> G["opportunity_state_router_overlay<br/>(命中则 signal_state=WATCH / diagnostic_only)"]
  G --> K["run_phase13_parallel_selector_accounts (L292)"]

  K --> K0["_sync_lester_v0_baseline_ledger<br/>(把 v0 基线账本拷进 lane 目录)"]
  K0 --> L{"对同一份 candidates 生成两条 lane"}
  L -->|lester_v0| LV0["_annotate_paper_account_lane<br/>(老 selector，原样标注)"]
  L -->|lester_v1| M["_setup_family_first_account_candidates (L396)"]

  %% ===== v1 真实顺序：先打分排序，再逐行用时间窗 Gate 判定 =====
  M --> O["① 遍历 candidates 打分<br/>过滤：无 ticker / family 不在 priority<br/>/ paper_trade_eligible=False / watch_only=True (L405-416)"]
  O --> P["② 排序 key = (priority, -quality, rank, ticker) (L417)"]
  P --> Q["③ top_n 截断 → selected 集合 (L418-419)"]
  Q --> RW["④ 逐行重写循环 (L424)"]

  RW --> EX{"signal_state == EXIT ?"}
  EX -->|是| EXP["原样放行(跳过选股) (L431-433)"]
  EX -->|否| N{"时间窗 Gate：run_ts >= LESTER_V1_START_AT_ET ? (L423)"}
  N -->|未到| N1["daily_selected=False<br/>initial_probe_block_reason=<br/>lester_v1_starts_2026_06_24_open (L434-439)"]
  N -->|已到| R{"ticker in selected ?"}
  R -->|是| R2["rank 重排=选中名次<br/>daily_selected=True<br/>signal_state=ACTIONABLE_SMALL_TRADE<br/>setup_family_account_selected=True (L440-450)"]
  R -->|否| R1["rank += 1000<br/>daily_selected=False<br/>block_reason=not_setup_family_account_selected (L451-458)"]

  EXP --> S["run_phase13_snapshot (per-lane, L340)"]
  N1 --> S
  R2 --> S
  R1 --> S
  LV0 --> S

  %% ===== snapshot 内部 entry/exit 层真实顺序 =====
  S --> T["抓行情 quotes + 缓存新鲜度 + 标记持仓/上次快照"]
  T --> V["_annotate_candidates_with_setup_maturity<br/>+ _apply_setup_maturity_soft_block (L565-567)"]
  V --> W["_apply_open_price_entry_filter (L572)"]
  W --> X["_apply_live_buyday_entry_engine<br/>(仅当 buyday_entry_engine 启用, L579)"]
  X --> Y["_apply_risk_off_entry_pause (L589)"]
  Y --> Z["_risk_adjusted_execution_controls (L597)<br/>※ 非候选闸：按 risk_off regime 调整 cfg/execution_gate"]
  Z --> Z2["compute_risk_off_regime_v2_shadow<br/>(diagnostic shadow, L602)"]

  Z2 --> AE["_exit_candidates_from_open_positions (L610)<br/>※ 在 entry gate 之前构建退出候选"]
  AE --> AA["apply_portfolio_execution_gate (L625)<br/>仓位/上限/风险门 → gated_candidates + gate_blocks"]
  AA --> AG["simulate_shadow_run([*exit_candidates, *gated_candidates]) (L634)<br/>※ 单次调用，买入与退出合并模拟"]

  AG --> AH{"模拟输出"}
  AH --> AI["BUY 信号 (v1 lane, 观察/回放语义)"]
  AH --> AJ["SELL 信号 (来自 exit_candidates)"]
  AI --> AK["record_execution_gate_blocks + compute_forward_outcomes<br/>写 snapshot report + artifacts"]
  AJ --> AK
  AK --> AL["每条 lane 标 paper_account_lane / metadata<br/>→ parallel_selector_accounts_report.json (L387)"]
```

## 与早期手绘图的校正点

1. **v1 lane 内 gate 顺序**:打分→排序→top_n(`O/P/Q`)永远先跑;时间窗 Gate(`started`,L423)是逐行重写循环里的判定,只决定选中行要不要 promote,不是前置闸门。未到开始时间时所有行都打 `lester_v1_starts_2026_06_24_open`。
2. **EXIT 行**在选股之前原样放行(L431-433)。
3. **scored 循环过滤**:`paper_trade_eligible=False` / `watch_only=True` 的行被剔除(L412)。
4. **`_risk_adjusted_execution_controls`(Z)不是候选闸**,只按 risk_off regime 调整 `cfg`/`execution_gate`;真正过滤候选的是 `apply_portfolio_execution_gate`(AA)。
5. **exit 候选(AE)在 entry gate(AA)之前**构建,且 `simulate_shadow_run`(L634)**只调用一次**,把 `[*exit_candidates, *gated_candidates]` 合并模拟。
