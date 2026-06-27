"""Recovery Engine — Score Decile Audit + World Model Ablation.

Two separate analyses:

Part 1: Score Decile Audit (OHLCV-only, 2023-2025 backtest)
    Bucket candidates by recovery score into 8 bands.
    Measure future_3d_up_rate, avg_future_3d_return, future_3d_alpha per bucket.
    Goal: Is score monotonically ordered with outcomes?

Part 2: World Model Ablation (WM window: 2026-05-06 → present)
    Run engine twice on same dates/tickers:
        V1 = OHLCV only (no WM provider)
        V2 = OHLCV + WorldModelContextProvider
    Compare:
        - FALSE_BOUNCE precision
        - CONFIRMED_RECOVERY precision
        - Decline classification distribution
"""
from __future__ import annotations

import importlib.util
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

# ── module loading ─────────────────────────────────────────────────────────────

ROOT = Path(__file__).parent.parent


def _load(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


prices_mod = _load("prices", ROOT / "src/mypeice/agents/investment/prices.py")
engine_mod = _load("recovery_engine", ROOT / "src/mypeice/agents/investment/recovery_engine.py")
val_mod = _load("recovery_final_validation", ROOT / "scripts/recovery_final_validation.py")

PriceService = prices_mod.PriceService
RecoveryEngine = engine_mod.RecoveryEngine

# ── constants ──────────────────────────────────────────────────────────────────

SCORE_BUCKETS = [
    (50, 55), (55, 60), (60, 65), (65, 70),
    (70, 75), (75, 80), (80, 85), (85, 100),
]

UNIVERSE_HISTORICAL = [
    "NVDA", "AMD", "SMCI", "MRVL", "AVGO",
    "META", "GOOGL", "MSFT", "AMZN",
    "TSLA", "COIN",
    "MRNA", "BNTX", "NVAX",
    "NFLX", "SHOP", "SNAP",
    "PYPL", "UBER", "ABNB", "ZM",
]

UNIVERSE_WM = [
    # tickers that appear in the WM DB
    "AMD", "AMZN", "AVGO", "GOOGL", "META", "MRVL",
    "MSFT", "NVDA", "SMCI", "TSLA", "CRDO", "CRWD",
    "NET", "PANW", "PLTR", "QCOM",
]

BENCHMARK = "SPY"
HIST_START = "2023-01-01"
HIST_END = "2025-03-01"
WM_SCAN_START = "2026-05-06"
WM_SCAN_END = "2026-05-30"   # leave ≥7 trading days for forward returns
LOOKBACK_DAYS = 45


# ── helpers ────────────────────────────────────────────────────────────────────

def _trading_mondays(start: str, end: str) -> list[str]:
    s = date.fromisoformat(start)
    e = date.fromisoformat(end)
    days_to_monday = (7 - s.weekday()) % 7
    if days_to_monday:
        s += timedelta(days=days_to_monday)
    out = []
    cur = s
    while cur <= e:
        out.append(cur.isoformat())
        cur += timedelta(days=7)
    return out


def _forward_return(prices: list[dict], as_of: str, offset: int) -> float | None:
    dates = [r["date"] for r in prices]
    if as_of not in dates:
        return None
    idx = dates.index(as_of)
    ahead = idx + offset
    if ahead >= len(prices):
        return None
    base = prices[idx]["close"]
    fwd = prices[ahead]["close"]
    return round((fwd - base) / base, 6) if base else None


def _fetch_all(ps: PriceService, tickers: list[str], start: str, end: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for t in tickers:
        fetch_end = (date.fromisoformat(end) + timedelta(days=15)).isoformat()
        try:
            rows = ps.get_price_range(t, start, fetch_end)
            if len(rows) >= LOOKBACK_DAYS + 5:
                out[t] = rows
        except Exception as e:
            print(f"  {t}: fetch failed — {e}")
    return out


def _scan(
    engine: RecoveryEngine,
    price_map: dict[str, list[dict]],
    benchmark_prices: list[dict],
    scan_dates: list[str],
    label: str,
) -> list[dict]:
    rows: list[dict] = []
    for ticker, all_prices in price_map.items():
        price_dates = [r["date"] for r in all_prices]
        for scan_date in scan_dates:
            if scan_date not in price_dates:
                continue
            idx = price_dates.index(scan_date)
            if idx < LOOKBACK_DAYS:
                continue
            try:
                result = engine.analyze_many([ticker], as_of=scan_date)
            except Exception:
                continue
            candidates = result.get("candidates", [])
            if not candidates:
                continue
            r = candidates[0]
            if not r.get("eligible", False):
                continue
            status = r.get("status", "NO_TRADE")
            if status == "NO_TRADE":
                continue

            f1 = _forward_return(all_prices, scan_date, 1)
            f3 = _forward_return(all_prices, scan_date, 3)
            f5 = _forward_return(all_prices, scan_date, 5)
            if f1 is None or f3 is None:
                continue

            # Benchmark 3D return for alpha
            b3 = _forward_return(benchmark_prices, scan_date, 3)
            alpha_3d = round(f3 - b3, 6) if b3 is not None else None

            rows.append({
                "ticker": ticker,
                "date": scan_date,
                "label": label,
                "score": r.get("score", 0.0),
                "status": status,
                "decline_origin": r.get("decline_classification", {}).get("origin", "unknown"),
                "decline_source": r.get("decline_classification", {}).get("source", "unknown"),
                "future_1d_return": f1,
                "future_3d_return": f3,
                "future_5d_return": f5 or 0.0,
                "future_3d_alpha": alpha_3d,
                "days_to_confirmed": None,
                # for validation framework compatibility
                "wm_status": status,
                "ohlcv_status": status,
                "wm_decline_origin": r.get("decline_classification", {}).get("origin", "unknown"),
                "ohlcv_decline_origin": r.get("decline_classification", {}).get("origin", "unknown"),
                "wm_score": r.get("score", 0.0),
                "ohlcv_score": r.get("score", 0.0),
                "wm_source": r.get("decline_classification", {}).get("source", "ohlcv_inferred"),
                "repair_stage_confirmed": False,
                "direction_shift_detected": False,
                "memory_stance": "no_memory",
            })
    return rows


# ── Part 1: Score Decile Audit ─────────────────────────────────────────────────

def run_score_decile_audit() -> list[dict]:
    print("\n" + "=" * 60)
    print("PART 1: SCORE DECILE AUDIT  (2023-2025, OHLCV-only)")
    print("=" * 60)
    ps = PriceService()
    engine = RecoveryEngine(ps, benchmark=BENCHMARK)
    scan_dates = _trading_mondays(HIST_START, HIST_END)
    print(f"Fetching prices for {len(UNIVERSE_HISTORICAL)} tickers...")
    price_map = _fetch_all(ps, UNIVERSE_HISTORICAL, HIST_START, HIST_END)
    bm_prices = ps.get_price_range(BENCHMARK, HIST_START,
                                   (date.fromisoformat(HIST_END) + timedelta(days=15)).isoformat())
    print(f"Loaded {len(price_map)} tickers. Scanning {len(scan_dates)} dates...")
    rows = _scan(engine, price_map, bm_prices, scan_dates, label="ohlcv")
    print(f"Collected {len(rows)} eligible observations.\n")
    return rows


def print_decile_report(rows: list[dict]) -> None:
    if not rows:
        print("No data.")
        return

    print(f"{'Bucket':<10} {'N':>4}  {'up_rate_3d':>10}  {'avg_3d_ret':>11}  {'avg_3d_alpha':>13}")
    print("-" * 56)

    bucket_data: dict[str, list] = {f"{lo}-{hi}": [] for lo, hi in SCORE_BUCKETS}
    bucket_data["below_50"] = []

    for r in rows:
        score = r["score"]
        placed = False
        for lo, hi in SCORE_BUCKETS:
            if lo <= score < hi:
                bucket_data[f"{lo}-{hi}"].append(r)
                placed = True
                break
        if not placed and score < 50:
            bucket_data["below_50"].append(r)

    monotonic_check: list[float] = []

    for label, bucket_rows in bucket_data.items():
        if label == "below_50":
            continue
        n = len(bucket_rows)
        if n == 0:
            print(f"  {label:<10} {'—':>4}")
            continue
        returns = [r["future_3d_return"] for r in bucket_rows]
        alphas = [r["future_3d_alpha"] for r in bucket_rows if r["future_3d_alpha"] is not None]
        up_rate = sum(1 for x in returns if x > 0) / n
        avg_ret = sum(returns) / n
        avg_alpha = sum(alphas) / len(alphas) if alphas else float("nan")
        monotonic_check.append(up_rate)
        print(f"  {label:<10} {n:>4}  {up_rate:>10.1%}  {avg_ret:>+10.2%}%  {avg_alpha:>+12.2%}%")

    # Monotonicity check
    print()
    is_monotonic = all(
        monotonic_check[i] <= monotonic_check[i + 1]
        for i in range(len(monotonic_check) - 1)
        if monotonic_check[i] != monotonic_check[i + 1]
    )
    # Spearman-like: count concordant vs discordant adjacent pairs
    concordant = sum(
        1 for i in range(len(monotonic_check) - 1)
        if monotonic_check[i] < monotonic_check[i + 1]
    )
    discordant = sum(
        1 for i in range(len(monotonic_check) - 1)
        if monotonic_check[i] > monotonic_check[i + 1]
    )
    total_pairs = concordant + discordant
    trend_ratio = concordant / total_pairs if total_pairs else 0.0

    print(f"Monotonicity: {'STRICT' if is_monotonic else 'NOT STRICT'}")
    print(f"Concordant adjacent pairs: {concordant}/{total_pairs}  ({trend_ratio:.0%} trending upward)")
    if trend_ratio >= 0.7:
        print("→ Score has meaningful monotonic ordering. Threshold tuning is JUSTIFIED.")
    elif trend_ratio >= 0.5:
        print("→ Score has weak monotonic tendency. Tuning may help marginally.")
    else:
        print("→ Score is NOT monotonically ordered. Fix score construction BEFORE threshold tuning.")

    # Status breakdown per bucket
    print("\nStatus breakdown by bucket:")
    print(f"{'Bucket':<10}  {'FALSE_BOUNCE':>12}  {'EARLY_REC':>10}  {'CONFIRMED':>10}")
    print("-" * 50)
    for label, bucket_rows in bucket_data.items():
        if label == "below_50" or not bucket_rows:
            continue
        fb = sum(1 for r in bucket_rows if r["status"] == "FALSE_BOUNCE")
        er = sum(1 for r in bucket_rows if r["status"] == "EARLY_RECOVERY")
        cr = sum(1 for r in bucket_rows if r["status"] == "CONFIRMED_RECOVERY")
        n = len(bucket_rows)
        print(f"  {label:<10}  {fb/n:>11.1%}  {er/n:>9.1%}  {cr/n:>9.1%}")


# ── Part 2: World Model Ablation ───────────────────────────────────────────────

def run_wm_ablation() -> tuple[list[dict], list[dict]]:
    print("\n" + "=" * 60)
    print(f"PART 2: WORLD MODEL ABLATION  ({WM_SCAN_START} → {WM_SCAN_END})")
    print("=" * 60)

    ps = PriceService()

    # V1: OHLCV only
    engine_v1 = RecoveryEngine(ps, benchmark=BENCHMARK)

    # V2: WM enhanced
    try:
        sys.path.insert(0, str(ROOT / "src"))
        from mypeice.agents.investment.storage import InvestmentStore
        from mypeice.agents.investment.world_model_store import WorldModelStore
        from mypeice.agents.investment.world_model_context import WorldModelContextProvider
        wm_provider = WorldModelContextProvider(WorldModelStore(InvestmentStore()))
        engine_v2 = RecoveryEngine(ps, benchmark=BENCHMARK,
                                   world_model_context_provider=wm_provider)
        print("WorldModelContextProvider loaded successfully.")
    except Exception as e:
        print(f"Failed to load WM provider: {e}")
        return [], []

    scan_dates = _trading_mondays(WM_SCAN_START, WM_SCAN_END)
    print(f"Fetching prices for {len(UNIVERSE_WM)} tickers...")
    price_map = _fetch_all(ps, UNIVERSE_WM, WM_SCAN_START, WM_SCAN_END)
    bm_prices = ps.get_price_range(BENCHMARK, WM_SCAN_START,
                                   (date.fromisoformat(WM_SCAN_END) + timedelta(days=15)).isoformat())

    print(f"Loaded {len(price_map)} tickers. Scanning {len(scan_dates)} dates each version...")
    rows_v1 = _scan(engine_v1, price_map, bm_prices, scan_dates, label="ohlcv")
    rows_v2 = _scan(engine_v2, price_map, bm_prices, scan_dates, label="wm")
    print(f"V1 observations: {len(rows_v1)}   V2 observations: {len(rows_v2)}")
    return rows_v1, rows_v2


def print_ablation_report(rows_v1: list[dict], rows_v2: list[dict]) -> None:
    if not rows_v1 and not rows_v2:
        print("No ablation data.")
        return

    def _precision(rows: list[dict], status: str, return_key: str, direction: str) -> dict:
        subset = [r for r in rows if r["status"] == status]
        n = len(subset)
        if n == 0:
            return {"n": 0, "precision": None}
        if direction == "down":
            hit = sum(1 for r in subset if (r.get(return_key) or 0.0) < 0.0)
        else:
            hit = sum(1 for r in subset if (r.get(return_key) or 0.0) > 0.0)
        return {"n": n, "precision": round(hit / n, 3)}

    print("\n--- FALSE_BOUNCE Precision (3D continued decline) ---")
    v1_fb = _precision(rows_v1, "FALSE_BOUNCE", "future_3d_return", "down")
    v2_fb = _precision(rows_v2, "FALSE_BOUNCE", "future_3d_return", "down")
    print(f"  V1 (OHLCV only):    n={v1_fb['n']:>3}   precision={_fmt(v1_fb['precision'])}")
    print(f"  V2 (OHLCV + WM):    n={v2_fb['n']:>3}   precision={_fmt(v2_fb['precision'])}")
    if v1_fb["precision"] is not None and v2_fb["precision"] is not None:
        lift = round(v2_fb["precision"] - v1_fb["precision"], 3)
        print(f"  Lift: {lift:+.1%}  {'↑ WM improves FB precision' if lift > 0 else '↓ WM does not improve FB precision'}")

    print("\n--- CONFIRMED_RECOVERY Precision (3D up) ---")
    v1_cr = _precision(rows_v1, "CONFIRMED_RECOVERY", "future_3d_return", "up")
    v2_cr = _precision(rows_v2, "CONFIRMED_RECOVERY", "future_3d_return", "up")
    print(f"  V1 (OHLCV only):    n={v1_cr['n']:>3}   precision={_fmt(v1_cr['precision'])}")
    print(f"  V2 (OHLCV + WM):    n={v2_cr['n']:>3}   precision={_fmt(v2_cr['precision'])}")
    if v1_cr["precision"] is not None and v2_cr["precision"] is not None:
        lift = round(v2_cr["precision"] - v1_cr["precision"], 3)
        print(f"  Lift: {lift:+.1%}  {'↑ WM improves CR precision' if lift > 0 else '↓ WM does not improve CR precision'}")

    print("\n--- Decline Classification Distribution ---")
    def _origin_dist(rows: list[dict]) -> dict[str, int]:
        d: dict[str, int] = defaultdict(int)
        for r in rows:
            d[r["decline_origin"]] += 1
        return dict(sorted(d.items(), key=lambda x: -x[1]))

    v1_origins = _origin_dist(rows_v1)
    v2_origins = _origin_dist(rows_v2)
    all_origins = sorted(set(list(v1_origins.keys()) + list(v2_origins.keys())))
    print(f"  {'Origin':<30}  {'V1':>6}  {'V2':>6}  {'Δ':>6}")
    print("  " + "-" * 55)
    for o in all_origins:
        a = v1_origins.get(o, 0)
        b = v2_origins.get(o, 0)
        print(f"  {o:<30}  {a:>6}  {b:>6}  {b-a:>+6}")

    print("\n--- State Distribution ---")
    def _state_dist(rows: list[dict]) -> dict[str, int]:
        d: dict[str, int] = defaultdict(int)
        for r in rows:
            d[r["status"]] += 1
        return dict(sorted(d.items(), key=lambda x: -x[1]))

    v1_states = _state_dist(rows_v1)
    v2_states = _state_dist(rows_v2)
    all_states = sorted(set(list(v1_states.keys()) + list(v2_states.keys())))
    n1 = len(rows_v1) or 1
    n2 = len(rows_v2) or 1
    print(f"  {'State':<30}  {'V1 n':>6}  {'V1 %':>6}  {'V2 n':>6}  {'V2 %':>6}")
    print("  " + "-" * 65)
    for s in all_states:
        a = v1_states.get(s, 0)
        b = v2_states.get(s, 0)
        print(f"  {s:<30}  {a:>6}  {a/n1:>5.1%}  {b:>6}  {b/n2:>5.1%}")

    # 3D return by state
    print("\n--- Raw 3D return by state ---")
    print(f"  {'State':<30}  {'V1 avg':>8}  {'V1 up%':>7}  {'V2 avg':>8}  {'V2 up%':>7}")
    print("  " + "-" * 70)
    for s in all_states:
        v1_s = [r["future_3d_return"] for r in rows_v1 if r["status"] == s]
        v2_s = [r["future_3d_return"] for r in rows_v2 if r["status"] == s]
        def _stats(lst):
            if not lst:
                return "  —", "  —"
            avg = sum(lst) / len(lst)
            up = sum(1 for x in lst if x > 0) / len(lst)
            return f"{avg:+.2%}", f"{up:.1%}"
        a1, u1 = _stats(v1_s)
        a2, u2 = _stats(v2_s)
        print(f"  {s:<30}  {a1:>8}  {u1:>7}  {a2:>8}  {u2:>7}")

    # WM-specific: source breakdown
    wm_sourced = [r for r in rows_v2 if r.get("wm_source") == "world_model"]
    ohlcv_fallback = [r for r in rows_v2 if r.get("wm_source") != "world_model"]
    print(f"\n--- WM source breakdown (V2 only) ---")
    print(f"  world_model source:   {len(wm_sourced)}  ({len(wm_sourced)/n2:.1%})")
    print(f"  ohlcv_inferred:       {len(ohlcv_fallback)}  ({len(ohlcv_fallback)/n2:.1%})")


def _fmt(v) -> str:
    return f"{v:.1%}" if v is not None else "—"


# ── Main ───────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import csv

    # Part 1
    hist_rows = run_score_decile_audit()
    print_decile_report(hist_rows)

    # Save Part 1 observations
    if hist_rows:
        out_path = ROOT / "data" / "recovery_backtest_observations.csv"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = [
            "ticker", "date", "label", "score", "status", "decline_origin",
            "decline_source", "future_1d_return", "future_3d_return",
            "future_5d_return", "future_3d_alpha", "days_to_confirmed",
        ]
        with open(out_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(hist_rows)
        print(f"\nSaved {len(hist_rows)} rows → {out_path}")

    # Part 2
    rows_v1, rows_v2 = run_wm_ablation()
    print_ablation_report(rows_v1, rows_v2)

    # Summary
    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    print("Score Decile Audit: see above — is score monotonic?")
    print("WM Ablation: see above — does WM improve classification?")
    print()
    print("Next step decision:")
    print("  IF score is monotonic AND WM ablation positive:")
    print("    → Proceed to threshold calibration.")
    print("  IF score is NOT monotonic:")
    print("    → Fix score construction first. Do not tune thresholds.")
    print("  IF WM ablation is negative:")
    print("    → WM integration needs re-examination.")
