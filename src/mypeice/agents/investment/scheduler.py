"""Background scheduler — run this as a separate process alongside the API.

Usage:
    python -m mypeice.agents.investment.scheduler

Tasks (all times US/Eastern, DST-aware):
    Weekdays 09:25 ET  — morning briefing (earnings + macro events)
    Weekdays 09:30 ET  — daily snapshot + alert check + email digest
    Every hour       — refresh buy-timing advice
    1st of month 09:30 ET — monthly report email

Requires:
    pip install schedule pytz
"""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime
from datetime import timedelta as dt_timedelta
from datetime import timezone as dt_timezone

from mypeice.config_env import load_dotenv_if_present

load_dotenv_if_present()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

ET_TIMEZONE = "US/Eastern"
MORNING_BRIEFING_TIME = "09:25"
DAILY_DIGEST_TIME = "09:30"
ENTRY_TIMING_REFRESH_MINUTES = 60
SHADOW_LIVE_QUOTE_REFRESH_SECONDS = int(os.getenv("SHADOW_LIVE_QUOTE_REFRESH_SECONDS", "60") or 60)
SHADOW_LIVE_DECISION_REFRESH_MINUTES = int(os.getenv("SHADOW_LIVE_DECISION_REFRESH_MINUTES", "30") or 30)
SHADOW_LIVE_SCHEDULER_ENABLED = os.getenv("SHADOW_LIVE_SCHEDULER_ENABLED", "1").lower() in {
    "1",
    "true",
    "yes",
    "on",
}

# ── Timezone helpers ───────────────────────────────────────────────────────────

def _now_et() -> datetime:
    """Return the current time in US/Eastern (handles DST automatically)."""
    try:
        import pytz  # type: ignore[import-untyped]
        et = pytz.timezone("US/Eastern")
        return datetime.now(tz=et)
    except ImportError:
        # Fallback: assume UTC-4 (EDT). Install pytz for DST accuracy.
        return datetime.now(tz=dt_timezone(dt_timedelta(hours=-4)))


def _et_hhmm(hour: int, minute: int) -> str:
    """Return an ET wall-clock HH:MM string for schedule.at(..., ET_TIMEZONE)."""
    return f"{hour:02d}:{minute:02d}"


def _is_first_of_month() -> bool:
    return _now_et().day == 1


def _is_regular_market_session() -> bool:
    now = _now_et()
    if now.weekday() >= 5:
        return False
    hhmm = now.strftime("%H:%M")
    return "09:33" <= hhmm <= "16:00"


def _is_quote_refresh_session() -> bool:
    """Gate for quote-only refreshes: allow from 09:30 (before decision gate at 09:33)."""
    now = _now_et()
    if now.weekday() >= 5:
        return False
    hhmm = now.strftime("%H:%M")
    return "09:30" <= hhmm <= "16:00"


# ── Task implementations ───────────────────────────────────────────────────────

def run_morning_briefing() -> None:
    """09:25 ET — upcoming earnings and macro events."""
    log.info("Running morning briefing...")
    try:
        from mypeice.agents.investment.earnings import EarningsService
        from mypeice.agents.investment.portfolio import PortfolioService
        from mypeice.agents.investment.prices import PriceService

        price_service = PriceService()
        portfolio_service = PortfolioService(price_provider=price_service)
        earnings_service = EarningsService()

        positions = portfolio_service.get_positions()
        tickers = [p["ticker"] for p in positions]
        calendar = earnings_service.full_calendar(tickers, days_ahead=14)

        upcoming = calendar.get("portfolio_earnings", [])
        macro = calendar.get("macro_events", [])

        if upcoming:
            log.info(
                "Upcoming earnings: %s",
                [(e["ticker"], e["next_earnings"]) for e in upcoming],
            )
        if macro:
            log.info("Macro events: %s", [(e["event"], e["date"]) for e in macro])

        # Pre-warm opportunity scorecard
        try:
            import httpx as _httpx
            _api_port = os.getenv("API_PORT", "8000")
            _httpx.get(f"http://localhost:{_api_port}/investment/opportunity-scorecard", timeout=60)
            log.info("Opportunity scorecard pre-warmed")
        except Exception as _exc:
            log.warning("Scorecard pre-warm failed (API may not be running): %s", _exc)

    except Exception as exc:
        log.error("Morning briefing failed: %s", exc, exc_info=True)


