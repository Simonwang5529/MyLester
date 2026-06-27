from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from mypeice.agents.investment.allocation import AllocationService
from mypeice.agents.investment.weekly_plan import (
    RANKING_MODE_HYBRID,
    RANKING_MODE_NEXTGEN,
    WeeklyPlanService,
    _active_evidence_profile,
    _active_profit_sort_key,
    _catalyst_score_from_interpretation,
    _setup_score_from_entry_timing,
)


class StubPortfolioService:
    def get_portfolio_summary(self, refresh_prices: bool = True) -> dict[str, Any]:
        return {
            "total_value": 10_000,
            "total_cost": 9_000,
            "total_pnl": 1_000,
            "total_pnl_pct": 11.11,
            "positions": [
                {
                    "ticker": "QQQ",
                    "current_value": 6_000,
                    "current_price": 600,
                    "shares": 10,
                    "weight": 0.60,
                },
                {
                    "ticker": "NVDA",
                    "current_value": 4_000,
                    "current_price": 200,
                    "shares": 20,
                    "weight": 0.40,
                },
            ],
        }


class StubPriceService:
    def get_price_range(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
    ) -> list[dict[str, Any]]:
        rows = []
        for idx in range(240):
            rows.append({
                "date": f"2025-01-{(idx % 28) + 1:02d}",
                "close": 100 + idx * 0.5,
                "volume": 2_000_000,
            })
        return rows

    def get_current_price(self, ticker: str) -> dict[str, Any]:
        return {"ticker": ticker, "price": 100.0}


class StubBrokerAgent:
    def __init__(self) -> None:
        self.synced = False

    def sync_all(self) -> dict[str, Any]:
        self.synced = True
        return {"status": "completed"}

    def reconcile_to_portfolio(self) -> dict[str, Any]:
        return {"status": "completed", "positions_updated": 2}

    def get_status(self) -> dict[str, Any]:
        return {
            "broker": "schwab-mock",
            "connected": True,
            "read_only": True,
            "trading_disabled": True,
            "positions_count": 2,
            "cash_available": 1_000,
        }

    def get_balance(self) -> dict[str, Any]:
        return {"cash_available": 1_000, "buying_power": 1_000}


class StubGemService:
    def __init__(self) -> None:
        self.last_universe: list[str] = []

    def get_current_candidates(self, **kwargs: Any) -> dict[str, Any]:
        self.last_universe = list(kwargs.get("universe") or [])
        return {
            "candidates": [
                {"ticker": "RKLB", "score": 82, "features": {"momentum_63d": 0.3}},
                {"ticker": "IONQ", "score": 79, "features": {"momentum_63d": 0.2}},
            ]
        }


class StubDiscoveryService:
    def build_universe(self, max_tickers: int = 80) -> list[str]:
        return ["QQQ", "NVDA", "MSFT", "GOOGL", "NEWG", "RKLB", "ALAB", "XYZ"]


class StubWorldModelContextProvider:
    def bulk_context(self, tickers: list[str]) -> dict[str, Any]:
        return {
            ticker: {
                "memory_signal": {
                    "stance": "use_recent_events",
                    "latest_event_type": "earnings",
                },
                "event_track_record": {"sample_size": 2, "confirmed_rate": 0.5},
            }
            for ticker in tickers
        }


class StubMarketInterpretationProvider:
    def bulk_interpret(self, tickers: list[str]) -> dict[str, Any]:
        return {
            ticker: {
                "layer": "market_interpretation",
                "narrative": "AI Infrastructure",
                "narrative_stage": "forming",
                "market_view": "The AI Infrastructure narrative is forming.",
                "missing_probes": ["options_expected_move"],
            }
            for ticker in tickers
        }


class StubCapitalFlowEngine:
    def __init__(self, flows: dict[str, dict[str, Any]]) -> None:
        self.flows = flows

    def analyze_many(self, tickers: list[str], *, as_of: str | None = None) -> dict[str, dict[str, Any]]:
        return {
            str(ticker).upper(): self.flows.get(str(ticker).upper(), {
                "score": 50.0,
                "verdict": "mixed",
                "volume_state": "normal",
                "components": {
                    "relative_strength": 50.0,
                    "volume_confirmation": 50.0,
                    "theme_rotation": 50.0,
                    "event_reaction": 50.0,
                },
                "reasoning": [],
            })
            for ticker in tickers
        }


class StubStyleRotationEngine:
    def __init__(self, groups: dict[str, dict[str, Any]]) -> None:
        self.groups = groups

    def analyze(self) -> dict[str, Any]:
        return {
            "benchmark": "SPY",
            "benchmark_change_pct": 0.4,
            "groups": self.groups,
        }


class StubIntradayProvider:
    def __init__(self, rows_by_ticker: dict[str, list[dict[str, Any]]]) -> None:
        self.rows_by_ticker = rows_by_ticker

    def intraday_bars(
        self,
        ticker: str,
        *,
        frequency: int = 5,
        as_of: str | None = None,
    ) -> list[dict[str, Any]]:
        return self.rows_by_ticker.get(ticker.upper(), [])


class StubExperienceReplayService:
    def shadow_context_for_opportunity(self, opportunity: dict[str, Any], *, regime: str) -> dict[str, Any]:
        return {"regime": regime}

    def can_influence_ranking(self) -> bool:
        return False

    def replay_probe(self, context: dict[str, Any], *, min_sample_size: int = 5) -> dict[str, Any]:
        return {
            "decision": {
                "pattern_key": "riskoff_rotationmismatch_medium_high_strong",
                "context_key": "RiskOff|RotationMismatch|Medium|High|Strong",
                "sample_count": 24,
                "avg_alpha": -0.02,
                "median_alpha": -0.018,
                "win_rate": 0.33,
                "confidence": 0.9,
                "future_20d_alpha": -0.02,
                "eligible_for_ranking": True,
                "score_delta": -1.5,
            }
        }

    def record_plan_decisions(self, plan: dict[str, Any], *, source: str = "weekly_plan") -> dict[str, Any]:
        return {"status": "recorded", "source": source}


class StubRegimeRouterService:
    def route_plan(
        self,
        *,
        as_of: str,
        generated_at: str,
        market_regime: str,
        opportunities: list[dict[str, Any]],
        source: str = "weekly_plan",
        persist: bool = True,
    ) -> dict[str, Any]:
        rows = []
        for opportunity in opportunities:
            rows.append(
                {
                    "ticker": opportunity["ticker"],
                    "active_pipeline": "defense_pipeline",
                    "router_score": 44.0,
                    "pipeline_scores": {
                        "growth_pipeline": 61.0,
                        "balanced_pipeline": 52.0,
                        "defense_pipeline": 44.0,
                    },
                    "ranking_delta_vs_base": -5.0,
                }
            )
        return {
            "agent": "regime_router",
            "market_regime": "RiskOff",
            "active_pipeline": "defense_pipeline",
            "shadow_only": True,
            "rows": rows,
            "pipelines": {"defense_pipeline": {"top_candidates": rows[:1], "candidate_count": len(rows)}},
            "top_pick": rows[:1][0] if rows else None,
        }


def _bar(
    minute: int,
    open_: float,
    high: float,
    low: float,
    close: float,
    volume: int,
    previous_close: float = 100.0,
) -> dict[str, Any]:
    bar_time = datetime(2026, 6, 4, 13, 30, tzinfo=timezone.utc) + timedelta(minutes=minute)
    return {
        "bar_time": bar_time.isoformat(),
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "previous_close": previous_close,
        "provider": "test",
    }


def test_weekly_plan_uses_broker_cash_and_builds_action_items() -> None:
    gem_service = StubGemService()
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=gem_service,  # type: ignore[arg-type]
        dynamic_core_selector=None,
        discovery_service=StubDiscoveryService(),  # type: ignore[arg-type]
        world_model_context_provider=StubWorldModelContextProvider(),
        market_interpretation_provider=StubMarketInterpretationProvider(),
    )

    plan = service.generate(refresh_prices=False)

    assert plan["agent"] == "weekly_plan"
    assert plan["cash_source"] == "broker_cash"
    assert plan["cash_available"] == 1_000
    assert plan["broker"]["read_only"] is True
    assert plan["actions"]["alpha_lab_budget"] >= 0
    assert plan["gem_candidates"][0]["ticker"] == "RKLB"
    assert plan["actions"]["action_items"]
    assert "NEWG" in gem_service.last_universe
    assert "NVDA" not in gem_service.last_universe
    assert "QQQ" not in gem_service.last_universe
    assert plan["account_books"]["core_book"]["objective"] == "long_term_compound"
    assert plan["account_books"]["active_profit_book"]["objective"] == "near_term_profit"
    assert plan["core_book_review"]
    qqq_review = next(row for row in plan["core_book_review"] if row["ticker"] == "QQQ")
    assert qqq_review["portfolio_role"] == "core"
    assert qqq_review["objective"] == "long_term_compound"
    assert qqq_review["invalidators"]
    assert qqq_review["short_term_trend"]["state"] in {"tailwind", "mixed", "headwind"}
    assert plan["active_profit_plan"]["objective"] == "near_term_profit"
    assert plan["active_profit_plan"]["ranking_basis"][0] == "capital_flow_gate"
    assert all(
        row["portfolio_role"] == "active_profit"
        for row in plan["active_profit_plan"]["opportunities"]
    )
    assert qqq_review["world_model_context"]["memory_signal"]["latest_event_type"] == "earnings"
    assert plan["active_profit_plan"]["opportunities"][0]["world_model_context"]
    assert plan["market_interpretation"]
    assert plan["daily_playbook"]["title"] == "Today's Playbook"
    assert plan["risk_exposure_map"]["buckets"]
    assert plan["active_profit_plan"]["opportunities"][0]["market_interpretation"]["layer"] == "market_interpretation"
    assert any(
        "Layer 2 narrative" in reason
        for reason in plan["active_profit_plan"]["opportunities"][0]["evidence_profile"]["reasons"]
    )


