"""Forward decision journal for the Opportunity State engine.

Pairs each day's engine view (captured BEFORE the outcome is known) with a slot
for the human's actual decision and rationale. This is the only honest way to
validate the engine's decision-support value: forward capture, append-only, no
hindsight rewriting.

Discipline enforced here:
- engine_view is a snapshot of what the engine said on that as_of.
- A recorded human_decision is never overwritten and its paired engine_view is
  frozen (you must not retro-edit what the engine told you before you decided).
- Before a decision is recorded, re-running the day refreshes engine_view only.
"""

from __future__ import annotations

from typing import Any

JOURNAL_CONTRACT = "decision_journal_v0"
_EMPTY_HUMAN_DECISION = {
    "action": None,
    "rationale": None,
    "engine_influenced": None,
    "notes": None,
}


def _tickers_in_queue(rows: list[dict[str, Any]], queue: str) -> list[str]:
    return [
        str(row.get("ticker") or "").upper()
        for row in rows
        if row.get("router_queue") == queue and row.get("ticker")
    ]


def build_decision_journal_entry(
    *,
    snapshot_report: dict[str, Any],
    captured_at: str,
) -> dict[str, Any]:
    rows = snapshot_report.get("rows") or []
    queue_counts = snapshot_report.get("router_queue_counts") or {}
    return {
        "journal_contract": JOURNAL_CONTRACT,
        "as_of": snapshot_report.get("as_of"),
        "captured_at": captured_at,
        "forward_only_guardrail": (
            "engine_view_captured_before_outcome_known; "
            "recorded_human_decision_is_append_only_never_backfilled"
        ),
        "engine_view": {
            "market_regime": snapshot_report.get("market_regime"),
            "router_queue_counts": dict(queue_counts),
            "actionable_now": _tickers_in_queue(rows, "actionable_now"),
            "entry_ready_pullback": _tickers_in_queue(rows, "entry_ready_pullback"),
            "structural_pullback_watch": _tickers_in_queue(rows, "structural_pullback_watch"),
            "extended_do_not_chase_count": int(queue_counts.get("extended_do_not_chase", 0)),
            "theme_queue_summary": snapshot_report.get("theme_queue_summary") or {},
        },
        "human_decision": dict(_EMPTY_HUMAN_DECISION),
    }


def _human_decision_filled(entry: dict[str, Any]) -> bool:
    decision = entry.get("human_decision") or {}
    return any(decision.get(key) for key in ("action", "rationale", "notes"))


def upsert_journal_entry(
    *,
    entries: list[dict[str, Any]],
    new_entry: dict[str, Any],
) -> list[dict[str, Any]]:
    """Append-only, forward-discipline merge.

    - new as_of: appended.
    - existing as_of, human decision NOT yet recorded: engine_view refreshed.
    - existing as_of, human decision recorded: left untouched (no hindsight rewrite).
    """
    as_of = new_entry.get("as_of")
    out: list[dict[str, Any]] = []
    seen = False
    for entry in entries:
        if entry.get("as_of") == as_of:
            seen = True
            if _human_decision_filled(entry):
                out.append(entry)  # frozen — never rewrite a recorded decision
            else:
                refreshed = dict(entry)
                refreshed["engine_view"] = new_entry.get("engine_view")
                refreshed["captured_at"] = new_entry.get("captured_at")
                out.append(refreshed)
        else:
            out.append(entry)
    if not seen:
        out.append(new_entry)
    return sorted(out, key=lambda e: str(e.get("as_of") or ""))
