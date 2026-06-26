"""
Flow Engine Audit.

Audit-only methodology:
- use existing replay candidate panels and forward labels
- validate whether historical capital_flow signals have independent predictive power
- do not modify production ranking, FIE scoring, recovery logic, Level2, or order-flow modules
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import phase8_execution_path_audit as phase8


REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_RAW_REPLAY = REPO_ROOT / "full_agent_replay_24m.json"
DEFAULT_PANEL_CACHE = REPO_ROOT / "tmp" / "flow_engine_candidate_panel.json"
DEFAULT_JSON = REPO_ROOT / "flow_engine_audit_report.json"
DEFAULT_MD = REPO_ROOT / "flow_engine_audit_summary.md"
DEFAULT_DECILE_CSV = REPO_ROOT / "flow_engine_deciles.csv"
DEFAULT_PORTFOLIO_CSV = REPO_ROOT / "flow_engine_standalone_portfolio.csv"

HORIZONS = (1, 3, 5, 10, 20)
TOP_N_CONFIGS = (1, 3, 5)


def _safe_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 6) if values else None


def _t_stat(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    stdev = statistics.pstdev(values)
    if stdev == 0:
        return None
    return round(statistics.mean(values) / (stdev / math.sqrt(len(values))), 6)


def _hit_rate(values: list[float]) -> float | None:
    return round(sum(1 for value in values if value > 0.0) / len(values), 6) if values else None


def _rankdata(values: list[float]) -> list[float]:
    ordered = sorted(enumerate(values), key=lambda item: item[1])
    ranks = [0.0] * len(values)
    idx = 0
    while idx < len(ordered):
        j = idx
        while j + 1 < len(ordered) and ordered[j + 1][1] == ordered[idx][1]:
            j += 1
        rank = (idx + j + 2) / 2.0
        for k in range(idx, j + 1):
            ranks[ordered[k][0]] = rank
        idx = j + 1
    return ranks


def _corr(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2 or len(xs) != len(ys):
        return None
    mean_x = statistics.mean(xs)
    mean_y = statistics.mean(ys)
    den_x = math.sqrt(sum((x - mean_x) ** 2 for x in xs))
    den_y = math.sqrt(sum((y - mean_y) ** 2 for y in ys))
    if den_x == 0 or den_y == 0:
        return None
    return round(sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / (den_x * den_y), 6)


def _future_key(horizon: int, target: str) -> str:
    suffix = "alpha" if target == "alpha" else "return"
    return f"future_{horizon}d_{suffix}"


def _flow_score(row: dict[str, Any]) -> float | None:
    active = row.get("active_factor_values") or {}
    flow = row.get("capital_flow") or {}
    return _safe_float(flow.get("score") or active.get("capital_flow_score"))


def _flow_state(row: dict[str, Any]) -> str:
    flow = row.get("capital_flow") or {}
    verdict = str(flow.get("verdict") or "").lower()
    score = _flow_score(row)
    if verdict == "accumulation" or (score is not None and score >= 72.0):
        return "ACCUMULATION"
    if verdict in {"constructive", "mixed"} or (score is not None and score >= 55.0):
        return "CONSTRUCTIVE"
    if verdict == "distribution" or (score is not None and score <= 38.0):
        return "DISTRIBUTION"
    return "NEUTRAL"


def _flow_components(row: dict[str, Any]) -> dict[str, float | None]:
    flow = row.get("capital_flow") or {}
    components = flow.get("components") or {}
    return {
        "flow_score": _flow_score(row),
        "relative_strength": _safe_float(components.get("relative_strength") or flow.get("relative_strength_score")),
        "relative_volume": _safe_float(components.get("relative_volume") or components.get("volume_confirmation") or flow.get("volume_score")),
        "accumulation_distribution": _safe_float(components.get("accumulation_distribution") or flow.get("accumulation_distribution_score")),
        "sector_rotation": _safe_float(components.get("sector_rotation") or components.get("theme_rotation") or flow.get("theme_rotation_score")),
        "event_reaction": _safe_float(components.get("event_reaction") or flow.get("event_reaction_score")),
    }


def _usable_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    usable = []
    for row in rows:
        if _flow_score(row) is None:
            continue
        if all(row.get(_future_key(h, "alpha")) is None for h in HORIZONS):
            continue
        usable.append(row)
    return usable


def load_flow_panel(raw_replay: Path, cache_path: Path) -> dict[str, Any]:
    if cache_path.exists():
        with cache_path.open() as fh:
            cached = json.load(fh)
        if cached.get("coverage", {}).get("candidate_count", 0) > 0:
            return cached
    original_cache = phase8.PANEL_CACHE
    phase8.PANEL_CACHE = cache_path
    try:
        dataset = phase8._build_candidate_panel(phase8._load_json(raw_replay))
    finally:
        phase8.PANEL_CACHE = original_cache
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(dataset, indent=2) + "\n")
    return dataset


def compute_ic(rows: list[dict[str, Any]], *, signal: str = "flow_score", target: str = "alpha") -> dict[str, Any]:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_date[str(row.get("date") or "")].append(row)
    result: dict[str, Any] = {}
    for horizon in HORIZONS:
        pearson_values: list[float] = []
        rank_values: list[float] = []
        for day_rows in by_date.values():
            pairs = []
            for row in day_rows:
                score = _flow_components(row).get(signal)
                value = _safe_float(row.get(_future_key(horizon, target)))
                if score is not None and value is not None:
                    pairs.append((float(score), value))
            if len(pairs) < 3:
                continue
            xs = [x for x, _ in pairs]
            ys = [y for _, y in pairs]
            ic = _corr(xs, ys)
            rank_ic = _corr(_rankdata(xs), _rankdata(ys))
            if ic is not None:
                pearson_values.append(ic)
            if rank_ic is not None:
                rank_values.append(rank_ic)
        pooled = [
            (float(_flow_components(row)[signal]), float(row[_future_key(horizon, target)]))
            for row in rows
            if _flow_components(row).get(signal) is not None and row.get(_future_key(horizon, target)) is not None
        ]
        pooled_ic = _corr([x for x, _ in pooled], [y for _, y in pooled]) if len(pooled) >= 3 else None
        pooled_rank_ic = _corr(_rankdata([x for x, _ in pooled]), _rankdata([y for _, y in pooled])) if len(pooled) >= 3 else None
        result[f"{horizon}d"] = {
            "sample_days": len(pearson_values),
            "sample_size": len(pooled),
            "daily_ic_mean": _mean(pearson_values),
            "daily_ic_t_stat": _t_stat(pearson_values),
            "daily_rank_ic_mean": _mean(rank_values),
            "daily_rank_ic_t_stat": _t_stat(rank_values),
            "pooled_ic": pooled_ic,
            "pooled_rank_ic": pooled_rank_ic,
        }
    return result


def compute_component_ic(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        signal: compute_ic(rows, signal=signal, target="alpha")
        for signal in (
            "flow_score",
            "relative_strength",
            "relative_volume",
            "accumulation_distribution",
            "sector_rotation",
            "event_reaction",
        )
    }


def _assign_daily_deciles(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_date[str(row.get("date") or "")].append(row)
    enriched: list[dict[str, Any]] = []
    for day_rows in by_date.values():
        usable = [row for row in day_rows if _flow_score(row) is not None]
        usable.sort(key=lambda row: (_flow_score(row) or 0.0, str(row.get("ticker") or "")))
        n = len(usable)
        for idx, row in enumerate(usable):
            decile = min(10, int(idx * 10 / max(1, n)) + 1)
            enriched.append({**row, "flow_decile": decile})
    return enriched


def compute_deciles(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    deciled = _assign_daily_deciles(rows)
    csv_rows: list[dict[str, Any]] = []
    summary: dict[str, Any] = {}
    for decile in range(1, 11):
        bucket = [row for row in deciled if row.get("flow_decile") == decile]
        out: dict[str, Any] = {"flow_decile": decile, "count": len(bucket)}
        for horizon in HORIZONS:
            alphas = [float(row[_future_key(horizon, "alpha")]) for row in bucket if row.get(_future_key(horizon, "alpha")) is not None]
            returns = [float(row[_future_key(horizon, "return")]) for row in bucket if row.get(_future_key(horizon, "return")) is not None]
            out[f"mean_alpha_{horizon}d"] = _mean(alphas)
            out[f"mean_return_{horizon}d"] = _mean(returns)
            out[f"hit_rate_alpha_{horizon}d"] = _hit_rate(alphas)
        csv_rows.append(out)
    for horizon in HORIZONS:
        bottom = next((row for row in csv_rows if row["flow_decile"] == 1), {})
        top = next((row for row in csv_rows if row["flow_decile"] == 10), {})
        top_alpha = _safe_float(top.get(f"mean_alpha_{horizon}d"))
        bottom_alpha = _safe_float(bottom.get(f"mean_alpha_{horizon}d"))
        values = [_safe_float(row.get(f"mean_alpha_{horizon}d")) for row in csv_rows]
        clean = [value for value in values if value is not None]
        monotonic = all(clean[i] <= clean[i + 1] for i in range(len(clean) - 1)) if len(clean) >= 2 else False
        summary[f"{horizon}d"] = {
            "top_decile_alpha": top_alpha,
            "bottom_decile_alpha": bottom_alpha,
            "top_bottom_spread": round(top_alpha - bottom_alpha, 6) if top_alpha is not None and bottom_alpha is not None else None,
            "monotonic_non_decreasing": monotonic,
        }
    return csv_rows, summary


def compute_event_study(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_ticker: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_ticker[str(row.get("ticker") or "").upper()].append(row)
    events: dict[str, list[dict[str, Any]]] = {
        "enter_accumulation": [],
        "flow_score_jump_10": [],
        "flow_score_drop_10": [],
        "enter_distribution": [],
    }
    for ticker_rows in by_ticker.values():
        ticker_rows.sort(key=lambda row: str(row.get("date") or ""))
        previous: dict[str, Any] | None = None
        for row in ticker_rows:
            state = _flow_state(row)
            score = _flow_score(row)
            prev_state = _flow_state(previous) if previous else None
            prev_score = _flow_score(previous) if previous else None
            if prev_state != "ACCUMULATION" and state == "ACCUMULATION":
                events["enter_accumulation"].append(row)
            if prev_state != "DISTRIBUTION" and state == "DISTRIBUTION":
                events["enter_distribution"].append(row)
            if score is not None and prev_score is not None and score - prev_score >= 10.0:
                events["flow_score_jump_10"].append(row)
            if score is not None and prev_score is not None and prev_score - score >= 10.0:
                events["flow_score_drop_10"].append(row)
            previous = row
    baseline = rows
    report: dict[str, Any] = {}
    for event_name, event_rows in events.items():
        item: dict[str, Any] = {"event_count": len(event_rows)}
        for horizon in HORIZONS:
            event_alpha = [
                float(row[_future_key(horizon, "alpha")])
                for row in event_rows
                if row.get(_future_key(horizon, "alpha")) is not None
            ]
            base_alpha = [
                float(row[_future_key(horizon, "alpha")])
                for row in baseline
                if row.get(_future_key(horizon, "alpha")) is not None
            ]
            event_mean = _mean(event_alpha)
            baseline_mean = _mean(base_alpha)
            item[f"mean_alpha_{horizon}d"] = event_mean
            item[f"baseline_mean_alpha_{horizon}d"] = baseline_mean
            item[f"event_minus_baseline_{horizon}d"] = (
                round(float(event_mean) - float(baseline_mean), 6)
                if event_mean is not None and baseline_mean is not None
                else None
            )
            item[f"hit_rate_{horizon}d"] = _hit_rate(event_alpha)
            item[f"t_stat_{horizon}d"] = _t_stat(event_alpha)
        report[event_name] = item
    return report


def compute_state_transitions(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_ticker: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_ticker[str(row.get("ticker") or "").upper()].append(row)
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ticker_rows in by_ticker.values():
        ticker_rows.sort(key=lambda row: str(row.get("date") or ""))
        previous: dict[str, Any] | None = None
        for row in ticker_rows:
            if previous is None:
                previous = row
                continue
            key = f"{_flow_state(previous)}->{_flow_state(row)}"
            grouped[key].append(row)
            previous = row
    report: dict[str, Any] = {}
    for transition, transition_rows in sorted(grouped.items()):
        item: dict[str, Any] = {"count": len(transition_rows)}
        for horizon in HORIZONS:
            alphas = [
                float(row[_future_key(horizon, "alpha")])
                for row in transition_rows
                if row.get(_future_key(horizon, "alpha")) is not None
            ]
            item[f"mean_alpha_{horizon}d"] = _mean(alphas)
            item[f"hit_rate_{horizon}d"] = _hit_rate(alphas)
            item[f"t_stat_{horizon}d"] = _t_stat(alphas)
        report[transition] = item
    return report


def compute_standalone_portfolio(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_date[str(row.get("date") or "")].append(row)
    csv_rows: list[dict[str, Any]] = []
    summary: dict[str, Any] = {}
    for horizon in HORIZONS:
        for top_n in TOP_N_CONFIGS:
            daily_returns: list[float] = []
            daily_alphas: list[float] = []
            for day, day_rows in by_date.items():
                usable = [
                    row for row in day_rows
                    if _flow_score(row) is not None and row.get(_future_key(horizon, "alpha")) is not None
                ]
                usable.sort(key=lambda row: (_flow_score(row) or -999.0, str(row.get("ticker") or "")), reverse=True)
                selected = usable[:top_n]
                if not selected:
                    continue
                ret_values = [
                    float(row[_future_key(horizon, "return")])
                    for row in selected
                    if row.get(_future_key(horizon, "return")) is not None
                ]
                alpha_values = [float(row[_future_key(horizon, "alpha")]) for row in selected]
                if alpha_values:
                    daily_alphas.append(statistics.mean(alpha_values))
                if ret_values:
                    daily_returns.append(statistics.mean(ret_values))
                csv_rows.append({
                    "date": day,
                    "horizon": horizon,
                    "top_n": top_n,
                    "selected_tickers": ",".join(str(row.get("ticker") or "") for row in selected),
                    "mean_flow_score": _mean([float(_flow_score(row) or 0.0) for row in selected]),
                    "forward_return": _mean(ret_values),
                    "forward_alpha": _mean(alpha_values),
                })
            key = f"top{top_n}_{horizon}d"
            summary[key] = {
                "observations": len(daily_alphas),
                "mean_return": _mean(daily_returns),
                "mean_alpha": _mean(daily_alphas),
                "median_alpha": _median(daily_alphas),
                "hit_rate_alpha": _hit_rate(daily_alphas),
                "t_stat_alpha": _t_stat(daily_alphas),
            }
    return csv_rows, summary


def build_verdict(report: dict[str, Any]) -> dict[str, Any]:
    ic_20 = report["ic"]["flow_score"]["20d"]
    decile_20 = report["decile_summary"]["20d"]
    event_acc = report["event_study"].get("enter_accumulation", {})
    transitions = report["state_transition_performance"]
    portfolio = report["standalone_portfolio_summary"].get("top3_20d", {})

    ic_pass = (
        (_safe_float(ic_20.get("daily_rank_ic_mean")) or 0.0) > 0.03
        and (_safe_float(ic_20.get("daily_rank_ic_t_stat")) or 0.0) > 1.5
    )
    decile_pass = (_safe_float(decile_20.get("top_bottom_spread")) or 0.0) > 0.01
    event_pass = (_safe_float(event_acc.get("event_minus_baseline_20d")) or 0.0) > 0.0
    transition_pass = any(
        key.endswith("->ACCUMULATION")
        and (_safe_float(value.get("mean_alpha_20d")) or 0.0) > 0.0
        and value.get("count", 0) >= 20
        for key, value in transitions.items()
    )
    portfolio_pass = (
        (_safe_float(portfolio.get("mean_alpha")) or 0.0) > 0.0
        and (_safe_float(portfolio.get("t_stat_alpha")) or 0.0) > 1.0
    )
    flags = {
        "ic_pass": ic_pass,
        "decile_pass": decile_pass,
        "event_study_pass": event_pass,
        "state_transition_pass": transition_pass,
        "standalone_portfolio_pass": portfolio_pass,
    }
    passed = all(flags.values())
    return {
        "final_verdict": "FLOW_ENGINE_INDEPENDENT_EDGE_CONFIRMED" if passed else "FLOW_ENGINE_INDEPENDENT_EDGE_NOT_PROVEN",
        "proceed_to_recovery_level2_orderflow": bool(passed),
        "blocked_modules_until_pass": [] if passed else ["Recovery Engine", "Level2", "Order Flow"],
        "flags": flags,
    }


def build_summary_markdown(report: dict[str, Any]) -> str:
    verdict = report["verdict"]
    ic20 = report["ic"]["flow_score"]["20d"]
    dec20 = report["decile_summary"]["20d"]
    event = report["event_study"].get("enter_accumulation", {})
    portfolio = report["standalone_portfolio_summary"].get("top3_20d", {})
    lines = [
        "# Flow Engine Audit Summary",
        "",
        f"- Final verdict: `{verdict['final_verdict']}`",
        f"- Proceed to Recovery/Level2/Order Flow: `{verdict['proceed_to_recovery_level2_orderflow']}`",
        f"- Blocked modules until pass: `{', '.join(verdict['blocked_modules_until_pass']) or 'none'}`",
        "",
        "## Gate Results",
        f"- IC pass: `{verdict['flags']['ic_pass']}`",
        f"- Decile pass: `{verdict['flags']['decile_pass']}`",
        f"- Event Study pass: `{verdict['flags']['event_study_pass']}`",
        f"- State Transition pass: `{verdict['flags']['state_transition_pass']}`",
        f"- Standalone Portfolio pass: `{verdict['flags']['standalone_portfolio_pass']}`",
        "",
        "## Key Evidence",
        f"- 20D daily rank IC mean: `{ic20.get('daily_rank_ic_mean')}`",
        f"- 20D daily rank IC t-stat: `{ic20.get('daily_rank_ic_t_stat')}`",
        f"- 20D decile top-bottom alpha spread: `{dec20.get('top_bottom_spread')}`",
        f"- Enter-accumulation 20D event-minus-baseline alpha: `{event.get('event_minus_baseline_20d')}`",
        f"- Standalone Top3 20D mean alpha: `{portfolio.get('mean_alpha')}`",
        f"- Standalone Top3 20D alpha t-stat: `{portfolio.get('t_stat_alpha')}`",
        "",
        "## Interpretation",
        "- IC is the hard gate for independent cross-sectional prediction.",
        "- Positive decile/event/portfolio results are insufficient when daily rank IC is negative.",
        "- Current evidence can reflect theme, regime, beta, or time-window concentration rather than a broadly reliable Flow ranking signal.",
        "",
        "## Data Boundary",
        "- Historical audit uses replay-stored `capital_flow` / `capital_flow_score` signals, not newly backfilled 1min Phase 1 data.",
        "- Production ranking, Recovery Engine, Level2, and Order Flow modules were not modified.",
    ]
    return "\n".join(lines) + "\n"


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("")
        return
    fieldnames = sorted({key for row in rows for key in row})
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def run_flow_engine_audit(
    *,
    raw_replay: Path,
    panel_cache: Path,
    out_json: Path,
    out_md: Path,
    decile_csv: Path,
    portfolio_csv: Path,
) -> dict[str, Any]:
    dataset = load_flow_panel(raw_replay, panel_cache)
    rows = _usable_rows(dataset["rows"])
    decile_rows, decile_summary = compute_deciles(rows)
    portfolio_rows, portfolio_summary = compute_standalone_portfolio(rows)
    report: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "raw_replay": str(raw_replay),
        "data_boundary": {
            "source": "replay_candidate_panel",
            "flow_signal": "capital_flow.score / active_factor_values.capital_flow_score",
            "historical_1min_phase1_backfill_used": False,
            "production_logic_modified": False,
            "blocked_modules": ["Recovery Engine", "Level2", "Order Flow"],
        },
        "coverage": {
            **dataset.get("coverage", {}),
            "usable_flow_rows": len(rows),
        },
        "ic": compute_component_ic(rows),
        "decile_summary": decile_summary,
        "event_study": compute_event_study(rows),
        "state_transition_performance": compute_state_transitions(rows),
        "standalone_portfolio_summary": portfolio_summary,
    }
    report["verdict"] = build_verdict(report)
    out_json.write_text(json.dumps(report, indent=2) + "\n")
    out_md.write_text(build_summary_markdown(report))
    _write_csv(decile_csv, decile_rows)
    _write_csv(portfolio_csv, portfolio_rows)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Flow Engine independent edge audit.")
    parser.add_argument("--raw-replay", type=Path, default=DEFAULT_RAW_REPLAY)
    parser.add_argument("--panel-cache", type=Path, default=DEFAULT_PANEL_CACHE)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_MD)
    parser.add_argument("--decile-csv", type=Path, default=DEFAULT_DECILE_CSV)
    parser.add_argument("--portfolio-csv", type=Path, default=DEFAULT_PORTFOLIO_CSV)
    args = parser.parse_args()
    report = run_flow_engine_audit(
        raw_replay=args.raw_replay,
        panel_cache=args.panel_cache,
        out_json=args.out_json,
        out_md=args.out_md,
        decile_csv=args.decile_csv,
        portfolio_csv=args.portfolio_csv,
    )
    print(json.dumps({
        "final_verdict": report["verdict"]["final_verdict"],
        "proceed": report["verdict"]["proceed_to_recovery_level2_orderflow"],
        "usable_flow_rows": report["coverage"]["usable_flow_rows"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