def test_weekly_plan_manual_budget_overrides_broker_cash() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
    )

    plan = service.generate(budget=500, refresh_prices=False)

    assert plan["cash_source"] == "manual_budget"
    assert plan["cash_available"] == 500


def test_weekly_plan_keeps_experience_and_router_in_shadow_mode() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        discovery_service=StubDiscoveryService(),  # type: ignore[arg-type]
        world_model_context_provider=StubWorldModelContextProvider(),
        market_interpretation_provider=StubMarketInterpretationProvider(),
        experience_replay_service=StubExperienceReplayService(),  # type: ignore[arg-type]
        regime_router_service=StubRegimeRouterService(),  # type: ignore[arg-type]
    )

    plan = service.generate(refresh_prices=False)
    opportunity = plan["active_profit_plan"]["opportunities"][0]

    assert plan["ranking_mode"] == "LEGACY"
    assert plan["active_profit_plan"]["ranking_mode"] == "LEGACY"
    assert opportunity["active_ranking_score"] == opportunity["active_ranking_score_pre_replay"]
    assert opportunity["active_ranking_score_replay_shadow"] == opportunity["active_ranking_score"]
    assert opportunity["final_ranking_score"] == opportunity["active_ranking_score"]
    assert opportunity["ranking_owner"] == "legacy"
    assert opportunity["pattern_expectation"]["eligible_for_ranking"] is True
    assert opportunity["regime_router_shadow"]["active_pipeline"] == "defense_pipeline"
    assert plan["active_profit_plan"]["regime_router"]["shadow_only"] is True
    assert plan["regime_router"]["active_pipeline"] == "defense_pipeline"


def test_hybrid_ranking_mode_allows_shadow_systems_to_change_order() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
    )
    opportunities = [
        {
            "ticker": "ALAB",
            "capital_flow_gate": {"rank": 2},
            "capital_flow": {"score": 71.0},
            "evidence_profile": {"predictive_signal_score": 80.0, "thesis_directness_score": 75.0},
            "profit_quality_score": 78.0,
            "active_ranking_score": 82.0,
            "active_ranking_score_replay_shadow": 60.0,
            "regime_router_shadow": {"router_score": 55.0},
        },
        {
            "ticker": "CRDO",
            "capital_flow_gate": {"rank": 2},
            "capital_flow": {"score": 71.0},
            "evidence_profile": {"predictive_signal_score": 72.0, "thesis_directness_score": 72.0},
            "profit_quality_score": 70.0,
            "active_ranking_score": 72.0,
            "active_ranking_score_replay_shadow": 93.0,
            "regime_router_shadow": {"router_score": 91.0},
        },
    ]

    service._apply_ranking_mode(opportunities, ranking_mode=RANKING_MODE_HYBRID)  # noqa: SLF001
    ranked = sorted(
        opportunities,
        key=lambda row: _active_profit_sort_key(row, ranking_mode=RANKING_MODE_HYBRID),
        reverse=True,
    )

    assert ranked[0]["ticker"] == "CRDO"
    assert ranked[0]["ranking_owner"] == "hybrid"
    assert "primary_alpha_engine" in ranked[0]["ranking_components"]
    assert "experience_layer" in ranked[0]["ranking_components"]
    assert "regime_layer" in ranked[0]["ranking_components"]
    assert ranked[0]["final_ranking_score"] > ranked[1]["final_ranking_score"]


def test_nextgen_ranking_mode_promotes_factor_replay_and_router_ownership() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
    )
    opportunities = [
        {
            "ticker": "ALAB",
            "capital_flow_gate": {"rank": 2},
            "capital_flow": {"score": 71.0},
            "evidence_profile": {"predictive_signal_score": 76.0, "thesis_directness_score": 78.0},
            "profit_quality_score": 80.0,
            "active_ranking_score": 88.0,
            "active_ranking_score_replay_shadow": 62.0,
            "regime_router_shadow": {"router_score": 58.0},
            "active_factor_values": {
                "capital_flow_score": 58.0,
                "predictive_signal_score": 64.0,
                "thesis_directness_score": 66.0,
                "confirmation_score": 60.0,
                "profit_quality_score": 62.0,
                "upside_quality": 60.0,
                "catalyst_quality": 58.0,
                "pattern_expectation_score": 57.0,
                "regime_fit_score": 55.0,
            },
        },
        {
            "ticker": "CRDO",
            "capital_flow_gate": {"rank": 2},
            "capital_flow": {"score": 71.0},
            "evidence_profile": {"predictive_signal_score": 70.0, "thesis_directness_score": 72.0},
            "profit_quality_score": 72.0,
            "active_ranking_score": 70.0,
            "active_ranking_score_replay_shadow": 90.0,
            "regime_router_shadow": {"router_score": 89.0},
            "active_factor_values": {
                "capital_flow_score": 88.0,
                "predictive_signal_score": 86.0,
                "thesis_directness_score": 84.0,
                "confirmation_score": 82.0,
                "profit_quality_score": 80.0,
                "upside_quality": 78.0,
                "catalyst_quality": 81.0,
                "pattern_expectation_score": 92.0,
                "regime_fit_score": 90.0,
            },
        },
    ]

    service._apply_ranking_mode(opportunities, ranking_mode=RANKING_MODE_NEXTGEN)  # noqa: SLF001
    ranked = sorted(
        opportunities,
        key=lambda row: _active_profit_sort_key(row, ranking_mode=RANKING_MODE_NEXTGEN),
        reverse=True,
    )

    assert ranked[0]["ticker"] == "CRDO"
    assert ranked[0]["ranking_owner"] == "nextgen"
    assert "market_structure_layer" in ranked[0]["ranking_components"]
    assert "rotation_layer" in ranked[0]["ranking_components"]
    assert "event_layer" in ranked[0]["ranking_components"]
    assert "experience_layer" in ranked[0]["ranking_components"]
    assert "regime_layer" in ranked[0]["ranking_components"]
    assert ranked[0]["final_ranking_score"] > ranked[1]["final_ranking_score"]


def test_nextgen_does_not_allow_experience_to_dominate_primary_alpha() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
    )
    opportunities = [
        {
            "ticker": "FLOW",
            "capital_flow_gate": {"rank": 2},
            "capital_flow": {"score": 88.0, "components": {"relative_strength": 90.0, "theme_rotation": 85.0, "volume_confirmation": 80.0}},
            "evidence_profile": {"predictive_signal_score": 86.0, "thesis_directness_score": 84.0},
            "profit_quality_score": 83.0,
            "active_ranking_score": 84.0,
            "active_ranking_score_replay_shadow": 60.0,
            "regime_router_shadow": {"router_score": 55.0},
            "rs_status": "strong",
            "style_rotation": {"status": "strong"},
            "active_factor_values": {
                "capital_flow_score": 88.0,
                "sector_flow": 86.0,
                "industry_flow": 82.0,
                "predictive_signal_score": 86.0,
                "thesis_directness_score": 84.0,
                "confirmation_score": 80.0,
                "profit_quality_score": 83.0,
                "catalyst_quality": 72.0,
                "rotation_alignment": 82.0,
                "experience_score": 58.0,
                "pattern_expectation_score": 55.0,
                "pattern_confidence": 40.0,
                "regime_fit_score": 55.0,
            },
        },
        {
            "ticker": "MEMY",
            "capital_flow_gate": {"rank": 2},
            "capital_flow": {"score": 62.0, "components": {"relative_strength": 55.0, "theme_rotation": 52.0, "volume_confirmation": 50.0}},
            "evidence_profile": {"predictive_signal_score": 58.0, "thesis_directness_score": 60.0},
            "profit_quality_score": 56.0,
            "active_ranking_score": 60.0,
            "active_ranking_score_replay_shadow": 96.0,
            "regime_router_shadow": {"router_score": 92.0},
            "rs_status": "neutral",
            "style_rotation": {"status": "neutral"},
            "active_factor_values": {
                "capital_flow_score": 62.0,
                "sector_flow": 60.0,
                "industry_flow": 58.0,
                "predictive_signal_score": 58.0,
                "thesis_directness_score": 60.0,
                "confirmation_score": 58.0,
                "profit_quality_score": 56.0,
                "catalyst_quality": 65.0,
                "rotation_alignment": 55.0,
                "experience_score": 94.0,
                "pattern_expectation_score": 96.0,
                "pattern_confidence": 95.0,
                "regime_fit_score": 92.0,
            },
        },
    ]

    service._apply_ranking_mode(opportunities, ranking_mode=RANKING_MODE_NEXTGEN)  # noqa: SLF001
    ranked = sorted(
        opportunities,
        key=lambda row: _active_profit_sort_key(row, ranking_mode=RANKING_MODE_NEXTGEN),
        reverse=True,
    )

    assert ranked[0]["ticker"] == "FLOW"


