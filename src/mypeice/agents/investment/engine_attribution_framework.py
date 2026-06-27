from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any


ENGINES: tuple[str, ...] = ("flow", "rs", "recovery", "rotation", "event")
SHORT_HORIZONS: tuple[int, ...] = (1, 2, 3, 5, 10, 20)
PRIMARY_SHORT_HORIZONS: tuple[int, ...] = (1, 2, 3)
SECONDARY_SHORT_HORIZONS: tuple[int, ...] = (5, 10)
MODE_NAMES: tuple[str, ...] = ("momentum", "recovery", "event")
ENGINE_SCORE_KEYS: dict[str, str] = {
    "flow": "flow_score",
    "rs": "rs_score",
    "recovery": "recovery_score",
    "rotation": "rotation_score",
    "event": "event_score",
}
MODE_FORMULAS: dict[str, str] = {
    "momentum": "0.45*rs + 0.40*flow + 0.10*event + 0.05*execution",
    "recovery": "0.45*recovery + 0.25*flow + 0.15*rs_stabilization + 0.10*event + 0.05*execution",
    "event": "0.40*event + 0.30*flow + 0.20*rs + 0.10*execution",
}
ABLATIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("A_flow_only", ("flow",)),
    ("B_flow_rs", ("flow", "rs")),
    ("C_flow_rs_recovery", ("flow", "rs", "recovery")),
    ("D_flow_rs_recovery_rotation", ("flow", "rs", "recovery", "rotation")),
    ("E_full_system", ("flow", "rs", "recovery", "rotation", "event")),
)


def load_json(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path: str | Path, payload: dict[str, Any]) -> Path:
    out = Path(path)
    out.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return out


def build_engine_attribution_report(candidate_rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [_normalize_candidate(row) for row in candidate_rows]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report_type": "phase4_engine_attribution",
        "candidate_count": len(rows),
        "candidate_ledger": rows,
        "engines": {engine: _engine_summary(rows, engine) for engine in ENGINES},
        "coverage": _coverage(rows),
    }


def build_engine_ablation_report(candidate_rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [_normalize_candidate(row) for row in candidate_rows]
    ablations = []
    for label, engines in ABLATIONS:
        selected = _select_daily_candidates(rows, engines)
        metrics = _performance_metrics(selected)
        ablations.append({"variant": label, "engines": list(engines), **metrics})
    incremental = []
    for idx in range(1, len(ablations)):
        current = ablations[idx]
        previous = ablations[idx - 1]
        added_engine = current["engines"][-1]
        incremental.append(
            {
                "added_engine": added_engine,
                "from_variant": previous["variant"],
                "to_variant": current["variant"],
                "return_delta": _delta(current.get("return"), previous.get("return")),
                "sharpe_delta": _delta(current.get("sharpe"), previous.get("sharpe")),
                "max_drawdown_delta": _delta(current.get("max_drawdown"), previous.get("max_drawdown")),
                "win_rate_delta": _delta(current.get("win_rate"), previous.get("win_rate")),
                "turnover_delta": _delta(current.get("turnover"), previous.get("turnover")),
            }
        )
    reducers = [
        row["added_engine"]
        for row in incremental
        if (row.get("return_delta") is not None and row["return_delta"] < 0)
        or (row.get("sharpe_delta") is not None and row["sharpe_delta"] < 0)
    ]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report_type": "phase4_engine_ablation",
        "method": "daily_candidate_selection_by_engine_subset_forward_20d",
        "ablations": ablations,
        "incremental_performance": incremental,
        "engines_that_reduce_performance": sorted(set(reducers), key=reducers.index),
    }


