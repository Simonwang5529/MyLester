#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from pathlib import Path
from typing import Any, Iterable

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
for path in (str(_SRC), str(_ROOT / "scripts")):
    if path not in sys.path:
        sys.path.insert(0, path)

try:
    from mypeice.agents.investment.prices import PriceService  # noqa: E402
except Exception:  # pragma: no cover - optional runtime dependency
    PriceService = None  # type: ignore[assignment]

OUT_REPORT = "alpha_stability_audit_v1_report.json"
OUT_SUMMARY = "alpha_stability_audit_v1_summary.md"

# The PIT rerun artifact produced by the opportunity-engine replay chain.
DEFAULT_PIT_DIR = _ROOT / "runtime" / "full_backtest_core48_pit_20260610"

PHASE_FILES: dict[str, tuple[str, ...]] = {
    "phase8": (
        "phase8/phase8_short_horizon_replay_report.json",
        "phase8_short_horizon_replay_report.json",
    ),
    "phase10": (
        "phase10/phase10_risk_policy_report.json",
        "phase10_risk_policy_report.json",
    ),
    "phase11": (
        "phase11/phase11_protocol_integration_report.json",
        "phase11_protocol_integration_report.json",
    ),
    "phase12c": (
        "phase12c/phase12c_assumption_audit_report.json",
        "phase12c_assumption_audit_report.json",
    ),
    "phase12e": (
        "phase12e/phase12e_percent_sizing_report.json",
        "phase12e_percent_sizing_report.json",
    ),
    "phase75": (
        "phase75/phase75_ranking_causality_audit.json",
        "phase75_ranking_causality_audit.json",
    ),
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Alpha Stability Audit v1.")
    parser.add_argument("--baseline-dir", default=str(_ROOT / "outputs" / "reports"))
    parser.add_argument("--pit-dir", default=str(DEFAULT_PIT_DIR))
    parser.add_argument("--out-dir", default=str(_ROOT))
    parser.add_argument("--canonical-model", default="top3_2pct")
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--secondary-benchmark", default="SPY")
    parser.add_argument("--no-price-fetch", action="store_true")
    args = parser.parse_args()

    price_provider = None
    if not args.no_price_fetch and PriceService is not None:
        price_provider = PriceService(history_timeout_seconds=12.0)

    report = build_alpha_stability_audit_v1(
        baseline_dir=Path(args.baseline_dir).expanduser().resolve(),
        pit_dir=Path(args.pit_dir).expanduser().resolve(),
        canonical_model=args.canonical_model,
        benchmark=args.benchmark,
        secondary_benchmark=args.secondary_benchmark,
        price_provider=price_provider,
    )
    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / OUT_REPORT).write_text(json.dumps(report, indent=2, sort_keys=True))
    (out_dir / OUT_SUMMARY).write_text(_summary_markdown(report))
    print(f"Wrote {out_dir / OUT_REPORT}")
    print(f"Wrote {out_dir / OUT_SUMMARY}")


def build_alpha_stability_audit_v1(
    *,
    baseline_dir: str | Path,
    pit_dir: str | Path,
    canonical_model: str = "top3_2pct",
    benchmark: str = "QQQ",
    secondary_benchmark: str = "SPY",
    price_provider: Any | None = None,
) -> dict[str, Any]:
    baseline_dir = Path(baseline_dir)
    pit_dir = Path(pit_dir)

    baseline = {
        phase: _load_report(baseline_dir, phase)
        for phase in PHASE_FILES
    }
    pit = {
        phase: _load_report(pit_dir, phase)
        for phase in ("phase8", "phase10", "phase11", "phase12c", "phase12e")
    }
    phase75 = baseline.get("phase75")

    sample_integrity = _sample_integrity_audit(baseline, pit, canonical_model=canonical_model)
    distribution = _distribution_audit(baseline, pit, canonical_model=canonical_model)
    contribution = _contribution_audit(baseline, pit, canonical_model=canonical_model)
    market_regime = _market_regime_audit(baseline, pit)
    selection_vs_market = _selection_vs_market_audit(
        baseline,
        pit,
        phase75_reference=phase75,
        canonical_model=canonical_model,
        benchmark=benchmark,
        secondary_benchmark=secondary_benchmark,
        price_provider=price_provider,
    )
    rank_attribution = _rank_attribution_audit(phase75)
    engine_alignment = _engine_alignment_audit(baseline, pit, canonical_model=canonical_model)
    alpha_source = _alpha_source_decomposition_audit(
        baseline,
        pit,
        phase75,
        canonical_model=canonical_model,
    )

    return {
        "generated_from": "alpha_stability_audit_v1",
        "objective": "Prove PIT repair preserved sample integrity and released real alpha instead of sample drift.",
        "source": {
            "baseline_dir": str(baseline_dir),
            "pit_dir": str(pit_dir),
            "canonical_model": canonical_model,
            "benchmark": benchmark,
            "secondary_benchmark": secondary_benchmark,
            "price_fetch": price_provider is not None,
        },
        "sample_integrity": sample_integrity,
        "distribution_audit": distribution,
        "contribution_audit": contribution,
        "market_regime_audit": market_regime,
        "selection_vs_market_audit": selection_vs_market,
        "rank_attribution_audit": rank_attribution,
        "engine_alignment_audit": engine_alignment,
        "alpha_source_decomposition": alpha_source,
        "final_verdict": _final_verdict(sample_integrity, selection_vs_market, rank_attribution, alpha_source),
    }


