"""Stress test and scenario analysis.

Answers: "What if the market crashes 30%?" or "What if NVDA drops 25%?"

Uses historical beta approximations for each ticker so the stress
is proportional to how each stock typically moves relative to the market.
"""
from __future__ import annotations

from typing import Any

# Approximate 1-year beta vs S&P 500 for each ticker
# Updated May 2026. Source: yfinance info["beta"] estimates.
DEFAULT_BETAS: dict[str, float] = {
    "QQQ":  1.10,
    "NVDA": 1.75,
    "MSFT": 0.90,
    "GOOGL": 1.05,
    "META": 1.20,
    "AMZN": 1.15,
    "TSLA": 2.10,
    "AMD":  1.80,
    "AVGO": 1.30,
    "IONQ": 2.50,
    "RKLB": 2.20,
    "ASTS": 2.80,
}

NAMED_SCENARIOS: dict[str, dict[str, Any]] = {
    "mild_correction": {
        "label": "Mild correction (-10% S&P 500)",
        "sp500_drop": -0.10,
        "description": "Normal pullback, happens ~once a year historically.",
    },
    "tech_selloff": {
        "label": "Tech selloff (-25% Nasdaq)",
        "sp500_drop": -0.20,
        "tech_multiplier": 1.35,
        "description": "AI bubble concerns or rate shock, similar to 2022.",
    },
    "recession": {
        "label": "Recession scenario (-35% S&P 500)",
        "sp500_drop": -0.35,
        "description": "Severe recession, similar to 2008 or early 2020.",
    },
    "nvda_export_ban": {
        "label": "NVDA China export ban extended",
        "ticker_overrides": {"NVDA": -0.25, "AMD": -0.15},
        "sp500_drop": -0.05,
        "description": "NVDA-specific regulatory shock; broader market minor impact.",
    },
    "fed_rate_hike": {
        "label": "Unexpected Fed rate hike (+0.50%)",
        "sp500_drop": -0.08,
        "tech_multiplier": 1.40,
        "description": "Growth stocks re-rate on higher discount rates.",
    },
    "ai_bubble_burst": {
        "label": "AI bubble burst (-50% Nasdaq)",
        "sp500_drop": -0.35,
        "tech_multiplier": 1.50,
        "description": "Extreme tail risk. Comparable to dot-com 2000.",
    },
}


def run_scenario(
    positions: list[dict[str, Any]],
    scenario_key: str | None = None,
    custom_sp500_drop: float | None = None,
    ticker_overrides: dict[str, float] | None = None,
    betas: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Run a stress test scenario against the current portfolio.

    positions: list of position dicts with keys ticker, current_value, current_price, shares
    scenario_key: one of NAMED_SCENARIOS keys, or None for custom
    custom_sp500_drop: e.g. -0.20 for -20% (used when scenario_key is None)
    ticker_overrides: {ticker: drop_pct} — override specific tickers
    """
    beta_map = {**DEFAULT_BETAS, **(betas or {})}

    # Resolve scenario
    if scenario_key is not None:
        scenario = NAMED_SCENARIOS.get(scenario_key)
        if scenario is None:
            raise ValueError(f"Unknown scenario: {scenario_key}. "
                             f"Choose from {list(NAMED_SCENARIOS)}")
        sp500_drop = float(scenario.get("sp500_drop", 0))
        tech_mult = float(scenario.get("tech_multiplier", 1.0))
        overrides = dict(scenario.get("ticker_overrides", {}))
        label = scenario["label"]
        description = scenario["description"]
    else:
        sp500_drop = float(custom_sp500_drop or 0)
        tech_mult = 1.0
        overrides = {}
        label = f"Custom scenario ({sp500_drop:.0%} S&P 500)"
        description = "User-defined scenario."

    if ticker_overrides:
        overrides.update(ticker_overrides)

    rows: list[dict[str, Any]] = []
    stressed_total = 0.0
    current_total = sum(float(p.get("current_value") or 0) for p in positions)

    for pos in positions:
        ticker = str(pos["ticker"]).upper()
        current_value = float(pos.get("current_value") or 0)
        current_price = float(pos.get("current_price") or 0)
        shares = float(pos.get("shares") or 0)

        if ticker in overrides:
            drop = float(overrides[ticker])
        else:
            beta = beta_map.get(ticker, 1.2)   # default beta 1.2 for unknown tickers
            drop = sp500_drop * beta * tech_mult
            drop = max(-0.95, min(0.50, drop))  # cap between -95% and +50%

        stressed_price = round(current_price * (1 + drop), 4)
        stressed_value = round(shares * stressed_price, 2)
        stressed_total += stressed_value

        rows.append({
            "ticker": ticker,
            "current_price": current_price,
            "stressed_price": stressed_price,
            "price_drop_pct": round(drop * 100, 2),
            "current_value": round(current_value, 2),
            "stressed_value": stressed_value,
            "loss": round(stressed_value - current_value, 2),
        })

    portfolio_drop = stressed_total - current_total
    portfolio_drop_pct = (portfolio_drop / current_total * 100) if current_total else 0

    return {
        "scenario": label,
        "description": description,
        "sp500_assumption_pct": round(sp500_drop * 100, 2),
        "current_portfolio_value": round(current_total, 2),
        "stressed_portfolio_value": round(stressed_total, 2),
        "portfolio_loss": round(portfolio_drop, 2),
        "portfolio_drop_pct": round(portfolio_drop_pct, 2),
        "positions": rows,
        "note": (
            "Beta-based estimate. Actual moves depend on market conditions at the time. "
            "NRA status means no US tax benefit from realizing losses."
        ),
    }


def list_scenarios() -> list[dict[str, str]]:
    return [
        {"key": key, "label": val["label"], "description": val["description"]}
        for key, val in NAMED_SCENARIOS.items()
    ]
