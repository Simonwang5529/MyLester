"""Trading Desk aggregator service.

Provides portfolio summary, live position verdicts, alert detection, and
OpenAI-powered analyst commentary feed for the /trading-desk page.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.session_context import get_market_session

_OPENAI_MODEL = os.getenv("OPENAI_BACKGROUND_MODEL", "gpt-4.1-mini")
_AI_FEED_CACHE_TTL = 300  # 5 minutes


def _regime_from_pnl(pnl_pct: float) -> str:
    if pnl_pct > 1.0:
        return "Risk On"
    if pnl_pct < -1.0:
        return "Risk Off"
    return "Neutral"


def _risk_level_from_pnl(pnl_pct: float) -> str:
    if abs(pnl_pct) > 3.0:
        return "High"
    if abs(pnl_pct) > 1.5:
        return "Medium"
    return "Low"


def _regime_from_positions(positions: list[dict[str, Any]]) -> str:
    if not positions:
        return "Neutral"
    changes = [float(p.get("change_pct") or 0) for p in positions]
    winners = sum(1 for c in changes if c > 0)
    avg_change = sum(changes) / len(changes)
    if winners >= max(2, int(len(changes) * 0.7)) and avg_change > 0.5:
        return "Risk On"
    if winners <= int(len(changes) * 0.3) and avg_change < -0.5:
        return "Risk Off"
    return "Neutral"


def _volume_status(volume: int | None, avg_volume: int | None) -> str:
    if not volume or not avg_volume or avg_volume == 0:
        return "Unknown"
    ratio = volume / avg_volume
    if ratio > 3.0:
        return "Extreme"
    if ratio > 2.0:
        return "High"
    if ratio > 1.5:
        return "Elevated"
    return "Normal"


def _ai_verdict(change_pct: float | None, volume: int | None, avg_volume: int | None) -> str:
    cp = change_pct or 0.0
    vol_ratio = (volume / avg_volume) if (volume and avg_volume and avg_volume > 0) else 1.0
    if cp <= -5.0:
        return "REVIEW"
    if cp <= -3.0 or vol_ratio >= 3.0:
        return "WATCH"
    if cp >= 10.0:
        return "TRIM"
    return "HOLD"


def _slope(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    return (values[-1] - values[0]) / max(1, len(values) - 1)


def _trend_snapshot(price_rows: list[dict[str, Any]]) -> dict[str, Any]:
    closes = [float(row["close"]) for row in price_rows if row.get("close") is not None]
    if len(closes) < 6:
        return {
            "available": False,
            "trend_label": "Unknown",
            "trend_signal": "insufficient_data",
            "week_change_pct": None,
            "two_week_change_pct": None,
            "week_slope": None,
            "two_week_slope": None,
            "is_week_uptrend": False,
            "is_two_week_uptrend": False,
            "trend_reason": "Not enough recent price history to evaluate 1-2 week trend.",
        }

    week = closes[-5:] if len(closes) >= 5 else closes
    two_week = closes[-10:] if len(closes) >= 10 else closes
    week_change = ((week[-1] / week[0]) - 1.0) * 100 if week[0] else 0.0
    two_week_change = ((two_week[-1] / two_week[0]) - 1.0) * 100 if two_week[0] else 0.0
    week_slope = _slope(week)
    two_week_slope = _slope(two_week)
    is_week_uptrend = week_change > 0 and week_slope > 0
    is_two_week_uptrend = len(two_week) >= 6 and two_week_change > 0 and two_week_slope > 0

    if is_week_uptrend and is_two_week_uptrend:
        label = "1-2W Uptrend"
        signal = "uptrend_confirmed"
        reason = (
            f"Price is rising over both 5d ({week_change:.1f}%) and 10d "
            f"({two_week_change:.1f}%) windows."
        )
    elif is_week_uptrend:
        label = "1W Uptrend"
        signal = "uptrend_1w_only"
        reason = f"Price is rising over the last 5 trading days ({week_change:.1f}%)."
    elif is_two_week_uptrend:
        label = "2W Uptrend"
        signal = "uptrend_2w_only"
        reason = f"Two-week trend is still positive ({two_week_change:.1f}%), but the latest week is mixed."
    elif week_change < 0 and two_week_change < 0:
        label = "1-2W Downtrend"
        signal = "downtrend"
        reason = (
            f"Price is falling over both 5d ({week_change:.1f}%) and 10d "
            f"({two_week_change:.1f}%) windows."
        )
    else:
        label = "Range / Mixed"
        signal = "mixed"
        reason = "Recent 1-2 week price action is mixed rather than a clean trend."

    return {
        "available": True,
        "trend_label": label,
        "trend_signal": signal,
        "week_change_pct": round(week_change, 2),
        "two_week_change_pct": round(two_week_change, 2),
        "week_slope": round(week_slope, 4),
        "two_week_slope": round(two_week_slope, 4),
        "is_week_uptrend": is_week_uptrend,
        "is_two_week_uptrend": is_two_week_uptrend,
        "trend_reason": reason,
    }


def _holding_horizon(holding_days: float) -> str:
    if holding_days >= 365:
        return "long_term"
    if holding_days >= 90:
        return "swing_core"
    return "short_term"


def _position_verdict(
    *,
    base_verdict: str,
    trend: dict[str, Any],
    holding_days: float,
) -> str:
    horizon = _holding_horizon(holding_days)
    if horizon in {"long_term", "swing_core"} and trend.get("available"):
        if trend.get("is_week_uptrend") or trend.get("is_two_week_uptrend"):
            return "HOLD_UPTREND"
        if trend.get("trend_signal") == "downtrend":
            return "HOLD_REVIEW"
    return base_verdict


def _intraday_signal(
    *,
    change_pct: float | None,
    volume: int | None,
    avg_volume: int | None,
    pnl_pct: float,
) -> dict[str, Any]:
    """Classify whether the position has a same-day fast-trade window."""
    cp = float(change_pct or 0.0)
    vol_ratio = (volume / avg_volume) if (volume and avg_volume and avg_volume > 0) else 1.0
    tape_score = min(40.0, max(0.0, cp) * 7.0) + min(35.0, max(0.0, vol_ratio - 1.0) * 18.0)
    risk_penalty = 0.0
    if cp >= 8.0:
        risk_penalty += min(30.0, (cp - 8.0) * 5.0)
    if vol_ratio < 1.1:
        risk_penalty += 12.0
    score = max(0.0, min(100.0, 25.0 + tape_score - risk_penalty))
    predictability = _intraday_predictability(
        change_pct=cp,
        volume_ratio=vol_ratio,
        pnl_pct=pnl_pct,
    )

    if pnl_pct <= -5.0 and cp >= 8.0:
        action = "RELIEF_BOUNCE"
        reason = "Strong bounce, but the position is still below cost; treat it as repair, not a fresh chase."
    elif pnl_pct <= -5.0 and cp <= -2.0:
        action = "CUT_RISK"
        reason = "Position is losing and today's tape is weak; avoid hoping for a bounce."
    elif cp >= 8.0:
        action = "DO_NOT_CHASE"
        reason = "Move is already extended intraday; wait for a reset instead of entering near the peak."
    elif predictability["tradable"] and score >= 62.0:
        action = "SCALP_LONG"
        reason = "Intraday move is in a cleaner tradeable zone with confirmed but not chaotic volume."
    elif cp >= 0.8 and vol_ratio >= 1.25:
        action = "WATCH_TRIGGER"
        reason = predictability["reason"] or "Tape is improving, but it still needs breakout confirmation."
    elif cp <= -3.0 and vol_ratio >= 1.5:
        action = "AVOID_LONG"
        reason = "High-volume downside move is not a clean long setup for quick trading."
    else:
        action = "WAIT"
        reason = "No clear same-day momentum edge yet."

    if action == "SCALP_LONG":
        plan = "High-confidence only: enter pullback/flag reclaim, use tight stop, take partial quickly."
    elif action == "WATCH_TRIGGER":
        plan = "Wait for high-of-day reclaim or volume acceleration before acting."
    elif action == "RELIEF_BOUNCE":
        plan = "Do not add here; use strength to reduce risk or wait for a controlled pullback/reclaim."
    elif action in {"CUT_RISK", "DO_NOT_CHASE", "AVOID_LONG"}:
        plan = "Protect cash; no fresh long entry until the tape resets."
    else:
        plan = "Monitor only."
    return {
        "intraday_score": round(score, 1),
        "intraday_confidence": predictability["confidence"],
        "intraday_action": action,
        "intraday_reason": reason,
        "intraday_plan": plan,
    }


def _intraday_predictability(
    *,
    change_pct: float,
    volume_ratio: float,
    pnl_pct: float,
) -> dict[str, Any]:
    confidence = 0.0
    blockers: list[str] = []

    if 2.0 <= change_pct <= 5.8:
        confidence += 38.0
    elif 0.8 <= change_pct < 2.0:
        confidence += 18.0
        blockers.append("move is still early")
    elif change_pct > 5.8:
        confidence += 12.0
        blockers.append("move is already stretched")
    else:
        blockers.append("momentum is not clean enough")

    if 1.5 <= volume_ratio <= 3.2:
        confidence += 34.0
    elif 1.15 <= volume_ratio < 1.5:
        confidence += 16.0
        blockers.append("volume confirmation is light")
    elif volume_ratio > 3.2:
        confidence += 12.0
        blockers.append("volume is extreme, which lowers predictability")
    else:
        blockers.append("volume does not confirm the move")

    if pnl_pct >= 0:
        confidence += 14.0
    elif pnl_pct > -5.0:
        confidence += 6.0
        blockers.append("position is not yet clearly working")
    else:
        blockers.append("position is still in repair mode")

    confidence = round(max(0.0, min(100.0, confidence)), 1)
    return {
        "confidence": confidence,
        "tradable": confidence >= 70.0 and not blockers,
        "reason": "; ".join(blockers[:2]),
    }


def _position_pnl(
    pos: dict[str, Any],
    *,
    live_price: float | None,
) -> tuple[float, float, float]:
    shares = float(pos.get("shares") or 0)
    avg_cost = float(pos.get("avg_cost") or 0)
    price = live_price if live_price is not None else float(pos.get("current_price") or avg_cost)
    market_value = shares * price
    cost = shares * avg_cost
    pnl_usd = market_value - cost
    pnl_pct = (pnl_usd / cost * 100) if cost else float(pos.get("unrealized_pnl_pct") or 0)
    return market_value, pnl_usd, pnl_pct


class TradingDeskService:
    def __init__(
        self,
        portfolio_service: Any,
        broker_agent: Any,
        price_service: Any | None = None,
        world_model_context_provider: Any | None = None,
    ) -> None:
        self._portfolio = portfolio_service
        self._broker = broker_agent
        self._price_service = price_service
        self._wm_context_provider = world_model_context_provider
        self._ai_feed_cache: tuple[float, list[dict[str, Any]]] | None = None

    # ── Public API ──────────────────────────────────────────────────────────

    def get_portfolio_summary(self) -> dict[str, Any]:
        positions = self.get_live_positions()
        total_value = sum(float(p.get("market_value") or 0) for p in positions)
        total_cost = sum(
            float(p.get("shares") or 0) * float(p.get("avg_cost") or 0)
            for p in positions
        )
        total_pnl = total_value - total_cost
        pnl_pct = (total_pnl / total_cost * 100) if total_cost else 0.0
        balance = self._broker.get_balance() or {}
        cash = float(balance.get("cash_available") or 0)
        return {
            "portfolio_value": round(total_value, 2),
            "portfolio_pnl_pct": round(pnl_pct, 2),
            "pnl_today_pct": round(_avg_change_pct(positions), 2),
            "cash": round(cash, 2),
            "regime": _regime_from_positions(positions) if positions else _regime_from_pnl(pnl_pct),
            "risk_level": _risk_level_from_pnl(pnl_pct),
            "positions_count": len(positions),
        }

    def get_live_positions(
        self,
        world_states: "dict | None" = None,
    ) -> list[dict[str, Any]]:
        raw_positions = self._portfolio.get_portfolio(refresh_prices=False)
        tickers = [str(p["ticker"]) for p in raw_positions if p.get("ticker")]
        price_data = self._fetch_price_data(tickers)
        self._cached_price_data = price_data
        wm_context = self._world_model_context(tickers)
        result = []
        for pos in raw_positions:
            ticker = str(pos.get("ticker") or "")
            pd = price_data.get(ticker, {})
            change_pct = pd.get("change_pct")
            volume = pd.get("volume")
            avg_volume = pd.get("avg_volume")
            live_price = _safe_float(pd.get("price"))
            market_value, pnl_usd, pnl_pct = _position_pnl(pos, live_price=live_price)
            holding_days = float(pos.get("holding_days") or 0)
            trend = self._get_short_term_trend(ticker)
            intraday = _intraday_signal(
                change_pct=change_pct,
                volume=volume,
                avg_volume=avg_volume,
                pnl_pct=pnl_pct,
            )
            base_verdict = _ai_verdict(change_pct, volume, avg_volume)
            row: dict[str, Any] = {
                "ticker": ticker,
                "price": live_price or float(pos.get("current_price") or 0),
                "shares": round(float(pos.get("shares") or 0), 4),
                "avg_cost": round(float(pos.get("avg_cost") or 0), 4),
                "holding_days": int(holding_days),
                "holding_horizon": _holding_horizon(holding_days),
                "market_value": round(market_value, 2),
                "pnl_usd": round(pnl_usd, 2),
                "pnl_pct": round(pnl_pct, 2),
                "volume_status": _volume_status(volume, avg_volume),
                "ai_verdict": _position_verdict(
                    base_verdict=base_verdict,
                    trend=trend,
                    holding_days=holding_days,
                ),
                "base_ai_verdict": base_verdict,
                "change_pct": round(change_pct or 0, 2),
                "volume_ratio": round(volume / avg_volume, 2) if volume and avg_volume else None,
                "short_term_trend": trend,
                "world_model_context": wm_context.get(ticker, {}),
                **intraday,
            }
            # Merge world model mid-layer state if provided
            if world_states and ticker in world_states:
                ws = world_states[ticker]
                row["stage"] = ws.stage.value
                row["dominant_drivers"] = ws.dominant_drivers
                row["conflicting_drivers"] = ws.conflicting_drivers
                row["missing_probes"] = ws.missing_probes
                row["portfolio_role"] = ws.portfolio_role
                row["holding_horizon_wm"] = ws.holding_horizon
                row["price_probe"] = ws.probes.get("price_probe", {})
                row["flow_probe"] = ws.probes.get("flow_probe", {})
                row["expectation_probe"] = ws.probes.get("expectation_probe", {})
                row["macro_probe"] = ws.probes.get("macro_probe", {})
            result.append(row)
        return result

    def _world_model_context(self, tickers: list[str]) -> dict[str, Any]:
        if self._wm_context_provider is None or not tickers:
            return {}
        try:
            return self._wm_context_provider.bulk_context(tickers)
        except Exception as exc:
            return {"_error": {"reason": str(exc)}}

    def get_position_intraday_radar(
        self,
        positions: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Rank current holdings by today-specific actionability."""
        if positions is None:
            positions = self.get_live_positions()
        radar = [_position_to_intraday_candidate(p) for p in positions]
        return sorted(
            radar,
            key=lambda c: (
                _action_priority(str(c.get("action") or "")),
                bool(c.get("event_context")),
                float(c.get("prediction_confidence") or 0),
                float(c.get("score") or 0),
            ),
            reverse=True,
        )

    def compute_alerts(
        self,
        tickers: list[str],
        *,
        price_data: dict[str, dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        if price_data is None:
            cached = getattr(self, "_cached_price_data", None) or {}
            price_data = {
                ticker: cached[ticker]
                for ticker in tickers
                if ticker in cached
            }
            missing = [ticker for ticker in tickers if ticker not in price_data]
            if missing:
                price_data.update(self._fetch_price_data(missing))
        elif not price_data:
            price_data = self._fetch_price_data(tickers)
        alerts: list[dict[str, Any]] = []
        for ticker, pd in price_data.items():
            cp = pd.get("change_pct") or 0.0
            volume = pd.get("volume")
            avg_volume = pd.get("avg_volume")
            signal = _intraday_signal(
                change_pct=cp,
                volume=volume,
                avg_volume=avg_volume,
                pnl_pct=0.0,
            )
            if signal["intraday_action"] in {"SCALP_LONG", "WATCH_TRIGGER", "DO_NOT_CHASE", "AVOID_LONG"}:
                alerts.append({
                    "type": "intraday",
                    "ticker": ticker,
                    "message": f"{ticker} {signal['intraday_action'].replace('_', ' ')} — {signal['intraday_reason']}",
                    "severity": "high" if signal["intraday_action"] in {"DO_NOT_CHASE", "AVOID_LONG"} else "medium",
                })
            if abs(cp) >= 5.0:
                sign = "+" if cp > 0 else ""
                alerts.append({
                    "type": "price",
                    "ticker": ticker,
                    "message": f"{ticker} {sign}{cp:.1f}% — Unusual move",
                    "severity": "high" if abs(cp) >= 10 else "medium",
                })
            if volume and avg_volume and avg_volume > 0:
                ratio = volume / avg_volume
                if ratio >= 3.0:
                    alerts.append({
                        "type": "volume",
                        "ticker": ticker,
                        "message": f"{ticker} volume +{int((ratio - 1) * 100)}% above average",
                        "severity": "medium",
                    })
        return alerts

    def get_ai_feed(
        self,
        positions: list[dict[str, Any]],
        candidates: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Return LLM-generated analyst commentary. Cached for 5 minutes."""
        now = time.time()
        if self._ai_feed_cache and now - self._ai_feed_cache[0] < _AI_FEED_CACHE_TTL:
            return self._ai_feed_cache[1]
        generated_at = datetime.now(timezone.utc)
        feed = _normalize_operator_feed(
            self._generate_ai_feed(positions, candidates or []),
            generated_at=generated_at,
        )
        self._ai_feed_cache = (now, feed)
        return feed

    def invalidate_ai_cache(self) -> None:
        self._ai_feed_cache = None

    def set_world_model_context_provider(self, provider: Any) -> None:
        self._wm_context_provider = provider

    # ── Private ─────────────────────────────────────────────────────────────

    def _fetch_price_data(self, tickers: list[str]) -> dict[str, dict[str, Any]]:
        if not tickers or not self._price_service:
            return {}
        result: dict[str, dict[str, Any]] = {}
        quotes: dict[str, dict[str, Any]] = {}
        batch_fetch = getattr(self._price_service, "get_current_prices", None)
        if callable(batch_fetch):
            try:
                quotes = batch_fetch(tickers)
            except Exception:
                quotes = {}
        for ticker in tickers:
            try:
                quote = quotes.get(ticker) or self._price_service.get_current_price(ticker)
                avg_vol = quote.get("avg_volume_20d")
                if avg_vol is None:
                    avg_vol = self._get_avg_volume(ticker)
                result[ticker] = {
                    "price": quote.get("price"),
                    "change_pct": quote.get("change_pct"),
                    "volume": quote.get("volume"),
                    "avg_volume": avg_vol,
                }
            except Exception:
                result[ticker] = {}
        return result

    def _get_avg_volume(self, ticker: str) -> int | None:
        try:
            import yfinance as yf  # type: ignore[import-untyped]
            info = yf.Ticker(ticker).info
            return int(info.get("averageVolume") or info.get("averageDailyVolume10Day") or 0) or None
        except Exception:
            return None

    def _get_short_term_trend(self, ticker: str) -> dict[str, Any]:
        if not ticker or not self._price_service or not hasattr(self._price_service, "get_price_range"):
            return _trend_snapshot([])
        end = datetime.now(timezone.utc).date()
        start = end - timedelta(days=20)
        try:
            rows = self._price_service.get_price_range(
                ticker,
                start.isoformat(),
                end.isoformat(),
            )
        except Exception:
            return _trend_snapshot([])
        return _trend_snapshot(rows)

    def _generate_ai_feed(
        self,
        positions: list[dict[str, Any]],
        candidates: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        openai_key = os.getenv("OPENAI_API_KEY")
        if not openai_key:
            return _fallback_operator_feed(positions, candidates)
        try:
            from openai import OpenAI  # type: ignore[import-untyped]
            client = OpenAI(api_key=openai_key)
            pos_text = "\n".join(
                f"- {p['ticker']}: price={p.get('price')}, change={p.get('change_pct')}%, "
                f"pnl={p.get('pnl_pct')}%, volume={p.get('volume_status')}, "
                f"action={p.get('intraday_action')}, score={p.get('intraday_score')}, "
                f"confidence={p.get('intraday_confidence')}, plan={p.get('intraday_plan')}"
                for p in positions[:12]
            )
            candidate_text = "\n".join(
                f"- {c['ticker']}: score={c.get('score')}, intraday={c.get('intraday_score')}, "
                f"confidence={c.get('prediction_confidence')}, setup={c.get('intraday_setup')}, "
                f"day={c.get('intraday_change_pct')}%, vol={c.get('intraday_volume_ratio')}x, "
                f"entry={c.get('entry_quality')}, ext={c.get('extension_risk')}, action={c.get('action')}"
                for c in candidates[:8]
            )
            prompt = (
                "You are an intraday operator assistant for a live trading board. "
                "Only discuss current portfolio operations and same-day quick in/out opportunities. "
                f"The current UTC timestamp is {datetime.now(timezone.utc).isoformat(timespec='seconds')}. "
                "Use that timestamp for every entry time; never invent historical dates. "
                "If the US market is closed, frame entries as next regular-session plans, not immediate intraday trades. "
                "Do not write broad market commentary, long-term thesis, or generic encouragement. "
                "Do not expose chain-of-thought; provide concise, evidence-based trading rationale. "
                "Prefer no trade over low-confidence trades. Reject overextended chase entries. "
                "Generate 4-7 detailed operator feed entries, prioritizing holdings first, then the best intraday candidates. "
                'Each entry must be JSON with keys: "type" ("position" or "intraday"), "time", "ticker", '
                '"decision", "summary", "reason", "trigger", "invalidation", "profit_plan", '
                '"time_window", "size_bias", "confidence". '
                "Decision must be an executable label such as HOLD, REDUCE_RISK, WAIT_TRIGGER, SCALP_LONG, DO_NOT_CHASE. "
                "Return a JSON array only. No markdown.\n\n"
                f"Current positions:\n{pos_text or 'none'}\n\n"
                f"Intraday candidates:\n{candidate_text or 'none'}"
            )
            resp = client.chat.completions.create(
                model=_OPENAI_MODEL,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=1400,
                temperature=0.25,
            )
            import json
            text = resp.choices[0].message.content or "[]"
            parsed = json.loads(text)
            return parsed if isinstance(parsed, list) else []
        except Exception:
            return _fallback_operator_feed(positions, candidates)


def _avg_change_pct(positions: list[dict[str, Any]]) -> float:
    if not positions:
        return 0.0
    return sum(float(p.get("change_pct") or 0) for p in positions) / len(positions)


def _safe_float(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _fallback_operator_feed(
    positions: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    feed: list[dict[str, Any]] = []
    ranked_positions = sorted(
        positions,
        key=lambda p: (
            p.get("intraday_action") in {"CUT_RISK", "RELIEF_BOUNCE", "SCALP_LONG", "WATCH_TRIGGER"},
            abs(float(p.get("change_pct") or 0)),
        ),
        reverse=True,
    )
    for p in ranked_positions[:4]:
        action = str(p.get("intraday_action") or "WAIT")
        feed.append({
            "type": "position",
            "time": "now",
            "ticker": p.get("ticker"),
            "decision": action,
            "summary": f"Current holding action: {action.replace('_', ' ')}.",
            "reason": p.get("intraday_reason") or "Position is being evaluated from live tape and P/L.",
            "trigger": _position_trigger(action),
            "invalidation": _position_invalidation(action),
            "profit_plan": "Take partials or reduce risk only when the tape confirms; do not add without trigger.",
            "time_window": "current session only",
            "size_bias": "small / defensive",
            "confidence": p.get("intraday_confidence", p.get("intraday_score", 0)),
        })
    tradable = [
        c for c in candidates
        if float(c.get("prediction_confidence") or 0) >= 60
        and str(c.get("intraday_setup") or "") != "Do not chase"
    ]
    for c in tradable[:3]:
        feed.append({
            "type": "intraday",
            "time": "now",
            "ticker": c.get("ticker"),
            "decision": "WAIT_TRIGGER" if float(c.get("prediction_confidence") or 0) < 78 else "SCALP_LONG",
            "summary": f"{c.get('confidence_label') or 'Tradable watch'} intraday candidate.",
            "reason": c.get("detection_notes") or c.get("action") or "Clean enough to watch for a same-day trigger.",
            "trigger": "Only act on pullback/reclaim or high-of-day reclaim with volume confirmation.",
            "invalidation": "Cancel if volume fades, price loses VWAP, or move becomes extended.",
            "profit_plan": "Target quick partials; no overnight hold.",
            "time_window": "best before late-day liquidity fades",
            "size_bias": "starter only until trigger confirms",
            "confidence": c.get("prediction_confidence", c.get("intraday_score", 0)),
        })
    return feed[:7]


def _normalize_operator_feed(
    feed: list[dict[str, Any]],
    *,
    generated_at: datetime,
) -> list[dict[str, Any]]:
    if generated_at.tzinfo is None:
        generated_at = generated_at.replace(tzinfo=timezone.utc)
    generated_at = generated_at.astimezone(timezone.utc)
    timestamp = generated_at.isoformat(timespec="seconds").replace("+00:00", "Z")
    session_mode = get_market_session(generated_at)
    session_fields = _operator_feed_session_fields(session_mode)
    normalized: list[dict[str, Any]] = []
    for raw in feed[:7]:
        if not isinstance(raw, dict):
            continue
        row = dict(raw)
        original_time = row.get("time")
        if original_time and str(original_time).strip() not in {"now", timestamp}:
            row["original_time"] = str(original_time)
        row["time"] = timestamp
        row["generated_at"] = timestamp
        row.update(session_fields)
        normalized.append(row)
    return normalized


def _operator_feed_session_fields(session_mode: str) -> dict[str, str]:
    if session_mode in {"after_hours", "overnight", "power_hour"}:
        return {
            "session_mode": session_mode,
            "session_verdict": "defer_to_next_open",
            "next_execution_window": "regular_intraday",
            "time_window": "Next regular session after open confirmation",
        }
    if session_mode == "pre_market":
        return {
            "session_mode": session_mode,
            "session_verdict": "wait_for_open_confirmation",
            "next_execution_window": "regular_intraday",
            "time_window": "Regular session after open confirmation",
        }
    if session_mode == "opening_window":
        return {
            "session_mode": session_mode,
            "session_verdict": "wait_first_30min",
            "next_execution_window": "regular_intraday",
            "time_window": "After first 30 minutes confirms direction",
        }
    return {
        "session_mode": session_mode,
        "session_verdict": "executable_if_setup_qualified",
        "next_execution_window": "now",
    }


def _position_to_intraday_candidate(position: dict[str, Any]) -> dict[str, Any]:
    action = str(position.get("intraday_action") or "WAIT")
    confidence = float(position.get("intraday_confidence") or 0)
    score = float(position.get("intraday_score") or 0)
    pnl_pct = float(position.get("pnl_pct") or 0)
    change_pct = float(position.get("change_pct") or 0)
    volume_ratio = float(position.get("volume_ratio") or 0)
    wm = position.get("world_model_context") or {}
    memory = wm.get("memory_signal") or {}
    recent_events = wm.get("recent_events") or []
    event_boost_val, event_context = _event_boost(memory, recent_events)
    score = max(0.0, min(100.0, score + event_boost_val))
    setup, label = _position_setup(action, confidence)
    return {
        "ticker": position.get("ticker"),
        "score": round(score, 1),
        "prediction_confidence": round(confidence, 1),
        "confidence_label": label,
        "intraday_score": round(float(position.get("intraday_score") or 0), 1),
        "intraday_setup": setup,
        "intraday_change_pct": round(change_pct, 2),
        "intraday_volume_ratio": round(volume_ratio, 2) if volume_ratio else None,
        "entry_quality": None,
        "extension_risk": _holding_extension_risk(action, change_pct, pnl_pct),
        "current_price": position.get("price"),
        "market_value": position.get("market_value"),
        "pnl_pct": position.get("pnl_pct"),
        "pnl_usd": position.get("pnl_usd"),
        "shares": position.get("shares"),
        "avg_cost": position.get("avg_cost"),
        "action": _position_action_text(action),
        "why_now": position.get("intraday_reason") or "Current holding requires an intraday operating decision.",
        "setup_rationale": position.get("intraday_reason") or "Live tape and position P/L drive this decision.",
        "entry_trigger": _position_trigger(action),
        "invalidation": _position_invalidation(action),
        "profit_plan": _position_profit_plan(action),
        "time_window": "current session only",
        "size_bias": _position_size_bias(action),
        "risk": _position_risk_label(action, confidence),
        "event_context": event_context,
        "event_signal": _event_signal_label(event_context),
    }


def _position_setup(action: str, confidence: float) -> tuple[str, str]:
    if action == "SCALP_LONG":
        return "Scalp ready", "High confidence" if confidence >= 78 else "Tradable watch"
    if action == "WATCH_TRIGGER":
        return "Trigger watch", "Needs trigger"
    if action == "RELIEF_BOUNCE":
        return "Relief bounce", "Risk repair"
    if action in {"CUT_RISK", "AVOID_LONG"}:
        return "Reduce risk", "Defensive"
    if action == "DO_NOT_CHASE":
        return "Do not chase", "Low confidence"
    return "Hold / wait", "No clean trade"


def _action_priority(action: str) -> int:
    return {
        "CUT_RISK": 6,
        "RELIEF_BOUNCE": 5,
        "SCALP_LONG": 4,
        "WATCH_TRIGGER": 3,
        "AVOID_LONG": 2,
        "DO_NOT_CHASE": 1,
        "WAIT": 0,
    }.get(action, 0)


def _holding_extension_risk(action: str, change_pct: float, pnl_pct: float) -> float:
    if action == "DO_NOT_CHASE":
        return 85.0
    if action == "RELIEF_BOUNCE":
        return 70.0
    if change_pct >= 8.0:
        return 75.0
    if pnl_pct < -5.0:
        return 55.0
    return round(max(0.0, min(100.0, abs(change_pct) * 8.0)), 1)


def _position_action_text(action: str) -> str:
    return {
        "SCALP_LONG": "Only scalp if trigger confirms; do not average blindly.",
        "WATCH_TRIGGER": "Watch for reclaim trigger before acting.",
        "RELIEF_BOUNCE": "Use bounce to repair risk; do not add into strength.",
        "CUT_RISK": "Reduce risk if weakness continues.",
        "AVOID_LONG": "Avoid fresh long until downside tape stabilizes.",
        "DO_NOT_CHASE": "Do not chase this move.",
        "WAIT": "No clean intraday action yet.",
    }.get(action, "No clean intraday action yet.")


def _position_profit_plan(action: str) -> str:
    if action == "SCALP_LONG":
        return "Take partials quickly into strength; keep no overnight scalp add."
    if action == "RELIEF_BOUNCE":
        return "Use strength to reduce loss exposure or wait for controlled reclaim."
    if action in {"CUT_RISK", "AVOID_LONG"}:
        return "Prioritize capital protection over profit target."
    return "No profit plan until a valid trigger appears."


def _position_size_bias(action: str) -> str:
    if action == "SCALP_LONG":
        return "small starter only"
    if action in {"CUT_RISK", "RELIEF_BOUNCE", "AVOID_LONG", "DO_NOT_CHASE"}:
        return "defensive / no add"
    return "no new size"


def _position_risk_label(action: str, confidence: float) -> str:
    if action in {"CUT_RISK", "AVOID_LONG", "DO_NOT_CHASE"}:
        return "High"
    if action == "RELIEF_BOUNCE" or confidence < 55:
        return "Medium"
    return "Low"


def _position_trigger(action: str) -> str:
    if action == "SCALP_LONG":
        return "Enter only on pullback/flag reclaim with volume still confirming."
    if action == "WATCH_TRIGGER":
        return "Wait for high-of-day reclaim or VWAP reclaim before acting."
    if action == "RELIEF_BOUNCE":
        return "Use strength only after it holds; no add while still below cost."
    if action == "CUT_RISK":
        return "Reduce if weakness continues or bounce attempt fails."
    return "No action until a cleaner intraday trigger appears."


def _position_invalidation(action: str) -> str:
    if action in {"SCALP_LONG", "WATCH_TRIGGER"}:
        return "Invalid if price loses VWAP/support or volume dries up."
    if action == "RELIEF_BOUNCE":
        return "Invalid if bounce stalls below resistance or volume fades."
    if action == "CUT_RISK":
        return "Invalid only if price reclaims VWAP with strong volume."
    return "Invalid if the tape turns into a high-confidence setup."


_EVENT_TYPES_THAT_MATTER = frozenset(
    {"earnings", "analyst_rating", "analyst_price_target", "sympathy_move"}
)


def _event_boost(
    memory: dict[str, Any],
    recent_events: list[dict[str, Any]],
) -> tuple[float, dict[str, Any] | None]:
    if memory.get("stance") != "use_recent_events" or not recent_events:
        return 0.0, None
    ev = next((row for row in recent_events if _is_persisted_interpreted_event(row)), None)
    if ev is None:
        return 0.0, None
    if str(ev.get("event_type") or "") not in _EVENT_TYPES_THAT_MATTER:
        return 0.0, None
    direction = str(ev.get("direction") or "neutral")
    boost = 15.0 if direction == "bullish" else (-10.0 if direction == "bearish" else 0.0)
    ctx: dict[str, Any] = {
        "event_id": ev.get("id"),
        "event_type": ev.get("event_type"),
        "direction": direction,
        "money_type": ev.get("money_type"),
        "time_horizon": ev.get("time_horizon"),
    }
    return boost, ctx


def _is_persisted_interpreted_event(event: dict[str, Any]) -> bool:
    return bool(event.get("id") and event.get("as_of") and event.get("affected_tickers"))


def _event_signal_label(event_context: dict[str, Any] | None) -> str | None:
    if not event_context:
        return None
    etype = str(event_context.get("event_type") or "")
    direction = str(event_context.get("direction") or "")
    if etype in {"earnings", "earnings_report", "earnings_guidance"}:
        return "EARNINGS_CATALYST" if direction == "bullish" else "EARNINGS_RISK"
    if etype in {"analyst_rating", "analyst_price_target"}:
        return "ANALYST_UPGRADE" if direction == "bullish" else "ANALYST_DOWNGRADE"
    if etype == "sympathy_move":
        return "SYMPATHY_MOVE"
    return None
