# Opportunity Funnel Attribution Infrastructure — Design

Date: 2026-06-10
Status: Approved (pending user spec review)
Sprint name: Opportunity Funnel Attribution Sprint (Phase A)

## Goal

把散落的筛查模块固化成一条可解释的生产筛查流水线。目标不是提高收益，而是让系统能够解释自己的决策，并回答："过去 90 天里，到底是 Discovery 在赚钱，还是 Risk 在杀死 Alpha？"

每一层都能回答：为什么进、为什么被挡、为什么进 Top3。

## Scope

**做：**
- 新建 `opportunity_pipeline` 包：orchestrator + 8 层强制契约
- Risky bucket protocol 从 `execution_qualification.py` 迁出到 risk 层
- L4 输出统一的 `PositionPolicy`；金额计算集中到 `portfolio_allocator.py`
- Equal-weight Top3 固化（1/3 权重，不做 50/30/20，不做 Top1 Only）
- Core Trace：只记录当日 universe（Core48 + Extended55 ≈ 103 只）
- Soft Continue：blocked 不终止，继续算 counterfactual rank
- 每日 Funnel Metrics（每层存活计数）
- Parity 测试保障重构语义不变

**不做（明确排除）：**
- 新因子 / 新 alpha engine
- Dashboard 页面改版（Phase B 单独立项）
- Rank-weight sizing（Phase12D 已证明 rank 有信息但不足以授权更大仓位）
- 全市场 5000 股票 trace warehouse

## Architecture

### 包结构

```text
src/mypeice/agents/investment/opportunity_pipeline/
├── contracts.py       # 8 层 frozen dataclass + PositionPolicy + ContractViolation
├── layers/
│   ├── l0_universe.py     → universe_bridge (Core48/Extended55)
│   ├── l1_discovery.py    → opportunity_tier / alpha_radar / recovery
│   ├── l2_context.py      → opportunity_adapter.build_context_payload
│   ├── l3_score.py        → unified_opportunity_contract
│   ├── l4_risk.py         → qualify_opportunity_risk + 迁入的 risky bucket protocol
│   ├── l5_execution.py    → qualify_execution（剥离 sizing 后）
│   └── l6_top3.py         → equal-weight 1/3，固定
├── portfolio_allocator.py # 唯一的金额计算点，消费 PositionPolicy
├── runner.py          # run_daily_funnel(as_of)：L0→L6 顺序执行
└── snapshot.py        # 每日 funnel 快照 + Core Trace + Funnel Metrics 落盘
```

### 数据流

```text
scheduler → runner → snapshot → shadow_live 记录 → data/dashboard_v2/decision_funnel.json
```

Layer 7 (Shadow Live) 不新建，复用现有 `shadow_live/`（realtime_signal_logger、
forward_outcome_tracker）。runner 把 Top3 / ACTIONABLE / ADD_ALLOWED 喂给它，
forward outcome（1D/3D forward、MAE、MFE）由现有 tracker 记录。

## Layer Contracts

核心规则：**跨层只能传契约 dataclass，不传原始 dict**。旧模块内部可以算任何东西，
但 adapter 提取进契约时，只有白名单字段能过界。

| 层 | 允许输出 | 禁止输出 |
|---|---|---|
| L0 Universe | ticker, universe ∈ {CORE, EXTENDED}, source | — |
| L1 Discovery | state ∈ {IGNORE, WATCH, TRADE_CANDIDATE, ACTIONABLE_SMALL_TRADE}, signal_sources | 任何 sizing/amount |
| L2 Context | stance ∈ {SUPPORT, NEUTRAL, CONTRADICT}, evidence | rank、tier 提升、sizing |
| L3 Score | 分项分 (momentum/rs/flow/liquidity/vol_penalty), composite, rank | risk_bucket、sizing |
| L4 Risk | PositionPolicy, blocked, block_reason | rank、score |
| L5 Execution | status ∈ {WATCH_ONLY, ACTIONABLE, ADD_ALLOWED}, reasons | planned_amount 等一切金额 |
| L6 Top3 | top3 [(ticker, rank, weight=1/3)] | 任何非等权权重 |

语义约束：
- L2 只能 Support/Neutral/Contradict，不能提升仓位或直接送进 Top3。
- L4 的判定域：normal / very_high_volatility / small_cap / very_high_volatility_small_cap。
- L5 只回答"能不能做"。ADD_ALLOWED ≠ 立即加仓，只表示观察通过。
- L6 固定 equal weight，CORE universe 才有 Top3 / ACTIONABLE / paper trade 资格；
  EXTENDED 只允许 WATCH / promotion candidate / coverage audit。

