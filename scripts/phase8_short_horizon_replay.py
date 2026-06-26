#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
for path in (str(_SRC), str(_ROOT / "scripts")):
    if path not in sys.path:
        sys.path.insert(0, path)

from mypeice.agents.investment.engine_attribution_framework import (  # noqa: E402
    build_candidate_rows_from_replay,
    load_json,
)
from mypeice.agents.investment.opportunity_tier import resolve_opportunity_tier  # noqa: E402
from mypeice.agents.investment.prices import PriceService  # noqa: E402

PHASE8_STATES = ["IGNORE", "WATCH", "TRADE_CANDIDATE", "ACTIONABLE_SMALL_TRADE"]
STATE_BUCKETS = PHASE8_STATES + ["ADD_ALLOWED"]
TRADE_STATES = {"TRADE_CANDIDATE", "ACTIONABLE_SMALL_TRADE"}
OUT_REPORT = "phase8_short_horizon_replay_report.json"
OUT_SUMMARY = "phase8_short_horizon_replay_summary.md"
OUT_STATE_CSV = "phase8_state_bucket_results.csv"
OUT_TOPN_CSV = "phase8_topn_results.csv"
OUT_FOLLOW_CSV = "phase8_followthrough_results.csv"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Phase 8 short-horizon replay audit.")
    parser.add_argument("--replay-report", default=str(_ROOT / "full_agent_replay_24m.json"))
    parser.add_argument("--out-dir", default=str(_ROOT))
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--no-price-fetch", action="store_true")
    parser.add_argument("--min-labeled-rows", type=int, default=30)
    args = parser.parse_args()

    replay_path = Path(args.replay_report).expanduser().resolve()
    out_dir = Path(args.out_dir).expanduser().resolve()
    replay = load_json(replay_path)
    price_provider = None if args.no_price_fetch else PriceService(history_timeout_seconds=12.0)
    rows = build_phase8_replay_rows(replay, price_provider=price_provider, benchmark=args.benchmark)
    report = write_phase8_short_horizon_replay_outputs(
        rows,
        out_dir=out_dir,
        min_labeled_rows=args.min_labeled_rows,
    )
    report["source"] = {
        "source_replay_report": str(replay_path),
        "benchmark": args.benchmark,
        "price_fetch": not args.no_price_fetch,
        "production_outputs_modified": False,
        "audit_only": True,
    }
    (out_dir / OUT_REPORT).write_text(json.dumps(report, indent=2))
    print(f"Wrote {out_dir / OUT_REPORT}")
    print(f"Wrote {out_dir / OUT_SUMMARY}")


def build_phase8_replay_rows(
    replay: dict[str, Any],
    *,
    price_provider: Any | None,
    benchmark: str = "QQQ",
) -> list[dict[str, Any]]:
    candidate_rows = build_candidate_rows_from_replay(
        replay,
        price_provider=price_provider,
        benchmark=benchmark,
    )
    source_by_key = {
        (str(row.get("date") or ""), str(row.get("ticker") or "").upper()): row
        for row in replay.get("scorecard_rows") or []
    }
    price_cache = _PathMetricCache(price_provider, replay)
    rows: list[dict[str, Any]] = []
    for candidate in candidate_rows:
        key = (str(candidate.get("date") or ""), str(candidate.get("ticker") or "").upper())
        source = source_by_key.get(key, {})
        tier_payload = _phase8_tier_payload(source, candidate)
        path = price_cache.path_metrics(key[1], key[0], 3)
        row = {
            **candidate,
            "short_horizon_state": tier_payload.get("short_horizon_state"),
            "short_horizon_score": tier_payload.get("short_horizon_score"),
            "selection_score_v2": tier_payload.get("selection_score_v2"),
            "short_horizon_components": tier_payload.get("short_horizon_components"),
            "selection_score_v2_components": tier_payload.get("selection_score_v2_components"),
            "short_horizon_blocked_by_adverse_context": tier_payload.get(
                "short_horizon_blocked_by_adverse_context"
            ),
            "small_trade_upgrade_state": tier_payload.get("small_trade_upgrade_state"),
            "event_catalyst_role": tier_payload.get("event_catalyst_role"),
            "opportunity_tier": tier_payload.get("opportunity_tier"),
            "opportunity_mode": tier_payload.get("opportunity_mode"),
            "mae": path.get("mae"),
            "mfe": path.get("mfe"),
            "stop_hit": path.get("stop_hit"),
        }
        rows.append(row)
    return rows


