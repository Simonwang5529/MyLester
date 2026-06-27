"""
Phase 8 - Execution Path Attribution Audit.

Audit-only methodology:
- build a richer candidate panel on top of the 24m replay artifact
- attribute selected-trade advantage to workflow stages, post-ranking gates,
  exposure concentration, entry timing, and holding-path effects
- keep production ranking, deployment, and exit logic unchanged
"""

from __future__ import annotations

import csv
import json
import math
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from run_real_month_news_backtest import _fetch_prices

import run_production_workflow_replay as replay
from mypeice.agents.investment.portfolio_construction import construction_candidate_pool_size
from mypeice.agents.investment.prices import PriceService


REPO_ROOT = Path(__file__).resolve().parent.parent
RAW_REPLAY = REPO_ROOT / "full_agent_replay_24m.json"
PANEL_CACHE = REPO_ROOT / "tmp" / "phase8_execution_candidate_panel.json"

OUT_PANEL = REPO_ROOT / "funnel_candidate_panel.csv"
OUT_FUNNEL_CSV = REPO_ROOT / "funnel_gate_attribution.csv"
OUT_FUNNEL_JSON = REPO_ROOT / "funnel_gate_summary.json"
OUT_NEAR_MISS_CSV = REPO_ROOT / "rejected_trade_counterfactual.csv"
OUT_NEAR_MISS_JSON = REPO_ROOT / "rejected_trade_counterfactual_summary.json"
OUT_GATE_KNOCKOUT = REPO_ROOT / "gate_knockout_replay.json"
OUT_EXPOSURE = REPO_ROOT / "exposure_attribution_report.json"
OUT_ENTRY_TIMING = REPO_ROOT / "entry_timing_audit.json"
OUT_HOLDING = REPO_ROOT / "holding_path_attribution.json"
OUT_TRADE_PATH = REPO_ROOT / "trade_path_panel.csv"
OUT_INTERACTION = REPO_ROOT / "execution_interaction_report.json"
OUT_VERDICT = REPO_ROOT / "execution_path_verdict.json"
OUT_AUDIT_JSON = REPO_ROOT / "phase8_execution_path_audit.json"
OUT_AUDIT_MD = REPO_ROOT / "phase8_execution_path_audit_report.md"

TICKER_PROFILES: dict[str, dict[str, Any]] = {
    "NVDA": {"sector": "Semis", "industry": "AI Semiconductors", "market_cap_bucket": "mega_cap"},
    "MSFT": {"sector": "Software", "industry": "Cloud Software", "market_cap_bucket": "mega_cap"},
    "GOOGL": {"sector": "Internet", "industry": "Internet Platforms", "market_cap_bucket": "mega_cap"},
    "TSLA": {"sector": "Auto", "industry": "EV", "market_cap_bucket": "mega_cap"},
    "PLTR": {"sector": "Software", "industry": "Defense Software", "market_cap_bucket": "large_cap"},
    "AMD": {"sector": "Semis", "industry": "AI Semiconductors", "market_cap_bucket": "large_cap"},
    "AVGO": {"sector": "Semis", "industry": "AI Semiconductors", "market_cap_bucket": "mega_cap"},
    "AAPL": {"sector": "Hardware", "industry": "Consumer Hardware", "market_cap_bucket": "mega_cap"},
    "AMZN": {"sector": "Internet", "industry": "E-Commerce", "market_cap_bucket": "mega_cap"},
    "META": {"sector": "Internet", "industry": "Internet Platforms", "market_cap_bucket": "mega_cap"},
    "VRT": {"sector": "Hardware", "industry": "AI Infrastructure", "market_cap_bucket": "large_cap"},
    "ALAB": {"sector": "Semis", "industry": "AI Networking", "market_cap_bucket": "mid_cap"},
    "CRDO": {"sector": "Semis", "industry": "AI Networking", "market_cap_bucket": "mid_cap"},
    "SMCI": {"sector": "Hardware", "industry": "AI Servers", "market_cap_bucket": "large_cap"},
    "RKLB": {"sector": "Aerospace", "industry": "Space", "market_cap_bucket": "mid_cap"},
    "ASTS": {"sector": "Telecom", "industry": "Satellite Telecom", "market_cap_bucket": "mid_cap"},
    "IONQ": {"sector": "Emerging Tech", "industry": "Quantum", "market_cap_bucket": "small_cap"},
    "RGTI": {"sector": "Emerging Tech", "industry": "Quantum", "market_cap_bucket": "small_cap"},
    "QBTS": {"sector": "Emerging Tech", "industry": "Quantum", "market_cap_bucket": "small_cap"},
    "OKLO": {"sector": "Energy", "industry": "Nuclear", "market_cap_bucket": "small_cap"},
    "HIMS": {"sector": "Healthcare", "industry": "Consumer Health", "market_cap_bucket": "mid_cap"},
    "APP": {"sector": "Internet", "industry": "AdTech", "market_cap_bucket": "mid_cap"},
    "RBRK": {"sector": "Software", "industry": "Cybersecurity", "market_cap_bucket": "mid_cap"},
    "NU": {"sector": "Financial", "industry": "Fintech", "market_cap_bucket": "large_cap"},
}
HORIZONS = (1, 3, 5, 10, 20)


def _load_json(path: Path) -> dict[str, Any]:
    with path.open() as fh:
        return json.load(fh)


def _safe_round(value: float | None, digits: int = 6) -> float | None:
    return round(value, digits) if value is not None else None


def _mean(values: list[float]) -> float | None:
    return statistics.mean(values) if values else None


def _median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def _profit_factor(values: list[float]) -> float | None:
    gains = sum(value for value in values if value > 0)
    losses = -sum(value for value in values if value < 0)
    if losses == 0:
        return None if gains == 0 else math.inf
    return gains / losses