强制手段：
1. frozen dataclass 没有越界字段，物理上放不进去
2. adapter 内显式断言（如 L4 不接受 score 写回）
3. 契约测试覆盖每条红线：构造越界 payload，断言 `ContractViolation`

### PositionPolicy（修改 1）

```python
@dataclass(frozen=True)
class PositionPolicy:
    initial_tranche_multiplier: float
    same_day_add_allowed: bool
    risk_bucket: str
```

- L4 输出 PositionPolicy；Shadow / Paper / Live 统一消费它
- 金额计算只发生在 `portfolio_allocator.py` 一处
- 禁止 paper_execution_simulator 或任何下游系统自行重算 sizing，
  否则回测/shadow/实盘三套仓位迟早对不上

### Soft Continue + Counterfactual（修改 2）

Blocked ≠ Stop。某层 block 后流水线继续跑完 L5/L6 的计算路径，但：

```json
{
  "ticker": "NVDA",
  "score": 92,
  "rank_counterfactual": 1,
  "blocked": true,
  "blocked_by": "L4_RISK:earnings_risk",
  "eligible_for_top3": false
}
```

- `eligible_for_top3: false` 保证 blocked 股票绝不进入真实 Top3
- `rank_counterfactual` 记录"如果不挡它会排第几"
- Soft continue 覆盖所有层的拦截：L1 的 IGNORE/WATCH、L4 的 risk block、
  L5 的 WATCH_ONLY 同等处理——universe 内 103 只全部跑完整条流水线，
  只是 `eligible_for_top3` 不同
- 支撑未来的 Counterfactual Audit：Risk 挡掉的股票未来 3 天收益多少？
  Execution 挡掉的呢？——即"风险层在创造价值还是扼杀 alpha"

### Funnel Metrics（修改 3）

每日快照内置每层存活计数：

```json
{
  "L0": 103, "L1": 54, "L2": 54, "L3": 54,
  "L4": 29, "L5": 17, "L6": 3
}
```

用途：Funnel Drift Monitor。半年后最先出问题的通常不是 alpha，
而是某层突然全挡或突然全放。此计数为后续 drift 告警提供数据基础
（告警逻辑本身不在本期范围）。

## Risk 迁出

- `execution_qualification._risk_protocol_fields`、`_resolve_risk_bucket`、
  `RISKY_BUCKET_FOLLOWTHROUGH_PROTOCOL` 常量迁入 risk 层
  （`risk_qualification.py` / `l4_risk.py`）
- `qualify_execution` 改为从 risk_output 读取 PositionPolicy 字段，
  自己只判定 WATCH_ONLY / ACTIONABLE / ADD_ALLOWED
- 同步更新现有调用方：`shadow_live/candidates.py`、
  `shadow_live/paper_execution_simulator.py`、`layered_opportunity_shadow.py`

## DecisionRecord / Core Trace

每条记录：

```json
{
  "ticker": "MRVL",
  "as_of": "2026-06-10",
  "layer": "L4_RISK",
  "verdict": "PASS",
  "reasons": ["risk_bucket=very_high_volatility"],
  "blocked_by": null
}
```

- 只记录当日 universe 内 ~103 只，不做全市场 warehouse
- 每只股票每层一条；soft continue 下 blocked 股票仍有完整 8 层记录
- 落盘：
  - `runtime/funnel/YYYY-MM-DD/decision_trace.json` — 全量逐层记录
  - `runtime/funnel/YYYY-MM-DD/funnel_summary.json` — Funnel Metrics +
    Top3 + blocked 明细 + counterfactual 字段
  - `data/dashboard_v2/decision_funnel.json` — 从 summary 生成，
    schema 向后兼容扩展

## Runner 与失败处理

- `run_daily_funnel(as_of)` 由 scheduler 在现有 shadow 流程位置调用
- 某层抛异常：快照标记 `degraded: true` + 失败层名，**不输出 Top3**
  （宁可空仓不输出半成品），System Health 可见
- 单 ticker 数据缺失不影响其他 ticker，记为该 ticker 的 `DATA_MISSING` verdict

## Testing

- 契约测试：每条红线一个用例（越界字段 → ContractViolation）
- 各 layer adapter 单测：fixture payload 进、契约 dataclass 出
- PositionPolicy 单一消费点测试：portfolio_allocator 是唯一金额出口
- Counterfactual 测试：blocked ticker 仍产出 rank_counterfactual，
  且绝不进入 Top3
- **Parity 测试**（重构安全网）：同一份输入分别跑旧链路
  （layered_opportunity_shadow）和新 runner，断言 Top3 与 ACTIONABLE
  集合一致
- Risk 迁出后 `execution_qualification` 现有测试全部保持绿

## Phase B（另立项，不在本期）

四框 dashboard 改版：System Health / Current Top3 / Actionability /
Forward Validation，读 funnel 快照数据。
