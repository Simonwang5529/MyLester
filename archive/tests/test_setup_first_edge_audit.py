from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "build_setup_first_edge_audit.py"
_SPEC = importlib.util.spec_from_file_location("build_setup_first_edge_audit", _SCRIPT)
edge_audit = importlib.util.module_from_spec(_SPEC)
sys.modules["build_setup_first_edge_audit"] = edge_audit
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(edge_audit)


def test_cash_scaled_curve_uses_gross_matched_exposure() -> None:
    curve = [
        {"date": "2026-01-02", "value": 10000.0},
        {"date": "2026-01-05", "value": 11000.0},
    ]

    scaled = edge_audit._cash_scaled_curve(curve, 0.5)

    assert scaled == [
        {"date": "2026-01-02", "value": 10000.0},
        {"date": "2026-01-05", "value": 10500.0},
    ]


def test_edge_read_separates_capital_efficiency_from_drawdown() -> None:
    positive = edge_audit._edge_read(
        mode="pit_confirmed",
        setup_return=0.12,
        setup_maxdd=-0.08,
        gross_return=0.05,
        gross_maxdd=-0.06,
        selector_day_count=35,
    )
    weak = edge_audit._edge_read(
        mode="pit_confirmed",
        setup_return=0.03,
        setup_maxdd=-0.04,
        gross_return=0.05,
        gross_maxdd=-0.06,
        selector_day_count=35,
    )

    assert positive["status"] == "positive_pit_capital_efficiency_not_powered"
    assert positive["promotion_allowed"] is False
    assert positive["drawdown_improved_vs_gross_matched"] is False
    assert positive["risk_improvement_claim_allowed"] is False
    assert weak["status"] == "no_positive_pit_capital_efficiency"
    assert weak["drawdown_improved_vs_gross_matched"] is True
