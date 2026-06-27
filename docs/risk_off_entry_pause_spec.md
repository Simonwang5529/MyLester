# Risk-Off Entry Pause — Spec(74票 opportunity engine 的新增门)

**日期**: 2026-06-16
**作用对象**: live shadow-live 引擎(`scripts/phase13_schwab_shadow_live.py` + `paper_execution_simulator.py`)
**一句话**: market 进入长期或短期 risk-off 时,**停止开新仓**;已有持仓照旧由现有出场规则管理。不碰选股,不强制卖出。

---

## 0. 目标与边界

- **做**:在引擎"决定开新仓"前加一道 regime gate。risk-off → 所有**新进场**(initial probe + follow-through add)被 block,reason=`risk_off_pause`。
- **不做**:① 不动选股/打分(选股为当下而生,正交);② **不主动卖**(应税户卖出=实现收益=缴税,C1 已证这会吃光超额;出场只走引擎原有止损);③ 不碰执行撮合逻辑。
- **它给你**:不再往烂行情里送新钱——精确修复已记录的失败模式(risk-off 段 1胜10负,引擎照开新仓接刀)。
- **它不给你**:不在不交税前提下给存量减仓;真崩盘里存量靠现有 trailing/hard/time stop 扛。

---

## 1. 行为定义

```
每个 decision run:
  risk_off = compute_risk_off_state()        # 见 §2
  if risk_off and cfg.risk_off_pause_enabled and not override_active:
      所有 ENTRY 候选(initial probe + add)→ blocked_reason="risk_off_pause"
  exit 候选不受影响,永远照常评估
```

- **initial probe**(开新票)risk-off 必停。
- **follow-through add**(加仓已持有)默认也停(`risk_off_pause_adds=True`);加仓也是买、也是接刀。设 False 可只停新票、保留加仓。
- **exits**(trailing / hard / time stop)**永不被此门影响**——它们走 `exit_candidates` 独立路径。

---

## 2. Risk-Off 信号(双层)

### 2.1 Long-term risk-off = QQQ vs 200DMA

长期层是低频、公开、抗噪的熊市总闸:

```
fetch QQQ 日线收盘 最近 ~250 根
sma200 = mean(last 200 closes)
long_term_risk_off = last_close < sma200

# 滞回防 whipsaw:
- 进入 risk_off:raw_risk_off 连续 cfg.risk_off_confirm_days 天成立(默认 1)
- 退出 risk_off:last_close 重新 ≥ sma200(收回 200 线)即恢复 risk_on
```

### 2.2 Short-term risk-off = bad-tape entry brake

短期层用于匹配 15m/30m entry cadence,防止当天/近几天 tape 已坏时继续开新仓:

```
sma20 = mean(last 20 closes)
return_3d = last_close / close_3_sessions_ago - 1

RISK_OFF_SHORT:
  last_close < sma20
  AND return_3d <= cfg.short_term_risk_drawdown_pct   # 默认 -2.5%

RISK_WARNING_SHORT:
  last_close < sma20
  OR return_3d <= cfg.short_term_risk_drawdown_pct
```

- `RISK_OFF_SHORT` 不再硬暂停新 BUY;它进入 entry-gate 降级:默认 `max_new_buys_per_day=1`,size multiplier=`0.5`。
- `RISK_WARNING_SHORT` 先只记录在 `risk_off_state`;当前不硬停买、不降级。
- **数据源**:复用现有 yfinance 日线(参考 `scripts/macro_discipline_allocator_ab.py` 的 `yf.download('QQQ', interval='1d')`),或 Schwab daily price_history。**每天只需算一次**,结果缓存到 `runtime/shadow_live/risk_off_state.json`(date, last_close, sma200, sma20, return_3d, risk_off, long_term_risk_off, short_term_risk_state, source, computed_at)。
- **取不到数据 → fail-open**(risk_off=False,照常交易),并记 `risk_off_signal_error`。宁可不挡,不可误挡到无法交易。

**可选后续扩展**:池子广度作为 OR 或 warning 条件——`74 票里跌破各自 20/50DMA 的比例` 也进入 short-term regime,catch 池子专属的崩盘(QQQ 没事但主题池先崩)。需要拉 74 票日线,成本更高,先不让它硬 gate。

---

## 3. 插入点(具体到代码)

`scripts/phase13_schwab_shadow_live.py`,现有顺序(约 line 130–152):

```python
exit_candidates, exit_reviews = _exit_candidates_from_open_positions(...)   # 出场,独立
candidates = _apply_open_price_entry_filter(candidates, quotes=quotes)
# ↓↓↓ 新增一行:risk-off 门只作用于 entry candidates ↓↓↓
candidates, risk_off_state = _apply_risk_off_entry_pause(candidates, cfg=cfg, run_timestamp=run_ts)
gated_candidates, gate_blocks = apply_portfolio_execution_gate(candidates, ...)
result = simulate_shadow_run([*exit_candidates, *gated_candidates], ...)
```

**关键**:门只套在 `candidates`(进场)上,`exit_candidates` 原样进 `simulate_shadow_run` → 出场不受影响,自动满足"停买不停卖"。

