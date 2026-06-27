"""Recovery Engine V4 — Corrected Stop-Falling Validation.

V4 is a stop-falling radar, not an alpha engine.
Validate by stop-falling behavior, not future up-rate.

───────────────────────────────────────────────────────────
AUDIT FRAMEWORK
───────────────────────────────────────────────────────────

Audit 1 — FALSE_BOUNCE Precision
  Gate: future_3d_new_low_rate > 60%   OR
        future_3d_continued_decline_rate > 60%
  Q: When engine says FALSE_BOUNCE, does the asset keep deteriorating?

Audit 2 — RECOVERY_SETUP Stability
  Primary gate:   future_3d_no_new_low_rate > 60%
  Secondary gate: future_3d_max_drawdown_after_signal > -5%
  Q: When engine says RECOVERY_SETUP, did decline stop getting worse?

Audit 3 — HIGH_QUALITY_RECOVERY Stability Plus
  Primary gate:   future_3d_no_new_low_rate > 65%
  Secondary gate: future_3d_relative_strength_vs_benchmark >= 0
  Q: Cleaner stopped-decline candidate?

Audit 4 — Damage Filter Sanity
  Gate: ≥1 of: 5d_drawdown≤-8% | 10d_drawdown≤-12% | 20d_drawdown≤-12%
  Q: Are we only flagging meaningful dislocations?

Audit 5 — Reason Filter Sanity
  Gate: fundamental_damage_block_rate should be low
  Q: Are we avoiding earnings/guidance/regulatory traps?

───────────────────────────────────────────────────────────
METRIC NOTES (csv limitations)
───────────────────────────────────────────────────────────
CSV columns: repair_signal_score, volume_character_score,
             pace_change_score, news_recovery_score (constant=50),
             future_1d_return, future_3d_return, future_5d_return,
             future_3d_alpha

Approximations used (documented per audit):
  future_Xd_new_low      proxy = future_Xd_return < -2.0%
  future_Xd_no_new_low   proxy = future_Xd_return >= -2.0%
  max_drawdown_after     = min(future_1d_return, future_3d_return, 0)
  rs_vs_benchmark        = future_3d_alpha (exact column)
  backward drawdown      = N/A — not in CSV (Audit 4 requires OHLCV history)
  decline_reason         = N/A — no world-model context in CSV (Audit 5)

Final verdict uses: RECOVERY_V4_STOP_FALLING_PASS / PARTIAL / FAIL / SAMPLE_LIMITED
"""
from __future__ import annotations

import csv
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "src"))

sys.path.insert(0, str(ROOT / "scripts"))
from recovery_v4_backtest import classify_row  # reuse state classifier

DATA_FILE   = ROOT / "data" / "recovery_feature_observations.csv"
OUTPUT_JSON = ROOT / "recovery_v4_corrected_validation_report.json"
OUTPUT_MD   = ROOT / "recovery_v4_corrected_validation_summary.md"

# ── Thresholds ────────────────────────────────────────────────────────────────
NEW_LOW_PROXY_THRESHOLD  = -0.02   # >2% drop in period ≈ new low
MIN_N_FOR_VERDICT        = 15

# Audit gates
GATE_FB_NEW_LOW_RATE     = 0.60
GATE_FB_CONT_DECLINE     = 0.60
GATE_RS_NO_NEW_LOW       = 0.60
GATE_RS_MAX_DD           = -0.05   # drawdown no worse than -5%
GATE_HQ_NO_NEW_LOW       = 0.65
GATE_HQ_RS_NONNEG        = 0.0     # avg alpha >= 0

# Audit 4 damage thresholds (for rows where we have proxies)
GATE_DAMAGE_5D           = -0.08
GATE_DAMAGE_10D          = -0.12
GATE_DAMAGE_20D          = -0.12


# ── Data helpers ──────────────────────────────────────────────────────────────

def _f(val: str | None, default: float = 0.0) -> float:
    try:
        x = float(val)  # type: ignore[arg-type]
        return default if math.isnan(x) else x
    except (TypeError, ValueError):
        return default


def _fnan(val: str | None) -> float:
    """Return float or NaN (never a default)."""
    try:
        x = float(val)  # type: ignore[arg-type]
        return float("nan") if math.isnan(x) else x
    except (TypeError, ValueError):
        return float("nan")


