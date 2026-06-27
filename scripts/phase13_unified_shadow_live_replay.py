#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

DEFAULT_RUNTIME_DIR = _ROOT / "runtime" / "shadow_live" / "phase13"
DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "shadow_live" / "phase13_unified_replay"
_FORBIDDEN_DECISION_FIELDS = {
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
}


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay/audit the persisted Phase13 shadow-live system ledger.")
    parser.add_argument("--runtime-dir", default=str(DEFAULT_RUNTIME_DIR))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    args = parser.parse_args()

    report = build_unified_shadow_live_replay_report(
        runtime_dir=Path(args.runtime_dir),
        output_dir=Path(args.output_dir),
    )
    print(json.dumps(report, indent=2, sort_keys=True))


def build_unified_shadow_live_replay_report(*, runtime_dir: Path, output_dir: Path) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    signal_rows = _read_jsonl(runtime_dir / "shadow_signal_ledger.jsonl")
    trade_rows = _read_jsonl(runtime_dir / "shadow_paper_trades.jsonl")
    selector_artifacts = _selector_artifact_summary(runtime_dir)
    candidate_supply = _load_persisted_daily_selector_supply(runtime_dir)
    open_positions = _read_positions(runtime_dir / "shadow_positions.json")

    trades_by_ticker = Counter(str(row.get("ticker") or "UNKNOWN").upper() for row in trade_rows)
    rows_by_ticker = Counter(str(row.get("ticker") or "UNKNOWN").upper() for row in signal_rows)
    paper_trade_rows = [row for row in signal_rows if row.get("paper_trade_created") is True]
    blocked_rows = [row for row in signal_rows if row.get("blocked_reason")]

    report = {
        "replay_definition": "UNIFIED_SHADOW_LIVE_LEDGER_AUDIT",
        "source_contract": {
            "candidate_supply": "persisted daily selector artifacts; append-only snapshots preferred over daily overwrite files",
            "execution": "persisted shadow_paper_trades produced by simulate_shadow_run",
            "positions": "persisted shadow_positions",
            "exit_engine_reviews": "latest shadow_daily_report exit_engine_open_position_reviews when present",
        },
        "coverage": {
            "runtime_dir": str(runtime_dir),
            "signal_rows": len(signal_rows),
            "paper_trade_rows": len(trade_rows),
            "paper_trade_created_signal_rows": len(paper_trade_rows),
            "selector_artifacts": selector_artifacts,
            "coverage_warning": _coverage_warning(selector_artifacts),
        },
        "candidate_supply": candidate_supply,
        "paper_trades": [_trade_summary(row) for row in trade_rows],
        "open_positions": open_positions,
        "summary": {
            "trades_by_ticker": dict(sorted(trades_by_ticker.items())),
            "signal_rows_by_ticker_top20": dict(rows_by_ticker.most_common(20)),
            "blocked_reason_counts": dict(Counter(str(row.get("blocked_reason")) for row in blocked_rows)),
            "deployment_class_trade_counts": dict(Counter(str(row.get("deployment_class") or "UNKNOWN") for row in trade_rows)),
            "included_real_shadow_trade_tickers": sorted(trades_by_ticker),
            "realized_pnl": _realized_pnl(trade_rows),
            "open_position_count": len(open_positions),
        },
        "known_limitations": [
            "This report includes actual persisted shadow-live trades, including trades created before the latest code changes.",
            "Historical full-system replay requires append-only live selector snapshots; daily selector files before this fix may have been overwritten.",
        ],
    }
    out_json = output_dir / "phase13_unified_shadow_live_replay_report.json"
    out_md = output_dir / "phase13_unified_shadow_live_replay_report.md"
    out_json.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    out_md.write_text(_markdown(report), encoding="utf-8")
    return {**report, "output_json": str(out_json), "output_md": str(out_md)}


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            rows.append(parsed)
    return rows


