"""Append today's engine view to the forward decision journal.

Run this daily AFTER the opportunity state snapshot is built. It captures what
all default behavior (observation-only, no overwrite)."""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mypeice.agents.investment.shadow_live.command_center_view import (
    assistant_draft_decision,
)
from mypeice.agents.investment.shadow_live.decision_journal import (
    build_decision_journal_entry,
    upsert_journal_entry,
)
from mypeice.config_env import load_dotenv_if_present

load_dotenv_if_present(Path(__file__).resolve().parents[1] / ".env")

_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SNAPSHOT = (
    _ROOT / "runtime" / "lester_engine_backtests" / "opportunity_state_snapshot_v0"
    / "opportunity_state_snapshot_latest.json"
)
DEFAULT_JOURNAL_DIR = _ROOT / "runtime" / "lester_engine_backtests" / "decision_journal"
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
OPENAI_TIMEOUT_SECONDS = float(os.getenv("OPENAI_TIMEOUT_SECONDS", "20"))


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", default=str(DEFAULT_SNAPSHOT))
    parser.add_argument("--journal-dir", default=str(DEFAULT_JOURNAL_DIR))
    parser.add_argument("--as-of", default=None, help="optional as_of to edit an existing journal row")
    parser.add_argument("--action", default=None)
    parser.add_argument("--rationale", default=None)
    parser.add_argument("--engine-influenced", default=None)
    parser.add_argument("--notes", default=None)
    parser.add_argument(
        "--llm-suggest",
        action="store_true",
        help="ask LLM for a decision suggestion (prints JSON, does not apply unless --llm-apply)",
    )
    parser.add_argument(
        "--llm-apply",
        action="store_true",
        help="apply LLM suggestion when --llm-suggest is passed",
    )
    parser.add_argument(
        "--no-assistant-draft",
        action="store_true",
        help="skip persisting the observation-only assistant draft for today",
    )
    return parser.parse_args()


