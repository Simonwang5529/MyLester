"""
signal_attribution.py

Measures each signal module's standalone predictive value, isolated from all
other signals.  For every signal S we answer:

  "If we ranked only by S each day and deployed the top-1 ticker,
   what alpha, win-rate, and trade profile would we get?"

Usage
-----
  python scripts/signal_attribution.py \
      --data  full_agent_replay_24m_postfix.json \
      --out   signal_attribution_report.json
"""

import argparse
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path


# ---------------------------------------------------------------------------
# Signal extractors
# ---------------------------------------------------------------------------
SIGNALS = {
    "composite": lambda r: r.get("final_ranking_score"),
    "market_structure": lambda r: (
        (r.get("ranking_components") or {})
        .get("market_structure_layer", {})
        .get("value")
    ),
    "rotation": lambda r: (
        (r.get("ranking_components") or {})
        .get("rotation_layer", {})
        .get("value")
    ),
    "event": lambda r: (
        (r.get("ranking_components") or {})
        .get("event_layer", {})
        .get("value")
    ),
    "regime": lambda r: (
        (r.get("ranking_components") or {})
        .get("regime_layer", {})
        .get("value")
    ),
    "experience": lambda r: (
        (r.get("ranking_components") or {})
        .get("experience_layer", {})
        .get("value")
    ),
    "thesis": lambda r: (r.get("active_factor_values") or {}).get("thesis_score"),
    "catalyst": lambda r: (r.get("active_factor_values") or {}).get("catalyst_quality"),
    "confirmation": lambda r: (r.get("active_factor_values") or {}).get("confirmation_score"),
    "failure_memory": lambda r: (r.get("active_factor_values") or {}).get("failure_memory_score"),
    "capital_flow": lambda r: (r.get("active_factor_values") or {}).get("capital_flow_score"),
    "regime_fit": lambda r: (r.get("active_factor_values") or {}).get("regime_fit_score"),
    "predictive_signal": lambda r: (r.get("active_factor_values") or {}).get("predictive_signal_score"),
    "upside_quality": lambda r: (r.get("active_factor_values") or {}).get("upside_quality"),
    "rotation_alignment": lambda r: (r.get("active_factor_values") or {}).get("rotation_alignment"),
    "sector_flow": lambda r: (r.get("active_factor_values") or {}).get("sector_flow"),
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def safe_pearson(xs, ys):
    """Pearson correlation between two equal-length lists; returns None if
    insufficient data or zero variance."""
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if sx == 0 or sy == 0:
        return None
    return num / (sx * sy)


def safe_spearman(xs, ys):
    """Spearman rank correlation."""
    n = len(xs)
    if n < 3:
        return None
    rx = _rank_list(xs)
    ry = _rank_list(ys)
    return safe_pearson(rx, ry)


def _rank_list(vals):
    """Return rank positions (1-based average ranks) for a list of values."""
    sorted_idx = sorted(range(len(vals)), key=lambda i: vals[i])
    ranks = [0.0] * len(vals)
    i = 0
    while i < len(vals):
        j = i
        while j < len(vals) - 1 and vals[sorted_idx[j]] == vals[sorted_idx[j + 1]]:
            j += 1
        avg_rank = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[sorted_idx[k]] = avg_rank
        i = j + 1
    return ranks


def rank_tickers(signal_values: dict) -> dict:
    """
    Given {ticker: value_or_None}, return {ticker: rank} where rank=1 is best
    (highest value).  Tickers with None value are ranked last.
    """
    valid = [(t, v) for t, v in signal_values.items() if v is not None]
    none_tickers = [t for t, v in signal_values.items() if v is None]

    # Sort descending so rank 1 = highest
    valid.sort(key=lambda x: x[1], reverse=True)

    ranks = {}
    i = 0
    while i < len(valid):
        j = i
        while (
            j < len(valid) - 1
            and valid[j][1] == valid[j + 1][1]
        ):
            j += 1
        avg_rank = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[valid[k][0]] = avg_rank
        i = j + 1

    last_rank = len(valid) + 1
    for t in none_tickers:
        ranks[t] = last_rank

    return ranks


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def run(data_path: Path, out_path: Path):
    print(f"Loading {data_path} …")
    with open(data_path) as f:
        data = json.load(f)

    scorecard_rows: list = data.get("scorecard_rows", [])
    trades: list = data.get("trades", [])

    print(f"  scorecard_rows : {len(scorecard_rows):,}")
    print(f"  trades         : {len(trades):,}")

    # ------------------------------------------------------------------
    # 1.  Index scorecard rows by date
    # ------------------------------------------------------------------
    rows_by_date: dict[str, list] = defaultdict(list)
    for row in scorecard_rows:
        rows_by_date[row["date"]].append(row)

    # ------------------------------------------------------------------
    # 2.  Build (date, ticker) → row lookup
    # ------------------------------------------------------------------
    row_lookup: dict[tuple, dict] = {}
    for row in scorecard_rows:
        key = (row["date"], row["ticker"])
        row_lookup[key] = row

    # ------------------------------------------------------------------
    # 3.  Build trade index: (entry_date, ticker) → alpha
    # ------------------------------------------------------------------
    trade_lookup: dict[tuple, float] = {}
    for t in trades:
        key = (t["entry_date"], t["ticker"])
        trade_lookup[key] = t["alpha"]

    # list of (date, ticker, alpha) — one per actual deployment
    actual_deployments = [
        (t["entry_date"], t["ticker"], t["alpha"])
        for t in trades
    ]

    print(f"\nRunning attribution for {len(SIGNALS)} signals …\n")

    results = {}

    for sig_name, extractor in SIGNALS.items():
        # --------------------------------------------------------------
        # A.  For each date: compute signal values & ranks for all tickers
        # --------------------------------------------------------------
        date_ranks: dict[str, dict] = {}        # date → {ticker: rank}
        date_top1: dict[str, str] = {}          # date → best ticker under S
        date_signal_vals: dict[str, dict] = {}  # date → {ticker: value}

        for date, rows in rows_by_date.items():
            sig_vals = {}
            for row in rows:
                v = extractor(row)
                try:
                    sig_vals[row["ticker"]] = float(v) if v is not None else None
                except (TypeError, ValueError):
                    sig_vals[row["ticker"]] = None

            ranks = rank_tickers(sig_vals)
            date_ranks[date] = ranks
            date_signal_vals[date] = sig_vals

            # top-1 ticker (break ties by first seen)
            best_ticker = None
            best_rank = float("inf")
            for ticker, r in ranks.items():
                if r < best_rank:
                    best_rank = r
                    best_ticker = ticker
            date_top1[date] = best_ticker

        # --------------------------------------------------------------
        # B.  Per-trade statistics
        # --------------------------------------------------------------
        rank1_alphas = []          # alpha when deployed ticker was rank=1 under S
        rank_other_alphas = []     # alpha when rank > 1
        per_trade_ranks = []       # (rank, alpha) pairs for spearman
        per_trade_sig_vals = []    # (signal_value, alpha) for IC (Pearson)
        agreement_count = 0
        total_trade_count = 0

        for date, ticker, alpha in actual_deployments:
            if date not in date_ranks:
                continue
            total_trade_count += 1
            rank = date_ranks[date].get(ticker, float("inf"))
            sig_val = date_signal_vals[date].get(ticker)

            per_trade_ranks.append((rank, alpha))
            if sig_val is not None:
                per_trade_sig_vals.append((sig_val, alpha))

            # agreement = signal S also picked this ticker as rank=1
            if rank <= 1.5:   # handles exact-tie rank=1 (average 1.0 or 1.5)
                agreement_count += 1
                rank1_alphas.append(alpha)
            else:
                rank_other_alphas.append(alpha)

        agreement_rate = (
            agreement_count / total_trade_count if total_trade_count else 0.0
        )

        mean_alpha_all = (
            statistics.mean([a for _, _, a in actual_deployments]) if actual_deployments else 0.0
        )
        mean_alpha_rank1 = (
            statistics.mean(rank1_alphas) if rank1_alphas else float("nan")
        )
        mean_alpha_rank_other = (
            statistics.mean(rank_other_alphas) if rank_other_alphas else float("nan")
        )

        # avg rank of deployed ticker under this signal
        avg_deployed_rank = (
            statistics.mean([r for r, _ in per_trade_ranks]) if per_trade_ranks else float("nan")
        )

        # Information Coefficient (Pearson between signal value and alpha)
        ic = None
        if per_trade_sig_vals:
            sig_vals_list, alpha_list = zip(*per_trade_sig_vals)
            ic = safe_pearson(list(sig_vals_list), list(alpha_list))

        # Spearman between rank (lower = better) and alpha
        spearman = None
        if per_trade_ranks:
            ranks_list, alpha_list2 = zip(*per_trade_ranks)
            # Note: lower rank → higher expected alpha, so we expect negative correlation
            spearman = safe_spearman(list(ranks_list), list(alpha_list2))

        # standalone win rate = fraction of rank=1 days that produced positive alpha
        standalone_wins = sum(1 for a in rank1_alphas if a > 0)
        standalone_win_rate = (
            standalone_wins / len(rank1_alphas) if rank1_alphas else float("nan")
        )

        results[sig_name] = {
            "signal": sig_name,
            "total_trades": total_trade_count,
            "agreement_count": agreement_count,
            "agreement_rate": round(agreement_rate, 4),
            "mean_alpha_all": round(mean_alpha_all, 5),
            "mean_alpha_rank1": round(mean_alpha_rank1, 5) if not math.isnan(mean_alpha_rank1) else None,
            "mean_alpha_rank_other": round(mean_alpha_rank_other, 5) if not math.isnan(mean_alpha_rank_other) else None,
            "ic_pearson": round(ic, 5) if ic is not None else None,
            "spearman_rank_vs_alpha": round(spearman, 5) if spearman is not None else None,
            "standalone_win_rate": round(standalone_win_rate, 4) if not math.isnan(standalone_win_rate) else None,
            "avg_deployed_rank": round(avg_deployed_rank, 2) if not math.isnan(avg_deployed_rank) else None,
            "rank1_n": len(rank1_alphas),
            "rank_other_n": len(rank_other_alphas),
        }

    # ------------------------------------------------------------------
    # 4.  Print results table sorted by IC descending
    # ------------------------------------------------------------------
    sorted_results = sorted(
        results.values(),
        key=lambda x: (x["ic_pearson"] is not None, x["ic_pearson"] or 0.0),
        reverse=True,
    )

    col_w = 20
    header = (
        f"{'Signal':<{col_w}}"
        f"{'Agreement%':>12}"
        f"{'Alpha (all)':>13}"
        f"{'Alpha (rank=1)':>16}"
        f"{'Alpha (rank>1)':>16}"
        f"{'IC':>8}"
        f"{'Spearman':>10}"
        f"{'Win%(r1)':>10}"
        f"{'AvgRank':>9}"
        f"{'N(r1)':>7}"
    )
    sep = "-" * len(header)
    print(sep)
    print(header)
    print(sep)

    for r in sorted_results:
        agr = f"{r['agreement_rate'] * 100:.1f}%"
        a_all = f"{r['mean_alpha_all'] * 100:+.2f}%"
        a_r1 = (
            f"{r['mean_alpha_rank1'] * 100:+.2f}%"
            if r["mean_alpha_rank1"] is not None
            else "  N/A"
        )
        a_ro = (
            f"{r['mean_alpha_rank_other'] * 100:+.2f}%"
            if r["mean_alpha_rank_other"] is not None
            else "  N/A"
        )
        ic_s = f"{r['ic_pearson']:+.4f}" if r["ic_pearson"] is not None else "  N/A"
        sp_s = (
            f"{r['spearman_rank_vs_alpha']:+.4f}"
            if r["spearman_rank_vs_alpha"] is not None
            else "  N/A"
        )
        wr_s = (
            f"{r['standalone_win_rate'] * 100:.1f}%"
            if r["standalone_win_rate"] is not None
            else "  N/A"
        )
        ar_s = f"{r['avg_deployed_rank']:.2f}" if r["avg_deployed_rank"] is not None else "N/A"

        print(
            f"{r['signal']:<{col_w}}"
            f"{agr:>12}"
            f"{a_all:>13}"
            f"{a_r1:>16}"
            f"{a_ro:>16}"
            f"{ic_s:>8}"
            f"{sp_s:>10}"
            f"{wr_s:>10}"
            f"{ar_s:>9}"
            f"{r['rank1_n']:>7}"
        )

    print(sep)
    print()

    # ------------------------------------------------------------------
    # 5.  Interpretation summary
    # ------------------------------------------------------------------
    positive_ic = [r["signal"] for r in sorted_results if r["ic_pearson"] and r["ic_pearson"] > 0]
    negative_ic = [r["signal"] for r in sorted_results if r["ic_pearson"] and r["ic_pearson"] < 0]
    noise = [r["signal"] for r in sorted_results if r["ic_pearson"] is None or abs(r["ic_pearson"]) < 0.02]

    print("=== INTERPRETATION SUMMARY ===\n")
    print(f"Positive IC signals  ({len(positive_ic)}): {', '.join(positive_ic) or 'none'}")
    print(f"Negative IC signals  ({len(negative_ic)}): {', '.join(negative_ic) or 'none'}")
    print(f"Near-zero / noisy    ({len(noise)}):  {', '.join(noise) or 'none'}")
    print()

    # Lift over baseline
    baseline = results.get("composite", {})
    baseline_ic = baseline.get("ic_pearson") or 0.0
    print(f"Composite (baseline) IC: {baseline_ic:+.4f}")
    print()
    print("Per-signal lift vs composite IC:")
    for r in sorted_results:
        if r["signal"] == "composite":
            continue
        ic_val = r["ic_pearson"]
        if ic_val is not None:
            delta = ic_val - baseline_ic
            marker = " ✓" if ic_val > 0 else (" ✗" if ic_val < 0 else "")
            print(f"  {r['signal']:<20} IC={ic_val:+.4f}  delta_vs_composite={delta:+.4f}{marker}")
        else:
            print(f"  {r['signal']:<20} IC=  N/A")

    # ------------------------------------------------------------------
    # 6.  Save JSON report
    # ------------------------------------------------------------------
    report = {
        "source_file": str(data_path),
        "total_trades_analyzed": len(actual_deployments),
        "signals_tested": len(SIGNALS),
        "results_sorted_by_ic": sorted_results,
        "summary": {
            "positive_ic_signals": positive_ic,
            "negative_ic_signals": negative_ic,
            "noise_signals": noise,
            "composite_ic": baseline_ic,
        },
    }
    with open(out_path, "w") as f:
        json.dump(report, f, indent=2)
    print(f"\nReport saved → {out_path}")


# ---------------------------------------------------------------------------
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Per-signal standalone attribution")
    parser.add_argument(
        "--data",
        default="full_agent_replay_24m_postfix.json",
        help="Path to replay JSON",
    )
    parser.add_argument(
        "--out",
        default="signal_attribution_report.json",
        help="Output JSON report path",
    )
    args = parser.parse_args()

    data_path = Path(args.data)
    if not data_path.is_absolute():
        data_path = Path("/Users/simonwang/Desktop/MYPEICE") / data_path

    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = Path("/Users/simonwang/Desktop/MYPEICE") / out_path

    run(data_path, out_path)
