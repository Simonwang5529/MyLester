from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from mypeice.api import main
from mypeice.agents.investment.discovery import EMOTION_DYNAMIC_UNIVERSE
from mypeice.agents.investment.opportunity_grader import OpportunityScorecard
from mypeice.agents.investment.opportunity_scorecard_store import OpportunityScorecardStore
from mypeice.agents.investment.shadow_live.candidates import build_phase13_candidates
from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.universe_bridge import (
    UniverseBridgeInputs,
    build_current_universe,
    write_current_universe,
)
from mypeice.agents.investment.universe_split import (
    CORE_TIER,
    build_universe_eligibility,
    core_tickers,
    load_extended_universe,
)


RUN_TS = datetime(2026, 6, 10, 14, 45, tzinfo=timezone.utc)


def test_universe_config_keeps_core_and_extended_disjoint_and_promotes_tsm_to_core() -> None:
    core = set(core_tickers())
    extended = set(load_extended_universe())

    assert "TSM" in core
    assert build_universe_eligibility("TSM").universe_tier == CORE_TIER
    assert sorted(core & extended) == []


def test_serenity_bottleneck_candidates_are_core_eligible_after_promotion() -> None:
    candidates = {"COHR", "LITE", "GLW", "MOD", "MYRG", "CLS"}
    core = set(core_tickers())
    extended = set(load_extended_universe())

    assert candidates <= set(EMOTION_DYNAMIC_UNIVERSE)
    assert candidates <= core
    assert candidates.isdisjoint(extended)

    for ticker in candidates:
        eligibility = build_universe_eligibility(ticker)
        assert eligibility.universe_tier == "CORE"
        assert eligibility.watch_only is False
        assert eligibility.paper_trade_eligible is True
        assert eligibility.top3_eligible is True
        assert eligibility.actionable_eligible is True


def test_current_universe_artifact_tracks_required_fields_and_coverage(tmp_path: Path) -> None:
    payload = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["MRVL", "ZZZEXT"],
            seed_universe=["ZZZEXT"],
            price_panel_request_tickers=["MRVL"],
            quote_available_tickers=["MRVL"],
            scorecard_tickers=["MRVL"],
            shadow_live_tickers=["MRVL"],
            added_at=RUN_TS,
        )
    )

    artifact = write_current_universe(payload, tmp_path / "current_universe.json")
    written = json.loads(artifact.read_text(encoding="utf-8"))
    mrvl = next(row for row in written["universe"] if row["ticker"] == "MRVL")

    assert {
        "ticker",
        "source",
        "source_reason",
        "added_at",
        "ttl_days",
        "price_data_available",
        "quote_available",
        "scorecard_seen",
        "shadow_live_seen",
        "universe_tier",
        "core_layer",
        "top3_eligible",
        "actionable_eligible",
        "paper_trade_eligible",
        "watch_only",
    } <= set(mrvl)
    assert mrvl["source"] == "EMOTION_DYNAMIC_UNIVERSE"
    assert mrvl["universe_tier"] == "CORE"
    assert mrvl["top3_eligible"] is True
    assert mrvl["paper_trade_eligible"] is True
    assert mrvl["price_data_available"] is True
    assert mrvl["quote_available"] is True
    assert mrvl["scorecard_seen"] is True
    assert mrvl["shadow_live_seen"] is True
    assert written["coverage_report"]["dynamic_universe_count"] == 2
    assert written["coverage_report"]["core_universe_count"] == 1
    assert written["coverage_report"]["extended_universe_count"] == 1
    assert written["coverage_report"]["price_panel_coverage_rate"] == 0.5
    assert written["coverage_report"]["scorecard_coverage_rate"] == 0.5
    assert written["coverage_report"]["shadow_live_quote_coverage_rate"] == 0.5
    assert written["coverage_report"]["missing_by_stage"]["price_panel"] == ["ZZZEXT"]


