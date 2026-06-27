"""Price-only pullback consistency check across QQQ regimes.

This is not a forward-return test and not full Lester replay. It recomputes
structural stage and setup maturity as of each historical date, then asks whether
the pullback path is populated across price-derived regimes.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from typing import Any

from mypeice.agents.investment.setup_maturity_score import compute_setup_maturity
from mypeice.agents.investment.structural_stage_monitor import compute_structural_stage

PULLBACK_LABELS = {"EARLY", "SETUP_READY"}


class PanelPriceProvider:
    def __init__(self, panel: dict[str, list[dict[str, Any]]]) -> None:
        self.panel = {
            str(ticker).upper(): sorted(rows, key=lambda row: str(row.get("date") or ""))
            for ticker, rows in panel.items()
        }

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        symbol = str(ticker).upper()
        return [
            dict(row)
            for row in self.panel.get(symbol, [])
            if start_date <= str(row.get("date") or "")[:10] <= end_date
        ]


def build_historical_setup_snapshots(
    *,
    panel: dict[str, list[dict[str, Any]]],
    tickers: list[str],
    benchmark_rows: list[dict[str, Any]],
    as_of_dates: list[str],
    lookback_days: int = 420,
    benchmark: str = "QQQ",
) -> list[dict[str, Any]]:
    provider = PanelPriceProvider(panel)
    benchmark_rows = sorted(benchmark_rows, key=lambda row: str(row.get("date") or ""))
    snapshots: list[dict[str, Any]] = []
    for as_of in sorted(as_of_dates):
        start = (date.fromisoformat(as_of) - timedelta(days=lookback_days)).isoformat()
        benchmark_slice = [
            row for row in benchmark_rows if start <= str(row.get("date") or "")[:10] <= as_of
        ]
        setups: list[dict[str, Any]] = []
        for ticker in tickers:
            rows = provider.get_price_range(ticker, start, as_of)
            try:
                stage = compute_structural_stage(
                    ticker,
                    rows,
                    benchmark_slice,
                    benchmark=benchmark,
                )
                setup = compute_setup_maturity(
                    ticker,
                    str(stage.get("stage") or "UNKNOWN"),
                    rows,
                    benchmark_slice,
                    structure=stage.get("structure"),
                )
            except Exception as exc:  # noqa: BLE001 - fail-open observation lane
                setup = {
                    "ticker": str(ticker).upper(),
                    "stage": "ERROR",
                    "setup_label": "NOT_SCORED",
                    "reasons": [type(exc).__name__],
                    "observation_only": True,
                    "selector_gate_enabled": False,
                }
            setups.append(setup)
        snapshots.append({"as_of": as_of, "setups": setups})
    return snapshots


def build_pullback_regime_report(
    *,
    setup_snapshots: list[dict[str, Any]],
    regime: list[dict[str, Any]],
    setup_source: str,
    regime_source: str,
) -> dict[str, Any]:
    regime_by_date = {
        str(row.get("date") or "")[:10]: str(row.get("signal_state") or "unknown")
        for row in regime
        if row.get("date")
    }
    daily_counts: list[dict[str, Any]] = []
    for snapshot in sorted(setup_snapshots, key=lambda row: str(row.get("as_of") or "")):
        as_of = str(snapshot.get("as_of") or "")[:10]
        setups = [row for row in snapshot.get("setups") or [] if isinstance(row, dict)]
        pullbacks = [row for row in setups if _is_pullback_candidate(row)]
        label_counts = Counter(str(row.get("setup_label") or "UNKNOWN") for row in setups)
        stage_counts = Counter(str(row.get("stage") or "UNKNOWN") for row in setups)
        daily_counts.append({
            "as_of": as_of,
            "regime": regime_by_date.get(as_of, "unknown"),
            "ticker_count": len(setups),
            "pullback_candidate_count": len(pullbacks),
            "setup_label_counts": dict(sorted(label_counts.items())),
            "stage_counts": dict(sorted(stage_counts.items())),
        })

    regimes = sorted({row["regime"] for row in daily_counts})
    regime_summary = {
        name: _summarize_regime([row for row in daily_counts if row["regime"] == name])
        for name in regimes
    }
    verdict = _coherence_verdict(regime_summary)
    dates = [row["as_of"] for row in daily_counts if row.get("as_of")]
    return {
        "source_contract": "price_only_pullback_regime_check_v0",
        "success_guardrail": "pullback_regime_check_is_consistency_not_forward_edge",
        "decision_support_guardrail": "risk_off_pullbacks_are_structural_watch_not_buyable_dips",
        "claim_scope": "price_only_setup_maturity_regime_consistency_not_full_lester_replay",
        "verdict": verdict,
        "sources": {
            "setup_maturity": setup_source,
            "regime": regime_source,
        },
        "window": {
            "start_date": min(dates) if dates else None,
            "end_date": max(dates) if dates else None,
        },
        "coverage": {
            "day_count": len(daily_counts),
            "ticker_observation_count": sum(int(row["ticker_count"]) for row in daily_counts),
            "warmup_or_unscored_observation_count": sum(
                int(row["setup_label_counts"].get("NOT_SCORED", 0)) for row in daily_counts
            ),
        },
        "regime_summary": regime_summary,
        "daily_counts": daily_counts,
    }


def render_pullback_regime_markdown(report: dict[str, Any]) -> str:
    window = report.get("window") or {}
    coverage = report.get("coverage") or {}
    lines = [
        "# Price-Only Pullback Regime Check v0",
        "",
        f"- source_contract: `{report.get('source_contract')}`",
        f"- success_guardrail: `{report.get('success_guardrail')}`",
        f"- decision_support_guardrail: `{report.get('decision_support_guardrail')}`",
        f"- claim_scope: `{report.get('claim_scope')}`",
        f"- status: `{(report.get('verdict') or {}).get('status')}`",
        f"- flags: `{(report.get('verdict') or {}).get('flags') or []}`",
        f"- window: `{window.get('start_date')}` -> `{window.get('end_date')}`",
        f"- day_count: `{coverage.get('day_count')}`",
        f"- ticker_observation_count: `{coverage.get('ticker_observation_count')}`",
        f"- warmup_or_unscored_observation_count: `{coverage.get('warmup_or_unscored_observation_count')}`",
        "",
        "## Regime Summary",
        "",
        "| regime | days | pullback_candidates | avg_pullback_per_day | pct_days_with_pullback |",
        "|---|---:|---:|---:|---:|",
    ]
    for regime, row in sorted((report.get("regime_summary") or {}).items()):
        lines.append(
            f"| {regime} | {row.get('day_count')} | {row.get('pullback_candidate_count')} | "
            f"{row.get('avg_pullback_per_day')} | {row.get('pct_days_with_pullback')} |"
        )
    lines.extend([
        "",
        "## Daily Counts",
        "",
        "| as_of | regime | ticker_count | pullback_candidate_count |",
        "|---|---|---:|---:|",
    ])
    for row in report.get("daily_counts") or []:
        lines.append(
            f"| {row.get('as_of')} | {row.get('regime')} | "
            f"{row.get('ticker_count')} | {row.get('pullback_candidate_count')} |"
        )
    return "\n".join(lines) + "\n"


def _is_pullback_candidate(row: dict[str, Any]) -> bool:
    return (
        str(row.get("stage") or "").upper() == "STAGE_2_ADVANCE"
        and str(row.get("setup_label") or "").upper() in PULLBACK_LABELS
    )


def _summarize_regime(rows: list[dict[str, Any]]) -> dict[str, Any]:
    day_count = len(rows)
    pullback_count = sum(int(row["pullback_candidate_count"]) for row in rows)
    return {
        "day_count": day_count,
        "ticker_observation_count": sum(int(row["ticker_count"]) for row in rows),
        "pullback_candidate_count": pullback_count,
        "avg_pullback_per_day": round(pullback_count / day_count, 6) if day_count else 0.0,
        "pct_days_with_pullback": round(
            sum(1 for row in rows if int(row["pullback_candidate_count"]) > 0) / day_count,
            6,
        ) if day_count else 0.0,
    }


def _coherence_verdict(regime_summary: dict[str, dict[str, Any]]) -> dict[str, Any]:
    flags: list[str] = []
    risk_on = regime_summary.get("risk_on") or {}
    risk_off = regime_summary.get("risk_off") or {}
    risk_on_avg = _float(risk_on.get("avg_pullback_per_day"))
    risk_off_avg = _float(risk_off.get("avg_pullback_per_day"))
    if risk_on_avg <= 0.0:
        flags.append("risk_on_pullback_path_empty")
    if risk_off_avg <= 0.0:
        flags.append("risk_off_pullback_path_empty")
    if risk_on_avg <= risk_off_avg:
        flags.append("risk_on_pullback_density_not_above_risk_off")
    status = (
        "PULLBACK_COHERENCE_SANITY_PASS"
        if not flags
        else "PULLBACK_COHERENCE_SANITY_REVIEW"
    )
    return {
        "status": status,
        "flags": flags,
        "interpretation": "structural_pullback_watch_density_should_be_higher_in_risk_on_than_risk_off",
    }


def _float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0
