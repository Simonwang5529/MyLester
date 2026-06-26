from __future__ import annotations

import csv
import json
import statistics
from pathlib import Path
from typing import Any

COMPONENTS = ("flow", "rs", "momentum", "event", "catalyst")


def build_tier_attribution_audit(
    rows: list[dict[str, Any]],
    *,
    min_tier1_rows: int = 30,
) -> dict[str, Any]:
    tier1 = [_normalize_tier1_row(row) for row in rows if row.get("opportunity_tier") == "TIER_1_SIGNIFICANT"]
    labeled = [row for row in rows if row.get("forward_3d") is not None]
    inferred_required = _infer_required_components(tier1)
    remove_one = _remove_one_audit(labeled, tier1=tier1, required_components=inferred_required)
    rebuild = _rebuild_hypothesis(remove_one)
    winner_loser = _winner_loser_attribution(tier1)
    identifiability = _component_identifiability(winner_loser)
    return {
        "generated_from": "tier_attribution_framework",
        "input_row_count": len(rows),
        "tier1_count": len(tier1),
        "inferred_required_components": list(inferred_required),
        "tier1_component_ledger": tier1,
        "winner_loser_attribution": winner_loser,
        "component_identifiability": identifiability,
        "remove_one_audit": remove_one,
        "rebuild_hypothesis": rebuild,
        "final_verdict": _verdict(tier1, remove_one, identifiability, min_tier1_rows=min_tier1_rows),
    }


def write_tier_attribution_outputs(rows: list[dict[str, Any]], *, out_dir: str | Path) -> dict[str, Any]:
    output_dir = Path(out_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    report = build_tier_attribution_audit(rows)
    (output_dir / "tier_attribution_report.json").write_text(json.dumps(report, indent=2))
    (output_dir / "tier_attribution_summary.md").write_text(_summary_markdown(report))
    _write_ledger_csv(output_dir / "tier1_component_ledger.csv", report["tier1_component_ledger"])
    _write_winner_loser_csv(
        output_dir / "tier1_winner_loser_attribution.csv",
        report["winner_loser_attribution"]["components"],
    )
    _write_remove_one_csv(output_dir / "tier1_remove_one_audit.csv", report["remove_one_audit"])
    (output_dir / "tier_hierarchy_rebuild_hypothesis.json").write_text(
        json.dumps(report["rebuild_hypothesis"], indent=2)
    )
    return report


def _normalize_tier1_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "date": row.get("date"),
        "ticker": row.get("ticker"),
        "tier": "TIER_1",
        "flow_support": bool(row.get("flow_support")),
        "rs_support": bool(row.get("rs_support")),
        "momentum_support": bool(row.get("momentum_support")),
        "event_support": bool(row.get("event_support")),
        "catalyst_support": bool(row.get("catalyst_support")),
        "future_3d_alpha": _round(row.get("forward_3d")),
        "mfe": _round(row.get("mfe")),
        "mae": _round(row.get("mae")),
    }


def _winner_loser_attribution(tier1: list[dict[str, Any]]) -> dict[str, Any]:
    winners = [row for row in tier1 if (_float(row.get("future_3d_alpha")) or 0.0) > 0]
    losers = [row for row in tier1 if (_float(row.get("future_3d_alpha")) or 0.0) < 0]
    components = {}
    for component in COMPONENTS:
        key = f"{component}_support"
        winner_frequency = _frequency(winners, key)
        loser_frequency = _frequency(losers, key)
        components[component] = {
            "winner_frequency": winner_frequency,
            "loser_frequency": loser_frequency,
            "winner_minus_loser": _round_none(
                None if winner_frequency is None or loser_frequency is None else winner_frequency - loser_frequency
            ),
        }
    return {
        "winner_count": len(winners),
        "loser_count": len(losers),
        "components": components,
    }