def test_mrvl_emotion_dynamic_universe_flows_into_all_phase13b_stages() -> None:
    assert "MRVL" in EMOTION_DYNAMIC_UNIVERSE
    payload = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=EMOTION_DYNAMIC_UNIVERSE,
            seed_universe=[*EMOTION_DYNAMIC_UNIVERSE, "NVDA"],
            price_panel_request_tickers=["MRVL", "NVDA"],
            quote_available_tickers=["MRVL"],
            scorecard_tickers=["MRVL"],
            shadow_live_tickers=["MRVL"],
            added_at=RUN_TS,
        )
    )

    mrvl = next(row for row in payload["universe"] if row["ticker"] == "MRVL")
    assert mrvl["source"] == "EMOTION_DYNAMIC_UNIVERSE"
    assert mrvl["universe_tier"] == "CORE"
    assert mrvl["core_layer"] == "L1"
    assert mrvl["price_data_available"] is True
    assert mrvl["quote_available"] is True
    assert mrvl["scorecard_seen"] is True
    assert mrvl["shadow_live_seen"] is True


def test_phase13_candidates_include_universe_bridge_diagnostics_for_quote_requests(
    tmp_path: Path,
) -> None:
    store = OpportunityScorecardStore(InvestmentStore(tmp_path / "investment.sqlite3"))
    scorecard = OpportunityScorecard(
        as_of="2026-06-10",
        generated_at=RUN_TS.isoformat(),
        account_value=45_000,
        market_regime="Neutral",
        session_state="regular_intraday",
        day_verdict="watch_day",
        top_action=None,
        s_opportunities=[],
        a_opportunities=[],
        b_opportunities=[],
        c_watch=[],
        full_candidate_count=0,
        selected_count=0,
        rejected_count=0,
        universe_sources={},
        rs_ranking=[],
        rules_fired=[],
    )
    store.save(scorecard, {})
    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["MRVL"],
            seed_universe=["MRVL"],
            price_panel_request_tickers=["MRVL"],
            quote_available_tickers=[],
            scorecard_tickers=["MRVL"],
            shadow_live_tickers=[],
            added_at=RUN_TS,
        )
    )

    result = build_phase13_candidates(
        limit=5,
        include_diagnostics=True,
        store=store,
        current_universe=current_universe,
    )

    tickers = {row["ticker"] for row in result["candidates"]}
    mrvl = next(row for row in result["candidates"] if row["ticker"] == "MRVL")
    assert "MRVL" in tickers
    assert "MRVL" in result["shadow_live_quote_request_tickers"]
    assert mrvl["signal_state"] == "WATCH"
    assert mrvl["universe_tier"] == "CORE"
    assert mrvl["diagnostic_reason"] == "dynamic_universe_bridge"


def test_extended_universe_actionable_rows_are_watch_only() -> None:
    class FakeStore:
        def get_candidates(self):
            return [
                {
                    "ticker": "ZZZEXT",
                    "rank_overall": 1,
                    "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                    "protocol_name": "risky_bucket_followthrough_protocol",
                    "score_json": "{}",
                    "evidence_json": "{}",
                }
            ]

    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["ZZZEXT"],
            seed_universe=["ZZZEXT"],
            price_panel_request_tickers=["ZZZEXT"],
            quote_available_tickers=["ZZZEXT"],
            scorecard_tickers=["ZZZEXT"],
            shadow_live_tickers=["ZZZEXT"],
            added_at=RUN_TS,
        )
    )

    result = build_phase13_candidates(
        limit=5,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=current_universe,
    )

    row = result["candidates"][0]
    assert row["ticker"] == "ZZZEXT"
    assert row["signal_state"] == "WATCH"
    assert row["original_signal_state"] == "ACTIONABLE_SMALL_TRADE"
    assert row["diagnostic_reason"] == "extended_watch_only"
    assert row["universe_tier"] == "EXTENDED"
    assert row["deployment_class"] == "EXTENDED_WATCH_ONLY"
    assert row["paper_trade_eligible"] is False


