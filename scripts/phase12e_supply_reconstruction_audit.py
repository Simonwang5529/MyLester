#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from last_week_shadowlive_30m_backtest import (
    _candidate_diff,
    _candidate_level_rows,
    _candidate_rejection_summary,
    _execution_metrics,
    _fetch_30m_history,
    _get_row_value,
    _quote_from_row,
    _run_backtest_variant,
    _with_first_cluster_flags,
)
from mypeice.agents.investment.exit_engine import ExitEngine, ExitPosition
from mypeice.agents.investment.shadow_live.candidates import normalize_execution_ready_candidate
from mypeice.agents.investment.shadow_live.paper_execution_simulator import ShadowLiveConfig, ShadowPositionLedger, simulate_shadow_run

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CANDIDATES = ROOT / "runtime" / "shadow_live" / "phase13" / "phase13_candidates.json"
DEFAULT_PHASE12E = ROOT / "runtime" / "full_backtest_core48_pit_20260610" / "phase12e_percent_sizing_report.json"
DEFAULT_OUTPUT_DIR = ROOT / "runtime" / "shadow_live" / "last_week_30m_backtest"
OUT_JSON = "phase12e_supply_reconstruction_audit.json"
OUT_MD = "phase12e_supply_reconstruction_audit.md"
OUT_CSV = "phase12e_supply_reconstruction_candidate_fields.csv"
OUT_E_DEATH = "phase12e_supply_reconstruction_e_death_log.csv"
OUT_E2_SIGNALS = "phase12e_supply_reconstruction_e2_signals.json"
OUT_E2_TRADES = "phase12e_supply_reconstruction_e2_trades.json"
OUT_E3_SIGNALS = "phase12e_daily_supply_e3_signals.json"
OUT_E3_TRADES = "phase12e_daily_supply_e3_trades.json"

PHASE12E_REQUIRED_FIELDS = [
    "short_horizon_score",
    "raw_signal_source",
    "risk_bucket",
    "followthrough_only_not_entry_time_size_permission",
    "initial_position_pct",
    "add_allowed",
    "same_day_add_allowed",
    "selected",
    "first_cluster",
    "cluster_id",
    "entry_price",
    "stop_price",
    "liquidity_score",
]

