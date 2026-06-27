#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
for path in (str(_SRC), str(_ROOT / "scripts")):
    if path not in sys.path:
        sys.path.insert(0, path)

from mypeice.agents.investment.engine_attribution_framework import load_json  # noqa: E402
from mypeice.agents.investment.prices import PriceService  # noqa: E402
from mypeice.agents.investment.style_rotation import style_for_ticker  # noqa: E402
from phase8_short_horizon_replay import build_phase8_replay_rows  # noqa: E402

OUT_REPORT = "phase9_drawdown_attribution_report.json"
OUT_SUMMARY = "phase9_drawdown_attribution_summary.md"
OUT_WINNER_LOSER = "phase9_winner_loser_features.csv"
OUT_TAIL = "phase9_tail_loss_attribution.csv"
OUT_MAE = "phase9_mae_attribution.csv"
OUT_VOL = "phase9_volatility_bucket_analysis.csv"
OUT_LIQ = "phase9_liquidity_bucket_analysis.csv"
OUT_SECTOR = "phase9_sector_bucket_analysis.csv"
OUT_MACRO = "phase9_macro_regime_analysis.csv"
OUT_EVENT = "phase9_event_conflict_analysis.csv"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Phase 9 drawdown attribution audit.")
    parser.add_argument("--replay-report", default=str(_ROOT / "full_agent_replay_24m.json"))
    parser.add_argument("--out-dir", default=str(_ROOT))
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--no-price-fetch", action="store_true")
    parser.add_argument("--min-actionable-rows", type=int, default=30)
    args = parser.parse_args()

    replay_path = Path(args.replay_report).expanduser().resolve()
    out_dir = Path(args.out_dir).expanduser().resolve()
    replay = load_json(replay_path)
    price_provider = None if args.no_price_fetch else PriceService(history_timeout_seconds=12.0)
    rows = build_phase9_replay_rows(replay, price_provider=price_provider, benchmark=args.benchmark)
    report = write_phase9_drawdown_attribution_outputs(
        rows,
        out_dir=out_dir,
        min_actionable_rows=args.min_actionable_rows,
    )
    report["source"] = {
        "source_replay_report": str(replay_path),
        "benchmark": args.benchmark,
        "price_fetch": not args.no_price_fetch,
        "production_outputs_modified": False,
        "scoring_modified": False,
        "audit_only": True,
    }
    (out_dir / OUT_REPORT).write_text(json.dumps(report, indent=2))
    print(f"Wrote {out_dir / OUT_REPORT}")
    print(f"Wrote {out_dir / OUT_SUMMARY}")


def build_phase9_replay_rows(
    replay: dict[str, Any],
    *,
    price_provider: Any | None,
    benchmark: str = "QQQ",
) -> list[dict[str, Any]]:
    rows = build_phase8_replay_rows(replay, price_provider=price_provider, benchmark=benchmark)
    source_by_key = {
        (str(row.get("date") or ""), str(row.get("ticker") or "").upper()): row
        for row in replay.get("scorecard_rows") or []
    }
    world_by_date = {str(row.get("date") or ""): row for row in replay.get("world_snapshots") or []}
    enriched: list[dict[str, Any]] = []
    for row in rows:
        key = (str(row.get("date") or ""), str(row.get("ticker") or "").upper())
        source = source_by_key.get(key, {})
        world = world_by_date.get(key[0], {})
        enriched.append(_enrich_row(row, source=source, world=world))
    return enriched


