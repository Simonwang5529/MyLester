from mypeice.agents.investment.shadow_live.command_center_view import (
    QUEUE_DISPLAY_ORDER,
    build_command_center_view,
)


def _snapshot():
    def row(ticker, queue, theme, rank=None):
        return {
            "ticker": ticker,
            "router_queue": queue,
            "theme_family": theme,
            "stage_state": "STAGE_2_ADVANCE",
            "setup_state": "momentum_breakout",
            "entry_quality": "entry_ready",
            "extension_risk": "low",
            "risk_quality": "good",
            "reasons": [f"setup:momentum_breakout"],
            "components": {"source_rank": rank, "source_score": 80.0},
        }

    return {
        "as_of": "2026-06-16",
        "market_regime": "risk_on",
        "rows": [
            row("VRT", "extended_do_not_chase", "power-cooling-energy", rank=1),
            row("SMCI", "extended_do_not_chase", "power-cooling-energy", rank=2),
            row("ETN", "extended_do_not_chase", "power-cooling-energy", rank=3),
            row("NVDA", "entry_ready_pullback", "compute", rank=4),
            row("TEM", "no_current_edge", "compute-review"),
        ],
    }


def _journal():
    return {
        "entries": [
            {
                "as_of": "2026-06-16",
                "engine_view": {"market_regime": "risk_on", "entry_ready_pullback": ["NVDA"]},
                "human_decision": {"action": None, "rationale": None},
            }
        ]
    }


def test_queues_built_in_display_order_with_membership():
    view = build_command_center_view(snapshot=_snapshot(), journal=_journal())
    queues = {q["queue"]: q for q in view["queues"]}
    # display order is decision-relevant first, fixed
    assert [q["queue"] for q in view["queues"]] == QUEUE_DISPLAY_ORDER
    assert queues["entry_ready_pullback"]["tickers"][0]["ticker"] == "NVDA"
    assert queues["extended_do_not_chase"]["count"] == 3


def test_ticker_card_carries_source_rank_as_context_not_ranking():
    view = build_command_center_view(snapshot=_snapshot(), journal=_journal())
    nvda = next(
        t for q in view["queues"] for t in q["tickers"] if t["ticker"] == "NVDA"
    )
    assert nvda["source_rank"] == 4  # reference context only
    assert nvda["theme_family"] == "compute"
    # the view must NOT expose a ranked top-N ordering field
    assert "ranked_top_picks" not in view


def test_theme_crowding_flag():
    view = build_command_center_view(snapshot=_snapshot(), journal=_journal())
    themes = {t["theme_family"]: t for t in view["themes"]}
    # 3/3 power-cooling names extended -> crowded
    assert themes["power-cooling-energy"]["crowded"] is True
    assert themes["compute"]["crowded"] is False


def test_journal_auto_drafts_for_today_when_human_has_not_recorded():
    """When the live snapshot has advanced past the last human entry, the panel
    shows an assistant draft FOR TODAY (always current) — never the stale date,
    never a 'fill me' nag."""
    snapshot = {**_snapshot(), "as_of": "2026-06-23"}  # live snapshot advanced
    view = build_command_center_view(snapshot=snapshot, journal=_journal())  # human only to 6/16
    j = view["journal"]
    assert j["as_of"] == "2026-06-23"
    assert j["pending"] is False
    assert j["drafted_by_assistant"] is True
    assert j["human_recorded"] is False
    assert j["assistant_decision"]["action"] == "HOLD"
    assert j["assistant_decision"]["source"] == "assistant_draft_v0"


def test_persisted_llm_draft_for_today_is_preferred_over_live_deterministic():
    """If the daily refresh persisted an LLM draft for today, the panel shows it
    instead of recomputing the deterministic one."""
    snapshot = {**_snapshot(), "as_of": "2026-06-23"}
    journal = {
        "entries": [
            {
                "as_of": "2026-06-23",
                "engine_view": {},
                "human_decision": {"action": None},
                "assistant_decision": {
                    "action": "HOLD",
                    "rationale": "LLM: themes crowded, no fresh leadership; stand pat.",
                    "source": "assistant_draft_llm",
                },
            }
        ]
    }
    view = build_command_center_view(snapshot=snapshot, journal=journal)
    j = view["journal"]
    assert j["drafted_by_assistant"] is True
    assert j["draft_source"] == "assistant_draft_llm"
    assert "LLM:" in j["assistant_decision"]["rationale"]
    ops = view["daily_operations_summary"]
    assert ops["source"] == "assistant_draft_llm"
    assert ops["action"] == "HOLD"
    assert "LLM:" in ops["copy"]