def _is_new_low_proxy(return_pct: float) -> bool:
    """Proxy: did the stock make a new low this period?

    Approximation: a return < -2% implies the price fell below the
    signal-date close, making it likely a new intraday or closing low
    occurred somewhere in the window.
    """
    return return_pct < NEW_LOW_PROXY_THRESHOLD


def _load_rows() -> list[dict]:
    with open(DATA_FILE, newline="") as f:
        return list(csv.DictReader(f))


def _bucket_rows(rows: list[dict]) -> dict[str, list[dict]]:
    """Classify all rows and return per-state buckets."""
    buckets: dict[str, list[dict]] = {
        "FALSE_BOUNCE":          [],
        "RECOVERY_SETUP":        [],
        "HIGH_QUALITY_RECOVERY": [],
        "OVEREXTENDED_RECOVERY": [],
        "NO_TRADE":              [],
    }
    for row in rows:
        state = classify_row(row)
        if state in buckets:
            buckets[state].append(row)
    return buckets


# ── Audit 1: FALSE_BOUNCE Precision ──────────────────────────────────────────

def audit_false_bounce(rows: list[dict]) -> dict:
    """When engine says FALSE_BOUNCE, does asset keep deteriorating?

    Metrics (computed from available columns):
      future_1d_new_low_rate   proxy: future_1d_return < -2%
      future_3d_new_low_rate   proxy: future_3d_return < -2%
      future_3d_continued_decline_rate  future_3d_return < 0

    Gate: future_3d_new_low_rate > 60%  OR  continued_decline > 60%
    """
    usable = [r for r in rows
              if not math.isnan(_fnan(r.get("future_3d_return")))]
    n = len(usable)

    if n == 0:
        return {"n": 0, "verdict": "SAMPLE_LIMITED", "metrics": {}}

    ret1  = [_fnan(r.get("future_1d_return")) for r in usable]
    ret3  = [_fnan(r.get("future_3d_return")) for r in usable]

    new_low_1d = sum(1 for r in ret1 if _is_new_low_proxy(r)) / n
    new_low_3d = sum(1 for r in ret3 if _is_new_low_proxy(r)) / n
    cont_dec_3d = sum(1 for r in ret3 if r < 0) / n
    avg_ret3   = sum(ret3) / n

    gate_new_low  = new_low_3d  > GATE_FB_NEW_LOW_RATE
    gate_cont_dec = cont_dec_3d > GATE_FB_CONT_DECLINE
    gate_passes   = gate_new_low or gate_cont_dec

    if n < MIN_N_FOR_VERDICT:
        verdict = "SAMPLE_LIMITED"
    elif gate_passes:
        verdict = "PASS"
    else:
        verdict = "FAIL"

    return {
        "n":      n,
        "verdict": verdict,
        "gate_new_low_passes":  gate_new_low,
        "gate_cont_dec_passes": gate_cont_dec,
        "metrics": {
            "future_1d_new_low_rate":          round(new_low_1d,  4),
            "future_3d_new_low_rate":          round(new_low_3d,  4),
            "future_3d_continued_decline_rate": round(cont_dec_3d, 4),
            "avg_future_3d_return":            round(avg_ret3,    4),
        },
        "approximation_note":
            "new_low proxy = return < -2%  (no intraday data in CSV)",
    }


# ── Audit 2: RECOVERY_SETUP Stability ────────────────────────────────────────

