"""Background scheduler — run this as a separate process alongside the API.

Usage:
    python -m v3.agents.investment.scheduler

Tasks (all times US/Eastern, DST-aware):
    Weekdays 09:25 ET  — morning briefing (earnings + macro events)
    Weekdays 09:30 ET  — daily snapshot + alert check + email digest
    Every hour       — refresh buy-timing advice
    1st of month 09:30 ET — monthly report email

Requires:
    pip install schedule pytz
"""
from __future__ import annotations

import functools
import json
import logging
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from v3.config_env import load_dotenv_if_present

load_dotenv_if_present()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

ET_TIMEZONE = "US/Eastern"
MORNING_BRIEFING_TIME = "09:25"
DAILY_DIGEST_TIME = "09:30"
WEEKDAY_NAMES = ("monday", "tuesday", "wednesday", "thursday", "friday")
SIP_SCAN_TIME_ET = "16:15"
ENTRY_TIMING_REFRESH_MINUTES = 60
V3_TA_HOURLY_ENABLED = os.getenv("MYPEICE_V3_TA_HOURLY_ENABLED", "0").lower() in {
    "1",
    "true",
    "yes",
    "on",
}
V3_TA_PREMARKET_ENABLED = os.getenv("MYPEICE_V3_TA_PREMARKET_ENABLED", "0").lower() in {
    "1",
    "true",
    "yes",
    "on",
}
V3_TA_PREMARKET_TIME_ET = os.getenv("MYPEICE_V3_TA_PREMARKET_TIME_ET", "08:00")
V3_TA_REFRESH_MINUTES = int(os.getenv("MYPEICE_V3_TA_REFRESH_MINUTES", "60") or 60)
# Just after the bell: the session reads regular and quotes are live, so the
# premarket committee's verdicts execute against today's open rather than
# whenever the drifting hourly grid happens to land.
V3_TA_OPEN_PASS_TIME_ET = os.getenv("MYPEICE_V3_TA_OPEN_PASS_TIME_ET", "09:35")
# The long-horizon lane left this scheduler on 2026-08-03: its 19:00 slot sat
# behind the SIP full-market scan in this single-threaded chain, and a slow
# Yahoo day (16:58->19:53) pushed the committee to 19:54. It now runs as
# launchd `com.mypeice.long-horizon-lane` (19:00 ET weekdays), which cannot be
# queued behind anything here; the enabled gate moved into the script itself.
V3_TA_HTTP_TIMEOUT_SECONDS = float(os.getenv("MYPEICE_V3_TA_HTTP_TIMEOUT_SECONDS", "3600") or 3600)
V3_TA_PREMARKET_HTTP_TIMEOUT_SECONDS = float(
    os.getenv("MYPEICE_V3_TA_PREMARKET_HTTP_TIMEOUT_SECONDS", "5400") or 5400
)

# ── Timezone helpers ───────────────────────────────────────────────────────────

def _internal_api_base_url() -> str:
    base_url = os.getenv("MYPEICE_INTERNAL_API_BASE_URL")
    if base_url:
        return base_url.rstrip("/")
    return f"http://localhost:{os.getenv('API_PORT', '8000')}"


def _internal_api_url(path: str) -> str:
    return f"{_internal_api_base_url()}{path}"


def _v3_api_base_url() -> str:
    """The V3 lane's own app. Its run endpoints used to live on the V1 service, so
    a lane that shares nothing with V1 could not take an entry or an exit unless
    the process serving a dashboard it never reads was up."""
    base_url = os.getenv("MYPEICE_V3_API_BASE_URL")
    if base_url:
        return base_url.rstrip("/")
    # TLS on 8000 since 2026-07-31: Schwab's registered redirect_uri pins the
    # port, so the v3 app had to take it. MYPEICE_V3_API_BASE_URL still wins.
    return f"https://127.0.0.1:{os.getenv('V3_API_PORT', '8000')}"


def _v3_api_url(path: str) -> str:
    return f"{_v3_api_base_url()}{path}"


