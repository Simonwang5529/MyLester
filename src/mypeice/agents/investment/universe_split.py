from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable


REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_CORE_UNIVERSE_PATH = REPO_ROOT / "config" / "universe" / "core_universe_v1.yaml"
DEFAULT_EXTENDED_UNIVERSE_PATH = REPO_ROOT / "config" / "universe" / "extended_universe_v1.json"
DEFAULT_PROMOTION_CANDIDATES_PATH = REPO_ROOT / "config" / "universe" / "core_promotion_candidates_v1.json"

CORE_TIER = "CORE"
EXTENDED_TIER = "EXTENDED"


@dataclass(frozen=True)
class CoreUniverseEntry:
    ticker: str
    layer: str
    reason: str


@dataclass(frozen=True)
class UniverseEligibility:
    ticker: str
    universe_tier: str
    core_layer: str | None
    core_reason: str | None
    top3_eligible: bool
    actionable_eligible: bool
    paper_trade_eligible: bool
    watch_only: bool
    promotion_candidate: bool = False
    promotion_reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "universe_tier": self.universe_tier,
            "core_layer": self.core_layer,
            "core_reason": self.core_reason,
            "top3_eligible": self.top3_eligible,
            "actionable_eligible": self.actionable_eligible,
            "paper_trade_eligible": self.paper_trade_eligible,
            "watch_only": self.watch_only,
            "promotion_candidate": self.promotion_candidate,
            "promotion_reason": self.promotion_reason,
        }


def load_core_universe(path: str | Path = DEFAULT_CORE_UNIVERSE_PATH) -> dict[str, CoreUniverseEntry]:
    entries = _parse_core_yaml(Path(path))
    return {entry.ticker: entry for entry in entries}


def load_extended_universe(path: str | Path = DEFAULT_EXTENDED_UNIVERSE_PATH) -> list[str]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return _ordered_upper(payload.get("tickers") or [])


def load_promotion_candidates(path: str | Path = DEFAULT_PROMOTION_CANDIDATES_PATH) -> dict[str, str]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    candidates: dict[str, str] = {}
    for row in payload.get("candidates") or []:
        if not isinstance(row, dict):
            continue
        ticker = str(row.get("ticker") or "").upper().strip()
        if ticker:
            candidates[ticker] = str(row.get("reason") or "").strip()
    return candidates


def build_universe_eligibility(
    ticker: str,
    *,
    core_entries: dict[str, CoreUniverseEntry] | None = None,
    promotion_candidates: dict[str, str] | None = None,
) -> UniverseEligibility:
    symbol = str(ticker or "").upper().strip()
    entries = core_entries if core_entries is not None else load_core_universe()
    promotions = promotion_candidates if promotion_candidates is not None else load_promotion_candidates()
    core = entries.get(symbol)
    if core:
        return UniverseEligibility(
            ticker=symbol,
            universe_tier=CORE_TIER,
            core_layer=core.layer,
            core_reason=core.reason,
            top3_eligible=True,
            actionable_eligible=True,
            paper_trade_eligible=True,
            watch_only=False,
        )
    promotion_reason = promotions.get(symbol)
    return UniverseEligibility(
        ticker=symbol,
        universe_tier=EXTENDED_TIER,
        core_layer=None,
        core_reason=None,
        top3_eligible=False,
        actionable_eligible=False,
        paper_trade_eligible=False,
        watch_only=True,
        promotion_candidate=promotion_reason is not None,
        promotion_reason=promotion_reason,
    )


def annotate_universe_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    core_entries = load_core_universe()
    promotion_candidates = load_promotion_candidates()
    annotated: list[dict[str, Any]] = []
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        eligibility = build_universe_eligibility(
            ticker,
            core_entries=core_entries,
            promotion_candidates=promotion_candidates,
        )
        updated = dict(row)
        updated.update(eligibility.as_dict())
        annotated.append(updated)
    return annotated


def split_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    core = [row for row in rows if row.get("universe_tier") == CORE_TIER]
    extended = [row for row in rows if row.get("universe_tier") == EXTENDED_TIER]
    promotions = [row for row in rows if row.get("promotion_candidate")]
    return {
        "core_universe_count": len(core),
        "extended_universe_count": len(extended),
        "total_universe_count": total,
        "top3_eligible_count": sum(1 for row in rows if row.get("top3_eligible")),
        "actionable_eligible_count": sum(1 for row in rows if row.get("actionable_eligible")),
        "paper_trade_eligible_count": sum(1 for row in rows if row.get("paper_trade_eligible")),
        "watch_only_count": sum(1 for row in rows if row.get("watch_only")),
        "extended_promotion_candidate_count": len(promotions),
        "extended_promotions": [str(row.get("ticker")) for row in promotions if row.get("ticker")],
        "coverage_rate": round(total / total, 6) if total else 0.0,
        "missed_opportunity_rate": 0.0,
    }


def core_tickers(path: str | Path = DEFAULT_CORE_UNIVERSE_PATH) -> list[str]:
    return list(load_core_universe(path).keys())


def _parse_core_yaml(path: Path) -> list[CoreUniverseEntry]:
    try:
        import yaml  # type: ignore[import-untyped]

        payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        raw_names = payload.get("names") or []
        return [
            CoreUniverseEntry(
                ticker=str(row.get("ticker") or "").upper().strip(),
                layer=str(row.get("layer") or "").upper().strip(),
                reason=str(row.get("reason") or "").strip(),
            )
            for row in raw_names
            if isinstance(row, dict) and row.get("ticker")
        ]
    except Exception:
        return _parse_core_yaml_fallback(path.read_text(encoding="utf-8"))


def _parse_core_yaml_fallback(text: str) -> list[CoreUniverseEntry]:
    entries: list[CoreUniverseEntry] = []
    current: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line.startswith("- ticker:"):
            if current.get("ticker"):
                entries.append(_entry_from_raw(current))
            current = {"ticker": _yaml_scalar(line.split(":", 1)[1])}
        elif current and line.startswith("layer:"):
            current["layer"] = _yaml_scalar(line.split(":", 1)[1])
        elif current and line.startswith("reason:"):
            current["reason"] = _yaml_scalar(line.split(":", 1)[1])
    if current.get("ticker"):
        entries.append(_entry_from_raw(current))
    return entries


def _entry_from_raw(raw: dict[str, str]) -> CoreUniverseEntry:
    return CoreUniverseEntry(
        ticker=str(raw.get("ticker") or "").upper().strip(),
        layer=str(raw.get("layer") or "").upper().strip(),
        reason=str(raw.get("reason") or "").strip(),
    )


def _yaml_scalar(value: str) -> str:
    return value.strip().strip('"').strip("'")


def _ordered_upper(values: Iterable[Any]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        ticker = str(value or "").upper().strip()
        if ticker and ticker not in seen:
            seen.add(ticker)
            result.append(ticker)
    return result
