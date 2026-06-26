#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
_SCRIPTS = _ROOT / "scripts"
for path in (_SRC, _SCRIPTS):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from mypeice.agents.investment.setup_maturity_score import compute_setup_maturity  # noqa: E402
from mypeice.agents.investment.structural_stage_monitor import compute_structural_stage  # noqa: E402
from run_setup_maturity_forward_return_study import load_price_panel  # noqa: E402

DEFAULT_PRICES = _ROOT / "runtime" / "core_extended_split_2024_2026" / "core_universe_2024_2026_daily_prices.csv"
DEFAULT_REPLAY_ROOT = _ROOT / "runtime" / "lester_engine_backtests" / "20260505_around10_to_20260616_30m_vwap_only_ts21"
DEFAULT_OUT_JSON = _ROOT / "runtime" / "pool_intelligence" / "lester_entry_setup_attribution.json"
DEFAULT_OUT_MD = _ROOT / "runtime" / "pool_intelligence" / "lester_entry_setup_attribution.md"
DEFAULT_CONFIGS = ("cap3_gross045", "cap4_gross060", "cap6_current_default")
DEFAULT_HORIZONS = (5, 10, 21)


def main() -> None:
    parser = argparse.ArgumentParser(description="Attribute Lester replay entries to #2 setup maturity labels.")
    parser.add_argument("--prices", default=str(DEFAULT_PRICES))
    parser.add_argument("--replay-root", default=str(DEFAULT_REPLAY_ROOT))
    parser.add_argument("--out-json", default=str(DEFAULT_OUT_JSON))
    parser.add_argument("--out-md", default=str(DEFAULT_OUT_MD))
    parser.add_argument("--configs", default=",".join(DEFAULT_CONFIGS))
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--horizons", default="5,10,21")
    args = parser.parse_args()

    payload = run_attribution(
        prices_path=Path(args.prices),
        replay_root=Path(args.replay_root),
        configs=tuple(value.strip() for value in args.configs.split(",") if value.strip()),
        benchmark=args.benchmark,
        horizons=tuple(int(value.strip()) for value in args.horizons.split(",") if value.strip()),
    )
    out_json = write_json(payload, args.out_json)
    out_md = write_markdown(payload, args.out_md)
    print(
        json.dumps(
            {
                "artifact_name": payload["artifact_name"],
                "out_json": str(out_json),
                "out_md": str(out_md),
                "episode_count": payload["episode_count"],
                "label_counts": payload["label_counts"],
                "price_coverage": payload["price_coverage"],
            },
            indent=2,
            sort_keys=True,
        )
    )


def run_attribution(
    *,
    prices_path: Path,
    replay_root: Path,
    configs: tuple[str, ...] = DEFAULT_CONFIGS,
    benchmark: str = "QQQ",
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
) -> dict[str, Any]:
    price_panel = load_price_panel(prices_path)
    benchmark = benchmark.upper()
    benchmark_rows = price_panel.get(benchmark, [])
    price_ticker_count = sum(1 for ticker, rows in price_panel.items() if ticker != benchmark and rows)
    episodes: list[dict[str, Any]] = []
    for config in configs:
        for report_path in sorted((replay_root / config).glob("*/phase13_artifact_shadow_replay_report.json")):
            report = _load_json(report_path)
            if not report:
                continue
            trade_start = str(report.get("trade_start") or report_path.parent.name)
            episodes.extend(
                _episodes_from_report(
                    report,
                    report_path=report_path,
                    config=config,
                    trade_start=trade_start,
                    price_panel=price_panel,
                    benchmark_rows=benchmark_rows,
                    benchmark=benchmark,
                    horizons=horizons,
                )
            )
    unique_entries = _dedupe_entries(episodes)

    payload = {
        "artifact_name": "lester_entry_setup_attribution",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "prices_source": str(prices_path),
        "replay_root": str(replay_root),
        "configs": list(configs),
        "benchmark": benchmark,
        "price_ticker_count": price_ticker_count,
        "horizons": list(horizons),
        "episode_count": len(episodes),
        "unique_entry_count": len(unique_entries),
        "label_counts": dict(sorted(Counter(row["setup_label"] for row in episodes).items())),
        "unique_label_counts": dict(sorted(Counter(row["setup_label"] for row in unique_entries).items())),
        "stage_setup_label_counts": dict(sorted(Counter(row["stage_setup_label"] for row in episodes).items())),
        "unique_stage_setup_label_counts": dict(sorted(Counter(row["stage_setup_label"] for row in unique_entries).items())),
        "price_coverage": _price_coverage(episodes),
        "unique_price_coverage": _price_coverage(unique_entries),
        "by_config": _aggregate(episodes, "config", horizons),
        "by_config_setup_label": _aggregate(episodes, "config_setup_label", horizons),
        "by_setup_label": _aggregate(episodes, "setup_label", horizons),
        "by_stage_setup_label": _aggregate(episodes, "stage_setup_label", horizons),
        "by_deployment_setup_label": _aggregate(episodes, "deployment_setup_label", horizons),
        "by_unique_setup_label": _aggregate(unique_entries, "setup_label", horizons),
        "by_unique_stage_setup_label": _aggregate(unique_entries, "stage_setup_label", horizons),
        "episodes": episodes,
        "unique_entries": unique_entries,
        "methodology": {
            "unit": "One row per ticker position episode inside each replay report, anchored on the first BUY for that ticker.",
            "unique_unit": "Unique-entry summaries collapse repeated replay windows/configs by ticker plus entry date; they are signal diagnostics, not portfolio PnL.",
            "pnl_basis": "realized_pnl is the sum of SELL rows for the ticker in that replay report; open residuals are not allocated as realized PnL.",
            "label_basis": "Stage and setup label are recomputed with daily rows at or before the first entry date.",
            "coverage_warning": f"The local daily price panel has {price_ticker_count} stocks plus {benchmark}; missing tickers are labeled PRICE_MISSING and excluded from forward-return averages.",
            "recommendation_status": "Observation-only attribution; no selector, sizing, or execution behavior changed.",
        },
    }
    return payload