def test_daily_operations_summary_does_not_expose_unknown_regime():
    snapshot = {**_snapshot(), "as_of": "2026-06-24", "market_regime": "unknown"}
    view = build_command_center_view(snapshot=snapshot, journal={"entries": []})
    ops = view["daily_operations_summary"]
    assert ops["regime"]["available"] is False
    assert ops["regime"]["label"] == "Regime feed unavailable"
    assert "market regime is unknown" not in ops["copy"]
    assert "hold-primary-defensive" in ops["copy"]


def test_journal_assistant_draft_is_defensive_in_risk_off():
    snapshot = {**_snapshot(), "as_of": "2026-06-23", "market_regime": "risk_off"}
    view = build_command_center_view(snapshot=snapshot, journal={"entries": []})
    assert view["journal"]["assistant_decision"]["action"] == "DEFENSIVE_HOLD"


def test_human_decision_overrides_assistant_draft_for_today():
    snapshot = {**_snapshot(), "as_of": "2026-06-23"}
    journal = {
        "entries": [
            {"as_of": "2026-06-16", "engine_view": {}, "human_decision": {"action": "hold"}},
            {
                "as_of": "2026-06-23",
                "engine_view": {"market_regime": "risk_on"},
                "human_decision": {"action": "add", "rationale": "pullback"},
            },
        ]
    }
    view = build_command_center_view(snapshot=snapshot, journal=journal)
    j = view["journal"]
    assert j["as_of"] == "2026-06-23"
    assert j["pending"] is False
    assert j["human_recorded"] is True
    assert j["drafted_by_assistant"] is False
    assert j["human_decision"]["action"] == "add"


def test_view_exposes_setup_first_product_layer_without_execution_promotion():
    setup_summary = {
        "aggregation": "daily_mean_by_as_of",
        "interpretation": "observation_only_not_execution_rule",
        "families": {
            "theme_rotation": {
                "day_count": 16,
                "candidate_count": 975,
                "selected_count": 0,
                "eligible_rejected_count": 0,
                "rejected_winner_count": 0,
                "hard_stop_loser_count": 0,
                "avg_fwd_5d_alpha_vs_qqq": 0.012,
                "avg_fwd_10d_alpha_vs_qqq": 0.011,
                "avg_stop_distance_pct": 0.08,
            }
        },
    }
    view = build_command_center_view(
        snapshot=_snapshot(),
        journal=_journal(),
        setup_family_summary=setup_summary,
    )

    assert view["product_positioning"] == {
        "primary_interface": "ai_infra_setup_first_swing_trader",
        "execution_base": "phase13_current_logic_preserved",
        "score_rank_role": "auxiliary_tiebreaker_and_warning_only",
        "setup_family_role": "product_interface_and_forward_research_unit",
    }
    assert view["swing_trader"]["playbook"][0]["ticker"] == "NVDA"
    assert view["swing_trader"]["playbook"][0]["trade_plan"]["buy_zone"].startswith(
        "Derived by Phase13/VWAP entry base only"
    )
    assert view["setup_research"]["status"] == "measurement_only"
    assert view["setup_research"]["interpretation"] == "observation_only_not_execution_rule"
    assert view["setup_research"]["families"][0]["setup_family"] == "theme_rotation"


def test_view_exposes_setup_first_replay_payload_without_promoting_execution():
    replay = {
        "evidence_grade": "membership_timeline_reconstruction_not_true_pit_universe",
        "runs": [
            {
                "membership_mode": "price_listed",
                "portfolio_total_return": 0.291229,
                "snapshot_count": 117,
            }
        ],
    }
    view = build_command_center_view(
        snapshot=_snapshot(),
        journal=_journal(),
        setup_first_replay=replay,
    )

    assert view["setup_first_replay"]["evidence_grade"] == "membership_timeline_reconstruction_not_true_pit_universe"
    assert view["setup_first_replay"]["runs"][0]["membership_mode"] == "price_listed"
    assert view["product_positioning"]["execution_base"] == "phase13_current_logic_preserved"
