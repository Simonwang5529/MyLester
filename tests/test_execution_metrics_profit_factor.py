"""Profit-factor basis regression: the legacy `profit_factor` is computed on
per-SELL-row PERCENTAGE returns, which over-counts partial-trim winners and
inflates the number (the 5-8 'high PF' that did not match dollar returns).

`dollar_profit_factor` and `position_profit_factor` are the honest dollar-based
measures. This test pins all three on a case engineered to diverge.
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

metrics_mod = importlib.import_module("last_week_shadowlive_30m_backtest")
_execution_metrics = metrics_mod._execution_metrics


def _sell(ticker, entry_ts, pnl, ret, qty):
    return {
        "side": "SELL",
        "ticker": ticker,
        "entry_timestamp": entry_ts,
        "timestamp": "2026-05-10T14:30:00+00:00",
        "entry_fill_price": 100.0,
        "quantity": qty,
        "realized_pnl": pnl,
        "realized_return": ret,
    }


def test_profit_factor_bases_diverge_on_partial_trims():
    # Position AAA: 3 partial trims, each a small dollar win but a large % return.
    # Position BBB: one big dollar loss.
    # return-row PF counts 3 winning rows by % -> inflated; dollar/position PF -> losing.
    trades = [
        _sell("AAA", "2026-05-01T14:30:00+00:00", 10.0, 0.20, 1),
        _sell("AAA", "2026-05-01T14:30:00+00:00", 10.0, 0.18, 1),
        _sell("AAA", "2026-05-01T14:30:00+00:00", 10.0, 0.19, 1),
        _sell("BBB", "2026-05-02T14:30:00+00:00", -60.0, -0.10, 6),
    ]
    m = _execution_metrics(trades, {})

    # legacy return-row PF stays inflated, now explicitly labeled
    assert m["profit_factor"] == round((0.20 + 0.18 + 0.19) / 0.10, 4)  # ~5.7
    assert m["profit_factor_basis"] == "per_sell_row_return_pct"

    # honest dollar-based measures: gross $30 win / $60 loss = 0.5
    assert m["dollar_profit_factor"] == 0.5
    # position-level: AAA aggregates to +30, BBB -60 -> 0.5
    assert m["position_profit_factor"] == 0.5
