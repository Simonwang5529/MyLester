#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mypeice.agents.investment.setup_maturity_score import compute_setup_maturity  # noqa: E402
from mypeice.agents.investment.structural_stage_monitor import compute_structural_stage  # noqa: E402

DEFAULT_INPUT = _ROOT / "runtime" / "core_extended_split_2024_2026" / "core_universe_2024_2026_daily_prices.csv"
DEFAULT_OUT_JSON = _ROOT / "runtime" / "pool_intelligence" / "setup_maturity_forward_return_study.json"
DEFAULT_OUT_MD = _ROOT / "runtime" / "pool_intelligence" / "setup_maturity_forward_return_study.md"
DEFAULT_HORIZONS = (5, 10, 21, 42)


def main() -> None:
    parser = argparse.ArgumentParser(description="Study setup maturity labels against future returns.")
    parser.add_argument("--prices", default=str(DEFAULT_INPUT))
    parser.add_argument("--out-json", default=str(DEFAULT_OUT_JSON))
    parser.add_argument("--out-md", default=str(DEFAULT_OUT_MD))
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--sample-step-days", type=int, default=5)
    parser.add_argument("--min-as-of", default="2024-09-01")
    parser.add_argument("--max-as-of", default=None)
    parser.add_argument("--sampling-mode", choices=("episode", "weekly"), default="episode")
    parser.add_argument("--horizons", default="5,10,21,42")
    args = parser.parse_args()

    horizons = tuple(int(value.strip()) for value in args.horizons.split(",") if value.strip())
    payload = run_study(
        prices_path=Path(args.prices),
        benchmark=args.benchmark,
        sample_step_days=args.sample_step_days,
        min_as_of=args.min_as_of,
        max_as_of=args.max_as_of,
        sampling_mode=args.sampling_mode,
        horizons=horizons,
    )
    out_json = write_json(payload, args.out_json)
    out_md = write_markdown(payload, args.out_md)
    print(
        json.dumps(
            {
                "artifact_name": payload["artifact_name"],
                "out_json": str(out_json),
                "out_md": str(out_md),
                "sampling_mode": payload["sampling_mode"],
                "sample_count": payload["sample_count"],
                "ticker_count": payload["ticker_count"],
                "label_counts": payload["label_counts"],
            },
            indent=2,
            sort_keys=True,
        )
    )


def run_study(
    *,
    prices_path: Path,
    benchmark: str = "QQQ",
    sample_step_days: int = 5,
    min_as_of: str = "2024-09-01",
    max_as_of: str | None = None,
    sampling_mode: str = "episode",
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
) -> dict[str, Any]:
    by_ticker = load_price_panel(prices_path)
    benchmark = benchmark.upper()
    if benchmark not in by_ticker:
        raise ValueError(f"Benchmark {benchmark} is missing from {prices_path}")
    tickers = sorted(ticker for ticker in by_ticker if ticker != benchmark)
    benchmark_rows = by_ticker[benchmark]
    benchmark_dates = [str(row["date"]) for row in benchmark_rows]
    max_horizon = max(horizons)
    sample_dates = [
        day
        for idx, day in enumerate(benchmark_dates)
        if idx % max(1, sample_step_days) == 0
        and day >= min_as_of
        and (max_as_of is None or day <= max_as_of)
    ]

    raw_samples: list[dict[str, Any]] = []
    for as_of in sample_dates:
        benchmark_history = _rows_at_or_before(benchmark_rows, as_of)
        for ticker in tickers:
            rows = by_ticker[ticker]
            idx = _index_by_date(rows).get(as_of)
            if idx is None or idx + max_horizon >= len(rows):
                continue
            history = rows[: idx + 1]
            if len(history) < 260 or len(benchmark_history) < 260:
                continue
            stage = compute_structural_stage(ticker, history, benchmark_history, benchmark=benchmark)
            setup = compute_setup_maturity(
                ticker,
                str(stage.get("stage") or "UNKNOWN"),
                history,
                benchmark_history,
                structure=stage.get("structure"),
            )
            raw_samples.append(
                _sample_row(
                    ticker=ticker,
                    as_of=as_of,
                    rows=rows,
                    idx=idx,
                    stage=stage,
                    setup=setup,
                    horizons=horizons,
                )
            )

    samples = collapse_label_episodes(raw_samples) if sampling_mode == "episode" else raw_samples
    payload = {
        "artifact_name": "setup_maturity_forward_return_study",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "prices_source": str(prices_path),
        "benchmark": benchmark,
        "sampling_mode": sampling_mode,
        "sample_step_days": sample_step_days,
        "min_as_of": min_as_of,
        "max_as_of": max_as_of,
        "horizons": list(horizons),
        "ticker_count": len(tickers),
        "sample_count": len(samples),
        "raw_sample_count_before_episode_collapse": len(raw_samples),
        "label_counts": dict(sorted(Counter(row["setup_label"] for row in samples).items())),
        "stage_counts": dict(sorted(Counter(row["stage"] for row in samples).items())),
        "by_setup_label": _aggregate(samples, "setup_label", horizons),
        "by_stage": _aggregate(samples, "stage", horizons),
        "by_stage_setup_label": _aggregate(samples, "stage_setup_label", horizons),
        "samples": samples,
        "methodology": {
            "lookahead_guard": "Each label is computed using rows at or before as_of; forward returns use later rows only.",
            "episode_sampling": "episode mode keeps the first row of each consecutive ticker/stage/setup_label run.",
            "return_basis": "Forward return is close-to-close from as_of close to the future trading-day close.",
            "mae_mfe_basis": "MAE/MFE use low/high from the next trading day through the horizon day.",
            "recommendation_status": "Observation-only; not connected to selector, sizing, or execution.",
        },
    }
    return payload


