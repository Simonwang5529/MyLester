#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scripts.run_phase13_artifact_shadow_replay import (
    _fetch_30m_history,
    _history_window,
    _load_selector_snapshots,
    run_artifact_shadow_replay,
)
from mypeice.agents.investment.shadow_live.lester_engine_profile import (
    lester_execution_gate,
    lester_shadow_live_config,
)


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_ROOT = ROOT / "runtime" / "lester_engine_backtests" / "buyday_entry_relaxation_v0"
DEFAULT_RUNTIME_DIR = ROOT / "archive" / "runtime" / "20260505_around10_to_20260616_30m_vwap_only_richinputs"
REPORT = "phase13_artifact_shadow_replay_report.json"


@dataclass(frozen=True)
class SweepPolicy:
    name: str
    engine: str
    rank_limit: int | None = None
    min_score: float | None = None
    reject_chasing: bool = False
    open_price_filter: str = "off"


POLICIES = [
    SweepPolicy("vwap_only", "vwap_only"),
    SweepPolicy("green_rank1", "vwap_or_green_reclaim", rank_limit=1),
    SweepPolicy("green_rank1_no_chase", "vwap_or_green_reclaim", rank_limit=1, reject_chasing=True),
    SweepPolicy("green_rank2", "vwap_or_green_reclaim", rank_limit=2),
    SweepPolicy("green_rank2_no_chase", "vwap_or_green_reclaim", rank_limit=2, reject_chasing=True),
    SweepPolicy("green_rank3", "vwap_or_green_reclaim", rank_limit=3),
    SweepPolicy("green_rank3_no_chase", "vwap_or_green_reclaim", rank_limit=3, reject_chasing=True),
    SweepPolicy("green_rank5", "vwap_or_green_reclaim", rank_limit=5),
    SweepPolicy("green_score70", "vwap_or_green_reclaim", min_score=70.0),
    SweepPolicy("green_score80", "vwap_or_green_reclaim", min_score=80.0),
    SweepPolicy("green_broad", "vwap_or_green_reclaim"),
    SweepPolicy("open_price_gate_vwap_only", "vwap_only", open_price_filter="gate"),
    SweepPolicy(
        "open_price_green_bar_rank2_no_chase",
        "vwap_only",
        open_price_filter="green_bar_rank2_no_chase_bypass",
    ),
    SweepPolicy(
        "open_price_green_bar_rank2_no_chase_plus_buyday",
        "vwap_or_green_reclaim",
        rank_limit=2,
        reject_chasing=True,
        open_price_filter="green_bar_rank2_no_chase_bypass",
    ),
]


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a parameter sweep for replay-only buyday entry relaxation.")
    parser.add_argument("--runtime-dir", default=str(DEFAULT_RUNTIME_DIR))
    parser.add_argument("--output-root", default=str(DEFAULT_OUTPUT_ROOT))
    parser.add_argument(
        "--trade-start",
        action="append",
        default=[],
        help="YYYY-MM-DD trade-start to include. Repeatable. Defaults to full window, 2026-05-15, 2026-06-01.",
    )
    parser.add_argument("--force", action="store_true", help="Rerun lanes even when the report already exists.")
    args = parser.parse_args()

    output_root = Path(args.output_root).expanduser().resolve()
    runtime_dir = Path(args.runtime_dir).expanduser().resolve()
    trade_starts = args.trade_start or ["full", "2026-05-15", "2026-06-01"]
    rows: list[dict[str, Any]] = []
    planned = [
        (trade_start, policy, output_root / _lane_name(trade_start, policy))
        for trade_start in trade_starts
        for policy in POLICIES
    ]
    missing_reports = [
        report_dir / REPORT
        for _, _, report_dir in planned
        if args.force or not (report_dir / REPORT).exists()
    ]
    histories = None
    if missing_reports:
        snapshots = _load_selector_snapshots(runtime_dir)
        tickers = sorted({row["ticker"] for snapshot in snapshots for row in snapshot["rows"] if row.get("ticker")})
        start, end = _history_window(snapshots)
        histories = _fetch_30m_history(tickers, start, end) if tickers and start and end else {}

    for trade_start, policy, report_dir in planned:
        report_path = report_dir / REPORT
        if args.force or not report_path.exists():
            _run_lane(runtime_dir, report_dir, trade_start, policy, histories=histories)
        rows.append(_summarize_report(report_path, trade_start, policy))

    summary = _build_summary(rows, runtime_dir)
    output_root.mkdir(parents=True, exist_ok=True)
    (output_root / "buyday_entry_live_profile_parameter_sweep.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_root / "buyday_entry_live_profile_parameter_sweep.md").write_text(_markdown(summary), encoding="utf-8")
    print(json.dumps(summary["verdict"], indent=2, sort_keys=True))


def _lane_name(trade_start: str, policy: SweepPolicy) -> str:
    start = "full" if trade_start in {"", "full", "none", "None"} else trade_start.replace("-", "")
    return f"sweep_live_main_{start}_{policy.name}"


def _run_lane(
    runtime_dir: Path,
    report_dir: Path,
    trade_start: str,
    policy: SweepPolicy,
    *,
    histories: dict[str, Any] | None,
) -> None:
    report_dir.mkdir(parents=True, exist_ok=True)
    run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=report_dir,
        histories=histories,
        config=lester_shadow_live_config(),
        execution_gate=lester_execution_gate(),
        trade_start=None if trade_start in {"", "full", "none", "None"} else trade_start,
        buyday_entry_engine=policy.engine,
        green_reclaim_rank_limit=policy.rank_limit,
        green_reclaim_min_score=policy.min_score,
        green_reclaim_reject_chasing=policy.reject_chasing,
        open_price_entry_filter=policy.open_price_filter,
        time_stop_days=21,
    )


