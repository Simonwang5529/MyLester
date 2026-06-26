"""Recovery Engine — Final Validation Framework.

Objective:
    Validate whether Recovery can distinguish TRUE REPAIR from FALSE BOUNCE.
    This is the operational readiness gate for the Recovery Engine.

    NOT: "Can Recovery make money?"
    YES: "Can Recovery correctly classify repair vs false bounce?"

    Profitability = Recovery + Catalyst + Macro + Risk + Execution combined.

Five audits:

1. False Bounce Precision
   PRIMARY test. When Recovery says FALSE_BOUNCE, does price continue declining?
   Gate: continued_decline_rate_3d > 60%

2. Confirmed Recovery Precision
   When Recovery says CONFIRMED_RECOVERY, does price actually go up?
   Gate: up_rate_3d > 60%

3. Early Recovery Lead Time
   When Recovery says EARLY_RECOVERY, how long until CONFIRMED_RECOVERY?
   Flag: transition_rate < 30% means EARLY_RECOVERY is noise.

4. Decline Classification Utility
   Do different decline origins (macro/sector/earnings/panic/...) have
   meaningfully different recovery rates? If yes, world model is informative.

5. World Model Ablation
   OHLCV-only (V1) vs OHLCV + World Model (V2).
   Compare: FALSE_BOUNCE precision, CONFIRMED_RECOVERY precision, EARLY transition rate.
   Gate: V2 must outperform V1.

Final Verdict:
    RECOVERY_ENGINE_PASS          — all three gates pass
    RECOVERY_ENGINE_PARTIAL       — 2/3 gates pass
    RECOVERY_ENGINE_FAIL          — ≤1 gate passes
    RECOVERY_ENGINE_SAMPLE_LIMITED — insufficient sample size

Pass condition (RECOVERY_ENGINE_PASS):
    false_bounce_precision_3d > 60%
    AND confirmed_recovery_up_rate_3d > 60%
    AND world_model_ablation_positive = True

Row schema (each row is one scored candidate):

    ticker                  str
    date                    str (ISO YYYY-MM-DD)

    # V1: OHLCV-only run
    ohlcv_status            str   FALSE_BOUNCE | EARLY_RECOVERY |
                                  CONFIRMED_RECOVERY | OVEREXTENDED_RECOVERY |
                                  NO_TRADE
    ohlcv_decline_origin    str   panic | event_driven | macro | sector |
                                  gradual_idiosyncratic | unknown
    ohlcv_score             float 0–100

    # V2: WM-enhanced run
    wm_status               str   same set as ohlcv_status
    wm_decline_origin       str   earnings | guidance | regulatory | macro |
                                  sector | panic | unknown
    wm_score                float 0–100
    wm_source               str   "world_model" | "ohlcv_inferred"

    # World model fields
    repair_stage_confirmed  bool
    direction_shift_detected bool
    memory_stance           str

    # Forward outcomes (hindsight)
    future_1d_return        float
    future_3d_return        float
    future_5d_return        float   (diagnostic only)

    # For Audit 3 (lead time): optional transition tracking
    days_to_confirmed       int | None   days from EARLY_RECOVERY until
                                         engine first outputs CONFIRMED_RECOVERY
                                         for the same ticker. None if transition
                                         never occurred within the window.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

# ── Thresholds ────────────────────────────────────────────────────────────────

FALSE_BOUNCE_PRECISION_GATE: float = 0.60     # continued_decline_rate_3d must exceed this
CONFIRMED_RECOVERY_PRECISION_GATE: float = 0.60  # up_rate_3d must exceed this
EARLY_TRANSITION_NOISE_THRESHOLD: float = 0.30   # below this → EARLY_RECOVERY is noise
MIN_SAMPLE_SIZE: int = 5                          # below this → unreliable
CLASSIFICATION_DISPERSION_THRESHOLD: float = 0.15  # spread in recovery rates = WM is useful


# ── Audit 1: False Bounce Precision ──────────────────────────────────────────

def compute_false_bounce_precision(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Measure 3D continuation rate after FALSE_BOUNCE classification (V2/WM status).

    A FALSE_BOUNCE is confirmed when future_3d_return < 0 (bounce failed to hold).
    Primary gate: continued_decline_rate_3d > 60%

    Also reports 1D and 5D continuation for diagnostic context.
    """
    if not rows:
        return _empty_audit("false_bounce_precision")

    fb_rows = [r for r in rows if r.get("wm_status") == "FALSE_BOUNCE"]
    n = len(fb_rows)

    if n == 0:
        return {
            "audit": "false_bounce_precision",
            "total_rows": len(rows),
            "false_bounce_count": 0,
            "error": "no_FALSE_BOUNCE_rows_found",
        }

    continued_1d = sum(1 for r in fb_rows if (r.get("future_1d_return") or 0.0) < 0.0)
    continued_3d = sum(1 for r in fb_rows if (r.get("future_3d_return") or 0.0) < 0.0)
    continued_5d = sum(1 for r in fb_rows if (r.get("future_5d_return") or 0.0) < 0.0)

    rate_3d = round(continued_3d / n, 4)
    gate_passed = n >= MIN_SAMPLE_SIZE and rate_3d > FALSE_BOUNCE_PRECISION_GATE

    return {
        "audit": "false_bounce_precision",
        "total_rows": len(rows),
        "false_bounce_count": n,
        "continued_decline_rate_1d": round(continued_1d / n, 4),
        "continued_decline_rate_3d": rate_3d,
        "continued_decline_rate_5d": round(continued_5d / n, 4),
        "avg_future_3d_return": _r(_mean([r.get("future_3d_return", 0.0) for r in fb_rows])),
        "gate_passed": gate_passed,
        "gate_threshold": FALSE_BOUNCE_PRECISION_GATE,
        "reliable": n >= MIN_SAMPLE_SIZE,
        "interpretation": (
            "FALSE_BOUNCE classification is precise — continued decline confirmed"
            if gate_passed
            else (
                "insufficient_sample_size"
                if n < MIN_SAMPLE_SIZE
                else "FALSE_BOUNCE precision below gate — review signal calibration"
            )
        ),
    }


