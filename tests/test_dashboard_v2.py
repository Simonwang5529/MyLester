from __future__ import annotations

import json
from pathlib import Path

from mypeice.agents.investment.dashboard_v2 import ARTIFACT_FILES, DashboardV2Builder


class _Portfolio:
    def get_portfolio_summary(self, refresh_prices: bool = False):
        return {
            "total_value": 10000,
            "total_pnl": 500,
            "total_pnl_pct": 5,
            "sector_breakdown": {"Tech": 10000},
            "positions": [
                {
                    "ticker": "MSFT",
                    "current_value": 10000,
                    "unrealized_pnl": 500,
                    "pnl_pct": 5,
                    "weight_pct": 100,
                }
            ],
        }


class _Broker:
    def get_positions(self):
        return [
            {
                "broker": "schwab",
                "account_id_hash": "acct",
                "ticker": "MSFT",
                "quantity": 10,
                "market_value": 10000,
                "average_cost": 950,
                "current_price": 1000,
                "unrealized_pnl": 500,
                "unrealized_pnl_pct": 5,
                "asset_type": "EQUITY",
                "synced_at": "2026-06-09T00:00:00+00:00",
            }
        ]

    def get_balance(self):
        return {"cash_available": 2000, "synced_at": "2026-06-09T00:00:00+00:00"}

    def get_status(self):
        return {"status": "ok", "positions_count": 1}


class _StaleBroker(_Broker):
    def get_positions(self):
        rows = super().get_positions()
        rows[0]["synced_at"] = "2000-01-01T00:00:00+00:00"
        return rows

    def get_balance(self):
        return {"cash_available": 2000, "synced_at": "2000-01-01T00:00:00+00:00"}


class _Factors:
    def get_latest_all(self, limit: int = 300):
        return [
            {
                "ticker": "MSFT",
                "as_of": "2026-06-09",
                "factors": [
                    {"name": "relative_strength", "value": 72},
                    {"name": "thesis_score", "value": 80},
                ],
            }
        ]


class _Advice:
    def decision_journal_latest(self, **kwargs):
        return [
            {
                "ticker": "MSFT",
                "decision": "hold",
                "score": 82,
                "entry_reason": "quality and relative strength",
                "return_20d": 0.04,
                "future_20d_alpha": 0.015,
                "failure_reasons": [],
            },
            {
                "ticker": "AMD",
                "decision": "watch",
                "score": 61,
                "entry_reason": "semiconductor rebound thesis",
                "return_20d": -0.03,
                "future_20d_alpha": -0.04,
                "failure_reasons": ["rotation_leader_mismatch"],
            },
        ]

    def decision_journal_attribution(self, **kwargs):
        return {"status": "GOOD", "sample": 12}

    def decision_journal_outcomes(self, kind: str, **kwargs):
        return {"rows": [{"ticker": "MSFT", "action": kind}]}


class _Price:
    returns = {
        "QQQ": 2.0,
        "SPY": 1.0,
        "XLK": 1.5,
    }

    def get_return_pct(self, ticker: str, days: int = 1):
        return self.returns[ticker.upper()]


def _scorecard():
    return {
        "scorecard": {
            "a_opportunities": [
                {
                    "ticker": "MSFT",
                    "grade": "A",
                    "action": "hold",
                    "alpha_score": 82,
                    "rank_overall": 1,
                    "thesis_score": 80,
                    "factor_contribution": {"thesis_score": 12},
                }
            ]
        }
    }


