# src/mypeice/agents/investment/interpreters/portfolio_interpreter.py
from __future__ import annotations
from mypeice.agents.investment.state_models import ProbeSnapshot

PortfolioStance = str  # "addable" | "hold_only" | "trim_candidate" | "no_new_risk"


class PortfolioInterpreter:
    def interpret(self, portfolio_snap: ProbeSnapshot) -> PortfolioStance:
        if not portfolio_snap.available:
            return "no_new_risk"

        p = portfolio_snap.data
        if p.get("must_reduce_risk"):
            return "trim_candidate"
        if p.get("can_add_risk"):
            return "addable"
        if p.get("is_core_holding"):
            return "hold_only"
        return "no_new_risk"