def test_nextgen_plan_marks_regime_router_as_voting_active() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        discovery_service=StubDiscoveryService(),  # type: ignore[arg-type]
        world_model_context_provider=StubWorldModelContextProvider(),
        market_interpretation_provider=StubMarketInterpretationProvider(),
        experience_replay_service=StubExperienceReplayService(),  # type: ignore[arg-type]
        regime_router_service=StubRegimeRouterService(),  # type: ignore[arg-type]
    )

    plan = service.generate(refresh_prices=False, ranking_mode="NEXTGEN")

    router = plan["active_profit_plan"]["regime_router"]
    assert router["shadow_only"] is False
    assert router["voting_active"] is True
    assert router["participation_mode"] == "hybrid_voting"
    opportunity_router = plan["active_profit_plan"]["opportunities"][0]["regime_router_shadow"]
    assert opportunity_router["shadow_only"] is False
    assert opportunity_router["voting_active"] is True
    assert opportunity_router["participation_mode"] == "hybrid_voting"




def test_allocation_keeps_existing_positions_outside_targets_visible() -> None:
    service = AllocationService(price_service=StubPriceService())  # type: ignore[arg-type]
    portfolio = {
        "total_value": 10_000,
        "positions": [
            {"ticker": "QQQ", "current_value": 6_000, "current_price": 600, "shares": 10},
            {"ticker": "NVDA", "current_value": 3_000, "current_price": 200, "shares": 15},
            {"ticker": "AMZN", "current_value": 1_000, "current_price": 250, "shares": 4},
        ],
    }

    result = service.recommend_allocation(
        portfolio,
        cash_available=0,
        target_weights={"QQQ": 0.6, "NVDA": 0.4},
        optimize_targets=False,
    )

    by_ticker = {row["ticker"]: row for row in result["allocation_rows"]}
    assert "AMZN" in by_ticker
    assert by_ticker["AMZN"]["target_weight"] == 0.0
    assert by_ticker["AMZN"]["current_weight"] > 0


def test_weekly_plan_adds_trim_action_for_over_cap_position() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        discovery_service=StubDiscoveryService(),  # type: ignore[arg-type]
    )

    plan = service.generate(refresh_prices=False)

    trim_actions = [
        item for item in plan["actions"]["action_items"]
        if "Consider trimming" in item["action"]
    ]
    assert trim_actions
    assert any(item["ticker"] == "QQQ" for item in trim_actions)


def test_dynamic_candidate_filter_allows_liquid_emotion_movers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        discovery_service=StubDiscoveryService(),  # type: ignore[arg-type]
    )
    market_caps = {
        "NVDA": 3_000_000_000_000,
        "MRVL": 30_000_000_000,
        "CRDO": 3_000_000_000,
        "RKLB": 8_000_000_000,
    }
    monkeypatch.setattr(
        WeeklyPlanService,
        "_market_cap",
        staticmethod(lambda ticker: market_caps.get(ticker, 0)),
    )

    result = service._liquid_core_candidates(  # noqa: SLF001
        ["NVDA", "MRVL", "CRDO", "RKLB", "TINY"],
        limit=6,
    )

    assert "NVDA" in result
    assert "MRVL" in result
    assert "CRDO" in result
    assert "RKLB" in result
    assert "TINY" not in result


def test_weekly_actions_do_not_label_pullback_wait_as_buy_now() -> None:
    actions = WeeklyPlanService._build_actions(  # noqa: SLF001
        broker_status={"positions_count": 1, "last_synced_at": "2026-06-03"},
        portfolio={"total_value": 10_000, "positions": []},
        allocation={
            "buy_plan": [
                {
                    "ticker": "AVGO",
                    "amount": 4_000,
                    "estimated_shares": 8,
                    "entry_status": "buy_pullback",
                    "entry_timing_action": "wait_pullback",
                }
            ],
            "risk_flags": [],
        },
        regime={"state": "risk_on", "alpha_lab_multiplier": 1},
        gems=[],
        cash_available=5_000,
        dynamic_main_analysis={},
        dynamic_sleeve_analysis={},
    )

    avgo = next(item for item in actions["action_items"] if item.get("ticker") == "AVGO")
    assert avgo["priority"] == "watch"
    assert "do not buy until entry timing confirms" in avgo["action"]
    assert actions["default_action"] == "selective_buy"


def test_active_profit_plan_sorts_by_profit_quality_not_stability() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        capital_flow_engine=StubCapitalFlowEngine({
            "EDGE": {
                "score": 55.0,
                "verdict": "mixed",
                "volume_state": "normal",
                "components": {
                    "relative_strength": 45.0,
                    "volume_confirmation": 50.0,
                    "theme_rotation": 50.0,
                    "event_reaction": 50.0,
                },
                "reasoning": ["flow=mixed"],
            },
        }),  # type: ignore[arg-type]
    )

    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={"buy_plan": []},
        gems=[
            {"ticker": "SAFE", "score": 45, "reason": "stable large cap"},
            {"ticker": "HOT", "score": 88, "reason": "earnings breakout revenue growth"},
        ],
        cash_available=5_000,
        regime={"state": "risk_on"},
        exit_plans={},
    )

    assert plan["opportunities"][0]["ticker"] == "HOT"
    assert (
        plan["opportunities"][0]["profit_quality_score"]
        > plan["opportunities"][1]["profit_quality_score"]
    )


def test_active_profit_thin_evidence_stays_dynamic_but_limits_capital() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
    )

    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={"buy_plan": []},
        gems=[
            {"ticker": "THIN", "score": 100, "reason": "No thesis available", "source": "small_cap"},
        ],
        cash_available=10_000,
        regime={"state": "risk_on"},
        exit_plans={},
        world_model_context={
            "THIN": {
                "memory_signal": {"stance": "no_memory"},
                "event_track_record": {"sample_size": 0},
            }
        },
    )

    opportunity = plan["opportunities"][0]
    assert opportunity["decision"] in {"validate_entry", "watch_cash", "observe_only"}
    assert opportunity["active_capital_status"] in {"validate_first", "observe"}
    assert opportunity["evidence_profile"]["dynamic_llm_allowed"] is True
    assert opportunity["probe_amount"] <= 300
    assert opportunity["max_active_amount"] == 2000
    assert opportunity["must_not_deploy_reason"]
    assert plan["cash_is_valid"] is True


def test_active_profit_developing_evidence_requires_capital_flow_gate_for_probe() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        capital_flow_engine=StubCapitalFlowEngine({
            "EDGE": {
                "score": 55.0,
                "verdict": "mixed",
                "volume_state": "normal",
                "components": {
                    "relative_strength": 45.0,
                    "volume_confirmation": 50.0,
                    "theme_rotation": 50.0,
                    "event_reaction": 50.0,
                },
                "reasoning": ["flow=mixed"],
            },
        }),  # type: ignore[arg-type]
    )

    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={"buy_plan": []},
        gems=[
            {
                "ticker": "EDGE",
                "score": 88,
                "reason": "earnings breakout revenue growth",
                "source": "gem_scan",
            },
        ],
        cash_available=5_000,
        regime={"state": "risk_on"},
        exit_plans={},
        world_model_context={
            "EDGE": {
                "memory_signal": {"stance": "use_recent_events"},
                "recent_events": [
                    {
                        "id": "evt-edge",
                        "as_of": "2026-06-03",
                        "affected_tickers": ["EDGE"],
                        "event_type": "earnings",
                    }
                ],
                "event_track_record": {"sample_size": 2},
            }
        },
    )

    opportunity = plan["opportunities"][0]
    assert opportunity["decision"] == "validate_entry"
    assert opportunity["active_capital_status"] == "validate_first"
    assert opportunity["capital_flow_gate"]["gate"] == "validate_only"
    assert opportunity["probe_amount"] > 0
    assert plan["cash_is_valid"] is True


