"""Standalone V3 TradingAgents app (port 8000, TLS).

Design: docs/superpowers/specs/2026-07-27-v3-standalone-page-design.md

Thin shell over v3.agents.investment.v3_tradingagents.adhoc — serves the
V3 page, the ad-hoc single-ticker analyze endpoints, and a read-only lane
report. Deliberately does NOT import v3.api.main (importing it boots the
full service graph). Run:

    .venv/bin/uvicorn --app-dir src v3.api.v3_app:app --port 8000 \
        --ssl-keyfile .local/certs/127.0.0.1-key.pem \
        --ssl-certfile .local/certs/127.0.0.1.pem

Port 8000 with TLS because Schwab's registered redirect_uri is
https://127.0.0.1:8000/... and only the process listening there can complete
the OAuth handshake. The old dashboard that used to hold this port is retired.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from v3.agents.investment.long_horizon.book import (
    load_book as load_long_horizon_book,
)
from v3.agents.investment.long_horizon.book import (
    read_events as read_book_events,
)
from v3.agents.investment.long_horizon.book import (
    snapshot as snapshot_long_horizon_book,
)
from v3.agents.investment.long_horizon.store import (
    read_dashboard as read_long_horizon,
)
from v3.agents.investment.long_horizon.store import (
    read_transcript as read_long_horizon_transcript,
)
from v3.agents.investment.v3_tradingagents.adhoc import (
    AdhocAnalysisService,
    build_trade_review,
    read_decision_detail,
    read_decision_log,
    read_lane_report,
    read_positions,
    read_selector_artifact_summary,
)
from v3.config_env import load_dotenv_if_present

_REPO_ROOT = Path(__file__).resolve().parents[3]
load_dotenv_if_present(_REPO_ROOT / ".env")
from v3.agents.investment.v3_tradingagents.lane_lock import (  # noqa: E402
    LOCK_FILE as LANE_LOCK_FILE,
    LaneBusy,
    lane_run_lock,
)

_LANE_RUNTIME_DIR = _REPO_ROOT / "runtime" / "shadow_live" / "phase13_v3_tradingagents"
_LONG_HORIZON_DIR = _REPO_ROOT / "runtime" / "long_horizon"
_WEB_DIR = Path(__file__).resolve().parents[1] / "web"

def _et_today() -> str:
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("America/New_York")).date().isoformat()


def _et_now_str() -> str:
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("America/New_York")).strftime("%H:%M:%S ET")


def latest_closes(tickers) -> dict[str, float]:
    """Marks come from the same cache the lane priced its fills with, so the
    page cannot show a return the run could not have produced."""
    sys.path.insert(0, str(_REPO_ROOT / "scripts"))
    from v3_decision_outcome_audit import adj_closes

    out = {}
    for ticker in tickers:
        closes = adj_closes(ticker)
        if closes:
            out[str(ticker).upper()] = closes[max(closes)]
    return out


# The daily cache's newest bar is yesterday's, so a page built on it showed
# yesterday's close labelled as the mark — and any distance computed from it was
# wrong by however far price had moved. On 2026-07-30 that read STX 1.52% from its
# entry zone when the live quote put it 10.08% away, a factor of 6.6.
#
# Quotes are shared across requests for a few seconds: the page can be reloaded
# far faster than the market moves, and one browser refresh must not become one
# Schwab call per ticker.
_QUOTE_TTL_SECONDS = 10.0
_quote_cache: dict[str, tuple[float, float]] = {}


def live_marks(tickers) -> tuple[dict[str, float], str]:
    """Live quotes where available, the cached close otherwise.

    Returns the marks and which source they came from, because a stale price that
    cannot be told apart from a live one is worse than an obviously old one.
    """
    wanted = sorted({str(t).upper() for t in tickers if t})
    if not wanted:
        return {}, "none"

    now = time.monotonic()
    live = {t: p for t, (p, at) in _quote_cache.items()
            if t in wanted and now - at < _QUOTE_TTL_SECONDS}
    missing = [t for t in wanted if t not in live]
    if missing:
        try:
            from v3.agents.investment.brokers.schwab import SchwabBrokerClient
            from v3.agents.investment.shadow_live.schwab_market_data import (
                SchwabMarketDataAdapter,
            )

            adapter = SchwabMarketDataAdapter(SchwabBrokerClient(profile="market_data"))
            for ticker, quote in (adapter.get_quotes(missing) or {}).items():
                last = getattr(quote, "last", None)
                if last and float(last) > 0:
                    live[str(ticker).upper()] = float(last)
                    _quote_cache[str(ticker).upper()] = (float(last), now)
        except Exception:
            # No credentials, no network, closed feed: fall back and say so.
            # A dashboard read must never be the thing that raises.
            pass

    closes = latest_closes(wanted)
    marks = {**closes, **live}
    if not live:
        source = "daily_close"
    elif len(live) == len(wanted):
        source = "live_quote"
    else:
        source = "mixed"
    return marks, source


app = FastAPI(title="V3 TradingAgents", docs_url=None, redoc_url=None)
adhoc_service = AdhocAnalysisService(base_dir=_LANE_RUNTIME_DIR / "adhoc")


class AnalyzeRequest(BaseModel):
    ticker: str
    # "swing" routes the ad-hoc run through the swing committee; anything
    # else (including old clients that omit the field) gets the native one.
    lane: str = "long"
    # Opt this run into the separate, cap-free ad-hoc shadow ledger. Default
    # off — most ad-hoc runs are a quick look, not a pick to track.
    track: bool = False


@app.get("/", include_in_schema=False)
def v3_page() -> FileResponse:
    return FileResponse(
        str(_WEB_DIR / "v3.html"),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


@app.post("/investment/v3-tradingagents/analyze")
def analyze(req: AnalyzeRequest) -> dict[str, Any]:
    try:
        return adhoc_service.start(req.ticker, lane=req.lane, track=req.track)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/investment/v3-tradingagents/analyze-history")
def analyze_history(limit: int = 20) -> dict[str, Any]:
    return {"rows": adhoc_service.history(limit=limit)}


@app.get("/investment/v3-tradingagents/analyze/{ticker}")
def analyze_status(ticker: str, date: str | None = None) -> dict[str, Any]:
    try:
        return adhoc_service.status(ticker, trading_date=date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/investment/v3-tradingagents/report")
def lane_report() -> dict[str, Any]:
    return read_lane_report(_LANE_RUNTIME_DIR)


@app.get("/investment/v3-tradingagents/decisions")
def decisions(date: str | None = None, limit: int = 15, offset: int = 0) -> dict[str, Any]:
    return read_decision_log(_LANE_RUNTIME_DIR, date=date, limit=limit, offset=offset)


@app.get("/investment/v3-tradingagents/decisions/{ticker}/{trading_date}")
def decision_detail(ticker: str, trading_date: str) -> dict[str, Any]:
    try:
        row = read_decision_detail(_LANE_RUNTIME_DIR, ticker, trading_date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if row is None:
        raise HTTPException(status_code=404, detail="no decision for that ticker/date")
    return row


@app.get("/investment/v3-tradingagents/trade-review")
def trade_review() -> dict[str, Any]:
    return build_trade_review(_LANE_RUNTIME_DIR)


@app.get("/investment/long-horizon/dashboard")
def long_horizon_dashboard(limit: int = 40) -> dict[str, Any]:
    """State counts, ranked decisions and recent transitions for one screen."""
    return read_long_horizon(_LONG_HORIZON_DIR, limit=max(1, min(int(limit), 200)))


@app.get("/investment/long-horizon/transcript/{ticker}/{trading_date}")
def long_horizon_transcript(ticker: str, trading_date: str) -> dict[str, Any]:
    """The committee's full multi-agent state behind one long-horizon verdict."""
    row = read_long_horizon_transcript(_LONG_HORIZON_DIR, ticker, trading_date)
    if row is None:
        raise HTTPException(status_code=404, detail="no committee transcript for that ticker/date")
    return row


