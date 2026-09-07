from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

LLMCall = Callable[[str, str, int], str | None]


def build_lester_today_report(
    *,
    shadow_report: dict[str, Any] | None,
    v2_compare: dict[str, Any] | None,
    evidence_path: Path,
    llm_call: LLMCall | None = None,
) -> dict[str, Any]:
    """Build an observation-only Lester daily report from current artifacts."""
    shadow_report = shadow_report or {}
    v2_compare = v2_compare or {}
    selector_rows = _selector_rows(shadow_report)
    v2_rows = _v2_rows(v2_compare)
    tickers = _report_tickers(selector_rows, shadow_report, v2_rows)
    evidence = _load_research_evidence(evidence_path, tickers)
    deterministic = _deterministic_summary(shadow_report, v2_compare, selector_rows, v2_rows, evidence)
    llm = _llm_summary(deterministic, llm_call=llm_call)
    return {
        "available": True,
        "status": "ready",
        "contract": "lester_today_report_v0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "observation_only": True,
        "decision_permission": {
            "may_change_signal": False,
            "may_change_sizing": False,
            "may_mutate_account": False,
            "may_route_order": False,
        },
        "source_artifacts": {
            "shadow_run_id": shadow_report.get("run_id") or (shadow_report.get("run_metadata") or {}).get("run_id"),
            "v2_run_id": v2_compare.get("run_id"),
            "research_evidence_path": str(evidence_path),
        },
        "summary": llm.get("summary") or deterministic["summary"],
        "mode": llm.get("mode", "deterministic_fallback"),
        "llm_provider": llm.get("provider", "fallback"),
        "selected": deterministic["selected"],
        "challengers": deterministic["challengers"],
        "blocked": deterministic["blocked"],
        "evidence_notes": deterministic["evidence_notes"],
        "risks": deterministic["risks"],
    }


