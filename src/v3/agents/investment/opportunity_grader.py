from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

_log = logging.getLogger(__name__)

from v3.agents.investment.market_regime import RISK_OFF, RISK_ON
from v3.agents.investment.opportunity_evidence import CandidateSource, OpportunityEvidence
from v3.agents.investment.portfolio_sleeves import SleeveAssignment, assign_sleeve
from v3.agents.investment.factor_registry import (
    OPPORTUNITY_RANKING_WEIGHTS,
    opportunity_factors_from_evidence,
    score_factors,
)

GRADE_S = "S"
GRADE_A = "A"
GRADE_B = "B"
GRADE_C = "C"

_GRADE_TARGET_PCT: dict[str, float] = {
    GRADE_S: 0.10,    # upper bound for strong deployments
    GRADE_A: 0.075,   # midpoint of 5-10%
    GRADE_B: 0.02,    # upper bound for probe band
    GRADE_C: 0.00,
}
_GRADE_TARGET_PCT_BAND: dict[str, tuple[float, float]] = {
    GRADE_S: (0.06, 0.10),   # keep S within 6%-10%
    GRADE_A: (0.05, 0.075),  # keep A within 5%-7.5%
    GRADE_B: (0.01, 0.02),   # keep B within 1%-2%
}
_GRADE_BAND_SCORE: dict[str, tuple[float, float]] = {
    GRADE_S: (65.0, 95.0),
    GRADE_A: (58.0, 90.0),
    GRADE_B: (55.0, 78.0),
}

_ACTION: dict[str, str] = {
    GRADE_S: "deploy",
    GRADE_A: "deploy",
    GRADE_B: "probe",
    GRADE_C: "watch",
}

_OPENING_WINDOW = "opening_window"
_EXECUTABLE_SESSIONS = {"regular_intraday"}
_CATALYST_THRESHOLD_A = 40.0   # catalyst_score >= this for A
_CATALYST_THRESHOLD_S = 60.0   # catalyst_score >= this for S
_ALPHA_B_THRESHOLD = 60.0      # alpha_score >= this for B
_RS_TOP_5_B_THRESHOLD = 5
_RS_TOP_10_A_THRESHOLD = 10
_STRONG_SECTOR_FLOW_B_PROBE = 60.0  # sector_flow_score >= this qualifies a constructive B for small probe
_A_RS_CATALYST_SCORE_THRESHOLD = 60.0
_B_SCORE_THRESHOLD = 55.0
_MAX_LOSS_PCT = 0.005           # 0.5% account max loss per trade
_RISK_OFF_MAX_PROBE_PCT = 0.005
_MAX_VISIBLE_S = 1
_MAX_VISIBLE_A = 3
_MAX_VISIBLE_B = 5
_MAX_VISIBLE_C = 10
_MULTI_PROBE_SOURCES = {
    "alpha_radar",
    "world_model",
    "sympathy",
    "theme_event",
    "market_mover",
    "obscure_breakout",
}

_RISK_OFF_DEFENSE_BONUS = 15.0
_RISK_OFF_AI_PENALTY = 15.0
_AI_LIKE_SECTORS = {
    "AI Growth",
    "Software",
    "Semis",
    "AdTech",
    "Fintech",
}
_AI_LIKE_SECTORS_NORMALIZED = {sector.lower() for sector in _AI_LIKE_SECTORS}


@dataclass
class GradedOpportunity:
    ticker: str
    grade: str
    action: str                    # deploy | probe | watch | avoid
    sleeve: str
    target_position_pct: float
    max_loss_pct: float            # always 0.005; reference for stop sizing

    rs_rank: int | None
    rs_class: str
    alpha_score: float | None
    alpha_fallback_score: float | None
    catalyst_score: float
    liquidity_score: float
    sector: str | None
    industry: str | None
    classification_source: str | None
    classification_confidence: float | None
    classification_review_needed: bool
    sector_flow_score: float | None
    sector_relative_strength: float | None
    industry_relative_strength: float | None
    adjusted_rs_score: float | None
    rs_delta_1d: int | None
    rs_delta_3d: int | None
    rs_delta_5d: int | None
    ranking_score: float
    factor_contribution: dict[str, float]
    thesis_score: float | None
    thesis_confidence: float | None
    thesis_recommendation: str | None
    thesis_eps_growth_ttm: float | None

    sources: list[CandidateSource]
    event_ids: list[str]
    rules_fired: list[str]

    why: list[str]
    rank_reason: list[str]
    why_not_higher: str
    missing_evidence: list[str]
    contra_evidence: list[str]