def _v3_api_verify_ssl() -> bool:
    base_url = _v3_api_base_url()
    return not base_url.startswith(("https://127.0.0.1", "https://localhost"))


def _internal_api_verify_ssl() -> bool:
    base_url = _internal_api_base_url()
    return not base_url.startswith(("https://127.0.0.1", "https://localhost"))

def _now_et() -> datetime:
    """Return the current time in US/Eastern (stdlib zoneinfo, DST-aware)."""
    return datetime.now(tz=ZoneInfo("US/Eastern"))


def _et_hhmm(hour: int, minute: int) -> str:
    """Return an ET wall-clock HH:MM string for schedule.at(..., ET_TIMEZONE)."""
    return f"{hour:02d}:{minute:02d}"


def _is_first_of_month() -> bool:
    return _now_et().day == 1


def _is_weekday() -> bool:
    return _now_et().weekday() < 5


def _is_regular_market_session() -> bool:
    now = _now_et()
    if now.weekday() >= 5:
        return False
    hhmm = now.strftime("%H:%M")
    return "09:33" <= hhmm <= "16:00"



# ── Task implementations ───────────────────────────────────────────────────────

def run_morning_briefing() -> None:
    """09:25 ET — upcoming earnings and macro events."""
    log.info("Running morning briefing...")
    try:
        from v3.agents.investment.earnings import EarningsService
        from v3.agents.investment.portfolio import PortfolioService
        from v3.agents.investment.prices import PriceService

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

        # Re-grade opportunity scorecard premarket so overnight/morning catalyst
        # context supersedes any card generated just after midnight.
        try:
            import httpx as _httpx
            _resp = _httpx.get(
                _internal_api_url("/investment/opportunity-scorecard?refresh=true"),
                timeout=300,
                verify=_internal_api_verify_ssl(),
            )
            _resp.raise_for_status()
            log.info("Opportunity scorecard re-graded premarket")
        except Exception as _exc:
            log.warning("Scorecard pre-warm failed (API may not be running): %s", _exc)

    except Exception as exc:
        log.error("Morning briefing failed: %s", exc, exc_info=True)


def run_schwab_token_watch() -> None:
    """Mail the re-auth link before market data goes blind (2026-07-31: it did,
    at 10:58 ET, and only a stale price source revealed it)."""
    try:
        import sys

        sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "scripts"))
        from schwab_token_watch import check

        # market_data feeds quotes; account places the paired orders AND runs
        # the 15:52 flatten -- its token dying is a safety event, not a data
        # event, so both are watched.
        for profile in ("market_data", "account"):
            result = check(profile)
            if result.get("sent"):
                log.warning("Schwab token watch (%s): %s — re-auth mail sent",
                            profile, result.get("status"))
    except Exception as exc:
        log.error("Schwab token watch failed: %s", exc, exc_info=True)


def run_entry_timing_refresh() -> None:
    """Hourly — refresh buy-timing advice with earnings and macro context."""
    log.info("Refreshing entry timing advice...")
    try:
        from v3.agents.investment.allocation import AllocationService
        from v3.agents.investment.earnings import EarningsService
        from v3.agents.investment.entry_timing import EntryTimingService
        from v3.agents.investment.optimization import OptimizationService
        from v3.agents.investment.portfolio import PortfolioService
        from v3.agents.investment.prices import PriceService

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