def _summarize_report(report_path: Path, trade_start: str, policy: SweepPolicy) -> dict[str, Any]:
    report = json.loads(report_path.read_text(encoding="utf-8"))
    metrics = report.get("metrics") or {}
    buys = [trade for trade in report.get("trades", []) if trade.get("side") == "BUY"]
    entry_outcomes = _entry_outcomes(report)
    return {
        "lane": report_path.parent.name,
        "trade_start": None if trade_start in {"", "full", "none", "None"} else trade_start,
        "policy": policy.name,
        "engine": report.get("buyday_entry_engine"),
        "rank_limit": report.get("green_reclaim_rank_limit"),
        "min_score": report.get("green_reclaim_min_score"),
        "reject_chasing": report.get("green_reclaim_reject_chasing"),
        "open_price_filter": report.get("open_price_entry_filter"),
        "open_price_blocked": report.get("open_price_entry_filter_blocked"),
        "open_price_bypassed": report.get("open_price_entry_filter_bypassed"),
        "confirmed": report.get("buyday_entry_engine_confirmed"),
        "blocked": report.get("buyday_entry_engine_blocked"),
        "opened": metrics.get("paper_trades_opened"),
        "closed": metrics.get("paper_trades_closed"),
        "total_return": _round(metrics.get("portfolio_total_return"), 6),
        "max_drawdown": _round(metrics.get("portfolio_max_drawdown"), 6),
        "profit_factor": _round(metrics.get("dollar_profit_factor"), 4),
        "win_rate": _round(metrics.get("win_rate"), 4),
        "buy_sequence": [
            {
                "ticker": trade.get("ticker"),
                "timestamp": trade.get("timestamp"),
                "rank": trade.get("rank"),
                "score": trade.get("score"),
                "entry_state": trade.get("entry_state"),
                "deployment_class": trade.get("deployment_class"),
                **entry_outcomes.get(_entry_id(trade), {}),
            }
            for trade in buys
        ],
        "source_report": str(report_path.relative_to(ROOT)),
    }


