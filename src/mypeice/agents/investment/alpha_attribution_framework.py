from __future__ import annotations

import csv
import hashlib
import json
import math
import random
import statistics
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


LAYER_ABLATION_ORDER = (
    "Full system",
    "No Discovery",
    "No Context",
    "No Risk",
    "No Execution",
)


def load_json(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path: str | Path, payload: dict[str, Any]) -> Path:
    out = Path(path)
    out.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return out


def build_alpha_attribution_report(reports_by_window: dict[str, dict[str, Any]]) -> dict[str, Any]:
    buckets = {
        "ticker": defaultdict(_bucket),
        "discovery_source": defaultdict(_bucket),
        "catalyst_type": defaultdict(_bucket),
        "market_regime": defaultdict(_bucket),
    }
    total_pnl = 0.0
    total_alpha = 0.0
    trade_count = 0
    unknown_source = 0
    unknown_catalyst = 0
    unknown_regime = 0

    for window, report in reports_by_window.items():
        deployment_index = _deployment_index(
            report.get("deployments") or [],
            report.get("scorecard_rows") or [],
        )
        for trade in report.get("trades") or []:
            ticker = _ticker(trade)
            if not ticker:
                continue
            deployment = _matching_deployment(trade, deployment_index)
            row = _attribution_row(trade, deployment)
            pnl = _float(row.get("pnl")) or 0.0
            alpha = _float(row.get("alpha")) or 0.0
            trade_count += 1
            total_pnl += pnl
            total_alpha += alpha

            dimensions = {
                "ticker": ticker,
                "discovery_source": row["discovery_source"],
                "catalyst_type": row["catalyst_type"],
                "market_regime": row["market_regime"],
            }
            if dimensions["discovery_source"] == "unknown":
                unknown_source += 1
            if dimensions["catalyst_type"] == "unknown":
                unknown_catalyst += 1
            if dimensions["market_regime"] == "unknown":
                unknown_regime += 1
            for name, value in dimensions.items():
                _add_to_bucket(buckets[name][value], trade=trade, pnl=pnl, alpha=alpha, window=window)

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report_type": "alpha_attribution",
        "windows": sorted(reports_by_window),
        "summary": {
            "total_pnl": round(total_pnl, 2),
            "total_alpha": round(total_alpha, 6),
            "trade_count": trade_count,
        },
        "by_ticker": _bucket_rows(buckets["ticker"], "ticker"),
        "by_discovery_source": _bucket_rows(buckets["discovery_source"], "discovery_source"),
        "by_catalyst_type": _bucket_rows(buckets["catalyst_type"], "catalyst_type"),
        "by_market_regime": _bucket_rows(buckets["market_regime"], "market_regime"),
        "coverage": {
            "attributed_trade_count": trade_count,
            "unknown_discovery_source_count": unknown_source,
            "unknown_catalyst_type_count": unknown_catalyst,
            "unknown_market_regime_count": unknown_regime,
        },
    }


def build_layer_ablation_report(variant_reports: dict[str, dict[str, Any]]) -> dict[str, Any]:
    full = variant_reports.get("Full system") or {}
    full_metrics = _portfolio_metrics(full)
    rows = []
    for variant in LAYER_ABLATION_ORDER:
        report = variant_reports.get(variant)
        metrics = _portfolio_metrics(report or {})
        rows.append(
            {
                "variant": variant,
                "status": "measured" if report is not None else "missing",
                "method": _variant_method(report),
                "note": (report or {}).get("ablation_note"),
                **metrics,
                "return_delta_vs_full": _delta(metrics.get("return"), full_metrics.get("return")),
                "sharpe_delta_vs_full": _delta(metrics.get("sharpe"), full_metrics.get("sharpe")),
                "max_drawdown_delta_vs_full": _delta(
                    metrics.get("max_drawdown"),
                    full_metrics.get("max_drawdown"),
                ),
            }
        )
    measured = [row for row in rows if row["status"] == "measured"]
    best = max(measured, key=lambda row: _float(row.get("return")) or float("-inf")) if measured else None
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report_type": "layer_ablation",
        "variants": rows,
        "success_criteria": {
            "which_layer_generates_alpha": {
                "status": "measured" if len(measured) == len(LAYER_ABLATION_ORDER) else "partial",
                "best_return_variant": best.get("variant") if best else None,
                "interpretation": _layer_interpretation(rows),
            }
        },
    }


