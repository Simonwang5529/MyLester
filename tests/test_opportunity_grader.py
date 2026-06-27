from __future__ import annotations

from dataclasses import fields
from dataclasses import replace

import pytest

from mypeice.agents.investment.opportunity_evidence import (
    CandidateSource,
    OpportunityEvidence,
)
from mypeice.agents.investment.opportunity_grader import (
    GRADE_A,
    GRADE_B,
    GRADE_C,
    GRADE_S,
    GradedOpportunity,
    OpportunityGrader,
    OpportunityScorecard,
)

# ── Helpers ───────────────────────────────────────────────────────────────────

def _src(source: str = "holdings") -> CandidateSource:
    return CandidateSource(source=source, reason="test", confidence=0.9)


def _evidence(
    ticker: str = "NVDA",
    *,
    portfolio_role: str = "core_holding",
    market_regime: str = "Risk On",
    session_state: str = "regular_intraday",
    rs_rank: int | None = 1,
    rs_class: str = "strong",
    rs_score: float = 85.0,
    planner_label: str = "long_candidate",
    entry_state: str = "confirmed",
    catalyst_score: float = 80.0,
    catalyst_freshness_hours: float | None = 4.0,
    catalyst_type: str = "earnings",
    has_stop: bool = True,
    alpha_score: float | None = 75.0,
    liquidity_score: float = 90.0,
    avg_dollar_volume: float | None = 5_000_000_000.0,
    current_weight_pct: float = 0.10,
    sources: list[CandidateSource] | None = None,
    trend_1w_pct: float | None = 2.0,
    trend_1m_pct: float | None = 5.0,
) -> OpportunityEvidence:
    return OpportunityEvidence(
        ticker=ticker,
        sources=sources or [_src()],
        portfolio_role=portfolio_role,
        holding_horizon="months",
        current_weight_pct=current_weight_pct,
        market_regime=market_regime,
        session_state=session_state,
        rs_rank=rs_rank,
        rs_class=rs_class,
        rs_score=rs_score,
        trend_1w_pct=trend_1w_pct,
        trend_1m_pct=trend_1m_pct,
        planner_label=planner_label,
        entry_state=entry_state,
        alpha_score=alpha_score,
        prediction_confidence=0.7,
        catalyst_score=catalyst_score,
        catalyst_freshness_hours=catalyst_freshness_hours,
        catalyst_type=catalyst_type,
        event_ids=["evt_001"],
        liquidity_score=liquidity_score,
        avg_dollar_volume=avg_dollar_volume,
        volatility_score=70.0,
        entry_price=135.0 if has_stop else None,
        stop_price=128.0 if has_stop else None,
    )


def _ctx(account_value: float = 45_000.0) -> dict:
    return {"account_value": account_value}


def _grader() -> OpportunityGrader:
    return OpportunityGrader()


# ── Dataclass shape tests ─────────────────────────────────────────────────────

def test_grade_constants() -> None:
    assert GRADE_S == "S"
    assert GRADE_A == "A"
    assert GRADE_B == "B"
    assert GRADE_C == "C"


def test_graded_opportunity_required_fields() -> None:
    f = {x.name for x in fields(GradedOpportunity)}
    assert {"ticker", "grade", "action", "sleeve", "target_position_pct",
            "max_loss_pct", "rs_rank", "rs_class", "alpha_score",
            "alpha_fallback_score", "catalyst_score", "liquidity_score",
            "sector", "industry", "classification_source", "classification_confidence",
            "classification_review_needed", "sector_flow_score", "sector_relative_strength",
            "industry_relative_strength", "adjusted_rs_score",
            "rs_delta_1d", "rs_delta_3d", "rs_delta_5d",
            "sources", "event_ids", "rules_fired", "why", "rank_reason", "why_not_higher",
            "missing_evidence", "contra_evidence"} <= f


def test_scorecard_required_fields() -> None:
    f = {x.name for x in fields(OpportunityScorecard)}
    assert {"as_of", "generated_at", "account_value", "market_regime",
            "session_state", "day_verdict", "top_action",
            "s_opportunities", "a_opportunities", "b_opportunities", "c_watch",
            "full_candidate_count", "selected_count", "rejected_count",
            "universe_sources", "rs_ranking", "rules_fired", "capital_mode",
            "max_probe_size_pct", "sector_flow", "rotation_report",
            "portfolio_actions", "holding_decisions", "cash_available"} <= f


