#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mypeice.agents.investment.prices import PriceService  # noqa: E402

DEFAULT_UNIVERSE = _ROOT / "runtime" / "universe" / "current_universe.json"
DEFAULT_SEED_PANEL = _ROOT / "runtime" / "core_extended_split_2024_2026" / "core_universe_2024_2026_daily_prices.csv"
DEFAULT_OUT = _ROOT / "runtime" / "pool_intelligence" / "pool74_daily_prices_2024_2026.csv"
DEFAULT_REPORT = _ROOT / "runtime" / "pool_intelligence" / "pool74_daily_prices_2024_2026_report.json"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a daily OHLCV panel for the current pool universe.")
    parser.add_argument("--universe", default=str(DEFAULT_UNIVERSE))
    parser.add_argument("--seed-panel", default=str(DEFAULT_SEED_PANEL))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument("--start", default="2024-01-01")
    parser.add_argument("--end", default=date.today().isoformat())
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--history-timeout-seconds", type=float, default=20.0)
    args = parser.parse_args()

    tickers = load_universe_tickers(args.universe, benchmark=args.benchmark)
    seed_rows = load_seed_rows(args.seed_panel, tickers=tickers, start=args.start, end=args.end)
    provider = PriceService(history_timeout_seconds=args.history_timeout_seconds)

    rows_by_ticker: dict[str, list[dict[str, Any]]] = {}
    report_rows: list[dict[str, Any]] = []
    for ticker in tickers:
        seed = seed_rows.get(ticker, [])
        if _covers_range(seed, args.start, args.end):
            rows_by_ticker[ticker] = seed
            report_rows.append(_report_row(ticker, seed, source="seed_panel", error=None, start=args.start, end=args.end))
            continue
        fetched, source, error = fetch_daily_rows(provider, ticker, args.start, args.end)
        if fetched:
            rows_by_ticker[ticker] = fetched
            report_rows.append(_report_row(ticker, fetched, source=source, error=error, start=args.start, end=args.end))
        else:
            rows_by_ticker[ticker] = seed
            report_rows.append(
                _report_row(ticker, seed, source="seed_panel_partial_or_empty", error=error, start=args.start, end=args.end)
            )

    out = write_panel(rows_by_ticker, args.out)
    report = {
        "artifact_name": "pool74_daily_prices_2024_2026",
        "universe_source": str(args.universe),
        "seed_panel": str(args.seed_panel),
        "output_path": str(out),
        "start": args.start,
        "end": args.end,
        "ticker_count": len(tickers),
        "covered_count": sum(1 for row in report_rows if row["row_count"] > 0),
        "full_range_count": sum(1 for row in report_rows if row["covers_requested_range"]),
        "missing_count": sum(1 for row in report_rows if row["row_count"] == 0),
        "tickers": report_rows,
    }
    write_json(report, args.report)
    print(
        json.dumps(
            {
                "artifact_name": report["artifact_name"],
                "output_path": report["output_path"],
                "ticker_count": report["ticker_count"],
                "covered_count": report["covered_count"],
                "full_range_count": report["full_range_count"],
                "missing_count": report["missing_count"],
                "sources": dict(sorted(_source_counts(report_rows).items())),
            },
            indent=2,
            sort_keys=True,
        )
    )


def load_universe_tickers(path: str | Path, *, benchmark: str = "QQQ") -> list[str]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    rows = payload.get("universe") if isinstance(payload, dict) else []
    tickers: list[str] = []
    seen: set[str] = set()
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        ticker = str(row.get("ticker") or "").upper().strip()
        if ticker and ticker not in seen:
            seen.add(ticker)
            tickers.append(ticker)
    bench = benchmark.upper()
    if bench not in seen:
        tickers.append(bench)
    return tickers


def load_seed_rows(path: str | Path, *, tickers: list[str], start: str, end: str) -> dict[str, list[dict[str, Any]]]:
    wanted = set(tickers)
    rows_by_ticker: dict[str, list[dict[str, Any]]] = {ticker: [] for ticker in tickers}
    try:
        handle = Path(path).open(encoding="utf-8")
    except FileNotFoundError:
        return rows_by_ticker
    with handle:
        reader = csv.DictReader(handle)
        for row in reader:
            ticker = str(row.get("ticker") or "").upper().strip()
            day = str(row.get("date") or "").strip()
            if ticker not in wanted or not (start <= day <= end):
                continue
            clean = _clean_csv_row(row, ticker=ticker)
            if clean:
                rows_by_ticker[ticker].append(clean)
    return {ticker: sorted(rows, key=lambda item: str(item["date"])) for ticker, rows in rows_by_ticker.items()}


