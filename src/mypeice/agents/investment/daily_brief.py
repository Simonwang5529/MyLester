"""Daily Action Brief — orchestrates collect → classify → score → store → email.

Generates a structured brief every market day answering:
  1. What happened in the world today?
  2. Which events affect my portfolio?
  3. What should I do (or not do)?

LLM use (optional, only if ANTHROPIC_API_KEY or OPENAI_API_KEY is set):
  Python handles all numbers, rules, and scoring.
  LLM only writes the plain-language summary sentence per event.
  If no key is set the brief is still fully functional — just uses
  the rule-generated action strings directly.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.config import get_risk_profile, risk_profile_summary
from mypeice.agents.investment.event_classifier import EventClassifier
from mypeice.agents.investment.event_collector import EventCollector
from mypeice.agents.investment.event_reasoner import EventReasoner, make_llm_call
from mypeice.agents.investment.impact_engine import ImpactEngine
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.watchlist import get_live_holdings

# Event types that warrant LLM interpretation (high information density)
_REASON_EVENT_TYPES = {
    "earnings_report", "earnings_guidance", "regulatory_action",
    "macro_release", "fed_speech", "customer_win", "product_launch",
    "competitor_move", "price_reaction_anomaly",
}


class DailyBriefService:
    """Generate, store, and optionally email the daily action brief."""

    def __init__(
        self,
        store: InvestmentStore | None = None,
        collector: EventCollector | None = None,
    ) -> None:
        self.store = store or InvestmentStore()
        self.collector = collector or EventCollector()
        self.classifier = EventClassifier()
        self.engine = ImpactEngine()
        self.reasoner = EventReasoner(llm_call=make_llm_call())
        self._ensure_schema()

    # ── Main entry point ───────────────────────────────────────────────────────

    def generate(
        self,
        portfolio_summary: dict[str, Any] | None = None,
        allocation_plan: dict[str, Any] | None = None,
        top_n: int = 5,
    ) -> dict[str, Any]:
        """Collect, classify, score events and build today's brief.

        Args:
            portfolio_summary: from PortfolioService.get_portfolio_summary()
            allocation_plan: from AllocationService.recommend_allocation()
            top_n: number of top events to include in brief

        Returns a brief dict suitable for API response, email, and DB storage.
        """
        today = datetime.now(timezone.utc).date().isoformat()

        # 1. Resolve live holdings and wire them into the collector.
        #    This makes core_tickers dynamic — reflects whatever is in the DB.
        live_tickers = get_live_holdings(self.store)
        if hasattr(self.collector, "core_tickers") and live_tickers != self.collector.core_tickers:
            self.collector.core_tickers = live_tickers

        # 2. Collect raw events
        raw_events = self.collector.collect_all()

        # 3. Classify
        classified = self.classifier.classify_many(raw_events)

        # 4. Score + apply portfolio rules
        scored = self.engine.score_and_act(classified, portfolio_summary)

        # 5. LLM reasoning for high-priority events (enrich before top-N selection)
        scored = self._reason_events(scored, portfolio_summary)

        # 6. Pick top N
        top_events = scored[:top_n]

        # 7. Derive overall portfolio action
        default_action = _derive_default_action(top_events, portfolio_summary)

        # 8. Build portfolio context section
        portfolio_context = _build_portfolio_context(portfolio_summary)

        # 9. Build suggested alerts
        suggested_alerts = _extract_suggested_alerts(top_events, portfolio_summary)

        brief: dict[str, Any] = {
            "brief_id": str(uuid.uuid4()),
            "brief_date": today,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "portfolio": portfolio_context,
            "default_action": default_action,
            "allocation_plan": allocation_plan,
            "top_events": top_events,
            "suggested_alerts": suggested_alerts,
            "total_events_scanned": len(raw_events),
            "event_type_counts": _count_types(classified),
            # Coverage report — distinguishes no-news / source-fail / weak / conflict
            "coverage_report": getattr(self.collector, "coverage_report", {}),
            "core_tickers_used": getattr(self.collector, "core_tickers", live_tickers),
            "risk_profile": risk_profile_summary(),
        }

        # 8. Save to DB (upsert by date)
        self._save(brief)

        return brief

    def _reason_events(
        self,
        scored: list[dict[str, Any]],
        portfolio_summary: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        """Attach LLM reasoning to events that warrant deep interpretation."""
        portfolio_ctx = _build_portfolio_context(portfolio_summary)
        result = []
        for ev in scored:
            event_type = str(ev.get("event_type") or ev.get("canonical_event_type") or "")
            if event_type not in _REASON_EVENT_TYPES:
                result.append(ev)
                continue
            payload = {
                "raw_observations": [ev],
                "detected_event": {
                    "event_type": event_type,
                    "affected_tickers": ev.get("affected_tickers") or [],
                    "direction": ev.get("direction"),
                    "confidence": ev.get("confidence"),
                },
                "analyzer_output": {
                    "impact_score": ev.get("impact_score"),
                    "action": ev.get("action"),
                    "market_interpretation": ev.get("action_reason") or "",
                    "confidence": ev.get("confidence"),
                    "should_persist": ev.get("impact_score", 0) >= 60,
                },
                "market_data": {},
                "portfolio_context": portfolio_ctx,
                "world_model_memory": {},
            }
            try:
                reasoning = self.reasoner.reason(payload)
                result.append({**ev, "llm_reasoning": reasoning})
            except Exception:
                result.append(ev)
        return result

    def get_latest(self) -> dict[str, Any] | None:
        """Return today's brief if it exists, otherwise the most recent one."""
        with self.store.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM daily_action_briefs
                ORDER BY brief_date DESC
                LIMIT 1
                """
            ).fetchone()
        if row is None:
            return None
        d = self.store.row_to_dict(row)
        d["events_json"] = json.loads(d["events_json"] or "[]")
        d["allocation_json"] = json.loads(d["allocation_json"] or "{}")
        d["alerts_json"] = json.loads(d["alerts_json"] or "[]")
        return d

    def get_history(self, days: int = 7) -> list[dict[str, Any]]:
        """Return brief history (metadata only, no events JSON)."""
        from datetime import timedelta
        cutoff = (datetime.now(timezone.utc).date() - timedelta(days=days)).isoformat()
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT brief_id, brief_date, portfolio_value, portfolio_pnl,
                       action_summary, created_at
                FROM daily_action_briefs
                WHERE brief_date >= ?
                ORDER BY brief_date DESC
                """,
                (cutoff,),
            ).fetchall()
        return [self.store.row_to_dict(r) for r in rows]

    # ── Email integration ──────────────────────────────────────────────────────

    def build_email_events_html(self, brief: dict[str, Any]) -> str:
        """Return an HTML block for the top events, ready to embed in email digest."""
        events = brief.get("top_events", [])
        if not events:
            return "<p style='color:#8b92b8'>No significant events today.</p>"

        rows = ""
        for i, ev in enumerate(events, 1):
            direction = ev.get("direction", "neutral")
            dir_color = "#22c55e" if direction == "bullish" else (
                "#ef4444" if direction == "bearish" else "#8b92b8"
            )
            score = ev.get("impact_score", 0)
            label = ev.get("impact_label", "low")
            affected = ", ".join(ev.get("affected_tickers") or []) or "—"
            url = ev.get("url", "#")
            title = ev.get("title", "")
            title_link = (
                f"<a href='{url}' style='color:#4f8ef7'>{title}</a>"
                if url != "#"
                else title
            )

            # Best action across all ticker impacts
            actions = ev.get("ticker_impacts", [])
            top_action = actions[0] if actions else {}
            action_text = top_action.get("recommended_action", "monitor")
            reason_text = top_action.get("reason", "")
            container_style = (
                f"border-left:3px solid {dir_color}; padding:10px 14px; "
                "margin-bottom:12px; background:#14172a; border-radius:0 8px 8px 0"
            )

            rows += f"""
<div style="{container_style}">
  <p style="margin:0 0 4px; font-size:13px; color:#8b92b8">
    #{i} &nbsp;
    <span style="color:{dir_color}; font-weight:600; text-transform:uppercase">{direction}</span>
    &nbsp;·&nbsp; {ev.get('event_type', 'general_news').replace('_', ' ')}
    &nbsp;·&nbsp; Score: <b>{score}</b> ({label})
    &nbsp;·&nbsp; Affects: <b>{affected}</b>
  </p>
  <p style="margin:0 0 6px; font-weight:600">{title_link}</p>
  <p style="margin:0; color:#a8b0d0; font-size:13px">
    <b>Action:</b> {action_text.upper().replace('_', ' ')} — {reason_text}
  </p>
</div>"""

        return rows

    # ── DB ─────────────────────────────────────────────────────────────────────

    def _save(self, brief: dict[str, Any]) -> None:
        portfolio = brief.get("portfolio") or {}
        top_events = brief.get("top_events", [])
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO daily_action_briefs
                    (brief_id, brief_date, portfolio_value, portfolio_pnl,
                     action_summary, events_json, allocation_json, alerts_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(brief_date) DO UPDATE SET
                    brief_id       = excluded.brief_id,
                    portfolio_value = excluded.portfolio_value,
                    portfolio_pnl  = excluded.portfolio_pnl,
                    action_summary = excluded.action_summary,
                    events_json    = excluded.events_json,
                    allocation_json = excluded.allocation_json,
                    alerts_json    = excluded.alerts_json,
                    created_at     = excluded.created_at
                """,
                (
                    brief["brief_id"],
                    brief["brief_date"],
                    portfolio.get("total_value"),
                    portfolio.get("total_pnl"),
                    brief.get("default_action", "hold"),
                    json.dumps(top_events),
                    json.dumps(brief.get("allocation_plan") or {}),
                    json.dumps(brief.get("suggested_alerts", [])),
                    brief["generated_at"],
                ),
            )
            conn.execute(
                """
                DELETE FROM event_impacts
                WHERE event_id IN (
                    SELECT id FROM market_events WHERE event_date = ?
                )
                """,
                (brief["brief_date"],),
            )
            conn.execute(
                "DELETE FROM market_events WHERE event_date = ?",
                (brief["brief_date"],),
            )
            for event in top_events:
                cursor = conn.execute(
                    """
                    INSERT INTO market_events
                        (event_date, source, source_url, title, summary, event_type,
                         affected_tickers_json, direction, impact_score, confidence,
                         created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        brief["brief_date"],
                        event.get("source", ""),
                        event.get("url", ""),
                        event.get("title", ""),
                        event.get("summary", ""),
                        event.get("event_type", "general_news"),
                        json.dumps(event.get("affected_tickers", [])),
                        event.get("direction", "neutral"),
                        event.get("impact_score", 0),
                        event.get("confidence", "low"),
                        brief["generated_at"],
                    ),
                )
                event_id = cursor.lastrowid
                if event_id is None:
                    continue
                for impact in event.get("ticker_impacts", []):
                    conn.execute(
                        """
                        INSERT INTO event_impacts
                            (event_id, ticker, direction, impact_score,
                             recommended_action, reason)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            event_id,
                            impact.get("ticker", ""),
                            impact.get("direction", "neutral"),
                            impact.get("impact_score", 0),
                            impact.get("recommended_action", "monitor"),
                            impact.get("reason", ""),
                        ),
                    )

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS daily_action_briefs (
                    brief_id        TEXT NOT NULL,
                    brief_date      TEXT PRIMARY KEY,
                    portfolio_value REAL,
                    portfolio_pnl   REAL,
                    action_summary  TEXT NOT NULL DEFAULT 'hold',
                    events_json     TEXT NOT NULL DEFAULT '[]',
                    allocation_json TEXT NOT NULL DEFAULT '{}',
                    alerts_json     TEXT NOT NULL DEFAULT '[]',
                    created_at      TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS market_events (
                    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_date            TEXT NOT NULL,
                    source                TEXT NOT NULL DEFAULT '',
                    source_url            TEXT NOT NULL DEFAULT '',
                    title                 TEXT NOT NULL,
                    summary               TEXT NOT NULL DEFAULT '',
                    event_type            TEXT NOT NULL DEFAULT 'general_news',
                    affected_tickers_json TEXT NOT NULL DEFAULT '[]',
                    direction             TEXT NOT NULL DEFAULT 'neutral',
                    impact_score          INTEGER NOT NULL DEFAULT 0,
                    confidence            TEXT NOT NULL DEFAULT 'low',
                    created_at            TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS event_impacts (
                    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id           INTEGER NOT NULL,
                    ticker             TEXT NOT NULL,
                    direction          TEXT NOT NULL DEFAULT 'neutral',
                    impact_score       INTEGER NOT NULL DEFAULT 0,
                    recommended_action TEXT NOT NULL DEFAULT 'monitor',
                    reason             TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY(event_id) REFERENCES market_events(id)
                )
                """
            )


