from __future__ import annotations

import json
from collections import Counter
from typing import Any


def compare_current_vs_shadow(
    current_scorecard: dict[str, Any],
    shadow_output: dict[str, Any],
    *,
    current_candidates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    current_rows = (
        _normalize_current_candidates(current_candidates)
        if current_candidates is not None
        else _flatten_current_scorecard(current_scorecard)
    )
    shadow_rows = list(shadow_output.get("candidates") or [])

    current_tickers = [row["ticker"] for row in current_rows]
    shadow_tickers = [str(row.get("ticker") or "").upper() for row in shadow_rows if row.get("ticker")]
    current_set = set(current_tickers)
    shadow_set = set(shadow_tickers)
    overlap = current_set & shadow_set

    current_top5 = current_tickers[:5]
    shadow_top5 = shadow_tickers[:5]
    current_top10 = current_tickers[:10]
    shadow_top10 = shadow_tickers[:10]

    return {
        "candidate_overlap_rate": _overlap_rate(current_tickers, shadow_tickers),
        "top5_overlap_rate": _overlap_rate(current_top5, shadow_top5),
        "top10_overlap_rate": _overlap_rate(current_top10, shadow_top10),
        "shadow_only_candidates": sorted(shadow_set - current_set),
        "current_only_candidates": sorted(current_set - shadow_set),
        "score_rank_correlation": _score_rank_correlation(current_rows, shadow_rows),
        "risk_block_delta": _risk_block_delta(current_rows, shadow_rows),
        "execution_status_delta": _execution_status_delta(current_rows, shadow_rows),
        "explanation_completeness_rate": _explanation_completeness_rate(shadow_rows),
        "provenance_completeness_rate": _provenance_completeness_rate(shadow_rows),
    }


def audit_explanation_completeness(shadow_output: dict[str, Any]) -> dict[str, Any]:
    shadow_rows = list(shadow_output.get("candidates") or [])
    missing_by_ticker: dict[str, list[str]] = {}
    section_counts = {"discovery": 0, "context": 0, "unified_score": 0}
    complete_count = 0

    for row in shadow_rows:
        ticker = str(row.get("ticker") or "").upper()
        missing: list[str] = []
        if not bool((row.get("discovery_payload") or {}).get("discovery_reasons")):
            missing.append("discovery")
            section_counts["discovery"] += 1
        context = row.get("context_payload") or {}
        if not bool(context.get("support_reasons") or context.get("opposition_reasons")):
            missing.append("context")
            section_counts["context"] += 1
        if not bool((row.get("unified_score_payload") or {}).get("score_reasons")):
            missing.append("unified_score")
            section_counts["unified_score"] += 1
        if missing:
            missing_by_ticker[ticker] = missing
        else:
            complete_count += 1

    candidate_count = len(shadow_rows)
    return {
        "candidate_count": candidate_count,
        "complete_count": complete_count,
        "completeness_rate": round(complete_count / candidate_count, 4) if candidate_count else 1.0,
        "missing_by_ticker": missing_by_ticker,
        "missing_section_counts": section_counts,
    }


def _flatten_current_scorecard(scorecard: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key in ("s_opportunities", "a_opportunities", "b_opportunities", "c_watch"):
        for row in scorecard.get(key) or []:
            ticker = str(row.get("ticker") or "").upper()
            if not ticker:
                continue
            rows.append(
                {
                    "ticker": ticker,
                    "ranking_score": _float_or_none(row.get("ranking_score")),
                    "grade": row.get("grade"),
                }
            )
    return rows


def _normalize_current_candidates(rows: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for row in rows or []:
        ticker = str(row.get("ticker") or "").upper()
        if not ticker:
            continue
        score_json = row.get("score_json")
        ranking_score = None
        if isinstance(score_json, str):
            try:
                score_json = json.loads(score_json)
            except Exception:
                score_json = None
        if isinstance(score_json, dict):
            ranking_score = _float_or_none(score_json.get("ranking_score"))
        normalized.append(
            {
                "ticker": ticker,
                "ranking_score": ranking_score,
                "grade": row.get("grade"),
            }
        )
    return normalized


def _overlap_rate(left: list[str], right: list[str]) -> float:
    left_set = {str(v).upper() for v in left if str(v).strip()}
    right_set = {str(v).upper() for v in right if str(v).strip()}
    union = left_set | right_set
    if not union:
        return 1.0
    return round(len(left_set & right_set) / len(union), 4)


def _score_rank_correlation(current_rows: list[dict[str, Any]], shadow_rows: list[dict[str, Any]]) -> float | None:
    current_rank = {row["ticker"]: idx + 1 for idx, row in enumerate(current_rows)}
    shadow_rank = {
        str(row.get("ticker") or "").upper(): idx + 1
        for idx, row in enumerate(
            sorted(
                shadow_rows,
                key=lambda row: _float_or_none((row.get("unified_score_payload") or {}).get("ranking_score")) or 0.0,
                reverse=True,
            )
        )
        if row.get("ticker")
    }
    common = [ticker for ticker in current_rank if ticker in shadow_rank]
    n = len(common)
    if n < 2:
        return 1.0 if n == 1 else None
    d2 = sum((current_rank[t] - shadow_rank[t]) ** 2 for t in common)
    rho = 1.0 - (6.0 * d2) / (n * (n * n - 1))
    return round(rho, 4)


def _risk_block_delta(current_rows: list[dict[str, Any]], shadow_rows: list[dict[str, Any]]) -> dict[str, int]:
    current_blocked = 0
    shadow_blocked = sum(
        1
        for row in shadow_rows
        if _is_shadow_risk_blocked(row.get("risk_qualification_payload") or {})
    )
    return {
        "current_blocked": current_blocked,
        "shadow_blocked": shadow_blocked,
        "delta": shadow_blocked - current_blocked,
    }


def _execution_status_delta(current_rows: list[dict[str, Any]], shadow_rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    current_counts = Counter({"ready_now": len(current_rows)}) if current_rows else Counter()
    shadow_counts: Counter[str] = Counter()
    for row in shadow_rows:
        status = str((row.get("execution_qualification_payload") or {}).get("execution_status") or "").strip()
        if status:
            shadow_counts[status] += 1
    return {
        "current": dict(current_counts),
        "shadow": dict(shadow_counts),
    }


def _explanation_completeness_rate(shadow_rows: list[dict[str, Any]]) -> float:
    if not shadow_rows:
        return 1.0
    complete = 0
    for row in shadow_rows:
        discovery_ok = bool((row.get("discovery_payload") or {}).get("discovery_reasons"))
        context = row.get("context_payload") or {}
        context_ok = bool(context.get("support_reasons") or context.get("opposition_reasons"))
        unified_ok = bool((row.get("unified_score_payload") or {}).get("score_reasons"))
        if discovery_ok and context_ok and unified_ok:
            complete += 1
    return round(complete / len(shadow_rows), 4)


def _provenance_completeness_rate(shadow_rows: list[dict[str, Any]]) -> float:
    if not shadow_rows:
        return 1.0
    required_keys = {
        "discovered_by",
        "supported_by",
        "opportunity_score_source",
        "blocked_by",
        "execution_status",
    }
    complete = 0
    for row in shadow_rows:
        provenance = row.get("decision_provenance") or {}
        if not required_keys <= set(provenance):
            continue
        if not provenance.get("discovered_by"):
            continue
        if not provenance.get("supported_by"):
            continue
        if not provenance.get("opportunity_score_source"):
            continue
        if not provenance.get("execution_status"):
            continue
        complete += 1
    return round(complete / len(shadow_rows), 4)


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None


def _is_shadow_risk_blocked(payload: dict[str, Any]) -> bool:
    if bool(payload.get("risk_blocked")):
        return True
    return str(payload.get("risk_verdict") or "").lower() == "blocked"
