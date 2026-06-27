"""Recovery Engine V3 — Signal Validation.

Validates two gates against a historical backtest:
    CONFIRMED_RECOVERY 3D up-rate  > 60%
    FALSE_BOUNCE continued-decline rate > 60%

Also checks score monotonicity (the V2 failure point) and per-signal
decile ordering for reclaim_signal and relative_strength.

Outputs:
    data/recovery_v3_backtest_observations.csv  — raw per-scan-date observations
    recovery_v3_validation_report.json
    recovery_v3_validation_summary.md

Backtest universe and scan range are identical to the V2 backtest so that
the V2 baseline comparison is apples-to-apples.
"""
from __future__ import annotations

import csv
import importlib.util
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parent.parent

UNIVERSE = [
    "NVDA", "AMD", "SMCI", "MRVL", "AVGO",
    "META", "GOOGL", "MSFT", "AMZN",
    "TSLA", "COIN",
    "MRNA", "BNTX", "NVAX",
    "NFLX", "SHOP", "SNAP",
    "PYPL", "UBER", "ABNB", "ZM",
]
BENCHMARK  = "SPY"
SCAN_START = "2023-01-01"
SCAN_END   = "2025-03-01"

MIN_CR_ROWS = 20
MIN_FB_ROWS = 15
CONFIRMED_PRECISION_GATE = 0.60
FB_PRECISION_GATE        = 0.60

SCORE_BUCKETS_ACTIVE = [(45, 55), (55, 65), (65, 75), (75, 85), (85, 101)]
SIGNAL_BUCKETS       = [(0, 20), (20, 40), (40, 60), (60, 80), (80, 100)]
MIN_BUCKET_N         = 3


# ── Helpers ────────────────────────────────────────────────────────────────────

def _mean(xs: list) -> float | None:
    vals = [x for x in xs if x is not None]
    return sum(vals) / len(vals) if vals else None


def _r(v: float | None, n: int = 4) -> float | None:
    return None if v is None else round(v, n)


# ── Backtest runner ────────────────────────────────────────────────────────────

def _load_engine():
    sys.path.insert(0, str(ROOT / "src"))
    from mypeice.agents.investment.recovery_engine_v3 import RecoveryEngineV3
    from mypeice.agents.investment.prices import PriceService
    return RecoveryEngineV3, PriceService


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


def _fwd(close_map: dict, sorted_dates: list[str], as_of: str, offset: int) -> float | None:
    if as_of not in close_map or as_of not in sorted_dates:
        return None
    idx = sorted_dates.index(as_of)
    target = idx + offset
    if target >= len(sorted_dates):
        return None
    base = close_map[as_of]
    fwd  = close_map[sorted_dates[target]]
    return round((fwd - base) / base, 6) if base else None