def build_engine_contribution_matrix(candidate_rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [_normalize_candidate(row) for row in candidate_rows]
    totals = {engine: {"engine": engine, "attributed_pnl": 0.0, "score_weight_sum": 0.0} for engine in ENGINES}
    total_pnl = 0.0
    for row in rows:
        pnl = _float(row.get("realized_pnl"))
        if pnl is None:
            continue
        total_pnl += pnl
        scores = {engine: max(0.0, _float(row.get(ENGINE_SCORE_KEYS[engine])) or 0.0) for engine in ENGINES}
        score_sum = sum(scores.values())
        if score_sum <= 0:
            continue
        for engine, score in scores.items():
            weight = score / score_sum
            totals[engine]["attributed_pnl"] += pnl * weight
            totals[engine]["score_weight_sum"] += weight
    engine_rows = []
    for idx, engine in enumerate(ENGINES):
        row = totals[engine]
        attributed = round(row["attributed_pnl"], 2)
        if total_pnl and idx == len(ENGINES) - 1:
            pct = round(1.0 - sum(item["pnl_attribution_pct"] for item in engine_rows), 6)
        else:
            pct = round(attributed / total_pnl, 6) if total_pnl else None
        engine_rows.append(
            {
                "engine": engine,
                "attributed_pnl": attributed,
                "pnl_attribution_pct": pct,
                "score_weight_sum": round(row["score_weight_sum"], 6),
            }
        )
    summaries = {engine: _engine_summary(rows, engine) for engine in ENGINES}
    alpha_generators = [
        engine
        for engine, summary in summaries.items()
        if (summary.get("top_vs_bottom_spread_20d") or 0.0) > 0
        and (summary.get("mean_forward_20d_top_quintile") or 0.0) > 0
    ]
    noise_layers = [engine for engine in ENGINES if engine not in alpha_generators]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report_type": "phase4_engine_contribution_matrix",
        "total_realized_pnl": round(total_pnl, 2),
        "engine_rows": engine_rows,
        "engine_forward_alpha": summaries,
        "success_criteria": {
            "alpha_generators": alpha_generators,
            "narrative_or_noise_layers": noise_layers,
        },
    }


def build_short_horizon_engine_decay_report(candidate_rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [_normalize_candidate(row) for row in candidate_rows]
    engines = {engine: _short_horizon_engine_summary(rows, engine) for engine in ENGINES}
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report_type": "phase5_short_horizon_engine_decay",
        "primary_objective": "short_horizon_active_profit",
        "primary_horizons": [f"forward_{h}d" for h in PRIMARY_SHORT_HORIZONS],
        "secondary_horizons": [f"forward_{h}d" for h in SECONDARY_SHORT_HORIZONS],
        "diagnostic_horizon": "forward_20d",
        "candidate_count": len(rows),
        "engines": engines,
    }


def build_mode_short_horizon_report(candidate_rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [_normalize_candidate(row) for row in candidate_rows]
    modes: dict[str, dict[str, Any]] = {}
    for mode in MODE_NAMES:
        scored = [_with_mode_score(row, mode) for row in rows]
        ranked = sorted(scored, key=lambda row: _float(row.get(f"{mode}_score")) or float("-inf"), reverse=True)
        bucket_size = max(1, math.ceil(len(ranked) * 0.2)) if ranked else 0
        top = ranked[:bucket_size]
        curve = _horizon_curve(top)
        best = _best_horizon(curve, primary_only=True)
        top_candidate = ranked[0] if ranked else None
        modes[mode] = {
            "mode": mode,
            "score_formula": MODE_FORMULAS[mode],
            "candidate_count": len(ranked),
            "alpha_curve": curve,
            "best_primary_horizon": best,
            "diagnostic_20d": curve.get("forward_20d"),
            "top_candidate": _mode_candidate_snapshot(top_candidate, mode) if top_candidate else None,
            "mode_pnl_contribution": round(sum(_float(row.get("realized_pnl")) or 0.0 for row in top), 2),
        }
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report_type": "phase5_mode_short_horizon",
        "primary_objective": "1d_2d_3d_5d_active_profit",
        "modes": modes,
    }


def build_refresh_cadence_backtest_report(candidate_rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [_normalize_candidate(row) for row in candidate_rows]
    report_modes: dict[str, Any] = {}
    for mode in MODE_NAMES:
        mode_rows = [_with_mode_score(row, mode) for row in rows]
        cadence_results: dict[str, Any] = {}
        for cadence in (1, 2, 3, 5):
            cadence_key = f"{cadence}d"
            cadence_results[cadence_key] = {}
            for topn in (1, 3, 5):
                cadence_results[cadence_key][f"top{topn}"] = _cadence_backtest(
                    mode_rows,
                    mode=mode,
                    cadence_days=cadence,
                    topn=topn,
                )
        best = _best_cadence(cadence_results)
        report_modes[mode] = {
            "mode": mode,
            "cadence_results": cadence_results,
            "optimal_refresh_cadence": best,
        }
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report_type": "phase5_refresh_cadence_backtest",
        "method": "rebalance on historical scorecard dates, score by mode, use matching forward horizon for cadence",
        "modes": report_modes,
    }


