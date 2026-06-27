# Opportunity Funnel Attribution Infrastructure Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把散落的筛查模块固化成一条 8 层强制契约的生产筛查流水线（opportunity_pipeline），每只 universe 股票每层产出 DecisionRecord，支持 counterfactual rank 与每日 Funnel Metrics。

**Architecture:** 新包 `src/mypeice/agents/investment/opportunity_pipeline/` 内含 contracts（frozen dataclass + ContractViolation）、layer adapters、runner、snapshot、portfolio_allocator。runner 调用现有 `layered_opportunity_shadow.build_shadow_pipeline_snapshot` 取得逐层 payload，再在契约边界提取白名单字段、生成 trace/metrics/Top3。Risky bucket protocol 从 `execution_qualification.py` 迁入 `risk_qualification.py`。生产入口 `src/mypeice/api/main.py:4277` 切换到 runner。

**Tech Stack:** Python 3 (dataclasses, pathlib, json), pytest。无新第三方依赖。

**Spec:** `docs/superpowers/specs/2026-06-10-opportunity-funnel-attribution-design.md`

**关键背景（实现者必读）：**
- 现有逐层链路在 `src/mypeice/agents/investment/layered_opportunity_shadow.py`：`build_shadow_pipeline_snapshot` 返回 `{"candidates": [{ticker, discovery_payload, context_payload, unified_score_payload, risk_qualification_payload, execution_qualification_payload, decision_provenance}], ...}`。
- Universe payload 在 `runtime/universe/current_universe.json`，由 `universe_bridge.py` 生成；每行有 `ticker`、`universe_tier`（"CORE"/"EXTENDED"）、`source`、`actionable_eligible`、`paper_trade_eligible`。
- Risky bucket 逻辑当前在 `execution_qualification.py` 的 `_risk_protocol_fields`（行 299-371）及辅助函数 `_normalized_bucket`、`_market_cap_bucket_from_sector`、`_volatility_bucket_from_score`。
- L1 状态语义沿用 `risk_qualification_payload["short_horizon_state"]`（取值 IGNORE/WATCH/TRADE_CANDIDATE/ACTIONABLE_SMALL_TRADE，定义见 `opportunity_tier.py:17-20`）。它在旧代码中由 tier 解析产生（计算上依赖 score）；本期契约只约束**跨层输出字段**，不重排内部计算顺序。
- 运行测试统一用：`python3 -m pytest <file> -v`（仓库根目录）。

---

## File Structure

```text
src/mypeice/agents/investment/opportunity_pipeline/
├── __init__.py            # 空
├── contracts.py           # Task 1
├── portfolio_allocator.py # Task 3
├── layers.py              # Task 4-6（单文件放 7 个提取函数，每个 <40 行，无需拆目录）
├── runner.py              # Task 7
└── snapshot.py            # Task 8

src/mypeice/agents/investment/risk_qualification.py   # Task 2 迁入 protocol
src/mypeice/agents/investment/execution_qualification.py  # Task 2 改为委托
src/mypeice/api/main.py                                # Task 10 切换入口

tests/opportunity_pipeline_fixtures.py        # 共享 fixture（Task 1 创建）
tests/test_opportunity_pipeline_contracts.py  # Task 1
tests/test_risk_position_policy.py            # Task 2
tests/test_portfolio_allocator.py             # Task 3
tests/test_opportunity_pipeline_layers.py     # Task 4-6
tests/test_opportunity_pipeline_runner.py     # Task 7-8
tests/test_opportunity_pipeline_parity.py     # Task 9
```

---

### Task 1: contracts.py — 8 层契约 dataclass

**Files:**
- Create: `src/mypeice/agents/investment/opportunity_pipeline/__init__.py`（空文件）
- Create: `src/mypeice/agents/investment/opportunity_pipeline/contracts.py`
- Create: `tests/opportunity_pipeline_fixtures.py`
- Test: `tests/test_opportunity_pipeline_contracts.py`

- [ ] **Step 1: 创建共享 fixture 模块**

`tests/opportunity_pipeline_fixtures.py`——从 `tests/test_layered_opportunity_shadow.py:12-62` 复制 OpportunityEvidence 构造并参数化：

```python
from __future__ import annotations

from typing import Any

from mypeice.agents.investment.opportunity_evidence import CandidateSource, OpportunityEvidence


def make_evidence(ticker: str = "PLTR", **overrides: Any) -> OpportunityEvidence:
    kwargs: dict[str, Any] = dict(
        ticker=ticker,
        sources=[
            CandidateSource(
                source="alpha_radar",
                reason="alpha radar explosive candidate",
                confidence=0.7,
            )
        ],
        portfolio_role="new_candidate",
        holding_horizon="not_held",
        current_weight_pct=0.0,
        market_regime="Neutral",
        session_state="regular_intraday",
        rs_rank=4,
        rs_class="strong",
        rs_score=77.0,
        trend_1w_pct=0.04,
        trend_1m_pct=None,
        planner_label="unavailable",
        entry_state="confirmed",
        alpha_score=74.0,
        prediction_confidence=0.81,
        catalyst_score=66.0,
        catalyst_freshness_hours=4.0,
        catalyst_type="earnings",
        event_ids=["evt-1"],
        liquidity_score=80.0,
        avg_dollar_volume=1_500_000.0,
        volatility_score=62.0,
        entry_price=100.0,
        stop_price=95.0,
        sector="Software",
        industry="Application Software",
        classification_source="rules",
        classification_confidence=0.92,
        classification_review_needed=False,
        sector_flow_score=71.0,
        sector_relative_strength=2.0,
        industry_relative_strength=1.5,
        adjusted_rs_score=84.0,
        rs_delta_1d=3,
        rs_delta_3d=5,
        rs_delta_5d=8,
        alpha_fallback_score=69.0,
        thesis_score=63.0,
        thesis_confidence=0.73,
        thesis_recommendation="constructive",
        thesis_eps_growth_ttm=None,
        rank_reason=["RS rank #4", "Earnings support"],
    )
    kwargs.update(overrides)
    return OpportunityEvidence(**kwargs)


def make_universe_payload(tickers_by_tier: dict[str, str]) -> dict[str, Any]:
    """tickers_by_tier: {"PLTR": "CORE", "IONQ": "EXTENDED"}"""
    rows = [
        {
            "ticker": t,
            "universe_tier": tier,
            "source": "EMOTION_DYNAMIC_UNIVERSE",
            "actionable_eligible": tier == "CORE",
            "paper_trade_eligible": tier == "CORE",
        }
        for t, tier in tickers_by_tier.items()
    ]
    return {"universe": rows, "bridge_name": "test_bridge"}
```

- [ ] **Step 2: 写契约失败测试** `tests/test_opportunity_pipeline_contracts.py`

```python
from __future__ import annotations

import pytest

from mypeice.agents.investment.opportunity_pipeline.contracts import (
    ContractViolation,
    ContextDecision,
    DecisionRecord,
    DiscoveryDecision,
    ExecutionDecision,
    PositionPolicy,
    RiskDecision,
    ScoreDecision,
    Top3Entry,
    Top3Selection,
    UniverseDecision,
)


def test_universe_decision_rejects_unknown_tier() -> None:
    with pytest.raises(ContractViolation):
        UniverseDecision(ticker="PLTR", universe="MEGA", source="x")


def test_discovery_decision_rejects_unknown_state() -> None:
    with pytest.raises(ContractViolation):
        DiscoveryDecision(ticker="PLTR", state="BUY_NOW", signal_sources=("flow",))


def test_discovery_decision_has_no_sizing_field() -> None:
    with pytest.raises(TypeError):
        DiscoveryDecision(
            ticker="PLTR",
            state="WATCH",
            signal_sources=("flow",),
            position_size=100.0,  # type: ignore[call-arg]
        )


def test_context_decision_rejects_unknown_stance() -> None:
    with pytest.raises(ContractViolation):
        ContextDecision(ticker="PLTR", stance="BULLISH")


def test_score_decision_has_no_risk_bucket_field() -> None:
    with pytest.raises(TypeError):
        ScoreDecision(
            ticker="PLTR",
            momentum=50.0,
            rs=60.0,
            flow=55.0,
            liquidity=80.0,
            volatility_penalty=10.0,
            composite=72.0,
            rank=1,
            risk_bucket="normal",  # type: ignore[call-arg]
        )


def test_position_policy_validates_bucket_and_multiplier() -> None:
    with pytest.raises(ContractViolation):
        PositionPolicy(initial_tranche_multiplier=1.0, same_day_add_allowed=False, risk_bucket="weird")
    with pytest.raises(ContractViolation):
        PositionPolicy(initial_tranche_multiplier=0.0, same_day_add_allowed=False, risk_bucket="normal")
    with pytest.raises(ContractViolation):
        PositionPolicy(initial_tranche_multiplier=1.5, same_day_add_allowed=False, risk_bucket="normal")


def test_risk_decision_blocked_requires_reason() -> None:
    policy = PositionPolicy(initial_tranche_multiplier=1.0, same_day_add_allowed=False, risk_bucket="normal")
    with pytest.raises(ContractViolation):
        RiskDecision(ticker="PLTR", policy=policy, blocked=True, block_reason=None)


def test_risk_decision_has_no_rank_field() -> None:
    policy = PositionPolicy(initial_tranche_multiplier=1.0, same_day_add_allowed=False, risk_bucket="normal")
    with pytest.raises(TypeError):
        RiskDecision(
            ticker="PLTR", policy=policy, blocked=False, block_reason=None,
            rank=1,  # type: ignore[call-arg]
        )


def test_execution_decision_rejects_amount_and_unknown_status() -> None:
    with pytest.raises(ContractViolation):
        ExecutionDecision(ticker="PLTR", status="BUY")
    with pytest.raises(TypeError):
        ExecutionDecision(
            ticker="PLTR", status="ACTIONABLE",
            planned_amount=1000.0,  # type: ignore[call-arg]
        )


def test_top3_entry_enforces_equal_weight_and_rank_range() -> None:
    Top3Entry(ticker="PLTR", rank=1, weight=1.0 / 3.0)
    with pytest.raises(ContractViolation):
        Top3Entry(ticker="PLTR", rank=1, weight=0.5)
    with pytest.raises(ContractViolation):
        Top3Entry(ticker="PLTR", rank=4, weight=1.0 / 3.0)


def test_top3_selection_caps_three_unique_ranks() -> None:
    entries = tuple(
        Top3Entry(ticker=t, rank=i + 1, weight=1.0 / 3.0)
        for i, t in enumerate(["A", "B", "C"])
    )
    Top3Selection(entries=entries)
    with pytest.raises(ContractViolation):
        Top3Selection(entries=entries + (Top3Entry(ticker="D", rank=3, weight=1.0 / 3.0),))


def test_decision_record_validates_layer_and_verdict() -> None:
    DecisionRecord(
        ticker="PLTR", as_of="2026-06-10", layer="L4_RISK",
        verdict="INTERCEPTED", reasons=("earnings_risk",), blocked_by="L4_RISK:earnings_risk",
    )
    with pytest.raises(ContractViolation):
        DecisionRecord(ticker="PLTR", as_of="2026-06-10", layer="L9_MAGIC", verdict="PASS")
    with pytest.raises(ContractViolation):
        DecisionRecord(ticker="PLTR", as_of="2026-06-10", layer="L0_UNIVERSE", verdict="MAYBE")
```

