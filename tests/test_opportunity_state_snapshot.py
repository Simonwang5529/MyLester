import csv
import json

from mypeice.agents.investment.shadow_live.opportunity_state_snapshot import (
    build_opportunity_state_snapshot,
    classify_opportunity_state,
    render_opportunity_state_snapshot_markdown,
)
from mypeice.agents.investment.shadow_live.opportunity_state_snapshot_artifacts import (
    build_snapshot_report,
)


def _base_row(**overrides):
    row = {
        "ticker": "NVDA",
        "rank": 1,
        "score": 91.0,
        "entry_price": 100.0,
        "stop_price": 94.0,
        "active_factor_values": {
            "rs_score": 82.0,
            "momentum": 76.0,
            "flow_score": 70.0,
            "liquidity": 85.0,
            "rotation_alignment": 65.0,
            "extension_score": 10.0,
            "extension_penalty": 0.0,
            "chasing_penalty_bucket": "none",
            "above_20dma": True,
            "above_50dma": True,
        },
        "tier_payload": {
            "opportunity_mode_evidence": {
                "rs_score": 82.0,
                "momentum_3d_score": 76.0,
                "flow_score": 70.0,
                "event_score": 50.0,
            },
            "selection_score_v2": 88.0,
            "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
        },
    }
    row.update(overrides)
    return row


def test_actionable_row_maps_to_observation_only_action_queue():
    state = classify_opportunity_state(
        _base_row(),
        universe_row={"ticker": "NVDA", "universe_tier": "CORE", "core_layer": "L1"},
        theme_metadata={"theme_family": "compute", "risk_cluster": "semis", "thesis_reason": "accelerator leader"},
    )

    assert state["ticker"] == "NVDA"
    assert state["theme_family"] == "compute"
    assert state["pool_tier"] == "core"
    assert state["theme_relative_strength"]["rs_score"] == 82.0
    assert state["setup_state"] == "momentum_breakout"
    assert state["entry_quality"] == "entry_ready"
    assert state["extension_risk"] == "low"
    assert state["risk_quality"] == "good"
    assert state["router_queue"] == "actionable_now"
    assert "leader_filter_pass" in state["reasons"]
    assert state["execution_role"] == "observation_only"
    assert "broker_order" in state["forbidden_downstream_uses"]


def test_extended_setup_is_routed_to_do_not_chase_even_when_score_is_high():
    row = _base_row(
        active_factor_values={
            **_base_row()["active_factor_values"],
            "extension_score": 62.0,
            "extension_penalty": 18.0,
            "chasing_penalty_bucket": "extended",
        },
        stop_price=80.0,
    )

    state = classify_opportunity_state(
        row,
        universe_row={"ticker": "NVDA", "universe_tier": "CORE"},
        theme_metadata={"theme_family": "compute"},
    )

    assert state["setup_state"] == "extended_momentum_risk"
    assert state["extension_risk"] == "high"
    assert state["entry_quality"] == "do_not_chase"
    assert state["router_queue"] == "extended_do_not_chase"
    assert "extension_risk" in state["reasons"]


def test_snapshot_tracks_extended_momentum_exception_without_buy_permission():
    row = _base_row(
        active_factor_values={
            **_base_row()["active_factor_values"],
            "extension_score": 62.0,
            "extension_penalty": 18.0,
            "chasing_penalty_bucket": "extended",
        },
        stop_price=80.0,
    )

    report = build_opportunity_state_snapshot(
        as_of="2026-06-24",
        selector_rows=[row],
        universe_rows=[{"ticker": "NVDA", "universe_tier": "CORE"}],
        setup_maturity_by_ticker={
            "NVDA": {
                "stage": "STAGE_2_ADVANCE",
                "setup_label": "EXTENDED",
                "reasons": ["extended_from_20dma_or_50dma"],
                "observation_only": True,
            }
        },
    )

    watch = report["momentum_exception_watch"]
    assert watch["status"] == "observation_only"
    assert watch["execution_permission"] is False
    assert watch["candidate_count"] == 1
    assert watch["rows"][0]["ticker"] == "NVDA"
    assert watch["rows"][0]["router_queue"] == "extended_do_not_chase"
    assert "broker_order" in watch["rows"][0]["forbidden_downstream_uses"]


