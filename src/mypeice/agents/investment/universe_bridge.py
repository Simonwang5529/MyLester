from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from mypeice.agents.investment.universe_split import annotate_universe_rows, split_summary

DEFAULT_TTL_DAYS = 5


@dataclass(frozen=True)
class UniverseBridgeInputs:
    dynamic_universe: Iterable[str]
    seed_universe: Iterable[str] = field(default_factory=list)
    price_panel_request_tickers: Iterable[str] = field(default_factory=list)
    quote_available_tickers: Iterable[str] = field(default_factory=list)
    scorecard_tickers: Iterable[str] = field(default_factory=list)
    shadow_live_tickers: Iterable[str] = field(default_factory=list)
    added_at: datetime | None = None
    ttl_days: int = DEFAULT_TTL_DAYS


def build_current_universe(inputs: UniverseBridgeInputs) -> dict[str, Any]:
    added_at = _utc(inputs.added_at or datetime.now(timezone.utc)).isoformat()
    dynamic = _ordered_upper(inputs.dynamic_universe)
    seed = set(_ordered_upper(inputs.seed_universe))
    price_panel = set(_ordered_upper(inputs.price_panel_request_tickers))
    quote_available = set(_ordered_upper(inputs.quote_available_tickers))
    scorecard = set(_ordered_upper(inputs.scorecard_tickers))
    shadow_live = set(_ordered_upper(inputs.shadow_live_tickers))

    raw_rows: list[dict[str, Any]] = []
    for ticker in dynamic:
        in_seed = ticker in seed
        raw_rows.append(
            {
                "ticker": ticker,
                "source": "EMOTION_DYNAMIC_UNIVERSE",
                "source_reason": (
                    "emotion dynamic universe bridge into seed universe"
                    if in_seed
                    else "emotion dynamic universe pending seed bridge"
                ),
                "added_at": added_at,
                "ttl_days": int(inputs.ttl_days),
                "price_data_available": ticker in price_panel,
                "quote_available": ticker in quote_available,
                "scorecard_seen": ticker in scorecard,
                "shadow_live_seen": ticker in shadow_live,
            }
        )
    rows = annotate_universe_rows(raw_rows)

    return {
        "generated_at": added_at,
        "bridge_name": "phase13b_dynamic_universe_bridge",
        "universe": rows,
        "coverage_report": build_coverage_report(rows),
        "split_report": split_summary(rows),
    }


def build_coverage_report(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)

    def _rate(field: str) -> float:
        if not total:
            return 0.0
        covered = sum(1 for row in rows if bool(row.get(field)))
        return round(covered / total, 6)

    return {
        "dynamic_universe_count": total,
        **split_summary(rows),
        "price_panel_coverage_rate": _rate("price_data_available"),
        "scorecard_coverage_rate": _rate("scorecard_seen"),
        "shadow_live_quote_coverage_rate": _rate("quote_available"),
        "shadow_live_seen_rate": _rate("shadow_live_seen"),
        "missing_by_stage": {
            "price_panel": _missing(rows, "price_data_available"),
            "quote": _missing(rows, "quote_available"),
            "scorecard": _missing(rows, "scorecard_seen"),
            "shadow_live": _missing(rows, "shadow_live_seen"),
        },
    }


def write_current_universe(payload: dict[str, Any], path: str | Path) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return out


def load_current_universe(path: str | Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def dynamic_bridge_tickers(payload: dict[str, Any] | None) -> list[str]:
    if not isinstance(payload, dict):
        return []
    rows = payload.get("universe") or []
    if not isinstance(rows, list):
        return []
    return _ordered_upper(
        row.get("ticker")
        for row in rows
        if isinstance(row, dict) and row.get("ticker")
    )


def _missing(rows: list[dict[str, Any]], field: str) -> list[str]:
    return [str(row.get("ticker")) for row in rows if not bool(row.get(field))]


def _ordered_upper(values: Iterable[Any]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        ticker = str(value or "").upper().strip()
        if ticker and ticker not in seen:
            seen.add(ticker)
            result.append(ticker)
    return result


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
