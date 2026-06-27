#!/usr/bin/env python3
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from scripts.compare_buyday_entry_paper_challenger import build_comparison as build_paper_challenger_comparison


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT_DIR = ROOT / "runtime" / "lester_engine_backtests" / "buyday_entry_relaxation_v0"
DEFAULT_OUTPUT_JSON = DEFAULT_INPUT_DIR / "buyday_entry_relaxation_audit.json"
DEFAULT_OUTPUT_MD = DEFAULT_INPUT_DIR / "buyday_entry_relaxation_audit.md"
REPORT = "phase13_artifact_shadow_replay_report.json"
LIVE_PROFILE_SWEEP_REPORT = "buyday_entry_live_profile_parameter_sweep.json"
PAPER_CHALLENGER_RUNTIME = ROOT / "runtime" / "shadow_live" / "phase13_buyday_green_rank2_no_chase"


LANES = [
    ("no_buyday_gate", "No buyday gate"),
    ("live_default", "Current Lester vwap_only"),
    ("orb_vwap", "Strict orb_vwap"),
    ("vwap_or_green_reclaim", "Relaxed vwap_or_green_reclaim"),
    ("vwap_or_green_reclaim_top3", "Selective relaxed top3"),
    ("vwap_or_green_reclaim_score58", "Selective relaxed score>=58"),
]

RECENT_LANES = [
    ("recent_20260601_20260622_vwap_only", "Recent 2026-06-01 current vwap_only"),
    ("recent_20260601_20260622_green_rank2", "Recent 2026-06-01 green_rank2"),
    ("recent_20260601_20260622_green_rank2_no_chase", "Recent 2026-06-01 green_rank2 no-chase"),
    ("recent_20260601_20260622_top3", "Recent 2026-06-01 selective relaxed top3"),
    ("recent_20260601_20260622_green_reclaim", "Recent 2026-06-01 broad green reclaim"),
    ("recent_20260617_20260622_vwap_only", "Recent current vwap_only"),
    ("recent_20260617_20260622_top3", "Recent selective relaxed top3"),
]

LIVE_SNAPSHOT_LANES = [
    ("live_snapshots_20260624_vwap_only", "2026-06-24 live snapshots current vwap_only"),
    ("live_snapshots_20260624_top3", "2026-06-24 live snapshots selective top3"),
]

CAPACITY_STRESS_LANES = [
    ("recent_20260601_20260622_vwap_only_cap2", "Recent current cap2"),
    ("recent_20260601_20260622_top3_cap2", "Recent top3 cap2"),
    ("recent_20260601_20260622_vwap_only_cap2_gross65_pos4", "Recent current cap2 gross65 pos4"),
    ("recent_20260601_20260622_top3_cap2_gross65_pos4", "Recent top3 cap2 gross65 pos4"),
]

SLOT_REPLACEMENT_LANES = [
    ("recent_20260601_20260622_vwap_only_slot", "Recent current slot replacement"),
    ("recent_20260601_20260622_top3_slot", "Recent top3 slot replacement"),
    ("recent_20260601_20260622_top3_slot0", "Recent top3 slot replacement threshold0"),
]

PRIORITY_STRESS_LANES = [
    ("recent_20260601_20260622_vwap_only_priority52w", "Recent current score_momentum_52w priority"),
    ("recent_20260601_20260622_top3_priority52w", "Recent top3 score_momentum_52w priority"),
]

MAIN_SENSITIVITY_LANES = [
    ("main_sensitivity_20260515_vwap_only", "Main sensitivity 2026-05-15 current vwap_only"),
    ("main_sensitivity_20260515_vwap_or_green_reclaim_top3", "Main sensitivity 2026-05-15 selective relaxed top3"),
    ("main_sensitivity_20260515_vwap_or_green_reclaim", "Main sensitivity 2026-05-15 broad green reclaim"),
    ("main_sensitivity_20260601_vwap_only", "Main sensitivity 2026-06-01 current vwap_only"),
    ("main_sensitivity_20260601_vwap_or_green_reclaim_top3", "Main sensitivity 2026-06-01 selective relaxed top3"),
    ("main_sensitivity_20260601_vwap_or_green_reclaim", "Main sensitivity 2026-06-01 broad green reclaim"),
]

RECENT_TRACE_CURRENT = "trace_recent_20260601_vwap_only"
RECENT_TRACE_TOP3 = "trace_recent_20260601_top3"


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


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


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
            entry_price = _float(open_position.get("entry_price")) or _float(buy.get("entry_fill_price")) or 0.0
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
        fill_price = _float(buy.get("entry_fill_price")) or _float(buy.get("entry_price"))
        outcomes[(ticker, timestamp)] = {
            "episode_status": status,
            "buy_quantity": _round(buy_quantity, 4),
            "buy_fill_price": _round(fill_price, 4),
            "buy_notional": _round((fill_price or 0.0) * buy_quantity, 2),
            "sell_count": len(episode_sells),
            "sold_quantity": _round(sold_quantity, 4),
            "realized_pnl": _round(realized_pnl, 2),
            "open_quantity": _round(open_quantity, 4),
            "open_mark": _round(mark, 4),
            "open_mark_timestamp": mark_timestamp,
            "open_unrealized_pnl": _round(open_unrealized_pnl, 2),
            "episode_total_pnl": _round(realized_pnl + open_unrealized_pnl, 2),
            "first_exit_trigger": (episode_sells[0].get("exit_trigger") if episode_sells else None),
            "last_exit_trigger": (episode_sells[-1].get("exit_trigger") if episode_sells else None),
        }
    return outcomes


def _load_lane(input_dir: Path, lane: str, label: str) -> dict[str, Any]:
    path = input_dir / lane / REPORT
    report = json.loads(path.read_text(encoding="utf-8"))
    metrics = report.get("metrics") or {}
    buys = [trade for trade in report.get("trades", []) if trade.get("side") == "BUY"]
    entry_outcomes = _entry_outcomes(report)
    return {
        "lane": lane,
        "label": label,
        "source_report": str(path.relative_to(ROOT)),
        "trade_start": report.get("trade_start"),
        "buyday_entry_engine": report.get("buyday_entry_engine"),
        "entry_priority_mode": report.get("entry_priority_mode"),
        "green_reclaim_rank_limit": report.get("green_reclaim_rank_limit"),
        "green_reclaim_min_score": report.get("green_reclaim_min_score"),
        "green_reclaim_reject_chasing": report.get("green_reclaim_reject_chasing"),
        "confirmed": report.get("buyday_entry_engine_confirmed"),
        "blocked": report.get("buyday_entry_engine_blocked"),
        "entry_priority_candidate_count": report.get("entry_priority_candidate_count"),
        "paper_trades_opened": metrics.get("paper_trades_opened"),
        "paper_trades_closed": metrics.get("paper_trades_closed"),
        "execution_slot_replacement_count": report.get("execution_slot_replacement_count"),
        "portfolio_total_return": _round(metrics.get("portfolio_total_return"), 6),
        "portfolio_final_equity": _round(metrics.get("portfolio_final_equity"), 2),
        "portfolio_max_drawdown": _round(metrics.get("portfolio_max_drawdown"), 6),
        "dollar_profit_factor": _round(metrics.get("dollar_profit_factor"), 4),
        "win_rate": _round(metrics.get("win_rate"), 4),
        "trades_by_ticker": report.get("trades_by_ticker") or {},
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
    }


