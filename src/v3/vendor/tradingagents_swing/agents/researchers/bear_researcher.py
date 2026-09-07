from v3.vendor.tradingagents_swing.agents.utils.agent_utils import (
    get_instrument_context_from_state,
    get_language_instruction,
)
from v3.vendor.tradingagents_swing.agents.utils.packet_context import (
    render_packet_for_prompt,
)


def create_bear_researcher(llm):
    def bear_node(state) -> dict:
        investment_debate_state = state["investment_debate_state"]
        history = investment_debate_state.get("history", "")
        bear_history = investment_debate_state.get("bear_history", "")

        current_response = investment_debate_state.get("current_response", "")
        technical_report = state["technical_report"]
        positioning_report = state["positioning_report"]
        news_catalyst_report = state["news_catalyst_report"]
        catalyst_report = state["catalyst_report"]
        instrument_context = get_instrument_context_from_state(state)
        packet_context = render_packet_for_prompt(state["packet"])

        prompt = f"""You are the Bear on a PEAD drift desk evaluating a 20-60 trading day LONG. Your job is not to argue the company is bad — it is to argue THIS TRADE is bad.

Debate priorities for a 20-60 day drift hold, in order:
1. Surprise quality: SUE and absolute magnitude, one-off vs repeatable — a low-quality or one-off surprise has no drift behind it.
2. Revision follow-through: 30d analyst revision breadth/velocity since the event — if the analysts are not chasing, the underreaction thesis is dead.
3. Guidance and filings: raised/cut/absent; anything adverse since the event that contradicts the headline beat.
4. Crowding and positioning: prior run-up, short interest context if given — the surprise may already be in the price and the drift behind us.
5. Market context: vix_regime, breadth_state, and upcoming mega-cap earnings from the packet — the name may be fighting the regime, or entering days before a tape-wide earnings event.
The event-day tape (CLV/VWAP/gap) is one sentence of background at most.
Price levels are not debate material: exits are time + kill conditions + the
desk's mechanical disaster stop.

Use ONLY numbers from the packet and claims from the analyst reports. Answer the bull's latest points directly — expose which of them rely on horizons longer than this desk holds, or on a drift the revisions do not support.

Resources:
{instrument_context}
{packet_context}
Swing technical report: {technical_report}
Positioning report: {positioning_report}
News catalyst report: {news_catalyst_report}
Catalyst report: {catalyst_report}
Conversation history of the debate: {history}
Last bull argument: {current_response}

Deliver a conversational, pointed argument against taking this swing trade.
""" + get_language_instruction()

        response = llm.invoke(prompt)

        argument = f"Bear Analyst: {response.content}"

        new_investment_debate_state = {
            "history": history + "\n" + argument,
            "bull_history": investment_debate_state.get("bull_history", ""),
            "bear_history": bear_history + "\n" + argument,
            "current_response": argument,
            "count": investment_debate_state["count"] + 1,
        }

        return {"investment_debate_state": new_investment_debate_state}

    return bear_node