def test_active_profit_memory_signal_without_persisted_event_is_not_event_context() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
    )

    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={"buy_plan": []},
        gems=[
            {
                "ticker": "EDGE",
                "score": 88,
                "reason": "earnings breakout revenue growth",
                "source": "gem_scan",
            },
        ],
        cash_available=5_000,
        regime={"state": "risk_on"},
        exit_plans={},
        world_model_context={
            "EDGE": {
                "memory_signal": {"stance": "use_recent_events"},
                "recent_events": [{"event_type": "earnings", "direction": "bullish"}],
                "event_track_record": {"sample_size": 2},
            }
        },
    )

    reasons = plan["opportunities"][0]["evidence_profile"]["reasons"]
    assert not any("persisted recent event context" in reason for reason in reasons)
    assert any("outcome/history context" in reason for reason in reasons)


def test_active_profit_direct_ai_infra_ranks_above_indirect_readthrough() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
    )

    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={"buy_plan": []},
        gems=[
            {
                "ticker": "WULF",
                "score": 92,
                "reason": "AI data center power demand and hosting momentum",
            },
            {
                "ticker": "ALAB",
                "score": 84,
                "reason": "AI infrastructure connectivity earnings breakout",
            },
            {
                "ticker": "CRDO",
                "score": 82,
                "reason": "AI infrastructure optical connectivity revenue growth",
            },
        ],
        cash_available=6_000,
        regime={"state": "risk_on"},
        exit_plans={},
    )

    tickers = [row["ticker"] for row in plan["opportunities"][:3]]
    assert tickers[:2] == ["ALAB", "CRDO"]
    assert tickers.index("WULF") > tickers.index("CRDO")
    wulf = next(row for row in plan["opportunities"] if row["ticker"] == "WULF")
    assert wulf["evidence_profile"]["thesis_directness"] == "indirect"
    assert wulf["active_capital_status"] == "validate_first"


def test_active_profit_generic_news_only_cannot_authorize_probe() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
    )

    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={"buy_plan": []},
        gems=[
            {
                "ticker": "ALAB",
                "score": 96,
                "reason": "AI infrastructure theme momentum",
            },
        ],
        cash_available=5_000,
        regime={"state": "risk_on"},
        exit_plans={},
        world_model_context={
            "ALAB": {
                "memory_signal": {"stance": "use_recent_events"},
                "recent_events": [
                    {
                        "id": "evt-alab-generic",
                        "as_of": "2026-06-03",
                        "affected_tickers": ["ALAB"],
                        "event_type": "general_news",
                        "direction": "bullish",
                        "confidence": "low",
                        "materiality_tier": "tier3",
                        "market_channel": "news",
                        "source_title": "ALAB mentioned in a broad AI market story",
                    }
                ],
            }
        },
    )

    opportunity = plan["opportunities"][0]
    assert opportunity["decision"] == "watch_cash"
    assert opportunity["active_capital_status"] == "validate_first"
    assert opportunity["evidence_profile"]["signal_quality"] == "generic_only"
    assert opportunity["probe_amount"] <= 300
    assert plan["cash_is_valid"] is True


def test_active_profit_evidence_profile_exposes_reasoning_fields() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
    )

    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={"buy_plan": []},
        gems=[
            {
                "ticker": "CRDO",
                "score": 90,
                "reason": "AI infrastructure connectivity earnings breakout",
            },
        ],
        cash_available=5_000,
        regime={"state": "risk_on"},
        exit_plans={},
        world_model_context={
            "CRDO": {
                "memory_signal": {"stance": "use_recent_events"},
                "recent_events": [
                    {
                        "id": "evt-crdo-earnings",
                        "as_of": "2026-06-03",
                        "affected_tickers": ["CRDO"],
                        "event_type": "earnings",
                        "direction": "bullish",
                        "confidence": "high",
                        "materiality_tier": "tier1",
                        "market_channel": "earnings",
                        "source_title": "CRDO beat and raised AI connectivity guidance",
                    }
                ],
            }
        },
        market_interpretation={
            "CRDO": {
                "layer": "market_interpretation",
                "narrative": "AI Infrastructure",
                "narrative_stage": "forming",
                "positioning": "bullish",
                "surprise_profile": "positive_fundamental_positive_price_reaction",
                "inputs_used": {
                    "has_price_reaction": True,
                    "has_flow": True,
                    "has_options": True,
                    "has_consensus": False,
                },
            }
        },
    )

    evidence = plan["opportunities"][0]["evidence_profile"]
    assert evidence["predictive_signal_score"] >= 3
    assert evidence["thesis_directness"] == "direct"
    assert evidence["confirmation_score"] >= 2
    assert evidence["high_signal_events"]
    assert "consensus_expectations" in evidence["missing_confirmations"]
    assert evidence["core_reasoning"]


def test_active_profit_attention_setup_without_persisted_event_stays_thin() -> None:
    evidence = _active_evidence_profile(
        ticker="QBTS",
        catalyst_score=58.0,
        why_this_week="Quantum attention is building and traders are watching momentum.",
        memory={"memory_signal": {"stance": "no_memory"}, "recent_events": []},
        trend={"state": "tailwind"},
        source="event_replay",
        market_interpretation={
            "narrative": "Quantum",
            "narrative_stage": "crowded_or_accelerating",
            "positioning": "bullish_attention",
            "missing_probes": ["options_expected_move", "capital_flow"],
        },
    )

    assert evidence["evidence_level"] in {"thin", "thin_but_watchable"}
    assert evidence["evidence_score"] <= 3
    assert any(
        "attention-driven setup needs persisted event evidence" in gap
        for gap in evidence["gaps"]
    )


def test_active_profit_ranking_prioritizes_capital_flow_over_story_score() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        capital_flow_engine=StubCapitalFlowEngine({
            "CRDO": {
                "score": 92.0,
                "verdict": "accumulation",
                "volume_state": "expanding_up",
                "relative_strength_20d": 0.13,
                "volume_ratio_1d": 2.4,
                "components": {
                    "relative_strength": 95.0,
                    "volume_confirmation": 88.0,
                    "theme_rotation": 90.0,
                    "event_reaction": 50.0,
                },
                "reasoning": ["flow=accumulation"],
            },
            "WULF": {
                "score": 52.0,
                "verdict": "mixed",
                "volume_state": "normal",
                "components": {
                    "relative_strength": 50.0,
                    "volume_confirmation": 50.0,
                    "theme_rotation": 50.0,
                    "event_reaction": 50.0,
                },
                "reasoning": ["flow=mixed"],
            },
        }),  # type: ignore[arg-type]
    )

    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={"buy_plan": []},
        gems=[
            {"ticker": "WULF", "score": 98, "reason": "AI data center power demand momentum"},
            {"ticker": "CRDO", "score": 78, "reason": "AI connectivity relative strength"},
        ],
        cash_available=5_000,
        regime={"state": "risk_on"},
        exit_plans={},
    )

    assert plan["ranking_basis"][0] == "capital_flow_gate"
    assert plan["opportunities"][0]["ticker"] == "CRDO"
    assert plan["opportunities"][0]["capital_flow"]["verdict"] == "accumulation"


def test_capital_flow_gate_outranks_high_narrative_low_flow_candidate() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        capital_flow_engine=StubCapitalFlowEngine({
            "ALAB": {
                "score": 71.0,
                "verdict": "constructive",
                "volume_state": "expanding_up",
                "relative_strength_20d": 0.18,
                "volume_ratio_1d": 2.1,
                "components": {
                    "relative_strength": 100.0,
                    "volume_confirmation": 72.0,
                    "theme_rotation": 100.0,
                    "event_reaction": 50.0,
                },
                "reasoning": ["flow=constructive"],
            },
            "CRDO": {
                "score": 55.0,
                "verdict": "mixed",
                "volume_state": "normal",
                "relative_strength_20d": 0.01,
                "volume_ratio_1d": 0.9,
                "components": {
                    "relative_strength": 30.0,
                    "volume_confirmation": 45.0,
                    "theme_rotation": 100.0,
                    "event_reaction": 50.0,
                },
                "reasoning": ["flow=mixed"],
            },
        }),  # type: ignore[arg-type]
    )

    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={"buy_plan": []},
        gems=[
            {"ticker": "CRDO", "score": 98, "reason": "earnings guidance contract revenue growth breakout upgrade"},
            {"ticker": "ALAB", "score": 75, "reason": "AI connectivity relative strength"},
        ],
        cash_available=5_000,
        regime={"state": "risk_on"},
        exit_plans={},
    )

    tickers = [row["ticker"] for row in plan["opportunities"][:2]]
    assert tickers == ["ALAB", "CRDO"]
    alab = plan["opportunities"][0]
    crdo = plan["opportunities"][1]
    assert alab["capital_flow_gate"]["gate"] == "probe_allowed"
    assert crdo["capital_flow_gate"]["gate"] == "validate_only"
    assert crdo["decision"] != "consider_buy"


