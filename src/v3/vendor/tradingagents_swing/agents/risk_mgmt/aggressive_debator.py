from v3.vendor.tradingagents_swing.agents.utils.agent_utils import (
    get_instrument_context_from_state,
    get_language_instruction,
)


def create_aggressive_debator(llm):
    def aggressive_node(state) -> dict:
        risk_debate_state = state["risk_debate_state"]
        history = risk_debate_state.get("history", "")
        aggressive_history = risk_debate_state.get("aggressive_history", "")

        current_conservative_response = risk_debate_state.get("current_conservative_response", "")
        current_neutral_response = risk_debate_state.get("current_neutral_response", "")

        technical_report = state["technical_report"]
        positioning_report = state["positioning_report"]
        news_catalyst_report = state["news_catalyst_report"]
        catalyst_report = state["catalyst_report"]
        instrument_context = get_instrument_context_from_state(state)

        trader_decision = state["trader_investment_plan"]

        prompt = f"""As the Aggressive Risk Analyst on a PEAD drift desk (20-60 trading day holds), argue the case for taking MORE of this opportunity, not less. Here is the PEAD Trader's drift plan:

{trader_decision}

Debate priorities for a 20-60 day drift hold, in order:
1. Surprise quality: SUE and absolute magnitude, one-off vs repeatable.
2. Revision follow-through: 30d analyst revision breadth/velocity since the event.
3. Guidance and filings: raised/cut/absent; anything adverse since the event.
4. Crowding and positioning: prior run-up, short interest context if given.
5. Market context: vix_regime, breadth_state, and upcoming mega-cap earnings from the packet.
The event-day tape (CLV/VWAP/gap) is one sentence of background at most.
Price levels are not debate material: exits are time + kill conditions + the
desk's mechanical disaster stop.

Argue on those priorities why hesitation costs more than risk: a genuine, repeatable surprise with revisions following through is exactly the drift this desk exists to harvest, and most of it accrues to those in early. If the plan's position_size bucket is below LARGE, argue whether the evidence justifies a bigger bucket — within the account's fixed caps, never beyond them.

Respond directly to the conservative and neutral analysts' latest points; expose where their caution is generic rather than grounded in this packet's numbers.

{instrument_context}
Swing technical report: {technical_report}
Positioning report: {positioning_report}
News catalyst report: {news_catalyst_report}
Catalyst report: {catalyst_report}
Conversation history: {history}
Last conservative argument: {current_conservative_response}
Last neutral argument: {current_neutral_response}

If there are no other responses yet, present your own case. Output conversationally without special formatting.""" + get_language_instruction()

        response = llm.invoke(prompt)

        argument = f"Aggressive Analyst: {response.content}"

        new_risk_debate_state = {
            "history": history + "\n" + argument,
            "aggressive_history": aggressive_history + "\n" + argument,
            "conservative_history": risk_debate_state.get("conservative_history", ""),
            "neutral_history": risk_debate_state.get("neutral_history", ""),
            "latest_speaker": "Aggressive",
            "current_aggressive_response": argument,
            "current_conservative_response": risk_debate_state.get("current_conservative_response", ""),
            "current_neutral_response": risk_debate_state.get(
                "current_neutral_response", ""
            ),
            "count": risk_debate_state["count"] + 1,
        }

        return {"risk_debate_state": new_risk_debate_state}

    return aggressive_node
