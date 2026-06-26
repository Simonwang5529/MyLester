#!/usr/bin/env python3
"""Build Phase13 formal artifacts using rich factor inputs from full_agent_replay.

For days covered by full_agent_replay, uses agent-computed momentum/rs/flow/thesis/rotation
instead of pure OHLC percentiles. Falls back to OHLC for uncovered days.

Output format is identical to phase13_top15_candidate_window_backfill_formal_* so the
same run_phase13_artifact_shadow_replay.py sweep can be run directly.
"""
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
from build_phase13_current_cluster_backfill import (
    _features_at,
    _apply_phase12e_original_short_horizon,
    _topn_candidate_window_symbols,
    _trading_days,
    _regular_session_30m_utc,
    _write_snapshot,
    _risk_bucket,
    _normalized_frame,
    _value,
    TOPN_CANDIDATE_WINDOW_N,
)

NY = ZoneInfo("America/New_York")
UTC = ZoneInfo("UTC")

DEFAULT_REPLAY = _ROOT / "runtime" / "core_extended_split_2024_2026" / "full_agent_replay_2018_2026.json"
DEFAULT_POOL = _ROOT / "runtime" / "shadow_live" / "new_pool_60d_backtest" / "phase13_candidates.current_new_pool.json"
DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "shadow_live" / "phase13_rich_input_backfill_20260429_20260612"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Phase13 rich-input artifacts from full_agent_replay.")
    parser.add_argument("--start", default="2026-04-29")
    parser.add_argument("--end", default="2026-06-12")
    parser.add_argument("--replay", default=str(DEFAULT_REPLAY))
    parser.add_argument("--pool", default=str(DEFAULT_POOL))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--history-lookback-days", type=int, default=12)
    parser.add_argument("--real-market-regime", action="store_true",
                        help="Derive market_regime from QQQ daily price/SMA20 instead of fixed Neutral.")
    args = parser.parse_args()
    report = build_rich_input_backfill(
        start=args.start,
        end=args.end,
        replay_path=Path(args.replay),
        pool_path=Path(args.pool),
        output_dir=Path(args.output_dir),
        history_lookback_days=args.history_lookback_days,
        real_market_regime=args.real_market_regime,
    )
    print(json.dumps(report, indent=2, sort_keys=True))