- [ ] **Step 3: 运行测试确认失败**

Run: `python3 -m pytest tests/test_opportunity_pipeline_contracts.py -v`
Expected: FAIL — `ModuleNotFoundError: ... opportunity_pipeline`

- [ ] **Step 4: 实现 contracts.py**

```python
from __future__ import annotations

from dataclasses import dataclass, field


class ContractViolation(Exception):
    """A layer attempted to emit a value outside its contract."""


UNIVERSE_TIERS = ("CORE", "EXTENDED")
DISCOVERY_STATES = ("IGNORE", "WATCH", "TRADE_CANDIDATE", "ACTIONABLE_SMALL_TRADE")
CONTEXT_STANCES = ("SUPPORT", "NEUTRAL", "CONTRADICT")
RISK_BUCKETS = (
    "normal",
    "very_high_volatility",
    "small_cap",
    "very_high_volatility_small_cap",
)
EXECUTION_STATUSES = ("WATCH_ONLY", "ACTIONABLE", "ADD_ALLOWED")
LAYERS = (
    "L0_UNIVERSE",
    "L1_DISCOVERY",
    "L2_CONTEXT",
    "L3_SCORE",
    "L4_RISK",
    "L5_EXECUTION",
    "L6_TOP3",
)
VERDICTS = ("PASS", "INTERCEPTED", "DATA_MISSING")
TOP3_WEIGHT = 1.0 / 3.0


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ContractViolation(message)


@dataclass(frozen=True)
class UniverseDecision:
    ticker: str
    universe: str
    source: str

    def __post_init__(self) -> None:
        _require(self.universe in UNIVERSE_TIERS, f"universe must be one of {UNIVERSE_TIERS}, got {self.universe!r}")


@dataclass(frozen=True)
class DiscoveryDecision:
    ticker: str
    state: str
    signal_sources: tuple[str, ...]
    reasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require(self.state in DISCOVERY_STATES, f"state must be one of {DISCOVERY_STATES}, got {self.state!r}")


@dataclass(frozen=True)
class ContextDecision:
    ticker: str
    stance: str
    evidence: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require(self.stance in CONTEXT_STANCES, f"stance must be one of {CONTEXT_STANCES}, got {self.stance!r}")


@dataclass(frozen=True)
class ScoreDecision:
    ticker: str
    momentum: float | None
    rs: float | None
    flow: float | None
    liquidity: float | None
    volatility_penalty: float | None
    composite: float
    rank: int

    def __post_init__(self) -> None:
        _require(self.rank >= 1, f"rank must be >= 1, got {self.rank}")


@dataclass(frozen=True)
class PositionPolicy:
    initial_tranche_multiplier: float
    same_day_add_allowed: bool
    risk_bucket: str

    def __post_init__(self) -> None:
        _require(
            self.risk_bucket in RISK_BUCKETS,
            f"risk_bucket must be one of {RISK_BUCKETS}, got {self.risk_bucket!r}",
        )
        _require(
            0.0 < self.initial_tranche_multiplier <= 1.0,
            f"initial_tranche_multiplier must be in (0, 1], got {self.initial_tranche_multiplier}",
        )


@dataclass(frozen=True)
class RiskDecision:
    ticker: str
    policy: PositionPolicy
    blocked: bool
    block_reason: str | None
    reasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.blocked:
            _require(bool(self.block_reason), "blocked RiskDecision requires block_reason")


@dataclass(frozen=True)
class ExecutionDecision:
    ticker: str
    status: str
    reasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require(
            self.status in EXECUTION_STATUSES,
            f"status must be one of {EXECUTION_STATUSES}, got {self.status!r}",
        )


@dataclass(frozen=True)
class Top3Entry:
    ticker: str
    rank: int
    weight: float

    def __post_init__(self) -> None:
        _require(1 <= self.rank <= 3, f"Top3 rank must be 1..3, got {self.rank}")
        _require(abs(self.weight - TOP3_WEIGHT) < 1e-9, f"Top3 weight must equal 1/3, got {self.weight}")


@dataclass(frozen=True)
class Top3Selection:
    entries: tuple[Top3Entry, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        _require(len(self.entries) <= 3, f"Top3 holds at most 3 entries, got {len(self.entries)}")
        ranks = [entry.rank for entry in self.entries]
        _require(len(ranks) == len(set(ranks)), "Top3 ranks must be unique")


@dataclass(frozen=True)
class DecisionRecord:
    ticker: str
    as_of: str
    layer: str
    verdict: str
    reasons: tuple[str, ...] = ()
    blocked_by: str | None = None

    def __post_init__(self) -> None:
        _require(self.layer in LAYERS, f"layer must be one of {LAYERS}, got {self.layer!r}")
        _require(self.verdict in VERDICTS, f"verdict must be one of {VERDICTS}, got {self.verdict!r}")
```

同时创建空的 `src/mypeice/agents/investment/opportunity_pipeline/__init__.py`。

- [ ] **Step 5: 运行测试确认通过**

Run: `python3 -m pytest tests/test_opportunity_pipeline_contracts.py -v`
Expected: 全部 PASS

- [ ] **Step 6: Commit**

```bash
git add src/mypeice/agents/investment/opportunity_pipeline tests/opportunity_pipeline_fixtures.py tests/test_opportunity_pipeline_contracts.py
git commit -m "feat(funnel): add opportunity pipeline layer contracts with violation enforcement"
```

---

### Task 2: Risky bucket protocol 迁入 risk_qualification

**Files:**
- Modify: `src/mypeice/agents/investment/risk_qualification.py`
- Modify: `src/mypeice/agents/investment/execution_qualification.py:299-398`
- Test: `tests/test_risk_position_policy.py`
- 回归: `tests/test_execution_qualification.py`（不改内容，必须保持绿）

- [ ] **Step 1: 写失败测试** `tests/test_risk_position_policy.py`

```python
from __future__ import annotations

from mypeice.agents.investment.risk_qualification import (
    RISKY_BUCKET_FOLLOWTHROUGH_PROTOCOL,
    resolve_risk_protocol_fields,
)


def test_normal_mode_returns_neutral_protocol() -> None:
    fields = resolve_risk_protocol_fields(
        risk_output={},
        feature_inputs={},
        opportunity_mode=None,
    )
    assert fields["risk_bucket"] == "normal"
    assert fields["initial_tranche_multiplier"] == 1.0
    assert fields["same_day_add_allowed"] is False
    assert fields["protocol_name"] is None


def test_very_high_vol_small_cap_gets_quarter_tranche() -> None:
    fields = resolve_risk_protocol_fields(
        risk_output={},
        feature_inputs={
            "volatility_bucket": "very_high",
            "market_cap_bucket": "small_cap",
        },
        opportunity_mode="DAILY_ACTIVE_PROFIT",
    )
    assert fields["risk_bucket"] == "very_high_volatility_small_cap"
    assert fields["initial_tranche_multiplier"] == 0.25
    assert fields["protocol_name"] == RISKY_BUCKET_FOLLOWTHROUGH_PROTOCOL
    assert fields["same_day_add_allowed"] is False


def test_volatility_score_fallback_buckets_very_high() -> None:
    fields = resolve_risk_protocol_fields(
        risk_output={"volatility_score": 30.0},
        feature_inputs={},
        opportunity_mode="DAILY_ACTIVE_PROFIT",
    )
    assert fields["risk_bucket"] == "very_high_volatility"
    assert fields["initial_tranche_multiplier"] == 0.33


def test_add_allowed_follows_upgrade_state() -> None:
    fields = resolve_risk_protocol_fields(
        risk_output={"small_trade_upgrade_state": "ADD_ALLOWED"},
        feature_inputs={},
        opportunity_mode="DAILY_ACTIVE_PROFIT",
    )
    assert fields["add_allowed"] is True
```

