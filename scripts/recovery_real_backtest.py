"""Recovery Engine Real Data Backtest.

Pulls actual price history from yfinance, runs the recovery engine on
historical dates, computes forward returns, then runs through the final
validation framework to answer:

    "Does the Recovery Engine actually distinguish true repair from false bounce?"

Method:
    For each ticker, scan a rolling window.
    On each eligible date (drawdown >= 5%), score the engine.
    Record actual T+1, T+3, T+5 forward returns.
    Feed into recovery_final_validation.py.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from datetime import date, timedelta

# --- load engine and validation modules ---
def _load(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod

ROOT = Path(__file__).parent.parent
engine_mod = _load("recovery_engine", str(ROOT / "src/mypeice/agents/investment/recovery_engine.py"))
prices_mod = _load("prices", str(ROOT / "src/mypeice/agents/investment/prices.py"))
val_mod = _load("recovery_final_validation", str(ROOT / "scripts/recovery_final_validation.py"))

RecoveryEngine = engine_mod.RecoveryEngine
PriceService = prices_mod.PriceService
build_final_validation_report = val_mod.build_final_validation_report
build_final_verdict = val_mod.build_final_verdict

# --- Universe: tickers with known decline/recovery history 2023-2025 ---
UNIVERSE = [
    # AI/semiconductor - had sharp drops and recoveries
    "NVDA", "AMD", "SMCI", "MRVL", "AVGO",
    # Mega cap corrections
    "META", "GOOGL", "MSFT", "AMZN",
    # High-vol names with multiple cycles
    "TSLA", "COIN",
    # Biotech / event-driven declines
    "MRNA", "BNTX", "NVAX",
    # Rate-sensitive / macro names
    "NFLX", "SHOP", "SNAP",
    # Additional names with known volatile histories
    "PYPL", "UBER", "ABNB", "ZM",
]

BENCHMARK = "SPY"
SCAN_START = "2023-01-01"
SCAN_END = "2025-03-01"   # leave room for T+5 forward window
LOOKBACK_DAYS = 45        # price history window fed to engine
FORWARD_DAYS = 7          # days to fetch after scan date for forward returns
MIN_DRAWDOWN = 0.05


def _trading_dates(start: str, end: str) -> list[str]:
    """Weekly sampling — advance to Monday if start is weekend, then step 7 days."""
    s = date.fromisoformat(start)
    e = date.fromisoformat(end)
    # Snap to nearest Monday
    days_to_monday = (7 - s.weekday()) % 7
    if days_to_monday:
        s += timedelta(days=days_to_monday)
    out = []
    cur = s
    while cur <= e:
        out.append(cur.isoformat())
        cur += timedelta(days=7)
    return out


def _forward_return(prices: list[dict], as_of: str, offset_days: int) -> float | None:
    """Nth next close relative to as_of close."""
    dates = [r["date"] for r in prices]
    if as_of not in dates:
        return None
    idx = dates.index(as_of)
    ahead = idx + offset_days
    if ahead >= len(prices):
        return None
    base = prices[idx]["close"]
    fwd  = prices[ahead]["close"]
    return round((fwd - base) / base, 6) if base else None


def run_backtest(verbose: bool = True) -> list[dict]:
    ps = PriceService()
    engine = RecoveryEngine(ps, benchmark=BENCHMARK)

    scan_dates = _trading_dates(SCAN_START, SCAN_END)
    rows: list[dict] = []

    if verbose:
        print(f"Scanning {len(UNIVERSE)} tickers × {len(scan_dates)} dates")
        print(f"Window: {SCAN_START} → {SCAN_END}  (weekly sampling)\n")

    for ticker in UNIVERSE:
        # Pull full price history once per ticker
        fetch_end = (date.fromisoformat(SCAN_END) + timedelta(days=FORWARD_DAYS + 10)).isoformat()
        try:
            all_prices = ps.get_price_range(ticker, SCAN_START, fetch_end)
        except Exception as e:
            if verbose:
                print(f"  {ticker}: price fetch failed — {e}")
            continue

        if len(all_prices) < LOOKBACK_DAYS + 5:
            if verbose:
                print(f"  {ticker}: insufficient history ({len(all_prices)} rows)")
            continue

        price_dates = [r["date"] for r in all_prices]
        ticker_hits = 0

        for scan_date in scan_dates:
            if scan_date not in price_dates:
                continue

            # Feed engine a lookback window ending at scan_date
            idx = price_dates.index(scan_date)
            if idx < LOOKBACK_DAYS:
                continue
            window = all_prices[max(0, idx - LOOKBACK_DAYS): idx + 1]

            try:
                result = engine.analyze_many(
                    [ticker],
                    as_of=scan_date,
                )
            except Exception as e:
                continue

            candidates = result.get("candidates", [])
            if not candidates:
                continue

            r = candidates[0]
            if not r.get("eligible", False):
                continue  # below drawdown threshold — skip

            status = r.get("status", "NO_TRADE")
            if status == "NO_TRADE":
                continue  # not surfaced as a candidate — skip

            # Forward returns
            f1 = _forward_return(all_prices, scan_date, 1)
            f3 = _forward_return(all_prices, scan_date, 3)
            f5 = _forward_return(all_prices, scan_date, 5)

            if f1 is None or f3 is None:
                continue  # can't evaluate

            row = {
                "ticker": ticker,
                "date": scan_date,
                # V2 (with engine, no WM in this run)
                "wm_status": status,
                "ohlcv_status": status,  # no WM → same
                "wm_decline_origin": r.get("decline_classification", {}).get("origin", "unknown"),
                "ohlcv_decline_origin": r.get("decline_classification", {}).get("origin", "unknown"),
                "wm_score": r.get("score", 0.0),
                "ohlcv_score": r.get("score", 0.0),
                "wm_source": "ohlcv_inferred",
                "repair_stage_confirmed": False,
                "direction_shift_detected": False,
                "memory_stance": "no_memory",
                "future_1d_return": f1,
                "future_3d_return": f3,
                "future_5d_return": f5 or 0.0,
                "days_to_confirmed": None,
            }
            rows.append(row)
            ticker_hits += 1

        if verbose and ticker_hits > 0:
            print(f"  {ticker}: {ticker_hits} eligible candidate dates")

    return rows


def print_report(rows: list[dict]) -> None:
    report = build_final_validation_report(rows)
    verdict = build_final_verdict(report)

    print("\n" + "=" * 60)
    print("RECOVERY ENGINE — REAL DATA BACKTEST RESULTS")
    print("=" * 60)
    print(f"Total eligible candidate observations: {len(rows)}")

    # State distribution
    from collections import Counter
    dist = Counter(r["wm_status"] for r in rows)
    print("\nState distribution:")
    for state, count in sorted(dist.items(), key=lambda x: -x[1]):
        pct = count / len(rows) * 100
        print(f"  {state:<30} {count:>4}  ({pct:.1f}%)")

    # Decline origin distribution
    origins = Counter(r["wm_decline_origin"] for r in rows)
    print("\nDecline origin distribution:")
    for origin, count in sorted(origins.items(), key=lambda x: -x[1]):
        print(f"  {origin:<30} {count:>4}")

    # --- Audit 1: False Bounce Precision ---
    fb = report["false_bounce_precision"]
    print("\n--- Audit 1: False Bounce Precision ---")
    print(f"  FALSE_BOUNCE observations:     {fb.get('false_bounce_count', 0)}")
    if fb.get("false_bounce_count", 0) > 0:
        print(f"  Continued declining 3D:        {fb.get('continued_decline_rate_3d', 0):.1%}   (gate: >60%)")
        print(f"  Continued declining 1D:        {fb.get('continued_decline_rate_1d', 0):.1%}")
        print(f"  Continued declining 5D:        {fb.get('continued_decline_rate_5d', 0):.1%}")
        print(f"  Avg 3D forward return:         {fb.get('avg_future_3d_return', 0):.2%}")
        print(f"  Gate passed:                   {'YES' if fb.get('gate_passed') else 'NO'}")

    # --- Audit 2: Confirmed Recovery Precision ---
    cr = report["confirmed_recovery_precision"]
    print("\n--- Audit 2: Confirmed Recovery Precision ---")
    print(f"  CONFIRMED_RECOVERY observations: {cr.get('confirmed_recovery_count', 0)}")
    if cr.get("confirmed_recovery_count", 0) > 0:
        print(f"  Up 3D:                         {cr.get('up_rate_3d', 0):.1%}   (gate: >60%)")
        print(f"  Up 1D:                         {cr.get('up_rate_1d', 0):.1%}")
        print(f"  Up 5D:                         {cr.get('up_rate_5d', 0):.1%}")
        print(f"  Avg 3D forward return:         {cr.get('avg_future_3d_return', 0):.2%}")
        print(f"  Gate passed:                   {'YES' if cr.get('gate_passed') else 'NO'}")

    # --- Audit 3: Early Recovery Lead Time ---
    er = report["early_recovery_lead_time"]
    print("\n--- Audit 3: Early Recovery Lead Time ---")
    print(f"  EARLY_RECOVERY observations:   {er.get('early_recovery_count', 0)}")
    if er.get("early_recovery_count", 0) > 0:
        print(f"  Transition rate:               {er.get('transition_rate', 0):.1%}   (noise if <30%)")
        print(f"  Median days to CONFIRMED:      {er.get('median_days_to_confirm')}")
        print(f"  Is noise:                      {'YES' if er.get('is_noise_flag') else 'NO'}")

    # --- Audit 4: Decline Classification ---
    dc = report["decline_classification_utility"]
    print("\n--- Audit 4: Decline Classification Utility ---")
    print(f"  Recovery candidates total:     {dc.get('recovery_candidate_count', 0)}")
    by_origin = dc.get("by_origin", {})
    if by_origin:
        print("  Recovery rate by decline type:")
        for origin, stats in sorted(by_origin.items(), key=lambda x: -x[1].get("recovery_rate_3d", 0)):
            rel = "reliable" if stats.get("reliable") else "small-n"
            print(f"    {origin:<25} {stats['recovery_rate_3d']:.1%}  (n={stats['count']}, {rel})")
        disp = dc.get("recovery_rate_dispersion")
        print(f"  Rate dispersion (reliable origins): {f'{disp:.1%}' if disp is not None else 'N/A (need ≥2 reliable origins)'}")
        print(f"  Classification useful:         {'YES' if dc.get('classification_is_useful') else 'NO'}")

    # --- Audit 5: WM Ablation (no WM in this run — all same) ---
    abl = report["world_model_ablation"]
    print("\n--- Audit 5: World Model Ablation ---")
    print("  (No WM provider in this run — V1 = V2. Ablation requires WM replay data.)")
    print(f"  Ablation positive:             {'YES' if abl.get('wm_ablation_positive') else 'NO'}")

    # --- Raw 3D return by state ---
    print("\n--- Raw 3D forward return by state ---")
    from collections import defaultdict
    by_state: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        by_state[r["wm_status"]].append(r["future_3d_return"])
    for state, rets in sorted(by_state.items()):
        avg = sum(rets) / len(rets)
        pos_rate = sum(1 for x in rets if x > 0) / len(rets)
        print(f"  {state:<30} avg={avg:+.2%}  up_rate={pos_rate:.1%}  n={len(rets)}")

    # --- Verdict ---
    print("\n" + "=" * 60)
    print(f"FINAL VERDICT:  {verdict['final_verdict']}")
    print(f"Gates passed:   {verdict['gates_passed']}/3")
    print(f"  FALSE_BOUNCE precision gate:    {'PASS' if verdict['gates']['false_bounce_precision_gate'] else 'FAIL'}")
    print(f"  CONFIRMED_RECOVERY gate:        {'PASS' if verdict['gates']['confirmed_recovery_precision_gate'] else 'FAIL'}")
    print(f"  WM ablation gate:               {'PASS' if verdict['gates']['world_model_ablation_positive'] else 'FAIL (no WM data)'}")
    print(f"Proceed to Catalyst Layer:       {'YES' if verdict['proceed_to_next_layer'] else 'NOT YET'}")
    for note in verdict.get("notes", []):
        print(f"  Note: {note}")
    print("=" * 60)


if __name__ == "__main__":
    import csv, json
    rows = run_backtest(verbose=True)
    if not rows:
        print("No eligible observations found.")
    else:
        # Save raw observations to CSV
        out_path = ROOT / "data" / "recovery_backtest_observations.csv"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = [
            "ticker", "date", "wm_status", "ohlcv_status",
            "wm_decline_origin", "ohlcv_decline_origin",
            "wm_score", "ohlcv_score", "wm_source",
            "repair_stage_confirmed", "direction_shift_detected", "memory_stance",
            "future_1d_return", "future_3d_return", "future_5d_return", "days_to_confirmed",
        ]
        with open(out_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        print(f"\nSaved {len(rows)} rows → {out_path}")
        print_report(rows)
