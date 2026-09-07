"""Ad-hoc single-ticker V3 TradingAgents analysis service.

Design: docs/superpowers/specs/2026-07-27-v3-standalone-page-design.md

Powers the standalone V3 page (port 8000): the user submits a ticker, a
background thread runs the same TradingAgentsGraph used by the daily lane,
and the result (decision + full committee final_state) is written to an
isolated per-day/per-ticker JSON file. Evidence discipline: ad-hoc runs are
research reads only — never written to v3_decision_log.jsonl, never mapped
to entry candidates, never part of the daily lane cache.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from v3.agents.investment.v3_tradingagents.adapter import (
    _require_provider_key,
    tradingagents_decision_source,
)
from v3.agents.investment.v3_tradingagents.lane import V3TradingAgentsConfig


def adhoc_config_from_env() -> V3TradingAgentsConfig:
    """Ad-hoc committee choice belongs to the caller, not the environment.

    MYPEICE_V3_COMMITTEE is a single global switch for the daily event lane;
    left unguarded it re-pointed ad-hoc too, so a typed-in ticker was judged
    by the swing graph without anyone asking for that. Pin native here; the
    swing committee is opted into per request via `lane="swing"` in start(),
    which mirrors the dashboard's lane toggle.
    """
    config = V3TradingAgentsConfig.from_env()
    if config.committee != "native":
        config = replace(config, committee="native")
    return config


ADHOC_SCHEMA = "v3_adhoc_analysis_v1"
ADHOC_NOTE = (
    "Ad-hoc isolated analysis. Not part of the daily lane, no execution gates, "
    "no paper trades, never written to v3_decision_log.jsonl."
)
_TICKER_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")
_ET = ZoneInfo("America/New_York")


def normalize_ticker(raw: str) -> str | None:
    """Return the canonical ticker or None. Trust boundary: the ticker is
    interpolated into a file path, so anything outside the regex is rejected."""
    symbol = str(raw or "").strip().upper()
    return symbol if _TICKER_RE.fullmatch(symbol) else None


def et_trading_date() -> str:
    return datetime.now(_ET).date().isoformat()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


class AdhocAnalysisService:
    """One ad-hoc analysis at a time; results cached per (ET date, ticker, config)."""

    def __init__(
        self,
        base_dir: Path,
        *,
        decision_source: Callable[..., Any] = tradingagents_decision_source,
        config_factory: Callable[[], V3TradingAgentsConfig] = adhoc_config_from_env,
    ) -> None:
        self._base_dir = Path(base_dir)
        self._decision_source = decision_source
        self._config_factory = config_factory
        self._lock = threading.Lock()
        self._running: dict[str, dict[str, Any]] = {}  # ticker -> {started_at, monotonic}

    def _result_path(self, trading_date: str, ticker: str) -> Path:
        return self._base_dir / trading_date / f"{ticker}.json"

    def start(self, raw_ticker: str, lane: str = "long", *, track: bool = False) -> dict[str, Any]:
        """Kick off (or short-circuit) an ad-hoc analysis. Raises ValueError on
        bad input and RuntimeError when the provider API key is missing.

        `lane` picks the committee: "swing" re-judges the ticker through the
        vendored swing graph (packet-fed, gate-checked, 3-5 day entries);
        anything else runs the native months-horizon committee. The config
        fingerprint differs per committee, so same-day results of one lane
        never satisfy the other's cache check.

        `track` opts this one run into `adhoc_shadow_ledger` — a second,
        cap-free paper book, separate from the daily lane's, that a standalone
        daily script fills/exits against live quotes. Default off: a random
        curiosity lookup should not start competing for that book's attention;
        only names the user deliberately picked go in.
        """
        ticker = normalize_ticker(raw_ticker)
        if ticker is None:
            raise ValueError("ticker must match ^[A-Z][A-Z0-9.-]{0,9}$")
        config = self._config_factory()
        if lane == "swing":
            # Ad-hoc means "tell me now" — the daily premarket lane never
            # sets live_intraday, so its packets stay exactly as
            # reproducible as before. Same-day caching is also skipped
            # below for this lane: a stale cache hit would defeat the
            # point of asking again mid-session.
            config = replace(config, committee="swing", live_intraday=True)
        trading_date = et_trading_date()
        cached = self._read_result(trading_date, ticker)
        if (
            lane != "swing"
            and cached
            and cached.get("status") == "ready"
            and cached.get("config_fingerprint") == config.config_fingerprint()
        ):
            return {**cached, "cached": True}
        _require_provider_key((config.llm_provider or "openai").strip().lower())
        with self._lock:
            if self._running:
                running_ticker = next(iter(self._running))
                return {
                    "status": "running",
                    "ticker": running_ticker,
                    "started_at": self._running[running_ticker]["started_at"],
                }
            self._running[ticker] = {
                "started_at": _utc_now_iso(),
                "monotonic": time.monotonic(),
            }
        thread = threading.Thread(
            target=self._run_and_write,
            args=(ticker, trading_date, config),
            kwargs={"track": track},
            daemon=True,
            name=f"v3-adhoc-{ticker}",
        )
        thread.start()
        return {"status": "started", "ticker": ticker, "trading_date": trading_date}

    def _run_and_write(
        self, ticker: str, trading_date: str, config: V3TradingAgentsConfig, *, track: bool = False
    ) -> None:
        payload: dict[str, Any] = {
            "schema_version": ADHOC_SCHEMA,
            "ticker": ticker,
            "trading_date": trading_date,
            "config_fingerprint": config.config_fingerprint(),
            "committee": config.committee,
            "note": ADHOC_NOTE,
        }
        start = time.monotonic()
        try:
            decision = self._decision_source(ticker, trading_date, config)
            payload.update(
                {
                    "status": "ready",
                    "decision": decision.decision,
                    "raw_decision_text": decision.raw_decision_text,
                    "final_state": decision.final_state,
                    "llm_provider": decision.llm_provider,
                    "deep_model": decision.deep_model,
                    "quick_model": decision.quick_model,
                    "elapsed_seconds": decision.elapsed_seconds,
                    "error": None,
                }
            )
            if track and config.committee == "swing":
                from v3.agents.investment.v3_tradingagents.adhoc_shadow_ledger import (
                    record_adhoc_decision,
                )
                from v3.agents.investment.v3_tradingagents.lane import append_decision_log

                # Every tracked decision, not just the ones with a zone: the
                # outcome audit's BUY-vs-HOLD spread needs the HOLD
                # counterfactual too, same as the real lane's own log.
                append_decision_log(
                    self._base_dir.parent / "v3_adhoc_shadow_decision_log.jsonl",
                    [decision],
                    committee="swing",
                )

                swing_decision = (decision.final_state or {}).get("swing_decision") or {}
                today_session = ((decision.final_state or {}).get("packet") or {}).get(
                    "today_session"
                )
                record_adhoc_decision(
                    ticker, swing_decision, decision.decision, now_iso=_utc_now_iso(),
                    today_session=today_session,
                )
        except Exception as exc:  # noqa: BLE001 — fail-closed into an error artifact
            payload.update(
                {
                    "status": "error",
                    "decision": "no_decision",
                    "error": str(exc),
                    "elapsed_seconds": round(time.monotonic() - start, 3),
                }
            )
        finally:
            payload["generated_at"] = _utc_now_iso()
            try:
                _write_atomic(self._result_path(trading_date, ticker), payload)
            finally:
                with self._lock:
                    self._running.pop(ticker, None)

    def status(self, raw_ticker: str, trading_date: str | None = None) -> dict[str, Any]:
        ticker = normalize_ticker(raw_ticker)
        if ticker is None:
            raise ValueError("ticker must match ^[A-Z][A-Z0-9.-]{0,9}$")
        date = trading_date or et_trading_date()
        with self._lock:
            entry = self._running.get(ticker)
            if entry:
                return {
                    "status": "running",
                    "ticker": ticker,
                    "started_at": entry["started_at"],
                    "elapsed_seconds": round(time.monotonic() - entry["monotonic"], 1),
                }
        result = self._read_result(date, ticker)
        if result:
            return result
        return {"status": "idle", "ticker": ticker, "trading_date": date}

    def history(self, limit: int = 20) -> list[dict[str, Any]]:
        bounded = max(1, min(int(limit or 20), 100))
        rows: list[dict[str, Any]] = []
        if not self._base_dir.exists():
            return rows
        for path in sorted(self._base_dir.glob("*/*.json"), reverse=True):
            payload = self._read_json(path)
            if not payload:
                continue
            rows.append(
                {
                    "ticker": payload.get("ticker"),
                    "trading_date": payload.get("trading_date"),
                    "status": payload.get("status"),
                    "decision": payload.get("decision"),
                    "committee": payload.get("committee"),
                    "elapsed_seconds": payload.get("elapsed_seconds"),
                    "generated_at": payload.get("generated_at"),
                }
            )
            if len(rows) >= bounded:
                break
        return rows

    def _read_result(self, trading_date: str, ticker: str) -> dict[str, Any] | None:
        return self._read_json(self._result_path(trading_date, ticker))

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any] | None:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            return None
        return payload if isinstance(payload, dict) else None


# --- Lane status readers (read-only, for the standalone 8000 app) -----------
# ponytail: ~20 lines mirror main.py's private _read_json_object/_read_recent_jsonl
# helpers; importing main.py would boot its heavy service graph. Consolidate if a
# third consumer appears.


def read_lane_report(runtime_dir: Path, *, limit: int = 12) -> dict[str, Any]:
    payload = AdhocAnalysisService._read_json(runtime_dir / "shadow_daily_report.json")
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
        "recent_v3_decisions": _read_recent_jsonl(
            runtime_dir / "v3_decision_log.jsonl", limit=limit
        ),
        "recent_paper_trades": _read_recent_jsonl(
            runtime_dir / "shadow_paper_trades.jsonl", limit=limit
        ),
    }


def read_positions(
    runtime_dir: Path,
    *,
    marks: dict[str, float] | None = None,
    price_source: str = "ledger_mark",
) -> dict[str, Any]:
    """Open paper positions with their event lineage and portfolio context.

    Read-only assembly of shadow_positions.json plus the day report; adds no
    state of its own. Gross exposure is computed against the fixed paper
    notional, matching what the execution gate enforces (spec §4.2) — the
    denominator never grows with profit.

    `marks` overrides the ledger's `current_mark`, which is only refreshed when
    the lane runs a pass: on 2026-07-30 the page showed CLS at 332.395 from the
    previous afternoon while the live quote was 343.80, so every unrealized
    figure on the screen was a day old. `price_source` travels with the numbers
    so a stale mark can never be mistaken for a live one.
    """
    ledger = AdhocAnalysisService._read_json(runtime_dir / "shadow_positions.json")
    if not ledger:
        return {
            "available": False,
            "status": "missing",
            "message": "V3 TradingAgents lane has no position ledger yet.",
            "positions": [],
            "summary": {},
        }
    report = AdhocAnalysisService._read_json(runtime_dir / "shadow_daily_report.json") or {}
    gate = report.get("capital_gate_config") or {}
    # the committee-feedback state file is already a ticker -> latest thesis map
    theses = AdhocAnalysisService._read_json(runtime_dir / "v3_thesis_state.json") or {}
    raw = ledger.get("open_positions")
    raw = raw if isinstance(raw, dict) else {}

    rows = [
        _position_row(ticker, row, theses.get(str(ticker).upper()) or {},
                      mark_override=(marks or {}).get(str(ticker).upper()))
        for ticker, row in raw.items()
        if isinstance(row, dict)
    ]
    rows.sort(key=lambda row: (-(row["market_value"] or 0.0), row["ticker"]))

    notional = next(
        (r["paper_account_notional"] for r in rows if r["paper_account_notional"]), 0.0
    )
    gross = sum(row["market_value"] or 0.0 for row in rows)
    return {
        "available": True,
        "status": "ready",
        "price_source": price_source,
        "positions": rows,
        "waiting": read_pending_entries(
            runtime_dir, marks=marks, held={r["ticker"] for r in rows}
        ),
        "summary": {
            "open_positions": len(rows),
            "slots_used": len(rows),
            "max_concurrent_positions": gate.get("max_concurrent_positions"),
            "max_new_buys_per_day": gate.get("max_new_buys_per_day"),
            "max_gross_exposure_pct": gate.get("max_gross_exposure_pct"),
            "paper_account_notional": notional or None,
            "gross_exposure": round(gross, 2),
            "gross_exposure_pct": round(gross / notional, 4) if notional else None,
            "cash_pct": round(1 - gross / notional, 4) if notional else None,
            # NOT the composite `risk_off`: that is V1's and goes true on the
            # short-term signal, which v3 does not act on. The hard entry pause
            # keys on long_term_risk_off (QQQ < 200dma) and the short-term
            # sizing adjuster is V1-only, so anything else here would show
            # PAUSED while the lane is buying.
            "entries_paused": bool(
                (report.get("risk_off_regime") or {}).get("long_term_risk_off")
            ),
            "daily_cap_deferred_count": len(report.get("daily_cap_deferred") or []),
            "activation_rung": report.get("activation_rung"),
        },
    }


_ENTRY_ACTIONS = ("ENTER_ON_PULLBACK", "ENTER_NOW", "ENTER_ON_BREAKOUT")
# The 60-second watcher covers these as of 2026-07-31; before that they waited
# on the lane's hourly pass, so a dip that touched the band and recovered
# inside the hour was never seen. Naming the real interval beats a page that
# says "monitoring" and means "hourly".
_WATCH_POLL_MINUTES = 1


def read_pending_entries(
    runtime_dir: Path,
    *,
    marks: dict[str, float] | None = None,
    held: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Committee BUYs whose price has not reached the sanctioned band yet.

    Derived from today's decisions rather than stored: the lane holds these as
    candidates and re-prices them every pass, so a second copy of the list
    could only go stale. Without this the page showed nothing between a BUY and
    its fill — three sanctioned entries on 2026-07-31 were live in the lane and
    invisible on screen.
    """
    payload = AdhocAnalysisService._read_json(runtime_dir / "v3_daily_decisions.json") or {}
    today = datetime.now(_ET).date().isoformat()
    if str(payload.get("trading_date") or "") != today:
        return []
    held = {str(t).upper() for t in (held or set())}
    out: list[dict[str, Any]] = []
    for ticker, row in (payload.get("decisions") or {}).items():
        ticker = str(ticker).upper()
        if row.get("decision") != "BUY" or ticker in held:
            continue
        dec = (row.get("final_state") or {}).get("swing_decision") or {}
        action = str(dec.get("action") or "")
        if action not in _ENTRY_ACTIONS:
            continue
        low, high = _num(dec.get("entry_low")), _num(dec.get("entry_high"))
        mark = _num((marks or {}).get(ticker))
        in_zone = (
            low is not None and high is not None and mark is not None and low <= mark <= high
        )
        # Signed, so the page can say "below the band" without recomputing it:
        # a breakout waits for a rise, a pullback for a fall.
        to_zone_pct = None
        if mark and not in_zone and high is not None and low is not None:
            edge = high if mark > high else low
            to_zone_pct = round((edge - mark) / mark, 4)
        out.append({
            "ticker": ticker,
            "action": action,
            "entry_low": low,
            "entry_high": high,
            "stop_price": _num(dec.get("stop_price")),
            "target_price": _num(dec.get("target_price")),
            "position_size": dec.get("position_size"),
            "max_holding_days": dec.get("max_holding_days"),
            "mark": mark,
            "in_zone": in_zone,
            "to_zone_pct": to_zone_pct,
            "decided_date": today,
            "watched_by": "zone_watch",
            "poll_interval_minutes": _WATCH_POLL_MINUTES,
        })
    out.sort(key=lambda r: (not r["in_zone"], abs(r["to_zone_pct"] or 0), r["ticker"]))
    return out