- [ ] **Step 2: 运行确认失败**

Run: `python3 -m pytest tests/test_risk_position_policy.py -v`
Expected: FAIL — `ImportError: cannot import name 'resolve_risk_protocol_fields'`

- [ ] **Step 3: 迁移实现**

在 `risk_qualification.py` 末尾追加（代码从 `execution_qualification.py` 的 `_risk_protocol_fields`、`_normalized_bucket`、`_market_cap_bucket_from_sector`、`_volatility_bucket_from_score` **原样搬移**，仅做两处改名：函数签名 `execution_inputs` → `feature_inputs`，函数名去下划线；常量一并搬移）：

```python
# --- risky bucket follow-through protocol (Layer 4 ownership) ---

RISKY_BUCKET_FOLLOWTHROUGH_PROTOCOL = "risky_bucket_followthrough_protocol"
ADD_ALLOWED = "ADD_ALLOWED"
_DAILY_ACTIVE_PROFIT = "DAILY_ACTIVE_PROFIT"


def resolve_risk_protocol_fields(
    *,
    risk_output: dict[str, Any],
    feature_inputs: dict[str, Any],
    opportunity_mode: str | None,
) -> dict[str, Any]:
    if opportunity_mode != _DAILY_ACTIVE_PROFIT:
        return {
            "risk_bucket": "normal",
            "initial_tranche_multiplier": 1.0,
            "add_allowed": False,
            "same_day_add_allowed": False,
            "invalidation_stop_type": None,
            "protocol_name": None,
        }

    volatility_bucket = _normalized_bucket(
        feature_inputs.get("volatility_bucket")
        if feature_inputs.get("volatility_bucket") is not None
        else risk_output.get("volatility_bucket")
    )
    if volatility_bucket == "unknown":
        volatility_bucket = _volatility_bucket_from_score(
            feature_inputs.get("volatility_score")
            if feature_inputs.get("volatility_score") is not None
            else risk_output.get("volatility_score")
        )

    market_cap_bucket = _normalized_bucket(
        feature_inputs.get("market_cap_bucket")
        if feature_inputs.get("market_cap_bucket") is not None
        else risk_output.get("market_cap_bucket")
    )
    if market_cap_bucket == "unknown":
        market_cap_bucket = _market_cap_bucket_from_sector(
            feature_inputs.get("sector")
            if feature_inputs.get("sector") is not None
            else risk_output.get("sector")
        )

    very_high_volatility = volatility_bucket == "very_high"
    small_cap = market_cap_bucket == "small_cap"
    if very_high_volatility and small_cap:
        risk_bucket = "very_high_volatility_small_cap"
        initial_tranche_multiplier = 0.25
    elif very_high_volatility:
        risk_bucket = "very_high_volatility"
        initial_tranche_multiplier = 0.33
    elif small_cap:
        risk_bucket = "small_cap"
        initial_tranche_multiplier = 0.50
    else:
        risk_bucket = "normal"
        initial_tranche_multiplier = 1.0

    add_allowed = str(
        feature_inputs.get("small_trade_upgrade_state")
        or risk_output.get("small_trade_upgrade_state")
        or ""
    ).upper() == ADD_ALLOWED

    return {
        "risk_bucket": risk_bucket,
        "initial_tranche_multiplier": initial_tranche_multiplier,
        "add_allowed": add_allowed,
        "same_day_add_allowed": False,
        "invalidation_stop_type": (
            "wide_fixed_invalidation_stop"
            if risk_bucket != "normal"
            else "standard_fixed_invalidation_stop"
        ),
        "protocol_name": RISKY_BUCKET_FOLLOWTHROUGH_PROTOCOL,
    }


def _normalized_bucket(value: Any) -> str:
    if value is None:
        return "unknown"
    normalized = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    return normalized or "unknown"


def _market_cap_bucket_from_sector(value: Any) -> str:
    normalized = _normalized_bucket(value)
    if normalized == "small_cap":
        return "small_cap"
    return "unknown"


def _volatility_bucket_from_score(value: Any) -> str:
    score = _float_or_none_protocol(value)
    if score is None:
        return "unknown"
    if score <= 35:
        return "very_high"
    if score <= 50:
        return "high"
    if score >= 75:
        return "low"
    return "medium"


def _float_or_none_protocol(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None
```

然后修改 `execution_qualification.py`：

1. 删除其中的 `_risk_protocol_fields`、`_normalized_bucket`、`_market_cap_bucket_from_sector`、`_volatility_bucket_from_score`（行 299-398）以及第 13-14 行常量定义。
2. 顶部 import 改为从 risk 层取（保留同名 re-export，外部 import 不破坏）：

```python
from mypeice.agents.investment.risk_qualification import (
    ADD_ALLOWED,
    RISKY_BUCKET_FOLLOWTHROUGH_PROTOCOL,
    resolve_risk_protocol_fields,
)
```

3. `qualify_execution` 内原调用（行 41-45）替换为：

```python
    protocol_fields = resolve_risk_protocol_fields(
        risk_output=risk_output,
        feature_inputs=execution_inputs,
        opportunity_mode=opportunity_mode,
    )
```

- [ ] **Step 4: 运行新测试 + 回归**

Run: `python3 -m pytest tests/test_risk_position_policy.py tests/test_execution_qualification.py tests/test_layered_opportunity_shadow.py -v`
Expected: 全部 PASS（执行层行为不变）

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/risk_qualification.py src/mypeice/agents/investment/execution_qualification.py tests/test_risk_position_policy.py
git commit -m "refactor(funnel): move risky bucket protocol from execution layer into risk layer"
```

---

### Task 3: portfolio_allocator — 唯一金额计算点

**Files:**
- Create: `src/mypeice/agents/investment/opportunity_pipeline/portfolio_allocator.py`
- Test: `tests/test_portfolio_allocator.py`

- [ ] **Step 1: 写失败测试**

```python
from __future__ import annotations

import pytest

from mypeice.agents.investment.opportunity_pipeline.contracts import PositionPolicy
from mypeice.agents.investment.opportunity_pipeline.portfolio_allocator import allocate_amount


def test_allocate_applies_tranche_multiplier() -> None:
    policy = PositionPolicy(
        initial_tranche_multiplier=0.33,
        same_day_add_allowed=False,
        risk_bucket="very_high_volatility",
    )
    amount = allocate_amount(account_value=100_000.0, base_position_pct=0.05, policy=policy)
    assert amount == 1650.0  # 100k * 5% * 0.33


def test_allocate_normal_bucket_full_tranche() -> None:
    policy = PositionPolicy(
        initial_tranche_multiplier=1.0, same_day_add_allowed=False, risk_bucket="normal"
    )
    assert allocate_amount(account_value=100_000.0, base_position_pct=0.05, policy=policy) == 5000.0


def test_allocate_rejects_negative_inputs() -> None:
    policy = PositionPolicy(
        initial_tranche_multiplier=1.0, same_day_add_allowed=False, risk_bucket="normal"
    )
    with pytest.raises(ValueError):
        allocate_amount(account_value=-1.0, base_position_pct=0.05, policy=policy)
    with pytest.raises(ValueError):
        allocate_amount(account_value=100.0, base_position_pct=-0.05, policy=policy)
```

- [ ] **Step 2: 运行确认失败**

Run: `python3 -m pytest tests/test_portfolio_allocator.py -v`
Expected: FAIL — ModuleNotFoundError

- [ ] **Step 3: 实现**

```python
from __future__ import annotations

from mypeice.agents.investment.opportunity_pipeline.contracts import PositionPolicy


def allocate_amount(
    *,
    account_value: float,
    base_position_pct: float,
    policy: PositionPolicy,
) -> float:
    """The single place where a PositionPolicy becomes a dollar amount.

    Shadow / paper / live must all call this; no consumer recomputes sizing.
    """
    if account_value < 0:
        raise ValueError(f"account_value must be >= 0, got {account_value}")
    if base_position_pct < 0:
        raise ValueError(f"base_position_pct must be >= 0, got {base_position_pct}")
    return round(account_value * base_position_pct * policy.initial_tranche_multiplier, 2)
```

- [ ] **Step 4: 运行确认通过**

Run: `python3 -m pytest tests/test_portfolio_allocator.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/opportunity_pipeline/portfolio_allocator.py tests/test_portfolio_allocator.py
git commit -m "feat(funnel): add portfolio_allocator as single sizing computation point"
```

---

### Task 4: layers.py — L0/L1/L2 提取函数

**Files:**
- Create: `src/mypeice/agents/investment/opportunity_pipeline/layers.py`
- Test: `tests/test_opportunity_pipeline_layers.py`

每个提取函数：输入旧模块 payload（dict），输出契约 dataclass。这是契约边界——白名单之外的字段在这里被丢弃。

- [ ] **Step 1: 写失败测试**（新文件，本 Task 只写 L0/L1/L2 部分）

```python
from __future__ import annotations

import pytest