def write_json(payload: dict[str, Any], path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return out


def write_markdown(payload: dict[str, Any], path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    horizons = [int(value) for value in payload["horizons"]]
    horizon = 21 if 21 in horizons else horizons[-1]
    lines = [
        "# Lester Entry Setup Attribution",
        "",
        f"- Generated: `{payload['generated_at']}`",
        f"- Replay root: `{payload['replay_root']}`",
        f"- Prices: `{payload['prices_source']}`",
        f"- Episodes: `{payload['episode_count']}`",
        f"- Unique entries: `{payload['unique_entry_count']}`",
        f"- Price coverage: `{payload['price_coverage']['covered']} covered / `{payload['price_coverage']['missing']}` missing",
        "",
        "## By Config",
        "",
        _markdown_table(payload["by_config"], horizon),
        "",
        "## By Setup Label",
        "",
        _markdown_table(payload["by_setup_label"], horizon),
        "",
        "## Unique Entry x Setup Label",
        "",
        _markdown_table(payload["by_unique_setup_label"], horizon),
        "",
        "## Config x Setup Label",
        "",
        _markdown_table(payload["by_config_setup_label"], horizon, limit=40),
        "",
        "## Stage x Setup Label",
        "",
        _markdown_table(payload["by_stage_setup_label"], horizon, limit=30),
        "",
        "## Unique Entry x Stage x Setup Label",
        "",
        _markdown_table(payload["by_unique_stage_setup_label"], horizon, limit=30),
        "",
        "## Methodology",
        "",
    ]
    for value in payload["methodology"].values():
        lines.append(f"- {value}")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def _episodes_from_report(
    report: dict[str, Any],
    *,
    report_path: Path,
    config: str,
    trade_start: str,
    price_panel: dict[str, list[dict[str, Any]]],
    benchmark_rows: list[dict[str, Any]],
    benchmark: str,
    horizons: tuple[int, ...],
) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for trade in report.get("trades") or []:
        if not isinstance(trade, dict):
            continue
        ticker = str(trade.get("ticker") or "").upper()
        if not ticker:
            continue
        slot = grouped.setdefault(ticker, {"buys": [], "sells": []})
        if trade.get("side") == "BUY":
            slot["buys"].append(trade)
        elif trade.get("side") == "SELL":
            slot["sells"].append(trade)

    rows: list[dict[str, Any]] = []
    for ticker, bucket in sorted(grouped.items()):
        buys = sorted(bucket["buys"], key=lambda row: str(row.get("timestamp") or ""))
        if not buys:
            continue
        first = buys[0]
        sells = bucket["sells"]
        entry_date = str(first.get("entry_date") or str(first.get("timestamp") or "")[:10])
        setup = _setup_at_entry(
            ticker=ticker,
            entry_date=entry_date,
            price_panel=price_panel,
            benchmark_rows=benchmark_rows,
            benchmark=benchmark,
            horizons=horizons,
        )
        realized_pnl = sum(float(row.get("realized_pnl") or 0.0) for row in sells)
        exit_triggers = sorted({str(row.get("exit_trigger") or row.get("exit_reason") or "UNKNOWN") for row in sells})
        buy_qty = sum(int(row.get("quantity") or 0) for row in buys)
        sell_qty = sum(int(row.get("quantity") or 0) for row in sells)
        deployment_class = str(first.get("deployment_class") or "UNKNOWN")
        setup_label = setup["setup_label"]
        stage = setup["stage"]
        row = {
            "config": config,
            "trade_start": trade_start,
            "report_path": str(report_path),
            "ticker": ticker,
            "entry_date": entry_date,
            "entry_timestamp": first.get("timestamp"),
            "rank": first.get("rank"),
            "selector_rank": first.get("selector_rank"),
            "deployment_class": deployment_class,
            "watch_only": bool(first.get("watch_only")),
            "paper_trade_eligible": bool(first.get("paper_trade_eligible")),
            "initial_position_pct": first.get("initial_position_pct"),
            "buy_qty": buy_qty,
            "sell_qty": sell_qty,
            "open_qty": buy_qty - sell_qty,
            "realized_pnl": round(realized_pnl, 6),
            "realized_win": realized_pnl > 0,
            "hard_stop": "hard_stop" in exit_triggers,
            "profit_protection": "profit_protection" in exit_triggers,
            "trailing_stop": "trailing_stop" in exit_triggers,
            "exit_triggers": exit_triggers,
            "stage": stage,
            "setup_label": setup_label,
            "stage_setup_label": f"{stage}|{setup_label}",
            "config_setup_label": f"{config}|{setup_label}",
            "deployment_setup_label": f"{deployment_class}|{setup_label}",
            **setup,
        }
        rows.append(row)
    return rows


def _dedupe_entries(episodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: dict[tuple[str, str], dict[str, Any]] = {}
    for row in sorted(episodes, key=lambda item: (str(item.get("ticker") or ""), str(item.get("entry_date") or ""), str(item.get("config") or ""))):
        key = (str(row.get("ticker") or ""), str(row.get("entry_date") or ""))
        deduped.setdefault(key, {**row, "deduped_episode_count": 0, "deduped_configs": [], "deduped_trade_starts": []})
        slot = deduped[key]
        slot["deduped_episode_count"] += 1
        config = str(row.get("config") or "")
        trade_start = str(row.get("trade_start") or "")
        if config and config not in slot["deduped_configs"]:
            slot["deduped_configs"].append(config)
        if trade_start and trade_start not in slot["deduped_trade_starts"]:
            slot["deduped_trade_starts"].append(trade_start)
    return list(deduped.values())


def _setup_at_entry(
    *,
    ticker: str,
    entry_date: str,
    price_panel: dict[str, list[dict[str, Any]]],
    benchmark_rows: list[dict[str, Any]],
    benchmark: str,
    horizons: tuple[int, ...],
) -> dict[str, Any]:
    rows = price_panel.get(ticker)
    if not rows:
        return {"stage": "PRICE_MISSING", "setup_label": "PRICE_MISSING", "price_covered": False}
    by_date = {str(row["date"]): idx for idx, row in enumerate(rows)}
    idx = by_date.get(entry_date)
    if idx is None:
        earlier = [pos for pos, row in enumerate(rows) if str(row["date"]) <= entry_date]
        if not earlier:
            return {"stage": "PRICE_MISSING_ASOF", "setup_label": "PRICE_MISSING_ASOF", "price_covered": False}
        idx = earlier[-1]
    history = rows[: idx + 1]
    benchmark_history = [row for row in benchmark_rows if str(row["date"]) <= str(rows[idx]["date"])]
    if len(history) < 260 or len(benchmark_history) < 260:
        return {"stage": "INSUFFICIENT_HISTORY", "setup_label": "INSUFFICIENT_HISTORY", "price_covered": False}
    stage = compute_structural_stage(ticker, history, benchmark_history, benchmark=benchmark)
    setup = compute_setup_maturity(
        ticker,
        str(stage.get("stage") or "UNKNOWN"),
        history,
        benchmark_history,
        structure=stage.get("structure"),
    )
    outcome: dict[str, Any] = {}
    for horizon in horizons:
        if idx + horizon >= len(rows):
            continue
        entry_close = float(rows[idx]["close"])
        future = rows[idx + horizon]
        path = rows[idx + 1 : idx + horizon + 1]
        outcome[f"return_{horizon}d"] = round(float(future["close"]) / entry_close - 1.0, 6)
        outcome[f"mae_{horizon}d"] = round(min(float(row["low"]) for row in path) / entry_close - 1.0, 6)
        outcome[f"mfe_{horizon}d"] = round(max(float(row["high"]) for row in path) / entry_close - 1.0, 6)
    return {
        "stage": str(stage.get("stage") or "UNKNOWN"),
        "setup_label": str(setup.get("setup_label") or "UNKNOWN"),
        "stage_structure": stage.get("structure"),
        "setup_reasons": setup.get("reasons", []),
        "price_covered": True,
        **outcome,
    }


def _aggregate(rows: list[dict[str, Any]], key: str, horizons: tuple[int, ...]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[str(row.get(key) or "UNKNOWN")].append(row)
    result: list[dict[str, Any]] = []
    for label, bucket in sorted(grouped.items(), key=lambda item: (-len(item[1]), item[0])):
        pnls = [float(row.get("realized_pnl") or 0.0) for row in bucket]
        summary: dict[str, Any] = {
            "label": label,
            "episode_count": len(bucket),
            "realized_pnl_total": round(sum(pnls), 4),
            "realized_pnl_avg": round(sum(pnls) / len(pnls), 4),
            "realized_pnl_median": round(median(pnls), 4),
            "realized_win_rate": round(sum(value > 0 for value in pnls) / len(pnls), 4),
            "hard_stop_rate": round(sum(bool(row.get("hard_stop")) for row in bucket) / len(bucket), 4),
            "profit_protection_rate": round(sum(bool(row.get("profit_protection")) for row in bucket) / len(bucket), 4),
            "watch_only_rate": round(sum(bool(row.get("watch_only")) for row in bucket) / len(bucket), 4),
            "price_covered_count": sum(bool(row.get("price_covered")) for row in bucket),
        }
        for horizon in horizons:
            returns = [float(row[f"return_{horizon}d"]) for row in bucket if row.get(f"return_{horizon}d") is not None]
            maes = [float(row[f"mae_{horizon}d"]) for row in bucket if row.get(f"mae_{horizon}d") is not None]
            if returns:
                summary[f"avg_return_{horizon}d_pct"] = round(sum(returns) / len(returns) * 100.0, 4)
                summary[f"median_return_{horizon}d_pct"] = round(median(returns) * 100.0, 4)
                summary[f"win_rate_{horizon}d"] = round(sum(value > 0 for value in returns) / len(returns), 4)
            if maes:
                summary[f"avg_mae_{horizon}d_pct"] = round(sum(maes) / len(maes) * 100.0, 4)
        result.append(summary)
    return result


def _markdown_table(rows: list[dict[str, Any]], horizon: int, *, limit: int | None = None) -> str:
    shown = rows if limit is None else rows[:limit]
    headers = ["Label", "N", "Pnl", "Avg PnL", "Win", "Hard Stop", f"Avg {horizon}d", f"MAE {horizon}d", "Covered"]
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
                    str(row["episode_count"]),
                    f"{float(row['realized_pnl_total']):+.1f}",
                    f"{float(row['realized_pnl_avg']):+.1f}",
                    f"{float(row['realized_win_rate']) * 100:.1f}%",
                    f"{float(row['hard_stop_rate']) * 100:.1f}%",
                    _fmt_optional_pct(row.get(f"avg_return_{horizon}d_pct")),
                    _fmt_optional_pct(row.get(f"avg_mae_{horizon}d_pct")),
                    str(row["price_covered_count"]),
                ]
            )
            + " |"
        )
    return "\n".join(lines)


def _price_coverage(rows: list[dict[str, Any]]) -> dict[str, int]:
    covered = sum(bool(row.get("price_covered")) for row in rows)
    return {"covered": covered, "missing": len(rows) - covered}


def _load_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _fmt_optional_pct(value: Any) -> str:
    if value is None:
        return "n/a"
    return f"{float(value):+.2f}%"


if __name__ == "__main__":
    main()