@app.get("/investment/long-horizon/positions")
def long_horizon_positions() -> dict[str, Any]:
    """The long-horizon paper book, marked to the latest cached close."""
    book = load_long_horizon_book(_LONG_HORIZON_DIR)
    # Pending tickers too, not just held ones: openings now wait in an entry
    # zone, and "how far is price from the zone" is unanswerable without a mark.
    prices, price_source = live_marks(list(book.positions) + list(book.pending))
    return snapshot_long_horizon_book(
        book, prices, as_of=_et_today(), calendar=_session_calendar(book),
    ) | {
        "events": read_book_events(_LONG_HORIZON_DIR)[-40:][::-1],
        "price_source": price_source,
    }


def _session_calendar(book) -> list[str]:
    """Session dates for the waiting clock, from the same cache marks come from."""
    sys.path.insert(0, str(_REPO_ROOT / "scripts"))
    from v3_decision_outcome_audit import adj_closes

    days: set[str] = set()
    for ticker in list(book.pending) or list(book.positions):
        days.update(adj_closes(ticker))
        if days:
            break
    return sorted(days)


@app.get("/investment/v3-tradingagents/positions")
def positions() -> dict[str, Any]:
    # The ledger's `current_mark` only moves when the lane runs a pass, so between
    # passes the page showed yesterday afternoon's price as today's.
    ledger = json.loads((_LANE_RUNTIME_DIR / "shadow_positions.json").read_text())\
        if (_LANE_RUNTIME_DIR / "shadow_positions.json").exists() else {}
    # Names waiting on an entry band need a quote as much as open ones do: their
    # whole display is the distance between the mark and the band.
    decisions_path = _LANE_RUNTIME_DIR / "v3_daily_decisions.json"
    awaiting = []
    if decisions_path.exists():
        payload = json.loads(decisions_path.read_text())
        if str(payload.get("trading_date") or "") == _et_today():
            awaiting = [t for t, row in (payload.get("decisions") or {}).items()
                        if row.get("decision") == "BUY"]
    marks, source = live_marks([*(ledger.get("open_positions") or {}), *awaiting])
    return read_positions(_LANE_RUNTIME_DIR, marks=marks, price_source=source)