def build_current_vs_shadow_replay_report(
    current_report: dict[str, Any],
    shadow_report: dict[str, Any],
) -> dict[str, Any]:
    current_candidates = _candidate_keys(current_report)
    shadow_candidates = _candidate_keys(shadow_report)
    current_portfolio = _portfolio_keys(current_report)
    shadow_portfolio = _portfolio_keys(shadow_report)
    current_metrics = _portfolio_metrics(current_report)
    shadow_metrics = _portfolio_metrics(shadow_report)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report_type": "current_vs_shadow_replay",
        "date_range": {
            "current": _date_range(current_report),
            "shadow": _date_range(shadow_report),
        },
        "candidate_overlap": _overlap_summary(current_candidates, shadow_candidates),
        "portfolio_overlap": _overlap_summary(current_portfolio, shadow_portfolio),
        "performance": {
            "current": current_metrics,
            "shadow": shadow_metrics,
        },
        "performance_delta": {
            "return": _delta(shadow_metrics.get("return"), current_metrics.get("return")),
            "sharpe": _delta(shadow_metrics.get("sharpe"), current_metrics.get("sharpe")),
            "drawdown": _delta(shadow_metrics.get("max_drawdown"), current_metrics.get("max_drawdown")),
        },
        "turnover": {
            "current_trade_count": len(current_report.get("trades") or []),
            "shadow_trade_count": len(shadow_report.get("trades") or []),
            "current_deployment_count": len(current_report.get("deployments") or []),
            "shadow_deployment_count": len(shadow_report.get("deployments") or []),
            "trade_count_delta": len(shadow_report.get("trades") or []) - len(current_report.get("trades") or []),
            "deployment_count_delta": len(shadow_report.get("deployments") or []) - len(current_report.get("deployments") or []),
        },
        "success_criteria": {
            "shadow_preserves_alpha": _shadow_preserves_alpha(current_metrics, shadow_metrics),
            "architecture_changes_alter_return_profile": _return_profile_change(current_metrics, shadow_metrics),
        },
    }


def empty_no_discovery_report(full_report: dict[str, Any]) -> dict[str, Any]:
    config = dict(full_report.get("config") or {})
    initial_cash = _float(config.get("initial_cash")) or 100000.0
    return {
        "config": config,
        "scorecard_rows": [],
        "deployments": [],
        "trades": [],
        "portfolio_curve": [
            {
                "date": config.get("start_date"),
                "cash": initial_cash,
                "positions_value": 0.0,
                "net_liquidation": initial_cash,
                "position_count": 0,
            },
            {
                "date": config.get("end_date"),
                "cash": initial_cash,
                "positions_value": 0.0,
                "net_liquidation": initial_cash,
                "position_count": 0,
            },
        ],
        "layer_metrics": {
            "portfolio": {
                "start_value": initial_cash,
                "end_value": initial_cash,
                "total_return": 0.0,
                "sharpe_daily": 0.0,
                "sortino_daily": 0.0,
                "max_drawdown": 0.0,
                "points": 2,
            }
        },
        "ablation_note": "Synthetic null-discovery baseline: no candidates enter the pipeline.",
    }


def _deployment_index(
    deployments: list[dict[str, Any]],
    scorecard_rows: list[dict[str, Any]],
) -> dict[tuple[str, str], dict[str, Any]]:
    scorecard_index = {
        (_ticker(row), str(row.get("date") or "")): row
        for row in scorecard_rows
        if _ticker(row) and row.get("date")
    }
    indexed: dict[tuple[str, str], dict[str, Any]] = {}
    for row in deployments:
        ticker = _ticker(row)
        entry_date = str(row.get("entry_date") or row.get("date") or "")
        deployment_date = str(row.get("date") or "")
        if ticker and entry_date:
            enriched = dict(scorecard_index.get((ticker, deployment_date), {}))
            enriched.update(row)
            indexed[(ticker, entry_date)] = enriched
    return indexed


def _matching_deployment(
    trade: dict[str, Any],
    deployment_index: dict[tuple[str, str], dict[str, Any]],
) -> dict[str, Any]:
    return deployment_index.get((_ticker(trade), str(trade.get("entry_date") or "")), {})


