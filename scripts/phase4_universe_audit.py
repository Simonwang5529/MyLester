"""
scripts/phase4_universe_audit.py

Phase 4 Tasks 3 + 4 + 5: Universe Sector Attribution, Theme Decay, Universe vs Ranking.

Outputs:
  universe_sector_attribution.json
  theme_decay_report.json
  universe_vs_ranking_report.json
"""

import json
import math
import random
import statistics
import sys
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
DATA_24M  = REPO_ROOT / "full_agent_replay_24m_postfix.json"
OUT_SECTOR = REPO_ROOT / "universe_sector_attribution.json"
OUT_DECAY  = REPO_ROOT / "theme_decay_report.json"
OUT_STRAT  = REPO_ROOT / "universe_vs_ranking_report.json"

sys.path.insert(0, str(Path(__file__).parent))
import minimal_composite_validation as mcv

BUCKETS = [
    ("Bucket1", "2024-06-01", "2024-11-01"),
    ("Bucket2", "2024-11-01", "2025-04-01"),
    ("Bucket3", "2025-04-01", "2025-10-01"),
    ("Bucket4", "2025-10-01", "2026-07-01"),
]

SECTOR_MAP = {
    "NVDA": "AI Infrastructure", "SMCI": "AI Infrastructure",
    "VRT": "AI Infrastructure",  "AMZN": "AI Infrastructure",
    "META": "AI Infrastructure", "MSFT": "AI Infrastructure",
    "GOOGL": "AI Infrastructure",
    "QBTS": "Quantum",  "RGTI": "Quantum",   "IONQ": "Quantum",
    "OKLO": "Nuclear/Energy",
    "CRDO": "Networking",
    "PLTR": "Software",  "APP": "Software",  "RBRK": "Software",
    "AVGO": "Semiconductors", "AMD": "Semiconductors", "ALAB": "Semiconductors",
    "HIMS": "Healthcare", "NU": "Healthcare",
    "TSLA": "Other",
    "ASTS": "Space/Satellite", "RKLB": "Space/Satellite",
}

THEME_TICKERS = ["QBTS", "RGTI", "IONQ", "OKLO", "PLTR", "APP", "CRDO"]

# First half = Buckets 1+2+3; second half = Bucket 4
FIRST_HALF_END  = "2025-10-01"
SECOND_HALF_END = "2026-07-01"


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def filter_by_bucket(trades, scorecard, start, end):
    ft = [t for t in trades if start <= t.get("entry_date", "") < end]
    fs = [r for r in scorecard if start <= r.get("date", "") < end]
    return ft, fs


# ─────────────────────────────────────────────────────────────────────────────
# Task 3: Sector Attribution
# ─────────────────────────────────────────────────────────────────────────────

def classify_sector(ticker: str) -> str:
    return SECTOR_MAP.get(ticker, "Other")


def sector_attribution_for_trades(trades: list[dict]) -> list[dict]:
    """
    Group trades by sector. Return list of per-sector stats.
    contribution_to_total_alpha = sector_sum_alpha / sum(|alpha|) for all trades.
    """
    by_sector: dict[str, list[float]] = defaultdict(list)
    for t in trades:
        sector = classify_sector(t["ticker"])
        by_sector[sector].append(t["alpha"])

    total_abs = sum(abs(t["alpha"]) for t in trades) or 1.0

    result = []
    for sector, alphas in sorted(by_sector.items()):
        n = len(alphas)
        mean_a = statistics.mean(alphas)
        win_rate = sum(1 for a in alphas if a > 0) / n
        sector_sum = sum(alphas)
        result.append({
            "sector": sector,
            "trade_count": n,
            "mean_alpha": round(mean_a, 5),
            "win_rate": round(win_rate, 4),
            "contribution_to_total_alpha": round(sector_sum / total_abs, 4),
        })
    return result


# ─────────────────────────────────────────────────────────────────────────────
# Task 4: Theme Decay
# ─────────────────────────────────────────────────────────────────────────────

