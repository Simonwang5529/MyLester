#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
for path in (str(_SRC), str(_ROOT / "scripts")):
    if path not in sys.path:
        sys.path.insert(0, path)

from mypeice.agents.investment.engine_attribution_framework import (  # noqa: E402
    build_candidate_rows_from_replay,
    load_json,
)
from mypeice.agents.investment.opportunity_tier import resolve_opportunity_tier  # noqa: E402
from mypeice.agents.investment.position_permission import resolve_position_permission  # noqa: E402
from mypeice.agents.investment.prices import PriceService  # noqa: E402
from mypeice.agents.investment.systemic_pullback_detector import detect_systemic_pullback  # noqa: E402
from mypeice.agents.investment.tier_replay_audit import write_tier_replay_audit_outputs  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Phase-6B tier and position permission replay audit.")
    parser.add_argument("--replay-report", default=str(_ROOT / "full_agent_replay_24m.json"))
    parser.add_argument("--out-dir", default=str(_ROOT))
    parser.add_argument("--benchmark", default="QQQ")
    parser.add_argument("--no-price-fetch", action="store_true")
    args = parser.parse_args()

    replay_path = Path(args.replay_report).expanduser().resolve()
    out_dir = Path(args.out_dir).expanduser().resolve()
    replay = load_json(replay_path)
    price_provider = None if args.no_price_fetch else PriceService(history_timeout_seconds=12.0)
    rows = build_tier_replay_rows(replay, price_provider=price_provider, benchmark=args.benchmark)
    report = write_tier_replay_audit_outputs(rows, out_dir=out_dir)
    report["source"] = {
        "source_replay_report": str(replay_path),
        "price_fetch": not args.no_price_fetch,
        "benchmark": args.benchmark,
        "production_outputs_modified": False,
        "tier_thresholds_changed": False,
    }
    (out_dir / "tier_replay_audit_report.json").write_text(json.dumps(report, indent=2))
    print(f"Wrote {out_dir / 'tier_replay_audit_report.json'}")
    print(f"Wrote {out_dir / 'tier_replay_audit_summary.md'}")


def build_tier_replay_rows(
    replay: dict[str, Any],
    *,
    price_provider: Any | None,
    benchmark: str = "QQQ",
) -> list[dict[str, Any]]:
    candidate_rows = build_candidate_rows_from_replay(replay, price_provider=price_provider, benchmark=benchmark)
    source_by_key = {
        (str(row.get("date") or ""), str(row.get("ticker") or "").upper()): row
        for row in replay.get("scorecard_rows") or []
    }
    world_by_date = {str(row.get("date") or ""): row for row in replay.get("world_snapshots") or []}
    mfe_cache = _MfeMaeCache(price_provider, replay, benchmark=benchmark)
    output: list[dict[str, Any]] = []
    for candidate in candidate_rows:
        key = (str(candidate.get("date") or ""), str(candidate.get("ticker") or "").upper())
        source = source_by_key.get(key, {})
        world = world_by_date.get(key[0], {})
        tier_payload = _tier_payload(source, candidate, world)
        component_support = _component_support(source, candidate)
        risk_grade = _risk_grade(source, world)
        permission = resolve_position_permission(
            opportunity_tier=tier_payload["opportunity_tier"],
            risk_verdict="restricted" if risk_grade == "MEDIUM" else "allowed",
            risk_grade=risk_grade,
            core_universe_flag=bool(tier_payload["core_universe_flag"]),
            pullback_ladder_stage=int(tier_payload.get("pullback_ladder_stage") or 0),
        )
        mfe_mae = mfe_cache.mfe_mae(key[1], key[0], 5)
        mode = tier_payload["opportunity_mode"]
        if tier_payload["opportunity_tier"] == "TIER_0_SYSTEMIC_PULLBACK":
            mode = "SYSTEMIC_PULLBACK"
        output.append(
            {
                **candidate,
                "opportunity_tier": tier_payload["opportunity_tier"],
                "position_permission": permission["position_permission"],
                "opportunity_mode": mode,
                "core_universe_flag": tier_payload["core_universe_flag"],
                "pullback_ladder_stage": tier_payload["pullback_ladder_stage"],
                "max_position_pct": permission["max_position_pct"],
                "risk_grade": risk_grade,
                **component_support,
                "mfe": mfe_mae.get("mfe"),
                "mae": mfe_mae.get("mae"),
                "drawdown_after_signal": mfe_mae.get("mae"),
                "explanation_completeness": _explanation_completeness(source),
            }
        )
    return output


def _tier_payload(source: dict[str, Any], candidate: dict[str, Any], world: dict[str, Any]) -> dict[str, Any]:
    context = {
        "market_regime": world.get("market_regime") or source.get("market_regime") or "Neutral",
        "catalyst_present": _event_score(source, candidate) > 55.0,
        "catalyst_score": _event_score(source, candidate),
        "event_ids": (source.get("world_model_context") or {}).get("recent_events") or [],
    }
    selection = {
        "adjusted_rs_score": candidate.get("rs_score"),
        "rs_score": candidate.get("rs_score"),
        "sector_flow_score": candidate.get("flow_score"),
        "flow_score": candidate.get("flow_score"),
        "momentum_3d_score": _first_float(
            (source.get("active_factor_values") or {}).get("momentum"),
            candidate.get("rs_score"),
        ),
        "event_score": candidate.get("event_score"),
        "liquidity_score": (source.get("active_factor_values") or {}).get("liquidity"),
        "session_state": "regular_intraday",
    }
    systemic = detect_systemic_pullback(
        {
            "spy_drawdown_pct": _drawdown_proxy(world, "SPY"),
            "qqq_drawdown_pct": _drawdown_proxy(world, "QQQ"),
            "vix_shock": str(world.get("market_regime") or "").lower() == "risk off",
            "liquidity_stress": False,
            "macro_panic": str(world.get("market_regime") or "").lower() == "risk off",
            "recovery_evidence": _first_float(candidate.get("recovery_score")) is not None
            and float(candidate.get("recovery_score") or 0.0) >= 55.0,
            "macro_structurally_broken": False,
        }
    )
    return resolve_opportunity_tier(
        ticker=str(candidate.get("ticker") or ""),
        unified_score_output={
            "ranking_score": candidate.get("final_score") or candidate.get("ranking_score"),
            "grade": source.get("grade"),
        },
        context_payload=context,
        selection_features=selection,
        risk_inputs={"systemic_pullback": systemic},
    )


