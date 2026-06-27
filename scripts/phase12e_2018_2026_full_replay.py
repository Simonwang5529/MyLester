#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
for path in (str(_SRC), str(_ROOT / "scripts")):
    if path not in sys.path:
        sys.path.insert(0, path)

from mypeice.agents.investment.real_alpha_test import DEFAULT_ALPHA_UNIVERSE  # noqa: E402
from run_production_workflow_replay import (  # noqa: E402
    RANKING_MODE_NEXTGEN,
    run_replay,
)

DEFAULT_PRICE_CSV = _ROOT / "phase12e_2018_2026_daily_prices.csv"
OUT_REPLAY = "full_agent_replay_2018_2026.json"
OUT_REPORT = "phase12e_2018_2026_full_replay_report.json"


class HistoricalCsvPriceProvider:
    """Audit-only price provider backed by local OHLCV CSV rows."""

    def __init__(self, csv_path: str | Path) -> None:
        self.csv_path = Path(csv_path).expanduser().resolve()
        self._rows_by_ticker: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.as_of: date | None = None
        with self.csv_path.open(newline="") as fh:
            reader = csv.DictReader(fh)
            for raw in reader:
                ticker = str(raw.get("ticker") or "").upper()
                if not ticker:
                    continue
                row = {
                    "ticker": ticker,
                    "date": str(raw.get("date") or ""),
                    "open": float(raw.get("open") or raw.get("close") or 0.0),
                    "high": float(raw.get("high") or raw.get("close") or 0.0),
                    "low": float(raw.get("low") or raw.get("close") or 0.0),
                    "close": float(raw.get("close") or 0.0),
                    "volume": int(float(raw.get("volume") or 0)),
                }
                if row["date"] and row["close"] > 0:
                    self._rows_by_ticker[ticker].append(row)
        for ticker in list(self._rows_by_ticker):
            self._rows_by_ticker[ticker].sort(key=lambda row: row["date"])

    def set_as_of(self, as_of: date) -> None:
        self.as_of = as_of

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        symbol = str(ticker or "").upper()
        start = date.fromisoformat(start_date)
        requested_end = date.fromisoformat(end_date)
        end = min(requested_end, self.as_of) if self.as_of else requested_end
        return [
            dict(row)
            for row in self._rows_by_ticker.get(symbol, [])
            if start <= date.fromisoformat(row["date"]) <= end
        ]

    def get_current_price(self, ticker: str) -> dict[str, Any]:
        symbol = str(ticker or "").upper()
        rows = [
            row
            for row in self._rows_by_ticker.get(symbol, [])
            if self.as_of is None or date.fromisoformat(row["date"]) <= self.as_of
        ]
        if not rows:
            return {}
        latest = rows[-1]
        prev = rows[-2] if len(rows) >= 2 else latest
        avg_volume = statistics.mean(float(row["volume"]) for row in rows[-20:]) if rows else 0.0
        change_pct = ((latest["close"] - prev["close"]) / prev["close"] * 100.0) if prev["close"] else 0.0
        return {
            "ticker": symbol,
            "price": latest["close"],
            "open": latest["open"],
            "close": latest["close"],
            "high": latest["high"],
            "low": latest["low"],
            "volume": latest["volume"],
            "avg_volume_20d": avg_volume,
            "change_pct": round(change_pct, 4),
            "as_of": latest["date"],
            "timestamp": f"{latest['date']}T16:00:00",
        }

    def get_current_prices(self, tickers: list[str]) -> dict[str, dict[str, Any]]:
        return {str(ticker).upper(): self.get_current_price(str(ticker)) for ticker in tickers}

    def coverage(self) -> dict[str, dict[str, Any]]:
        out = {}
        for ticker, rows in sorted(self._rows_by_ticker.items()):
            out[ticker] = {
                "first_date": rows[0]["date"] if rows else None,
                "last_date": rows[-1]["date"] if rows else None,
                "row_count": len(rows),
            }
        return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Run audit-only 2018-2026 full-agent replay from local price CSV.")
    parser.add_argument("--price-csv", default=str(DEFAULT_PRICE_CSV))
    parser.add_argument("--start-date", default="2018-01-01")
    parser.add_argument("--end-date", default="2026-06-05")
    parser.add_argument("--out-dir", default=str(_ROOT))
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--rebalance-days", type=int, default=1)
    parser.add_argument("--initial-cash", type=float, default=100_000.0)
    parser.add_argument("--max-position-pct", type=float, default=0.02)
    parser.add_argument("--min-dollar-volume", type=float, default=5_000_000.0)
    parser.add_argument("--max-tickers", type=int, default=24)
    parser.add_argument("--universe", default=",".join(DEFAULT_ALPHA_UNIVERSE))
    args = parser.parse_args()

    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    provider = HistoricalCsvPriceProvider(args.price_csv)
    universe = tuple(
        dict.fromkeys(ticker.strip().upper() for ticker in args.universe.split(",") if ticker.strip())
    )[: args.max_tickers]
    replay = run_replay(
        start_date=date.fromisoformat(args.start_date),
        end_date=date.fromisoformat(args.end_date),
        universe=universe,
        benchmark=args.benchmark.upper(),
        rebalance_days=args.rebalance_days,
        initial_cash=args.initial_cash,
        max_position_pct=args.max_position_pct,
        news_window_days=0,
        min_dollar_volume=args.min_dollar_volume,
        fetch_news=False,
        ranking_mode=RANKING_MODE_NEXTGEN,
        price_service_override=provider,
        enable_experience_read=False,
        enable_experience_write=False,
    )
    replay_path = out_dir / OUT_REPLAY
    replay_path.write_text(json.dumps(replay, indent=2, default=str))
    report = {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "price_csv": str(provider.csv_path),
        "replay_path": str(replay_path),
        "requested_window": {"start_date": args.start_date, "end_date": args.end_date},
        "universe": list(universe),
        "benchmark": args.benchmark.upper(),
        "price_coverage": provider.coverage(),
        "replay_summary": {
            "scorecard_rows": len(replay.get("scorecard_rows") or []),
            "deployments": len(replay.get("deployments") or []),
            "trades": len(replay.get("trades") or []),
            "fetch_errors": replay.get("fetch_errors") or {},
        },
        "note": "Audit-only full-agent replay from local OHLCV CSV; no news fetch; no broker; no production PriceService changes.",
    }
    (out_dir / OUT_REPORT).write_text(json.dumps(report, indent=2, default=str))
    print(f"Wrote {replay_path}")
    print(f"Wrote {out_dir / OUT_REPORT}")


if __name__ == "__main__":
    main()
