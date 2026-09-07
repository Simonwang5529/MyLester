from v3.vendor.tradingagents_swing.agents.utils.agent_utils import (
    get_instrument_context_from_state,
    get_language_instruction,
)
from v3.vendor.tradingagents_swing.agents.utils.packet_context import (
    render_packet_for_prompt,
)


def create_bull_researcher(llm):
    def bull_node(state) -> dict:
        investment_debate_state = state["investment_debate_state"]
        history = investment_debate_state.get("history", "")
        bull_history = investment_debate_state.get("bull_history", "")

        current_response = investment_debate_state.get("current_response", "")
        technical_report = state["technical_report"]
        positioning_report = state["positioning_report"]
        news_catalyst_report = state["news_catalyst_report"]
        catalyst_report = state["catalyst_report"]
        instrument_context = get_instrument_context_from_state(state)
        packet_context = render_packet_for_prompt(state["packet"])

        prompt = f"""You are the Bull on a PEAD drift desk. Your ONLY claim to argue: this name is likely to deliver POSITIVE EXCESS RETURN over the NEXT 20-60 TRADING DAYS, as the market underreacts to a positive surprise and reprices it over weeks. A great company with an exhausted catalyst is a losing argument here.

Debate priorities for a 20-60 day drift hold, in order:
1. Surprise quality: SUE and absolute magnitude, one-off vs repeatable.
2. Revision follow-through: 30d analyst revision breadth/velocity since the event.
3. Guidance and filings: raised/cut/absent; anything adverse since the event.
4. Crowding and positioning: prior run-up, short interest context if given — why the move is NOT already fully priced.
5. Market context: vix_regime, breadth_state, and upcoming mega-cap earnings from the packet — a watched name reporting inside the entry window is beta-event risk the thesis must survive.
The event-day tape (CLV/VWAP/gap) is one sentence of background at most.
Price levels are not debate material: exits are time + kill conditions + the
desk's mechanical disaster stop.

Build the case on those priorities, and answer the bear's latest points directly with specifics from the packet and reports.

FORBIDDEN: multi-year narratives (moats, TAM, "great company" arguments), price targets, and any number not present in the packet or the analyst reports.

Resources:
{instrument_context}
{packet_context}
Swing technical report: {technical_report}
Positioning report: {positioning_report}
News catalyst report: {news_catalyst_report}
Catalyst report: {catalyst_report}
Conversation history of the debate: {history}
Last bear argument: {current_response}

Deliver a conversational, pointed argument for the 20-60 day drift long. Engage the bear directly.
""" + get_language_instruction()

        response = llm.invoke(prompt)

        argument = f"Bull Analyst: {response.content}"

        new_investment_debate_state = {
            "history": history + "\n" + argument,
            "bull_history": bull_history + "\n" + argument,
            "bear_history": investment_debate_state.get("bear_history", ""),
            "current_response": argument,
            "count": investment_debate_state["count"] + 1,
        }

        return {"investment_debate_state": new_investment_debate_state}

    return bull_node
