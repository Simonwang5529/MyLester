from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

from mypeice.agents.investment.portfolio_conversion_audit import (
    build_deployment_funnel,
    build_execution_rejection_audit,
    build_portfolio_participation,
)

WINDOW_MONTHS: dict[str, int] = {
    "3M": 3,
    "6M": 6,
    "12M": 12,
    "18M": 18,
    "24M": 24,
}


def load_report(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_report(path: str | Path, payload: dict[str, Any]) -> Path:
    out = Path(path)
    out.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return out


def compare_portfolio_to_benchmarks(
    *,
    price_provider: Any,
    report: dict[str, Any],
    benchmarks: tuple[str, ...] = ("QQQ", "SPY"),
) -> dict[str, Any]:
    config = report.get("config") or {}
    start_date = str(config.get("start_date") or "")
    end_date = str(config.get("end_date") or "")
    portfolio = (report.get("layer_metrics") or {}).get("portfolio") or {}
    portfolio_return_pct = round(float(portfolio.get("total_return") or 0.0) * 100.0, 2)
    rows: dict[str, Any] = {}
    for benchmark in benchmarks:
        bm_return_pct = _period_return_pct(price_provider, benchmark.upper(), start_date, end_date)
        rows[benchmark.upper()] = {
            "benchmark": benchmark.upper(),
            "tracking_since": start_date,
            "tracking_until": end_date,
            "portfolio_return_pct": portfolio_return_pct,
            "benchmark_return_pct": bm_return_pct,
            "alpha_pct": (
                round(portfolio_return_pct - bm_return_pct, 2)
                if bm_return_pct is not None
                else None
            ),
        }
    return {
        "tracking_since": start_date,
        "tracking_until": end_date,
        "portfolio": {
            "tracking_since": start_date,
            "current_value": portfolio.get("end_value"),
            "all_time_return_pct": portfolio_return_pct,
        },
        "benchmarks": rows,
    }


def build_window_summary(
    *,
    horizon: str,
    report: dict[str, Any],
    benchmark_comparison: dict[str, Any] | None = None,
    sizing_comparison: dict[str, Any] | None = None,
) -> dict[str, Any]:
    lm = report.get("layer_metrics") or {}
    portfolio = lm.get("portfolio") or {}
    deployment = lm.get("deployment") or {}
    trade_metrics = deployment.get("trade_metrics") or {}
    failure_audit = deployment.get("failure_memory_audit") or {}
    constructive_audit = deployment.get("constructive_shadow_probe_audit") or {}
    contribution = lm.get("contribution") or {}
    benchmark_rows = (benchmark_comparison or {}).get("benchmarks") or {}
    qqq = benchmark_rows.get("QQQ") or {}
    spy = benchmark_rows.get("SPY") or {}
    funnel = build_deployment_funnel(report)
    participation = build_portfolio_participation(report)
    execution_rejection = build_execution_rejection_audit(report)
    return {
        "horizon": horizon,
        "date_range": {
            "start_date": report.get("config", {}).get("start_date"),
            "end_date": report.get("config", {}).get("end_date"),
        },
        "signal_flow_audit": funnel,
        "deployment_funnel": funnel,
        "execution_rejection_audit": execution_rejection,
        "portfolio_participation": participation,
        "constructive_shadow_probe_audit": constructive_audit,
        "world_model": _world_model_summary(lm),
        "regime": _regime_summary(lm),
        "rotation": _rotation_summary(lm),
        "flow_rs": _opportunity_summary(lm),
        "thesis": _thesis_summary(lm),
        "experience": _experience_summary(lm),
        "constructive_shadow_probe": _constructive_shadow_probe_summary(lm),
        "failure_memory": _failure_memory_summary(lm),
        "sizing": _sizing_summary(report, lm),
        "sizing_comparison": sizing_comparison or {},
        "portfolio": {
            "total_return": portfolio.get("total_return"),
            "portfolio_alpha": qqq.get("alpha_pct"),
            "qqq_alpha": qqq.get("alpha_pct"),
            "spy_alpha": spy.get("alpha_pct"),
            "contribution_delta": qqq.get("alpha_pct"),
            "sharpe_daily": portfolio.get("sharpe_daily"),
            "sortino_daily": portfolio.get("sortino_daily"),
            "max_drawdown": portfolio.get("max_drawdown"),
            "trade_count": trade_metrics.get("trade_count"),
            "blocked_count": deployment.get("blocked_count"),
            "top_gain_contributors": contribution.get("top_gain_contributors") or [],
            "top_loss_contributors": contribution.get("top_loss_contributors") or [],
        },
        "benchmark_comparison": benchmark_comparison or {},
    }


def build_engine_attribution_summary(
    windows: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    layers = ("world_model", "regime", "rotation", "flow_rs", "thesis", "experience", "failure_memory", "sizing", "portfolio")
    aggregates: dict[str, dict[str, Any]] = {layer: _empty_aggregate() for layer in layers}
    for report in windows.values():
        for layer in layers:
            aggregates[layer] = _merge_layer_aggregate(aggregates[layer], report.get(layer) or {})
    return {
        "generated_at": datetime.now().astimezone().isoformat(),
        "window_count": len(windows),
        "windows": windows,
        "aggregate": aggregates,
    }


def build_engine_contribution_report(
    windows: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    aggregate = build_engine_attribution_summary(windows)["aggregate"]
    engines = {
        name: {
            **stats,
            "contribution_delta": _contribution_delta(name, stats),
        }
        for name, stats in aggregate.items()
    }
    ranking = sorted(
        (
            {"engine": name, **payload}
            for name, payload in engines.items()
        ),
        key=lambda row: (float(row.get("contribution_delta") or -math.inf), row["engine"]),
        reverse=True,
    )
    return {
        "generated_at": datetime.now().astimezone().isoformat(),
        "engine_contribution": {name: payload["contribution_delta"] for name, payload in engines.items()},
        "engines": engines,
        "ranking": ranking,
    }


def _world_model_summary(lm: dict[str, Any]) -> dict[str, Any]:
    regime = lm.get("regime") or {}
    return {
        "layer": "world_model",
        "top1_alpha": _weighted_regime_outcome(regime),
        "top3_alpha": _weighted_regime_outcome(regime),
        "top5_alpha": _weighted_regime_outcome(regime),
        "top10_alpha": _weighted_regime_outcome(regime),
        "portfolio_alpha": _weighted_regime_outcome(regime),
        "contribution_delta": _weighted_regime_outcome(regime),
        "sample_size": _regime_sample_size(regime),
    }


def _regime_summary(lm: dict[str, Any]) -> dict[str, Any]:
    regime = lm.get("regime") or {}
    risk_on = regime.get("Risk On") or {}
    neutral = regime.get("Neutral") or {}
    risk_off = regime.get("Risk Off") or {}
    portfolio_alpha = _weighted_regime_outcome(regime)
    spread = _float_or_none(risk_on.get("avg_outcome"))
    if spread is not None and risk_off.get("avg_outcome") is not None:
        spread = spread - float(risk_off.get("avg_outcome") or 0.0)
    return {
        "layer": "regime",
        "top1_alpha": _float_or_none(risk_on.get("avg_outcome")),
        "top3_alpha": _float_or_none(neutral.get("avg_outcome")),
        "top5_alpha": _float_or_none(risk_off.get("avg_outcome")),
        "top10_alpha": portfolio_alpha,
        "portfolio_alpha": portfolio_alpha,
        "contribution_delta": spread,
        "risk_on_hit_rate": _float_or_none(risk_on.get("hit_rate")),
        "neutral_hit_rate": _float_or_none(neutral.get("hit_rate")),
        "risk_off_hit_rate": _float_or_none(risk_off.get("hit_rate")),
        "sample_size": _regime_sample_size(regime),
    }


def _rotation_summary(lm: dict[str, Any]) -> dict[str, Any]:
    rotation = lm.get("rotation") or {}
    return {
        "layer": "rotation",
        "top1_alpha": _horizon_mean(rotation, "5d"),
        "top3_alpha": _horizon_mean(rotation, "10d"),
        "top5_alpha": _horizon_mean(rotation, "20d"),
        "top10_alpha": _horizon_overall(rotation),
        "portfolio_alpha": _horizon_mean(rotation, "20d"),
        "contribution_delta": _horizon_mean(rotation, "20d"),
        "sample_size": rotation.get("sample_size"),
    }


def _opportunity_summary(lm: dict[str, Any]) -> dict[str, Any]:
    opportunity = lm.get("opportunity") or {}
    top1 = (opportunity.get("top1") or {}).get("20d")
    top3 = (opportunity.get("top3") or {}).get("20d")
    top5 = (opportunity.get("top5") or {}).get("20d")
    top10 = (opportunity.get("top10") or {}).get("20d")
    portfolio_alpha = _bucket_mean(
        [
            _float_or_none((opportunity.get(bucket) or {}).get("20d", {}).get("mean_alpha"))
            for bucket in ("top1", "top3", "top5", "top10")
        ]
    )
    top1_alpha = _float_or_none(top1.get("mean_alpha")) if isinstance(top1, dict) else None
    top10_alpha = _float_or_none(top10.get("mean_alpha")) if isinstance(top10, dict) else None
    return {
        "layer": "flow_rs",
        "top1_alpha": top1_alpha,
        "top3_alpha": _float_or_none(top3.get("mean_alpha")) if isinstance(top3, dict) else None,
        "top5_alpha": _float_or_none(top5.get("mean_alpha")) if isinstance(top5, dict) else None,
        "top10_alpha": top10_alpha,
        "portfolio_alpha": portfolio_alpha,
        "contribution_delta": (
            top1_alpha - top10_alpha
            if top1_alpha is not None and top10_alpha is not None
            else portfolio_alpha
        ),
        "sample_size": (opportunity.get("top1") or {}).get("sample_size"),
    }


def _thesis_summary(lm: dict[str, Any]) -> dict[str, Any]:
    thesis = lm.get("thesis") or {}
    rows = [
        {
            "thesis": key,
            "sample_size": float(value.get("sample_size") or 0.0),
            "avg_outcome": _float_or_none(value.get("avg_outcome")),
        }
        for key, value in thesis.items()
        if isinstance(value, dict) and value.get("sample_size") is not None
    ]
    ranked = sorted(
        [row for row in rows if row["avg_outcome"] is not None],
        key=lambda row: (row["avg_outcome"], row["sample_size"]),
        reverse=True,
    )
    weighted = _weighted_mean([(row["avg_outcome"], row["sample_size"]) for row in rows if row["avg_outcome"] is not None])
    return {
        "layer": "thesis",
        "top1_alpha": ranked[0]["avg_outcome"] if ranked else None,
        "top3_alpha": _bucket_mean([row["avg_outcome"] for row in ranked[:3]]),
        "top5_alpha": _bucket_mean([row["avg_outcome"] for row in ranked[:5]]),
        "top10_alpha": _bucket_mean([row["avg_outcome"] for row in ranked[:10]]),
        "portfolio_alpha": weighted,
        "contribution_delta": (ranked[0]["avg_outcome"] - weighted) if ranked and weighted is not None else weighted,
        "sample_size": int(sum(row["sample_size"] for row in rows)),
    }


def _experience_summary(lm: dict[str, Any]) -> dict[str, Any]:
    deployment = lm.get("deployment") or {}
    patterns = deployment.get("experience_patterns") or {}
    best = patterns.get("best_contexts") or []
    worst = patterns.get("worst_contexts") or []
    repeated = patterns.get("most_repeated_contexts") or []
    shadow = lm.get("ranking_quality_shadow_audit") or {}
    ranked = sorted(
        [row for row in best if row.get("avg_alpha") is not None],
        key=lambda row: (float(row.get("avg_alpha") or 0.0), float(row.get("sample_count") or 0.0)),
        reverse=True,
    )
    if not ranked:
        ranked = sorted(
            [row for row in repeated if row.get("avg_alpha") is not None],
            key=lambda row: (float(row.get("avg_alpha") or 0.0), float(row.get("sample_count") or 0.0)),
            reverse=True,
        )
    top1 = _float_or_none(ranked[0].get("avg_alpha")) if ranked else None
    portfolio_alpha = _bucket_mean(
        [_float_or_none(row.get("avg_alpha")) for row in ranked if row.get("avg_alpha") is not None]
    )
    shadow_delta = _float_or_none(shadow.get("avg_shadow_delta_20d"))
    return {
        "layer": "experience",
        "top1_alpha": top1,
        "top3_alpha": _bucket_mean([_float_or_none(row.get("avg_alpha")) for row in ranked[:3]]),
        "top5_alpha": _bucket_mean([_float_or_none(row.get("avg_alpha")) for row in ranked[:5]]),
        "top10_alpha": portfolio_alpha,
        "portfolio_alpha": portfolio_alpha,
        "contribution_delta": shadow_delta if shadow_delta is not None else portfolio_alpha,
        "sample_size": int(sum(float(row.get("sample_count") or 0.0) for row in ranked)),
        "worst_context_alpha": _float_or_none(worst[0].get("avg_alpha")) if worst else None,
    }


def _constructive_shadow_probe_summary(lm: dict[str, Any]) -> dict[str, Any]:
    deployment = lm.get("deployment") or {}
    audit = deployment.get("constructive_shadow_probe_audit") or {}
    constructive = audit.get("constructive") or {}
    probe = audit.get("probe") or {}
    return {
        "layer": "constructive_shadow_probe",
        "top1_alpha": _float_or_none(audit.get("constructive_future_20d_alpha")),
        "top3_alpha": _float_or_none(audit.get("probe_future_20d_alpha")),
        "top5_alpha": _bucket_mean(
            [
                _float_or_none(audit.get("constructive_future_20d_alpha")),
                _float_or_none(audit.get("probe_future_20d_alpha")),
            ]
        ),
        "top10_alpha": _float_or_none(audit.get("overall_future_20d_alpha")),
        "portfolio_alpha": _float_or_none(audit.get("overall_future_20d_alpha")),
        "contribution_delta": _float_or_none(audit.get("overall_future_20d_alpha")),
        "sample_size": int(audit.get("sample_size") or 0),
        "constructive_sample_size": int(constructive.get("sample_size") or 0),
        "probe_sample_size": int(probe.get("sample_size") or 0),
        "overall_positive_20d_rate": _float_or_none(audit.get("overall_positive_20d_rate")),
        "recommended_policy": audit.get("recommended_policy"),
        "recommendation_reason": audit.get("recommendation_reason"),
    }


def _failure_memory_summary(lm: dict[str, Any]) -> dict[str, Any]:
    deployment = lm.get("deployment") or {}
    audit = deployment.get("failure_memory_audit") or {}
    blocked_count = int(audit.get("blocked_count") or 0)
    saved = _float_or_none(audit.get("avg_alpha_saved_20d"))
    blocked = _float_or_none(audit.get("avg_blocked_alpha_20d"))
    portfolio_alpha = (saved - blocked) if saved is not None and blocked is not None else saved
    return {
        "layer": "failure_memory",
        "top1_alpha": saved,
        "top3_alpha": saved,
        "top5_alpha": saved,
        "top10_alpha": saved,
        "portfolio_alpha": portfolio_alpha,
        "contribution_delta": portfolio_alpha,
        "blocked_count": blocked_count,
        "positive_save_rate_20d": _float_or_none(audit.get("positive_save_rate_20d")),
        "sample_size": blocked_count,
        "avg_blocked_alpha_20d": blocked,
    }


def _sizing_summary(report: dict[str, Any], lm: dict[str, Any]) -> dict[str, Any]:
    portfolio = lm.get("portfolio") or {}
    deployment = lm.get("deployment") or {}
    trade_metrics = deployment.get("trade_metrics") or {}
    return {
        "layer": "sizing",
        "top1_alpha": _float_or_none(portfolio.get("total_return")),
        "top3_alpha": _float_or_none(trade_metrics.get("mean_alpha")),
        "top5_alpha": _float_or_none(portfolio.get("sharpe_daily")),
        "top10_alpha": _float_or_none(portfolio.get("sortino_daily")),
        "portfolio_alpha": _float_or_none(portfolio.get("total_return")),
        "contribution_delta": _float_or_none(portfolio.get("total_return")),
        "sample_size": int(portfolio.get("points") or 0),
        "rank_cap": report.get("config", {}).get("policy", {}).get("deployment_rank_cap"),
        "max_position_pct": report.get("config", {}).get("max_position_pct"),
    }


def _weighted_regime_outcome(regime: dict[str, Any]) -> float | None:
    rows = []
    for key in ("Risk On", "Neutral", "Risk Off"):
        row = regime.get(key) or {}
        outcome = _float_or_none(row.get("avg_outcome"))
        sample_size = float(row.get("sample_size") or 0.0)
        if outcome is not None and sample_size > 0:
            rows.append((outcome, sample_size))
    return _weighted_mean(rows)


def _regime_sample_size(regime: dict[str, Any]) -> int:
    return int(sum(float((regime.get(key) or {}).get("sample_size") or 0.0) for key in ("Risk On", "Neutral", "Risk Off")))


def _horizon_mean(data: dict[str, Any], key: str) -> float | None:
    row = data.get(key) or {}
    return _float_or_none(row.get("mean_alpha"))


def _horizon_overall(data: dict[str, Any]) -> float | None:
    values = [_horizon_mean(data, key) for key in ("5d", "10d", "20d")]
    return _bucket_mean(values)


def _bucket_mean(values: list[float | None]) -> float | None:
    filtered = [float(value) for value in values if value is not None]
    if not filtered:
        return None
    return round(sum(filtered) / len(filtered), 6)


def _weighted_mean(pairs: list[tuple[float, float]]) -> float | None:
    if not pairs:
        return None
    total_weight = sum(weight for _, weight in pairs if weight > 0)
    if total_weight <= 0:
        return None
    return round(sum(value * weight for value, weight in pairs) / total_weight, 6)


def _float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _period_return_pct(
    price_provider: Any,
    ticker: str,
    start_date: str,
    end_date: str,
) -> float | None:
    try:
        rows = price_provider.get_price_range(ticker, start_date, end_date)
    except Exception:
        return None
    closes = [float(row.get("close") or row.get("Close")) for row in rows if row.get("close") is not None or row.get("Close") is not None]
    if len(closes) < 2 or closes[0] <= 0:
        return None
    return round(((closes[-1] - closes[0]) / closes[0]) * 100.0, 2)


def _empty_aggregate() -> dict[str, Any]:
    return {
        "layer": None,
        "top1_alpha": None,
        "top3_alpha": None,
        "top5_alpha": None,
        "top10_alpha": None,
        "portfolio_alpha": None,
        "contribution_delta": None,
        "sample_size": 0,
    }


def _merge_layer_aggregate(base: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key in ("top1_alpha", "top3_alpha", "top5_alpha", "top10_alpha", "portfolio_alpha", "contribution_delta"):
        values = [v for v in (base.get(key), row.get(key)) if v is not None]
        merged[key] = _bucket_mean(values)
    merged["sample_size"] = int(base.get("sample_size") or 0) + int(row.get("sample_size") or 0)
    merged["layer"] = row.get("layer") or base.get("layer")
    if "risk_on_hit_rate" in row:
        merged["risk_on_hit_rate"] = row.get("risk_on_hit_rate")
    return merged


def _contribution_delta(name: str, stats: dict[str, Any]) -> float | None:
    if name == "failure_memory":
        saved = stats.get("top1_alpha")
        blocked = stats.get("avg_blocked_alpha_20d")
        if saved is not None and blocked is not None:
            return round(float(saved) - float(blocked), 6)
        return _float_or_none(stats.get("contribution_delta"))
    if name == "sizing":
        return _float_or_none(stats.get("contribution_delta"))
    return _float_or_none(stats.get("contribution_delta"))