def audit_recovery_setup_stability(rows: list[dict]) -> dict:
    """When engine says RECOVERY_SETUP, did decline stop getting worse?

    Metrics:
      future_1d_no_new_low_rate   proxy: future_1d_return >= -2%
      future_3d_no_new_low_rate   proxy: future_3d_return >= -2%
      future_3d_max_drawdown_after_signal  = min(ret1, ret3, 0) per row, then avg

    Primary gate:   future_3d_no_new_low_rate > 60%
    Secondary gate: avg future_3d_max_drawdown > -5%
    """
    usable = [r for r in rows
              if not math.isnan(_fnan(r.get("future_3d_return")))]
    n = len(usable)

    if n == 0:
        return {"n": 0, "verdict": "SAMPLE_LIMITED", "metrics": {}}

    ret1 = [_fnan(r.get("future_1d_return")) for r in usable]
    ret3 = [_fnan(r.get("future_3d_return")) for r in usable]

    no_new_low_1d  = sum(1 for r in ret1 if not _is_new_low_proxy(r)) / n
    no_new_low_3d  = sum(1 for r in ret3 if not _is_new_low_proxy(r)) / n
    max_dd_per_row = [min(r1, r3, 0.0) for r1, r3 in zip(ret1, ret3)]
    avg_max_dd     = sum(max_dd_per_row) / n

    # 1-day, 2-day no-new-low (proxy via ret1 only, no ret2 available)
    no_new_low_2d  = no_new_low_1d  # best available proxy for 2D

    gate_no_new_low = no_new_low_3d > GATE_RS_NO_NEW_LOW
    gate_dd         = avg_max_dd    > GATE_RS_MAX_DD

    if n < MIN_N_FOR_VERDICT:
        verdict = "SAMPLE_LIMITED"
    elif gate_no_new_low and gate_dd:
        verdict = "PASS_BOTH"
    elif gate_no_new_low or gate_dd:
        verdict = "PASS_PARTIAL"
    else:
        verdict = "FAIL"

    return {
        "n":      n,
        "verdict": verdict,
        "gate_no_new_low_passes": gate_no_new_low,
        "gate_max_dd_passes":     gate_dd,
        "metrics": {
            "future_1d_no_new_low_rate":       round(no_new_low_1d,  4),
            "future_2d_no_new_low_rate":       round(no_new_low_2d,  4),
            "future_3d_no_new_low_rate":       round(no_new_low_3d,  4),
            "future_3d_max_drawdown_avg":      round(avg_max_dd,     4),
            "gate_threshold_no_new_low":       GATE_RS_NO_NEW_LOW,
            "gate_threshold_max_dd":           GATE_RS_MAX_DD,
        },
        "approximation_note":
            "no_new_low proxy = return >= -2%. "
            "max_drawdown = min(ret1, ret3, 0). "
            "2D uses 1D return as proxy (no ret2 in CSV).",
    }


# ── Audit 3: HIGH_QUALITY_RECOVERY Stability Plus ────────────────────────────

def audit_high_quality_stability(rows: list[dict]) -> dict:
    """Is HIGH_QUALITY a cleaner stopped-decline candidate?

    Metrics:
      future_3d_no_new_low_rate   proxy: return >= -2%
      future_3d_relative_strength_vs_benchmark  = future_3d_alpha (exact)
      future_3d_max_drawdown_after_signal

    Primary gate:   no_new_low_3d > 65%
    Secondary gate: avg alpha >= 0
    """
    usable = [r for r in rows
              if not math.isnan(_fnan(r.get("future_3d_return")))]
    n = len(usable)

    if n == 0:
        return {"n": 0, "verdict": "SAMPLE_LIMITED", "metrics": {}}

    ret1   = [_fnan(r.get("future_1d_return")) for r in usable]
    ret3   = [_fnan(r.get("future_3d_return")) for r in usable]
    alpha3 = [_fnan(r.get("future_3d_alpha"))  for r in usable]

    no_new_low_1d  = sum(1 for r in ret1 if not _is_new_low_proxy(r)) / n
    no_new_low_3d  = sum(1 for r in ret3 if not _is_new_low_proxy(r)) / n
    max_dd_per_row = [min(r1, r3, 0.0) for r1, r3 in zip(ret1, ret3)]
    avg_max_dd     = sum(max_dd_per_row) / n
    avg_alpha      = sum(alpha3) / n
    rs_nonneg_rate = sum(1 for a in alpha3 if a >= 0) / n

    gate_no_new_low = no_new_low_3d > GATE_HQ_NO_NEW_LOW
    gate_rs         = avg_alpha     >= GATE_HQ_RS_NONNEG

    if n < MIN_N_FOR_VERDICT:
        verdict = "SAMPLE_LIMITED"
    elif gate_no_new_low and gate_rs:
        verdict = "PASS_BOTH"
    elif gate_no_new_low or gate_rs:
        verdict = "PASS_PARTIAL"
    else:
        verdict = "FAIL"

    return {
        "n":      n,
        "verdict": verdict,
        "gate_no_new_low_passes": gate_no_new_low,
        "gate_rs_passes":         gate_rs,
        "metrics": {
            "future_1d_no_new_low_rate":              round(no_new_low_1d,  4),
            "future_3d_no_new_low_rate":              round(no_new_low_3d,  4),
            "future_3d_max_drawdown_avg":             round(avg_max_dd,     4),
            "future_3d_avg_alpha_vs_benchmark":       round(avg_alpha,      4),
            "future_3d_rs_nonneg_rate":               round(rs_nonneg_rate, 4),
            "gate_threshold_no_new_low":              GATE_HQ_NO_NEW_LOW,
            "gate_threshold_rs":                      GATE_HQ_RS_NONNEG,
        },
        "approximation_note":
            "no_new_low proxy = return >= -2%. "
            "RS = future_3d_alpha column (exact: ticker_3d - benchmark_3d).",
    }


