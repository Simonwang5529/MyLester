from __future__ import annotations

import logging
import os
import resource
import threading
import asyncio
import json
from collections import Counter
from dataclasses import asdict, is_dataclass
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

# Raise the per-process file-descriptor limit so concurrent yfinance SQLite
# connections and our own DB access don't collide under the default macOS 256 cap.
try:
    _soft, _hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (min(_hard, 4096), _hard))
except Exception:
    pass

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from v3.agents.data.chat import DataChatService
from v3.agents.investment import (
    AllocationService,
    DailyBriefService,
    ExperienceReplayService,
    EntryTimingService,
    GemBacktestService,
    LiveSignalJournalService,
    OptimizationService,
    PortfolioService,
    PriceService,
    RegimeRouterService,
    ReportService,
    ResearchService,
    SignalBacktestService,
    ValidationService,
    VerificationService,
    calculate_capital_gains_tax,
    calculate_dividend_tax,
    calculate_hypothetical,
    calculate_trade_pnl,
    generate_nra_tax_summary,
    project_future_value,
    project_to_goal,
)
from v3.agents.investment.factor_registry import (
    FactorRegistryStore,
)
from v3.agents.investment.alerts import AlertService
from v3.agents.investment.agent_advice_ledger import AgentAdviceLedger
from v3.agents.investment.agent_paper_account import AgentPaperAccount
from v3.agents.investment.alpha_discovery import AlphaDiscoveryService
from v3.agents.investment.alpha_radar import AlphaRadarService, build_intraday_universe
from v3.agents.investment.intraday_flow_context import build_intraday_flow_context
from v3.agents.investment.trade_plan import TradePlanGenerator
from v3.agents.investment.trading_desk import TradingDeskService
from v3.agents.investment.benchmark import BenchmarkService
from v3.agents.investment.broker_integration import BrokerIntegrationAgent
from v3.agents.investment.brokers.mock import MockBrokerClient
from v3.agents.investment.brokers.schwab import SchwabBrokerClient
from v3.agents.investment.chat import InvestmentChatService
from v3.agents.investment.discovery import (
    EMOTION_DYNAMIC_UNIVERSE,
    MarketDiscoveryService,
    SEED_UNIVERSE,
)
from v3.agents.investment.dynamic_core import DynamicCoreSelector
from v3.agents.investment.earnings_sympathy_mapper import EarningsSympathyMapper
from v3.agents.investment.earnings import EarningsService
from v3.agents.investment.emotion_hunter import EmotionHunterAgent
from v3.agents.investment.export import ExportService
from v3.agents.investment.market_story import MarketStoryService
from v3.agents.investment.market_memory import MarketMemoryService
from v3.agents.investment.market_interpretation_engine import MarketInterpretationEngine
from v3.agents.investment.market_positioning_analyzer import MarketPositioningAnalyzer
from v3.agents.investment.macro_event_engine import MacroEventEngine, MacroEventStore
from v3.agents.investment.research_evidence import (
    ResearchEvidenceStore,
    build_source_repair_report,
    build_finrobot_style_local_facts,
    build_research_evidence_bootstrap,
    build_research_evidence_snapshot,
    build_tradingagents_style_evidence,
    normalize_research_evidence_tickers,
)
from v3.agents.investment.layer2_data_sources import (
    AlphaVantageLayer2Provider,
    CompositeLayer2DataProvider,
    SchwabLayer2Provider,
)
from v3.agents.investment.world_model_store import WorldModelStore
from v3.agents.investment.world_model_collector import WorldModelCollector
from v3.agents.investment.world_model_context import WorldModelContextProvider
from v3.agents.investment.world_model_analysis_recorder import WorldModelAnalysisRecorder
from v3.agents.investment.stage_outcome_evaluator import StageOutcomeEvaluator
from v3.agents.investment.orchestrator import Orchestrator
from v3.agents.investment.event_compression import EventCompressionService
from v3.agents.investment.hypothesis_tracker import HypothesisTracker
from v3.agents.investment.hypothesis_evaluator import HypothesisEvaluator
from v3.agents.investment.scenarios import list_scenarios, run_scenario
from v3.agents.investment.snapshots import SnapshotService
from v3.agents.investment.trades import TradeService
from v3.agents.investment.weekly_plan import WeeklyPlanService
from v3.agents.investment.style_rotation import StyleRotationEngine
from v3.agents.investment.relative_strength import RelativeStrengthEngine
from v3.agents.investment.flow_intelligence import FlowIntelligenceEngine
from v3.agents.investment.sensors.price_sensor import PriceSensor
from v3.agents.investment.sensors.shared_probes import observe_price_and_flow
from v3.agents.investment.sensors.expectation_sensor import ExpectationSensor
from v3.agents.investment.sensors.portfolio_context_sensor import PortfolioContextSensor
from v3.agents.investment.sensors.event_sensor import EventSensor
from v3.agents.investment.sensors.macro_sensor import MacroSensor
from v3.agents.investment.world_model import WorldModel
from v3.agents.investment.decision_engine import DecisionEngine
from v3.agents.investment.dashboard_v2 import ARTIFACT_FILES, DashboardV2Builder
from v3.agents.investment.ai_synthesis import _call as call_ai_synthesis
from v3.agents.investment.lester_today_report import build_lester_today_report
from v3.agents.investment.lester_v2_compare import build_lester_v2_shadow_compare
from v3.agents.investment.lester_v2_v3_chain_audit import build_lester_v2_v3_chain_audit
from v3.agents.investment.lester_v2_v3_readiness_audit import build_lester_v2_v3_readiness_audit
from v3.agents.investment.phase91_review import build_phase91_review_bundle
from v3.agents.investment.interpreters.macro_interpreter import MacroInterpreter
from v3.agents.investment.interpreters.portfolio_interpreter import PortfolioInterpreter
from v3.agents.investment.event_collector import EventCollector
from v3.agents.investment.morning_trade_planner import MorningTradePlanner
from v3.agents.investment.candidate_universe_builder import CandidateUniverseBuilder
from v3.agents.investment.opportunity_grader import OpportunityGrader
from v3.agents.investment.opportunity_scorecard_store import OpportunityScorecardStore
from v3.agents.investment.opportunity_scorecard_service import (
    OpportunityScorecardRuntime,
    build_opportunity_scorecard,
)
from v3.agents.investment.security_classification import SecurityClassificationService
from v3.agents.investment.shadow_live.candidates import (
    PHASE12E_OLD_SATURATION_CAP_V2_SELECTOR,
    build_phase13_candidates,
)
from v3.agents.investment.shadow_live.daily_selector_artifact import (
    latest_live_daily_selector_artifact,
    write_live_daily_selector_artifact,
)
from v3.agents.investment.shadow_live.lester_engine_profile import (
    LESTER_ENGINE_BUYDAY_ENTRY_ENGINE,
    LESTER_ENGINE_TIME_STOP_DAYS,
    lester_engine_profile_payload,
    lester_execution_gate,
    lester_shadow_live_config,
)
from v3.agents.investment.shadow_live.quantstats_performance import (
    read_phase13_quantstats_summary,
)
from v3.agents.investment.shadow_live.pp_conditioned_summary import (
    summarize_pp_conditioned_challenger,
)
from v3.agents.investment.shadow_live.atr_proxy_summary import (
    summarize_atr_proxy_challenger,
)
from v3.agents.investment.shadow_live.candidate_forward_attribution import (
    read_candidate_forward_attribution,
)
from v3.agents.investment.shadow_live.schwab_market_data import SchwabMarketDataAdapter
from v3.agents.investment.universe_bridge import (
    UniverseBridgeInputs,
    build_current_universe,
    dynamic_bridge_tickers,
    load_current_universe,
    write_current_universe,
)
from v3.agents.investment.sec_fundamentals_adapter import SecFundamentalsAdapter
from v3.agents.investment.thesis_engine import ThesisEngine, ThesisStore
from v3.agents.investment.sentiment_harvester import SentimentHarvester
from v3.agents.investment.sentiment_log import SentimentSignalLog
from v3.agents.investment.sentiment_regime import MarketRegimeAgent
from v3.agents.investment.watchlist import SOURCE_EVENT_TICKERS, THEME_TICKER_MAP
from v3.agents.investment.shared_market_context import (
    apply_reasoning_lens,
    build_shared_market_context,
)
from v3.config_env import load_dotenv_if_present

load_dotenv_if_present()

app = FastAPI(title="MYPEICE Data Finder API", version="1.0.0")
logger = logging.getLogger(__name__)
_sync_analysis_lock = threading.Lock()
_sync_analysis_job_lock = threading.Lock()
_phase13_shadow_run_lock = threading.Lock()
_v3_tradingagents_run_lock = threading.Lock()
# What the lock is currently holding, so a refusal can say how long. A bare
# "already running" is indistinguishable from a run wedged on an upstream call
# that never returns: both answer instantly and both look healthy, and the lane
# would then be stopped until the process restarted with nothing to say so.
_v3_tradingagents_run_started: dict[str, Any] = {"at": None, "kind": None}


def _v3_lane_busy_result() -> dict[str, Any]:
    started = _v3_tradingagents_run_started.get("at")
    age = (datetime.now(timezone.utc) - started).total_seconds() if started else None
    out: dict[str, Any] = {
        "status": "overlap_blocked",
        "message": "A V3 TradingAgents lane snapshot is already running.",
        "running_kind": _v3_tradingagents_run_started.get("kind"),
        "running_since": started.isoformat() if started else None,
        "running_seconds": round(age, 1) if age is not None else None,
    }
    # A pass takes minutes, not tens of minutes. Past this the run is not slow,
    # it is wedged, and saying so is the difference between a visible fault and
    # a lane that has quietly stopped trading.
    if age is not None and age > V3_LANE_STUCK_AFTER_SECONDS:
        out["stuck_suspected"] = True
        out["message"] = (
            f"A V3 TradingAgents run has been holding the lane lock for "
            f"{age / 60:.0f} minutes, which is past the {V3_LANE_STUCK_AFTER_SECONDS / 60:.0f} "
            f"minute mark where a run is wedged rather than slow. The lane is not "
            f"running passes until it is cleared."
        )
    return out


# Three times the slowest healthy pass observed (a full committee compute).
V3_LANE_STUCK_AFTER_SECONDS = float(os.getenv("MYPEICE_V3_LANE_STUCK_AFTER_SECONDS", "2700"))
_sync_analysis_executor = ThreadPoolExecutor(max_workers=1)

_AI_INFRA_THEME_LABELS: dict[str, str] = {
    "ai_infrastructure": "AI Infrastructure",
    "semiconductors": "Semiconductors",
    "defense_aerospace": "Defense Aerospace",
    "space_satellite": "Space Satellite",
    "quantum": "Quantum",
    "energy_nuclear": "Energy Nuclear",
    "cloud_software": "Cloud Software",
    "health_biotech": "Health Biotech",
    "fintech_em": "Fintech EM",
    "cybersecurity": "Cybersecurity",
    "macro_risk": "Macro Risk",
    "geopolitics": "Geopolitics",
}

_AI_INFRA_TICKER_THEME_FAMILY: dict[str, str] = {}
for _theme_key, _tickers in THEME_TICKER_MAP.items():
    _theme_label = _AI_INFRA_THEME_LABELS.get(
        _theme_key,
        _theme_key.replace("_", " ").title(),
    )
    for _ticker in _tickers:
        _AI_INFRA_TICKER_THEME_FAMILY.setdefault(str(_ticker).upper(), _theme_label)
_sync_analysis_job: dict = {
    "job_id": None,
    "status": "idle",
    "started_at": None,
    "finished_at": None,
    "error": None,
    "result": None,
}
web_dir = Path(__file__).resolve().parents[1] / "web"


class NoStoreStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope: dict[str, Any]):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
        return response


app.mount(
    "/dashboard/static",
    NoStoreStaticFiles(directory=str(web_dir / "static")),
    name="dashboard-static",
)

data_chat_service = DataChatService()
price_service = PriceService()
style_rotation_engine = StyleRotationEngine(price_service)
rs_engine = RelativeStrengthEngine(price_service)
agent_advice_ledger = AgentAdviceLedger(price_provider=price_service)
agent_paper_account = AgentPaperAccount(price_provider=price_service)
portfolio_service = PortfolioService(price_provider=price_service)
research_service = ResearchService()
optimization_service = OptimizationService(price_provider=price_service)
allocation_service = AllocationService(
    price_service=price_service,
    optimization_service=optimization_service,
)
report_service = ReportService(
    portfolio_service=portfolio_service,
    price_service=price_service,
    research_service=research_service,
    allocation_service=allocation_service,
)
verification_service = VerificationService()
alert_service = AlertService()
trade_service = TradeService()
export_service = ExportService(
    portfolio_service=portfolio_service,
    trade_service=trade_service,
)
snapshot_service = SnapshotService(portfolio_service=portfolio_service)
benchmark_service = BenchmarkService(price_provider=price_service)
earnings_service = EarningsService()
_world_model = WorldModel()
_decision_engine = DecisionEngine()
_morning_planner = MorningTradePlanner()
entry_timing_service = EntryTimingService(
    portfolio_service=portfolio_service,
    price_service=price_service,
    allocation_service=allocation_service,
    earnings_service=earnings_service,
)


def _earnings_take_for_ticker(
    ticker: str,
    expectation_data: dict | None = None,
    event_data: dict | None = None,
) -> dict | None:
    expectation_data = expectation_data or {}
    event_data = event_data or {}
    should_fetch = bool(
        expectation_data.get("post_earnings_drift_window")
        or _has_readable_earnings_event(event_data)
    )
    if not should_fetch:
        return None
    try:
        brief = research_service.build_earnings_intelligence(
            ticker,
            market_context={"expectation": expectation_data},
        )
    except Exception:
        return {
            "coverage_level": "limited",
            "net_assessment": "unclear",
            "market_lens": "research unavailable",
            "positives": [],
            "negatives": [],
            "watch_items": ["Could not refresh earnings research for this ticker."],
        }
    return brief.get("earnings_take")


def _has_readable_earnings_event(event_data: dict) -> bool:
    for event in event_data.get("active_events", []):
        event_type = str(event.get("event_type") or "").lower()
        summary = f"{event.get('title', '')} {event.get('summary', '')}".lower()
        if event_type == "earnings" or any(
            token in summary for token in ("earnings", "guidance", "revenue", "eps", "quarterly results")
        ):
            return True
    return False


def _apply_earnings_overlay(rec_payload: dict, earnings_take: dict | None) -> dict:
    if not earnings_take:
        return rec_payload
    bias = earnings_take.get("decision_bias")
    assessment = earnings_take.get("net_assessment")
    action = rec_payload.get("action")
    payload = dict(rec_payload)
    if bias == "trim" and action in {"add", "add_small", "wait_confirmation", "hold", "hold_watch"}:
        payload["action"] = "trim" if action in {"hold", "hold_watch"} else "wait_confirmation"
        payload["decision_reason"] = (
            f"{payload.get('decision_reason', '')} Earnings overlay: "
            f"{earnings_take.get('market_lens', 'earnings quality requires caution')}"
        ).strip()
        payload["earnings_overlay_applied"] = True
    elif bias == "wait" and action in {"add", "add_small"}:
        payload["action"] = "wait_confirmation"
        payload["decision_reason"] = (
            f"{payload.get('decision_reason', '')} Earnings overlay: wait for confirmation."
        ).strip()
        payload["earnings_overlay_applied"] = True
    else:
        payload["earnings_overlay_applied"] = False
    if assessment:
        payload["drivers_used"] = [*payload.get("drivers_used", []), f"earnings_{assessment}"]
    return payload

# Broker integration — account and market-data credentials are intentionally split.
_schwab_client = SchwabBrokerClient(profile="account")
_schwab_market_data_client = SchwabBrokerClient(profile="market_data")


def _schwab_live_quote(symbol: str) -> dict | None:
    """Return Schwab live/pre-market quote data for price-sensitive paths."""
    ticker = symbol.upper().strip()
    if not ticker:
        return None
    return _schwab_live_quotes([ticker]).get(ticker)


def _schwab_live_quotes(symbols: list[str]) -> dict[str, dict]:
    """Return Schwab live/pre-market quote snapshots keyed by ticker."""
    tickers = [
        str(symbol or "").upper().strip()
        for symbol in symbols
        if str(symbol or "").strip()
    ]
    tickers = list(dict.fromkeys(tickers))
    if not tickers:
        return {}
    results: dict[str, dict] = {}
    chunk_size = 50
    for idx in range(0, len(tickers), chunk_size):
        chunk = tickers[idx:idx + chunk_size]
        rows = _schwab_market_data_client.market_data_request(
            "GET",
            "/quotes",
            params={"symbols": ",".join(chunk), "fields": "quote,reference,regular"},
        )
        if not isinstance(rows, dict):
            continue
        for ticker in chunk:
            parsed = _parse_schwab_quote(ticker, rows.get(ticker) or rows.get(ticker.upper()))
            if parsed:
                results[ticker] = parsed
    return results


def _parse_schwab_quote(ticker: str, payload: object) -> dict | None:
    if not isinstance(payload, dict):
        return None
    quote = payload.get("quote") or {}
    regular = payload.get("regular") or {}
    if not isinstance(quote, dict):
        return None
    symbol = ticker.upper().strip()

    mark = _api_float_or_none(quote.get("mark"))
    last = _api_float_or_none(quote.get("lastPrice"))
    bid = _api_float_or_none(quote.get("bidPrice"))
    ask = _api_float_or_none(quote.get("askPrice"))
    price = mark or last
    if price is None and bid is not None and ask is not None:
        price = (bid + ask) / 2.0
    if price is None or price <= 0:
        return None

    quote_time = _schwab_epoch_ms_to_iso(_api_float_or_none(quote.get("quoteTime")))
    trade_time = _schwab_epoch_ms_to_iso(_api_float_or_none(quote.get("tradeTime")))
    regular_trade_time = (
        _schwab_epoch_ms_to_iso(_api_float_or_none(regular.get("regularMarketTradeTime")))
        if isinstance(regular, dict) else None
    )
    return {
        "ticker": symbol,
        "price": round(price, 4),
        "current_price": round(price, 4),
        "change_pct": _api_float_or_none(quote.get("netPercentChange")),
        "change": _api_float_or_none(quote.get("netChange")),
        "volume": _api_int_or_none(quote.get("totalVolume")),
        "timestamp": (
            quote_time
            or trade_time
            or regular_trade_time
            or datetime.now(timezone.utc).isoformat()
        ),
        "quote_time": quote_time,
        "trade_time": trade_time,
        "regular_market_time": regular_trade_time,
        "source": "schwab_market_data",
        "session_price_source": "extended_or_realtime_quote",
        "bid": bid,
        "ask": ask,
        "mark": mark,
        "last": last,
        "previous_close": _api_float_or_none(quote.get("closePrice")),
        "open_price": _api_float_or_none(quote.get("openPrice")) or None,
        "high": _api_float_or_none(quote.get("highPrice")) or None,
        "low": _api_float_or_none(quote.get("lowPrice")) or None,
        "security_status": quote.get("securityStatus"),
        "regular_market_last_price": (
            _api_float_or_none(regular.get("regularMarketLastPrice"))
            if isinstance(regular, dict) else None
        ),
        "regular_market_change_pct": (
            _api_float_or_none(regular.get("regularMarketPercentChange"))
            if isinstance(regular, dict) else None
        ),
    }


def _api_float_or_none(value: object) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _api_int_or_none(value: object) -> int | None:
    try:
        if value is None:
            return None
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _schwab_epoch_ms_to_iso(value: float | None) -> str | None:
    if value is None or value <= 0:
        return None
    return datetime.fromtimestamp(value / 1000.0, tz=timezone.utc).isoformat()


price_service.live_quote_provider = _schwab_live_quote
price_service.live_quotes_provider = _schwab_live_quotes

_broker_client = (
    _schwab_client
    if os.getenv("SCHWAB_USE_REAL", "").lower() in {"1", "true", "yes"}
    and _schwab_client.is_configured()
    else MockBrokerClient()
)
broker_agent = BrokerIntegrationAgent(
    client=_broker_client,
    portfolio_service=portfolio_service,
)
trading_desk_service = TradingDeskService(
    portfolio_service=portfolio_service,
    broker_agent=broker_agent,
    price_service=price_service,
)
daily_brief_service = DailyBriefService(store=portfolio_service.store)
signal_backtest_service = SignalBacktestService(
    store=portfolio_service.store,
    price_provider=price_service,
)
gem_backtest_service = GemBacktestService(price_provider=price_service)
from v3.agents.investment.small_cap_research import SmallCapResearchService
small_cap_research_service = SmallCapResearchService(gem_service=gem_backtest_service)
live_signal_journal_service = LiveSignalJournalService(
    store=portfolio_service.store,
    price_provider=price_service,
    gem_service=gem_backtest_service,
)
dynamic_core_selector = DynamicCoreSelector(store=portfolio_service.store)
market_discovery_service = MarketDiscoveryService()
experience_replay_service = ExperienceReplayService(
    store=portfolio_service.store,
    price_provider=price_service,
)
regime_router_service = RegimeRouterService(store=portfolio_service.store)
macro_event_engine = MacroEventEngine(
    store=MacroEventStore(store=portfolio_service.store),
)
market_positioning_analyzer = MarketPositioningAnalyzer()
_factor_registry_store = FactorRegistryStore()
weekly_plan_service = WeeklyPlanService(
    portfolio_service=portfolio_service,
    allocation_service=allocation_service,
    price_service=price_service,
    broker_agent=broker_agent,
    gem_service=gem_backtest_service,
    dynamic_core_selector=dynamic_core_selector,
    discovery_service=market_discovery_service,
    small_cap_service=small_cap_research_service,
    entry_timing_service=entry_timing_service,
    style_rotation_engine=style_rotation_engine,
    rs_engine=rs_engine,
    experience_replay_service=experience_replay_service,
    factor_registry_store=_factor_registry_store,
    regime_router_service=regime_router_service,
)
validation_service = ValidationService()
alpha_discovery_service = AlphaDiscoveryService()
alpha_radar_service = AlphaRadarService(live_quote_provider=_schwab_live_quotes)
_universe_builder = CandidateUniverseBuilder()
_opportunity_grader = OpportunityGrader()
_scorecard_store = OpportunityScorecardStore()
_security_classifier = SecurityClassificationService()
trade_plan_generator = TradePlanGenerator()
earnings_sympathy_mapper = EarningsSympathyMapper()
_MARKET_MOVING_EARNINGS_SOURCES = SOURCE_EVENT_TICKERS
_MARKET_MOVING_EARNINGS_SOURCE_SET = set(SOURCE_EVENT_TICKERS)
market_memory_service = MarketMemoryService(store=portfolio_service.store)
_wm_store = WorldModelStore(store=portfolio_service.store)
_hypothesis_tracker = HypothesisTracker()
_compression_service = EventCompressionService(
    wm_store=_wm_store,
    hypothesis_tracker=_hypothesis_tracker,
)
_hypothesis_evaluator = HypothesisEvaluator(
    tracker=_hypothesis_tracker,
    price_service=price_service,
)
_wm_context_provider = WorldModelContextProvider(_wm_store)
_wm_analysis_recorder = WorldModelAnalysisRecorder(_wm_store)
_sec_fundamentals_adapter = SecFundamentalsAdapter(store=portfolio_service.store)
_thesis_store = ThesisStore()
_thesis_engine = ThesisEngine(
    world_model_context_provider=_wm_context_provider,
    fundamentals_adapter=_sec_fundamentals_adapter,
    store=_thesis_store,
)


def _research_dashboard_report_payload() -> dict:
    """Shared loader for the legacy research aggregation endpoint and Dashboard V2."""
    return {
        "factor_health": _build_factor_health(),
        "alpha_validation": _build_alpha_validation(),
        "composite_health": _build_composite_health(),
        "regime_health": _build_regime_health(),
        "universe_theme_health": _build_universe_theme_health(),
    }


_dashboard_v2_builder: DashboardV2Builder | None = None


def get_dashboard_v2_builder() -> DashboardV2Builder:
    global _dashboard_v2_builder
    if _dashboard_v2_builder is None:
        _dashboard_v2_builder = DashboardV2Builder(
            portfolio_service=portfolio_service,
            broker_agent=broker_agent,
            price_service=price_service,
            scorecard_loader=lambda: _build_opportunity_scorecard_sync(None, False),
            factor_registry_store=_factor_registry_store,
            advice_ledger=agent_advice_ledger,
            validation_service=validation_service,
            research_report_loader=_research_dashboard_report_payload,
            market_rotation_loader=style_rotation_engine.analyze,
            world_model_store=_wm_store,
            market_story_loader=market_story_service.latest,
            macro_events_loader=lambda: earnings_service.upcoming_macro_events(days_ahead=30),
            market_positioning_loader=market_positioning_analyzer.analyze,
        )
    return _dashboard_v2_builder
_layer2_data_provider = CompositeLayer2DataProvider(
    [
        SchwabLayer2Provider(_schwab_market_data_client),
        AlphaVantageLayer2Provider(),
    ]
)
flow_intelligence_engine = FlowIntelligenceEngine(
    price_service,
    intraday_provider=_layer2_data_provider,
    world_model_context_provider=_wm_context_provider,
)
market_interpretation_engine = MarketInterpretationEngine(
    _wm_store,
    data_provider=_layer2_data_provider,
)
market_story_service = MarketStoryService(interpretation_engine=market_interpretation_engine, wm_store=_wm_store)
weekly_plan_service.world_model_context_provider = _wm_context_provider
weekly_plan_service.market_interpretation_provider = market_interpretation_engine
weekly_plan_service._wm_store = _wm_store
weekly_plan_service.intraday_data_provider = _layer2_data_provider
trading_desk_service.set_world_model_context_provider(_wm_context_provider)
entry_timing_service._wm_store = _wm_store
_wm_collector = WorldModelCollector(
    wm_store=_wm_store,
    portfolio_service=portfolio_service,
    event_collector=EventCollector(),
)
_wm_evaluator = StageOutcomeEvaluator(
    wm_store=_wm_store,
    price_service=price_service,
    world_model=_world_model,
)
emotion_hunter_agent = EmotionHunterAgent(price_service=price_service, research_service=research_service)
_td_watchlist: list[str] = []


def _portfolio_tickers() -> list[str]:
    try:
        return [str(row.get("ticker", "")).upper() for row in portfolio_service.get_positions()]
    except Exception:
        return []


def _trade_plan_market_snapshot(ticker: str) -> dict[str, float | None]:
    quote = price_service.get_current_price(ticker)
    current = float(quote["price"])
    change_pct = float(quote.get("change_pct") or 0)
    day_high = _float_or_none(quote.get("high"))
    day_low = _float_or_none(quote.get("low"))
    volume_ratio = 1.0
    volume = quote.get("volume")
    avg_volume = quote.get("avg_volume_20d")
    if volume and avg_volume:
        volume_ratio = float(volume) / float(avg_volume)

    bars = _layer2_data_provider.intraday_bars(ticker, frequency=5)
    if bars:
        highs = [_float_or_none(bar.get("high")) for bar in bars]
        lows = [_float_or_none(bar.get("low")) for bar in bars]
        opens = [_float_or_none(bar.get("open")) for bar in bars]
        valid_highs = [value for value in highs if value is not None]
        valid_lows = [value for value in lows if value is not None]
        if valid_highs:
            day_high = max(valid_highs)
        if valid_lows:
            day_low = min(valid_lows)
        first_open = next((value for value in opens if value is not None), None)
        if first_open:
            change_pct = (current - first_open) / first_open * 100
        bar_volumes = [int(bar.get("volume") or 0) for bar in bars]
        if bar_volumes and avg_volume:
            volume_ratio = sum(bar_volumes) / float(avg_volume)

    return {
        "current": current,
        "change_pct": change_pct,
        "volume_ratio": volume_ratio,
        "day_high": day_high,
        "day_low": day_low,
    }


def _float_or_none(value: object) -> float | None:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


class _CachedEventCollector:
    def __init__(self, events: list[dict]) -> None:
        self._events = events

    def collect_all(self) -> list[dict]:
        return self._events


def _collect_ticker_events_light(tickers: list[str]) -> list[dict]:
    """Fast portfolio-only news scan for dashboard widgets.

    The full EventCollector is intentionally broad and belongs in Market Story.
    Command-center widgets need a fast, ticker-scoped event snapshot.
    """
    if not tickers:
        return []

    def _fetch(ticker: str) -> list[dict]:
        collector = EventCollector(
            core_tickers=[],
            watchlist_tickers=[],
            timeout_seconds=3.0,
            days_back=2,
            max_per_source=3,
        )
        items = collector.collect_ticker_news(ticker)
        for item in items:
            item["primary_ticker"] = ticker
            item["affected_tickers"] = [ticker]
            item["collection_source"] = "ticker_rss_light"
        return items

    events: list[dict] = []
    workers = max(1, min(len(tickers), 8))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for batch in pool.map(_fetch, tickers):
            events.extend(batch)
    return events


