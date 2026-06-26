#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BASELINE_DIR = ROOT / "runtime" / "shadow_live" / "phase13"
DEFAULT_CHALLENGER_DIR = ROOT / "runtime" / "shadow_live" / "phase13_buyday_green_rank2_no_chase"
DEFAULT_OUTPUT_DIR = ROOT / "runtime" / "lester_engine_backtests" / "buyday_entry_relaxation_v0"
DEFAULT_OUTPUT_JSON = DEFAULT_OUTPUT_DIR / "buyday_entry_paper_challenger_comparison.json"
DEFAULT_OUTPUT_MD = DEFAULT_OUTPUT_DIR / "buyday_entry_paper_challenger_comparison.md"
ANCHOR_FILE = "buyday_entry_same_start_anchor.json"
MIN_TRADING_DAYS_REQUIRED = 5
MIN_CHALLENGER_BUYS_REQUIRED = 3
MAX_EXTRA_LOSING_EPISODES_ALLOWED = 1
MAX_WORST_EPISODE_LOSS_ALLOWED = -150.0


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows: list[dict[str, Any]] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _parse_ts(value: Any) -> datetime | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _ts_value(row: dict[str, Any]) -> datetime | None:
    for key in ("timestamp", "decision_timestamp", "event_time", "run_id", "entry_timestamp"):
        parsed = _parse_ts(row.get(key))
        if parsed is not None:
            return parsed
    return None


