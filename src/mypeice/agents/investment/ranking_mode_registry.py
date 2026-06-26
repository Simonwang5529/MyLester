"""
Research-layer registry for experiment tracking.

This module tracks ranking mode candidates for Phase 4.5 research consolidation.
It is SEPARATE from production ranking modes in portfolio_construction.py.
Do NOT modify production defaults in portfolio_construction.py.
"""

CURRENT_COMPOSITE = "CURRENT_COMPOSITE"
MINIMAL_COMPOSITE = "MINIMAL_COMPOSITE"

DEFAULT_RANKING_MODE = CURRENT_COMPOSITE  # NOT MINIMAL_COMPOSITE

MINIMAL_COMPOSITE_WEIGHTS: dict[str, float] = {
    "capital_flow": 0.30,
    "market_structure": 0.30,
    "thesis": 0.25,
    "regime": 0.15,
}

RANKING_MODE_DEFINITIONS: dict[str, dict] = {
    CURRENT_COMPOSITE: {
        "name": CURRENT_COMPOSITE,
        "description": (
            "Current production composite using all 9 signals from ACTIVE_OPPORTUNITY_WEIGHTS. "
            "Production default for Phase 4 mainline."
        ),
        "is_production_default": True,
        "signals": {  # mirrors ACTIVE_OPPORTUNITY_WEIGHTS from factor_registry.py
            "capital_flow_score": 0.20,
            "predictive_signal_score": 0.16,
            "thesis_score": 0.14,
            "thesis_directness_score": 0.09,
            "confirmation_score": 0.09,
            "profit_quality_score": 0.10,
            "upside_quality": 0.08,
            "catalyst_quality": 0.06,
            "failure_memory_score": 0.08,
        },
        "registered_at": "2026-06-08",
        "research_note": (
            "Phase 4 finding: diluted by weak signals. "
            "See docs/research/conclusions/2026-06-minimal-composite.md"
        ),
    },
    MINIMAL_COMPOSITE: {
        "name": MINIMAL_COMPOSITE,
        "description": (
            "4-signal composite (capital_flow 0.30, market_structure 0.30, thesis 0.25, regime 0.15). "
            "Candidate mainline — NOT production default."
        ),
        "is_production_default": False,
        "signals": MINIMAL_COMPOSITE_WEIGHTS,
        "registered_at": "2026-06-08",
        "research_note": (
            "Phase 3 discovery: 6m 87th pct, 12m 80th pct. B4 97th pct vs Current 54th pct."
        ),
        "backtest_results": {
            "6m_percentile": 87,
            "12m_percentile": 80,
            "24m_percentile": 36,
            "b1_percentile": 48,
            "b2_percentile": 88,
            "b3_percentile": 29,
            "b4_percentile": 97,
        },
    },
}


def get_ranking_mode_config(mode: str) -> dict | None:
    """Return the config dict for a given ranking mode, or None if not found."""
    return RANKING_MODE_DEFINITIONS.get(mode)


def list_ranking_modes() -> list[str]:
    """Return a list of all registered ranking mode names."""
    return list(RANKING_MODE_DEFINITIONS.keys())
