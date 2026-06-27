from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from mypeice.agents.investment.exit_attribution_audit import build_exit_attribution_audit


class _SyntheticPriceProvider:
    def __init__(self) -> None:
        self._series: dict[str, list[dict[str, Any]]] = {
            "AAA": self._make_series("AAA", [100, 102, 104, 106, 120, 121, 122, 123, 124, 125, 126, 127]),
            "BBB": self._make_series("BBB", [100, 99, 98, 97, 96, 95, 94, 93, 92, 91, 90, 89]),
            "QQQ": self._make_series("QQQ", [100, 100.5, 101, 101.5, 102, 102.5, 103, 103.5, 104, 104.5, 105, 105.5]),
        }

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        rows = self._series[ticker.upper()]
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
        return [row for row in rows if start <= date.fromisoformat(row["date"]) <= end]

    def _make_series(self, ticker: str, closes: list[float]) -> list[dict[str, Any]]:
        start = date(2025, 1, 1)
        rows = []
        for i, close in enumerate(closes):
            rows.append(
                {
                    "ticker": ticker,
                    "date": (start + timedelta(days=i)).isoformat(),
                    "open": round(close - 0.5, 2),
                    "close": round(close, 2),
                    "low": round(close - 1.0, 2),
                    "high": round(close + 1.0, 2),
                    "volume": 1_000_000,
                }
            )
        return rows


def _entries() -> list[dict[str, Any]]:
    return [
        {
            "ticker": "AAA",
            "entry_date": "2025-01-01",
            "entry_price": 100.0,
            "size_pct": 0.02,
            "entry_rank": 1,
        },
        {
            "ticker": "BBB",
            "entry_date": "2025-01-01",
            "entry_price": 100.0,
            "size_pct": 0.02,
            "entry_rank": 2,
        },
    ]


def test_exit_attribution_audit_builds_policy_comparison() -> None:
    provider = _SyntheticPriceProvider()
    report = build_exit_attribution_audit(
        entries=_entries(),
        price_provider=provider,
        benchmark="QQQ",
        start_date="2025-01-01",
        end_date="2025-01-12",
    )

    assert report["entry_count"] == 2
    assert report["policies"]["fixed_3d_hold"]["trade_count"] == 2
    assert report["policies"]["engine_exit"]["trade_count"] == 2
    assert report["policies"]["engine_exit"]["mean_alpha"] != report["policies"]["no_dynamic_exit"]["mean_alpha"]
    assert report["ranking"][0]["policy"] in {
        "engine_exit",
        "fixed_3d_hold",
        "fixed_5d_hold",
        "fixed_10d_hold",
        "stop_loss_only",
        "no_dynamic_exit",
    }


def test_exit_attribution_fixed_hold_and_no_dynamic_exit_diverge() -> None:
    provider = _SyntheticPriceProvider()
    report = build_exit_attribution_audit(
        entries=_entries(),
        price_provider=provider,
        benchmark="QQQ",
        start_date="2025-01-01",
        end_date="2025-01-12",
    )

    fixed = report["policies"]["fixed_3d_hold"]
    no_exit = report["policies"]["no_dynamic_exit"]
    assert fixed["trade_count"] == no_exit["trade_count"]
    assert fixed["exposure_days"] < no_exit["exposure_days"]
    assert fixed["capital_turnover"] == no_exit["capital_turnover"]
