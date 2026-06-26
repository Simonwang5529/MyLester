from __future__ import annotations

from datetime import datetime, timedelta, timezone

from mypeice.agents.investment.security_classification import (
    SecurityClassification,
    SecurityClassificationService,
)
from mypeice.agents.investment.storage import InvestmentStore


def test_rule_classification_is_persisted(tmp_path) -> None:
    svc = SecurityClassificationService(
        InvestmentStore(db_path=tmp_path / "classification.sqlite3"),
        llm_enabled=False,
    )

    result = svc.classify("RTX")

    assert result.primary_sector == "Defense"
    assert result.industry == "Aerospace & Defense"
    assert result.source == "rule"
    assert result.classification_review_needed is False
    assert svc.get("RTX") == result


def test_unknown_ticker_uses_llm_fallback_and_caches_result(tmp_path) -> None:
    calls: list[list[str]] = []

    def classify(tickers: list[str]) -> list[dict]:
        calls.append(tickers)
        return [{
            "ticker": "NEWT",
            "primary_sector": "Industrials",
            "industry": "Industrial Technology",
            "theme_tags": ["industrial_ai"],
            "confidence": 0.82,
            "reason": "Test classifier output.",
        }]

    svc = SecurityClassificationService(
        InvestmentStore(db_path=tmp_path / "classification.sqlite3"),
        llm_enabled=True,
        llm_classifier=classify,
    )

    first = svc.classify("NEWT")
    second = svc.classify("NEWT")

    assert first.primary_sector == "Industrials"
    assert first.source == "llm"
    assert first.classification_review_needed is False
    assert second.primary_sector == "Industrials"
    assert calls == [["NEWT"]]


def test_low_confidence_llm_classification_requires_review(tmp_path) -> None:
    def classify(_tickers: list[str]) -> list[dict]:
        return [{
            "ticker": "ODD",
            "primary_sector": "Unclassified",
            "industry": "Unknown",
            "theme_tags": [],
            "confidence": 0.4,
            "reason": "Insufficient public context.",
        }]

    svc = SecurityClassificationService(
        InvestmentStore(db_path=tmp_path / "classification.sqlite3"),
        llm_enabled=True,
        llm_classifier=classify,
    )

    result = svc.classify("ODD")

    assert result.classification_review_needed is True
    assert result.confidence == 0.4


def test_known_unknowns_are_no_longer_unclassified(tmp_path) -> None:
    svc = SecurityClassificationService(
        InvestmentStore(db_path=tmp_path / "classification.sqlite3"),
        llm_enabled=False,
    )

    gt = svc.classify("GTLB")
    ne = svc.classify("NEE")
    app = svc.classify("APP")
    nu = svc.classify("NU")
    ceg = svc.classify("CEG")
    qqq = svc.classify("QQQ")

    assert gt.source == "rule"
    assert gt.primary_sector == "Software"
    assert ne.source == "rule"
    assert ne.primary_sector == "Utilities"
    assert app.source == "rule"
    assert app.primary_sector == "AdTech"
    assert nu.source == "rule"
    assert nu.primary_sector == "Fintech"
    assert ceg.source == "rule"
    assert ceg.primary_sector == "Utilities"
    assert qqq.source == "rule"
    assert qqq.primary_sector == "AI Growth"


def test_stale_fallback_cache_is_repaired_by_rule(tmp_path) -> None:
    store = InvestmentStore(db_path=tmp_path / "classification.sqlite3")
    svc = SecurityClassificationService(store, llm_enabled=False)
    svc.save(
        SecurityClassification(
            ticker="GTLB",
            primary_sector="Unclassified",
            industry="Unknown",
            theme_tags=[],
            confidence=0.0,
            source="fallback",
            reason="stale cache snapshot",
            classification_review_needed=True,
            updated_at=(datetime.now(timezone.utc) - timedelta(days=400)).isoformat(),
        )
    )

    fixed = svc.classify("GTLB")

    assert fixed.source == "rule"
    assert fixed.primary_sector == "Software"


def test_llm_enabled_refreshes_prior_fallback_cache(tmp_path) -> None:
    store = InvestmentStore(db_path=tmp_path / "classification.sqlite3")
    disabled = SecurityClassificationService(store, llm_enabled=False)
    fallback = disabled.classify("NEWT")
    assert fallback.source == "fallback"

    def classify(_tickers: list[str]) -> list[dict]:
        return [{
            "ticker": "NEWT",
            "primary_sector": "Industrials",
            "industry": "Industrial Technology",
            "theme_tags": ["industrial_ai"],
            "confidence": 0.9,
            "reason": "Refreshed by LLM.",
        }]

    enabled = SecurityClassificationService(
        store,
        llm_enabled=True,
        llm_classifier=classify,
    )

    refreshed = enabled.classify("NEWT")

    assert refreshed.source == "llm"
    assert refreshed.primary_sector == "Industrials"
