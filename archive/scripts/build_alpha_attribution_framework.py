#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
_SCRIPTS = _ROOT / "scripts"
for path in (str(_SRC), str(_SCRIPTS)):
    if path not in sys.path:
        sys.path.insert(0, path)

from mypeice.agents.investment.alpha_attribution_framework import (  # noqa: E402
    build_alpha_attribution_report,
    build_current_vs_shadow_replay_report,
    build_layer_ablation_report,
    empty_no_discovery_report,
    load_json,
    write_json,
)
from mypeice.agents.investment.real_alpha_test import DEFAULT_ALPHA_UNIVERSE  # noqa: E402
from run_production_workflow_replay import ReplayPolicy, run_replay  # noqa: E402


def _policy_full() -> ReplayPolicy:
    return ReplayPolicy(
        enable_regime_calibration=True,
        enable_failure_memory=True,
        failure_memory_shadow=True,
        deployment_rank_cap=1,
        risk_off_entry_filter=True,
        risk_off_downsize_multiplier=0.55,
        risk_off_weak_threshold=0.45,
        risk_off_allow_weak_multiplier=0.35,
        hard_stop_shakeout_guard=True,
        failure_memory_strategy="experience",
        enable_experience_read=True,
        enable_experience_write=True,
    )


def _policy_no_context() -> ReplayPolicy:
    return ReplayPolicy(
        enable_regime_calibration=False,
        enable_failure_memory=False,
        failure_memory_shadow=False,
        deployment_rank_cap=1,
        risk_off_entry_filter=True,
        risk_off_downsize_multiplier=0.55,
        risk_off_weak_threshold=0.45,
        risk_off_allow_weak_multiplier=0.35,
        hard_stop_shakeout_guard=True,
        failure_memory_strategy="legacy",
        enable_experience_read=False,
        enable_experience_write=False,
    )


def _policy_no_risk() -> ReplayPolicy:
    return ReplayPolicy(
        enable_regime_calibration=True,
        enable_failure_memory=False,
        failure_memory_shadow=False,
        deployment_rank_cap=1,
        risk_off_entry_filter=False,
        hard_stop_shakeout_guard=False,
        failure_memory_strategy="legacy",
        enable_experience_read=False,
        enable_experience_write=False,
    )


def _policy_shadow() -> ReplayPolicy:
    return ReplayPolicy(
        enable_regime_calibration=True,
        enable_failure_memory=True,
        failure_memory_shadow=True,
        deployment_rank_cap=1,
        risk_off_entry_filter=True,
        risk_off_downsize_multiplier=0.55,
        risk_off_weak_threshold=0.45,
        risk_off_allow_weak_multiplier=0.35,
        hard_stop_shakeout_guard=True,
        failure_memory_strategy="experience",
        enable_experience_read=True,
        enable_experience_write=True,
        use_ranking_quality_score=True,
    )


def _run_variant(
    *,
    full_report: dict[str, Any],
    out_path: Path,
    policy: ReplayPolicy,
    no_news_fetch: bool,
    force: bool,
) -> dict[str, Any]:
    if out_path.exists() and not force:
        return load_json(out_path)
    config = full_report.get("config") or {}
    start_date = config.get("start_date")
    end_date = config.get("end_date")
    if not start_date or not end_date:
        raise ValueError("Full replay report must include config.start_date and config.end_date")
    if isinstance(start_date, str):
        start_date = date.fromisoformat(start_date)
    if isinstance(end_date, str):
        end_date = date.fromisoformat(end_date)
    report = run_replay(
        start_date=start_date,
        end_date=end_date,
        universe=tuple(config.get("universe") or DEFAULT_ALPHA_UNIVERSE),
        benchmark=str(config.get("benchmark") or "QQQ"),
        rebalance_days=int(config.get("rebalance_days") or 1),
        initial_cash=float(config.get("initial_cash") or 100000.0),
        max_position_pct=float(config.get("max_position_pct") or 0.02),
        news_window_days=int(config.get("news_window_days") or 3),
        min_dollar_volume=5_000_000.0,
        fetch_news=not no_news_fetch,
        policy=policy,
        ranking_mode=str(config.get("ranking_mode") or "NEXTGEN"),
    )
    write_json(out_path, report)
    return report


def _empty_no_execution_report(full_report: dict[str, Any]) -> dict[str, Any]:
    report = empty_no_discovery_report(full_report)
    report["scorecard_rows"] = list(full_report.get("scorecard_rows") or [])
    report["ablation_note"] = "Synthetic no-execution baseline: candidates exist, but no portfolio orders execute."
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Priority 1 alpha attribution framework reports.")
    parser.add_argument("--full-report", default=str(_ROOT / "full_agent_replay_24m.json"))
    parser.add_argument("--out-dir", default=str(_ROOT))
    parser.add_argument("--run-missing", action="store_true", help="Run missing replay variants for No Context, No Risk, and Shadow.")
    parser.add_argument("--force-rerun", action="store_true")
    parser.add_argument("--no-news-fetch", action="store_true")
    args = parser.parse_args()

    out_dir = Path(args.out_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    full_path = Path(args.full_report).expanduser().resolve()
    full = load_json(full_path)

    no_context_path = out_dir / "alpha_ablation_no_context_replay.json"
    no_risk_path = out_dir / "alpha_ablation_no_risk_replay.json"
    shadow_path = out_dir / "historical_shadow_replay.json"

    variants: dict[str, dict[str, Any] | None] = {
        "Full system": full,
        "No Discovery": empty_no_discovery_report(full),
        "No Context": load_json(no_context_path) if no_context_path.exists() else None,
        "No Risk": load_json(no_risk_path) if no_risk_path.exists() else None,
        "No Execution": _empty_no_execution_report(full),
    }
    shadow = load_json(shadow_path) if shadow_path.exists() else None

    if args.run_missing:
        variants["No Context"] = _run_variant(
            full_report=full,
            out_path=no_context_path,
            policy=_policy_no_context(),
            no_news_fetch=args.no_news_fetch,
            force=args.force_rerun,
        )
        variants["No Risk"] = _run_variant(
            full_report=full,
            out_path=no_risk_path,
            policy=_policy_no_risk(),
            no_news_fetch=args.no_news_fetch,
            force=args.force_rerun,
        )
        shadow = _run_variant(
            full_report=full,
            out_path=shadow_path,
            policy=_policy_shadow(),
            no_news_fetch=args.no_news_fetch,
            force=args.force_rerun,
        )

    measured_variants = {key: value for key, value in variants.items() if value is not None}
    alpha_report = build_alpha_attribution_report({"full": full})
    layer_report = build_layer_ablation_report(measured_variants)
    if shadow is None:
        current_shadow_report = {
            "report_type": "current_vs_shadow_replay",
            "status": "missing_shadow_replay",
            "reason": "Run with --run-missing to execute historical shadow replay on the same period.",
            "current_report": str(full_path),
            "expected_shadow_report": str(shadow_path),
        }
    else:
        current_shadow_report = build_current_vs_shadow_replay_report(full, shadow)

    write_json(out_dir / "alpha_attribution_report.json", alpha_report)
    write_json(out_dir / "layer_ablation_report.json", layer_report)
    write_json(out_dir / "current_vs_shadow_replay_report.json", current_shadow_report)

    print(f"Wrote {out_dir / 'alpha_attribution_report.json'}")
    print(f"Wrote {out_dir / 'layer_ablation_report.json'}")
    print(f"Wrote {out_dir / 'current_vs_shadow_replay_report.json'}")


if __name__ == "__main__":
    main()