# ── Grade boundary tests ──────────────────────────────────────────────────────

def test_s_grade_all_conditions_met() -> None:
    ev = _evidence("NVDA", rs_rank=1, rs_class="strong", market_regime="Risk On",
                   planner_label="long_candidate", entry_state="confirmed",
                   catalyst_score=80.0, has_stop=True)
    sc = _grader().grade([ev, _evidence("META", rs_rank=2, rs_class="strong")], _ctx())
    assert any(g.grade == GRADE_S and g.ticker == "NVDA" for g in sc.s_opportunities)


def test_a_grade_when_no_catalyst() -> None:
    ev = _evidence("NVDA", rs_rank=1, catalyst_score=5.0, catalyst_type="none")
    sc = _grader().grade([ev], _ctx())
    assert any(g.grade == GRADE_A and g.ticker == "NVDA" for g in sc.a_opportunities)


def test_b_grade_probe_entry_state() -> None:
    ev = _evidence("AMPG", portfolio_role="new_candidate", rs_rank=None,
                   rs_class="neutral", entry_state="probe",
                   alpha_score=65.0, catalyst_score=70.0)
    sc = _grader().grade([ev], _ctx())
    assert any(g.grade == GRADE_B and g.ticker == "AMPG" for g in sc.b_opportunities)


def test_c_grade_weak_rs_no_catalyst_no_stop() -> None:
    ev = _evidence("AVGO", rs_class="weak", rs_rank=5,
                   catalyst_score=10.0, catalyst_type="none",
                   entry_state="invalid", has_stop=False)
    sc = _grader().grade([ev], _ctx())
    assert any(g.grade == GRADE_C and g.ticker == "AVGO" for g in sc.c_watch)


def test_missing_stop_caps_action_but_not_rs_candidate_grade() -> None:
    """Missing stop_price blocks deployment, but top RS should still surface."""
    ev = _evidence("NVDA", rs_rank=1, catalyst_score=80.0, has_stop=False)
    sc = _grader().grade([ev], _ctx())
    a_tickers = {g.ticker for g in sc.a_opportunities}
    s_tickers = {g.ticker for g in sc.s_opportunities}
    assert "NVDA" not in a_tickers
    assert "NVDA" not in s_tickers
    nvda_opp = next((g for g in sc.b_opportunities if g.ticker == "NVDA"), None)
    assert nvda_opp is not None
    assert nvda_opp.action == "watch"
    assert nvda_opp.target_position_pct == 0.0
    assert any("stop" in m.lower() for m in nvda_opp.missing_evidence)


def test_rule_opening_window_caps_to_b() -> None:
    ev = _evidence("NVDA", session_state="opening_window",
                   rs_rank=1, catalyst_score=80.0, has_stop=True)
    sc = _grader().grade([ev, _evidence("META", rs_rank=2)], _ctx())
    assert "opening_window_gate" in sc.rules_fired
    a_tickers = {g.ticker for g in sc.a_opportunities}
    assert "NVDA" not in a_tickers


def test_rule_opening_window_does_not_block_s() -> None:
    ev = _evidence("NVDA", session_state="opening_window",
                   rs_rank=1, rs_class="strong", market_regime="Risk On",
                   catalyst_score=90.0, entry_state="confirmed", has_stop=True)
    ev2 = _evidence("META", session_state="opening_window", rs_rank=2, rs_class="strong")
    sc = _grader().grade([ev, ev2], _ctx())
    s_tickers = {g.ticker for g in sc.s_opportunities}
    assert "NVDA" in s_tickers


def test_probe_cap_enforced() -> None:
    ev = _evidence("AMPG", portfolio_role="new_candidate",
                   avg_dollar_volume=5_000_000,
                   entry_state="probe", alpha_score=65.0)
    sc = _grader().grade([ev], _ctx())
    all_graded = sc.s_opportunities + sc.a_opportunities + sc.b_opportunities
    for g in all_graded:
        if g.ticker == "AMPG":
            assert g.target_position_pct <= 0.02


