# src/mypeice/agents/investment/interpreters/macro_interpreter.py
from __future__ import annotations
from mypeice.agents.investment.state_models import ProbeSnapshot

MacroStance = str  # "tailwind" | "neutral" | "headwind"

_FOMC_CAUTION_DAYS = 7
_CPI_CAUTION_DAYS = 5


class MacroInterpreter:
    def interpret(self, macro_snap: ProbeSnapshot) -> MacroStance:
        if not macro_snap.available:
            return "neutral"

        m = macro_snap.data
        regime = m.get("macro_regime", "neutral")
        yield_headwind = m.get("yield_headwind_flag", False)
        days_fomc = m.get("days_to_fomc") or 999
        days_cpi = m.get("days_to_cpi") or 999

        near_event = days_fomc <= _FOMC_CAUTION_DAYS or days_cpi <= _CPI_CAUTION_DAYS

        if regime == "defensive" or yield_headwind:
            return "headwind"
        if regime == "risk_on" and not near_event:
            return "tailwind"
        return "neutral"
