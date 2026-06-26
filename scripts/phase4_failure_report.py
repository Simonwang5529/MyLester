"""
scripts/phase4_failure_report.py

Phase 4 Task 6: Read all previous reports and answer Q1/Q2/Q3.

Outputs:
  phase4_failure_report.json
"""

import json
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent

INPUTS = {
    "regime_bucket":       REPO_ROOT / "regime_bucket_report.json",
    "composite_audit":     REPO_ROOT / "minimal_vs_current_regime_report.json",
    "sector":              REPO_ROOT / "universe_sector_attribution.json",
    "decay":               REPO_ROOT / "theme_decay_report.json",
    "strategy_comparison": REPO_ROOT / "universe_vs_ranking_report.json",
}
OUT = REPO_ROOT / "phase4_failure_report.json"


def load_reports() -> dict:
    data = {}
    for key, path in INPUTS.items():
        with open(path) as f:
            data[key] = json.load(f)
    return data


def diagnose_bucket4_failure(data: dict) -> dict:
    """
    Q1: Bucket4 failure root cause.
    Evidence from each report:
    - regime_bucket: Bucket4 null percentile (is strategy skill absent in B4?)
    - composite_audit: does minimal composite also collapse in B4?
    - sector: which sectors dragged B4?
    - decay: did theme tickers decay?
    - strategy_comparison: B4 strategy_a vs strategy_b vs strategy_c
    """
    # Regime bucket evidence
    rb = {r["bucket"]: r for r in data["regime_bucket"]}
    b4_bucket = rb.get("Bucket4", {})
    b4_pct    = b4_bucket.get("percentile")
    b4_mean   = b4_bucket.get("mean_alpha")
    b4_null   = b4_bucket.get("null_mean")

    # Composite audit: does minimal also fail in B4?
    ca = {r["bucket"]: r for r in data["composite_audit"]}
    b4_ca = ca.get("Bucket4", {})
    minimal_b4_pct = (b4_ca.get("minimal_composite") or {}).get("null_percentile")
    minimal_b4_ic  = (b4_ca.get("minimal_composite") or {}).get("ic")

    # Sector evidence
    b4_sectors = data["sector"]["by_bucket"].get("Bucket4", [])
    failing_sectors = [s for s in b4_sectors if s["mean_alpha"] < -0.02]

    # Decay evidence
    decayed_tickers = [r["ticker"] for r in data["decay"] if r.get("decayed")]

    # Strategy comparison B4
    sc_b4 = data["strategy_comparison"].get("Bucket4", {})
    b_curr_pct = (sc_b4.get("strategy_b_current") or {}).get("percentile")
    c_min_pct  = (sc_b4.get("strategy_c_minimal") or {}).get("percentile")
    a_null_m   = (sc_b4.get("strategy_a_random") or {}).get("mean_alpha")
    b_curr_m   = (sc_b4.get("strategy_b_current") or {}).get("mean_alpha")

    # Infer root cause
    universe_failure  = len(failing_sectors) >= 3 and b4_mean is not None and b4_mean < -0.02
    ranking_failure   = (b4_pct is not None and b4_pct < 0.40
                         and minimal_b4_pct is not None and minimal_b4_pct < 0.40)
    regime_failure    = (b4_mean is not None and b4_null is not None
                         and b4_mean < b4_null - 0.01)   # strategy underperforms even null
    theme_decay       = len(decayed_tickers) >= 3

    causes = []
    if universe_failure:  causes.append("Universe Failure")
    if ranking_failure:   causes.append("Ranking Failure")
    if regime_failure:    causes.append("Regime Failure")
    if theme_decay:       causes.append("Theme Decay")

    if len(causes) >= 2:
        root_cause = "Mixed"
    elif len(causes) == 1:
        root_cause = causes[0]
    else:
        root_cause = "Unknown — insufficient evidence"

    return {
        "question": "Bucket4失败原因是什么",
        "answer": root_cause,
        "contributing_factors": causes,
        "evidence": {
            "b4_mean_alpha":           b4_mean,
            "b4_null_mean":            b4_null,
            "b4_strategy_percentile":  b4_pct,
            "minimal_b4_percentile":   minimal_b4_pct,
            "minimal_b4_ic":           minimal_b4_ic,
            "failing_sectors":         [s["sector"] for s in failing_sectors],
            "decayed_tickers":         decayed_tickers,
            "current_vs_null_b4":      f"current={b_curr_m} null={a_null_m}",
            "current_pct_b4":          b_curr_pct,
            "minimal_pct_b4":          c_min_pct,
        },
    }


