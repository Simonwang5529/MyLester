from __future__ import annotations
import hashlib
import json
import re
from datetime import date
from typing import Any

from risk_engine import DailyRiskDecision


def generate_shadow_log(
    strategy_name: str,
    basket_name: str,
    tickers: list[str],
    decisions: list[DailyRiskDecision],
    trading_dates: list[date],
) -> list[dict[str, Any]]:
    """
    One row per ticker per date. No live orders. Shadow only.
    target_weight = target_exposure / n_tickers (on all dates).
    rebalance_flag = True on first date or when month changes.
    """
    decision_map = {d.date: d for d in decisions}
    n = len(tickers)
    rows: list[dict[str, Any]] = []

    prev_date_str = None
    for d in trading_dates:
        dec = decision_map.get(d.isoformat())
        if dec is None:
            continue
        rebalance_flag = (prev_date_str is None) or (
            d.month != date.fromisoformat(prev_date_str).month
        )
        target_weight = (dec.target_exposure / n) if (n > 0 and rebalance_flag) else 0.0
        cash_weight = 1.0 - dec.target_exposure

        for ticker in tickers:
            rows.append({
                "date": d.isoformat(),
                "strategy_name": strategy_name,
                "basket_name": basket_name,
                "target_exposure": dec.target_exposure,
                "cash_weight": round(cash_weight, 6),
                "ticker": ticker,
                "target_weight": round(target_weight, 6),
                "current_risk_state": dec.risk_state,
                "trigger_reason": dec.trigger_reason,
                "rebalance_flag": rebalance_flag,
            })
        prev_date_str = d.isoformat()
    return rows


def generate_strategy_fingerprint(
    strategy_id: str,
    phase: str,
    basket: str,
    rules: dict[str, Any],
    rebalance_freq: str,
) -> dict[str, Any]:
    """
    Stable fingerprint for a frozen strategy. Changing any parameter
    changes the hash — use new strategy_id instead of modifying frozen entries.
    """
    def _pct(v: float) -> int:
        """Store thresholds as integer percentages (sign preserved via abs)."""
        return int(round(abs(v) * 100))

    fp: dict[str, Any] = {
        "strategy_id": strategy_id,
        "phase": phase,
        "basket": basket,
        "vol_target": _pct(rules.get("vol_target", 0)),
        "vol_window": rules.get("vol_window", 20),
        "ma_filter": (
            int(m.group(1))
            if (m := re.search(r"(\d+)ma", rules.get("trend_filter", "")))
            else None
        ),
        "on_fail_exposure": rules.get("on_fail_exposure", None),
        "dd_reduce_threshold": _pct(rules.get("dd_reduce_threshold", 0)) if "dd_reduce_threshold" in rules else None,
        "dd_exit_threshold": _pct(rules.get("dd_exit_threshold", 0)) if "dd_exit_threshold" in rules else None,
        "reentry_rule": (
            f"{rules['dd_reentry_days']}d"
            if "dd_reentry_days" in rules else None
        ),
        "rebalance_freq": rebalance_freq,
    }

    # Deterministic hash of all parameters
    canonical = json.dumps(fp, sort_keys=True, default=str)
    fp["fingerprint_hash"] = hashlib.sha256(canonical.encode()).hexdigest()[:16]
    return fp
