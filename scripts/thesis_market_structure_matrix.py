#!/usr/bin/env python3
"""
Investigate the D8 anomaly: thesis_score 59-61 has worse win rate than D7 (52-59).
Build a thesis_score × market_structure_layer_value matrix: for each cell, measure
win rate and mean alpha from all matched (scorecard_row, trade) pairs.
"""
from __future__ import annotations

import glob
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]

# 5 buckets for each axis
THESIS_EDGES = [0, 30, 45, 55, 65, 101]
THESIS_LABELS = ["<30", "30-45", "45-55", "55-65", "65+"]
MS_EDGES = [0, 60, 70, 75, 80, 101]
MS_LABELS = ["<60", "60-70", "70-75", "75-80", "80+"]


def bucket(val: float, edges: list[float]) -> int:
    for i in range(len(edges) - 1):
        if edges[i] <= val < edges[i + 1]:
            return i
    return len(edges) - 2


def main() -> None:
    cells: dict[tuple[int, int], list[dict]] = defaultdict(list)
    loaded = 0

    files = sorted(glob.glob(str(ROOT / "*.json")) + glob.glob(str(ROOT / "tmp" / "*.json")))
    for f in files:
        try:
            data = json.load(open(f))
            sc = data.get("scorecard_rows", [])
            tr = data.get("trades", [])
            if not sc or not tr:
                continue
            trade_lk: dict[tuple, dict] = {}
            for t in tr:
                k = (t["ticker"], t["checkpoint_date"])
                if k not in trade_lk:
                    trade_lk[k] = t
            for row in sc:
                k = (row.get("ticker"), row.get("date"))
                if k not in trade_lk:
                    continue
                ts = row.get("thesis_score")
                ms_val = (row.get("ranking_components") or {}).get("market_structure_layer", {}).get("value")
                alpha = trade_lk[k].get("alpha")
                if ts is None or ms_val is None or alpha is None:
                    continue
                tb = bucket(float(ts), THESIS_EDGES)
                mb = bucket(float(ms_val), MS_EDGES)
                cells[(tb, mb)].append({"alpha": float(alpha), "ts": float(ts), "ms": float(ms_val)})
            loaded += 1
        except Exception:
            pass

    print(f"Loaded {loaded} files")

    matrix = {}
    for (tb, mb), entries in cells.items():
        alphas = [e["alpha"] for e in entries]
        win_rate = sum(1 for a in alphas if a > 0) / len(alphas)
        matrix[f"thesis={THESIS_LABELS[tb]}_ms={MS_LABELS[mb]}"] = {
            "thesis_bucket": THESIS_LABELS[tb],
            "market_structure_bucket": MS_LABELS[mb],
            "n": len(alphas),
            "win_rate": round(win_rate, 3),
            "mean_alpha_pct": round(float(np.mean(alphas)) * 100, 2),
            "median_alpha_pct": round(float(np.median(alphas)) * 100, 2),
        }

    # Print the matrix as a readable table
    print(f"\n{'Thesis \\ MS':<12}", end="")
    for ml in MS_LABELS:
        print(f"  {ml:>10}", end="")
    print()
    print("-" * 70)

    for ti, tl in enumerate(THESIS_LABELS):
        print(f"{tl:<12}", end="")
        for mi in range(len(MS_LABELS)):
            key = f"thesis={tl}_ms={MS_LABELS[mi]}"
            if key in matrix:
                cell = matrix[key]
                print(f"  {cell['win_rate']:>9.1%}", end="")
            else:
                print(f"  {'n/a':>9}", end="")
        print()

    print("\n(Numbers are win rates by cell)\n")

    # Highlight high-thesis + weak-ms cells (the D8 hypothesis)
    print("High-thesis (55-65) + weak-MS (<60) vs high-thesis + strong-MS (80+):")
    for key, cell in sorted(matrix.items()):
        if cell["thesis_bucket"] == "55-65":
            print(f"  thesis=55-65, ms={cell['market_structure_bucket']}: "
                  f"n={cell['n']}, win={cell['win_rate']:.1%}, alpha={cell['mean_alpha_pct']:+.2f}%")

    out = ROOT / "thesis_market_structure_matrix.json"
    with open(out, "w") as f:
        json.dump({"matrix": matrix, "thesis_buckets": THESIS_LABELS, "ms_buckets": MS_LABELS}, f, indent=2)
    print(f"\nWrote {out}")


if __name__ == "__main__":
    main()
