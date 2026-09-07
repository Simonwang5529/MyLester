"""Swing committee decision source for the v3 av lane.

Same signature and return schema as `tradingagents_decision_source`, so the
lane, premarket runner and decision cache treat it as just another committee.
The differences are inside: candidates are re-judged from a frozen
CandidatePacket (built deterministically from the same AV cache the selector
read), the committee is the vendored swing graph, and the SwingSafetyGate's
BLOCK maps to HOLD — fail closed, never fail open.

Mapping to the lane's BUY/HOLD/SELL vocabulary:

    gate BLOCK or unparseable decision        -> HOLD (blockers recorded)
    APPROVE/MODIFY + ENTER_*                  -> BUY at the committee's size
    STARTER (+ complete plan, gate PASS)      -> BUY at a quarter of it
    action EXIT                               -> SELL
    everything else (WATCH/NO_TRADE/REDUCE)   -> HOLD

REDUCE maps to HOLD because the lane's paper book has no partial-exit
machinery; the intent is preserved verbatim in the decision text.

The starter is the second of the two entry policies (owner decision
2026-08-09). It exists because "no position" was carrying two different
meanings: a structural no, and hesitation about timing or degree of
confirmation. Over 2026-07-30..08-07 the committee wrote 121 verdicts, 6 of
them hard REJECTs — the rest of the declines were the second kind, and the desk
took a zero position on every one. `apply_starter_policy` turns a hesitant
verdict that still carries a complete, gate-passing, judge-consistent plan into
a quarter-size entry, and records that it was policy and not the committee that
opened it. Everything that has no such plan still opens nothing.
"""

from __future__ import annotations

import csv
import io
import json
import os
import time
from datetime import date as _date_cls, timedelta
from pathlib import Path
from functools import lru_cache
from typing import Any

from v3.agents.investment.sector_etf import etf_for_sector
from v3.agents.investment.swing.packet_builder import build_packet
from v3.agents.investment.v3_tradingagents.lane import (
    V3TradingAgentsConfig,
    V3TradingAgentsDecision,
)

_REPO_ROOT = Path(__file__).resolve().parents[5]
_DEFAULT_LANE_DIR = _REPO_ROOT / "runtime" / "shadow_live" / "phase13_v3_tradingagents"
_DEFAULT_AV_CACHE = _REPO_ROOT / "runtime" / "pit_data" / "av_cache"
_ENTER_ACTIONS = {"ENTER_NOW", "ENTER_ON_PULLBACK", "ENTER_ON_BREAKOUT"}

HOLDING_REVIEW_FAMILY = "holding_review"


def _lane_dir() -> Path:
    return Path(os.getenv("MYPEICE_V3_TA_OUTPUT_DIR", str(_DEFAULT_LANE_DIR)))


def _av_cache_dir() -> Path:
    return Path(os.getenv("MYPEICE_AV_CACHE_DIR", str(_DEFAULT_AV_CACHE)))


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return None


#: Which build produced a verdict. 2026-08-11 two executors ran different
#: commits of this lane for a whole session — the premarket subprocess had the
#: market-context change, the hourly pass inside a v3-app started six hours
#: earlier did not — and the only symptom was ten disagreeing input hashes,
#: found by diffing packet fields by hand. Stamped on the row so a version
#: split is visible in the first place anyone looks.
def _git_short_head() -> str:
    import subprocess

    return subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=str(_REPO_ROOT), capture_output=True, text=True, timeout=5,
    ).stdout.strip()


@lru_cache(maxsize=1)
def _code_commit() -> str:
    """Once per process — the premarket path would otherwise fork git per ticker."""
    try:
        return _git_short_head() or "unknown"
    except Exception:  # noqa: BLE001 — a deploy without git still gets a stamp
        return "unknown"


def _market_payloads(ticker: str, trading_date: str) -> dict[str, Any]:
    """QQQ and the candidate's sector SPDR, for the packet's regime fields.

    Both come from the same AV daily cache the packet already reads, so the
    regimes are point-in-time with everything else in it. A missing series
    degrades to UNKNOWN rather than to a guess — the whole reason
    MarketContext distinguishes UNKNOWN from NEUTRAL. The forward earnings
    calendar rides the same dated archive discipline: latest archive at or
    before the trading date, so replays read what that morning knew.
    """
    cache = _av_cache_dir()
    sector = str((_read_json(cache / f"overview_{ticker}.json") or {}).get("Sector") or "")
    etf = etf_for_sector(sector)
    return {
        "qqq_payload": _read_json(cache / "daily_QQQ.json"),
        "sector_etf": etf,
        "sector_etf_payload": _read_json(cache / f"daily_{etf}.json"),
        "vix_payload": _read_json(cache / "daily_VIX.json"),
        "rsp_payload": _read_json(cache / "daily_RSP.json"),
        "earnings_calendar_rows": _earnings_calendar_rows(cache, trading_date),
        "next_report_date": _next_report_date(ticker, trading_date),
    }


def _next_report_date(ticker: str, trading_date: str) -> str | None:
    """Byte-for-byte the safety gate's source (`_next_scheduled_report`):
    EARNINGS_CALENDAR archive first, cadence estimate as fallback — so the
    fact sheet and effective_holding_days never name two different dates for
    the same print. Any failure degrades to None (UNKNOWN), never a guess."""
    try:
        from v3.agents.investment.long_horizon.estimates import (
            estimated_next_report_dates,
            next_report_dates,
        )
        symbol = ticker.upper()
        return next_report_dates(trading_date).get(symbol) or \
            estimated_next_report_dates(trading_date, [symbol]).get(symbol)
    except Exception:  # noqa: BLE001 — a broken calendar must not sink the packet
        return None