@dataclass
class OpportunityScorecard:
    as_of: str
    generated_at: str
    account_value: float
    market_regime: str
    session_state: str

    day_verdict: str                   # S_opportunity | A_opportunity | B_only | watch_day
    top_action: GradedOpportunity | None

    s_opportunities: list[GradedOpportunity]
    a_opportunities: list[GradedOpportunity]
    b_opportunities: list[GradedOpportunity]
    c_watch: list[GradedOpportunity]

    full_candidate_count: int
    selected_count: int
    rejected_count: int
    universe_sources: dict[str, int]   # source_name -> ticker count
    rs_ranking: list[dict[str, Any]]
    rules_fired: list[str]
    capital_mode: str = "normal"
    max_probe_size_pct: float = _GRADE_TARGET_PCT[GRADE_B]
    sector_flow: dict[str, Any] | None = None
    rotation_report: dict[str, Any] | None = None
    portfolio_actions: list[dict[str, Any]] | None = None
    holding_decisions: list[dict[str, Any]] | None = None
    cash_available: float = 0.0
    # Every graded ticker, before the S/A/B/C_watch display caps truncate them.
    # Persistence (OpportunityScorecardStore.save) uses this so a pool ticker
    # that was graded but didn't make today's visible top-19 still gets a
    # fresh candidate snapshot row.
    all_graded: list[GradedOpportunity] = field(default_factory=list)


class OpportunityGrader:
    """Pure-logic synthesis layer. No I/O — all evidence passed in by caller."""

    def grade(
        self,
        evidence_records: list[OpportunityEvidence],
        account_context: dict[str, Any],
    ) -> OpportunityScorecard:
        account_value = float(account_context.get("account_value", 45_000.0))
        cash_available = float(account_context.get("cash_available", 0.0) or 0.0)
        as_of = account_context.get("as_of") or datetime.now(timezone.utc).date().isoformat()
        generated_at = datetime.now(timezone.utc).isoformat()

        scorecard_rules: list[str] = []
        market_regime = evidence_records[0].market_regime if evidence_records else "Neutral"
        session_state = (
            evidence_records[0].session_state if evidence_records else "regular_intraday"
        )

        if session_state == _OPENING_WINDOW:
            scorecard_rules.append("opening_window_gate")
        capital_mode = "capital_preservation" if market_regime == RISK_OFF else "normal"
        max_probe_size_pct = (
            _RISK_OFF_MAX_PROBE_PCT if capital_mode == "capital_preservation"
            else _GRADE_TARGET_PCT[GRADE_B]
        )
        if capital_mode == "capital_preservation":
            scorecard_rules.append("capital_preservation_mode")

        s_opps: list[GradedOpportunity] = []
        a_opps: list[GradedOpportunity] = []
        b_opps: list[GradedOpportunity] = []
        c_watch: list[GradedOpportunity] = []

        for ev in evidence_records:
            opp = _grade_one(ev, scorecard_rules, account_value)
            if opp.grade == GRADE_S:
                s_opps.append(opp)
            elif opp.grade == GRADE_A:
                a_opps.append(opp)
            elif opp.grade == GRADE_B:
                b_opps.append(opp)
            else:
                c_watch.append(opp)

        s_opps = _rank_opportunities(s_opps)
        a_opps = _rank_opportunities(a_opps)
        b_opps = _rank_opportunities(b_opps)
        c_watch = _rank_opportunities(c_watch)
        all_graded = s_opps + a_opps + b_opps + c_watch

        s_opps = s_opps[:_MAX_VISIBLE_S]
        a_opps = a_opps[:_MAX_VISIBLE_A]
        b_opps = b_opps[:_MAX_VISIBLE_B]
        c_watch = c_watch[:_MAX_VISIBLE_C]

        selected = s_opps + a_opps + b_opps
        rs_ranking = _build_rs_ranking(evidence_records)
        universe_sources = _tally_sources(evidence_records)
        sector_flow = _build_sector_flow(evidence_records)
        rotation_report = _build_rotation_report(sector_flow)
        holding_decisions = _build_holding_decisions(evidence_records)
        portfolio_actions = _build_portfolio_actions(
            selected,
            holding_decisions,
            rotation_report,
            sector_flow,
            account_value=account_value,
            cash_available=cash_available,
            capital_mode=capital_mode,
        )
        day_verdict = _derive_verdict(s_opps, a_opps, b_opps)
        top_action: GradedOpportunity | None = (s_opps or a_opps or b_opps or [None])[0]

        return OpportunityScorecard(
            as_of=as_of,
            generated_at=generated_at,
            account_value=account_value,
            market_regime=market_regime,
            session_state=session_state,
            day_verdict=day_verdict,
            top_action=top_action,
            s_opportunities=s_opps,
            a_opportunities=a_opps,
            b_opportunities=b_opps,
            c_watch=c_watch,
            full_candidate_count=len(evidence_records),
            selected_count=len(selected),
            # Rejected means not surfaced as S/A/B today; C is only a visible slice.
            rejected_count=max(0, len(evidence_records) - len(selected)),
            universe_sources=universe_sources,
            rs_ranking=rs_ranking,
            rules_fired=list(dict.fromkeys(scorecard_rules)),
            capital_mode=capital_mode,
            max_probe_size_pct=max_probe_size_pct,
            sector_flow=sector_flow,
            rotation_report=rotation_report,
            portfolio_actions=portfolio_actions,
            holding_decisions=holding_decisions,
            cash_available=round(cash_available, 2),
            all_graded=all_graded,
        )