def test_snapshot_tracks_setup_maturity_extended_momentum_even_before_router_no_chase():
    report = build_opportunity_state_snapshot(
        as_of="2026-06-24",
        selector_rows=[_base_row(ticker="CRDO")],
        universe_rows=[{"ticker": "CRDO", "universe_tier": "CORE"}],
        setup_maturity_by_ticker={
            "CRDO": {
                "stage": "STAGE_2_ADVANCE",
                "setup_label": "EXTENDED",
                "reasons": ["extended_from_20dma_or_50dma"],
                "observation_only": True,
            }
        },
    )

    watch = report["momentum_exception_watch"]
    assert watch["candidate_count"] == 1
    assert watch["rows"][0]["ticker"] == "CRDO"
    assert watch["rows"][0]["router_queue"] == "actionable_now"
    assert watch["rows"][0]["components"]["setup_maturity"]["setup_label"] == "EXTENDED"
    assert watch["execution_permission"] is False


def test_stage2_pullback_without_entry_confirmation_routes_to_structural_watch():
    row = _base_row(
        active_factor_values={
            **_base_row()["active_factor_values"],
            "rs_score": 58.0,
            "momentum": 48.0,
            "rotation_alignment": 40.0,
        },
        selection_features={
            "setup_maturity_stage": "STAGE_2_ADVANCE",
            "setup_maturity_label": "SETUP_READY",
        },
    )

    state = classify_opportunity_state(
        row,
        universe_row={"ticker": "NVDA", "universe_tier": "CORE"},
        theme_metadata={"theme_family": "compute"},
    )

    assert state["stage_state"] == "STAGE_2_ADVANCE"
    assert state["setup_state"] == "stage2_pullback"
    assert state["entry_quality"] == "not_ready"
    assert state["router_queue"] == "structural_pullback_watch"


def test_stage2_pullback_with_entry_confirmation_routes_to_entry_ready_pullback():
    row = _base_row(
        active_factor_values={
            **_base_row()["active_factor_values"],
            "rs_score": 72.0,
            "momentum": 64.0,
            "rotation_alignment": 40.0,
        },
        selection_features={
            "setup_maturity_stage": "STAGE_2_ADVANCE",
            "setup_maturity_label": "SETUP_READY",
        },
    )

    state = classify_opportunity_state(
        row,
        universe_row={"ticker": "NVDA", "universe_tier": "CORE"},
        theme_metadata={"theme_family": "compute"},
    )

    assert state["setup_state"] == "stage2_pullback"
    assert state["entry_quality"] == "entry_ready"
    assert state["router_queue"] == "entry_ready_pullback"


def test_risk_off_downgrades_entry_ready_pullback_to_structural_watch():
    row = _base_row(
        active_factor_values={
            **_base_row()["active_factor_values"],
            "rs_score": 72.0,
            "momentum": 64.0,
            "rotation_alignment": 40.0,
        },
        selection_features={
            "setup_maturity_stage": "STAGE_2_ADVANCE",
            "setup_maturity_label": "SETUP_READY",
        },
    )

    state = classify_opportunity_state(
        row,
        universe_row={"ticker": "NVDA", "universe_tier": "CORE"},
        theme_metadata={"theme_family": "compute"},
        market_regime="risk_off",
    )

    assert state["setup_state"] == "stage2_pullback"
    assert state["entry_quality"] == "entry_ready"
    assert state["router_queue"] == "structural_pullback_watch"
    assert "risk_off_pullback_downgrade" in state["reasons"]
    assert "dips_may_be_traps" in state["reasons"]


