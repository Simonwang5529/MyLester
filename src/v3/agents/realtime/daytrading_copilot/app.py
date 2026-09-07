# src/v3/agents/realtime/daytrading_copilot/app.py
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import guardrails as guardrails_mod
from . import journal as journal_mod
from . import scan_engine as scan_engine_mod
from . import trend as trend_mod

STATIC_DIR = Path(__file__).resolve().parents[3] / "web" / "static" / "daytrading_copilot"

MAX_ALERTS_RETAINED = 50


@dataclass
class TTLCache:
    ttl_seconds: float
    now_provider: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    _value: Any = None
    _fetched_at: datetime | None = None

    def get_or_fetch(self, fetch_fn: Callable[[], Any]) -> tuple[Any, datetime | None]:
        """Returns (value, fetched_at). On a fetch failure past the TTL,
        falls back to the last known value and its (now stale) timestamp
        rather than raising -- unless there has never been a successful
        fetch, in which case the exception propagates (nothing to fall back
        to; fabricating a fake empty result would be worse than an error)."""
        now = self.now_provider()
        is_stale = self._fetched_at is None or (now - self._fetched_at).total_seconds() > self.ttl_seconds
        if is_stale:
            try:
                self._value = fetch_fn()
                self._fetched_at = now
            except Exception:
                if self._fetched_at is None:
                    raise
        return self._value, self._fetched_at


class AlertFeed:
    """First crossing into A+ per symbol, with a cooldown so one name cannot
    spam the feed (spec §20). Cooldown is per-symbol, not global: two different
    names going A+ in the same minute are two separate, both-wanted alerts."""

    def __init__(self, cooldown_seconds: float) -> None:
        self.cooldown_seconds = cooldown_seconds
        self._last_fired: dict[str, datetime] = {}
        self._events: list[dict[str, Any]] = []

    def observe(self, rows: list[Any], now: datetime) -> None:
        for row in rows:
            if row.status != "A+":
                continue
            last = self._last_fired.get(row.symbol)
            if last is not None and (now - last).total_seconds() < self.cooldown_seconds:
                continue
            self._last_fired[row.symbol] = now
            self._events.append({
                "ts": now.isoformat(), "symbol": row.symbol, "score": row.score,
                "price": row.price, "spread": row.spread, "rvol": row.rvol,
                "gap_pct": row.gap_pct,
            })
        del self._events[:-MAX_ALERTS_RETAINED]

    def events(self) -> list[dict[str, Any]]:
        return list(self._events)


class ConfirmTradeRequest(BaseModel):
    ticker: str
    setup_label: str
    entry: float
    stop: float
    target: float
    shares: int
    risk_reward: float


