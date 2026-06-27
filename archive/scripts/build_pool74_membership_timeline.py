from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_UNIVERSE = _ROOT / "runtime" / "universe" / "current_universe.json"
DEFAULT_PANEL = _ROOT / "runtime" / "pool_intelligence" / "pool74_daily_prices_2024_2026.csv"
DEFAULT_PIT_AUDIT = (
    _ROOT
    / "runtime"
    / "lester_engine_backtests"
    / "pit_universe_feasibility_audit"
    / "pit_universe_feasibility_audit.json"
)
DEFAULT_OUTPUT_JSON = _ROOT / "runtime" / "pool_intelligence" / "pool74_membership_timeline.json"


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--universe", default=str(DEFAULT_UNIVERSE))
    parser.add_argument("--daily-panel", default=str(DEFAULT_PANEL))
    parser.add_argument("--pit-audit", default=str(DEFAULT_PIT_AUDIT))
    parser.add_argument("--pit-artifact-root", default=None)
    parser.add_argument("--start-date", default="2026-01-02")
    parser.add_argument("--end-date", default="2026-06-22")
    parser.add_argument("--output-json", default=str(DEFAULT_OUTPUT_JSON))
    return parser.parse_args()


def build_pool74_membership_timeline(
    *,
    universe_path: Path,
    daily_panel_path: Path,
    start_date: str,
    end_date: str,
    output_json_path: Path,
    pit_audit_path: Path | None = None,
    pit_artifact_root: Path | None = None,
) -> dict[str, Any]:
    universe_rows = _load_universe(universe_path)
    price_evidence = _load_price_evidence(daily_panel_path, start_date, end_date)
    trading_days = _trading_days_for_universe(price_evidence, [row["ticker"] for row in universe_rows], start_date, end_date)
    resolved_pit_root = pit_artifact_root or _pit_root_from_audit(pit_audit_path)
    pit_evidence = _load_pit_evidence(resolved_pit_root, start_date, end_date)

    tickers: list[dict[str, Any]] = []
    for row in universe_rows:
        ticker = row["ticker"]
        price = price_evidence.get(ticker, {})
        pit = pit_evidence.get(ticker, {})
        first_price = price.get("first_price_date")
        last_price = price.get("last_price_date")
        first_pit = pit.get("first_pit_seen_date")
        current_start = _current_pool_start(first_price, start_date, end_date)
        price_start = _price_listed_start(first_price, start_date, end_date)
        pit_start = first_pit if first_pit and first_pit <= end_date else None
        tickers.append(
            {
                "ticker": ticker,
                "current_universe": {
                    "source": row.get("source"),
                    "source_reason": row.get("source_reason"),
                    "added_at": row.get("added_at"),
                    "universe_tier": row.get("universe_tier"),
                    "core_layer": row.get("core_layer"),
                    "paper_trade_eligible": row.get("paper_trade_eligible"),
                    "watch_only": row.get("watch_only"),
                },
                "price_evidence": {
                    "first_price_date": first_price,
                    "last_price_date": last_price,
                    "priced_day_count": price.get("priced_day_count", 0),
                    "has_price_on_or_before_start": bool(first_price and first_price <= start_date),
                    "evidence_grade": "daily_price_history_for_current_pool_member",
                },
                "pit_artifact_evidence": {
                    "first_pit_seen_date": first_pit,
                    "last_pit_seen_date": pit.get("last_pit_seen_date"),
                    "pit_seen_day_count": pit.get("pit_seen_day_count", 0),
                    "evidence_grade": (
                        "pit_selector_artifact_confirmed"
                        if first_pit
                        else "not_seen_in_available_pit_selector_artifacts"
                    ),
                },
                "membership_start_by_mode": {
                    "current_pool_all_dates": current_start,
                    "price_listed": price_start,
                    "pit_confirmed": pit_start,
                },
                "as_of_start_membership": {
                    "current_pool_all_dates": bool(current_start and current_start <= start_date),
                    "price_listed": bool(price_start and price_start <= start_date),
                    "pit_confirmed": bool(pit_start and pit_start <= start_date),
                },
                "limitations": _ticker_limitations(row, first_price, first_pit),
            }
        )

    daily_counts = _daily_membership_counts(tickers, trading_days)
    report = {
        "source": "pool74_membership_timeline_v0",
        "evidence_grade": "membership_timeline_reconstruction_not_true_pit_universe",
        "requested_window": {"start": start_date, "end": end_date},
        "universe_path": str(universe_path),
        "daily_panel_path": str(daily_panel_path),
        "pit_artifact_root": str(resolved_pit_root) if resolved_pit_root else None,
        "ticker_count": len(tickers),
        "trading_day_count": len(trading_days),
        "trading_days": trading_days,
        "mode_definitions": {
            "current_pool_all_dates": (
                "Current 74 pool member is treated as active from window start once it has "
                "historical price data. This is hindsight/survivorship-biased."
            ),
            "price_listed": (
                "Current pool member is active from the first available daily price bar. "
                "This removes pre-listing bars but still uses current-pool hindsight."
            ),
            "pit_confirmed": (
                "Ticker is active only after it appears in an available point-in-time "
                "daily selector artifact. This is the cleanest local evidence but starts "
                "only when those artifacts exist."
            ),
        },
        "daily_membership_counts": daily_counts,
        "summary": _summary(tickers, trading_days),
        "tickers": tickers,
        "honest_limits": [
            "current_universe.added_at is a bridge generation timestamp, not historical membership date",
            "current_pool_all_dates and price_listed retain current-pool survivorship/hindsight bias",
            "pit_confirmed is bounded by locally persisted selector artifacts and may start after the requested window",
            "this timeline does not reconstruct historical news, thesis, scorecard, or discovery provenance",
        ],
    }
    output_json_path.parent.mkdir(parents=True, exist_ok=True)
    output_json_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    output_json_path.with_suffix(".md").write_text(_render_md(report), encoding="utf-8")
    return report


