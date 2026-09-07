# tradingagents_swing/graph/setup.py
#
# Swing topology (§8.9): packet-fed analysts connect directly (no tool loop);
# the News Catalyst Analyst keeps its tool node + msg-clear; the risk debate
# and both managers are unchanged; a deterministic SwingSafetyGate sits between
# the Portfolio Manager and END.

from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode

from v3.vendor.tradingagents_swing.agents import (
    create_aggressive_debator,
    create_bear_researcher,
    create_bull_researcher,
    create_conservative_debator,
    create_fundamentals_analyst,
    create_market_analyst,
    create_msg_delete,
    create_neutral_debator,
    create_news_analyst,
    create_portfolio_manager,
    create_research_manager,
    create_sentiment_analyst,
    create_trader,
)
from v3.vendor.tradingagents_swing.agents.utils.agent_states import AgentState

from .analyst_execution import build_analyst_execution_plan
from .conditional_logic import ConditionalLogic
from .safety_gate import create_safety_gate

# Every target a shared conditional router can return (upstream #1088).
DEBATE_PATH_MAP = {
    "Bull Researcher": "Bull Researcher",
    "Bear Researcher": "Bear Researcher",
    "Research Manager": "Research Manager",
}
RISK_ANALYSIS_PATH_MAP = {
    "Aggressive Analyst": "Aggressive Analyst",
    "Conservative Analyst": "Conservative Analyst",
    "Neutral Analyst": "Neutral Analyst",
    "Portfolio Manager": "Portfolio Manager",
}

SAFETY_GATE_NODE = "Swing Safety Gate"


class GraphSetup:
    """Handles the setup and configuration of the agent graph."""

    def __init__(
        self,
        quick_thinking_llm: Any,
        deep_thinking_llm: Any,
        tool_nodes: dict[str, ToolNode],
        conditional_logic: ConditionalLogic,
        swing_limits: dict[str, Any] | None = None,
    ):
        """Initialize with required components."""
        self.quick_thinking_llm = quick_thinking_llm
        self.deep_thinking_llm = deep_thinking_llm
        self.tool_nodes = tool_nodes
        self.conditional_logic = conditional_logic
        self.swing_limits = swing_limits

    def setup_graph(
        self, selected_analysts=("market", "fundamentals", "social", "news")
    ):
        """Set up and compile the swing committee workflow graph.

        Args:
            selected_analysts (list): Analyst types to include:
                - "market": Swing Technical Analyst (packet-fed)
                - "fundamentals": Catalyst Analyst (packet-fed)
                - "social": Positioning Analyst (packet-fed)
                - "news": News Catalyst Analyst (keeps news tools)
        """
        plan = build_analyst_execution_plan(selected_analysts)

        analyst_factories = {
            "market": lambda: create_market_analyst(self.quick_thinking_llm),
            "social": lambda: create_sentiment_analyst(self.quick_thinking_llm),
            "news": lambda: create_news_analyst(self.quick_thinking_llm),
            "fundamentals": lambda: create_fundamentals_analyst(self.quick_thinking_llm),
        }

        # Create researcher and manager nodes
        bull_researcher_node = create_bull_researcher(self.quick_thinking_llm)
        bear_researcher_node = create_bear_researcher(self.quick_thinking_llm)
        research_manager_node = create_research_manager(self.deep_thinking_llm)
        trader_node = create_trader(self.deep_thinking_llm)

        # Create risk analysis nodes
        aggressive_analyst = create_aggressive_debator(self.quick_thinking_llm)
        neutral_analyst = create_neutral_debator(self.quick_thinking_llm)
        conservative_analyst = create_conservative_debator(self.quick_thinking_llm)
        portfolio_manager_node = create_portfolio_manager(self.deep_thinking_llm)
        safety_gate_node = create_safety_gate(self.swing_limits)

        # Create workflow
        workflow = StateGraph(AgentState)

        # Add analyst nodes to the graph
        for spec in plan.specs:
            workflow.add_node(spec.agent_node, analyst_factories[spec.key]())
            if spec.tool_node is not None:
                workflow.add_node(spec.clear_node, create_msg_delete())
                workflow.add_node(spec.tool_node, self.tool_nodes[spec.key])

        # Add other nodes
        workflow.add_node("Bull Researcher", bull_researcher_node)
        workflow.add_node("Bear Researcher", bear_researcher_node)
        workflow.add_node("Research Manager", research_manager_node)
        workflow.add_node("Swing Trader", trader_node)
        workflow.add_node("Aggressive Analyst", aggressive_analyst)
        workflow.add_node("Neutral Analyst", neutral_analyst)
        workflow.add_node("Conservative Analyst", conservative_analyst)
        workflow.add_node("Portfolio Manager", portfolio_manager_node)
        workflow.add_node(SAFETY_GATE_NODE, safety_gate_node)

        # Define edges
        workflow.add_edge(START, plan.specs[0].agent_node)

        # Connect analysts in sequence; only tool-bearing analysts get a loop.
        for i, spec in enumerate(plan.specs):
            next_node = (
                plan.specs[i + 1].agent_node if i < len(plan.specs) - 1 else "Bull Researcher"
            )
            if spec.tool_node is not None:
                workflow.add_conditional_edges(
                    spec.agent_node,
                    getattr(self.conditional_logic, f"should_continue_{spec.key}"),
                    [spec.tool_node, spec.clear_node],
                )
                workflow.add_edge(spec.tool_node, spec.agent_node)
                workflow.add_edge(spec.clear_node, next_node)
            else:
                workflow.add_edge(spec.agent_node, next_node)

        # Both research-debate edges share the complete DEBATE_PATH_MAP (#1088).
        for debate_node in ("Bull Researcher", "Bear Researcher"):
            workflow.add_conditional_edges(
                debate_node,
                self.conditional_logic.should_continue_debate,
                DEBATE_PATH_MAP,
            )
        workflow.add_edge("Research Manager", "Swing Trader")
        workflow.add_edge("Swing Trader", "Aggressive Analyst")
        # All three risk edges share the complete RISK_ANALYSIS_PATH_MAP (#1088).
        for risk_node in ("Aggressive Analyst", "Conservative Analyst", "Neutral Analyst"):
            workflow.add_conditional_edges(
                risk_node,
                self.conditional_logic.should_continue_risk_analysis,
                RISK_ANALYSIS_PATH_MAP,
            )

        workflow.add_edge("Portfolio Manager", SAFETY_GATE_NODE)
        workflow.add_edge(SAFETY_GATE_NODE, END)

        return workflow