def build_topn_short_horizon_report(candidate_rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [_normalize_candidate(row) for row in candidate_rows]
    report: dict[str, Any] = {"topn": {}}
    for topn in (1, 3, 5):
        top_key = f"top{topn}"
        report["topn"][top_key] = {}
        for mode in MODE_NAMES:
            mode_rows = [_with_mode_score(row, mode) for row in rows]
            report["topn"][top_key][mode] = {
                f"forward_{h}d": _topn_horizon_summary(mode_rows, mode=mode, topn=topn, horizon=h)
                for h in SHORT_HORIZONS
            }
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report_type": "phase5_topn_short_horizon",
        **report,
    }


def build_phase5_short_horizon_summary(
    decay_report: dict[str, Any],
    mode_report: dict[str, Any],
    cadence_report: dict[str, Any],
) -> dict[str, Any]:
    engines = decay_report.get("engines") or {}
    flow_best = (engines.get("flow") or {}).get("best_primary_horizon")
    rs_best = (engines.get("rs") or {}).get("best_primary_horizon")
    rs_flow_confirmed = flow_best in {"forward_1d", "forward_2d", "forward_3d"} and rs_best in {
        "forward_1d",
        "forward_2d",
        "forward_3d",
    }
    modes = mode_report.get("modes") or {}
    momentum_best = (modes.get("momentum") or {}).get("best_primary_horizon")
    recovery_best = (modes.get("recovery") or {}).get("best_primary_horizon")
    optimal = {
        mode: payload.get("optimal_refresh_cadence")
        for mode, payload in (cadence_report.get("modes") or {}).items()
    }
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report_type": "phase5_short_horizon_summary",
        "uses_20d_as_primary": False,
        "best_horizon_by_engine": {
            engine: (payload or {}).get("best_primary_horizon")
            for engine, payload in engines.items()
        },
        "best_horizon_by_mode": {
            mode: (payload or {}).get("best_primary_horizon")
            for mode, payload in modes.items()
        },
        "rs_flow_edge_1_3d": {
            "status": "confirmed" if rs_flow_confirmed else "not_confirmed",
            "flow_best_horizon": flow_best,
            "rs_best_horizon": rs_best,
        },
        "recovery_needs_longer_than_momentum": {
            "status": _horizon_rank(recovery_best) > _horizon_rank(momentum_best),
            "momentum_best_horizon": momentum_best,
            "recovery_best_horizon": recovery_best,
        },
        "optimal_refresh_cadence": optimal,
        "primary_conclusion": _phase5_conclusion(decay_report, mode_report, cadence_report),
    }


def build_candidate_rows_from_replay(
    report: dict[str, Any],
    *,
    price_provider: Any | None = None,
    benchmark: str | None = None,
) -> list[dict[str, Any]]:
    scorecard_rows = [dict(row) for row in report.get("scorecard_rows") or []]
    final_ranks = _rank_by_date(scorecard_rows)
    realized_pnl = _realized_pnl_by_candidate(report)
    benchmark_symbol = benchmark or str((report.get("config") or {}).get("benchmark") or "QQQ")
    config = report.get("config") or {}
    forward_labeler = _ForwardLabeler(
        price_provider,
        benchmark_symbol,
        start_date=str(config.get("start_date") or ""),
        end_date=str(config.get("end_date") or ""),
    )
    rows = []
    for row in scorecard_rows:
        ticker = _ticker(row)
        as_of = str(row.get("date") or "")
        candidate = {
            "date": as_of,
            "ticker": ticker,
            "flow_score": _flow_score(row),
            "rs_score": _rs_score(row),
            "recovery_score": _recovery_score(row),
            "rotation_score": _rotation_score(row),
            "event_score": _event_score(row),
            "execution_score": _execution_score(row),
            "final_rank": final_ranks.get((as_of, ticker)),
            "realized_pnl": realized_pnl.get((as_of, ticker), 0.0),
        }
        labels = forward_labeler.labels(ticker, as_of)
        candidate.update(labels)
        rows.append(_normalize_candidate(candidate))
    return rows


