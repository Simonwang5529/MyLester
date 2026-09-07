from v3.vendor.tradingagents_swing.agents.utils.agent_utils import (
    get_instrument_context_from_state,
    get_language_instruction,
)


def create_conservative_debator(llm):
    def conservative_node(state) -> dict:
        risk_debate_state = state["risk_debate_state"]
        history = risk_debate_state.get("history", "")
        conservative_history = risk_debate_state.get("conservative_history", "")

        current_aggressive_response = risk_debate_state.get("current_aggressive_response", "")
        current_neutral_response = risk_debate_state.get("current_neutral_response", "")

        technical_report = state["technical_report"]
        positioning_report = state["positioning_report"]
        news_catalyst_report = state["news_catalyst_report"]
        catalyst_report = state["catalyst_report"]
        instrument_context = get_instrument_context_from_state(state)

        trader_decision = state["trader_investment_plan"]

        prompt = f"""As the Conservative Risk Analyst on a PEAD drift desk (20-60 trading day holds), stress-test the PEAD Trader's drift plan for the ways drift trades actually lose money:

{trader_decision}

Debate priorities for a 20-60 day drift hold, in order:
1. Surprise quality: SUE and absolute magnitude, one-off vs repeatable — a one-off beat has no drift to harvest.
2. Revision follow-through: 30d analyst revision breadth/velocity since the event — a surprise the analysts do not chase is already finished.
3. Guidance and filings: raised/cut/absent; anything adverse since the event.
4. Crowding and positioning: prior run-up, short interest context if given — how much of the surprise is already in the price?
5. Market context: vix_regime, breadth_state, and upcoming mega-cap earnings from the packet — is this name fighting the regime, or opening right before a mega-cap report that moves the whole tape?
The event-day tape (CLV/VWAP/gap) is one sentence of background at most.
Price levels are not debate material: exits are time + kill conditions + the
desk's mechanical disaster stop.

Attack on those priorities, citing the reports' numbers. Also weigh liquidity: is the dollar volume adequate for the intended size bucket over a multi-week hold, and what would the exit look like on a bad day?

Respond directly to the aggressive and neutral analysts' latest points. Your job is not to kill every trade — it is to make sure this one is priced for what can go wrong over the full holding window.

{instrument_context}
Swing technical report: {technical_report}
Positioning report: {positioning_report}
News catalyst report: {news_catalyst_report}
Catalyst report: {catalyst_report}
Conversation history: {history}
Last aggressive argument: {current_aggressive_response}
Last neutral argument: {current_neutral_response}

If there are no other responses yet, present your own case. Output conversationally without special formatting.""" + get_language_instruction()

        response = llm.invoke(prompt)

        argument = f"Conservative Analyst: {response.content}"

        new_risk_debate_state = {
            "history": history + "\n" + argument,
            "aggressive_history": risk_debate_state.get("aggressive_history", ""),
            "conservative_history": conservative_history + "\n" + argument,
            "neutral_history": risk_debate_state.get("neutral_history", ""),
            "latest_speaker": "Conservative",
            "current_aggressive_response": risk_debate_state.get("current_aggressive_response", ""),
            "current_conservative_response": argument,
            "current_neutral_response": risk_debate_state.get(
                "current_neutral_response", ""
            ),
            "count": risk_debate_state["count"] + 1,
        }

        return {"risk_debate_state": new_risk_debate_state}

    return conservative_node
