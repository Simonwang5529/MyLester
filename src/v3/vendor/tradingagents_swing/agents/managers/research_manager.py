"""Research Manager (swing): turns the bull/bear debate into a SwingResearchVerdict."""

from __future__ import annotations

from v3.vendor.tradingagents_swing.agents.schemas import (
    SwingResearchVerdict,
    render_swing_verdict,
)
from v3.vendor.tradingagents_swing.agents.utils.agent_utils import (
    get_instrument_context_from_state,
    get_language_instruction,
)
from v3.vendor.tradingagents_swing.agents.utils.structured import (
    bind_structured,
    invoke_structured_or_freetext,
)


def create_research_manager(llm):
    structured_llm = bind_structured(llm, SwingResearchVerdict, "Research Manager")

    def research_manager_node(state) -> dict:
        instrument_context = get_instrument_context_from_state(state)
        history = state["investment_debate_state"].get("history", "")

        investment_debate_state = state["investment_debate_state"]

        prompt = f"""As the Research Manager on a PEAD drift desk (20-60 trading day holds, long only), critically evaluate this round of debate and deliver a verdict for the trader.

{instrument_context}

Judge the debate on ONE question only: is a positive excess return over the next 20-60 trading days more likely than not — is this a genuine positive surprise whose repricing the revisions, guidance and filings are following through on?

- Side with the stronger ARGUMENT, not the more confident tone.
- An unanswered bear point about "already priced" or missing revision follow-through outweighs a rich narrative.
- The event-day tape is background; surprise quality and follow-through are the verdict's substance.
- If the News Catalyst report flags an EPS-BASIS CONFLICT (headlines say beat, packet says miss, or the reverse), the packet's EPS surprise is UNVERIFIED: it carries no directional weight for either side, and the verdict must rest on the remaining evidence. Do not resolve the conflict by defaulting to the pessimistic reading.
- Reserve NEUTRAL stance for genuinely balanced evidence; do not use it to avoid deciding.
- preferred_setup is ENTER_NOW when the evidence supports the drift hold (entry is immediate at the current price); pick WATCH when confirmation is needed and NO_TRADE when the bear case carried.

---

**Debate History:**
{history}""" + get_language_instruction()

        investment_plan = invoke_structured_or_freetext(
            structured_llm,
            llm,
            prompt,
            render_swing_verdict,
            "Research Manager",
        )

        new_investment_debate_state = {
            "judge_decision": investment_plan,
            "history": investment_debate_state.get("history", ""),
            "bear_history": investment_debate_state.get("bear_history", ""),
            "bull_history": investment_debate_state.get("bull_history", ""),
            "current_response": investment_plan,
            "count": investment_debate_state["count"],
        }

        return {
            "investment_debate_state": new_investment_debate_state,
            "investment_plan": investment_plan,
        }

    return research_manager_node