def run_v3_tradingagents_hourly() -> None:
    """Run the V3 TradingAgents paper lane during regular market hours.

    This is cache-backed by the V3 lane itself: repeated same-day runs reuse
    existing ticker decisions and only compute newly admitted candidates.

    Since the PEAD redesign (2026-08-22, spec §5) held names are no longer in
    the hourly committee queue at all: `held_review_due` in av_selector gates
    their portfolio-review seats to Fridays plus event-triggered days. The
    hourly pass still matters for entry-candidate fills, quote marks, and
    consuming the watcher's stop queue and the time-exit clock.
    """
    if not V3_TA_HOURLY_ENABLED or not _is_regular_market_session():
        return
    log.info("Running V3 TradingAgents paper lane...")
    try:
        import httpx

        response = httpx.post(
            _v3_api_url("/investment/v3-tradingagents/run"),
            timeout=V3_TA_HTTP_TIMEOUT_SECONDS,
            verify=_v3_api_verify_ssl(),
        )
        response.raise_for_status()
        payload = response.json()
        # A wedged run answers instantly and looks like a healthy skip, so the
        # lane can stop trading without a single line saying so. Log it at error
        # level once the API says the holder is past the wedged mark.
        if payload.get("stuck_suspected"):
            log.error(
                "V3 TradingAgents lane is not running passes: a %s run has held the "
                "lock for %.0f minutes. %s",
                payload.get("running_kind"),
                (payload.get("running_seconds") or 0) / 60.0,
                payload.get("message", ""),
            )
            return
        if payload.get("status") == "overlap_blocked":
            log.info(
                "V3 TradingAgents skipped: a %s run has held the lock for %.0fs",
                payload.get("running_kind"),
                payload.get("running_seconds") or 0,
            )
            return
        log.info(
            "V3 TradingAgents complete: status=%s candidates=%s computed=%s trades=%s",
            payload.get("status", "ok"),
            len(payload.get("evaluation_set") or []),
            (payload.get("daily_report") or {}).get("v3_decision_computed_count"),
            payload.get("paper_trade_count"),
        )
        # `computed` counts attempts, not decisions, so the line above is
        # identical whether the committee answered or every call 429'd.
        # 2026-08-11: the OpenAI balance ran out, the quick slot failed on all
        # ten names, and the 09:35 and 10:28 passes reported
        # `status=ok candidates=10 computed=10` while the lane decided nothing.
        # Premarket caught it because that handler inspects its rows; this one
        # did not look. The no-decision watchdog does not cover the gap either
        # — it needs two consecutive all-dark DAYS, and a same-day recovery
        # erases the first one from its history.
        report = payload.get("daily_report") or {}
        evaluated = len(report.get("v3_evaluation_set") or payload.get("evaluation_set") or [])
        no_decision = int(report.get("v3_no_decision_count") or 0)
        if no_decision and evaluated:
            log.error(
                "V3 TradingAgents pass decided nothing for %s/%s names — counts=%s. "
                "`computed` counts attempts; check the committee's providers.",
                no_decision, evaluated, report.get("v3_decision_counts"),
            )
    except Exception as exc:
        log.error("V3 TradingAgents run failed: %s", exc, exc_info=True)


def run_decision_outcome_audit() -> None:
    """18:45 ET — score committee decisions against forward bars.

    The audit script prints its report and writes the nightly verdict snapshot
    to runtime/research/v3_outcome_audit/<date>.json; running it here is what
    turns the re-runnable audit into a daily time series. Subprocess for the
    same reason as the long-horizon lane: keep the scheduler loop free.
    """
    import subprocess
    import sys as _sys

    root = Path(__file__).resolve().parents[4]
    log.info("Running decision-outcome audit...")
    try:
        result = subprocess.run(
            [_sys.executable, str(root / "scripts" / "v3_decision_outcome_audit.py")],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=600,
        )
        if result.returncode != 0:
            log.error("Decision-outcome audit exited %s: %s", result.returncode,
                      (result.stderr or "")[-800:])
            return
        summary = [line.strip() for line in (result.stdout or "").splitlines()
                   if "VERDICT" in line or line.startswith("snapshot written")]
        log.info("Decision-outcome audit complete: %s",
                 " | ".join(summary[-4:]) or "no summary")
    except subprocess.TimeoutExpired:
        log.error("Decision-outcome audit timed out after 600s")
    except Exception as exc:
        log.error("Decision-outcome audit failed: %s", exc, exc_info=True)