def _position_row(
    ticker: str,
    row: dict[str, Any],
    thesis_state: dict[str, Any],
    *,
    mark_override: float | None = None,
) -> dict[str, Any]:
    quantity = _num(row.get("quantity")) or 0.0
    entry = _num(row.get("entry_price"))
    mark = _num(mark_override) if mark_override else _num(row.get("current_mark"))
    stop = _num(row.get("stop_price"))
    notional = _num(row.get("paper_account_notional")) or 0.0
    market_value = round(quantity * mark, 2) if mark is not None else None
    cost = quantity * entry if entry is not None else None
    pnl = round(market_value - cost, 2) if market_value is not None and cost is not None else None
    return {
        "ticker": str(ticker).upper(),
        "quantity": quantity,
        "entry_date": row.get("entry_date"),
        "entry_price": entry,
        "current_mark": mark,
        "market_value": market_value,
        "cost_basis": round(cost, 2) if cost is not None else None,
        "unrealized_pnl": pnl,
        "unrealized_return_pct": (
            round(mark / entry - 1, 4) if mark is not None and entry else None
        ),
        "position_pct": (
            round(market_value / notional, 4) if market_value is not None and notional else None
        ),
        "paper_account_notional": notional,
        "stop_price": stop,
        "distance_to_stop_pct": (
            round((mark - stop) / mark, 4) if mark and stop is not None else None
        ),
        # spec §3.2 — recorded so the Gate B window can answer "open or later";
        # never a menu to pick an entry parameter from before then.
        "entry_fills": {
            "t0": _num(row.get("entry_fill_t0")),
            "t1": _num(row.get("entry_fill_t1")),
            "t2": _num(row.get("entry_fill_t2")),
        },
        "entry_fills_observation_only": True,
        # A real fill the user reports, recorded beside the simulated basis and
        # never on top of it: entry_price is what the mechanical policy would
        # have paid, and Gate B reads it.
        "user_fill_price": _num(row.get("user_fill_price")),
        "user_unrealized_return_pct": (
            round(mark / _num(row.get("user_fill_price")) - 1, 4)
            if mark is not None and _num(row.get("user_fill_price"))
            else None
        ),
        "event_id": row.get("event_id"),
        "event_cluster_id": row.get("event_cluster_id"),
        "primary_trigger_family": row.get("primary_trigger_family"),
        "family_intensity_percentile": _num(row.get("family_intensity_percentile")),
        "exit_policy": row.get("exit_policy"),
        "rank": row.get("rank"),
        # exit leg B context. `falsifier` has no source in the vendored
        # TradingAgents schema, so the page shows thesis continuity only.
        "thesis": thesis_state.get("thesis") or "",
        "thesis_date": thesis_state.get("trading_date") or "",
        "last_decision": thesis_state.get("decision") or "",
        "time_horizon": thesis_state.get("time_horizon") or "",
    }