def _attribution_row(trade: dict[str, Any], deployment: dict[str, Any]) -> dict[str, Any]:
    thesis = str(deployment.get("thesis") or trade.get("thesis") or "")
    return {
        "pnl": trade.get("pnl"),
        "alpha": trade.get("alpha"),
        "discovery_source": _normalize_dimension(
            deployment.get("source")
            or deployment.get("candidate_source")
        ),
        "catalyst_type": _normalize_dimension(
            deployment.get("event_type")
            or _catalyst_from_thesis(thesis)
        ),
        "market_regime": _normalize_dimension(
            deployment.get("market_regime")
            or (deployment.get("memory_context") or {}).get("regime")
            or _market_regime_from_entry_reason(trade.get("entry_reason") or [])
        ),
    }


def _source_from_thesis(thesis: str) -> str | None:
    parts = thesis.split(":")
    return parts[1] if len(parts) > 1 else None


def _catalyst_from_thesis(thesis: str) -> str | None:
    return _source_from_thesis(thesis)


def _market_regime_from_entry_reason(reasons: list[Any]) -> str | None:
    for reason in reasons:
        text = str(reason)
        if text.startswith("market_regime="):
            return text.split("=", 1)[1]
    return None


def _bucket() -> dict[str, Any]:
    return {"pnl": 0.0, "alpha": 0.0, "trade_count": 0, "windows": set(), "tickers": set()}


def _add_to_bucket(bucket: dict[str, Any], *, trade: dict[str, Any], pnl: float, alpha: float, window: str) -> None:
    bucket["pnl"] += pnl
    bucket["alpha"] += alpha
    bucket["trade_count"] += 1
    bucket["windows"].add(window)
    bucket["tickers"].add(_ticker(trade))


def _bucket_rows(buckets: dict[str, dict[str, Any]], label: str) -> list[dict[str, Any]]:
    rows = []
    for key, bucket in buckets.items():
        rows.append(
            {
                label: key,
                "pnl": round(bucket["pnl"], 2),
                "alpha": round(bucket["alpha"], 6),
                "trade_count": bucket["trade_count"],
                "ticker_count": len(bucket["tickers"]),
                "windows": sorted(bucket["windows"]),
            }
        )
    return sorted(rows, key=lambda row: (row["pnl"], row[label]), reverse=True)


def _portfolio_metrics(report: dict[str, Any]) -> dict[str, Any]:
    portfolio = (report.get("layer_metrics") or {}).get("portfolio") or {}
    return {
        "return": _float(portfolio.get("total_return")),
        "sharpe": _float(portfolio.get("sharpe_daily")),
        "max_drawdown": _float(portfolio.get("max_drawdown")),
    }


def _variant_method(report: dict[str, Any] | None) -> str | None:
    if report is None:
        return None
    if report.get("ablation_note"):
        return "synthetic_null_baseline"
    return "historical_replay"


def _candidate_keys(report: dict[str, Any]) -> set[str]:
    keys = set()
    for row in report.get("scorecard_rows") or []:
        ticker = _ticker(row)
        if ticker:
            keys.add(ticker)
    return keys


def _portfolio_keys(report: dict[str, Any]) -> set[str]:
    keys = set()
    for row in report.get("deployments") or []:
        ticker = _ticker(row)
        if ticker:
            keys.add(ticker)
    return keys


def _overlap_summary(current: set[str], shadow: set[str]) -> dict[str, Any]:
    union = current | shadow
    overlap = current & shadow
    return {
        "current_count": len(current),
        "shadow_count": len(shadow),
        "overlap_count": len(overlap),
        "overlap_rate": round(len(overlap) / len(union), 4) if union else 1.0,
    }


def _date_range(report: dict[str, Any]) -> dict[str, Any]:
    config = report.get("config") or {}
    return {"start_date": config.get("start_date"), "end_date": config.get("end_date")}


def _shadow_preserves_alpha(current: dict[str, Any], shadow: dict[str, Any]) -> dict[str, Any]:
    cur = _float(current.get("return"))
    sh = _float(shadow.get("return"))
    if cur is None or sh is None:
        return {"status": "unknown", "reason": "missing_return"}
    return {
        "status": "pass" if sh >= cur * 0.9 else "fail",
        "current_return": cur,
        "shadow_return": sh,
        "threshold": round(cur * 0.9, 6),
    }


def _return_profile_change(current: dict[str, Any], shadow: dict[str, Any]) -> dict[str, Any]:
    deltas = {
        "return": _delta(shadow.get("return"), current.get("return")),
        "sharpe": _delta(shadow.get("sharpe"), current.get("sharpe")),
        "max_drawdown": _delta(shadow.get("max_drawdown"), current.get("max_drawdown")),
    }
    changed = any(abs(value) > 0.000001 for value in deltas.values() if value is not None)
    return {"status": "changed" if changed else "unchanged", "deltas": deltas}


