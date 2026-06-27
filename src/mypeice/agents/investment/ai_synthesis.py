"""Centralized AI synthesis module for portfolio decisions.

Provider: OpenAI primary, Anthropic fallback.

Model selection via env vars (already set in .env):
  OPENAI_BACKGROUND_MODEL — fast background tasks   default: gpt-4.1-mini
  ORCHESTRATOR_MODEL      — heavy synthesis/routing  default: gpt-4.1-mini
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any

from mypeice.agents.investment.shared_market_context import (
    apply_reasoning_lens,
    build_shared_market_context,
)

_OPENAI_MODEL = os.getenv("OPENAI_BACKGROUND_MODEL", "gpt-4.1-mini")
_OPENAI_HEAVY_MODEL = os.getenv("ORCHESTRATOR_MODEL", "gpt-4.1-mini")
_ANTHROPIC_MODEL = "claude-haiku-4-5-20251001"


# ── LLM helpers ──────────────────────────────────────────────────────────────

def _openai_call(model: str, system: str, user: str, max_tokens: int) -> str | None:
    openai_key = os.getenv("OPENAI_API_KEY")
    if not openai_key:
        return None
    try:
        from openai import OpenAI  # noqa: PLC0415
        client = OpenAI(api_key=openai_key)
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
        )
        return (response.choices[0].message.content or "").strip()
    except Exception:
        return None


def _anthropic_fallback(system: str, user: str, max_tokens: int) -> str | None:
    try:
        import anthropic  # type: ignore[import-untyped]  # noqa: PLC0415
        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            return None
        client = anthropic.Anthropic(api_key=api_key)
        msg = client.messages.create(
            model=_ANTHROPIC_MODEL,
            max_tokens=max_tokens,
            messages=[{"role": "user", "content": user}],
            system=system,
        )
        return msg.content[0].text.strip()
    except Exception:
        return None


def _call(system: str, user: str, max_tokens: int = 512) -> str | None:
    """Fast background call using OPENAI_BACKGROUND_MODEL (gpt-4.1-mini)."""
    return _openai_call(_OPENAI_MODEL, system, user, max_tokens) or _anthropic_fallback(system, user, max_tokens)


def _call_thinking(system: str, user: str, max_tokens: int = 1024) -> str | None:
    """Heavy synthesis call using ORCHESTRATOR_MODEL (gpt-5-mini)."""
    return _openai_call(_OPENAI_HEAVY_MODEL, system, user, max_tokens) or _anthropic_fallback(system, user, max_tokens)


def _llm_provider() -> str:
    if os.getenv("OPENAI_API_KEY"):
        return "openai"
    if os.getenv("ANTHROPIC_API_KEY"):
        return "anthropic"
    return "fallback"


# ── Safe field accessors ──────────────────────────────────────────────────────

def _ta_field(ta: Any, field: str, default: Any = None) -> Any:
    """Safely read a field from a TickerAnalysis dataclass or dict."""
    if ta is None:
        return default
    if isinstance(ta, dict):
        return ta.get(field, default)
    return getattr(ta, field, default)


def _fm_field(fm: Any, field: str, default: Any = None) -> Any:
    """Safely read a field from a FilingMetrics dataclass or dict."""
    if fm is None:
        return default
    if isinstance(fm, dict):
        return fm.get(field, default)
    return getattr(fm, field, default)


# ── CoreAdjustment dataclass ──────────────────────────────────────────────────

@dataclass
class CoreAdjustment:
    ticker: str
    original_score: float
    adjustment_factor: float   # 0.7–1.0, capped at 1.0 (can only nudge down)
    adjusted_score: float      # original_score * adjustment_factor
    rationale: str             # one sentence
    flags: list[str]           # e.g. ["accounting_concern", "weak_guidance"]


# ── Core selection synthesis ──────────────────────────────────────────────────

def synthesize_core_selection(
    scored: list[dict[str, Any]],
    ticker_analyses: dict[str, Any],   # ticker → TickerAnalysis (dataclass or dict)
    filing_metrics: dict[str, Any],    # ticker → FilingMetrics (dataclass or dict)
) -> list[CoreAdjustment]:
    """
    For each candidate in scored, ask the LLM to review news signal + filing flags
    and return an adjustment_factor (0.7–1.0) plus rationale.

    Returns CoreAdjustment list sorted by adjusted_score descending.
    On any failure, returns original scores with adjustment_factor=1.0.
    """
    def _fallback(scored: list[dict[str, Any]]) -> list[CoreAdjustment]:
        result = []
        for item in scored:
            ticker = item.get("ticker", "")
            score = float(item.get("total_score") or 0)
            result.append(CoreAdjustment(
                ticker=ticker,
                original_score=score,
                adjustment_factor=1.0,
                adjusted_score=score,
                rationale="",
                flags=[],
            ))
        result.sort(key=lambda x: x.adjusted_score, reverse=True)
        return result

    # Build compact payload
    payload = []
    for item in scored:
        ticker = item.get("ticker", "")
        ta = ticker_analyses.get(ticker)
        fm = filing_metrics.get(ticker)

        key_facts_raw = _ta_field(ta, "key_facts", [])
        entry = {
            "ticker": ticker,
            "total_score": item.get("total_score"),
            "signal": _ta_field(ta, "signal", None),
            "confidence": _ta_field(ta, "confidence", None),
            "key_facts": key_facts_raw[:3] if isinstance(key_facts_raw, list) else [],
            "action_flag": _ta_field(ta, "action_flag", None),
            "revenue_yoy": _fm_field(fm, "revenue_yoy", None),
            "filing_flags": _fm_field(fm, "flags", []),
        }
        # Serialize signal enum if needed
        if hasattr(entry["signal"], "value"):
            entry["signal"] = entry["signal"].value
        payload.append(entry)

    system = (
        "You are a portfolio analyst reviewing core slot candidates (大仓). "
        "For each ticker, return adjustment_factor (0.70–1.00, where 1.0 = no concern, "
        "lower = concern) plus one-sentence rationale and list of flags. "
        "Never amplify — max is 1.0. "
        "Return JSON array only. Each element must have: "
        "ticker, adjustment_factor, rationale, flags."
    )
    user = (
        f"Core candidates: {json.dumps(payload)[:8000]}\n"
        "Return JSON array only."
    )

    raw = _call_thinking(system, user, max_tokens=800)
    if not raw:
        return _fallback(scored)

    try:
        parsed = json.loads(raw)
        # Handle both array directly or wrapped in a key
        if isinstance(parsed, dict):
            # try common wrapper keys
            for key in ("candidates", "adjustments", "results", "data"):
                if key in parsed and isinstance(parsed[key], list):
                    parsed = parsed[key]
                    break
            else:
                return _fallback(scored)

        # Build score lookup
        score_map = {item.get("ticker", ""): float(item.get("total_score") or 0) for item in scored}

        adjustments: list[CoreAdjustment] = []
        seen_tickers = set()
        for entry in parsed:
            ticker = entry.get("ticker", "")
            original = score_map.get(ticker, 0.0)
            raw_factor = float(entry.get("adjustment_factor", 1.0))
            factor = min(1.0, max(0.7, raw_factor))  # clamp to [0.7, 1.0]
            adjustments.append(CoreAdjustment(
                ticker=ticker,
                original_score=original,
                adjustment_factor=factor,
                adjusted_score=original * factor,
                rationale=entry.get("rationale", ""),
                flags=entry.get("flags", []),
            ))
            seen_tickers.add(ticker)

        # Fill in any tickers the LLM dropped
        for item in scored:
            ticker = item.get("ticker", "")
            if ticker not in seen_tickers:
                score = float(item.get("total_score") or 0)
                adjustments.append(CoreAdjustment(
                    ticker=ticker,
                    original_score=score,
                    adjustment_factor=1.0,
                    adjusted_score=score,
                    rationale="",
                    flags=[],
                ))

        adjustments.sort(key=lambda x: x.adjusted_score, reverse=True)
        return adjustments

    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        return _fallback(scored)


# ── Dynamic sleeve synthesis v2 ───────────────────────────────────────────────

def synthesize_dynamic_sleeve_v2(
    candidates: list[dict[str, Any]],
    ticker_analyses: dict[str, Any],   # ticker → TickerAnalysis
    filing_metrics: dict[str, Any],    # ticker → FilingMetrics
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Enriched version of synthesize_dynamic_sleeve() from thinking.py.
    Merges full TickerAnalysis (key_facts, second_order, action_flag) and
    filing metrics into each candidate before calling the LLM.

    Falls back to thinking.synthesize_dynamic_sleeve(candidates) if
    ticker_analyses is empty or LLM call fails.

    Returns same shape as synthesize_dynamic_sleeve():
    {stance, summary, candidates: [{ticker, verdict, reason, risks}],
     raw_used, provider, buying_allowed}
    """
    def _thinking_fallback() -> dict[str, Any]:
        from mypeice.agents.investment import thinking  # noqa: PLC0415
        return thinking.synthesize_dynamic_sleeve(candidates)

    if not ticker_analyses:
        return _thinking_fallback()

    # Enrich candidates with TA + FM data
    enriched = []
    for item in candidates:
        ticker = item.get("ticker", "")
        ta = ticker_analyses.get(ticker)
        fm = filing_metrics.get(ticker)

        signal_val = _ta_field(ta, "signal", None)
        if hasattr(signal_val, "value"):
            signal_val = signal_val.value

        key_facts = _ta_field(ta, "key_facts", [])
        second_order = _ta_field(ta, "second_order", [])

        entry = {
            **item,
            "signal": signal_val,
            "confidence": _ta_field(ta, "confidence", None),
            "key_facts": key_facts if isinstance(key_facts, list) else [],
            "second_order": second_order if isinstance(second_order, list) else [],
            "duration": _ta_field(ta, "duration", None),
            "action_flag": _ta_field(ta, "action_flag", None),
            "revenue_yoy": _fm_field(fm, "revenue_yoy", None),
            "gross_margin": _fm_field(fm, "gross_margin", None),
            "operating_margin": _fm_field(fm, "operating_margin", None),
            "filing_flags": _fm_field(fm, "flags", []),
            "guidance_text": _fm_field(fm, "guidance_text", ""),
        }
        enriched.append(entry)

    system = (
        "You are a portfolio analyst. Evaluate dynamic sleeve candidates (小仓). "
        "You have quantitative scores, live news signals, and filing metrics. "
        "Return buy/watch/avoid verdict per ticker with one-sentence reason and risks list. "
        "Also include a top-level stance (bullish/neutral/cautious) and summary sentence. "
        "Return JSON only with keys: stance, summary, candidates. "
        "candidates must be a list with: ticker, verdict, reason, risks."
    )
    shared_context = build_shared_market_context(
        portfolio=(context or {}).get("portfolio", {}),
        macro=(context or {}).get("macro", {}),
        dynamic={"candidates": enriched[:20]},
        missing_probes=(context or {}).get("missing_probes", []),
        source_quality=(context or {}).get("source_quality", {}),
    )
    context_payload = {
        **(context or {}),
        "reasoning_lens": apply_reasoning_lens(shared_context, "dynamic_sleeve"),
    }
    context_json = json.dumps(context_payload, default=str)[:5000]
    user = (
        "Evaluate the following dynamic sleeve candidates. "
        "A buy verdict means acceptable for deployment now; "
        "watch or avoid means do not deploy fresh cash.\n"
        f"Portfolio and market context: {context_json}\n"
        f"Candidate data: {json.dumps(enriched)[:9000]}\n"
        "Respond with JSON only."
    )

    raw = _call_thinking(system, user, max_tokens=800)
    if not raw:
        return _thinking_fallback()

    try:
        parsed = json.loads(raw)
        parsed["raw_used"] = True
        parsed["provider"] = _llm_provider()
        parsed["buying_allowed"] = True
        return parsed
    except (json.JSONDecodeError, KeyError):
        return _thinking_fallback()


