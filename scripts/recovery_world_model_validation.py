"""Recovery Engine — World Model Validation Framework.

Objective:
    Validate whether world-model information adds signal beyond price/volume.
    Do NOT evaluate alpha first.
    Evaluate classification quality first.

Four audits:

1. Decline Classification Change Audit
   Compare OHLCV-inferred vs world-model decline origin.
   Measure: classification_changed_rate.

2. False Bounce Precision Audit
   Compare OHLCV-only vs OHLCV+WM FALSE_BOUNCE precision.
   Measure: 3D continuation after FALSE_BOUNCE classification.

3. Recovery Stage Alignment
   Measure association between EARLY_RECOVERY / CONFIRMED_RECOVERY
   and TickerStage.REPAIR from the world model.

4. News Recovery Ablation
   Compare Recovery V1 (price only) vs Recovery V2 (price + WM).
   Measure: false_bounce_precision, recovery_recall, classification_stability.

Success Condition:
    World model must materially improve classification quality.
    Return alpha is NOT the primary gate.

Row schema (each row is one scored candidate at one point in time):

    ticker                  str
    date                    str (ISO YYYY-MM-DD)

    # OHLCV-only run (V1 / no world model)
    ohlcv_decline_origin    str   panic | event_driven | macro | sector |
                                  gradual_idiosyncratic | unknown
    ohlcv_status            str   FALSE_BOUNCE | EARLY_RECOVERY |
                                  CONFIRMED_RECOVERY | OVEREXTENDED_RECOVERY |
                                  NO_TRADE
    ohlcv_score             float 0–100

    # WM-enhanced run (V2)
    wm_decline_origin       str   earnings | guidance | regulatory | macro |
                                  sector | panic | unknown | ...
    wm_status               str   same set as ohlcv_status
    wm_score                float 0–100
    wm_source               str   "world_model" or "ohlcv_inferred"

    # World model fields
    wm_stage                str | None   TickerStage value: repair | exhaustion | ...
    repair_stage_confirmed  bool
    direction_shift_detected bool
    memory_stance           str   no_memory | skeptical | use_recent_events |
                                  use_outcome_history

    # Forward outcomes (known only in hindsight)
    future_1d_return        float
    future_3d_return        float
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

# Thresholds used across audits
REALIZED_RECOVERY_THRESHOLD: float = 0.02   # future_3d_return >= this = true recovery
FALSE_BOUNCE_CONFIRMED_THRESHOLD: float = 0.0   # future_3d_return < 0 = bounce failed
MIN_SAMPLE_SIZE: int = 5   # below this, precision/recall stats are unreliable
MATERIAL_PRECISION_LIFT: float = 0.05   # +5pp false-bounce precision = material
MATERIAL_CHANGE_RATE: float = 0.10   # >10% classification changes = WM is doing work
RECALL_DEGRADATION_TOLERANCE: float = 0.05   # V2 recall may drop up to 5pp and still pass


# ── Audit 1: Decline Classification Change ────────────────────────────────────

def compute_classification_change_audit(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare OHLCV-inferred vs world-model decline origin.

    Measures how often the world model changes the classification and what
    direction those changes go. A low change rate means the world model is
    either unavailable or confirms the OHLCV inference. A high change rate
    means the event context is materially correcting the price-structure guess.
    """
    if not rows:
        return _empty_audit("classification_change")

    total = len(rows)
    wm_primary_count = sum(1 for r in rows if r.get("wm_source") == "world_model")
    changed_count = sum(
        1 for r in rows
        if r.get("wm_source") == "world_model"
        and r.get("ohlcv_decline_origin") != r.get("wm_decline_origin")
    )

    # Breakdown: ohlcv_origin → wm_origin → count
    change_pairs: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    ohlcv_dist: dict[str, int] = defaultdict(int)
    wm_dist: dict[str, int] = defaultdict(int)

    for row in rows:
        o = str(row.get("ohlcv_decline_origin") or "unknown")
        w = str(row.get("wm_decline_origin") or "unknown")
        ohlcv_dist[o] += 1
        wm_dist[w] += 1
        if row.get("wm_source") == "world_model":
            change_pairs[o][w] += 1

    classification_changed_rate = round(changed_count / wm_primary_count, 4) if wm_primary_count else 0.0
    world_model_primary_rate = round(wm_primary_count / total, 4)

    return {
        "audit": "classification_change",
        "total_rows": total,
        "world_model_primary_rows": wm_primary_count,
        "world_model_primary_rate": world_model_primary_rate,
        "classification_changed_count": changed_count,
        "classification_changed_rate": classification_changed_rate,
        "agreement_rate": round(1.0 - classification_changed_rate, 4),
        "origin_distribution_ohlcv": dict(ohlcv_dist),
        "origin_distribution_wm": dict(wm_dist),
        "change_breakdown": {k: dict(v) for k, v in change_pairs.items()},
        "interpretation": (
            "WM is materially reclassifying decline origins"
            if classification_changed_rate >= MATERIAL_CHANGE_RATE
            else "WM is confirming OHLCV inference (or not frequently available)"
        ),
    }