def test_snapshot_injects_setup_maturity_context_before_setup_family_classification():
    row = _base_row(
        active_factor_values={
            **_base_row()["active_factor_values"],
            "rs_score": 58.0,
            "momentum": 48.0,
            "rotation_alignment": 40.0,
        }
    )

    report = build_opportunity_state_snapshot(
        as_of="2026-06-16",
        selector_rows=[row],
        universe_rows=[{"ticker": "NVDA", "universe_tier": "CORE"}],
        theme_metadata_by_ticker={"NVDA": {"theme_family": "compute"}},
        setup_maturity_by_ticker={
            "NVDA": {
                "stage": "STAGE_2_ADVANCE",
                "setup_label": "EARLY",
                "reasons": ["eligible_stage_but_setup_incomplete"],
                "observation_only": True,
                "selector_gate_enabled": False,
            }
        },
    )

    state = report["rows"][0]
    assert state["setup_state"] == "stage2_pullback"
    assert state["stage_state"] == "STAGE_2_ADVANCE"
    assert state["router_queue"] == "structural_pullback_watch"
    assert state["components"]["setup_maturity"]["setup_label"] == "EARLY"
    assert report["input_coverage"]["setup_maturity_stage"]["present_count"] == 1
    assert report["input_coverage"]["setup_maturity_label"]["present_count"] == 1


def test_snapshot_report_declares_forward_attribution_as_sanity_check_not_success_gate():
    rows = [_base_row(ticker="NVDA"), _base_row(ticker="AMD")]
    universe_rows = [
        {"ticker": "NVDA", "universe_tier": "CORE"},
        {"ticker": "AMD", "universe_tier": "EXTENDED"},
    ]

    report = build_opportunity_state_snapshot(
        as_of="2026-06-16",
        selector_rows=rows,
        universe_rows=universe_rows,
        theme_metadata_by_ticker={"NVDA": {"theme_family": "compute"}},
    )

    assert report["source_contract"] == "opportunity_state_snapshot_v0"
    assert report["success_guardrail"] == "forward_attribution_is_sanity_check_not_success_gate"
    assert report["execution_guardrail"] == "observation_only_no_ranking_gate_sizing_or_broker_use"
    assert report["coverage"]["ticker_count"] == 2
    assert report["coverage"]["missing_theme_family_count"] == 1
    assert report["input_coverage"]["rs_score"]["coverage_rate"] == 1.0
    assert report["input_coverage"]["event_quality"]["coverage_rate"] == 1.0
    assert report["input_coverage"]["rotation_alignment"]["coverage_rate"] == 1.0
    assert report["input_coverage"]["setup_maturity_stage"]["coverage_rate"] == 0.0
    assert {row["ticker"] for row in report["rows"]} == {"NVDA", "AMD"}
    assert report["router_queue_counts"]["actionable_now"] == 2


def test_snapshot_reports_theme_metadata_coverage_and_theme_queue_summary():
    rows = [
        _base_row(ticker="NVDA"),
        _base_row(
            ticker="AMD",
            active_factor_values={
                **_base_row()["active_factor_values"],
                "extension_score": 62.0,
                "extension_penalty": 18.0,
                "chasing_penalty_bucket": "extended",
            },
        ),
        _base_row(ticker="RBRK"),
    ]
    universe_rows = [
        {"ticker": "NVDA", "universe_tier": "CORE"},
        {"ticker": "AMD", "universe_tier": "CORE"},
        {"ticker": "RBRK", "universe_tier": "EXTENDED"},
    ]

    report = build_opportunity_state_snapshot(
        as_of="2026-06-16",
        selector_rows=rows,
        universe_rows=universe_rows,
        theme_metadata_by_ticker={
            "NVDA": {
                "theme_family": "compute",
                "risk_cluster": "semis",
                "taxonomy_review_status": "reviewed",
            },
            "AMD": {
                "theme_family": "compute",
                "risk_cluster": "semis",
                "taxonomy_review_status": "review_required",
            },
        },
    )

    assert report["coverage"]["ticker_count"] == 3
    assert report["coverage"]["theme_family_coverage_rate"] == 0.666667
    assert report["coverage"]["review_required_theme_metadata_count"] == 1
    assert report["rows"][0]["theme_review_status"] == "reviewed"
    assert report["rows"][1]["theme_review_status"] == "review_required"
    assert report["rows"][2]["theme_review_status"] == "missing"
    assert report["theme_family_counts"] == {"compute": 2, "unclassified": 1}
    assert report["theme_queue_summary"]["compute"]["actionable_now"] == 1
    assert report["theme_queue_summary"]["compute"]["extended_do_not_chase"] == 1
    assert report["theme_queue_summary"]["unclassified"]["actionable_now"] == 1


