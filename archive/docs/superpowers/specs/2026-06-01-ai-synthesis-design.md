---
name: ai-synthesis-layer
description: Centralized AI synthesis layer that bridges the stock-agent news pipeline into core (大仓) and dynamic-sleeve (小仓) portfolio decisions
metadata:
  type: project
---

# AI Synthesis Layer — Design Spec

**Date:** 2026-06-01  
**Status:** approved

## Goal

After news and data are fetched and scored, AI must synthesize a final
recommendation for both the core portfolio (大仓) and the dynamic sleeve
(小仓) — blending quantitative scores, live news signals, and SEC filing
metrics into human-readable decisions with possible score overrides.

## Architecture

### New file: `src/mypeice/agents/investment/ai_synthesis.py`

Single module that owns all AI-over-data reasoning for portfolio decisions.
Two public functions, both using the existing Anthropic-first / OpenAI-fallback
`_call()` pattern. Both degrade gracefully: if the LLM call fails, original
scores are returned unmodified.

### Data flow

```
WeeklyPlanService.build_weekly_plan()
  │
  ├─ [NEW] Step 0: _run_stock_pipeline(tickers)
  │     Imports and calls stock_agent.main.run() directly (programmatic).
  │     Returns dict[ticker → TickerAnalysis]. Empty dict on any failure.
  │
  ├─ Step 1: _dynamic_universe()                        ← unchanged
  │
  ├─ Step 2: _core_satellite_target_weights()
  │     DynamicCoreSelector.score_pool() → raw scored candidates
  │     [NEW] ai_synthesis.synthesize_core_selection(
  │               scored, ticker_analyses, filing_metrics)
  │           → CoreAdjustment list (adjusted scores + rationale)
  │     _select_core() re-ranks by adjusted_score
  │
  └─ Step 3: _dynamic_group_analysis()
        [REPLACED] ai_synthesis.synthesize_dynamic_sleeve_v2(
                       candidates, ticker_analyses, filing_metrics)
                   → buy/watch/avoid + enriched reasoning
```

---

## `ai_synthesis.py` — Public API

### `synthesize_core_selection`

```python
def synthesize_core_selection(
    scored: list[dict],               # from DynamicCoreSelector.score_pool()
    ticker_analyses: dict[str, TickerAnalysis],   # from stock pipeline
    filing_metrics: dict[str, FilingMetrics],
) -> list[CoreAdjustment]:
```

**`CoreAdjustment` dataclass:**
```python
@dataclass
class CoreAdjustment:
    ticker: str
    original_score: float
    adjustment_factor: float   # 0.7–1.0 (soft nudge, never amplifies)
    adjusted_score: float      # original_score * adjustment_factor
    rationale: str             # one sentence
    flags: list[str]           # e.g. ["accounting_concern", "weak_guidance"]
```

**AI prompt contract:**
- Input: top candidates with scores, news signal (signal, confidence,
  key_facts, action_flag), filing flags (revenue YoY, margins, guidance)
- Output: JSON list — one object per ticker with `ticker`,
  `adjustment_factor`, `rationale`, `flags`
- Adjustment factor is capped at 1.0 (AI can only nudge down, never up)
- `dynamic_core._select_core()` re-ranks by `adjusted_score`; result stored
  in last report so dashboard can display rationale

### `synthesize_dynamic_sleeve_v2`

```python
def synthesize_dynamic_sleeve_v2(
    candidates: list[dict],
    ticker_analyses: dict[str, TickerAnalysis],
    filing_metrics: dict[str, FilingMetrics],
) -> dict:
```

**Output shape:** identical to existing `synthesize_dynamic_sleeve()` so
`_blocked_dynamic_tickers()` requires no changes.

**Enrichment over v1:**
- Each candidate receives its full `TickerAnalysis` merged in:
  signal, confidence, key_facts, second_order effects, duration, action_flag
- Filing flags (revenue YoY, margins, guidance text) appended
- AI sees the full analyst picture, not just raw bullish/bearish counts

**Fallback:** if the stock pipeline did not run (`ticker_analyses` is empty),
falls back to calling the existing `synthesize_dynamic_sleeve()`.

---

## Changes to existing files

| File | Change |
|------|--------|
| `stock_agent/main.py` | `run()` returns `analyses: list[TickerAnalysis]` |
| `weekly_plan.py` | Add `_run_stock_pipeline()`; thread results into steps 2 and 3; swap sleeve import |
| `dynamic_core.py` | `_select_core()` calls `synthesize_core_selection()`, stores `CoreAdjustment` list in report |
| `thinking.py` | Untouched — existing functions kept for backward compatibility |
| All other files | Untouched |

---

## Error handling

- `_run_stock_pipeline()` wraps the entire stock pipeline in try/except;
  returns `{}` on any failure so `build_weekly_plan()` always completes
- `synthesize_core_selection()` returns original scores with
  `adjustment_factor=1.0` if the LLM call fails
- `synthesize_dynamic_sleeve_v2()` falls back to v1 if `ticker_analyses`
  is empty or LLM call fails

## What does NOT change

- `_blocked_dynamic_tickers()` logic — reads same output shape
- Orchestrator — not involved
- Stock agent standalone CLI — `main.py` still works as `python main.py`
- `thinking.py` existing callers — unaffected
