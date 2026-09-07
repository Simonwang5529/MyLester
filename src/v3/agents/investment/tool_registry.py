"""Tool registry — defines every callable tool with its JSON schema.

The orchestrator sends these definitions to Claude or OpenAI so the model
can decide which tools to call. Each tool maps to an existing service method.

Design rule: tools return facts and numbers. The LLM interprets them.
No tool should make a final investment decision on its own.
"""
from __future__ import annotations

from typing import Any

# ── Tool schema definitions ───────────────────────────────────────────────────
# Format follows Anthropic tool use spec (also compatible with OpenAI functions).

TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_current_price",
        "description": (
            "Get the latest closing price, day change %, and volume for a US stock ticker. "
            "Call this first whenever the user mentions a specific ticker."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "ticker": {"type": "string", "description": "US stock ticker, e.g. NVDA, QQQ"}
            },
            "required": ["ticker"],
        },
    },
    {
        "name": "get_portfolio_summary",
        "description": (
            "Return the current portfolio: all positions with live P&L, total value, "
            "sector breakdown, top and worst performers. "
            "Call this when the user asks about portfolio, allocation, or "
            "overall performance."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "research_ticker",
        "description": (
            "Search public news, RSS feeds, and analyst targets for a ticker. "
            "Returns sentiment label (bullish/bearish/mixed), recent headlines, "
            "and analyst price targets. "
            "Call this before making any buy or sell recommendation."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "ticker": {"type": "string", "description": "Stock ticker to research"}
            },
            "required": ["ticker"],
        },
    },
    {
        "name": "recommend_allocation",
        "description": (
            "Run the risk-aware allocation engine against the current portfolio. "
            "Returns blended target weights, buy plan for available cash, "
            "concentration risk flags, and which tickers are overweight. "
            "Call this when the user wants to deploy cash or rebalance."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "cash_available": {
                    "type": "number",
                    "description": "Cash budget to deploy in USD, e.g. 5000",
                }
            },
            "required": ["cash_available"],
        },
    },
    {
        "name": "run_stress_test",
        "description": (
            "Simulate how much the portfolio would lose in a bad scenario. "
            "Available scenario_key values: mild_correction, tech_selloff, recession, "
            "nvda_export_ban, fed_rate_hike, ai_bubble_burst. "
            "Or pass custom_sp500_drop (e.g. -0.20 for -20%). "
            "Call this when the user asks about risk, downside, or 'what if market crashes'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "scenario_key": {
                    "type": "string",
                    "enum": [
                        "mild_correction", "tech_selloff", "recession",
                        "nvda_export_ban", "fed_rate_hike", "ai_bubble_burst",
                    ],
                },
                "custom_sp500_drop": {
                    "type": "number",
                    "description": "Custom S&P 500 drop fraction, e.g. -0.25 for 25% drop",
                },
            },
            "required": [],
        },
    },
    {
        "name": "get_earnings_calendar",
        "description": (
            "Return upcoming earnings dates for portfolio holdings and macro events "
            "(Fed meetings, CPI releases) in the next 60 days. "
            "Call this when the user asks about timing, upcoming events, or earnings risk."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "calculate_tax",
        "description": (
            "Estimate US federal NRA capital gains tax and dividend withholding for Simon "
            "(Chinese F-1 student, NRA status). "
            "Capital gains are generally 0% for NRA with <183 days US presence. "
            "Dividends are 10% (China treaty). "
            "Call this when the user asks about selling, tax, or year-end planning."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "gains": {"type": "number", "description": "Realized capital gains in USD"},
                "holding_days": {
                    "type": "integer",
                    "description": "Days held (>=365 = long term)",
                },
                "dividends": {
                    "type": "number",
                    "description": "Dividend income in USD (optional)",
                    "default": 0,
                },
            },
            "required": ["gains", "holding_days"],
        },
    },
    {
        "name": "project_to_goal",
        "description": (
            "Project whether the portfolio is on track to reach the $200,000 target in 10 years. "
            "Returns projected final value, required annual return, and on_track flag. "
            "Call this when the user asks about their long-term goal or progress."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "monthly_contribution": {
                    "type": "number",
                    "description": "Monthly DCA amount in USD (default 500)",
                    "default": 500,
                },
                "assumed_annual_return": {
                    "type": "number",
                    "description": "Assumed annual return fraction (default 0.12 = 12%)",
                    "default": 0.12,
                },
            },
            "required": [],
        },
    },
    {
        "name": "get_realized_pnl",
        "description": (
            "Return all realized gains and losses from sell trades this year, "
            "FIFO cost-basis matched. Used for NRA tax summary. "
            "Call this when the user asks about sold positions or year-end tax."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "year": {
                    "type": "integer",
                    "description": "Tax year, e.g. 2026. Defaults to current year.",
                }
            },
            "required": [],
        },
    },
    {
        "name": "get_active_alerts",
        "description": (
            "List all active price alerts that have not yet triggered. "
            "Call this when the user asks what alerts are set or whether they should add one."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "set_price_alert",
        "description": (
            "Create a price alert that fires when ticker crosses target_price. "
            "condition: 'above' (take profit) or 'below' (stop loss or buy dip). "
            "Call this when the user wants to be notified at a specific price."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "ticker": {"type": "string"},
                "target_price": {"type": "number"},
                "condition": {"type": "string", "enum": ["above", "below"]},
                "note": {"type": "string", "default": ""},
            },
            "required": ["ticker", "target_price", "condition"],
        },
    },
]

# ── Tool name → callable map (populated at runtime by orchestrator) ───────────
# This is intentionally empty here — the orchestrator injects the actual
# callable functions when it initialises. Keeping schema separate from
# implementation makes it easy to swap models.

TOOL_NAMES: set[str] = {tool["name"] for tool in TOOLS}


def get_tool_schema(name: str) -> dict[str, Any] | None:
    return next((t for t in TOOLS if t["name"] == name), None)