def _layer_interpretation(rows: list[dict[str, Any]]) -> str:
    full = next((row for row in rows if row["variant"] == "Full system"), None)
    if not full or full.get("return") is None:
        return "Full system return is missing; cannot infer alpha ownership."
    losses = [
        row
        for row in rows
        if row["variant"] != "Full system" and row.get("return_delta_vs_full") is not None
    ]
    if not losses:
        return "Ablation variants are missing; alpha ownership is not proven."
    worst = min(losses, key=lambda row: float(row.get("return_delta_vs_full") or 0.0))
    return f"Largest return degradation versus full system: {worst['variant']} ({worst['return_delta_vs_full']})."


def _normalize_dimension(value: Any) -> str:
    text = str(value or "").strip()
    return text if text else "unknown"


def _ticker(row: dict[str, Any]) -> str:
    return str(row.get("ticker") or "").upper().strip()


def _float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _delta(new: Any, old: Any) -> float | None:
    n = _float(new)
    o = _float(old)
    if n is None or o is None:
        return None
    return round(n - o, 6)


MODULE_ATTRIBUTION_VARIANTS: tuple[str, ...] = (
    "normal",
    "no_news",
    "no_flow",
    "no_technical",
    "news_only",
    "flow_only",
    "technical_only",
    "random_rank",
)


def build_module_attribution_matrix(
    candidate_rows: list[dict[str, Any]],
    *,
    top_n: int = 3,
    position_scale: float = 0.02,
    random_seed: int = 1729,
) -> dict[str, Any]:
    """Build a proxy-based module attribution matrix from frozen replay rows."""
    rows = [dict(row) for row in candidate_rows if row.get("date") and row.get("ticker")]
    if top_n < 1:
        raise ValueError("top_n must be at least 1")
    if position_scale <= 0:
        raise ValueError("position_scale must be positive")

    by_date = _group_rows_by_date(rows)
    variant_periods: dict[str, list[float]] = {variant: [] for variant in MODULE_ATTRIBUTION_VARIANTS}
    variant_benchmarks: dict[str, list[float]] = {variant: [] for variant in MODULE_ATTRIBUTION_VARIANTS}
    variant_trade_counts: dict[str, int] = {variant: 0 for variant in MODULE_ATTRIBUTION_VARIANTS}
    variant_selected_days: dict[str, int] = {variant: 0 for variant in MODULE_ATTRIBUTION_VARIANTS}

    for day, day_rows in sorted(by_date.items()):
        ranked = {
            variant: _rank_for_variant(day_rows, variant=variant, day=day, random_seed=random_seed, top_n=top_n)
            for variant in MODULE_ATTRIBUTION_VARIANTS
        }
        for variant, selected in ranked.items():
            period_return = _mean([_float(row.get("future_return")) for row in selected])
            benchmark_return = _mean([_benchmark_return_from_row(row) for row in selected])
            if period_return is None or benchmark_return is None:
                continue
            variant_periods[variant].append(period_return * position_scale)
            variant_benchmarks[variant].append(benchmark_return * position_scale)
            variant_trade_counts[variant] += len(selected)
            variant_selected_days[variant] += 1

    baseline = _portfolio_metric_payload(
        variant_periods["normal"],
        variant_benchmarks["normal"],
        trade_count=variant_trade_counts["normal"],
        selected_days=variant_selected_days["normal"],
    )
    matrix_rows: list[dict[str, Any]] = []
    for variant in MODULE_ATTRIBUTION_VARIANTS:
        payload = _portfolio_metric_payload(
            variant_periods[variant],
            variant_benchmarks[variant],
            trade_count=variant_trade_counts[variant],
            selected_days=variant_selected_days[variant],
        )
        row = {
            "variant": variant,
            "module_profile": _module_profile(variant),
            **payload,
            "cagr_loss_vs_normal": _delta(baseline["CAGR"], payload["CAGR"]),
            "sharpe_loss_vs_normal": _delta(baseline["Sharpe"], payload["Sharpe"]),
            "maxdd_worsening_vs_normal": _maxdd_worsening(baseline["MaxDD"], payload["MaxDD"]),
            "excess_return_loss_vs_normal": _delta(
                baseline["ExcessReturnVsQQQ"],
                payload["ExcessReturnVsQQQ"],
            ),
        }
        matrix_rows.append(row)

    ranking_table = [
        {**row, "rank_by_excess": idx + 1}
        for idx, row in enumerate(
            sorted(
                matrix_rows,
                key=lambda item: (
                    float(item["ExcessReturnVsQQQ"] or -math.inf),
                    float(item["CAGR"] or -math.inf),
                ),
                reverse=True,
            )
        )
    ]

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "top_n": top_n,
        "position_scale": position_scale,
        "random_seed": random_seed,
        "methodology": {
            "normal": "Frozen replay baseline using current final_ranking_score",
            "no_news": "normal minus news proxy",
            "no_flow": "normal minus flow proxy",
            "no_technical": "normal minus technical proxy",
            "news_only": "news proxy only",
            "flow_only": "flow proxy only",
            "technical_only": "technical proxy only",
            "random_rank": "deterministic shuffled rank by day",
            "position_scale": position_scale,
            "note": "Proxy-based attribution on frozen replay rows; this is a diagnostic framework, not a strategy rewrite.",
        },
        "matrix_rows": matrix_rows,
        "ranking_table": ranking_table,
        "answers": {
            "who_is_making_money": ranking_table[0]["variant"] if ranking_table else None,
            "independent_of_qqq": {
                row["variant"]: (row["ExcessReturnVsQQQ"] > 0 if row["ExcessReturnVsQQQ"] is not None else None)
                for row in matrix_rows
            },
            "removal_loss_vs_normal": {
                row["variant"]: {
                    "cagr_loss": row["cagr_loss_vs_normal"],
                    "sharpe_loss": row["sharpe_loss_vs_normal"],
                    "maxdd_worsening": row["maxdd_worsening_vs_normal"],
                    "excess_loss": row["excess_return_loss_vs_normal"],
                }
                for row in matrix_rows
                if row["variant"] != "normal"
            },
        },
    }


