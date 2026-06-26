from __future__ import annotations

from pathlib import Path
from typing import Any

from mypeice.agents.investment.opportunity_mode import (
    DAILY_ACTIVE_PROFIT,
    resolve_opportunity_mode,
)

TIER_4_NOISE = "TIER_4_NOISE"
TIER_3_WATCH = "TIER_3_WATCH"
TIER_2_DAILY_TRADE = "TIER_2_DAILY_TRADE"
TIER_1_SIGNIFICANT = "TIER_1_SIGNIFICANT"
TIER_0_SYSTEMIC_PULLBACK = "TIER_0_SYSTEMIC_PULLBACK"

IGNORE = "IGNORE"
WATCH = "WATCH"
TRADE_CANDIDATE = "TRADE_CANDIDATE"
ACTIONABLE_SMALL_TRADE = "ACTIONABLE_SMALL_TRADE"
ADD_ALLOWED = "ADD_ALLOWED"
ADD_NOT_ALLOWED = "ADD_NOT_ALLOWED"

_REPO_ROOT = Path(__file__).resolve().parents[4]
_DEFAULT_CORE_UNIVERSE_PATH = _REPO_ROOT / "config" / "universe" / "core_universe_v1.yaml"


def resolve_opportunity_tier(
    *,
    ticker: str,
    unified_score_output: dict[str, Any],
    context_payload: dict[str, Any],
    selection_features: dict[str, Any],
    risk_inputs: dict[str, Any],
    core_universe: set[str] | None = None,
) -> dict[str, Any]:
    ticker_upper = str(ticker or "").upper()
    core_names = core_universe if core_universe is not None else load_core_universe()
    core_universe_flag = ticker_upper in core_names
    daily_unified = {
        **(unified_score_output or {}),
        "opportunity_mode": DAILY_ACTIVE_PROFIT,
    }
    mode_payload = resolve_opportunity_mode(
        unified_score_output=daily_unified,
        context_payload=context_payload,
        selection_features=selection_features,
    )
    score = _float_or_default(
        unified_score_output.get("opportunity_score", unified_score_output.get("ranking_score")),
        0.0,
    )
    systemic = risk_inputs.get("systemic_pullback") or {}
    stage = int(systemic.get("pullback_ladder_stage") or 0)
    short_horizon = _short_horizon_payload(
        unified_score_output=unified_score_output,
        context_payload=context_payload,
        selection_features=selection_features,
        risk_inputs=risk_inputs,
        mode_payload=mode_payload,
    )

    if short_horizon["short_horizon_state"] == ACTIONABLE_SMALL_TRADE:
        return _tier_payload(
            tier=TIER_2_DAILY_TRADE,
            reason="phase8_actionable_small_trade",
            core_universe_flag=core_universe_flag,
            pullback_ladder_stage=stage,
            mode_payload=mode_payload,
            missing=[],
            short_horizon_payload=short_horizon,
        )

    if short_horizon["short_horizon_state"] == TRADE_CANDIDATE:
        return _tier_payload(
            tier=TIER_2_DAILY_TRADE,
            reason="phase8_trade_candidate",
            core_universe_flag=core_universe_flag,
            pullback_ladder_stage=stage,
            mode_payload=mode_payload,
            missing=list(mode_payload.get("opportunity_mode_missing_confluence") or []),
            short_horizon_payload=short_horizon,
        )

    if score >= _watch_threshold(core_universe_flag):
        missing = list(mode_payload.get("opportunity_mode_missing_confluence") or [])
        if "flow" in missing:
            missing[missing.index("flow")] = "daily_flow"
        return _tier_payload(
            tier=TIER_3_WATCH,
            reason="discovery_detected_context_incomplete",
            core_universe_flag=core_universe_flag,
            pullback_ladder_stage=0,
            mode_payload=mode_payload,
            missing=missing,
            short_horizon_payload=short_horizon,
        )

    return _tier_payload(
        tier=TIER_4_NOISE,
        reason="normal_market_noise",
        core_universe_flag=core_universe_flag,
        pullback_ladder_stage=0,
        mode_payload=mode_payload,
        missing=list(mode_payload.get("opportunity_mode_missing_confluence") or []),
        short_horizon_payload=short_horizon,
    )


