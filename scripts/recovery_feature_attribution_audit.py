"""Recovery Feature Attribution Audit.

Objective:
    Determine which Recovery Engine features contribute signal vs noise.
    Operate at feature level, not state level.

    Non-negotiable: Do NOT tune thresholds. Do NOT modify CONFIRMED gate.
    Identify feature quality first.

Five steps:
    1. Generate feature-level observations (re-runs backtest, saves individual
       component scores alongside forward returns).
    2. Single-feature decile analysis (0-20, 20-40, 40-60, 60-80, 80-100).
       Measure: up_rate_3d, avg_return_3d, avg_alpha_3d. Score monotonicity.
    3. Correlation audit: Pearson correlation of each feature vs forward outcomes.
    4. Counterfactual removal: recompute Recovery Score without each feature
       (algebraic redistribution — no re-fetch required). Measure CONFIRMED
       precision change.
    5. Feature importance ranking: composite of monotonicity + correlation +
       counterfactual impact.

Outputs:
    data/recovery_feature_observations.csv     feature-level observations
    recovery_feature_attribution_report.json   full structured report
    recovery_feature_attribution_summary.md    human-readable findings

CONFIRMED_RECOVERY gate (from engine source):
    score >= 72  AND  repair_ok  AND  (pace_ok OR world_model_confirms)
where:
    repair_ok  = repair_signal_score >= 60
    pace_ok    = pace_change_score   >= 58
    (world_model_confirms is False for all rows in this OHLCV-only backtest)

Default weights:
    repair_signal:     0.35
    volume_character:  0.25
    pace_change:       0.25
    news_recovery:     0.15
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

FEATURES = ["repair_signal", "volume_character", "pace_change", "news_recovery"]

DEFAULT_WEIGHTS: dict[str, float] = {
    "repair_signal":    0.35,
    "volume_character": 0.25,
    "pace_change":      0.25,
    "news_recovery":    0.15,
}

SCORE_BUCKETS = [(0, 20), (20, 40), (40, 60), (60, 80), (80, 100)]
MONOTONICITY_SIGNAL_THRESHOLD = 0.70   # ≥70% concordant pairs = positive monotonicity
CORRELATION_SIGNAL_THRESHOLD  = 0.10   # |r| ≥ 0.10 = meaningful correlation
MIN_BUCKET_N = 3


# ── Helpers ────────────────────────────────────────────────────────────────────

def _mean(xs: list) -> float | None:
    vals = [x for x in xs if x is not None]
    return sum(vals) / len(vals) if vals else None


def _r(v: float | None, n: int = 4) -> float | None:
    return None if v is None else round(v, n)


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    pairs = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    n = len(pairs)
    if n < 5:
        return None
    mx = sum(x for x, _ in pairs) / n
    my = sum(y for _, y in pairs) / n
    num = sum((x - mx) * (y - my) for x, y in pairs)
    dx = sum((x - mx) ** 2 for x, _ in pairs) ** 0.5
    dy = sum((y - my) ** 2 for _, y in pairs) ** 0.5
    if dx == 0 or dy == 0:
        return 0.0
    return round(num / (dx * dy), 4)


# ── Step 1: Generate feature-level observations ────────────────────────────────

def _load_module(name: str, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def generate_feature_dataset(output_path: Path) -> list[dict[str, Any]]:
    """Re-run historical scan, saving individual feature sub-scores.

    Skips network fetch if output_path already exists.
    """
    if output_path.exists():
        print(f"Loading cached feature observations from {output_path}...")
        rows = []
        with open(output_path, newline="") as f:
            for r in csv.DictReader(f):
                rows.append({
                    "ticker": r["ticker"],
                    "date": r["date"],
                    "status": r["status"],
                    "score": float(r["score"]),
                    "repair_signal_score":      float(r["repair_signal_score"]),
                    "volume_character_score":   float(r["volume_character_score"]),
                    "pace_change_score":        float(r["pace_change_score"]),
                    "news_recovery_score":      float(r["news_recovery_score"]),
                    "future_1d_return": float(r["future_1d_return"]),
                    "future_3d_return": float(r["future_3d_return"]),
                    "future_5d_return": float(r["future_5d_return"]),
                    "future_3d_alpha":  float(r["future_3d_alpha"]) if r["future_3d_alpha"] else None,
                })
        print(f"  Loaded {len(rows)} rows.")
        return rows

    prices_mod = _load_module("prices", ROOT / "src/mypeice/agents/investment/prices.py")
    engine_mod = _load_module("recovery_engine",
                              ROOT / "src/mypeice/agents/investment/recovery_engine.py")

    PriceService    = prices_mod.PriceService
    RecoveryEngine  = engine_mod.RecoveryEngine

    UNIVERSE = [
        "NVDA", "AMD", "SMCI", "MRVL", "AVGO",
        "META", "GOOGL", "MSFT", "AMZN",
        "TSLA", "COIN",
        "MRNA", "BNTX", "NVAX",
        "NFLX", "SHOP", "SNAP",
        "PYPL", "UBER", "ABNB", "ZM",
    ]
    BENCHMARK   = "SPY"
    SCAN_START  = "2023-01-01"
    SCAN_END    = "2025-03-01"
    LOOKBACK    = 45

    ps     = PriceService()
    engine = RecoveryEngine(ps, benchmark=BENCHMARK)

    scan_dates = _trading_mondays(SCAN_START, SCAN_END)
    print(f"Fetching prices for {len(UNIVERSE)} tickers (feature scan)...")

    fetch_end   = (date.fromisoformat(SCAN_END) + timedelta(days=15)).isoformat()
    price_map   = {}
    for t in UNIVERSE:
        try:
            rows_t = ps.get_price_range(t, SCAN_START, fetch_end)
            if len(rows_t) >= LOOKBACK + 5:
                price_map[t] = rows_t
        except Exception as e:
            print(f"  {t}: fetch failed — {e}")

    spy_prices = ps.get_price_range(BENCHMARK, SCAN_START, fetch_end)
    spy_map    = {r["date"]: r["close"] for r in spy_prices}

    print(f"Loaded {len(price_map)} tickers. Scanning {len(scan_dates)} dates...")
    rows: list[dict[str, Any]] = []

    for ticker, all_prices in price_map.items():
        price_dates = [p["date"] for p in all_prices]
        close_map   = {p["date"]: p["close"] for p in all_prices}

        for scan_date in scan_dates:
            if scan_date not in price_dates:
                continue
            idx = price_dates.index(scan_date)
            if idx < LOOKBACK:
                continue

            try:
                result = engine.analyze_many([ticker], as_of=scan_date)
            except Exception:
                continue

            candidates = result.get("candidates", [])
            if not candidates:
                continue
            c = candidates[0]
            if not c.get("eligible", False):
                continue
            status = c.get("status", "NO_TRADE")
            if status == "NO_TRADE":
                continue

            f1 = _fwd(close_map, price_dates, scan_date, 1)
            f3 = _fwd(close_map, price_dates, scan_date, 3)
            f5 = _fwd(close_map, price_dates, scan_date, 5)
            if f1 is None or f3 is None:
                continue

            b3    = _fwd(spy_map, sorted(spy_map.keys()), scan_date, 3)
            alpha = round(f3 - b3, 6) if b3 is not None else None

            rows.append({
                "ticker": ticker,
                "date":   scan_date,
                "status": status,
                "score":  c.get("score", 0.0),
                "repair_signal_score":    c.get("repair", {}).get("repair_score", 50.0),
                "volume_character_score": c.get("volume_character", {}).get("volume_character_score", 50.0),
                "pace_change_score":      c.get("pace_change", {}).get("pace_change_score", 50.0),
                "news_recovery_score":    c.get("news_recovery", {}).get("news_recovery_score", 50.0),
                "future_1d_return": f1,
                "future_3d_return": f3,
                "future_5d_return": f5 or 0.0,
                "future_3d_alpha":  alpha,
            })

    print(f"Collected {len(rows)} eligible observations.")
    _write_feature_csv(rows, output_path)
    print(f"Saved → {output_path}")
    return rows


def _trading_mondays(start: str, end: str) -> list[str]:
    s = date.fromisoformat(start)
    e = date.fromisoformat(end)
    offset = (7 - s.weekday()) % 7
    if offset:
        s += timedelta(days=offset)
    out, cur = [], s
    while cur <= e:
        out.append(cur.isoformat())
        cur += timedelta(days=7)
    return out


def _fwd(close_map, sorted_dates, as_of: str, offset: int) -> float | None:
    if as_of not in sorted_dates:
        return None
    if isinstance(sorted_dates, dict):
        sorted_dates = sorted(sorted_dates)
    idx = sorted_dates.index(as_of) if as_of in sorted_dates else -1
    if idx < 0:
        return None
    target = idx + offset
    if target >= len(sorted_dates):
        return None
    base = close_map[as_of]
    fwd  = close_map[sorted_dates[target]]
    return round((fwd - base) / base, 6) if base else None


def _write_feature_csv(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "ticker", "date", "status", "score",
        "repair_signal_score", "volume_character_score",
        "pace_change_score", "news_recovery_score",
        "future_1d_return", "future_3d_return", "future_5d_return", "future_3d_alpha",
    ]
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


# ── Step 2: Single-feature decile analysis ─────────────────────────────────────

def compute_single_feature_deciles(
    rows: list[dict[str, Any]],
    feature: str,
    buckets: list[tuple[int, int]] = SCORE_BUCKETS,
) -> dict[str, Any]:
    """Bucket rows by feature score, compute outcome stats per bucket.

    Returns monotonicity score: fraction of adjacent bucket pairs where
    up_rate_3d increases (concordant).
    """
    score_key = f"{feature}_score"
    bucket_data: dict[str, list] = {f"{lo}-{hi}": [] for lo, hi in buckets}

    for r in rows:
        v = r.get(score_key)
        if v is None:
            continue
        for lo, hi in buckets:
            if lo <= v < hi or (hi == 100 and v == 100):
                bucket_data[f"{lo}-{hi}"].append(r)
                break

    bucket_stats: dict[str, Any] = {}
    up_rates: list[float] = []

    for lo, hi in buckets:
        label  = f"{lo}-{hi}"
        subset = bucket_data[label]
        n = len(subset)
        if n == 0:
            bucket_stats[label] = {"count": 0}
            continue
        returns = [r["future_3d_return"] for r in subset]
        alphas  = [r.get("future_3d_alpha") for r in subset if r.get("future_3d_alpha") is not None]
        up_3d   = sum(1 for x in returns if x > 0)
        up_rate = round(up_3d / n, 4)
        bucket_stats[label] = {
            "count":          n,
            "up_rate_3d":     up_rate,
            "avg_3d_return":  _r(_mean(returns)),
            "avg_3d_alpha":   _r(_mean(alphas)) if alphas else None,
            "reliable":       n >= MIN_BUCKET_N,
        }
        if n >= MIN_BUCKET_N:
            up_rates.append(up_rate)

    # Monotonicity: concordant adjacent pairs among reliable buckets
    concordant = sum(
        1 for i in range(len(up_rates) - 1)
        if up_rates[i] < up_rates[i + 1]
    )
    total_pairs = max(len(up_rates) - 1, 1)
    mono_score  = round(concordant / total_pairs, 4) if total_pairs > 0 else 0.0
    is_monotonic = mono_score >= MONOTONICITY_SIGNAL_THRESHOLD

    return {
        "feature":        feature,
        "buckets":        bucket_stats,
        "up_rates":       up_rates,
        "monotonicity_score":   mono_score,
        "concordant_pairs":     concordant,
        "total_pairs":          total_pairs,
        "is_monotonic":         is_monotonic,
        "signal":               "positive" if is_monotonic else "weak_or_absent",
    }


def compute_all_feature_deciles(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {f: compute_single_feature_deciles(rows, f) for f in FEATURES}


# ── Step 3: Correlation audit ──────────────────────────────────────────────────

def compute_feature_correlations(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Pearson correlation of each feature score vs each forward outcome."""
    outcomes = {
        "future_3d_up":     [1.0 if r["future_3d_return"] > 0 else 0.0 for r in rows],
        "future_3d_return": [r["future_3d_return"] for r in rows],
        "future_3d_alpha":  [r.get("future_3d_alpha") for r in rows],
    }

    result: dict[str, Any] = {}
    for feature in FEATURES:
        score_key = f"{feature}_score"
        scores = [r.get(score_key) for r in rows]
        feature_result: dict[str, Any] = {}
        max_abs = 0.0
        for outcome_name, ys in outcomes.items():
            # filter paired non-None
            pairs = [(s, y) for s, y in zip(scores, ys) if s is not None and y is not None]
            xs_clean = [p[0] for p in pairs]
            ys_clean = [p[1] for p in pairs]
            corr = _pearson(xs_clean, ys_clean)
            feature_result[outcome_name] = corr
            if corr is not None:
                max_abs = max(max_abs, abs(corr))
        feature_result["max_abs_correlation"] = round(max_abs, 4)
        feature_result["has_signal"] = max_abs >= CORRELATION_SIGNAL_THRESHOLD
        result[feature] = feature_result

    return result


