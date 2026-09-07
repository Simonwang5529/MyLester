import json

from .alpha_vantage_common import (
    AlphaVantageRateLimitError,
    _make_api_request,
    format_datetime_for_api,
)


def _format_feed(payload: dict, header: str) -> str:
    """Render a NEWS_SENTIMENT feed as prompt-ready markdown.

    The raw payload is a dict; handing it to the LLM as repr'd JSON wastes
    tokens and buries titles under sentiment metadata, so we keep title,
    source, timestamp, summary, url, and the per-article sentiment label.
    """
    feed = payload.get("feed") or []
    if not feed:
        return f"{header}\n\nNo articles in this window."
    lines = [header, ""]
    for article in feed:
        title = str(article.get("title") or "").strip()
        source = str(article.get("source") or "?").strip()
        published = str(article.get("time_published") or "?")[:13]  # YYYYMMDDTHHMM, UTC
        lines.append(f"### {title} (source: {source}, published: {published} UTC)")
        summary = str(article.get("summary") or "").strip()
        if summary:
            lines.append(summary)
        sentiment = article.get("overall_sentiment_label")
        if sentiment:
            lines.append(f"Sentiment: {sentiment}")
        url = str(article.get("url") or "").strip()
        if url:
            lines.append(f"Link: {url}")
        lines.append("")
    return "\n".join(lines)


def _news_request(params: dict, header: str) -> str:
    # _make_api_request returns the raw response TEXT for data responses
    # (it only json-parses to sniff error notices), so parse here.
    payload = _make_api_request("NEWS_SENTIMENT", params)
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            return payload  # non-JSON body — pass through untouched
    # The hidden abuse quota answers every request with a bare {} — no
    # "Information"/"Note" notice — which reads as "no news" if passed through
    # (measured 2026-08-05, scripts/research/news_history_backfill.py). A real
    # empty window still carries the "feed" key, so its absence is the quota
    # signature; raise so the vendor chain can fall through / label it.
    if not isinstance(payload, dict) or "feed" not in payload:
        raise AlphaVantageRateLimitError(
            "NEWS_SENTIMENT returned a payload without 'feed' — hidden quota signature"
        )
    return _format_feed(payload, header)


def get_news(ticker, start_date, end_date) -> str:
    """Returns market news & sentiment for a ticker as prompt-ready text.

    Args:
        ticker: Stock symbol for news articles.
        start_date: Start date for news search.
        end_date: End date for news search.
    """

    params = {
        "tickers": ticker,
        "time_from": format_datetime_for_api(start_date),
        "time_to": format_datetime_for_api(end_date),
    }

    return _news_request(
        params, f"## {ticker} news (Alpha Vantage), {start_date} to {end_date}:"
    )

def get_global_news(curr_date, look_back_days: int | None = None, limit: int | None = None) -> str:
    """Returns global market news & sentiment as prompt-ready text.

    Args:
        curr_date: Current date in yyyy-mm-dd format.
        look_back_days: Days to look back; ``None`` falls back to
            ``global_news_lookback_days`` from the active config.
        limit: Max articles; ``None`` falls back to
            ``global_news_article_limit`` from the active config.
    """
    from datetime import datetime, timedelta

    from .config import get_config

    config = get_config()
    if look_back_days is None:
        look_back_days = config["global_news_lookback_days"]
    if limit is None:
        limit = config["global_news_article_limit"]

    # Calculate start date
    curr_dt = datetime.strptime(curr_date, "%Y-%m-%d")
    start_dt = curr_dt - timedelta(days=look_back_days)
    start_date = start_dt.strftime("%Y-%m-%d")

    params = {
        "topics": "financial_markets,economy_macro,economy_monetary",
        "time_from": format_datetime_for_api(start_date),
        "time_to": format_datetime_for_api(curr_date),
        "limit": str(limit),
    }

    return _news_request(
        params, f"## Global macro news (Alpha Vantage), {start_date} to {curr_date}:"
    )


def get_insider_transactions(symbol: str) -> dict[str, str] | str:
    """Returns latest and historical insider transactions by key stakeholders.

    Covers transactions by founders, executives, board members, etc.

    Args:
        symbol: Ticker symbol. Example: "IBM".

    Returns:
        Dictionary containing insider transaction data or JSON string.
    """

    params = {
        "symbol": symbol,
    }

    return _make_api_request("INSIDER_TRANSACTIONS", params)