# ── internal helpers ──────────────────────────────────────────────────────────

def _grade_one(
    ev: OpportunityEvidence,
    scorecard_rules: list[str],
    account_value: float,
) -> GradedOpportunity:
    rules_fired: list[str] = []
    missing: list[str] = []
    contra: list[str] = []

    sleeve_asgn = assign_sleeve(
        ev.ticker,
        portfolio_role=ev.portfolio_role,
        avg_dollar_volume=ev.avg_dollar_volume,
    )

    # Probe-lab tickers are capped at B regardless of other signals.
    # They haven't been tested at size and lack the track record for full deployment.
    probe_grade_cap = sleeve_asgn.sleeve == "probe_lab"

    is_strong_rs = ev.rs_class in ("strong", "protected")
    is_top_rank = ev.rs_rank is not None and ev.rs_rank <= 2
    is_rs_top_5 = ev.rs_rank is not None and ev.rs_rank <= _RS_TOP_5_B_THRESHOLD
    is_rs_top_10 = ev.rs_rank is not None and ev.rs_rank <= _RS_TOP_10_A_THRESHOLD
    is_executable = ev.session_state in _EXECUTABLE_SESSIONS
    has_stop = ev.stop_price is not None and ev.entry_price is not None
    has_good_catalyst = ev.catalyst_score >= _CATALYST_THRESHOLD_S
    opportunity_score, factor_contribution = _opportunity_score(ev)
    if not has_stop:
        missing.append("stop_price required for deployable grade")
    if ev.rs_rank is None:
        missing.append("rs_rank unavailable")
    if ev.alpha_score is None and ev.alpha_fallback_score is None:
        missing.append("alpha_score unavailable")

    # ── S grade ───────────────────────────────────────────────────────────
    s_ok = (
        not probe_grade_cap
        and ev.market_regime == RISK_ON
        and is_strong_rs
        and is_top_rank
        and has_good_catalyst
        and ev.entry_state in ("confirmed", "scale")
        and has_stop
        and ev.liquidity_score >= 50.0
    )
    if s_ok:
        return _build_opp(
            ev, GRADE_S, sleeve_asgn, rules_fired, missing, contra,
            account_value=account_value,
            why=[
                f"RS rank #{ev.rs_rank} — top-tier relative strength",
                f"Strong catalyst: {ev.catalyst_type} (score {ev.catalyst_score:.0f})",
                f"Market regime: {ev.market_regime}",
            ],
            why_not_higher="All S conditions met",
            ranking_score=opportunity_score,
            factor_contribution=factor_contribution,
        )

    # ── A grade ───────────────────────────────────────────────────────────
    classic_a_setup = (
        is_strong_rs
        and (ev.planner_label == "long_candidate" or ev.entry_state == "confirmed")
        and has_stop
        and is_executable
    )
    rs_catalyst_a_setup = (
        is_rs_top_10
        and is_strong_rs
        and ev.catalyst_score >= _CATALYST_THRESHOLD_A
        and opportunity_score >= _A_RS_CATALYST_SCORE_THRESHOLD
        and has_stop
    )
    a_ok = (
        not probe_grade_cap
        and ev.market_regime in (RISK_ON, "Neutral")
        and ev.market_regime != RISK_OFF
        and (classic_a_setup or rs_catalyst_a_setup)
    )
    if a_ok:
        not_s: list[str] = []
        if not is_top_rank:
            not_s.append(f"RS rank #{ev.rs_rank} (need <=2 for S)")
        if not has_good_catalyst:
            not_s.append(
                f"catalyst {ev.catalyst_score:.0f} (need >{_CATALYST_THRESHOLD_S:.0f} for S)"
            )
        if ev.entry_state not in ("confirmed", "scale"):
            not_s.append(f"entry_state {ev.entry_state!r}")
        return _build_opp(
            ev, GRADE_A, sleeve_asgn, rules_fired, missing, contra,
            account_value=account_value,
            why=[
                f"Opportunity score: {opportunity_score:.0f}",
                f"RS class: {ev.rs_class}",
                f"Setup: {ev.planner_label} / {ev.entry_state}",
                f"Market: {ev.market_regime}",
            ],
            why_not_higher=" / ".join(not_s) or "Needs all S conditions",
            ranking_score=opportunity_score,
            factor_contribution=factor_contribution,
        )

    # ── Rule 1: opening_window caps A->B (S bypasses this path) ──────────
    if (
        ev.session_state == _OPENING_WINDOW
        and ev.market_regime in (RISK_ON, "Neutral")
        and is_strong_rs
        and (ev.planner_label == "long_candidate" or ev.entry_state in ("confirmed", "scale"))
        and has_stop
    ):
        rules_fired.append("opening_window_gate")
        return _build_opp(
            ev, GRADE_B, sleeve_asgn, rules_fired, missing, contra,
            account_value=account_value,
            why=[f"RS class: {ev.rs_class}", "Opening window — confirm after 10:00 ET"],
            why_not_higher="opening_window_gate: upgrade to A after 10:00",
            ranking_score=opportunity_score,
            factor_contribution=factor_contribution,
        )

    # ── B grade ───────────────────────────────────────────────────────────
    effective_alpha = _effective_alpha(ev)
    is_alpha_b = effective_alpha >= _ALPHA_B_THRESHOLD
    is_probe_entry = ev.entry_state == "probe"
    is_invalid_entry = ev.entry_state == "invalid"
    is_multi_probe_breakout = _is_multi_probe_breakout(ev)
    is_rs_b = is_rs_top_5 and is_strong_rs
    is_score_b = opportunity_score >= _B_SCORE_THRESHOLD and is_strong_rs
    b_ok = (
        ((is_alpha_b or is_probe_entry) and not is_invalid_entry and has_stop)
        or is_multi_probe_breakout
        or is_rs_b
        or is_score_b
    )

    if b_ok:
        why: list[str] = []
        why.append(f"Opportunity score: {opportunity_score:.0f}")
        if is_rs_b:
            why.append(f"RS rank #{ev.rs_rank} — automatic B candidate")
        if is_score_b and not is_rs_b:
            why.append(f"Weighted RS-led score >= {_B_SCORE_THRESHOLD:.0f}")
        if is_alpha_b:
            why.append(f"Alpha score {effective_alpha:.0f} >= {_ALPHA_B_THRESHOLD:.0f}")
            if ev.alpha_score is None and ev.alpha_fallback_score is not None:
                rules_fired.append("alpha_fallback")
        if is_probe_entry:
            why.append("Entry state: probe — monitoring for confirmation")
        if is_multi_probe_breakout:
            why.append("Small-name breakout detected by multiple independent probes")
        not_a: list[str] = []
        if is_invalid_entry:
            not_a.append(f"entry_state {ev.entry_state!r}")
        if not has_stop:
            not_a.append("stop unavailable")
        if not is_strong_rs:
            not_a.append(f"RS class {ev.rs_class!r} not strong")
        if ev.market_regime == RISK_OFF:
            not_a.append("market Risk Off")
        if not is_executable:
            not_a.append(f"session {ev.session_state!r} not executable")
        return _build_opp(
            ev, GRADE_B, sleeve_asgn, rules_fired, missing, contra,
            account_value=account_value,
            why=why or [f"Catalyst: {ev.catalyst_type}"],
            why_not_higher=" / ".join(not_a) or "Upgrade requires RS + stop + session",
            ranking_score=opportunity_score,
            factor_contribution=factor_contribution,
        )

    # ── C grade (default) ─────────────────────────────────────────────────
    not_b: list[str] = []
    if not is_rs_top_5:
        not_b.append(f"RS rank #{ev.rs_rank} outside top {_RS_TOP_5_B_THRESHOLD}")
    if not is_score_b:
        not_b.append(f"opportunity score {opportunity_score:.0f} < {_B_SCORE_THRESHOLD:.0f}")
    if ev.entry_state not in ("probe", "constructive", "confirmed", "scale"):
        not_b.append(f"entry_state {ev.entry_state!r}")
    return _build_opp(
        ev, GRADE_C, sleeve_asgn, rules_fired, missing, contra,
        account_value=account_value,
        why=[
            f"Opportunity score: {opportunity_score:.0f}",
            f"RS class: {ev.rs_class}",
            f"Market: {ev.market_regime}",
        ],
        why_not_higher=(
            " / ".join(not_b) or "Needs stronger RS, catalyst, or probe evidence"
        ),
        ranking_score=opportunity_score,
        factor_contribution=factor_contribution,
    )