# ── Step 4: Counterfactual removal ─────────────────────────────────────────────

def _recompute_score(
    row: dict[str, Any],
    remove_feature: str,
    weights: dict[str, float] = DEFAULT_WEIGHTS,
) -> float:
    """Recompute Recovery Score with one feature zeroed, others redistributed.

    Mirrors the engine's _weighted_score logic: remaining weights are scaled
    proportionally so they sum to 1.0.
    """
    remaining = {f: w for f, w in weights.items() if f != remove_feature}
    total_remaining = sum(remaining.values())
    if total_remaining == 0:
        return 0.0

    score_map = {
        "repair_signal":    row["repair_signal_score"],
        "volume_character": row["volume_character_score"],
        "pace_change":      row["pace_change_score"],
        "news_recovery":    row["news_recovery_score"],
    }
    new_score = sum(
        score_map[f] * (w / total_remaining)
        for f, w in remaining.items()
    )
    return round(min(100.0, max(0.0, new_score)), 4)


def _is_confirmed(score: float, repair_score: float, pace_score: float) -> bool:
    """Apply CONFIRMED_RECOVERY gate from engine source.

    repair_ok = repair_classification in {active_repair, early_repair}
              = repair_signal_score >= 60
    pace_ok   = pace_classification in {clear_inflection, pace_slowing}
              = pace_change_score >= 58
    world_model_confirms = False (OHLCV-only backtest)
    """
    repair_ok = repair_score >= 60.0
    pace_ok   = pace_score   >= 58.0
    return score >= 72.0 and repair_ok and pace_ok


