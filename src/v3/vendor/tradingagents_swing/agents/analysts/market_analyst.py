"""Swing Technical Analyst (was: Market Analyst).

Packet-fed: reads the frozen CandidatePacket instead of pulling data through
tools. The LLM's job is interpretation of pre-computed structure, not data
retrieval — which is why there is no bind_tools here.
"""

from v3.vendor.tradingagents_swing.agents.utils.agent_utils import (
    get_instrument_context_from_state,
    get_language_instruction,
)
from v3.vendor.tradingagents_swing.agents.utils.packet_context import (
    render_packet_for_prompt,
)


def create_market_analyst(llm):
    def market_analyst_node(state):
        instrument_context = get_instrument_context_from_state(state)
        packet_context = render_packet_for_prompt(state["packet"])

        prompt = f"""You are the Swing Technical Analyst on an event-driven swing desk. The desk holds positions for 20-60 trading days (PEAD drift horizon), long only. Today is {state["trade_date"]}. {instrument_context}

{packet_context}

Using ONLY the numbers above (ATR, volume, gap, VWAP distance, moving-average distance, recent highs/lows, relative strength, market/sector regime), write a focused technical report answering, in order:

1. **Structure read**: Is this tape showing continuation, a pullback opportunity, a breakout, or overextension? Commit to one primary read and say what in the numbers supports it.
2. **Key price structure**: Which levels matter for the next 20-60 sessions — the gap fill level (prior close), the event-day low/high, the VWAP, the prior 20d high? Name the specific levels from the packet.
3. **Preferred entry style**: Given the structure, should an entry be taken immediately, on a pullback toward a named level, or on a breakout above a named level? If the tape is too extended for any entry, say so.
4. **Short-term invalidation**: What price behaviour inside the holding window would prove the structure read wrong (e.g. a close back below the event-day low, gap fill on rising volume)?

Ground every claim in a number from the packet. Where a value reads n/a, treat that input as unknown and say how it limits your read. Do not discuss fundamentals, sentiment, or news content — other analysts own those. Do not give a final buy/sell call — that is the committee's job.

End with a markdown table summarising: primary read, key levels, preferred entry style, invalidation trigger.""" + get_language_instruction()

        result = llm.invoke(prompt)
        return {"technical_report": result.content}

    return market_analyst_node
