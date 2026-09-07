"""Swing Trader: turns the research verdict into a concrete SwingTradePlan."""

from __future__ import annotations

import functools

from langchain_core.messages import AIMessage

from v3.vendor.tradingagents_swing.agents.schemas import (
    SwingTradePlan,
    render_swing_trade_plan,
)
from v3.vendor.tradingagents_swing.agents.utils.agent_utils import (
    get_instrument_context_from_state,
    get_language_instruction,
)
from v3.vendor.tradingagents_swing.agents.utils.packet_context import (
    render_packet_for_prompt,
)
from v3.vendor.tradingagents_swing.agents.utils.structured import (
    bind_structured,
    invoke_structured_with_payload,
)


def create_trader(llm):
    structured_llm = bind_structured(llm, SwingTradePlan, "Swing Trader")

    def trader_node(state, name):
        company_name = state["company_of_interest"]
        instrument_context = get_instrument_context_from_state(state)
        packet_context = render_packet_for_prompt(state["packet"])
        investment_plan = state["investment_plan"]
        portfolio_context = state.get("portfolio_context", "") or "No open positions reported."

        messages = [
            {
                "role": "system",
                "content": (
                    "You are the PEAD Trader on a post-event drift desk. You hold positions for\n"
                    "20-60 trading days, long only, harvesting the systematic drift that follows\n"
                    "positive earnings and revision surprises. You turn the committee's research\n"
                    "verdict into a drift plan.\n\n"
                    "The event-day tape (close location, VWAP, gap, volume z) is entry-day\n"
                    "background, never the thesis. The thesis is the quality and magnitude of the\n"
                    "surprise and whether subsequent analyst revisions, guidance, and filings\n"
                    "follow through on it.\n\n"
                    "Rules:\n"
                    "- Entry is immediate at the current transactable price. "
                    "Do not construct entry zones, pullback levels, or no-chase lines.\n"
                    "  Any reward/risk statement must be computed from the current price.\n"
                    "- Do not set a price target. The exit is time-based — default 20 trading\n"
                    "  days, extendable to 60 only with a stated reason, and never through the\n"
                    "  next scheduled report — plus your kill conditions.\n"
                    "- State kill conditions in the invalidation field as observable events\n"
                    "  (e.g. 30d revision breadth turns negative, guidance cut, adverse filing),\n"
                    "  not intraday price lines.\n"
                    "- Do not set stop_price: the desk computes the disaster stop mechanically\n"
                    "  (2.5x ATR14 or -15%, whichever is tighter).\n"
                    "- position_size is a bucket (SMALL/MEDIUM/LARGE); the account maps it to\n"
                    "  notional."
                    + get_language_instruction()
                ),
            },
            {
                "role": "user",
                "content": (
                    f"Candidate: {company_name}. {instrument_context}\n\n"
                    f"{packet_context}\n\n"
                    f"Research Manager verdict:\n{investment_plan}\n\n"
                    f"Swing technical report:\n{state['technical_report']}\n\n"
                    f"Catalyst report:\n{state['catalyst_report']}\n\n"
                    f"Positioning report:\n{state['positioning_report']}\n\n"
                    f"News catalyst report:\n{state['news_catalyst_report']}\n\n"
                    f"Current portfolio context:\n{portfolio_context}\n\n"
                    "Produce the drift plan. If the verdict was NO_TRADE or the "
                    "surprise does not merit a 20-60 day hold, return action NO_TRADE "
                    "or WATCH with the reason in the thesis — do not force a trade."
                ),
            },
        ]

        plan_obj, trader_plan = invoke_structured_with_payload(
            structured_llm,
            llm,
            messages,
            render_swing_trade_plan,
            "Swing Trader",
        )

        return {
            "messages": [AIMessage(content=trader_plan)],
            "trader_investment_plan": trader_plan,
            "swing_trade_plan": plan_obj.model_dump(mode="json") if plan_obj else {},
            "sender": name,
        }

    return functools.partial(trader_node, name="Swing Trader")