def test_max_loss_pct_field_present() -> None:
    ev = _evidence("NVDA")
    sc = _grader().grade([ev], _ctx(account_value=45_000.0))
    all_graded = sc.s_opportunities + sc.a_opportunities + sc.b_opportunities + sc.c_watch
    for g in all_graded:
        assert g.max_loss_pct == 0.005


def test_risk_off_caps_long_candidates_to_b_or_c() -> None:
    ev = _evidence("NVDA", market_regime="Risk Off", rs_rank=1, catalyst_score=80.0)
    sc = _grader().grade([ev], _ctx())
    a_tickers = {g.ticker for g in sc.a_opportunities}
    s_tickers = {g.ticker for g in sc.s_opportunities}
    assert "NVDA" not in a_tickers
    assert "NVDA" not in s_tickers
    assert sc.capital_mode == "capital_preservation"
    assert sc.max_probe_size_pct == pytest.approx(0.005)
    assert "capital_preservation_mode" in sc.rules_fired
    opp = next(g for g in sc.b_opportunities if g.ticker == "NVDA")
    assert opp.target_position_pct <= 0.005


def test_unknown_ticker_outside_fixed_lists_can_get_grade_b() -> None:
    ev = _evidence("NEWT", portfolio_role="new_candidate",
                   rs_class="neutral", rs_rank=None,
                   alpha_score=65.0, entry_state="probe",
                   catalyst_score=70.0, avg_dollar_volume=50_000_000)
    sc = _grader().grade([ev], _ctx())
    b_tickers = {g.ticker for g in sc.b_opportunities}
    assert "NEWT" in b_tickers


def test_unknown_small_name_multi_probe_evidence_gets_b_without_alpha_threshold() -> None:
    sources = [
        _src("world_model"),
        _src("market_mover"),
        _src("obscure_breakout"),
    ]
    ev = _evidence(
        "SMLL",
        portfolio_role="new_candidate",
        sources=sources,
        rs_class="neutral",
        rs_rank=8,
        alpha_score=42.0,
        entry_state="constructive",
        catalyst_score=55.0,
        catalyst_freshness_hours=3.0,
        avg_dollar_volume=12_000_000,
        liquidity_score=60.0,
        has_stop=True,
        trend_1w_pct=4.0,
    )
    sc = _grader().grade([ev], _ctx())
    opp = next(g for g in sc.b_opportunities if g.ticker == "SMLL")
    assert "multiple independent probes" in " ".join(opp.why)


def test_position_size_respects_stop_distance_max_loss() -> None:
    ev = _evidence("NVDA", has_stop=True)
    ev = OpportunityEvidence(
        **{
            **ev.__dict__,
            "entry_price": 100.0,
            "stop_price": 90.0,
        }
    )
    sc = _grader().grade([ev], _ctx(account_value=100_000.0))
    opp = next(g for g in sc.s_opportunities if g.ticker == "NVDA")
    assert opp.target_position_pct == pytest.approx(0.05)


def test_a_allowed_for_newly_discovered_ticker() -> None:
    ev = _evidence("NEWSTOCK", portfolio_role="new_candidate",
                   rs_rank=1, rs_class="strong",
                   planner_label="long_candidate", entry_state="confirmed",
                   catalyst_score=50.0, has_stop=True)
    sc = _grader().grade([ev], _ctx())
    a_tickers = {g.ticker for g in sc.a_opportunities}
    assert "NEWSTOCK" in a_tickers


def test_rs_top_5_becomes_b_even_without_alpha_score() -> None:
    ev = _evidence(
        "META",
        rs_rank=1,
        rs_class="protected",
        rs_score=86.0,
        alpha_score=None,
        catalyst_score=0.0,
        entry_state="invalid",
        market_regime="Neutral",
        session_state="overnight",
        has_stop=True,
    )
    sc = _grader().grade([ev], _ctx())
    surfaced = sc.s_opportunities + sc.a_opportunities + sc.b_opportunities + sc.c_watch
    opp = next(g for g in surfaced if g.ticker == "META")
    assert opp.action == "watch"
    assert "automatic B candidate" in " ".join(opp.why)
    assert sc.day_verdict == "B_only"