def _component_identifiability(winner_loser: dict[str, Any]) -> dict[str, Any]:
    deltas = [
        abs(float(payload["winner_minus_loser"]))
        for payload in winner_loser["components"].values()
        if payload.get("winner_minus_loser") is not None
    ]
    max_delta = max(deltas) if deltas else None
    return {
        "identifiable": max_delta is not None and max_delta >= 0.05,
        "max_winner_loser_frequency_delta": _round_none(max_delta),
    }


def _remove_one_audit(
    rows: list[dict[str, Any]],
    *,
    tier1: list[dict[str, Any]],
    required_components: tuple[str, ...],
) -> dict[str, dict[str, Any]]:
    baseline = tier1
    result = {"baseline": _metrics(baseline)}
    for component in COMPONENTS:
        required = tuple(name for name in required_components if name != component)
        cohort = [row for row in rows if _has_all_components(row, required)]
        metrics = _metrics(cohort)
        result[f"without_{component}"] = {
            **metrics,
            "forward_3d_alpha_delta": _delta(metrics.get("forward_3d_alpha"), result["baseline"].get("forward_3d_alpha")),
            "hit_rate_delta": _delta(metrics.get("hit_rate"), result["baseline"].get("hit_rate")),
            "mfe_delta": _delta(metrics.get("mfe"), result["baseline"].get("mfe")),
            "mae_delta": _delta(metrics.get("mae"), result["baseline"].get("mae")),
        }
    return result


def _rebuild_hypothesis(remove_one: dict[str, dict[str, Any]]) -> dict[str, Any]:
    negative_or_noise = []
    positive_required = []
    for component in COMPONENTS:
        metrics = remove_one.get(f"without_{component}") or {}
        alpha_delta = _float(metrics.get("forward_3d_alpha_delta"))
        hit_delta = _float(metrics.get("hit_rate_delta"))
        if alpha_delta is not None and alpha_delta >= 0.002 and (hit_delta is None or hit_delta >= 0):
            negative_or_noise.append(component)
        elif alpha_delta is not None and alpha_delta <= -0.002:
            positive_required.append(component)
    return {
        "rename_current_tier1_to": "TIER_1_CONFLUENCE",
        "negative_or_noise_components": negative_or_noise,
        "positive_required_components": positive_required,
        "candidate_hierarchy": {
            "daily_profit_engine": ["momentum", "rs", "flow"],
            "confluence_engine": ["momentum", "rs", "flow", "event"],
            "systemic_opportunity_engine": ["market_drawdown", "recovery", "macro_support"],
        },
    }


def _metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    f3 = _values(rows, "forward_3d")
    if not f3:
        f3 = _values(rows, "future_3d_alpha")
    mfe = _values(rows, "mfe")
    mae = _values(rows, "mae")
    return {
        "count": len(rows),
        "forward_3d_alpha": _mean(f3),
        "hit_rate": _hit_rate(f3),
        "mfe": _mean(mfe),
        "mae": _mean(mae),
    }


def _infer_required_components(tier1: list[dict[str, Any]]) -> tuple[str, ...]:
    required = []
    for component in COMPONENTS:
        frequency = _frequency(tier1, f"{component}_support")
        if frequency is not None and frequency >= 0.95:
            required.append(component)
    return tuple(required)


def _verdict(
    tier1: list[dict[str, Any]],
    remove_one: dict[str, dict[str, Any]],
    identifiability: dict[str, Any],
    *,
    min_tier1_rows: int,
) -> str:
    if len(tier1) < min_tier1_rows:
        return "TIER_ATTRIBUTION_SAMPLE_LIMITED"
    if not identifiability["identifiable"]:
        return "TIER_DEFINITION_NOT_IDENTIFIABLE"
    negative = _rebuild_hypothesis(remove_one)["negative_or_noise_components"]
    if negative:
        return "TIER_DEFINITION_NEEDS_REBUILD"
    return "TIER_DEFINITION_COMPONENTS_SUPPORTED"


