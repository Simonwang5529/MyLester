# v3 TradingAgents lane

一条独立的波段（2-10 日持有）决策臂：**事件选股 → 冻结事实包 → LLM 委员会辩论 → 确定性安全闸 → 纸面执行**。

不自动下单。委员会的输出是决策记录，成交发生在纸面账本上。

---

## 主流程

```mermaid
flowchart TD
    AV["Alpha Vantage 日线 / 财报 / 新闻缓存"] --> SEL

    subgraph S1["1. 选股 — av_selector.py"]
        SEL["两遍检测<br/>per-ticker 特征 → 横截面百分位"]
        SEL --> FAM{"事件族"}
        FAM -->|earnings_event| C["候选事件"]
        FAM -->|revision_shock| C
        FAM -->|news_shock| C
    end

    C --> PB

    subgraph S2["2. 事实包 — packet_builder.py"]
        PB["确定性构造 CandidatePacket<br/>ATR / 区间 / 止损 / 目标 / regime<br/>缺失即 None，绝不编造"]
        PB --> HASH["冻结 + input_hash"]
        HASH --> BLK{"blockers()"}
    end

    BLK -->|"PIT 不可验证<br/>缺关键字段<br/>事件过龄超过 3 交易日"| DROP["不进委员会<br/>阻断原因入账"]
    BLK -->|清空| COM

    subgraph S3["3. 委员会 — vendor/tradingagents_swing"]
        COM["LangGraph 状态机<br/>见下方拓扑图"]
        COM --> GATE
        GATE{"SwingSafetyGate<br/>确定性 8 项检查"}
    end

    GATE -->|BLOCK| HOLD["HOLD — fail closed<br/>不改写 PM 原文，两层都入账"]
    GATE -->|PASS| MAP

    subgraph S4["4. 映射 — swing_source.py"]
        MAP["委员会词汇 → 车道词汇"]
        MAP --> M1["APPROVE/MODIFY + ENTER_* → BUY 全仓位"]
        MAP --> M2["STARTER + 完整计划 → BUY 四分之一仓"]
        MAP --> M3["EXIT → SELL"]
        MAP --> M4["WATCH / NO_TRADE / REDUCE → HOLD"]
    end

    M1 --> CAP
    M2 --> CAP
    M3 --> CAP

    subgraph S5["5. 执行 — capital.py / entry_authorization.py"]
        CAP["容量闸<br/>cap8 / concurrent8 / single20 / gross70"]
        CAP --> WATCH["区间等待价格进入 entry_low..entry_high"]
        WATCH --> REVAL{"触价时复核<br/>自 decided_at 起有无实质新信息"}
    end

    REVAL -->|AUTHORIZED| FILL["纸面成交 + 决策日志"]
    REVAL -->|CANCELLED_NEW_INFORMATION| CANCEL["今日不入场<br/>下一次委员会重判"]
    REVAL -->|NEWS_REVALIDATION_UNAVAILABLE| RETRY["重试，不静默放行"]

    HOLD --> LOG["v3_decision_log.jsonl"]
    DROP --> LOG
    FILL --> LOG
    CANCEL --> LOG
```

---

## 委员会内部拓扑

`vendor/tradingagents_swing/graph/setup.py`。四个分析师串行，只有需要活数据的两个带工具循环；辩论节点走条件边，可来回多轮。

```mermaid
flowchart TD
    START(["START"]) --> A1

    A1["Swing Technical Analyst<br/>packet-fed，无工具"] --> A2
    A2["Catalyst Analyst<br/>packet-fed，无工具"] --> A3

    A3["Positioning Analyst"] -.-> T3["tools_social<br/>StockTwits / Reddit"]
    T3 -.-> A3
    A3 --> MC3["Msg Clear Social"] --> A4

    A4["News Catalyst Analyst"] -.-> T4["tools_news<br/>活新闻"]
    T4 -.-> A4
    A4 --> MC4["Msg Clear News"] --> BULL

    subgraph D1["多空辩论 — 条件边，可多轮"]
        BULL["Bull Researcher"] --> BEAR["Bear Researcher"]
        BEAR --> BULL
    end

    BULL --> RM
    BEAR --> RM
    RM["Research Manager"] --> TR
    TR["Swing Trader"] --> AG

    subgraph D2["风险辩论 — 条件边，可多轮"]
        AG["Aggressive Analyst"] --> CO["Conservative Analyst"]
        CO --> NE["Neutral Analyst"]
        NE --> AG
    end

    AG --> PM
    CO --> PM
    NE --> PM
    PM["Portfolio Manager"] --> SG
    SG["Swing Safety Gate<br/>确定性，非 LLM"] --> ENDN(["END"])

    classDef deep fill:#1f2937,color:#fff,stroke:#111
    classDef det fill:#374151,color:#fff,stroke:#111
    class RM,TR,PM deep
    class SG det
```

深色节点用 **deep 模型**（Research Manager / Swing Trader / Portfolio Manager），其余全部用 **quick 模型**。最深色的 Safety Gate 不是 LLM。

---

## 两条不可越界的分工

**数字归确定性层，判断归委员会。**
入场区间、止损、目标、`expected_reward_risk` 全部由 `packet_builder.py` 和 `plan.py` 从 ATR 几何算出。委员会只贡献 `action` / `thesis` / `counter_thesis` / `confidence` / `evidence_ids`。RR 是计算属性而非输入字段——否则 "RR ≥ 1.8" 这道闸就是模型给自己开许可证。

**闸只判完整性与硬约束，不判交易好坏。**
`SwingSafetyGate` 检查字段完整、PIT 安全、几何自洽（止损须低于入场区间下沿、入场区间不得远于 2 ATR）、账户硬限（单票 20% / 硬止损 15% / 单笔风险 3% / 最多 8 仓）。BLOCK 时**不改写** Portfolio Manager 的原文，账本同时记录 `decision=APPROVE, gate=BLOCK(...)`。

---

## 关键文件

| 环节 | 路径 |
| --- | --- |
| 事件选股 | `src/v3/agents/investment/v3_tradingagents/av_selector.py` |
| 事实包构造 | `src/v3/agents/investment/swing/packet_builder.py` |
| 事实包契约 / blockers | `src/v3/agents/investment/swing/packet.py` |
| 交易计划契约 | `src/v3/agents/investment/swing/plan.py` |
| 委员会拓扑 | `src/v3/vendor/tradingagents_swing/graph/setup.py` |
| 安全闸 | `src/v3/vendor/tradingagents_swing/graph/safety_gate.py` |
| 决策映射 | `src/v3/agents/investment/v3_tradingagents/swing_source.py` |
| 成交前新信息复核 | `src/v3/agents/investment/v3_tradingagents/entry_authorization.py` |
| 容量 / 仓位 | `src/v3/agents/investment/v3_tradingagents/capital.py` |
| 单票即席分析 | `src/v3/agents/investment/v3_tradingagents/adhoc.py` |
| 独立 Web 应用 | `src/v3/api/v3_app.py` · `src/v3/web/v3.html` |

---

## 这个分支不含什么

只有 `src/v3/`。母仓库里的每日调度脚本（`scripts/phase13_v3_tradingagents_*.py`）、测试、runtime 生成物、设计文档都不在这里；母仓库历史带有超过 GitHub 100MB 上限的产物，所以这是一个无历史的快照提交。

导入路径按 `PYTHONPATH=src` 组织，`v3.*` 可直接导入。