def write_alpha_stability_outputs(
    *,
    baseline_dir: str | Path,
    pit_dir: str | Path,
    out_dir: str | Path,
    canonical_model: str = "top3_2pct",
    benchmark: str = "QQQ",
    secondary_benchmark: str = "SPY",
    price_provider: Any | None = None,
) -> dict[str, Any]:
    report = build_alpha_stability_audit_v1(
        baseline_dir=baseline_dir,
        pit_dir=pit_dir,
        canonical_model=canonical_model,
        benchmark=benchmark,
        secondary_benchmark=secondary_benchmark,
        price_provider=price_provider,
    )
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / OUT_REPORT).write_text(json.dumps(report, indent=2, sort_keys=True))
    (out_dir / OUT_SUMMARY).write_text(_summary_markdown(report))
    return report


def _load_report(base_dir: Path, phase: str) -> dict[str, Any] | None:
    for rel_path in PHASE_FILES[phase]:
        candidate = base_dir / rel_path
        if candidate.exists():
            with candidate.open() as fh:
                return json.load(fh)
    return None


def _sample_integrity_audit(
    baseline: dict[str, Any],
    pit: dict[str, Any],
    *,
    canonical_model: str,
) -> dict[str, Any]:
    before = _sample_counts(baseline, canonical_model=canonical_model)
    after = _sample_counts(pit, canonical_model=canonical_model)
    phase_breakdown = {
        phase: {
            "before": _phase_sample_rows(baseline.get(phase), canonical_model=canonical_model),
            "after": _phase_sample_rows(pit.get(phase), canonical_model=canonical_model),
        }
        for phase in ("phase8", "phase10", "phase11", "phase12e")
    }
    return {
        "before": before,
        "after": after,
        "delta": _count_delta(before, after),
        "phase_breakdown": phase_breakdown,
        "drift_flags": _drift_flags(before, after),
        "window_matched": _window_matched_integrity(baseline, pit, canonical_model=canonical_model),
    }


def _drift_flags(before: dict[str, float], after: dict[str, float]) -> dict[str, bool]:
    return {
        key: abs(after[key] - before[key]) > max(1.0, before[key] * 0.1)
        for key in before
    }


def _window_matched_integrity(
    baseline: dict[str, Any],
    pit: dict[str, Any],
    *,
    canonical_model: str,
) -> dict[str, Any]:
    """Compare both ledgers only inside the overlapping entry-date window.

    Baseline and PIT replays cover different calendar windows (e.g. 2018-2026
    vs 2024-2026), so raw counts always drift. The engine question is whether
    the same window produces a comparable sample.
    """
    before_rows = _trade_rows(baseline.get("phase12e"), canonical_model=canonical_model)
    after_rows = _trade_rows(pit.get("phase12e"), canonical_model=canonical_model)
    window = _overlap_window(before_rows, after_rows)
    if window is None:
        return {"window": None, "before": None, "after": None, "delta": None, "drift_flags": None}
    before_clipped = _clip_rows(before_rows, window)
    after_clipped = _clip_rows(after_rows, window)
    before = _row_counts(before_clipped)
    after = _row_counts(after_clipped)
    return {
        "window": {"start_date": window[0], "end_date": window[1]},
        "before": before,
        "after": after,
        "delta": _count_delta(before, after),
        "drift_flags": _drift_flags(before, after),
    }


