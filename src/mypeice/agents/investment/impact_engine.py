"""Impact Engine — score events and apply portfolio rules to produce actions.

Design principle (per proposal):
  Python decides numbers and constraints.
  LLM only writes final language.

Score formula (0–100):
  type_weight         (5–30)  from EVENT_TYPE_WEIGHT
  + direction_bonus   (0–20)  bullish or bearish adds points
  + source_quality    (0–15)  yfinance/earnings > major RSS > generic RSS
  + portfolio_relevance (0–15) primary ticker in portfolio
  + recency_score     (0–10)  published today
  - uncertainty_penalty (0–10) low confidence

Action rules (from proposal):
  BUY hint     : bullish + score>60 + ticker underweight
  WAIT         : bullish + score>60 + ticker overweight OR earnings within 3d
  TRIM hint    : bearish + score>70 + ticker overweight
  SET ALERT    : score>50 + bearish/neutral, no immediate action
  MONITOR      : score ≤50 or neutral
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.event_classifier import EVENT_TYPE_WEIGHT

# ── Portfolio target weights (mirrors config.py) ───────────────────────────────
_STRATEGIC_TARGETS: dict[str, float] = {
    "QQQ": 0.40,
    "NVDA": 0.25,
    "MSFT": 0.20,
    "GOOGL": 0.15,
}

_OVERWEIGHT_THRESHOLD = 1.15   # 15% above target = overweight
_UNDERWEIGHT_THRESHOLD = 0.85  # 15% below target = underweight
_EARNINGS_WINDOW_DAYS = 3      # days before/after earnings = caution window


class ImpactEngine:
    def score_and_act(
        self,
        classified_events: list[dict[str, Any]],
        portfolio_summary: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Score each event and attach per-ticker recommended_action.

        Args:
            classified_events: output of EventClassifier.classify_many()
            portfolio_summary: output of PortfolioService.get_portfolio_summary()
                               (optional — enables portfolio-rule-based actions)

        Returns list of enriched event dicts, sorted by impact_score descending.
        """
        position_map = _build_position_map(portfolio_summary)
        results: list[dict[str, Any]] = []
        for ev in classified_events:
            scored = self._score_event(ev)
            scored["ticker_impacts"] = self._build_ticker_impacts(
                scored, position_map
            )
            results.append(scored)

        # Sort: highest score first, then newest
        results.sort(key=lambda e: (e["impact_score"], e.get("published_at") or ""), reverse=True)
        return results

    # ── Scoring ────────────────────────────────────────────────────────────────

    @staticmethod
    def _score_event(ev: dict[str, Any]) -> dict[str, Any]:
        ev = dict(ev)  # shallow copy

        type_weight = EVENT_TYPE_WEIGHT.get(ev.get("event_type", "general_news"), 5)

        direction_bonus = 0
        if ev.get("direction") in ("bullish", "bearish"):
            direction_bonus = 20

        source = ev.get("collection_source", "")
        source_quality = 15 if source == "earnings_calendar" else (
            10 if source == "ticker_rss" else 5
        )

        in_portfolio = bool(
            ev.get("primary_ticker") and
            ev.get("primary_ticker") in ("QQQ", "NVDA", "MSFT", "GOOGL")
        )
        portfolio_relevance = 15 if in_portfolio else (
            8 if ev.get("affected_tickers") else 0
        )

        recency = 0
        published = ev.get("published_at")
        if published:
            try:
                pub_dt = datetime.fromisoformat(published.replace("Z", "+00:00"))
                hours_ago = (datetime.now(timezone.utc) - pub_dt).total_seconds() / 3600
                if hours_ago <= 12:
                    recency = 10
                elif hours_ago <= 24:
                    recency = 6
                elif hours_ago <= 48:
                    recency = 3
            except Exception:
                pass

        uncertainty_penalty = 10 if ev.get("confidence") == "low" else (
            5 if ev.get("confidence") == "medium" else 0
        )

        raw_score = (
            type_weight
            + direction_bonus
            + source_quality
            + portfolio_relevance
            + recency
            - uncertainty_penalty
        )
        ev["impact_score"] = max(0, min(100, raw_score))
        ev["impact_label"] = _impact_label(ev["impact_score"])
        return ev

    # ── Ticker-level action mapping ────────────────────────────────────────────

    def _build_ticker_impacts(
        self,
        ev: dict[str, Any],
        position_map: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """For each affected ticker, determine recommended_action via portfolio rules."""
        impacts: list[dict[str, Any]] = []
        affected = ev.get("affected_tickers") or []
        if not affected:
            return impacts

        score = ev["impact_score"]
        direction = ev.get("direction", "neutral")
        event_type = ev.get("event_type", "general_news")
        in_earnings_window = ev.get("collection_source") == "earnings_calendar" or (
            abs(ev.get("earnings_days_delta", 999)) <= _EARNINGS_WINDOW_DAYS
        )

        for ticker in affected:
            pos = position_map.get(ticker, {})
            weight_ratio = pos.get("weight_ratio")   # actual / target
            action, reason = _apply_portfolio_rules(
                ticker=ticker,
                score=score,
                direction=direction,
                event_type=event_type,
                weight_ratio=weight_ratio,
                in_earnings_window=in_earnings_window,
            )
            impacts.append({
                "ticker": ticker,
                "direction": direction,
                "impact_score": score,
                "recommended_action": action,
                "reason": reason,
                "portfolio_relevance": "high" if ticker == ev.get("primary_ticker") else "medium",
            })
        return impacts


# ── Portfolio rules ────────────────────────────────────────────────────────────

def _apply_portfolio_rules(
    *,
    ticker: str,
    score: int,
    direction: str,
    event_type: str,
    weight_ratio: float | None,
    in_earnings_window: bool,
) -> tuple[str, str]:
    """Return (action, reason) for a ticker-event pair.

    Actions: buy | wait | set_alert | trim | monitor
    """
    # No position data → conservative default
    if weight_ratio is None:
        if score >= 60 and direction == "bearish":
            return "set_alert", "High-impact bearish signal. No position data; set alert."
        return "monitor", "No portfolio position data available."

    is_overweight = weight_ratio > _OVERWEIGHT_THRESHOLD
    is_underweight = weight_ratio < _UNDERWEIGHT_THRESHOLD

    # Earnings window: always wait, never trade
    if in_earnings_window and event_type == "earnings":
        return (
            "wait",
            f"Earnings window for {ticker}. "
            "Avoid opening/closing positions until results are digested.",
        )

    # Bearish + high score
    if direction == "bearish" and score >= 70:
        if is_overweight:
            return (
                "set_alert",
                f"{ticker} is overweight and facing a high-impact bearish event. "
                "Consider a stop-loss alert or trimming if this confirms.",
            )
        return (
            "set_alert",
            f"High-impact bearish signal for {ticker}. "
            "Hold position and set a price alert to limit downside.",
        )

    if direction == "bearish" and score >= 50:
        return "monitor", f"Medium bearish signal for {ticker}. Watch for follow-through."

    # Bullish + high score
    if direction == "bullish" and score >= 60:
        if in_earnings_window:
            return (
                "wait",
                f"Bullish signal on {ticker} but earnings window is active. "
                "Wait for earnings confirmation before adding.",
            )
        if is_overweight:
            return (
                "wait",
                f"{ticker} is already above target weight. "
                "Do not chase; wait for a pullback or rebalance first.",
            )
        if is_underweight:
            return (
                "buy",
                f"Bullish signal + {ticker} is underweight. "
                "This is a valid entry opportunity if budget allows.",
            )
        return (
            "wait",
            f"Bullish signal on {ticker} but position is near target weight. "
            "Hold; re-evaluate if score stays above 60 for 2+ days.",
        )

    # Macro events: always cautious
    if event_type in ("macro_rates", "macro_inflation", "macro_jobs") and score >= 50:
        return (
            "wait",
            "Macro data release this week. "
            "Avoid deploying new cash until the market digests the data.",
        )

    # Regulation: set alert regardless of direction
    if event_type == "regulation" and score >= 50:
        return (
            "set_alert",
            f"Regulatory event affecting {ticker}. "
            "Set an alert to track material developments.",
        )

    return "monitor", f"Low-impact or neutral event for {ticker}. No action required."


# ── Helpers ────────────────────────────────────────────────────────────────────

def _build_position_map(
    portfolio_summary: dict[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    """Build {ticker: {weight_ratio, current_value, pnl_pct}} from portfolio summary."""
    if not portfolio_summary:
        return {}
    total_value = float(portfolio_summary.get("total_value") or 0)
    if total_value <= 0:
        return {}

    result: dict[str, dict[str, Any]] = {}
    for pos in portfolio_summary.get("positions", []):
        ticker = pos.get("ticker", "")
        current_value = float(pos.get("current_value") or 0)
        actual_weight = current_value / total_value
        target_weight = _STRATEGIC_TARGETS.get(ticker, 0.10)
        weight_ratio = (actual_weight / target_weight) if target_weight > 0 else 1.0
        result[ticker] = {
            "actual_weight": round(actual_weight, 4),
            "target_weight": target_weight,
            "weight_ratio": round(weight_ratio, 3),
            "current_value": current_value,
            "pnl_pct": pos.get("pnl_pct"),
        }
    return result


def _impact_label(score: int) -> str:
    if score >= 81:
        return "urgent"
    if score >= 61:
        return "important"
    if score >= 31:
        return "watch"
    return "low"