def compute_counterfactual_removal(
    rows: list[dict[str, Any]],
    weights: dict[str, float] = DEFAULT_WEIGHTS,
) -> dict[str, Any]:
    """For each feature, zero its weight, redistribute, recompute CR precision.

    Baseline: use original status from engine output.
    Counterfactual: re-derive status from recomputed score.
    """
    # Baseline CR precision
    baseline_cr = [r for r in rows if r["status"] == "CONFIRMED_RECOVERY"]
    n_base = len(baseline_cr)
    baseline_precision = (
        round(sum(1 for r in baseline_cr if r["future_3d_return"] > 0) / n_base, 4)
        if n_base else None
    )

    removals: dict[str, Any] = {}
    for feature in FEATURES:
        cf_cr = []
        for r in rows:
            new_score = _recompute_score(r, feature, weights)
            r_repair  = r["repair_signal_score"]
            r_pace    = r["pace_change_score"]
            # If the feature being removed is repair or pace, use original
            # for the gate condition (we're only removing it from scoring)
            if _is_confirmed(new_score, r_repair, r_pace):
                cf_cr.append(r)

        n_cf = len(cf_cr)
        cf_precision = (
            round(sum(1 for r in cf_cr if r["future_3d_return"] > 0) / n_cf, 4)
            if n_cf else None
        )
        lift = (
            round(cf_precision - baseline_precision, 4)
            if cf_precision is not None and baseline_precision is not None
            else None
        )

        removals[feature] = {
            "baseline_cr_count":       n_base,
            "counterfactual_cr_count": n_cf,
            "baseline_cr_precision":   baseline_precision,
            "cf_cr_precision":         cf_precision,
            "precision_lift":          lift,
            "feature_is_degrading":    lift is not None and lift > 0.01,
            "feature_adds_signal":     lift is not None and lift < -0.01,
            "interpretation": _cf_interpretation(feature, lift),
        }

    return {
        "baseline_cr_precision": baseline_precision,
        "baseline_cr_count":     n_base,
        "by_feature":            removals,
    }


