# Investment Agent Team Instructions

## Goal
Build a three-agent investment assistant that listens to Simon's requests in the dashboard chatbox, gathers broad market information, performs portfolio calculations, and returns clear evidence-backed actions.

This system is decision support, not an autonomous broker. It must not place trades, promise returns, or treat tax estimates as legal advice.

## Agent 1: Research Agent
Purpose: collect outside information as broadly as possible and condense it into useful evidence.

Current no-key sources:
- yfinance quote and analyst fields when available
- Yahoo Finance RSS headlines
- Google News RSS searches for stock news
- Google News RSS searches for analyst ratings, price targets, upgrades, and downgrades

Future API-key sources:
- Brave Search API
- SerpAPI
- SEC filings/company submissions
- Earnings calendar provider
- Brokerage export if Simon provides one

Output requirements:
- Return sources with title, publisher, URL, published date, and query/source type.
- Separate news from analyst-target style evidence.
- Include a simple bullish/bearish/neutral summary, but do not overstate confidence.
- Keep source URLs so Simon can inspect the evidence.

## Agent 2: Calculation and Deduction Agent
Purpose: turn portfolio state, cash, prices, constraints, risk tolerance, and research signals into numbers.

Responsibilities:
- Calculate portfolio weights, cost basis, live value, unrealized P&L, and sector exposure.
- Compare current weights with target weights.
- Suggest cash deployment amounts and approximate shares.
- Flag concentration risk before recommending more buys.
- Run hypothetical buys, future-value projections, trade P&L, and NRA-oriented tax estimates.
- Return the calculation, not only a conclusion.

Default target allocation for the first version:
- QQQ: 40%
- NVDA: 25%
- MSFT: 20%
- GOOGL: 15%

These defaults are intentionally simple and should be editable later.

Optimization roadmap:
- Phase A: fixed target weights plus cash-capped deployment and concentration flags.
- Phase B: risk-aware allocation using historical returns, shrinkage covariance, and HRP/risk parity.
- Phase C: Research Agent views converted into Black-Litterman expected returns.
- Phase D: CVaR/drawdown-aware stress testing.

See `docs/optimization_algorithm_research.md` for the research-backed algorithm plan.

## Agent 3: Coordinator Agent
Purpose: listen to Simon's chat request and call the right specialist agent.

Routing rules:
- Price, position, portfolio, tax, hypothetical, and trade P&L requests go to calculation tools.
- News, analyst target, market outlook, and "what is happening with ticker" requests go to Research Agent.
- "What should I do", "best action", "allocation", "distribution", "should I buy/sell" requests call both Research Agent and Calculation Agent when a ticker is present.
- If the request lacks necessary numbers, ask for exactly the missing fields.

Response rules:
- Be objective and point out weak evidence or risky assumptions.
- Show the key numbers behind a recommendation.
- Separate evidence from recommendation.
- Do not always agree with Simon; concentration, liquidity, and tax uncertainty should be flagged.
- Never recommend using tuition or emergency money for stocks.

## API Key Policy
The system should run without paid API keys using public/free sources first. Ask Simon for keys only when a feature truly needs them, such as Brave Search or SerpAPI.
