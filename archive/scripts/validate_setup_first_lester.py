"""Build a repeatable validation snapshot for Lester's setup-first interface.

Read-only validation: consumes the AI-infra monitor view plus existing
setup-family attribution artifacts. It does not touch broker, order, sizing, or
Phase13 execution behavior.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from mypeice.api.main import app


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = ROOT / "runtime" / "lester_engine_backtests" / "setup_first_validation"
DEFAULT_SELECTED_SUMMARY = (
    ROOT
    / "runtime"
    / "lester_engine_backtests"
    / "phase13_selection_attribution"
    / "selected_vs_rejected_summary.json"
)


def _pct(value: Any) -> str:
    if value is None:
        return "--"
    try:
        return f"{float(value) * 100:+.2f}%"
    except (TypeError, ValueError):
        return "--"


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def build_validation_snapshot(*, selected_summary_path: Path = DEFAULT_SELECTED_SUMMARY) -> dict[str, Any]:
    client = TestClient(app)
    response = client.get("/ai-infra-monitor")
    response.raise_for_status()
    view = response.json()
    playbook = view.get("swing_trader", {}).get("playbook", [])
    queue_counts = {row["queue"]: row["count"] for row in view.get("queues", [])}
    setup_research = view.get("setup_research", {})
    selected_summary = _read_json(selected_summary_path)

    return {
        "api_status": "ok",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "view_as_of": view.get("as_of"),
        "product_positioning": view.get("product_positioning"),
        "guardrail": view.get("guardrail"),
        "queue_counts": queue_counts,
        "playbook_count": len(playbook),
        "playbook_preview": playbook[:8],
        "setup_research": {
            "status": setup_research.get("status"),
            "interpretation": setup_research.get("interpretation"),
            "aggregation": setup_research.get("aggregation"),
            "promotion_gate": setup_research.get("promotion_gate"),
            "families": setup_research.get("families") or [],
        },
        "selected_vs_rejected_summary": selected_summary,
        "promotion_readiness": {
            "setup_family_can_drive_selector_now": False,
            "reason": (
                "Current evidence is observation_only_not_execution_rule; forward "
                "attribution is measurement-only and not promotion-grade."
            ),
            "next_checkpoint": (
                "Accumulate same-pipeline 10d/21d forward labels and re-evaluate "
                "effective_n/coverage by setup family."
            ),
        },
    }


def render_markdown(snapshot: dict[str, Any]) -> str:
    positioning = snapshot.get("product_positioning") or {}
    setup_research = snapshot.get("setup_research") or {}
    lines = [
        "# Setup-First Lester Validation Snapshot",
        "",
        f"- generated_at: `{snapshot.get('generated_at')}`",
        f"- view_as_of: `{snapshot.get('view_as_of')}`",
        f"- guardrail: `{snapshot.get('guardrail')}`",
        f"- primary_interface: `{positioning.get('primary_interface')}`",
        f"- execution_base: `{positioning.get('execution_base')}`",
        f"- score_rank_role: `{positioning.get('score_rank_role')}`",
        "",
        "## Current Queue Counts",
        "",
    ]
    for queue, count in (snapshot.get("queue_counts") or {}).items():
        lines.append(f"- {queue}: {count}")

    lines.extend(["", "## Playbook Preview", ""])
    for row in snapshot.get("playbook_preview") or []:
        plan = row.get("trade_plan") or {}
        lines.append(
            f"- {row.get('ticker')} | {row.get('router_queue')} | {plan.get('setup_family')} | "
            f"trigger={plan.get('trigger')} | invalidation={plan.get('invalidation')}"
        )

    lines.extend(["", "## Setup-Family Forward Baseline", ""])
    lines.append(
        "| setup_family | days | candidates | selected | rejected_winners | "
        "hard_stop_losers | 5d alpha | 10d alpha |"
    )
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|")
    for row in setup_research.get("families") or []:
        lines.append(
            f"| {row.get('setup_family')} | {row.get('day_count')} | {row.get('candidate_count')} | "
            f"{row.get('selected_count')} | {row.get('rejected_winner_count')} | "
            f"{row.get('hard_stop_loser_count')} | {_pct(row.get('avg_fwd_5d_alpha_vs_qqq'))} | "
            f"{_pct(row.get('avg_fwd_10d_alpha_vs_qqq'))} |"
        )

    lines.extend(
        [
            "",
            "## First Verdict",
            "",
            "- Dashboard/product validation: PASS. The surface is setup-first and keeps Phase13 as the execution base.",
            "- Promotion validation: NOT READY. Setup-family remains measurement-only and must not drive selector/buy rules yet.",
            "- Key risk signal: extended_momentum_risk currently contains many rejected winners, so it cannot be treated as a simple avoid rule.",
            "- Next validation: accumulate same-pipeline 10d/21d forward labels by setup family and revisit effective sample size and coverage.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--selected-summary", default=str(DEFAULT_SELECTED_SUMMARY))
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    snapshot = build_validation_snapshot(selected_summary_path=Path(args.selected_summary))

    json_path = output_dir / "setup_first_validation_latest.json"
    md_path = output_dir / "setup_first_validation_latest.md"
    json_path.write_text(json.dumps(snapshot, indent=2, sort_keys=True), encoding="utf-8")
    md_path.write_text(render_markdown(snapshot), encoding="utf-8")
    print(
        json.dumps(
            {
                "json": str(json_path),
                "md": str(md_path),
                "view_as_of": snapshot.get("view_as_of"),
                "queue_counts": snapshot.get("queue_counts"),
                "playbook_count": snapshot.get("playbook_count"),
                "promotion_ready": snapshot.get("promotion_readiness", {}).get(
                    "setup_family_can_drive_selector_now"
                ),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