def load_price_panel(path: Path) -> dict[str, list[dict[str, Any]]]:
    by_ticker: dict[str, list[dict[str, Any]]] = defaultdict(list)
    with path.open(encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            ticker = str(row.get("ticker") or "").upper().strip()
            day = str(row.get("date") or "").strip()
            if not ticker or not day:
                continue
            try:
                by_ticker[ticker].append(
                    {
                        "ticker": ticker,
                        "date": day,
                        "open": float(row["open"]),
                        "high": float(row["high"]),
                        "low": float(row["low"]),
                        "close": float(row["close"]),
                        "volume": float(row.get("volume") or 0.0),
                    }
                )
            except (TypeError, ValueError, KeyError):
                continue
    return {ticker: sorted(rows, key=lambda item: str(item["date"])) for ticker, rows in by_ticker.items()}


def collapse_label_episodes(samples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    last_key_by_ticker: dict[str, tuple[str, str]] = {}
    for row in sorted(samples, key=lambda item: (str(item["ticker"]), str(item["as_of"]))):
        ticker = str(row["ticker"])
        key = (str(row["stage"]), str(row["setup_label"]))
        if last_key_by_ticker.get(ticker) == key:
            continue
        last_key_by_ticker[ticker] = key
        result.append(row)
    return sorted(result, key=lambda item: (str(item["as_of"]), str(item["ticker"])))


def write_json(payload: dict[str, Any], path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return out


def write_markdown(payload: dict[str, Any], path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    horizons = [int(value) for value in payload["horizons"]]
    lines = [
        "# Setup Maturity Forward Return Study",
        "",
        f"- Generated: `{payload['generated_at']}`",
        f"- Source: `{payload['prices_source']}`",
        f"- Benchmark: `{payload['benchmark']}`",
        f"- Sampling: `{payload['sampling_mode']}` every `{payload['sample_step_days']}` benchmark trading days",
        f"- Samples: `{payload['sample_count']}` from `{payload['ticker_count']}` tickers",
        f"- Raw samples before episode collapse: `{payload['raw_sample_count_before_episode_collapse']}`",
        "",
        "## By Setup Label",
        "",
        _markdown_table(payload["by_setup_label"], horizons),
        "",
        "## By Stage",
        "",
        _markdown_table(payload["by_stage"], horizons),
        "",
        "## Stage x Setup Label",
        "",
        _markdown_table(payload["by_stage_setup_label"], horizons, limit=20),
        "",
        "## Methodology",
        "",
    ]
    for value in payload["methodology"].values():
        lines.append(f"- {value}")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def _sample_row(
    *,
    ticker: str,
    as_of: str,
    rows: list[dict[str, Any]],
    idx: int,
    stage: dict[str, Any],
    setup: dict[str, Any],
    horizons: tuple[int, ...],
) -> dict[str, Any]:
    entry_close = float(rows[idx]["close"])
    outcome: dict[str, Any] = {}
    for horizon in horizons:
        future = rows[idx + horizon]
        path = rows[idx + 1 : idx + horizon + 1]
        forward_return = float(future["close"]) / entry_close - 1.0
        mae = min(float(row["low"]) for row in path) / entry_close - 1.0
        mfe = max(float(row["high"]) for row in path) / entry_close - 1.0
        outcome[f"return_{horizon}d"] = round(forward_return, 6)
        outcome[f"win_{horizon}d"] = forward_return > 0
        outcome[f"mae_{horizon}d"] = round(mae, 6)
        outcome[f"mfe_{horizon}d"] = round(mfe, 6)
    setup_label = str(setup.get("setup_label") or "UNKNOWN")
    stage_label = str(stage.get("stage") or "UNKNOWN")
    return {
        "ticker": ticker,
        "as_of": as_of,
        "stage": stage_label,
        "setup_label": setup_label,
        "stage_setup_label": f"{stage_label}|{setup_label}",
        "entry_close": round(entry_close, 6),
        "structure": stage.get("structure"),
        "sma30w_slope_state": stage.get("sma30w_slope_state"),
        "price_vs_sma30w": stage.get("price_vs_sma30w"),
        "rs_state": stage.get("rs_state"),
        "setup_reasons": setup.get("reasons", []),
        **outcome,
    }


def _aggregate(samples: list[dict[str, Any]], key: str, horizons: tuple[int, ...]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in samples:
        grouped[str(row.get(key) or "UNKNOWN")].append(row)
    result: list[dict[str, Any]] = []
    for label, rows in sorted(grouped.items(), key=lambda item: (-len(item[1]), item[0])):
        summary: dict[str, Any] = {"label": label, "sample_count": len(rows)}
        for horizon in horizons:
            returns = [float(row[f"return_{horizon}d"]) for row in rows]
            maes = [float(row[f"mae_{horizon}d"]) for row in rows]
            mfes = [float(row[f"mfe_{horizon}d"]) for row in rows]
            summary[f"avg_return_{horizon}d_pct"] = _pct(sum(returns) / len(returns))
            summary[f"median_return_{horizon}d_pct"] = _pct(median(returns))
            summary[f"win_rate_{horizon}d"] = round(sum(value > 0 for value in returns) / len(returns), 4)
            summary[f"avg_mae_{horizon}d_pct"] = _pct(sum(maes) / len(maes))
            summary[f"avg_mfe_{horizon}d_pct"] = _pct(sum(mfes) / len(mfes))
            summary[f"worst_decile_return_{horizon}d_pct"] = _pct(_quantile(returns, 0.10))
        result.append(summary)
    return result


def _markdown_table(rows: list[dict[str, Any]], horizons: list[int], *, limit: int | None = None) -> str:
    shown = rows if limit is None else rows[:limit]
    horizon = 21 if 21 in horizons else horizons[0]
    headers = [
        "Label",
        "N",
        f"Avg {horizon}d",
        f"Median {horizon}d",
        f"Win {horizon}d",
        f"MAE {horizon}d",
        f"Worst Decile {horizon}d",
    ]
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in shown:
        lines.append(
            "| "
            + " | ".join(
                [
                    f"`{row['label']}`",
                    str(row["sample_count"]),
                    _fmt_pct(row[f"avg_return_{horizon}d_pct"]),
                    _fmt_pct(row[f"median_return_{horizon}d_pct"]),
                    f"{float(row[f'win_rate_{horizon}d']) * 100:.1f}%",
                    _fmt_pct(row[f"avg_mae_{horizon}d_pct"]),
                    _fmt_pct(row[f"worst_decile_return_{horizon}d_pct"]),
                ]
            )
            + " |"
        )
    return "\n".join(lines)


def _rows_at_or_before(rows: list[dict[str, Any]], as_of: str) -> list[dict[str, Any]]:
    return [row for row in rows if str(row["date"]) <= as_of]


def _index_by_date(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {str(row["date"]): idx for idx, row in enumerate(rows)}


def _quantile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    idx = min(len(ordered) - 1, max(0, int((len(ordered) - 1) * q)))
    return ordered[idx]


def _pct(value: float) -> float:
    return round(value * 100.0, 4)


def _fmt_pct(value: Any) -> str:
    return f"{float(value):+.2f}%"


if __name__ == "__main__":
    main()
