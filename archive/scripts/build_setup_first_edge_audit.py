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
DEFAULT_MEMBERSHIP = _ROOT / "runtime" / "pool_intelligence" / "pool74_membership_timeline.json"
DEFAULT_OUTPUT = _ROOT / "runtime" / "pool_intelligence" / "setup_first_edge_audit.json"

RUNS = {
    "price_listed": {
        "selector_report": _ROOT
        / "runtime"
        / "shadow_live"
        / "phase13_setup_first_fresh_pool74_price_listed_20260102_20260622"
        / "setup_first_selector_challenger_report.json",
        "replay_report": _ROOT
        / "runtime"
        / "shadow_live"
        / "phase13_setup_first_fresh_pool74_price_listed_20260102_20260622"
        / "artifact_shadow_replay"
        / "phase13_artifact_shadow_replay_report.json",
        "evidence_grade": "current_pool_price_listed_reconstruction",
    },
    "pit_confirmed": {
        "selector_report": _ROOT
        / "runtime"
        / "shadow_live"
        / "phase13_setup_first_fresh_pool74_pit_confirmed_20260102_20260622"
        / "setup_first_selector_challenger_report.json",
        "replay_report": _ROOT
        / "runtime"
        / "shadow_live"
        / "phase13_setup_first_fresh_pool74_pit_confirmed_20260102_20260622"
        / "artifact_shadow_replay"
        / "phase13_artifact_shadow_replay_report.json",
        "evidence_grade": "local_pit_membership_confirmed_short_window",
    },
}


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--daily-panel", default=str(DEFAULT_PANEL))
    parser.add_argument("--membership-timeline", default=str(DEFAULT_MEMBERSHIP))
    parser.add_argument("--output-json", default=str(DEFAULT_OUTPUT))
    return parser.parse_args()