def run_v3_tradingagents_premarket() -> None:
    """Kick off the V3 premarket committee without waiting for it.

    The committee runs 70-90 minutes inside v3-app, and this scheduler is a
    single `schedule.run_pending()` loop: waiting for the response parks every
    later stage behind it. On 2026-08-19 the 08:00 stage fired 27 minutes late
    and then held the loop from 08:27 to the 90-minute HTTP timeout, taking the
    hourly entry-timing passes down with it — while the committee itself was
    computing normally. Completion is visible in the premarket artifact; the
    loop does not need to hold a socket open to learn it.

    No overlap guard here on purpose: `lane_run_lock` is a non-blocking file
    lock, so a second kick returns `overlap_blocked` instead of running twice.
    """
    if not V3_TA_PREMARKET_ENABLED:
        return
    threading.Thread(
        target=_run_v3_tradingagents_premarket_call,
        name="v3-premarket-committee",
        daemon=True,
    ).start()


def _run_v3_tradingagents_premarket_call() -> None:
    """The blocking call, off the scheduler loop. Logs exactly as before."""
    log.info("Running V3 TradingAgents premarket committee...")
    try:
        import httpx

        response = httpx.post(
            _v3_api_url("/investment/v3-tradingagents/premarket/run"),
            timeout=V3_TA_PREMARKET_HTTP_TIMEOUT_SECONDS,
            verify=_v3_api_verify_ssl(),
        )
        response.raise_for_status()
        payload = response.json()
        log.info(
            "V3 premarket committee complete: status=%s date=%s reviewed=%s computed=%s summary=%s",
            payload.get("status"),
            payload.get("trading_date"),
            len(payload.get("evaluation_set") or []),
            payload.get("decision_computed_count"),
            payload.get("summary"),
        )
        # A per-ticker failure is a soft HOLD by design (data gaps are normal),
        # so a whole dark session still answers status=ready with an all-
        # 'no_decision' summary and no ERROR anywhere. 2026-08-06: a stale
        # server process failed packet build on 10/10 names and nothing said so.
        errored = [r for r in (payload.get("rows") or []) if r.get("error")]
        if errored:
            log.error(
                "V3 premarket committee: %s/%s names produced no decision — %s | first error: %s",
                len(errored),
                len(payload.get("rows") or []),
                ", ".join(str(r.get("ticker")) for r in errored[:10]),
                errored[0].get("error"),
            )
    except Exception as exc:
        log.error("V3 TradingAgents premarket committee failed: %s", exc, exc_info=True)


def run_market_close_tasks() -> None:
    """09:30 ET — snapshot + alerts + email digest.

    Also triggers the monthly report on the first calendar day of each month.
    """
    log.info("Running daily digest tasks...")
    try:
        from v3.agents.investment.alerts import AlertService
        from v3.agents.investment.allocation import AllocationService
        from v3.agents.investment.broker_integration import BrokerIntegrationAgent
        from v3.agents.investment.brokers.mock import MockBrokerClient
        from v3.agents.investment.brokers.schwab import SchwabBrokerClient
        from v3.agents.investment.calculator import project_to_goal
        from v3.agents.investment.daily_brief import DailyBriefService
        from v3.agents.investment.email_digest import EmailDigestService
        from v3.agents.investment.live_signal_journal import LiveSignalJournalService
        from v3.agents.investment.optimization import OptimizationService
        from v3.agents.investment.portfolio import PortfolioService
        from v3.agents.investment.prices import PriceService
        from v3.agents.investment.snapshots import SnapshotService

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
        # %-style logging has no thousands-separator flag ("%,.2f" is not a
        # valid conversion and crashes the logging module itself) — format
        # the value first and pass it through %s.
        log.info("Snapshot: $%s", f"{snap['total_value']:,.2f}")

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
                from v3.agents.investment.gem_backtest import GemBacktestService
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
            from v3.agents.investment.journal import JournalAuditService
            journal_audit = JournalAuditService(store=portfolio_service.store)
            audit_count = journal_audit.run()
            log.info("Journal audit: %d recommendations updated", audit_count)

            from v3.agents.investment.validation_service import ValidationService
            val_snapshot = ValidationService(store=portfolio_service.store).run()
            log.info("Validation snapshot: status=%s", val_snapshot.get("status"))
        except Exception as exc:
            log.error("Journal audit/validation failed: %s", exc, exc_info=True)

    except Exception as exc:
        log.error("Daily digest task failed: %s", exc, exc_info=True)