def _earnings_calendar_rows(cache: Path, trading_date: str) -> list[dict[str, str]] | None:
    """Parsed rows of the newest EARNINGS_CALENDAR archive STRICTLY BEFORE
    `trading_date`: the day's own archive is written by the ~18:30 ET refresh,
    hours after the premarket cutoff — reading it would hand the decision a
    calendar published after it, and flip input_hash mid-day when it lands.

    None on any gap — no archive, stale archive (same 5-day frozen-cache line
    the daily-bar guard draws), corrupt payload, or a row-less CSV — the
    packet reads None as UNKNOWN, never as "nothing scheduled"."""
    day_before = (_date_cls.fromisoformat(trading_date) - timedelta(days=1)).isoformat()
    path = _latest_dated_file(cache, "earnings_calendar_", day_before)
    if path is None:
        return None
    stamp = path.name.removeprefix("earnings_calendar_").removesuffix(".json")
    try:
        if (_date_cls.fromisoformat(trading_date) - _date_cls.fromisoformat(stamp)).days > 5:
            return None
    except ValueError:
        return None
    payload = _read_json(path)
    csv_text = payload.get("csv") if isinstance(payload, dict) else None
    if not csv_text:
        return None
    return list(csv.DictReader(io.StringIO(csv_text))) or None


def _sector_payloads(ticker: str, trading_date: str) -> dict[str, Any]:
    """Same-sector daily payloads from the dated slim cache, for sector RS.

    Sector labels come from the AV overview cache; the price series from the
    latest daily_slim at or before the trading date — the same dated inputs
    the selector read, so the packet's input_hash stays deterministic per day.
    Any gap (no overview, no sector, no slim) degrades to {} and the packet
    honestly reports sector RS as missing, exactly as it always has.
    """
    cache = _av_cache_dir()
    own = _read_json(cache / f"overview_{ticker}.json") or {}
    sector = str(own.get("Sector") or "").strip().upper()
    if not sector:
        return {}
    slim_path = _latest_dated_file(cache, "daily_slim_", trading_date)
    slim = (_read_json(slim_path) if slim_path else None) or {}
    out: dict[str, Any] = {}
    for member, payload in slim.items():
        symbol = str(member).upper()
        if symbol == ticker:
            continue
        overview = _read_json(cache / f"overview_{symbol}.json") or {}
        if str(overview.get("Sector") or "").strip().upper() == sector:
            out[symbol] = payload
    return out


def _latest_dated_file(cache: Path, prefix: str, upto: str) -> Path | None:
    dated = sorted(
        p for p in cache.glob(f"{prefix}*.json")
        if p.name.removeprefix(prefix).removesuffix(".json") <= upto
    )
    return dated[-1] if dated else None


def _event_day_bars(ticker: str, day0: str | None, *, fetch: bool) -> list[dict[str, Any]]:
    """Event-day 5-minute bars, disk-cached so packet builds stay deterministic.

    The decision path fetches once from Schwab and writes the cache; the
    input-hash path is read-only (its contract is "a few JSON reads, no
    network"), so the first decision after an event may recompute once when
    the file appears — a cache miss, not a defect. A failed fetch caches
    nothing and the packet honestly reports VWAP as missing.
    """
    if not day0:
        return []
    # A day0 at or after today is a session still printing (portfolio-review
    # seats carry day0=today): fetching would freeze a partial day into the
    # cache and the builder would refuse to use it anyway (day0 != bar_date).
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo as _zi
    if str(day0) >= _dt.now(_zi("America/New_York")).date().isoformat():
        return []
    path = _av_cache_dir() / f"intraday5_{day0}_{ticker}.json"
    cached = _read_json(path)
    if isinstance(cached, list):
        return cached
    if not fetch:
        return []
    try:
        from v3.agents.investment.brokers.schwab import SchwabBrokerClient
        from v3.agents.investment.shadow_live.schwab_market_data import (
            SchwabMarketDataAdapter,
        )

        adapter = SchwabMarketDataAdapter(SchwabBrokerClient(profile="market_data"))
        bars = adapter.get_day_bars(ticker, day0, frequency=5)
    except Exception:
        return []
    if bars:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(bars), encoding="utf-8")
        os.replace(tmp, path)
    return bars


def _decision_time_quote(ticker: str) -> dict[str, Any] | None:
    """One Schwab quote at verdict time, for the decision log — never the committee.

    Execution A/B's immediate-fill arm needs the price at the moment the
    verdict became actionable; historical rows only had trading_date and the
    marks embedded in blocker text. Fetched AFTER the graph runs and attached
    to final_state, so it can never influence the verdict, the packet, or
    input_hash. Fail-soft: a missing quote is an absent field, not an error.
    """
    try:
        from v3.agents.investment.brokers.schwab import SchwabBrokerClient
        from v3.agents.investment.shadow_live.schwab_market_data import (
            SchwabMarketDataAdapter,
        )

        adapter = SchwabMarketDataAdapter(SchwabBrokerClient(profile="market_data"))
        quote = adapter.get_quotes([ticker]).get(ticker)
    except Exception:
        return None
    if quote is None:
        return None
    return {
        "mark": quote.mark,
        "bid": quote.bid,
        "ask": quote.ask,
        "last": quote.last,
        "quote_time": quote.quote_time.isoformat() if quote.quote_time else None,
        "market_session": quote.market_session,
        "freshness_seconds": quote.freshness_seconds,
    }


