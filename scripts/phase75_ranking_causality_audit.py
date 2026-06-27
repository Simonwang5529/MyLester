"""
Phase 7.5 - Ranking Causality Audit.

Audit-only methodology:
- build a frozen candidate-level ranking panel from an existing replay artifact
- derive future labels point-in-time safely for audit outputs only
- test whether ranking order itself contains predictive structure
- separate candidate-level predictive evidence from deployable/executed evidence
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import random
import statistics
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from run_real_month_news_backtest import _fetch_prices

import run_production_workflow_replay as replay
from mypeice.agents.investment.factor_registry import ACTIVE_OPPORTUNITY_WEIGHTS
from mypeice.agents.investment.prices import PriceService


REPO_ROOT = Path(__file__).resolve().parent.parent
RAW_REPLAY = REPO_ROOT / "full_agent_replay_24m.json"
PANEL_CACHE = REPO_ROOT / "tmp" / "phase75_ranking_candidate_panel.json"

OUT_PANEL = REPO_ROOT / "ranking_candidate_panel.csv"
OUT_SNAPSHOT = REPO_ROOT / "ranking_snapshot.json"
OUT_BUCKET_CSV = REPO_ROOT / "ranking_bucket_audit.csv"
OUT_BUCKET_DAILY = REPO_ROOT / "ranking_bucket_daily.csv"
OUT_BUCKET_SUMMARY = REPO_ROOT / "ranking_bucket_summary.json"
OUT_SHUFFLE_JSON = REPO_ROOT / "ranking_shuffle_benchmark.json"
OUT_SHUFFLE_TRIALS = REPO_ROOT / "ranking_shuffle_trials.csv"
OUT_TOPK = REPO_ROOT / "topk_sensitivity_report.json"
OUT_SCORE_CURVE_CSV = REPO_ROOT / "score_decay_curve.csv"
OUT_SCORE_CURVE_JSON = REPO_ROOT / "score_decay_curve_report.json"
OUT_DAILY_RANK_IC = REPO_ROOT / "daily_rank_ic.csv"
OUT_RANK_IC_SUMMARY = REPO_ROOT / "rank_ic_summary.json"
OUT_SELECTED_VS_NON = REPO_ROOT / "selected_vs_nonselected_report.json"
OUT_VERDICT = REPO_ROOT / "ranking_causality_verdict.json"
OUT_AUDIT_JSON = REPO_ROOT / "phase75_ranking_causality_audit.json"
OUT_AUDIT_MD = REPO_ROOT / "phase75_ranking_causality_audit_report.md"

BENCHMARK_BUCKETS = ("Top 5%", "Top 10%", "Top 20%", "Middle 60%", "Bottom 20%", "Bottom 10%", "Bottom 5%")
SMALL_BUCKETS = ("Rank 1", "Rank 2-3", "Rank 4-5", "Rank 6-10", "Rest")
CORE_FACTOR_SCORES = (
    "predictive_signal_score",
    "capital_flow_score",
    "thesis_score",
    "failure_memory_score",
)
HORIZONS = (5, 10, 20)
RANDOM_RUNS = 1000
RANDOM_SEED = 42
MIN_RANK_IC_CANDIDATES = 8


def _load_json(path: Path) -> dict[str, Any]:
    with path.open() as fh:
        return json.load(fh)


def _safe_round(value: float | None, digits: int = 6) -> float | None:
    return round(value, digits) if value is not None else None


def _mean(values: list[float]) -> float | None:
    return statistics.mean(values) if values else None


def _median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def _profit_factor(values: list[float]) -> float | None:
    gains = sum(value for value in values if value > 0)
    losses = -sum(value for value in values if value < 0)
    if losses == 0:
        return None if gains == 0 else math.inf
    return gains / losses


def _sharpe(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    stdev = statistics.pstdev(values)
    if stdev == 0:
        return None
    return statistics.mean(values) / stdev * math.sqrt(len(values))


def _sortino(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    downside = [min(0.0, value) for value in values]
    downside_dev = math.sqrt(sum(value * value for value in downside) / len(downside))
    if downside_dev == 0:
        return None
    return statistics.mean(values) / downside_dev * math.sqrt(len(values))


def _max_drawdown_proxy(values: list[float]) -> float | None:
    if not values:
        return None
    equity = 1.0
    peak = 1.0
    worst = 0.0
    for value in values:
        equity *= 1.0 + value
        peak = max(peak, equity)
        worst = min(worst, equity / peak - 1.0)
    return worst


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2 or len(xs) != len(ys):
        return None
    mean_x = statistics.mean(xs)
    mean_y = statistics.mean(ys)
    num = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    den_x = math.sqrt(sum((x - mean_x) ** 2 for x in xs))
    den_y = math.sqrt(sum((y - mean_y) ** 2 for y in ys))
    if den_x == 0 or den_y == 0:
        return None
    return num / den_x / den_y


def _rank_list(values: list[float]) -> list[float]:
    indexed = sorted(enumerate(values), key=lambda item: item[1])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(indexed):
        j = i
        while j + 1 < len(indexed) and indexed[j + 1][1] == indexed[i][1]:
            j += 1
        avg = (i + j + 2) / 2.0
        for k in range(i, j + 1):
            ranks[indexed[k][0]] = avg
        i = j + 1
    return ranks


def _spearman(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2 or len(xs) != len(ys):
        return None
    return _pearson(_rank_list(xs), _rank_list(ys))


def _rows_by_date(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[str(row.get("date") or "")].append(row)
    return grouped


def clamp_fetch_end(end_date: date, today: date | None = None) -> date:
    ceiling = today or datetime.now(timezone.utc).date()
    return min(end_date + timedelta(days=60), ceiling)


def derive_final_ranks(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ranked = sorted(
        (dict(row) for row in rows),
        key=lambda row: (
            -(float(row.get("final_ranking_score") or row.get("final_score") or row.get("score") or 0.0)),
            str(row.get("ticker") or ""),
            str(row.get("candidate_id") or ""),
        ),
    )
    for idx, row in enumerate(ranked, start=1):
        row["final_rank"] = idx
        row["final_score"] = float(row.get("final_ranking_score") or row.get("final_score") or row.get("score") or 0.0)
    return ranked


def mark_selected_candidates(rows: list[dict[str, Any]], trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    trade_lookup = {
        (str(trade.get("entry_date") or ""), str(trade.get("ticker") or "").upper()): trade
        for trade in trades
    }
    marked = []
    for row in rows:
        copied = dict(row)
        key = (str(copied.get("date") or ""), str(copied.get("ticker") or "").upper())
        trade = trade_lookup.get(key)
        copied["selected_for_trade"] = trade is not None
        copied["realized_trade_return"] = (
            float(trade.get("return_pct") or 0.0) / 100.0 if trade is not None and trade.get("return_pct") is not None else None
        )
        copied["pnl"] = float(trade.get("pnl")) if trade is not None and trade.get("pnl") is not None else None
        marked.append(copied)
    return marked


def _future_alpha_key(horizon: int) -> str:
    return f"future_{horizon}d_alpha"


def _future_alpha_values(rows: list[dict[str, Any]], horizon: int) -> list[float]:
    key = _future_alpha_key(horizon)
    return [float(row[key]) for row in rows if row.get(key) is not None]


def _future_alpha_summary(rows: list[dict[str, Any]], horizon: int) -> tuple[float | None, float | None, float | None]:
    values = _future_alpha_values(rows, horizon)
    if not values:
        return None, None, None
    return _mean(values), _median(values), sum(1 for value in values if value > 0) / len(values)


def _selection_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    returns = [float(row["future_return"]) for row in rows if row.get("future_return") is not None]
    alphas = [float(row["future_20d_alpha"]) for row in rows if row.get("future_20d_alpha") is not None]
    return {
        "return": _safe_round(_mean(returns)),
        "alpha": _safe_round(_mean(alphas)),
        "sharpe": _safe_round(_sharpe(returns)),
        "sortino": _safe_round(_sortino(returns)),
        "drawdown": _safe_round(_max_drawdown_proxy(returns)),
        "trade_count": len(returns),
        "win_rate": _safe_round(sum(1 for value in returns if value > 0) / len(returns) if returns else None),
        "profit_factor": _safe_round(_profit_factor(returns)),
    }


def _hash_json(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _percentile_rank_desc(index: int, count: int) -> float:
    if count <= 1:
        return 100.0
    return 100.0 * (count - 1 - index) / (count - 1)


def _percent_bucket_label(rank: int, count: int) -> list[str]:
    labels: list[str] = []
    top5 = max(1, math.ceil(count * 0.05))
    top10 = max(1, math.ceil(count * 0.10))
    top20 = max(1, math.ceil(count * 0.20))
    bottom5 = max(1, math.ceil(count * 0.05))
    bottom10 = max(1, math.ceil(count * 0.10))
    bottom20 = max(1, math.ceil(count * 0.20))
    middle_low = top20 + 1
    middle_high = max(middle_low - 1, count - bottom20)
    if rank <= top5:
        labels.append("Top 5%")
    if rank <= top10:
        labels.append("Top 10%")
    if rank <= top20:
        labels.append("Top 20%")
    if middle_low <= rank <= middle_high:
        labels.append("Middle 60%")
    if rank > count - bottom20:
        labels.append("Bottom 20%")
    if rank > count - bottom10:
        labels.append("Bottom 10%")
    if rank > count - bottom5:
        labels.append("Bottom 5%")
    return labels


def _small_bucket_label(rank: int) -> str:
    if rank == 1:
        return "Rank 1"
    if rank <= 3:
        return "Rank 2-3"
    if rank <= 5:
        return "Rank 4-5"
    if rank <= 10:
        return "Rank 6-10"
    return "Rest"


def evaluate_bucket_monotonicity(summary: dict[str, dict[str, Any]]) -> dict[str, str]:
    verdict: dict[str, str] = {}
    for horizon in HORIZONS:
        key = _future_alpha_key(horizon)
        top = summary.get("Top 10%", {}).get(f"mean_{key}")
        mid = summary.get("Middle 60%", {}).get(f"mean_{key}")
        bottom = summary.get("Bottom 10%", {}).get(f"mean_{key}")
        if top is None or mid is None or bottom is None:
            verdict[key] = "FAIL"
        elif top > mid > bottom:
            verdict[key] = "PASS"
        elif top > bottom:
            verdict[key] = "WARNING"
        else:
            verdict[key] = "FAIL"
    return verdict


def compute_daily_rank_ic(day: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    record: dict[str, Any] = {"date": day, "candidate_count": len(rows)}
    signed_rank = [-float(row["final_rank"]) for row in rows if row.get("final_rank") is not None]
    for horizon in HORIZONS:
        key = _future_alpha_key(horizon)
        paired = [
            (-float(row["final_rank"]), float(row[key]))
            for row in rows
            if row.get("final_rank") is not None and row.get(key) is not None
        ]
        record[f"rank_ic_{horizon}d"] = _safe_round(_spearman([x for x, _ in paired], [y for _, y in paired])) if paired else None
    return record


def select_topk_rows(rows: list[dict[str, Any]], k: int) -> list[dict[str, Any]]:
    return sorted((dict(row) for row in rows), key=lambda row: int(row["final_rank"]))[: max(0, int(k))]


def sample_shuffled_topk(rows: list[dict[str, Any]], k: int, *, mode: str, rng: random.Random) -> list[dict[str, Any]]:
    ordered = sorted(rows, key=lambda row: int(row["final_rank"]))
    if k <= 0 or not ordered:
        return []
    if mode == "full_daily_rank_shuffle":
        pool = list(ordered)
        rng.shuffle(pool)
        return pool[:k]
    if mode == "top_band_shuffle":
        top_band = ordered[: max(k, math.ceil(len(ordered) * 0.20))]
        shuffled = list(top_band)
        rng.shuffle(shuffled)
        return shuffled[:k]
    if mode == "topk_replacement_shuffle":
        selected_keys = {(str(row.get("date") or ""), str(row.get("ticker") or "").upper()) for row in ordered[:k]}
        replacement_pool = [
            row
            for row in ordered
            if (str(row.get("date") or ""), str(row.get("ticker") or "").upper()) not in selected_keys
        ]
        pool = replacement_pool or ordered
        if len(pool) <= k:
            return list(pool)
        return rng.sample(pool, k)
    raise ValueError(f"unsupported shuffle mode: {mode}")


def _build_candidate_panel(raw: dict[str, Any]) -> dict[str, Any]:
    config = dict(raw.get("config") or {})
    rows = [dict(row) for row in raw.get("scorecard_rows", [])]
    trades = [dict(row) for row in raw.get("trades", [])]

    start_date = date.fromisoformat(str(config["start_date"]))
    end_date = date.fromisoformat(str(config["end_date"]))
    benchmark = str(config.get("benchmark") or "QQQ")
    universe = tuple(dict.fromkeys(str(ticker).upper() for ticker in config.get("universe", [])))

    price_service = PriceService(cache_ttl_seconds=300, history_timeout_seconds=12)
    warmup_start = start_date - timedelta(days=90)
    fetch_end = clamp_fetch_end(end_date)
    symbols = tuple(dict.fromkeys((*universe, benchmark)))
    price_series: dict[str, Any] = {}
    price_fetch_errors: dict[str, str] = {}
    for ticker in symbols:
        try:
            price_series[ticker] = _fetch_prices(price_service, ticker, warmup_start, fetch_end)
        except Exception as exc:
            price_fetch_errors[ticker] = f"{type(exc).__name__}: {exc}"

    benchmark_series = price_series.get(benchmark, [])
    enriched_rows: list[dict[str, Any]] = []
    for row in rows:
        copied = dict(row)
        ticker = str(copied.get("ticker") or "").upper()
        day = date.fromisoformat(str(copied.get("date") or ""))
        labels = replay._future_labels_for_row(
            ticker=ticker,
            entry_day=day,
            price_series=price_series,
            benchmark_series=benchmark_series,
        )
        copied.update(labels)
        copied["ticker"] = ticker
        copied["candidate_id"] = copied.get("candidate_id") or f"{copied['date']}:{ticker}"
        copied["final_score"] = float(copied.get("final_ranking_score") or copied.get("score") or 0.0)
        enriched_rows.append(copied)

    by_date = _rows_by_date(enriched_rows)
    ranked_rows: list[dict[str, Any]] = []
    for day in sorted(by_date):
        ranked_rows.extend(derive_final_ranks(by_date[day]))

    ranked_rows = mark_selected_candidates(ranked_rows, trades)
    return {
        "config": config,
        "coverage": {
            "row_count": len(ranked_rows),
            "trade_count": len(trades),
            "labeled_20d_count": sum(row.get("future_20d_alpha") is not None for row in ranked_rows),
            "selected_count": sum(1 for row in ranked_rows if row.get("selected_for_trade")),
            "price_fetch_errors": price_fetch_errors,
        },
        "rows": ranked_rows,
    }


def load_candidate_panel() -> dict[str, Any]:
    if PANEL_CACHE.exists():
        cached = _load_json(PANEL_CACHE)
        if cached.get("coverage", {}).get("labeled_20d_count", 0) > 0:
            return cached
    dataset = _build_candidate_panel(_load_json(RAW_REPLAY))
    PANEL_CACHE.parent.mkdir(parents=True, exist_ok=True)
    PANEL_CACHE.write_text(json.dumps(dataset, indent=2) + "\n")
    return dataset


def write_candidate_panel_csv(rows: list[dict[str, Any]]) -> None:
    fieldnames = [
        "date",
        "ticker",
        "candidate_id",
        "final_rank",
        "final_score",
        "selected_for_trade",
        "future_5d_alpha",
        "future_10d_alpha",
        "future_20d_alpha",
        "future_return",
        "realized_trade_return",
        "pnl",
    ]
    with OUT_PANEL.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({name: row.get(name) for name in fieldnames})


def build_ranking_snapshot(config: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    factor_payload = {
        "weights": dict(sorted((k, float(v)) for k, v in ACTIVE_OPPORTUNITY_WEIGHTS.items())),
    }
    ties_documented = "Descending final_score, then ticker asc, then candidate_id asc"
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ranking_config_hash": _hash_json(config),
        "factor_registry_hash": _hash_json(factor_payload),
        "num_dates": len(_rows_by_date(rows)),
        "num_candidates": len(rows),
        "num_selected_trades": sum(1 for row in rows if row.get("selected_for_trade")),
        "rank_field": "final_rank",
        "score_field": "final_score",
        "future_label_fields": ["future_5d_alpha", "future_10d_alpha", "future_20d_alpha"],
        "rank_tie_break_rule": ties_documented,
        "rank_one_is_highest": True,
    }


def _bucket_row(date_key: str, scheme: str, bucket: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "date": date_key,
        "bucket_scheme": scheme,
        "bucket": bucket,
        "candidate_count": len(rows),
    }
    for horizon in HORIZONS:
        mean_alpha, median_alpha, win_rate = _future_alpha_summary(rows, horizon)
        payload[f"mean_future_{horizon}d_alpha"] = _safe_round(mean_alpha)
        payload[f"median_future_{horizon}d_alpha"] = _safe_round(median_alpha)
        payload[f"win_rate_{horizon}d"] = _safe_round(win_rate)
    selected = [row for row in rows if row.get("selected_for_trade")]
    selected_returns = [float(row["realized_trade_return"]) for row in selected if row.get("realized_trade_return") is not None]
    payload["selected_trade_count"] = len(selected)
    payload["realized_return_mean"] = _safe_round(_mean(selected_returns))
    payload["realized_return_median"] = _safe_round(_median(selected_returns))
    return payload


def ranking_bucket_audit(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    grouped = _rows_by_date(rows)
    daily_rows: list[dict[str, Any]] = []
    aggregate_percent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    aggregate_small: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for day, day_rows in grouped.items():
        ordered = sorted(day_rows, key=lambda row: int(row["final_rank"]))
        percent_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
        small_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
        count = len(ordered)
        for row in ordered:
            for label in _percent_bucket_label(int(row["final_rank"]), count):
                percent_buckets[label].append(row)
                aggregate_percent[label].append(row)
            small_label = _small_bucket_label(int(row["final_rank"]))
            small_buckets[small_label].append(row)
            aggregate_small[small_label].append(row)
        for bucket in BENCHMARK_BUCKETS:
            daily_rows.append(_bucket_row(day, "percent", bucket, percent_buckets.get(bucket, [])))
        for bucket in SMALL_BUCKETS:
            daily_rows.append(_bucket_row(day, "small_universe", bucket, small_buckets.get(bucket, [])))

    summary_percent = {
        bucket: _bucket_row("ALL", "percent", bucket, aggregate_percent.get(bucket, []))
        for bucket in BENCHMARK_BUCKETS
    }
    monotonicity = evaluate_bucket_monotonicity(summary_percent)
    top_bottom_spread = {
        f"future_{horizon}d_alpha": _safe_round(
            (summary_percent["Top 10%"].get(f"mean_future_{horizon}d_alpha") or 0.0)
            - (summary_percent["Bottom 10%"].get(f"mean_future_{horizon}d_alpha") or 0.0)
        )
        for horizon in HORIZONS
    }
    sample_warnings = []
    for bucket in BENCHMARK_BUCKETS:
        if int(summary_percent[bucket]["candidate_count"] or 0) < 50:
            sample_warnings.append(f"{bucket} has fewer than 50 labeled candidate observations.")

    summary = {
        "bucket_monotonicity": monotonicity,
        "top_vs_bottom_spread": top_bottom_spread,
        "top_bucket_win_rate": {
            f"future_{horizon}d_alpha": summary_percent["Top 10%"].get(f"win_rate_{horizon}d")
            for horizon in HORIZONS
        },
        "bottom_bucket_win_rate": {
            f"future_{horizon}d_alpha": summary_percent["Bottom 10%"].get(f"win_rate_{horizon}d")
            for horizon in HORIZONS
        },
        "aggregate_percent_buckets": summary_percent,
        "aggregate_small_universe_buckets": {
            bucket: _bucket_row("ALL", "small_universe", bucket, aggregate_small.get(bucket, []))
            for bucket in SMALL_BUCKETS
        },
        "sample_warnings": sample_warnings,
    }
    return daily_rows, summary


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fieldnames = sorted({key for row in rows for key in row.keys()})
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _selected_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in rows if row.get("selected_for_trade")]


def _shuffle_trial_metrics(rows: list[dict[str, Any]], mode: str, rng: random.Random) -> dict[str, Any]:
    grouped = _rows_by_date(rows)
    picked: list[dict[str, Any]] = []
    for day_rows in grouped.values():
        k = sum(1 for row in day_rows if row.get("selected_for_trade"))
        if k <= 0:
            continue
        picked.extend(sample_shuffled_topk(day_rows, k=k, mode=mode, rng=rng))
    return _selection_metrics(picked)


def ranking_shuffle_benchmark(rows: list[dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    current_metrics = _selection_metrics(_selected_rows(rows))
    rng = random.Random(RANDOM_SEED)
    variants = ("full_daily_rank_shuffle", "top_band_shuffle", "topk_replacement_shuffle")
    trial_rows: list[dict[str, Any]] = []
    variant_summary: dict[str, Any] = {}
    for mode in variants:
        metrics_list: list[dict[str, Any]] = []
        for trial in range(1, RANDOM_RUNS + 1):
            metrics = _shuffle_trial_metrics(rows, mode, rng)
            metrics_list.append(metrics)
            trial_rows.append(
                {
                    "variant": mode,
                    "trial": trial,
                    "return": metrics.get("return"),
                    "alpha": metrics.get("alpha"),
                    "sharpe": metrics.get("sharpe"),
                    "sortino": metrics.get("sortino"),
                    "drawdown": metrics.get("drawdown"),
                    "trade_count": metrics.get("trade_count"),
                }
            )
        returns = [float(item["return"]) for item in metrics_list if item.get("return") is not None]
        sharpes = [float(item["sharpe"]) for item in metrics_list if item.get("sharpe") is not None]
        current_return = float(current_metrics.get("return") or 0.0)
        current_sharpe = float(current_metrics.get("sharpe") or 0.0)
        variant_summary[mode] = {
            "num_trials": len(metrics_list),
            "mean_return": _safe_round(_mean(returns)),
            "median_return": _safe_round(_median(returns)),
            "std_return": _safe_round(statistics.pstdev(returns) if len(returns) > 1 else None),
            "mean_sharpe": _safe_round(_mean(sharpes)),
            "median_sharpe": _safe_round(_median(sharpes)),
            "p_value_return": _safe_round(sum(1 for value in returns if value >= current_return) / len(returns) if returns else None),
            "p_value_sharpe": _safe_round(sum(1 for value in sharpes if value >= current_sharpe) / len(sharpes) if sharpes else None),
            "percentile_rank_return": _safe_round(sum(1 for value in returns if value <= current_return) / len(returns) if returns else None),
            "percentile_rank_sharpe": _safe_round(sum(1 for value in sharpes if value <= current_sharpe) / len(sharpes) if sharpes else None),
        }
    report = {
        "current_metrics": current_metrics,
        "shuffle_variants": variant_summary,
    }
    return report, trial_rows


def topk_sensitivity_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    grouped = _rows_by_date(rows)
    current_k = _safe_round(_mean([sum(1 for row in day_rows if row.get("selected_for_trade")) for day_rows in grouped.values()]), 4)
    results: dict[str, Any] = {}
    alpha_series: list[tuple[int, float | None]] = []
    for k in (1, 3, 5, 10, 20):
        picked: list[dict[str, Any]] = []
        for day_rows in grouped.values():
            picked.extend(select_topk_rows(day_rows, k))
        metrics = _selection_metrics(picked)
        results[f"top_{k}"] = metrics
        alpha_series.append((k, metrics.get("alpha")))
    comparable = [alpha for _, alpha in alpha_series if alpha is not None]
    monotonic = all(
        alpha_series[idx][1] is not None
        and alpha_series[idx + 1][1] is not None
        and float(alpha_series[idx][1]) >= float(alpha_series[idx + 1][1])
        for idx in range(len(alpha_series) - 1)
    )
    partial = len(comparable) >= 2 and float(results["top_1"].get("alpha") or 0.0) > float(results["top_20"].get("alpha") or 0.0)
    best_k = max(alpha_series, key=lambda item: float(item[1] or -999.0))[0]
    return {
        "current_k": current_k,
        "topk_results": results,
        "alpha_decay_pattern": "MONOTONIC" if monotonic else "PARTIAL" if partial else "NONE",
        "fragility_warning": best_k not in (1, 3, 5),
    }


def _score_percentile_bucket(score_pct: float) -> str:
    lower = int(min(90, max(0, math.floor(score_pct / 10.0) * 10)))
    upper = lower + 10
    return f"{lower}-{upper}"


def score_decay_curve(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    grouped = _rows_by_date(rows)
    records: list[dict[str, Any]] = []
    aggregate: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    score_names = ("final_score", *CORE_FACTOR_SCORES)
    for day_rows in grouped.values():
        for score_name in score_names:
            scored = []
            for row in day_rows:
                if score_name == "final_score":
                    value = row.get("final_score")
                else:
                    value = (row.get("active_factor_values") or {}).get(score_name)
                if value is None:
                    continue
                scored.append((float(value), row))
            if len(scored) < 2:
                continue
            scored.sort(key=lambda item: item[0])
            for idx, (_, row) in enumerate(scored):
                pct = _percentile_rank_desc(idx, len(scored))
                bucket = _score_percentile_bucket(pct)
                aggregate[score_name][bucket].append(row)
    for score_name, bucket_map in aggregate.items():
        for bucket in sorted(bucket_map.keys()):
            bucket_rows = bucket_map[bucket]
            entry: dict[str, Any] = {
                "score_name": score_name,
                "percentile_bucket": bucket,
                "candidate_count": len(bucket_rows),
            }
            for horizon in HORIZONS:
                mean_alpha, median_alpha, win_rate = _future_alpha_summary(bucket_rows, horizon)
                entry[f"mean_future_{horizon}d_alpha"] = _safe_round(mean_alpha)
                entry[f"median_future_{horizon}d_alpha"] = _safe_round(median_alpha)
                entry[f"win_rate_{horizon}d"] = _safe_round(win_rate)
            records.append(entry)

    def curve_verdict(score_name: str) -> tuple[dict[str, str], dict[str, float | None], dict[str, float | None]]:
        score_rows = [row for row in records if row["score_name"] == score_name]
        by_bucket = {row["percentile_bucket"]: row for row in score_rows}
        verdict: dict[str, str] = {}
        monotonicity_score: dict[str, float | None] = {}
        slopes: dict[str, float | None] = {}
        bucket_order = [f"{i}-{i+10}" for i in range(0, 100, 10)]
        for horizon in HORIZONS:
            ys = [by_bucket[bucket].get(f"mean_future_{horizon}d_alpha") for bucket in bucket_order if by_bucket.get(bucket)]
            xs = [idx for idx, bucket in enumerate(bucket_order) if by_bucket.get(bucket)]
            top = by_bucket.get("90-100", {}).get(f"mean_future_{horizon}d_alpha")
            bottom = by_bucket.get("0-10", {}).get(f"mean_future_{horizon}d_alpha")
            rho = _spearman([float(x) for x in xs], [float(y) for y in ys]) if len(xs) >= 2 and all(y is not None for y in ys) else None
            slope = ((float(top) - float(bottom)) / 9.0) if top is not None and bottom is not None else None
            monotonicity_score[f"future_{horizon}d_alpha"] = _safe_round(rho)
            slopes[f"future_{horizon}d_alpha"] = _safe_round(slope)
            if rho is not None and rho > 0.5:
                verdict[f"future_{horizon}d_alpha"] = "PASS"
            elif top is not None and bottom is not None and float(top) > float(bottom):
                verdict[f"future_{horizon}d_alpha"] = "WARNING"
            else:
                verdict[f"future_{horizon}d_alpha"] = "FAIL"
        return verdict, monotonicity_score, slopes

    final_score_decay, final_monotonicity, final_slopes = curve_verdict("final_score")
    factor_score_decay = {}
    warnings = []
    for score_name in CORE_FACTOR_SCORES:
        verdict, monotonicity_score, slopes = curve_verdict(score_name)
        factor_score_decay[score_name] = {
            "verdict": verdict,
            "monotonicity_score": monotonicity_score,
            "slope_by_horizon": slopes,
        }
        if all(value == "FAIL" for value in verdict.values()):
            warnings.append(f"{score_name} score-decay curve is flat or adverse.")
    report = {
        "final_score_decay": final_score_decay,
        "factor_score_decay": factor_score_decay,
        "monotonicity_score": final_monotonicity,
        "slope_by_horizon": final_slopes,
        "warnings": warnings,
    }
    return records, report


def rank_ic_summary(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    grouped = _rows_by_date(rows)
    daily: list[dict[str, Any]] = []
    for day, day_rows in grouped.items():
        labeled_count = sum(1 for row in day_rows if row.get("future_20d_alpha") is not None)
        if labeled_count < MIN_RANK_IC_CANDIDATES:
            continue
        daily.append(compute_daily_rank_ic(day, day_rows))
    summary: dict[str, Any] = {"effective_dates_used": len(daily)}
    for horizon in HORIZONS:
        values = [float(row[f"rank_ic_{horizon}d"]) for row in daily if row.get(f"rank_ic_{horizon}d") is not None]
        summary[f"mean_rank_ic_{horizon}d"] = _safe_round(_mean(values))
        summary[f"median_rank_ic_{horizon}d"] = _safe_round(_median(values))
        summary[f"hit_rate_rank_ic_{horizon}d_positive"] = _safe_round(
            sum(1 for value in values if value > 0) / len(values) if values else None
        )
    return daily, summary


def selected_vs_nonselected_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    selected = [row for row in rows if row.get("selected_for_trade")]
    nonselected = [row for row in rows if not row.get("selected_for_trade")]
    report: dict[str, Any] = {
        "selected_mean_future_alpha": {},
        "nonselected_mean_future_alpha": {},
        "spread": {},
        "selected_win_rate": {},
        "nonselected_win_rate": {},
        "sample_size": {
            "selected_candidates": len(selected),
            "nonselected_candidates": len(nonselected),
        },
    }
    passes = 0
    warnings = 0
    for horizon in HORIZONS:
        key = _future_alpha_key(horizon)
        selected_values = [float(row[key]) for row in selected if row.get(key) is not None]
        nonselected_values = [float(row[key]) for row in nonselected if row.get(key) is not None]
        selected_mean = _mean(selected_values)
        nonselected_mean = _mean(nonselected_values)
        selected_win = sum(1 for value in selected_values if value > 0) / len(selected_values) if selected_values else None
        nonselected_win = sum(1 for value in nonselected_values if value > 0) / len(nonselected_values) if nonselected_values else None
        report["selected_mean_future_alpha"][key] = _safe_round(selected_mean)
        report["nonselected_mean_future_alpha"][key] = _safe_round(nonselected_mean)
        report["spread"][key] = _safe_round((selected_mean or 0.0) - (nonselected_mean or 0.0))
        report["selected_win_rate"][key] = _safe_round(selected_win)
        report["nonselected_win_rate"][key] = _safe_round(nonselected_win)
        if selected_mean is not None and nonselected_mean is not None and selected_mean > nonselected_mean and (selected_win or 0.0) > (nonselected_win or 0.0):
            passes += 1
        elif selected_mean is not None and nonselected_mean is not None and selected_mean > nonselected_mean:
            warnings += 1
    report["verdict"] = "PASS" if passes >= 2 else "WARNING" if passes + warnings >= 2 else "FAIL"
    return report


def ranking_causality_verdict(
    bucket_summary: dict[str, Any],
    shuffle_report: dict[str, Any],
    topk_report: dict[str, Any],
    score_curve_report: dict[str, Any],
    rank_ic: dict[str, Any],
    selected_vs_non: dict[str, Any],
) -> dict[str, Any]:
    monotonic_passes = sum(1 for value in bucket_summary["bucket_monotonicity"].values() if value == "PASS")
    final_score_passes = sum(1 for value in score_curve_report["final_score_decay"].values() if value == "PASS")
    rank_ic_passes = sum(
        1
        for horizon in HORIZONS
        if (rank_ic.get(f"mean_rank_ic_{horizon}d") or 0.0) > 0
        and (rank_ic.get(f"median_rank_ic_{horizon}d") or 0.0) > 0
        and (rank_ic.get(f"hit_rate_rank_ic_{horizon}d_positive") or 0.0) > 0.55
    )
    full_shuffle = shuffle_report["shuffle_variants"]["full_daily_rank_shuffle"]
    shuffle_pass = (
        (full_shuffle.get("p_value_return") or 1.0) <= 0.05
        and (full_shuffle.get("percentile_rank_return") or 0.0) >= 0.95
        and (full_shuffle.get("p_value_sharpe") or 1.0) <= 0.05
        and (full_shuffle.get("percentile_rank_sharpe") or 0.0) >= 0.95
    )
    candidate_signal = monotonic_passes >= 2 and final_score_passes >= 2 and rank_ic_passes >= 2
    deployable_signal = selected_vs_non["verdict"] == "PASS" and shuffle_pass and topk_report["alpha_decay_pattern"] != "NONE"

    warnings = list(bucket_summary.get("sample_warnings") or [])
    if not shuffle_pass:
        warnings.append("Current selected set does not beat full daily rank shuffle at the required significance threshold.")
    if topk_report["fragility_warning"]:
        warnings.append("Top-K sensitivity shows fragility outside the smallest rank cutoffs.")
    if selected_vs_non["verdict"] != "PASS":
        warnings.append("Actual selected trades do not cleanly dominate non-selected candidates across horizons.")
    if rank_ic.get("effective_dates_used", 0) < 100:
        warnings.append("Daily Rank IC effective-date sample is limited.")

    status = "PASS" if candidate_signal and deployable_signal and not warnings else "WARNING" if candidate_signal else "FAIL"
    verdict = {
        "phase": "Phase 7.5 Ranking Causality Audit",
        "status": status,
        "final_answers": {
            "ranking_has_predictive_value": "YES" if candidate_signal else "NO",
            "top_ranked_candidates_outperform_bottom": "YES" if monotonic_passes >= 2 else "NO",
            "current_rank_beats_random_rank": "YES" if shuffle_pass else "NO",
            "ranking_effect_survives_topk_sensitivity": "YES" if topk_report["alpha_decay_pattern"] != "NONE" and not topk_report["fragility_warning"] else "NO",
            "score_decay_is_monotonic": "YES" if final_score_passes >= 2 else "NO",
            "selected_trades_beat_nonselected_candidates": "YES" if selected_vs_non["verdict"] == "PASS" else "NO",
            "ranking_alpha_is_deployable": "YES" if deployable_signal else "NO",
        },
        "extra_answers": {
            "ranking_has_cross_sectional_signal": "YES" if candidate_signal else "NO",
            "ranking_signal_survives_execution_layer": "YES" if deployable_signal else "NO",
        },
        "key_metrics": {
            "bucket_top_bottom_spread_5d": bucket_summary["top_vs_bottom_spread"]["future_5d_alpha"],
            "bucket_top_bottom_spread_10d": bucket_summary["top_vs_bottom_spread"]["future_10d_alpha"],
            "bucket_top_bottom_spread_20d": bucket_summary["top_vs_bottom_spread"]["future_20d_alpha"],
            "shuffle_p_value_return": full_shuffle.get("p_value_return"),
            "shuffle_percentile_return": full_shuffle.get("percentile_rank_return"),
            "mean_rank_ic_5d": rank_ic.get("mean_rank_ic_5d"),
            "mean_rank_ic_10d": rank_ic.get("mean_rank_ic_10d"),
            "mean_rank_ic_20d": rank_ic.get("mean_rank_ic_20d"),
        },
        "warnings": warnings,
        "files_generated": [],
    }
    return verdict


def build_report(payload: dict[str, Any]) -> str:
    verdict = payload["ranking_causality_verdict"]
    lines = [
        "# Phase 7.5 - Ranking Causality Audit",
        "",
        "## Objective",
        "- Audit whether the ranking order itself contains predictive information.",
        "- Separate cross-sectional ranking signal from deployable execution signal.",
        "",
        "## Methodology",
        "- Built a frozen candidate-level ranking panel from the existing 24m replay artifact.",
        "- Derived forward labels point-in-time safely for audit outputs only.",
        "- Tested bucket spread, score decay, rank IC, selected-vs-nonselected, random shuffle, and Top-K sensitivity.",
        "",
        "## Key Findings",
        f"- Status: {verdict['status']}",
        f"- Cross-sectional signal: {verdict['extra_answers']['ranking_has_cross_sectional_signal']}",
        f"- Execution-layer survival: {verdict['extra_answers']['ranking_signal_survives_execution_layer']}",
        f"- Full-shuffle p-value (return): {verdict['key_metrics']['shuffle_p_value_return']}",
        f"- Mean Rank IC 20d: {verdict['key_metrics']['mean_rank_ic_20d']}",
        "",
        "## Final Questions",
        f"### Q1: Ranking 是否具有预测价值？ {verdict['final_answers']['ranking_has_predictive_value']}",
        f"### Q2: Top-ranked candidates 是否显著优于 bottom-ranked candidates？ {verdict['final_answers']['top_ranked_candidates_outperform_bottom']}",
        f"### Q3: Current ranking 是否显著优于 random ranking？ {verdict['final_answers']['current_rank_beats_random_rank']}",
        f"### Q4: Ranking effect 是否通过 Top-K sensitivity？ {verdict['final_answers']['ranking_effect_survives_topk_sensitivity']}",
        f"### Q5: Final score 是否呈现 score-decay alpha curve？ {verdict['final_answers']['score_decay_is_monotonic']}",
        f"### Q6: Selected trades 是否优于 non-selected candidates？ {verdict['final_answers']['selected_trades_beat_nonselected_candidates']}",
        f"### Q7: Ranking alpha 是否可以进入下一阶段 Regime Audit？ {verdict['final_answers']['ranking_alpha_is_deployable']}",
    ]
    if verdict["warnings"]:
        lines.extend(["", "## Warnings"])
        lines.extend([f"- {item}" for item in verdict["warnings"]])
    return "\n".join(lines) + "\n"


def main() -> None:
    dataset = load_candidate_panel()
    rows = dataset["rows"]
    config = dataset["config"]

    write_candidate_panel_csv(rows)

    snapshot = build_ranking_snapshot(config, rows)
    OUT_SNAPSHOT.write_text(json.dumps(snapshot, indent=2) + "\n")

    bucket_rows, bucket_summary = ranking_bucket_audit(rows)
    _write_csv(OUT_BUCKET_CSV, bucket_rows)
    _write_csv(OUT_BUCKET_DAILY, bucket_rows)
    OUT_BUCKET_SUMMARY.write_text(json.dumps(bucket_summary, indent=2) + "\n")

    shuffle_report, shuffle_trials = ranking_shuffle_benchmark(rows)
    OUT_SHUFFLE_JSON.write_text(json.dumps(shuffle_report, indent=2) + "\n")
    _write_csv(OUT_SHUFFLE_TRIALS, shuffle_trials)

    topk_report = topk_sensitivity_report(rows)
    OUT_TOPK.write_text(json.dumps(topk_report, indent=2) + "\n")

    score_curve_rows, score_curve_report = score_decay_curve(rows)
    _write_csv(OUT_SCORE_CURVE_CSV, score_curve_rows)
    OUT_SCORE_CURVE_JSON.write_text(json.dumps(score_curve_report, indent=2) + "\n")

    daily_rank_ic_rows, rank_ic = rank_ic_summary(rows)
    _write_csv(OUT_DAILY_RANK_IC, daily_rank_ic_rows)
    OUT_RANK_IC_SUMMARY.write_text(json.dumps(rank_ic, indent=2) + "\n")

    selected_vs_non = selected_vs_nonselected_report(rows)
    OUT_SELECTED_VS_NON.write_text(json.dumps(selected_vs_non, indent=2) + "\n")

    verdict = ranking_causality_verdict(
        bucket_summary=bucket_summary,
        shuffle_report=shuffle_report,
        topk_report=topk_report,
        score_curve_report=score_curve_report,
        rank_ic=rank_ic,
        selected_vs_non=selected_vs_non,
    )
    verdict["files_generated"] = [
        str(OUT_PANEL),
        str(OUT_SNAPSHOT),
        str(OUT_BUCKET_CSV),
        str(OUT_BUCKET_DAILY),
        str(OUT_BUCKET_SUMMARY),
        str(OUT_SHUFFLE_JSON),
        str(OUT_SHUFFLE_TRIALS),
        str(OUT_TOPK),
        str(OUT_SCORE_CURVE_CSV),
        str(OUT_SCORE_CURVE_JSON),
        str(OUT_DAILY_RANK_IC),
        str(OUT_RANK_IC_SUMMARY),
        str(OUT_SELECTED_VS_NON),
        str(OUT_VERDICT),
        str(OUT_AUDIT_JSON),
        str(OUT_AUDIT_MD),
    ]
    OUT_VERDICT.write_text(json.dumps(verdict, indent=2) + "\n")

    payload = {
        "ranking_snapshot": snapshot,
        "ranking_bucket_summary": bucket_summary,
        "ranking_shuffle_benchmark": shuffle_report,
        "topk_sensitivity_report": topk_report,
        "score_decay_curve_report": score_curve_report,
        "rank_ic_summary": rank_ic,
        "selected_vs_nonselected_report": selected_vs_non,
        "ranking_causality_verdict": verdict,
    }
    OUT_AUDIT_JSON.write_text(json.dumps(payload, indent=2) + "\n")
    OUT_AUDIT_MD.write_text(build_report(payload))

    for path in (
        OUT_PANEL,
        OUT_SNAPSHOT,
        OUT_BUCKET_CSV,
        OUT_BUCKET_DAILY,
        OUT_BUCKET_SUMMARY,
        OUT_SHUFFLE_JSON,
        OUT_SHUFFLE_TRIALS,
        OUT_TOPK,
        OUT_SCORE_CURVE_CSV,
        OUT_SCORE_CURVE_JSON,
        OUT_DAILY_RANK_IC,
        OUT_RANK_IC_SUMMARY,
        OUT_SELECTED_VS_NON,
        OUT_VERDICT,
        OUT_AUDIT_JSON,
        OUT_AUDIT_MD,
    ):
        print(f"Wrote {path}")


if __name__ == "__main__":
    main()
