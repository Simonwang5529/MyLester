#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
import csv
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
_SCRIPTS = _ROOT / "scripts"
for path in (str(_SRC), str(_SCRIPTS)):
    if path not in sys.path:
        sys.path.insert(0, path)

from mypeice.agents.investment.alpha_attribution_framework import (  # noqa: E402
    build_module_attribution_matrix,
    write_module_attribution_outputs,
)
from mypeice.agents.investment.engine_attribution_framework import build_candidate_rows_from_replay  # noqa: E402
from mypeice.agents.investment.full_agent_attribution import load_report  # noqa: E402


DEFAULT_REPLAY_REPORT = _ROOT / "runtime" / "full_backtest_core48_pit_20260610" / "full_agent_replay_2018_2026.json"
DEFAULT_PRICE_CSV = _ROOT / "runtime" / "core_extended_split_2024_2026" / "core_universe_2024_2026_daily_prices.csv"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Alpha Attribution Matrix from frozen replay rows.")
    parser.add_argument("--replay-report", default=str(DEFAULT_REPLAY_REPORT))
    parser.add_argument("--out-dir", default=str(DEFAULT_REPLAY_REPORT.parent))
    parser.add_argument("--top-n", type=int, default=3)
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--candidate-cache", default="")
    parser.add_argument("--force-rebuild-candidates", action="store_true")
    parser.add_argument("--price-csv", default=str(DEFAULT_PRICE_CSV))
    args = parser.parse_args()

    replay_report = load_report(Path(args.replay_report).expanduser().resolve())
    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    cache_path = Path(args.candidate_cache).expanduser().resolve() if args.candidate_cache else out_dir / "attribution_candidate_rows.json"
    if cache_path.exists() and not args.force_rebuild_candidates:
        candidate_rows = json.loads(cache_path.read_text(encoding="utf-8"))
    else:
        price_provider = _LocalDailyPriceProvider(Path(args.price_csv).expanduser().resolve())
        candidate_rows = build_candidate_rows_from_replay(
            replay_report,
            price_provider=price_provider,
            benchmark=args.benchmark,
        )
        _enrich_with_scorecard_fields(candidate_rows, replay_report)
        _augment_with_returns(candidate_rows, price_provider, benchmark=args.benchmark)
        cache_path.write_text(json.dumps(candidate_rows, indent=2, default=str), encoding="utf-8")

    matrix_report = build_module_attribution_matrix(
        candidate_rows,
        top_n=args.top_n,
    )
    paths = write_module_attribution_outputs(matrix_report, out_dir=out_dir)

    print(f"Wrote {paths['matrix_csv']}")
    print(f"Wrote {paths['ranking_csv']}")
    print(f"Wrote {paths['summary_md']}")
    print(f"Wrote {paths['matrix_json']}")


class _LocalDailyPriceProvider:
    def __init__(self, csv_path: Path) -> None:
        self.csv_path = csv_path
        self._series = self._load_series(csv_path)

    @staticmethod
    def _load_series(csv_path: Path) -> dict[str, list[dict[str, Any]]]:
        if not csv_path.exists():
            raise FileNotFoundError(f"Price CSV not found: {csv_path}")
        by_ticker: dict[str, list[dict[str, Any]]] = {}
        with csv_path.open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                ticker = str(row.get("ticker") or "").upper().strip()
                if not ticker:
                    continue
                by_ticker.setdefault(ticker, []).append(
                    {
                        "date": str(row.get("date") or ""),
                        "open": _to_float(row.get("open")),
                        "high": _to_float(row.get("high")),
                        "low": _to_float(row.get("low")),
                        "close": _to_float(row.get("close")),
                        "volume": _to_float(row.get("volume")),
                    }
                )
        for rows in by_ticker.values():
            rows.sort(key=lambda item: item["date"])
        return by_ticker

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        series = self._series.get(str(ticker).upper().strip(), [])
        return [row for row in series if start_date <= row["date"] <= end_date]


def _to_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _augment_with_returns(
    candidate_rows: list[dict[str, Any]],
    price_provider: _LocalDailyPriceProvider,
    *,
    benchmark: str,
) -> None:
    for row in candidate_rows:
        as_of = str(row.get("date") or "")
        ticker = str(row.get("ticker") or "")
        benchmark_return = _future_return(price_provider, benchmark, as_of, horizon=20)
        alpha = _to_float(row.get("forward_20d"))
        if benchmark_return is not None:
            row["benchmark_return"] = benchmark_return
        if alpha is not None and benchmark_return is not None:
            row["future_return"] = round(alpha + benchmark_return, 6)


def _enrich_with_scorecard_fields(
    candidate_rows: list[dict[str, Any]],
    replay_report: dict[str, Any],
) -> None:
    scorecard_index = {
        (str(row.get("date") or ""), str(row.get("ticker") or "").upper()): dict(row)
        for row in replay_report.get("scorecard_rows") or []
    }
    for row in candidate_rows:
        key = (str(row.get("date") or ""), str(row.get("ticker") or "").upper())
        enriched = scorecard_index.get(key)
        if enriched:
            row.update(enriched)


def _future_return(
    price_provider: _LocalDailyPriceProvider,
    ticker: str,
    as_of: str,
    *,
    horizon: int,
) -> float | None:
    rows = price_provider.get_price_range(ticker, "1900-01-01", "2100-01-01")
    idx = None
    for i, row in enumerate(rows):
        if str(row.get("date") or "") <= as_of:
            idx = i
    if idx is None or idx + horizon >= len(rows):
        return None
    start = _to_float(rows[idx].get("close"))
    end = _to_float(rows[idx + horizon].get("close"))
    if start is None or end is None or start == 0:
        return None
    return round((end - start) / start, 6)


if __name__ == "__main__":
    main()
