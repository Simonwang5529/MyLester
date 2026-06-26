#!/usr/bin/env python3
"""Grid-scan risk-off gating parameters and rank the result by return / drawdown.

The scan is intentionally simple: fixed replay setup + varying
--risk-off-downsize-multiplier, --risk-off-weak-threshold and
--risk-off-allow-weak-multiplier.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from run_production_workflow_replay import (
    ReplayPolicy,
    _agent_v1_candidate_policy,
    _risk_off_entry_gate,
    RISK_OFF,
    run_replay,
)
from run_real_alpha_test import DEFAULT_ALPHA_UNIVERSE as REAL_ALPHA_UNIVERSE


DEFAULT_WINDOWS = [
    ("1M", "2025-12-27", "2026-01-26"),
    ("3M", "2025-10-27", "2026-01-26"),
    ("6M", "2025-07-27", "2026-01-26"),
    ("9M", "2025-04-27", "2026-01-26"),
    ("12M", "2025-01-27", "2026-01-26"),
]


def _safe_num(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _risk_off_evaluation_audit(
    *,
    report: dict[str, Any],
    downsize: float,
    threshold: float,
    allow_weak_multiplier: float,
    enabled: bool,
) -> dict[str, Any]:
    snapshots = {
        snapshot.get("date"): snapshot
        for snapshot in report.get("world_snapshots", [])
        if isinstance(snapshot, dict) and snapshot.get("date")
    }
    evaluation_counts: Counter[str] = Counter()
    deployed_state_counts: Counter[str] = Counter()
    blocked_state_counts: Counter[str] = Counter()

    for row in report.get("scorecard_rows", []):
        if row.get("decision") != "buy_probe":
            continue
        snapshot = snapshots.get(row.get("date"))
        if not snapshot:
            continue
        gate = _risk_off_entry_gate(
            candidate=row,
            world_snapshot=snapshot,
            enabled=enabled,
            downsize_multiplier=downsize,
            weak_threshold=threshold,
            allow_weak_multiplier=allow_weak_multiplier,
        )
        if snapshot.get("market_regime") == RISK_OFF:
            evaluation_counts[gate["state"]] += 1

    for row in report.get("deployments", []):
        if row.get("action") != "probe":
            continue
        if row.get("risk_off_state"):
            deployed_state_counts[str(row.get("risk_off_state"))] += 1

    for row in report.get("blocked_deployments", []):
        if row.get("risk_off_state"):
            blocked_state_counts[str(row.get("risk_off_state"))] += 1

    risk_off_days = max(1, len(snapshots))
    evaluated_total = max(0.0, sum(evaluation_counts.values()))
    return {
        "risk_off_eval_candidate_count": evaluated_total,
        "risk_off_eval_count_per_day": (
            evaluated_total / risk_off_days if risk_off_days else 0.0
        ),
        "risk_off_gate_eval_counts": dict(evaluation_counts),
        "risk_off_gate_deploy_state_counts": dict(deployed_state_counts),
        "risk_off_gate_block_state_counts": dict(blocked_state_counts),
    }


def _to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _extract_window_metrics(
    *,
    report: dict[str, Any],
    downsize: float,
    threshold: float,
    allow_weak_multiplier: float,
    window_label: str,
) -> dict[str, Any]:
    layer = report.get("layer_metrics", {})
    deployment = layer.get("deployment", {})
    portfolio = layer.get("portfolio", {})
    trade_metrics = deployment.get("trade_metrics", {})
    risk_off_rows = [
        row
        for row in report.get("deployments", [])
        if row.get("action") == "probe"
    ]
    risk_off_adjustments = deployment.get("risk_off_sizing_adjustments", [])
    risk_off_eval = _risk_off_evaluation_audit(
        report=report,
        downsize=downsize,
        threshold=threshold,
        allow_weak_multiplier=allow_weak_multiplier,
        enabled=True,
    )
    return {
        "window_label": window_label,
        "risk_off_downsize_multiplier": downsize,
        "risk_off_weak_threshold": threshold,
        "risk_off_allow_weak_multiplier": allow_weak_multiplier,
        "total_return": _safe_num(portfolio.get("total_return")),
        "max_drawdown": _safe_num(portfolio.get("max_drawdown")),
        "deployments": int(deployment.get("deployment_count") or 0),
        "blocked": int(deployment.get("blocked_count") or 0),
        "trades": int(trade_metrics.get("trade_count") or 0),
        "mean_trade_alpha": _to_float(trade_metrics.get("mean_alpha")),
        "top1_20d_alpha": _to_float(
            ((layer.get("opportunity", {}).get("top1") or {}).get("20d") or {}).get(
                "mean_alpha"
            )
        ),
        "risk_off_downsize_count": sum(
            1 for row in risk_off_rows if row.get("risk_off_state") == "risk_off_entry_downsize"
        ),
        "risk_off_allow_weak_count": sum(
            1 for row in risk_off_rows if row.get("risk_off_state") == "risk_off_entry_allow_weak"
        ),
        "risk_off_adjustments": len(risk_off_adjustments),
        "risk_off_adjustment_avg_multiplier": (
            sum(_safe_num(r.get("risk_off_multiplier")) for r in risk_off_adjustments)
            / len(risk_off_adjustments)
            if risk_off_adjustments
            else None
        ),
        "risk_off_eval_candidate_count": risk_off_eval["risk_off_eval_candidate_count"],
        "risk_off_eval_count_per_day": risk_off_eval["risk_off_eval_count_per_day"],
        "risk_off_gate_eval_counts": risk_off_eval["risk_off_gate_eval_counts"],
        "risk_off_gate_deploy_state_counts": risk_off_eval[
            "risk_off_gate_deploy_state_counts"
        ],
        "risk_off_gate_block_state_counts": risk_off_eval[
            "risk_off_gate_block_state_counts"
        ],
        "risk_off_action_counts": dict(
            Counter(row.get("risk_off_action", "") for row in risk_off_rows)
        ),
        "drawdown_ok": _safe_num(portfolio.get("max_drawdown")) >= -0.03,
    }


def _parse_window(value: str) -> tuple[str, date, date]:
    parts = [part.strip() for part in value.split(":", 2)]
    if len(parts) != 3:
        raise ValueError(
            "Window must be LABEL:YYYY-MM-DD:YYYY-MM-DD, e.g. 12M:2025-01-27:2026-01-26"
        )
    return parts[0], date.fromisoformat(parts[1]), date.fromisoformat(parts[2])


def _sorted_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        rows,
        key=lambda row: (
            not bool(row.get("drawdown_ok")),
            -row.get("total_return", 0.0),
            row.get("max_drawdown", 0.0),
        ),
    )


def _build_policy(
    base: ReplayPolicy,
    downsize: float,
    threshold: float,
    allow_weak_multiplier: float,
) -> ReplayPolicy:
    return ReplayPolicy(
        enable_regime_calibration=base.enable_regime_calibration,
        enable_failure_memory=base.enable_failure_memory,
        include_ablation=base.include_ablation,
        deployment_rank_cap=base.deployment_rank_cap,
        strict_failure_memory_block=base.strict_failure_memory_block,
        exit_mode=base.exit_mode,
        catastrophic_stop_pct=base.catastrophic_stop_pct,
        risk_off_entry_filter=base.risk_off_entry_filter,
        risk_off_downsize_multiplier=max(0.0, min(2.0, downsize)),
        risk_off_weak_threshold=max(0.0, min(1.0, threshold)),
        risk_off_allow_weak_multiplier=max(0.0, min(2.0, allow_weak_multiplier)),
        hard_stop_shakeout_guard=base.hard_stop_shakeout_guard,
        use_ranking_quality_score=base.use_ranking_quality_score,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Grid scan risk-off downsize multiplier, weak threshold, and allow-weak multiplier."
    )
    parser.add_argument(
        "--window",
        action="append",
        help=(
            "Optional custom window, format label:start:end; "
            "can be repeated. Default includes 1M, 3M, 6M, 9M, 12M."
        ),
    )
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--initial-cash", type=float, default=100_000.0)
    parser.add_argument("--max-position-pct", type=float, default=0.02)
    parser.add_argument("--max-tickers", type=int, default=24)
    parser.add_argument("--min-dollar-volume", type=float, default=5_000_000.0)
    parser.add_argument("--rebalance-days", type=int, default=1)
    parser.add_argument("--news-window-days", type=int, default=3)
    parser.add_argument("--no-news-fetch", action="store_true")
    parser.add_argument(
        "--risk-off-downsize-multipliers",
        nargs="+",
        type=float,
        default=[0.35, 0.45, 0.55, 0.65],
    )
    parser.add_argument(
        "--risk-off-weak-thresholds",
        nargs="+",
        type=float,
        default=[0.30, 0.45, 0.60, 0.75],
    )
    parser.add_argument(
        "--risk-off-allow-weak-multipliers",
        nargs="+",
        type=float,
        default=[0.15, 0.25, 0.35, 0.45, 0.55],
    )
    parser.add_argument(
        "--universe",
        default=",".join(REAL_ALPHA_UNIVERSE),
        help="Comma-separated ticker universe. Defaults to repo alpha universe.",
    )
    parser.add_argument("--json-out", default="")
    parser.add_argument("--csv-out", default="")
    args = parser.parse_args()

    windows = (
        [
            _parse_window(value)
            for value in args.window
        ] if args.window else [
            (label, date.fromisoformat(start), date.fromisoformat(end))
            for label, start, end in DEFAULT_WINDOWS
        ]
    )
    universe = tuple(
        dict.fromkeys(
            ticker.strip().upper()
            for ticker in args.universe.split(",")
            if ticker.strip()
        )
    )[: args.max_tickers]
    base = _agent_v1_candidate_policy()
    rows: list[dict[str, Any]] = []

    for window_label, start_date, end_date in windows:
        for downsize in args.risk_off_downsize_multipliers:
            for threshold in args.risk_off_weak_thresholds:
                for allow_weak_multiplier in args.risk_off_allow_weak_multipliers:
                    policy = _build_policy(
                        base=base,
                        downsize=downsize,
                        threshold=threshold,
                        allow_weak_multiplier=allow_weak_multiplier,
                    )
                    report = run_replay(
                        start_date=start_date,
                        end_date=end_date,
                        universe=universe,
                        benchmark=args.benchmark,
                        rebalance_days=args.rebalance_days,
                        initial_cash=args.initial_cash,
                        max_position_pct=args.max_position_pct,
                        news_window_days=args.news_window_days,
                        min_dollar_volume=args.min_dollar_volume,
                        fetch_news=not args.no_news_fetch,
                        policy=policy,
                    )
                    row = _extract_window_metrics(
                        report=report,
                        downsize=downsize,
                        threshold=threshold,
                        allow_weak_multiplier=allow_weak_multiplier,
                        window_label=window_label,
                    )
                    row["start_date"] = start_date.isoformat()
                    row["end_date"] = end_date.isoformat()
                    rows.append(row)

    ranking = _sorted_rows(rows)
    best = ranking[0] if ranking else {}
    print(f"\nTotal grid points: {len(rows)}")
    print(
        "Best candidate: "
        f"{best.get('window_label')} d={best.get('risk_off_downsize_multiplier')} "
        f"w={best.get('risk_off_weak_threshold')} "
        f"a={best.get('risk_off_allow_weak_multiplier')} "
        f"return={best.get('total_return'):.4f} "
        f"maxdd={best.get('max_drawdown'):.4f} "
        f"trades={best.get('trades')}"
    )
    print("\nTop by return with drawdown <= -3% pass filter first:")
    for row in ranking[:12]:
        print(
            f"{row['window_label']:>4} "
            f"d={row['risk_off_downsize_multiplier']:.2f} "
            f"w={row['risk_off_weak_threshold']:.2f} "
            f"a={row['risk_off_allow_weak_multiplier']:.2f} "
            f"ret={row['total_return']:.4%} "
            f"dd={row['max_drawdown']:.2%} "
            f"eval={row['risk_off_eval_candidate_count']:.0f} "
            f"deploy={row['deployments']:>3} "
            f"blocked={row['blocked']:>3} "
            f"trades={row['trades']:>2}"
        )

    if args.csv_out:
        out = Path(args.csv_out).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=[
                    "window_label",
                    "start_date",
                    "end_date",
                    "risk_off_downsize_multiplier",
                    "risk_off_weak_threshold",
                    "risk_off_allow_weak_multiplier",
                    "total_return",
                    "max_drawdown",
                    "deployments",
                    "blocked",
                    "trades",
                    "mean_trade_alpha",
                    "top1_20d_alpha",
                    "risk_off_downsize_count",
                    "risk_off_allow_weak_count",
                    "risk_off_adjustments",
                    "risk_off_adjustment_avg_multiplier",
                    "risk_off_eval_candidate_count",
                    "risk_off_eval_count_per_day",
                    "risk_off_gate_eval_counts",
                    "risk_off_gate_deploy_state_counts",
                    "risk_off_gate_block_state_counts",
                    "drawdown_ok",
                    "risk_off_action_counts",
                ],
            )
            writer.writeheader()
            for row in ranking:
                writer.writerow(row)
        print(f"\nGrid CSV written: {out}")

    if args.json_out:
        out = Path(args.json_out).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(
                {
                    "windows": windows,
                "policy_base": {
                    "regime_calibration": base.enable_regime_calibration,
                    "failure_memory": base.enable_failure_memory,
                    "deployment_rank_cap": base.deployment_rank_cap,
                    "risk_off_entry_filter": base.risk_off_entry_filter,
                    "risk_off_allow_weak_multiplier": base.risk_off_allow_weak_multiplier,
                    "hard_stop_shakeout_guard": base.hard_stop_shakeout_guard,
                },
                    "results": ranking,
                    "best": best,
                },
                indent=2,
                default=str,
            ),
            encoding="utf-8",
        )
        print(f"\nGrid JSON written: {out}")


if __name__ == "__main__":
    main()
