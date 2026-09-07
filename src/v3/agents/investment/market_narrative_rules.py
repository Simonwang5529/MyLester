"""Rule-template Market Narrative Layer.

Per docs/superpowers/specs/2026-07-07-market-context-engine-design.md section 7:
narrative text is generated ONLY from a fixed set of rule templates over the
Evidence Layer's structured facts. There is no LLM call in this module and
none should ever be added — narrative confidence is capped at "low" and this
output must never be read by any scoring, gating, or selector code path.
"""
from __future__ import annotations

from typing import Any


def _find(evidence: list[dict[str, Any]], series: str) -> float | None:
    for row in evidence:
        if row["series"] == series:
            return float(row["value"])
    return None


def build_narrative(evidence: list[dict[str, Any]], *, is_month_end: bool = False) -> dict[str, str]:
    """Return {"narrative": str, "confidence": "low" | "none"} from Evidence Layer facts only.

    Thresholds (1.0/1.5) are frozen per spec section 7 — do not tune without a new predeclared experiment.
    """
    tlt = _find(evidence, "TLT")
    xlu = _find(evidence, "XLU")
    xlk = _find(evidence, "XLK")
    iwm = _find(evidence, "IWM")
    qqq = _find(evidence, "QQQ")

    matched: str | None = None
    if tlt is not None and xlu is not None and xlk is not None and tlt > 1.0 and xlu > 1.0 and xlk < -1.0:
        matched = "Defensive rotation — falling-yield bid"
    elif iwm is not None and qqq is not None and (iwm - qqq) >= 1.5:
        matched = "Mega-cap to small-cap risk appetite shift"

    if matched is None:
        return {"narrative": "no clear narrative", "confidence": "none"}

    if is_month_end:
        return {
            "narrative": "Possible rebalance noise — discount today's rotation",
            "confidence": "low",
        }

    return {"narrative": matched, "confidence": "low"}
