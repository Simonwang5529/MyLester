"""Background thinking layer.

This is NOT a chat interface. It uses OpenAI as a silent reasoning engine for
tasks that need judgment rather than calculation:

1. research_synthesis  — read raw news+analyst data, output a structured verdict
2. gem_rationale       — explain WHY a hidden gem is interesting in plain language
3. rebalance_decision  — given portfolio drift, should you rebalance now or wait?
4. scenario_narrative  — translate a stress-test result into actionable language

All functions return structured dicts, not conversation text.
Falls back gracefully if no LLM key is set.

Delegates to ai_synthesis._call / _call_thinking to keep a single implementation.
"""
from __future__ import annotations

import json
import os
from typing import Any

from mypeice.agents.investment.ai_synthesis import _call, _call_thinking, _llm_provider


def synthesize_dynamic_sleeve(candidates: list[dict[str, Any]]) -> dict[str, Any]:
    """Synthesize dynamic portfolio candidates from score + news data."""
    system = (
        "You are a portfolio analyst. Evaluate dynamic portfolio candidates. "
        "Return ONLY valid JSON with keys: stance, summary, candidates. "
        "candidates must be a list with ticker, verdict, reason, risks. "
        "Verdict must be one of buy, watch, avoid. Be concise and grounded in the provided data."
    )
    user = (
        "Evaluate only the provided candidates for the displayed target weights. "
        "A buy verdict means the candidate is acceptable for this plan now; "
        "watch or avoid means do not deploy fresh cash to it now.\n"
        f"Candidate data: {json.dumps(candidates)[:9000]}\n"
        "Respond with JSON only."
    )
    raw = _call(system, user, max_tokens=500)
    if raw:
        try:
            parsed = json.loads(raw)
            parsed["raw_used"] = True
            parsed["provider"] = _llm_provider()
            parsed["buying_allowed"] = True
            return parsed
        except (json.JSONDecodeError, KeyError):
            pass
    return _fallback_dynamic_sleeve(candidates)


def _fallback_dynamic_sleeve(candidates: list[dict[str, Any]]) -> dict[str, Any]:
    rows = []
    for item in candidates:
        score = float(item.get("total_score") or 0)
        bullish = int(item.get("news_bullish") or 0)
        bearish = int(item.get("news_bearish") or 0)
        rows.append({
            "ticker": item.get("ticker"),
            "verdict": "watch",
            "reason": (
                f"Score {score:.2f}; news balance {bullish} bullish vs {bearish} bearish, "
                "but AI judgment is unavailable."
            ),
            "risks": ["Watch-only fallback; configure an LLM key before buying."],
        })
    return {
        "stance": "watch_only",
        "summary": (
            "Dynamic sleeve ranked by data, but AI judgment is unavailable; "
            "treat as watch-only."
        ),
        "candidates": rows,
        "raw_used": False,
        "provider": "fallback",
        "buying_allowed": False,
    }


# ── 1. Research synthesis ─────────────────────────────────────────────────────

def synthesize_research(ticker: str, news_items: list[dict], analyst_data: dict) -> dict[str, Any]:
    """Read raw news + analyst data and return a structured verdict.

    Returns:
        {verdict: "buy/hold/watch/avoid", confidence: "high/medium/low",
         key_reason: str, risks: [str], catalysts: [str], raw_used: bool}
    """
    system = (
        "You are a quant analyst assistant. Given raw news headlines and analyst data for a stock, "
        "return ONLY valid JSON with these keys: "
        "verdict (one of: buy, hold, watch, avoid), "
        "confidence (high/medium/low), "
        "key_reason (one sentence, max 20 words), "
        "risks (list of up to 3 short strings), "
        "catalysts (list of up to 3 short strings). "
        "No markdown, no explanation outside the JSON object."
    )
    headlines = [item.get("title", "") for item in news_items[:8]]
    targets = analyst_data.get("price_targets", {})
    user = (
        f"Stock: {ticker}\n"
        f"News headlines: {json.dumps(headlines)}\n"
        f"Analyst price targets: {json.dumps(targets)}\n"
        "Respond with JSON only."
    )
    raw = _call(system, user, max_tokens=300)
    if raw is None:
        return _fallback_research(ticker, news_items, analyst_data)
    try:
        parsed = json.loads(raw)
        parsed["raw_used"] = True
        parsed["ticker"] = ticker
        return parsed
    except (json.JSONDecodeError, KeyError):
        return _fallback_research(ticker, news_items, analyst_data)