# ── lane runs ─────────────────────────────────────────────────────────────────
# The lane's own entry/exit pass and premarket committee, moved off the V1 app so
# this lane no longer depends on a process that exists to serve a dashboard it
# does not use. Both hold one lock: they write the same ledger, and a premarket
# committee overlapping a pass would have two writers on it.
#
# TWO locks, because they exclude different things. This one is in-process and
# carries the holder's kind and age, which is what `_lane_busy_result` reports.
# It cannot see another interpreter — and the premarket script is also a
# command-line entry point, which is what `--force` is for. On 2026-08-13 a
# manual run and the hourly pass ran at once over the same ten tickers,
# disagreed about SE, and the book took a fill the decision of record says was
# blocked. `lane_run_lock` below is the file lock that closes that.
_lane_run_lock = threading.Lock()
_lane_run_holder: dict[str, Any] = {"at": None, "kind": None}
# Three times the slowest healthy pass. Past this a run is wedged rather than
# slow, and saying so is the difference between a visible fault and a lane that
# has quietly stopped trading.
LANE_STUCK_AFTER_SECONDS = float(os.getenv("MYPEICE_V3_LANE_STUCK_AFTER_SECONDS", "2700"))


def _lane_busy_result(*, external_holder_seconds: float | None = None) -> dict[str, Any]:
    started = _lane_run_holder.get("at")
    age = (datetime.now(timezone.utc) - started).total_seconds() if started else None
    if external_holder_seconds is not None:
        # A holder outside this process: the in-process bookkeeping knows
        # nothing about it, so report the file lock's own stamp instead.
        age = external_holder_seconds
    out: dict[str, Any] = {
        "status": "overlap_blocked",
        "message": "A V3 TradingAgents lane snapshot is already running.",
        "running_kind": _lane_run_holder.get("kind"),
        "running_since": started.isoformat() if started else None,
        "running_seconds": round(age, 1) if age is not None else None,
    }
    if age is not None and age > LANE_STUCK_AFTER_SECONDS:
        out["stuck_suspected"] = True
        out["message"] = (
            f"A V3 TradingAgents run has been holding the lane lock for "
            f"{age / 60:.0f} minutes, past the {LANE_STUCK_AFTER_SECONDS / 60:.0f} minute "
            f"mark where a run is wedged rather than slow. The lane is not running "
            f"passes until it is cleared."
        )
    return out


