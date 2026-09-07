"""Tetlock 式陈旧度:与该票 trailing 历史标题的最大 token 相似度(spec §5.2)。"""
from __future__ import annotations

from v3.agents.investment.v3_tradingagents.av_news_dedup import title_token_similarity


def staleness_score(title: str, prior_titles: list[str]) -> float | None:
    if not prior_titles:
        return None
    return max(title_token_similarity(title, p) for p in prior_titles)