def _pre_market_earnings_universe(portfolio_tickers: list[str]) -> list[str]:
    """Portfolio tickers plus market-moving earnings sources with sympathy maps."""
    seen: set[str] = set()
    result: list[str] = []
    for ticker in [*portfolio_tickers, *_MARKET_MOVING_EARNINGS_SOURCES]:
        symbol = str(ticker or "").upper().strip()
        if symbol and symbol not in seen:
            seen.add(symbol)
            result.append(symbol)
    return result


def _event_text(event_data: dict) -> str:
    parts: list[str] = []
    for event in event_data.get("active_events", [])[:5]:
        parts.append(str(event.get("title") or ""))
        parts.append(str(event.get("summary") or ""))
    return " ".join(parts)


def _rank_earnings_focus(rows: list[dict]) -> list[dict]:
    phase_rank = {
        "source_earnings_event": 0,
        "post_event_drift": 1,
        "readable_earnings_event": 2,
    }
    return sorted(
        rows,
        key=lambda row: (
            phase_rank.get(str(row.get("phase") or ""), 9),
            str(row.get("ticker") or ""),
        ),
    )

# LLM Orchestrator — requires ANTHROPIC_API_KEY or OPENAI_API_KEY in .env
_orch_model = os.getenv("ORCHESTRATOR_MODEL", "claude-haiku-4-5-20251001")
orchestrator = Orchestrator(
    services={
        "price_service": price_service,
        "portfolio_service": portfolio_service,
        "research_service": research_service,
        "allocation_service": allocation_service,
        "alert_service": alert_service,
        "trade_service": trade_service,
        "earnings_service": earnings_service,
    },
    model=_orch_model,
    trace_store=portfolio_service.store,
)

investment_chat_service = InvestmentChatService(
    portfolio_service=portfolio_service,
    price_service=price_service,
    research_service=research_service,
    allocation_service=allocation_service,
)


class DataChatRequest(BaseModel):
    message: str


class InvestmentChatRequest(BaseModel):
    message: str


class PositionRequest(BaseModel):
    ticker: str
    shares: float
    avg_cost: float
    buy_date: str
    sector: str = "Tech"
    position_type: str = "stock"
    notes: str = ""


class TradePnlRequest(BaseModel):
    ticker: str
    buy_price: float
    sell_price: float
    shares: float
    holding_days: int


class HypotheticalRequest(BaseModel):
    ticker: str
    buy_date: str
    amount_usd: float


class CapitalGainsTaxRequest(BaseModel):
    gains: float
    holding_days: int
    nationality: str = "China"
    days_present_in_us_tax_year: int | None = None


class DividendTaxRequest(BaseModel):
    dividend_amount: float
    nationality: str = "China"


class ProjectionRequest(BaseModel):
    initial: float
    monthly_contribution: float
    annual_return: float
    years: int


class GoalProjectionRequest(BaseModel):
    current_value: float
    target_value: float = 200000
    years_remaining: int = 10
    monthly_contribution: float = 500
    assumed_annual_return: float = 0.12


class NraTaxSummaryRequest(BaseModel):
    realized_gains: float = 0
    qualified_or_ordinary_dividends: float = 0
    nationality: str = "China"
    days_present_in_us_tax_year: int | None = None


class InvestmentReportRequest(BaseModel):
    monthly_budget: float = 0
    monthly_target_return: float = 0.015  # 1.5%/month ≈ 19.6% annualised (was 10%)
    hidden_gem_limit: int = 5


class ResearchEvidenceBootstrapRequest(BaseModel):
    tickers: list[str]
    as_of: str | None = None


class VerificationSourceRequest(BaseModel):
    title: str = ""
    source: str = ""
    url: str = ""
    published_at: str | None = None
    summary: str = ""
    source_type: str = ""
    sentiment: str = "neutral"


class VerificationRequest(BaseModel):
    claim: str
    ticker: str | None = None
    sources: list[VerificationSourceRequest]


class DailyBriefRequest(BaseModel):
    budget: float = 0
    top_n: int = 5
    refresh_prices: bool = True


class MarketStoryRequest(BaseModel):
    refresh: bool = False
    portfolio_summary: dict | None = None
    daily_brief: dict | None = None
    pre_market_brief: dict | None = None
    morning_trade_board: dict | None = None
    decision_board: dict | None = None


class EntryTimingRequest(BaseModel):
    cash_available: float = 0
    refresh_prices: bool = True
    lookback_days: int = 90


class BrokerSyncAnalyzeRequest(BaseModel):
    refresh_prices: bool = True
    reconcile_broker: bool = True
    gem_top_n: int = 3
    lookback_days: int = 90
    ranking_mode: str = "NEXTGEN"


class DailyPlanRequest(BaseModel):
    budget: float | None = None
    refresh_prices: bool = False
    sync_broker: bool = False
    reconcile_broker: bool = False
    gem_top_n: int = 3
    fast_mode: bool = True
    ranking_mode: str = "NEXTGEN"


class WeeklyPlanRequest(DailyPlanRequest):
    pass


class ExperienceReplayProbeRequest(BaseModel):
    regime: str | None = None
    rotation_alignment: bool = False
    extension_score: float | None = None
    sector_flow: float | None = None
    relative_strength: float | None = None
    min_sample_size: int = 5


class MacroEventInterpretRequest(BaseModel):
    event_type: str
    actual_value: float
    consensus_value: float
    previous_value: float
    released_at: str | None = None


class MacroEventReactionsRequest(BaseModel):
    reactions: dict[str, dict[str, float]]
    benchmark_reactions: dict[str, float] | None = None


class SignalBacktestRequest(BaseModel):
    benchmark: str = "QQQ"
    min_confidence: float = 0.0
    start_date: str | None = None
    end_date: str | None = None


class LiveSignalCaptureRequest(BaseModel):
    top_n: int = 5
    lookback_days: int = 126
    context_limit: int = 8
    exclude_owned: bool = True


class LiveSignalOutcomeRequest(BaseModel):
    benchmark: str = "QQQ"


class AgentAdviceOutcomeRequest(BaseModel):
    benchmark: str = "QQQ"


class ThesisBatchRequest(BaseModel):
    tickers: list[str] = []
    as_of: str | None = None
    persist: bool = True
    refresh_scorecard: bool = False


class AgentPaperAccountRequest(BaseModel):
    benchmark: str = "QQQ"


class GemBacktestRequest(BaseModel):
    universe: list[str] | None = None
    start_date: str | None = None
    end_date: str | None = None
    lookback_days: int = 126
    hold_days: int = 30
    rebalance_days: int = 30
    top_k: int = 3
    budget: float = 10000
    benchmark: str = "QQQ"
    min_history_points: int = 45
    # Risk controls (all optional)
    stop_loss_pct: float | None = None
    position_sizing: str = "equal"
    max_position_weight: float = 1.0
    max_consecutive_picks: int | None = None
    transaction_cost_bps: float = 0.0
    slippage_bps: float = 0.0
    exit_engine_enabled: bool = False
    exit_engine_config: dict[str, Any] | None = None


class GemBacktestScenariosRequest(BaseModel):
    universe: list[str] | None = None
    start_date: str | None = None
    end_date: str | None = None
    lookback_days: int = 126
    hold_days: int = 30
    rebalance_days: int = 30
    top_k: int = 3
    budget: float = 10000
    benchmark: str = "QQQ"
    min_history_points: int = 45


# ── Research Dashboard Report ─────────────────────────────────────────────────

_REPO_ROOT = Path(__file__).resolve().parents[3]
_CURRENT_UNIVERSE_PATH = _REPO_ROOT / "runtime" / "universe" / "current_universe.json"

def _load_report(filename: str) -> Any:
    """Load a JSON report from the project root, returning None if absent."""
    path = _REPO_ROOT / filename
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return None


def _build_factor_health() -> dict:
    raw = _load_report("factor_activation_report.json")
    if raw is None:
        return {"available": False}
    target_factors = [
        "thesis_directness_score",
        "confirmation_score",
        "profit_quality_score",
        "upside_quality",
        "catalyst_quality",
        "failure_memory_score",
    ]
    baseline = raw.get("legacy_baseline", {})
    factors: dict[str, Any] = {}
    for f in target_factors:
        stats = baseline.get(f)
        if stats is None:
            factors[f] = None
            continue
        is_constant = stats.get("is_constant", False)
        std = stats.get("std", 0.0)
        factors[f] = {
            "mean": stats.get("mean"),
            "std": std,
            "p10": stats.get("p10"),
            "p50": stats.get("p50"),
            "p90": stats.get("p90"),
            "activation_rate": 0.0 if is_constant else (1.0 if std and std > 1.0 else 0.5),
            "default_rate": 1.0 if is_constant else 0.0,
            "is_dead": is_constant or (std is not None and std < 0.5),
            "is_flat": std is not None and 0.0 < std < 1.0,
        }
    return {"available": True, "factors": factors, "source": "factor_activation_report.json"}


def _build_alpha_validation() -> dict:
    current_raw = _load_report("null_shuffle_report.json")
    minimal_raw = _load_report("minimal_composite_report.json")
    windows = ["6m", "12m", "24m"]
    result: dict[str, Any] = {"available": bool(current_raw or minimal_raw), "windows": {}}
    for w in windows:
        entry: dict[str, Any] = {"window": w}
        if current_raw and w in current_raw:
            nm = current_raw[w].get("null_model", {})
            entry["current_composite"] = {
                "strategy_alpha": nm.get("observed_mean"),
                "null_mean": nm.get("null_mean"),
                "null_std": nm.get("null_std"),
                "z_score": nm.get("z_score"),
                "percentile": nm.get("percentile"),
                "pass_75th_gate": nm.get("passes_75th_gate", False),
                "n_trades": nm.get("n_trades"),
            }
        else:
            entry["current_composite"] = None
        if minimal_raw and w in minimal_raw:
            nm = minimal_raw[w].get("null_model", {})
            entry["minimal_composite"] = {
                "strategy_alpha": nm.get("observed_mean"),
                "null_mean": nm.get("null_mean"),
                "null_std": nm.get("null_std"),
                "z_score": nm.get("z_score"),
                "percentile": nm.get("percentile"),
                "pass_75th_gate": nm.get("passes_75th_gate", False),
                "n_trades": nm.get("n_trades"),
            }
        else:
            entry["minimal_composite"] = None
        result["windows"][w] = entry
    result["source"] = ["null_shuffle_report.json", "minimal_composite_report.json"]
    return result


def _build_composite_health() -> dict:
    attr_raw = _load_report("signal_attribution_report.json")
    minimal_raw = _load_report("minimal_composite_report.json")
    if attr_raw is None:
        return {"available": False}
    signal_ic: dict[str, float | None] = {}
    strong_signals = {"capital_flow", "market_structure", "thesis", "regime"}
    for row in attr_raw.get("results_sorted_by_ic", []):
        sig = row.get("signal", "")
        if sig in strong_signals:
            signal_ic[sig] = row.get("ic_pearson")
    current_ic: float | None = None
    minimal_ic: float | None = None
    if minimal_raw and "24m" in minimal_raw:
        ic_block = minimal_raw["24m"].get("ic", {})
        current_ic = ic_block.get("baseline_composite_ic")
        minimal_ic = ic_block.get("ic_pearson")
    strong_ics = [v for v in signal_ic.values() if v is not None]
    current_below_n = sum(1 for ic in strong_ics if current_ic is not None and current_ic < ic)
    minimal_delta = (
        round(minimal_ic - current_ic, 5)
        if minimal_ic is not None and current_ic is not None
        else None
    )
    return {
        "available": True,
        "signal_ics": signal_ic,
        "current_composite_ic": current_ic,
        "minimal_composite_ic": minimal_ic,
        "current_vs_best_signal_delta": (
            round(current_ic - max(strong_ics), 5)
            if current_ic is not None and strong_ics
            else None
        ),
        "minimal_vs_current_delta": minimal_delta,
        "current_below_signal_count": current_below_n,
        "warning_dilution": current_below_n >= 2,
        "candidate_mainline": minimal_delta is not None and minimal_delta > 0.02,
        "source": ["signal_attribution_report.json", "minimal_composite_report.json"],
    }


def _build_regime_health() -> dict:
    bucket_raw = _load_report("regime_bucket_report.json")
    minimal_regime_raw = _load_report("minimal_vs_current_regime_report.json")
    if bucket_raw is None:
        return {"available": False}
    bucket_map: dict[str, dict] = {}
    for b in (bucket_raw if isinstance(bucket_raw, list) else []):
        name = b.get("bucket", "")
        bucket_map[name] = {
            "trade_count": b.get("trade_count"),
            "mean_alpha": b.get("mean_alpha"),
            "win_rate": b.get("win_rate"),
            "null_mean": b.get("null_mean"),
            "current_percentile": round(b.get("percentile", 0) * 100),
            "date_range": b.get("date_range"),
        }
    if minimal_regime_raw and isinstance(minimal_regime_raw, list):
        for b in minimal_regime_raw:
            name = b.get("bucket", "")
            if name in bucket_map:
                mc = b.get("minimal_composite", {})
                bucket_map[name]["minimal_percentile"] = round(
                    (mc.get("null_percentile") or 0) * 100
                )
    buckets = [{"bucket": k, **v} for k, v in bucket_map.items()]
    return {
        "available": True,
        "buckets": buckets,
        "bucket_definitions": {
            "B1": "2024-06-01 → 2024-11-01",
            "B2": "2024-11-01 → 2025-04-01",
            "B3": "2025-04-01 → 2025-10-01",
            "B4": "2025-10-01 → 2026-06-01",
        },
        "source": ["regime_bucket_report.json", "minimal_vs_current_regime_report.json"],
    }


def _build_universe_theme_health() -> dict:
    sector_raw = _load_report("universe_sector_attribution.json")
    decay_raw = _load_report("theme_decay_report.json")
    if sector_raw is None:
        return {"available": False}
    decay_map: dict[str, float] = {}
    if decay_raw and isinstance(decay_raw, list):
        for item in decay_raw:
            ticker = item.get("ticker", "")
            decay_map[ticker] = item.get("decay_rate", 0.0)
    by_bucket = sector_raw.get("by_bucket", {}) if isinstance(sector_raw, dict) else {}
    all_sectors: dict[str, dict] = {}
    for bucket_name, sectors in by_bucket.items():
        if not isinstance(sectors, list):
            continue
        for s in sectors:
            sector = s.get("sector", "Other")
            if sector not in all_sectors:
                all_sectors[sector] = {
                    "sector": sector,
                    "trade_count": 0,
                    "total_alpha": 0.0,
                    "win_count": 0,
                    "contribution_to_total_alpha": 0.0,
                }
            entry = all_sectors[sector]
            n = s.get("trade_count", 0)
            entry["trade_count"] += n
            entry["total_alpha"] += (s.get("mean_alpha") or 0.0) * n
            entry["win_count"] += round((s.get("win_rate") or 0.0) * n)
            entry["contribution_to_total_alpha"] += s.get("contribution_to_total_alpha") or 0.0
    themes = []
    for sector, entry in all_sectors.items():
        n = entry["trade_count"]
        themes.append({
            "sector": sector,
            "trade_count": n,
            "mean_alpha": round(entry["total_alpha"] / n, 5) if n else None,
            "win_rate": round(entry["win_count"] / n, 3) if n else None,
            "contribution_to_total_alpha": round(entry["contribution_to_total_alpha"], 5),
            "allocation_pct": None,
            "decay_score": None,
        })
    decayed_tickers = [
        {"ticker": t, "decay_rate": d, "decayed": True}
        for t, d in decay_map.items()
    ]
    return {
        "available": True,
        "themes": themes,
        "decayed_tickers": decayed_tickers,
        "b4_primary_failure": "Quantum / Nuclear theme structural decay",
        "source": ["universe_sector_attribution.json", "theme_decay_report.json"],
    }


@app.get("/research/dashboard-report")
def research_dashboard_report() -> dict:
    """Aggregate Phase 1-4 research findings for dashboard panels."""
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        **_research_dashboard_report_payload(),
    }


def _research_evidence_store() -> ResearchEvidenceStore:
    root = os.getenv("MYPEICE_RESEARCH_EVIDENCE_DIR")
    return ResearchEvidenceStore(Path(root) if root else _REPO_ROOT / "runtime" / "research_evidence")


