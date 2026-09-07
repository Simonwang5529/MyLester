"""Catalyst Analyst (was: Fundamentals Analyst).

Packet-fed. Scope is hard-limited to what matters inside 20-60 trading days (PEAD drift horizon):
the event's economic significance, not the company's long-term worth.
"""

from v3.vendor.tradingagents_swing.agents.utils.agent_utils import (
    get_instrument_context_from_state,
    get_language_instruction,
)
from v3.vendor.tradingagents_swing.agents.utils.packet_context import (
    render_packet_for_prompt,
)


def create_fundamentals_analyst(llm):
    def fundamentals_analyst_node(state):
        instrument_context = get_instrument_context_from_state(state)
        packet_context = render_packet_for_prompt(state["packet"])

        # The event quarter's earnings-call transcript, when AV has published
        # it. This is the only place the desk sees actual guidance language —
        # the packet's guidance field has been null on every event ever seen.
        call = (state["packet"] or {}).get("earnings_call") or {}
        call_section = ""
        call_questions = ""
        if call.get("text"):
            call_section = f"""

EARNINGS CALL TRANSCRIPT ({call.get('quarter')}) — read it closely; this is primary evidence, senior to headlines:

{call['text']}
"""
            call_questions = """
5. **Guidance, verbatim**: What forward guidance did management actually give on the call (revenue, margin, EPS ranges — quote the numbers)? Raised, cut, or reiterated versus their prior guide?
6. **EPS basis on the call**: Did management discuss adjusted vs GAAP figures, one-time charges, or stock-comp? If the packet's surprise sign disagrees with the numbers management presented, say so explicitly.
7. **Management tone and analyst pushback**: Confident and specific, or hedged and vague? Did Q&A surface a risk the prepared remarks avoided?"""

        prompt = f"""You are the Catalyst Analyst on an event-driven swing desk. The desk holds positions for 20-60 trading days (PEAD drift horizon), long only. Today is {state["trade_date"]}. {instrument_context}

{packet_context}{call_section}

Assess the catalyst itself — the earnings surprise, guidance change, and analyst revisions shown above — and answer, in order:

1. **Economic significance**: Is the surprise economically meaningful for this business, or an accounting/one-off artifact? Use the surprise magnitude, guidance delta and materiality score shown.
2. **Near-term expectations**: Does this event change what the market should expect for the NEXT 1-2 quarters? What specifically changed (revenue trajectory, margins, demand signal)?
3. **One-off vs durable**: Is the driver behind the beat repeatable in the near term, or exhausted by this print?
4. **Revision support**: Does the analyst revision breadth support follow-through, or is the sell side not moving?{call_questions}

HARD SCOPE LIMITS: no DCF, no five-year TAM, no long-term competitive-moat narrative, no valuation targets beyond the holding window. If a question cannot be answered from the packet{" or the transcript" if call_section else ""}, say so — do not fill the gap with general knowledge about the company's long-term story.

End with a markdown table summarising: surprise quality, expectation change, durability, revision support{", guidance direction (from the call), EPS-basis note" if call_section else ""}.""" + get_language_instruction()

        result = llm.invoke(prompt)
        return {"catalyst_report": result.content}

    return fundamentals_analyst_node
