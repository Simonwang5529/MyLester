from mypeice.agents.investment.shadow_live.lester_overlay_readiness_gate import (
    build_lester_overlay_readiness_gate,
    render_lester_overlay_readiness_markdown,
)


def test_short_pit_supply_blocks_powered_full_lester_overlay():
    pit_audit = {
        "best_source": {
            "source_root": "runtime/backtests/daily_selector_artifacts",
            "unique_day_count": 32,
            "start_date": "2026-05-01",
            "end_date": "2026-06-16",
        },
        "horizon_requirements": {
            "5": {"required_unique_pit_days": 120},
            "10": {"required_unique_pit_days": 220},
            "21": {"required_unique_pit_days": 440},
        },
        "verdict": {"status": "PIT_SOURCE_AVAILABLE_BUT_NOT_POWERED"},
    }

    report = build_lester_overlay_readiness_gate(
        pit_audit=pit_audit,
        price_panel_summary={"start_date": "2024-01-02", "end_date": "2026-06-16", "n_days": 616},
        signal_only_sources=[
            {"path": "candidate_selection_dataset_signal_only.csv", "start_date": "2026-01-02", "end_date": "2026-05-14", "n_days": 92}
        ],
    )

    assert report["verdict"]["status"] == "NOT_POWERED_FOR_FULL_LESTER_OVERLAY"
    assert report["claim_gates"]["full_lester_overlay"]["provenance_tag"] == "replay_ready"
    assert report["claim_gates"]["full_lester_overlay"]["allowed"] is False
    assert report["claim_gates"]["full_lester_overlay"]["usable_days"] == 32
    assert report["claim_gates"]["price_only_regime_overlay"]["provenance_tag"] == "price_only"
    assert report["claim_gates"]["price_only_regime_overlay"]["allowed"] is True
    assert report["claim_gates"]["signal_only_state_research"]["provenance_tag"] == "signal_only"
    assert report["claim_gates"]["current_pool_as_historical_supply"]["provenance_tag"] == "hindsight_risk"
    assert report["claim_gates"]["current_pool_as_historical_supply"]["allowed"] is False


def test_render_readiness_markdown_is_a_thin_gate_not_a_reanalysis():
    report = {
        "verdict": {
            "status": "NOT_POWERED_FOR_FULL_LESTER_OVERLAY",
            "one_line": "Full Lester overlay is PIT-blocked; price-only regime overlay is allowed.",
        },
        "source_contract": "lester_overlay_readiness_gate_v1",
        "claim_gates": {
            "full_lester_overlay": {
                "provenance_tag": "replay_ready",
                "allowed": False,
                "usable_days": 32,
                "window": {"start_date": "2026-05-01", "end_date": "2026-06-16"},
                "reason": "Best PIT source has 32 days below the 120-day shortest gate.",
            },
            "price_only_regime_overlay": {
                "provenance_tag": "price_only",
                "allowed": True,
                "usable_days": 616,
                "window": {"start_date": "2024-01-02", "end_date": "2026-06-16"},
                "reason": "Uses only adjusted index and pool prices.",
            },
        },
    }

    markdown = render_lester_overlay_readiness_markdown(report)

    assert "# Lester Overlay Readiness Gate" in markdown
    assert "NOT_POWERED_FOR_FULL_LESTER_OVERLAY" in markdown
    assert "| full_lester_overlay | replay_ready | False | 32 | 2026-05-01 -> 2026-06-16 |" in markdown
    assert "| price_only_regime_overlay | price_only | True | 616 | 2024-01-02 -> 2026-06-16 |" in markdown