# ── Helpers ────────────────────────────────────────────────────────────────────

def _derive_default_action(
    top_events: list[dict[str, Any]],
    portfolio_summary: dict[str, Any] | None,
) -> str:
    """Derive an overall action from the top events.

    Returns: 'hold' | 'caution' | 'deploy_cash' | 'reduce_risk'
    """
    if not top_events:
        return "hold"

    # Count bearish urgent/important events
    high_bearish = sum(
        1 for ev in top_events
        if ev.get("direction") == "bearish" and ev.get("impact_score", 0) >= 61
    )
    # Macro caution events
    macro_caution = any(
        ev.get("event_type") in ("macro_rates", "macro_inflation", "macro_jobs")
        and ev.get("impact_score", 0) >= 50
        for ev in top_events
    )
    # Earnings window
    in_earnings = any(
        ev.get("event_type") == "earnings" and ev.get("collection_source") == "earnings_calendar"
        for ev in top_events
    )

    if high_bearish >= 2:
        return "reduce_risk"
    if high_bearish >= 1 or in_earnings or macro_caution:
        return "caution"

    # Bullish conditions
    high_bullish = sum(
        1 for ev in top_events
        if ev.get("direction") == "bullish" and ev.get("impact_score", 0) >= 61
    )
    if high_bullish >= 2 and portfolio_summary:
        return "deploy_cash"

    return "hold"