def _build_opp(
    ev: OpportunityEvidence,
    grade: str,
    sleeve_asgn: SleeveAssignment,
    rules_fired: list[str],
    missing: list[str],
    contra: list[str],
    *,
    account_value: float,
    why: list[str],
    why_not_higher: str,
    ranking_score: float,
    factor_contribution: dict[str, float],
) -> GradedOpportunity:
    raw_pct = _resolve_target_position_pct(ev, grade, ranking_score)
    if ev.market_regime == RISK_OFF and grade == GRADE_B:
        raw_pct = min(raw_pct, _RISK_OFF_MAX_PROBE_PCT)
    target_pct = min(raw_pct, sleeve_asgn.max_single_position_pct)
    target_pct = min(target_pct, _loss_limited_pct(ev, account_value))
    why_with_rank = list(why)
    for reason in ev.rank_reason:
        if reason not in why_with_rank:
            why_with_rank.append(reason)
    return GradedOpportunity(
        ticker=ev.ticker,
        grade=grade,
        action=_action_for(grade, ev),
        sleeve=sleeve_asgn.sleeve,
        target_position_pct=target_pct,
        max_loss_pct=_MAX_LOSS_PCT,
        rs_rank=ev.rs_rank,
        rs_class=ev.rs_class,
        alpha_score=ev.alpha_score,
        alpha_fallback_score=ev.alpha_fallback_score,
        catalyst_score=ev.catalyst_score,
        liquidity_score=ev.liquidity_score,
        sector=ev.sector,
        industry=ev.industry,
        classification_source=ev.classification_source,
        classification_confidence=ev.classification_confidence,
        classification_review_needed=ev.classification_review_needed,
        sector_flow_score=ev.sector_flow_score,
        sector_relative_strength=ev.sector_relative_strength,
        industry_relative_strength=ev.industry_relative_strength,
        adjusted_rs_score=ev.adjusted_rs_score,
        rs_delta_1d=ev.rs_delta_1d,
        rs_delta_3d=ev.rs_delta_3d,
        rs_delta_5d=ev.rs_delta_5d,
        thesis_score=ev.thesis_score,
        thesis_confidence=ev.thesis_confidence,
        thesis_recommendation=ev.thesis_recommendation,
        thesis_eps_growth_ttm=ev.thesis_eps_growth_ttm,
        ranking_score=round(ranking_score, 2),
        factor_contribution=factor_contribution,
        sources=list(ev.sources),
        event_ids=list(ev.event_ids),
        rules_fired=rules_fired,
        why=why_with_rank,
        rank_reason=list(ev.rank_reason),
        why_not_higher=why_not_higher,
        missing_evidence=missing,
        contra_evidence=contra,
    )