def test_intraday_rejection_overrides_daily_flow_probe_gate() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        capital_flow_engine=StubCapitalFlowEngine({
            "ALAB": {
                "score": 71.0,
                "verdict": "constructive",
                "volume_state": "expanding_up",
                "components": {
                    "relative_strength": 100.0,
                    "volume_confirmation": 72.0,
                    "theme_rotation": 100.0,
                    "event_reaction": 50.0,
                },
                "reasoning": ["daily flow constructive"],
            },
        }),  # type: ignore[arg-type]
        intraday_data_provider=StubIntradayProvider({
            "ALAB": [
                _bar(0, 101, 102, 100, 101, 1_000),
                _bar(5, 101, 101.5, 96, 97, 4_000),
                _bar(30, 97, 98, 93, 94, 5_000),
            ],
            "QQQ": [
                _bar(0, 100, 100.5, 99.5, 100, 10_000),
                _bar(30, 100, 100.2, 98, 98.4, 12_000),
            ],
        }),  # type: ignore[arg-type]
    )

    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={"buy_plan": []},
        gems=[{"ticker": "ALAB", "score": 88, "reason": "earnings breakout revenue growth"}],
        cash_available=5_000,
        regime={"state": "risk_on"},
        exit_plans={},
    )

    alab = plan["opportunities"][0]
    assert alab["capital_flow"]["score"] >= 70
    assert alab["intraday_flow"]["verdict"] == "below_vwap_wait"
    assert alab["capital_flow_gate"]["gate"] == "entry_quality_wait"
    assert alab["entry_quality"]["state"] == "invalid"
    assert alab["decision"] == "validate_entry"
    assert alab["active_capital_status"] == "validate_first"
    assert alab["amount"] == 0


def test_sector_leader_shock_raises_probe_threshold() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        capital_flow_engine=StubCapitalFlowEngine({
            "ALAB": {
                "score": 76.0,
                "verdict": "constructive",
                "volume_state": "expanding_up",
                "components": {
                    "relative_strength": 90.0,
                    "volume_confirmation": 78.0,
                    "theme_rotation": 92.0,
                    "event_reaction": 50.0,
                },
                "reasoning": ["daily flow constructive"],
            },
        }),  # type: ignore[arg-type]
        intraday_data_provider=StubIntradayProvider({
            "ALAB": [
                _bar(0, 101, 102, 100, 101.5, 1_000),
                _bar(5, 101.5, 102, 101, 101.8, 1_200),
                _bar(30, 101.8, 105, 101.5, 104.5, 2_000),
            ],
            "AVGO": [
                _bar(0, 85, 86, 84, 85.5, 20_000, previous_close=100),
                _bar(30, 85.5, 86, 83, 84.5, 25_000, previous_close=100),
            ],
            "QQQ": [
                _bar(0, 100, 100.5, 99.8, 100.1, 10_000),
                _bar(30, 100.1, 100.4, 99.9, 100.2, 12_000),
            ],
        }),  # type: ignore[arg-type]
    )

    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={"buy_plan": []},
        gems=[{"ticker": "ALAB", "score": 88, "reason": "earnings breakout revenue growth"}],
        cash_available=5_000,
        regime={"state": "risk_on"},
        exit_plans={},
    )

    alab = plan["opportunities"][0]
    assert alab["sector_shock"]["source_ticker"] == "AVGO"
    assert alab["capital_flow_gate"]["gate"] == "sector_shock_validate"
    assert alab["decision"] == "validate_entry"
    assert alab["amount"] == 0


def test_deployment_throttle_caps_low_probe_flow_amount() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        capital_flow_engine=StubCapitalFlowEngine({
            "ALAB": {
                "score": 72.0,
                "verdict": "constructive",
                "volume_state": "expanding_up",
                "components": {
                    "relative_strength": 88.0,
                    "relative_volume": 70.0,
                    "volume_confirmation": 70.0,
                    "accumulation_distribution": 72.0,
                    "sector_rotation": 90.0,
                    "theme_rotation": 90.0,
                    "event_reaction": 50.0,
                },
                "reasoning": ["daily flow constructive"],
            },
        }),  # type: ignore[arg-type]
        intraday_data_provider=StubIntradayProvider({
            "ALAB": [
                _bar(0, 101, 102, 100, 101.5, 1_000),
                _bar(5, 101.5, 102, 101, 101.8, 1_200),
                _bar(30, 101.8, 105, 101.5, 104.5, 2_000),
            ],
            "QQQ": [
                _bar(0, 100, 100.5, 99.8, 100.1, 10_000),
                _bar(30, 100.1, 100.4, 99.9, 100.2, 12_000),
            ],
        }),  # type: ignore[arg-type]
    )

    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={"buy_plan": []},
        gems=[{"ticker": "ALAB", "score": 88, "reason": "earnings breakout revenue growth"}],
        cash_available=5_000,
        regime={"state": "risk_on"},
        exit_plans={},
    )

    alab = plan["opportunities"][0]
    assert alab["capital_flow_gate"]["gate"] == "probe_allowed"
    assert alab["deployment_throttle"]["max_deploy_amount"] == 250.0
    assert alab["max_active_amount"] <= 250.0
    assert alab["probe_amount"] <= 250.0


def test_constructive_entry_allows_small_probe_not_validate_only() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        capital_flow_engine=StubCapitalFlowEngine({
            "ALAB": {
                "score": 71.0,
                "verdict": "constructive",
                "volume_state": "expanding_up",
                "components": {
                    "relative_strength": 100.0,
                    "relative_volume": 72.0,
                    "volume_confirmation": 72.0,
                    "accumulation_distribution": 71.0,
                    "sector_rotation": 100.0,
                    "theme_rotation": 100.0,
                    "event_reaction": 55.0,
                },
                "reasoning": ["daily flow constructive"],
            },
        }),  # type: ignore[arg-type]
        intraday_data_provider=StubIntradayProvider({
            "ALAB": [
                _bar(0, 348, 350, 338, 340, 200_000, previous_close=363),
                _bar(30, 340, 350, 338, 347, 300_000, previous_close=363),
            ],
            "QQQ": [
                _bar(0, 100, 100.2, 99, 99.5, 1_000_000),
                _bar(30, 99.5, 100, 98.5, 99, 1_200_000),
            ],
        }),  # type: ignore[arg-type]
    )

    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={"buy_plan": []},
        gems=[{"ticker": "ALAB", "score": 88, "reason": "earnings breakout revenue growth"}],
        cash_available=5_000,
        regime={"state": "risk_on"},
        exit_plans={},
    )

    alab = plan["opportunities"][0]
    assert 55 <= alab["entry_quality"]["score"] < 70
    assert alab["entry_quality"]["state"] == "constructive"
    assert alab["capital_flow_gate"]["gate"] == "small_probe_allowed"
    assert alab["active_capital_status"] == "probe"
    assert alab["deployment_throttle"]["max_deploy_amount"] == 250.0


def test_active_profit_distribution_flow_blocks_deployment() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        capital_flow_engine=StubCapitalFlowEngine({
            "AVGO": {
                "score": 25.0,
                "verdict": "distribution",
                "volume_state": "distribution",
                "relative_strength_20d": -0.08,
                "volume_ratio_1d": 3.0,
                "components": {
                    "relative_strength": 20.0,
                    "volume_confirmation": 20.0,
                    "theme_rotation": 50.0,
                    "event_reaction": 50.0,
                },
                "reasoning": ["flow=distribution"],
            },
        }),  # type: ignore[arg-type]
    )

    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={"buy_plan": []},
        gems=[
            {"ticker": "AVGO", "score": 95, "reason": "earnings beat and raise AI guidance"},
        ],
        cash_available=5_000,
        regime={"state": "risk_on"},
        exit_plans={},
        market_interpretation={
            "AVGO": {
                "surprise_profile": "positive_fundamental_negative_price_reaction",
            }
        },
    )

    opportunity = plan["opportunities"][0]
    assert opportunity["decision"] == "watch_cash"
    assert opportunity["active_capital_status"] == "validate_first"
    assert opportunity["capital_flow"]["verdict"] == "distribution"
    assert "Capital flow does not confirm" in opportunity["must_not_deploy_reason"]
    assert plan["cash_is_valid"] is True


def test_bullish_event_rejected_by_price_hard_blocks_deployment() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        capital_flow_engine=StubCapitalFlowEngine({
            "AVGO": {
                "score": 78.0,
                "verdict": "constructive",
                "volume_state": "normal",
                "relative_strength_20d": 0.10,
                "volume_ratio_1d": 2.5,
                "components": {
                    "relative_strength": 80.0,
                    "relative_volume": 80.0,
                    "volume_confirmation": 80.0,
                    "accumulation_distribution": 70.0,
                    "sector_rotation": 80.0,
                    "theme_rotation": 80.0,
                    "event_reaction": 50.0,
                },
                "reasoning": ["flow=constructive"],
            },
        }),  # type: ignore[arg-type]
    )

    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={"buy_plan": []},
        gems=[{"ticker": "AVGO", "score": 95, "reason": "earnings beat and raise AI guidance"}],
        cash_available=5_000,
        regime={"state": "risk_on"},
        exit_plans={},
        market_interpretation={
            "AVGO": {
                "narrative": "AI Infrastructure",
                "surprise_profile": "positive_fundamental_negative_price_reaction",
            }
        },
    )

    opportunity = plan["opportunities"][0]
    assert opportunity["capital_flow"]["event_reaction"] == "bullish_event_rejected_by_price"
    assert opportunity["capital_flow_gate"]["gate"] == "event_rejected_by_price"
    assert opportunity["decision"] == "validate_entry"
    assert opportunity["active_capital_status"] == "validate_first"
    assert "Market rejected good news" in opportunity["must_not_deploy_reason"]
    assert plan["cash_is_valid"] is True


