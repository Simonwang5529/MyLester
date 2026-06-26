from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.state_models import ProbeSnapshot

_DEFAULT_TARGETS: dict[str, float] = {
    "QQQ": 0.40, "NVDA": 0.25, "MSFT": 0.20, "GOOGL": 0.15,
}
_OVERWEIGHT_THRESHOLD = 0.15   # 15% above target
_MUST_REDUCE_PNL_PCT = 50.0    # reduce if unrealized gain > 50%
_TOP_WEIGHT_THRESHOLD = 0.20   # top holding if > 20% of portfolio


class PortfolioContextSensor:
    def __init__(
        self,
        strategic_targets: dict[str, float] | None = None,
    ) -> None:
        self.strategic_targets = strategic_targets or _DEFAULT_TARGETS

    def observe(
        self,
        ticker: str,
        portfolio_summary: dict[str, Any] | None = None,
        as_of: str | None = None,
    ) -> ProbeSnapshot:
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        try:
            data = _extract(ticker, portfolio_summary or {}, self.strategic_targets)
            return ProbeSnapshot(
                probe_name="portfolio_context_sensor", ticker=ticker,
                as_of=today, data=data, available=True,
            )
        except Exception as exc:
            return ProbeSnapshot(
                probe_name="portfolio_context_sensor", ticker=ticker,
                as_of=today, data={}, available=False, error=str(exc),
            )


def _extract(
    ticker: str,
    summary: dict[str, Any],
    targets: dict[str, float],
) -> dict[str, Any]:
    positions: list[dict] = summary.get("positions", [])
    pos = next((p for p in positions if p.get("ticker") == ticker), None)

    target_weight = targets.get(ticker, 0.0)
    is_core = ticker in targets
    current_weight = float(pos["weight"]) if pos else 0.0
    pnl_pct = float(pos["pnl_pct"]) if pos else 0.0
    holding_days = int(pos.get("holding_days", 0)) if pos else 0

    weight_vs_target = round(current_weight - target_weight, 4)
    overweight = (
        weight_vs_target > target_weight * _OVERWEIGHT_THRESHOLD
        if target_weight else False
    )
    can_add = bool(pos) and not overweight and pnl_pct < _MUST_REDUCE_PNL_PCT
    must_reduce = pnl_pct >= _MUST_REDUCE_PNL_PCT or (
        target_weight > 0 and weight_vs_target > target_weight * _OVERWEIGHT_THRESHOLD
    )

    if pos and is_core:
        role = "core"
    elif pos:
        role = "active_profit"
    else:
        role = "candidate"

    return {
        "is_core_holding": is_core,
        "is_top_weight_holding": current_weight >= _TOP_WEIGHT_THRESHOLD,
        "current_weight": round(current_weight, 4),
        "weight_vs_target": weight_vs_target,
        "holding_days": holding_days,
        "pnl_cushion_pct": pnl_pct,
        "can_add_risk": can_add,
        "must_reduce_risk": must_reduce,
        "position_role": role,
    }
