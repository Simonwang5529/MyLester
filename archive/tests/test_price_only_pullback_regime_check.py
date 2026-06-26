from mypeice.agents.investment.shadow_live.price_only_pullback_regime_check import (
    PanelPriceProvider,
    build_pullback_regime_report,
    render_pullback_regime_markdown,
)


def test_panel_price_provider_clips_rows_to_requested_as_of_window():
    provider = PanelPriceProvider(
        {
            "AAA": [
                {"date": "2024-01-01", "close": 10},
                {"date": "2024-01-02", "close": 11},
                {"date": "2024-01-03", "close": 12},
            ]
        }
    )

    rows = provider.get_price_range("AAA", "2024-01-02", "2024-01-02")

    assert rows == [{"date": "2024-01-02", "close": 11}]


def test_pullback_regime_report_summarizes_pullback_candidates_by_regime():
    setup_snapshots = [
        {
            "as_of": "2024-01-02",
                "setups": [
                    {"ticker": "AAA", "stage": "STAGE_2_ADVANCE", "setup_label": "EARLY"},
                    {"ticker": "BBB", "stage": "STAGE_2_ADVANCE", "setup_label": "SETUP_READY"},
                ],
        },
        {
            "as_of": "2024-01-03",
            "setups": [
                {"ticker": "AAA", "stage": "STAGE_2_ADVANCE", "setup_label": "SETUP_READY"},
                {"ticker": "BBB", "stage": "STAGE_4_DECLINE", "setup_label": "NOT_SCORED"},
            ],
        },
        {
            "as_of": "2024-01-04",
            "setups": [
                {"ticker": "AAA", "stage": "STAGE_2_ADVANCE", "setup_label": "EXTENDED"},
                {"ticker": "BBB", "stage": "STAGE_2_ADVANCE", "setup_label": "EARLY"},
            ],
        },
    ]
    regime = [
        {"date": "2024-01-02", "signal_state": "risk_on"},
        {"date": "2024-01-03", "signal_state": "risk_off"},
        {"date": "2024-01-04", "signal_state": "risk_off"},
    ]

    report = build_pullback_regime_report(
        setup_snapshots=setup_snapshots,
        regime=regime,
        setup_source="historical_recomputed",
        regime_source="qqq_200dma",
    )

    assert report["source_contract"] == "price_only_pullback_regime_check_v0"
    assert report["success_guardrail"] == "pullback_regime_check_is_consistency_not_forward_edge"
    assert report["claim_scope"] == "price_only_setup_maturity_regime_consistency_not_full_lester_replay"
    assert report["decision_support_guardrail"] == "risk_off_pullbacks_are_structural_watch_not_buyable_dips"
    assert report["verdict"]["status"] == "PULLBACK_COHERENCE_SANITY_PASS"
    assert report["coverage"]["day_count"] == 3
    assert report["coverage"]["ticker_observation_count"] == 6
    assert report["regime_summary"]["risk_on"]["pullback_candidate_count"] == 2
    assert report["regime_summary"]["risk_on"]["pct_days_with_pullback"] == 1.0
    assert report["regime_summary"]["risk_off"]["pullback_candidate_count"] == 2
    assert report["regime_summary"]["risk_off"]["avg_pullback_per_day"] == 1.0
    assert report["daily_counts"][-1]["pullback_candidate_count"] == 1


def test_render_pullback_regime_markdown_includes_guardrails_and_summary():
    report = {
        "source_contract": "price_only_pullback_regime_check_v0",
        "success_guardrail": "pullback_regime_check_is_consistency_not_forward_edge",
        "decision_support_guardrail": "risk_off_pullbacks_are_structural_watch_not_buyable_dips",
        "claim_scope": "price_only_setup_maturity_regime_consistency_not_full_lester_replay",
        "verdict": {"status": "PULLBACK_COHERENCE_SANITY_PASS", "flags": []},
        "window": {"start_date": "2024-01-02", "end_date": "2024-01-04"},
        "coverage": {"day_count": 3, "ticker_observation_count": 6},
        "regime_summary": {
            "risk_on": {"day_count": 1, "pullback_candidate_count": 1, "avg_pullback_per_day": 1.0, "pct_days_with_pullback": 1.0},
            "risk_off": {"day_count": 2, "pullback_candidate_count": 2, "avg_pullback_per_day": 1.0, "pct_days_with_pullback": 1.0},
        },
        "daily_counts": [],
    }

    markdown = render_pullback_regime_markdown(report)

    assert "# Price-Only Pullback Regime Check v0" in markdown
    assert "pullback_regime_check_is_consistency_not_forward_edge" in markdown
    assert "risk_off_pullbacks_are_structural_watch_not_buyable_dips" in markdown
    assert "PULLBACK_COHERENCE_SANITY_PASS" in markdown
    assert "| risk_off | 2 | 2 | 1.0 | 1.0 |" in markdown