def _live_intraday_bars(ticker: str) -> list[dict[str, Any]]:
    """Today's session-so-far, fetched live and never disk-cached.

    Caching a partial day would mean a same-day re-run sees the snapshot from
    whenever it was first fetched, not the current tape — the exact problem
    this exists to fix. Mirrors the News Catalyst Analyst's live `get_news`
    tool (BUG-015): a deliberate non-determinism carve-out, kept in a
    sibling dict entry rather than a CandidatePacket field so
    `packet.input_hash` — and everything that depends on it staying stable
    across replays — never sees it.
    """
    try:
        from v3.agents.investment.brokers.schwab import SchwabBrokerClient
        from v3.agents.investment.shadow_live.schwab_market_data import (
            SchwabMarketDataAdapter,
        )

        adapter = SchwabMarketDataAdapter(SchwabBrokerClient(profile="market_data"))
        return adapter.get_intraday_bars(ticker, frequency=5)
    except Exception:
        return []


def _summarize_today_session(
    bars: list[dict[str, Any]], reference_close: float | None
) -> dict[str, Any] | None:
    """Today's bars-so-far collapsed to what the prompt renders, or None.

    `reference_close` is the packet's event-day close — the number the
    committee's whole reward/risk geometry is built from — so the committee
    is told how far today's tape has already drifted from it, rather than
    silently reasoning as if that close were still current.
    """
    usable = [b for b in bars if b.get("close") is not None]
    if not usable:
        return None
    highs = [b["high"] for b in usable if b.get("high") is not None]
    lows = [b["low"] for b in usable if b.get("low") is not None]
    last = usable[-1]["close"]
    vol_total = sum(b.get("volume") or 0.0 for b in usable)
    vwap = None
    if vol_total > 0:
        typical_sum = sum(
            ((b.get("high") or b["close"]) + (b.get("low") or b["close"]) + b["close"])
            / 3.0
            * (b.get("volume") or 0.0)
            for b in usable
        )
        vwap = typical_sum / vol_total
    return {
        "as_of": usable[-1].get("datetime"),
        "open": usable[0].get("open"),
        "high": max(highs) if highs else None,
        "low": min(lows) if lows else None,
        "last": last,
        "vwap_so_far": vwap,
        "bars_count": len(usable),
        "pct_change_vs_event_day_close": (
            last / reference_close - 1.0 if reference_close else None
        ),
    }


def load_event_for_ticker(ticker: str, trading_date: str) -> tuple[dict[str, Any], str, str]:
    """(event, selector_policy, selector_cutoff_at). Held names without a fresh
    event get an explicit holding-review pseudo-event rather than a faked
    catalyst.

    The cutoff travels with the event because it is the packet's as-of moment.
    Synthesising one downstream — the lane used to write `<date>T23:59:59Z` —
    puts the decision's own deadline ~12 hours after the decision, and every
    as-of check downstream is measured against it.
    """
    artifact = _read_json(_lane_dir() / "av_selector" / f"{trading_date}.json") or {}
    policy = str(artifact.get("policy") or "v3_av_event_selector_v1_1")
    cutoff = str(artifact.get("selector_cutoff_at") or f"{trading_date}T20:00:00+00:00")
    pools = [artifact.get("selected_events") or [], artifact.get("eligible_events") or []]
    for pool in pools:
        for event in pool:
            if str(event.get("ticker") or "").upper() == ticker.upper():
                return dict(event), policy, cutoff
    return {
        "ticker": ticker.upper(),
        "event_id": f"holding_review_{trading_date}",
        "primary_family": HOLDING_REVIEW_FAMILY,
        "event_occurred_at": trading_date,
        # A holding review has no external catalyst: the information under
        # review is our own position ledger, which is available by the time we
        # are reading it. The cutoff is the honest bound, not a source.
        "information_available_at": cutoff,
        "lane_eligible_at": trading_date,
        "raw_features": {"day0": trading_date, "event_age_trading_days": 0},
    }, policy, cutoff


def _options_summary_cached(ticker: str, trading_date: str, *, fetch: bool) -> dict[str, Any] | None:
    """Prior-session chain summary via av_live, same fetch contract as
    `_event_day_bars`: decision path writes the cache, hash path reads only.
    Any failure degrades to None and the packet omits the options block."""
    try:
        from v3.agents.investment.v3_tradingagents.av_live import options_summary

        return options_summary(ticker, trading_date, fetch=fetch)
    except Exception:
        return None


def _earnings_call_payload(event: dict[str, Any], ticker: str) -> dict[str, Any] | None:
    """The event quarter's call transcript for the Catalyst Analyst, or None.

    Earnings events only — a revision/news event has no quarter anchor. Rides
    the packet payload the way `today_session` does (outside the frozen model,
    so the input hash is unchanged): the packet's `guidance` field has been
    null on 100% of events, and the actual guidance language lives here.
    """
    if str(event.get("primary_family") or "") != "earnings_event":
        return None
    fiscal = str((event.get("raw_features") or {}).get("fiscal_date_ending") or "")
    if not fiscal:
        return None
    try:
        from v3.agents.investment.v3_tradingagents.av_live import (
            earnings_call_transcript,
            fiscal_quarter_label,
            transcript_text,
        )

        payload = earnings_call_transcript(ticker, fiscal, fetch=True)
        if not payload:
            return None
        return {
            "quarter": fiscal_quarter_label(fiscal),
            "text": transcript_text(payload),
        }
    except Exception:
        return None