def _cf_interpretation(feature: str, lift: float | None) -> str:
    if lift is None:
        return "insufficient_sample"
    if lift > 0.02:
        return f"{feature} degrades CR precision — removing it improves by {lift:+.1%}"
    if lift < -0.02:
        return f"{feature} adds signal — removing it hurts CR precision by {lift:+.1%}"
    return f"{feature} has negligible impact on CR precision ({lift:+.1%})"


# ── Step 5: Feature importance ranking ────────────────────────────────────────

def compute_feature_importance_ranking(
    decile_results: dict[str, Any],
    correlation_results: dict[str, Any],
    counterfactual_results: dict[str, Any],
) -> list[dict[str, Any]]:
    """Rank features by composite signal quality.

    Composite score = monotonicity (0.4) + correlation magnitude (0.4)
                    + counterfactual signal (0.2)

    counterfactual_signal = 1.0 if feature_adds_signal else
                            0.0 if neutral else
                           -0.5 if degrading (feature is noise)
    """
    cf_by_feature = counterfactual_results.get("by_feature", {})
    ranking = []

    for feature in FEATURES:
        dec  = decile_results.get(feature, {})
        corr = correlation_results.get(feature, {})
        cf   = cf_by_feature.get(feature, {})

        mono_score = dec.get("monotonicity_score", 0.0)
        corr_mag   = min(1.0, corr.get("max_abs_correlation", 0.0) / 0.30)  # normalised to ~0.30 ceiling

        if cf.get("feature_adds_signal"):
            cf_signal = 1.0
        elif cf.get("feature_is_degrading"):
            cf_signal = -0.5
        else:
            cf_signal = 0.0

        composite = round(0.4 * mono_score + 0.4 * corr_mag + 0.2 * cf_signal, 4)

        ranking.append({
            "feature":              feature,
            "monotonicity_score":   mono_score,
            "is_monotonic":         dec.get("is_monotonic", False),
            "max_abs_correlation":  corr.get("max_abs_correlation", 0.0),
            "has_correlation":      corr.get("has_signal", False),
            "cf_precision_lift":    cf.get("precision_lift"),
            "feature_adds_signal":  cf.get("feature_adds_signal", False),
            "feature_is_degrading": cf.get("feature_is_degrading", False),
            "composite_score":      composite,
            "verdict": _feature_verdict(
                mono_score, corr.get("has_signal", False), cf
            ),
        })

    ranking.sort(key=lambda x: -x["composite_score"])
    for i, r in enumerate(ranking):
        r["rank"] = i + 1
    return ranking


