# Agent Risk System Design

**Date:** 2026-06-01  
**Status:** Approved — pending implementation  
**Scope:** Add exit planning, risk-based sizing, trade journal, enriched scoring, earnings filter, and regime overhaul to the existing `WeeklyPlanService` pipeline.

---

## Summary

The current agent is a momentum-ranking dashboard: it scores candidates well but lacks the three behaviors required for a complete trading system — exit plans, risk-based position sizing, and outcome tracking. This design adds all three without restructuring existing services, using iterative enrichment (Approach B).

---

## Section 1 — Scoring changes (`dynamic_core.py`)

### Overextension penalty

Applied after raw score computation in `score_pool()`:

```python
overextension_penalty = (
    0.10 * max(0, ret_1m - 0.25) +
    0.10 * max(0, ret_3m - 0.60)
)
final_score = raw_score - overextension_penalty
```

A name up 43%/1m is penalized ~0.018 points. Not a veto — prevents max-weighting the most overheated ticker.

### News signal: two layers

**SEC filing / earnings call / press release** → `fundamental_event_score` (separate field; not mixed into sentiment).

**Everything else** → `news_sentiment_score` using the multi-factor formula:

```
final_news_impact = sentiment_score × source_weight × event_weight × recency_weight × novelty_weight
```

### SOURCE_WEIGHTS

```python
SOURCE_WEIGHTS = {
    # Official
    "sec_filing": 1.00, "earnings_call": 0.90, "company_press_release": 0.75,
    # High-quality wires
    "reuters": 0.85, "bloomberg": 0.85, "ap": 0.80, "wsj": 0.80, "ft": 0.80,
    # Analyst-derived
    "analyst": 0.55,
    # Aggregators / retail media
    "zacks": 0.40, "investopedia": 0.40, "seeking_alpha": 0.35,
    "yahoo": 0.30, "marketbeat": 0.30, "benzinga": 0.30, "motley_fool": 0.30,
    # Social / noisy
    "stocktwits": 0.15, "reddit": 0.10, "x_twitter": 0.10,
    # Fallback
    "unknown": 0.20,
}
```

### EVENT_WEIGHTS

```python
EVENT_WEIGHTS = {
    "earnings_beat_raise": 1.00, "earnings_miss_cut": 1.00,
    "guidance_raise": 0.95, "guidance_cut": 0.95, "sec_investigation": 0.90,
    "major_customer_win": 0.80, "product_launch": 0.55,
    "analyst_upgrade": 0.55, "analyst_price_target_raise": 0.35,
    "generic_ai_article": 0.20,
}
```

### ANALYST_EVENT_WEIGHTS (replaces flat analyst=0.55)

```python
ANALYST_EVENT_WEIGHTS = {
    "downgrade": 0.70, "upgrade": 0.65,
    "price_target_cut": 0.50, "initiation_buy": 0.50,
    "price_target_raise": 0.45, "reiterate": 0.25,
}
```

### RECENCY_WEIGHTS

```python
RECENCY_WEIGHTS = {"0_24h": 1.00, "1_3d": 0.70, "4_7d": 0.45, "8_14d": 0.25, "15d_plus": 0.10}
```

### Deduplication

```python
event_key = hash(ticker + event_type + normalized_title + event_date)
# Duplicates decay: effective_weight = source_weight / sqrt(duplicate_count)
```

---

## Section 2 — Allocation changes (`allocation.py`)

### 5-tier entry status

Replaces binary `buy`/`hold`/`avoid`:

| Status | Condition |
|--------|-----------|
| `buy_now` | underweight + score high + not overextended + no earnings block |
| `buy_pullback` | good score but `ret_1m > 25%` — wait for 10/20d MA touch |
| `hold_existing` | at-weight, currently owned, don't add |
| `watch_only` | logic exists, price not right or earnings approaching |
| `avoid` | regime/AI block, overweight, or failing filter |

### Risk-based position sizing

Replaces fixed dollar amounts:

```python
risk_per_share = entry_price - initial_stop
max_loss_dollars = account_value * account_risk_pct   # default 0.0075
position_size_shares = floor(max_loss_dollars / risk_per_share)
position_size_dollars = position_size_shares * entry_price
```

### ATR-based stop

`swing_low` = lowest intraday low over the past 20 trading days.

```python
atr_stop = entry_zone - 2.0 * atr_14
swing_stop = swing_low * 0.98
pct_stop = entry_zone * (1 - risk_profile.stop_loss_pct)
```

Stop preference: `buy_now` → tighter of ATR/swing; `buy_pullback` → swing_low.  
Minimum stop distance: 6%. Maximum: 20% (position size shrinks sharply above 15%).

### New `buy_plan` row fields

`entry_status`, `stop_price`, `stop_basis` (atr/swing_low/pct_fallback), `max_loss_dollars`, `account_risk_pct`, `risk_per_share`.

---

## Section 3 — Earnings filter + market regime

