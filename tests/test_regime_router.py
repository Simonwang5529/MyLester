from __future__ import annotations

from mypeice.agents.investment.regime_router import (
    normalize_router_regime,
    pipeline_for_regime,
)


def test_normalize_router_regime_maps_pullback_and_preservation_to_riskoff() -> None:
    assert normalize_router_regime("AI Pullback") == "RiskOff"
    assert normalize_router_regime("capital_preservation") == "RiskOff"
    assert normalize_router_regime("Pullback") == "RiskOff"


def test_pipeline_for_regime_defaults_to_defense_for_ambiguous_labels() -> None:
    assert pipeline_for_regime(normalize_router_regime("AI Pullback")) == "defense_pipeline"
