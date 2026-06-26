from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

_SPEC = importlib.util.spec_from_file_location("phase13_entry_attribution", _SCRIPTS / "phase13_entry_attribution.py")
assert _SPEC and _SPEC.loader
entry_attr = importlib.util.module_from_spec(_SPEC)
sys.modules["phase13_entry_attribution"] = entry_attr
_SPEC.loader.exec_module(entry_attr)


def test_entry_attribution_compares_added_removed_and_enriches_trace() -> None:
    base = {
        "entry_priority_mode": "score",
        "momentum_52w_challenger": {"execution_mode": "off"},
        "metrics": {"portfolio_total_return": 0.01, "portfolio_final_equity": 10100.0},
        "trades_by_ticker": {"AAA": 2},
        "entry_priority_trace": [
            {
                "as_of": "2026-06-10",
                "run_timestamp": "2026-06-10T13:30:00+00:00",
                "candidates": [{"ticker": "AAA", "entry_priority_rank": 1}],
            }
        ],
        "trades": [
            {"side": "BUY", "ticker": "AAA", "timestamp": "2026-06-10T13:30:00+00:00", "quantity": 10, "paper_trade_id": "buy-a", "simulated_fill_price": 10.0},
            {"side": "SELL", "ticker": "AAA", "timestamp": "2026-06-11T13:30:00+00:00", "quantity": 10, "matched_entry_trade_id": "buy-a", "realized_pnl": -25.0, "exit_trigger": "hard_stop"},
        ],
    }
    compare = {
        "entry_priority_mode": "score_momentum_52w",
        "momentum_52w_challenger": {"execution_mode": "observe"},
        "metrics": {"portfolio_total_return": 0.03, "portfolio_final_equity": 10300.0},
        "trades_by_ticker": {"BBB": 1},
        "entry_priority_trace": [
            {
                "as_of": "2026-06-10",
                "run_timestamp": "2026-06-10T13:30:00+00:00",
                "candidates": [
                    {
                        "ticker": "BBB",
                        "entry_priority_rank": 1,
                        "entry_priority_momentum_52w_adjustment": 9.0,
                        "momentum_52w_signal": "strong_momentum",
                    },
                    {"ticker": "AAA", "entry_priority_rank": 2},
                ],
            }
        ],
        "trades": [
            {"side": "BUY", "ticker": "BBB", "timestamp": "2026-06-10T13:30:00+00:00", "quantity": 8, "paper_trade_id": "buy-b", "simulated_fill_price": 12.0},
            {"side": "SELL", "ticker": "BBB", "timestamp": "2026-06-11T13:30:00+00:00", "quantity": 8, "matched_entry_trade_id": "buy-b", "realized_pnl": 40.0, "exit_trigger": "profit_protection"},
        ],
    }

    base_summary = entry_attr._variant_summary("base", base)
    compare_summary = entry_attr._variant_summary("compare", compare)
    base_by_key = {entry_attr._entry_key(row): row for row in base_summary["entries"]}
    compare_by_key = {entry_attr._entry_key(row): row for row in compare_summary["entries"]}
    removed = [base_by_key[key] for key in set(base_by_key) - set(compare_by_key)]
    added = [compare_by_key[key] for key in set(compare_by_key) - set(base_by_key)]
    trace = entry_attr._trace_top3_change(base, compare)

    assert removed[0]["ticker"] == "AAA"
    assert removed[0]["realized_pnl"] == -25.0
    assert added[0]["ticker"] == "BBB"
    assert added[0]["realized_pnl"] == 40.0
    assert added[0]["momentum_52w_signal"] == "strong_momentum"
    assert added[0]["entry_priority_momentum_52w_adjustment"] == 9.0
    assert trace["changed_top3_count"] == 1
