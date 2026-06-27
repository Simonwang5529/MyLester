from __future__ import annotations

import json
from typing import Any

from mypeice.agents.investment.ai_synthesis import _call, _llm_provider
from mypeice.agents.investment.shared_market_context import (
    apply_reasoning_lens,
    build_shared_market_context,
)


def analyze_earnings_signal(
    items: list[dict[str, Any]],
    *,
    price_targets: dict[str, Any] | None = None,
    consensus: dict[str, Any] | None = None,
) -> dict[str, Any]:
    text_blobs = [
        f"{item.get('title', '')} {item.get('summary', '')}".lower()
        for item in items
    ]
    earnings_blobs = [
        blob for blob in text_blobs
        if any(
            token in blob
            for token in (
                "earnings",
                "eps",
                "revenue",
                "guidance",
                "quarter",
                "fiscal q",
                "results",
            )
        )
    ]

    if not earnings_blobs:
        return {
            "coverage_level": "limited",
            "net_assessment": "unclear",
            "market_lens": "insufficient earnings evidence",
            "positives": [],
            "negatives": [],
            "watch_items": ["Need a fresh earnings release, call summary, or guidance update."],
            "expectation_delta": _expectation_delta({}, consensus or {}),
        }

    positives: list[str] = []
    negatives: list[str] = []
    watch_items: list[str] = []

    beat_hits = _count_hits(earnings_blobs, ("beat", "beats", "above estimates", "tops estimates"))
    miss_hits = _count_hits(earnings_blobs, ("miss", "misses", "below estimates", "light revenue"))
    raise_hits = _count_hits(earnings_blobs, ("raises guidance", "raised guidance", "lifts guidance", "boosts outlook"))
    cut_hits = _count_hits(earnings_blobs, ("cuts guidance", "cut guidance", "lowers outlook", "weak guidance"))
    margin_up_hits = _count_hits(earnings_blobs, ("margin expansion", "gross margin improved", "operating margin improved"))
    margin_down_hits = _count_hits(earnings_blobs, ("margin pressure", "gross margin contracted", "operating margin compressed"))
    demand_hits = _count_hits(earnings_blobs, ("strong demand", "bookings strength", "backlog", "ai demand", "data center demand"))
    demand_soft_hits = _count_hits(earnings_blobs, ("soft demand", "slowing demand", "inventory correction", "elongated sales cycle"))

    if beat_hits > miss_hits:
        positives.append("Reported results appear better than consensus on balance.")
    elif miss_hits > beat_hits:
        negatives.append("Reported results appear weaker than consensus on balance.")

    if raise_hits > cut_hits:
        positives.append("Forward guidance appears to have improved after the print.")
    elif cut_hits > raise_hits:
        negatives.append("Forward guidance appears to have weakened after the print.")

    if margin_up_hits > margin_down_hits:
        positives.append("Profitability commentary points to margin improvement.")
    elif margin_down_hits > margin_up_hits:
        negatives.append("Profitability commentary points to margin pressure.")

    if demand_hits > demand_soft_hits:
        positives.append("Demand commentary looks supportive, which can matter more than the headline beat.")
    elif demand_soft_hits > demand_hits:
        negatives.append("Demand commentary looks softer, which can outweigh a headline beat.")

    if raise_hits == 0 and cut_hits == 0:
        watch_items.append("Guidance language is missing or unclear; market reaction may hinge on the forward outlook.")
    if demand_hits == 0 and demand_soft_hits == 0:
        watch_items.append("Need clearer demand commentary to judge whether the quarter was high quality.")
    if margin_up_hits == 0 and margin_down_hits == 0:
        watch_items.append("Margin detail is thin; revenue alone is not enough to judge earnings quality.")

    target = _safe_float((price_targets or {}).get("targetMeanPrice"))
    if target is not None:
        watch_items.append(f"Cross-check post-earnings price action against the mean analyst target near ${target:.2f}.")

    extracted = extract_earnings_metrics("\n".join(earnings_blobs))
    expectation_delta = _expectation_delta(extracted, consensus or {})
    for note in expectation_delta.get("notes", []):
        if note not in watch_items and note.startswith("Actual"):
            positives.append(note)
        elif note not in watch_items:
            watch_items.append(note)

    market_lens = _market_lens(positives, negatives, watch_items)
    net_assessment = _net_assessment(len(positives), len(negatives))
    coverage_level = "moderate" if len(earnings_blobs) < 3 else "high"

    return {
        "coverage_level": coverage_level,
        "net_assessment": net_assessment,
        "market_lens": market_lens,
        "extracted_metrics": extracted,
        "expectation_delta": expectation_delta,
        "positives": positives[:3],
        "negatives": negatives[:3],
        "watch_items": watch_items[:3],
    }