def test_panel_extension_fallback_marks_extended_name_high_risk():
    active = dict(_base_row()["active_factor_values"])
    active.pop("extension_score")
    active.pop("extension_penalty")
    active.pop("chasing_penalty_bucket")
    row = _base_row(active_factor_values=active)

    report = build_opportunity_state_snapshot(
        as_of="2026-06-16",
        selector_rows=[row],
        universe_rows=[{"ticker": "NVDA", "universe_tier": "CORE"}],
        theme_metadata_by_ticker={"NVDA": {"theme_family": "compute"}},
        extension_features_by_ticker={
            "NVDA": {
                "extension_score": 44.0,
                "extension_penalty": 0.0,
                "stop_distance_pct": 0.06,
                "extension_feature_source": "panel_fallback",
            }
        },
    )

    state = report["rows"][0]
    assert state["setup_state"] == "extended_momentum_risk"
    assert state["extension_risk"] == "high"
    assert state["router_queue"] == "extended_do_not_chase"
    assert report["input_coverage"]["extension_score"]["present_count"] == 1
    assert report["extension_feature_sources"]["panel_fallback_count"] == 1


def test_selector_components_override_panel_fallback_when_present():
    report = build_opportunity_state_snapshot(
        as_of="2026-06-16",
        selector_rows=[_base_row()],
        universe_rows=[{"ticker": "NVDA", "universe_tier": "CORE"}],
        theme_metadata_by_ticker={"NVDA": {"theme_family": "compute"}},
        extension_features_by_ticker={
            "NVDA": {
                "extension_score": 92.0,
                "extension_penalty": 18.0,
                "stop_distance_pct": 0.22,
                "extension_feature_source": "panel_fallback",
            }
        },
    )

    state = report["rows"][0]
    leader = state["components"]["leader_filter"]
    assert leader["leader_filter_components"]["extension_score"] == 10.0
    assert leader["leader_filter_components"]["extension_penalty"] == 0.0
    assert state["extension_risk"] == "low"
    assert state["router_queue"] == "actionable_now"
    assert report["extension_feature_sources"]["selector_count"] == 1


def test_panel_fallback_fills_leader_filter_core_fields_and_risk_quality():
    row = _base_row(
        ticker="AMD",
        entry_price=None,
        stop_price=None,
        active_factor_values={"flow_score": 72.0},
        tier_payload={"selection_score_v2": 60.0},
    )

    report = build_opportunity_state_snapshot(
        as_of="2026-06-16",
        selector_rows=[row],
        universe_rows=[{"ticker": "AMD", "universe_tier": "CORE"}],
        theme_metadata_by_ticker={"AMD": {"theme_family": "compute"}},
        extension_features_by_ticker={
            "AMD": {
                "rs_score": 74.0,
                "momentum": 63.0,
                "liquidity_score": 75.0,
                "liquidity": 75.0,
                "event_quality": 50.0,
                "rotation_alignment": 50.0,
                "extension_score": 22.0,
                "extension_penalty": 0.0,
                "chasing_penalty_bucket": "none",
                "stop_distance_pct": 0.09,
                "entry_price_fallback": 120.0,
                "stop_price_fallback": 109.2,
                "extension_feature_source": "panel_fallback",
            }
        },
    )

    state = report["rows"][0]
    leader = state["components"]["leader_filter"]["leader_filter_components"]
    assert leader["rs_score"] == 74.0
    assert leader["momentum"] == 63.0
    assert leader["liquidity"] == 75.0
    assert state["risk_quality"] == "acceptable"
    assert state["entry_quality"] == "entry_ready"
    assert report["input_coverage"]["rs_score"]["present_count"] == 1
    assert report["input_coverage"]["momentum"]["present_count"] == 1
    assert report["input_coverage"]["rotation_alignment"]["present_count"] == 1
    assert report["input_coverage"]["event_quality"]["present_count"] == 1