def _build_summary(rows: list[dict[str, Any]], runtime_dir: Path) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        key = row.get("trade_start") or "full"
        groups.setdefault(str(key), []).append(row)

    comparisons: list[dict[str, Any]] = []
    winners: list[dict[str, Any]] = []
    for start, group in sorted(groups.items()):
        current = next(row for row in group if row["policy"] == "vwap_only")
        best = max(group, key=lambda row: (row["total_return"] if row["total_return"] is not None else -999.0))
        efficient = _efficient_policy_for_group(group, current)
        winners.append(
            {
                "trade_start": None if start == "full" else start,
                "best_policy": best["policy"],
                "best_return": best["total_return"],
                "current_return": current["total_return"],
                "best_vs_current_return_pp": _round((best["total_return"] - current["total_return"]) * 100.0, 2),
                "best_trade_delta": _trade_delta(current, best),
                "efficient_policy": efficient.get("policy"),
                "efficient_return": efficient.get("total_return"),
                "efficient_vs_current_return_pp": efficient.get("return_pp_vs_current"),
                "efficient_confirmed_delta_vs_current": efficient.get("confirmed_delta_vs_current"),
                "efficient_trade_delta": efficient.get("trade_delta"),
            }
        )
        for row in group:
            if row["policy"] == "vwap_only":
                continue
            comparisons.append(
                {
                    "trade_start": None if start == "full" else start,
                    "policy": row["policy"],
                    "return_pp_vs_current": _round((row["total_return"] - current["total_return"]) * 100.0, 2),
                    "confirmed_delta_vs_current": int(row["confirmed"] or 0) - int(current["confirmed"] or 0),
                    "opened_delta_vs_current": int(row["opened"] or 0) - int(current["opened"] or 0),
                    "trade_delta": _trade_delta(current, row),
                }
            )

    stable = _stable_policy(comparisons)
    return {
        "contract": "buyday_entry_parameter_sweep_v0",
        "status": "replay_only_not_live_execution",
        "profile": "lester_live_profile",
        "runtime_dir": str(runtime_dir.relative_to(ROOT)) if runtime_dir.is_relative_to(ROOT) else str(runtime_dir),
        "rows": rows,
        "comparisons": comparisons,
        "winners": winners,
        "verdict": {
            "best_stable_policy": stable.get("policy"),
            "positive_windows": stable.get("positive_windows"),
            "negative_windows": stable.get("negative_windows"),
            "tested_windows": stable.get("tested_windows"),
            "min_return_pp_vs_current": stable.get("min_return_pp_vs_current"),
            "max_return_pp_vs_current": stable.get("max_return_pp_vs_current"),
            "avg_return_pp_vs_current": stable.get("avg_return_pp_vs_current"),
            "avg_confirmed_delta_vs_current": stable.get("avg_confirmed_delta_vs_current"),
            "avg_opened_delta_vs_current": stable.get("avg_opened_delta_vs_current"),
            "avg_challenger_only_trade_count": stable.get("avg_challenger_only_trade_count"),
            "avg_current_only_trade_count": stable.get("avg_current_only_trade_count"),
            "avg_challenger_only_loss_count": stable.get("avg_challenger_only_loss_count"),
            "avg_challenger_only_episode_pnl": stable.get("avg_challenger_only_episode_pnl"),
            "worst_challenger_only_episode_pnl": stable.get("worst_challenger_only_episode_pnl"),
            "efficiency_note": stable.get("efficiency_note"),
            "note": (
                "A candidate is only promotion-worthy if it improves trade-level results across starts, "
                "not merely confirmation counts. Ranking prefers all-positive windows and stronger worst-window "
                "return before average return. Ties prefer fewer added losing episodes, fewer trade substitutions, "
                "fewer extra confirmations, and no-chase variants. "
                "This sweep is replay-only and should feed paper observation first."
            ),
        },
    }