def _slate_peers(trading_date: str, ticker: str) -> list[str] | None:
    """The OTHER names on today's selector slate, as "TICKER(family)".

    Every committee judged its candidate in isolation while the day's slate was
    often one correlated story (2026-08-19: five semiconductor names, one panel
    selloff — 208-transcript audit 2026-08-24). Same artifact file both packet
    paths already read, so the input_hash stays deterministic per day. None
    when the artifact is missing (slate unknown ≠ slate empty).
    """
    artifact = _read_json(_lane_dir() / "av_selector" / f"{trading_date}.json")
    if not artifact:
        return None
    return [
        f"{str(e.get('ticker') or '').upper()}({e.get('primary_family')})"
        for e in artifact.get("selected_events") or []
        if str(e.get("ticker") or "").upper() != ticker.upper()
    ]


def _open_position_tickers() -> set[str]:
    """What the lane holds right now, from the same file the PM is shown.

    An unreadable ledger returns the empty set on purpose: the caller uses this
    only to decide whether the contract applies to this verdict, and treating an
    unknown as "new candidate" records a violation rather than suppressing one.
    Position safety reads the same file through `portfolio_context_text`, which
    fails the other way (loud warning) because there the cost is a double buy.
    """
    payload = _read_json(_lane_dir() / "shadow_positions.json") or {}
    return {str(t).upper() for t in (payload.get("open_positions") or {})}


#: EX008's paired book. One file per trading date, keyed by ticker, so a re-run
#: of the same day updates a row instead of appending a second one.
JUDGE_OVERRIDE_DIR = _REPO_ROOT / "runtime" / "research" / "judge_override"


def judge_override_path(trading_date: str) -> Path:
    return Path(os.getenv("MYPEICE_JUDGE_OVERRIDE_DIR", str(JUDGE_OVERRIDE_DIR))) / \
        f"{trading_date}.json"


def _record_judge_override_pair(
    ticker: str, trading_date: str, final_state: dict[str, Any]
) -> dict[str, Any] | None:
    """Persist the EX008 pair at the moment of the verdict, or do nothing.

    Written here rather than in the lane because this is the only point that
    holds the judge's text, the gate verdict and the committee's own ruling at
    once — and because the record has to be point-in-time: a pair reconstructed
    later from a decision log is a pair whose arm B was chosen after the outcome
    was knowable.
    """
    pair = judge_override_pair(final_state)
    if pair is None:
        return None
    decision = final_state.get("swing_decision") or {}
    path = judge_override_path(trading_date)
    payload = _read_json(path) or {"date": trading_date, "pairs": {}}
    payload.setdefault("pairs", {})[ticker.upper()] = {
        "ticker": ticker.upper(),
        "trading_date": trading_date,
        "committee_decision": decision.get("decision"),
        "committee_action": decision.get("action"),
        **pair,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)
    return pair


def portfolio_context_text() -> str:
    path = _lane_dir() / "shadow_positions.json"
    payload = _read_json(path)
    if payload is None and path.exists():
        # An unreadable ledger is not an empty one: telling the committee
        # "no open positions" here would invite it to re-buy a held name.
        return (
            "WARNING: position ledger unreadable — holdings UNKNOWN. "
            "Treat every candidate as potentially already held."
        )
    positions = (payload or {}).get("open_positions") or {}
    if not positions:
        return "No open positions. Account notional 10000, single-name cap 20%."
    lines = [f"Open positions ({len(positions)}), account notional 10000, single-name cap 20%:"]
    for ticker, row in sorted(positions.items()):
        entry = row.get("entry_price")
        mark = row.get("current_mark")
        pnl = (
            f"{(float(mark) / float(entry) - 1) * 100:+.1f}%"
            if entry and mark
            else "n/a"
        )
        lines.append(
            f"- {ticker}: entry {entry} ({row.get('entry_date')}), mark {mark} ({pnl}), "
            f"stop {row.get('hard_stop_price')}, family {row.get('primary_trigger_family')}"
        )
    return "\n".join(lines)


def _hold(
    ticker: str,
    trading_date: str,
    config: V3TradingAgentsConfig,
    reason: str,
    *,
    start: float,
    final_state: dict[str, Any] | None = None,
    retryable: bool = False,
) -> V3TradingAgentsDecision:
    """retryable=True marks failures that a later same-day run may heal (a
    missing/stale cache, an unparseable LLM reply); the runner's decision cache
    skips errored rows, so these get recomputed instead of frozen for the day.
    Deterministic packet blockers stay non-retryable: rerunning cannot change
    them and would only spend committee calls on a settled answer.

    A retryable failure is `no_decision`, not HOLD: V3TradingAgentsDecision
    rejects an errored verdict outright, so returning HOLD here raised instead
    of returning and the runner stored a bare error row with the whole
    final_state discarded. `no_decision` is also what the day cache already
    recomputes, so the retry semantics above are unchanged."""
    return V3TradingAgentsDecision(
        ticker=ticker.upper(),
        trading_date=trading_date,
        decision="no_decision" if retryable else "HOLD",
        raw_decision_text=reason,
        error=reason if retryable else None,
        final_state=final_state or {"swing_blocked": reason},
        llm_provider=config.llm_provider,
        elapsed_seconds=round(time.monotonic() - start, 6),
        thesis="",
        time_horizon="",
        price_target="",
        structured_fields_missing=("thesis", "time_horizon", "price_target"),
        code_commit=_code_commit(),
    )


#: Required before a plan can be gated as a legacy zone entry at all.
_PLAN_FIELDS = ("entry_low", "entry_high", "stop_price", "max_holding_days", "position_size")