def _engine_summary(rows: list[dict[str, Any]], engine: str) -> dict[str, Any]:
    key = ENGINE_SCORE_KEYS[engine]
    labeled = [row for row in rows if row.get("forward_20d") is not None and row.get(key) is not None]
    if not labeled:
        return {
            "engine": engine,
            "candidate_count": 0,
            "mean_forward_20d_top_quintile": None,
            "mean_forward_20d_bottom_quintile": None,
            "top_vs_bottom_spread_20d": None,
            "realized_pnl_when_top_quintile": None,
            "verdict": "insufficient_evidence",
        }
    ranked = sorted(labeled, key=lambda row: float(row.get(key) or 0.0), reverse=True)
    bucket_size = max(1, math.ceil(len(ranked) * 0.2))
    top = ranked[:bucket_size]
    bottom = ranked[-bucket_size:]
    top_mean = _mean([row.get("forward_20d") for row in top])
    bottom_mean = _mean([row.get("forward_20d") for row in bottom])
    spread = _delta(top_mean, bottom_mean)
    return {
        "engine": engine,
        "candidate_count": len(labeled),
        "mean_score": _mean([row.get(key) for row in labeled]),
        "mean_forward_5d_top_quintile": _mean([row.get("forward_5d") for row in top]),
        "mean_forward_10d_top_quintile": _mean([row.get("forward_10d") for row in top]),
        "mean_forward_20d_top_quintile": top_mean,
        "mean_forward_20d_bottom_quintile": bottom_mean,
        "top_vs_bottom_spread_20d": spread,
        "realized_pnl_when_top_quintile": round(sum(_float(row.get("realized_pnl")) or 0.0 for row in top), 2),
        "verdict": "alpha_generator" if (top_mean or 0.0) > 0 and (spread or 0.0) > 0 else "noise_or_drag",
    }


def _short_horizon_engine_summary(rows: list[dict[str, Any]], engine: str) -> dict[str, Any]:
    key = ENGINE_SCORE_KEYS[engine]
    labeled = [row for row in rows if row.get(key) is not None]
    ranked = sorted(labeled, key=lambda row: float(row.get(key) or 0.0), reverse=True)
    bucket_size = max(1, math.ceil(len(ranked) * 0.2)) if ranked else 0
    top = ranked[:bucket_size]
    bottom = ranked[-bucket_size:] if bucket_size else []
    top_curve = _horizon_curve(top)
    bottom_curve = _horizon_curve(bottom)
    spread_curve = {
        key_: _delta(top_curve.get(key_), bottom_curve.get(key_))
        for key_ in top_curve
    }
    best = _best_horizon(top_curve, primary_only=True)
    return {
        "engine": engine,
        "candidate_count": len(labeled),
        "alpha_decay_curve": top_curve,
        "bottom_quintile_decay_curve": bottom_curve,
        "top_vs_bottom_spread_curve": spread_curve,
        "best_primary_horizon": best,
        "diagnostic_20d": top_curve.get("forward_20d"),
        "verdict": "short_horizon_alpha" if best in {"forward_1d", "forward_2d", "forward_3d"} else "longer_or_diagnostic_only",
    }


def _horizon_curve(rows: list[dict[str, Any]]) -> dict[str, float | None]:
    return {
        f"forward_{h}d": _mean([row.get(f"forward_{h}d") for row in rows])
        for h in SHORT_HORIZONS
    }


def _best_horizon(curve: dict[str, Any], *, primary_only: bool) -> str | None:
    horizons = PRIMARY_SHORT_HORIZONS if primary_only else SHORT_HORIZONS
    candidates = [
        (f"forward_{h}d", _float(curve.get(f"forward_{h}d")))
        for h in horizons
        if _float(curve.get(f"forward_{h}d")) is not None
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda item: (item[1], -_horizon_rank(item[0])))[0]


def _horizon_rank(label: str | None) -> int:
    if not label:
        return -1
    try:
        return int(label.replace("forward_", "").replace("d", ""))
    except ValueError:
        return -1


def _with_mode_score(row: dict[str, Any], mode: str) -> dict[str, Any]:
    out = dict(row)
    out[f"{mode}_score"] = _mode_score(row, mode)
    return out