def compute_ticker_decay(ticker: str, all_trades: list[dict]) -> dict:
    """
    Split ticker's trades into first half (pre-Bucket4) and second half (Bucket4).
    """
    ticker_trades = [t for t in all_trades if t["ticker"] == ticker]
    first  = [t["alpha"] for t in ticker_trades
              if t.get("entry_date", "") < FIRST_HALF_END]
    second = [t["alpha"] for t in ticker_trades
              if FIRST_HALF_END <= t.get("entry_date", "") < SECOND_HALF_END]

    first_alpha  = statistics.mean(first)  if first  else float("nan")
    second_alpha = statistics.mean(second) if second else float("nan")
    decay_rate   = (second_alpha - first_alpha) if not (math.isnan(first_alpha) or math.isnan(second_alpha)) else float("nan")

    def _r(v):
        return round(v, 5) if not math.isnan(v) else None

    return {
        "ticker":             ticker,
        "first_half_n":       len(first),
        "second_half_n":      len(second),
        "first_half_alpha":   _r(first_alpha),
        "second_half_alpha":  _r(second_alpha),
        "decay_rate":         _r(decay_rate),
        "decayed":            (not math.isnan(decay_rate)) and decay_rate < -0.05,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Task 5: Strategy Comparison (Universe Random vs Current vs Minimal)
# ─────────────────────────────────────────────────────────────────────────────

def _null_mean_for_strategy(
    simulated_trades: list[dict],
    scorecard_rows: list[dict],
    n_trials: int,
    seed: int,
) -> dict:
    """Run null model on a strategy's simulated alpha series."""
    if not simulated_trades:
        return {"mean_alpha": None, "null_mean": None, "z_score": None, "percentile": None}
    result = mcv.run_null_model(simulated_trades, scorecard_rows, n_trials=n_trials, seed=seed)
    return {
        "mean_alpha":  result.get("observed_mean"),
        "null_mean":   result.get("null_mean"),
        "z_score":     result.get("z_score"),
        "percentile":  result.get("percentile"),
    }


def compare_strategies_for_bucket(
    trades: list[dict],
    scorecard_rows: list[dict],
    n_trials: int = 100,
    seed: int = 42,
) -> dict:
    """
    Strategy A: Universe Random — 100-trial null model (mean of null distribution)
    Strategy B: Current Ranking — actual deployed trades' mean alpha
    Strategy C: Minimal Composite Ranking — simulated via mcv
    """
    rng = random.Random(seed)

    # Strategy B: actual deployments
    alphas_b = [t["alpha"] for t in trades if t.get("alpha") is not None]
    mean_b   = statistics.mean(alphas_b) if alphas_b else None

    # Strategy A null (via the same null model — mean of the 100-trial distribution)
    result_b = _null_mean_for_strategy(trades, scorecard_rows, n_trials=n_trials, seed=seed)
    # Strategy A "mean_alpha" is the null_mean from running the null against actual trades
    strategy_a = {
        "mean_alpha":  result_b.get("null_mean"),
        "percentile":  None,   # random baseline, always 50th by definition
        "z_score":     0.0,
    }

    # Strategy B vs null
    strategy_b = {
        "mean_alpha":  round(mean_b, 5) if mean_b is not None else None,
        "percentile":  result_b.get("percentile"),
        "z_score":     result_b.get("z_score"),
    }

    # Strategy C: minimal composite simulation
    rng_c = random.Random(seed + 1)
    simulated_c = mcv.simulate_minimal_composite_strategy(scorecard_rows, trades, rng_c)
    result_c = _null_mean_for_strategy(simulated_c, scorecard_rows, n_trials=n_trials, seed=seed)
    strategy_c = {
        "mean_alpha":  result_c.get("mean_alpha"),
        "percentile":  result_c.get("percentile"),
        "z_score":     result_c.get("z_score"),
    }

    return {
        "strategy_a_random":  strategy_a,
        "strategy_b_current": strategy_b,
        "strategy_c_minimal": strategy_c,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

def main() -> None:
    print("Loading data ...")
    with open(DATA_24M) as f:
        d24 = json.load(f)
    trades24    = d24["trades"]
    scorecard24 = d24["scorecard_rows"]

    # ── Task 3: Sector Attribution ────────────────────────────────────────────
    print("\n── Task 3: Universe Sector Attribution ──")
    sector_report: dict = {"by_bucket": {}}

    for bucket_name, start, end in BUCKETS:
        bt, _ = filter_by_bucket(trades24, scorecard24, start, end)
        sector_data = sector_attribution_for_trades(bt)
        sector_report["by_bucket"][bucket_name] = sector_data

        # Quick summary: top negative sector in Bucket4
        if bucket_name == "Bucket4":
            worst = min(sector_data, key=lambda x: x["mean_alpha"])
            print(f"  Bucket4 worst sector: {worst['sector']} "
                  f"(mean={worst['mean_alpha']*100:+.2f}%, n={worst['trade_count']})")

        for s in sector_data:
            if s["mean_alpha"] < -0.03 and bucket_name == "Bucket4":
                print(f"    FAIL {s['sector']:20s} n={s['trade_count']:2d}  "
                      f"mean={s['mean_alpha']*100:+.2f}%  "
                      f"win={s['win_rate']*100:.0f}%  "
                      f"contrib={s['contribution_to_total_alpha']:+.3f}")

    # Overall
    sector_report["overall"] = sector_attribution_for_trades(trades24)

    with open(OUT_SECTOR, "w") as f:
        json.dump(sector_report, f, indent=2)
    print(f"\n  -> {OUT_SECTOR}")

    # ── Task 4: Theme Decay ───────────────────────────────────────────────────
    print("\n── Task 4: Theme Decay Analysis ──")
    decay_report = []

    for ticker in THEME_TICKERS:
        rec = compute_ticker_decay(ticker, trades24)
        decay_report.append(rec)
        fh = f"{rec['first_half_alpha']*100:+.2f}%" if rec['first_half_alpha'] is not None else "N/A"
        sh = f"{rec['second_half_alpha']*100:+.2f}%" if rec['second_half_alpha'] is not None else "N/A"
        dr = rec.get("decay_rate")
        dr_s = f"{dr*100:+.2f}%" if dr is not None else "N/A"
        flag = "DECAYED" if rec.get("decayed") else "OK"
        print(f"  {ticker:6s}  1st_half={fh}  2nd_half={sh}  decay={dr_s}  {flag}")

    with open(OUT_DECAY, "w") as f:
        json.dump(decay_report, f, indent=2)
    print(f"\n  -> {OUT_DECAY}")

    # ── Task 5: Universe vs Ranking Strategy Comparison ──────────────────────
    print("\n── Task 5: Universe vs Ranking (A=Random, B=Current, C=Minimal) ──")
    strat_report: dict = {}

    print(f"  {'Bucket':<10} {'A(null)':>8} {'B(curr)':>8} {'C(min)':>8}  "
          f"{'B_pct':>7}  {'C_pct':>7}")
    print(f"  {'-'*9} {'-'*8} {'-'*8} {'-'*8}  {'-'*7}  {'-'*7}")

    for bucket_name, start, end in BUCKETS:
        bt, bs = filter_by_bucket(trades24, scorecard24, start, end)
        comp = compare_strategies_for_bucket(bt, bs, n_trials=100, seed=42)
        strat_report[bucket_name] = comp

        a = comp["strategy_a_random"]["mean_alpha"]
        b = comp["strategy_b_current"]["mean_alpha"]
        c = comp["strategy_c_minimal"]["mean_alpha"]
        b_pct = (comp["strategy_b_current"]["percentile"] or 0) * 100
        c_pct = (comp["strategy_c_minimal"]["percentile"] or 0) * 100

        a_s = f"{a*100:+.2f}%" if a is not None else "  N/A"
        b_s = f"{b*100:+.2f}%" if b is not None else "  N/A"
        c_s = f"{c*100:+.2f}%" if c is not None else "  N/A"
        print(f"  {bucket_name:<10} {a_s:>8} {b_s:>8} {c_s:>8}  "
              f"{b_pct:>6.0f}th  {c_pct:>6.0f}th")

    with open(OUT_STRAT, "w") as f:
        json.dump(strat_report, f, indent=2)
    print(f"\n  -> {OUT_STRAT}")


if __name__ == "__main__":
    main()