def build_phase9_drawdown_attribution(
    rows: list[dict[str, Any]],
    *,
    min_actionable_rows: int = 30,
) -> dict[str, Any]:
    actionable = [_normalize_row(row) for row in rows if row.get("short_horizon_state") == "ACTIONABLE_SMALL_TRADE"]
    actionable = [row for row in actionable if row.get("forward_3d") is not None and row.get("mae") is not None]
    winner_loser = _winner_loser_feature_comparison(actionable)
    bucket_reports = {
        "volatility_bucket_analysis": _bucket_analysis(actionable, "volatility_bucket"),
        "liquidity_bucket_analysis": _bucket_analysis(actionable, "liquidity_bucket"),
        "sector_bucket_analysis": _bucket_analysis(actionable, "sector"),
        "macro_regime_analysis": _bucket_analysis(actionable, "macro_regime"),
        "event_conflict_analysis": _bucket_analysis(actionable, "event_conflict_bucket"),
    }
    tail = _loss_attribution(actionable, dimensions=_driver_dimensions(), target="tail")
    mae = _loss_attribution(actionable, dimensions=_driver_dimensions(), target="mae")
    factors = _candidate_drawdown_factors(actionable, bucket_reports)
    verdict = _final_verdict(actionable, factors, min_actionable_rows=min_actionable_rows)
    return {
        "generated_from": "phase9_drawdown_attribution_audit",
        "objective": "Reduce drawdown without modifying Momentum/RS/Flow scoring or optimizing alpha.",
        "input_row_count": len(rows),
        "actionable_row_count": len(actionable),
        "baseline": _metrics(actionable),
        "winner_loser_feature_comparison": winner_loser,
        "tail_loss_attribution": tail,
        "mae_attribution": mae,
        **bucket_reports,
        "candidate_drawdown_factors": factors,
        "final_verdict": verdict,
    }