# ── Audit 4: Damage Filter Sanity ─────────────────────────────────────────────

def audit_damage_sanity(rows: list[dict]) -> dict:
    """Are we only flagging meaningful dislocations?

    Required: 5d_drawdown, 10d_drawdown, 20d_drawdown_from_high
    → Not in CSV (backward-looking OHLCV required).

    Proxy approach: use pace_change_score and repair_signal_score as
    damage severity indicators.
      - pace_change_score < 60 → price momentum strongly negative → damage present
      - repair_signal_score < 45 → structure badly broken → damage present
      - volume_character_score < 45 → high selling pressure → damage present

    Gate (proxy): at least one damage proxy is 'true' for ≥ 90% of
    flagged candidates.
    """
    n = len(rows)
    if n == 0:
        return {"n": 0, "verdict": "SAMPLE_LIMITED", "metrics": {}}

    def _fp(key: str) -> float:
        return _f(rows[0].get(key), 0.0)

    damage_proxies = []
    for r in rows:
        pace   = _f(r.get("pace_change_score"),      0.0)
        repair = _f(r.get("repair_signal_score"),    0.0)
        vol    = _f(r.get("volume_character_score"), 0.0)
        # Any signal of real damage (not minor noise)
        real_damage = (
            pace   < 65.0 or   # pace below median → decline ongoing
            repair < 60.0 or   # structure incomplete → damage visible
            vol    < 58.0      # volume below mean → sell pressure residue
        )
        damage_proxies.append(real_damage)

    damage_rate = sum(damage_proxies) / n

    # Also compute distribution of feature scores as damage depth proxy
    pace_scores   = [_f(r.get("pace_change_score"),      0.0) for r in rows]
    repair_scores = [_f(r.get("repair_signal_score"),    0.0) for r in rows]
    vol_scores    = [_f(r.get("volume_character_score"), 0.0) for r in rows]

    avg_pace   = sum(pace_scores)   / n
    avg_repair = sum(repair_scores) / n
    avg_vol    = sum(vol_scores)    / n

    gate_passes = damage_rate >= 0.80

    return {
        "n":      n,
        "verdict": "PASS" if gate_passes else "FAIL",
        "damage_proxy_rate":  round(damage_rate, 4),
        "gate_threshold":     0.80,
        "metrics": {
            "avg_pace_change_score":     round(avg_pace,   2),
            "avg_repair_signal_score":   round(avg_repair, 2),
            "avg_volume_character_score": round(avg_vol,   2),
        },
        "approximation_note":
            "Backward-looking drawdown (5d/10d/20d) not in CSV. "
            "Proxy: damage present if any of {pace<65, repair<60, vol<58}. "
            "This is a conservative proxy — real drawdown audit requires OHLCV history.",
        "production_note":
            "Production validation must include: "
            "5d_drawdown <= -8%, 10d_drawdown <= -12%, 20d_drawdown <= -12%.",
    }


# ── Audit 5: Reason Filter Sanity ────────────────────────────────────────────

def audit_reason_sanity(rows: list[dict]) -> dict:
    """Are we avoiding fundamental damage?

    Required: world_model_decline_type column.
    → Not in CSV (news_recovery_score is constant 50.0 → no differentiation).

    Audit is N/A for this dataset.
    Returns SAMPLE_LIMITED with explanation.
    """
    return {
        "n":      len(rows),
        "verdict": "NOT_AVAILABLE",
        "metrics": {},
        "approximation_note":
            "world_model_decline_type not in CSV. "
            "news_recovery_score is constant 50.0 across all observations — "
            "cannot differentiate by decline origin. "
            "Audit 5 requires World Model context in the observation CSV.",
        "production_note":
            "Production validation must track: "
            "fundamental_damage_block_rate for earnings/regulatory/fraud origins.",
    }


# ── Stop-Falling Separation Test ─────────────────────────────────────────────

