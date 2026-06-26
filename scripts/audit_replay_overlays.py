#!/usr/bin/env python3
"""Audit replay overlays from no-leakage production workflow artifacts.

This script does not fetch market data and does not touch the frozen holdout.
It reads replay JSON artifacts and turns the embedded layer attribution into
focused overlay audit files for risk-off gating, drawdown clusters, stop
regret, and ranking-quality shadow reranks.
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import Counter
from pathlib import Path
from typing import Any


DEFAULT_ARTIFACTS = (
    Path("tmp/agent_v1_candidate_12mo_full_agent_noleak_2026-06-06.json"),
    Path("tmp/agent_v1_candidate_18mo_full_agent_noleak_2026-06-06.json"),
)
DEFAULT_OUT_DIR = Path("tmp/replay_overlay_audit_2026-06-06")


def _safe_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _pct(value: Any) -> str | None:
    numeric = _safe_float(value)
    if numeric is None:
        return None
    return f"{numeric * 100:.2f}%"


def _window_label(path: Path, artifact: dict[str, Any]) -> str:
    name = path.name.lower()
    if "12mo" in name or "12m" in name:
        return "12M"
    if "18mo" in name or "18m" in name:
        return "18M"
    config = artifact.get("config") or {}
    return f"{config.get('start_date', 'unknown')}->{config.get('end_date', 'unknown')}"


def _entry_reason_map(row: dict[str, Any]) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for item in row.get("entry_reason") or []:
        if not isinstance(item, str) or "=" not in item:
            continue
        key, value = item.split("=", 1)
        parsed[key] = value
    return parsed


def _max_drawdown_segment(curve: list[dict[str, Any]]) -> dict[str, Any]:
    peak_value: float | None = None
    peak_date: str | None = None
    max_drawdown = 0.0
    trough_value: float | None = None
    trough_date: str | None = None
    segment_start: str | None = None

    for point in curve:
        value = _safe_float(point.get("net_liquidation"))
        if value is None:
            continue
        if peak_value is None or value > peak_value:
            peak_value = value
            peak_date = point.get("date")
        if not peak_value:
            continue
        drawdown = value / peak_value - 1.0
        if drawdown < max_drawdown:
            max_drawdown = drawdown
            trough_value = value
            trough_date = point.get("date")
            segment_start = peak_date

    return {
        "max_drawdown": round(max_drawdown, 6),
        "peak_date": segment_start,
        "trough_date": trough_date,
        "peak_value": round(peak_value, 2) if peak_value is not None else None,
        "trough_value": round(trough_value, 2) if trough_value is not None else None,
    }


def _flatten_blocked_rows(
    *,
    path: Path,
    label: str,
    artifact: dict[str, Any],
) -> list[dict[str, Any]]:
    deployment = (artifact.get("layer_metrics") or {}).get("deployment") or {}
    audit = deployment.get("failure_memory_audit") or {}
    blocked_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for row in artifact.get("blocked_deployments") or []:
        blocked_by_key[(str(row.get("ticker")), str(row.get("date")))] = row

    rows: list[dict[str, Any]] = []
    for row in audit.get("per_block_audit") or []:
        ticker = str(row.get("ticker"))
        blocked_date = str(row.get("blocked_date"))
        raw = blocked_by_key.get((ticker, blocked_date), {})
        features = raw.get("memory_features") or {}
        alpha_20d = _safe_float(row.get("would_have_alpha_20d"))
        alpha_saved = _safe_float(row.get("alpha_saved_20d"))
        if alpha_saved is None:
            outcome = "unknown"
        elif alpha_saved > 0:
            outcome = "saved_loss"
        elif alpha_saved < 0:
            outcome = "missed_winner"
        else:
            outcome = "neutral"
        rows.append({
            "window": label,
            "artifact": str(path),
            "ticker": ticker,
            "blocked_date": blocked_date,
            "would_have_entry_date": row.get("would_have_entry_date"),
            "would_have_amount": row.get("would_have_amount"),
            "memory_state": row.get("memory_state"),
            "reason": row.get("reason"),
            "grade": raw.get("grade"),
            "score": raw.get("score"),
            "market_regime": features.get("market_regime"),
            "entry_state": features.get("entry_state"),
            "flow_gate": features.get("flow_gate"),
            "event_gate": features.get("event_gate"),
            "would_have_alpha_10d": row.get("would_have_alpha_10d"),
            "would_have_alpha_20d": alpha_20d,
            "alpha_saved_20d": alpha_saved,
            "block_outcome": outcome,
            "thesis": raw.get("thesis"),
        })
    return rows


def _drawdown_trade_rows(
    *,
    path: Path,
    label: str,
    artifact: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    segment = _max_drawdown_segment(artifact.get("portfolio_curve") or [])
    start = segment.get("peak_date")
    end = segment.get("trough_date")
    rows: list[dict[str, Any]] = []
    for trade in artifact.get("trades") or []:
        entry_date = str(trade.get("entry_date") or "")
        in_segment = bool(start and end and start <= entry_date <= end)
        if not in_segment:
            continue
        reason = _entry_reason_map(trade)
        rows.append({
            "window": label,
            "artifact": str(path),
            "drawdown_peak_date": start,
            "drawdown_trough_date": end,
            "ticker": trade.get("ticker"),
            "entry_date": trade.get("entry_date"),
            "exit_date": trade.get("exit_date"),
            "exit_trigger": trade.get("exit_trigger"),
            "return_pct": trade.get("return_pct"),
            "alpha_pct": trade.get("alpha_pct"),
            "pnl": trade.get("pnl"),
            "portfolio_contribution_pct": trade.get("portfolio_contribution_pct"),
            "entry_rank": trade.get("entry_rank"),
            "ranked_score": reason.get("ranked_score"),
            "grade": reason.get("grade"),
            "entry_state": reason.get("entry_state"),
            "market_regime": reason.get("market_regime"),
            "flow_gate": reason.get("flow_gate"),
            "event_gate": reason.get("event_gate"),
            "memory_action": reason.get("memory_action"),
            "exit_reason": trade.get("exit_reason"),
            "thesis": trade.get("thesis"),
        })
    segment["trade_count"] = len(rows)
    segment["trade_pnl"] = round(sum(_safe_float(r.get("pnl")) or 0.0 for r in rows), 2)
    return segment, rows


def _stop_regret_rows(
    *,
    path: Path,
    label: str,
    artifact: dict[str, Any],
) -> list[dict[str, Any]]:
    exit_attr = (artifact.get("layer_metrics") or {}).get("exit_attribution") or {}
    rows: list[dict[str, Any]] = []
    for row in exit_attr.get("top_regret_exits") or []:
        rows.append({
            "window": label,
            "artifact": str(path),
            "ticker": row.get("ticker"),
            "exit_date": row.get("exit_date"),
            "exit_trigger": row.get("exit_trigger"),
            "entry_rank": row.get("entry_rank"),
            "future_5d_alpha": row.get("future_5d_alpha"),
            "future_10d_alpha": row.get("future_10d_alpha"),
            "future_20d_alpha": row.get("future_20d_alpha"),
            "future_5d_return": row.get("future_5d_return"),
            "future_10d_return": row.get("future_10d_return"),
            "future_20d_return": row.get("future_20d_return"),
            "exit_reason": row.get("exit_reason"),
        })
    return rows


def _shadow_rows(
    *,
    path: Path,
    label: str,
    artifact: dict[str, Any],
) -> list[dict[str, Any]]:
    shadow = (artifact.get("layer_metrics") or {}).get("ranking_quality_shadow_audit") or {}
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    examples = list(shadow.get("switch_examples") or []) + list(
        shadow.get("best_switch_examples") or []
    )
    for item in examples:
        raw = item.get("raw_top1") or {}
        quality = item.get("quality_top1") or {}
        attribution = item.get("attribution") or {}
        key = (
            str(item.get("date")),
            str(raw.get("ticker")),
            str(quality.get("ticker")),
        )
        if key in seen:
            continue
        seen.add(key)
        rows.append({
            "window": label,
            "artifact": str(path),
            "date": item.get("date"),
            "classification": item.get("classification"),
            "shadow_delta_20d_alpha": item.get("shadow_delta_20d_alpha"),
            "raw_ticker": raw.get("ticker"),
            "raw_20d_alpha": raw.get("20d_alpha"),
            "raw_score": raw.get("raw_score"),
            "raw_quality_adjusted_score": raw.get("quality_adjusted_score"),
            "raw_extension_score": raw.get("extension_score"),
            "raw_rotation_alignment_score": raw.get("rotation_alignment_score"),
            "raw_grade": raw.get("grade"),
            "raw_entry_state": raw.get("entry_state"),
            "raw_flow_gate": raw.get("flow_gate"),
            "raw_event_gate": raw.get("event_gate"),
            "raw_rules": ",".join(raw.get("ranking_quality_rules") or []),
            "quality_ticker": quality.get("ticker"),
            "quality_20d_alpha": quality.get("20d_alpha"),
            "quality_score": quality.get("raw_score"),
            "quality_quality_adjusted_score": quality.get("quality_adjusted_score"),
            "quality_extension_score": quality.get("extension_score"),
            "quality_rotation_alignment_score": quality.get("rotation_alignment_score"),
            "quality_grade": quality.get("grade"),
            "quality_entry_state": quality.get("entry_state"),
            "quality_flow_gate": quality.get("flow_gate"),
            "quality_event_gate": quality.get("event_gate"),
            "quality_rules": ",".join(quality.get("ranking_quality_rules") or []),
            "raw_extension_bin": attribution.get("raw_extension_bin"),
            "quality_extension_bin": attribution.get("quality_extension_bin"),
            "raw_rotation_bin": attribution.get("raw_rotation_bin"),
            "quality_rotation_bin": attribution.get("quality_rotation_bin"),
        })
    return rows


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = sorted({field for row in rows for field in row})
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def _summarize_artifact(
    *,
    path: Path,
    label: str,
    artifact: dict[str, Any],
    drawdown_segment: dict[str, Any],
    blocked_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    layer_metrics = artifact.get("layer_metrics") or {}
    portfolio = layer_metrics.get("portfolio") or {}
    deployment = layer_metrics.get("deployment") or {}
    shadow = layer_metrics.get("ranking_quality_shadow_audit") or {}
    exit_by_trigger = (layer_metrics.get("exit_attribution") or {}).get("by_trigger") or {}
    hard_stop = exit_by_trigger.get("hard_stop") or {}
    blocked_alpha = [
        value
        for value in (_safe_float(row.get("would_have_alpha_20d")) for row in blocked_rows)
        if value is not None
    ]
    alpha_saved = [
        value
        for value in (_safe_float(row.get("alpha_saved_20d")) for row in blocked_rows)
        if value is not None
    ]
    missed = [row for row in blocked_rows if row.get("block_outcome") == "missed_winner"]
    saved = [row for row in blocked_rows if row.get("block_outcome") == "saved_loss"]
    ticker_missed = Counter(str(row.get("ticker")) for row in missed)
    dd_trades = drawdown_segment.get("trade_count") or 0
    dd_pnl = drawdown_segment.get("trade_pnl")

    return {
        "window": label,
        "artifact": str(path),
        "date_range": {
            "start_date": (artifact.get("config") or {}).get("start_date"),
            "end_date": (artifact.get("config") or {}).get("end_date"),
        },
        "portfolio": {
            "total_return": portfolio.get("total_return"),
            "max_drawdown": portfolio.get("max_drawdown"),
            "drawdown_peak_date": drawdown_segment.get("peak_date"),
            "drawdown_trough_date": drawdown_segment.get("trough_date"),
            "drawdown_trade_count": dd_trades,
            "drawdown_trade_pnl": dd_pnl,
        },
        "risk_off_block": {
            "blocked_count": deployment.get("blocked_count"),
            "audit_rows": len(blocked_rows),
            "avg_would_have_alpha_20d": _mean(blocked_alpha),
            "avg_alpha_saved_20d": _mean(alpha_saved),
            "missed_winner_count": len(missed),
            "saved_loss_count": len(saved),
            "top_missed_winner_tickers": ticker_missed.most_common(10),
        },
        "shadow_rerank": {
            "switch_rate": shadow.get("switch_rate"),
            "avg_shadow_delta_20d": shadow.get("avg_shadow_delta_20d"),
            "positive_switch_rate": shadow.get("positive_switch_rate"),
            "missed_winner_count": shadow.get("missed_winner_count"),
            "worsened_count": (
                (shadow.get("switch_attribution") or {})
                .get("by_classification", {})
                .get("worsened", {})
                .get("switch_count")
            ),
        },
        "hard_stop_regret": {
            "exit_count": hard_stop.get("exit_count"),
            "future_20d_alpha": hard_stop.get("future_20d_alpha"),
            "regret_20d": hard_stop.get("regret_20d"),
        },
        "coverage": artifact.get("coverage"),
        "recommended_interpretation": _interpretation(
            portfolio=portfolio,
            blocked_rows=blocked_rows,
            shadow=shadow,
            hard_stop=hard_stop,
            drawdown_segment=drawdown_segment,
        ),
    }


def _interpretation(
    *,
    portfolio: dict[str, Any],
    blocked_rows: list[dict[str, Any]],
    shadow: dict[str, Any],
    hard_stop: dict[str, Any],
    drawdown_segment: dict[str, Any],
) -> list[str]:
    notes: list[str] = []
    max_dd = _safe_float(portfolio.get("max_drawdown"))
    if max_dd is not None and max_dd < -0.03:
        notes.append(
            "MaxDD is above the target; inspect drawdown cluster sizing before adding broader entry vetoes."
        )
    blocked_alpha = [
        value
        for value in (_safe_float(row.get("would_have_alpha_20d")) for row in blocked_rows)
        if value is not None
    ]
    if blocked_alpha and statistics.mean(blocked_alpha) > 0:
        notes.append(
            "Risk-off blocks have positive forward alpha; keep as audit/sizing signal, not a hard veto."
        )
    if _safe_float(shadow.get("avg_shadow_delta_20d")) is not None and float(
        shadow["avg_shadow_delta_20d"]
    ) < 0:
        notes.append(
            "Ranking-quality shadow rerank is negative; extension penalties should not replace raw Top1 selection."
        )
    future20 = (hard_stop.get("future_20d_alpha") or {}).get("mean_alpha")
    if _safe_float(future20) is not None and float(future20) > 0:
        notes.append(
            "Hard-stop exits show positive future alpha; prioritize stop-regret fixes before stricter entry filters."
        )
    if drawdown_segment.get("trade_count"):
        notes.append(
            "Drawdown is trade-cluster driven; test portfolio heat and correlated high-beta exposure caps."
        )
    return notes


def _variant_commands(artifacts: list[tuple[Path, str, dict[str, Any]]]) -> list[dict[str, Any]]:
    commands: list[dict[str, Any]] = []
    variants = [
        {
            "name": "agent_without_risk_off_hard_veto",
            "args": "--regime-calibration --failure-memory --deployment-rank-cap 1 --hard-stop-shakeout-guard",
            "why": "Tests whether removing only the risk-off entry hard veto recovers missed winners without increasing MaxDD.",
        },
        {
            "name": "agent_catastrophic_hold_20pct",
            "args": "--regime-calibration --failure-memory --deployment-rank-cap 1 --risk-off-entry-filter --hard-stop-shakeout-guard --exit-mode catastrophic_hold --catastrophic-stop-pct 0.20",
            "why": "Isolates whether hard stops, not entries, are causing stop regret.",
        },
        {
            "name": "agent_relaxed_exit_no_quality_rerank",
            "args": "--regime-calibration --failure-memory --deployment-rank-cap 1 --risk-off-entry-filter --hard-stop-shakeout-guard --exit-mode relaxed_engine",
            "why": "Tests a softer exit engine while keeping current entry policy.",
        },
        {
            "name": "agent_shadow_ranking_quality",
            "args": "--regime-calibration --failure-memory --deployment-rank-cap 1 --risk-off-entry-filter --hard-stop-shakeout-guard --ranking-quality-score",
            "why": "Keeps the known-bad shadow rerank quarantined as a validation-only variant.",
        },
    ]
    for artifact_path, label, artifact in artifacts:
        config = artifact.get("config") or {}
        base = (
            "PYTHONPATH=src .venv/bin/python scripts/run_production_workflow_replay.py "
            f"--start-date {config.get('start_date')} "
            f"--end-date {config.get('end_date')} "
            f"--benchmark {config.get('benchmark', 'QQQ')} "
            f"--rebalance-days {config.get('rebalance_days', 1)} "
            f"--initial-cash {config.get('initial_cash', 100000.0)} "
            f"--max-position-pct {config.get('max_position_pct', 0.02)} "
            f"--news-window-days {config.get('news_window_days', 3)} "
            f"--universe {','.join(config.get('universe') or [])} "
        )
        for variant in variants:
            out = (
                f"tmp/{variant['name']}_{label.lower()}_noleak_"
                f"{config.get('end_date')}.json"
            )
            commands.append({
                "window": label,
                "variant": variant["name"],
                "why": variant["why"],
                "json_out": out,
                "command": f"{base}{variant['args']} --json-out {out}",
                "source_artifact": str(artifact_path),
            })
    return commands


def _comparison_rows(summaries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for summary in summaries:
        artifact = str(summary.get("artifact") or "")
        risk = summary.get("risk_off_block") or {}
        hard_stop = summary.get("hard_stop_regret") or {}
        portfolio = summary.get("portfolio") or {}
        rows.append({
            "window": summary.get("window"),
            "artifact": artifact,
            "variant_hint": (
                "without_risk_off_hard_veto"
                if "without_risk_off_hard_veto" in artifact
                else "baseline_candidate"
            ),
            "total_return": portfolio.get("total_return"),
            "max_drawdown": portfolio.get("max_drawdown"),
            "drawdown_peak_date": portfolio.get("drawdown_peak_date"),
            "drawdown_trough_date": portfolio.get("drawdown_trough_date"),
            "drawdown_trade_count": portfolio.get("drawdown_trade_count"),
            "drawdown_trade_pnl": portfolio.get("drawdown_trade_pnl"),
            "blocked_count": risk.get("blocked_count"),
            "blocked_avg_would_have_alpha_20d": risk.get("avg_would_have_alpha_20d"),
            "blocked_missed_winner_count": risk.get("missed_winner_count"),
            "hard_stop_future_20d_alpha": (
                (hard_stop.get("future_20d_alpha") or {}).get("mean_alpha")
            ),
            "hard_stop_future_20d_win_rate": (
                (hard_stop.get("future_20d_alpha") or {}).get("win_rate")
            ),
        })
    return rows


def audit_artifacts(artifact_paths: list[Path], out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    loaded: list[tuple[Path, str, dict[str, Any]]] = []
    for path in artifact_paths:
        artifact = json.loads(path.read_text())
        loaded.append((path, _window_label(path, artifact), artifact))

    all_blocked: list[dict[str, Any]] = []
    all_drawdown: list[dict[str, Any]] = []
    all_stop_regret: list[dict[str, Any]] = []
    all_shadow: list[dict[str, Any]] = []
    summaries: list[dict[str, Any]] = []

    for path, label, artifact in loaded:
        blocked = _flatten_blocked_rows(path=path, label=label, artifact=artifact)
        segment, drawdown_rows = _drawdown_trade_rows(
            path=path,
            label=label,
            artifact=artifact,
        )
        stop_regret = _stop_regret_rows(path=path, label=label, artifact=artifact)
        shadow_rows = _shadow_rows(path=path, label=label, artifact=artifact)
        all_blocked.extend(blocked)
        all_drawdown.extend(drawdown_rows)
        all_stop_regret.extend(stop_regret)
        all_shadow.extend(shadow_rows)
        summaries.append(
            _summarize_artifact(
                path=path,
                label=label,
                artifact=artifact,
                drawdown_segment=segment,
                blocked_rows=blocked,
            )
        )

    _write_csv(out_dir / "risk_off_block_audit.csv", all_blocked)
    _write_csv(out_dir / "drawdown_trade_audit.csv", all_drawdown)
    _write_csv(out_dir / "stop_regret_audit.csv", all_stop_regret)
    _write_csv(out_dir / "shadow_rerank_audit.csv", all_shadow)
    comparison_rows = _comparison_rows(summaries)
    _write_csv(out_dir / "variant_comparison.csv", comparison_rows)
    variant_commands = _variant_commands(loaded)
    result = {
        "artifacts": [str(path) for path, _, _ in loaded],
        "outputs": {
            "risk_off_block_audit": str(out_dir / "risk_off_block_audit.csv"),
            "drawdown_trade_audit": str(out_dir / "drawdown_trade_audit.csv"),
            "stop_regret_audit": str(out_dir / "stop_regret_audit.csv"),
            "shadow_rerank_audit": str(out_dir / "shadow_rerank_audit.csv"),
            "variant_comparison": str(out_dir / "variant_comparison.csv"),
            "summary": str(out_dir / "summary.json"),
            "variant_commands": str(out_dir / "variant_commands.json"),
        },
        "summaries": summaries,
        "variant_commands": variant_commands,
    }
    (out_dir / "summary.json").write_text(json.dumps(result, indent=2, sort_keys=True))
    (out_dir / "variant_commands.json").write_text(
        json.dumps(variant_commands, indent=2, sort_keys=True)
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Audit risk, stop, and rerank overlays from no-leakage replay JSON artifacts."
    )
    parser.add_argument(
        "artifacts",
        nargs="*",
        type=Path,
        default=list(DEFAULT_ARTIFACTS),
        help="Replay JSON artifacts to audit.",
    )
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args()

    result = audit_artifacts(args.artifacts, args.out_dir)
    print(f"Wrote overlay audit to {args.out_dir}")
    for summary in result["summaries"]:
        window = summary["window"]
        portfolio = summary["portfolio"]
        risk = summary["risk_off_block"]
        shadow = summary["shadow_rerank"]
        hard_stop = summary["hard_stop_regret"]
        print(
            f"{window}: return={_pct(portfolio['total_return'])} "
            f"maxDD={_pct(portfolio['max_drawdown'])} "
            f"blocked20d={_pct(risk['avg_would_have_alpha_20d'])} "
            f"shadowDelta20d={_pct(shadow['avg_shadow_delta_20d'])} "
            f"hardStopFuture20d={_pct((hard_stop['future_20d_alpha'] or {}).get('mean_alpha'))}"
        )


if __name__ == "__main__":
    main()
