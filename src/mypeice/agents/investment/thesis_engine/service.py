from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from typing import Any

from mypeice.agents.investment.sec_fundamentals_adapter import (
    SecFundamentalsAdapter,
    SecFundamentalsResult,
)
from mypeice.agents.investment.thesis_engine.fuser import fuse_thesis
from mypeice.agents.investment.thesis_engine.models import (
    CandidateSourceRef,
    DataQuality,
    EventLayer,
    EventRef,
    ExpectationLayer,
    FundamentalsLayer,
    RegimeLayer,
    SourceRef,
    ThesisSnapshot,
)
from mypeice.agents.investment.thesis_engine.scorers import score_snapshot_layers
from mypeice.agents.investment.thesis_engine.store import ThesisStore


class ThesisEngine:
    """Build deterministic thesis snapshots from candidate evidence and memory."""

    def __init__(
        self,
        *,
        world_model_context_provider: Any | None = None,
        fundamentals_adapter: SecFundamentalsAdapter | None = None,
        store: ThesisStore | None = None,
    ) -> None:
        self.world_model_context_provider = world_model_context_provider
        self.fundamentals_adapter = fundamentals_adapter
        self.store = store or ThesisStore()

    def build(
        self,
        ticker: str,
        *,
        as_of: str | None = None,
        candidate_row: dict[str, Any] | None = None,
        persist: bool = True,
    ) -> ThesisSnapshot:
        symbol = ticker.upper().strip()
        if not symbol:
            raise ValueError("ticker is required")
        as_of_date = _parse_date(as_of)
        candidate_row = candidate_row or {}
        evidence = _json_dict(candidate_row.get("evidence_json")) or candidate_row.get("evidence") or {}
        score_row = _json_dict(candidate_row.get("score_json")) or candidate_row.get("scores") or {}

        wm_context = self._world_context(symbol, as_of_date.isoformat())
        fundamentals_result = self._fundamentals(symbol, as_of_date.isoformat())
        fundamentals = fundamentals_result.fundamentals
        expectation = ExpectationLayer(surprise_confidence=0.0)
        events = _event_layer(wm_context)
        regime = _regime_layer(evidence, score_row)
        data_quality = _data_quality(evidence, score_row, events, fundamentals_result)
        scores = score_snapshot_layers(
            fundamentals,
            expectation,
            events,
            regime,
            evidence={**evidence, **score_row},
        )
        portfolio_role = _portfolio_role(evidence)
        thesis = fuse_thesis(
            symbol,
            scores,
            data_quality,
            regime,
            has_persisted_events=bool(events.persisted_event_ids),
            portfolio_role=portfolio_role,
        )
        snapshot = ThesisSnapshot(
            thesis_id=_thesis_id(symbol, as_of_date.isoformat(), candidate_row),
            ticker=symbol,
            as_of=as_of_date,
            horizon=_horizon(evidence),
            portfolio_role=portfolio_role,
            candidate_source=_candidate_sources(evidence),
            data_quality=data_quality,
            fundamentals=fundamentals,
            expectation=expectation,
            events=events,
            regime=regime,
            scores=scores,
            thesis=thesis,
            source_refs=[*_source_refs(events), *fundamentals_result.source_refs],
            raw_inputs={
                "candidate_row": _compact_candidate_row(candidate_row),
                "opportunity_evidence": evidence,
                "opportunity_score": score_row,
                "sec_fundamentals": fundamentals_result.raw,
            },
        )
        if persist:
            self.store.save(snapshot)
        return snapshot

    def build_batch(
        self,
        tickers: list[str],
        *,
        as_of: str | None = None,
        candidate_rows: list[dict[str, Any]] | None = None,
        persist: bool = True,
    ) -> list[ThesisSnapshot]:
        rows_by_ticker = {str(row.get("ticker") or "").upper(): row for row in candidate_rows or []}
        return [
            self.build(
                ticker,
                as_of=as_of,
                candidate_row=rows_by_ticker.get(ticker.upper(), {}),
                persist=persist,
            )
            for ticker in list(dict.fromkeys(t.upper().strip() for t in tickers if t.strip()))
        ]

    def _world_context(self, ticker: str, as_of: str) -> dict[str, Any]:
        if self.world_model_context_provider is None:
            return {}
        try:
            return self.world_model_context_provider.ticker_context(ticker, as_of=as_of, days_back=7)
        except Exception:
            return {}

    def _fundamentals(self, ticker: str, as_of: str):
        if self.fundamentals_adapter is None:
            return _empty_fundamentals_result(ticker)
        try:
            return self.fundamentals_adapter.fetch(ticker, as_of=as_of)
        except Exception:
            return _empty_fundamentals_result(ticker)


def _event_layer(wm_context: dict[str, Any]) -> EventLayer:
    events = []
    for row in (wm_context.get("recent_events") or [])[:5]:
        event_id = str(row.get("id") or "").strip()
        if not event_id:
            continue
        events.append(
            EventRef(
                event_id=event_id,
                event_type=str(row.get("event_type") or row.get("event_subtype") or "unknown"),
                theme=str(row.get("market_channel") or row.get("event_subtype") or "unknown"),
                confidence=_confidence(row.get("confidence")),
                relevance=1.0,
                affected_tickers=[str(t).upper() for t in row.get("affected_tickers") or []],
                direction=str(row.get("direction") or "unknown"),
                decay_days=_decay_days(row.get("time_horizon")),
                source_title=row.get("source_title"),
            )
        )
    return EventLayer(
        top_events=events,
        persisted_event_ids=[event.event_id for event in events],
        memory_signal=wm_context.get("memory_signal") or {},
    )