def _stable_policy(comparisons: list[dict[str, Any]]) -> dict[str, Any]:
    by_policy: dict[str, list[dict[str, Any]]] = {}
    for row in comparisons:
        by_policy.setdefault(str(row["policy"]), []).append(row)
    if not by_policy:
        return {}
    scored = []
    for policy, rows in by_policy.items():
        values = [float(row["return_pp_vs_current"] or 0.0) for row in rows]
        confirmed_deltas = [float(row.get("confirmed_delta_vs_current") or 0.0) for row in rows]
        opened_deltas = [float(row.get("opened_delta_vs_current") or 0.0) for row in rows]
        challenger_only_counts = [
            float(len((row.get("trade_delta") or {}).get("challenger_only") or []))
            for row in rows
        ]
        current_only_counts = [
            float(len((row.get("trade_delta") or {}).get("current_only") or []))
            for row in rows
        ]
        challenger_only_loss_counts = [
            float((row.get("trade_delta") or {}).get("challenger_only_loss_count") or 0.0)
            for row in rows
        ]
        challenger_only_episode_pnls = [
            float((row.get("trade_delta") or {}).get("challenger_only_episode_pnl") or 0.0)
            for row in rows
        ]
        worst_challenger_only_episode_pnls = [
            float((row.get("trade_delta") or {}).get("worst_challenger_only_episode_pnl") or 0.0)
            for row in rows
        ]
        scored.append(
            {
                "policy": policy,
                "positive_windows": sum(1 for value in values if value > 0),
                "negative_windows": sum(1 for value in values if value < 0),
                "tested_windows": len(values),
                "min_return_pp_vs_current": _round(min(values), 2) if values else None,
                "max_return_pp_vs_current": _round(max(values), 2) if values else None,
                "avg_return_pp_vs_current": _round(sum(values) / len(values), 2) if values else None,
                "avg_confirmed_delta_vs_current": _round(sum(confirmed_deltas) / len(confirmed_deltas), 2)
                if confirmed_deltas
                else None,
                "avg_opened_delta_vs_current": _round(sum(opened_deltas) / len(opened_deltas), 2)
                if opened_deltas
                else None,
                "avg_challenger_only_trade_count": _round(sum(challenger_only_counts) / len(challenger_only_counts), 2)
                if challenger_only_counts
                else None,
                "avg_current_only_trade_count": _round(sum(current_only_counts) / len(current_only_counts), 2)
                if current_only_counts
                else None,
                "avg_challenger_only_loss_count": _round(
                    sum(challenger_only_loss_counts) / len(challenger_only_loss_counts),
                    2,
                )
                if challenger_only_loss_counts
                else None,
                "avg_challenger_only_episode_pnl": _round(
                    sum(challenger_only_episode_pnls) / len(challenger_only_episode_pnls),
                    2,
                )
                if challenger_only_episode_pnls
                else None,
                "worst_challenger_only_episode_pnl": _round(
                    min(worst_challenger_only_episode_pnls),
                    2,
                )
                if worst_challenger_only_episode_pnls
                else None,
            }
        )
    winner = max(
        scored,
        key=lambda row: (
            row["positive_windows"],
            row["min_return_pp_vs_current"] if row["min_return_pp_vs_current"] is not None else -999.0,
            row["avg_return_pp_vs_current"] if row["avg_return_pp_vs_current"] is not None else -999.0,
            -(row["avg_challenger_only_loss_count"] if row["avg_challenger_only_loss_count"] is not None else 999.0),
            row["worst_challenger_only_episode_pnl"] if row["worst_challenger_only_episode_pnl"] is not None else -999999.0,
            -(row["avg_challenger_only_trade_count"] if row["avg_challenger_only_trade_count"] is not None else 999.0),
            -(row["avg_confirmed_delta_vs_current"] if row["avg_confirmed_delta_vs_current"] is not None else 999.0),
            1 if str(row["policy"]).endswith("_no_chase") else 0,
        ),
    )
    winner["efficiency_note"] = (
        "Stable policy ranking maximizes repeatable positive windows, then worst-window return lift, "
        "then average return lift. It next prefers fewer added losing episodes, less severe challenger-only "
        "losses, fewer trade substitutions, fewer extra confirmations, and no-chase variants when tied."
    )
    winner["policy_rankings"] = sorted(
        scored,
        key=lambda row: (
            -row["positive_windows"],
            -(row["min_return_pp_vs_current"] if row["min_return_pp_vs_current"] is not None else -999.0),
            -(row["avg_return_pp_vs_current"] if row["avg_return_pp_vs_current"] is not None else -999.0),
            row["avg_challenger_only_loss_count"] if row["avg_challenger_only_loss_count"] is not None else 999.0,
            -(row["worst_challenger_only_episode_pnl"] if row["worst_challenger_only_episode_pnl"] is not None else -999999.0),
            row["avg_challenger_only_trade_count"] if row["avg_challenger_only_trade_count"] is not None else 999.0,
            row["avg_confirmed_delta_vs_current"] if row["avg_confirmed_delta_vs_current"] is not None else 999.0,
            -1 if str(row["policy"]).endswith("_no_chase") else 0,
        ),
    )
    return winner


def _efficient_policy_for_group(group: list[dict[str, Any]], current: dict[str, Any]) -> dict[str, Any]:
    candidates = []
    for row in group:
        if row["policy"] == "vwap_only":
            continue
        delta = _trade_delta(current, row)
        candidates.append(
            {
                **row,
                "return_pp_vs_current": _round((row["total_return"] - current["total_return"]) * 100.0, 2),
                "confirmed_delta_vs_current": int(row["confirmed"] or 0) - int(current["confirmed"] or 0),
                "trade_delta": delta,
            }
        )
    if not candidates:
        return {}
    return max(
        candidates,
        key=lambda row: (
            row["return_pp_vs_current"] if row["return_pp_vs_current"] is not None else -999.0,
            -len((row["trade_delta"] or {}).get("challenger_only") or []),
            -int(row.get("confirmed_delta_vs_current") or 0),
            1 if str(row["policy"]).endswith("_no_chase") else 0,
        ),
    )