def _summary_markdown(report: dict[str, Any]) -> str:
    remove_one = report["remove_one_audit"]
    hypothesis = report["rebuild_hypothesis"]
    lines = [
        "# Tier Attribution Summary",
        "",
        f"Final verdict: `{report['final_verdict']}`",
        f"TIER_1 sample count: {report['tier1_count']}",
        f"Inferred required components: {', '.join(report['inferred_required_components']) or 'none'}",
        f"Component identifiable: {report['component_identifiability']['identifiable']}",
        "",
        "## Remove-One Audit",
        "| Variant | N | 3D alpha | Hit rate | MFE | MAE | Alpha delta |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for key, metrics in remove_one.items():
        lines.append(
            f"| {key} | {metrics.get('count')} | {_pct(metrics.get('forward_3d_alpha'))} | "
            f"{_pct(metrics.get('hit_rate'))} | {_pct(metrics.get('mfe'))} | "
            f"{_pct(metrics.get('mae'))} | {_pct(metrics.get('forward_3d_alpha_delta'))} |"
        )
    lines.extend(
        [
            "",
            "## Rebuild Hypothesis",
            f"- Rename current TIER_1 to `{hypothesis['rename_current_tier1_to']}`.",
            f"- Negative/noise components: {', '.join(hypothesis['negative_or_noise_components']) or 'none'}",
            f"- Positive required components: {', '.join(hypothesis['positive_required_components']) or 'none'}",
            "",
            "This audit explains why TIER_1 underperformed TIER_2; it does not tune thresholds.",
            "",
        ]
    )
    return "\n".join(lines)


def _write_ledger_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fieldnames = [
        "date",
        "ticker",
        "tier",
        "flow_support",
        "rs_support",
        "momentum_support",
        "event_support",
        "catalyst_support",
        "future_3d_alpha",
        "mfe",
        "mae",
    ]
    _write_csv(path, rows, fieldnames)


def _write_winner_loser_csv(path: Path, components: dict[str, dict[str, Any]]) -> None:
    rows = [{"component": name, **payload} for name, payload in components.items()]
    _write_csv(path, rows, ["component", "winner_frequency", "loser_frequency", "winner_minus_loser"])


def _write_remove_one_csv(path: Path, payload: dict[str, dict[str, Any]]) -> None:
    rows = [{"variant": name, **metrics} for name, metrics in payload.items()]
    _write_csv(
        path,
        rows,
        ["variant", "count", "forward_3d_alpha", "hit_rate", "mfe", "mae", "forward_3d_alpha_delta", "hit_rate_delta", "mfe_delta", "mae_delta"],
    )


def _write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _has_all_components(row: dict[str, Any], components: tuple[str, ...]) -> bool:
    return all(bool(row.get(f"{component}_support")) for component in components)


def _frequency(rows: list[dict[str, Any]], key: str) -> float | None:
    if not rows:
        return None
    return round(sum(1 for row in rows if row.get(key)) / len(rows), 6)


def _values(rows: list[dict[str, Any]], key: str) -> list[float]:
    values = []
    for row in rows:
        value = _float(row.get(key))
        if value is not None:
            values.append(value)
    return values


def _mean(values: list[float]) -> float | None:
    return round(statistics.mean(values), 6) if values else None


def _hit_rate(values: list[float]) -> float | None:
    return round(sum(1 for value in values if value > 0) / len(values), 6) if values else None


def _delta(left: Any, right: Any) -> float | None:
    left_value = _float(left)
    right_value = _float(right)
    if left_value is None or right_value is None:
        return None
    return round(left_value - right_value, 6)


def _pct(value: Any) -> str:
    parsed = _float(value)
    if parsed is None:
        return ""
    return f"{parsed * 100:.2f}%"


def _round(value: Any) -> float | None:
    parsed = _float(value)
    return round(parsed, 6) if parsed is not None else None


def _round_none(value: float | None) -> float | None:
    return round(value, 6) if value is not None else None


def _float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None