def _event_score(source: dict[str, Any], candidate: dict[str, Any]) -> float:
    return float(_first_float(candidate.get("event_score"), (source.get("active_factor_values") or {}).get("event_quality"), 50.0) or 50.0)


def _component_support(source: dict[str, Any], candidate: dict[str, Any]) -> dict[str, bool]:
    values = source.get("active_factor_values") or {}
    recent_events = (source.get("world_model_context") or {}).get("recent_events") or []
    flow_score = _first_float(candidate.get("flow_score"), values.get("capital_flow_score"), 0.0) or 0.0
    rs_score = _first_float(candidate.get("rs_score"), values.get("relative_strength"), 0.0) or 0.0
    momentum_score = _first_float(values.get("momentum"), candidate.get("rs_score"), 0.0) or 0.0
    event_score = _first_float(candidate.get("event_score"), values.get("event_quality"), 0.0) or 0.0
    catalyst_score = _first_float(values.get("catalyst_quality"), candidate.get("event_score"), 0.0) or 0.0
    return {
        "flow_support": flow_score >= 60.0,
        "rs_support": rs_score >= 65.0,
        "momentum_support": momentum_score >= 65.0,
        "event_support": bool(recent_events) or event_score >= 55.0,
        "catalyst_support": catalyst_score >= 55.0,
    }


def _risk_grade(source: dict[str, Any], world: dict[str, Any]) -> str:
    entry_state = str(source.get("entry_state") or "").upper()
    regime = str(world.get("market_regime") or source.get("market_regime") or "")
    if entry_state == "INVALID":
        return "HIGH"
    if regime == "Risk Off":
        return "MEDIUM"
    return "LOW"


def _explanation_completeness(source: dict[str, Any]) -> float:
    checks = [
        bool(source.get("capital_flow")),
        bool(source.get("world_model_context") is not None),
        bool(source.get("thesis") or source.get("thesis_score") is not None),
        bool(source.get("ranking_components")),
    ]
    return round(sum(1 for value in checks if value) / len(checks), 6)


def _drawdown_proxy(world: dict[str, Any], ticker: str) -> float:
    if ticker == "QQQ":
        value = _first_float(world.get("qqq_vs_sma20_pct"), world.get("qqq_change_pct"), 0.0)
        return abs(min(0.0, float(value or 0.0)))
    return 0.0


class _MfeMaeCache:
    def __init__(self, price_provider: Any | None, replay: dict[str, Any], *, benchmark: str) -> None:
        self.price_provider = price_provider
        self.benchmark = benchmark
        config = replay.get("config") or {}
        self.start_date = str(config.get("start_date") or "")
        self.end_date = str(config.get("end_date") or "")
        self._cache: dict[str, list[dict[str, Any]]] = {}

    def mfe_mae(self, ticker: str, as_of: str, horizon: int) -> dict[str, float | None]:
        if self.price_provider is None:
            return {"mfe": None, "mae": None}
        rows = self._price_rows(ticker, as_of)
        if not rows:
            return {"mfe": None, "mae": None}
        idx = None
        for i, row in enumerate(rows):
            if str(row.get("date") or "") <= as_of:
                idx = i
        if idx is None or idx + 1 >= len(rows):
            return {"mfe": None, "mae": None}
        start = _first_float(rows[idx].get("close"))
        if start is None or start == 0:
            return {"mfe": None, "mae": None}
        future = rows[idx + 1 : idx + horizon + 1]
        highs = [_first_float(row.get("high")) for row in future]
        lows = [_first_float(row.get("low")) for row in future]
        highs = [float(value) for value in highs if value is not None]
        lows = [float(value) for value in lows if value is not None]
        return {
            "mfe": round(max(highs) / start - 1.0, 6) if highs else None,
            "mae": round(min(lows) / start - 1.0, 6) if lows else None,
        }

    def _price_rows(self, ticker: str, as_of: str) -> list[dict[str, Any]]:
        ticker = str(ticker).upper()
        if ticker in self._cache:
            return self._cache[ticker]
        try:
            start_base = date.fromisoformat(self.start_date) if self.start_date else date.fromisoformat(as_of)
            end_base = date.fromisoformat(self.end_date) if self.end_date else date.fromisoformat(as_of)
            today = datetime.now(timezone.utc).date()
            start = (start_base - timedelta(days=5)).isoformat()
            end = min(end_base + timedelta(days=15), today).isoformat()
            rows = self.price_provider.get_price_range(ticker, start, end)
        except Exception:
            rows = []
        self._cache[ticker] = sorted(rows, key=lambda row: str(row.get("date") or ""))
        return self._cache[ticker]


def _first_float(*values: Any) -> float | None:
    for value in values:
        try:
            if value is None:
                continue
            return float(value)
        except Exception:
            continue
    return None


if __name__ == "__main__":
    main()