def run_entry_timing_refresh() -> None:
    """Hourly — refresh buy-timing advice with earnings and macro context."""
    log.info("Refreshing entry timing advice...")
    try:
        from mypeice.agents.investment.allocation import AllocationService
        from mypeice.agents.investment.earnings import EarningsService
        from mypeice.agents.investment.entry_timing import EntryTimingService
        from mypeice.agents.investment.optimization import OptimizationService
        from mypeice.agents.investment.portfolio import PortfolioService
        from mypeice.agents.investment.prices import PriceService

        price_service = PriceService()
        portfolio_service = PortfolioService(price_provider=price_service)
        allocation_service = AllocationService(
            price_service=price_service,
            optimization_service=OptimizationService(price_provider=price_service),
        )
        entry_service = EntryTimingService(
            portfolio_service=portfolio_service,
            price_service=price_service,
            allocation_service=allocation_service,
            earnings_service=EarningsService(),
        )
        cash_available = float(os.getenv("ENTRY_TIMING_CASH_AVAILABLE", "0") or 0)
        advice = entry_service.refresh(cash_available=cash_available)
        log.info(
            "Entry timing: %s",
            advice.get("summary", "no summary"),
        )
    except Exception as exc:
        log.error("Entry timing refresh failed: %s", exc, exc_info=True)


def run_shadow_live_quote_refresh() -> None:
    """Refresh shadow-live quote cache during regular market hours."""
    if not SHADOW_LIVE_SCHEDULER_ENABLED or not _is_quote_refresh_session():
        return
    log.info("Refreshing Phase13 shadow-live quote cache...")
    try:
        import httpx

        api_port = os.getenv("API_PORT", "8000")
        limit = os.getenv("SHADOW_LIVE_QUOTE_REFRESH_LIMIT", "20")
        response = httpx.post(
            f"http://localhost:{api_port}/investment/shadow-live/phase13/quotes/refresh",
            params={"limit": limit},
            timeout=60,
        )
        response.raise_for_status()
        payload = response.json()
        log.info(
            "Shadow-live quote refresh complete: quote_count=%s source=%s",
            payload.get("quote_count"),
            (payload.get("candidate_summary") or {}).get("source"),
        )
    except Exception as exc:
        log.error("Shadow-live quote refresh failed: %s", exc, exc_info=True)


def run_shadow_live_phase13() -> None:
    """Run one 30m Phase13 shadow-live decision pass during regular market hours."""
    if not SHADOW_LIVE_SCHEDULER_ENABLED or not _is_regular_market_session():
        return
    log.info("Running Phase13 shadow-live decision pass...")
    try:
        import httpx

        api_port = os.getenv("API_PORT", "8000")
        limit = os.getenv("SHADOW_LIVE_PHASE13_LIMIT", "5")
        response = httpx.post(
            f"http://localhost:{api_port}/investment/shadow-live/phase13/run",
            params={"limit": limit, "include_diagnostics": "true"},
            timeout=180,
        )
        response.raise_for_status()
        payload = response.json()
        summary = payload.get("candidate_summary") or {}
        log.info(
            "Phase13 shadow-live complete: candidates=%s source=%s trades=%s",
            summary.get("candidate_count"),
            summary.get("source"),
            payload.get("paper_trade_count") or payload.get("paper_trades_total"),
        )
    except Exception as exc:
        log.error("Phase13 shadow-live run failed: %s", exc, exc_info=True)