def create_app(
    *,
    quote_cache: Any,
    universe_provider: Callable[[], tuple[dict[str, Any], str | None]],
    scanner_config: dict[str, Any],
    stream_status: Callable[[], bool],
    broker_client: Any,
    account_id_hash: str,
    journal_path: str | Path,
    daily_loss_limit: float,
    bar_client: Any = None,
    premarket_provider: Callable[[], list[dict[str, Any]]] | None = None,
    setups_provider: Callable[[], list[dict[str, Any]]] | None = None,
    nbbo_fn: Callable[[str], dict[str, Any] | None] | None = None,
    now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> FastAPI:
    app = FastAPI(title="Day-Trading Scanner")
    guardrail_cache = TTLCache(ttl_seconds=120.0)  # 2 min
    alerts = AlertFeed(scanner_config.get("alerts", {}).get("cooldown_seconds", 600))
    trend_config = scanner_config.get("trend", {})
    bar_caches: dict[str, TTLCache] = {}
    # Engine 1 is a heavy pass (one batched quote call over the whole universe,
    # then a bulk history pull for the candidates), so it is cached and refreshed
    # on demand rather than recomputed per dashboard poll.
    premarket_cache = TTLCache(ttl_seconds=300.0, now_provider=now_fn)
    setups_cache = TTLCache(ttl_seconds=20.0, now_provider=now_fn)

    def _intraday_for(symbol: str, atr14: float | None) -> dict[str, Any] | None:
        """Intraday 9EMA/20SMA for ONE symbol, from real 1-minute bars.

        Only ever called for the handful of names that reached the board, so
        this is ~20 REST calls a minute, not one per universe member. Bars come
        from /pricehistory rather than being aggregated off the stream because
        a 20-period MA needs 20 bars: an aggregator would have no 20SMA until
        20 minutes after the open, which is exactly the window that matters.
        """
        if bar_client is None:
            return None
        cache = bar_caches.setdefault(
            symbol, TTLCache(ttl_seconds=float(trend_config.get("intraday_poll_seconds", 45)),
                             now_provider=now_fn)
        )
        try:
            bars, _ = cache.get_or_fetch(lambda: bar_client.intraday_bars(
                symbol, frequency=int(trend_config.get("intraday_frequency_minutes", 1))
            ))
        except Exception:
            # One unreachable symbol must never blank the whole board.
            return None
        if not bars:
            return None
        return asdict(trend_mod.intraday_trend(bars, atr14, scanner_config))

    @app.get("/api/scanner/top")
    def get_scanner_top():
        """Ranked live from the quote cache on each request. Ranking ~1k symbols
        is pure arithmetic and cheaper than a background scheduler plus its own
        staleness bookkeeping.
        ponytail: move behind TTLCache if profiling ever says otherwise."""
        now = now_fn()
        universe, universe_date = universe_provider()
        quotes = quote_cache.snapshot()
        rows = scan_engine_mod.rank(quotes, universe, now, scanner_config)
        alerts.observe(rows, now)

        # Intraday trend is display-only and deliberately NOT part of the score:
        # the score is what picks which names get enriched, so scoring on it
        # would be circular. Enrich after ranking, top N only.
        # `intraday` is present on every row (None below the cut-off) rather
        # than absent on some -- an optional key is a shape the client would
        # have to special-case.
        row_dicts = [{**asdict(r), "intraday": None} for r in rows]
        for row_dict, row in zip(row_dicts[:int(trend_config.get("enrich_top_n", 20))], rows):
            entry = universe.get(row.symbol)
            row_dict["intraday"] = _intraday_for(row.symbol, getattr(entry, "atr14", None))

        return {
            "as_of": now,
            "universe_date": universe_date,
            "universe_size": len(universe),
            "quotes_held": len(quotes),
            "stream_connected": stream_status(),
            "rows": row_dicts,
            "alerts": alerts.events(),
            # Only computed when the board is empty, so the normal path pays
            # nothing. An empty board is otherwise indistinguishable from a
            # broken pipeline -- and a wrong Schwab field id would reject the
            # whole universe for one reason, which this makes obvious at a
            # glance instead of costing a session of live debugging.
            "reject_counts": _reject_counts(quotes, universe, now) if not rows else {},
        }

    def _reject_counts(quotes, universe, now) -> dict[str, int]:
        counts: Counter[str] = Counter()
        for symbol, quote in quotes.items():
            counts.update(
                scan_engine_mod.hard_rejects(quote, universe.get(symbol), now, scanner_config)
                or ["passed_filters_scored_below_floor"]
            )
        return dict(counts.most_common())

    @app.get("/api/premarket/favorites")
    def get_premarket(refresh: bool = False):
        """Engine 1 -- the 09:00 ET premarket pass. Returns the graded gap list,
        favorites first. Vendor access lives in the injected provider so this
        module stays free of broker code."""
        if premarket_provider is None:
            return {"as_of": None, "favorites": [], "error": "premarket provider not wired"}
        if refresh:
            premarket_cache._fetched_at = None
        try:
            rows, fetched_at = premarket_cache.get_or_fetch(premarket_provider)
        except Exception as exc:
            return {"as_of": None, "favorites": [], "error": str(exc)}
        return {"as_of": fetched_at, "favorites": rows or []}

    @app.get("/api/setups")
    def get_setups():
        """Engine 2 -- trade plans on the favorites. A plan with tradeable=false
        is a real answer (usually 'less than 2R of room'), not an error, and is
        returned so the trader can see why a name was passed on."""
        if setups_provider is None:
            return {"as_of": None, "plans": []}
        try:
            plans, fetched_at = setups_cache.get_or_fetch(setups_provider)
        except Exception as exc:
            return {"as_of": None, "plans": [], "error": str(exc)}
        return {"as_of": fetched_at, "plans": plans or []}

    def _fetch_guardrails():
        transactions = broker_client.get_transactions(account_id_hash)
        trading_day = now_fn().astimezone(guardrails_mod.ET).date()
        return guardrails_mod.evaluate_guardrails(
            transactions, trading_day, daily_loss_limit=daily_loss_limit
        )

    @app.get("/api/guardrails")
    def get_guardrails():
        state, fetched_at = guardrail_cache.get_or_fetch(_fetch_guardrails)
        return {"as_of": fetched_at, "state": asdict(state)}

    @app.get("/api/journal")
    def list_journal():
        trades = journal_mod.load_trades(journal_path)
        return {"trades": [asdict(t) for t in trades]}

    @app.post("/api/journal")
    def post_journal(req: ConfirmTradeRequest):
        # NBBO stamped at confirm time: the reference price for the fill audit.
        # Best-effort by design -- a quote outage loses one measurement, not
        # the journal entry.
        nbbo: dict[str, Any] = {}
        if nbbo_fn is not None:
            try:
                nbbo = nbbo_fn(req.ticker.upper()) or {}
            except Exception:
                nbbo = {}
        trade = journal_mod.PlannedTrade(
            ts=now_fn().isoformat(),
            ticker=req.ticker.upper(),
            setup_label=req.setup_label,
            entry=req.entry,
            stop=req.stop,
            target=req.target,
            shares=req.shares,
            risk_reward=req.risk_reward,
            bid=nbbo.get("bid"),
            ask=nbbo.get("ask"),
            last=nbbo.get("last"),
            quote_ts=nbbo.get("quote_ts"),
        )
        journal_mod.append_trade(journal_path, trade)
        return {"status": "logged", "trade": asdict(trade)}

    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="dashboard")
    return app