def test_weak_ai_style_rotation_blocks_non_survivor_ai_probe() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        capital_flow_engine=StubCapitalFlowEngine({
            "ALAB": {
                "score": 72.0,
                "verdict": "constructive",
                "volume_state": "normal",
                "components": {
                    "relative_strength": 80.0,
                    "relative_volume": 70.0,
                    "volume_confirmation": 70.0,
                    "accumulation_distribution": 70.0,
                    "sector_rotation": 70.0,
                    "theme_rotation": 70.0,
                    "event_reaction": 50.0,
                },
                "reasoning": ["flow=constructive"],
            },
        }),  # type: ignore[arg-type]
        style_rotation_engine=StubStyleRotationEngine({
            "AI Growth": {
                "style": "AI Growth",
                "status": "weak",
                "position_size_multiplier": 0.7,
                "reason": "AI Growth style is weak: group -2.0% vs benchmark -2.4% relative.",
            }
        }),  # type: ignore[arg-type]
    )

    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={"buy_plan": []},
        gems=[{"ticker": "ALAB", "score": 90, "reason": "AI infrastructure breakout"}],
        cash_available=5_000,
        regime={"state": "risk_on"},
        exit_plans={},
        market_interpretation={
            "ALAB": {
                "narrative": "AI Infrastructure",
                "surprise_profile": "not_measured",
            }
        },
        style_rotation=service._style_rotation_context(),  # noqa: SLF001
    )

    opportunity = plan["opportunities"][0]
    assert opportunity["style_rotation"]["status"] == "weak"
    assert opportunity["capital_flow_gate"]["gate"] == "style_rotation_veto"
    assert opportunity["decision"] == "watch_cash"
    assert opportunity["active_capital_status"] == "observe"
    assert opportunity["amount"] == 0
    assert "hard deployment veto" in opportunity["must_not_deploy_reason"]
    assert plan["default_action"] == "hold_cash"
    assert plan["cash_is_valid"] is True


def test_exit_plan_fields_surface_in_active_buy_plan_opportunity() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        capital_flow_engine=StubCapitalFlowEngine({
            "MRVL": {
                "score": 88.0,
                "verdict": "accumulation",
                "volume_state": "expanding_up",
                "components": {
                    "relative_strength": 90.0,
                    "relative_volume": 88.0,
                    "volume_confirmation": 88.0,
                    "accumulation_distribution": 80.0,
                    "sector_rotation": 85.0,
                    "theme_rotation": 85.0,
                    "event_reaction": 50.0,
                },
                "reasoning": ["flow=accumulation"],
            },
        }),  # type: ignore[arg-type]
    )

    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={
            "buy_plan": [
                {
                    "ticker": "MRVL",
                    "amount": 500.0,
                    "entry_status": "buy_now",
                    "entry_timing_action": "buy_now",
                    "estimated_shares": 4,
                }
            ]
        },
        gems=[],
        cash_available=5_000,
        regime={"state": "risk_on"},
        exit_plans={
            "MRVL": {
                "initial_stop": 70.0,
                "take_profit_1": 84.0,
                "take_profit_2": 92.0,
                "max_holding_days": 15,
            }
        },
    )

    opportunity = plan["opportunities"][0]
    assert opportunity["exit_plan"]["initial_stop"] == 70.0
    assert "stop below $70.00" in opportunity["exit_condition"]
    assert "take partial profit near $84.00" in opportunity["exit_condition"]
    assert "time stop 15 days" in opportunity["exit_condition"]


