from __future__ import annotations

import json
from datetime import datetime, timezone

from mypeice.agents.investment.opportunity_evidence import CandidateSource, OpportunityEvidence
from mypeice.agents.investment.opportunity_grader import OpportunityGrader
from mypeice.agents.investment.opportunity_scorecard_store import OpportunityScorecardStore
from mypeice.agents.investment.storage import InvestmentStore


def _evidence() -> OpportunityEvidence:
    return OpportunityEvidence(
        ticker="CELH",
        sources=[CandidateSource(source="alpha_radar", reason="test", confidence=0.8)],
        portfolio_role="new_candidate",
        holding_horizon="not_held",
        current_weight_pct=0.0,
        market_regime="Neutral",
        session_state="regular_intraday",
        rs_rank=4,
        rs_class="strong",
        rs_score=78.0,
        trend_1w_pct=4.0,
        trend_1m_pct=12.0,
        planner_label="unavailable",
        entry_state="confirmed",
        alpha_score=82.0,
        prediction_confidence=0.78,
        catalyst_score=70.0,
        catalyst_freshness_hours=3.0,
        catalyst_type="technical",
        event_ids=["evt-celh-1"],
        liquidity_score=76.0,
        avg_dollar_volume=80_000_000.0,
        volatility_score=64.0,
        entry_price=28.45,
        stop_price=27.1,
        sector="Consumer Defensive",
        industry="Beverages",
        classification_source="rules",
        classification_confidence=0.9,
        sector_flow_score=74.0,
        sector_relative_strength=2.1,
        industry_relative_strength=1.4,
        adjusted_rs_score=84.0,
        rs_delta_1d=3,
        rs_delta_3d=5,
        rs_delta_5d=7,
        alpha_fallback_score=75.0,
        thesis_score=61.0,
        thesis_confidence=0.7,
        thesis_recommendation="constructive",
        rank_reason=["strong RS", "sector flow"],
    )


def test_scorecard_store_persists_live_phase8_selector_payload(tmp_path) -> None:
    store = OpportunityScorecardStore(InvestmentStore(db_path=tmp_path / "opp.sqlite3"))
    evidence = _evidence()
    scorecard = OpportunityGrader().grade(
        [evidence],
        {"account_value": 10_000.0, "cash_available": 5_000.0, "as_of": "2026-06-12"},
    )

    store.save(scorecard, {"CELH": evidence})

    rows = store.get_candidates("2026-06-12")
    assert len(rows) == 1
    persisted = json.loads(rows[0]["evidence_json"])
    payload = persisted["phase8_live_selector_payload"]

    assert persisted["raw_signal_source"] == "live_phase8_selector"
    assert persisted["short_horizon_state"] == payload["tier_payload"]["short_horizon_state"]
    assert persisted["short_horizon_score"] == payload["tier_payload"]["short_horizon_score"]
    assert persisted["short_horizon_components"] == payload["tier_payload"]["short_horizon_components"]
    assert persisted["opportunity_mode"] == payload["tier_payload"]["opportunity_mode"]
    assert persisted["selector_rank"] == 1
    assert persisted["unified_score_payload"]["short_horizon_state"] == persisted["short_horizon_state"]
    assert persisted["tier_payload"]["opportunity_tier"] == payload["tier_payload"]["opportunity_tier"]
    assert persisted["active_factor_values"]["momentum"] is not None
    assert persisted["active_factor_values"]["rs_score"] is not None
    assert persisted["active_factor_values"]["flow_score"] is not None
    # rotation_alignment is data-driven; None when evidence lacks rotation_alignment_score
    assert "rotation_alignment" in persisted["active_factor_values"]
    # recent_events is empty in pure-computation mode (no news/catalyst signals)
    assert isinstance(persisted["world_model_context"]["recent_events"], list)


def test_phase13_candidates_surface_live_phase8_selector_fields() -> None:
    from mypeice.agents.investment.shadow_live.candidates import build_phase13_candidates
    from mypeice.agents.investment.shadow_live.daily_selector_artifact import write_live_daily_selector_artifact
    from mypeice.agents.investment.universe_bridge import UniverseBridgeInputs, build_current_universe

    class FakeStore:
        def get_candidates(self):
            return [
                {
                    "ticker": "CELH",
                    "rank_overall": 1,
                    "selected": 1,
                    "action": "watch",
                    "score_json": json.dumps({"ranking_score": 88.0, "session_state": "regular_intraday"}),
                    "evidence_json": json.dumps(
                        {
                            "entry_state": "confirmed",
                            "entry_price": 28.45,
                            "stop_price": 27.1,
                            "liquidity_score": 76.0,
                            "raw_signal_source": "live_phase8_selector",
                            "selector_rank": 1,
                            "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                            "short_horizon_score": 78.5,
                            "short_horizon_components": {"momentum_3d": 75.0, "rs_3d": 84.0, "flow_3d": 74.0},
                            "opportunity_mode": "DAILY_ACTIVE_PROFIT",
                            "unified_score_payload": {
                                "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                                "short_horizon_score": 78.5,
                                "opportunity_mode": "DAILY_ACTIVE_PROFIT",
                            },
                            "tier_payload": {"opportunity_tier": "TIER_2_DAILY_TRADE"},
                            "world_model_context": {"market_regime": "Neutral", "recent_events": ["evt-celh-1"]},
                            "active_factor_values": {"momentum": 75.0, "rs_score": 84.0, "flow_score": 74.0},
                            "selection_features": {"momentum_3d_score": 75.0, "rs_score": 84.0, "flow_score": 74.0},
                            "risk_inputs": {"current_weight_pct": 0.0},
                            "phase8_live_selector_payload": {"selector_model": "phase8_live_resolve_opportunity_tier"},
                        }
                    ),
                }
            ]

    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["CELH"],
            seed_universe=["CELH"],
            price_panel_request_tickers=["CELH"],
            quote_available_tickers=["CELH"],
            scorecard_tickers=["CELH"],
            shadow_live_tickers=["CELH"],
        )
    )

    result = build_phase13_candidates(
        limit=5,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=current_universe,
        emit_selection_trace=True,
    )

    row = result["candidates"][0]
    assert row["raw_signal_source"] == "live_phase8_selector"
    assert row["short_horizon_state"] == "ACTIONABLE_SMALL_TRADE"
    assert row["short_horizon_components"]["rs_3d"] == 84.0
    assert row["opportunity_mode"] == "DAILY_ACTIVE_PROFIT"
    assert row["selector_rank"] == 1
    assert row["setup_family"]
    assert row["selector_alpha_status"] == "not_validated_for_ranking"
    assert row["leader_filter_pass"] is True
    assert row["leader_filter_status"] == "pass"
    assert row["leader_filter_role"] == "observation_only_filter_label"
    assert row["leader_filter_alpha_status"] == "not_validated_for_ranking"
    assert result["selection_trace_count"] == 1
    assert result["selection_trace"][0]["terminal_stage"] == "selector_supply"
    assert result["selection_trace"][0]["terminal_disposition"] == "unknown"
    assert result["selection_trace"][0]["leader_filter_status"] == "pass"

    path = write_live_daily_selector_artifact(result, "/tmp/live-phase8-selector-test")
    artifact = json.loads(path.read_text())
    artifact_row = artifact["rows"][0]
    assert artifact["selection_trace_count"] == 1
    assert artifact["selection_trace"][0]["ticker"] == "CELH"
    assert artifact["selection_trace"][0]["setup_family"] == row["setup_family"]
    assert artifact["selection_trace"][0]["leader_filter_status"] == "pass"
    assert artifact_row["score"] == 88.0
    assert artifact_row["setup_family"] == row["setup_family"]
    assert artifact_row["setup_quality_score"] == row["setup_quality_score"]
    assert artifact_row["score_role"] == "coarse_filter_only"
    assert artifact_row["selector_alpha_status"] == "not_validated_for_ranking"
    assert artifact_row["leader_filter_pass"] is True
    assert artifact_row["leader_filter_status"] == "pass"
    assert artifact_row["leader_filter_role"] == "observation_only_filter_label"
    assert artifact_row["leader_filter_alpha_status"] == "not_validated_for_ranking"
    assert artifact_row["raw_signal_source"] == "live_phase8_selector"
    assert artifact_row["short_horizon_state"] == "ACTIONABLE_SMALL_TRADE"
    assert artifact_row["short_horizon_components"]["flow_3d"] == 74.0
    assert artifact_row["opportunity_mode"] == "DAILY_ACTIVE_PROFIT"
    assert artifact_row["selector_rank"] == 1
    assert artifact_row["world_model_context"]["market_regime"] == "Neutral"
    assert artifact_row["active_factor_values"]["rs_score"] == 84.0
    assert artifact_row["selection_features"]["flow_score"] == 74.0
    assert artifact_row["risk_inputs"]["current_weight_pct"] == 0.0
    assert artifact_row["phase8_live_selector_payload"]["selector_model"] == "phase8_live_resolve_opportunity_tier"


