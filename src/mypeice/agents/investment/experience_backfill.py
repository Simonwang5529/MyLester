"""Batch outcome labeling for experience_replay rows.

All public functions are pure with injected dependencies — no globals, no side effects
beyond explicit DB writes via bulk_update_outcomes().
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.storage import InvestmentStore

LABEL_HORIZONS: tuple[int, ...] = (5, 10, 20)


def first_price_on_or_after(
    price_map: dict[date, float],
    target: date,
    max_forward_days: int = 5,
) -> float | None:
    """Return price on target or first available day within max_forward_days.

    Only searches forward — never backward — to avoid exit-price leakage.
    """
    for delta in range(max_forward_days + 1):
        price = price_map.get(target + timedelta(days=delta))
        if price is not None:
            return price
    return None


def compute_row_outcomes(
    as_of: date,
    ticker_prices: dict[date, float],
    benchmark_prices: dict[date, float],
    horizons: tuple[int, ...] = LABEL_HORIZONS,
) -> dict[str, float] | None:
    """Compute forward alpha outcomes for a single replay row.

    Returns None if the entry price or 20d exit price is unavailable.
    Only produces output for horizons where both ticker and benchmark exit prices exist.
    """
    entry = first_price_on_or_after(ticker_prices, as_of)
    bench_entry = first_price_on_or_after(benchmark_prices, as_of)
    if entry is None or bench_entry is None:
        return None

    result: dict[str, float] = {}
    for h in horizons:
        exit_p = first_price_on_or_after(ticker_prices, as_of + timedelta(days=h))
        bench_exit = first_price_on_or_after(benchmark_prices, as_of + timedelta(days=h))
        if exit_p is None or bench_exit is None:
            continue
        ret = (exit_p - entry) / entry
        bench_ret = (bench_exit - bench_entry) / bench_entry
        alpha = round(ret - bench_ret, 6)
        result[f"future_{h}d_alpha"] = alpha
        if h == 20:
            result["return_pct"] = round(ret, 6)
            result["alpha_pct"] = alpha

    if result.get("future_20d_alpha") is None:
        return None
    return result


def bulk_update_outcomes(
    store: InvestmentStore,
    updates: list[dict[str, Any]],
) -> int:
    """Write outcome fields for a batch of rows. Idempotent: repeated calls with same data are safe."""
    if not updates:
        return 0
    with store.connect() as conn:
        conn.executemany(
            """UPDATE experience_replay
               SET return_pct        = ?,
                   alpha_pct         = ?,
                   future_5d_alpha   = ?,
                   future_10d_alpha  = ?,
                   future_20d_alpha  = ?
               WHERE id = ?""",
            [
                (
                    u.get("return_pct"),
                    u.get("alpha_pct"),
                    u.get("future_5d_alpha"),
                    u.get("future_10d_alpha"),
                    u.get("future_20d_alpha"),
                    u["id"],
                )
                for u in updates
            ],
        )
    return len(updates)


def compute_labeling_quality(store: InvestmentStore) -> dict[str, Any]:
    """Return coverage statistics for the current labeling state."""
    with store.connect() as conn:
        total, with_alpha = conn.execute(
            """SELECT COUNT(*),
                      SUM(CASE WHEN future_20d_alpha IS NOT NULL THEN 1 ELSE 0 END)
               FROM experience_replay"""
        ).fetchone()
        eligible = conn.execute(
            "SELECT COUNT(*) FROM experience_replay WHERE date(as_of) <= date('now', '-21 days')"
        ).fetchone()[0]
        decision_stats = conn.execute(
            """SELECT decision,
                      COUNT(*) as n,
                      AVG(future_20d_alpha) as avg_alpha,
                      MIN(future_20d_alpha) as min_alpha,
                      MAX(future_20d_alpha) as max_alpha
               FROM experience_replay
               WHERE future_20d_alpha IS NOT NULL
               GROUP BY decision
               ORDER BY n DESC"""
        ).fetchall()
        ticker_coverage = conn.execute(
            """SELECT ticker, COUNT(*) as total,
                      SUM(CASE WHEN future_20d_alpha IS NOT NULL THEN 1 ELSE 0 END) as labeled
               FROM experience_replay
               GROUP BY ticker
               ORDER BY total DESC
               LIMIT 20"""
        ).fetchall()

    with_alpha = with_alpha or 0
    coverage_pct = round((with_alpha / max(1, eligible)) * 100, 2)
    return {
        "total_rows": total,
        "rows_with_alpha": with_alpha,
        "eligible_rows": eligible,
        "coverage_pct": coverage_pct,
        "meets_threshold_80pct": coverage_pct >= 80.0,
        "meets_threshold_90pct": coverage_pct >= 90.0,
        "gate_open": coverage_pct >= 80.0,
        "decision_stats": [
            {
                "decision": row[0],
                "count": row[1],
                "avg_alpha": round(row[2], 6) if row[2] is not None else None,
                "min_alpha": round(row[3], 6) if row[3] is not None else None,
                "max_alpha": round(row[4], 6) if row[4] is not None else None,
            }
            for row in decision_stats
        ],
        "top_ticker_coverage": [
            {"ticker": row[0], "total": row[1], "labeled": row[2] or 0,
             "coverage_pct": round((row[2] or 0) / max(1, row[1]) * 100, 1)}
            for row in ticker_coverage
        ],
    }


def run_backfill(
    store: InvestmentStore,
    price_provider: Any,
    benchmark: str = "QQQ",
    min_forward_days: int = 21,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Batch-label unlabeled experience_replay rows.

    Groups rows by ticker, fetches the full price range once per ticker,
    computes forward alpha, and bulk-updates. Each ticker requires exactly
    2 network calls (ticker + benchmark).

    Args:
        min_forward_days: only label rows where as_of is at least this many days ago.
        dry_run: compute outcomes but write nothing to the DB.
    """
    benchmark = str(benchmark or "QQQ").upper()
    cutoff = (datetime.now(timezone.utc).date() - timedelta(days=min_forward_days)).isoformat()

    with store.connect() as conn:
        raw_rows = conn.execute(
            """SELECT id, ticker, as_of FROM experience_replay
               WHERE future_20d_alpha IS NULL
               AND date(as_of) <= ?
               ORDER BY ticker, as_of""",
            (cutoff,),
        ).fetchall()

    rows = [{"id": r[0], "ticker": r[1].upper(), "as_of": r[2]} for r in raw_rows]
    if not rows:
        return {"labeled": 0, "skipped": 0, "tickers_processed": 0, "dry_run": dry_run,
                "benchmark": benchmark, "cutoff_date": cutoff}

    # Group by ticker
    by_ticker: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_ticker[row["ticker"]].append(row)

    # Fetch benchmark once for the full date span
    all_dates = [r["as_of"] for r in rows]
    bench_start = min(all_dates)
    bench_end = (
        date.fromisoformat(max(all_dates)) + timedelta(days=max(LABEL_HORIZONS) + 5)
    ).isoformat()
    bench_raw = price_provider.get_price_range(benchmark, bench_start, bench_end)
    bench_prices: dict[date, float] = {
        date.fromisoformat(r["date"][:10]): float(r["close"]) for r in bench_raw
    }

    total_labeled = 0
    total_skipped = 0
    updates: list[dict[str, Any]] = []

    for ticker, ticker_rows in by_ticker.items():
        t_start = min(r["as_of"] for r in ticker_rows)
        t_end = (
            date.fromisoformat(max(r["as_of"] for r in ticker_rows))
            + timedelta(days=max(LABEL_HORIZONS) + 5)
        ).isoformat()
        raw = price_provider.get_price_range(ticker, t_start, t_end)
        ticker_prices: dict[date, float] = {
            date.fromisoformat(r["date"][:10]): float(r["close"]) for r in raw
        }

        for row in ticker_rows:
            as_of = date.fromisoformat(row["as_of"])
            outcome = compute_row_outcomes(as_of, ticker_prices, bench_prices)
            if outcome is None:
                total_skipped += 1
                continue
            updates.append({"id": row["id"], **outcome})
            total_labeled += 1

    if not dry_run:
        bulk_update_outcomes(store, updates)

    return {
        "labeled": total_labeled,
        "skipped": total_skipped,
        "tickers_processed": len(by_ticker),
        "dry_run": dry_run,
        "benchmark": benchmark,
        "cutoff_date": cutoff,
    }
