"""Live social-chatter tools for the Positioning Analyst.

Both sources are key-free public endpoints and degrade to a placeholder
string on any failure — the fetchers never raise. Like the News Catalyst
Analyst's live ``get_news`` (BUG-015), these are a deliberate
non-determinism carve-out: live crowd chatter cannot be replayed and never
enters the packet or its ``input_hash``.
"""

from typing import Annotated

from langchain_core.tools import tool

from v3.vendor.tradingagents_swing.dataflows import tool_trace
from v3.vendor.tradingagents_swing.dataflows.reddit import fetch_reddit_posts
from v3.vendor.tradingagents_swing.dataflows.stocktwits import fetch_stocktwits_messages


@tool
def get_stocktwits(
    ticker: Annotated[str, "Ticker symbol"],
) -> str:
    """
    Retrieve the recent StockTwits message stream for a ticker, including
    user-labeled Bullish/Bearish sentiment tags.
    Args:
        ticker (str): Ticker symbol
    Returns:
        str: Formatted recent messages, or a placeholder if unavailable
    """
    result = fetch_stocktwits_messages(ticker)
    tool_trace.record("get_stocktwits", {"ticker": ticker}, result)
    return result


@tool
def get_reddit(
    ticker: Annotated[str, "Ticker symbol"],
) -> str:
    """
    Retrieve recent Reddit posts mentioning a ticker across finance
    subreddits (wallstreetbets, stocks, investing, ...).
    Args:
        ticker (str): Ticker symbol
    Returns:
        str: Formatted recent posts, or a placeholder if unavailable
    """
    result = fetch_reddit_posts(ticker)
    tool_trace.record("get_reddit", {"ticker": ticker}, result)
    return result
