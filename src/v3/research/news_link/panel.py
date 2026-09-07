"""事件面板组装(spec §5.4):一行 = ticker × 归属交易时段。

两遍:pass1 每票每时段聚合(dedup→aggregate→staleness);pass2 用链路边
join 邻居同时段情绪成 inbound_signal,再贴 R₀/drift 残差(SPY 主基准,
QQQ 稳健列)。build_panel 吃内存 dict 便于测试;文件 IO 在 runner。
"""
from __future__ import annotations

from typing import Any, Callable

from v3.agents.investment.v3_tradingagents.av_news_dedup import (
    aggregate_news,
    dedup_articles,
)
from v3.research.news_link.alignment import (
    assign_session,
    compute_returns,
    event_windows,
    parse_time_published,
)
from v3.research.news_link.staleness import staleness_score

_TRAILING = 10  # staleness 历史窗(Tetlock trailing-10)


def _av_to_dedup_fields(article: dict[str, Any], ticker: str) -> dict[str, Any]:
    """aggregate_news 读 ticker_relevance/sentiment_score;从 AV 原始字段映射。"""
    rel = sent = None
    for ts in article.get("ticker_sentiment") or []:
        if str(ts.get("ticker") or "").upper() == ticker.upper():
            rel = ts.get("relevance_score")
            sent = ts.get("ticker_sentiment_score")
            break
    return {**article, "ticker_relevance": rel, "sentiment_score": sent}


def ticker_day_aggregate(
    articles: list[dict[str, Any]], ticker: str, *, prior_titles: list[str]
) -> dict[str, Any] | None:
    if not articles:
        return None
    mapped = [_av_to_dedup_fields(a, ticker) for a in articles]
    clusters = dedup_articles(mapped)
    agg = aggregate_news(clusters)
    reps = [str(c["representative"].get("title") or "") for c in clusters]
    scores = [s for s in (staleness_score(t, prior_titles) for t in reps) if s is not None]
    return {
        **agg,
        "cluster_count": len(clusters),
        "staleness": max(scores) if scores else None,
        "staleness_history_n": len(prior_titles),
        "rep_titles": reps,
    }


def build_panel(
    files: dict[tuple[str, str], list[dict[str, Any]]],
    *,
    start: str,
    end: str,
    edges_fn: Callable[[str], dict[str, dict[str, float]]],
    closes_fn: Callable[[str], dict[str, float]],
    bench: dict[str, dict[str, float]],
    trading_days: list[str],
    source_tz: str,
) -> list[dict[str, Any]]:
    # pass1:文章按 (ticker, 归属时段) 分桶,时序推进 staleness 历史
    buckets: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for (_day, ticker), articles in sorted(files.items()):
        for art in articles:
            ts = parse_time_published(str(art.get("time_published") or ""), source_tz=source_tz)
            session = assign_session(ts, trading_days)
            if session and start <= session <= end:
                buckets.setdefault((ticker, session), []).append(art)

    aggs: dict[tuple[str, str], dict[str, Any]] = {}
    history: dict[str, list[str]] = {}
    for (ticker, session) in sorted(buckets, key=lambda k: (k[1], k[0])):
        agg = ticker_day_aggregate(
            buckets[(ticker, session)], ticker,
            prior_titles=list(history.get(ticker, []))[-_TRAILING:],
        )
        if agg is None:
            continue
        aggs[(ticker, session)] = agg
        history.setdefault(ticker, []).extend(agg["rep_titles"])

    # pass2:inbound join + 收益。edges_fn(session) 返回该时段 PIT 图的邻接表
    # (预注册§2.1:月 M 的时段用 as-of M-1 月末的图,任何边不得由未来文章形成)。
    rows: list[dict[str, Any]] = []
    for (ticker, session), agg in aggs.items():
        inbound = 0.0
        inbound_weight_sum = 0.0
        inbound_edges = 0
        for other, w in edges_fn(session).get(ticker, {}).items():
            o = aggs.get((other, session))
            if o and o.get("weighted_sentiment") is not None:
                inbound += w * float(o["weighted_sentiment"])
                inbound_weight_sum += w
                inbound_edges += 1
        windows = event_windows(session, trading_days)
        row = {
            "ticker": ticker,
            "session": session,
            "own_sentiment": agg.get("weighted_sentiment"),
            "own_article_mass": agg.get("weighted_article_count"),
            "cluster_count": agg["cluster_count"],
            "staleness": agg["staleness"],
            "staleness_history_n": agg["staleness_history_n"],
            "inbound_signal": inbound,
            "inbound_weight_sum": inbound_weight_sum,
            "inbound_edges": inbound_edges,
            "r0": None, "resid_5d": None, "resid_20d": None,
            "resid_5d_qqq": None, "resid_20d_qqq": None,
        }
        if windows:
            closes = closes_fn(ticker)
            r_spy = compute_returns(closes, bench["SPY"], windows)
            r_qqq = compute_returns(closes, bench["QQQ"], windows)
            row.update({"r0": r_spy["r0"], "resid_5d": r_spy["resid_5d"],
                        "resid_20d": r_spy["resid_20d"],
                        "resid_5d_qqq": r_qqq["resid_5d"],
                        "resid_20d_qqq": r_qqq["resid_20d"]})
        rows.append(row)
    return rows