def _feature_verdict(
    mono_score: float,
    has_corr: bool,
    cf: dict[str, Any],
) -> str:
    adds    = cf.get("feature_adds_signal", False)
    degrades= cf.get("feature_is_degrading", False)
    is_mono = mono_score >= MONOTONICITY_SIGNAL_THRESHOLD

    if is_mono and has_corr and adds:
        return "RETAIN — strong signal on all three axes"
    if is_mono and has_corr:
        return "RETAIN — positive monotonicity and correlation"
    if degrades and not is_mono and not has_corr:
        return "REDESIGN — degrades precision, no monotonicity, no correlation"
    if degrades:
        return "INVESTIGATE — degrades precision despite some signal"
    if not is_mono and not has_corr:
        return "WEAK — no monotonicity, no meaningful correlation"
    return "MONITOR — mixed evidence"


# ── Full report ────────────────────────────────────────────────────────────────

def build_feature_attribution_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    decile_results        = compute_all_feature_deciles(rows)
    correlation_results   = compute_feature_correlations(rows)
    counterfactual_results= compute_counterfactual_removal(rows)
    importance_ranking    = compute_feature_importance_ranking(
        decile_results, correlation_results, counterfactual_results
    )

    # Overall summary stats
    cr_rows   = [r for r in rows if r["status"] == "CONFIRMED_RECOVERY"]
    all_prec  = (
        round(sum(1 for r in cr_rows if r["future_3d_return"] > 0) / len(cr_rows), 4)
        if cr_rows else None
    )

    return {
        "total_rows":                len(rows),
        "confirmed_recovery_rows":   len(cr_rows),
        "confirmed_recovery_precision_3d": all_prec,
        "feature_deciles":           decile_results,
        "feature_correlations":      correlation_results,
        "counterfactual_removal":    counterfactual_results,
        "feature_importance_ranking": importance_ranking,
    }