def analyze_earnings_material(
    *,
    ticker: str,
    text: str,
    consensus: dict[str, Any] | None = None,
    price_targets: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Analyze a direct earnings release, transcript excerpt, or call notes."""
    return analyze_earnings_signal(
        [{"title": f"{ticker.upper()} earnings material", "summary": text}],
        consensus=consensus,
        price_targets=price_targets,
    )


def synthesize_earnings_take_with_llm(
    *,
    ticker: str,
    base_take: dict[str, Any],
    evidence: list[dict[str, Any]],
    market_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ask the LLM to reason over the structured earnings take and evidence.

    The rule-based take remains the source of truth when no LLM is available.
    """
    shared_context = build_shared_market_context(
        earnings={
            "ticker": ticker.upper(),
            "base_take": base_take,
            "market_context": market_context or {},
        },
        events=evidence,
    )
    payload = {
        "ticker": ticker.upper(),
        "reasoning_lens": apply_reasoning_lens(shared_context, "earnings_reader"),
        "base_take": base_take,
        "market_context": market_context or {},
        "evidence": [
            {
                "title": item.get("title"),
                "source": item.get("source"),
                "published_at": item.get("published_at"),
                "summary": item.get("summary"),
                "url": item.get("url"),
            }
            for item in evidence[:10]
        ],
    }
    system = (
        "You are an earnings analyst for an active portfolio. "
        "Reason about whether the latest earnings information should make the portfolio "
        "more aggressive, wait for confirmation, hold, or reduce risk. "
        "Use the provided evidence only. Return JSON only with keys: "
        "net_assessment, market_lens, decision_bias, confidence, positives, negatives, "
        "watch_items, llm_reasoning. decision_bias must be one of: add, wait, hold, trim."
    )
    user = (
        "Analyze this earnings setup for trading and portfolio decision-making. "
        "Focus on guidance, demand quality, margin quality, expectation risk, and market reaction.\n"
        f"{json.dumps(payload, default=str)[:10000]}"
    )
    raw = _call(system, user, max_tokens=700)
    if not raw:
        return {**base_take, "llm_provider": "fallback", "decision_bias": _fallback_decision_bias(base_take)}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {**base_take, "llm_provider": "fallback", "decision_bias": _fallback_decision_bias(base_take)}

    decision_bias = parsed.get("decision_bias")
    if decision_bias not in {"add", "wait", "hold", "trim"}:
        decision_bias = _fallback_decision_bias(base_take)
    return {
        **base_take,
        "net_assessment": parsed.get("net_assessment") or base_take.get("net_assessment"),
        "market_lens": parsed.get("market_lens") or base_take.get("market_lens"),
        "decision_bias": decision_bias,
        "confidence": _safe_confidence(parsed.get("confidence"), base_take),
        "positives": _list_or(base_take.get("positives"), parsed.get("positives")),
        "negatives": _list_or(base_take.get("negatives"), parsed.get("negatives")),
        "watch_items": _list_or(base_take.get("watch_items"), parsed.get("watch_items")),
        "llm_reasoning": str(parsed.get("llm_reasoning") or ""),
        "llm_provider": _llm_provider(),
    }


def extract_earnings_metrics(text: str) -> dict[str, Any]:
    normalized = text.lower().replace(",", "")
    return {
        "revenue": _extract_money_metric(normalized, ("revenue", "sales")),
        "eps": _extract_number_metric(normalized, ("eps", "earnings per share", "adjusted eps")),
        "guidance_revenue": _extract_money_metric(
            normalized,
            ("guidance revenue", "revenue guidance", "outlook revenue"),
        ),
        "gross_margin_pct": _extract_percent_metric(normalized, ("gross margin",)),
        "operating_margin_pct": _extract_percent_metric(normalized, ("operating margin",)),
    }


def _fallback_decision_bias(take: dict[str, Any]) -> str:
    assessment = take.get("net_assessment")
    delta = (take.get("expectation_delta") or {}).get("assessment")
    if assessment == "concerning" or delta == "below_expectation":
        return "trim"
    if assessment == "constructive" or delta == "above_expectation":
        return "hold"
    return "wait"


def _safe_confidence(value: Any, base_take: dict[str, Any]) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        coverage = base_take.get("coverage_level")
        return 0.65 if coverage == "high" else 0.5 if coverage == "moderate" else 0.25
    return max(0.0, min(1.0, number if number <= 1 else number / 100))


def _list_or(fallback: Any, candidate: Any) -> list[str]:
    if isinstance(candidate, list):
        return [str(item) for item in candidate][:4]
    if isinstance(fallback, list):
        return [str(item) for item in fallback][:4]
    return []


def _count_hits(blobs: list[str], phrases: tuple[str, ...]) -> int:
    return sum(1 for blob in blobs if any(phrase in blob for phrase in phrases))


def _expectation_delta(actuals: dict[str, Any], consensus: dict[str, Any]) -> dict[str, Any]:
    comparisons: dict[str, Any] = {}
    notes: list[str] = []
    for actual_key, expected_key, label in (
        ("revenue", "revenue", "Revenue"),
        ("eps", "eps", "EPS"),
        ("guidance_revenue", "guidance_revenue", "Revenue guidance"),
    ):
        actual = _safe_float(actuals.get(actual_key))
        expected = _safe_float(consensus.get(expected_key))
        if actual is None or expected is None or expected == 0:
            continue
        delta_pct = (actual - expected) / abs(expected) * 100
        comparisons[actual_key] = {
            "actual": round(actual, 4),
            "expected": round(expected, 4),
            "delta_pct": round(delta_pct, 2),
            "verdict": "beat" if delta_pct >= 1.0 else "miss" if delta_pct <= -1.0 else "in_line",
        }
        if delta_pct >= 1.0:
            notes.append(f"Actual {label} beat expectation by {delta_pct:.1f}%.")
        elif delta_pct <= -1.0:
            notes.append(f"{label} missed expectation by {abs(delta_pct):.1f}%.")
    verdicts = [item["verdict"] for item in comparisons.values()]
    if verdicts.count("beat") > verdicts.count("miss"):
        assessment = "above_expectation"
    elif verdicts.count("miss") > verdicts.count("beat"):
        assessment = "below_expectation"
    elif verdicts:
        assessment = "in_line"
    else:
        assessment = "unknown"
    return {"assessment": assessment, "comparisons": comparisons, "notes": notes}


def _extract_money_metric(text: str, labels: tuple[str, ...]) -> float | None:
    import re

    for label in labels:
        pattern = rf"{re.escape(label)}[^\d$]{{0,40}}\$?([0-9]+(?:\.[0-9]+)?)\s*(billion|million|bn|m)?"
        value = _search_numeric(text, pattern)
        if value is not None:
            amount, unit = value
            multiplier = 1_000_000_000 if unit in {"billion", "bn"} else 1_000_000 if unit in {"million", "m"} else 1.0
            return amount * multiplier
    return None


def _extract_number_metric(text: str, labels: tuple[str, ...]) -> float | None:
    import re

    for label in labels:
        pattern = rf"{re.escape(label)}[^\d$]{{0,40}}\$?([0-9]+(?:\.[0-9]+)?)"
        value = _search_numeric(text, pattern)
        if value is not None:
            return value[0]
    return None


def _extract_percent_metric(text: str, labels: tuple[str, ...]) -> float | None:
    import re

    for label in labels:
        pattern = rf"{re.escape(label)}[^\d%]{{0,40}}([0-9]+(?:\.[0-9]+)?)\s*%"
        value = _search_numeric(text, pattern)
        if value is not None:
            return value[0]
    return None


def _search_numeric(text: str, pattern: str) -> tuple[float, str | None] | None:
    import re

    match = re.search(pattern, text)
    if not match:
        return None
    try:
        unit = match.group(2) if len(match.groups()) >= 2 else None
        return float(match.group(1)), unit
    except (TypeError, ValueError):
        return None


def _net_assessment(positives: int, negatives: int) -> str:
    if positives >= negatives + 2:
        return "constructive"
    if negatives >= positives + 2:
        return "concerning"
    return "mixed"


def _market_lens(positives: list[str], negatives: list[str], watch_items: list[str]) -> str:
    if positives and not negatives:
        return "The market is likely to focus on whether strong results are confirmed by guidance and price follow-through."
    if negatives and not positives:
        return "The market is likely to focus on whether weak guidance or demand offsets any isolated headline positives."
    if positives and negatives:
        return "The setup looks mixed; the market will likely weight forward guidance and quality of demand more than the headline beat/miss."
    if watch_items:
        return "Evidence is incomplete; the market reaction may be driven by details that are not captured in the current news set."
    return "Earnings evidence is limited."


def _safe_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None