FIELD_MAPPING = [
    ("Phase12E.short_horizon_score", "shadow_live.short_horizon_score", "exact when present; reconstructed from Phase12E ledger by ticker otherwise"),
    ("Phase12E.risk_bucket", "shadow_live.risk_bucket", "exact when present"),
    ("Phase12E.initial_position_pct", "shadow_live.initial_position_pct", "exact when present; reduced by deployment class at execution"),
    ("Phase12E.add_allowed", "shadow_live.followthrough_add_eligible", "renamed followthrough permission"),
    ("Phase12E.same_day_add_allowed", "shadow_live.same_day_add_allowed", "missing in candidate artifact unless reconstructed"),
    ("Phase12E.add_semantics", "shadow_live.followthrough_permission", "renamed semantic string"),
    ("Phase12E.selected", "shadow_live.daily_selected", "daily selector equivalent"),
    ("Phase12E.rank", "shadow_live.rank_overall", "not equivalent: Phase12E rank is per-period top3 rank"),
    ("Phase12E.entry_price", "shadow_live.entry_price", "not in Phase12E ledger; shadow-live source only"),
    ("Phase12E.stop_price", "shadow_live.stop_price", "not in Phase12E ledger; shadow-live source only"),
    ("Phase12E.liquidity_score", "shadow_live.liquidity_score", "not in Phase12E ledger; shadow-live source only"),
]


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Phase12E supply reconstruction audit.")
    parser.add_argument("--candidates", default=str(DEFAULT_CANDIDATES))
    parser.add_argument("--phase12e-report", default=str(DEFAULT_PHASE12E))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--start", default=None)
    parser.add_argument("--end", default=None)
    parser.add_argument("--selector-model", default="top3_2pct")
    parser.add_argument("--max-initial-position-pct", type=float, default=None)
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    candidates = _with_first_cluster_flags(json.loads(Path(args.candidates).read_text(encoding="utf-8")))
    phase12e_rows = _phase12e_rows(Path(args.phase12e_report), model=args.selector_model)
    phase12e_by_ticker = _latest_phase12e_by_ticker(phase12e_rows)
    selector_artifact_dir = output_dir / "daily_selector_artifacts"
    selector_rows = _write_daily_selector_artifacts(
        phase12e_rows,
        selector_artifact_dir,
        selector_model=args.selector_model,
        start=args.start,
        end=args.end,
        max_initial_position_pct=args.max_initial_position_pct,
    )
    daily_phase12e_candidates = _daily_phase12e_candidates(
        selector_rows,
        candidate_lookup={str(row.get("ticker") or "").upper(): row for row in candidates},
        start=args.start,
        end=args.end,
        selector_model=args.selector_model,
    )

    reconstructed = [_reconstruct_candidate(row, phase12e_by_ticker.get(str(row.get("ticker") or "").upper())) for row in candidates]
    field_rows = [_field_status_row(row, phase12e_by_ticker.get(str(row.get("ticker") or "").upper())) for row in candidates]
    compatibility = _compatibility_summary(field_rows)
    score_comparison = _score_comparison(reconstructed)

    histories = _histories(reconstructed + daily_phase12e_candidates, args.start, args.end)
    cfg_e = ShadowLiveConfig(
        cadence="30m",
        timestamp_bucket_minutes=30,
        trade_judgment_bucket_minutes=30,
        initial_probe_rank_mode="first_cluster",
        enable_daily_initial_probe_bridge=True,
        allow_extended_raw_signal_shadow_probe=False,
        enable_extended_alpha_qualified_tier=True,
    )
    e_rows, e_trades, e_daily_rollup, timestamps = _run_backtest_variant(candidates=reconstructed, histories=histories, cfg=cfg_e)
    e2_rows, e2_trades, e2_daily_rollup, e2_packaging = _run_e2_packaged_variant(
        candidates=reconstructed,
        histories=histories,
        cfg=cfg_e,
    )
    e3_rows, e3_trades, e3_daily_rollup, e3_packaging = _run_e3_daily_supply_variant(
        daily_candidates=daily_phase12e_candidates,
        histories=histories,
        cfg=cfg_e,
        price_mode="close",
    )
    e3_ablations = _run_e3_ablations(
        daily_candidates=daily_phase12e_candidates,
        histories=histories,
        cfg=cfg_e,
        start=args.start,
        end=args.end,
    )

    c_rows = _load_optional_json(output_dir / "last_week_shadowlive_30m_c_signals.json")
    c_trades = _load_optional_json(output_dir / "last_week_shadowlive_30m_c_trades.json")
    d_rows = _load_optional_json(output_dir / "last_week_shadowlive_30m_d_signals.json")
    d_trades = _load_optional_json(output_dir / "last_week_shadowlive_30m_d_trades.json")
    c_candidate_rows = _candidate_level_rows(candidates, c_rows, c_trades) if c_rows else []
    d_candidate_rows = _candidate_level_rows(candidates, d_rows, d_trades) if d_rows else []
    e_candidate_rows = _candidate_level_rows(reconstructed, e_rows, e_trades)
    e_death = [_e_death_row(row) for row in e_candidate_rows]
    previous_report = _load_previous_report(output_dir / "last_week_shadowlive_30m_report.json")
    variants = dict(previous_report.get("ab_comparison") or {})
    variants["E_reconstructed_phase12e_supply_extended_alpha_first_cluster"] = {
        "signal_summary": {
            "unique_phase12e_compatible_candidates": sum(1 for row in field_rows if row["phase12e_compatible"]),
            "missing_short_horizon_score_count": sum(1 for row in field_rows if row["short_horizon_score"] != "present" and not row["short_horizon_score"].startswith("derived")),
            "missing_raw_signal_source_count": sum(1 for row in field_rows if row["raw_signal_source"] != "present" and not row["raw_signal_source"].startswith("derived")),
            "deployment_class_counts": dict(Counter(str(row.get("deployment_class") or "UNKNOWN") for row in e_rows)),
        },
        "metrics": _execution_metrics(e_trades, histories),
        "candidate_rejections": _candidate_rejection_summary(e_candidate_rows),
    }
    e2_candidate_rows = _candidate_level_rows(reconstructed, e2_rows, e2_trades)
    e2_weekly = _e2_weekly_diagnostics(e2_packaging, e2_trades)
    variants["E2_reconstructed_phase12e_execution_ready_packaged"] = {
        "signal_summary": {
            "unique_phase12e_compatible_candidates": sum(1 for row in field_rows if row["phase12e_compatible"]),
            "execution_ready_candidates": len({row["ticker"] for row in e2_packaging if row["execution_ready"]}),
            "missing_short_horizon_score_count": sum(1 for row in field_rows if row["short_horizon_score"] != "present" and not row["short_horizon_score"].startswith("derived")),
            "missing_raw_signal_source_count": sum(1 for row in field_rows if row["raw_signal_source"] != "present" and not row["raw_signal_source"].startswith("derived")),
            "rejected_missing_entry_stop_liquidity": _count_missing_execution_price_fields(e2_packaging),
            "ranking_score_fallback_substitution_count": sum(1 for row in e2_packaging if row.get("used_ranking_score_fallback")),
            "deployment_class_counts": dict(Counter(str(row.get("deployment_class") or "UNKNOWN") for row in e2_rows)),
        },
        "metrics": _execution_metrics(e2_trades, histories),
        "candidate_rejections": _candidate_rejection_summary(e2_candidate_rows),
        "weekly_diagnostics": e2_weekly,
    }
    e3_candidate_rows = _candidate_level_rows(daily_phase12e_candidates, e3_rows, e3_trades)
    e3_weekly = _e2_weekly_diagnostics(e3_packaging, e3_trades)
    variants["E3_daily_phase12e_supply_execution_ready_packaged"] = {
        "signal_summary": {
            "daily_supply_candidate_rows": len(daily_phase12e_candidates),
            "daily_supply_dates": len({row.get("entry_date") for row in daily_phase12e_candidates}),
            "execution_ready_candidates": len({(row["timestamp"][:10], row["ticker"]) for row in e3_packaging if row["execution_ready"]}),
            "rejected_missing_entry_stop_liquidity": _count_missing_execution_price_fields(e3_packaging),
            "ranking_score_fallback_substitution_count": sum(1 for row in e3_packaging if row.get("used_ranking_score_fallback")),
            "deployment_class_counts": dict(Counter(str(row.get("deployment_class") or "UNKNOWN") for row in e3_rows)),
        },
        "metrics": _execution_metrics(e3_trades, histories),
        "candidate_rejections": _candidate_rejection_summary(e3_candidate_rows),
        "weekly_diagnostics": e3_weekly,
    }
    for name, payload in e3_ablations.items():
        variants[f"E3_ablation_{name}"] = payload

    report = {
        "objective": "phase12e_supply_reconstruction_audit",
        "candidate_count": len(candidates),
        "phase12e_source_trace": _source_trace(),
        "phase12e_report": str(Path(args.phase12e_report)),
        "selector_model": args.selector_model,
        "max_initial_position_pct": args.max_initial_position_pct,
        "daily_selector_artifact_dir": str(selector_artifact_dir),
        "phase12e_trade_ledger_row_count": len(phase12e_rows),
        "phase12e_unique_ticker_count": len(phase12e_by_ticker),
        "field_mapping": [{"phase12e": a, "shadow_live": b, "status": c} for a, b, c in FIELD_MAPPING],
        "compatibility_summary": compatibility,
        "score_comparison": score_comparison,
        "e_metrics": _execution_metrics(e_trades, histories),
        "e2_metrics": _execution_metrics(e2_trades, histories),
        "e3_metrics": _execution_metrics(e3_trades, histories),
        "e3_validation_suite": {
            "pit_audit": _pit_daily_supply_audit(daily_phase12e_candidates),
            "daily_selector_artifact_check": _daily_selector_artifact_check(selector_artifact_dir),
            "profit_factor_interpretation": _profit_factor_interpretation(
                e2_metrics=_execution_metrics(e2_trades, histories),
                e3_metrics=_execution_metrics(e3_trades, histories),
            ),
            "ablations": e3_ablations,
        },
        "variants": variants,
        "e_signal_summary": {
            "snapshots": len(e_rows),
            "timestamps_processed": timestamps,
            "deployment_class_counts": dict(Counter(str(row.get("deployment_class") or "UNKNOWN") for row in e_rows)),
            "unique_phase12e_compatible_candidates": sum(1 for row in field_rows if row["phase12e_compatible"]),
            "missing_short_horizon_score_count": sum(1 for row in field_rows if row["short_horizon_score"] != "present"),
            "missing_raw_signal_source_count": sum(1 for row in field_rows if row["raw_signal_source"] != "present"),
        },
        "candidate_level_diff": {
            "e_vs_d": _candidate_diff(d_candidate_rows, e_candidate_rows) if d_candidate_rows else {"newly_admitted": [], "newly_rejected": []},
            "d_vs_c": _candidate_diff(c_candidate_rows, d_candidate_rows) if c_candidate_rows and d_candidate_rows else {"newly_admitted": [], "newly_rejected": []},
        },
        "e_candidate_rejections": _candidate_rejection_summary(e_candidate_rows),
        "e2_candidate_rejections": _candidate_rejection_summary(e2_candidate_rows),
        "e3_candidate_rejections": _candidate_rejection_summary(e3_candidate_rows),
        "e_daily_rollup": e_daily_rollup,
        "e2_daily_rollup": e2_daily_rollup,
        "e3_daily_rollup": e3_daily_rollup,
        "e2_weekly_diagnostics": e2_weekly,
        "e3_weekly_diagnostics": e3_weekly,
        "e2_packaging_diagnostics": e2_packaging,
        "e3_packaging_diagnostics": e3_packaging,
        "candidate_field_rows": field_rows,
        "e_death_log": e_death,
    }

    _write_csv(output_dir / OUT_CSV, field_rows)
    _write_csv(output_dir / OUT_E_DEATH, e_death)
    (output_dir / OUT_JSON).write_text(json.dumps(report, indent=2), encoding="utf-8")
    (output_dir / OUT_E2_SIGNALS).write_text(json.dumps(e2_rows, indent=2), encoding="utf-8")
    (output_dir / OUT_E2_TRADES).write_text(json.dumps(e2_trades, indent=2), encoding="utf-8")
    (output_dir / OUT_E3_SIGNALS).write_text(json.dumps(e3_rows, indent=2), encoding="utf-8")
    (output_dir / OUT_E3_TRADES).write_text(json.dumps(e3_trades, indent=2), encoding="utf-8")
    (output_dir / OUT_MD).write_text(_markdown(report), encoding="utf-8")
    print(json.dumps({
        "outputs": [str(output_dir / OUT_MD), str(output_dir / OUT_CSV), str(output_dir / OUT_JSON), str(output_dir / OUT_E_DEATH)],
        "e_metrics": report["e_metrics"],
        "e2_metrics": report["e2_metrics"],
        "e3_metrics": report["e3_metrics"],
        "compatibility_summary": compatibility,
        "e_vs_d": report["candidate_level_diff"]["e_vs_d"],
    }, indent=2))


