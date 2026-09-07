"""AV 文章多票共现 → 无向加权链路图(spec §5.3 修正版:纯共现边)。

PIT:snapshot 只吃 time_published ≤ as_of 的文章;10-K 客户集中度因匿名
披露无法给边身份,降级为节点属性,不在本模块。
"""
from __future__ import annotations

import itertools
import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any


def co_mention_edges(
    articles: list[dict[str, Any]], *, min_relevance: float = 0.15
) -> dict[str, float]:
    edges: dict[str, float] = {}
    for art in articles:
        legs = []
        for ts in art.get("ticker_sentiment") or []:
            try:
                rel = float(ts.get("relevance_score") or 0.0)
            except (TypeError, ValueError):
                continue
            ticker = str(ts.get("ticker") or "").upper()
            if ticker and rel >= min_relevance:
                legs.append((ticker, rel))
        for (ta, ra), (tb, rb) in itertools.combinations(sorted(legs), 2):
            if ta == tb:
                continue
            key = f"{ta}|{tb}"
            edges[key] = edges.get(key, 0.0) + min(ra, rb)
    return edges


def build_adjacency(edges: dict[str, float]) -> dict[str, dict[str, float]]:
    """边表→邻接表。panel 每行查邻居,O(E)/行不可接受,月度图预构建一次。"""
    adj: dict[str, dict[str, float]] = {}
    for key, w in edges.items():
        a, b = key.split("|", 1)
        adj.setdefault(a, {})[b] = w
        adj.setdefault(b, {})[a] = w
    return adj


def neighbors(edges: dict[str, float], ticker: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for key, w in edges.items():
        a, b = key.split("|", 1)
        if a == ticker:
            out[b] = w
        elif b == ticker:
            out[a] = w
    return out


def build_graph_snapshot(
    cache_dir: Path, *, as_of: str, window_days: int = 90
) -> dict[str, Any]:
    lower = (date.fromisoformat(as_of) - timedelta(days=window_days)).strftime("%Y%m%d")
    upper = as_of.replace("-", "")
    articles: list[dict[str, Any]] = []
    multi = total = 0
    seen_urls: set[str] = set()
    for path in sorted(Path(cache_dir).glob("news_*.json")):
        try:
            feed = json.loads(path.read_text()).get("feed") or []
        except (json.JSONDecodeError, OSError):
            continue
        for art in feed:
            tp = str(art.get("time_published") or "")[:8]
            url = str(art.get("url") or "")
            if not (lower <= tp <= upper) or url in seen_urls:
                continue  # 同一文章会出现在多票的当日文件里,URL 去重
            seen_urls.add(url)
            total += 1
            if len(art.get("ticker_sentiment") or []) >= 2:
                multi += 1
            articles.append(art)
    edges = co_mention_edges(articles)
    nodes = {t for key in edges for t in key.split("|", 1)}
    return {
        "as_of": as_of,
        "window_days": window_days,
        "edges": edges,
        "density": {
            "articles": total,
            "multi_ticker_articles": multi,
            "multi_ticker_share": (multi / total) if total else None,
            "nodes": len(nodes),
            "edge_count": len(edges),
        },
    }
