#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


PHASE_REPORT_FILES = {
    "phase8": "phase8_short_horizon_replay_report.json",
    "phase10": "phase10_risk_policy_report.json",
    "phase11": "phase11_protocol_integration_report.json",
    "phase12e": "phase12e_percent_sizing_report.json",
}


def _load_json(path: Path) -> dict[str, Any]:
    with path.open() as fh:
        data = json.load(fh)
    return data if isinstance(data, dict) else {}


def _metric_entry(baseline: Any, pit: Any) -> dict[str, Any]:
    delta = _numeric_delta(baseline, pit)
    entry = {"baseline": baseline, "pit": pit, "delta": delta}
    if _is_number(baseline) and _is_number(pit) and baseline not in (0, None):
        entry["pct_change"] = round((float(pit) - float(baseline)) / float(baseline), 6)
    else:
        entry["pct_change"] = None
    return entry


def _numeric_delta(baseline: Any, pit: Any) -> float | None:
    if not _is_number(baseline) or not _is_number(pit):
        return None
    return round(float(pit) - float(baseline), 6)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _phase8_diff(baseline: dict[str, Any], pit: dict[str, Any]) -> dict[str, Any]:
    baseline_topn = baseline.get("topn_results") or {}
    pit_topn = pit.get("topn_results") or {}
    metric_paths = {
        "top1_forward_3d_alpha": ("top1", "forward_3d_alpha"),
        "top3_forward_3d_alpha": ("top3", "forward_3d_alpha"),
        "top5_forward_3d_alpha": ("top5", "forward_3d_alpha"),
        "small_trade_forward_3d_alpha": ("small_trade_risk", "forward_3d_alpha"),
    }
    metrics = {
        name: _metric_entry(
            _nested_value(baseline_topn, path),
            _nested_value(pit_topn, path),
        )
        for name, path in metric_paths.items()
    }
    return {
        "metrics": metrics,
        "alpha_decay": {
            "top1_minus_top3": _metric_entry(
                _spread_value(baseline_topn, "top1", "top3"),
                _spread_value(pit_topn, "top1", "top3"),
            ),
            "top3_minus_top5": _metric_entry(
                _spread_value(baseline_topn, "top3", "top5"),
                _spread_value(pit_topn, "top3", "top5"),
            ),
            "top1_minus_top5": _metric_entry(
                _spread_value(baseline_topn, "top1", "top5"),
                _spread_value(pit_topn, "top1", "top5"),
            ),
            "small_trade_minus_top5": _metric_entry(
                _spread_value(baseline_topn, "small_trade_risk", "top5"),
                _spread_value(pit_topn, "small_trade_risk", "top5"),
            ),
        },
    }


def _phase10_diff(baseline: dict[str, Any], pit: dict[str, Any]) -> dict[str, Any]:
    baseline_policies = baseline.get("policy_comparison") or {}
    pit_policies = pit.get("policy_comparison") or {}
    metric_paths = {
        "baseline_weighted_3d_alpha": ("baseline", "weighted_3d_alpha"),
        "followthrough_weighted_3d_alpha": ("followthrough_only_add", "weighted_3d_alpha"),
        "risky_weighted_3d_alpha": ("risky_bucket_followthrough_protocol", "weighted_3d_alpha"),
        "baseline_stop_hit_rate": ("baseline", "stop_hit_rate"),
        "followthrough_alpha_retention": ("followthrough_only_add", "alpha_retention"),
        "risky_alpha_retention": ("risky_bucket_followthrough_protocol", "alpha_retention"),
    }
    metrics = {
        name: _metric_entry(
            _nested_value(baseline_policies, path),
            _nested_value(pit_policies, path),
        )
        for name, path in metric_paths.items()
    }
    return {
        "metrics": metrics,
        "alpha_policy_spread": {
            "followthrough_minus_baseline": _metric_entry(
                _policy_delta(baseline_policies, "followthrough_only_add", "baseline"),
                _policy_delta(pit_policies, "followthrough_only_add", "baseline"),
            ),
            "risky_minus_baseline": _metric_entry(
                _policy_delta(baseline_policies, "risky_bucket_followthrough_protocol", "baseline"),
                _policy_delta(pit_policies, "risky_bucket_followthrough_protocol", "baseline"),
            ),
        },
    }


def _phase11_diff(baseline: dict[str, Any], pit: dict[str, Any]) -> dict[str, Any]:
    baseline_risk = ((baseline.get("risk_improvement") or {}).get("baseline")) or {}
    baseline_proto = ((baseline.get("risk_improvement") or {}).get("protocol_adjusted")) or {}
    pit_risk = ((pit.get("risk_improvement") or {}).get("baseline")) or {}
    pit_proto = ((pit.get("risk_improvement") or {}).get("protocol_adjusted")) or {}
    metric_paths = {
        "baseline_weighted_3d_alpha": ("risk_improvement", "baseline", "weighted_3d_alpha"),
        "protocol_weighted_3d_alpha": ("risk_improvement", "protocol_adjusted", "weighted_3d_alpha"),
        "protocol_alpha_retention": ("risk_improvement", "protocol_adjusted", "alpha_retention"),
    }
    metrics = {
        name: _metric_entry(
            _nested_value(baseline, path),
            _nested_value(pit, path),
        )
        for name, path in metric_paths.items()
    }
    return {
        "metrics": metrics,
        "alpha_policy_spread": {
            "protocol_minus_baseline": _metric_entry(
                _nested_value(baseline_proto, ("weighted_3d_alpha",)),
                _nested_value(pit_proto, ("weighted_3d_alpha",)),
            ),
        },
    }