def run_market_close_tasks() -> None:
    """09:30 ET — snapshot + alerts + email digest.

    Also triggers the monthly report on the first calendar day of each month.
    """
    log.info("Running daily digest tasks...")
    try:
        from mypeice.agents.investment.alerts import AlertService
        from mypeice.agents.investment.allocation import AllocationService
        from mypeice.agents.investment.broker_integration import BrokerIntegrationAgent
        from mypeice.agents.investment.brokers.mock import MockBrokerClient
        from mypeice.agents.investment.brokers.schwab import SchwabBrokerClient
        from mypeice.agents.investment.calculator import project_to_goal
        from mypeice.agents.investment.daily_brief import DailyBriefService
        from mypeice.agents.investment.email_digest import EmailDigestService
        from mypeice.agents.investment.live_signal_journal import LiveSignalJournalService
        from mypeice.agents.investment.optimization import OptimizationService
        from mypeice.agents.investment.portfolio import PortfolioService
        from mypeice.agents.investment.prices import PriceService
        from mypeice.agents.investment.snapshots import SnapshotService

        price_service = PriceService()
        portfolio_service = PortfolioService(price_provider=price_service)
        snapshot_service = SnapshotService(portfolio_service=portfolio_service)
        alert_service = AlertService()
        email_service = EmailDigestService()
        optimization_service = OptimizationService(price_provider=price_service)
        allocation_service = AllocationService(
            price_service=price_service,
            optimization_service=optimization_service,
        )
        daily_brief_service = DailyBriefService(store=portfolio_service.store)
        live_signal_journal = LiveSignalJournalService(
            store=portfolio_service.store,
            price_provider=price_service,
        )
        schwab_client = SchwabBrokerClient(profile="account")
        broker_client = (
            schwab_client
            if os.getenv("SCHWAB_USE_REAL", "").lower() in {"1", "true", "yes"}
            and schwab_client.is_configured()
            else MockBrokerClient()
        )
        broker_agent = BrokerIntegrationAgent(
            client=broker_client,
            store=portfolio_service.store,
            portfolio_service=portfolio_service,
        )

        # 1. Broker sync before all portfolio intelligence steps
        broker_snapshot: dict[str, object] = {}
        try:
            broker_sync = broker_agent.sync_all()
            if broker_sync.get("status") == "completed":
                broker_agent.reconcile_to_portfolio()
            broker_snapshot = {
                "sync": broker_sync,
                "status": broker_agent.get_status(),
                "balance": broker_agent.get_balance() or {},
            }
            log.info("Broker sync: %s", broker_sync)
        except Exception as exc:
            broker_snapshot = {"error": str(exc), "status": broker_agent.get_status()}
            log.error("Broker sync failed: %s", exc, exc_info=True)

        # 2. Portfolio snapshot
        snap = snapshot_service.daily_snapshot(refresh_prices=True)
        log.info("Snapshot: $%,.2f", snap["total_value"])

        # 3. Alert check (re-use snapshot prices — no second yfinance call)
        summary = portfolio_service.get_portfolio_summary(refresh_prices=False)
        current_prices = {
            p["ticker"]: float(p["current_price"])
            for p in summary.get("positions", [])
        }
        fired_alerts = alert_service.check_and_fire(current_prices)
        if fired_alerts:
            log.info("Alerts fired: %s", [a["ticker"] for a in fired_alerts])

        # 4. Goal tracker
        current_value = float(summary.get("total_value") or 0)
        goal = project_to_goal(
            current_value=current_value,
            target_value=200000,
            years_remaining=10,
            monthly_contribution=500,
            assumed_annual_return=0.12,
        )

        # 5. Allocation plan (only if DAILY_ACTION_BUDGET is set in .env)
        action_budget = float(os.getenv("DAILY_ACTION_BUDGET", "0") or 0)
        action_plan = allocation_service.recommend_allocation(
            summary,
            cash_available=action_budget,
        )

        # 6. Market events -> portfolio impact brief
        daily_brief = daily_brief_service.generate(
            portfolio_summary=summary,
            allocation_plan=action_plan,
            top_n=5,
        )
        log.info(
            "Daily brief: %s events scanned, default action=%s",
            daily_brief.get("total_events_scanned"),
            daily_brief.get("default_action"),
        )
        live_capture = live_signal_journal.capture(top_n=5, exclude_owned=True)
        outcome_update = live_signal_journal.update_outcomes()
        log.info(
            "Live signal journal: captured=%s outcomes_updated=%s",
            live_capture.get("signals_captured"),
            outcome_update.get("signals_updated"),
        )

        # 7. Gem candidates — run on 1st of month only (yfinance cost control)
        gem_candidates: dict = {}
        if _is_first_of_month():
            try:
                from mypeice.agents.investment.gem_backtest import GemBacktestService
                gem_svc = GemBacktestService(price_provider=price_service)
                owned = {p["ticker"] for p in summary.get("positions", [])}
                gem_candidates = gem_svc.get_current_candidates(
                    top_n=5,
                    excluded_tickers=owned,
                )
                log.info(
                    "Gem candidates: %s",
                    [c["ticker"] for c in gem_candidates.get("candidates", [])],
                )
            except Exception as exc:
                log.warning("Gem scoring failed: %s", exc)

        # 8. Daily digest email
        result = email_service.send_daily_digest(
            portfolio_summary=summary,
            alerts_fired=fired_alerts,
            goal_tracker=goal,
            action_plan=action_plan,
            daily_brief=daily_brief,
            broker_snapshot=broker_snapshot,
            gem_candidates=gem_candidates if gem_candidates else None,
        )
        log.info("Daily digest: %s", result)

        # 8. Monthly report on the 1st of each month
        if _is_first_of_month():
            _run_monthly_report(
                email_service=email_service,
                portfolio_service=portfolio_service,
                allocation_service=allocation_service,
                summary=summary,
                goal=goal,
            )

        # 9. Journal audit and validation
        try:
            from mypeice.agents.investment.journal import JournalAuditService
            journal_audit = JournalAuditService(store=portfolio_service.store)
            audit_count = journal_audit.run()
            log.info("Journal audit: %d recommendations updated", audit_count)

            from mypeice.agents.investment.validation_service import ValidationService
            val_snapshot = ValidationService(store=portfolio_service.store).run()
            log.info("Validation snapshot: status=%s", val_snapshot.get("status"))
        except Exception as exc:
            log.error("Journal audit/validation failed: %s", exc, exc_info=True)

    except Exception as exc:
        log.error("Daily digest task failed: %s", exc, exc_info=True)