def _action_for(grade: str, ev: OpportunityEvidence) -> str:
    if grade == GRADE_C:
        return "watch"
    has_stop = ev.stop_price is not None and ev.entry_price is not None
    is_executable = ev.session_state in _EXECUTABLE_SESSIONS
    if grade in {GRADE_S, GRADE_A}:
        if has_stop and is_executable and ev.entry_state in {"confirmed", "scale"}:
            return "deploy"
        return "watch"
    if grade == GRADE_B:
        if has_stop and is_executable and ev.entry_state != "invalid":
            return "probe"
        # Constructive B small-probe: RS Top 5 + Constructive + Strong Sector Flow
        # qualifies for deployment even without a confirmed stop or live session.
        # Invalid entry state is excluded — those remain Watch.
        if (
            ev.entry_state == "constructive"
            and ev.rs_rank is not None
            and ev.rs_rank <= _RS_TOP_5_B_THRESHOLD
            and ev.sector_flow_score is not None
            and ev.sector_flow_score >= _STRONG_SECTOR_FLOW_B_PROBE
        ):
            return "probe"
        return "watch"
    return _ACTION[grade]


def _resolve_target_position_pct(
    ev: OpportunityEvidence,
    grade: str,
    opportunity_score: float,
) -> float:
    lo, hi = _GRADE_TARGET_PCT_BAND.get(
        grade,
        (_GRADE_TARGET_PCT.get(grade, 0.0), _GRADE_TARGET_PCT.get(grade, 0.0)),
    )
    score_lo, score_hi = _GRADE_BAND_SCORE.get(grade, (0.0, 100.0))
    score = max(0.0, min(100.0, float(opportunity_score)))

    if score_hi <= score_lo:
        budget = hi
    elif score <= score_lo:
        budget = lo
    elif score >= score_hi:
        budget = hi
    else:
        budget = lo + (hi - lo) * (score - score_lo) / (score_hi - score_lo)

    if grade == GRADE_S and ev.entry_state == "probe":
        budget = lo

    if grade == GRADE_A and ev.entry_state == "constructive":
        budget *= 0.80
    if grade == GRADE_B and ev.entry_state in {"constructive", "invalid"}:
        budget *= 0.80

    return min(max(budget, 0.0), hi)


def _risk_off_rotation_adjustment(ev: OpportunityEvidence) -> float:
    if ev.market_regime != RISK_OFF:
        return 0.0
    sector = str(ev.sector or "").strip().lower()
    if sector == "defense":
        return _RISK_OFF_DEFENSE_BONUS + _defense_flow_boost(ev)
    if sector in _AI_LIKE_SECTORS_NORMALIZED:
        return -_RISK_OFF_AI_PENALTY + _non_defense_flow_penalty(ev)
    if ev.sector_flow_score is not None:
        return _non_defense_flow_penalty(ev)
    return 0.0


def _defense_flow_boost(ev: OpportunityEvidence) -> float:
    flow = _safe_float(ev.sector_flow_score)
    if flow is None:
        return 0.0
    if flow >= 65.0:
        return 2.0
    if flow <= 40.0:
        return -3.0
    return 0.0


def _non_defense_flow_penalty(ev: OpportunityEvidence) -> float:
    flow = _safe_float(ev.sector_flow_score)
    if flow is None:
        return 0.0
    if flow <= 35.0:
        return -10.0
    if flow <= 45.0:
        return -6.0
    if flow >= 75.0:
        return 3.0
    return 0.0