def _read_recent_jsonl(path: Path, *, limit: int) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (FileNotFoundError, OSError):
        return []
    rows: list[dict[str, Any]] = []
    for line in lines[-limit:]:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _read_all_jsonl(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (FileNotFoundError, OSError):
        return []
    rows: list[dict[str, Any]] = []
    for line in lines:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def read_decision_log(
    runtime_dir: Path, *, date: str | None = None, limit: int = 15, offset: int = 0
) -> dict[str, Any]:
    """Paginated decision-log rows, newest first, final_state stripped (large).

    The entry plan is lifted out before stripping. A verdict without its price
    condition reads as an instruction: a card showing BUY looked like "buy now"
    while the plan said ENTER_ON_PULLBACK and the price sat outside its band.
    Three fields, not the whole state, which is what made it too big to send.
    """
    rows = _read_all_jsonl(runtime_dir / "v3_decision_log.jsonl")
    if date:
        rows = [r for r in rows if str(r.get("trading_date") or "") == date]
    rows.reverse()
    bounded_limit = max(1, min(int(limit or 15), 100))
    bounded_offset = max(0, int(offset or 0))
    page = rows[bounded_offset : bounded_offset + bounded_limit]
    slim = [
        {k: v for k, v in row.items() if k != "final_state"}
        | {"has_detail": bool(row.get("final_state"))}
        | _entry_plan(row)
        for row in page
    ]
    return {
        "total": len(rows),
        "offset": bounded_offset,
        "limit": bounded_limit,
        "rows": slim,
        "has_more": bounded_offset + len(page) < len(rows),
    }


def _entry_plan(row: dict[str, Any]) -> dict[str, Any]:
    """The committee's own entry action and band, for display beside the verdict."""
    swing = ((row.get("final_state") or {}).get("swing_decision")) or {}
    return {
        "entry_action": swing.get("action"),
        "entry_low": swing.get("entry_low"),
        "entry_high": swing.get("entry_high"),
    }


def read_decision_detail(
    runtime_dir: Path, ticker: str, trading_date: str
) -> dict[str, Any] | None:
    """Full decision row (with final_state) for one ticker on one date."""
    symbol = normalize_ticker(ticker)
    if symbol is None:
        raise ValueError("ticker must match ^[A-Z][A-Z0-9.-]{0,9}$")
    for row in reversed(_read_all_jsonl(runtime_dir / "v3_decision_log.jsonl")):
        if row.get("ticker") == symbol and str(row.get("trading_date")) == trading_date:
            return row
    return None


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _hold_days(entry_date: Any, exit_date: Any) -> int | None:
    try:
        start = datetime.strptime(str(entry_date), "%Y-%m-%d").date()
        end = datetime.strptime(str(exit_date), "%Y-%m-%d").date()
    except ValueError:
        return None
    return (end - start).days


_ENTRY_CONTEXT_KEYS = (
    "rank",
    "score",
    "short_horizon_score",
    "stop_price",
    "entry_price",
    "spread_bps",
    "slippage_bps",
    "setup_family",
    "setup_maturity_label",
    "universe_tier",
    "opportunity_tier",
    "target_notional",
    "v3_ta_decision",
    "v3_ta_decision_date",
)


def account_epoch(runtime_dir: Path) -> str | None:
    """When the current paper account began, or None if it never restarted.

    A reset archives the old ledger as `shadow_positions_pre_*_reset_YYYYMMDD.json`
    and starts a fresh notional. Trades before it belong to a different $10,000,
    so mixing them into realized P&L reports one account's performance under
    another's balance: the swing page showed -$712.70 spanning 2026-07-02 to
    2026-07-30 while the account it labelled had existed since 2026-07-28.

    Derived from the archive rather than configured, so a second reset moves the
    boundary without anyone remembering to.
    """
    stamps = []
    for path in Path(runtime_dir).glob("shadow_positions_pre_*_reset_*.json"):
        digits = path.stem.rsplit("_", 1)[-1]
        if len(digits) == 8 and digits.isdigit():
            stamps.append(f"{digits[:4]}-{digits[4:6]}-{digits[6:]}")
    return max(stamps) if stamps else None


def build_trade_review(runtime_dir: Path) -> dict[str, Any]:
    """Pair paper BUY/SELL rows into round trips with retrospective stats.

    Scoped to the current account. The trade log is append-only across resets, so
    without this the page reports two accounts as one: 14 of 17 rows predate the
    2026-07-28 reset, and the win rate and cumulative curve spanned both.
    """
    epoch = account_epoch(runtime_dir)
    rows = _read_all_jsonl(runtime_dir / "shadow_paper_trades.jsonl")
    if epoch:
        rows = [r for r in rows if str(r.get("timestamp") or "")[:10] >= epoch]
    buys = {r.get("paper_trade_id"): r for r in rows if r.get("side") == "BUY"}
    matched_entry_ids: set[str] = set()
    round_trips: list[dict[str, Any]] = []
    for sell in rows:
        if sell.get("side") != "SELL":
            continue
        entry = buys.get(sell.get("matched_entry_trade_id")) or {}
        if entry:
            matched_entry_ids.add(entry.get("paper_trade_id"))
        entry_fill = _num(entry.get("simulated_fill_price"))
        exit_fill = _num(sell.get("simulated_fill_price"))
        qty = _num(sell.get("quantity")) or _num(entry.get("quantity"))
        round_trips.append(
            {
                "ticker": sell.get("ticker"),
                "entry_date": entry.get("entry_date"),
                "exit_date": sell.get("exit_date"),
                "hold_days": _hold_days(entry.get("entry_date"), sell.get("exit_date")),
                "quantity": qty,
                "entry_fill": entry_fill,
                "exit_fill": exit_fill,
                "notional": round(qty * entry_fill, 2) if qty and entry_fill else None,
                "realized_pnl": _num(sell.get("realized_pnl")),
                "realized_return": _num(sell.get("realized_return")),
                "exit_trigger": sell.get("exit_trigger"),
                "exit_reason": sell.get("exit_reason"),
                "peak_return_during_hold": _num(sell.get("peak_return_during_hold")),
                "exit_capture_ratio": _num(sell.get("exit_capture_ratio")),
                "max_price_during_hold": _num(sell.get("max_price_during_hold")),
                "entry_context": {
                    k: entry.get(k) for k in _ENTRY_CONTEXT_KEYS if entry.get(k) is not None
                },
                "exit_decision_date": (
                    sell.get("exit_date")
                    if sell.get("exit_trigger") == "v3_tradingagents_sell"
                    else None
                ),
            }
        )
    round_trips.sort(key=lambda t: (str(t.get("exit_date") or ""), str(t.get("ticker"))))
    # From the ledger, not inferred from unmatched BUYs. A reset archives the
    # ledger but not the append-only trade log, so SSD — bought 2026-07-28 12:16
    # and archived at 15:38 — had no matching SELL and showed as open forever,
    # while the same screen correctly read "0 of 4 slots" and "Flat".
    ledger = AdhocAnalysisService._read_json(runtime_dir / "shadow_positions.json") or {}
    held = ledger.get("open_positions")
    held = held if isinstance(held, dict) else {}
    open_positions = [
        {
            "ticker": str(ticker).upper(),
            "entry_date": row.get("entry_date"),
            "quantity": _num(row.get("quantity")),
            "entry_fill": _num(row.get("entry_price")),
            "stop_price": _num(row.get("effective_stop_price") or row.get("stop_price")),
            "v3_ta_decision": row.get("v3_ta_decision"),
            "v3_ta_decision_date": row.get("v3_ta_decision_date"),
            "entry_source": row.get("entry_source"),
        }
        for ticker, row in sorted(held.items())
        if isinstance(row, dict)
    ]
    pnls = [t["realized_pnl"] for t in round_trips if t["realized_pnl"] is not None]
    wins = [p for p in pnls if p > 0]
    cumulative: list[dict[str, Any]] = []
    running = 0.0
    for trip in round_trips:
        if trip["realized_pnl"] is None:
            continue
        running += trip["realized_pnl"]
        cumulative.append(
            {
                "exit_date": trip["exit_date"],
                "ticker": trip["ticker"],
                "pnl": round(trip["realized_pnl"], 2),
                "cumulative_pnl": round(running, 2),
            }
        )
    captures = [
        t["exit_capture_ratio"] for t in round_trips if t["exit_capture_ratio"] is not None
    ]
    hold_days = [t["hold_days"] for t in round_trips if t["hold_days"] is not None]
    return {
        "round_trips": round_trips,
        "open_positions": open_positions,
        "cumulative": cumulative,
        "account_epoch": epoch,
        "stats": {
            "closed_trades": len(round_trips),
            "open_positions": len(open_positions),
            "realized_pnl": round(sum(pnls), 2) if pnls else 0.0,
            "win_rate": round(len(wins) / len(pnls), 4) if pnls else None,
            "best_pnl": round(max(pnls), 2) if pnls else None,
            "worst_pnl": round(min(pnls), 2) if pnls else None,
            "avg_hold_days": round(sum(hold_days) / len(hold_days), 1) if hold_days else None,
            "avg_capture_ratio": round(sum(captures) / len(captures), 4) if captures else None,
        },
    }


def read_selector_artifact_summary(
    runtime_dir: Path, *, date: str | None = None
) -> dict[str, Any]:
    """Slim read of the AV selector artifact for the dashboard.

    Full pools can hold ~1500 rejection rows; the page needs counts, the
    selected/eligible events, and reason histograms — not the bulk.
    """
    base = runtime_dir / "av_selector"
    path = None
    if date:
        candidate = base / f"{date}.json"
        path = candidate if candidate.exists() else None
    else:
        dated = sorted(base.glob("????-??-??.json"))
        path = dated[-1] if dated else None
    if path is None:
        return {"available": False, "status": "missing"}
    payload = AdhocAnalysisService._read_json(path)
    if not payload:
        return {"available": False, "status": "unreadable"}

    def reason_counts(rows: Any) -> dict[str, int]:
        counts: dict[str, int] = {}
        for row in rows or []:
            reason = str(row.get("reason") or row.get("selection_reason") or "unknown")
            counts[reason] = counts.get(reason, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: -kv[1]))

    return {
        "available": True,
        "status": "degraded" if payload.get("degraded") else "ready",
        "policy": payload.get("policy"),
        "selector_date": payload.get("selector_date"),
        "selector_cutoff_at": payload.get("selector_cutoff_at"),
        "run_id": payload.get("run_id"),
        "rerun_hash": payload.get("rerun_hash"),
        "universe_hash": payload.get("universe_hash"),
        "universe_size": payload.get("universe_size"),
        "generated_at": payload.get("generated_at"),
        "degraded_reason": payload.get("degraded_reason"),
        "operational_status": payload.get("operational_status") or {},
        "family_summary": payload.get("family_summary") or {},
        "discovery_budget": payload.get("discovery_budget"),
        "portfolio_review": payload.get("portfolio_review") or [],
        "selected_events": payload.get("selected_events") or [],
        "eligible_events": [
            {
                k: e.get(k)
                for k in (
                    "ticker", "event_id", "event_cluster_id", "primary_family",
                    "trigger_families", "family_intensity_percentile",
                    "rank_within_family", "selected", "selection_reason",
                    "raw_features", "time_series_scores", "cross_section_scores",
                )
            }
            for e in payload.get("eligible_events") or []
        ],
        "counts": {
            "eligible": len(payload.get("eligible_events") or []),
            "selected": len(payload.get("selected_events") or []),
            "capacity_rejected": len(payload.get("not_selected_due_to_capacity") or []),
            "cooldown_suppressed": len(payload.get("cooldown_suppressed") or []),
            "hard_gate_rejected": len(payload.get("hard_gate_rejected") or []),
            "data_unavailable": len(payload.get("data_unavailable") or []),
        },
        "hard_gate_reasons": reason_counts(payload.get("hard_gate_rejected")),
        "data_unavailable_reasons": reason_counts(payload.get("data_unavailable")),
    }