def fetch_daily_rows(
    provider: PriceService,
    ticker: str,
    start: str,
    end: str,
) -> tuple[list[dict[str, Any]], str, str | None]:
    try:
        rows = provider.get_price_range(ticker, start, end)
        return rows, "price_service", None
    except Exception as exc:
        first_error = f"price_service: {exc}"
    try:
        rows = _fetch_yfinance_direct(ticker, start, end)
        return rows, "yfinance_direct", first_error
    except Exception as exc:
        return [], "failed", f"{first_error}; yfinance_direct: {exc}"


def write_panel(rows_by_ticker: dict[str, list[dict[str, Any]]], path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["ticker", "date", "open", "high", "low", "close", "volume"])
        writer.writeheader()
        for ticker in sorted(rows_by_ticker):
            for row in sorted(rows_by_ticker[ticker], key=lambda item: str(item["date"])):
                writer.writerow(
                    {
                        "ticker": ticker,
                        "date": row["date"],
                        "open": row["open"],
                        "high": row["high"],
                        "low": row["low"],
                        "close": row["close"],
                        "volume": int(float(row.get("volume") or 0)),
                    }
                )
    return out


def write_json(payload: dict[str, Any], path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return out


def _fetch_yfinance_direct(ticker: str, start: str, end: str) -> list[dict[str, Any]]:
    import yfinance as yf  # type: ignore[import-untyped]

    end_exclusive = (date.fromisoformat(end) + timedelta(days=1)).isoformat()
    hist = yf.Ticker(ticker).history(
        start=start,
        end=end_exclusive,
        auto_adjust=True,
        repair=True,
        timeout=30,
    )
    rows: list[dict[str, Any]] = []
    if hist is None or getattr(hist, "empty", True):
        return rows
    symbol = ticker.upper()
    for idx, row in hist.iterrows():
        try:
            rows.append(
                {
                    "ticker": symbol,
                    "date": idx.date().isoformat(),
                    "open": round(float(row["Open"]), 4),
                    "high": round(float(row["High"]), 4),
                    "low": round(float(row["Low"]), 4),
                    "close": round(float(row["Close"]), 4),
                    "volume": int(float(row.get("Volume") or 0)),
                }
            )
        except Exception:
            continue
    return rows


def _clean_csv_row(row: dict[str, Any], *, ticker: str) -> dict[str, Any] | None:
    try:
        return {
            "ticker": ticker,
            "date": str(row["date"]),
            "open": round(float(row["open"]), 4),
            "high": round(float(row["high"]), 4),
            "low": round(float(row["low"]), 4),
            "close": round(float(row["close"]), 4),
            "volume": int(float(row.get("volume") or 0)),
        }
    except Exception:
        return None


def _covers_range(rows: list[dict[str, Any]], start: str, end: str) -> bool:
    if not rows:
        return False
    dates = [str(row.get("date") or "") for row in rows]
    return _starts_near_requested_range(min(dates), start) and max(dates) >= end


def _report_row(
    ticker: str,
    rows: list[dict[str, Any]],
    *,
    source: str,
    error: str | None,
    start: str,
    end: str,
) -> dict[str, Any]:
    dates = [str(row.get("date") or "") for row in rows if row.get("date")]
    first_date = min(dates) if dates else None
    last_date = max(dates) if dates else None
    return {
        "ticker": ticker,
        "source": source,
        "row_count": len(rows),
        "first_date": first_date,
        "last_date": last_date,
        "covers_requested_range": bool(
            first_date and last_date and _starts_near_requested_range(first_date, start) and last_date >= end
        ),
        "error": error,
    }


def _starts_near_requested_range(first_date: str, start: str) -> bool:
    start_day = date.fromisoformat(start)
    first_day = date.fromisoformat(first_date)
    return start_day <= first_day <= start_day + timedelta(days=7) or first_day <= start_day


def _source_counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        source = str(row.get("source") or "UNKNOWN")
        counts[source] = counts.get(source, 0) + 1
    return counts


if __name__ == "__main__":
    main()