from mypeice.agents.investment.opportunity_pipeline.contracts import ContractViolation
from mypeice.agents.investment.opportunity_pipeline.layers import (
    extract_context_decision,
    extract_discovery_decision,
    extract_universe_decisions,
)
from tests.opportunity_pipeline_fixtures import make_universe_payload


def test_extract_universe_decisions_maps_tiers() -> None:
    payload = make_universe_payload({"PLTR": "CORE", "IONQ": "EXTENDED"})
    decisions = extract_universe_decisions(payload)
    assert decisions["PLTR"].universe == "CORE"
    assert decisions["IONQ"].universe == "EXTENDED"
    assert decisions["PLTR"].source == "EMOTION_DYNAMIC_UNIVERSE"


def test_extract_universe_decisions_empty_payload() -> None:
    assert extract_universe_decisions(None) == {}
    assert extract_universe_decisions({"universe": []}) == {}


def test_extract_discovery_decision_uses_short_horizon_state() -> None:
    decision = extract_discovery_decision(
        ticker="PLTR",
        discovery_payload={
            "discovery_engine": "alpha_radar",
            "candidate_source": "alpha_radar",
            "discovery_reasons": ["explosive candidate"],
        },
        risk_payload={"short_horizon_state": "TRADE_CANDIDATE"},
    )
    assert decision.state == "TRADE_CANDIDATE"
    assert "alpha_radar" in decision.signal_sources


def test_extract_discovery_decision_rejects_invalid_state() -> None:
    with pytest.raises(ContractViolation):
        extract_discovery_decision(
            ticker="PLTR",
            discovery_payload={},
            risk_payload={"short_horizon_state": "FULL_SEND"},
        )


def test_extract_context_decision_support() -> None:
    decision = extract_context_decision(
        ticker="PLTR",
        context_payload={
            "event_support_level": "confirmed",
            "regime_support": "supports",
            "market_regime": "Neutral",
            "support_reasons": ["earnings beat"],
            "opposition_reasons": [],
        },
    )
    assert decision.stance == "SUPPORT"
    assert "earnings beat" in decision.evidence


def test_extract_context_decision_contradict_on_opposed_events() -> None:
    decision = extract_context_decision(
        ticker="PLTR",
        context_payload={
            "event_support_level": "opposed",
            "regime_support": "supports",
            "market_regime": "Neutral",
        },
    )
    assert decision.stance == "CONTRADICT"


def test_extract_context_decision_contradict_on_risk_off() -> None:
    decision = extract_context_decision(
        ticker="PLTR",
        context_payload={
            "event_support_level": "none",
            "regime_support": "mixed",
            "market_regime": "Risk Off",
        },
    )
    assert decision.stance == "CONTRADICT"


def test_extract_context_decision_neutral_default() -> None:
    decision = extract_context_decision(ticker="PLTR", context_payload={})
    assert decision.stance == "NEUTRAL"
```

- [ ] **Step 2: 运行确认失败**

Run: `python3 -m pytest tests/test_opportunity_pipeline_layers.py -v`
Expected: FAIL — ModuleNotFoundError

- [ ] **Step 3: 实现 layers.py（L0/L1/L2 部分）**

```python
from __future__ import annotations

from typing import Any

from mypeice.agents.investment.opportunity_pipeline.contracts import (
    ContextDecision,
    DiscoveryDecision,
    UniverseDecision,
)


def extract_universe_decisions(
    universe_payload: dict[str, Any] | None,
) -> dict[str, UniverseDecision]:
    if not isinstance(universe_payload, dict):
        return {}
    decisions: dict[str, UniverseDecision] = {}
    for row in universe_payload.get("universe") or []:
        if not isinstance(row, dict) or not row.get("ticker"):
            continue
        ticker = str(row["ticker"]).upper()
        decisions[ticker] = UniverseDecision(
            ticker=ticker,
            universe=str(row.get("universe_tier") or "EXTENDED"),
            source=str(row.get("source") or "unknown"),
        )
    return decisions


def extract_discovery_decision(
    *,
    ticker: str,
    discovery_payload: dict[str, Any],
    risk_payload: dict[str, Any],
) -> DiscoveryDecision:
    sources: list[str] = []
    for key in ("discovery_engine", "candidate_source", "discovery_family"):
        value = discovery_payload.get(key)
        if value and str(value) not in sources:
            sources.append(str(value))
    return DiscoveryDecision(
        ticker=ticker.upper(),
        state=str(risk_payload.get("short_horizon_state") or "IGNORE"),
        signal_sources=tuple(sources) or ("unknown",),
        reasons=tuple(str(r) for r in (discovery_payload.get("discovery_reasons") or [])),
    )


def extract_context_decision(
    *,
    ticker: str,
    context_payload: dict[str, Any],
) -> ContextDecision:
    support_level = str(context_payload.get("event_support_level") or "none")
    regime_support = str(context_payload.get("regime_support") or "")
    market_regime = str(context_payload.get("market_regime") or "")

    if support_level == "opposed" or market_regime == "Risk Off":
        stance = "CONTRADICT"
    elif support_level == "confirmed" and regime_support == "supports":
        stance = "SUPPORT"
    else:
        stance = "NEUTRAL"

    evidence = [str(r) for r in (context_payload.get("support_reasons") or [])]
    evidence += [str(r) for r in (context_payload.get("opposition_reasons") or [])]
    return ContextDecision(ticker=ticker.upper(), stance=stance, evidence=tuple(evidence))
```

- [ ] **Step 4: 运行确认通过**

Run: `python3 -m pytest tests/test_opportunity_pipeline_layers.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/opportunity_pipeline/layers.py tests/test_opportunity_pipeline_layers.py
git commit -m "feat(funnel): add L0-L2 contract extraction (universe, discovery, context)"
```

---

### Task 5: layers.py — L3/L4/L5 提取函数

**Files:**
- Modify: `src/mypeice/agents/investment/opportunity_pipeline/layers.py`
- Modify: `tests/test_opportunity_pipeline_layers.py`（追加）

- [ ] **Step 1: 追加失败测试**

```python
from mypeice.agents.investment.opportunity_pipeline.layers import (
    extract_execution_decision,
    extract_risk_decision,
    extract_score_decisions,
)


def test_extract_score_decisions_ranks_by_composite_desc() -> None:
    rows = {
        "AAA": {
            "unified_score_payload": {"ranking_score": 60.0},
            "selection_features": {
                "momentum_3d_score": 55.0, "rs_score": 70.0,
                "flow_score": 50.0, "liquidity_score": 80.0, "volatility_score": 62.0,
            },
        },
        "BBB": {
            "unified_score_payload": {"ranking_score": 90.0},
            "selection_features": {
                "momentum_3d_score": 80.0, "rs_score": 88.0,
                "flow_score": 75.0, "liquidity_score": 85.0, "volatility_score": 70.0,
            },
        },
    }
    decisions = extract_score_decisions(rows)
    assert decisions["BBB"].rank == 1
    assert decisions["AAA"].rank == 2
    assert decisions["BBB"].composite == 90.0
    # volatility_penalty = 100 - volatility_score（分高=波动低=罚低）
    assert decisions["BBB"].volatility_penalty == 30.0


def test_extract_risk_decision_blocked_with_policy() -> None:
    decision = extract_risk_decision(
        ticker="PLTR",
        risk_payload={
            "risk_blocked": True,
            "risk_block_reason": "earnings_risk",
            "risk_reasons": ["earnings_risk"],
        },
        protocol_fields={
            "risk_bucket": "very_high_volatility",
            "initial_tranche_multiplier": 0.33,
            "same_day_add_allowed": False,
        },
    )
    assert decision.blocked is True
    assert decision.block_reason == "earnings_risk"
    assert decision.policy.risk_bucket == "very_high_volatility"
    assert decision.policy.initial_tranche_multiplier == 0.33


def test_extract_risk_decision_unblocked_normal() -> None:
    decision = extract_risk_decision(
        ticker="PLTR",
        risk_payload={"risk_blocked": False, "risk_block_reason": None, "risk_reasons": []},
        protocol_fields={
            "risk_bucket": "normal",
            "initial_tranche_multiplier": 1.0,
            "same_day_add_allowed": False,
        },
    )
    assert decision.blocked is False
    assert decision.policy.risk_bucket == "normal"


def test_extract_execution_decision_statuses() -> None:
    watch = extract_execution_decision(
        ticker="PLTR",
        execution_payload={
            "execution_status": "watch_only", "actionable_today": False,
            "add_allowed": False, "execution_reasons": ["opportunity_tier_watch_only"],
        },
    )
    assert watch.status == "WATCH_ONLY"
    assert "opportunity_tier_watch_only" in watch.reasons

    actionable = extract_execution_decision(
        ticker="PLTR",
        execution_payload={
            "execution_status": "ready_now", "actionable_today": True,
            "add_allowed": False, "execution_reasons": [],
        },
    )
    assert actionable.status == "ACTIONABLE"

    add = extract_execution_decision(
        ticker="PLTR",
        execution_payload={
            "execution_status": "ready_now", "actionable_today": True,
            "add_allowed": True, "execution_reasons": [],
        },
    )
    assert add.status == "ADD_ALLOWED"


def test_extract_execution_decision_strips_amounts() -> None:
    decision = extract_execution_decision(
        ticker="PLTR",
        execution_payload={
            "execution_status": "ready_now", "actionable_today": True,
            "add_allowed": False, "execution_reasons": [],
            "planned_amount": 5000.0, "first_tranche_amount": 1250.0,
        },
    )
    assert not hasattr(decision, "planned_amount")
    assert not hasattr(decision, "first_tranche_amount")