def run_v3_backtest(output_path: Path) -> list[dict[str, Any]]:
    """Run the V3 engine over the historical universe, return observation rows.

    Skips network fetch if output_path already exists.
    """
    if output_path.exists():
        print(f"Loading cached V3 observations from {output_path}...")
        return _load_obs_csv(output_path)

    RecoveryEngineV3, PriceService = _load_engine()

    ps     = PriceService()
    engine = RecoveryEngineV3(ps, benchmark=BENCHMARK)

    scan_dates = _trading_mondays(SCAN_START, SCAN_END)
    fetch_end  = (date.fromisoformat(SCAN_END) + timedelta(days=15)).isoformat()

    print(f"Fetching prices for {len(UNIVERSE)} tickers...")
    price_map: dict[str, dict] = {}
    for t in UNIVERSE:
        try:
            rows = ps.get_price_range(t, SCAN_START, fetch_end)
            if len(rows) >= 30:
                price_map[t] = {
                    "rows": rows,
                    "dates": [r["date"] for r in rows],
                    "closes": {r["date"]: r["close"] for r in rows},
                }
        except Exception as e:
            print(f"  {t}: fetch failed — {e}")

    spy_rows   = ps.get_price_range(BENCHMARK, SCAN_START, fetch_end)
    spy_dates  = [r["date"] for r in spy_rows]
    spy_closes = {r["date"]: r["close"] for r in spy_rows}

    print(f"Loaded {len(price_map)} tickers. Scanning {len(scan_dates)} dates...")

    obs_rows: list[dict[str, Any]] = []
    for ticker, pdata in price_map.items():
        t_dates  = pdata["dates"]
        t_closes = pdata["closes"]

        for scan_date in scan_dates:
            if scan_date not in t_dates:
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
            if status in {"NO_TRADE"}:
                continue

            f1  = _fwd(t_closes, t_dates, scan_date, 1)
            f3  = _fwd(t_closes, t_dates, scan_date, 3)
            f5  = _fwd(t_closes, t_dates, scan_date, 5)
            if f3 is None:
                continue

            spy3   = _fwd(spy_closes, spy_dates, scan_date, 3)
            alpha3 = round(f3 - spy3, 6) if spy3 is not None else None

            reclaim  = c.get("reclaim_signal", {})
            rs       = c.get("relative_strength", {})
            catalyst = c.get("catalyst_validation", {})
            decline  = c.get("decline_classification", {})

            obs_rows.append({
                "ticker":                  ticker,
                "date":                    scan_date,
                "status":                  status,
                "score":                   c.get("score", 0.0),
                "reclaim_score":           reclaim.get("reclaim_score", 0.0),
                "rs_score":                rs.get("relative_strength_score", 0.0),
                "catalyst_score":          catalyst.get("catalyst_score", 50.0),
                "reclaim_ok":              reclaim.get("reclaim_ok", False),
                "rs_positive":             rs.get("rs_positive", False),
                "reclaim_classification":  reclaim.get("reclaim_classification", ""),
                "rs_classification":       rs.get("rs_classification", ""),
                "gap_closure_pct":         reclaim.get("gap_closure_pct"),
                "rs_excess_since_trough":  rs.get("rs_excess_since_trough"),
                "decline_origin":          decline.get("origin", "unknown"),
                "decline_source":          decline.get("source", "ohlcv_inferred"),
                "future_1d_return":        f1 if f1 is not None else 0.0,
                "future_3d_return":        f3,
                "future_5d_return":        f5 if f5 is not None else 0.0,
                "future_3d_alpha":         alpha3,
            })

    print(f"Collected {len(obs_rows)} eligible observations.")
    _write_obs_csv(obs_rows, output_path)
    print(f"Saved → {output_path}")
    return obs_rows