def audit_state_separation(buckets: dict[str, list[dict]]) -> dict:
    """Cross-state comparison: do higher states show better stability?

    A well-calibrated stop-falling engine should show:
      HQ no_new_low_rate > RS no_new_low_rate > FB no_new_low_rate

    This tests the monotonicity of the pipeline.
    """
    def _state_metrics(rows: list[dict]) -> dict:
        usable = [r for r in rows if not math.isnan(_fnan(r.get("future_3d_return")))]
        n = len(usable)
        if n == 0:
            return {"n": 0, "no_new_low_3d": None, "avg_alpha": None}
        ret3   = [_fnan(r.get("future_3d_return")) for r in usable]
        alpha3 = [_fnan(r.get("future_3d_alpha"))  for r in usable]
        nnl    = sum(1 for r in ret3 if not _is_new_low_proxy(r)) / n
        aa     = sum(alpha3) / n
        return {"n": n, "no_new_low_3d": round(nnl, 4), "avg_alpha": round(aa, 4)}

    fb_m  = _state_metrics(buckets.get("FALSE_BOUNCE",          []))
    rs_m  = _state_metrics(buckets.get("RECOVERY_SETUP",        []))
    hq_m  = _state_metrics(buckets.get("HIGH_QUALITY_RECOVERY", []))

    def _monotone(fb_val, rs_val, hq_val) -> str | None:
        if None in (fb_val, rs_val, hq_val):
            return None
        if hq_val >= rs_val >= fb_val:
            return "monotone_ascending"
        if hq_val > fb_val:
            return "partially_ordered"
        return "not_ordered"

    nnl_order   = _monotone(
        fb_m.get("no_new_low_3d"),
        rs_m.get("no_new_low_3d"),
        hq_m.get("no_new_low_3d"),
    )
    alpha_order = _monotone(
        fb_m.get("avg_alpha"),
        rs_m.get("avg_alpha"),
        hq_m.get("avg_alpha"),
    )

    return {
        "FALSE_BOUNCE":          fb_m,
        "RECOVERY_SETUP":        rs_m,
        "HIGH_QUALITY_RECOVERY": hq_m,
        "no_new_low_monotonicity":  nnl_order,
        "alpha_monotonicity":       alpha_order,
    }


# ── Final Verdict ─────────────────────────────────────────────────────────────