### Earnings risk filter (`entry_timing.py` owns all logic)

```python
PRE_EARNINGS_BLOCK_DAYS = 3
POST_EARNINGS_CONFIRM_DAYS = 2
POST_EARNINGS_VOLUME_MULT = 1.5
POST_EARNINGS_GAP_MIN = 0.03
```

**Pre-earnings:** `entry_status = "watch_only"` if earnings within 3 trading days. Blocks new entries only — existing holdings get `hold_or_trim` note, not auto-exit.

**Post-earnings `buy_now` requires all of:**
```python
0 <= days_since_earnings <= 2
gap_pct >= 0.03          # gap = open / prev_close - 1
volume >= 1.5 * avg_volume_20d
close > open
close >= day_high * 0.75 + day_low * 0.25   # upper 25% of day range
```

`entry_timing.py` outputs structured fields (`entry_status`, `entry_blocked`, `entry_block_reason`, `days_to_earnings`). `weekly_plan.py` only translates these — never re-calculates.

### Market regime (`classify_market_regime()` replaces `_market_regime()`)

```python
def classify_market_regime(qqq_close, qqq_sma50, qqq_sma200, qqq_drawdown_20d):
    above_50 = qqq_close > qqq_sma50
    above_200 = qqq_close > qqq_sma200
    trend_up = qqq_sma50 > qqq_sma200

    if qqq_drawdown_20d <= -0.08 or not above_200:
        state, style, dyn, alpha = "defensive", "slow", 0.0, 0.0
    elif not above_50 or not trend_up:
        state, style, dyn, alpha = "cautious", "staged", 0.5, 0.0
    else:
        state, style, dyn, alpha = "risk_on", "normal", 1.0, 1.0

    return {
        "state": state,
        "qqq_close": ..., "qqq_sma50": ..., "qqq_sma200": ...,
        "qqq_drawdown_20d": ...,
        "qqq_distance_to_sma50": (qqq_close - qqq_sma50) / qqq_sma50,
        "qqq_distance_to_sma200": (qqq_close - qqq_sma200) / qqq_sma200,
        "multipliers": {
            "core_multiplier": 1.0,
            "dynamic_multiplier": dyn,
            "alpha_lab_multiplier": alpha,
        },
        "core_deploy_style": style,
        "reason": "...",
    }
```

Core is never blocked — only deploy style changes (normal / staged / slow).

---

## Section 4 — Exit plan module (`exit_plan.py`)

**Philosophy: deterministic-first, LLM-second.**

Code precomputes three candidate stops; LLM picks the `stop_basis` string only. `initial_stop = candidate_stops[stop_basis]` — no hallucinated prices.

### Output schema

```python
{
    "id": uuid,
    "ticker": "PLTR",
    "entry_status": "buy_now",
    "entry_zone": 160.65,
    "candidate_stops": {"atr": 148.20, "swing_low": 145.20, "pct_fallback": 128.52},
    "initial_stop": 145.20,
    "stop_basis": "swing_low",
    "stop_distance_pct": 0.0962,
    "risk_per_share": 15.45,
    "account_risk_pct": 0.0075,
    "max_loss_dollars": 300.00,
    "position_size_shares": 19,
    "position_size_dollars": 3052.35,
    "take_profit_1": 183.83,   # entry + 1.5 × risk_per_share, capped +10–18%
    "take_profit_1_basis": "1.5R",
    "take_profit_2": 199.28,   # entry + 2.5 × risk_per_share, capped +18–30%
    "take_profit_2_basis": "2.5R",
    "trailing_stop": {
        "activation": {"type": "profit_pct", "value": 0.15},
        "rule": {"type": "close_below_ema", "ema_days": 10},
    },
    "max_holding_days": 15,
    "rationale": "one sentence from LLM",
    "generated_by": "anthropic",   # or "openai" or "fallback"
}
```

### Fallback (`build_fallback_exit_plan()`)

Used when no LLM key is available. Chooses wider of ATR/swing-low but never wider than pct_fallback. See approved `build_fallback_exit_plan()` function signature from design review.

### LLM prompt contract

LLM receives: ticker, entry_zone, ATR(14), candidate_stops dict, momentum (1m/3m), top-3 news headlines, account_risk_pct.  
LLM outputs: `stop_basis` (one of three keys) + `rationale` (one sentence) + `max_holding_days` (int).  
All prices are resolved by code, not LLM.

---

## Section 5 — Trade journal (`journal.py`)

### Two DB tables

**`trade_recommendations`**
```
id, recorded_at, plan_id, ticker, entry_status, entry_zone, score,
stop_price, tp1, tp2, max_holding_days, strategy_layer (core|dynamic|alpha_lab),
recommendation_key (unique hash), resolved
```

**`actual_trades`**
```
id, broker, account_id_hash, ticker, side, quantity, execution_price,
executed_at, order_id_hash, linked_recommendation_id, link_confidence, manual_override_allowed
```