def _overlap_window(
    before_rows: list[dict[str, Any]],
    after_rows: list[dict[str, Any]],
) -> tuple[str, str] | None:
    before_min, before_max = _min_date(before_rows, "entry_date"), _max_date(before_rows, "entry_date", fallback_key="entry_date")
    after_min, after_max = _min_date(after_rows, "entry_date"), _max_date(after_rows, "entry_date", fallback_key="entry_date")
    if None in (before_min, before_max, after_min, after_max):
        return None
    start = max(before_min, after_min)
    end = min(before_max, after_max)
    if start > end:
        return None
    return start, end


def _clip_rows(rows: list[dict[str, Any]], window: tuple[str, str]) -> list[dict[str, Any]]:
    start, end = window
    return [row for row in rows if start <= str(row.get("entry_date") or "")[:10] <= end]


def _row_counts(rows: list[dict[str, Any]]) -> dict[str, float]:
    return {
        "trade_count": float(len(rows)),
        "signal_count": float(len(rows)),
        "unique_symbols": float(len({str(row.get("ticker") or "") for row in rows if row.get("ticker")})),
    }


def _sample_counts(bundle: dict[str, Any], *, canonical_model: str) -> dict[str, float]:
    phase12e = bundle.get("phase12e") or {}
    phase11 = bundle.get("phase11") or {}
    trade_rows = _trade_rows(phase12e, canonical_model=canonical_model)
    # The engine's ACTIONABLE count travels with the 12E replay artifact itself;
    # phase11 is only a fallback because PIT rerun dirs may not contain it.
    signal_count = phase12e.get("actionable_row_count") or phase11.get("actionable_row_count") or 0
    return {
        "trade_count": float(len(trade_rows)),
        "signal_count": float(signal_count),
        "unique_symbols": float(len({str(row.get("ticker") or "") for row in trade_rows if row.get("ticker")})),
    }


def _phase_sample_rows(report: dict[str, Any] | None, *, canonical_model: str) -> dict[str, float]:
    if not report:
        return {"trade_count": 0.0, "signal_count": 0.0, "unique_symbols": 0.0}
    if "trade_ledgers" in report:
        rows = _trade_rows(report, canonical_model=canonical_model)
        return {
            "trade_count": float(len(rows)),
            "signal_count": float(report.get("actionable_row_count") or len(rows)),
            "unique_symbols": float(len({str(row.get("ticker") or "") for row in rows if row.get("ticker")})),
        }
    if "policy_comparison" in report:
        policy = report.get("policy_comparison") or {}
        baseline = policy.get("baseline") or {}
        return {
            "trade_count": float(baseline.get("trade_count") or 0),
            "signal_count": float(report.get("actionable_row_count") or baseline.get("trade_count") or 0),
            "unique_symbols": float(len({str(row.get("ticker") or "") for row in _first_trade_rows(policy)})),
        }
    if "bucket_results" in report:
        bucket_rows = report.get("bucket_results") or []
        trade_count = sum(float(row.get("trade_count") or 0) for row in bucket_rows)
        return {
            "trade_count": trade_count,
            "signal_count": float(report.get("actionable_row_count") or 0),
            "unique_symbols": float(len({str(row.get("bucket") or "") for row in bucket_rows if row.get("bucket")})),
        }
    if "topn_results" in report:
        topn = report.get("topn_results") or {}
        top3 = topn.get("top3") or {}
        selected = set(top3.get("selected_tickers") or [])
        return {
            "trade_count": float(top3.get("count") or 0),
            "signal_count": float(report.get("input_row_count") or top3.get("count") or 0),
            "unique_symbols": float(len(selected)),
        }
    return {"trade_count": 0.0, "signal_count": 0.0, "unique_symbols": 0.0}


def _count_delta(before: dict[str, float], after: dict[str, float]) -> dict[str, float]:
    return {key: round(after[key] - before[key], 6) for key in before}


def _distribution_audit(
    baseline: dict[str, Any],
    pit: dict[str, Any],
    *,
    canonical_model: str,
) -> dict[str, Any]:
    before_rows = _trade_rows(baseline.get("phase12e"), canonical_model=canonical_model)
    after_rows = _trade_rows(pit.get("phase12e"), canonical_model=canonical_model)
    return {
        "before": _distribution_stats(before_rows),
        "after": _distribution_stats(after_rows),
        "shift": _distribution_shift(before_rows, after_rows),
        "interpretation": "Check median and upper quantiles first; a lifted mean with a collapsed p50 is not healthy alpha.",
    }