def _thesis_adjustment(ev: OpportunityEvidence) -> float:
    adjustment = 0.0
    if ev.thesis_score is not None:
        adjustment += (max(0.0, min(100.0, ev.thesis_score)) - 50.0) * 0.15
    if ev.thesis_confidence is not None:
        adjustment -= max(0.0, 0.6 - max(0.0, min(1.0, ev.thesis_confidence))) * 12.0
    if ev.thesis_eps_growth_ttm is not None:
        adjustment += _thesis_quality_penalty(ev.thesis_eps_growth_ttm)
    return adjustment


def _thesis_quality_penalty(eps_growth_ttm: float) -> float:
    if eps_growth_ttm <= -600:
        return -35.0
    if eps_growth_ttm <= -300:
        return -24.0
    if eps_growth_ttm <= -150:
        return -14.0
    if eps_growth_ttm <= -75:
        return -8.0
    if eps_growth_ttm < 0:
        return -3.0
    return 0.0


def _safe_float(value: object) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _opportunity_score(ev: OpportunityEvidence) -> tuple[float, dict[str, float]]:
    factor_values = opportunity_factors_from_evidence(ev)
    score, factor_contribution = score_factors(factor_values, OPPORTUNITY_RANKING_WEIGHTS)

    if not factor_contribution:
        _log.warning("score_factors returned empty contribution for %s; scoring as 0", ev.ticker)
        return 0.0, {}

    score = float(score)
    score += _risk_off_rotation_adjustment(ev)
    score += _thesis_adjustment(ev)
    score = max(0.0, min(100.0, score))

    if ev.thesis_score is not None:
        factor_contribution["thesis_score"] = round((ev.thesis_score - 50.0) * 0.15, 2)
    if ev.thesis_eps_growth_ttm is not None:
        factor_contribution["thesis_quality_penalty"] = round(
            _thesis_quality_penalty(ev.thesis_eps_growth_ttm), 2
        )
    if ev.market_regime == RISK_OFF:
        factor_contribution["risk_off_rotation_bias"] = round(
            _risk_off_rotation_adjustment(ev), 2
        )

    return score, factor_contribution


def _rs_component(ev: OpportunityEvidence) -> float:
    if ev.adjusted_rs_score is not None:
        return max(0.0, min(100.0, ev.adjusted_rs_score))
    if ev.rs_score is not None:
        return max(0.0, min(100.0, ev.rs_score))
    if ev.rs_rank is None:
        return 50.0
    if ev.rs_rank <= 5:
        return 90.0
    if ev.rs_rank <= 10:
        return 80.0
    if ev.rs_rank <= 20:
        return 65.0
    if ev.rs_rank <= 35:
        return 50.0
    return 35.0


def _rank_opportunities(opps: list[GradedOpportunity]) -> list[GradedOpportunity]:
    return sorted(
        opps,
        key=lambda opp: (
            _opportunity_score_from_graded(opp),
            opp.sector_flow_score if opp.sector_flow_score is not None else 50.0,
            opp.sector_relative_strength if opp.sector_relative_strength is not None else 0.0,
            opp.rs_delta_1d or 0,
            -(opp.rs_rank or 9999),
            opp.liquidity_score,
        ),
        reverse=True,
    )


def _opportunity_score_from_graded(opp: GradedOpportunity) -> float:
    return opp.ranking_score if opp.ranking_score is not None else 0.0


def _effective_alpha(ev: OpportunityEvidence) -> float:
    if ev.alpha_score is not None:
        return max(0.0, min(100.0, ev.alpha_score))
    if ev.alpha_fallback_score is not None:
        return max(0.0, min(100.0, ev.alpha_fallback_score))
    return 50.0


def _is_multi_probe_breakout(ev: OpportunityEvidence) -> bool:
    source_names = {src.source for src in ev.sources}
    independent_hits = len(source_names & _MULTI_PROBE_SOURCES)
    trend_turning = (
        ev.rs_class in {"neutral", "strong", "protected"}
        and ((ev.trend_1w_pct or 0.0) > 0.0 or (ev.trend_1m_pct or 0.0) > 0.0)
    )
    fresh_catalyst = (
        ev.catalyst_score >= _CATALYST_THRESHOLD_A
        and (
            ev.catalyst_freshness_hours is None
            or ev.catalyst_freshness_hours <= 72.0
        )
    )
    liquid_enough = ev.liquidity_score >= 45.0 and (
        ev.avg_dollar_volume is None or ev.avg_dollar_volume >= 5_000_000
    )
    has_definable_stop = ev.entry_price is not None and ev.stop_price is not None
    return (
        ev.portfolio_role == "new_candidate"
        and independent_hits >= 2
        and fresh_catalyst
        and trend_turning
        and liquid_enough
        and has_definable_stop
    )


def _loss_limited_pct(ev: OpportunityEvidence, account_value: float) -> float:
    if ev.entry_price is None or ev.stop_price is None:
        return 0.0
    if ev.entry_price <= 0 or ev.stop_price <= 0 or account_value <= 0:
        return 0.0
    stop_distance = abs(ev.entry_price - ev.stop_price)
    if stop_distance <= 0:
        return 0.0
    max_loss_usd = account_value * _MAX_LOSS_PCT
    max_shares_by_loss = max_loss_usd / stop_distance
    max_position_by_loss = max_shares_by_loss * ev.entry_price
    return max(0.0, max_position_by_loss / account_value)