# ── Output writers ─────────────────────────────────────────────────────────────

def write_report_json(report: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(report, f, indent=2, default=str)


def write_summary_md(report: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ranking = report["feature_importance_ranking"]
    deciles  = report["feature_deciles"]
    corrs    = report["feature_correlations"]
    cf       = report["counterfactual_removal"]

    lines = [
        "# Recovery Feature Attribution Summary",
        "",
        f"**Total observations:** {report['total_rows']}",
        f"**CONFIRMED_RECOVERY rows:** {report['confirmed_recovery_rows']}",
        f"**CR 3D precision (baseline):** {report['confirmed_recovery_precision_3d']:.1%}"
        if report["confirmed_recovery_precision_3d"] else
        "**CR 3D precision (baseline):** —",
        "",
        "---",
        "",
        "## Feature Importance Ranking",
        "",
        "| Rank | Feature | Composite | Monotonicity | Correlation | CF Lift | Verdict |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in ranking:
        lift = r["cf_precision_lift"]
        lift_str = f"{lift:+.1%}" if lift is not None else "—"
        lines.append(
            f"| {r['rank']} | {r['feature']} | {r['composite_score']:.2f} | "
            f"{r['monotonicity_score']:.0%} | {'yes' if r['has_correlation'] else 'no'} | "
            f"{lift_str} | {r['verdict']} |"
        )

    lines += ["", "---", "", "## Single Feature Deciles (up_rate_3d)", ""]
    for feature in FEATURES:
        d = deciles[feature]
        lines.append(f"### {feature}  (monotonicity={d['monotonicity_score']:.0%}, "
                     f"{'POSITIVE' if d['is_monotonic'] else 'NOT MONOTONIC'})")
        lines.append("")
        lines.append("| Bucket | N | up_rate_3d | avg_3d_return | avg_3d_alpha |")
        lines.append("|---|---|---|---|---|")
        for lo, hi in SCORE_BUCKETS:
            label = f"{lo}-{hi}"
            s = d["buckets"].get(label, {})
            n = s.get("count", 0)
            if n == 0:
                lines.append(f"| {label} | 0 | — | — | — |")
                continue
            lines.append(
                f"| {label} | {n} | {s['up_rate_3d']:.1%} | "
                f"{s['avg_3d_return']:+.2%} | "
                f"{s['avg_3d_alpha']:+.2%}" if s.get("avg_3d_alpha") is not None
                else f"| {label} | {n} | {s['up_rate_3d']:.1%} | "
                f"{s['avg_3d_return']:+.2%} | — "
                + "|"
            )
        lines.append("")

    lines += [
        "---", "", "## Correlation (Pearson, feature vs outcome)", "",
        "| Feature | vs up_3d | vs return_3d | vs alpha_3d | max |r| | Signal |",
        "|---|---|---|---|---|---|",
    ]
    for feature in FEATURES:
        c = corrs[feature]
        def _fmt(v):
            return f"{v:+.3f}" if v is not None else "—"
        lines.append(
            f"| {feature} | {_fmt(c.get('future_3d_up'))} | "
            f"{_fmt(c.get('future_3d_return'))} | "
            f"{_fmt(c.get('future_3d_alpha'))} | "
            f"{c['max_abs_correlation']:.3f} | "
            f"{'yes' if c['has_signal'] else 'no'} |"
        )

    lines += [
        "", "---", "",
        "## Counterfactual Removal",
        "",
        f"Baseline CR precision: **{cf['baseline_cr_precision']:.1%}** (n={cf['baseline_cr_count']})",
        "",
        "| Remove feature | CF CR count | CF precision | Lift | Interpretation |",
        "|---|---|---|---|---|",
    ]
    for feature, r in cf["by_feature"].items():
        lift = r["precision_lift"]
        lift_str = f"{lift:+.1%}" if lift is not None else "—"
        prec_str = f"{r['cf_cr_precision']:.1%}" if r["cf_cr_precision"] is not None else "—"
        lines.append(
            f"| {feature} | {r['counterfactual_cr_count']} | {prec_str} | "
            f"{lift_str} | {r['interpretation']} |"
        )

    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")


# ── CLI ────────────────────────────────────────────────────────────────────────

def _print_report(report: dict[str, Any]) -> None:
    ranking = report["feature_importance_ranking"]
    deciles = report["feature_deciles"]
    corrs   = report["feature_correlations"]
    cf      = report["counterfactual_removal"]

    print("\n" + "=" * 70)
    print("RECOVERY FEATURE ATTRIBUTION AUDIT")
    print("=" * 70)
    print(f"Total observations:         {report['total_rows']}")
    cr_prec = report['confirmed_recovery_precision_3d']
    print(f"CR baseline precision:      {f'{cr_prec:.1%}' if cr_prec else '—'}  "
          f"(n={report['confirmed_recovery_rows']})")

    print("\n--- Feature Importance Ranking ---")
    print(f"  {'Rank':<5} {'Feature':<22} {'Composite':>9}  "
          f"{'Mono':>6}  {'Corr':>5}  {'CF Lift':>8}  Verdict")
    print("  " + "-" * 80)
    for r in ranking:
        lift = r["cf_precision_lift"]
        print(
            f"  {r['rank']:<5} {r['feature']:<22} {r['composite_score']:>9.2f}  "
            f"{r['monotonicity_score']:>5.0%}  "
            f"{'yes' if r['has_correlation'] else ' no':>5}  "
            f"{f'{lift:+.1%}' if lift is not None else '—':>8}  "
            f"{r['verdict']}"
        )

    print("\n--- Single Feature Deciles (up_rate_3d) ---")
    for feature in FEATURES:
        d = deciles[feature]
        tag = "MONOTONIC" if d["is_monotonic"] else "NOT MONOTONIC"
        print(f"\n  {feature}  [{d['monotonicity_score']:.0%} concordant — {tag}]")
        print(f"  {'Bucket':<10} {'N':>4}  {'up_rate_3d':>10}  {'avg_ret':>8}  {'alpha':>8}")
        print("  " + "-" * 48)
        for lo, hi in SCORE_BUCKETS:
            label = f"{lo}-{hi}"
            s = d["buckets"].get(label, {})
            n = s.get("count", 0)
            if n == 0:
                print(f"  {label:<10} {'—':>4}")
                continue
            alpha = s.get("avg_3d_alpha")
            print(
                f"  {label:<10} {n:>4}  {s['up_rate_3d']:>10.1%}  "
                f"{s['avg_3d_return']:>+7.2%}%  "
                f"{f'{alpha:+.2%}' if alpha is not None else '—':>8}"
            )

    print("\n--- Correlations ---")
    print(f"  {'Feature':<22}  {'vs_up':>7}  {'vs_ret':>7}  {'vs_alpha':>8}  "
          f"{'max|r|':>7}  Signal")
    print("  " + "-" * 60)
    for feature in FEATURES:
        c = corrs[feature]
        def _f(v):
            return f"{v:+.3f}" if v is not None else "   —  "
        print(
            f"  {feature:<22}  {_f(c.get('future_3d_up')):>7}  "
            f"{_f(c.get('future_3d_return')):>7}  "
            f"{_f(c.get('future_3d_alpha')):>8}  "
            f"{c['max_abs_correlation']:>7.3f}  "
            f"{'yes' if c['has_signal'] else 'no'}"
        )

    print(f"\n--- Counterfactual Removal "
          f"(baseline CR precision: {cf['baseline_cr_precision']:.1%}) ---")
    for feature, r in cf["by_feature"].items():
        lift = r["precision_lift"]
        tag  = " ← DEGRADES" if r["feature_is_degrading"] else (
               " ← ADDS SIGNAL" if r["feature_adds_signal"] else "")
        print(
            f"  remove {feature:<22} → CR {r['cf_cr_precision']:.1%} "
            f"(n={r['counterfactual_cr_count']})  "
            f"lift {f'{lift:+.1%}' if lift is not None else '—'}{tag}"
        )
    print("=" * 70)


if __name__ == "__main__":
    feature_csv = ROOT / "data" / "recovery_feature_observations.csv"
    rows   = generate_feature_dataset(feature_csv)
    report = build_feature_attribution_report(rows)
    write_report_json(report, ROOT / "recovery_feature_attribution_report.json")
    write_summary_md(report, ROOT / "recovery_feature_attribution_summary.md")
    _print_report(report)