def _trade_delta(current: dict[str, Any], challenger: dict[str, Any]) -> dict[str, Any]:
    current_keys = {_trade_key(row) for row in current.get("buy_sequence") or []}
    challenger_keys = {_trade_key(row) for row in challenger.get("buy_sequence") or []}
    current_only = [row for row in current.get("buy_sequence") or [] if _trade_key(row) not in challenger_keys]
    challenger_only = [row for row in challenger.get("buy_sequence") or [] if _trade_key(row) not in current_keys]
    challenger_only_pnls = [
        _float(row.get("episode_total_pnl"))
        for row in challenger_only
        if _float(row.get("episode_total_pnl")) is not None
    ]
    return {
        "unchanged_count": len(current_keys & challenger_keys),
        "current_only_episode_pnl": _sum_episode_pnl(current_only),
        "challenger_only_episode_pnl": _sum_episode_pnl(challenger_only),
        "challenger_only_loss_count": sum(1 for pnl in challenger_only_pnls if pnl < 0),
        "worst_challenger_only_episode_pnl": _round(min(challenger_only_pnls), 2) if challenger_only_pnls else 0.0,
        "current_only": current_only,
        "challenger_only": challenger_only,
    }


def _trade_key(row: dict[str, Any]) -> tuple[Any, ...]:
    return row.get("ticker"), row.get("timestamp"), row.get("rank"), row.get("score")


def _entry_id(row: dict[str, Any]) -> tuple[Any, Any]:
    return row.get("ticker"), row.get("timestamp")


def _entry_outcomes(report: dict[str, Any]) -> dict[tuple[Any, Any], dict[str, Any]]:
    trades = report.get("trades") or []
    buys = [trade for trade in trades if trade.get("side") == "BUY"]
    sells = [trade for trade in trades if trade.get("side") == "SELL"]
    open_positions = report.get("open_positions") or {}
    outcomes: dict[tuple[Any, Any], dict[str, Any]] = {}
    for buy in buys:
        ticker = buy.get("ticker")
        timestamp = buy.get("timestamp")
        paper_trade_id = buy.get("paper_trade_id")
        next_buy_timestamp = min(
            (
                other.get("timestamp")
                for other in buys
                if other.get("ticker") == ticker
                and other.get("timestamp")
                and timestamp
                and other.get("timestamp") > timestamp
            ),
            default=None,
        )
        matched_sells = [
            sell
            for sell in sells
            if paper_trade_id and sell.get("matched_entry_trade_id") == paper_trade_id
        ]
        window_sells = [
            sell
            for sell in sells
            if sell.get("ticker") == ticker
            and sell.get("timestamp")
            and timestamp
            and sell.get("timestamp") > timestamp
            and (next_buy_timestamp is None or sell.get("timestamp") < next_buy_timestamp)
        ]
        episode_sells = matched_sells or window_sells
        realized_pnl = sum(_float(sell.get("realized_pnl")) or 0.0 for sell in episode_sells)
        buy_quantity = _float(buy.get("quantity")) or 0.0
        sold_quantity = sum(_float(sell.get("quantity")) or 0.0 for sell in episode_sells)
        open_position = open_positions.get(ticker) if isinstance(open_positions, dict) else None
        open_quantity = 0.0
        open_unrealized_pnl = 0.0
        mark = None
        mark_timestamp = None
        if isinstance(open_position, dict) and open_position.get("entry_timestamp") == timestamp:
            open_quantity = _float(open_position.get("quantity")) or 0.0
            entry_price = _float(open_position.get("entry_price")) or _float(buy.get("simulated_fill_price")) or 0.0
            mark = _float(open_position.get("current_mark"))
            mark_timestamp = open_position.get("current_mark_timestamp")
            if mark is not None:
                open_unrealized_pnl = (mark - entry_price) * open_quantity
        if open_quantity:
            status = "open" if not sold_quantity else "partial_open"
        elif sold_quantity >= buy_quantity and buy_quantity:
            status = "closed"
        elif episode_sells:
            status = "partial_or_unknown"
        else:
            status = "unknown"
        outcomes[(ticker, timestamp)] = {
            "episode_status": status,
            "sell_count": len(episode_sells),
            "realized_pnl": _round(realized_pnl, 2),
            "open_unrealized_pnl": _round(open_unrealized_pnl, 2),
            "episode_total_pnl": _round(realized_pnl + open_unrealized_pnl, 2),
            "first_exit_trigger": (episode_sells[0].get("exit_trigger") if episode_sells else None),
            "last_exit_trigger": (episode_sells[-1].get("exit_trigger") if episode_sells else None),
            "open_mark": _round(mark, 4),
            "open_mark_timestamp": mark_timestamp,
        }
    return outcomes