def run_sip_universe_scan() -> None:
    """16:15 ET — after-close stocks-in-play universe scan, then the paper lane.

    Swing Platform V2 Component A: screens the live discovery feed + pool
    universe against the frozen RVOL/price/dollar-vol/ATR% thresholds and
    appends one idempotent ledger row. The scan itself still feeds no gate or
    score; the H1 evaluator remains observation-only.

    The SIP paper lane then consumes that row (same job, so the ordering is
    guaranteed — the lane needs today's row to exist). It is PAPER ONLY and
    runs a frozen, deliberately UNVALIDATED execution policy: its purpose is
    to exercise the execution pipeline and produce forward execution-layer
    facts, NOT to supply edge evidence. Its own try/except keeps a lane
    failure from ever taking down the scan.
    """
    if not _is_weekday():
        return
    log.info("Running SIP universe scan...")
    try:
        from v3.agents.investment.sip_scan import (
            DEFAULT_ARTIFACT_PATH,
            DEFAULT_LEDGER_PATH,
            run_sip_scan,
        )

        result = run_sip_scan(ledger_path=DEFAULT_LEDGER_PATH, artifact_path=DEFAULT_ARTIFACT_PATH)
        if result.get("skipped"):
            log.info("SIP universe scan skipped: %s", result["skipped"])
        else:
            log.info("SIP universe scan complete: %d tickers", len(result.get("tickers", [])))
    except Exception as exc:
        log.error("SIP universe scan failed: %s", exc, exc_info=True)

    try:
        from v3.agents.investment.sip_paper_lane import is_enabled, run_paper_lane

        if not is_enabled():
            log.info("SIP paper lane disabled (MYPEICE_SIP_PAPER_LANE_ENABLED)")
        else:
            report = run_paper_lane()
            if report.get("skipped"):
                log.info("SIP paper lane skipped: %s", report["skipped"])
            else:
                log.info(
                    "SIP paper lane: %d trades, %d open, %d pending",
                    len(report.get("trades") or []),
                    (report.get("summary") or {}).get("open_positions", 0),
                    (report.get("summary") or {}).get("pending_entries", 0),
                )
    except Exception as exc:
        log.error("SIP paper lane failed: %s", exc, exc_info=True)

    # Parallel full-market capture (spec 7515f3fa6): after the H1 row and
    # the lane, so its network weight can never delay them; observation only.
    try:
        from v3.agents.investment.sip_fullmarket_scan import (
            is_enabled as fullmarket_enabled,
        )
        from v3.agents.investment.sip_fullmarket_scan import (
            run_fullmarket_scan,
        )

        if not fullmarket_enabled():
            log.info("SIP full-market scan disabled (MYPEICE_SIP_FULLMARKET_ENABLED)")
        else:
            result = run_fullmarket_scan()
            if result.get("skipped"):
                log.info("SIP full-market scan skipped: %s", result["skipped"])
            else:
                coverage = result.get("coverage_vs_keyhole") or {}
                log.info(
                    "SIP full-market scan: %d finalists of %s symbols (sanity_dropped=%s); "
                    "keyhole missed %d",
                    len(result.get("tickers") or []),
                    result.get("symbols_screened"),
                    result.get("sanity_dropped"),
                    len(coverage.get("fullmarket_only") or []),
                )
    except Exception as exc:
        log.error("SIP full-market scan failed: %s", exc, exc_info=True)

    # Semantic catalyst tags (spec 68071944a): LAST — reads the day's ledger
    # rows from both lanes, writes the observation-only sidecar. Cents/day;
    # failure can never damage the scans above.
    try:
        from v3.agents.investment.sip_semantic_tags import (
            is_enabled as semantic_tags_enabled,
        )
        from v3.agents.investment.sip_semantic_tags import (
            run_semantic_tags,
        )

        if not semantic_tags_enabled():
            log.info("SIP semantic tags disabled (MYPEICE_SIP_SEMANTIC_TAGS_ENABLED)")
        else:
            tag_report = run_semantic_tags()
            log.info("SIP semantic tags: %s", tag_report.get("lanes"))
    except Exception as exc:
        log.error("SIP semantic tags failed: %s", exc, exc_info=True)


