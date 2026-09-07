"""News Catalyst Analyst (was: News Analyst).

Keeps the news tools and the tool loop — this is the one analyst allowed to
fetch, because catalyst integrity (novelty, duplication, contradiction) cannot
be judged from the packet's aggregates alone. It also receives the packet fact
sheet so its verdict is anchored to the same event every other agent debates.
"""

from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder

from v3.vendor.tradingagents_swing.agents.utils.agent_utils import (
    get_instrument_context_from_state,
    get_language_instruction,
    get_news,
)
from v3.vendor.tradingagents_swing.agents.utils.packet_context import (
    render_packet_for_prompt,
)


def create_news_analyst(llm):
    def news_analyst_node(state):
        current_date = state["trade_date"]
        instrument_context = get_instrument_context_from_state(state)
        packet_context = render_packet_for_prompt(state["packet"])

        tools = [get_news]

        system_message = (
            f"""You are the News Catalyst Analyst on an event-driven swing desk (20-60 trading day holds, PEAD drift horizon, long only). The desk is evaluating ONE specific catalyst, described in the candidate packet below.

{packet_context}

Use get_news(ticker, start_date, end_date) to pull the recent headlines around the event window, then answer, in order:

1. **Novelty**: Is this genuinely new information, or a rehash of something already reported earlier? Compare headline dates against the event timestamp.
2. **Direct relevance**: Do the headlines actually concern this catalyst, or is the news flow about something else (sector noise, unrelated corporate items)?
3. **Directional effect**: Taken together, does the news flow support upward continuation over the next 20-60 sessions, argue against it, or wash out?
4. **Expected digestion window**: Is this the kind of news the market digests in a day (a clean beat) or over weeks (guidance regime change, M&A)? Say which and why.
5. **Contradiction / reversal risk**: Any follow-up reporting, analyst pushback, or company statements that contradict the initial read of the event?
6. **EPS-basis check**: If the headlines describe a beat/raise while the packet's surprise is negative (or the reverse), flag **EPS-BASIS CONFLICT** explicitly: the packet's EPS fields are vendor GAAP-based and can diverge from the adjusted figures the market trades on (IPO stock-comp charges, ADR conversions). In a conflict, the packet surprise is UNVERIFIED — it must not be used as directional evidence in either direction; say which reading the market is actually trading.
7. **External price driver**: If this company's earnings power is dominated by an external traded price (a metal, crypto, oil, freight rates), name that driver and what it has done since the event — the packet cannot see it, and it will dominate the drift.

Do not re-estimate any number already in the packet; the packet values are final. Your contribution is the news-flow judgement around them."""
            + """ Make sure to append a Markdown table at the end of the report summarising: novelty, relevance, direction, digestion window, contradiction risk, EPS-basis conflict (yes/no), external driver (name or none). After the table, end the report with exactly one line reading either `EPS_BASIS_CONFLICT: TRUE` or `EPS_BASIS_CONFLICT: FALSE` — this exact token is machine-read by the safety gate; TRUE only when you found a genuine basis conflict as defined in point 6."""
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
                    " Today's date is {current_date}; treat it as 'now' for all analysis and tool-call date ranges. {instrument_context}\n"
                    "{system_message}",
                ),
                MessagesPlaceholder(variable_name="messages"),
            ]
        )

        prompt = prompt.partial(system_message=system_message)
        prompt = prompt.partial(tool_names=", ".join([tool.name for tool in tools]))
        prompt = prompt.partial(current_date=current_date)
        prompt = prompt.partial(instrument_context=instrument_context)

        chain = prompt | llm.bind_tools(tools)

        result = chain.invoke(state["messages"])

        report = ""

        if len(result.tool_calls) == 0:
            report = result.content

        return {
            "messages": [result],
            "news_catalyst_report": report,
        }

    return news_analyst_node