def _distribution_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    returns = [_float(row.get("net_return"), row.get("forward_3d")) for row in rows]
    returns = [value for value in returns if value is not None]
    if not returns:
        return {"count": 0, "p10": None, "p25": None, "p50": None, "p75": None, "p90": None, "mean": None}
    return {
        "count": len(returns),
        "p10": _percentile(returns, 0.10),
        "p25": _percentile(returns, 0.25),
        "p50": _percentile(returns, 0.50),
        "p75": _percentile(returns, 0.75),
        "p90": _percentile(returns, 0.90),
        "mean": round(statistics.mean(returns), 6),
    }


def _distribution_shift(before_rows: list[dict[str, Any]], after_rows: list[dict[str, Any]]) -> dict[str, Any]:
    before = _distribution_stats(before_rows)
    after = _distribution_stats(after_rows)
    out: dict[str, Any] = {}
    for key in ("p10", "p25", "p50", "p75", "p90", "mean"):
        b = before.get(key)
        a = after.get(key)
        out[key] = None if b is None or a is None else round(a - b, 6)
    return out


def _contribution_audit(
    baseline: dict[str, Any],
    pit: dict[str, Any],
    *,
    canonical_model: str,
) -> dict[str, Any]:
    before = _contribution_stats(_trade_rows(baseline.get("phase12e"), canonical_model=canonical_model))
    after = _contribution_stats(_trade_rows(pit.get("phase12e"), canonical_model=canonical_model))
    return {
        "before": before,
        "after": after,
        "interpretation": "A healthy lift should be spread across more than a handful of trades; watch the top-5 and top-20 concentration.",
    }


def _contribution_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {
            "total_pnl": 0.0,
            "top_5_positive_share": None,
            "top_20_positive_share": None,
            "top_5_negative_share": None,
            "top_20_negative_share": None,
            "largest_single_winner_share": None,
            "largest_single_winner": None,
        }
    winners = sorted([row for row in rows if _float(row.get("pnl"), row.get("net_return")) and _float(row.get("pnl"), row.get("net_return")) > 0], key=lambda row: _float(row.get("pnl"), row.get("net_return")) or 0, reverse=True)
    losers = sorted([row for row in rows if _float(row.get("pnl"), row.get("net_return")) and _float(row.get("pnl"), row.get("net_return")) < 0], key=lambda row: _float(row.get("pnl"), row.get("net_return")) or 0)
    total_positive = sum(_float(row.get("pnl"), row.get("net_return")) or 0.0 for row in rows if (_float(row.get("pnl"), row.get("net_return")) or 0.0) > 0)
    total_negative = abs(sum(_float(row.get("pnl"), row.get("net_return")) or 0.0 for row in rows if (_float(row.get("pnl"), row.get("net_return")) or 0.0) < 0))
    total_pnl = sum(_float(row.get("pnl"), row.get("net_return")) or 0.0 for row in rows)
    largest = max(rows, key=lambda row: _float(row.get("pnl"), row.get("net_return")) or -math.inf)
    largest_pnl = _float(largest.get("pnl"), largest.get("net_return")) or 0.0
    return {
        "total_pnl": round(total_pnl, 6),
        "top_5_positive_share": round(sum((_float(row.get("pnl"), row.get("net_return")) or 0.0) for row in winners[:5]) / total_positive, 6) if total_positive else None,
        "top_20_positive_share": round(sum((_float(row.get("pnl"), row.get("net_return")) or 0.0) for row in winners[:20]) / total_positive, 6) if total_positive else None,
        "top_5_negative_share": round(abs(sum((_float(row.get("pnl"), row.get("net_return")) or 0.0) for row in losers[:5])) / total_negative, 6) if total_negative else None,
        "top_20_negative_share": round(abs(sum((_float(row.get("pnl"), row.get("net_return")) or 0.0) for row in losers[:20])) / total_negative, 6) if total_negative else None,
        "largest_single_winner_share": round(largest_pnl / total_positive, 6) if total_positive else None,
        "largest_single_winner": {
            "ticker": largest.get("ticker"),
            "entry_date": largest.get("entry_date"),
            "pnl": round(largest_pnl, 6),
        },
    }