```

- [ ] **Step 2: 运行确认失败**

Run: `python3 -m pytest tests/test_opportunity_pipeline_layers.py -v`
Expected: 新增用例 FAIL — ImportError

- [ ] **Step 3: 在 layers.py 追加实现**

```python
from mypeice.agents.investment.opportunity_pipeline.contracts import (  # 合并到顶部 import
    ExecutionDecision,
    PositionPolicy,
    RiskDecision,
    ScoreDecision,
)


def extract_score_decisions(
    rows: dict[str, dict[str, Any]],
) -> dict[str, ScoreDecision]:
    """rows: ticker -> {"unified_score_payload": {...}, "selection_features": {...}}.

    rank 在全体（含被挡股票）上计算——counterfactual rank 的来源。
    """
    composites: dict[str, float] = {}
    for ticker, row in rows.items():
        payload = row.get("unified_score_payload") or {}
        composites[ticker] = _as_float(payload.get("ranking_score"), 0.0)
    ordered = sorted(composites, key=lambda t: (-composites[t], t))
    ranks = {ticker: index + 1 for index, ticker in enumerate(ordered)}

    decisions: dict[str, ScoreDecision] = {}
    for ticker, row in rows.items():
        features = row.get("selection_features") or {}
        volatility_score = _as_optional_float(features.get("volatility_score"))
        decisions[ticker] = ScoreDecision(
            ticker=ticker.upper(),
            momentum=_as_optional_float(features.get("momentum_3d_score")),
            rs=_as_optional_float(features.get("rs_score")),
            flow=_as_optional_float(features.get("flow_score")),
            liquidity=_as_optional_float(features.get("liquidity_score")),
            volatility_penalty=(
                round(100.0 - volatility_score, 2) if volatility_score is not None else None
            ),
            composite=composites[ticker],
            rank=ranks[ticker],
        )
    return decisions


def extract_risk_decision(
    *,
    ticker: str,
    risk_payload: dict[str, Any],
    protocol_fields: dict[str, Any],
) -> RiskDecision:
    policy = PositionPolicy(
        initial_tranche_multiplier=_as_float(protocol_fields.get("initial_tranche_multiplier"), 1.0),
        same_day_add_allowed=bool(protocol_fields.get("same_day_add_allowed")),
        risk_bucket=str(protocol_fields.get("risk_bucket") or "normal"),
    )
    blocked = bool(risk_payload.get("risk_blocked"))
    return RiskDecision(
        ticker=ticker.upper(),
        policy=policy,
        blocked=blocked,
        block_reason=str(risk_payload.get("risk_block_reason")) if blocked else None,
        reasons=tuple(str(r) for r in (risk_payload.get("risk_reasons") or [])),
    )


def extract_execution_decision(
    *,
    ticker: str,
    execution_payload: dict[str, Any],
) -> ExecutionDecision:
    actionable = bool(execution_payload.get("actionable_today"))
    add_allowed = bool(execution_payload.get("add_allowed"))
    if actionable and add_allowed:
        status = "ADD_ALLOWED"
    elif actionable:
        status = "ACTIONABLE"
    else:
        status = "WATCH_ONLY"
    return ExecutionDecision(
        ticker=ticker.upper(),
        status=status,
        reasons=tuple(str(r) for r in (execution_payload.get("execution_reasons") or [])),
    )


def _as_float(value: Any, default: float) -> float:
    parsed = _as_optional_float(value)
    return default if parsed is None else parsed


def _as_optional_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None
```

- [ ] **Step 4: 运行确认通过**

Run: `python3 -m pytest tests/test_opportunity_pipeline_layers.py -v`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/opportunity_pipeline/layers.py tests/test_opportunity_pipeline_layers.py
git commit -m "feat(funnel): add L3-L5 contract extraction (score, risk, execution)"
```

---

### Task 6: layers.py — L6 Top3 选择

**Files:**
- Modify: `src/mypeice/agents/investment/opportunity_pipeline/layers.py`
- Modify: `tests/test_opportunity_pipeline_layers.py`（追加）

- [ ] **Step 1: 追加失败测试**

```python
from mypeice.agents.investment.opportunity_pipeline.layers import select_top3


def _eligibility(eligible_tickers: set[str], all_tickers: list[str]) -> dict[str, bool]:
    return {t: t in eligible_tickers for t in all_tickers}


def test_select_top3_equal_weight_by_rank() -> None:
    ranks = {"AAA": 2, "BBB": 1, "CCC": 3, "DDD": 4}
    selection = select_top3(
        ranks_by_ticker=ranks,
        eligible_by_ticker=_eligibility({"AAA", "BBB", "CCC", "DDD"}, list(ranks)),
    )
    tickers = [entry.ticker for entry in selection.entries]
    assert tickers == ["BBB", "AAA", "CCC"]
    assert all(abs(entry.weight - 1.0 / 3.0) < 1e-9 for entry in selection.entries)
    assert [entry.rank for entry in selection.entries] == [1, 2, 3]


def test_select_top3_skips_ineligible() -> None:
    ranks = {"AAA": 1, "BBB": 2, "CCC": 3, "DDD": 4}
    selection = select_top3(
        ranks_by_ticker=ranks,
        eligible_by_ticker=_eligibility({"BBB", "CCC", "DDD"}, list(ranks)),
    )
    assert [entry.ticker for entry in selection.entries] == ["BBB", "CCC", "DDD"]
    # Top3 内部 rank 重排为 1/2/3，不保留 counterfactual rank
    assert [entry.rank for entry in selection.entries] == [1, 2, 3]


def test_select_top3_fewer_than_three_eligible() -> None:
    selection = select_top3(
        ranks_by_ticker={"AAA": 1, "BBB": 2},
        eligible_by_ticker={"AAA": True, "BBB": False},
    )
    assert len(selection.entries) == 1
    assert selection.entries[0].ticker == "AAA"


def test_select_top3_empty() -> None:
    assert select_top3(ranks_by_ticker={}, eligible_by_ticker={}).entries == ()
```

- [ ] **Step 2: 运行确认失败**

Run: `python3 -m pytest tests/test_opportunity_pipeline_layers.py -v`
Expected: 新用例 FAIL — ImportError

- [ ] **Step 3: 追加实现**

```python
from mypeice.agents.investment.opportunity_pipeline.contracts import (  # 顶部 import 追加
    TOP3_WEIGHT,
    Top3Entry,
    Top3Selection,
)


def select_top3(
    *,
    ranks_by_ticker: dict[str, int],
    eligible_by_ticker: dict[str, bool],
) -> Top3Selection:
    """Equal weight, 固定 1/3。Phase12D 结论：rank 有信息但不授权差异化仓位。"""
    eligible = [t for t in ranks_by_ticker if eligible_by_ticker.get(t)]
    ordered = sorted(eligible, key=lambda t: ranks_by_ticker[t])[:3]
    entries = tuple(
        Top3Entry(ticker=ticker.upper(), rank=index + 1, weight=TOP3_WEIGHT)
        for index, ticker in enumerate(ordered)
    )
    return Top3Selection(entries=entries)
```

- [ ] **Step 4: 运行确认通过**

Run: `python3 -m pytest tests/test_opportunity_pipeline_layers.py -v`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/opportunity_pipeline/layers.py tests/test_opportunity_pipeline_layers.py
git commit -m "feat(funnel): add L6 equal-weight top3 selection"
```

---

### Task 7: runner.py — soft continue + DecisionRecord + Funnel Metrics

**Files:**
- Create: `src/mypeice/agents/investment/opportunity_pipeline/runner.py`
- Test: `tests/test_opportunity_pipeline_runner.py`

语义定义（实现者照抄，不要自行发挥）：
- **intercepted 判定**：`L1 state ∈ {IGNORE, WATCH}` 或 `L4 blocked` 或 `L5 status == WATCH_ONLY` 或 `universe != CORE`。
- **eligible_for_top3** = not intercepted。
- **Soft continue**：所有 universe 内 ticker 全部跑完 L0→L5，rank 在全体上计算（即 counterfactual rank）。
- **Funnel Metrics 存活定义**：L0=进入流水线的 ticker 数；L1=state ∉ {IGNORE, WATCH}；L2=同 L1（stance 只标注不过滤）；L3=同 L2；L4=L3 存活且未 blocked；L5=L4 存活且 status ≠ WATCH_ONLY；L6=Top3 数量。
- **DATA_MISSING**：universe 内但 shadow candidates 里没有的 ticker，记一条 `L1_DISCOVERY / DATA_MISSING`，不再产生后续层记录。
- **degraded**：`build_shadow_pipeline_snapshot` 或任一提取抛异常 → 返回 `degraded=True`、`top3` 为空、`degraded_reason` 记录异常信息；单 ticker 提取失败只把该 ticker 记为 `DATA_MISSING`（reason 带异常类名），不拖垮全局。

- [ ] **Step 1: 写失败测试**

```python
from __future__ import annotations

from mypeice.agents.investment.opportunity_pipeline.runner import run_daily_funnel
from tests.opportunity_pipeline_fixtures import make_evidence, make_universe_payload


def _account_context() -> dict:
    return {"account_value": 100_000.0, "cash_available": 20_000.0, "as_of": "2026-06-10"}