def _load_entries(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    payload = json.loads(path.read_text())
    return payload.get("entries", []) if isinstance(payload, dict) else list(payload)


def _render_md(entries: list[dict[str, Any]]) -> str:
    lines = [
        "# Decision Journal",
        "",
        "Forward, append-only. Engine view is captured before the outcome is known; "
        "fill `human_decision` yourself. A recorded decision is never rewritten.",
        "",
        "Validate decision-support value by reviewing this over weeks — not by backtest.",
        "",
    ]
    for entry in reversed(entries):  # newest first
        ev = entry.get("engine_view", {})
        hd = entry.get("human_decision", {})
        decided = (
            "✅ recorded"
            if any(hd.get(k) for k in ("action", "rationale", "notes"))
            else "⬜ pending"
        )
        lines += [
            f"## {entry.get('as_of')}  ({decided})",
            f"- regime: `{ev.get('market_regime')}`",
            f"- entry_ready_pullback: `{ev.get('entry_ready_pullback')}`",
            f"- actionable_now: `{ev.get('actionable_now')}`",
            f"- extended_do_not_chase_count: `{ev.get('extended_do_not_chase_count')}`",
            f"- queue_counts: `{ev.get('router_queue_counts')}`",
            f"- human action: {hd.get('action') or '_(fill me)_'}",
            f"- human rationale: {hd.get('rationale') or '_(fill me)_'}",
            f"- engine_influenced: {hd.get('engine_influenced') or '_(fill me)_'}",
            "",
        ]
    return "\n".join(lines)


def _manual_decision(args: argparse.Namespace) -> dict[str, Any] | None:
    payload: dict[str, Any] = {}
    if args.action is not None:
        payload["action"] = args.action
    if args.rationale is not None:
        payload["rationale"] = args.rationale
    if args.engine_influenced is not None:
        payload["engine_influenced"] = args.engine_influenced
    if args.notes is not None:
        payload["notes"] = args.notes
    if not payload:
        return None
    payload.setdefault("notes", payload.get("notes", None))
    return payload


def _build_assistant_draft(snapshot_report: dict[str, Any]) -> dict[str, Any]:
    """Observation-only draft for today: LLM-written when OPENAI_API_KEY is set
    (run once per daily refresh, then persisted), else a deterministic rule draft.
    Never a trade instruction; the human can override via human_decision."""
    llm = _llm_suggestion(snapshot_report)
    if llm and (llm.get("action") or llm.get("rationale")):
        return {
            "action": llm.get("action") or "HOLD",
            "rationale": llm.get("rationale") or "",
            "engine_influenced": llm.get("engine_influenced") or "false",
            "source": "assistant_draft_llm",
            "model": OPENAI_MODEL,
        }
    return assistant_draft_decision(snapshot_report)


def _set_assistant_draft(entries: list[dict[str, Any]], as_of: str, draft: dict[str, Any]) -> None:
    for entry in entries:
        if entry.get("as_of") == as_of:
            entry["assistant_decision"] = draft
            return


def _set_entry(entries: list[dict[str, Any]], as_of: str, decision: dict[str, Any]) -> bool:
    for entry in entries:
        if entry.get("as_of") == as_of:
            current = dict(entry.get("human_decision") or {})
            current.update({k: v for k, v in decision.items() if v is not None})
            entry["human_decision"] = current
            return True
    return False


def _add_placeholder_if_missing(entries: list[dict[str, Any]], as_of: str) -> None:
    if any(entry.get("as_of") == as_of for entry in entries):
        return
    entries.append(
        {
            "as_of": as_of,
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "journal_contract": "decision_journal_v0",
            "human_decision": {
                "action": None,
                "rationale": None,
                "engine_influenced": None,
                "notes": None,
            },
            "engine_view": {},
        }
    )


def _llm_suggestion(snapshot_report: dict[str, Any]) -> dict[str, str] | None:
    openai_key = os.getenv("OPENAI_API_KEY")
    if not openai_key:
        return None
    top_rows = snapshot_report.get("rows") or []
    try:
        from openai import OpenAI  # noqa: PLC0415

        client = OpenAI(api_key=openai_key, timeout=OPENAI_TIMEOUT_SECONDS, max_retries=0)
        system = (
            "你是投资观察面板的决策助理。只做 observation-only 的记录建议，不给交易指令。"
            "不能说“市场未知”或“market unknown”；如果 market_regime=unknown，必须表述为"
            "“market-regime feed 未刷新/不可用，因此按 hold-primary-defensive 默认处理”。"
            "必须明确区分 paper trade / observation 和真实下单；不能建议真实下单。"
            "仅输出 JSON，不要自然语言。"
        )
        user = (
            "请基于以下信息给出今天的决策记录建议：\n"
            f"as_of={snapshot_report.get('as_of')}\n"
            f"market_regime={snapshot_report.get('market_regime')}\n"
            f"router_queue_counts={snapshot_report.get('router_queue_counts')}\n"
            f"top_rows={(top_rows[:8])}\n"
            "返回 JSON: {\"action\":string, \"rationale\":string, \"engine_influenced\":string}。"
            "action 应该是 HOLD、DEFENSIVE_HOLD 或 OBSERVE_ONLY 之一。"
        )
        response = client.chat.completions.create(
            model=OPENAI_MODEL,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            max_tokens=450,
        )
        raw = response.choices[0].message.content or ""
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            return None
        action = (payload.get("action") or "").strip()
        rationale = (payload.get("rationale") or "").strip()
        engine_influenced = (payload.get("engine_influenced") or "").strip()
        if not action and not rationale and not engine_influenced:
            return None
        return {
            "action": action,
            "rationale": rationale,
            "engine_influenced": engine_influenced,
        }
    except Exception:
        return None


def main() -> None:
    args = _parse_args()
    snapshot_report = json.loads(Path(args.snapshot).read_text())
    journal_dir = Path(args.journal_dir)
    journal_dir.mkdir(parents=True, exist_ok=True)
    json_path = journal_dir / "decision_journal.json"

    entry = build_decision_journal_entry(
        snapshot_report=snapshot_report,
        captured_at=datetime.now(timezone.utc).isoformat(),
    )
    entries = upsert_journal_entry(entries=_load_entries(json_path), new_entry=entry)

    target_as_of = args.as_of or entry.get("as_of")
    if not target_as_of:
        raise SystemExit("Missing as_of; run snapshot step first or pass --as-of")

    # Persist today's observation-only assistant draft (LLM if a key is set, else
    # deterministic) so the dashboard panel is always current without a per-page
    # LLM call. Human overrides via human_decision are never touched.
    if not args.no_assistant_draft:
        _set_assistant_draft(entries, target_as_of, _build_assistant_draft(snapshot_report))

    decision_payload = _manual_decision(args)
    suggested = None
    if args.llm_suggest:
        suggested = _llm_suggestion(snapshot_report)
        print(json.dumps({"llm_suggestion": suggested}, indent=1))
        if args.llm_apply and suggested:
            decision_payload = suggested

    if decision_payload is None and args.llm_suggest and not args.llm_apply:
        # only suggest, no write
        json_path.write_text(json.dumps({"entries": entries}, indent=1))
        (journal_dir / "decision_journal.md").write_text(_render_md(entries))
        pending = sum(
            1
            for e in entries
            if not any((e.get("human_decision") or {}).get(k) for k in ("action", "rationale", "notes"))
        )
        print(
            json.dumps(
                {
                    "journal": str(json_path),
                    "as_of": entry["as_of"],
                    "total_entries": len(entries),
                    "pending_human_decisions": pending,
                    "target_as_of": target_as_of,
                    "llm_suggested": True,
                    "llm_applied": False,
                },
                indent=1,
            )
        )
        return

    if decision_payload is None:
        json_path.write_text(json.dumps({"entries": entries}, indent=1))
        (journal_dir / "decision_journal.md").write_text(_render_md(entries))
        pending = sum(
            1
            for e in entries
            if not any((e.get("human_decision") or {}).get(k) for k in ("action", "rationale", "notes"))
        )
        print(
            json.dumps(
                {
                    "journal": str(json_path),
                    "as_of": entry["as_of"],
                    "total_entries": len(entries),
                    "pending_human_decisions": pending,
                    "target_as_of": target_as_of,
                    "llm_suggested": False,
                    "llm_applied": False,
                },
                indent=1,
            )
        )
        return

    _add_placeholder_if_missing(entries, target_as_of)
    updated = _set_entry(entries, target_as_of, decision_payload)
    if not updated:
        raise SystemExit(f"Failed to find journal entry for as_of={target_as_of}")

    json_path.write_text(json.dumps({"entries": entries}, indent=1))
    (journal_dir / "decision_journal.md").write_text(_render_md(entries))

    pending = sum(
        1
        for e in entries
        if not any((e.get("human_decision") or {}).get(k) for k in ("action", "rationale", "notes"))
    )
    print(
        json.dumps(
            {
                "journal": str(json_path),
                "as_of": entry["as_of"],
                "total_entries": len(entries),
                "pending_human_decisions": pending,
                "target_as_of": target_as_of,
                "llm_suggested": bool(suggested),
                "llm_applied": bool(args.llm_apply and suggested),
            },
            indent=1,
        )
    )


if __name__ == "__main__":
    main()
