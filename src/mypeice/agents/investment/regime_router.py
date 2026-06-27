from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.storage import InvestmentStore

PIPELINE_GROWTH = "growth_pipeline"
PIPELINE_BALANCED = "balanced_pipeline"
PIPELINE_DEFENSE = "defense_pipeline"


def normalize_router_regime(value: Any) -> str:
    text = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    if text in {"riskoff", "risk_off", "defensive", "cautious"}:
        return "RiskOff"
    if text in {"riskon", "risk_on", "aggressive"}:
        return "RiskOn"
    if "pullback" in text or "capital_preservation" in text:
        return "RiskOff"
    if text in {"neutral", "unknown", ""}:
        return "Neutral"
    return "Neutral"


def pipeline_for_regime(regime: Any) -> str:
    normalized = normalize_router_regime(regime)
    if normalized == "RiskOn":
        return PIPELINE_GROWTH
    if normalized == "RiskOff":
        return PIPELINE_DEFENSE
    return PIPELINE_BALANCED


class RegimeRouterService:
    def __init__(self, *, store: InvestmentStore | None = None) -> None:
        self.store = store or InvestmentStore()
        self._ensure_schema()

    def route_opportunity(
        self,
        opportunity: dict[str, Any],
        *,
        market_regime: Any,
    ) -> dict[str, Any]:
        normalized_regime = normalize_router_regime(market_regime)
        active_score = _to_float(opportunity.get("active_ranking_score"), 0.0)
        factor_values = (
            opportunity.get("active_factor_values")
            if isinstance(opportunity.get("active_factor_values"), dict)
            else {}
        )
        capital_flow = (
            opportunity.get("capital_flow")
            if isinstance(opportunity.get("capital_flow"), dict)
            else {}
        )
        replay_probe = (
            opportunity.get("experience_replay_probe")
            if isinstance(opportunity.get("experience_replay_probe"), dict)
            else {}
        )
        replay_decision = (
            replay_probe.get("decision")
            if isinstance(replay_probe.get("decision"), dict)
            else {}
        )

        predictive = _to_float(factor_values.get("predictive_signal_score"), 50.0)
        confirmation = _to_float(factor_values.get("confirmation_score"), 50.0)
        flow_score = _to_float(
            factor_values.get("capital_flow_score"),
            _to_float(capital_flow.get("score"), 50.0),
        )
        upside = _to_float(opportunity.get("upside_quality"), 50.0)
        catalyst = _to_float(opportunity.get("catalyst_quality"), 50.0)
        extension = _to_float(factor_values.get("extension_score"), 50.0)
        pattern_delta = _to_float(replay_decision.get("score_delta"), 0.0)
        pattern_confidence = _to_float(replay_decision.get("confidence"), 0.0)
        pattern_score = _clamp(50.0 + pattern_delta * 12.0, 0.0, 100.0)
        pattern_bonus = ((pattern_score - 50.0) * pattern_confidence) / 10.0
        cash_preservation = 80.0 if str(opportunity.get("decision") or "") in {
            "wait",
            "validate_first",
            "watch_cash",
            "observe_only",
        } else 45.0

        growth_score = _clamp(
            active_score * 0.45
            + predictive * 0.20
            + upside * 0.12
            + catalyst * 0.11
            + flow_score * 0.10
            + pattern_bonus
        )
        balanced_score = _clamp(
            active_score * 0.52
            + flow_score * 0.18
            + confirmation * 0.12
            + catalyst * 0.08
            + pattern_score * 0.10
        )
        defense_score = _clamp(
            active_score * 0.26
            + flow_score * 0.22
            + confirmation * 0.18
            + (100.0 - extension) * 0.16
            + pattern_score * 0.10
            + cash_preservation * 0.08
        )

        pipeline_scores = {
            PIPELINE_GROWTH: round(growth_score, 2),
            PIPELINE_BALANCED: round(balanced_score, 2),
            PIPELINE_DEFENSE: round(defense_score, 2),
        }
        active_pipeline = pipeline_for_regime(normalized_regime)
        router_score = float(pipeline_scores[active_pipeline])
        return {
            "market_regime": normalized_regime,
            "active_pipeline": active_pipeline,
            "pipeline_scores": pipeline_scores,
            "router_score": round(router_score, 2),
            "ranking_delta_vs_base": round(router_score - active_score, 2),
            "pattern_score": round(pattern_score, 2),
            "pattern_confidence": round(pattern_confidence, 3),
            "shadow_only": True,
        }

    def route_plan(
        self,
        *,
        as_of: str,
        generated_at: str,
        market_regime: Any,
        opportunities: list[dict[str, Any]],
        source: str = "weekly_plan",
        persist: bool = True,
    ) -> dict[str, Any]:
        normalized_regime = normalize_router_regime(market_regime)
        active_pipeline = pipeline_for_regime(normalized_regime)
        enriched: list[dict[str, Any]] = []
        pipeline_views: dict[str, list[dict[str, Any]]] = {
            PIPELINE_GROWTH: [],
            PIPELINE_BALANCED: [],
            PIPELINE_DEFENSE: [],
        }
        for opportunity in opportunities:
            routed = self.route_opportunity(opportunity, market_regime=normalized_regime)
            ticker = str(opportunity.get("ticker") or "").upper()
            payload = {
                "ticker": ticker,
                "decision": opportunity.get("decision"),
                "active_capital_status": opportunity.get("active_capital_status"),
                "base_score": round(_to_float(opportunity.get("active_ranking_score"), 0.0), 2),
                **routed,
            }
            enriched.append(payload)
            for pipeline_name, score in routed["pipeline_scores"].items():
                pipeline_views[pipeline_name].append(
                    {
                        "ticker": ticker,
                        "score": score,
                        "decision": opportunity.get("decision"),
                        "active_capital_status": opportunity.get("active_capital_status"),
                    }
                )

        for rows in pipeline_views.values():
            rows.sort(key=lambda row: (float(row.get("score") or 0.0), str(row.get("ticker") or "")), reverse=True)

        active_top = pipeline_views[active_pipeline][0] if pipeline_views[active_pipeline] else None
        deployment_bias = (
            "preserve_cash"
            if normalized_regime == "RiskOff"
            else "press_advantage" if normalized_regime == "RiskOn" else "balanced_selectivity"
        )
        result = {
            "agent": "regime_router",
            "as_of": as_of,
            "generated_at": generated_at,
            "source": source,
            "market_regime": normalized_regime,
            "active_pipeline": active_pipeline,
            "deployment_bias": deployment_bias,
            "shadow_only": True,
            "top_pick": active_top,
            "pipelines": {
                name: {
                    "top_candidates": rows[:5],
                    "candidate_count": len(rows),
                }
                for name, rows in pipeline_views.items()
            },
            "rows": enriched,
        }
        if persist:
            self._save_audit(result)
        return result

    def latest(self, *, limit: int = 20) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM regime_router_audit
                ORDER BY as_of DESC, generated_at DESC, created_at DESC
                LIMIT ?
                """,
                (max(1, min(int(limit), 200)),),
            ).fetchall()
        return [self._decode(self.store.row_to_dict(row)) for row in rows]

    def _save_audit(self, payload: dict[str, Any]) -> None:
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO regime_router_audit (
                    id, as_of, generated_at, source, market_regime, active_pipeline,
                    deployment_bias, top_pick_ticker, top_pick_score, payload_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    payload.get("as_of"),
                    payload.get("generated_at"),
                    payload.get("source"),
                    payload.get("market_regime"),
                    payload.get("active_pipeline"),
                    payload.get("deployment_bias"),
                    ((payload.get("top_pick") or {}).get("ticker")),
                    ((payload.get("top_pick") or {}).get("score")),
                    json.dumps(payload, ensure_ascii=True, sort_keys=True),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    def _decode(self, row: dict[str, Any]) -> dict[str, Any]:
        payload = row.get("payload_json")
        if isinstance(payload, str):
            try:
                decoded = json.loads(payload)
            except json.JSONDecodeError:
                decoded = {}
        else:
            decoded = {}
        row["payload"] = decoded if isinstance(decoded, dict) else {}
        row.pop("payload_json", None)
        return row

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS regime_router_audit (
                    id TEXT PRIMARY KEY,
                    as_of TEXT NOT NULL,
                    generated_at TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'weekly_plan',
                    market_regime TEXT NOT NULL,
                    active_pipeline TEXT NOT NULL,
                    deployment_bias TEXT NOT NULL,
                    top_pick_ticker TEXT,
                    top_pick_score REAL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_regime_router_audit_as_of
                ON regime_router_audit(as_of, generated_at, created_at)
                """
            )


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))