def _load_universe(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get("universe") if isinstance(payload, dict) else payload
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        ticker = str(row.get("ticker") or "").upper().strip()
        if not ticker or ticker in seen:
            continue
        seen.add(ticker)
        out.append({**row, "ticker": ticker})
    return out


def _load_price_evidence(path: Path, start_date: str, end_date: str) -> dict[str, dict[str, Any]]:
    dates_by_ticker: dict[str, list[str]] = defaultdict(list)
    with path.open() as handle:
        for row in csv.DictReader(handle):
            ticker = str(row.get("ticker") or "").upper().strip()
            day = str(row.get("date") or "")[:10]
            if not ticker or not day:
                continue
            if row.get("close") in (None, ""):
                continue
            try:
                close = float(row.get("close") or 0)
            except ValueError:
                continue
            if close <= 0:
                continue
            dates_by_ticker[ticker].append(day)
    evidence: dict[str, dict[str, Any]] = {}
    for ticker, dates in dates_by_ticker.items():
        dates = sorted(set(dates))
        in_window = [day for day in dates if start_date <= day <= end_date]
        evidence[ticker] = {
            "first_price_date": dates[0] if dates else None,
            "last_price_date": dates[-1] if dates else None,
            "priced_day_count": len(in_window),
            "priced_days": in_window,
        }
    return evidence


def _pit_root_from_audit(path: Path | None) -> Path | None:
    if not path or not path.exists():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    root = ((payload.get("best_source") or {}).get("source_root") or "").strip()
    return Path(root) if root else None


def _load_pit_evidence(root: Path | None, start_date: str, end_date: str) -> dict[str, dict[str, Any]]:
    if not root or not root.exists():
        return {}
    seen_by_ticker: dict[str, set[str]] = defaultdict(set)
    for path in sorted(root.glob("daily_selector_*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        as_of = str(payload.get("as_of") or "")[:10]
        if not as_of or as_of < start_date or as_of > end_date:
            continue
        for row in payload.get("rows") or []:
            if not isinstance(row, dict):
                continue
            ticker = str(row.get("ticker") or "").upper().strip()
            if ticker:
                seen_by_ticker[ticker].add(as_of)
    evidence: dict[str, dict[str, Any]] = {}
    for ticker, days in seen_by_ticker.items():
        ordered = sorted(days)
        evidence[ticker] = {
            "first_pit_seen_date": ordered[0],
            "last_pit_seen_date": ordered[-1],
            "pit_seen_day_count": len(ordered),
        }
    return evidence


def _trading_days_for_universe(
    price_evidence: dict[str, dict[str, Any]],
    tickers: list[str],
    start_date: str,
    end_date: str,
) -> list[str]:
    counts: Counter[str] = Counter()
    ticker_set = set(tickers)
    for ticker, evidence in price_evidence.items():
        if ticker not in ticker_set:
            continue
        for day in evidence.get("priced_days") or []:
            if start_date <= day <= end_date:
                counts[day] += 1
    return sorted(counts)


def _current_pool_start(first_price: str | None, start_date: str, end_date: str) -> str | None:
    if not first_price or first_price > end_date:
        return None
    return start_date if first_price <= start_date else first_price


def _price_listed_start(first_price: str | None, start_date: str, end_date: str) -> str | None:
    if not first_price or first_price > end_date:
        return None
    return start_date if first_price <= start_date else first_price


def _daily_membership_counts(tickers: list[dict[str, Any]], trading_days: list[str]) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = {}
    for day in trading_days:
        row: dict[str, int] = {}
        for mode in ("current_pool_all_dates", "price_listed", "pit_confirmed"):
            row[mode] = sum(
                1
                for ticker in tickers
                if _active_on(ticker.get("membership_start_by_mode", {}).get(mode), day)
            )
        counts[day] = row
    return counts


def _active_on(start: Any, day: str) -> bool:
    return bool(start and str(start) <= day)


def _ticker_limitations(row: dict[str, Any], first_price: str | None, first_pit: str | None) -> list[str]:
    limits: list[str] = []
    added_at = str(row.get("added_at") or "")
    if added_at:
        limits.append("current_universe_added_at_is_bridge_timestamp")
    if first_price and not first_pit:
        limits.append("priced_but_not_pit_confirmed_in_available_artifacts")
    if not first_price:
        limits.append("no_daily_price_history_in_panel")
    return limits


def _summary(tickers: list[dict[str, Any]], trading_days: list[str]) -> dict[str, Any]:
    start_counts = {mode: 0 for mode in ("current_pool_all_dates", "price_listed", "pit_confirmed")}
    end_counts = dict(start_counts)
    if trading_days:
        first_day = trading_days[0]
        last_day = trading_days[-1]
        for row in tickers:
            starts = row.get("membership_start_by_mode", {})
            for mode in start_counts:
                start_counts[mode] += int(_active_on(starts.get(mode), first_day))
                end_counts[mode] += int(_active_on(starts.get(mode), last_day))
    return {
        "current_universe_ticker_count": len(tickers),
        "first_trading_day": trading_days[0] if trading_days else None,
        "last_trading_day": trading_days[-1] if trading_days else None,
        "active_count_on_first_trading_day": start_counts,
        "active_count_on_last_trading_day": end_counts,
        "pit_confirmed_ticker_count": sum(
            1 for row in tickers if row.get("membership_start_by_mode", {}).get("pit_confirmed")
        ),
    }


def _render_md(report: dict[str, Any]) -> str:
    summary = report.get("summary") or {}
    lines = [
        "# Pool74 Membership Timeline",
        "",
        f"- evidence_grade: `{report['evidence_grade']}`",
        f"- requested_window: `{report['requested_window']['start']}` to `{report['requested_window']['end']}`",
        f"- current_universe_ticker_count: `{summary.get('current_universe_ticker_count')}`",
        f"- trading_day_count: `{report.get('trading_day_count')}`",
        f"- pit_confirmed_ticker_count: `{summary.get('pit_confirmed_ticker_count')}`",
        "",
        "## Active Counts",
        "",
        "| Day | current_pool_all_dates | price_listed | pit_confirmed |",
        "|---|---:|---:|---:|",
    ]
    daily_counts = report.get("daily_membership_counts") or {}
    days = list(daily_counts)
    sample_days = days[:3] + [day for day in days[-3:] if day not in set(days[:3])]
    for day in sample_days:
        row = daily_counts[day]
        lines.append(
            f"| {day} | {row['current_pool_all_dates']} | {row['price_listed']} | {row['pit_confirmed']} |"
        )
    lines.extend(["", "## Honest Limits", ""])
    for limit in report.get("honest_limits") or []:
        lines.append(f"- {limit}")
    lines.extend(["", "## Mode Definitions", ""])
    for key, value in (report.get("mode_definitions") or {}).items():
        lines.append(f"- `{key}`: {value}")
    return "\n".join(lines) + "\n"


def main() -> None:
    args = _parse_args()
    report = build_pool74_membership_timeline(
        universe_path=Path(args.universe),
        daily_panel_path=Path(args.daily_panel),
        pit_audit_path=Path(args.pit_audit) if args.pit_audit else None,
        pit_artifact_root=Path(args.pit_artifact_root) if args.pit_artifact_root else None,
        start_date=args.start_date,
        end_date=args.end_date,
        output_json_path=Path(args.output_json),
    )
    print(json.dumps(report["summary"], indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
