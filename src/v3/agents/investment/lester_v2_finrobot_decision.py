from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


V2_FINROBOT_DECISION_SCHEMA = "lester_v2_finrobot_decision_bridge_v0"
SUPPORTED_VALUATION_TIERS = {"mixed", "analyst_target_backed"}
BLOCKING_VALUATION_TIERS = {"weak_coverage", "missing"}
# A brief older than this (vs the run's as_of) is stale evidence: it may neither
# support the paper lane nor hard-block a candidate — only produce neutral_watch
# with explicit stale attribution.
MAX_RESEARCH_BRIEF_AGE_DAYS = 3


def apply_v2_finrobot_decision_bridge(
    candidates: list[dict[str, Any]],
    *,
    research_brief_dir: str | Path,
    as_of: str | None = None,
    mode: str = "paper",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Annotation-only research bridge.

    V2 research verdicts are written as v2_finrobot_* annotation fields only.
    They must never change eligibility, lane attribution, or blockers on the
    V1 control lane (M0 demotion after the 2026-07-01..03 contamination window).
    """
    if mode != "paper":
        raise ValueError(f"Unsupported V2 FinRobot decision bridge mode: {mode}")
    brief_dir = Path(research_brief_dir)
    rows: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    for candidate in candidates:
        row = dict(candidate)
        ticker = str(row.get("ticker") or "").upper().strip()
        brief_path = brief_dir / f"{ticker}_research_brief.json"
        brief = _load_research_brief(brief_path)
        decision = evaluate_finrobot_research_for_paper_decision(
            ticker=ticker,
            research_brief=brief,
            research_brief_path=brief_path,
            as_of=as_of,
        )
        _attach_decision(row, decision)
        rows.append(row)
        decisions.append(decision)
    return rows, _summary(decisions, as_of=as_of, research_brief_dir=brief_dir, mode=mode)


def evaluate_finrobot_research_for_paper_decision(
    *,
    ticker: str,
    research_brief: dict[str, Any] | None,
    research_brief_path: Path,
    as_of: str | None = None,
    max_age_days: int = MAX_RESEARCH_BRIEF_AGE_DAYS,
) -> dict[str, Any]:
    symbol = ticker.upper().strip()
    if not research_brief:
        return _decision(
            symbol,
            paper_decision="block_paper_trade",
            decision_reason="research_brief_missing",
            research_brief_path=research_brief_path,
            reasons=["missing_finrobot_research_brief"],
        )
    brief_as_of = research_brief.get("as_of") or research_brief.get("generated_at")
    brief_age_days = _brief_age_days(brief_as_of, as_of=as_of)
    if brief_age_days is None or brief_age_days > max_age_days:
        return _decision(
            symbol,
            paper_decision="neutral_watch",
            decision_reason="research_brief_stale",
            research_brief_path=research_brief_path,
            brief_as_of=brief_as_of,
            brief_age_days=brief_age_days,
            reasons=[
                f"brief_age_days:{brief_age_days}",
                f"max_age_days:{max_age_days}",
                "stale_brief_may_not_support_or_block",
            ],
        )
    sections = research_brief.get("sections") if isinstance(research_brief.get("sections"), dict) else {}
    valuation = sections.get("valuation") if isinstance(sections.get("valuation"), dict) else {}
    valuation_tier = str(valuation.get("valuation_tier") or "").strip()
    unresolved_gaps = list(research_brief.get("unresolved_gaps") or [])
    missing_sections = [
        section_name
        for section_name in ("filings", "financials", "valuation", "news")
        if not isinstance(sections.get(section_name), dict)
    ]
    reasons: list[str] = []
    if valuation_tier:
        reasons.append(f"valuation_tier:{valuation_tier}")
    if unresolved_gaps:
        reasons.append("research_brief_unresolved_gaps")
    if missing_sections:
        reasons.append("research_brief_missing_sections:" + ",".join(missing_sections))
    if valuation_tier in BLOCKING_VALUATION_TIERS:
        return _decision(
            symbol,
            paper_decision="block_paper_trade",
            decision_reason="weak_or_missing_valuation_basis",
            research_brief_path=research_brief_path,
            valuation_tier=valuation_tier,
            unresolved_gap_count=len(unresolved_gaps),
            brief_as_of=brief_as_of,
            brief_age_days=brief_age_days,
            reasons=reasons,
        )
    if unresolved_gaps:
        return _decision(
            symbol,
            paper_decision="block_paper_trade",
            decision_reason="research_brief_has_unresolved_gaps",
            research_brief_path=research_brief_path,
            valuation_tier=valuation_tier,
            unresolved_gap_count=len(unresolved_gaps),
            brief_as_of=brief_as_of,
            brief_age_days=brief_age_days,
            reasons=reasons,
        )
    if valuation_tier in SUPPORTED_VALUATION_TIERS and not missing_sections:
        return _decision(
            symbol,
            paper_decision="support_paper_trade",
            decision_reason="finrobot_research_supported",
            research_brief_path=research_brief_path,
            valuation_tier=valuation_tier,
            brief_as_of=brief_as_of,
            brief_age_days=brief_age_days,
            reasons=reasons or ["finrobot_research_supported"],
        )
    return _decision(
        symbol,
        paper_decision="neutral_watch",
        decision_reason="finrobot_research_not_decisive",
        research_brief_path=research_brief_path,
        valuation_tier=valuation_tier or None,
        unresolved_gap_count=len(unresolved_gaps),
        brief_as_of=brief_as_of,
        brief_age_days=brief_age_days,
        reasons=reasons or ["finrobot_research_not_decisive"],
    )


def _brief_age_days(brief_as_of: Any, *, as_of: str | None) -> int | None:
    brief_date = _parse_iso_date(brief_as_of)
    if brief_date is None:
        return None
    run_date = _parse_iso_date(as_of) or datetime.now(timezone.utc).date()
    return (run_date - brief_date).days


def _parse_iso_date(value: Any):
    if not value:
        return None
    text = str(value).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        return None


def _load_research_brief(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return None


def _decision(
    ticker: str,
    *,
    paper_decision: str,
    decision_reason: str,
    research_brief_path: Path,
    valuation_tier: str | None = None,
    unresolved_gap_count: int = 0,
    brief_as_of: Any = None,
    brief_age_days: int | None = None,
    reasons: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": V2_FINROBOT_DECISION_SCHEMA,
        "ticker": ticker,
        "layer": "lester_v2_finrobot",
        "paper_decision": paper_decision,
        "decision_reason": decision_reason,
        "valuation_tier": valuation_tier,
        "unresolved_gap_count": unresolved_gap_count,
        "brief_as_of": brief_as_of,
        "brief_age_days": brief_age_days,
        "reasons": reasons or [],
        "research_brief_path": str(research_brief_path),
        "decision_permission": {
            "may_change_signal": False,
            "may_change_sizing": False,
            "may_route_order": False,
            "may_mutate_account": False,
            "may_create_paper_trade": False,
        },
    }


def _attach_decision(row: dict[str, Any], decision: dict[str, Any]) -> None:
    row["v2_decision_layer"] = decision["layer"]
    row["v2_finrobot_bridge_enabled"] = True
    row["v2_finrobot_decision"] = decision["paper_decision"]
    row["v2_finrobot_decision_reason"] = decision["decision_reason"]
    row["v2_finrobot_reasons"] = list(decision.get("reasons") or [])
    row["v2_finrobot_research_brief_path"] = decision["research_brief_path"]
    row["v2_finrobot_valuation_tier"] = decision.get("valuation_tier")
    row["v2_finrobot_unresolved_gap_count"] = int(decision.get("unresolved_gap_count") or 0)


def _summary(
    decisions: list[dict[str, Any]],
    *,
    as_of: str | None,
    research_brief_dir: Path,
    mode: str,
) -> dict[str, Any]:
    counts = Counter(str(decision.get("paper_decision") or "") for decision in decisions)
    reason_counts = Counter(str(decision.get("decision_reason") or "") for decision in decisions)
    return {
        "schema_version": V2_FINROBOT_DECISION_SCHEMA,
        "mode": mode,
        "as_of": as_of or datetime.now(timezone.utc).isoformat(),
        "research_brief_dir": str(research_brief_dir),
        "candidate_count": len(decisions),
        "decision_counts": dict(sorted(counts.items())),
        "decision_reason_counts": dict(sorted(reason_counts.items())),
        "v2_decision_chain_enabled": True,
        "annotation_only": True,
        "decision_permission": {
            "may_change_signal": False,
            "may_change_sizing": False,
            "may_route_order": False,
            "may_mutate_account": False,
        },
        "decisions": decisions,
    }