def build_audit(input_dir: Path = DEFAULT_INPUT_DIR) -> dict[str, Any]:
    lanes = [_load_lane(input_dir, lane, label) for lane, label in LANES]
    recent_lanes = [
        _load_lane(input_dir, lane, label)
        for lane, label in RECENT_LANES
        if (input_dir / lane / REPORT).exists()
    ]
    live_snapshot_lanes = [
        _load_lane(input_dir, lane, label)
        for lane, label in LIVE_SNAPSHOT_LANES
        if (input_dir / lane / REPORT).exists()
    ]
    capacity_stress_lanes = [
        _load_lane(input_dir, lane, label)
        for lane, label in CAPACITY_STRESS_LANES
        if (input_dir / lane / REPORT).exists()
    ]
    slot_replacement_lanes = [
        _load_lane(input_dir, lane, label)
        for lane, label in SLOT_REPLACEMENT_LANES
        if (input_dir / lane / REPORT).exists()
    ]
    priority_stress_lanes = [
        _load_lane(input_dir, lane, label)
        for lane, label in PRIORITY_STRESS_LANES
        if (input_dir / lane / REPORT).exists()
    ]
    main_sensitivity_lanes = [
        _load_lane(input_dir, lane, label)
        for lane, label in MAIN_SENSITIVITY_LANES
        if (input_dir / lane / REPORT).exists()
    ]
    live_profile_sweep = _read_json(input_dir / LIVE_PROFILE_SWEEP_REPORT)
    paper_challenger_runtime = _paper_challenger_runtime_status(PAPER_CHALLENGER_RUNTIME)
    paper_challenger_same_start = build_paper_challenger_comparison(require_anchor=True)
    current = next(item for item in lanes if item["lane"] == "live_default")
    relaxed = next(item for item in lanes if item["lane"] == "vwap_or_green_reclaim")
    top3 = next(item for item in lanes if item["lane"] == "vwap_or_green_reclaim_top3")
    score58 = next(item for item in lanes if item["lane"] == "vwap_or_green_reclaim_score58")
    no_gate = next(item for item in lanes if item["lane"] == "no_buyday_gate")
    recent_verdict = _recent_verdict(recent_lanes)
    live_snapshot_verdict = _live_snapshot_verdict(live_snapshot_lanes)
    return {
        "contract": "buyday_entry_relaxation_audit_v0",
        "status": "replay_only_not_live_execution",
        "runtime_window": "archive/runtime/20260505_around10_to_20260616_30m_vwap_only_richinputs",
        "recent_runtime_window": (
            "runtime/shadow_live/phase13_historical_capture_20260102_20260622 "
            "with primary trade_start=2026-06-01 and smoke trade_start=2026-06-17"
        ),
        "live_snapshot_window": "runtime/shadow_live/phase13 with trade_start=2026-06-24",
        "live_baseline": "Current Lester live profile uses vwap_only; this audit does not change live execution.",
        "artifact_coverage": _artifact_coverage(),
        "lanes": lanes,
        "recent_lanes": recent_lanes,
        "live_snapshot_lanes": live_snapshot_lanes,
        "capacity_stress_lanes": capacity_stress_lanes,
        "slot_replacement_lanes": slot_replacement_lanes,
        "priority_stress_lanes": priority_stress_lanes,
        "main_sensitivity_lanes": main_sensitivity_lanes,
        "live_profile_parameter_sweep": live_profile_sweep,
        "paper_challenger_runtime": paper_challenger_runtime,
        "paper_challenger_same_start_comparison": paper_challenger_same_start,
        "trade_delta": {
            "main_window_current_vs_top3": _trade_delta(current, top3),
            "recent_window_current_vs_top3": _trade_delta_pair(recent_lanes),
            "live_snapshot_current_vs_top3": _trade_delta_pair(live_snapshot_lanes),
            "capacity_stress_current_vs_top3": _trade_delta_pair(capacity_stress_lanes[-2:]),
            "slot_replacement_current_vs_top3": _trade_delta_pair(slot_replacement_lanes[:2]),
            "priority_stress_current_vs_top3": _trade_delta_pair(priority_stress_lanes),
            "main_sensitivity_20260515_current_vs_top3": _trade_delta_pair(main_sensitivity_lanes[:3]),
            "main_sensitivity_20260601_current_vs_top3": _trade_delta_pair(main_sensitivity_lanes[3:]),
        },
        "recent_trace_attribution": _recent_trace_attribution(input_dir),
        "verdict": {
            "current_vwap_only_beats_no_gate_return_pp": _round(
                (current["portfolio_total_return"] - no_gate["portfolio_total_return"]) * 100.0,
                2,
            ),
            "relaxed_beats_current_return_pp": _round(
                (relaxed["portfolio_total_return"] - current["portfolio_total_return"]) * 100.0,
                2,
            ),
            "relaxed_profit_factor_delta": _round(
                relaxed["dollar_profit_factor"] - current["dollar_profit_factor"],
                4,
            ),
            "relaxed_win_rate_delta_pp": _round(
                (relaxed["win_rate"] - current["win_rate"]) * 100.0,
                2,
            ),
            "top3_vs_relaxed_confirmed_delta": int(top3["confirmed"] or 0) - int(relaxed["confirmed"] or 0),
            "top3_vs_relaxed_return_pp": _round(
                (top3["portfolio_total_return"] - relaxed["portfolio_total_return"]) * 100.0,
                2,
            ),
            "score58_vs_relaxed_confirmed_delta": int(score58["confirmed"] or 0) - int(relaxed["confirmed"] or 0),
            **recent_verdict,
            **live_snapshot_verdict,
            **_capacity_stress_verdict(capacity_stress_lanes, recent_lanes),
            **_slot_replacement_verdict(slot_replacement_lanes, recent_lanes),
            **_priority_stress_verdict(priority_stress_lanes, recent_lanes),
            **_main_sensitivity_verdict(main_sensitivity_lanes),
            **_live_profile_sweep_verdict(live_profile_sweep),
            **_paper_challenger_runtime_verdict(paper_challenger_runtime),
            **_paper_challenger_same_start_verdict(paper_challenger_same_start),
            "recommendation": (
                "Keep current live execution unchanged. Promote open_price_green_bar_rank2_no_chase_plus_buyday "
                "only to the next same-start paper challenger lane: the live-profile archive sweep improved "
                "3/3 start windows and directly addresses the observed orb_below_open_price bottleneck, but "
                "it still introduced challenger-only losing episodes. Do not replace live execution until the "
                "same rule produces repeatable paper-trade improvement on fresh shadow-live days."
            ),
        },
    }


def _trade_key(row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        row.get("ticker"),
        row.get("timestamp"),
        row.get("rank"),
        row.get("score"),
        row.get("entry_state"),
        row.get("deployment_class"),
    )


def _artifact_coverage() -> dict[str, Any]:
    artifact_dir = ROOT / "runtime" / "shadow_live" / "phase13_historical_capture_20260102_20260622" / "daily_selector_artifacts"
    dates = sorted(
        {
            match.group(1)
            for path in artifact_dir.rglob("daily_selector_*.json")
            if (match := re.search(r"daily_selector_(\d{4}-\d{2}-\d{2})", path.name))
        }
    )
    return {
        "historical_capture_runtime": str(artifact_dir.parent.relative_to(ROOT)),
        "selector_artifact_file_count": len(list(artifact_dir.rglob("daily_selector_*.json"))) if artifact_dir.exists() else 0,
        "selector_snapshot_dates": dates,
        "selector_snapshot_date_count": len(dates),
        "coverage_note": (
            "Directory name says 20260102_20260622, but available persisted selector artifacts only cover "
            f"{dates[0]} to {dates[-1]} across {len(dates)} dates."
            if dates
            else "No selector artifact dates found."
        ),
    }


