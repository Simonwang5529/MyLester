"""Recovery Attribution Audit.

Objective:
    Diagnose WHY CONFIRMED_RECOVERY precision fails by decomposing
    the state into subtypes based on recovery source.

    Do NOT tune thresholds. Do NOT change score weights.
    Do NOT modify CONFIRMED_RECOVERY gate.

Five steps:
    1. Load CONFIRMED_RECOVERY events from backtest observations CSV.
    2. Enrich with T+2 return, QQQ alpha, MFE, MAE (via PriceService).
    3. Classify each into one dominant recovery source (priority order):
           world_model_repair → macro_recovery → sector_recovery
           → earnings_recovery → panic_recovery → price_only
    4. Compute precision per source.
    5. Source dispersion + counterfactual removal.

Outputs:
    recovery_attribution_events.csv      enriched CR rows with source label
    recovery_attribution_report.json     full structured report
    recovery_attribution_audit_summary.md human-readable findings

Success criteria:
    Case A  world_model_repair or macro_recovery >60%, price_only <40%
            → CONFIRMED_RECOVERY should be split into subtypes.
    Case B  all subtypes ~40–50%
            → Score construction is weak. Threshold tuning prohibited.
    Case C  one subtype strongly positive (>60%)
            → Promote that subtype into a standalone recovery signal.
"""
from __future__ import annotations

import csv
import importlib.util
import json
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parent.parent

# ── Module loading ─────────────────────────────────────────────────────────────