def run_compression_and_evaluate() -> None:
    """Compress daily events into facts and evaluate active hypotheses."""
    log.info("Running compression and hypothesis evaluation...")
    try:
        from v3.agents.investment.event_compression import EventCompressionService
        from v3.agents.investment.hypothesis_evaluator import HypothesisEvaluator
        from v3.agents.investment.hypothesis_tracker import HypothesisTracker
        from v3.agents.investment.prices import PriceService
        from v3.agents.investment.world_model_store import WorldModelStore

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
        from v3.agents.investment.benchmark import BenchmarkService
        from v3.agents.investment.email_digest import EmailDigestService
        from v3.agents.investment.prices import PriceService
        from v3.agents.investment.snapshots import SnapshotService
        from v3.agents.investment.trades import TradeService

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

def _weekday_job(schedule_module, day_name: str):
    return getattr(schedule_module.every(), day_name)


def _weekday_wall_clock_stages() -> tuple[tuple[str, Any, str], ...]:
    """(ET time, job, tag) for every once-a-weekday stage.

    One table, read by both the registration and the missed-stage check, so the
    alarm cannot drift from what is actually scheduled.

    The open pass is an anchored first pass of the session. The hourly job is
    registered as `every(N).minutes`, whose grid drifts forward by however long
    each run takes: by 2026-07-30 it had moved to 10:01, so the premarket
    committee's SELL on CLS waited 31 minutes after the open to execute. Five
    minutes past the bell the session is regular and quotes are live, so the
    night's verdicts are acted on while they are still about today's open.
    """
    return (
        (MORNING_BRIEFING_TIME, run_morning_briefing, "morning_briefing"),
        (DAILY_DIGEST_TIME, run_market_close_tasks, "daily_digest"),
        (V3_TA_PREMARKET_TIME_ET, run_v3_tradingagents_premarket, "v3_tradingagents_premarket"),
        (V3_TA_OPEN_PASS_TIME_ET, run_v3_tradingagents_hourly, "v3_tradingagents_open_pass"),
        (SIP_SCAN_TIME_ET, run_sip_universe_scan, "sip_universe_scan"),
        ("18:30", run_compression_and_evaluate, "compression_evaluate"),
        ("18:45", run_decision_outcome_audit, "decision_outcome_audit"),
    )


def _timed(job, tag: str):
    """Wrap a scheduled job so the log says when it started and how long it ran.

    `schedule` runs every due job inside one `run_pending()` on a single
    thread, so one slow job silently delays every later stage. On 2026-08-19
    the 08:00 premarket stage fired at 08:27 and nothing in the log said what
    had held the previous 27 minutes — the jobs that ran were the quiet ones.
    """

    @functools.wraps(job)
    def _wrapped():
        started = time.monotonic()
        log.info("stage %s start", tag)
        try:
            return job()
        finally:
            log.info("stage %s done in %.1fs", tag, time.monotonic() - started)

    return _wrapped


def _register_weekday_wall_clock_jobs(schedule_module) -> None:
    for day_name in WEEKDAY_NAMES:
        for at, job, tag in _weekday_wall_clock_stages():
            _weekday_job(schedule_module, day_name).at(at, ET_TIMEZONE).do(_timed(job, tag)).tag(tag)


def missed_stages_today(now: datetime) -> list[str]:
    """Stages whose ET time has already passed on the day this process starts.

    `schedule` has no catch-up: a job registered at 08:00 while it is 10:10
    simply waits for tomorrow. On 2026-07-29 the scheduler came up at 10:10 and
    the 08:00 premarket committee left no artifact, no log line and no alert —
    it did not fail, it never existed. The hourly pass caught up and the day
    still produced 22 decisions, which is exactly why nothing surfaced it.
    """
    if now.weekday() >= 5:
        return []
    return [
        f"{tag} ({at} ET)"
        for at, _job, tag in _weekday_wall_clock_stages()
        if datetime.strptime(at, "%H:%M").time() < now.time()
    ]