# ── Small-cap gem thesis synthesis ───────────────────────────────────────────

_GEM_THESIS_FALLBACK: dict = {
    "quick_take": "No thesis available",
    "catalyst": "",
    "risks": [],
    "entry_zone": "",
    "why_now": "",
}


def synthesize_gem_thesis(
    *,
    ticker: str,
    score: float,
    market_cap: float,
) -> dict:
    """Generate a quick_take + structured thesis for a small-cap gem candidate.

    Returns a dict with keys: quick_take, catalyst, risks, entry_zone, why_now.
    Falls back to _GEM_THESIS_FALLBACK if LLM is unavailable or returns
    unparseable JSON.
    """
    cap_bn = round(market_cap / 1_000_000_000, 2) if market_cap else 0
    system = (
        "You are a small-cap equity analyst. Given a ticker, its momentum score "
        "(0-1 scale), and its market cap, write a concise investment thesis. "
        "Return JSON only with keys: quick_take (one sentence), catalyst (one sentence), "
        "risks (list of 2-3 short strings), entry_zone (price range string or empty), "
        "why_now (one sentence)."
    )
    user = (
        f"Ticker: {ticker}\n"
        f"Momentum score: {score:.2f}\n"
        f"Market cap: ${cap_bn}B\n"
        "Write the thesis JSON now."
    )
    raw = _call(system, user, max_tokens=400)
    if not raw:
        return dict(_GEM_THESIS_FALLBACK)
    try:
        parsed = json.loads(raw)
        return {
            "quick_take": str(parsed.get("quick_take", "")),
            "catalyst": str(parsed.get("catalyst", "")),
            "risks": list(parsed.get("risks", [])),
            "entry_zone": str(parsed.get("entry_zone", "")),
            "why_now": str(parsed.get("why_now", "")),
        }
    except (json.JSONDecodeError, TypeError):
        return dict(_GEM_THESIS_FALLBACK)
