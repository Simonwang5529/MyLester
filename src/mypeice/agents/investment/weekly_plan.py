from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

RANKING_MODE_LEGACY = "LEGACY"
RANKING_MODE_HYBRID = "HYBRID"
RANKING_MODE_NEXTGEN = "NEXTGEN"
_RANKING_MODES = {
    RANKING_MODE_LEGACY,
    RANKING_MODE_HYBRID,
    RANKING_MODE_NEXTGEN,
}

from mypeice.agents.investment.allocation import AllocationService
from mypeice.agents.investment.broker_integration import BrokerIntegrationAgent
from mypeice.agents.investment.capital_flow_engine import (
    CapitalFlowEngine,
    apply_event_reaction,
)
from mypeice.agents.investment.config import (
    ACCOUNT_RISK_PCT,
    CORE_ANCHOR_WEIGHTS,
    DEFAULT_TARGET_WEIGHTS,
    DYNAMIC_MAIN_SLOTS,
    DYNAMIC_MAIN_WEIGHT,
    DYNAMIC_SLEEVE_SLOTS,
    DYNAMIC_SLEEVE_WEIGHT,
    get_risk_profile,
    risk_profile_summary,
)
from mypeice.agents.investment.discovery import EMOTION_DYNAMIC_UNIVERSE, MarketDiscoveryService
from mypeice.agents.investment.dynamic_core import LARGE_CAP_POOL, DynamicCoreSelector
from mypeice.agents.investment.exit_plan import ExitPlanService, NoOpExitPlanService
from mypeice.agents.investment.factor_registry import (
    canonical_active_factor_values,
    FactorRegistryStore,
    score_active_opportunity,
)
from mypeice.agents.investment.gem_backtest import GemBacktestService
from mypeice.agents.investment.intraday_flow_context import build_intraday_flow_context
from mypeice.agents.investment.journal import JournalService, NoOpJournalService
from mypeice.agents.investment.portfolio import PortfolioService
from mypeice.agents.investment.portfolio_construction import (
    build_active_portfolio_construction,
)
from mypeice.agents.investment.prices import PriceService
from mypeice.agents.investment.regime_router import RegimeRouterService
from mypeice.agents.investment.session_context import build_session_context
from mypeice.agents.investment.session_decision import apply_session_gate
from mypeice.agents.investment.shared_market_context import build_shared_market_context
from mypeice.agents.investment.small_cap_research import SmallCapResearchService
from mypeice.agents.investment.relative_strength import RelativeStrengthEngine, RS_MULTIPLIERS
from mypeice.agents.investment.style_rotation import StyleRotationEngine, style_for_ticker
from mypeice.agents.investment.experience_replay import ExperienceReplayService
from mypeice.agents.investment.watchlist import (
    GEM_WATCHLIST,
    SOURCE_EVENT_READ_THROUGH,
    THEME_TICKER_MAP,
)


def classify_market_regime(price_rows: list[dict]) -> dict:
    """Classify market regime from QQQ price rows. Returns state, multipliers, distances."""
    closes = [float(row["close"]) for row in price_rows if row.get("close")]
    if len(closes) < 60:
        return {
            "state": "unknown",
            "multipliers": {
                "core_multiplier": 1.0,
                "dynamic_multiplier": 0.5,
                "alpha_lab_multiplier": 0.0,
            },
            "core_deploy_style": "staged",
            "reason": "Not enough QQQ history.",
        }
    last = closes[-1]
    sma50 = sum(closes[-50:]) / 50
    sma200 = sum(closes[-200:]) / 200 if len(closes) >= 200 else sum(closes) / len(closes)
    drawdown_20d = (last / max(closes[-20:])) - 1.0

    distance_to_sma50 = (last - sma50) / sma50
    distance_to_sma200 = (last - sma200) / sma200
    above_50 = last > sma50
    above_200 = last > sma200
    trend_up = sma50 > sma200

    if drawdown_20d <= -0.08 or not above_200:
        state, style, dyn, alpha = "defensive", "slow", 0.0, 0.0
        reason = f"QQQ defensive: 20d drawdown {drawdown_20d:.1%} or below SMA200."
    elif not above_50 or not trend_up:
        state, style, dyn, alpha = "cautious", "staged", 0.5, 0.0
        reason = "QQQ cautious: below SMA50 or SMA50 not above SMA200."
    else:
        state, style, dyn, alpha = "risk_on", "normal", 1.0, 1.0
        reason = "QQQ above SMA50 and SMA200 with no severe 20d drawdown."

    return {
        "state": state,
        "qqq_close": round(last, 2),
        "qqq_sma50": round(sma50, 2),
        "qqq_sma200": round(sma200, 2),
        "qqq_drawdown_20d": round(drawdown_20d, 4),
        "qqq_distance_to_sma50": round(distance_to_sma50, 4),
        "qqq_distance_to_sma200": round(distance_to_sma200, 4),
        "multipliers": {
            "core_multiplier": 1.0,
            "dynamic_multiplier": dyn,
            "alpha_lab_multiplier": alpha,
        },
        "core_deploy_style": style,
        "reason": reason,
    }


def normalize_ranking_mode(value: Any) -> str:
    text = str(value or "").strip().upper()
    if text in _RANKING_MODES:
        return text
    return RANKING_MODE_LEGACY


_DYNAMIC_TICKER_BLOCKLIST = frozenset(
    {
        "AOL",
        "ASSET",
        "AUM",
        "BNN",
        "CHIPS",
        "DRAM",
        "EPYC",
        "FDA",
        "FOMO",
        "IFX",
        "KOSPI",
        "NFP",
        "SK",
        "TSMC",
        "WSJ",
        "XLK",
        "XTRA",
        "YTD",
    }
)

TECH_ALPHA_THEME_ALLOWLIST = frozenset({
    "ai_infrastructure",
    "semiconductors",
    "defense_aerospace",
    "space_satellite",
    "quantum",
    "energy_nuclear",
    "cloud_software",
    "cybersecurity",
})

TECH_ALPHA_EXCLUDED_TICKERS = frozenset({
    "HIMS",
    "TEM",
    "TMDX",
    "CELH",
    "VKTX",
    "PCVX",
    "NUVL",
    "ACLX",
    "GERN",
    "ARWR",
    "NU",
    "SOFI",
    "AFRM",
    "HOOD",
    "UPST",
    "TOST",
    "SQ",
    "PYPL",
    "ELF",
    "CAVA",
    "SHAK",
    "BROS",
    "CHWY",
    "DUOL",
    "RDDT",
    "GME",
    "AMC",
})


def _fast_static_core_report(dynamic_universe: list[str]) -> tuple[dict[str, float], dict[str, Any]]:
    return DEFAULT_TARGET_WEIGHTS, {
        "method": "static_fast_path",
        "selected": list(DEFAULT_TARGET_WEIGHTS),
        "scores": [],
        "candidate_pool": dynamic_universe,
        "dynamic_main": [],
        "satellites": [],
        "target_weights": dict(DEFAULT_TARGET_WEIGHTS),
        "refresh": "skipped_live_probes",
        "warning": (
            "Fast dashboard path: live dynamic-core scoring skipped because "
            "refresh_prices=false."
        ),
    }


