#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import subprocess
import time as time_module
from dataclasses import replace
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from mypeice.agents.investment.shadow_live.candidates import build_phase13_candidates
from mypeice.agents.investment.shadow_live.daily_selector_artifact import write_live_daily_selector_artifact
from mypeice.agents.investment.shadow_live.lester_engine_profile import (
    LESTER_ENGINE_TIME_STOP_DAYS,
    lester_execution_gate,
    lester_shadow_live_config,
)
from mypeice.agents.investment.shadow_live.schwab_market_data import SchwabMarketDataAdapter
from scripts.build_buyday_entry_relaxation_audit import DEFAULT_OUTPUT_JSON, DEFAULT_OUTPUT_MD, _markdown, build_audit
from scripts.compare_buyday_entry_paper_challenger import (
    ANCHOR_FILE,
    DEFAULT_CHALLENGER_DIR,
    DEFAULT_OUTPUT_JSON as DEFAULT_COMPARISON_JSON,
    DEFAULT_OUTPUT_MD as DEFAULT_COMPARISON_MD,
    build_comparison,
    write_comparison,
)
from scripts.phase13_schwab_shadow_live import run_phase13_snapshot


ROOT = Path(__file__).resolve().parents[1]
BASELINE_DIR = ROOT / "runtime" / "shadow_live" / "phase13"
CHALLENGER_DIR = DEFAULT_CHALLENGER_DIR
ET = ZoneInfo("America/New_York")
COLLECTOR_LABEL = "com.mypeice.buyday-same-start"
COLLECTOR_STDOUT = ROOT / "runtime" / "logs" / "buyday_same_start_launchagent.log"
COLLECTOR_STDERR = ROOT / "runtime" / "logs" / "buyday_same_start_launchagent.err"
BASELINE_POLICY = {
    "lane": "lester_v0",
    "label": "Lester v0",
    "buyday_entry_engine": "vwap_only",
}
CHALLENGER_POLICY = {
    "lane": "lester_v1",
    "label": "Lester v1",
    "profile": "open_price_green_bar_rank2_no_chase_plus_buyday",
    "open_price_entry_filter": "green_bar_rank2_no_chase_bypass",
    "buyday_entry_engine": "vwap_or_green_reclaim",
    "green_reclaim_rank_limit": 2,
    "green_reclaim_reject_chasing": True,
}


