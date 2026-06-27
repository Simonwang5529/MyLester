"""Benchmark comparison service.

Compares portfolio period returns against a reference ticker (default: QQQ).
Periods: 1W, 1M, 3M, 6M, YTD, inception.

Alpha = portfolio return − benchmark return over the same period.
Positive alpha means the portfolio outperformed; negative means it lagged.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Protocol


class PriceRangeProvider(Protocol):
    def get_price_range(
        self, ticker: str, start_date: str, end_date: str
    ) -> list[dict[str, Any]]: ...


class BenchmarkService:
    DEFAULT_BENCHMARK = "QQQ"

    def __init__(self, price_provider: PriceRangeProvider) -> None:
        self.price_provider = price_provider

    def compare(
        self,
        portfolio_performance: dict[str, Any],
        benchmark: str = DEFAULT_BENCHMARK,
    ) -> dict[str, Any]:
        """Compare portfolio period returns against a benchmark ticker.

        Args:
            portfolio_performance: output of SnapshotService.performance_summary().
            benchmark: ticker to compare against (default QQQ).

        Returns a dict with per-period benchmark returns and alpha values,
        plus a plain-language verdict.
        """
        tracking_since = portfolio_performance.get("tracking_since")
        if not tracking_since:
            return {
                "error": "No snapshot history yet. Run daily_snapshot() first.",
                "benchmark": benchmark,
            }

        today = datetime.now(timezone.utc).date()
        bm = benchmark.upper()

        periods: list[dict[str, Any]] = []
        for label, days_ago in [
            ("1W", 7),
            ("1M", 30),
            ("3M", 90),
            ("6M", 180),
        ]:
            start = today - timedelta(days=days_ago)
            bm_ret = self._period_return(bm, start.isoformat(), today.isoformat())
            port_ret = portfolio_performance.get(f"{label}_return_pct")
            periods.append(_build_period(label, port_ret, bm_ret))

        # YTD
        ytd_start = f"{today.year}-01-01"
        bm_ytd = self._period_return(bm, ytd_start, today.isoformat())
        port_ytd = portfolio_performance.get("YTD_return_pct")
        periods.append(_build_period("YTD", port_ytd, bm_ytd))

        # Since inception (tracking_since)
        bm_inception = self._period_return(bm, tracking_since, today.isoformat())
        port_inception = portfolio_performance.get("all_time_return_pct")
        periods.append(_build_period("inception", port_inception, bm_inception))

        # Overall verdict based on inception alpha
        inception_period = next(p for p in periods if p["period"] == "inception")
        verdict = _verdict(inception_period.get("alpha_pct"))

        return {
            "benchmark": bm,
            "tracking_since": tracking_since,
            "portfolio_value": portfolio_performance.get("current_value"),
            "periods": periods,
            "verdict": verdict,
            "note": (
                "Alpha = portfolio return − benchmark return. "
                "Positive alpha = outperforming QQQ."
            ),
        }

    def _period_return(
        self, ticker: str, start_date: str, end_date: str
    ) -> float | None:
        """Return the price return % for ticker from start_date to end_date."""
        try:
            rows = self.price_provider.get_price_range(ticker, start_date, end_date)
        except Exception:
            return None
        if not rows:
            return None

        # get_price_range returns rows sorted by date ascending
        # find first and last close prices
        closes = [
            close
            for r in rows
            if (close := r.get("close") or r.get("Close")) is not None
        ]
        if len(closes) < 2:
            return None
        start_price = float(closes[0])
        end_price = float(closes[-1])
        if start_price <= 0:
            return None
        return round((end_price - start_price) / start_price * 100, 2)


# ── Helpers ────────────────────────────────────────────────────────────────────

def _build_period(
    label: str,
    portfolio_return: float | None,
    benchmark_return: float | None,
) -> dict[str, Any]:
    alpha = None
    if portfolio_return is not None and benchmark_return is not None:
        alpha = round(portfolio_return - benchmark_return, 2)
    return {
        "period": label,
        "portfolio_return_pct": portfolio_return,
        "benchmark_return_pct": benchmark_return,
        "alpha_pct": alpha,
        "outperformed": (alpha > 0) if alpha is not None else None,
    }


def _verdict(inception_alpha: float | None) -> str:
    if inception_alpha is None:
        return "Insufficient data to compare since inception."
    if inception_alpha > 5:
        return f"Portfolio is beating QQQ by {inception_alpha:+.2f}% since inception."
    if inception_alpha > 0:
        return f"Portfolio is slightly ahead of QQQ by {inception_alpha:+.2f}% since inception."
    if inception_alpha > -5:
        return f"Portfolio is slightly behind QQQ by {inception_alpha:+.2f}% since inception."
    return f"Portfolio is lagging QQQ by {inception_alpha:+.2f}% since inception."