def _market_data_client() -> Any:
    """Read-only quotes. `ensure_market_data_only` rejects an order-capable client."""
    from v3.agents.investment.brokers.schwab import SchwabBrokerClient
    from v3.agents.investment.shadow_live.schwab_market_data import (
        SchwabMarketDataAdapter,
    )

    return SchwabMarketDataAdapter(SchwabBrokerClient(profile="market_data"))


@app.post("/investment/v3-tradingagents/run")
def lane_run() -> dict[str, Any]:
    """One V3 lane snapshot: quotes, decisions of record, gate, fills, report."""
    from v3.agents.investment.v3_tradingagents.lane import V3TradingAgentsConfig
    from scripts.phase13_v3_tradingagents_shadow_live import run_phase13_v3_snapshot

    lane_cfg = V3TradingAgentsConfig.from_env()
    if not lane_cfg.enabled:
        return {"status": "disabled", "reason": "MYPEICE_V3_TA_ENABLED is off",
                "observation_only": True}
    if not _lane_run_lock.acquire(blocking=False):
        return _lane_busy_result()
    _lane_run_holder.update({"at": datetime.now(timezone.utc), "kind": "lane_pass"})
    try:
        with lane_run_lock(_LANE_RUNTIME_DIR / LANE_LOCK_FILE):
            return run_phase13_v3_snapshot(
                market_data_client=_market_data_client(),
                output_dir=_LANE_RUNTIME_DIR,
                v1_phase13_dir=_REPO_ROOT / "runtime" / "shadow_live" / "phase13",
                lane_config=lane_cfg,
            )
    except LaneBusy as exc:
        return _lane_busy_result(external_holder_seconds=exc.held_seconds)
    finally:
        _lane_run_holder.update({"at": None, "kind": None})
        _lane_run_lock.release()


@app.post("/investment/v3-tradingagents/premarket/run")
def premarket_run(force: bool = False) -> dict[str, Any]:
    """One premarket committee pass, through the same lock as the lane pass."""
    from v3.agents.investment.v3_tradingagents.lane import V3TradingAgentsConfig
    from scripts.phase13_v3_tradingagents_premarket_committee import (
        run_v3_tradingagents_premarket_committee,
    )

    # 2026-08-19: the scheduler said it was starting the committee at 08:27 and
    # the committee's own run_ts was 09:39 — 72 minutes unaccounted for, with
    # nothing on either side of the wire to say which side held them. These two
    # stamps bracket everything between the request landing here and the
    # committee starting: request arrival, config, both locks, the import.
    _arrived = time.monotonic()
    print(f"[premarket] request arrived {_et_now_str()} force={force}", flush=True)
    lane_cfg = V3TradingAgentsConfig.from_env()
    if not _lane_run_lock.acquire(blocking=False):
        return _lane_busy_result()
    _lane_run_holder.update({"at": datetime.now(timezone.utc), "kind": "premarket_committee"})
    try:
        # No market-data client: the premarket committee reads completed daily
        # bars, not quotes, which is why it can run before the open at all.
        with lane_run_lock(_LANE_RUNTIME_DIR / LANE_LOCK_FILE):
            print(
                f"[premarket] committee starting {_et_now_str()} "
                f"({time.monotonic() - _arrived:.1f}s after arrival)",
                flush=True,
            )
            return run_v3_tradingagents_premarket_committee(
                output_dir=_LANE_RUNTIME_DIR,
                v1_phase13_dir=_REPO_ROOT / "runtime" / "shadow_live" / "phase13",
                lane_config=lane_cfg,
                force=force,
            )
    except LaneBusy as exc:
        return _lane_busy_result(external_holder_seconds=exc.held_seconds)
    finally:
        _lane_run_holder.update({"at": None, "kind": None})
        _lane_run_lock.release()