### Idempotency key

```python
recommendation_key = hash(plan_date + ticker + strategy_layer + entry_status + round(entry_zone, 2))
```

DB unique constraint on `recommendation_key`. `record_recommendations()` is an upsert.

### Linking confidence

```python
link_confidence = "high"    # same ticker, within 1 trading day, fill within 2% of entry_zone
link_confidence = "medium"  # same ticker, within 3 trading days
link_confidence = "low"     # otherwise
```

`manual_override_allowed = True` always.

### Audit metrics (per recommendation)

`ret_7d`, `ret_14d`, `ret_30d`, `max_drawdown`, `max_gain`, `hit_tp1`, `hit_tp2`, `hit_stop`, `outcome` (tp1_hit|tp2_hit|stop_hit|expired|open), `r_multiple_final`, `initial_risk_dollars`.

### Weekly summary shape

```python
"journal_summary": {
    "recommendation_summary": {
        "open_recommendations": 4,
        "closed_30d": 12,
        "win_rate_30d": 0.58,
        "avg_return_30d": 0.094,
        "avg_r_multiple_30d": 0.42,
        "expectancy_r_30d": 0.31,
        "profit_factor_30d": 1.65,
        "score_signal_correlation": 0.41,
    },
    "execution_summary": {
        "linked_actual_trades_30d": 7,
        "followed_plan_rate": 0.71,
        "avg_entry_slippage_pct": 0.012,
        "manual_override_count": 2,
    },
    "alpha_lab": {
        "phase": 1,
        "closed_trades_60d": 3,
        "win_rate_60d": 0.67,
        "expectancy_r_60d": None,
        "profit_factor_60d": None,
        "phase_progress": "3/10 alpha-lab trades closed — needs 7 more to evaluate promotion",
    },
}
```

### Alpha-lab phase promotion

Requires ALL of: ≥ 10 closed alpha-lab trades AND 60 calendar days have elapsed AND `win_rate ≥ 0.55` AND `expectancy_r > 0` AND `profit_factor ≥ 1.25` AND `max_drawdown > −0.10`. At most one promotion per 30 days.

Demotion tiers: Phase 3 → Phase 2 (if 30d P&L < 0); Phase 2 → freeze; Phase 1 → stay.

---

## Section 6 — Wiring (`weekly_plan.py`)

### New constructor dependencies

```python
exit_plan_service: ExitPlanService | None = None   # default: NoOpExitPlanService()
journal_service: JournalService | None = None      # default: NoOpJournalService()
```

No-op defaults keep `generate()` free of `if service is not None` guards.

### `generate()` execution order

```
1. classify_market_regime()           → regime + multipliers + core_deploy_style
2. score_universe()                   → scored candidates
3. build_targets()                    → strategic target weights
4. entry_timing_service.evaluate()    → entry_statuses (earnings, overextension, pullback)
5. allocation_service.build()         → executable allocation using final entry_statuses
6. exit_plan_service.generate()       → plans for buy_now / buy_pullback rows only
7. _build_actions()                   → action items
8. journal_service.upsert()           → idempotent write using recommendation_key
9. journal_service.enqueue_audit()    → non-blocking background audit
10. attach journal_service.get_latest_summary() → return
```

Entry timing runs **before** allocation finalization so blocked tickers never appear in the executable buy plan.

### New top-level response keys

```python
"journal_summary": { ... }          # from JournalService.get_latest_summary()
"exit_plans": { "PLTR": {...} }     # keyed by ticker
```

`market_regime` remains canonical and gains `multipliers` + `core_deploy_style` + distance fields. A shallow `regime_multipliers` mirror may be added for UI convenience but `market_regime` is authoritative.

Exit plans also attach to individual `buy_plan` rows:
```python
row["exit_plan_id"] = exit_plan["id"]
row["exit_plan"] = exit_plan   # denormalized for UI
```

All existing top-level keys (`allocation`, `gem_candidates`, `actions`, `portfolio`, `broker`) remain unchanged in shape — only enriched with new subfields.

---

## Files changed

| File | Change type |
|------|-------------|
| `dynamic_core.py` | Overextension penalty, news two-layer scoring, source/event/recency/novelty weights |
| `allocation.py` | 5-tier entry status, risk-based position sizing, ATR stop computation |
| `entry_timing.py` | Earnings filter (pre/post), structured entry_status output |
| `weekly_plan.py` | New execution order, consume entry_statuses, wire exit plans and journal |
| `config.py` | Alpha-lab phase config, account_risk_pct default |
| `exit_plan.py` | **New** — LLM-constrained exit plan generator with fallback |
| `journal.py` | **New** — recommendations + actual trades tables, audit, phase tracking |

---

## Non-goals

- No hard refactor of existing service classes into named "agent" layers
- No auto-execution or order placement
- No changes to Schwab sync / broker integration logic
- No frontend/dashboard changes (new keys are additive; dashboard can adopt them incrementally)
