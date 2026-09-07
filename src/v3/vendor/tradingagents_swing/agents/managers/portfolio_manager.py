"""Portfolio Manager (swing): synthesises the risk debate into a SwingDecision.

Still the final judgement-type LLM node. The rendered markdown lands in
``final_trade_decision`` for logs and memory; the parsed payload lands in
``swing_decision`` for the SwingSafetyGate. A free-text fallback leaves the
payload empty, which the gate treats as unexecutable (BLOCK) — a decision that
cannot be parsed cannot be risk-checked.
"""

from __future__ import annotations

from v3.vendor.tradingagents_swing.agents.schemas import (
    SwingDecision,
    render_swing_decision,
)
from v3.vendor.tradingagents_swing.agents.utils.agent_utils import (
    get_instrument_context_from_state,
    get_language_instruction,
)
from v3.vendor.tradingagents_swing.agents.utils.structured import (
    bind_structured,
    invoke_structured_with_payload,
)


def create_portfolio_manager(llm):
    structured_llm = bind_structured(llm, SwingDecision, "Portfolio Manager")

    def portfolio_manager_node(state) -> dict:
        instrument_context = get_instrument_context_from_state(state)

        history = state["risk_debate_state"]["history"]
        risk_debate_state = state["risk_debate_state"]
        research_plan = state["investment_plan"]
        trader_plan = state["trader_investment_plan"]
        portfolio_context = state.get("portfolio_context", "") or "No open positions reported."

        past_context = state.get("past_context", "")
        lessons_line = (
            f"- Lessons from prior decisions and outcomes:\n{past_context}\n"
            if past_context
            else ""
        )

        prompt = f"""As the Portfolio Manager of a PEAD drift desk (20-60 trading day holds, long only), synthesize the risk analysts' debate and rule on the PEAD Trader's drift plan.

{instrument_context}

---

**Your ruling on a name the desk does NOT already hold** — exactly one of four.
- **APPROVE**: execute the trader's plan as proposed, at full size. Entry is immediate at the current transactable price (action ENTER_NOW).
- **MODIFY**: execute with your adjusted fields. You may shrink the size bucket, shorten the holding window, or refuse (NO_TRADE/WATCH). You may NOT increase size, extend holding beyond 60 days or through the next scheduled report, loosen the desk's disaster stop, or convert the entry into a wait-for-price scheme.
- **STARTER**: you believe the thesis, but you hesitate on how confirmed it is or how much to commit. The desk enters immediately at a **quarter** of the normal position; action is ENTER_NOW. A STARTER **must** carry the size bucket and max holding days — without them the desk takes nothing, and your hesitation becomes a zero position by accident rather than by choice.
- **REJECT**: the trade is not taken. action becomes NO_TRADE. No plan is required.

Choose REJECT only when one of these is true: the surprise is not positive or not material, the evidence behind the catalyst has been invalidated, or your thesis on the name is actually negative. A packet surprise under an EPS-BASIS CONFLICT flag (vendor GAAP vs the adjusted figures the market trades) counts as UNVERIFIED, not as "not positive" — it cannot satisfy the first condition by itself. Hesitation is not a reason to REJECT, and it is not a reason to hold zero — it is what STARTER is for. If your reasoning is "the thesis is sound but I want a smaller commitment", the ruling is STARTER.

**For a name the desk already holds**, STARTER does not apply: action **HOLD** to keep the position as it stands, **EXIT** to close it in full. You may also rule WATCH on a held name.

When you APPROVE, MODIFY or STARTER, restate the final size bucket and max holding days — these are what the desk executes. Price levels are not yours to set: the disaster stop is computed mechanically at fill time, and the exit is time plus the kill conditions stated in the plan. State the size bucket you would use for a full position even on a STARTER; the quarter is applied by the desk, not by you.

**Context:**
- Research Manager verdict: **{research_plan}**
- Swing Trader plan: **{trader_plan}**
- Current portfolio: {portfolio_context}
{lessons_line}
**Risk Analysts Debate History:**
{history}

---

Be decisive and ground every conclusion in specific evidence from the debate.{get_language_instruction()}"""

        decision_obj, final_trade_decision = invoke_structured_with_payload(
            structured_llm,
            llm,
            prompt,
            render_swing_decision,
            "Portfolio Manager",
        )

        new_risk_debate_state = {
            "judge_decision": final_trade_decision,
            "history": risk_debate_state["history"],
            "aggressive_history": risk_debate_state["aggressive_history"],
            "conservative_history": risk_debate_state["conservative_history"],
            "neutral_history": risk_debate_state["neutral_history"],
            "latest_speaker": "Judge",
            "current_aggressive_response": risk_debate_state["current_aggressive_response"],
            "current_conservative_response": risk_debate_state["current_conservative_response"],
            "current_neutral_response": risk_debate_state["current_neutral_response"],
            "count": risk_debate_state["count"],
        }

        return {
            "risk_debate_state": new_risk_debate_state,
            "final_trade_decision": final_trade_decision,
            "swing_decision": decision_obj.model_dump(mode="json") if decision_obj else {},
        }

    return portfolio_manager_node