def test_phase13_candidates_selection_trace_keeps_rows_beyond_shadow_input_limit() -> None:
    from mypeice.agents.investment.shadow_live.candidates import build_phase13_candidates
    from mypeice.agents.investment.universe_bridge import UniverseBridgeInputs, build_current_universe

    def row(ticker: str, rank: int, score: float) -> dict:
        return {
            "ticker": ticker,
            "rank_overall": rank,
            "selected": 1,
            "action": "watch",
            "score_json": json.dumps({"ranking_score": score, "session_state": "regular_intraday"}),
            "evidence_json": json.dumps(
                {
                    "entry_state": "confirmed",
                    "entry_price": 100.0 + rank,
                    "stop_price": 94.0 + rank,
                    "liquidity_score": 80.0,
                    "raw_signal_source": "live_phase8_selector",
                    "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                    "short_horizon_score": score,
                    "active_factor_values": {"momentum": score, "rs_score": score, "flow_score": score},
                }
            ),
        }

    class FakeStore:
        def get_candidates(self):
            return [row("ONE", 1, 91.0), row("TWO", 2, 89.0), row("THREE", 3, 87.0)]

    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["ONE", "TWO", "THREE"],
            seed_universe=["ONE", "TWO", "THREE"],
            price_panel_request_tickers=["ONE", "TWO", "THREE"],
            quote_available_tickers=["ONE", "TWO", "THREE"],
            scorecard_tickers=["ONE", "TWO", "THREE"],
            shadow_live_tickers=["ONE", "TWO", "THREE"],
        )
    )

    result = build_phase13_candidates(
        limit=1,
        include_diagnostics=False,
        store=FakeStore(),
        current_universe=current_universe,
        emit_selection_trace=True,
    )

    assert [row["ticker"] for row in result["candidates"]] == ["ONE"]
    assert result["selection_trace_count"] == 3
    by_ticker = {row["ticker"]: row for row in result["selection_trace"]}
    assert by_ticker["ONE"]["selected_for_shadow_input"] is True
    assert by_ticker["ONE"]["terminal_disposition"] == "unknown"
    assert by_ticker["TWO"]["shadow_input_eligible"] is True
    assert by_ticker["TWO"]["terminal_disposition"] == "not_selected_by_priority"
    assert by_ticker["THREE"]["terminal_disposition"] == "not_selected_by_priority"