def _radar(ticker: str) -> dict:
    return {
        "ticker": ticker, "score": 74.0, "has_catalyst": True,
        "near_breakout": True, "intraday_volume_ratio": 2.1,
    }


def test_run_daily_funnel_produces_records_and_metrics(tmp_path) -> None:
    evidence = [make_evidence("PLTR"), make_evidence("MRVL")]
    universe = make_universe_payload({"PLTR": "CORE", "MRVL": "CORE", "GHOST": "CORE"})
    result = run_daily_funnel(
        evidence_records=evidence,
        account_context=_account_context(),
        universe_payload=universe,
        radar_by_ticker={"PLTR": _radar("PLTR"), "MRVL": _radar("MRVL")},
        shadow_output_path=tmp_path / "shadow_output.json",
    )
    assert result.degraded is False
    # 每个有 evidence 的 ticker 有 L0..L5 六层记录
    pltr_layers = [r.layer for r in result.records if r.ticker == "PLTR"]
    for layer in ("L0_UNIVERSE", "L1_DISCOVERY", "L2_CONTEXT", "L3_SCORE", "L4_RISK", "L5_EXECUTION"):
        assert layer in pltr_layers
    # universe 内无 evidence 的 ticker 记 DATA_MISSING
    ghost = [r for r in result.records if r.ticker == "GHOST"]
    assert len(ghost) == 1 and ghost[0].verdict == "DATA_MISSING"
    # metrics 完整
    assert set(result.funnel_metrics) == {"L0", "L1", "L2", "L3", "L4", "L5", "L6"}
    assert result.funnel_metrics["L0"] == 3


def test_run_daily_funnel_counterfactual_rank_for_blocked(tmp_path) -> None:
    # Risk Off regime → macro 高风险路径；催化剂 earnings + 高分确保它本来排名靠前
    blocked_evidence = make_evidence("NVDA", market_regime="Risk Off")
    normal_evidence = make_evidence("MRVL")
    universe = make_universe_payload({"NVDA": "CORE", "MRVL": "CORE"})
    result = run_daily_funnel(
        evidence_records=[blocked_evidence, normal_evidence],
        account_context=_account_context(),
        universe_payload=universe,
        radar_by_ticker={"NVDA": _radar("NVDA"), "MRVL": _radar("MRVL")},
        shadow_output_path=tmp_path / "shadow_output.json",
    )
    nvda = result.ticker_summaries["NVDA"]
    # soft continue: 即使 intercepted 也有 rank_counterfactual 和完整层记录
    assert nvda["rank_counterfactual"] >= 1
    nvda_layers = [r.layer for r in result.records if r.ticker == "NVDA"]
    assert "L5_EXECUTION" in nvda_layers
    if nvda["blocked"]:
        assert nvda["eligible_for_top3"] is False
        assert nvda["blocked_by"] is not None
        assert all(e.ticker != "NVDA" for e in result.top3.entries)


def test_run_daily_funnel_extended_never_in_top3(tmp_path) -> None:
    evidence = [make_evidence("IONQ")]
    universe = make_universe_payload({"IONQ": "EXTENDED"})
    result = run_daily_funnel(
        evidence_records=evidence,
        account_context=_account_context(),
        universe_payload=universe,
        radar_by_ticker={"IONQ": _radar("IONQ")},
        shadow_output_path=tmp_path / "shadow_output.json",
    )
    assert all(e.ticker != "IONQ" for e in result.top3.entries)
    assert result.ticker_summaries["IONQ"]["eligible_for_top3"] is False


def test_run_daily_funnel_degraded_on_pipeline_failure(tmp_path) -> None:
    # account_context 缺 as_of 且 evidence 为非法对象 → 底层抛异常 → degraded
    result = run_daily_funnel(
        evidence_records=[object()],  # type: ignore[list-item]
        account_context=_account_context(),
        universe_payload=make_universe_payload({"PLTR": "CORE"}),
        radar_by_ticker={},
        shadow_output_path=tmp_path / "shadow_output.json",
    )
    assert result.degraded is True
    assert result.top3.entries == ()
    assert result.degraded_reason
```

- [ ] **Step 2: 运行确认失败**

Run: `python3 -m pytest tests/test_opportunity_pipeline_runner.py -v`
Expected: FAIL — ModuleNotFoundError

- [ ] **Step 3: 实现 runner.py**

```python
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mypeice.agents.investment.layered_opportunity_shadow import (
    DEFAULT_SHADOW_OUTPUT_PATH,
    build_shadow_pipeline_snapshot,
)
from mypeice.agents.investment.opportunity_evidence import OpportunityEvidence
from mypeice.agents.investment.opportunity_pipeline.contracts import (
    DecisionRecord,
    Top3Selection,
)
from mypeice.agents.investment.opportunity_pipeline.layers import (
    extract_context_decision,
    extract_discovery_decision,
    extract_execution_decision,
    extract_risk_decision,
    extract_score_decisions,
    extract_universe_decisions,
    select_top3,
)
from mypeice.agents.investment.risk_qualification import resolve_risk_protocol_fields

_INTERCEPTING_DISCOVERY_STATES = {"IGNORE", "WATCH"}


@dataclass(frozen=True)
class FunnelResult:
    as_of: str
    records: tuple[DecisionRecord, ...]
    ticker_summaries: dict[str, dict[str, Any]]
    funnel_metrics: dict[str, int]
    top3: Top3Selection
    shadow_payload: dict[str, Any]
    degraded: bool = False
    degraded_reason: str | None = None