def load_core_universe(path: str | Path | None = None) -> set[str]:
    source = Path(path) if path is not None else _DEFAULT_CORE_UNIVERSE_PATH
    if not source.exists():
        return set()
    try:
        import yaml  # type: ignore[import-untyped]

        payload = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
        if isinstance(payload, dict):
            names = payload.get("names") or []
            tickers = {
                str(row.get("ticker") or "").upper().strip()
                for row in names
                if isinstance(row, dict) and row.get("ticker")
            }
            tickers.update(str(item or "").upper().strip() for item in payload.get("tickers") or [])
            return {ticker for ticker in tickers if ticker}
    except Exception:
        pass
    tickers: set[str] = set()
    for line in source.read_text().splitlines():
        text = line.strip()
        if not text or text.startswith("#") or text == "tickers:":
            continue
        if text.startswith("- ticker:"):
            text = text.split(":", 1)[1].strip().strip('"').strip("'")
        if text.startswith("-"):
            text = text[1:].strip()
        if text:
            tickers.add(text.upper())
    return tickers


def _tier_payload(
    *,
    tier: str,
    reason: str,
    core_universe_flag: bool,
    pullback_ladder_stage: int,
    mode_payload: dict[str, Any],
    missing: list[str],
    short_horizon_payload: dict[str, Any],
) -> dict[str, Any]:
    return {
        "opportunity_tier": tier,
        "opportunity_tier_reason": reason,
        "opportunity_tier_missing": list(dict.fromkeys(missing)),
        "core_universe_flag": core_universe_flag,
        "pullback_ladder_stage": pullback_ladder_stage,
        "frozen_large_opportunity_tiers": [
            TIER_1_SIGNIFICANT,
            TIER_0_SYSTEMIC_PULLBACK,
        ],
        "event_catalyst_role": "annotation_only",
        **mode_payload,
        **short_horizon_payload,
    }


def _watch_threshold(core_universe_flag: bool) -> float:
    return 50.0 if core_universe_flag else 55.0


def _float_or_default(value: Any, default: float) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except Exception:
        return default


