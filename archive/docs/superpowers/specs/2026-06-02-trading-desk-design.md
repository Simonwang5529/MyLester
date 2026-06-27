# Alpha Trading Desk v1 — Design Spec
_Date: 2026-06-02_

## Objective

Add an independent `/trading-desk` page to the MYPEICE Dashboard that provides:
- Real-time portfolio monitoring (Schwab API, 30s refresh)
- Live position analysis with AI verdicts
- LLM-powered event feed (OpenAI)
- Alpha Radar™ — explosive stock scanner
- Trade plan generation per candidate
- Alert engine (price / volume / news)
- Watchlist management

**Core philosophy:** Observe → Analyze → Recommend. The system never places orders.
User confirms: Buy / Sell / Hold.

---

## Navigation

Trading Desk is a **separate HTML page** (`/dashboard/trading-desk`), served by FastAPI's
`StaticFiles` mount. A "Trading Desk" link is added to the existing `index.html` nav area.
On load, the page immediately begins polling all data endpoints.

---

## Architecture

### Frontend

```
src/mypeice/web/
├── trading_desk.html      # standalone page
├── static/
│   ├── trading_desk.js    # all page logic, polling, rendering
│   └── trading_desk.css   # dark terminal-style theme
```

Polling schedule (via `setInterval`):

| Endpoint | Interval |
|----------|----------|
| `/trading-desk/portfolio` | 30 s |
| `/trading-desk/positions` | 60 s |
| `/trading-desk/ai-feed` | 60 s |
| `/trading-desk/alerts` | 30 s |
| `/trading-desk/alpha-radar` | 300 s |

### Backend

```
src/mypeice/agents/investment/
├── ticker_validator.py    # P0: valid ticker database + filter
├── trading_desk.py        # aggregator service
├── alpha_radar.py         # Alpha Radar™ scanner
└── trade_plan.py          # Trade Plan Generator

src/mypeice/api/main.py    # new /trading-desk/* routes
```

---

## Data Sources

| Source | Use | Refresh |
|--------|-----|---------|
| Schwab API (existing) | positions, balances, orders | 30 s |
| yfinance | price, volume, 52w high/low, premarket | 60 s |
| OpenAI (GPT-4o-mini) | news reasoning, catalyst detection, trade recs | on-demand, 5 min cache |

Market cap filter for Alpha Radar: `500M < market_cap < 30B`

---

## API Endpoints

```
GET  /trading-desk/portfolio           Portfolio summary (30s server cache)
GET  /trading-desk/positions           Live positions + AI verdict (60s cache)
GET  /trading-desk/ai-feed             LLM event entries (5min cache)
GET  /trading-desk/alpha-radar         Top alpha candidates (5min cache)
GET  /trading-desk/trade-plan/{ticker} Trade plan for one ticker
GET  /trading-desk/alerts              Active alerts
POST /trading-desk/watchlist           Add ticker to watchlist
GET  /trading-desk/watchlist           User's watchlist
```

### Response shapes (abbreviated)

**portfolio:**
```json
{
  "portfolio_value": 45800,
  "pnl_today_pct": 1.83,
  "cash": 19101,
  "regime": "Risk On",
  "risk_level": "Medium"
}
```

**positions (array):**
```json
[
  {"ticker": "NVDA", "price": 224.30, "pnl_pct": 1.8,
   "volume_status": "Normal", "ai_verdict": "HOLD"}
]
```

**ai-feed (array, newest first):**
```json
[
  {"time": "10:32", "ticker": "GOOGL", "summary": "Dropped 2.8%",
   "reason": "Secondary offering announced.",
   "assessment": "Not thesis-breaking.", "action": "Hold."}
]
```

**alpha-radar (array):**
```json
[
  {"ticker": "ASTS", "score": 94, "why_now": "Satellite deployment catalyst",
   "bull_case": "Commercial rollout accelerating",
   "bear_case": "Launch delays", "risk": "High", "action": "Starter position only"}
]
```

**trade-plan:**
```json
{
  "ticker": "ASTS", "current": 38.20,
  "entry_zone": "36-38", "add_zone": "42 breakout",
  "stop_loss": 32, "target": 55
}
```

---

## Page Layout

