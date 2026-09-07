"""Article normalization, dedup, and relevance weighting (spec §6.2-§6.5).

L1 = exact normalized-URL dedup; L2 = (source, normalized title, publication
hour) near-exact dedup. L3 (embedding clusters) is P2 — token-based title
matching inside the same publication day stands in for syndication collapse.
ponytail: no embeddings in v1.1 — upgrade path is a drop-in replacement of
`_l3_key` once an embedding service exists.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

_TITLE_JUNK = re.compile(r"[^a-z0-9 ]+")
_WS = re.compile(r"\s+")


def normalize_url(url: str) -> str:
    parsed = urlparse(str(url or "").strip().lower())
    return f"{parsed.netloc}{parsed.path}".rstrip("/")


def normalize_title(title: str) -> str:
    text = _TITLE_JUNK.sub(" ", str(title or "").strip().lower())
    return _WS.sub(" ", text).strip()


def _publication_hour(time_published: str) -> str:
    # AV format 20260727T103000 → 20260727T10
    return str(time_published or "")[:11]


def _publication_day(time_published: str) -> str:
    return str(time_published or "")[:8]


def _title_token_set(title: str) -> frozenset[str]:
    return frozenset(normalize_title(title).split())


def _token_set_ratio(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def dedup_articles(
    articles: list[dict[str, Any]], *, syndication_ratio: float = 0.8
) -> list[dict[str, Any]]:
    """Collapse duplicates into clusters.

    Returns [{"representative": article, "articles": [...], "size": n}] where
    size counts the merged duplicates (used as 1/novelty downweight, §6.4).
    """
    clusters: list[dict[str, Any]] = []
    by_l1: dict[str, dict[str, Any]] = {}
    by_l2: dict[tuple[str, str, str], dict[str, Any]] = {}

    for article in articles:
        l1 = normalize_url(article.get("url") or "")
        l2 = (
            str(article.get("source") or "").strip().lower(),
            normalize_title(article.get("title") or ""),
            _publication_hour(article.get("time_published") or ""),
        )
        cluster = by_l1.get(l1) if l1 else None
        if cluster is None:
            cluster = by_l2.get(l2)
        if cluster is None:
            tokens = _title_token_set(article.get("title") or "")
            day = _publication_day(article.get("time_published") or "")
            for candidate in clusters:
                if candidate["_day"] != day:
                    continue
                if _token_set_ratio(tokens, candidate["_tokens"]) >= syndication_ratio:
                    cluster = candidate
                    break
        if cluster is None:
            cluster = {
                "representative": article,
                "articles": [],
                "size": 0,
                "_tokens": _title_token_set(article.get("title") or ""),
                "_day": _publication_day(article.get("time_published") or ""),
            }
            clusters.append(cluster)
        cluster["articles"].append(article)
        cluster["size"] += 1
        if l1:
            by_l1[l1] = cluster
        by_l2[l2] = cluster

    for cluster in clusters:
        cluster.pop("_tokens", None)
        cluster.pop("_day", None)
    return clusters


def article_weight(
    article: dict[str, Any],
    *,
    cluster_size: int,
    source_quality: float = 1.0,
    recency_weight: float = 1.0,
) -> float:
    """§6.4: relevance × source_quality × novelty(1/cluster_size) × recency."""
    try:
        relevance = float(article.get("ticker_relevance") or 0.0)
    except (TypeError, ValueError):
        relevance = 0.0
    novelty = 1.0 / max(cluster_size, 1)
    return max(relevance, 0.0) * source_quality * novelty * recency_weight


def aggregate_news(clusters: list[dict[str, Any]]) -> dict[str, Any]:
    """Ticker-day news aggregates (§6.5-§6.6) over deduped clusters."""
    weights: list[float] = []
    sentiments: list[tuple[float, float]] = []  # (weight, sentiment)
    source_mass: dict[str, float] = {}
    for cluster in clusters:
        size = cluster["size"]
        for article in cluster["articles"]:
            w = article_weight(article, cluster_size=size)
            if w <= 0:
                continue
            weights.append(w)
            source = str(article.get("source") or "unknown").strip().lower()
            source_mass[source] = source_mass.get(source, 0.0) + w
            try:
                sentiment = float(article.get("sentiment_score"))
            except (TypeError, ValueError):
                sentiment = None
            if sentiment is not None:
                sentiments.append((w, sentiment))
    total = sum(weights)
    weighted_sentiment = None
    dispersion = None
    if sentiments and total > 0:
        s_total = sum(w for w, _ in sentiments)
        weighted_sentiment = sum(w * s for w, s in sentiments) / s_total
        dispersion = (
            sum(w * (s - weighted_sentiment) ** 2 for w, s in sentiments) / s_total
        ) ** 0.5
    top_source_share = (max(source_mass.values()) / total) if total > 0 else None
    return {
        "weighted_article_count": total,
        "unique_article_clusters": len(clusters),
        "unique_sources": len(source_mass),
        "top_source_share": top_source_share,
        "weighted_sentiment": weighted_sentiment,
        "sentiment_dispersion": dispersion,
        "relevance_mass": total,
    }


def title_token_similarity(a: str, b: str) -> float:
    """公共包装:研究侧 staleness(trailing 相似度)复用同一 tokenization。"""
    return _token_set_ratio(_title_token_set(a), _title_token_set(b))