def _iso(ts: datetime | None) -> str | None:
    return ts.astimezone(timezone.utc).isoformat() if ts else None


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _round(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(float(value), digits)


def _relative(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _blocker_summary(report: dict[str, Any]) -> dict[str, Any]:
    attribution = report.get("blocker_attribution") if isinstance(report, dict) else None
    attribution = attribution if isinstance(attribution, dict) else {}
    rows = attribution.get("rows") if isinstance(attribution.get("rows"), list) else []
    top_rows = sorted(
        [row for row in rows if isinstance(row, dict)],
        key=lambda row: (
            int(row.get("rank") or 999999),
            str(row.get("ticker") or ""),
        ),
    )[:12]
    return {
        "blocked_total": int(attribution.get("blocked_total") or 0),
        "by_reason": attribution.get("by_reason") if isinstance(attribution.get("by_reason"), dict) else {},
        "by_stage": attribution.get("by_stage") if isinstance(attribution.get("by_stage"), dict) else {},
        "top_blocked": [
            {
                "ticker": row.get("ticker"),
                "rank": row.get("rank"),
                "signal_state": row.get("signal_state"),
                "execution_tier": row.get("execution_tier"),
                "blocker_stage": row.get("blocker_stage"),
                "blocked_reason": row.get("blocked_reason"),
            }
            for row in top_rows
        ],
    }


def _buyday_bottleneck_summary(report: dict[str, Any]) -> dict[str, Any]:
    blockers = _blocker_summary(report)
    by_reason = blockers.get("by_reason") if isinstance(blockers.get("by_reason"), dict) else {}
    buyday_waiting = int(by_reason.get("buyday_entry_engine_waiting") or 0)
    buyday_blocked = int(report.get("buyday_entry_engine_blocked") or buyday_waiting or 0)
    buyday_confirmed = int(report.get("buyday_entry_engine_confirmed") or 0)
    buyday_unavailable = int(report.get("buyday_entry_engine_unavailable") or 0)
    total_blocked = int(blockers.get("blocked_total") or 0)
    upstream_by_reason = {
        key: value
        for key, value in by_reason.items()
        if key != "buyday_entry_engine_waiting"
    }
    upstream_blocked = max(0, total_blocked - buyday_waiting)
    if buyday_blocked > 0:
        status = "buyday_entry_waiting"
        note = "Candidates reached buyday entry and are waiting for the configured intraday confirmation."
    elif buyday_confirmed > 0:
        status = "buyday_confirmed_no_same_start_trade_yet"
        note = "Buyday confirmed at least one entry candidate; check later simulator and paper-ledger stages."
    elif int(upstream_by_reason.get("orb_below_open_price") or 0) > 0:
        status = "open_price_entry_filter"
        note = "Latest top candidates are being demoted before buyday because current marks are not above the session open."
    elif upstream_blocked > 0:
        status = "upstream_pre_buyday_or_simulator_eligibility"
        note = "Latest blocked candidates are not being stopped by buyday entry; upstream or simulator eligibility is the current bottleneck."
    else:
        status = "no_current_blocked_candidates"
        note = "No blocked candidates are present in the latest report."
    return {
        "status": status,
        "note": note,
        "buyday_entry_engine": report.get("buyday_entry_engine"),
        "buyday_confirmed": buyday_confirmed,
        "buyday_blocked": buyday_blocked,
        "buyday_unavailable": buyday_unavailable,
        "upstream_blocked": upstream_blocked,
        "upstream_by_reason": upstream_by_reason,
        "top_upstream_blocked": [
            row
            for row in blockers.get("top_blocked", [])
            if row.get("blocked_reason") != "buyday_entry_engine_waiting"
        ][:8],
    }


def comparison_start_for_challenger(
    challenger_dir: Path,
    explicit: str | None = None,
    *,
    require_anchor: bool = False,
) -> tuple[datetime | None, str]:
    if explicit:
        return _parse_ts(explicit), "explicit"

    anchor = _read_json(challenger_dir / ANCHOR_FILE)
    for key in ("comparison_start", "started_at", "run_timestamp"):
        parsed = _parse_ts(anchor.get(key))
        if parsed is not None:
            return parsed, f"challenger_{ANCHOR_FILE}:{key}"
    if require_anchor:
        return None, f"missing_{ANCHOR_FILE}"

    event_times = [
        parsed
        for row in _read_jsonl(challenger_dir / "shadow_run_events.jsonl")
        if (parsed := _ts_value(row)) is not None
    ]
    if event_times:
        return min(event_times), "challenger_shadow_run_events"

    trade_times = [
        parsed
        for row in _read_jsonl(challenger_dir / "shadow_paper_trades.jsonl")
        if (parsed := _ts_value(row)) is not None
    ]
    if trade_times:
        return min(trade_times), "challenger_shadow_paper_trades"

    positions = _read_positions(challenger_dir / "shadow_positions.json")
    position_times = [
        parsed
        for row in positions.values()
        if isinstance(row, dict) and (parsed := _parse_ts(row.get("entry_timestamp"))) is not None
    ]
    if position_times:
        return min(position_times), "challenger_shadow_positions"

    report = _read_json(challenger_dir / "shadow_daily_report.json")
    parsed = _parse_ts(report.get("run_id"))
    if parsed is not None:
        return parsed, "challenger_daily_report_run_id"
    return None, "missing"


def _read_positions(path: Path) -> dict[str, dict[str, Any]]:
    payload = _read_json(path)
    raw = payload.get("open_positions") if isinstance(payload.get("open_positions"), dict) else payload
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for ticker, row in raw.items():
        if isinstance(row, dict):
            symbol = str(row.get("ticker") or ticker or "").upper()
            if symbol:
                out[symbol] = dict(row)
    return out


def _dedupe_trades(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        trade_id = str(row.get("paper_trade_id") or "").strip()
        if trade_id:
            if trade_id in seen:
                continue
            seen.add(trade_id)
        out.append(row)
    return out


def _filter_after_start(rows: list[dict[str, Any]], comparison_start: datetime | None) -> list[dict[str, Any]]:
    if comparison_start is None:
        return []
    filtered: list[dict[str, Any]] = []
    for row in rows:
        ts = _ts_value(row)
        if ts is not None and ts >= comparison_start:
            filtered.append(row)
    return filtered


def _filter_positions_after_start(
    positions: dict[str, dict[str, Any]],
    comparison_start: datetime | None,
) -> dict[str, dict[str, Any]]:
    if comparison_start is None:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for ticker, row in positions.items():
        entry_ts = _parse_ts(row.get("entry_timestamp"))
        if entry_ts is not None and entry_ts >= comparison_start:
            out[ticker] = row
    return out


def _trade_date(row: dict[str, Any]) -> str | None:
    ts = _ts_value(row)
    return ts.date().isoformat() if ts else None


def _episode_key(row: dict[str, Any]) -> tuple[Any, Any]:
    return row.get("ticker"), row.get("timestamp")


def _entry_episode_outcomes(
    buys: list[dict[str, Any]],
    sells: list[dict[str, Any]],
    positions: dict[str, dict[str, Any]],
) -> dict[tuple[Any, Any], dict[str, Any]]:
    outcomes: dict[tuple[Any, Any], dict[str, Any]] = {}
    for buy in buys:
        ticker = str(buy.get("ticker") or "").upper()
        timestamp = buy.get("timestamp")
        paper_trade_id = buy.get("paper_trade_id")
        next_buy_timestamp = min(
            (
                other.get("timestamp")
                for other in buys
                if str(other.get("ticker") or "").upper() == ticker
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
            if str(sell.get("ticker") or "").upper() == ticker
            and sell.get("timestamp")
            and timestamp
            and sell.get("timestamp") > timestamp
            and (next_buy_timestamp is None or sell.get("timestamp") < next_buy_timestamp)
        ]
        episode_sells = matched_sells or window_sells
        realized_pnl = sum(_float(sell.get("realized_pnl")) or 0.0 for sell in episode_sells)
        open_position = positions.get(ticker)
        open_unrealized_pnl = 0.0
        if isinstance(open_position, dict) and open_position.get("entry_timestamp") == timestamp:
            quantity = _float(open_position.get("quantity") or open_position.get("shares") or open_position.get("share_count")) or 0.0
            entry_price = _float(open_position.get("entry_price")) or _float(buy.get("simulated_fill_price")) or 0.0
            mark = _float(open_position.get("current_mark") or open_position.get("mark") or open_position.get("current_price"))
            if mark is not None:
                open_unrealized_pnl = (mark - entry_price) * quantity
        outcomes[_episode_key(buy)] = {
            "ticker": ticker,
            "timestamp": timestamp,
            "realized_pnl": _round(realized_pnl),
            "open_unrealized_pnl": _round(open_unrealized_pnl),
            "episode_total_pnl": _round(realized_pnl + open_unrealized_pnl),
            "sell_count": len(episode_sells),
            "status": "open" if open_unrealized_pnl and not episode_sells else "closed" if episode_sells else "unknown",
        }
    return outcomes


def _sells_for_same_start_buys(
    buys: list[dict[str, Any]],
    sells: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    buy_ids = {str(buy.get("paper_trade_id") or "") for buy in buys if buy.get("paper_trade_id")}
    out: list[dict[str, Any]] = []
    for sell in sells:
        matched_entry = str(sell.get("matched_entry_trade_id") or "")
        if matched_entry and matched_entry in buy_ids:
            out.append(sell)
            continue
        sell_ts = _ts_value(sell)
        sell_ticker = str(sell.get("ticker") or "").upper()
        if sell_ts is None or not sell_ticker:
            continue
        if any(str(buy.get("ticker") or "").upper() == sell_ticker and (buy_ts := _ts_value(buy)) and buy_ts < sell_ts for buy in buys):
            out.append(sell)
    return out


def lane_summary(runtime_dir: Path, comparison_start: datetime | None) -> dict[str, Any]:
    all_trades = _dedupe_trades(_read_jsonl(runtime_dir / "shadow_paper_trades.jsonl"))
    candidate_trades = _filter_after_start(all_trades, comparison_start)
    positions = _filter_positions_after_start(_read_positions(runtime_dir / "shadow_positions.json"), comparison_start)
    report = _read_json(runtime_dir / "shadow_daily_report.json")

    buys = [trade for trade in candidate_trades if str(trade.get("side") or "").upper() == "BUY"]
    raw_sells = [trade for trade in candidate_trades if str(trade.get("side") or "").upper() == "SELL"]
    sells = _sells_for_same_start_buys(buys, raw_sells)
    trades = sorted(
        [*buys, *sells],
        key=lambda row: _ts_value(row) or datetime.min.replace(tzinfo=timezone.utc),
    )
    episode_outcomes = _entry_episode_outcomes(buys, sells, positions)
    episode_pnls = [
        _float(row.get("episode_total_pnl"))
        for row in episode_outcomes.values()
        if _float(row.get("episode_total_pnl")) is not None
    ]
    trading_days = sorted(
        {
            day
            for row in [*trades, *positions.values()]
            if (day := _trade_date(row) or _trade_date({"timestamp": row.get("entry_timestamp")}))
        }
    )

    buy_count = 0
    sell_count = 0
    realized_pnl = 0.0
    buy_notional = 0.0
    buy_tickers: set[str] = set()
    sell_tickers: set[str] = set()
    for trade in trades:
        side = str(trade.get("side") or "").upper()
        ticker = str(trade.get("ticker") or "").upper()
        quantity = _float(trade.get("quantity") or trade.get("shares") or trade.get("share_count")) or 0.0
        fill = _float(trade.get("simulated_fill_price") or trade.get("fill_price") or trade.get("price")) or 0.0
        notional = _float(trade.get("target_notional"))
        if notional is None and quantity and fill:
            notional = quantity * fill
        if side == "BUY":
            buy_count += 1
            if ticker:
                buy_tickers.add(ticker)
            buy_notional += float(notional or 0.0)
        elif side == "SELL":
            sell_count += 1
            if ticker:
                sell_tickers.add(ticker)
            realized_pnl += _float(trade.get("realized_pnl")) or 0.0

    open_cost_basis = 0.0
    open_market_value = 0.0
    for ticker, row in positions.items():
        quantity = _float(row.get("quantity") or row.get("shares") or row.get("share_count")) or 0.0
        entry_price = _float(row.get("entry_price")) or 0.0
        mark = _float(row.get("current_mark") or row.get("mark") or row.get("current_price")) or entry_price
        open_cost_basis += quantity * entry_price
        open_market_value += quantity * mark

    open_tickers = set(positions)
    closed_tickers = {ticker for ticker in sell_tickers if ticker and ticker not in open_tickers}
    opened_tickers = buy_tickers | open_tickers | closed_tickers
    unrealized_pnl = open_market_value - open_cost_basis
    total_pnl = realized_pnl + unrealized_pnl
    recent = sorted(
        trades,
        key=lambda row: _ts_value(row) or datetime.min.replace(tzinfo=timezone.utc),
    )[-8:]
    return {
        "runtime_dir": _relative(runtime_dir),
        "available": runtime_dir.exists(),
        "run_id": report.get("run_id"),
        "daily_verdict": report.get("daily_verdict"),
        "latest_blocker_attribution": _blocker_summary(report),
        "latest_buyday_bottleneck": _buyday_bottleneck_summary(report),
        "paper_trade_rows_total": len(all_trades),
        "paper_trade_rows": len(trades),
        "ignored_pre_anchor_exit_count": len(raw_sells) - len(sells),
        "buy_count": buy_count,
        "sell_count": sell_count,
        "closed_count": sell_count,
        "realized_pnl": _round(realized_pnl),
        "open_position_count": len(positions),
        "open_cost_basis": _round(open_cost_basis),
        "open_market_value": _round(open_market_value),
        "unrealized_pnl": _round(unrealized_pnl),
        "total_pnl": _round(total_pnl),
        "cumulative_buy_notional": _round(buy_notional),
        "position_episode_opened_count": len(opened_tickers),
        "position_episode_closed_count": len(closed_tickers),
        "position_episode_open_count": len(open_tickers),
        "trading_day_count": len(trading_days),
        "trading_days": trading_days,
        "entry_episode_count": len(episode_outcomes),
        "losing_episode_count": sum(1 for pnl in episode_pnls if pnl < 0),
        "worst_episode_pnl": _round(min(episode_pnls), 2) if episode_pnls else 0.0,
        "entry_episodes": sorted(
            episode_outcomes.values(),
            key=lambda row: str(row.get("timestamp") or ""),
        )[-8:],
        "open_positions": [
            {
                "ticker": ticker,
                "entry_timestamp": row.get("entry_timestamp"),
                "entry_price": row.get("entry_price"),
                "current_mark": row.get("current_mark"),
            }
            for ticker, row in sorted(positions.items())
        ],
        "recent_trades": recent,
    }


def _promotion_gate(baseline: dict[str, Any], challenger: dict[str, Any], deltas: dict[str, Any]) -> dict[str, Any]:
    checks = {
        "min_trading_days": int(challenger.get("trading_day_count") or 0) >= MIN_TRADING_DAYS_REQUIRED,
        "min_challenger_buys": int(challenger.get("buy_count") or 0) >= MIN_CHALLENGER_BUYS_REQUIRED,
        "positive_total_pnl_delta": (_float(deltas.get("total_pnl_delta")) or 0.0) > 0.0,
        "challenger_total_pnl_non_negative": (_float(challenger.get("total_pnl")) or 0.0) >= 0.0,
        "worst_episode_loss_within_limit": (_float(challenger.get("worst_episode_pnl")) or 0.0)
        >= MAX_WORST_EPISODE_LOSS_ALLOWED,
        "extra_losing_episodes_within_limit": (
            int(challenger.get("losing_episode_count") or 0) - int(baseline.get("losing_episode_count") or 0)
        )
        <= MAX_EXTRA_LOSING_EPISODES_ALLOWED,
    }
    failed = [name for name, passed in checks.items() if not passed]
    if not failed:
        status = "paper_promotion_candidate_not_live_execution"
        reason = "Fresh same-start paper evidence clears the configured buyday challenger gate."
    else:
        status = "insufficient_paper_evidence"
        reason = "Fresh same-start paper evidence is required before replacing vwap_only."
    return {
        "status": status,
        "checks": checks,
        "failed_checks": failed,
        "min_trading_days_required": MIN_TRADING_DAYS_REQUIRED,
        "min_challenger_buys_required": MIN_CHALLENGER_BUYS_REQUIRED,
        "max_extra_losing_episodes_allowed": MAX_EXTRA_LOSING_EPISODES_ALLOWED,
        "max_worst_episode_loss_allowed": MAX_WORST_EPISODE_LOSS_ALLOWED,
        "reason": reason,
    }


def build_comparison(
    *,
    baseline_dir: Path = DEFAULT_BASELINE_DIR,
    challenger_dir: Path = DEFAULT_CHALLENGER_DIR,
    comparison_start: str | None = None,
    require_anchor: bool = False,
) -> dict[str, Any]:
    start, source = comparison_start_for_challenger(
        challenger_dir,
        comparison_start,
        require_anchor=require_anchor,
    )
    baseline = lane_summary(baseline_dir, start)
    challenger = lane_summary(challenger_dir, start)
    deltas = {
        "total_pnl_delta": _round((challenger.get("total_pnl") or 0.0) - (baseline.get("total_pnl") or 0.0)),
        "realized_pnl_delta": _round((challenger.get("realized_pnl") or 0.0) - (baseline.get("realized_pnl") or 0.0)),
        "unrealized_pnl_delta": _round((challenger.get("unrealized_pnl") or 0.0) - (baseline.get("unrealized_pnl") or 0.0)),
        "buy_count_delta": int(challenger.get("buy_count") or 0) - int(baseline.get("buy_count") or 0),
        "open_position_count_delta": int(challenger.get("open_position_count") or 0)
        - int(baseline.get("open_position_count") or 0),
    }
    challenger_events = int(challenger.get("paper_trade_rows") or 0) + int(challenger.get("open_position_count") or 0)
    baseline_events = int(baseline.get("paper_trade_rows") or 0) + int(baseline.get("open_position_count") or 0)
    if start is None:
        interpretation = "same_start_unavailable"
    elif not baseline_events and not challenger_events:
        interpretation = "no_same_start_trades_yet"
    elif not challenger_events:
        interpretation = "same_start_observation_not_started_or_no_trades"
    else:
        interpretation = "same_start_paper_observation_available_not_promotion_proof"
    promotion_gate = _promotion_gate(baseline, challenger, deltas)
    latest_blockers = {
        "baseline": baseline.get("latest_blocker_attribution") or {},
        "challenger": challenger.get("latest_blocker_attribution") or {},
    }
    latest_bottlenecks = {
        "baseline": baseline.get("latest_buyday_bottleneck") or {},
        "challenger": challenger.get("latest_buyday_bottleneck") or {},
    }
    return {
        "contract": "buyday_entry_paper_challenger_comparison_v0",
        "available": start is not None,
        "comparison_scope": "same_start_from_challenger_runtime" if start else "same_start_unavailable",
        "require_anchor": require_anchor,
        "comparison_start": _iso(start),
        "comparison_start_source": source,
        "baseline_dir": _relative(baseline_dir),
        "challenger_dir": _relative(challenger_dir),
        "baseline": baseline,
        "challenger": challenger,
        "deltas": deltas,
        "interpretation": interpretation,
        "latest_blockers": latest_blockers,
        "latest_buyday_bottlenecks": latest_bottlenecks,
        "promotion_gate": promotion_gate,
    }


def _money(value: Any) -> str:
    if value is None:
        return "n/a"
    return f"${float(value):,.2f}"


def markdown(comparison: dict[str, Any]) -> str:
    baseline = comparison.get("baseline") or {}
    challenger = comparison.get("challenger") or {}
    deltas = comparison.get("deltas") or {}
    lines = [
        "# Buyday Entry Paper Challenger Comparison",
        "",
        f"- contract: `{comparison.get('contract')}`",
        f"- comparison_scope: `{comparison.get('comparison_scope')}`",
        f"- comparison_start: `{comparison.get('comparison_start')}`",
        f"- comparison_start_source: `{comparison.get('comparison_start_source')}`",
        f"- interpretation: `{comparison.get('interpretation')}`",
        f"- promotion_gate: `{(comparison.get('promotion_gate') or {}).get('status')}`",
        f"- failed_checks: `{', '.join((comparison.get('promotion_gate') or {}).get('failed_checks') or []) or 'none'}`",
        f"- latest_baseline_blockers: `{(baseline.get('latest_blocker_attribution') or {}).get('by_reason') or {}}`",
        f"- latest_challenger_blockers: `{(challenger.get('latest_blocker_attribution') or {}).get('by_reason') or {}}`",
        f"- latest_baseline_buyday_bottleneck: `{(baseline.get('latest_buyday_bottleneck') or {}).get('status')}`",
        f"- latest_challenger_buyday_bottleneck: `{(challenger.get('latest_buyday_bottleneck') or {}).get('status')}`",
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
        "## Deltas",
        "",
        f"- total_pnl_delta: `{_money(deltas.get('total_pnl_delta'))}`",
        f"- realized_pnl_delta: `{_money(deltas.get('realized_pnl_delta'))}`",
        f"- unrealized_pnl_delta: `{_money(deltas.get('unrealized_pnl_delta'))}`",
        f"- buy_count_delta: `{deltas.get('buy_count_delta')}`",
        f"- open_position_count_delta: `{deltas.get('open_position_count_delta')}`",
    ]
    return "\n".join(lines) + "\n"


def write_comparison(
    comparison: dict[str, Any],
    *,
    output_json: Path = DEFAULT_OUTPUT_JSON,
    output_md: Path = DEFAULT_OUTPUT_MD,
) -> None:
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(comparison, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    output_md.write_text(markdown(comparison), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare v0 and buyday-entry challenger paper ledgers from a same start.")
    parser.add_argument("--baseline-dir", type=Path, default=DEFAULT_BASELINE_DIR)
    parser.add_argument("--challenger-dir", type=Path, default=DEFAULT_CHALLENGER_DIR)
    parser.add_argument("--comparison-start", default=None)
    parser.add_argument(
        "--require-anchor",
        action="store_true",
        help="Require buyday_entry_same_start_anchor.json before comparing; avoids after-hours fallback starts.",
    )
    parser.add_argument("--output-json", type=Path, default=DEFAULT_OUTPUT_JSON)
    parser.add_argument("--output-md", type=Path, default=DEFAULT_OUTPUT_MD)
    args = parser.parse_args()
    comparison = build_comparison(
        baseline_dir=args.baseline_dir,
        challenger_dir=args.challenger_dir,
        comparison_start=args.comparison_start,
        require_anchor=args.require_anchor,
    )
    write_comparison(comparison, output_json=args.output_json, output_md=args.output_md)
    print(json.dumps(comparison, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