def build_phase8_short_horizon_replay_audit(
    rows: list[dict[str, Any]],
    *,
    min_labeled_rows: int = 30,
) -> dict[str, Any]:
    labeled_rows = [row for row in rows if row.get("forward_3d") is not None]
    state_bucket = _state_bucket_results(labeled_rows)
    topn = _topn_results(labeled_rows)
    small_risk = _small_trade_risk(labeled_rows, state_bucket)
    follow = _followthrough_results(labeled_rows)
    context = _context_block_sanity(labeled_rows)
    state_order = _state_order_validation(state_bucket)
    daily_mode = _daily_mode_selection(topn)
    follow_verdict = _followthrough_verdict(
        follow.get("ADD_ALLOWED") or {},
        state_bucket.get("ACTIONABLE_SMALL_TRADE") or {},
    )
    verdict = _final_verdict(
        rows=rows,
        labeled_rows=labeled_rows,
        state_order=state_order,
        small_risk=small_risk,
        topn=topn,
        min_labeled_rows=min_labeled_rows,
    )
    return {
        "generated_from": "phase8_short_horizon_replay_audit",
        "input_row_count": len(rows),
        "labeled_row_count": len(labeled_rows),
        "coverage": {
            "forward_1d": sum(1 for row in rows if row.get("forward_1d") is not None),
            "forward_3d": sum(1 for row in rows if row.get("forward_3d") is not None),
            "mfe": sum(1 for row in rows if row.get("mfe") is not None),
            "mae": sum(1 for row in rows if row.get("mae") is not None),
        },
        "state_bucket_results": state_bucket,
        "state_order_validation": state_order,
        "topn_results": topn,
        "daily_mode_selection": daily_mode,
        "small_trade_risk": small_risk,
        "followthrough_results": follow,
        "followthrough_upgrade_verdict": follow_verdict,
        "followthrough_upgrade_interpretation": (
            "conditional_observation_only_not_same_day_size_permission"
        ),
        "context_block_sanity": context,
        "minimum_pass_line": {
            "actionable_3d_alpha_positive": _gt(
                state_bucket["ACTIONABLE_SMALL_TRADE"].get("forward_3d_alpha"),
                0.0,
            ),
            "actionable_not_worse_than_trade_candidate": _gte(
                state_bucket["ACTIONABLE_SMALL_TRADE"].get("forward_3d_alpha"),
                state_bucket["TRADE_CANDIDATE"].get("forward_3d_alpha"),
            ),
            "top1_or_top3_stable": bool(
                (topn["top1"].get("forward_3d_alpha") or 0.0) > 0.0
                or (topn["top3"].get("forward_3d_alpha") or 0.0) > 0.0
            ),
            "small_trade_tail_loss_controlled": bool(small_risk.get("tail_loss_controlled")),
        },
        "final_verdict": verdict,
    }