def test_dashboard_v2_generates_required_artifacts_and_metric_schema(tmp_path: Path):
    pool_dir = tmp_path / "pool_intelligence"
    pool_dir.mkdir()
    (pool_dir / "structural_stage_current.json").write_text(
        json.dumps(
            {
                "artifact_name": "structural_stage_monitor_shadow",
                "as_of": "2026-06-16",
                "observation_only": True,
                "selector_gate_enabled": False,
                "stages": [
                    {
                        "ticker": "NVDA",
                        "stage": "STAGE_2_ADVANCE",
                        "sma30w_slope_state": "RISING",
                        "price_vs_sma30w": "ABOVE",
                        "rs_state": "FALLING",
                        "base_compression": "NORMAL",
                        "structure": "HH_HL",
                    },
                    {"ticker": "BAD", "stage": "ERROR", "error": "price failed"},
                ],
            }
        ),
        encoding="utf-8",
    )
    (pool_dir / "setup_maturity_current.json").write_text(
        json.dumps(
            {
                "artifact_name": "setup_maturity_score_shadow",
                "as_of": "2026-06-16",
                "observation_only": True,
                "selector_gate_enabled": False,
                "participates_in_recommendation": False,
                "setups": [
                    {"ticker": "NVDA", "setup_label": "SETUP_READY", "stage": "STAGE_2_ADVANCE"},
                    {"ticker": "AMD", "setup_label": "EXTENDED", "stage": "STAGE_2_ADVANCE"},
                    {"ticker": "BAD", "setup_label": "ERROR", "stage": "STAGE_2_ADVANCE"},
                ],
            }
        ),
        encoding="utf-8",
    )
    builder = DashboardV2Builder(
        portfolio_service=_Portfolio(),
        broker_agent=_Broker(),
        price_service=_Price(),
        scorecard_loader=_scorecard,
        factor_registry_store=_Factors(),
        advice_ledger=_Advice(),
        validation_service=object(),
        artifact_dir=tmp_path,
        research_report_loader=lambda: {"alpha_validation": {"status": "GOOD"}},
        market_rotation_loader=lambda: {"regime": "risk_on"},
        world_model_store=type("WorldStore", (), {
            "get_recent_interpreted_events": lambda self, **kwargs: [
                {
                    "id": "evt1",
                    "as_of": "2026-06-09",
                    "event_type": "macro",
                    "affected_tickers": ["MSFT"],
                    "source_title": "Macro liquidity event",
                }
            ],
            "get_compressed_facts_for_date": lambda self, as_of: [{"fact": "Liquidity improved"}],
            "get_news": lambda self, ticker, limit=5: [
                {"ticker": ticker, "title": f"{ticker} product update", "source": "news"}
            ],
        })(),
        market_story_loader=lambda: {"story_id": "story1", "summary": "Market tone improved."},
        pre_market_loader=lambda: {"macro_regime": "risk_on", "earnings_focus": []},
        macro_events_loader=lambda: [{"event": "FOMC", "date": "2026-06-12"}],
        market_positioning_loader=lambda: {
            "module": "market_positioning_analyzer_v0",
            "analysis_only": True,
            "trade_permission": False,
            "positioning_state": "fragile_pre_event",
            "tech_positioning": "tech_lagging",
            "ai_positioning": "mixed",
            "defensive_positioning": "defensive_rotation_visible",
            "rate_pressure": "rate_pressure",
            "event_sensitivity": "high",
            "reaction_asymmetry": "downside_reaction_risk_elevated",
            "key_evidence": ["QQQ weak vs SPY."],
        },
    )
    builder._repo_root = tmp_path

    payload = builder.build_all(persist=True)

    assert set(payload["artifacts"]) == set(ARTIFACT_FILES)
    brief = payload["artifacts"]["daily_action_brief"]
    assert brief["data_sources"]["positions_source"] == "broker_synced"
    assert brief["metrics"]["cash_balance"]["current_value"] == 2000
    assert brief["metrics"]["broker_positions_read"]["current_value"] == 1
    assert {"selection_alpha", "market_beta", "sector_concentration_pct", "risk_score"} <= set(brief["decision_reasoning"])
    assert brief["alpha_confidence"]["level"] in {"HIGH", "MEDIUM", "LOW"}
    assert brief["research_status"]
    assert brief["position_level_recommendations"][0]["invalidation_conditions"]
    assert brief["position_level_recommendations"][0]["factor_semantics"]
    funnel_counts = [row["count"] for row in payload["artifacts"]["decision_funnel"]["layers"]]
    assert all(isinstance(count, int) for count in funnel_counts)
    assert funnel_counts == sorted(funnel_counts, reverse=True)
    assert payload["artifacts"]["portfolio_risk"]["risk_source_ranking"]
    assert "benchmark_comparison" in payload["artifacts"]["alpha_attribution"]
    assert {"1D", "5D", "20D", "60D", "YTD"} <= set(payload["artifacts"]["alpha_attribution"]["horizons"])
    market = payload["artifacts"]["market_intelligence"]
    assert market["decision_boundary"]["participates_in_recommendation"] is False
    assert market["metrics"]["world_events_on_desk"]["current_value"] == 1
    assert market["metrics"]["ticker_news_items"]["current_value"] == 1
    assert market["metrics"]["market_positioning_state"]["current_value"] == "fragile_pre_event"
    assert market["market_positioning"]["analysis_only"] is True
    assert market["market_positioning"]["trade_permission"] is False
    assert market["pool_intelligence"]["observation_only"] is True
    assert market["pool_intelligence"]["selector_gate_enabled"] is False
    assert market["pool_intelligence"]["stage_counts"]["STAGE_2_ADVANCE"] == 1
    assert market["pool_intelligence"]["error_count"] == 1
    assert market["pool_intelligence"]["sample_rows"][0]["ticker"] == "NVDA"
    assert market["setup_maturity"]["observation_only"] is True
    assert market["setup_maturity"]["selector_gate_enabled"] is False
    assert market["setup_maturity"]["participates_in_recommendation"] is False
    assert market["setup_maturity"]["label_counts"]["SETUP_READY"] == 1
    assert market["setup_maturity"]["ready_watchlist"] == ["NVDA"]
    observation = payload["artifacts"]["daily_observation_report"]["tomorrow_watchlist"][0]
    assert observation["ticker"] == "MSFT"
    assert observation["rank"] == 1
    assert observation["why_watch"]
    assert observation["trigger_conditions"]
    assert observation["risk_flags"]
    assert observation["next_action"]
    assert observation["status"] in {"GOOD", "WARNING", "BAD", "UNKNOWN"}
    assert observation["reason"]
    assert observation["trigger"]
    assert observation["risk"]
    assert observation["invalidation_condition"]
    daily = payload["artifacts"]["daily_observation_report"]
    assert daily["metrics"]["prediction_sample"]["current_value"] == 2
    assert daily["benchmark_comparison"]["QQQ_return"] == 2.0
    assert daily["benchmark_comparison"]["SPY_return"] == 1.0
    assert daily["benchmark_comparison"]["sector_basket_return"] == 1.5
    assert daily["benchmark_comparison"]["excess_return_vs_QQQ"] == 3.26
    assert {"market_beta_contribution", "sector_contribution", "factor_contribution", "stock_selection_alpha", "sizing_effect", "execution_effect"} <= set(daily["attribution_summary"])
    assert daily["prediction_vs_actual"][0]["outcome"] == "HIT"
    assert daily["prediction_vs_actual"][1]["outcome"] == "MISS"
    assert daily["what_worked"]
    assert daily["what_failed"]
    assert len(daily["tomorrow_watchlist"]) <= 5
    assert "today_change" in daily
    assert "tomorrow_action_priority" in daily
    assert "market-driven" in daily["explanation"].lower() or "selection-driven" in daily["explanation"].lower()
    for key, filename in ARTIFACT_FILES.items():
        assert (tmp_path / filename).exists()
        artifact = payload["artifacts"][key]
        assert artifact["permission_model"]["active_mode"] == "L2 Recommendation Only"
        assert artifact["permission_model"]["broker_execution_connected"] is False
        assert artifact["permission_model"]["human_confirmation_required"] is True
        assert artifact["metrics"]
        for metric in artifact["metrics"].values():
            assert {
                "current_value",
                "previous_value",
                "change",
                "trend",
                "status",
                "explanation",
                "suggested_action",
            } <= set(metric)