@app.get("/investment/v3-tradingagents/marks")
def marks(tickers: str = "") -> dict[str, Any]:
    """Live marks for named tickers, so a page can say whether a committed entry
    zone is met right now instead of showing a verdict with no price beside it."""
    wanted = [t.strip().upper() for t in tickers.split(",") if t.strip()][:40]
    prices, source = live_marks(wanted)
    return {"marks": prices, "price_source": source}


def _market_data_oauth_client():
    from v3.agents.investment.brokers.schwab import SchwabBrokerClient

    return SchwabBrokerClient(profile="market_data")


@app.get("/investment/market-data/schwab/auth/start")
def schwab_market_data_auth_start() -> dict[str, Any]:
    """The link a human clicks when the 7-day refresh token runs out.

    Schwab will not renew a refresh token without an interactive login, so this
    is the one step no schedule can take. It lives here because the registered
    redirect_uri points at this port.
    """
    client = _market_data_oauth_client()
    if not client.is_configured():
        raise HTTPException(status_code=400, detail="Schwab market data app is not configured.")
    return {
        "auth_url": client.authorization_url(state="mypeice-market-data"),
        "callback_url": client.callback_url,
        "token_file": str(client.token_path),
    }


@app.get("/investment/market-data/schwab/auth/callback")
def schwab_market_data_auth_callback(code: str | None = None, state: str | None = None) -> dict[str, Any]:
    """Exchange the code Schwab hands back, so no human ever handles it."""
    if not code:
        raise HTTPException(status_code=400, detail="Missing OAuth code.")
    try:
        _market_data_oauth_client().exchange_code(code)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Token exchange failed: {exc}") from exc
    return {"connected": True, "profile": "market_data",
            "next": "Live quotes resume; the zone watcher can see a price enter a committed band."}


@app.get("/investment/v3-tradingagents/selector")
def selector_artifact(date: str | None = None) -> dict[str, Any]:
    return read_selector_artifact_summary(_LANE_RUNTIME_DIR, date=date)


@app.get("/investment/v3-tradingagents/zone-watch")
def zone_watch() -> dict[str, Any]:
    """What the 1-min intraday zone watcher is monitoring right now.

    Zones come from the same decisions file the watcher reads, so the page
    and the alerts can never disagree about what is being watched.
    """
    sys.path.insert(0, str(_REPO_ROOT / "scripts"))
    from swing_zone_watch import _read_json as zw_read
    from swing_zone_watch import _zones_from_decisions

    today = _et_today()
    zones = _zones_from_decisions(zw_read(_LANE_RUNTIME_DIR / "v3_daily_decisions.json"), today)
    state = zw_read(_REPO_ROOT / "runtime" / "swing" / "zone_watch_state.json")
    alerted = state.get("alerted") or {} if state.get("date") == today else {}
    events = []
    events_path = _REPO_ROOT / "runtime" / "swing" / "zone_watch_events.jsonl"
    try:
        for line in events_path.read_text(encoding="utf-8").splitlines()[-20:]:
            row = json.loads(line)
            if str(row.get("at", "")).startswith(today):
                events.append(row)
    except (FileNotFoundError, OSError, ValueError):
        pass
    log_path = _REPO_ROOT / "runtime" / "logs" / "swing_zone_watch.log"
    last_poll = (
        datetime.fromtimestamp(log_path.stat().st_mtime, tz=timezone.utc).isoformat()
        if log_path.exists()
        else None
    )
    fills = zw_read(_REPO_ROOT / "runtime" / "swing" / "zone_paper_fills.json")
    return {"date": today, "zones": zones, "alerted": alerted,
            "fills": {"open": fills.get("open") or {}, "closed": (fills.get("closed") or [])[-20:]},
            "events": events, "last_poll_at": last_poll, "interval_seconds": 60}