def _write_obs_csv(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        return
    fields = list(rows[0].keys())
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _load_obs_csv(path: Path) -> list[dict[str, Any]]:
    rows = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            rows.append({
                "ticker":                 r["ticker"],
                "date":                   r["date"],
                "status":                 r["status"],
                "score":                  float(r["score"]),
                "reclaim_score":          float(r["reclaim_score"]),
                "rs_score":               float(r["rs_score"]),
                "catalyst_score":         float(r["catalyst_score"]),
                "reclaim_ok":             r["reclaim_ok"] == "True",
                "rs_positive":            r["rs_positive"] == "True",
                "reclaim_classification": r["reclaim_classification"],
                "rs_classification":      r["rs_classification"],
                "gap_closure_pct":        float(r["gap_closure_pct"]) if r["gap_closure_pct"] not in ("", "None") else None,
                "rs_excess_since_trough": float(r["rs_excess_since_trough"]) if r["rs_excess_since_trough"] not in ("", "None") else None,
                "decline_origin":         r["decline_origin"],
                "decline_source":         r["decline_source"],
                "future_1d_return":       float(r["future_1d_return"]),
                "future_3d_return":       float(r["future_3d_return"]),
                "future_5d_return":       float(r["future_5d_return"]),
                "future_3d_alpha":        float(r["future_3d_alpha"]) if r["future_3d_alpha"] not in ("", "None") else None,
            })
    print(f"  Loaded {len(rows)} rows.")
    return rows


# ── Validation metrics (pure functions) ───────────────────────────────────────

def compute_cr_precision(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """CONFIRMED_RECOVERY 3D precision.

    Primary gate: up_rate_3d > 60%.
    """
    cr = [r for r in rows if r["status"] == "CONFIRMED_RECOVERY"]
    n  = len(cr)
    if n == 0:
        return {"count": 0, "up_rate_3d": None, "avg_return_3d": None,
                "avg_alpha_3d": None, "passes_gate": False,
                "sample_adequate": False, "gate_threshold": CONFIRMED_PRECISION_GATE}

    returns = [r["future_3d_return"] for r in cr]
    alphas  = [r["future_3d_alpha"] for r in cr if r.get("future_3d_alpha") is not None]
    up_rate = round(sum(1 for x in returns if x > 0) / n, 4)

    return {
        "count":           n,
        "up_rate_3d":      up_rate,
        "avg_return_3d":   _r(_mean(returns)),
        "avg_alpha_3d":    _r(_mean(alphas)) if alphas else None,
        "passes_gate":     up_rate > CONFIRMED_PRECISION_GATE and n >= MIN_CR_ROWS,
        "sample_adequate": n >= MIN_CR_ROWS,
        "gate_threshold":  CONFIRMED_PRECISION_GATE,
    }


def compute_fb_precision(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """FALSE_BOUNCE continued-decline precision.

    Primary gate: continued_decline_rate_3d > 60%
    (i.e., % of FALSE_BOUNCE rows where 3D return is negative).
    """
    fb = [r for r in rows if r["status"] == "FALSE_BOUNCE"]
    n  = len(fb)
    if n == 0:
        return {"count": 0, "continued_decline_rate_3d": None, "avg_return_3d": None,
                "passes_gate": False, "sample_adequate": False}

    returns = [r["future_3d_return"] for r in fb]
    dec_rate = round(sum(1 for x in returns if x < 0) / n, 4)

    return {
        "count":                    n,
        "continued_decline_rate_3d": dec_rate,
        "avg_return_3d":            _r(_mean(returns)),
        "passes_gate":              dec_rate > FB_PRECISION_GATE and n >= MIN_FB_ROWS,
        "sample_adequate":          n >= MIN_FB_ROWS,
        "gate_threshold":           FB_PRECISION_GATE,
    }


def compute_potential_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """POTENTIAL_RECOVERY stats — context only, no gate."""
    pr = [r for r in rows if r["status"] == "POTENTIAL_RECOVERY"]
    n  = len(pr)
    if n == 0:
        return {"count": 0, "up_rate_3d": None, "avg_return_3d": None}

    returns = [r["future_3d_return"] for r in pr]
    return {
        "count":        n,
        "up_rate_3d":   _r(sum(1 for x in returns if x > 0) / n),
        "avg_return_3d": _r(_mean(returns)),
    }


def compute_overextended_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """OVEREXTENDED_RECOVERY stats — context only, no gate."""
    oe = [r for r in rows if r["status"] == "OVEREXTENDED_RECOVERY"]
    n  = len(oe)
    if n == 0:
        return {"count": 0, "up_rate_3d": None, "avg_return_3d": None}

    returns = [r["future_3d_return"] for r in oe]
    return {
        "count":         n,
        "up_rate_3d":    _r(sum(1 for x in returns if x > 0) / n),
        "avg_return_3d": _r(_mean(returns)),
    }


def compute_score_monotonicity(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Is the composite score monotonically ordered with 3D up-rate?

    Checks the V2 failure point: V2 had 3/7 concordant pairs (not monotonic).
    Target: ≥ 4/5 concordant pairs across active score buckets.

    Uses all rows (all statuses) with score ≥ 45.
    """
    active = [r for r in rows if r["score"] >= 45]

    bucket_data: dict[str, list] = {}
    for lo, hi in SCORE_BUCKETS_ACTIVE:
        label = f"{lo}-{hi if hi < 101 else '+'}"
        bucket_data[label] = [
            r for r in active
            if lo <= r["score"] < hi
        ]

    bucket_stats: dict[str, Any] = {}
    up_rates: list[float] = []

    for lo, hi in SCORE_BUCKETS_ACTIVE:
        label  = f"{lo}-{hi if hi < 101 else '+'}"
        subset = bucket_data[label]
        n = len(subset)
        if n == 0:
            bucket_stats[label] = {"count": 0}
            continue
        returns = [r["future_3d_return"] for r in subset]
        up_rate = round(sum(1 for x in returns if x > 0) / n, 4)
        bucket_stats[label] = {
            "count":        n,
            "up_rate_3d":   up_rate,
            "avg_return_3d": _r(_mean(returns)),
            "reliable":     n >= MIN_BUCKET_N,
        }
        if n >= MIN_BUCKET_N:
            up_rates.append(up_rate)

    concordant = sum(
        1 for i in range(len(up_rates) - 1)
        if up_rates[i] < up_rates[i + 1]
    )
    total_pairs   = max(len(up_rates) - 1, 1)
    mono_score    = round(concordant / total_pairs, 4) if total_pairs > 0 else 0.0
    is_monotonic  = mono_score >= 0.70

    return {
        "buckets":          bucket_stats,
        "up_rates":         up_rates,
        "monotonicity_score":  mono_score,
        "concordant_pairs":    concordant,
        "total_pairs":         total_pairs,
        "is_monotonic":        is_monotonic,
        "v2_monotonicity":     round(3 / 7, 4),
        "improvement_vs_v2":   round(mono_score - 3 / 7, 4),
    }


def compute_signal_deciles(
    rows: list[dict[str, Any]],
    signal: str,
) -> dict[str, Any]:
    """Per-decile up_rate for a single signal score.

    signal: "reclaim" → reclaim_score
            "rs"      → rs_score
    """
    assert signal in {"reclaim", "rs"}, f"Unknown signal: {signal}"
    score_key = "reclaim_score" if signal == "reclaim" else "rs_score"

    bucket_data: dict[str, list] = {f"{lo}-{hi}": [] for lo, hi in SIGNAL_BUCKETS}
    for r in rows:
        v = r.get(score_key)
        if v is None:
            continue
        for lo, hi in SIGNAL_BUCKETS:
            if lo <= v < hi or (hi == 100 and v == 100):
                bucket_data[f"{lo}-{hi}"].append(r)
                break

    bucket_stats: dict[str, Any] = {}
    up_rates: list[float] = []

    for lo, hi in SIGNAL_BUCKETS:
        label  = f"{lo}-{hi}"
        subset = bucket_data[label]
        n      = len(subset)
        if n == 0:
            bucket_stats[label] = {"count": 0}
            continue
        returns = [r["future_3d_return"] for r in subset]
        up_rate = round(sum(1 for x in returns if x > 0) / n, 4)
        bucket_stats[label] = {
            "count":        n,
            "up_rate_3d":   up_rate,
            "avg_return_3d": _r(_mean(returns)),
            "reliable":     n >= MIN_BUCKET_N,
        }
        if n >= MIN_BUCKET_N:
            up_rates.append(up_rate)

    concordant = sum(
        1 for i in range(len(up_rates) - 1)
        if up_rates[i] < up_rates[i + 1]
    )
    total_pairs = max(len(up_rates) - 1, 1)
    mono_score  = round(concordant / total_pairs, 4) if total_pairs > 0 else 0.0

    return {
        "signal":             signal,
        "buckets":            bucket_stats,
        "monotonicity_score": mono_score,
        "is_monotonic":       mono_score >= 0.70,
    }


def compare_to_v2_baseline(
    v3_rows: list[dict[str, Any]],
    v2_csv_path: Path | None = None,
) -> dict[str, Any]:
    """Compare V3 CR precision to V2 baseline.

    If v2_csv_path is provided and exists, computes V2 precision from file.
    Falls back to the measured V2 value from the 2026-06-10 backtest.
    """
    V2_FALLBACK_CR_PRECISION = 0.383  # from recovery_backtest_observations.csv

    v3_cr  = [r for r in v3_rows if r["status"] == "CONFIRMED_RECOVERY"]
    v3_prec = (
        round(sum(1 for r in v3_cr if r["future_3d_return"] > 0) / len(v3_cr), 4)
        if v3_cr else None
    )

    v2_prec = None
    v2_n    = None
    v2_source = "hardcoded_fallback"

    if v2_csv_path and v2_csv_path.exists():
        try:
            with open(v2_csv_path, newline="") as f:
                v2_csv_rows = list(csv.DictReader(f))
            v2_cr = [
                r for r in v2_csv_rows
                if r.get("ohlcv_status") == "CONFIRMED_RECOVERY"
            ]
            if v2_cr:
                f3_key = "future_3d_return"
                v2_up  = sum(1 for r in v2_cr if float(r.get(f3_key, 0)) > 0)
                v2_prec = round(v2_up / len(v2_cr), 4)
                v2_n    = len(v2_cr)
                v2_source = "v2_backtest_csv"
        except Exception:
            pass

    if v2_prec is None:
        v2_prec   = V2_FALLBACK_CR_PRECISION
        v2_n      = 81
        v2_source = "hardcoded_fallback"

    lift = round(v3_prec - v2_prec, 4) if v3_prec is not None else None

    return {
        "v2_cr_precision":     v2_prec,
        "v2_cr_count":         v2_n,
        "v2_source":           v2_source,
        "v3_cr_precision":     v3_prec,
        "v3_cr_count":         len(v3_cr),
        "precision_lift":      lift,
        "v3_exceeds_v2":       lift is not None and lift > 0,
        "v3_meets_60pct_gate": v3_prec is not None and v3_prec > 0.60,
    }


# ── Full report assembly ───────────────────────────────────────────────────────

def build_validation_report(
    rows: list[dict[str, Any]],
    v2_csv_path: Path | None = None,
) -> dict[str, Any]:
    cr_stats   = compute_cr_precision(rows)
    fb_stats   = compute_fb_precision(rows)
    pot_stats  = compute_potential_stats(rows)
    oe_stats   = compute_overextended_stats(rows)
    mono       = compute_score_monotonicity(rows)
    reclaim_d  = compute_signal_deciles(rows, "reclaim")
    rs_d       = compute_signal_deciles(rows, "rs")
    v2_compare = compare_to_v2_baseline(rows, v2_csv_path)

    report = {
        "total_rows":           len(rows),
        "status_counts":        _count_by_status(rows),
        "confirmed_recovery":   cr_stats,
        "false_bounce":         fb_stats,
        "potential_recovery":   pot_stats,
        "overextended_recovery": oe_stats,
        "score_monotonicity":   mono,
        "reclaim_signal_deciles": reclaim_d,
        "rs_signal_deciles":    rs_d,
        "v2_comparison":        v2_compare,
        "verdict":              {},
    }
    report["verdict"] = build_verdict(report)
    return report


def _count_by_status(rows: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for r in rows:
        s = r["status"]
        counts[s] = counts.get(s, 0) + 1
    return counts


def build_verdict(report: dict[str, Any]) -> dict[str, Any]:
    """PASS / PARTIAL / FAIL / SAMPLE_LIMITED.

    PASS:            CR precision > 60% AND FB precision > 60% AND both sample-adequate
    PARTIAL_CR:      Only CR passes
    PARTIAL_FB:      Only FB passes
    FAIL:            Neither passes (both sample-adequate)
    SAMPLE_LIMITED:  One or both samples too small for reliable conclusion
    """
    cr = report.get("confirmed_recovery", {})
    fb = report.get("false_bounce", {})

    cr_adequate = cr.get("sample_adequate", False)
    fb_adequate = fb.get("sample_adequate", False)

    if not cr_adequate or not fb_adequate:
        return {
            "verdict":             "SAMPLE_LIMITED",
            "proceed_to_next_layer": False,
            "cr_passes":           cr.get("passes_gate", False),
            "fb_passes":           fb.get("passes_gate", False),
            "cr_adequate":         cr_adequate,
            "fb_adequate":         fb_adequate,
            "message": (
                "Insufficient sample for reliable verdict. "
                f"CR n={cr.get('count', 0)} (need {MIN_CR_ROWS}), "
                f"FB n={fb.get('count', 0)} (need {MIN_FB_ROWS})."
            ),
        }

    cr_passes = cr.get("passes_gate", False)
    fb_passes = fb.get("passes_gate", False)

    if cr_passes and fb_passes:
        verdict = "PASS"
        message = (
            f"Both gates pass. CR precision {cr['up_rate_3d']:.1%} > 60%, "
            f"FB continued-decline {fb['continued_decline_rate_3d']:.1%} > 60%. "
            "Proceed to Catalyst Layer integration."
        )
        proceed = True
    elif cr_passes:
        verdict = "PARTIAL_CR"
        message = (
            f"CR precision passes ({cr['up_rate_3d']:.1%} > 60%) but "
            f"FB continued-decline {fb['continued_decline_rate_3d']:.1%} fails. "
            "Investigate FALSE_BOUNCE signal."
        )
        proceed = False
    elif fb_passes:
        verdict = "PARTIAL_FB"
        message = (
            f"FB continued-decline passes ({fb['continued_decline_rate_3d']:.1%} > 60%) but "
            f"CR precision {cr['up_rate_3d']:.1%} fails. "
            "Investigate CONFIRMED_RECOVERY gate."
        )
        proceed = False
    else:
        verdict = "FAIL"
        message = (
            f"Both gates fail. CR precision {cr['up_rate_3d']:.1%}, "
            f"FB continued-decline {fb['continued_decline_rate_3d']:.1%}. "
            "Review signal design before proceeding."
        )
        proceed = False

    return {
        "verdict":             verdict,
        "proceed_to_next_layer": proceed,
        "cr_passes":           cr_passes,
        "fb_passes":           fb_passes,
        "cr_adequate":         cr_adequate,
        "fb_adequate":         fb_adequate,
        "message":             message,
    }


# ── Output writers ─────────────────────────────────────────────────────────────

def write_report_json(report: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(report, f, indent=2, default=str)


def write_summary_md(report: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cr    = report["confirmed_recovery"]
    fb    = report["false_bounce"]
    pot   = report["potential_recovery"]
    mono  = report["score_monotonicity"]
    v2    = report["v2_comparison"]
    verd  = report["verdict"]

    def _pct(v):
        return f"{v:.1%}" if v is not None else "—"

    lines = [
        "# Recovery Engine V3 — Signal Validation",
        "",
        f"**Total observations:** {report['total_rows']}",
        "",
        "| Status | N |",
        "|---|---|",
    ]
    for s, n in sorted(report["status_counts"].items()):
        lines.append(f"| {s} | {n} |")

    lines += [
        "",
        "---",
        "",
        "## Gate Results",
        "",
        "| Gate | Target | Result | N | Pass? |",
        "|---|---|---|---|---|",
        f"| CR 3D precision | > 60% | {_pct(cr.get('up_rate_3d'))} | {cr.get('count', 0)} | {'✓' if cr.get('passes_gate') else '✗'} |",
        f"| FB continued-decline | > 60% | {_pct(fb.get('continued_decline_rate_3d'))} | {fb.get('count', 0)} | {'✓' if fb.get('passes_gate') else '✗'} |",
        "",
        "---",
        "",
        "## V2 Comparison",
        "",
        f"| | V2 | V3 | Lift |",
        "|---|---|---|---|",
        f"| CR precision | {_pct(v2.get('v2_cr_precision'))} | {_pct(v2.get('v3_cr_precision'))} | {_pct(v2.get('precision_lift'))} |",
        f"| CR count | {v2.get('v2_cr_count', '—')} | {v2.get('v3_cr_count', '—')} | — |",
        "",
        "---",
        "",
        "## Score Monotonicity",
        "",
        f"**Monotonicity score:** {mono['monotonicity_score']:.0%}  "
        f"({'MONOTONIC' if mono['is_monotonic'] else 'NOT MONOTONIC'})",
        f"**V2 monotonicity:** {mono['v2_monotonicity']:.0%}  "
        f"**Improvement:** {mono['improvement_vs_v2']:+.0%}",
        "",
        "| Score Bucket | N | up_rate_3d | avg_3d_return |",
        "|---|---|---|---|",
    ]
    for lo, hi in SCORE_BUCKETS_ACTIVE:
        label = f"{lo}-{hi if hi < 101 else '+'}"
        s = mono["buckets"].get(label, {})
        n = s.get("count", 0)
        if n == 0:
            lines.append(f"| {label} | 0 | — | — |")
            continue
        lines.append(
            f"| {label} | {n} | {s['up_rate_3d']:.1%} | "
            f"{s['avg_return_3d']:+.2%} |" if s.get("avg_return_3d") is not None
            else f"| {label} | {n} | {s['up_rate_3d']:.1%} | — |"
        )

    for sig_key, sig_label in [("reclaim_signal_deciles", "Reclaim Signal"), ("rs_signal_deciles", "Relative Strength")]:
        sig = report[sig_key]
        lines += [
            "",
            "---",
            "",
            f"## {sig_label} Deciles",
            "",
            f"**Monotonicity:** {sig['monotonicity_score']:.0%}  "
            f"({'MONOTONIC' if sig['is_monotonic'] else 'NOT MONOTONIC'})",
            "",
            "| Bucket | N | up_rate_3d | avg_3d_return |",
            "|---|---|---|---|",
        ]
        for lo, hi in SIGNAL_BUCKETS:
            label = f"{lo}-{hi}"
            s = sig["buckets"].get(label, {})
            n = s.get("count", 0)
            if n == 0:
                lines.append(f"| {label} | 0 | — | — |")
                continue
            lines.append(
                f"| {label} | {n} | {s['up_rate_3d']:.1%} | "
                f"{s['avg_return_3d']:+.2%} |" if s.get("avg_return_3d") is not None
                else f"| {label} | {n} | {s['up_rate_3d']:.1%} | — |"
            )

    lines += [
        "",
        "---",
        "",
        "## Verdict",
        "",
        f"**`{verd['verdict']}`**",
        "",
        verd["message"],
        "",
        f"Proceed to next layer: **{'Yes' if verd.get('proceed_to_next_layer') else 'No'}**",
    ]

    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")


def _print_report(report: dict[str, Any]) -> None:
    cr   = report["confirmed_recovery"]
    fb   = report["false_bounce"]
    pot  = report["potential_recovery"]
    mono = report["score_monotonicity"]
    v2   = report["v2_comparison"]
    verd = report["verdict"]

    def _pct(v):
        return f"{v:.1%}" if v is not None else "—"

    print("\n" + "=" * 68)
    print("RECOVERY ENGINE V3 — SIGNAL VALIDATION")
    print("=" * 68)
    print(f"Total observations: {report['total_rows']}")
    for s, n in sorted(report["status_counts"].items()):
        print(f"  {s:<30} {n}")

    print("\n--- Gate Results ---")
    cr_tag = "✓ PASS" if cr.get("passes_gate") else "✗ FAIL"
    fb_tag = "✓ PASS" if fb.get("passes_gate") else "✗ FAIL"
    print(f"  CONFIRMED_RECOVERY  up_rate_3d       {_pct(cr.get('up_rate_3d')):>8}  n={cr.get('count',0):>4}  {cr_tag}")
    print(f"  FALSE_BOUNCE        continued_dec_3d {_pct(fb.get('continued_decline_rate_3d')):>8}  n={fb.get('count',0):>4}  {fb_tag}")
    print(f"  POTENTIAL_RECOVERY  up_rate_3d       {_pct(pot.get('up_rate_3d')):>8}  n={pot.get('count',0):>4}  (context)")

    print("\n--- V2 Comparison ---")
    print(f"  V2 CR precision: {_pct(v2.get('v2_cr_precision'))}  (n={v2.get('v2_cr_count')})")
    print(f"  V3 CR precision: {_pct(v2.get('v3_cr_precision'))}  (n={v2.get('v3_cr_count')})  lift {_pct(v2.get('precision_lift'))}")

    print(f"\n--- Score Monotonicity ---")
    print(f"  Monotonicity: {mono['monotonicity_score']:.0%}  "
          f"{'MONOTONIC' if mono['is_monotonic'] else 'NOT MONOTONIC'}  "
          f"(V2 was {mono['v2_monotonicity']:.0%}, "
          f"change {mono['improvement_vs_v2']:+.0%})")
    print(f"  {'Bucket':<12} {'N':>5}  {'up_rate_3d':>10}")
    print("  " + "-" * 32)
    for lo, hi in SCORE_BUCKETS_ACTIVE:
        label = f"{lo}-{hi if hi < 101 else '+'}"
        s = mono["buckets"].get(label, {})
        n = s.get("count", 0)
        if n == 0:
            print(f"  {label:<12} {'—':>5}")
            continue
        print(f"  {label:<12} {n:>5}  {s['up_rate_3d']:>10.1%}")

    for sig_key, sig_label in [
        ("reclaim_signal_deciles", "Reclaim"),
        ("rs_signal_deciles",      "Relative Strength"),
    ]:
        sig = report[sig_key]
        print(f"\n--- {sig_label} Deciles  "
              f"(mono={sig['monotonicity_score']:.0%} "
              f"{'MONOTONIC' if sig['is_monotonic'] else 'NOT MONOTONIC'}) ---")
        print(f"  {'Bucket':<12} {'N':>5}  {'up_rate_3d':>10}")
        print("  " + "-" * 32)
        for lo, hi in SIGNAL_BUCKETS:
            label = f"{lo}-{hi}"
            s = sig["buckets"].get(label, {})
            n = s.get("count", 0)
            if n == 0:
                print(f"  {label:<12} {'—':>5}")
                continue
            print(f"  {label:<12} {n:>5}  {s['up_rate_3d']:>10.1%}")

    print("\n" + "=" * 68)
    print(f"VERDICT: {verd['verdict']}")
    print(verd["message"])
    print(f"Proceed: {'Yes' if verd.get('proceed_to_next_layer') else 'No'}")
    print("=" * 68)


if __name__ == "__main__":
    obs_csv   = ROOT / "data" / "recovery_v3_backtest_observations.csv"
    v2_csv    = ROOT / "data" / "recovery_backtest_observations.csv"
    rows      = run_v3_backtest(obs_csv)
    report    = build_validation_report(rows, v2_csv_path=v2_csv)
    write_report_json(report, ROOT / "recovery_v3_validation_report.json")
    write_summary_md(report, ROOT / "recovery_v3_validation_summary.md")
    _print_report(report)
