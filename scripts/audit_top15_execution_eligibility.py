#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
SCRIPTS = ROOT / "scripts"
for path in (str(SRC), str(SCRIPTS)):
    if path not in sys.path:
        sys.path.insert(0, path)

from mypeice.agents.investment.engine_attribution_framework import load_json  # noqa: E402
from mypeice.agents.investment.prices import PriceService  # noqa: E402
from phase9_drawdown_attribution import build_phase9_replay_rows  # noqa: E402


DEFAULT_REPLAY = ROOT / "runtime" / "full_backtest_core48_pit_20260610" / "full_agent_replay_2018_2026.json"
DEFAULT_SELECTOR_DIR = (
    ROOT
    / "runtime"
    / "shadow_live"
    / "phase13_top15_candidate_window_backfill_20260501_20260612"
    / "daily_selector_artifacts"
)
DEFAULT_OUT_DIR = ROOT / "runtime" / "shadow_live" / "top15_execution_eligibility_audit"
MIN_LIQUIDITY = 45.0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Audit active top15+3D candidates blocked before execution eligibility without changing selector or gates."
    )
    parser.add_argument("--selector-dir", default=str(DEFAULT_SELECTOR_DIR))
    parser.add_argument("--replay-report", default=str(DEFAULT_REPLAY))
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--start-date", default="2026-05-01")
    parser.add_argument("--end-date", default="2026-06-12")
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--no-price-fetch", action="store_true")
    args = parser.parse_args()

    replay = load_json(Path(args.replay_report))
    price_provider = None if args.no_price_fetch else PriceService(history_timeout_seconds=12.0)
    replay_rows = build_phase9_replay_rows(replay, price_provider=price_provider, benchmark=args.benchmark)
    report = write_audit(
        selector_dir=Path(args.selector_dir),
        out_dir=Path(args.out_dir),
        replay_rows=replay_rows,
        start_date=args.start_date,
        end_date=args.end_date,
        source={
            "selector_dir": str(Path(args.selector_dir)),
            "replay_report": str(Path(args.replay_report)),
            "benchmark": args.benchmark,
            "price_fetch": not args.no_price_fetch,
        },
    )
    print(json.dumps({"out_dir": str(Path(args.out_dir).resolve()), "verdict": report["verdict"], "summary": report["summary"]}, indent=2))
    return 0


