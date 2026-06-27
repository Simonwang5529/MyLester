# src/mypeice/agents/investment/interpreters/trend_interpreter.py
from __future__ import annotations

from mypeice.agents.investment.state_models import ProbeSnapshot

TrendState = str  # "uptrend_confirmed" | "early_breakout" | "extension" | "failed_breakout" | "range" | "downtrend" | "unknown"


class TrendInterpreter:
    def interpret(
        self,
        price_snap: ProbeSnapshot,
        flow_snap: ProbeSnapshot | None = None,
    ) -> TrendState:
        if not price_snap.available:
            return "unknown"

        p = price_snap.data
        f = flow_snap.data if (flow_snap and flow_snap.available) else {}

        above_20 = p.get("above_20dma", False)
        above_50 = p.get("above_50dma", False)
        ret_20d = p.get("ret_20d") or 0.0
        ret_5d = p.get("ret_5d") or 0.0
        breakout = p.get("breakout_state", "neutral")
        compression = p.get("compression_state", "normal")
        dist_high = p.get("distance_to_20d_high_pct") or -0.10

        vol_ratio = f.get("volume_ratio_1d", 1.0)

        # Priority order: breakout > extension > downtrend > range > uptrend > neutral
        if breakout == "breakout" and vol_ratio >= 1.5:
            return "early_breakout"

        if breakout == "breakdown" and not above_20 and ret_20d < -0.05:
            return "downtrend"

        if not above_20 and not above_50 and ret_20d < -0.05:
            return "downtrend"

        if ret_5d >= 0.10 or dist_high >= -0.01:
            return "extension"

        if compression == "compressed":
            return "range"

        if above_20 and above_50 and ret_20d > 0.03:
            return "uptrend_confirmed"

        return "range"