```
┌─────────────────────────────────────────────────────────┐
│  🚀 Alpha Trading Desk          [⚡ LIVE]  [← Dashboard] │
├──────────┬──────────┬──────────┬──────────┬─────────────┤
│ Portfolio│ PnL Today│   Cash   │  Regime  │  Risk Level │
│ $45,800  │  +1.83%  │ $19,101  │ Risk On  │   Medium    │
├──────────┴──────────┴──────────┴──────────┴─────────────┤
│ LIVE POSITIONS                              [刷新 :45s] │
│ Ticker  Price    PnL    Volume    AI Verdict             │
│ NVDA    224.30  +1.8%  Normal    ✅ HOLD                 │
│ GOOGL   372.90  -2.3%  High      👀 WATCH               │
├──────────────────────────────┬──────────────────────────┤
│ AI TRADER FEED               │ ALPHA RADAR™             │
│ 10:32 GOOGL dropped 2.8%     │ Top Candidates           │
│ Secondary offering           │ 1. ASTS  94  📈          │
│ Assessment: Not thesis-break │ 2. CRDO  91  📈          │
│ → Hold                       │ 3. AOSL  88  📈          │
│                              │ [View Trade Plan]        │
│ 11:04 ASTS volume +250%      ├──────────────────────────┤
│ Potential catalyst           │ ALERTS                   │
│ → Monitor breakout           │ 🔴 ASTS +7.3% ⚡Unusual  │
│                              │ 🟡 CRDO Vol +340%        │
└──────────────────────────────┴──────────────────────────┘
```

Clicking an Alpha Radar row opens a Trade Plan modal:
```
ASTS Trade Plan
Current: 38.20 | Entry: 36-38 | Add: 42 breakout
Stop: 32 | Target: 55 | Risk: High
[⭐ Add to Watchlist]   [✓ Noted]
```

---

## Alpha Radar™

**Universe:** NYSE + NASDAQ, `500M < market_cap < 30B`

**Score formula:**
```
score = momentum + volume_spike + news_sentiment + institutional_flow + earnings_surprise
```
Each sub-score 0–20, total max 100. Top 5 shown on dashboard.

**Explosive Candidate filter (subset of Radar):**
```
market_cap < 20B
AND volume > 2x avg
AND news_catalyst_present
AND near_breakout (price within 5% of 52w high)
AND revenue_growth > 20%
```

---

## Alert Engine

| Alert type | Trigger | Display |
|-----------|---------|---------|
| Price alert | move > 5% | 🔴 {ticker} +7.3% Unusual move |
| Volume alert | volume > 3x avg | 🟡 {ticker} Vol +340% |
| News alert | LLM classifies bullish/bearish | {ticker} Bullish catalyst |

Alerts are computed server-side during the 30s portfolio poll and stored in memory
(no persistence in v1). Frontend polls `/trading-desk/alerts` every 30s.

---

## P0 Bug Fixes (prerequisite to Trading Desk build)

### 1. Ticker Validator (`ticker_validator.py`)

Build a `TickerValidator` class backed by a static set of valid NYSE+NASDAQ tickers
(sourced from yfinance or a bundled CSV). Expose `is_valid_ticker(symbol) → bool`.

Block list includes known false positives: `FDA`, `CNN`, `WSJ`, `TSMC`, `ASEAN`,
`KLA`, `CHIPS` and all single-word media/agency names.

All Alpha Discovery and Alpha Radar inputs pass through this validator before
entering analysis.

### 2. `/investment/alpha-discovery/latest` 404

Audit route registration in `api/main.py`. The route exists in frontend JS but may
be missing from the router or returning a 422. Fix the handler and ensure the DB
query returns the most recent stored run.

### 3. `sync-analysis` 409 Conflict

Add an `asyncio.Lock` around the sync-analysis handler. Concurrent requests queue
rather than conflict. Return 202 if a sync is already in progress.

---

## Error Handling

| Failure | Behavior |
|---------|---------|
| Schwab offline | Degrade to yfinance positions, show yellow banner "Broker offline" |
| OpenAI timeout | Show last cached AI Feed result + "Analysis delayed" badge |
| yfinance rate-limited | Extend poll to 2 min, silent retry |
| Alpha Radar scanning | Show skeleton loader, don't block other sections |

---

## Out of Scope (v1)

- Order placement (Phase 3)
- Paper trading (Phase 2)
- WebSocket / SSE real-time push
- News aggregation beyond yfinance headlines (Finnhub, Reddit, X — Phase 2)
- Multi-account Schwab support

---

## Future Phases

**Phase 2:** Paper Portfolio (Buy/Sell/PnL/Win Rate tracking), SSE push, full news aggregation.

**Phase 3:** Live order placement — only when `broker_connected AND trading_enabled AND user_approved`.