def test_daily_playbook_and_risk_exposure_map_surface_ai_pullback() -> None:
    class ConcentratedPortfolio(StubPortfolioService):
        def get_portfolio_summary(self, refresh_prices: bool = True) -> dict[str, Any]:
            return {
                "total_value": 10_000,
                "positions": [
                    {"ticker": "NVDA", "current_value": 4_500, "current_price": 200, "weight": 0.45},
                    {"ticker": "AVGO", "current_value": 2_000, "current_price": 400, "weight": 0.20},
                    {"ticker": "QQQ", "current_value": 1_000, "current_price": 700, "weight": 0.10},
                ],
            }

    service = WeeklyPlanService(
        portfolio_service=ConcentratedPortfolio(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        style_rotation_engine=StubStyleRotationEngine({
            "AI Growth": {
                "style": "AI Growth",
                "status": "weak",
                "position_size_multiplier": 0.7,
                "reason": "AI Growth style is weak.",
            },
            "Financial": {
                "style": "Financial",
                "status": "strong",
                "position_size_multiplier": 1.3,
                "reason": "Financial style is strong.",
            },
        }),  # type: ignore[arg-type]
        capital_flow_engine=StubCapitalFlowEngine({
            "AVGO": {
                "score": 35.0,
                "verdict": "distribution",
                "volume_state": "distribution",
                "components": {
                    "relative_strength": 20.0,
                    "relative_volume": 20.0,
                    "volume_confirmation": 20.0,
                    "accumulation_distribution": 20.0,
                    "sector_rotation": 20.0,
                    "theme_rotation": 20.0,
                    "event_reaction": 20.0,
                },
                "reasoning": ["flow=distribution"],
            }
        }),  # type: ignore[arg-type]
    )

    plan = service.generate(budget=2_500, refresh_prices=False)

    playbook = plan["daily_playbook"]
    risk_map = plan["risk_exposure_map"]
    ai_bucket = next(row for row in risk_map["buckets"] if row["bucket"] == "AI Growth")
    assert "AI Pullback" in playbook["market_regime"]
    assert any(action.startswith("Hold NVDA") for action in playbook["primary_actions"])
    assert playbook["cash_target_pct"] >= 0.20
    assert ai_bucket["weight"] > 0.60
    assert risk_map["alerts"]


def test_catalyst_score_from_interpretation_bullish_confirmed():
    interp = {"expectation": "high", "positioning": "bullish"}
    assert _catalyst_score_from_interpretation(interp) == 75


def test_catalyst_score_from_interpretation_neutral():
    interp = {"expectation": "normal", "positioning": "neutral"}
    assert _catalyst_score_from_interpretation(interp) == 40


def test_catalyst_score_from_interpretation_bearish():
    interp = {"expectation": "normal", "positioning": "bearish"}
    assert _catalyst_score_from_interpretation(interp) == 20


def test_catalyst_score_from_interpretation_missing():
    assert _catalyst_score_from_interpretation({}) == 45


def test_catalyst_score_from_interpretation_elevated_bullish_attention():
    interp = {"expectation": "elevated", "positioning": "bullish_attention"}
    assert _catalyst_score_from_interpretation(interp) == 58


def test_setup_score_from_entry_timing_buy_now():
    assert _setup_score_from_entry_timing({"action": "buy_now"}) == 72  # 62 + 10


def test_setup_score_from_entry_timing_watch():
    assert _setup_score_from_entry_timing({"action": "watch"}) == 47  # 62 - 15


def test_setup_score_from_entry_timing_missing():
    assert _setup_score_from_entry_timing({}) == 62


def test_build_actions_excludes_avoid_tickers():
    allocation = {
        "buy_plan": [
            {"ticker": "CRDO", "amount": 500.0, "entry_status": "buy_now",
             "estimated_shares": 4, "entry_zone": 120.0},
        ],
        "risk_flags": [],
    }
    active_profit_plan = {
        "opportunities": [
            {"ticker": "CRDO", "decision": "avoid"},
        ]
    }
    result = WeeklyPlanService._build_actions(
        broker_status={"positions_count": 1, "last_synced_at": "2026-06-03"},
        portfolio={"positions": []},
        allocation=allocation,
        regime={"state": "risk_on", "alpha_lab_multiplier": 1.0},
        gems=[],
        cash_available=5000.0,
        dynamic_main_analysis={},
        dynamic_sleeve_analysis={},
        active_profit_plan=active_profit_plan,
    )
    tickers_in_actions = [
        item.get("ticker") for item in result.get("action_items", [])
    ]
    assert "CRDO" not in tickers_in_actions


def test_build_actions_downgrades_watch_cash_to_watch():
    allocation = {
        "buy_plan": [
            {"ticker": "MRVL", "amount": 400.0, "entry_status": "buy_now",
             "estimated_shares": 3, "entry_zone": 80.0},
        ],
        "risk_flags": [],
    }
    active_profit_plan = {
        "opportunities": [
            {"ticker": "MRVL", "decision": "watch_cash"},
        ]
    }
    result = WeeklyPlanService._build_actions(
        broker_status={"positions_count": 1, "last_synced_at": "2026-06-03"},
        portfolio={"positions": []},
        allocation=allocation,
        regime={"state": "risk_on", "alpha_lab_multiplier": 1.0},
        gems=[],
        cash_available=5000.0,
        dynamic_main_analysis={},
        dynamic_sleeve_analysis={},
        active_profit_plan=active_profit_plan,
    )
    watch_items = [
        item for item in result.get("action_items", [])
        if item.get("ticker") == "MRVL"
    ]
    assert len(watch_items) == 1
    assert watch_items[0]["priority"] == "watch"


def test_build_actions_hold_cash_overrides_selective_buy() -> None:
    """When active_profit_plan.default_action = hold_cash, actions.default_action
    must NOT be selective_buy — even if cash is available and market is risk_on.
    """
    result = WeeklyPlanService._build_actions(
        broker_status={"positions_count": 2, "last_synced_at": "2026-06-03"},
        portfolio={"positions": []},
        allocation={"buy_plan": [], "risk_flags": []},
        regime={"state": "risk_on", "alpha_lab_multiplier": 1.0},
        gems=[],
        cash_available=5_000.0,
        dynamic_main_analysis={},
        dynamic_sleeve_analysis={},
        active_profit_plan={
            "default_action": "hold_cash",
            "opportunities": [],
        },
    )
    assert result["default_action"] != "selective_buy", (
        "hold_cash in active_profit_plan must override selective_buy"
    )


def test_build_actions_validate_first_shows_validate_wording_not_buy() -> None:
    """validate_first opportunities must show validate/watch wording with amount=0.

    They must NOT fall through to 'Consider buying X for $500'.
    """
    allocation = {
        "buy_plan": [
            {"ticker": "ALAB", "amount": 500.0, "entry_status": "buy_now",
             "estimated_shares": 5, "entry_zone": 100.0},
        ],
        "risk_flags": [],
    }
    result = WeeklyPlanService._build_actions(
        broker_status={"positions_count": 2, "last_synced_at": "2026-06-03"},
        portfolio={"positions": []},
        allocation=allocation,
        regime={"state": "risk_on", "alpha_lab_multiplier": 1.0},
        gems=[],
        cash_available=5_000.0,
        dynamic_main_analysis={},
        dynamic_sleeve_analysis={},
        active_profit_plan={
            "default_action": "hold_cash",
            "opportunities": [
                {"ticker": "ALAB", "decision": "validate_first"},
            ],
        },
    )
    alab_items = [
        item for item in result.get("action_items", [])
        if item.get("ticker") == "ALAB"
    ]
    assert len(alab_items) == 1
    item = alab_items[0]
    action_text = item["action"].lower()
    assert item.get("amount", -1) == 0, "validate_first amount must be 0"
    assert "validate" in action_text or "watch" in action_text, (
        f"validate_first action must say validate/watch, got: {item['action']!r}"
    )
    assert "consider buying" not in action_text, (
        "validate_first must not produce 'Consider buying' wording"
    )


def test_build_actions_hold_cash_zeroes_alpha_lab_budget() -> None:
    """When hold_cash, alpha-lab entries with 'up to $X' wording must not appear."""
    result = WeeklyPlanService._build_actions(
        broker_status={"positions_count": 2, "last_synced_at": "2026-06-03"},
        portfolio={"positions": []},
        allocation={"buy_plan": [], "risk_flags": []},
        regime={"state": "risk_on", "alpha_lab_multiplier": 1.0},
        gems=[
            {"ticker": "RKLB", "score": 85, "reason": "momentum breakout"},
        ],
        cash_available=5_000.0,
        dynamic_main_analysis={},
        dynamic_sleeve_analysis={},
        active_profit_plan={
            "default_action": "hold_cash",
            "opportunities": [],
        },
    )
    alpha_items = [
        item for item in result.get("action_items", [])
        if "up to $" in item.get("action", "").lower()
        or "alpha-lab" in item.get("action", "").lower()
    ]
    assert len(alpha_items) == 0, (
        f"hold_cash must suppress alpha-lab deploy entries, found: {alpha_items}"
    )


def test_build_actions_gem_with_validate_first_in_plan_uses_watch_wording() -> None:
    """A gem ticker whose opportunity has validate_first must not show 'up to $X' deploy wording.

    The alpha-lab block iterates gems directly, bypassing plan_decisions — this test
    proves the block must also gate on plan_decisions for gem tickers.
    """
    result = WeeklyPlanService._build_actions(
        broker_status={"positions_count": 2, "last_synced_at": "2026-06-03"},
        portfolio={"positions": []},
        allocation={"buy_plan": [], "risk_flags": []},
        regime={"state": "risk_on", "alpha_lab_multiplier": 1.0},
        gems=[
            {"ticker": "WULF", "score": 80, "reason": "momentum"},
        ],
        cash_available=5_000.0,
        dynamic_main_analysis={},
        dynamic_sleeve_analysis={},
        active_profit_plan={
            "default_action": "select_best_profit_setup",
            "opportunities": [
                {
                    "ticker": "WULF",
                    "decision": "validate_first",
                    "active_capital_status": "validate_first",
                    "amount": 250,
                },
            ],
        },
    )
    wulf_items = [x for x in result["action_items"] if x.get("ticker") == "WULF"]
    assert len(wulf_items) == 1
    item = wulf_items[0]
    assert item["amount"] == 0, "validate_first gem must have amount=0"
    assert "validate" in item["action"].lower() or "watch" in item["action"].lower(), (
        f"validate_first gem must use watch/validate wording, got: {item['action']!r}"
    )
    assert "up to $" not in item["action"].lower(), (
        f"validate_first gem must not show deploy amount, got: {item['action']!r}"
    )


def test_build_actions_gem_validate_entry_decision_but_validate_first_status_is_gated() -> None:
    """validate_entry decision + validate_first active_capital_status must be gated.

    WULF scenario: decision = validate_entry, active_capital_status = validate_first.
    The gating checks only decision == 'validate_first' today — it misses this case.
    The fix must also check active_capital_status == 'validate_first'.
    """
    result = WeeklyPlanService._build_actions(
        broker_status={"positions_count": 2, "last_synced_at": "2026-06-03"},
        portfolio={"positions": []},
        allocation={"buy_plan": [], "risk_flags": []},
        regime={"state": "risk_on", "alpha_lab_multiplier": 1.0},
        gems=[
            {"ticker": "WULF", "score": 75, "reason": "momentum"},
        ],
        cash_available=5_000.0,
        dynamic_main_analysis={},
        dynamic_sleeve_analysis={},
        active_profit_plan={
            "default_action": "select_best_profit_setup",
            "opportunities": [
                {
                    "ticker": "WULF",
                    "decision": "validate_entry",          # NOT validate_first
                    "active_capital_status": "validate_first",  # but status IS validate_first
                    "amount": 300,
                    "probe_amount": 75,
                },
            ],
        },
    )
    wulf_items = [x for x in result["action_items"] if x.get("ticker") == "WULF"]
    assert len(wulf_items) == 1
    item = wulf_items[0]
    assert item["amount"] == 0, (
        f"active_capital_status=validate_first must produce amount=0, got {item['amount']}"
    )
    assert "validate" in item["action"].lower() or "watch" in item["action"].lower(), (
        f"validate_first status must use validate/watch wording, got: {item['action']!r}"
    )
    assert "up to $" not in item["action"].lower()


def test_build_actions_gem_with_probe_entry_uses_probe_amount() -> None:
    """A gem with probe_entry in active_profit_plan should use probe_amount, not generic per_name."""
    result = WeeklyPlanService._build_actions(
        broker_status={"positions_count": 2, "last_synced_at": "2026-06-03"},
        portfolio={"positions": []},
        allocation={"buy_plan": [], "risk_flags": []},
        regime={"state": "risk_on", "alpha_lab_multiplier": 1.0},
        gems=[
            {"ticker": "ALAB", "score": 88, "reason": "earnings breakout"},
        ],
        cash_available=5_000.0,
        dynamic_main_analysis={},
        dynamic_sleeve_analysis={},
        active_profit_plan={
            "default_action": "select_best_profit_setup",
            "opportunities": [
                {
                    "ticker": "ALAB",
                    "decision": "probe_entry",
                    "active_capital_status": "probe",
                    "amount": 1_000,
                    "probe_amount": 175,
                    "must_not_deploy_reason": "Scale only after confirmation.",
                },
            ],
        },
    )
    alab_items = [x for x in result["action_items"] if x.get("ticker") == "ALAB"]
    assert len(alab_items) == 1
    item = alab_items[0]
    # probe_amount (175) must be used, not the generic alpha_cash/3 (~250)
    assert item["amount"] == 175, (
        f"probe_entry gem must use probe_amount=175, got amount={item['amount']}"
    )
    assert "probe" in item["action"].lower() or "world" in item["action"].lower(), (
        f"probe_entry gem action should reference probe/world-model, got: {item['action']!r}"
    )


def test_build_actions_non_selected_probe_candidate_becomes_watch() -> None:
    result = WeeklyPlanService._build_actions(
        broker_status={"positions_count": 2, "last_synced_at": "2026-06-03"},
        portfolio={"positions": []},
        allocation={"buy_plan": [], "risk_flags": []},
        regime={"state": "risk_on", "alpha_lab_multiplier": 1.0},
        gems=[
            {"ticker": "ALAB", "score": 88, "reason": "earnings breakout"},
        ],
        cash_available=5_000.0,
        dynamic_main_analysis={},
        dynamic_sleeve_analysis={},
        active_profit_plan={
            "default_action": "select_best_profit_setup",
            "opportunities": [
                {
                    "ticker": "ALAB",
                    "decision": "probe_entry",
                    "active_capital_status": "probe",
                    "amount": 1_000,
                    "probe_amount": 175,
                    "portfolio_construction": {
                        "selected": False,
                        "target_amount": 0.0,
                        "reason": "Higher-ranked setups own today's active-profit budget.",
                    },
                },
            ],
        },
    )
    alab_items = [x for x in result["action_items"] if x.get("ticker") == "ALAB"]
    assert len(alab_items) == 1
    item = alab_items[0]
    assert item["amount"] == 0
    assert "watch" in item["action"].lower()


def test_build_actions_selected_scale_candidate_gets_visible_deploy_action() -> None:
    result = WeeklyPlanService._build_actions(
        broker_status={"positions_count": 2, "last_synced_at": "2026-06-03"},
        portfolio={"positions": []},
        allocation={"buy_plan": [], "risk_flags": []},
        regime={"state": "risk_on", "alpha_lab_multiplier": 1.0},
        gems=[],
        cash_available=5_000.0,
        dynamic_main_analysis={},
        dynamic_sleeve_analysis={},
        active_profit_plan={
            "default_action": "select_best_profit_setup",
            "opportunities": [
                {
                    "ticker": "LFVN",
                    "decision": "probe_entry",
                    "active_capital_status": "scale_candidate",
                    "amount": 1_000,
                    "probe_amount": 175,
                    "construction_target_amount": 250,
                    "portfolio_construction": {
                        "selected": True,
                        "target_amount": 250.0,
                        "rank": 1,
                    },
                },
            ],
        },
    )
    lfvn_items = [x for x in result["action_items"] if x.get("ticker") == "LFVN"]
    assert len(lfvn_items) == 1
    item = lfvn_items[0]
    assert item["amount"] == 250
    assert "scale" in item["action"].lower() or "probe" in item["action"].lower()


def test_build_actions_skips_redundant_overweight_risk_flags_when_trim_exists() -> None:
    result = WeeklyPlanService._build_actions(
        broker_status={"positions_count": 2, "last_synced_at": "2026-06-03"},
        portfolio={
            "total_value": 10_000,
            "positions": [
                {"ticker": "QQQ", "weight": 0.243, "current_value": 2_430},
            ],
        },
        allocation={
            "buy_plan": [],
            "risk_flags": [
                "QQQ exceeds the 20% max-position cap at 24.3% of portfolio value.",
            ],
        },
        regime={"state": "risk_on", "alpha_lab_multiplier": 1.0},
        gems=[],
        cash_available=5_000.0,
        dynamic_main_analysis={},
        dynamic_sleeve_analysis={},
        active_profit_plan={"default_action": "hold_cash", "opportunities": []},
    )
    generic_flags = [
        x for x in result["action_items"]
        if x.get("action") == "Do not add to concentrated/overweight exposure."
    ]
    trim_flags = [x for x in result["action_items"] if x.get("ticker") == "QQQ"]
    assert generic_flags == []
    assert len(trim_flags) == 1
    assert "trim" in trim_flags[0]["action"].lower()


def _make_weekly_service_with_wm(wm_store=None):
    """Build a WeeklyPlanService with an optional wm_store."""
    return WeeklyPlanService(
        portfolio_service=StubPortfolioService(),
        allocation_service=AllocationService(price_service=StubPriceService()),
        price_service=StubPriceService(),
        broker_agent=StubBrokerAgent(),
        gem_service=StubGemService(),
        dynamic_core_selector=None,
        discovery_service=StubDiscoveryService(),
        world_model_context_provider=StubWorldModelContextProvider(),
        market_interpretation_provider=StubMarketInterpretationProvider(),
        wm_store=wm_store,
    )


def test_actions_include_evidence_package_fields() -> None:
    """Each action item dict must carry event_ids_used, evidence_strength, allowed_action."""
    svc = _make_weekly_service_with_wm(wm_store=None)
    plan = svc.generate(refresh_prices=False)
    action_items = plan["actions"].get("action_items", [])
    for action in action_items:
        assert "event_ids_used" in action, f"Missing event_ids_used in action: {action}"
        assert "evidence_strength" in action, f"Missing evidence_strength: {action}"
        assert "allowed_action" in action, f"Missing allowed_action: {action}"


def test_no_wm_store_yields_validate_first() -> None:
    """With no wm_store, every action defaults to validate_first / insufficient."""
    svc = _make_weekly_service_with_wm(wm_store=None)
    plan = svc.generate(refresh_prices=False)
    action_items = plan["actions"].get("action_items", [])
    for action in action_items:
        assert action["event_ids_used"] == []
        assert action["evidence_strength"] == "insufficient"
        assert action["allowed_action"] == "validate_first"


def test_active_profit_opportunities_carry_session_gate_fields() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
    )
    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={"buy_plan": []},
        gems=[{"ticker": "HOT", "score": 88, "reason": "earnings breakout revenue growth"}],
        cash_available=5_000,
        regime={"state": "risk_on"},
        exit_plans={},
    )
    assert plan["opportunities"], "expected at least one opportunity for assertion"
    opp = plan["opportunities"][0]
    assert "session_mode" in opp
    assert "session_verdict" in opp
    assert "allowed_action_now" in opp
    assert "next_execution_window" in opp
    assert opp["allowed_action_now"] in {"plan_only", "validate_only", "deploy"}