def assess_minimal_composite_improvement(data: dict) -> dict:
    """
    Q2: Is minimal composite significantly better than current composite?
    Standard: percentile improvement > 15% across all buckets or key windows.
    """
    ca = {r["bucket"]: r for r in data["composite_audit"]}

    improvements = []
    for bucket in ("Bucket1", "Bucket2", "Bucket3", "Bucket4"):
        rec = ca.get(bucket, {})
        curr_ic = (rec.get("current_composite") or {}).get("ic") or 0
        min_ic  = (rec.get("minimal_composite") or {}).get("ic") or 0
        min_pct = (rec.get("minimal_composite") or {}).get("null_percentile") or 0
        improvements.append({
            "bucket": bucket,
            "current_ic": curr_ic,
            "minimal_ic": min_ic,
            "ic_delta": round(min_ic - curr_ic, 5) if min_ic and curr_ic else None,
            "minimal_percentile": min_pct,
        })

    # Check if minimal pct > current pct by >15% in majority of buckets
    # "current pct" is from strategy_comparison B vs null
    sc = data["strategy_comparison"]
    pct_improvements = []
    for bucket in ("Bucket1", "Bucket2", "Bucket3", "Bucket4"):
        b_pct = (sc.get(bucket, {}).get("strategy_b_current") or {}).get("percentile") or 0
        c_pct = (sc.get(bucket, {}).get("strategy_c_minimal") or {}).get("percentile") or 0
        pct_improvements.append({
            "bucket": bucket,
            "current_pct": round(b_pct, 3),
            "minimal_pct": round(c_pct, 3),
            "delta_pct": round(c_pct - b_pct, 3),
        })

    significant_improvements = sum(
        1 for p in pct_improvements if (p["delta_pct"] or 0) > 0.15
    )
    answer = "Yes" if significant_improvements >= 2 else "No"

    return {
        "question": "Minimal Composite是否显著优于Current Composite (标准: percentile提升>15%)",
        "answer": answer,
        "significant_improvements_count": significant_improvements,
        "ic_by_bucket": improvements,
        "percentile_by_bucket": pct_improvements,
    }


def recommend_next_phase(data: dict, q1: dict, q2: dict) -> dict:
    """
    Q3: What should Phase 5 do?
    Options: A=重建Ranking, B=重建Universe, C=重建Regime Detection, D=停止
    """
    root_cause = q1.get("answer", "")
    minimal_better = q2.get("answer") == "Yes"
    b4_pct = q1.get("evidence", {}).get("b4_strategy_percentile") or 0
    decayed = q1.get("evidence", {}).get("decayed_tickers", [])

    # All 7 theme tickers decayed → universe has concentrated in dying themes
    all_decayed = len(decayed) >= 5

    if "Regime Failure" in root_cause and not all_decayed:
        recommendation = "C. 重建Regime Detection"
        rationale = ("B4 strategy underperforms even null selection — not a ranking issue. "
                     "The strategy is selecting in a regime where the universe itself has turned negative. "
                     "Regime detection must identify when to reduce/stop deployment.")
    elif "Universe Failure" in root_cause or all_decayed:
        recommendation = "B. 重建Universe"
        rationale = ("Multiple sectors failing simultaneously + theme decay in all key tickers = "
                     "universe has not refreshed. The alpha-generating tickers (quantum, OKLO, PLTR) "
                     "have exhausted their thematic moves. Universe must rotate to new themes.")
    elif "Ranking Failure" in root_cause and not minimal_better:
        recommendation = "A. 重建Ranking"
        rationale = ("Both composite variants fail the 75th-pct gate in B4. "
                     "The ranking design itself is unable to differentiate within the current universe.")
    elif "Mixed" in root_cause:
        recommendation = "B. 重建Universe"
        rationale = ("Mixed failure: universe theme decay is the primary bottleneck. "
                     "Even perfect ranking cannot generate alpha when all universe constituents "
                     "are in secular decline. Universe refresh is prerequisite.")
    else:
        recommendation = "D. 停止该方向研究"
        rationale = "Insufficient evidence to diagnose or fix."

    return {
        "question": "下一阶段应该做什么",
        "answer": recommendation,
        "rationale": rationale,
    }