def test_alpha_fallback_replaces_missing_alpha_in_score() -> None:
    ev = _evidence(
        "META",
        rs_rank=8,
        rs_class="strong",
        rs_score=66.0,
        alpha_score=None,
        catalyst_score=35.0,
        entry_state="constructive",
        market_regime="Neutral",
    )
    ev = OpportunityEvidence(
        **{
            **ev.__dict__,
            "alpha_fallback_score": 72.0,
            "rank_reason": ["Alpha fallback 72"],
        }
    )
    sc = _grader().grade([ev], _ctx())
    surfaced = sc.s_opportunities + sc.a_opportunities + sc.b_opportunities + sc.c_watch
    opp = next(g for g in surfaced if g.ticker == "META")
    assert opp.alpha_score is None
    assert opp.alpha_fallback_score == 72.0
    assert "alpha_score unavailable" not in opp.missing_evidence
    assert "Alpha fallback 72" in opp.rank_reason


def test_rs_top_10_with_catalyst_becomes_a_candidate_without_alpha_score() -> None:
    ev = _evidence(
        "ALAB",
        rs_rank=4,
        rs_class="strong",
        rs_score=80.0,
        alpha_score=None,
        catalyst_score=65.0,
        entry_state="constructive",
        market_regime="Neutral",
        session_state="overnight",
        has_stop=True,
    )
    sc = _grader().grade([ev], _ctx())
    opp = next(g for g in sc.a_opportunities if g.ticker == "ALAB")
    assert opp.action == "watch"
    assert "Opportunity score" in " ".join(opp.why)


def test_visible_tiers_are_capped_for_small_account_focus() -> None:
    records = [
        _evidence(f"A{i}", rs_rank=i + 1, rs_score=90.0 - i, catalyst_score=80.0)
        for i in range(6)
    ]
    records.extend(
        _evidence(f"B{i}", rs_rank=20 + i, rs_score=65.0, alpha_score=70.0)
        for i in range(8)
    )
    records.extend(
        _evidence(
            f"C{i}",
            rs_rank=40 + i,
            rs_class="weak",
            rs_score=30.0,
            alpha_score=10.0,
            catalyst_score=0.0,
            entry_state="invalid",
            has_stop=False,
        )
        for i in range(12)
    )
    sc = _grader().grade(records, _ctx(account_value=45_000.0))
    assert len(sc.s_opportunities) <= 1
    assert len(sc.a_opportunities) <= 3
    assert len(sc.b_opportunities) <= 5
    assert len(sc.c_watch) <= 10
    assert sc.full_candidate_count == 26


def test_b_cap_preserves_rs_top_5_before_lower_rank_alpha_names() -> None:
    records = [
        _evidence(
            f"RS{i}",
            rs_rank=i,
            rs_class="strong",
            rs_score=88.0 - i,
            alpha_score=None,
            catalyst_score=0.0,
            entry_state="invalid",
            session_state="pre_market",
        )
        for i in range(1, 6)
    ]
    records.extend(
        _evidence(
            f"ALPHA{i}",
            rs_rank=10 + i,
            rs_class="strong",
            rs_score=60.0,
            alpha_score=90.0,
            catalyst_score=20.0,
            entry_state="confirmed",
        )
        for i in range(1, 5)
    )
    sc = _grader().grade(records, _ctx())
    assert [g.ticker for g in sc.b_opportunities] == ["RS1", "RS2", "RS3", "RS4", "RS5"]


def test_rank_reason_and_dynamic_rs_fields_surface_in_output() -> None:
    ev = _evidence(
        "CELH",
        rs_rank=5,
        rs_class="strong",
        rs_score=74.0,
        alpha_score=None,
        catalyst_score=42.0,
        entry_state="constructive",
    )
    ev = OpportunityEvidence(
        **{
            **ev.__dict__,
            "sector": "Consumer",
            "sector_flow_score": 68.0,
            "sector_relative_strength": 2.1,
            "industry_relative_strength": 7.0,
            "adjusted_rs_score": 82.0,
            "rs_delta_1d": 38,
            "alpha_fallback_score": 66.0,
            "rank_reason": ["RS acceleration +38", "Volume 3.2x"],
        }
    )
    sc = _grader().grade([ev], _ctx())
    surfaced = sc.s_opportunities + sc.a_opportunities + sc.b_opportunities + sc.c_watch
    opp = next(g for g in surfaced if g.ticker == "CELH")
    assert opp.adjusted_rs_score == 82.0
    assert opp.rs_delta_1d == 38
    assert opp.sector == "Consumer"
    assert "RS acceleration +38" in opp.rank_reason
    assert "RS acceleration +38" in opp.why
    assert sc.rs_ranking[0]["adjusted_rs_score"] == 82.0
    assert sc.sector_flow and sc.sector_flow["Consumer"]["leaders"] == ["CELH"]


