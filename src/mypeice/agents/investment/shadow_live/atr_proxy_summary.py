from __future__ import annotations

from collections import Counter
from typing import Any


def summarize_atr_proxy_challenger(
    exit_reviews: list[dict[str, Any]] | None,
    *,
    execution_mode: str = "off",
    max_examples: int = 8,
) -> dict[str, Any]:
    """Summarize observation-only ATR proxy exit evidence for replay/audit surfaces."""
    reviews = [row for row in (exit_reviews or []) if isinstance(row, dict)]
    atr_reviews = [
        row for row in reviews
        if isinstance(row.get("evidence"), dict)
        and row["evidence"].get("atr_proxy_enabled") is True
    ]
    source_quality = Counter(
        str(row["evidence"].get("atr_proxy_source_quality") or "missing")
        for row in atr_reviews
    )
    active_reviews = [
        row for row in atr_reviews
        if row["evidence"].get("atr_proxy_active") is True
    ]
    exit_if_counts = Counter(
        str(row["evidence"].get("exit_if_atr_proxy"))
        for row in atr_reviews
        if row["evidence"].get("exit_if_atr_proxy") is not None
    )
    divergence_rows = [
        row for row in atr_reviews
        if row["evidence"].get("atr_proxy_divergence") is True
    ]
    divergence_direction = Counter(_atr_proxy_direction(row) for row in divergence_rows)
    return {
        "profile": "atr_proxy_trailing_v1",
        "execution_mode": execution_mode,
        "observation_only": True,
        "enabled": bool(atr_reviews),
        "total_exit_reviews": len(reviews),
        "reviews_with_atr": len(atr_reviews),
        "usable_reviews": len(atr_reviews) - source_quality.get("insufficient", 0),
        "insufficient_reviews": source_quality.get("insufficient", 0),
        "active_reviews": len(active_reviews),
        "inactive_reviews": len([
            row for row in atr_reviews
            if row["evidence"].get("atr_proxy_active") is False
        ]),
        "source_quality_counts": dict(sorted(source_quality.items())),
        "exit_if_counts": dict(sorted(exit_if_counts.items())),
        "divergence_count": len(divergence_rows),
        "divergence_by_direction": dict(sorted(divergence_direction.items())),
        "examples": [_atr_proxy_example(row) for row in divergence_rows[:max_examples]],
        "recommendation": "observe_only",
        "conclusion_scope": (
            "Reports divergence count and direction only; does not prove return improvement "
            "or change execution."
        ),
    }


def _atr_proxy_direction(row: dict[str, Any]) -> str:
    original = _original_decision(row)
    atr = str((row.get("evidence") or {}).get("exit_if_atr_proxy") or "none")
    return f"original_{original}_atr_{atr}"


def _original_decision(row: dict[str, Any]) -> str:
    decision = str(row.get("decision") or "hold")
    trigger = str(row.get("trigger") or "")
    return "hold" if decision == "hold" or trigger == "no_exit" else decision


def _atr_proxy_example(row: dict[str, Any]) -> dict[str, Any]:
    evidence = row.get("evidence") if isinstance(row.get("evidence"), dict) else {}
    return {
        "ticker": str(row.get("ticker") or "").upper(),
        "original_decision": _original_decision(row),
        "original_trigger": row.get("trigger"),
        "exit_if_atr_proxy": evidence.get("exit_if_atr_proxy"),
        "source_quality": evidence.get("atr_proxy_source_quality"),
        "range_pct": evidence.get("atr_proxy_range_pct"),
        "giveback_pct": evidence.get("atr_proxy_giveback_pct"),
        "atr_proxy_stop": evidence.get("atr_proxy_stop"),
        "current_price": evidence.get("current_price") or row.get("current_price"),
        "peak_price": evidence.get("peak_price"),
        "price_path_points": row.get("price_path_points"),
    }
