# MYPEICE Data Finder

Natural-language dataset finding tool.

Users describe the needed dataset in plain language, and the system returns:
- Parsed intent (region, years, topics)
- Candidate datasets with source and download links
- Year-level merge preview

## Quick Start
```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
uvicorn mypeice.api.main:app --reload
```

Open dashboard: `http://127.0.0.1:8000/`

## API
```bash
curl -X POST http://127.0.0.1:8000/data/chat \
  -H 'Content-Type: application/json' \
  -d '{
    "message": "I need 2021 to 2024 California air quality and house price datasets"
  }'
```

## CLI
```bash
python -m mypeice.cli \
  --message "我想要2021到2024年加州空气质量和房价数据，给我可下载链接并按年份合并。"
```

## Investment Agent Core
The first investment-agent slice is available through the same Python package.
It supports live yfinance quotes, local SQLite portfolio storage, P&L calculators,
future-value projections, and NRA-oriented tax estimates with explicit assumptions.

```bash
# Live quote
python -m mypeice.cli price QQQ

# Add/update a local position in ~/.mypeice/investment_agent.sqlite3
python -m mypeice.cli add-position NVDA \
  --shares 10 \
  --avg-cost 100 \
  --buy-date 2026-05-01

# Show portfolio summary with live prices
python -m mypeice.cli portfolio

# Calculate trade P&L including SEC sell fee
python -m mypeice.cli trade-pnl NVDA \
  --buy-price 100 \
  --sell-price 125 \
  --shares 10 \
  --holding-days 100
```

API endpoints are also exposed under `/investment/*`, including:
- `GET /investment/price/{ticker}`
- `POST /investment/portfolio/positions`
- `GET /investment/portfolio/summary`
- `POST /investment/calculate/trade-pnl`
- `POST /investment/calculate/hypothetical`
- `POST /investment/tax/capital-gains`
- `POST /investment/tax/dividend`

## Schwab Broker Sync

The broker layer is read-only. It never places orders.

Fill `.env` with your Schwab Developer app credentials. For the local
developer portal callback shown as `https://127.0.0.1:8000`, keep that exact
value in `.env`. The dashboard launcher will start local HTTPS automatically
so Schwab can redirect back to the root page with `?code=...`.

```bash
SCHWAB_USE_REAL=1
SCHWAB_APP_KEY=<your client id>
SCHWAB_APP_SECRET=<your client secret>
SCHWAB_CALLBACK_URL=https://127.0.0.1:8000
```

The callback URL must exactly match the value in your Schwab Developer app.
If a secret was exposed in a screenshot or shared log, rotate it in the Schwab
Developer Portal before using it.

Then start the dashboard:

```bash
scripts/run_investment_dashboard.sh
```

Use `Open Schwab Auth`, approve account access, and let Schwab redirect back
to the dashboard root. The page will auto-exchange the `code`. If the browser
blocks on the local certificate the first time, accept the local warning once,
then retry. You can still fall back to pasting the code into `Exchange Code`
if needed.
The agent will sync Schwab data into SQLite, reconcile the local portfolio,
and refresh allocation plus buy-timing advice.

Dynamic-sleeve recommendations require an LLM key. Without `OPENAI_API_KEY`
or `ANTHROPIC_API_KEY`, the dashboard still ranks candidates from price,
volume, and news data, but marks the sleeve watch-only instead of producing
buy recommendations.

```bash
curl -X POST http://127.0.0.1:8000/investment/broker/sync-analysis \
  -H 'Content-Type: application/json' \
  -d '{"refresh_prices":true,"reconcile_broker":true}'
```

## Notes
- Main data-finding logic is in `src/mypeice/agents/data/chat.py`.
- Investment-agent logic is in `src/mypeice/agents/investment/`.
- Dashboard is a chatbox-style UI in `src/mypeice/web/`.

## Deployment

### Production Deployment

See [DEPLOYMENT.md](DEPLOYMENT.md) for production deployment instructions.

### Local Testing Before Deploy

```bash
# Set up environment
export ANTHROPIC_API_KEY=sk-ant-...
export OPENAI_API_KEY=sk-...
source .venv/bin/activate

# Test the API locally
uvicorn mypeice.api.main:app --reload --port 8000

# Visit http://127.0.0.1:8000/ to access the dashboard
```

### Environment Variables

- **ANTHROPIC_API_KEY**: Required for data finding via Claude
- **OPENAI_API_KEY**: Required for investment agent features
- **SCHWAB_USE_REAL**: Set to 1 only after OAuth succeeds (defaults to mock broker)
- **APP_ENV**: Set to `production` in deployed environment

For full list, see `.env.production.example`.

## License

[Add license here - MIT, Apache, etc.]

## Support

For issues and questions, open a GitHub issue or contact [your email].