def _sharpe(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    stdev = statistics.pstdev(values)
    if stdev == 0:
        return None
    return statistics.mean(values) / stdev * math.sqrt(len(values))


def _sortino(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    downside = [min(0.0, value) for value in values]
    downside_dev = math.sqrt(sum(value * value for value in downside) / len(downside))
    if downside_dev == 0:
        return None
    return statistics.mean(values) / downside_dev * math.sqrt(len(values))


def _max_drawdown_proxy(values: list[float]) -> float | None:
    if not values:
        return None
    equity = 1.0
    peak = 1.0
    worst = 0.0
    for value in values:
        equity *= 1.0 + value
        peak = max(peak, equity)
        worst = min(worst, equity / peak - 1.0)
    return worst


def _rows_by_date(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[str(row.get("date") or "")].append(row)
    return grouped


def _future_alpha_key(horizon: int) -> str:
    return f"future_{horizon}d_alpha"


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("")
        return
    fieldnames = sorted({key for row in rows for key in row.keys()})
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def clamp_fetch_end(end_date: date, today: date | None = None) -> date:
    ceiling = today or datetime.now(timezone.utc).date()
    return min(end_date + timedelta(days=60), ceiling)


def assign_gate_flags(row: dict[str, Any], *, ranking_cutoff: int, deployment_rank_cap: int) -> dict[str, Any]:
    flagged = dict(row)
    passed_ranking = int(flagged.get("final_rank") or 9999) <= max(1, int(ranking_cutoff))
    decision = str(flagged.get("decision") or "").lower()
    passed_eligibility = passed_ranking and decision != "avoid"
    passed_risk = passed_eligibility and bool(flagged.get("risk_gate_allowed", True))
    passed_deployment = passed_risk and int(flagged.get("final_rank") or 9999) <= max(1, int(deployment_rank_cap))
    executed = bool(flagged.get("selected_for_trade"))
    rejection_stage = None
    if not passed_ranking:
        rejection_stage = "ranking"
    elif not passed_eligibility:
        rejection_stage = "eligibility"
    elif not passed_risk:
        rejection_stage = "risk"
    elif not passed_deployment:
        rejection_stage = "deployment"
    elif passed_deployment and not executed:
        rejection_stage = "execution"
    flagged.update(
        {
            "passed_ranking_cutoff": passed_ranking,
            "passed_eligibility_gate": passed_eligibility,
            "passed_risk_gate": passed_risk,
            "passed_deployment_gate": passed_deployment,
            "executed": executed,
            "rejection_stage": rejection_stage,
        }
    )
    return flagged


def is_near_miss_candidate(row: dict[str, Any], *, current_trade_cutoff: int, day_lowest_executed_score: float | None) -> bool:
    if row.get("executed"):
        return False
    rank = int(row.get("final_rank") or 9999)
    score = float(row.get("final_score") or 0.0)
    score_band = day_lowest_executed_score is not None and score >= float(day_lowest_executed_score) * 0.80
    ranking_band = rank <= max(1, int(current_trade_cutoff)) * 2
    gate_failure = bool(row.get("passed_ranking_cutoff")) and not bool(row.get("passed_deployment_gate"))
    return ranking_band or score_band or gate_failure


def collect_near_miss_candidates(rows: list[dict[str, Any]], *, current_trade_cutoff: int) -> list[dict[str, Any]]:
    by_date = _rows_by_date(rows)
    day_floor = {
        day: min((float(row["final_score"]) for row in day_rows if row.get("executed")), default=None)
        for day, day_rows in by_date.items()
    }
    return [
        row
        for row in rows
        if is_near_miss_candidate(
            row,
            current_trade_cutoff=current_trade_cutoff,
            day_lowest_executed_score=day_floor.get(str(row["date"])),
        )
    ]


def summarize_stage_lifts(stage_metrics: dict[str, dict[str, Any]], *, horizon: int) -> dict[str, Any]:
    prev_name = None
    lifts: dict[str, Any] = {}
    negatives: list[str] = []
    largest_stage = ""
    largest_value = float("-inf")
    key = f"mean_future_{horizon}d_alpha"
    for stage in ("ranking_pass", "eligibility_pass", "risk_pass", "deployment_pass", "executed"):
        current = stage_metrics.get(stage, {})
        prev = stage_metrics.get(prev_name or "candidate_pool", {})
        lift = None
        if current.get(key) is not None and prev.get(key) is not None:
            lift = float(current[key]) - float(prev[key])
            if lift < 0:
                negatives.append(stage)
            if lift > largest_value:
                largest_stage = stage
                largest_value = lift
        lifts[stage] = {"alpha_lift": _safe_round(lift)}
        prev_name = stage
    return {
        "largest_alpha_lift_stage": largest_stage,
        "stage_lift": lifts,
        "stage_with_negative_lift": negatives,
    }


def beta_adjusted_alpha(*, realized_return: float, benchmark_return: float, beta: float | None) -> float:
    return round(float(realized_return) - float(beta or 1.0) * float(benchmark_return), 6)


def summarize_holding_path(segments: dict[str, float]) -> dict[str, Any]:
    abs_total = sum(abs(float(value)) for value in segments.values())
    dominant = max(segments.items(), key=lambda item: abs(float(item[1]))) if segments else ("unknown", 0.0)
    share = abs(float(dominant[1])) / abs_total if abs_total else 0.0
    return {
        "return_by_path_segment": {key: _safe_round(value) for key, value in segments.items()},
        "dominant_return_segment": dominant[0],
        "path_dependency_warning": share >= 0.40,
        "dominant_share": _safe_round(share, 4),
    }


def _profile_for_ticker(ticker: str) -> dict[str, Any]:
    base = TICKER_PROFILES.get(ticker, {"sector": "Unknown", "industry": "Unknown", "market_cap_bucket": "unknown"})
    sector = base["sector"]
    industry = base["industry"]
    market_cap_bucket = base["market_cap_bucket"]
    return {
        "sector": sector,
        "industry": industry,
        "market_cap_bucket": market_cap_bucket,
        "AI_semiconductor_exposure": sector in {"Semis", "Hardware"} and "AI" in industry,
        "mega_cap_exposure": market_cap_bucket == "mega_cap",
    }


def _volume_bucket(value: float | None) -> str:
    if value is None:
        return "unknown"
    if value >= 1.5:
        return "very_high"
    if value >= 1.1:
        return "high"
    if value >= 0.8:
        return "normal"
    return "low"


def _daily_return_map(series: list[Any]) -> dict[date, dict[str, float]]:
    rows: dict[date, dict[str, float]] = {}
    prev_close = None
    for point in series:
        open_price = float(point.open)
        close_price = float(point.close)
        ret = None if prev_close in (None, 0) else point.close / prev_close - 1.0
        rows[point.day] = {
            "open": open_price,
            "high": max(open_price, close_price),
            "low": min(open_price, close_price),
            "close": close_price,
            "daily_return": ret,
        }
        prev_close = close_price
    return rows


def _trailing_beta(series_map: dict[date, dict[str, float]], benchmark_map: dict[date, dict[str, float]], as_of: date, lookback: int = 60) -> float | None:
    common_days = sorted(day for day in series_map if day < as_of and day in benchmark_map)
    xs: list[float] = []
    ys: list[float] = []
    for day in common_days[-lookback:]:
        ret_x = series_map[day]["daily_return"]
        ret_y = benchmark_map[day]["daily_return"]
        if ret_x is None or ret_y is None:
            continue
        xs.append(float(ret_x))
        ys.append(float(ret_y))
    if len(xs) < 20:
        return None
    mean_x = statistics.mean(xs)
    mean_y = statistics.mean(ys)
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / len(xs)
    var_y = sum((y - mean_y) ** 2 for y in ys) / len(ys)
    if var_y == 0:
        return None
    return cov / var_y


def _next_open_metrics(series_map: dict[date, dict[str, float]], entry_day: date) -> dict[str, Any]:
    row = series_map.get(entry_day)
    if row is None:
        return {}
    prev_days = sorted(day for day in series_map if day < entry_day)
    prev_close = series_map[prev_days[-1]]["close"] if prev_days else None
    open_price = float(row["open"])
    close_price = float(row["close"])
    high_price = float(row["high"])
    low_price = float(row["low"])
    gap = replay._return(prev_close, open_price) if prev_close not in (None, 0) else None
    day_return = replay._return(open_price, close_price) if open_price else None
    range_span = high_price - low_price
    hl_position = None if range_span == 0 else (close_price - low_price) / range_span
    next_days = sorted(day for day in series_map if day > entry_day)
    next_open_gap = None
    if next_days:
        next_open = float(series_map[next_days[0]]["open"])
        next_open_gap = replay._return(close_price, next_open)
    return {
        "prev_close_to_entry_gap": gap,
        "entry_to_close_return": day_return,
        "entry_day_high_low_position": hl_position,
        "open_to_entry_return": 0.0,
        "next_open_gap": next_open_gap,
    }


def _forward_alpha(ticker: str, entry_day: date, price_series: dict[str, list[Any]], benchmark_series: list[Any], horizon: int) -> float | None:
    return replay._forward_alpha_from_entry(
        ticker=ticker,
        entry_day=entry_day,
        price_series=price_series,
        benchmark_series=benchmark_series,
        horizon=horizon,
    )


def _fetch_price_series(
    *,
    symbols: tuple[str, ...],
    start_date: date,
    end_date: date,
) -> tuple[dict[str, list[Any]], dict[str, str]]:
    price_service = PriceService(cache_ttl_seconds=300, history_timeout_seconds=12)
    series: dict[str, list[Any]] = {}
    errors: dict[str, str] = {}
    for ticker in symbols:
        try:
            series[ticker] = _fetch_prices(price_service, ticker, start_date, end_date)
        except Exception as exc:
            errors[ticker] = f"{type(exc).__name__}: {exc}"
    return series, errors


def _simulate_trade(
    *,
    row: dict[str, Any],
    policy: replay.ReplayPolicy,
    price_series: dict[str, list[Any]],
    benchmark_series: list[Any],
    world_snapshot: dict[str, Any],
    max_position_pct: float = 0.02,
    initial_cash: float = 100000.0,
) -> dict[str, Any] | None:
    ticker = str(row.get("ticker") or "").upper()
    point = replay._next_point(price_series.get(ticker, []), date.fromisoformat(str(row["date"])))
    if point is None:
        return None
    position = replay.ReplayPosition(
        ticker=ticker,
        shares=1.0,
        entry_price=float(point.open),
        entry_date=point.day,
        thesis=str(row.get("thesis") or ""),
        event_type=str(((row.get("agent_replay") or {}).get("event_gate") or {}).get("event_type") or "market_chatter"),
        news_quality=str(((row.get("agent_replay") or {}).get("event_gate") or {}).get("news_quality") or "unknown"),
        entry_state=str(row.get("entry_state") or "unknown"),
        entry_rank=int(row.get("final_rank") or 9999),
        entry_reason=[],
        entry_grade=str(row.get("grade") or "unknown"),
        entry_score=float(row.get("final_score") or 0.0),
        flow_gate=str(row.get("flow_gate") or "unknown"),
        event_gate=str(row.get("event_gate") or "unknown"),
    )
    exit_engine = replay._exit_engine_for_policy(policy)
    current_day = point.day
    exit_day = point.day
    exit_price = float(point.close)
    for px in price_series.get(ticker, []):
        if px.day < point.day:
            continue
        current_day = px.day
        decision = replay._portfolio_exit_decision(
            ticker=ticker,
            position=position,
            current_day=current_day,
            price_series=price_series,
            benchmark_series=benchmark_series,
            news_by_ticker={},
            exit_engine=exit_engine,
            exit_mode=policy.exit_mode,
            catastrophic_stop_pct=policy.catastrophic_stop_pct,
            world_snapshot=world_snapshot,
            hard_stop_shakeout_guard=policy.hard_stop_shakeout_guard,
        )
        current_point = replay._point_on_or_before(price_series.get(ticker, []), current_day)
        if current_point is None:
            continue
        exit_day = current_day
        exit_price = float(current_point.close)
        if decision and decision.get("decision") in {"sell", "time_exit"}:
            break
    bench_entry = replay._point_on_or_before(benchmark_series, point.day)
    bench_exit = replay._point_on_or_before(benchmark_series, exit_day)
    ret = replay._return(float(point.open), exit_price)
    bench_ret = replay._return(float(bench_entry.close), float(bench_exit.close)) if bench_entry and bench_exit else 0.0
    alpha = ret - bench_ret
    return {
        "ticker": ticker,
        "checkpoint_date": row["date"],
        "entry_date": point.day.isoformat(),
        "exit_date": exit_day.isoformat(),
        "entry_price": round(float(point.open), 4),
        "exit_price": round(exit_price, 4),
        "return": round(ret, 6),
        "return_pct": round(ret * 100.0, 4),
        "alpha": round(alpha, 6),
        "pnl": round(ret * float(max_position_pct) * float(initial_cash), 2),
        "holding_days": (exit_day - point.day).days,
    }


def _selection_metrics_from_trade_rows(rows: list[dict[str, Any]], *, return_key: str = "return", alpha_key: str = "alpha") -> dict[str, Any]:
    returns = [float(row[return_key]) for row in rows if row.get(return_key) is not None]
    alphas = [float(row[alpha_key]) for row in rows if row.get(alpha_key) is not None]
    return {
        "count": len(rows),
        "mean_return": _safe_round(_mean(returns)),
        "median_return": _safe_round(_median(returns)),
        "win_rate": _safe_round(sum(1 for value in returns if value > 0) / len(returns) if returns else None),
        "profit_factor": _safe_round(_profit_factor(returns)),
        "mean_alpha": _safe_round(_mean(alphas)),
        "sharpe": _safe_round(_sharpe(returns)),
        "sortino": _safe_round(_sortino(returns)),
        "drawdown": _safe_round(_max_drawdown_proxy(returns)),
        "trade_count": len(returns),
    }


def _stage_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    payload: dict[str, Any] = {"count": len(rows)}
    for horizon in (5, 10, 20):
        values = [float(row[_future_alpha_key(horizon)]) for row in rows if row.get(_future_alpha_key(horizon)) is not None]
        payload[f"mean_future_{horizon}d_alpha"] = _safe_round(_mean(values))
        payload[f"median_future_{horizon}d_alpha"] = _safe_round(_median(values))
        payload[f"win_rate_{horizon}d"] = _safe_round(sum(1 for value in values if value > 0) / len(values) if values else None)
    realized = [float(row["realized_trade_return"]) for row in rows if row.get("realized_trade_return") is not None]
    payload["mean_realized_return"] = _safe_round(_mean(realized))
    payload["trade_count"] = len(realized)
    return payload


def _enrich_gate_flags(rows: list[dict[str, Any]], ranking_cutoff: int, deployment_rank_cap: int) -> list[dict[str, Any]]:
    grouped = _rows_by_date(rows)
    enriched: list[dict[str, Any]] = []
    for day, day_rows in grouped.items():
        flagged = [assign_gate_flags(row, ranking_cutoff=ranking_cutoff, deployment_rank_cap=deployment_rank_cap) for row in day_rows]
        deployable = [row for row in flagged if row["passed_risk_gate"]]
        deployable.sort(key=lambda row: int(row["final_rank"]))
        deployable_keys = {
            (str(row["date"]), str(row["ticker"]).upper())
            for row in deployable[:deployment_rank_cap]
        }
        for row in flagged:
            key = (str(row["date"]), str(row["ticker"]).upper())
            row["passed_deployment_gate"] = row["passed_risk_gate"] and key in deployable_keys
            if not row["passed_ranking_cutoff"]:
                row["rejection_stage"] = "ranking"
            elif not row["passed_eligibility_gate"]:
                row["rejection_stage"] = "eligibility"
            elif not row["passed_risk_gate"]:
                row["rejection_stage"] = "risk"
            elif not row["passed_deployment_gate"]:
                row["rejection_stage"] = "deployment"
            elif row["passed_deployment_gate"] and not row["executed"]:
                row["rejection_stage"] = "execution"
            else:
                row["rejection_stage"] = None
            row["rejection_reason"] = _rejection_reason(row)
            enriched.append(row)
    return enriched


def _rejection_reason(row: dict[str, Any]) -> str | None:
    if row.get("executed"):
        return None
    stage = row.get("rejection_stage")
    if stage == "ranking":
        return "outside_ranking_cutoff"
    if stage == "eligibility":
        return f"decision={row.get('decision')}"
    if stage == "risk":
        return str(row.get("risk_gate_reason") or "risk_gate_block")
    if stage == "deployment":
        return "not_chosen_by_daily_deployment_cap"
    if stage == "execution":
        return "deployment_candidate_not_executed"
    return "unknown"


def _build_candidate_panel(raw: dict[str, Any]) -> dict[str, Any]:
    config = dict(raw.get("config") or {})
    policy = replay.ReplayPolicy(
        enable_regime_calibration=bool((config.get("policy") or {}).get("regime_calibration")),
        enable_failure_memory=bool((config.get("policy") or {}).get("failure_memory")),
        failure_memory_shadow=bool((config.get("policy") or {}).get("failure_memory_shadow")),
        deployment_rank_cap=int((config.get("policy") or {}).get("deployment_rank_cap") or 1),
        strict_failure_memory_block=bool((config.get("policy") or {}).get("strict_failure_memory_block")),
        exit_mode=str((config.get("policy") or {}).get("exit_mode") or "engine"),
        catastrophic_stop_pct=float((config.get("policy") or {}).get("catastrophic_stop_pct") or 0.20),
        risk_off_entry_filter=bool((config.get("policy") or {}).get("risk_off_entry_filter")),
        risk_off_downsize_multiplier=float((config.get("policy") or {}).get("risk_off_downsize_multiplier") or 0.55),
        risk_off_weak_threshold=float((config.get("policy") or {}).get("risk_off_weak_threshold") or 0.45),
        risk_off_allow_weak_multiplier=float((config.get("policy") or {}).get("risk_off_allow_weak_multiplier") or 0.35),
        hard_stop_shakeout_guard=bool((config.get("policy") or {}).get("hard_stop_shakeout_guard", True)),
    )
    start_date = date.fromisoformat(str(config["start_date"]))
    end_date = date.fromisoformat(str(config["end_date"]))
    benchmark = str(config.get("benchmark") or "QQQ")
    initial_cash = float(config.get("initial_cash") or 100000.0)
    max_position_pct = float(config.get("max_position_pct") or 0.02)
    universe = tuple(dict.fromkeys(str(ticker).upper() for ticker in config.get("universe", [])))
    raw_rows = [dict(row) for row in raw.get("scorecard_rows", [])]
    trades = [dict(row) for row in raw.get("trades", [])]
    world_snapshots = {str(item["date"]): dict(item) for item in raw.get("world_snapshots", [])}
    warmup_start = start_date - timedelta(days=120)
    fetch_end = clamp_fetch_end(end_date)
    symbols = tuple(dict.fromkeys((*universe, benchmark, "SPY")))
    price_series, price_fetch_errors = _fetch_price_series(symbols=symbols, start_date=warmup_start, end_date=fetch_end)
    benchmark_series = price_series.get(benchmark, [])
    spy_series = price_series.get("SPY", [])
    benchmark_maps = {
        benchmark: _daily_return_map(benchmark_series),
        "SPY": _daily_return_map(spy_series),
    }
    ticker_maps = {ticker: _daily_return_map(series) for ticker, series in price_series.items()}
    trade_lookup = {
        (str(trade.get("entry_date") or ""), str(trade.get("ticker") or "").upper()): trade
        for trade in trades
    }
    ranking_cutoff = max(1, int((config.get("policy") or {}).get("deployment_rank_cap") or 1), construction_candidate_pool_size(str(config.get("ranking_mode") or "NEXTGEN")))
    rows_by_date = defaultdict(list)
    for row in raw_rows:
        rows_by_date[str(row["date"])].append(dict(row))

    panel_rows: list[dict[str, Any]] = []
    for day, day_rows in sorted(rows_by_date.items()):
        ordered = sorted(
            day_rows,
            key=lambda row: (-(float(row.get("final_ranking_score") or row.get("score") or 0.0)), str(row.get("ticker") or "")),
        )
        for idx, row in enumerate(ordered, start=1):
            ticker = str(row.get("ticker") or "").upper()
            entry_point = replay._next_point(price_series.get(ticker, []), date.fromisoformat(day))
            if entry_point is None:
                continue
            entry_day = entry_point.day
            labels = {
                _future_alpha_key(h): _forward_alpha(ticker, entry_day, price_series, benchmark_series, h)
                for h in HORIZONS
            }
            future_return = replay._future_return(price_series.get(ticker, []), entry_day, 20)
            profile = _profile_for_ticker(ticker)
            trade = trade_lookup.get((entry_day.isoformat(), ticker))
            series_map = ticker_maps.get(ticker, {})
            entry_metrics = _next_open_metrics(series_map, entry_day)
            beta_qqq = _trailing_beta(series_map, benchmark_maps[benchmark], date.fromisoformat(day))
            beta_spy = _trailing_beta(series_map, benchmark_maps["SPY"], date.fromisoformat(day))
            risk_gate = replay._risk_off_entry_gate(
                candidate=row,
                world_snapshot=world_snapshots.get(day, {}),
                enabled=policy.risk_off_entry_filter,
                downsize_multiplier=policy.risk_off_downsize_multiplier,
                weak_threshold=policy.risk_off_weak_threshold,
                allow_weak_multiplier=policy.risk_off_allow_weak_multiplier,
            )
            enriched = {
                **row,
                **labels,
                **profile,
                **entry_metrics,
                "date": day,
                "ticker": ticker,
                "candidate_id": row.get("candidate_id") or f"{day}:{ticker}",
                "final_rank": idx,
                "final_score": float(row.get("final_ranking_score") or row.get("score") or 0.0),
                "selected_for_trade": trade is not None,
                "entry_timestamp": entry_day.isoformat(),
                "exit_timestamp": str(trade.get("exit_date")) if trade else None,
                "entry_price": round(float(entry_point.open), 4),
                "exit_price": float(trade.get("exit_price")) if trade and trade.get("exit_price") is not None else None,
                "realized_trade_return": float(trade.get("return_pct")) / 100.0 if trade and trade.get("return_pct") is not None else None,
                "pnl": float(trade.get("pnl")) if trade and trade.get("pnl") is not None else None,
                "future_return": future_return,
                "beta_to_qqq": _safe_round(beta_qqq),
                "beta_to_spy": _safe_round(beta_spy),
                "relative_strength": float(((row.get("capital_flow") or {}).get("relative_strength_20d")) or ((row.get("active_factor_values") or {}).get("relative_strength")) or 0.0),
                "volume_bucket": _volume_bucket((row.get("price_features") or {}).get("volume_ratio_20d")),
                "gap_at_entry": entry_metrics.get("prev_close_to_entry_gap"),
                "risk_gate_allowed": bool(risk_gate.get("deployment_allowed", True)),
                "risk_gate_reason": str(risk_gate.get("reason") or ""),
                "risk_gate_state": str(risk_gate.get("state") or ""),
                "risk_gate_action": str(risk_gate.get("risk_off_action") or "allow"),
                "momentum_exposure": bool(float(((row.get("price_features") or {}).get("return_21d")) or 0.0) > 0.15),
                "high_volatility_exposure": bool(abs(float(beta_qqq or 0.0)) > 1.8),
            }
            panel_rows.append(enriched)
    panel_rows = _enrich_gate_flags(panel_rows, ranking_cutoff=ranking_cutoff, deployment_rank_cap=max(1, int((config.get("policy") or {}).get("deployment_rank_cap") or 1)))
    return {
        "config": config,
        "coverage": {
            "candidate_count": len(panel_rows),
            "selected_count": sum(1 for row in panel_rows if row.get("selected_for_trade")),
            "price_fetch_errors": price_fetch_errors,
            "ranking_cutoff": ranking_cutoff,
        },
        "rows": panel_rows,
    }


def load_candidate_panel() -> dict[str, Any]:
    if PANEL_CACHE.exists():
        cached = _load_json(PANEL_CACHE)
        if cached.get("coverage", {}).get("candidate_count", 0) > 0:
            return cached
    dataset = _build_candidate_panel(_load_json(RAW_REPLAY))
    PANEL_CACHE.parent.mkdir(parents=True, exist_ok=True)
    PANEL_CACHE.write_text(json.dumps(dataset, indent=2) + "\n")
    return dataset


def funnel_gate_attribution(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    stage_sets = {
        "candidate_pool": rows,
        "ranked_pool": rows,
        "ranking_pass": [row for row in rows if row.get("passed_ranking_cutoff")],
        "eligibility_pass": [row for row in rows if row.get("passed_eligibility_gate")],
        "risk_pass": [row for row in rows if row.get("passed_risk_gate")],
        "deployment_pass": [row for row in rows if row.get("passed_deployment_gate")],
        "executed": [row for row in rows if row.get("executed")],
    }
    csv_rows = []
    stage_metrics: dict[str, dict[str, Any]] = {}
    previous = None
    for stage, stage_rows in stage_sets.items():
        metrics = _stage_metrics(stage_rows)
        stage_metrics[stage] = metrics
        row = {"stage": stage, **metrics}
        if previous is None:
            row["stage_alpha_lift_20d"] = None
        else:
            prior = stage_metrics[previous]
            row["stage_alpha_lift_20d"] = _safe_round(
                (metrics.get("mean_future_20d_alpha") or 0.0) - (prior.get("mean_future_20d_alpha") or 0.0)
            )
        csv_rows.append(row)
        previous = stage
    lift_summary = summarize_stage_lifts(stage_metrics, horizon=20)
    summary = {
        **lift_summary,
        "selected_trade_advantage_explained_by_stage": lift_summary["largest_alpha_lift_stage"] or "unknown",
        "warnings": [],
    }
    if not lift_summary["largest_alpha_lift_stage"]:
        summary["warnings"].append("No stage showed a stable positive 20d alpha lift.")
    return csv_rows, summary


def rejected_trade_counterfactual(dataset: dict[str, Any], rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    config = dataset["config"]
    policy = replay.ReplayPolicy(
        deployment_rank_cap=int((config.get("policy") or {}).get("deployment_rank_cap") or 1),
        exit_mode=str((config.get("policy") or {}).get("exit_mode") or "engine"),
        catastrophic_stop_pct=float((config.get("policy") or {}).get("catastrophic_stop_pct") or 0.20),
        risk_off_entry_filter=bool((config.get("policy") or {}).get("risk_off_entry_filter")),
        risk_off_downsize_multiplier=float((config.get("policy") or {}).get("risk_off_downsize_multiplier") or 0.55),
        risk_off_weak_threshold=float((config.get("policy") or {}).get("risk_off_weak_threshold") or 0.45),
        risk_off_allow_weak_multiplier=float((config.get("policy") or {}).get("risk_off_allow_weak_multiplier") or 0.35),
        hard_stop_shakeout_guard=bool((config.get("policy") or {}).get("hard_stop_shakeout_guard", True)),
    )
    raw = _load_json(RAW_REPLAY)
    world_snapshots = {str(item["date"]): dict(item) for item in raw.get("world_snapshots", [])}
    start_date = date.fromisoformat(str(config["start_date"]))
    end_date = date.fromisoformat(str(config["end_date"]))
    benchmark = str(config.get("benchmark") or "QQQ")
    initial_cash = float(config.get("initial_cash") or 100000.0)
    max_position_pct = float(config.get("max_position_pct") or 0.02)
    universe = tuple(dict.fromkeys(str(ticker).upper() for ticker in config.get("universe", [])))
    warmup_start = start_date - timedelta(days=120)
    fetch_end = clamp_fetch_end(end_date)
    symbols = tuple(dict.fromkeys((*universe, benchmark)))
    price_series, _ = _fetch_price_series(symbols=symbols, start_date=warmup_start, end_date=fetch_end)
    benchmark_series = price_series.get(benchmark, [])

    near_miss_rows = collect_near_miss_candidates(rows, current_trade_cutoff=int(dataset["coverage"]["ranking_cutoff"]))
    simulated: list[dict[str, Any]] = []
    for row in near_miss_rows:
        trade = _simulate_trade(
            row=row,
            policy=policy,
            price_series=price_series,
            benchmark_series=benchmark_series,
            world_snapshot=world_snapshots.get(str(row["date"]), {}),
            max_position_pct=max_position_pct,
            initial_cash=initial_cash,
        )
        if trade is None:
            continue
        simulated.append(
            {
                **trade,
                "final_rank": row.get("final_rank"),
                "final_score": row.get("final_score"),
                "rejection_stage": row.get("rejection_stage"),
                "rejection_reason": row.get("rejection_reason"),
            }
        )
    executed_rows = [
        {
            "ticker": row["ticker"],
            "return": row["realized_trade_return"],
            "alpha": row["future_20d_alpha"],
            "pnl": row["pnl"],
        }
        for row in rows
        if row.get("executed") and row.get("realized_trade_return") is not None and row.get("future_20d_alpha") is not None
    ]
    executed_metrics = _selection_metrics_from_trade_rows(executed_rows)
    near_metrics = _selection_metrics_from_trade_rows(simulated)
    summary = {
        "executed_metrics": executed_metrics,
        "near_miss_metrics": near_metrics,
        "executed_minus_near_miss": {
            "return_spread": _safe_round((executed_metrics.get("mean_return") or 0.0) - (near_metrics.get("mean_return") or 0.0)),
            "alpha_spread": _safe_round((executed_metrics.get("mean_alpha") or 0.0) - (near_metrics.get("mean_alpha") or 0.0)),
            "win_rate_spread": _safe_round((executed_metrics.get("win_rate") or 0.0) - (near_metrics.get("win_rate") or 0.0)),
        },
        "rejection_reason_breakdown": dict(Counter(str(row.get("rejection_reason") or "unknown") for row in simulated)),
        "verdict": "PASS"
        if (executed_metrics.get("mean_return") or 0.0) > (near_metrics.get("mean_return") or 0.0)
        and (executed_metrics.get("mean_alpha") or 0.0) > (near_metrics.get("mean_alpha") or 0.0)
        and (executed_metrics.get("win_rate") or 0.0) > (near_metrics.get("win_rate") or 0.0)
        else "WARNING"
        if (executed_metrics.get("mean_alpha") or 0.0) > (near_metrics.get("mean_alpha") or 0.0)
        else "FAIL",
    }
    return simulated, summary


def gate_knockout_replay(dataset: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    config = dataset["config"]
    raw = _load_json(RAW_REPLAY)
    world_snapshots = {str(item["date"]): dict(item) for item in raw.get("world_snapshots", [])}
    start_date = date.fromisoformat(str(config["start_date"]))
    end_date = date.fromisoformat(str(config["end_date"]))
    benchmark = str(config.get("benchmark") or "QQQ")
    initial_cash = float(config.get("initial_cash") or 100000.0)
    max_position_pct = float(config.get("max_position_pct") or 0.02)
    universe = tuple(dict.fromkeys(str(ticker).upper() for ticker in config.get("universe", [])))
    warmup_start = start_date - timedelta(days=120)
    fetch_end = clamp_fetch_end(end_date)
    symbols = tuple(dict.fromkeys((*universe, benchmark)))
    price_series, _ = _fetch_price_series(symbols=symbols, start_date=warmup_start, end_date=fetch_end)
    benchmark_series = price_series.get(benchmark, [])
    policy = replay.ReplayPolicy(
        deployment_rank_cap=int((config.get("policy") or {}).get("deployment_rank_cap") or 1),
        exit_mode=str((config.get("policy") or {}).get("exit_mode") or "engine"),
        catastrophic_stop_pct=float((config.get("policy") or {}).get("catastrophic_stop_pct") or 0.20),
        hard_stop_shakeout_guard=bool((config.get("policy") or {}).get("hard_stop_shakeout_guard", True)),
    )
    grouped = _rows_by_date(rows)

    def run_variant(name: str) -> dict[str, Any]:
        picked: list[dict[str, Any]] = []
        for day, day_rows in grouped.items():
            if name == "current":
                candidates = [row for row in day_rows if row.get("executed")]
            elif name == "no_eligibility_gate":
                candidates = [row for row in day_rows if row.get("passed_ranking_cutoff") and row.get("passed_risk_gate")]
            elif name == "no_risk_gate":
                candidates = [row for row in day_rows if row.get("passed_ranking_cutoff") and row.get("passed_eligibility_gate")]
            elif name == "no_deployment_gate":
                candidates = [row for row in day_rows if row.get("passed_ranking_cutoff") and row.get("passed_eligibility_gate") and row.get("passed_risk_gate")]
            else:
                candidates = [row for row in day_rows if row.get("passed_ranking_cutoff")]
            candidates = sorted(candidates, key=lambda row: int(row.get("final_rank") or 9999))
            if name == "current":
                picked.extend(candidates)
            elif candidates:
                picked.append(candidates[0])
        trades = []
        for row in picked:
            if name == "current" and row.get("realized_trade_return") is not None:
                trades.append({"return": row["realized_trade_return"], "alpha": row.get("future_20d_alpha")})
            else:
                sim = _simulate_trade(
                    row=row,
                    policy=policy,
                    price_series=price_series,
                    benchmark_series=benchmark_series,
                    world_snapshot=world_snapshots.get(str(row["date"]), {}),
                    max_position_pct=max_position_pct,
                    initial_cash=initial_cash,
                )
                if sim is not None:
                    trades.append(sim)
        metrics = _selection_metrics_from_trade_rows(trades)
        return {
            "return": metrics.get("mean_return"),
            "alpha": metrics.get("mean_alpha"),
            "sharpe": metrics.get("sharpe"),
            "sortino": metrics.get("sortino"),
            "drawdown": metrics.get("drawdown"),
            "trade_count": metrics.get("trade_count"),
            "win_rate": metrics.get("win_rate"),
            "profit_factor": metrics.get("profit_factor"),
        }

    return {
        "current": run_variant("current"),
        "no_eligibility_gate": run_variant("no_eligibility_gate"),
        "no_risk_gate": run_variant("no_risk_gate"),
        "no_deployment_gate": run_variant("no_deployment_gate"),
        "no_post_ranking_gates": run_variant("no_post_ranking_gates"),
    }


def _exposure_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {}
    count = len(rows)
    sector_counts = Counter(str(row.get("sector") or "Unknown") for row in rows)
    industry_counts = Counter(str(row.get("industry") or "Unknown") for row in rows)
    market_caps = Counter(str(row.get("market_cap_bucket") or "unknown") for row in rows)
    return {
        "avg_beta_to_qqq": _safe_round(_mean([float(row["beta_to_qqq"]) for row in rows if row.get("beta_to_qqq") is not None])),
        "avg_beta_to_spy": _safe_round(_mean([float(row["beta_to_spy"]) for row in rows if row.get("beta_to_spy") is not None])),
        "sector_mix": {key: _safe_round(value / count, 4) for key, value in sector_counts.items()},
        "industry_mix": {key: _safe_round(value / count, 4) for key, value in industry_counts.items()},
        "market_cap_mix": {key: _safe_round(value / count, 4) for key, value in market_caps.items()},
        "AI_semiconductor_exposure": _safe_round(sum(1 for row in rows if row.get("AI_semiconductor_exposure")) / count, 4),
        "mega_cap_exposure": _safe_round(sum(1 for row in rows if row.get("mega_cap_exposure")) / count, 4),
        "momentum_exposure": _safe_round(sum(1 for row in rows if row.get("momentum_exposure")) / count, 4),
        "high_volatility_exposure": _safe_round(sum(1 for row in rows if row.get("high_volatility_exposure")) / count, 4),
    }


def exposure_attribution_report(rows: list[dict[str, Any]], near_miss_rows: list[dict[str, Any]]) -> dict[str, Any]:
    executed = [row for row in rows if row.get("executed")]
    candidate_pool = rows
    ranking_pass = [row for row in rows if row.get("passed_ranking_cutoff")]
    executed_returns = []
    for row in executed:
        realized = row.get("realized_trade_return")
        if realized is None:
            continue
        executed_returns.append(
            {
                "ticker": row["ticker"],
                "pnl": float(row.get("pnl") or 0.0),
                "trade": float(realized),
                "beta_adj_qqq": beta_adjusted_alpha(realized_return=float(realized), benchmark_return=float(row.get("future_20d_alpha") or 0.0) + 0.0 - float(row.get("future_20d_alpha") or 0.0), beta=float(row.get("beta_to_qqq") or 1.0)),
            }
        )
    pnl_by_ticker = Counter()
    trade_by_ticker = Counter()
    for row in executed:
        pnl_by_ticker[str(row["ticker"])] += float(row.get("pnl") or 0.0)
        trade_by_ticker[str(row["ticker"])] += 1
    total_pnl = sum(abs(value) for value in pnl_by_ticker.values()) or 1.0
    total_trades = sum(trade_by_ticker.values()) or 1
    sector_mix = Counter(str(row.get("sector") or "Unknown") for row in executed)
    industry_mix = Counter(str(row.get("industry") or "Unknown") for row in executed)
    beta_adj_qqq = []
    beta_adj_spy = []
    for row in executed:
        realized = row.get("realized_trade_return")
        if realized is None:
            continue
        bench_q = float((row.get("future_return") or 0.0) - (row.get("future_20d_alpha") or 0.0))
        beta_adj_qqq.append(beta_adjusted_alpha(realized_return=float(realized), benchmark_return=bench_q, beta=float(row.get("beta_to_qqq") or 1.0)))
        beta_adj_spy.append(beta_adjusted_alpha(realized_return=float(realized), benchmark_return=bench_q, beta=float(row.get("beta_to_spy") or 1.0)))
    report = {
        "executed_exposure": _exposure_summary(executed),
        "candidate_pool_exposure": _exposure_summary(candidate_pool),
        "ranking_pass_exposure": _exposure_summary(ranking_pass),
        "near_miss_exposure": _exposure_summary(near_miss_rows),
        "exposure_concentration": {
            "top_sector_share": _safe_round(max(sector_mix.values()) / len(executed), 4) if executed else None,
            "top_industry_share": _safe_round(max(industry_mix.values()) / len(executed), 4) if executed else None,
            "top_5_tickers_pnl_share": _safe_round(sum(value for _, value in pnl_by_ticker.most_common(5)) / total_pnl, 4),
            "top_5_tickers_trade_share": _safe_round(sum(value for _, value in trade_by_ticker.most_common(5)) / total_trades, 4),
        },
        "beta_adjusted_alpha": {
            "vs_qqq": _safe_round(_mean(beta_adj_qqq)),
            "vs_spy": _safe_round(_mean(beta_adj_spy)),
        },
        "verdict": "PASS",
        "warnings": [],
    }
    if (report["beta_adjusted_alpha"]["vs_qqq"] or 0.0) <= 0 and (report["beta_adjusted_alpha"]["vs_spy"] or 0.0) <= 0:
        report["verdict"] = "FAIL"
        report["warnings"].append("Executed-trade alpha disappears after beta adjustment.")
    elif (report["exposure_concentration"]["top_sector_share"] or 0.0) > 0.50 or (report["exposure_concentration"]["top_5_tickers_pnl_share"] or 0.0) > 0.70:
        report["verdict"] = "WARNING"
        report["warnings"].append("Executed alpha is concentrated in one sector or a few tickers.")
    return report


def entry_timing_audit(rows: list[dict[str, Any]], near_miss_rows: list[dict[str, Any]]) -> dict[str, Any]:
    executed = [row for row in rows if row.get("executed")]
    def profile(items: list[dict[str, Any]]) -> dict[str, Any]:
        keys = ("prev_close_to_entry_gap", "entry_to_close_return", "entry_day_high_low_position", "open_to_entry_return", "next_open_gap")
        return {
            key: _safe_round(_mean([float(item[key]) for item in items if item.get(key) is not None]))
            for key in keys
        }
    executed_profile = profile(executed)
    near_profile = profile(near_miss_rows)
    edge = {
        "gap_capture": _safe_round((executed_profile.get("prev_close_to_entry_gap") or 0.0) - (near_profile.get("prev_close_to_entry_gap") or 0.0)),
        "intraday_reversal_capture": _safe_round((executed_profile.get("entry_day_high_low_position") or 0.0) - (near_profile.get("entry_day_high_low_position") or 0.0)),
        "entry_day_alpha": _safe_round((executed_profile.get("entry_to_close_return") or 0.0) - (near_profile.get("entry_to_close_return") or 0.0)),
    }
    verdict = "PASS"
    warnings: list[str] = []
    if abs(edge["gap_capture"] or 0.0) > max(abs(edge["intraday_reversal_capture"] or 0.0), abs(edge["entry_day_alpha"] or 0.0)):
        verdict = "WARNING"
        warnings.append("Prev-close to entry gap explains more of the difference than intraday entry quality.")
    return {
        "executed_entry_profile": executed_profile,
        "near_miss_entry_profile": near_profile,
        "entry_timing_edge": edge,
        "verdict": verdict,
        "warnings": warnings,
    }


def holding_path_attribution(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    raw = _load_json(RAW_REPLAY)
    config = raw["config"]
    start_date = date.fromisoformat(str(config["start_date"]))
    end_date = date.fromisoformat(str(config["end_date"]))
    universe = tuple(dict.fromkeys(str(ticker).upper() for ticker in config.get("universe", [])))
    benchmark = str(config.get("benchmark") or "QQQ")
    warmup_start = start_date - timedelta(days=120)
    fetch_end = clamp_fetch_end(end_date)
    price_series, _ = _fetch_price_series(symbols=tuple(dict.fromkeys((*universe, benchmark))), start_date=warmup_start, end_date=fetch_end)
    series_maps = {ticker: _daily_return_map(series) for ticker, series in price_series.items()}
    executed = [row for row in rows if row.get("executed") and row.get("entry_timestamp") and row.get("exit_timestamp")]
    panel: list[dict[str, Any]] = []
    agg = defaultdict(float)
    for row in executed:
        ticker = str(row["ticker"])
        series = series_maps.get(ticker, {})
        entry_day = date.fromisoformat(str(row["entry_timestamp"]))
        exit_day = date.fromisoformat(str(row["exit_timestamp"]))
        days = sorted(day for day in series if entry_day <= day <= exit_day)
        if not days:
            continue
        day0 = series[days[0]]
        day_last = series[days[-1]]
        def close_on(idx: int) -> float:
            actual_idx = min(max(idx, 0), len(days) - 1)
            return float(series[days[actual_idx]]["close"])
        entry_day_return = replay._return(float(day0["open"]), float(day0["close"]))
        day_1_to_3 = replay._return(float(day0["close"]), close_on(3)) if len(days) > 1 else 0.0
        day_4_to_10 = replay._return(close_on(3), close_on(10)) if len(days) > 4 else 0.0
        day_11_to_exit = replay._return(close_on(10), float(day_last["close"])) if len(days) > 11 else 0.0
        exit_day_return = replay._return(float(day_last["open"]), float(day_last["close"]))
        overnight_gap = 0.0
        intraday = 0.0
        for idx, day in enumerate(days):
            day_row = series[day]
            intraday += replay._return(float(day_row["open"]), float(day_row["close"])) or 0.0
            if idx == 0:
                continue
            prev_close = float(series[days[idx - 1]]["close"])
            overnight_gap += replay._return(prev_close, float(day_row["open"])) or 0.0
        record = {
            "ticker": ticker,
            "entry_date": entry_day.isoformat(),
            "exit_date": exit_day.isoformat(),
            "entry_day": _safe_round(entry_day_return),
            "day_1_to_3": _safe_round(day_1_to_3),
            "day_4_to_10": _safe_round(day_4_to_10),
            "day_11_to_exit": _safe_round(day_11_to_exit),
            "exit_day": _safe_round(exit_day_return),
            "overnight_gap": _safe_round(overnight_gap),
            "intraday": _safe_round(intraday),
        }
        panel.append(record)
        for key in ("entry_day", "day_1_to_3", "day_4_to_10", "day_11_to_exit", "exit_day", "overnight_gap", "intraday"):
            agg[key] += float(record[key] or 0.0)
    avg_segments = {key: value / len(panel) for key, value in agg.items()} if panel else {}
    summary = summarize_holding_path(avg_segments)
    summary["verdict"] = "PASS"
    if summary["dominant_return_segment"] == "overnight_gap" and summary["path_dependency_warning"]:
        summary["verdict"] = "FAIL"
    elif summary["path_dependency_warning"]:
        summary["verdict"] = "WARNING"
    return panel, summary


def execution_interaction_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    interactions: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for row in rows:
        alpha = row.get("future_20d_alpha")
        if alpha is None:
            continue
        rank_bucket = "top1" if int(row.get("final_rank") or 9999) == 1 else "top5" if int(row.get("final_rank") or 9999) <= 5 else "rest"
        beta = float(row.get("beta_to_qqq") or 0.0)
        beta_bucket = "high_beta" if beta >= 1.5 else "low_beta"
        gap = float(row.get("gap_at_entry") or 0.0)
        gap_bucket = "gap_up" if gap > 0.02 else "gap_down" if gap < -0.02 else "flat_gap"
        keys = [
            f"rank_bucket x deployment_pass::{rank_bucket}|{int(bool(row.get('passed_deployment_gate')))}",
            f"rank_bucket x risk_pass::{rank_bucket}|{int(bool(row.get('passed_risk_gate')))}",
            f"sector x deployment_pass::{row.get('sector')}|{int(bool(row.get('passed_deployment_gate')))}",
            f"beta_bucket x risk_pass::{beta_bucket}|{int(bool(row.get('passed_risk_gate')))}",
            f"gap_bucket x selected_for_trade::{gap_bucket}|{int(bool(row.get('selected_for_trade')))}",
        ]
        for key in keys:
            interactions[key].append((str(row.get("ticker")), float(alpha)))
    summaries = []
    for key, values in interactions.items():
        if len(values) < 20:
            continue
        mean_alpha = statistics.mean(alpha for _, alpha in values)
        summaries.append({"interaction": key, "count": len(values), "mean_future_20d_alpha": round(mean_alpha, 6)})
    summaries.sort(key=lambda row: float(row["mean_future_20d_alpha"]), reverse=True)
    return {
        "strongest_positive_interactions": summaries[:5],
        "strongest_negative_interactions": sorted(summaries, key=lambda row: float(row["mean_future_20d_alpha"]))[:5],
        "interaction_concentration_warning": bool(summaries and abs(float(summaries[0]["mean_future_20d_alpha"])) > 2 * abs(float(summaries[min(4, len(summaries)-1)]["mean_future_20d_alpha"]))),
        "interpretation": "Alpha appears concentrated in a narrow interaction cell." if summaries else "No interaction cell had enough sample size.",
    }


def execution_path_verdict(
    funnel_summary: dict[str, Any],
    near_miss_summary: dict[str, Any],
    gate_knockout: dict[str, Any],
    exposure_report: dict[str, Any],
    entry_timing: dict[str, Any],
    holding_report: dict[str, Any],
) -> dict[str, Any]:
    current = gate_knockout["current"]
    no_post = gate_knockout["no_post_ranking_gates"]
    post_ranking_adds_value = (current.get("alpha") or 0.0) >= (no_post.get("alpha") or 0.0)
    rejected_worse = near_miss_summary["verdict"] == "PASS"
    survives_beta = exposure_report["verdict"] != "FAIL"
    timing_primary = entry_timing["verdict"] != "PASS"
    holding_fragile = bool(holding_report.get("path_dependency_warning"))
    explained = bool(funnel_summary.get("largest_alpha_lift_stage"))
    main_edge = funnel_summary.get("largest_alpha_lift_stage") or "unknown"
    if main_edge.endswith("_pass"):
        main_edge = main_edge.replace("_pass", "")
    if main_edge == "executed":
        main_edge = "execution_timing"
    if timing_primary:
        main_edge = "execution_timing"
    elif exposure_report["verdict"] == "WARNING":
        main_edge = "exposure"
    verdict_status = "PASS"
    warnings: list[str] = []
    if not explained or not rejected_worse or not survives_beta:
        verdict_status = "FAIL"
    elif not post_ranking_adds_value or holding_fragile or exposure_report["verdict"] == "WARNING":
        verdict_status = "WARNING"
    if not explained:
        warnings.append("Selected-trade advantage could not be cleanly attributed to a single stage.")
    if near_miss_summary["verdict"] in {"FAIL", "WARNING"}:
        warnings.append("Near-miss rejected trades are not clearly worse than executed trades on the full counterfactual test.")
    if not post_ranking_adds_value:
        warnings.append("Removing post-ranking gates improves or matches shadow alpha.")
    if exposure_report["verdict"] == "FAIL":
        warnings.append("Beta-adjusted alpha is not positive.")
    if timing_primary:
        warnings.append("Entry timing explains more of the edge than stable gate selection.")
    if holding_fragile:
        warnings.append("Holding-path PnL is concentrated in one segment.")
    return {
        "phase": "Phase 8 Execution Path Attribution Audit",
        "status": verdict_status,
        "final_answers": {
            "selected_trade_advantage_explained": "YES" if explained else "NO",
            "main_edge_layer": main_edge or "unknown",
            "post_ranking_gates_add_value": "YES" if post_ranking_adds_value else "NO",
            "rejected_trades_are_worse": "YES" if rejected_worse else "NO",
            "alpha_survives_beta_adjustment": "YES" if survives_beta else "NO",
            "entry_timing_is_primary_edge": "YES" if timing_primary else "NO",
            "holding_path_is_fragile": "YES" if holding_fragile else "NO",
            "safe_to_proceed_to_regime_audit": "YES" if verdict_status == "PASS" else "NO",
        },
        "key_metrics": {
            "largest_alpha_lift_stage": funnel_summary.get("largest_alpha_lift_stage"),
            "executed_minus_near_miss_alpha_spread": near_miss_summary["executed_minus_near_miss"]["alpha_spread"],
            "current_alpha": current.get("alpha"),
            "no_post_ranking_gates_alpha": no_post.get("alpha"),
            "beta_adjusted_alpha_vs_qqq": exposure_report["beta_adjusted_alpha"]["vs_qqq"],
            "beta_adjusted_alpha_vs_spy": exposure_report["beta_adjusted_alpha"]["vs_spy"],
            "holding_dominant_segment": holding_report.get("dominant_return_segment"),
        },
        "warnings": warnings,
        "files_generated": [],
    }


def build_report(payload: dict[str, Any]) -> str:
    verdict = payload["execution_path_verdict"]
    lines = [
        "# Phase 8 - Execution Path Attribution Audit",
        "",
        "## Objective",
        "- Explain why selected trades beat non-selected candidates despite failed ranking causality.",
        "",
        "## Context from Phase 7.5",
        "- Ranking causality failed.",
        "- Selected trades still beat non-selected candidates.",
        "- This audit attributes the edge to post-ranking gates, exposures, timing, or path dependence.",
        "",
        "## Methodology",
        "- Built a point-in-time candidate panel from the 24m replay artifact.",
        "- Added gate flags, risk-gate shadow state, entry timing fields, beta estimates, and future labels.",
        "- Compared executed trades, near-miss rejected trades, and shadow gate-knockout variants.",
        "",
        "## Key Findings",
        f"- Status: {verdict['status']}",
        f"- Main edge layer: {verdict['final_answers']['main_edge_layer']}",
        f"- Post-ranking gates add value: {verdict['final_answers']['post_ranking_gates_add_value']}",
        f"- Beta-adjusted alpha survives: {verdict['final_answers']['alpha_survives_beta_adjustment']}",
        "",
        "## Final Questions",
        f"### Q1: Selected trade advantage 是否能被解释？ {verdict['final_answers']['selected_trade_advantage_explained']}",
        f"### Q2: 主要 edge layer 是哪一层？ {verdict['final_answers']['main_edge_layer']}",
        f"### Q3: Post-ranking gates 是否增加价值？ {verdict['final_answers']['post_ranking_gates_add_value']}",
        f"### Q4: Rejected near-miss trades 是否明显更差？ {verdict['final_answers']['rejected_trades_are_worse']}",
        f"### Q5: Alpha 是否能通过 beta adjustment？ {verdict['final_answers']['alpha_survives_beta_adjustment']}",
        f"### Q6: Entry timing 是否是主要 edge？ {verdict['final_answers']['entry_timing_is_primary_edge']}",
        f"### Q7: Holding path 是否过度脆弱？ {verdict['final_answers']['holding_path_is_fragile']}",
        f"### Q8: 是否可以进入 Regime Audit？ {verdict['final_answers']['safe_to_proceed_to_regime_audit']}",
    ]
    if verdict["warnings"]:
        lines.extend(["", "## Warnings"])
        lines.extend([f"- {item}" for item in verdict["warnings"]])
    return "\n".join(lines) + "\n"


def main() -> None:
    dataset = load_candidate_panel()
    rows = dataset["rows"]
    _write_csv(OUT_PANEL, rows)

    funnel_rows, funnel_summary = funnel_gate_attribution(rows)
    _write_csv(OUT_FUNNEL_CSV, funnel_rows)
    OUT_FUNNEL_JSON.write_text(json.dumps(funnel_summary, indent=2) + "\n")

    near_miss_candidates = collect_near_miss_candidates(rows, current_trade_cutoff=int(dataset["coverage"]["ranking_cutoff"]))
    near_miss_rows, near_miss_summary = rejected_trade_counterfactual(dataset, rows)
    _write_csv(OUT_NEAR_MISS_CSV, near_miss_rows)
    OUT_NEAR_MISS_JSON.write_text(json.dumps(near_miss_summary, indent=2) + "\n")

    gate_knockout = gate_knockout_replay(dataset, rows)
    OUT_GATE_KNOCKOUT.write_text(json.dumps(gate_knockout, indent=2) + "\n")

    exposure_report = exposure_attribution_report(rows, near_miss_candidates)
    OUT_EXPOSURE.write_text(json.dumps(exposure_report, indent=2) + "\n")

    entry_timing = entry_timing_audit(rows, near_miss_candidates)
    OUT_ENTRY_TIMING.write_text(json.dumps(entry_timing, indent=2) + "\n")

    trade_path_panel, holding_report = holding_path_attribution(rows)
    _write_csv(OUT_TRADE_PATH, trade_path_panel)
    OUT_HOLDING.write_text(json.dumps(holding_report, indent=2) + "\n")

    interaction_report = execution_interaction_report(rows)
    OUT_INTERACTION.write_text(json.dumps(interaction_report, indent=2) + "\n")

    verdict = execution_path_verdict(
        funnel_summary=funnel_summary,
        near_miss_summary=near_miss_summary,
        gate_knockout=gate_knockout,
        exposure_report=exposure_report,
        entry_timing=entry_timing,
        holding_report=holding_report,
    )
    verdict["files_generated"] = [
        str(OUT_PANEL),
        str(OUT_FUNNEL_CSV),
        str(OUT_FUNNEL_JSON),
        str(OUT_NEAR_MISS_CSV),
        str(OUT_NEAR_MISS_JSON),
        str(OUT_GATE_KNOCKOUT),
        str(OUT_EXPOSURE),
        str(OUT_ENTRY_TIMING),
        str(OUT_HOLDING),
        str(OUT_TRADE_PATH),
        str(OUT_INTERACTION),
        str(OUT_VERDICT),
        str(OUT_AUDIT_JSON),
        str(OUT_AUDIT_MD),
    ]
    OUT_VERDICT.write_text(json.dumps(verdict, indent=2) + "\n")

    payload = {
        "funnel_gate_summary": funnel_summary,
        "rejected_trade_counterfactual_summary": near_miss_summary,
        "gate_knockout_replay": gate_knockout,
        "exposure_attribution_report": exposure_report,
        "entry_timing_audit": entry_timing,
        "holding_path_attribution": holding_report,
        "execution_interaction_report": interaction_report,
        "execution_path_verdict": verdict,
    }
    OUT_AUDIT_JSON.write_text(json.dumps(payload, indent=2) + "\n")
    OUT_AUDIT_MD.write_text(build_report(payload))

    for path in (
        OUT_PANEL,
        OUT_FUNNEL_CSV,
        OUT_FUNNEL_JSON,
        OUT_NEAR_MISS_CSV,
        OUT_NEAR_MISS_JSON,
        OUT_GATE_KNOCKOUT,
        OUT_EXPOSURE,
        OUT_ENTRY_TIMING,
        OUT_HOLDING,
        OUT_TRADE_PATH,
        OUT_INTERACTION,
        OUT_VERDICT,
        OUT_AUDIT_JSON,
        OUT_AUDIT_MD,
    ):
        print(f"Wrote {path}")


if __name__ == "__main__":
    main()