def test_phase13_candidates_selection_trace_does_not_change_execution_candidates() -> None:
    """Live-path safety guard.

    Enabling emit_selection_trace must NOT change the candidate set passed to
    shadow execution. The shadow-input cap is enforced per-append
    (``len(candidates) < limit``), so the trace can scan ALL ranked rows
    without leaking over-limit rows into the execution input. This invariant is
    load-bearing: the disabled loop-break under trace is only safe because of
    that per-append guard, so a regression here would silently change what the
    live shadow run executes.
    """
    from mypeice.agents.investment.shadow_live.candidates import build_phase13_candidates
    from mypeice.agents.investment.universe_bridge import UniverseBridgeInputs, build_current_universe

    def row(ticker: str, rank: int, score: float) -> dict:
        return {
            "ticker": ticker,
            "rank_overall": rank,
            "selected": 1,
            "action": "watch",
            "score_json": json.dumps({"ranking_score": score, "session_state": "regular_intraday"}),
            "evidence_json": json.dumps(
                {
                    "entry_state": "confirmed",
                    "entry_price": 100.0 + rank,
                    "stop_price": 94.0 + rank,
                    "liquidity_score": 80.0,
                    "raw_signal_source": "live_phase8_selector",
                    "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                    "short_horizon_score": score,
                    "active_factor_values": {"momentum": score, "rs_score": score, "flow_score": score},
                }
            ),
        }

    class FakeStore:
        def get_candidates(self):
            return [row("ONE", 1, 91.0), row("TWO", 2, 89.0), row("THREE", 3, 87.0)]

    def _universe():
        return build_current_universe(
            UniverseBridgeInputs(
                dynamic_universe=["ONE", "TWO", "THREE"],
                seed_universe=["ONE", "TWO", "THREE"],
                price_panel_request_tickers=["ONE", "TWO", "THREE"],
                quote_available_tickers=["ONE", "TWO", "THREE"],
                scorecard_tickers=["ONE", "TWO", "THREE"],
                shadow_live_tickers=["ONE", "TWO", "THREE"],
            )
        )

    def _executable_identity(result: dict) -> list[tuple]:
        # Only ACTIONABLE_SMALL_TRADE candidates drive paper BUYs in the shadow
        # run. Diagnostic/WATCH rows are research metadata and never execute, so
        # their labels may legitimately differ when the trace scans more rows.
        return [
            (
                c.get("ticker"),
                c.get("rank"),
                c.get("execution_tier"),
                c.get("deployment_class"),
                c.get("initial_position_pct"),
                c.get("setup_family"),
            )
            for c in result["candidates"]
            if c.get("signal_state") == "ACTIONABLE_SMALL_TRADE"
        ]

    off = build_phase13_candidates(
        limit=2,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=_universe(),
        emit_selection_trace=False,
    )
    on = build_phase13_candidates(
        limit=2,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=_universe(),
        emit_selection_trace=True,
    )

    # The executable candidate set must be identical regardless of trace, and
    # must be non-empty so this guard actually exercises actionable rows.
    assert _executable_identity(on), "expected at least one actionable candidate"
    assert _executable_identity(off) == _executable_identity(on)
    # Trace-off emits nothing; trace-on scans beyond the execution cap.
    assert off.get("selection_trace_count", 0) == 0
    assert on["selection_trace_count"] >= len(_executable_identity(on))


def test_phase13_observation_labels_do_not_feed_back_into_execution(monkeypatch) -> None:
    import mypeice.agents.investment.shadow_live.candidates as candidates_module
    from mypeice.agents.investment.shadow_live.candidates import build_phase13_candidates
    from mypeice.agents.investment.universe_bridge import UniverseBridgeInputs, build_current_universe

    def row(ticker: str, rank: int, score: float) -> dict:
        return {
            "ticker": ticker,
            "rank_overall": rank,
            "selected": 1,
            "action": "watch",
            "score_json": json.dumps({"ranking_score": score, "session_state": "regular_intraday"}),
            "evidence_json": json.dumps(
                {
                    "entry_state": "confirmed",
                    "entry_price": 100.0 + rank,
                    "stop_price": 94.0 + rank,
                    "liquidity_score": 80.0,
                    "raw_signal_source": "live_phase8_selector",
                    "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                    "short_horizon_score": score,
                    "active_factor_values": {"momentum": score, "rs_score": score, "flow_score": score},
                }
            ),
        }

    class FakeStore:
        def get_candidates(self):
            return [row("ONE", 1, 91.0), row("TWO", 2, 89.0), row("THREE", 3, 87.0)]

    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["ONE", "TWO", "THREE"],
            seed_universe=["ONE", "TWO", "THREE"],
            price_panel_request_tickers=["ONE", "TWO", "THREE"],
            quote_available_tickers=["ONE", "TWO", "THREE"],
            scorecard_tickers=["ONE", "TWO", "THREE"],
            shadow_live_tickers=["ONE", "TWO", "THREE"],
        )
    )

    def setup_result(family: str, quality: float) -> dict:
        return {
            "setup_family": family,
            "setup_subtype": "stubbed",
            "setup_quality_score": quality,
            "setup_quality_components": {"stub": quality},
            "score_role": "coarse_filter_only",
            "selector_alpha_status": "not_validated_for_ranking",
        }

    def leader_result(status: str) -> dict:
        return {
            "leader_filter_pass": status == "pass",
            "leader_filter_status": status,
            "leader_filter_score": 1.0 if status == "pass" else 0.0,
            "leader_filter_reasons": [f"stub_{status}"],
            "leader_filter_components": {"stub": status},
            "leader_filter_role": "observation_only_filter_label",
            "leader_filter_alpha_status": "not_validated_for_ranking",
        }

    def run_with_labels(family: str, quality: float, leader_status: str) -> dict:
        monkeypatch.setattr(candidates_module, "classify_selector_setup_family", lambda **_: setup_result(family, quality))
        monkeypatch.setattr(candidates_module, "classify_selector_leader_filter", lambda **_: leader_result(leader_status))
        return build_phase13_candidates(
            limit=2,
            include_diagnostics=True,
            store=FakeStore(),
            current_universe=current_universe,
            emit_selection_trace=True,
        )

    low_quality = run_with_labels("stub_family_low", 0.0, "fail")
    high_quality = run_with_labels("stub_family_high", 100.0, "pass")

    def execution_projection(result: dict) -> dict:
        candidate_rows = [
            {
                "ticker": row.get("ticker"),
                "rank": row.get("rank"),
                "selector_rank": row.get("selector_rank"),
                "daily_selected": row.get("daily_selected"),
                "signal_state": row.get("signal_state"),
                "protocol_name": row.get("protocol_name"),
                "execution_tier": row.get("execution_tier"),
                "mapping_block_reason": row.get("mapping_block_reason"),
                "initial_position_pct": row.get("initial_position_pct"),
                "initial_probe_eligible": row.get("initial_probe_eligible"),
                "initial_probe_block_reason": row.get("initial_probe_block_reason"),
                "deployment_class": row.get("deployment_class"),
                "deployment_block_reason": row.get("deployment_block_reason"),
            }
            for row in result["candidates"]
        ]
        trace_rows = [
            {
                "ticker": row.get("ticker"),
                "rank": row.get("rank"),
                "selector_rank": row.get("selector_rank"),
                "daily_selected": row.get("daily_selected"),
                "initial_probe_eligible": row.get("initial_probe_eligible"),
                "selected_for_shadow_input": row.get("selected_for_shadow_input"),
                "shadow_input_eligible": row.get("shadow_input_eligible"),
                "signal_state": row.get("signal_state"),
                "protocol_name": row.get("protocol_name"),
                "execution_tier": row.get("execution_tier"),
                "mapping_block_reason": row.get("mapping_block_reason"),
                "terminal_stage": row.get("terminal_stage"),
                "terminal_disposition": row.get("terminal_disposition"),
                "executed_buy": row.get("executed_buy"),
            }
            for row in result["selection_trace"]
        ]
        return {"candidates": candidate_rows, "selection_trace": trace_rows}

    assert execution_projection(low_quality) == execution_projection(high_quality)
    real_tickers = {"ONE", "TWO", "THREE"}

    def selector_trace_filter(row: dict) -> bool:
        return row.get("ticker") in real_tickers and row.get("protocol_name") != "dynamic_universe_bridge"

    assert {row["setup_quality_score"] for row in low_quality["selection_trace"] if selector_trace_filter(row)} == {0.0}
    assert {row["setup_quality_score"] for row in high_quality["selection_trace"] if selector_trace_filter(row)} == {100.0}
    assert {row["leader_filter_status"] for row in low_quality["selection_trace"] if selector_trace_filter(row)} == {"fail"}
    assert {row["leader_filter_status"] for row in high_quality["selection_trace"] if selector_trace_filter(row)} == {"pass"}


