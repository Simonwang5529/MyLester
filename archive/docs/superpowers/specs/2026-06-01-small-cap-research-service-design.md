# SmallCapResearchService Design

**Date:** 2026-06-01
**Status:** Approved

## Goal

Own the full small-cap gem pipeline end-to-end: discover, score, enrich with AI thesis, cache in SQLite, surface in weekly plan, and serve via API.

## Architecture

One new file owns the pipeline. Three existing files get surgical additions.

```
small_cap_research.py          ← NEW — discovery, scoring, caching
ai_synthesis.py                ← ADD synthesize_gem_thesis()
weekly_plan.py                 ← WIRE in merge+re-rank+enrich
api/main.py                    ← ADD GET /investment/gems/{ticker}
```

## Components

### SmallCapCandidate (dataclass)

```python
@dataclass
class SmallCapCandidate:
    ticker: str
    market_cap: float          # USD, at time of discovery
    momentum_score: float      # from GemBacktestService
    quick_take: str            # one sentence
    thesis: dict               # {catalyst, risks, entry_zone, why_now}
    cached_at: str             # ISO timestamp
```

### SmallCapResearchService

**discover(max_tickers=80) → list[str]**
- Calls yfinance screener predefined bodies: `small_cap_gainers`, `most_actives` filtered by mktcap
- Reuses `MarketDiscoveryService._extract_tickers_from_news_rss()` for news-extracted tickers
- Verifies each ticker's market cap via `yf.Ticker(sym).fast_info.market_cap < 5e9`
- Returns deduplicated list; falls back to empty list on any error

**score(tickers) → list[dict]**
- Delegates to existing `GemBacktestService.get_current_candidates(universe=tickers)`
- Returns `[{ticker, score, reason}]` sorted by score descending

**get_candidates(top_n=5) → list[SmallCapCandidate]**
- Checks SQLite cache: if rows exist with `cached_at > now - 24h`, returns cached
- Otherwise: discover → score → enrich top `top_n` → persist → return
- Never raises; returns `[]` on failure

### synthesize_gem_thesis(ticker, score, market_cap) → dict

New function in `ai_synthesis.py`. Follows existing `_call()` pattern.

Returns:
```json
{
  "quick_take": "one sentence",
  "catalyst": "...",
  "risks": ["...", "..."],
  "entry_zone": "$X–$Y",
  "why_now": "..."
}
```

Falls back to `{"quick_take": "No thesis available", "catalyst": "", "risks": [], "entry_zone": "", "why_now": ""}` if LLM unavailable.

### SQLite table: small_cap_candidates

Owned by `SmallCapResearchService`, created lazily:

```sql
CREATE TABLE IF NOT EXISTS small_cap_candidates (
    ticker TEXT PRIMARY KEY,
    market_cap REAL,
    momentum_score REAL,
    quick_take TEXT,
    thesis TEXT,          -- JSON blob
    cached_at TEXT NOT NULL
)
```

## Data Flow

```
weekly_plan.generate()
  ├── existing: GemBacktestService.get_current_candidates()  → large_cap_gems[]
  ├── new:      SmallCapResearchService.get_candidates(top_n=5) → small_cap_gems[]
  ├── merge:    union both lists, sort by momentum_score desc, dedupe, take top N
  └── output:   gem_candidates[] (same key, same shape — no downstream breakage)

GET /investment/gems/{ticker}
  └── SmallCapResearchService reads from SQLite cache → returns SmallCapCandidate JSON
```

## Error Handling

- Market cap verification: if `yf.Ticker.fast_info` raises, skip that ticker (don't fail the run)
- LLM thesis: falls back to empty-field dict; `quick_take` = "No thesis available"
- Cache miss + discover failure: return `[]`, weekly plan continues with large-cap gems only
- `/investment/gems/{ticker}`: returns 404 if ticker not in cache

## Testing

- Unit test `SmallCapResearchService.discover()` with a mocked yfinance — assert mktcap filter applied
- Unit test `synthesize_gem_thesis()` with mocked `_call()` — assert fallback on None
- Integration: run `get_candidates(top_n=2)` against live yfinance (skip in CI with env flag)
- API: `GET /investment/gems/AAPL` returns 404 when cache empty; 200 with correct shape when seeded

## Files Changed

| File | Change |
|------|--------|
| `src/mypeice/agents/investment/small_cap_research.py` | **NEW** |
| `src/mypeice/agents/investment/ai_synthesis.py` | Add `synthesize_gem_thesis()` |
| `src/mypeice/agents/investment/weekly_plan.py` | Wire SmallCapResearchService, merge+re-rank |
| `src/mypeice/api/main.py` | Add `GET /investment/gems/{ticker}` |
