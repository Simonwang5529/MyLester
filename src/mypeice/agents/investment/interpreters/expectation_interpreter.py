# src/mypeice/agents/investment/interpreters/expectation_interpreter.py
from __future__ import annotations
from mypeice.agents.investment.state_models import ProbeSnapshot

ExpectationPhase = str  # "anticipation" | "catalyst_confirmed" | "post_event_drift" | "no_clear_expectation"


class ExpectationInterpreter:
    def interpret(
        self,
        expectation_snap: ProbeSnapshot,
        event_snap: ProbeSnapshot | None = None,
    ) -> ExpectationPhase:
        if not expectation_snap.available:
            return "no_clear_expectation"

        e = expectation_snap.data
        ev = event_snap.data if (event_snap and event_snap.available) else {}

        if e.get("post_earnings_drift_window"):
            return "post_event_drift"

        if e.get("pre_event_window_active"):
            return "anticipation"

        # Fresh bullish catalyst in events
        active = ev.get("active_events", [])
        freshness = ev.get("event_freshness", "stale")
        if freshness in ("fresh", "recent") and any(
            ev_item.get("direction") == "bullish" for ev_item in active
        ):
            return "catalyst_confirmed"

        return "no_clear_expectation"