def _read_positions(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    positions = payload.get("open_positions") if isinstance(payload, dict) else {}
    if not isinstance(positions, dict):
        return {}
    return {
        str(ticker).upper(): {
            key: value
            for key, value in row.items()
            if key in {"ticker", "quantity", "entry_date", "entry_price", "target_notional", "position_cap_pct", "current_mark", "peak_price", "stop_price"}
        }
        for ticker, row in positions.items()
        if isinstance(row, dict)
    }


def _selector_artifact_summary(runtime_dir: Path) -> dict[str, Any]:
    artifact_dir = runtime_dir / "daily_selector_artifacts"
    daily = sorted(artifact_dir.glob("daily_selector_*.json"))
    snapshots = sorted((artifact_dir / "snapshots").glob("daily_selector_*.json"))
    return {
        "daily_artifact_count": len(daily),
        "append_only_snapshot_count": len(snapshots),
        "daily_artifacts": [str(path) for path in daily],
        "append_only_snapshots": [str(path) for path in snapshots],
    }


def _load_persisted_daily_selector_supply(runtime_dir: Path) -> dict[str, Any]:
    artifact_dir = runtime_dir / "daily_selector_artifacts"
    snapshot_paths = sorted((artifact_dir / "snapshots").glob("daily_selector_*.json"))
    daily_paths = sorted(artifact_dir.glob("daily_selector_*.json"))
    paths = snapshot_paths or daily_paths
    rows: list[dict[str, Any]] = []
    artifacts: list[dict[str, Any]] = []
    for path in paths:
        payload = _read_json(path)
        if not isinstance(payload, dict):
            continue
        artifact_rows = payload.get("rows")
        if not isinstance(artifact_rows, list):
            artifact_rows = []
        valid_rows = [
            _selector_supply_row(row, payload=payload, path=path)
            for row in artifact_rows
            if isinstance(row, dict) and row.get("ticker")
        ]
        rows.extend(valid_rows)
        artifacts.append(
            {
                "path": str(path),
                "artifact_type": payload.get("artifact_type"),
                "as_of": payload.get("as_of"),
                "generated_at": payload.get("generated_at"),
                "row_count": len(valid_rows),
            }
        )
    rows = sorted(rows, key=lambda row: (str(row.get("generated_at") or ""), str(row.get("as_of") or ""), int(row.get("rank") or 999999), str(row.get("ticker") or "")))
    return {
        "source": "persisted_daily_selector_artifacts",
        "artifact_preference": "append_only_snapshots_then_daily_fallback",
        "artifact_count": len(artifacts),
        "candidate_rows": len(rows),
        "tickers": sorted({str(row.get("ticker") or "").upper() for row in rows if row.get("ticker")}),
        "artifacts": artifacts,
        "rows": rows,
    }


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _selector_supply_row(row: dict[str, Any], *, payload: dict[str, Any], path: Path) -> dict[str, Any]:
    clean = {str(key): value for key, value in row.items() if str(key) not in _FORBIDDEN_DECISION_FIELDS}
    clean["ticker"] = str(clean.get("ticker") or "").upper()
    clean["selector_artifact_path"] = str(path)
    clean["artifact_type"] = payload.get("artifact_type")
    clean["as_of"] = payload.get("as_of")
    clean["generated_at"] = payload.get("generated_at")
    clean["selector_model"] = payload.get("selector_model")
    clean["selector_source"] = clean.get("selector_source") or "phase13_live_daily_selector_artifact"
    return clean


def _coverage_warning(summary: dict[str, Any]) -> str | None:
    if int(summary.get("append_only_snapshot_count") or 0) == 0:
        return "No append-only selector snapshots exist yet; older intraday candidate supply may have been overwritten."
    return None


def _trade_summary(row: dict[str, Any]) -> dict[str, Any]:
    return {
        key: row.get(key)
        for key in [
            "timestamp",
            "ticker",
            "side",
            "rank",
            "deployment_class",
            "legacy_extended_raw_signal_bridge",
            "first_cluster_flag",
            "daily_selected",
            "initial_probe_eligible",
            "initial_position_pct",
            "target_notional",
            "quantity",
            "simulated_fill_price",
            "entry_date",
            "exit_date",
            "exit_trigger",
            "realized_pnl",
            "realized_return",
        ]
    }


def _realized_pnl(trades: list[dict[str, Any]]) -> float | None:
    values = [float(row["realized_pnl"]) for row in trades if row.get("realized_pnl") is not None]
    return round(sum(values), 6) if values else None


def _markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Phase13 Unified Shadow-Live Replay",
        "",
        f"- Signal rows: {report['coverage']['signal_rows']}",
        f"- Paper trades: {report['coverage']['paper_trade_rows']}",
        f"- Selector artifacts: {report['coverage']['selector_artifacts']['daily_artifact_count']} daily / {report['coverage']['selector_artifacts']['append_only_snapshot_count']} snapshots",
        f"- Candidate supply: {report['candidate_supply']['candidate_rows']} rows from {report['candidate_supply']['source']}",
        f"- Coverage warning: {report['coverage']['coverage_warning'] or 'None'}",
        f"- Included trade tickers: {', '.join(report['summary']['included_real_shadow_trade_tickers']) or 'None'}",
        f"- Realized PnL: {report['summary']['realized_pnl']}",
        "",
        "## Trades",
    ]
    for trade in report["paper_trades"]:
        lines.append(
            f"- {trade.get('timestamp')} {trade.get('side')} {trade.get('ticker')} "
            f"rank={trade.get('rank')} fill={trade.get('simulated_fill_price')} "
            f"qty={trade.get('quantity')} deployment={trade.get('deployment_class')}"
        )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    main()
