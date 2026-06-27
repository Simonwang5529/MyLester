#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
if str(_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(_ROOT / "scripts"))

from last_week_shadowlive_30m_backtest import _fetch_30m_history
from mypeice.agents.investment.shadow_live.candidates import _merge_candidate_window_episodes
from mypeice.agents.investment.shadow_live.daily_selector_artifact import FORBIDDEN_DECISION_FIELDS
from mypeice.agents.investment.opportunity_tier import resolve_opportunity_tier

TOPN_CANDIDATE_WINDOW_N = 15
DEFAULT_POOL = _ROOT / "runtime" / "shadow_live" / "new_pool_60d_backtest" / "phase13_candidates.current_new_pool.json"
DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "shadow_live" / "phase13_current_cluster_backfill_40d"
NY = ZoneInfo("America/New_York")
UTC = ZoneInfo("UTC")


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill Phase13 current-cluster selector artifacts from a fixed pool.")
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--pool", default=str(DEFAULT_POOL))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--history-lookback-days", type=int, default=12)
    parser.add_argument(
        "--selector-mode",
        choices=[
            "current_cluster",
            "old_top3",
            "phase12e_original_30m",
            "phase12e_original_3d_lock",
            "phase12e_original_candidate_window",
            "phase12e_topn_candidate_window",
        ],
        default="current_cluster",
    )
    args = parser.parse_args()
    report = build_current_cluster_backfill(
        start=args.start,
        end=args.end,
        pool_path=Path(args.pool),
        output_dir=Path(args.output_dir),
        selector_mode=args.selector_mode,
        history_lookback_days=args.history_lookback_days,
    )
    print(json.dumps(report, indent=2, sort_keys=True))


