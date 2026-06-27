from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.ai_synthesis import _call as call_llm
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.style_rotation import style_for_ticker

ClassificationLLM = Callable[[list[str]], list[dict[str, Any]]]

_DEFAULT_CACHE_DAYS = 90
_REVIEW_CONFIDENCE_THRESHOLD = 0.65


@dataclass(frozen=True)
class SecurityClassification:
    ticker: str
    primary_sector: str
    industry: str
    theme_tags: list[str]
    confidence: float
    source: str
    reason: str
    classification_review_needed: bool = False
    updated_at: str | None = None


class SecurityClassificationService:
    """Classify securities with deterministic rules, persisted cache, and LLM fallback."""

    def __init__(
        self,
        store: InvestmentStore | None = None,
        *,
        llm_enabled: bool | None = None,
        llm_classifier: ClassificationLLM | None = None,
        cache_days: int = _DEFAULT_CACHE_DAYS,
    ) -> None:
        self._store = store or InvestmentStore()
        self._llm_enabled = (
            _env_flag("MYPEICE_CLASSIFICATION_LLM_ENABLED")
            if llm_enabled is None
            else llm_enabled
        )
        self._llm_classifier = llm_classifier or _llm_classify
        self._cache_days = cache_days
        self._ensure_schema()

    def classify_many(
        self,
        tickers: list[str],
        *,
        refresh_unknown: bool = False,
    ) -> dict[str, SecurityClassification]:
        symbols = list(dict.fromkeys(_normalize_ticker(t) for t in tickers if _normalize_ticker(t)))
        result: dict[str, SecurityClassification] = {}
        unresolved: list[str] = []
        now = _utc_now()

        for ticker in symbols:
            cached = None if refresh_unknown else self.get(ticker)
            rule_hit = self._rule_classification(ticker)
            if rule_hit is not None and _needs_rule_repair(cached):
                self.save(rule_hit)
                result[ticker] = rule_hit
                continue

            if (
                cached
                and _is_fresh(cached.updated_at, self._cache_days, now)
                and not _should_refresh_with_llm(cached, self._llm_enabled)
            ):
                result[ticker] = cached
                continue

            if cached is not None:
                result[ticker] = cached
            unresolved.append(ticker)

        if unresolved and self._llm_enabled:
            for item in self._llm_classifier(unresolved):
                classification = _classification_from_payload(item)
                if classification is None:
                    continue
                self.save(classification)
                result[classification.ticker] = classification

        for ticker in unresolved:
            if ticker not in result:
                fallback = SecurityClassification(
                    ticker=ticker,
                    primary_sector="Unclassified",
                    industry="Unknown",
                    theme_tags=[],
                    confidence=0.0,
                    source="fallback",
                    reason="No deterministic rule, cached record, or LLM classification available.",
                    classification_review_needed=True,
                    updated_at=now.isoformat(),
                )
                self.save(fallback)
                result[ticker] = fallback

        return result

    def classify(self, ticker: str, *, refresh_unknown: bool = False) -> SecurityClassification:
        symbol = _normalize_ticker(ticker)
        rows = self.classify_many([symbol], refresh_unknown=refresh_unknown)
        return rows[symbol]

    def get(self, ticker: str) -> SecurityClassification | None:
        symbol = _normalize_ticker(ticker)
        with self._store.connect() as conn:
            row = conn.execute(
                "SELECT * FROM security_classifications WHERE ticker=?",
                (symbol,),
            ).fetchone()
        if row is None:
            return None
        return SecurityClassification(
            ticker=row["ticker"],
            primary_sector=row["primary_sector"],
            industry=row["industry"],
            theme_tags=json.loads(row["theme_tags_json"] or "[]"),
            confidence=float(row["confidence"] or 0.0),
            source=row["source"],
            reason=row["reason"],
            classification_review_needed=bool(row["classification_review_needed"]),
            updated_at=row["updated_at"],
        )

    def save(self, classification: SecurityClassification) -> None:
        payload = asdict(classification)
        updated_at = payload.get("updated_at") or _utc_now().isoformat()
        with self._store.connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO security_classifications
                (ticker, primary_sector, industry, theme_tags_json, confidence, source,
                 reason, classification_review_needed, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?)
                """,
                (
                    payload["ticker"],
                    payload["primary_sector"],
                    payload["industry"],
                    json.dumps(payload["theme_tags"]),
                    float(payload["confidence"]),
                    payload["source"],
                    payload["reason"],
                    1 if payload["classification_review_needed"] else 0,
                    updated_at,
                ),
            )

    def _rule_classification(self, ticker: str) -> SecurityClassification | None:
        sector = style_for_ticker(ticker)
        if sector is None:
            return None
        return SecurityClassification(
            ticker=ticker,
            primary_sector=sector,
            industry=_industry_for_sector(sector),
            theme_tags=_theme_tags_for_sector(sector),
            confidence=0.95,
            source="rule",
            reason=f"Matched deterministic sector map: {sector}.",
            classification_review_needed=False,
            updated_at=_utc_now().isoformat(),
        )

    def _ensure_schema(self) -> None:
        with self._store.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS security_classifications (
                    ticker TEXT PRIMARY KEY,
                    primary_sector TEXT NOT NULL,
                    industry TEXT NOT NULL,
                    theme_tags_json TEXT NOT NULL DEFAULT '[]',
                    confidence REAL NOT NULL,
                    source TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    classification_review_needed INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS ix_security_classifications_sector "
                "ON security_classifications(primary_sector)"
            )


def _llm_classify(tickers: list[str]) -> list[dict[str, Any]]:
    if not tickers:
        return []
    system = (
        "Classify public equity tickers for a trading engine. Return JSON only. "
        "Do not make portfolio recommendations. Use broad primary_sector labels such as "
        "AI Growth, Semis, Software, Hardware, Defense, Consumer, Healthcare, Financial, "
        "Energy, Industrials, Materials, Utilities, Real Estate, Small Cap, or Unclassified."
    )
    user = (
        "Classify these tickers. Return an object with key classifications, an array of "
        "objects. Each object must include ticker, primary_sector, industry, theme_tags, "
        "confidence from 0 to 1, and reason.\n"
        f"Tickers: {json.dumps(tickers)}"
    )
    raw = call_llm(system, user, max_tokens=900)
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except Exception:
        return []
    if isinstance(parsed, list):
        return parsed
    if isinstance(parsed, dict):
        rows = parsed.get("classifications") or parsed.get("results") or parsed.get("data")
        return rows if isinstance(rows, list) else []
    return []


def _classification_from_payload(payload: dict[str, Any]) -> SecurityClassification | None:
    ticker = _normalize_ticker(payload.get("ticker"))
    sector = str(payload.get("primary_sector") or payload.get("sector") or "").strip()
    if not ticker or not sector:
        return None
    confidence = _clamp_confidence(payload.get("confidence"))
    tags = payload.get("theme_tags") or payload.get("themes") or []
    if not isinstance(tags, list):
        tags = []
    return SecurityClassification(
        ticker=ticker,
        primary_sector=sector,
        industry=str(payload.get("industry") or _industry_for_sector(sector)),
        theme_tags=[str(tag) for tag in tags[:8]],
        confidence=confidence,
        source=str(payload.get("source") or "llm"),
        reason=str(payload.get("reason") or "LLM fallback classification."),
        classification_review_needed=confidence < _REVIEW_CONFIDENCE_THRESHOLD,
        updated_at=_utc_now().isoformat(),
    )


def _needs_rule_repair(classification: SecurityClassification | None) -> bool:
    if classification is None:
        return True
    sector = str(classification.primary_sector or "").strip().lower()
    if not sector or sector in {"unclassified", "unknown"}:
        return True
    if classification.source == "fallback":
        return True
    # LLM results with low confidence should be re-queued for LLM refresh, not
    # silently overwritten by a deterministic rule — leave them intact here.
    return False


def _normalize_ticker(ticker: object) -> str:
    return str(ticker or "").strip().upper()


def _is_fresh(updated_at: str | None, cache_days: int, now: datetime) -> bool:
    if not updated_at:
        return False
    try:
        ts = datetime.fromisoformat(updated_at)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
    except Exception:
        return False
    return now - ts <= timedelta(days=cache_days)


def _should_refresh_with_llm(classification: SecurityClassification, llm_enabled: bool) -> bool:
    if not llm_enabled:
        return False
    return classification.source == "fallback" or classification.classification_review_needed


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _env_flag(name: str) -> bool:
    value = os.getenv(name, "").strip().lower()
    return value in {"1", "true", "yes", "on"}


def _clamp_confidence(value: object) -> float:
    try:
        score = float(value)
    except Exception:
        score = 0.0
    return max(0.0, min(1.0, score))


def _industry_for_sector(sector: str) -> str:
    return {
        "AI Growth": "AI Infrastructure",
        "Semis": "Semiconductors",
        "Software": "Software",
        "AdTech": "Advertising",
        "Fintech": "Financial Technology",
        "Utilities": "Utilities",
        "Hardware": "Technology Hardware",
        "Defense": "Aerospace & Defense",
        "Consumer": "Consumer",
        "Healthcare": "Healthcare",
        "Financial": "Financial Services",
        "Small Cap": "Small Cap Growth",
    }.get(sector, sector or "Unknown")


def _theme_tags_for_sector(sector: str) -> list[str]:
    return {
        "AI Growth": ["ai", "infrastructure", "growth"],
        "Semis": ["semiconductors", "chips"],
        "Software": ["software"],
        "Hardware": ["hardware", "technology"],
        "Defense": ["defense", "aerospace", "government_contracting"],
        "Consumer": ["consumer"],
        "Healthcare": ["healthcare"],
        "Financial": ["financials"],
        "Small Cap": ["small_cap"],
    }.get(sector, [])