def _mode_score(row: dict[str, Any], mode: str) -> float:
    flow = _float(row.get("flow_score")) or 0.0
    rs = _float(row.get("rs_score")) or 0.0
    recovery = _float(row.get("recovery_score")) or 0.0
    event = _float(row.get("event_score")) or 0.0
    execution = _float(row.get("execution_score")) or 0.0
    rs_stabilization = _rs_stabilization_score(row)
    if mode == "momentum":
        return round(0.45 * rs + 0.40 * flow + 0.10 * event + 0.05 * execution, 6)
    if mode == "recovery":
        return round(
            0.45 * recovery
            + 0.25 * flow
            + 0.15 * rs_stabilization
            + 0.10 * event
            + 0.05 * execution,
            6,
        )
    if mode == "event":
        return round(0.40 * event + 0.30 * flow + 0.20 * rs + 0.10 * execution, 6)
    raise ValueError(f"Unknown mode: {mode}")


def _rs_stabilization_score(row: dict[str, Any]) -> float:
    rs = _float(row.get("rs_score")) or 0.0
    recovery = _float(row.get("recovery_score")) or 0.0
    return round((rs * 0.6) + (recovery * 0.4), 6)


def _mode_candidate_snapshot(row: dict[str, Any], mode: str) -> dict[str, Any]:
    return {
        "date": row.get("date"),
        "ticker": row.get("ticker"),
        "score": row.get(f"{mode}_score"),
        "forward_1d": row.get("forward_1d"),
        "forward_3d": row.get("forward_3d"),
        "forward_5d": row.get("forward_5d"),
        "realized_pnl": row.get("realized_pnl"),
    }


def _cadence_backtest(
    rows: list[dict[str, Any]],
    *,
    mode: str,
    cadence_days: int,
    topn: int,
) -> dict[str, Any]:
    horizon_key = f"forward_{cadence_days}d"
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row.get(horizon_key) is not None:
            by_date[str(row.get("date") or "")].append(row)
    selected_periods = []
    prev_tickers: set[str] | None = None
    turnover_values: list[float] = []
    for idx, day in enumerate(sorted(by_date)):
        if idx % cadence_days != 0:
            continue
        ranked = sorted(
            by_date[day],
            key=lambda row: _float(row.get(f"{mode}_score")) or float("-inf"),
            reverse=True,
        )[:topn]
        if not ranked:
            continue
        period_return = _mean([row.get(horizon_key) for row in ranked])
        if period_return is None:
            continue
        tickers = {str(row.get("ticker") or "") for row in ranked}
        if prev_tickers is not None:
            overlap = len(prev_tickers & tickers)
            turnover_values.append(1.0 - overlap / max(1, topn))
        prev_tickers = tickers
        selected_periods.append(
            {
                "date": day,
                "return": period_return,
                "tickers": sorted(tickers),
                "pnl": sum(_float(row.get("realized_pnl")) or 0.0 for row in ranked),
            }
        )
    returns = [float(row["return"]) for row in selected_periods]
    cumulative = _compound_return(returns)
    return {
        "holding_period_days": cadence_days,
        "average_holding_period": cadence_days,
        "sample_count": len(returns),
        "cumulative_return": cumulative,
        "return": _mean(returns),
        "sharpe": _sharpe(returns),
        "max_drawdown": _max_drawdown(returns),
        "hit_rate": round(sum(1 for value in returns if value > 0) / len(returns), 6) if returns else None,
        "turnover": _mean(turnover_values),
        "mode_pnl_contribution": round(sum(row["pnl"] for row in selected_periods), 2),
    }


def _best_cadence(cadence_results: dict[str, Any]) -> dict[str, Any]:
    candidates = []
    for cadence, topn_rows in cadence_results.items():
        for topn, metrics in topn_rows.items():
            ret = _float(metrics.get("return"))
            sharpe = _float(metrics.get("sharpe")) or 0.0
            if ret is not None:
                candidates.append((ret, sharpe, cadence, topn, metrics))
    if not candidates:
        return {"cadence": None, "topn": None}
    _, _, cadence, topn, metrics = max(candidates, key=lambda item: (item[0], item[1]))
    return {"cadence": cadence, "topn": topn, "return": metrics.get("return"), "sharpe": metrics.get("sharpe")}


def _topn_horizon_summary(
    rows: list[dict[str, Any]],
    *,
    mode: str,
    topn: int,
    horizon: int,
) -> dict[str, Any]:
    horizon_key = f"forward_{horizon}d"
    selected = []
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row.get(horizon_key) is not None:
            by_date[str(row.get("date") or "")].append(row)
    for day in sorted(by_date):
        selected.extend(
            sorted(
                by_date[day],
                key=lambda row: _float(row.get(f"{mode}_score")) or float("-inf"),
                reverse=True,
            )[:topn]
        )
    values = [float(row[horizon_key]) for row in selected if row.get(horizon_key) is not None]
    return {
        "sample_count": len(values),
        "mean_alpha": _mean(values),
        "cumulative_return": _compound_return(values),
        "sharpe": _sharpe(values),
        "max_drawdown": _max_drawdown(values),
        "hit_rate": round(sum(1 for value in values if value > 0) / len(values), 6) if values else None,
        "mode_pnl_contribution": round(sum(_float(row.get("realized_pnl")) or 0.0 for row in selected), 2),
    }