def _market_regime_audit(baseline: dict[str, Any], pit: dict[str, Any]) -> dict[str, Any]:
    return {
        "before": _regime_sections(baseline.get("phase12c")),
        "after": _regime_sections(pit.get("phase12c")),
        "mapping": {
            "bull": "qqq_200dma_regime:QQQ_above_200dma",
            "bear": "qqq_200dma_regime:QQQ_below_200dma",
            "sideways": "macro_regime:Neutral (proxy when qqq_200dma has no neutral state)",
        },
    }


def _regime_sections(report: dict[str, Any] | None) -> dict[str, Any]:
    if not report:
        return {"bull": None, "bear": None, "sideways": None}
    regime = report.get("regime_audit") or {}
    return {
        "bull": _regime_payload(regime, "qqq_200dma_regime", "QQQ_above_200dma"),
        "bear": _regime_payload(regime, "qqq_200dma_regime", "QQQ_below_200dma"),
        "sideways": _regime_payload(regime, "macro_regime", "Neutral"),
    }


def _regime_payload(regime: dict[str, Any], dimension: str, bucket: str) -> dict[str, Any] | None:
    top1 = regime.get(f"{dimension}:{bucket}:top1_only")
    top3 = regime.get(f"{dimension}:{bucket}:top3_equal_weight")
    if not top1 and not top3:
        return None
    return {
        "dimension": dimension,
        "bucket": bucket,
        "top1_only": top1,
        "top3_equal_weight": top3,
    }


def _selection_vs_market_audit(
    baseline: dict[str, Any],
    pit: dict[str, Any],
    *,
    phase75_reference: dict[str, Any] | None,
    canonical_model: str,
    benchmark: str,
    secondary_benchmark: str,
    price_provider: Any | None,
) -> dict[str, Any]:
    before = _selection_vs_market_bundle(
        baseline,
        canonical_model=canonical_model,
        benchmark=benchmark,
        secondary_benchmark=secondary_benchmark,
        price_provider=price_provider,
        phase75_reference=phase75_reference,
    )
    after = _selection_vs_market_bundle(
        pit,
        canonical_model=canonical_model,
        benchmark=benchmark,
        secondary_benchmark=secondary_benchmark,
        price_provider=price_provider,
        phase75_reference=phase75_reference,
    )
    return {
        "before": before,
        "after": after,
        "interpretation": "Compare the strategy against market beta and a random-rank baseline from the ranking causality audit. If it only matches QQQ/SPY but not the shuffle baseline, the lift is probably market-driven.",
    }


def _selection_vs_market_bundle(
    bundle: dict[str, Any],
    *,
    phase75_reference: dict[str, Any] | None,
    canonical_model: str,
    benchmark: str,
    secondary_benchmark: str,
    price_provider: Any | None,
) -> dict[str, Any]:
    phase12e = bundle.get("phase12e") or {}
    phase75 = bundle.get("phase75") or phase75_reference or {}
    metrics = ((phase12e.get("percent_model_comparison") or {}).get(canonical_model)) or {}
    rows = _trade_rows(phase12e, canonical_model=canonical_model)
    start = _min_date(rows, "entry_date")
    end = _max_date(rows, "exit_date", fallback_key="entry_date")
    benchmark_comparison = {}
    if price_provider is not None and start and end:
        for ticker in (benchmark, secondary_benchmark):
            benchmark_comparison[ticker] = _benchmark_return(price_provider, ticker, start, end)
    shuffle = (phase75.get("ranking_shuffle_benchmark") or {})
    current = shuffle.get("current_metrics") or {}
    variants = shuffle.get("shuffle_variants") or {}
    return {
        "strategy": {
            "model": canonical_model,
            "trade_count": metrics.get("trade_count"),
            "total_return": metrics.get("total_return"),
            "CAGR": metrics.get("CAGR"),
            "Sharpe": metrics.get("Sharpe"),
        },
        "benchmarks": benchmark_comparison,
        "random_rank_baselines": {
            "current_metrics": current,
            "full_daily_rank_shuffle": variants.get("full_daily_rank_shuffle"),
            "top_band_shuffle": variants.get("top_band_shuffle"),
            "topk_replacement_shuffle": variants.get("topk_replacement_shuffle"),
        },
        "alpha_vs_benchmarks": {
            ticker: (
                None
                if benchmark_comparison.get(ticker) is None or metrics.get("total_return") is None
                else round(float(metrics["total_return"]) - float(benchmark_comparison[ticker]["return"]), 6)
            )
            for ticker in benchmark_comparison
        },
        "alpha_vs_random_rank": _alpha_vs_random_rank(metrics, variants),
        "sample_window": {"start_date": start, "end_date": end},
    }