def run_daily_funnel(
    *,
    evidence_records: list[OpportunityEvidence],
    account_context: dict[str, Any],
    universe_payload: dict[str, Any] | None,
    radar_by_ticker: dict[str, dict[str, Any]] | None = None,
    shadow_output_path: str | Path = DEFAULT_SHADOW_OUTPUT_PATH,
) -> FunnelResult:
    as_of = str(account_context.get("as_of") or "")
    universe_decisions = extract_universe_decisions(universe_payload)

    try:
        shadow_payload = build_shadow_pipeline_snapshot(
            evidence_records=evidence_records,
            account_context=account_context,
            radar_by_ticker=radar_by_ticker,
            output_path=shadow_output_path,
        )
    except Exception as exc:  # 整体失败：宁可空仓不输出半成品
        return FunnelResult(
            as_of=as_of,
            records=(),
            ticker_summaries={},
            funnel_metrics={layer: 0 for layer in ("L0", "L1", "L2", "L3", "L4", "L5", "L6")},
            top3=Top3Selection(entries=()),
            shadow_payload={},
            degraded=True,
            degraded_reason=f"{type(exc).__name__}: {exc}",
        )

    candidates = {
        str(c.get("ticker") or "").upper(): c
        for c in shadow_payload.get("candidates") or []
    }
    # universe 决定流水线覆盖范围；universe payload 缺失时退化为 candidates 全集（CORE 兜底）
    if universe_decisions:
        pipeline_tickers = list(universe_decisions)
    else:
        pipeline_tickers = list(candidates)

    records: list[DecisionRecord] = []
    summaries: dict[str, dict[str, Any]] = {}
    score_rows: dict[str, dict[str, Any]] = {}
    extraction_failed: set[str] = set()

    for ticker in pipeline_tickers:
        candidate = candidates.get(ticker)
        if candidate is None:
            records.append(
                DecisionRecord(
                    ticker=ticker, as_of=as_of, layer="L1_DISCOVERY",
                    verdict="DATA_MISSING", reasons=("no_candidate_evidence",),
                )
            )
            summaries[ticker] = {
                "blocked": True, "blocked_by": "L1_DISCOVERY:no_candidate_evidence",
                "eligible_for_top3": False, "rank_counterfactual": None,
                "score": None, "data_missing": True,
            }
            continue
        score_rows[ticker] = {
            "unified_score_payload": candidate.get("unified_score_payload") or {},
            "selection_features": (
                (candidate.get("unified_score_payload") or {}).get("selection_features")
                or _selection_features(candidate)
            ),
        }

    score_decisions = extract_score_decisions(score_rows) if score_rows else {}

    for ticker in pipeline_tickers:
        candidate = candidates.get(ticker)
        if candidate is None:
            continue
        try:
            universe_decision = universe_decisions.get(ticker)
            discovery = extract_discovery_decision(
                ticker=ticker,
                discovery_payload=candidate.get("discovery_payload") or {},
                risk_payload=candidate.get("risk_qualification_payload") or {},
            )
            context = extract_context_decision(
                ticker=ticker,
                context_payload=candidate.get("context_payload") or {},
            )
            score = score_decisions[ticker]
            risk_payload = candidate.get("risk_qualification_payload") or {}
            execution_payload = candidate.get("execution_qualification_payload") or {}
            protocol_fields = {
                "risk_bucket": execution_payload.get("risk_bucket") or "normal",
                "initial_tranche_multiplier": execution_payload.get("initial_tranche_multiplier") or 1.0,
                "same_day_add_allowed": execution_payload.get("same_day_add_allowed") or False,
            }
            risk = extract_risk_decision(
                ticker=ticker, risk_payload=risk_payload, protocol_fields=protocol_fields,
            )
            execution = extract_execution_decision(
                ticker=ticker, execution_payload=execution_payload,
            )
        except Exception as exc:
            extraction_failed.add(ticker)
            records.append(
                DecisionRecord(
                    ticker=ticker, as_of=as_of, layer="L1_DISCOVERY",
                    verdict="DATA_MISSING", reasons=(f"extraction_error:{type(exc).__name__}",),
                )
            )
            summaries[ticker] = {
                "blocked": True, "blocked_by": f"L1_DISCOVERY:extraction_error",
                "eligible_for_top3": False, "rank_counterfactual": None,
                "score": None, "data_missing": True,
            }
            continue

        universe_tier = universe_decision.universe if universe_decision else "CORE"
        blocked_by: str | None = None
        if discovery.state in _INTERCEPTING_DISCOVERY_STATES:
            blocked_by = f"L1_DISCOVERY:{discovery.state.lower()}"
        elif risk.blocked:
            blocked_by = f"L4_RISK:{risk.block_reason}"
        elif execution.status == "WATCH_ONLY":
            blocked_by = "L5_EXECUTION:watch_only"
        elif universe_tier != "CORE":
            blocked_by = "L0_UNIVERSE:extended_not_actionable"

        records.append(
            DecisionRecord(
                ticker=ticker, as_of=as_of, layer="L0_UNIVERSE", verdict="PASS",
                reasons=(f"universe={universe_tier}",),
            )
        )
        records.append(
            DecisionRecord(
                ticker=ticker, as_of=as_of, layer="L1_DISCOVERY",
                verdict="INTERCEPTED" if discovery.state in _INTERCEPTING_DISCOVERY_STATES else "PASS",
                reasons=(f"state={discovery.state}",) + discovery.reasons[:3],
                blocked_by=blocked_by if discovery.state in _INTERCEPTING_DISCOVERY_STATES else None,
            )
        )
        records.append(
            DecisionRecord(
                ticker=ticker, as_of=as_of, layer="L2_CONTEXT", verdict="PASS",
                reasons=(f"stance={context.stance}",) + context.evidence[:3],
            )
        )
        records.append(
            DecisionRecord(
                ticker=ticker, as_of=as_of, layer="L3_SCORE", verdict="PASS",
                reasons=(f"composite={score.composite}", f"rank={score.rank}"),
            )
        )
        records.append(
            DecisionRecord(
                ticker=ticker, as_of=as_of, layer="L4_RISK",
                verdict="INTERCEPTED" if risk.blocked else "PASS",
                reasons=(f"risk_bucket={risk.policy.risk_bucket}",) + risk.reasons[:3],
                blocked_by=f"L4_RISK:{risk.block_reason}" if risk.blocked else None,
            )
        )
        records.append(
            DecisionRecord(
                ticker=ticker, as_of=as_of, layer="L5_EXECUTION",
                verdict="INTERCEPTED" if execution.status == "WATCH_ONLY" else "PASS",
                reasons=(f"status={execution.status}",) + execution.reasons[:3],
                blocked_by="L5_EXECUTION:watch_only" if execution.status == "WATCH_ONLY" else None,
            )
        )

        summaries[ticker] = {
            "universe": universe_tier,
            "discovery_state": discovery.state,
            "context_stance": context.stance,
            "score": score.composite,
            "rank_counterfactual": score.rank,
            "risk_bucket": risk.policy.risk_bucket,
            "initial_tranche_multiplier": risk.policy.initial_tranche_multiplier,
            "same_day_add_allowed": risk.policy.same_day_add_allowed,
            "execution_status": execution.status,
            "blocked": blocked_by is not None,
            "blocked_by": blocked_by,
            "eligible_for_top3": blocked_by is None,
            "data_missing": False,
        }

    eligible = {
        ticker: bool(summary.get("eligible_for_top3"))
        for ticker, summary in summaries.items()
        if not summary.get("data_missing")
    }
    ranks = {
        ticker: score_decisions[ticker].rank
        for ticker in eligible
        if ticker in score_decisions
    }
    top3 = select_top3(ranks_by_ticker=ranks, eligible_by_ticker=eligible)
    for index, entry in enumerate(top3.entries):
        records.append(
            DecisionRecord(
                ticker=entry.ticker, as_of=as_of, layer="L6_TOP3", verdict="PASS",
                reasons=(f"top3_rank={entry.rank}", "weight=1/3"),
            )
        )

    metrics = _funnel_metrics(summaries, top3)
    return FunnelResult(
        as_of=as_of,
        records=tuple(records),
        ticker_summaries=summaries,
        funnel_metrics=metrics,
        top3=top3,
        shadow_payload=shadow_payload,
    )


def _selection_features(candidate: dict[str, Any]) -> dict[str, Any]:
    # unified input 的 selection_features 不在 candidate 顶层时从 score payload 退化提取
    payload = candidate.get("unified_score_payload") or {}
    return payload.get("selection_features") or {}


def _funnel_metrics(
    summaries: dict[str, dict[str, Any]],
    top3: Top3Selection,
) -> dict[str, int]:
    rows = [s for s in summaries.values() if not s.get("data_missing")]
    survives_l1 = [
        s for s in rows if s.get("discovery_state") not in _INTERCEPTING_DISCOVERY_STATES
    ]
    survives_l4 = [
        s for s in survives_l1
        if not str(s.get("blocked_by") or "").startswith("L4_RISK")
    ]
    survives_l5 = [s for s in survives_l4 if s.get("execution_status") != "WATCH_ONLY"]
    return {
        "L0": len(summaries),
        "L1": len(survives_l1),
        "L2": len(survives_l1),
        "L3": len(survives_l1),
        "L4": len(survives_l4),
        "L5": len(survives_l5),
        "L6": len(top3.entries),
    }
```

实现提示：`selection_features` 在 shadow candidate 里位于 `unified_inputs` 而非 candidate 顶层——实现时先打印一个真实 candidate 确认字段位置（`layered_opportunity_shadow.py:146-160` 的 candidate 结构没有直接放 selection_features，score 提取要从 `unified_score_payload` 取 `factor_contribution`/`ranking_score`，features 取不到时传空 dict，`ScoreDecision` 各分项允许 None）。**rank 一定从 `ranking_score` 排序产生，这是 counterfactual 的基础，不能省。**

- [ ] **Step 4: 运行确认通过**

Run: `python3 -m pytest tests/test_opportunity_pipeline_runner.py -v`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/opportunity_pipeline/runner.py tests/test_opportunity_pipeline_runner.py
git commit -m "feat(funnel): add daily funnel runner with soft continue and counterfactual rank"
```

---

### Task 8: snapshot.py — trace / summary / dashboard feed 落盘

**Files:**
- Create: `src/mypeice/agents/investment/opportunity_pipeline/snapshot.py`
- Modify: `tests/test_opportunity_pipeline_runner.py`（追加）

- [ ] **Step 1: 追加失败测试**

```python
import json

from mypeice.agents.investment.opportunity_pipeline.snapshot import write_funnel_snapshot


def test_write_funnel_snapshot_creates_trace_summary_and_feed(tmp_path) -> None:
    evidence = [make_evidence("PLTR"), make_evidence("MRVL")]
    universe = make_universe_payload({"PLTR": "CORE", "MRVL": "CORE"})
    result = run_daily_funnel(
        evidence_records=evidence,
        account_context=_account_context(),
        universe_payload=universe,
        radar_by_ticker={"PLTR": _radar("PLTR"), "MRVL": _radar("MRVL")},
        shadow_output_path=tmp_path / "shadow_output.json",
    )
    dashboard_file = tmp_path / "decision_funnel.json"
    dashboard_file.write_text(json.dumps({"title": "existing", "layers": []}))

    paths = write_funnel_snapshot(
        result,
        funnel_root=tmp_path / "funnel",
        dashboard_feed_path=dashboard_file,
    )

    trace = json.loads(paths["decision_trace"].read_text())
    assert trace["as_of"] == "2026-06-10"
    assert any(r["ticker"] == "PLTR" and r["layer"] == "L0_UNIVERSE" for r in trace["records"])

    summary = json.loads(paths["funnel_summary"].read_text())
    assert set(summary["funnel_metrics"]) == {"L0", "L1", "L2", "L3", "L4", "L5", "L6"}
    assert "top3" in summary and "ticker_summaries" in summary
    assert summary["degraded"] is False

    feed = json.loads(dashboard_file.read_text())
    assert feed["title"] == "existing"  # 原有 key 保留
    assert feed["funnel_attribution"]["funnel_metrics"]["L0"] == 2


def test_write_funnel_snapshot_degraded_marks_summary(tmp_path) -> None:
    result = run_daily_funnel(
        evidence_records=[object()],  # type: ignore[list-item]
        account_context=_account_context(),
        universe_payload=make_universe_payload({"PLTR": "CORE"}),
        radar_by_ticker={},
        shadow_output_path=tmp_path / "shadow_output.json",
    )
    paths = write_funnel_snapshot(result, funnel_root=tmp_path / "funnel", dashboard_feed_path=None)
    summary = json.loads(paths["funnel_summary"].read_text())
    assert summary["degraded"] is True
    assert summary["top3"] == []
```

- [ ] **Step 2: 运行确认失败**

Run: `python3 -m pytest tests/test_opportunity_pipeline_runner.py -v`
Expected: 新用例 FAIL — ImportError

- [ ] **Step 3: 实现 snapshot.py**