def test_phase13_observation_labels_are_not_referenced_by_execution_modules() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    src_root = root / "src" / "mypeice" / "agents" / "investment"
    allowed = {
        "shadow_live/candidates.py",
        "shadow_live/command_center_view.py",
        "shadow_live/daily_selector_artifact.py",
        "shadow_live/phase13_selection_attribution.py",
        "shadow_live/phase13_selection_edge_grid.py",
        "shadow_live/phase13_leader_filter_edge_summary.py",
        "shadow_live/phase13_pit_universe_feasibility.py",
        "shadow_live/daily_leader_filter_signal_probe.py",
        "shadow_live/opportunity_state_snapshot.py",
        "shadow_live/selector_leader_filter.py",
        "shadow_live/selector_setup_family.py",
    }
    watched_terms = ("leader_filter_", "setup_quality_score")
    offenders = []
    for path in src_root.rglob("*.py"):
        relative = path.relative_to(src_root).as_posix()
        if relative in allowed:
            continue
        text = path.read_text(encoding="utf-8")
        for term in watched_terms:
            if term in text:
                offenders.append(f"{relative}:{term}")

    assert offenders == []


def test_phase13_candidates_phase12e_3d_top3_mode_selects_by_short_horizon_score() -> None:
    from mypeice.agents.investment.shadow_live.candidates import build_phase13_candidates
    from mypeice.agents.investment.shadow_live.daily_selector_artifact import write_live_daily_selector_artifact
    from mypeice.agents.investment.universe_bridge import UniverseBridgeInputs, build_current_universe

    def row(ticker: str, rank: int, score: float, selected: int = 0, state: str = "ACTIONABLE_SMALL_TRADE") -> dict:
        return {
            "ticker": ticker,
            "rank_overall": rank,
            "selected": selected,
            "action": "watch",
            "score_json": json.dumps({"ranking_score": 50.0 + rank}),
            "evidence_json": json.dumps(
                {
                    "entry_state": "confirmed",
                    "entry_price": 100.0 + rank,
                    "stop_price": 94.0 + rank,
                    "liquidity_score": 76.0,
                    "raw_signal_source": "live_phase8_selector",
                    "short_horizon_state": state,
                    "short_horizon_score": score,
                    "short_horizon_components": {"momentum_3d": score, "rs_3d": score - 1, "flow_3d": score - 2},
                    "opportunity_mode": "DAILY_ACTIVE_PROFIT",
                    "tier_payload": {"opportunity_tier": "TIER_2_DAILY_TRADE"},
                    "unified_score_payload": {"short_horizon_score": score},
                    "phase8_live_selector_payload": {"selector_model": "phase8_live_resolve_opportunity_tier"},
                }
            ),
        }

    class FakeStore:
        def get_candidates(self):
            return [
                row("LOW", 1, 60.0, selected=1),
                row("MID", 2, 80.0, selected=0),
                row("WATCHHI", 3, 99.0, selected=0, state="WATCH"),
                row("HIGH", 6, 96.0, selected=0),
                row("FOUR", 7, 75.0, selected=0),
            ]

    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["LOW", "MID", "HIGH", "FOUR", "WATCHHI"],
            seed_universe=["LOW", "MID", "HIGH", "FOUR", "WATCHHI"],
            price_panel_request_tickers=["LOW", "MID", "HIGH", "FOUR", "WATCHHI"],
            quote_available_tickers=["LOW", "MID", "HIGH", "FOUR", "WATCHHI"],
            scorecard_tickers=["LOW", "MID", "HIGH", "FOUR", "WATCHHI"],
            shadow_live_tickers=["LOW", "MID", "HIGH", "FOUR", "WATCHHI"],
        )
    )

    result = build_phase13_candidates(
        limit=10,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=current_universe,
        selector_mode="phase12e_3d_top3",
    )

    actionable = [row for row in result["candidates"] if row["signal_state"] == "ACTIONABLE_SMALL_TRADE"]
    assert result["selector_model"] == "phase12e_3d_top3"
    assert result["selector_mode"] == "phase12e_3d_top3"
    assert [row["ticker"] for row in actionable] == ["HIGH", "MID", "FOUR"]
    assert [row["rank"] for row in actionable] == [1, 2, 3]
    assert all(row["daily_selected"] is True for row in actionable)
    assert all(row["raw_signal_source"] == "live_phase12e_3d_top3_selector" for row in actionable)
    assert all(row["mapping_rule"] == "phase12e_3d_top3_to_initial_probe" for row in actionable)
    assert all(row["initial_position_pct"] == 0.15 for row in actionable)
    assert all(row["raw_signal_entry_date"] is None for row in actionable)

    artifact_path = write_live_daily_selector_artifact(
        result,
        "/tmp/live-phase12e-3d-top3-selector-test",
        selector_model=result["selector_model"],
    )
    payload = json.loads(artifact_path.read_text())
    assert payload["selector_model"] == "phase12e_3d_top3"
    assert [row["ticker"] for row in payload["rows"] if row["signal_state"] == "ACTIONABLE_SMALL_TRADE"] == ["HIGH", "MID", "FOUR"]