def _load(name: str, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# ── Constants ──────────────────────────────────────────────────────────────────

RECOVERY_SOURCES = [
    "world_model_repair",
    "macro_recovery",
    "sector_recovery",
    "earnings_recovery",
    "panic_recovery",
    "price_only",
]

DISPERSION_THRESHOLD = 0.15      # 15pp spread = source attribution is informative
MIN_RELIABLE_N = 5               # below this, subtype stats are unreliable
PRECISION_PASS = 0.60            # Case A gate
PRECISION_WEAK_CEILING = 0.50    # Case B ceiling


# ── Step 1: Data loading ───────────────────────────────────────────────────────

def load_confirmed_recovery_rows(csv_path: str | Path) -> list[dict[str, Any]]:
    """Load CONFIRMED_RECOVERY rows from backtest observations CSV."""
    rows = []
    with open(csv_path, newline="") as f:
        for row in csv.DictReader(f):
            if row.get("wm_status") == "CONFIRMED_RECOVERY":
                rows.append({
                    "ticker": row["ticker"],
                    "date": row["date"],
                    "score": float(row.get("wm_score") or 0),
                    "decline_origin": row.get("wm_decline_origin") or row.get("ohlcv_decline_origin") or "unknown",
                    "repair_stage_confirmed": row.get("repair_stage_confirmed", "False") == "True",
                    "direction_shift_detected": row.get("direction_shift_detected", "False") == "True",
                    "future_1d_return": float(row.get("future_1d_return") or 0),
                    "future_3d_return": float(row.get("future_3d_return") or 0),
                    "future_5d_return": float(row.get("future_5d_return") or 0),
                    # enriched later
                    "future_2d_return": None,
                    "future_3d_alpha_vs_qqq": None,
                    "future_3d_mfe": None,
                    "future_3d_mae": None,
                    "recovery_source": None,
                })
    return rows


# ── Step 2: Price enrichment ───────────────────────────────────────────────────

def enrich_with_prices(rows: list[dict[str, Any]], ps: Any) -> list[dict[str, Any]]:
    """Fetch T+2 close and QQQ benchmark return for each CR row.

    Adds: future_2d_return, future_3d_alpha_vs_qqq, future_3d_mfe, future_3d_mae.
    Rows that cannot be enriched retain None values.
    """
    if not rows:
        return rows

    dates = sorted({r["date"] for r in rows})
    tickers = sorted({r["ticker"] for r in rows})
    scan_start = dates[0]
    scan_end = (date.fromisoformat(dates[-1]) + timedelta(days=10)).isoformat()

    # Fetch QQQ once
    try:
        qqq_prices = ps.get_price_range("QQQ", scan_start, scan_end)
        qqq_map = {r["date"]: r["close"] for r in qqq_prices}
    except Exception:
        qqq_map = {}

    # Fetch each ticker's price history
    price_map: dict[str, dict[str, float]] = {}
    for ticker in tickers:
        try:
            ticker_prices = ps.get_price_range(ticker, scan_start, scan_end)
            price_map[ticker] = {r["date"]: r["close"] for r in ticker_prices}
        except Exception:
            price_map[ticker] = {}

    def _fwd(close_map: dict[str, float], as_of: str, offset: int) -> float | None:
        sorted_dates = sorted(close_map.keys())
        if as_of not in sorted_dates:
            return None
        idx = sorted_dates.index(as_of)
        target = idx + offset
        if target >= len(sorted_dates):
            return None
        base = close_map[as_of]
        fwd_close = close_map[sorted_dates[target]]
        return round((fwd_close - base) / base, 6) if base else None

    for row in rows:
        ticker = row["ticker"]
        as_of = row["date"]
        closes = price_map.get(ticker, {})

        f2 = _fwd(closes, as_of, 2)
        row["future_2d_return"] = f2

        # MFE / MAE from daily close returns
        candidates = [
            v for v in [row["future_1d_return"], f2, row["future_3d_return"]]
            if v is not None
        ]
        row["future_3d_mfe"] = round(max(candidates), 6) if candidates else None
        row["future_3d_mae"] = round(min(candidates), 6) if candidates else None

        # QQQ alpha
        qqq_3d = _fwd(qqq_map, as_of, 3)
        if qqq_3d is not None:
            row["future_3d_alpha_vs_qqq"] = round(row["future_3d_return"] - qqq_3d, 6)

    return rows


# ── Step 3: Source classification ─────────────────────────────────────────────

def classify_recovery_source(row: dict[str, Any]) -> str:
    """Assign one dominant recovery source (priority order).

    Priority:
        1. world_model_repair  — repair_stage_confirmed OR direction_shift_detected
        2. macro_recovery      — decline_origin == "macro"
        3. sector_recovery     — decline_origin == "sector"
        4. earnings_recovery   — decline_origin in {"earnings", "guidance"}
        5. panic_recovery      — decline_origin == "panic"
        6. price_only          — all other origins (event_driven, gradual_idiosyncratic, unknown)
    """
    if row.get("repair_stage_confirmed") or row.get("direction_shift_detected"):
        return "world_model_repair"
    origin = str(row.get("decline_origin") or "").lower()
    if origin == "macro":
        return "macro_recovery"
    if origin == "sector":
        return "sector_recovery"
    if origin in {"earnings", "guidance"}:
        return "earnings_recovery"
    if origin == "panic":
        return "panic_recovery"
    return "price_only"


def assign_sources(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """In-place assignment of recovery_source for each row."""
    for row in rows:
        row["recovery_source"] = classify_recovery_source(row)
    return rows


# ── Helpers ────────────────────────────────────────────────────────────────────

def _mean(values: list) -> float | None:
    usable = [v for v in values if v is not None]
    return sum(usable) / len(usable) if usable else None


def _r(v: float | None, n: int = 4) -> float | None:
    return None if v is None else round(v, n)


# ── Step 4: Precision by source ────────────────────────────────────────────────

def _precision_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {"count": 0, "reliable": False}
    returns_3d = [r["future_3d_return"] for r in rows]
    alphas = [r["future_3d_alpha_vs_qqq"] for r in rows if r.get("future_3d_alpha_vs_qqq") is not None]
    mfes = [r["future_3d_mfe"] for r in rows if r.get("future_3d_mfe") is not None]
    maes = [r["future_3d_mae"] for r in rows if r.get("future_3d_mae") is not None]

    up_3d = sum(1 for x in returns_3d if x > 0)
    return {
        "count": n,
        "reliable": n >= MIN_RELIABLE_N,
        "up_rate_3d": round(up_3d / n, 4),
        "avg_3d_return": _r(_mean(returns_3d)),
        "avg_3d_alpha_vs_qqq": _r(_mean(alphas)) if alphas else None,
        "avg_3d_mfe": _r(_mean(mfes)) if mfes else None,
        "avg_3d_mae": _r(_mean(maes)) if maes else None,
    }


def compute_precision_by_source(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute precision stats for each recovery source subtype."""
    by_source: dict[str, list] = defaultdict(list)
    for row in rows:
        src = row.get("recovery_source") or classify_recovery_source(row)
        by_source[src].append(row)

    result = {}
    for source in RECOVERY_SOURCES:
        result[source] = _precision_stats(by_source.get(source, []))

    return result


# ── Step 5a: Source dispersion ─────────────────────────────────────────────────

def compute_source_dispersion(precision_by_source: dict[str, Any]) -> dict[str, Any]:
    """Compute best-minus-worst precision across reliable sources."""
    reliable = {
        src: stats for src, stats in precision_by_source.items()
        if stats.get("reliable") and stats.get("up_rate_3d") is not None
    }
    if len(reliable) < 2:
        return {
            "reliable_source_count": len(reliable),
            "dispersion": None,
            "best_source": None,
            "worst_source": None,
            "best_up_rate": None,
            "worst_up_rate": None,
            "attribution_informative": False,
            "interpretation": "insufficient_reliable_sources_for_dispersion",
        }

    best_src = max(reliable, key=lambda s: reliable[s]["up_rate_3d"])
    worst_src = min(reliable, key=lambda s: reliable[s]["up_rate_3d"])
    best_rate = reliable[best_src]["up_rate_3d"]
    worst_rate = reliable[worst_src]["up_rate_3d"]
    dispersion = round(best_rate - worst_rate, 4)

    return {
        "reliable_source_count": len(reliable),
        "dispersion": dispersion,
        "best_source": best_src,
        "worst_source": worst_src,
        "best_up_rate": best_rate,
        "worst_up_rate": worst_rate,
        "attribution_informative": dispersion >= DISPERSION_THRESHOLD,
        "interpretation": (
            f"Source attribution is informative — {dispersion:.0%} spread ({best_src} vs {worst_src})"
            if dispersion >= DISPERSION_THRESHOLD
            else f"Low dispersion ({dispersion:.0%}) — all subtypes performing similarly"
        ),
    }


# ── Step 5b: Counterfactual removal ───────────────────────────────────────────

def compute_counterfactual_removal(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Remove one source subtype at a time, recompute aggregate up_rate_3d.

    Shows which subtype is dragging down overall precision when removed.
    """
    base_stats = _precision_stats(rows)
    base_rate = base_stats["up_rate_3d"]

    removals = {}
    for source in RECOVERY_SOURCES:
        removed = [r for r in rows if (r.get("recovery_source") or classify_recovery_source(r)) == source]
        if not removed:
            continue  # source not present in this dataset
        remaining = [r for r in rows if r not in removed]
        if not remaining:
            continue
        stats = _precision_stats(remaining)
        lift = round(stats["up_rate_3d"] - base_rate, 4) if stats["count"] > 0 else None
        removals[source] = {
            "removed_count": len(rows) - len(remaining),
            "remaining_count": len(remaining),
            "up_rate_3d_without": stats["up_rate_3d"],
            "lift_vs_baseline": lift,
            "interpretation": (
                f"Removing {source} lifts precision by {lift:+.1%}"
                if lift is not None and lift > 0.01
                else (
                    f"Removing {source} has negligible effect ({lift:+.1%})"
                    if lift is not None
                    else "not_enough_data"
                )
            ),
        }

    # Find which removal gives the biggest lift
    max_lift_source = max(
        (s for s in removals if removals[s]["lift_vs_baseline"] is not None),
        key=lambda s: removals[s]["lift_vs_baseline"] or 0,
        default=None,
    )

    return {
        "baseline_up_rate_3d": base_rate,
        "baseline_count": len(rows),
        "by_removal": removals,
        "biggest_drag_source": max_lift_source,
        "biggest_drag_lift": (
            removals[max_lift_source]["lift_vs_baseline"]
            if max_lift_source else None
        ),
    }


# ── Full report + case identification ─────────────────────────────────────────

def build_attribution_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Run all steps and return full report with case verdict."""
    rows = assign_sources(rows)
    precision = compute_precision_by_source(rows)
    dispersion = compute_source_dispersion(precision)
    counterfactual = compute_counterfactual_removal(rows)
    overall = _precision_stats(rows)

    # Case identification
    reliable_sources = {
        src: precision[src]
        for src in RECOVERY_SOURCES
        if precision[src].get("reliable")
    }
    high_precision = {
        src: s for src, s in reliable_sources.items()
        if s["up_rate_3d"] >= PRECISION_PASS
    }
    low_precision = {
        src: s for src, s in reliable_sources.items()
        if s["up_rate_3d"] < 0.40
    }
    all_weak = all(
        0.40 <= s["up_rate_3d"] <= PRECISION_WEAK_CEILING
        for s in reliable_sources.values()
    ) if reliable_sources else False

    if high_precision and low_precision:
        # Case A or C depending on which source
        wm_or_macro_pass = any(
            s in high_precision for s in ["world_model_repair", "macro_recovery"]
        ) and "price_only" in low_precision
        case = "A" if wm_or_macro_pass else "C"
    elif len(high_precision) == 1:
        case = "C"  # one standout source
    elif all_weak:
        case = "B"
    else:
        case = "UNDETERMINED"

    case_descriptions = {
        "A": "world_model_repair or macro_recovery >60% while price_only <40% — split CONFIRMED_RECOVERY by source",
        "B": "all subtypes ~40–50% — score construction is weak, threshold tuning prohibited",
        "C": "one source strongly positive — promote that subtype as standalone signal",
        "UNDETERMINED": "mixed results — collect more data before concluding",
    }

    return {
        "total_confirmed_recovery_rows": len(rows),
        "overall": overall,
        "precision_by_source": precision,
        "source_dispersion": dispersion,
        "counterfactual_removal": counterfactual,
        "case": case,
        "case_description": case_descriptions[case],
        "high_precision_sources": list(high_precision.keys()),
        "low_precision_sources": list(low_precision.keys()),
        "recommendation": _recommendation(case, high_precision, low_precision, dispersion),
    }


def _recommendation(case: str, high: dict, low: dict, dispersion: dict) -> str:
    if case == "A":
        best = dispersion.get("best_source", "")
        return (
            f"Split CONFIRMED_RECOVERY into subtypes. "
            f"Retain {best} as a high-confidence state. "
            f"Demote price_only to EARLY_RECOVERY or NO_TRADE."
        )
    if case == "B":
        return (
            "Score construction does not differentiate recovery quality. "
            "Investigate which price features actually predict 3D outcomes before any other change."
        )
    if case == "C":
        best = dispersion.get("best_source", "")
        return (
            f"Promote {best} as a standalone recovery signal with its own state. "
            f"Keep remaining subtypes in EARLY_RECOVERY until further evidence."
        )
    return "Collect more observations. At least 5 per source subtype required for reliable conclusions."


# ── Output writers ─────────────────────────────────────────────────────────────

def write_events_csv(rows: list[dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "ticker", "date", "score", "decline_origin", "recovery_source",
        "repair_stage_confirmed", "direction_shift_detected",
        "future_1d_return", "future_2d_return", "future_3d_return", "future_5d_return",
        "future_3d_alpha_vs_qqq", "future_3d_mfe", "future_3d_mae",
    ]
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def write_report_json(report: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(report, f, indent=2, default=str)


def write_summary_md(report: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    overall = report["overall"]
    dispersion = report["source_dispersion"]
    cf = report["counterfactual_removal"]
    precision = report["precision_by_source"]

    lines = [
        "# Recovery Attribution Audit Summary",
        "",
        f"**Date:** 2026-06-10",
        f"**Total CONFIRMED_RECOVERY observations:** {report['total_confirmed_recovery_rows']}",
        f"**Overall 3D up_rate:** {overall.get('up_rate_3d', 0):.1%}   "
        f"avg return: {overall.get('avg_3d_return', 0):+.2%}",
        "",
        "---",
        "",
        "## Precision by Source",
        "",
        f"| Source | N | 3D Up Rate | Avg 3D Return | Avg QQQ Alpha | MFE | MAE | Reliable |",
        f"|---|---|---|---|---|---|---|---|",
    ]
    for src in RECOVERY_SOURCES:
        s = precision[src]
        n = s.get("count", 0)
        if n == 0:
            lines.append(f"| {src} | 0 | — | — | — | — | — | — |")
            continue
        up = f"{s['up_rate_3d']:.1%}"
        ret = f"{s['avg_3d_return']:+.2%}" if s.get("avg_3d_return") is not None else "—"
        alpha = f"{s['avg_3d_alpha_vs_qqq']:+.2%}" if s.get("avg_3d_alpha_vs_qqq") is not None else "—"
        mfe = f"{s['avg_3d_mfe']:+.2%}" if s.get("avg_3d_mfe") is not None else "—"
        mae = f"{s['avg_3d_mae']:+.2%}" if s.get("avg_3d_mae") is not None else "—"
        rel = "yes" if s.get("reliable") else "small-n"
        lines.append(f"| {src} | {n} | {up} | {ret} | {alpha} | {mfe} | {mae} | {rel} |")

    lines += [
        "",
        "## Source Dispersion",
        "",
        f"Best source: **{dispersion.get('best_source', '—')}** ({dispersion.get('best_up_rate', 0):.1%})",
        f"Worst source: **{dispersion.get('worst_source', '—')}** ({dispersion.get('worst_up_rate', 0):.1%})",
        f"Dispersion: **{dispersion.get('dispersion', 0):.1%}** "
        f"(threshold: 15pp — {'informative' if dispersion.get('attribution_informative') else 'not informative'})",
        "",
        "## Counterfactual Removal",
        "",
        f"Baseline 3D up_rate: **{cf['baseline_up_rate_3d']:.1%}** (n={cf['baseline_count']})",
        "",
        f"| Remove source | Remaining n | up_rate_3d without | Lift vs baseline |",
        f"|---|---|---|---|",
    ]
    for src, r in cf["by_removal"].items():
        lift = r.get("lift_vs_baseline")
        lift_str = f"{lift:+.1%}" if lift is not None else "—"
        marker = " ← biggest drag" if src == cf.get("biggest_drag_source") else ""
        lines.append(
            f"| {src} | {r['remaining_count']} | {r['up_rate_3d_without']:.1%} | {lift_str}{marker} |"
        )

    lines += [
        "",
        "## Verdict",
        "",
        f"**Case {report['case']}:** {report['case_description']}",
        "",
        f"**High-precision sources:** {report['high_precision_sources'] or 'none'}",
        f"**Low-precision sources:** {report['low_precision_sources'] or 'none'}",
        "",
        f"**Recommendation:** {report['recommendation']}",
        "",
        "---",
        "",
        "## Non-Negotiable Rule",
        "",
        "Do NOT tune CONFIRMED threshold, EARLY threshold, or score weights",
        "until this attribution audit has been reviewed and a source-split decision made.",
    ]

    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")


# ── Orchestrator ───────────────────────────────────────────────────────────────

def run_attribution_audit(
    csv_path: str | Path | None = None,
    output_dir: str | Path | None = None,
    enrich: bool = True,
) -> dict[str, Any]:
    """Full pipeline: load → enrich → classify → report → write outputs."""
    csv_path = Path(csv_path or ROOT / "data" / "recovery_backtest_observations.csv")
    output_dir = Path(output_dir or ROOT)

    print(f"Loading CONFIRMED_RECOVERY rows from {csv_path}...")
    rows = load_confirmed_recovery_rows(csv_path)
    print(f"  Found {len(rows)} CONFIRMED_RECOVERY rows.")

    if enrich and rows:
        print("Enriching with T+2 return, QQQ alpha, MFE, MAE...")
        prices_mod = _load("prices", ROOT / "src/mypeice/agents/investment/prices.py")
        ps = prices_mod.PriceService()
        rows = enrich_with_prices(rows, ps)
        enriched = sum(1 for r in rows if r["future_2d_return"] is not None)
        print(f"  Enriched {enriched}/{len(rows)} rows.")
    else:
        print("  Skipping price enrichment.")

    print("Building attribution report...")
    report = build_attribution_report(rows)

    events_path = output_dir / "recovery_attribution_events.csv"
    report_path = output_dir / "recovery_attribution_report.json"
    summary_path = output_dir / "recovery_attribution_audit_summary.md"

    write_events_csv(rows, events_path)
    write_report_json(report, report_path)
    write_summary_md(report, summary_path)

    print(f"Wrote {events_path}")
    print(f"Wrote {report_path}")
    print(f"Wrote {summary_path}")

    return report


# ── CLI ────────────────────────────────────────────────────────────────────────

def _print_report(report: dict[str, Any]) -> None:
    overall = report["overall"]
    dispersion = report["source_dispersion"]
    cf = report["counterfactual_removal"]
    precision = report["precision_by_source"]

    print("\n" + "=" * 65)
    print("RECOVERY ATTRIBUTION AUDIT")
    print("=" * 65)
    print(f"CONFIRMED_RECOVERY rows: {report['total_confirmed_recovery_rows']}")
    print(f"Overall 3D up_rate:      {overall.get('up_rate_3d', 0):.1%}  "
          f"avg={overall.get('avg_3d_return', 0):+.2%}")

    print("\n--- Precision by source ---")
    print(f"  {'Source':<22} {'N':>4}  {'up_rate_3d':>10}  {'avg_ret':>8}  {'QQQ_alpha':>10}  {'MFE':>7}  {'MAE':>7}")
    print("  " + "-" * 75)
    for src in RECOVERY_SOURCES:
        s = precision[src]
        n = s.get("count", 0)
        if n == 0:
            print(f"  {src:<22} {'—':>4}")
            continue
        up = f"{s['up_rate_3d']:.1%}"
        ret = f"{s.get('avg_3d_return', 0):+.2%}" if s.get("avg_3d_return") is not None else "—"
        alpha = f"{s.get('avg_3d_alpha_vs_qqq', 0):+.2%}" if s.get("avg_3d_alpha_vs_qqq") is not None else "—"
        mfe = f"{s.get('avg_3d_mfe', 0):+.2%}" if s.get("avg_3d_mfe") is not None else "—"
        mae = f"{s.get('avg_3d_mae', 0):+.2%}" if s.get("avg_3d_mae") is not None else "—"
        rel = "" if s.get("reliable") else " (small-n)"
        print(f"  {src:<22} {n:>4}  {up:>10}  {ret:>8}  {alpha:>10}  {mfe:>7}  {mae:>7}{rel}")

    print(f"\n--- Source dispersion ---")
    print(f"  Best:  {dispersion.get('best_source', '—')} ({dispersion.get('best_up_rate', 0):.1%})")
    print(f"  Worst: {dispersion.get('worst_source', '—')} ({dispersion.get('worst_up_rate', 0):.1%})")
    disp = dispersion.get('dispersion')
    print(f"  Spread: {f'{disp:.1%}' if disp is not None else '—'}  "
          f"({'informative' if dispersion.get('attribution_informative') else 'not informative'})")

    print(f"\n--- Counterfactual removal (baseline: {cf['baseline_up_rate_3d']:.1%}) ---")
    for src, r in cf["by_removal"].items():
        lift = r.get("lift_vs_baseline")
        lift_str = f"{lift:+.1%}" if lift is not None else "—"
        marker = "  ← biggest drag" if src == cf.get("biggest_drag_source") else ""
        print(f"  remove {src:<20} → {r['up_rate_3d_without']:.1%}  (lift {lift_str}){marker}")

    print(f"\n{'=' * 65}")
    print(f"VERDICT — Case {report['case']}: {report['case_description']}")
    print(f"Recommendation: {report['recommendation']}")
    print("=" * 65)


if __name__ == "__main__":
    report = run_attribution_audit()
    _print_report(report)