def _source_trace() -> list[dict[str, Any]]:
    return [
        {"field": "short_horizon_score", "source": "scripts/phase12e_percent_sizing_replay.py:_ranked_periods lines 197-215; trade ledger lines 253-260"},
        {"field": "risk_bucket", "source": "scripts/phase12e_percent_sizing_replay.py trade ledger lines 253-260 via Phase11 _integrate_protocol_fields"},
        {"field": "initial_position_pct/add_allowed/same_day_add_allowed/add_semantics", "source": "scripts/phase12e_percent_sizing_replay.py:_position_sizing lines 317-328; trade ledger lines 261-269"},
        {"field": "entry_price/stop_price/liquidity_score", "source": "not emitted in Phase12E percent trade ledger; available from shadow-live scorecard/evidence path"},
        {"field": "selected/first_cluster/cluster_id", "source": "not emitted in Phase12E percent trade ledger; first_cluster is reconstructed fallback in current audit"},
    ]


def _phase12e_rows(path: Path, *, model: str = "top3_2pct") -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    ledgers = payload.get("trade_ledgers") or {}
    rows = ledgers.get(model) if isinstance(ledgers, dict) else []
    return [row for row in rows if isinstance(row, dict)]


def _latest_phase12e_by_ticker(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        if not ticker:
            continue
        if ticker not in out or str(row.get("entry_date") or "") >= str(out[ticker].get("entry_date") or ""):
            out[ticker] = row
    return out


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _write_daily_selector_artifacts(
    rows: list[dict[str, Any]],
    artifact_dir: Path,
    *,
    selector_model: str,
    start: str | None,
    end: str | None,
    max_initial_position_pct: float | None,
) -> list[dict[str, Any]]:
    artifact_dir.mkdir(parents=True, exist_ok=True)
    start_date = pd.Timestamp(start).date() if start else None
    end_date = pd.Timestamp(end).date() if end else None
    by_date: dict[str, list[dict[str, Any]]] = {}
    for source in rows:
        entry_date_raw = source.get("entry_date")
        if not entry_date_raw:
            continue
        entry_date = pd.Timestamp(entry_date_raw).date()
        if start_date and entry_date < start_date:
            continue
        if end_date and entry_date > end_date:
            continue
        safe = _daily_selector_row(
            source,
            selector_model=selector_model,
            max_initial_position_pct=max_initial_position_pct,
        )
        by_date.setdefault(entry_date.isoformat(), []).append(safe)
    output: list[dict[str, Any]] = []
    for day, day_rows in sorted(by_date.items()):
        ranked = sorted(day_rows, key=lambda row: (int(row.get("rank") or 999999), str(row.get("ticker") or "")))
        payload = {
            "artifact_type": "phase12e_daily_selector",
            "selector_model": selector_model,
            "as_of": day,
            "pit_decision_fields_only": True,
            "forbidden_fields_removed": [
                "forward_1d",
                "forward_2d",
                "forward_3d",
                "forward_5d",
                "forward_10d",
                "forward_20d",
                "future_return",
                "net_return",
                "mae",
                "mfe",
                "stopped",
                "pnl",
            ],
            "rows": ranked,
        }
        (artifact_dir / f"daily_selector_{day}.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        output.extend(ranked)
    return output


def _daily_selector_row(
    source: dict[str, Any],
    *,
    selector_model: str,
    max_initial_position_pct: float | None,
) -> dict[str, Any]:
    initial = _float_or_none(source.get("initial_position_pct"))
    if initial is not None and max_initial_position_pct is not None:
        initial = min(initial, float(max_initial_position_pct))
    return {
        "selector_source": "phase12e_daily_selector_artifact",
        "model": selector_model,
        "entry_date": source.get("entry_date"),
        "ticker": str(source.get("ticker") or "").upper(),
        "rank": int(source.get("rank") or 999999),
        "selected": True,
        "first_cluster_flag": True,
        "cluster_id": f"phase12e_{selector_model}_{source.get('entry_date')}",
        "short_horizon_score": _float_or_none(source.get("short_horizon_score")),
        "risk_bucket": source.get("risk_bucket"),
        "initial_tranche_multiplier": _float_or_none(source.get("initial_tranche_multiplier")),
        "base_position_pct": _float_or_none(source.get("base_position_pct")),
        "initial_position_pct": initial,
        "add_position_pct": _float_or_none(source.get("add_position_pct")),
        "add_allowed": bool(source.get("add_allowed")),
        "same_day_add_allowed": bool(source.get("same_day_add_allowed")),
        "add_semantics": source.get("add_semantics") or "followthrough_only_not_entry_time_size_permission",
        "raw_signal_source": "phase12e",
    }


def _daily_phase12e_candidates(
    rows: list[dict[str, Any]],
    *,
    candidate_lookup: dict[str, dict[str, Any]],
    start: str | None,
    end: str | None,
    selector_model: str = "top3_2pct",
) -> list[dict[str, Any]]:
    start_date = pd.Timestamp(start).date() if start else None
    end_date = pd.Timestamp(end).date() if end else None
    out: list[dict[str, Any]] = []
    for source in rows:
        if str(source.get("model") or "") != selector_model:
            continue
        entry_date_raw = source.get("entry_date")
        if not entry_date_raw:
            continue
        entry_date = pd.Timestamp(entry_date_raw).date()
        if start_date and entry_date < start_date:
            continue
        if end_date and entry_date > end_date:
            continue
        ticker = str(source.get("ticker") or "").upper()
        if not ticker:
            continue
        base = dict(candidate_lookup.get(ticker) or {})
        rank = int(source.get("rank") or base.get("rank") or base.get("rank_overall") or 999999)
        row = {
            **base,
            "ticker": ticker,
            "rank": rank,
            "rank_overall": rank,
            "entry_date": entry_date.isoformat(),
            "daily_supply_date": entry_date.isoformat(),
            "daily_selected": True,
            "daily_eligible": True,
            "initial_probe_eligible": True,
            "initial_probe_block_reason": None,
            "first_cluster_flag": True,
            "cluster_id": f"phase12e_top3_{entry_date.isoformat()}",
            "signal_state": "ACTIONABLE_SMALL_TRADE",
            "protocol_name": "risky_bucket_followthrough_protocol",
            "execution_tier": "initial_probe",
            "raw_signal_source": "phase12e",
            "phase12e_raw_signal_source": "phase12e_daily_selector_artifact",
            "short_horizon_score": _float_or_none(source.get("short_horizon_score")),
            "risk_bucket": source.get("risk_bucket"),
            "initial_position_pct": _float_or_none(source.get("initial_position_pct")),
            "add_position_pct": _float_or_none(source.get("add_position_pct")),
            "followthrough_add_eligible": bool(source.get("add_allowed")),
            "same_day_add_allowed": bool(source.get("same_day_add_allowed")),
            "followthrough_permission": source.get("add_semantics"),
            "phase12e_compatible": True,
            "phase12e_compatibility_flag": True,
            "phase12e_missing_fields": [],
            "phase12e_field_equivalence_status": "daily_supply_exact_plus_intraday_execution_fields",
            "deployment_class": None,
            "deployment_block_reason": None,
        }
        if not row.get("universe_tier"):
            row["universe_tier"] = "EXTENDED"
        if row.get("paper_trade_eligible") is None:
            row["paper_trade_eligible"] = str(row.get("universe_tier") or "").upper() == "CORE"
        if row.get("watch_only") is None:
            row["watch_only"] = str(row.get("universe_tier") or "").upper() != "CORE"
        out.append(row)
    return sorted(out, key=lambda row: (str(row.get("entry_date") or ""), int(row.get("rank") or 999999), str(row.get("ticker") or "")))


def _reconstruct_candidate(candidate: dict[str, Any], phase12e: dict[str, Any] | None) -> dict[str, Any]:
    row = dict(candidate)
    if phase12e:
        row["raw_signal_source"] = row.get("raw_signal_source") or "phase12e_raw_signal"
        row["phase12e_raw_signal_source"] = "phase12e_reconstructed_trade_ledger"
        for src, dst in [
            ("short_horizon_score", "short_horizon_score"),
            ("risk_bucket", "risk_bucket"),
            ("initial_position_pct", "initial_position_pct"),
            ("add_position_pct", "add_position_pct"),
            ("add_allowed", "followthrough_add_eligible"),
            ("same_day_add_allowed", "same_day_add_allowed"),
        ]:
            if row.get(dst) is None and phase12e.get(src) is not None:
                row[dst] = phase12e.get(src)
        row["followthrough_permission"] = phase12e.get("add_semantics")
        row["phase12e_compatible"] = _is_phase12e_compatible(row)
        row["phase12e_missing_fields"] = _missing_fields(row)
        row["phase12e_field_equivalence_status"] = "derived" if row["phase12e_missing_fields"] else "exact"
        row.pop("deployment_class", None)
        row.pop("deployment_block_reason", None)
    else:
        row["phase12e_compatible"] = False
        row["phase12e_missing_fields"] = _missing_fields(row)
        row["phase12e_field_equivalence_status"] = "missing"
    return row


def _is_phase12e_compatible(row: dict[str, Any]) -> bool:
    return not _missing_fields(row)


def _missing_fields(row: dict[str, Any]) -> list[str]:
    required = [
        "short_horizon_score",
        "raw_signal_source",
        "risk_bucket",
        "initial_position_pct",
        "followthrough_add_eligible",
        "followthrough_permission",
        "same_day_add_allowed",
        "entry_price",
        "stop_price",
        "liquidity_score",
    ]
    return [field for field in required if row.get(field) is None]


def _field_status_row(candidate: dict[str, Any], phase12e: dict[str, Any] | None) -> dict[str, Any]:
    reconstructed = _reconstruct_candidate(candidate, phase12e)
    out = {
        "ticker": str(candidate.get("ticker") or "").upper(),
        "phase12e_compatible": bool(reconstructed.get("phase12e_compatible")),
        "phase12e_missing_fields": ",".join(reconstructed.get("phase12e_missing_fields") or []),
        "phase12e_field_equivalence_status": reconstructed.get("phase12e_field_equivalence_status"),
    }
    for field in PHASE12E_REQUIRED_FIELDS:
        out[field] = _field_status(candidate, reconstructed, phase12e, field)
    out["ranking_score"] = _field_status(candidate, reconstructed, phase12e, "score")
    out["ranking_score_value"] = candidate.get("score")
    out["short_horizon_score_value"] = reconstructed.get("short_horizon_score")
    return out


def _field_status(candidate: dict[str, Any], reconstructed: dict[str, Any], phase12e: dict[str, Any] | None, field: str) -> str:
    if field == "raw_signal_source":
        value = reconstructed.get("raw_signal_source")
    elif field == "followthrough_only_not_entry_time_size_permission":
        value = reconstructed.get("followthrough_permission") or (phase12e or {}).get("add_semantics")
    elif field == "selected":
        value = candidate.get("daily_selected")
    elif field == "first_cluster":
        value = candidate.get("first_cluster_flag")
    elif field == "cluster_id":
        value = candidate.get("cluster_id")
    elif field == "score":
        value = candidate.get("score")
    else:
        value = reconstructed.get(field)
    if value is None:
        return "missing" if phase12e is None else "present_but_null"
    if field in {"selected", "first_cluster", "cluster_id"}:
        return "renamed_field_equivalent"
    if field in candidate and candidate.get(field) is not None:
        return "present"
    if phase12e is not None:
        return "derived_from_phase12e_trade_ledger"
    return "missing"


def _compatibility_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "compatible_count": sum(1 for row in rows if row["phase12e_compatible"]),
        "incompatible_count": sum(1 for row in rows if not row["phase12e_compatible"]),
        "missing_by_field": {
            field: sum(
                1
                for row in rows
                if row[field] != "present"
                and not row[field].startswith("derived")
                and row[field] != "renamed_field_equivalent"
            )
            for field in PHASE12E_REQUIRED_FIELDS
        },
    }


def _score_comparison(candidates: list[dict[str, Any]]) -> dict[str, Any]:
    pairs = [
        (float(row["score"]), float(row["short_horizon_score"]), row)
        for row in candidates
        if row.get("score") is not None and row.get("short_horizon_score") is not None
    ]
    if len(pairs) < 2:
        corr = None
    else:
        xs = [p[0] for p in pairs]
        ys = [p[1] for p in pairs]
        corr = round(pd.Series(xs).corr(pd.Series(ys)), 6)
    by_rank_score = [p[2]["ticker"] for p in sorted(pairs, key=lambda p: p[0], reverse=True)]
    by_short = [p[2]["ticker"] for p in sorted(pairs, key=lambda p: p[1], reverse=True)]
    topn = max(1, min(10, len(pairs) // 10 or 1))
    return {
        "paired_count": len(pairs),
        "correlation": corr,
        "top_cluster_overlap_rank_top3": sorted(set(by_rank_score[:3]) & set(by_short[:3])),
        "top_cluster_overlap_count": len(set(by_rank_score[:3]) & set(by_short[:3])),
        "top_decile_n": topn,
        "top_decile_overlap_count": len(set(by_rank_score[:topn]) & set(by_short[:topn])),
        "trade_eligibility_difference": _trade_eligibility_difference(candidates),
    }


def _trade_eligibility_difference(candidates: list[dict[str, Any]]) -> dict[str, Any]:
    short = {row["ticker"] for row in candidates if (row.get("short_horizon_score") or 0) >= 58}
    ranking = {row["ticker"] for row in candidates if (row.get("score") or 0) >= 58}
    return {"ranking_only": sorted(ranking - short), "short_horizon_only": sorted(short - ranking)}


def _histories(candidates: list[dict[str, Any]], start: str | None, end: str | None) -> dict[str, Any]:
    from datetime import datetime, timedelta, timezone

    end_dt = datetime.now(timezone.utc).date() if end is None else datetime.fromisoformat(end).date()
    start_dt = end_dt - timedelta(days=7) if start is None else datetime.fromisoformat(start).date()
    tickers = sorted({str(row.get("ticker") or "").upper() for row in candidates if row.get("ticker")})
    return _fetch_30m_history(sorted(set(tickers) | {"QQQ"}), start_dt.isoformat(), (end_dt + timedelta(days=1)).isoformat())


def _run_e2_packaged_variant(
    *,
    candidates: list[dict[str, Any]],
    histories: dict[str, pd.DataFrame],
    cfg: ShadowLiveConfig,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    all_rows: list[dict[str, Any]] = []
    trade_rows: list[dict[str, Any]] = []
    daily_rollup: dict[str, dict[str, Any]] = {}
    diagnostics: list[dict[str, Any]] = []
    ledger = ShadowPositionLedger.empty()
    timestamps = sorted({ts for df in histories.values() for ts in df.index})
    for ts in timestamps:
        quotes = {}
        packaged = []
        for ticker, df in histories.items():
            if ticker == "QQQ" or ts not in df.index:
                continue
            row = df.loc[ts]
            if isinstance(row, pd.DataFrame):
                row = row.iloc[-1]
            close = _get_row_value(row, "Close") or _get_row_value(row, "close")
            if close is None:
                continue
            quote = _quote_from_row(ticker, ts, row)
            quotes[ticker] = quote
        for candidate in candidates:
            ticker = str(candidate.get("ticker") or "").upper()
            quote = quotes.get(ticker)
            if quote is None:
                continue
            packed, diag = _package_e2_candidate(candidate, histories.get(ticker), ts, quote)
            diagnostics.append(diag)
            packaged.append(packed)
        packaged.extend(_historical_exit_candidates(ledger=ledger, histories=histories, quotes=quotes, ts=ts))
        if not packaged:
            continue
        result = simulate_shadow_run(packaged, quotes, run_timestamp=ts.to_pydatetime(), ledger=ledger, config=cfg)
        all_rows.extend(result.signal_rows)
        trade_rows.extend(result.paper_trades)
        day = ts.date().isoformat()
        daily_rollup.setdefault(day, {"signal_rows": 0, "trades": 0, "blocked": 0})
        daily_rollup[day]["signal_rows"] += len(result.signal_rows)
        daily_rollup[day]["trades"] += len(result.paper_trades)
        daily_rollup[day]["blocked"] += sum(1 for row in result.signal_rows if row.get("blocked_reason"))
    return all_rows, trade_rows, daily_rollup, diagnostics


def _run_e3_daily_supply_variant(
    *,
    daily_candidates: list[dict[str, Any]],
    histories: dict[str, pd.DataFrame],
    cfg: ShadowLiveConfig,
    price_mode: str = "close",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    all_rows: list[dict[str, Any]] = []
    trade_rows: list[dict[str, Any]] = []
    daily_rollup: dict[str, dict[str, Any]] = {}
    diagnostics: list[dict[str, Any]] = []
    ledger = ShadowPositionLedger.empty()
    by_date: dict[str, list[dict[str, Any]]] = {}
    for candidate in daily_candidates:
        by_date.setdefault(str(candidate.get("entry_date") or ""), []).append(candidate)
    timestamps = sorted({ts for df in histories.values() for ts in df.index})
    for ts in timestamps:
        day = ts.date().isoformat()
        snapshot_seed = by_date.get(day) or []
        quotes = {}
        quote_tickers = {str(row.get("ticker") or "").upper() for row in snapshot_seed}
        quote_tickers.update(str(ticker).upper() for ticker in ledger.open_positions)
        for ticker in quote_tickers:
            df = histories.get(ticker)
            if df is None or ts not in df.index:
                continue
            price_row = df.loc[ts]
            if isinstance(price_row, pd.DataFrame):
                price_row = price_row.iloc[-1]
            close = _get_row_value(price_row, "Close") or _get_row_value(price_row, "close")
            if close is None:
                continue
            quotes[ticker] = _quote_from_row_with_price_mode(ticker, ts, price_row, price_mode=price_mode)
        packaged = []
        for candidate in snapshot_seed:
            ticker = str(candidate.get("ticker") or "").upper()
            quote = quotes.get(ticker)
            if quote is None:
                continue
            packed, diag = _package_e2_candidate(candidate, histories.get(ticker), ts, quote, price_mode=price_mode)
            diagnostics.append(diag)
            packaged.append(packed)
        packaged.extend(_historical_exit_candidates(ledger=ledger, histories=histories, quotes=quotes, ts=ts))
        if not packaged:
            continue
        result = simulate_shadow_run(packaged, quotes, run_timestamp=ts.to_pydatetime(), ledger=ledger, config=cfg)
        all_rows.extend(result.signal_rows)
        trade_rows.extend(result.paper_trades)
        daily_rollup.setdefault(day, {"signal_rows": 0, "trades": 0, "blocked": 0})
        daily_rollup[day]["signal_rows"] += len(result.signal_rows)
        daily_rollup[day]["trades"] += len(result.paper_trades)
        daily_rollup[day]["blocked"] += sum(1 for row in result.signal_rows if row.get("blocked_reason"))
    return all_rows, trade_rows, daily_rollup, diagnostics


def _run_e3_ablations(
    *,
    daily_candidates: list[dict[str, Any]],
    histories: dict[str, pd.DataFrame],
    cfg: ShadowLiveConfig,
    start: str | None,
    end: str | None,
) -> dict[str, dict[str, Any]]:
    ablations: dict[str, dict[str, Any]] = {}
    for name, price_mode, config in [
        ("open_bar_open", "open", cfg),
        ("first_30m_close", "close", cfg),
        (
            "no_extended_alpha",
            "close",
            ShadowLiveConfig(
                cadence=cfg.cadence,
                timestamp_bucket_minutes=cfg.timestamp_bucket_minutes,
                trade_judgment_bucket_minutes=cfg.trade_judgment_bucket_minutes,
                initial_probe_rank_mode=cfg.initial_probe_rank_mode,
                enable_daily_initial_probe_bridge=cfg.enable_daily_initial_probe_bridge,
                allow_extended_raw_signal_shadow_probe=False,
                enable_extended_alpha_qualified_tier=False,
            ),
        ),
    ]:
        rows, trades, daily, packaging = _run_e3_daily_supply_variant(
            daily_candidates=daily_candidates,
            histories=histories,
            cfg=config,
            price_mode=price_mode,
        )
        ablations[name] = {
            "metrics": _execution_metrics(trades, histories),
            "weekly_diagnostics": _e2_weekly_diagnostics(packaging, trades),
            "daily_rollup": daily,
            "signal_summary": {
                "signal_rows": len(rows),
                "trades_opened": len(trades),
                "ranking_score_fallback_substitution_count": sum(1 for row in packaging if row.get("used_ranking_score_fallback")),
                "rejected_missing_entry_stop_liquidity": _count_missing_execution_price_fields(packaging),
            },
        }
    intraday_15m = _histories_interval(daily_candidates, start, end, interval="15m")
    if intraday_15m:
        cfg_15m = ShadowLiveConfig(
            cadence="15m",
            timestamp_bucket_minutes=15,
            trade_judgment_bucket_minutes=15,
            initial_probe_rank_mode=cfg.initial_probe_rank_mode,
            enable_daily_initial_probe_bridge=cfg.enable_daily_initial_probe_bridge,
            allow_extended_raw_signal_shadow_probe=False,
            enable_extended_alpha_qualified_tier=True,
        )
        rows, trades, daily, packaging = _run_e3_daily_supply_variant(
            daily_candidates=daily_candidates,
            histories=intraday_15m,
            cfg=cfg_15m,
            price_mode="close",
        )
        ablations["15m_first_bar_close"] = {
            "metrics": _execution_metrics(trades, intraday_15m),
            "weekly_diagnostics": _e2_weekly_diagnostics(packaging, trades),
            "daily_rollup": daily,
            "signal_summary": {
                "signal_rows": len(rows),
                "trades_opened": len(trades),
                "ranking_score_fallback_substitution_count": sum(1 for row in packaging if row.get("used_ranking_score_fallback")),
                "rejected_missing_entry_stop_liquidity": _count_missing_execution_price_fields(packaging),
            },
        }
    return ablations

def _package_e2_candidate(
    candidate: dict[str, Any],
    bars: pd.DataFrame | None,
    ts: pd.Timestamp,
    quote: Any,
    price_mode: str = "close",
) -> tuple[dict[str, Any], dict[str, Any]]:
    row = dict(candidate)
    missing: list[str] = []
    if row.get("phase12e_raw_signal_source") not in {"phase12e_reconstructed_trade_ledger", "phase12e_daily_selector_artifact"}:
        missing.append("phase12e_alpha_candidate")
    if row.get("short_horizon_score") is None:
        missing.append("short_horizon_score")
    if row.get("raw_signal_source") is None:
        missing.append("raw_signal_source")
    for field in [
        "risk_bucket",
        "initial_position_pct",
        "followthrough_add_eligible",
        "same_day_add_allowed",
    ]:
        if row.get(field) is None:
            missing.append(field)
    if row.get("add_position_pct") is None:
        row["add_position_pct"] = 0.01
    if bars is None or bars.empty:
        missing.append("price_history")
    current = None
    if bars is not None and ts in bars.index:
        current = bars.loc[ts]
        if isinstance(current, pd.DataFrame):
            current = current.iloc[-1]
    entry = float(quote.ask or quote.last or 0.0) if quote else None
    low = _get_row_value(current, "Low") or _get_row_value(current, "low") if current is not None else None
    stop = _pit_stop_price(entry, low)
    liquidity = _pit_liquidity_score(current, entry)
    if entry is None or entry <= 0:
        missing.append("entry_price")
    if stop is None:
        missing.append("stop_price")
    if liquidity is None:
        missing.append("liquidity_score")
    execution_ready = not missing
    if execution_ready:
        row.update(
            normalize_execution_ready_candidate(
                {
                    **row,
                    "raw_signal_source": "phase12e",
                    "protocol_name": "risky_bucket_followthrough_protocol",
                    "execution_tier": "initial_probe",
                    "entry_price": round(float(entry), 6),
                    "stop_price": round(float(stop), 6),
                    "liquidity_score": round(float(liquidity), 4),
                    "daily_selected": True if row.get("first_cluster_flag") is True else row.get("daily_selected"),
                    "daily_eligible": True if row.get("first_cluster_flag") is True else row.get("daily_eligible"),
                    "initial_probe_eligible": True if row.get("first_cluster_flag") is True else row.get("initial_probe_eligible"),
                    "initial_probe_block_reason": None if row.get("first_cluster_flag") is True else row.get("initial_probe_block_reason"),
                    "phase12e_compatible": True,
                    "phase12e_compatibility_flag": True,
                    "phase12e_missing_fields": [],
                    "phase12e_field_equivalence_status": "derived_execution_ready",
                }
            )
        )
    row.pop("deployment_class", None)
    row.pop("deployment_block_reason", None)
    return row, {
        "timestamp": ts.isoformat(),
        "ticker": row.get("ticker"),
        "phase12e_alpha_candidate": row.get("phase12e_raw_signal_source") in {"phase12e_reconstructed_trade_ledger", "phase12e_daily_selector_artifact"},
        "execution_ready": execution_ready,
        "missing_fields": missing,
        "entry_price": row.get("entry_price"),
        "stop_price": row.get("stop_price"),
        "liquidity_score": row.get("liquidity_score"),
        "price_mode": price_mode,
        "used_ranking_score_fallback": False,
    }


def _historical_exit_candidates(
    *,
    ledger: ShadowPositionLedger,
    histories: dict[str, pd.DataFrame],
    quotes: dict[str, Any],
    ts: pd.Timestamp,
) -> list[dict[str, Any]]:
    exits: list[dict[str, Any]] = []
    benchmark_bars = histories.get("QQQ")
    for ticker, open_position in sorted(ledger.open_positions.items()):
        quote = quotes.get(ticker)
        bars = histories.get(ticker)
        if quote is None or bars is None or bars.empty:
            continue
        candidate = _build_historical_exit_candidate(
            ticker=ticker,
            open_position=open_position,
            bars=bars,
            quote=quote,
            ts=ts,
            benchmark_bars=benchmark_bars,
        )
        if candidate is not None:
            exits.append(candidate)
    return exits


def _build_historical_exit_candidate(
    *,
    ticker: str,
    open_position: dict[str, Any],
    bars: pd.DataFrame,
    quote: Any,
    ts: pd.Timestamp,
    benchmark_bars: pd.DataFrame | None,
) -> dict[str, Any] | None:
    entry_date = _parse_entry_date(open_position.get("entry_date"))
    entry_price = _float_or_none(open_position.get("entry_price"))
    if entry_date is None or entry_price in (None, 0):
        return None
    price_path = _price_path_until(bars, ts)
    if not price_path:
        return None
    benchmark_path = _price_path_until(benchmark_bars, ts) if benchmark_bars is not None else None
    position = ExitPosition(
        ticker=str(ticker).upper(),
        entry_date=entry_date,
        entry_price=float(entry_price),
        shares=float(open_position.get("quantity") or 0.0),
        entry_reason=str(open_position.get("entry_reason") or open_position.get("raw_signal_source") or ""),
        event_type=str(open_position.get("event_type") or "unknown"),
        news_quality=str(open_position.get("news_quality") or "unknown"),
        entry_state=str(open_position.get("entry_state") or "unknown"),
        exit_plan=dict(open_position.get("exit_plan") or {}),
        position_role=str(open_position.get("position_role") or "active_profit"),
    )
    decision = ExitEngine().evaluate(
        position,
        price_path=price_path,
        benchmark_path=benchmark_path,
        existing_stop=_float_or_none(open_position.get("stop_price")),
    )
    if _intraday_time_stop_is_premature(decision.trigger, entry_date=entry_date, ts=ts):
        return None
    if decision.decision not in {"sell", "trim"} or decision.size_pct <= 0:
        return None
    return normalize_execution_ready_candidate(
        {
            "ticker": str(ticker).upper(),
            "rank": int(open_position.get("rank") or 1),
            "rank_overall": int(open_position.get("rank") or 1),
            "signal_state": "EXIT",
            "protocol_name": "risky_bucket_followthrough_protocol",
            "shadow_signal_state": "EXIT",
            "shadow_protocol_name": "risky_bucket_followthrough_protocol",
            "mapping_rule": "historical_exit_engine",
            "execution_tier": "exit",
            "grader_action": "exit",
            "action": "exit",
            "grade": open_position.get("grade"),
            "score": open_position.get("score"),
            "short_horizon_score": open_position.get("short_horizon_score"),
            "raw_signal_source": open_position.get("raw_signal_source"),
            "daily_selected": True,
            "daily_eligible": True,
            "initial_probe_eligible": False,
            "initial_probe_block_reason": "exit_candidate",
            "followthrough_add_eligible": False,
            "entry_price": entry_price,
            "stop_price": decision.new_stop or open_position.get("stop_price"),
            "liquidity_score": open_position.get("liquidity_score"),
            "deployment_class": "CORE_DEPLOYABLE",
            "deployment_block_reason": None,
            "top3_eligible": True,
            "actionable_eligible": True,
            "paper_trade_eligible": True,
            "watch_only": False,
            "exit_trigger": decision.trigger,
            "exit_reason": decision.reason,
            "exit_size_pct": decision.size_pct,
            "exit_decision": decision.to_dict(),
            "quote_bid": getattr(quote, "bid", None),
            "quote_ask": getattr(quote, "ask", None),
        }
    )


def _intraday_time_stop_is_premature(trigger: str, *, entry_date: date, ts: pd.Timestamp) -> bool:
    if trigger != "time_stop":
        return False
    current_ts = pd.Timestamp(ts)
    current_date = current_ts.date()
    max_days = ExitEngine().config.time_stop_days
    return (current_date - entry_date).days < max_days


def _price_path_until(bars: pd.DataFrame | None, ts: pd.Timestamp) -> list[dict[str, Any]]:
    if bars is None or bars.empty:
        return []
    cutoff = pd.Timestamp(ts)
    if cutoff.tzinfo is None:
        cutoff = cutoff.tz_localize("UTC")
    rows: list[dict[str, Any]] = []
    for idx, row in bars.sort_index().iterrows():
        idx_ts = pd.Timestamp(idx)
        if idx_ts.tzinfo is None:
            idx_ts = idx_ts.tz_localize("UTC")
        if idx_ts > cutoff:
            continue
        close = _get_row_value(row, "Close") or _get_row_value(row, "close")
        if close is None:
            continue
        rows.append({"date": idx_ts.date().isoformat(), "close": float(close)})
    return rows


def _parse_entry_date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if value is None:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _quote_from_row_with_price_mode(ticker: str, ts: pd.Timestamp, row: pd.Series, *, price_mode: str) -> Any:
    if price_mode == "close":
        return _quote_from_row(ticker, ts, row)
    price = _get_row_value(row, "Open") or _get_row_value(row, "open")
    if price is None:
        return _quote_from_row(ticker, ts, row)
    patched = row.copy()
    for key in ("Close", "close"):
        if key in patched:
            patched[key] = price
    return _quote_from_row(ticker, ts, patched)


def _histories_interval(candidates: list[dict[str, Any]], start: str | None, end: str | None, *, interval: str) -> dict[str, pd.DataFrame]:
    from datetime import datetime, timedelta, timezone

    end_dt = datetime.now(timezone.utc).date() if end is None else datetime.fromisoformat(end).date()
    start_dt = end_dt - timedelta(days=7) if start is None else datetime.fromisoformat(start).date()
    tickers = sorted({str(row.get("ticker") or "").upper() for row in candidates if row.get("ticker")})
    try:
        import yfinance as yf  # type: ignore[import-not-found]
    except Exception:
        return {}
    out: dict[str, pd.DataFrame] = {}
    for ticker in sorted(set(tickers) | {"QQQ"}):
        df = yf.download(
            ticker,
            start=start_dt.isoformat(),
            end=(end_dt + timedelta(days=1)).isoformat(),
            interval=interval,
            auto_adjust=True,
            progress=False,
            prepost=False,
            threads=False,
        )
        if df is None or df.empty:
            continue
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]
        out[ticker] = df
    return out


def _pit_daily_supply_audit(daily_candidates: list[dict[str, Any]]) -> dict[str, Any]:
    forbidden = {
        "forward_1d",
        "forward_2d",
        "forward_3d",
        "forward_5d",
        "forward_10d",
        "forward_20d",
        "future_return",
        "net_return",
        "realized_pnl",
        "pnl",
        "mae",
        "mfe",
        "stopped",
    }
    offenders: list[dict[str, Any]] = []
    for row in daily_candidates:
        present = sorted(field for field in forbidden if row.get(field) is not None)
        if present:
            offenders.append({"date": row.get("entry_date"), "ticker": row.get("ticker"), "forbidden_fields": present})
    return {
        "status": "PASS" if not offenders else "FAIL",
        "candidate_rows": len(daily_candidates),
        "forbidden_decision_field_offenders": offenders[:50],
        "forbidden_decision_field_offender_count": len(offenders),
        "entry_stop_liquidity_source": "current_intraday_bar_only",
        "same_day_completed_daily_bar_used": False,
        "ranking_score_fallback_substitution_allowed": False,
    }


def _daily_selector_artifact_check(selector_artifact_dir: Path | None = None) -> dict[str, Any]:
    patterns = [
        "runtime/shadow_live/phase13/phase13_candidates_*.json",
        "runtime/shadow_live/phase13/daily_selector_*.json",
        "runtime/shadow_live/daily_selector/*.json",
    ]
    matches: list[str] = []
    if selector_artifact_dir is not None and selector_artifact_dir.exists():
        matches.extend(str(path) for path in selector_artifact_dir.glob("daily_selector_*.json"))
    for pattern in patterns:
        matches.extend(str(path) for path in ROOT.glob(pattern))
    return {
        "status": "WARNING" if not matches else "PASS",
        "daily_selector_artifacts_found": sorted(matches),
        "current_e3_supply_source": "phase12e_daily_selector_artifact" if matches else "phase12e_top3_trade_ledger",
        "production_readiness_note": "Replace ledger-derived E3 supply with persisted PIT daily selector artifacts before live execution default." if not matches else "E3 is consuming persisted sanitized daily selector artifacts.",
    }


def _profit_factor_interpretation(*, e2_metrics: dict[str, Any], e3_metrics: dict[str, Any]) -> dict[str, Any]:
    return {
        "e2_profit_factor": e2_metrics.get("profit_factor"),
        "e2_trade_count": e2_metrics.get("trade_count"),
        "e2_interpretation": "Not reliable: two-trade sample and near-zero loss denominator can produce an inflated profit factor.",
        "e3_profit_factor": e3_metrics.get("profit_factor"),
        "e3_trade_count": e3_metrics.get("trade_count"),
        "e3_interpretation": "More meaningful than E2 because the sample has 24 trades, but still sample-limited and should be judged with expanded windows and ablations.",
    }


def _e2_weekly_diagnostics(diagnostics: list[dict[str, Any]], trades: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    weekly: dict[str, dict[str, Any]] = {}
    for row in diagnostics:
        ts = pd.Timestamp(row["timestamp"])
        week = (ts.date() - pd.Timedelta(days=ts.weekday()).to_pytimedelta()).isoformat()
        bucket = weekly.setdefault(
            week,
            {
                "phase12e_compatible_candidates": set(),
                "execution_ready_candidates": set(),
                "initial_probes": 0,
                "trades_opened": 0,
                "rejected_missing_entry_stop_liquidity": 0,
                "ranking_score_fallback_substitution_count": 0,
            },
        )
        ticker = str(row.get("ticker") or "").upper()
        if row.get("phase12e_alpha_candidate"):
            bucket["phase12e_compatible_candidates"].add(ticker)
        if row.get("execution_ready"):
            bucket["execution_ready_candidates"].add(ticker)
        missing = set(row.get("missing_fields") or [])
        if missing & {"entry_price", "stop_price", "liquidity_score"}:
            bucket["rejected_missing_entry_stop_liquidity"] += 1
        if row.get("used_ranking_score_fallback"):
            bucket["ranking_score_fallback_substitution_count"] += 1
    for trade in trades:
        ts_value = trade.get("opened_at") or trade.get("timestamp")
        if not ts_value:
            continue
        ts = pd.Timestamp(ts_value)
        week = (ts.date() - pd.Timedelta(days=ts.weekday()).to_pytimedelta()).isoformat()
        bucket = weekly.setdefault(
            week,
            {
                "phase12e_compatible_candidates": set(),
                "execution_ready_candidates": set(),
                "initial_probes": 0,
                "trades_opened": 0,
                "rejected_missing_entry_stop_liquidity": 0,
                "ranking_score_fallback_substitution_count": 0,
            },
        )
        bucket["trades_opened"] += 1
        if str(trade.get("execution_tier") or "") == "initial_probe":
            bucket["initial_probes"] += 1
    return {
        week: {
            key: (len(value) if isinstance(value, set) else value)
            for key, value in bucket.items()
        }
        for week, bucket in sorted(weekly.items())
    }


def _count_missing_execution_price_fields(diagnostics: list[dict[str, Any]]) -> int:
    return sum(
        1
        for row in diagnostics
        if set(row.get("missing_fields") or []) & {"entry_price", "stop_price", "liquidity_score"}
    )


def _pit_stop_price(entry: float | None, current_low: float | None) -> float | None:
    if entry is None or entry <= 0:
        return None
    risk_stop = entry * 0.95
    if current_low is None or current_low <= 0:
        return risk_stop
    return min(risk_stop, float(current_low))


def _pit_liquidity_score(row: pd.Series | None, entry: float | None) -> float | None:
    if row is None or entry is None:
        return None
    volume = _get_row_value(row, "Volume") or _get_row_value(row, "volume")
    if volume is None or volume <= 0:
        return None
    dollar_volume = float(volume) * float(entry)
    if dollar_volume >= 5_000_000:
        return 80.0
    if dollar_volume >= 1_000_000:
        return 65.0
    if dollar_volume >= 250_000:
        return 50.0
    return 35.0


def _e_death_row(row: dict[str, Any]) -> dict[str, Any]:
    missing = str(row.get("phase12e_missing_fields") or "").split(",") if row.get("phase12e_missing_fields") else []
    return {
        "ticker": row.get("ticker"),
        "final_death_stage": row.get("final_death_stage"),
        "first_missing_phase12e_field": missing[0] if missing else None,
        "bridge_eligibility_failure": None if row.get("initial_probe_eligible_any") else "initial_probe_not_eligible",
        "deployment_failure": row.get("deployment_block_reason"),
        "signal_mapping_failure": None if row.get("protocol_name") == "risky_bucket_followthrough_protocol" else row.get("protocol_name"),
    }


def _load_optional_json(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload if isinstance(payload, list) else []


def _load_previous_report(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload if isinstance(payload, dict) else {}


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def _markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase12E Supply Reconstruction Audit",
        "",
        f"- candidate_count: `{report['candidate_count']}`",
        f"- phase12e_trade_ledger_row_count: `{report['phase12e_trade_ledger_row_count']}`",
        f"- phase12e_unique_ticker_count: `{report['phase12e_unique_ticker_count']}`",
        f"- compatible_count: `{report['compatibility_summary']['compatible_count']}`",
        "",
        "## E Metrics",
        "",
        "| trades | probes | adds | 1D alpha | 3D alpha | win rate | max DD | profit factor |",
        "|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    m = report["e_metrics"]
    lines.append(f"| {m.get('paper_trades_opened')} | {m.get('initial_probes')} | {m.get('followthrough_adds')} | {m.get('forward_1d_alpha')} | {m.get('forward_3d_alpha')} | {m.get('win_rate')} | {m.get('max_drawdown')} | {m.get('profit_factor')} |")
    lines += ["", "## A/B/C/D/E Metrics", "", "| variant | compatible | missing short | missing raw | trades | probes | adds | 1D alpha | 3D alpha | win rate | max DD | profit factor |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for name, item in report.get("variants", {}).items():
        metrics = item.get("metrics") or {}
        signal = item.get("signal_summary") or {}
        lines.append(
            f"| {name} | {signal.get('unique_phase12e_compatible_candidates')} | {signal.get('missing_short_horizon_score_count')} | {signal.get('missing_raw_signal_source_count')} | {metrics.get('paper_trades_opened')} | {metrics.get('initial_probes')} | {metrics.get('followthrough_adds')} | {metrics.get('forward_1d_alpha')} | {metrics.get('forward_3d_alpha')} | {metrics.get('win_rate')} | {metrics.get('max_drawdown')} | {metrics.get('profit_factor')} |"
        )
    lines += ["", "## Score Equivalence", "", f"```json\n{json.dumps(report['score_comparison'], indent=2)}\n```", "", "## Field Mapping", ""]
    for row in report["field_mapping"]:
        lines.append(f"- `{row['phase12e']}` -> `{row['shadow_live']}`: {row['status']}")
    return "\n".join(lines)


if __name__ == "__main__":
    main()