def run_compression_and_evaluate() -> None:
    """Compress daily events into facts and evaluate active hypotheses."""
    log.info("Running compression and hypothesis evaluation...")
    try:
        from mypeice.agents.investment.event_compression import EventCompressionService
        from mypeice.agents.investment.hypothesis_evaluator import HypothesisEvaluator
        from mypeice.agents.investment.hypothesis_tracker import HypothesisTracker
        from mypeice.agents.investment.prices import PriceService
        from mypeice.agents.investment.world_model_store import WorldModelStore

        as_of = _now_et().date().isoformat()
        wm = WorldModelStore()
        tracker = HypothesisTracker()
        svc = EventCompressionService(wm_store=wm, hypothesis_tracker=tracker)
        compress_result = svc.compress_day(as_of)
        log.info(
            "compression: %d facts saved, %d hypotheses created",
            compress_result.get("facts_saved", 0),
            compress_result.get("hypotheses_created", 0),
        )

        evaluator = HypothesisEvaluator(tracker=tracker, price_service=PriceService())
        eval_result = evaluator.run_daily_evaluation(as_of=as_of)
        log.info(
            "hypothesis evaluation: %d evaluated, %d skipped",
            eval_result.get("evaluated", 0),
            eval_result.get("skipped", 0),
        )
    except Exception as exc:
        log.error("Compression and evaluation failed: %s", exc, exc_info=True)


def _run_monthly_report(
    *,
    email_service: object,
    portfolio_service: object,
    allocation_service: object,
    summary: dict,
    goal: dict,
) -> None:
    """Send the richer monthly report on the first of each month."""
    log.info("Running monthly report...")
    try:
        from mypeice.agents.investment.benchmark import BenchmarkService
        from mypeice.agents.investment.email_digest import EmailDigestService
        from mypeice.agents.investment.prices import PriceService
        from mypeice.agents.investment.snapshots import SnapshotService
        from mypeice.agents.investment.trades import TradeService

        assert isinstance(email_service, EmailDigestService)

        trade_service = TradeService()
        month = _now_et().strftime("%Y-%m")
        year = _now_et().year

        realized = trade_service.realized_pnl_summary(year=year)
        dividends = trade_service.dividend_summary(year=year)

        snap_service = SnapshotService(portfolio_service=portfolio_service)  # type: ignore[arg-type]
        perf = snap_service.performance_summary()

        # Benchmark comparison vs QQQ
        bm_service = BenchmarkService(price_provider=PriceService())
        benchmark = bm_service.compare(perf)

        result = email_service.send_monthly_report(
            portfolio_summary=summary,
            goal_tracker=goal,
            realized_pnl=realized,
            dividend_summary=dividends,
            performance=perf,
            benchmark=benchmark,
            month=month,
        )
        log.info("Monthly report: %s", result)
    except Exception as exc:
        log.error("Monthly report failed: %s", exc, exc_info=True)


