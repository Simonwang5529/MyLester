from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from v3.agents.investment.allocation import AllocationService
from v3.agents.investment.earnings import EarningsService
from v3.agents.investment.portfolio import PortfolioService
from v3.agents.investment.shared_market_context import (
    apply_reasoning_lens,
    build_shared_market_context,
)
from v3.agents.investment.storage import InvestmentStore


class PriceRangeProvider(Protocol):
    def get_price_range(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
    ) -> list[dict[str, Any]]: ...


class EntryTimingService:
    """Hourly buy-timing advice built from allocation, price, and event risk.

    This is deliberately rule-based. It should explain when to scale in, wait,
    or avoid adding rather than pretending to predict an exact bottom.
    """

    def __init__(
        self,
        *,
        portfolio_service: PortfolioService,
        price_service: PriceRangeProvider,
        allocation_service: AllocationService,
        earnings_service: EarningsService,
        store: InvestmentStore | None = None,
        wm_store: Any | None = None,
    ) -> None:
        self.portfolio_service = portfolio_service
        self.price_service = price_service
        self.allocation_service = allocation_service
        self.earnings_service = earnings_service
        self.store = store or portfolio_service.store
        self._wm_store = wm_store
        self._ensure_schema()

    def refresh(
        self,
        *,
        cash_available: float = 0.0,
        refresh_prices: bool = True,
        lookback_days: int = 90,
        target_weights: dict[str, float] | None = None,
        min_underweight_cash_floor_pct: float = 0.10,
        optimize_targets: bool = True,
        blocked_buy_tickers: set[str] | None = None,
        extra_tickers: list[str] | None = None,
    ) -> dict[str, Any]:
        cash = max(0.0, float(cash_available))
        summary = self.portfolio_service.get_portfolio_summary(
            refresh_prices=refresh_prices
        )
        allocation = self.allocation_service.recommend_allocation(
            summary,
            cash_available=cash,
            target_weights=target_weights,
            min_underweight_cash_floor_pct=min_underweight_cash_floor_pct,
            optimize_targets=optimize_targets,
            blocked_buy_tickers=blocked_buy_tickers,
        )
        # Include buy candidates in earnings lookup — not just current holdings.
        portfolio_tickers = [str(p["ticker"]).upper() for p in summary.get("positions", [])]
        candidate_tickers = [str(r["ticker"]).upper() for r in allocation.get("allocation_rows", [])]
        extra = [t.upper() for t in (extra_tickers or [])]
        tickers = list(dict.fromkeys(portfolio_tickers + candidate_tickers + extra))
        calendar = self.earnings_service.full_calendar(tickers, days_ahead=30)
        wm_events = self._load_wm_events(tickers)

        recommendations = [
            self._build_ticker_advice(
                row,
                allocation=allocation,
                earnings_calendar=calendar,
                lookback_days=lookback_days,
                wm_events=[
                    ev for ev in wm_events
                    if str(row.get("ticker", "")).upper() in (ev.get("affected_tickers") or [])
                ],
            )
            for row in allocation.get("allocation_rows", [])
        ]
        recommendations.sort(key=_advice_sort_key)
        result = {
            "agent": "entry_timing",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "refresh_interval_minutes": 60,
            "cash_available": round(cash, 2),
            "shared_context": build_shared_market_context(
                portfolio={**summary, "cash_available": cash},
                earnings=calendar,
                events=wm_events,
                dynamic={
                    "allocation_rows": allocation.get("allocation_rows", []),
                    "buy_plan": allocation.get("buy_plan", []),
                },
            ).to_dict(),
            "summary": _summarize_recommendations(recommendations),
            "recommendations": recommendations,
            "portfolio": {
                "total_value": summary.get("total_value"),
                "total_pnl_pct": summary.get("total_pnl_pct"),
                "top_performer": summary.get("top_performer"),
                "worst_performer": summary.get("worst_performer"),
            },
            "allocation": {
                "recommendation": allocation.get("recommendation"),
                "risk_flags": allocation.get("risk_flags", []),
                "buy_plan": allocation.get("buy_plan", []),
            },
            "calendar": {
                "portfolio_earnings": calendar.get("portfolio_earnings", []),
                "macro_events": calendar.get("macro_events", []),
            },
        }
        result["reasoning_lens"] = apply_reasoning_lens(
            result["shared_context"],
            "entry_timing",
        )
        self._save_snapshot(result)
        return result

    def evaluate_candidates(
        self,
        allocation: dict[str, Any],
        extra_tickers: list[str] | None = None,
        lookback_days: int = 90,
    ) -> dict[str, dict[str, Any]]:
        """Return entry verdict per ticker for a pre-built allocation.

        Designed to be called by weekly_plan so it can gate the buy plan using
        entry_timing logic without running a full refresh. Does not save snapshots.
        Returns dict of ticker → advice dict (same shape as refresh() recommendations).
        """
        rows = allocation.get("allocation_rows", [])
        candidate_tickers = [str(r["ticker"]).upper() for r in rows]
        extra = [t.upper() for t in (extra_tickers or [])]
        all_tickers = list(dict.fromkeys(candidate_tickers + extra))
        try:
            calendar = self.earnings_service.full_calendar(all_tickers, days_ahead=30)
        except Exception:
            calendar = {"portfolio_earnings": [], "macro_events": []}

        wm_events = self._load_wm_events(all_tickers)
        result: dict[str, dict[str, Any]] = {}
        for row in rows:
            ticker = str(row.get("ticker", "")).upper()
            if not ticker:
                continue
            ticker_events = [
                ev for ev in wm_events
                if ticker in (ev.get("affected_tickers") or [])
            ]
            try:
                advice = self._build_ticker_advice(
                    row,
                    allocation=allocation,
                    earnings_calendar=calendar,
                    lookback_days=lookback_days,
                    wm_events=ticker_events,
                )
                result[ticker] = advice
            except Exception:
                result[ticker] = {
                    "ticker": ticker,
                    "entry_status": "watch_only",
                    "entry_blocked": True,
                    "entry_block_reason": "evaluation_error",
                    "action": "watch",
                }
        return result

    def latest(self) -> dict[str, Any] | None:
        with self.store.connect() as conn:
            row = conn.execute(
                """
                SELECT advice_json
                FROM entry_timing_snapshots
                ORDER BY generated_at DESC
                LIMIT 1
                """
            ).fetchone()
        if row is None:
            return None
        return json.loads(str(row["advice_json"]))

    def history(self, *, limit: int = 24) -> list[dict[str, Any]]:
        capped = max(1, min(168, int(limit)))
        with self.store.connect() as conn:
            rows = conn.execute(
                """
                SELECT advice_json
                FROM entry_timing_snapshots
                ORDER BY generated_at DESC
                LIMIT ?
                """,
                (capped,),
            ).fetchall()
        return [json.loads(str(row["advice_json"])) for row in rows]

    def _load_wm_events(self, tickers: list[str]) -> list[dict[str, Any]]:
        if self._wm_store is None or not tickers:
            return []
        try:
            today = datetime.now(timezone.utc).date().isoformat()
            events = self._wm_store.get_events_for_tickers(tickers, as_of=today, days_back=7)
            if events:
                return events
            latest_as_of = getattr(self._wm_store, "latest_event_as_of_for_tickers", lambda _: None)(tickers)
            if latest_as_of:
                return self._wm_store.get_events_for_tickers(tickers, as_of=latest_as_of, days_back=7)
            return []
        except Exception:
            return []

    def _build_ticker_advice(
        self,
        row: dict[str, Any],
        *,
        allocation: dict[str, Any],
        earnings_calendar: dict[str, Any],
        lookback_days: int,
        wm_events: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        ticker = str(row["ticker"]).upper()
        technicals = self._technicals(ticker, lookback_days=lookback_days)
        earnings_risk = _earnings_risk(
            ticker,
            earnings_calendar.get("portfolio_earnings", []),
        )
        macro_risk = _macro_risk(earnings_calendar.get("macro_events", []))
        buy_plan = _buy_plan_for(ticker, allocation.get("buy_plan", []))
        action, reasons = _decide_action(row, technicals, earnings_risk, macro_risk)
        risk_flags = allocation.get("risk_flags", [])
        action, reasons = _apply_risk_flag_override(
            ticker=ticker,
            action=action,
            reasons=reasons,
            risk_flags=risk_flags,
        )
        planned_amount = 0.0 if buy_plan is None else float(buy_plan.get("amount") or 0)
        if planned_amount <= 0 and action in {"accumulate", "start_small"}:
            action = "watch"
            reasons = reasons + [
                "No capital is allocated in the current buy plan; keep this name watch-only."
            ]
        entry_zone = _entry_zone(technicals)
        same_day_plan = _same_day_entry_plan(action, technicals, entry_zone)
        first_tranche_pct = _first_tranche_pct(action, earnings_risk, macro_risk)
        if not same_day_plan["actionable_today"]:
            first_tranche_pct = 0.0

        # Post-earnings breakout detection
        end = datetime.now(timezone.utc).date()
        start = end - timedelta(days=35)
        try:
            price_rows = self.price_service.get_price_range(
                ticker,
                start.isoformat(),
                end.isoformat(),
            )
        except Exception:
            price_rows = []
        breakout_result = _post_earnings_breakout(
            ticker,
            earnings_calendar.get("portfolio_earnings", []),
            price_rows,
        )

        entry_status = _entry_status_from_action(action, earnings_risk)
        if not same_day_plan["actionable_today"] and entry_status in {"buy_now", "watch_only"}:
            entry_status = "watch_only"
        # Upgrade to buy_now if post-earnings breakout confirmed
        if breakout_result.get("breakout") and planned_amount > 0:
            entry_status = "buy_now"
            same_day_plan = {
                **same_day_plan,
                "actionable_today": True,
                "today_action": "buy_now",
                "today_trigger": "Post-earnings breakout confirmed.",
            }

        entry_block_reason: str | None
        if earnings_risk.get("level") == "high":
            entry_block_reason = "earnings_risk"
        elif macro_risk.get("level") == "high":
            entry_block_reason = "macro_risk"
        elif not same_day_plan["actionable_today"] and planned_amount > 0:
            entry_block_reason = "entry_zone_too_far"
        elif planned_amount <= 0 and action == "watch":
            entry_block_reason = "no_buy_plan"
        else:
            entry_block_reason = None

        # Preserve the raw allocation amount before zeroing so dashboards can show it.
        allocation_planned_amount = planned_amount
        if entry_status == "watch_only":
            planned_amount = 0.0
            first_tranche_pct = 0.0

        shared_context = build_shared_market_context(
            events=list(wm_events or []),
            earnings={
                "ticker": ticker,
                "earnings_risk": earnings_risk,
                "calendar": earnings_calendar,
            },
            dynamic={
                "allocation_row": row,
                "buy_plan": buy_plan,
                "entry_zone": entry_zone,
                "same_day_plan": same_day_plan,
            },
        )
        return {
            "ticker": ticker,
            "action": action,
            "confidence": _confidence(technicals, earnings_risk),
            "current_weight": row.get("current_weight"),
            "target_weight": row.get("target_weight"),
            "allocation_gap": row.get("gap"),
            "planned_amount": round(planned_amount, 2),
            "allocation_planned_amount": round(allocation_planned_amount, 2),
            "first_tranche_amount": round(planned_amount * first_tranche_pct, 2),
            "first_tranche_pct": round(first_tranche_pct, 2),
            "estimated_shares": None
            if buy_plan is None
            else buy_plan.get("estimated_shares"),
            "entry_zone": entry_zone,
            "same_day_plan": same_day_plan,
            "technicals": technicals,
            "earnings_risk": earnings_risk,
            "macro_risk": macro_risk,
            "reasons": reasons,
            "invalidation": _invalidation(action, technicals, earnings_risk),
            "entry_status": entry_status,
            "entry_blocked": entry_status == "watch_only",
            "entry_block_reason": entry_block_reason,
            "days_to_earnings": earnings_risk.get("days_until"),
            "post_earnings_breakout": breakout_result,
            "reasoning_lens": apply_reasoning_lens(shared_context, "entry_timing"),
        }

    def _technicals(self, ticker: str, *, lookback_days: int) -> dict[str, Any]:
        end = datetime.now(timezone.utc).date()
        start = end - timedelta(days=max(30, lookback_days + 20))
        try:
            rows = self.price_service.get_price_range(
                ticker,
                start.isoformat(),
                end.isoformat(),
            )
        except Exception as exc:
            return {"available": False, "warning": str(exc)}

        closes = [float(row["close"]) for row in rows if row.get("close")]
        if not closes:
            return {"available": False, "warning": "No close prices available."}

        latest = closes[-1]
        last20 = closes[-20:] if len(closes) >= 20 else closes
        last50 = closes[-50:] if len(closes) >= 50 else closes
        low20 = min(last20)
        high20 = max(last20)
        avg20 = sum(last20) / len(last20)
        avg50 = sum(last50) / len(last50)
        # Momentum and RS scores — same sigmoid formula as dynamic_core.py
        ret_1m = (latest / closes[-22] - 1.0) if len(closes) >= 22 else 0.0
        ret_3m = (latest / closes[-66] - 1.0) if len(closes) >= 66 else 0.0
        qqq_ret_1m = _qqq_return_1m(self.price_service, start.isoformat(), end.isoformat())
        momentum_score = _sigmoid(ret_1m / 0.15)
        # No benchmark, no relative strength. A failed QQQ fetch used to read as
        # 0.0 — indistinguishable from a flat month — which made rs_1m the plain
        # absolute return and inflated rs_score by whatever QQQ had done. That
        # feeds the strong-trend exception below, so a benchmark outage in an up
        # market turned `wait_pullback` into permission to chase. QQQ failed to
        # fetch on 10 separate days between 2026-07-01 and 2026-08-06.
        rs_score = None if qqq_ret_1m is None else _sigmoid(
            ((ret_1m - qqq_ret_1m) + (ret_3m - qqq_ret_1m * 1.5) * 0.5) / 0.10
        )

        return {
            "available": True,
            "latest": round(latest, 4),
            "avg20": round(avg20, 4),
            "avg50": round(avg50, 4),
            "low20": round(low20, 4),
            "high20": round(high20, 4),
            "distance_to_20d_low_pct": _pct(latest, low20),
            "distance_to_20d_high_pct": _pct(latest, high20),
            "distance_to_50d_avg_pct": _pct(latest, avg50),
            "ret_1m": round(ret_1m, 4),
            "ret_3m": round(ret_3m, 4),
            "momentum_score": round(momentum_score, 4),
            "rs_score": None if rs_score is None else round(rs_score, 4),
        }

    def _save_snapshot(self, advice: dict[str, Any]) -> None:
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO entry_timing_snapshots (
                    id, generated_at, refresh_interval_minutes,
                    cash_available, advice_json
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    advice["generated_at"],
                    int(advice["refresh_interval_minutes"]),
                    float(advice["cash_available"]),
                    json.dumps(advice),
                ),
            )

    def _ensure_schema(self) -> None:
        with self.store.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS entry_timing_snapshots (
                    id TEXT PRIMARY KEY,
                    generated_at TEXT NOT NULL,
                    refresh_interval_minutes INTEGER NOT NULL DEFAULT 60,
                    cash_available REAL NOT NULL DEFAULT 0,
                    advice_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_entry_timing_generated_at
                ON entry_timing_snapshots(generated_at DESC)
                """
            )


def _post_earnings_breakout(
    ticker: str,
    earnings: list[dict[str, Any]],
    price_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Returns breakout signal if earnings just passed and price confirms direction."""
    if len(price_rows) < 2:
        return {"breakout": False, "reason": "insufficient price data"}

    # Find most recent earnings event that already happened
    past = [
        e for e in earnings
        if str(e.get("ticker", "")).upper() == ticker
        and e.get("days_until") is not None
        and int(e["days_until"]) <= 0
    ]
    if not past:
        return {"breakout": False, "reason": "no recent earnings"}

    most_recent = min(past, key=lambda e: int(e["days_until"]))
    days_since = abs(int(most_recent["days_until"]))
    if days_since not in (0, 1, 2):
        return {"breakout": False, "reason": "no recent earnings"}

    today = price_rows[-1]
    prev = price_rows[-2]

    try:
        close = float(today["close"])
        open_ = float(today["open"])
        high = float(today["high"])
        low = float(today["low"])
        today_volume = float(today["volume"])
        prev_close = float(prev["close"])
    except (KeyError, TypeError, ValueError):
        return {"breakout": False, "reason": "insufficient price data"}

    gap_pct = close / prev_close - 1
    recent_vols = [float(r["volume"]) for r in price_rows[-20:] if r.get("volume")]
    avg_volume_20d = sum(recent_vols) / len(recent_vols) if recent_vols else 0.0
    volume_ratio = today_volume / avg_volume_20d if avg_volume_20d > 0 else 0.0
    upper_quartile = low + 0.75 * (high - low)
    strong_close = close >= upper_quartile

    breakout = gap_pct >= 0.03 and volume_ratio >= 1.5 and close > open_ and strong_close

    if breakout:
        reason = (
            f"Post-earnings breakout: gap={gap_pct:.1%}, "
            f"vol_ratio={volume_ratio:.1f}x, strong close."
        )
    else:
        parts = []
        if gap_pct < 0.03:
            parts.append(f"gap {gap_pct:.1%} < 3%")
        if volume_ratio < 1.5:
            parts.append(f"vol_ratio {volume_ratio:.1f}x < 1.5x")
        if close <= open_:
            parts.append("close <= open")
        if not strong_close:
            parts.append("weak close (below upper quartile)")
        reason = "No breakout: " + "; ".join(parts) if parts else "No breakout."

    return {
        "breakout": breakout,
        "days_since_earnings": days_since,
        "gap_pct": round(gap_pct, 4),
        "volume_ratio": round(volume_ratio, 4),
        "strong_close": strong_close,
        "reason": reason,
    }


def _entry_status_from_action(action: str, earnings_risk: dict[str, Any]) -> str:
    """Map internal action string to 5-tier entry_status."""
    if action in {"avoid", "avoid_more", "wait_earnings"}:
        return "watch_only"
    if action in {"buy", "accumulate"}:
        return "buy_now"
    if action == "wait_pullback":
        return "buy_pullback"
    if action in {"hold", "hold_existing"}:
        return "hold_existing"
    return "watch_only"


def _decide_action(
    row: dict[str, Any],
    technicals: dict[str, Any],
    earnings_risk: dict[str, Any],
    macro_risk: dict[str, Any],
) -> tuple[str, list[str]]:
    reasons: list[str] = []
    if row.get("action") == "overweight":
        return "avoid_more", ["Position is already above target weight."]
    if row.get("action") == "hold":
        return "hold", ["Position is close to target weight."]

    if earnings_risk.get("level") == "high":
        return "wait_earnings", [str(earnings_risk["reason"])]

    if not technicals.get("available"):
        return "watch", [str(technicals.get("warning", "Price history unavailable."))]

    dist_low = float(technicals.get("distance_to_20d_low_pct") or 0)
    dist_high = float(technicals.get("distance_to_20d_high_pct") or 0)
    dist_50 = float(technicals.get("distance_to_50d_avg_pct") or 0)
    momentum_score = float(technicals.get("momentum_score") or 0)
    rs_score = float(technicals.get("rs_score") or 0)
    if dist_low <= 3 and dist_50 <= 10:
        reasons.append("Price is near its 20-day low rather than extended.")
        if macro_risk.get("level") == "high":
            reasons.append(str(macro_risk["reason"]))
            return "start_small", reasons
        if earnings_risk.get("level") == "unknown":
            reasons.append("Earnings timing is unknown; cap the first entry at a starter size.")
            return "start_small", reasons
        return "accumulate", reasons
    if dist_high >= -3 or dist_50 >= 8:
        # Strong-trend exception: high momentum + high RS stocks rarely pull back to MA.
        # Allow buy_now so these are not permanently blocked.
        if momentum_score > 0.80 and rs_score > 0.90:
            if earnings_risk.get("level") == "unknown":
                return "start_small", [
                    "Strong trend, but earnings timing is unknown; avoid a full-size chase.",
                ]
            reasons.append(
                f"Strong trend exception: momentum={momentum_score:.2f}, "
                f"RS={rs_score:.2f} — chasing allowed."
            )
            return "accumulate", reasons
        return "wait_pullback", [
            "Price is near the 20-day high or materially above the 50-day average."
        ]
    reasons.append("Allocation says buy, but price is not at a strong entry zone.")
    if earnings_risk.get("level") == "medium":
        reasons.append(str(earnings_risk["reason"]))
    return "start_small", reasons


def _apply_risk_flag_override(
    *,
    ticker: str,
    action: str,
    reasons: list[str],
    risk_flags: list[str],
) -> tuple[str, list[str]]:
    """Override buy actions to avoid_more when ticker exceeds the position cap."""
    if action in {"avoid_more", "hold", "wait_earnings"}:
        return action, reasons
    for flag in risk_flags:
        if ticker.upper() in flag.upper():
            return "avoid_more", reasons + [flag]
    return action, reasons


_ETF_ASSET_TYPES: frozenset[str] = frozenset({"etf", "index", "mutualfund"})
_KNOWN_ETF_TICKERS: frozenset[str] = frozenset({
    "QQQ", "SPY", "VTI", "AGG", "GLD", "IWM", "DIA", "SOXX", "ARKK",
    "XLK", "XLF", "XLE", "XLV", "XBI", "SMH", "TLT", "HYG", "LQD",
})


def _earnings_risk(ticker: str, earnings: list[dict[str, Any]]) -> dict[str, Any]:
    # ETFs and indexes never have earnings — short-circuit immediately.
    if ticker in _KNOWN_ETF_TICKERS:
        return {"level": "none", "reason": f"{ticker} is an ETF/index; no earnings risk.", "skip_earnings": True}

    event = next((e for e in earnings if str(e.get("ticker")).upper() == ticker), None)

    # Earnings service flagged this as an ETF/index via asset_type or skip_earnings.
    if event is not None and (
        event.get("skip_earnings") is True
        or str(event.get("asset_type", "")).lower() in _ETF_ASSET_TYPES
    ):
        return {"level": "none", "reason": f"{ticker} is an ETF/index; no earnings risk.", "skip_earnings": True}

    if event is None or event.get("days_until") is None:
        # If last earnings was < 60 days ago, next cycle is far — treat as low risk.
        last_reported = _days_since_last_earnings(ticker)
        if last_reported is not None and last_reported < 60:
            return {
                "level": "low",
                "reason": f"Last earnings {last_reported}d ago; next cycle likely 60-90d away.",
                "days_until": None,
            }
        return {"level": "unknown", "reason": "No upcoming earnings date found."}
    days = int(event["days_until"])
    if 0 <= days <= 3:
        level = "high"
        reason = f"Earnings in {days} day(s) — avoid opening a full position before the event."
    elif 4 <= days <= 10:
        level = "medium"
        reason = f"Earnings in {days} day(s) — use a smaller first tranche."
    else:
        level = "low"
        reason = f"Earnings are {days} day(s) away."
    return {
        "level": level,
        "reason": reason,
        "next_earnings": event.get("next_earnings"),
        "days_until": days,
    }


def _days_since_last_earnings(ticker: str) -> int | None:
    """Return days since last earnings report via yfinance, or None if unavailable."""
    try:
        import yfinance as yf  # type: ignore[import-untyped]
        from datetime import date, timezone

        cal = yf.Ticker(ticker).calendar
        if cal is None:
            return None
        # calendar may be a dict with "Earnings Date" key or a DataFrame
        if isinstance(cal, dict):
            past = cal.get("Earnings Date")
            if past is None:
                return None
            if hasattr(past, "__iter__") and not isinstance(past, str):
                dates = [d for d in past if hasattr(d, "date")]
                if not dates:
                    return None
                most_recent = max(d.date() if hasattr(d, "date") else d for d in dates)
            else:
                most_recent = past.date() if hasattr(past, "date") else past
        else:
            return None
        today = date.today()
        delta = (today - most_recent).days
        return delta if delta >= 0 else None
    except Exception:
        return None


def _macro_risk(events: list[dict[str, Any]]) -> dict[str, Any]:
    near = [
        e for e in events
        if e.get("days_until") is not None and int(e["days_until"]) <= 3
    ]
    if near:
        names = ", ".join(str(e.get("event")) for e in near[:2])
        return {"level": "high", "reason": f"Macro event window is near: {names}."}
    return {"level": "normal", "reason": "No major macro event in the next 3 days."}


def _buy_plan_for(ticker: str, buy_plan: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((row for row in buy_plan if str(row.get("ticker")).upper() == ticker), None)


def _first_tranche_pct(
    action: str,
    earnings_risk: dict[str, Any],
    macro_risk: dict[str, Any],
) -> float:
    if action in {"avoid_more", "hold", "wait_pullback", "wait_earnings", "watch"}:
        return 0.0
    pct = 0.35 if action == "accumulate" else 0.25
    if earnings_risk.get("level") == "medium":
        pct = min(pct, 0.20)
    if macro_risk.get("level") == "high":
        pct = min(pct, 0.20)
    return pct


def _entry_zone(technicals: dict[str, Any]) -> dict[str, Any]:
    if not technicals.get("available"):
        return {"type": "unknown"}
    latest = float(technicals["latest"])
    avg20 = float(technicals["avg20"])
    low20 = float(technicals["low20"])
    distance_to_upper_pct = _pct(latest, avg20)
    actionable_today = distance_to_upper_pct is not None and distance_to_upper_pct <= 3.0
    return {
        "type": "scale_in_zone",
        "lower": round(low20, 4),
        "upper": round(avg20, 4),
        "distance_to_upper_pct": distance_to_upper_pct,
        "actionable_today": actionable_today,
        "timeframe": "same_day_or_near_term" if actionable_today else "swing_pullback",
        "note": (
            "Same-day entry zone." if actionable_today
            else "Swing pullback zone; this is not a same-day target when price is far above it."
        ),
    }


def _same_day_entry_plan(
    action: str,
    technicals: dict[str, Any],
    entry_zone: dict[str, Any],
) -> dict[str, Any]:
    if action in {"avoid_more", "hold", "wait_earnings", "watch"}:
        return {
            "actionable_today": False,
            "today_action": action,
            "today_trigger": "No fresh same-day buy setup.",
        }
    if not technicals.get("available") or entry_zone.get("type") == "unknown":
        return {
            "actionable_today": False,
            "today_action": "watch",
            "today_trigger": "Price history unavailable; do not force an entry.",
        }
    latest = float(technicals["latest"])
    upper = float(entry_zone["upper"])
    lower = float(entry_zone["lower"])
    distance_to_upper = entry_zone.get("distance_to_upper_pct")
    zone_text = f"${lower:.2f}-${upper:.2f}"
    if action in {"wait_pullback"}:
        return {
            "actionable_today": False,
            "today_action": "wait_pullback",
            "today_trigger": f"Wait for a pullback toward {zone_text}; current price is ${latest:.2f}.",
        }
    if distance_to_upper is None or float(distance_to_upper) > 3.0:
        return {
            "actionable_today": False,
            "today_action": "not_today",
            "today_trigger": (
                f"Do not buy today unless price cools toward {zone_text}; "
                f"current price is {float(distance_to_upper or 0):.1f}% above the zone."
            ),
        }
    return {
        "actionable_today": True,
        "today_action": action,
        "today_trigger": f"Current price is close enough to the entry zone {zone_text} for a starter tranche.",
    }


def _confidence(technicals: dict[str, Any], earnings_risk: dict[str, Any]) -> str:
    if not technicals.get("available"):
        return "low"
    if earnings_risk.get("level") in {"high", "unknown"}:
        return "medium"
    return "high"


def _invalidation(
    action: str,
    technicals: dict[str, Any],
    earnings_risk: dict[str, Any],
) -> list[str]:
    rules = ["Do not buy more if the allocation becomes overweight."]
    if technicals.get("available"):
        rules.append(
            f"Recheck thesis if price closes below the 20-day low "
            f"(${float(technicals['low20']):.2f})."
        )
    if earnings_risk.get("level") == "high":
        rules.append("Wait for earnings results and guidance before opening a full tranche.")
    if action == "wait_pullback":
        rules.append("Only reconsider after price cools toward the 20-day average.")
    return rules


def _sigmoid(x: float) -> float:
    import math
    try:
        return 1.0 / (1.0 + math.exp(-x))
    except OverflowError:
        return 0.0 if x < 0 else 1.0


def _qqq_return_1m(price_service: Any, start: str, end: str) -> float | None:
    """Fetch QQQ 1-month return for RS calculation. None when it cannot be had.

    Not 0.0: that is a real value — a flat month — and returning it for a
    failure let an outage pass as data.
    """
    try:
        rows = price_service.get_price_range("QQQ", start, end)
        closes = [float(r["close"]) for r in rows if r.get("close")]
        if len(closes) < 22:
            return None
        return closes[-1] / closes[-22] - 1.0
    except Exception:
        return None


def _pct(numerator: float, denominator: float) -> float | None:
    if denominator == 0:
        return None
    return round((numerator / denominator - 1) * 100, 2)


def _advice_sort_key(row: dict[str, Any]) -> tuple[int, str]:
    rank = {
        "accumulate": 0,
        "start_small": 1,
        "watch": 2,
        "wait_pullback": 3,
        "wait_earnings": 4,
        "hold": 5,
        "avoid_more": 6,
    }
    return (rank.get(str(row.get("action")), 9), str(row.get("ticker")))


def _summarize_recommendations(recommendations: list[dict[str, Any]]) -> str:
    actionable = [
        row for row in recommendations
        if row.get("action") in {"accumulate", "start_small"}
        and float(row.get("planned_amount") or 0) > 0
        and not row.get("entry_blocked", False)
    ]
    if actionable:
        tickers = ", ".join(str(row["ticker"]) for row in actionable[:3])
        return f"Entry timing favors scaling into {tickers}; keep tranches small."
    waiters = [
        row for row in recommendations
        if row.get("action") in {"wait_pullback", "wait_earnings"}
    ]
    if waiters:
        tickers = ", ".join(str(row["ticker"]) for row in waiters[:3])
        return f"Wait for better entry conditions on {tickers}."
    return "No fresh buy timing signal; maintain current plan."