# ---------------------------------------------------------------------------
# Relative Strength Engine integration
# ---------------------------------------------------------------------------

class StubRSEngine:
    def analyze(self, tickers: list) -> dict:
        return {
            "as_of": "2026-06-04",
            "benchmark": "QQQ",
            "benchmark_change_pct": 0.3,
            "leaders": [],
            "laggards": [],
            "protected_names": [],
            "rejected_names": [{"ticker": "AVGO", "rs_status": "rejected", "rs_multiplier": 0.5,
                                 "rs_score": 22.0, "rs_vs_benchmark": -4.5, "rs_vs_basket": -3.2,
                                 "verdict": "AVGO rejected — underperforming benchmark and basket."}],
            "tickers": [
                {"ticker": "AVGO", "rs_status": "rejected", "rs_multiplier": 0.5, "rs_score": 22.0,
                 "rs_vs_benchmark": -4.5, "rs_vs_basket": -3.2,
                 "verdict": "AVGO rejected — underperforming benchmark and basket."},
            ],
        }


def test_relative_strength_key_present_in_plan() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        rs_engine=StubRSEngine(),  # type: ignore[arg-type]
    )
    plan = service.generate(refresh_prices=False)
    assert "relative_strength" in plan
    assert plan["relative_strength"]["benchmark"] == "QQQ"


def test_rs_gate_downgrades_rejected_ticker() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        rs_engine=StubRSEngine(),  # type: ignore[arg-type]
    )
    rs_result = {
        "tickers": [
            {"ticker": "HOT", "rs_status": "rejected", "rs_multiplier": 0.5,
             "verdict": "HOT rejected — underperforming benchmark."},
        ]
    }
    plan = service._active_profit_plan(  # noqa: SLF001
        portfolio={"total_value": 10_000, "positions": []},
        allocation={"buy_plan": []},
        gems=[{"ticker": "HOT", "score": 88, "reason": "earnings breakout revenue growth"}],
        cash_available=5_000,
        regime={"state": "risk_on"},
        exit_plans={},
        relative_strength=rs_result,
    )
    assert plan["opportunities"], "expected at least one opportunity"
    hot_opp = next((o for o in plan["opportunities"] if o.get("ticker") == "HOT"), None)
    assert hot_opp is not None
    assert hot_opp.get("rs_status") == "rejected"
    assert hot_opp.get("active_capital_status") == "validate_first"


def test_rs_none_returns_empty_relative_strength() -> None:
    service = WeeklyPlanService(
        portfolio_service=StubPortfolioService(),  # type: ignore[arg-type]
        allocation_service=AllocationService(price_service=StubPriceService()),  # type: ignore[arg-type]
        price_service=StubPriceService(),  # type: ignore[arg-type]
        broker_agent=StubBrokerAgent(),  # type: ignore[arg-type]
        gem_service=StubGemService(),  # type: ignore[arg-type]
        dynamic_core_selector=None,
        rs_engine=None,
    )
    plan = service.generate(refresh_prices=False)
    assert "relative_strength" in plan
    assert plan["relative_strength"] == {}
