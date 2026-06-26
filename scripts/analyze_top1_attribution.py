#!/usr/bin/env python3
"""Top1 attribution analysis for baseline vs lagged-features replay outputs.

This utility only reads replay artifacts and computes causal deltas for every date where
Top1 changes. It does not modify scoring and does not run replay.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _safe_path(v: str) -> Path:
    return Path(v).expanduser().resolve()


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> float | None:
    return _to_float(value)


def _to_str(value: Any) -> str:
    if value is None:
        return ""
    s = str(value).strip()
    return s


def _extract_date(row: dict[str, Any]) -> str:
    return _to_str(row.get("signal_date") or row.get("date"))


def _extract_score(row: dict[str, Any]) -> float | None:
    for key in ("final_ranking_score", "ranking_score", "score"):
        value = _to_float(row.get(key))
        if value is not None:
            return value
    return None


def _build_daily_rankings(rows: list[dict[str, Any]]) -> dict[str, list[tuple[str, float, dict[str, Any]]]]:
    buckets: dict[str, list[tuple[str, float, dict[str, Any]]]] = defaultdict(list)
    for row in rows:
        if not isinstance(row, dict):
            continue
        day = _extract_date(row)
        ticker = _to_str(row.get("ticker") or "").upper()
        score = _extract_score(row)
        if not day or not ticker or score is None:
            continue
        buckets[day].append((ticker, score, row))

    return {
        day: sorted(items, key=lambda item: item[1], reverse=True)
        for day, items in buckets.items()
    }


def _load_rows(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"Unexpected report format in {path}: root is not an object")
    rows = data.get("scorecard_rows")
    if not isinstance(rows, list):
        raise ValueError(f"Missing or invalid scorecard_rows in {path}")
    return rows


def _to_components(row: dict[str, Any]) -> dict[str, float]:
    components: dict[str, float] = {}
    raw = row.get("ranking_components")
    if not isinstance(raw, dict):
        return components
    for name, payload in raw.items():
        if not isinstance(payload, dict):
            continue
        value = payload.get("contribution")
        if value is None:
            value = payload.get("value")
        parsed = _to_float(value)
        if parsed is None:
            continue
        components[str(name)] = round(parsed, 6)
    return components


def _extract_factor_values(row: dict[str, Any]) -> dict[str, Any]:
    raw = row.get("active_factor_values")
    if not isinstance(raw, dict):
        return {}
    return dict(raw)


def _feature_family(name: str) -> str:
    key = name.lower()

    explicit = {
        "capital_flow_score": "flow",
        "sector_flow": "flow",
        "industry_flow": "flow",
        "liquidity": "flow",
        "rotation_alignment": "rotation",
        "momentum": "momentum",
        "relative_strength": "momentum",
        "pattern_confidence": "regime",
        "regime_confidence": "regime",
        "regime_fit_score": "regime",
        "regime_router_score": "regime",
        "pattern_expectation_score": "event",
        "event_quality": "event",
        "thesis_score": "thesis",
        "thesis_directness_score": "thesis",
        "predictive_signal_score": "thesis",
        "experience_score": "experience",
        "failure_score": "experience",
        "failure_memory_score": "experience",
        "survivor_score": "experience",
        "extension_score": "thesis",
        "confirmation_score": "thesis",
        "profit_quality_score": "thesis",
        "upside_quality": "thesis",
        "catalyst_quality": "thesis",
    }

    if key in explicit:
        return explicit[key]

    if "flow" in key:
        return "flow"
    if "thesis" in key or "predictive" in key:
        return "thesis"
    if "failure" in key or "experience" in key or "survivor" in key:
        return "experience"
    if "rotation" in key or "momentum" in key or "relative_strength" in key:
        return "rotation"
    if "event" in key or "news" in key:
        return "event"
    if "regime" in key or "pattern" in key:
        return "regime"
    if "quality" in key or "catalyst" in key or "profit" in key or "upside" in key:
        return "quality"
    return "other"


def _event_signature(context: Any) -> list[str]:
    if not isinstance(context, dict):
        return []
    events = context.get("recent_events")
    if not isinstance(events, list):
        return []

    out: list[str] = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        uid = _to_str(
            ev.get("id")
            or ev.get("event_id")
            or ev.get("url")
            or ev.get("link")
            or ev.get("title")
            or ""
        )
        if not uid:
            continue
        out.append(uid)
    out.sort()
    return out


def _event_delta_row(base_row: dict[str, Any], lag_row: dict[str, Any]) -> dict[str, Any]:
    base_news_count = _to_float(base_row.get("news_count"))
    lag_news_count = _to_float(lag_row.get("news_count"))

    base_event_gate = _to_str(base_row.get("event_gate"))
    lag_event_gate = _to_str(lag_row.get("event_gate"))

    base_events = _event_signature(base_row.get("world_model_context"))
    lag_events = _event_signature(lag_row.get("world_model_context"))
    base_set = set(base_events)
    lag_set = set(lag_events)

    intersect = sorted(base_set & lag_set)
    added = sorted(lag_set - base_set)
    removed = sorted(base_set - lag_set)

    event_quality_base = _to_float((base_row.get("active_factor_values") or {}).get("event_quality"))
    event_quality_lag = _to_float((lag_row.get("active_factor_values") or {}).get("event_quality"))

    return {
        "news_count": {
            "baseline": base_news_count,
            "lagged": lag_news_count,
            "delta": None if base_news_count is None or lag_news_count is None else round(lag_news_count - base_news_count, 6),
        },
        "event_gate": {
            "baseline": base_event_gate,
            "lagged": lag_event_gate,
            "changed": base_event_gate != lag_event_gate,
        },
        "event_quality": {
            "baseline": event_quality_base,
            "lagged": event_quality_lag,
            "delta": None if event_quality_base is None or event_quality_lag is None else round(event_quality_lag - event_quality_base, 6),
        },
        "event_signature": {
            "baseline_count": len(base_events),
            "lagged_count": len(lag_events),
            "intersection_count": len(intersect),
            "added": added[:20],
            "removed": removed[:20],
        },
    }


def _regime_shadow(row: dict[str, Any]) -> dict[str, Any]:
    raw = row.get("regime_router_shadow")
    if not isinstance(raw, dict):
        return {
            "market_regime": None,
            "active_pipeline": None,
            "router_score": None,
            "pattern_score": None,
            "pattern_confidence": None,
            "ranking_delta_vs_base": None,
        }
    return {
        "market_regime": _to_str(raw.get("market_regime")) or None,
        "active_pipeline": _to_str(raw.get("active_pipeline")) or None,
        "router_score": _to_float(raw.get("router_score")),
        "pattern_score": _to_float(raw.get("pattern_score")),
        "pattern_confidence": _to_float(raw.get("pattern_confidence")),
        "ranking_delta_vs_base": _to_float(raw.get("ranking_delta_vs_base")),
    }


def _regime_delta_row(base_row: dict[str, Any], lag_row: dict[str, Any]) -> dict[str, Any]:
    base = _regime_shadow(base_row)
    lag = _regime_shadow(lag_row)

    return {
        "market_regime": {
            "baseline": base["market_regime"],
            "lagged": lag["market_regime"],
            "changed": base["market_regime"] != lag["market_regime"],
        },
        "active_pipeline": {
            "baseline": base["active_pipeline"],
            "lagged": lag["active_pipeline"],
            "changed": base["active_pipeline"] != lag["active_pipeline"],
        },
        "router_score": {
            "baseline": base["router_score"],
            "lagged": lag["router_score"],
            "delta": None if base["router_score"] is None or lag["router_score"] is None else round(lag["router_score"] - base["router_score"], 6),
        },
        "pattern_score": {
            "baseline": base["pattern_score"],
            "lagged": lag["pattern_score"],
            "delta": None if base["pattern_score"] is None or lag["pattern_score"] is None else round(lag["pattern_score"] - base["pattern_score"], 6),
        },
        "pattern_confidence": {
            "baseline": base["pattern_confidence"],
            "lagged": lag["pattern_confidence"],
            "delta": None if base["pattern_confidence"] is None or lag["pattern_confidence"] is None else round(lag["pattern_confidence"] - base["pattern_confidence"], 6),
        },
        "ranking_delta_vs_base": {
            "baseline": base["ranking_delta_vs_base"],
            "lagged": lag["ranking_delta_vs_base"],
            "delta": None if base["ranking_delta_vs_base"] is None or lag["ranking_delta_vs_base"] is None else round(lag["ranking_delta_vs_base"] - base["ranking_delta_vs_base"], 6),
        },
    }


def _split_thesis(text: str) -> list[str]:
    if not text:
        return []
    return [part for part in text.split(":") if part]


def _thesis_delta_row(base_row: dict[str, Any], lag_row: dict[str, Any]) -> dict[str, Any]:
    base = _to_str(base_row.get("thesis"))
    lag = _to_str(lag_row.get("thesis"))
    base_parts = _split_thesis(base)
    lag_parts = _split_thesis(lag)
    return {
        "baseline": base,
        "lagged": lag,
        "changed": base != lag,
        "baseline_parts": base_parts,
        "lagged_parts": lag_parts,
        "part_count_delta": len(lag_parts) - len(base_parts),
    }


def _experience_delta_row(base_row: dict[str, Any], lag_row: dict[str, Any]) -> dict[str, Any]:
    base_probe = base_row.get("experience_replay_probe") or {}
    lag_probe = lag_row.get("experience_replay_probe") or {}
    if not isinstance(base_probe, dict):
        base_probe = {}
    if not isinstance(lag_probe, dict):
        lag_probe = {}

    base_decision = base_probe.get("decision") if isinstance(base_probe.get("decision"), dict) else {}
    lag_decision = lag_probe.get("decision") if isinstance(lag_probe.get("decision"), dict) else {}
    if not isinstance(base_decision, dict):
        base_decision = {}
    if not isinstance(lag_decision, dict):
        lag_decision = {}

    base_fields = {
        "eligible_for_ranking": base_decision.get("eligible_for_ranking"),
        "status": base_decision.get("status"),
        "recommendation": base_decision.get("recommendation"),
        "score_delta": _to_float(base_decision.get("score_delta")),
        "confidence": _to_float(base_decision.get("confidence")),
        "sample_count": _to_float(base_decision.get("sample_count")),
        "future_20d_alpha": _to_float(base_decision.get("future_20d_alpha")),
    }
    lag_fields = {
        "eligible_for_ranking": lag_decision.get("eligible_for_ranking"),
        "status": lag_decision.get("status"),
        "recommendation": lag_decision.get("recommendation"),
        "score_delta": _to_float(lag_decision.get("score_delta")),
        "confidence": _to_float(lag_decision.get("confidence")),
        "sample_count": _to_float(lag_decision.get("sample_count")),
        "future_20d_alpha": _to_float(lag_decision.get("future_20d_alpha")),
    }

    return {
        "agent": {
            "baseline": _to_str(base_probe.get("agent")),
            "lagged": _to_str(lag_probe.get("agent")),
            "changed": _to_str(base_probe.get("agent")) != _to_str(lag_probe.get("agent")),
        },
        "context_key": {
            "baseline": _to_str(base_decision.get("context_key")),
            "lagged": _to_str(lag_decision.get("context_key")),
            "changed": _to_str(base_decision.get("context_key")) != _to_str(lag_decision.get("context_key")),
        },
        "pattern_key": {
            "baseline": _to_str(base_decision.get("pattern_key")),
            "lagged": _to_str(lag_decision.get("pattern_key")),
            "changed": _to_str(base_decision.get("pattern_key")) != _to_str(lag_decision.get("pattern_key")),
        },
        "decision": {
            "baseline": base_fields,
            "lagged": lag_fields,
            "score_delta": None
            if base_fields["score_delta"] is None or lag_fields["score_delta"] is None
            else round(lag_fields["score_delta"] - base_fields["score_delta"], 6),
            "confidence_delta": None
            if base_fields["confidence"] is None or lag_fields["confidence"] is None
            else round(lag_fields["confidence"] - base_fields["confidence"], 6),
            "sample_count_delta": None
            if base_fields["sample_count"] is None or lag_fields["sample_count"] is None
            else round(lag_fields["sample_count"] - base_fields["sample_count"], 6),
            "future_20d_alpha_delta": None
            if base_fields["future_20d_alpha"] is None or lag_fields["future_20d_alpha"] is None
            else round(lag_fields["future_20d_alpha"] - base_fields["future_20d_alpha"], 6),
        },
        "shadow": {
            "baseline": bool(base_probe.get("shadow", False)),
            "lagged": bool(lag_probe.get("shadow", False)),
            "changed": bool(base_probe.get("shadow", False)) != bool(lag_probe.get("shadow", False)),
        },
    }


def _sum_abs(values: list[float]) -> float:
    return round(sum(abs(v) for v in values), 6)


def _component_breakdown(
    baseline_row: dict[str, Any],
    lagged_row: dict[str, Any],
    component_accum: dict[str, list[float]],
    component_delta_abs_by_date: list[dict[str, float]],
) -> dict[str, Any]:
    baseline_components = _to_components(baseline_row)
    lagged_components = _to_components(lagged_row)

    all_keys = set(baseline_components) | set(lagged_components)
    deltas: dict[str, float | None] = {}
    per_component = []

    for key in sorted(all_keys):
        base_val = baseline_components.get(key)
        lag_val = lagged_components.get(key)
        if base_val is None or lag_val is None:
            delta = None
        else:
            delta = round(lag_val - base_val, 6)
            component_accum[key].append(delta)
            component_delta_abs_by_date.append({"name": key, "delta": abs(delta), "day": ""})
        per_component.append(
            {
                "name": key,
                "baseline": base_val,
                "lagged": lag_val,
                "delta": delta,
            }
        )

    return {
        "baseline": baseline_components,
        "lagged": lagged_components,
        "delta": {row["name"]: row["delta"] for row in per_component},
        "sorted_delta": sorted(
            per_component,
            key=lambda item: (-(abs(item["delta"]) if isinstance(item["delta"], (int, float)) else -1), item["name"]),
        ),
    }

def _feature_family_abs_share(
    feature_accum: dict[str, list[float]],
    row_feature_deltas: dict[str, float],
) -> None:
    for feature_name, delta in row_feature_deltas.items():
        if delta is None:
            continue
        feature_accum[_feature_family(feature_name)].append(abs(delta))


def _analyze(
    baseline_rows: list[dict[str, Any]],
    lagged_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    baseline_by_day = _build_daily_rankings(baseline_rows)
    lagged_by_day = _build_daily_rankings(lagged_rows)

    baseline_row_map = {
        f"{day}|{ticker}": row
        for day, rows in baseline_by_day.items()
        for ticker, _score, row in rows
    }
    lagged_row_map = {
        f"{day}|{ticker}": row
        for day, rows in lagged_by_day.items()
        for ticker, _score, row in rows
    }

    all_days = sorted(set(baseline_by_day) | set(lagged_by_day))

    top1_changes: list[dict[str, Any]] = []
    component_delta_by_name: dict[str, list[float]] = defaultdict(list)
    family_abs_by_name: dict[str, list[float]] = defaultdict(list)
    feature_abs_by_name: dict[str, list[float]] = defaultdict(list)

    changed_days = 0
    total_compared = 0
    for day in all_days:
        base_rank = [item[0] for item in baseline_by_day.get(day, [])]
        lag_rank = [item[0] for item in lagged_by_day.get(day, [])]
        if not base_rank or not lag_rank:
            continue
        total_compared += 1

        base_top1 = base_rank[0]
        lag_top1 = lag_rank[0]
        if base_top1 == lag_top1:
            continue

        changed_days += 1
        base_row = baseline_row_map.get(f"{day}|{base_top1}", {})
        lag_row = lagged_row_map.get(f"{day}|{lag_top1}", {})

        base_score = _extract_score(base_row)
        lag_score = _extract_score(lag_row)

        comps = _component_breakdown(
            base_row,
            lag_row,
            component_delta_by_name,
            [],
        )

        base_factors = _extract_factor_values(base_row)
        lag_factors = _extract_factor_values(lag_row)
        feature_deltas: dict[str, dict[str, Any]] = {}
        for key in sorted(set(base_factors) | set(lag_factors)):
            b = _to_float(base_factors.get(key))
            l = _to_float(lag_factors.get(key))
            if b is None or l is None:
                delta = None
            else:
                delta = round(l - b, 6)
                feature_accum_key = key
                feature_abs_by_name[feature_accum_key].append(abs(delta))
                _feature_family_abs_share(family_abs_by_name, {key: delta})
            feature_deltas[key] = {
                "baseline": b,
                "lagged": l,
                "delta": delta,
            }

        components_abs_total = _sum_abs([row["delta"] for row in comps["sorted_delta"] if isinstance(row["delta"], (int, float))])

        changed_record = {
            "signal_date": day,
            "baseline_top1": base_top1,
            "lagged_top1": lag_top1,
            "baseline_top1_score": base_score,
            "lagged_top1_score": lag_score,
            "top1_score_delta": None if base_score is None or lag_score is None else round(lag_score - base_score, 6),
            "score_component_breakdown": {
                "baseline": comps["baseline"],
                "lagged": comps["lagged"],
                "delta": comps["delta"],
                "abs_delta_sum": components_abs_total,
            },
            "feature_deltas": feature_deltas,
            "feature_abs_delta_sum": _sum_abs([_to_float(v["delta"]) for v in feature_deltas.values() if isinstance(v.get("delta"), (int, float))]),
            "event_deltas": _event_delta_row(base_row, lag_row),
            "regime_deltas": _regime_delta_row(base_row, lag_row),
            "thesis_deltas": _thesis_delta_row(base_row, lag_row),
            "experience_deltas": _experience_delta_row(base_row, lag_row),
        }
        top1_changes.append(changed_record)

    component_abs_totals: dict[str, float] = {
        name: _sum_abs(values)
        for name, values in component_delta_by_name.items()
    }
    family_abs_totals: dict[str, float] = {
        name: _sum_abs(values)
        for name, values in family_abs_by_name.items()
    }
    feature_abs_totals: dict[str, float] = {
        name: _sum_abs(values)
        for name, values in feature_abs_by_name.items()
    }

    component_abs_grand_total = _sum_abs(list(component_abs_totals.values()))
    family_abs_grand_total = _sum_abs(list(family_abs_totals.values()))

    feature_pct = {
        name: 0.0 if family_abs_grand_total == 0 else round((value / family_abs_grand_total) * 100.0, 2)
        for name, value in family_abs_totals.items()
    }

    component_pct = {
        name: 0.0 if component_abs_grand_total == 0 else round((value / component_abs_grand_total) * 100.0, 2)
        for name, value in component_abs_totals.items()
    }

    top_component_drivers = sorted(
        [
            {
                "component": name,
                "abs_delta_sum": abs_total,
                "pct_share": component_pct.get(name, 0.0),
                "sample_changes": len(component_delta_by_name.get(name, [])),
            }
            for name, abs_total in component_abs_totals.items()
        ],
        key=lambda item: (item["abs_delta_sum"], item["pct_share"]),
        reverse=True,
    )

    top_feature_drivers = sorted(
        [
            {
                "feature": name,
                "abs_delta_sum": value,
                "pct_share": 0.0 if _sum_abs(list(feature_abs_totals.values())) == 0 else round((value / _sum_abs(list(feature_abs_totals.values()))) * 100.0, 2),
                "sample_changes": len(feature_abs_by_name.get(name, [])),
            }
            for name, value in feature_abs_totals.items()
        ],
        key=lambda item: item["abs_delta_sum"],
        reverse=True,
    )

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "top1_comparison": {
            "compared_dates": total_compared,
            "top1_changed_dates": changed_days,
            "top1_stability_rate": None if total_compared == 0 else round(1.0 - changed_days / total_compared, 6),
        },
        "top1_changes": top1_changes,
        "aggregates": {
            "score_component_drivers": {
                "by_abs_delta_share_pct": component_pct,
                "top_components": top_component_drivers,
                "component_abs_delta_sum": component_abs_totals,
            },
            "feature_family_drivers": {
                "pct_by_family": feature_pct,
                "abs_delta_by_family": family_abs_totals,
            },
            "feature_drivers": {
                "top_features": top_feature_drivers,
                "abs_delta_by_feature": feature_abs_totals,
            },
            "top1_changed_examples_count": len(top1_changes),
        },
    }


def _render_markdown(report: dict[str, Any]) -> str:
    comparison = report["top1_comparison"]
    changed = comparison["top1_changed_dates"]
    total = comparison["compared_dates"]

    lines = [
        "# Top1 Attribution Analysis",
        "",
        f"Compared dates: {total}",
        f"Top1 changed: {changed}",
        f"Top1 stability: {comparison['top1_stability_rate']}",
        "",
        "## Percentage contribution by score component",
    ]

    for entry in report["aggregates"]["score_component_drivers"]["top_components"][:10]:
        lines.append(
            f"- {entry['component']}: {entry['pct_share']}% (abs_delta={entry['abs_delta_sum']}, sample_changes={entry['sample_changes']})"
        )

    lines.extend(["", "## Percentage contribution by feature family", ""]) 
    for family, pct in sorted(report["aggregates"]["feature_family_drivers"]["pct_by_family"].items(), key=lambda x: x[1], reverse=True):
        lines.append(f"- {family}: {pct}%")

    lines.extend(["", "## Top changed dates", "", "(full per-date JSON is in the JSON output)"])
    for entry in report["top1_changes"][:20]:
        lines.append(
            f"- {entry['signal_date']}: {entry['baseline_top1']} -> {entry['lagged_top1']} (score delta {entry['top1_score_delta']})"
        )

    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare baseline vs lagged Top1 selections by causal fields")
    parser.add_argument("--baseline-report", required=True)
    parser.add_argument("--lagged-report", required=True)
    parser.add_argument("--output-json", default="top1_attribution_analysis.json")
    parser.add_argument("--output-md", default="top1_attribution_analysis.md")
    args = parser.parse_args()

    baseline_path = _safe_path(args.baseline_report)
    lagged_path = _safe_path(args.lagged_report)

    baseline_rows = _load_rows(baseline_path)
    lagged_rows = _load_rows(lagged_path)

    result = _analyze(baseline_rows, lagged_rows)
    result["run_names"] = {
        "baseline": str(baseline_path),
        "lagged": str(lagged_path),
    }

    output_json_path = _safe_path(args.output_json)
    with output_json_path.open("w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)

    output_md_path = _safe_path(args.output_md)
    with output_md_path.open("w", encoding="utf-8") as f:
        f.write(_render_markdown(result))

    print(f"top1_attribution_analysis_json: {output_json_path}")
    print(f"top1_attribution_analysis_md: {output_md_path}")
    print(
        f"top1 changed: {result['top1_comparison']['top1_changed_dates']} / {result['top1_comparison']['compared_dates']}"
    )


if __name__ == "__main__":
    main()
