"""Exit plan generator — deterministic-first, LLM-second.

For each buy candidate, precomputes three stop-loss levels (ATR-based,
swing-low-based, percentage-based) and asks the LLM to choose among
them. The LLM never invents prices — it only selects a stop_basis key.
Targets are R-multiple based (1.5R and 2.5R) capped to pct bands.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import date, timedelta
from typing import Any
from uuid import uuid4

from mypeice.agents.investment.config import ACCOUNT_RISK_PCT, RiskProfile

logger = logging.getLogger(__name__)

_ANTHROPIC_MODEL = "claude-haiku-4-5-20251001"
_OPENAI_MODEL = os.getenv("OPENAI_BACKGROUND_MODEL", "gpt-4.1-mini")


# ── LLM helpers (self-contained, not imported from ai_synthesis) ──────────────

def _client():
    try:
        import anthropic
        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            return None
        return "anthropic", anthropic.Anthropic(api_key=api_key)
    except ImportError:
        return None


def _call(system: str, user: str, max_tokens: int = 512) -> str | None:
    """Call Anthropic/OpenAI and return raw text, or None if unavailable."""
    client_info = _client()
    try:
        if client_info is not None:
            provider, client = client_info
            if provider == "anthropic":
                msg = client.messages.create(
                    model=_ANTHROPIC_MODEL,
                    max_tokens=max_tokens,
                    messages=[{"role": "user", "content": user}],
                    system=system,
                )
                return msg.content[0].text.strip()
        openai_key = os.getenv("OPENAI_API_KEY")
        if not openai_key:
            return None
        from openai import OpenAI

        openai_client = OpenAI(api_key=openai_key)
        response = openai_client.chat.completions.create(
            model=_OPENAI_MODEL,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
        )
        return (response.choices[0].message.content or "").strip()
    except Exception:
        return None


def _llm_provider() -> str:
    if os.getenv("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.getenv("OPENAI_API_KEY"):
        return "openai"
    return "fallback"


# ── Price data helpers ────────────────────────────────────────────────────────

def _fetch_price_rows(ticker: str, price_service: Any | None = None) -> list[dict]:
    """Fetch last 20 trading days of OHLCV data via PriceService."""
    try:
        from mypeice.agents.investment.prices import PriceService

        svc = price_service or PriceService()
        end = date.today()
        start = end - timedelta(days=40)  # extra buffer for weekends/holidays
        rows = svc.get_price_range(ticker, start.isoformat(), end.isoformat())
        return rows[-20:] if rows else []
    except Exception as exc:
        logger.warning("ExitPlanService: price fetch failed for %s: %s", ticker, exc)
        return []


def _compute_price_metrics(price_rows: list[dict]) -> tuple[float, float]:
    """Return (swing_low, atr_14) from up to 20 OHLCV rows.

    swing_low = min of all low values in rows
    atr_14    = mean of |high - low| over last 14 rows (simple ATR approximation)
    """
    if not price_rows:
        return 0.0, 0.0
    lows = [float(r["low"]) for r in price_rows]
    swing_low = min(lows)
    last_14 = price_rows[-14:] if len(price_rows) >= 14 else price_rows
    atr_14 = sum(float(r["high"]) - float(r["low"]) for r in last_14) / len(last_14)
    return swing_low, atr_14


# ── Core computation ──────────────────────────────────────────────────────────

def _compute_candidates(
    entry_zone: float,
    atr_14: float,
    swing_low: float,
    risk_profile: RiskProfile,
) -> dict[str, float]:
    """Return candidate stop dict {atr, swing_low, pct_fallback}, capped at -20%."""
    # RiskProfile.stop_loss_pct is None when no stop is configured; 15% is a safe default
    stop_loss_pct = risk_profile.stop_loss_pct if risk_profile.stop_loss_pct is not None else 0.15
    atr_stop   = entry_zone - 2.0 * atr_14
    swing_stop = swing_low * 0.98
    pct_stop   = entry_zone * (1.0 - stop_loss_pct)

    min_allowed = entry_zone * 0.80
    atr_stop   = max(atr_stop,   min_allowed)
    swing_stop = max(swing_stop, min_allowed)
    pct_stop   = max(pct_stop,   min_allowed)

    return {"atr": atr_stop, "swing_low": swing_stop, "pct_fallback": pct_stop}


def _stop_preference(entry_status: str, candidates: dict[str, float]) -> str:
    if entry_status == "buy_pullback":
        return "swing_low"
    # buy_now: prefer atr if it gives more room (lower price = larger distance)
    return "atr" if candidates["atr"] < candidates["swing_low"] else "swing_low"


def _fallback_stop(candidates: dict[str, float]) -> tuple[str, float]:
    """Return (stop_basis, initial_stop) without LLM."""
    atr_or_swing = max(candidates["atr"], candidates["swing_low"])
    atr_swing_basis = "atr" if candidates["atr"] >= candidates["swing_low"] else "swing_low"
    initial_stop = max(atr_or_swing, candidates["pct_fallback"])
    basis = "pct_fallback" if candidates["pct_fallback"] > atr_or_swing else atr_swing_basis
    return basis, initial_stop


def _size_position(
    entry_zone: float,
    initial_stop: float,
    account_value: float,
    account_risk_pct: float,
) -> tuple[float, float, int, float]:
    """Return (risk_per_share, max_loss_dollars, position_size_shares, position_size_dollars)."""
    risk_per_share = entry_zone - initial_stop
    max_loss_dollars = account_value * account_risk_pct
    position_size_shares = int(max_loss_dollars // risk_per_share) if risk_per_share > 0 else 0
    position_size_dollars = position_size_shares * entry_zone
    return risk_per_share, max_loss_dollars, position_size_shares, position_size_dollars


def _compute_targets(entry_zone: float, risk_per_share: float) -> tuple[float, float]:
    """Return (tp1, tp2) clamped to band."""
    tp1 = entry_zone + 1.5 * risk_per_share
    tp2 = entry_zone + 2.5 * risk_per_share
    tp1 = max(entry_zone * 1.10, min(entry_zone * 1.18, tp1))
    tp2 = max(entry_zone * 1.18, min(entry_zone * 1.30, tp2))
    return tp1, tp2


# ── Public standalone function ────────────────────────────────────────────────

def build_fallback_exit_plan(
    ticker: str,
    entry_zone: float,
    atr_14: float,
    swing_low: float,
    risk_profile: RiskProfile,
    account_value: float,
    account_risk_pct: float = ACCOUNT_RISK_PCT,
    entry_status: str = "buy_now",
) -> dict[str, Any]:
    """Build a complete exit plan without LLM, using deterministic fallback logic."""
    candidates = _compute_candidates(entry_zone, atr_14, swing_low, risk_profile)
    stop_basis, initial_stop = _fallback_stop(candidates)

    stop_distance_pct = (entry_zone - initial_stop) / entry_zone if entry_zone > 0 else 0.0
    if stop_distance_pct < 0.06:
        logger.warning(
            "%s: stop distance %.1f%% is below minimum 6%% threshold",
            ticker, stop_distance_pct * 100,
        )

    risk_per_share, max_loss_dollars, position_size_shares, position_size_dollars = (
        _size_position(entry_zone, initial_stop, account_value, account_risk_pct)
    )
    tp1, tp2 = _compute_targets(entry_zone, risk_per_share)
    max_holding_days = 15 if entry_status == "buy_now" else 20

    return {
        "id": str(uuid4()),
        "ticker": ticker,
        "entry_status": entry_status,
        "entry_zone": round(entry_zone, 2),
        "candidate_stops": {
            "atr": round(candidates["atr"], 2),
            "swing_low": round(candidates["swing_low"], 2),
            "pct_fallback": round(candidates["pct_fallback"], 2),
        },
        "initial_stop": round(initial_stop, 2),
        "stop_basis": stop_basis,
        "stop_distance_pct": round(stop_distance_pct, 4),
        "risk_per_share": round(risk_per_share, 2),
        "account_risk_pct": account_risk_pct,
        "max_loss_dollars": round(max_loss_dollars, 2),
        "position_size_shares": position_size_shares,
        "position_size_dollars": round(position_size_dollars, 2),
        "take_profit_1": round(tp1, 2),
        "take_profit_1_basis": "1.5R",
        "take_profit_2": round(tp2, 2),
        "take_profit_2_basis": "2.5R",
        "trailing_stop": {
            "activation": {"type": "profit_pct", "value": 0.15},
            "rule": {"type": "close_below_ema", "ema_days": 10},
        },
        "max_holding_days": max_holding_days,
        "rationale": "Fallback: deterministic stop selection without LLM.",
        "generated_by": "fallback",
    }


# ── Service class ─────────────────────────────────────────────────────────────

class ExitPlanService:
    """Generates exit plans via deterministic pre-computation + LLM stop selection."""

    def generate(
        self,
        ticker: str,
        entry_status: str,
        entry_zone: float,
        risk_profile: RiskProfile,
        account_value: float,
        account_risk_pct: float = ACCOUNT_RISK_PCT,
        price_rows: list[dict] | None = None,
        news_headlines: list[str] | None = None,
        momentum_1m: float | None = None,
        momentum_3m: float | None = None,
    ) -> dict[str, Any]:
        """Generate a complete exit plan. Returns the plan dict."""
        # 1. Price data
        if price_rows is None:
            price_rows = _fetch_price_rows(ticker)

        swing_low, atr_14 = _compute_price_metrics(price_rows)

        # 2. Candidate stops
        candidates = _compute_candidates(entry_zone, atr_14, swing_low, risk_profile)
        preference = _stop_preference(entry_status, candidates)

        # 3. LLM stop selection
        stop_basis, rationale, max_holding_days, generated_by = self._ask_llm(
            ticker=ticker,
            entry_zone=entry_zone,
            entry_status=entry_status,
            atr_14=atr_14,
            candidates=candidates,
            preference=preference,
            momentum_1m=momentum_1m,
            momentum_3m=momentum_3m,
            news_headlines=news_headlines or [],
        )

        initial_stop = candidates[stop_basis]

        stop_distance_pct = (entry_zone - initial_stop) / entry_zone if entry_zone > 0 else 0.0
        if stop_distance_pct < 0.06:
            logger.warning(
                "%s: stop distance %.1f%% is below minimum 6%% threshold",
                ticker, stop_distance_pct * 100,
            )

        risk_per_share, max_loss_dollars, position_size_shares, position_size_dollars = (
            _size_position(entry_zone, initial_stop, account_value, account_risk_pct)
        )
        tp1, tp2 = _compute_targets(entry_zone, risk_per_share)

        return {
            "id": str(uuid4()),
            "ticker": ticker,
            "entry_status": entry_status,
            "entry_zone": round(entry_zone, 2),
            "candidate_stops": {
                "atr": round(candidates["atr"], 2),
                "swing_low": round(candidates["swing_low"], 2),
                "pct_fallback": round(candidates["pct_fallback"], 2),
            },
            "initial_stop": round(initial_stop, 2),
            "stop_basis": stop_basis,
            "stop_distance_pct": round(stop_distance_pct, 4),
            "risk_per_share": round(risk_per_share, 2),
            "account_risk_pct": account_risk_pct,
            "max_loss_dollars": round(max_loss_dollars, 2),
            "position_size_shares": position_size_shares,
            "position_size_dollars": round(position_size_dollars, 2),
            "take_profit_1": round(tp1, 2),
            "take_profit_1_basis": "1.5R",
            "take_profit_2": round(tp2, 2),
            "take_profit_2_basis": "2.5R",
            "trailing_stop": {
                "activation": {"type": "profit_pct", "value": 0.15},
                "rule": {"type": "close_below_ema", "ema_days": 10},
            },
            "max_holding_days": max_holding_days,
            "rationale": rationale,
            "generated_by": generated_by,
        }

    # ── Private ───────────────────────────────────────────────────────────────

    def _ask_llm(
        self,
        ticker: str,
        entry_zone: float,
        entry_status: str,
        atr_14: float,
        candidates: dict[str, float],
        preference: str,
        momentum_1m: float | None,
        momentum_3m: float | None,
        news_headlines: list[str],
    ) -> tuple[str, str, int, str]:
        """Return (stop_basis, rationale, max_holding_days, generated_by)."""
        atr_stop   = candidates["atr"]
        swing_stop = candidates["swing_low"]
        pct_stop   = candidates["pct_fallback"]

        atr_pct   = (entry_zone - atr_stop)   / entry_zone
        swing_pct = (entry_zone - swing_stop)  / entry_zone
        pct_pct   = (entry_zone - pct_stop)    / entry_zone

        m1 = momentum_1m if momentum_1m is not None else 0.0
        m3 = momentum_3m if momentum_3m is not None else 0.0
        top_3 = news_headlines[:3] if news_headlines else []

        system = (
            "You are a trading risk manager. Given price data and candidate stop levels, "
            "select the most appropriate stop_basis and write a one-sentence rationale. "
            "Output JSON only."
        )
        user = (
            f"Ticker: {ticker}\n"
            f"Entry zone: ${entry_zone:.2f}\n"
            f"Entry status: {entry_status}\n"
            f"ATR(14): ${atr_14:.2f}\n"
            f"Momentum 1m/3m: {m1:.1%} / {m3:.1%}\n"
            f"Candidate stops:\n"
            f"  atr_stop:    ${atr_stop:.2f} (distance: {atr_pct:.1%})\n"
            f"  swing_stop:  ${swing_stop:.2f} (distance: {swing_pct:.1%})\n"
            f"  pct_fallback: ${pct_stop:.2f} (distance: {pct_pct:.1%})\n"
            f"Preferred basis: {preference}\n"
            f"Recent headlines: {top_3}\n\n"
            'Return JSON:\n'
            '{{"stop_basis": "atr"|"swing_low"|"pct_fallback", '
            '"rationale": "one sentence", "max_holding_days": <int 10-30>}}'
        )

        raw = _call(system, user, max_tokens=300)
        if raw:
            try:
                # Strip markdown code fences if present
                cleaned = raw.strip()
                if cleaned.startswith("```"):
                    cleaned = "\n".join(cleaned.split("\n")[1:])
                    cleaned = cleaned.rsplit("```", 1)[0].strip()
                data = json.loads(cleaned)
                basis = data.get("stop_basis", "")
                if basis not in candidates:
                    raise ValueError(f"Unknown stop_basis: {basis!r}")
                rationale = str(data.get("rationale", "LLM-selected stop."))
                mhd = int(data.get("max_holding_days", 15 if entry_status == "buy_now" else 20))
                mhd = max(10, min(30, mhd))
                return basis, rationale, mhd, _llm_provider()
            except Exception as exc:
                logger.warning("exit_plan LLM parse error (%s); using fallback", exc)

        # Fallback
        fb_basis, fb_stop = _fallback_stop(candidates)
        mhd = 15 if entry_status == "buy_now" else 20
        return fb_basis, "Fallback: deterministic stop selection without LLM.", mhd, "fallback"


# ── No-op service ─────────────────────────────────────────────────────────────

class NoOpExitPlanService:
    """Drop-in replacement that always returns an empty dict. Used as default."""

    def generate(self, ticker: str, **kwargs: Any) -> dict[str, Any]:
        return {}