# ── Audit 2: False Bounce Precision ──────────────────────────────────────────

def compute_false_bounce_precision_audit(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Measure 3D continuation after FALSE_BOUNCE classification.

    A FALSE_BOUNCE is confirmed when future_3d_return < 0 (the bounce failed
    to hold — price resumed declining). Higher precision = fewer false positives
    (we are not mislabeling genuine recoveries as false bounces).

    Compares OHLCV-only vs WM-enhanced precision.
    Also measures WM-introduced FALSE_BOUNCE: rows where OHLCV did not flag
    FALSE_BOUNCE but WM did — what is their precision?
    """
    if not rows:
        return _empty_audit("false_bounce_precision")

    ohlcv_fb = [r for r in rows if r.get("ohlcv_status") == "FALSE_BOUNCE"]
    wm_fb = [r for r in rows if r.get("wm_status") == "FALSE_BOUNCE"]
    wm_introduced_fb = [
        r for r in rows
        if r.get("wm_status") == "FALSE_BOUNCE"
        and r.get("ohlcv_status") != "FALSE_BOUNCE"
    ]
    wm_removed_fb = [
        r for r in rows
        if r.get("ohlcv_status") == "FALSE_BOUNCE"
        and r.get("wm_status") != "FALSE_BOUNCE"
    ]

    ohlcv_precision = _false_bounce_precision(ohlcv_fb)
    wm_precision = _false_bounce_precision(wm_fb)
    introduced_precision = _false_bounce_precision(wm_introduced_fb)

    # Average 3D return for FALSE_BOUNCE rows (should be negative if classification is correct)
    ohlcv_fb_avg_3d = _mean([r.get("future_3d_return", 0.0) for r in ohlcv_fb])
    wm_fb_avg_3d = _mean([r.get("future_3d_return", 0.0) for r in wm_fb])

    precision_lift = (
        round(wm_precision["precision"] - ohlcv_precision["precision"], 4)
        if ohlcv_precision["sample_size"] >= MIN_SAMPLE_SIZE
        and wm_precision["sample_size"] >= MIN_SAMPLE_SIZE
        else None
    )

    return {
        "audit": "false_bounce_precision",
        "total_rows": len(rows),
        "ohlcv_only": {
            **ohlcv_precision,
            "avg_future_3d_return": _r(ohlcv_fb_avg_3d),
        },
        "wm_enhanced": {
            **wm_precision,
            "avg_future_3d_return": _r(wm_fb_avg_3d),
        },
        "wm_introduced": introduced_precision,
        "wm_removed_false_bounce_count": len(wm_removed_fb),
        "precision_lift": precision_lift,
        "wm_improves_precision": (
            precision_lift is not None and precision_lift >= MATERIAL_PRECISION_LIFT
        ),
        "interpretation": _precision_interpretation(precision_lift),
    }


def _false_bounce_precision(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {"sample_size": 0, "confirmed_count": 0, "precision": 0.0, "reliable": False}
    confirmed = sum(
        1 for r in rows
        if (r.get("future_3d_return") or 0.0) < FALSE_BOUNCE_CONFIRMED_THRESHOLD
    )
    return {
        "sample_size": n,
        "confirmed_count": confirmed,
        "precision": round(confirmed / n, 4),
        "reliable": n >= MIN_SAMPLE_SIZE,
    }


def _precision_interpretation(lift: float | None) -> str:
    if lift is None:
        return "insufficient_sample_size_for_comparison"
    if lift >= MATERIAL_PRECISION_LIFT:
        return "WM materially improves false bounce precision"
    if lift > 0:
        return "WM improves precision but improvement is below material threshold"
    if lift == 0.0:
        return "WM does not change false bounce precision"
    return "WM reduces false bounce precision — investigate news signal calibration"


# ── Audit 3: Recovery Stage Alignment ────────────────────────────────────────

def compute_recovery_stage_alignment(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Measure association between engine recovery states and TickerStage.REPAIR.

    Two questions:
    1. When engine says CONFIRMED_RECOVERY or EARLY_RECOVERY, how often does
       the world model also show TickerStage.REPAIR?
    2. When world model shows TickerStage.REPAIR, how often does the engine
       agree (EARLY_RECOVERY or CONFIRMED_RECOVERY)?

    High alignment in both directions = the two signal sources are consistent.
    Low alignment = the engine is detecting recoveries the WM hasn't noticed yet
    (which is fine — price leads) or the WM is flagging repairs the price hasn't
    confirmed yet (also fine — WM leads).
    """
    if not rows:
        return _empty_audit("recovery_stage_alignment")

    recovery_states = {"EARLY_RECOVERY", "CONFIRMED_RECOVERY"}
    confirmed_only = {"CONFIRMED_RECOVERY"}

    # Rows where engine classifies as a recovery state
    engine_recovery = [r for r in rows if r.get("wm_status") in recovery_states]
    engine_confirmed = [r for r in rows if r.get("wm_status") in confirmed_only]
    engine_early = [r for r in rows if r.get("wm_status") == "EARLY_RECOVERY"]

    # Rows where WM shows repair stage
    wm_repair = [r for r in rows if r.get("repair_stage_confirmed") is True]

    # Q1: engine recovery rows that also have WM repair
    confirmed_with_wm_repair = sum(
        1 for r in engine_confirmed if r.get("repair_stage_confirmed")
    )
    early_with_wm_repair = sum(
        1 for r in engine_early if r.get("repair_stage_confirmed")
    )

    # Q2: WM repair rows that engine also classifies as recovery
    wm_repair_with_engine_recovery = sum(
        1 for r in wm_repair if r.get("wm_status") in recovery_states
    )

    # Full confusion matrix: engine_state × wm_repair
    confusion: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for row in rows:
        state = str(row.get("wm_status") or "NO_TRADE")
        repair_label = "repair" if row.get("repair_stage_confirmed") else "not_repair"
        confusion[state][repair_label] += 1

    def _rate(num: int, denom: int) -> float | None:
        return round(num / denom, 4) if denom >= MIN_SAMPLE_SIZE else None

    return {
        "audit": "recovery_stage_alignment",
        "total_rows": len(rows),
        "confirmed_recovery": {
            "count": len(engine_confirmed),
            "with_wm_repair_count": confirmed_with_wm_repair,
            "with_wm_repair_rate": _rate(confirmed_with_wm_repair, len(engine_confirmed)),
        },
        "early_recovery": {
            "count": len(engine_early),
            "with_wm_repair_count": early_with_wm_repair,
            "with_wm_repair_rate": _rate(early_with_wm_repair, len(engine_early)),
        },
        "wm_repair": {
            "count": len(wm_repair),
            "with_engine_recovery_count": wm_repair_with_engine_recovery,
            "with_engine_recovery_rate": _rate(wm_repair_with_engine_recovery, len(wm_repair)),
        },
        "confusion_matrix": {k: dict(v) for k, v in confusion.items()},
        "interpretation": _alignment_interpretation(
            confirmed_with_wm_repair,
            len(engine_confirmed),
            wm_repair_with_engine_recovery,
            len(wm_repair),
        ),
    }


def _alignment_interpretation(
    confirmed_with_repair: int,
    confirmed_total: int,
    repair_with_recovery: int,
    repair_total: int,
) -> str:
    if confirmed_total < MIN_SAMPLE_SIZE or repair_total < MIN_SAMPLE_SIZE:
        return "insufficient_sample_size"
    rate_a = confirmed_with_repair / confirmed_total
    rate_b = repair_with_recovery / repair_total
    if rate_a >= 0.5 and rate_b >= 0.5:
        return "strong_bidirectional_alignment"
    if rate_a >= 0.5:
        return "engine_recovery_confirmed_by_wm_stage"
    if rate_b >= 0.5:
        return "wm_repair_confirmed_by_engine_recovery"
    return "low_alignment_signals_diverge_investigate"


# ── Audit 4: News Recovery Ablation ──────────────────────────────────────────

def compute_news_recovery_ablation(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare Recovery V1 (price only) vs Recovery V2 (price + world model).

    V1 proxy: ohlcv_status + ohlcv_score
    V2: wm_status + wm_score

    Metrics:
        false_bounce_precision  % of FALSE_BOUNCE labels where future_3d < 0
        recovery_recall         % of realized recoveries (future_3d >= threshold)
                                that were correctly labeled EARLY or CONFIRMED
        classification_stability % where V1 status == V2 status

    Success gate:
        V2 must improve false_bounce_precision vs V1.
        V2 must not materially hurt recall (tolerance: -5pp).
        Return alpha is NOT used.
    """
    if not rows:
        return _empty_audit("news_recovery_ablation")

    # Realized recoveries: future_3d_return >= threshold
    realized = [
        r for r in rows
        if (r.get("future_3d_return") or 0.0) >= REALIZED_RECOVERY_THRESHOLD
    ]

    # V1 metrics
    v1_fb = [r for r in rows if r.get("ohlcv_status") == "FALSE_BOUNCE"]
    v1_fb_precision = _false_bounce_precision(v1_fb)
    v1_recall = _recovery_recall(
        realized=realized,
        predicted_recovery=lambda r: r.get("ohlcv_status") in {"EARLY_RECOVERY", "CONFIRMED_RECOVERY"},
    )

    # V2 metrics
    v2_fb = [r for r in rows if r.get("wm_status") == "FALSE_BOUNCE"]
    v2_fb_precision = _false_bounce_precision(v2_fb)
    v2_recall = _recovery_recall(
        realized=realized,
        predicted_recovery=lambda r: r.get("wm_status") in {"EARLY_RECOVERY", "CONFIRMED_RECOVERY"},
    )

    # Classification stability
    matching = sum(1 for r in rows if r.get("ohlcv_status") == r.get("wm_status"))
    stability = round(matching / len(rows), 4)

    # State distribution comparison
    v1_dist = _state_distribution(rows, status_key="ohlcv_status")
    v2_dist = _state_distribution(rows, status_key="wm_status")

    # Precision and recall lifts
    fb_precision_lift = (
        round(v2_fb_precision["precision"] - v1_fb_precision["precision"], 4)
        if v1_fb_precision["reliable"] and v2_fb_precision["reliable"]
        else None
    )
    recall_lift = (
        round(v2_recall["recall"] - v1_recall["recall"], 4)
        if v1_recall["reliable"] and v2_recall["reliable"]
        else None
    )

    # Success gate
    precision_gate_passed = fb_precision_lift is not None and fb_precision_lift >= MATERIAL_PRECISION_LIFT
    recall_gate_passed = recall_lift is None or recall_lift >= -RECALL_DEGRADATION_TOLERANCE

    return {
        "audit": "news_recovery_ablation",
        "total_rows": len(rows),
        "realized_recovery_count": len(realized),
        "realized_recovery_threshold": REALIZED_RECOVERY_THRESHOLD,
        "v1_price_only": {
            "false_bounce_precision": v1_fb_precision,
            "recovery_recall": v1_recall,
            "state_distribution": v1_dist,
        },
        "v2_price_plus_wm": {
            "false_bounce_precision": v2_fb_precision,
            "recovery_recall": v2_recall,
            "state_distribution": v2_dist,
        },
        "classification_stability": stability,
        "classification_change_rate": round(1.0 - stability, 4),
        "false_bounce_precision_lift": fb_precision_lift,
        "recovery_recall_lift": recall_lift,
        "gates": {
            "precision_gate_passed": precision_gate_passed,
            "recall_gate_not_hurt": recall_gate_passed,
        },
        "interpretation": _ablation_interpretation(
            fb_precision_lift=fb_precision_lift,
            recall_lift=recall_lift,
            stability=stability,
        ),
    }


def _recovery_recall(
    realized: list[dict[str, Any]],
    predicted_recovery: Any,
) -> dict[str, Any]:
    n = len(realized)
    if n == 0:
        return {"sample_size": 0, "caught_count": 0, "recall": 0.0, "reliable": False}
    caught = sum(1 for r in realized if predicted_recovery(r))
    return {
        "sample_size": n,
        "caught_count": caught,
        "recall": round(caught / n, 4),
        "reliable": n >= MIN_SAMPLE_SIZE,
    }


def _state_distribution(rows: list[dict[str, Any]], status_key: str) -> dict[str, int]:
    dist: dict[str, int] = defaultdict(int)
    for r in rows:
        dist[str(r.get(status_key) or "unknown")] += 1
    return dict(dist)


def _ablation_interpretation(
    *,
    fb_precision_lift: float | None,
    recall_lift: float | None,
    stability: float,
) -> str:
    if fb_precision_lift is None:
        return "insufficient_sample_size_for_ablation"
    parts = []
    if fb_precision_lift >= MATERIAL_PRECISION_LIFT:
        parts.append("WM materially improves false bounce precision")
    elif fb_precision_lift > 0:
        parts.append("WM improves false bounce precision (below material threshold)")
    else:
        parts.append("WM does not improve false bounce precision")

    if recall_lift is not None:
        if recall_lift > 0:
            parts.append("WM also improves recovery recall")
        elif recall_lift >= -RECALL_DEGRADATION_TOLERANCE:
            parts.append("recall is stable")
        else:
            parts.append("WM hurts recall beyond tolerance — investigate")

    parts.append(f"classification stability {stability:.0%}")
    return "; ".join(parts)


# ── Full report ───────────────────────────────────────────────────────────────

def build_validation_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Run all four audits and return a combined report."""
    return {
        "total_rows": len(rows),
        "classification_change": compute_classification_change_audit(rows),
        "false_bounce_precision": compute_false_bounce_precision_audit(rows),
        "recovery_stage_alignment": compute_recovery_stage_alignment(rows),
        "news_recovery_ablation": compute_news_recovery_ablation(rows),
    }


# ── Verdict ───────────────────────────────────────────────────────────────────

def build_verdict(report: dict[str, Any]) -> dict[str, Any]:
    """Determine whether world model materially improves classification quality.

    Success requires:
    1. WM is actively contributing (world_model_primary_rate > 0 OR
       classification_changed_rate > 0).
    2. False bounce precision improves (primary gate).
    3. Recovery recall is not materially hurt.

    Return alpha is NOT used as a gate.
    """
    cc = report.get("classification_change", {})
    fb = report.get("false_bounce_precision", {})
    ablation = report.get("news_recovery_ablation", {})
    alignment = report.get("recovery_stage_alignment", {})

    # Gate 1: WM is doing work (changing at least some classifications)
    wm_active = (
        cc.get("world_model_primary_rate", 0.0) > 0
        or cc.get("classification_changed_rate", 0.0) > 0
    )

    # Gate 2: False bounce precision improves (primary)
    precision_gate = fb.get("wm_improves_precision", False)

    # Gate 3: Recall not hurt (secondary)
    recall_gate = ablation.get("gates", {}).get("recall_gate_not_hurt", True)

    # Advisory: alignment check
    alignment_strong = "strong_bidirectional" in alignment.get("interpretation", "")

    all_gates_pass = wm_active and precision_gate and recall_gate

    return {
        "final_verdict": (
            "WM_ADDS_CLASSIFICATION_SIGNAL"
            if all_gates_pass
            else "WM_CLASSIFICATION_IMPROVEMENT_NOT_PROVEN"
        ),
        "gates": {
            "wm_is_active": wm_active,
            "false_bounce_precision_improves": precision_gate,
            "recall_not_materially_hurt": recall_gate,
        },
        "advisory": {
            "recovery_stage_alignment_strong": alignment_strong,
        },
        "notes": [
            "Return alpha is not a gate — classification quality is the primary measure.",
            "A low world_model_primary_rate means the WM provider is not returning events for these tickers.",
            "Run with a larger replay window before drawing final conclusions.",
        ],
        "proceed_to_production_integration": all_gates_pass,
    }


# ── helpers ───────────────────────────────────────────────────────────────────

def _empty_audit(name: str) -> dict[str, Any]:
    return {"audit": name, "total_rows": 0, "error": "no_rows_provided"}


def _mean(values: list[float]) -> float | None:
    usable = [v for v in values if v is not None]
    return sum(usable) / len(usable) if usable else None


def _r(value: float | None, ndigits: int = 4) -> float | None:
    return None if value is None else round(value, ndigits)