def _relative_or_absolute(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _regular_session_now(ts: datetime) -> bool:
    et = ts.astimezone(ET)
    return et.weekday() < 5 and time(9, 30) <= et.time() <= time(16, 0)


def _regular_session_close(ts: datetime) -> datetime:
    et = ts.astimezone(ET)
    return et.replace(hour=16, minute=0, second=0, microsecond=0)


def _next_regular_session_open(ts: datetime, *, buffer_minutes: float = 0.0) -> datetime:
    et = ts.astimezone(ET)
    open_time = time(9, 30)
    candidate = et.replace(hour=open_time.hour, minute=open_time.minute, second=0, microsecond=0) + timedelta(
        minutes=max(0.0, float(buffer_minutes))
    )
    if et.weekday() < 5 and et < candidate:
        return candidate
    candidate = candidate + timedelta(days=1)
    while candidate.weekday() >= 5:
        candidate = candidate + timedelta(days=1)
    return candidate


def _seconds_until_regular_session_open(ts: datetime, *, buffer_minutes: float = 0.0) -> int:
    if _regular_session_now(ts):
        return 0
    return max(0, int((_next_regular_session_open(ts, buffer_minutes=buffer_minutes) - ts.astimezone(ET)).total_seconds()))


def _seconds_until_regular_session_close(ts: datetime) -> int:
    if not _regular_session_now(ts):
        return 0
    return max(0, int((_regular_session_close(ts) - ts.astimezone(ET)).total_seconds()))


def _read_anchor(path: Path) -> dict[str, Any] | None:
    anchor_path = path / ANCHOR_FILE
    payload = _read_json(anchor_path)
    return payload if isinstance(payload, dict) else None


def _collector_health() -> dict[str, Any]:
    health: dict[str, Any] = {
        "label": COLLECTOR_LABEL,
        "running": False,
        "pid": None,
        "launchctl_state": "unknown",
        "stdout_log": _relative_or_absolute(COLLECTOR_STDOUT),
        "stderr_log": _relative_or_absolute(COLLECTOR_STDERR),
        "stderr_bytes": COLLECTOR_STDERR.stat().st_size if COLLECTOR_STDERR.exists() else None,
    }
    try:
        result = subprocess.run(
            ["launchctl", "print", f"gui/{os.getuid()}/{COLLECTOR_LABEL}"],
            check=False,
            capture_output=True,
            text=True,
            timeout=3,
        )
    except Exception as exc:
        health["launchctl_state"] = "unavailable"
        health["error"] = str(exc)
        return health
    if result.returncode != 0:
        health["launchctl_state"] = "not_loaded"
        stderr = (result.stderr or "").strip()
        if stderr:
            health["error"] = stderr
        return health
    for raw_line in (result.stdout or "").splitlines():
        line = raw_line.strip()
        if line.startswith("state = "):
            health["launchctl_state"] = line.split("=", 1)[1].strip()
        elif line.startswith("pid = "):
            try:
                health["pid"] = int(line.split("=", 1)[1].strip())
            except ValueError:
                health["pid"] = line.split("=", 1)[1].strip()
    health["running"] = health.get("launchctl_state") in {"active", "running"} and health.get("pid") is not None
    return health


def _relaxation_audit_summary() -> dict[str, Any] | None:
    payload = _read_json(DEFAULT_OUTPUT_JSON)
    verdict = payload.get("verdict") if isinstance(payload, dict) else None
    if not isinstance(verdict, dict):
        return None
    return {
        "available": True,
        "artifact_path": _relative_or_absolute(DEFAULT_OUTPUT_JSON),
        "status": payload.get("status"),
        "best_policy": verdict.get("live_profile_sweep_best_policy"),
        "tested_windows": verdict.get("live_profile_sweep_tested_windows"),
        "positive_windows": verdict.get("live_profile_sweep_positive_windows"),
        "negative_windows": verdict.get("live_profile_sweep_negative_windows"),
        "min_return_pp_vs_current": verdict.get("live_profile_sweep_min_return_pp_vs_current"),
        "avg_return_pp_vs_current": verdict.get("live_profile_sweep_avg_return_pp_vs_current"),
        "max_return_pp_vs_current": verdict.get("live_profile_sweep_max_return_pp_vs_current"),
        "avg_confirmed_delta_vs_current": verdict.get("live_profile_sweep_avg_confirmed_delta_vs_current"),
        "avg_challenger_only_loss_count": verdict.get("live_profile_sweep_avg_challenger_only_loss_count"),
        "worst_challenger_only_episode_pnl": verdict.get("live_profile_sweep_worst_challenger_only_episode_pnl"),
        "note": verdict.get("live_profile_sweep_note"),
    }


def _ensure_anchor(path: Path, *, run_timestamp: datetime) -> dict[str, Any]:
    path.mkdir(parents=True, exist_ok=True)
    existing = _read_anchor(path)
    if existing and existing.get("comparison_start"):
        return {**existing, "created": False}
    anchor = {
        "comparison_start": run_timestamp.astimezone(timezone.utc).isoformat(),
        "started_at": run_timestamp.astimezone(timezone.utc).isoformat(),
        "reason": "first regular-session same-start buyday challenger observation",
        "baseline_dir": _relative_or_absolute(BASELINE_DIR),
        "challenger_dir": _relative_or_absolute(CHALLENGER_DIR),
        "challenger_profile": CHALLENGER_POLICY["profile"],
        "challenger_open_price_entry_filter": CHALLENGER_POLICY["open_price_entry_filter"],
        "created": True,
    }
    (path / ANCHOR_FILE).write_text(json.dumps(anchor, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return anchor


def _snapshot_summary(output_dir: Path, result: dict[str, Any]) -> dict[str, Any]:
    report = _read_json(output_dir / "shadow_daily_report.json")
    source = report or result or {}
    return {
        "output_dir": str(output_dir),
        "daily_verdict": source.get("daily_verdict"),
        "confirmed": source.get("buyday_entry_engine_confirmed"),
        "blocked": source.get("buyday_entry_engine_blocked"),
        "paper_trades_opened": source.get("paper_trades_opened"),
        "paper_trades_closed": source.get("paper_trades_closed"),
        "buyday_entry_engine": source.get("buyday_entry_engine"),
        "open_price_entry_filter": source.get("open_price_entry_filter"),
        "green_reclaim_rank_limit": source.get("green_reclaim_rank_limit"),
        "green_reclaim_reject_chasing": source.get("green_reclaim_reject_chasing"),
    }


def run_same_start_observation(
    *,
    limit: int = 5,
    include_diagnostics: bool = True,
    engine_role: str = "rotation",
    allow_closed_session: bool = False,
    run_timestamp: datetime | None = None,
) -> dict[str, Any]:
    run_timestamp = run_timestamp or datetime.now(timezone.utc)
    run_timestamp = run_timestamp.astimezone(timezone.utc) if run_timestamp.tzinfo else run_timestamp.replace(tzinfo=timezone.utc)
    if not allow_closed_session and not _regular_session_now(run_timestamp):
        readiness = build_status(now=run_timestamp)
        return {
            "status": "skipped",
            "reason": "outside_regular_session",
            "run_timestamp": run_timestamp.isoformat(),
            "next_observation_time": readiness.get("next_observation_time"),
            "next_action": "Run this after the US market opens, or pass --allow-closed-session for a wiring smoke test.",
            "readiness": readiness,
        }

    from mypeice.api import main as api_main
    from mypeice.agents.investment.shadow_live.opportunity_state_snapshot_artifacts import (
        build_snapshot_report,
        write_snapshot_report,
    )

    run_as_of = run_timestamp.astimezone(ET).date()
    scorecard_refresh = api_main._ensure_shadow_live_scorecard_fresh(as_of=run_as_of)
    opportunity_snapshot = build_snapshot_report()
    write_snapshot_report(opportunity_snapshot)
    candidate_result = build_phase13_candidates(
        limit=max(1, min(int(limit), 20)),
        include_diagnostics=include_diagnostics,
        current_universe=api_main._CURRENT_UNIVERSE_PATH,
        selector_mode=api_main.PHASE12E_OLD_SATURATION_CAP_V2_SELECTOR,
        selector_lock_path=BASELINE_DIR / "phase12e_old_saturation_cap_v2_selector_lock.json",
        as_of=run_as_of,
        emit_selection_trace=True,
        opportunity_state_snapshot=opportunity_snapshot,
    )
    selector_artifact_path = write_live_daily_selector_artifact(
        candidate_result,
        BASELINE_DIR,
        selector_model=candidate_result.get("selector_model", "phase12e_3d_top3"),
    )
    candidates_path = BASELINE_DIR / "phase13_candidates.json"
    candidates_path.write_text(json.dumps(candidate_result["candidates"], indent=2, sort_keys=True) + "\n", encoding="utf-8")

    market_data_client = SchwabMarketDataAdapter(api_main._schwab_market_data_client)
    config = replace(lester_shadow_live_config(), engine_role=engine_role)
    baseline = run_phase13_snapshot(
        candidates=candidate_result["candidates"],
        market_data_client=market_data_client,
        output_dir=BASELINE_DIR,
        run_timestamp=run_timestamp,
        config=config,
        execution_gate=lester_execution_gate(),
        time_stop_days=LESTER_ENGINE_TIME_STOP_DAYS,
        buyday_entry_engine="vwap_only",
        atr_proxy_challenger="observe",
        pp_conditioned_challenger="observe",
        trigger_source="buyday_same_start_observation",
    )
    anchor = _ensure_anchor(CHALLENGER_DIR, run_timestamp=run_timestamp)
    challenger = run_phase13_snapshot(
        candidates=candidate_result["candidates"],
        market_data_client=market_data_client,
        output_dir=CHALLENGER_DIR,
        run_timestamp=run_timestamp,
        config=config,
        execution_gate=lester_execution_gate(),
        time_stop_days=LESTER_ENGINE_TIME_STOP_DAYS,
        buyday_entry_engine="vwap_or_green_reclaim",
        open_price_entry_filter="green_bar_rank2_no_chase_bypass",
        green_reclaim_rank_limit=2,
        green_reclaim_reject_chasing=True,
        atr_proxy_challenger="observe",
        pp_conditioned_challenger="observe",
        trigger_source="buyday_same_start_observation",
    )
    comparison = build_comparison(
        baseline_dir=BASELINE_DIR,
        challenger_dir=CHALLENGER_DIR,
        require_anchor=True,
    )
    write_comparison(comparison, output_json=DEFAULT_COMPARISON_JSON, output_md=DEFAULT_COMPARISON_MD)
    audit = build_audit()
    DEFAULT_OUTPUT_JSON.write_text(json.dumps(audit, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    DEFAULT_OUTPUT_MD.write_text(_markdown(audit), encoding="utf-8")
    return {
        "status": "updated",
        "run_timestamp": run_timestamp.isoformat(),
        "candidate_summary": {
            "candidate_count": candidate_result.get("candidate_count"),
            "skipped_count": candidate_result.get("skipped_count"),
            "source": candidate_result.get("source"),
            "daily_selector_artifact": str(selector_artifact_path),
            "candidates_json": str(candidates_path),
            "scorecard_refresh": scorecard_refresh,
        },
        "baseline": _snapshot_summary(BASELINE_DIR, baseline),
        "challenger": _snapshot_summary(CHALLENGER_DIR, challenger),
        "same_start_comparison": {
            "anchor": anchor,
            "comparison_start": comparison.get("comparison_start"),
            "comparison_start_source": comparison.get("comparison_start_source"),
            "interpretation": comparison.get("interpretation"),
            "deltas": comparison.get("deltas"),
            "latest_blockers": comparison.get("latest_blockers"),
            "latest_buyday_bottlenecks": comparison.get("latest_buyday_bottlenecks"),
            "promotion_gate": comparison.get("promotion_gate"),
        },
    }


def build_status(*, now: datetime | None = None, open_buffer_minutes: float = 6.0) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    now = now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
    anchor = _read_anchor(CHALLENGER_DIR)
    comparison = build_comparison(
        baseline_dir=BASELINE_DIR,
        challenger_dir=CHALLENGER_DIR,
        require_anchor=True,
    )
    baseline_report = _read_json(BASELINE_DIR / "shadow_daily_report.json")
    challenger_report = _read_json(CHALLENGER_DIR / "shadow_daily_report.json")
    regular_session = _regular_session_now(now)
    next_observation = (
        now.astimezone(ET)
        if regular_session
        else _next_regular_session_open(now, buffer_minutes=open_buffer_minutes)
    )
    return {
        "status": "ready_for_collection" if regular_session else "waiting_for_regular_session",
        "now": now.isoformat(),
        "regular_session": regular_session,
        "next_observation_time": next_observation.isoformat(),
        "wait_seconds": 0 if regular_session else _seconds_until_regular_session_open(
            now,
            buffer_minutes=open_buffer_minutes,
        ),
        "baseline_dir": _relative_or_absolute(BASELINE_DIR),
        "challenger_dir": _relative_or_absolute(CHALLENGER_DIR),
        "policy_contract": {
            "comparison": "same_start_buyday_entry_policy_race",
            "baseline": BASELINE_POLICY,
            "challenger": CHALLENGER_POLICY,
            "broker_order_mutation": False,
        },
        "anchor": {
            "exists": bool(anchor and anchor.get("comparison_start")),
            "comparison_start": (anchor or {}).get("comparison_start"),
            "source_file": _relative_or_absolute(CHALLENGER_DIR / ANCHOR_FILE),
        },
        "latest_reports": {
            "baseline_run_id": baseline_report.get("run_id"),
            "baseline_daily_verdict": baseline_report.get("daily_verdict"),
            "challenger_run_id": challenger_report.get("run_id"),
            "challenger_daily_verdict": challenger_report.get("daily_verdict"),
        },
        "same_start_comparison": {
            "comparison_start": comparison.get("comparison_start"),
            "comparison_start_source": comparison.get("comparison_start_source"),
            "interpretation": comparison.get("interpretation"),
            "deltas": comparison.get("deltas"),
            "latest_blockers": comparison.get("latest_blockers"),
            "latest_buyday_bottlenecks": comparison.get("latest_buyday_bottlenecks"),
            "promotion_gate": comparison.get("promotion_gate"),
        },
        "relaxation_audit": _relaxation_audit_summary(),
        "collector": _collector_health(),
        "recommended_command": (
            "PYTHONPATH=.:src .venv/bin/python "
            "scripts/run_buyday_entry_same_start_observation.py --wait-until-open --repeat-until-close"
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run same-start v0 vs green_rank2_no_chase paper observation.")
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--engine-role", choices=("rotation", "hold_primary_defensive"), default="rotation")
    parser.add_argument("--no-diagnostics", action="store_true")
    parser.add_argument(
        "--allow-closed-session",
        action="store_true",
        help="Allow after-hours smoke runs. Do not use the result as paper-performance evidence.",
    )
    parser.add_argument(
        "--wait-until-open",
        action="store_true",
        help="If outside regular session, wait until the next open plus --open-buffer-minutes before running.",
    )
    parser.add_argument(
        "--open-buffer-minutes",
        type=float,
        default=6.0,
        help="Minutes after 9:30 ET to wait before the first observation, so a completed 5m bar can exist.",
    )
    parser.add_argument(
        "--repeat-until-close",
        action="store_true",
        help="After the first run, keep collecting same-start observations until the 16:00 ET close.",
    )
    parser.add_argument("--interval-minutes", type=float, default=30.0)
    parser.add_argument("--max-runs", type=int, default=0, help="Optional cap for repeat mode; 0 means no cap.")
    parser.add_argument("--status-only", action="store_true", help="Print read-only readiness/status and exit.")
    args = parser.parse_args()
    if args.status_only:
        print(json.dumps(build_status(open_buffer_minutes=args.open_buffer_minutes), indent=2, default=str, sort_keys=True))
        return
    if args.wait_until_open and not args.allow_closed_session:
        wait_seconds = _seconds_until_regular_session_open(
            datetime.now(timezone.utc),
            buffer_minutes=args.open_buffer_minutes,
        )
        if wait_seconds > 0:
            print(json.dumps({
                "status": "waiting_for_regular_session",
                "wait_seconds": wait_seconds,
                "next_observation_time": _next_regular_session_open(
                    datetime.now(timezone.utc),
                    buffer_minutes=args.open_buffer_minutes,
                ).isoformat(),
            }, indent=2, sort_keys=True), flush=True)
            time_module.sleep(wait_seconds)
    interval_seconds = max(60, int(float(args.interval_minutes) * 60))
    results = []
    run_count = 0
    while True:
        result = run_same_start_observation(
            limit=args.limit,
            include_diagnostics=not args.no_diagnostics,
            engine_role=args.engine_role,
            allow_closed_session=args.allow_closed_session,
        )
        print(json.dumps(result, indent=2, default=str, sort_keys=True), flush=True)
        results.append(result)
        run_count += 1
        if not args.repeat_until_close:
            break
        if args.max_runs and run_count >= args.max_runs:
            break
        if not _regular_session_now(datetime.now(timezone.utc)):
            break
        sleep_seconds = min(interval_seconds, _seconds_until_regular_session_close(datetime.now(timezone.utc)))
        if sleep_seconds <= 0:
            break
        print(json.dumps({
            "status": "waiting_for_next_same_start_observation",
            "sleep_seconds": sleep_seconds,
            "completed_runs": run_count,
        }, indent=2, sort_keys=True), flush=True)
        time_module.sleep(sleep_seconds)


if __name__ == "__main__":
    main()