def _required_plan_fields(action: str) -> tuple[str, ...]:
    """What a plan must carry to be executable for this entry shape.

    The PEAD immediate entry (2026-08-22 redesign, spec §2) has no zone and no
    committee stop — the desk computes the disaster stop at fill time — so it
    needs only the holding window and the size bucket. Legacy zone shapes keep
    the zone-era five.
    """
    if str(action or "").upper() == "ENTER_NOW":
        return ("max_holding_days", "position_size")
    return _PLAN_FIELDS


COMMITTEE_ENTRY = "COMMITTEE_ENTRY"
POLICY_STARTER = "POLICY_STARTER"
#: A starter is a quarter of whichever deployment class the row lands in. The
#: multiplication happens in the simulator, which is the first place Core and
#: Extended are distinguishable: core 20% -> 5% NAV, extended 15% -> 3.75%.
STARTER_FRACTION = 0.25
#: The starter's effective ruling and default order shape. Since the PEAD
#: redesign (2026-08-22) a STARTER written with an ENTER_* action keeps that
#: action — the contract's own shape is ENTER_NOW, an immediate quarter-size
#: fill. ENTER_ON_PULLBACK remains the fallback for legacy rows where the
#: committee hesitated with a WATCH/NO_TRADE beside a committed band.
STARTER_DECISION = "APPROVE"
STARTER_ACTION = "ENTER_ON_PULLBACK"


def _starter_effective_action(action: str) -> str:
    upper = str(action or "").upper()
    return upper if upper in _ENTER_ACTIONS else STARTER_ACTION
#: The PM's own word for a small authorized entry (§8.7). Distinct from the
#: overlay's origin: this is what the committee wrote, that is what the desk did.
STARTER_RULING = "STARTER"
#: The only actions a starter may be promoted FROM. A whitelist, because the
#: alternative reads as "anything that is not an exit": EXIT/REDUCE/HOLD belong
#: to a name the desk already owns and promoting one invents a trade rather than
#: sizing one, and an ENTER_* is already the committee's own full-size entry.
#: An explicit STARTER ruling may also carry an ENTER_* — that is the new
#: contract's shape, not a promotion of someone else's entry.
_PROMOTABLE_ACTIONS = {"WATCH", "NO_TRADE"}
#: Rulings a NEW candidate may return under the 2026-08-09 contract. A held name
#: keeps the full vocabulary (HOLD / REDUCE / EXIT / WATCH).
_NEW_CANDIDATE_RULINGS = {"APPROVE", "MODIFY", STARTER_RULING, "REJECT"}


def apply_starter_policy(
    final_state: dict[str, Any], *, promote_watch: bool = False
) -> dict[str, Any] | None:
    """Write an entry-policy overlay for a promotable row, or return None.

    The overlay is written BESIDE `swing_decision`, never onto it. Rewriting the
    committee's own ruling in place made every downstream reader — the decision
    log, EX003's attribution, tomorrow's thesis state — see "APPROVE
    ENTER_ON_PULLBACK" where the committee had actually written WATCH, which
    destroys the only record of what the policy changed.

    What the overlay must carry is the executable pair, because the two entry
    paths would otherwise disagree: `_apply_swing_entry_zone` skips any action
    outside ENTER_*, so an un-normalised row would market-fill at whatever mark
    the hourly pass saw — no band, no ceiling — while the 60-second watcher,
    which requires ENTER_ON_PULLBACK, refused the same row. Both now read
    `effective_action` from here and the looser path no longer exists.

    `promote_watch` is REPLAY ONLY and defaults off. Live, the only thing that
    opens a starter is the committee writing STARTER. Promoting WATCH as well
    was the bootstrap that unlocked the plans written under the old contract,
    and leaving it on prospectively mixes two different populations under one
    `entry_policy_origin` — "the PM asked for a small position" and "the machine
    overruled the PM's WATCH" — which is precisely the confound EX003 exists to
    avoid (owner decision 2026-08-09). Historical promotion stays available for
    replay and never enters the prospective sample.
    """
    decision = final_state.get("swing_decision") or {}
    verdict = _starter_verdict(final_state, decision, promote_watch=promote_watch)
    if verdict is None:
        return None
    policy = {
        "entry_policy_origin": POLICY_STARTER,
        "effective_decision": STARTER_DECISION,
        "effective_action": _starter_effective_action(decision.get("action")),
        "starter_fraction": STARTER_FRACTION,
        "committee_decision": decision.get("decision"),
        "committee_action": decision.get("action"),
        "starter_gate": verdict,
    }
    final_state["entry_policy"] = policy
    return policy


def effective_entry(final_state: dict[str, Any]) -> tuple[str, str, str]:
    """(ruling, action, origin) every executor must obey.

    One reader for both entry paths and the simulator's sizing, so a promotion
    cannot mean one thing at the lane's hourly cadence and another at the
    watcher's 60 seconds. With no overlay this is the committee's own verdict,
    verbatim — which is what `swing_decision` still holds in every case.
    """
    decision = final_state.get("swing_decision") or {}
    policy = final_state.get("entry_policy") or {}
    if policy.get("entry_policy_origin") == POLICY_STARTER:
        return policy["effective_decision"], policy["effective_action"], POLICY_STARTER
    return (str(decision.get("decision") or ""),
            str(decision.get("action") or ""),
            COMMITTEE_ENTRY)


