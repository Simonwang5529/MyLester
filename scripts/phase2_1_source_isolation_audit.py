"""
Phase 2.1 - Source Isolation Audit.

Audit-only methodology:
- reuse the replay-derived candidate panel from Phase 2
- separate theme exposure alpha from true selection alpha
- isolate price-only trend continuation from event/news-driven alpha
- do not modify production logic or optimize parameters
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import phase2_alpha_source_discovery as phase2


REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_RAW_REPLAY = REPO_ROOT / "full_agent_replay_24m.json"
DEFAULT_CACHE = REPO_ROOT / "tmp" / "phase2_1_candidate_panel.json"
DEFAULT_JSON = REPO_ROOT / "phase2_1_source_isolation_report.json"
DEFAULT_MD = REPO_ROOT / "phase2_1_source_isolation_summary.md"

PROXIMITY_GROUPS = ("price_only", "news", "earnings", "mixed_other")
TREND_SIGNALS = [
    "flow_relative_strength_20d",
    "flow_theme_rotation_score",
    "signal_capital_flow_score",
    "signal_predictive_signal_score",
    "signal_momentum",
    "signal_sector_flow",
    "signal_industry_flow",
]


def _safe_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 6) if values else None


def _t_stat(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    stdev = statistics.pstdev(values)
    if not stdev:
        return None
    return round(statistics.mean(values) / (stdev / math.sqrt(len(values))), 6)


def _outlier_contribution(values: list[float]) -> float | None:
    positives = sorted((value for value in values if value > 0), reverse=True)
    total = sum(positives)
    if not positives or total <= 0:
        return None
    take = max(1, math.ceil(len(positives) * 0.1))
    return round(sum(positives[:take]) / total, 6)


def _price_group(value: str | None) -> str:
    normalized = str(value or "").lower()
    if normalized in {"price_only", "news", "earnings"}:
        return normalized
    return "mixed_other"


def derive_theme_cluster(row: dict[str, Any]) -> str:
    sector = str(row.get("sector") or "").strip()
    industry = str(row.get("industry") or "").strip().lower()
    ticker = str(row.get("ticker") or "").upper()
    if sector == "Emerging Tech":
        return "Emerging Tech"
    if sector == "Energy":
        return "Energy"
    if ticker in {"NVDA", "AMD", "AVGO", "ALAB", "CRDO", "SMCI", "VRT"}:
        return "AI Infra"
    if "satellite" in industry or ticker in {"RKLB", "ASTS"}:
        return "Space"
    if "software" in industry or sector == "Software":
        return "Software"
    if sector:
        return sector
    return "Unknown"


def derive_beta_bucket(value: float | None) -> str:
    if value is None:
        return "unknown"
    beta = float(value)
    if beta >= 1.8:
        return "very_high_beta"
    if beta >= 1.2:
        return "high_beta"
    if beta >= 0.8:
        return "normal_beta"
    return "low_beta"


def build_audit_rows(raw_replay: Path, cache_path: Path) -> list[dict[str, Any]]:
    dataset = phase2.load_candidate_panel(raw_replay, cache_path)
    dataset = phase2.enrich_panel_with_forward_returns(dataset)
    master_rows = phase2.build_master_table_rows(dataset["rows"])
    panel_lookup = {
        (str(row.get("date") or ""), str(row.get("ticker") or "").upper()): row
        for row in dataset.get("rows", [])
    }
    enriched: list[dict[str, Any]] = []
    for row in master_rows:
        panel = panel_lookup.get((str(row.get("date") or ""), str(row.get("ticker") or "").upper()), {})
        beta = _safe_float(panel.get("beta_to_qqq"))
        merged = {
            **row,
            "industry": panel.get("industry") or row.get("industry"),
            "theme_cluster": derive_theme_cluster({**row, **panel}),
            "beta_to_qqq": beta,
            "beta_bucket": derive_beta_bucket(beta),
            "news_proximity": _price_group(row.get("news_proximity")),
            "ranking_score": _safe_float(row.get("ranking_score") or row.get("final_score")),
            "pnl": _safe_float(panel.get("pnl")),
        }
        enriched.append(merged)
    return enriched


def _slice_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {"n_trades": len(rows)}
    for horizon in (1, 5, 10, 20):
        returns = [
            float(row[f"forward_return_{horizon}d"])
            for row in rows
            if row.get(f"forward_return_{horizon}d") is not None
        ]
        alphas = [
            float(row[f"forward_alpha_{horizon}d"])
            for row in rows
            if row.get(f"forward_alpha_{horizon}d") is not None
        ]
        result[f"mean_return_{horizon}d"] = _mean(returns)
        result[f"mean_alpha_{horizon}d"] = _mean(alphas)
        if horizon == 20:
            result["median_alpha"] = _median(alphas)
            result["hit_rate"] = (
                round(sum(1 for value in alphas if value > 0) / len(alphas), 6) if alphas else None
            )
            result["t_stat"] = _t_stat(alphas)
            result["outlier_contribution"] = _outlier_contribution(alphas)
            pnl_values = [float(row.get("pnl")) for row in rows if row.get("pnl") is not None]
            total_abs = sum(abs(value) for value in pnl_values)
            max_abs = max((abs(value) for value in pnl_values), default=None)
            result["max_single_trade_contribution"] = (
                round(max_abs / total_abs, 6) if max_abs is not None and total_abs > 0 else None
            )
    return result


def build_theme_exposure_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    executed = [row for row in rows if row.get("executed")]
    slices = {
        "full_original_system": executed,
        "exclude_emerging_tech": [row for row in executed if row.get("theme_cluster") != "Emerging Tech"],
        "exclude_energy": [row for row in executed if row.get("theme_cluster") != "Energy"],
        "exclude_both": [row for row in executed if row.get("theme_cluster") not in {"Emerging Tech", "Energy"}],
        "emerging_tech_only": [row for row in executed if row.get("theme_cluster") == "Emerging Tech"],
        "energy_only": [row for row in executed if row.get("theme_cluster") == "Energy"],
        "non_emerging_non_energy_only": [
            row for row in executed if row.get("theme_cluster") not in {"Emerging Tech", "Energy"}
        ],
    }
    return {name: _slice_metrics(group) for name, group in slices.items()}


def _match_distance(executed: dict[str, Any], rejected: dict[str, Any]) -> tuple[int, float]:
    mismatch_penalty = 0
    for field in ("theme_cluster", "beta_bucket", "news_proximity"):
        left = str(executed.get(field) or "")
        right = str(rejected.get(field) or "")
        if left and right and left != right:
            mismatch_penalty += 1
    score_gap = abs(float(rejected.get("ranking_score") or 0.0) - float(executed.get("ranking_score") or 0.0))
    return mismatch_penalty, score_gap


def match_rejected_neighbors(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped = defaultdict(list)
    for row in rows:
        grouped[str(row.get("date") or "")].append(row)
    pairs: list[dict[str, Any]] = []
    for day_rows in grouped.values():
        executed_rows = [row for row in day_rows if row.get("executed")]
        rejected_rows = [row for row in day_rows if not row.get("executed")]
        for executed in executed_rows:
            candidates = [
                row for row in rejected_rows
                if str(row.get("sector") or "") == str(executed.get("sector") or "")
                and str(row.get("liquidity_bucket") or "") == str(executed.get("liquidity_bucket") or "")
            ]
            if not candidates:
                continue
            best = min(candidates, key=lambda row: _match_distance(executed, row))
            pairs.append(
                {
                    "date": executed.get("date"),
                    "executed_ticker": executed.get("ticker"),
                    "matched_rejected_ticker": best.get("ticker"),
                    "sector": executed.get("sector"),
                    "theme_cluster": executed.get("theme_cluster"),
                    "executed_alpha_20d": executed.get("forward_alpha_20d"),
                    "matched_rejected_alpha_20d": best.get("forward_alpha_20d"),
                    "executed_return_20d": executed.get("forward_return_20d"),
                    "matched_rejected_return_20d": best.get("forward_return_20d"),
                    "score_gap": abs(float(best.get("ranking_score") or 0.0) - float(executed.get("ranking_score") or 0.0)),
                    "match_quality": _match_distance(executed, best)[0],
                }
            )
    return pairs


def summarize_matched_neighbors(pairs: list[dict[str, Any]]) -> dict[str, Any]:
    spreads = [
        float(pair["executed_alpha_20d"]) - float(pair["matched_rejected_alpha_20d"])
        for pair in pairs
        if pair.get("executed_alpha_20d") is not None and pair.get("matched_rejected_alpha_20d") is not None
    ]
    overall = {
        "sample_size": len(spreads),
        "mean_spread_20d": _mean(spreads),
        "median_spread_20d": _median(spreads),
        "win_rate": round(sum(1 for value in spreads if value > 0) / len(spreads), 6) if spreads else None,
        "t_stat_20d": _t_stat(spreads),
    }
    by_sector: dict[str, Any] = {}
    by_theme: dict[str, Any] = {}
    for field, target in (("sector", by_sector), ("theme_cluster", by_theme)):
        grouped: dict[str, list[float]] = defaultdict(list)
        for pair in pairs:
            if pair.get("executed_alpha_20d") is None or pair.get("matched_rejected_alpha_20d") is None:
                continue
            grouped[str(pair.get(field) or "unknown")].append(
                float(pair["executed_alpha_20d"]) - float(pair["matched_rejected_alpha_20d"])
            )
        for key, values in grouped.items():
            target[key] = {
                "sample_size": len(values),
                "mean_spread_20d": _mean(values),
                "win_rate": round(sum(1 for value in values if value > 0) / len(values), 6) if values else None,
                "t_stat_20d": _t_stat(values),
            }
    return {"overall": overall, "by_sector": by_sector, "by_theme": by_theme, "pairs": pairs}


def _signal_group_spread(rows: list[dict[str, Any]], signal: str) -> dict[str, Any]:
    values = [(_safe_float(row.get(signal)), row) for row in rows if _safe_float(row.get(signal)) is not None]
    if len(values) < 10:
        return {"sample_size": 0, "mean_spread_20d": None, "t_stat_20d": None}
    threshold = statistics.median(value for value, _ in values)
    selected = [row for value, row in values if value >= threshold]
    executed = [row for row in selected if row.get("executed") and row.get("forward_alpha_20d") is not None]
    rejected = [row for row in selected if not row.get("executed") and row.get("forward_alpha_20d") is not None]
    if not executed or not rejected:
        return {"sample_size": 0, "mean_spread_20d": None, "t_stat_20d": None}
    spread = (statistics.mean(float(row["forward_alpha_20d"]) for row in executed) -
              statistics.mean(float(row["forward_alpha_20d"]) for row in rejected))
    return {
        "sample_size": min(len(executed), len(rejected)),
        "mean_spread_20d": round(spread, 6),
        "t_stat_20d": None,
    }


def build_price_only_trend_cluster_audit(
    rows: list[dict[str, Any]],
    *,
    signal_columns: list[str] = TREND_SIGNALS,
) -> dict[str, Any]:
    report: dict[str, Any] = {}
    for proximity in PROXIMITY_GROUPS:
        subset = [row for row in rows if _price_group(row.get("news_proximity")) == proximity]
        proximity_report = {"sample_size": len(subset), "signals": []}
        scans = phase2.run_univariate_signal_scans(subset, signal_columns=[col for col in signal_columns if any(col == k for k in subset[0].keys())] if subset else [])
        for scan in scans:
            top = scan["deciles"][-1]["20d"]
            bottom = scan["deciles"][0]["20d"]
            proximity_report["signals"].append(
                {
                    "signal": scan["signal"],
                    "deciles": scan["deciles"],
                    "top_bottom_spread_20d": (
                        round((top.get("avg_alpha") or 0.0) - (bottom.get("avg_alpha") or 0.0), 6)
                        if top.get("avg_alpha") is not None and bottom.get("avg_alpha") is not None
                        else None
                    ),
                    "monotonic_20d": bool(scan["monotonic_flags"].get("20d")),
                    "executed_vs_rejected_spread": _signal_group_spread(subset, scan["signal"]),
                }
            )
        report[proximity] = proximity_report
    for proximity in report.values():
        positive = [
            item for item in proximity["signals"]
            if (item.get("top_bottom_spread_20d") or 0.0) > 0 and item["executed_vs_rejected_spread"].get("mean_spread_20d") is not None
        ]
        proximity["dominant_signal_count"] = len(positive)
        proximity["has_positive_edge"] = any(
            (item["executed_vs_rejected_spread"].get("mean_spread_20d") or 0.0) > 0 for item in positive
        )
    return report


def build_phase2_1_verdict(
    *,
    theme_report: dict[str, Any],
    matched_neighbor_report: dict[str, Any],
    trend_cluster_report: dict[str, Any],
) -> dict[str, Any]:
    full_alpha = _safe_float(theme_report.get("full_original_system", {}).get("mean_alpha_20d")) or 0.0
    exclude_both_alpha = _safe_float(theme_report.get("exclude_both", {}).get("mean_alpha_20d")) or 0.0
    matched = matched_neighbor_report.get("overall", {})
    mean_spread = _safe_float(matched.get("mean_spread_20d")) or 0.0
    t_stat = _safe_float(matched.get("t_stat_20d")) or 0.0
    price_edge = trend_cluster_report.get("price_only", {})
    news_edge = trend_cluster_report.get("news", {})
    earnings_edge = trend_cluster_report.get("earnings", {})

    theme_dependent = full_alpha > 0 and exclude_both_alpha < full_alpha * 0.35
    strong_neighbor_evidence = matched.get("sample_size", 0) >= 30 and mean_spread > 0.01 and t_stat > 1.5
    price_only_dominant = (
        (price_edge.get("dominant_signal_count", 0) > 0)
        and bool(price_edge.get("has_positive_edge"))
        and not bool(news_edge.get("has_positive_edge"))
        and not bool(earnings_edge.get("has_positive_edge"))
    )

    if full_alpha <= 0:
        final_verdict = "NO_STABLE_ALPHA_SOURCE"
    elif theme_dependent and not strong_neighbor_evidence:
        final_verdict = "THEME_EXPOSURE_ALPHA_ONLY"
    elif price_only_dominant and strong_neighbor_evidence:
        final_verdict = "PRICE_TREND_CLUSTER_ALPHA"
    elif strong_neighbor_evidence and not theme_dependent:
        final_verdict = "SELECTION_ALPHA_CONFIRMED"
    elif not strong_neighbor_evidence and not price_only_dominant and not theme_dependent:
        final_verdict = "NO_STABLE_ALPHA_SOURCE"
    else:
        final_verdict = "MIXED_SOURCE_UNRESOLVED"

    regime_audit_allowed = final_verdict in {
        "SELECTION_ALPHA_CONFIRMED",
        "PRICE_TREND_CLUSTER_ALPHA",
    }
    return {
        "final_verdict": final_verdict,
        "theme_exposure_dependent": theme_dependent,
        "matched_neighbor_selection_edge": strong_neighbor_evidence,
        "price_only_dominant": price_only_dominant,
        "regime_audit_allowed": regime_audit_allowed,
    }


def build_summary_markdown(
    *,
    verdict: dict[str, Any],
    theme_report: dict[str, Any],
    matched_neighbor_report: dict[str, Any],
    trend_cluster_report: dict[str, Any],
) -> str:
    lines = [
        "# Phase 2.1 Source Isolation Summary",
        "",
        f"- Final verdict: `{verdict['final_verdict']}`",
        f"- Regime audit allowed: `{verdict['regime_audit_allowed']}`",
        f"- Theme exposure dependent: `{verdict['theme_exposure_dependent']}`",
        f"- Matched-neighbor selection edge: `{verdict['matched_neighbor_selection_edge']}`",
        f"- Price-only dominant: `{verdict['price_only_dominant']}`",
        "",
        "## Theme Exposure Removal",
        f"- Full original mean alpha 20d: `{theme_report['full_original_system'].get('mean_alpha_20d')}`",
        f"- Exclude Emerging Tech and Energy mean alpha 20d: `{theme_report['exclude_both'].get('mean_alpha_20d')}`",
        "",
        "## Matched Rejected Neighbor",
        f"- Sample size: `{matched_neighbor_report['overall'].get('sample_size')}`",
        f"- Mean spread 20d: `{matched_neighbor_report['overall'].get('mean_spread_20d')}`",
        f"- Win rate: `{matched_neighbor_report['overall'].get('win_rate')}`",
        f"- T-stat 20d: `{matched_neighbor_report['overall'].get('t_stat_20d')}`",
        "",
        "## Price-only Trend Cluster",
        f"- price_only dominant signals: `{trend_cluster_report['price_only'].get('dominant_signal_count')}`",
        f"- news dominant signals: `{trend_cluster_report['news'].get('dominant_signal_count')}`",
        f"- earnings dominant signals: `{trend_cluster_report['earnings'].get('dominant_signal_count')}`",
    ]
    return "\n".join(lines) + "\n"


def run_phase2_1(
    *,
    raw_replay: Path,
    cache_path: Path,
    out_json: Path,
    out_md: Path,
) -> dict[str, Any]:
    rows = build_audit_rows(raw_replay, cache_path)
    theme_report = build_theme_exposure_report(rows)
    neighbor_pairs = match_rejected_neighbors(rows)
    matched_neighbor_report = summarize_matched_neighbors(neighbor_pairs)
    trend_cluster_report = build_price_only_trend_cluster_audit(rows)
    verdict = build_phase2_1_verdict(
        theme_report=theme_report,
        matched_neighbor_report=matched_neighbor_report,
        trend_cluster_report=trend_cluster_report,
    )
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "raw_replay": str(raw_replay),
        "theme_exposure_removal_test": theme_report,
        "matched_rejected_neighbor_test": matched_neighbor_report,
        "price_only_trend_cluster_audit": trend_cluster_report,
        "final_verdict": verdict["final_verdict"],
        "regime_audit_allowed": verdict["regime_audit_allowed"],
        "decision_flags": verdict,
    }
    out_json.write_text(json.dumps(payload, indent=2) + "\n")
    out_md.write_text(
        build_summary_markdown(
            verdict=verdict,
            theme_report=theme_report,
            matched_neighbor_report=matched_neighbor_report,
            trend_cluster_report=trend_cluster_report,
        )
    )
    return payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Phase 2.1 source isolation audit.")
    parser.add_argument("--raw-replay", type=Path, default=DEFAULT_RAW_REPLAY)
    parser.add_argument("--cache-path", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_MD)
    args = parser.parse_args()
    payload = run_phase2_1(
        raw_replay=args.raw_replay,
        cache_path=args.cache_path,
        out_json=args.out_json,
        out_md=args.out_md,
    )
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