def _short_horizon_payload(
    *,
    unified_score_output: dict[str, Any],
    context_payload: dict[str, Any],
    selection_features: dict[str, Any],
    risk_inputs: dict[str, Any],
    mode_payload: dict[str, Any],
) -> dict[str, Any]:
    metrics = mode_payload.get("opportunity_mode_evidence") or {}
    momentum_3d = _first_float(
        metrics.get("momentum_3d_score"),
        selection_features.get("momentum_3d_score"),
        selection_features.get("momentum_score"),
        unified_score_output.get("momentum_3d_score"),
        unified_score_output.get("momentum_score"),
        50.0,
    )
    rs_3d = _first_float(
        selection_features.get("adjusted_rs_score"),
        selection_features.get("rs_score"),
        metrics.get("rs_score"),
        unified_score_output.get("rs_score"),
        50.0,
    )
    flow_3d = _first_float(
        selection_features.get("flow_score"),
        selection_features.get("sector_flow_score"),
        metrics.get("flow_score"),
        unified_score_output.get("flow_score"),
        unified_score_output.get("sector_flow_score"),
        50.0,
    )
    volatility_score = _first_float(
        selection_features.get("volatility_score"),
        unified_score_output.get("volatility_score"),
        50.0,
    )
    liquidity_score = _first_float(
        selection_features.get("liquidity_score"),
        unified_score_output.get("liquidity_score"),
        50.0,
    )
    volatility_penalty = max(0.0, 50.0 - volatility_score) * 0.20
    liquidity_support = max(0.0, liquidity_score - 50.0) * 0.10
    short_horizon_score = round(
        0.35 * momentum_3d
        + 0.30 * rs_3d
        + 0.25 * flow_3d
        - volatility_penalty
        + liquidity_support,
        2,
    )

    carry_momentum_score = _first_float(
        selection_features.get("momentum_score"),
        selection_features.get("momentum_14d_score"),
        selection_features.get("momentum_21d_score"),
        metrics.get("momentum"),
        metrics.get("carry_momentum_score"),
        unified_score_output.get("momentum_score"),
        unified_score_output.get("momentum"),
        50.0,
    )
    carry_relative_strength_score = _first_float(
        selection_features.get("adjusted_rs_score"),
        selection_features.get("rs_score"),
        selection_features.get("relative_strength_score"),
        metrics.get("relative_strength"),
        metrics.get("carry_relative_strength_score"),
        unified_score_output.get("adjusted_rs_score"),
        unified_score_output.get("rs_score"),
        50.0,
    )
    carry_flow_score = _first_float(
        selection_features.get("flow_score"),
        selection_features.get("sector_flow_score"),
        metrics.get("flow"),
        metrics.get("carry_flow_score"),
        unified_score_output.get("flow_score"),
        unified_score_output.get("sector_flow_score"),
        50.0,
    )
    carry_capital_flow_score = _first_float(
        selection_features.get("capital_flow_score"),
        unified_score_output.get("capital_flow_score"),
        50.0,
    )
    carry_score = round(
        0.45 * carry_momentum_score
        + 0.30 * carry_relative_strength_score
        + 0.15 * carry_flow_score
        + 0.10 * carry_capital_flow_score,
        2,
    )
    pre_entry_return_5d = _as_return_fraction(
        _first_float(
            selection_features.get("trend_1w_pct"),
            selection_features.get("return_5d"),
        ),
        prefer_percentage=False,
    )
    pre_entry_return_15d = _as_return_fraction(selection_features.get("return_15d"), prefer_percentage=False)
    pre_entry_return_20d = _as_return_fraction(
        _first_float(
            selection_features.get("trend_1m_pct"),
            selection_features.get("return_21d"),
            unified_score_output.get("return_21d"),
        ),
        prefer_percentage=False,
    )
    warmup_reversal_score = _warmup_reversal_score(
        pre_entry_return_5d=pre_entry_return_5d,
        pre_entry_return_15d=pre_entry_return_15d,
        pre_entry_return_20d=pre_entry_return_20d,
        momentum_3d_score=momentum_3d,
    )
    has_warmup = (
        (pre_entry_return_20d is not None and pre_entry_return_20d <= -0.03)
        or (pre_entry_return_15d is not None and pre_entry_return_15d <= -0.05)
    )
    if has_warmup:
        selection_score_v2 = round(
            0.50 * short_horizon_score + 0.30 * carry_score + 0.20 * warmup_reversal_score,
            2,
        )
    else:
        selection_score_v2 = round(0.65 * short_horizon_score + 0.35 * carry_score, 2)
    blocked = _clearly_adverse_context(context_payload=context_payload, risk_inputs=risk_inputs)
    daily_eligible = bool(mode_payload.get("opportunity_mode_eligible"))
    if blocked or short_horizon_score < 50.0:
        state = IGNORE
    elif not daily_eligible:
        state = WATCH
    elif short_horizon_score >= 58.0 and liquidity_score >= 45.0:
        state = ACTIONABLE_SMALL_TRADE
    else:
        state = TRADE_CANDIDATE

    return {
        "short_horizon_state": state,
        "short_horizon_score": short_horizon_score,
        "selection_score_v2": selection_score_v2,
        "short_horizon_components": {
            "momentum_3d": round(momentum_3d, 2),
            "rs_3d": round(rs_3d, 2),
            "flow_3d": round(flow_3d, 2),
            "volatility_penalty": round(volatility_penalty, 2),
            "liquidity_support": round(liquidity_support, 2),
            "carry_momentum": round(carry_momentum_score, 2),
            "carry_relative_strength": round(carry_relative_strength_score, 2),
            "carry_flow": round(carry_flow_score, 2),
            "carry_capital_flow": round(carry_capital_flow_score, 2),
            "carry_score": carry_score,
        },
        "selection_score_v2_components": {
            "selection_short_horizon_weight": 0.50 if has_warmup else 0.65,
            "selection_carry_weight": 0.30 if has_warmup else 0.35,
            "selection_warmup_reversal_weight": 0.20 if has_warmup else 0.0,
            "selection_warmup_reversal_score": round(warmup_reversal_score, 2),
            "selection_pre_entry_return_5d": pre_entry_return_5d,
            "selection_pre_entry_return_15d": pre_entry_return_15d,
            "selection_pre_entry_return_20d": pre_entry_return_20d,
            "selection_carry_score": carry_score,
            "selection_score": selection_score_v2,
        },
        "short_horizon_blocked_by_adverse_context": blocked,
        "small_trade_upgrade_state": _small_trade_upgrade_state(
            state=state,
            selection_features=selection_features,
            risk_inputs=risk_inputs,
            rs_positive=bool(metrics.get("rs_positive")),
            flow_positive=bool(metrics.get("flow_positive")),
        ),
        "sizing_constraint": "SMALL_ONLY",
    }