# ── Scheduler status (for API endpoint) ───────────────────────────────────────

def get_next_run_times() -> list[dict]:
    """Return upcoming scheduled jobs as a list for the status endpoint.

    Only meaningful when the scheduler process is running. When called from
    the API process this returns an empty list — the API and scheduler run
    as separate processes.
    """
    try:
        import schedule
        jobs = []
        for job in schedule.jobs:
            jobs.append({
                "tag": str(job.tags) if job.tags else str(job.job_func),
                "next_run": job.next_run.isoformat() if job.next_run else None,
                "interval": str(job.interval),
                "unit": job.unit,
            })
        return jobs
    except Exception:
        return []


# ── Entry point ────────────────────────────────────────────────────────────────

def main() -> None:
    try:
        import schedule
    except ImportError:
        log.error("Install: pip install schedule pytz --break-system-packages")
        return

    weekdays = [
        schedule.every().monday,
        schedule.every().tuesday,
        schedule.every().wednesday,
        schedule.every().thursday,
        schedule.every().friday,
    ]

    for day in weekdays:
        day.at(MORNING_BRIEFING_TIME, ET_TIMEZONE).do(run_morning_briefing).tag(
            "morning_briefing"
        )
        day.at(DAILY_DIGEST_TIME, ET_TIMEZONE).do(run_market_close_tasks).tag(
            "daily_digest"
        )
        day.at("18:30", ET_TIMEZONE).do(run_compression_and_evaluate).tag(
            "compression_evaluate"
        )
        # Opening-range entry scans: catch ORB breakouts before first 30m bar
        day.at("09:33", ET_TIMEZONE).do(run_shadow_live_phase13).tag("shadow_live_opening_scan")
        day.at("09:39", ET_TIMEZONE).do(run_shadow_live_phase13).tag("shadow_live_opening_scan")
        day.at("09:45", ET_TIMEZONE).do(run_shadow_live_phase13).tag("shadow_live_opening_scan")

    schedule.every(ENTRY_TIMING_REFRESH_MINUTES).minutes.do(
        run_entry_timing_refresh
    ).tag("entry_timing_refresh")
    schedule.every(SHADOW_LIVE_QUOTE_REFRESH_SECONDS).seconds.do(
        run_shadow_live_quote_refresh
    ).tag("shadow_live_quote_refresh")
    schedule.every(SHADOW_LIVE_DECISION_REFRESH_MINUTES).minutes.do(
        run_shadow_live_phase13
    ).tag("shadow_live_phase13")
    run_entry_timing_refresh()

    log.info(
        "Scheduler started. Entry timing refreshes every %s minutes. "
        "Morning briefing at %s %s, daily digest at %s %s. "
        "Compression + evaluation at 18:30 %s. "
        "Monthly report fires on 1st of month with the daily digest. "
        "Shadow-live enabled=%s quote refresh every %ss, decision pass every %sm during regular market hours. "
        "Opening-range entry scans at 09:33/09:39/09:45 ET.",
        ENTRY_TIMING_REFRESH_MINUTES,
        MORNING_BRIEFING_TIME,
        ET_TIMEZONE,
        DAILY_DIGEST_TIME,
        ET_TIMEZONE,
        ET_TIMEZONE,
        SHADOW_LIVE_SCHEDULER_ENABLED,
        SHADOW_LIVE_QUOTE_REFRESH_SECONDS,
        SHADOW_LIVE_DECISION_REFRESH_MINUTES,
    )

    while True:
        schedule.run_pending()
        time.sleep(30)


if __name__ == "__main__":
    main()
