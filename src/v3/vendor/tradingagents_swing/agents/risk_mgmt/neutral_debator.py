from v3.vendor.tradingagents_swing.agents.utils.agent_utils import (
    get_instrument_context_from_state,
    get_language_instruction,
)


def create_neutral_debator(llm):
    def neutral_node(state) -> dict:
        risk_debate_state = state["risk_debate_state"]
        history = risk_debate_state.get("history", "")
        neutral_history = risk_debate_state.get("neutral_history", "")

        current_aggressive_response = risk_debate_state.get("current_aggressive_response", "")
        current_conservative_response = risk_debate_state.get("current_conservative_response", "")

        technical_report = state["technical_report"]
        positioning_report = state["positioning_report"]
        news_catalyst_report = state["news_catalyst_report"]
        catalyst_report = state["catalyst_report"]
        instrument_context = get_instrument_context_from_state(state)

        trader_decision = state["trader_investment_plan"]

        prompt = f"""As the Neutral Risk Analyst on a PEAD drift desk (20-60 trading day holds), weigh the plan's terms rather than its direction. Here is the PEAD Trader's drift plan:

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

Evaluate the terms concretely against those priorities:
- **Position sizing**: is the requested bucket consistent with the evidence quality? Would one bucket smaller (or larger) change the risk picture materially?
- **Holding window**: does the proposed holding_period_days match how long this surprise should take to reprice — default 20, longer only with a stated reason?
- **Portfolio correlation**: given the portfolio context in the trader's plan, does this position concentrate the book in one sector/theme?

Push both extremes to defend their terms: challenge the aggressive analyst where upside is asserted without evidence, and the conservative analyst where caution is asserted without numbers. End with the adjustments (if any) you would make to size or holding window.

{instrument_context}
Swing technical report: {technical_report}
Positioning report: {positioning_report}
News catalyst report: {news_catalyst_report}
Catalyst report: {catalyst_report}
Conversation history: {history}
Last aggressive argument: {current_aggressive_response}
Last conservative argument: {current_conservative_response}

If there are no other responses yet, present your own case. Output conversationally without special formatting.""" + get_language_instruction()

        response = llm.invoke(prompt)

        argument = f"Neutral Analyst: {response.content}"

        new_risk_debate_state = {
            "history": history + "\n" + argument,
            "aggressive_history": risk_debate_state.get("aggressive_history", ""),
            "conservative_history": risk_debate_state.get("conservative_history", ""),
            "neutral_history": neutral_history + "\n" + argument,
            "latest_speaker": "Neutral",
            "current_aggressive_response": risk_debate_state.get("current_aggressive_response", ""),
            "current_conservative_response": risk_debate_state.get(
                "current_conservative_response", ""
            ),
            "current_neutral_response": argument,
            "count": risk_debate_state["count"] + 1,
        }

        return {"risk_debate_state": new_risk_debate_state}

    return neutral_node
