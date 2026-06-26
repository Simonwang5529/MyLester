#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import statistics
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from mypeice.agents.investment.brokers.schwab import SchwabBrokerClient
from mypeice.agents.investment.opportunity_scorecard_store import OpportunityScorecardStore
from mypeice.agents.investment.entry_state_machine import EntryStateInputs, evaluate_entry_state
from mypeice.agents.investment.shadow_live.paper_execution_simulator import (
    ShadowLiveConfig,
    ShadowPositionLedger,
    simulate_shadow_run,
)
from mypeice.agents.investment.shadow_live.schwab_market_data import MarketDataQuote

_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CANDIDATES = _ROOT / "runtime" / "shadow_live" / "phase13" / "phase13_candidates.json"
DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "shadow_live" / "last_week_30m_backtest"
ENTRY_GATE_AUDIT_JSON = "last_week_shadowlive_30m_entry_gate_audit.json"
ENTRY_GATE_AUDIT_MD = "last_week_shadowlive_30m_entry_gate_audit.md"
OPENING_RANGE_AUDIT_JSON = "last_week_shadowlive_30m_opening_range_root_cause_audit.json"
OPENING_RANGE_AUDIT_MD = "last_week_shadowlive_30m_opening_range_root_cause_audit.md"
SUPPLY_ATTRIBUTION_JSON = "phase12e_candidate_supply_attribution_audit.json"
SUPPLY_ATTRIBUTION_CSV = "phase12e_candidate_supply_attribution_audit.csv"
SUPPLY_ATTRIBUTION_MD = "phase12e_candidate_supply_attribution_audit.md"


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _round(v: float | None, ndigits: int = 4) -> float | None:
    return None if v is None else round(float(v), ndigits)


def _safe_mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 4) if values else None


def _safe_median(values: list[float]) -> float | None:
    return round(statistics.median(values), 4) if values else None


def _load_candidates(path: Path, core_only: set[str] | None = None) -> list[dict[str, Any]]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    if core_only is None:
        return rows
    return [row for row in rows if str(row.get("ticker") or "").upper() in core_only]


def _fetch_30m_history(tickers: list[str], start: str, end: str) -> dict[str, pd.DataFrame]:
    schwab = _maybe_schwab_client()
    if schwab is not None:
        history = _fetch_30m_history_schwab(schwab, tickers, start, end)
        if history:
            return history

    try:
        import yfinance as yf  # type: ignore[import-not-found]
    except Exception as exc:
        raise RuntimeError("yfinance is required for the 30m backtest") from exc

    out: dict[str, pd.DataFrame] = {}
    for ticker in tickers:
        df = yf.download(
            ticker,
            start=start,
            end=end,
            interval="30m",
            auto_adjust=True,
            progress=False,
            prepost=False,
            threads=False,
        )
        if df is None or df.empty:
            continue
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]
        out[ticker] = df
    return out


def _maybe_schwab_client() -> SchwabBrokerClient | None:
    client = SchwabBrokerClient(profile="market_data")
    return client if client.is_configured() and client.is_connected() else None


def _fetch_30m_history_schwab(
    client: SchwabBrokerClient,
    tickers: list[str],
    start: str,
    end: str,
) -> dict[str, pd.DataFrame]:
    start_ms = int(pd.Timestamp(start, tz="UTC").timestamp() * 1000)
    end_ms = int(pd.Timestamp(end, tz="UTC").timestamp() * 1000)
    out: dict[str, pd.DataFrame] = {}
    for ticker in tickers:
        try:
            payload = client.market_data_request(
                "GET",
                "/pricehistory",
                params={
                    "symbol": ticker,
                    "frequencyType": "minute",
                    "frequency": "30",
                    "needExtendedHoursData": "true",
                    "needPreviousClose": "true",
                    "startDate": str(start_ms),
                    "endDate": str(end_ms),
                },
            )
        except Exception:
            continue
        candles = _extract_schwab_candles(payload)
        if not candles:
            continue
        frame = pd.DataFrame(candles)
        if frame.empty:
            continue
        frame["bar_time"] = pd.to_datetime(frame["bar_time"], utc=True, errors="coerce")
        frame = frame.dropna(subset=["bar_time"]).set_index("bar_time").sort_index()
        out[ticker] = frame
    return out


