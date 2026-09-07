from __future__ import annotations

from .features import Features


def detect_orb(f: Features, tau: float = 1.5, gap_atr_max: float = 1.5) -> bool:
    """Deterministic opening-range-breakout state machine (no LLM, no ML)."""
    return (
        f.or_valid
        and f.after_or
        and f.price > f.orh
        and f.price > f.vwap
        and f.rvol > tau
        and f.sector_return > 0
        and abs(f.gap_points) < gap_atr_max * f.atr
    )
