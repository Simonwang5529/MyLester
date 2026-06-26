"""Market story artifacts for objective world-event analysis.

The story is deliberately an artifact, not just a chat response: Markdown for
human review, JSON for auditability, and stable local files for download.
"""
from __future__ import annotations

import json
import os
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mypeice.agents.investment.ai_synthesis import _call as call_llm
from mypeice.agents.investment.event_classifier import EventClassifier
from mypeice.agents.investment.event_collector import EventCollector
from mypeice.agents.investment.event_analyzers import analyze_event
from mypeice.agents.investment.event_detection import EventDetector
from mypeice.agents.investment.impact_engine import ImpactEngine
from mypeice.agents.investment.market_interpretation_engine import MarketInterpretationEngine
from mypeice.agents.investment.shared_market_context import (
    apply_reasoning_lens,
    build_shared_market_context,
)
from mypeice.agents.investment.world_model_store import WorldModelStore


class MarketStoryService:
    """Create and retrieve objective daily market-story artifacts."""

    def __init__(
        self,
        artifact_dir: str | Path | None = None,
        collector: EventCollector | None = None,
        classifier: EventClassifier | None = None,
        impact_engine: ImpactEngine | None = None,
        interpretation_engine: MarketInterpretationEngine | None = None,
        wm_store: WorldModelStore | None = None,
        event_detector: EventDetector | None = None,
    ) -> None:
        self.artifact_dir = Path(
            artifact_dir
            or os.getenv("MYPEICE_MARKET_STORY_DIR")
            or Path.home() / ".mypeice" / "market_stories"
        )
        self.artifact_dir.mkdir(parents=True, exist_ok=True)
        self.collector = collector or EventCollector()
        self.classifier = classifier or EventClassifier()
        self.impact_engine = impact_engine or ImpactEngine()
        self.interpretation_engine = interpretation_engine or MarketInterpretationEngine()
        self._wm_store = wm_store or WorldModelStore()
        self._event_detector = event_detector or EventDetector(self.classifier)

    def generate(
        self,
        *,
        portfolio_summary: dict[str, Any] | None = None,
        daily_brief: dict[str, Any] | None = None,
        raw_events: list[dict[str, Any]] | None = None,
        classified_events: list[dict[str, Any]] | None = None,
        scored_events: list[dict[str, Any]] | None = None,
        coverage_report: dict[str, Any] | None = None,
        as_of: str | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        story_date = as_of or now.date().isoformat()
        story_id = _safe_story_id(story_date)
        if scored_events is None:
            raw_events = raw_events if raw_events is not None else self.collector.collect_all()
            classified_events = (
                classified_events
                if classified_events is not None
                else self.classifier.classify_many(raw_events)
            )
            scored_events = self.impact_engine.score_and_act(
                classified_events,
                portfolio_summary=None,
            )
            coverage_report = coverage_report or getattr(self.collector, "coverage_report", {})
        else:
            raw_events = raw_events or []
            classified_events = classified_events or scored_events
            coverage_report = coverage_report or {}
        events_persisted = self._persist_events_to_wm(scored_events, story_date)
        story_clusters = _build_story_clusters(scored_events)
        event_summary = _summarize_events(scored_events, coverage_report, story_clusters)
        market_interpretation = self.interpretation_engine.interpret_events(
            scored_events,
            as_of=story_date,
        )
        shared_context = build_shared_market_context(
            as_of=story_date,
            events=scored_events,
            event_summary=event_summary,
            portfolio=portfolio_summary or {},
            dynamic={"market_interpretation": market_interpretation},
            source_quality=coverage_report or {},
        )
        payload = {
            "story_id": story_id,
            "as_of": story_date,
            "generated_at": now.isoformat(),
            "scope": "objective_world_event_story",
            "source_note": (
                "This artifact summarizes captured world, market, macro, industry, "
                "earnings, filing, and thematic events. It is not a buy/sell plan."
            ),
            "event_summary": event_summary,
            "story_clusters": story_clusters,
            "market_interpretation": market_interpretation,
            "events": scored_events,
            "coverage_report": coverage_report,
            "shared_context": shared_context.to_dict(),
            "reasoning_lens": apply_reasoning_lens(shared_context, "market_story"),
            "portfolio_context": _compact_portfolio_context(portfolio_summary or {}),
            "daily_brief": daily_brief or {},
        }
        narrative = self._build_narrative(payload)
        markdown = self._render_markdown(payload, narrative)
        json_path = self.artifact_dir / f"{story_id}.json"
        markdown_path = self.artifact_dir / f"{story_id}.md"
        json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        markdown_path.write_text(markdown, encoding="utf-8")
        metadata = self._metadata(story_id, markdown_path=markdown_path, json_path=json_path)
        metadata["events_persisted"] = events_persisted
        return metadata

    def latest(self) -> dict[str, Any] | None:
        paths = sorted(self.artifact_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not paths:
            return None
        story_id = paths[0].stem
        return self._metadata(
            story_id,
            markdown_path=self.artifact_dir / f"{story_id}.md",
            json_path=paths[0],
        )

    def path_for(self, story_id: str, fmt: str) -> Path:
        safe_id = _safe_story_id(story_id)
        suffix = ".json" if fmt.lower() in {"json", "raw"} else ".md"
        path = self.artifact_dir / f"{safe_id}{suffix}"
        if not path.exists():
            raise FileNotFoundError(path)
        return path

    def _metadata(self, story_id: str, *, markdown_path: Path, json_path: Path) -> dict[str, Any]:
        return {
            "story_id": story_id,
            "markdown_path": str(markdown_path),
            "json_path": str(json_path),
            "download_markdown_url": f"/investment/market-story/download/{story_id}?format=markdown",
            "download_json_url": f"/investment/market-story/download/{story_id}?format=json",
        }

    def _persist_events_to_wm(
        self,
        events: list[dict[str, Any]],
        story_date: str,
    ) -> int:
        inserted = 0
        for ev in events:
            score = float(ev.get("impact_score") or 0)
            tickers = [str(t) for t in (ev.get("affected_tickers") or []) if t]
            if not tickers:
                continue
            detected = self._event_detector.detect(ev)
            # Always persist events that require deep analysis (earnings, regulatory, etc.).
            # The score filter only gates general news — important event types must get through.
            if score < 30 and not detected.get("requires_deep_analysis"):
                continue
            analyzer_input = {**ev, **detected}
            analysis = analyze_event(analyzer_input, {"impact_score": score})
            observation_ids = self._persist_raw_observations(ev, tickers, story_date, analysis)
            enriched = {
                **ev,
                "detected_event": detected,
                "event_analysis": analysis,
                "linked_observation_ids": observation_ids,
            }
            _, was_inserted = self._wm_store.save_interpreted_event(
                as_of=story_date,
                event_type=str(ev.get("event_type") or "general_news"),
                affected_tickers=tickers,
                direction=str(ev.get("direction") or "neutral"),
                confidence=_confidence_label(analysis.get("confidence"), score),
                time_horizon=_normalized_time_horizon(analysis.get("time_horizon") or ev.get("time_horizon")),
                money_type=str(analysis.get("money_type") or ev.get("money_type") or "unknown"),
                expected_mechanism=str(
                    analysis.get("market_interpretation")
                    or analysis.get("fact_change")
                    or ev.get("summary")
                    or ev.get("title")
                    or ""
                ),
                invalidators=list(analysis.get("invalidators") or []),
                source_title=str(ev.get("title") or ""),
                source_url=str(ev.get("url") or ""),
                raw_json=enriched,
            )
            if was_inserted:
                inserted += 1
        return inserted

    def _persist_raw_observations(
        self,
        event: dict[str, Any],
        tickers: list[str],
        story_date: str,
        analysis: dict[str, Any],
    ) -> list[str]:
        observation_ids = []
        published_at = str(event.get("published_at") or event.get("published") or story_date)
        for ticker in tickers:
            obs_id = self._wm_store.save_observation(
                source_type=str(event.get("source_type") or event.get("collection_source") or "market_story"),
                ticker=ticker,
                published_at=published_at,
                source=str(event.get("source") or "market_story"),
                title=str(event.get("title") or ""),
                url=str(event.get("url") or ""),
                author=str(event.get("author") or ""),
                raw_text=str(event.get("raw_text") or event.get("summary") or ""),
                summary=str(analysis.get("fact_change") or event.get("summary") or ""),
                tickers_mentioned=tickers,
                credibility_score=float(event.get("credibility_score") or 0.6),
                sentiment=str(event.get("direction") or event.get("sentiment") or "neutral"),
                raw_json={**event, "event_analysis": analysis},
            )
            observation_ids.append(obs_id)
        return observation_ids

    def _build_narrative(self, payload: dict[str, Any]) -> str:
        prompt = _story_prompt(payload)
        if prompt:
            try:
                response = call_llm(
                    [
                        {
                            "role": "system",
                            "content": (
                                "Write objective world and market event notes. Be concise, "
                                "evidence-first, and do not give buy/sell instructions."
                            ),
                        },
                        {"role": "user", "content": prompt},
                    ],
                    max_tokens=650,
                    temperature=0.2,
                )
                if response:
                    return response.strip()
            except Exception:
                pass
        return _fallback_narrative(payload)

    def _render_markdown(self, payload: dict[str, Any], narrative: str) -> str:
        summary = payload.get("event_summary") or {}
        clusters = payload.get("story_clusters") or []
        coverage = payload.get("coverage_report") or {}
        lines = [
            f"# Market Story - {payload.get('as_of')}",
            "",
            f"Generated: {payload.get('generated_at')}",
            "",
            payload.get("source_note", ""),
            "",
            "## Story",
            narrative,
            "",
            "## Captured Facts",
            f"- Events captured: {summary.get('event_count', 0)}",
            f"- Event types: {_compact_json(summary.get('event_type_counts') or {})}",
            f"- Directions: {_compact_json(summary.get('direction_counts') or {})}",
            f"- Main tickers/themes: {_compact_json(summary.get('ticker_counts') or {})}",
            "",
            "## Top Story Clusters",
        ]
        lines.extend(_cluster_lines(clusters))
        lines.extend(["", "## Themes"])
        lines.extend(_theme_lines(summary.get("themes") or {}))
        lines.extend(["", "## Source Coverage"])
        lines.extend(_coverage_lines(coverage))
        lines.extend(["", "## Audit Note"])
        lines.append("The paired JSON file preserves the raw events and coverage report used to generate this story.")
        return "\n".join(lines) + "\n"


def _confidence_label(value: Any, impact_score: float) -> str:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        confidence = 0.0
    if confidence >= 0.7 or impact_score >= 70:
        return "high"
    if confidence >= 0.5 or impact_score >= 40:
        return "medium"
    return "low"


def _normalized_time_horizon(value: Any) -> str:
    text = str(value or "").lower()
    if "intraday" in text:
        return "intraday"
    if "1-2d" in text or "1d" in text or "2d" in text:
        return "1-2d"
    if "1-3m" in text or "month" in text:
        return "1-3m"
    if "1-2w" in text or "week" in text:
        return "1-2w"
    return "1-2w"


def _story_prompt(payload: dict[str, Any]) -> str:
    summary = payload.get("event_summary") or {}
    facts = {
        "as_of": payload.get("as_of"),
        "reasoning_lens": payload.get("reasoning_lens"),
        "event_summary": summary,
        "top_story_clusters": (payload.get("story_clusters") or [])[:10],
        "coverage_high_level": _coverage_high_level(payload.get("coverage_report") or {}),
    }
    return (
        "Turn these captured facts into one objective daily world/market story in Chinese. "
        "Only describe facts, source patterns, and cautious analysis of why the information matters. "
        "Do not recommend buying, selling, trading, position sizing, or portfolio actions. "
        "Keep it under 260 Chinese words.\n\n"
        f"{json.dumps(facts, ensure_ascii=False, default=str)}"
    )


def _fallback_narrative(payload: dict[str, Any]) -> str:
    summary = payload.get("event_summary") or {}
    clusters = payload.get("story_clusters") or []
    lead = clusters[0].get("representative_title") if clusters else "no single headline dominated the scan"
    types = ", ".join((summary.get("event_type_counts") or {}).keys()) or "general news"
    tickers = ", ".join((summary.get("ticker_counts") or {}).keys()) or "broad market"
    return (
        f"今天捕捉到的世界/市场信息主线是：{lead}。系统记录了 "
        f"{summary.get('event_count', 0)} 条事件，并合并成 {summary.get('story_cluster_count', 0)} 个故事簇；主要类型包括 {types}，"
        f"涉及的核心标的或主题包括 {tickers}。这些信息反映了新闻流、财报、"
        "宏观和行业叙事之间的相互作用；当前文件只陈述被捕捉到的事实和谨慎分析，"
        "不构成任何买卖或交易建议。"
    )


def _event_lines(events: list[dict[str, Any]]) -> list[str]:
    if not events:
        return ["- No high-signal events captured."]
    return [
        (
            f"- {ev.get('title', 'Untitled')} | {ev.get('event_type', 'event')} | "
            f"{ev.get('direction', 'neutral')} | score {ev.get('impact_score', 0)} | "
            f"source {ev.get('source', 'unknown')}"
        )
        for ev in events[:12]
    ]


def _cluster_lines(clusters: list[dict[str, Any]]) -> list[str]:
    if not clusters:
        return ["- No high-signal story clusters captured."]
    rows = []
    for cluster in clusters[:12]:
        rows.append(
            f"- {cluster.get('representative_title', 'Untitled')} | "
            f"{cluster.get('event_type', 'event')} | {cluster.get('dominant_direction', 'neutral')} | "
            f"score {cluster.get('cluster_score', 0)} | "
            f"{cluster.get('event_count', 0)} reports | "
            f"sources: {', '.join(cluster.get('sources', [])[:4])}"
        )
    return rows


def _theme_lines(themes: dict[str, list[str]]) -> list[str]:
    if not themes:
        return ["- No clear event themes were detected."]
    rows = []
    for theme, titles in list(themes.items())[:8]:
        rows.append(f"- {theme}: {'; '.join(titles[:3])}")
    return rows


def _coverage_lines(coverage: dict[str, Any]) -> list[str]:
    if not coverage:
        return ["- Coverage report was not available."]
    if "source_status_counts" in coverage:
        return [f"- Source status counts: {_compact_json(coverage.get('source_status_counts') or {})}"]
    rows = []
    for key, value in list(coverage.items())[:10]:
        if isinstance(value, dict):
            rows.append(f"- {key}: {value.get('status', 'unknown')} ({value.get('count', 0)} items)")
    return rows or ["- Coverage report was available but had no summarized statuses."]


def _summarize_events(
    events: list[dict[str, Any]],
    coverage: dict[str, Any],
    story_clusters: list[dict[str, Any]],
) -> dict[str, Any]:
    type_counts = Counter(str(e.get("event_type") or "unknown") for e in events)
    direction_counts = Counter(str(e.get("direction") or "neutral") for e in events)
    ticker_counts: Counter[str] = Counter()
    source_counts = Counter(str(e.get("source") or e.get("source_type") or "unknown") for e in events)
    themes: dict[str, list[str]] = defaultdict(list)
    for event in events:
        for ticker in event.get("affected_tickers") or []:
            ticker_counts[str(ticker)] += 1
        event_type = str(event.get("event_type") or "unknown")
        title = str(event.get("title") or "Untitled")
        if len(themes[event_type]) < 5:
            themes[event_type].append(title)
    return {
        "event_count": len(events),
        "story_cluster_count": len(story_clusters),
        "event_type_counts": dict(type_counts.most_common()),
        "direction_counts": dict(direction_counts.most_common()),
        "ticker_counts": dict(ticker_counts.most_common(12)),
        "source_counts": dict(source_counts.most_common(12)),
        "themes": dict(themes),
        "top_story_clusters": [
            {
                "representative_title": c.get("representative_title"),
                "event_type": c.get("event_type"),
                "event_count": c.get("event_count"),
                "cluster_score": c.get("cluster_score"),
                "tickers": c.get("tickers"),
            }
            for c in story_clusters[:8]
        ],
        "coverage_high_level": _coverage_high_level(coverage),
    }


def _build_story_clusters(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        buckets[_cluster_key(event)].append(event)

    clusters = [_cluster_from_events(key, grouped) for key, grouped in buckets.items()]
    clusters.sort(
        key=lambda c: (
            c["cluster_score"],
            c["event_count"],
            c["source_count"],
            c["max_impact_score"],
        ),
        reverse=True,
    )
    return clusters


def _cluster_from_events(key: str, events: list[dict[str, Any]]) -> dict[str, Any]:
    sources = Counter(str(e.get("source") or e.get("source_type") or "unknown") for e in events)
    directions = Counter(str(e.get("direction") or "neutral") for e in events)
    tickers: Counter[str] = Counter()
    titles = []
    for event in events:
        title = str(event.get("title") or "Untitled")
        titles.append(title)
        for ticker in event.get("affected_tickers") or []:
            tickers[str(ticker)] += 1
    representative = max(
        events,
        key=lambda e: (
            float(e.get("impact_score") or 0),
            len(str(e.get("title") or "")),
        ),
    )
    max_score = float(representative.get("impact_score") or 0)
    source_bonus = min(10.0, len(sources) * 1.5)
    evidence_bonus = min(10.0, len(events) * 1.0)
    cluster_score = round(min(100.0, max_score + source_bonus + evidence_bonus), 1)
    evidence = sorted(
        (
            {
                "title": str(event.get("title") or "Untitled"),
                "source": str(event.get("source") or event.get("source_type") or "unknown"),
                "url": event.get("url"),
                "published_at": event.get("published_at"),
                "impact_score": event.get("impact_score"),
                "direction": event.get("direction"),
            }
            for event in events
        ),
        key=lambda e: (float(e.get("impact_score") or 0), str(e.get("published_at") or "")),
        reverse=True,
    )
    return {
        "cluster_id": key,
        "representative_title": str(representative.get("title") or titles[0] or "Untitled"),
        "event_type": str(representative.get("event_type") or "unknown"),
        "dominant_direction": directions.most_common(1)[0][0] if directions else "neutral",
        "event_count": len(events),
        "source_count": len(sources),
        "sources": [s for s, _ in sources.most_common()],
        "tickers": [t for t, _ in tickers.most_common(12)],
        "max_impact_score": max_score,
        "cluster_score": cluster_score,
        "evidence": evidence[:8],
    }


def _cluster_key(event: dict[str, Any]) -> str:
    event_type = str(event.get("event_type") or "unknown")
    tickers = [str(t).upper() for t in event.get("affected_tickers") or []]
    primary_ticker = str(event.get("primary_ticker") or "").upper()
    ticker_part = tickers[0] if tickers else primary_ticker or "broad"
    if ticker_part != "broad" and event_type in {
        "earnings",
        "analyst_rating",
        "analyst_price_target",
        "valuation",
        "litigation",
        "regulation",
        "sec_filing",
        "insider_trade",
    }:
        return f"{event_type}:{ticker_part}"
    title = str(event.get("title") or event.get("summary") or "")
    tokens = _title_tokens(title)
    token_part = "-".join(tokens[:2]) if tokens else _slug(title)[:40] or "untitled"
    return f"{event_type}:{ticker_part}:{token_part}"


def _title_tokens(title: str) -> list[str]:
    stop = {
        "the", "and", "for", "with", "from", "after", "before", "that", "this",
        "stock", "stocks", "shares", "share", "market", "markets", "nasdaq",
        "nyse", "why", "what", "how", "buy", "sell", "today", "latest",
        "report", "reports", "says", "said", "over", "under", "into",
    }
    words = re.findall(r"[A-Za-z0-9]+", title.lower())
    return [w for w in words if len(w) > 2 and w not in stop]


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def _coverage_high_level(coverage: dict[str, Any]) -> dict[str, Any]:
    if not coverage:
        return {}
    if "source_status_counts" in coverage:
        return {
            "source_status_counts": coverage.get("source_status_counts"),
            "total_sources": coverage.get("total_sources"),
            "total_events": coverage.get("total_events"),
        }
    statuses = Counter()
    for value in coverage.values():
        if isinstance(value, dict):
            statuses[str(value.get("status") or "unknown")] += 1
    return {"source_status_counts": dict(statuses)}


def _compact_portfolio_context(portfolio_summary: dict[str, Any]) -> dict[str, Any]:
    if not portfolio_summary:
        return {}
    return {
        "total_value": portfolio_summary.get("total_value"),
        "position_tickers": [
            p.get("ticker") for p in (portfolio_summary.get("positions") or []) if p.get("ticker")
        ],
    }


def _compact_json(value: dict[str, Any]) -> str:
    if not value:
        return "{}"
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _safe_story_id(value: str) -> str:
    safe = re.sub(r"[^0-9A-Za-z_.-]", "-", value.strip())
    return safe or datetime.now(timezone.utc).date().isoformat()