def test_daily_selected_top3_candidate_bridges_to_initial_probe_without_grader_probe_action() -> None:
    class FakeStore:
        def get_candidates(self):
            return [
                {
                    "ticker": "MRVL",
                    "rank_overall": 1,
                    "selected": 1,
                    "action": "watch",
                    "score_json": json.dumps({"session_state": "regular_intraday"}),
                    "evidence_json": json.dumps(
                        {
                            "entry_state": "CONSTRUCTIVE",
                            "entry_price": 78.5,
                            "stop_price": 74.0,
                            "liquidity_score": 62.0,
                            "unified_score_payload": {"short_horizon_score": 61.0},
                        }
                    ),
                }
            ]

    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["MRVL"],
            seed_universe=["MRVL"],
            price_panel_request_tickers=["MRVL"],
            quote_available_tickers=["MRVL"],
            scorecard_tickers=["MRVL"],
            shadow_live_tickers=["MRVL"],
            added_at=RUN_TS,
        )
    )

    result = build_phase13_candidates(
        limit=5,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=current_universe,
    )

    mrvl = result["candidates"][0]
    assert mrvl["signal_state"] == "ACTIONABLE_SMALL_TRADE"
    assert mrvl["protocol_name"] == "risky_bucket_followthrough_protocol"
    assert mrvl["execution_tier"] == "initial_probe"
    assert mrvl["initial_position_pct"] == 0.02
    assert mrvl["deployment_class"] == "CORE_DEPLOYABLE"
    assert mrvl["daily_selected"] is True
    assert mrvl["initial_probe_eligible"] is True
    assert mrvl["initial_probe_block_reason"] is None
    assert mrvl["followthrough_add_eligible"] is False
    assert mrvl["phase12e_compatibility_flag"] is True


def test_daily_bridge_uses_first_current_universe_selected_cluster_not_absolute_rank() -> None:
    class FakeStore:
        def get_candidates(self):
            return [
                {
                    "ticker": "OLD1",
                    "rank_overall": 1,
                    "selected": 1,
                    "action": "watch",
                    "score_json": json.dumps({"session_state": "regular_intraday"}),
                    "evidence_json": json.dumps(
                        {
                            "entry_state": "CONSTRUCTIVE",
                            "entry_price": 78.5,
                            "stop_price": 74.0,
                            "liquidity_score": 62.0,
                            "unified_score_payload": {"short_horizon_score": 61.0},
                        }
                    ),
                },
                {
                    "ticker": "MRVL",
                    "rank_overall": 4,
                    "selected": 1,
                    "action": "watch",
                    "score_json": json.dumps({"session_state": "regular_intraday"}),
                    "evidence_json": json.dumps(
                        {
                            "entry_state": "CONSTRUCTIVE",
                            "entry_price": 78.5,
                            "stop_price": 74.0,
                            "liquidity_score": 62.0,
                            "unified_score_payload": {"short_horizon_score": 61.0},
                        }
                    ),
                }
            ]

    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["MRVL"],
            seed_universe=["MRVL"],
            price_panel_request_tickers=["MRVL"],
            quote_available_tickers=["MRVL"],
            scorecard_tickers=["MRVL"],
            shadow_live_tickers=["MRVL"],
            added_at=RUN_TS,
        )
    )

    result = build_phase13_candidates(
        limit=5,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=current_universe,
    )

    mrvl = result["candidates"][0]
    assert mrvl["signal_state"] == "ACTIONABLE_SMALL_TRADE"
    assert mrvl["initial_probe_eligible"] is True
    assert mrvl["initial_probe_block_reason"] is None
    assert mrvl["first_cluster_flag"] is True
    assert mrvl["mapping_rule"] == "daily_selected_first_cluster_to_initial_probe"