def write_module_attribution_outputs(
    matrix_report: dict[str, Any],
    *,
    out_dir: str | Path,
) -> dict[str, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    matrix_csv = out_dir / "attribution_matrix.csv"
    ranking_csv = out_dir / "attribution_ranking_table.csv"
    summary_md = out_dir / "attribution_matrix_summary.md"
    matrix_json = out_dir / "attribution_matrix.json"

    _write_csv(matrix_csv, matrix_report["matrix_rows"])
    _write_csv(ranking_csv, matrix_report["ranking_table"])
    matrix_json.write_text(json.dumps(matrix_report, indent=2, sort_keys=True), encoding="utf-8")
    summary_md.write_text(_module_attribution_markdown(matrix_report), encoding="utf-8")
    return {
        "matrix_csv": matrix_csv,
        "ranking_csv": ranking_csv,
        "summary_md": summary_md,
        "matrix_json": matrix_json,
    }


def _module_attribution_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Alpha Attribution Matrix",
        "",
        f"- Top N per day: `{report['top_n']}`",
        f"- Who is making money: `{report['answers']['who_is_making_money']}`",
        "",
        "## Ranking Table",
    ]
    for row in report["ranking_table"]:
        lines.append(
            f"- {row['rank_by_excess']}. {row['variant']}: CAGR={row['CAGR']}, Sharpe={row['Sharpe']}, MaxDD={row['MaxDD']}, ExcessReturnVsQQQ={row['ExcessReturnVsQQQ']}"
        )
    lines.append("")
    lines.append("## Removal Loss")
    for variant, losses in report["answers"]["removal_loss_vs_normal"].items():
        lines.append(
            f"- {variant}: cagr_loss={losses['cagr_loss']}, sharpe_loss={losses['sharpe_loss']}, maxdd_worsening={losses['maxdd_worsening']}, excess_loss={losses['excess_loss']}"
        )
    return "\n".join(lines) + "\n"


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fieldnames = list(rows[0].keys())
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_safe_value(value) for key, value in row.items()})


def _csv_safe_value(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 6)
    return value