# ── Audit 2: Confirmed Recovery Precision ────────────────────────────────────

def compute_confirmed_recovery_precision(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Measure 3D up rate after CONFIRMED_RECOVERY classification.

    A CONFIRMED_RECOVERY is validated when future_3d_return > 0.
    Gate: up_rate_3d > 60%

    Also reports 1D and 5D for diagnostic context.
    """
    if not rows:
        return _empty_audit("confirmed_recovery_precision")

    cr_rows = [r for r in rows if r.get("wm_status") == "CONFIRMED_RECOVERY"]
    n = len(cr_rows)

    if n == 0:
        return {
            "audit": "confirmed_recovery_precision",
            "total_rows": len(rows),
            "confirmed_recovery_count": 0,
            "error": "no_CONFIRMED_RECOVERY_rows_found",
        }

    up_1d = sum(1 for r in cr_rows if (r.get("future_1d_return") or 0.0) > 0.0)
    up_3d = sum(1 for r in cr_rows if (r.get("future_3d_return") or 0.0) > 0.0)
    up_5d = sum(1 for r in cr_rows if (r.get("future_5d_return") or 0.0) > 0.0)

    rate_3d = round(up_3d / n, 4)
    gate_passed = n >= MIN_SAMPLE_SIZE and rate_3d > CONFIRMED_RECOVERY_PRECISION_GATE

    return {
        "audit": "confirmed_recovery_precision",
        "total_rows": len(rows),
        "confirmed_recovery_count": n,
        "up_rate_1d": round(up_1d / n, 4),
        "up_rate_3d": rate_3d,
        "up_rate_5d": round(up_5d / n, 4),
        "avg_future_3d_return": _r(_mean([r.get("future_3d_return", 0.0) for r in cr_rows])),
        "gate_passed": gate_passed,
        "gate_threshold": CONFIRMED_RECOVERY_PRECISION_GATE,
        "reliable": n >= MIN_SAMPLE_SIZE,
        "interpretation": (
            "CONFIRMED_RECOVERY classification is precise — upward continuation confirmed"
            if gate_passed
            else (
                "insufficient_sample_size"
                if n < MIN_SAMPLE_SIZE
                else "CONFIRMED_RECOVERY precision below gate — review confirmation thresholds"
            )
        ),
    }


# ── Audit 3: Early Recovery Lead Time ────────────────────────────────────────

def compute_early_recovery_lead_time(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Measure how often EARLY_RECOVERY transitions to CONFIRMED_RECOVERY.

    Uses `days_to_confirmed` field in each row (None = no transition observed
    within the tracked window).

    Metrics:
        transition_rate        — fraction of EARLY_RECOVERY rows that eventually
                                 became CONFIRMED_RECOVERY
        median_days_to_confirm — median days_to_confirmed for successful transitions
        avg_days_to_confirm    — average for context

    Flag: transition_rate < 30% → EARLY_RECOVERY is noise.
    """
    if not rows:
        return _empty_audit("early_recovery_lead_time")

    er_rows = [r for r in rows if r.get("wm_status") == "EARLY_RECOVERY"]
    n = len(er_rows)

    if n == 0:
        return {
            "audit": "early_recovery_lead_time",
            "total_rows": len(rows),
            "early_recovery_count": 0,
            "error": "no_EARLY_RECOVERY_rows_found",
        }

    transitioned = [r for r in er_rows if r.get("days_to_confirmed") is not None]
    t = len(transitioned)
    transition_rate = round(t / n, 4)
    is_noise = transition_rate < EARLY_TRANSITION_NOISE_THRESHOLD

    days_list = sorted(r["days_to_confirmed"] for r in transitioned)
    median_days = _median(days_list)
    avg_days = _r(_mean([float(d) for d in days_list]))

    return {
        "audit": "early_recovery_lead_time",
        "total_rows": len(rows),
        "early_recovery_count": n,
        "transitioned_to_confirmed_count": t,
        "transition_rate": transition_rate,
        "transition_noise_threshold": EARLY_TRANSITION_NOISE_THRESHOLD,
        "is_noise_flag": is_noise,
        "median_days_to_confirm": median_days,
        "avg_days_to_confirm": avg_days,
        "reliable": n >= MIN_SAMPLE_SIZE,
        "interpretation": (
            "insufficient_sample_size"
            if n < MIN_SAMPLE_SIZE
            else (
                "EARLY_RECOVERY is likely noise — most do not progress to CONFIRMED"
                if is_noise
                else "EARLY_RECOVERY has meaningful lead-time signal"
            )
        ),
    }


def _median(sorted_values: list) -> float | None:
    n = len(sorted_values)
    if n == 0:
        return None
    mid = n // 2
    if n % 2 == 1:
        return float(sorted_values[mid])
    return round((sorted_values[mid - 1] + sorted_values[mid]) / 2.0, 4)


# ── Audit 4: Decline Classification Utility ──────────────────────────────────

def compute_decline_classification_utility(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Measure recovery success rate by decline origin type.

    Recovery "success" at 3D = future_3d_return > 0 for rows that are
    EARLY_RECOVERY or CONFIRMED_RECOVERY.

    If different decline types have meaningfully different recovery rates
    (spread >= 15pp), the decline classification is informative.

    Uses wm_decline_origin (world model enriched). For rows with ohlcv_inferred
    source, falls back to ohlcv_decline_origin.
    """
    if not rows:
        return _empty_audit("decline_classification_utility")

    # Only rows that were surfaced as recoveries (not NO_TRADE / FALSE_BOUNCE)
    recovery_rows = [
        r for r in rows
        if r.get("wm_status") in {"EARLY_RECOVERY", "CONFIRMED_RECOVERY"}
    ]

    if not recovery_rows:
        return {
            "audit": "decline_classification_utility",
            "total_rows": len(rows),
            "recovery_candidate_count": 0,
            "error": "no_recovery_candidate_rows_found",
        }

    # Group by decline origin
    by_origin: dict[str, list[dict]] = defaultdict(list)
    for r in recovery_rows:
        origin = str(r.get("wm_decline_origin") or r.get("ohlcv_decline_origin") or "unknown")
        by_origin[origin].append(r)

    origin_stats: dict[str, dict] = {}
    rates: list[float] = []

    for origin, group in by_origin.items():
        n = len(group)
        up_3d = sum(1 for r in group if (r.get("future_3d_return") or 0.0) > 0.0)
        rate = round(up_3d / n, 4)
        origin_stats[origin] = {
            "count": n,
            "up_3d_count": up_3d,
            "recovery_rate_3d": rate,
            "reliable": n >= MIN_SAMPLE_SIZE,
        }
        if n >= MIN_SAMPLE_SIZE:
            rates.append(rate)

    dispersion = round(max(rates) - min(rates), 4) if len(rates) >= 2 else None
    classification_is_useful = dispersion is not None and dispersion >= CLASSIFICATION_DISPERSION_THRESHOLD

    return {
        "audit": "decline_classification_utility",
        "total_rows": len(rows),
        "recovery_candidate_count": len(recovery_rows),
        "by_origin": origin_stats,
        "recovery_rate_dispersion": dispersion,
        "dispersion_threshold": CLASSIFICATION_DISPERSION_THRESHOLD,
        "classification_is_useful": classification_is_useful,
        "interpretation": (
            "insufficient_sample_size_across_origins"
            if dispersion is None
            else (
                f"Decline origin is informative — {dispersion:.0%} spread across types"
                if classification_is_useful
                else "Decline origin adds little differentiation — all types recover at similar rates"
            )
        ),
    }


# ── Audit 5: World Model Ablation ────────────────────────────────────────────

def compute_world_model_ablation(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare OHLCV-only (V1) vs OHLCV + World Model (V2).

    Compares three metrics:
        false_bounce_precision   — % of FALSE_BOUNCE where future_3d < 0
        confirmed_recovery_precision — % of CONFIRMED_RECOVERY where future_3d > 0
        early_transition_rate    — % of EARLY_RECOVERY that transitioned to CONFIRMED

    V2 is considered positive if it outperforms V1 on at least 2 of 3 metrics
    AND does not regress on any metric by more than 5pp.
    """
    if not rows:
        return _empty_audit("world_model_ablation")

    def _fb_precision(status_key: str) -> dict[str, Any]:
        fb = [r for r in rows if r.get(status_key) == "FALSE_BOUNCE"]
        n = len(fb)
        if n == 0:
            return {"sample_size": 0, "precision": None, "reliable": False}
        confirmed = sum(1 for r in fb if (r.get("future_3d_return") or 0.0) < 0.0)
        return {
            "sample_size": n,
            "precision": round(confirmed / n, 4),
            "reliable": n >= MIN_SAMPLE_SIZE,
        }

    def _cr_precision(status_key: str) -> dict[str, Any]:
        cr = [r for r in rows if r.get(status_key) == "CONFIRMED_RECOVERY"]
        n = len(cr)
        if n == 0:
            return {"sample_size": 0, "precision": None, "reliable": False}
        up = sum(1 for r in cr if (r.get("future_3d_return") or 0.0) > 0.0)
        return {
            "sample_size": n,
            "precision": round(up / n, 4),
            "reliable": n >= MIN_SAMPLE_SIZE,
        }

    def _early_transition_rate(status_key: str) -> dict[str, Any]:
        er = [r for r in rows if r.get(status_key) == "EARLY_RECOVERY"]
        n = len(er)
        if n == 0:
            return {"sample_size": 0, "rate": None, "reliable": False}
        transitioned = sum(1 for r in er if r.get("days_to_confirmed") is not None)
        return {
            "sample_size": n,
            "rate": round(transitioned / n, 4),
            "reliable": n >= MIN_SAMPLE_SIZE,
        }

    v1_fb = _fb_precision("ohlcv_status")
    v2_fb = _fb_precision("wm_status")
    v1_cr = _cr_precision("ohlcv_status")
    v2_cr = _cr_precision("wm_status")
    v1_et = _early_transition_rate("ohlcv_status")
    v2_et = _early_transition_rate("wm_status")

    REGRESS_TOLERANCE = 0.05

    def _lift(v1: dict, v2: dict, key: str = "precision") -> float | None:
        a = v1.get(key)
        b = v2.get(key)
        if a is None or b is None or not v1.get("reliable") or not v2.get("reliable"):
            return None
        return round(b - a, 4)

    fb_lift = _lift(v1_fb, v2_fb, "precision")
    cr_lift = _lift(v1_cr, v2_cr, "precision")
    et_lift = _lift(v1_et, v2_et, "rate")

    # Count improvements and regressions
    lifts = [l for l in [fb_lift, cr_lift, et_lift] if l is not None]
    improvements = sum(1 for l in lifts if l > 0)
    regressions = sum(1 for l in lifts if l < -REGRESS_TOLERANCE)

    wm_positive = len(lifts) >= 2 and improvements >= 2 and regressions == 0

    return {
        "audit": "world_model_ablation",
        "total_rows": len(rows),
        "v1_ohlcv_only": {
            "false_bounce_precision": v1_fb,
            "confirmed_recovery_precision": v1_cr,
            "early_transition_rate": v1_et,
        },
        "v2_ohlcv_plus_wm": {
            "false_bounce_precision": v2_fb,
            "confirmed_recovery_precision": v2_cr,
            "early_transition_rate": v2_et,
        },
        "lifts": {
            "false_bounce_precision_lift": fb_lift,
            "confirmed_recovery_precision_lift": cr_lift,
            "early_transition_rate_lift": et_lift,
        },
        "metrics_with_lift": improvements,
        "metrics_with_regression": regressions,
        "comparable_metrics": len(lifts),
        "wm_ablation_positive": wm_positive,
        "regression_tolerance": REGRESS_TOLERANCE,
        "interpretation": (
            "insufficient_sample_size_for_ablation"
            if len(lifts) < 2
            else (
                f"WM improves {improvements}/{len(lifts)} comparable metrics with no regressions — ablation positive"
                if wm_positive
                else f"WM does not clearly outperform OHLCV-only ({improvements}/{len(lifts)} improved, {regressions} regressed)"
            )
        ),
    }


# ── Full report ───────────────────────────────────────────────────────────────

def build_final_validation_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Run all five audits and return a combined report."""
    return {
        "total_rows": len(rows),
        "false_bounce_precision": compute_false_bounce_precision(rows),
        "confirmed_recovery_precision": compute_confirmed_recovery_precision(rows),
        "early_recovery_lead_time": compute_early_recovery_lead_time(rows),
        "decline_classification_utility": compute_decline_classification_utility(rows),
        "world_model_ablation": compute_world_model_ablation(rows),
    }


# ── Verdict ───────────────────────────────────────────────────────────────────

def build_final_verdict(report: dict[str, Any]) -> dict[str, Any]:
    """Determine Recovery Engine operational readiness.

    Three hard gates:
    1. false_bounce_precision.gate_passed  (continued_decline_rate_3d > 60%)
    2. confirmed_recovery_precision.gate_passed  (up_rate_3d > 60%)
    3. world_model_ablation.wm_ablation_positive

    Verdicts:
        RECOVERY_ENGINE_PASS          — all three gates pass
        RECOVERY_ENGINE_PARTIAL       — exactly 2 of 3 gates pass
        RECOVERY_ENGINE_FAIL          — 0 or 1 gate passes
        RECOVERY_ENGINE_SAMPLE_LIMITED — any required audit has insufficient sample
    """
    fb = report.get("false_bounce_precision", {})
    cr = report.get("confirmed_recovery_precision", {})
    ablation = report.get("world_model_ablation", {})

    # Check for sample limitation
    fb_limited = not fb.get("reliable", False) and fb.get("false_bounce_count", 0) < MIN_SAMPLE_SIZE
    cr_limited = not cr.get("reliable", False) and cr.get("confirmed_recovery_count", 0) < MIN_SAMPLE_SIZE

    if fb_limited or cr_limited:
        return {
            "final_verdict": "RECOVERY_ENGINE_SAMPLE_LIMITED",
            "gates": {
                "false_bounce_precision_gate": fb.get("gate_passed", False),
                "confirmed_recovery_precision_gate": cr.get("gate_passed", False),
                "world_model_ablation_positive": ablation.get("wm_ablation_positive", False),
            },
            "gates_passed": 0,
            "reason": "Insufficient sample size for primary precision audits",
            "notes": [
                "Collect more replay data before drawing final conclusions.",
                f"false_bounce_count={fb.get('false_bounce_count', 0)}, min_required={MIN_SAMPLE_SIZE}",
                f"confirmed_recovery_count={cr.get('confirmed_recovery_count', 0)}, min_required={MIN_SAMPLE_SIZE}",
            ],
            "proceed_to_next_layer": False,
        }

    gate_fb = fb.get("gate_passed", False)
    gate_cr = cr.get("gate_passed", False)
    gate_ablation = ablation.get("wm_ablation_positive", False)

    gates_passed = sum([gate_fb, gate_cr, gate_ablation])

    if gates_passed == 3:
        verdict = "RECOVERY_ENGINE_PASS"
    elif gates_passed == 2:
        verdict = "RECOVERY_ENGINE_PARTIAL"
    else:
        verdict = "RECOVERY_ENGINE_FAIL"

    # Lead time advisory
    lead_time = report.get("early_recovery_lead_time", {})
    early_is_noise = lead_time.get("is_noise_flag", False)

    # Classification utility advisory
    classification = report.get("decline_classification_utility", {})
    classification_useful = classification.get("classification_is_useful", False)

    notes = [
        "Return alpha is NOT a gate — classification precision is the primary measure.",
        "RECOVERY_ENGINE_PASS triggers transition to Catalyst Layer development.",
    ]
    if early_is_noise:
        notes.append("Advisory: EARLY_RECOVERY has low transition rate — consider raising EARLY threshold.")
    if not classification_useful:
        notes.append("Advisory: Decline classification shows low recovery-rate dispersion across types.")

    return {
        "final_verdict": verdict,
        "gates": {
            "false_bounce_precision_gate": gate_fb,
            "confirmed_recovery_precision_gate": gate_cr,
            "world_model_ablation_positive": gate_ablation,
        },
        "gates_passed": gates_passed,
        "advisory": {
            "early_recovery_is_noise": early_is_noise,
            "decline_classification_useful": classification_useful,
            "median_days_early_to_confirmed": lead_time.get("median_days_to_confirm"),
        },
        "notes": notes,
        "proceed_to_next_layer": verdict == "RECOVERY_ENGINE_PASS",
    }


# ── Helpers ───────────────────────────────────────────────────────────────────

def _empty_audit(name: str) -> dict[str, Any]:
    return {"audit": name, "total_rows": 0, "error": "no_rows_provided"}


def _mean(values: list) -> float | None:
    usable = [v for v in values if v is not None]
    return sum(usable) / len(usable) if usable else None


def _r(value: float | None, ndigits: int = 4) -> float | None:
    return None if value is None else round(value, ndigits)