新函数:
```python
def _apply_risk_off_entry_pause(candidates, *, cfg, run_timestamp):
    state = compute_risk_off_state(cfg=cfg, as_of=run_timestamp)
    if not (cfg.risk_off_pause_enabled and state["risk_off"] and not _override_active()):
        return candidates, state
    for row in candidates:
        is_add = bool(row.get("followthrough_add_eligible"))
        if is_add and not cfg.risk_off_pause_adds:
            continue
        row["blocked_reason"] = row.get("blocked_reason") or "risk_off_pause"
        row["risk_off_paused"] = True
    return candidates, state
```

(`blocked_reason="risk_off_pause"` 复用现有 block-reason 机制,后段 `simulate_shadow_run` 已会因 `blocked_reason` 非空而跳过开仓。)

---

## 4. Config 字段(加到 `ShadowLiveConfig`)

```python
risk_off_pause_enabled: bool = True
risk_off_signal: str = "qqq_200dma"        # 预留扩展
risk_off_index_symbol: str = "QQQ"
risk_off_ma_days: int = 200
risk_off_confirm_days: int = 1              # 进入 risk_off 的连续确认天数
risk_off_pause_adds: bool = True            # True=加仓也停;False=只停新票
short_term_risk_off_enabled: bool = True
short_term_risk_ma_days: int = 20
short_term_risk_return_days: int = 3
short_term_risk_drawdown_pct: float = -0.025
short_term_risk_max_new_buys_per_day: int = 1
short_term_risk_size_multiplier: float = 0.50
```

---

## 5. Override + 日志(Discipline-lite)

- **每个 run 记一条 regime 行**(写进 daily_report / `risk_off_state.json`):
  `{date, risk_off, long_term_risk_off, short_term_risk_state, short_term_reasons, last_close, sma200, sma20, return_3d, confirm_days_met, action: "PAUSE_ENTRIES"|"REDUCE_ENTRIES"|"NORMAL", paused_count, short_term_entry_control}`。
- **手动 override**:文件 `runtime/shadow_live/risk_off_override.json`(`{"force_allow_entries": true, "reason": "...", "set_at": ...}`)存在且为 true 时,门放行,但每个被放行的进场标 `risk_off_override=True` 并记日志 `DISCRETIONARY_OVERRIDE`。
- 只有这个 override 能解除暂停;情绪不能。override 日志就是事后复盘"纪律破在哪"的数据。

---

## 6. 单测(必须覆盖)

1. risk_off=True → 所有 initial probe 候选 `blocked_reason="risk_off_pause"`;exit 候选不带该 reason。
2. risk_off=True 且 `risk_off_pause_adds=False` → add 候选放行、initial 仍被停。
3. risk_off=False → 候选原样,无 `risk_off_pause`。
4. 长期信号:close < sma200 且连续 ≥ confirm_days → long_term_risk_off=True;收回 200 线 → long_term_risk_off=False。
5. 长期 confirm_days=2,只跌破 1 天且 short-term disabled → 仍 risk_on(滞回生效)。
6. 数据取不到 → fail-open(risk_off=False)+ 记 error,不抛异常。
7. override force_allow=true 且 risk_off=True → 进场放行 + 标 `risk_off_override`。
8. 短期信号:QQQ < 20DMA 且 3日跌幅 <= -2.5% → `RISK_OFF_SHORT`,risk_off=True,但 action=`REDUCE_ENTRIES`;只允许少数最高优先级 BUY 且缩 size。
9. 短期 warning:只满足 QQQ < 20DMA 或 3日跌幅条件之一 → `RISK_WARNING_SHORT`,risk_off=False,先不硬停。

---

## 7. 验收 / 验证

- **离线复跑**(用 P2 那套 `scripts/opportunity_timing_portfolio_audit.py` 的 `no_new_entry` 口径作对照):带门 vs 不带门,在 2025Q1 / 2025-11 / 2026Q1 三段 risk-off,确认带门那版**回撤更浅、risk-off 段不再一串新开仓被止损**。注意只看**相对差**(benchmark bug 未修,绝对数不可信)。
- **live 冒烟**:手动把 `risk_off_state.json` 置 risk_off=true 跑一次,确认当天 0 新开仓、exit 仍正常、日志有 `PAUSE_ENTRIES`。

---

## 8. 护栏

- 门只 block 进场,**永不触发卖出**。
- 不改 candidates 的打分/排名/选择,只改"准不准开仓"。
- fail-open:信号异常时默认放行,不能因为信号挂了把引擎锁死。
- hard pause 只由 long-term risk-off 触发;`RISK_OFF_SHORT` 是 entry-gate 降级;`RISK_WARNING_SHORT` 当前只是观测输入。

---

## 9. 工作量预估

- 1 个信号函数 + 缓存(`compute_risk_off_state`)
- 1 个门函数(`_apply_risk_off_entry_pause`)+ 1 行接线
- 6 个 config 字段 + 7 个单测 + override 文件读取
- 不碰撮合、不碰选股、不碰出场。属于小而隔离的改动。