def _group_rows_by_date(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[str(row.get("date") or "")].append(row)
    return grouped


def _rank_for_variant(
    day_rows: list[dict[str, Any]],
    *,
    variant: str,
    day: str,
    random_seed: int,
    top_n: int,
) -> list[dict[str, Any]]:
    scored = []
    for row in day_rows:
        score = _variant_score(row, variant=variant, day=day, random_seed=random_seed)
        if score is None:
            continue
        scored.append((score, row))
    scored.sort(key=lambda item: (item[0], str(item[1].get("ticker") or "")), reverse=True)
    return [dict(item[1]) for item in scored[: max(1, min(len(scored), top_n))]]


def _variant_score(
    row: dict[str, Any],
    *,
    variant: str,
    day: str,
    random_seed: int,
) -> float | None:
    normal = _float(row.get("final_ranking_score"))
    if normal is None:
        normal = _float(row.get("score"))
    if variant == "random_rank":
        digest = hashlib.sha256(f"{random_seed}:{day}:{row.get('ticker')}".encode("utf-8")).hexdigest()
        return float(int(digest[:12], 16) % 1_000_000) / 1_000_000.0
    if normal is None:
        return None
    news = _news_proxy_score(row)
    flow = _flow_proxy_score(row)
    technical = _technical_proxy_score(row)
    if variant == "normal":
        return normal
    if variant == "no_news":
        return normal - news
    if variant == "no_flow":
        return normal - flow
    if variant == "no_technical":
        return normal - technical
    if variant == "news_only":
        return news
    if variant == "flow_only":
        return flow
    if variant == "technical_only":
        return technical
    raise ValueError(f"Unknown variant: {variant}")


def _news_proxy_score(row: dict[str, Any]) -> float:
    capital_flow = row.get("capital_flow") if isinstance(row.get("capital_flow"), dict) else {}
    event_gate = row.get("event_gate") if isinstance(row.get("event_gate"), dict) else {}
    ranking_components = row.get("ranking_components") if isinstance(row.get("ranking_components"), dict) else {}
    values = [
        _clamp_0_100(_float(row.get("thesis_score"))),
        _clamp_0_100((_float(row.get("thesis_confidence")) or 0.0) * 100.0),
        _clamp_0_100((_float(row.get("news_count")) or 0.0) * 10.0),
        _clamp_0_100(_float((capital_flow or {}).get("event_reaction_score"))),
        _clamp_0_100(_float((ranking_components.get("event_layer") or {}).get("value"))),
        _event_gate_score(event_gate),
    ]
    return _mean([value for value in values if value is not None]) or 50.0


def _flow_proxy_score(row: dict[str, Any]) -> float:
    capital_flow = row.get("capital_flow") if isinstance(row.get("capital_flow"), dict) else {}
    active = row.get("active_factor_values") if isinstance(row.get("active_factor_values"), dict) else {}
    values = [
        _clamp_0_100(_float((capital_flow or {}).get("score"))),
        _clamp_0_100(_float((capital_flow or {}).get("relative_strength_score"))),
        _clamp_0_100(_float((capital_flow or {}).get("volume_score"))),
        _clamp_0_100(_float((capital_flow or {}).get("theme_rotation_score"))),
        _clamp_0_100(_float(active.get("capital_flow_score"))),
        _clamp_0_100(_float(active.get("relative_strength"))),
        _clamp_0_100(_float(active.get("sector_flow"))),
        _clamp_0_100(_float(active.get("industry_flow"))),
        _clamp_0_100(_float(active.get("momentum"))),
    ]
    return _mean([value for value in values if value is not None]) or 50.0


def _technical_proxy_score(row: dict[str, Any]) -> float:
    confidence = row.get("confidence_decomposition") if isinstance(row.get("confidence_decomposition"), dict) else {}
    entry_machine = row.get("entry_state_machine") if isinstance(row.get("entry_state_machine"), dict) else {}
    price_features = row.get("price_features") if isinstance(row.get("price_features"), dict) else {}
    ranking_components = row.get("ranking_components") if isinstance(row.get("ranking_components"), dict) else {}
    values = [
        _clamp_0_100(_float((entry_machine or {}).get("entry_score"))),
        _clamp_0_100(_float((ranking_components.get("market_structure_layer") or {}).get("value"))),
        _clamp_0_100(_float(row.get("rotation_alignment_score"))),
        _clamp_0_100((_float(row.get("quality_adjusted_score")) or 0.0) * 20.0),
        _clamp_0_100((_float(row.get("extension_score")) or 0.0) * 5.0),
        _clamp_0_100((_float((price_features or {}).get("return_21d")) or 0.0) * 250.0),
        _clamp_0_100((_float((price_features or {}).get("volume_ratio_20d")) or 0.0) * 100.0),
        _clamp_0_100((_float((confidence or {}).get("entry_quality")) or 0.0) * 20.0),
    ]
    return _mean([value for value in values if value is not None]) or 50.0


def _event_gate_score(event_gate: dict[str, Any]) -> float:
    if not event_gate:
        return 50.0
    gate = str(event_gate.get("gate") or "").lower()
    allowed = bool(event_gate.get("allowed"))
    if allowed and gate in {"probe_allowed", "allowed"}:
        return 85.0
    if allowed and gate in {"validate_first", "confirm"}:
        return 72.0
    if gate in {"validate_first", "probe_allowed"}:
        return 60.0
    if gate:
        return 35.0
    return 50.0


def _benchmark_return_from_row(row: dict[str, Any]) -> float | None:
    benchmark_return = _float(row.get("benchmark_return"))
    if benchmark_return is not None:
        return benchmark_return
    future_return = _float(row.get("future_return"))
    alpha = _float(row.get("future_20d_alpha"))
    if future_return is None or alpha is None:
        return None
    return future_return - alpha


def _portfolio_metric_payload(
    period_returns: list[float],
    benchmark_returns: list[float],
    *,
    trade_count: int,
    selected_days: int,
) -> dict[str, Any]:
    total_return = _compound_return(period_returns)
    benchmark_total_return = _compound_return(benchmark_returns)
    cagr = _cagr_from_returns(period_returns)
    benchmark_cagr = _cagr_from_returns(benchmark_returns)
    max_dd = _max_drawdown(period_returns)
    hit_rate = _hit_rate(period_returns)
    sharpe = _sharpe(period_returns)
    excess = None
    if cagr is not None and benchmark_cagr is not None:
        excess = round(cagr - benchmark_cagr, 6)
    return {
        "CAGR": cagr,
        "Sharpe": sharpe,
        "MaxDD": max_dd,
        "HitRate": hit_rate,
        "TradeCount": int(trade_count),
        "SelectedDays": int(selected_days),
        "TotalReturn": total_return,
        "BenchmarkReturn": benchmark_total_return,
        "BenchmarkCAGR": benchmark_cagr,
        "ExcessReturnVsQQQ": excess,
    }


def _compound_return(returns: list[float]) -> float | None:
    if not returns:
        return None
    equity = 1.0
    for value in returns:
        equity *= 1.0 + float(value)
    return round(equity - 1.0, 6)


def _cagr_from_returns(returns: list[float]) -> float | None:
    if not returns:
        return None
    total_return = _compound_return(returns)
    if total_return is None:
        return None
    if total_return <= -1.0:
        return -1.0
    years = max(1 / 252, len(returns) / 252.0)
    return round((1.0 + total_return) ** (1.0 / years) - 1.0, 6)


def _max_drawdown(returns: list[float]) -> float | None:
    if not returns:
        return None
    equity = 1.0
    peak = 1.0
    worst = 0.0
    for value in returns:
        equity *= 1.0 + float(value)
        peak = max(peak, equity)
        worst = min(worst, equity / peak - 1.0)
    return round(worst, 6)


def _hit_rate(returns: list[float]) -> float | None:
    if not returns:
        return None
    return round(sum(1 for value in returns if value > 0) / len(returns), 6)


def _sharpe(returns: list[float]) -> float | None:
    if len(returns) < 2:
        return None
    stdev = statistics.stdev(returns)
    if stdev == 0:
        return None
    return round(statistics.mean(returns) / stdev * math.sqrt(252), 6)


def _maxdd_worsening(baseline: float | None, variant: float | None) -> float | None:
    if baseline is None or variant is None:
        return None
    return round(abs(variant) - abs(baseline), 6)


def _module_profile(variant: str) -> str:
    if variant == "normal":
        return "baseline"
    if variant.startswith("no_"):
        return f"mask_{variant.removeprefix('no_')}"
    if variant.endswith("_only"):
        return f"only_{variant.removesuffix('_only')}"
    if variant == "random_rank":
        return "random_baseline"
    return "unknown"


def _clamp_0_100(value: float | None) -> float | None:
    if value is None:
        return None
    return max(0.0, min(100.0, float(value)))


def _mean(values: list[float | None]) -> float | None:
    numbers = [float(value) for value in values if value is not None]
    if not numbers:
        return None
    return round(sum(numbers) / len(numbers), 6)