def _fallback_research(ticker: str, news_items: list, analyst_data: dict) -> dict[str, Any]:
    """Rule-based fallback when Claude is unavailable."""
    bullish = sum(1 for n in news_items if n.get("sentiment") == "bullish")
    bearish = sum(1 for n in news_items if n.get("sentiment") == "bearish")
    target = analyst_data.get("price_targets", {}).get("targetMeanPrice")
    verdict = "hold"
    if bullish > bearish + 1:
        verdict = "buy"
    elif bearish > bullish + 1:
        verdict = "watch"
    return {
        "ticker": ticker,
        "verdict": verdict,
        "confidence": "low",
        "key_reason": f"{bullish} bullish vs {bearish} bearish signals in recent news.",
        "risks": ["Limited data — no API key configured for deep research."],
        "catalysts": [
            f"Analyst mean target: ${target:.2f}"
            if target
            else "No analyst target available."
        ],
        "raw_used": False,
    }


# ── 2. Gem rationale ─────────────────────────────────────────────────────────

def explain_gem(gem: dict[str, Any]) -> str:
    """One-sentence plain-English explanation of why a hidden gem scored high."""
    system = (
        "You are a stock analyst. Given scored candidate data, write exactly ONE sentence "
        "(max 25 words) explaining why this stock is interesting right now. "
        "Be specific — mention the actual numbers. No hedging language."
    )
    user = (
        f"Ticker: {gem.get('ticker')}\n"
        f"90-day momentum: {gem.get('momentum_90d', 0):.1%}\n"
        f"Analyst target upside: {gem.get('target_upside', 0):.1%}\n"
        f"Sentiment: {gem.get('sentiment')}\n"
        f"Score: {gem.get('score')}/100\n"
        "Write one sentence only."
    )
    result = _call(system, user, max_tokens=60)
    return result or gem.get("why", "Watchlist candidate with mixed signal.")


# ── 3. Rebalancing decision ───────────────────────────────────────────────────

def should_rebalance(
    portfolio_summary: dict[str, Any],
    target_weights: dict[str, float],
    cash_available: float,
) -> dict[str, Any]:
    """Claude reasons about whether NOW is a good time to rebalance."""
    system = (
        "You are a portfolio manager. Given current allocation vs targets and available cash, "
        "return ONLY JSON with: "
        "action (one of: rebalance_now, wait, partial_rebalance), "
        "reason (one sentence max 25 words), "
        "urgency (high/medium/low)."
        "No markdown."
    )
    positions = portfolio_summary.get("positions", [])
    total = portfolio_summary.get("total_value", 1)
    current_weights = {
        p["ticker"]: round(p["current_value"] / total, 3)
        for p in positions if total > 0
    }
    drifts = {
        t: round(current_weights.get(t, 0) - target_weights.get(t, 0), 3)
        for t in set(list(current_weights) + list(target_weights))
    }
    user = (
        f"Current weights: {json.dumps(current_weights)}\n"
        f"Target weights: {json.dumps(target_weights)}\n"
        f"Drift (current - target): {json.dumps(drifts)}\n"
        f"Cash available: ${cash_available:,.0f}\n"
        "Respond with JSON only."
    )
    raw = _call(system, user, max_tokens=150)
    if raw:
        try:
            result = json.loads(raw)
            result["drifts"] = drifts
            return result
        except (json.JSONDecodeError, KeyError):
            pass
    # Fallback: rule-based
    max_drift = max(abs(v) for v in drifts.values()) if drifts else 0
    action = "rebalance_now" if max_drift > 0.07 else "wait"
    return {
        "action": action,
        "reason": f"Largest drift is {max_drift:.1%}. Threshold is 7%.",
        "urgency": "high" if max_drift > 0.10 else "low",
        "drifts": drifts,
    }


# ── 4. Scenario narrative ─────────────────────────────────────────────────────

def narrate_scenario(scenario_result: dict[str, Any], user_context: dict[str, Any]) -> str:
    """Translate a stress-test result into plain-language action guidance."""
    system = (
        "You are a financial advisor. Given a portfolio stress test result for a "
        "Chinese F-1 student "
        "investor with NRA tax status, write 2-3 sentences of action guidance. "
        "Be direct. Focus on what they should DO, not just what might happen."
    )
    loss = scenario_result.get("portfolio_loss", 0)
    drop_pct = scenario_result.get("portfolio_drop_pct", 0)
    current = scenario_result.get("current_portfolio_value", 0)
    tuition = user_context.get("tuition_protected", 25000)
    user = (
        f"Scenario: {scenario_result.get('scenario')}\n"
        f"Portfolio loss: ${loss:,.0f} ({drop_pct:.1f}%)\n"
        f"Portfolio value would drop from ${current:,.0f} to "
        f"${scenario_result.get('stressed_portfolio_value', 0):,.0f}\n"
        f"Tuition is protected in SGOV: ${tuition:,.0f} (not affected)\n"
        f"Investment goal: $200,000 in 10 years\n"
        "Write 2-3 sentences of action guidance."
    )
    result = _call(system, user, max_tokens=120)
    return result or (
        f"In this scenario your portfolio drops ${abs(loss):,.0f} ({abs(drop_pct):.1f}%). "
        f"Your tuition in SGOV is safe. "
        f"If this happens, do not sell — historically markets recover within 12-24 months."
    )