```python
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from mypeice.agents.investment.opportunity_pipeline.runner import FunnelResult

DEFAULT_FUNNEL_ROOT = Path("runtime/funnel")
DEFAULT_DASHBOARD_FEED_PATH = Path("data/dashboard_v2/decision_funnel.json")


def write_funnel_snapshot(
    result: FunnelResult,
    *,
    funnel_root: str | Path = DEFAULT_FUNNEL_ROOT,
    dashboard_feed_path: str | Path | None = DEFAULT_DASHBOARD_FEED_PATH,
) -> dict[str, Path]:
    day_dir = Path(funnel_root) / (result.as_of or "unknown-date")
    day_dir.mkdir(parents=True, exist_ok=True)

    trace_path = day_dir / "decision_trace.json"
    trace_path.write_text(
        json.dumps(
            {
                "as_of": result.as_of,
                "records": [asdict(record) for record in result.records],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    summary_payload = {
        "as_of": result.as_of,
        "degraded": result.degraded,
        "degraded_reason": result.degraded_reason,
        "funnel_metrics": result.funnel_metrics,
        "top3": [asdict(entry) for entry in result.top3.entries],
        "ticker_summaries": result.ticker_summaries,
    }
    summary_path = day_dir / "funnel_summary.json"
    summary_path.write_text(json.dumps(summary_payload, indent=2), encoding="utf-8")

    paths = {"decision_trace": trace_path, "funnel_summary": summary_path}

    if dashboard_feed_path is not None:
        feed_path = Path(dashboard_feed_path)
        existing: dict[str, Any] = {}
        if feed_path.exists():
            try:
                loaded = json.loads(feed_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    existing = loaded
            except Exception:
                existing = {}
        existing["funnel_attribution"] = summary_payload
        feed_path.parent.mkdir(parents=True, exist_ok=True)
        feed_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")
        paths["dashboard_feed"] = feed_path

    return paths
```

- [ ] **Step 4: 运行确认通过**

Run: `python3 -m pytest tests/test_opportunity_pipeline_runner.py -v`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add src/mypeice/agents/investment/opportunity_pipeline/snapshot.py tests/test_opportunity_pipeline_runner.py
git commit -m "feat(funnel): add daily funnel snapshot writer with dashboard feed"
```

---

### Task 9: Parity 测试 — 新旧链路语义一致

**Files:**
- Create: `tests/test_opportunity_pipeline_parity.py`

- [ ] **Step 1: 写 parity 测试**（应直接通过——runner 内部调用同一条旧链路；若失败说明提取逻辑改变了语义，必须修 runner/layers 而不是改断言）

```python
from __future__ import annotations

from mypeice.agents.investment.layered_opportunity_shadow import build_shadow_pipeline_snapshot
from mypeice.agents.investment.opportunity_pipeline.runner import run_daily_funnel
from tests.opportunity_pipeline_fixtures import make_evidence, make_universe_payload


def test_new_runner_matches_legacy_actionable_set(tmp_path) -> None:
    tickers = ["PLTR", "MRVL", "AVGO"]
    evidence = [make_evidence(t) for t in tickers]
    account = {"account_value": 100_000.0, "cash_available": 20_000.0, "as_of": "2026-06-10"}
    radar = {
        t: {"ticker": t, "score": 74.0, "has_catalyst": True, "near_breakout": True,
            "intraday_volume_ratio": 2.1}
        for t in tickers
    }

    legacy = build_shadow_pipeline_snapshot(
        evidence_records=evidence,
        account_context=account,
        radar_by_ticker=radar,
        output_path=tmp_path / "legacy.json",
    )
    result = run_daily_funnel(
        evidence_records=evidence,
        account_context=account,
        universe_payload=make_universe_payload({t: "CORE" for t in tickers}),
        radar_by_ticker=radar,
        shadow_output_path=tmp_path / "new.json",
    )

    legacy_actionable = {
        c["ticker"]
        for c in legacy["candidates"]
        if c["execution_qualification_payload"].get("actionable_today")
    }
    new_actionable = {
        t for t, s in result.ticker_summaries.items()
        if s.get("execution_status") in {"ACTIONABLE", "ADD_ALLOWED"}
    }
    assert new_actionable == legacy_actionable

    legacy_blocked = {
        c["ticker"]
        for c in legacy["candidates"]
        if c["risk_qualification_payload"].get("risk_blocked")
    }
    new_risk_blocked = {
        t for t, s in result.ticker_summaries.items()
        if str(s.get("blocked_by") or "").startswith("L4_RISK")
    }
    assert new_risk_blocked == legacy_blocked

    # 新 runner 的 shadow payload 与旧链路 candidates 同集
    assert {c["ticker"] for c in result.shadow_payload["candidates"]} == {
        c["ticker"] for c in legacy["candidates"]
    }
```

- [ ] **Step 2: 运行**

Run: `python3 -m pytest tests/test_opportunity_pipeline_parity.py -v`
Expected: PASS。若 FAIL：用 superpowers:systematic-debugging 排查 runner/layers 的提取偏差，禁止放宽断言。

- [ ] **Step 3: Commit**

```bash
git add tests/test_opportunity_pipeline_parity.py
git commit -m "test(funnel): add parity test pinning new runner to legacy shadow semantics"
```

---

### Task 10: 切换生产入口 main.py → runner

**Files:**
- Modify: `src/mypeice/api/main.py:4276-4290`（`build_shadow_pipeline_snapshot` 调用处）

- [ ] **Step 1: 替换调用**

把 `main.py` 中的：

```python
    try:
        from mypeice.agents.investment.layered_opportunity_shadow import (
            build_shadow_pipeline_snapshot,
        )
        build_shadow_pipeline_snapshot(
            evidence_records=evidence_records,
            account_context={
                "account_value": account_value,
                "cash_available": cash_available,
                "as_of": today,
            },
            radar_by_ticker=radar_by_ticker,
        )
    except Exception:
        pass
```

替换为：

```python
    try:
        from mypeice.agents.investment.opportunity_pipeline.runner import run_daily_funnel
        from mypeice.agents.investment.opportunity_pipeline.snapshot import write_funnel_snapshot
        from mypeice.agents.investment.universe_bridge import load_current_universe

        funnel_result = run_daily_funnel(
            evidence_records=evidence_records,
            account_context={
                "account_value": account_value,
                "cash_available": cash_available,
                "as_of": today,
            },
            universe_payload=load_current_universe("runtime/universe/current_universe.json"),
            radar_by_ticker=radar_by_ticker,
        )
        write_funnel_snapshot(funnel_result)
    except Exception:
        pass
```

（runner 内部仍调用 `build_shadow_pipeline_snapshot` 并写 `shadow_output.json`，旧消费方不受影响。）

- [ ] **Step 2: 全量回归**

Run: `python3 -m pytest tests/ -x -q -k "opportunity or execution_qualification or universe_bridge or shadow"`
Expected: 全部 PASS

- [ ] **Step 3: Commit**

```bash
git add src/mypeice/api/main.py
git commit -m "feat(funnel): switch production entry to opportunity pipeline runner"
```

---

### Task 11: 全量验证 + 收尾

- [ ] **Step 1: 跑全测试套件**

Run: `python3 -m pytest tests/ -q`
Expected: 全部 PASS（与 main 分支基线一致，无新增失败）

- [ ] **Step 2: 冒烟验证落盘产物**

```bash
python3 - <<'EOF'
import json
from pathlib import Path
from tests.opportunity_pipeline_fixtures import make_evidence, make_universe_payload
from mypeice.agents.investment.opportunity_pipeline.runner import run_daily_funnel
from mypeice.agents.investment.opportunity_pipeline.snapshot import write_funnel_snapshot

result = run_daily_funnel(
    evidence_records=[make_evidence("PLTR"), make_evidence("MRVL")],
    account_context={"account_value": 100_000.0, "cash_available": 20_000.0, "as_of": "2026-06-10"},
    universe_payload=make_universe_payload({"PLTR": "CORE", "MRVL": "CORE"}),
    radar_by_ticker={t: {"ticker": t, "score": 74.0, "has_catalyst": True, "near_breakout": True, "intraday_volume_ratio": 2.1} for t in ["PLTR", "MRVL"]},
    shadow_output_path="/tmp/funnel_smoke_shadow.json",
)
paths = write_funnel_snapshot(result, funnel_root="/tmp/funnel_smoke", dashboard_feed_path=None)
print("metrics:", result.funnel_metrics)
print("top3:", [e.ticker for e in result.top3.entries])
print(json.loads(paths["funnel_summary"].read_text())["funnel_metrics"])
EOF
```

Expected: 打印 7 层 metrics，无异常。

- [ ] **Step 3: Commit（如有残留改动）并汇报**

```bash
git status --short
```

---

## Self-Review 结论

- Spec 覆盖：契约（Task 1）、Risk 迁出（Task 2）、PositionPolicy + allocator（Task 1/3）、L0-L6 提取（Task 4-6）、soft continue + counterfactual（Task 7）、Funnel Metrics（Task 7）、Core Trace 落盘 + dashboard feed（Task 8）、Parity（Task 9）、生产入口（Task 10）。Spec 中 "shadow_live 喂数" 由 runner 保写 `shadow_output.json`（旧消费方不变）覆盖；forward outcome 沿用现有 tracker，无代码改动。
- L7 Shadow 无独立 task：spec 明确复用现有 shadow_live，不新建。
- 类型一致性：`PositionPolicy` 字段三处（contracts/Task2 协议字段/allocator）命名一致；`FunnelResult` 字段在 Task 7/8 一致。
