"""Shape the AI Infra Opportunity Monitor command-center view.

Pure transform from the opportunity-state snapshot + decision journal into a
display structure for the observation dashboard. Organizing principle is
router_queue + theme, NOT a ranked top-N. The old selector rank/score is carried
per ticker as muted reference context only.

Observation-only: this produces a view, never a trade instruction.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

# Decision-relevant queues first; "no_current_edge" last.
QUEUE_DISPLAY_ORDER = [
    "actionable_now",
    "entry_ready_pullback",
    "structural_pullback_watch",
    "extended_do_not_chase",
    "no_current_edge",
]

_CROWDED_EXTENDED_SHARE = 0.5
_CROWDED_MIN_NAMES = 3


def _ticker_card(row: dict[str, Any]) -> dict[str, Any]:
    components = row.get("components") or {}
    setup = components.get("setup") if isinstance(components.get("setup"), dict) else {}
    return {
        "ticker": str(row.get("ticker") or "").upper(),
        "theme_family": row.get("theme_family") or "unclassified",
        "stage_state": row.get("stage_state"),
        "setup_family": setup.get("setup_family") or row.get("setup_state"),
        "setup_state": row.get("setup_state"),
        "setup_subtype": setup.get("setup_subtype") or row.get("setup_subtype"),
        "setup_quality_score": setup.get("setup_quality_score") or row.get("setup_quality_score"),
        "entry_quality": row.get("entry_quality"),
        "extension_risk": row.get("extension_risk"),
        "risk_quality": row.get("risk_quality"),
        "reasons": row.get("reasons") or [],
        "execution_role": row.get("execution_role") or "observation_only",
        # reference context only — never a buy-priority
        "source_rank": components.get("source_rank"),
        "source_score": components.get("source_score"),
    }


def _has_human_decision(entry: dict[str, Any]) -> bool:
    hd = entry.get("human_decision") or {}
    return any(hd.get(k) for k in ("action", "rationale", "notes"))


def _queue_counts(snapshot: dict[str, Any]) -> dict[str, int]:
    counts = snapshot.get("router_queue_counts")
    if isinstance(counts, dict) and counts:
        return {str(k): int(v) for k, v in counts.items()}
    return dict(
        Counter(str(r.get("router_queue") or "no_current_edge") for r in (snapshot.get("rows") or []))
    )


def _entry_ready_from_snapshot(snapshot: dict[str, Any]) -> list[str]:
    return [
        str(r.get("ticker") or "").upper()
        for r in (snapshot.get("rows") or [])
        if str(r.get("router_queue") or "") == "entry_ready_pullback"
    ]


def _playbook_plan(row: dict[str, Any]) -> dict[str, Any]:
    queue = str(row.get("router_queue") or "")
    setup = str(row.get("setup_state") or "unclassified")
    if queue == "actionable_now":
        posture = "action_candidate_observation"
        trigger = "Phase13 execution base still decides; require live entry confirmation before any paper BUY."
        invalidation = "Downgrade if setup state flips, extension risk rises, or Phase13 gate blocks."
    elif queue == "entry_ready_pullback":
        posture = "wait_for_trigger"
        trigger = "Wait for pullback/reclaim confirmation; do not chase the current print."
        invalidation = "Invalid if reclaim fails or the row moves to no_current_edge / extended_do_not_chase."
    elif queue == "structural_pullback_watch":
        posture = "watch_structure"
        trigger = "Needs cleaner structure before it can become a trade candidate."
        invalidation = "Invalid if structure breaks or relative strength keeps fading."
    elif queue == "extended_do_not_chase":
        posture = "do_not_chase"
        trigger = "No buy trigger; wait for reset or fresh base."
        invalidation = "Treat current setup as too stretched for a fresh swing entry."
    else:
        posture = "no_edge"
        trigger = "No current swing setup."
        invalidation = "Needs a new AI-infra/setup reason before re-entering the playbook."
    return {
        "posture": posture,
        "setup_family": setup,
        "trigger": trigger,
        "buy_zone": "Derived by Phase13/VWAP entry base only; this view does not set sizing or orders.",
        "invalidation": invalidation,
        "expected_hold": "5d_to_21d_research_horizon",
    }


def _playbook_rows(snapshot: dict[str, Any], *, limit: int = 12) -> list[dict[str, Any]]:
    queue_rank = {queue: idx for idx, queue in enumerate(QUEUE_DISPLAY_ORDER)}
    candidates = [
        row
        for row in (snapshot.get("rows") or [])
        if str(row.get("router_queue") or "") != "no_current_edge"
    ]
    candidates.sort(
        key=lambda row: (
            queue_rank.get(str(row.get("router_queue") or ""), 99),
            str(row.get("theme_family") or ""),
            str(row.get("ticker") or ""),
        )
    )
    out = []
    for row in candidates[:limit]:
        card = _ticker_card(row)
        out.append(
            {
                **card,
                "router_queue": row.get("router_queue") or "no_current_edge",
                "trade_plan": _playbook_plan(row),
            }
        )
    return out


def _setup_research_payload(setup_family_summary: dict[str, Any] | None) -> dict[str, Any]:
    summary = setup_family_summary or {}
    families = summary.get("families") if isinstance(summary.get("families"), dict) else {}
    rows = []
    for family, payload in sorted(families.items()):
        rows.append(
            {
                "setup_family": family,
                "day_count": payload.get("day_count"),
                "candidate_count": payload.get("candidate_count"),
                "selected_count": payload.get("selected_count"),
                "eligible_rejected_count": payload.get("eligible_rejected_count"),
                "rejected_winner_count": payload.get("rejected_winner_count"),
                "hard_stop_loser_count": payload.get("hard_stop_loser_count"),
                "avg_fwd_5d_alpha_vs_qqq": payload.get("avg_fwd_5d_alpha_vs_qqq"),
                "avg_fwd_10d_alpha_vs_qqq": payload.get("avg_fwd_10d_alpha_vs_qqq"),
                "avg_stop_distance_pct": payload.get("avg_stop_distance_pct"),
            }
        )
    rows.sort(key=lambda row: (-(int(row.get("day_count") or 0)), str(row.get("setup_family") or "")))
    return {
        "status": "measurement_only",
        "interpretation": summary.get("interpretation") or "observation_only_not_execution_rule",
        "aggregation": summary.get("aggregation") or "daily_mean_by_as_of",
        "current_honest_status": {
            "primary_hypothesis": "stage2_pullback_filter_observation",
            "positive_evidence_status": "directional_observation_underpowered",
            "negative_filter_read": (
                "no_current_edge and extended_do_not_chase are the cleaner current signals; "
                "they support filtering out weak/chase-risk names, not promoting a new buy selector."
            ),
            "label_correction": (
                "Prior momentum_breakout-looking edge was mostly stage2_pullback exposure after "
                "setup-family relabeling; do not present momentum_breakout as powered evidence."
            ),
            "promotion_readiness": (
                "Not promotion-ready. Needs more PIT-confirmed, non-overlapping observation windows "
                "before any selector or sizing change."
            ),
            "survivorship_warning": (
                "price_listed positives remain reconstruction-only and can be contaminated by "
                "survivorship/current-pool hindsight."
            ),
        },
        "promotion_gate": (
            "Setup family can become selector logic only after same-pipeline, powered "
            "forward attribution with complete 10d/21d coverage."
        ),
        "score_rank_role": "auxiliary_tiebreaker_and_warning_only",
        "families": rows,
    }


def assistant_draft_decision(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Deterministic, observation-only standing-policy draft, recomputed live from
    the current snapshot on every request — so the panel is always current without
    a manual journal step. Reflects the contracted hold+defensive regime; never a
    trade instruction. The human can override via human_decision at any time."""
    counts = _queue_counts(snapshot)
    actionable = counts.get("actionable_now", 0)
    extended_momentum_risk = counts.get("extended_do_not_chase", 0)
    risk_off = str(snapshot.get("market_regime") or "").strip().lower() == "risk_off"
    if risk_off:
        action = "DEFENSIVE_HOLD"
        rationale = (
            f"Risk-off regime: pause new buys, hold the pool, let exit/defensive rules act. "
            f"actionable_now={actionable} is observation only, not a buy trigger."
        )
    else:
        action = "HOLD"
        rationale = (
            f"Observation-only; contracted to hold + defensive. actionable_now={actionable} "
            f"(not a buy trigger), extended_momentum_risk={extended_momentum_risk} "
            f"(volatility/chase-risk label, not a bearish forecast); no risk-off -> "
            f"maintain the pool, no new rotation."
        )
    return {
        "action": action,
        "rationale": rationale,
        "engine_influenced": "false",
        "source": "assistant_draft_v0",
    }


