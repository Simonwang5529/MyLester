"""Pre-registered ORB screen evaluation: net-of-cost R, day-clustered CI,
robustness slices, frozen cull verdict. Sizing-independent (R units)."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from statistics import mean, stdev

MIN_TRADES = 30
COST_BPS_PER_SIDE = 5.0
CRIT = 1.7  # frozen conservative critical value for the 90% day-clustered CI
SPLIT_DAY = "2026-05-15"


@dataclass
class Trade:
    ticker: str
    day: str
    r_net: float
    result: str


def pair_trades(rows: list[dict], cost_bps_per_side: float = COST_BPS_PER_SIDE) -> list[Trade]:
    sigs = {(r["ticker"], r["ts"]): r for r in rows if r["stage"] == "signal"}
    out: list[Trade] = []
    for r in rows:
        if r["stage"] != "outcome" or r["result"] == "no_fill":
            continue
        s = sigs.get((r["ticker"], r["ts"]))
        if s is None:
            continue
        # short signals log risk explicitly (stop > entry); longs use entry - invalidation
        risk = s.get("risk")
        if risk is None:
            risk = abs(s["entry"] - s["invalidation"])
        cost_r = (r["fill"] + r["exit"]) * (cost_bps_per_side / 10000.0) / risk
        out.append(Trade(r["ticker"], r["ts"][:10], r["r_multiple"] - cost_r, r["result"]))
    return out


def day_mean_ci(trades: list[Trade], crit: float = CRIT) -> dict:
    by_day: dict[str, list[float]] = defaultdict(list)
    for t in trades:
        by_day[t.day].append(t.r_net)
    day_means = [mean(v) for v in by_day.values()]
    n_days = len(day_means)
    dm = mean(day_means) if day_means else None
    if n_days >= 2:
        sd = stdev(day_means)
        half = crit * sd / (n_days ** 0.5)
        ci = (dm - half, dm + half)
    else:
        ci = (None, None)
    return {"n_trades": len(trades), "n_days": n_days,
            "mean_r": mean([t.r_net for t in trades]) if trades else None,
            "day_mean": dm, "ci_low": ci[0], "ci_high": ci[1]}


def leave_top_k_mean(trades: list[Trade], k: int = 3) -> float | None:
    if len(trades) <= k:
        return None
    rest = sorted((t.r_net for t in trades))[:-k]
    return mean(rest)


def subperiod_means(trades: list[Trade], split_day: str = SPLIT_DAY):
    a = [t.r_net for t in trades if t.day <= split_day]
    b = [t.r_net for t in trades if t.day > split_day]
    return (mean(a) if a else None, mean(b) if b else None)


def drop_best_name_mean(trades: list[Trade]) -> float | None:
    totals: dict[str, float] = defaultdict(float)
    for t in trades:
        totals[t.ticker] += t.r_net
    if len(totals) < 2:
        return None
    best = max(totals, key=totals.get)
    rest = [t.r_net for t in trades if t.ticker != best]
    return mean(rest) if rest else None


def verdict(trades: list[Trade], split_day: str = SPLIT_DAY) -> dict:
    stats = day_mean_ci(trades)
    ltk = leave_top_k_mean(trades)
    sub_a, sub_b = subperiod_means(trades, split_day)
    dbn = drop_best_name_mean(trades)
    metrics = {**stats, "leave_top_3_mean": ltk, "subperiod_a_mean": sub_a,
               "subperiod_b_mean": sub_b, "drop_best_name_mean": dbn}
    if len(trades) < MIN_TRADES:
        return {"verdict": "INSUFFICIENT_N", "tripped": ["insufficient_n"], "metrics": metrics}
    tripped = []
    if stats["mean_r"] is None or stats["mean_r"] <= 0:
        tripped.append("mean_r_nonpositive")
    if stats["ci_low"] is None or stats["ci_low"] <= 0:
        tripped.append("day_ci_includes_zero")
    if ltk is None or ltk <= 0:
        tripped.append("tail_carried")
    if sub_a is None or sub_b is None or sub_a <= 0 or sub_b <= 0:
        tripped.append("subperiod_unstable")
    if dbn is None or dbn <= 0:
        tripped.append("single_name_carried")
    return {"verdict": "CULL" if tripped else "SURVIVE", "tripped": tripped,
            "metrics": metrics}