def _compound_return(returns: list[float]) -> float | None:
    if not returns:
        return None
    equity = 1.0
    for ret in returns:
        equity *= 1.0 + ret
    return round(equity - 1.0, 6)


def _phase5_conclusion(
    decay_report: dict[str, Any],
    mode_report: dict[str, Any],
    cadence_report: dict[str, Any],
) -> str:
    engines = decay_report.get("engines") or {}
    flow = (engines.get("flow") or {}).get("best_primary_horizon")
    rs = (engines.get("rs") or {}).get("best_primary_horizon")
    cadence = {
        mode: payload.get("optimal_refresh_cadence")
        for mode, payload in (cadence_report.get("modes") or {}).items()
    }
    return (
        f"Primary short-horizon evidence: flow best={flow}, rs best={rs}; "
        f"mode cadence choices={cadence}. 20D remains diagnostic only."
    )


def _select_daily_candidates(rows: list[dict[str, Any]], engines: tuple[str, ...]) -> list[dict[str, Any]]:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row.get("forward_20d") is None:
            continue
        by_date[str(row.get("date") or "")].append(row)
    selected = []
    for day in sorted(by_date):
        candidates = by_date[day]
        if not candidates:
            continue
        selected.append(max(candidates, key=lambda row: _composite_score(row, engines)))
    return selected


def _performance_metrics(selected: list[dict[str, Any]]) -> dict[str, Any]:
    returns = [_float(row.get("forward_20d")) for row in selected if row.get("forward_20d") is not None]
    returns = [float(value) for value in returns if value is not None]
    total_return = round(statistics.mean(returns), 6) if returns else None
    sharpe = _sharpe(returns)
    tickers = [str(row.get("ticker") or "") for row in selected]
    changes = sum(1 for idx in range(1, len(tickers)) if tickers[idx] != tickers[idx - 1])
    return {
        "sample_count": len(returns),
        "cagr": _cagr(total_return, len(returns)) if total_return is not None else None,
        "return": total_return,
        "sharpe": sharpe,
        "max_drawdown": _max_drawdown(returns),
        "win_rate": round(sum(1 for value in returns if value > 0) / len(returns), 6) if returns else None,
        "turnover": round(changes / max(1, len(tickers) - 1), 6) if tickers else None,
    }


def _normalize_candidate(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "date": row.get("date"),
        "ticker": _ticker(row),
        "flow_score": _round_float(row.get("flow_score")),
        "rs_score": _round_float(row.get("rs_score")),
        "recovery_score": _round_float(row.get("recovery_score")),
        "rotation_score": _round_float(row.get("rotation_score")),
        "event_score": _round_float(row.get("event_score")),
        "execution_score": _round_float(row.get("execution_score")),
        "final_rank": row.get("final_rank"),
        "realized_pnl": _round_float(row.get("realized_pnl")),
        "forward_1d": _round_float(row.get("forward_1d")),
        "forward_2d": _round_float(row.get("forward_2d")),
        "forward_3d": _round_float(row.get("forward_3d")),
        "forward_5d": _round_float(row.get("forward_5d")),
        "forward_10d": _round_float(row.get("forward_10d")),
        "forward_20d": _round_float(row.get("forward_20d")),
    }


def _coverage(rows: list[dict[str, Any]]) -> dict[str, Any]:
    count = len(rows)
    return {
        "candidate_count": count,
        "forward_5d_labeled": sum(1 for row in rows if row.get("forward_5d") is not None),
        "forward_1d_labeled": sum(1 for row in rows if row.get("forward_1d") is not None),
        "forward_2d_labeled": sum(1 for row in rows if row.get("forward_2d") is not None),
        "forward_3d_labeled": sum(1 for row in rows if row.get("forward_3d") is not None),
        "forward_10d_labeled": sum(1 for row in rows if row.get("forward_10d") is not None),
        "forward_20d_labeled": sum(1 for row in rows if row.get("forward_20d") is not None),
        "realized_pnl_nonzero": sum(1 for row in rows if row.get("realized_pnl") not in (None, 0.0)),
        "score_coverage": {
            engine: sum(1 for row in rows if row.get(ENGINE_SCORE_KEYS[engine]) is not None)
            for engine in ENGINES
        },
    }