def _phase12e_diff(baseline: dict[str, Any], pit: dict[str, Any]) -> dict[str, Any]:
    baseline_models = baseline.get("percent_model_comparison") or {}
    pit_models = pit.get("percent_model_comparison") or {}
    model_names = sorted(set(baseline_models) | set(pit_models))
    metrics: dict[str, dict[str, Any]] = {}
    for name in model_names:
        for field in ("total_return", "CAGR", "Sharpe", "max_drawdown"):
            metrics[f"{name}_{field}"] = _metric_entry(
                (baseline_models.get(name) or {}).get(field),
                (pit_models.get(name) or {}).get(field),
            )
    return {
        "metrics": metrics,
        "sizing_curve": {
            "baseline": _ordered_model_curve(baseline_models, field="CAGR"),
            "pit": _ordered_model_curve(pit_models, field="CAGR"),
            "delta": _ordered_model_curve_delta(baseline_models, pit_models, field="CAGR"),
        },
    }


def _ordered_model_curve(models: dict[str, Any], *, field: str) -> dict[str, Any]:
    ordered = [name for name in PHASE12E_ORDER if name in models]
    return {name: (models.get(name) or {}).get(field) for name in ordered}


PHASE12E_ORDER = (
    "top3_1pct",
    "top3_2pct",
    "top3_3pct",
    "top3_5pct",
    "top3_15pct",
    "top3_20pct",
    "top3_25pct",
)


def _ordered_model_curve_delta(
    baseline_models: dict[str, Any],
    pit_models: dict[str, Any],
    *,
    field: str,
) -> dict[str, Any]:
    ordered = [name for name in PHASE12E_ORDER if name in baseline_models or name in pit_models]
    return {
        name: _metric_entry(
            (baseline_models.get(name) or {}).get(field),
            (pit_models.get(name) or {}).get(field),
        )
        for name in ordered
    }


def _nested_value(container: dict[str, Any], path: tuple[str, ...]) -> Any:
    current: Any = container
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _spread_value(container: dict[str, Any], left: str, right: str) -> Any:
    left_value = _nested_value(container, (left, "forward_3d_alpha"))
    right_value = _nested_value(container, (right, "forward_3d_alpha"))
    if not _is_number(left_value) or not _is_number(right_value):
        return None
    return round(float(left_value) - float(right_value), 6)


def _policy_delta(container: dict[str, Any], child: str, baseline_key: str) -> Any:
    child_value = _nested_value(container, (child, "weighted_3d_alpha"))
    baseline_value = _nested_value(container, (baseline_key, "weighted_3d_alpha"))
    if not _is_number(child_value) or not _is_number(baseline_value):
        return None
    return round(float(child_value) - float(baseline_value), 6)


def build_pit_phase_report_diff(*, baseline_dir: Path, pit_dir: Path) -> dict[str, Any]:
    diff: dict[str, Any] = {
        "generated_from": "pit_phase_report_diff",
        "baseline_dir": str(baseline_dir),
        "pit_dir": str(pit_dir),
        "phases": {},
    }
    phase_builders = {
        "phase8": _phase8_diff,
        "phase10": _phase10_diff,
        "phase11": _phase11_diff,
        "phase12e": _phase12e_diff,
    }
    for phase, builder in phase_builders.items():
        baseline_path = _resolve_report_path(baseline_dir, phase)
        pit_path = _resolve_report_path(pit_dir, phase)
        baseline = _load_json(baseline_path) if baseline_path.exists() else {}
        pit = _load_json(pit_path) if pit_path.exists() else {}
        diff["phases"][phase] = {
            "baseline_report": str(baseline_path),
            "pit_report": str(pit_path),
            **builder(baseline, pit),
        }
    return diff


def _resolve_report_path(base_dir: Path, phase: str) -> Path:
    filename = PHASE_REPORT_FILES[phase]
    direct = base_dir / filename
    if direct.exists():
        return direct
    nested = base_dir / phase / filename
    if nested.exists():
        return nested
    return direct


def write_pit_phase_report_diff(*, baseline_dir: Path, pit_dir: Path, out_json: Path) -> dict[str, Any]:
    diff = build_pit_phase_report_diff(baseline_dir=baseline_dir, pit_dir=pit_dir)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(diff, indent=2) + "\n")
    return diff


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare baseline and PIT phase reports.")
    parser.add_argument("--baseline-dir", type=Path, required=True)
    parser.add_argument("--pit-dir", type=Path, required=True)
    parser.add_argument("--out-json", type=Path, default=Path("pit_phase_report_diff.json"))
    args = parser.parse_args()
    diff = write_pit_phase_report_diff(baseline_dir=args.baseline_dir, pit_dir=args.pit_dir, out_json=args.out_json)
    print(json.dumps({"phases": list(diff.get("phases", {}).keys()), "out_json": str(args.out_json)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
