#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import csv
from pathlib import Path
from typing import Any

from mypeice.agents.investment.exit_attribution_audit import build_exit_attribution_audit

_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE_REPORT = _ROOT / "runtime" / "exit_control_compare_engine.json"
DEFAULT_OUT_DIR = _ROOT / "runtime" / "exit_attribution_audit"
DEFAULT_PRICE_CSV = _ROOT / "runtime" / "core_extended_split_2024_2026" / "core_universe_2024_2026_daily_prices.csv"


class CsvPriceProvider:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._rows: dict[str, list[dict[str, Any]]] = {}
        with self.path.open(newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                ticker = str(row.get("ticker") or "").upper()
                if not ticker:
                    continue
                self._rows.setdefault(ticker, []).append(
                    {
                        "ticker": ticker,
                        "date": str(row.get("date") or ""),
                        "open": float(row.get("open") or 0.0),
                        "high": float(row.get("high") or 0.0),
                        "low": float(row.get("low") or 0.0),
                        "close": float(row.get("close") or 0.0),
                        "volume": float(row.get("volume") or 0.0),
                    }
                )
        for rows in self._rows.values():
            rows.sort(key=lambda row: row["date"])

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        rows = self._rows.get(ticker.upper(), [])
        return [row for row in rows if start_date <= row["date"] <= end_date]


def main() -> None:
    parser = argparse.ArgumentParser(description="Run same-entry exit-only attribution audit.")
    parser.add_argument("--source-report", default=str(DEFAULT_SOURCE_REPORT))
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--price-csv", default=str(DEFAULT_PRICE_CSV))
    parser.add_argument("--start-date", default=None)
    parser.add_argument("--end-date", default=None)
    args = parser.parse_args()

    source = json.loads(Path(args.source_report).read_text())
    config = source.get("config") or {}
    start_date = args.start_date or str(config.get("start_date") or "")
    end_date = args.end_date or str(config.get("end_date") or "")
    initial_capital = float(config.get("initial_cash") or 0.0) or None
    entries = list(source.get("trades") or [])
    report = build_exit_attribution_audit(
        entries=entries,
        price_provider=CsvPriceProvider(args.price_csv),
        benchmark=args.benchmark,
        start_date=start_date,
        end_date=end_date,
        initial_capital=initial_capital,
        out_dir=Path(args.out_dir),
    )
    print(json.dumps(report["ranking"], indent=2))


if __name__ == "__main__":
    main()
