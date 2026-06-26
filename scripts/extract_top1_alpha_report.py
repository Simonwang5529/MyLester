#!/usr/bin/env python3
"""
Top1 Alpha Report
=================
Extracts per-window Top1 alpha statistics from walkforward JSON files and
prints a comparison table across LEGACY / HYBRID / NEXTGEN ranking modes.

Usage:
    python scripts/extract_top1_alpha_report.py [walkforward_dir]

Default dir: tmp/review_walkforward
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path


MODES = ["legacy", "hybrid", "nextgen"]


def load_files(directory: Path) -> dict[str, dict]:
    data: dict[str, dict] = {}
    for mode in MODES:
        path = directory / f"{mode}_walkf.json"
        if path.exists():
            with open(path) as f:
                data[mode] = json.load(f)
        else:
            print(f"  [warn] {path} not found — skipping", file=sys.stderr)
    return data


# ── per-window alpha extraction ──────────────────────────────────────────────

def _extract_windows(matrix_entry: dict) -> list[dict]:
    rows = []
    for w in matrix_entry.get("windows", []):
        s = w.get("summary", {})
        tf = s.get("top1_failure") or {}
        winner_count = int(tf.get("winner_count") or 0)
        loser_count = int(tf.get("loser_count") or 0)
        total = winner_count + loser_count
        win_rate = float(tf["top1_win_rate"]) if tf.get("top1_win_rate") is not None else None
        winner_avg = float(tf["winner_avg_20d_alpha"]) if tf.get("winner_avg_20d_alpha") is not None else None
        loser_avg = float(tf["loser_avg_20d_alpha"]) if tf.get("loser_avg_20d_alpha") is not None else None
        top1_alpha = s.get("top1_20d_alpha")
        rows.append({
            "window_id": w["window_id"],
            "test_start": w.get("test_start"),
            "test_end": w.get("test_end"),
            "window_return": s.get("return"),
            "top1_20d_alpha": float(top1_alpha) if top1_alpha is not None else None,
            "win_rate": win_rate,
            "winner_count": winner_count,
            "loser_count": loser_count,
            "total_ranked": total,
            "winner_avg_alpha": winner_avg,
            "loser_avg_alpha": loser_avg,
            "expectancy": (
                win_rate * winner_avg + (1 - win_rate) * loser_avg
                if win_rate is not None and winner_avg is not None and loser_avg is not None
                else None
            ),
            "extended_move_rate": tf.get("extended_move_rate_losers"),
            "high_grade_rate_losers": tf.get("high_grade_rate_losers"),
        })
    return rows


def _aggregate(windows: list[dict]) -> dict:
    alphas = [w["top1_20d_alpha"] for w in windows if w["top1_20d_alpha"] is not None]
    win_rates = [w["win_rate"] for w in windows if w["win_rate"] is not None]
    winner_avgs = [w["winner_avg_alpha"] for w in windows if w["winner_avg_alpha"] is not None]
    loser_avgs = [w["loser_avg_alpha"] for w in windows if w["loser_avg_alpha"] is not None]
    expectancies = [w["expectancy"] for w in windows if w["expectancy"] is not None]
    returns = [w["window_return"] for w in windows if w["window_return"] is not None]
    total_ranked = sum(w["total_ranked"] for w in windows)
    total_winners = sum(w["winner_count"] for w in windows)
    total_losers = sum(w["loser_count"] for w in windows)

    def mean(xs: list) -> float | None:
        return sum(xs) / len(xs) if xs else None

    def std(xs: list) -> float | None:
        if len(xs) < 2:
            return None
        m = sum(xs) / len(xs)
        return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))

    pooled_win_rate = total_winners / total_ranked if total_ranked > 0 else None

    return {
        "window_count": len(windows),
        "total_ranked": total_ranked,
        "pooled_win_rate": pooled_win_rate,
        "avg_top1_alpha": mean(alphas),
        "std_top1_alpha": std(alphas),
        "min_top1_alpha": min(alphas) if alphas else None,
        "max_top1_alpha": max(alphas) if alphas else None,
        "avg_win_rate": mean(win_rates),
        "avg_winner_alpha": mean(winner_avgs),
        "avg_loser_alpha": mean(loser_avgs),
        "avg_expectancy": mean(expectancies),
        "avg_portfolio_return": mean(returns),
        "alpha_vs_return_gap": (
            mean(alphas) - mean(returns)
            if mean(alphas) is not None and mean(returns) is not None
            else None
        ),
    }


# ── formatting ────────────────────────────────────────────────────────────────

def _pct(v: float | None, decimals: int = 2) -> str:
    if v is None:
        return "   --   "
    return f"{v * 100:+.{decimals}f}%"

def _rate(v: float | None) -> str:
    if v is None:
        return "   --  "
    return f"{v * 100:.1f}%"

def _num(v: float | None) -> str:
    if v is None:
        return "  --  "
    return f"{v:.0f}"

SEP = "─" * 110


def print_config_table(label: str, by_mode: dict[str, dict]) -> None:
    print(f"\n{'═'*110}")
    print(f"  {label}")
    print(f"{'═'*110}")
    header = (
        f"{'Mode':<10} {'Windows':>7} {'Ranked':>7} {'WinRate':>8} "
        f"{'AvgAlpha':>10} {'AlphaStd':>10} {'WinAlpha':>10} {'LossAlpha':>10} "
        f"{'Expectancy':>11} {'PortRet':>9} {'Gap':>9}"
    )
    print(header)
    print(SEP)
    for mode in MODES:
        a = by_mode.get(mode)
        if a is None:
            continue
        gap = a["alpha_vs_return_gap"]
        gap_str = _pct(gap) if gap is not None else "   --   "
        print(
            f"{mode.upper():<10} "
            f"{_num(a['window_count']):>7} "
            f"{_num(a['total_ranked']):>7} "
            f"{_rate(a['pooled_win_rate']):>8} "
            f"{_pct(a['avg_top1_alpha']):>10} "
            f"{_pct(a['std_top1_alpha']):>10} "
            f"{_pct(a['avg_winner_alpha']):>10} "
            f"{_pct(a['avg_loser_alpha']):>10} "
            f"{_pct(a['avg_expectancy']):>11} "
            f"{_pct(a['avg_portfolio_return']):>9} "
            f"{gap_str:>9}"
        )
    print()
    print("  Gap = AvgTop1Alpha − AvgPortfolioReturn  (positive → sizing is the bottleneck)")


def print_window_detail(mode: str, config_label: str, windows: list[dict]) -> None:
    print(f"\n  {mode.upper()} — {config_label} — per-window detail")
    print(f"  {'Win':>3}  {'TestStart':>10}  {'WinRate':>7}  {'Top1α':>8}  "
          f"{'WinAvgα':>8}  {'LossAvgα':>9}  {'Expectancy':>10}  {'PortRet':>8}  {'Ranked':>6}")
    print("  " + "─" * 90)
    for w in windows:
        print(
            f"  {w['window_id']:>3}  "
            f"{str(w['test_start'] or ''):>10}  "
            f"{_rate(w['win_rate']):>7}  "
            f"{_pct(w['top1_20d_alpha']):>8}  "
            f"{_pct(w['winner_avg_alpha']):>8}  "
            f"{_pct(w['loser_avg_alpha']):>9}  "
            f"{_pct(w['expectancy']):>10}  "
            f"{_pct(w['window_return']):>8}  "
            f"{w['total_ranked']:>6}"
        )


def print_failure_breakdown(label: str, by_mode: dict[str, list[dict]]) -> None:
    """Aggregate extended_move and high_grade loser rates."""
    print(f"\n  Loser anatomy — {label}")
    print(f"  {'Mode':<10} {'ExtendedMove%':>14} {'HighGradeLoser%':>16}")
    print("  " + "─" * 44)
    for mode in MODES:
        windows = by_mode.get(mode, [])
        em = [w["extended_move_rate"] for w in windows if w["extended_move_rate"] is not None]
        hg = [w["high_grade_rate_losers"] for w in windows if w["high_grade_rate_losers"] is not None]
        em_avg = sum(em) / len(em) if em else None
        hg_avg = sum(hg) / len(hg) if hg else None
        print(f"  {mode.upper():<10} {_rate(em_avg):>14} {_rate(hg_avg):>16}")
    print("  ExtendedMove% = fraction of losers that were chasing extended moves")
    print("  HighGradeLoser% = fraction of losers that had a high-quality grade (ranking false positives)")


# ── main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    wf_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tmp/review_walkforward")
    print(f"Loading walkforward data from: {wf_dir.resolve()}")
    data = load_files(wf_dir)
    if not data:
        print("No data found. Exiting.")
        return

    # group matrix entries by config label
    configs: dict[str, dict[str, dict]] = {}       # config_label → mode → aggregate
    config_windows: dict[str, dict[str, list]] = {}  # config_label → mode → [windows]

    for mode, payload in data.items():
        for entry in payload.get("matrix", []):
            label = entry["summary"]["config_label"]
            windows = _extract_windows(entry)
            agg = _aggregate(windows)
            configs.setdefault(label, {})[mode] = agg
            config_windows.setdefault(label, {})[mode] = windows

    # ── summary tables ────────────────────────────────────────────────────
    print("\n\n" + "█" * 110)
    print("  TOP1 ALPHA REPORT — Summary by config")
    print("█" * 110)

    for label in sorted(configs.keys()):
        print_config_table(label, configs[label])

    # ── failure anatomy ────────────────────────────────────────────────────
    print("\n\n" + "█" * 110)
    print("  FAILURE ANATOMY — what makes Top1 a loser")
    print("█" * 110)
    for label in sorted(config_windows.keys()):
        print_failure_breakdown(label, config_windows[label])

    # ── per-window detail for largest config ──────────────────────────────
    largest_label = max(config_windows.keys(), key=lambda k: sum(
        len(v) for v in config_windows[k].values()
    ))
    print(f"\n\n{'█'*110}")
    print(f"  PER-WINDOW DETAIL — {largest_label} (most windows)")
    print(f"{'█'*110}")
    for mode in MODES:
        if mode in config_windows.get(largest_label, {}):
            print_window_detail(mode, largest_label, config_windows[largest_label][mode])

    # ── sizing gap diagnosis ───────────────────────────────────────────────
    print(f"\n\n{'█'*110}")
    print("  SIZING GAP DIAGNOSIS")
    print(f"{'█'*110}")
    print()
    print("  If Expectancy > 0 but PortfolioReturn < Expectancy → sizing is the bottleneck.")
    print("  If Expectancy ≈ PortfolioReturn → selection is the bottleneck.")
    print()
    for label in sorted(configs.keys()):
        print(f"  {label}")
        for mode in MODES:
            a = configs[label].get(mode)
            if a is None:
                continue
            exp = a["avg_expectancy"]
            ret = a["avg_portfolio_return"]
            alpha = a["avg_top1_alpha"]
            if exp is not None and ret is not None:
                if exp > 0 and ret < exp * 0.5:
                    verdict = "SIZING BOTTLENECK  ← high-confidence"
                elif exp is not None and exp <= 0:
                    verdict = "SELECTION PROBLEM  ← expectancy negative"
                elif alpha is not None and ret is not None and alpha > 0 and ret < 0:
                    verdict = "SIZING BOTTLENECK  ← alpha positive, return negative"
                else:
                    verdict = "mixed / insufficient data"
            else:
                verdict = "insufficient data"
            print(f"    {mode.upper():<10}  exp={_pct(exp)}  ret={_pct(ret)}  alpha={_pct(alpha)}  → {verdict}")
        print()


if __name__ == "__main__":
    main()