def _markdown(summary: dict[str, Any]) -> str:
    lines = [
        "# Buyday Entry Parameter Sweep",
        "",
        f"- contract: `{summary['contract']}`",
        f"- status: `{summary['status']}`",
        f"- profile: `{summary.get('profile')}`",
        f"- runtime_dir: `{summary['runtime_dir']}`",
        "",
        "## Rows",
        "",
        "| trade_start | policy | reject_chasing | confirmed | blocked | opened | return | max DD | PF | win |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in summary["rows"]:
        lines.append(
            "| {start} | `{policy}` | {reject_chasing} | {confirmed} | {blocked} | {opened} | {ret} | {dd} | {pf} | {win} |".format(
                start=row.get("trade_start") or "full",
                policy=row["policy"],
                reject_chasing=row.get("reject_chasing"),
                confirmed=row["confirmed"],
                blocked=row["blocked"],
                opened=row["opened"],
                ret=_pct(row["total_return"]),
                dd=_pct(row["max_drawdown"]),
                pf=row["profit_factor"],
                win=_pct(row["win_rate"]),
            )
        )
    lines.extend(["", "## Winners", ""])
    for row in summary["winners"]:
        lines.append(
            "- {start}: best `{policy}` vs current {delta} pp; efficient `{efficient}` vs current {efficient_delta} pp; trade delta {cur_only} current-only / {chal_only} challenger-only".format(
                start=row.get("trade_start") or "full",
                policy=row["best_policy"],
                delta=row["best_vs_current_return_pp"],
                efficient=row.get("efficient_policy"),
                efficient_delta=row.get("efficient_vs_current_return_pp"),
                cur_only=len(row["best_trade_delta"]["current_only"]),
                chal_only=len(row["best_trade_delta"]["challenger_only"]),
            )
        )
    lines.extend(
        [
            "",
            "## Verdict",
            "",
            f"- best_stable_policy: `{summary['verdict'].get('best_stable_policy')}`",
            f"- positive_windows: `{summary['verdict'].get('positive_windows')}` / `{summary['verdict'].get('tested_windows')}`",
            f"- negative_windows: `{summary['verdict'].get('negative_windows')}`",
            f"- min_return_pp_vs_current: `{summary['verdict'].get('min_return_pp_vs_current')}`",
            f"- max_return_pp_vs_current: `{summary['verdict'].get('max_return_pp_vs_current')}`",
            f"- avg_return_pp_vs_current: `{summary['verdict'].get('avg_return_pp_vs_current')}`",
            f"- avg_confirmed_delta_vs_current: `{summary['verdict'].get('avg_confirmed_delta_vs_current')}`",
            f"- avg_opened_delta_vs_current: `{summary['verdict'].get('avg_opened_delta_vs_current')}`",
            f"- avg_challenger_only_trade_count: `{summary['verdict'].get('avg_challenger_only_trade_count')}`",
            f"- avg_challenger_only_loss_count: `{summary['verdict'].get('avg_challenger_only_loss_count')}`",
            f"- avg_challenger_only_episode_pnl: `{summary['verdict'].get('avg_challenger_only_episode_pnl')}`",
            f"- worst_challenger_only_episode_pnl: `{summary['verdict'].get('worst_challenger_only_episode_pnl')}`",
            f"- efficiency_note: {summary['verdict'].get('efficiency_note')}",
            f"- note: {summary['verdict'].get('note')}",
            "",
        ]
    )
    return "\n".join(lines)


def _round(value: Any, digits: int = 4) -> float | None:
    if value is None:
        return None
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _sum_episode_pnl(rows: list[dict[str, Any]]) -> float:
    return _round(sum(_float(row.get("episode_total_pnl")) or 0.0 for row in rows), 2) or 0.0


def _pct(value: Any) -> str:
    if value is None:
        return "n/a"
    return f"{float(value) * 100:.2f}%"


if __name__ == "__main__":
    main()
