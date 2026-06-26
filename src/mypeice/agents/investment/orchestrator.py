"""LLM Tool Orchestrator.

This is NOT a chat interface. It is a background reasoning engine that:
1. Receives a structured request (user question + context)
2. Decides which tools to call (via Claude or OpenAI)
3. Executes the tools using existing service methods
4. Synthesizes a final structured recommendation
5. Saves the full decision trace to the database

The existing regex-based chat layer is untouched.
This orchestrator is called explicitly for high-value decisions
(allocation, research, risk check) that benefit from LLM judgment.

Supports two models:
- claude-haiku-4-5-20251001  (Anthropic)    — default, fast, cheap
- gpt-5-mini              (OpenAI)      — cost-efficient reasoning

Both support tool use / function calling. The orchestrator is model-agnostic.
"""
from __future__ import annotations

import json
import os
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from mypeice.agents.investment.tool_registry import TOOLS

# ── User context for Simon ─────────────────────────────────────────────────────
SYSTEM_PROMPT = """You are an investment analysis engine for Simon, a Chinese F-1 student
in the US investing via Charles Schwab. You are NOT a chat assistant.

Simon's profile:
- Tax status: NRA (Non-Resident Alien). Capital gains generally 0% US federal tax.
  Dividends: 10% withholding (China treaty). File Form 1040-NR.
- Investment goal: $200,000 in 7-10 years from $40,000
- Portfolio: QQQ (50%) + NVDA + MSFT + GOOGL
- Tuition $25,000 protected in SGOV — DO NOT include in investment decisions
- Risk tolerance: moderate-aggressive. Can hold through -30% drawdown.
- Monthly DCA target: $300-500

Your job:
1. Call the relevant tools to gather facts
2. Return a structured JSON recommendation with these fields:
   - summary: one sentence plain English answer
   - action: "buy" | "hold" | "sell" | "wait" | "set_alert" | "rebalance" | "no_action"
   - amount_usd: dollar amount if action involves cash (null otherwise)
   - tickers: list of tickers involved
   - reasoning: list of 3-5 bullet points explaining the decision
   - risks: list of up to 3 specific risks to watch
   - confidence: "high" | "medium" | "low"
   - data_sources: list of tool names called

Rules you must follow:
- Never claim to guarantee returns
- If a position is already overweight, do not recommend buying more
- Always call research_ticker before recommending a buy
- Always call run_stress_test if the user asks about risk or worst case
- If data is insufficient, set confidence to "low" and say so
- Respond ONLY with valid JSON. No markdown, no explanation outside JSON.
"""


