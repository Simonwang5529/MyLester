"""Layered walk-forward validation for experience replay ranking modes."""
from __future__ import annotations

import calendar
import statistics
import sqlite3
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from mypeice.agents.investment.storage import InvestmentStore

MODES = ("LEGACY", "HYBRID", "NEXTGEN")

_ENTRY_WEIGHT: dict[str, float] = {
    "LEGACY": 1.0,
    "HYBRID": 0.6,
    "NEXTGEN": 0.4,
}
_PATTERN_WEIGHT: dict[str, float] = {
    "LEGACY": 0.0,
    "HYBRID": 0.4,
    "NEXTGEN": 0.6,
}

WINDOW_SPECS: dict[str, dict[str, int]] = {
    "3M": {"train_months": 2, "test_months": 1, "step_months": 1},
    "6M": {"train_months": 3, "test_months": 1, "step_months": 1},
    "12M": {"train_months": 6, "test_months": 3, "step_months": 3},
    "18M": {"train_months": 12, "test_months": 3, "step_months": 3},
}


def _pattern_score_from_alpha(avg_alpha: float | None) -> float:
    if avg_alpha is None:
        return 50.0
    return max(0.0, min(100.0, 50.0 + (avg_alpha * 500.0)))


def _mode_key(mode: str) -> str:
    key = str(mode or "LEGACY").upper()
    if key not in MODES:
        raise ValueError(f"Unknown walk-forward mode: {mode!r}")
    return key


def train_patterns(rows: list[dict[str, Any]]) -> dict[str, float]:
    """Return context_key -> average future_20d_alpha for labeled training rows."""
    grouped: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        key = str(row.get("context_key") or "").strip()
        alpha = row.get("future_20d_alpha")
        if not key or alpha is None:
            continue
        grouped[key].append(float(alpha))
    return {key: statistics.mean(values) for key, values in grouped.items() if values}


def score_row(row: dict[str, Any], mode: str, patterns: dict[str, float]) -> float:
    """Blend entry score with pattern score for a given ranking mode."""
    mode_key = _mode_key(mode)
    entry_score = float(row.get("entry_score") or 50.0)
    if mode_key == "LEGACY":
        return round(entry_score, 4)
    context_key = str(row.get("context_key") or "").strip()
    pattern_score = _pattern_score_from_alpha(patterns.get(context_key))
    return round(
        (entry_score * _ENTRY_WEIGHT[mode_key]) + (pattern_score * _PATTERN_WEIGHT[mode_key]),
        4,
    )


def top_n_alpha(
    rows_for_day: list[dict[str, Any]],
    n: int,
    mode: str,
    patterns: dict[str, float],
) -> float | None:
    """Return mean future_20d_alpha of the top-N buy rows for a day."""
    buy_rows = [row for row in rows_for_day if str(row.get("decision") or "").lower() == "buy"]
    if not buy_rows:
        return None
    scored = sorted(buy_rows, key=lambda row: score_row(row, mode, patterns), reverse=True)
    selected = [row for row in scored[: max(1, int(n))] if row.get("future_20d_alpha") is not None]
    if not selected:
        return None
    return round(statistics.mean(float(row["future_20d_alpha"]) for row in selected), 6)


def _add_months(day: date, months: int) -> date:
    month = day.month - 1 + int(months)
    year = day.year + month // 12
    month = month % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last_day))


def generate_windows(
    *,
    data_start: date,
    data_end: date,
    train_months: int,
    test_months: int,
    step_months: int,
) -> list[dict[str, date]]:
    """Generate non-overlapping train/test windows."""
    windows: list[dict[str, date]] = []
    current_train_start = data_start
    while True:
        train_end = _add_months(current_train_start, train_months) - timedelta(days=1)
        test_start = train_end + timedelta(days=1)
        test_end = _add_months(test_start, test_months) - timedelta(days=1)
        if test_end > data_end:
            break
        windows.append(
            {
                "train_start": current_train_start,
                "train_end": train_end,
                "test_start": test_start,
                "test_end": test_end,
            }
        )
        current_train_start = _add_months(current_train_start, step_months)
    return windows