def test_phase13_candidates_phase12e_old_saturation_cap_v2_caps_crowded_factor_supply() -> None:
    from mypeice.agents.investment.shadow_live.candidates import build_phase13_candidates
    from mypeice.agents.investment.shadow_live.daily_selector_artifact import write_live_daily_selector_artifact
    from mypeice.agents.investment.universe_bridge import UniverseBridgeInputs, build_current_universe

    def row(
        ticker: str,
        rank: int,
        score: float,
        *,
        rotation: float,
        momentum: float,
        relative_strength: float,
    ) -> dict:
        return {
            "ticker": ticker,
            "rank_overall": rank,
            "selected": 0,
            "action": "watch",
            "score_json": json.dumps({"ranking_score": 50.0 + rank}),
            "evidence_json": json.dumps(
                {
                    "entry_state": "confirmed",
                    "entry_price": 100.0 + rank,
                    "stop_price": 94.0 + rank,
                    "liquidity_score": 76.0,
                    "raw_signal_source": "live_phase8_selector",
                    "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                    "short_horizon_score": score,
                    "short_horizon_components": {"momentum_3d": score, "rs_3d": score - 1, "flow_3d": score - 2},
                    "opportunity_mode": "DAILY_ACTIVE_PROFIT",
                    "tier_payload": {"opportunity_tier": "TIER_2_DAILY_TRADE"},
                    "unified_score_payload": {"short_horizon_score": score},
                    "active_factor_values": {
                        "rotation_alignment": rotation,
                        "momentum": momentum,
                        "relative_strength": relative_strength,
                    },
                    "phase8_live_selector_payload": {"selector_model": "phase8_live_resolve_opportunity_tier"},
                }
            ),
        }

    class FakeStore:
        def get_candidates(self):
            return [
                row("SAT1", 1, 99.0, rotation=98.0, momentum=99.5, relative_strength=99.2),
                row("SAT2", 2, 98.0, rotation=96.0, momentum=99.4, relative_strength=99.1),
                row("CLEAN1", 3, 88.0, rotation=82.0, momentum=92.0, relative_strength=91.0),
                row("CLEAN2", 4, 86.0, rotation=76.0, momentum=88.0, relative_strength=89.0),
            ]

    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["SAT1", "SAT2", "CLEAN1", "CLEAN2"],
            seed_universe=["SAT1", "SAT2", "CLEAN1", "CLEAN2"],
            price_panel_request_tickers=["SAT1", "SAT2", "CLEAN1", "CLEAN2"],
            quote_available_tickers=["SAT1", "SAT2", "CLEAN1", "CLEAN2"],
            scorecard_tickers=["SAT1", "SAT2", "CLEAN1", "CLEAN2"],
            shadow_live_tickers=["SAT1", "SAT2", "CLEAN1", "CLEAN2"],
        )
    )

    result = build_phase13_candidates(
        limit=10,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=current_universe,
        selector_mode="phase12e_old_saturation_cap_v2",
    )

    actionable = [row for row in result["candidates"] if row["signal_state"] == "ACTIONABLE_SMALL_TRADE"]
    assert result["selector_model"] == "phase12e_old_saturation_cap_v2"
    assert [row["ticker"] for row in actionable] == ["SAT1", "CLEAN1", "CLEAN2"]
    assert "SAT2" not in [row["ticker"] for row in actionable]
    assert [row["rank"] for row in actionable] == [1, 2, 3]
    assert actionable[0]["selector_filter_tags"] == ["saturated_momentum_rotation"]
    assert actionable[1]["selector_filter_tags"] == []
    assert all(row["selector_evolution_mode"] == "old_saturation_cap_v2" for row in actionable)
    assert all(row["raw_signal_source"] == "live_phase12e_old_saturation_cap_v2_selector" for row in actionable)
    assert all(row["mapping_rule"] == "phase12e_old_saturation_cap_v2_to_initial_probe" for row in actionable)
    assert all(row["initial_position_pct"] == 0.15 for row in actionable)

    artifact_path = write_live_daily_selector_artifact(
        result,
        "/tmp/live-phase12e-old-saturation-cap-v2-selector-test",
        selector_model=result["selector_model"],
    )
    payload = json.loads(artifact_path.read_text())
    artifact_rows = [row for row in payload["rows"] if row["signal_state"] == "ACTIONABLE_SMALL_TRADE"]
    assert payload["selector_model"] == "phase12e_old_saturation_cap_v2"
    assert payload["selector_mode"] == "phase12e_old_saturation_cap_v2"
    assert [row["ticker"] for row in artifact_rows] == ["SAT1", "CLEAN1", "CLEAN2"]
    assert artifact_rows[0]["selector_filter_tags"] == ["saturated_momentum_rotation"]


def test_phase12e_selector_freshness_guard_demotes_stale_daily_rows() -> None:
    from mypeice.agents.investment.shadow_live.candidates import build_phase13_candidates
    from mypeice.agents.investment.shadow_live.daily_selector_artifact import write_live_daily_selector_artifact
    from mypeice.agents.investment.universe_bridge import UniverseBridgeInputs, build_current_universe

    def row(ticker: str, rank: int, score: float, as_of: str) -> dict:
        return {
            "ticker": ticker,
            "rank_overall": rank,
            "selected": 0,
            "action": "watch",
            "score_json": json.dumps({"ranking_score": score}),
            "evidence_json": json.dumps(
                {
                    "entry_state": "confirmed",
                    "entry_price": 100.0 + rank,
                    "stop_price": 94.0 + rank,
                    "liquidity_score": 76.0,
                    "raw_signal_source": "live_phase8_selector",
                    "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                    "short_horizon_score": score,
                    "selection_score_v2": score,
                    "short_horizon_components": {"momentum_3d": score, "rs_3d": score, "flow_3d": score},
                    "context_payload": {"as_of": as_of},
                    "phase8_live_selector_payload": {
                        "as_of": as_of,
                        "selector_model": "phase8_live_resolve_opportunity_tier",
                    },
                }
            ),
        }

    class FakeStore:
        def get_candidates(self):
            return [
                row("STALE", 1, 96.0, "2026-06-15"),
                row("FRESH", 2, 72.0, "2026-06-16"),
            ]

    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["STALE", "FRESH"],
            seed_universe=["STALE", "FRESH"],
            price_panel_request_tickers=["STALE", "FRESH"],
            quote_available_tickers=["STALE", "FRESH"],
            scorecard_tickers=["STALE", "FRESH"],
            shadow_live_tickers=["STALE", "FRESH"],
        )
    )

    result = build_phase13_candidates(
        limit=10,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=current_universe,
        selector_mode="phase12e_old_saturation_cap_v2",
        as_of="2026-06-17",
    )

    by_ticker = {row["ticker"]: row for row in result["candidates"]}
    assert by_ticker["FRESH"]["rank"] == 1
    assert by_ticker["FRESH"]["daily_selected"] is True
    assert by_ticker["FRESH"]["signal_state"] == "ACTIONABLE_SMALL_TRADE"
    assert by_ticker["STALE"]["rank"] != 1
    assert by_ticker["STALE"]["daily_selected"] is False
    assert by_ticker["STALE"]["signal_state"] == "WATCH"
    assert by_ticker["STALE"]["initial_probe_block_reason"] == "stale_selector_row"
    assert by_ticker["STALE"]["selector_row_as_of"] == "2026-06-15"
    assert by_ticker["STALE"]["selector_row_fresh"] is False

    artifact_path = write_live_daily_selector_artifact(
        result,
        "/tmp/live-phase12e-stale-selector-guard-test",
        generated_at=datetime(2026, 6, 17, 14, 0, tzinfo=timezone.utc),
        selector_model=result["selector_model"],
    )
    artifact = json.loads(artifact_path.read_text())
    stale = next(row for row in artifact["rows"] if row["ticker"] == "STALE")
    assert stale["selector_freshness_block_reason"] == "stale_selector_row"
    assert stale["signal_state"] == "WATCH"