#: Prefix of every reason `safety_gate.research_judge_conflict` produces
#: (`research_judge_no_trade`, `research_judge_bearish`). Coupled by string
#: because the gate verdict reaches us as recorded text, not as the object.
_JUDGE_REASON_PREFIX = "research_judge_"


def _blocked_by_the_judge_alone(gate: dict[str, Any]) -> bool:
    """Was the judge floor the ONLY thing this gate verdict objected to?

    A STARTER carries ENTER_ON_PULLBACK, so the graph's gate runs its entry
    checks for real and a judge refusal comes back as a BLOCK. Under the old
    contract the same hesitation arrived as WATCH, which short-circuited the
    gate to PASS(`non_entry_action`) — which is why `ignore_judge_floor` used
    to work and, on 2026-08-10, silently stopped: two live pairs (IREN, LLY)
    were dropped because the BLOCK was checked before the judge ever was.

    An empty reason list is not "no non-judge reason". A BLOCK that does not
    say why still blocks.
    """
    reasons = [str(r) for r in (gate.get("reasons") or [])]
    return bool(reasons) and all(r.startswith(_JUDGE_REASON_PREFIX) for r in reasons)


def _starter_verdict(
    final_state: dict[str, Any],
    decision: dict[str, Any],
    *,
    promote_watch: bool = False,
    ignore_judge_floor: bool = False,
):
    """The full gate verdict for a promotable row, or None.

    Everything an entry has to clear, re-run against the effective pair. A
    WATCH short-circuits `safety_gate.evaluate` to PASS with `checked=
    ['non_entry_action']`, so a promoted row that trusted the graph-time verdict
    would enter having passed nothing.

    The research judge's floor is re-applied here for the same reason and it is
    not a formality: replayed over 2026-07-30..08-07, eight of the nine rows
    with a complete gate-passing plan carried a judge verdict of
    `Preferred Setup: NO_TRADE` (NVDA 2026-08-05 also `Stance: BEARISH`). The
    PM's WATCH was agreeing with its own research manager; promoting it buys
    over two layers of no, not one. The graph node only applies this floor to
    ENTER_* actions, which is exactly the set a starter is not in when it
    arrives here.

    `ignore_judge_floor` answers one question and only one: "was the judge the
    ONLY thing in the way?" It is what EX008's paired arm B is defined against
    and it never reaches an execution path — see `judge_override_pair`.
    """
    if not decision:
        return None
    ruling = str(decision.get("decision") or "").upper()
    action = str(decision.get("action") or "").upper()
    if ruling == STARTER_RULING:
        allowed = _PROMOTABLE_ACTIONS | _ENTER_ACTIONS
    elif promote_watch:
        allowed = _PROMOTABLE_ACTIONS
    else:
        return None                      # live: only the committee opens a starter
    if ruling == "REJECT" or action not in allowed:
        return None
    gate = final_state.get("safety_gate_result") or {}
    if gate.get("result") == "BLOCK" and not (
        ignore_judge_floor and _blocked_by_the_judge_alone(gate)
    ):
        return None
    effective_action = _starter_effective_action(action)
    if any(decision.get(k) is None for k in _required_plan_fields(effective_action)):
        return None
    from v3.vendor.tradingagents_swing.graph.safety_gate import (
        research_judge_conflict,
    )
    from v3.vendor.tradingagents_swing.graph.safety_gate import evaluate as _evaluate

    judge = str((final_state.get("investment_debate_state") or {}).get("judge_decision") or "")
    if not ignore_judge_floor and research_judge_conflict(judge, effective_action):
        return None
    plan = final_state.get("swing_trade_plan") or {}
    verdict = _evaluate(
        {**decision, "decision": STARTER_DECISION, "action": effective_action,
         "no_chase_above": decision.get("no_chase_above") or plan.get("no_chase_above")},
        final_state.get("packet") or {},
    )
    return verdict if verdict.get("result") == "PASS" else None


def contract_violation(decision: dict[str, Any], *, held: bool) -> str | None:
    """Why this verdict is not a legal answer for a NEW candidate, or None.

    Recorded, never repaired. The temptation is to rescue a WATCH-with-a-plan
    the way replay does, and that is exactly what must not happen prospectively:
    it would relabel a contract failure as a policy starter and EX003 could no
    longer tell "the PM asked for a small position" from "the machine overruled
    the PM". A violation is a measurement of the prompt, so it stays visible and
    the desk takes nothing.

    A held name is unconstrained — HOLD / REDUCE / EXIT / WATCH are all real
    answers about a position that already exists.
    """
    if held or not decision:
        return None
    ruling = str(decision.get("decision") or "").upper()
    action = str(decision.get("action") or "").upper()
    if ruling not in _NEW_CANDIDATE_RULINGS:
        return f"ruling_not_in_contract: {ruling or 'missing'}"
    if ruling in ("APPROVE", "MODIFY") and action not in _ENTER_ACTIONS:
        # 24 of 121 rows over 2026-07-30..08-07 said APPROVE and then NO_TRADE.
        return f"approved_without_an_entry: {ruling} {action or 'missing'}"
    if ruling == STARTER_RULING and any(
        decision.get(k) is None
        for k in _required_plan_fields(_starter_effective_action(action))
    ):
        return "starter_without_a_complete_plan"
    return None


