from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict, is_dataclass
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

from v3.agents.investment.research import ResearchService, _safe_float
from v3.agents.investment.sec_fundamentals_adapter import (
    SecFundamentalsAdapter,
    _parse_sec_ticker_cik_map,
    _result_from_companyfacts,
)

CONTRACT = "research_evidence_contract_v0"
SNAPSHOT_CONTRACT = "research_evidence_snapshot_v0"
OBSERVATION_STATUS = "OBSERVATION_ONLY"
_SEC_TICKER_URL = "https://www.sec.gov/files/company_tickers.json"
_SEC_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
_DEFAULT_SEC_USER_AGENT = "mypeice-agent/1.0 investment-research contact@example.com"
DEFAULT_RESEARCH_EVIDENCE_TICKERS = (
    "MU",
    "CRDO",
    "MRVL",
    "WDC",
    "TER",
    "NVDA",
    "AMD",
    "AVGO",
    "ARM",
    "SMCI",
)
_FINROBOT_FACT_ORDER = (
    "filing_summary",
    "financial_snapshot",
    "valuation_snapshot",
    "news_context",
)
_NONSTANDARD_FINANCIAL_FILERS = frozenset({"ARM"})
_CIK_ALIAS_MAP = {
    "MICRON": "MU",
    "MICRON TECHNOLOGY": "MU",
    "CREDO": "CRDO",
    "CREDO TECHNOLOGY": "CRDO",
    "ARM HOLDINGS": "ARM",
    "ARM HOLDINGS PLC": "ARM",
}
_MANUAL_CIK_OVERRIDES = {
    "MU": {"cik": "0000723125", "company_name": "Micron Technology, Inc."},
    "CRDO": {"cik": "0001807794", "company_name": "Credo Technology Group Holding Ltd"},
    "ARM": {"cik": "0001973239", "company_name": "Arm Holdings plc"},
}


@dataclass(frozen=True)
class CikResolution:
    ticker: str
    cik: str
    company_name: str | None
    source: str
    resolved_at: str
    confidence: float


def _permissions() -> dict[str, bool]:
    return {
        "may_change_signal": False,
        "may_change_sizing": False,
        "may_route_order": False,
        "may_mutate_account": False,
    }


def normalize_research_evidence_tickers(
    tickers: list[str] | tuple[str, ...] | None,
    *,
    fallback_to_default: bool = True,
    limit: int = 12,
) -> list[str]:
    normalized: list[str] = []
    for ticker in tickers or []:
        symbol = str(ticker or "").upper().strip()
        if symbol and symbol not in normalized:
            normalized.append(symbol)
    if not normalized and fallback_to_default:
        normalized.extend(DEFAULT_RESEARCH_EVIDENCE_TICKERS)
    return normalized[: max(1, int(limit))]


def _sanitized_message(exc: Exception | str | None) -> str | None:
    if exc in (None, ""):
        return None
    text = str(exc).replace("\n", " ").replace("\r", " ").strip()
    return text[:180] if text else None


def _diagnostics(
    *,
    attempted_sources: list[str],
    successful_sources: list[str],
    failed_sources: list[str],
    exception: Exception | str | None = None,
) -> dict[str, Any]:
    return {
        "attempted_sources": attempted_sources,
        "successful_sources": successful_sources,
        "failed_sources": failed_sources,
        "exception_class": None if exception in (None, "") or isinstance(exception, str) else exception.__class__.__name__,
        "exception_message_sanitized": _sanitized_message(exception),
    }


