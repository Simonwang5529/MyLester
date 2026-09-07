"""src/v3/agents/investment/sip_semantic_tags.py

Semantic catalyst tags — LLM sidecar. Spec freeze commit 68071944a.

Reads each finalist's ALREADY-CAPTURED fields (headlines, catalyst_family,
gap_pct, day_return, earnings_window, sector) on scan night and writes one
structured semantic tag per ticker to an append-only sidecar. OBSERVATION
ONLY: feeds no gate, score, selector, or lane; mutates no ledger row; no
retroactive tagging ever (a missed night stays `unknown` — hindsight is
not PIT). The prompt is frozen with the spec; changing it requires a new
spec commit.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

from v3.agents.investment.sip_scan import (
    DEFAULT_LEDGER_PATH as MAIN_LEDGER_PATH,
    _read_prior_ledger_row,
)
from v3.agents.investment.sip_fullmarket_scan import (
    DEFAULT_LEDGER_PATH as FULLMARKET_LEDGER_PATH,
)

log = logging.getLogger(__name__)

_ET = ZoneInfo("America/New_York")

SEMANTIC_TAGS_SPEC_SHA = "68071944a"

_REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_SIDECAR_PATH = _REPO_ROOT / "runtime" / "shadow_live" / "phase13" / "sip_semantic_tags.jsonl"

CATALYST_TYPES = {
    "guidance_cut", "guidance_raise", "earnings_beat", "earnings_miss",
    "earnings_mixed", "analyst_action", "ma_activity", "dilution_or_offering",
    "product_or_contract", "legal_or_regulatory", "clinical_data",
    "sector_sympathy", "flow_or_squeeze", "none_identified", "unknown",
}
PERSISTENCE = {"one_off", "persistent", "unknown"}
SURPRISE = {"positive", "negative", "mixed", "unknown"}
CONFIDENCE = {"high", "medium", "low"}

# The exhaustive input fields (frozen — the PIT boundary of the prompt).
_INPUT_FIELDS = (
    "ticker", "sector", "market_cap_bucket", "catalyst_family",
    "gap_pct", "day_return", "earnings_window",
)

_SYSTEM_PROMPT = (
    "You are a markets analyst labeling WHY a US stock was unusually active "
    "on one specific past trading day. Use ONLY the provided fields and "
    "headlines; do NOT use any knowledge of what happened to the price after "
    "that day. Reply with STRICT JSON, exactly these keys: "
    '{"catalyst_type": one of [guidance_cut, guidance_raise, earnings_beat, '
    "earnings_miss, earnings_mixed, analyst_action, ma_activity, "
    "dilution_or_offering, product_or_contract, legal_or_regulatory, "
    "clinical_data, sector_sympathy, flow_or_squeeze, none_identified, "
    'unknown], "persistence": one of [one_off, persistent, unknown] (is the '
    'shock a one-time repricing or an ongoing driver?), "surprise_direction": '
    'one of [positive, negative, mixed, unknown], "confidence": one of '
    '[high, medium, low], "rationale": "one short sentence"}. '
    "If the headlines do not identify a catalyst, use none_identified; if "
    "you cannot tell, use unknown. Never invent categories."
)


def is_enabled() -> bool:
    """Kill switch for a lane whose only side-effect is a sidecar file."""
    return os.getenv("MYPEICE_SIP_SEMANTIC_TAGS_ENABLED", "1").strip().lower() in {"1", "true", "yes", "on"}


def build_prompt(ticker_row: dict[str, Any], *, row_date: str) -> tuple[str, str]:
    """(system, user). The user payload carries ONLY the frozen input fields
    plus the captured headlines — nothing else from the row may leak in."""
    payload: dict[str, Any] = {"date": row_date}
    payload.update({k: ticker_row.get(k) for k in _INPUT_FIELDS})
    payload["headlines"] = [
        {
            "title": h.get("title"),
            "publisher": h.get("publisher"),
            "published_at": h.get("published_at"),
        }
        for h in (ticker_row.get("headlines") or [])[:5]
    ]
    return _SYSTEM_PROMPT, json.dumps(payload, default=str)


def _parse_json(text: str) -> dict[str, Any] | None:
    """Tolerates markdown code fences (the Anthropic fallback has no JSON
    mode); anything unparseable is None."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.startswith("json"):
            cleaned = cleaned[4:]
    try:
        out = json.loads(cleaned)
    except json.JSONDecodeError:
        return None
    return out if isinstance(out, dict) else None


