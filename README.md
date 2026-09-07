# v3 TradingAgents lane

An isolated swing-horizon decision arm (2-10 day holds): **event selection → frozen fact packet → LLM committee debate → deterministic safety gate → paper execution**.

It never places a live order. What the committee produces is a decision record; fills happen against a paper ledger.

---

## The pipeline

```mermaid
flowchart TD
    AV["Alpha Vantage cache<br/>daily bars / earnings / news"] --> SEL

    subgraph S1["1. Selection — av_selector.py"]
        SEL["Two-pass detection<br/>per-ticker features → cross-sectional percentiles"]
        SEL --> FAM{"Event family"}
        FAM -->|earnings_event| C["Candidate events"]
        FAM -->|revision_shock| C
        FAM -->|news_shock| C
    end

    C --> PB

    subgraph S2["2. Fact packet — packet_builder.py"]
        PB["Deterministic CandidatePacket<br/>ATR / entry zone / stop / targets / regime<br/>a missing input becomes None, never a made-up number"]
        PB --> HASH["Frozen + input_hash"]
        HASH --> BLK{"blockers()"}
    end

    BLK -->|"PIT unverifiable<br/>missing critical field<br/>event older than 3 trading days"| DROP["Never reaches the committee<br/>blocker recorded"]
    BLK -->|empty| COM

    subgraph S3["3. Committee — vendor/tradingagents_swing"]
        COM["LangGraph state machine<br/>topology below"]
        COM --> GATE
        GATE{"SwingSafetyGate<br/>deterministic, 8 checks"}
    end

    GATE -->|BLOCK| HOLD["HOLD — fail closed<br/>the PM's text is never rewritten;<br/>both layers are recorded"]
    GATE -->|PASS| MAP

    subgraph S4["4. Mapping — swing_source.py"]
        MAP["Committee vocabulary → lane vocabulary"]
        MAP --> M1["APPROVE/MODIFY + ENTER_* → BUY at committee size"]
        MAP --> M2["STARTER + complete plan → BUY at a quarter of it"]
        MAP --> M3["EXIT → SELL"]
        MAP --> M4["WATCH / NO_TRADE / REDUCE → HOLD"]
    end

    M1 --> CAP
    M2 --> CAP
    M3 --> CAP

    subgraph S5["5. Execution — capital.py / entry_authorization.py"]
        CAP["Capacity gate<br/>cap8 / concurrent8 / single20 / gross70"]
        CAP --> WATCH["Wait for price to enter entry_low..entry_high"]
        WATCH --> REVAL{"Re-check on touch:<br/>anything materially new since decided_at?"}
    end

    REVAL -->|AUTHORIZED| FILL["Paper fill + decision log"]
    REVAL -->|CANCELLED_NEW_INFORMATION| CANCEL["No entry today;<br/>the next committee run decides afresh"]
    REVAL -->|NEWS_REVALIDATION_UNAVAILABLE| RETRY["Retry — never silently pass"]

    HOLD --> LOG["v3_decision_log.jsonl"]
    DROP --> LOG
    FILL --> LOG
    CANCEL --> LOG
```

---

## Committee topology

`vendor/tradingagents_swing/graph/setup.py`. Four analysts run in sequence; only the two that need live data carry a tool loop. Both debates run on conditional edges and can loop for several rounds.

```mermaid
flowchart TD
    START(["START"]) --> A1

    A1["Swing Technical Analyst<br/>packet-fed, no tools"] --> A2
    A2["Catalyst Analyst<br/>packet-fed, no tools"] --> A3

    A3["Positioning Analyst"] -.-> T3["tools_social<br/>StockTwits / Reddit"]
    T3 -.-> A3
    A3 --> MC3["Msg Clear Social"] --> A4

    A4["News Catalyst Analyst"] -.-> T4["tools_news<br/>live news"]
    T4 -.-> A4
    A4 --> MC4["Msg Clear News"] --> BULL

    subgraph D1["Research debate — conditional edges, multi-round"]
        BULL["Bull Researcher"] --> BEAR["Bear Researcher"]
        BEAR --> BULL
    end

    BULL --> RM
    BEAR --> RM
    RM["Research Manager"] --> TR
    TR["Swing Trader"] --> AG

    subgraph D2["Risk debate — conditional edges, multi-round"]
        AG["Aggressive Analyst"] --> CO["Conservative Analyst"]
        CO --> NE["Neutral Analyst"]
        NE --> AG
    end

    AG --> PM
    CO --> PM
    NE --> PM
    PM["Portfolio Manager"] --> SG
    SG["Swing Safety Gate<br/>deterministic, not an LLM"] --> ENDN(["END"])

    classDef deep fill:#1f2937,color:#fff,stroke:#111
    classDef det fill:#374151,color:#fff,stroke:#111
    class RM,TR,PM deep
    class SG det
```

The dark nodes run the **deep** model (Research Manager, Swing Trader, Portfolio Manager); everything else runs the **quick** model. The darkest node, the safety gate, is not a model at all.

---

## Two lines the design does not cross

**Arithmetic belongs to the deterministic layer; judgement belongs to the committee.**
Entry zone, stop, targets and `expected_reward_risk` are all derived from ATR geometry in `packet_builder.py` and `plan.py`. The committee contributes only `action`, `thesis`, `counter_thesis`, `confidence` and `evidence_ids`. Reward/risk is a computed property rather than an input field — otherwise the "RR ≥ 1.8" gate would be the model writing its own permission slip. The only way to raise RR is to move the stop or the target, and both are visible commitments the geometry validators then check.

**The gate judges completeness and hard constraints, never trade quality.**
`SwingSafetyGate` checks that required fields are present, that the packet is PIT-safe, that the geometry is coherent (stop below the entry zone's lower edge; the zone no further than 2 ATR from the close), and that the account's hard limits hold (20% single name, 15% hard stop, 3% risk per trade, 8 positions). On BLOCK it does **not** rewrite the Portfolio Manager's text — the ledger records both layers honestly, as `decision=APPROVE, gate=BLOCK(...)`.

---

## Where things live

| Stage | Path |
| --- | --- |
| Event selection | `src/v3/agents/investment/v3_tradingagents/av_selector.py` |
| Packet construction | `src/v3/agents/investment/swing/packet_builder.py` |
| Packet contract / blockers | `src/v3/agents/investment/swing/packet.py` |
| Trade plan contract | `src/v3/agents/investment/swing/plan.py` |
| Committee topology | `src/v3/vendor/tradingagents_swing/graph/setup.py` |
| Safety gate | `src/v3/vendor/tradingagents_swing/graph/safety_gate.py` |
| Decision mapping | `src/v3/agents/investment/v3_tradingagents/swing_source.py` |
| Pre-fill news revalidation | `src/v3/agents/investment/v3_tradingagents/entry_authorization.py` |
| Capacity / sizing | `src/v3/agents/investment/v3_tradingagents/capital.py` |
| Ad-hoc single-ticker run | `src/v3/agents/investment/v3_tradingagents/adhoc.py` |
| Standalone web app | `src/v3/api/v3_app.py` · `src/v3/web/v3.html` |

---

## What this branch is not

It carries `src/v3/` and nothing else. The daily runner scripts (`scripts/phase13_v3_tradingagents_*.py`), the tests, the runtime artifacts and the design docs stay in the parent repository, whose history holds files above GitHub's 100 MB limit — hence a single snapshot commit with no history.

Import paths assume `PYTHONPATH=src`, so `v3.*` imports resolve as-is.
