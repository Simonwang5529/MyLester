#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mypeice.agents.investment.opportunity_tier import resolve_opportunity_tier  # noqa: E402

DEFAULT_INPUT_DIR = _ROOT / "runtime" / "shadow_live" / "phase12e_original_30m_backfill_20260501_20260612_phase8_payload"
DEFAULT_OUTPUT_DIR = _ROOT / "runtime" / "shadow_live" / "no_world_price_flow_20260501_20260612"

WORLD_CONTEXT_FIELDS = {
    "context_payload",
    "world_model_context",
    "phase8_live_selector_payload",
}
EVENT_THESIS_KEYS = {
    "event_score",
    "event_ids",
    "catalyst_score",
    "catalyst_present",
    "catalyst_type",
    "catalyst_freshness_hours",
    "thesis_score",
    "thesis_confidence",
    "thesis_recommendation",
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build no-world price/flow selector artifacts from existing selector snapshots.")
    parser.add_argument("--input-dir", default=str(DEFAULT_INPUT_DIR))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    args = parser.parse_args(argv)
    report = build_no_world_selector_artifacts(input_dir=Path(args.input_dir), output_dir=Path(args.output_dir))
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


def build_no_world_selector_artifacts(*, input_dir: Path, output_dir: Path) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    input_paths = _input_snapshot_paths(input_dir)
    daily_latest: dict[str, dict[str, Any]] = {}
    snapshots_written = 0
    rows_written = 0
    for path in input_paths:
        payload = _read_json(path)
        rows = [normalize_no_world_row(row) for row in payload.get("rows") or [] if isinstance(row, dict)]
        out_payload = {
            **payload,
            "source": "no_world_price_flow_selector_artifacts",
            "selector_model": "no_world_price_flow_selector",
            "world_context_disabled": True,
            "event_thesis_catalyst_disabled": True,
            "generated_from": str(path),
            "rows": rows,
        }
        rel = path.relative_to(input_dir / "daily_selector_artifacts")
        out_path = output_dir / "daily_selector_artifacts" / rel
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(out_payload, indent=2, sort_keys=True), encoding="utf-8")
        snapshots_written += 1
        rows_written += len(rows)
        as_of = str(out_payload.get("as_of") or "")
        if as_of:
            daily_latest[as_of] = out_payload

    daily_dir = output_dir / "daily_selector_artifacts"
    daily_dir.mkdir(parents=True, exist_ok=True)
    for as_of, payload in sorted(daily_latest.items()):
        (daily_dir / f"daily_selector_{as_of}.json").write_text(
            json.dumps(payload, indent=2, sort_keys=True),
            encoding="utf-8",
        )
    if daily_latest:
        latest_as_of = sorted(daily_latest)[-1]
        (output_dir / "latest_daily_selector_artifact.json").write_text(
            json.dumps(daily_latest[latest_as_of], indent=2, sort_keys=True),
            encoding="utf-8",
        )
    report = {
        "source": "no_world_price_flow_selector_artifacts",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_dir": str(input_dir),
        "output_dir": str(output_dir),
        "snapshots_written": snapshots_written,
        "daily_artifacts_written": len(daily_latest),
        "rows_written": rows_written,
        "world_context_disabled": True,
        "event_thesis_catalyst_disabled": True,
        "allowed_inputs": [
            "price",
            "relative_strength",
            "flow",
            "liquidity",
            "volatility",
            "recovery_if_present",
        ],
    }
    (output_dir / "no_world_selector_artifact_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return report


def normalize_no_world_row(row: dict[str, Any]) -> dict[str, Any]:
    clean = {
        key: value
        for key, value in row.items()
        if key not in WORLD_CONTEXT_FIELDS
    }
    selection_features = _selection_features(row)
    unified_score = _unified_score(row, selection_features)
    context_payload = {
        "market_regime": "Neutral",
        "catalyst_present": False,
        "catalyst_score": 0.0,
        "event_ids": [],
        "adverse_event": False,
    }
    risk_inputs = _risk_inputs(row)
    tier = resolve_opportunity_tier(
        ticker=str(row.get("ticker") or ""),
        unified_score_output=unified_score,
        context_payload=context_payload,
        selection_features=selection_features,
        risk_inputs=risk_inputs,
    )
    active = _active_factor_values(selection_features)
    clean.update(
        {
            "raw_signal_source": "no_world_price_flow_selector",
            "selector_source": "no_world_price_flow_selector",
            "world_model_context_disabled": True,
            "event_thesis_catalyst_disabled": True,
            "selection_features": selection_features,
            "active_factor_values": active,
            "unified_score_payload": {**unified_score, **tier},
            "tier_payload": tier,
            "short_horizon_state": tier.get("short_horizon_state"),
            "short_horizon_score": tier.get("short_horizon_score"),
            "short_horizon_components": tier.get("short_horizon_components"),
            "opportunity_mode": tier.get("opportunity_mode"),
            "opportunity_tier": tier.get("opportunity_tier"),
        }
    )
    for key in WORLD_CONTEXT_FIELDS:
        clean.pop(key, None)
    return clean


def _selection_features(row: dict[str, Any]) -> dict[str, Any]:
    source = row.get("selection_features") if isinstance(row.get("selection_features"), dict) else {}
    unified = row.get("unified_score_payload") if isinstance(row.get("unified_score_payload"), dict) else {}
    out: dict[str, Any] = {}
    for key in (
        "momentum_3d_score",
        "rs_score",
        "adjusted_rs_score",
        "rs_delta_3d",
        "flow_score",
        "sector_flow_score",
        "momentum_score",
        "volatility_score",
        "liquidity_score",
        "observed_1d_performance",
    ):
        if source.get(key) is not None:
            out[key] = source.get(key)
        elif unified.get(key) is not None:
            out[key] = unified.get(key)
        elif row.get(key) is not None:
            out[key] = row.get(key)
    out["event_score"] = 0.0
    return out


def _unified_score(row: dict[str, Any], selection_features: dict[str, Any]) -> dict[str, Any]:
    source = row.get("unified_score_payload") if isinstance(row.get("unified_score_payload"), dict) else {}
    out = {
        key: value
        for key, value in source.items()
        if key not in EVENT_THESIS_KEYS and not str(key).startswith("event_") and not str(key).startswith("thesis_")
    }
    for key, value in selection_features.items():
        out[key] = value
    if out.get("ranking_score") is None:
        out["ranking_score"] = row.get("score") or row.get("short_horizon_score") or 0.0
    out["event_score"] = 0.0
    return out


def _active_factor_values(selection_features: dict[str, Any]) -> dict[str, Any]:
    return {
        "momentum": selection_features.get("momentum_3d_score") or selection_features.get("momentum_score"),
        "rs_score": selection_features.get("adjusted_rs_score") or selection_features.get("rs_score"),
        "flow_score": selection_features.get("flow_score") or selection_features.get("sector_flow_score"),
        "liquidity": selection_features.get("liquidity_score"),
        "volatility_score": selection_features.get("volatility_score"),
        "event_quality": 0.0,
    }


def _risk_inputs(row: dict[str, Any]) -> dict[str, Any]:
    risk = row.get("risk_inputs") if isinstance(row.get("risk_inputs"), dict) else {}
    return {
        key: value
        for key, value in risk.items()
        if key not in EVENT_THESIS_KEYS and "event" not in str(key).lower() and "thesis" not in str(key).lower()
    }


def _input_snapshot_paths(input_dir: Path) -> list[Path]:
    snapshot_dir = input_dir / "daily_selector_artifacts" / "snapshots"
    paths = sorted(snapshot_dir.glob("daily_selector_*.json"))
    if paths:
        return paths
    return sorted((input_dir / "daily_selector_artifacts").glob("daily_selector_*.json"))


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"failed to read {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise SystemExit(f"expected JSON object at {path}")
    return payload


if __name__ == "__main__":
    raise SystemExit(main())