def _rank_by_date(rows: list[dict[str, Any]]) -> dict[tuple[str, str], int]:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_date[str(row.get("date") or "")].append(row)
    ranks: dict[tuple[str, str], int] = {}
    for day, day_rows in by_date.items():
        ranked = sorted(day_rows, key=lambda row: _final_score(row), reverse=True)
        for idx, row in enumerate(ranked, start=1):
            ranks[(day, _ticker(row))] = idx
    return ranks


def _realized_pnl_by_candidate(report: dict[str, Any]) -> dict[tuple[str, str], float]:
    trade_by_entry = {
        (_ticker(row), str(row.get("entry_date") or "")): _float(row.get("pnl")) or 0.0
        for row in report.get("trades") or []
    }
    result: dict[tuple[str, str], float] = defaultdict(float)
    for deployment in report.get("deployments") or []:
        ticker = _ticker(deployment)
        checkpoint = str(deployment.get("date") or "")
        entry = str(deployment.get("entry_date") or "")
        if ticker and checkpoint:
            result[(checkpoint, ticker)] += trade_by_entry.get((ticker, entry), 0.0)
    return dict(result)


class _ForwardLabeler:
    def __init__(
        self,
        price_provider: Any | None,
        benchmark: str,
        *,
        start_date: str = "",
        end_date: str = "",
    ) -> None:
        self.price_provider = price_provider
        self.benchmark = benchmark
        self.start_date = start_date
        self.end_date = end_date
        self._cache: dict[str, list[dict[str, Any]]] = {}

    def labels(self, ticker: str, as_of: str) -> dict[str, float | None]:
        return {
            "forward_1d": self._forward_alpha(ticker, as_of, 1),
            "forward_2d": self._forward_alpha(ticker, as_of, 2),
            "forward_3d": self._forward_alpha(ticker, as_of, 3),
            "forward_5d": self._forward_alpha(ticker, as_of, 5),
            "forward_10d": self._forward_alpha(ticker, as_of, 10),
            "forward_20d": self._forward_alpha(ticker, as_of, 20),
        }

    def _forward_alpha(self, ticker: str, as_of: str, horizon: int) -> float | None:
        ticker_return = self._future_return(ticker, as_of, horizon)
        benchmark_return = self._future_return(self.benchmark, as_of, horizon)
        if ticker_return is None or benchmark_return is None:
            return None
        return round(ticker_return - benchmark_return, 6)

    def _future_return(self, ticker: str, as_of: str, horizon: int) -> float | None:
        rows = self._price_rows(ticker, as_of)
        if not rows:
            return None
        idx = None
        for i, row in enumerate(rows):
            if str(row.get("date") or "") <= as_of:
                idx = i
        if idx is None or idx + horizon >= len(rows):
            return None
        start = _float(rows[idx].get("close"))
        end = _float(rows[idx + horizon].get("close"))
        if start is None or end is None or start == 0:
            return None
        return (end - start) / start

    def _price_rows(self, ticker: str, as_of: str) -> list[dict[str, Any]]:
        if self.price_provider is None:
            return []
        if ticker in self._cache:
            return self._cache[ticker]
        try:
            start_base = date.fromisoformat(self.start_date) if self.start_date else date.fromisoformat(as_of)
            end_base = date.fromisoformat(self.end_date) if self.end_date else date.fromisoformat(as_of)
            today = datetime.now(timezone.utc).date()
            start = (start_base - timedelta(days=5)).isoformat()
            end = min(end_base + timedelta(days=45), today).isoformat()
            rows = self.price_provider.get_price_range(ticker, start, end)
        except Exception:
            rows = []
        self._cache[ticker] = sorted(rows, key=lambda row: str(row.get("date") or ""))
        return self._cache[ticker]


def _flow_score(row: dict[str, Any]) -> float | None:
    return _first_float(
        (row.get("active_factor_values") or {}).get("capital_flow_score"),
        (row.get("capital_flow") or {}).get("score"),
        ((row.get("agent_replay") or {}).get("capital_flow") or {}).get("score"),
    )