def build_rich_input_backfill(
    *,
    start: str,
    end: str,
    replay_path: Path,
    pool_path: Path,
    output_dir: Path,
    histories: dict[str, pd.DataFrame] | None = None,
    history_lookback_days: int = 12,
    real_market_regime: bool = False,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    pool = _load_pool(pool_path)
    tickers = sorted(pool)

    print(f"Loading full_agent_replay from {replay_path}...", file=sys.stderr)
    replay_index = _build_replay_index(replay_path)
    replay_dates = sorted(replay_index.keys())
    print(f"  {len(replay_dates)} dates in replay, {sum(len(v) for v in replay_index.values())} rows", file=sys.stderr)

    if histories is None:
        fetch_start = (pd.Timestamp(start) - pd.Timedelta(days=max(0, int(history_lookback_days)))).date().isoformat()
        fetch_end = (pd.Timestamp(end) + pd.Timedelta(days=2)).date().isoformat()
        print(f"Fetching 30m histories for {len(tickers)} tickers...", file=sys.stderr)
        histories = _fetch_30m_history(tickers, fetch_start, fetch_end)

    regime_by_day: dict[str, str] = {}
    if real_market_regime:
        regime_by_day = _derive_daily_regimes(start, end)
        risk_off_days = [d for d, r in regime_by_day.items() if r == "Risk Off"]
        print(f"Real market_regime: {len(risk_off_days)} Risk Off days: {risk_off_days}", file=sys.stderr)

    snapshot_paths: list[str] = []
    daily_paths: set[str] = set()
    signal_rows = 0
    selected_counts: dict[str, int] = {}
    candidate_windows: dict[str, dict[str, Any]] = {}
    rich_days = 0
    fallback_days = 0

    trading_days = _trading_days(start, end)
    for day in trading_days:
        day_replay = replay_index.get(day, {})
        use_rich = bool(day_replay)
        if use_rich:
            rich_days += 1
        else:
            fallback_days += 1

        first_ts = _regular_session_30m_utc(day)[0]

        # Score all tickers for this day
        scored = _score_tickers_for_day(
            day=day,
            ts=first_ts,
            pool=pool,
            histories=histories,
            day_replay=day_replay,
            market_regime=regime_by_day.get(day, "Neutral"),
        )
        if not scored:
            continue

        # Rank by short_horizon_score descending
        ranked = sorted(scored, key=lambda r: (-float(r.get("short_horizon_score") or 0.0), str(r["ticker"])))

        # Top-15 candidate window (same as formal artifacts)
        today_symbols = _topn_candidate_window_symbols(ranked, n=TOPN_CANDIDATE_WINDOW_N)
        raw_scan_symbols = set(today_symbols)

        retained_symbols = [
            ticker
            for ticker, window in candidate_windows.items()
            if _trading_days_elapsed(str(window.get("selected_at") or ""), day, trading_days) < int(window.get("review_window_trading_days") or 3)
        ]
        retained_window_map = {t: w for t, w in candidate_windows.items() if t in retained_symbols}
        candidate_windows, scan_selected_symbols = _merge_candidate_window_episodes(
            daily_scan_symbols=today_symbols,
            retained_symbols=retained_symbols,
            symbol_windows=retained_window_map,
            as_of=pd.Timestamp(day).date(),
            lock_days=3,
        )
        daily_window_symbols = set(candidate_windows)

        for ts in _regular_session_30m_utc(day):
            rows = _build_snapshot_rows(
                ts=ts,
                day=day,
                ranked=ranked,
                daily_window_symbols=daily_window_symbols,
                raw_scan_symbols=raw_scan_symbols,
                scan_selected_symbols=scan_selected_symbols,
                pool=pool,
                histories=histories,
            )
            if not rows:
                continue
            signal_rows += len(rows)
            selected_counts[day] = selected_counts.get(day, 0) + sum(1 for r in rows if r.get("daily_selected"))
            daily_path, snapshot_path = _write_snapshot(output_dir, day=day, generated_at=ts, rows=rows)
            daily_paths.add(str(daily_path))
            snapshot_paths.append(str(snapshot_path))

    report = {
        "source": "phase13_rich_input_full_agent_replay",
        "replay_path": str(replay_path),
        "pool_source": str(pool_path),
        "pool_size": len(pool),
        "start": start,
        "end": end,
        "rich_input_days": rich_days,
        "ohlc_fallback_days": fallback_days,
        "selector_days": sorted({Path(p).stem.split("_")[2] for p in daily_paths}),
        "selector_snapshot_count": len(snapshot_paths),
        "candidate_rows": signal_rows,
        "selected_counts_by_day": selected_counts,
        "output_dir": str(output_dir),
    }
    (output_dir / "rich_input_backfill_report.json").write_text(json.dumps(report, indent=2, sort_keys=True))
    return report


def _build_replay_index(replay_path: Path) -> dict[str, dict[str, dict[str, Any]]]:
    """Build index: date → ticker → row."""
    data = json.loads(replay_path.read_text(encoding="utf-8"))
    rows = data.get("scorecard_rows") or []
    index: dict[str, dict[str, dict[str, Any]]] = {}
    for row in rows:
        date = str(row.get("date") or "")
        ticker = str(row.get("ticker") or "").upper()
        if not date or not ticker:
            continue
        index.setdefault(date, {})[ticker] = row
    return index


def _score_tickers_for_day(
    *,
    day: str,
    ts: datetime,
    pool: dict[str, dict[str, Any]],
    histories: dict[str, pd.DataFrame],
    day_replay: dict[str, dict[str, Any]],
    market_regime: str = "Neutral",
) -> list[dict[str, Any]]:
    """Score all pool tickers for a given day, using rich inputs where available."""
    ohlc_features: dict[str, dict[str, Any]] = {}
    for ticker, ref in pool.items():
        feat = _features_at(ticker, histories.get(ticker), pd.Timestamp(ts))
        if feat is not None:
            ohlc_features[ticker] = feat

    if not ohlc_features:
        return []

    rich_rows: list[dict[str, Any]] = []
    fallback_rows: list[dict[str, Any]] = []
    for ticker, ohlc in ohlc_features.items():
        ref = pool.get(ticker, {})
        replay_row = day_replay.get(ticker)
        if replay_row:
            rich_rows.append(_merge_rich_features(ticker=ticker, ohlc=ohlc, replay_row=replay_row, ref=ref))
        else:
            fallback_rows.append({**ref, **ohlc})

    scored_rich = _apply_rich_short_horizon(rich_rows, market_regime=market_regime) if rich_rows else []
    scored_fallback = _apply_phase12e_original_short_horizon(fallback_rows) if fallback_rows else []

    return scored_rich + scored_fallback


def _apply_rich_short_horizon(rows: list[dict[str, Any]], *, market_regime: str = "Neutral") -> list[dict[str, Any]]:
    """Score rows using rich AFV values directly — no OHLC percentile recompute.

    Pure-computation mode: only price/volume-derived factors (momentum, rs, flow,
    liquidity, volatility) are used. World-model/news factors (thesis_score,
    rotation_alignment, event_quality, predictive_signal_score, regime_fit_score,
    catalyst signals) are excluded to reduce noise.
    """
    core_universe = {str(r.get("ticker") or "").upper() for r in rows if str(r.get("universe_tier") or "").upper() == "CORE"}
    output: list[dict[str, Any]] = []
    for row in rows:
        # Pure price/volume-derived scores (agent-computed, 0-100 percentile-equivalent)
        momentum = _safe_float(row.get("momentum_3d_score"), 50.0)
        rs = _safe_float(row.get("rs_score"), 50.0)
        flow = _safe_float(row.get("flow_score"), 50.0)
        liquidity = _safe_float(row.get("liquidity_score"), 50.0)
        volatility = _safe_float(row.get("volatility_score"), 50.0)

        capital_flow = _safe_float(row.get("capital_flow_score"), 50.0)
        rotation = _safe_float(row.get("rotation_alignment_score"), 50.0)
        regime_fit = _safe_float(row.get("regime_fit_score"), 50.0)

        # Data-driven factors only — news/LLM factors (thesis, event_quality) excluded
        selection_features = {
            "momentum_3d_score": momentum,
            "rs_score": rs,
            "flow_score": flow,
            "liquidity_score": liquidity,
            "volatility_score": volatility,
            "capital_flow_score": capital_flow,
            "rotation_alignment_score": rotation,
        }
        selection_features = {k: v for k, v in selection_features.items() if v is not None}
        unified_score_output = {
            "ranking_score": round(0.40 * momentum + 0.30 * rs + 0.20 * flow + 0.10 * liquidity, 4),
            **selection_features,
        }
        context_payload = {
            "market_regime": market_regime,
            "catalyst_present": False,
            "catalyst_score": 50.0,
            "event_ids": [],
            "adverse_event": False,
        }
        risk_inputs: dict[str, Any] = {}
        if market_regime == "Risk Off":
            risk_inputs["macro_risk"] = {"level": "high", "reason": "Risk Off regime active."}
        tier = resolve_opportunity_tier(
            ticker=str(row.get("ticker") or ""),
            unified_score_output=unified_score_output,
            context_payload=context_payload,
            selection_features=selection_features,
            risk_inputs=risk_inputs,
            core_universe=core_universe,
        )
        active_factor_values = {
            "momentum": momentum,
            "rs_score": rs,
            "flow_score": flow,
            "liquidity": liquidity,
            "volatility_score": volatility,
            "capital_flow_score": capital_flow,
            "rotation_alignment": rotation,
            "regime_fit_score": regime_fit,
            "extension_score": _safe_float(row.get("extension_score"), 0.0),
            "extension_penalty": 0.0,
            "chasing_penalty_bucket": "none",
        }
        enriched = dict(row)
        enriched.update({
            "short_horizon_state": tier.get("short_horizon_state"),
            "short_horizon_score": tier.get("short_horizon_score"),
            "short_horizon_components": tier.get("short_horizon_components"),
            "opportunity_tier": tier.get("opportunity_tier"),
            "opportunity_mode": tier.get("opportunity_mode"),
            "tier_payload": tier,
            "unified_score_payload": {**unified_score_output, **tier},
            "active_factor_values": active_factor_values,
            "world_model_context": {"market_regime": context_payload.get("market_regime"), "recent_events": [], "context_flags": []},
        })
        output.append(enriched)
    return output


def _merge_rich_features(
    *,
    ticker: str,
    ohlc: dict[str, Any],
    replay_row: dict[str, Any],
    ref: dict[str, Any],
) -> dict[str, Any]:
    """Replace OHLC-derived factor scores with rich agent replay values."""
    afv = replay_row.get("active_factor_values") or {}
    pf = replay_row.get("price_features") or {}

    # Rich factor scores (agent-computed, not OHLC percentiles)
    momentum = _safe_float(afv.get("momentum"), ohlc.get("return_3d", 0.0) * 100 + 50)
    rs = _safe_float(afv.get("relative_strength"), 50.0)
    flow = _safe_float(afv.get("sector_flow") or afv.get("industry_flow"), 50.0)

    # Pure-computation mode: only price/volume/flow data-derived factors.
    # News/LLM factors (thesis_score, event_quality) are excluded.
    # capital_flow_score = RS + volume + A/D composite → data, include.
    # rotation_alignment = style/industry rotation → data, include.
    # regime_fit_score = regime router pipeline score → algorithm, include.
    capital_flow = _safe_float(afv.get("capital_flow_score"), 50.0)
    rotation = _safe_float(afv.get("rotation_alignment"), 50.0)
    regime_fit = _safe_float(afv.get("regime_fit_score"), 50.0)

    merged = {
        **ref,
        **ohlc,  # entry_price, stop_price, liquidity_score from OHLC
        # Rich price/volume factor overrides (selection_features keys)
        "momentum_3d_score": momentum,
        "rs_score": rs,
        "flow_score": flow,
        "capital_flow_score": capital_flow,
        "rotation_alignment_score": rotation,
        "regime_fit_score": regime_fit,
        # Keep OHLC returns for fallback/extension calculations
        "return_5d_raw": _safe_float(pf.get("return_5d"), ohlc.get("return_5d")),
        "return_21d_raw": _safe_float(pf.get("return_21d"), ohlc.get("return_21d")),
        "_rich_input": True,
    }
    return merged


def _build_snapshot_rows(
    *,
    ts: datetime,
    day: str,
    ranked: list[dict[str, Any]],
    daily_window_symbols: set[str],
    raw_scan_symbols: set[str],
    scan_selected_symbols: set[str],
    pool: dict[str, dict[str, Any]],
    histories: dict[str, pd.DataFrame],
) -> list[dict[str, Any]]:
    """Build the rows list for a single 30m snapshot."""
    rows: list[dict[str, Any]] = []
    for rank, row in enumerate(ranked, start=1):
        ticker = str(row["ticker"]).upper()
        ref = pool.get(ticker, {})
        universe_tier = str(ref.get("universe_tier") or row.get("universe_tier") or "EXTENDED").upper()
        paper_trade_eligible = bool(ref.get("paper_trade_eligible", universe_tier == "CORE"))
        watch_only = bool(ref.get("watch_only", universe_tier != "CORE"))

        selected = ticker in daily_window_symbols
        initial_probe_eligible = bool(
            selected
            and row.get("entry_price") is not None
            and row.get("stop_price") is not None
            and float(row.get("liquidity_score") or 0.0) >= 45.0
            and row.get("short_horizon_state") == "ACTIONABLE_SMALL_TRADE"
        )
        # High-score tier: selection_score_v2 >= 87.9 (top ~20% of ACTIONABLE) → 20% size
        # Normal core tier → 15% size; both use CORE pool eligibility
        tier_payload = row.get("tier_payload") or {}
        score_v2 = float(tier_payload.get("selection_score_v2") or 0.0)
        high_score = paper_trade_eligible and not watch_only and score_v2 >= 87.9
        if high_score:
            deployment_class = "EXTENDED_ALPHA_QUALIFIED"
        elif paper_trade_eligible and not watch_only:
            deployment_class = "CORE_DEPLOYABLE"
        else:
            deployment_class = "EXTENDED_WATCH_ONLY"
        out = {
            "ticker": ticker,
            "rank": rank,
            "rank_overall": rank,
            "selector_rank": rank,
            "first_cluster_flag": False,
            "cluster_id": None,
            "theme_cluster_pass": False,
            "theme_cluster_score": None,
            "theme_cluster_reason": None,
            "daily_selected": selected,
            "daily_eligible": selected,
            "signal_state": "ACTIONABLE_SMALL_TRADE" if initial_probe_eligible else "WATCH",
            "shadow_signal_state": "ACTIONABLE_SMALL_TRADE" if initial_probe_eligible else "WATCH",
            "protocol_name": "risky_bucket_followthrough_protocol" if initial_probe_eligible else "diagnostic_only",
            "shadow_protocol_name": "risky_bucket_followthrough_protocol" if initial_probe_eligible else "diagnostic_only",
            "mapping_rule": "rich_input_topn_candidate_window_to_initial_probe" if initial_probe_eligible else "rich_input_topn_candidate_window_watch",
            "mapping_block_reason": None if initial_probe_eligible else "not_selected_or_missing_execution_fields",
            "execution_tier": "initial_probe" if initial_probe_eligible else "watch",
            "deployment_class": deployment_class,
            "deployment_block_reason": None if deployment_class != "EXTENDED_WATCH_ONLY" else "extended_not_in_current_cluster",
            "initial_probe_eligible": initial_probe_eligible,
            "initial_probe_block_reason": None if initial_probe_eligible else "not_topn_candidate_window_active",
            "paper_trade_eligible": paper_trade_eligible,
            "watch_only": watch_only,
            "core_deployable_eligible": bool(paper_trade_eligible and not watch_only),
            "short_horizon_score": round(float(row.get("short_horizon_score") or 0.0), 4),
            "short_horizon_state": row.get("short_horizon_state"),
            "short_horizon_components": row.get("short_horizon_components"),
            "opportunity_mode": row.get("opportunity_mode"),
            "opportunity_tier": row.get("opportunity_tier"),
            "tier_payload": row.get("tier_payload"),
            "unified_score_payload": row.get("unified_score_payload"),
            "active_factor_values": row.get("active_factor_values"),
            "world_model_context": row.get("world_model_context"),
            "score": round(float(row.get("short_horizon_score") or 0.0), 4),
            "selector_score": round(float(row.get("short_horizon_score") or 0.0), 4),
            "raw_signal_source": "rich_input_full_agent_replay" if row.get("_rich_input") else "ohlc_fallback",
            "raw_signal_entry_date": day,
            "raw_scan_hit_today": ticker in raw_scan_symbols,
            "scan_selected_today": ticker in scan_selected_symbols,
            "risk_bucket": _risk_bucket(row),
            "liquidity_score": round(float(row.get("liquidity_score") or 0.0), 4),
            "entry_price": round(float(row["entry_price"]), 4) if row.get("entry_price") else None,
            "stop_price": round(float(row["stop_price"]), 4) if row.get("stop_price") else None,
            "entry_state": row.get("entry_state"),
            "session_state": "regular_intraday",
            "universe_tier": universe_tier,
            "core_layer": ref.get("core_layer"),
            "top3_eligible": bool(universe_tier == "CORE"),
            "actionable_eligible": True,
            "initial_position_pct": 0.02,
            "add_position_pct": 0.0,
            "followthrough_add_eligible": False,
            "followthrough_block_reason": "add_not_allowed",
            "phase12e_compatibility_flag": True,
            "selector_source": "rich_input_full_agent_replay",
        }
        rows.append(out)
    return rows


def _load_pool(path: Path) -> dict[str, dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload if isinstance(payload, list) else payload.get("candidates", [])
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict) or not row.get("ticker"):
            continue
        out[str(row["ticker"]).upper()] = dict(row)
    return out


def _trading_days_elapsed(entry_date: str, as_of: str, trading_days: list[str]) -> int:
    try:
        i_entry = trading_days.index(entry_date)
        i_as_of = trading_days.index(as_of)
        return max(0, i_as_of - i_entry)
    except ValueError:
        return 0


def _derive_daily_regimes(start: str, end: str) -> dict[str, str]:
    """Download QQQ daily OHLC and derive market_regime for each trading day in [start, end]."""
    import yfinance as yf
    from mypeice.agents.investment.market_regime import derive_market_regime

    fetch_start = (pd.Timestamp(start) - pd.Timedelta(days=40)).date().isoformat()
    fetch_end = (pd.Timestamp(end) + pd.Timedelta(days=1)).date().isoformat()
    df = yf.download("QQQ", start=fetch_start, end=fetch_end, interval="1d", progress=False, auto_adjust=True)
    if df.empty:
        print("WARNING: yfinance returned empty QQQ data — all days default to Neutral", file=sys.stderr)
        return {}
    closes = df[["Close"]].copy()
    closes.columns = ["close"]
    closes["pct_chg"] = closes["close"].pct_change() * 100
    closes["sma20"] = closes["close"].rolling(20).mean()
    closes["vs_sma20"] = (closes["close"] - closes["sma20"]) / closes["sma20"] * 100
    result: dict[str, str] = {}
    for d, row in closes.iterrows():
        ds = str(d)[:10]
        if ds < start or ds > end:
            continue
        if pd.isna(row["pct_chg"]) or pd.isna(row["vs_sma20"]):
            continue
        result[ds] = derive_market_regime(float(row["pct_chg"]), float(row["vs_sma20"]))
    return result


def _safe_float(value: Any, default: float = 50.0) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


if __name__ == "__main__":
    main()