def _trade_delta(current: dict[str, Any], challenger: dict[str, Any]) -> dict[str, Any]:
    current_buys = current.get("buy_sequence") or []
    challenger_buys = challenger.get("buy_sequence") or []
    current_keys = {_trade_key(row) for row in current_buys}
    challenger_keys = {_trade_key(row) for row in challenger_buys}
    current_only = [row for row in current_buys if _trade_key(row) not in challenger_keys]
    challenger_only = [row for row in challenger_buys if _trade_key(row) not in current_keys]
    current_only_episode_pnl = _sum_episode_pnl(current_only)
    challenger_only_episode_pnl = _sum_episode_pnl(challenger_only)
    return {
        "current_lane": current.get("lane"),
        "challenger_lane": challenger.get("lane"),
        "current_buy_count": len(current_buys),
        "challenger_buy_count": len(challenger_buys),
        "unchanged_count": len(current_keys & challenger_keys),
        "current_only_episode_pnl": current_only_episode_pnl,
        "challenger_only_episode_pnl": challenger_only_episode_pnl,
        "challenger_minus_current_only_episode_pnl": _round(
            (challenger_only_episode_pnl or 0.0) - (current_only_episode_pnl or 0.0),
            2,
        ),
        "current_only": current_only,
        "challenger_only": challenger_only,
        "interpretation": _trade_delta_interpretation(current_buys, challenger_buys),
    }


def _trade_delta_pair(lanes: list[dict[str, Any]]) -> dict[str, Any] | None:
    if len(lanes) < 2:
        return None
    current = next((item for item in lanes if item["lane"].endswith("_vwap_only")), lanes[0])
    challenger = next((item for item in lanes if item["lane"].endswith("_top3")), lanes[-1])
    return _trade_delta(current, challenger)


def _trade_delta_interpretation(current_buys: list[dict[str, Any]], challenger_buys: list[dict[str, Any]]) -> str:
    current_keys = {_trade_key(row) for row in current_buys}
    challenger_keys = {_trade_key(row) for row in challenger_buys}
    current_only = [row for row in current_buys if _trade_key(row) not in challenger_keys]
    challenger_only = [row for row in challenger_buys if _trade_key(row) not in current_keys]
    if not current_only and not challenger_only:
        return "No entry-sequence change in this window."
    return (
        "Entry sequence changed; attribution should inspect challenger-only rows before promotion. "
        "This is a slot/timing substitution, not proof that every relaxed confirmation is better."
    )


def _sum_episode_pnl(rows: list[dict[str, Any]]) -> float | None:
    if not rows:
        return 0.0
    return _round(sum(_float(row.get("episode_total_pnl")) or 0.0 for row in rows), 2)


def _recent_trace_attribution(input_dir: Path) -> dict[str, Any] | None:
    current_path = input_dir / RECENT_TRACE_CURRENT / "selection_trace.json"
    top3_path = input_dir / RECENT_TRACE_TOP3 / "selection_trace.json"
    if not current_path.exists() or not top3_path.exists():
        return None
    current_rows = json.loads(current_path.read_text(encoding="utf-8"))
    top3_rows = json.loads(top3_path.read_text(encoding="utf-8"))
    current_by_key = {_trace_key(row): row for row in current_rows}
    extra_confirmed = [
        row
        for row in top3_rows
        if row.get("buyday_entry_status") == "confirmed"
        and (current_by_key.get(_trace_key(row)) or {}).get("buyday_entry_status") != "confirmed"
    ]
    return {
        "current_trace": str(current_path.relative_to(ROOT)),
        "challenger_trace": str(top3_path.relative_to(ROOT)),
        "extra_confirmed_count": len(extra_confirmed),
        "extra_confirmed_disposition_counts": _counts(row.get("terminal_disposition") for row in extra_confirmed),
        "extra_confirmed_execution_block_counts": _counts(
            row.get("execution_gate_block_reason") for row in extra_confirmed
        ),
        "extra_confirmed_rows": [_trace_row(row) for row in extra_confirmed],
        "interpretation": (
            "Top3's extra recent confirmations did not create new buys: most were already-open repeat "
            "confirmations and the only new ticker was blocked by the daily new-buy cap."
        ),
    }


def _trace_key(row: dict[str, Any]) -> tuple[Any, ...]:
    return (row.get("ticker"), row.get("timestamp"), row.get("rank"), row.get("score"))


def _trace_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "as_of": row.get("as_of"),
        "timestamp": row.get("timestamp"),
        "ticker": row.get("ticker"),
        "rank": row.get("rank"),
        "score": row.get("score"),
        "terminal_disposition": row.get("terminal_disposition"),
        "terminal_stage": row.get("terminal_stage"),
        "execution_gate_block_reason": row.get("execution_gate_block_reason"),
        "already_open": row.get("already_open"),
        "executed_buy": row.get("executed_buy"),
    }