def _alpha_vs_random_rank(metrics: dict[str, Any], variants: dict[str, Any]) -> dict[str, Any]:
    strategy = _float(metrics.get("total_return"))
    if strategy is None:
        return {"full_daily_rank_shuffle": None, "top_band_shuffle": None, "topk_replacement_shuffle": None}
    out: dict[str, Any] = {}
    for name in ("full_daily_rank_shuffle", "top_band_shuffle", "topk_replacement_shuffle"):
        variant = variants.get(name) or {}
        mean_return = _float(variant.get("mean_return"))
        out[name] = None if mean_return is None else round(strategy - mean_return, 6)
    return out


def _rank_attribution_audit(phase75: dict[str, Any] | None) -> dict[str, Any]:
    if not phase75:
        return {"available": False}
    topk = phase75.get("topk_sensitivity_report") or {}
    selected = phase75.get("selected_vs_nonselected_report") or {}
    rank_ic = phase75.get("rank_ic_summary") or {}
    return {
        "available": True,
        "topk_sensitivity": topk,
        "selected_vs_nonselected": selected,
        "rank_ic_summary": rank_ic,
        "readout": {
            "top1_over_top3": _compare_topk(topk, "top_1", "top_3"),
            "top3_over_top5": _compare_topk(topk, "top_3", "top_5"),
            "top5_over_top10": _compare_topk(topk, "top_5", "top_10"),
            "top10_over_top20": _compare_topk(topk, "top_10", "top_20"),
        },
    }


def _compare_topk(topk: dict[str, Any], left: str, right: str) -> dict[str, Any] | None:
    left_row = (topk.get("topk_results") or {}).get(left) or {}
    right_row = (topk.get("topk_results") or {}).get(right) or {}
    left_return = _float(left_row.get("return"))
    right_return = _float(right_row.get("return"))
    if left_return is None or right_return is None:
        return None
    return {
        "better": left if left_return >= right_return else right,
        "left_return": round(left_return, 6),
        "right_return": round(right_return, 6),
        "delta": round(left_return - right_return, 6),
    }


def _engine_alignment_audit(
    baseline: dict[str, Any],
    pit: dict[str, Any],
    *,
    canonical_model: str,
) -> dict[str, Any]:
    """Split the ledger along the opportunity engine's own layers.

    rank 1/2/3 mirrors the Core Top3 structure, risk_bucket mirrors the risk
    protocol, and add_allowed / stopped mirror the Phase 10/11 protocol state
    that shadow-live (Phase 13D) monitors forward.
    """
    return {
        "before": _engine_alignment_stats(_trade_rows(baseline.get("phase12e"), canonical_model=canonical_model)),
        "after": _engine_alignment_stats(_trade_rows(pit.get("phase12e"), canonical_model=canonical_model)),
        "interpretation": "A healthy PIT lift should hold inside each rank and risk bucket, not come from one bucket flipping.",
    }


def _engine_alignment_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {
            "trade_count": 0,
            "rank_buckets": {},
            "risk_buckets": {},
            "add_allowed_share": None,
            "stop_rate": None,
        }
    rank_buckets: dict[str, list[dict[str, Any]]] = {}
    risk_buckets: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        rank = row.get("rank")
        if rank is not None:
            rank_buckets.setdefault(f"rank{int(rank)}", []).append(row)
        risk = row.get("risk_bucket")
        if risk:
            risk_buckets.setdefault(str(risk), []).append(row)
    return {
        "trade_count": len(rows),
        "rank_buckets": {name: _bucket_stats(bucket) for name, bucket in sorted(rank_buckets.items())},
        "risk_buckets": {name: _bucket_stats(bucket) for name, bucket in sorted(risk_buckets.items())},
        "add_allowed_share": round(sum(1 for row in rows if row.get("add_allowed")) / len(rows), 6),
        "stop_rate": round(sum(1 for row in rows if row.get("stopped")) / len(rows), 6),
    }