def _selector_rows(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [row for row in report.get("selector_lock_rows") or [] if isinstance(row, dict)]


def _v2_rows(compare: dict[str, Any]) -> list[dict[str, Any]]:
    return [row for row in compare.get("rows") or [] if isinstance(row, dict)]


def _report_tickers(
    selector_rows: list[dict[str, Any]],
    report: dict[str, Any],
    v2_rows: list[dict[str, Any]],
) -> list[str]:
    tickers: list[str] = []
    for row in selector_rows:
        tickers.append(str(row.get("ticker") or "").upper())
    for row in report.get("recent_signals") or []:
        if isinstance(row, dict):
            tickers.append(str(row.get("ticker") or "").upper())
    for row in v2_rows[:12]:
        tickers.append(str(row.get("ticker") or "").upper())
    return [ticker for ticker in dict.fromkeys(tickers) if ticker]


def _load_research_evidence(path: Path, tickers: list[str]) -> dict[str, list[dict[str, Any]]]:
    wanted = set(tickers)
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if not path.exists():
        return {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        ticker = str(row.get("ticker") or "").upper()
        if ticker in wanted:
            grouped[ticker].append(row)
    return dict(grouped)


def _deterministic_summary(
    report: dict[str, Any],
    v2_compare: dict[str, Any],
    selector_rows: list[dict[str, Any]],
    v2_rows: list[dict[str, Any]],
    evidence: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    v2_by_ticker = {str(row.get("ticker") or "").upper(): row for row in v2_rows}
    selected = [_selected_row(row, v2_by_ticker, evidence) for row in selector_rows]
    challengers = [
        _challenger_row(row, evidence)
        for row in v2_rows
        if row.get("v1_daily_selected") is False
        and row.get("v2_agreement") == "disagree_with_v1"
        and row.get("dominant_side") == "bull"
    ][:5]
    blocked_counts = dict((report.get("blocker_summary") or {}).get("primary_blocker_counts") or {})
    trade_count = int((report.get("run_metadata") or {}).get("paper_trade_count") or 0)
    selected_names = ", ".join(row["ticker"] for row in selected) or "none"
    challenger_names = ", ".join(row["ticker"] for row in challengers[:3]) or "none"
    summary = (
        f"Lester retained {selected_names}. V2 keeps V1 with "
        f"{v2_compare.get('replacement_pair_count', 0)} replacement pairs. "
        f"Best challengers are {challenger_names}. "
        f"Trading state is {report.get('daily_verdict') or 'unknown'} with {trade_count} paper trades."
    )
    return {
        "summary": summary,
        "selected": selected,
        "challengers": challengers,
        "blocked": {
            "daily_verdict": report.get("daily_verdict"),
            "paper_trade_count": trade_count,
            "primary_blocker_counts": blocked_counts,
            "trade_email_notifications": report.get("trade_email_notifications") or [],
        },
        "evidence_notes": _evidence_notes(evidence),
        "risks": _risk_notes(report, v2_rows),
    }


def _selected_row(
    row: dict[str, Any],
    v2_by_ticker: dict[str, dict[str, Any]],
    evidence: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    ticker = str(row.get("ticker") or "").upper()
    v2 = v2_by_ticker.get(ticker, {})
    return {
        "ticker": ticker,
        "selector_lock_rank": row.get("selector_lock_rank"),
        "selector_lock_bucket": row.get("selector_lock_bucket"),
        "v2_agreement": v2.get("v2_agreement"),
        "dominant_side": v2.get("dominant_side"),
        "replacement_verdict": v2.get("replacement_verdict"),
        "setup_family": v2.get("setup_family"),
        "setup_quality_score": v2.get("setup_quality_score"),
        "finrobot": _compact_evidence(evidence.get(ticker, [])),
    }


def _challenger_row(row: dict[str, Any], evidence: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    ticker = str(row.get("ticker") or "").upper()
    return {
        "ticker": ticker,
        "v1_rank": row.get("v1_rank"),
        "setup_family": row.get("setup_family"),
        "setup_quality_score": row.get("setup_quality_score"),
        "v2_agreement": row.get("v2_agreement"),
        "research_support": row.get("research_support"),
        "dominant_side": row.get("dominant_side"),
        "why": row.get("why_disagree") or [],
        "replacement_verdict": row.get("replacement_verdict"),
        "finrobot": _compact_evidence(evidence.get(ticker, [])),
    }


def _compact_evidence(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_type = {str(row.get("evidence_type") or ""): row for row in rows}
    return {
        "row_count": len(rows),
        "financial": (by_type.get("financial_snapshot") or {}).get("summary"),
        "valuation": (by_type.get("valuation_snapshot") or {}).get("summary"),
        "news": (by_type.get("news_context") or {}).get("summary"),
        "filings": (by_type.get("filing_summary") or {}).get("summary"),
    }


def _evidence_notes(evidence: dict[str, list[dict[str, Any]]]) -> list[str]:
    notes: list[str] = []
    for ticker, rows in sorted(evidence.items()):
        compact = _compact_evidence(rows)
        if compact["financial"]:
            notes.append(f"{ticker}: {compact['financial']}")
    return notes[:8]


def _risk_notes(report: dict[str, Any], v2_rows: list[dict[str, Any]]) -> list[str]:
    notes = []
    if report.get("daily_verdict") != "SHADOW_EXECUTED":
        notes.append(f"No execution: latest verdict is {report.get('daily_verdict') or 'unknown'}.")
    abstain = [row.get("ticker") for row in v2_rows if row.get("v2_agreement") == "abstain"]
    if abstain:
        notes.append(f"V2 abstains on {', '.join(str(t) for t in abstain[:5])}; do not treat them as replacement candidates.")
    if v2_rows and all((row.get("replacement_verdict") or "keep_v1") == "keep_v1" for row in v2_rows):
        notes.append("No V2 replacement pair is executable or promotable.")
    return notes


def _llm_summary(deterministic: dict[str, Any], *, llm_call: LLMCall | None) -> dict[str, str]:
    if llm_call is None:
        return {"mode": "deterministic_fallback", "provider": "fallback", "summary": deterministic["summary"]}
    system = (
        "You summarize Lester trading artifacts. Use only supplied JSON. "
        "Do not recommend live orders. State observation-only status and blockers. "
        "Write Simplified Chinese. Do not say holdings, position, buy, sell, or replacement "
        "unless the supplied JSON explicitly reports a paper trade or open shadow position."
    )
    user = (
        "Write a concise Simplified Chinese daily command report with: selected/retained names, challengers, "
        "FinRobot evidence, blockers, and conclusion. Return JSON with key 'summary'.\n"
        + json.dumps(deterministic, ensure_ascii=False, default=str)[:12000]
    )
    raw = llm_call(system, user, 900)
    if not raw:
        return {"mode": "deterministic_fallback", "provider": "fallback", "summary": deterministic["summary"]}
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return {"mode": "llm_text", "provider": "configured", "summary": raw.strip()}
    summary = str(payload.get("summary") or "").strip()
    return {
        "mode": "llm_json" if summary else "deterministic_fallback",
        "provider": "configured" if summary else "fallback",
        "summary": summary or deterministic["summary"],
    }