def test_daily_bridge_rejects_selected_names_after_first_cluster_break() -> None:
    class FakeStore:
        def get_candidates(self):
            return [
                {
                    "ticker": "MRVL",
                    "rank_overall": 4,
                    "selected": 1,
                    "action": "watch",
                    "score_json": json.dumps({"session_state": "regular_intraday"}),
                    "evidence_json": json.dumps(
                        {
                            "entry_state": "CONSTRUCTIVE",
                            "entry_price": 78.5,
                            "stop_price": 74.0,
                            "liquidity_score": 62.0,
                            "unified_score_payload": {"short_horizon_score": 61.0},
                        }
                    ),
                },
                {
                    "ticker": "AMD",
                    "rank_overall": 5,
                    "selected": 0,
                    "action": "watch",
                    "score_json": json.dumps({"session_state": "regular_intraday"}),
                    "evidence_json": json.dumps(
                        {
                            "entry_state": "CONSTRUCTIVE",
                            "entry_price": 78.5,
                            "stop_price": 74.0,
                            "liquidity_score": 62.0,
                            "unified_score_payload": {"short_horizon_score": 61.0},
                        }
                    ),
                },
                {
                    "ticker": "ANET",
                    "rank_overall": 6,
                    "selected": 1,
                    "action": "watch",
                    "score_json": json.dumps({"session_state": "regular_intraday"}),
                    "evidence_json": json.dumps(
                        {
                            "entry_state": "CONSTRUCTIVE",
                            "entry_price": 78.5,
                            "stop_price": 74.0,
                            "liquidity_score": 62.0,
                            "unified_score_payload": {"short_horizon_score": 61.0},
                        }
                    ),
                },
            ]

    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["MRVL", "AMD", "ANET"],
            seed_universe=["MRVL", "AMD", "ANET"],
            price_panel_request_tickers=["MRVL", "AMD", "ANET"],
            quote_available_tickers=["MRVL", "AMD", "ANET"],
            scorecard_tickers=["MRVL", "AMD", "ANET"],
            shadow_live_tickers=["MRVL", "AMD", "ANET"],
            added_at=RUN_TS,
        )
    )

    result = build_phase13_candidates(
        limit=5,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=current_universe,
    )

    by_ticker = {row["ticker"]: row for row in result["candidates"]}
    assert by_ticker["MRVL"]["first_cluster_flag"] is True
    assert by_ticker["MRVL"]["signal_state"] == "ACTIONABLE_SMALL_TRADE"
    assert by_ticker["ANET"]["first_cluster_flag"] is False
    assert by_ticker["ANET"]["signal_state"] == "WATCH"
    assert by_ticker["ANET"]["initial_probe_block_reason"] == "rank_over_initial_probe_limit"


