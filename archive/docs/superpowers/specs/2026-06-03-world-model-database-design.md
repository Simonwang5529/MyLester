# World Model Database — Design Spec

**Date:** 2026-06-03  
**Goal:** Persistent time-series database for 股市理解世界模型 — 30-min price bars, news log, analysis journal, and next-day outcome evaluation — all in the existing `investment.db` so portfolio/position context is always joinable.

---

## Context

Already tracked:
- `market_memory_runs` + `market_memory_observations` — module outputs, emotion-hunter results, market-story events
- `portfolio_snapshots`, `entry_timing_snapshots`, `dynamic_core_selections`, `live_signal_journal`, `sentiment_signals`

Gaps this spec closes:
- No 30-min intraday price bars persisted
- News from EventCollector not stored to DB
- Analysis decisions (stage, confidence, drivers) not recorded per-ticker per run
- No next-day outcome evaluation (did yesterday's stage prediction hold?)

---

## New Tables (extend investment.db)

### `price_bars_30m`
```sql
ticker    TEXT NOT NULL,
bar_time  TEXT NOT NULL,   -- ISO: YYYY-MM-DDTHH:MM:00
open      REAL NOT NULL,
high      REAL NOT NULL,
low       REAL NOT NULL,
close     REAL NOT NULL,
volume    INTEGER NOT NULL DEFAULT 0,
PRIMARY KEY (ticker, bar_time)
```
Source: yfinance `interval="30m"`, covers last 60 days → May 4 – June 3 2026 on backfill.

### `news_log`
```sql
id           TEXT PRIMARY KEY,   -- sha256(ticker + title + published_at)[:16]
ticker       TEXT NOT NULL,
published_at TEXT NOT NULL,
source       TEXT NOT NULL DEFAULT '',
title        TEXT NOT NULL,
sentiment    TEXT NOT NULL DEFAULT 'neutral',   -- bullish | bearish | neutral
raw_json     TEXT NOT NULL DEFAULT '{}',
saved_at     TEXT NOT NULL
```

### `world_model_analysis`
```sql
id                   TEXT PRIMARY KEY,   -- YYYY-MM-DD_HHMMSS_TICKER
as_of                TEXT NOT NULL,      -- YYYY-MM-DD
run_at               TEXT NOT NULL,      -- ISO datetime
ticker               TEXT NOT NULL,
stage                TEXT NOT NULL,
confidence           REAL NOT NULL DEFAULT 0.0,
decision             TEXT NOT NULL DEFAULT '',
dominant_drivers_json TEXT NOT NULL DEFAULT '[]',
probes_json          TEXT NOT NULL DEFAULT '{}',
holding_horizon      TEXT NOT NULL DEFAULT 'not_held',
portfolio_role       TEXT NOT NULL DEFAULT 'candidate'
```

### `stage_outcomes`
```sql
id              TEXT PRIMARY KEY,
analysis_id     TEXT NOT NULL,      -- FK → world_model_analysis.id
evaluated_at    TEXT NOT NULL,      -- YYYY-MM-DD
stage_then      TEXT NOT NULL,
stage_now       TEXT NOT NULL,
outcome         TEXT NOT NULL,      -- confirmed | drifted | invalidated
delta_price_pct REAL NOT NULL DEFAULT 0.0,
notes           TEXT NOT NULL DEFAULT ''
```

Outcome logic:
| stage_then → stage_now | outcome |
|---|---|
| ANTICIPATION → CONFIRMATION/ANTICIPATION/EXTENSION | confirmed |
| any → REPAIR or EXHAUSTION | invalidated |
| other direction change | drifted |

---

## New Services

### `world_model_store.py`
Thin data layer on top of `InvestmentStore`. Creates the 4 tables, provides typed CRUD. No business logic.

Key methods:
- `upsert_bars(ticker, rows)` — bulk insert, ignore duplicates
- `latest_bar_time(ticker) -> str | None`
- `save_news(events: list[dict])`
- `save_analysis(state: TickerWorldState, decision: str) -> str`
- `get_analyses_for_date(as_of) -> list[dict]`
- `get_unscored_analyses(before_date) -> list[dict]`
- `save_outcome(analysis_id, stage_now, delta_price_pct, notes)`

### `world_model_collector.py`
Owns the ticker universe and orchestrates data collection.

```
MACRO_ETFS = ["QQQ", "SPY", "^VIX", "XLK", "XLV", "XLE", "XLF", "XLI"]
```

Universe = `portfolio_service.get_positions()` tickers + `MACRO_ETFS` + any explicit watchlist.

Key methods:
- `get_universe() -> list[str]`
- `backfill_bars(from_date, tickers=None)` — yfinance 30m, full range
- `refresh_bars(tickers=None)` — incremental since `latest_bar_time`
- `collect_news(tickers=None)` — EventCollector → news_log
- `collect_all()` — refresh_bars + collect_news for full universe

### `stage_outcome_evaluator.py`
Next-day evaluation loop.

Key method: `evaluate_yesterday(as_of_yesterday) -> list[dict]`
1. Fetch unscored analyses for `as_of_yesterday`
2. For each ticker: get today's price (delta_price_pct), re-run PriceSensor + ExpectationSensor + WorldModel
3. Compare `stage_then` vs `stage_now` → outcome
4. `store.save_outcome()`

---

## API Endpoints (main.py)

- `POST /investment/world-model/collect` — runs `collector.collect_all()`
- `POST /investment/world-model/backfill` — body: `{from_date, tickers}` optional
- `POST /investment/world-model/evaluate` — runs `evaluator.evaluate_yesterday()`
- `GET  /investment/world-model/analyses` — recent analysis runs
- `GET  /investment/world-model/outcomes` — recent outcome scores

---

## Wiring Points (minimal changes)

- `emotion_hunter.py` → after each ticker world state, call `wm_store.save_analysis()`
- `morning_trade_planner.py` → same
- `market_story.py` → news events → `wm_store.save_news()`
- Scheduler / cron → `POST /investment/world-model/collect` (caller-controlled)

---

## Ticker Universe

| Group | Tickers |
|---|---|
| Macro | QQQ, SPY, ^VIX, XLK, XLV, XLE, XLF, XLI |
| Portfolio | from PortfolioService at runtime |
| Watchlist | from config constants (existing WATCHLIST or passed in) |
