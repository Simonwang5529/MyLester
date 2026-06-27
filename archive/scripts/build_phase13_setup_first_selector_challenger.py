"""Build a Phase13 setup-first selector challenger runtime.

This script rewrites persisted Phase13 daily selector artifacts so the existing
Phase13 artifact replay can be run with the same execution layer while changing
only the selected buyset. It does not call broker APIs and does not mutate the
source runtime directory.
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
from collections import Counter, defaultdict
from datetime import datetime, time, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from mypeice.agents.investment.shadow_live.setup_first_swing_backtest import (
    classify_price_setup,
    setup_first_buyset,
)

_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE_RUNTIME = (
    _ROOT / "runtime" / "shadow_live" / "phase13_historical_capture_20260102_20260622"
)
DEFAULT_PANEL = _ROOT / "runtime" / "pool_intelligence" / "pool74_daily_prices_2024_2026.csv"
DEFAULT_OUTPUT_RUNTIME = (
    _ROOT
    / "runtime"
    / "shadow_live"
    / "phase13_setup_first_selector_challenger_2026_ytd"
)
ET = ZoneInfo("America/New_York")
UTC = timezone.utc

_SELECTION_BLOCK_REASONS = {
    "",
    "not_daily_selected",
    "extended_not_daily_selected",
    "rank_over_initial_probe_limit",
}


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-runtime-dir", default=str(DEFAULT_SOURCE_RUNTIME))
    parser.add_argument("--daily-panel", default=str(DEFAULT_PANEL))
    parser.add_argument("--universe", default=str(_ROOT / "runtime" / "universe" / "current_universe.json"))
    parser.add_argument("--output-runtime-dir", default=str(DEFAULT_OUTPUT_RUNTIME))
    parser.add_argument("--start-date", default="2026-01-02")
    parser.add_argument("--end-date", default="2026-06-22")
    parser.add_argument("--top-n", type=int, default=3)
    parser.add_argument("--membership-timeline", default=None)
    parser.add_argument(
        "--membership-mode",
        choices=("current_pool_all_dates", "price_listed", "pit_confirmed"),
        default="current_pool_all_dates",
    )
    parser.add_argument(
        "--supply-mode",
        choices=("fresh_pool74", "rewrite_existing"),
        default="fresh_pool74",
    )
    return parser.parse_args()


def build_setup_first_selector_challenger_runtime(
    *,
    source_runtime_dir: Path,
    output_runtime_dir: Path,
    daily_panel_path: Path,
    start_date: str,
    end_date: str,
    top_n: int = 3,
    supply_mode: str = "rewrite_existing",
    universe_path: Path | None = None,
    membership_timeline_path: Path | None = None,
    membership_mode: str = "current_pool_all_dates",
) -> dict[str, Any]:
    panel = _load_panel(daily_panel_path)
    membership_timeline = _load_membership_timeline(membership_timeline_path)
    output_artifact_dir = output_runtime_dir / "daily_selector_artifacts"
    if output_runtime_dir.exists():
        shutil.rmtree(output_runtime_dir)
    output_artifact_dir.mkdir(parents=True, exist_ok=True)

    if supply_mode == "fresh_pool74":
        if universe_path is None:
            raise ValueError("universe_path is required for fresh_pool74")
        artifacts = _fresh_pool74_payloads(
            panel=panel,
            universe_rows=_load_universe(universe_path),
            start_date=start_date,
            end_date=end_date,
            top_n=top_n,
            membership_timeline=membership_timeline,
            membership_mode=membership_mode,
        )
        source_paths: list[Path] = []
    else:
        source_artifact_dir = source_runtime_dir / "daily_selector_artifacts"
        source_paths = _selector_artifact_paths(source_artifact_dir, start_date, end_date)
        artifacts = []
    rewritten_paths: list[str] = []
    selected_by_day: dict[str, set[str]] = defaultdict(set)
    artifact_count_by_day: Counter[str] = Counter()
    family_counts: Counter[str] = Counter()
    overlap_by_day: dict[str, set[str]] = defaultdict(set)
    coverage_days: set[str] = set()

    iterable: list[tuple[Path | None, dict[str, Any]]] = []
    if supply_mode == "fresh_pool74":
        iterable = [(None, payload) for payload in artifacts]
    else:
        iterable = [
            (source_path, json.loads(source_path.read_text(encoding="utf-8")))
            for source_path in source_paths
        ]

    for source_path, payload in iterable:
        as_of = str(payload.get("as_of") or "")[:10]
        if not as_of:
            continue
        if supply_mode == "fresh_pool74":
            rewritten, summary = payload, _payload_summary(payload)
        else:
            rewritten, summary = rewrite_setup_first_selector_payload(
                payload,
                panel=panel,
                top_n=top_n,
            )
        coverage_days.add(as_of)
        artifact_count_by_day.update({as_of: 1})
        selected_by_day[as_of].update(summary["selected_tickers"])
        family_counts.update(summary["selected_family_counts"])
        overlap_by_day[as_of].update(summary["overlap_tickers"])
        if supply_mode == "fresh_pool74":
            daily_path = output_artifact_dir / f"daily_selector_{as_of}.json"
            snap_name = f"daily_selector_{as_of}_{_snapshot_suffix(str(rewritten['generated_at']))}.json"
            output_paths = [daily_path, output_artifact_dir / "snapshots" / snap_name]
        else:
            assert source_path is not None
            rel = source_path.relative_to(source_artifact_dir)
            output_paths = [output_artifact_dir / rel]
        for output_path in output_paths:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(json.dumps(rewritten, indent=2, sort_keys=True), encoding="utf-8")
            rewritten_paths.append(str(output_path))

    report = {
        "source_contract": "phase13_setup_first_selector_challenger_runtime_v0",
        "evidence_grade": "phase13_execution_layer_replay_challenger_not_live",
        "source_runtime_dir": str(source_runtime_dir),
        "output_runtime_dir": str(output_runtime_dir),
        "daily_panel": str(daily_panel_path),
        "universe": str(universe_path) if universe_path else None,
        "supply_mode": supply_mode,
        "membership_timeline": str(membership_timeline_path) if membership_timeline_path else None,
        "membership_mode": membership_mode if membership_timeline_path else None,
        "requested_window": {"start": start_date, "end": end_date},
        "available_selector_days": sorted(coverage_days),
        "available_selector_day_count": len(coverage_days),
        "artifact_file_count": len(rewritten_paths),
        "top_n": top_n,
        "artifact_count_by_day": dict(sorted(artifact_count_by_day.items())),
        "selected_tickers_by_day": {
            day: sorted(tickers) for day, tickers in sorted(selected_by_day.items())
        },
        "selected_counts_by_day": {
            day: len(tickers) for day, tickers in sorted(selected_by_day.items())
        },
        "selected_family_counts": dict(sorted(family_counts.items())),
        "overlap_with_original_selected_by_day": {
            day: len(tickers) for day, tickers in sorted(overlap_by_day.items())
        },
        "honest_limits": (
            "fresh_pool74 builds synthetic Phase13-compatible selector artifacts "
            "from current universe + daily prices, not historical scorecard rows. "
            "When membership_timeline is supplied, candidate supply is filtered "
            f"with membership_mode={membership_mode}. "
            "Execution remains replay/paper through run_phase13_artifact_shadow_replay; "
            "selector supply is not same-pipeline Phase13 promotion evidence."
            if supply_mode == "fresh_pool74"
            else (
                "Only rewrites persisted Phase13 selector artifacts available in the "
                "source runtime. Missing YTD scorecard days are not fabricated. "
                "Execution remains replay/paper through run_phase13_artifact_shadow_replay."
            )
        ),
        "next_command": (
            "PYTHONPATH=src .venv/bin/python scripts/run_phase13_artifact_shadow_replay.py "
            f"--runtime-dir {output_runtime_dir} "
            f"--output-dir {output_runtime_dir / 'artifact_shadow_replay'} "
            "--use-lester-live-profile --trade-start 2026-01-02"
        ),
    }
    (output_runtime_dir / "setup_first_selector_challenger_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    (output_runtime_dir / "setup_first_selector_challenger_report.md").write_text(
        _render_report_md(report),
        encoding="utf-8",
    )
    return report


def rewrite_setup_first_selector_payload(
    payload: dict[str, Any],
    *,
    panel: dict[str, list[dict[str, Any]]],
    top_n: int = 3,
) -> tuple[dict[str, Any], dict[str, Any]]:
    as_of = str(payload.get("as_of") or "")[:10]
    rows = [dict(row) for row in payload.get("rows") or [] if isinstance(row, dict)]
    candidates = [
        classify_price_setup(panel, str(row.get("ticker") or "").upper(), as_of)
        for row in rows
        if row.get("ticker")
    ]
    state_by_ticker = {row["ticker"]: row for row in candidates}
    selected = setup_first_buyset(candidates, n=top_n)
    selected_set = set(selected)
    selected_rank = {ticker: idx for idx, ticker in enumerate(selected, start=1)}
    original_selected = {
        str(row.get("ticker") or "").upper()
        for row in rows
        if row.get("daily_selected") is True
    }

    rewritten_rows = [
        _rewrite_row(row, selected_rank=selected_rank, setup_state=state_by_ticker.get(str(row.get("ticker") or "").upper()))
        for row in rows
    ]
    out = dict(payload)
    out["rows"] = rewritten_rows
    out["selector_model"] = "phase13_setup_first_selector_challenger_v0"
    out["selector_mode"] = "setup_first_price_family_top3"
    out["source"] = "phase13_setup_first_selector_challenger"
    out["candidate_count"] = len(rewritten_rows)
    out["stored_rows"] = len(rewritten_rows)
    out["setup_first_challenger"] = {
        "enabled": True,
        "selection_layer_only": True,
        "execution_layer": "phase13_artifact_shadow_replay",
        "top_n": top_n,
        "selected_tickers": selected,
    }
    family_counts = Counter(
        str(state_by_ticker[ticker].get("setup_family") or "unknown")
        for ticker in selected
        if ticker in state_by_ticker
    )
    summary = {
        "selected_count": len(selected),
        "selected_tickers": selected,
        "selected_family_counts": dict(family_counts),
        "overlap_with_original_selected": len(selected_set & original_selected),
        "overlap_tickers": sorted(selected_set & original_selected),
    }
    return out, summary


def _fresh_pool74_payloads(
    *,
    panel: dict[str, list[dict[str, Any]]],
    universe_rows: list[dict[str, Any]],
    start_date: str,
    end_date: str,
    top_n: int,
    membership_timeline: dict[str, Any] | None = None,
    membership_mode: str = "current_pool_all_dates",
) -> list[dict[str, Any]]:
    tickers = [str(row.get("ticker") or "").upper() for row in universe_rows if row.get("ticker")]
    days = _trading_days(panel, tickers, start_date, end_date)
    payloads: list[dict[str, Any]] = []
    for day in days:
        active_rows = [
            row
            for row in universe_rows
            if _membership_active(
                membership_timeline,
                str(row.get("ticker") or "").upper(),
                day,
                membership_mode,
            )
        ]
        active_tickers = [
            str(row.get("ticker") or "").upper()
            for row in active_rows
            if str(row.get("ticker") or "").upper() in panel
        ]
        if not active_tickers:
            continue
        states = {
            ticker: classify_price_setup(panel, ticker, day)
            for ticker in active_tickers
        }
        selected = setup_first_buyset(list(states.values()), n=top_n)
        selected_rank = {ticker: idx for idx, ticker in enumerate(selected, start=1)}
        rows = [
            _fresh_candidate_row(
                universe_row=row,
                setup_state=states.get(str(row.get("ticker") or "").upper()),
                selected_rank=selected_rank,
                panel=panel,
                as_of=day,
            )
            for row in active_rows
            if str(row.get("ticker") or "").upper() in panel
        ]
        generated_at = _snapshot_generated_at(day)
        payloads.append(
            {
                "artifact_type": "phase13_live_daily_selector",
                "as_of": day,
                "generated_at": generated_at,
                "candidate_count": len(rows),
                "stored_rows": len(rows),
                "rows": rows,
                "selector_model": "phase13_setup_first_fresh_pool74_selector_v0",
                "selector_mode": "fresh_pool74_setup_first_price_family_top3",
                "source": "fresh_pool74_setup_first_selector_challenger",
                "setup_first_challenger": {
                    "enabled": True,
                    "selection_layer_only": True,
                    "execution_layer": "phase13_artifact_shadow_replay",
                    "top_n": top_n,
                    "selected_tickers": selected,
                    "supply_mode": "fresh_pool74",
                    "membership_mode": membership_mode if membership_timeline else None,
                },
            }
        )
    return payloads


def _fresh_candidate_row(
    *,
    universe_row: dict[str, Any],
    setup_state: dict[str, Any] | None,
    selected_rank: dict[str, int],
    panel: dict[str, list[dict[str, Any]]],
    as_of: str,
) -> dict[str, Any]:
    ticker = str(universe_row.get("ticker") or "").upper()
    rank = selected_rank.get(ticker)
    selected = rank is not None
    close = _price_on(panel.get(ticker) or [], as_of, "close")
    volume = _price_on(panel.get(ticker) or [], as_of, "volume") or 0.0
    setup_score = float((setup_state or {}).get("setup_score") or 0.0)
    selector_rank = rank if selected else 999999
    entry_price = close
    stop_price = round(close * 0.90, 4) if close and close > 0 else None
    avg_dollar_volume = (close or 0.0) * volume
    return {
        **universe_row,
        "ticker": ticker,
        "as_of": as_of,
        "rank": selector_rank,
        "rank_overall": selector_rank,
        "selector_rank": selector_rank,
        "daily_selected": selected,
        "daily_eligible": selected,
        "first_cluster_flag": selected,
        "initial_probe_eligible": selected,
        "initial_probe_block_reason": None if selected else "not_daily_selected",
        "mapping_block_reason": None if selected else "not_daily_selected",
        "signal_state": "ACTIONABLE_SMALL_TRADE" if selected else "WATCH",
        "execution_tier": "initial_probe" if selected else "watch",
        "mapping_rule": "setup_first_selected_to_initial_probe" if selected else None,
        "action": "probe" if selected else "watch",
        "grader_action": "probe" if selected else "watch",
        "grade": "B" if selected else "C",
        "score": round(50.0 + setup_score * 100.0, 6),
        "short_horizon_score": round(50.0 + setup_score * 100.0, 6),
        "entry_price": entry_price,
        "stop_price": stop_price,
        "liquidity_score": 80.0 if avg_dollar_volume >= 10_000_000 else 55.0,
        "setup_first_challenger_selected": selected,
        "setup_first_challenger_setup_family": (setup_state or {}).get("setup_family"),
        "setup_first_challenger_setup_score": (setup_state or {}).get("setup_score"),
        "setup_first_challenger_drawdown_from_20d_high": (setup_state or {}).get("drawdown_from_20d_high"),
        "setup_first_challenger_trend_return": (setup_state or {}).get("trend_return"),
        "active_factor_values": {
            "momentum": round(50.0 + setup_score * 100.0, 6),
            "rs_score": round(50.0 + setup_score * 100.0, 6),
            "flow_score": 50.0,
            "capital_flow_score": 50.0,
        },
    }


def _payload_summary(payload: dict[str, Any]) -> dict[str, Any]:
    selected_rows = [
        row for row in payload.get("rows") or []
        if row.get("setup_first_challenger_selected") is True
    ]
    selected = [str(row.get("ticker") or "").upper() for row in selected_rows]
    families = Counter(str(row.get("setup_first_challenger_setup_family") or "unknown") for row in selected_rows)
    return {
        "selected_count": len(selected),
        "selected_tickers": selected,
        "selected_family_counts": dict(families),
        "overlap_with_original_selected": 0,
        "overlap_tickers": [],
    }


def _rewrite_row(
    row: dict[str, Any],
    *,
    selected_rank: dict[str, int],
    setup_state: dict[str, Any] | None,
) -> dict[str, Any]:
    ticker = str(row.get("ticker") or "").upper()
    rank = selected_rank.get(ticker)
    selected = rank is not None
    original = {
        "daily_selected": row.get("daily_selected"),
        "selector_rank": row.get("selector_rank"),
        "rank": row.get("rank"),
        "initial_probe_eligible": row.get("initial_probe_eligible"),
        "initial_probe_block_reason": row.get("initial_probe_block_reason"),
        "signal_state": row.get("signal_state"),
        "execution_tier": row.get("execution_tier"),
    }
    clone = dict(row)
    clone["ticker"] = ticker
    clone["setup_first_challenger_original"] = original
    if setup_state:
        clone["setup_first_challenger_setup_family"] = setup_state.get("setup_family")
        clone["setup_first_challenger_setup_score"] = setup_state.get("setup_score")
        clone["setup_first_challenger_drawdown_from_20d_high"] = setup_state.get("drawdown_from_20d_high")
        clone["setup_first_challenger_trend_return"] = setup_state.get("trend_return")

    if selected:
        clone["daily_selected"] = True
        clone["daily_eligible"] = True
        clone["selector_rank"] = rank
        clone["rank"] = rank
        clone["rank_overall"] = rank
        clone["first_cluster_flag"] = True
        reason = str(clone.get("initial_probe_block_reason") or "")
        if reason in _SELECTION_BLOCK_REASONS:
            clone["initial_probe_eligible"] = True
            clone["initial_probe_block_reason"] = None
            clone["mapping_block_reason"] = None
            clone["signal_state"] = "ACTIONABLE_SMALL_TRADE"
            clone["execution_tier"] = "initial_probe"
            clone["mapping_rule"] = "setup_first_selected_to_initial_probe"
        clone["setup_first_challenger_selected"] = True
        return clone

    clone["daily_selected"] = False
    clone["daily_eligible"] = False
    clone["first_cluster_flag"] = False
    clone["setup_first_challenger_selected"] = False
    if clone.get("initial_probe_eligible") is True or str(clone.get("signal_state") or "") == "ACTIONABLE_SMALL_TRADE":
        clone["initial_probe_eligible"] = False
        clone["initial_probe_block_reason"] = "not_daily_selected"
        clone["mapping_block_reason"] = "not_daily_selected"
        clone["signal_state"] = "WATCH"
        clone["execution_tier"] = "watch"
    return clone


def _selector_artifact_paths(artifact_dir: Path, start_date: str, end_date: str) -> list[Path]:
    paths = sorted((artifact_dir / "snapshots").glob("daily_selector_*.json"))
    root_paths = sorted(artifact_dir.glob("daily_selector_*.json"))
    all_paths = [*root_paths, *paths]
    out: list[Path] = []
    for path in all_paths:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        as_of = str(payload.get("as_of") or "")[:10]
        if start_date <= as_of <= end_date:
            out.append(path)
    return out


def _load_universe(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get("universe") if isinstance(payload, dict) else payload
    out: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        ticker = str(row.get("ticker") or "").upper()
        if ticker:
            out.append({**row, "ticker": ticker})
    return out


def _load_membership_timeline(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _membership_active(
    timeline: dict[str, Any] | None,
    ticker: str,
    day: str,
    mode: str,
) -> bool:
    if timeline is None:
        return True
    by_ticker = {
        str(row.get("ticker") or "").upper(): row
        for row in timeline.get("tickers") or []
        if isinstance(row, dict)
    }
    row = by_ticker.get(str(ticker or "").upper())
    if not row:
        return False
    starts = row.get("membership_start_by_mode") or {}
    start = starts.get(mode)
    return bool(start and str(start) <= day)


def _load_panel(path: Path) -> dict[str, list[dict[str, Any]]]:
    panel: dict[str, list[dict[str, Any]]] = defaultdict(list)
    with path.open() as handle:
        for row in csv.DictReader(handle):
            ticker = str(row.get("ticker") or "").upper()
            day = str(row.get("date") or "")[:10]
            close = row.get("close")
            if not ticker or not day or close in (None, ""):
                continue
            panel[ticker].append(
                {
                    "date": day,
                    "open": row.get("open") or close,
                    "high": row.get("high") or close,
                    "low": row.get("low") or close,
                    "close": close,
                    "volume": row.get("volume"),
                }
            )
    for rows in panel.values():
        rows.sort(key=lambda r: r["date"])
    return dict(panel)


def _trading_days(
    panel: dict[str, list[dict[str, Any]]],
    tickers: list[str],
    start_date: str,
    end_date: str,
) -> list[str]:
    counts: Counter[str] = Counter()
    ticker_set = {str(t).upper() for t in tickers}
    for ticker, rows in panel.items():
        if ticker not in ticker_set:
            continue
        for row in rows:
            day = str(row.get("date") or "")[:10]
            if start_date <= day <= end_date:
                counts[day] += 1
    # Require at least one third of the pool to have a bar to avoid sparse dates.
    min_count = max(1, len(ticker_set) // 3)
    return [day for day, count in sorted(counts.items()) if count >= min_count]


def _price_on(series: list[dict[str, Any]], day: str, field: str) -> float | None:
    for row in series:
        if str(row.get("date") or "")[:10] != day:
            continue
        try:
            value = float(row.get(field))
        except (TypeError, ValueError):
            return None
        return value if value > 0 else None
    return None


def _snapshot_generated_at(day: str) -> str:
    local = datetime.combine(datetime.fromisoformat(day).date(), time(15, 30), tzinfo=ET)
    return local.astimezone(UTC).isoformat()


def _snapshot_suffix(generated_at: str) -> str:
    ts = datetime.fromisoformat(generated_at)
    return ts.strftime("%H%M%S%f")


def _render_report_md(report: dict[str, Any]) -> str:
    lines = [
        "# Phase13 Setup-First Selector Challenger Runtime",
        "",
        f"- evidence_grade: `{report['evidence_grade']}`",
        f"- requested_window: `{report['requested_window']['start']}` -> `{report['requested_window']['end']}`",
        f"- available_selector_day_count: `{report['available_selector_day_count']}`",
        f"- artifact_file_count: `{report['artifact_file_count']}`",
        f"- top_n: `{report['top_n']}`",
        "",
        "Honest limits: " + report["honest_limits"],
        "",
        "## Available Days",
        "",
        ", ".join(f"`{day}`" for day in report["available_selector_days"]) or "_none_",
        "",
        "## Selected Setup Families",
        "",
    ]
    for family, count in report["selected_family_counts"].items():
        lines.append(f"- `{family}`: {count}")
    lines.extend(["", "## Next Command", "", f"```bash\n{report['next_command']}\n```", ""])
    return "\n".join(lines)


def main() -> None:
    args = _parse_args()
    report = build_setup_first_selector_challenger_runtime(
        source_runtime_dir=Path(args.source_runtime_dir),
        output_runtime_dir=Path(args.output_runtime_dir),
        daily_panel_path=Path(args.daily_panel),
        universe_path=Path(args.universe),
        start_date=args.start_date,
        end_date=args.end_date,
        top_n=args.top_n,
        supply_mode=args.supply_mode,
        membership_timeline_path=Path(args.membership_timeline) if args.membership_timeline else None,
        membership_mode=args.membership_mode,
    )
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
