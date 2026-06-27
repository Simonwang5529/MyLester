from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any


_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PANEL = _ROOT / "runtime" / "pool_intelligence" / "pool74_daily_prices_2024_2026.csv"
DEFAULT_OUTPUT = _ROOT / "runtime" / "pool_intelligence" / "setup_first_selection_edge_audit.json"

RUNS = {
    "price_listed": {
        "selector_dir": _ROOT
        / "runtime"
        / "shadow_live"
        / "phase13_setup_first_fresh_pool74_price_listed_20260102_20260622"
        / "daily_selector_artifacts",
        "evidence_grade": "current_pool_price_listed_reconstruction",
    },
    "pit_confirmed": {
        "selector_dir": _ROOT
        / "runtime"
        / "shadow_live"
        / "phase13_setup_first_fresh_pool74_pit_confirmed_20260102_20260622"
        / "daily_selector_artifacts",
        "evidence_grade": "local_pit_membership_confirmed_short_window",
    },
}


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--daily-panel", default=str(DEFAULT_PANEL))
    parser.add_argument("--output-json", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--min-n", type=int, default=30)
    return parser.parse_args()


def build_setup_first_selection_edge_audit(
    *,
    daily_panel_path: Path,
    output_json_path: Path,
    horizons: tuple[int, ...] = (5, 10, 21),
    min_n: int = 30,
) -> dict[str, Any]:
    panel = _load_panel(daily_panel_path)
    calendar = _calendar(panel)
    runs = []
    for mode, meta in RUNS.items():
        artifacts = _load_selector_artifacts(Path(meta["selector_dir"]))
        runs.append(
            _audit_run(
                mode=mode,
                evidence_grade=str(meta["evidence_grade"]),
                artifacts=artifacts,
                panel=panel,
                calendar=calendar,
                horizons=horizons,
                min_n=min_n,
            )
        )
    report = {
        "source": "setup_first_selection_edge_audit_v0",
        "claim_scope": "selection_only_top3_vs_same_day_active_pool_forward_returns",
        "promotion_status": "promotes_nothing_without_forward_powered_same_pipeline_evidence",
        "audit_verdict": _overall_verdict(runs),
        "daily_panel": str(daily_panel_path),
        "runs": runs,
        "honest_limits": [
            "price_listed uses current-pool reconstruction and keeps survivorship/hindsight risk",
            "pit_confirmed is cleaner local membership evidence but too short for most horizons",
            "this removes Phase13 execution, sizing, stops, and exits; it is selection-only attribution",
            "daily overlapping labels use Newey-West/HAC standard errors; non-overlap remains the cleaner but lower-power check",
        ],
    }
    output_json_path.parent.mkdir(parents=True, exist_ok=True)
    output_json_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    output_json_path.with_suffix(".md").write_text(_render_md(report), encoding="utf-8")
    return report


def _audit_run(
    *,
    mode: str,
    evidence_grade: str,
    artifacts: list[dict[str, Any]],
    panel: dict[str, list[dict[str, Any]]],
    calendar: list[str],
    horizons: tuple[int, ...],
    min_n: int,
) -> dict[str, Any]:
    days = [str(payload.get("as_of") or "")[:10] for payload in artifacts if payload.get("as_of")]
    by_horizon: dict[str, Any] = {}
    for horizon in horizons:
        daily_rows = _decision_diffs(artifacts, panel, horizon)
        non_overlap_days = set(_non_overlapping_days([row["as_of"] for row in daily_rows], horizon, calendar))
        non_overlap_rows = [row for row in daily_rows if row["as_of"] in non_overlap_days]
        by_horizon[f"{horizon}d"] = {
            "horizon_trading_days": horizon,
            "daily_hac": _hac_verdict([row["diff_selected_minus_pool"] for row in daily_rows], lag=horizon - 1, min_n=min_n),
            "non_overlapping": _iid_verdict([row["diff_selected_minus_pool"] for row in non_overlap_rows], min_n=min_n),
            "daily_sample_count": len(daily_rows),
            "non_overlapping_sample_count": len(non_overlap_rows),
            "mean_selected_forward_return": _mean([row["selected_forward_return"] for row in daily_rows]),
            "mean_pool_forward_return": _mean([row["pool_forward_return"] for row in daily_rows]),
        }
    return {
        "membership_mode": mode,
        "evidence_grade": evidence_grade,
        "selector_day_count": len(days),
        "window": {"start": min(days) if days else None, "end": max(days) if days else None},
        "by_horizon": by_horizon,
    }


def _decision_diffs(
    artifacts: list[dict[str, Any]],
    panel: dict[str, list[dict[str, Any]]],
    horizon: int,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for payload in artifacts:
        as_of = str(payload.get("as_of") or "")[:10]
        candidate_rows = [row for row in payload.get("rows") or [] if isinstance(row, dict)]
        selected = [
            str(row.get("ticker") or "").upper()
            for row in candidate_rows
            if row.get("daily_selected") is True and row.get("ticker")
        ]
        active = [str(row.get("ticker") or "").upper() for row in candidate_rows if row.get("ticker")]
        selected_returns = [_forward_return(panel, ticker, as_of, horizon) for ticker in selected]
        pool_returns = [_forward_return(panel, ticker, as_of, horizon) for ticker in active]
        selected_clean = [value for value in selected_returns if value is not None]
        pool_clean = [value for value in pool_returns if value is not None]
        if not selected_clean or len(pool_clean) < 5:
            continue
        selected_mean = statistics.fmean(selected_clean)
        pool_mean = statistics.fmean(pool_clean)
        rows.append(
            {
                "as_of": as_of,
                "selected_count": len(selected_clean),
                "pool_count": len(pool_clean),
                "selected_forward_return": round(selected_mean, 10),
                "pool_forward_return": round(pool_mean, 10),
                "diff_selected_minus_pool": round(selected_mean - pool_mean, 10),
            }
        )
    return rows


def _hac_verdict(diffs: list[float], *, lag: int, min_n: int, z: float = 1.96) -> dict[str, Any]:
    clean = [float(value) for value in diffs if value is not None and math.isfinite(float(value))]
    n = len(clean)
    if n < min_n:
        return {"verdict": "underpowered", "effective_n": n, "t_stat": None, "mean_diff": _mean(clean)}
    mean = statistics.fmean(clean)
    centered = [value - mean for value in clean]
    max_lag = min(lag, n - 1)
    gamma0 = sum(value * value for value in centered) / n
    variance = gamma0
    for k in range(1, max_lag + 1):
        gamma = sum(centered[t] * centered[t - k] for t in range(k, n)) / n
        weight = 1.0 - k / (max_lag + 1)
        variance += 2.0 * weight * gamma
    variance = max(variance, 0.0)
    se_mean = math.sqrt(variance / n) if variance > 0 else 0.0
    t_stat = mean / se_mean if se_mean > 0 else 0.0
    if t_stat >= z:
        verdict = "hac_powered_win"
    elif t_stat <= -z:
        verdict = "hac_powered_loss"
    else:
        verdict = "hac_powered_no_edge"
    return {
        "verdict": verdict,
        "effective_n": n,
        "lag": max_lag,
        "t_stat": round(t_stat, 6),
        "mean_diff": round(mean, 10),
        "std_error": round(se_mean, 10),
    }


def _iid_verdict(diffs: list[float], *, min_n: int, z: float = 1.96) -> dict[str, Any]:
    clean = [float(value) for value in diffs if value is not None and math.isfinite(float(value))]
    n = len(clean)
    if n < min_n:
        return {"verdict": "underpowered", "effective_n": n, "t_stat": None, "mean_diff": _mean(clean)}
    mean = statistics.fmean(clean)
    std = statistics.pstdev(clean)
    se = std / math.sqrt(n) if std > 0 else 0.0
    t_stat = mean / se if se > 0 else 0.0
    if t_stat >= z:
        verdict = "powered_win"
    elif t_stat <= -z:
        verdict = "powered_loss"
    else:
        verdict = "powered_no_edge"
    return {"verdict": verdict, "effective_n": n, "t_stat": round(t_stat, 6), "mean_diff": round(mean, 10)}


def _non_overlapping_days(days: list[str], horizon: int, calendar: list[str]) -> list[str]:
    day_set = set(days)
    ordered = [day for day in calendar if day in day_set]
    selected: list[str] = []
    last_idx: int | None = None
    for day in ordered:
        idx = calendar.index(day)
        if last_idx is None or idx - last_idx >= horizon:
            selected.append(day)
            last_idx = idx
    return selected


def _forward_return(
    panel: dict[str, list[dict[str, Any]]],
    ticker: str,
    as_of: str,
    horizon: int,
) -> float | None:
    series = panel.get(str(ticker).upper()) or []
    anchor = None
    for idx, row in enumerate(series):
        if str(row.get("date") or "") >= as_of:
            anchor = idx
            break
    if anchor is None or anchor + horizon >= len(series):
        return None
    start = _to_float(series[anchor].get("close"))
    end = _to_float(series[anchor + horizon].get("close"))
    if start is None or start <= 0 or end is None:
        return None
    return end / start - 1.0


def _load_selector_artifacts(path: Path) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for artifact in sorted(path.glob("daily_selector_*.json")):
        if artifact.parent.name == "snapshots":
            continue
        try:
            payload = json.loads(artifact.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict):
            payloads.append(payload)
    return payloads


def _load_panel(path: Path) -> dict[str, list[dict[str, Any]]]:
    panel: dict[str, list[dict[str, Any]]] = defaultdict(list)
    with path.open() as handle:
        for row in csv.DictReader(handle):
            ticker = str(row.get("ticker") or "").upper()
            day = str(row.get("date") or "")[:10]
            close = _to_float(row.get("close"))
            if ticker and day and close is not None and close > 0:
                panel[ticker].append({"date": day, "close": close})
    for rows in panel.values():
        rows.sort(key=lambda row: row["date"])
    return dict(panel)


def _calendar(panel: dict[str, list[dict[str, Any]]]) -> list[str]:
    return sorted({str(row.get("date") or "")[:10] for rows in panel.values() for row in rows if row.get("date")})


def _overall_verdict(runs: list[dict[str, Any]]) -> str:
    pit = next((run for run in runs if run.get("membership_mode") == "pit_confirmed"), {})
    pit_hac_wins = [
        horizon
        for horizon in (pit.get("by_horizon") or {}).values()
        if (horizon.get("daily_hac") or {}).get("verdict") == "hac_powered_win"
    ]
    price = next((run for run in runs if run.get("membership_mode") == "price_listed"), {})
    price_hac_wins = [
        horizon
        for horizon in (price.get("by_horizon") or {}).values()
        if (horizon.get("daily_hac") or {}).get("verdict") == "hac_powered_win"
    ]
    if pit_hac_wins:
        return "selection_edge_supported_in_short_pit_hac_not_promotion_grade"
    if price_hac_wins:
        return "selection_edge_supported_only_in_reconstruction_hac"
    return "no_powered_selection_edge_detected"


def _render_md(report: dict[str, Any]) -> str:
    lines = [
        "# Setup-First Selection Edge Audit",
        "",
        f"- audit_verdict: `{report['audit_verdict']}`",
        f"- claim_scope: `{report['claim_scope']}`",
        f"- promotion_status: `{report['promotion_status']}`",
        "",
        "| Mode | Horizon | Daily HAC verdict | HAC mean diff | HAC n | Non-overlap verdict | Non-overlap n | Selected avg | Pool avg |",
        "|---|---:|---|---:|---:|---|---:|---:|---:|",
    ]
    for run in report["runs"]:
        for horizon, payload in run["by_horizon"].items():
            hac = payload["daily_hac"]
            non = payload["non_overlapping"]
            lines.append(
                "| "
                + " | ".join(
                    [
                        str(run["membership_mode"]),
                        horizon,
                        str(hac.get("verdict")),
                        _pct(hac.get("mean_diff")),
                        str(hac.get("effective_n")),
                        str(non.get("verdict")),
                        str(non.get("effective_n")),
                        _pct(payload.get("mean_selected_forward_return")),
                        _pct(payload.get("mean_pool_forward_return")),
                    ]
                )
                + " |"
            )
    lines.extend(["", "## Honest Limits", ""])
    for limit in report["honest_limits"]:
        lines.append(f"- {limit}")
    return "\n".join(lines) + "\n"


def _mean(values: list[float]) -> float | None:
    clean = [float(value) for value in values if value is not None and math.isfinite(float(value))]
    return round(statistics.fmean(clean), 10) if clean else None


def _pct(value: Any) -> str:
    number = _to_float(value)
    return "--" if number is None else f"{number * 100:.2f}%"


def _to_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def main() -> None:
    args = _parse_args()
    report = build_setup_first_selection_edge_audit(
        daily_panel_path=Path(args.daily_panel),
        output_json_path=Path(args.output_json),
        min_n=args.min_n,
    )
    print(json.dumps({"audit_verdict": report["audit_verdict"], "runs": report["runs"]}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
