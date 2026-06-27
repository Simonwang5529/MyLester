#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
if str(_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(_ROOT / "scripts"))

from last_week_shadowlive_30m_backtest import _fetch_30m_history
from phase12e_supply_reconstruction_audit import (
    _get_row_value,
    _package_e2_candidate,
    _quote_from_row_with_price_mode,
)

DEFAULT_INPUT_ARTIFACT_DIR = (
    _ROOT
    / "runtime"
    / "shadow_live"
    / "phase12e_bridge_validation_60d_e3_cap15_judgment30_equity"
    / "daily_selector_artifacts"
)
DEFAULT_OUTPUT_RUNTIME_DIR = _ROOT / "runtime" / "shadow_live" / "phase12e_same_supply_top3_30m_snapshots"


def main() -> int:
    parser = argparse.ArgumentParser(description="Convert Phase12E daily top3 supply into Phase13 30m selector snapshots.")
    parser.add_argument("--input-artifact-dir", default=str(DEFAULT_INPUT_ARTIFACT_DIR))
    parser.add_argument("--output-runtime-dir", default=str(DEFAULT_OUTPUT_RUNTIME_DIR))
    parser.add_argument("--price-mode", choices=["close", "open"], default="close")
    args = parser.parse_args()
    report = build_same_supply_snapshots(
        input_artifact_dir=Path(args.input_artifact_dir),
        output_runtime_dir=Path(args.output_runtime_dir),
        price_mode=args.price_mode,
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


def build_same_supply_snapshots(
    *,
    input_artifact_dir: Path,
    output_runtime_dir: Path,
    histories: dict[str, pd.DataFrame] | None = None,
    price_mode: str = "close",
) -> dict[str, Any]:
    daily_artifacts = _load_daily_artifacts(input_artifact_dir)
    tickers = sorted({str(row.get("ticker") or "").upper() for artifact in daily_artifacts for row in artifact["rows"] if row.get("ticker")})
    dates = sorted({str(artifact.get("as_of") or "") for artifact in daily_artifacts if artifact.get("as_of")})
    if histories is None:
        start = dates[0] if dates else None
        end = _end_date_for_fetch(dates[-1]) if dates else None
        histories = _fetch_30m_history(tickers, start, end) if tickers and start and end else {}

    snapshot_dir = output_runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    daily_latest: dict[str, dict[str, Any]] = {}
    diagnostics: list[dict[str, Any]] = []
    snapshots_written = 0
    rows_written = 0
    rows_dropped = 0

    for artifact in daily_artifacts:
        as_of = str(artifact.get("as_of") or "")
        rows = [_prepare_phase12e_row(row, as_of) for row in artifact["rows"]]
        timestamps = _daily_timestamps(as_of, rows, histories)
        for ts in timestamps:
            snapshot_rows: list[dict[str, Any]] = []
            for candidate in rows:
                ticker = str(candidate.get("ticker") or "").upper()
                bars = histories.get(ticker)
                current = _row_at_timestamp(bars, ts)
                if current is None:
                    rows_dropped += 1
                    continue
                close = _get_row_value(current, "Close") or _get_row_value(current, "close")
                if close is None:
                    rows_dropped += 1
                    continue
                quote = _quote_from_row_with_price_mode(ticker, ts, current, price_mode=price_mode)
                packed, diag = _package_e2_candidate(candidate, bars, ts, quote, price_mode=price_mode)
                diagnostics.append(diag)
                if diag.get("execution_ready") is not True:
                    rows_dropped += 1
                    continue
                snapshot_rows.append(packed)
            if not snapshot_rows:
                continue
            payload = {
                "artifact_type": "phase13_live_daily_selector",
                "selector_model": "phase12e_original_daily_top3_same_supply",
                "as_of": as_of,
                "generated_at": _iso_ts(ts),
                "source_contract": {
                    "candidate_supply": "phase12e_daily_top3_same_supply",
                    "input_artifact_dir": str(input_artifact_dir),
                    "price_mode": price_mode,
                    "execution_ready_packaging": "phase12e_supply_reconstruction_audit._package_e2_candidate",
                },
                "rows": sorted(snapshot_rows, key=lambda row: int(row.get("rank") or 9999)),
            }
            out_path = snapshot_dir / f"daily_selector_{as_of}_{_ts_suffix(ts)}.json"
            out_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
            daily_latest[as_of] = payload
            snapshots_written += 1
            rows_written += len(snapshot_rows)

    daily_dir = output_runtime_dir / "daily_selector_artifacts"
    daily_dir.mkdir(parents=True, exist_ok=True)
    for as_of, payload in sorted(daily_latest.items()):
        (daily_dir / f"daily_selector_{as_of}.json").write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    if daily_latest:
        latest = daily_latest[sorted(daily_latest)[-1]]
        (daily_dir / "daily_selector_latest.json").write_text(json.dumps(latest, indent=2, sort_keys=True), encoding="utf-8")

    report = {
        "artifact": "phase12e_same_supply_top3_30m_snapshots",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_artifact_dir": str(input_artifact_dir),
        "output_runtime_dir": str(output_runtime_dir),
        "daily_artifacts": len(daily_artifacts),
        "unique_tickers": tickers,
        "snapshots_written": snapshots_written,
        "rows_written": rows_written,
        "rows_dropped": rows_dropped,
        "execution_ready_rows": sum(1 for row in diagnostics if row.get("execution_ready") is True),
        "non_execution_ready_rows": sum(1 for row in diagnostics if row.get("execution_ready") is not True),
    }
    output_runtime_dir.mkdir(parents=True, exist_ok=True)
    (output_runtime_dir / "phase12e_same_supply_snapshot_build_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return report


def _load_daily_artifacts(input_artifact_dir: Path) -> list[dict[str, Any]]:
    artifacts: list[dict[str, Any]] = []
    for path in sorted(input_artifact_dir.glob("daily_selector_*.json")):
        if path.name == "daily_selector_latest.json":
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        rows = payload.get("rows")
        if not isinstance(rows, list) or not rows:
            continue
        artifacts.append({**payload, "rows": [row for row in rows if isinstance(row, dict) and row.get("ticker")]})
    return artifacts


def _prepare_phase12e_row(row: dict[str, Any], as_of: str) -> dict[str, Any]:
    out = dict(row)
    out["ticker"] = str(out.get("ticker") or "").upper()
    out.setdefault("entry_date", as_of)
    out.setdefault("phase12e_raw_signal_source", "phase12e_daily_selector_artifact")
    out.setdefault("selector_source", "phase12e_daily_selector_artifact")
    out.setdefault("raw_signal_source", "phase12e")
    out.setdefault("followthrough_add_eligible", bool(out.get("add_allowed")))
    out.setdefault("daily_selected", True)
    out.setdefault("daily_eligible", True)
    out.setdefault("initial_probe_eligible", True)
    out.setdefault("first_cluster_flag", True)
    out.setdefault("rank_overall", out.get("rank"))
    out.setdefault("signal_state", "ACTIONABLE_SMALL_TRADE")
    out.setdefault("shadow_signal_state", "ACTIONABLE_SMALL_TRADE")
    out.setdefault("protocol_name", "risky_bucket_followthrough_protocol")
    out.setdefault("shadow_protocol_name", "risky_bucket_followthrough_protocol")
    out.setdefault("execution_tier", "initial_probe")
    out.setdefault("paper_trade_eligible", True)
    out.setdefault("watch_only", False)
    out.setdefault("top3_eligible", True)
    out.setdefault("actionable_eligible", True)
    return out


def _daily_timestamps(as_of: str, rows: list[dict[str, Any]], histories: dict[str, pd.DataFrame]) -> list[pd.Timestamp]:
    stamps: set[pd.Timestamp] = set()
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        frame = _normalized_frame(histories.get(ticker))
        if frame is None:
            continue
        for ts in frame.index:
            if ts.date().isoformat() == as_of:
                stamps.add(pd.Timestamp(ts))
    return sorted(stamps)


def _row_at_timestamp(df: pd.DataFrame | None, ts: pd.Timestamp) -> pd.Series | None:
    frame = _normalized_frame(df)
    if frame is None or ts not in frame.index:
        return None
    row = frame.loc[ts]
    if isinstance(row, pd.DataFrame):
        row = row.iloc[-1]
    return row


def _normalized_frame(df: pd.DataFrame | None) -> pd.DataFrame | None:
    if df is None or df.empty:
        return None
    frame = df.copy()
    frame.index = pd.to_datetime(frame.index, utc=True, errors="coerce")
    frame = frame.loc[~frame.index.isna()].sort_index()
    return frame


def _iso_ts(ts: pd.Timestamp) -> str:
    stamp = pd.Timestamp(ts)
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    return stamp.isoformat()


def _ts_suffix(ts: pd.Timestamp) -> str:
    stamp = pd.Timestamp(ts)
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    return stamp.strftime("%H%M%S%f")


def _end_date_for_fetch(value: str) -> str:
    return (pd.Timestamp(value) + pd.Timedelta(days=2)).date().isoformat()


if __name__ == "__main__":
    raise SystemExit(main())