def _build_portfolio_context(
    portfolio_summary: dict[str, Any] | None,
) -> dict[str, Any]:
    if not portfolio_summary:
        return {}
    total = float(portfolio_summary.get("total_value") or 0)
    positions = portfolio_summary.get("positions", [])
    # Compute concentration: which ticker is the biggest weight
    biggest = max(positions, key=lambda p: float(p.get("current_value") or 0), default=None)
    biggest_weight = (
        round(float(biggest["current_value"]) / total * 100, 1)
        if biggest and total
        else None
    )
    return {
        "total_value": portfolio_summary.get("total_value"),
        "total_pnl": portfolio_summary.get("total_pnl"),
        "total_pnl_pct": portfolio_summary.get("total_pnl_pct"),
        "biggest_holding": biggest["ticker"] if biggest else None,
        "biggest_holding_weight_pct": biggest_weight,
        "top_performer": portfolio_summary.get("top_performer"),
        "worst_performer": portfolio_summary.get("worst_performer"),
    }


def _extract_suggested_alerts(
    top_events: list[dict[str, Any]],
    portfolio_summary: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Derive a list of suggested price alerts from event ticker_impacts."""
    alerts: list[dict[str, Any]] = []
    seen: set[str] = set()
    positions = {
        p["ticker"]: p
        for p in (portfolio_summary or {}).get("positions", [])
    }
    for ev in top_events:
        for impact in ev.get("ticker_impacts", []):
            if impact.get("recommended_action") not in ("set_alert", "trim"):
                continue
            ticker = impact["ticker"]
            if ticker in seen:
                continue
            seen.add(ticker)
            pos = positions.get(ticker, {})
            current_price = pos.get("current_price")
            suggestion: dict[str, Any] = {
                "ticker": ticker,
                "reason": impact["reason"],
                "event_type": ev.get("event_type"),
                "direction": impact["direction"],
            }
            # Suggest a stop-loss price if we have a current price
            if current_price:
                suggestion["suggested_alert_price"] = round(float(current_price) * 0.95, 2)
                suggestion["condition"] = "below"
            alerts.append(suggestion)
    return alerts


def _count_types(events: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for ev in events:
        t = ev.get("event_type", "general_news")
        counts[t] = counts.get(t, 0) + 1
    return dict(sorted(counts.items(), key=lambda x: x[1], reverse=True))