def write_phase8_short_horizon_replay_outputs(
    rows: list[dict[str, Any]],
    *,
    out_dir: str | Path,
    min_labeled_rows: int = 30,
) -> dict[str, Any]:
    output_dir = Path(out_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    report = build_phase8_short_horizon_replay_audit(rows, min_labeled_rows=min_labeled_rows)
    (output_dir / OUT_REPORT).write_text(json.dumps(report, indent=2))
    (output_dir / OUT_SUMMARY).write_text(_summary_markdown(report))
    _write_bucket_csv(output_dir / OUT_STATE_CSV, report["state_bucket_results"])
    _write_topn_csv(output_dir / OUT_TOPN_CSV, report["topn_results"])
    _write_bucket_csv(output_dir / OUT_FOLLOW_CSV, report["followthrough_results"])
    return report


def _state_bucket_results(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        state = str(row.get("short_horizon_state") or "IGNORE")
        grouped[state].append(row)
        if str(row.get("small_trade_upgrade_state") or "") == "ADD_ALLOWED":
            grouped["ADD_ALLOWED"].append(row)
    return {state: _metrics(grouped.get(state, [])) for state in STATE_BUCKETS}


def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    f1 = _values(rows, "forward_1d")
    f3 = _values(rows, "forward_3d")
    mae = _values(rows, "mae")
    mfe = _values(rows, "mfe")
    return {
        "count": len(rows),
        "forward_1d_alpha": _mean(f1),
        "forward_3d_alpha": _mean(f3),
        "hit_rate_1d": _hit_rate(f1),
        "hit_rate_3d": _hit_rate(f3),
        "mfe": _mean(mfe),
        "mae": _mean(mae),
        "tail_loss_p10": _percentile(mae or f3, 0.10),
        "stop_hit_rate": _hit_rate([1.0 if bool(row.get("stop_hit")) else 0.0 for row in rows]),
        "max_consecutive_loss_proxy": _max_consecutive_losses(rows),
    }


def _topn_results(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    eligible = [row for row in rows if row.get("short_horizon_state") in TRADE_STATES]
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in eligible:
        by_date[str(row.get("date") or "")].append(row)
    result: dict[str, dict[str, Any]] = {}
    for n in (1, 3, 5):
        selected: list[dict[str, Any]] = []
        for day_rows in by_date.values():
            ranked = sorted(day_rows, key=_rank_key)
            selected.extend(ranked[:n])
        payload = _metrics(selected)
        dates = {str(row.get("date") or "") for row in selected}
        payload["turnover_proxy"] = round(len(selected) / len(dates), 6) if dates else None
        payload["selected_tickers"] = sorted({str(row.get("ticker") or "") for row in selected})
        result[f"top{n}"] = payload
    return result


def _small_trade_risk(
    rows: list[dict[str, Any]],
    state_bucket: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    actionable = [row for row in rows if row.get("short_horizon_state") == "ACTIONABLE_SMALL_TRADE"]
    metrics = _metrics(actionable)
    watch = state_bucket.get("WATCH") or {}
    metrics["mae_not_worse_than_watch"] = _gte(metrics.get("mae"), watch.get("mae"))
    metrics["tail_loss_controlled"] = bool(
        metrics.get("tail_loss_p10") is not None
        and float(metrics.get("tail_loss_p10") or 0.0) >= -0.05
    )
    return metrics


def _followthrough_results(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    grouped = {
        "ADD_ALLOWED": [
            row for row in rows if str(row.get("small_trade_upgrade_state") or "") == "ADD_ALLOWED"
        ],
        "ACTIONABLE_SMALL_TRADE_NO_ADD": [
            row
            for row in rows
            if row.get("short_horizon_state") == "ACTIONABLE_SMALL_TRADE"
            and str(row.get("small_trade_upgrade_state") or "") != "ADD_ALLOWED"
        ],
    }
    return {name: _metrics(group_rows) for name, group_rows in grouped.items()}


def _context_block_sanity(rows: list[dict[str, Any]]) -> dict[str, Any]:
    blocked = [
        row for row in rows if bool(row.get("short_horizon_blocked_by_adverse_context"))
    ]
    unblocked_trade = [
        row
        for row in rows
        if not bool(row.get("short_horizon_blocked_by_adverse_context"))
        and row.get("short_horizon_state") in TRADE_STATES
    ]
    blocked_metrics = _metrics(blocked)
    unblocked_metrics = _metrics(unblocked_trade)
    return {
        "blocked_by_adverse_context": blocked_metrics,
        "if_not_blocked_counterfactual": unblocked_metrics,
        "blocked_rows_worse_than_unblocked": _lt(
            blocked_metrics.get("forward_3d_alpha"),
            unblocked_metrics.get("forward_3d_alpha"),
        ),
        "context_block_verdict": (
            "CONTEXT_BLOCK_SAMPLE_LIMITED"
            if not blocked
            else (
                "CONTEXT_BLOCK_SUPPORTED"
                if _lt(blocked_metrics.get("forward_3d_alpha"), unblocked_metrics.get("forward_3d_alpha"))
                else "CONTEXT_BLOCK_NOT_SUPPORTED"
            )
        ),
        "event_catalyst_promotion_allowed": False,
    }


def _state_order_validation(state_bucket: dict[str, dict[str, Any]]) -> dict[str, Any]:
    actionable = state_bucket["ACTIONABLE_SMALL_TRADE"]
    candidate = state_bucket["TRADE_CANDIDATE"]
    watch = state_bucket["WATCH"]
    checks = {
        "forward_3d_alpha": _gt(actionable.get("forward_3d_alpha"), candidate.get("forward_3d_alpha"))
        and _gt(candidate.get("forward_3d_alpha"), watch.get("forward_3d_alpha")),
        "hit_rate_3d": _gt(actionable.get("hit_rate_3d"), candidate.get("hit_rate_3d"))
        and _gt(candidate.get("hit_rate_3d"), watch.get("hit_rate_3d")),
        "mae": _gt(actionable.get("mae"), candidate.get("mae"))
        and _gt(candidate.get("mae"), watch.get("mae")),
    }
    passed = sum(1 for value in checks.values() if value)
    return {"checks": checks, "passed_metrics": passed, "pass": passed >= 2}


def _daily_mode_selection(topn: dict[str, dict[str, Any]]) -> dict[str, Any]:
    ranked = sorted(
        ((name, payload) for name, payload in topn.items()),
        key=lambda item: (
            _none_low(item[1].get("forward_3d_alpha")),
            _none_low(item[1].get("hit_rate_3d")),
            -1.0 * float(item[1].get("turnover_proxy") or 0.0),
        ),
        reverse=True,
    )
    return {
        "preferred_topn": ranked[0][0] if ranked else None,
        "basis": "highest 3D alpha, then hit rate, then lower turnover proxy",
    }


def _followthrough_verdict(add: dict[str, Any], actionable: dict[str, Any]) -> str:
    if not add.get("count"):
        return "ADD_ALLOWED_SAMPLE_LIMITED"
    stronger = (
        _gte(add.get("forward_3d_alpha"), actionable.get("forward_3d_alpha"))
        and _gte(add.get("hit_rate_3d"), actionable.get("hit_rate_3d"))
        and _gte(add.get("mae"), actionable.get("mae"))
    )
    return "ADD_ALLOWED_STRONGER" if stronger else "ADD_ALLOWED_OBSERVATION_ONLY"


def _final_verdict(
    *,
    rows: list[dict[str, Any]],
    labeled_rows: list[dict[str, Any]],
    state_order: dict[str, Any],
    small_risk: dict[str, Any],
    topn: dict[str, dict[str, Any]],
    min_labeled_rows: int,
) -> str:
    actionable_count = small_risk.get("count") or 0
    if len(labeled_rows) < min_labeled_rows or actionable_count < 3:
        return "PHASE8_SAMPLE_LIMITED"
    min_line = [
        (small_risk.get("forward_3d_alpha") or 0.0) > 0.0,
        bool(small_risk.get("tail_loss_controlled")),
        bool(
            (topn["top1"].get("forward_3d_alpha") or 0.0) > 0.0
            or (topn["top3"].get("forward_3d_alpha") or 0.0) > 0.0
        ),
    ]
    if state_order.get("pass") and all(min_line):
        return "PHASE8_SHORT_HORIZON_PASS"
    if sum(1 for value in min_line if value) >= 2:
        return "PHASE8_SHORT_HORIZON_PARTIAL"
    return "PHASE8_SHORT_HORIZON_FAIL"


def _phase8_tier_payload(source: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    values = source.get("active_factor_values") or {}
    price_features = source.get("price_features") or {}
    context = {
        "market_regime": source.get("market_regime") or "Neutral",
        "catalyst_present": bool((source.get("world_model_context") or {}).get("recent_events"))
        or _first_float(candidate.get("event_score"), values.get("event_quality"), 0.0) >= 55.0,
        "catalyst_score": _first_float(candidate.get("event_score"), values.get("event_quality"), 50.0),
        "event_ids": (source.get("world_model_context") or {}).get("recent_events") or [],
        "adverse_event": _adverse_event(source),
    }
    selection = {
        "adjusted_rs_score": candidate.get("rs_score"),
        "rs_score": candidate.get("rs_score"),
        "sector_flow_score": candidate.get("flow_score"),
        "momentum_score": values.get("momentum"),
        "relative_strength_score": values.get("relative_strength"),
        "flow_score": candidate.get("flow_score"),
        "momentum_3d_score": _first_float(values.get("momentum"), candidate.get("rs_score"), 50.0),
        "liquidity_score": values.get("liquidity"),
        "volatility_score": values.get("volatility_score") or values.get("volatility") or 50.0,
        "observed_1d_performance": candidate.get("forward_1d"),
        "trend_1w_pct": price_features.get("return_5d"),
        "trend_1m_pct": price_features.get("return_21d"),
        "return_5d": price_features.get("return_5d"),
        "return_21d": price_features.get("return_21d"),
    }
    return resolve_opportunity_tier(
        ticker=str(candidate.get("ticker") or ""),
        unified_score_output={
            "ranking_score": candidate.get("final_score") or candidate.get("rs_score"),
            "grade": source.get("grade"),
        },
        context_payload=context,
        selection_features=selection,
        risk_inputs={"risk_violation": False},
    )


def _adverse_event(source: dict[str, Any]) -> bool:
    context = source.get("world_model_context") or {}
    events = context.get("recent_events") or []
    for event in events[:5]:
        direction = str(event.get("direction") or "").lower()
        if direction in {"bearish", "negative", "adverse"}:
            return True
    return False


class _PathMetricCache:
    def __init__(self, price_provider: Any | None, replay: dict[str, Any]) -> None:
        self.price_provider = price_provider
        config = replay.get("config") or {}
        self.start_date = str(config.get("start_date") or "")
        self.end_date = str(config.get("end_date") or "")
        self._cache: dict[str, list[dict[str, Any]]] = {}

    def path_metrics(self, ticker: str, as_of: str, horizon: int) -> dict[str, Any]:
        if self.price_provider is None:
            return {"mfe": None, "mae": None, "stop_hit": None}
        rows = self._price_rows(ticker, as_of)
        idx = None
        for i, row in enumerate(rows):
            if str(row.get("date") or "") <= as_of:
                idx = i
        if idx is None or idx + 1 >= len(rows):
            return {"mfe": None, "mae": None, "stop_hit": None}
        start = _float_or_none(rows[idx].get("close"))
        if start is None or start == 0:
            return {"mfe": None, "mae": None, "stop_hit": None}
        future = rows[idx + 1 : idx + horizon + 1]
        highs = [_float_or_none(row.get("high")) for row in future]
        lows = [_float_or_none(row.get("low")) for row in future]
        highs = [float(value) for value in highs if value is not None]
        lows = [float(value) for value in lows if value is not None]
        mae = round(min(lows) / start - 1.0, 6) if lows else None
        mfe = round(max(highs) / start - 1.0, 6) if highs else None
        return {"mfe": mfe, "mae": mae, "stop_hit": mae is not None and mae <= -0.04}

    def _price_rows(self, ticker: str, as_of: str) -> list[dict[str, Any]]:
        ticker = str(ticker or "").upper()
        if ticker in self._cache:
            return self._cache[ticker]
        try:
            start_base = date.fromisoformat(self.start_date) if self.start_date else date.fromisoformat(as_of)
            end_base = date.fromisoformat(self.end_date) if self.end_date else date.fromisoformat(as_of)
            today = datetime.now(timezone.utc).date()
            start = (start_base - timedelta(days=5)).isoformat()
            end = min(end_base + timedelta(days=45), today).isoformat()
            rows = self.price_provider.get_price_range(ticker, start, end)
        except Exception:
            rows = []
        self._cache[ticker] = sorted(rows, key=lambda row: str(row.get("date") or ""))
        return self._cache[ticker]


def _summary_markdown(report: dict[str, Any]) -> str:
    buckets = report["state_bucket_results"]
    topn = report["topn_results"]
    return "\n".join(
        [
            "# Phase 8 Short-Horizon Replay Audit",
            "",
            f"Final verdict: `{report['final_verdict']}`",
            f"Input rows: {report['input_row_count']}",
            f"Labeled rows: {report['labeled_row_count']}",
            "",
            "## State Buckets",
            "| State | N | 1D alpha | 3D alpha | 1D hit | 3D hit | MFE | MAE | Tail p10 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
            *[_summary_row(name, buckets[name]) for name in STATE_BUCKETS],
            "",
            "## TopN",
            f"Preferred daily mode: `{report['daily_mode_selection']['preferred_topn']}`",
            "| TopN | N | 1D alpha | 3D alpha | 3D hit | MAE | Turnover proxy |",
            "|---|---:|---:|---:|---:|---:|---:|",
            *[_topn_summary_row(name, topn[name]) for name in ("top1", "top3", "top5")],
            "",
            "## Risk And Follow-Through",
            f"- Small trade 3D alpha: `{report['small_trade_risk'].get('forward_3d_alpha')}`",
            f"- Small trade tail loss p10: `{report['small_trade_risk'].get('tail_loss_p10')}`",
            f"- Follow-through verdict: `{report['followthrough_upgrade_verdict']}`",
            f"- Follow-through interpretation: `{report['followthrough_upgrade_interpretation']}`",
            f"- Context block worse than unblocked: `{report['context_block_sanity'].get('blocked_rows_worse_than_unblocked')}`",
            f"- Context block verdict: `{report['context_block_sanity'].get('context_block_verdict')}`",
        ]
    )


def _summary_row(name: str, row: dict[str, Any]) -> str:
    return (
        f"| {name} | {row.get('count')} | {_fmt(row.get('forward_1d_alpha'))} | "
        f"{_fmt(row.get('forward_3d_alpha'))} | {_fmt(row.get('hit_rate_1d'))} | "
        f"{_fmt(row.get('hit_rate_3d'))} | {_fmt(row.get('mfe'))} | "
        f"{_fmt(row.get('mae'))} | {_fmt(row.get('tail_loss_p10'))} |"
    )


def _topn_summary_row(name: str, row: dict[str, Any]) -> str:
    return (
        f"| {name} | {row.get('count')} | {_fmt(row.get('forward_1d_alpha'))} | "
        f"{_fmt(row.get('forward_3d_alpha'))} | {_fmt(row.get('hit_rate_3d'))} | "
        f"{_fmt(row.get('mae'))} | {_fmt(row.get('turnover_proxy'))} |"
    )


def _write_bucket_csv(path: Path, buckets: dict[str, dict[str, Any]]) -> None:
    rows = [{"bucket": name, **payload} for name, payload in buckets.items()]
    _write_csv(path, rows)


def _write_topn_csv(path: Path, topn: dict[str, dict[str, Any]]) -> None:
    rows = [{"bucket": name, **payload} for name, payload in topn.items()]
    _write_csv(path, rows)


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("")
        return
    fieldnames = sorted({key for row in rows for key in row if key != "selected_tickers"})
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: value for key, value in row.items() if key in fieldnames})


def _values(rows: list[dict[str, Any]], key: str) -> list[float]:
    values: list[float] = []
    for row in rows:
        parsed = _float_or_none(row.get(key))
        if parsed is not None:
            values.append(parsed)
    return values


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def _hit_rate(values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(1 for value in values if value > 0.0) / len(values), 6)


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = int((len(ordered) - 1) * percentile)
    return round(ordered[idx], 6)


def _max_consecutive_losses(rows: list[dict[str, Any]]) -> int:
    ordered = sorted(rows, key=lambda row: (str(row.get("date") or ""), str(row.get("ticker") or "")))
    worst = run = 0
    for row in ordered:
        value = _float_or_none(row.get("forward_3d"))
        if value is not None and value <= 0:
            run += 1
            worst = max(worst, run)
        else:
            run = 0
    return worst


def _rank_key(row: dict[str, Any]) -> tuple[float, float, int]:
    return (
        -1.0 * _first_float(row.get("selection_score_v2"), row.get("short_horizon_score"), 0.0),
        -1.0 * _first_float(row.get("final_score"), row.get("rs_score"), 0.0),
        int(row.get("final_rank") or 9999),
    )


def _gt(left: Any, right: Any) -> bool:
    lval = _float_or_none(left)
    rval = _float_or_none(right)
    return lval is not None and rval is not None and lval > rval


def _gte(left: Any, right: Any) -> bool:
    lval = _float_or_none(left)
    rval = _float_or_none(right)
    return lval is not None and rval is not None and lval >= rval


def _lt(left: Any, right: Any) -> bool:
    lval = _float_or_none(left)
    rval = _float_or_none(right)
    return lval is not None and rval is not None and lval < rval


def _none_low(value: Any) -> float:
    parsed = _float_or_none(value)
    return parsed if parsed is not None else float("-inf")


def _first_float(*values: Any) -> float:
    for value in values:
        parsed = _float_or_none(value)
        if parsed is not None:
            return parsed
    return 0.0


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None


def _fmt(value: Any) -> str:
    parsed = _float_or_none(value)
    if parsed is None:
        return ""
    return f"{parsed:.6f}"


if __name__ == "__main__":
    main()