def judge_override_pair(final_state: dict[str, Any]) -> dict[str, Any] | None:
    """EX008: the pair record when the research judge is the ONLY thing in the way.

    Arm A is what production does — stay in cash. Arm B is the counterfactual
    the mainline can never observe: keep watching the same band with the same
    quotes, and if price comes to it, a quarter-size fill. Both arms read one
    decision, so the only variable is whether a final PM is allowed to overrule
    its own research manager at a quarter of the size.

    Only an explicit STARTER qualifies. A promoted WATCH would answer a
    different question — there the PM never disagreed with the judge at all.
    """
    decision = final_state.get("swing_decision") or {}
    if str(decision.get("decision") or "").upper() != STARTER_RULING:
        return None
    if _starter_verdict(final_state, decision) is not None:
        return None                      # nothing blocked it; production took it
    verdict = _starter_verdict(final_state, decision, ignore_judge_floor=True)
    if verdict is None:
        return None                      # blocked by the gate or the plan, not the judge
    judge = str((final_state.get("investment_debate_state") or {}).get("judge_decision") or "")
    from v3.vendor.tradingagents_swing.graph.safety_gate import research_judge_conflict

    return {
        "entry_low": decision.get("entry_low"),
        "entry_high": decision.get("entry_high"),
        "stop": decision.get("stop_price"),
        "target": decision.get("target_price"),
        "max_holding_days": decision.get("max_holding_days"),
        "starter_fraction": STARTER_FRACTION,
        "judge_conflict": research_judge_conflict(judge, STARTER_ACTION),
        "starter_gate": verdict,
        # Arm A is cash by construction and is recorded so the ITT denominator
        # is the file itself, not a join against what production happened to do.
        "arm_a": {"arm": "JUDGE_FLOOR", "filled": False, "reason": "research_judge_floor"},
        "arm_b": {"arm": "PM_STARTER_OVERRIDE", "filled": False, "reason": "zone_not_touched"},
    }


def map_swing_outcome(final_state: dict[str, Any]) -> tuple[str, str]:
    """(lane decision, reason line) from the graph's structured artifacts."""
    decision = final_state.get("swing_decision") or {}
    gate = final_state.get("safety_gate_result") or {}
    if not decision:
        return "HOLD", "swing committee output unparseable; fail closed"
    ruling, action, origin = effective_entry(final_state)
    if gate.get("result") == "BLOCK":
        return "HOLD", f"SwingSafetyGate BLOCK: {'; '.join(gate.get('reasons') or [])}"
    if ruling in ("APPROVE", "MODIFY") and action in _ENTER_ACTIONS:
        if origin == POLICY_STARTER:
            policy = final_state["entry_policy"]
            return "BUY", (f"STARTER from {policy['committee_decision']} "
                           f"{policy['committee_action']}: executed as {action}, "
                           f"{policy['starter_fraction']:.0%} of base size")
        return "BUY", f"{ruling} {action}"
    if action == "EXIT":
        return "SELL", f"{ruling} EXIT"
    if ruling.upper() == "REJECT":
        return "HOLD", f"REJECT {action or 'no action'}: hard reject"
    if ruling.upper() == STARTER_RULING:
        # A STARTER that reaches here failed the promotion, and which of the
        # four ways it failed is the whole diagnostic: the contract requires a
        # complete plan, so this is either that requirement unmet or the gate,
        # the graph-time BLOCK, or the research judge refusing the entry.
        return "HOLD", (f"STARTER {action or 'no action'} not executable: no complete "
                        f"gate-passing plan, or the research judge refused the entry")
    return "HOLD", f"{ruling} {action or 'no action'}"


def _swing_graph_config(config: V3TradingAgentsConfig) -> dict[str, Any]:
    from v3.vendor.tradingagents_swing.default_config import DEFAULT_CONFIG

    state_dir = _lane_dir() / "swing_tradingagents"
    cfg = dict(DEFAULT_CONFIG)
    # Priority: TRADINGAGENTS_SWING_* env (already folded into DEFAULT_CONFIG at
    # import) > lane config values > vendored defaults.
    if not os.getenv("TRADINGAGENTS_SWING_LLM_PROVIDER") and config.llm_provider:
        cfg["llm_provider"] = config.llm_provider
    if not os.getenv("TRADINGAGENTS_SWING_DEEP_THINK_LLM") and config.deep_model:
        cfg["deep_think_llm"] = config.deep_model
    if not os.getenv("TRADINGAGENTS_SWING_QUICK_THINK_LLM") and config.quick_model:
        cfg["quick_think_llm"] = config.quick_model
    cfg.update(
        {
            "max_debate_rounds": config.max_debate_rounds,
            "max_risk_discuss_rounds": config.max_risk_discuss_rounds,
            "checkpoint_enabled": False,
            "results_dir": str(state_dir / "logs"),
            "data_cache_dir": str(state_dir / "cache"),
            "memory_log_path": str(state_dir / "memory" / "trading_memory.md"),
        }
    )
    return cfg


def swing_packet_input_hash(ticker: str, trading_date: str) -> str:
    """Hash of what the committee would be shown for this name right now.

    Same construction path as the decision itself — the selector artifact and
    the AV daily cache, no network — so it costs a few JSON reads. "" when no
    packet can be built, which reads as "nothing to compare" and leaves the
    cache's day-level key in charge rather than forcing a re-run on a failure.
    """
    event, policy, cutoff = load_event_for_ticker(ticker.upper(), trading_date)
    daily = _read_json(_av_cache_dir() / f"daily_{ticker.upper()}.json")
    if not daily:
        return ""
    try:
        packet = build_packet(
            event,
            daily,
            as_of_timestamp=cutoff,
            selector_policy=policy,
            spy_payload=_read_json(_av_cache_dir() / "daily_SPY.json"),
            sector_payloads=_sector_payloads(ticker.upper(), trading_date),
            event_day_bars=_event_day_bars(
                ticker.upper(),
                ((event.get("raw_features") or {}).get("day0")
                 or str(event.get("event_occurred_at") or "")[:10] or None),
                fetch=False,
            ),
            slate_peers=_slate_peers(trading_date, ticker.upper()),
            options_summary=_options_summary_cached(ticker.upper(), trading_date, fetch=False),
            **_market_payloads(ticker.upper(), trading_date),
        )
    except ValueError:
        return ""
    return packet.input_hash