def build_current_cluster_backfill(
    *,
    start: str,
    end: str,
    pool_path: Path,
    output_dir: Path,
    histories: dict[str, pd.DataFrame] | None = None,
    selector_mode: str = "current_cluster",
    history_lookback_days: int = 12,
) -> dict[str, Any]:
    if selector_mode not in {
        "current_cluster",
        "old_top3",
        "phase12e_original_30m",
        "phase12e_original_3d_lock",
        "phase12e_original_candidate_window",
        "phase12e_topn_candidate_window",
    }:
        raise ValueError(f"Unsupported selector_mode: {selector_mode}")
    output_dir.mkdir(parents=True, exist_ok=True)
    pool = _load_pool(pool_path)
    tickers = sorted(pool)
    if histories is None:
        fetch_start = (pd.Timestamp(start) - pd.Timedelta(days=max(0, int(history_lookback_days)))).date().isoformat()
        fetch_end = (pd.Timestamp(end) + pd.Timedelta(days=2)).date().isoformat()
        histories = _fetch_30m_history(tickers, fetch_start, fetch_end)

    snapshot_paths: list[str] = []
    daily_paths: set[str] = set()
    signal_rows = 0
    selected_counts: dict[str, int] = {}
    lock_state: dict[str, Any] = {}
    candidate_windows: dict[str, dict[str, Any]] = {}
    trading_days = _trading_days(start, end)
    for day_index, day in enumerate(trading_days):
        daily_window_symbols: set[str] | None = None
        candidate_window_day: str | None = None
        raw_scan_symbols: set[str] = set()
        scan_selected_symbols: set[str] = set()
        if selector_mode in {"phase12e_original_candidate_window", "phase12e_topn_candidate_window"}:
            first_ts = _regular_session_30m_utc(day)[0]
            daily_rows = _selector_rows_for_timestamp(
                first_ts,
                pool=pool,
                histories=histories,
                selector_mode="phase12e_original_30m",
            )
            if selector_mode == "phase12e_topn_candidate_window":
                today_symbols = _topn_candidate_window_symbols(daily_rows, n=TOPN_CANDIDATE_WINDOW_N)
            else:
                today_symbols = [
                    str(row.get("ticker") or "").upper()
                    for row in daily_rows
                    if row.get("daily_selected")
                ][:3]
            raw_scan_symbols = {str(ticker or "").upper() for ticker in today_symbols if str(ticker or "").strip()}
            retained_symbols = [
                ticker
                for ticker, window in candidate_windows.items()
                if _trading_days_elapsed(str(window.get("selected_at") or ""), day, trading_days)
                < int(window.get("review_window_trading_days") or 3)
            ]
            retained_window_map = {
                ticker: window
                for ticker, window in candidate_windows.items()
                if ticker in retained_symbols
            }
            candidate_windows, scan_selected_symbols = _merge_candidate_window_episodes(
                daily_scan_symbols=today_symbols,
                retained_symbols=retained_symbols,
                symbol_windows=retained_window_map,
                as_of=pd.Timestamp(day).date(),
                lock_days=3,
            )
            daily_window_symbols = set(candidate_windows)
            candidate_window_day = day
        for ts in _regular_session_30m_utc(day):
            locked_symbols = None
            lock_rebalance_day = None
            if selector_mode == "phase12e_original_3d_lock":
                if day_index % 3 == 0 or not lock_state.get("selected_symbols"):
                    rebalance_rows = _selector_rows_for_timestamp(
                        ts,
                        pool=pool,
                        histories=histories,
                        selector_mode="phase12e_original_30m",
                    )
                    lock_state = {
                        "rebalance_day": day,
                        "selected_symbols": [
                            str(row.get("ticker") or "").upper()
                            for row in rebalance_rows
                            if row.get("daily_selected")
                        ][:3],
                    }
                locked_symbols = set(lock_state.get("selected_symbols") or [])
                lock_rebalance_day = str(lock_state.get("rebalance_day") or day)
            if selector_mode in {"phase12e_original_candidate_window", "phase12e_topn_candidate_window"}:
                locked_symbols = daily_window_symbols or set()
                lock_rebalance_day = candidate_window_day
            rows = _selector_rows_for_timestamp(
                ts,
                pool=pool,
                histories=histories,
                selector_mode=selector_mode,
                locked_selected_symbols=locked_symbols,
                lock_rebalance_day=lock_rebalance_day,
                raw_scan_symbols=raw_scan_symbols,
                scan_selected_symbols=scan_selected_symbols,
            )
            if not rows:
                continue
            signal_rows += len(rows)
            selected_counts[day] = selected_counts.get(day, 0) + sum(1 for row in rows if row.get("daily_selected"))
            daily_path, snapshot_path = _write_snapshot(output_dir, day=day, generated_at=ts, rows=rows)
            daily_paths.add(str(daily_path))
            snapshot_paths.append(str(snapshot_path))

    source = (
        "backfilled_phase12e_topn_candidate_window"
        if selector_mode == "phase12e_topn_candidate_window"
        else
        "backfilled_phase12e_original_candidate_window"
        if selector_mode == "phase12e_original_candidate_window"
        else
        "backfilled_phase12e_original_3d_lock"
        if selector_mode == "phase12e_original_3d_lock"
        else "backfilled_phase12e_original_30m"
        if selector_mode == "phase12e_original_30m"
        else "backfilled_phase13_old_top3"
        if selector_mode == "old_top3"
        else "backfilled_phase13_current_cluster"
    )
    report = {
        "source": source,
        "selector_mode": selector_mode,
        "history_lookback_days": history_lookback_days,
        "pool_source": str(pool_path),
        "pool_size": len(pool),
        "unique_tickers": tickers,
        "start": start,
        "end": end,
        "selector_days": sorted({Path(path).stem.split("_")[2] for path in daily_paths}),
        "daily_overwrite_count": len(daily_paths),
        "selector_snapshot_count": len(snapshot_paths),
        "candidate_rows": signal_rows,
        "selected_counts_by_day": selected_counts,
        "output_dir": str(output_dir),
        "daily_selector_artifact_dir": str(output_dir / "daily_selector_artifacts"),
    }
    (output_dir / "current_cluster_backfill_report.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    (output_dir / "current_cluster_backfill_report.md").write_text(_markdown(report), encoding="utf-8")
    return report


def _load_pool(path: Path) -> dict[str, dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload if isinstance(payload, list) else payload.get("candidates", [])
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict) or not row.get("ticker"):
            continue
        ticker = str(row["ticker"]).upper()
        out[ticker] = dict(row)
    return out


def _topn_candidate_window_symbols(rows: list[dict[str, Any]], *, n: int) -> list[str]:
    """Return top-N ranked symbols without using top3-capped signal_state."""
    return [
        str(row.get("ticker") or "").upper()
        for row in sorted(rows, key=lambda r: int(r.get("rank") or 10**9))
        if row.get("ticker")
    ][:n]


def _selector_rows_for_timestamp(
    ts: datetime,
    *,
    pool: dict[str, dict[str, Any]],
    histories: dict[str, pd.DataFrame],
    selector_mode: str = "current_cluster",
    locked_selected_symbols: set[str] | None = None,
    lock_rebalance_day: str | None = None,
    raw_scan_symbols: set[str] | None = None,
    scan_selected_symbols: set[str] | None = None,
) -> list[dict[str, Any]]:
    scored: list[dict[str, Any]] = []
    for ticker, ref in pool.items():
        features = _features_at(ticker, histories.get(ticker), pd.Timestamp(ts))
        if features is None:
            continue
        scored.append({**ref, **features})
    if not scored:
        return []
    phase12e_formula_mode = selector_mode in {
        "phase12e_original_30m",
        "phase12e_original_3d_lock",
        "phase12e_original_candidate_window",
        "phase12e_topn_candidate_window",
    }
    if phase12e_formula_mode:
        scored = _apply_phase12e_original_short_horizon(scored)
        ranked = sorted(
            scored,
            key=lambda row: (
                -float(row.get("short_horizon_score") or 0.0),
                str(row["ticker"]),
            ),
        )
        if selector_mode in {"phase12e_original_3d_lock", "phase12e_original_candidate_window", "phase12e_topn_candidate_window"} and locked_selected_symbols is not None:
            selected_symbols = set(locked_selected_symbols)
        else:
            selected_symbols = {
                str(row["ticker"]).upper()
                for row in ranked
                if row.get("short_horizon_state") == "ACTIONABLE_SMALL_TRADE"
            }
            selected_symbols = {str(row["ticker"]).upper() for row in [row for row in ranked if str(row["ticker"]).upper() in selected_symbols][:3]}
    else:
        ranked = sorted(scored, key=lambda row: (-float(row["short_horizon_score"]), str(row["ticker"])))
    if selector_mode == "old_top3":
        selected_symbols = {str(row["ticker"]).upper() for row in ranked[:3]}
    elif selector_mode == "current_cluster":
        top_score = float(ranked[0]["short_horizon_score"])
        first_cluster_cutoff = max(58.0, top_score - 4.0)
        selected_symbols = {
            str(row["ticker"]).upper()
            for row in ranked
            if float(row["short_horizon_score"]) >= first_cluster_cutoff
        }
    if not selected_symbols:
        selected_symbols = {str(ranked[0]["ticker"]).upper()}

    rows: list[dict[str, Any]] = []
    raw_scan_set = {str(ticker or "").upper() for ticker in (raw_scan_symbols or set())}
    scan_selected_set = {str(ticker or "").upper() for ticker in (scan_selected_symbols or set())}
    for rank, row in enumerate(ranked, start=1):
        ticker = str(row["ticker"]).upper()
        selected = ticker in selected_symbols
        first_cluster = selected and selector_mode == "current_cluster"
        universe_tier = str(row.get("universe_tier") or "EXTENDED").upper()
        paper_trade_eligible = bool(row.get("paper_trade_eligible", universe_tier == "CORE"))
        watch_only = bool(row.get("watch_only", universe_tier != "CORE"))
        theme_cluster_pass = False if selector_mode in {
            "old_top3",
            "phase12e_original_30m",
            "phase12e_original_3d_lock",
            "phase12e_original_candidate_window",
        } else _theme_cluster_pass(row, ranked, selected_symbols)
        cluster_permission = selected if selector_mode == "old_top3" else first_cluster or theme_cluster_pass
        if phase12e_formula_mode:
            cluster_permission = selected
        extended_trade = universe_tier == "EXTENDED" and cluster_permission
        deployment_class = (
            "CORE_DEPLOYABLE"
            if paper_trade_eligible and not watch_only
            else "EXTENDED_ALPHA_QUALIFIED"
            if extended_trade
            else "EXTENDED_WATCH_ONLY"
        )
        initial_probe_eligible = bool(
            selected
            and row.get("entry_price") is not None
            and row.get("stop_price") is not None
            and float(row.get("liquidity_score") or 0.0) >= 45.0
            and (
                not phase12e_formula_mode
                or row.get("short_horizon_state") == "ACTIONABLE_SMALL_TRADE"
                or (selector_mode == "phase12e_original_3d_lock" and selected)
            )
        )
        probe_block_reason = (
            None
            if initial_probe_eligible
            else "selected_topn_candidate_window_not_execution_actionable"
            if selector_mode == "phase12e_topn_candidate_window" and selected
            else "not_topn_candidate_window_active"
            if selector_mode == "phase12e_topn_candidate_window"
            else "not_current_cluster_eligible"
        )
        out = {
            "ticker": ticker,
            "rank": rank,
            "rank_overall": rank,
            "selector_rank": rank,
            "first_cluster_flag": first_cluster,
            "cluster_id": "current_cluster_first_valid" if first_cluster else None,
            "theme_cluster_pass": theme_cluster_pass,
            "theme_cluster_score": row.get("theme_cluster_score"),
            "theme_cluster_reason": row.get("theme_cluster_reason"),
            "daily_selected": selected,
            "daily_eligible": selected,
            "signal_state": "ACTIONABLE_SMALL_TRADE" if initial_probe_eligible else "WATCH",
            "protocol_name": "risky_bucket_followthrough_protocol" if initial_probe_eligible else "diagnostic_only",
            "mapping_rule": (
                "backfilled_phase12e_topn_candidate_window_to_initial_probe"
                if initial_probe_eligible and selector_mode == "phase12e_topn_candidate_window"
                else "backfilled_phase12e_original_3d_lock_to_initial_probe"
                if initial_probe_eligible and selector_mode == "phase12e_original_3d_lock"
                else "backfilled_phase12e_original_candidate_window_to_initial_probe"
                if initial_probe_eligible and selector_mode == "phase12e_original_candidate_window"
                else "backfilled_phase12e_original_30m_to_initial_probe"
                if initial_probe_eligible and selector_mode == "phase12e_original_30m"
                else "backfilled_old_top3_to_initial_probe"
                if initial_probe_eligible and selector_mode == "old_top3"
                else "backfilled_current_cluster_to_initial_probe"
                if initial_probe_eligible
                else "backfilled_phase12e_original_3d_lock_watch"
                if selector_mode == "phase12e_original_3d_lock"
                else "backfilled_phase12e_original_candidate_window_watch"
                if selector_mode == "phase12e_original_candidate_window"
                else "backfilled_phase12e_topn_candidate_window_watch"
                if selector_mode == "phase12e_topn_candidate_window"
                else "backfilled_phase12e_original_30m_watch"
                if selector_mode == "phase12e_original_30m"
                else "backfilled_old_top3_watch"
                if selector_mode == "old_top3"
                else "backfilled_current_cluster_watch"
            ),
            "mapping_block_reason": None if initial_probe_eligible else "not_selected_or_missing_execution_fields",
            "execution_tier": "initial_probe" if initial_probe_eligible else "watch",
            "deployment_class": deployment_class,
            "deployment_block_reason": None if deployment_class != "EXTENDED_WATCH_ONLY" else "extended_not_in_current_cluster",
            "initial_probe_eligible": initial_probe_eligible,
            "initial_probe_block_reason": probe_block_reason,
            "short_horizon_score": round(float(row["short_horizon_score"]), 4),
            "short_horizon_state": row.get("short_horizon_state"),
            "short_horizon_components": row.get("short_horizon_components"),
            "opportunity_mode": row.get("opportunity_mode"),
            "opportunity_tier": row.get("opportunity_tier"),
            "tier_payload": row.get("tier_payload"),
            "unified_score_payload": row.get("unified_score_payload"),
            "active_factor_values": row.get("active_factor_values"),
            "world_model_context": row.get("world_model_context"),
            "score": round(float(row["short_horizon_score"]), 4),
            "raw_signal_source": (
                "phase12e_original_formula_30m"
                if phase12e_formula_mode
                else "backfilled_phase13_old_top3"
                if selector_mode == "old_top3"
                else "backfilled_phase13_current_cluster"
            ),
            "raw_signal_entry_date": lock_rebalance_day or ts.date().isoformat(),
            "raw_scan_hit_today": ticker in raw_scan_set,
            "scan_selected_today": ticker in scan_selected_set,
            "risk_bucket": _risk_bucket(row),
            "liquidity_score": round(float(row["liquidity_score"]), 4),
            "entry_price": round(float(row["entry_price"]), 4),
            "stop_price": round(float(row["stop_price"]), 4),
            "entry_state": row.get("entry_state"),
            "session_state": "regular_intraday",
            "universe_tier": universe_tier,
            "core_layer": row.get("core_layer"),
            "top3_eligible": bool(selected if selector_mode == "old_top3" else row.get("top3_eligible", universe_tier == "CORE")),
            "actionable_eligible": bool(row.get("actionable_eligible", True)),
            "paper_trade_eligible": paper_trade_eligible,
            "watch_only": watch_only,
            "core_deployable_eligible": bool(paper_trade_eligible and not watch_only),
            "initial_position_pct": 0.02,
            "add_position_pct": 0.0,
            "followthrough_add_eligible": False,
            "followthrough_block_reason": "add_not_allowed",
            "phase12e_compatibility_flag": False,
            "selector_source": (
                "backfilled_phase12e_topn_candidate_window"
                if selector_mode == "phase12e_topn_candidate_window"
                else "backfilled_phase12e_original_3d_lock"
                if selector_mode == "phase12e_original_3d_lock"
                else "backfilled_phase12e_original_candidate_window"
                if selector_mode == "phase12e_original_candidate_window"
                else "backfilled_phase12e_original_30m"
                if selector_mode == "phase12e_original_30m"
                else "backfilled_phase13_old_top3"
                if selector_mode == "old_top3"
                else "backfilled_phase13_current_cluster"
            ),
        }
        rows.append(out)
    return rows


def _features_at(ticker: str, df: pd.DataFrame | None, ts: pd.Timestamp) -> dict[str, Any] | None:
    if df is None or df.empty:
        return None
    frame = _normalized_frame(df)
    past = frame.loc[frame.index <= ts]
    if len(past) < 2:
        return None
    latest = past.iloc[-1]
    if past.index[-1].date() != ts.date():
        return None
    close = _value(latest, "Close", "close")
    if close is None or close <= 0:
        return None
    prev_1 = _price_lookback(frame, ts, days=1)
    prev_3 = _price_lookback(frame, ts, days=3)
    prev_5 = _price_lookback(frame, ts, days=5)
    prev_21 = _price_lookback(frame, ts, days=21)
    ret_1 = _return(close, prev_1)
    ret_3 = _return(close, prev_3)
    ret_5 = _return(close, prev_5)
    ret_21 = _return(close, prev_21)
    score = 50.0 + 120.0 * ret_1 + 80.0 * ret_3 + 40.0 * ret_5
    volume = _value(latest, "Volume", "volume") or 0.0
    avg_volume_20d = _average_volume(past, bars=13 * 20)
    volume_ratio_20d = volume / avg_volume_20d if avg_volume_20d > 0 else 1.0
    dollar_volume = close * volume
    liquidity_score = max(0.0, min(100.0, 35.0 + dollar_volume / 1_000_000.0 * 6.0))
    day_rows = past[past.index.date == ts.date()]
    day_low = _min_low(day_rows, fallback=close)
    recent_low = _min_low(past.tail(13), fallback=close)
    stop = min(close * 0.94, day_low * 0.995, recent_low * 0.995)
    return {
        "ticker": ticker,
        "entry_price": close,
        "stop_price": max(0.01, stop),
        "liquidity_score": liquidity_score,
        "short_horizon_score": max(0.0, min(100.0, score)),
        "return_1d": ret_1,
        "return_3d": ret_3,
        "return_5d": ret_5,
        "return_21d": ret_21,
        "volume_ratio_20d": volume_ratio_20d,
        "dollar_volume": dollar_volume,
        "intraday_volatility": max(0.0, (float(latest.get("High", latest.get("high", close))) - float(latest.get("Low", latest.get("low", close)))) / close),
        "entry_state": "constructive" if ret_1 >= 0 else "weak",
    }


def _apply_phase12e_original_short_horizon(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ret_3_values = [float(row.get("return_3d") or 0.0) for row in rows]
    ret_1_values = [float(row.get("return_1d") or 0.0) for row in rows]
    momentum_values = [_momentum_blend(row) for row in rows]
    sector_returns: dict[str, list[float]] = {}
    for row in rows:
        sector = _sector_key(row)
        sector_returns.setdefault(sector, []).append(float(row.get("return_3d") or 0.0))
    sector_avg = {sector: sum(values) / len(values) for sector, values in sector_returns.items() if values}

    output: list[dict[str, Any]] = []
    for row in rows:
        ret_3 = float(row.get("return_3d") or 0.0)
        ret_1 = float(row.get("return_1d") or 0.0)
        momentum = _momentum_blend(row)
        extension = _extension_profile(row)
        liquidity_score = float(row.get("liquidity_score") or 0.0)
        volatility_score = max(0.0, min(100.0, 75.0 - float(row.get("intraday_volatility") or 0.0) * 600.0))
        raw_momentum_score = _percentile_score(momentum, momentum_values)
        raw_rs_score = _percentile_score(ret_3, ret_3_values)
        adjusted_momentum_score = max(0.0, raw_momentum_score - extension["penalty"])
        adjusted_rs_score = max(0.0, raw_rs_score - extension["penalty"])
        selection_features = {
            "momentum_3d_score": adjusted_momentum_score,
            "rs_score": adjusted_rs_score,
            "raw_momentum_3d_score": raw_momentum_score,
            "raw_rs_score": raw_rs_score,
            "rs_delta_3d": ret_3,
            "flow_score": _percentile_score(sector_avg.get(_sector_key(row), 0.0), list(sector_avg.values())),
            "momentum_score": _percentile_score(ret_1, ret_1_values),
            "volatility_score": volatility_score,
            "liquidity_score": liquidity_score,
            "extension_score": extension["score"],
            "extension_penalty": extension["penalty"],
            "chasing_penalty_bucket": extension["bucket"],
        }
        unified_score_output = {
            "ranking_score": round(
                0.40 * selection_features["momentum_3d_score"]
                + 0.30 * selection_features["rs_score"]
                + 0.20 * selection_features["flow_score"]
                + 0.10 * liquidity_score,
                4,
            ),
            **selection_features,
        }
        context_payload = {
            "market_regime": row.get("market_regime") or "Neutral",
            "catalyst_present": False,
            "catalyst_score": 50.0,
            "event_ids": [],
            "adverse_event": False,
        }
        tier = resolve_opportunity_tier(
            ticker=str(row.get("ticker") or ""),
            unified_score_output=unified_score_output,
            context_payload=context_payload,
            selection_features=selection_features,
            risk_inputs={},
            core_universe={str(item.get("ticker") or "").upper() for item in rows if str(item.get("universe_tier") or "").upper() == "CORE"},
        )
        active_factor_values = {
            "momentum": selection_features.get("momentum_3d_score"),
            "rs_score": selection_features.get("rs_score"),
            "flow_score": selection_features.get("flow_score"),
            "liquidity": selection_features.get("liquidity_score"),
            "volatility_score": selection_features.get("volatility_score"),
            "event_quality": context_payload.get("catalyst_score"),
            "extension_score": selection_features.get("extension_score"),
            "extension_penalty": selection_features.get("extension_penalty"),
            "chasing_penalty_bucket": selection_features.get("chasing_penalty_bucket"),
        }
        unified_with_tier = {**unified_score_output, **tier}
        enriched = dict(row)
        enriched.update(
            {
                "short_horizon_state": tier.get("short_horizon_state"),
                "short_horizon_score": tier.get("short_horizon_score"),
                "short_horizon_components": tier.get("short_horizon_components"),
                "opportunity_tier": tier.get("opportunity_tier"),
                "opportunity_mode": tier.get("opportunity_mode"),
                "opportunity_mode_eligible": tier.get("opportunity_mode_eligible"),
                "tier_payload": tier,
                "unified_score_payload": unified_with_tier,
                "active_factor_values": active_factor_values,
                "world_model_context": {
                    "recent_events": [],
                    "market_regime": context_payload.get("market_regime"),
                    "context_flags": [],
                },
                "phase12e_formula_inputs": {
                    key: round(float(value), 4) if isinstance(value, (int, float)) else value
                    for key, value in selection_features.items()
                },
            }
        )
        output.append(enriched)
    return output


def _momentum_blend(row: dict[str, Any]) -> float:
    ret_1 = float(row.get("return_1d") or 0.0)
    ret_3 = float(row.get("return_3d") or 0.0)
    ret_5 = float(row.get("return_5d") or ret_3)
    return 0.20 * ret_1 + 0.50 * ret_3 + 0.30 * ret_5


def _extension_profile(row: dict[str, Any]) -> dict[str, Any]:
    ret_5 = float(row.get("return_5d") or 0.0)
    ret_21 = float(row.get("return_21d") or 0.0)
    vol_ratio = float(row.get("volume_ratio_20d") or 1.0)
    bucket = _chasing_penalty_bucket(ret_5, ret_21, vol_ratio)
    penalties = {
        "severe_21d_extension_no_volume": 40.0,
        "severe_5d_extension_no_volume": 28.0,
        "extended_21d": 18.0,
        "extended_5d": 12.0,
        "none": 0.0,
    }
    score = max(0.0, min(100.0, ret_5 * 400.0 + ret_21 * 140.0 - max(0.0, vol_ratio - 1.0) * 20.0))
    return {
        "bucket": bucket,
        "score": round(score, 4),
        "penalty": penalties.get(bucket, 0.0),
    }


def _chasing_penalty_bucket(ret_5d: float, ret_21d: float, vol_ratio: float) -> str:
    if ret_21d > 0.35 and vol_ratio < 1.5:
        return "severe_21d_extension_no_volume"
    if ret_5d > 0.12 and vol_ratio < 1.2:
        return "severe_5d_extension_no_volume"
    if ret_21d > 0.30:
        return "extended_21d"
    if ret_5d > 0.08:
        return "extended_5d"
    return "none"


def _average_volume(frame: pd.DataFrame, *, bars: int) -> float:
    tail = frame.tail(max(1, bars))
    column = "Volume" if "Volume" in tail.columns else "volume" if "volume" in tail.columns else None
    if column is None:
        return 0.0
    values = pd.to_numeric(tail[column], errors="coerce")
    values = values[values > 0]
    return float(values.mean()) if not values.empty else 0.0


def _min_low(frame: pd.DataFrame, *, fallback: float) -> float:
    if frame.empty:
        return fallback
    column = "Low" if "Low" in frame.columns else "low" if "low" in frame.columns else None
    if column is None:
        return fallback
    values = pd.to_numeric(frame[column], errors="coerce").dropna()
    return float(values.min()) if not values.empty else fallback


def _sector_key(row: dict[str, Any]) -> str:
    return str(row.get("sector") or row.get("core_layer") or row.get("universe_tier") or "UNKNOWN")


def _percentile_score(value: float, values: list[float]) -> float:
    if not values:
        return 50.0
    less = sum(1 for item in values if item < value)
    equal = sum(1 for item in values if item == value)
    rank = (less + 0.5 * equal) / len(values)
    return round(max(0.0, min(100.0, 100.0 * rank)), 4)


def _normalized_frame(df: pd.DataFrame) -> pd.DataFrame:
    frame = df.copy()
    if isinstance(frame.columns, pd.MultiIndex):
        frame.columns = [col[0] if isinstance(col, tuple) else col for col in frame.columns]
    frame.index = pd.to_datetime(frame.index, utc=True, errors="coerce")
    frame = frame.loc[~frame.index.isna()].sort_index()
    return frame


def _price_lookback(frame: pd.DataFrame, ts: pd.Timestamp, *, days: int) -> float | None:
    target = ts - pd.Timedelta(days=days)
    past = frame.loc[frame.index <= target]
    if past.empty:
        return None
    return _value(past.iloc[-1], "Close", "close")


def _return(current: float, previous: float | None) -> float:
    if previous in (None, 0):
        return 0.0
    return float(current) / float(previous) - 1.0


def _value(row: pd.Series, *names: str) -> float | None:
    for name in names:
        if name in row and pd.notna(row[name]):
            return float(row[name])
    return None


def _risk_bucket(row: dict[str, Any]) -> str:
    score = float(row.get("short_horizon_score") or 0.0)
    if score >= 85:
        return "very_high_momentum"
    if score >= 75:
        return "normal"
    return "watch"


def _theme_cluster_pass(row: dict[str, Any], ranked: list[dict[str, Any]], selected_symbols: set[str]) -> bool:
    sector = row.get("sector") or row.get("core_layer") or row.get("universe_tier")
    ticker = str(row.get("ticker") or "").upper()
    if ticker in selected_symbols:
        return False
    if sector is None:
        return False
    same = [
        peer for peer in ranked[:12]
        if (peer.get("sector") or peer.get("core_layer") or peer.get("universe_tier")) == sector
        and str(peer.get("ticker") or "").upper() in selected_symbols
    ]
    return bool(len(same) >= 2 and float(row.get("short_horizon_score") or 0.0) >= 62.0)


def _write_snapshot(output_dir: Path, *, day: str, generated_at: datetime, rows: list[dict[str, Any]]) -> tuple[Path, Path]:
    artifact_dir = output_dir / "daily_selector_artifacts"
    snapshot_dir = artifact_dir / "snapshots"
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    source = str(rows[0].get("selector_source") or "backfilled_phase13_current_cluster") if rows else "backfilled_phase13_current_cluster"
    selector_model = (
        "phase12e_top15_candidate_window_backfill"
        if source == "backfilled_phase12e_topn_candidate_window"
        else
        "phase12e_original_formula_candidate_window_backfill"
        if source == "backfilled_phase12e_original_candidate_window"
        else
        "phase12e_original_formula_3d_lock_backfill"
        if source == "backfilled_phase12e_original_3d_lock"
        else "phase12e_original_formula_30m_backfill"
        if source == "backfilled_phase12e_original_30m"
        else "phase13_old_top3_backfill"
        if source == "backfilled_phase13_old_top3"
        else "phase13_current_cluster_backfill"
    )
    payload = {
        "artifact_type": "phase13_live_daily_selector",
        "selector_model": selector_model,
        "as_of": day,
        "generated_at": generated_at.isoformat(),
        "source": source,
        "pit_decision_fields_only": True,
        "forbidden_fields_removed": list(FORBIDDEN_DECISION_FIELDS),
        "stored_rows": len(rows),
        "candidate_count": len(rows),
        "skipped_count": 0,
        "rows": [{key: value for key, value in row.items() if key not in FORBIDDEN_DECISION_FIELDS} for row in rows],
        "skipped_preview": [],
    }
    daily_path = artifact_dir / f"daily_selector_{day}.json"
    snapshot_path = snapshot_dir / f"daily_selector_{day}_{generated_at.strftime('%H%M%S%f')}.json"
    text = json.dumps(payload, indent=2, sort_keys=True)
    daily_path.write_text(text, encoding="utf-8")
    snapshot_path.write_text(text, encoding="utf-8")
    return daily_path, snapshot_path


def _trading_days(start: str, end: str) -> list[str]:
    return [day.date().isoformat() for day in pd.date_range(start=start, end=end, freq="B")]


def _trading_days_elapsed(entry_date: str, as_of: str, trading_days: list[str]) -> int:
    try:
        entry_idx = trading_days.index(entry_date)
        as_of_idx = trading_days.index(as_of)
    except ValueError:
        return 0
    return max(0, as_of_idx - entry_idx)


def _regular_session_30m_utc(day: str) -> list[datetime]:
    local_date = pd.Timestamp(day).date()
    start = datetime.combine(local_date, time(9, 30), tzinfo=NY)
    return [(start + pd.Timedelta(minutes=30 * offset)).astimezone(UTC) for offset in range(13)]


def _markdown(report: dict[str, Any]) -> str:
    return "\n".join(
        [
            "# Phase13 Current Cluster Backfill",
            "",
            f"- source: `{report['source']}`",
            f"- selector_mode: `{report.get('selector_mode')}`",
            f"- pool size: `{report['pool_size']}`",
            f"- selector snapshots: `{report['selector_snapshot_count']}`",
            f"- candidate rows: `{report['candidate_rows']}`",
            f"- daily overwrites: `{report['daily_overwrite_count']}`",
        ]
    ) + "\n"


if __name__ == "__main__":
    main()