def _bucket_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    net_returns = [value for value in (_float(row.get("net_return")) for row in rows) if value is not None]
    forward_3d = [value for value in (_float(row.get("forward_3d")) for row in rows) if value is not None]
    return {
        "trade_count": len(rows),
        "mean_net_return": round(statistics.mean(net_returns), 6) if net_returns else None,
        "mean_forward_3d": round(statistics.mean(forward_3d), 6) if forward_3d else None,
        "win_rate": round(sum(1 for value in net_returns if value > 0) / len(net_returns), 6) if net_returns else None,
    }


def _alpha_source_decomposition_audit(
    baseline: dict[str, Any],
    pit: dict[str, Any],
    phase75: dict[str, Any] | None,
    *,
    canonical_model: str,
) -> dict[str, Any]:
    before_strategy = _strategy_return(baseline, canonical_model)
    after_strategy = _strategy_return(pit, canonical_model)
    random_rank = None
    selected_spread = None
    if phase75:
        random_rank = ((phase75.get("ranking_shuffle_benchmark") or {}).get("shuffle_variants") or {}).get("full_daily_rank_shuffle") or {}
        selected_spread = (phase75.get("selected_vs_nonselected_report") or {}).get("spread") or {}
    return {
        "method": "proxy_decomposition_from_available_audits",
        "before": {
            "strategy_return": before_strategy,
            "random_rank_reference": random_rank,
            "selected_vs_nonselected_spread": selected_spread,
        },
        "after": {
            "strategy_return": after_strategy,
            "random_rank_reference": random_rank,
            "selected_vs_nonselected_spread": selected_spread,
        },
        "readout": {
            "strategy_lift": None if before_strategy is None or after_strategy is None else round(after_strategy - before_strategy, 6),
            "rank_signal": _signal_metric(selected_spread, "future_20d_alpha"),
            "random_rank_gap": _signal_metric(random_rank, "mean_return"),
        },
    }


def _strategy_return(bundle: dict[str, Any], canonical_model: str) -> float | None:
    phase12e = bundle.get("phase12e") or {}
    metrics = (phase12e.get("percent_model_comparison") or {}).get(canonical_model) or {}
    return _float(metrics.get("total_return"))


def _signal_metric(payload: dict[str, Any] | None, key: str) -> float | None:
    if not payload:
        return None
    return _float(payload.get(key))


def _final_verdict(
    sample_integrity: dict[str, Any],
    selection_vs_market: dict[str, Any],
    rank_attribution: dict[str, Any],
    alpha_source: dict[str, Any],
) -> str:
    # Judge drift on the overlapping window when available; raw windows differ
    # by construction (baseline 2018-2026 vs PIT 2024-2026).
    window_matched = sample_integrity.get("window_matched") or {}
    drift_flags = window_matched.get("drift_flags")
    if drift_flags is None:
        drift_flags = sample_integrity.get("drift_flags") or {}
    if any(drift_flags.values()):
        return "FAIL_SAMPLE_DRIFT"
    readout = rank_attribution.get("readout") or {}
    lift = alpha_source.get("readout", {}).get("strategy_lift")
    selected_gap = alpha_source.get("readout", {}).get("rank_signal")
    if lift is None:
        return "INCONCLUSIVE_MISSING_STRATEGY_BASELINE"
    if selected_gap is not None and selected_gap <= 0:
        return "INCONCLUSIVE_RANK_SIGNAL_WEAK"
    if lift > 0:
        return "PASS_ALPHA_STABLE"
    if (selection_vs_market.get("after") or {}).get("alpha_vs_random_rank", {}).get("full_daily_rank_shuffle") is not None:
        return "INCONCLUSIVE_NEEDS_MORE_EVIDENCE"
    return "FAIL_NO_ALPHA_LIFT"