class Orchestrator:
    """LLM-powered tool router and recommendation engine."""

    def __init__(
        self,
        *,
        services: dict[str, Any],
        model: str = "claude-haiku-4-5-20251001",
        trace_store: Any | None = None,
    ) -> None:
        """
        services: dict mapping service names to service instances.
            Expected keys: price_service, portfolio_service, research_service,
                           allocation_service, alert_service, trade_service,
                           earnings_service, snapshot_service
        model: claude-haiku-4-5-20251001 | claude-sonnet-4-6 | gpt-5-mini | gpt-4.1-mini | gpt-4o
        trace_store: optional InvestmentStore for saving decision traces
        """
        self.services = services
        self.model = model
        self.trace_store = trace_store
        self._run_cache: dict[str, Any] = {}
        self._tool_callables = self._build_tool_callables()

    # ── Main entry point ───────────────────────────────────────────────────────

    def run(self, question: str, extra_context: str = "") -> dict[str, Any]:
        """Process a question, call tools, return structured recommendation.

        Returns:
            {summary, action, amount_usd, tickers, reasoning, risks,
             confidence, data_sources, tool_calls_made, raw_llm_output}
        """
        decision_id = str(uuid.uuid4())
        started_at = datetime.now(timezone.utc).isoformat()
        tool_calls_made: list[dict[str, Any]] = []
        self._run_cache.clear()

        user_content = question
        if extra_context:
            user_content = f"{question}\n\nContext: {extra_context}"

        try:
            result = self._run_with_tools(user_content, tool_calls_made)
        except Exception as exc:
            result = self._error_result(str(exc))

        result["decision_id"] = decision_id
        result["question"] = question
        result["tool_calls_made"] = tool_calls_made
        result["model_used"] = self.model

        self._save_decision(decision_id, question, tool_calls_made, result, started_at)
        return result

    # ── Model dispatch ─────────────────────────────────────────────────────────

    def _run_with_tools(
        self,
        user_content: str,
        tool_calls_made: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if self.model.startswith("claude"):
            return self._run_claude(user_content, tool_calls_made)
        if self.model.startswith("gpt"):
            return self._run_openai(user_content, tool_calls_made)
        raise ValueError(f"Unsupported model: {self.model}")

    def _run_claude(
        self,
        user_content: str,
        tool_calls_made: list[dict[str, Any]],
    ) -> dict[str, Any]:
        try:
            import anthropic
        except ImportError:
            raise RuntimeError("pip install anthropic to use Claude orchestration.") from None

        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            raise RuntimeError("ANTHROPIC_API_KEY not set.")

        client = anthropic.Anthropic(api_key=api_key)
        messages: list[dict[str, Any]] = [{"role": "user", "content": user_content}]

        # Agentic loop: run until end_turn or max 5 tool rounds
        for _ in range(5):
            response = client.messages.create(
                model=self.model,
                max_tokens=2048,
                system=SYSTEM_PROMPT,
                tools=TOOLS,  # type: ignore[arg-type]
                messages=messages,  # type: ignore[arg-type]
            )

            if response.stop_reason == "end_turn":
                raw_text = "".join(
                    block.text for block in response.content
                    if hasattr(block, "text")
                )
                return self._parse_json_output(raw_text)

            # Collect and execute tool calls
            tool_results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                tool_name = block.name
                tool_input = block.input
                tool_output = self._execute_tool(tool_name, tool_input)
                tool_calls_made.append({
                    "tool": tool_name,
                    "input": tool_input,
                    "output_summary": str(tool_output)[:300],
                })
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": json.dumps(tool_output),
                })

            messages.append({"role": "assistant", "content": response.content})
            messages.append({"role": "user", "content": tool_results})

        return self._error_result("Max tool rounds exceeded.")

    def _run_openai(
        self,
        user_content: str,
        tool_calls_made: list[dict[str, Any]],
    ) -> dict[str, Any]:
        try:
            from openai import OpenAI
        except ImportError:
            raise RuntimeError("pip install openai to use OpenAI orchestration.") from None

        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY not set.")

        client = OpenAI(api_key=api_key)
        # Convert Anthropic-style tool schema to OpenAI function format
        openai_tools = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["input_schema"],
                },
            }
            for t in TOOLS
        ]
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ]

        for _ in range(5):
            response = client.chat.completions.create(
                model=self.model,
                messages=messages,
                tools=openai_tools,
                tool_choice="auto",
                response_format={"type": "json_object"},
            )  # type: ignore[call-overload]
            choice = response.choices[0]

            if choice.finish_reason == "stop":
                raw_text = choice.message.content or "{}"
                return self._parse_json_output(raw_text)

            if choice.finish_reason == "tool_calls":
                tool_messages: list[dict[str, Any]] = []
                for tc in (choice.message.tool_calls or []):
                    tool_name = tc.function.name
                    tool_input = json.loads(tc.function.arguments or "{}")
                    tool_output = self._execute_tool(tool_name, tool_input)
                    tool_calls_made.append({
                        "tool": tool_name,
                        "input": tool_input,
                        "output_summary": str(tool_output)[:300],
                    })
                    tool_messages.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps(tool_output),
                    })
                messages.append(choice.message)  # type: ignore[arg-type]
                messages.extend(tool_messages)

        return self._error_result("Max tool rounds exceeded.")

    # ── Tool execution ─────────────────────────────────────────────────────────

    def _execute_tool(self, name: str, params: dict[str, Any]) -> Any:
        fn = self._tool_callables.get(name)
        if fn is None:
            return {"error": f"Unknown tool: {name}"}
        try:
            return fn(**params)
        except Exception as exc:
            return {"error": str(exc), "tool": name, "params": params}

    def _cached_portfolio_summary(self, refresh_prices: bool = True) -> dict[str, Any]:
        port = self.services.get("portfolio_service")
        if port is None:
            raise RuntimeError("portfolio_service is not configured.")
        cache_key = f"portfolio_summary:{refresh_prices}"
        cached = self._run_cache.get(cache_key)
        if cached is not None:
            return cached
        summary = port.get_portfolio_summary(refresh_prices=refresh_prices)
        self._run_cache[cache_key] = summary
        return summary

    def _build_tool_callables(self) -> dict[str, Callable]:
        """Wire tool names to actual service methods."""
        svc = self.services
        callables: dict[str, Callable] = {}

        if ps := svc.get("price_service"):
            callables["get_current_price"] = lambda ticker: ps.get_current_price(ticker)

        if svc.get("portfolio_service") is not None:
            callables["get_portfolio_summary"] = lambda: self._cached_portfolio_summary(True)

        if rs := svc.get("research_service"):
            callables["research_ticker"] = lambda ticker: rs.build_research_brief(ticker)

        if alloc := svc.get("allocation_service"):
            if svc.get("portfolio_service") is not None:
                def _recommend(cash_available: float = 0) -> dict:
                    summary = self._cached_portfolio_summary(True)
                    return alloc.recommend_allocation(summary, cash_available=cash_available)
                callables["recommend_allocation"] = _recommend

        if svc.get("portfolio_service") is not None:
            from mypeice.agents.investment.scenarios import run_scenario

            def _stress(
                scenario_key: str | None = None,
                custom_sp500_drop: float | None = None,
            ) -> dict:
                summary = self._cached_portfolio_summary(True)
                positions = summary.get("positions", [])
                return run_scenario(
                    positions=positions,
                    scenario_key=scenario_key,
                    custom_sp500_drop=custom_sp500_drop,
                )
            callables["run_stress_test"] = _stress

        if earn := svc.get("earnings_service"):
            if svc.get("portfolio_service") is not None:
                def _calendar() -> dict:
                    summary = self._cached_portfolio_summary(False)
                    tickers = [p["ticker"] for p in summary.get("positions", [])]
                    return earn.full_calendar(tickers, days_ahead=60)
                callables["get_earnings_calendar"] = _calendar

        if tax_svc := svc.get("trade_service"):
            from mypeice.agents.investment.tax import (
                calculate_capital_gains_tax,
                calculate_dividend_tax,
            )

            def _tax(gains: float, holding_days: int, dividends: float = 0) -> dict:
                cg = calculate_capital_gains_tax(gains, holding_days)
                div = calculate_dividend_tax(dividends) if dividends else {}
                return {"capital_gains": cg, "dividends": div}
            callables["calculate_tax"] = _tax

            def _realized_pnl(year: int | None = None) -> dict:
                return tax_svc.realized_pnl_summary(year=year)
            callables["get_realized_pnl"] = _realized_pnl

        if al := svc.get("alert_service"):
            callables["get_active_alerts"] = lambda: al.list_active_alerts()
            callables["set_price_alert"] = (
                lambda ticker, target_price, condition="above", note="":
                al.set_price_alert(ticker, target_price, condition, note)
            )

        if svc.get("portfolio_service") is not None:
            from mypeice.agents.investment.calculator import project_to_goal

            def _goal(
                monthly_contribution: float = 500,
                assumed_annual_return: float = 0.12,
            ) -> dict:
                summary = self._cached_portfolio_summary(False)
                current_value = float(summary.get("total_value") or 0)
                return project_to_goal(
                    current_value=current_value,
                    target_value=200000,
                    years_remaining=10,
                    monthly_contribution=monthly_contribution,
                    assumed_annual_return=assumed_annual_return,
                )
            callables["project_to_goal"] = _goal

        return callables

    # ── Helpers ────────────────────────────────────────────────────────────────

    @staticmethod
    def _parse_json_output(raw: str) -> dict[str, Any]:
        """Extract JSON from model output, with fallback."""
        raw = raw.strip()
        # Strip markdown code fence if present
        if raw.startswith("```"):
            lines = raw.split("\n")
            raw = "\n".join(lines[1:-1] if lines[-1] == "```" else lines[1:])
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return {
                "summary": raw[:500],
                "action": "no_action",
                "amount_usd": None,
                "tickers": [],
                "reasoning": ["Could not parse structured output from model."],
                "risks": [],
                "confidence": "low",
                "data_sources": [],
            }

    @staticmethod
    def _error_result(msg: str) -> dict[str, Any]:
        return {
            "summary": f"Orchestration error: {msg}",
            "action": "no_action",
            "amount_usd": None,
            "tickers": [],
            "reasoning": [msg],
            "risks": ["System error — verify configuration."],
            "confidence": "low",
            "data_sources": [],
        }

    def _save_decision(
        self,
        decision_id: str,
        question: str,
        tool_calls: list[dict],
        result: dict,
        started_at: str,
    ) -> None:
        if self.trace_store is None:
            return
        try:
            with self.trace_store.connect() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS decisions (
                        id              TEXT PRIMARY KEY,
                        question        TEXT NOT NULL,
                        tool_calls_json TEXT NOT NULL,
                        result_json     TEXT NOT NULL,
                        action          TEXT NOT NULL,
                        confidence      TEXT NOT NULL,
                        model_used      TEXT NOT NULL,
                        started_at      TEXT NOT NULL,
                        created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO decisions
                        (id, question, tool_calls_json, result_json, action,
                         confidence, model_used, started_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        decision_id,
                        question,
                        json.dumps(tool_calls),
                        json.dumps(result),
                        str(result.get("action", "unknown")),
                        str(result.get("confidence", "low")),
                        self.model,
                        started_at,
                    ),
                )
        except Exception:
            pass  # never let tracing break the main flow