def test_phase12e_selector_penalizes_recent_deterioration_before_ranking() -> None:
    from mypeice.agents.investment.shadow_live.candidates import build_phase13_candidates
    from mypeice.agents.investment.universe_bridge import UniverseBridgeInputs, build_current_universe

    def row(ticker: str, rank: int, *, return_1d: float, benchmark_return_1d: float) -> dict:
        return {
            "ticker": ticker,
            "rank_overall": rank,
            "selected": 0,
            "action": "watch",
            "score_json": json.dumps({"ranking_score": 80.0}),
            "evidence_json": json.dumps(
                {
                    "entry_state": "confirmed",
                    "entry_price": 100.0 + rank,
                    "stop_price": 94.0 + rank,
                    "liquidity_score": 76.0,
                    "raw_signal_source": "live_phase8_selector",
                    "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                    "short_horizon_score": 80.0,
                    "selection_score_v2": 80.0,
                    "short_horizon_components": {"momentum_3d": 80.0, "rs_3d": 80.0, "flow_3d": 80.0},
                    "context_payload": {"as_of": "2026-06-17"},
                    "selection_features": {
                        "return_1d": return_1d,
                        "benchmark_return_1d": benchmark_return_1d,
                        "return_5d": 0.12,
                    },
                    "phase8_live_selector_payload": {
                        "as_of": "2026-06-17",
                        "selector_model": "phase8_live_resolve_opportunity_tier",
                    },
                }
            ),
        }

    class FakeStore:
        def get_candidates(self):
            return [
                row("FADING", 1, return_1d=-0.061, benchmark_return_1d=0.0),
                row("STEADY", 2, return_1d=0.005, benchmark_return_1d=0.0),
            ]

    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["FADING", "STEADY"],
            seed_universe=["FADING", "STEADY"],
            price_panel_request_tickers=["FADING", "STEADY"],
            quote_available_tickers=["FADING", "STEADY"],
            scorecard_tickers=["FADING", "STEADY"],
            shadow_live_tickers=["FADING", "STEADY"],
        )
    )

    result = build_phase13_candidates(
        limit=10,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=current_universe,
        selector_mode="phase12e_old_saturation_cap_v2",
        as_of="2026-06-17",
    )

    actionable = [row for row in result["candidates"] if row["signal_state"] == "ACTIONABLE_SMALL_TRADE"]
    assert [row["ticker"] for row in actionable[:2]] == ["STEADY", "FADING"]
    fading = next(row for row in result["candidates"] if row["ticker"] == "FADING")
    assert fading["selector_raw_score"] == 80.0
    assert fading["selector_recent_deterioration_penalty"] > 0
    assert fading["selector_score"] < fading["selector_raw_score"]


def test_phase13_candidates_phase12e_3d_top3_legacy_lock_merges_daily_scan(tmp_path) -> None:
    from mypeice.agents.investment.shadow_live.candidates import build_phase13_candidates
    from mypeice.agents.investment.universe_bridge import UniverseBridgeInputs, build_current_universe

    def row(ticker: str, rank: int, score: float) -> dict:
        return {
            "ticker": ticker,
            "rank_overall": rank,
            "selected": 0,
            "action": "watch",
            "score_json": json.dumps({"ranking_score": score}),
            "evidence_json": json.dumps(
                {
                    "entry_state": "confirmed",
                    "entry_price": 100.0 + rank,
                    "stop_price": 94.0 + rank,
                    "liquidity_score": 76.0,
                    "raw_signal_source": "live_phase8_selector",
                    "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                    "short_horizon_score": score,
                    "short_horizon_components": {"momentum_3d": score},
                }
            ),
        }

    class FakeStore:
        def get_candidates(self):
            return [row("AAA", 1, 60.0), row("BBB", 2, 59.0), row("CCC", 3, 58.0), row("DDD", 4, 99.0)]

    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["AAA", "BBB", "CCC", "DDD"],
            seed_universe=["AAA", "BBB", "CCC", "DDD"],
            price_panel_request_tickers=["AAA", "BBB", "CCC", "DDD"],
            quote_available_tickers=["AAA", "BBB", "CCC", "DDD"],
            scorecard_tickers=["AAA", "BBB", "CCC", "DDD"],
            shadow_live_tickers=["AAA", "BBB", "CCC", "DDD"],
        )
    )
    lock_path = tmp_path / "selector_lock.json"
    lock_path.write_text(
        json.dumps(
            {
                "selector_mode": "phase12e_3d_top3",
                "rebalance_date": "2026-06-10",
                "selected_symbols": ["AAA", "BBB", "CCC"],
            }
        ),
        encoding="utf-8",
    )

    result = build_phase13_candidates(
        limit=10,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=current_universe,
        selector_mode="phase12e_3d_top3",
        selector_lock_path=lock_path,
        as_of="2026-06-11",
    )

    actionable = [row for row in result["candidates"] if row["signal_state"] == "ACTIONABLE_SMALL_TRADE"]
    assert result["selector_lock"]["source"] == "candidate_window_merge"
    assert result["selector_lock"]["daily_scan_symbols"] == ["DDD", "AAA", "BBB"]
    assert result["selector_lock"]["retained_symbols"] == ["CCC"]
    assert [row["ticker"] for row in actionable] == ["DDD", "AAA", "BBB", "CCC"]