@app.get("/investment/v3-tradingagents/adhoc-shadow-ledger")
def adhoc_shadow_ledger() -> dict[str, Any]:
    """The separate, cap-free book for ad-hoc picks run with `track=True`.

    No caps, no lane, no queue — just what a tracked committee read would
    have filled/exited at, checked once a day (see
    `scripts/adhoc_shadow_ledger_daily_check.py`).
    """
    from v3.agents.investment.v3_tradingagents.adhoc_shadow_ledger import read_ledger

    ledger = read_ledger()
    ledger["closed"] = ledger.get("closed") or []
    check_log = _REPO_ROOT / "runtime" / "logs" / "adhoc_shadow_ledger_check.log"
    last_check_at = (
        datetime.fromtimestamp(check_log.stat().st_mtime, tz=timezone.utc).isoformat()
        if check_log.exists()
        else None
    )
    return {**ledger, "last_check_at": last_check_at}


# ── Sync: kick both lane runners once, report per-lane last compute time ──
# ponytail: liveness via pgrep so externally started runs (scheduler, manual
# nohup) show as running too; a pidfile would miss those.
_SYNC_LANES: dict[str, dict[str, Path]] = {
    "swing": {
        "script": _REPO_ROOT / "scripts" / "phase13_v3_tradingagents_shadow_live.py",
        "artifact": _LANE_RUNTIME_DIR / "v3_daily_decisions.json",
    },
    "long": {
        "script": _REPO_ROOT / "scripts" / "long_horizon_lane_run.py",
        "artifact": _LONG_HORIZON_DIR / "company_state.json",
    },
}


def _lane_running(lane: str) -> bool:
    probe = subprocess.run(
        ["pgrep", "-f", _SYNC_LANES[lane]["script"].name], capture_output=True
    )
    return probe.returncode == 0


def _lane_status(lane: str) -> dict[str, Any]:
    artifact = _SYNC_LANES[lane]["artifact"]
    last = (
        datetime.fromtimestamp(artifact.stat().st_mtime, tz=timezone.utc).isoformat()
        if artifact.exists()
        else None
    )
    return {"running": _lane_running(lane), "last_run_at": last}


@app.get("/investment/v3-tradingagents/sync")
def sync_status() -> dict[str, Any]:
    return {lane: _lane_status(lane) for lane in _SYNC_LANES}


@app.post("/investment/v3-tradingagents/sync")
def sync_start() -> dict[str, Any]:
    started = []
    for lane, paths in _SYNC_LANES.items():
        if _lane_running(lane):
            continue
        log_dir = _REPO_ROOT / "runtime" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        with (log_dir / f"v3_sync_{lane}.log").open("ab") as log:
            subprocess.Popen(
                [sys.executable, str(paths["script"])],
                cwd=str(_REPO_ROOT),
                env={**os.environ, "PYTHONPATH": f".:src:{os.environ.get('PYTHONPATH', '')}"},
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        started.append(lane)
    return {"started": started, **{lane: _lane_status(lane) for lane in _SYNC_LANES}}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app, host="127.0.0.1", port=8000,
        ssl_keyfile=str(_REPO_ROOT / ".local" / "certs" / "127.0.0.1-key.pem"),
        ssl_certfile=str(_REPO_ROOT / ".local" / "certs" / "127.0.0.1.pem"),
    )
