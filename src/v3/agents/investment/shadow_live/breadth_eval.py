"""src/v3/agents/investment/shadow_live/breadth_eval.py

Frozen pre-registered criteria for the pool-breadth signal evaluation
protocol (spec 2026-07-12). Committing this module freezes the protocol;
the historical recompute and evaluation must run only against this commit
or later. Do not tune any constant here.
"""
from __future__ import annotations

import random
from statistics import mean
from typing import Any

BREADTH_50DMA_WARN = 0.50
COVERAGE_MIN = 0.60
HORIZONS = (1, 3)
PRIMARY_HORIZON = 3
NONOVERLAP_GAP = 3
N_EFF_MIN = 12
BOOTSTRAP_CI = 0.90
BOOTSTRAP_RESAMPLES = 2000
BOOTSTRAP_SEED = 20260712


def classify_day(row: dict[str, Any]) -> str:
    """Return 'warning' | 'control' | 'excluded' under the frozen rules."""
    cov = (row.get("coverage") or {}).get("ma50") or {}
    total = cov.get("total") or 0
    evaluated = cov.get("evaluated") or 0
    if total == 0 or evaluated < COVERAGE_MIN * total:
        return "excluded"
    if row.get("qqq_risk_off"):
        return "excluded"
    p50 = row.get("pool_above_50dma_pct")
    if p50 is None:
        return "excluded"
    return "warning" if float(p50) <= BREADTH_50DMA_WARN else "control"


def nonoverlapping_indices(indices: list[int], *, gap: int = NONOVERLAP_GAP) -> list[int]:
    """Greedily keep indices spaced at least `gap` trading days apart."""
    kept: list[int] = []
    last: int | None = None
    for idx in sorted(indices):
        if last is None or idx - last >= gap:
            kept.append(idx)
            last = idx
    return kept


def bootstrap_diff_ci(
    warning: list[float],
    control: list[float],
    *,
    resamples: int = BOOTSTRAP_RESAMPLES,
    ci: float = BOOTSTRAP_CI,
    seed: int = BOOTSTRAP_SEED,
) -> tuple[float | None, float | None]:
    """Bootstrap CI for mean(warning) - mean(control). None if a group is empty."""
    if not warning or not control:
        return None, None
    rng = random.Random(seed)
    diffs: list[float] = []
    for _ in range(resamples):
        w = mean(rng.choices(warning, k=len(warning)))
        c = mean(rng.choices(control, k=len(control)))
        diffs.append(w - c)
    diffs.sort()
    lo_idx = int((1 - ci) / 2 * resamples)
    hi_idx = min(resamples - 1, int((1 + ci) / 2 * resamples) - 1)
    return diffs[lo_idx], diffs[hi_idx]


def three_value_verdict(
    warning_fwd: list[float],
    control_fwd: list[float],
    *,
    warning_fwd_1d: list[float] | None = None,
    control_fwd_1d: list[float] | None = None,
) -> dict[str, Any]:
    """Frozen three-value verdict on the primary-horizon forward returns."""
    n_eff = len(warning_fwd)
    result: dict[str, Any] = {
        "verdict": None,
        "n_eff": n_eff,
        "n_control": len(control_fwd),
        "ci_low": None,
        "ci_high": None,
        "warning_mean": mean(warning_fwd) if warning_fwd else None,
        "control_mean": mean(control_fwd) if control_fwd else None,
    }
    if n_eff < N_EFF_MIN or not control_fwd:
        result["verdict"] = "inconclusive-underpowered"
        return result
    lo, hi = bootstrap_diff_ci(warning_fwd, control_fwd)
    result["ci_low"], result["ci_high"] = lo, hi
    if hi is not None and hi < 0:
        result["verdict"] = "effective"
        if (
            warning_fwd_1d
            and control_fwd_1d
            and mean(warning_fwd_1d) > mean(control_fwd_1d)
        ):
            result["verdict"] = "inconclusive-1d-reversal"
    else:
        result["verdict"] = "ineffective"
    return result