def test_extended_raw_daily_probe_becomes_alpha_qualified_without_core_promotion(tmp_path: Path) -> None:
    class FakeStore:
        def get_candidates(self):
            return [
                {
                    "ticker": "ZZZEXT",
                    "rank_overall": 1,
                    "selected": 1,
                    "action": "watch",
                    "score_json": json.dumps({"session_state": "regular_intraday"}),
                    "evidence_json": json.dumps(
                        {
                            "entry_state": "CONSTRUCTIVE",
                            "entry_price": 78.5,
                            "stop_price": 74.0,
                            "liquidity_score": 62.0,
                        }
                    ),
                }
            ]

    raw_signal_path = tmp_path / "phase12e_percent_sizing_report.json"
    raw_signal_path.write_text(
        json.dumps(
            {
                "trade_ledgers": {
                    "top3_2pct": [
                        {
                            "entry_date": "2026-06-10",
                            "ticker": "ZZZEXT",
                            "rank": 1,
                            "short_horizon_score": 64.0,
                            "risk_bucket": "normal",
                            "initial_position_pct": 0.02,
                            "add_position_pct": 0.01,
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["ZZZEXT"],
            seed_universe=["ZZZEXT"],
            price_panel_request_tickers=["ZZZEXT"],
            quote_available_tickers=["ZZZEXT"],
            scorecard_tickers=["ZZZEXT"],
            shadow_live_tickers=["ZZZEXT"],
            added_at=RUN_TS,
        )
    )

    result = build_phase13_candidates(
        limit=5,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=current_universe,
        phase12e_raw_signal_path=raw_signal_path,
    )

    row = result["candidates"][0]
    assert row["ticker"] == "ZZZEXT"
    assert row["signal_state"] == "ACTIONABLE_SMALL_TRADE"
    assert row["deployment_class"] == "EXTENDED_ALPHA_QUALIFIED"
    assert row["universe_tier"] == "EXTENDED"
    assert row["paper_trade_eligible"] is False
    assert row["daily_eligible"] is True
    assert row["core_deployable_eligible"] is False


def test_phase13_candidates_use_phase12e_raw_signal_when_scorecard_lacks_short_horizon_score(
    tmp_path: Path,
) -> None:
    class FakeStore:
        def get_candidates(self):
            return [
                {
                    "ticker": "MRVL",
                    "rank_overall": 1,
                    "selected": 1,
                    "action": "watch",
                    "score_json": json.dumps({"session_state": "regular_intraday"}),
                    "evidence_json": json.dumps(
                        {
                            "entry_state": "CONSTRUCTIVE",
                            "entry_price": 78.5,
                            "stop_price": 74.0,
                            "liquidity_score": 62.0,
                        }
                    ),
                }
            ]

    raw_signal_path = tmp_path / "phase12e_percent_sizing_report.json"
    raw_signal_path.write_text(
        json.dumps(
            {
                "trade_ledgers": {
                    "top3_2pct": [
                        {
                            "entry_date": "2026-06-10",
                            "ticker": "MRVL",
                            "rank": 1,
                            "short_horizon_score": 64.0,
                            "risk_bucket": "normal",
                            "initial_position_pct": 0.02,
                            "add_position_pct": 0.01,
                            "add_allowed": True,
                            "forward_3d": 0.50,
                            "mae": -0.01,
                            "net_return": 0.50,
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["MRVL"],
            seed_universe=["MRVL"],
            price_panel_request_tickers=["MRVL"],
            quote_available_tickers=["MRVL"],
            scorecard_tickers=["MRVL"],
            shadow_live_tickers=["MRVL"],
            added_at=RUN_TS,
        )
    )

    result = build_phase13_candidates(
        limit=5,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=current_universe,
        phase12e_raw_signal_path=raw_signal_path,
    )

    mrvl = result["candidates"][0]
    assert mrvl["signal_state"] == "ACTIONABLE_SMALL_TRADE"
    assert mrvl["execution_tier"] == "initial_probe"
    assert mrvl["short_horizon_score"] == 64.0
    assert mrvl["raw_signal_source"] == "phase12e_raw_signal"
    assert mrvl["initial_position_pct"] == 0.02
    assert mrvl["followthrough_add_eligible"] is True
    assert "forward_3d" not in mrvl
    assert "mae" not in mrvl
    assert "net_return" not in mrvl


def test_phase13_candidates_emit_execution_ready_contract_fields(tmp_path: Path) -> None:
    class FakeStore:
        def get_candidates(self):
            return [
                {
                    "ticker": "MRVL",
                    "rank_overall": 1,
                    "selected": 1,
                    "action": "watch",
                    "score_json": json.dumps({"session_state": "regular_intraday"}),
                    "evidence_json": json.dumps(
                        {
                            "entry_state": "CONSTRUCTIVE",
                            "entry_price": 78.5,
                            "stop_price": 74.0,
                            "liquidity_score": 62.0,
                        }
                    ),
                }
            ]

    raw_signal_path = tmp_path / "phase12e_percent_sizing_report.json"
    raw_signal_path.write_text(
        json.dumps(
            {
                "trade_ledgers": {
                    "top3_2pct": [
                        {
                            "entry_date": "2026-06-10",
                            "ticker": "MRVL",
                            "rank": 1,
                            "short_horizon_score": 64.0,
                            "risk_bucket": "normal",
                            "initial_position_pct": 0.02,
                            "add_position_pct": 0.01,
                            "add_allowed": True,
                        }
                    ]
                }
            }
        ),
        encoding="utf-8",
    )
    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["MRVL"],
            seed_universe=["MRVL"],
            price_panel_request_tickers=["MRVL"],
            quote_available_tickers=["MRVL"],
            scorecard_tickers=["MRVL"],
            shadow_live_tickers=["MRVL"],
            added_at=RUN_TS,
        )
    )

    result = build_phase13_candidates(
        limit=5,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=current_universe,
        phase12e_raw_signal_path=raw_signal_path,
    )

    row = result["candidates"][0]
    assert {
        "ticker",
        "rank",
        "signal_state",
        "protocol_name",
        "execution_tier",
        "raw_signal_source",
        "short_horizon_score",
        "entry_price",
        "stop_price",
        "liquidity_score",
        "initial_probe_eligible",
        "initial_probe_block_reason",
        "followthrough_add_eligible",
        "followthrough_block_reason",
        "phase12e_compatibility_flag",
        "setup_family",
        "setup_subtype",
        "setup_quality_score",
        "setup_quality_components",
        "score_role",
        "selector_alpha_status",
        "deployment_class",
        "deployment_block_reason",
    } <= set(row)
    assert row["raw_signal_source"] == "phase12e_raw_signal"
    assert row["setup_family"] in {
        "momentum_breakout",
        "stage2_pullback",
        "episodic_pivot",
        "theme_rotation",
        "extended_momentum_risk",
        "unclassified",
    }
    assert row["score_role"] == "coarse_filter_only"
    assert row["selector_alpha_status"] == "not_validated_for_ranking"


def test_outside_current_universe_rows_do_not_request_quotes() -> None:
    class FakeStore:
        def get_candidates(self):
            return [
                {
                    "ticker": "AMPG",
                    "rank_overall": 1,
                    "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
                    "protocol_name": "risky_bucket_followthrough_protocol",
                    "score_json": "{}",
                    "evidence_json": "{}",
                }
            ]

    current_universe = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["MRVL"],
            seed_universe=["MRVL"],
            price_panel_request_tickers=["MRVL"],
            quote_available_tickers=["MRVL"],
            scorecard_tickers=["MRVL"],
            shadow_live_tickers=["MRVL"],
            added_at=RUN_TS,
        )
    )

    result = build_phase13_candidates(
        limit=5,
        include_diagnostics=True,
        store=FakeStore(),
        current_universe=current_universe,
    )

    assert "AMPG" not in {row["ticker"] for row in result["candidates"]}
    assert "AMPG" not in result["shadow_live_quote_request_tickers"]
    assert result["skipped_preview"][0]["reason"] == "outside_current_universe"


def test_current_universe_api_returns_dashboard_payload(tmp_path: Path, monkeypatch) -> None:
    payload = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=["MRVL"],
            seed_universe=["MRVL"],
            price_panel_request_tickers=["MRVL"],
            quote_available_tickers=["MRVL"],
            scorecard_tickers=["MRVL"],
            shadow_live_tickers=["MRVL"],
            added_at=RUN_TS,
        )
    )
    path = write_current_universe(payload, tmp_path / "current_universe.json")
    monkeypatch.setattr(main, "_CURRENT_UNIVERSE_PATH", path)

    response = TestClient(main.app).get("/investment/universe/current")

    assert response.status_code == 200
    body = response.json()
    assert body["available"] is True
    assert body["coverage_report"]["dynamic_universe_count"] == 1
    assert body["split_report"]["core_universe_count"] == 1
    assert body["mrvl"]["ticker"] == "MRVL"
    assert body["mrvl"]["universe_tier"] == "CORE"
    assert body["mrvl"]["quote_available"] is True