MISSED_STAGE_STATE = Path.home() / ".mypeice" / "scheduler_missed_stages.json"


def _already_mailed_today(now: datetime, state_path: Path) -> bool:
    """One mail per day, not one per restart.

    The plist is `KeepAlive` with a 30-second throttle: a crash loop would
    otherwise mail every 30 seconds, and the first mail has already said the
    thing that matters — the scheduler was not running when it should have been.
    """
    today = now.date().isoformat()
    try:
        seen = json.loads(state_path.read_text()).get("last_mailed_date")
    except (OSError, ValueError):
        seen = None
    if seen == today:
        return True
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps({"last_mailed_date": today}))
    return False


def _report_missed_stages(now: datetime, state_path: Path = MISSED_STAGE_STATE) -> None:
    missed = missed_stages_today(now)
    if not missed:
        return
    log.error(
        "Scheduler started %s ET — %s already passed today and will not run: %s",
        now.strftime("%H:%M"), len(missed), ", ".join(missed),
    )
    if _already_mailed_today(now, state_path):
        return
    try:
        from v3.agents.investment.email_digest import EmailDigestService

        email = EmailDigestService()
        if not email.is_configured():
            return
        email._send(
            f"MYPEICE scheduler restarted {now.strftime('%H:%M')} ET — "
            f"{len(missed)} stage(s) skipped today",
            "<p>The scheduler process was not running when these stages were "
            f"due on {now.date().isoformat()}:</p><ul>"
            + "".join(f"<li>{stage}</li>" for stage in missed)
            + "</ul><p>They will not be retried today.</p>",
        )
    except Exception as exc:
        log.error("Missed-stage alert failed to send: %s", exc, exc_info=True)


def main() -> None:
    try:
        import schedule
    except ImportError:
        log.error("Install: pip install schedule pytz --break-system-packages")
        return

    _register_weekday_wall_clock_jobs(schedule)
    _report_missed_stages(_now_et())

    schedule.every(ENTRY_TIMING_REFRESH_MINUTES).minutes.do(
        _timed(run_entry_timing_refresh, "entry_timing_refresh")
    ).tag("entry_timing_refresh")
    schedule.every(V3_TA_REFRESH_MINUTES).minutes.do(
        _timed(run_v3_tradingagents_hourly, "v3_tradingagents_hourly")
    ).tag("v3_tradingagents_hourly")
    # Hourly is enough for a 7-day clock, and the watcher mails once per state
    # change rather than once per run. Checked here rather than on a launchd
    # calendar because the failure it catches is silent: quotes fall back to
    # the previous close and nothing else says so.
    schedule.every(60).minutes.do(
        _timed(run_schwab_token_watch, "schwab_token_watch")
    ).tag("schwab_token_watch")
    run_entry_timing_refresh()
    run_schwab_token_watch()

    log.info(
        "Scheduler started. Entry timing refreshes every %s minutes. "
        "Morning briefing at %s %s, daily digest at %s %s. "
        "Compression + evaluation at 18:30 %s; decision-outcome audit at 18:45. "
        "Monthly report fires on 1st of month with the daily digest. "
        "V3 TradingAgents premarket enabled=%s at %s %s; hourly enabled=%s every %sm. "
        "SIP universe scan at %s %s.",
        ENTRY_TIMING_REFRESH_MINUTES,
        MORNING_BRIEFING_TIME,
        ET_TIMEZONE,
        DAILY_DIGEST_TIME,
        ET_TIMEZONE,
        ET_TIMEZONE,
        V3_TA_PREMARKET_ENABLED,
        V3_TA_PREMARKET_TIME_ET,
        ET_TIMEZONE,
        V3_TA_HOURLY_ENABLED,
        V3_TA_REFRESH_MINUTES,
        SIP_SCAN_TIME_ET,
        ET_TIMEZONE,
    )

    while True:
        schedule.run_pending()
        time.sleep(30)


if __name__ == "__main__":
    main()