def build_setup_first_edge_audit(
    *,
    daily_panel_path: Path,
    membership_timeline_path: Path,
    output_json_path: Path,
) -> dict[str, Any]:
    panel = _load_panel(daily_panel_path)
    membership = json.loads(membership_timeline_path.read_text(encoding="utf-8"))
    run_results = []
    for mode, paths in RUNS.items():
        selector_report = _load_json(paths["selector_report"])
        replay_report = _load_json(paths["replay_report"])
        run_results.append(
            _audit_run(
                mode=mode,
                evidence_grade=str(paths["evidence_grade"]),
                selector_report=selector_report,
                replay_report=replay_report,
                membership=membership,
                panel=panel,
            )
        )
    report = {
        "source": "setup_first_edge_audit_v0",
        "claim_scope": "same_pool_membership_sensitivity_capital_efficiency_vs_buy_hold_baselines",
        "promotion_status": "promotes_nothing_without_out_of_sample_powered_evidence",
        "audit_verdict": _overall_verdict(run_results),
        "membership_timeline": str(membership_timeline_path),
        "daily_panel": str(daily_panel_path),
        "runs": run_results,
        "honest_limits": [
            "price_listed is a current-pool reconstruction and keeps survivorship/hindsight risk",
            "pit_confirmed is cleaner local membership evidence but only covers the local PIT artifact window",
            "Phase13 execution replay is one path, not a powered statistical test",
            "gross-matched buy-hold is an exposure-scaled capital-efficiency comparator, not proof of risk improvement",
            "same-exposure drawdown must be read separately from return; return/maxDD can improve because return rises while drawdown does not",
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
    selector_report: dict[str, Any],
    replay_report: dict[str, Any],
    membership: dict[str, Any],
    panel: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    days = selector_report.get("available_selector_days") or []
    start = str(days[0]) if days else str((selector_report.get("requested_window") or {}).get("start") or "")
    end = str(days[-1]) if days else str((selector_report.get("requested_window") or {}).get("end") or "")
    active_tickers = _active_tickers(membership, mode, start)
    buy_hold = _buy_hold_curve(panel=panel, tickers=active_tickers, start_date=start, end_date=end)
    metrics = replay_report.get("metrics") or {}
    max_gross = _to_float(metrics.get("portfolio_max_gross_exposure_pct")) or 0.0
    gross_matched = _cash_scaled_curve(buy_hold["equity_curve"], max_gross)
    full_metrics = _metrics([row["value"] for row in buy_hold["equity_curve"]], buy_hold["initial_capital"])
    gross_metrics = _metrics([row["value"] for row in gross_matched], buy_hold["initial_capital"])
    setup_return = _to_float(metrics.get("portfolio_total_return"))
    setup_maxdd = _to_float(metrics.get("portfolio_max_drawdown"))
    setup_romad = _return_over_maxdd(setup_return, setup_maxdd)
    return {
        "membership_mode": mode,
        "evidence_grade": evidence_grade,
        "window": {"start": start, "end": end},
        "selector_day_count": len(days),
        "active_ticker_count_at_start": len(active_tickers),
        "setup_first_execution": {
            "portfolio_total_return": setup_return,
            "portfolio_max_drawdown": setup_maxdd,
            "return_over_maxdd": setup_romad,
            "portfolio_max_gross_exposure_pct": max_gross,
            "trade_count": metrics.get("trade_count"),
            "win_rate": metrics.get("win_rate"),
            "profit_factor": metrics.get("profit_factor"),
            "avg_holding_period": metrics.get("avg_holding_period"),
        },
        "baselines": {
            "full_pool_buy_hold": full_metrics,
            "gross_matched_pool_buy_hold": {
                **gross_metrics,
                "gross_match_pct": max_gross,
            },
        },
        "differentials": {
            "return_vs_full_pool_buy_hold": _diff(setup_return, full_metrics.get("total_return")),
            "return_vs_gross_matched_buy_hold": _diff(setup_return, gross_metrics.get("total_return")),
            "maxdd_vs_full_pool_buy_hold": _diff(setup_maxdd, full_metrics.get("max_drawdown")),
            "maxdd_vs_gross_matched_buy_hold": _diff(setup_maxdd, gross_metrics.get("max_drawdown")),
            "return_over_maxdd_vs_gross_matched": _diff(setup_romad, gross_metrics.get("return_over_maxdd")),
        },
        "edge_read": _edge_read(
            mode=mode,
            setup_return=setup_return,
            setup_maxdd=setup_maxdd,
            gross_return=gross_metrics.get("total_return"),
            gross_maxdd=gross_metrics.get("max_drawdown"),
            selector_day_count=len(days),
        ),
    }


def _active_tickers(membership: dict[str, Any], mode: str, day: str) -> list[str]:
    tickers: list[str] = []
    for row in membership.get("tickers") or []:
        ticker = str(row.get("ticker") or "").upper()
        start = (row.get("membership_start_by_mode") or {}).get(mode)
        if ticker and start and str(start) <= day:
            tickers.append(ticker)
    return sorted(tickers)


def _load_panel(path: Path) -> dict[str, list[dict[str, Any]]]:
    panel: dict[str, list[dict[str, Any]]] = defaultdict(list)
    with path.open() as handle:
        for row in csv.DictReader(handle):
            ticker = str(row.get("ticker") or "").upper()
            day = str(row.get("date") or "")[:10]
            close = _to_float(row.get("close"))
            if not ticker or not day or close is None or close <= 0:
                continue
            panel[ticker].append({"date": day, "close": close})
    for rows in panel.values():
        rows.sort(key=lambda row: row["date"])
    return dict(panel)


def _buy_hold_curve(
    *,
    panel: dict[str, list[dict[str, Any]]],
    tickers: list[str],
    start_date: str,
    end_date: str,
    initial_capital: float = 10_000.0,
) -> dict[str, Any]:
    included = []
    start_close = {}
    for ticker in tickers:
        close = _close_on(panel.get(ticker) or [], start_date)
        if close is not None and close > 0:
            included.append(ticker)
            start_close[ticker] = close
    day_set: set[str] = set()
    for ticker in included:
        for row in panel.get(ticker) or []:
            day = str(row.get("date") or "")[:10]
            if start_date <= day <= end_date:
                day_set.add(day)
    days = sorted(day_set)
    alloc = initial_capital / len(included) if included else 0.0
    shares = {ticker: alloc / start_close[ticker] for ticker in included}
    last_close = dict(start_close)
    curve = []
    for day in days:
        value = 0.0
        for ticker in included:
            close = _close_on(panel.get(ticker) or [], day)
            if close is not None and close > 0:
                last_close[ticker] = close
            value += shares[ticker] * last_close[ticker]
        curve.append({"date": day, "value": round(value, 6)})
    return {
        "initial_capital": initial_capital,
        "included_tickers": included,
        "equity_curve": curve,
    }


def _cash_scaled_curve(equity_curve: list[dict[str, Any]], gross: float) -> list[dict[str, Any]]:
    if not equity_curve:
        return []
    initial = equity_curve[0]["value"]
    return [
        {
            "date": row["date"],
            "value": round(initial * (1.0 - gross) + float(row["value"]) * gross, 6),
        }
        for row in equity_curve
    ]


def _metrics(values: list[float], initial_capital: float) -> dict[str, Any]:
    if not values:
        return {"total_return": None, "max_drawdown": None, "return_over_maxdd": None, "n_days": 0}
    total_return = values[-1] / initial_capital - 1.0
    peak = values[0]
    maxdd = 0.0
    for value in values:
        peak = max(peak, value)
        if peak > 0:
            maxdd = min(maxdd, value / peak - 1.0)
    daily = [
        values[idx] / values[idx - 1] - 1.0
        for idx in range(1, len(values))
        if values[idx - 1] > 0
    ]
    return {
        "total_return": round(total_return, 10),
        "max_drawdown": round(maxdd, 10),
        "return_over_maxdd": _return_over_maxdd(total_return, maxdd),
        "annualized_vol": round(statistics.stdev(daily) * math.sqrt(252), 10) if len(daily) >= 2 else None,
        "n_days": len(values),
    }


def _edge_read(
    *,
    mode: str,
    setup_return: float | None,
    setup_maxdd: float | None,
    gross_return: float | None,
    gross_maxdd: float | None,
    selector_day_count: int,
) -> dict[str, Any]:
    beats_return = setup_return is not None and gross_return is not None and setup_return > gross_return
    improves_drawdown = setup_maxdd is not None and gross_maxdd is not None and setup_maxdd > gross_maxdd
    if mode == "pit_confirmed":
        status = "positive_pit_capital_efficiency_not_powered" if beats_return else "no_positive_pit_capital_efficiency"
    else:
        status = "positive_reconstruction_capital_efficiency_not_pit_edge" if beats_return else "no_positive_reconstruction_capital_efficiency"
    return {
        "status": status,
        "beats_gross_matched_return": beats_return,
        "drawdown_improved_vs_gross_matched": improves_drawdown,
        "risk_improvement_claim_allowed": False,
        "selector_day_count": selector_day_count,
        "promotion_allowed": False,
    }


def _overall_verdict(runs: list[dict[str, Any]]) -> str:
    pit = next((run for run in runs if run.get("membership_mode") == "pit_confirmed"), {})
    price = next((run for run in runs if run.get("membership_mode") == "price_listed"), {})
    pit_positive = str((pit.get("edge_read") or {}).get("status") or "").startswith("positive")
    price_positive = str((price.get("edge_read") or {}).get("status") or "").startswith("positive")
    if pit_positive and price_positive:
        return "positive_capital_efficiency_observation_not_promotion_grade"
    if price_positive:
        return "positive_only_in_hindsight_reconstruction"
    if pit_positive:
        return "positive_only_in_short_pit_window"
    return "no_capital_efficiency_edge_vs_gross_matched_buy_hold"


def _render_md(report: dict[str, Any]) -> str:
    lines = [
        "# Setup-First Edge Audit",
        "",
        f"- audit_verdict: `{report['audit_verdict']}`",
        f"- claim_scope: `{report['claim_scope']}`",
        f"- promotion_status: `{report['promotion_status']}`",
        "",
        "| Mode | Evidence | Window | Days | Active tickers | Setup ret | Gross-matched B/H ret | Return diff | Setup DD | Gross-matched DD | DD diff | Read |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for run in report["runs"]:
        setup = run["setup_first_execution"]
        gross = run["baselines"]["gross_matched_pool_buy_hold"]
        diff = run["differentials"]
        lines.append(
            "| "
            + " | ".join(
                [
                    str(run["membership_mode"]),
                    str(run["evidence_grade"]),
                    f"{run['window']['start']}->{run['window']['end']}",
                    str(run["selector_day_count"]),
                    str(run["active_ticker_count_at_start"]),
                    _pct(setup.get("portfolio_total_return")),
                    _pct(gross.get("total_return")),
                    _pct(diff.get("return_vs_gross_matched_buy_hold")),
                    _pct(setup.get("portfolio_max_drawdown")),
                    _pct(gross.get("max_drawdown")),
                    _pct(diff.get("maxdd_vs_gross_matched_buy_hold")),
                    str(run["edge_read"]["status"]),
                ]
            )
            + " |"
        )
    lines.extend(["", "## Honest Limits", ""])
    for limit in report["honest_limits"]:
        lines.append(f"- {limit}")
    return "\n".join(lines) + "\n"


def _pct(value: Any) -> str:
    number = _to_float(value)
    return "--" if number is None else f"{number * 100:.2f}%"


def _close_on(series: list[dict[str, Any]], day: str) -> float | None:
    for row in series:
        if str(row.get("date") or "")[:10] == day:
            return _to_float(row.get("close"))
    return None


def _return_over_maxdd(total_return: float | None, maxdd: float | None) -> float | None:
    if total_return is None or maxdd is None or maxdd >= 0:
        return None
    return round(total_return / abs(maxdd), 10)


def _diff(left: Any, right: Any) -> float | None:
    lval = _to_float(left)
    rval = _to_float(right)
    return None if lval is None or rval is None else round(lval - rval, 10)


def _to_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload if isinstance(payload, dict) else {}


def main() -> None:
    args = _parse_args()
    report = build_setup_first_edge_audit(
        daily_panel_path=Path(args.daily_panel),
        membership_timeline_path=Path(args.membership_timeline),
        output_json_path=Path(args.output_json),
    )
    print(json.dumps({"audit_verdict": report["audit_verdict"], "runs": report["runs"]}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