def _journal_summary(journal: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    snapshot_as_of = snapshot.get("as_of")
    entries = (journal or {}).get("entries") or []
    human_entry = None
    if snapshot_as_of is not None:
        human_entry = next(
            (
                e
                for e in entries
                if str(e.get("as_of") or "") == str(snapshot_as_of) and _has_human_decision(e)
            ),
            None,
        )

    if human_entry is not None:
        decision = human_entry.get("human_decision") or {}
        ev = human_entry.get("engine_view") or {}
        return {
            "as_of": human_entry.get("as_of"),
            "regime": ev.get("market_regime") or snapshot.get("market_regime"),
            "entry_ready_pullback": ev.get("entry_ready_pullback") or _entry_ready_from_snapshot(snapshot),
            "pending": False,
            "human_recorded": True,
            "drafted_by_assistant": False,
            "captured_at": human_entry.get("captured_at"),
            "human_decision": {
                "action": decision.get("action"),
                "rationale": decision.get("rationale"),
                "engine_influenced": decision.get("engine_influenced"),
                "notes": decision.get("notes"),
                "recorded": True,
            },
        }

    # No human decision recorded for today.
    if snapshot_as_of is None:
        return {
            "as_of": None,
            "regime": snapshot.get("market_regime"),
            "entry_ready_pullback": _entry_ready_from_snapshot(snapshot),
            "pending": False,
            "human_recorded": False,
            "drafted_by_assistant": False,
            "human_decision": {"recorded": False},
        }
    # Prefer a persisted draft for today (e.g. LLM-written by the daily refresh
    # script); otherwise compute the deterministic draft live so the panel is
    # never stale or empty and costs nothing per page load.
    today_entry = next(
        (e for e in entries if str(e.get("as_of") or "") == str(snapshot_as_of)), None
    )
    persisted = (today_entry or {}).get("assistant_decision")
    draft = persisted if isinstance(persisted, dict) and persisted.get("action") else assistant_draft_decision(snapshot)
    return {
        "as_of": snapshot_as_of,
        "regime": snapshot.get("market_regime"),
        "entry_ready_pullback": _entry_ready_from_snapshot(snapshot),
        "pending": False,
        "human_recorded": False,
        "drafted_by_assistant": True,
        "draft_source": draft.get("source") or "assistant_draft_v0",
        "assistant_decision": draft,
        "human_decision": {"recorded": False},
    }


def _regime_read(value: Any) -> dict[str, Any]:
    raw = str(value or "").strip()
    normalized = raw.lower()
    if not raw or normalized == "unknown":
        return {
            "raw": raw or "unknown",
            "label": "Regime feed unavailable",
            "summary": "market-regime feed is unavailable; default to hold-primary-defensive until refreshed",
            "available": False,
        }
    label = raw.replace("_", " ")
    return {
        "raw": raw,
        "label": label,
        "summary": f"market regime is {label}",
        "available": True,
    }


def _daily_operations_summary(snapshot: dict[str, Any], journal_summary: dict[str, Any]) -> dict[str, Any]:
    rows = snapshot.get("rows") or []

    def tickers(queue: str, limit: int = 5) -> list[str]:
        return [
            str(row.get("ticker") or "").upper()
            for row in rows
            if str(row.get("router_queue") or "") == queue and row.get("ticker")
        ][:limit]

    decision = (
        journal_summary.get("human_decision")
        if journal_summary.get("human_recorded")
        else journal_summary.get("assistant_decision")
    ) or {}
    source = (
        "human_journal"
        if journal_summary.get("human_recorded")
        else journal_summary.get("draft_source") or decision.get("source") or "assistant_draft_v0"
    )
    regime = _regime_read(journal_summary.get("regime") or snapshot.get("market_regime"))
    actionable = tickers("actionable_now")
    pullbacks = (
        [str(t).upper() for t in (journal_summary.get("entry_ready_pullback") or []) if t]
        or tickers("entry_ready_pullback")
    )
    extended = tickers("extended_do_not_chase")
    action = str(decision.get("action") or "HOLD").upper()
    rationale = str(decision.get("rationale") or "").strip()
    rationale = (
        rationale.replace("市场状态未知", "market-regime feed 未刷新")
        .replace("市场未知", "market-regime feed 未刷新")
        .replace("市场环境不明", "market-regime feed 未刷新/不可用")
        .replace("风险质量未知", "风险质量待确认")
        .replace("未知", "待确认")
        .replace("market regime is unknown", "market-regime feed is unavailable")
        .replace("market_regime=unknown", "market-regime feed is unavailable")
    )
    bullets = [
        regime["summary"],
        "decision surface remains hold-primary-defensive; hold the pool and treat selector/router buy states as observation",
        (
            f"router-positive observation names: {', '.join(actionable)}"
            if actionable
            else "router-positive observation names: none"
        ),
        (
            f"entry-ready pullback names to observe: {', '.join(pullbacks[:5])}"
            if pullbacks
            else "entry-ready pullback names to observe: none"
        ),
        (
            f"extended momentum / chase-risk names: {', '.join(extended)}"
            if extended
            else "extended momentum / chase-risk names: none"
        ),
        "Extended Momentum Risk is a volatility/chase-risk label, not a bearish forecast",
    ]
    if rationale:
        bullets.append(f"assistant/journal rationale: {rationale.rstrip('.。')}")
    return {
        "contract": "ai_infra_daily_operations_summary_v0",
        "as_of": snapshot.get("as_of"),
        "action": action,
        "mode": "hold_primary_defensive",
        "source": source,
        "model": decision.get("model"),
        "regime": regime,
        "queue_counts": _queue_counts(snapshot),
        "router_positive_observation": actionable,
        "entry_ready_pullback": pullbacks[:5],
        "extended_momentum_risk": extended,
        "copy": ". ".join(bullets) + ".",
        "guardrail": "observation_only_not_trade_instruction",
    }


def build_command_center_view(
    *,
    snapshot: dict[str, Any],
    journal: dict[str, Any] | None = None,
    setup_family_summary: dict[str, Any] | None = None,
    setup_first_replay: dict[str, Any] | None = None,
) -> dict[str, Any]:
    rows = snapshot.get("rows") or []
    by_queue: dict[str, list[dict[str, Any]]] = {q: [] for q in QUEUE_DISPLAY_ORDER}
    for row in rows:
        by_queue.setdefault(str(row.get("router_queue") or "no_current_edge"), []).append(
            _ticker_card(row)
        )

    queues = [
        {"queue": queue, "count": len(by_queue.get(queue, [])), "tickers": by_queue.get(queue, [])}
        for queue in QUEUE_DISPLAY_ORDER
    ]

    theme_groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        theme_groups.setdefault(str(row.get("theme_family") or "unclassified"), []).append(row)
    themes = []
    for theme, theme_rows in sorted(theme_groups.items()):
        by_q = dict(Counter(str(r.get("router_queue") or "") for r in theme_rows))
        total = len(theme_rows)
        extended = by_q.get("extended_do_not_chase", 0)
        crowded = total >= _CROWDED_MIN_NAMES and (extended / total) >= _CROWDED_EXTENDED_SHARE
        themes.append({
            "theme_family": theme,
            "total": total,
            "by_queue": by_q,
            "extended_share": round(extended / total, 4) if total else 0.0,
            "crowded": crowded,
        })
    themes.sort(key=lambda t: (not t["crowded"], -t["total"], t["theme_family"]))

    journal_payload = _journal_summary(journal or {}, snapshot)
    return {
        "as_of": snapshot.get("as_of"),
        "generated_at": snapshot.get("generated_at"),
        "market_regime": snapshot.get("market_regime"),
        "regime_as_of": snapshot.get("regime_as_of"),
        "regime_is_stale": bool(snapshot.get("regime_is_stale")),
        "coverage": snapshot.get("coverage") or {},
        "sources": snapshot.get("sources") or {},
        "guardrail": "observation_only_decision_support_not_trade_instructions",
        "product_positioning": {
            "primary_interface": "ai_infra_setup_first_swing_trader",
            "execution_base": "phase13_current_logic_preserved",
            "score_rank_role": "auxiliary_tiebreaker_and_warning_only",
            "setup_family_role": "product_interface_and_forward_research_unit",
        },
        "swing_trader": {
            "title": "AI Infra setup-first swing desk",
            "claim_scope": (
                "Product interface and research unit only. Phase13 remains the execution base; "
                "setup family is not promoted into selector logic."
            ),
            "playbook": _playbook_rows(snapshot),
        },
        "setup_first_replay": setup_first_replay or {},
        "setup_research": _setup_research_payload(setup_family_summary),
        "momentum_exception_watch": snapshot.get("momentum_exception_watch") or {},
        "queues": queues,
        "themes": themes,
        "journal": journal_payload,
        "daily_operations_summary": _daily_operations_summary(snapshot, journal_payload),
    }
