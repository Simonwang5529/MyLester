"""Positioning Analyst (was: Sentiment Analyst).

Packet-fed for every number, plus live social tools (StockTwits, Reddit) for
the crowd-chatter read the packet cannot carry. Like the News Catalyst
Analyst's ``get_news`` (BUG-015), the social fetch is a deliberate
non-determinism carve-out — it never enters the packet or ``input_hash``.
The deprecated create_social_media_analyst alias is kept for import
compatibility with agents/__init__.py.
"""

from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder

from v3.vendor.tradingagents_swing.agents.utils.agent_utils import (
    get_instrument_context_from_state,
    get_language_instruction,
    get_reddit,
    get_stocktwits,
)
from v3.vendor.tradingagents_swing.agents.utils.packet_context import (
    render_packet_for_prompt,
)


def create_sentiment_analyst(llm):
    def sentiment_analyst_node(state):
        instrument_context = get_instrument_context_from_state(state)
        packet_context = render_packet_for_prompt(state["packet"])

        tools = [get_stocktwits, get_reddit]

        system_message = (
            f"""You are the Positioning Analyst on an event-driven swing desk. The desk holds positions for 20-60 trading days (PEAD drift horizon), long only.

{packet_context}

Your question is not whether the news is good — it is who already knows, and who is already positioned.

First, call get_stocktwits(ticker) and get_reddit(ticker) to read the live retail chatter. Treat it as noisy positioning evidence, not truth: message VOLUME and how one-sided the Bullish/Bearish tags are matter more than any individual thesis. If a source returns a placeholder or error, say the crowd read is unavailable from that source — absence of chatter data is not absence of chatter.

Then, grounding every numeric claim in the packet (pre-event relative strength, event-day reaction, duplicate news cluster count, revision breadth, novelty score), answer in order:

1. **Crowding**: How crowded does this trade look? Consider the pre-event run-up (RS vs SPY/sector over 5/20d before the event), how widely the story is carried (duplicate clusters), and how loud/one-sided the social chatter is.
2. **Expectations**: Was this outcome expected? A big beat after a big run-up may already be in the price; a beat against falling expectations may not.
3. **Sentiment shift**: Does the event-day reaction (gap, close location, volume z-score) indicate a genuine repricing or a fade of the initial move?
4. **Already-priced risk**: Give a categorical judgement — LOW / MODERATE / HIGH — on the probability that the move is already priced, with your reasoning.
5. **Squeeze / reversal risk**: Any signs the crowd is offside (e.g. weak close after a strong open suggests trapped longs; strong close after heavy pre-positioning suggests chase risk)? Retail euphoria on the social stream after the move is chase evidence, not confirmation.

Where a value reads n/a, say the input is unknown rather than assuming it is benign."""
            + """ End with a markdown table summarising: crowding, social chatter (loud/quiet/unavailable + skew), expectations, already-priced (LOW/MODERATE/HIGH), squeeze/reversal risk."""
            + get_language_instruction()
        )

        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    "You are a helpful AI assistant, collaborating with other assistants."
                    " Use the provided tools to progress towards answering the question."
                    " If you are unable to fully answer, that's OK; another assistant with different tools"
                    " will help where you left off. Execute what you can to make progress."
                    " You have access to the following tools: {tool_names}."
                    " Today's date is {current_date}; treat it as 'now' for all analysis. {instrument_context}\n"
                    "{system_message}",
                ),
                MessagesPlaceholder(variable_name="messages"),
            ]
        )

        prompt = prompt.partial(system_message=system_message)
        prompt = prompt.partial(tool_names=", ".join([tool.name for tool in tools]))
        prompt = prompt.partial(current_date=state["trade_date"])
        prompt = prompt.partial(instrument_context=instrument_context)

        chain = prompt | llm.bind_tools(tools)

        result = chain.invoke(state["messages"])

        report = ""

        if len(result.tool_calls) == 0:
            report = result.content

        return {
            "messages": [result],
            "positioning_report": report,
        }

    return sentiment_analyst_node


# deprecated alias kept for back-compat with agents/__init__.py
create_social_media_analyst = create_sentiment_analyst