def _latest_source_ref(source_rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not source_rows:
        return None
    ordered = sorted(
        source_rows,
        key=lambda row: str(row.get("published_at") or ""),
        reverse=True,
    )
    ref = ordered[0]
    return {
        "title": ref.get("title") or ref.get("source") or "",
        "url": ref.get("url") or "",
        "published_at": ref.get("published_at"),
        "source_type": ref.get("source_type") or "",
    }


def resolve_ticker_cik(
    ticker: str,
    *,
    sec_adapter: SecFundamentalsAdapter | None = None,
    store: ResearchEvidenceStore | None = None,
    as_of: str | None = None,
    sec_map_fetcher: Any = None,
) -> CikResolution | None:
    symbol = str(ticker or "").upper().strip()
    if not symbol:
        return None
    evidence_store = store or ResearchEvidenceStore(_research_evidence_root())
    cached = evidence_store.load_cik_resolutions().get(symbol)
    if cached and cached.get("cik"):
        return CikResolution(
            ticker=symbol,
            cik=str(cached["cik"]),
            company_name=cached.get("company_name"),
            source=str(cached.get("source") or "internal_cache"),
            resolved_at=str(cached.get("resolved_at") or _as_of(as_of)),
            confidence=float(cached.get("confidence") or 0.95),
        )
    adapter = sec_adapter or SecFundamentalsAdapter()
    if hasattr(adapter, "_cached_cik"):
        try:
            cik = adapter._cached_cik(symbol)  # type: ignore[attr-defined]
        except Exception:
            cik = None
        if cik:
            resolved = CikResolution(
                ticker=symbol,
                cik=str(cik),
                company_name=None,
                source="internal_sec_cache",
                resolved_at=_as_of(as_of),
                confidence=0.97,
            )
            evidence_store.persist_cik_resolution(resolved)
            return resolved
    sec_map = _load_sec_ticker_map(sec_map_fetcher=sec_map_fetcher)
    if symbol in sec_map:
        row = sec_map[symbol]
        resolved = CikResolution(
            ticker=symbol,
            cik=str(row["cik"]),
            company_name=row.get("company_name"),
            source="sec_ticker_json",
            resolved_at=_as_of(as_of),
            confidence=0.95,
        )
        evidence_store.persist_cik_resolution(resolved)
        return resolved
    alias = _CIK_ALIAS_MAP.get(symbol)
    if alias and alias in sec_map:
        row = sec_map[alias]
        resolved = CikResolution(
            ticker=symbol,
            cik=str(row["cik"]),
            company_name=row.get("company_name"),
            source=f"normalized_alias:{alias}",
            resolved_at=_as_of(as_of),
            confidence=0.85,
        )
        evidence_store.persist_cik_resolution(resolved)
        return resolved
    override = _MANUAL_CIK_OVERRIDES.get(symbol)
    if override:
        resolved = CikResolution(
            ticker=symbol,
            cik=str(override["cik"]),
            company_name=override.get("company_name"),
            source="manual_override",
            resolved_at=_as_of(as_of),
            confidence=0.8,
        )
        evidence_store.persist_cik_resolution(resolved)
        return resolved
    return None


def _load_sec_ticker_map(*, sec_map_fetcher: Any = None) -> dict[str, dict[str, Any]]:
    fetcher = sec_map_fetcher or _fetch_sec_ticker_map
    rows = fetcher()
    return {str(row.get("ticker") or "").upper(): row for row in rows if row.get("ticker") and row.get("cik")}


def _fetch_sec_ticker_map() -> list[dict[str, Any]]:
    headers = {"User-Agent": _DEFAULT_SEC_USER_AGENT}
    with httpx.Client(timeout=8.0, headers=headers, follow_redirects=True) as client:
        resp = client.get(_SEC_TICKER_URL)
        resp.raise_for_status()
        payload = resp.json()
    rows: list[dict[str, Any]] = []
    if isinstance(payload, dict):
        values = payload.values()
    elif isinstance(payload, list):
        values = payload
    else:
        values = []
    for row in values:
        if not isinstance(row, dict):
            continue
        ticker = str(row.get("ticker") or "").upper().strip()
        cik = row.get("cik_str")
        if not ticker or cik is None:
            continue
        rows.append(
            {
                "ticker": ticker,
                "cik": str(cik).zfill(10),
                "company_name": row.get("title") or row.get("name"),
            }
        )
    return rows


def _as_of(value: str | None = None) -> str:
    return value or datetime.now(timezone.utc).isoformat()


def _research_evidence_root() -> Path:
    root = Path((Path(__file__).resolve().parents[4] / "runtime" / "research_evidence"))
    configured = Path(Path(root))  # keep type stable
    env_root = None
    try:
        import os
        raw = os.getenv("MYPEICE_RESEARCH_EVIDENCE_DIR")
        env_root = Path(raw) if raw else None
    except Exception:
        env_root = None
    return env_root or configured


def _source_rows(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sources: list[dict[str, Any]] = []
    for item in items:
        sources.append(
            {
                "title": item.get("title") or item.get("form") or item.get("source") or "",
                "url": item.get("url") or item.get("source_url") or "",
                "published_at": item.get("published_at") or item.get("filed_at") or item.get("as_of"),
                "source": item.get("source") or item.get("publisher") or item.get("form") or "",
                "source_type": item.get("source_type") or item.get("source_ref_type") or "",
            }
        )
    return sources


def _row(
    *,
    ticker: str,
    source_family: str,
    agent_role: str,
    evidence_type: str,
    payload: dict[str, Any],
    sources: list[dict[str, Any]] | None = None,
    as_of: str | None = None,
    confidence: str = "medium",
    summary: str | None = None,
    evidence_quality: str | None = None,
    freshness_status: str | None = None,
    source_resolution_status: str | None = None,
    source_resolution_reason: str | None = None,
    diagnostics: dict[str, Any] | None = None,
    suggested_fallback: str | None = None,
) -> dict[str, Any]:
    source_rows = sources or []
    timestamp = _as_of(as_of)
    source_ref_types = _source_ref_types(source_rows, source_family=source_family, evidence_type=evidence_type)
    quality = evidence_quality or _default_evidence_quality(source_rows, source_ref_types)
    freshness = freshness_status or _freshness_status(
        source_rows,
        source_ref_types=source_ref_types,
        as_of=timestamp,
        evidence_quality=quality,
    )
    return {
        "contract": CONTRACT,
        "evidence_id": str(uuid4()),
        "ticker": str(ticker or "").upper(),
        "as_of": timestamp,
        "generated_at": timestamp,
        "source_family": source_family,
        "agent_role": agent_role,
        "evidence_type": evidence_type,
        "confidence": confidence,
        "summary": summary,
        "evidence_quality": quality,
        "freshness_status": freshness,
        "status": OBSERVATION_STATUS,
        "observation_only": True,
        "payload": payload,
        "sources": source_rows,
        "source_refs": source_rows,
        "source_ref_types": source_ref_types,
        "source_count": len(source_rows),
        "source_resolution_status": source_resolution_status,
        "source_resolution_reason": source_resolution_reason,
        "diagnostics": diagnostics or _diagnostics(
            attempted_sources=[],
            successful_sources=[],
            failed_sources=[],
        ),
        "suggested_fallback": suggested_fallback,
        "decision_permission": _permissions(),
    }


def build_finrobot_style_evidence(
    ticker: str,
    *,
    filings: list[dict[str, Any]] | None = None,
    financials: dict[str, Any] | None = None,
    valuation: dict[str, Any] | None = None,
    news: list[dict[str, Any]] | None = None,
    as_of: str | None = None,
) -> list[dict[str, Any]]:
    symbol = str(ticker or "").upper()
    rows: list[dict[str, Any]] = []
    filing_rows = filings or []
    if filing_rows:
        filing_sources = _source_rows(filing_rows)
        rows.append(
            _row(
                ticker=symbol,
                source_family="finrobot_equity_research",
                agent_role="filings_analyst",
                evidence_type="filing_summary",
                payload={"filings": filing_rows, "capability": "SEC filings and filing-change review"},
                sources=filing_sources,
                as_of=as_of,
                summary="SEC filings and filing-change review",
                source_resolution_status="resolved",
                source_resolution_reason="cik_resolved",
                diagnostics=_diagnostics(
                    attempted_sources=["sec_submissions"],
                    successful_sources=["sec_submissions"],
                    failed_sources=[],
                ),
            )
        )
    if financials:
        rows.append(
            _row(
                ticker=symbol,
                source_family="finrobot_equity_research",
                agent_role="financials_analyst",
                evidence_type="financial_snapshot",
                payload={"financials": financials, "capability": "earnings, margins, cash flow, and guidance context"},
                as_of=as_of,
                summary="earnings, margins, cash flow, and guidance context",
                source_resolution_status="resolved",
                source_resolution_reason="cik_resolved",
                diagnostics=_diagnostics(
                    attempted_sources=["sec_companyfacts"],
                    successful_sources=["sec_companyfacts"],
                    failed_sources=[],
                ),
            )
        )
    if valuation:
        valuation_sources = _source_rows(valuation.get("evidence", []) if isinstance(valuation, dict) else [])
        rows.append(
            _row(
                ticker=symbol,
                source_family="finrobot_equity_research",
                agent_role="valuation_analyst",
                evidence_type="valuation_snapshot",
                payload={"valuation": valuation, "capability": "peer multiples and valuation assumption review"},
                sources=valuation_sources,
                as_of=as_of,
                summary="peer multiples and valuation assumption review",
                source_resolution_status="partial" if not valuation_sources else "resolved",
                source_resolution_reason="insufficient_valuation_coverage" if not valuation_sources else "cik_resolved",
                diagnostics=_diagnostics(
                    attempted_sources=["research_service_valuation", "peer_multiple_snapshot"],
                    successful_sources=(["research_service_valuation"] if valuation_sources else []),
                    failed_sources=(["peer_multiple_snapshot"] if not valuation_sources else []),
                ),
                suggested_fallback="peer_multiple_snapshot" if not valuation_sources else None,
            )
        )
    news_rows = news or []
    if news_rows:
        news_sources = _source_rows(news_rows)
        rows.append(
            _row(
                ticker=symbol,
                source_family="finrobot_equity_research",
                agent_role="news_analyst",
                evidence_type="news_context",
                payload={"news": news_rows, "capability": "source-preserved news and catalyst context"},
                sources=news_sources,
                as_of=as_of,
                summary="source-preserved news and catalyst context",
                source_resolution_status="resolved",
                source_resolution_reason="cik_resolved",
                diagnostics=_diagnostics(
                    attempted_sources=["research_service_news"],
                    successful_sources=["research_service_news"],
                    failed_sources=[],
                ),
            )
        )
    return rows


def build_finrobot_style_local_facts(
    ticker: str,
    *,
    research_service: ResearchService | None = None,
    sec_adapter: SecFundamentalsAdapter | None = None,
    as_of: str | None = None,
    filings_fetcher: Any = None,
    cik_resolver: Any = None,
) -> list[dict[str, Any]]:
    symbol = str(ticker or "").upper().strip()
    if not symbol:
        return []
    rs = research_service or ResearchService()
    sec = sec_adapter or SecFundamentalsAdapter()
    sec_result = sec.fetch(symbol, as_of=as_of)
    cik_resolution = cik_resolver(symbol, sec, as_of) if callable(cik_resolver) else resolve_ticker_cik(symbol, sec_adapter=sec, as_of=as_of)
    if getattr(sec_result, "cik", None) is None and cik_resolution is not None:
        repaired = _repair_sec_result_from_cik(symbol, cik_resolution.cik, as_of=as_of)
        if repaired is not None:
            sec_result = repaired
    resolved_cik = getattr(sec_result, "cik", None) or (cik_resolution.cik if cik_resolution else None)
    filings, filings_meta = (
        filings_fetcher(symbol, as_of=as_of), {"cik": resolved_cik, "error": None}
    ) if filings_fetcher else _recent_sec_filings_with_diagnostics(symbol, cik=resolved_cik, as_of=as_of)
    news = rs.search_stock_news(symbol, days=14, max_items=6)
    analyst = rs.search_analyst_recommendations(symbol, max_items=6)
    peer_snapshot = _research_service_peer_snapshot(rs, symbol)
    financials_fallback = _research_service_fundamentals_snapshot(rs, symbol)
    nonstandard_filer = _is_nonstandard_filer(symbol, sec_result)

    rows: list[dict[str, Any]] = []

    filing_sources = filings if filings else _sec_source_rows(sec_result)
    filing_diag = _filings_resolution(sec_result=sec_result, filings=filings, filings_meta=filings_meta, nonstandard_filer=nonstandard_filer, cik_resolution=cik_resolution)
    filing_payload = {
        "filings": filings,
        "cik": resolved_cik,
        "structured_filing_metadata": _structured_filing_metadata(filings, as_of=as_of),
        "capability": "SEC filings and filing-change review",
    }
    filing_summary = _filing_summary(symbol, filings, sec_result)
    rows.append(
        _row(
            ticker=symbol,
            source_family="finrobot_equity_research",
            agent_role="filings_analyst",
            evidence_type="filing_summary",
            payload=filing_payload,
            sources=_source_rows(filing_sources),
            as_of=as_of,
            confidence=_confidence_label(getattr(sec_result, "source_confidence", 0.0)),
            summary=filing_summary,
            evidence_quality="official_source" if filing_sources else "missing_source",
            source_resolution_status=filing_diag["source_resolution_status"],
            source_resolution_reason=filing_diag["source_resolution_reason"],
            diagnostics=filing_diag["diagnostics"],
            suggested_fallback=filing_diag["suggested_fallback"],
        )
    )

    try:
        financials_payload = _financials_payload(sec_result)
        financials_sources = _source_rows(_sec_source_rows(sec_result))
        financials_diag = _financials_resolution(
            sec_result=sec_result,
            nonstandard_filer=nonstandard_filer,
            fallback_snapshot=None,
            fallback_error=None,
            used_fallback=False,
            cik_resolution=cik_resolution,
        )
    except ValueError as exc:
        financials_payload = None
        fallback_payload = _normalize_financials_fallback(financials_fallback.get("payload"))
        if fallback_payload is not None:
            financials_payload = fallback_payload
            financials_sources = _source_rows(financials_fallback.get("sources") or [])
            financials_diag = _financials_resolution(
                sec_result=sec_result,
                nonstandard_filer=nonstandard_filer,
                fallback_snapshot=financials_fallback,
                fallback_error=exc,
                used_fallback=True,
                cik_resolution=cik_resolution,
            )
        else:
            financials_sources = _source_rows(_sec_source_rows(sec_result))
            financials_diag = _financials_resolution(
                sec_result=sec_result,
                nonstandard_filer=nonstandard_filer,
                fallback_snapshot=financials_fallback,
                fallback_error=exc,
                used_fallback=False,
                cik_resolution=cik_resolution,
            )
    if financials_payload is None:
        financials_payload = {
            "financials": {
                "revenue_growth_ttm_pct": None,
                "eps_growth_ttm_pct": None,
                "gross_margin_pct": None,
                "fcf_margin_pct": None,
                "debt_ratio": None,
                "missing_fields": list(getattr(sec_result, "missing_fields", []) or []),
                "stale_fields": list(getattr(sec_result, "stale_fields", []) or []),
                "source_confidence": getattr(sec_result, "source_confidence", None),
                "freshness_score": getattr(sec_result, "freshness_score", None),
            },
            "period_end": None,
            "fiscal_year": None,
            "fiscal_period": None,
            "reported_at": None,
            "source_form": None,
            "metric_units": {
                "revenue_growth": "pct",
                "gross_margin": "pct",
                "fcf_margin": "pct",
                "debt_ratio": "ratio",
            },
            "metric_coverage": {
                "present_count": 0,
                "expected_count": 4,
                "present_metrics": [],
                "missing_metrics": ["revenue_growth", "gross_margin", "fcf_margin", "debt_ratio"],
            },
            "structured_metrics": {
                "revenue_growth": None,
                "gross_margin": None,
                "fcf_margin": None,
                "debt_ratio": None,
            },
            "capability": "earnings, margins, cash flow, and guidance context",
        }
    rows.append(
        _row(
            ticker=symbol,
            source_family="finrobot_equity_research",
            agent_role="financials_analyst",
            evidence_type="financial_snapshot",
            payload=financials_payload,
            sources=financials_sources,
            as_of=as_of,
            confidence=_confidence_label(getattr(sec_result, "source_confidence", 0.0)),
            summary=_financials_summary(financials_payload.get("structured_metrics") or {}),
            evidence_quality=("official_source" if financials_sources and any(str(src.get("source_type") or "").startswith("sec") for src in financials_sources) else ("limited" if financials_sources else "missing_source")),
            freshness_status=("fresh" if financials_sources else "missing_source"),
            source_resolution_status=financials_diag["source_resolution_status"],
            source_resolution_reason=financials_diag["source_resolution_reason"],
            diagnostics=financials_diag["diagnostics"],
            suggested_fallback=financials_diag["suggested_fallback"],
        )
    )

    valuation_payload = _valuation_payload(analyst, peer_snapshot=peer_snapshot.get("payload"))
    valuation_data = valuation_payload.get("valuation", {})
    valuation_quality = str(valuation_data.get("valuation_quality") or "missing")
    limited_valuation = valuation_quality in {"limited", "missing"}
    valuation_diag = _valuation_resolution(analyst=analyst, peer_snapshot=peer_snapshot)
    rows.append(
        _row(
            ticker=symbol,
            source_family="finrobot_equity_research",
            agent_role="valuation_analyst",
            evidence_type="valuation_snapshot",
            payload=valuation_payload,
            sources=_source_rows((analyst.get("evidence") or [])[:3] + (peer_snapshot.get("sources") or [])),
            as_of=as_of,
            confidence="medium" if valuation_quality in {"full", "peer_multiple_only"} else "low",
            summary=_valuation_summary(valuation_data),
            evidence_quality=("medium" if valuation_quality == "peer_multiple_only" else ("limited" if limited_valuation else "analyst_target_snapshot")),
            freshness_status=("limited_source" if limited_valuation and int(len((analyst.get("evidence") or [])[:3] + (peer_snapshot.get("sources") or []))) < 2 else ("fresh" if valuation_quality in {"full", "peer_multiple_only"} else "limited_source")),
            source_resolution_status=valuation_diag["source_resolution_status"],
            source_resolution_reason=valuation_diag["source_resolution_reason"],
            diagnostics=valuation_diag["diagnostics"],
            suggested_fallback=valuation_diag["suggested_fallback"],
        )
    )

    news_payload = {"news": news[:5], "capability": "source-preserved news and catalyst context"}
    news_diag = _news_resolution(news)
    rows.append(
        _row(
            ticker=symbol,
            source_family="finrobot_equity_research",
            agent_role="news_analyst",
            evidence_type="news_context",
            payload=news_payload,
            sources=_source_rows(news[:5]),
            as_of=as_of,
            confidence="medium" if news else "low",
            summary=_news_summary(news),
            evidence_quality="source_preserved_news" if news else "missing_source",
            source_resolution_status=news_diag["source_resolution_status"],
            source_resolution_reason=news_diag["source_resolution_reason"],
            diagnostics=news_diag["diagnostics"],
            suggested_fallback=news_diag["suggested_fallback"],
        )
    )
    return rows


def _is_nonstandard_filer(ticker: str, sec_result: Any) -> bool:
    symbol = str(ticker or "").upper()
    raw_error = str((getattr(sec_result, "raw", {}) or {}).get("error") or "").lower()
    return symbol in _NONSTANDARD_FINANCIAL_FILERS or "foreign" in raw_error or "nonstandard" in raw_error


def _repair_sec_result_from_cik(ticker: str, cik: str, *, as_of: str | None) -> Any | None:
    try:
        headers = {"User-Agent": _DEFAULT_SEC_USER_AGENT}
        with httpx.Client(timeout=8.0, headers=headers, follow_redirects=True) as client:
            resp = client.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json")
            resp.raise_for_status()
            payload = resp.json()
        return _result_from_companyfacts(ticker, cik, payload, as_of=as_of)
    except Exception:
        return None


def _filings_resolution(*, sec_result: Any, filings: list[dict[str, Any]], filings_meta: dict[str, Any], nonstandard_filer: bool, cik_resolution: CikResolution | None) -> dict[str, Any]:
    attempted = ["sec_ticker_map", "sec_submissions"]
    successful = []
    failed = []
    cik = getattr(sec_result, "cik", None) or filings_meta.get("cik") or (cik_resolution.cik if cik_resolution else None)
    if cik:
        successful.append("sec_ticker_map")
    else:
        failed.append("sec_ticker_map")
    if filings:
        successful.append("sec_submissions")
        return {
            "source_resolution_status": "resolved",
            "source_resolution_reason": "cik_resolved",
            "diagnostics": _diagnostics(attempted_sources=attempted, successful_sources=successful, failed_sources=failed, exception=filings_meta.get("error")),
            "suggested_fallback": None,
        }
    failed.append("sec_submissions")
    reason = "foreign_issuer_or_nonstandard_filer" if nonstandard_filer else ("cik_not_resolved" if not cik else "sec_submission_unavailable")
    return {
        "source_resolution_status": "unresolved" if not cik or nonstandard_filer else "partial",
        "source_resolution_reason": reason,
        "diagnostics": _diagnostics(attempted_sources=attempted, successful_sources=successful, failed_sources=failed, exception=filings_meta.get("error")),
        "suggested_fallback": "external_financials_provider_needed" if nonstandard_filer else "sec_submissions_retry_or_alternative_filer_source",
    }


def _financials_resolution(*, sec_result: Any, nonstandard_filer: bool, fallback_snapshot: dict[str, Any] | None, fallback_error: Exception | None, used_fallback: bool, cik_resolution: CikResolution | None) -> dict[str, Any]:
    attempted = ["sec_companyfacts", "research_service_fundamentals"]
    successful = []
    failed = []
    sec_sources = _sec_source_rows(sec_result)
    if sec_sources and not fallback_error:
        successful.append("sec_companyfacts")
        failed = ["research_service_fundamentals"]
        return {
            "source_resolution_status": "resolved",
            "source_resolution_reason": "cik_resolved",
            "diagnostics": _diagnostics(attempted_sources=attempted, successful_sources=successful, failed_sources=failed),
            "suggested_fallback": None,
        }
    failed.append("sec_companyfacts")
    fallback_sources = list((fallback_snapshot or {}).get("sources") or [])
    fallback_error_value = (fallback_snapshot or {}).get("error") or fallback_error
    if used_fallback and fallback_sources:
        successful.append("research_service_fundamentals")
        return {
            "source_resolution_status": "partial",
            "source_resolution_reason": "sec_companyfacts_unavailable",
            "diagnostics": _diagnostics(attempted_sources=attempted, successful_sources=successful, failed_sources=failed, exception=fallback_error_value),
            "suggested_fallback": "external_financials_provider_needed",
        }
    failed.append("research_service_fundamentals")
    reason = "foreign_issuer_or_nonstandard_filer" if nonstandard_filer else ("cik_not_resolved" if not (getattr(sec_result, "cik", None) or (cik_resolution.cik if cik_resolution else None)) else "sec_companyfacts_unavailable")
    return {
        "source_resolution_status": "unresolved",
        "source_resolution_reason": reason,
        "diagnostics": _diagnostics(attempted_sources=attempted, successful_sources=successful, failed_sources=failed, exception=fallback_error_value),
        "suggested_fallback": "external_financials_provider_needed" if nonstandard_filer else "research_service_fundamentals_or_external_financials_provider",
    }


def _valuation_resolution(*, analyst: dict[str, Any], peer_snapshot: dict[str, Any] | None) -> dict[str, Any]:
    evidence = list(analyst.get("evidence") or [])
    targets = analyst.get("price_targets") or {}
    attempted = ["research_service_valuation", "peer_multiple_snapshot"]
    successful = []
    failed = []
    if evidence or targets.get("targetMeanPrice") is not None:
        successful.append("research_service_valuation")
    else:
        failed.append("research_service_valuation")
    peer_sources = list((peer_snapshot or {}).get("sources") or [])
    if peer_sources:
        successful.append("peer_multiple_snapshot")
    else:
        failed.append("peer_multiple_snapshot")
    analyst_evidence_count = len(evidence)
    limited = targets.get("targetMeanPrice") is None or analyst_evidence_count < 2
    return {
        "source_resolution_status": "partial" if limited else "resolved",
        "source_resolution_reason": "insufficient_valuation_coverage" if limited else "cik_resolved",
        "diagnostics": _diagnostics(attempted_sources=attempted, successful_sources=successful, failed_sources=failed, exception=(peer_snapshot or {}).get("error")),
        "suggested_fallback": "peer_multiple_snapshot" if limited and not peer_sources else ("external_financials_provider_needed" if limited else None),
    }


def _news_resolution(news: list[dict[str, Any]]) -> dict[str, Any]:
    attempted = ["research_service_news"]
    successful = ["research_service_news"] if news else []
    failed = [] if news else ["research_service_news"]
    return {
        "source_resolution_status": "resolved" if news else "unresolved",
        "source_resolution_reason": "cik_resolved" if news else "research_service_empty",
        "diagnostics": _diagnostics(attempted_sources=attempted, successful_sources=successful, failed_sources=failed),
        "suggested_fallback": "external_news_provider_needed" if not news else None,
    }


def _research_service_fundamentals_snapshot(research_service: ResearchService, ticker: str) -> dict[str, Any]:
    attempted = "research_service_fundamentals"
    method = getattr(research_service, "search_fundamentals_snapshot", None)
    if not callable(method):
        return {"sources": [], "payload": None, "error": "fallback_unavailable"}
    try:
        payload = method(ticker)
    except Exception as exc:
        return {"sources": [], "payload": None, "error": exc}
    if not isinstance(payload, dict) or not payload:
        return {"sources": [], "payload": None, "error": "empty_fundamentals_fallback"}
    source = {
        "title": f"{ticker} fundamentals fallback",
        "url": str(payload.get("url") or ""),
        "published_at": payload.get("published_at") or payload.get("as_of"),
        "source": payload.get("source") or attempted,
        "source_type": "research_service_news",
    }
    return {"sources": [source], "payload": payload, "error": None}


def _normalize_financials_fallback(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(payload, dict) or not payload:
        return None
    period_end = payload.get("period_end")
    fiscal_year = payload.get("fiscal_year")
    fiscal_period = payload.get("fiscal_period")
    reported_at = payload.get("reported_at")
    source_form = payload.get("source_form") or "research_fallback"
    if not all([period_end, fiscal_year, fiscal_period, reported_at]):
        return None
    structured_metrics = {
        "revenue_growth": payload.get("revenue_growth"),
        "gross_margin": payload.get("gross_margin"),
        "fcf_margin": payload.get("fcf_margin"),
        "debt_ratio": payload.get("debt_ratio"),
    }
    present_metrics = [key for key, value in structured_metrics.items() if value is not None]
    return {
        "financials": {
            "revenue_growth_ttm_pct": payload.get("revenue_growth"),
            "eps_growth_ttm_pct": payload.get("eps_growth"),
            "gross_margin_pct": payload.get("gross_margin"),
            "fcf_margin_pct": payload.get("fcf_margin"),
            "debt_ratio": payload.get("debt_ratio"),
            "missing_fields": [],
            "stale_fields": [],
            "source_confidence": payload.get("source_confidence"),
            "freshness_score": payload.get("freshness_score"),
        },
        "period_end": period_end,
        "fiscal_year": fiscal_year,
        "fiscal_period": fiscal_period,
        "reported_at": reported_at,
        "source_form": source_form,
        "metric_units": {
            "revenue_growth": "pct",
            "gross_margin": "pct",
            "fcf_margin": "pct",
            "debt_ratio": "ratio",
        },
        "metric_coverage": {
            "present_count": len(present_metrics),
            "expected_count": 4,
            "present_metrics": present_metrics,
            "missing_metrics": [key for key, value in structured_metrics.items() if value is None],
        },
        "structured_metrics": structured_metrics,
        "capability": "earnings, margins, cash flow, and guidance context",
    }


def _research_service_peer_snapshot(research_service: ResearchService, ticker: str) -> dict[str, Any]:
    method = getattr(research_service, "search_peer_valuation_snapshot", None)
    if not callable(method):
        return _yfinance_peer_snapshot(ticker)
    try:
        payload = method(ticker)
    except Exception as exc:
        return {"sources": [], "payload": None, "error": exc}
    if not isinstance(payload, dict) or not payload:
        return {"sources": [], "payload": None, "error": "empty_peer_snapshot"}
    source = {
        "title": f"{ticker} peer snapshot",
        "url": str(payload.get("url") or ""),
        "published_at": payload.get("published_at") or payload.get("as_of"),
        "source": payload.get("source") or "peer_multiple_snapshot",
        "source_type": "research_service_valuation",
    }
    return {"sources": [source], "payload": payload, "error": None}


def _yfinance_peer_snapshot(ticker: str) -> dict[str, Any]:
    symbol = str(ticker or "").upper().strip()
    peers = [peer for peer in DEFAULT_RESEARCH_EVIDENCE_TICKERS if peer != symbol]
    try:
        import yfinance as yf  # type: ignore[import-untyped]
        info = getattr(yf.Ticker(symbol), "info", {}) or {}
        market_cap = _safe_float(info.get("marketCap"))
        revenue_ttm = _safe_float(info.get("totalRevenue"))
        ev_sales = _safe_float(info.get("enterpriseToRevenue"))
        price_sales = _safe_float(info.get("priceToSalesTrailing12Months"))
        peer_multiples = []
        for peer in peers[:5]:
            peer_info = getattr(yf.Ticker(peer), "info", {}) or {}
            multiple = _safe_float(peer_info.get("enterpriseToRevenue")) or _safe_float(peer_info.get("priceToSalesTrailing12Months"))
            if multiple is not None:
                peer_multiples.append(multiple)
        peer_median = None
        if peer_multiples:
            ordered = sorted(peer_multiples)
            mid = len(ordered) // 2
            peer_median = ordered[mid] if len(ordered) % 2 else round((ordered[mid - 1] + ordered[mid]) / 2.0, 3)
        if market_cap is None and revenue_ttm is None and ev_sales is None and price_sales is None and peer_median is None:
            return {"sources": [], "payload": None, "error": "peer_snapshot_unavailable"}
        payload = {
            "peer_group": "ai_infra_watchlist",
            "market_cap": market_cap,
            "revenue_ttm": revenue_ttm,
            "ev_sales": ev_sales,
            "price_sales": price_sales,
            "peer_median_multiple": peer_median,
            "source": "yfinance_peer_snapshot",
            "as_of": datetime.now(timezone.utc).isoformat(),
        }
        source = {
            "title": f"{symbol} peer snapshot",
            "url": "",
            "published_at": payload["as_of"],
            "source": "yfinance_peer_snapshot",
            "source_type": "research_service_valuation",
        }
        return {"sources": [source], "payload": payload, "error": None}
    except Exception as exc:
        return {"sources": [], "payload": None, "error": exc}


def build_tradingagents_style_evidence(
    ticker: str,
    *,
    lester_context: dict[str, Any] | None = None,
    research_context: list[dict[str, Any]] | None = None,
    as_of: str | None = None,
) -> list[dict[str, Any]]:
    symbol = str(ticker or "").upper()
    lester = lester_context or {}
    context_rows = research_context or []
    common = {
        "lester_signal_state": lester.get("signal_state"),
        "lester_blocked_reason": lester.get("blocked_reason"),
        "lester_mapping_rule": lester.get("mapping_rule"),
        "research_context_count": len(context_rows),
    }
    rows = [
        _row(
            ticker=symbol,
            source_family="tradingagents_debate",
            agent_role="bull_analyst",
            evidence_type="bull_case",
            payload={**common, "questions": ["What evidence supports the current setup or catalyst?"]},
            as_of=as_of,
        ),
        _row(
            ticker=symbol,
            source_family="tradingagents_debate",
            agent_role="bear_analyst",
            evidence_type="bear_case",
            payload={**common, "questions": ["What evidence contradicts the setup or suggests a trap?"]},
            as_of=as_of,
        ),
        _row(
            ticker=symbol,
            source_family="tradingagents_debate",
            agent_role="risk_analyst",
            evidence_type="risk_case",
            payload={**common, "questions": ["What risk should remain a blocker unless Lester clears it?"]},
            as_of=as_of,
        ),
    ]
    unresolved = [
        "Does research evidence confirm the same horizon as Lester?",
        "Does any risk evidence map to an existing blocker?",
        "Is this a watchlist explanation or an execution-qualified setup?",
    ]
    rows.append(
        _row(
            ticker=symbol,
            source_family="tradingagents_debate",
            agent_role="debate_judge",
            evidence_type="debate_summary",
            payload={**common, "unresolved_questions": unresolved},
            as_of=as_of,
        )
    )
    return rows


def build_research_evidence_bootstrap(
    tickers: list[str],
    *,
    as_of: str | None = None,
    lester_context_by_ticker: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    contexts = {str(k).upper(): v for k, v in (lester_context_by_ticker or {}).items()}
    for ticker in tickers:
        symbol = str(ticker or "").upper().strip()
        if not symbol:
            continue
        finrobot_rows = build_finrobot_style_evidence(
            symbol,
            filings=[
                {
                    "source": "pending_finrobot_adapter",
                    "form": "SEC",
                    "url": "",
                    "as_of": as_of,
                    "title": "SEC filings adapter pending",
                }
            ],
            financials={
                "status": "pending_finrobot_adapter",
                "fields": ["revenue_growth", "gross_margin", "cash_flow", "guidance"],
            },
            valuation={
                "status": "pending_finrobot_adapter",
                "fields": ["peer_multiples", "ev_sales", "gross_margin_adjusted_multiple", "assumption_review"],
            },
            news=[
                {
                    "source": "pending_finrobot_adapter",
                    "title": "News context adapter pending",
                    "url": "",
                    "as_of": as_of,
                }
            ],
            as_of=as_of,
        )
        rows.extend(finrobot_rows)
        rows.extend(
            build_tradingagents_style_evidence(
                symbol,
                lester_context=contexts.get(symbol, {}),
                research_context=finrobot_rows,
                as_of=as_of,
            )
        )
    return rows


@dataclass(frozen=True)
class ResearchEvidenceStore:
    root: Path

    def __init__(self, root: str | Path) -> None:
        object.__setattr__(self, "root", Path(root))

    def append(self, rows: list[dict[str, Any]], *, as_of_date: str | None = None) -> int:
        if not rows:
            return 0
        day = as_of_date or date.today().isoformat()
        path = self.root / day / "research_evidence.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
        return len(rows)

    def load(self, *, as_of_date: str | None = None, tickers: list[str] | None = None, limit: int = 200) -> list[dict[str, Any]]:
        day = as_of_date or date.today().isoformat()
        path = self.root / day / "research_evidence.jsonl"
        if not path.exists():
            return []
        ticker_set = {ticker.upper() for ticker in tickers or []}
        rows: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if ticker_set and str(row.get("ticker") or "").upper() not in ticker_set:
                continue
            rows.append(row)
        return rows[-limit:]

    def load_cik_resolutions(self) -> dict[str, dict[str, Any]]:
        path = self.root / "cik_resolution_cache.jsonl"
        if not path.exists():
            return {}
        cache: dict[str, dict[str, Any]] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            ticker = str(row.get("ticker") or "").upper()
            if ticker:
                cache[ticker] = row
        return cache

    def persist_cik_resolution(self, resolution: CikResolution) -> None:
        path = self.root / "cik_resolution_cache.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        existing = self.load_cik_resolutions()
        existing[resolution.ticker] = asdict(resolution)
        with path.open("w", encoding="utf-8") as handle:
            for row in sorted(existing.values(), key=lambda item: str(item.get("ticker") or "")):
                handle.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")

    def write_source_repair_report(self, *, as_of_date: str, payload: dict[str, Any]) -> Path:
        path = self.root / as_of_date / "source_repair_report.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        return path


def build_research_evidence_snapshot(
    store: ResearchEvidenceStore,
    *,
    tickers: list[str] | None = None,
    as_of_date: str | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    rows = _latest_distinct_rows(store.load(as_of_date=as_of_date, tickers=tickers, limit=limit))
    if not rows:
        rows = _latest_distinct_rows(_brief_rows_for_snapshot(store, tickers=tickers, limit=limit))
    ticker_counts = Counter(str(row.get("ticker") or "").upper() for row in rows)
    role_counts = Counter(str(row.get("agent_role") or "") for row in rows)
    source_counts = Counter(str(row.get("source_family") or "") for row in rows)
    coverage = _coverage_by_ticker(rows)
    return {
        "contract": SNAPSHOT_CONTRACT,
        "status": OBSERVATION_STATUS,
        "as_of_date": as_of_date or date.today().isoformat(),
        "summary": {
            "row_count": len(rows),
            "tickers": sorted(ticker for ticker in ticker_counts if ticker),
            "ticker_counts": dict(sorted(ticker_counts.items())),
            "agent_role_counts": dict(sorted(role_counts.items())),
            "source_family_counts": dict(sorted(source_counts.items())),
            "coverage_by_ticker": coverage,
        },
        "rows": rows,
        "decision_permission": _permissions(),
    }


def _brief_rows_for_snapshot(
    store: ResearchEvidenceStore,
    *,
    tickers: list[str] | None,
    limit: int,
) -> list[dict[str, Any]]:
    ticker_list = normalize_research_evidence_tickers(tickers, fallback_to_default=False, limit=max(1, int(limit)))
    if not ticker_list:
        return []
    rows: list[dict[str, Any]] = []
    for ticker in ticker_list:
        rows.extend(_rows_from_research_brief(store.root / "briefs" / f"{ticker}_research_brief.json"))
    return rows[-limit:]


def _rows_from_research_brief(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        brief = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    ticker = str(brief.get("ticker") or path.name.split("_", 1)[0]).upper()
    as_of = str(brief.get("as_of") or brief.get("generated_at") or datetime.now(timezone.utc).isoformat())
    generated_at = str(brief.get("generated_at") or as_of)
    sections = brief.get("sections") if isinstance(brief.get("sections"), dict) else {}
    section_map = {
        "filings": ("filings_analyst", "filing_summary"),
        "financials": ("financials_analyst", "financial_snapshot"),
        "valuation": ("valuation_analyst", "valuation_snapshot"),
        "news": ("news_analyst", "news_context"),
    }
    rows: list[dict[str, Any]] = []
    for section_name, (agent_role, evidence_type) in section_map.items():
        section = sections.get(section_name)
        if not isinstance(section, dict):
            continue
        summary = str(section.get("summary") or "").strip()
        if not summary:
            continue
        diagnostics = section.get("diagnostics") if isinstance(section.get("diagnostics"), dict) else {}
        successful = list(diagnostics.get("successful_sources") or [])
        rows.append(
            _row(
                ticker=ticker,
                source_family="finrobot_equity_research",
                agent_role=agent_role,
                evidence_type=evidence_type,
                payload={
                    "summary": summary,
                    "brief_path": str(path),
                    "brief_as_of": brief.get("as_of"),
                    "brief_generated_at": brief.get("generated_at"),
                    "source": "research_brief_fallback",
                    "section": section_name,
                    "valuation_basis": section.get("valuation_basis"),
                    "valuation_quality": section.get("valuation_quality"),
                    "valuation_tier": section.get("valuation_tier"),
                },
                sources=[{
                    "title": f"{ticker} research brief {section_name}",
                    "url": str(path),
                    "published_at": generated_at,
                    "source": "research_brief",
                    "source_type": section_name,
                }],
                as_of=as_of,
                summary=summary,
                evidence_quality="derived_from_research_brief",
                freshness_status="stale",
                source_resolution_status=str(section.get("source_resolution_status") or "resolved"),
                source_resolution_reason=str(section.get("source_resolution_reason") or "research_brief_fallback"),
                diagnostics=_diagnostics(
                    attempted_sources=list(diagnostics.get("attempted_sources") or ["research_brief"]),
                    successful_sources=successful or ["research_brief"],
                    failed_sources=list(diagnostics.get("failed_sources") or []),
                    exception=diagnostics.get("exception_message_sanitized"),
                ),
            )
        )
    return rows


def build_source_repair_report(
    *,
    tickers: list[str],
    before_snapshot: dict[str, Any],
    after_snapshot: dict[str, Any],
    as_of_date: str,
) -> dict[str, Any]:
    report_rows: list[dict[str, Any]] = []
    before_coverage = (before_snapshot.get("summary") or {}).get("coverage_by_ticker") or {}
    after_coverage = (after_snapshot.get("summary") or {}).get("coverage_by_ticker") or {}
    after_rows_by_ticker: dict[str, list[dict[str, Any]]] = {}
    for row in after_snapshot.get("rows") or []:
        ticker = str(row.get("ticker") or "").upper()
        after_rows_by_ticker.setdefault(ticker, []).append(row)
    for ticker in tickers:
        before = before_coverage.get(ticker, {})
        after = after_coverage.get(ticker, {})
        before_status = before.get("fact_status_by_type") or {}
        after_status = after.get("fact_status_by_type") or {}
        repaired = [kind for kind in _FINROBOT_FACT_ORDER if before_status.get(kind, "missing_source") != after_status.get(kind, "missing_source")]
        unrepaired = [kind for kind in _FINROBOT_FACT_ORDER if after_status.get(kind, "missing_source") in {"missing_source", "limited_source", "stale"}]
        ticker_rows = after_rows_by_ticker.get(ticker, [])
        source_reason = {
            str(row.get("evidence_type") or ""): row.get("source_resolution_reason")
            for row in ticker_rows
            if str(row.get("source_family") or "") == "finrobot_equity_research"
        }
        next_fallback = {
            str(row.get("evidence_type") or ""): row.get("suggested_fallback")
            for row in ticker_rows
            if str(row.get("source_family") or "") == "finrobot_equity_research" and row.get("suggested_fallback")
        }
        report_rows.append(
            {
                "ticker": ticker,
                "before_status_by_type": {kind: before_status.get(kind, "missing_source") for kind in _FINROBOT_FACT_ORDER},
                "after_status_by_type": {kind: after_status.get(kind, "missing_source") for kind in _FINROBOT_FACT_ORDER},
                "repaired_modules": repaired,
                "unrepaired_modules": unrepaired,
                "source_resolution_reason": source_reason,
                "suggested_next_fallback": next_fallback,
            }
        )
    return {
        "contract": "research_evidence_source_repair_report_v0",
        "status": OBSERVATION_STATUS,
        "as_of_date": as_of_date,
        "rows": report_rows,
        "decision_permission": _permissions(),
    }


def _sec_source_rows(sec_result: Any) -> list[dict[str, Any]]:
    source_refs = list(getattr(sec_result, "source_refs", []) or [])
    rows: list[dict[str, Any]] = []
    for ref in source_refs:
        if is_dataclass(ref):
            payload = asdict(ref)
        else:
            payload = {
                "source_type": getattr(ref, "source_type", ""),
                "url": getattr(ref, "url", ""),
                "confidence": getattr(ref, "confidence", None),
                "observed_at": getattr(ref, "observed_at", None),
            }
        rows.append(
            {
                "title": payload.get("source_type") or "SEC companyfacts",
                "url": payload.get("url") or "",
                "published_at": payload.get("observed_at"),
                "source": payload.get("source_type") or "sec.companyfacts",
                "source_type": "sec_companyfacts",
            }
        )
    return rows


def _financials_payload(sec_result: Any) -> dict[str, Any]:
    period = _financial_period_metadata(sec_result)
    fundamentals = getattr(sec_result, "fundamentals", None)
    raw = asdict(fundamentals) if fundamentals is not None and is_dataclass(fundamentals) else {
        "revenue_growth_ttm": getattr(fundamentals, "revenue_growth_ttm", None),
        "eps_growth_ttm": getattr(fundamentals, "eps_growth_ttm", None),
        "gross_margin": getattr(fundamentals, "gross_margin", None),
        "fcf_margin": getattr(fundamentals, "fcf_margin", None),
        "debt_ratio": getattr(fundamentals, "debt_ratio", None),
    }
    structured_metrics = {
        "revenue_growth": raw.get("revenue_growth_ttm"),
        "gross_margin": raw.get("gross_margin"),
        "fcf_margin": raw.get("fcf_margin"),
        "debt_ratio": raw.get("debt_ratio"),
    }
    present_metrics = [key for key, value in structured_metrics.items() if value is not None]
    return {
        "financials": {
            "revenue_growth_ttm_pct": raw.get("revenue_growth_ttm"),
            "eps_growth_ttm_pct": raw.get("eps_growth_ttm"),
            "gross_margin_pct": raw.get("gross_margin"),
            "fcf_margin_pct": raw.get("fcf_margin"),
            "debt_ratio": raw.get("debt_ratio"),
            "missing_fields": list(getattr(sec_result, "missing_fields", []) or []),
            "stale_fields": list(getattr(sec_result, "stale_fields", []) or []),
            "source_confidence": getattr(sec_result, "source_confidence", None),
            "freshness_score": getattr(sec_result, "freshness_score", None),
        },
        "period_end": period["period_end"],
        "fiscal_year": period["fiscal_year"],
        "fiscal_period": period["fiscal_period"],
        "reported_at": period["reported_at"],
        "source_form": period["source_form"],
        "metric_units": {
            "revenue_growth": "pct",
            "gross_margin": "pct",
            "fcf_margin": "pct",
            "debt_ratio": "ratio",
        },
        "metric_coverage": {
            "present_count": len(present_metrics),
            "expected_count": 4,
            "present_metrics": present_metrics,
            "missing_metrics": [key for key, value in structured_metrics.items() if value is None],
        },
        "structured_metrics": structured_metrics,
        "capability": "earnings, margins, cash flow, and guidance context",
    }


def _valuation_payload(analyst: dict[str, Any], *, peer_snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
    targets = analyst.get("price_targets") or {}
    analyst_evidence_count = len(analyst.get("evidence") or [])
    mean_target = targets.get("targetMeanPrice")
    peer_multiple = (peer_snapshot or {}).get("peer_median_multiple")
    peer_group = (peer_snapshot or {}).get("peer_group")
    has_analyst = mean_target is not None
    has_peer = peer_multiple is not None
    has_peer_only = not has_analyst and has_peer

    valuation_quality = (
        "full" if has_analyst and analyst_evidence_count >= 2
        else "peer_multiple_only" if has_peer_only
        else "limited" if (targets or peer_snapshot)
        else "missing"
    )

    if has_analyst and has_peer and analyst_evidence_count >= 2:
        valuation_tier = "mixed"
        basis_description = f"Analyst target ${mean_target} cross-checked with peer multiple {peer_multiple}x ({peer_group or 'peer group'})"
    elif has_analyst and analyst_evidence_count >= 2:
        valuation_tier = "analyst_target_backed"
        basis_description = f"Analyst target ${mean_target} backed by {analyst_evidence_count} analyst sources"
    elif has_analyst:
        valuation_tier = "analyst_partial"
        basis_description = f"Analyst target ${mean_target} present but only {analyst_evidence_count} source(s) — partial coverage"
    elif has_peer:
        valuation_tier = "peer_multiple_only"
        basis_description = f"No analyst target; peer multiple {peer_multiple}x from {peer_group or 'peer group'}"
    elif targets or peer_snapshot:
        valuation_tier = "weak_coverage"
        basis_description = "Valuation data attempted but insufficient for a reliable estimate"
    else:
        valuation_tier = "missing"
        basis_description = "No analyst target or peer multiple data available"

    limited = valuation_tier not in {"mixed", "analyst_target_backed"}
    return {
        "valuation": {
            "target_low_price": targets.get("targetLowPrice"),
            "target_mean_price": mean_target,
            "target_median_price": targets.get("targetMedianPrice"),
            "target_high_price": targets.get("targetHighPrice"),
            "analyst_evidence_count": analyst_evidence_count,
            "valuation_quality": valuation_quality,
            "valuation_tier": valuation_tier,
            "valuation_basis": {
                "has_analyst_target": has_analyst,
                "analyst_evidence_count": analyst_evidence_count,
                "has_peer_multiple": has_peer,
                "peer_group": peer_group,
                "peer_median_multiple": peer_multiple,
                "basis_description": basis_description,
            },
        },
        "peer_multiple_snapshot": peer_snapshot,
        "valuation_warning": "insufficient_analyst_or_peer_coverage" if limited else None,
        "capability": "peer multiples and valuation assumption review",
    }


def _filing_summary(ticker: str, filings: list[dict[str, Any]], sec_result: Any) -> str:
    if filings:
        top = ", ".join(
            f"{row.get('form')} {str(row.get('filed_at') or row.get('filing_date') or '')[:10]}".strip()
            for row in filings[:3]
        )
        return f"{ticker} recent SEC filings: {top}"
    if getattr(sec_result, "cik", None):
        return f"{ticker} SEC companyfacts available; no fresh recent filings found in the configured window."
    return f"{ticker} SEC filing context unavailable."


def _financials_summary(financials: dict[str, Any]) -> str:
    parts = []
    if financials.get("revenue_growth") is not None:
        parts.append(f"Revenue growth {financials['revenue_growth']}%")
    if financials.get("gross_margin") is not None:
        parts.append(f"gross margin {financials['gross_margin']}%")
    if financials.get("fcf_margin") is not None:
        parts.append(f"FCF margin {financials['fcf_margin']}%")
    if financials.get("debt_ratio") is not None:
        parts.append(f"debt ratio {financials['debt_ratio']}")
    return ", ".join(parts) if parts else "SEC companyfacts fundamentals are partial or unavailable."


def _valuation_summary(valuation: dict[str, Any]) -> str:
    target = valuation.get("target_mean_price")
    if target is None and valuation.get("valuation_quality") == "peer_multiple_only":
        return (
            f"Peer multiple only: median {valuation.get('peer_median_multiple')}"
            f" on {valuation.get('peer_group') or 'peer group'}."
        )
    if target is None:
        return "Analyst target snapshot is unavailable from current public sources."
    return (
        f"Mean target ${target}"
        f", high ${valuation.get('target_high_price')}"
        f", low ${valuation.get('target_low_price')}"
        f"; {valuation.get('analyst_evidence_count', 0)} analyst-source rows."
    )


def _news_summary(news: list[dict[str, Any]]) -> str:
    if not news:
        return "No recent source-preserved news rows were collected."
    return f"{len(news)} recent source-preserved news rows. Lead: {news[0].get('title') or 'untitled'}"


def _confidence_label(score: float | None) -> str:
    value = float(score or 0.0)
    if value >= 0.8:
        return "high"
    if value >= 0.55:
        return "medium"
    return "low"


def _recent_sec_filings(ticker: str, *, as_of: str | None = None, lookback_days: int = 180, max_items: int = 4) -> list[dict[str, Any]]:
    items, _ = _recent_sec_filings_with_diagnostics(ticker, as_of=as_of, lookback_days=lookback_days, max_items=max_items)
    return items


def _recent_sec_filings_with_diagnostics(
    ticker: str,
    *,
    cik: str | None = None,
    as_of: str | None = None,
    lookback_days: int = 180,
    max_items: int = 4,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    symbol = str(ticker or "").upper().strip()
    if not symbol:
        return [], {"cik": None, "error": "ticker_missing"}
    headers = {"User-Agent": _DEFAULT_SEC_USER_AGENT}
    cutoff = _cutoff_date(as_of, lookback_days=lookback_days)
    resolved_cik = cik
    try:
        with httpx.Client(timeout=8.0, headers=headers, follow_redirects=True) as client:
            if not resolved_cik:
                mapping_resp = client.get(_SEC_TICKER_URL)
                mapping_resp.raise_for_status()
                resolved_cik = _parse_sec_ticker_cik_map(mapping_resp.json()).get(symbol)
            if not resolved_cik:
                return [], {"cik": None, "error": "cik_not_resolved"}
            submissions_resp = client.get(_SEC_SUBMISSIONS_URL.format(cik=resolved_cik))
            submissions_resp.raise_for_status()
            recent = submissions_resp.json().get("filings", {}).get("recent", {})
    except Exception as exc:
        return [], {"cik": resolved_cik, "error": exc}
    forms = recent.get("form", [])
    filing_dates = recent.get("filingDate", [])
    accessions = recent.get("accessionNumber", [])
    primary_docs = recent.get("primaryDocument", [])
    items: list[dict[str, Any]] = []
    for idx, form in enumerate(forms):
        form_text = str(form or "").upper()
        if form_text not in {"10-K", "10-K/A", "10-Q", "10-Q/A", "8-K", "4"}:
            continue
        filed_at = str(filing_dates[idx] if idx < len(filing_dates) else "")
        if filed_at and filed_at[:10] < cutoff:
            continue
        accession = str(accessions[idx] if idx < len(accessions) else "")
        primary_doc = str(primary_docs[idx] if idx < len(primary_docs) else "")
        items.append(
            {
                "title": f"{symbol} {form_text} filing",
                "form": form_text,
                "url": _sec_archive_url(resolved_cik, accession, primary_doc),
                "filed_at": filed_at,
                "source": "SEC EDGAR",
                "source_type": "sec_submission",
            }
        )
        if len(items) >= max_items:
            break
    return items, {"cik": resolved_cik, "error": None}


def _sec_archive_url(cik: str, accession: str, primary_doc: str) -> str:
    if not accession or not primary_doc:
        return f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&owner=include&count=10"
    cik_int = str(int(cik))
    accession_no_dash = accession.replace("-", "")
    return f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{accession_no_dash}/{primary_doc}"


def _cutoff_date(as_of: str | None, *, lookback_days: int) -> str:
    base = None
    if as_of:
        try:
            base = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
        except ValueError:
            base = None
    base = base or datetime.now(timezone.utc)
    return (base.date().fromordinal(base.date().toordinal() - lookback_days)).isoformat()


def _latest_distinct_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    latest: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for row in rows:
        key = (
            str(row.get("ticker") or "").upper(),
            str(row.get("source_family") or ""),
            str(row.get("agent_role") or ""),
            str(row.get("evidence_type") or ""),
        )
        current = latest.get(key)
        if current is None or _row_timestamp_key(row) >= _row_timestamp_key(current):
            latest[key] = row
    return sorted(
        latest.values(),
        key=lambda row: (
            str(row.get("ticker") or "").upper(),
            str(row.get("source_family") or ""),
            str(row.get("agent_role") or ""),
            str(row.get("evidence_type") or ""),
        ),
    )


def _row_timestamp_key(row: dict[str, Any]) -> str:
    return str(row.get("generated_at") or row.get("as_of") or "")


def _coverage_by_ticker(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    by_ticker: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        if ticker:
            by_ticker.setdefault(ticker, []).append(row)
    summary: dict[str, dict[str, Any]] = {}
    for ticker, ticker_rows in sorted(by_ticker.items()):
        fact_rows = {
            str(row.get("evidence_type") or ""): row
            for row in ticker_rows
            if str(row.get("source_family") or "") == "finrobot_equity_research"
        }
        facts = {kind: str((fact_rows.get(kind) or {}).get("freshness_status") or "missing_source") for kind in _FINROBOT_FACT_ORDER}
        missing = [kind for kind in _FINROBOT_FACT_ORDER if kind not in fact_rows]
        fresh_count = sum(1 for kind in _FINROBOT_FACT_ORDER if facts.get(kind) == "fresh")
        limited_count = sum(1 for kind in _FINROBOT_FACT_ORDER if facts.get(kind) == "limited_source")
        stale_count = sum(1 for kind in _FINROBOT_FACT_ORDER if facts.get(kind) == "stale")
        missing_count = sum(1 for kind in _FINROBOT_FACT_ORDER if facts.get(kind, "missing_source") == "missing_source")
        module_diagnostics = {}
        for kind in _FINROBOT_FACT_ORDER:
            row = fact_rows.get(kind) or {}
            source_rows = list(row.get("source_refs") or row.get("sources") or [])
            module_diagnostics[kind] = {
                "status": facts.get(kind, "missing_source"),
                "source_resolution_status": row.get("source_resolution_status"),
                "source_resolution_reason": row.get("source_resolution_reason"),
                "source_count": int(row.get("source_count") or len(source_rows)),
                "latest_source_ref": _latest_source_ref(source_rows),
                "suggested_fallback": row.get("suggested_fallback"),
            }
        summary[ticker] = {
            "fact_status_by_type": {kind: facts.get(kind, "missing_source") for kind in _FINROBOT_FACT_ORDER},
            "available_fact_types": [kind for kind in _FINROBOT_FACT_ORDER if kind in fact_rows],
            "missing_fact_types": missing,
            "fresh_fact_count": fresh_count,
            "limited_fact_count": limited_count,
            "stale_fact_count": stale_count,
            "missing_fact_count": missing_count,
            "module_diagnostics": module_diagnostics,
        }
    return summary


def _source_ref_types(source_rows: list[dict[str, Any]], *, source_family: str, evidence_type: str) -> list[str]:
    types: list[str] = []
    for row in source_rows:
        explicit = str(row.get("source_type") or "").strip()
        source = str(row.get("source") or "").lower()
        url = str(row.get("url") or "").lower()
        if explicit in {"sec_submission", "sec_companyfacts", "research_service_news", "research_service_valuation", "internal_placeholder"}:
            value = explicit
        elif "companyfacts" in url or explicit == "sec.companyfacts" or source == "sec.companyfacts":
            value = "sec_companyfacts"
        elif "sec.gov/archives" in url or source == "sec edgar":
            value = "sec_submission"
        elif source_family == "finrobot_equity_research" and evidence_type == "valuation_snapshot":
            value = "research_service_valuation"
        elif source_family == "finrobot_equity_research":
            value = "research_service_news"
        else:
            value = "internal_placeholder"
        if value not in types:
            types.append(value)
    if not types and source_family == "tradingagents_debate":
        return ["internal_placeholder"]
    return types


def _default_evidence_quality(source_rows: list[dict[str, Any]], source_ref_types: list[str]) -> str:
    if not source_rows:
        return "missing_source"
    if source_ref_types == ["internal_placeholder"]:
        return "limited"
    return "official_source" if any(kind.startswith("sec_") for kind in source_ref_types) else "source_preserved"


def _freshness_status(source_rows: list[dict[str, Any]], *, source_ref_types: list[str], as_of: str, evidence_quality: str) -> str:
    if evidence_quality == "limited":
        return "limited_source"
    if not source_rows:
        return "missing_source"
    if source_ref_types == ["internal_placeholder"]:
        return "missing_source"
    try:
        now = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
    except ValueError:
        now = datetime.now(timezone.utc)
    timestamps = []
    for row in source_rows:
        value = str(row.get("published_at") or "")
        if not value:
            continue
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            timestamps.append(parsed)
        except ValueError:
            continue
    if not timestamps:
        return "missing_source"
    age_days = (now - max(timestamps)).total_seconds() / 86400.0
    return "stale" if age_days > 7 else "fresh"


def _financial_period_metadata(sec_result: Any) -> dict[str, Any]:
    latest = ((getattr(sec_result, "raw", {}) or {}).get("latest_revenue") or {})
    required = {
        "period_end": latest.get("end"),
        "fiscal_year": latest.get("fy"),
        "fiscal_period": latest.get("fp"),
        "reported_at": latest.get("filed"),
        "source_form": latest.get("form"),
    }
    if any(value in (None, "") for value in required.values()):
        raise ValueError("missing_financial_period_metadata")
    return required


def _structured_filing_metadata(filings: list[dict[str, Any]], *, as_of: str | None) -> dict[str, Any]:
    latest_by_form: dict[str, str] = {}
    recent_forms: list[str] = []
    latest_date: str | None = None
    for row in filings:
        form = str(row.get("form") or "").upper()
        filed_at = str(row.get("filed_at") or row.get("filing_date") or "")[:10]
        if not form or not filed_at:
            continue
        if form not in recent_forms:
            recent_forms.append(form)
        if form not in latest_by_form or filed_at > latest_by_form[form]:
            latest_by_form[form] = filed_at
        if latest_date is None or filed_at > latest_date:
            latest_date = filed_at
    filing_recency_days = None
    if latest_date and as_of:
        try:
            filing_recency_days = (
                datetime.fromisoformat(as_of.replace("Z", "+00:00")).date() - date.fromisoformat(latest_date)
            ).days
        except ValueError:
            filing_recency_days = None
    return {
        "latest_10q_date": latest_by_form.get("10-Q") or latest_by_form.get("10-Q/A"),
        "latest_10k_date": latest_by_form.get("10-K") or latest_by_form.get("10-K/A"),
        "latest_8k_date": latest_by_form.get("8-K"),
        "latest_form4_date": latest_by_form.get("4"),
        "filing_recency_days": filing_recency_days,
        "has_recent_8k": filing_recency_days is not None and (latest_by_form.get("8-K") is not None) and filing_recency_days <= 30,
        "has_recent_insider_activity": filing_recency_days is not None and (latest_by_form.get("4") is not None) and ((
            datetime.fromisoformat(as_of.replace("Z", "+00:00")).date() - date.fromisoformat(latest_by_form["4"])
        ).days <= 30),
        "recent_forms": recent_forms,
    }


# ---------------------------------------------------------------------------
# Research brief artifact
# ---------------------------------------------------------------------------

_BRIEF_EVIDENCE_TYPES = ("filing_summary", "financial_snapshot", "valuation_snapshot", "news_context")
_BRIEF_SECTION_NAMES = {"filing_summary": "filings", "financial_snapshot": "financials", "valuation_snapshot": "valuation", "news_context": "news"}


def build_research_brief(
    ticker: str,
    rows: list[dict[str, Any]],
    *,
    as_of: str | None = None,
) -> dict[str, Any]:
    symbol = str(ticker or "").upper().strip()
    ticker_rows = [r for r in rows if str(r.get("ticker") or "").upper() == symbol and str(r.get("source_family") or "") == "finrobot_equity_research"]
    by_type: dict[str, dict[str, Any]] = {}
    for row in ticker_rows:
        et = str(row.get("evidence_type") or "")
        if et in _BRIEF_EVIDENCE_TYPES and et not in by_type:
            by_type[et] = row

    sections: dict[str, Any] = {}
    unresolved_gaps: list[dict[str, Any]] = []
    modules_resolved: list[str] = []
    modules_partial: list[str] = []
    modules_missing: list[str] = []

    for et in _BRIEF_EVIDENCE_TYPES:
        section_name = _BRIEF_SECTION_NAMES[et]
        row = by_type.get(et)
        if row is None:
            sections[section_name] = {"status": "missing", "summary": None, "source_resolution_status": "missing"}
            modules_missing.append(section_name)
            unresolved_gaps.append({"module": section_name, "reason": "no_row_produced", "suggested_fallback": None})
            continue

        resolution = str(row.get("source_resolution_status") or "")
        reason = str(row.get("source_resolution_reason") or "")
        suggested = row.get("suggested_fallback")
        payload = row.get("payload") or {}
        summary = row.get("summary")

        section: dict[str, Any] = {
            "summary": summary,
            "source_resolution_status": resolution,
            "source_resolution_reason": reason,
            "diagnostics": row.get("diagnostics"),
        }

        if et == "valuation_snapshot":
            valuation_data = payload.get("valuation") or {}
            section["valuation_tier"] = valuation_data.get("valuation_tier")
            section["valuation_basis"] = valuation_data.get("valuation_basis")
            section["valuation_quality"] = valuation_data.get("valuation_quality")
            if suggested:
                section["suggested_fallback"] = suggested

        if resolution == "resolved":
            modules_resolved.append(section_name)
        elif resolution in {"partial", "unresolved"}:
            modules_partial.append(section_name)
            if suggested:
                unresolved_gaps.append({"module": section_name, "reason": reason, "suggested_fallback": suggested})
        else:
            modules_missing.append(section_name)
            unresolved_gaps.append({"module": section_name, "reason": reason or "missing_source", "suggested_fallback": suggested})

        sections[section_name] = section

    return {
        "ticker": symbol,
        "as_of": as_of or date.today().isoformat(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "evidence_row_count": len(ticker_rows),
        "sections": sections,
        "unresolved_gaps": unresolved_gaps,
        "diagnostics_summary": {
            "modules_resolved": modules_resolved,
            "modules_partial": modules_partial,
            "modules_missing": modules_missing,
        },
    }


def write_research_briefs(
    rows: list[dict[str, Any]],
    *,
    as_of_date: str,
    output_dir: Path | str,
) -> list[Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    tickers = sorted({
        str(r.get("ticker") or "").upper()
        for r in rows
        if str(r.get("source_family") or "") == "finrobot_equity_research"
        and str(r.get("ticker") or "").upper()
    })
    written: list[Path] = []
    for ticker in tickers:
        brief = build_research_brief(ticker, rows, as_of=as_of_date)
        path = out / f"{ticker}_research_brief.json"
        path.write_text(json.dumps(brief, indent=2, sort_keys=True), encoding="utf-8")
        written.append(path)
    return written