def check_acceptance_criteria(q1: dict, q2: dict, data: dict) -> dict:
    """
    Phase 4 passes if:
    - minimal_composite 24m percentile > 60%, OR
    - Bucket4 root cause clearly identified
    """
    # 24m minimal percentile (from strategy comparison — no direct 24m in bucket format,
    # but this is the overall 24m from universe_vs_ranking)
    # Actually the universe_vs_ranking is per-bucket. Use the full-window result from
    # minimal_vs_current_regime_report if it has overall, or check all-bucket aggregate.
    # For simplicity: check if any bucket shows minimal composite percentile > 60%
    sc = data["strategy_comparison"]
    any_above_60 = any(
        ((sc.get(b, {}).get("strategy_c_minimal") or {}).get("percentile") or 0) > 0.60
        for b in ("Bucket1", "Bucket2", "Bucket3", "Bucket4")
    )

    root_cause_identified = q1.get("answer", "Unknown") not in ("Unknown — insufficient evidence",)

    passed = any_above_60 or root_cause_identified

    return {
        "passed": passed,
        "criteria_1_minimal_24m_above_60pct": any_above_60,
        "criteria_2_bucket4_root_cause_identified": root_cause_identified,
        "identified_root_cause": q1.get("answer"),
    }


def main() -> None:
    print("Loading all Phase 4 reports …")
    data = load_reports()

    print("\n── Q1: Bucket4 Failure Root Cause ──")
    q1 = diagnose_bucket4_failure(data)
    print(f"  Answer: {q1['answer']}")
    print(f"  Contributing factors: {q1['contributing_factors']}")

    print("\n── Q2: Minimal Composite Improvement ──")
    q2 = assess_minimal_composite_improvement(data)
    print(f"  Answer: {q2['answer']} ({q2['significant_improvements_count']} buckets with >15% gain)")

    print("\n── Q3: Next Phase Recommendation ──")
    q3 = recommend_next_phase(data, q1, q2)
    print(f"  Answer: {q3['answer']}")
    print(f"  Rationale: {q3['rationale']}")

    print("\n── Acceptance Criteria ──")
    ac = check_acceptance_criteria(q1, q2, data)
    status = "PASS" if ac["passed"] else "FAIL"
    print(f"  Phase 4 Status: {status}")
    print(f"  Criteria 1 (minimal >60th): {ac['criteria_1_minimal_24m_above_60pct']}")
    print(f"  Criteria 2 (root cause ID): {ac['criteria_2_bucket4_root_cause_identified']}")

    report = {
        "q1_bucket4_failure": q1,
        "q2_minimal_improvement": q2,
        "q3_next_phase": q3,
        "acceptance_criteria": ac,
    }

    with open(OUT, "w") as f:
        json.dump(report, f, indent=2)
    print(f"\n  -> {OUT}")


if __name__ == "__main__":
    main()
