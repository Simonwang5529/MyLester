#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from mypeice.agents.investment.prices import PriceService

_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPLAY = _ROOT / "runtime" / "full_backtest_core48_pit_20260610" / "full_agent_replay_2018_2026.json"
DEFAULT_OUT_DIR = _ROOT / "runtime" / "probe_confirmed_year_audit"


def _safe_float(value: Any) -> float | None:
    try:
        if value in (None, ""):
            return None
        value = float(value)
        if math.isnan(value):
            return None
        return value
    except Exception:
        return None


def _pct(value: float | None) -> float | None:
    return None if value is None else round(value * 100.0, 2)


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 4) if values else None


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 4) if values else None


def _load_replay(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _row_as_of(row: dict[str, Any]) -> date | None:
    raw = row.get("date") or row.get("as_of")
    if not raw:
        return None
    try:
        return date.fromisoformat(str(raw)[:10])
    except Exception:
        return None


def _build_price_table(ps: PriceService, tickers: list[str], start: str, end: str) -> dict[str, dict[str, float]]:
    table: dict[str, dict[str, float]] = {}
    for ticker in tickers:
        try:
            rows = ps.get_price_range(ticker, start, end)
        except Exception:
            rows = []
        table[ticker] = {r["date"]: float(r["close"]) for r in rows if r.get("date") and r.get("close") is not None}
    return table


def _forward_price(dates: list[str], price_map: dict[str, float], as_of: str, n: int) -> float | None:
    if not dates:
        return None
    try:
        idx = dates.index(as_of)
    except ValueError:
        future = [d for d in dates if d >= as_of]
        if not future:
            return None
        idx = dates.index(future[0])
    target = idx + n
    if target >= len(dates):
        return None
    return price_map[dates[target]]


def _drawdown_after_entry(dates: list[str], price_map: dict[str, float], as_of: str, horizon: int) -> float | None:
    if not dates:
        return None
    try:
        idx = dates.index(as_of)
    except ValueError:
        future = [d for d in dates if d >= as_of]
        if not future:
            return None
        idx = dates.index(future[0])
    entry_price = price_map.get(dates[idx])
    if not entry_price:
        return None
    future_dates = dates[idx : min(len(dates), idx + horizon + 1)]
    lows = [price_map[d] for d in future_dates if d in price_map]
    if not lows:
        return None
    min_low = min(lows)
    return round((min_low / entry_price - 1.0) * 100.0, 2)


def _future_return(price_map: dict[str, float], dates: list[str], as_of: str, n: int) -> float | None:
    start = price_map.get(as_of)
    if start is None:
        future = [d for d in dates if d >= as_of]
        if not future:
            return None
        start = price_map.get(future[0])
        as_of = future[0]
    end_price = _forward_price(dates, price_map, as_of, n)
    if start is None or end_price is None:
        return None
    return round((end_price / start - 1.0) * 100.0, 2)


def _reason_counts(rows: list[dict[str, Any]], field_paths: list[tuple[str, str]]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for row in rows:
        for label, path in field_paths:
            cursor: Any = row
            for part in path.split("."):
                if not isinstance(cursor, dict):
                    cursor = None
                    break
                cursor = cursor.get(part)
            if cursor:
                if isinstance(cursor, list):
                    for item in cursor:
                        if item:
                            counts[f"{label}:{item}"] += 1
                else:
                    counts[f"{label}:{cursor}"] += 1
    return counts


def _row_bucket(row: dict[str, Any]) -> str | None:
    entry_state = str(row.get("entry_state") or "").upper()
    if entry_state in {"PROBE", "CONFIRMED"}:
        return entry_state
    if entry_state == "SCALE":
        return "CONFIRMED"
    return None


def _row_reason(row: dict[str, Any]) -> str:
    opp = row.get("opportunity_grade") if isinstance(row.get("opportunity_grade"), dict) else {}
    machine = row.get("entry_state_machine") if isinstance(row.get("entry_state_machine"), dict) else {}
    event_gate = row.get("event_gate") if isinstance(row.get("event_gate"), dict) else {}
    capital_flow = row.get("capital_flow") if isinstance(row.get("capital_flow"), dict) else {}
    reasons: list[str] = []
    if opp.get("why_not_higher"):
        reasons.append(f"why_not_higher={opp['why_not_higher']}")
    if machine.get("downgrade_reason"):
        reasons.append(f"downgrade_reason={machine['downgrade_reason']}")
    if event_gate.get("reason"):
        reasons.append(f"event_gate_reason={event_gate['reason']}")
    hard_blocks = event_gate.get("hard_blocks")
    if isinstance(hard_blocks, list) and hard_blocks:
        reasons.append(f"hard_blocks={','.join(str(x) for x in hard_blocks)}")
    if capital_flow.get("verdict"):
        reasons.append(f"capital_flow={capital_flow['verdict']}")
    if row.get("decision"):
        reasons.append(f"decision={row['decision']}")
    return " | ".join(reasons) if reasons else "unknown"


def run_audit(
    replay_path: Path,
    out_dir: Path,
    *,
    lookback_days: int = 365,
    forward_horizons: tuple[int, ...] = (1, 3, 5, 20),
) -> dict[str, Any]:
    replay = _load_replay(replay_path)
    rows = replay.get("scorecard_rows", [])
    if not rows:
        raise RuntimeError(f"No scorecard_rows in {replay_path}")
    as_of_dates = [d for d in (_row_as_of(r) for r in rows) if d is not None]
    if not as_of_dates:
        raise RuntimeError("No valid dates in replay rows")
    end_date = max(as_of_dates)
    start_date = end_date - timedelta(days=lookback_days)
    filtered = [r for r in rows if (d := _row_as_of(r)) is not None and start_date <= d <= end_date]
    tickers = sorted({str(r.get("ticker") or "").upper() for r in filtered if r.get("ticker")})
    if not tickers:
        raise RuntimeError("No tickers in filtered rows")

    price_start = start_date.isoformat()
    price_end = min(end_date + timedelta(days=30), date.today() - timedelta(days=1)).isoformat()
    ps = PriceService(cache_ttl_seconds=86_400)
    price_table = _build_price_table(ps, tickers, price_start, price_end)

    by_bucket: dict[str, list[dict[str, Any]]] = defaultdict(list)
    actionable_blocked: list[dict[str, Any]] = []
    for row in filtered:
        bucket = _row_bucket(row)
        if bucket:
            by_bucket[bucket].append(row)
        if str(row.get("entry_state") or "").upper() in {"PROBE", "CONFIRMED"} and str(row.get("decision") or "").lower() == "watch":
            actionable_blocked.append(row)

    def summarize(bucket_rows: list[dict[str, Any]]) -> dict[str, Any]:
        future_returns: dict[str, list[float]] = {f"tplus_{n}d": [] for n in forward_horizons}
        drawdowns_20d: list[float] = []
        max_advances_20d: list[float] = []
        rows_out: list[dict[str, Any]] = []
        for row in bucket_rows:
            ticker = str(row.get("ticker") or "").upper()
            as_of = str(row.get("date") or "")[:10]
            pm = price_table.get(ticker, {})
            dates = sorted(pm.keys())
            if not dates:
                continue
            entry = pm.get(as_of) or next((pm[d] for d in dates if d >= as_of), None)
            if entry is None:
                continue
            row_out = {
                "date": as_of,
                "ticker": ticker,
                "entry_state": row.get("entry_state"),
                "decision": row.get("decision"),
                "grade": row.get("grade"),
                "score": row.get("score"),
                "ranking_score": row.get("ranking_score"),
                "flow_gate": row.get("flow_gate"),
                "event_gate": row.get("event_gate") if isinstance(row.get("event_gate"), str) else (row.get("event_gate") or {}).get("gate"),
                "reason": _row_reason(row),
            }
            for n in forward_horizons:
                ret = _future_return(pm, dates, as_of, n)
                if ret is not None:
                    future_returns[f"tplus_{n}d"].append(ret)
                    row_out[f"future_{n}d_return_pct"] = ret
            dd = _drawdown_after_entry(dates, pm, as_of, 20)
            if dd is not None:
                drawdowns_20d.append(dd)
                row_out["max_drawdown_20d_pct"] = dd
            if entry is not None:
                future_window = [pm[d] for d in dates if d >= as_of][:21]
                if future_window:
                    max_advances_20d.append(round((max(future_window) / entry - 1.0) * 100.0, 2))
            rows_out.append(row_out)
        return {
            "count": len(rows_out),
            "win_rate_tplus_1d": round(sum(1 for x in future_returns["tplus_1d"] if x > 0) / len(future_returns["tplus_1d"]) * 100.0, 1) if future_returns["tplus_1d"] else None,
            "win_rate_tplus_3d": round(sum(1 for x in future_returns["tplus_3d"] if x > 0) / len(future_returns["tplus_3d"]) * 100.0, 1) if future_returns["tplus_3d"] else None,
            "win_rate_tplus_5d": round(sum(1 for x in future_returns["tplus_5d"] if x > 0) / len(future_returns["tplus_5d"]) * 100.0, 1) if future_returns["tplus_5d"] else None,
            "avg_return_tplus_1d_pct": _mean(future_returns["tplus_1d"]),
            "avg_return_tplus_3d_pct": _mean(future_returns["tplus_3d"]),
            "avg_return_tplus_5d_pct": _mean(future_returns["tplus_5d"]),
            "median_return_tplus_1d_pct": _median(future_returns["tplus_1d"]),
            "median_return_tplus_3d_pct": _median(future_returns["tplus_3d"]),
            "median_return_tplus_5d_pct": _median(future_returns["tplus_5d"]),
            "avg_max_drawdown_20d_pct": _mean(drawdowns_20d),
            "median_max_drawdown_20d_pct": _median(drawdowns_20d),
            "avg_max_runup_20d_pct": _mean(max_advances_20d),
            "median_max_runup_20d_pct": _median(max_advances_20d),
            "rows": rows_out,
        }

    probe_rows = by_bucket.get("PROBE", [])
    confirmed_rows = by_bucket.get("CONFIRMED", [])
    actionable_blocked_rows = actionable_blocked
    probe_reasons = _reason_counts(probe_rows, [
        ("why_not_higher", "opportunity_grade.why_not_higher"),
        ("downgrade_reason", "entry_state_machine.downgrade_reason"),
        ("event_gate_reason", "event_gate.reason"),
    ])
    blocked_reasons = Counter(_row_reason(row) for row in actionable_blocked_rows)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "replay_source": str(replay_path),
        "lookback_days": lookback_days,
        "window": {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
        },
        "bucket_summary": {
            "probe": summarize(probe_rows),
            "confirmed": summarize(confirmed_rows),
            "blocked_non_actionable": {
                "count": len(actionable_blocked_rows),
                "top_reasons": blocked_reasons.most_common(30),
            },
        },
        "probe_reasons": probe_reasons.most_common(50),
        "probe_to_confirmed_path": _probe_to_confirmed_path(filtered),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "probe_confirmed_year_audit.json").write_text(json.dumps(report, indent=2))
    (out_dir / "probe_confirmed_year_audit.md").write_text(_markdown(report))
    (out_dir / "probe_confirmed_year_audit_rows.json").write_text(json.dumps({
        "probe_rows": summarize(probe_rows)["rows"],
        "confirmed_rows": summarize(confirmed_rows)["rows"],
        "blocked_non_actionable_rows": actionable_blocked_rows,
    }, indent=2))
    return report


def _probe_to_confirmed_path(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_ticker_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        by_ticker_date[ticker].append(row)
    paths: list[dict[str, Any]] = []
    for ticker, ticker_rows in by_ticker_date.items():
        ticker_rows = sorted(ticker_rows, key=lambda r: str(r.get("date") or ""))
        for idx, row in enumerate(ticker_rows):
            if str(row.get("entry_state") or "").upper() != "PROBE":
                continue
            next_confirmed = None
            for nxt in ticker_rows[idx + 1 : idx + 8]:
                if str(nxt.get("entry_state") or "").upper() in {"CONFIRMED", "SCALE"}:
                    next_confirmed = str(nxt.get("date") or "")
                    break
            paths.append({
                "ticker": ticker,
                "probe_date": str(row.get("date") or ""),
                "next_confirmed_date": next_confirmed,
                "upgraded_within_7_rows": next_confirmed is not None,
                "reason": _row_reason(row),
                "score": row.get("score"),
                "decision": row.get("decision"),
            })
    upgraded = [r for r in paths if r["upgraded_within_7_rows"]]
    never = [r for r in paths if not r["upgraded_within_7_rows"]]
    return {
        "probe_rows": len(paths),
        "upgraded_within_7_rows": len(upgraded),
        "never_upgraded_within_7_rows": len(never),
        "upgrade_rate": round(len(upgraded) / len(paths) * 100.0, 1) if paths else None,
        "sample_never_upgraded": never[:50],
    }


def _markdown(report: dict[str, Any]) -> str:
    probe = report["bucket_summary"]["probe"]
    confirmed = report["bucket_summary"]["confirmed"]
    lines = [
        "# Probe vs Confirmed Year Audit",
        "",
        f"- replay_source: `{report['replay_source']}`",
        f"- window: `{report['window']['start_date']}` to `{report['window']['end_date']}`",
        f"- lookback_days: `{report['lookback_days']}`",
        "",
        "## Summary",
        "",
        "| bucket | count | win_rate_t+1d | win_rate_t+3d | win_rate_t+5d | avg_ret_t+1d | avg_ret_t+3d | avg_ret_t+5d | avg_max_dd_20d |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        f"| probe | {probe['count']} | {probe['win_rate_tplus_1d']} | {probe['win_rate_tplus_3d']} | {probe['win_rate_tplus_5d']} | {probe['avg_return_tplus_1d_pct']} | {probe['avg_return_tplus_3d_pct']} | {probe['avg_return_tplus_5d_pct']} | {probe['avg_max_drawdown_20d_pct']} |",
        f"| confirmed | {confirmed['count']} | {confirmed['win_rate_tplus_1d']} | {confirmed['win_rate_tplus_3d']} | {confirmed['win_rate_tplus_5d']} | {confirmed['avg_return_tplus_1d_pct']} | {confirmed['avg_return_tplus_3d_pct']} | {confirmed['avg_return_tplus_5d_pct']} | {confirmed['avg_max_drawdown_20d_pct']} |",
        "",
        "## Probe Upgrade Path",
        "",
        f"- probe_rows: `{report['probe_to_confirmed_path']['probe_rows']}`",
        f"- upgraded_within_7_rows: `{report['probe_to_confirmed_path']['upgraded_within_7_rows']}`",
        f"- upgrade_rate: `{report['probe_to_confirmed_path']['upgrade_rate']}`",
        "",
        "## Top Non-Actionable Reasons",
        "",
    ]
    for reason, count in report["bucket_summary"]["blocked_non_actionable"]["top_reasons"][:20]:
        lines.append(f"- `{reason}`: {count}")
    lines.extend([
        "",
        "## Top Probe Reasons",
        "",
    ])
    for reason, count in report["probe_reasons"][:20]:
        lines.append(f"- `{reason}`: {count}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit probe vs confirmed outcomes over the last year.")
    parser.add_argument("--replay", default=str(DEFAULT_REPLAY))
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--lookback-days", type=int, default=365)
    args = parser.parse_args()
    report = run_audit(
        Path(args.replay).expanduser().resolve(),
        Path(args.out_dir).expanduser().resolve(),
        lookback_days=args.lookback_days,
    )
    print(json.dumps({
        "probe_count": report["bucket_summary"]["probe"]["count"],
        "confirmed_count": report["bucket_summary"]["confirmed"]["count"],
        "probe_upgrade_rate": report["probe_to_confirmed_path"]["upgrade_rate"],
    }, indent=2))


if __name__ == "__main__":
    main()