def _rs_score(row: dict[str, Any]) -> float | None:
    capital_flow = (row.get("capital_flow") or {}) or ((row.get("agent_replay") or {}).get("capital_flow") or {})
    return _first_float(
        (row.get("active_factor_values") or {}).get("relative_strength"),
        capital_flow.get("relative_strength_score"),
        ((capital_flow.get("components") or {}).get("relative_strength")),
    )


def _recovery_score(row: dict[str, Any]) -> float | None:
    values = row.get("active_factor_values") or {}
    return _first_float(
        values.get("recovery_score"),
        values.get("experience_score"),
        values.get("survivor_score"),
        values.get("failure_memory_score"),
        ((row.get("ranking_components") or {}).get("experience_layer") or {}).get("value"),
    )


def _rotation_score(row: dict[str, Any]) -> float | None:
    capital_flow = (row.get("capital_flow") or {}) or ((row.get("agent_replay") or {}).get("capital_flow") or {})
    return _first_float(
        (row.get("active_factor_values") or {}).get("rotation_alignment"),
        capital_flow.get("theme_rotation_score"),
        ((capital_flow.get("components") or {}).get("theme_rotation")),
        ((row.get("ranking_components") or {}).get("rotation_layer") or {}).get("value"),
    )


def _event_score(row: dict[str, Any]) -> float | None:
    capital_flow = (row.get("capital_flow") or {}) or ((row.get("agent_replay") or {}).get("capital_flow") or {})
    return _first_float(
        (row.get("active_factor_values") or {}).get("event_quality"),
        (row.get("active_factor_values") or {}).get("catalyst_quality"),
        capital_flow.get("event_reaction_score"),
        ((row.get("ranking_components") or {}).get("event_layer") or {}).get("value"),
    )


def _execution_score(row: dict[str, Any]) -> float | None:
    entry_state = ((row.get("agent_replay") or {}).get("entry_state_machine") or {})
    deployment_limit = _float(entry_state.get("deployment_limit"))
    if deployment_limit is not None:
        return max(0.0, min(100.0, deployment_limit * 100.0))
    return _first_float(
        (row.get("active_factor_values") or {}).get("confirmation_score"),
        row.get("execution_score"),
        50.0,
    )


def _final_score(row: dict[str, Any]) -> float:
    return _first_float(row.get("final_ranking_score"), row.get("ranking_score"), row.get("score")) or 0.0


def _composite_score(row: dict[str, Any], engines: tuple[str, ...]) -> float:
    values = [_float(row.get(ENGINE_SCORE_KEYS[engine])) for engine in engines]
    nums = [float(value) for value in values if value is not None]
    return sum(nums) / len(nums) if nums else float("-inf")


def _sharpe(returns: list[float]) -> float | None:
    if len(returns) < 2:
        return None
    std = statistics.pstdev(returns)
    if std == 0:
        return None
    return round((statistics.mean(returns) / std) * math.sqrt(252 / 20), 6)


def _max_drawdown(returns: list[float]) -> float | None:
    if not returns:
        return None
    equity = 1.0
    peak = 1.0
    max_dd = 0.0
    for ret in returns:
        equity *= 1.0 + ret
        peak = max(peak, equity)
        drawdown = (equity / peak) - 1.0
        max_dd = min(max_dd, drawdown)
    return round(max_dd, 6)


def _cagr(total_return: float | None, sample_count: int) -> float | None:
    if total_return is None or sample_count <= 0:
        return None
    if 1.0 + total_return <= 0:
        return -1.0
    return round((1.0 + total_return) ** (252.0 / 20.0) - 1.0, 6)


def _mean(values: list[Any]) -> float | None:
    nums = [_float(value) for value in values]
    nums = [float(value) for value in nums if value is not None]
    return round(statistics.mean(nums), 6) if nums else None


def _delta(new: Any, old: Any) -> float | None:
    n = _float(new)
    o = _float(old)
    if n is None or o is None:
        return None
    return round(n - o, 6)


def _round_float(value: Any) -> float | None:
    num = _float(value)
    return round(num, 6) if num is not None else None


def _first_float(*values: Any) -> float | None:
    for value in values:
        num = _float(value)
        if num is not None:
            return num
    return None


def _float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _ticker(row: dict[str, Any]) -> str:
    return str(row.get("ticker") or "").upper().strip()