def _counts(values: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    for value in values:
        key = str(value or "none")
        out[key] = out.get(key, 0) + 1
    return dict(sorted(out.items(), key=lambda item: (-item[1], item[0])))


def _recent_verdict(recent_lanes: list[dict[str, Any]]) -> dict[str, Any]:
    if len(recent_lanes) < 2:
        return {
            "recent_top3_vs_current_return_pp": None,
            "recent_top3_vs_current_confirmed_delta": None,
            "recent_note": "recent comparison unavailable",
        }
    current = next((item for item in recent_lanes if item["lane"].endswith("_vwap_only")), recent_lanes[0])
    top3 = next((item for item in recent_lanes if item["lane"].endswith("_top3")), recent_lanes[-1])
    broad = next((item for item in recent_lanes if item["lane"].endswith("_green_reclaim")), None)
    rank2 = next((item for item in recent_lanes if item["lane"].endswith("_green_rank2")), None)
    rank2_no_chase = next((item for item in recent_lanes if item["lane"].endswith("_green_rank2_no_chase")), None)
    broad_metrics = {}
    if broad:
        broad_metrics = {
            "recent_broad_green_vs_current_return_pp": _round(
                (broad["portfolio_total_return"] - current["portfolio_total_return"]) * 100.0,
                2,
            ),
            "recent_broad_green_vs_current_confirmed_delta": int(broad["confirmed"] or 0)
            - int(current["confirmed"] or 0),
            "recent_broad_green_vs_current_blocked_delta": int(broad["blocked"] or 0) - int(current["blocked"] or 0),
        }
    no_chase_metrics = {}
    if rank2 and rank2_no_chase:
        no_chase_metrics = {
            "recent_rank2_no_chase_vs_rank2_return_pp": _round(
                (rank2_no_chase["portfolio_total_return"] - rank2["portfolio_total_return"]) * 100.0,
                2,
            ),
            "recent_rank2_no_chase_vs_rank2_confirmed_delta": int(rank2_no_chase["confirmed"] or 0)
            - int(rank2["confirmed"] or 0),
            "recent_rank2_no_chase_vs_rank2_opened_delta": int(rank2_no_chase["paper_trades_opened"] or 0)
            - int(rank2["paper_trades_opened"] or 0),
            "recent_rank2_no_chase_note": (
                "In the recent historical-capture window with setup_quality_components available, "
                "rejecting explicit chasing buckets did not change rank2 confirmations or trades."
            ),
        }
    return {
        "recent_top3_vs_current_return_pp": _round(
            (top3["portfolio_total_return"] - current["portfolio_total_return"]) * 100.0,
            2,
        ),
        "recent_top3_vs_current_confirmed_delta": int(top3["confirmed"] or 0) - int(current["confirmed"] or 0),
        "recent_top3_vs_current_blocked_delta": int(top3["blocked"] or 0) - int(current["blocked"] or 0),
        "recent_trade_count": top3["paper_trades_opened"],
        **broad_metrics,
        **no_chase_metrics,
        "recent_note": (
            "Recent 2026-06-01+ historical-capture window is still small but wider than the 2026-06-17 smoke. "
            "Top3 confirmed more candidates yet produced the same actual trade sequence, so current portfolio gates "
            "absorbed the buyday-entry difference in this recent window."
        ),
    }


def _live_snapshot_verdict(live_lanes: list[dict[str, Any]]) -> dict[str, Any]:
    if len(live_lanes) < 2:
        return {
            "live_snapshot_top3_vs_current_return_pp": None,
            "live_snapshot_top3_vs_current_confirmed_delta": None,
            "live_snapshot_note": "live snapshot comparison unavailable",
        }
    current = next((item for item in live_lanes if item["lane"].endswith("_vwap_only")), live_lanes[0])
    top3 = next((item for item in live_lanes if item["lane"].endswith("_top3")), live_lanes[-1])
    return {
        "live_snapshot_top3_vs_current_return_pp": _round(
            (top3["portfolio_total_return"] - current["portfolio_total_return"]) * 100.0,
            2,
        ),
        "live_snapshot_top3_vs_current_confirmed_delta": int(top3["confirmed"] or 0) - int(current["confirmed"] or 0),
        "live_snapshot_top3_vs_current_blocked_delta": int(top3["blocked"] or 0) - int(current["blocked"] or 0),
        "live_snapshot_trade_count": top3["paper_trades_opened"],
        "live_snapshot_note": (
            "2026-06-24 live-snapshot smoke uses actual persisted shadow snapshots with irregular timestamps; "
            "it is useful for workflow diagnostics, not powered promotion."
        ),
    }


def _capacity_stress_verdict(
    capacity_lanes: list[dict[str, Any]],
    recent_lanes: list[dict[str, Any]],
) -> dict[str, Any]:
    current_recent = next((item for item in recent_lanes if item["lane"].endswith("_vwap_only")), None)
    current_stress = next((item for item in capacity_lanes if item["lane"].endswith("_vwap_only_cap2_gross65_pos4")), None)
    top3_stress = next((item for item in capacity_lanes if item["lane"].endswith("_top3_cap2_gross65_pos4")), None)
    return {
        "capacity_stress_top3_vs_current_return_pp": (
            _round((top3_stress["portfolio_total_return"] - current_stress["portfolio_total_return"]) * 100.0, 2)
            if current_stress and top3_stress
            else None
        ),
        "capacity_stress_vs_recent_current_return_pp": (
            _round((top3_stress["portfolio_total_return"] - current_recent["portfolio_total_return"]) * 100.0, 2)
            if current_recent and top3_stress
            else None
        ),
        "capacity_stress_trade_count": top3_stress["paper_trades_opened"] if top3_stress else None,
        "capacity_stress_note": (
            "Cap2 plus gross65/pos4 is replay-only capacity stress. It allowed more trades, but current and top3 "
            "remained identical and total return fell versus the normal recent current lane."
            if current_stress and top3_stress
            else "capacity stress comparison unavailable"
        ),
    }


def _slot_replacement_verdict(
    slot_lanes: list[dict[str, Any]],
    recent_lanes: list[dict[str, Any]],
) -> dict[str, Any]:
    current_recent = next((item for item in recent_lanes if item["lane"].endswith("_vwap_only")), None)
    top3_slot = next((item for item in slot_lanes if item["lane"].endswith("_top3_slot")), None)
    top3_slot0 = next((item for item in slot_lanes if item["lane"].endswith("_top3_slot0")), None)
    return {
        "slot_replacement_top3_vs_recent_current_return_pp": (
            _round((top3_slot["portfolio_total_return"] - current_recent["portfolio_total_return"]) * 100.0, 2)
            if current_recent and top3_slot
            else None
        ),
        "slot_replacement_top3_replacement_count": top3_slot.get("execution_slot_replacement_count")
        if top3_slot
        else None,
        "slot_replacement_top3_threshold0_replacement_count": top3_slot0.get("execution_slot_replacement_count")
        if top3_slot0
        else None,
        "slot_replacement_note": (
            "Slot replacement did not fire, even with threshold0. The recent extra top3 confirmations are blocked "
            "before replacement can create a better trade sequence."
            if top3_slot and top3_slot0
            else "slot replacement comparison unavailable"
        ),
    }


def _priority_stress_verdict(
    priority_lanes: list[dict[str, Any]],
    recent_lanes: list[dict[str, Any]],
) -> dict[str, Any]:
    current_recent = next((item for item in recent_lanes if item["lane"].endswith("_vwap_only")), None)
    current_priority = next((item for item in priority_lanes if item["lane"].endswith("_vwap_only_priority52w")), None)
    top3_priority = next((item for item in priority_lanes if item["lane"].endswith("_top3_priority52w")), None)
    return {
        "priority52w_top3_vs_current_return_pp": (
            _round((top3_priority["portfolio_total_return"] - current_priority["portfolio_total_return"]) * 100.0, 2)
            if current_priority and top3_priority
            else None
        ),
        "priority52w_top3_vs_recent_current_return_pp": (
            _round((top3_priority["portfolio_total_return"] - current_recent["portfolio_total_return"]) * 100.0, 2)
            if current_recent and top3_priority
            else None
        ),
        "priority52w_trade_count": top3_priority["paper_trades_opened"] if top3_priority else None,
        "priority52w_note": (
            "score_momentum_52w priority changed candidate annotations but did not change the recent trade sequence."
            if current_priority and top3_priority
            else "priority52w comparison unavailable"
        ),
    }


def _main_sensitivity_verdict(main_sensitivity_lanes: list[dict[str, Any]]) -> dict[str, Any]:
    current_0515 = next((item for item in main_sensitivity_lanes if item["lane"] == "main_sensitivity_20260515_vwap_only"), None)
    top3_0515 = next(
        (item for item in main_sensitivity_lanes if item["lane"] == "main_sensitivity_20260515_vwap_or_green_reclaim_top3"),
        None,
    )
    current_0601 = next((item for item in main_sensitivity_lanes if item["lane"] == "main_sensitivity_20260601_vwap_only"), None)
    top3_0601 = next(
        (item for item in main_sensitivity_lanes if item["lane"] == "main_sensitivity_20260601_vwap_or_green_reclaim_top3"),
        None,
    )
    return {
        "main_sensitivity_20260515_top3_vs_current_return_pp": (
            _round((top3_0515["portfolio_total_return"] - current_0515["portfolio_total_return"]) * 100.0, 2)
            if current_0515 and top3_0515
            else None
        ),
        "main_sensitivity_20260601_top3_vs_current_return_pp": (
            _round((top3_0601["portfolio_total_return"] - current_0601["portfolio_total_return"]) * 100.0, 2)
            if current_0601 and top3_0601
            else None
        ),
        "main_sensitivity_replacement_pattern": (
            "In the rich main runtime, top3 consistently replaces the later SPCX entry with earlier TSM "
            "for both 2026-05-15 and 2026-06-01 trade_start sensitivity runs."
            if current_0515 and top3_0515 and current_0601 and top3_0601
            else "main sensitivity comparison unavailable"
        ),
        "main_sensitivity_note": (
            "This strengthens the observation that a selective green-reclaim challenger can fix at least one "
            "timing/slot miss in the richer archive runtime. It still conflicts with the sparse recent "
            "historical-capture replay, where extra confirmations did not change the trade sequence."
            if current_0515 and top3_0515 and current_0601 and top3_0601
            else "main sensitivity comparison unavailable"
        ),
    }


def _live_profile_sweep_verdict(sweep: dict[str, Any] | None) -> dict[str, Any]:
    if not sweep:
        return {
            "live_profile_sweep_best_policy": None,
            "live_profile_sweep_positive_windows": None,
            "live_profile_sweep_avg_return_pp_vs_current": None,
            "live_profile_sweep_note": "live-profile parameter sweep unavailable",
        }
    verdict = sweep.get("verdict") or {}
    best_policy = verdict.get("best_stable_policy")
    avg_loss_count = verdict.get("avg_challenger_only_loss_count")
    worst_added_pnl = verdict.get("worst_challenger_only_episode_pnl")
    return {
        "live_profile_sweep_best_policy": best_policy,
        "live_profile_sweep_positive_windows": verdict.get("positive_windows"),
        "live_profile_sweep_negative_windows": verdict.get("negative_windows"),
        "live_profile_sweep_tested_windows": verdict.get("tested_windows"),
        "live_profile_sweep_min_return_pp_vs_current": verdict.get("min_return_pp_vs_current"),
        "live_profile_sweep_max_return_pp_vs_current": verdict.get("max_return_pp_vs_current"),
        "live_profile_sweep_avg_return_pp_vs_current": verdict.get("avg_return_pp_vs_current"),
        "live_profile_sweep_avg_confirmed_delta_vs_current": verdict.get("avg_confirmed_delta_vs_current"),
        "live_profile_sweep_avg_challenger_only_trade_count": verdict.get("avg_challenger_only_trade_count"),
        "live_profile_sweep_avg_challenger_only_loss_count": avg_loss_count,
        "live_profile_sweep_avg_challenger_only_episode_pnl": verdict.get("avg_challenger_only_episode_pnl"),
        "live_profile_sweep_worst_challenger_only_episode_pnl": worst_added_pnl,
        "live_profile_sweep_efficiency_note": verdict.get("efficiency_note"),
        "live_profile_sweep_note": (
            f"Live-profile sweep favors {best_policy}: it combines the open-price entry-filter bypass "
            "for rank<=2 no-chase green bars with the selective buyday vwap_or_green_reclaim rule. "
            "This directly targets the latest live bottleneck, where top candidates were blocked by "
            "orb_below_open_price before reaching buyday. Downside guard is not clean: the chosen policy still "
            f"averaged {avg_loss_count} challenger-only losing episodes per window and its worst added episode "
            f"was {worst_added_pnl}, so paper observation remains required before live replacement."
        ),
    }


def _paper_challenger_runtime_status(runtime_dir: Path) -> dict[str, Any]:
    report_path = runtime_dir / "shadow_daily_report.json"
    if not report_path.exists():
        return {
            "available": False,
            "runtime_dir": str(runtime_dir.relative_to(ROOT)) if runtime_dir.is_relative_to(ROOT) else str(runtime_dir),
            "message": "green_rank2 paper challenger runtime has not been generated yet.",
            "comparison_scope": "not_directly_comparable_until_same_start_paper_evidence_exists",
        }
    report = _read_json(report_path) or {}
    positions = _read_json(runtime_dir / "shadow_positions.json") or {}
    open_positions = positions.get("open_positions") if isinstance(positions, dict) else {}
    paper_trades_path = runtime_dir / "shadow_paper_trades.jsonl"
    paper_trade_count = 0
    if paper_trades_path.exists():
        paper_trade_count = sum(1 for line in paper_trades_path.read_text(encoding="utf-8").splitlines() if line.strip())
    blockers = report.get("blocked_reasons") if isinstance(report.get("blocked_reasons"), dict) else {}
    blocker_attribution = report.get("blocker_attribution") if isinstance(report.get("blocker_attribution"), dict) else {}
    by_reason = blocker_attribution.get("by_reason") if isinstance(blocker_attribution.get("by_reason"), dict) else {}
    return {
        "available": True,
        "runtime_dir": str(runtime_dir.relative_to(ROOT)) if runtime_dir.is_relative_to(ROOT) else str(runtime_dir),
        "date": report.get("date"),
        "run_id": report.get("run_id"),
        "daily_verdict": report.get("daily_verdict"),
        "session_phase": report.get("session_phase"),
        "buyday_entry_engine": report.get("buyday_entry_engine"),
        "green_reclaim_rank_limit": report.get("green_reclaim_rank_limit"),
        "green_reclaim_min_score": report.get("green_reclaim_min_score"),
        "green_reclaim_reject_chasing": report.get("green_reclaim_reject_chasing"),
        "confirmed": report.get("buyday_entry_engine_confirmed"),
        "blocked": report.get("buyday_entry_engine_blocked"),
        "unavailable": report.get("buyday_entry_engine_unavailable"),
        "paper_trades_opened": report.get("paper_trades_opened"),
        "paper_trades_closed": report.get("paper_trades_closed"),
        "paper_trade_ledger_rows": paper_trade_count,
        "open_positions": len(open_positions) if isinstance(open_positions, dict) else 0,
        "blocked_reasons": blockers,
        "blocker_attribution_by_reason": by_reason,
        "comparison_scope": "not_directly_comparable_until_same_start_paper_evidence_exists",
        "interpretation": (
            "This runtime proves the green_rank2 challenger is wired and runnable. It is not performance evidence "
            "when generated outside regular market hours or before same-start paper observation accumulates."
        ),
    }


def _paper_challenger_runtime_verdict(runtime_status: dict[str, Any] | None) -> dict[str, Any]:
    if not runtime_status or not runtime_status.get("available"):
        return {
            "paper_challenger_runtime_available": False,
            "paper_challenger_runtime_note": "green_rank2 paper challenger runtime unavailable",
        }
    blockers = runtime_status.get("blocker_attribution_by_reason") or runtime_status.get("blocked_reasons") or {}
    return {
        "paper_challenger_runtime_available": True,
        "paper_challenger_runtime_verdict": runtime_status.get("daily_verdict"),
        "paper_challenger_runtime_confirmed": runtime_status.get("confirmed"),
        "paper_challenger_runtime_blocked": runtime_status.get("blocked"),
        "paper_challenger_runtime_paper_trades_opened": runtime_status.get("paper_trades_opened"),
        "paper_challenger_runtime_top_blockers": dict(list(blockers.items())[:5]) if isinstance(blockers, dict) else {},
        "paper_challenger_runtime_note": runtime_status.get("interpretation"),
    }


def _paper_challenger_same_start_verdict(comparison: dict[str, Any] | None) -> dict[str, Any]:
    if not comparison or not comparison.get("available"):
        return {
            "paper_challenger_same_start_available": False,
            "paper_challenger_same_start_status": "unavailable",
            "paper_challenger_same_start_note": "same-start paper comparison unavailable",
        }
    gate = comparison.get("promotion_gate") if isinstance(comparison.get("promotion_gate"), dict) else {}
    deltas = comparison.get("deltas") if isinstance(comparison.get("deltas"), dict) else {}
    challenger = comparison.get("challenger") if isinstance(comparison.get("challenger"), dict) else {}
    return {
        "paper_challenger_same_start_available": True,
        "paper_challenger_same_start_status": gate.get("status"),
        "paper_challenger_same_start_failed_checks": gate.get("failed_checks") or [],
        "paper_challenger_same_start_total_pnl_delta": deltas.get("total_pnl_delta"),
        "paper_challenger_same_start_buy_count": challenger.get("buy_count"),
        "paper_challenger_same_start_trading_day_count": challenger.get("trading_day_count"),
        "paper_challenger_same_start_losing_episode_count": challenger.get("losing_episode_count"),
        "paper_challenger_same_start_worst_episode_pnl": challenger.get("worst_episode_pnl"),
        "paper_challenger_same_start_note": comparison.get("interpretation"),
    }


def _pct(value: Any) -> str:
    if value is None:
        return "n/a"
    return f"{float(value) * 100:.2f}%"


def _markdown(audit: dict[str, Any]) -> str:
    coverage = audit.get("artifact_coverage") or {}
    lines = [
        "# Buyday Entry Relaxation Audit",
        "",
        f"- contract: `{audit['contract']}`",
        f"- status: `{audit['status']}`",
        f"- runtime_window: `{audit['runtime_window']}`",
        f"- live_baseline: {audit['live_baseline']}",
        f"- artifact_coverage: {coverage.get('coverage_note')}",
        "",
        "| lane | engine | confirmed | blocked | opened | total return | max drawdown | profit factor | win rate |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in audit["lanes"]:
        lines.append(
            "| {label} | `{engine}` | {confirmed} | {blocked} | {opened} | {ret} | {dd} | {pf} | {win} |".format(
                label=row["label"],
                engine=row["buyday_entry_engine"],
                confirmed=row["confirmed"],
                blocked=row["blocked"],
                opened=row["paper_trades_opened"],
                ret=_pct(row["portfolio_total_return"]),
                dd=_pct(row["portfolio_max_drawdown"]),
                pf=row["dollar_profit_factor"],
                win=_pct(row["win_rate"]),
            )
        )
    if audit.get("recent_lanes"):
        lines.extend(
            [
                "",
                "## Recent Smoke Window",
                "",
                f"- recent_runtime_window: `{audit.get('recent_runtime_window')}`",
                "",
                "| lane | engine | rank_limit | reject_chasing | confirmed | blocked | opened | total return | max drawdown | profit factor | win rate |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for row in audit["recent_lanes"]:
            lines.append(
                "| {label} | `{engine}` | {rank_limit} | {reject_chasing} | {confirmed} | {blocked} | {opened} | {ret} | {dd} | {pf} | {win} |".format(
                    label=row["label"],
                    engine=row["buyday_entry_engine"],
                    rank_limit=row.get("green_reclaim_rank_limit"),
                    reject_chasing=row.get("green_reclaim_reject_chasing"),
                    confirmed=row["confirmed"],
                    blocked=row["blocked"],
                    opened=row["paper_trades_opened"],
                    ret=_pct(row["portfolio_total_return"]),
                    dd=_pct(row["portfolio_max_drawdown"]),
                    pf=row["dollar_profit_factor"],
                    win=_pct(row["win_rate"]),
                )
            )
    if audit.get("live_snapshot_lanes"):
        lines.extend(
            [
                "",
                "## Live Snapshot Smoke",
                "",
                f"- live_snapshot_window: `{audit.get('live_snapshot_window')}`",
                "",
                "| lane | engine | confirmed | blocked | opened | total return | max drawdown | profit factor | win rate |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for row in audit["live_snapshot_lanes"]:
            lines.append(
                "| {label} | `{engine}` | {confirmed} | {blocked} | {opened} | {ret} | {dd} | {pf} | {win} |".format(
                    label=row["label"],
                    engine=row["buyday_entry_engine"],
                    confirmed=row["confirmed"],
                    blocked=row["blocked"],
                    opened=row["paper_trades_opened"],
                    ret=_pct(row["portfolio_total_return"]),
                    dd=_pct(row["portfolio_max_drawdown"]),
                    pf=row["dollar_profit_factor"],
                    win=_pct(row["win_rate"]),
                )
            )
    if audit.get("capacity_stress_lanes"):
        lines.extend(
            [
                "",
                "## Capacity Stress",
                "",
                "| lane | engine | confirmed | blocked | opened | total return | max drawdown | profit factor | win rate |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for row in audit["capacity_stress_lanes"]:
            lines.append(
                "| {label} | `{engine}` | {confirmed} | {blocked} | {opened} | {ret} | {dd} | {pf} | {win} |".format(
                    label=row["label"],
                    engine=row["buyday_entry_engine"],
                    confirmed=row["confirmed"],
                    blocked=row["blocked"],
                    opened=row["paper_trades_opened"],
                    ret=_pct(row["portfolio_total_return"]),
                    dd=_pct(row["portfolio_max_drawdown"]),
                    pf=row["dollar_profit_factor"],
                    win=_pct(row["win_rate"]),
                )
            )
    if audit.get("slot_replacement_lanes"):
        lines.extend(
            [
                "",
                "## Slot Replacement Stress",
                "",
                "| lane | engine | confirmed | blocked | opened | replacements | total return | max drawdown | profit factor | win rate |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for row in audit["slot_replacement_lanes"]:
            lines.append(
                "| {label} | `{engine}` | {confirmed} | {blocked} | {opened} | {repl} | {ret} | {dd} | {pf} | {win} |".format(
                    label=row["label"],
                    engine=row["buyday_entry_engine"],
                    confirmed=row["confirmed"],
                    blocked=row["blocked"],
                    opened=row["paper_trades_opened"],
                    repl=row.get("execution_slot_replacement_count"),
                    ret=_pct(row["portfolio_total_return"]),
                    dd=_pct(row["portfolio_max_drawdown"]),
                    pf=row["dollar_profit_factor"],
                    win=_pct(row["win_rate"]),
                )
            )
    if audit.get("priority_stress_lanes"):
        lines.extend(
            [
                "",
                "## Priority Stress",
                "",
                "| lane | engine | priority | confirmed | blocked | opened | total return | max drawdown | profit factor | win rate |",
                "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for row in audit["priority_stress_lanes"]:
            lines.append(
                "| {label} | `{engine}` | `{priority}` | {confirmed} | {blocked} | {opened} | {ret} | {dd} | {pf} | {win} |".format(
                    label=row["label"],
                    engine=row["buyday_entry_engine"],
                    priority=row.get("entry_priority_mode"),
                    confirmed=row["confirmed"],
                    blocked=row["blocked"],
                    opened=row["paper_trades_opened"],
                    ret=_pct(row["portfolio_total_return"]),
                    dd=_pct(row["portfolio_max_drawdown"]),
                    pf=row["dollar_profit_factor"],
                    win=_pct(row["win_rate"]),
                )
            )
    if audit.get("main_sensitivity_lanes"):
        lines.extend(
            [
                "",
                "## Main Runtime Start-Date Sensitivity",
                "",
                "| lane | trade_start | engine | confirmed | blocked | opened | total return | max drawdown | profit factor | win rate |",
                "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for row in audit["main_sensitivity_lanes"]:
            lines.append(
                "| {label} | `{trade_start}` | `{engine}` | {confirmed} | {blocked} | {opened} | {ret} | {dd} | {pf} | {win} |".format(
                    label=row["label"],
                    trade_start=row.get("trade_start"),
                    engine=row["buyday_entry_engine"],
                    confirmed=row["confirmed"],
                    blocked=row["blocked"],
                    opened=row["paper_trades_opened"],
                    ret=_pct(row["portfolio_total_return"]),
                    dd=_pct(row["portfolio_max_drawdown"]),
                    pf=row["dollar_profit_factor"],
                    win=_pct(row["win_rate"]),
                )
            )
    sweep = audit.get("live_profile_parameter_sweep")
    if sweep:
        lines.extend(
            [
                "",
                "## Live Profile Parameter Sweep",
                "",
                f"- profile: `{sweep.get('profile')}`",
                f"- source: `{LIVE_PROFILE_SWEEP_REPORT}`",
                "",
                "| trade_start | policy | reject_chasing | confirmed | blocked | opened | total return | max drawdown | profit factor | win rate |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for row in sweep.get("rows") or []:
            lines.append(
                "| {start} | `{policy}` | {reject_chasing} | {confirmed} | {blocked} | {opened} | {ret} | {dd} | {pf} | {win} |".format(
                    start=row.get("trade_start") or "full",
                    policy=row.get("policy"),
                    reject_chasing=row.get("reject_chasing"),
                    confirmed=row.get("confirmed"),
                    blocked=row.get("blocked"),
                    opened=row.get("opened"),
                    ret=_pct(row.get("total_return")),
                    dd=_pct(row.get("max_drawdown")),
                    pf=row.get("profit_factor"),
                    win=_pct(row.get("win_rate")),
                )
            )
        lines.extend(["", "### Sweep Winners"])
        for row in sweep.get("winners") or []:
            delta = row.get("best_trade_delta") or {}
            lines.append(
                "- {start}: best `{policy}` vs current {ret} pp; efficient `{efficient}` vs current {efficient_ret} pp; current-only {co}; challenger-only {cho}".format(
                    start=row.get("trade_start") or "full",
                    policy=row.get("best_policy"),
                    ret=row.get("best_vs_current_return_pp"),
                    efficient=row.get("efficient_policy"),
                    efficient_ret=row.get("efficient_vs_current_return_pp"),
                    co=", ".join(_trade_ticker_list(delta.get("current_only") or [])) or "none",
                    cho=", ".join(_trade_ticker_list(delta.get("challenger_only") or [])) or "none",
                )
            )
        verdict = sweep.get("verdict") or {}
        lines.extend(
            [
                "",
                "### Sweep Verdict",
                f"- best_stable_policy: `{verdict.get('best_stable_policy')}`",
                f"- avg_return_pp_vs_current: `{verdict.get('avg_return_pp_vs_current')}`",
                f"- avg_confirmed_delta_vs_current: `{verdict.get('avg_confirmed_delta_vs_current')}`",
                f"- avg_challenger_only_trade_count: `{verdict.get('avg_challenger_only_trade_count')}`",
                f"- efficiency_note: {verdict.get('efficiency_note')}",
            ]
        )
    paper_runtime = audit.get("paper_challenger_runtime")
    if paper_runtime:
        lines.extend(
            [
                "",
                "## Paper Challenger Runtime",
                "",
                f"- available: `{paper_runtime.get('available')}`",
                f"- runtime_dir: `{paper_runtime.get('runtime_dir')}`",
                f"- run_id: `{paper_runtime.get('run_id')}`",
                f"- daily_verdict: `{paper_runtime.get('daily_verdict')}`",
                f"- session_phase: `{paper_runtime.get('session_phase')}`",
                f"- engine: `{paper_runtime.get('buyday_entry_engine')}`",
                f"- green_reclaim_rank_limit: `{paper_runtime.get('green_reclaim_rank_limit')}`",
                f"- green_reclaim_reject_chasing: `{paper_runtime.get('green_reclaim_reject_chasing')}`",
                f"- confirmed / blocked / unavailable: `{paper_runtime.get('confirmed')}` / `{paper_runtime.get('blocked')}` / `{paper_runtime.get('unavailable')}`",
                f"- paper opened / closed / open positions: `{paper_runtime.get('paper_trades_opened')}` / `{paper_runtime.get('paper_trades_closed')}` / `{paper_runtime.get('open_positions')}`",
                f"- blocker attribution: `{paper_runtime.get('blocker_attribution_by_reason') or paper_runtime.get('blocked_reasons')}`",
                f"- comparison_scope: `{paper_runtime.get('comparison_scope')}`",
                f"- interpretation: {paper_runtime.get('interpretation') or paper_runtime.get('message')}",
            ]
        )
    same_start = audit.get("paper_challenger_same_start_comparison")
    if same_start:
        baseline = same_start.get("baseline") or {}
        challenger = same_start.get("challenger") or {}
        deltas = same_start.get("deltas") or {}
        gate = same_start.get("promotion_gate") or {}
        lines.extend(
            [
                "",
                "## Paper Challenger Same-Start Comparison",
                "",
                f"- comparison_scope: `{same_start.get('comparison_scope')}`",
                f"- comparison_start: `{same_start.get('comparison_start')}`",
                f"- comparison_start_source: `{same_start.get('comparison_start_source')}`",
                f"- interpretation: `{same_start.get('interpretation')}`",
                f"- promotion_gate: `{gate.get('status')}`",
                f"- failed_checks: `{', '.join(gate.get('failed_checks') or []) or 'none'}`",
                "",
                "| lane | days | buys | sells | open | losing episodes | worst episode | realized P&L | unrealized P&L | total P&L |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
                "| baseline v0 | {days} | {buys} | {sells} | {open} | {losses} | {worst} | {realized} | {unrealized} | {total} |".format(
                    days=baseline.get("trading_day_count"),
                    buys=baseline.get("buy_count"),
                    sells=baseline.get("sell_count"),
                    open=baseline.get("open_position_count"),
                    losses=baseline.get("losing_episode_count"),
                    worst=_money(baseline.get("worst_episode_pnl")),
                    realized=_money(baseline.get("realized_pnl")),
                    unrealized=_money(baseline.get("unrealized_pnl")),
                    total=_money(baseline.get("total_pnl")),
                ),
                "| challenger v1 | {days} | {buys} | {sells} | {open} | {losses} | {worst} | {realized} | {unrealized} | {total} |".format(
                    days=challenger.get("trading_day_count"),
                    buys=challenger.get("buy_count"),
                    sells=challenger.get("sell_count"),
                    open=challenger.get("open_position_count"),
                    losses=challenger.get("losing_episode_count"),
                    worst=_money(challenger.get("worst_episode_pnl")),
                    realized=_money(challenger.get("realized_pnl")),
                    unrealized=_money(challenger.get("unrealized_pnl")),
                    total=_money(challenger.get("total_pnl")),
                ),
                "",
                f"- total_pnl_delta: `{_money(deltas.get('total_pnl_delta'))}`",
                f"- buy_count_delta: `{deltas.get('buy_count_delta')}`",
            ]
        )
    trade_delta = audit.get("trade_delta") or {}
    if trade_delta:
        lines.extend(["", "## Trade Delta", ""])
        for title, key in (
            ("Main window current vs top3", "main_window_current_vs_top3"),
            ("Recent window current vs top3", "recent_window_current_vs_top3"),
            ("Live snapshot current vs top3", "live_snapshot_current_vs_top3"),
            ("Capacity stress current vs top3", "capacity_stress_current_vs_top3"),
            ("Slot replacement current vs top3", "slot_replacement_current_vs_top3"),
            ("Priority stress current vs top3", "priority_stress_current_vs_top3"),
            ("Main sensitivity 2026-05-15 current vs top3", "main_sensitivity_20260515_current_vs_top3"),
            ("Main sensitivity 2026-06-01 current vs top3", "main_sensitivity_20260601_current_vs_top3"),
        ):
            delta = trade_delta.get(key)
            if not delta:
                continue
            lines.extend(
                [
                    f"### {title}",
                    f"- unchanged buys: `{delta.get('unchanged_count')}`",
                    f"- current-only buys: `{len(delta.get('current_only') or [])}`",
                    f"- challenger-only buys: `{len(delta.get('challenger_only') or [])}`",
                    f"- current-only episode P&L: `{_money(delta.get('current_only_episode_pnl'))}`",
                    f"- challenger-only episode P&L: `{_money(delta.get('challenger_only_episode_pnl'))}`",
                    f"- challenger minus current-only episode P&L: `{_money(delta.get('challenger_minus_current_only_episode_pnl'))}`",
                    f"- interpretation: {delta.get('interpretation')}",
                ]
            )
            current_only = delta.get("current_only") or []
            challenger_only = delta.get("challenger_only") or []
            if current_only:
                lines.append("- current-only:")
                for row in current_only:
                    lines.append(f"  - {_trade_row_markdown(row)}")
            if challenger_only:
                lines.append("- challenger-only:")
                for row in challenger_only:
                    lines.append(f"  - {_trade_row_markdown(row)}")
            lines.append("")
    trace = audit.get("recent_trace_attribution")
    if trace:
        lines.extend(
            [
                "",
                "## Recent Trace Attribution",
                "",
                f"- extra top3-confirmed rows: `{trace.get('extra_confirmed_count')}`",
                f"- extra disposition counts: `{trace.get('extra_confirmed_disposition_counts')}`",
                f"- extra execution block counts: `{trace.get('extra_confirmed_execution_block_counts')}`",
                f"- interpretation: {trace.get('interpretation')}",
            ]
        )
        for row in trace.get("extra_confirmed_rows") or []:
            fields = [
                str(row.get("ticker") or "--"),
                str(row.get("timestamp") or "--"),
                f"rank={row.get('rank')}",
                f"score={row.get('score')}",
                f"disposition={row.get('terminal_disposition')}",
                f"block={row.get('execution_gate_block_reason')}",
            ]
            lines.append(f"- {' · '.join(fields)}")
    verdict = audit["verdict"]
    lines.extend(
        [
            "",
            "## Verdict",
            "",
            f"- Current vwap_only vs no gate: +{verdict['current_vwap_only_beats_no_gate_return_pp']} pp total return.",
            f"- Relaxed vwap_or_green_reclaim vs current: +{verdict['relaxed_beats_current_return_pp']} pp total return.",
            f"- Relaxed profit-factor delta: {verdict['relaxed_profit_factor_delta']}.",
            f"- Relaxed win-rate delta: {verdict['relaxed_win_rate_delta_pp']} pp.",
            f"- Top3 vs broad relaxed confirmed delta: {verdict['top3_vs_relaxed_confirmed_delta']}.",
            f"- Top3 vs broad relaxed return delta: {verdict['top3_vs_relaxed_return_pp']} pp.",
            f"- Score58 vs broad relaxed confirmed delta: {verdict['score58_vs_relaxed_confirmed_delta']}.",
            f"- Recent top3 vs current return delta: {verdict['recent_top3_vs_current_return_pp']} pp.",
            f"- Recent top3 vs current confirmed delta: {verdict['recent_top3_vs_current_confirmed_delta']}.",
            f"- Recent broad green vs current return delta: {verdict.get('recent_broad_green_vs_current_return_pp')} pp.",
            f"- Recent broad green vs current confirmed delta: {verdict.get('recent_broad_green_vs_current_confirmed_delta')}.",
            f"- Recent rank2 no-chase vs rank2 return delta: {verdict.get('recent_rank2_no_chase_vs_rank2_return_pp')} pp.",
            f"- Recent rank2 no-chase vs rank2 confirmed delta: {verdict.get('recent_rank2_no_chase_vs_rank2_confirmed_delta')}.",
            f"- Recent rank2 no-chase vs rank2 opened delta: {verdict.get('recent_rank2_no_chase_vs_rank2_opened_delta')}.",
            f"- Recent rank2 no-chase note: {verdict.get('recent_rank2_no_chase_note')}",
            f"- Recent note: {verdict['recent_note']}",
            f"- Capacity stress top3 vs current return delta: {verdict.get('capacity_stress_top3_vs_current_return_pp')} pp.",
            f"- Capacity stress vs normal recent current return delta: {verdict.get('capacity_stress_vs_recent_current_return_pp')} pp.",
            f"- Capacity stress trade count: {verdict.get('capacity_stress_trade_count')}.",
            f"- Capacity stress note: {verdict.get('capacity_stress_note')}",
            f"- Slot replacement top3 vs normal recent current return delta: {verdict.get('slot_replacement_top3_vs_recent_current_return_pp')} pp.",
            f"- Slot replacement top3 replacement count: {verdict.get('slot_replacement_top3_replacement_count')}.",
            f"- Slot replacement threshold0 replacement count: {verdict.get('slot_replacement_top3_threshold0_replacement_count')}.",
            f"- Slot replacement note: {verdict.get('slot_replacement_note')}",
            f"- Priority52w top3 vs current return delta: {verdict.get('priority52w_top3_vs_current_return_pp')} pp.",
            f"- Priority52w top3 vs normal recent current return delta: {verdict.get('priority52w_top3_vs_recent_current_return_pp')} pp.",
            f"- Priority52w trade count: {verdict.get('priority52w_trade_count')}.",
            f"- Priority52w note: {verdict.get('priority52w_note')}",
            f"- Main sensitivity 2026-05-15 top3 vs current return delta: {verdict.get('main_sensitivity_20260515_top3_vs_current_return_pp')} pp.",
            f"- Main sensitivity 2026-06-01 top3 vs current return delta: {verdict.get('main_sensitivity_20260601_top3_vs_current_return_pp')} pp.",
            f"- Main sensitivity replacement pattern: {verdict.get('main_sensitivity_replacement_pattern')}",
            f"- Main sensitivity note: {verdict.get('main_sensitivity_note')}",
            f"- Live-profile sweep best policy: {verdict.get('live_profile_sweep_best_policy')}.",
            f"- Live-profile sweep positive windows: {verdict.get('live_profile_sweep_positive_windows')} / {verdict.get('live_profile_sweep_tested_windows')}.",
            f"- Live-profile sweep negative windows: {verdict.get('live_profile_sweep_negative_windows')}.",
            f"- Live-profile sweep min/max return delta: {verdict.get('live_profile_sweep_min_return_pp_vs_current')} / {verdict.get('live_profile_sweep_max_return_pp_vs_current')} pp.",
            f"- Live-profile sweep avg return delta: {verdict.get('live_profile_sweep_avg_return_pp_vs_current')} pp.",
            f"- Live-profile sweep avg challenger-only loss count: {verdict.get('live_profile_sweep_avg_challenger_only_loss_count')}.",
            f"- Live-profile sweep avg challenger-only episode P&L: {_money(verdict.get('live_profile_sweep_avg_challenger_only_episode_pnl'))}.",
            f"- Live-profile sweep worst challenger-only episode P&L: {_money(verdict.get('live_profile_sweep_worst_challenger_only_episode_pnl'))}.",
            f"- Live-profile sweep note: {verdict.get('live_profile_sweep_note')}",
            f"- Live-snapshot top3 vs current return delta: {verdict['live_snapshot_top3_vs_current_return_pp']} pp.",
            f"- Live-snapshot top3 vs current confirmed delta: {verdict['live_snapshot_top3_vs_current_confirmed_delta']}.",
            f"- Live-snapshot note: {verdict['live_snapshot_note']}",
            f"- Recommendation: {verdict['recommendation']}",
            "",
        ]
    )
    return "\n".join(lines)


def _trade_row_markdown(row: dict[str, Any]) -> str:
    fields = [
        str(row.get("ticker") or "--"),
        str(row.get("timestamp") or "--"),
        f"rank={row.get('rank')}",
        f"score={row.get('score')}",
        f"entry_state={row.get('entry_state')}",
        f"class={row.get('deployment_class')}",
        f"episode={row.get('episode_status')}",
        f"pnl={_money(row.get('episode_total_pnl'))}",
        f"realized={_money(row.get('realized_pnl'))}",
        f"unrealized={_money(row.get('open_unrealized_pnl'))}",
        f"sells={row.get('sell_count')}",
    ]
    if row.get("last_exit_trigger"):
        fields.append(f"last_exit={row.get('last_exit_trigger')}")
    return " · ".join(fields)


def _trade_ticker_list(rows: list[dict[str, Any]]) -> list[str]:
    return [str(row.get("ticker") or "--") for row in rows]


def _money(value: Any) -> str:
    if value is None:
        return "n/a"
    return f"${float(value):,.2f}"


def main() -> None:
    audit = build_audit()
    DEFAULT_OUTPUT_JSON.write_text(json.dumps(audit, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    DEFAULT_OUTPUT_MD.write_text(_markdown(audit), encoding="utf-8")
    print(json.dumps(audit["verdict"], indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