def _derive_verdict(
    s: list[GradedOpportunity],
    a: list[GradedOpportunity],
    b: list[GradedOpportunity],
) -> str:
    if s:
        return "S_opportunity"
    if a:
        return "A_opportunity"
    if b:
        return "B_only"
    return "watch_day"


def _build_rs_ranking(records: list[OpportunityEvidence]) -> list[dict[str, Any]]:
    ranked = sorted(
        [r for r in records if r.rs_rank is not None],
        key=lambda r: r.rs_rank,  # type: ignore[arg-type]
    )
    return [
        {
            "rank": r.rs_rank,
            "ticker": r.ticker,
            "rs_class": r.rs_class,
            "rs_score": r.rs_score,
            "adjusted_rs_score": r.adjusted_rs_score,
            "sector": r.sector,
            "industry": r.industry,
            "classification_source": r.classification_source,
            "classification_confidence": r.classification_confidence,
            "classification_review_needed": r.classification_review_needed,
            "sector_relative_strength": r.sector_relative_strength,
            "industry_relative_strength": r.industry_relative_strength,
            "sector_flow_score": r.sector_flow_score,
            "rs_delta_1d": r.rs_delta_1d,
            "rs_delta_3d": r.rs_delta_3d,
            "rs_delta_5d": r.rs_delta_5d,
        }
        for r in ranked
    ]


def _build_sector_flow(records: list[OpportunityEvidence]) -> dict[str, Any]:
    sectors: dict[str, list[OpportunityEvidence]] = {}
    for ev in records:
        if ev.sector:
            sectors.setdefault(ev.sector, []).append(ev)
    result: dict[str, Any] = {}
    for sector, rows in sorted(sectors.items()):
        flow_scores = [r.sector_flow_score for r in rows if r.sector_flow_score is not None]
        adjusted_scores = [r.adjusted_rs_score for r in rows if r.adjusted_rs_score is not None]
        trend_scores = [_trend_score(r.trend_1w_pct) for r in rows]
        breadth_rows = [r for r in rows if r.trend_1w_pct is not None]
        positive_breadth = (
            None if not breadth_rows
            else round(
                100.0
                * sum(1 for r in breadth_rows if (r.trend_1w_pct or 0.0) > 0.0)
                / len(breadth_rows),
                2,
            )
        )
        avg_flow = _avg(flow_scores)
        avg_adjusted = _avg(adjusted_scores)
        sector_relative = None if avg_flow is None else round((avg_flow - 50.0) / 12.0, 2)
        sector_momentum = _avg(trend_scores)
        capital_flow = _composite_score(
            [
                (avg_flow, 0.45),
                (sector_momentum, 0.30),
                (positive_breadth, 0.25),
            ]
        )
        result[sector] = {
            "candidate_count": len(rows),
            "sector_rs_score": avg_adjusted,
            "sector_momentum_score": sector_momentum,
            "sector_breadth_pct": positive_breadth,
            "sector_capital_flow_score": capital_flow,
            "avg_flow_score": avg_flow,
            "avg_relative_strength": sector_relative,
            "leaders": [
                r.ticker for r in sorted(
                    rows,
                    key=lambda x: (x.adjusted_rs_score or x.rs_score or 0.0),
                    reverse=True,
                )[:5]
            ],
        }
    return result


def _build_rotation_report(sector_flow: dict[str, Any]) -> dict[str, Any]:
    rows = [
        (sector, data)
        for sector, data in sector_flow.items()
        if sector != "Cash" and data.get("sector_capital_flow_score") is not None
    ]
    if not rows:
        return {
            "strongest_sector": None,
            "weakest_sector": None,
            "rotation_direction": "none",
            "confidence": 0.0,
            "reason": "Sector flow unavailable.",
        }
    ranked = sorted(
        rows,
        key=lambda item: float(item[1].get("sector_capital_flow_score") or 0.0),
        reverse=True,
    )
    strongest, strongest_data = ranked[0]
    weakest, weakest_data = ranked[-1]
    spread = float(strongest_data.get("sector_capital_flow_score") or 0.0) - float(
        weakest_data.get("sector_capital_flow_score") or 0.0
    )
    confidence = max(0.0, min(0.95, spread / 100.0))
    direction = "none" if spread < 12.0 else f"{weakest} -> {strongest}"
    return {
        "strongest_sector": strongest,
        "weakest_sector": weakest,
        "rotation_direction": direction,
        "confidence": round(confidence, 2),
        "spread": round(spread, 2),
        "reason": (
            f"{strongest} flow {strongest_data.get('sector_capital_flow_score')} vs "
            f"{weakest} flow {weakest_data.get('sector_capital_flow_score')}."
        ),
    }


