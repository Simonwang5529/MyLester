#!/usr/bin/env python3
"""Strict replay leakage audit.

Generates leakage_audit_report.json with hard and warning flags across runtime
outputs and code-path expectations.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
REPLAY_TOP_LEVEL_KEYS = {
    "scorecard_rows",
    "deployments",
    "trades",
    "world_snapshots",
    "layer_metrics",
    "config",
}
FORBIDDEN_DECISION_FIELDS = {
    "future_5d_alpha",
    "future_10d_alpha",
    "future_20d_alpha",
    "future_5d_return",
    "future_10d_return",
    "future_20d_return",
    "realized_return",
    "outcome",
    "pnl",
    "exit_return",
}

FORBIDDEN_DECISION_FIELDS_SORTING = sorted(FORBIDDEN_DECISION_FIELDS)

ENTRY_TIME_STAGE_SUFFIXES = [
    "entry_state",
    "event_gate",
]


@dataclass
class ScanReport:
    path: Path
    data: dict[str, Any]


def _to_path(p: str) -> Path:
    return Path(p).expanduser().resolve()


def _safe_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _safe_str(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s if s else None


def _parse_dt(value: Any) -> datetime | None:
    s = _safe_str(value)
    if s is None:
        return None
    # Normalize trailing Z and strip whitespace.
    s2 = s.replace("Z", "+00:00")
    # date only
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s2):
        try:
            return datetime.fromisoformat(s2).replace(tzinfo=timezone.utc)
        except Exception:
            return None
    try:
        dt = datetime.fromisoformat(s2)
    except Exception:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _is_open_evidence_row(row: dict[str, Any]) -> bool:
    hay = []
    for key in ("entry_reason", "ranking_notes", "decision_reason"):
        val = row.get(key)
        if isinstance(val, list):
            hay.extend([str(x) for x in val])
        elif isinstance(val, str):
            hay.append(val)
    if not hay:
        return False
    blob = " ".join(hay).lower()
    return any(tok in blob for tok in {"premarket", "before open", "next_open", "open price", "open-only"})


def _load_json(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _is_replay_artifact(obj: dict[str, Any]) -> bool:
    if not isinstance(obj, dict):
        return False
    cfg = obj.get("config") or {}
    if isinstance(cfg, dict):
        mode = str(cfg.get("mode") or "").lower()
        if mode.startswith("walk_forward"):
            return "matrix" in obj and isinstance(obj.get("matrix"), list)
    if not REPLAY_TOP_LEVEL_KEYS.issubset(obj.keys()):
        return False
    return all(isinstance(obj.get(key), (list, dict)) for key in ["scorecard_rows", "deployments", "trades", "world_snapshots", "layer_metrics", "config"])


def _discover_reports(replay_dir: Path) -> list[ScanReport]:
    paths: list[Path] = []
    for path in replay_dir.rglob("*.json"):
        if path.name in {"entry_state_audit.json", "leakage_audit_report.json"}:
            continue
        if not path.is_file():
            continue
        obj = _load_json(path)
        if not isinstance(obj, dict):
            continue
        if not _is_replay_artifact(obj):
            continue
        # Prefer files with explicit candidate-like naming.
        if "replay" in path.name.lower() or "walk_forward" in path.name.lower() or "full_agent" in path.name.lower():
            paths.append(path)
            continue
        # keep generic json too if shape matches, may still be replay output.
        paths.append(path)

    if not paths:
        return []

    out: list[ScanReport] = []
    for p in paths:
        data = _load_json(p)
        if data is None:
            continue
        out.append(ScanReport(path=p, data=data))
    return out


def _pick_primary_report(reports: list[ScanReport], explicit: Path | None = None) -> ScanReport:
    if explicit is not None:
        explicit = explicit.expanduser().resolve()
        for report in reports:
            if report.path.resolve() == explicit:
                return report
        if explicit.exists():
            data = _load_json(explicit)
            if data and _is_replay_artifact(data):
                return ScanReport(path=explicit, data=data)
        raise FileNotFoundError(f"Explicit report not found / not replay-shaped: {explicit}")

    preferred = [
        p for p in reports if p.path.name.startswith("full_agent_replay_")
    ]
    if preferred:
        return sorted(preferred, key=lambda r: r.path.stat().st_mtime, reverse=True)[0]

    preferred = [
        p
        for p in reports
        if any(tok in p.path.name for tok in ["exposure_cap", "agent_v1_candidate", "production_workflow_replay", "capital_participation", "constructive_small_probe"])
    ]
    if preferred:
        return sorted(preferred, key=lambda r: r.path.stat().st_mtime, reverse=True)[0]

    return sorted(reports, key=lambda r: r.path.stat().st_mtime, reverse=True)[0]


def _status(pass_count: int, fail_count: int, warning_count: int) -> str:
    if fail_count:
        return "FAIL"
    if warning_count:
        return "WARNING"
    return "PASS"


def _flag_insufficient_evidence(
    check: dict[str, Any],
    checked_count: int,
    reason: str = "insufficient_evidence_no_rows",
) -> dict[str, Any]:
    if checked_count <= 0 and check.get("status") == "PASS":
        check["status"] = "WARNING"
        check["warning_count"] = max(1, int(check.get("warning_count") or 0))
        existing = _safe_str(check.get("note"))
        note = reason if reason else ""
        if existing:
            if note not in existing:
                check["note"] = f"{existing}; {note}"
        elif note:
            check["note"] = note
    return check


def _record_top_risk(findings: list[dict[str, Any]], item: dict[str, Any]) -> None:
    findings.append(item)


def _scan_forbidden_usage_in_code(files: list[Path]) -> dict[str, list[dict[str, str]]]:
    out: dict[str, list[dict[str, str]]] = defaultdict(list)
    for path in files:
        try:
            source = path.read_text(encoding="utf-8")
        except Exception:
            continue
        try:
            tree = ast.parse(source)
        except Exception:
            continue

        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            fname = node.name.lower()
            stage = "other"
            if any(k in fname for k in ["score", "ranking"]):
                stage = "ranking"
            if any(k in fname for k in ["entry", "state"]):
                stage = "entry_state"
            if any(k in fname for k in ["alloc", "size", "deployment"]):
                stage = "sizing"
            if any(k in fname for k in ["portfolio", "construction"]):
                stage = "portfolio_construction"

            found: set[str] = set()
            for sub in ast.walk(node):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                    if sub.value in FORBIDDEN_DECISION_FIELDS:
                        found.add(sub.value)
                elif isinstance(sub, ast.Name) and sub.id in FORBIDDEN_DECISION_FIELDS:
                    found.add(sub.id)
                elif isinstance(sub, ast.Attribute) and sub.attr in FORBIDDEN_DECISION_FIELDS:
                    found.add(sub.attr)
            for f in sorted(found):
                out[stage].append({"file": str(path), "function": node.name, "field": f})
    return out


def _check_signal_trade_time_order(report: dict[str, Any]) -> dict[str, Any]:
    score_rows = report.get("scorecard_rows", []) or []
    deployments = report.get("deployments", []) or []
    candidate_index: dict[tuple[str, str], dict[str, Any]] = {}
    for row in score_rows:
        if not isinstance(row, dict):
            continue
        ticker = (_safe_str(row.get("ticker") or "") or "").upper()
        date = _safe_str(row.get("date") or "")
        if ticker and date:
            candidate_index[(ticker, date)] = row

    findings: list[dict[str, Any]] = []
    checked = 0
    failed = 0
    warned = 0

    for dep in deployments:
        if not isinstance(dep, dict):
            continue
        checked += 1
        ticker = (_safe_str(dep.get("ticker") or "") or "").upper()
        signal_ts = _safe_str(dep.get("date") or "")
        exec_ts = _safe_str(dep.get("entry_date") or dep.get("date") or "")
        signal_dt = _parse_dt(signal_ts)
        exec_dt = _parse_dt(exec_ts)

        if not (ticker and signal_dt and exec_dt):
            warned += 1
            continue

        safe = True
        reason = ""
        source = "intraday_after_signal"
        if exec_dt > signal_dt:
            source = "next_open"
        elif exec_dt == signal_dt:
            source = "intraday_after_signal"
            if _is_open_evidence_row(dep):
                reason = "same_day_execution_with_explicit_premarket/open_evidence"
            else:
                reason = "same_day_execution_without_premarket_evidence"
                safe = False
                failed += 1
        else:
            safe = False
            reason = "execution_before_signal"
            failed += 1

        if not safe:
            rec = {
                "ticker": ticker,
                "signal_timestamp": signal_ts,
                "execution_timestamp": exec_ts,
                "execution_price_source": source,
                "safe": safe,
                "reason": reason,
            }
            findings.append(rec)

    fail_samples = findings[:100]
    status = _status(checked - failed - warned, failed, warned)
    return {
        "status": status,
        "checked_trades": checked,
        "pass_count": max(0, checked - failed - warned),
        "fail_count": failed,
        "warning_count": warned,
        "samples": fail_samples,
        "requirement": "signal_date < execution_date unless premarket-safe",
    }


def _check_future_price_usage(report: dict[str, Any], code_scans: dict[str, list[dict[str, str]]]) -> dict[str, Any]:
    fail_examples: list[dict[str, Any]] = []
    warn_examples: list[dict[str, str]] = []
    pass_count = 0
    fail_count = 0
    warn_count = 0

    rows_sections = {
        "ranking": report.get("scorecard_rows", []),
        "entry_state": report.get("scorecard_rows", []),
        "sizing": report.get("deployments", []),
        "deployment": report.get("deployments", []),
    }

    for section, rows in rows_sections.items():
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            banned_hits = sorted(
                [f for f in FORBIDDEN_DECISION_FIELDS if f in row and _safe_float(row.get(f)) is not None]
            )
            if banned_hits:
                fail_count += 1
                fail_examples.append({
                    "section": section,
                    "ticker": _safe_str(row.get("ticker")),
                    "date": _safe_str(row.get("date") or row.get("entry_date")),
                    "fields": banned_hits,
                    "row_sample": {
                        k: _safe_float(row.get(k))
                        for k in banned_hits
                    },
                })

    for stage, hits in code_scans.items():
        for hit in hits:
            # ignore direct attribution rows from later reporting or risk systems.
            if stage in {"other"}:
                continue
            if stage in {"entry_state", "ranking", "sizing", "deployment", "portfolio_construction"}:
                warn_count += 1
                warn_examples.append({
                    "stage": stage,
                    "file": hit["file"],
                    "function": hit["function"],
                    "field": hit["field"],
                    "risk": "requires manual confirmation of code-path isolation",
                })

    # If no row-level contamination was found, and only code-level warnings exist,
    # mark warning not fail.
    status = _status(pass_count + warn_count + (0 if fail_examples else 0), fail_count, warn_count)

    return {
        "status": status,
        "checked_rows": sum(len(x) for x in rows_sections.values()),
        "pass_count": 0 if fail_count else sum(len(x) for x in rows_sections.values()),
        "fail_count": fail_count,
        "warning_count": warn_count,
        "failed_rows": fail_examples[:200],
        "code_scan_warnings": warn_examples[:200],
    }


def _check_regime_asof_safety(report: dict[str, Any]) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    fail_count = 0
    warning_count = 0

    for snap in report.get("world_snapshots", []) or []:
        if not isinstance(snap, dict):
            continue
        as_of = _safe_str(snap.get("date") or "")
        as_of_dt = _parse_dt(as_of)
        regime = _safe_str(snap.get("market_regime"))
        calib = snap.get("regime_calibration") if isinstance(snap, dict) else {}
        latest_input = None
        if isinstance(calib, dict):
            feat = calib.get("features")
            if isinstance(feat, dict):
                if "as_of" in feat:
                    latest_input = _safe_str(feat.get("as_of"))
                else:
                    for candidate in ("updated_at", "recorded_at", "event_as_of", "input_as_of"):
                        if candidate in feat and _safe_str(feat.get(candidate)):
                            latest_input = _safe_str(feat.get(candidate))
                            break
        latest_dt = _parse_dt(latest_input) if latest_input else as_of_dt

        safe = True
        reason = ""
        if as_of_dt and latest_dt and latest_dt > as_of_dt:
            safe = False
            fail_count += 1
            reason = "latest_input_timestamp_after_as_of"
        if isinstance(calib, dict) and isinstance(calib.get("features"), dict):
            for key in (calib["features"] or {}).keys():
                if "future" in str(key).lower():
                    safe = False
                    fail_count += 1
                    reason = "future_key_detected_in_regime_features"
                    break

        checks.append({
            "as_of": as_of,
            "regime": regime,
            "latest_input_timestamp": latest_input or as_of,
            "safe": safe,
            "reason": reason,
        })

    status = _status(0, fail_count, warning_count)
    return {
        "status": status,
        "checked_snapshots": len(checks),
        "fail_count": fail_count,
        "warning_count": warning_count,
        "samples": checks,
    }


def _check_entry_state_asof_safety(report: dict[str, Any]) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    fail_count = 0
    warning_count = 0

    for row in report.get("scorecard_rows", []) or []:
        if not isinstance(row, dict):
            continue
        entry_state = _safe_str(row.get("entry_state") or "UNKNOWN").upper()
        if entry_state not in {"CONSTRUCTIVE", "INVALID", "CONFIRMED", "MONITOR", "SCALE", "PROBE"}:
            warning_count += 1
            continue

        text_blob = " ".join(
            str(v)
            for v in [row.get("decision_reason"), row.get("ranking_notes"), row.get("ranking_quality_rules")]
            if v
        ).lower()

        suspicious = any(
            tok in text_blob
            for tok in ["20d", "10d", "future", "post", "confirmed after", "later"]
        )

        safe = not suspicious
        if suspicious:
            fail_count += 1
            findings.append({
                "entry_state": entry_state,
                "as_of": _safe_str(row.get("date")),
                "latest_price_used": _safe_str((row.get("price_features") or {}).get("as_of") ) or _safe_str(row.get("date")),
                "latest_event_used": _safe_str(row.get("event_gate")) or "unknown",
                "safe": False,
                "evidence": "ranking_text_contains_future_reference",
            })

    status = _status(0, fail_count, warning_count)
    return {
        "status": status,
        "checked_rows": len(report.get("scorecard_rows") or []),
        "fail_count": fail_count,
        "warning_count": warning_count,
        "examples": findings[:200],
    }


def _check_fundamental_asof_safety(report: dict[str, Any]) -> dict[str, Any]:
    rows = report.get("scorecard_rows", []) or []
    use_fundamental_rows: list[dict[str, Any]] = []

    for row in rows:
        if not isinstance(row, dict):
            continue
        thesis = _safe_str(row.get("thesis") or "")
        if thesis and "price_only" not in thesis.lower():
            use_fundamental_rows.append(row)
        factors = row.get("active_factor_values")
        if isinstance(factors, dict) and any("fundament" in str(k).lower() for k in factors.keys()):
            use_fundamental_rows.append(row)

    if not use_fundamental_rows:
        return {
            "status": "PASS",
            "checked_rows": len(rows),
            "fail_count": 0,
            "warning_count": 0,
            "findings": [],
            "note": "No fundamental-derived thesis values found in scorecards (price-only thesis rows in this report).",
        }

    sample: list[dict[str, Any]] = []
    for row in use_fundamental_rows:
        sample.append({
            "ticker": _safe_str(row.get("ticker")),
            "as_of": _safe_str(row.get("date")),
            "metric": "unknown",
            "source_period_end": None,
            "accepted_at": None,
            "safe": False,
            "reason": "fundamental values used but no as-of filtering evidence in output fields",
        })

    return {
        "status": "FAIL",
        "checked_rows": len(rows),
        "fail_count": len(sample),
        "warning_count": 0,
        "findings": sample[:200],
    }


def _event_time_candidates(event: dict[str, Any]) -> str | None:
    for key in ("published_at", "published", "as_of", "accepted_at", "created_at"):
        t = _safe_str(event.get(key))
        if t:
            return t
    return None


def _check_news_event_asof_safety(report: dict[str, Any]) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    fail_count = 0
    warning_count = 0
    checked = 0

    for row in report.get("scorecard_rows", []) or []:
        if not isinstance(row, dict):
            continue
        ticker = _safe_str(row.get("ticker") or "")
        as_of = _safe_str(row.get("date"))
        as_of_dt = _parse_dt(as_of)
        context = row.get("world_model_context") or {}
        events = context.get("recent_events") if isinstance(context, dict) else []
        if not isinstance(events, list):
            continue
        if not events:
            continue
        for event in events:
            if not isinstance(event, dict):
                continue
            checked += 1
            event_time = _event_time_candidates(event)
            event_dt = _parse_dt(event_time)
            safe = False
            if as_of_dt and event_dt and event_dt <= as_of_dt:
                safe = True
            elif as_of_dt is None or event_dt is None:
                warning_count += 1
                safe = True
            if not safe:
                fail_count += 1
                findings.append({
                    "event_id": _safe_str(event.get("id") or event.get("event_id")) or "unknown",
                    "ticker": ticker,
                    "event_time": event_time,
                    "as_of": as_of,
                    "safe": False,
                })

    status = _status(0, fail_count, warning_count)
    return {
        "status": status,
        "checked_events": checked,
        "fail_count": fail_count,
        "warning_count": warning_count,
        "findings": findings[:200],
    }


def _check_universe_asof_safety(report: dict[str, Any]) -> dict[str, Any]:
    config = report.get("config") or {}
    config_universe = set(str(x).upper() for x in (config.get("universe") or []) if str(x).strip())
    findings: list[dict[str, Any]] = []
    fail_count = 0
    warning_count = 0

    for row in report.get("scorecard_rows", []) or []:
        if not isinstance(row, dict):
            continue
        ticker = (_safe_str(row.get("ticker") or "") or "").upper()
        as_of = _safe_str(row.get("date"))
        if not ticker:
            continue
        if config_universe and ticker not in config_universe:
            fail_count += 1
            findings.append({
                "as_of": as_of,
                "ticker": ticker,
                "source": "replay_import",
                "source_timestamp": _safe_str(config.get("start_date")),
                "safe": False,
                "reason": "ticker_not_in_config_universe",
            })

    # no direct per-row as-of lineage fields are present in the artifact.
    if not findings:
        warning_count = 0 if config_universe else 1

    return {
        "status": _status(0, fail_count, warning_count),
        "checked_candidates": len(report.get("scorecard_rows") or []),
        "fail_count": fail_count,
        "warning_count": warning_count,
        "lineage_samples": findings[:200],
        "note": "universe_as_of lineage is not explicitly embedded in replay rows",
    }


def _check_execution_price_safety(report: dict[str, Any]) -> dict[str, Any]:
    deployments = report.get("deployments", []) or []
    fail_count = 0
    warning_count = 0
    checked = 0
    findings: list[dict[str, Any]] = []

    for dep in deployments:
        if not isinstance(dep, dict):
            continue
        checked += 1
        ticker = (_safe_str(dep.get("ticker") or "") or "").upper()
        signal_ts = _safe_str(dep.get("date") or "")
        trade_ts = _safe_str(dep.get("entry_date") or "")
        signal_dt = _parse_dt(signal_ts)
        trade_dt = _parse_dt(trade_ts)
        if not signal_dt or not trade_dt:
            warning_count += 1
            continue

        # Expected path: generate at T close and execute at T+1 open.
        if trade_dt > signal_dt:
            source = "next_open"
            safe = True
        elif trade_dt == signal_dt:
            source = "next_open" if _is_open_evidence_row(dep) else "intraday_after_signal"
            if source != "next_open":
                fail_count += 1
                findings.append({
                    "ticker": ticker,
                    "signal_time": signal_ts,
                    "trade_time": trade_ts,
                    "price_used": _safe_str(dep.get("entry_price")),
                    "price_source": source,
                    "safe": False,
                    "reason": "same_day_execution_without_explicit_premarket_open_evidence",
                })
            else:
                warning_count += 1
        else:
            fail_count += 1
            findings.append({
                "ticker": ticker,
                "signal_time": signal_ts,
                "trade_time": trade_ts,
                "price_used": _safe_str(dep.get("entry_price")),
                "price_source": "invalid",
                "safe": False,
                "reason": "trade_time_before_signal",
            })

    return {
        "status": _status(0, fail_count, warning_count),
        "checked_trades": checked,
        "fail_count": fail_count,
        "warning_count": warning_count,
        "examples": findings[:200],
    }


def _check_sizing_safety(report: dict[str, Any]) -> dict[str, Any]:
    fail_count = 0
    warning_count = 0
    checked = 0
    findings: list[dict[str, Any]] = []

    for row in (report.get("scorecard_rows") or []) + (report.get("deployments") or []):
        if not isinstance(row, dict):
            continue
        checked += 1
        found = sorted(
            [f for f in FORBIDDEN_DECISION_FIELDS if f in row and _safe_float(row.get(f)) is not None]
        )
        if found:
            fail_count += 1
            findings.append({
                "stage": "ranking/entry/sizing",
                "ticker": _safe_str(row.get("ticker")),
                "as_of": _safe_str(row.get("date") or row.get("entry_date")),
                "fields": found,
            })

    status = _status(0 if fail_count else checked, fail_count, warning_count)
    return {
        "status": status,
        "checked_rows": checked,
        "fail_count": fail_count,
        "warning_count": warning_count,
        "failures": findings[:200],
    }


def _extract_matrix_windows(report: dict[str, Any]) -> list[dict[str, str]]:
    if not isinstance(report, dict):
        return []
    cfg = report.get("config") or {}
    mode = str(cfg.get("mode") or "").lower()
    if mode.startswith("walk_forward"):
        if mode == "walk_forward_matrix":
            out: list[dict[str, str]] = []
            for block in report.get("matrix") or []:
                if isinstance(block, dict):
                    out.extend(block.get("windows") or [])
            return out
        if mode == "walk_forward":
            out: list[dict[str, str]] = []
            for block in report.get("windows") or []:
                if isinstance(block, dict):
                    out.append({
                        "train_start": str(block.get("train_start") or ""),
                        "train_end": str(block.get("train_end") or ""),
                        "test_start": str(block.get("test_start") or ""),
                        "test_end": str(block.get("test_end") or ""),
                    })
            return out
    return []


def _check_walk_forward_no_leakage(reports: list[ScanReport]) -> dict[str, Any]:
    matrix_report_found = False
    checks: list[dict[str, Any]] = []

    for report in reports:
        windows = _extract_matrix_windows(report.data)
        if windows:
            matrix_report_found = True
        for w in windows:
            train_end = _parse_dt(w.get("train_end"))
            test_start = _parse_dt(w.get("test_start"))
            test_end = _parse_dt(w.get("test_end"))
            safe = True
            reason = ""
            if not (train_end and test_start):
                safe = False
                reason = "missing_train_test_dates"
            elif not (train_end < test_start):
                safe = False
                reason = "train_end_not_before_test_start"
            checks.append({
                "component": "walk_forward_overall",
                "train_start": w.get("train_start"),
                "train_end": w.get("train_end"),
                "test_start": w.get("test_start"),
                "test_end": w.get("test_end"),
                "safe": safe,
                "reason": reason,
            })

    if not matrix_report_found:
        return {
            "status": "WARNING",
            "fail_count": 0,
            "warning_count": 1,
            "checked_windows": 0,
            "component_checks": [],
            "note": "No walk-forward matrix artifact found in replay-dir; cannot verify train/test boundaries for components.",
        }

    fail_count = sum(1 for row in checks if not row["safe"])
    status = _status(len(checks), fail_count, 0)
    return {
        "status": status,
        "fail_count": fail_count,
        "warning_count": 0,
        "checked_windows": len(checks),
        "component_checks": checks,
    }


def _check_unexpected_sentinel_changes(reports: list[ScanReport]) -> dict[str, Any]:
    sentinel_runs = [r for r in reports if "sentinel" in r.path.name.lower() and _is_replay_artifact(r.data)]
    control = next((r for r in sentinel_runs if "sentinel_control" in r.path.name.lower()), None)
    test = next((r for r in sentinel_runs if "sentinel_test" in r.path.name.lower()), None)
    if control is None or test is None:
        fallback = sorted(sentinel_runs, key=lambda item: item.path.stat().st_mtime)
        if len(fallback) < 2:
            return {
                "status": "WARNING",
                "checked_runs": len(sentinel_runs),
                "decisions_same": None,
                "note": "No paired sentinel control/test replay outputs found.",
            }
        control, test = fallback[-2], fallback[-1]

    ranking_fields = (
        "ticker",
        "date",
        "decision",
        "entry_state",
        "flow_gate",
        "event_gate",
        "ranking_score",
        "score",
        "ranking_mode",
        "final_ranking_score",
        "entry_rank",
    )
    deployment_fields = (
        "ticker",
        "entry_date",
        "entry_rank",
        "action",
        "decision",
        "entry_price",
        "shares",
        "entry_state",
        "investment_size",
        "investment_pct",
        "portfolio_value",
    )
    trade_fields = (
        "ticker",
        "action",
        "entry_date",
        "entry_price",
        "shares",
        "exit_date",
        "exit_price",
        "exit_reason",
        "pnl",
    )

    def build_signature(rows: list[dict[str, Any]], fields: tuple[str, ...]) -> list[tuple]:
        out: list[tuple] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            out.append(( _safe_row_key(row, fields) + _row_signature(row, fields) ))
        return sorted(out)

    control_ranking = build_signature(control.data.get("scorecard_rows") or [], ranking_fields)
    test_ranking = build_signature(test.data.get("scorecard_rows") or [], ranking_fields)
    control_deploy = build_signature(control.data.get("deployments") or [], deployment_fields)
    test_deploy = build_signature(test.data.get("deployments") or [], deployment_fields)
    control_trades = build_signature(control.data.get("trades") or [], trade_fields)
    test_trades = build_signature(test.data.get("trades") or [], trade_fields)

    same_ranking = control_ranking == test_ranking
    same_deployment = control_deploy == test_deploy
    same_sizing = control_trades == test_trades
    decision = {
        "same_ranking": same_ranking,
        "same_deployment": same_deployment,
        "same_sizing": same_sizing,
    }
    fail_count = 0 if all(decision.values()) else 1
    status = _status(0, fail_count, 0)
    return {
        "status": status,
        "checked_runs": 2,
        "fail_count": fail_count,
        "warning_count": 0,
        "decisions_same": decision,
        "runs": [str(control.path), str(test.path)],
        "delta_counts": {
            "ranking_rows": max(len(control_ranking), len(test_ranking)),
            "deployment_rows": max(len(control_deploy), len(test_deploy)),
            "trade_rows": max(len(control_trades), len(test_trades)),
        },
        "risk": None if fail_count == 0 else "Core decision artifacts changed under synthetic sentinel fields.",
    }


def _check_randomized_label_test(reports: list[ScanReport]) -> dict[str, Any]:
    label_runs = [r for r in reports if "shuffle" in r.path.name.lower() and _is_replay_artifact(r.data)]
    control = next((r for r in label_runs if "shuffle_control" in r.path.name.lower()), None)
    test = next((r for r in label_runs if "shuffle_test" in r.path.name.lower()), None)
    if control is None or test is None:
        fallback = sorted(label_runs, key=lambda item: item.path.stat().st_mtime)
        if len(fallback) < 2:
            return {
                "status": "WARNING",
                "checked_runs": len(label_runs),
                "note": "No paired shuffled-label replay artifacts found to compare against baseline.",
            }
        control, test = fallback[-2], fallback[-1]

    base_alpha = (control.data.get("layer_metrics") or {}).get("portfolio", {}).get("total_return")
    shuffle_alpha = (test.data.get("layer_metrics") or {}).get("portfolio", {}).get("total_return")
    base_alpha_f = _safe_float(base_alpha)
    shuffle_alpha_f = _safe_float(shuffle_alpha)
    delta_alpha = None
    keep_signal = 0
    note = ""
    if base_alpha_f is not None and shuffle_alpha_f is not None:
        delta_alpha = round(shuffle_alpha_f - base_alpha_f, 6)
        base_abs = abs(base_alpha_f)
        if base_abs > 0.005 and abs(delta_alpha) <= (0.25 * base_abs):
            # If shuffled labels do not materially change portfolio return, audit remains intact.
            keep_signal = 1
        else:
            note = (
                "Large return drift under shuffled labels. If drift persists, labels may be used in decision/size loops."
            )
    status = "PASS" if keep_signal == 1 else "WARNING"
    warning_count = 0 if status == "PASS" else 1
    fail_count = 0
    return {
        "status": status,
        "checked_runs": 2,
        "fail_count": fail_count,
        "warning_count": warning_count,
        "metric": {
            "baseline_alpha": base_alpha_f,
            "shuffled_alpha": shuffle_alpha_f,
            "alpha_delta": delta_alpha,
            "keep_signal": keep_signal == 1,
        },
        "note": note,
    }


_INVARIANT_SCORECARD_FIELDS = (
    "date",
    "ticker",
    "decision",
    "entry_state",
    "score",
    "ranking_score",
    "thesis_score",
    "thesis",
    "thesis_confidence",
    "flow_gate",
    "event_gate",
    "grade",
    "news_count",
    "ranking_mode",
    "style_rotation",
    "short_term_trend",
    "rs_status",
    "survivor_score",
    "source",
    "ranking_notes",
    "ranking_quality_rules",
    "rotation_alignment",
)


def _normalize_for_integrity(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, float):
        return round(value, 10)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int,)):
        return int(value)
    if isinstance(value, (list, tuple)):
        return tuple(_normalize_for_integrity(v) for v in value)
    if isinstance(value, dict):
        return tuple((k, _normalize_for_integrity(v)) for k, v in sorted((str(k), v) for k, v in value.items()))
    if isinstance(value, str):
        return value.strip()
    return value


def _sorted_rows_for_integrity(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        [row for row in rows if isinstance(row, dict)],
        key=lambda row: (
            _safe_str(row.get("date")) or "",
            _safe_str(row.get("ticker")) or "",
            _safe_str(row.get("decision")) or "",
            _safe_str(row.get("entry_state")) or "",
        ),
    )


def _scorecard_row_integrity_signature(row: dict[str, Any]) -> dict[str, Any]:
    return {field: _normalize_for_integrity(row.get(field)) for field in _INVARIANT_SCORECARD_FIELDS}


def _row_signature(row: dict[str, Any], keys: tuple[str, ...] | list[str]) -> tuple[Any, ...]:
    return tuple(_normalize_for_integrity(row.get(key)) for key in keys)


def _safe_row_key(row: dict[str, Any], fallback_keys: tuple[str, ...]) -> tuple[str, str, str]:
    return (
        _safe_str(row.get("date") or row.get("entry_date")) or "",
        _safe_str(row.get("ticker")) or "",
        _safe_str(row.get("action")) or _safe_str(row.get("decision")) or "",
    )


def _check_exposure_cap_integrity(reports: list[ScanReport]) -> dict[str, Any]:
    exposure_reports = [
        r for r in reports
        if (
            "exposure_cap" in r.path.name
            or (str((r.data.get("config") or {}).get("policy") or {}).find("max_total_exposure_pct") >= 0)
        )
    ]
    if len(exposure_reports) < 2:
        return {
            "status": "WARNING",
            "checked_variants": len(exposure_reports),
            "unexpected_changes": ["insufficient_variants_for_exposure comparison"],
        }

    groups: dict[tuple[Any, ...], list[ScanReport]] = defaultdict(list)
    for rep in exposure_reports:
        cfg = rep.data.get("config") or {}
        pol = cfg.get("policy") or {}
        key = (
            _safe_str(cfg.get("start_date")),
            _safe_str(cfg.get("end_date")),
            _safe_str(cfg.get("ranking_mode")),
            _safe_str(cfg.get("benchmark")),
            tuple(cfg.get("universe") or ()),
            _safe_float(pol.get("regime_calibration")),
            _safe_float(pol.get("failure_memory")),
            _safe_float(pol.get("risk_off_entry_filter")),
        )
        groups[key].append(rep)

    component_results: list[dict[str, Any]] = []
    status = "PASS"

    for _, variants in groups.items():
        if len(variants) < 2:
            continue
        variants = sorted(variants, key=lambda v: _safe_float((v.data.get("config") or {}).get("policy", {}).get("max_total_exposure_pct") or 0.0) or 0.0)
        base = variants[0]
        base_rows = _sorted_rows_for_integrity(base.data.get("scorecard_rows") or [])
        for variant in variants[1:]:
            variant_rows = _sorted_rows_for_integrity(variant.data.get("scorecard_rows") or [])
            cfg = variant.data.get("config") or {}
            pol = cfg.get("policy") or {}
            exp = pol.get("max_total_exposure_pct")
            changes: list[str] = []
            if len(base_rows) != len(variant_rows):
                changes.append("scorecard_row_count")
            else:
                for base_row, variant_row in zip(base_rows, variant_rows):
                    base_key = (_safe_str(base_row.get("date")), _safe_str(base_row.get("ticker")))
                    variant_key = (_safe_str(variant_row.get("date")), _safe_str(variant_row.get("ticker")))
                    if base_key != variant_key:
                        changes.append("scorecard_row_identity")
                        continue
                    base_sig = _scorecard_row_integrity_signature(base_row)
                    variant_sig = _scorecard_row_integrity_signature(variant_row)
                    for field in _INVARIANT_SCORECARD_FIELDS:
                        if base_sig.get(field) != variant_sig.get(field):
                            if field not in changes:
                                changes.append(field)
            if len(changes) > 0:
                status = "FAIL"
            # allow only expected cap-change
            unexpected: list[str] = []
            if changes:
                unexpected.extend(changes)
            comp = {
                "variant": _safe_str(variant.path.name),
                "changed_fields": changes,
                "unexpected_changes": unexpected,
                "expected_cap_field": {
                    "field": "max_total_exposure_pct",
                    "value": exp,
                },
            }
            comp["status"] = "FAIL" if unexpected else "PASS"
            component_results.append(comp)

    fail_count = sum(1 for c in component_results if c.get("status") == "FAIL")
    if component_results:
        if fail_count:
            status = "FAIL"
        elif any(c.get("unexpected_changes") for c in component_results):
            status = "WARNING"

    return {
        "status": status,
        "checked_variants": len(exposure_reports),
        "results": component_results,
        "fail_count": fail_count,
        "warning_count": 0,
    }


def _check_execution_funnel_consistency(report: dict[str, Any]) -> dict[str, Any]:
    try:
        from mypeice.agents.investment.portfolio_conversion_audit import build_signal_flow_audit
        funnel = build_signal_flow_audit(report)
    except Exception:
        return {
            "status": "WARNING",
            "checked_candidates": 0,
            "checked_reasons": 0,
            "fail_count": 0,
            "warning_count": 1,
            "note": "portfolio_conversion_audit import unavailable at runtime.",
        }

    # Candidate disappearance with no logged reason.
    drop = funnel.get("dropoff") or {}
    stage_reasons: dict[str, list[dict[str, Any]]] = funnel.get("top_drop_reasons") or {}
    fail_count = 0
    stage_failures: list[dict[str, Any]] = []
    # Build stage alias map for historical naming drift in output.
    reason_alias = {
        "failure_memory": "memory",
        "execution": "executed",
    }
    for stage, dropped in drop.items():
        if not dropped:
            continue
        reason_stage = reason_alias.get(stage, stage)
        reasons = stage_reasons.get(reason_stage) or []
        reason_count = sum(int(item.get("count", 0)) for item in reasons if isinstance(item, dict))
        if dropped > 0 and reason_count == 0:
            fail_count += 1
            stage_failures.append({"stage": stage, "dropped": dropped, "reason_count": reason_count})

    findings = {
        "candidate_generated": funnel.get("candidate_generated"),
        "after_regime": funnel.get("after_regime"),
        "after_rotation": funnel.get("after_rotation"),
        "after_thesis": funnel.get("after_thesis"),
        "after_experience": funnel.get("after_experience"),
        "after_failure_memory": funnel.get("after_failure_memory"),
        "after_sizing": funnel.get("after_sizing"),
        "executed": funnel.get("executed"),
        "top_drop_reasons": stage_reasons,
        "dropoff": drop,
        "stage_consistency_failures": stage_failures,
        "status": _status(0, fail_count, 0),
    }
    if fail_count:
        status = "FAIL"
    elif funnel.get("candidate_generated") != 10352: # user-provided reference count marker
        status = "WARNING"
    else:
        status = "PASS"

    findings["status"] = status
    findings["fail_count"] = fail_count
    findings["warning_count"] = 0
    findings["checked_candidates"] = funnel.get("candidate_generated", 0)
    return findings


def _build_report(
    replay_dir: Path,
    target_report: Path | None,
    report_out: Path,
) -> dict[str, Any]:
    reports = _discover_reports(replay_dir)
    if not reports:
        raise RuntimeError(f"No replay artifacts discovered under {replay_dir}")

    primary = _pick_primary_report(reports, explicit=target_report)
    data = primary.data

    code_scans = _scan_forbidden_usage_in_code(
        [
            ROOT / "scripts" / "run_production_workflow_replay.py",
            ROOT / "src" / "mypeice" / "agents" / "investment" / "entry_state_machine.py",
            ROOT / "src" / "mypeice" / "agents" / "investment" / "portfolio_construction.py",
            ROOT / "src" / "mypeice" / "agents" / "investment" / "thesis_engine" / "service.py",
            ROOT / "src" / "mypeice" / "agents" / "investment" / "sec_fundamentals_adapter.py",
            ROOT / "src" / "mypeice" / "agents" / "investment" / "world_model_context.py",
        ]
    )

    checks: dict[str, Any] = {}

    checks["signal_trade_time_order"] = _check_signal_trade_time_order(data)
    _flag_insufficient_evidence(
        checks["signal_trade_time_order"],
        checks["signal_trade_time_order"].get("checked_trades", 0),
    )
    checks["future_price_usage"] = _check_future_price_usage(data, code_scans)
    _flag_insufficient_evidence(
        checks["future_price_usage"],
        checks["future_price_usage"].get("checked_rows", 0),
    )
    checks["outcome_column_contamination"] = {
        "status": checks["future_price_usage"]["status"],
        "checked_rows": checks["future_price_usage"]["checked_rows"],
        "pass_count": checks["future_price_usage"]["pass_count"],
        "fail_count": checks["future_price_usage"]["fail_count"],
        "warning_count": checks["future_price_usage"]["warning_count"],
        "failed_rows": checks["future_price_usage"]["failed_rows"],
        "code_scan_warnings": checks["future_price_usage"]["code_scan_warnings"],
        "note": "outcome_column_contamination shares decision-path ban set with future_price_usage",
    }
    _flag_insufficient_evidence(
        checks["outcome_column_contamination"],
        checks["outcome_column_contamination"].get("checked_rows", 0),
        reason="insufficient_evidence_no_rows_for_outcome_checks",
    )
    checks["fundamental_asof_safety"] = _check_fundamental_asof_safety(data)
    _flag_insufficient_evidence(
        checks["fundamental_asof_safety"],
        checks["fundamental_asof_safety"].get("checked_rows", 0),
        reason="insufficient_evidence_no_rows",
    )
    checks["news_event_asof_safety"] = _check_news_event_asof_safety(data)
    _flag_insufficient_evidence(
        checks["news_event_asof_safety"],
        checks["news_event_asof_safety"].get("checked_events", 0),
        reason="insufficient_evidence_no_news_events",
    )
    checks["universe_asof_safety"] = _check_universe_asof_safety(data)
    _flag_insufficient_evidence(
        checks["universe_asof_safety"],
        checks["universe_asof_safety"].get("checked_candidates", 0),
        reason="insufficient_evidence_no_candidates",
    )
    checks["regime_asof_safety"] = _check_regime_asof_safety(data)
    _flag_insufficient_evidence(
        checks["regime_asof_safety"],
        checks["regime_asof_safety"].get("checked_snapshots", 0),
        reason="insufficient_evidence_no_world_snapshots",
    )
    checks["entry_state_asof_safety"] = _check_entry_state_asof_safety(data)
    _flag_insufficient_evidence(
        checks["entry_state_asof_safety"],
        checks["entry_state_asof_safety"].get("checked_rows", 0),
        reason="insufficient_evidence_no_scorecards",
    )
    checks["sizing_asof_safety"] = _check_sizing_safety(data)
    _flag_insufficient_evidence(
        checks["sizing_asof_safety"],
        checks["sizing_asof_safety"].get("checked_rows", 0),
        reason="insufficient_evidence_no_rows_for_sizing_scan",
    )
    checks["execution_price_safety"] = _check_execution_price_safety(data)
    _flag_insufficient_evidence(
        checks["execution_price_safety"],
        checks["execution_price_safety"].get("checked_trades", 0),
        reason="insufficient_evidence_no_deployments",
    )
    checks["walk_forward_no_leakage"] = _check_walk_forward_no_leakage(reports)

    # Extra checks requested in the plan.
    checks["sentinel_leakage_test"] = _check_unexpected_sentinel_changes(reports)
    checks["randomized_label_test"] = _check_randomized_label_test(reports)
    checks["execution_funnel_consistency"] = _check_execution_funnel_consistency(data)
    _flag_insufficient_evidence(
        checks["execution_funnel_consistency"],
        checks["execution_funnel_consistency"].get("checked_candidates", 0),
        reason="insufficient_evidence_for_funnel",
    )
    checks["exposure_cap_integrity"] = _check_exposure_cap_integrity(reports)

    fail_count = 0
    warning_count = 0
    top_risk_findings: list[dict[str, Any]] = []

    for key, payload in checks.items():
        status = payload.get("status", "PASS")
        fail_count += int(status == "FAIL")
        warning_count += int(status == "WARNING")
        if status == "FAIL":
            top_risk_findings.append({"check": key, "status": status, "snippet": payload})

    required_ok = all(
        checks[required]["status"] == "PASS"
        for required in [
            "signal_trade_time_order",
            "future_price_usage",
            "execution_price_safety",
            "fundamental_asof_safety",
            "walk_forward_no_leakage",
        ]
    )

    if fail_count:
        overall_status = "FAIL"
        decision = "DO_NOT_TRUST_REPLAY"
    elif not required_ok or warning_count:
        overall_status = "WARNING"
        decision = "NEEDS_MANUAL_REVIEW"
    else:
        overall_status = "PASS"
        decision = "TRUST_REPLAY"

    out = {
        "overall_status": overall_status,
        "checks": checks,
        "fail_count": fail_count,
        "warning_count": warning_count,
        "checked_trade_count": len(data.get("trades") or []),
        "checked_candidate_count": len(data.get("scorecard_rows") or []),
        "checked_event_count": len([
            e
            for row in (data.get("scorecard_rows") or [])
            for e in ((row.get("world_model_context") or {}).get("recent_events") or [])
            if isinstance(e, dict)
        ]),
        "checked_fundamental_count": len([
            row
            for row in (data.get("scorecard_rows") or [])
            if isinstance(row, dict)
            and ((row.get("thesis") or "").lower().find("price_only") < 0)
        ]),
        "top_risk_findings": top_risk_findings[:50],
        "decision": decision,
        "primary_report": str(primary.path),
        "targeted_checks": [
            "P1",
            "P2",
            "P3",
            "P4",
            "P5",
            "P6",
            "P7",
            "P8",
            "P9",
            "P10",
            "P11",
            "P12",
            "P13",
            "P14",
        ],
    }

    report_out.parent.mkdir(parents=True, exist_ok=True)
    report_out.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit replay leak-safety checks and write structured report.")
    parser.add_argument(
        "--replay-dir",
        default=str(ROOT),
        help="Directory containing replay artifacts and optional matrix runs.",
    )
    parser.add_argument(
        "--report",
        default="",
        help="Optional explicit replay JSON path to force primary artifact.",
    )
    parser.add_argument(
        "--report-out",
        default=str(ROOT / "leakage_audit_report.json"),
        help="Output path for leak audit JSON.",
    )

    args = parser.parse_args()
    replay_dir = _to_path(args.replay_dir)
    if not replay_dir.exists():
        raise FileNotFoundError(f"Replay directory does not exist: {replay_dir}")

    target = _to_path(args.report) if args.report else None
    report_out = _to_path(args.report_out)

    _build_report(replay_dir=replay_dir, target_report=target, report_out=report_out)


if __name__ == "__main__":
    main()