def test_phase12e_candidate_lock_keeps_old_candidates_and_adds_new_daily_scan(tmp_path) -> None:
    from mypeice.agents.investment.shadow_live.candidates import build_phase13_candidates
    from mypeice.agents.investment.universe_bridge import UniverseBridgeInputs, build_current_universe

    def row(ticker: str, rank: int, score: float) -> dict:
        return {
            "ticker": ticker,
            "rank_overall": rank,
            "selected": 0,
            "action": "watch",
            "score_json": json.dumps({"ranking_score": score}),
            "evidence_json": json.dumps(
                {
                    "entry_state": "confirmed",
                    "entry_price": 100.0 + rank,
                    "stop_price": 94.0 + rank,
                    "liquidity_score": 76.0,
                    "raw_signal_source": "live_phase8_selector",
                    "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                    "short_horizon_score": score,
                    "short_horizon_components": {"momentum_3d": score},
                }
            ),
        }

    class FakeStore:
        def get_candidates(self):
            return [
                row("DDD", 1, 99.0),
                row("EEE", 2, 98.0),
                row("FFF", 3, 97.0),
                row("AAA", 4, 60.0),
                row("BBB", 5, 59.0),
                row("CCC", 6, 58.0),
            ]

    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["AAA", "BBB", "CCC", "DDD", "EEE", "FFF"],
            seed_universe=["AAA", "BBB", "CCC", "DDD", "EEE", "FFF"],
            price_panel_request_tickers=["AAA", "BBB", "CCC", "DDD", "EEE", "FFF"],
            quote_available_tickers=["AAA", "BBB", "CCC", "DDD", "EEE", "FFF"],
            scorecard_tickers=["AAA", "BBB", "CCC", "DDD", "EEE", "FFF"],
            shadow_live_tickers=["AAA", "BBB", "CCC", "DDD", "EEE", "FFF"],
        )
    )
    lock_path = tmp_path / "selector_lock.json"
    lock_path.write_text(
        json.dumps(
            {
                "selector_mode": "phase12e_3d_top3",
                "rebalance_date": "2026-06-10",
                "selected_symbols": ["AAA", "BBB", "CCC"],
                "symbols": {
                    "AAA": {"selected_at": "2026-06-10"},
                    "BBB": {"selected_at": "2026-06-10"},
                    "CCC": {"selected_at": "2026-06-10"},
                },
            }
        ),
        encoding="utf-8",
    )

    result = build_phase13_candidates(
        limit=10,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=current_universe,
        selector_mode="phase12e_3d_top3",
        selector_lock_path=lock_path,
        as_of="2026-06-11",
    )

    actionable = [row for row in result["candidates"] if row["signal_state"] == "ACTIONABLE_SMALL_TRADE"]
    assert result["selector_lock"]["source"] == "candidate_window_merge"
    assert [row["ticker"] for row in actionable] == ["DDD", "EEE", "FFF", "AAA", "BBB", "CCC"]
    assert result["selector_lock"]["daily_scan_symbols"] == ["DDD", "EEE", "FFF"]
    assert result["selector_lock"]["retained_symbols"] == ["AAA", "BBB", "CCC"]


def test_phase12e_candidate_lock_drops_expired_candidates_not_selected_today(tmp_path) -> None:
    from mypeice.agents.investment.shadow_live.candidates import build_phase13_candidates
    from mypeice.agents.investment.universe_bridge import UniverseBridgeInputs, build_current_universe

    def row(ticker: str, rank: int, score: float) -> dict:
        return {
            "ticker": ticker,
            "rank_overall": rank,
            "selected": 0,
            "action": "watch",
            "score_json": json.dumps({"ranking_score": score}),
            "evidence_json": json.dumps(
                {
                    "entry_state": "confirmed",
                    "entry_price": 100.0 + rank,
                    "stop_price": 94.0 + rank,
                    "liquidity_score": 76.0,
                    "raw_signal_source": "live_phase8_selector",
                    "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                    "short_horizon_score": score,
                    "short_horizon_components": {"momentum_3d": score},
                }
            ),
        }

    class FakeStore:
        def get_candidates(self):
            return [row("DDD", 1, 99.0), row("EEE", 2, 98.0), row("FFF", 3, 97.0), row("AAA", 4, 60.0)]

    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["AAA", "DDD", "EEE", "FFF"],
            seed_universe=["AAA", "DDD", "EEE", "FFF"],
            price_panel_request_tickers=["AAA", "DDD", "EEE", "FFF"],
            quote_available_tickers=["AAA", "DDD", "EEE", "FFF"],
            scorecard_tickers=["AAA", "DDD", "EEE", "FFF"],
            shadow_live_tickers=["AAA", "DDD", "EEE", "FFF"],
        )
    )
    lock_path = tmp_path / "selector_lock.json"
    lock_path.write_text(
        json.dumps(
            {
                "selector_mode": "phase12e_3d_top3",
                "rebalance_date": "2026-06-08",
                "selected_symbols": ["AAA"],
                "symbols": {"AAA": {"selected_at": "2026-06-08"}},
            }
        ),
        encoding="utf-8",
    )

    result = build_phase13_candidates(
        limit=10,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=current_universe,
        selector_mode="phase12e_3d_top3",
        selector_lock_path=lock_path,
        as_of="2026-06-12",
    )

    actionable = [row for row in result["candidates"] if row["signal_state"] == "ACTIONABLE_SMALL_TRADE"]
    assert [row["ticker"] for row in actionable] == ["DDD", "EEE", "FFF"]
    assert result["selector_lock"]["expired_symbols"] == ["AAA"]


