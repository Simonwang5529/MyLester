# Setup Maturity Score (#2) — Spec(pool intelligence 第二层)

**日期**: 2026-06-16
**作用对象**: `STAGE_1_BASE` / `STAGE_2_ADVANCE` 的池内票(由 #1 `structural_stage_monitor` 标定)
**一句话**: 在 #1 结构周期之后,判断这些票是否已进入"可重点盯"的形态成熟状态,输出 `SETUP_READY / EARLY / EXTENDED / BROKEN / NOT_SCORED`。**纯观察层,不碰 selector,不做买入判断。**

---

## 0. 目标与边界

- **做**: 把 #1 标为 `STAGE_1_BASE` / `STAGE_2_ADVANCE` 的票,按形态成熟度再切一刀 → 告诉用户"哪些成熟可盯、哪些追高、哪些坏了"。
- **不做**: ① 不接 selector / 不进 ranking;② 不产生买入或下单信号;③ 不碰 #1 的 stage 判定;④ Stage 3/4 默认不打分。
- **定位**: watchlist curation 的第二层。它是 [pool_intelligence_layer_upgrade_plan.md](pool_intelligence_layer_upgrade_plan.md) 漏斗里 `structural_stage → setup_maturity → ORB/VWAP → risk-off → execution` 的第二格,**与 grader-selector 并行,永不作为 selector 排序输入**。
- **验收**: 不是 P&L,是"分布合理 + 可解释"(见 §8)。

---

## 1. 管线位置 / 输入 / 输出

```
#1 structural_stage artifact (stage 闸门)
        +
PriceService 日线 OHLCV (形态计算)
        ↓
setup_maturity_score
        ↓
SETUP_READY / EARLY / EXTENDED / BROKEN / NOT_SCORED  (+ 支撑字段)
        ↓
shadow artifact + dashboard lane (observation-only)
```

**输入**:
- **#1 stage artifact(canonical)**: `runtime/pool_intelligence/structural_stage_shadow.json` — **确定性单一来源,直接按此路径读**,不复用 dashboard 的 mtime-候选选择逻辑。只取其中每票的 `stage` 作为闸门(以及 `structure` 作辅助)。
- **日线 OHLCV**: 每票约 1 年(≥ 252 交易日),经 `PriceService` 自行拉取。**#1 artifact 不含原始 bar,box/VCP/extension 全靠 #2 自己拉。**
- **QQQ 日线**: 算 RS line。
- **universe**: 当前 74 池(`runtime/universe/current_universe.json`)。

**契约**: #1 artifact = stage 闸门;PriceService = 形态数据源。两者解耦。

---

## 2. Label 定义 + 优先级

**优先级(从高到低,命中即返回,避免撞车)**:

```
1. NOT_SCORED   — stage 不是 STAGE_1_BASE/STAGE_2_ADVANCE,或日线数据不足
2. ERROR        — provider 单票失败(fail-open,不崩整池)
3. BROKEN       — 结构失败(跌破 box low / 关键均线 + 结构转弱)
4. EXTENDED     — 离 20/50DMA 太远(不适合追,非坏票)
5. SETUP_READY  — 形态成熟、贴 box high、VCP+RS 齐全、未延伸、未坏
6. EARLY        — stage 合格、未坏未延伸,但 ready 条件不完整
```

逐条:

- **NOT_SCORED**: #1 stage ∉ {`STAGE_1_BASE`,`STAGE_2_ADVANCE`}(即 Stage 3/4/INSUFFICIENT/ERROR);或自身日线 < 阈值。Stage 3/4 永远落这里,除非将来单开 watch-only 例外。
- **ERROR**: 该票 OHLCV 拉取/计算抛异常 → 输出 ERROR payload,继续跑其余票。
- **BROKEN**: `close < box_low * (1 - break_buffer)`;或 price 重新跌破 50DMA 且 #1 `structure` 非 `HH_HL`。
- **EXTENDED**: `dist_to_20dma_pct > ext_20dma_max`(默认 12%)或 `dist_to_50dma_pct > ext_50dma_max`(默认 20%)。**非坏票,只是"等回撤/等整理"。**
- **SETUP_READY**(全部满足):
  - stage ∈ {`STAGE_1_BASE`,`STAGE_2_ADVANCE`}
  - **box 是"守住的盘整"**(见 §3 关键修正),且 `dist_to_box_high_pct ∈ [-3%, +2%]`
  - `recent_contraction_range_pct ≤ tight_box_max`(最后收缩窗窄幅盘整;`box_width_pct` 只做描述字段)
  - VCP ≥ 2 段收缩,且回撤深度递减
  - 最近收缩窗成交量相对前期 base 干涸
  - RS line 接近/创 52w high,或 RS 正在改善且位于 52w 区间上半部
  - 未 EXTENDED 且未 BROKEN
- **EARLY**: stage 合格、未 broken、未 extended,但 VCP/box/RS 条件不完整。

---

## 3. v1 算法(可解释、稳定、不追求完美 pivot)

**Darvas box(含关键修正,防 SETUP_READY 泛滥)**:
- 候选 `box_high` = 最近 `box_lookback`(默认 40 日)内的最高 high,**且该高点须在 ≥ `box_hold_days`(默认 5)日前设立、之后未被显著突破**(`close ≤ box_high * (1 + 0.01)`)。→ 这强制 box_high 是"守住的阻力",不是"今天的新高"。
- `box_low` = 同窗口最低 low。
- `box_width_pct = (box_high - box_low) / box_high`。仅描述整段 base 宽度,不做 READY gate。
- `recent_contraction_range_pct = 最近 recent_contraction_days(默认 15 日) high-low range / close`。READY tightness 用这个字段,避免把 40 日完整 base 宽度误当最后 coil。
- `dist_to_box_high_pct = close / box_high - 1`。
- `box_low_broken = close < box_low * (1 - break_buffer)`。
- **若不存在"守住的高点"(价格持续创新高)→ box 不成立 → 不可能 SETUP_READY**(多半会落 EARLY 或 EXTENDED)。这正是修正的目的:正在单边创新高的票不是 Darvas setup。

**Extension**:
- `dist_to_20dma_pct = close / sma20 - 1`
- `dist_to_50dma_pct = close / sma50 - 1`
- `extended = dist_to_20dma_pct > ext_20dma_max or dist_to_50dma_pct > ext_50dma_max`

**RS line new high**:
- `rs = ticker_close / qqq_close`(按日对齐)
- 最近 252 日 RS 高点/低点
- `rs_new_high_52w = 当前 rs >= 252日高点`;`rs_near_high = 当前 rs >= 252日高点 * rs_near_high_ratio`
- `rs_range_position_52w = (当前 rs - 252日低点) / (252日高点 - 252日低点)`
- `rs_improving_qualified = rs_slope_20d > 0 且 rs_range_position_52w >= 0.50`
- SETUP_READY 接受 near/new high 或 improving-qualified。原因: QQQ 领涨 regime 中,绝对 RS 新高会系统性偏少。

**VCP 初版(粗但够观察)**:
- 取最近 60 日,切成 3 个 20 日窗口。
- `contraction_count` = 相邻窗口最大回撤深度递减的段数。
- `depth_sequence_ok` = 三段最大回撤深度单调递减。
- `volume_sequence_dryup` = 三段平均成交量单调递减(或末段明显低于首段),仅保留为解释字段。
- `recent_volume_dryup` = 最近 recent_contraction_days 平均成交量 ≤ 前期 base 平均成交量 × volume_dryup_ratio。
- `volume_dryup` = `recent_volume_dryup`。READY 用最近收缩窗成交量,与 `recent_contraction_range_pct` 对齐。
- 标注: 这不是真 pivot-based VCP,窗口边界敏感,是第一版 shadow 观察用;后续校准。

---

## 4. Config / 阈值(conservative defaults;均为校准旋钮)

```python
@dataclass(frozen=True)
class SetupMaturityThresholds:
    box_lookback_days: int = 40
    box_hold_days: int = 5            # box_high 须 ≥ 此天数前设立(防新高冒充盘整)
    tight_box_max: float = 0.15       # recent contraction 窄幅上限
    recent_contraction_days: int = 15
    volume_dryup_ratio: float = 0.85
    near_box_high_low: float = -0.03  # dist_to_box_high 下界
    near_box_high_up: float = 0.02    # dist_to_box_high 上界
    break_buffer: float = 0.01        # 跌破 box_low 的缓冲
    ext_20dma_max: float = 0.12       # 距 20DMA 延伸上限
    ext_50dma_max: float = 0.20       # 距 50DMA 延伸上限
    vcp_window_days: int = 20
    vcp_windows: int = 3
    rs_lookback_days: int = 252
    rs_near_high_ratio: float = 0.95
    rs_improving_range_min: float = 0.50
    rs_improving_slope_min: float = 0.0
    min_daily_bars: int = 60
```

> 校准纪律同 #1:先 conservative,跑出真实分布,再按"ready 不泛滥 / 延伸票不被打 ready / 坏票必 broken"校准,**不调到偏好票归位为止**。

---

## 5. 输出 schema(每票)

```json
{
  "ticker": "NVDA",
  "stage": "STAGE_2_ADVANCE",
  "setup_label": "SETUP_READY",
  "vcp": {"contraction_count": 3, "depth_sequence_ok": true, "volume_dryup": true, "recent_contraction_depth_pct": 0.07},
  "darvas_box": {"box_high": 143.8, "box_low": 132.1, "box_width_pct": 0.081, "dist_to_box_high_pct": 0.012, "box_high_held": true, "box_low_broken": false},
  "rs": {"rs_new_high_52w": true, "rs_near_high": true, "rs_slope_20d": 0.04},
  "extension": {"dist_to_20dma_pct": 0.035, "dist_to_50dma_pct": 0.092, "extended": false},
  "reasons": ["box_high_held", "vcp_2plus_contractions", "rs_near_52w_high", "not_extended"],
  "observation_only": true,
  "selector_gate_enabled": false
}
```

artifact 顶层: `artifact_name`, `generated_at`, `as_of`, `stage_artifact_source`, `observation_only=true`, `selector_gate_enabled=false`, `participates_in_recommendation=false`, `setups: [...]`。

---

## 6. Dashboard lane

接在 `market_intelligence.pool_intelligence` 旁:

```json
"setup_maturity": {
  "observation_only": true,
  "selector_gate_enabled": false,
  "participates_in_recommendation": false,
  "label_counts": {"SETUP_READY": 8, "EARLY": 17, "EXTENDED": 11, "BROKEN": 4, "NOT_SCORED": 34},
  "ready_watchlist": ["...少数重点观察票..."]
}
```

`ready_watchlist` 是给用户的实际产出(那几只值得盯的)。

---

## 7. 测试(TDD,先红后绿)

1. stage = Stage 3/4(或 INSUFFICIENT)→ `NOT_SCORED`。
2. 跌破 box low(超 break_buffer)→ `BROKEN`。
3. 距 20/50DMA 超阈值 → `EXTENDED`。
4. 收缩递减 + 最近收缩窗量能干涸 + 守住的 box + 贴 box high + RS near/new/improving + 未延伸 → `SETUP_READY`。
5. stage 合格但条件不完整、未坏未延伸 → `EARLY`。
6. **优先级**: 同时"跌破 box low"且"距均线很远" → 必须 `BROKEN`(不是 EXTENDED)。
7. **box 修正**: 持续创新高(无守住高点)的票 → **不得** `SETUP_READY`。
8. provider 单票失败 → `ERROR` + 不崩整池(fail-open)。
9. **recent-contraction 修正**: 40 日 box 很宽但最后 15 日价格/成交量已收缩 → 不应被整段 base 宽度或 60 日成交量序列误杀。
10. **RS regime 修正**: RS 未接近绝对 52w 高点,但 20 日改善且位于 52w 区间上半部 → 可通过 RS 条件。

---

## 8. 验收标准(非 P&L)

- `SETUP_READY` 数量是**少数**(目标 ≤ ~10/35),不泛滥。
- 明显延伸的票(如距 20DMA > 12%)不被打 ready。
- 明显跌破结构的票必 `BROKEN`。
- Stage 3/4 不进成熟度判断(全 `NOT_SCORED`)。
- 每票 `reasons` 能解释为何 ready/early/extended/broken。
- 与 #1 一致:**肉眼对得上**(ready 的票看着确实在收口/贴阻力,extended 的确实追高)。

---

## 9. 不做 / 留 v2

- 真 pivot-based VCP、多 box 嵌套、关键支撑自动识别。
- Stage-1 ready(突破前)vs Stage-2 ready(顺势回踩)的语义区分——v1 统一处理,v2 再分。
- 任何 selector / sizing / execution 接线。
- 把 setup_label 变成硬门——须先 observation 证明,再议(同 #1、同 sector_flow 的纪律)。