def test_risk_off_prefers_defense_over_ai_like_sector_with_rotation_bias() -> None:
    defense = replace(
        _evidence(
            "RTX",
            market_regime="Risk Off",
            rs_rank=1,
            rs_class="strong",
            alpha_score=74.0,
        ),
        sector="Defense",
        sector_flow_score=82.0,
    )
    software = replace(
        _evidence(
            "GTLB",
            market_regime="Risk Off",
            rs_rank=1,
            rs_class="strong",
            alpha_score=74.0,
        ),
        sector="Software",
        sector_flow_score=82.0,
    )

    sc = _grader().grade([defense, software], _ctx())
    b_tickers = [opp.ticker for opp in sc.b_opportunities]
    assert b_tickers[:2] == ["RTX", "GTLB"]
    rtx = next(opp for opp in sc.b_opportunities if opp.ticker == "RTX")
    gtlb = next(opp for opp in sc.b_opportunities if opp.ticker == "GTLB")
    assert rtx.ranking_score > gtlb.ranking_score


def test_risk_off_uses_normalized_sector_for_rotation_bias() -> None:
    defense = replace(
        _evidence(
            "RTX",
            market_regime="Risk Off",
            rs_rank=1,
            rs_class="strong",
            alpha_score=74.0,
        ),
        sector="defense",
        sector_flow_score=82.0,
    )
    ai_like = replace(
        _evidence(
            "GTLB",
            market_regime="Risk Off",
            rs_rank=1,
            rs_class="strong",
            alpha_score=74.0,
        ),
        sector="software",
        sector_flow_score=82.0,
    )

    sc = _grader().grade([defense, ai_like], _ctx())
    b_tickers = [opp.ticker for opp in sc.b_opportunities]
    assert b_tickers[:2] == ["RTX", "GTLB"]
    rtx = next(opp for opp in sc.b_opportunities if opp.ticker == "RTX")
    gtlb = next(opp for opp in sc.b_opportunities if opp.ticker == "GTLB")
    assert rtx.ranking_score > gtlb.ranking_score


def test_thesis_quality_penalizes_large_negative_eps_growth() -> None:
    quality_ticker = replace(
        _evidence(
            "ALAB",
            market_regime="Neutral",
            alpha_score=82.0,
        ),
        sector="AI Growth",
        sector_flow_score=60.0,
        thesis_score=78.0,
        thesis_eps_growth_ttm=-750.0,
    )
    clean_ticker = replace(
        _evidence(
            "NU",
            market_regime="Neutral",
            alpha_score=82.0,
        ),
        sector="Fintech",
        sector_flow_score=60.0,
        thesis_score=78.0,
        thesis_eps_growth_ttm=15.0,
    )

    sc = _grader().grade([quality_ticker, clean_ticker], _ctx())
    surfaced = sc.s_opportunities + sc.a_opportunities + sc.b_opportunities + sc.c_watch
    surfaced_tickers = [opp.ticker for opp in surfaced]
    assert surfaced_tickers[:2] == ["NU", "ALAB"]
    bad = next(opp for opp in surfaced if opp.ticker == "ALAB")
    good = next(opp for opp in surfaced if opp.ticker == "NU")
    assert good.ranking_score > bad.ranking_score
    assert bad.thesis_eps_growth_ttm == -750.0