def write_phase9_drawdown_attribution_outputs(
    rows: list[dict[str, Any]],
    *,
    out_dir: str | Path,
    min_actionable_rows: int = 30,
) -> dict[str, Any]:
    output_dir = Path(out_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    report = build_phase9_drawdown_attribution(rows, min_actionable_rows=min_actionable_rows)
    (output_dir / OUT_REPORT).write_text(json.dumps(report, indent=2))
    (output_dir / OUT_SUMMARY).write_text(_summary_markdown(report))
    _write_csv(output_dir / OUT_WINNER_LOSER, _winner_loser_csv_rows(report["winner_loser_feature_comparison"]))
    _write_csv(output_dir / OUT_TAIL, report["tail_loss_attribution"]["top_drivers"])
    _write_csv(output_dir / OUT_MAE, report["mae_attribution"]["top_drivers"])
    _write_csv(output_dir / OUT_VOL, report["volatility_bucket_analysis"]["bucket_results"])
    _write_csv(output_dir / OUT_LIQ, report["liquidity_bucket_analysis"]["bucket_results"])
    _write_csv(output_dir / OUT_SECTOR, report["sector_bucket_analysis"]["bucket_results"])
    _write_csv(output_dir / OUT_MACRO, report["macro_regime_analysis"]["bucket_results"])
    _write_csv(output_dir / OUT_EVENT, report["event_conflict_analysis"]["bucket_results"])
    return report


def _enrich_row(row: dict[str, Any], *, source: dict[str, Any], world: dict[str, Any]) -> dict[str, Any]:
    values = source.get("active_factor_values") or {}
    ticker = str(row.get("ticker") or "").upper()
    enriched = dict(row)
    enriched["liquidity_score"] = _first_float(
        row.get("liquidity_score"),
        values.get("liquidity"),
        50.0,
    )
    enriched["volatility_proxy"] = _volatility_proxy(row)
    enriched["sector"] = source.get("sector") or style_for_ticker(ticker) or "Unknown"
    enriched["macro_regime"] = (
        world.get("market_regime")
        or source.get("market_regime")
        or "Unknown"
    )
    enriched["rotation_regime"] = world.get("rotation_regime") or "Unknown"
    enriched["event_conflict"] = _event_conflict(source)
    return _normalize_row(enriched)


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(row)
    normalized["liquidity_score"] = _first_float(row.get("liquidity_score"), 50.0)
    normalized["volatility_proxy"] = _first_float(row.get("volatility_proxy"), _volatility_proxy(row), 0.0)
    normalized["volatility_bucket"] = _volatility_bucket(normalized["volatility_proxy"])
    normalized["liquidity_bucket"] = _liquidity_bucket(normalized["liquidity_score"])
    normalized["sector"] = str(row.get("sector") or "Unknown")
    normalized["macro_regime"] = str(row.get("macro_regime") or "Unknown")
    normalized["event_conflict_bucket"] = "event_conflict" if bool(row.get("event_conflict")) else "no_event_conflict"
    return normalized


def _winner_loser_feature_comparison(rows: list[dict[str, Any]]) -> dict[str, Any]:
    winners = [row for row in rows if (_float_or_none(row.get("forward_3d")) or 0.0) > 0.0]
    losers = [row for row in rows if (_float_or_none(row.get("forward_3d")) or 0.0) <= 0.0]
    features = {}
    for feature in ("liquidity_score", "volatility_proxy", "short_horizon_score", "mae", "mfe"):
        features[feature] = {
            "winner_mean": _mean(_values(winners, feature)),
            "loser_mean": _mean(_values(losers, feature)),
            "loser_minus_winner": _diff(
                _mean(_values(losers, feature)),
                _mean(_values(winners, feature)),
            ),
        }
    return {
        "winner_count": len(winners),
        "loser_count": len(losers),
        "features": features,
    }


def _bucket_analysis(rows: list[dict[str, Any]], dimension: str) -> dict[str, Any]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[str(row.get(dimension) or "Unknown")].append(row)
    bucket_rows = []
    baseline = _metrics(rows)
    for bucket, bucket_members in sorted(grouped.items()):
        excluded = [row for row in rows if str(row.get(dimension) or "Unknown") != bucket]
        metrics = _metrics(bucket_members)
        excluded_metrics = _metrics(excluded)
        bucket_rows.append(
            {
                "dimension": dimension,
                "bucket": bucket,
                **metrics,
                "row_share": round(len(bucket_members) / len(rows), 6) if rows else None,
                "excluded_forward_3d_alpha": excluded_metrics.get("forward_3d_alpha"),
                "excluded_tail_loss_p10": excluded_metrics.get("tail_loss_p10"),
                "excluded_mae": excluded_metrics.get("mae"),
                "excluded_stop_hit_rate": excluded_metrics.get("stop_hit_rate"),
                "alpha_retention": _alpha_retention(
                    baseline.get("forward_3d_alpha"),
                    excluded_metrics.get("forward_3d_alpha"),
                ),
            }
        )
    bucket_rows.sort(key=lambda row: _none_high(row.get("tail_loss_p10")))
    return {"dimension": dimension, "bucket_results": bucket_rows}


def _loss_attribution(
    rows: list[dict[str, Any]],
    *,
    dimensions: list[str],
    target: str,
) -> dict[str, Any]:
    baseline = _metrics(rows)
    drivers = []
    for dimension in dimensions:
        analysis = _bucket_analysis(rows, dimension)
        for bucket in analysis["bucket_results"]:
            if not bucket.get("count"):
                continue
            score_key = "tail_loss_p10" if target == "tail" else "mae"
            drivers.append(
                {
                    "dimension": dimension,
                    "bucket": bucket["bucket"],
                    "count": bucket["count"],
                    "row_share": bucket.get("row_share"),
                    "forward_3d_alpha": bucket.get("forward_3d_alpha"),
                    "mae": bucket.get("mae"),
                    "tail_loss_p10": bucket.get("tail_loss_p10"),
                    "stop_hit_rate": bucket.get("stop_hit_rate"),
                    "excluded_forward_3d_alpha": bucket.get("excluded_forward_3d_alpha"),
                    "excluded_tail_loss_p10": bucket.get("excluded_tail_loss_p10"),
                    "excluded_mae": bucket.get("excluded_mae"),
                    "excluded_stop_hit_rate": bucket.get("excluded_stop_hit_rate"),
                    "alpha_retention": bucket.get("alpha_retention"),
                    "driver_score": bucket.get(score_key),
                    "alpha_retention_ok": _alpha_retention_ok(bucket.get("alpha_retention")),
                }
            )
    drivers.sort(key=lambda row: _none_high(row.get("driver_score")))
    return {
        "target": target,
        "baseline_mae": baseline.get("mae"),
        "tail_loss_p10": baseline.get("tail_loss_p10"),
        "baseline_stop_hit_rate": baseline.get("stop_hit_rate"),
        "top_drivers": drivers[:10],
    }


def _candidate_drawdown_factors(
    rows: list[dict[str, Any]],
    bucket_reports: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    baseline = _metrics(rows)
    factors = []
    for report in bucket_reports.values():
        for bucket in report["bucket_results"]:
            if not bucket.get("count"):
                continue
            tail_improves = _gt(bucket.get("excluded_tail_loss_p10"), baseline.get("tail_loss_p10"))
            mae_improves = _gt(bucket.get("excluded_mae"), baseline.get("mae"))
            stop_improves = _lt(bucket.get("excluded_stop_hit_rate"), baseline.get("stop_hit_rate"))
            retention_ok = _alpha_retention_ok(bucket.get("alpha_retention"))
            if retention_ok and (tail_improves or mae_improves or stop_improves):
                factors.append(
                    {
                        "dimension": bucket["dimension"],
                        "bucket": bucket["bucket"],
                        "count": bucket["count"],
                        "row_share": bucket.get("row_share"),
                        "baseline_forward_3d_alpha": baseline.get("forward_3d_alpha"),
                        "excluded_forward_3d_alpha": bucket.get("excluded_forward_3d_alpha"),
                        "alpha_retention": bucket.get("alpha_retention"),
                        "alpha_retention_ok": retention_ok,
                        "tail_loss_p10_improves": tail_improves,
                        "mae_improves": mae_improves,
                        "stop_hit_rate_improves": stop_improves,
                        "excluded_tail_loss_p10": bucket.get("excluded_tail_loss_p10"),
                        "excluded_mae": bucket.get("excluded_mae"),
                        "excluded_stop_hit_rate": bucket.get("excluded_stop_hit_rate"),
                    }
                )
    factors.sort(
        key=lambda row: (
            bool(row["tail_loss_p10_improves"]),
            bool(row["mae_improves"]),
            bool(row["stop_hit_rate_improves"]),
            _none_low(row.get("alpha_retention")),
        ),
        reverse=True,
    )
    return factors[:10]


def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    f1 = _values(rows, "forward_1d")
    f3 = _values(rows, "forward_3d")
    mae = _values(rows, "mae")
    mfe = _values(rows, "mfe")
    stop_values = [1.0 if bool(row.get("stop_hit")) else 0.0 for row in rows]
    return {
        "count": len(rows),
        "forward_1d_alpha": _mean(f1),
        "forward_3d_alpha": _mean(f3),
        "hit_rate_3d": _hit_rate(f3),
        "mae": _mean(mae),
        "mfe": _mean(mfe),
        "tail_loss_p10": _percentile(mae or f3, 0.10),
        "stop_hit_rate": _hit_rate(stop_values),
    }


def _final_verdict(
    rows: list[dict[str, Any]],
    factors: list[dict[str, Any]],
    *,
    min_actionable_rows: int,
) -> str:
    if len(rows) < min_actionable_rows:
        return "PHASE9_SAMPLE_LIMITED"
    if factors:
        return "PHASE9_DRAWDOWN_FACTORS_FOUND"
    return "PHASE9_DRAWDOWN_FACTORS_NOT_FOUND"


def _driver_dimensions() -> list[str]:
    return [
        "volatility_bucket",
        "liquidity_bucket",
        "sector",
        "macro_regime",
        "event_conflict_bucket",
    ]


def _volatility_proxy(row: dict[str, Any]) -> float:
    mfe = _float_or_none(row.get("mfe"))
    mae = _float_or_none(row.get("mae"))
    if mfe is None or mae is None:
        return 0.0
    return round(max(0.0, mfe - mae), 6)


def _volatility_bucket(value: float) -> str:
    if value >= 0.16:
        return "very_high"
    if value >= 0.10:
        return "high"
    if value >= 0.06:
        return "medium"
    return "low"


def _liquidity_bucket(value: float) -> str:
    if value < 45.0:
        return "low"
    if value < 65.0:
        return "normal"
    return "high"


def _event_conflict(source: dict[str, Any]) -> bool:
    gate = str(source.get("event_gate") or "").lower()
    if gate in {"validate_first", "blocked", "rejected", "event_rejected_by_price"}:
        return True
    context = source.get("world_model_context") or {}
    for event in (context.get("recent_events") or [])[:5]:
        if str(event.get("direction") or "").lower() in {"bearish", "negative", "adverse"}:
            return True
    return False


def _summary_markdown(report: dict[str, Any]) -> str:
    baseline = report["baseline"]
    factors = report["candidate_drawdown_factors"]
    return "\n".join(
        [
            "# Phase 9 Drawdown Attribution Audit",
            "",
            f"Final verdict: `{report['final_verdict']}`",
            f"Actionable rows: {report['actionable_row_count']}",
            "",
            "## Baseline",
            f"- 3D alpha: `{baseline.get('forward_3d_alpha')}`",
            f"- MAE: `{baseline.get('mae')}`",
            f"- Tail loss p10: `{baseline.get('tail_loss_p10')}`",
            f"- Stop-hit rate: `{baseline.get('stop_hit_rate')}`",
            "",
            "## Candidate Factors",
            "| Dimension | Bucket | Count | Alpha retention | Excl tail p10 | Excl MAE | Excl stop hit |",
            "|---|---|---:|---:|---:|---:|---:|",
            *[
                (
                    f"| {row['dimension']} | {row['bucket']} | {row['count']} | "
                    f"{_fmt(row.get('alpha_retention'))} | {_fmt(row.get('excluded_tail_loss_p10'))} | "
                    f"{_fmt(row.get('excluded_mae'))} | {_fmt(row.get('excluded_stop_hit_rate'))} |"
                )
                for row in factors[:8]
            ],
            "",
            "No production filters were changed.",
        ]
    )


def _winner_loser_csv_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for feature, values in payload["features"].items():
        rows.append({"feature": feature, **values})
    return rows


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("")
        return
    fieldnames = sorted({key for row in rows for key in row})
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _values(rows: list[dict[str, Any]], key: str) -> list[float]:
    values = []
    for row in rows:
        parsed = _float_or_none(row.get(key))
        if parsed is not None:
            values.append(parsed)
    return values


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def _hit_rate(values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(1 for value in values if value > 0.0) / len(values), 6)


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = int((len(ordered) - 1) * percentile)
    return round(ordered[idx], 6)


def _alpha_retention(baseline_alpha: Any, excluded_alpha: Any) -> float | None:
    base = _float_or_none(baseline_alpha)
    excluded = _float_or_none(excluded_alpha)
    if base is None or excluded is None:
        return None
    if base <= 0:
        return None
    return round(excluded / base, 6)


def _alpha_retention_ok(value: Any) -> bool:
    parsed = _float_or_none(value)
    return parsed is not None and parsed >= 0.80


def _first_float(*values: Any) -> float:
    for value in values:
        parsed = _float_or_none(value)
        if parsed is not None:
            return parsed
    return 0.0


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None


def _diff(left: Any, right: Any) -> float | None:
    lval = _float_or_none(left)
    rval = _float_or_none(right)
    if lval is None or rval is None:
        return None
    return round(lval - rval, 6)


def _gt(left: Any, right: Any) -> bool:
    lval = _float_or_none(left)
    rval = _float_or_none(right)
    return lval is not None and rval is not None and lval > rval


def _lt(left: Any, right: Any) -> bool:
    lval = _float_or_none(left)
    rval = _float_or_none(right)
    return lval is not None and rval is not None and lval < rval


def _none_high(value: Any) -> float:
    parsed = _float_or_none(value)
    return parsed if parsed is not None else float("inf")


def _none_low(value: Any) -> float:
    parsed = _float_or_none(value)
    return parsed if parsed is not None else float("-inf")


def _fmt(value: Any) -> str:
    parsed = _float_or_none(value)
    if parsed is None:
        return ""
    return f"{parsed:.6f}"


if __name__ == "__main__":
    main()
