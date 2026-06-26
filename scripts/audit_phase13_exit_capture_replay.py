from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import median
from typing import Any


DEFAULT_REPORT = Path(
    "runtime/shadow_live/phase13_current_cluster_backfill_20260501_20260612_refreshed/"
    "artifact_shadow_replay_core15_ext15_default_gate/phase13_artifact_shadow_replay_report.json"
)
WINNER_FLOOR_PROFILE = {
    "name": "winner_floor_guard_v2_floor2pct",
    "activation_return": 0.12,
    "floor_return": 0.02,
    "size_pct": 0.5,
    "fill_semantics": "current_snapshot_bid_or_mark",
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit Phase13 replay exits versus observed in-hold peaks.")
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument("--json-out", default="runtime/exit_capture_audit/phase13_exit_capture_audit.json")
    parser.add_argument("--md-out", default="runtime/exit_capture_audit/phase13_exit_capture_audit.md")
    args = parser.parse_args()

    report_path = Path(args.report).expanduser().resolve()
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    audit = build_exit_capture_audit(payload, source_report=str(report_path))
    write_json(audit, Path(args.json_out))
    write_markdown(audit, Path(args.md_out))


def build_exit_capture_audit(payload: dict[str, Any], *, source_report: str | None = None) -> dict[str, Any]:
    trades = payload.get("trades") if isinstance(payload, dict) else None
    reviews = payload.get("exit_engine_open_position_reviews") if isinstance(payload, dict) else None
    if not isinstance(trades, list) or not isinstance(reviews, list):
        return {
            "available": False,
            "source_report": source_report,
            "reason": "missing_trades_or_exit_reviews",
            "rows": [],
        }

    reviews_by_position = _reviews_by_position(reviews)
    rows: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    sell_rows = [row for row in trades if isinstance(row, dict) and str(row.get("side") or "").upper() == "SELL"]
    for trade in sell_rows:
        row = _audit_trade_exit(trade, reviews_by_position)
        if row.get("available"):
            rows.append(row)
        else:
            missing.append(row)

    captures = [float(row["exit_capture_ratio"]) for row in rows]
    triggers = sorted({str(row.get("exit_trigger") or "unknown") for row in rows})
    profit_trim_runner_audit = _profit_trim_runner_audit(trades, rows)
    hard_stop_review = _hard_stop_review(rows)
    hard_stop_failure_audit = _hard_stop_failure_audit(trades, rows)
    hard_stop_challenger_audit = _hard_stop_challenger_audit(
        trades,
        reviews_by_position,
        hard_stop_failure_audit.get("rows") or [],
    )
    return {
        "available": True,
        "source_report": source_report,
        "sell_event_count": len(sell_rows),
        "trim_event_count": sum(1 for row in sell_rows if str(row.get("exit_decision") or "").lower() == "trim"),
        "closed_position_count": sum(1 for row in sell_rows if str(row.get("exit_decision") or "").lower() == "sell"),
        "audited_event_count": len(rows),
        "missing_event_count": len(missing),
        "coverage_rate": round(len(rows) / len(sell_rows), 6) if sell_rows else 0.0,
        "summary": _capture_summary(captures),
        "by_trigger": {trigger: _capture_summary([float(row["exit_capture_ratio"]) for row in rows if str(row.get("exit_trigger") or "unknown") == trigger]) for trigger in triggers},
        "capture_buckets": _capture_buckets(captures),
        "profit_trim_runner_audit": profit_trim_runner_audit,
        "hard_stop_review": hard_stop_review,
        "hard_stop_failure_audit": hard_stop_failure_audit,
        "hard_stop_challenger_audit": hard_stop_challenger_audit,
        "rows": rows,
        "missing_rows": missing,
        "interpretation": _interpret(
            captures,
            missing_count=len(missing),
            total=len(sell_rows),
            profit_trim_runner_audit=profit_trim_runner_audit,
            hard_stop_review=hard_stop_review,
        ),
    }


def _reviews_by_position(reviews: list[Any]) -> dict[tuple[str, str], list[dict[str, Any]]]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for review in reviews:
        if not isinstance(review, dict):
            continue
        ticker = str(review.get("ticker") or "").upper()
        entry_date = str(review.get("entry_date") or "")
        if ticker and entry_date:
            grouped[(ticker, entry_date)].append(review)
    return dict(grouped)


def _audit_trade_exit(
    trade: dict[str, Any],
    reviews_by_position: dict[tuple[str, str], list[dict[str, Any]]],
) -> dict[str, Any]:
    ticker = str(trade.get("ticker") or "").upper()
    entry_date = str(trade.get("entry_date") or "")
    exit_price = _float_or_none(trade.get("simulated_fill_price") or trade.get("exit_price"))
    reviews = reviews_by_position.get((ticker, entry_date), [])
    review = reviews[-1] if reviews else None
    evidence = review.get("evidence") if isinstance(review, dict) else None
    peak = _float_or_none((evidence or {}).get("peak_price")) if isinstance(evidence, dict) else None
    if exit_price is None or peak in (None, 0):
        return {
            "available": False,
            "ticker": ticker,
            "entry_date": entry_date,
            "exit_date": trade.get("exit_date"),
            "exit_trigger": trade.get("exit_trigger"),
            "reason": "missing_exit_price_or_peak_price",
        }
    capture = exit_price / float(peak)
    return {
        "available": True,
        "ticker": ticker,
        "entry_date": entry_date,
        "exit_date": trade.get("exit_date"),
        "exit_trigger": trade.get("exit_trigger") or "unknown",
        "exit_decision": trade.get("exit_decision"),
        "exit_price": round(exit_price, 6),
        "max_price_during_hold": round(float(peak), 6),
        "exit_capture_ratio": round(capture, 6),
        "exit_giveback_from_peak": round(1.0 - capture, 6),
        "realized_return": trade.get("realized_return"),
        "realized_pnl": trade.get("realized_pnl"),
        "entry_price": trade.get("entry_fill_price") or trade.get("entry_price"),
        "quantity": trade.get("quantity"),
        "exit_size_pct": trade.get("exit_size_pct"),
        "paper_trade_id": trade.get("paper_trade_id"),
        "source": "replay_exit_review_last_match",
        "matched_entry_trade_id": trade.get("matched_entry_trade_id"),
        "holding_days": (evidence or {}).get("holding_days") if isinstance(evidence, dict) else None,
        "peak_return_during_hold": (evidence or {}).get("peak_return") if isinstance(evidence, dict) else None,
        "max_favorable_excursion": (evidence or {}).get("max_favorable_excursion") if isinstance(evidence, dict) else None,
        "max_adverse_excursion": (evidence or {}).get("max_adverse_excursion") if isinstance(evidence, dict) else None,
        "initial_stop": (evidence or {}).get("initial_stop") if isinstance(evidence, dict) else None,
        "price_path_points": review.get("price_path_points") if isinstance(review, dict) else None,
    }


def _profit_trim_runner_audit(trades: list[Any], audited_rows: list[dict[str, Any]]) -> dict[str, Any]:
    buy_by_id = {
        str(row.get("paper_trade_id")): row
        for row in trades
        if isinstance(row, dict)
        and str(row.get("side") or "").upper() == "BUY"
        and row.get("paper_trade_id")
    }
    exits_by_entry: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in trades:
        if not isinstance(row, dict) or str(row.get("side") or "").upper() != "SELL":
            continue
        entry_id = str(row.get("matched_entry_trade_id") or "")
        if entry_id:
            exits_by_entry[entry_id].append(row)
    for rows in exits_by_entry.values():
        rows.sort(key=lambda row: str(row.get("timestamp") or row.get("exit_date") or ""))

    audited_by_trade_id = {
        str(row.get("paper_trade_id")): row
        for row in audited_rows
        if row.get("paper_trade_id")
    }
    trim_rows: list[dict[str, Any]] = []
    semantic_warning_count = 0
    for trade in trades:
        if not isinstance(trade, dict) or str(trade.get("side") or "").upper() != "SELL":
            continue
        exit_size_pct = _float_or_none(trade.get("exit_size_pct"))
        is_trim = str(trade.get("exit_decision") or "").lower() == "trim" or (
            exit_size_pct is not None and 0 < exit_size_pct < 1
        )
        if not is_trim:
            continue

        entry_id = str(trade.get("matched_entry_trade_id") or "")
        entry = buy_by_id.get(entry_id, {})
        entry_quantity = _int_or_none(entry.get("quantity"))
        recorded_sell_quantity = _int_or_none(trade.get("quantity"))
        expected_sell_quantity = _expected_exit_quantity(entry_quantity, exit_size_pct)
        residual_quantity = (
            max(0, entry_quantity - expected_sell_quantity)
            if entry_quantity is not None and expected_sell_quantity is not None
            else None
        )
        quantity_matches_expected = (
            recorded_sell_quantity == expected_sell_quantity
            if recorded_sell_quantity is not None and expected_sell_quantity is not None
            else None
        )
        semantics_warning = bool(
            quantity_matches_expected is False
            and entry_quantity is not None
            and recorded_sell_quantity == entry_quantity
            and expected_sell_quantity is not None
            and expected_sell_quantity < entry_quantity
        )
        if semantics_warning:
            semantic_warning_count += 1

        final_exit = _final_exit_after_trade(exits_by_entry.get(entry_id, []), trade)
        audited = audited_by_trade_id.get(str(trade.get("paper_trade_id") or ""), {})
        trim_rows.append(
            {
                "ticker": str(trade.get("ticker") or "").upper(),
                "entry_date": trade.get("entry_date"),
                "trim_date": trade.get("exit_date"),
                "exit_trigger": trade.get("exit_trigger"),
                "entry_trade_id": entry_id or None,
                "trim_trade_id": trade.get("paper_trade_id"),
                "entry_quantity": entry_quantity,
                "exit_size_pct": exit_size_pct,
                "expected_trim_quantity": expected_sell_quantity,
                "recorded_sell_quantity": recorded_sell_quantity,
                "quantity_matches_expected": quantity_matches_expected,
                "ledger_semantics_warning": semantics_warning,
                "residual_quantity_after_expected_trim": residual_quantity,
                "residual_pct_after_expected_trim": (
                    round(residual_quantity / entry_quantity, 6)
                    if residual_quantity is not None and entry_quantity
                    else None
                ),
                "trim_price": _float_or_none(trade.get("simulated_fill_price") or trade.get("exit_price")),
                "trim_realized_return": trade.get("realized_return"),
                "trim_capture_ratio": audited.get("exit_capture_ratio"),
                "trim_peak_return_during_hold": audited.get("peak_return_during_hold"),
                "final_exit_after_trim": _compact_final_exit(final_exit),
            }
        )

    residual_values = [
        float(row["residual_pct_after_expected_trim"])
        for row in trim_rows
        if row.get("residual_pct_after_expected_trim") is not None
    ]
    trim_capture_values = [
        float(row["trim_capture_ratio"])
        for row in trim_rows
        if row.get("trim_capture_ratio") is not None
    ]
    return {
        "trim_count": len(trim_rows),
        "ledger_semantics_warning_count": semantic_warning_count,
        "ledger_semantics_warning": (
            "Some replay trim rows record SELL quantity/PnL like a full-position exit despite exit_size_pct < 1. "
            "Use expected_trim_quantity/residual_pct for sizing diagnosis on older artifacts."
            if semantic_warning_count
            else None
        ),
        "summary": {
            "residual_pct_after_expected_trim": _capture_summary(residual_values),
            "trim_capture_ratio": _capture_summary(trim_capture_values),
            "final_exit_after_trim_count": sum(1 for row in trim_rows if row.get("final_exit_after_trim")),
        },
        "rows": trim_rows,
    }


def _hard_stop_review(audited_rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [
        row
        for row in audited_rows
        if str(row.get("exit_trigger") or "").lower() == "hard_stop"
    ]
    captures = [float(row["exit_capture_ratio"]) for row in rows if row.get("exit_capture_ratio") is not None]
    realized = [_float_or_none(row.get("realized_return")) for row in rows]
    realized_values = [value for value in realized if value is not None]
    worst = sorted(rows, key=lambda row: float(row.get("exit_capture_ratio") or 999))[:10]
    return {
        "count": len(rows),
        "capture_summary": _capture_summary(captures),
        "realized_return_summary": _capture_summary(realized_values),
        "worst_rows": [
            {
                "ticker": row.get("ticker"),
                "entry_date": row.get("entry_date"),
                "exit_date": row.get("exit_date"),
                "exit_capture_ratio": row.get("exit_capture_ratio"),
                "exit_giveback_from_peak": row.get("exit_giveback_from_peak"),
                "realized_return": row.get("realized_return"),
                "peak_return_during_hold": row.get("peak_return_during_hold"),
                "max_adverse_excursion": row.get("max_adverse_excursion"),
                "holding_days": row.get("holding_days"),
                "entry_price": row.get("entry_price"),
                "exit_price": row.get("exit_price"),
                "max_price_during_hold": row.get("max_price_during_hold"),
            }
            for row in worst
        ],
        "interpretation": _interpret_hard_stop(captures, realized_values),
    }


def _hard_stop_failure_audit(trades: list[Any], audited_rows: list[dict[str, Any]]) -> dict[str, Any]:
    buy_by_id = {
        str(row.get("paper_trade_id")): row
        for row in trades
        if isinstance(row, dict)
        and str(row.get("side") or "").upper() == "BUY"
        and row.get("paper_trade_id")
    }
    hard_rows = [
        row
        for row in audited_rows
        if str(row.get("exit_trigger") or "").lower() == "hard_stop"
    ]
    rows: list[dict[str, Any]] = []
    for row in hard_rows:
        entry = buy_by_id.get(str(row.get("matched_entry_trade_id") or ""), {})
        entry_price = _float_or_none(row.get("entry_price") or entry.get("simulated_fill_price") or entry.get("entry_price"))
        stop_price = _float_or_none(entry.get("stop_price") or row.get("initial_stop"))
        peak_return = _float_or_none(row.get("peak_return_during_hold"))
        realized_return = _float_or_none(row.get("realized_return"))
        holding_days = _int_or_none(row.get("holding_days"))
        failure_type = _hard_stop_failure_type(
            peak_return=peak_return,
            realized_return=realized_return,
            holding_days=holding_days,
        )
        rows.append(
            {
                "ticker": row.get("ticker"),
                "entry_date": row.get("entry_date"),
                "exit_date": row.get("exit_date"),
                "failure_type": failure_type,
                "entry_rank": entry.get("rank") or entry.get("rank_overall"),
                "entry_score": entry.get("score") or entry.get("short_horizon_score"),
                "universe_tier": entry.get("universe_tier"),
                "deployment_class": entry.get("deployment_class"),
                "execution_tier": entry.get("execution_tier"),
                "daily_selected": entry.get("daily_selected"),
                "candidate_window_age_days": entry.get("candidate_window_age_days"),
                "candidate_window_tier": entry.get("candidate_window_tier"),
                "setup_maturity_label": entry.get("setup_maturity_label"),
                "setup_maturity_stage": entry.get("setup_maturity_stage"),
                "entry_state": entry.get("entry_state"),
                "entry_price": entry_price,
                "stop_price": stop_price,
                "initial_stop_distance_pct": (
                    round(stop_price / entry_price - 1.0, 6)
                    if entry_price not in (None, 0) and stop_price is not None
                    else None
                ),
                "peak_return_during_hold": peak_return,
                "realized_return": realized_return,
                "realized_pnl": row.get("realized_pnl"),
                "quantity": row.get("quantity") or entry.get("quantity"),
                "max_adverse_excursion": row.get("max_adverse_excursion"),
                "exit_capture_ratio": row.get("exit_capture_ratio"),
                "exit_giveback_from_peak": row.get("exit_giveback_from_peak"),
                "holding_days": holding_days,
                "holding_bucket": _holding_bucket(holding_days),
                "matched_entry_trade_id": row.get("matched_entry_trade_id"),
            }
        )

    return {
        "count": len(rows),
        "by_failure_type": _count_by(rows, "failure_type"),
        "by_universe_tier": _count_by(rows, "universe_tier"),
        "by_deployment_class": _count_by(rows, "deployment_class"),
        "by_holding_bucket": _count_by(rows, "holding_bucket"),
        "entry_score_summary": _capture_summary([
            float(value)
            for value in (_float_or_none(row.get("entry_score")) for row in rows)
            if value is not None
        ]),
        "initial_stop_distance_summary": _capture_summary([
            abs(float(value))
            for value in (_float_or_none(row.get("initial_stop_distance_pct")) for row in rows)
            if value is not None
        ]),
        "peak_return_summary": _capture_summary([
            float(value)
            for value in (_float_or_none(row.get("peak_return_during_hold")) for row in rows)
            if value is not None
        ]),
        "rows": sorted(
            rows,
            key=lambda row: (
                _failure_priority(str(row.get("failure_type") or "")),
                float(row.get("realized_return") or 0),
            ),
        ),
        "interpretation": _interpret_hard_stop_failure(rows),
    }


def _hard_stop_challenger_audit(
    trades: list[Any],
    reviews_by_position: dict[tuple[str, str], list[dict[str, Any]]],
    hard_stop_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    entry_rows = [_entry_guard_evaluation(row) for row in hard_stop_rows]
    winner_rows = [_winner_protection_evaluation(row) for row in hard_stop_rows]
    all_buy_audit = _entry_guard_all_buy_audit(trades)
    winner_path_replay = _winner_protection_path_replay(hard_stop_rows, reviews_by_position)
    winner_profile = winner_path_replay["profile"]
    winner_all_buy_audit = _winner_floor_all_buy_audit(trades, reviews_by_position)
    hard_stop_return_impact = winner_profile["estimated_return_improvement_if_50pct_trim_sum"]
    hard_stop_pnl_impact = winner_profile["estimated_pnl_impact_if_50pct_trim_sum"]
    return {
        "mode": "diagnostic_only",
        "entry_failure_guard": {
            "rule": "entry_score < 85 OR abs(initial_stop_distance_pct) > 0.12",
            "uses_future_path": False,
            "evaluated_hard_stop_count": len(entry_rows),
            "divergence_count": sum(1 for row in entry_rows if row["divergence"]),
            "coverage_by_failure_type": _challenger_coverage_by_failure_type(entry_rows),
            "all_buy_false_positive_audit": all_buy_audit,
            "rows": entry_rows,
            "interpretation": _interpret_entry_guard_challenger(entry_rows, all_buy_audit),
        },
        "winner_protection": {
            "profile": dict(WINNER_FLOOR_PROFILE),
            "rule": "after observed peak_return >= 12%, record 50% protective trim challenger if return falls to 3%",
            "uses_future_path": False,
            "path_aware": True,
            "evaluated_hard_stop_count": len(winner_rows),
            "hard_stop_avoided_count": winner_profile["hard_stop_avoided_count"],
            "divergence_count": winner_profile["hard_stop_avoided_count"],
            "estimated_loss_avoided_return_sum": round(sum(float(row.get("estimated_loss_avoided_return") or 0) for row in winner_rows), 6),
            "hard_stop_return_improvement_if_50pct_trim_sum": hard_stop_return_impact,
            "hard_stop_pnl_impact_if_50pct_trim": hard_stop_pnl_impact,
            "false_early_trim_count": winner_all_buy_audit["false_early_trim_count"],
            "affected_winners_later_continued_higher_count": winner_all_buy_audit["affected_winners_later_continued_higher_count"],
            "net_return_impact_if_50pct_trim_sum": round(
                hard_stop_return_impact + winner_all_buy_audit["false_trim_return_impact_if_50pct_trim_sum"],
                6,
            ),
            "total_pnl_impact_if_50pct_trim": round(
                hard_stop_pnl_impact + winner_all_buy_audit["false_trim_pnl_impact_if_50pct_trim"],
                6,
            ),
            "coverage_by_failure_type": _challenger_coverage_by_failure_type(winner_rows),
            "path_replay": winner_path_replay,
            "all_buy_false_trim_audit": winner_all_buy_audit,
            "rows": winner_profile["rows"],
            "interpretation": _interpret_winner_protection_challenger(winner_rows, winner_path_replay),
        },
    }


def _entry_guard_evaluation(row: dict[str, Any]) -> dict[str, Any]:
    score = _float_or_none(row.get("entry_score"))
    stop_distance = _float_or_none(row.get("initial_stop_distance_pct"))
    stop_distance_abs = abs(stop_distance) if stop_distance is not None else None
    reasons = []
    if score is not None and score < 85:
        reasons.append("entry_score_below_85")
    if stop_distance_abs is not None and stop_distance_abs > 0.12:
        reasons.append("initial_stop_distance_above_12pct")
    divergence = bool(reasons)
    return {
        "ticker": row.get("ticker"),
        "entry_date": row.get("entry_date"),
        "failure_type": row.get("failure_type"),
        "exit_if_original": "hard_stop",
        "exit_if_challenger": "no_entry" if divergence else "same_as_original",
        "divergence": divergence,
        "divergence_reason": " + ".join(reasons) if reasons else None,
        "entry_score": score,
        "initial_stop_distance_pct": stop_distance,
        "universe_tier": row.get("universe_tier"),
        "deployment_class": row.get("deployment_class"),
        "realized_return": row.get("realized_return"),
    }


def _entry_guard_all_buy_audit(trades: list[Any]) -> dict[str, Any]:
    sells_by_entry: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for trade in trades:
        if not isinstance(trade, dict) or str(trade.get("side") or "").upper() != "SELL":
            continue
        entry_id = str(trade.get("matched_entry_trade_id") or "")
        if entry_id:
            sells_by_entry[entry_id].append(trade)
    rows: list[dict[str, Any]] = []
    for trade in trades:
        if not isinstance(trade, dict) or str(trade.get("side") or "").upper() != "BUY":
            continue
        entry_id = str(trade.get("paper_trade_id") or "")
        eval_row = _entry_guard_evaluation(
            {
                "ticker": trade.get("ticker"),
                "entry_date": trade.get("entry_date"),
                "entry_score": trade.get("score") or trade.get("short_horizon_score"),
                "initial_stop_distance_pct": _entry_stop_distance_pct(trade),
                "universe_tier": trade.get("universe_tier"),
                "deployment_class": trade.get("deployment_class"),
                "failure_type": "all_buy",
            }
        )
        exits = sells_by_entry.get(entry_id, [])
        has_hard_stop = any(str(row.get("exit_trigger") or "").lower() == "hard_stop" for row in exits)
        realized_returns = [
            value
            for value in (_float_or_none(row.get("realized_return")) for row in exits)
            if value is not None
        ]
        realized_pnls = [
            value
            for value in (_float_or_none(row.get("realized_pnl")) for row in exits)
            if value is not None
        ]
        best_exit_return = max(realized_returns) if realized_returns else None
        final_exit_return = realized_returns[-1] if realized_returns else None
        row = {
            **eval_row,
            "entry_trade_id": entry_id or None,
            "has_exit": bool(exits),
            "has_hard_stop": has_hard_stop,
            "exit_count": len(exits),
            "best_exit_return": best_exit_return,
            "final_exit_return": final_exit_return,
            "total_realized_pnl": round(sum(realized_pnls), 6) if realized_pnls else None,
            "potential_false_positive": bool(eval_row["divergence"] and not has_hard_stop),
            "blocked_positive_exit": bool(eval_row["divergence"] and best_exit_return is not None and best_exit_return > 0),
        }
        rows.append(row)
    blocked = [row for row in rows if row.get("divergence")]
    return {
        "evaluated_buy_count": len(rows),
        "would_block_count": len(blocked),
        "would_block_rate": round(len(blocked) / len(rows), 6) if rows else 0.0,
        "blocked_hard_stop_count": sum(1 for row in blocked if row.get("has_hard_stop")),
        "potential_false_positive_count": sum(1 for row in blocked if row.get("potential_false_positive")),
        "blocked_positive_exit_count": sum(1 for row in blocked if row.get("blocked_positive_exit")),
        "rows": rows,
    }


def _entry_stop_distance_pct(trade: dict[str, Any]) -> float | None:
    entry_price = _float_or_none(trade.get("simulated_fill_price") or trade.get("entry_price"))
    stop_price = _float_or_none(trade.get("stop_price"))
    if entry_price in (None, 0) or stop_price is None:
        return None
    return round(stop_price / entry_price - 1.0, 6)


def _winner_protection_evaluation(row: dict[str, Any]) -> dict[str, Any]:
    peak_return = _float_or_none(row.get("peak_return_during_hold"))
    realized_return = _float_or_none(row.get("realized_return"))
    divergence = bool(
        peak_return is not None
        and peak_return >= float(WINNER_FLOOR_PROFILE["activation_return"])
        and realized_return is not None
        and realized_return < 0
    )
    estimated_loss_avoided = -realized_return if divergence and realized_return is not None else 0.0
    return {
        "ticker": row.get("ticker"),
        "entry_date": row.get("entry_date"),
        "failure_type": row.get("failure_type"),
        "exit_if_original": "hard_stop",
        "exit_if_challenger": "breakeven_or_profit_floor" if divergence else "same_as_original",
        "divergence": divergence,
        "divergence_reason": "peak_return_ge_12pct_then_negative_hard_stop" if divergence else None,
        "peak_return_during_hold": peak_return,
        "realized_return": realized_return,
        "estimated_loss_avoided_return": round(estimated_loss_avoided, 6),
        "holding_days": row.get("holding_days"),
    }


def _winner_protection_path_replay(
    hard_stop_rows: list[dict[str, Any]],
    reviews_by_position: dict[tuple[str, str], list[dict[str, Any]]],
) -> dict[str, Any]:
    rows = [
        _winner_floor_path_case(
            row,
            reviews_by_position,
            activation_return=float(WINNER_FLOOR_PROFILE["activation_return"]),
            floor_return=float(WINNER_FLOOR_PROFILE["floor_return"]),
            size_pct=float(WINNER_FLOOR_PROFILE["size_pct"]),
            profile=str(WINNER_FLOOR_PROFILE["name"]),
        )
        for row in hard_stop_rows
    ]
    return {
        "profile": _winner_floor_summary(rows),
    }


def _winner_floor_path_case(
    row: dict[str, Any],
    reviews_by_position: dict[tuple[str, str], list[dict[str, Any]]],
    *,
    activation_return: float,
    floor_return: float,
    size_pct: float,
    profile: str,
) -> dict[str, Any]:
    ticker = str(row.get("ticker") or "").upper()
    entry_date = str(row.get("entry_date") or "")
    reviews = sorted(
        reviews_by_position.get((ticker, entry_date), []),
        key=lambda review: int(review.get("price_path_points") or 0),
    )
    original_return = _float_or_none(row.get("realized_return"))
    activated_at = None
    trigger = None
    for review in reviews:
        evidence = review.get("evidence") if isinstance(review, dict) else {}
        if not isinstance(evidence, dict):
            evidence = {}
        peak_return = _float_or_none(evidence.get("peak_return"))
        current_return = _float_or_none(evidence.get("current_return"))
        if activated_at is None and peak_return is not None and peak_return >= activation_return:
            activated_at = {
                "price_path_points": review.get("price_path_points"),
                "current_price": review.get("current_price"),
                "current_return": current_return,
                "peak_return": peak_return,
            }
        if activated_at is not None and current_return is not None and current_return <= floor_return:
            trigger = {
                "price_path_points": review.get("price_path_points"),
                "current_price": review.get("current_price"),
                "challenger_return": round(current_return, 6),
                "peak_return": peak_return,
                "original_trigger": review.get("trigger"),
            }
            break
    challenger_return = _float_or_none(trigger.get("challenger_return")) if trigger else original_return
    improvement = (
        round(challenger_return - original_return, 6)
        if challenger_return is not None and original_return is not None
        else None
    )
    divergence = bool(trigger and improvement is not None and improvement > 0)
    return_impact = round(improvement * size_pct, 6) if divergence and improvement is not None else 0.0
    entry_notional = _entry_notional(row)
    pnl_impact = round(entry_notional * return_impact, 6) if entry_notional is not None else None
    return {
        "ticker": ticker,
        "entry_date": entry_date,
        "profile": profile,
        "exit_if_original": "hard_stop",
        "exit_if_challenger": profile if divergence else "same_as_original",
        "divergence": divergence,
        "divergence_reason": (
            f"peak_return_ge_{activation_return:.0%}_then_floor_{floor_return:.0%}_hit"
            if divergence
            else None
        ),
        "activated_at": activated_at,
        "triggered_at": trigger,
        "original_return": original_return,
        "challenger_return": challenger_return,
        "estimated_return_improvement": improvement,
        "estimated_return_improvement_if_50pct_trim": return_impact,
        "estimated_pnl_impact_if_50pct_trim": pnl_impact,
        "entry_notional": entry_notional,
        "review_points": len(reviews),
    }


def _winner_floor_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    improvements = [
        float(row["estimated_return_improvement"])
        for row in rows
        if row.get("estimated_return_improvement") is not None
    ]
    divergent = [row for row in rows if row.get("divergence")]
    return {
        "evaluated_count": len(rows),
        "activated_count": sum(1 for row in rows if row.get("activated_at")),
        "hard_stop_avoided_count": len(divergent),
        "divergence_count": len(divergent),
        "estimated_return_improvement_sum": round(sum(float(row.get("estimated_return_improvement") or 0) for row in divergent), 6),
        "estimated_return_improvement_if_50pct_trim_sum": round(
            sum(float(row.get("estimated_return_improvement_if_50pct_trim") or 0) for row in divergent),
            6,
        ),
        "estimated_pnl_impact_if_50pct_trim_sum": round(
            sum(float(row.get("estimated_pnl_impact_if_50pct_trim") or 0) for row in divergent),
            6,
        ),
        "estimated_return_improvement_summary": _capture_summary(improvements),
        "rows": rows,
    }


def _winner_floor_all_buy_audit(
    trades: list[Any],
    reviews_by_position: dict[tuple[str, str], list[dict[str, Any]]],
) -> dict[str, Any]:
    sells_by_entry: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for trade in trades:
        if not isinstance(trade, dict) or str(trade.get("side") or "").upper() != "SELL":
            continue
        entry_id = str(trade.get("matched_entry_trade_id") or "")
        if entry_id:
            sells_by_entry[entry_id].append(trade)

    rows: list[dict[str, Any]] = []
    for trade in trades:
        if not isinstance(trade, dict) or str(trade.get("side") or "").upper() != "BUY":
            continue
        entry_id = str(trade.get("paper_trade_id") or "")
        ticker = str(trade.get("ticker") or "").upper()
        entry_date = str(trade.get("entry_date") or "")
        exits = sells_by_entry.get(entry_id, [])
        final_exit = exits[-1] if exits else {}
        final_return = _float_or_none(final_exit.get("realized_return"))
        has_hard_stop = any(str(row.get("exit_trigger") or "").lower() == "hard_stop" for row in exits)
        row = _winner_floor_path_case(
            {
                "ticker": ticker,
                "entry_date": entry_date,
                "realized_return": final_return,
                "entry_price": trade.get("simulated_fill_price") or trade.get("entry_price"),
                "quantity": trade.get("quantity"),
            },
            reviews_by_position,
            activation_return=float(WINNER_FLOOR_PROFILE["activation_return"]),
            floor_return=float(WINNER_FLOOR_PROFILE["floor_return"]),
            size_pct=float(WINNER_FLOOR_PROFILE["size_pct"]),
            profile=str(WINNER_FLOOR_PROFILE["name"]),
        )
        row["entry_trade_id"] = entry_id or None
        row["has_hard_stop"] = has_hard_stop
        row["exit_count"] = len(exits)
        row["potential_false_early_trim"] = bool(row.get("triggered_at") and not has_hard_stop)
        row["later_continued_higher"] = _later_continued_higher(row, reviews_by_position)
        if row.get("triggered_at") and final_return is not None and row.get("challenger_return") is not None:
            impact = (float(row["challenger_return"]) - final_return) * float(WINNER_FLOOR_PROFILE["size_pct"])
            row["net_return_impact_if_50pct_trim"] = round(impact, 6)
            entry_notional = _float_or_none(row.get("entry_notional"))
            row["net_pnl_impact_if_50pct_trim"] = round(entry_notional * impact, 6) if entry_notional is not None else None
        else:
            row["net_return_impact_if_50pct_trim"] = 0.0
            row["net_pnl_impact_if_50pct_trim"] = 0.0
        rows.append(row)

    triggered = [row for row in rows if row.get("triggered_at")]
    false_trims = [row for row in triggered if row.get("potential_false_early_trim")]
    return {
        "evaluated_buy_count": len(rows),
        "triggered_count": len(triggered),
        "false_early_trim_count": len(false_trims),
        "affected_winners_later_continued_higher_count": sum(1 for row in false_trims if row.get("later_continued_higher")),
        "net_return_impact_if_50pct_trim_sum": round(sum(float(row.get("net_return_impact_if_50pct_trim") or 0) for row in triggered), 6),
        "total_pnl_impact_if_50pct_trim": round(sum(float(row.get("net_pnl_impact_if_50pct_trim") or 0) for row in triggered), 6),
        "false_trim_return_impact_if_50pct_trim_sum": round(
            sum(float(row.get("net_return_impact_if_50pct_trim") or 0) for row in false_trims),
            6,
        ),
        "false_trim_pnl_impact_if_50pct_trim": round(
            sum(float(row.get("net_pnl_impact_if_50pct_trim") or 0) for row in false_trims),
            6,
        ),
        "rows": rows,
    }


def _later_continued_higher(
    row: dict[str, Any],
    reviews_by_position: dict[tuple[str, str], list[dict[str, Any]]],
) -> bool:
    trigger = row.get("triggered_at")
    if not isinstance(trigger, dict):
        return False
    trigger_points = _int_or_none(trigger.get("price_path_points"))
    trigger_peak = _float_or_none(trigger.get("peak_return"))
    if trigger_points is None or trigger_peak is None:
        return False
    key = (str(row.get("ticker") or "").upper(), str(row.get("entry_date") or ""))
    for review in reviews_by_position.get(key, []):
        points = _int_or_none(review.get("price_path_points"))
        evidence = review.get("evidence") if isinstance(review, dict) else {}
        peak = _float_or_none(evidence.get("peak_return")) if isinstance(evidence, dict) else None
        if points is not None and points > trigger_points and peak is not None and peak > trigger_peak:
            return True
    return False


def _entry_notional(row: dict[str, Any]) -> float | None:
    entry_price = _float_or_none(row.get("entry_price"))
    quantity = _float_or_none(row.get("quantity"))
    if entry_price is None or quantity is None:
        return None
    return round(entry_price * quantity, 6)


def _challenger_coverage_by_failure_type(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    result: dict[str, dict[str, int]] = {}
    for row in rows:
        label = str(row.get("failure_type") or "unknown")
        bucket = result.setdefault(label, {"count": 0, "divergence_count": 0})
        bucket["count"] += 1
        if row.get("divergence"):
            bucket["divergence_count"] += 1
    return dict(sorted(result.items()))


def _interpret_entry_guard_challenger(rows: list[dict[str, Any]], all_buy_audit: dict[str, Any]) -> str:
    if not rows:
        return "No hard-stop rows to evaluate."
    false_positive_count = int(all_buy_audit.get("potential_false_positive_count") or 0)
    blocked_count = int(all_buy_audit.get("would_block_count") or 0)
    if blocked_count and false_positive_count / blocked_count >= 0.4:
        return "Entry guard catches hard-stop failures but has high all-BUY false-positive risk; keep it diagnostic until replayed across full outcomes."
    divergences = [row for row in rows if row.get("divergence")]
    if len(divergences) / len(rows) >= 0.5:
        return "Entry guard catches many hard-stop failures in this replay; next step is checking false positives across all BUY rows before promotion."
    return "Entry guard catches a minority of hard-stop failures; do not promote without a broader all-BUY false-positive audit."


def _interpret_winner_protection_challenger(rows: list[dict[str, Any]], path_replay: dict[str, Any]) -> str:
    if not rows:
        return "No hard-stop rows to evaluate."
    profile = path_replay.get("profile") or {}
    if int(profile.get("hard_stop_avoided_count") or profile.get("divergence_count") or 0) > 0:
        return "Winner floor guard v1 has path-level divergence on hard-stop roundtrips; keep it diagnostic until same-pipeline replay proves net impact after false trims."
    divergences = [row for row in rows if row.get("divergence")]
    if not divergences:
        return "Winner protection does not affect these hard-stop failures."
    return "Winner protection would diverge on prior winners that later hard-stopped; replay full path before changing live exit behavior."


def _hard_stop_failure_type(
    *,
    peak_return: float | None,
    realized_return: float | None,
    holding_days: int | None,
) -> str:
    if peak_return is None:
        return "unknown_path"
    if peak_return <= 0.02:
        return "failed_without_favorable_excursion"
    if peak_return >= 0.08 and (realized_return is not None and realized_return < 0):
        return "roundtrip_from_winner"
    if holding_days is not None and holding_days <= 3 and (realized_return is not None and realized_return < -0.08):
        return "fast_entry_failure"
    return "small_pop_then_failed"


def _holding_bucket(days: int | None) -> str:
    if days is None:
        return "unknown"
    if days <= 3:
        return "0_3d"
    if days <= 7:
        return "4_7d"
    return "gt_7d"


def _count_by(rows: list[dict[str, Any]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        label = str(row.get(key) or "unknown")
        counts[label] = counts.get(label, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def _failure_priority(label: str) -> int:
    order = {
        "roundtrip_from_winner": 0,
        "fast_entry_failure": 1,
        "failed_without_favorable_excursion": 2,
        "small_pop_then_failed": 3,
    }
    return order.get(label, 9)


def _interpret_hard_stop_failure(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "No hard-stop failures to classify."
    counts = _count_by(rows, "failure_type")
    leader, leader_count = next(iter(counts.items()))
    share = leader_count / len(rows)
    if leader == "roundtrip_from_winner" and share >= 0.35:
        return "Hard-stop failures include many roundtrips from prior winners; test earlier protection or partial trim before changing entry filters."
    if leader in {"failed_without_favorable_excursion", "fast_entry_failure"} and share >= 0.35:
        return "Hard-stop failures are mostly entry failures; prioritize entry qualification and initial-stop placement over trailing width."
    return "Hard-stop failures are mixed; review row-level failure_type before promoting a single parameter change."


def _capture_summary(values: list[float]) -> dict[str, Any]:
    if not values:
        return {
            "count": 0,
            "mean": None,
            "median": None,
            "min": None,
            "max": None,
        }
    ordered = sorted(values)
    return {
        "count": len(values),
        "mean": round(sum(values) / len(values), 6),
        "median": round(float(median(ordered)), 6),
        "min": round(ordered[0], 6),
        "max": round(ordered[-1], 6),
    }


def _capture_buckets(values: list[float]) -> dict[str, int]:
    buckets = {
        "lt_0_75": 0,
        "0_75_to_0_85": 0,
        "0_85_to_0_90": 0,
        "0_90_to_0_95": 0,
        "gte_0_95": 0,
    }
    for value in values:
        if value < 0.75:
            buckets["lt_0_75"] += 1
        elif value < 0.85:
            buckets["0_75_to_0_85"] += 1
        elif value < 0.90:
            buckets["0_85_to_0_90"] += 1
        elif value < 0.95:
            buckets["0_90_to_0_95"] += 1
        else:
            buckets["gte_0_95"] += 1
    return buckets


def _interpret(
    values: list[float],
    *,
    missing_count: int,
    total: int,
    profit_trim_runner_audit: dict[str, Any] | None = None,
    hard_stop_review: dict[str, Any] | None = None,
) -> str:
    if total <= 0:
        return "No replay sell/trim events were found."
    if not values:
        return "Replay sell/trim events exist, but no peak-price matches were found."
    med = float(median(values))
    if med < 0.75:
        return "Median exit capture is below 0.75; trailing/exit timing is likely giving back too much."
    if med < 0.90:
        return "Median exit capture is 0.75-0.90; inspect trailing width before changing profit trim."
    trim_warning = bool((profit_trim_runner_audit or {}).get("ledger_semantics_warning_count"))
    hard_stop_count = int((hard_stop_review or {}).get("count") or 0)
    hard_stop_median = ((hard_stop_review or {}).get("capture_summary") or {}).get("median")
    if missing_count:
        return "Median capture is high on matched rows, but coverage is partial."
    if trim_warning:
        return "Median capture is high, but older replay trim rows have quantity/PnL semantics warnings; audit residual runner sizing before changing trailing width."
    if hard_stop_count and hard_stop_median is not None and float(hard_stop_median) < 0.90:
        return "Median capture is high overall, but hard-stop exits are the weak pocket; inspect entry failure and stop placement before widening trailing globally."
    return "Median capture is high; if buy-hold still wins, profit-trim sizing is more suspect than trailing width."


def _interpret_hard_stop(captures: list[float], realized_values: list[float]) -> str:
    if not captures:
        return "No audited hard-stop exits."
    med_capture = float(median(captures))
    mean_return = sum(realized_values) / len(realized_values) if realized_values else None
    if med_capture < 0.85:
        return "Hard-stop exits have low peak capture; this points to failed entries or loose initial-stop distance, not a trailing-width problem."
    if mean_return is not None and mean_return < 0:
        return "Hard-stop exits are losing on average but do not show extreme peak giveback."
    return "Hard-stop exits are not the main capture weakness in this replay."


def _expected_exit_quantity(open_quantity: int | None, exit_size_pct: float | None) -> int | None:
    if open_quantity is None:
        return None
    if open_quantity <= 0:
        return 0
    if exit_size_pct is None or exit_size_pct <= 0 or exit_size_pct >= 1:
        return open_quantity
    return max(1, min(open_quantity, int(open_quantity * exit_size_pct)))


def _final_exit_after_trade(exits: list[dict[str, Any]], trade: dict[str, Any]) -> dict[str, Any] | None:
    trade_id = str(trade.get("paper_trade_id") or "")
    seen_trade = False
    for exit_row in exits:
        if str(exit_row.get("paper_trade_id") or "") == trade_id:
            seen_trade = True
            continue
        if not seen_trade:
            continue
        if str(exit_row.get("exit_decision") or "").lower() == "sell":
            return exit_row
    return None


def _compact_final_exit(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "exit_date": row.get("exit_date"),
        "exit_trigger": row.get("exit_trigger"),
        "exit_price": _float_or_none(row.get("simulated_fill_price") or row.get("exit_price")),
        "realized_return": row.get("realized_return"),
        "realized_pnl": row.get("realized_pnl"),
    }


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _int_or_none(value: Any) -> int | None:
    try:
        if value is None or value == "":
            return None
        return int(float(value))
    except (TypeError, ValueError):
        return None


def write_json(payload: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


def write_markdown(payload: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Phase13 Exit Capture Audit",
        "",
        f"- Source: `{payload.get('source_report')}`",
        f"- Sell/trim events: {payload.get('sell_event_count')}",
        f"- Audited events: {payload.get('audited_event_count')}",
        f"- Coverage: {payload.get('coverage_rate')}",
        f"- Interpretation: {payload.get('interpretation')}",
        "",
        "## Summary",
        "",
        "```json",
        json.dumps(payload.get("summary") or {}, indent=2, sort_keys=True),
        "```",
        "",
        "## By Trigger",
        "",
        "```json",
        json.dumps(payload.get("by_trigger") or {}, indent=2, sort_keys=True),
        "```",
        "",
        "## Profit Trim Runner Audit",
        "",
        "```json",
        json.dumps(payload.get("profit_trim_runner_audit") or {}, indent=2, sort_keys=True),
        "```",
        "",
        "## Hard Stop Review",
        "",
        "```json",
        json.dumps(payload.get("hard_stop_review") or {}, indent=2, sort_keys=True),
        "```",
        "",
        "## Hard Stop Failure Audit",
        "",
        "```json",
        json.dumps(payload.get("hard_stop_failure_audit") or {}, indent=2, sort_keys=True),
        "```",
        "",
        "## Hard Stop Challenger Audit",
        "",
        "```json",
        json.dumps(payload.get("hard_stop_challenger_audit") or {}, indent=2, sort_keys=True),
        "```",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