def _extract_schwab_candles(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    candles = payload.get("candles")
    if not isinstance(candles, list):
        return []
    rows: list[dict[str, Any]] = []
    for candle in candles:
        if not isinstance(candle, dict):
            continue
        ts = candle.get("datetime")
        if ts is None:
            continue
        dt = pd.to_datetime(ts, unit="ms", utc=True, errors="coerce")
        if pd.isna(dt):
            continue
        rows.append(
            {
                "bar_time": dt,
                "open": float(candle.get("open") or 0.0),
                "high": float(candle.get("high") or 0.0),
                "low": float(candle.get("low") or 0.0),
                "close": float(candle.get("close") or 0.0),
                "volume": int(candle.get("volume") or 0),
            }
        )
    return rows


def _quote_from_row(ticker: str, ts: pd.Timestamp, row: pd.Series) -> MarketDataQuote:
    close = _get_row_value(row, "Close")
    if close is None:
        close = _get_row_value(row, "close")
    last = float(close or 0.0)
    spread_bps = 8.0
    spread = last * (spread_bps / 10000.0)
    bid = max(0.01, last - spread / 2)
    ask = last + spread / 2
    quote_time = ts.to_pydatetime()
    if quote_time.tzinfo is None:
        quote_time = quote_time.replace(tzinfo=timezone.utc)
    return MarketDataQuote(
        ticker=ticker,
        bid=round(bid, 4),
        ask=round(ask, 4),
        last=round(last, 4),
        mark=round(last, 4),
        quote_time=quote_time,
        freshness_seconds=0.0,
        market_session="regular",
        spread_bps=spread_bps,
        source="yfinance_30m_synthetic",
        last_quote_update=quote_time,
    )


def _build_snapshot_candidates(candidates: list[dict[str, Any]], ts: str, quotes: dict[str, MarketDataQuote]) -> list[dict[str, Any]]:
    # Keep the current shadow-live ordering, but only candidates with a live 30m bar are eligible.
    rows: list[dict[str, Any]] = []
    for row in candidates:
        ticker = str(row.get("ticker") or "").upper()
        if ticker not in quotes:
            continue
        rows.append(dict(row))
    return rows


def _summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    returned = [row for row in results if row.get("signal_state") == "ACTIONABLE_SMALL_TRADE"]
    blocked = [row for row in results if row.get("blocked_reason")]
    top3 = [row for row in results if int(row.get("rank") or 999999) <= 3]
    return {
        "snapshots": len(results),
        "actionable_signals": len(returned),
        "blocked_signals": len(blocked),
        "top3_rows": len(top3),
        "avg_quote_age_seconds": _safe_mean([float(row["quote_age_seconds"]) for row in results if row.get("quote_age_seconds") is not None]),
        "median_quote_age_seconds": _safe_median([float(row["quote_age_seconds"]) for row in results if row.get("quote_age_seconds") is not None]),
        "top3_fill_rate": round(sum(1 for row in top3 if row.get("paper_trade_created")) / len(top3) * 100, 2) if top3 else None,
        "initial_probe_rows": sum(1 for row in results if row.get("execution_tier") == "initial_probe"),
        "followthrough_add_rows": sum(1 for row in results if row.get("followthrough_add_eligible") is True),
        "deployment_class_counts": _count_by(results, "deployment_class"),
        "rejected_by_universe_gate": sum(1 for row in results if row.get("blocked_reason") == "extended_watch_only"),
        "rejected_by_daily_selector": sum(
            1 for row in results if row.get("initial_probe_block_reason") in {"not_daily_selected", "extended_not_daily_selected"}
        ),
        "rejected_by_rank_bridge": sum(1 for row in results if row.get("initial_probe_block_reason") == "rank_over_initial_probe_limit"),
    }


def _count_by(rows: list[dict[str, Any]], field: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        key = str(row.get(field) or "UNKNOWN")
        counts[key] = counts.get(key, 0) + 1
    return counts


def _candidate_deployment_counts(candidates: list[dict[str, Any]]) -> dict[str, int]:
    return _count_by([_candidate_with_deployment_class(row) for row in candidates], "deployment_class")


def _candidate_with_deployment_class(candidate: dict[str, Any]) -> dict[str, Any]:
    if candidate.get("deployment_class"):
        return dict(candidate)
    row = dict(candidate)
    if row.get("paper_trade_eligible") is True and row.get("watch_only") is not True:
        row["deployment_class"] = "CORE_DEPLOYABLE"
    elif (
        str(row.get("universe_tier") or "").upper() == "EXTENDED"
        and row.get("raw_signal_source") == "phase12e_raw_signal"
        and row.get("daily_selected") is True
        and row.get("daily_eligible") is True
        and row.get("initial_probe_eligible") is True
        and row.get("entry_price") is not None
        and row.get("stop_price") is not None
        and (_float_or_none(row.get("liquidity_score")) or 0.0) >= 45.0
    ):
        row["deployment_class"] = "EXTENDED_ALPHA_QUALIFIED"
    else:
        row["deployment_class"] = "EXTENDED_WATCH_ONLY"
    return row


def _with_first_cluster_flags(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ranked = sorted(candidates, key=lambda row: int(row.get("rank") or row.get("rank_overall") or 999999))
    selected_ranks = [int(row.get("rank") or row.get("rank_overall") or 999999) for row in ranked if row.get("daily_selected") is True]
    first_cluster_ranks: set[int] = set()
    if selected_ranks:
        start = min(selected_ranks)
        first_cluster_ranks.add(start)
        # Fallback cluster inference: first selected run before the first non-selected candidate after the run starts.
        for row in ranked:
            rank = int(row.get("rank") or row.get("rank_overall") or 999999)
            if rank < start:
                continue
            if row.get("daily_selected") is True:
                first_cluster_ranks.add(rank)
                continue
            if first_cluster_ranks:
                break
    out: list[dict[str, Any]] = []
    for row in candidates:
        rank = int(row.get("rank") or row.get("rank_overall") or 999999)
        merged = dict(row)
        merged["rank_overall"] = rank
        merged["first_cluster_flag"] = rank in first_cluster_ranks
        merged["cluster_id"] = "first_valid_cluster" if merged["first_cluster_flag"] else None
        out.append(merged)
    return out


def _without_deployment_class(candidate: dict[str, Any]) -> dict[str, Any]:
    row = dict(candidate)
    row["original_deployment_class"] = row.get("deployment_class")
    row["original_deployment_block_reason"] = row.get("deployment_block_reason")
    row.pop("deployment_class", None)
    row.pop("deployment_block_reason", None)
    return row


def _run_backtest_variant(
    *,
    candidates: list[dict[str, Any]],
    histories: dict[str, pd.DataFrame],
    cfg: ShadowLiveConfig,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, dict[str, Any]], int]:
    all_rows: list[dict[str, Any]] = []
    trade_rows: list[dict[str, Any]] = []
    daily_rollup: dict[str, dict[str, Any]] = {}
    ledger = ShadowPositionLedger.empty()
    timestamps = sorted({
        ts
        for df in histories.values()
        for ts in df.index
        if getattr(ts, "tzinfo", None) is not None or True
    })
    for ts in timestamps:
        quotes: dict[str, MarketDataQuote] = {}
        for ticker, df in histories.items():
            if ts not in df.index:
                continue
            row = df.loc[ts]
            if isinstance(row, pd.DataFrame):
                row = row.iloc[-1]
            close = _get_row_value(row, "Close")
            if close is None:
                close = _get_row_value(row, "close")
            if close is None or (isinstance(close, float) and math.isnan(close)):
                continue
            quotes[ticker] = _quote_from_row(ticker, ts, row)
        snapshot_candidates = _build_snapshot_candidates(candidates, ts.isoformat(), quotes)
        if not snapshot_candidates:
            continue
        result = simulate_shadow_run(
            snapshot_candidates,
            quotes,
            run_timestamp=_utc(ts.to_pydatetime()),
            ledger=ledger,
            config=cfg,
        )
        all_rows.extend(result.signal_rows)
        trade_rows.extend(result.paper_trades)
        day = ts.date().isoformat()
        daily_rollup.setdefault(day, {"signal_rows": 0, "trades": 0, "blocked": 0})
        daily_rollup[day]["signal_rows"] += len(result.signal_rows)
        daily_rollup[day]["trades"] += len(result.paper_trades)
        daily_rollup[day]["blocked"] += sum(1 for row in result.signal_rows if row.get("blocked_reason"))
    return all_rows, trade_rows, daily_rollup, len(timestamps)


def _candidate_level_rows(
    candidates: list[dict[str, Any]],
    final_rows: list[dict[str, Any]],
    trades: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_ticker: dict[str, list[dict[str, Any]]] = {}
    for row in final_rows:
        by_ticker.setdefault(str(row.get("ticker") or "").upper(), []).append(row)
    trade_tickers = {str(row.get("ticker") or "").upper() for row in trades}
    out: list[dict[str, Any]] = []
    for candidate in sorted(candidates, key=lambda row: int(row.get("rank") or row.get("rank_overall") or 999999)):
        ticker = str(candidate.get("ticker") or "").upper()
        rows = by_ticker.get(ticker, [])
        source = rows[0] if rows else candidate
        out.append(
            {
                "ticker": ticker,
                "universe_tier": candidate.get("universe_tier"),
                "deployment_class": source.get("deployment_class") or candidate.get("deployment_class"),
                "deployment_block_reason": source.get("deployment_block_reason") or candidate.get("deployment_block_reason"),
                "original_deployment_block_reason": candidate.get("original_deployment_block_reason") or candidate.get("deployment_block_reason"),
                "raw_signal_source": candidate.get("raw_signal_source"),
                "protocol_name": source.get("protocol_name") or candidate.get("protocol_name"),
                "daily_selected_any": any(row.get("daily_selected") is True for row in rows) or candidate.get("daily_selected") is True,
                "daily_eligible_any": any(row.get("daily_eligible") is True for row in rows) or candidate.get("daily_eligible") is True,
                "initial_probe_eligible_any": any(row.get("initial_probe_eligible") is True for row in rows) or candidate.get("initial_probe_eligible") is True,
                "short_horizon_score_available": candidate.get("short_horizon_score") is not None,
                "short_horizon_score": candidate.get("short_horizon_score"),
                "ranking_score": candidate.get("score"),
                "first_cluster_flag": bool(candidate.get("first_cluster_flag")),
                "cluster_id": candidate.get("cluster_id"),
                "rank_overall": int(candidate.get("rank") or candidate.get("rank_overall") or 999999),
                "entry_price_present": candidate.get("entry_price") is not None,
                "stop_price_present": candidate.get("stop_price") is not None,
                "liquidity_score": candidate.get("liquidity_score"),
                "final_death_stage": _candidate_death_stage(candidate, rows, ticker in trade_tickers),
            }
        )
    return out


def _candidate_death_stage(candidate: dict[str, Any], rows: list[dict[str, Any]], traded: bool) -> str:
    if traded:
        return "PASSED_TO_PAPER_TRADE"
    if not rows:
        return "HISTORY_DOWNLOAD_BLOCKED:no_30m_price_history"
    reasons = [str(row.get("blocked_reason")) for row in rows if row.get("blocked_reason")]
    if reasons and all(reason == "extended_watch_only" for reason in reasons):
        return "DEPLOYMENT_CLASS_BLOCKED:EXTENDED_WATCH_ONLY"
    if str(candidate.get("raw_signal_source") or "") not in {"phase12e_raw_signal", "phase12e"}:
        return "REJECTED:missing_phase12e_raw_signal"
    if candidate.get("daily_selected") is not True:
        return "REJECTED:daily_not_selected"
    if candidate.get("short_horizon_score") is None:
        return "REJECTED:missing_short_horizon_score"
    if candidate.get("initial_probe_block_reason") == "rank_over_initial_probe_limit":
        return "REJECTED:rank_limit"
    if candidate.get("first_cluster_flag") is not True:
        return "REJECTED:not_first_cluster"
    return reasons[0] if reasons else "UNKNOWN_BLOCKED_NO_TRADE"


def _candidate_rejection_summary(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "rejected_by_dynamic_universe_bridge": sum(
            1
            for row in rows
            if row.get("deployment_block_reason") == "dynamic_universe_bridge"
            or row.get("original_deployment_block_reason") == "dynamic_universe_bridge"
        ),
        "rejected_by_missing_phase12e_raw_signal": sum(
            1 for row in rows if str(row.get("raw_signal_source") or "") not in {"phase12e_raw_signal", "phase12e"}
        ),
        "rejected_by_daily_not_selected": sum(1 for row in rows if row.get("daily_selected_any") is not True),
        "rejected_by_rank_limit": sum(
            1
            for row in rows
            if row.get("final_death_stage") == "REJECTED:rank_limit"
            or row.get("deployment_block_reason") == "rank_over_initial_probe_limit"
        ),
        "rejected_by_not_first_cluster": sum(1 for row in rows if row.get("first_cluster_flag") is not True),
        "rejected_by_missing_short_horizon_score": sum(1 for row in rows if row.get("short_horizon_score_available") is not True),
    }


def _candidate_diff(c_rows: list[dict[str, Any]], d_rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    c = {row["ticker"]: row for row in c_rows}
    d = {row["ticker"]: row for row in d_rows}
    newly_admitted: list[dict[str, Any]] = []
    newly_rejected: list[dict[str, Any]] = []
    for ticker, drow in d.items():
        crow = c.get(ticker, {})
        c_pass = crow.get("final_death_stage") == "PASSED_TO_PAPER_TRADE"
        d_pass = drow.get("final_death_stage") == "PASSED_TO_PAPER_TRADE"
        if d_pass and not c_pass:
            newly_admitted.append(
                {
                    "ticker": ticker,
                    "c_stage": crow.get("final_death_stage"),
                    "d_stage": drow.get("final_death_stage"),
                    "reason": "first_cluster_rank_mode_replaced_rank_limit",
                }
            )
        elif c_pass and not d_pass:
            newly_rejected.append(
                {
                    "ticker": ticker,
                    "c_stage": crow.get("final_death_stage"),
                    "d_stage": drow.get("final_death_stage"),
                    "reason": "not_first_cluster_or_cluster_rule_tighter",
                }
            )
    return {"newly_admitted": newly_admitted, "newly_rejected": newly_rejected}


def _write_supply_attribution(
    output_dir: Path,
    rows: list[dict[str, Any]],
    diff: dict[str, list[dict[str, Any]]],
    summary: dict[str, Any],
) -> None:
    import csv

    payload = {
        "objective": "phase12e_candidate_supply_attribution_audit",
        "candidate_count": len(rows),
        "cluster_inference": summary["phase12e_candidate_supply_attribution"]["cluster_inference"],
        "rows": rows,
        "candidate_level_diff": diff,
        "variants": summary["ab_comparison"],
    }
    (output_dir / SUPPLY_ATTRIBUTION_JSON).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    if rows:
        with (output_dir / SUPPLY_ATTRIBUTION_CSV).open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
    lines = [
        "# Phase12E Candidate Supply Attribution Audit",
        "",
        f"- candidate_count: `{len(rows)}`",
        f"- cluster_inference: `{payload['cluster_inference']}`",
        "",
        "## Variant Metrics",
        "",
        "| variant | trades | initial_probes | followthrough_adds | 1D alpha | 3D alpha | win_rate | max_drawdown | profit_factor |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for name, item in summary["ab_comparison"].items():
        metrics = item["metrics"]
        lines.append(
            "| {name} | {trades} | {initial} | {follow} | {a1} | {a3} | {win} | {dd} | {pf} |".format(
                name=name,
                trades=metrics.get("paper_trades_opened"),
                initial=metrics.get("initial_probes"),
                follow=metrics.get("followthrough_adds"),
                a1=metrics.get("forward_1d_alpha"),
                a3=metrics.get("forward_3d_alpha"),
                win=metrics.get("win_rate"),
                dd=metrics.get("max_drawdown"),
                pf=metrics.get("profit_factor"),
            )
        )
    lines += [
        "",
        "## D Candidate Rejections",
        "",
        "| reason | count |",
        "|---|---:|",
    ]
    for key, value in summary["phase12e_candidate_supply_attribution"]["d_candidate_rejections"].items():
        lines.append(f"| `{key}` | {value} |")
    lines += [
        "",
        "## D vs C Diff",
        "",
        f"- newly_admitted_by_d_vs_c: `{len(diff['newly_admitted'])}`",
        f"- newly_rejected_by_d_vs_c: `{len(diff['newly_rejected'])}`",
        "",
        "## Candidate Rows",
        "",
        "| ticker | tier | class | block_reason | raw | daily | probe | score | rank | first_cluster | cluster_id | final_stage |",
        "|---|---|---|---|---|---|---|---:|---:|---|---|---|",
    ]
    for row in rows:
        lines.append(
            "| {ticker} | {tier} | {cls} | {block} | {raw} | {daily} | {probe} | {score} | {rank} | {first} | {cluster} | `{stage}` |".format(
                ticker=row.get("ticker"),
                tier=row.get("universe_tier"),
                cls=row.get("deployment_class"),
                block=row.get("deployment_block_reason"),
                raw=row.get("raw_signal_source"),
                daily=row.get("daily_selected_any"),
                probe=row.get("initial_probe_eligible_any"),
                score=row.get("short_horizon_score"),
                rank=row.get("rank_overall"),
                first=row.get("first_cluster_flag"),
                cluster=row.get("cluster_id"),
                stage=row.get("final_death_stage"),
            )
        )
    (output_dir / SUPPLY_ATTRIBUTION_MD).write_text("\n".join(lines), encoding="utf-8")


def _execution_metrics(trades: list[dict[str, Any]], histories: dict[str, pd.DataFrame]) -> dict[str, Any]:
    enriched: list[dict[str, Any]] = []
    qqq = histories.get("QQQ")
    buy_trades = [trade for trade in trades if str(trade.get("side") or "BUY") == "BUY"]
    sell_trades = [trade for trade in trades if str(trade.get("side") or "") == "SELL"]
    for trade in trades:
        if str(trade.get("side") or "BUY") != "BUY":
            continue
        ticker = str(trade.get("ticker") or "").upper()
        df = histories.get(ticker)
        ts = pd.to_datetime(trade.get("timestamp"), utc=True, errors="coerce")
        entry = _float_or_none(trade.get("simulated_fill_price"))
        if df is None or df.empty or pd.isna(ts) or entry in (None, 0):
            enriched.append({**trade, "forward_1d_return": None, "forward_3d_return": None})
            continue
        f1 = _forward_return(df, ts, entry, bars=13)
        f3 = _forward_return(df, ts, entry, bars=39)
        q1 = _forward_return(qqq, ts, _price_at_or_after(qqq, ts), bars=13) if qqq is not None else None
        q3 = _forward_return(qqq, ts, _price_at_or_after(qqq, ts), bars=39) if qqq is not None else None
        enriched.append(
            {
                **trade,
                "holding_period_days": 3 if f3 is not None else (1 if f1 is not None else None),
                "forward_1d_return": f1,
                "forward_3d_return": f3,
                "forward_1d_alpha": None if f1 is None or q1 is None else round(f1 - q1, 6),
                "forward_3d_alpha": None if f3 is None or q3 is None else round(f3 - q3, 6),
            }
        )
    returns = [float(row["forward_3d_return"]) for row in enriched if row.get("forward_3d_return") is not None]
    alphas_1d = [float(row["forward_1d_alpha"]) for row in enriched if row.get("forward_1d_alpha") is not None]
    alphas_3d = [float(row["forward_3d_alpha"]) for row in enriched if row.get("forward_3d_alpha") is not None]
    initial = [row for row in buy_trades if row.get("execution_tier") == "initial_probe"]
    follow = [row for row in buy_trades if row.get("execution_tier") in {"add_small", "add", "winner_add"}]
    closed = _closed_trade_rows(sell_trades)
    realized_returns = [float(row["realized_return"]) for row in closed if row.get("realized_return") is not None]
    realized_pnls = [float(row["realized_pnl"]) for row in closed if row.get("realized_pnl") is not None]
    position_pnls = _position_realized_pnls(closed)
    gross_entry_notional = sum(float(row.get("entry_notional") or 0.0) for row in closed)
    net_realized_return = (
        round(sum(realized_pnls) / gross_entry_notional, 6)
        if gross_entry_notional
        else _safe_mean(realized_returns)
    )
    holding_periods = [float(row["holding_period_days"]) for row in closed if row.get("holding_period_days") is not None]
    portfolio = _portfolio_equity_metrics(trades, histories)
    return {
        "primary_pnl_basis": "strict_exit_ledger",
        "paper_trades_opened": len(buy_trades),
        "paper_trades_closed": len(closed),
        "trade_count": len(buy_trades),
        "closed_trade_count": len(closed),
        "avg_holding_period": _safe_mean(holding_periods),
        "net_realized_pnl": round(sum(realized_pnls), 6) if realized_pnls else None,
        "net_realized_return": net_realized_return,
        "forward_1d_alpha": _safe_mean(alphas_1d),
        "forward_3d_alpha": _safe_mean(alphas_3d),
        "win_rate": round(sum(1 for value in realized_returns if value > 0) / len(realized_returns), 4) if realized_returns else None,
        "max_drawdown": _max_drawdown(realized_returns),
        # NOTE: legacy `profit_factor` is computed on per-SELL-row PERCENTAGE returns,
        # so partial-trim winners are each counted, inflating it (the 5-8 "high PF"
        # that did not match dollar returns). Use the dollar/position measures below
        # for honest profitability. Kept for backward-compat; basis made explicit.
        "profit_factor": _profit_factor(realized_returns),
        "profit_factor_basis": "per_sell_row_return_pct",
        "dollar_profit_factor": _profit_factor(realized_pnls),
        "position_profit_factor": _profit_factor(position_pnls),
        "initial_probes": len(initial),
        "followthrough_adds": len(follow),
        "matured_1d_count": len([row for row in enriched if row.get("forward_1d_return") is not None]),
        "matured_3d_count": len(returns),
        **portfolio,
    }


def _closed_trade_rows(sell_trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    closed: list[dict[str, Any]] = []
    for trade in sell_trades:
        realized_return = _float_or_none(trade.get("realized_return"))
        realized_pnl = _float_or_none(trade.get("realized_pnl"))
        if realized_return is None and realized_pnl is None:
            continue
        entry_fill = _float_or_none(trade.get("entry_fill_price"))
        quantity = _float_or_none(trade.get("quantity"))
        entry_notional = (
            round(float(entry_fill) * float(quantity), 6)
            if entry_fill not in (None, 0) and quantity not in (None, 0)
            else None
        )
        holding_period_days = _holding_period_days(trade.get("entry_timestamp"), trade.get("timestamp"))
        closed.append(
            {
                **trade,
                "entry_notional": entry_notional,
                "holding_period_days": holding_period_days,
            }
        )
    return closed


def _holding_period_days(entry_timestamp: Any, exit_timestamp: Any) -> float | None:
    entry_ts = pd.to_datetime(entry_timestamp, utc=True, errors="coerce")
    exit_ts = pd.to_datetime(exit_timestamp, utc=True, errors="coerce")
    if pd.isna(entry_ts) or pd.isna(exit_ts):
        return None
    return round((exit_ts - entry_ts).total_seconds() / 86400.0, 6)


def _portfolio_equity_metrics(
    trades: list[dict[str, Any]],
    histories: dict[str, pd.DataFrame],
    *,
    initial_capital: float = 10000.0,
) -> dict[str, Any]:
    events_by_ts: dict[pd.Timestamp, list[dict[str, Any]]] = {}
    for trade in trades:
        ts = pd.to_datetime(trade.get("timestamp"), utc=True, errors="coerce")
        if pd.isna(ts):
            continue
        events_by_ts.setdefault(ts, []).append(trade)
    timestamps = set(events_by_ts)
    for df in histories.values():
        if df is None or df.empty:
            continue
        for ts in df.index:
            parsed = pd.to_datetime(ts, utc=True, errors="coerce")
            if not pd.isna(parsed):
                timestamps.add(parsed)
    if not timestamps:
        return {
            "portfolio_initial_capital": round(float(initial_capital), 6),
            "portfolio_final_equity": round(float(initial_capital), 6),
            "portfolio_total_return": 0.0,
            "portfolio_max_drawdown": 0.0,
            "portfolio_min_cash": round(float(initial_capital), 6),
            "portfolio_max_gross_exposure": 0.0,
            "portfolio_max_gross_exposure_pct": 0.0,
            "portfolio_max_concurrent_positions": 0,
            "portfolio_negative_cash_observed": False,
            "portfolio_equity_curve": [],
            "portfolio_daily_equity_curve": [],
        }

    cash = float(initial_capital)
    positions: dict[str, float] = {}
    curve: list[dict[str, Any]] = []
    max_gross_exposure = 0.0
    max_concurrent_positions = 0
    min_cash = cash
    peak_equity = float(initial_capital)
    max_drawdown = 0.0
    negative_cash_observed = False

    for ts in sorted(timestamps):
        for trade in sorted(events_by_ts.get(ts, []), key=lambda row: str(row.get("side") or "")):
            ticker = str(trade.get("ticker") or "").upper()
            side = str(trade.get("side") or "BUY").upper()
            fill = _float_or_none(trade.get("simulated_fill_price"))
            quantity = _float_or_none(trade.get("quantity"))
            if not ticker or fill in (None, 0) or quantity in (None, 0):
                continue
            notional = float(fill) * float(quantity)
            if side == "BUY":
                cash -= notional
                positions[ticker] = positions.get(ticker, 0.0) + float(quantity)
            elif side == "SELL":
                cash += notional
                remaining = positions.get(ticker, 0.0) - float(quantity)
                if remaining > 1e-9:
                    positions[ticker] = remaining
                else:
                    positions.pop(ticker, None)
            min_cash = min(min_cash, cash)
            if cash < -1e-6:
                negative_cash_observed = True

        gross_exposure = 0.0
        marked_positions: dict[str, float] = {}
        for ticker, quantity in positions.items():
            mark = _price_at_or_before(histories.get(ticker), ts)
            if mark is None:
                mark = _latest_trade_fill(trades, ticker, ts)
            if mark is None:
                continue
            value = float(quantity) * float(mark)
            marked_positions[ticker] = round(value, 6)
            gross_exposure += abs(value)
        equity = cash + sum(marked_positions.values())
        peak_equity = max(peak_equity, equity)
        drawdown = 0.0 if peak_equity <= 0 else equity / peak_equity - 1.0
        max_drawdown = min(max_drawdown, drawdown)
        max_gross_exposure = max(max_gross_exposure, gross_exposure)
        max_concurrent_positions = max(max_concurrent_positions, len(positions))
        curve.append(
            {
                "timestamp": ts.isoformat(),
                "date": ts.date().isoformat(),
                "cash": round(cash, 6),
                "gross_exposure": round(gross_exposure, 6),
                "equity": round(equity, 6),
                "drawdown": round(drawdown, 6),
                "open_positions": len(positions),
            }
        )

    daily: dict[str, dict[str, Any]] = {}
    for row in curve:
        daily[row["date"]] = row
    daily_curve = list(daily.values())
    final_equity = curve[-1]["equity"] if curve else float(initial_capital)
    return {
        "portfolio_initial_capital": round(float(initial_capital), 6),
        "portfolio_final_equity": round(float(final_equity), 6),
        "portfolio_total_return": round(float(final_equity) / float(initial_capital) - 1.0, 6),
        "portfolio_max_drawdown": round(max_drawdown, 6),
        "portfolio_min_cash": round(min_cash, 6),
        "portfolio_max_gross_exposure": round(max_gross_exposure, 6),
        "portfolio_max_gross_exposure_pct": round(max_gross_exposure / float(initial_capital), 6),
        "portfolio_max_concurrent_positions": max_concurrent_positions,
        "portfolio_negative_cash_observed": negative_cash_observed,
        "portfolio_equity_curve": curve,
        "portfolio_daily_equity_curve": daily_curve,
    }


def _price_at_or_before(df: pd.DataFrame | None, ts: pd.Timestamp) -> float | None:
    if df is None or df.empty:
        return None
    past = df.loc[df.index <= ts]
    if past.empty:
        return None
    return _get_row_value(past.iloc[-1], "Close") or _get_row_value(past.iloc[-1], "close")


def _latest_trade_fill(trades: list[dict[str, Any]], ticker: str, ts: pd.Timestamp) -> float | None:
    latest: tuple[pd.Timestamp, float] | None = None
    for trade in trades:
        if str(trade.get("ticker") or "").upper() != ticker:
            continue
        trade_ts = pd.to_datetime(trade.get("timestamp"), utc=True, errors="coerce")
        fill = _float_or_none(trade.get("simulated_fill_price"))
        if pd.isna(trade_ts) or fill is None or trade_ts > ts:
            continue
        if latest is None or trade_ts > latest[0]:
            latest = (trade_ts, float(fill))
    return latest[1] if latest else None


def _price_at_or_after(df: pd.DataFrame | None, ts: pd.Timestamp) -> float | None:
    if df is None or df.empty:
        return None
    future = df.loc[df.index >= ts]
    if future.empty:
        return None
    return _get_row_value(future.iloc[0], "Close") or _get_row_value(future.iloc[0], "close")


def _forward_return(df: pd.DataFrame | None, ts: pd.Timestamp, entry: float | None, *, bars: int) -> float | None:
    if df is None or df.empty or entry in (None, 0):
        return None
    future = df.loc[df.index >= ts]
    if len(future) <= bars:
        return None
    exit_price = _get_row_value(future.iloc[bars], "Close") or _get_row_value(future.iloc[bars], "close")
    return None if exit_price is None else round(exit_price / float(entry) - 1.0, 6)


def _max_drawdown(returns: list[float]) -> float | None:
    equity = 1.0
    peak = 1.0
    max_dd = 0.0
    for ret in returns:
        equity *= 1.0 + ret
        peak = max(peak, equity)
        max_dd = min(max_dd, equity / peak - 1.0)
    return round(max_dd, 6) if returns else None


def _position_realized_pnls(closed: list[dict[str, Any]]) -> list[float]:
    """Aggregate partial-trim realized PnL ($) back to one value per opened
    position, keyed by (ticker, entry_timestamp). Used for position-level PF so
    a single position is one win or one loss, not one per trim."""
    by_position: dict[tuple[str, str], float] = {}
    for row in closed:
        pnl = _float_or_none(row.get("realized_pnl"))
        if pnl is None:
            continue
        key = (str(row.get("ticker") or "").upper(), str(row.get("entry_timestamp") or ""))
        by_position[key] = by_position.get(key, 0.0) + float(pnl)
    return list(by_position.values())


def _profit_factor(returns: list[float]) -> float | str | None:
    gains = sum(value for value in returns if value > 0)
    losses = abs(sum(value for value in returns if value < 0))
    if not returns:
        return None
    if losses == 0:
        return None if gains == 0 else "inf"
    return round(gains / losses, 4)


def _audit_entry_gate_alignment(
    results: list[dict[str, Any]],
    histories: dict[str, pd.DataFrame],
    *,
    actionable_threshold: float = 58.0,
    min_liquidity_threshold: float = 45.0,
    probe_rank_limit: int = 5,
) -> dict[str, Any]:
    audit_rows: list[dict[str, Any]] = []
    by_ticker = {ticker: df.sort_index() for ticker, df in histories.items()}
    path_cache = _build_entry_gate_path_cache(by_ticker)
    for row in results:
        grade = str(row.get("grade") or "").upper()
        action = str(row.get("grader_action") or row.get("action") or "").lower()
        score = _float_or_none(row.get("score"))
        liquidity_score = _float_or_none(row.get("liquidity_score"))
        daily_eligible = bool(row.get("daily_eligible"))
        if grade not in {"A", "B", "S"}:
            continue
        if action not in {"probe", "deploy"}:
            continue
        if score is None or score < actionable_threshold:
            continue
        if liquidity_score is None or liquidity_score < min_liquidity_threshold:
            continue
        if not daily_eligible:
            continue
        ticker = str(row.get("ticker") or "").upper()
        ts = pd.to_datetime(row.get("timestamp") or row.get("decision_timestamp"), utc=True, errors="coerce")
        if pd.isna(ts):
            continue
        bars = by_ticker.get(ticker)
        if bars is None or bars.empty:
            continue
        decision_key = ts.floor("30min")
        gate_path = path_cache.get(ticker, {})
        intraday = gate_path.get(decision_key)
        if intraday is None:
            continue
        intraday["quote_fresh"] = bool(
            _float_or_none(row.get("quote_age_seconds")) is None
            or _float_or_none(row.get("quote_age_seconds")) <= 120.0
        )
        intraday["entry_price"] = _float_or_none(row.get("entry_price")) or intraday["entry_price"]
        intraday["stop_price"] = _float_or_none(row.get("stop_price")) or intraday["stop_price"]
        next_confirmed = None
        missed = None
        if not intraday["confirmed_entry_window"]:
            future_candidate = _next_confirmed_time(path_cache.get(ticker, {}), decision_key)
            if future_candidate is not None:
                next_confirmed = future_candidate
                missed = "confirmed_later_same_day"
            else:
                missed = "no_later_confirmed_window_same_day"
        audit_rows.append(
            {
                "decision_time": ts.isoformat(),
                "ticker": ticker,
                "action": action,
                "grade": grade,
                **intraday,
                "confirmed_entry_window": intraday["confirmed_entry_window"],
                "why_not_confirmed": intraday["why_not_confirmed"],
                "next_time_confirmed_if_any": next_confirmed,
                "missed_entry_window_if_any": missed,
            }
        )
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "actionable_threshold": actionable_threshold,
        "min_liquidity_threshold": min_liquidity_threshold,
        "probe_rank_limit": probe_rank_limit,
        "row_count": len(audit_rows),
        "rows": audit_rows,
    }


def _audit_opening_range_root_cause(
    results: list[dict[str, Any]],
    histories: dict[str, pd.DataFrame],
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    by_ticker = {ticker: df.sort_index() for ticker, df in histories.items()}
    for row in results:
        grade = str(row.get("grade") or "").upper()
        action = str(row.get("grader_action") or row.get("action") or "").lower()
        score = _float_or_none(row.get("score"))
        vwap_ok = bool(row.get("vwap_ok"))
        quote_fresh = bool(row.get("quote_fresh"))
        entry_state = str(row.get("entry_state") or "").upper()
        confirmed = bool(row.get("confirmed_entry_window"))
        why = str(row.get("why_not_confirmed") or "")
        if score is None or score < 58:
            continue
        if not vwap_ok or not quote_fresh:
            continue
        if entry_state not in {"CONFIRMED", "STRONG"}:
            continue
        if confirmed:
            continue
        if "opening_range_not_broken" not in why:
            continue
        ticker = str(row.get("ticker") or "").upper()
        ts = pd.to_datetime(row.get("decision_time"), utc=True, errors="coerce")
        bars = by_ticker.get(ticker)
        if bars is None or bars.empty or pd.isna(ts):
            continue
        local_decision = ts.tz_convert("America/New_York")
        session_open = local_decision.replace(hour=9, minute=30, second=0, microsecond=0)
        opening_start = session_open
        opening_end = session_open + pd.Timedelta(minutes=30)
        slice_bars = bars.loc[:ts]
        opening_bars = _opening_range_bars(slice_bars)
        complete = _opening_range_window_complete(slice_bars, ts)
        latest_price = _float_or_none(row.get("entry_price"))
        opening_high = _float_or_none(row.get("opening_range_high"))
        latest_minus_or_high = None if latest_price is None or opening_high is None else round(latest_price - opening_high, 4)
        latest_vs_or_high_pct = None if latest_price is None or opening_high in (None, 0) else round((latest_price / opening_high - 1.0) * 100.0, 4)
        rows.append(
            {
                "ticker": ticker,
                "decision_time": row.get("decision_time"),
                "session_open_time": session_open.isoformat(),
                "opening_range_start": opening_start.isoformat(),
                "opening_range_end": opening_end.isoformat(),
                "opening_range_high": opening_high,
                "opening_range_low": _float_or_none(row.get("opening_range_low")),
                "latest_price": latest_price,
                "latest_price_minus_or_high": latest_minus_or_high,
                "latest_price_vs_or_high_pct": latest_vs_or_high_pct,
                "bars_used_for_opening_range_count": len(opening_bars),
                "whether_opening_range_window_is_complete": complete,
                "timezone_used_for_bar_filtering": "America/New_York",
                "whether_premarket_or_afterhours_bars_were_included": _premarket_afterhours_included(slice_bars),
            }
        )
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "row_count": len(rows),
        "rows": rows,
    }


def _build_entry_gate_path_cache(by_ticker: dict[str, pd.DataFrame]) -> dict[str, dict[pd.Timestamp, dict[str, Any]]]:
    cache: dict[str, dict[pd.Timestamp, dict[str, Any]]] = {}
    for ticker, bars in by_ticker.items():
        if bars is None or bars.empty:
            continue
        ticker_cache: dict[pd.Timestamp, dict[str, Any]] = {}
        cumulative: list[dict[str, Any]] = []
        for ts, row in bars.iterrows():
            cumulative.append(_row_to_dict(row))
            gate = _compute_intraday_entry_gate(pd.DataFrame(cumulative))
            ticker_cache[pd.Timestamp(ts).floor("30min")] = gate
        cache[ticker] = ticker_cache
    return cache


def _next_confirmed_time(
    gate_path: dict[pd.Timestamp, dict[str, Any]],
    decision_key: pd.Timestamp,
) -> str | None:
    future_keys = sorted(key for key in gate_path.keys() if key > decision_key)
    for key in future_keys:
        gate = gate_path.get(key) or {}
        if gate.get("confirmed_entry_window"):
            return key.isoformat()
    return None


def _compute_intraday_entry_gate(decision_bars: pd.DataFrame) -> dict[str, Any]:
    rows = [_row_to_dict(row) for _, row in decision_bars.iterrows()]
    latest = rows[-1]
    latest_close = _float_or_none(_get_row_value(latest, "close") or _get_row_value(latest, "Close"))
    vwap = _vwap(rows)
    price_vs_vwap_pct = ((latest_close - vwap) / vwap) if latest_close is not None and vwap else None
    opening = _opening_range(rows)
    opening_range_ok = bool(
        latest_close is not None
        and opening.get("high") is not None
        and latest_close > float(opening["high"])
    )
    day_high = _day_extreme(rows, "high", max)
    day_low = _day_extreme(rows, "low", min)
    recovery = _recovery_strength(latest_close, day_high, day_low)
    vwap_ok = bool(price_vs_vwap_pct is not None and price_vs_vwap_pct > 0)
    price_fresh = True
    entry_state = _entry_state_from_intraday(
        price_vs_vwap_pct=price_vs_vwap_pct,
        opening_range_ok=opening_range_ok,
        recovery_from_low=recovery,
    )
    confirmed_entry_window = bool(
        entry_state in {"confirmed", "strong"}
        and vwap_ok
        and opening_range_ok
        and (recovery is None or recovery >= 0.5)
    )
    why_not_confirmed = None if confirmed_entry_window else _why_not_confirmed(
        entry_state=entry_state,
        vwap_ok=vwap_ok,
        opening_range_ok=opening_range_ok,
        recovery_from_low=recovery,
        price_vs_vwap_pct=price_vs_vwap_pct,
        quote_fresh=price_fresh,
    )
    return {
        "entry_state": entry_state.upper(),
        "session_state": "regular_intraday",
        "score": round(_entry_gate_score(price_vs_vwap_pct, opening_range_ok, recovery), 1),
        "vwap_ok": vwap_ok,
        "opening_range_ok": opening_range_ok,
        "recovery_from_low": _round(recovery, 4),
        "price_vs_vwap_pct": _round(price_vs_vwap_pct, 4),
        "quote_fresh": price_fresh,
        "entry_price": _float_or_none(latest_close),
        "stop_price": _float_or_none(_get_row_value(latest, "stop_price")),
        "confirmed_entry_window": confirmed_entry_window,
        "why_not_confirmed": why_not_confirmed,
    }


def _entry_state_from_intraday(
    *,
    price_vs_vwap_pct: float | None,
    opening_range_ok: bool,
    recovery_from_low: float | None,
) -> str:
    score = _entry_gate_score(price_vs_vwap_pct, opening_range_ok, recovery_from_low)
    if score >= 85:
        return "strong"
    if score >= 70:
        return "confirmed"
    if score >= 55:
        return "constructive"
    return "invalid"


def _entry_gate_score(price_vs_vwap_pct: float | None, opening_range_ok: bool, recovery_from_low: float | None) -> float:
    vwap_score = 50.0 if price_vs_vwap_pct is None else max(0.0, min(100.0, 50.0 + price_vs_vwap_pct * 1000.0))
    recovery_score = 50.0 if recovery_from_low is None else max(0.0, min(100.0, recovery_from_low * 100.0))
    opening_score = 70.0 if opening_range_ok else 50.0
    return 0.45 * vwap_score + 0.35 * recovery_score + 0.20 * opening_score


def _why_not_confirmed(
    *,
    entry_state: str,
    vwap_ok: bool,
    opening_range_ok: bool,
    recovery_from_low: float | None,
    price_vs_vwap_pct: float | None,
    quote_fresh: bool,
) -> str:
    reasons: list[str] = []
    if not quote_fresh:
        reasons.append("quote_not_fresh")
    if not vwap_ok:
        reasons.append("price_not_above_vwap")
    if not opening_range_ok:
        reasons.append("opening_range_not_broken")
    if recovery_from_low is None or recovery_from_low < 0.5:
        reasons.append("insufficient_recovery_from_low")
    if entry_state not in {"confirmed", "strong"}:
        reasons.append(f"entry_state_{entry_state.lower()}")
    if not reasons:
        reasons.append("entry_window_not_confirmed")
    return "; ".join(reasons)


def _first_confirmed_window(bars: pd.DataFrame) -> dict[str, Any] | None:
    if bars.empty:
        return None
    rows: list[dict[str, Any]] = []
    for _, row in bars.iterrows():
        rows.append(_row_to_dict(row))
        intraday = _compute_intraday_entry_gate(pd.DataFrame(rows))
        if intraday["confirmed_entry_window"]:
            return {
                "decision_time": str(row.name.isoformat()) if hasattr(row.name, "isoformat") else str(row.name),
                "entry_state": intraday["entry_state"],
            }
    return None


def _write_entry_gate_audit(output_dir: Path, results: list[dict[str, Any]], histories: dict[str, pd.DataFrame]) -> None:
    audit = _audit_entry_gate_alignment(results, histories)
    (output_dir / ENTRY_GATE_AUDIT_JSON).write_text(json.dumps(audit, indent=2))
    lines = [
        "# Entry Gate Timeframe Alignment Audit",
        "",
        f"- actionable_threshold: `{audit['actionable_threshold']}`",
        f"- min_liquidity_threshold: `{audit['min_liquidity_threshold']}`",
        f"- probe_rank_limit: `{audit['probe_rank_limit']}`",
        f"- row_count: `{audit['row_count']}`",
        "",
        "| decision_time | ticker | action | grade | entry_state | session_state | score | vwap_ok | opening_range_ok | recovery_from_low | price_vs_vwap_pct | quote_fresh | entry_price | stop_price | confirmed_entry_window | why_not_confirmed | next_time_confirmed_if_any | missed_entry_window_if_any |",
        "|---|---|---|---|---|---|---:|---|---|---:|---:|---|---:|---:|---|---|---|---|",
    ]
    for row in audit["rows"]:
        lines.append(
            "| {decision_time} | {ticker} | {action} | {grade} | {entry_state} | {session_state} | {score:.1f} | {vwap_ok} | {opening_range_ok} | {recovery_from_low} | {price_vs_vwap_pct} | {quote_fresh} | {entry_price} | {stop_price} | {confirmed_entry_window} | {why_not_confirmed} | {next_time_confirmed_if_any} | {missed_entry_window_if_any} |".format(
                **{
                    **row,
                    "score": float(row.get("score") or 0.0),
                    "recovery_from_low": row.get("recovery_from_low"),
                    "price_vs_vwap_pct": row.get("price_vs_vwap_pct"),
                    "entry_price": row.get("entry_price"),
                    "stop_price": row.get("stop_price"),
                    "next_time_confirmed_if_any": row.get("next_time_confirmed_if_any") or "",
                    "missed_entry_window_if_any": row.get("missed_entry_window_if_any") or "",
                    "why_not_confirmed": row.get("why_not_confirmed") or "",
                }
            )
    )
    (output_dir / ENTRY_GATE_AUDIT_MD).write_text("\n".join(lines))


def _write_opening_range_audit(output_dir: Path, results: list[dict[str, Any]], histories: dict[str, pd.DataFrame]) -> None:
    audit = _audit_opening_range_root_cause(results, histories)
    (output_dir / OPENING_RANGE_AUDIT_JSON).write_text(json.dumps(audit, indent=2))
    lines = [
        "# Opening Range Gate Root-Cause Audit",
        "",
        f"- row_count: `{audit['row_count']}`",
        "",
        "| ticker | decision_time | session_open_time | opening_range_start | opening_range_end | opening_range_high | opening_range_low | latest_price | latest_price_minus_or_high | latest_price_vs_or_high_pct | bars_used_for_opening_range_count | whether_opening_range_window_is_complete | timezone_used_for_bar_filtering | whether_premarket_or_afterhours_bars_were_included |",
        "|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---|---|---|",
    ]
    for row in audit["rows"]:
        lines.append(
            "| {ticker} | {decision_time} | {session_open_time} | {opening_range_start} | {opening_range_end} | {opening_range_high} | {opening_range_low} | {latest_price} | {latest_price_minus_or_high} | {latest_price_vs_or_high_pct} | {bars_used_for_opening_range_count} | {whether_opening_range_window_is_complete} | {timezone_used_for_bar_filtering} | {whether_premarket_or_afterhours_bars_were_included} |".format(
                **row
            )
        )
    (output_dir / OPENING_RANGE_AUDIT_MD).write_text("\n".join(lines))


def _row_to_dict(row: pd.Series) -> dict[str, Any]:
    return {key: row[key] for key in row.index}


def _vwap(rows: list[dict[str, Any]]) -> float | None:
    numerator = 0.0
    denominator = 0.0
    for row in rows:
        high = _float_or_none(_get_row_value(row, "high"))
        low = _float_or_none(_get_row_value(row, "low"))
        close = _float_or_none(_get_row_value(row, "close"))
        volume = _float_or_none(_get_row_value(row, "volume")) or 0.0
        if high is None or low is None or close is None or volume <= 0:
            continue
        typical = (high + low + close) / 3.0
        numerator += typical * volume
        denominator += volume
    return numerator / denominator if denominator else None


def _opening_range(rows: list[dict[str, Any]]) -> dict[str, float]:
    opening_rows = [row for row in rows if _is_opening_bar(row)]
    highs = [_float_or_none(_get_row_value(row, "high")) for row in opening_rows]
    lows = [_float_or_none(_get_row_value(row, "low")) for row in opening_rows]
    highs = [value for value in highs if value is not None]
    lows = [value for value in lows if value is not None]
    if not highs or not lows:
        return {}
    return {"high": max(highs), "low": min(lows)}


def _is_opening_bar(row: dict[str, Any]) -> bool:
    ts = row.get("bar_time") or row.get("datetime") or row.get("date")
    if ts is None:
        return False
    try:
        local = pd.Timestamp(ts).tz_convert("America/New_York")
    except Exception:
        local = pd.Timestamp(ts, tz="UTC").tz_convert("America/New_York")
    minute = local.hour * 60 + local.minute
    return 9 * 60 + 30 <= minute < 10 * 60


def _day_extreme(rows: list[dict[str, Any]], key: str, reducer: Any) -> float | None:
    values = [_float_or_none(_get_row_value(row, key)) for row in rows]
    values = [value for value in values if value is not None]
    return reducer(values) if values else None


def _opening_range_bars(rows: pd.DataFrame) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for _, row in rows.iterrows():
        if _is_opening_bar(_row_to_dict(row)):
            output.append(_row_to_dict(row))
    return output


def _opening_range_window_complete(rows: pd.DataFrame, decision_ts: pd.Timestamp) -> bool:
    local = decision_ts.tz_convert("America/New_York")
    session_start = local.replace(hour=9, minute=30, second=0, microsecond=0)
    session_end = session_start + pd.Timedelta(minutes=30)
    return bool(not rows.empty and rows.index.min() <= session_start.tz_convert("UTC") and rows.index.max() >= session_end.tz_convert("UTC"))


def _premarket_afterhours_included(rows: pd.DataFrame) -> bool:
    for _, row in rows.iterrows():
        local = _local_bar_time(_row_to_dict(row))
        if local is None:
            continue
        if local.time() < datetime.strptime("09:30", "%H:%M").time() or local.time() >= datetime.strptime("16:00", "%H:%M").time():
            return True
    return False


def _local_bar_time(row: dict[str, Any]) -> datetime | None:
    ts = row.get("bar_time") or row.get("datetime") or row.get("date")
    if ts is None:
        return None
    try:
        return pd.Timestamp(ts).tz_convert("America/New_York").to_pydatetime()
    except Exception:
        try:
            return pd.Timestamp(ts, tz="UTC").tz_convert("America/New_York").to_pydatetime()
        except Exception:
            return None


def _recovery_strength(latest_close: float | None, day_high: float | None, day_low: float | None) -> float | None:
    if latest_close is None or day_high is None or day_low is None:
        return None
    span = day_high - day_low
    if span <= 0:
        return 0.5
    return max(0.0, min(1.0, (latest_close - day_low) / span))


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a last-week 30m shadow-live backtest.")
    parser.add_argument("--candidates", default=str(DEFAULT_CANDIDATES))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--start", default=None, help="YYYY-MM-DD, defaults to 7 calendar days ago")
    parser.add_argument("--end", default=None, help="YYYY-MM-DD, defaults to today")
    parser.add_argument("--core-only", action="store_true", help="Restrict to current core universe")
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    from mypeice.agents.investment.universe_split import load_core_universe

    core_only = set(load_core_universe().keys()) if args.core_only else None
    candidates = _load_candidates(Path(args.candidates), core_only=core_only)
    candidates = _augment_candidates_with_scorecard(candidates)
    candidates = _with_first_cluster_flags(candidates)
    tickers = sorted({str(row.get("ticker") or "").upper() for row in candidates if row.get("ticker")})

    end_dt = datetime.now(timezone.utc).date() if args.end is None else datetime.fromisoformat(args.end).date()
    start_dt = end_dt - timedelta(days=7) if args.start is None else datetime.fromisoformat(args.start).date()

    history_source = "schwab_market_data" if _maybe_schwab_client() is not None else "yfinance"
    history_tickers = sorted(set(tickers) | {"QQQ"})
    histories = _fetch_30m_history(history_tickers, start_dt.isoformat(), (end_dt + timedelta(days=1)).isoformat())
    cfg_a = ShadowLiveConfig(
        cadence="30m",
        timestamp_bucket_minutes=30,
        trade_judgment_bucket_minutes=30,
        enable_daily_initial_probe_bridge=False,
        allow_extended_raw_signal_shadow_probe=False,
        enable_extended_alpha_qualified_tier=False,
    )
    cfg_b = ShadowLiveConfig(
        cadence="30m",
        timestamp_bucket_minutes=30,
        trade_judgment_bucket_minutes=30,
        enable_daily_initial_probe_bridge=True,
        allow_extended_raw_signal_shadow_probe=True,
        enable_extended_alpha_qualified_tier=False,
    )
    cfg_c = ShadowLiveConfig(
        cadence="30m",
        timestamp_bucket_minutes=30,
        trade_judgment_bucket_minutes=30,
        enable_daily_initial_probe_bridge=True,
        allow_extended_raw_signal_shadow_probe=False,
        enable_extended_alpha_qualified_tier=True,
    )
    cfg_d = ShadowLiveConfig(
        cadence="30m",
        timestamp_bucket_minutes=30,
        trade_judgment_bucket_minutes=30,
        initial_probe_rank_mode="first_cluster",
        enable_daily_initial_probe_bridge=True,
        allow_extended_raw_signal_shadow_probe=False,
        enable_extended_alpha_qualified_tier=True,
    )
    a_rows, a_trades, a_daily_rollup, timestamps_processed = _run_backtest_variant(
        candidates=candidates,
        histories=histories,
        cfg=cfg_a,
    )
    all_rows, trade_rows, daily_rollup, _ = _run_backtest_variant(
        candidates=candidates,
        histories=histories,
        cfg=cfg_b,
    )
    c_rows, c_trades, c_daily_rollup, _ = _run_backtest_variant(
        candidates=candidates,
        histories=histories,
        cfg=cfg_c,
    )
    d_candidates = [_without_deployment_class(row) for row in candidates]
    d_rows, d_trades, d_daily_rollup, _ = _run_backtest_variant(
        candidates=d_candidates,
        histories=histories,
        cfg=cfg_d,
    )
    c_candidate_rows = _candidate_level_rows(candidates, c_rows, c_trades)
    d_candidate_rows = _candidate_level_rows(d_candidates, d_rows, d_trades)
    cdiff = _candidate_diff(c_candidate_rows, d_candidate_rows)

    summary = {
        "objective": "last_week_30m_shadow_live_backtest",
        "window": {"start": start_dt.isoformat(), "end": end_dt.isoformat()},
        "cadence": "30m",
        "core_only": bool(args.core_only),
        "history_source": history_source,
        "candidate_count": len(candidates),
        "ticker_count": len(tickers),
        "timestamps_processed": timestamps_processed,
        "signal_summary": _summarize(all_rows),
        "candidates_by_deployment_class": _candidate_deployment_counts(candidates),
        "trade_summary": {
            "trade_count": len(trade_rows),
            "paper_pnl": _safe_mean([float(r.get("simulated_fill_price") or 0.0) for r in trade_rows]),
        },
        "ab_comparison": {
            "A_current_30m_shadow_live": {
                "signal_summary": _summarize(a_rows),
                "metrics": _execution_metrics(a_trades, histories),
            },
            "B_bridge_enabled_daily_initial_probe_30m_followthrough": {
                "signal_summary": _summarize(all_rows),
                "metrics": _execution_metrics(trade_rows, histories),
            },
            "C_bridge_plus_extended_alpha_qualified": {
                "signal_summary": _summarize(c_rows),
                "metrics": _execution_metrics(c_trades, histories),
                "candidate_rejections": _candidate_rejection_summary(c_candidate_rows),
            },
            "D_bridge_plus_extended_alpha_first_cluster": {
                "signal_summary": _summarize(d_rows),
                "metrics": _execution_metrics(d_trades, histories),
                "candidate_rejections": _candidate_rejection_summary(d_candidate_rows),
            },
        },
        "daily_rollup": daily_rollup,
        "c_daily_rollup": c_daily_rollup,
        "d_daily_rollup": d_daily_rollup,
        "phase12e_candidate_supply_attribution": {
            "candidate_count": len(d_candidate_rows),
            "cluster_inference": "fallback_first_selected_run_before_first_non_selected_candidate; source artifact has no cluster_id field",
            "first_valid_cluster_id": "first_valid_cluster",
            "c_candidate_rejections": _candidate_rejection_summary(c_candidate_rows),
            "d_candidate_rejections": _candidate_rejection_summary(d_candidate_rows),
            "newly_admitted_by_d_vs_c": cdiff["newly_admitted"],
            "newly_rejected_by_d_vs_c": cdiff["newly_rejected"],
        },
    }

    (output_dir / "last_week_shadowlive_30m_report.json").write_text(json.dumps(summary, indent=2))
    (output_dir / "last_week_shadowlive_30m_signals.json").write_text(json.dumps(all_rows, indent=2))
    (output_dir / "last_week_shadowlive_30m_trades.json").write_text(json.dumps(trade_rows, indent=2))
    (output_dir / "last_week_shadowlive_30m_c_signals.json").write_text(json.dumps(c_rows, indent=2))
    (output_dir / "last_week_shadowlive_30m_c_trades.json").write_text(json.dumps(c_trades, indent=2))
    (output_dir / "last_week_shadowlive_30m_d_signals.json").write_text(json.dumps(d_rows, indent=2))
    (output_dir / "last_week_shadowlive_30m_d_trades.json").write_text(json.dumps(d_trades, indent=2))
    (output_dir / "last_week_shadowlive_30m_ab_comparison.json").write_text(json.dumps(summary["ab_comparison"], indent=2))
    _write_supply_attribution(output_dir, d_candidate_rows, cdiff, summary)
    _write_entry_gate_audit(output_dir, all_rows, histories)
    _write_opening_range_audit(output_dir, all_rows, histories)
    print(json.dumps(summary, indent=2))


def _get_row_value(row: pd.Series, key: str) -> float | None:
    try:
        value = row[key]
    except Exception:
        return None
    try:
        if pd.isna(value):
            return None
    except Exception:
        pass
    try:
        return float(value)
    except Exception:
        return None


def _augment_candidates_with_scorecard(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    store = OpportunityScorecardStore()
    by_ticker: dict[str, dict[str, Any]] = {}
    with store._store.connect() as conn:  # noqa: SLF001 - audit-only helper using repo-local store
        rows = conn.execute(
            """
            SELECT ticker, grade, action, score_json, evidence_json, selected
            FROM opportunity_candidate_snapshots
            ORDER BY as_of DESC, created_at DESC
            """
        ).fetchall()
    for row in rows:
        ticker = str(row["ticker"] or "").upper()
        if ticker in by_ticker:
            continue
        by_ticker[ticker] = dict(row)
    augmented: list[dict[str, Any]] = []
    for candidate in candidates:
        ticker = str(candidate.get("ticker") or "").upper()
        snapshot = by_ticker.get(ticker)
        if snapshot is None:
            augmented.append(dict(candidate))
            continue
        score = _safe_json(snapshot.get("score_json"))
        evidence = _safe_json(snapshot.get("evidence_json"))
        unified = evidence.get("unified_score_payload") or evidence.get("tier_payload") or evidence.get("risk_output") or {}
        rank = int(candidate.get("rank") or candidate.get("final_rank") or 999999)
        short_horizon_score = _first_float(
            candidate.get("short_horizon_score"),
            score.get("short_horizon_score"),
            unified.get("short_horizon_score"),
            evidence.get("short_horizon_score"),
            candidate.get("score"),
        )
        liquidity_score = _float_or_none(evidence.get("liquidity_score"))
        selected = bool(snapshot.get("selected") == 1 or candidate.get("daily_selected") is True)
        bridge_reason = _bridge_block_reason(
            selected=selected,
            rank=rank,
            short_horizon_score=short_horizon_score,
            liquidity_score=liquidity_score,
            entry_price=evidence.get("entry_price"),
            stop_price=evidence.get("stop_price"),
            decision_stage=evidence.get("decision_stage") or unified.get("decision_stage"),
        )
        merged = dict(candidate)
        merged.update(
            {
                "grade": snapshot.get("grade"),
                "action": snapshot.get("action"),
                "score": _first_float(score.get("ranking_score"), short_horizon_score),
                "short_horizon_score": short_horizon_score,
                "liquidity_score": liquidity_score,
                "daily_selected": selected,
                "daily_eligible": selected,
                "initial_probe_eligible": bridge_reason is None,
                "initial_probe_block_reason": bridge_reason,
                "followthrough_add_eligible": bool(candidate.get("add_allowed")),
                "followthrough_block_reason": None if candidate.get("add_allowed") else "add_not_allowed",
                "phase12e_compatibility_flag": bridge_reason is None,
                "initial_position_pct": 0.02,
                "entry_state": evidence.get("entry_state") or score.get("entry_state"),
                "session_state": evidence.get("session_state") or score.get("session_state"),
                "entry_price": _float_or_none(evidence.get("entry_price")),
                "stop_price": _float_or_none(evidence.get("stop_price")),
                "actionable_threshold": 58.0,
            }
        )
        augmented.append(merged)
    return augmented


def _safe_json(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(str(value))
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _first_float(*values: Any) -> float | None:
    for value in values:
        converted = _float_or_none(value)
        if converted is not None:
            return converted
    return None


def _bridge_block_reason(
    *,
    selected: bool,
    rank: int,
    short_horizon_score: float | None,
    liquidity_score: float | None,
    entry_price: Any,
    stop_price: Any,
    decision_stage: Any,
) -> str | None:
    stage = str(decision_stage or "").strip().lower()
    if not selected:
        return "not_daily_selected"
    if rank > 3:
        return "rank_over_initial_probe_limit"
    if short_horizon_score is None or short_horizon_score < 58.0:
        return "short_horizon_below_initial_probe_threshold"
    if liquidity_score is None or liquidity_score < 45.0:
        return "liquidity_below_initial_probe_threshold"
    if entry_price is None or stop_price is None:
        return "missing_entry_or_stop_price"
    if stage == "extension":
        return "intraday_extension_blocks_initial_probe"
    if stage == "repair":
        return "intraday_repair_blocks_initial_probe"
    return None


if __name__ == "__main__":
    main()