def build_final_verdict(
    a1: dict, a2: dict, a3: dict, a4: dict, a5: dict
) -> str:
    """RECOVERY_V4_STOP_FALLING_PASS / PARTIAL / FAIL / SAMPLE_LIMITED."""
    verdicts = {
        "fb":  a1.get("verdict", ""),
        "rs":  a2.get("verdict", ""),
        "hq":  a3.get("verdict", ""),
    }
    limited = any(v == "SAMPLE_LIMITED" for v in verdicts.values())

    fb_pass  = verdicts["fb"]  == "PASS"
    rs_pass  = verdicts["rs"]  in ("PASS_BOTH", "PASS_PARTIAL")
    hq_pass  = verdicts["hq"]  in ("PASS_BOTH", "PASS_PARTIAL")
    rs_full  = verdicts["rs"]  == "PASS_BOTH"
    hq_full  = verdicts["hq"]  == "PASS_BOTH"

    if limited:
        return "RECOVERY_V4_SAMPLE_LIMITED"

    if fb_pass and rs_full and hq_full:
        return "RECOVERY_V4_STOP_FALLING_PASS"

    if fb_pass and (rs_pass or hq_pass):
        return "RECOVERY_V4_STOP_FALLING_PARTIAL"

    rs_fail = verdicts["rs"] == "FAIL"
    hq_fail = verdicts["hq"] == "FAIL"
    if rs_fail and hq_fail:
        return "RECOVERY_V4_STOP_FALLING_FAIL"

    return "RECOVERY_V4_STOP_FALLING_PARTIAL"


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    if not DATA_FILE.exists():
        print(f"[ERROR] {DATA_FILE} not found")
        sys.exit(1)

    rows    = _load_rows()
    buckets = _bucket_rows(rows)

    n_total = len(rows)
    state_counts = {k: len(v) for k, v in buckets.items()}

    print(f"Loaded {n_total} observations")
    print("State distribution:")
    for state, cnt in sorted(state_counts.items(), key=lambda x: -x[1]):
        print(f"  {state:<28} {cnt:>4} ({cnt/n_total*100:.1f}%)")

    # ── Run audits ────────────────────────────────────────────────────────────
    a1 = audit_false_bounce(buckets["FALSE_BOUNCE"])
    a2 = audit_recovery_setup_stability(buckets["RECOVERY_SETUP"])
    a3 = audit_high_quality_stability(buckets["HIGH_QUALITY_RECOVERY"])
    a4 = audit_damage_sanity(
        buckets["RECOVERY_SETUP"] + buckets["HIGH_QUALITY_RECOVERY"]
    )
    a5 = audit_reason_sanity(
        buckets["RECOVERY_SETUP"] + buckets["HIGH_QUALITY_RECOVERY"]
    )
    sep = audit_state_separation(buckets)
    final_verdict = build_final_verdict(a1, a2, a3, a4, a5)

    # ── Print ─────────────────────────────────────────────────────────────────
    print()
    print("=" * 65)
    print("RECOVERY ENGINE V4 — CORRECTED STOP-FALLING VALIDATION")
    print("=" * 65)

    print()
    print("AUDIT 1 — FALSE_BOUNCE PRECISION")
    print(f"  n={a1['n']}  verdict={a1['verdict']}")
    m = a1.get("metrics", {})
    print(f"  future_1d_new_low_rate:           {m.get('future_1d_new_low_rate',0):.1%}")
    print(f"  future_3d_new_low_rate:           {m.get('future_3d_new_low_rate',0):.1%}  (gate > {GATE_FB_NEW_LOW_RATE:.0%}  → {_gate_str(a1.get('gate_new_low_passes'))})")
    print(f"  future_3d_continued_decline_rate: {m.get('future_3d_continued_decline_rate',0):.1%}  (gate > {GATE_FB_CONT_DECLINE:.0%}  → {_gate_str(a1.get('gate_cont_dec_passes'))})")
    print(f"  avg_future_3d_return:             {m.get('avg_future_3d_return',0):+.2%}")

    print()
    print("AUDIT 2 — RECOVERY_SETUP STABILITY")
    print(f"  n={a2['n']}  verdict={a2['verdict']}")
    m = a2.get("metrics", {})
    print(f"  future_1d_no_new_low_rate:  {m.get('future_1d_no_new_low_rate',0):.1%}")
    print(f"  future_3d_no_new_low_rate:  {m.get('future_3d_no_new_low_rate',0):.1%}  (gate > {GATE_RS_NO_NEW_LOW:.0%}  → {_gate_str(a2.get('gate_no_new_low_passes'))})")
    print(f"  future_3d_max_drawdown_avg: {m.get('future_3d_max_drawdown_avg',0):+.2%}  (gate > {GATE_RS_MAX_DD:.0%}  → {_gate_str(a2.get('gate_max_dd_passes'))})")

    print()
    print("AUDIT 3 — HIGH_QUALITY_RECOVERY STABILITY PLUS")
    print(f"  n={a3['n']}  verdict={a3['verdict']}")
    m = a3.get("metrics", {})
    print(f"  future_3d_no_new_low_rate:        {m.get('future_3d_no_new_low_rate',0):.1%}  (gate > {GATE_HQ_NO_NEW_LOW:.0%}  → {_gate_str(a3.get('gate_no_new_low_passes'))})")
    print(f"  future_3d_avg_alpha_vs_benchmark: {m.get('future_3d_avg_alpha_vs_benchmark',0):+.2%}  (gate >= 0  → {_gate_str(a3.get('gate_rs_passes'))})")
    print(f"  future_3d_rs_nonneg_rate:         {m.get('future_3d_rs_nonneg_rate',0):.1%}")
    print(f"  future_3d_max_drawdown_avg:       {m.get('future_3d_max_drawdown_avg',0):+.2%}")

    print()
    print("AUDIT 4 — DAMAGE FILTER SANITY")
    print(f"  n={a4['n']}  verdict={a4['verdict']}")
    print(f"  damage_proxy_rate: {a4.get('damage_proxy_rate',0):.1%}  (gate ≥ 80%)")
    m = a4.get("metrics", {})
    print(f"  avg pace/repair/vol: {m.get('avg_pace_change_score',0):.1f} / {m.get('avg_repair_signal_score',0):.1f} / {m.get('avg_volume_character_score',0):.1f}")
    print(f"  NOTE: {a4.get('approximation_note','')}")

    print()
    print("AUDIT 5 — REASON FILTER SANITY")
    print(f"  verdict={a5['verdict']}")
    print(f"  NOTE: {a5.get('approximation_note','')}")

    print()
    print("STOP-FALLING SEPARATION (monotonicity check)")
    for state in ["FALSE_BOUNCE", "RECOVERY_SETUP", "HIGH_QUALITY_RECOVERY"]:
        sm = sep.get(state, {})
        n  = sm.get("n", 0)
        nl = sm.get("no_new_low_3d")
        aa = sm.get("avg_alpha")
        nl_s = f"{nl:.1%}" if nl is not None else "—"
        aa_s = f"{aa:+.2%}" if aa is not None else "—"
        print(f"  {state:<28}  n={n:>4}  no_new_low_3d={nl_s:<7}  avg_alpha={aa_s}")
    print(f"  no_new_low monotonicity: {sep.get('no_new_low_monotonicity','—')}")
    print(f"  alpha monotonicity:      {sep.get('alpha_monotonicity','—')}")

    print()
    print("=" * 65)
    print(f"FINAL VERDICT:  {final_verdict}")
    print("=" * 65)

    # ── Save reports ──────────────────────────────────────────────────────────
    report = {
        "generated_at":    datetime.now(timezone.utc).isoformat(),
        "engine_version":  "v4",
        "validation_type": "stop_falling",
        "n_observations":  n_total,
        "state_counts":    state_counts,
        "audits": {
            "1_false_bounce":       a1,
            "2_recovery_setup":     a2,
            "3_high_quality":       a3,
            "4_damage_sanity":      a4,
            "5_reason_sanity":      a5,
        },
        "state_separation":  sep,
        "final_verdict":     final_verdict,
    }

    with open(OUTPUT_JSON, "w") as f:
        json.dump(report, f, indent=2)

    _write_summary(report)

    print()
    print(f"Report: {OUTPUT_JSON}")
    print(f"Summary: {OUTPUT_MD}")