def evaluate_window(
    train_rows: list[dict[str, Any]],
    test_rows: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Evaluate all walk-forward modes on one train/test slice."""
    patterns = train_patterns(train_rows)
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in test_rows:
        as_of = str(row.get("as_of") or "").strip()
        if as_of:
            by_date[as_of[:10]].append(row)

    results: dict[str, dict[str, Any]] = {}
    for mode in MODES:
        top1_values: list[float] = []
        top3_values: list[float] = []
        positive_top1 = 0
        buy_alphas = [
            float(row["future_20d_alpha"])
            for row in test_rows
            if str(row.get("decision") or "").lower() == "buy" and row.get("future_20d_alpha") is not None
        ]
        avoid_alphas = [
            float(row["future_20d_alpha"])
            for row in test_rows
            if str(row.get("decision") or "").lower() == "avoid" and row.get("future_20d_alpha") is not None
        ]
        for rows_for_day in by_date.values():
            top1 = top_n_alpha(rows_for_day, 1, mode, patterns)
            top3 = top_n_alpha(rows_for_day, 3, mode, patterns)
            if top1 is not None:
                top1_values.append(top1)
                if top1 > 0:
                    positive_top1 += 1
            if top3 is not None:
                top3_values.append(top3)

        results[mode] = {
            "top1_alpha": round(statistics.mean(top1_values), 6) if top1_values else None,
            "top3_alpha": round(statistics.mean(top3_values), 6) if top3_values else None,
            "top1_hit_rate": round(sum(1 for value in top1_values if value > 0) / len(top1_values), 4)
            if top1_values
            else None,
            "positive_windows": positive_top1,
            "total_windows": len(by_date),
            "buy_avg_alpha": round(statistics.mean(buy_alphas), 6) if buy_alphas else None,
            "avoid_avg_alpha": round(statistics.mean(avoid_alphas), 6) if avoid_alphas else None,
            "pattern_count_used": len(patterns),
        }
    return results


def run_walkforward(
    *,
    store: InvestmentStore,
    window_name: str = "6M",
) -> dict[str, Any]:
    """Load labeled rows from SQLite and evaluate all windows for one spec."""
    spec = WINDOW_SPECS.get(str(window_name).upper(), WINDOW_SPECS["6M"])
    try:
        with store.connect() as conn:
            raw = conn.execute(
                """
                SELECT as_of, ticker, decision, entry_score, future_20d_alpha, context_key
                FROM experience_replay
                WHERE future_20d_alpha IS NOT NULL
                ORDER BY as_of ASC, ticker ASC
                """
            ).fetchall()
    except sqlite3.OperationalError:
        raw = []

    rows = [
        {
            "as_of": str(row["as_of"])[:10],
            "ticker": row["ticker"],
            "decision": row["decision"],
            "entry_score": row["entry_score"],
            "future_20d_alpha": row["future_20d_alpha"],
            "context_key": row["context_key"],
        }
        for row in raw
    ]
    if not rows:
        return {
            "window_name": str(window_name).upper(),
            "total_rows": 0,
            "windows": [],
            "summary": {},
        }

    data_start = date.fromisoformat(rows[0]["as_of"])
    data_end = date.fromisoformat(rows[-1]["as_of"])
    window_specs = generate_windows(data_start=data_start, data_end=data_end, **spec)

    windows: list[dict[str, Any]] = []
    for window in window_specs:
        train_rows = [
            row
            for row in rows
            if window["train_start"] <= date.fromisoformat(row["as_of"]) <= window["train_end"]
        ]
        test_rows = [
            row
            for row in rows
            if window["test_start"] <= date.fromisoformat(row["as_of"]) <= window["test_end"]
        ]
        if not test_rows:
            continue
        windows.append(
            {
                "train_start": window["train_start"].isoformat(),
                "train_end": window["train_end"].isoformat(),
                "test_start": window["test_start"].isoformat(),
                "test_end": window["test_end"].isoformat(),
                "train_n": len(train_rows),
                "test_n": len(test_rows),
                "metrics": evaluate_window(train_rows, test_rows),
            }
        )

    summary: dict[str, dict[str, Any]] = {}
    for mode in MODES:
        top1_values = [
            window["metrics"][mode]["top1_alpha"]
            for window in windows
            if window["metrics"][mode]["top1_alpha"] is not None
        ]
        top3_values = [
            window["metrics"][mode]["top3_alpha"]
            for window in windows
            if window["metrics"][mode]["top3_alpha"] is not None
        ]
        summary[mode] = {
            "mean_top1_alpha": round(statistics.mean(top1_values), 6) if top1_values else None,
            "mean_top3_alpha": round(statistics.mean(top3_values), 6) if top3_values else None,
            "positive_window_rate": round(
                sum(1 for window in windows if (window["metrics"][mode]["top1_alpha"] or 0) > 0)
                / len(windows),
                4,
            )
            if windows
            else 0.0,
            "window_count": len(windows),
        }

    return {
        "window_name": str(window_name).upper(),
        "data_start": data_start.isoformat(),
        "data_end": data_end.isoformat(),
        "total_rows": len(rows),
        "windows": windows,
        "summary": summary,
    }
