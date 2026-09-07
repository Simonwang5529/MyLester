"""Trade Plan Generator.

Produces entry/add/stop/target zones from current price and 52-week high.

Defaults:
  entry  = current * [0.95, 1.00]   (5% dip buy zone)
  add    = 52w_high * 1.02          (breakout confirmation add)
  stop   = current * 0.85           (15% stop loss)
  target = current * 1.40           (40% upside target)
"""
from __future__ import annotations


class TradePlanGenerator:
    def generate(
        self,
        ticker: str,
        current_price: float,
        week52_high: float,
        entry_dip_pct: float = 0.05,
        stop_pct: float = 0.15,
        target_pct: float = 0.40,
        breakout_pct: float = 0.02,
    ) -> dict[str, object]:
        entry_high = round(current_price, 2)
        entry_low = round(current_price * (1 - entry_dip_pct), 2)
        stop_loss = round(current_price * (1 - stop_pct), 2)
        target = round(current_price * (1 + target_pct), 2)
        add_zone = round(week52_high * (1 + breakout_pct), 2)

        risk = current_price - stop_loss
        reward = target - current_price
        risk_reward = round(reward / risk, 1) if risk > 0 else 0.0

        return {
            "ticker": ticker,
            "current_price": round(current_price, 2),
            "entry_zone_low": entry_low,
            "entry_zone_high": entry_high,
            "entry_zone_label": f"{entry_low}–{entry_high}",
            "add_zone": add_zone,
            "add_zone_label": f"{add_zone} breakout",
            "stop_loss": stop_loss,
            "target": target,
            "risk_reward": risk_reward,
        }

    def generate_intraday(
        self,
        ticker: str,
        current_price: float,
        change_pct: float = 0.0,
        volume_ratio: float = 1.0,
        day_high: float | None = None,
        day_low: float | None = None,
    ) -> dict[str, object]:
        """Generate a same-day quick-trade plan with tight invalidation."""
        volatility_hint = abs(change_pct) / 100
        stop_pct = min(0.025, max(0.009, volatility_hint * 0.28))
        target1_pct = min(0.035, max(0.012, stop_pct * 1.35))
        target2_pct = min(0.06, max(0.022, stop_pct * 2.2))
        pullback_pct = 0.004 if volume_ratio >= 1.5 else 0.007

        entry_low = round(current_price * (1 - pullback_pct), 2)
        entry_high = round(current_price * (1 + 0.0015), 2)
        stop_loss = round(entry_low * (1 - stop_pct), 2)
        target1 = round(current_price * (1 + target1_pct), 2)
        target2 = round(current_price * (1 + target2_pct), 2)
        breakout_trigger = round((day_high or current_price) * 1.002, 2)

        risk = current_price - stop_loss
        reward = target1 - current_price
        risk_reward = round(reward / risk, 1) if risk > 0 else 0.0

        if change_pct >= 8.0:
            action = "DO_NOT_CHASE"
            setup = "Extended intraday move"
            notes = "Wait for a pullback/base; entering near the peak has poor asymmetry."
        elif change_pct >= 2.0 and volume_ratio >= 1.5:
            action = "SCALP_LONG"
            setup = "Momentum scalp"
            notes = "Use a pullback/reclaim entry, scale at target 1, and exit the rest before close."
        elif change_pct >= 0.8 and volume_ratio >= 1.25:
            action = "WATCH_TRIGGER"
            setup = "Trigger watch"
            notes = "Only act if price reclaims high-of-day with volume acceleration."
        else:
            action = "WAIT"
            setup = "No clean intraday edge"
            notes = "Keep it on watch; forcing a trade is lower quality than waiting."

        return {
            "ticker": ticker,
            "trade_style": "intraday",
            "current_price": round(current_price, 2),
            "change_pct": round(change_pct, 2),
            "volume_ratio": round(volume_ratio, 2),
            "day_low": round(day_low, 2) if day_low else None,
            "day_high": round(day_high, 2) if day_high else None,
            "action": action,
            "setup": setup,
            "entry_zone_low": entry_low,
            "entry_zone_high": entry_high,
            "entry_zone_label": f"{entry_low}-{entry_high} pullback/reclaim",
            "breakout_trigger": breakout_trigger,
            "add_zone": breakout_trigger,
            "add_zone_label": f"{breakout_trigger} high-of-day reclaim",
            "stop_loss": stop_loss,
            "target": target1,
            "target_1": target1,
            "target_2": target2,
            "time_stop_minutes": 45,
            "max_hold": "same day only",
            "no_overnight": True,
            "risk_reward": risk_reward,
            "notes": notes,
        }