def _summary_markdown(report: dict[str, Any]) -> str:
    sample = report["sample_integrity"]
    matched = sample.get("window_matched") or {}
    selection = report["selection_vs_market_audit"]["after"]
    rank = report["rank_attribution_audit"]
    engine = report["engine_alignment_audit"]
    decomposition = report["alpha_source_decomposition"]["readout"]
    lines = [
        f"# Alpha Stability Audit v1",
        "",
        f"- Verdict: `{report['final_verdict']}`",
        f"- Sample trade count: `{sample['before']['trade_count']}` -> `{sample['after']['trade_count']}`",
        f"- Sample signal count: `{sample['before']['signal_count']}` -> `{sample['after']['signal_count']}`",
        f"- Sample unique symbols: `{sample['before']['unique_symbols']}` -> `{sample['after']['unique_symbols']}`",
    ]
    if matched.get("window"):
        lines += [
            f"- Window-matched ({matched['window']['start_date']} -> {matched['window']['end_date']}): "
            f"trades `{matched['before']['trade_count']}` -> `{matched['after']['trade_count']}`, "
            f"symbols `{matched['before']['unique_symbols']}` -> `{matched['after']['unique_symbols']}`",
        ]
    lines += [
        f"- Strategy return: `{selection['strategy']['total_return']}`",
        f"- Strategy alpha vs QQQ: `{selection['alpha_vs_benchmarks'].get('QQQ')}`",
        f"- Strategy alpha vs SPY: `{selection['alpha_vs_benchmarks'].get('SPY')}`",
        f"- Top1 vs Top3: `{(rank.get('readout') or {}).get('top1_over_top3')}`",
        f"- Top5 vs Top10: `{(rank.get('readout') or {}).get('top5_over_top10')}`",
        f"- Strategy lift vs baseline: `{decomposition.get('strategy_lift')}`",
        "",
        "## Engine alignment (PIT side)",
    ]
    after_engine = engine.get("after") or {}
    for name, stats in (after_engine.get("rank_buckets") or {}).items():
        lines.append(
            f"- {name}: n=`{stats['trade_count']}` mean_net=`{stats['mean_net_return']}` "
            f"mean_3d=`{stats['mean_forward_3d']}` win=`{stats['win_rate']}`"
        )
    for name, stats in (after_engine.get("risk_buckets") or {}).items():
        lines.append(
            f"- risk:{name}: n=`{stats['trade_count']}` mean_net=`{stats['mean_net_return']}` win=`{stats['win_rate']}`"
        )
    lines.append(f"- ADD_ALLOWED share: `{after_engine.get('add_allowed_share')}`")
    lines.append(f"- Stop rate: `{after_engine.get('stop_rate')}`")
    return "\n".join(lines)


def _trade_rows(report: dict[str, Any] | None, *, canonical_model: str) -> list[dict[str, Any]]:
    if not report:
        return []
    ledgers = report.get("trade_ledgers") or {}
    rows = ledgers.get(canonical_model)
    if rows is None:
        rows = next(iter(ledgers.values()), [])
    return [dict(row) for row in rows]


def _first_trade_rows(policy: dict[str, Any]) -> list[dict[str, Any]]:
    baseline = (policy.get("baseline") or {}).get("trades")
    if baseline:
        return [dict(row) for row in baseline]
    return []


def _benchmark_return(price_provider: Any, ticker: str, start: str, end: str) -> dict[str, Any] | None:
    try:
        rows = price_provider.get_price_range(ticker, start, end)
    except Exception:
        return None
    closes = [row for row in rows if row.get("close") is not None]
    if len(closes) < 2:
        return None
    start_close = _float(closes[0].get("close"))
    end_close = _float(closes[-1].get("close"))
    if start_close in (None, 0) or end_close is None:
        return None
    return {
        "ticker": ticker,
        "start_date": start,
        "end_date": end,
        "return": round(end_close / start_close - 1.0, 6),
        "start_close": round(start_close, 6),
        "end_close": round(end_close, 6),
    }


def _min_date(rows: list[dict[str, Any]], key: str) -> str | None:
    dates = [str(row.get(key) or "")[:10] for row in rows if row.get(key)]
    return min(dates) if dates else None


def _max_date(rows: list[dict[str, Any]], key: str, *, fallback_key: str) -> str | None:
    dates = [str(row.get(key) or row.get(fallback_key) or "")[:10] for row in rows if row.get(key) or row.get(fallback_key)]
    return max(dates) if dates else None


def _percentile(values: Iterable[float], p: float) -> float | None:
    vals = sorted(values)
    if not vals:
        return None
    if len(vals) == 1:
        return round(vals[0], 6)
    index = (len(vals) - 1) * p
    low = math.floor(index)
    high = math.ceil(index)
    if low == high:
        return round(vals[int(index)], 6)
    return round(vals[low] + (vals[high] - vals[low]) * (index - low), 6)


def _float(value: Any, fallback: Any = None) -> float | None:
    candidate = value if value is not None else fallback
    if candidate is None:
        return None
    try:
        number = float(candidate)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


if __name__ == "__main__":
    main()
