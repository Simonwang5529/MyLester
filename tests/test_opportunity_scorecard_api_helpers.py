from __future__ import annotations

from mypeice.api.main import _build_dynamic_opportunity_context


def test_dynamic_context_classifies_defense_and_avoids_adjusted_rs_saturation() -> None:
    rows = [
        {"ticker": "RTX", "change_pct": 3.0, "rs_score": 88.0},
        {"ticker": "LMT", "change_pct": 2.5, "rs_score": 84.0},
        {"ticker": "NOC", "change_pct": 2.2, "rs_score": 80.0},
        {"ticker": "NVDA", "change_pct": -5.0, "rs_score": 30.0},
    ]

    context = _build_dynamic_opportunity_context(rows, benchmark_change_pct=-1.0)

    assert context["RTX"]["sector"] == "Defense"
    assert context["LMT"]["sector"] == "Defense"
    assert context["NOC"]["sector"] == "Defense"
    adjusted_scores = {ticker: row["adjusted_rs_score"] for ticker, row in context.items()}
    assert max(adjusted_scores.values()) < 100.0
    assert len(set(adjusted_scores.values())) == len(adjusted_scores)