def test_phase12e_candidate_lock_uses_previous_business_day_on_weekend(tmp_path) -> None:
    from mypeice.agents.investment.shadow_live.candidates import build_phase13_candidates
    from mypeice.agents.investment.universe_bridge import UniverseBridgeInputs, build_current_universe

    class FakeStore:
        def get_candidates(self):
            return [
                {
                    "ticker": "DDD",
                    "rank_overall": 1,
                    "selected": 0,
                    "action": "watch",
                    "score_json": json.dumps({"ranking_score": 99.0}),
                    "evidence_json": json.dumps(
                        {
                            "entry_state": "confirmed",
                            "entry_price": 101.0,
                            "stop_price": 95.0,
                            "liquidity_score": 76.0,
                            "raw_signal_source": "live_phase8_selector",
                            "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                            "short_horizon_score": 99.0,
                        }
                    ),
                }
            ]

    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["DDD"],
            seed_universe=["DDD"],
            price_panel_request_tickers=["DDD"],
            quote_available_tickers=["DDD"],
            scorecard_tickers=["DDD"],
            shadow_live_tickers=["DDD"],
        )
    )

    result = build_phase13_candidates(
        limit=10,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=current_universe,
        selector_mode="phase12e_3d_top3",
        selector_lock_path=tmp_path / "selector_lock.json",
        as_of="2026-06-13",
    )

    assert result["selector_lock"]["rebalance_date"] == "2026-06-12"
    assert result["selector_lock"]["symbols"]["DDD"]["selected_at"] == "2026-06-12"


def test_daily_selector_artifact_uses_new_york_market_date_for_as_of(tmp_path) -> None:
    from mypeice.agents.investment.shadow_live.daily_selector_artifact import write_live_daily_selector_artifact

    generated_at = datetime(2026, 6, 13, 0, 15, tzinfo=timezone.utc)
    result = {
        "source": "opportunity_candidate_snapshots",
        "candidate_count": 1,
        "skipped_count": 0,
        "stored_rows": 1,
        "candidates": [
            {
                "ticker": "ARM",
                "rank": 1,
                "raw_signal_source": "live_phase8_selector",
                "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                "short_horizon_score": 73.77,
            }
        ],
        "skipped_preview": [],
    }

    path = write_live_daily_selector_artifact(result, tmp_path, generated_at=generated_at)

    payload = json.loads(path.read_text())
    assert payload["as_of"] == "2026-06-12"
    assert path.name == "daily_selector_2026-06-12.json"


def test_daily_selector_artifact_persists_selector_lock_policy(tmp_path) -> None:
    from mypeice.agents.investment.shadow_live.daily_selector_artifact import write_live_daily_selector_artifact

    result = {
        "source": "opportunity_candidate_snapshots",
        "selector_mode": "phase12e_old_saturation_cap_v2",
        "selector_model": "phase12e_old_saturation_cap_v2",
        "candidate_count": 1,
        "skipped_count": 0,
        "stored_rows": 1,
        "selector_lock": {
            "source": "candidate_window_merge",
            "review_policy": "daily_scan_with_per_candidate_3_trading_day_window",
            "daily_scan_symbols": ["DDD", "EEE", "FFF"],
            "retained_symbols": ["AAA"],
            "expired_symbols": ["OLD"],
            "selected_symbols": ["DDD", "EEE", "FFF", "AAA"],
            "symbols": {
                "AAA": {"selected_at": "2026-06-10", "review_window_trading_days": 3},
                "DDD": {"selected_at": "2026-06-11", "review_window_trading_days": 3},
            },
        },
        "candidates": [
            {
                "ticker": "DDD",
                "rank": 1,
                "raw_signal_source": "live_phase12e_old_saturation_cap_v2_selector",
                "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                "short_horizon_score": 99.0,
            }
        ],
        "skipped_preview": [],
    }

    path = write_live_daily_selector_artifact(result, tmp_path)
    payload = json.loads(path.read_text())

    assert payload["selector_lock"]["source"] == "candidate_window_merge"
    assert payload["selector_lock"]["review_policy"] == "daily_scan_with_per_candidate_3_trading_day_window"
    assert payload["selector_lock"]["daily_scan_symbols"] == ["DDD", "EEE", "FFF"]
    assert payload["selector_lock"]["retained_symbols"] == ["AAA"]
    assert payload["selector_lock"]["expired_symbols"] == ["OLD"]


# ── phase12e_topn_candidate_window: top15 ranked daily discovery ──────────

def _shs_row(ticker: str, score: float, state: str = "ACTIONABLE_SMALL_TRADE") -> dict:
    """Minimal pre-ranked scorecard row for the topN ordered-symbol helper."""
    return {"ticker": ticker, "short_horizon_score": score, "short_horizon_state": state}


def test_phase12e_3d_topn_ordered_symbols_caps_at_n_in_rank_order() -> None:
    from mypeice.agents.investment.shadow_live.candidates import _phase12e_3d_topn_ordered_symbols

    # 20 ACTIONABLE rows, already sorted by short_horizon_score desc.
    rows = [_shs_row(f"T{i:02d}", 90.0 - i) for i in range(20)]

    selected = _phase12e_3d_topn_ordered_symbols(rows, n=15)

    assert selected == [f"T{i:02d}" for i in range(15)]
    assert len(selected) == 15


def test_phase12e_3d_topn_ordered_symbols_includes_ranked_watch_candidates() -> None:
    from mypeice.agents.investment.shadow_live.candidates import _phase12e_3d_topn_ordered_symbols

    # Candidate discovery should follow rank, while entry quality remains an
    # execution-layer decision.
    rows = [
        _shs_row("A1", 95.0),
        _shs_row("W1", 94.0, state="WATCH"),
        _shs_row("A2", 93.0),
        _shs_row("W2", 92.0, state="WATCH"),
        _shs_row("A3", 91.0),
        _shs_row("W3", 90.0, state="IGNORE"),
        _shs_row("A4", 89.0),
    ]

    selected = _phase12e_3d_topn_ordered_symbols(rows, n=15)

    assert selected == ["A1", "W1", "A2", "W2", "A3", "W3", "A4"]


def test_topn_candidate_window_mode_routes_daily_scan_to_top15() -> None:
    from mypeice.agents.investment.shadow_live.candidates import (
        PHASE12E_SELECTOR_MODES,
        PHASE12E_TOPN_CANDIDATE_WINDOW_SELECTOR,
        _phase12e_top3_ordered_symbols,
    )

    # New mode must be opt-in but recognized so candidate_window_merge activates.
    assert PHASE12E_TOPN_CANDIDATE_WINDOW_SELECTOR in PHASE12E_SELECTOR_MODES

    rows = [_shs_row(f"T{i:02d}", 90.0 - i) for i in range(20)]
    selected = _phase12e_top3_ordered_symbols(
        rows, selector_mode=PHASE12E_TOPN_CANDIDATE_WINDOW_SELECTOR
    )
    assert selected == [f"T{i:02d}" for i in range(15)]
