#!/usr/bin/env python3
"""Build the replay-only hard-stop cohort entry-attribution artifact.

Reads one or more Phase13 artifact replay report JSON files (each tagged with a
source tier), links BUYs to exits, extracts entry-time features, and writes
JSON/CSV/Markdown attribution outputs.

Analysis-only: this does NOT add or promote an execution gate.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from mypeice.agents.investment.shadow_live.hard_stop_cohort_attribution import (
    TIER1,
    TIER2,
    TIER3,
    admission_rule_verdict,
    build_entry_feature_rows,
    feature_split_diagnostics,
    summarize_outcome_cohorts,
)

VALID_TIERS = {TIER1, TIER2, TIER3}
DEFAULT_OUTPUT_DIR = (
    _ROOT / "runtime" / "lester_engine_backtests" / "hard_stop_cohort_entry_attribution"
)
_PROMOTION_WARNING = "This artifact is attribution-only and does not promote an execution gate."

_CSV_FIELDS = [
    "source_tier",
    "source_report",
    "profile_compatible",
    "trade_start",
    "entry_risk_policy",
    "exit_policy",
    "entry_trade_id",
    "ticker",
    "entry_date",
    "entry_price",
    "stop_price",
    "stop_distance_pct",
    "entry_risk_atr_pct",
    "rank",
    "score",
    "entry_state",
    "setup_maturity_label",
    "universe_tier",
    "first_cluster_flag",
    "liquidity_score",
    "initial_position_pct",
    "target_notional",
    "realized_pnl",
    "realized_return",
    "exit_trigger",
    "exit_date",
    "holding_days",
    "outcome_bucket",
]


def _parse_report_arg(value: str) -> tuple[str, Path]:
    if value.count("=") != 1:
        raise argparse.ArgumentTypeError(
            f"--report must be SOURCE_TIER=PATH with exactly one '=': got {value!r}"
        )
    tier, raw_path = value.split("=", 1)
    tier = tier.strip()
    if tier not in VALID_TIERS:
        raise argparse.ArgumentTypeError(
            f"unknown source tier {tier!r}; expected one of {sorted(VALID_TIERS)}"
        )
    path = Path(raw_path.strip())
    return tier, path


def _load_reports(
    report_args: list[tuple[str, Path]],
    *,
    profile_compatible_only: bool,
) -> list[tuple[str, str, dict[str, Any]]]:
    reports: list[tuple[str, str, dict[str, Any]]] = []
    for tier, path in report_args:
        if not path.exists():
            raise SystemExit(f"report file not found: {path}")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise SystemExit(f"failed to read report {path}: {exc}") from exc
        if not isinstance(payload, dict):
            raise SystemExit(f"report {path} is not a JSON object")
        if profile_compatible_only:
            compatible = (
                str(payload.get("buyday_entry_engine") or "") == "vwap_only"
                and payload.get("time_stop_days") == 21
            )
            if not compatible:
                continue
        reports.append((tier, str(path), payload))
    return reports


def _coverage(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_tier: dict[str, dict[str, Any]] = {}
    for row in rows:
        tier = row["source_tier"]
        entry = by_tier.setdefault(
            tier,
            {"rows": 0, "reports": set(), "bucket_counts": {}},
        )
        entry["rows"] += 1
        entry["reports"].add(row["source_report"])
        bucket = row["outcome_bucket"]
        entry["bucket_counts"][bucket] = entry["bucket_counts"].get(bucket, 0) + 1
    return {
        tier: {
            "rows": v["rows"],
            "report_count": len(v["reports"]),
            "reports": sorted(v["reports"]),
            "bucket_counts": v["bucket_counts"],
        }
        for tier, v in sorted(by_tier.items())
    }


def _markdown(payload: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# Hard-Stop Cohort Entry Attribution")
    lines.append("")
    lines.append(f"> {_PROMOTION_WARNING}")
    lines.append("")

    # Source coverage
    lines.append("## Source Coverage")
    lines.append("")
    lines.append("| Tier | Reports | Rows | hard_stop_loser | winner | non_hard_stop_loser | open_unknown |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    for tier, cov in payload["coverage"].items():
        bc = cov["bucket_counts"]
        lines.append(
            f"| {tier} | {cov['report_count']} | {cov['rows']} | "
            f"{bc.get('hard_stop_loser', 0)} | {bc.get('winner', 0)} | "
            f"{bc.get('non_hard_stop_loser', 0)} | {bc.get('open_unknown', 0)} |"
        )
    lines.append("")

    # Tier1 cohort summary (promotion-eligible tier)
    tier1 = payload.get("tier1_summary") or {}
    lines.append("## Tier1 (live-profile baseline) Outcome Buckets")
    lines.append("")
    if tier1.get("total_rows"):
        lines.append("| Bucket | Count | Total PnL | Avg return | Avg stop dist | Avg ATR% | Avg pos pct |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|")
        for bucket, c in tier1["cohorts"].items():
            lines.append(
                f"| {bucket} | {c['count']} | {c['total_realized_pnl']} | "
                f"{c['avg_realized_return']} | {c['avg_stop_distance_pct']} | "
                f"{c['avg_atr_pct']} | {c['avg_initial_position_pct']} |"
            )
    else:
        lines.append("_No tier1 rows supplied._")
    lines.append("")

    # Combined exploratory summary
    lines.append("## Combined Summary (exploratory — pooled across tiers, NOT a promotion basis)")
    lines.append("")
    combined = payload["summary"]
    lines.append("| Bucket | Count | Total PnL | Avg stop dist | Avg ATR% |")
    lines.append("|---|---:|---:|---:|---:|")
    for bucket, c in combined["cohorts"].items():
        lines.append(
            f"| {bucket} | {c['count']} | {c['total_realized_pnl']} | "
            f"{c['avg_stop_distance_pct']} | {c['avg_atr_pct']} |"
        )
    lines.append("")

    # Feature split diagnostics
    lines.append("## Feature Split Diagnostics (tier1 only)")
    lines.append("")
    lines.append("| Feature | Op | Threshold | HS capture | HS PnL capture | Winner collision | Net PnL inside | Net PnL outside | n inside |")
    lines.append("|---|---|---|---:|---:|---:|---:|---:|---:|")
    for d in payload["feature_split_diagnostics"]:
        lines.append(
            f"| {d['feature']} | {d['operator']} | {d['threshold']} | "
            f"{d['hard_stop_capture_rate']} | {d['hard_stop_pnl_capture_rate']} | "
            f"{d['winner_collision_rate']} | {d['net_pnl_inside']} | "
            f"{d['net_pnl_outside']} | {d['inside_count']} |"
        )
    lines.append("")

    # Top hard-stop rows
    lines.append("## Top Hard-Stop Loser Entries (tier1)")
    lines.append("")
    hs_rows = sorted(
        [r for r in payload["rows"] if r["source_tier"] == TIER1 and r["outcome_bucket"] == "hard_stop_loser"],
        key=lambda r: (r.get("realized_pnl") or 0.0),
    )[:15]
    if hs_rows:
        lines.append("| Ticker | Entry | Stop dist | Score | Rank | Pos pct | Realized PnL | Hold days |")
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|")
        for r in hs_rows:
            lines.append(
                f"| {r['ticker']} | {r.get('entry_date')} | {r.get('stop_distance_pct')} | "
                f"{r.get('score')} | {r.get('rank')} | {r.get('initial_position_pct')} | "
                f"{r.get('realized_pnl')} | {r.get('holding_days')} |"
            )
    else:
        lines.append("_No tier1 hard-stop loser entries._")
    lines.append("")

    # Admission rule research verdict
    verdict = payload.get("admission_rule_verdict") or {}
    lines.append("## Admission Rule Research Verdict")
    lines.append("")
    lines.append(f"**Verdict: `{verdict.get('verdict', 'NO_SEPARABLE_COHORT')}`**")
    lines.append("")
    lines.append(
        f"- Tier1 hard-stop sample: {verdict.get('tier1_hard_stop_sample')} "
        f"(sufficient: {verdict.get('sample_sufficient')}; threshold "
        f"{verdict.get('thresholds', {}).get('min_hard_stop_sample')})"
    )
    th = verdict.get("thresholds", {})
    lines.append(
        f"- Candidate thresholds: PnL capture >= {th.get('min_pnl_capture')}, "
        f"winner collision < {th.get('max_winner_collision')}, "
        f"sample >= {th.get('min_hard_stop_sample')}, entry-time fields only."
    )
    best = verdict.get("best_split")
    if best:
        lines.append(
            f"- Best split: `{best['feature']} {best['operator']} {best['threshold']}` "
            f"captures {best['hard_stop_pnl_capture_rate']} of hard-stop PnL with "
            f"{best['winner_collision_rate']} winner collision."
        )
    else:
        lines.append("- No entry-time split captured a meaningful share of hard-stop PnL.")
    lines.append("")
    lines.append(f"> {_PROMOTION_WARNING}")
    lines.append("")
    return "\n".join(lines)


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=_CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build replay-only hard-stop cohort entry-attribution artifacts."
    )
    parser.add_argument(
        "--report",
        action="append",
        type=_parse_report_arg,
        required=True,
        metavar="SOURCE_TIER=PATH",
        help="Repeatable. Tag a replay report JSON with a source tier.",
    )
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument(
        "--min-profile-compatible-only",
        action="store_true",
        help="Drop reports whose flags are not Lester-live-profile compatible.",
    )
    args = parser.parse_args()

    reports = _load_reports(args.report, profile_compatible_only=args.min_profile_compatible_only)
    rows = build_entry_feature_rows(reports)
    tier1_rows = [r for r in rows if r["source_tier"] == TIER1]

    payload = {
        "artifact": "hard_stop_cohort_entry_attribution",
        "promotion_warning": _PROMOTION_WARNING,
        "source_reports": [{"source_tier": t, "source_report": p} for t, p, _ in reports],
        "coverage": _coverage(rows),
        "tier1_summary": summarize_outcome_cohorts(tier1_rows),
        "summary": summarize_outcome_cohorts(rows),
        "feature_split_diagnostics": feature_split_diagnostics(tier1_rows),
        "admission_rule_verdict": admission_rule_verdict(
            tier1_rows, feature_split_diagnostics(tier1_rows)
        ),
        "rows": rows,
    }

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "hard_stop_cohort_entry_attribution.json").write_text(
        json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8"
    )
    _write_csv(output_dir / "hard_stop_cohort_entry_attribution.csv", rows)
    (output_dir / "hard_stop_cohort_entry_attribution.md").write_text(
        _markdown(payload), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "rows": len(rows),
                "tier1_rows": len(tier1_rows),
                "coverage": {t: c["rows"] for t, c in payload["coverage"].items()},
                "tier1_bucket_counts": payload["tier1_summary"]["bucket_counts"],
            },
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