class WeeklyPlanService:
    """Build the single-page daily action plan shown on the dashboard.

    This service is intentionally conservative: it gives suggested manual
    actions only. Schwab/broker data is read-only and no order is placed.
    """

    def __init__(
        self,
        *,
        portfolio_service: PortfolioService,
        allocation_service: AllocationService,
        price_service: PriceService,
        broker_agent: BrokerIntegrationAgent,
        gem_service: GemBacktestService,
        dynamic_core_selector: DynamicCoreSelector | None = None,
        discovery_service: MarketDiscoveryService | None = None,
        small_cap_service: SmallCapResearchService | None = None,
        exit_plan_service: ExitPlanService | None = None,
        journal_service: JournalService | None = None,
        entry_timing_service: Any | None = None,
        world_model_context_provider: Any | None = None,
        market_interpretation_provider: Any | None = None,
        wm_store: Any | None = None,
        capital_flow_engine: CapitalFlowEngine | None = None,
        intraday_data_provider: Any | None = None,
        style_rotation_engine: StyleRotationEngine | None = None,
        rs_engine: RelativeStrengthEngine | None = None,
        experience_replay_service: ExperienceReplayService | None = None,
        factor_registry_store: FactorRegistryStore | None = None,
        regime_router_service: RegimeRouterService | None = None,
    ) -> None:
        self.portfolio_service = portfolio_service
        self.allocation_service = allocation_service
        self.price_service = price_service
        self.broker_agent = broker_agent
        self.gem_service = gem_service
        self.dynamic_core_selector = dynamic_core_selector
        self.discovery_service = discovery_service
        self.small_cap_service = small_cap_service
        self.exit_plan_service = exit_plan_service
        self.journal_service = journal_service
        self.world_model_context_provider = world_model_context_provider
        self._exit_plan_svc = exit_plan_service or NoOpExitPlanService()
        self._journal_svc = journal_service or NoOpJournalService()
        self._entry_timing_svc = entry_timing_service  # None = skip; no no-op needed
        self.market_interpretation_provider = market_interpretation_provider
        self._wm_store = wm_store
        self._capital_flow_engine = capital_flow_engine or CapitalFlowEngine(price_service)
        self._factor_registry_store = factor_registry_store
        self.intraday_data_provider = intraday_data_provider
        self._style_rotation_engine = style_rotation_engine or StyleRotationEngine(price_service)
        self._rs_engine = rs_engine
        self._experience_replay_service = experience_replay_service
        self._regime_router_service = regime_router_service
        self._short_term_trend_cache: dict[str, dict[str, Any]] = {}
        self._price_range_cache: dict[tuple[str, str, str], list[dict[str, Any]]] = {}

    def generate(
        self,
        *,
        budget: float | None = None,
        refresh_prices: bool = True,
        sync_broker: bool = False,
        reconcile_broker: bool = False,
        gem_top_n: int = 3,
        fast_mode: bool = False,
        plan_source: str = "weekly_plan",
        ranking_mode: str = RANKING_MODE_LEGACY,
    ) -> dict[str, Any]:
        self._short_term_trend_cache.clear()
        self._price_range_cache.clear()
        normalized_ranking_mode = normalize_ranking_mode(ranking_mode)
        live_refresh = not fast_mode
        sync_result = None
        reconcile_result = None
        if sync_broker:
            sync_result = self.broker_agent.sync_all()
        if reconcile_broker:
            try:
                reconcile_result = self.broker_agent.reconcile_to_portfolio()
            except Exception as exc:
                reconcile_result = {"status": "error", "reason": str(exc)}

        broker_status = self.broker_agent.get_status()
        broker_balance = self.broker_agent.get_balance()
        broker_cash = _float_or_none((broker_balance or {}).get("cash_available"))
        cash_available = max(0.0, float(budget)) if budget is not None else broker_cash or 0.0

        portfolio = self.portfolio_service.get_portfolio_summary(refresh_prices=refresh_prices)
        is_first_buy = (
            not portfolio.get("positions")
            and float(portfolio.get("total_value") or 0) <= 0
        )
        if is_first_buy:
            dynamic_universe = []
            if live_refresh:
                target_weights, core_report = self._core_satellite_target_weights(
                    dynamic_universe,
                    force_refresh=bool(sync_broker or reconcile_broker),
                    first_buy=True,
                )
            else:
                target_weights, core_report = _fast_static_core_report(dynamic_universe)
        else:
            dynamic_universe = self._dynamic_universe() if live_refresh else []
            if live_refresh:
                target_weights, core_report = self._core_satellite_target_weights(
                    dynamic_universe,
                    force_refresh=bool(sync_broker or reconcile_broker),
                    first_buy=False,
                )
            else:
                target_weights, core_report = _fast_static_core_report(dynamic_universe)
        if is_first_buy:
            core_report = {
                **core_report,
                "method": f"first_buy_{core_report['method']}",
                "warning": (
                    "No current positions detected; using core anchors plus "
                    "a small dynamic satellite sleeve."
                ),
            }
        regime = self._market_regime(live_refresh=live_refresh)
        dynamic_context = self._build_dynamic_llm_context(
            portfolio=portfolio,
            broker_status=broker_status,
            cash_available=cash_available,
            core_report=core_report,
            regime=regime,
            first_buy=is_first_buy,
        )
        core_report["dynamic_main_analysis"] = self._dynamic_group_analysis(
            core_report,
            group_key="dynamic_main",

            context=dynamic_context,
        )
        core_report["dynamic_sleeve_analysis"] = self._dynamic_group_analysis(
            core_report,
            group_key="satellites",

            context=dynamic_context,
        )
        blocked_dynamic_tickers = self._blocked_dynamic_tickers(core_report)
        core_report["ai_blocked_tickers"] = sorted(blocked_dynamic_tickers)

        # Build overextended set from dynamic core scores
        overextended_tickers: set[str] = set()
        for row in core_report.get("scores", []):
            ticker = str(row.get("ticker", "")).upper()
            ret_1m = float(row.get("ret_1m") or 0.0)
            if ticker and ret_1m > 0.25:
                overextended_tickers.add(ticker)

        allocation = self.allocation_service.recommend_allocation(
            portfolio,
            cash_available=cash_available,
            target_weights=target_weights,
            min_underweight_cash_floor_pct=0.0,
            optimize_targets=False,
            blocked_buy_tickers=blocked_dynamic_tickers,
            overextended_tickers=overextended_tickers,
        )
        # Apply entry_timing verdicts to gate the buy plan — single source of truth.
        entry_timing_verdicts: dict[str, Any] = {}
        if live_refresh and self._entry_timing_svc is not None:
            try:
                entry_timing_verdicts = self._entry_timing_svc.evaluate_candidates(
                    allocation,
                    extra_tickers=list(target_weights.keys()),
                )
                # Override entry_status on buy_plan rows and allocation_rows.
                _apply_entry_timing_overrides(allocation, entry_timing_verdicts)
                # Sync LLM verdicts in analysis candidates so the dashboard reflects
                # entry_timing decisions (e.g. wait_earnings → watch).
                _sync_analysis_verdicts(core_report, entry_timing_verdicts)
            except Exception:
                logger.exception("Entry timing evaluation failed; buy plan not gated")

        gems = self._gem_candidates(
            portfolio,
            top_n=gem_top_n,
            dynamic_universe=dynamic_universe,
            core_tickers=set(target_weights) | set(core_report.get("candidate_pool", [])),
            live_refresh=live_refresh,
        )
        # Generate exit plans for buy_now / buy_pullback rows
        exit_plans: dict[str, Any] = {}
        account_value = float(portfolio.get("total_value") or 0) + cash_available
        for row in allocation.get("buy_plan", []):
            ticker = str(row.get("ticker", "")).upper()
            entry_status = row.get("entry_status", "buy_now")
            if entry_status not in ("buy_now", "buy_pullback"):
                continue
            price = row.get("entry_zone") or _get_price_for(ticker, portfolio, allocation)
            if price and float(price) > 0:
                try:
                    plan = self._exit_plan_svc.generate(
                        ticker=ticker,
                        entry_status=entry_status,
                        entry_zone=float(price),
                        risk_profile=get_risk_profile(),
                        account_value=account_value,
                    )
                    if plan:
                        exit_plans[ticker] = plan
                        row["exit_plan_id"] = plan.get("id")
                        row["exit_plan"] = plan
                except Exception:
                    pass

        account_books = self._account_books(
            portfolio=portfolio,
            cash_available=cash_available,
        )
        wm_context = self._world_model_context(
            portfolio=portfolio,
            allocation=allocation,
            gems=gems,
        )
        market_interpretation = (
            self._market_interpretation_context(
                portfolio=portfolio,
                allocation=allocation,
                gems=gems,
            )
            if live_refresh
            else {"_skipped": "fast_mode=true; live layer2 market interpretation skipped"}
        )
        style_rotation = self._style_rotation_context(live_refresh=live_refresh)
        opportunity_tickers = list(dict.fromkeys(
            str(row.get("ticker") or "").upper()
            for row in allocation.get("buy_plan", [])
            if str(row.get("ticker") or "").upper()
            and str(row.get("ticker") or "").upper() not in CORE_ANCHOR_WEIGHTS
        )) + list(dict.fromkeys(
            str(gem.get("ticker") or "").upper()
            for gem in gems
            if str(gem.get("ticker") or "").upper()
        ))
        relative_strength = (
            self._rs_context(list(dict.fromkeys(opportunity_tickers)))
            if live_refresh
            else {"_skipped": "refresh_prices=false; live relative-strength probe skipped"}
        )
        core_book_review = self._core_book_review(
            portfolio=portfolio,
            world_model_context=wm_context,
            live_refresh=live_refresh,
        )
        active_profit_plan = self._active_profit_plan(
            portfolio=portfolio,
            allocation=allocation,
            gems=gems,
            cash_available=cash_available,
            regime=regime,
            exit_plans=exit_plans,
            world_model_context=wm_context,
            market_interpretation=market_interpretation,
            style_rotation=style_rotation,
            relative_strength=relative_strength,
            live_refresh=live_refresh,
            ranking_mode=normalized_ranking_mode,
        )
        self._persist_active_plan_factors(
            as_of=datetime.now(timezone.utc).date().isoformat(),
            opportunities=active_profit_plan.get("opportunities", []),
            market_regime=regime.get("state") if isinstance(regime, dict) else None,
            cash_available=cash_available,
        )
        candidate_funnel = _candidate_funnel(
            core_report=core_report,
            active_profit_plan=active_profit_plan,
            gem_candidates=gems,
            relative_strength=relative_strength,
        )
        actions = self._build_actions(
            broker_status=broker_status,
            portfolio=portfolio,
            allocation=allocation,
            regime=regime,
            gems=gems,
            cash_available=cash_available,
            dynamic_main_analysis=core_report["dynamic_main_analysis"],
            dynamic_sleeve_analysis=core_report["dynamic_sleeve_analysis"],
            active_profit_plan=active_profit_plan,
            wm_store=self._wm_store,
        )
        risk_exposure_map = _risk_exposure_map(
            portfolio=portfolio,
            cash_available=cash_available,
            style_rotation=style_rotation,
        )
        daily_playbook = _daily_action_playbook(
            market_regime=regime,
            core_book_review=core_book_review,
            active_profit_plan=active_profit_plan,
            actions=actions,
            risk_exposure_map=risk_exposure_map,
            style_rotation=style_rotation,
        )
        plan_response = {
            "agent": plan_source,
            "as_of": datetime.now(timezone.utc).date().isoformat(),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "ranking_mode": normalized_ranking_mode,
            "default_action": actions["default_action"],
            "cash_source": "manual_budget" if budget is not None else "broker_cash",
            "cash_available": round(cash_available, 2),
            "broker": {
                **broker_status,
                "balance": broker_balance,
                "sync_result": sync_result,
                "reconcile_result": reconcile_result,
            },
            "portfolio": portfolio,
            "market_regime": regime,
            "account_books": account_books,
            "core_book_review": core_book_review,
            "active_profit_plan": active_profit_plan,
            "candidate_funnel": candidate_funnel,
            "rejected_candidates": [
                row for row in candidate_funnel
                if row.get("selection_status") in {"rejected", "not_selected"}
            ],
            "daily_playbook": daily_playbook,
            "risk_exposure_map": risk_exposure_map,
            "market_interpretation": market_interpretation,
            "style_rotation": style_rotation,
            "relative_strength": relative_strength,
            "regime_router": active_profit_plan.get("regime_router"),
            "dynamic_universe": dynamic_universe,
            "core": core_report,
            "allocation": allocation,
            "gem_candidates": gems,
            "actions": actions,
            "risk_profile": risk_profile_summary(),
            "guardrails": [
                "Read-only broker mode: no orders are placed by this dashboard.",
                (
                    "Tech Alpha Policy: dynamic candidates are limited to technology, "
                    "AI, cloud, cybersecurity, semiconductor, space/defense-tech, "
                    "quantum, and AI-power infrastructure themes."
                ),
                "Split every plan into Core Book and Active Profit Book before judging actions.",
                "Core holdings are long-term anchors but still require 1-2 week trend review.",
                (
                    "Active Profit cash is for high-quality profit opportunities, "
                    "not cosmetic diversification."
                ),
                (
                    "If no strong active setup exists, keep cash rather than "
                    "filling a balanced-looking sleeve."
                ),
                "Avoid adding small caps when the QQQ regime filter is defensive.",
            ],
            "exit_plans": exit_plans,
            "regime_multipliers": regime.get("multipliers", {}),
            "entry_timing_verdicts": entry_timing_verdicts,
            "live_refresh": live_refresh,
            "fast_mode": fast_mode,
        }

        experience_replay_record = None
        if self._experience_replay_service is not None:
            try:
                experience_replay_record = self._experience_replay_service.record_plan_decisions(
                    plan_response,
                    source=plan_source,
                )
            except Exception as exc:
                experience_replay_record = {
                    "status": "error",
                    "error": str(exc),
                }
        plan_response["experience_replay"] = experience_replay_record

        # Idempotent journal write
        try:
            self._journal_svc.upsert_recommendations(plan_response)
            self._journal_svc.enqueue_audit_if_stale()
        except Exception:
            pass  # never let journal errors break the plan

        # Attach journal summary
        try:
            plan_response["journal_summary"] = self._journal_svc.get_latest_summary()
        except Exception:
            plan_response["journal_summary"] = {}

        return plan_response

    def _world_model_context(
        self,
        *,
        portfolio: dict[str, Any],
        allocation: dict[str, Any],
        gems: list[dict[str, Any]],
    ) -> dict[str, Any]:
        provider = self.world_model_context_provider
        if provider is None:
            return {}
        tickers = {
            str(row.get("ticker", "")).upper()
            for row in portfolio.get("positions", [])
            if row.get("ticker")
        }
        tickers.update(
            str(row.get("ticker", "")).upper()
            for row in allocation.get("buy_plan", [])
            if row.get("ticker")
        )
        tickers.update(
            str(row.get("ticker", "")).upper()
            for row in gems
            if row.get("ticker") and str(row.get("ticker")).upper() != "N/A"
        )
        try:
            return provider.bulk_context(sorted(tickers))
        except Exception as exc:
            return {"_error": str(exc)}

    def _market_interpretation_context(
        self,
        *,
        portfolio: dict[str, Any],
        allocation: dict[str, Any],
        gems: list[dict[str, Any]],
    ) -> dict[str, Any]:
        provider = self.market_interpretation_provider
        if provider is None:
            return {}
        tickers = {
            str(row.get("ticker", "")).upper()
            for row in portfolio.get("positions", [])
            if row.get("ticker")
        }
        tickers.update(
            str(row.get("ticker", "")).upper()
            for row in allocation.get("buy_plan", [])
            if row.get("ticker")
        )
        tickers.update(
            str(row.get("ticker", "")).upper()
            for row in gems
            if row.get("ticker") and str(row.get("ticker")).upper() != "N/A"
        )
        try:
            return provider.bulk_interpret(sorted(tickers))
        except Exception as exc:
            return {"_error": str(exc)}

    def _style_rotation_context(self, *, live_refresh: bool = True) -> dict[str, Any]:
        if not live_refresh:
            return {"_skipped": "refresh_prices=false; live style-rotation probe skipped"}
        engine = self._style_rotation_engine
        if engine is None:
            return {}
        try:
            return engine.analyze()
        except Exception as exc:
            return {"_error": str(exc)}

    def _rs_context(self, tickers: list[str]) -> dict[str, Any]:
        if self._rs_engine is None:
            return {}
        try:
            return self._rs_engine.analyze(tickers) or {}
        except Exception as exc:
            return {"_error": str(exc)}

    def _account_books(
        self,
        *,
        portfolio: dict[str, Any],
        cash_available: float,
    ) -> dict[str, Any]:
        core_tickers = set(CORE_ANCHOR_WEIGHTS)
        core_positions: list[dict[str, Any]] = []
        active_positions: list[dict[str, Any]] = []
        for row in portfolio.get("positions", []):
            enriched = {
                "ticker": str(row.get("ticker", "")).upper(),
                "current_value": row.get("current_value"),
                "weight": row.get("weight"),
                "pnl_pct": row.get("pnl_pct"),
                "holding_days": row.get("holding_days"),
            }
            if enriched["ticker"] in core_tickers:
                enriched["portfolio_role"] = "core"
                enriched["objective"] = "long_term_compound"
                core_positions.append(enriched)
            else:
                enriched["portfolio_role"] = "active_profit"
                enriched["objective"] = "near_term_profit"
                active_positions.append(enriched)
        total_value = float(portfolio.get("total_value") or 0.0)
        core_value = sum(float(row.get("current_value") or 0.0) for row in core_positions)
        active_value = sum(float(row.get("current_value") or 0.0) for row in active_positions)
        return {
            "principle": (
                "Capital is not analyzed as one conservative portfolio: core anchors compound, "
                "active capital must justify near-term profit use."
            ),
            "core_book": {
                "objective": "long_term_compound",
                "positions": core_positions,
                "market_value": round(core_value, 2),
                "weight": round(core_value / total_value, 4) if total_value > 0 else 0.0,
            },
            "active_profit_book": {
                "objective": "near_term_profit",
                "positions": active_positions,
                "market_value": round(active_value, 2),
                "cash_available": round(float(cash_available), 2),
                "deploy_rule": (
                    "Deploy only into clear profit setups; cash is valid when "
                    "setup quality is weak."
                ),
            },
        }

    def _core_book_review(
        self,
        *,
        portfolio: dict[str, Any],
        world_model_context: dict[str, Any] | None = None,
        live_refresh: bool = True,
    ) -> list[dict[str, Any]]:
        core_tickers = set(CORE_ANCHOR_WEIGHTS)
        reviews: list[dict[str, Any]] = []
        for row in portfolio.get("positions", []):
            ticker = str(row.get("ticker", "")).upper()
            if ticker not in core_tickers:
                continue
            trend = self._short_term_trend(ticker, live_refresh=live_refresh)
            status = _core_status(row, trend)
            reviews.append({
                "ticker": ticker,
                "portfolio_role": "core",
                "objective": "long_term_compound",
                "decision": status["decision"],
                "decision_basis": status["decision_basis"],
                "invalidators": status["invalidators"],
                "time_horizon": "1-2w trend check inside long-term holding",
                "core_suitability": status["core_suitability"],
                "short_term_trend": trend,
                "current_weight": row.get("weight"),
                "pnl_pct": row.get("pnl_pct"),
                "holding_days": row.get("holding_days"),
                "world_model_context": (world_model_context or {}).get(ticker, {}),
            })
        return reviews

    def _active_profit_plan(
        self,
        *,
        portfolio: dict[str, Any],
        allocation: dict[str, Any],
        gems: list[dict[str, Any]],
        cash_available: float,
        regime: dict[str, Any],
        exit_plans: dict[str, Any],
        world_model_context: dict[str, Any] | None = None,
        market_interpretation: dict[str, Any] | None = None,
        style_rotation: dict[str, Any] | None = None,
        relative_strength: dict[str, Any] | None = None,
        live_refresh: bool = True,
        ranking_mode: str = RANKING_MODE_LEGACY,
    ) -> dict[str, Any]:
        owned = {
            str(row.get("ticker", "")).upper()
            for row in portfolio.get("positions", [])
            if row.get("ticker")
        }
        opportunities: list[dict[str, Any]] = []
        for row in allocation.get("buy_plan", []):
            ticker = str(row.get("ticker", "")).upper()
            if ticker in CORE_ANCHOR_WEIGHTS:
                continue
            opportunities.append(
                self._active_opportunity_from_buy_plan(
                    row,
                    exit_plans,
                    world_model_context=world_model_context,
                    market_interpretation=market_interpretation,
                    live_refresh=live_refresh,
                )
            )
        for gem in gems:
            ticker = str(gem.get("ticker", "")).upper()
            if not ticker or ticker == "N/A" or ticker in owned or ticker in CORE_ANCHOR_WEIGHTS:
                continue
            opportunities.append(
                self._active_opportunity_from_gem(
                    gem,
                    cash_available,
                    regime,
                    world_model_context=world_model_context,
                    market_interpretation=market_interpretation,
                    live_refresh=live_refresh,
                )
            )

        capital_flow = self._capital_flow_context(opportunities) if live_refresh else {}
        opportunities = [
            self._attach_capital_flow(opp, capital_flow)
            for opp in opportunities
        ]
        opportunities = [_apply_capital_flow_gate(opp) for opp in opportunities]
        now = datetime.now(timezone.utc)
        session_ctx = build_session_context(now)
        intraday_flow = self._intraday_flow_context(opportunities, now=now) if live_refresh else {}
        opportunities = [
            self._attach_intraday_flow(opp, intraday_flow)
            for opp in opportunities
        ]
        sector_shock = self._sector_shock_context(opportunities, now=now) if live_refresh else {}
        opportunities = [
            self._attach_sector_shock(opp, sector_shock)
            for opp in opportunities
        ]
        opportunities = [_apply_intraday_confirmation_gate(opp) for opp in opportunities]
        opportunities = [
            _apply_style_rotation_gate(opp, style_rotation or {})
            for opp in opportunities
        ]
        opportunities = [
            _apply_rs_gate(opp, relative_strength or {})
            for opp in opportunities
        ]
        opportunities = [_apply_admission_veto_gate(opp) for opp in opportunities]
        opportunities = [_apply_deployment_throttle(opp) for opp in opportunities]
        opportunities = [apply_session_gate(opp, session_ctx) for opp in opportunities]
        experience_ranking_enabled = (
            bool(self._experience_replay_service)
            and self._experience_replay_service.can_influence_ranking()
        )
        for row in opportunities:
            row["active_ranking_score"] = _active_ranking_score(row)
            self._apply_experience_replay_shadow(
                row,
                regime=regime.get("state"),
                scoring_enabled=experience_ranking_enabled,
            )
        regime_router_shadow = self._apply_regime_router_shadow(
            opportunities,
            regime=regime.get("state"),
        )
        normalized_ranking_mode = normalize_ranking_mode(ranking_mode)
        regime_router_payload = dict(regime_router_shadow or {})
        if normalized_ranking_mode != RANKING_MODE_LEGACY and regime_router_payload:
            regime_router_payload["shadow_only"] = False
            regime_router_payload["voting_active"] = True
            regime_router_payload["participation_mode"] = "hybrid_voting"
            rows = regime_router_payload.get("rows")
            if isinstance(rows, list):
                normalized_rows = []
                for row in rows:
                    if isinstance(row, dict):
                        updated_row = dict(row)
                        updated_row["shadow_only"] = False
                        normalized_rows.append(updated_row)
                    else:
                        normalized_rows.append(row)
                regime_router_payload["rows"] = normalized_rows
            for opportunity in opportunities:
                router_row = opportunity.get("regime_router_shadow")
                if not isinstance(router_row, dict):
                    continue
                updated_router_row = dict(router_row)
                updated_router_row["shadow_only"] = False
                updated_router_row["voting_active"] = True
                updated_router_row["participation_mode"] = "hybrid_voting"
                opportunity["regime_router_shadow"] = updated_router_row
        self._apply_ranking_mode(opportunities, ranking_mode=normalized_ranking_mode)
        ranked = sorted(
            opportunities,
            key=lambda row: _active_profit_sort_key(row, ranking_mode=normalized_ranking_mode),
            reverse=True,
        )
        construction = build_active_portfolio_construction(
            opportunities=ranked,
            cash_available=cash_available,
            ranking_mode=normalized_ranking_mode,
            risk_profile=get_risk_profile(),
            total_equity=portfolio.get("total_value"),
        )
        ranked = [
            _apply_portfolio_construction_target(row)
            for row in construction.get("opportunities", [])
        ]
        usable = [
            row for row in ranked
            if row.get("decision") not in {"avoid", "watch_cash", "observe_only"}
            and row.get("active_capital_status") in {"probe", "scale_candidate"}
            and bool((row.get("portfolio_construction") or {}).get("selected"))
            and float(row.get("construction_target_amount") or 0.0) > 0.0
        ]
        return {
            "objective": "near_term_profit",
            "ranking_mode": normalized_ranking_mode,
            "cash_available": round(float(cash_available), 2),
            "default_action": "select_best_profit_setup" if usable else "hold_cash",
            "cash_is_valid": not usable,
            "selection_policy": _selection_policy_for_ranking_mode(normalized_ranking_mode),
            "ranking_basis": _ranking_basis_for_mode(normalized_ranking_mode),
            "portfolio_construction": {
                key: value
                for key, value in construction.items()
                if key != "opportunities"
            },
            "regime_router": regime_router_payload or regime_router_shadow,
            "opportunities": ranked,
        }

    def _persist_active_plan_factors(
        self,
        *,
        as_of: str,
        opportunities: list[dict[str, Any]],
        market_regime: str | None,
        cash_available: float,
    ) -> None:
        if self._factor_registry_store is None or not opportunities:
            return
        for opportunity in opportunities:
            ticker = str(opportunity.get("ticker") or "").upper()
            if not ticker:
                continue
            raw_factors = opportunity.get("active_factor_values")
            if not isinstance(raw_factors, dict) or not raw_factors:
                continue
            factor_values: dict[str, float] = {}
            for name, value in raw_factors.items():
                if value is None:
                    continue
                try:
                    factor_values[str(name)] = float(value)
                except (TypeError, ValueError):
                    continue
            if not factor_values:
                continue
            try:
                self._factor_registry_store.save(
                    as_of=as_of,
                    ticker=ticker,
                    source="weekly_plan_active",
                    factor_values=factor_values,
                    context={
                        "source": "weekly_plan_active",
                        "market_regime": market_regime,
                        "decision": opportunity.get("decision"),
                        "active_capital_status": opportunity.get("active_capital_status"),
                        "cash_available": float(cash_available),
                    },
                )
            except Exception:
                pass

    def _apply_experience_replay_shadow(
        self,
        opportunity: dict[str, Any],
        regime: str | None = None,
        scoring_enabled: bool = False,
    ) -> None:
        if self._experience_replay_service is None:
            return
        context = self._experience_replay_service.shadow_context_for_opportunity(
            opportunity,
            regime=regime or "",
        )
        probe = self._experience_replay_service.replay_probe(context, min_sample_size=5)
        opportunity["experience_replay_probe"] = probe
        decision = probe.get("decision") or {}
        if isinstance(decision, dict):
            base_score = float(opportunity.get("active_ranking_score") or 0.0)
            delta = float(decision.get("score_delta") or 0.0)
            sample_count = int(decision.get("sample_count") or 0)
            eligible = bool(decision.get("eligible_for_ranking"))
            confidence = float(decision.get("confidence") or 0.0)
            use_replay_layer = bool(scoring_enabled and sample_count >= 5 and eligible and confidence > 0)
            if use_replay_layer:
                projected_score = round(
                    max(
                        0.0,
                        min(100.0, base_score + delta),
                    ),
                    2,
                )
                score_delta = delta
            else:
                projected_score = base_score
                score_delta = 0.0
            opportunity["active_ranking_score_replay_shadow"] = projected_score
            opportunity["active_ranking_score_replay_delta"] = score_delta
            opportunity["active_ranking_score_pre_replay"] = base_score
            opportunity["pattern_expectation"] = {
                "pattern_key": decision.get("pattern_key"),
                "context_key": decision.get("context_key"),
                "sample_count": int(decision.get("sample_count") or 0),
                "avg_alpha": decision.get("avg_alpha"),
                "median_alpha": decision.get("median_alpha"),
                "win_rate": decision.get("win_rate"),
                "confidence": decision.get("confidence"),
                "future_20d_alpha": decision.get("future_20d_alpha"),
                "eligible_for_ranking": bool(decision.get("eligible_for_ranking")),
                "score_delta": delta,
                "shadow_projected_score": projected_score,
                "scoring_enabled": scoring_enabled,
                "experience_scored": use_replay_layer,
            }
            factor_values = opportunity.get("active_factor_values")
            if isinstance(factor_values, dict):
                if scoring_enabled:
                    if use_replay_layer:
                        factor_values["pattern_expectation_score"] = projected_score
                        factor_values["pattern_confidence"] = confidence * 100.0
                    else:
                        factor_values["pattern_expectation_score"] = 50.0
                        factor_values["pattern_confidence"] = 0.0
                else:
                    factor_values["pattern_expectation_score"] = 0.0
                    factor_values["pattern_confidence"] = 0.0

    def _apply_regime_router_shadow(
        self,
        opportunities: list[dict[str, Any]],
        *,
        regime: str | None,
    ) -> dict[str, Any]:
        if self._regime_router_service is None:
            return {
                "shadow_only": True,
                "status": "router_unavailable",
                "rows": [],
            }
        payload = self._regime_router_service.route_plan(
            as_of=datetime.now(timezone.utc).date().isoformat(),
            generated_at=datetime.now(timezone.utc).isoformat(),
            market_regime=regime or "unknown",
            opportunities=opportunities,
            persist=True,
        )
        rows_by_ticker = {
            str(row.get("ticker") or "").upper(): row
            for row in payload.get("rows", [])
            if str(row.get("ticker") or "").upper()
        }
        for opportunity in opportunities:
            ticker = str(opportunity.get("ticker") or "").upper()
            shadow = rows_by_ticker.get(ticker)
            if not shadow:
                continue
            opportunity["regime_router_shadow"] = shadow
            factor_values = opportunity.get("active_factor_values")
            if isinstance(factor_values, dict):
                factor_values["regime_fit_score"] = float(shadow.get("router_score") or 0.0)
        return payload

    def _apply_ranking_mode(
        self,
        opportunities: list[dict[str, Any]],
        *,
        ranking_mode: str,
    ) -> None:
        normalized_mode = normalize_ranking_mode(ranking_mode)
        for opportunity in opportunities:
            ranking = _ranking_payload_for_mode(opportunity, ranking_mode=normalized_mode)
            opportunity["ranking_mode"] = normalized_mode
            opportunity["final_ranking_score"] = ranking["final_score"]
            opportunity["ranking_owner"] = ranking["owner"]
            opportunity["ranking_components"] = ranking["components"]
            opportunity["ranking_notes"] = ranking["notes"]
            opportunity["ranking_score"] = ranking["final_score"]

    def _capital_flow_context(
        self,
        opportunities: list[dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        engine = self._capital_flow_engine
        if engine is None:
            return {}
        tickers = [
            str(row.get("ticker") or "").upper()
            for row in opportunities
            if row.get("ticker")
        ]
        try:
            return engine.analyze_many(tickers)
        except Exception:
            return {}

    def _intraday_flow_context(
        self,
        opportunities: list[dict[str, Any]],
        *,
        now: datetime,
    ) -> dict[str, dict[str, Any]]:
        provider = self.intraday_data_provider
        if provider is None:
            return {}
        result: dict[str, dict[str, Any]] = {}
        for row in opportunities:
            ticker = str(row.get("ticker") or "").upper()
            if not ticker:
                continue
            try:
                result[ticker] = build_intraday_flow_context(ticker, provider, now=now)
            except Exception:
                result[ticker] = {
                    "verdict": "intraday_unavailable",
                    "missing": ["intraday_flow_error"],
                    "reasoning": ["intraday flow unavailable"],
                }
        return result

    def _sector_shock_context(
        self,
        opportunities: list[dict[str, Any]],
        *,
        now: datetime,
    ) -> dict[str, dict[str, Any]]:
        provider = self.intraday_data_provider
        if provider is None:
            return {}
        by_leader: dict[str, dict[str, Any]] = {}
        for leader in _source_event_leaders_for_opportunities(opportunities):
            try:
                ctx = build_intraday_flow_context(leader, provider, now=now)
            except Exception:
                continue
            ret = _float_or_default(ctx.get("intraday_return"), 0.0)
            gap = _float_or_default(ctx.get("gap_pct"), 0.0)
            if ret <= -0.10 or gap <= -0.10:
                by_leader[leader] = {
                    "source_ticker": leader,
                    "active": True,
                    "intraday_return": ctx.get("intraday_return"),
                    "gap_pct": ctx.get("gap_pct"),
                    "reason": (
                        f"{leader} sector shock: intraday {ret:+.1%}, gap {gap:+.1%}; "
                        "raise active-profit deployment threshold."
                    ),
                }
        return by_leader

    @staticmethod
    def _attach_capital_flow(
        opportunity: dict[str, Any],
        capital_flow: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        ticker = str(opportunity.get("ticker") or "").upper()
        flow = dict(capital_flow.get(ticker) or {})
        if not flow:
            return {
                **opportunity,
                "capital_flow": {
                    "score": 50.0,
                    "verdict": "unknown",
                    "missing": ["capital_flow"],
                    "reasoning": ["capital flow unavailable"],
                },
            }
        flow = apply_event_reaction(
            flow,
            market_interpretation=opportunity.get("market_interpretation") or {},
            events=(
                (opportunity.get("world_model_context") or {}).get("recent_events")
                or []
            ),
        )
        updated = {**opportunity, "capital_flow": flow}
        if flow.get("verdict") in {"distribution", "outflow"}:
            updated["decision"] = "watch_cash"
            updated["active_capital_status"] = "validate_first"
            updated["amount"] = min(
                float(updated.get("amount") or 0.0),
                float(updated.get("probe_amount") or 0.0),
            )
            reason = str(updated.get("must_not_deploy_reason") or "")
            flow_reason = (
                "Capital flow does not confirm the setup; market money is not voting yes."
            )
            updated["must_not_deploy_reason"] = (
                f"{reason} {flow_reason}".strip() if reason else flow_reason
            )
        return updated

    @staticmethod
    def _attach_intraday_flow(
        opportunity: dict[str, Any],
        intraday_flow: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        ticker = str(opportunity.get("ticker") or "").upper()
        flow = intraday_flow.get(ticker)
        if not flow:
            return opportunity
        return {**opportunity, "intraday_flow": flow}

    @staticmethod
    def _attach_sector_shock(
        opportunity: dict[str, Any],
        sector_shocks: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        ticker = str(opportunity.get("ticker") or "").upper()
        shocks = [
            shock
            for leader, shock in sector_shocks.items()
            if ticker in SOURCE_EVENT_READ_THROUGH.get(leader, [])
        ]
        if not shocks:
            return opportunity
        strongest = min(
            shocks,
            key=lambda row: float(row.get("intraday_return") or row.get("gap_pct") or 0.0),
        )
        return {**opportunity, "sector_shock": strongest}

    def _active_opportunity_from_buy_plan(
        self,
        row: dict[str, Any],
        exit_plans: dict[str, Any],
        world_model_context: dict[str, Any] | None = None,
        market_interpretation: dict[str, Any] | None = None,
        live_refresh: bool = True,
    ) -> dict[str, Any]:
        ticker = str(row.get("ticker", "")).upper()
        entry_status = str(row.get("entry_status") or "buy_now")
        timing_action = str(row.get("entry_timing_action") or "")
        trend = self._short_term_trend(ticker, live_refresh=live_refresh)
        # Compute catalyst_score from market interpretation
        interpretation = (market_interpretation or {}).get(ticker, {})
        catalyst_score = _catalyst_score_from_interpretation(interpretation)
        # Compute setup_score from entry timing action on the row
        setup_score = _setup_score_from_entry_timing({"action": row.get("entry_timing_action") or ""})
        score = _profit_quality_score(
            setup_score=setup_score,
            trend=trend,
            entry_status=entry_status,
            catalyst_score=catalyst_score,
        )
        plan = exit_plans.get(ticker, {})
        memory = (world_model_context or {}).get(ticker, {})
        evidence = _active_evidence_profile(
            ticker=ticker,
            catalyst_score=catalyst_score,
            why_this_week="Allocation room exists and entry timing did not fully reject the setup.",
            memory=memory,
            trend=trend,
            source="buy_plan",
            market_interpretation=interpretation,
        )
        sizing = _active_sizing(
            amount=row.get("amount"),
            evidence=evidence,
            cash_available=None,
        )
        if entry_status not in {"buy_now", "buy_pullback"}:
            decision = "wait"
        elif evidence.get("evidence_level") == "thin":
            decision = "validate_first"
        elif evidence.get("active_capital_status") == "observe":
            decision = "observe_only"
        else:
            decision = "consider_buy"
        if timing_action in {"wait_pullback", "watch", "avoid_more", "wait_earnings"}:
            decision = "wait"
        opportunity = {
            "ticker": ticker,
            "portfolio_role": "active_profit",
            "objective": "near_term_profit",
            "decision": decision,
            "active_capital_status": sizing["active_capital_status"],
            "profit_quality_score": score,
            "evidence_profile": evidence,
            "upside_quality": _upside_quality_score(
                return_21d=float(trend.get("ret_10d") or 0.0),
                entry_state=entry_status,
                rotation_score=float(
                    (market_interpretation or {}).get("rotation_score")
                    or (market_interpretation or {}).get("rotation_alignment_score")
                    or 50.0
                ),
            ),
            "catalyst_quality": catalyst_score,
            "money_type": "trend_continuation",
            "why_this_week": (
                "Allocation room exists and entry timing did not fully reject the setup."
            ),
            "decision_basis": (
                f"Active setup from buy plan; entry_status={entry_status}, "
                f"entry_timing_action={timing_action or 'none'}, trend={trend['state']}."
            ),
            "invalidators": [
                "Breaks the recent 1-2 week trend structure.",
                "Entry timing changes to avoid/watch-only.",
                "Expected catalyst or momentum does not appear this week.",
            ],
            "exit_plan": plan or None,
            "exit_condition": _exit_condition_from_plan(plan),
            "time_horizon": "1-2w",
            "amount": sizing["display_amount"],
            "probe_amount": sizing["probe_amount"],
            "max_active_amount": sizing["max_active_amount"],
            "must_not_deploy_reason": sizing["must_not_deploy_reason"],
            "estimated_shares": row.get("estimated_shares"),
            "short_term_trend": trend,
            "world_model_context": memory,
            "market_interpretation": interpretation,
        }
        opportunity["active_ranking_score"], opportunity["active_ranking_score_contribution"], opportunity[
            "active_factor_values"
        ] = score_active_opportunity(opportunity)
        return opportunity

    def _active_opportunity_from_gem(
        self,
        gem: dict[str, Any],
        cash_available: float,
        regime: dict[str, Any],
        world_model_context: dict[str, Any] | None = None,
        market_interpretation: dict[str, Any] | None = None,
        live_refresh: bool = True,
    ) -> dict[str, Any]:
        ticker = str(gem.get("ticker", "")).upper()
        raw_score = float(gem.get("score") or 0)
        trend = self._short_term_trend(ticker, live_refresh=live_refresh)
        catalyst_score = _infer_catalyst_score(gem)
        score = _profit_quality_score(
            setup_score=raw_score,
            trend=trend,
            entry_status="watch_candidate",
            catalyst_score=catalyst_score,
        )
        if regime.get("state") in {"defensive", "cautious"}:
            score = max(0.0, score - 15.0)
        amount = round(min(max(cash_available * 0.20, 0.0), 2_500.0), 2)
        memory = (world_model_context or {}).get(ticker, {})
        interpretation = (market_interpretation or {}).get(ticker, {})
        why_this_week = (
            gem.get("reason")
            or gem.get("thesis")
            or "Momentum candidate requires entry validation this week."
        )
        evidence = _active_evidence_profile(
            ticker=ticker,
            catalyst_score=catalyst_score,
            why_this_week=why_this_week,
            memory=memory,
            trend=trend,
            source=str(gem.get("source", "gem_scan")),
            market_interpretation=interpretation,
        )
        sizing = _active_sizing(
            amount=amount,
            evidence=evidence,
            cash_available=cash_available,
        )
        decision = _active_decision_from_evidence(score, evidence)
        opportunity = {
            "ticker": ticker,
            "portfolio_role": "active_profit",
            "objective": "near_term_profit",
            "decision": decision,
            "active_capital_status": sizing["active_capital_status"],
            "profit_quality_score": round(score, 1),
            "evidence_profile": evidence,
            "upside_quality": _upside_quality_score(
                return_21d=float(trend.get("ret_10d") or 0.0),
                entry_state="CONSTRUCTIVE",
                rotation_score=float(trend.get("rotation_score") or 50.0),
            ),
            "catalyst_quality": catalyst_score,
            "money_type": _infer_money_type(gem),
            "why_this_week": why_this_week,
            "decision_basis": (
                f"Active candidate ranked by profit quality, not stability; "
                f"raw_score={raw_score:.1f}, catalyst_quality={catalyst_score:.1f}, "
                f"trend={trend['state']}, evidence={evidence['evidence_level']}."
            ),
            "invalidators": [
                "No confirming volume or news follow-through this week.",
                "Price loses short-term trend support.",
                "Risk/reward falls below active-capital threshold.",
            ],
            "exit_condition": (
                "Exit or skip if breakout fails and price closes below the recent support band."
            ),
            "time_horizon": "1-2w",
            "amount": sizing["display_amount"],
            "probe_amount": sizing["probe_amount"],
            "max_active_amount": sizing["max_active_amount"],
            "must_not_deploy_reason": sizing["must_not_deploy_reason"],
            "short_term_trend": trend,
            "source": gem.get("source", "gem_scan"),
            "world_model_context": memory,
            "market_interpretation": interpretation,
        }
        opportunity["active_ranking_score"], opportunity["active_ranking_score_contribution"], opportunity[
            "active_factor_values"
        ] = score_active_opportunity(opportunity)
        return opportunity

    def _short_term_trend(self, ticker: str, *, live_refresh: bool = True) -> dict[str, Any]:
        symbol = str(ticker or "").upper().strip()
        if not symbol:
            return {"state": "unknown", "reason": "Missing ticker."}
        if not live_refresh:
            return {
                "state": "unknown",
                "reason": "Short-term live trend probe skipped because refresh_prices=false.",
            }
        cached = self._short_term_trend_cache.get(symbol)
        if cached is not None:
            return cached
        try:
            rows = self.price_service.get_price_range(
                symbol,
                _date_days_ago(25),
                datetime.now(timezone.utc).date().isoformat(),
            )
        except Exception as exc:
            result = {"state": "unknown", "reason": f"Trend unavailable: {exc}"}
            self._short_term_trend_cache[symbol] = result
            return result
        closes = [float(row.get("close") or 0.0) for row in rows if row.get("close")]
        if len(closes) < 10:
            result = {"state": "unknown", "reason": "Not enough 1-2 week price history."}
            self._short_term_trend_cache[symbol] = result
            return result
        last = closes[-1]
        sma5 = sum(closes[-5:]) / 5
        sma10 = sum(closes[-10:]) / 10
        ret_10d = (last / closes[-10]) - 1.0 if closes[-10] else 0.0
        if last > sma5 > sma10 and ret_10d > 0.02:
            state = "tailwind"
        elif last < sma5 < sma10 or ret_10d < -0.04:
            state = "headwind"
        else:
            state = "mixed"
        result = {
            "state": state,
            "ret_10d": round(ret_10d, 4),
            "last_close": round(last, 2),
            "sma5": round(sma5, 2),
            "sma10": round(sma10, 2),
        }
        self._short_term_trend_cache[symbol] = result
        return result

    def _dynamic_universe(self) -> list[str]:
        if self.discovery_service is None:
            return []
        try:
            return _filter_tech_alpha_universe(
                self.discovery_service.build_universe(max_tickers=80),
                limit=80,
            )
        except Exception:
            return []

    def _core_satellite_target_weights(
        self,
        dynamic_universe: list[str],
        *,
        force_refresh: bool,
        first_buy: bool,
    ) -> tuple[dict[str, float], dict[str, Any]]:
        selector = self._satellite_selector_for_universe(dynamic_universe)
        if selector is None:
            return DEFAULT_TARGET_WEIGHTS, {
                "method": "static_default",
                "selected": list(DEFAULT_TARGET_WEIGHTS),
                "scores": [],
                "candidate_pool": [],
            }

        try:
            raw_selected = selector.get_core(force_refresh=force_refresh)
            scores = selector.get_last_report() or {}
            scored_rows = scores.get("scores_json", [])
            main_selected = self._select_dynamic_main(scored_rows)
            satellite_selected = [
                ticker for ticker in raw_selected
                if ticker not in set(CORE_ANCHOR_WEIGHTS) | set(main_selected)
            ][:DYNAMIC_SLEEVE_SLOTS]
            if not main_selected or not satellite_selected:
                raise ValueError("empty dynamic core selection")
            main_weight = DYNAMIC_MAIN_WEIGHT / len(main_selected)
            satellite_weight = DYNAMIC_SLEEVE_WEIGHT / len(satellite_selected)
            targets = dict(CORE_ANCHOR_WEIGHTS)
            targets.update({ticker: main_weight for ticker in main_selected})
            targets.update({ticker: satellite_weight for ticker in satellite_selected})
            return targets, {
                "method": "core_plus_dynamic_main_and_sleeve",
                "anchors": list(CORE_ANCHOR_WEIGHTS),
                "dynamic_main": main_selected,
                "satellites": satellite_selected,
                "selected": list(CORE_ANCHOR_WEIGHTS) + main_selected + satellite_selected,
                "target_weights": targets,
                "scores": scored_rows,
                "as_of_month": scores.get("month"),
                "candidate_pool": list(selector.pool),
                "dynamic_main_weight": DYNAMIC_MAIN_WEIGHT,
                "dynamic_main_slots": DYNAMIC_MAIN_SLOTS,
                "dynamic_sleeve_weight": DYNAMIC_SLEEVE_WEIGHT,
                "dynamic_sleeve_slots": DYNAMIC_SLEEVE_SLOTS,
                "refresh": "each_plan" if force_refresh else "cached",
                "first_buy": first_buy,
            }
        except Exception as exc:
            return DEFAULT_TARGET_WEIGHTS, {
                "method": "static_fallback",
                "selected": list(DEFAULT_TARGET_WEIGHTS),
                "scores": [],
                "candidate_pool": dynamic_universe,
                "warning": f"Dynamic core selection failed: {exc}",
            }

    def _satellite_selector_for_universe(
        self,
        dynamic_universe: list[str],
    ) -> DynamicCoreSelector | None:
        if dynamic_universe and self.dynamic_core_selector is not None:
            pool = self._satellite_candidate_pool(dynamic_universe)
            if pool:
                store = getattr(self.dynamic_core_selector, "store", None)
                return DynamicCoreSelector(
                    store=store,
                    pool=tuple(pool),
                    core_slots=DYNAMIC_MAIN_SLOTS + DYNAMIC_SLEEVE_SLOTS,
                )
        if self.dynamic_core_selector is None:
            return None
        store = getattr(self.dynamic_core_selector, "store", None)
        pool = [
            ticker for ticker in self.dynamic_core_selector.pool
            if ticker not in CORE_ANCHOR_WEIGHTS
        ]
        return DynamicCoreSelector(
            store=store,
            pool=tuple(pool),
            core_slots=DYNAMIC_MAIN_SLOTS + DYNAMIC_SLEEVE_SLOTS,
        )

    @staticmethod
    def _select_dynamic_main(scores: list[dict[str, Any]]) -> list[str]:
        ranked = [
            str(row.get("ticker", "")).upper()
            for row in scores
            if str(row.get("ticker", "")).upper() in set(LARGE_CAP_POOL)
            and str(row.get("ticker", "")).upper() not in CORE_ANCHOR_WEIGHTS
        ]
        return _dedupe(ranked, limit=DYNAMIC_MAIN_SLOTS)

    def _satellite_candidate_pool(self, dynamic_universe: list[str]) -> list[str]:
        theme_large_caps = {
            ticker
            for tickers in THEME_TICKER_MAP.values()
            for ticker in tickers
            if ticker not in set(GEM_WATCHLIST) | set(CORE_ANCHOR_WEIGHTS) | {"SOXX", "ARKK"}
        }
        pool = []
        for ticker in dynamic_universe:
            symbol = ticker.upper()
            if symbol in set(CORE_ANCHOR_WEIGHTS) | {"SOXX", "ARKK", "SPY"}:
                continue
            if symbol in set(GEM_WATCHLIST):
                continue
            if not _is_tech_alpha_ticker(symbol):
                continue
            if _looks_like_ticker(symbol):
                pool.append(symbol)
        pool.extend(theme_large_caps)
        pool.extend(
            ticker for ticker in DEFAULT_TARGET_WEIGHTS
            if ticker not in CORE_ANCHOR_WEIGHTS
        )
        return self._liquid_core_candidates(_dedupe(pool, limit=48), limit=24)

    def _cached_price_range(self, ticker: str, start: str, end: str) -> list[dict[str, Any]]:
        symbol = str(ticker or "").upper().strip()
        key = (symbol, start, end)
        cached = self._price_range_cache.get(key)
        if cached is not None:
            return cached
        rows = self.price_service.get_price_range(symbol, start, end)
        self._price_range_cache[key] = rows
        return rows

    def _liquid_core_candidates(self, candidates: list[str], *, limit: int) -> list[str]:
        liquid: list[str] = []
        emotion_liquid: list[str] = []
        fallback: list[str] = []
        emotion_set = set(EMOTION_DYNAMIC_UNIVERSE)
        default_set = set(DEFAULT_TARGET_WEIGHTS)
        start = _date_days_ago(110)
        end = _date_days_ago(0)
        priority = {t for t in candidates if t in default_set or t in emotion_set}
        ordered = [t for t in candidates if t in priority] + [
            t for t in candidates if t not in priority
        ]
        volume_passes: list[tuple[str, float, bool]] = []

        for ticker in ordered:
            if (
                len(liquid) + len(emotion_liquid) >= limit
                and ticker not in default_set
                and ticker not in emotion_set
            ):
                continue
            try:
                rows = self._cached_price_range(ticker, start, end)
            except Exception:
                continue
            if len(rows) < 40:
                continue
            closes = [float(row.get("close") or 0) for row in rows[-20:]]
            volumes = [float(row.get("volume") or 0) for row in rows[-20:]]
            if not closes or not volumes:
                continue
            avg_price = sum(closes) / len(closes)
            avg_dollar_volume = (
                sum(p * v for p, v in zip(closes, volumes, strict=False)) / len(closes)
            )
            if avg_price < 5:
                continue
            volume_passes.append((ticker, avg_dollar_volume, ticker in emotion_set))

        market_caps = self._market_caps_batch([ticker for ticker, _, _ in volume_passes])
        for ticker, avg_dollar_volume, in_emotion in volume_passes:
            market_cap = market_caps.get(str(ticker).upper(), 0.0)
            if avg_dollar_volume >= 1_000_000_000 and market_cap >= 50_000_000_000:
                liquid.append(ticker)
            elif (
                in_emotion
                and avg_dollar_volume >= 75_000_000
                and market_cap >= 750_000_000
            ):
                emotion_liquid.append(ticker)
            elif ticker in default_set:
                fallback.append(ticker)

        return _dedupe(
            liquid + emotion_liquid + fallback + list(DEFAULT_TARGET_WEIGHTS),
            limit=limit,
        )

    @staticmethod
    def _market_caps_batch(tickers: list[str]) -> dict[str, float]:
        symbols = list(dict.fromkeys(str(ticker).upper() for ticker in tickers if ticker))
        if not symbols:
            return {}
        if len(symbols) == 1:
            symbol = symbols[0]
            return {symbol: WeeklyPlanService._market_cap(symbol)}
        try:
            import yfinance as yf  # type: ignore[import-untyped]

            bundle = yf.Tickers(" ".join(symbols))
            caps: dict[str, float] = {}
            for symbol in symbols:
                try:
                    fast_info = bundle.tickers[symbol].fast_info
                    value = getattr(fast_info, "market_cap", None)
                    if value is None and isinstance(fast_info, dict):
                        value = fast_info.get("market_cap")
                    caps[symbol] = float(value or 0)
                except Exception:
                    caps[symbol] = WeeklyPlanService._market_cap(symbol)
            # yfinance can intermittently return zeros under partial failures.
            # Fall back per-ticker to the local fast_info path to keep candidate
            # screening deterministic during market-data outages.
            for symbol in symbols:
                if float(caps.get(symbol, 0.0)) <= 0.0:
                    caps[symbol] = WeeklyPlanService._market_cap(symbol)
            return caps
        except Exception:
            return {
                symbol: WeeklyPlanService._market_cap(symbol)
                for symbol in symbols
            }

    @staticmethod
    def _market_cap(ticker: str) -> float:
        try:
            import yfinance as yf  # type: ignore[import-untyped]

            fast_info = yf.Ticker(ticker).fast_info
            value = getattr(fast_info, "market_cap", None)
            if value is None and isinstance(fast_info, dict):
                value = fast_info.get("market_cap")
            return float(value or 0)
        except Exception:
            return 0.0

    def _market_regime(self, *, live_refresh: bool = True) -> dict[str, Any]:
        if not live_refresh:
            return {
                "state": "unknown",
                "alpha_lab_multiplier": 0.5,
                "multipliers": {
                    "core_multiplier": 1.0,
                    "dynamic_multiplier": 0.5,
                    "alpha_lab_multiplier": 0.0,
                },
                "core_deploy_style": "staged",
                "reason": "Live regime probe skipped because refresh_prices=false.",
            }
        try:
            rows = self.price_service.get_price_range(
                "QQQ",
                _date_days_ago(320),
                datetime.now(timezone.utc).date().isoformat(),
            )
            result = classify_market_regime(rows)
            # Keep backward-compatible alpha_lab_multiplier key
            result.setdefault(
                "alpha_lab_multiplier",
                result.get("multipliers", {}).get("alpha_lab_multiplier", 0.5),
            )
            return result
        except Exception as exc:
            return {
                "state": "unknown",
                "alpha_lab_multiplier": 0.5,
                "multipliers": {
                    "core_multiplier": 1.0,
                    "dynamic_multiplier": 0.5,
                    "alpha_lab_multiplier": 0.0,
                },
                "core_deploy_style": "staged",
                "reason": f"Regime filter unavailable: {exc}",
            }

    def _gem_candidates(
        self,
        portfolio: dict[str, Any],
        *,
        top_n: int,
        dynamic_universe: list[str],
        core_tickers: set[str],
        live_refresh: bool = True,
    ) -> list[dict[str, Any]]:
        if not live_refresh:
            return []
        owned = {
            str(row.get("ticker", "")).upper()
            for row in portfolio.get("positions", [])
            if row.get("ticker")
        }
        universe = self._gem_candidate_pool(
            dynamic_universe,
            owned=owned,
            core_tickers=core_tickers,
        )

        # Large-cap gems (existing pipeline)
        large_cap_gems: list[dict[str, Any]] = []
        try:
            result = self.gem_service.get_current_candidates(
                universe=universe,
                top_n=top_n,
                lookback_days=126,
                excluded_tickers=owned,
            )
            large_cap_gems = result.get("candidates", [])
        except Exception as exc:
            large_cap_gems = [{"ticker": "N/A", "score": 0, "reason": f"Gem scan failed: {exc}"}]

        # Small-cap gems (new pipeline)
        small_cap_gems: list[dict[str, Any]] = []
        if self.small_cap_service is not None:
            try:
                sc_candidates = self.small_cap_service.get_candidates(top_n=5)
                for c in sc_candidates:
                    small_cap_gems.append({
                        "ticker": c.ticker,
                        "score": c.momentum_score,
                        "reason": c.quick_take,
                        "market_cap_b": round(c.market_cap / 1_000_000_000, 2),
                        "thesis": c.thesis,
                        "source": "small_cap",
                    })
            except Exception:
                pass

        # Merge, re-rank by score descending, deduplicate
        seen: set[str] = set()
        merged: list[dict[str, Any]] = []
        for gem in sorted(
            large_cap_gems + small_cap_gems,
            key=lambda g: g.get("score", 0),
            reverse=True,
        ):
            ticker = gem.get("ticker", "")
            if ticker and ticker != "N/A" and ticker not in seen and ticker not in owned:
                seen.add(ticker)
                merged.append(gem)

        if not merged:
            return large_cap_gems or [{"ticker": "N/A", "score": 0, "reason": "Gem scan failed"}]

        return merged

    def _gem_candidate_pool(
        self,
        dynamic_universe: list[str],
        *,
        owned: set[str],
        core_tickers: set[str],
    ) -> list[str]:
        if not dynamic_universe:
            return _filter_tech_alpha_universe(list(GEM_WATCHLIST), limit=50)
        excluded = owned | core_tickers | {"QQQ", "SOXX", "ARKK", "SPY"}
        dynamic_candidates = [
            ticker.upper()
            for ticker in dynamic_universe
            if ticker.upper() not in excluded
            and _is_tech_alpha_ticker(ticker.upper())
        ]
        return _filter_tech_alpha_universe(dynamic_candidates + list(GEM_WATCHLIST), limit=50)

    def _dynamic_group_analysis(
        self,
        core_report: dict[str, Any],
        *,
        group_key: str,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        tickers = [str(t).upper() for t in core_report.get(group_key, [])]
        if not tickers:
            return {
                "provider": "none",
                "raw_used": False,
                "summary": f"No {group_key.replace('_', ' ')} candidates selected.",
                "candidates": [],
            }
        scores_by_ticker = {
            str(row.get("ticker", "")).upper(): row
            for row in core_report.get("scores", [])
            if row.get("ticker")
        }

        from mypeice.agents.investment.research import ResearchService
        from mypeice.agents.investment.thinking import synthesize_dynamic_sleeve

        research = ResearchService()
        candidates: list[dict[str, Any]] = []
        for ticker in tickers:
            score = dict(scores_by_ticker.get(ticker, {"ticker": ticker}))
            try:
                news = research.search_stock_news(ticker, days=3, max_items=5)
            except Exception as exc:
                news = []
                score["news_fetch_warning"] = str(exc)
            score["recent_news"] = [
                {
                    "title": item.get("title"),
                    "source": item.get("source"),
                    "published_at": item.get("published_at"),
                    "sentiment": item.get("sentiment"),
                }
                for item in news[:5]
            ]
            score["recent_news_count"] = len(news)
            score["target_weight"] = core_report.get("target_weights", {}).get(ticker)
            candidates.append(score)

        result = synthesize_dynamic_sleeve(candidates)
        result["inputs"] = candidates
        result["group"] = group_key
        if context:
            result["context_snapshot"] = context
        return result

    @staticmethod
    def _build_dynamic_llm_context(
        *,
        portfolio: dict[str, Any],
        broker_status: dict[str, Any],
        cash_available: float,
        core_report: dict[str, Any],
        regime: dict[str, Any],
        first_buy: bool,
    ) -> dict[str, Any]:
        positions = portfolio.get("positions", []) or []
        top_positions = sorted(
            (
                {
                    "ticker": str(row.get("ticker", "")).upper(),
                    "weight": round(float(row.get("weight") or 0), 4),
                    "pnl_pct": round(float(row.get("pnl_pct") or 0), 3),
                }
                for row in positions
                if row.get("ticker")
            ),
            key=lambda row: row["weight"],
            reverse=True,
        )[:6]
        shared_context = build_shared_market_context(
            portfolio={**portfolio, "cash_available": cash_available},
            macro=regime,
            dynamic={
                "core_method": core_report.get("method"),
                "core_anchors": core_report.get("anchors", list(CORE_ANCHOR_WEIGHTS)),
                "dynamic_main_slots": core_report.get("dynamic_main_slots", DYNAMIC_MAIN_SLOTS),
                "dynamic_sleeve_slots": core_report.get(
                    "dynamic_sleeve_slots",
                    DYNAMIC_SLEEVE_SLOTS,
                ),
            },
        )
        return {
            "as_of": datetime.now(timezone.utc).isoformat(),
            "first_buy": first_buy,
            "cash_available": round(float(cash_available), 2),
            "shared_context": shared_context.to_dict(),
            "portfolio_value": round(float(portfolio.get("total_value") or 0), 2),
            "portfolio_pnl_pct": round(float(portfolio.get("total_pnl_pct") or 0), 3),
            "top_positions": top_positions,
            "market_regime": regime,
            "risk_profile": risk_profile_summary(),
            "core_method": core_report.get("method"),
            "core_anchors": core_report.get("anchors", list(CORE_ANCHOR_WEIGHTS)),
            "dynamic_main_slots": core_report.get("dynamic_main_slots", DYNAMIC_MAIN_SLOTS),
            "dynamic_sleeve_slots": core_report.get("dynamic_sleeve_slots", DYNAMIC_SLEEVE_SLOTS),
            "sleeve_weights": {
                "dynamic_main_weight": core_report.get("dynamic_main_weight", DYNAMIC_MAIN_WEIGHT),
                "dynamic_sleeve_weight": core_report.get(
                    "dynamic_sleeve_weight",
                    DYNAMIC_SLEEVE_WEIGHT,
                ),
            },
            "broker_connected": bool(broker_status.get("connected")),
            "broker_read_only": bool(broker_status.get("read_only", True)),
        }

    @staticmethod
    def _blocked_dynamic_tickers(core_report: dict[str, Any]) -> set[str]:
        dynamic_tickers = {
            str(ticker).upper()
            for ticker in (
                list(core_report.get("dynamic_main", []))
                + list(core_report.get("satellites", []))
            )
            if ticker
        }
        if not dynamic_tickers:
            return set()

        allowed: set[str] = set()
        for key in ("dynamic_main_analysis", "dynamic_sleeve_analysis"):
            analysis = core_report.get(key, {})
            if analysis.get("buying_allowed") is not True:
                continue
            for row in analysis.get("candidates", []):
                ticker = str(row.get("ticker", "")).upper()
                verdict = str(row.get("verdict", "")).lower()
                if ticker and verdict == "buy":
                    allowed.add(ticker)
        return dynamic_tickers - allowed

    @staticmethod
    def _build_actions(
        *,
        broker_status: dict[str, Any],
        portfolio: dict[str, Any],
        allocation: dict[str, Any],
        regime: dict[str, Any],
        gems: list[dict[str, Any]],
        cash_available: float,
        dynamic_main_analysis: dict[str, Any],
        dynamic_sleeve_analysis: dict[str, Any],
        active_profit_plan: dict[str, Any] | None = None,
        wm_store: Any | None = None,
    ) -> dict[str, Any]:
        today = datetime.now(timezone.utc).date().isoformat()
        buy_plan = allocation.get("buy_plan", [])
        opportunities = list((active_profit_plan or {}).get("opportunities", []))
        plan_decisions: dict[str, str] = {
            str(opp.get("ticker", "")).upper(): str(opp.get("decision") or "")
            for opp in opportunities
        }
        opp_by_ticker: dict[str, dict[str, Any]] = {
            str(opp.get("ticker", "")).upper(): opp
            for opp in opportunities
        }
        profit_plan_default = str((active_profit_plan or {}).get("default_action") or "")
        risk_flags = allocation.get("risk_flags", [])
        core_deployed = sum(float(row.get("amount") or 0) for row in buy_plan)
        cash_after_core = max(0.0, cash_available - core_deployed)
        alpha_cash = min(cash_after_core * 0.15, 1_500.0)
        alpha_cash *= float(regime.get("alpha_lab_multiplier", 0.5))
        alpha_cash = round(max(0.0, alpha_cash), 2)
        # hold_cash overrides all deployment — zero out alpha-lab budget
        if profit_plan_default == "hold_cash":
            alpha_cash = 0.0

        _empty_pkg = _build_evidence_package("", None, today)
        action_items: list[dict[str, Any]] = []
        if (
            broker_status.get("positions_count", 0) <= 0
            and cash_available <= 0
            and not broker_status.get("last_synced_at")
        ):
            action = {
                "priority": "high",
                "action": "Sync Schwab before using this plan.",
                "reason": "No synced broker positions are available yet.",
            }
            action.update(_empty_pkg)
            action_items.append(action)
        if cash_available <= 0:
            action = {
                "priority": "medium",
                "action": "Hold this week.",
                "reason": "No broker cash or manual budget was provided.",
            }
            action.update(_empty_pkg)
            action_items.append(action)
        for row in buy_plan:
            ticker_upper = str(row.get("ticker", "")).upper()
            plan_decision = plan_decisions.get(ticker_upper, "")
            opp = opp_by_ticker.get(ticker_upper, {})
            construction = (
                opp.get("portfolio_construction")
                if isinstance(opp.get("portfolio_construction"), dict)
                else {}
            )
            if plan_decision == "avoid":
                continue
            if (
                construction
                and
                opp.get("active_capital_status") in {"probe", "scale_candidate"}
                and not bool(construction.get("selected"))
            ):
                action = {
                    "priority": "watch",
                    "action": f"Watch {ticker_upper}; higher-ranked setups own today's active budget.",
                    "ticker": ticker_upper,
                    "amount": 0,
                    "estimated_shares": row.get("estimated_shares"),
                    "reason": construction.get("reason") or "Higher-ranked setups own today's active-profit budget.",
                }
                pkg = _build_evidence_package(ticker_upper, wm_store, today)
                action.update(pkg)
                action_items.append(action)
                continue
            if plan_decision == "validate_first":
                action = {
                    "priority": "watch",
                    "action": (
                        f"Validate {ticker_upper} setup; evidence is thin. "
                        "No deployment until trigger confirmed."
                    ),
                    "ticker": ticker_upper,
                    "amount": 0,
                    "estimated_shares": row.get("estimated_shares"),
                    "reason": "active_profit_plan: validate_first — deploy only after price/volume/catalyst trigger.",
                }
                pkg = _build_evidence_package(ticker_upper, wm_store, today)
                action.update(pkg)
                action_items.append(action)
                continue
            if plan_decision in {"watch_cash", "observe_only"}:
                action = {
                    "priority": "watch",
                    "action": f"Watch {ticker_upper}; active profit plan has insufficient evidence.",
                    "ticker": ticker_upper,
                    "amount": 0,
                    "estimated_shares": row.get("estimated_shares"),
                    "reason": "active_profit_plan: insufficient evidence for capital deployment",
                }
                pkg = _build_evidence_package(ticker_upper, wm_store, today)
                action.update(pkg)
                action_items.append(action)
                continue
            entry_status = str(row.get("entry_status") or "")
            entry_action = str(row.get("entry_timing_action") or "")
            if entry_status in {"watch_only", "buy_pullback"} or entry_action in {
                "wait_pullback",
                "watch",
                "avoid_more",
                "wait_earnings",
            }:
                action = {
                    "priority": "watch",
                    "action": f"Watch {row['ticker']}; do not buy until entry timing confirms.",
                    "ticker": row["ticker"],
                    "amount": 0,
                    "estimated_shares": row.get("estimated_shares"),
                    "reason": (
                        f"Target allocation has room, but entry timing is "
                        f"{entry_action or entry_status}."
                    ),
                }
                pkg = _build_evidence_package(ticker_upper, wm_store, today)
                action.update(pkg)
                action_items.append(action)
                continue
            action = {
                "priority": "high",
                "action": (
                    f"Consider buying {row['ticker']} for "
                    f"${float(construction.get('target_amount') or row['amount'] or 0.0):,.2f}."
                ),
                "ticker": row["ticker"],
                "amount": float(construction.get("target_amount") or row["amount"] or 0.0),
                "estimated_shares": row.get("estimated_shares"),
                "reason": (
                    construction.get("allocation_rationale", {}).get("why_selected")
                    or "Under target weight after core allocation."
                ),
            }
            pkg = _build_evidence_package(ticker_upper, wm_store, today)
            action.update(pkg)
            action_items.append(action)
        actioned_tickers = {
            str(item.get("ticker") or "").upper()
            for item in action_items
            if item.get("ticker")
        }
        for opp in opportunities:
            ticker_upper = str(opp.get("ticker") or "").upper()
            if not ticker_upper or ticker_upper in actioned_tickers:
                continue
            construction = (
                opp.get("portfolio_construction")
                if isinstance(opp.get("portfolio_construction"), dict)
                else {}
            )
            if not bool(construction.get("selected")):
                continue
            if str(opp.get("active_capital_status") or "") not in {"probe", "scale_candidate"}:
                continue
            deploy_amount = float(
                opp.get("construction_target_amount")
                or construction.get("target_amount")
                or opp.get("probe_amount")
                or opp.get("amount")
                or 0.0
            )
            if deploy_amount <= 0.0:
                continue
            action_word = "Scale" if str(opp.get("active_capital_status") or "") == "scale_candidate" else "Probe"
            rationale = construction.get("allocation_rationale") if isinstance(construction.get("allocation_rationale"), dict) else {}
            action = {
                "priority": "high",
                "action": f"{action_word} {ticker_upper} up to ${deploy_amount:,.2f}.",
                "ticker": ticker_upper,
                "amount": round(deploy_amount, 2),
                "reason": (
                    opp.get("must_not_deploy_reason")
                    or rationale.get("why_selected")
                    or "Portfolio construction selected this as today's active-profit deployment."
                ),
            }
            pkg = _build_evidence_package(ticker_upper, wm_store, today)
            action.update(pkg)
            action_items.append(action)
            actioned_tickers.add(ticker_upper)
        if alpha_cash > 0 and gems and gems[0].get("ticker") != "N/A":
            per_name = round(alpha_cash / min(3, len(gems)), 2)
            for gem in gems[:3]:
                gem_ticker = str(gem.get("ticker") or "").upper()
                if gem_ticker in actioned_tickers:
                    continue
                gem_decision = plan_decisions.get(gem_ticker, "")
                opp = opp_by_ticker.get(gem_ticker, {})
                gem_capital_status = str(opp.get("active_capital_status") or "")
                construction = (
                    opp.get("portfolio_construction")
                    if isinstance(opp.get("portfolio_construction"), dict)
                    else {}
                )
                if gem_decision == "avoid":
                    continue
                if construction and gem_capital_status in {"probe", "scale_candidate"} and not bool(construction.get("selected")):
                    rationale = (
                        construction.get("allocation_rationale")
                        if isinstance(construction.get("allocation_rationale"), dict)
                        else {}
                    )
                    action = {
                        "priority": "watch",
                        "action": f"Watch {gem_ticker}; higher-ranked setups own today's active budget.",
                        "ticker": gem_ticker,
                        "amount": 0,
                        "reason": (
                            rationale.get("why_not_more_cap")
                            or construction.get("reason")
                            or "Higher-ranked setups own today's active-profit budget."
                        ),
                    }
                    pkg = _build_evidence_package(gem_ticker, wm_store, today)
                    action.update(pkg)
                    action_items.append(action)
                    actioned_tickers.add(gem_ticker)
                    continue
                if gem_decision == "validate_first" or gem_capital_status == "validate_first":
                    action = {
                        "priority": "watch",
                        "action": (
                            f"Validate {gem_ticker} setup; evidence is thin. "
                            "No deployment until trigger confirmed."
                        ),
                        "ticker": gem_ticker,
                        "amount": 0,
                        "reason": "active_profit_plan: validate_first — deploy only after price/volume/catalyst trigger.",
                    }
                    pkg = _build_evidence_package(gem_ticker, wm_store, today)
                    action.update(pkg)
                    action_items.append(action)
                    actioned_tickers.add(gem_ticker)
                    continue
                if gem_decision in {"watch_cash", "observe_only"}:
                    action = {
                        "priority": "watch",
                        "action": f"Watch {gem_ticker}; active profit plan has insufficient evidence.",
                        "ticker": gem_ticker,
                        "amount": 0,
                        "reason": "active_profit_plan: insufficient evidence for capital deployment",
                    }
                    pkg = _build_evidence_package(gem_ticker, wm_store, today)
                    action.update(pkg)
                    action_items.append(action)
                    actioned_tickers.add(gem_ticker)
                    continue
                # Use opportunity probe_amount if available (probe/scale_candidate)
                if opp and opp.get("active_capital_status") in {"probe", "scale_candidate"}:
                    probe_amt = float(
                        construction.get("target_amount")
                        or opp.get("probe_amount")
                        or opp.get("amount")
                        or per_name
                    )
                    action = {
                        "priority": "watch",
                        "action": (
                            f"Probe {gem_ticker} up to ${probe_amt:,.2f} "
                            f"[{gem_decision or opp.get('active_capital_status', 'probe')}; world-model confirmed]."
                        ),
                        "ticker": gem_ticker,
                        "amount": probe_amt,
                        "reason": (
                            opp.get("must_not_deploy_reason")
                            or "Probe entry: confirm with live price/volume before scaling."
                        ),
                    }
                    pkg = _build_evidence_package(gem_ticker, wm_store, today)
                    action.update(pkg)
                    action_items.append(action)
                    actioned_tickers.add(gem_ticker)
                else:
                    action = {
                        "priority": "watch",
                        "action": f"Alpha-lab candidate: {gem_ticker} up to ${per_name:,.2f}.",
                        "ticker": gem_ticker,
                        "amount": per_name,
                        "reason": (
                            "Price/volume breakout candidate. Confirm news and liquidity "
                            "before any manual order."
                        ),
                    }
                    pkg = _build_evidence_package(gem_ticker, wm_store, today)
                    action.update(pkg)
                    action_items.append(action)
                    actioned_tickers.add(gem_ticker)
        max_position_pct = float(get_risk_profile().max_position_pct)
        overweight_tickers = {
            str(row.get("ticker", "")).upper()
            for row in portfolio.get("positions", [])
            if float(row.get("weight") or 0.0) > max_position_pct
        }
        if risk_flags:
            for flag in risk_flags[:3]:
                if "max-position cap" in str(flag) and any(ticker and ticker in str(flag) for ticker in overweight_tickers):
                    continue
                action = {
                    "priority": "risk",
                    "action": "Do not add to concentrated/overweight exposure.",
                    "reason": flag,
                }
                action.update(_empty_pkg)
                action_items.append(action)
        for row in portfolio.get("positions", []):
            try:
                weight = float(row.get("weight") or 0.0)
            except (TypeError, ValueError):
                weight = 0.0
            if weight <= max_position_pct:
                continue
            trim_value = max(
                0.0,
                float(row.get("current_value") or 0.0)
                - float(portfolio.get("total_value") or 0.0) * max_position_pct,
            )
            row_ticker = str(row.get("ticker", "")).upper()
            action = {
                "priority": "risk",
                "action": f"Consider trimming {row['ticker']} by about ${trim_value:,.2f}.",
                "ticker": row["ticker"],
                "amount": round(trim_value, 2),
                "reason": (
                    f"Current weight {weight:.1%} is above the "
                    f"{max_position_pct:.0%} max-position cap."
                ),
            }
            pkg = _build_evidence_package(row_ticker, wm_store, today)
            action.update(pkg)
            action_items.append(action)
        for label, analysis in (
            ("dynamic main", dynamic_main_analysis),
            ("dynamic small sleeve", dynamic_sleeve_analysis),
        ):
            if analysis.get("buying_allowed") is False:
                action = {
                    "priority": "risk",
                    "action": f"Keep {label} watch-only until AI judgment is available.",
                    "reason": analysis.get(
                        "summary",
                        "No LLM key configured for dynamic judgment.",
                    ),
                }
                action.update(_empty_pkg)
                action_items.append(action)
        if regime.get("state") in {"defensive", "cautious"}:
            action = {
                "priority": "risk",
                "action": "Reduce or pause small-cap deployment.",
                "reason": regime.get("reason", ""),
            }
            action.update(_empty_pkg)
            action_items.append(action)

        if profit_plan_default == "hold_cash":
            default_action = "hold_cash"
        elif any(item["priority"] == "high" and "buying" in item["action"] for item in action_items):
            default_action = "deploy_core_cash"
        elif cash_available > 0 and regime.get("state") == "risk_on":
            default_action = "selective_buy"
        else:
            default_action = "hold"

        return {
            "default_action": default_action,
            "action_items": action_items,
            "core_buy_plan": buy_plan,
            "alpha_lab_budget": alpha_cash,
            "risk_flags": risk_flags,
            "portfolio_value": portfolio.get("total_value"),
        }


def _core_status(row: dict[str, Any], trend: dict[str, Any]) -> dict[str, Any]:
    trend_state = trend.get("state", "unknown")
    pnl_pct = float(row.get("pnl_pct") or 0.0)
    weight = float(row.get("weight") or 0.0)
    if trend_state == "tailwind":
        decision = "continue_hold"
        basis = "Still suitable as a core anchor and currently has a 1-2 week trend tailwind."
        invalidators = ["Trend turns headwind", "Core thesis weakens", "Position exceeds risk cap"]
        suitability = "suitable"
    elif trend_state == "headwind":
        decision = "observe_or_reduce_exposure"
        basis = "Core role remains long term, but short-term trend is against the position."
        invalidators = ["Continued 1-2 week downside", "Break of major moving-average support"]
        suitability = "review"
    else:
        decision = "hold_watch"
        basis = "Core role can remain, but the 1-2 week trend is not a clean tailwind."
        invalidators = [
            "Trend resolves lower",
            "Pnl cushion erodes quickly",
            "Macro regime deteriorates",
        ]
        suitability = (
            "suitable"
            if pnl_pct >= -10
            and weight <= float(get_risk_profile().max_position_pct)
            else "review"
        )
    return {
        "decision": decision,
        "decision_basis": basis,
        "invalidators": invalidators,
        "core_suitability": suitability,
    }


def _profit_quality_score(
    *,
    setup_score: float,
    trend: dict[str, Any],
    entry_status: str,
    catalyst_score: float,
) -> float:
    score = min(100.0, max(0.0, setup_score)) * 0.45 + catalyst_score * 0.25
    trend_state = trend.get("state")
    if trend_state == "tailwind":
        score += 22
    elif trend_state == "mixed":
        score += 10
    elif trend_state == "headwind":
        score -= 18
    if entry_status in {"buy_now", "buy_pullback"}:
        score += 8
    elif entry_status in {"watch_only", "avoid"}:
        score -= 12
    return round(max(0.0, min(100.0, score)), 1)


def _infer_catalyst_score(gem: dict[str, Any]) -> float:
    text = " ".join(
        str(gem.get(key, ""))
        for key in ("reason", "thesis", "quick_take", "source")
    ).lower()
    catalyst_terms = (
        "earnings", "guidance", "contract", "approval", "launch", "filing",
        "breakout", "upgrade", "analyst", "backlog", "revenue", "growth",
    )
    hits = sum(1 for term in catalyst_terms if term in text)
    return float(min(85, 35 + hits * 10))


def _upside_quality_score(
    return_21d: float,
    entry_state: str,
    rotation_score: float,
) -> float:
    score = 50.0
    score += min(20.0, max(-20.0, return_21d * 100.0))
    entry_bonus: dict[str, float] = {
        "CONFIRMED": 12.0,
        "SCALE": 8.0,
        "CONSTRUCTIVE": 5.0,
        "PROBE": 0.0,
        "INVALID_PROBE": -6.0,
        "INVALID": -12.0,
    }
    score += entry_bonus.get(str(entry_state or "").upper(), 0.0)
    if rotation_score >= 70.0:
        score += 8.0
    elif rotation_score < 40.0:
        score -= 8.0
    return round(min(100.0, max(0.0, score)), 1)


def _build_evidence_package(
    ticker: str,
    wm_store: Any,
    as_of: str,
) -> dict[str, Any]:
    """Return event audit fields for an action. Safe defaults when wm_store is None."""
    _EMPTY = {
        "event_ids_used": [],
        "evidence_strength": "insufficient",
        "missing_probes": [],
        "allowed_action": "validate_first",
    }
    if wm_store is None:
        return _EMPTY
    try:
        events = wm_store.get_active_events_for_tickers([ticker], as_of=as_of)
    except Exception:
        return _EMPTY
    if not events:
        return {**_EMPTY, "missing_probes": ["any_interpreted_event"]}
    event_ids = [eid for ev in events if (eid := ev.get("id"))]
    tiers = [ev.get("materiality_tier", "tier3") for ev in events]
    tier1 = tiers.count("tier1")
    tier2 = tiers.count("tier2")
    if tier1 >= 1:
        strength = "strong"
    elif tier2 >= 2 or (tier2 >= 1 and len(tiers) >= 3):
        strength = "moderate"
    elif tier2 >= 1 or len(tiers) >= 2:
        strength = "weak"
    else:
        strength = "insufficient"
    channels = {ev.get("market_channel", "price") for ev in events}
    missing = []
    if "flow" not in channels:
        missing.append("capital_flow")
    if "options" not in channels:
        missing.append("options_expected_move")
    allowed = {"strong": "add_small", "moderate": "add_small", "weak": "validate_first"}.get(
        strength, "validate_first"
    )
    return {
        "event_ids_used": event_ids,
        "evidence_strength": strength,
        "missing_probes": missing,
        "allowed_action": allowed,
    }


_DIRECT_AI_INFRA_TICKERS = frozenset({
    "ALAB", "CRDO", "AVGO", "MRVL", "ANET", "NVDA", "AMD", "ARM", "TSM",
})
_ADJACENT_AI_INFRA_TICKERS = frozenset({
    "VRT", "SMCI", "DELL", "HPE", "ORCL", "MU", "LSCC", "MPWR",
})
_INDIRECT_AI_POWER_TICKERS = frozenset({
    "WULF", "IREN", "CIFR", "RIOT", "MARA", "CLSK", "HUT", "BTDR", "CORZ",
    "VST", "CEG", "NRG", "OKLO",
})

_DIRECT_AI_INFRA_TERMS = (
    "ai infrastructure", "custom silicon", "asic", "accelerator", "gpu",
    "ethernet", "networking", "optical", "serdes", "connectivity",
    "memory bandwidth", "inference", "hyperscaler capex", "ai capex",
)
_ADJACENT_AI_INFRA_TERMS = (
    "server", "rack", "cooling", "power management", "data center equipment",
    "datacenter equipment", "cloud capacity",
)
_INDIRECT_AI_INFRA_TERMS = (
    "power demand", "electricity", "bitcoin miner", "mining", "colocation",
    "hosting", "energy asset", "power asset", "grid", "nuclear",
)


def _selection_policy_for_ranking_mode(ranking_mode: str) -> str:
    normalized_mode = normalize_ranking_mode(ranking_mode)
    if normalized_mode == RANKING_MODE_HYBRID:
        return (
            "Flow, relative strength, and rotation remain the primary alpha engine; capital "
            "flow and session gates still approve deployment, while experience replay and "
            "regime fit only calibrate the final ranking."
        )
    if normalized_mode == RANKING_MODE_NEXTGEN:
        return (
            "Flow, relative strength, and rotation still generate most of the alpha, but final "
            "ranking is now explicitly layered: market structure, rotation, event, experience, "
            "and regime each contribute under fixed weights while hard deployment gates stay in front."
        )
    return (
        "News, events, and world-model signals generate ideas; capital flow approves whether "
        "active capital can be deployed. Flow below the deployment threshold stays validate-only "
        "even when the narrative is strong."
    )


def _ranking_basis_for_mode(ranking_mode: str) -> list[str]:
    normalized_mode = normalize_ranking_mode(ranking_mode)
    if normalized_mode == RANKING_MODE_HYBRID:
        return [
            "capital_flow_gate",
            "primary_alpha_engine",
            "experience_layer_adjustment",
            "regime_layer_adjustment",
        ]
    if normalized_mode == RANKING_MODE_NEXTGEN:
        return [
            "capital_flow_gate",
            "market_structure_layer",
            "rotation_layer",
            "event_layer",
            "experience_layer",
            "regime_layer",
        ]
    return [
        "capital_flow_gate",
        "capital_flow_score",
        "predictive_signal_quality",
        "thesis_directness",
        "price_flow_or_expectation_confirmation",
        "risk_adjusted_payoff",
        "worth_active_capital",
    ]


def _weighted_score(components: list[tuple[str, float | None, float]]) -> tuple[float, dict[str, dict[str, float]]]:
    valid = [
        (name, float(value), float(weight))
        for name, value, weight in components
        if value is not None
    ]
    if not valid:
        return 0.0, {}
    total_weight = sum(weight for _, _, weight in valid)
    if total_weight <= 0:
        return 0.0, {}
    details: dict[str, dict[str, float]] = {}
    score = 0.0
    for name, value, raw_weight in valid:
        normalized_value = max(0.0, min(100.0, float(value)))
        normalized_weight = raw_weight / total_weight
        contribution = normalized_value * normalized_weight
        score += contribution
        details[name] = {
            "value": round(normalized_value, 2),
            "weight": round(normalized_weight, 4),
            "contribution": round(contribution, 2),
        }
    return round(max(0.0, min(100.0, score)), 2), details


def _score_from_ratio(value: Any, *, scale: float = 100.0) -> float | None:
    number = _float_or_none(value)
    if number is None:
        return None
    return max(0.0, min(100.0, 50.0 + number * scale))


def _status_score(value: Any, mapping: dict[str, float], default: float = 50.0) -> float:
    text = str(value or "").strip().lower()
    return float(mapping.get(text, default))


def _trend_state_score(row: dict[str, Any]) -> float:
    trend = (
        row.get("short_term_trend")
        if isinstance(row.get("short_term_trend"), dict)
        else {}
    )
    return _status_score(
        trend.get("state"),
        {
            "tailwind": 85.0,
            "mixed": 55.0,
            "headwind": 25.0,
            "unknown": 50.0,
        },
    )


def _market_structure_layer_score(row: dict[str, Any]) -> float | None:
    factors = canonical_active_factor_values(row)
    score, _ = _weighted_score(
        [
            (
                "relative_strength",
                _float_or_none((factors.get("relative_strength")))
                or _status_score(row.get("rs_status"), {"protected": 88.0, "strong": 82.0, "neutral": 55.0, "weak": 30.0, "rejected": 15.0}),
                0.30,
            ),
            ("sector_flow", _float_or_none(factors.get("capital_flow_score")) or _float_or_none(factors.get("sector_flow")), 0.25),
            (
                "industry_flow",
                _float_or_none(factors.get("industry_flow")),
                0.20,
            ),
            (
                "momentum",
                _float_or_none(factors.get("momentum")) or _trend_state_score(row),
                0.15,
            ),
            (
                "liquidity",
                _float_or_none(factors.get("liquidity")),
                0.10,
            ),
        ]
    )
    return score if score > 0 else None


def _rotation_layer_score(row: dict[str, Any]) -> float | None:
    factors = canonical_active_factor_values(row)
    score, _ = _weighted_score(
        [
            ("rotation_alignment", _float_or_none(factors.get("rotation_alignment")), 0.35),
            (
                "sector_leadership",
                _float_or_none((((row.get("capital_flow") or {}).get("components") or {}).get("theme_rotation")))
                or _status_score(((row.get("style_rotation") or {}).get("status")), {"strong": 85.0, "neutral": 60.0, "valid": 60.0, "weak": 30.0}),
                0.25,
            ),
            (
                "industry_leadership",
                _float_or_none(factors.get("industry_flow"))
                or _float_or_none(factors.get("sector_flow")),
                0.25,
            ),
            (
                "breadth",
                _status_score(row.get("rs_status"), {"protected": 85.0, "strong": 80.0, "neutral": 55.0, "weak": 30.0, "rejected": 15.0}),
                0.15,
            ),
        ]
    )
    return score if score > 0 else None


def _event_layer_score(row: dict[str, Any]) -> float | None:
    factors = canonical_active_factor_values(row)
    recent_events = ((row.get("world_model_context") or {}).get("recent_events") or [])
    source = str(row.get("source") or "").lower()
    sec_signal = 75.0 if "sec" in source or "filing" in source else 50.0
    score, _ = _weighted_score(
        [
            ("event_quality", _float_or_none(factors.get("event_quality")) or _float_or_none(factors.get("catalyst_quality")), 0.35),
            ("catalyst_quality", _float_or_none(factors.get("catalyst_quality")), 0.30),
            (
                "macro_shock",
                _status_score(((row.get("capital_flow") or {}).get("event_reaction")), {"bullish": 80.0, "bullish_event_rejected_by_price": 20.0, "bearish": 20.0, "neutral": 50.0, "mixed": 45.0}),
                0.20,
            ),
            ("sec_signals", 70.0 if recent_events else sec_signal, 0.15),
        ]
    )
    return score if score > 0 else None


def _experience_layer_score(row: dict[str, Any]) -> float | None:
    factors = canonical_active_factor_values(row)
    score, _ = _weighted_score(
        [
            (
                "experience_score",
                _float_or_none(factors.get("experience_score")),
                0.35,
            ),
            (
                "pattern_expectation_score",
                _float_or_none(factors.get("pattern_expectation_score")),
                0.30,
            ),
            (
                "replay_confidence",
                _float_or_none(factors.get("pattern_confidence")),
                0.20,
            ),
            (
                "context_similarity",
                min(100.0, float(int(((row.get("pattern_expectation") or {}).get("sample_count") or 0)) * 5.0) if isinstance(row.get("pattern_expectation"), dict) else 0.0),
                0.15,
            ),
        ]
    )
    return score if score > 0 else None


def _regime_layer_score(row: dict[str, Any]) -> float | None:
    factors = canonical_active_factor_values(row)
    regime_fit = _float_or_none(factors.get("regime_fit_score"))
    score, _ = _weighted_score(
        [
            ("regime_fit", regime_fit, 0.70),
            ("regime_confidence", _float_or_none(factors.get("regime_confidence")), 0.30),
        ]
    )
    return score if score > 0 else None


def _ranking_payload_for_mode(
    row: dict[str, Any],
    *,
    ranking_mode: str,
) -> dict[str, Any]:
    normalized_mode = normalize_ranking_mode(ranking_mode)
    legacy_score = _float_or_default(row.get("active_ranking_score"), 0.0)
    market_structure_score = _market_structure_layer_score(row)
    rotation_score = _rotation_layer_score(row)
    event_score = _event_layer_score(row)
    experience_score = _experience_layer_score(row)
    regime_score = _regime_layer_score(row)
    if normalized_mode == RANKING_MODE_HYBRID:
        final_score, components = _weighted_score(
            [
                (
                    "primary_alpha_engine",
                    _weighted_score(
                        [
                            ("market_structure", market_structure_score, 0.55),
                            ("rotation", rotation_score, 0.30),
                            ("event", event_score, 0.15),
                        ]
                    )[0],
                    0.75,
                ),
                ("experience_layer", experience_score, 0.15),
                ("regime_layer", regime_score, 0.10),
            ]
        )
        return {
            "owner": "hybrid",
            "final_score": final_score,
            "components": components,
            "notes": "Flow, RS, and rotation remain primary; experience and regime only adjust ranking quality.",
        }
    if normalized_mode == RANKING_MODE_NEXTGEN:
        final_score, components = _weighted_score(
            [
                ("market_structure_layer", market_structure_score, 0.40),
                ("rotation_layer", rotation_score, 0.20),
                ("event_layer", event_score, 0.15),
                ("experience_layer", experience_score, 0.15),
                ("regime_layer", regime_score, 0.10),
            ]
        )
        return {
            "owner": "nextgen",
            "final_score": final_score,
            "components": components,
            "notes": "Flow and RS remain core alpha generators; experience and regime calibrate rather than replace them.",
        }
    return {
        "owner": "legacy",
        "final_score": round(legacy_score, 2),
        "components": {
            "legacy_score": {
                "value": round(legacy_score, 2),
                "weight": 1.0,
                "contribution": round(legacy_score, 2),
            }
        },
        "notes": "Legacy active_ranking_score owns final ranking.",
    }


def _active_profit_sort_key(row: dict[str, Any], *, ranking_mode: str) -> tuple[float, ...]:
    normalized_mode = normalize_ranking_mode(ranking_mode)
    admission_gate = str((row.get("capital_flow_gate") or {}).get("gate") or "")
    admissible = 1.0 if admission_gate != "style_rotation_veto" else 0.0
    gate_rank = float(int((row.get("capital_flow_gate") or {}).get("rank") or 0))
    flow_score = _float_or_default(((row.get("capital_flow") or {}).get("score")), 0.0)
    legacy_score = _float_or_default(row.get("active_ranking_score"), 0.0)
    final_score = _float_or_default(row.get("final_ranking_score"), legacy_score)
    predictive = _float_or_default((row.get("evidence_profile") or {}).get("predictive_signal_score"), 0.0)
    directness = _float_or_default((row.get("evidence_profile") or {}).get("thesis_directness_score"), 0.0)
    profit = _float_or_default(row.get("profit_quality_score"), 0.0)
    if normalized_mode == RANKING_MODE_LEGACY:
        return (
            admissible,
            gate_rank,
            flow_score,
            legacy_score,
            predictive,
            directness,
            profit,
        )
    return (
        admissible,
        gate_rank,
        final_score,
        flow_score,
        legacy_score,
        predictive,
        directness,
        profit,
    )


def _active_ranking_score(row: dict[str, Any]) -> float:
    score, _, _ = score_active_opportunity(row)
    return score


def _capital_flow_gate(flow: dict[str, Any]) -> dict[str, Any]:
    score = float(flow.get("score") or 50.0)
    verdict = str(flow.get("verdict") or "unknown")
    if (
        flow.get("event_reaction_hard_block") is True
        or flow.get("event_reaction") == "bullish_event_rejected_by_price"
    ):
        return {
            "gate": "event_rejected_by_price",
            "rank": 0,
            "allowed_action": "validate_first",
            "reason": (
                "Market rejected good news; wait for fresh price/volume confirmation "
                "before any long deployment."
            ),
        }
    if verdict in {"distribution", "outflow"}:
        return {
            "gate": "blocked",
            "rank": 0,
            "allowed_action": "validate_first",
            "reason": "Capital flow is distribution/outflow; market money is voting no.",
        }
    if score >= 85.0:
        return {
            "gate": "scale_allowed",
            "rank": 3,
            "allowed_action": "scale",
            "reason": "Capital flow is strong enough to approve scale sizing if setup evidence also qualifies.",
        }
    if score >= 70.0:
        return {
            "gate": "probe_allowed",
            "rank": 2,
            "allowed_action": "probe",
            "reason": "Capital flow approves a probe, subject to setup and session confirmation.",
        }
    if score >= 60.0:
        return {
            "gate": "validate_first",
            "rank": 1,
            "allowed_action": "validate_first",
            "reason": "Capital flow is constructive but not strong enough to approve deployment.",
        }
    return {
        "gate": "validate_only",
        "rank": 0,
        "allowed_action": "validate_first",
        "reason": "Capital flow is below the deployment threshold; narrative can only keep it on watch.",
    }


def _apply_capital_flow_gate(opportunity: dict[str, Any]) -> dict[str, Any]:
    flow = (
        opportunity.get("capital_flow")
        if isinstance(opportunity.get("capital_flow"), dict)
        else {}
    )
    gate = _capital_flow_gate(flow)
    updated = {**opportunity, "capital_flow_gate": gate}
    if gate["gate"] in {"scale_allowed", "probe_allowed"}:
        return updated

    if updated.get("decision") in {"consider_buy", "probe_entry"}:
        updated["decision"] = "validate_entry"
    if updated.get("active_capital_status") in {"scale_candidate", "probe"}:
        updated["active_capital_status"] = "validate_first"
        updated["amount"] = min(
            float(updated.get("amount") or 0.0),
            float(updated.get("probe_amount") or 0.0),
        )
    reason = str(updated.get("must_not_deploy_reason") or "")
    gate_reason = str(gate["reason"])
    updated["must_not_deploy_reason"] = (
        f"{reason} {gate_reason}".strip() if reason else gate_reason
    )
    return updated


def _apply_intraday_confirmation_gate(opportunity: dict[str, Any]) -> dict[str, Any]:
    gate = (
        opportunity.get("capital_flow_gate")
        if isinstance(opportunity.get("capital_flow_gate"), dict)
        else {}
    )
    if int(gate.get("rank") or 0) < 2:
        return opportunity

    flow = (
        opportunity.get("capital_flow")
        if isinstance(opportunity.get("capital_flow"), dict)
        else {}
    )
    intraday = (
        opportunity.get("intraday_flow")
        if isinstance(opportunity.get("intraday_flow"), dict)
        else {}
    )
    shock = (
        opportunity.get("sector_shock")
        if isinstance(opportunity.get("sector_shock"), dict)
        else {}
    )
    score = float(flow.get("score") or 50.0)
    entry = (
        intraday.get("entry_quality")
        if isinstance(intraday.get("entry_quality"), dict)
        else {}
    )
    if not entry and not shock.get("active"):
        return opportunity
    entry_score = float(entry.get("score") or intraday.get("entry_score") or 50.0)
    entry_state = str(entry.get("state") or intraday.get("entry_state") or "")
    adjusted_entry_score = entry_score - (10.0 if shock.get("active") else 0.0)
    if shock.get("active") and score < 80.0 and adjusted_entry_score < 70.0:
        return _downgrade_active_opportunity(
            opportunity,
            gate_name="sector_shock_validate",
            reason=(
                f"{shock.get('reason') or 'Sector leader shock is active.'} "
                "Flow must clear 80 or entry quality must clear 85 before deploying into this tape."
            ),
            rank=1,
            entry_quality=_shock_adjusted_entry(entry, adjusted_entry_score),
        )

    if adjusted_entry_score < 55.0:
        return _downgrade_active_opportunity(
            opportunity,
            gate_name="entry_quality_wait",
            reason=(
                "Daily capital flow is constructive, but entry quality does not approve now: "
                f"entry={entry_state or 'unknown'}, score={adjusted_entry_score:.1f}."
            ),
            rank=0,
            entry_quality=_shock_adjusted_entry(entry, adjusted_entry_score),
        )
    updated = {
        **opportunity,
        "entry_quality": _shock_adjusted_entry(entry, adjusted_entry_score),
    }
    if adjusted_entry_score < 70.0:
        updated["capital_flow_gate"] = {
            **(updated.get("capital_flow_gate") or {}),
            "gate": "small_probe_allowed",
            "rank": 1,
            "allowed_action": "small_probe",
            "reason": "Entry quality is constructive but not confirmed; allow only a small probe.",
        }
        updated["active_capital_status"] = "probe"
    return updated


def _apply_deployment_throttle(opportunity: dict[str, Any]) -> dict[str, Any]:
    flow = (
        opportunity.get("capital_flow")
        if isinstance(opportunity.get("capital_flow"), dict)
        else {}
    )
    entry = (
        opportunity.get("entry_quality")
        if isinstance(opportunity.get("entry_quality"), dict)
        else {}
    )
    score = float(flow.get("score") or 50.0)
    entry_score = float(entry.get("score") or 100.0)
    cap: float | None
    if score < 70.0 or entry_score < 55.0:
        cap = 0.0
    elif score < 75.0 or entry_score < 70.0:
        cap = 250.0
    elif score < 85.0 or entry_score < 85.0:
        cap = 500.0
    else:
        cap = None
    throttle = {
        "basis": "flow_x_entry_score",
        "flow_score": round(score, 1),
        "entry_score": round(entry_score, 1) if entry else None,
        "max_deploy_amount": cap,
        "reason": _deployment_throttle_reason(score, entry_score, cap),
    }
    if cap is None:
        return {**opportunity, "deployment_throttle": throttle}
    updated = {**opportunity, "deployment_throttle": throttle}
    if cap <= 0.0:
        updated["amount"] = 0.0
        return updated
    for key in ("amount", "probe_amount", "max_active_amount"):
        if key in updated:
            updated[key] = round(min(float(updated.get(key) or 0.0), cap), 2)
    return updated


def _apply_style_rotation_gate(
    opportunity: dict[str, Any],
    style_rotation: dict[str, Any],
) -> dict[str, Any]:
    groups = (
        style_rotation.get("groups")
        if isinstance(style_rotation.get("groups"), dict)
        else {}
    )
    if not groups:
        return opportunity
    style_name = style_for_ticker(
        str(opportunity.get("ticker") or ""),
        str((opportunity.get("market_interpretation") or {}).get("narrative") or ""),
    )
    if not style_name:
        return opportunity
    style = groups.get(style_name)
    if not isinstance(style, dict):
        return opportunity
    updated = {**opportunity, "style_rotation": style}
    if style.get("status") != "weak":
        return updated

    flow = (
        updated.get("capital_flow")
        if isinstance(updated.get("capital_flow"), dict)
        else {}
    )
    if float(flow.get("score") or 50.0) >= 85.0 and flow.get("verdict") == "accumulation":
        updated["amount"] = round(min(float(updated.get("amount") or 0.0), 250.0), 2)
        updated["style_rotation"] = {**style, "survivor_override": True}
        return updated

    reason = str(style.get("reason") or f"{style_name} style is weak.")
    return _downgrade_active_opportunity(
        updated,
        gate_name="style_rotation_validate",
        reason=(
            f"{reason} Treat this as a style-rotation headwind, not a deployable "
            "long until the individual ticker shows survivor strength."
        ),
        rank=1,
        override="style_rotation",
    )


def _apply_admission_veto_gate(opportunity: dict[str, Any]) -> dict[str, Any]:
    style = opportunity.get("style_rotation")
    if not isinstance(style, dict) or str(style.get("status") or "") != "weak":
        return opportunity
    flow = (
        opportunity.get("capital_flow")
        if isinstance(opportunity.get("capital_flow"), dict)
        else {}
    )
    if float(flow.get("score") or 50.0) >= 75.0:
        return opportunity
    reason = str(style.get("reason") or "AI Growth style is weak.")
    updated = {
        **opportunity,
        "decision": "watch_cash",
        "active_capital_status": "observe",
        "amount": 0.0,
        "probe_amount": 0.0,
    }
    updated["capital_flow_gate"] = {
        **(updated.get("capital_flow_gate") or {}),
        "gate": "style_rotation_veto",
        "rank": 0,
        "allowed_action": "watch_only",
        "reason": (
            f"{reason} Style/flow mismatch creates a hard deployment veto. "
            "Keep this candidate monitor-only until rotation leadership improves."
        ),
        "override": "admission_veto",
    }
    existing = str(updated.get("must_not_deploy_reason") or "")
    updated["must_not_deploy_reason"] = (
        f"{reason} Style/flow mismatch creates a hard deployment veto."
        if not existing
        else f"{existing} {reason} Style/flow mismatch creates a hard deployment veto."
    )
    return updated


def _apply_rs_gate(
    opportunity: dict[str, Any],
    relative_strength: dict[str, Any],
) -> dict[str, Any]:
    rs_by_ticker = {
        str(t.get("ticker") or "").upper(): t
        for t in (relative_strength.get("tickers") or [])
        if t.get("ticker")
    }
    ticker = str(opportunity.get("ticker") or "").upper()
    rs = rs_by_ticker.get(ticker)
    if not rs:
        return opportunity
    rs_status = str(rs.get("rs_status") or "neutral")
    rs_multiplier = float(RS_MULTIPLIERS.get(rs_status, 1.0))
    updated = {**opportunity, "rs_status": rs_status, "rs_multiplier": rs_multiplier}
    if rs_status == "rejected":
        return _downgrade_active_opportunity(
            updated,
            gate_name="rs_rejected",
            reason=str(rs.get("verdict") or f"{ticker} rejected by relative strength."),
            rank=1,
            override="rs_gate",
        )
    if rs_status == "protected":
        updated["style_rotation"] = {
            **(updated.get("style_rotation") or {}),
            "survivor_override": True,
        }
    return updated


def _candidate_funnel(
    *,
    core_report: dict[str, Any],
    active_profit_plan: dict[str, Any],
    gem_candidates: list[dict[str, Any]],
    relative_strength: dict[str, Any],
) -> list[dict[str, Any]]:
    rows_by_ticker: dict[str, dict[str, Any]] = {}

    selected_core = {
        str(ticker).upper()
        for ticker in core_report.get("selected", [])
        if ticker
    }
    for rank, score in enumerate(core_report.get("scores", []) or [], start=1):
        ticker = str(score.get("ticker") or "").upper()
        if not ticker or ticker in CORE_ANCHOR_WEIGHTS:
            continue
        rows_by_ticker[ticker] = {
            "ticker": ticker,
            "source": "dynamic_core_score",
            "opportunity_source": "Tech Relative Strength",
            "category": "core_candidate",
            "selection_status": "selected" if ticker in selected_core else "not_selected",
            "decision": "dynamic_core_selected" if ticker in selected_core else "dynamic_core_not_selected",
            "active_capital_status": "core_candidate" if ticker in selected_core else "not_selected",
            "rank": rank,
            "score": score.get("total_score"),
            "reason": (
                "Selected for dynamic core/sleeve competition."
                if ticker in selected_core
                else "Scored in dynamic core competition but did not win a slot."
            ),
            "raw_score": score,
        }

    for rank, opp in enumerate((active_profit_plan or {}).get("opportunities", []) or [], start=1):
        ticker = str(opp.get("ticker") or "").upper()
        if not ticker:
            continue
        status = _funnel_status_from_opportunity(opp)
        rows_by_ticker[ticker] = {
            **rows_by_ticker.get(ticker, {}),
            "ticker": ticker,
            "source": opp.get("source") or "active_profit_plan",
            "opportunity_source": _opportunity_source_label(opp),
            "category": "probe_lab" if str(opp.get("active_capital_status") or "") == "probe" else "active_profit",
            "selection_status": status,
            "decision": opp.get("decision"),
            "active_capital_status": opp.get("active_capital_status"),
            "rank": rank,
            "score": (
                opp.get("final_ranking_score")
                or opp.get("active_ranking_score")
                or opp.get("profit_quality_score")
            ),
            "active_factor_values": opp.get("active_factor_values"),
            "active_ranking_score_contribution": opp.get("active_ranking_score_contribution"),
            "reason": (
                opp.get("must_not_deploy_reason")
                or opp.get("decision_basis")
                or opp.get("why_this_week")
                or "Active opportunity evaluated by flow, RS, session, and entry gates."
            ),
            "capital_flow": opp.get("capital_flow"),
            "capital_flow_gate": opp.get("capital_flow_gate"),
            "rs_status": opp.get("rs_status"),
            "portfolio_role": opp.get("portfolio_role"),
            "objective": opp.get("objective"),
        }

    seen = set(rows_by_ticker)
    next_rank = len(rows_by_ticker) + 1
    for gem in gem_candidates or []:
        ticker = str(gem.get("ticker") or "").upper()
        if not ticker or ticker == "N/A" or ticker in seen:
            continue
        rows_by_ticker[ticker] = {
            "ticker": ticker,
            "source": gem.get("source") or "gem_candidates",
            "opportunity_source": "Probe Lab Scan",
            "category": "probe_lab",
            "selection_status": "not_selected",
            "decision": "not_promoted_to_active_plan",
            "active_capital_status": "not_selected",
            "rank": next_rank,
            "score": gem.get("score"),
            "reason": gem.get("reason") or gem.get("thesis") or "Seen by gem scan but not promoted.",
            "money_type": _infer_money_type(gem),
        }
        next_rank += 1

    for rs in (relative_strength or {}).get("rejected_names", []) or []:
        ticker = str(rs.get("ticker") or "").upper()
        if not ticker:
            continue
        rows_by_ticker[ticker] = {
            **rows_by_ticker.get(ticker, {}),
            "ticker": ticker,
            "source": "relative_strength",
            "opportunity_source": "Relative Strength Rejection",
            "category": rows_by_ticker.get(ticker, {}).get("category") or "active_profit",
            "selection_status": "rejected",
            "decision": "rs_rejected",
            "active_capital_status": "validate_first",
            "score": rs.get("rs_score"),
            "reason": rs.get("verdict") or f"{ticker} rejected by relative strength.",
            "rs_status": rs.get("rs_status") or "rejected",
            "raw_score": rs,
        }

    return sorted(
        rows_by_ticker.values(),
        key=lambda row: (
            {"selected": 0, "validate": 1, "rejected": 2, "not_selected": 3}.get(
                str(row.get("selection_status") or ""),
                4,
            ),
            int(row.get("rank") or 999),
            str(row.get("ticker") or ""),
        ),
    )


def _funnel_status_from_opportunity(opp: dict[str, Any]) -> str:
    decision = str(opp.get("decision") or "")
    status = str(opp.get("active_capital_status") or "")
    if decision in {"avoid", "avoid_more"} or status in {"avoid", "avoid_more"}:
        return "rejected"
    if decision in {"watch_cash", "observe_only"} or status in {"observe", "observe_only"}:
        return "not_selected"
    if status in {"probe", "scale_candidate"} and decision not in {"validate_first", "validate_entry"}:
        return "selected"
    return "validate"


def _opportunity_source_label(opp: dict[str, Any]) -> str:
    if opp.get("rs_status") == "rejected":
        return "Relative Strength Rejection"
    gate = (opp.get("capital_flow_gate") or {}).get("gate")
    if gate in {"probe_allowed", "small_probe_allowed"}:
        return "Momentum Breakout"
    if opp.get("capital_flow"):
        return "Tech Capital Flow"
    if opp.get("source") == "small_cap":
        return "Probe Lab Scan"
    return "Active Profit Scan"


def _downgrade_active_opportunity(
    opportunity: dict[str, Any],
    *,
    gate_name: str,
    reason: str,
    rank: int,
    entry_quality: dict[str, Any] | None = None,
    override: str = "intraday_confirmation",
) -> dict[str, Any]:
    updated = {
        **opportunity,
        "decision": "validate_entry",
        "active_capital_status": "validate_first",
        "capital_flow_gate": {
            **(opportunity.get("capital_flow_gate") or {}),
            "gate": gate_name,
            "rank": rank,
            "allowed_action": "validate_first",
            "reason": reason,
            "override": override,
        },
        "amount": 0.0,
    }
    if entry_quality is not None:
        updated["entry_quality"] = entry_quality
    existing = str(updated.get("must_not_deploy_reason") or "")
    updated["must_not_deploy_reason"] = (
        f"{existing} {reason}".strip() if existing else reason
    )
    return updated


def _shock_adjusted_entry(entry: dict[str, Any], adjusted_score: float) -> dict[str, Any]:
    score = round(max(0.0, min(100.0, adjusted_score)), 1)
    state = _entry_state_from_score(score)
    return {
        **entry,
        "score": score,
        "state": state,
        "allowed_action": {
            "strong": "scale",
            "confirmed": "probe",
            "constructive": "small_probe",
            "invalid": "wait",
        }.get(state, "wait"),
        "shock_adjusted": True,
    }


def _entry_state_from_score(score: float) -> str:
    if score >= 85.0:
        return "strong"
    if score >= 70.0:
        return "confirmed"
    if score >= 55.0:
        return "constructive"
    return "invalid"


def _source_event_leaders_for_opportunities(opportunities: list[dict[str, Any]]) -> list[str]:
    tickers = {
        str(row.get("ticker") or "").upper()
        for row in opportunities
        if row.get("ticker")
    }
    leaders = [
        leader
        for leader, affected in SOURCE_EVENT_READ_THROUGH.items()
        if tickers.intersection(affected)
    ]
    return sorted(set(leaders))


def _deployment_throttle_reason(score: float, entry_score: float, cap: float | None) -> str:
    if cap is None:
        return "Flow and entry are strong enough for normal active-profit sizing."
    if cap <= 0:
        return "Flow or entry is below deployment threshold; validate only."
    return f"Flow {score:.1f} and entry {entry_score:.1f} allow only a capped probe up to ${cap:,.0f}."


def _exit_condition_from_plan(plan: dict[str, Any]) -> str:
    if not plan:
        return "Exit if the setup invalidators trigger."
    stop = plan.get("initial_stop") or plan.get("stop_price")
    tp1 = plan.get("take_profit_1")
    tp2 = plan.get("take_profit_2")
    max_days = plan.get("max_holding_days")
    parts = []
    if stop is not None:
        parts.append(f"stop below ${float(stop):.2f}")
    if tp1 is not None:
        parts.append(f"take partial profit near ${float(tp1):.2f}")
    if tp2 is not None:
        parts.append(f"final target near ${float(tp2):.2f}")
    if max_days is not None:
        parts.append(f"time stop {int(max_days)} days")
    return "; ".join(parts) if parts else "Exit if the setup invalidators trigger."


def _risk_exposure_map(
    *,
    portfolio: dict[str, Any],
    cash_available: float,
    style_rotation: dict[str, Any],
) -> dict[str, Any]:
    positions = portfolio.get("positions", []) or []
    invested = sum(float(row.get("current_value") or 0.0) for row in positions)
    total = invested + max(0.0, float(cash_available or 0.0))
    buckets: dict[str, dict[str, Any]] = {}
    groups = (
        style_rotation.get("groups")
        if isinstance(style_rotation.get("groups"), dict)
        else {}
    )

    for row in positions:
        ticker = str(row.get("ticker") or "").upper()
        value = float(row.get("current_value") or 0.0)
        bucket = style_for_ticker(ticker) or "Other"
        entry = buckets.setdefault(
            bucket,
            {
                "bucket": bucket,
                "market_value": 0.0,
                "weight": 0.0,
                "tickers": [],
                "rotation_status": (groups.get(bucket) or {}).get("status", "unknown"),
            },
        )
        entry["market_value"] += value
        entry["tickers"].append(ticker)

    cash_entry = {
        "bucket": "Cash",
        "market_value": max(0.0, float(cash_available or 0.0)),
        "weight": 0.0,
        "tickers": [],
        "rotation_status": "cash",
    }
    if cash_entry["market_value"] > 0:
        buckets["Cash"] = cash_entry

    for entry in buckets.values():
        entry["market_value"] = round(float(entry["market_value"]), 2)
        entry["weight"] = round(float(entry["market_value"]) / total, 4) if total > 0 else 0.0
        entry["tickers"] = sorted(set(entry["tickers"]))

    alerts = []
    for name, entry in buckets.items():
        if name == "Cash":
            continue
        weight = float(entry.get("weight") or 0.0)
        if name == "AI Growth" and weight > 0.60:
            alerts.append({
                "severity": "high",
                "bucket": name,
                "message": f"AI exposure is {weight:.0%}, above the 60% concentration threshold.",
            })
        elif weight > 0.50:
            alerts.append({
                "severity": "medium",
                "bucket": name,
                "message": f"{name} exposure is {weight:.0%}; avoid adding correlated risk.",
            })

    ordered = sorted(
        buckets.values(),
        key=lambda row: (row["bucket"] == "Cash", float(row.get("weight") or 0.0)),
        reverse=True,
    )
    return {
        "total_exposure_value": round(total, 2),
        "buckets": ordered,
        "alerts": alerts,
        "concentration_alert": alerts[0]["message"] if alerts else None,
    }


def _daily_action_playbook(
    *,
    market_regime: dict[str, Any],
    core_book_review: list[dict[str, Any]],
    active_profit_plan: dict[str, Any],
    actions: dict[str, Any],
    risk_exposure_map: dict[str, Any],
    style_rotation: dict[str, Any],
) -> dict[str, Any]:
    primary = _primary_playbook_actions(core_book_review, actions, active_profit_plan)
    secondary = _secondary_playbook_actions(active_profit_plan, actions)
    forbidden = _forbidden_playbook_actions(active_profit_plan, actions)
    regime_label = _playbook_regime_label(market_regime, style_rotation)
    cash_weight = _cash_weight(risk_exposure_map)
    cash_target = max(cash_weight, 0.20 if active_profit_plan.get("cash_is_valid") else 0.10)
    return {
        "title": "Today's Playbook",
        "market_regime": regime_label,
        "primary_actions": primary[:4] or ["Hold current positions; no deployment cleared."],
        "secondary_actions": secondary[:4],
        "forbidden_actions": forbidden[:4],
        "cash_target_pct": round(cash_target, 4),
        "max_risk_pct": round(ACCOUNT_RISK_PCT, 4),
        "risk_alerts": risk_exposure_map.get("alerts", []),
        "rotation_summary": _rotation_summary(style_rotation),
    }


def _primary_playbook_actions(
    core_book_review: list[dict[str, Any]],
    actions: dict[str, Any],
    active_profit_plan: dict[str, Any],
) -> list[str]:
    result = []
    for row in core_book_review:
        ticker = str(row.get("ticker") or "").upper()
        decision = str(row.get("decision") or "")
        if not ticker:
            continue
        if decision == "observe_or_reduce_exposure":
            result.append(f"Review {ticker}; short-term trend is headwind.")
        else:
            result.append(f"Hold {ticker}.")
    for item in actions.get("action_items", []) or []:
        priority = str(item.get("priority") or "")
        amount = float(item.get("amount") or 0.0)
        if priority == "high" and amount > 0:
            result.insert(0, str(item.get("action") or "Review high-priority action."))
    if active_profit_plan.get("default_action") == "hold_cash":
        result.append("Hold active cash until a setup clears flow and entry gates.")
    return _dedupe_text(result, limit=6)


def _secondary_playbook_actions(active_profit_plan: dict[str, Any], actions: dict[str, Any]) -> list[str]:
    result = []
    for opp in active_profit_plan.get("opportunities", []) or []:
        ticker = str(opp.get("ticker") or "").upper()
        if not ticker:
            continue
        status = str(opp.get("active_capital_status") or "")
        gate = str((opp.get("capital_flow_gate") or {}).get("gate") or "")
        if status in {"validate_first", "observe"} or gate in {"validate_first", "validate_only", "small_probe_allowed"}:
            result.append(f"Watch {ticker}; require flow and entry confirmation.")
    for item in actions.get("action_items", []) or []:
        if str(item.get("priority") or "") == "watch":
            action = str(item.get("action") or "")
            if action:
                result.append(action)
    return _dedupe_text(result, limit=6)


def _forbidden_playbook_actions(active_profit_plan: dict[str, Any], actions: dict[str, Any]) -> list[str]:
    result = []
    forbidden_gates = {
        "blocked",
        "event_rejected_by_price",
        "entry_quality_wait",
        "sector_shock_validate",
        "style_rotation_validate",
        "style_rotation_veto",
        "validate_only",
    }
    for opp in active_profit_plan.get("opportunities", []) or []:
        ticker = str(opp.get("ticker") or "").upper()
        gate = str((opp.get("capital_flow_gate") or {}).get("gate") or "")
        if ticker and gate in forbidden_gates:
            result.append(f"Do not chase {ticker} before confirmation.")
    for item in actions.get("action_items", []) or []:
        text = str(item.get("action") or "")
        if "Do not" in text:
            result.append(text)
    return _dedupe_text(result, limit=6)


def _playbook_regime_label(market_regime: dict[str, Any], style_rotation: dict[str, Any]) -> str:
    groups = (
        style_rotation.get("groups")
        if isinstance(style_rotation.get("groups"), dict)
        else {}
    )
    ai = groups.get("AI Growth") or {}
    strong = [
        name for name, row in groups.items()
        if isinstance(row, dict) and row.get("status") == "strong"
    ]
    if ai.get("status") == "weak":
        if strong:
            return f"AI Pullback / Rotation to {', '.join(strong[:2])}"
        return "AI Pullback"
    return str(market_regime.get("state") or "unknown").replace("_", " ").title()


def _rotation_summary(style_rotation: dict[str, Any]) -> list[dict[str, Any]]:
    groups = (
        style_rotation.get("groups")
        if isinstance(style_rotation.get("groups"), dict)
        else {}
    )
    summary = []
    for name, row in groups.items():
        if not isinstance(row, dict):
            continue
        summary.append({
            "style": name,
            "status": row.get("status", "unknown"),
            "change_pct": row.get("change_pct"),
            "relative_to_benchmark_pct": row.get("relative_to_benchmark_pct"),
            "position_size_multiplier": row.get("position_size_multiplier"),
        })
    return summary


def _cash_weight(risk_exposure_map: dict[str, Any]) -> float:
    for row in risk_exposure_map.get("buckets", []) or []:
        if row.get("bucket") == "Cash":
            return float(row.get("weight") or 0.0)
    return 0.0


def _dedupe_text(items: list[str], *, limit: int) -> list[str]:
    seen = set()
    result = []
    for item in items:
        cleaned = " ".join(str(item or "").split())
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        result.append(cleaned)
        if len(result) >= limit:
            break
    return result


def _fmt_pct(value: float | None) -> str:
    return "unknown" if value is None else f"{value:+.1%}"


def _float_or_default(value: Any, default: float) -> float:
    number = _float_or_none(value)
    return default if number is None else number


def _active_evidence_profile(
    *,
    ticker: str,
    catalyst_score: float,
    why_this_week: str,
    memory: dict[str, Any],
    trend: dict[str, Any],
    source: str,
    market_interpretation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    reasons: list[str] = []
    gaps: list[str] = []
    score = 0
    symbol = str(ticker or "").upper()
    why_text = str(why_this_week or "").strip().lower()
    memory_signal = memory.get("memory_signal", {}) if isinstance(memory, dict) else {}
    memory_stance = str(memory_signal.get("stance") or "no_memory")
    has_persisted_event = _has_persisted_recent_event(memory)
    interpretation = market_interpretation or {}
    events = _persisted_recent_events(memory)
    signal_profile = _predictive_signal_profile(events)
    directness = _thesis_directness(symbol, why_text, interpretation, events)
    confirmation = _confirmation_profile(interpretation)
    signal_score = float(signal_profile["predictive_signal_score"])
    directness_score = float(directness["score"])
    confirmation_score = float(confirmation["score"])

    if catalyst_score >= 55:
        score += 2
        reasons.append("catalyst or event language is present")
    elif catalyst_score >= 45:
        score += 1
        reasons.append("some setup language exists, but catalyst is not strong")
    else:
        gaps.append("no clear catalyst yet")

    if has_persisted_event:
        if signal_score >= 3.0:
            score += 3
            reasons.append(
                f"world model has high-predictive event context: {memory_stance}"
            )
        elif signal_score >= 1.2:
            score += 2
            reasons.append(
                f"world model has moderate event context: {memory_stance}"
            )
        else:
            score += 1
            reasons.append(
                f"world model has low-predictive event context: {memory_stance}"
            )
            gaps.append("recent events are generic or low materiality")
    elif memory_stance != "no_memory":
        score += 1
        reasons.append(f"world model has outcome/history context: {memory_stance}")
    else:
        gaps.append("world model has no recent memory")

    if trend.get("state") == "tailwind":
        score += 2
        reasons.append("1-2 week price trend is a tailwind")
    elif trend.get("state") == "mixed":
        score += 1
        reasons.append("trend is mixed but not broken")
    else:
        gaps.append("trend is not supportive")

    empty_thesis = why_text in {"", "no thesis available"}
    if not empty_thesis and "requires entry validation" not in why_text:
        score += 2
        reasons.append("candidate has a stated this-week thesis")
    elif source == "gem_scan" and not empty_thesis:
        score += 1
        reasons.append("momentum setup needs live validation")
    else:
        gaps.append("this-week thesis is missing or generic")

    if directness["label"] == "direct":
        score += 2
        reasons.append(str(directness["reason"]))
    elif directness["label"] == "adjacent":
        score += 1
        reasons.append(str(directness["reason"]))
    elif directness["label"] == "indirect":
        score -= 1
        gaps.append(str(directness["reason"]))
    else:
        gaps.append(str(directness["reason"]))

    if confirmation_score >= 2.0:
        score += 2
        reasons.append("price, flow, options, or consensus confirmation is present")
    elif confirmation_score >= 1.0:
        score += 1
        reasons.append("partial market confirmation is present")
    else:
        gaps.append("price/flow/options/consensus confirmation is missing")

    if interpretation:
        narrative_stage = str(interpretation.get("narrative_stage") or "")
        positioning = str(interpretation.get("positioning") or "")
        market_view = str(interpretation.get("market_view") or "")
        if narrative_stage in {"forming", "crowded_or_accelerating"}:
            score += 1
            reasons.append(f"Layer 2 narrative is {narrative_stage}")
        if market_view and "incomplete" not in market_view.lower():
            reasons.append(f"Layer 2 market view: {market_view}")
        for missing in interpretation.get("missing_probes") or []:
            gaps.append(f"Layer 2 missing {missing}")
    else:
        positioning = ""
        gaps.append("Layer 2 market interpretation is missing")

    if signal_profile["signal_quality"] == "generic_only":
        gaps.append("only low-predictive generic news is available")
    if (
        positioning == "bullish_attention"
        and not has_persisted_event
        and signal_score < 3.0
    ):
        gaps.append("attention-driven setup needs persisted event evidence before active deployment")
        score = min(score, 3)
    if directness["label"] == "indirect" and signal_score < 4.0 and confirmation_score < 2.0:
        gaps.append("indirect AI thesis needs stronger confirming evidence before capital")
        score = min(score, 3)
    if signal_score < 1.2 and confirmation_score < 1.0 and directness_score < 1.5:
        score = min(score, 3)

    if score >= 6:
        level = "strong"
    elif score >= 4:
        level = "developing"
    elif score >= 2:
        level = "thin_but_watchable"
    else:
        level = "thin"

    return {
        "evidence_level": level,
        "evidence_score": score,
        "predictive_signal_score": round(signal_score, 2),
        "signal_quality": signal_profile["signal_quality"],
        "high_signal_events": signal_profile["high_signal_events"],
        "low_signal_events": signal_profile["low_signal_events"],
        "thesis_directness": directness["label"],
        "thesis_directness_score": round(directness_score * 50.0, 1),  # 0→0, 0.4→20, 1.2→60, 2.0→100
        "thesis_directness_reason": directness["reason"],
        "confirmation_score": round(confirmation_score / 3.0 * 100.0, 1),  # normalize to 0-100
        "missing_confirmations": confirmation["missing_confirmations"],
        "core_reasoning": _core_reasoning(
            signal_quality=str(signal_profile["signal_quality"]),
            directness=directness,
            confirmation=confirmation,
        ),
        "dynamic_llm_allowed": True,
        "reasons": reasons,
        "gaps": gaps,
    }


def _has_persisted_recent_event(memory: dict[str, Any]) -> bool:
    if not isinstance(memory, dict):
        return False
    return any(
        bool(event.get("id") and event.get("as_of") and event.get("affected_tickers"))
        for event in memory.get("recent_events") or []
        if isinstance(event, dict)
    )


def _persisted_recent_events(memory: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(memory, dict):
        return []
    return [
        event for event in memory.get("recent_events") or []
        if isinstance(event, dict)
        and event.get("id")
        and event.get("as_of")
        and event.get("affected_tickers")
    ]


def _predictive_signal_profile(events: list[dict[str, Any]]) -> dict[str, Any]:
    weighted: list[tuple[float, dict[str, Any]]] = [
        (_event_predictive_weight(event), event) for event in events
    ]
    weighted.sort(key=lambda item: item[0], reverse=True)
    total = sum(weight for weight, _event in weighted[:3])
    high_events = [
        _event_signal_summary(event, weight)
        for weight, event in weighted
        if weight >= 2.0
    ][:3]
    low_events = [
        _event_signal_summary(event, weight)
        for weight, event in weighted
        if weight < 1.2
    ][:3]
    if not events:
        quality = "none"
    elif high_events and total >= 3.0:
        quality = "high_predictive"
    elif total >= 1.2:
        quality = "moderate"
    else:
        quality = "generic_only"
    return {
        "predictive_signal_score": round(total, 2),
        "signal_quality": quality,
        "high_signal_events": high_events,
        "low_signal_events": low_events,
    }


def _event_signal_summary(event: dict[str, Any], weight: float) -> dict[str, Any]:
    return {
        "id": event.get("id"),
        "event_type": event.get("event_type"),
        "materiality_tier": event.get("materiality_tier"),
        "market_channel": event.get("market_channel"),
        "confidence": event.get("confidence"),
        "signal_weight": round(weight, 2),
        "source_title": event.get("source_title") or event.get("title"),
    }


def _event_predictive_weight(event: dict[str, Any]) -> float:
    event_type = str(event.get("event_type") or "").lower()
    family = str(event.get("event_family") or "").lower()
    subtype = str(event.get("event_subtype") or "").lower()
    channel = str(event.get("market_channel") or "").lower()
    title = str(event.get("source_title") or event.get("title") or "").lower()
    text = " ".join([event_type, family, subtype, channel, title])
    if any(term in text for term in ("earnings", "guidance", "beat", "raise")):
        base = 3.0
    elif any(term in text for term in ("8-k", "sec", "filing", "form 4", "insider")):
        base = 2.7
    elif any(term in text for term in ("rates", "inflation", "fed", "macro")):
        base = 2.4
    elif any(term in text for term in ("capex", "backlog", "contract", "order")):
        base = 2.3
    elif any(term in text for term in ("flow", "options", "positioning")):
        base = 1.9
    elif any(term in text for term in ("analyst", "upgrade", "downgrade", "target")):
        base = 1.3
    elif any(term in text for term in ("valuation", "multiple")):
        base = 1.1
    elif any(term in text for term in ("product", "launch", "partnership")):
        base = 1.1
    elif any(term in text for term in ("general", "news", "media", "story")):
        base = 0.45
    else:
        base = 0.8

    confidence = str(event.get("confidence") or "").lower()
    confidence_multiplier = {
        "high": 1.2,
        "medium": 1.0,
        "med": 1.0,
        "low": 0.65,
    }.get(confidence, 0.9)
    tier = str(event.get("materiality_tier") or "").lower()
    tier_multiplier = {
        "tier1": 1.3,
        "tier2": 1.0,
        "tier3": 0.65,
    }.get(tier, 0.9)
    channel_multiplier = {
        "earnings": 1.2,
        "filing": 1.15,
        "flow": 1.15,
        "options": 1.15,
        "macro": 1.1,
        "price": 1.0,
        "news": 0.8,
    }.get(channel, 1.0)
    direction = str(event.get("direction") or "").lower()
    direction_multiplier = 0.85 if direction in {"neutral", "mixed"} else 1.0
    weighted = (
        base
        * confidence_multiplier
        * tier_multiplier
        * channel_multiplier
        * direction_multiplier
    )
    return round(min(4.5, weighted), 2)


def _thesis_directness(
    ticker: str,
    why_text: str,
    interpretation: dict[str, Any],
    events: list[dict[str, Any]],
) -> dict[str, Any]:
    symbol = str(ticker or "").upper()
    event_text = " ".join(
        str(event.get(key) or "")
        for event in events
        for key in (
            "event_type",
            "event_subtype",
            "money_type",
            "expected_mechanism",
            "source_title",
        )
    ).lower()
    narrative_text = " ".join(
        str(interpretation.get(key) or "")
        for key in ("narrative", "narrative_basis", "market_view", "expectation_basis")
    ).lower()
    text = " ".join([why_text, event_text, narrative_text])
    if symbol in _DIRECT_AI_INFRA_TICKERS or any(term in text for term in _DIRECT_AI_INFRA_TERMS):
        return {
            "label": "direct",
            "score": 2.0,
            "reason": "direct AI infrastructure beneficiary; thesis maps close to capex and demand.",
        }
    if symbol in _ADJACENT_AI_INFRA_TICKERS or any(term in text for term in _ADJACENT_AI_INFRA_TERMS):
        return {
            "label": "adjacent",
            "score": 1.2,
            "reason": "adjacent AI infrastructure beneficiary; needs confirmation before scaling.",
        }
    if symbol in _INDIRECT_AI_POWER_TICKERS or any(term in text for term in _INDIRECT_AI_INFRA_TERMS):
        return {
            "label": "indirect",
            "score": 0.4,
            "reason": "indirect AI read-through; profit chain is longer and needs stronger proof.",
        }
    return {
        "label": "unclear",
        "score": 0.0,
        "reason": "profit thesis directness is unclear.",
    }


def _confirmation_profile(interpretation: dict[str, Any]) -> dict[str, Any]:
    inputs = interpretation.get("inputs_used") if isinstance(interpretation, dict) else {}
    inputs = inputs if isinstance(inputs, dict) else {}
    score = 0.0
    missing: list[str] = []
    if inputs.get("has_price_reaction"):
        score += 1.0
    else:
        missing.append("price_reaction")
    if inputs.get("has_flow"):
        score += 1.0
    else:
        missing.append("capital_flow")
    if inputs.get("has_options"):
        score += 0.8
    else:
        missing.append("options_expected_move")
    if inputs.get("has_consensus"):
        score += 0.7
    else:
        missing.append("consensus_expectations")
    surprise = str(interpretation.get("surprise_profile") or "")
    if surprise in {"positive_fundamental_positive_price_reaction", "positive_reaction"}:
        score += 0.6
    positioning = str(interpretation.get("positioning") or "")
    if positioning in {"bullish", "bullish_attention"}:
        score += 0.4
    return {
        "score": round(min(3.0, score), 2),
        "missing_confirmations": missing,
    }


def _core_reasoning(
    *,
    signal_quality: str,
    directness: dict[str, Any],
    confirmation: dict[str, Any],
) -> list[str]:
    reasoning = [
        f"signal={signal_quality}",
        f"directness={directness.get('label')}",
    ]
    missing = confirmation.get("missing_confirmations") or []
    if missing:
        reasoning.append("missing=" + ",".join(str(item) for item in missing[:3]))
    else:
        reasoning.append("confirmation=complete")
    return reasoning


def _active_decision_from_evidence(score: float, evidence: dict[str, Any]) -> str:
    level = str(evidence.get("evidence_level") or "thin")
    if evidence.get("signal_quality") == "generic_only":
        return "watch_cash"
    if (
        evidence.get("thesis_directness") == "indirect"
        and float(evidence.get("predictive_signal_score") or 0.0) < 4.0
        and float(evidence.get("confirmation_score") or 0.0) < 2.0
    ):
        return "validate_entry" if score >= 55 else "watch_cash"
    if score >= 70 and level in {"strong", "developing"}:
        return "probe_entry"
    if score >= 55 and level in {"strong", "developing", "thin_but_watchable"}:
        return "validate_entry"
    if score >= 45 or level == "thin_but_watchable":
        return "watch_cash"
    return "observe_only"


def _active_sizing(
    *,
    amount: Any,
    evidence: dict[str, Any],
    cash_available: float | None,
) -> dict[str, Any]:
    requested = max(0.0, float(amount or 0.0))
    if cash_available is not None:
        requested = min(requested, max(0.0, float(cash_available)))
    level = str(evidence.get("evidence_level") or "thin")
    if evidence.get("signal_quality") == "generic_only":
        level = "thin_but_watchable"
    if (
        evidence.get("thesis_directness") == "indirect"
        and float(evidence.get("predictive_signal_score") or 0.0) < 4.0
        and float(evidence.get("confirmation_score") or 0.0) < 2.0
    ):
        level = "thin_but_watchable"

    if level == "strong":
        status = "scale_candidate"
        probe = round(min(requested * 0.35, 1_000.0), 2)
        max_amount = round(requested, 2)
        reason = ""
    elif level == "developing":
        status = "probe"
        probe = round(min(requested * 0.25, 750.0), 2)
        max_amount = round(requested, 2)
        reason = "Do not scale past probe size until live price/volume or fresh catalyst confirms."
    elif level == "thin_but_watchable":
        status = "validate_first"
        probe = round(min(requested * 0.10, 300.0), 2)
        max_amount = round(requested, 2)
        reason = "Evidence is thin; validate with live action or new information before deploying active capital."
    else:
        status = "observe"
        probe = 0.0
        max_amount = round(requested, 2)
        reason = "No clear thesis/catalyst yet; cash remains valid until the setup improves."

    return {
        "active_capital_status": status,
        "display_amount": probe if status in {"validate_first", "observe"} else max_amount,
        "probe_amount": probe,
        "max_active_amount": max_amount,
        "must_not_deploy_reason": reason,
    }


def _apply_portfolio_construction_target(opportunity: dict[str, Any]) -> dict[str, Any]:
    construction = (
        opportunity.get("portfolio_construction")
        if isinstance(opportunity.get("portfolio_construction"), dict)
        else {}
    )
    target = max(0.0, float(construction.get("target_amount") or 0.0))
    selected = bool(construction.get("selected"))
    if not construction:
        return opportunity
    updated = {**opportunity}
    if str(updated.get("active_capital_status") or "") not in {"probe", "scale_candidate"}:
        return updated
    if not selected or target <= 0.0:
        updated["amount"] = 0.0
        updated["probe_amount"] = 0.0
        return updated
    updated["amount"] = round(target, 2)
    updated["probe_amount"] = round(target, 2)
    return updated


def _infer_money_type(gem: dict[str, Any]) -> str:
    text = " ".join(str(gem.get(key, "")) for key in ("reason", "thesis", "quick_take")).lower()
    if any(term in text for term in ("earnings", "guidance", "contract", "approval", "launch")):
        return "event_catalyst"
    if any(term in text for term in ("upgrade", "target", "multiple", "valuation")):
        return "expectation_repair"
    if any(term in text for term in ("sector", "theme", "rotation")):
        return "sector_rotation"
    if any(term in text for term in ("growth", "revenue", "backlog")):
        return "upside_growth"
    return "trend_continuation"


def _get_price_for(ticker: str, portfolio: dict, allocation: dict) -> float | None:
    for pos in portfolio.get("positions", []):
        if str(pos.get("ticker", "")).upper() == ticker:
            return float(pos.get("current_price") or 0) or None
    # Fall back to amount / estimated_shares from buy_plan
    for row in allocation.get("buy_plan", []):
        if str(row.get("ticker", "")).upper() == ticker:
            shares = row.get("estimated_shares")
            amount = row.get("amount")
            if shares and amount and float(shares) > 0:
                return round(float(amount) / float(shares), 2)
    return None


def _build_world_model_action_items(
    ticker_world_states: dict,
    portfolio_world_state: Any | None = None,
) -> list[dict[str, Any]]:
    """Generate action items driven by world-model stage, not target-weight math.

    Each item includes stage, dominant_drivers, conflicting_drivers,
    portfolio_role, and holding_horizon so the consumer knows WHY the action
    was recommended.
    """
    from mypeice.agents.investment.state_models import TickerStage
    items: list[dict[str, Any]] = []

    for ticker, ts in ticker_world_states.items():
        stage = ts.stage
        drivers = ts.dominant_drivers
        conflicts = ts.conflicting_drivers
        role = ts.portfolio_role
        horizon = ts.holding_horizon
        drivers_str = ", ".join(drivers[:2]) or "no clear driver"
        conflicts_str = ", ".join(conflicts[:2]) or "none"

        if stage == TickerStage.ANTICIPATION:
            items.append({
                "priority": "high",
                "action": f"Consider adding {ticker} — pre-event setup active.",
                "ticker": ticker,
                "stage": stage.value,
                "reason": (
                    f"Stage: {stage.value}. Drivers: {drivers_str}. "
                    f"Conflicts: {conflicts_str}."
                ),
                "dominant_drivers": drivers,
                "conflicting_drivers": conflicts,
                "portfolio_role": role,
                "holding_horizon": horizon,
                "world_model_driven": True,
            })
        elif stage == TickerStage.CONFIRMATION:
            items.append({
                "priority": "high",
                "action": f"Consider adding {ticker} — catalyst confirmed.",
                "ticker": ticker,
                "stage": stage.value,
                "reason": (
                    f"Stage: {stage.value}. Drivers: {drivers_str}. "
                    f"Conflicts: {conflicts_str}."
                ),
                "dominant_drivers": drivers,
                "conflicting_drivers": conflicts,
                "portfolio_role": role,
                "holding_horizon": horizon,
                "world_model_driven": True,
            })
        elif stage == TickerStage.EXTENSION:
            items.append({
                "priority": "watch",
                "action": f"Do not chase {ticker} — already extended.",
                "ticker": ticker,
                "stage": stage.value,
                "reason": (
                    f"Stage: {stage.value} ({role} holding, {horizon}). "
                    f"Wait for constructive pullback."
                ),
                "dominant_drivers": drivers,
                "conflicting_drivers": conflicts,
                "portfolio_role": role,
                "holding_horizon": horizon,
                "world_model_driven": True,
            })
        elif stage == TickerStage.EXHAUSTION:
            items.append({
                "priority": "risk",
                "action": f"Consider trimming {ticker} — exhaustion stage.",
                "ticker": ticker,
                "stage": stage.value,
                "reason": (
                    f"Stage: {stage.value}. Large run-up detected. "
                    f"Drivers: {drivers_str}."
                ),
                "dominant_drivers": drivers,
                "conflicting_drivers": conflicts,
                "portfolio_role": role,
                "holding_horizon": horizon,
                "world_model_driven": True,
            })
        elif stage == TickerStage.REPAIR:
            items.append({
                "priority": "risk",
                "action": f"Hold only {ticker} — in repair mode.",
                "ticker": ticker,
                "stage": stage.value,
                "reason": (
                    f"Stage: {stage.value}. Conflicts: {conflicts_str}. "
                    f"Await trend recovery."
                ),
                "dominant_drivers": drivers,
                "conflicting_drivers": conflicts,
                "portfolio_role": role,
                "holding_horizon": horizon,
                "world_model_driven": True,
            })
        # TickerStage.NEUTRAL → no action item (hold is implicit)

    return items


_ENTRY_TIMING_VERDICT_MAP = {
    "wait_earnings": "watch",
    "watch_only": "watch",
    "avoid": "avoid",
    "avoid_more": "watch",
    "wait_pullback": "watch",
}

_ENTRY_TIMING_VERDICT_OVERRIDE = {
    "wait_earnings",
    "watch_only",
    "avoid",
    "avoid_more",
    "wait_pullback",
}


def _sync_analysis_verdicts(
    core_report: dict[str, Any],
    entry_timing_verdicts: dict[str, dict[str, Any]],
) -> None:
    """Back-propagate entry_timing decisions into LLM analysis candidates so the
    dashboard Verdict column matches what entry_timing actually decided."""
    for analysis_key in ("dynamic_main_analysis", "dynamic_sleeve_analysis"):
        analysis = core_report.get(analysis_key)
        if not isinstance(analysis, dict):
            continue
        for candidate in analysis.get("candidates") or []:
            ticker = str(candidate.get("ticker") or "").upper()
            et = entry_timing_verdicts.get(ticker)
            if not et:
                continue
            action = str(et.get("action") or "")
            if action not in _ENTRY_TIMING_VERDICT_OVERRIDE:
                continue
            mapped = _ENTRY_TIMING_VERDICT_MAP.get(action, "watch")
            candidate["verdict"] = mapped
            reasons = et.get("reasons") or []
            if reasons:
                candidate["reason"] = "; ".join(str(r) for r in reasons)


def _apply_entry_timing_overrides(
    allocation: dict[str, Any],
    verdicts: dict[str, dict[str, Any]],
) -> None:
    """Mutate allocation in-place: apply entry_timing entry_status to buy_plan + rows.

    entry_timing is the single source of truth for entry decisions.
    weekly_plan defers to it — never overrides it.
    """
    # Update allocation_rows
    for row in allocation.get("allocation_rows", []):
        ticker = str(row.get("ticker", "")).upper()
        verdict = verdicts.get(ticker)
        if verdict is None:
            continue
        et_status = verdict.get("entry_status")
        if et_status:
            row["entry_status"] = et_status
            row["entry_timing_action"] = verdict.get("action")
            row["entry_timing_reasons"] = verdict.get("reasons", [])
            row["days_to_earnings"] = verdict.get("days_to_earnings")

    # Remove tickers from buy_plan where entry_timing says watch_only
    buy_plan = allocation.get("buy_plan", [])
    kept = []
    for row in buy_plan:
        ticker = str(row.get("ticker", "")).upper()
        verdict = verdicts.get(ticker)
        if verdict is None:
            kept.append(row)
            continue
        et_status = verdict.get("entry_status", "buy_now")
        if et_status == "watch_only":
            row["entry_status"] = "watch_only"
            row["entry_timing_block_reason"] = verdict.get("entry_block_reason")
            row["entry_timing_reasons"] = verdict.get("reasons", [])
            # Move to excluded rather than silently dropping
            allocation.setdefault("excluded_from_buy_plan", []).append({
                "ticker": ticker,
                "reason": "; ".join(verdict.get("reasons", ["entry_timing: watch_only"])),
            })
        else:
            row["entry_status"] = et_status
            row["entry_timing_action"] = verdict.get("action")
            kept.append(row)
    allocation["buy_plan"] = kept


def _float_or_none(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _catalyst_score_from_interpretation(interp: dict[str, Any]) -> int:
    expectation = str(interp.get("expectation") or "").lower()
    positioning = str(interp.get("positioning") or "").lower()
    if positioning in {"bearish", "bearish_attention"}:
        return 20
    if expectation in {"high", "very_high", "extreme"} and positioning in {"bullish", "bullish_attention"}:
        return 75
    if expectation in {"elevated", "high", "very_high", "extreme"} or positioning in {"bullish", "bullish_attention"}:
        return 58
    if positioning == "neutral" or expectation in {"normal", "low"}:
        return 40
    return 45


def _setup_score_from_entry_timing(verdict: dict[str, Any]) -> int:
    action = str(verdict.get("action") or "").lower()
    if action == "buy_now":
        return 72
    if action in {"watch", "wait_pullback", "wait_earnings", "avoid_more"}:
        return 47
    return 62


def _date_days_ago(days: int) -> str:
    from datetime import timedelta

    return (datetime.now(timezone.utc).date() - timedelta(days=days)).isoformat()


def _dedupe(tickers: list[str], *, limit: int) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for ticker in tickers:
        symbol = ticker.strip().upper()
        if not symbol or symbol in seen:
            continue
        seen.add(symbol)
        result.append(symbol)
        if len(result) >= limit:
            break
    return result


def _filter_tech_alpha_universe(tickers: list[str], *, limit: int) -> list[str]:
    return _dedupe(
        [
            symbol
            for symbol in tickers
            if _is_tech_alpha_ticker(str(symbol or "").upper())
        ],
        limit=limit,
    )


def _is_tech_alpha_ticker(symbol: str) -> bool:
    clean = str(symbol or "").strip().upper()
    if not _looks_like_ticker(clean) or clean in TECH_ALPHA_EXCLUDED_TICKERS:
        return False
    allowed = set(CORE_ANCHOR_WEIGHTS) | set(DEFAULT_TARGET_WEIGHTS) | set(LARGE_CAP_POOL)
    for theme, tickers in THEME_TICKER_MAP.items():
        if theme in TECH_ALPHA_THEME_ALLOWLIST:
            allowed.update(str(ticker).upper() for ticker in tickers)
    allowed.update(
        ticker
        for source, affected in SOURCE_EVENT_READ_THROUGH.items()
        for ticker in [source, *affected]
    )
    allowed.update({
        "QQQ", "SMH", "SOXX", "ARKK",
        "APP", "RBRK", "CLS", "EQIX", "DDOG", "SOUN", "BBAI", "PATH", "GTLB", "SMAR",
        "ARM", "DELL", "HPE", "MRVL", "MU", "ANET", "TER", "ONTO", "LSCC", "MPWR",
        "ACHR", "JOBY", "AVAV", "KTOS", "AXON",
        "WULF", "IREN", "CIFR", "CLSK", "CORZ", "BTDR", "HIVE",
    })
    return clean in allowed or clean not in TECH_ALPHA_EXCLUDED_TICKERS


def _looks_like_ticker(symbol: str) -> bool:
    if symbol in _DYNAMIC_TICKER_BLOCKLIST:
        return False
    return symbol.isalpha() and 2 <= len(symbol) <= 5
