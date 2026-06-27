from __future__ import annotations

import statistics
from typing import Any

from mypeice.agents.investment.experience_walkforward import MODES


def _safe_mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def compare_legacy_vs_experience(
    walkforward_results: dict[str, dict[str, Any]],
    *,
    legacy_mode: str = "LEGACY",
    experience_mode: str = "HYBRID",
) -> dict[str, Any]:
    """Summarize LEGACY vs LEGACY+Experience comparisons from walk-forward results."""
    legacy_mode = str(legacy_mode or "LEGACY").upper()
    experience_mode = str(experience_mode or "HYBRID").upper()
    if legacy_mode not in MODES:
        raise ValueError(f"Unknown legacy mode: {legacy_mode!r}")
    if experience_mode not in MODES:
        raise ValueError(f"Unknown experience mode: {experience_mode!r}")

    window_specs: dict[str, Any] = {}
    legacy_wins = 0
    experience_wins = 0
    ties = 0
    all_legacy_top1: list[float] = []
    all_experience_top1: list[float] = []
    all_legacy_top3: list[float] = []
    all_experience_top3: list[float] = []
    all_legacy_positive = 0
    all_experience_positive = 0
    all_windows = 0

    for window_name, payload in walkforward_results.items():
        summary = payload.get("summary") or {}
        legacy_summary = summary.get(legacy_mode, {})
        experience_summary = summary.get(experience_mode, {})

        legacy_top1 = legacy_summary.get("mean_top1_alpha")
        experience_top1 = experience_summary.get("mean_top1_alpha")
        legacy_top3 = legacy_summary.get("mean_top3_alpha")
        experience_top3 = experience_summary.get("mean_top3_alpha")
        window_count = max(
            int(legacy_summary.get("window_count") or 0),
            int(experience_summary.get("window_count") or 0),
        )

        if legacy_top1 is not None:
            all_legacy_top1.append(float(legacy_top1))
        if experience_top1 is not None:
            all_experience_top1.append(float(experience_top1))
        if legacy_top3 is not None:
            all_legacy_top3.append(float(legacy_top3))
        if experience_top3 is not None:
            all_experience_top3.append(float(experience_top3))

        legacy_rate = legacy_summary.get("positive_window_rate")
        experience_rate = experience_summary.get("positive_window_rate")
        legacy_rate_f = float(legacy_rate) if legacy_rate is not None else None
        experience_rate_f = float(experience_rate) if experience_rate is not None else None

        if legacy_rate_f is not None:
            all_legacy_positive += int(round(legacy_rate_f * window_count))
        if experience_rate_f is not None:
            all_experience_positive += int(round(experience_rate_f * window_count))
        all_windows += window_count

        if legacy_top1 is not None and experience_top1 is not None:
            if experience_top1 > legacy_top1:
                experience_wins += 1
            elif legacy_top1 > experience_top1:
                legacy_wins += 1
            else:
                ties += 1

        window_specs[window_name] = {
            "legacy": {
                "mean_top1_alpha": legacy_top1,
                "mean_top3_alpha": legacy_top3,
                "positive_window_rate": legacy_rate,
                "window_count": legacy_summary.get("window_count"),
            },
            "experience": {
                "mean_top1_alpha": experience_top1,
                "mean_top3_alpha": experience_top3,
                "positive_window_rate": experience_rate,
                "window_count": experience_summary.get("window_count"),
            },
            "delta": {
                "top1_alpha": round(float(experience_top1) - float(legacy_top1), 6)
                if legacy_top1 is not None and experience_top1 is not None
                else None,
                "top3_alpha": round(float(experience_top3) - float(legacy_top3), 6)
                if legacy_top3 is not None and experience_top3 is not None
                else None,
                "positive_window_rate": round(
                    float(experience_rate_f) - float(legacy_rate_f),
                    4,
                )
                if legacy_rate_f is not None and experience_rate_f is not None
                else None,
            },
        }

    legacy_mean_top1 = _safe_mean(all_legacy_top1)
    experience_mean_top1 = _safe_mean(all_experience_top1)
    legacy_mean_top3 = _safe_mean(all_legacy_top3)
    experience_mean_top3 = _safe_mean(all_experience_top3)

    if legacy_mean_top1 is not None and experience_mean_top1 is not None:
        top1_delta = round(experience_mean_top1 - legacy_mean_top1, 6)
    else:
        top1_delta = None
    if legacy_mean_top3 is not None and experience_mean_top3 is not None:
        top3_delta = round(experience_mean_top3 - legacy_mean_top3, 6)
    else:
        top3_delta = None

    recommendation = "LEGACY"
    rationale = "Experience did not show a clear aggregate advantage over LEGACY."
    if top1_delta is not None and top1_delta > 0:
        recommendation = "LEGACY + EXPERIENCE"
        rationale = (
            f"Experience improved aggregate mean Top1 alpha by {top1_delta:+.4f}. "
            "Use the experience signal as an additive research candidate, not as a blind replacement."
        )
    elif top1_delta is not None and top1_delta == 0:
        recommendation = "NO_CHANGE"
        rationale = "Experience matched LEGACY on aggregate Top1 alpha."

    return {
        "legacy_mode": legacy_mode,
        "experience_mode": experience_mode,
        "window_specs": window_specs,
        "aggregate": {
            "legacy": {
                "mean_top1_alpha": legacy_mean_top1,
                "mean_top3_alpha": legacy_mean_top3,
            },
            "experience": {
                "mean_top1_alpha": experience_mean_top1,
                "mean_top3_alpha": experience_mean_top3,
            },
            "delta": {
                "top1_alpha": top1_delta,
                "top3_alpha": top3_delta,
                "legacy_wins": legacy_wins,
                "experience_wins": experience_wins,
                "ties": ties,
                "legacy_positive_windows": all_legacy_positive,
                "experience_positive_windows": all_experience_positive,
                "window_count": all_windows,
            },
        },
        "conclusion": {
            "recommendation": recommendation,
            "rationale": rationale,
        },
    }