def _small_trade_upgrade_state(
    *,
    state: str,
    selection_features: dict[str, Any],
    risk_inputs: dict[str, Any],
    rs_positive: bool,
    flow_positive: bool,
) -> str:
    perf_1d = _first_float(
        selection_features.get("observed_1d_performance"),
        risk_inputs.get("observed_1d_performance"),
    )
    perf_3d = _first_float(
        selection_features.get("observed_3d_performance"),
        risk_inputs.get("observed_3d_performance"),
    )
    positive_follow_through = (perf_1d is not None and perf_1d > 0.0) or (
        perf_3d is not None and perf_3d > 0.0
    )
    risk_violation = bool(
        risk_inputs.get("risk_violation")
        or risk_inputs.get("stop_hit")
        or risk_inputs.get("risk_blocked")
    )
    if state == ACTIONABLE_SMALL_TRADE and positive_follow_through and rs_positive and flow_positive and not risk_violation:
        return ADD_ALLOWED
    return ADD_NOT_ALLOWED


def _clearly_adverse_context(
    *,
    context_payload: dict[str, Any],
    risk_inputs: dict[str, Any],
) -> bool:
    if bool(context_payload.get("adverse_event") or context_payload.get("clearly_adverse")):
        return True
    direction = str(
        context_payload.get("event_direction")
        or context_payload.get("latest_event_direction")
        or ""
    ).lower()
    if direction in {"bearish", "negative", "adverse"}:
        return True
    if str(context_payload.get("event_gate") or "").lower() in {"blocked", "reject", "rejected"}:
        return True
    if str((risk_inputs.get("macro_risk") or {}).get("level") or "").lower() == "high":
        return True
    return False


def _first_float(*values: Any) -> float:
    for value in values:
        parsed = _float_or_none(value)
        if parsed is not None:
            return parsed
    return 0.0


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None


def _clamp(value: float, low: float, high: float) -> float:
    if value < low:
        return low
    if value > high:
        return high
    return value


def _as_return_fraction(value: float | None, *, prefer_percentage: bool = False) -> float | None:
    parsed = _float_or_none(value)
    if parsed is None:
        return None
    if prefer_percentage:
        return parsed / 100.0
    if abs(parsed) > 2.0:
        return parsed / 100.0
    return parsed


def _warmup_reversal_score(
    pre_entry_return_5d: float | None,
    pre_entry_return_15d: float | None,
    pre_entry_return_20d: float | None,
    momentum_3d_score: float,
) -> float:
    if (
        pre_entry_return_5d is None
        and pre_entry_return_15d is None
        and pre_entry_return_20d is None
    ):
        return 50.0
    score = 50.0
    if pre_entry_return_20d is not None:
        score += _clamp((-pre_entry_return_20d) * 180.0, 0.0, 22.0)
    if pre_entry_return_15d is not None:
        score += _clamp((-pre_entry_return_15d) * 140.0, -4.0, 16.0)
    if pre_entry_return_5d is not None:
        score += _clamp(pre_entry_return_5d * 300.0, -15.0, 12.0)
        if pre_entry_return_5d >= 0.0 and (pre_entry_return_15d or 0.0) < -0.06:
            score += 8.0
    if pre_entry_return_15d is not None:
        if pre_entry_return_15d < -0.06 and momentum_3d_score >= 55.0:
            score += 6.0
        elif pre_entry_return_15d < -0.12 and momentum_3d_score < 50.0:
            score -= 6.0
    return _clamp(score, 0.0, 100.0)