def _empty_fundamentals_result(ticker: str) -> SecFundamentalsResult:
    return SecFundamentalsResult(
        ticker=ticker,
        cik=None,
        fundamentals=FundamentalsLayer(),
        missing_fields=[
            "fundamentals.revenue_growth_ttm",
            "fundamentals.eps_growth_ttm",
            "fundamentals.fcf_growth_ttm",
            "fundamentals.gross_margin",
            "fundamentals.fcf_margin",
            "fundamentals.pe",
            "fundamentals.peg",
            "fundamentals.debt_ratio",
        ],
        source_confidence=0.0,
        freshness_score=0.0,
        raw={"status": "not_configured"},
    )


def _regime_layer(evidence: dict[str, Any], score_row: dict[str, Any]) -> RegimeLayer:
    regime = str(evidence.get("market_regime") or "Neutral")
    sector_flow_score = _to_float(evidence.get("sector_flow_score") or score_row.get("sector_flow_score"))
    strength = 0.5
    if sector_flow_score is not None:
        strength = max(0.0, min(1.0, sector_flow_score / 100.0))
    elif "risk on" in regime.lower():
        strength = 0.72
    elif "risk off" in regime.lower():
        strength = 0.72
    return RegimeLayer(
        regime=regime,
        regime_strength=round(strength, 3),
        session_state=str(evidence.get("session_state") or "unknown"),
    )


def _data_quality(
    evidence: dict[str, Any],
    score_row: dict[str, Any],
    events: EventLayer,
    fundamentals_result: Any,
) -> DataQuality:
    missing = list(getattr(fundamentals_result, "missing_fields", []) or [])
    missing.extend([
        "expectation.expected_eps",
        "expectation.actual_eps",
    ])
    source_confidences = [
        _to_float(src.get("confidence"))
        for src in evidence.get("sources") or []
        if isinstance(src, dict)
    ]
    source_confidences = [x for x in source_confidences if x is not None]
    source_confidence = sum(source_confidences) / len(source_confidences) if source_confidences else 0.50
    if events.persisted_event_ids:
        source_confidence = max(source_confidence, 0.62)
    if getattr(fundamentals_result, "source_confidence", 0.0):
        source_confidence = max(source_confidence, float(fundamentals_result.source_confidence))
    if score_row:
        source_confidence = max(source_confidence, 0.58)
    freshness = 0.62 if evidence or score_row else 0.45
    if events.persisted_event_ids:
        freshness = max(freshness, 0.70)
    if getattr(fundamentals_result, "freshness_score", 0.0):
        freshness = max(freshness, float(fundamentals_result.freshness_score))
    return DataQuality(
        freshness_score=round(freshness, 3),
        missing_fields=list(dict.fromkeys(missing)),
        stale_fields=list(getattr(fundamentals_result, "stale_fields", []) or []),
        source_confidence=round(max(0.0, min(1.0, source_confidence)), 3),
    )


def _candidate_sources(evidence: dict[str, Any]) -> list[CandidateSourceRef]:
    result: list[CandidateSourceRef] = []
    for src in evidence.get("sources") or []:
        if not isinstance(src, dict):
            continue
        result.append(
            CandidateSourceRef(
                source_type=str(src.get("source") or src.get("source_type") or "unknown"),
                source_id=src.get("source_id"),
                reason=str(src.get("reason") or ""),
                confidence=_confidence(src.get("confidence")),
            )
        )
    return result


def _source_refs(events: EventLayer) -> list[SourceRef]:
    return [
        SourceRef(
            source_type="world_model.interpreted_event",
            source_id=event.event_id,
            confidence=event.confidence,
        )
        for event in events.top_events
    ]


def _portfolio_role(evidence: dict[str, Any]) -> str:
    role = str(evidence.get("portfolio_role") or "").lower()
    horizon = str(evidence.get("holding_horizon") or "").lower()
    if "core" in role or horizon == "months":
        return "core_book"
    if role in {"watchlist", "watch_only"}:
        return "watch_only"
    return "active_profit"


def _horizon(evidence: dict[str, Any]) -> str:
    horizon = str(evidence.get("holding_horizon") or "").lower()
    if horizon == "months":
        return "core"
    if horizon in {"month", "1m"}:
        return "1m"
    return "1w"


def _thesis_id(ticker: str, as_of: str, candidate_row: dict[str, Any]) -> str:
    basis = "|".join([as_of, ticker, str(candidate_row.get("id") or candidate_row.get("opportunity_id") or "")])
    digest = hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]
    return f"thesis-{as_of}-{ticker}-{digest}"


def _compact_candidate_row(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if key not in {"evidence_json", "score_json", "rules_json"}}


def _parse_date(value: str | None) -> date:
    if value:
        return date.fromisoformat(str(value)[:10])
    return datetime.now(timezone.utc).date()


def _json_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        decoded = json.loads(value)
        return decoded if isinstance(decoded, dict) else {}
    except Exception:
        return {}


def _confidence(value: Any) -> float:
    if isinstance(value, str):
        key = value.lower()
        if key in {"very_high", "very high"}:
            return 0.9
        if key == "high":
            return 0.78
        if key == "medium":
            return 0.58
        if key == "low":
            return 0.35
    numeric = _to_float(value)
    if numeric is None:
        return 0.5
    if numeric > 1.0:
        numeric = numeric / 100.0
    return max(0.0, min(1.0, numeric))


def _decay_days(value: Any) -> int:
    text = str(value or "").lower()
    if "1-2" in text or "1d" in text or "2d" in text:
        return 5
    if "week" in text or "1w" in text:
        return 14
    if "month" in text or "1m" in text:
        return 45
    return 30


def _to_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None