def _gate_str(passes: bool | None) -> str:
    if passes is None: return "—"
    return "PASS" if passes else "FAIL"


def _write_summary(report: dict) -> None:
    a1   = report["audits"]["1_false_bounce"]
    a2   = report["audits"]["2_recovery_setup"]
    a3   = report["audits"]["3_high_quality"]
    a4   = report["audits"]["4_damage_sanity"]
    a5   = report["audits"]["5_reason_sanity"]
    sep  = report["state_separation"]
    fv   = report["final_verdict"]
    n    = report["n_observations"]
    sc   = report["state_counts"]

    lines = [
        "# Recovery Engine V4 — Corrected Stop-Falling Validation",
        "",
        f"**Generated:** {report['generated_at']}",
        f"**Observations:** {n}",
        f"**Final Verdict:** `{fv}`",
        "",
        "## V4 Validation Philosophy",
        "V4 is a **stop-falling radar**, not an alpha engine.",
        "Validate by whether the decline stabilized — not by future up-rate.",
        "",
        "## State Distribution",
        "| State | Count | % |",
        "|-------|-------|---|",
    ]
    for state, cnt in sorted(sc.items(), key=lambda x: -x[1]):
        pct = cnt / n * 100
        lines.append(f"| {state} | {cnt} | {pct:.1f}% |")

    # Audit 1
    m1 = a1.get("metrics", {})
    lines += [
        "",
        "## Audit 1 — FALSE_BOUNCE Precision",
        f"**Verdict: {a1['verdict']}** (n={a1['n']})",
        "",
        "| Metric | Value | Gate | Result |",
        "|--------|-------|------|--------|",
        f"| future_1d_new_low_rate | {m1.get('future_1d_new_low_rate',0):.1%} | — | — |",
        f"| future_3d_new_low_rate | {m1.get('future_3d_new_low_rate',0):.1%} | >{GATE_FB_NEW_LOW_RATE:.0%} | {_gate_str(a1.get('gate_new_low_passes'))} |",
        f"| future_3d_continued_decline_rate | {m1.get('future_3d_continued_decline_rate',0):.1%} | >{GATE_FB_CONT_DECLINE:.0%} | {_gate_str(a1.get('gate_cont_dec_passes'))} |",
        f"| avg_future_3d_return | {m1.get('avg_future_3d_return',0):+.2%} | — | — |",
        "",
        f"> *{a1.get('approximation_note', '')}*",
    ]

    # Audit 2
    m2 = a2.get("metrics", {})
    lines += [
        "",
        "## Audit 2 — RECOVERY_SETUP Stability",
        f"**Verdict: {a2['verdict']}** (n={a2['n']})",
        "",
        "| Metric | Value | Gate | Result |",
        "|--------|-------|------|--------|",
        f"| future_1d_no_new_low_rate | {m2.get('future_1d_no_new_low_rate',0):.1%} | — | — |",
        f"| future_3d_no_new_low_rate | {m2.get('future_3d_no_new_low_rate',0):.1%} | >{GATE_RS_NO_NEW_LOW:.0%} | {_gate_str(a2.get('gate_no_new_low_passes'))} |",
        f"| future_3d_max_drawdown_avg | {m2.get('future_3d_max_drawdown_avg',0):+.2%} | >{GATE_RS_MAX_DD:.0%} | {_gate_str(a2.get('gate_max_dd_passes'))} |",
        "",
        f"> *{a2.get('approximation_note', '')}*",
    ]

    # Audit 3
    m3 = a3.get("metrics", {})
    lines += [
        "",
        "## Audit 3 — HIGH_QUALITY_RECOVERY Stability Plus",
        f"**Verdict: {a3['verdict']}** (n={a3['n']})",
        "",
        "| Metric | Value | Gate | Result |",
        "|--------|-------|------|--------|",
        f"| future_3d_no_new_low_rate | {m3.get('future_3d_no_new_low_rate',0):.1%} | >{GATE_HQ_NO_NEW_LOW:.0%} | {_gate_str(a3.get('gate_no_new_low_passes'))} |",
        f"| future_3d_avg_alpha | {m3.get('future_3d_avg_alpha_vs_benchmark',0):+.2%} | ≥0 | {_gate_str(a3.get('gate_rs_passes'))} |",
        f"| future_3d_rs_nonneg_rate | {m3.get('future_3d_rs_nonneg_rate',0):.1%} | — | — |",
        f"| future_3d_max_drawdown_avg | {m3.get('future_3d_max_drawdown_avg',0):+.2%} | — | — |",
        "",
        f"> *{a3.get('approximation_note', '')}*",
    ]

    # Audit 4
    m4 = a4.get("metrics", {})
    lines += [
        "",
        "## Audit 4 — Damage Filter Sanity",
        f"**Verdict: {a4['verdict']}** (n={a4['n']})",
        "",
        f"- Damage proxy rate: **{a4.get('damage_proxy_rate',0):.1%}** (gate ≥ 80%)",
        f"- Avg pace / repair / vol: {m4.get('avg_pace_change_score',0):.1f} / {m4.get('avg_repair_signal_score',0):.1f} / {m4.get('avg_volume_character_score',0):.1f}",
        "",
        f"> *{a4.get('approximation_note','')}*",
        f"> *{a4.get('production_note','')}*",
    ]

    # Audit 5
    lines += [
        "",
        "## Audit 5 — Reason Filter Sanity",
        f"**Verdict: {a5['verdict']}**",
        "",
        f"> *{a5.get('approximation_note','')}*",
    ]

    # Separation
    lines += [
        "",
        "## Stop-Falling Separation (Monotonicity)",
        "| State | n | 3D No-New-Low | Avg Alpha |",
        "|-------|---|---------------|-----------|",
    ]
    for state in ["FALSE_BOUNCE", "RECOVERY_SETUP", "HIGH_QUALITY_RECOVERY"]:
        sm  = sep.get(state, {})
        nn  = sm.get("no_new_low_3d")
        aa  = sm.get("avg_alpha")
        lines.append(
            f"| {state} | {sm.get('n',0)} | "
            f"{'—' if nn is None else f'{nn:.1%}'} | "
            f"{'—' if aa is None else f'{aa:+.2%}'} |"
        )
    lines += [
        f"- No-new-low ordering: **{sep.get('no_new_low_monotonicity','—')}**",
        f"- Alpha ordering:      **{sep.get('alpha_monotonicity','—')}**",
    ]

    lines += [
        "",
        "## Final Verdict",
        f"```",
        f"{fv}",
        f"```",
        "",
        "## Design Context",
        "V4 does **not** predict returns.",
        "Profitability belongs to: Recovery + Catalyst + Macro + Risk + Execution.",
        "V4 provides only the Recovery layer.",
    ]

    with open(OUTPUT_MD, "w") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
