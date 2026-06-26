#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mypeice.agents.investment.discovery import EMOTION_DYNAMIC_UNIVERSE, SEED_UNIVERSE  # noqa: E402

OUT_REPORT = "phase13a_universe_coverage_report.json"
OUT_SUMMARY = "phase13a_universe_coverage_summary.md"
OUT_WINNERS = "phase13a_market_winner_coverage.csv"
OUT_BREAKOUT = "phase13a_breakout_coverage.csv"
OUT_EVENT = "phase13a_event_coverage.csv"
OUT_TAXONOMY = "phase13a_missed_opportunity_taxonomy.csv"
OUT_SOURCES = "phase13a_universe_source_contribution.csv"
OUT_MRVL = "phase13a_mrvl_case_study.csv"


def main() -> None:
    parser = argparse.ArgumentParser(description="Phase 13A universe coverage audit.")
    parser.add_argument("--prices-csv", default=str(_ROOT / "phase12e_2018_2026_daily_prices.csv"))
    parser.add_argument("--replay-json", default=str(_ROOT / "full_agent_replay_6m.json"))
    parser.add_argument("--event-csv", default=str(_ROOT / "event_trade_attribution.csv"))
    parser.add_argument("--out-dir", default=str(_ROOT))
    parser.add_argument("--lookback-days", type=int, default=92)
    parser.add_argument("--as-of", default=None)
    args = parser.parse_args()

    price_rows = load_price_rows(args.prices_csv)
    candidate_rows = load_candidate_rows(args.replay_json)
    event_path = Path(args.event_csv) if args.event_csv else None
    event_rows = load_event_rows(event_path) if event_path and event_path.exists() else []
    report = write_phase13a_outputs(
        price_rows,
        candidate_rows,
        event_rows=event_rows,
        out_dir=args.out_dir,
        lookback_days=args.lookback_days,
        as_of=args.as_of,
    )
    print(json.dumps({"final_verdict": report["final_verdict"], "out_dir": str(Path(args.out_dir).resolve())}, indent=2))