def swing_committee_decision_source(
    ticker: str,
    trading_date: str,
    config: V3TradingAgentsConfig,
) -> V3TradingAgentsDecision:
    start = time.monotonic()
    ticker = ticker.upper()

    event, policy, cutoff = load_event_for_ticker(ticker, trading_date)
    daily = _read_json(_av_cache_dir() / f"daily_{ticker}.json")
    if not daily:
        return _hold(
            ticker, trading_date, config,
            f"no AV daily cache for {ticker}", start=start, retryable=True,
        )
    spy = _read_json(_av_cache_dir() / "daily_SPY.json")

    try:
        packet = build_packet(
            event,
            daily,
            as_of_timestamp=cutoff,
            selector_policy=policy,
            spy_payload=spy,
            sector_payloads=_sector_payloads(ticker, trading_date),
            **_market_payloads(ticker, trading_date),
            event_day_bars=_event_day_bars(
                ticker,
                ((event.get("raw_features") or {}).get("day0")
                 or str(event.get("event_occurred_at") or "")[:10] or None),
                fetch=True,
            ),
            slate_peers=_slate_peers(trading_date, ticker),
            options_summary=_options_summary_cached(ticker, trading_date, fetch=True),
        )
    except ValueError as exc:
        return _hold(
            ticker, trading_date, config,
            f"packet build failed: {exc}", start=start, retryable=True,
        )
    blockers = packet.blockers(max_event_age_trading_days=3)
    if blockers:
        return _hold(ticker, trading_date, config, "; ".join(blockers), start=start)

    from v3.agents.investment.v3_tradingagents.adapter import (
        V3ThesisMemoryLog,
        _json_safe,
        _require_provider_key,
    )
    from v3.vendor.tradingagents_swing.graph.trading_graph import (
        TradingAgentsGraph,
        resolve_llm_slots,
    )

    graph_config = _swing_graph_config(config)
    (deep_provider, deep_model), (quick_provider, quick_model) = resolve_llm_slots(graph_config)
    _require_provider_key(deep_provider)
    _require_provider_key(quick_provider)

    graph = TradingAgentsGraph(debug=False, config=graph_config)
    graph.memory_log = V3ThesisMemoryLog()
    packet_payload = packet.model_dump(mode="json")
    earnings_call = _earnings_call_payload(event, ticker)
    if earnings_call:
        packet_payload["earnings_call"] = earnings_call
    if config.live_intraday:
        today_session = _summarize_today_session(
            _live_intraday_bars(ticker), packet.price.close
        )
        if today_session:
            packet_payload["today_session"] = today_session
    final_state, _signal = graph.propagate(
        ticker,
        trading_date,
        packet=packet_payload,
        portfolio_context=portfolio_context_text(),
    )
    safe_state = _json_safe(final_state)
    safe_state["decision_quote"] = _decision_time_quote(ticker)
    # Before mapping, and persisted into the stored state: the lane's zone check
    # and the 60-second watcher both read the overlay off the decision file, so
    # the promotion has to be in the state, not in the return value.
    apply_starter_policy(safe_state)
    held = ticker in _open_position_tickers()
    safe_state["contract_violation"] = contract_violation(
        safe_state.get("swing_decision") or {}, held=held
    )
    # EX008 retired 2026-08-22: 机制整改使实验对象消失,见
    # runtime/research/judge_override/README.md。_record_judge_override_pair
    # 保留(回放/已收集数据的读取方),但不再产生新配对。
    lane_decision, reason = map_swing_outcome(safe_state)

    swing_decision = safe_state.get("swing_decision") or {}
    trade_plan = safe_state.get("swing_trade_plan") or {}
    thesis = str(trade_plan.get("thesis") or swing_decision.get("reason") or "")
    max_holding = swing_decision.get("max_holding_days")
    missing = [name for name, value in (
        ("thesis", thesis),
        ("time_horizon", max_holding),
        ("price_target", swing_decision.get("target_price")),
    ) if not value]

    return V3TradingAgentsDecision(
        ticker=ticker,
        trading_date=trading_date,
        # An unparseable committee reply is a failure, not a verdict: it is
        # flagged so the day cache retries it, and it carries no_decision
        # rather than the mapped HOLD because an errored verdict is rejected
        # by the constructor — this pair used to raise and lose `safe_state`.
        decision="no_decision" if not swing_decision else lane_decision,
        error="swing committee output unparseable" if not swing_decision else None,
        raw_decision_text=f"[swing] {reason}\n\n{safe_state.get('final_trade_decision') or ''}",
        final_state=safe_state,
        llm_provider=f"{quick_provider}+{deep_provider}" if deep_provider != quick_provider
        else quick_provider,
        deep_model=deep_model,
        quick_model=quick_model,
        elapsed_seconds=round(time.monotonic() - start, 6),
        thesis=thesis,
        time_horizon=f"{max_holding} trading days" if max_holding else "",
        price_target=str(swing_decision.get("target_price") or ""),
        structured_fields_missing=tuple(missing),
        input_fingerprint=packet.input_hash,
        code_commit=_code_commit(),
    )