def write_audit(
    *,
    selector_dir: Path,
    out_dir: Path,
    replay_rows: list[dict[str, Any]],
    start_date: str | None = None,
    end_date: str | None = None,
    source: dict[str, Any] | None = None,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    labels = _label_map(replay_rows)
    active_rows: list[dict[str, Any]] = []
    blocked_rows: list[dict[str, Any]] = []
    eligible_rows: list[dict[str, Any]] = []

    for day, row in _iter_selector_rows(selector_dir):
        if start_date and day < start_date:
            continue
        if end_date and day > end_date:
            continue
        if not row.get("daily_selected"):
            continue
        annotated = _annotate_row(day, row, labels)
        active_rows.append(annotated)
        if _execution_eligible(row):
            eligible_rows.append(annotated)
        else:
            blocked_rows.append(annotated)

    report = {
        "artifact": "top15_execution_eligibility_audit",
        "verdict": _verdict(blocked_rows),
        "source": source or {"selector_dir": str(selector_dir)},
        "window": {"start_date": start_date, "end_date": end_date},
        "guardrails": {
            "audit_only": True,
            "selector_frozen": "phase12e_topn_candidate_window",
            "no_rule_change": True,
            "no_ticker_specific_rules": True,
            "no_live_orders": True,
        },
        "summary": _summary(active_rows, eligible_rows, blocked_rows),
        "blocker_counts": dict(Counter(row["blocker"] for row in blocked_rows)),
        "blocker_stats": _group_stats(blocked_rows, "blocker"),
        "rank_bucket_stats": _group_stats(blocked_rows, "rank_bucket"),
        "state_stats": _group_stats(blocked_rows, "short_horizon_state"),
        "top_blocked_positive_rows": sorted(
            [row for row in blocked_rows if _num(row.get("forward_3d")) > 0],
            key=lambda row: _num(row.get("forward_3d")),
            reverse=True,
        )[:25],
        "blocked_rows": blocked_rows,
    }
    _write_csv(out_dir / "blocked_active_candidates.csv", blocked_rows)
    _write_csv(out_dir / "active_candidate_rows.csv", active_rows)
    (out_dir / "top15_execution_eligibility_audit.json").write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    (out_dir / "top15_execution_eligibility_audit.md").write_text(_markdown(report), encoding="utf-8")
    return report


def _iter_selector_rows(selector_dir: Path) -> list[tuple[str, dict[str, Any]]]:
    rows: list[tuple[str, dict[str, Any]]] = []
    for path in sorted(selector_dir.glob("daily_selector_*.json")):
        if path.name == "daily_selector_latest.json":
            continue
        payload = _read_json(path)
        day = str(payload.get("as_of") or _day_from_name(path.name))
        for row in payload.get("rows") or []:
            if isinstance(row, dict) and row.get("ticker"):
                rows.append((day, row))
    return rows


def _annotate_row(day: str, row: dict[str, Any], labels: dict[tuple[str, str], dict[str, Any]]) -> dict[str, Any]:
    ticker = str(row.get("ticker") or "").upper()
    label = labels.get((day, ticker), {})
    blocker = _blocker(row)
    return {
        "date": day,
        "ticker": ticker,
        "rank": row.get("rank"),
        "rank_bucket": _rank_bucket(row.get("rank")),
        "blocker": blocker,
        "daily_selected": bool(row.get("daily_selected")),
        "initial_probe_eligible": bool(row.get("initial_probe_eligible")),
        "signal_state": row.get("signal_state"),
        "short_horizon_state": row.get("short_horizon_state"),
        "short_horizon_score": row.get("short_horizon_score"),
        "entry_price": row.get("entry_price"),
        "stop_price": row.get("stop_price"),
        "liquidity_score": row.get("liquidity_score"),
        "risk_bucket": row.get("risk_bucket"),
        "universe_tier": row.get("universe_tier"),
        "initial_probe_block_reason": row.get("initial_probe_block_reason"),
        "mapping_block_reason": row.get("mapping_block_reason"),
        "forward_3d": label.get("forward_3d"),
        "mae": label.get("mae"),
        "mfe": label.get("mfe"),
        "has_forward_label": label.get("forward_3d") is not None and label.get("mae") is not None,
    }


def _blocker(row: dict[str, Any]) -> str:
    if row.get("entry_price") is None or row.get("stop_price") is None:
        return "missing_entry_or_stop"
    if _num(row.get("liquidity_score")) < MIN_LIQUIDITY:
        return "liquidity_below_min"
    if str(row.get("short_horizon_state") or "") != "ACTIONABLE_SMALL_TRADE":
        return "non_actionable_short_horizon_state"
    if str(row.get("signal_state") or "") != "ACTIONABLE_SMALL_TRADE":
        return "non_actionable_signal_state"
    return "other_execution_block"


def _execution_eligible(row: dict[str, Any]) -> bool:
    if bool(row.get("initial_probe_eligible")):
        return True
    if str(row.get("execution_tier") or "").lower() == "initial_probe":
        return True
    return str(row.get("signal_state") or "") == "ACTIONABLE_SMALL_TRADE"


def _summary(active_rows: list[dict[str, Any]], eligible_rows: list[dict[str, Any]], blocked_rows: list[dict[str, Any]]) -> dict[str, Any]:
    labelled_blocked = [row for row in blocked_rows if row.get("has_forward_label")]
    return {
        "active_candidate_rows": len(active_rows),
        "execution_eligible_rows": len(eligible_rows),
        "blocked_active_rows": len(blocked_rows),
        "blocked_forward_label_rows": len(labelled_blocked),
        "blocked_hit_rate": _hit_rate(labelled_blocked),
        "blocked_avg_forward_3d": _mean([_num(row.get("forward_3d")) for row in labelled_blocked]),
        "blocked_avg_mae": _mean([_num(row.get("mae")) for row in labelled_blocked]),
    }


def _group_stats(rows: list[dict[str, Any]], field: str) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[str(row.get(field) or "unknown")].append(row)
    out: dict[str, dict[str, Any]] = {}
    for key, members in sorted(groups.items()):
        labelled = [row for row in members if row.get("has_forward_label")]
        out[key] = {
            "count": len(members),
            "forward_label_count": len(labelled),
            "hit_rate": _hit_rate(labelled),
            "avg_forward_3d": _mean([_num(row.get("forward_3d")) for row in labelled]),
            "avg_mae": _mean([_num(row.get("mae")) for row in labelled]),
        }
    return out


def _verdict(blocked_rows: list[dict[str, Any]]) -> str:
    labelled = [row for row in blocked_rows if row.get("has_forward_label")]
    if len(labelled) < 30:
        return "SAMPLE_LIMITED_AUDIT_ONLY"
    hit_rate = _hit_rate(labelled) or 0.0
    avg = _mean([_num(row.get("forward_3d")) for row in labelled]) or 0.0
    if hit_rate > 0.55 and avg > 0.0:
        return "POTENTIAL_GATE_TOO_STRICT_NEEDS_OOS"
    return "NO_RELAXATION_SIGNAL"


def _label_map(rows: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        day = str(row.get("date") or row.get("as_of") or "")
        if ticker and day:
            out[(day, ticker)] = row
    return out


def _rank_bucket(rank: Any) -> str:
    value = int(_num(rank))
    if value <= 5:
        return "rank_1_5"
    if value <= 15:
        return "rank_6_15"
    if value <= 30:
        return "rank_16_30"
    return "rank_31_plus"


def _markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        "# Top15 Execution Eligibility Audit",
        "",
        f"Verdict: `{report['verdict']}`",
        "",
        "## Summary",
        "",
        f"- Active candidate rows: `{summary['active_candidate_rows']}`",
        f"- Execution-eligible rows: `{summary['execution_eligible_rows']}`",
        f"- Blocked active rows: `{summary['blocked_active_rows']}`",
        f"- Blocked rows with forward labels: `{summary['blocked_forward_label_rows']}`",
        f"- Blocked hit rate: `{summary['blocked_hit_rate']}`",
        f"- Blocked avg forward_3d: `{summary['blocked_avg_forward_3d']}`",
        f"- Blocked avg MAE: `{summary['blocked_avg_mae']}`",
        "",
        "## Blockers",
        "",
        "| blocker | count | labels | hit rate | avg forward_3d | avg MAE |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for blocker, stats in report["blocker_stats"].items():
        lines.append(
            f"| {blocker} | {stats['count']} | {stats['forward_label_count']} | "
            f"{stats['hit_rate']} | {stats['avg_forward_3d']} | {stats['avg_mae']} |"
        )
    lines.extend(["", "## Rank Buckets", "", "| rank bucket | count | labels | hit rate | avg forward_3d | avg MAE |", "|---|---:|---:|---:|---:|---:|"])
    for bucket, stats in report["rank_bucket_stats"].items():
        lines.append(
            f"| {bucket} | {stats['count']} | {stats['forward_label_count']} | "
            f"{stats['hit_rate']} | {stats['avg_forward_3d']} | {stats['avg_mae']} |"
        )
    lines.extend(["", "## Top Blocked Positive Rows", "", "| date | ticker | rank | state | forward_3d | MAE | blocker |", "|---|---|---:|---|---:|---:|---|"])
    for row in report["top_blocked_positive_rows"][:20]:
        lines.append(
            f"| {row.get('date')} | {row.get('ticker')} | {row.get('rank')} | {row.get('short_horizon_state')} | "
            f"{row.get('forward_3d')} | {row.get('mae')} | {row.get('blocker')} |"
        )
    lines.extend(
        [
            "",
            "This is audit-only. It does not recommend opening WATCH candidates without out-of-sample validation.",
        ]
    )
    return "\n".join(lines) + "\n"


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fieldnames = sorted({key for row in rows for key in row})
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _day_from_name(name: str) -> str:
    return name.removeprefix("daily_selector_").removesuffix(".json")


def _num(value: Any) -> float:
    try:
        if value is None:
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def _hit_rate(rows: list[dict[str, Any]]) -> float | None:
    if not rows:
        return None
    return round(sum(1 for row in rows if _num(row.get("forward_3d")) > 0.0) / len(rows), 6)


if __name__ == "__main__":
    raise SystemExit(main())