def test_dashboard_v2_marks_stale_broker_sync_bad(tmp_path: Path):
    builder = DashboardV2Builder(
        portfolio_service=_Portfolio(),
        broker_agent=_StaleBroker(),
        price_service=_Price(),
        scorecard_loader=_scorecard,
        factor_registry_store=_Factors(),
        advice_ledger=_Advice(),
        validation_service=object(),
        artifact_dir=tmp_path,
        research_report_loader=lambda: {"alpha_validation": {"status": "GOOD"}},
    )

    payload = builder.build_all(persist=False)
    health = payload["artifacts"]["system_health"]["metrics"]

    assert health["broker_sync_status"]["current_value"] == "STALE_GT_24H"
    assert health["broker_sync_status"]["status"] == "BAD"
    assert health["broker_last_synced_at"]["current_value"] == "2000-01-01T00:00:00+00:00"
    assert health["broker_sync_age_minutes"]["current_value"] > 24 * 60


def test_dashboard_v2_pool_intelligence_loader_prefers_newest_stage_snapshot(tmp_path: Path):
    builder = object.__new__(DashboardV2Builder)
    builder.artifact_dir = tmp_path / "data" / "dashboard_v2"
    builder._repo_root = tmp_path
    runtime_pool = tmp_path / "runtime" / "pool_intelligence"
    outputs_pool = tmp_path / "outputs" / "pool_intelligence"
    runtime_pool.mkdir(parents=True)
    outputs_pool.mkdir(parents=True)

    (runtime_pool / "structural_stage_shadow.json").write_text(
        json.dumps(
            {
                "artifact_name": "structural_stage_monitor_shadow",
                "generated_at": "2026-06-16T10:00:00+00:00",
                "stages": [{"ticker": "NVDA", "stage": "STAGE_3_TOP"}],
            }
        ),
        encoding="utf-8",
    )
    (outputs_pool / "structural_stage_calibrated_current.json").write_text(
        json.dumps(
            {
                "artifact_name": "structural_stage_monitor_shadow",
                "generated_at": "2026-06-16T20:00:00+00:00",
                "stages": [{"ticker": "NVDA", "stage": "STAGE_2_ADVANCE"}],
            }
        ),
        encoding="utf-8",
    )

    payload = DashboardV2Builder._load_pool_intelligence(builder)

    assert payload["stages"][0]["stage"] == "STAGE_2_ADVANCE"