def test_build_snapshot_report_uses_panel_extension_features_for_full_pool(tmp_path):
    selector_path = tmp_path / "selector.json"
    universe_path = tmp_path / "universe.json"
    theme_path = tmp_path / "theme.json"
    setup_path = tmp_path / "setup.json"
    regime_path = tmp_path / "regime.json"
    panel_path = tmp_path / "pool.csv"

    active = dict(_base_row()["active_factor_values"])
    active.pop("extension_score")
    active.pop("extension_penalty")
    active.pop("chasing_penalty_bucket")
    selector_path.write_text(
        json.dumps({"as_of": "2026-06-16", "rows": [_base_row(ticker="NVDA", active_factor_values=active)]}),
        encoding="utf-8",
    )
    universe_path.write_text(
        json.dumps({"universe": [{"ticker": "NVDA", "universe_tier": "CORE"}]}),
        encoding="utf-8",
    )
    theme_path.write_text(json.dumps({"tickers": [{"ticker": "NVDA", "theme_family": "compute"}]}), encoding="utf-8")
    setup_path.write_text(json.dumps({"setups": []}), encoding="utf-8")
    regime_path.write_text(
        json.dumps({"daily_counts": [{"as_of": "2026-06-16", "regime": "risk_on"}]}),
        encoding="utf-8",
    )

    with panel_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["ticker", "date", "open", "high", "low", "close", "volume"])
        writer.writeheader()
        for day in range(1, 61):
            close = 100.0 if day <= 50 else 120.0
            writer.writerow(
                {
                    "ticker": "NVDA",
                    "date": f"2026-04-{day:02d}" if day <= 30 else f"2026-05-{day - 30:02d}",
                    "open": close,
                    "high": round(close * 1.02, 3),
                    "low": round(close * 0.98, 3),
                    "close": close,
                    "volume": 1_000_000,
                }
            )

    report = build_snapshot_report(
        selector_artifact=selector_path,
        universe=universe_path,
        theme_metadata=theme_path,
        setup_maturity=setup_path,
        regime_report=regime_path,
        pool_daily_prices=panel_path,
    )

    state = report["rows"][0]
    assert report["input_coverage"]["extension_score"]["coverage_rate"] == 1.0
    assert report["extension_feature_sources"]["panel_fallback_count"] == 1
    assert state["extension_risk"] == "high"
    assert state["router_queue"] == "extended_do_not_chase"


def test_render_markdown_includes_guardrails_and_queue_counts():
    report = {
        "as_of": "2026-06-16",
        "source_contract": "opportunity_state_snapshot_v0",
        "success_guardrail": "forward_attribution_is_sanity_check_not_success_gate",
        "execution_guardrail": "observation_only_no_ranking_gate_sizing_or_broker_use",
        "coverage": {
            "ticker_count": 2,
            "missing_theme_family_count": 1,
            "theme_family_coverage_rate": 0.5,
            "review_required_theme_metadata_count": 1,
        },
        "input_coverage": {
            "rs_score": {"present_count": 2, "total_count": 2, "coverage_rate": 1.0},
            "setup_maturity_stage": {"present_count": 0, "total_count": 2, "coverage_rate": 0.0},
        },
        "extension_feature_sources": {
            "selector_count": 1,
            "panel_fallback_count": 1,
            "missing_count": 0,
            "total_count": 2,
        },
        "theme_family_counts": {"compute": 1, "unclassified": 1},
        "theme_queue_summary": {"compute": {"actionable_now": 1}},
        "router_queue_counts": {"actionable_now": 1, "extended_do_not_chase": 1},
        "rows": [],
    }

    markdown = render_opportunity_state_snapshot_markdown(report)

    assert "# Opportunity State Snapshot v0" in markdown
    assert "forward_attribution_is_sanity_check_not_success_gate" in markdown
    assert "theme_family_coverage_rate: `0.5`" in markdown
    assert "## Input Coverage" in markdown
    assert "## Extension Feature Sources" in markdown
    assert "panel_fallback_count: `1`" in markdown
    assert "## Theme Queue Summary" in markdown
    assert "| compute | actionable_now | 1 |" in markdown
    assert "| setup_maturity_stage | 0 | 2 | 0.0 |" in markdown
    assert "| actionable_now | 1 |" in markdown
    assert "| extended_do_not_chase | 1 |" in markdown