def coerce_tag(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Schema-enforced honesty: out-of-enum values become `unknown` — the
    LLM does not get to invent categories (spec 68071944a)."""
    raw = raw if isinstance(raw, dict) else {}

    def pick(key: str, allowed: set[str], default: str = "unknown") -> str:
        value = raw.get(key)
        return value if value in allowed else default

    return {
        "catalyst_type": pick("catalyst_type", CATALYST_TYPES),
        "persistence": pick("persistence", PERSISTENCE),
        "surprise_direction": pick("surprise_direction", SURPRISE),
        "confidence": pick("confidence", CONFIDENCE, default="low"),
        "rationale": str(raw.get("rationale") or "")[:300],
    }


def tag_ticker(
    ticker_row: dict[str, Any], *, row_date: str, llm: Callable[[str, str, int], str | None]
) -> tuple[dict[str, Any], int]:
    """(tag, error_count). One call per ticker (isolation: one bad parse
    cannot poison the batch); one re-ask on parse failure; then honest
    `unknown` with the error counted."""
    system, user = build_prompt(ticker_row, row_date=row_date)
    for _ in range(2):
        try:
            text = llm(system, user, 256)
        except Exception:
            text = None
        if text:
            parsed = _parse_json(text)
            if parsed is not None:
                return coerce_tag(parsed), 0
    return coerce_tag(None), 1


def _existing_keys(sidecar_path: Path) -> set[tuple[str, str]]:
    if not sidecar_path.exists():
        return set()
    keys: set[tuple[str, str]] = set()
    for line in sidecar_path.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue  # corrupt line must not stall future appends
        keys.add((row.get("date"), row.get("lane")))
    return keys


def _append(sidecar_path: Path, row: dict[str, Any]) -> None:
    sidecar_path.parent.mkdir(parents=True, exist_ok=True)
    existing = sidecar_path.read_text() if sidecar_path.exists() else ""
    prefix = "\n" if existing and not existing.endswith("\n") else ""
    with sidecar_path.open("a", encoding="utf-8") as handle:
        handle.write(prefix + json.dumps(row) + "\n")


def run_semantic_tags(
    *,
    sidecar_path: Path = DEFAULT_SIDECAR_PATH,
    main_ledger_path: Path = MAIN_LEDGER_PATH,
    fullmarket_ledger_path: Path = FULLMARKET_LEDGER_PATH,
    llm: Callable[[str, str, int], str | None] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Tag TODAY's row of each lane, once. A row from any other date is
    skipped (no retroactive tagging — the PIT rule), and an already-tagged
    (date, lane) is idempotently skipped."""
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(_ET).strftime("%Y-%m-%d")
    if llm is None:
        from v3.agents.investment.ai_synthesis import _call, _llm_provider

        llm = _call
        model = f"{_llm_provider()}:{os.getenv('OPENAI_BACKGROUND_MODEL', 'gpt-4.1-mini')}"
    else:
        model = "injected"

    existing = _existing_keys(Path(sidecar_path))
    report: dict[str, Any] = {"date": today, "lanes": {}}
    for lane, ledger_path in (("main", main_ledger_path), ("fullmarket", fullmarket_ledger_path)):
        row = _read_prior_ledger_row(Path(ledger_path))
        if not row or row.get("date") != today:
            report["lanes"][lane] = {"skipped": "no_row_for_today"}
            continue
        if (today, lane) in existing:
            report["lanes"][lane] = {"skipped": "already_tagged"}
            continue
        tags: dict[str, Any] = {}
        errors = 0
        for t in row.get("tickers") or []:
            tag, err = tag_ticker(t, row_date=today, llm=llm)
            tags[t["ticker"]] = tag
            errors += err
        _append(
            Path(sidecar_path),
            {
                "date": today,
                "lane": lane,
                "spec_sha": SEMANTIC_TAGS_SPEC_SHA,
                "model": model,
                "generated_at": now.isoformat(),
                "tags": tags,
                "errors": errors,
            },
        )
        report["lanes"][lane] = {"tagged": len(tags), "errors": errors}
    return report