def test_thesis_score_shifts_opportunity_ranking() -> None:
    strong_thesis = replace(
        _evidence(
            "AA",
            market_regime="Neutral",
            rs_rank=6,
            rs_class="strong",
            alpha_score=70.0,
        ),
        sector="Software",
        thesis_score=80.0,
        thesis_confidence=0.8,
        entry_state="constructive",
        sector_flow_score=55.0,
    )
    weak_thesis = replace(
        _evidence(
            "BB",
            market_regime="Neutral",
            rs_rank=6,
            rs_class="strong",
            alpha_score=70.0,
        ),
        sector="Software",
        thesis_score=55.0,
        thesis_confidence=0.8,
        entry_state="constructive",
        sector_flow_score=55.0,
    )

    sc = _grader().grade([strong_thesis, weak_thesis], _ctx())
    surfaced = sc.b_opportunities + sc.a_opportunities + sc.s_opportunities + sc.c_watch
    ranked = [opp.ticker for opp in surfaced if opp.ticker in {"AA", "BB"}]
    assert ranked[:2] == ["AA", "BB"]


def test_rotation_report_and_portfolio_actions_surface_defense_rotation() -> None:
    defense = _evidence(
        "RTX",
        portfolio_role="new_candidate",
        market_regime="Risk Off",
        rs_rank=1,
        rs_class="strong",
        rs_score=88.0,
        alpha_score=70.0,
        catalyst_score=45.0,
        entry_state="probe",
        current_weight_pct=0.0,
    )
    ai_holding = _evidence(
        "NVDA",
        portfolio_role="active_holding",
        market_regime="Risk Off",
        rs_rank=30,
        rs_class="weak",
        rs_score=20.0,
        alpha_score=30.0,
        catalyst_score=5.0,
        entry_state="invalid",
        current_weight_pct=0.12,
    )
    defense = OpportunityEvidence(
        **{
            **defense.__dict__,
            "sector": "Defense",
            "sector_flow_score": 82.0,
            "adjusted_rs_score": 90.0,
            "trend_1w_pct": 2.0,
        }
    )
    ai_holding = OpportunityEvidence(
        **{
            **ai_holding.__dict__,
            "sector": "AI Growth",
            "sector_flow_score": 10.0,
            "adjusted_rs_score": 18.0,
            "trend_1w_pct": -5.0,
        }
    )
    sc = _grader().grade(
        [defense, ai_holding],
        {"account_value": 45_000.0, "cash_available": 17_000.0},
    )
    assert sc.rotation_report
    assert sc.rotation_report["strongest_sector"] == "Defense"
    assert sc.rotation_report["weakest_sector"] == "AI Growth"
    assert sc.portfolio_actions
    assert any(action["action"] == "probe_defense_candidate" for action in sc.portfolio_actions)
    assert any(row["ticker"] == "NVDA" and row["decision"] == "reduce"
               for row in sc.holding_decisions or [])


def test_rs_ranking_in_scorecard() -> None:
    ev1 = _evidence("NVDA", rs_rank=1, rs_score=85.0)
    ev2 = _evidence("META", rs_rank=2, rs_score=70.0)
    sc = _grader().grade([ev1, ev2], _ctx())
    assert len(sc.rs_ranking) == 2
    assert sc.rs_ranking[0]["ticker"] == "NVDA"
    assert sc.rs_ranking[0]["rank"] == 1


def test_day_verdict_s_opportunity() -> None:
    ev = _evidence("NVDA", rs_rank=1, rs_class="strong", market_regime="Risk On",
                   catalyst_score=80.0, entry_state="confirmed", has_stop=True)
    ev2 = _evidence("META", rs_rank=2, rs_class="strong")
    sc = _grader().grade([ev, ev2], _ctx())
    assert sc.day_verdict == "S_opportunity"


def test_day_verdict_watch_day_when_all_c() -> None:
    ev = _evidence("AVGO", rs_class="weak", catalyst_score=5.0,
                   entry_state="invalid", has_stop=False)
    sc = _grader().grade([ev], _ctx())
    assert sc.day_verdict == "watch_day"


def test_candidate_counts_are_accurate() -> None:
    ev1 = _evidence("NVDA")
    ev2 = _evidence("AVGO", rs_class="weak", catalyst_score=5.0,
                    entry_state="invalid", has_stop=False)
    sc = _grader().grade([ev1, ev2], _ctx())
    assert sc.full_candidate_count == 2
    assert sc.selected_count + sc.rejected_count == 2


def test_universe_sources_dict_populated() -> None:
    ev = _evidence("NVDA")
    sc = _grader().grade([ev], _ctx())
    assert isinstance(sc.universe_sources, dict)
    assert "holdings" in sc.universe_sources