def write_phase13a_outputs(
    price_rows: list[dict[str, Any]],
    candidate_rows: list[dict[str, Any]],
    *,
    event_rows: list[dict[str, Any]] | None = None,
    out_dir: str | Path,
    lookback_days: int = 92,
    as_of: str | None = None,
) -> dict[str, Any]:
    output_dir = Path(out_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    report, artifacts = build_phase13a_report(
        price_rows,
        candidate_rows,
        event_rows=event_rows or [],
        lookback_days=lookback_days,
        as_of=as_of,
    )
    (output_dir / OUT_REPORT).write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    (output_dir / OUT_SUMMARY).write_text(_summary(report), encoding="utf-8")
    _write_csv(output_dir / OUT_WINNERS, artifacts["market_winners"])
    _write_csv(output_dir / OUT_BREAKOUT, artifacts["breakouts"])
    _write_csv(output_dir / OUT_EVENT, artifacts["events"])
    _write_csv(output_dir / OUT_TAXONOMY, artifacts["taxonomy"])
    _write_csv(output_dir / OUT_SOURCES, artifacts["source_contribution"])
    _write_csv(output_dir / OUT_MRVL, artifacts["mrvl_case_study"])
    return report


def build_phase13a_report(
    price_rows: list[dict[str, Any]],
    candidate_rows: list[dict[str, Any]],
    *,
    event_rows: list[dict[str, Any]],
    lookback_days: int = 92,
    as_of: str | None = None,
) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    panel = _price_panel(price_rows)
    if not panel:
        raise ValueError("No usable price rows.")
    max_date = _parse_date(as_of) or max(row["date"] for rows in panel.values() for row in rows)
    start_date = max_date - timedelta(days=lookback_days)
    candidate_by_date = _candidate_tickers_by_date(candidate_rows)
    source_rows = _source_contribution(candidate_rows)
    winners = _market_winner_rows(panel, candidate_by_date, start_date=start_date, end_date=max_date)
    breakouts = _breakout_rows(panel, candidate_by_date, start_date=start_date, end_date=max_date)
    events = _event_coverage_rows(event_rows, candidate_by_date, start_date=start_date, end_date=max_date)
    taxonomy = _taxonomy_rows(winners + breakouts + events, candidate_by_date, panel)
    mrvl = _mrvl_case_study(candidate_rows, panel, candidate_by_date)
    coverage = {
        "market_winner_top10_3d": _coverage_rate([row for row in winners if row["horizon"] == "3d" and int(row["winner_rank"]) <= 10]),
        "market_winner_top20_3d": _coverage_rate([row for row in winners if row["horizon"] == "3d" and int(row["winner_rank"]) <= 20]),
        "market_winner_top50_3d": _coverage_rate([row for row in winners if row["horizon"] == "3d" and int(row["winner_rank"]) <= 50]),
        "market_winner_top10_5d": _coverage_rate([row for row in winners if row["horizon"] == "5d" and int(row["winner_rank"]) <= 10]),
        "market_winner_top20_5d": _coverage_rate([row for row in winners if row["horizon"] == "5d" and int(row["winner_rank"]) <= 20]),
        "market_winner_top50_5d": _coverage_rate([row for row in winners if row["horizon"] == "5d" and int(row["winner_rank"]) <= 50]),
        "breakout": _coverage_rate(breakouts),
        "event": _coverage_rate(events),
    }
    primary = coverage["market_winner_top20_3d"]["coverage_rate"]
    final_verdict = (
        "UNIVERSE_COVERAGE_PASS"
        if primary >= 0.70
        else "UNIVERSE_COVERAGE_PARTIAL"
        if primary >= 0.40
        else "UNIVERSE_COVERAGE_FAIL"
    )
    price_tickers = set(panel)
    candidate_tickers = {str(row.get("ticker") or "").upper() for row in candidate_rows}
    report = {
        "generated_from": "phase13a_universe_coverage_audit",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "audit_window": {"start": start_date.isoformat(), "end": max_date.isoformat(), "lookback_days": lookback_days},
        "market_panel": {
            "ticker_count": len(price_tickers),
            "date_count": len({row["date"] for rows in panel.values() for row in rows}),
            "limitation": "Coverage is measured only against the available local OHLCV panel, not all US equities.",
        },
        "event_panel": {
            "row_count": len(event_rows),
            "limitation": "Event coverage uses the provided historical event attribution file when available; it is not a complete external event tape.",
        },
        "candidate_universe": {
            "row_count": len(candidate_rows),
            "ticker_count": len(candidate_tickers),
            "date_count": len(candidate_by_date),
        },
        "coverage": coverage,
        "missed_opportunity_taxonomy": dict(Counter(row["miss_reason"] for row in taxonomy)),
        "universe_source_contribution": source_rows,
        "mrvl_case_study": mrvl,
        "final_verdict": final_verdict,
    }
    return report, {
        "market_winners": winners,
        "breakouts": breakouts,
        "events": events,
        "taxonomy": taxonomy,
        "source_contribution": source_rows,
        "mrvl_case_study": mrvl,
    }


def _market_winner_rows(
    panel: dict[str, list[dict[str, Any]]],
    candidate_by_date: dict[str, set[str]],
    *,
    start_date: date,
    end_date: date,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    by_date: dict[date, list[dict[str, Any]]] = defaultdict(list)
    for ticker, prices in panel.items():
        for idx, current in enumerate(prices):
            if current["date"] < start_date or current["date"] > end_date:
                continue
            for horizon in (3, 5):
                target_idx = idx + horizon
                if target_idx >= len(prices):
                    continue
                ret = _return(current["close"], prices[target_idx]["close"])
                by_date[current["date"]].append({"ticker": ticker, "date": current["date"], "horizon": f"{horizon}d", "future_return": ret})
    for day in sorted(by_date):
        for horizon in ("3d", "5d"):
            ranked = sorted(
                [row for row in by_date[day] if row["horizon"] == horizon],
                key=lambda row: row["future_return"],
                reverse=True,
            )[:50]
            covered_set = candidate_by_date.get(day.isoformat(), set())
            for rank, row in enumerate(ranked, start=1):
                covered = row["ticker"] in covered_set
                rows.append({
                    "date": day.isoformat(),
                    "ticker": row["ticker"],
                    "horizon": horizon,
                    "winner_rank": rank,
                    "future_return": round(row["future_return"], 6),
                    "covered": covered,
                    "miss_reason": "" if covered else _miss_reason(row["ticker"], covered_set, panel),
                })
    return rows


def _breakout_rows(
    panel: dict[str, list[dict[str, Any]]],
    candidate_by_date: dict[str, set[str]],
    *,
    start_date: date,
    end_date: date,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for ticker, prices in panel.items():
        volumes: list[float] = []
        for idx, current in enumerate(prices):
            prev = prices[idx - 1] if idx > 0 else None
            avg20 = sum(volumes[-20:]) / min(20, len(volumes)) if volumes else None
            volumes.append(current["volume"])
            if current["date"] < start_date or current["date"] > end_date or prev is None or not avg20:
                continue
            day_return = _return(prev["close"], current["close"])
            volume_ratio = current["volume"] / avg20 if avg20 else 0.0
            if day_return > 0.05 and volume_ratio > 2.0:
                covered_set = candidate_by_date.get(current["date"].isoformat(), set())
                covered = ticker in covered_set
                rows.append({
                    "date": current["date"].isoformat(),
                    "ticker": ticker,
                    "day_return": round(day_return, 6),
                    "volume_ratio": round(volume_ratio, 6),
                    "covered": covered,
                    "miss_reason": "" if covered else _miss_reason(ticker, covered_set, panel),
                })
    return rows


def _event_coverage_rows(
    event_rows: list[dict[str, Any]],
    candidate_by_date: dict[str, set[str]],
    *,
    start_date: date,
    end_date: date,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for event in event_rows:
        day = _parse_date(
            event.get("date")
            or event.get("as_of")
            or event.get("event_date")
            or event.get("checkpoint_date")
            or event.get("entry_date")
        )
        ticker = str(event.get("ticker") or "").upper()
        if not day or not ticker or day < start_date or day > end_date:
            continue
        covered_set = candidate_by_date.get(day.isoformat(), set())
        covered = ticker in covered_set
        rows.append({
            "date": day.isoformat(),
            "ticker": ticker,
            "event_type": event.get("event_type") or event.get("coarse_event_type") or event.get("type") or "unknown",
            "event_description": event.get("description") or event.get("headline") or event.get("event_labels") or "",
            "covered": covered,
            "miss_reason": "" if covered else "Event Missing",
        })
    return rows


def _taxonomy_rows(
    opportunity_rows: list[dict[str, Any]],
    candidate_by_date: dict[str, set[str]],
    panel: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for row in opportunity_rows:
        if str(row.get("covered")).lower() == "true" or row.get("covered") is True:
            continue
        key = (str(row.get("date")), str(row.get("ticker")), str(row.get("horizon") or row.get("event_type") or "breakout"))
        if key in seen:
            continue
        seen.add(key)
        result.append({
            "date": row.get("date"),
            "ticker": row.get("ticker"),
            "opportunity_type": row.get("horizon") or row.get("event_type") or "breakout",
            "miss_reason": row.get("miss_reason") or _miss_reason(str(row.get("ticker")), candidate_by_date.get(str(row.get("date")), set()), panel),
        })
    return result


def _source_contribution(candidate_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts: Counter[str] = Counter()
    ticker_seen: dict[str, set[str]] = defaultdict(set)
    for row in candidate_rows:
        ticker = str(row.get("ticker") or "").upper()
        sources = _row_sources(row)
        for source in sources:
            counts[source] += 1
            if ticker:
                ticker_seen[source].add(ticker)
    total = sum(counts.values())
    return [
        {
            "source": source,
            "row_count": count,
            "ticker_count": len(ticker_seen[source]),
            "share": round(count / total, 6) if total else 0.0,
        }
        for source, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]


def _mrvl_case_study(
    candidate_rows: list[dict[str, Any]],
    panel: dict[str, list[dict[str, Any]]],
    candidate_by_date: dict[str, set[str]],
) -> list[dict[str, Any]]:
    ticker = "MRVL"
    candidate_dates = [day for day, tickers in sorted(candidate_by_date.items()) if ticker in tickers]
    all_candidate_tickers = {str(row.get("ticker") or "").upper() for row in candidate_rows}
    in_seed = ticker in set(SEED_UNIVERSE)
    in_emotion = ticker in set(EMOTION_DYNAMIC_UNIVERSE)
    return [
        {"layer": "candidate_universe_builder_static_seed", "status": "FOUND" if in_seed else "MISSING", "detail": "SEED_UNIVERSE"},
        {"layer": "candidate_universe_builder_emotion_universe", "status": "FOUND" if in_emotion else "MISSING", "detail": "EMOTION_DYNAMIC_UNIVERSE"},
        {"layer": "price_panel", "status": "FOUND" if ticker in panel else "MISSING", "detail": "phase12e_2018_2026_daily_prices.csv"},
        {"layer": "scorecard", "status": "FOUND" if ticker in all_candidate_tickers else "MISSING", "detail": ",".join(candidate_dates) if candidate_dates else "no scorecard candidate rows"},
        {"layer": "alpha_radar", "status": "UNKNOWN", "detail": "No historical alpha_radar ledger provided to this audit."},
        {"layer": "flow", "status": "UNKNOWN", "detail": "No historical flow ledger provided to this audit."},
        {"layer": "recovery", "status": "UNKNOWN", "detail": "No historical recovery ledger provided to this audit."},
    ]


def _candidate_tickers_by_date(rows: list[dict[str, Any]]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        day = str(row.get("date") or row.get("as_of") or "")[:10]
        ticker = str(row.get("ticker") or "").upper()
        if day and ticker:
            result[day].add(ticker)
    return result


def _row_sources(row: dict[str, Any]) -> list[str]:
    sources = row.get("sources")
    if isinstance(sources, list):
        result = []
        for source in sources:
            if isinstance(source, dict):
                result.append(str(source.get("source") or "unknown"))
            else:
                result.append(str(source))
        return result or ["scorecard"]
    evidence = row.get("evidence_json")
    if evidence:
        try:
            parsed = json.loads(str(evidence))
            return _row_sources(parsed)
        except json.JSONDecodeError:
            pass
    replay = row.get("agent_replay")
    if isinstance(replay, dict) and replay.get("engines"):
        return [str(engine) for engine in replay.get("engines") or []]
    return ["scorecard"]


def _miss_reason(ticker: str, covered_set: set[str], panel: dict[str, list[dict[str, Any]]]) -> str:
    symbol = str(ticker or "").upper()
    if symbol not in panel:
        return "Data Missing"
    if symbol not in covered_set:
        return "Radar Missing"
    return "Other"


def _coverage_rate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    covered = sum(1 for row in rows if row.get("covered") is True or str(row.get("covered")).lower() == "true")
    return {"total": total, "covered": covered, "coverage_rate": round(covered / total, 6) if total else 0.0}


def _price_panel(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        day = _parse_date(row.get("date"))
        close = _float(row.get("close"))
        volume = _float(row.get("volume"))
        if not ticker or day is None or close is None or volume is None:
            continue
        grouped[ticker].append({"ticker": ticker, "date": day, "close": close, "volume": volume})
    return {ticker: sorted(items, key=lambda item: item["date"]) for ticker, items in grouped.items()}


def load_price_rows(path: str | Path) -> list[dict[str, Any]]:
    with Path(path).open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def load_candidate_rows(path: str | Path) -> list[dict[str, Any]]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("scorecard_rows", "rows", "candidates"):
            if isinstance(payload.get(key), list):
                return [row for row in payload[key] if isinstance(row, dict)]
    return []


def load_event_rows(path: str | Path) -> list[dict[str, Any]]:
    source = Path(path)
    if source.suffix.lower() == ".json":
        payload = json.loads(source.read_text(encoding="utf-8"))
        if isinstance(payload, list):
            return [row for row in payload if isinstance(row, dict)]
        if isinstance(payload, dict):
            for key in ("events", "rows"):
                if isinstance(payload.get(key), list):
                    return [row for row in payload[key] if isinstance(row, dict)]
        return []
    with source.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    fieldnames = sorted({key for row in rows for key in row})
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _summary(report: dict[str, Any]) -> str:
    cov = report["coverage"]
    lines = [
        "# Phase 13A Universe Coverage Audit",
        "",
        f"Final verdict: **{report['final_verdict']}**",
        "",
        f"Window: `{report['audit_window']['start']}` to `{report['audit_window']['end']}`",
        f"Market panel tickers: `{report['market_panel']['ticker_count']}`",
        "",
        "## Coverage",
        f"- Top20 future 3D winners: {cov['market_winner_top20_3d']['coverage_rate']:.2%} ({cov['market_winner_top20_3d']['covered']}/{cov['market_winner_top20_3d']['total']})",
        f"- Top20 future 5D winners: {cov['market_winner_top20_5d']['coverage_rate']:.2%} ({cov['market_winner_top20_5d']['covered']}/{cov['market_winner_top20_5d']['total']})",
        f"- Breakouts: {cov['breakout']['coverage_rate']:.2%} ({cov['breakout']['covered']}/{cov['breakout']['total']})",
        f"- Events: {cov['event']['coverage_rate']:.2%} ({cov['event']['covered']}/{cov['event']['total']})",
        "",
        "## Missed Opportunity Taxonomy",
    ]
    for reason, count in report["missed_opportunity_taxonomy"].items():
        lines.append(f"- {reason}: {count}")
    lines.extend([
        "",
        "## MRVL",
        *[f"- {row['layer']}: {row['status']} ({row['detail']})" for row in report["mrvl_case_study"]],
        "",
        "## Limitation",
        f"- {report['market_panel']['limitation']}",
    ])
    return "\n".join(lines) + "\n"


def _return(start: float, end: float) -> float:
    return (end - start) / start if start else 0.0


def _parse_date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _float(value: Any) -> float | None:
    try:
        return None if value is None or value == "" else float(value)
    except (TypeError, ValueError):
        return None


if __name__ == "__main__":
    main()