@app.get("/investment/research-evidence")
def investment_research_evidence(
    ticker: str | None = None,
    as_of_date: str | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    """Return sourced research evidence rows; observation-only, no execution permission."""
    tickers = [ticker] if ticker else None
    return build_research_evidence_snapshot(
        _research_evidence_store(),
        tickers=tickers,
        as_of_date=as_of_date,
        limit=max(1, min(int(limit), 500)),
    )


@app.post("/investment/research-evidence/bootstrap")
def bootstrap_investment_research_evidence(request: ResearchEvidenceBootstrapRequest) -> dict[str, Any]:
    """Create placeholder FinRobot/TradingAgents evidence rows for review before real adapters."""
    tickers = normalize_research_evidence_tickers(request.tickers, fallback_to_default=False)
    rows = build_research_evidence_bootstrap(tickers, as_of=request.as_of)
    as_of_date = (request.as_of or datetime.now(timezone.utc).isoformat())[:10]
    written = _research_evidence_store().append(rows, as_of_date=as_of_date)
    snapshot = build_research_evidence_snapshot(
        _research_evidence_store(),
        tickers=tickers,
        as_of_date=as_of_date,
    )
    return {
        "contract": "research_evidence_bootstrap_result_v0",
        "status": "OBSERVATION_ONLY",
        "written": written,
        "as_of_date": as_of_date,
        "snapshot": snapshot,
        "decision_permission": {
            "may_change_signal": False,
            "may_change_sizing": False,
            "may_route_order": False,
            "may_mutate_account": False,
        },
    }


@app.post("/investment/research-evidence/refresh-local-facts")
def refresh_investment_research_evidence_local_facts(request: ResearchEvidenceBootstrapRequest) -> dict[str, Any]:
    """Collect local source-backed FinRobot-style facts plus observation-only debate placeholders."""
    tickers = normalize_research_evidence_tickers(request.tickers)
    as_of_date = (request.as_of or datetime.now(timezone.utc).isoformat())[:10]
    store = _research_evidence_store()
    before_snapshot = build_research_evidence_snapshot(
        store,
        tickers=tickers,
        as_of_date=as_of_date,
    )
    rows: list[dict[str, Any]] = []
    for ticker in tickers:
        finrobot_rows = build_finrobot_style_local_facts(
            ticker,
            research_service=research_service,
            as_of=request.as_of,
        )
        rows.extend(finrobot_rows)
        rows.extend(
            build_tradingagents_style_evidence(
                ticker,
                research_context=finrobot_rows,
                as_of=request.as_of,
            )
        )
    written = store.append(rows, as_of_date=as_of_date)
    snapshot = build_research_evidence_snapshot(
        store,
        tickers=tickers,
        as_of_date=as_of_date,
    )
    repair_report = build_source_repair_report(
        tickers=tickers,
        before_snapshot=before_snapshot,
        after_snapshot=snapshot,
        as_of_date=as_of_date,
    )
    repair_report_path = store.write_source_repair_report(
        as_of_date=as_of_date,
        payload=repair_report,
    )
    return {
        "contract": "research_evidence_local_facts_result_v0",
        "status": "OBSERVATION_ONLY",
        "written": written,
        "as_of_date": as_of_date,
        "tickers": tickers,
        "ticker_count": len(tickers),
        "snapshot": snapshot,
        "source_repair_report_path": str(repair_report_path),
        "decision_permission": {
            "may_change_signal": False,
            "may_change_sizing": False,
            "may_route_order": False,
            "may_mutate_account": False,
        },
    }


@app.get("/dashboard-v2/artifacts")
def dashboard_v2_artifacts(persist: bool = False) -> dict:
    """Build and optionally persist every Dashboard V2 JSON artifact."""
    return get_dashboard_v2_builder().build_all(persist=persist)


@app.get("/dashboard-v2/artifacts/{artifact_name}")
def dashboard_v2_artifact(artifact_name: str, persist: bool = False) -> dict:
    """Build one Dashboard V2 artifact by key or filename."""
    try:
        return get_dashboard_v2_builder().build_page(artifact_name, persist=persist)
    except KeyError as exc:
        allowed = sorted([*ARTIFACT_FILES.keys(), *ARTIFACT_FILES.values()])
        raise HTTPException(status_code=404, detail={"error": str(exc), "allowed": allowed}) from exc


@app.get("/health")
def health() -> dict[str, str]:
    return {
        "status": "ok",
        "service": "investment-assistant",
        "utc_time": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/", include_in_schema=False)
def dashboard() -> FileResponse:
    return FileResponse(
        str(web_dir / "index.html"),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


@app.get("/dashboard", include_in_schema=False)
def dashboard_overview() -> FileResponse:
    return dashboard()


@app.get("/dashboard/{view_name}", include_in_schema=False)
def dashboard_view(view_name: str) -> FileResponse:
    allowed_views = {
        "today",
        "trading",
        "aiinfra",
        "books",
        "alpha",
        "ledger",
        "context",
        "system",
        "compare",
        "daily_action_brief",
        "daily_observation_report",
        "portfolio_risk",
        "alpha_attribution",
        "decision_funnel",
        "factor_lab",
        "stock_explainability",
        "market_intelligence",
        "market_context",
        "research_audit",
        "system_health",
        "tradingagent_v3",
        "swing_radar",
        "sip_paper",
    }
    if view_name not in allowed_views:
        raise HTTPException(status_code=404, detail="Dashboard view not found")
    return dashboard()


def _pp_conditioned_report_summary(report: dict[str, Any]) -> dict[str, Any]:
    """Recompute the pp_conditioned summary for observe-mode reports (historical
    behavior); pass the stored retired-challenger entry through when the arm is off."""
    mode = str(report.get("pp_conditioned_challenger") or "observe")
    if mode != "observe":
        stored = report.get("pp_conditioned_challenger_summary")
        if isinstance(stored, dict) and stored:
            return stored
    return summarize_pp_conditioned_challenger(
        report.get("exit_engine_open_position_reviews") or [],
        execution_mode=mode,
    )


@app.get("/investment/sip-paper-lane/report")
def sip_paper_lane_report() -> dict[str, Any]:
    """SIP H1 paper lane state — paper only, provisional UNVALIDATED policy.

    The lane exercises the execution pipeline and records forward execution
    facts; its P&L is descriptive and is NOT edge evidence. See
    `sip_paper_lane.py` for the frozen policy and why it must not be tuned on
    these results.
    """
    from v3.agents.investment.sip_paper_lane import DEFAULT_STATE_PATH, POLICY_FREEZE

    base = {
        "lane": "sip_h1_b2",
        "execution_tier": "provisional_unvalidated",
        "evidence_status": "not_edge_evidence",
        # Amendment f763faaf8 (C1): the lane trades the top-1 RVOL extreme of
        # the signal cohort; H1's verdict is a cohort-MEAN effect. Lane P&L is
        # uninformative about H1 in either direction.
        "lane_vs_h1": "lane samples the RVOL extreme; H1 tests the cohort mean"
        " — lane P&L is not informative about the H1 verdict",
        "policy": POLICY_FREEZE,
        "trading_enabled": False,
        "schwab_order_endpoints_enabled": False,
        "account_mutation_enabled": False,
    }
    if not DEFAULT_STATE_PATH.exists():
        return base | {"available": False, "message": "SIP paper lane has not run yet."}
    try:
        payload = json.loads(DEFAULT_STATE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return base | {"available": False, "message": "SIP paper lane state is not valid JSON."}
    return base | payload | {"available": True}


@app.get("/investment/sip-universe/latest")
def sip_universe_latest() -> dict[str, Any]:
    """Latest SIP universe scan artifact — OBSERVATIONAL display only (the
    scan feeds no gate/score/selector). Each finalist is annotated with its
    H1 cohort membership so the operator can see WHY a name is or is not a
    signal, alongside the Stage-0 catalyst capture (family, earnings window,
    headlines)."""
    from v3.agents.investment.sip_h1_eval import tag_cohorts
    from v3.agents.investment.sip_scan import DEFAULT_ARTIFACT_PATH, DEFAULT_LEDGER_PATH

    if not DEFAULT_ARTIFACT_PATH.exists():
        return {"available": False, "message": "SIP universe scan has not run yet."}
    try:
        row = json.loads(DEFAULT_ARTIFACT_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"available": False, "message": "SIP universe artifact is not valid JSON."}
    signal, _control = tag_cohorts(row)
    signal_set = set(signal)
    # Pre-capture artifacts lack catalyst fields; overlay the Stage-0 backfill
    # sidecar (same fallback semantics as the H1 evaluator, display only).
    backfill: dict[str, Any] = {}
    try:
        backfill_path = DEFAULT_LEDGER_PATH.parent / "sip_catalyst_backfill.json"
        backfill = (json.loads(backfill_path.read_text()).get("rows") or {}).get(row.get("date")) or {}
    except (FileNotFoundError, json.JSONDecodeError, AttributeError):
        backfill = {}
    for t in row.get("tickers") or []:
        t["h1_signal"] = t.get("ticker") in signal_set
        if "catalyst_family" not in t:
            filled = backfill.get(t.get("ticker")) or {}
            t["catalyst_family"] = filled.get("catalyst_family")
            t["earnings_window"] = filled.get("earnings_window", t.get("earnings_window"))
    return {"available": True, "observation_only": True} | {
        k: row.get(k) for k in ("date", "scan_time", "scan_counts", "source_counts", "tickers")
    }


@app.get("/investment/shadow-live/phase13/report")
def phase13_shadow_live_report() -> dict[str, Any]:
    runtime_dir = _REPO_ROOT / "runtime" / "shadow_live" / "phase13"
    report_path = runtime_dir / "shadow_daily_report.json"
    if not report_path.exists():
        return _with_lester_engine_identity({
            "available": False,
            "daily_verdict": "SHADOW_BLOCKED",
            "message": "Phase 13 shadow-live report has not been generated yet.",
            "trading_enabled": False,
            "schwab_order_endpoints_enabled": False,
            "account_mutation_enabled": False,
            "lester_engine_profile": lester_engine_profile_payload(),
        })
    try:
        payload = json.loads(report_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return _with_lester_engine_identity({
            "available": False,
            "daily_verdict": "SHADOW_BLOCKED",
            "message": "Phase 13 shadow-live report is not valid JSON.",
            "trading_enabled": False,
            "schwab_order_endpoints_enabled": False,
            "account_mutation_enabled": False,
            "lester_engine_profile": lester_engine_profile_payload(),
        })
    payload["available"] = True
    payload["lester_engine_profile"] = payload.get("lester_engine_profile") or lester_engine_profile_payload()
    payload["trading_enabled"] = False
    payload["schwab_order_endpoints_enabled"] = False
    payload["account_mutation_enabled"] = False
    run_id = str(payload.get("run_id") or "")
    payload["recent_signals"] = _read_current_signal_rows(runtime_dir, run_id=run_id, limit=8)
    payload["recent_paper_trades"] = _read_recent_jsonl(runtime_dir / "shadow_paper_trades.jsonl", limit=8)
    raw_shadow_positions = _read_shadow_positions(runtime_dir / "shadow_positions.json")
    payload["shadow_positions"] = _enrich_shadow_positions(raw_shadow_positions)
    payload["paper_trading_summary"] = _read_paper_trading_summary(
        raw_shadow_positions,
        runtime_dir / "shadow_paper_trades.jsonl",
    )
    payload["daily_selector_artifact"] = _read_latest_daily_selector_artifact_summary(runtime_dir)
    setup_maturity_summary = _read_setup_maturity_artifact_summary()
    if setup_maturity_summary is not None:
        payload["setup_maturity_artifact"] = setup_maturity_summary
        payload["setup_maturity_observation_only"] = bool(setup_maturity_summary.get("observation_only"))
        payload["setup_maturity_selector_gate_enabled"] = bool(setup_maturity_summary.get("selector_gate_enabled"))
    payload["selector_lock_rows"] = _read_selector_lock_rows(runtime_dir, run_id=run_id)
    payload["orders_since_yesterday"] = _current_report_orders(
        payload,
        runtime_dir / "shadow_paper_trades.jsonl",
        as_of=_shadow_report_timestamp(payload),
    )
    payload["shadow_position_count"] = len(payload["shadow_positions"]) if isinstance(payload["shadow_positions"], dict) else 0
    payload["current_universe"] = _current_universe_dashboard_payload()
    payload["shadow_validation_lanes"] = _read_shadow_validation_lanes()
    payload["world_context_tracking_lanes"] = _read_world_context_tracking_lanes()
    payload["winner_floor_backtest"] = _read_lester_winner_floor_backtest_summary()
    payload["quantstats_performance"] = read_phase13_quantstats_summary(runtime_dir)
    payload["candidate_forward_attribution"] = _read_phase13_candidate_forward_attribution()
    payload["lester_v2_v3_paper_chain_audit"] = build_lester_v2_v3_chain_audit(_REPO_ROOT / "runtime")
    payload["lester_v2_v3_readiness_audit"] = build_lester_v2_v3_readiness_audit(_REPO_ROOT / "runtime")
    payload["atr_proxy_challenger_summary"] = summarize_atr_proxy_challenger(
        payload.get("exit_engine_open_position_reviews") or [],
        execution_mode=str(payload.get("atr_proxy_challenger") or "observe"),
    )
    payload["pp_conditioned_challenger_summary"] = _pp_conditioned_report_summary(payload)
    payload["parallel_selector_accounts"] = _read_parallel_selector_accounts_report(
        [
            runtime_dir / "selector_accounts" / "parallel_selector_accounts_report.json",
            runtime_dir / "parallel_selector_accounts_report.json",
        ]
    )
    payload.update(_read_shadow_quote_cache_summary(runtime_dir / "shadow_quote_cache.json"))
    payload["shadow_snapshot_freshness"] = _phase13_shadow_snapshot_freshness(payload)
    payload["shadow_snapshot_stale"] = payload["shadow_snapshot_freshness"]["status"] != "current"
    if payload["shadow_snapshot_stale"]:
        payload["shadow_snapshot_warning"] = payload["shadow_snapshot_freshness"]["reason"]
    return _with_lester_engine_identity(payload)


@app.get("/investment/shadow-live/lester/report")
def lester_shadow_live_report() -> dict[str, Any]:
    """Return the Lester report using the current legacy Phase13 runtime namespace."""
    return phase13_shadow_live_report()


@app.post("/investment/v3-tradingagents/run")
def v3_tradingagents_lane_run() -> dict[str, Any]:
    """Run one V3 independent-lane snapshot (schedule this serially after the V1 run)."""
    from v3.agents.investment.v3_tradingagents.lane import V3TradingAgentsConfig
    from scripts.phase13_v3_tradingagents_shadow_live import run_phase13_v3_snapshot

    lane_cfg = V3TradingAgentsConfig.from_env()
    if not lane_cfg.enabled:
        return {
            "status": "disabled",
            "reason": "MYPEICE_V3_TA_ENABLED is off",
            "observation_only": True,
        }
    if not _v3_tradingagents_run_lock.acquire(blocking=False):
        return _v3_lane_busy_result()
    _v3_tradingagents_run_started.update(
        {"at": datetime.now(timezone.utc), "kind": "lane_pass"})
    try:
        market_data_client = SchwabMarketDataAdapter(_schwab_market_data_client)
        return run_phase13_v3_snapshot(
            market_data_client=market_data_client,
            output_dir=_REPO_ROOT / "runtime" / "shadow_live" / "phase13_v3_tradingagents",
            v1_phase13_dir=_REPO_ROOT / "runtime" / "shadow_live" / "phase13",
            lane_config=lane_cfg,
        )
    finally:
        _v3_tradingagents_run_started.update({"at": None, "kind": None})
        _v3_tradingagents_run_lock.release()


@app.post("/investment/v3-tradingagents/premarket/run")
def v3_tradingagents_premarket_run(force: bool = False) -> dict[str, Any]:
    """Run one V3 premarket committee pass through the shared V3 lock."""
    from v3.agents.investment.v3_tradingagents.lane import V3TradingAgentsConfig
    from scripts.phase13_v3_tradingagents_premarket_committee import (
        run_v3_tradingagents_premarket_committee,
    )

    lane_cfg = V3TradingAgentsConfig.from_env()
    if not _v3_tradingagents_run_lock.acquire(blocking=False):
        return _v3_lane_busy_result()
    _v3_tradingagents_run_started.update(
        {"at": datetime.now(timezone.utc), "kind": "premarket_committee"})
    try:
        return run_v3_tradingagents_premarket_committee(
            output_dir=_REPO_ROOT / "runtime" / "shadow_live" / "phase13_v3_tradingagents",
            v1_phase13_dir=_REPO_ROOT / "runtime" / "shadow_live" / "phase13",
            lane_config=lane_cfg,
            force=force,
        )
    finally:
        _v3_tradingagents_run_started.update({"at": None, "kind": None})
        _v3_tradingagents_run_lock.release()


@app.get("/investment/v3-tradingagents/report")
def v3_tradingagents_lane_report() -> dict[str, Any]:
    """Return the latest V3 independent-lane daily report (read-only)."""
    runtime_dir = _REPO_ROOT / "runtime" / "shadow_live" / "phase13_v3_tradingagents"
    path = runtime_dir / "shadow_daily_report.json"
    payload = _read_json_object(path)
    if not payload:
        return {
            "available": False,
            "status": "missing",
            "message": "V3 TradingAgents lane has not produced a daily report yet.",
        }
    return {
        "available": True,
        "status": "ready",
        **payload,
        "recent_v3_decisions": _read_recent_jsonl(runtime_dir / "v3_decision_log.jsonl", limit=12),
        "recent_paper_trades": _read_recent_jsonl(runtime_dir / "shadow_paper_trades.jsonl", limit=12),
    }


@app.get("/investment/v3-tradingagents/decisions")
def v3_tradingagents_decisions(
    date: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Return paginated V3 decision-log rows, optionally filtered by trading date."""
    runtime_dir = _REPO_ROOT / "runtime" / "shadow_live" / "phase13_v3_tradingagents"
    path = runtime_dir / "v3_decision_log.jsonl"
    if not path.exists():
        return {
            "available": False,
            "status": "missing",
            "date": date,
            "limit": max(1, min(int(limit or 50), 200)),
            "offset": max(0, int(offset or 0)),
            "total": 0,
            "rows": [],
            "has_more": False,
            "message": "V3 TradingAgents decision log has not been generated yet.",
        }
    bounded_limit = max(1, min(int(limit or 50), 200))
    bounded_offset = max(0, int(offset or 0))
    rows = _read_jsonl_rows(path)
    if date:
        rows = [
            row
            for row in rows
            if str(row.get("trading_date") or row.get("date") or "") == date
        ]
    total = len(rows)
    page = rows[bounded_offset : bounded_offset + bounded_limit]
    return {
        "available": True,
        "status": "ready",
        "date": date,
        "limit": bounded_limit,
        "offset": bounded_offset,
        "total": total,
        "rows": page,
        "has_more": bounded_offset + len(page) < total,
        "source": str(path),
    }


@app.get("/investment/v3-tradingagents/premarket")
def v3_tradingagents_premarket(
    date: str | None = None,
    include_state: bool = False,
) -> dict[str, Any]:
    """Return the latest or dated V3 premarket committee artifact (read-only)."""
    runtime_dir = _REPO_ROOT / "runtime" / "shadow_live" / "phase13_v3_tradingagents"
    premarket_dir = runtime_dir / "premarket"
    path = (
        premarket_dir / f"v3_premarket_committee_{date}.json"
        if date
        else premarket_dir / "v3_premarket_committee_latest.json"
    )
    payload = _read_json_object(path)
    if not payload:
        return {
            "available": False,
            "status": "missing",
            "date": date,
            "message": "V3 TradingAgents premarket committee artifact has not been generated yet.",
        }
    if not include_state:
        payload = _strip_premarket_final_state(payload)
    return {
        "available": True,
        "status": "ready",
        **payload,
        "source": str(path),
    }


@app.get("/investment/v3-tradingagents/compare")
def v3_tradingagents_compare() -> dict[str, Any]:
    """Return V1 vs V3 paper-lane comparison data for the dashboard."""
    runtime_root = _REPO_ROOT / "runtime" / "shadow_live"
    v1_dir = runtime_root / "phase13"
    v3_dir = runtime_root / "phase13_v3_tradingagents"
    v1 = _build_paper_lane_snapshot("v1", v1_dir)
    v3 = _build_paper_lane_snapshot("v3_tradingagents", v3_dir)
    return {
        "available": bool(v1["available"] or v3["available"]),
        "status": "ready" if (v1["available"] or v3["available"]) else "missing",
        "methodology": (
            "NAV is reconstructed from paper trade cash flows plus available open-position marks, "
            "then normalized to $10,000 for each lane."
        ),
        "lanes": {"v1": v1, "v3_tradingagents": v3},
        "holdings_compare": _compare_holdings(v1["holdings"], v3["holdings"]),
        "trade_compare": _compare_trades(v1["trades"], v3["trades"]),
        "v1_data_quality_warnings": _read_v1_data_quality_warnings(v1_dir),
    }


@app.get("/investment/lester/today-report")
def lester_today_report(use_llm: bool = True) -> dict[str, Any]:
    """Return an observation-only Lester daily command report for the Today page."""
    runtime_root = _REPO_ROOT / "runtime"
    shadow_report = phase13_shadow_live_report()
    v2_compare = build_lester_v2_shadow_compare(runtime_root)
    evidence_date = str(shadow_report.get("date") or datetime.now(timezone.utc).date().isoformat())
    evidence_path = runtime_root / "research_evidence" / evidence_date / "research_evidence.jsonl"
    return build_lester_today_report(
        shadow_report=shadow_report,
        v2_compare=v2_compare,
        evidence_path=evidence_path,
        llm_call=call_ai_synthesis if use_llm else None,
    )


@app.get("/investment/shadow-live/phase13/selector-accounts/report")
def phase13_selector_accounts_report() -> dict[str, Any]:
    runtime_dir = _REPO_ROOT / "runtime" / "shadow_live" / "phase13"
    return _read_parallel_selector_accounts_report(
        [
            runtime_dir / "selector_accounts" / "parallel_selector_accounts_report.json",
            runtime_dir / "parallel_selector_accounts_report.json",
        ]
    )


@app.get("/ai-infra-monitor")
def ai_infra_monitor() -> dict[str, Any]:
    snapshot_path = (
        _REPO_ROOT
        / "runtime"
        / "lester_engine_backtests"
        / "opportunity_state_snapshot_v0"
        / "opportunity_state_snapshot_latest.json"
    )
    snapshot = _read_json_if_exists(snapshot_path)
    if not snapshot:
        raise HTTPException(
            status_code=404,
            detail="AI Infra monitor snapshot not found. Generate opportunity_state_snapshot_latest.json first.",
        )
    return _ai_infra_monitor_from_opportunity_snapshot(snapshot, snapshot_path)


@app.get("/investment/shadow-live/phase13/audit")
def phase13_shadow_live_audit(limit: int = 40) -> dict[str, Any]:
    """Return a read-only audit surface for the latest Phase 13 shadow-live run."""
    runtime_dir = _REPO_ROOT / "runtime" / "shadow_live" / "phase13"
    report_path = runtime_dir / "shadow_daily_report.json"
    if not report_path.exists():
        return _with_lester_engine_identity({
            "available": False,
            "message": "Phase 13 shadow-live report has not been generated yet.",
            "llm": _phase13_audit_llm_status([]),
            "trade_summaries": [],
            "blocker_summaries": [],
            "exit_summaries": [],
            "event_timeline": [],
        })
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _with_lester_engine_identity({
            "available": False,
            "message": "Phase 13 shadow-live report is not valid JSON.",
            "llm": _phase13_audit_llm_status([str(report_path)]),
            "trade_summaries": [],
            "blocker_summaries": [],
            "exit_summaries": [],
            "event_timeline": [],
        })

    bounded_limit = max(1, min(int(limit), 200))
    run_id = str(report.get("run_id") or report.get("run_metadata", {}).get("run_id") or "")
    ledger_path = runtime_dir / "shadow_paper_trades.jsonl"
    trades = _current_report_orders(report, ledger_path, as_of=_shadow_report_timestamp(report))[:bounded_limit]
    recent_events = _read_recent_jsonl(runtime_dir / "shadow_run_events.jsonl", limit=bounded_limit * 3)
    events, event_scope = _phase13_rows_for_run_with_scope(recent_events, run_id=run_id, fallback_scope="recent_event_fallback")
    raw_shadow_positions = _read_shadow_positions(runtime_dir / "shadow_positions.json")
    shadow_positions = _enrich_shadow_positions(raw_shadow_positions)
    sources = [
        str(report_path),
        str(runtime_dir / "shadow_paper_trades.jsonl"),
        str(runtime_dir / "shadow_run_events.jsonl"),
        str(runtime_dir / "shadow_positions.json"),
    ]
    return _with_lester_engine_identity({
        "available": True,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "run_id": run_id,
        "daily_verdict": report.get("daily_verdict"),
        "run_metadata": report.get("run_metadata") or {"run_id": run_id},
        "llm": _phase13_audit_llm_status(sources),
        "trade_scope": "report_orders_since_yesterday",
        "event_scope": event_scope,
        "exit_capture_audit": _phase13_exit_capture_audit(ledger_path, limit=bounded_limit),
        "winner_floor_backtest": _read_lester_winner_floor_backtest_summary(),
        "quantstats_performance": read_phase13_quantstats_summary(runtime_dir),
        "candidate_forward_attribution": _read_phase13_candidate_forward_attribution(),
        "atr_proxy_challenger_summary": summarize_atr_proxy_challenger(
            report.get("exit_engine_open_position_reviews") or [],
            execution_mode=str(report.get("atr_proxy_challenger") or "observe"),
        ),
        "pp_conditioned_challenger_summary": _pp_conditioned_report_summary(report),
        "position_summaries": [
            _phase13_position_audit_summary(ticker, row)
            for ticker, row in sorted(shadow_positions.items())
            if isinstance(row, dict)
        ],
        "trade_summaries": [_phase13_trade_audit_summary(row) for row in trades],
        "blocker_summaries": [
            _phase13_blocker_audit_summary(row)
            for row in (report.get("blocker_attribution") or {}).get("rows", [])[:bounded_limit]
            if isinstance(row, dict)
        ],
        "exit_summaries": [
            _phase13_exit_audit_summary(row)
            for row in (report.get("exit_engine_open_position_reviews") or [])[:bounded_limit]
            if isinstance(row, dict)
        ],
        "event_timeline": events[-bounded_limit:],
        "context_counts": {
            "trade_rows": len(trades),
            "blocker_rows": len((report.get("blocker_attribution") or {}).get("rows", [])),
            "exit_review_rows": len(report.get("exit_engine_open_position_reviews") or []),
            "event_rows": len(events),
        },
    })


@app.get("/investment/shadow-live/lester/audit")
def lester_shadow_live_audit(limit: int = 40) -> dict[str, Any]:
    """Return the Lester audit using the current legacy Phase13 runtime namespace."""
    return phase13_shadow_live_audit(limit=limit)


@app.get("/investment/universe/current")
def current_universe_report() -> dict[str, Any]:
    """Return the Phase 13B universe plumbing artifact for dashboard display."""
    return _current_universe_dashboard_payload()


@app.post("/investment/shadow-live/phase13/run")
def phase13_shadow_live_run(
    limit: int = 100,
    include_diagnostics: bool = True,
    atr_proxy_challenger: str = "observe",
    pp_conditioned_challenger: str = "off",  # retired 2026-06-30; pass "observe" to re-arm
    v2_finrobot_decision_bridge: str | None = None,
    v2_research_brief_dir: str | None = None,
) -> dict[str, Any]:
    """Capture a fresh Phase 13 shadow-live snapshot using Schwab market data only."""
    from v3.agents.investment.shadow_live.phase13_schwab_shadow_live import run_phase13_snapshot

    if not _phase13_shadow_run_lock.acquire(blocking=False):
        current_report = phase13_shadow_live_report()
        return {
            "completion_verdict": "SHADOW_RUN_OVERLAP_BLOCKED",
            "message": "A Phase 13 shadow-live snapshot is already running.",
            "daily_report": current_report,
            "run_metadata": {
                "overlap_blocked": True,
                "trigger_source": "api_overlap_guard",
                "returned_at": datetime.now(timezone.utc).isoformat(),
            },
        }

    selector_runtime_dir = _REPO_ROOT / "runtime" / "shadow_live" / "phase13"
    try:
        run_as_of = datetime.now(ZoneInfo("America/New_York")).date()
        scorecard_refresh = _ensure_shadow_live_scorecard_fresh(as_of=run_as_of)
        candidate_result = build_phase13_candidates(
            limit=max(1, min(int(limit), 100)),
            include_diagnostics=include_diagnostics,
            current_universe=_CURRENT_UNIVERSE_PATH,
            selector_mode=PHASE12E_OLD_SATURATION_CAP_V2_SELECTOR,
            selector_lock_path=selector_runtime_dir / "phase12e_old_saturation_cap_v2_selector_lock.json",
            as_of=run_as_of,
            emit_selection_trace=True,
        )
        selector_artifact_path = write_live_daily_selector_artifact(
            candidate_result,
            selector_runtime_dir,
            selector_model=candidate_result.get("selector_model", "phase12e_3d_top3"),
        )
        market_data_client = SchwabMarketDataAdapter(_schwab_market_data_client)
        v2_bridge_mode = (
            v2_finrobot_decision_bridge
            if v2_finrobot_decision_bridge is not None
            else os.getenv("MYPEICE_V2_FINROBOT_DECISION_BRIDGE", "off")
        )
        if v2_bridge_mode not in {"off", "paper"}:
            v2_bridge_mode = "off"
        result = run_phase13_snapshot(
            candidates=candidate_result["candidates"],
            market_data_client=market_data_client,
            output_dir=selector_runtime_dir,
            config=lester_shadow_live_config(),
            execution_gate=lester_execution_gate(),
            time_stop_days=LESTER_ENGINE_TIME_STOP_DAYS,
            buyday_entry_engine=LESTER_ENGINE_BUYDAY_ENTRY_ENGINE,
            atr_proxy_challenger="observe" if atr_proxy_challenger == "observe" else "off",
            pp_conditioned_challenger="observe" if pp_conditioned_challenger == "observe" else "off",
            v2_finrobot_decision_bridge=v2_bridge_mode,
            v2_research_brief_dir=(
                v2_research_brief_dir
                if v2_research_brief_dir is not None
                else _REPO_ROOT / "runtime" / "research_evidence" / "briefs"
            ),
        )
        _write_current_universe_artifact(
            price_panel_request_tickers=_dynamic_universe_seed_projection(),
            quote_available_tickers=result.get("quote_tickers") or [],
            scorecard_tickers=_latest_scorecard_candidate_tickers(),
            shadow_live_tickers=candidate_result.get("shadow_live_quote_request_tickers") or [],
        )
        return {
            "candidate_summary": {
                "candidate_count": candidate_result["candidate_count"],
                "skipped_count": candidate_result["skipped_count"],
                "source": candidate_result["source"],
                "daily_selector_artifact": str(selector_artifact_path),
                "shadow_live_quote_request_count": len(
                    candidate_result.get("shadow_live_quote_request_tickers") or []
                ),
                "selector_lock": _selector_lock_dashboard_summary(candidate_result.get("selector_lock")),
                "scorecard_refresh": scorecard_refresh,
            },
            **result,
        }
    finally:
        _phase13_shadow_run_lock.release()


@app.post("/investment/shadow-live/phase13/quotes/refresh")
def phase13_shadow_live_quote_refresh(limit: int = 20) -> dict[str, Any]:
    """Refresh Phase 13 quote cache without rerunning Discovery/Score."""
    from v3.agents.investment.shadow_live.phase13_schwab_shadow_live import refresh_phase13_quote_cache

    tickers = _phase13_quote_refresh_tickers(limit=max(1, min(int(limit), 50)))
    market_data_client = SchwabMarketDataAdapter(_schwab_market_data_client)
    result = refresh_phase13_quote_cache(
        tickers=tickers,
        market_data_client=market_data_client,
        output_dir=_REPO_ROOT / "runtime" / "shadow_live" / "phase13",
        config=lester_shadow_live_config(),
    )
    _write_current_universe_artifact(
        price_panel_request_tickers=_dynamic_universe_seed_projection(),
        quote_available_tickers=result.get("quote_tickers") or [],
        scorecard_tickers=_latest_scorecard_candidate_tickers(),
        shadow_live_tickers=tickers,
    )
    runtime_dir = _REPO_ROOT / "runtime" / "shadow_live" / "phase13"
    report_payload: dict[str, Any] = {}
    try:
        report_payload = json.loads((runtime_dir / "shadow_daily_report.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        report_payload = {}
    return {
        "candidate_summary": {
            "candidate_count": 0,
            "skipped_count": 0,
            "source": "quote_cache_only",
            "shadow_live_quote_request_count": len(tickers),
        },
        "lester_engine_profile": lester_engine_profile_payload(),
        "shadow_snapshot_freshness": _phase13_shadow_snapshot_freshness(report_payload) if report_payload else {
            "status": "missing",
            "reason": "shadow_daily_report_missing",
            "snapshot_time": None,
            "freshness_seconds": None,
            "max_fresh_seconds": None,
        },
        "snapshot_refreshed": False,
        "snapshot_refresh_required": not report_payload or _phase13_shadow_snapshot_freshness(report_payload)["status"] != "current",
        **result,
    }


def _read_recent_jsonl(path: Path, *, limit: int = 8) -> list[dict[str, Any]]:
    return _read_jsonl_rows(path)[-limit:]


def _read_jsonl_rows(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _strip_premarket_final_state(payload: dict[str, Any]) -> dict[str, Any]:
    stripped = dict(payload)
    rows = stripped.get("rows")
    if isinstance(rows, list):
        clean_rows = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            clean_row = dict(row)
            clean_row.pop("final_state", None)
            clean_rows.append(clean_row)
        stripped["rows"] = clean_rows
    return stripped


def _build_paper_lane_snapshot(lane: str, runtime_dir: Path) -> dict[str, Any]:
    report = _read_json_object(runtime_dir / "shadow_daily_report.json")
    positions_payload = _read_json_object(runtime_dir / "shadow_positions.json")
    positions = positions_payload.get("open_positions")
    open_positions = positions if isinstance(positions, dict) else {}
    trades = _read_jsonl_rows(runtime_dir / "shadow_paper_trades.jsonl")
    notional = _paper_lane_notional(trades, open_positions, report)
    nav_series = _paper_nav_series(
        trades,
        open_positions=open_positions,
        initial_notional=notional,
        report=report,
    )
    return {
        "available": bool(report or trades or open_positions),
        "lane": lane,
        "runtime_dir": str(runtime_dir),
        "run_id": report.get("run_id"),
        "date": report.get("date"),
        "initial_notional": notional,
        "current_nav": nav_series[-1]["nav"] if nav_series else 10000.0,
        "max_drawdown": _max_drawdown(nav_series),
        "nav_series": nav_series,
        "holdings": [_normalize_holding(ticker, row) for ticker, row in sorted(open_positions.items())],
        "trades": [_normalize_trade(row, lane=lane) for row in trades],
        "trade_count": len(trades),
        "open_position_count": len(open_positions),
    }


def _paper_lane_notional(
    trades: list[dict[str, Any]],
    open_positions: dict[str, Any],
    report: dict[str, Any],
) -> float:
    sources = [*trades, *[row for row in open_positions.values() if isinstance(row, dict)]]
    if isinstance(report.get("lane_config"), dict):
        sources.append(report["lane_config"])
    sources.append(report)
    for row in sources:
        if not isinstance(row, dict):
            continue
        value = row.get("paper_account_notional") or row.get("paper_account_notional_usd") or row.get("notional")
        number = _float_or_none(value)
        if number and number > 0:
            return number
    return 10000.0


def _paper_nav_series(
    trades: list[dict[str, Any]],
    *,
    open_positions: dict[str, Any],
    initial_notional: float,
    report: dict[str, Any],
) -> list[dict[str, Any]]:
    events: list[tuple[str, int, dict[str, Any]]] = []
    for row in trades:
        ts = _event_timestamp(row)
        if ts:
            events.append((ts, 1, row))
    for ticker, position in open_positions.items():
        if not isinstance(position, dict):
            continue
        for mark in position.get("mark_path") or []:
            if not isinstance(mark, dict):
                continue
            ts = str(mark.get("date") or mark.get("timestamp") or "")
            if ts:
                events.append((ts, 0, {"event": "mark", "ticker": ticker, **mark}))
        current_mark = _float_or_none(position.get("current_mark"))
        current_ts = str(
            position.get("current_mark_timestamp")
            or report.get("run_id")
            or report.get("generated_at")
            or report.get("date")
            or ""
        )
        if current_mark is not None and current_ts:
            events.append((current_ts, 0, {"event": "mark", "ticker": ticker, "close": current_mark}))
    if not events:
        return []
    events.sort(key=lambda item: (item[0], item[1]))
    cash = float(initial_notional)
    quantities: dict[str, float] = {}
    marks: dict[str, float] = {}
    by_day: dict[str, float] = {}
    for ts, _, row in events:
        ticker = str(row.get("ticker") or "").upper()
        if not ticker:
            continue
        if row.get("event") == "mark":
            mark = _float_or_none(row.get("close") or row.get("mark") or row.get("price"))
            if mark is not None:
                marks[ticker] = mark
        else:
            qty = _float_or_none(row.get("quantity")) or 0.0
            price = _trade_price(row)
            if price is None or qty <= 0:
                continue
            side = str(row.get("side") or "").upper()
            marks[ticker] = price
            if side == "BUY":
                cash -= qty * price
                quantities[ticker] = quantities.get(ticker, 0.0) + qty
            elif side == "SELL":
                cash += qty * price
                quantities[ticker] = max(0.0, quantities.get(ticker, 0.0) - qty)
        equity = cash + sum(qty * marks.get(symbol, 0.0) for symbol, qty in quantities.items())
        by_day[ts[:10]] = equity
    return [
        {"date": day, "nav": round((equity / initial_notional) * 10000.0, 2)}
        for day, equity in sorted(by_day.items())
        if initial_notional > 0
    ]


def _event_timestamp(row: dict[str, Any]) -> str | None:
    for key in ("timestamp", "entry_timestamp", "decision_timestamp", "trade_timestamp"):
        value = row.get(key)
        if value:
            return str(value)
    return None


def _trade_price(row: dict[str, Any]) -> float | None:
    for key in (
        "simulated_fill_price",
        "fill_price",
        "entry_fill_price",
        "exit_fill_price",
        "entry_price",
        "mark",
        "last",
    ):
        number = _float_or_none(row.get(key))
        if number is not None:
            return number
    return None


def _max_drawdown(nav_series: list[dict[str, Any]]) -> float | None:
    peak: float | None = None
    max_dd = 0.0
    for point in nav_series:
        nav = _float_or_none(point.get("nav"))
        if nav is None:
            continue
        peak = nav if peak is None else max(peak, nav)
        if peak > 0:
            max_dd = min(max_dd, (nav / peak) - 1.0)
    return round(max_dd, 6) if nav_series else None


def _normalize_holding(ticker: str, row: dict[str, Any]) -> dict[str, Any]:
    quantity = _float_or_none(row.get("quantity"))
    current_mark = _float_or_none(row.get("current_mark"))
    entry_price = _float_or_none(row.get("entry_price"))
    market_value = quantity * current_mark if quantity is not None and current_mark is not None else None
    pnl_pct = None
    if entry_price and current_mark is not None:
        pnl_pct = (current_mark / entry_price) - 1.0
    return {
        "ticker": str(ticker or row.get("ticker") or "").upper(),
        "quantity": quantity,
        "entry_price": entry_price,
        "current_mark": current_mark,
        "market_value": round(market_value, 2) if market_value is not None else None,
        "pnl_pct": round(pnl_pct, 6) if pnl_pct is not None else None,
        "entry_date": row.get("entry_date"),
        "paper_trade_id": row.get("paper_trade_id"),
    }


def _normalize_trade(row: dict[str, Any], *, lane: str) -> dict[str, Any]:
    price = _trade_price(row)
    quantity = _float_or_none(row.get("quantity"))
    return {
        "timestamp": _event_timestamp(row),
        "date": (_event_timestamp(row) or "")[:10] or None,
        "ticker": str(row.get("ticker") or "").upper(),
        "side": str(row.get("side") or "").upper(),
        "quantity": quantity,
        "price": price,
        "notional": round(quantity * price, 2) if quantity is not None and price is not None else None,
        "lane": lane,
        "paper_account_lane": row.get("paper_account_lane"),
        "selector_policy": row.get("selector_policy"),
        "exit_trigger": row.get("exit_trigger"),
        "realized_pnl": _float_or_none(row.get("realized_pnl")),
        "v3_ta_decision": row.get("v3_ta_decision") or row.get("v3_tradingagents_decision"),
    }


def _compare_holdings(v1_holdings: list[dict[str, Any]], v3_holdings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    v1_by_ticker = {row["ticker"]: row for row in v1_holdings if row.get("ticker")}
    v3_by_ticker = {row["ticker"]: row for row in v3_holdings if row.get("ticker")}
    rows = []
    for ticker in sorted(set(v1_by_ticker) | set(v3_by_ticker)):
        rows.append(
            {
                "ticker": ticker,
                "v1": v1_by_ticker.get(ticker),
                "v3": v3_by_ticker.get(ticker),
                "state": "both" if ticker in v1_by_ticker and ticker in v3_by_ticker else "v1_only" if ticker in v1_by_ticker else "v3_only",
            }
        )
    return rows


def _compare_trades(v1_trades: list[dict[str, Any]], v3_trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted([*v1_trades, *v3_trades], key=lambda row: str(row.get("timestamp") or ""))


def _read_v1_data_quality_warnings(v1_dir: Path) -> list[dict[str, Any]]:
    notes_dir = v1_dir / "data_quality_notes"
    warnings: list[dict[str, Any]] = []
    for path in sorted(notes_dir.glob("*.json")) if notes_dir.exists() else []:
        note = _read_json_object(path)
        if note.get("schema_version") != "phase13_v2_v3_bridge_contamination_note_v1":
            continue
        signal = note.get("signal_ledger") if isinstance(note.get("signal_ledger"), dict) else {}
        warnings.append(
            {
                "type": "v1_bridge_contamination",
                "severity": "warning",
                "window": note.get("window"),
                "contaminated_row_count": signal.get("contaminated_row_count"),
                "rows_by_day": signal.get("rows_by_day"),
                "tickers": signal.get("tickers"),
                "interpretation": note.get("interpretation"),
                "note_path": str(path),
            }
        )
    return warnings


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _read_json_object(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _read_json_list(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        rows = payload.get("rows") or payload.get("candidates")
        if isinstance(rows, list):
            return [row for row in rows if isinstance(row, dict)]
    return []


def _phase13_rows_for_run(rows: list[dict[str, Any]], *, run_id: str) -> list[dict[str, Any]]:
    selected, _scope = _phase13_rows_for_run_with_scope(rows, run_id=run_id, fallback_scope="recent_fallback")
    return selected


def _phase13_rows_for_run_with_scope(
    rows: list[dict[str, Any]],
    *,
    run_id: str,
    fallback_scope: str,
) -> tuple[list[dict[str, Any]], str]:
    if not run_id:
        return rows, fallback_scope
    matching = []
    for row in rows:
        row_key = str(row.get("run_id") or row.get("timestamp") or row.get("decision_timestamp") or "")
        if row_key == run_id:
            matching.append(row)
    if matching:
        return matching, "current_run"
    return rows, fallback_scope


def _phase13_audit_llm_status(context_sources: list[str]) -> dict[str, Any]:
    enabled = os.getenv("TRADING_DESK_AI_ENABLED", "0").strip().lower() in {"1", "true", "yes", "on"}
    return {
        "enabled": False,
        "configured": enabled,
        "mode": "deterministic_summary",
        "reason": "LLM audit generation is intentionally disabled in the dashboard path; this endpoint exposes bounded context for a reviewed LLM pass.",
        "context_sources": context_sources,
    }


def _with_lester_engine_identity(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        **payload,
        "engine_slug": "lester",
        "engine_name": "Lester Engine",
        "legacy_namespace": "phase13",
        "runtime_namespace": "runtime/shadow_live/phase13",
        "legacy_report_route": "/investment/shadow-live/phase13/report",
        "legacy_audit_route": "/investment/shadow-live/phase13/audit",
        "report_route": "/investment/shadow-live/lester/report",
        "audit_route": "/investment/shadow-live/lester/audit",
    }


def _read_lester_winner_floor_backtest_summary() -> dict[str, Any]:
    root = _REPO_ROOT / "runtime" / "lester_engine_backtests" / "winner_floor_full_backtest_20260618"
    if not root.exists():
        return {
            "available": False,
            "profile": "winner_floor_guard_v2_floor2pct",
            "execution_mode": "replay_only_once",
            "message": "Winner-floor full backtest summary has not been generated yet.",
        }
    summary_paths = sorted(root.glob("**/winner_floor_v2_floor2pct_once*_summary.json"))
    pairs: list[dict[str, Any]] = []
    summary_files: list[str] = []
    for path in summary_paths:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        raw_pairs = payload.get("pairs") if isinstance(payload, dict) else None
        if not isinstance(raw_pairs, list):
            continue
        summary_files.append(str(path))
        for row in raw_pairs:
            if not isinstance(row, dict):
                continue
            clean = dict(row)
            clean["source_file"] = str(path)
            pairs.append(clean)
    if not pairs:
        return {
            "available": False,
            "profile": "winner_floor_guard_v2_floor2pct",
            "execution_mode": "replay_only_once",
            "summary_root": str(root),
            "summary_file_count": len(summary_files),
            "message": "Winner-floor backtest files exist, but no comparable A/B pairs were found.",
        }

    ticker_counts: dict[str, int] = {}
    total_sells = 0
    delta_values: list[float] = []
    triggered = 0
    for row in pairs:
        try:
            sells = int(row.get("winner_floor_sells") or 0)
        except (TypeError, ValueError):
            sells = 0
        total_sells += sells
        if sells > 0:
            triggered += 1
        delta = _float_or_none(row.get("delta_final_equity"))
        if delta is not None:
            delta_values.append(delta)
        for ticker in row.get("winner_floor_tickers") or []:
            symbol = str(ticker or "").upper()
            if symbol:
                ticker_counts[symbol] = ticker_counts.get(symbol, 0) + 1

    best_delta = max(delta_values) if delta_values else None
    worst_delta = min(delta_values) if delta_values else None
    recommendation = (
        "Keep winner_floor_guard_v2_floor2pct observation/replay-only; same-pipeline lift is small and low coverage."
        if triggered
        else "Keep winner_floor_guard_v2_floor2pct observation-only; current same-pipeline runs did not trigger the challenger."
    )
    return {
        "available": True,
        "profile": "winner_floor_guard_v2_floor2pct",
        "execution_mode": "replay_only_once",
        "summary_root": str(root),
        "summary_files": summary_files,
        "summary_file_count": len(summary_files),
        "tested_run_count": len(pairs),
        "triggered_run_count": triggered,
        "total_winner_floor_sells": total_sells,
        "best_delta_final_equity": None if best_delta is None else round(best_delta, 6),
        "worst_delta_final_equity": None if worst_delta is None else round(worst_delta, 6),
        "ticker_counts": dict(sorted(ticker_counts.items())),
        "recommendation": recommendation,
        "rows": pairs,
    }


def _read_phase13_candidate_forward_attribution() -> dict[str, Any]:
    path = (
        _REPO_ROOT
        / "runtime"
        / "lester_engine_backtests"
        / "candidate_forward_attribution"
        / "phase13_candidate_forward_attribution.json"
    )
    return read_candidate_forward_attribution(path)


def _phase13_trade_audit_summary(row: dict[str, Any]) -> dict[str, Any]:
    side = str(row.get("side") or "TRADE").upper()
    ticker = str(row.get("ticker") or "--").upper()
    status = "closed" if side == "SELL" else "opened" if side == "BUY" else "recorded"
    fill = row.get("simulated_fill_price") or row.get("fill_price") or row.get("price")
    pnl = row.get("realized_pnl")
    risk_bits = [
        row.get("deployment_class"),
        row.get("execution_tier"),
        f"size {row.get('initial_position_pct')}" if row.get("initial_position_pct") is not None else None,
        f"notional {row.get('target_notional')}" if row.get("target_notional") is not None else None,
    ]
    reason_bits = [
        row.get("fill_price_source"),
        row.get("exit_trigger"),
        row.get("setup_maturity_label"),
        row.get("blocked_reason"),
    ]
    pnl_text = f" realized_pnl {pnl}" if pnl is not None else ""
    return {
        "ticker": ticker,
        "side": side,
        "status": status,
        "headline": f"{side} {ticker} @ {_format_audit_value(fill)}{pnl_text}",
        "summary": " · ".join(str(item) for item in reason_bits if item) or "No explicit reason fields recorded.",
        "risk_notes": " · ".join(str(item) for item in risk_bits if item) or "No sizing/risk fields recorded.",
        "timestamp": row.get("timestamp"),
        "raw_refs": {
            "paper_trade_id": row.get("paper_trade_id"),
            "run_id": row.get("run_id") or row.get("timestamp"),
        },
    }


def _phase13_position_audit_summary(ticker: str, row: dict[str, Any]) -> dict[str, Any]:
    symbol = str(row.get("ticker") or ticker or "--").upper()
    pnl_pct = row.get("pnl_pct")
    pnl_label = f"{pnl_pct:+.2f}%" if isinstance(pnl_pct, (int, float)) else "--"
    quantity = row.get("quantity") or row.get("shares") or row.get("share_count")
    return {
        "ticker": symbol,
        "status": "open",
        "headline": f"{symbol} open position · {pnl_label}",
        "summary": " · ".join(
            str(item)
            for item in [
                f"{quantity} sh" if quantity is not None else None,
                f"entry {_format_audit_value(row.get('entry_price'))}",
                f"mark {_format_audit_value(row.get('current_mark'))}",
                f"{row.get('days_held')}d held" if row.get("days_held") is not None else None,
            ]
            if item
        ) or "No position fields recorded.",
        "risk_notes": " · ".join(
            str(item)
            for item in [
                row.get("deployment_class"),
                row.get("grade"),
                f"time stop {row.get('time_stop_remaining')}d left" if row.get("time_stop_remaining") is not None else None,
                f"trail stop {_format_audit_value(row.get('trailing_stop_level'))}" if row.get("trailing_stop_level") is not None else None,
            ]
            if item
        ) or "No position risk fields recorded.",
        "raw_refs": {
            "entry_timestamp": row.get("entry_timestamp"),
            "current_mark_timestamp": row.get("current_mark_timestamp"),
        },
    }


def _phase13_exit_capture_audit(trade_path: Path, *, limit: int = 40) -> dict[str, Any]:
    rows = _read_recent_jsonl(trade_path, limit=max(int(limit) * 5, int(limit)))
    sell_rows = [row for row in rows if str(row.get("side") or "").upper() == "SELL"]
    audited: list[dict[str, Any]] = []
    missing_peak = 0
    for row in sell_rows[-limit:]:
        exit_price = _float_or_none(row.get("simulated_fill_price") or row.get("fill_price"))
        peak = _float_or_none(row.get("max_price_during_hold") or row.get("peak_price_during_hold"))
        capture = _float_or_none(row.get("exit_capture_ratio"))
        if capture is None and exit_price is not None and peak not in (None, 0):
            capture = exit_price / float(peak)
        if capture is None:
            missing_peak += 1
            continue
        audited.append(
            {
                "ticker": str(row.get("ticker") or "").upper(),
                "timestamp": row.get("timestamp"),
                "exit_decision": row.get("exit_decision"),
                "exit_trigger": row.get("exit_trigger"),
                "exit_price": exit_price,
                "max_price_during_hold": peak,
                "exit_capture_ratio": round(float(capture), 6),
                "exit_giveback_from_peak": round(1.0 - float(capture), 6),
                "realized_return": row.get("realized_return"),
                "quantity": row.get("quantity"),
            }
        )
    captures = [float(row["exit_capture_ratio"]) for row in audited]
    return {
        "available": bool(sell_rows),
        "sell_event_count": len(sell_rows[-limit:]),
        "trim_event_count": sum(1 for row in sell_rows[-limit:] if str(row.get("exit_decision") or "").lower() == "trim"),
        "closed_position_count": sum(1 for row in sell_rows[-limit:] if str(row.get("exit_decision") or "").lower() == "sell"),
        "audited_event_count": len(audited),
        "missing_peak_count": missing_peak,
        "capture_coverage_rate": round(len(audited) / len(sell_rows[-limit:]), 6) if sell_rows else 0.0,
        "mean_exit_capture_ratio": _rounded_mean(captures),
        "median_exit_capture_ratio": _rounded_median(captures),
        "capture_buckets": _exit_capture_buckets(captures),
        "rows": audited,
        "interpretation": _exit_capture_interpretation(captures, missing_peak=missing_peak, total=len(sell_rows[-limit:])),
    }


def _exit_capture_buckets(captures: list[float]) -> dict[str, int]:
    buckets = {
        "lt_0_75": 0,
        "0_75_to_0_85": 0,
        "0_85_to_0_90": 0,
        "0_90_to_0_95": 0,
        "gte_0_95": 0,
    }
    for value in captures:
        if value < 0.75:
            buckets["lt_0_75"] += 1
        elif value < 0.85:
            buckets["0_75_to_0_85"] += 1
        elif value < 0.90:
            buckets["0_85_to_0_90"] += 1
        elif value < 0.95:
            buckets["0_90_to_0_95"] += 1
        else:
            buckets["gte_0_95"] += 1
    return buckets


def _exit_capture_interpretation(captures: list[float], *, missing_peak: int, total: int) -> str:
    if total <= 0:
        return "No sell/trim events available for exit capture audit."
    if not captures:
        return "Sell/trim events exist, but historical rows lack max_price_during_hold; future SELL rows now record capture fields."
    median = sorted(captures)[len(captures) // 2]
    if median < 0.75:
        return "Median exit capture is below 0.75; trailing/exit timing may be giving back too much before exit."
    if median < 0.90:
        return "Median exit capture is 0.75-0.90; inspect whether trailing width or delayed exit is the main issue."
    if missing_peak:
        return "Observed captures are high, but historical coverage is partial; continue collecting enriched SELL rows."
    return "Observed captures are near peak; if returns lag buy-hold, trim sizing may matter more than trailing width."


def _rounded_mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 6) if values else None


def _rounded_median(values: list[float]) -> float | None:
    if not values:
        return None
    sorted_values = sorted(values)
    mid = len(sorted_values) // 2
    if len(sorted_values) % 2:
        return round(sorted_values[mid], 6)
    return round((sorted_values[mid - 1] + sorted_values[mid]) / 2.0, 6)


def _phase13_blocker_audit_summary(row: dict[str, Any]) -> dict[str, Any]:
    ticker = str(row.get("ticker") or "--").upper()
    reason = row.get("reason") or row.get("blocked_reason") or row.get("initial_probe_block_reason") or "unknown_blocker"
    stage = row.get("stage") or "unknown"
    rank = row.get("rank") or row.get("rank_overall")
    return {
        "ticker": ticker,
        "stage": stage,
        "reason": reason,
        "headline": f"{ticker} blocked at {stage}",
        "summary": f"{reason}; signal={row.get('signal_state') or '--'}; rank={rank or '--'}",
        "raw_refs": {
            "rank": rank,
            "signal_state": row.get("signal_state"),
        },
    }


def _phase13_exit_audit_summary(row: dict[str, Any]) -> dict[str, Any]:
    ticker = str(row.get("ticker") or "--").upper()
    decision = str(row.get("decision") or "hold").lower()
    trigger = row.get("trigger") or decision
    trace = row.get("decision_trace") if isinstance(row.get("decision_trace"), list) else []
    triggered = [step for step in trace if isinstance(step, dict) and step.get("outcome") == "triggered"]
    return {
        "ticker": ticker,
        "decision": decision,
        "trigger": trigger,
        "headline": f"{ticker} exit review: {decision.upper()} via {trigger}",
        "summary": row.get("reason") or (triggered[0].get("evidence") if triggered else "No exit reason recorded."),
        "winner_floor_activated": row.get("winner_floor_activated"),
        "winner_floor_triggered": row.get("winner_floor_triggered"),
        "winner_floor_profile": row.get("winner_floor_profile"),
        "winner_floor_activation_return": row.get("winner_floor_activation_return"),
        "winner_floor_return": row.get("winner_floor_return"),
        "exit_if_original": row.get("exit_if_original"),
        "exit_if_winner_floor": row.get("exit_if_winner_floor"),
        "divergence": row.get("divergence"),
        "trace": trace,
        "raw_refs": {
            "triggered_rules": [step.get("rule") for step in triggered if step.get("rule")],
        },
    }


def _format_audit_value(value: Any) -> str:
    if value is None or value == "":
        return "--"
    if isinstance(value, float):
        return f"{value:.4f}".rstrip("0").rstrip(".")
    return str(value)


def _read_latest_signal_run(path: Path, *, limit: int = 8) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    latest_key: str | None = None
    rows: list[dict[str, Any]] = []
    for line in reversed(lines):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        key = str(row.get("run_id") or row.get("decision_timestamp") or row.get("timestamp") or "")
        if latest_key is None:
            latest_key = key
        if key != latest_key:
            break
        rows.append(row)
    rows.reverse()
    rows.sort(key=lambda row: int(row.get("rank") or row.get("rank_overall") or 999999))
    return rows[:limit]


def _iter_jsonl_lines_reversed(path: Path, *, chunk_size: int = 1024 * 1024):
    with path.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        position = handle.tell()
        buffer = b""
        while position > 0:
            read_size = min(chunk_size, position)
            position -= read_size
            handle.seek(position)
            data = handle.read(read_size) + buffer
            lines = data.split(b"\n")
            buffer = lines[0]
            for line in reversed(lines[1:]):
                yield line.decode("utf-8", errors="replace")
        if buffer:
            yield buffer.decode("utf-8", errors="replace")


def _read_signal_run(path: Path, *, run_id: str, limit: int = 8) -> list[dict[str, Any]]:
    if not run_id or not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    seen_current_run = False
    try:
        lines = _iter_jsonl_lines_reversed(path)
        for line in lines:
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, dict):
                continue
            if str(row.get("run_id") or "") == run_id:
                rows.append(row)
                seen_current_run = True
            elif seen_current_run:
                break
    except OSError:
        return []
    rows.reverse()
    rows.sort(key=lambda row: int(row.get("rank") or row.get("rank_overall") or 999999))
    return rows[:limit]

def _read_current_signal_rows(runtime_dir: Path, *, run_id: str, limit: int = 8) -> list[dict[str, Any]]:
    """Return dashboard signal rows tied to the current report, not stale ledger history."""
    signal_path = runtime_dir / "shadow_signal_ledger.jsonl"
    rows = _read_signal_run(signal_path, run_id=run_id, limit=limit)
    if rows:
        selector_rows = _read_current_selector_rows(runtime_dir, limit=500)
        selector_by_ticker = {
            str(row.get("ticker") or "").upper(): row
            for row in selector_rows
            if isinstance(row, dict) and row.get("ticker")
        }
        enriched: list[dict[str, Any]] = []
        for row in rows:
            display_row = dict(row)
            selector_row = selector_by_ticker.get(str(display_row.get("ticker") or "").upper())
            if selector_row:
                for key in (
                    "daily_selected",
                    "selector_row_fresh",
                    "selector_row_as_of",
                    "selector_freshness_block_reason",
                    "initial_probe_block_reason",
                    "selector_recent_deterioration_penalty",
                    "selector_raw_score",
                ):
                    if display_row.get(key) is None and selector_row.get(key) is not None:
                        display_row[key] = selector_row.get(key)
                if selector_row.get("selector_row_fresh") is False:
                    display_row["blocked_reason"] = (
                        selector_row.get("initial_probe_block_reason")
                        or selector_row.get("selector_freshness_block_reason")
                        or display_row.get("blocked_reason")
                    )
            enriched.append(display_row)
        return enriched
    return _read_current_selector_rows(runtime_dir, limit=limit)


def _read_current_selector_rows(runtime_dir: Path, *, limit: int = 8) -> list[dict[str, Any]]:
    payload = latest_live_daily_selector_artifact(runtime_dir)
    source_rows = payload.get("rows") if isinstance(payload, dict) else None
    if not isinstance(source_rows, list):
        return []
    rows: list[dict[str, Any]] = []
    for row in source_rows:
        if not isinstance(row, dict):
            continue
        display_row = dict(row)
        if not display_row.get("blocked_reason"):
            display_row["blocked_reason"] = (
                display_row.get("initial_probe_block_reason")
                or display_row.get("selector_freshness_block_reason")
                or display_row.get("mapping_block_reason")
            )
        rows.append(display_row)
    rows.sort(key=lambda row: int(row.get("rank") or row.get("rank_overall") or 999999))
    return rows[:limit]


def _read_selector_lock_rows(runtime_dir: Path, *, run_id: str = "") -> list[dict[str, Any]]:
    payload = latest_live_daily_selector_artifact(runtime_dir)
    if not isinstance(payload, dict):
        return []
    selector_lock = payload.get("selector_lock")
    if not isinstance(selector_lock, dict):
        return []
    lock_order = [
        str(ticker).upper()
        for ticker in (selector_lock.get("selected_symbols") or [])
        if str(ticker or "").strip()
    ]
    if not lock_order:
        return []
    daily_scan = {str(ticker).upper() for ticker in (selector_lock.get("daily_scan_symbols") or [])}
    retained = {str(ticker).upper() for ticker in (selector_lock.get("retained_symbols") or [])}
    source_rows = payload.get("rows")
    if not isinstance(source_rows, list):
        source_rows = []
    rows_by_ticker = {
        str(row.get("ticker") or "").upper(): dict(row)
        for row in source_rows
        if isinstance(row, dict) and row.get("ticker")
    }
    signal_by_ticker = {
        str(row.get("ticker") or "").upper(): dict(row)
        for row in _read_signal_run(runtime_dir / "shadow_signal_ledger.jsonl", run_id=run_id, limit=500)
        if isinstance(row, dict) and row.get("ticker")
    }
    rows: list[dict[str, Any]] = []
    for index, ticker in enumerate(lock_order, start=1):
        row = rows_by_ticker.get(ticker, {"ticker": ticker})
        display_row = dict(row)
        signal_row = signal_by_ticker.get(ticker)
        if signal_row:
            selector_artifact_keys = (
                "rank",
                "selector_rank",
                "signal_state",
                "execution_tier",
                "protocol_name",
                "blocked_reason",
                "mapping_block_reason",
            )
            for key in selector_artifact_keys:
                if display_row.get(key) is not None:
                    display_row[f"selector_artifact_{key}"] = display_row.get(key)
            for key in (
                "blocked_reason",
                "initial_probe_block_reason",
                "selector_freshness_block_reason",
                "mapping_block_reason",
                "deployment_block_reason",
                "entry_engine_signal",
                "rank",
                "signal_state",
                "shadow_signal_state",
                "execution_tier",
                "protocol_name",
                "paper_trade_created",
                "intraday_confirmation_score",
                "intraday_confirmation_score_max",
                "intraday_confirmation_bucket",
                "intraday_confirmation_components",
                "intraday_confirmation_missing_components",
                "market_session",
                "bid",
                "ask",
                "freshness_seconds",
            ):
                if signal_row.get(key) is not None:
                    display_row[key] = signal_row.get(key)
        display_row["ticker"] = ticker
        display_row["selector_lock_rank"] = index
        display_row["selector_lock_bucket"] = "daily_scan" if ticker in daily_scan else "retained" if ticker in retained else "selected"
        display_row["selector_lock_as_of"] = payload.get("as_of")
        display_row["selector_lock_generated_at"] = payload.get("generated_at")
        if not display_row.get("blocked_reason"):
            display_row["blocked_reason"] = (
                display_row.get("initial_probe_block_reason")
                or display_row.get("selector_freshness_block_reason")
                or display_row.get("mapping_block_reason")
            )
        rows.append(display_row)
    return rows


def _read_shadow_positions(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if isinstance(payload, dict) and isinstance(payload.get("open_positions"), dict):
        return payload["open_positions"]
    return payload if isinstance(payload, dict) else {}


def _enrich_shadow_positions(positions: dict[str, Any]) -> dict[str, Any]:
    """Add exit-engine context fields to each shadow position for dashboard display."""
    if not isinstance(positions, dict):
        return positions
    from datetime import date as _date
    today = _date.today()
    TIME_STOP_DAYS = 21
    TRAILING_ACTIVATION = 0.10
    result: dict[str, Any] = {}
    for ticker, pos in positions.items():
        p = dict(pos)
        entry_date_str = str(p.get("entry_date") or "")
        entry_price = float(p.get("entry_price") or 0.0)
        current_mark = float(p.get("current_mark") or 0.0)
        try:
            entry_date = _date.fromisoformat(entry_date_str)
            days_held = (today - entry_date).days
        except ValueError:
            days_held = 0
        pnl_pct = ((current_mark - entry_price) / entry_price) if entry_price > 0 else 0.0
        trailing_activated = pnl_pct >= TRAILING_ACTIVATION
        peak_price = float(p.get("peak_price") or p.get("peak_mark") or current_mark or entry_price)
        trailing_giveback = 0.10
        trailing_stop_level = round(peak_price * (1 - trailing_giveback), 4) if trailing_activated else None
        time_stop_remaining = max(0, TIME_STOP_DAYS - days_held)
        p["days_held"] = days_held
        p["pnl_pct"] = round(pnl_pct * 100, 2)
        p["trailing_activated"] = trailing_activated
        p["trailing_stop_level"] = trailing_stop_level
        p["time_stop_days_total"] = TIME_STOP_DAYS
        p["time_stop_remaining"] = time_stop_remaining
        p["time_stop_pct_elapsed"] = round(min(1.0, days_held / TIME_STOP_DAYS) * 100, 1)
        result[ticker] = p
    return result


def _read_json_if_exists(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _read_parallel_selector_accounts_report(
    selector_accounts_report_paths: list[Path],
) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    selected_path: Path | None = None
    for path in selector_accounts_report_paths:
        payload = _read_json_if_exists(path)
        if payload:
            selected_path = path
            break

    if not payload:
        return {
            "available": False,
            "message": (
                "Parallel selector account report has not been generated yet. "
                "Run the shadow-live collector with parallel selector accounts to generate "
                "runtime/shadow_live/phase13/selector_accounts/parallel_selector_accounts_report.json."
            ),
            "accounts": [],
            "selector_accounts": {},
        }

    payload = dict(payload)
    payload.setdefault("available", True)
    # LESTER_ACCOUNT_METADATA / LESTER_V1_START_AT_ET were never defined in the
    # phase13 runner; the old import always failed into this metadata, which is
    # therefore the single source of truth. Dead branch removed 2026-07-05.
    accounts = [
        {"lane": "lester_v0", "label": "Lester v0", "account_start_date": "2026-06-15"},
        {"lane": "lester_v1", "label": "Lester v1", "account_start_at": "2026-06-24T09:30:00-04:00"},
    ]
    v1_start = "2026-06-24T09:30:00-04:00"

    payload["accounts"] = accounts
    selector_accounts = payload.get("selector_accounts")
    if isinstance(selector_accounts, dict):
        output_root = Path(str(payload.get("output_dir") or selected_path.parent if selected_path else ""))
        for account in accounts:
            lane = str(account.get("lane") or "")
            lane_payload = selector_accounts.get(lane)
            if not isinstance(lane_payload, dict):
                continue
            daily_report = lane_payload.get("daily_report")
            if not isinstance(daily_report, dict):
                continue
            daily_report["paper_account"] = dict(account)
            daily_report["paper_account_lane"] = lane
            lane_dir = output_root / lane
            if not lane_dir.exists():
                continue
            raw_positions = _read_shadow_positions(lane_dir / "shadow_positions.json")
            daily_report["shadow_positions"] = _enrich_shadow_positions(raw_positions)
            summary = _read_paper_trading_summary(
                raw_positions,
                lane_dir / "shadow_paper_trades.jsonl",
            )
            daily_report["paper_trading_summary"] = summary
            daily_report["paper_pnl"] = summary["total_pnl"]
            audit_rows = _read_selector_account_audit_rows(lane_dir / "shadow_signal_ledger.jsonl")
            if audit_rows:
                daily_report["audit_rows"] = audit_rows
                daily_report["blocker_summary"] = _selector_account_blocker_summary(audit_rows)
                daily_report["execution_permissions"] = audit_rows[0].get("execution_permissions")
                daily_report["decision_context"] = audit_rows[0].get("decision_context")

    payload.setdefault("selector_accounts", {})
    payload["lester_v1"] = {
        **(payload.get("lester_v1") if isinstance(payload.get("lester_v1"), dict) else {}),
        "starts_at": v1_start,
        "execution_layer": "phase13_shadow_live_paper_execution",
        "broker_order_mutation": False,
    }
    return payload


def _read_selector_account_audit_rows(path: Path, *, limit: int = 12) -> list[dict[str, Any]]:
    rows = _read_recent_jsonl(path, limit=max(limit * 5, limit))
    audit_rows: list[dict[str, Any]] = []
    for row in reversed(rows):
        if not isinstance(row, dict):
            continue
        audit_rows.append(
            {
                "ticker": row.get("ticker"),
                "lane": row.get("paper_account_lane") or row.get("lane"),
                "audit_action_type": row.get("audit_action_type"),
                "audit_final_action": row.get("audit_final_action"),
                "daily_selected": row.get("daily_selected"),
                "setup_family_account_selected": row.get("setup_family_account_selected"),
                "pre_start_selected_set_member": row.get("pre_start_selected_set_member"),
                "start_gate_status": row.get("start_gate_status"),
                "paper_trade_created": bool(row.get("paper_trade_created")),
                "broker_order_routed": bool(row.get("broker_order_routed")),
                "primary_blocker": row.get("primary_blocker") or row.get("blocked_reason"),
                "blocker_stack": row.get("blocker_stack") if isinstance(row.get("blocker_stack"), list) else [],
                "execution_permissions": row.get("execution_permissions"),
                "decision_context": row.get("decision_context"),
                "signal_state": row.get("signal_state"),
                "execution_tier": row.get("execution_tier"),
                "rank": row.get("rank") or row.get("rank_overall"),
                "blocked_reason": row.get("blocked_reason"),
            }
        )
        if len(audit_rows) >= limit:
            break
    audit_rows.reverse()
    return audit_rows


def _selector_account_blocker_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    primary_counts: dict[str, int] = {}
    stack_counts: dict[str, int] = {}
    for row in rows:
        primary = row.get("primary_blocker")
        if primary:
            key = str(primary)
            primary_counts[key] = primary_counts.get(key, 0) + 1
        for blocker in row.get("blocker_stack") or []:
            if not isinstance(blocker, dict):
                continue
            reason = blocker.get("reason")
            if not reason:
                continue
            key = str(reason)
            stack_counts[key] = stack_counts.get(key, 0) + 1
    return {
        "primary_blocker_counts": dict(sorted(primary_counts.items())),
        "blocker_stack_counts": dict(sorted(stack_counts.items())),
        "paper_trade_created_count": sum(1 for row in rows if row.get("paper_trade_created")),
        "broker_order_routed_count": sum(1 for row in rows if row.get("broker_order_routed")),
    }


def _ai_infra_monitor_from_opportunity_snapshot(snapshot: dict[str, Any], snapshot_path: Path) -> dict[str, Any]:
    rows = snapshot.get("rows") if isinstance(snapshot.get("rows"), list) else []
    rows = [_ai_infra_enrich_theme_family(row) for row in rows if isinstance(row, dict)]
    queue_counts = snapshot.get("router_queue_counts") if isinstance(snapshot.get("router_queue_counts"), dict) else {}
    theme_counts = snapshot.get("theme_family_counts") if isinstance(snapshot.get("theme_family_counts"), dict) else {}
    queue_summary = snapshot.get("theme_queue_summary") if isinstance(snapshot.get("theme_queue_summary"), dict) else {}
    coverage = dict(snapshot.get("coverage")) if isinstance(snapshot.get("coverage"), dict) else {}
    sources = dict(snapshot.get("sources")) if isinstance(snapshot.get("sources"), dict) else {}
    selector_rank_by_ticker = _ai_infra_selector_rank_by_ticker(sources.get("selector_artifact"))
    as_of = str(snapshot.get("as_of") or "")
    market_regime = str(snapshot.get("market_regime") or "unknown")
    using_theme_fallback = snapshot.get("theme_metadata") is None

    if using_theme_fallback:
        theme_counts = _ai_infra_theme_counts(rows)
        queue_summary = _ai_infra_theme_queue_summary(rows)
        coverage = _ai_infra_theme_coverage(rows, base=coverage)
        sources["theme_metadata"] = "watchlist.THEME_TICKER_MAP fallback"

    queues = []
    for queue, count in sorted(queue_counts.items()):
        queue_rows = [row for row in rows if str(row.get("router_queue") or "") == str(queue)]
        queues.append({
            "queue": queue,
            "count": count,
            "tickers": [
                _ai_infra_ticker_card(row, selector_rank_by_ticker)
                for row in sorted(
                    queue_rows,
                    key=lambda item: int(item.get("source_rank") or selector_rank_by_ticker.get(str(item.get("ticker") or "").upper()) or 9999),
                )[:12]
            ],
        })

    playbook_rows = [
        {
            **_ai_infra_ticker_card(row, selector_rank_by_ticker),
            "trade_plan": _ai_infra_trade_plan(row),
        }
        for row in sorted(
            rows,
            key=lambda item: int(item.get("source_rank") or selector_rank_by_ticker.get(str(item.get("ticker") or "").upper()) or 9999),
        )[:18]
    ]

    themes = []
    for theme, total in sorted(theme_counts.items()):
        summary = queue_summary.get(theme) if isinstance(queue_summary.get(theme), dict) else {}
        extended = int(summary.get("extended_do_not_chase") or 0)
        themes.append({
            "theme_family": theme,
            "total": total,
            "extended_share": round(extended / total, 6) if total else 0,
            "crowded": extended > 0 and total and extended / total >= 0.5,
        })

    momentum_watch = snapshot.get("momentum_exception_watch")
    if not isinstance(momentum_watch, dict):
        momentum_watch = {
            "status": "observation_only",
            "purpose": "No momentum exception watch artifact in current snapshot.",
            "rows": [],
        }

    return {
        "available": True,
        "as_of": as_of,
        "generated_at": snapshot.get("generated_at"),
        "source_contract": snapshot.get("source_contract"),
        "claim_scope": snapshot.get("claim_scope"),
        "execution_guardrail": snapshot.get("execution_guardrail"),
        "market_regime": market_regime,
        "regime_as_of": snapshot.get("regime_as_of"),
        "regime_is_stale": snapshot.get("regime_is_stale"),
        "regime_source": snapshot.get("regime_source"),
        "regime_is_live_fallback": snapshot.get("regime_is_live_fallback"),
        "coverage": coverage,
        "sources": {**sources, "ai_infra_monitor_snapshot": str(snapshot_path)},
        "queues": queues,
        "themes": themes,
        "momentum_exception_watch": momentum_watch,
        "swing_trader": {
            "claim_scope": snapshot.get("claim_scope") or "observation_only",
            "playbook": playbook_rows,
        },
        "setup_research": {
            "status": "measurement_only",
            "promotion_gate": "No same-pipeline promotion from this monitor; use as routing/explanation only.",
            "rows": [],
            "current_honest_status": {
                "primary_hypothesis": "setup_first_router_observation",
                "positive_evidence_status": "not_powered_from_monitor_payload",
                "promotion_readiness": "not_promoted",
                "label_correction": "AI Infra monitor is a decision-support surface, not a buy signal.",
            },
        },
        "replay_evidence": {
            "available": False,
            "requested_window": {"start": as_of, "end": as_of},
            "evidence_grade": "not_generated_for_this_refresh",
            "edge_audit_promotion_status": "promotes_nothing_without_same_pipeline_evidence",
            "limitations": "This endpoint adapts the current opportunity-state snapshot; it does not rebuild a historical replay.",
            "runs": [],
        },
        "journal": {
            "as_of": as_of,
            "human_recorded": False,
            "drafted_by_assistant": False,
        },
        "product_positioning": {
            "primary_interface": "setup_first_swing_desk",
            "execution_base": "phase13_preserved",
            "score_rank_role": "auxiliary_context_only",
        },
    }


def _ai_infra_selector_rank_by_ticker(selector_artifact: Any) -> dict[str, int]:
    if not selector_artifact:
        return {}
    path = Path(str(selector_artifact))
    if not path.is_absolute():
        path = _REPO_ROOT / path
    payload = _read_json_if_exists(path)
    rows = payload.get("rows") if isinstance(payload.get("rows"), list) else []
    ranks: dict[str, int] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        ticker = str(row.get("ticker") or "").upper()
        if not ticker:
            continue
        try:
            ranks[ticker] = int(row.get("rank") or row.get("source_rank"))
        except (TypeError, ValueError):
            continue
    return ranks


def _ai_infra_ticker_card(row: dict[str, Any], selector_rank_by_ticker: dict[str, int] | None = None) -> dict[str, Any]:
    ticker = str(row.get("ticker") or "").upper()
    source_rank = row.get("source_rank")
    if source_rank is None and selector_rank_by_ticker:
        source_rank = selector_rank_by_ticker.get(ticker)
    return {
        "ticker": row.get("ticker"),
        "source_rank": source_rank,
        "theme_family": row.get("theme_family") or "unclassified",
        "router_queue": row.get("router_queue") or "unknown",
        "setup_state": row.get("setup_state") or row.get("stage_state") or "--",
        "setup_family": (row.get("components") or {}).get("setup", {}).get("setup_family") or row.get("setup_state") or "--",
        "setup_subtype": row.get("setup_subtype") or "",
        "setup_quality_score": row.get("setup_quality_score"),
        "stage_state": row.get("stage_state"),
        "entry_quality": row.get("entry_quality"),
        "extension_risk": row.get("extension_risk"),
        "risk_quality": row.get("risk_quality"),
        "reasons": row.get("reasons") if isinstance(row.get("reasons"), list) else [],
    }


def _ai_infra_enrich_theme_family(row: dict[str, Any]) -> dict[str, Any]:
    theme_family = str(row.get("theme_family") or "").strip()
    if theme_family and theme_family.lower() != "unclassified":
        return row
    ticker = str(row.get("ticker") or "").upper()
    derived = _AI_INFRA_TICKER_THEME_FAMILY.get(ticker)
    if not derived:
        return row
    enriched = dict(row)
    enriched["theme_family"] = derived
    return enriched


def _ai_infra_theme_counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        theme_family = str(row.get("theme_family") or "unclassified").strip() or "unclassified"
        counts[theme_family] = counts.get(theme_family, 0) + 1
    return counts


def _ai_infra_theme_queue_summary(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    summary: dict[str, dict[str, int]] = {}
    for row in rows:
        theme_family = str(row.get("theme_family") or "unclassified").strip() or "unclassified"
        queue = str(row.get("router_queue") or "unknown").strip() or "unknown"
        theme_bucket = summary.setdefault(theme_family, {})
        theme_bucket[queue] = theme_bucket.get(queue, 0) + 1
    return summary


def _ai_infra_theme_coverage(rows: list[dict[str, Any]], *, base: dict[str, Any]) -> dict[str, Any]:
    total = len(rows)
    missing = 0
    for row in rows:
        theme_family = str(row.get("theme_family") or "").strip()
        if not theme_family or theme_family.lower() == "unclassified":
            missing += 1
    coverage = dict(base)
    coverage["ticker_count"] = total
    coverage["missing_theme_family_count"] = missing
    coverage["theme_family_coverage_rate"] = round((total - missing) / total, 6) if total else 0.0
    coverage["review_required_theme_metadata_count"] = missing
    return coverage


def _ai_infra_trade_plan(row: dict[str, Any]) -> dict[str, Any]:
    queue = str(row.get("router_queue") or "")
    if queue == "structural_pullback_watch":
        trigger = "Wait for pullback trigger and fresh quote confirmation."
        posture = "watch_for_trigger"
    elif queue == "extended_do_not_chase":
        trigger = "Do not chase extension; monitor missed-runner cost only."
        posture = "observation_only"
    elif queue == "no_current_edge":
        trigger = "No entry trigger; revisit on setup/regime change."
        posture = "stand_down"
    else:
        trigger = "No execution trigger from monitor."
        posture = "observation_only"
    return {
        "posture": posture,
        "setup_family": (row.get("components") or {}).get("setup", {}).get("setup_family") or row.get("setup_state") or "--",
        "trigger": trigger,
        "invalidation": "Monitor is not a broker/order instruction.",
        "expected_hold": "not specified",
    }


def _read_paper_trading_summary(
    positions: dict[str, Any],
    trade_path: Path,
) -> dict[str, Any]:
    open_cost_basis = 0.0
    open_market_value = 0.0
    open_positions = 0
    position_rows: list[dict[str, Any]] = []
    if isinstance(positions, dict):
        for ticker, row in positions.items():
            if not isinstance(row, dict):
                continue
            quantity = _float_or_none(row.get("quantity") or row.get("shares") or row.get("share_count")) or 0.0
            entry_price = _float_or_none(row.get("entry_price")) or 0.0
            current_mark = _float_or_none(row.get("current_mark") or row.get("mark") or row.get("current_price")) or entry_price
            cost_basis = quantity * entry_price
            market_value = quantity * current_mark
            open_cost_basis += cost_basis
            open_market_value += market_value
            open_positions += 1
            position_rows.append(
                {
                    "ticker": str(ticker or row.get("ticker") or "").upper(),
                    "quantity": round(quantity, 6),
                    "cost_basis": round(cost_basis, 2),
                    "market_value": round(market_value, 2),
                    "unrealized_pnl": round(market_value - cost_basis, 2),
                }
            )

    realized_pnl = 0.0
    closed_trade_count = 0
    buy_notional = 0.0
    buy_trade_count = 0
    if trade_path.exists():
        try:
            lines = trade_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        seen_trade_ids: set[str] = set()
        for line in lines:
            if not line.strip():
                continue
            try:
                trade = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(trade, dict):
                continue
            trade_id = str(trade.get("paper_trade_id") or "")
            if trade_id and trade_id in seen_trade_ids:
                continue
            if trade_id:
                seen_trade_ids.add(trade_id)
            side = str(trade.get("side") or "").upper()
            quantity = _float_or_none(trade.get("quantity") or trade.get("shares") or trade.get("share_count")) or 0.0
            fill = _float_or_none(trade.get("simulated_fill_price") or trade.get("fill_price")) or 0.0
            notional = _float_or_none(trade.get("target_notional"))
            if notional is None and quantity > 0 and fill > 0:
                notional = quantity * fill
            if side == "BUY":
                buy_trade_count += 1
                buy_notional += float(notional or 0.0)
            elif side == "SELL":
                pnl = _float_or_none(trade.get("realized_pnl"))
                if pnl is not None:
                    realized_pnl += pnl
                    closed_trade_count += 1

    unrealized_pnl = open_market_value - open_cost_basis
    total_pnl = realized_pnl + unrealized_pnl
    return {
        "open_positions": open_positions,
        "open_cost_basis": round(open_cost_basis, 2),
        "open_market_value": round(open_market_value, 2),
        "unrealized_pnl": round(unrealized_pnl, 2),
        "realized_pnl": round(realized_pnl, 2),
        "total_pnl": round(total_pnl, 2),
        "total_return_on_open_cost_basis": round(total_pnl / open_cost_basis, 6) if open_cost_basis > 0 else None,
        "unrealized_return_on_open_cost_basis": round(unrealized_pnl / open_cost_basis, 6) if open_cost_basis > 0 else None,
        "cumulative_buy_notional": round(buy_notional, 2),
        "buy_trade_count": buy_trade_count,
        "closed_trade_count": closed_trade_count,
        "positions": position_rows,
    }


def _read_latest_daily_selector_artifact_summary(runtime_dir: Path) -> dict[str, Any] | None:
    payload = latest_live_daily_selector_artifact(runtime_dir)
    if not payload:
        return None
    return {
        "artifact_type": payload.get("artifact_type"),
        "selector_model": payload.get("selector_model"),
        "as_of": payload.get("as_of"),
        "generated_at": payload.get("generated_at"),
        "source": payload.get("source"),
        "candidate_count": payload.get("candidate_count"),
        "skipped_count": payload.get("skipped_count"),
        "pit_decision_fields_only": payload.get("pit_decision_fields_only"),
        "selector_lock": _selector_lock_dashboard_summary(payload.get("selector_lock")),
        "path": str(runtime_dir / "latest_daily_selector_artifact.json"),
    }


def _read_setup_maturity_artifact_summary() -> dict[str, Any] | None:
    path = _REPO_ROOT / "runtime" / "pool_intelligence" / "setup_maturity_shadow.json"
    payload = _read_json_object(path)
    if not payload:
        return None
    setups = payload.get("setups")
    setup_rows = setups if isinstance(setups, list) else []
    label_counts = Counter(str(row.get("setup_label") or "MISSING") for row in setup_rows if isinstance(row, dict))
    stage_counts = Counter(str(row.get("stage") or "MISSING") for row in setup_rows if isinstance(row, dict))
    return {
        "artifact_name": payload.get("artifact_name"),
        "as_of": payload.get("as_of"),
        "available": True,
        "generated_at": payload.get("generated_at"),
        "observation_only": payload.get("observation_only"),
        "participates_in_recommendation": payload.get("participates_in_recommendation"),
        "path": str(path),
        "selector_gate_enabled": payload.get("selector_gate_enabled"),
        "stage_artifact_source": payload.get("stage_artifact_source"),
        "setup_count": len(setup_rows),
        "setup_label_counts": dict(label_counts),
        "stage_counts": dict(stage_counts),
    }


def _selector_lock_dashboard_summary(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    return {
        "source": value.get("source"),
        "active": value.get("active"),
        "review_policy": value.get("review_policy"),
        "lock_days": value.get("lock_days"),
        "daily_scan_symbols": value.get("daily_scan_symbols") or [],
        "retained_symbols": value.get("retained_symbols") or [],
        "expired_symbols": value.get("expired_symbols") or [],
        "selected_symbols": value.get("selected_symbols") or [],
    }


def _read_shadow_validation_lanes() -> dict[str, Any] | None:
    path = _REPO_ROOT / "data" / "dashboard_v2" / "phase12e_bridge_validation.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    lanes = payload.get("shadow_validation_lanes")
    return lanes if isinstance(lanes, dict) else None


def _read_world_context_tracking_lanes() -> dict[str, Any] | None:
    path = _REPO_ROOT / "data" / "dashboard_v2" / "phase12e_bridge_validation.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    lanes = payload.get("world_context_tracking_lanes")
    return lanes if isinstance(lanes, dict) else None


def _read_orders_since_yesterday(path: Path, *, as_of: datetime) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    normalized_as_of = as_of if as_of.tzinfo is not None else as_of.replace(tzinfo=timezone.utc)
    cutoff = normalized_as_of.date() - timedelta(days=1)
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        trade_id = str(row.get("paper_trade_id") or "")
        if trade_id and trade_id in seen:
            continue
        trade_date = _shadow_trade_date(row)
        if trade_date is None or trade_date < cutoff:
            continue
        if trade_id:
            seen.add(trade_id)
        rows.append(
            {
                "timestamp": row.get("timestamp"),
                "ticker": row.get("ticker"),
                "side": row.get("side"),
                "deployment_class": row.get("deployment_class"),
                "execution_tier": row.get("execution_tier"),
                "initial_position_pct": row.get("initial_position_pct"),
                "simulated_fill_price": row.get("simulated_fill_price"),
                "paper_trade_id": row.get("paper_trade_id"),
            }
        )
    return sorted(rows, key=lambda row: str(row.get("timestamp") or ""), reverse=True)


def _current_report_orders(
    payload: dict[str, Any],
    ledger_path: Path,
    *,
    as_of: datetime,
) -> list[dict[str, Any]]:
    report_orders = payload.get("orders_since_yesterday")
    if isinstance(report_orders, list):
        return [dict(row) for row in report_orders if isinstance(row, dict)]
    return _read_orders_since_yesterday(ledger_path, as_of=as_of)


def _shadow_trade_date(row: dict[str, Any]) -> date | None:
    raw_date = row.get("entry_date") or row.get("exit_date")
    if raw_date:
        try:
            return date.fromisoformat(str(raw_date))
        except ValueError:
            return None
    raw_timestamp = row.get("timestamp")
    if not raw_timestamp:
        return None
    try:
        return datetime.fromisoformat(str(raw_timestamp).replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _shadow_report_timestamp(payload: dict[str, Any]) -> datetime:
    run_metadata = payload.get("run_metadata") if isinstance(payload.get("run_metadata"), dict) else {}
    candidates = (
        run_metadata.get("finished_at"),
        run_metadata.get("started_at"),
        run_metadata.get("run_id"),
        payload.get("run_id"),
        payload.get("generated_at"),
    )
    for raw in candidates:
        if not raw:
            continue
        try:
            return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            continue
    return datetime.now(timezone.utc)


def _phase13_shadow_snapshot_freshness(
    payload: dict[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Describe freshness of the full Phase13 snapshot, not just quote cache."""
    if not payload:
        return {
            "status": "missing",
            "reason": "shadow_daily_report_missing",
            "snapshot_time": None,
            "freshness_seconds": None,
            "max_fresh_seconds": None,
        }
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    snapshot_ts = _shadow_report_timestamp(payload).astimezone(timezone.utc)
    freshness_seconds = max(0.0, (now_utc - snapshot_ts).total_seconds())
    decision_interval = _float_or_none(payload.get("decision_refresh_interval"))
    if decision_interval is None:
        profile = payload.get("lester_engine_profile") if isinstance(payload.get("lester_engine_profile"), dict) else {}
        minutes = _float_or_none(profile.get("trade_judgment_cadence_minutes") or profile.get("observation_cadence_minutes"))
        decision_interval = minutes * 60 if minutes is not None else 1800.0
    max_fresh_seconds = float(decision_interval) + 120.0
    ny = ZoneInfo("America/New_York")
    today_ny = now_utc.astimezone(ny).date()
    snapshot_day_ny = snapshot_ts.astimezone(ny).date()
    report_date = _phase13_report_date(payload)
    last_regular_session = _last_us_equity_regular_session_on_or_before(today_ny)
    next_regular_session = _next_us_equity_regular_session_after(today_ny)
    no_session_gap = bool(
        report_date is not None
        and report_date != today_ny
        and not _has_us_equity_regular_session_after(report_date, today_ny)
    )
    if no_session_gap:
        status = "current"
        reason = "no_regular_session_since_report"
    elif report_date is not None and report_date != today_ny:
        status = "stale"
        reason = "report_date_not_today"
    elif snapshot_day_ny != today_ny and not (
        report_date is not None
        and report_date == today_ny
        and not _is_us_equity_regular_session(today_ny)
    ):
        status = "stale"
        reason = "snapshot_not_today"
    elif freshness_seconds > max_fresh_seconds:
        status = "stale"
        reason = "snapshot_age_exceeds_decision_cadence"
    else:
        status = "current"
        reason = "snapshot_current"
    return {
        "status": status,
        "reason": reason,
        "snapshot_time": snapshot_ts.isoformat(),
        "report_date": report_date.isoformat() if report_date else None,
        "freshness_seconds": round(freshness_seconds, 3),
        "max_fresh_seconds": round(max_fresh_seconds, 3),
        "decision_refresh_interval": int(decision_interval),
        "quote_cache_only": False,
        "market_calendar": "us_equities_regular_session",
        "last_regular_session": last_regular_session.isoformat() if last_regular_session else None,
        "next_regular_session": next_regular_session.isoformat(),
        "no_session_gap": no_session_gap,
    }


def _phase13_report_date(payload: dict[str, Any]) -> date | None:
    raw = payload.get("date")
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None


def _has_us_equity_regular_session_after(start: date, end: date) -> bool:
    cursor = start + timedelta(days=1)
    while cursor <= end:
        if _is_us_equity_regular_session(cursor):
            return True
        cursor += timedelta(days=1)
    return False


def _last_us_equity_regular_session_on_or_before(value: date) -> date | None:
    cursor = value
    for _ in range(10):
        if _is_us_equity_regular_session(cursor):
            return cursor
        cursor -= timedelta(days=1)
    return None


def _next_us_equity_regular_session_after(value: date) -> date:
    cursor = value + timedelta(days=1)
    for _ in range(10):
        if _is_us_equity_regular_session(cursor):
            return cursor
        cursor += timedelta(days=1)
    return cursor


def _is_us_equity_regular_session(value: date) -> bool:
    if value.weekday() >= 5:
        return False
    return value not in _us_equity_market_holidays(value.year)


def _us_equity_market_holidays(year: int) -> set[date]:
    independence_day = _observed_fixed_holiday(year, 7, 4)
    return {
        _observed_fixed_holiday(year, 1, 1),
        _nth_weekday(year, 1, 0, 3),  # Martin Luther King Jr. Day
        _nth_weekday(year, 2, 0, 3),  # Washington's Birthday
        _good_friday(year),
        _last_weekday(year, 5, 0),  # Memorial Day
        _observed_fixed_holiday(year, 6, 19),  # Juneteenth
        independence_day,
        _nth_weekday(year, 9, 0, 1),  # Labor Day
        _nth_weekday(year, 11, 3, 4),  # Thanksgiving
        _observed_fixed_holiday(year, 12, 25),
    }


def _observed_fixed_holiday(year: int, month: int, day: int) -> date:
    value = date(year, month, day)
    if value.weekday() == 5:
        return value - timedelta(days=1)
    if value.weekday() == 6:
        return value + timedelta(days=1)
    return value


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    cursor = date(year, month, 1)
    while cursor.weekday() != weekday:
        cursor += timedelta(days=1)
    return cursor + timedelta(days=7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    cursor = date(year, month + 1, 1) - timedelta(days=1) if month < 12 else date(year, 12, 31)
    while cursor.weekday() != weekday:
        cursor -= timedelta(days=1)
    return cursor


def _good_friday(year: int) -> date:
    # Anonymous Gregorian algorithm for Easter Sunday; Good Friday is two days earlier.
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day) - timedelta(days=2)


def _read_shadow_quote_cache_summary(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    quotes = payload.get("quotes") if isinstance(payload, dict) else None
    return {
        "last_quote_update": payload.get("last_quote_update"),
        "quote_refresh_interval": payload.get("quote_refresh_interval"),
        "decision_refresh_interval": payload.get("decision_refresh_interval"),
        "quote_cache_quote_count": len(quotes) if isinstance(quotes, dict) else 0,
    }


# Cards graded before this ET wall-clock time carry overnight context; once the
# boundary passes they are re-graded with intraday context. Matches the
# scheduler's MORNING_BRIEFING_TIME premarket re-grade.
_SCORECARD_PREMARKET_REFRESH_ET = dt_time(9, 25)


def _ensure_shadow_live_scorecard_fresh(
    *, as_of: date, now_et: datetime | None = None
) -> dict[str, Any]:
    latest, generated_at = _latest_scorecard_meta()
    # Fresh only when the latest scorecard already covers the current trading day
    # (0 business days elapsed). A one-trading-day-old scorecard is stale and must
    # be re-graded; weekends/holidays count as 0 elapsed so they stay fresh.
    # Additionally, a same-day card graded before the premarket boundary (e.g. a
    # midnight build) is stale once the boundary passes: it misses morning
    # catalyst/news context and must be re-graded once with intraday inputs.
    stale_reason: str | None = None
    if latest is None or _business_days_between(latest, as_of) >= 1:
        stale_reason = "scorecard_stale"
    elif latest == as_of and generated_at is not None:
        ny = ZoneInfo("America/New_York")
        boundary = datetime.combine(as_of, _SCORECARD_PREMARKET_REFRESH_ET, tzinfo=ny)
        now_ny = now_et if now_et is not None else datetime.now(ny)
        if now_ny >= boundary and generated_at.astimezone(ny) < boundary:
            stale_reason = "scorecard_premarket_stale"
    if stale_reason is None:
        return {
            "refreshed": False,
            "latest_as_of": latest.isoformat(),
            "required_as_of": as_of.isoformat(),
            "reason": "scorecard_fresh",
        }
    try:
        result = _build_opportunity_scorecard_sync(None, refresh=True)
    except Exception as exc:
        return {
            "refreshed": False,
            "latest_as_of": latest.isoformat() if latest else None,
            "required_as_of": as_of.isoformat(),
            "reason": "scorecard_refresh_failed",
            "error": str(exc),
        }
    scorecard = result.get("scorecard") if isinstance(result, dict) else {}
    refreshed_as_of = _parse_dashboard_date(scorecard.get("as_of") if isinstance(scorecard, dict) else None)
    return {
        "refreshed": True,
        "latest_as_of": latest.isoformat() if latest else None,
        "refreshed_as_of": refreshed_as_of.isoformat() if refreshed_as_of else None,
        "required_as_of": as_of.isoformat(),
        "reason": stale_reason,
        "candidate_count": result.get("candidate_count") if isinstance(result, dict) else None,
    }


def _latest_scorecard_meta() -> tuple[date | None, datetime | None]:
    try:
        latest = _scorecard_store.get_latest()
    except Exception:
        return None, None
    if not isinstance(latest, dict):
        return None, None
    as_of = _parse_dashboard_date(latest.get("as_of"))
    generated_at: datetime | None = None
    raw_generated = latest.get("generated_at")
    if isinstance(raw_generated, str):
        try:
            generated_at = datetime.fromisoformat(raw_generated)
        except ValueError:
            generated_at = None
    if generated_at is not None and generated_at.tzinfo is None:
        generated_at = generated_at.replace(tzinfo=timezone.utc)
    return as_of, generated_at


def _parse_dashboard_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _business_days_between(start: date, end: date) -> int:
    if start > end:
        return -1
    current = start
    elapsed = 0
    while current < end:
        current += timedelta(days=1)
        if current.weekday() < 5:
            elapsed += 1
    return elapsed


def _phase13_quote_refresh_tickers(*, limit: int = 20) -> list[str]:
    tickers: list[str] = []
    tickers.extend(_current_universe_seen_tickers("shadow_live_seen"))
    tickers.extend(_current_universe_seen_tickers("quote_available"))

    runtime_dir = _REPO_ROOT / "runtime" / "shadow_live" / "phase13"
    for row in _read_recent_jsonl(runtime_dir / "shadow_signal_ledger.jsonl", limit=limit * 3):
        ticker = str(row.get("ticker") or "").upper().strip()
        if ticker:
            tickers.append(ticker)

    positions = _read_shadow_positions(runtime_dir / "shadow_positions.json")
    if isinstance(positions, dict):
        tickers.extend(str(ticker or "").upper().strip() for ticker in positions.keys())

    tickers.extend(_latest_scorecard_candidate_tickers())
    return [ticker for ticker in dict.fromkeys(tickers) if ticker][:limit]


def _current_universe_dashboard_payload() -> dict[str, Any]:
    payload = load_current_universe(_CURRENT_UNIVERSE_PATH)
    if not payload:
        return {
            "available": False,
            "message": "current_universe.json has not been generated yet.",
            "path": str(_CURRENT_UNIVERSE_PATH),
            "coverage_report": {},
            "universe": [],
            "mrvl": None,
        }
    universe = payload.get("universe") if isinstance(payload.get("universe"), list) else []
    mrvl = next(
        (
            row
            for row in universe
            if isinstance(row, dict) and str(row.get("ticker") or "").upper() == "MRVL"
        ),
        None,
    )
    return {
        **payload,
        "available": True,
        "path": str(_CURRENT_UNIVERSE_PATH),
        "mrvl": mrvl,
    }


@app.get("/phase91-review", include_in_schema=False)
def phase91_review_page() -> FileResponse:
    return FileResponse(
        str(web_dir / "phase91_review.html"),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


@app.get("/phase91-review/data")
def phase91_review_data() -> dict[str, Any]:
    repo_root = Path(__file__).resolve().parents[3]
    return build_phase91_review_bundle(repo_root)


@app.post("/data/chat")
def data_chat(req: DataChatRequest) -> dict:
    message = req.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="message is required")
    return data_chat_service.handle_query(message)


@app.post("/investment/chat")
def investment_chat(req: InvestmentChatRequest) -> dict:
    message = req.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="message is required")
    try:
        return investment_chat_service.handle_message(message)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/investment/price/{ticker}")
def investment_price(ticker: str) -> dict:
    return price_service.get_current_price(ticker)


@app.get("/investment/verified-research/{ticker}")
def investment_verified_research(ticker: str) -> dict:
    brief = research_service.build_research_brief(ticker)
    verification = verification_service.verify_research_brief(brief)
    return {"research": brief, "verification": verification}


@app.post("/investment/verify-event")
def investment_verify_event(req: VerificationRequest) -> dict:
    if not req.claim.strip():
        raise HTTPException(status_code=400, detail="claim is required")
    return verification_service.verify_claim(
        claim=req.claim,
        ticker=req.ticker,
        sources=[source.model_dump() for source in req.sources],
    )


@app.get("/investment/research/{ticker}")
def investment_research(ticker: str) -> dict:
    return research_service.build_research_brief(ticker)


@app.get("/investment/earnings/intelligence/{ticker}")
def investment_earnings_intelligence(ticker: str) -> dict:
    return research_service.build_earnings_intelligence(ticker)


@app.post("/investment/report")
def investment_report(req: InvestmentReportRequest) -> dict:
    return report_service.generate_current_report(**req.model_dump())


@app.get("/investment/discovery/hidden-gems")
def investment_hidden_gems(limit: int = 5) -> list[dict]:
    return report_service.discover_hidden_gems(limit=limit)


@app.get("/investment/gems/candidates")
def gem_candidates(
    top_n: int = 5,
    lookback_days: int = 126,
    exclude_owned: bool = True,
) -> dict:
    """Return current top momentum candidates scored as-of today."""
    excluded: set[str] = set()
    if exclude_owned:
        try:
            positions = portfolio_service.get_positions()
            excluded = {p["ticker"] for p in positions}
        except Exception:
            pass
    return gem_backtest_service.get_current_candidates(
        top_n=top_n,
        lookback_days=lookback_days,
        excluded_tickers=excluded,
    )


@app.get("/investment/gems/{ticker}")
def investment_gem_thesis(ticker: str):
    candidate = small_cap_research_service.get_by_ticker(ticker.upper())
    if candidate is None:
        raise HTTPException(status_code=404, detail=f"{ticker.upper()} not found in small-cap cache")
    return {
        "ticker": candidate.ticker,
        "market_cap_b": round(candidate.market_cap / 1_000_000_000, 2),
        "momentum_score": candidate.momentum_score,
        "quick_take": candidate.quick_take,
        "thesis": candidate.thesis,
        "cached_at": candidate.cached_at,
    }


@app.post("/investment/portfolio/positions")
def add_investment_position(req: PositionRequest) -> dict:
    return portfolio_service.add_position(**req.model_dump())


@app.get("/investment/portfolio")
def investment_portfolio(refresh_prices: bool = True) -> list[dict]:
    return portfolio_service.get_portfolio(refresh_prices=refresh_prices)


@app.get("/investment/portfolio/summary")
def investment_portfolio_summary(refresh_prices: bool = True) -> dict:
    return portfolio_service.get_portfolio_summary(refresh_prices=refresh_prices)


@app.delete("/investment/portfolio/positions/{ticker}")
def remove_investment_position(ticker: str) -> dict:
    try:
        return portfolio_service.remove_position(ticker)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/investment/calculate/trade-pnl")
def investment_trade_pnl(req: TradePnlRequest) -> dict:
    return calculate_trade_pnl(**req.model_dump())


@app.post("/investment/calculate/hypothetical")
def investment_hypothetical(req: HypotheticalRequest) -> dict:
    return calculate_hypothetical(price_provider=price_service, **req.model_dump())


@app.post("/investment/calculate/projection")
def investment_projection(req: ProjectionRequest) -> dict:
    return project_future_value(**req.model_dump())


@app.post("/investment/calculate/goal")
def investment_goal_projection(req: GoalProjectionRequest) -> dict:
    return project_to_goal(**req.model_dump())


@app.post("/investment/tax/capital-gains")
def investment_capital_gains_tax(req: CapitalGainsTaxRequest) -> dict:
    return calculate_capital_gains_tax(**req.model_dump())


@app.post("/investment/tax/dividend")
def investment_dividend_tax(req: DividendTaxRequest) -> dict:
    return calculate_dividend_tax(**req.model_dump())


@app.post("/investment/tax/summary")
def investment_nra_tax_summary(req: NraTaxSummaryRequest) -> dict:
    return generate_nra_tax_summary(**req.model_dump())


# ── Alerts ────────────────────────────────────────────────────────────────────

class AlertRequest(BaseModel):
    ticker: str
    target_price: float
    condition: str = "above"
    note: str = ""


class StopLossRequest(BaseModel):
    ticker: str
    drop_pct: float
    avg_cost: float


@app.post("/investment/alerts")
def create_alert(req: AlertRequest) -> dict:
    return alert_service.set_price_alert(**req.model_dump())


@app.post("/investment/alerts/stop-loss")
def create_stop_loss(req: StopLossRequest) -> dict:
    return alert_service.set_stop_loss(**req.model_dump())


@app.get("/investment/alerts")
def list_alerts() -> list[dict]:
    return alert_service.list_active_alerts()


@app.post("/investment/alerts/check")
def check_alerts() -> list[dict]:
    """Check all active alerts against current portfolio prices."""
    summary = portfolio_service.get_portfolio_summary(refresh_prices=True)
    prices = {p["ticker"]: float(p["current_price"]) for p in summary.get("positions", [])}
    return alert_service.check_and_fire(prices)


@app.delete("/investment/alerts/{alert_id}")
def delete_alert(alert_id: str) -> dict:
    deleted = alert_service.delete_alert(alert_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Alert not found.")
    return {"deleted": True, "alert_id": alert_id}


# ── Trades ────────────────────────────────────────────────────────────────────

class SellRequest(BaseModel):
    ticker: str
    shares: float
    price: float
    trade_date: str | None = None
    notes: str = ""


@app.post("/investment/trades/sell")
def record_sell(req: SellRequest) -> dict:
    return trade_service.record_sell(**req.model_dump())


@app.get("/investment/trades")
def list_trades(ticker: str | None = None, year: int | None = None) -> list[dict]:
    return trade_service.get_trades(ticker=ticker, year=year)


@app.get("/investment/trades/realized-pnl")
def realized_pnl(year: int | None = None) -> dict:
    return trade_service.realized_pnl_summary(year=year)


# ── Export ────────────────────────────────────────────────────────────────────

@app.get(
    "/investment/export/portfolio",
    response_class=PlainTextResponse,
    responses={200: {"content": {"text/csv": {}}}},
)
def export_portfolio(refresh_prices: bool = False) -> PlainTextResponse:
    """Download current portfolio as CSV (P&L included).

    Pass ``?refresh_prices=true`` to fetch live prices before export.
    Defaults to false to avoid rate-limit issues when just archiving data.
    """
    csv_text = export_service.portfolio_csv(refresh_prices=refresh_prices)
    return PlainTextResponse(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=portfolio.csv"},
    )


@app.get(
    "/investment/export/trades",
    response_class=PlainTextResponse,
    responses={200: {"content": {"text/csv": {}}}},
)
def export_trades(
    ticker: str | None = None,
    year: int | None = None,
) -> PlainTextResponse:
    """Download trade ledger as CSV, optionally filtered by ticker and/or year."""
    csv_text = export_service.trades_csv(ticker=ticker, year=year)
    fname = "trades"
    if ticker:
        fname += f"_{ticker.upper()}"
    if year:
        fname += f"_{year}"
    return PlainTextResponse(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={fname}.csv"},
    )


@app.get(
    "/investment/export/realized-pnl",
    response_class=PlainTextResponse,
    responses={200: {"content": {"text/csv": {}}}},
)
def export_realized_pnl(year: int | None = None) -> PlainTextResponse:
    """Download FIFO realized P&L report as CSV."""
    csv_text = export_service.realized_pnl_csv(year=year)
    fname = f"realized_pnl_{year}" if year else "realized_pnl_all"
    return PlainTextResponse(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={fname}.csv"},
    )


# ── Snapshots ─────────────────────────────────────────────────────────────────

@app.post("/investment/snapshots/capture")
def capture_snapshot() -> dict:
    return snapshot_service.daily_snapshot(refresh_prices=True)


@app.get("/investment/snapshots/history")
def snapshot_history(days: int = 90) -> list[dict]:
    return snapshot_service.get_history(days=days)


@app.get("/investment/snapshots/performance")
def snapshot_performance() -> dict:
    return snapshot_service.performance_summary()


# ── Benchmark comparison ───────────────────────────────────────────────────────

@app.get("/investment/benchmark")
def investment_benchmark(benchmark: str = "QQQ") -> dict:
    """Compare portfolio period returns against a benchmark ticker.

    Returns per-period portfolio return, benchmark return, and alpha for
    1W / 1M / 3M / 6M / YTD / inception.

    Requires at least one daily snapshot to exist (POST /investment/snapshots/capture).

    Example:
        GET /investment/benchmark           → compare vs QQQ (default)
        GET /investment/benchmark?benchmark=SPY  → compare vs SPY
    """
    perf = snapshot_service.performance_summary()
    if "error" in perf:
        raise HTTPException(status_code=404, detail=perf["error"])
    return benchmark_service.compare(perf, benchmark=benchmark)


# ── Earnings & Events ─────────────────────────────────────────────────────────

@app.get("/investment/calendar")
def investment_calendar(days_ahead: int = 60) -> dict:
    summary = portfolio_service.get_portfolio_summary(refresh_prices=False)
    tickers = [p["ticker"] for p in summary.get("positions", [])]
    return earnings_service.full_calendar(tickers, days_ahead=days_ahead)


@app.get("/investment/calendar/macro")
def macro_events(days_ahead: int = 30) -> list[dict]:
    return earnings_service.upcoming_macro_events(days_ahead=days_ahead)


@app.post("/investment/macro-events/interpret")
def interpret_macro_event(req: MacroEventInterpretRequest) -> dict[str, Any]:
    try:
        return macro_event_engine.interpret_release(
            event_type=req.event_type,
            actual_value=req.actual_value,
            consensus_value=req.consensus_value,
            previous_value=req.previous_value,
            released_at=req.released_at,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/investment/macro-events/{event_id}/reactions")
def record_macro_event_reactions(
    event_id: str,
    req: MacroEventReactionsRequest,
) -> dict[str, Any]:
    try:
        return macro_event_engine.record_market_reactions(
            event_id=event_id,
            reactions=req.reactions,
            benchmark_reactions=req.benchmark_reactions,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/investment/experience/latest")
def experience_replay_latest(limit: int = 100) -> list[dict[str, Any]]:
    return experience_replay_service.latest(limit=limit)


@app.get("/investment/experience/patterns")
def experience_replay_patterns(min_sample_size: int = 1, limit: int = 200) -> list[dict[str, Any]]:
    return experience_replay_service.patterns(min_sample_size=min_sample_size, limit=limit)


@app.get("/investment/experience/patterns/best")
def experience_replay_best_patterns(
    min_sample_size: int = 1,
    limit: int = 50,
    eligible_only: bool = False,
) -> list[dict[str, Any]]:
    return experience_replay_service.best_patterns(
        min_sample_size=min_sample_size,
        limit=limit,
        eligible_only=eligible_only,
    )


@app.get("/investment/experience/patterns/worst")
def experience_replay_worst_patterns(
    min_sample_size: int = 1,
    limit: int = 50,
    eligible_only: bool = False,
) -> list[dict[str, Any]]:
    return experience_replay_service.worst_patterns(
        min_sample_size=min_sample_size,
        limit=limit,
        eligible_only=eligible_only,
    )


@app.get("/investment/experience/patterns/{pattern_key}")
def experience_replay_pattern_detail(pattern_key: str) -> dict[str, Any]:
    row = experience_replay_service.pattern(pattern_key)
    if row is None:
        raise HTTPException(status_code=404, detail="Pattern not found")
    return row


@app.get("/investment/experience/context/{context_key}")
def experience_replay_context(context_key: str) -> list[dict[str, Any]]:
    return experience_replay_service.patterns_for_context(context_key)


@app.post("/investment/experience/replay")
def experience_replay_probe(req: ExperienceReplayProbeRequest) -> dict[str, Any]:
    context = {
        "regime": req.regime,
        "rotation_alignment": req.rotation_alignment,
        "extension_score": req.extension_score,
        "sector_flow": req.sector_flow,
        "relative_strength": req.relative_strength,
    }
    return experience_replay_service.replay_probe(
        context,
        min_sample_size=req.min_sample_size,
    )


@app.get("/investment/regime-router/latest")
def regime_router_latest(limit: int = 20) -> list[dict[str, Any]]:
    return regime_router_service.latest(limit=limit)


# ── Market Events → Portfolio Impact Engine ───────────────────────────────────

@app.post("/investment/daily-brief/generate")
def generate_daily_brief(req: DailyBriefRequest) -> dict:
    summary = portfolio_service.get_portfolio_summary(refresh_prices=req.refresh_prices)
    allocation_plan = allocation_service.recommend_allocation(
        summary,
        cash_available=req.budget,
    )
    return daily_brief_service.generate(
        portfolio_summary=summary,
        allocation_plan=allocation_plan,
        top_n=req.top_n,
    )


def _generate_daily_plan(
    req: DailyPlanRequest,
    *,
    source: str = "daily_plan",
) -> dict:
    """Generate the simplified daily command plan used by the dashboard."""
    args = req.model_dump()
    if req.refresh_prices or req.sync_broker or req.reconcile_broker:
        args["fast_mode"] = False
    plan = weekly_plan_service.generate(
        plan_source=source,
        **args,
    )
    plan["world_model_record"] = _wm_analysis_recorder.record_weekly_plan(
        plan,
        source=source,
    )
    plan["agent_advice_record"] = agent_advice_ledger.record_weekly_plan(
        plan,
        source=source,
        relative_strength=plan.get("relative_strength"),
    )
    return plan


@app.post("/investment/daily-plan")
def generate_daily_plan(req: DailyPlanRequest) -> dict:
    """Generate the simplified daily command plan for this session."""
    return _generate_daily_plan(req, source="daily_plan")


@app.post("/investment/weekly-plan")
def generate_weekly_plan(req: WeeklyPlanRequest) -> dict:
    """Backward-compatible weekly-plan alias for existing clients."""
    return _generate_daily_plan(req, source="weekly_plan")


@app.get("/investment/daily-brief/latest")
def latest_daily_brief() -> dict:
    brief = daily_brief_service.get_latest()
    if brief is None:
        raise HTTPException(status_code=404, detail="No daily action brief found.")
    return brief


@app.get("/investment/daily-brief/history")
def daily_brief_history(days: int = 7) -> list[dict]:
    return daily_brief_service.get_history(days=days)


@app.post("/investment/market-story/generate")
async def generate_market_story(req: MarketStoryRequest | None = None) -> dict:
    req = req or MarketStoryRequest()
    portfolio_summary = req.portfolio_summary or portfolio_service.get_portfolio_summary(refresh_prices=False)
    daily_brief = req.daily_brief or {}
    result = await asyncio.to_thread(
        market_story_service.generate,
        portfolio_summary=portfolio_summary,
        daily_brief=daily_brief,
    )
    try:
        story_path = market_story_service.path_for(result["story_id"], "json")
        import json

        payload = json.loads(story_path.read_text())
        result["market_memory"] = market_memory_service.save_run(
            module="market_story",
            payload=payload,
            as_of=payload.get("as_of"),
            candidates=payload.get("events", []),
        )
    except Exception as exc:
        result["market_memory"] = {"status": "error", "reason": str(exc)}
    return result


@app.get("/investment/market-story/latest")
def latest_market_story() -> dict:
    story = market_story_service.latest()
    if story is None:
        raise HTTPException(status_code=404, detail="No market story has been generated yet.")
    return story


@app.get("/investment/market-interpretation/{ticker}")
def market_interpretation(ticker: str, as_of: str = "") -> dict:
    """Layer 2: explain how the market may interpret recent world events."""
    return market_interpretation_engine.interpret_ticker(
        ticker,
        as_of=as_of or None,
    )


@app.get("/investment/market-story/download/{story_id}")
def download_market_story(story_id: str, format: str = "markdown"):
    try:
        path = market_story_service.path_for(story_id, format)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Market story artifact not found.") from exc
    media_type = "application/json" if path.suffix == ".json" else "text/markdown"
    return FileResponse(path, media_type=media_type, filename=path.name)


@app.post("/investment/entry-timing/refresh")
def refresh_entry_timing(req: EntryTimingRequest) -> dict:
    return entry_timing_service.refresh(**req.model_dump())


@app.get("/investment/entry-timing/latest")
def latest_entry_timing() -> dict:
    advice = entry_timing_service.latest()
    if advice is None:
        raise HTTPException(status_code=404, detail="No entry timing advice found.")
    return advice


@app.get("/investment/entry-timing/history")
def entry_timing_history(limit: int = 24) -> list[dict]:
    return entry_timing_service.history(limit=limit)


# ── Signal Alpha Lab ──────────────────────────────────────────────────────────

@app.post("/investment/signals/backtest")
def run_signal_backtest(req: SignalBacktestRequest) -> dict:
    return signal_backtest_service.run_backtest(**req.model_dump())


@app.get("/investment/signals/summary")
def signal_summary(
    ticker: str | None = None,
    event_type: str | None = None,
    direction: str | None = None,
    horizon: str = "20d",
) -> list[dict]:
    return signal_backtest_service.summary(
        ticker=ticker,
        event_type=event_type,
        direction=direction,
        horizon=horizon,
    )


@app.get("/investment/signals/ranking")
def signal_ranking(horizon: str = "20d", min_sample_size: int = 1) -> list[dict]:
    return signal_backtest_service.ranking(
        horizon=horizon,
        min_sample_size=min_sample_size,
    )


@app.post("/investment/live-signals/capture")
def capture_live_signals(req: LiveSignalCaptureRequest) -> dict:
    return live_signal_journal_service.capture(**req.model_dump())


@app.post("/investment/live-signals/outcomes")
def update_live_signal_outcomes(req: LiveSignalOutcomeRequest) -> dict:
    return live_signal_journal_service.update_outcomes(benchmark=req.benchmark)


@app.get("/investment/live-signals/latest")
def latest_live_signals(limit: int = 20) -> list[dict]:
    return live_signal_journal_service.latest(limit=limit)


@app.get("/investment/agent-advice/latest")
def latest_agent_advice(limit: int = 50) -> list[dict]:
    return agent_advice_ledger.latest(limit=limit)


@app.get("/investment/agent-advice/opportunities")
def latest_agent_opportunities(limit: int = 100) -> list[dict]:
    return agent_advice_ledger.latest_opportunities(limit=limit)


@app.get("/investment/decision-journal/latest")
def latest_decision_journal(limit: int = 100) -> list[dict]:
    return agent_advice_ledger.decision_journal_latest(limit=limit)


@app.get("/investment/decision-journal/failures")
def decision_journal_failures(
    horizon: str = "20d",
    limit: int = 50,
    rank_max: int = 1,
) -> dict:
    return agent_advice_ledger.decision_journal_outcomes(
        kind="failures",
        horizon=horizon,
        limit=limit,
        rank_max=rank_max,
    )


@app.get("/investment/decision-journal/winners")
def decision_journal_winners(
    horizon: str = "20d",
    limit: int = 50,
    rank_max: int = 1,
) -> dict:
    return agent_advice_ledger.decision_journal_outcomes(
        kind="winners",
        horizon=horizon,
        limit=limit,
        rank_max=rank_max,
    )


@app.get("/investment/decision-journal/attribution")
def decision_journal_attribution(
    horizon: str = "20d",
    limit: int = 200,
    rank_max: int = 1,
) -> dict:
    return agent_advice_ledger.decision_journal_attribution(
        horizon=horizon,
        limit=limit,
        rank_max=rank_max,
    )


@app.get("/investment/decision-journal/{ticker}")
def decision_journal_for_ticker(ticker: str, limit: int = 100) -> list[dict]:
    return agent_advice_ledger.decision_journal_for_ticker(ticker, limit=limit)


@app.get("/investment/thesis/latest")
def latest_investment_theses(ticker: str = "", limit: int = 50) -> list[dict]:
    return _thesis_store.latest(ticker=ticker or None, limit=limit)


@app.get("/investment/thesis/{ticker}")
async def investment_thesis(
    ticker: str,
    as_of: str | None = None,
    persist: bool = True,
    refresh_scorecard: bool = False,
) -> dict:
    def _run() -> dict:
        rows = _candidate_rows_for_thesis(as_of=as_of, refresh_scorecard=refresh_scorecard)
        row = _candidate_row_for_ticker(ticker, rows)
        snapshot = _thesis_engine.build(
            ticker,
            as_of=as_of,
            candidate_row=row,
            persist=persist,
        )
        return snapshot.model_dump(mode="json")

    try:
        return await asyncio.to_thread(_run)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/investment/thesis/batch")
async def investment_thesis_batch(req: ThesisBatchRequest) -> dict:
    def _run() -> dict:
        rows = _candidate_rows_for_thesis(
            as_of=req.as_of,
            refresh_scorecard=req.refresh_scorecard,
        )
        requested = [t.upper().strip() for t in req.tickers if t.strip()]
        tickers = requested or [
            str(row.get("ticker") or "").upper()
            for row in rows
            if str(row.get("ticker") or "").strip()
        ]
        snapshots = _thesis_engine.build_batch(
            list(dict.fromkeys(tickers)),
            as_of=req.as_of,
            candidate_rows=rows,
            persist=req.persist,
        )
        return {
            "as_of": req.as_of or datetime.now(timezone.utc).date().isoformat(),
            "count": len(snapshots),
            "persisted": req.persist,
            "theses": [snapshot.model_dump(mode="json") for snapshot in snapshots],
        }

    try:
        return await asyncio.to_thread(_run)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def _candidate_rows_for_thesis(
    *,
    as_of: str | None,
    refresh_scorecard: bool,
) -> list[dict]:
    if refresh_scorecard:
        _build_opportunity_scorecard_sync(as_of, refresh=True)
    rows = _scorecard_store.get_candidates(as_of)
    if not rows and not refresh_scorecard:
        try:
            _build_opportunity_scorecard_sync(as_of, refresh=True)
            rows = _scorecard_store.get_candidates(as_of)
        except Exception:
            rows = []
    return rows


def _candidate_row_for_ticker(ticker: str, rows: list[dict]) -> dict:
    symbol = ticker.upper().strip()
    for row in rows:
        if str(row.get("ticker") or "").upper() == symbol:
            return row
    return {}


def _thesis_candidate_row_from_scorecard(
    ticker: str,
    row: dict,
    *,
    as_of: str | None,
    evidence_by_ticker: dict[str, object] | None = None,
    stored_candidates: list[dict] | None = None,
) -> dict:
    stored = _candidate_row_for_ticker(ticker, stored_candidates or [])
    if stored:
        return stored

    import dataclasses as _dc

    symbol = ticker.upper().strip()
    evidence = (evidence_by_ticker or {}).get(symbol, {})
    if _dc.is_dataclass(evidence) and not isinstance(evidence, type):
        evidence_dict = _dc.asdict(evidence)
    elif isinstance(evidence, dict):
        evidence_dict = evidence
    else:
        evidence_dict = {}
    score_fields = {
        key: row.get(key)
        for key in (
            "grade",
            "action",
            "alpha_score",
            "alpha_fallback_score",
            "catalyst_score",
            "adjusted_rs_score",
            "rs_score",
            "sector",
            "sector_flow_score",
        )
        if key in row
    }
    return {
        "id": f"opportunity-scorecard:{as_of or ''}:{symbol}",
        "ticker": symbol,
        "selected": 1 if str(row.get("grade") or "").upper() in {"S", "A", "B"} else 0,
        "grade": row.get("grade") or "",
        "action": row.get("action") or "",
        "score_json": json.dumps(score_fields),
        "evidence_json": json.dumps(evidence_dict),
    }


def _thesis_preview_from_snapshot(snapshot) -> dict:
    return {
        "thesis_id": snapshot.thesis_id,
        "thesis_score": round(float(snapshot.thesis.composite_score), 2),
        "thesis_confidence": round(float(snapshot.thesis.confidence), 3),
        "fundamentals": snapshot.fundamentals.model_dump(mode="json"),
        "event_ids": list(snapshot.events.persisted_event_ids),
        "bull_case": snapshot.thesis.bull_case,
        "bear_case": snapshot.thesis.bear_case,
        "contradiction_flags": list(snapshot.thesis.contradiction_flags),
        "recommendation": snapshot.thesis.recommendation,
        "confidence": round(float(snapshot.thesis.confidence), 3),
    }


def _attach_thesis_previews_to_scorecard_dict(
    scorecard: dict,
    *,
    evidence_by_ticker: dict[str, object] | None = None,
    stored_candidates: list[dict] | None = None,
) -> dict:
    as_of = scorecard.get("as_of")
    groups = ("s_opportunities", "a_opportunities", "b_opportunities", "c_watch")
    for group in groups:
        rows = scorecard.get(group) or []
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            ticker = str(row.get("ticker") or "").upper().strip()
            if not ticker:
                continue
            try:
                candidate_row = _thesis_candidate_row_from_scorecard(
                    ticker,
                    row,
                    as_of=as_of,
                    evidence_by_ticker=evidence_by_ticker,
                    stored_candidates=stored_candidates,
                )
                snapshot = _thesis_engine.build(
                    ticker,
                    as_of=as_of,
                    candidate_row=candidate_row,
                    persist=True,
                )
                preview = _thesis_preview_from_snapshot(snapshot)
                row["thesis_id"] = preview["thesis_id"]
                row["thesis_score"] = preview["thesis_score"]
                row["thesis_confidence"] = preview["thesis_confidence"]
                row["thesis_preview"] = preview
            except Exception as exc:
                row["thesis_preview_error"] = str(exc)
    return scorecard


@app.post("/investment/agent-advice/outcomes")
def update_agent_advice_outcomes(req: AgentAdviceOutcomeRequest) -> dict:
    return agent_advice_ledger.update_outcomes(benchmark=req.benchmark)


@app.get("/investment/agent-advice/expectancy")
def agent_advice_expectancy(
    horizon: str = "20d",
    min_sample_size: int = 30,
    ticker: str | None = None,
    action: str | None = None,
    source: str | None = None,
) -> dict:
    return agent_advice_ledger.expectancy(
        horizon=horizon,
        min_sample_size=min_sample_size,
        ticker=ticker,
        action=action,
        source=source,
    )


@app.get("/investment/agent-advice/attribution")
def agent_advice_attribution(
    table: str = "advice",
    group_by: str = "theme",
    horizon: str = "20d",
    min_sample_size: int = 10,
) -> dict:
    return agent_advice_ledger.attribution(
        table=table,
        group_by=group_by,
        horizon=horizon,
        min_sample_size=min_sample_size,
    )


@app.get("/investment/market/rotation")
def get_market_rotation() -> dict:
    """Current style rotation scores from ETF proxies."""
    return style_rotation_engine.analyze()


@app.get("/investment/market/relative-strength")
def get_relative_strength(tickers: str = "") -> dict:
    """RS scores for a comma-separated list of tickers.

    Example: /investment/market/relative-strength?tickers=NVDA,MSFT,AVGO,AMD
    """
    ticker_list = [t.strip().upper() for t in tickers.split(",") if t.strip()]
    if not ticker_list:
        ticker_list = ["NVDA", "AVGO", "AMD", "MRVL", "MSFT", "PLTR", "SMH"]
    return rs_engine.analyze(ticker_list)


@app.get("/investment/flow-intelligence")
def get_flow_intelligence(tickers: str = "") -> dict:
    """Standalone Flow Intelligence Engine signals.

    FIE is tactical flow/structure/risk context only. It is intentionally not
    wired into production alpha ranking until standalone contribution is tested.
    """
    ticker_list = [t.strip().upper() for t in tickers.split(",") if t.strip()]
    if not ticker_list:
        ticker_list = ["NVDA", "AVGO", "AMD", "MRVL", "MSFT", "PLTR", "SMH"]
    return flow_intelligence_engine.analyze_many(ticker_list)


@app.post("/investment/compression/compress-day")
async def compress_day(as_of: str | None = None):
    target = as_of or datetime.now(timezone.utc).date().isoformat()
    try:
        result = _compression_service.compress_day(target)
        return result
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/investment/compression/facts")
async def get_compressed_facts(as_of: str | None = None):
    target = as_of or datetime.now(timezone.utc).date().isoformat()
    try:
        facts = _wm_store.get_compressed_facts_for_date(target)
        return {"as_of": target, "facts": facts, "count": len(facts)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/investment/hypotheses")
async def list_hypotheses(status: str | None = None, limit: int = 50):
    try:
        hypotheses = _hypothesis_tracker.list_hypotheses(status=status, limit=limit)
        return {"hypotheses": hypotheses, "count": len(hypotheses)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/investment/hypotheses/active")
async def get_active_hypotheses():
    try:
        hypotheses = _hypothesis_tracker.get_active_hypotheses()
        return {"hypotheses": hypotheses, "count": len(hypotheses)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/investment/hypotheses/{hyp_id}")
async def get_hypothesis(hyp_id: str):
    hyp = _hypothesis_tracker.get_hypothesis(hyp_id)
    if hyp is None:
        raise HTTPException(status_code=404, detail="Hypothesis not found")
    outcomes = _hypothesis_tracker.get_outcomes_for_hypothesis(hyp_id)
    return {**hyp, "outcomes": outcomes}


@app.post("/investment/hypotheses/evaluate")
async def evaluate_hypotheses(as_of: str | None = None):
    target = as_of or datetime.now(timezone.utc).date().isoformat()
    try:
        summary = _hypothesis_evaluator.run_daily_evaluation(as_of=target)
        return summary
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/investment/hypotheses/{hyp_id}/status")
async def update_hypothesis_status_endpoint(hyp_id: str, status: str):
    try:
        _hypothesis_tracker.update_hypothesis_status(hyp_id, status=status)
        return {"updated": hyp_id, "status": status}
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Hypothesis not found: {hyp_id}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/investment/agent-paper-account/run")
def run_agent_paper_account(req: AgentPaperAccountRequest) -> dict:
    return agent_paper_account.run(benchmark=req.benchmark)


@app.get("/investment/agent-paper-account/summary")
def get_agent_paper_account_summary(benchmark: str = "QQQ") -> dict:
    return agent_paper_account.summary(benchmark=benchmark)


@app.get("/investment/agent-paper-account/positions")
def get_agent_paper_account_positions() -> list[dict]:
    return agent_paper_account.positions(mark=True)


@app.get("/investment/validation")
def get_validation() -> dict:
    """Return the latest system validation snapshot."""
    latest = validation_service.get_latest()
    if latest is None:
        return {
            "status": "red",
            "score_ic": None,
            "llm_lift_30d": None,
            "llm_lift_60d": None,
            "win_rate": None,
            "avg_return": None,
            "avg_r_multiple": None,
            "expectancy_r": None,
            "profit_factor": None,
            "alpha_vs_qqq_30d": None,
            "alpha_vs_qqq_60d": None,
            "alpha_vs_qqq_180d": None,
            "recommendation_count": 0,
        }
    return latest


@app.post("/investment/validation/run")
def run_validation() -> dict:
    """Trigger a fresh validation computation and return the snapshot."""
    return validation_service.run()


@app.post("/investment/gems/backtest")
def run_gem_backtest(req: GemBacktestRequest) -> dict:
    """Backtest hidden-gem discovery with walk-forward train/test.

    Supports optional risk controls via request body:
        stop_loss_pct, position_sizing, max_position_weight,
        max_consecutive_picks, transaction_cost_bps, slippage_bps.
    """
    try:
        return gem_backtest_service.run_walk_forward(**req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/investment/gems/backtest/scenarios")
def run_gem_backtest_scenarios(req: GemBacktestScenariosRequest) -> dict:
    """Run four preset risk scenarios and return a side-by-side comparison.

    Scenarios: baseline | stop_loss_15 | vol_sizing | full_controls.
    Returns a 'comparison' table plus full per-scenario results.
    """
    try:
        return gem_backtest_service.run_scenarios(**req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ── Stress Tests ──────────────────────────────────────────────────────────────

@app.get("/investment/scenarios")
def available_scenarios() -> list[dict]:
    return list_scenarios()


class ScenarioRequest(BaseModel):
    scenario_key: str | None = None
    custom_sp500_drop: float | None = None
    ticker_overrides: dict[str, float] | None = None


@app.post("/investment/scenarios/run")
def run_stress_test(req: ScenarioRequest) -> dict:
    summary = portfolio_service.get_portfolio_summary(refresh_prices=True)
    positions = summary.get("positions", [])
    return run_scenario(positions=positions, **req.model_dump())


# ── LLM Orchestrator ──────────────────────────────────────────────────────────

class OrchestratorRequest(BaseModel):
    question: str
    context: str = ""
    model: str | None = None   # override model per-request


@app.post("/investment/think")
def investment_think(req: OrchestratorRequest) -> dict:
    """Run the LLM orchestrator on a natural language question.

    The orchestrator calls tools automatically, synthesizes a structured
    recommendation, and saves the full decision trace.

    Example questions:
    - "今天NVDA跌了，我该不该加仓？"
    - "I have $5000. What should I buy?"
    - "What's my biggest risk right now?"
    - "Am I on track for $200k?"
    """
    if not req.question.strip():
        raise HTTPException(status_code=400, detail="question is required.")
    orch = orchestrator
    if req.model:
        # Per-request model override — creates a temporary orchestrator
        orch = Orchestrator(
            services=orchestrator.services,
            model=req.model,
            trace_store=orchestrator.trace_store,
        )
    return orch.run(req.question, extra_context=req.context)


@app.get("/investment/decisions")
def list_decisions(limit: int = 20) -> list[dict]:
    """Return the most recent orchestrator decision traces."""
    try:
        with portfolio_service.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, question, action, confidence, model_used, started_at
                FROM decisions
                ORDER BY started_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [portfolio_service.store.row_to_dict(r) for r in rows]
    except Exception:
        return []


# ── Scheduler status ──────────────────────────────────────────────────────────

@app.get("/investment/scheduler/status")
def scheduler_status() -> dict:
    """Show the next scheduled task fire times and current ET wall-clock time.

    The scheduler runs as a separate process, so this endpoint cannot read
    live job state from it. It returns the expected ET schedule — useful for
    verifying the schedule is configured correctly before starting the
    scheduler process.

    To start the scheduler:
        python -m v3.agents.investment.scheduler
    """
    from v3.agents.investment.scheduler import (
        DAILY_DIGEST_TIME,
        ET_TIMEZONE,
        MORNING_BRIEFING_TIME,
        V3_TA_HOURLY_ENABLED,
        V3_TA_PREMARKET_ENABLED,
        V3_TA_PREMARKET_TIME_ET,
        V3_TA_REFRESH_MINUTES,
        _now_et,
    )

    now_et = _now_et()

    return {
        "now_et": now_et.strftime("%Y-%m-%d %H:%M:%S %Z"),
        "utc_offset_hours": now_et.utcoffset().total_seconds() / 3600,  # type: ignore[union-attr]
        "timezone": ET_TIMEZONE,
        "scheduled_jobs": [
            {
                "name": "entry_timing_refresh",
                "et_time": "hourly",
                "days": "while scheduler is running",
            },
            {
                "name": "long_horizon_lane",
                "et_time": "19:00",
                "days": "Mon-Fri via launchd com.mypeice.long-horizon-lane, "
                        "decoupled from this scheduler's job chain since 2026-08-03",
            },
            {
                "name": "v3_tradingagents_hourly",
                "et_time": f"every {V3_TA_REFRESH_MINUTES}m",
                "days": "Mon-Fri regular market hours while scheduler is running",
                "enabled": V3_TA_HOURLY_ENABLED,
            },
            {
                "name": "v3_tradingagents_premarket",
                "et_time": V3_TA_PREMARKET_TIME_ET,
                "days": "Mon-Fri premarket while scheduler is running",
                "enabled": V3_TA_PREMARKET_ENABLED,
            },
            {
                "name": "morning_briefing",
                "et_time": MORNING_BRIEFING_TIME,
                "days": "Mon–Fri",
            },
            {
                "name": "daily_digest",
                "et_time": DAILY_DIGEST_TIME,
                "days": "Mon–Fri",
            },
            {
                "name": "monthly_report",
                "et_time": DAILY_DIGEST_TIME,
                "days": "1st of each month (fires inside daily_digest)",
            },
        ],
        "note": (
            "Start the scheduler with: "
            "python -m v3.agents.investment.scheduler"
        ),
    }


# ── Broker Integration (Phase 1 — read-only mock) ─────────────────────────────

class BrokerSyncRequest(BaseModel):
    sync_positions: bool = True
    sync_balances: bool = True
    sync_transactions: bool = True


class SchwabCodeExchangeRequest(BaseModel):
    code: str


@app.get("/investment/broker/schwab/auth/start")
def schwab_auth_start() -> dict:
    """Return the Schwab OAuth URL.

    Requires SCHWAB_APP_KEY, SCHWAB_APP_SECRET, and SCHWAB_CALLBACK_URL.
    """
    try:
        return {
            "configured": _schwab_client.is_configured(),
            "auth_url": _schwab_client.authorization_url(),
            "callback_url": _schwab_client.callback_url,
            "note": "Open auth_url, approve access, then Schwab redirects to callback.",
        }
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/investment/broker/schwab/auth/callback")
def schwab_auth_callback(code: str | None = None, state: str | None = None) -> RedirectResponse:
    """Exchange Schwab OAuth code for local tokens, then redirect to dashboard.

    The token file is stored locally and chmodded to 0600 when possible.
    """
    if not code:
        raise HTTPException(status_code=400, detail="Missing OAuth code.")
    try:
        _schwab_client.exchange_code(code)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Schwab token exchange failed: {exc}") from exc
    dashboard_url = os.getenv("DASHBOARD_URL", "https://127.0.0.1:8000/dashboard")
    return RedirectResponse(url=dashboard_url, status_code=302)


@app.post("/investment/broker/schwab/auth/exchange")
def schwab_auth_exchange(req: SchwabCodeExchangeRequest) -> dict:
    """Exchange a copied Schwab OAuth code when local HTTPS callback is awkward."""
    try:
        result = _schwab_client.exchange_code(req.code)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Schwab token exchange failed: {exc}") from exc
    return {
        "broker": "schwab",
        "connected": True,
        "token_status": result,
        "next_step": "Set SCHWAB_USE_REAL=1 and restart the API, then run sync analysis.",
    }


@app.get("/investment/market-data/schwab/auth/start")
def schwab_market_data_auth_start() -> dict:
    """Return the Schwab OAuth URL for Market Data / Layer 2 inputs."""
    try:
        return {
            "configured": _schwab_market_data_client.is_configured(),
            "auth_url": _schwab_market_data_client.authorization_url(state="mypeice-market-data"),
            "callback_url": _schwab_market_data_client.callback_url,
            "token_file": str(_schwab_market_data_client.token_path),
            "note": "Use this OAuth flow for Schwab Market Data endpoints used by Layer 2.",
        }
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/investment/market-data/schwab/auth/callback")
def schwab_market_data_auth_callback(code: str | None = None, state: str | None = None) -> RedirectResponse:
    """Exchange a Schwab Market Data OAuth code for local market-data tokens, then redirect to dashboard."""
    if not code:
        raise HTTPException(status_code=400, detail="Missing OAuth code.")
    try:
        _schwab_market_data_client.exchange_code(code)
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Schwab market data token exchange failed: {exc}",
        ) from exc
    dashboard_url = os.getenv("DASHBOARD_URL", "https://127.0.0.1:8000/dashboard")
    return RedirectResponse(url=dashboard_url, status_code=302)


@app.post("/investment/market-data/schwab/auth/exchange")
def schwab_market_data_auth_exchange(req: SchwabCodeExchangeRequest) -> dict:
    """Exchange a copied Schwab Market Data OAuth code when callback handling is awkward."""
    try:
        result = _schwab_market_data_client.exchange_code(req.code)
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Schwab market data token exchange failed: {exc}",
        ) from exc
    return {
        "provider": "schwab_market_data",
        "connected": True,
        "token_status": result,
        "next_step": "Layer 2 can now use Schwab /quotes, /chains, and /pricehistory data.",
    }


@app.get("/investment/broker/status")
def broker_status() -> dict:
    """Return broker connection status, last sync time, and account snapshot.

    Phase 1 uses a mock Schwab client. Trading is disabled.
    """
    return broker_agent.get_status()


@app.post("/investment/broker/sync")
def broker_sync(req: BrokerSyncRequest) -> dict:
    """Sync broker account data into local DB.

    Runs accounts → positions → balances → transactions in order.
    Individual step failures are captured and reported but do not abort the sync.
    """
    return broker_agent.sync_all()


def _run_broker_sync_analysis(req: BrokerSyncAnalyzeRequest) -> dict:
    sync_result = broker_agent.sync_all()
    reconcile_result = None
    if req.reconcile_broker:
        reconcile_result = broker_agent.reconcile_to_portfolio()
        if reconcile_result.get("status") == "error":
            raise ValueError(reconcile_result["reason"])

    balance = broker_agent.get_balance() or {}
    cash_available = float(balance.get("cash_available") or 0.0)
    plan = weekly_plan_service.generate(
        budget=cash_available,
        refresh_prices=req.refresh_prices,
        sync_broker=False,
        reconcile_broker=False,
        gem_top_n=req.gem_top_n,
        plan_source="broker_sync_analysis",
        ranking_mode=req.ranking_mode,
    )
    timing = entry_timing_service.refresh(
        cash_available=cash_available,
        refresh_prices=req.refresh_prices,
        lookback_days=req.lookback_days,
        target_weights=(plan.get("core") or {}).get("target_weights"),
        min_underweight_cash_floor_pct=0.0,
        optimize_targets=False,
        blocked_buy_tickers=set((plan.get("core") or {}).get("ai_blocked_tickers") or []),
    )
    world_model_record = _wm_analysis_recorder.record_weekly_plan(
        plan,
        entry_timing=(
            timing.get("verdicts")
            or timing.get("recommendations")
            if isinstance(timing, dict)
            else None
        ),
        source="broker_sync_analysis",
    )
    agent_advice_record = agent_advice_ledger.record_weekly_plan(
        plan,
        entry_timing=timing if isinstance(timing, dict) else None,
        source="broker_sync_analysis",
        relative_strength=plan.get("relative_strength"),
    )
    return {
        "agent": "broker_sync_analysis",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "broker_status": broker_agent.get_status(),
        "sync_result": sync_result,
        "reconcile_result": reconcile_result,
        "cash_available": round(cash_available, 2),
        "portfolio": plan.get("portfolio"),
        "daily_plan": plan,
        "weekly_plan": plan,
        "entry_timing": timing,
        "world_model_record": world_model_record,
        "agent_advice_record": agent_advice_record,
    }


def _sync_analysis_status_snapshot() -> dict:
    with _sync_analysis_job_lock:
        snapshot = dict(_sync_analysis_job)
    snapshot["running"] = snapshot.get("status") == "running"
    return snapshot


def _run_sync_analysis_job(job_id: str, req: BrokerSyncAnalyzeRequest) -> None:
    try:
        result = _run_broker_sync_analysis(req)
        with _sync_analysis_job_lock:
            if _sync_analysis_job.get("job_id") == job_id:
                _sync_analysis_job.update({
                    "status": "completed",
                    "finished_at": datetime.now(timezone.utc).isoformat(),
                    "error": None,
                    "result": result,
                })
    except Exception as exc:
        with _sync_analysis_job_lock:
            if _sync_analysis_job.get("job_id") == job_id:
                _sync_analysis_job.update({
                    "status": "failed",
                    "finished_at": datetime.now(timezone.utc).isoformat(),
                    "error": str(exc),
                    "result": None,
                })
    finally:
        if _sync_analysis_lock.locked():
            _sync_analysis_lock.release()


@app.post("/investment/broker/sync-analysis")
def broker_sync_analysis(req: BrokerSyncAnalyzeRequest) -> dict:
    """Sync broker data, reconcile DB portfolio, then generate plan and entry timing."""
    if not _sync_analysis_lock.acquire(blocking=False):
        raise HTTPException(
            status_code=409,
            detail="Sync analysis already running. Wait for the current run to finish.",
        )
    try:
        return _run_broker_sync_analysis(req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        _sync_analysis_lock.release()


@app.post("/investment/broker/sync-analysis/start")
def start_broker_sync_analysis(req: BrokerSyncAnalyzeRequest) -> dict:
    """Start global sync-analysis job and return immediately for dashboard polling."""
    with _sync_analysis_job_lock:
        already_running = _sync_analysis_job.get("status") == "running"
    if already_running:
        return _sync_analysis_status_snapshot()
    if not _sync_analysis_lock.acquire(blocking=False):
        return _sync_analysis_status_snapshot()

    job_id = f"sync-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
    with _sync_analysis_job_lock:
        _sync_analysis_job.update({
            "job_id": job_id,
            "status": "running",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "finished_at": None,
            "error": None,
            "result": None,
        })
    _sync_analysis_executor.submit(_run_sync_analysis_job, job_id, req)
    return _sync_analysis_status_snapshot()


@app.get("/investment/broker/sync-analysis/status")
def broker_sync_analysis_status() -> dict:
    """Return the current global sync-analysis job status and last result."""
    return _sync_analysis_status_snapshot()


@app.get("/investment/broker/positions")
def broker_positions() -> list[dict]:
    """Return the last synced broker positions."""
    return broker_agent.get_positions()


@app.get("/investment/broker/live-positions")
def broker_live_positions() -> dict:
    """Return a direct read-only Schwab account positions snapshot.

    This intentionally does not call broker sync or mutate the local portfolio DB.
    """
    try:
        return _read_live_broker_snapshot(_schwab_client)
    except Exception as exc:
        return {
            "available": False,
            "source": "schwab_live_account_read",
            "read_only": True,
            "trading_enabled": False,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "positions": [],
            "positions_count": 0,
            "balance": None,
            "error": str(exc),
            "auth_start_url": "/investment/broker/schwab/auth/start",
        }


def _read_live_broker_snapshot(client: Any, *, fetched_at: datetime | None = None) -> dict:
    fetched = (fetched_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if not client.is_connected():
        return {
            "available": False,
            "source": "schwab_live_account_read",
            "read_only": True,
            "trading_enabled": False,
            "fetched_at": fetched.isoformat(),
            "positions": [],
            "positions_count": 0,
            "balance": None,
            "error": "Schwab account token is not connected.",
        }
    accounts = client.get_accounts()
    if not accounts:
        return {
            "available": False,
            "source": "schwab_live_account_read",
            "read_only": True,
            "trading_enabled": False,
            "fetched_at": fetched.isoformat(),
            "positions": [],
            "positions_count": 0,
            "balance": None,
            "error": "No Schwab accounts returned.",
        }
    account = accounts[0]
    account_id_hash = _object_value(account, "account_id_hash")
    positions = [_public_dataclass(row) for row in client.get_positions(account_id_hash)]
    balance = _public_dataclass(client.get_balance(account_id_hash))
    return {
        "available": True,
        "source": "schwab_live_account_read",
        "read_only": True,
        "trading_enabled": False,
        "fetched_at": fetched.isoformat(),
        "account": {
            "broker": _object_value(account, "broker"),
            "display_name": _object_value(account, "display_name"),
            "account_type": _object_value(account, "account_type"),
            "currency": _object_value(account, "currency"),
        },
        "positions": positions,
        "positions_count": len(positions),
        "balance": balance,
    }


def _public_dataclass(value: Any) -> dict[str, Any]:
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, dict):
        return dict(value)
    return dict(getattr(value, "__dict__", {}))


def _object_value(value: Any, key: str) -> Any:
    if isinstance(value, dict):
        return value.get(key)
    return getattr(value, key, None)


@app.get("/investment/broker/balance")
def broker_balance() -> dict:
    """Return the last synced cash balance and buying power."""
    balance = broker_agent.get_balance()
    if balance is None:
        raise HTTPException(
            status_code=404,
            detail="No balance synced yet. POST /investment/broker/sync first.",
        )
    return balance


@app.get("/investment/broker/transactions")
def broker_transactions(
    ticker: str | None = None,
    year: int | None = None,
) -> list[dict]:
    """Return synced broker transactions, optionally filtered by ticker and/or year."""
    return broker_agent.get_transactions(ticker=ticker, year=year)


@app.post("/investment/broker/reconcile")
def broker_reconcile() -> dict:
    """Reconcile synced broker positions into the local PortfolioService.

    Uses broker positions as the source of truth and calls set_position()
    for each holding. Run sync first.
    """
    result = broker_agent.reconcile_to_portfolio()
    if result.get("status") == "error":
        raise HTTPException(status_code=400, detail=result["reason"])
    return result


# ── Alpha Discovery ───────────────────────────────────────────────────────────

@app.post("/investment/alpha-discovery/run")
def run_alpha_discovery() -> dict:
    """Run the full 6-layer Alpha Discovery analysis.

    Takes 30-60 seconds. Fetches Google News RSS for 15 themes, computes
    narrative velocity, uses LLM to map supply chains, scores candidates via
    yfinance fundamentals, and applies the pre-explosion filter.

    Results are cached in the database; use GET /investment/alpha-discovery/latest
    to retrieve without re-running.
    """
    return alpha_discovery_service.run()


@app.get("/investment/alpha-discovery/latest")
def get_alpha_discovery_latest() -> dict:
    """Return the most recent cached Alpha Discovery report.

    Returns {"status": "no_data"} if no analysis has been run yet so the
    frontend can show a prompt rather than treating it as an error.
    """
    result = alpha_discovery_service.get_latest()
    if result is None:
        return {"status": "no_data", "message": "No report yet. Click 'Run Analysis' first."}
    return result


# ── Trading Desk routes ────────────────────────────────────────────────────────

class WatchlistAddRequest(BaseModel):
    ticker: str


@app.get("/trading-desk/portfolio")
def td_portfolio() -> dict:
    """Portfolio KPI summary: value, PnL, cash, regime, risk level."""
    return trading_desk_service.get_portfolio_summary()


@app.get("/trading-desk/positions")
def td_positions() -> list:
    """Live positions with price, PnL pct, volume status, and AI verdict."""
    return trading_desk_service.get_live_positions()


@app.get("/trading-desk/ai-feed")
def td_ai_feed() -> list:
    """Optional analyst commentary feed. Disabled by default to avoid token spend."""
    if os.getenv("TRADING_DESK_AI_ENABLED", "0").lower() not in {"1", "true", "yes", "on"}:
        return []
    positions = trading_desk_service.get_live_positions()
    candidates = trading_desk_service.get_position_intraday_radar(positions=positions)
    return trading_desk_service.get_ai_feed(positions, candidates)


@app.get("/trading-desk/alpha-radar")
def td_alpha_radar() -> list:
    """Current holdings ranked by intraday actionability."""
    return trading_desk_service.get_position_intraday_radar()


@app.get("/trading-desk/alpha-radar/explosive")
def td_explosive(source_ticker: str = "") -> list:
    """Subset of alpha radar candidates that pass the explosive candidate filter."""
    if os.getenv("TRADING_DESK_AI_ENABLED", "0").lower() not in {"1", "true", "yes", "on"}:
        return []
    sympathy_watchlist = []
    if source_ticker.strip():
        sympathy_watchlist = earnings_sympathy_mapper.sympathy_watchlist_for(source_ticker)
    universe = build_intraday_universe([*_td_watchlist, *sympathy_watchlist])
    candidates = alpha_radar_service.get_explosive_candidates(universe=universe)
    provider = getattr(weekly_plan_service, "intraday_data_provider", None)
    if provider is not None:
        now = datetime.now(timezone.utc)
        for c in candidates:
            ticker = str(c.get("ticker") or "")
            if not ticker:
                continue
            try:
                ctx = build_intraday_flow_context(ticker, provider, now=now)
                esm = ctx.get("entry_state_machine") or {}
                c["esm_state"] = esm.get("state", c.get("esm_state", "UNKNOWN"))
                c["esm_deployment_limit"] = esm.get("deployment_limit", c.get("esm_deployment_limit", 0))
                c["esm_action"] = esm.get("action", c.get("esm_action", ""))
                c["esm_minutes_above_vwap"] = esm.get("minutes_above_vwap", 0)
                c["vwap"] = ctx.get("vwap")
                c["price_vs_vwap_pct"] = ctx.get("price_vs_vwap_pct")
            except Exception:
                pass
    return candidates


@app.get("/trading-desk/earnings-sympathy/{ticker}")
def td_earnings_sympathy(ticker: str, event_text: str = "") -> dict:
    """Map a source earnings ticker into same-industry candidates for radar."""
    return earnings_sympathy_mapper.map_earnings_event(
        ticker,
        event_text=event_text or None,
        portfolio_tickers=_portfolio_tickers(),
        wm_store=_wm_store,
    )


@app.get("/trading-desk/trade-plan/{ticker}")
def td_trade_plan(ticker: str) -> dict:
    """Generate a same-day quick-trade plan for a single ticker."""
    ticker = ticker.upper().strip()
    try:
        snapshot = _trade_plan_market_snapshot(ticker)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not fetch price data for {ticker}.") from exc
    current = float(snapshot["current"] or 0)
    if current <= 0:
        raise HTTPException(status_code=404, detail=f"No price found for {ticker}.")
    plan = trade_plan_generator.generate_intraday(
        ticker,
        current_price=current,
        change_pct=float(snapshot["change_pct"] or 0),
        volume_ratio=float(snapshot["volume_ratio"] or 1.0),
        day_high=snapshot.get("day_high"),
        day_low=snapshot.get("day_low"),
    )
    plan["earnings_sympathy"] = earnings_sympathy_mapper.map_earnings_event(
        ticker,
        portfolio_tickers=_portfolio_tickers(),
        wm_store=_wm_store,
    )
    return plan


@app.get("/trading-desk/alerts")
def td_alerts() -> list:
    """Active price and volume alerts across positions and watchlist."""
    positions = trading_desk_service.get_live_positions()
    tickers = list({p["ticker"] for p in positions} | set(_td_watchlist))
    return trading_desk_service.compute_alerts(tickers)


@app.get("/trading-desk/watchlist")
def td_watchlist_get() -> list:
    """Return the in-memory watchlist."""
    return _td_watchlist


@app.post("/trading-desk/watchlist")
def td_watchlist_add(req: WatchlistAddRequest) -> dict:
    """Add a ticker to the watchlist. Validates ticker format."""
    from v3.agents.investment.ticker_validator import TickerValidator
    v = TickerValidator()
    ticker = req.ticker.upper().strip()
    if not v.is_valid(ticker):
        raise HTTPException(status_code=400, detail=f"'{ticker}' is not a valid ticker symbol.")
    if ticker not in _td_watchlist:
        _td_watchlist.append(ticker)
    return {"watchlist": _td_watchlist}


@app.get("/investment/world-state/{ticker}")
async def get_ticker_world_state(ticker: str) -> dict:
    today = datetime.now(timezone.utc).date().isoformat()
    port_summary = portfolio_service.get_portfolio_summary(refresh_prices=False)
    collector = EventCollector(core_tickers=[ticker.upper()])
    price_probe, flow_probe = observe_price_and_flow(price_service, ticker, as_of=today)
    probes = {
        "price": price_probe,
        "flow": flow_probe,
        "expectation": ExpectationSensor(earnings_service).observe(ticker),
        "portfolio_context": PortfolioContextSensor().observe(ticker, portfolio_summary=port_summary),
        "event": EventSensor(collector).observe(ticker),
        "macro": MacroSensor(price_service).observe(),
    }
    state = _world_model.build_ticker_state(ticker.upper(), probes, as_of=today)
    return {
        "ticker": state.ticker,
        "as_of": state.as_of,
        "stage": state.stage.value,
        "dominant_drivers": state.dominant_drivers,
        "supporting_drivers": state.supporting_drivers,
        "conflicting_drivers": state.conflicting_drivers,
        "missing_probes": state.missing_probes,
        "confidence": state.confidence,
        "explanation": state.explanation,
        "risk_flags": state.risk_flags,
        "portfolio_role": state.portfolio_role,
        "holding_horizon": state.holding_horizon,
        "probes": state.probes,
    }


@app.get("/investment/portfolio-world-state")
async def get_portfolio_world_state() -> dict:
    today = datetime.now(timezone.utc).date().isoformat()
    port_summary = portfolio_service.get_portfolio_summary(refresh_prices=False)
    tickers = [p["ticker"] for p in port_summary.get("positions", [])]
    macro_snap = MacroSensor(price_service).observe()
    event_collector = _CachedEventCollector(_collect_ticker_events_light(tickers))
    ticker_states = []
    for t in tickers:
        price_probe, flow_probe = observe_price_and_flow(price_service, t, as_of=today)
        probes = {
            "price": price_probe,
            "flow": flow_probe,
            "expectation": ExpectationSensor(earnings_service).observe(t),
            "portfolio_context": PortfolioContextSensor().observe(t, portfolio_summary=port_summary),
            "event": EventSensor(event_collector).observe(t),
            "macro": macro_snap,
        }
        ticker_states.append(_world_model.build_ticker_state(t, probes, as_of=today))
    pws = _world_model.build_portfolio_state(ticker_states, macro_snap=macro_snap, as_of=today)
    return _portfolio_world_state_payload(pws)


def _portfolio_world_state_payload(pws: Any) -> dict[str, Any]:
    return {
        "as_of": pws.as_of,
        "market_regime": pws.market_regime,
        "portfolio_heat": pws.portfolio_heat,
        "core_holdings_health": pws.core_holdings_health,
        "crowding_risk": pws.crowding_risk,
        "gross_add_risk_budget": pws.gross_add_risk_budget,
        "top_watchouts": pws.top_watchouts,
        "best_add_candidates": pws.best_add_candidates,
    }


@app.get("/investment/decision-board")
async def get_decision_board() -> dict:
    return await asyncio.to_thread(_build_decision_board_sync)


def _build_decision_board_sync() -> dict:
    today = datetime.now(timezone.utc).date().isoformat()
    port_summary = portfolio_service.get_portfolio_summary(refresh_prices=False)
    tickers = [p["ticker"] for p in port_summary.get("positions", [])]
    macro_snap = MacroSensor(price_service).observe()
    macro_stance = MacroInterpreter().interpret(macro_snap)
    event_collector = _CachedEventCollector(_collect_ticker_events_light(tickers))

    def _fetch_probes(t: str) -> tuple[str, dict]:
        price_probe, flow_probe = observe_price_and_flow(price_service, t, as_of=today)
        return t, {
            "price": price_probe,
            "flow": flow_probe,
            "expectation": ExpectationSensor(earnings_service).observe(t),
            "portfolio_context": PortfolioContextSensor().observe(t, portfolio_summary=port_summary),
            "event": EventSensor(event_collector).observe(t),
            "macro": macro_snap,
        }

    ticker_states = []
    probes_by_ticker: dict[str, dict] = {}
    workers = max(1, min(len(tickers), 8))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for t, probes in pool.map(_fetch_probes, tickers):
            probes_by_ticker[t] = probes
            ticker_states.append(_world_model.build_ticker_state(t, probes, as_of=today))
    pws = _world_model.build_portfolio_state(ticker_states, macro_snap=macro_snap, as_of=today)
    shared_context = build_shared_market_context(
        as_of=today,
        portfolio=port_summary,
        macro=macro_snap.data if macro_snap.available else {"available": False},
        events=[
            event
            for probes in probes_by_ticker.values()
            for event in (probes.get("event").data.get("active_events", []) if probes.get("event") else [])
        ],
        dynamic={
            "ticker_states": [
                {
                    "ticker": ts.ticker,
                    "stage": ts.stage.value,
                    "dominant_drivers": ts.dominant_drivers,
                    "conflicting_drivers": ts.conflicting_drivers,
                    "portfolio_role": ts.portfolio_role,
                    "holding_horizon": ts.holding_horizon,
                    "confidence": ts.confidence,
                }
                for ts in ticker_states
            ],
            "portfolio_world_state": _portfolio_world_state_payload(pws),
        },
        missing_probes=[
            missing
            for ts in ticker_states
            for missing in ts.missing_probes
        ],
        source_quality={
            "macro_available": macro_snap.available,
            "ticker_count": len(ticker_states),
            "world_model": "multi_probe",
        },
    )
    recommendations = []
    for ts in ticker_states:
        port_stance = PortfolioInterpreter().interpret(
            probes_by_ticker[ts.ticker]["portfolio_context"]
        )
        rec = _decision_engine.recommend(ts, pws, port_stance, macro_stance)
        attribution = _decision_engine.generate_attribution(ts, pws, port_stance, macro_stance)
        replay = _decision_engine.generate_replay_warning(ts, rec.action)
        expectation_data = probes_by_ticker[ts.ticker]["expectation"].data
        event_data = probes_by_ticker[ts.ticker]["event"].data
        earnings_take = _earnings_take_for_ticker(ts.ticker, expectation_data, event_data)
        rec_payload = {
            "ticker": rec.ticker,
            "action": rec.action.value,
            "decision_reason": rec.decision_reason,
            "drivers_used": rec.drivers_used,
            "what_would_change_my_mind": rec.what_would_change_my_mind,
            "time_horizon": rec.time_horizon,
            "confidence": rec.confidence,
            "stage": ts.stage.value,
            "holding_horizon": ts.holding_horizon,
            "portfolio_role": ts.portfolio_role,
            "attribution": {
                "why_now": attribution.why_now,
                "why_not_more_aggressive": attribution.why_not_more_aggressive,
                "what_confirms": attribution.what_confirms,
                "what_invalidates": attribution.what_invalidates,
            },
            "replay": replay,
            "earnings_take": earnings_take,
        }
        recommendations.append(_apply_earnings_overlay(rec_payload, earnings_take))
    return {
        "as_of": today,
        "shared_context": shared_context.to_dict(),
        "reasoning_lens": apply_reasoning_lens(shared_context, "decision_board"),
        "recommendations": recommendations,
    }


@app.get("/investment/pre-market-brief")
async def get_pre_market_brief() -> dict:
    return await asyncio.to_thread(_build_pre_market_brief_sync)


def _build_pre_market_brief_sync() -> dict:
    today = datetime.now(timezone.utc).date().isoformat()
    macro_snap = MacroSensor(price_service).observe()
    macro_stance = MacroInterpreter().interpret(macro_snap)
    port_summary = portfolio_service.get_portfolio_summary(refresh_prices=False)
    portfolio_tickers = [str(p["ticker"]).upper() for p in port_summary.get("positions", [])]
    portfolio_set = set(portfolio_tickers)
    tickers = _pre_market_earnings_universe(portfolio_tickers)
    event_collector = _CachedEventCollector(_collect_ticker_events_light(tickers))

    def _fetch_brief_for_ticker(t: str) -> dict:
        exp_snap = ExpectationSensor(earnings_service).observe(t)
        event_snap = EventSensor(event_collector).observe(t)
        price_snap = PriceSensor(price_service).observe(t)
        return {"t": t, "exp": exp_snap, "event": event_snap, "price": price_snap}

    anticipation = []
    earnings_focus = []
    watchouts = []
    workers = max(1, min(len(tickers), 8))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        ticker_data = list(pool.map(_fetch_brief_for_ticker, tickers))

    for row in ticker_data:
        t = row["t"]
        exp_snap = row["exp"]
        event_snap = row["event"]
        price_snap = row["price"]
        if exp_snap.available and exp_snap.data.get("pre_event_window_active"):
            anticipation.append({
                "ticker": t,
                "days_to_event": exp_snap.data.get("days_to_key_event"),
                "event_type": exp_snap.data.get("event_type"),
            })
        if exp_snap.available and exp_snap.data.get("post_earnings_drift_window"):
            earnings_focus.append({
                "ticker": t,
                "phase": "post_event_drift",
                "days_since_earnings": exp_snap.data.get("days_since_last_earnings"),
                "take": _earnings_take_for_ticker(t, exp_snap.data, event_snap.data if event_snap.available else {}),
            })
        elif event_snap.available and _has_readable_earnings_event(event_snap.data):
            is_source_event = t not in portfolio_set and t in _MARKET_MOVING_EARNINGS_SOURCE_SET
            sympathy = earnings_sympathy_mapper.map_earnings_event(
                t,
                event_text=_event_text(event_snap.data),
                portfolio_tickers=portfolio_tickers,
                wm_store=_wm_store,
            ) if is_source_event else None
            earnings_focus.append({
                "ticker": t,
                "phase": "source_earnings_event" if is_source_event else "readable_earnings_event",
                "source_role": "market_moving_read_through" if is_source_event else "portfolio_or_watchlist",
                "sympathy_watchlist": (sympathy or {}).get("radar_watchlist", []),
                "sympathy_candidates": (sympathy or {}).get("sympathy_candidates", [])[:6],
                "take": _earnings_take_for_ticker(t, exp_snap.data if exp_snap.available else {}, event_snap.data),
            })
        if price_snap.available and not price_snap.data.get("above_20dma"):
            watchouts.append(t)
    return {
        "as_of": today,
        "macro_stance": macro_stance,
        "macro_regime": macro_snap.data.get("macro_regime") if macro_snap.available else "unknown",
        "days_to_fomc": macro_snap.data.get("days_to_fomc") if macro_snap.available else None,
        "days_to_cpi": macro_snap.data.get("days_to_cpi") if macro_snap.available else None,
        "pre_event_anticipation": anticipation,
        "earnings_focus": _rank_earnings_focus(earnings_focus),
        "watchouts": watchouts,
    }


@app.get("/investment/morning-trade-board")
async def get_morning_trade_board() -> dict:
    return await asyncio.to_thread(_build_morning_trade_board_sync)


def _build_morning_trade_board_sync() -> dict:
    today = datetime.now(timezone.utc).date().isoformat()
    port_summary = portfolio_service.get_portfolio_summary(refresh_prices=False)
    tickers = [p["ticker"] for p in port_summary.get("positions", [])]

    macro_snap = MacroSensor(price_service).observe()
    macro_stance = MacroInterpreter().interpret(macro_snap)
    event_collector = _CachedEventCollector(_collect_ticker_events_light(tickers))

    def _fetch_probes(t: str) -> tuple[str, dict]:
        price_probe, flow_probe = observe_price_and_flow(price_service, t, as_of=today)
        return t, {
            "price": price_probe,
            "flow": flow_probe,
            "expectation": ExpectationSensor(earnings_service).observe(t),
            "portfolio_context": PortfolioContextSensor().observe(t, portfolio_summary=port_summary),
            "event": EventSensor(event_collector).observe(t),
            "macro": macro_snap,
        }

    ticker_states = []
    probes_by_ticker: dict[str, dict] = {}
    workers = max(1, min(len(tickers), 8))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for t, probes in pool.map(_fetch_probes, tickers):
            probes_by_ticker[t] = probes
            ticker_states.append(_world_model.build_ticker_state(t, probes, as_of=today))

    pws = _world_model.build_portfolio_state(ticker_states, macro_snap=macro_snap, as_of=today)
    board = _morning_planner.plan(
        ticker_states=ticker_states,
        portfolio_state=pws,
        probes_by_ticker=probes_by_ticker,
        macro_stance=macro_stance,
        macro_snap=macro_snap,
        as_of=today,
    )

    def _fmt(c) -> dict:
        return {
            "ticker": c.ticker,
            "setup_label": c.setup_label,
            "entry_bias": c.entry_bias,
            "invalidates_if": c.invalidates_if,
            "why_now": c.why_now,
            "why_not_now": c.why_not_now,
            "confidence": c.confidence,
            "risk_level": c.risk_level,
            "needs_market_open_confirmation": c.needs_market_open_confirmation,
            "setup_score": c.setup_score,
        }

    return {
        "as_of": board.as_of,
        "day_verdict": board.day_verdict,
        "ranked_candidates": [_fmt(c) for c in board.ranked_candidates],
        "watch_only_candidates": [_fmt(c) for c in board.watch_only_candidates],
        "blocked_candidates": [_fmt(c) for c in board.blocked_candidates],
        "macro_context": board.macro_context,
        "portfolio_heat": board.portfolio_heat,
        "missing_probes_summary": board.missing_probes_summary,
    }


@app.get("/investment/opportunity-scorecard")
async def get_opportunity_scorecard(date: str | None = None, refresh: bool = False) -> dict:
    return await asyncio.to_thread(_build_opportunity_scorecard_sync, date, refresh)


@app.get("/investment/opportunity-scorecard/candidates")
async def get_opportunity_scorecard_candidates(date: str | None = None) -> dict:
    candidates = _scorecard_store.get_candidates(date)
    return {"candidates": candidates, "count": len(candidates)}


@app.get("/factors/{ticker}")
def get_factors_for_ticker(
    ticker: str,
    as_of: str | None = None,
    source: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    history = _factor_registry_store.get_history(
        ticker=ticker,
        as_of=as_of,
        limit=max(1, min(500, int(limit))),
    )
    if source:
        lowered = source.lower()
        history = [row for row in history if str(row.get("source") or "").lower() == lowered]
    return {
        "ticker": ticker.upper(),
        "count": len(history),
        "snapshots": history,
    }


@app.get("/factors/latest")
def get_factors_latest(
    ticker: str | None = None,
    source: str | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    limit_i = max(1, min(1000, int(limit)))
    if ticker:
        snapshots = _factor_registry_store.get_history(
            ticker=ticker,
            limit=limit_i,
        )
        if source:
            lowered = source.lower()
            snapshots = [row for row in snapshots if str(row.get("source") or "").lower() == lowered]
            snapshots = snapshots[:1]
        else:
            dedupe: dict[str, dict[str, Any]] = {}
            for row in snapshots:
                row_source = str(row.get("source") or "").lower() or "unknown"
                if row_source not in dedupe:
                    dedupe[row_source] = row
            snapshots = list(dedupe.values())
        return {
            "ticker": ticker.upper(),
            "count": len(snapshots),
            "snapshots": snapshots,
        }
    latest = _factor_registry_store.get_latest_all(limit=limit_i)
    if source:
        lowered = source.lower()
        latest = [row for row in latest if str(row.get("source") or "").lower() == lowered]
        dedupe: dict[str, dict[str, Any]] = {}
        for row in latest:
            dedupe.setdefault(str(row.get("ticker") or "").upper(), row)
        latest = list(dedupe.values())
    return {
        "count": len(latest),
        "snapshots": latest,
    }


@app.get("/factors/history")
def get_factors_history(
    ticker: str | None = None,
    as_of: str | None = None,
    source: str | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    rows = _factor_registry_store.get_history(
        ticker=ticker if ticker else None,
        as_of=as_of,
        limit=max(1, min(1000, int(limit))),
    )
    if source:
        lowered = source.lower()
        rows = [row for row in rows if str(row.get("source") or "").lower() == lowered]
    return {
        "ticker": ticker.upper() if ticker else None,
        "count": len(rows),
        "snapshots": rows,
    }


@app.get("/factors/context")
def get_factor_context() -> dict[str, Any]:
    return _factor_registry_store.get_factor_registry_context()


def _to_float(value: object) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None


def _build_opportunity_scorecard_sync(date: str | None = None, refresh: bool = False) -> dict:
    return build_opportunity_scorecard(date, refresh, runtime=_scorecard_runtime)


def _dynamic_universe_seed_projection() -> list[str]:
    return list(dict.fromkeys([*EMOTION_DYNAMIC_UNIVERSE, *SEED_UNIVERSE]))


def _latest_scorecard_candidate_tickers() -> list[str]:
    rows = _scorecard_store.get_candidates()
    return [str(row.get("ticker") or "").upper() for row in rows if row.get("ticker")]


def _current_universe_seen_tickers(field: str) -> list[str]:
    payload = load_current_universe(_CURRENT_UNIVERSE_PATH) or {}
    rows = payload.get("universe") or []
    if not isinstance(rows, list):
        return []
    return [
        str(row.get("ticker") or "").upper()
        for row in rows
        if isinstance(row, dict) and row.get(field) and row.get("ticker")
    ]


def _write_current_universe_artifact(
    *,
    price_panel_request_tickers: list[str],
    quote_available_tickers: list[str],
    scorecard_tickers: list[str],
    shadow_live_tickers: list[str],
) -> None:
    if not _dashboard_runtime_artifact_writes_enabled():
        return
    payload = build_current_universe(
        UniverseBridgeInputs(
            dynamic_universe=EMOTION_DYNAMIC_UNIVERSE,
            seed_universe=_dynamic_universe_seed_projection(),
            price_panel_request_tickers=list(dict.fromkeys([
                *price_panel_request_tickers,
                *_current_universe_seen_tickers("price_data_available"),
            ])),
            quote_available_tickers=list(dict.fromkeys([
                *quote_available_tickers,
                *_current_universe_seen_tickers("quote_available"),
            ])),
            scorecard_tickers=list(dict.fromkeys([
                *scorecard_tickers,
                *_current_universe_seen_tickers("scorecard_seen"),
            ])),
            shadow_live_tickers=list(dict.fromkeys([
                *shadow_live_tickers,
                *_current_universe_seen_tickers("shadow_live_seen"),
            ])),
        )
    )
    try:
        write_current_universe(payload, _CURRENT_UNIVERSE_PATH)
    except Exception:
        pass


def _dashboard_runtime_artifact_writes_enabled() -> bool:
    return str(os.getenv("MYPEICE_DASHBOARD_ARTIFACT_WRITES") or "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


_scorecard_runtime = OpportunityScorecardRuntime(
    portfolio_service=portfolio_service,
    broker_agent=broker_agent,
    price_service=price_service,
    alpha_radar_service=alpha_radar_service,
    rs_engine=rs_engine,
    universe_builder=_universe_builder,
    dynamic_core_selector=dynamic_core_selector,
    opportunity_grader=_opportunity_grader,
    scorecard_store=_scorecard_store,
    factor_registry_store=_factor_registry_store,
    security_classifier=_security_classifier,
    thesis_store=_thesis_store,
    attach_thesis_previews=_attach_thesis_previews_to_scorecard_dict,
    write_current_universe_artifact=_write_current_universe_artifact,
    current_universe_seen_tickers=_current_universe_seen_tickers,
)


@app.get("/sentiment/regime")
def sentiment_regime() -> dict:
    agent = MarketRegimeAgent()
    result = agent.run()
    return {
        "as_of": result.as_of,
        "market_regime": result.market_regime,
        "trade_allowed": result.trade_allowed,
        "regime_score": result.regime_score,
        "vix": result.vix,
        "qqq_vs_50dma_pct": result.qqq_vs_50dma_pct,
        "qqq_vs_200dma_pct": result.qqq_vs_200dma_pct,
        "position_size_multiplier": result.position_size_multiplier,
        "reason": result.reason,
    }


@app.post("/sentiment/harvest")
def sentiment_harvest() -> dict:
    harvester = SentimentHarvester()
    log = SentimentSignalLog()
    run = harvester.run()
    log.save_run(run)
    return {
        "as_of": run.as_of,
        "generated_at": run.generated_at,
        "market_regime": run.regime.market_regime,
        "trade_allowed": run.regime.trade_allowed,
        "regime_score": run.regime.regime_score,
        "position_size_multiplier": run.regime.position_size_multiplier,
        "catalysts_scanned": len(run.catalysts),
        "ranked_count": len(run.ranked),
        "entry_signals_count": len(run.entry_signals),
        "entry_signals": [
            {
                "ticker": s.ticker,
                "signal_type": s.signal_type,
                "entry_price": s.entry_price,
                "or_high": s.or_high,
                "or_low": s.or_low,
                "vwap": s.vwap,
                "vwap_confirms": s.vwap_confirms,
                "volume_confirms": s.volume_confirms,
                "position_size_multiplier": s.position_size_multiplier,
                "mode": s.mode,
                "executed": s.executed,
            }
            for s in run.entry_signals
        ],
        "premarket_rankings": [
            {
                "ticker": r.ticker,
                "rank": r.rank,
                "composite_score": r.composite_score,
                "emotion_gap": r.emotion_gap,
                "catalyst_score": r.catalyst_score,
                "direction": r.direction,
            }
            for r in run.ranked
        ],
    }


@app.get("/sentiment/signals")
def sentiment_signals(days: int = 7) -> list[dict]:
    log = SentimentSignalLog()
    return log.list_signals(days=days)


@app.get("/investment/emotion-hunter")
async def investment_emotion_hunter(max_discovered: int = 6) -> dict:
    result = await asyncio.to_thread(
        emotion_hunter_agent.run,
        max_discovered=max(0, min(max_discovered, 25)),
        deadline_seconds=10.0,
    )
    try:
        result["market_memory"] = market_memory_service.save_run(
            module="emotion_hunter",
            payload=result,
            as_of=result.get("as_of"),
            candidates=result.get("emotion_leaderboard", []),
        )
    except Exception as exc:
        result["market_memory"] = {"status": "error", "reason": str(exc)}
    return result


@app.get("/investment/market-memory/runs")
def market_memory_runs(module: str | None = None, limit: int = 20) -> list[dict]:
    return market_memory_service.latest_runs(module=module, limit=limit)


@app.get("/investment/market-memory/ticker/{ticker}")
def market_memory_ticker(ticker: str, days: int = 30, module: str | None = None) -> list[dict]:
    return market_memory_service.ticker_history(ticker, days=days, module=module)


# ── World Model Database ────────────────────────────────────────────────────


@app.post("/investment/world-model/collect")
async def wm_collect() -> dict:
    """Refresh 30-min bars + collect news for the full ticker universe."""
    import asyncio
    try:
        return await asyncio.to_thread(_wm_collector.collect_all)
    except Exception as exc:
        from fastapi import HTTPException
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/investment/world-model/backfill")
async def wm_backfill(from_date: str = "", tickers: str = "") -> dict:
    """Backfill 30-min bars from from_date (YYYY-MM-DD). tickers: comma-separated or empty for all."""
    import asyncio
    from datetime import date, timedelta
    from fastapi import HTTPException
    if not from_date:
        from_date = (date.today() - timedelta(days=30)).isoformat()
    try:
        date.fromisoformat(from_date)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid from_date format: {from_date!r}. Use YYYY-MM-DD.")
    ticker_list = [t.strip().upper() for t in tickers.split(",") if t.strip()] or None
    try:
        return await asyncio.to_thread(
            _wm_collector.backfill_bars, from_date, ticker_list
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/investment/world-model/evaluate")
async def wm_evaluate(as_of_yesterday: str = "", evaluated_at: str = "") -> dict:
    """Score yesterday's analysis runs against today's stage."""
    import asyncio
    from datetime import date, timedelta
    from fastapi import HTTPException
    today = date.today().isoformat()
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    yest = as_of_yesterday or yesterday
    evat = evaluated_at or today
    for label, val in [("as_of_yesterday", yest), ("evaluated_at", evat)]:
        try:
            date.fromisoformat(val)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid {label} format: {val!r}. Use YYYY-MM-DD.")

    def _run() -> dict:
        results = _wm_evaluator.evaluate_yesterday(
            as_of_yesterday=yest,
            evaluated_at=evat,
        )
        return {"evaluated": len(results), "results": results}

    try:
        return await asyncio.to_thread(_run)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/investment/world-model/analyses")
def wm_analyses(as_of: str = "") -> list[dict]:
    """Return analysis runs for a given date (defaults to today)."""
    from datetime import datetime, timezone
    date_str = as_of or datetime.now(timezone.utc).date().isoformat()
    return _wm_store.get_analyses_for_date(date_str)


@app.get("/investment/world-model/outcomes")
def wm_outcomes(days: int = 30) -> list[dict]:
    """Return recent outcome scores."""
    return _wm_store.get_recent_outcomes(days=max(1, min(365, days)))


@app.get("/investment/world-model/events")
def wm_events(as_of: str = "", tickers: str = "", days_back: int = 3) -> list[dict]:
    """Return interpreted world-model events for a date or ticker set."""
    from datetime import datetime, timezone

    date_str = as_of or datetime.now(timezone.utc).date().isoformat()
    ticker_list = [ticker.strip().upper() for ticker in tickers.split(",") if ticker.strip()]
    if ticker_list:
        return _wm_store.get_events_for_tickers(
            ticker_list,
            as_of=date_str,
            days_back=max(0, min(30, days_back)),
        )
    return _wm_store.get_events_for_date(date_str)


@app.get("/investment/world-model/active-events")
def wm_active_events(tickers: str = "", days_back: int = 7) -> list[dict]:
    """Return non-stale, non-invalidated world-model events."""
    from datetime import date, datetime, timedelta, timezone
    import json

    today = datetime.now(timezone.utc).date().isoformat()
    safe_days_back = max(0, min(30, days_back))
    ticker_list = [ticker.strip().upper() for ticker in tickers.split(",") if ticker.strip()]
    if ticker_list:
        return _wm_store.get_active_events_for_tickers(
            ticker_list,
            as_of=today,
            days_back=safe_days_back,
        )

    since = (date.fromisoformat(today) - timedelta(days=safe_days_back)).isoformat()
    with _wm_store.store.connect() as conn:
        rows = conn.execute(
            """
            SELECT id, as_of, created_at, event_type, event_subtype, affected_tickers,
                   direction, confidence, materiality_tier, market_channel,
                   lifecycle_state, expires_at, source_title
            FROM interpreted_events
            WHERE as_of >= ? AND as_of <= ?
              AND lifecycle_state NOT IN ('stale', 'invalidated')
            ORDER BY as_of DESC, created_at DESC
            LIMIT 100
            """,
            (since, today),
        ).fetchall()
    result = []
    for row in rows:
        item = _wm_store.store.row_to_dict(row)
        item["affected_tickers"] = json.loads(item["affected_tickers"])
        result.append(item)
    return result


@app.get("/investment/world-model/observations")
def wm_observations(ticker: str, source_type: str = "", limit: int = 50) -> list[dict]:
    """Return raw observations for a ticker."""
    return _wm_store.get_observations(
        ticker.upper(),
        source_type=source_type or None,
        limit=max(1, min(200, limit)),
    )


@app.get("/investment/world-model/sympathy-edges")
def wm_sympathy_edges(
    source_ticker: str,
    as_of: str = "",
    days_back: int = 3,
) -> list[dict]:
    """Return persisted sympathy/read-through edges for a source ticker."""
    from datetime import datetime, timezone

    date_str = as_of or datetime.now(timezone.utc).date().isoformat()
    return _wm_store.get_sympathy_edges(
        source_ticker.upper(),
        as_of=date_str,
        days_back=max(0, min(30, days_back)),
    )


@app.get("/investment/world-model/calibration")
def wm_calibration(days_back: int = 90) -> dict:
    """Return outcome calibration stats."""
    from v3.agents.investment.outcome_calibrator import OutcomeCalibrator

    safe_days_back = max(1, min(365, days_back))
    calibrator = OutcomeCalibrator(_wm_store)
    return {
        "overall": calibrator.overall_accuracy(days_back=safe_days_back),
        "by_decision": calibrator.stats_by_decision(days_back=safe_days_back),
    }


@app.get("/investment/lester-v2/selector-shadow")
def lester_v2_selector_shadow() -> dict[str, Any]:
    """Return the latest Lester V2 selector shadow artifact (observation-only)."""
    path = _REPO_ROOT / "runtime" / "lester_v2_shadow" / "selector_shadow" / "lester_v2_selector_shadow.json"
    if not path.exists():
        return {
            "available": False,
            "message": "Lester V2 selector shadow artifact not found. Run run_lester_v2_reasoning_shadow.py first.",
        }
    payload = json.loads(path.read_text(encoding="utf-8"))
    return {
        "available": True,
        "observation_only": True,
        "may_route_order": False,
        "schema": payload.get("schema_version"),
        "generated_at": payload.get("generated_at"),
        "run_id": payload.get("run_id"),
        "candidate_count": payload.get("candidate_count", 0),
        "selector_upgrade_count": payload.get("selector_upgrade_count", 0),
        "selector_downgrade_count": payload.get("selector_downgrade_count", 0),
        "selector_hold_count": payload.get("selector_hold_count", 0),
        "selector_abstain_count": payload.get("selector_abstain_count", 0),
        "coverage_supported_count": payload.get("coverage_supported_count", 0),
        "coverage_gap_count": payload.get("coverage_gap_count", 0),
        "rows": payload.get("rows", []),
    }


@app.get("/investment/lester-v2/shadow/compare")
@app.get("/investment/lester-v2/shadow-compare")
def lester_v2_shadow_compare() -> dict[str, Any]:
    """Read-only V2 evidence/replacement compare surface."""
    return build_lester_v2_shadow_compare(_REPO_ROOT / "runtime")


@app.get("/investment/lester-v2-v3/paper-chain/audit")
def lester_v2_v3_chain_audit() -> dict[str, Any]:
    """Read-only V2 FinRobot -> V3 TradingAgents paper-chain audit surface."""
    return build_lester_v2_v3_chain_audit(_REPO_ROOT / "runtime")


@app.get("/investment/lester-v2-v3/readiness/audit")
def lester_v2_v3_readiness_audit() -> dict[str, Any]:
    """Read-only completion-readiness audit for V2/V3 paper-chain evidence."""
    return build_lester_v2_v3_readiness_audit(_REPO_ROOT / "runtime")
