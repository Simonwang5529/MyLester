"""The live half of the structural-breakout model, built out of the BACKTEST'S
OWN FUNCTIONS rather than a second implementation.

WHY THIS MODULE IS THIN ON PURPOSE. `sessions.py` exists because the live path
and the replay path had drifted into two different definitions of the same
indicator -- measured on AAPL, their 09:30 20-SMA differed by a median 2.3x the
5-minute ATR. The lesson is not "reconcile them harder", it is "do not write
the second one". So everything here delegates:

    to_5m / wilder_atr / sma       daytrading_breakout_baserate
    session_events                 daytrading_structural_breakout
    daily_context / daily_trend    the same walkers the training set was built with

The only thing this file adds is where the bars come from and what the frozen
artifact says about them. If a live number ever disagrees with a backtest
number, the cause is the DATA, because there is no second code path for it to
be.

It places no orders and imports nothing that can.
"""
from __future__ import annotations

import sys
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

_SCRIPTS = Path(__file__).resolve().parents[5] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from daytrading_breakout_baserate import to_5m, WARMUP_BARS  # noqa: E402
from daytrading_breakout_ml_walk import daily_context  # noqa: E402
from daytrading_structural_breakout import (  # noqa: E402
    daily_trend_map, session_events,
)

ARTIFACT = (Path(__file__).resolve().parents[5] / "runtime" / "daytrading_copilot"
            / "structural_model_frozen.joblib")


@lru_cache(maxsize=1)
def load_artifact() -> dict[str, Any]:
    """The frozen model, loaded once. Anything that changes what this returns is
    a research decision, not a deployment one."""
    import joblib
    return joblib.load(ARTIFACT)


def schwab_candles_to_bars(candles: list[dict]) -> list[dict]:
    """Schwab `/pricehistory` candles -> the bar shape the walkers expect.

    Schwab stamps `datetime` in epoch MILLISECONDS UTC while Alpha Vantage
    emits a naive Eastern string, and `sessions.bar_time_et` reads the
    `bar_time` key as an aware ISO string. Converting here, once, is what stops
    a one-hour DST shift from looking like a strategy result.
    """
    from datetime import datetime, timezone
    out = []
    for candle in candles:
        stamp = candle.get("datetime")
        if stamp is None:
            continue
        moment = datetime.fromtimestamp(stamp / 1000.0, tz=timezone.utc)
        out.append({
            "bar_time": moment.isoformat(),
            "open": float(candle["open"]), "high": float(candle["high"]),
            "low": float(candle["low"]), "close": float(candle["close"]),
            "volume": float(candle.get("volume") or 0.0),
        })
    return out


def score_session(symbol: str, session_1m: list[dict], daily: list[dict],
                  day: str, market_5m: dict[int, dict]) -> list[dict]:
    """Every structural breakout in one session, scored by the frozen model.

    Returns the events with `p` and `expected_net_r` attached. Ranking is the
    artifact's own rule -- it is read off disk, not written here, so this file
    cannot quietly become a different strategy.
    """
    art = load_artifact()
    bars_5m = to_5m(session_1m, Counter())
    if len(bars_5m) < WARMUP_BARS + 12:
        return []
    index = {b["date"]: i for i, b in enumerate(daily)}
    if day not in index:
        return []
    context = daily_context(daily, index[day]) or {}
    htf = daily_trend_map(daily).get(day)
    events = session_events(bars_5m, htf, market_5m, context)
    if not events:
        return []
    matrix = np.array(
        [[float(event.get(name) if event.get(name) is not None else np.nan)
          for name in art["features"]] for event in events], dtype=float)
    probability = art["model"].predict_proba(matrix)[:, 1]
    for event, p in zip(events, probability):
        event["symbol"] = symbol
        event["day"] = day
        event["p"] = float(p)
        event["expected_net_r"] = float(3 * p - 1 - event["cost_r"])
    return events