def _build_holding_decisions(records: list[OpportunityEvidence]) -> list[dict[str, Any]]:
    decisions: list[dict[str, Any]] = []
    for ev in records:
        if ev.portfolio_role not in {"core_holding", "active_holding"}:
            continue
        score = ev.adjusted_rs_score if ev.adjusted_rs_score is not None else ev.rs_score
        if ev.portfolio_role == "core_holding" and (score or 50.0) >= 35.0:
            decision = "hold_core"
            reason = "Core holding; avoid tactical churn unless RS breaks badly."
        elif (score or 50.0) < 30.0:
            decision = "reduce"
            reason = f"Adjusted RS {score:.0f} is weak." if score is not None else "RS unavailable."
        elif ev.market_regime == RISK_OFF and (score or 50.0) < 45.0:
            decision = "trim_risk"
            reason = f"Risk-Off and adjusted RS {score:.0f} is below neutral."
        else:
            decision = "hold"
            reason = (
                f"Adjusted RS {score:.0f} remains acceptable."
                if score is not None
                else "Adjusted RS unavailable; hold pending better evidence."
            )
        decisions.append({
            "ticker": ev.ticker,
            "decision": decision,
            "sector": ev.sector,
            "current_weight_pct": round(ev.current_weight_pct, 4),
            "adjusted_rs_score": None if score is None else round(score, 2),
            "reason": reason,
        })
    return sorted(
        decisions,
        key=lambda row: (
            0 if row["decision"] in {"reduce", "trim_risk"} else 1,
            row["adjusted_rs_score"] if row["adjusted_rs_score"] is not None else 50.0,
        ),
    )


def _build_portfolio_actions(
    selected: list[GradedOpportunity],
    holding_decisions: list[dict[str, Any]],
    rotation_report: dict[str, Any],
    sector_flow: dict[str, Any],
    *,
    account_value: float,
    cash_available: float,
    capital_mode: str,
) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []
    cash_pct = 0.0 if account_value <= 0 else cash_available / account_value
    strongest = rotation_report.get("strongest_sector")
    weakest = rotation_report.get("weakest_sector")
    confidence = float(rotation_report.get("confidence") or 0.0)
    strongest_flow = (sector_flow.get(strongest or "") or {}).get("sector_capital_flow_score")

    if cash_available > 0 and strongest and confidence >= 0.12:
        allocation_pct = 0.03 if capital_mode == "capital_preservation" else min(0.08, cash_pct)
        if strongest == "Defense" and capital_mode == "capital_preservation":
            allocation_pct = min(0.03, max(0.005, cash_pct))
        allocation_usd = min(cash_available, account_value * allocation_pct)
        if allocation_usd > 0:
            actions.append({
                "action": "rotate" if weakest and weakest != strongest else "deploy_cash",
                "from": weakest,
                "to": strongest,
                "allocation_pct": round(allocation_pct, 4),
                "allocation_usd": round(allocation_usd, 2),
                "confidence": confidence,
                "reason": rotation_report.get("reason"),
            })

    defensive_candidates = [
        opp for opp in selected
        if opp.sector == "Defense" and (opp.adjusted_rs_score or 0.0) >= 65.0
    ]
    if capital_mode == "capital_preservation" and defensive_candidates:
        candidate = defensive_candidates[0]
        actions.append({
            "action": "probe_defense_candidate",
            "ticker": candidate.ticker,
            "sector": candidate.sector,
            "allocation_pct": min(candidate.target_position_pct, _RISK_OFF_MAX_PROBE_PCT),
            "confidence": min(0.9, max(0.4, (float(strongest_flow or 50.0) - 40.0) / 50.0)),
            "reason": "Risk-Off, but Defense relative strength is leading.",
        })

    reducers = [row for row in holding_decisions if row["decision"] in {"reduce", "trim_risk"}]
    if reducers:
        actions.append({
            "action": "reduce_weak_holdings",
            "tickers": [row["ticker"] for row in reducers[:5]],
            "allocation_pct": min(0.05, sum(float(row["current_weight_pct"]) for row in reducers)),
            "reason": "Holdings with weak adjusted RS should fund stronger setups or cash.",
        })

    if not actions:
        actions.append({
            "action": "hold_cash",
            "allocation_pct": 0.0,
            "allocation_usd": 0.0,
            "confidence": 0.5,
            "reason": "No sector rotation or deployable candidate clears the portfolio layer.",
        })
    return actions


def _trend_score(change_pct: float | None) -> float | None:
    if change_pct is None:
        return None
    return max(0.0, min(100.0, 50.0 + change_pct * 10.0))


def _composite_score(parts: list[tuple[float | None, float]]) -> float | None:
    total_weight = sum(weight for value, weight in parts if value is not None)
    if total_weight <= 0:
        return None
    score = sum(float(value) * weight for value, weight in parts if value is not None)
    return round(score / total_weight, 2)


def _avg(values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), 2)


def _tally_sources(records: list[OpportunityEvidence]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for ev in records:
        for src in ev.sources:
            counts[src.source] = counts.get(src.source, 0) + 1
    return counts
