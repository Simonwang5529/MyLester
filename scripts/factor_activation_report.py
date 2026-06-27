#!/usr/bin/env python3
"""
Validate that the 6 previously dead factors now show non-constant distributions.

Produces TWO sections:
  1. Legacy replay data  — all *.json EXCEPT factor_validation_dataset.json
  2. Code path validation — ONLY factor_validation_dataset.json (new code, synthetic inputs)
"""
from __future__ import annotations

import json
import glob
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

ACTIVE_FACTORS = [
    "capital_flow_score",
    "predictive_signal_score",
    "thesis_score",
    "thesis_directness_score",
    "confirmation_score",
    "profit_quality_score",
    "upside_quality",
    "catalyst_quality",
    "failure_memory_score",
]

TARGET_FACTORS = {
    "thesis_directness_score",
    "confirmation_score",
    "profit_quality_score",
    "upside_quality",
    "catalyst_quality",
    "failure_memory_score",
}

VALIDATION_FILE = str(ROOT / "factor_validation_dataset.json")


def collect_factor_values(source: str = "all") -> dict[str, list[float]]:
    """
    source="legacy"     → all *.json EXCEPT factor_validation_dataset.json
    source="validation" → ONLY factor_validation_dataset.json
    source="all"        → everything (default, backward compat)
    """
    values: dict[str, list[float]] = {f: [] for f in ACTIVE_FACTORS}

    files = sorted(glob.glob(str(ROOT / "*.json")) + glob.glob(str(ROOT / "tmp" / "*.json")))

    if source == "legacy":
        files = [f for f in files if f != VALIDATION_FILE]
    elif source == "validation":
        files = [f for f in files if f == VALIDATION_FILE]
    # "all" keeps everything

    loaded = 0
    for f in files:
        try:
            data = json.load(open(f))
            rows = data.get("scorecard_rows", [])
            for row in rows:
                afv = row.get("active_factor_values")
                if not isinstance(afv, dict):
                    continue
                for factor in ACTIVE_FACTORS:
                    v = afv.get(factor)
                    if v is not None:
                        try:
                            values[factor].append(float(v))
                        except (TypeError, ValueError):
                            pass
            if rows:
                loaded += 1
        except Exception:
            pass

    print(f"  [{source}] Loaded {loaded} files with scorecard_rows.")
    return values


def stats(vals: list[float]) -> dict:
    if not vals:
        return {"n": 0, "mean": None, "std": None, "p10": None, "p50": None, "p90": None, "is_constant": True}
    arr = np.array(vals)
    return {
        "n": len(arr),
        "mean": round(float(np.mean(arr)), 2),
        "std": round(float(np.std(arr)), 2),
        "p10": round(float(np.percentile(arr, 10)), 2),
        "p50": round(float(np.percentile(arr, 50)), 2),
        "p90": round(float(np.percentile(arr, 90)), 2),
        "is_constant": bool(np.std(arr) < 0.01),
    }


def main() -> None:
    report: dict = {
        "legacy_baseline": {},
        "code_path_validation": {},
        "summary": {},
    }

    # ------------------------------------------------------------------
    # SECTION 1: Legacy replay data (pre-fix baseline)
    # ------------------------------------------------------------------
    print("=" * 60)
    print("SECTION 1: Legacy replay data (pre-fix baseline)")
    print("=" * 60)
    legacy = collect_factor_values(source="legacy")
    for factor in ACTIVE_FACTORS:
        s = stats(legacy[factor])
        report["legacy_baseline"][factor] = s
        tag = " <- TARGET" if factor in TARGET_FACTORS else ""
        std_val = s.get("std") or 0.0
        p50_val = s.get("p50") or 0.0
        print(f"  {factor:<30}{tag}  n={s['n']:>6}  std={std_val:.2f}  p50={p50_val:.1f}")

    print()

    # ------------------------------------------------------------------
    # SECTION 2: Code path validation (new code, synthetic inputs)
    # ------------------------------------------------------------------
    print("=" * 60)
    print("SECTION 2: Code path validation (new code, synthetic inputs)")
    print("=" * 60)
    validation = collect_factor_values(source="validation")
    activated = []
    still_dead = []
    for factor in ACTIVE_FACTORS:
        s = stats(validation[factor])
        report["code_path_validation"][factor] = {**s, "previously_dead": factor in TARGET_FACTORS}
        status = "ACTIVE" if not s["is_constant"] else "DEAD  "
        tag = " <- TARGET" if factor in TARGET_FACTORS else ""
        std_val = s.get("std") or 0.0
        p10_val = s.get("p10") or 0.0
        p50_val = s.get("p50") or 0.0
        p90_val = s.get("p90") or 0.0
        print(
            f"  {status} {factor:<30}{tag}"
            f"  n={s['n']:>5}  std={std_val:.2f}"
            f"  p10={p10_val:.1f}  p50={p50_val:.1f}  p90={p90_val:.1f}"
        )
        if factor in TARGET_FACTORS:
            if not s["is_constant"]:
                activated.append(factor)
            else:
                still_dead.append(factor)

    report["summary"] = {
        "target_factor_count": len(TARGET_FACTORS),
        "activated_in_code_path": activated,
        "still_dead_in_code_path": still_dead,
        "activation_rate": f"{len(activated)}/{len(TARGET_FACTORS)}",
        "note": "Activation measured on synthetic dataset generated by new code paths",
    }

    out = ROOT / "factor_activation_report.json"
    with open(out, "w") as f:
        json.dump(report, f, indent=2)

    print()
    print(f"Wrote {out}")
    print(f"\nActivation (new code path): {len(activated)}/{len(TARGET_FACTORS)} factors now live")
    if still_dead:
        print(f"Still dead: {still_dead}")


if __name__ == "__main__":
    main()
