"""Recovery Engine V2 — with World Model context integration.

Discovery layer for repair and rebound opportunities.

Answers: "Is this decline still happening, or has capital started returning?"

V2 changes from V1:
- Drawdown depth is an eligibility filter, not a scoring dimension.
- Decline origin is classified before scoring begins.
- RECOVERY_WATCH replaced by FALSE_BOUNCE / EARLY_RECOVERY /
  CONFIRMED_RECOVERY / OVEREXTENDED_RECOVERY.
- Scoring weights are repair-centric: repair(0.35), volume(0.25),
  pace(0.25), news_recovery(0.15 when world model available).
- Validation horizon is 1D/3D only. 20D alpha is not the target metric.

World model integration:
- WorldModelContextProvider (optional) provides classified events with
  event_type and direction. When available:
    * decline_classification uses event_type + direction directly instead
      of inferring from price structure.
    * news_recovery_signal measures direction shift and catalyst presence.
    * FALSE_BOUNCE detection is strengthened when no bullish catalyst
      exists and memory_signal.stance is "skeptical".
    * CONFIRMED_RECOVERY is strengthened when TickerStage.REPAIR appears
      in world model observations.
- Falls back cleanly to OHLCV-only when provider is None.

Not responsible for: explaining macro causes, approving trade size, or
execution quality. All of those are downstream.

Do NOT integrate into production ranking until Recovery-only and
Recovery+Flow backtests quantify independent contribution.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

MINIMUM_DRAWDOWN_PCT: float = 0.05

VALIDATION_HORIZONS: list[str] = ["1D", "3D"]
VALIDATION_NOTE: str = (
    "Evaluate on 1D/3D outcomes only. "
    "Validate whether FALSE_BOUNCE, EARLY_RECOVERY, and CONFIRMED_RECOVERY "
    "labels predicted correctly. 20D alpha is not the target metric."
)

# Maps WorldModelStore event_type values to Recovery Engine decline origin labels.
_EVENT_TYPE_TO_ORIGIN: dict[str, str] = {
    "earnings": "earnings",
    "analyst_price_target": "guidance",
    "analyst_rating": "guidance",
    "insider_trade": "guidance",
    "product_launch": "guidance",
    "valuation": "guidance",
    "regulation": "regulatory",
    "litigation": "regulatory",
    "sec_filing": "regulatory",
    "macro_rates": "macro",
    "macro_inflation": "macro",
    "macro_jobs": "macro",
    "supply_chain": "sector",
    "competition": "sector",
    "short_pressure": "panic",
}


@dataclass(frozen=True)
class RecoveryEngineWeights:
    """Drawdown depth is intentionally absent — it is an eligibility gate, not a signal.

    news_recovery weight applies only when a world_model_context_provider is
    wired in. When it is None the engine normalises the remaining three weights
    to sum to 1.0 automatically.
    """
    repair_signal: float = 0.35
    volume_character: float = 0.25
    pace_change: float = 0.25
    news_recovery: float = 0.15


class RecoveryEngine:
    """Discovery layer for repair and rebound opportunities.

    Parallel to FlowIntelligenceEngine but targets names recovering from
    weakness rather than accelerating from strength. Validated on 1D/3D
    as a discovery layer, not a standalone return factor.
    """

    def __init__(
        self,
        price_service: Any,
        *,
        benchmark: str = "SPY",
        weights: RecoveryEngineWeights | None = None,
        minimum_drawdown_pct: float = MINIMUM_DRAWDOWN_PCT,
        world_model_context_provider: Any | None = None,
    ) -> None:
        self.price_service = price_service
        self.benchmark = benchmark.upper()
        self.weights = weights or RecoveryEngineWeights()
        self.minimum_drawdown_pct = minimum_drawdown_pct
        self.world_model_context_provider = world_model_context_provider

    def analyze_many(
        self,
        tickers: list[str],
        *,
        as_of: str | None = None,
    ) -> dict[str, Any]:
        symbols = _unique_symbols(tickers)
        run_date = as_of or datetime.now(timezone.utc).date().isoformat()
        if not symbols:
            return _empty_result(run_date, self.benchmark, self.weights)

        profiles: dict[str, dict[str, Any]] = {}
        for symbol in [self.benchmark] + symbols:
            profiles[symbol] = self._load_profile(symbol, run_date)

        benchmark_profile = profiles[self.benchmark]
        wm_contexts = self._world_model_contexts(symbols, as_of=run_date)

        candidates = []
        for symbol in symbols:
            row = self._score_symbol(
                symbol,
                profiles[symbol],
                benchmark_profile,
                wm_contexts.get(symbol, {}),
            )
            candidates.append(row)

        candidates.sort(key=lambda row: row["score"], reverse=True)
        return {
            "as_of": run_date,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "benchmark": self.benchmark,
            "mode": "standalone_not_production_ranking",
            "version": "v2",
            "world_model_active": self.world_model_context_provider is not None,
            "validation_horizons": VALIDATION_HORIZONS,
            "validation_note": VALIDATION_NOTE,
            "validation_gate": (
                "Do not merge into production ranking until Recovery-only and "
                "Recovery+Flow backtests quantify independent contribution."
            ),
            "weights": self.weights.__dict__,
            "minimum_drawdown_pct": self.minimum_drawdown_pct,
            "count": len(candidates),
            "candidates": candidates,
        }

    def _score_symbol(
        self,
        symbol: str,
        profile: dict[str, Any],
        benchmark_profile: dict[str, Any],
        wm_context: dict[str, Any],
    ) -> dict[str, Any]:
        drawdown = _drawdown_signal(profile, benchmark_profile)

        depth = abs(drawdown.get("drawdown_from_20d_high_pct") or 0.0)
        if depth < self.minimum_drawdown_pct:
            return _ineligible_result(symbol, drawdown, reason="insufficient_drawdown")

        decline_class = _decline_classification(profile, benchmark_profile, wm_context)
        repair = _repair_signal(profile, benchmark_profile)
        volume_char = _volume_character_signal(profile)
        pace = _pace_change_signal(profile)
        news = _news_recovery_signal(wm_context)
        risk = _recovery_risk_signal(symbol, repair, pace, volume_char, news)
        score = _weighted_score(
            weights=self.weights,
            repair_score=repair["repair_score"],
            volume_score=volume_char["volume_character_score"],
            pace_score=pace["pace_change_score"],
            news_score=news["news_recovery_score"],
            has_world_model=bool(wm_context),
        )
        status = _recovery_status(score, risk, repair, drawdown, pace, profile, news)
        return {
            "ticker": symbol,
            "score": score,
            "status": status,
            "eligible": True,
            "drawdown": drawdown,
            "decline_classification": decline_class,
            "repair": repair,
            "volume_character": volume_char,
            "pace_change": pace,
            "news_recovery": news,
            "risk": risk,
            "llm_explanation_input": {
                "repair_score": repair["repair_score"],
                "volume_character_score": volume_char["volume_character_score"],
                "pace_change_score": pace["pace_change_score"],
                "news_recovery_score": news["news_recovery_score"],
                "decline_origin": decline_class["origin"],
                "decline_source": decline_class["source"],
                "risk_level": risk["risk_level"],
                "drawdown_pct": drawdown.get("drawdown_from_20d_high_pct"),
                "memory_stance": news.get("memory_stance"),
                "world_model_stage": news.get("world_model_stage"),
            },
            "explanation": _deterministic_explanation(
                symbol=symbol,
                score=score,
                status=status,
                drawdown=drawdown,
                decline_class=decline_class,
                repair=repair,
                volume_char=volume_char,
                news=news,
                risk=risk,
            ),
        }

    def _load_profile(self, ticker: str, as_of: str) -> dict[str, Any]:
        start = (date.fromisoformat(as_of) - timedelta(days=60)).isoformat()
        try:
            rows = self.price_service.get_price_range(ticker, start, as_of) or []
        except Exception:
            rows = []
        return _build_profile(ticker, rows)

    def _world_model_contexts(
        self,
        symbols: list[str],
        *,
        as_of: str,
    ) -> dict[str, dict[str, Any]]:
        provider = self.world_model_context_provider
        if provider is None:
            return {symbol: {} for symbol in symbols}
        try:
            return provider.bulk_context(symbols, as_of=as_of) or {}
        except Exception:
            return {symbol: {} for symbol in symbols}


# ── profile builder ───────────────────────────────────────────────────────────

def _build_profile(ticker: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    usable = [row for row in rows if row.get("close") is not None]
    closes = [c for c in [_f(row.get("close")) for row in usable] if c is not None]
    opens_ = [_f(row.get("open")) for row in usable]
    highs = [_f(row.get("high")) for row in usable]
    lows = [_f(row.get("low")) for row in usable]
    volumes = [max(0.0, _f(row.get("volume")) or 0.0) for row in usable]
    return {
        "ticker": ticker.upper(),
        "row_count": len(usable),
        "closes": closes,
        "opens": opens_,
        "highs": highs,
        "lows": lows,
        "volumes": volumes,
    }


# ── signal: drawdown (eligibility only) ──────────────────────────────────────

def _drawdown_signal(
    profile: dict[str, Any],
    benchmark: dict[str, Any],
) -> dict[str, Any]:
    closes = profile["closes"]
    if len(closes) < 5:
        return {"drawdown_from_20d_high_pct": None, "missing": "insufficient_data"}

    recent_high_20 = max(closes[-20:]) if len(closes) >= 20 else max(closes)
    current = closes[-1]
    drawdown_from_high = (current - recent_high_20) / recent_high_20 if recent_high_20 else None

    ma20 = _mean(closes[-20:]) if len(closes) >= 20 else _mean(closes)
    distance_from_ma20 = (current - ma20) / ma20 if ma20 else None

    bm_closes = benchmark["closes"]
    bm_high_20 = max(bm_closes[-20:]) if len(bm_closes) >= 20 else (max(bm_closes) if bm_closes else None)
    bm_current = bm_closes[-1] if bm_closes else None
    bm_drawdown = (bm_current - bm_high_20) / bm_high_20 if bm_current and bm_high_20 else None
    relative_drawdown = (
        drawdown_from_high - bm_drawdown
        if drawdown_from_high is not None and bm_drawdown is not None
        else None
    )

    return {
        "drawdown_from_20d_high_pct": _r(drawdown_from_high),
        "distance_from_ma20_pct": _r(distance_from_ma20),
        "relative_drawdown_vs_benchmark_pct": _r(relative_drawdown),
        "recent_high_20d": _r(recent_high_20),
        "current_price": _r(current),
        "classification": _drawdown_classification(drawdown_from_high),
    }


def _drawdown_classification(drawdown: float | None) -> str:
    if drawdown is None:
        return "unknown"
    depth = abs(drawdown)
    if depth < 0.03:
        return "no_dislocation"
    if depth < 0.08:
        return "mild_pullback"
    if depth < 0.15:
        return "moderate_decline"
    if depth < 0.25:
        return "significant_decline"
    if depth < 0.40:
        return "deep_decline"
    return "extreme_decline"


# ── signal: decline classification ───────────────────────────────────────────

def _decline_classification(
    profile: dict[str, Any],
    benchmark: dict[str, Any],
    wm_context: dict[str, Any],
) -> dict[str, Any]:
    """Classify the origin of the drawdown.

    Primary path: read event_type + direction from world model recent_events.
    This directly maps to: earnings, guidance, regulatory, macro, sector, panic.

    Fallback path (no world model / no bearish events found): infer from OHLCV
    structure — panic (speed + volume), event_driven (single gap-down), macro
    (benchmark correlation), or gradual_idiosyncratic.

    Output always includes a `source` field: "world_model" or "ohlcv_inferred".
    """
    # ── primary path: world model events ─────────────────────────────────
    if wm_context:
        result = _classify_from_events(wm_context)
        if result is not None:
            return result

    # ── fallback path: OHLCV inference ───────────────────────────────────
    return _classify_from_ohlcv(profile, benchmark)


def _classify_from_events(wm_context: dict[str, Any]) -> dict[str, Any] | None:
    """Read decline origin from classified world model events.

    Returns None if no usable bearish events found (caller falls back to OHLCV).
    """
    events: list[dict[str, Any]] = wm_context.get("recent_events") or []
    bearish = [
        e for e in events
        if str(e.get("direction") or "").lower() == "bearish"
    ]
    if not bearish:
        return None

    origin_votes: dict[str, float] = {}
    evidence: list[str] = []

    for event in bearish[:10]:
        raw_type = str(event.get("event_type") or "general_news")
        origin = _EVENT_TYPE_TO_ORIGIN.get(raw_type, "unknown")
        tier = str(event.get("materiality_tier") or "tier2").lower()
        confidence = str(event.get("confidence") or "medium").lower()
        weight = 1.0
        if tier == "tier1":
            weight = 2.0
        if confidence == "high":
            weight *= 1.5
        elif confidence == "low":
            weight *= 0.5
        origin_votes[origin] = origin_votes.get(origin, 0.0) + weight
        evidence.append(f"{raw_type}:{str(event.get('direction', ''))}")

    if not origin_votes:
        return None

    top_origin = max(origin_votes, key=lambda k: origin_votes[k])
    total_weight = sum(origin_votes.values())
    confidence_score = round(origin_votes[top_origin] / total_weight, 3) if total_weight else 0.5

    return {
        "origin": top_origin,
        "confidence": confidence_score,
        "source": "world_model",
        "evidence": evidence[:6],
        "candidates": {k: round(v / total_weight, 3) for k, v in origin_votes.items()},
        "bearish_event_count": len(bearish),
    }


def _classify_from_ohlcv(
    profile: dict[str, Any],
    benchmark: dict[str, Any],
) -> dict[str, Any]:
    """Infer decline origin from price/volume structure alone."""
    closes = profile["closes"]
    volumes = profile["volumes"]
    bm_closes = benchmark["closes"]

    if len(closes) < 5:
        return {
            "origin": "unknown",
            "confidence": 0.0,
            "source": "ohlcv_inferred",
            "evidence": ["insufficient_data"],
            "candidates": {},
        }

    n = len(closes)
    peak_idx = closes.index(max(closes))
    decline_closes = closes[peak_idx:]
    decline_vols = volumes[peak_idx:] if len(volumes) >= peak_idx else []

    evidence: list[str] = []
    candidates: dict[str, float] = {}

    # Panic: rapid peak-to-trough decline + volume spike
    if len(decline_closes) >= 2:
        trough_idx = decline_closes.index(min(decline_closes))
        peak_to_trough = decline_closes[: trough_idx + 1]
        span_days = len(peak_to_trough) - 1
        total_decline = (
            (peak_to_trough[-1] - peak_to_trough[0]) / peak_to_trough[0]
            if peak_to_trough[0] else 0.0
        )
        fast_decline = span_days <= 7 and total_decline < -0.12
        avg_pre_vol = _mean(volumes[:peak_idx]) if peak_idx > 0 else None
        avg_decline_vol = _mean(decline_vols) if decline_vols else None
        vol_spike = avg_pre_vol and avg_decline_vol and avg_decline_vol > avg_pre_vol * 1.8
        if fast_decline and vol_spike:
            candidates["panic"] = 0.8
            evidence.append(f"rapid_decline_{abs(total_decline):.0%}_in_{span_days}d_with_volume_spike")
        elif fast_decline:
            candidates["panic"] = 0.5
            evidence.append(f"rapid_decline_{abs(total_decline):.0%}_in_{span_days}d")

    # Event-driven: single large gap-down
    day_returns = [
        (closes[i] - closes[i - 1]) / closes[i - 1]
        for i in range(max(1, peak_idx), n)
        if closes[i - 1]
    ]
    event_days = [r for r in day_returns if r < -0.07]
    if event_days:
        severity = min(event_days)
        candidates["event_driven"] = 0.75 + min(0.20, abs(severity) - 0.07)
        evidence.append(f"single_gap_down_{severity:.1%}")

    # Macro: high correlation with benchmark during decline leg
    bm_decline = bm_closes[peak_idx:] if len(bm_closes) > peak_idx else bm_closes[-len(decline_closes):]
    if len(decline_closes) >= 5 and len(bm_decline) >= 5:
        corr = _correlation(decline_closes, bm_decline[:len(decline_closes)])
        if corr is not None:
            if corr > 0.75:
                candidates["macro"] = corr
                evidence.append(f"high_benchmark_correlation_{corr:.2f}")
            elif corr > 0.45:
                candidates["sector"] = corr
                evidence.append(f"moderate_benchmark_correlation_{corr:.2f}")

    if not candidates:
        candidates["gradual_idiosyncratic"] = 0.5
        evidence.append("no_distinctive_pattern_detected")

    origin = max(candidates, key=lambda k: candidates[k])
    return {
        "origin": origin,
        "confidence": round(candidates[origin], 3),
        "source": "ohlcv_inferred",
        "evidence": evidence,
        "candidates": {k: round(v, 3) for k, v in candidates.items()},
    }


# ── signal: news recovery (world model) ──────────────────────────────────────

def _news_recovery_signal(wm_context: dict[str, Any]) -> dict[str, Any]:
    """Measure whether the news cycle is turning toward recovery.

    Uses WorldModelContextProvider output:
    - recent_events: direction + event_type history
    - memory_signal: stance (skeptical / use_recent_events / etc.)
    - recent_observations: may include TickerStage.REPAIR

    When wm_context is empty (no provider), returns a neutral baseline.
    """
    if not wm_context:
        return _neutral_news_signal()

    events: list[dict[str, Any]] = wm_context.get("recent_events") or []
    memory: dict[str, Any] = wm_context.get("memory_signal") or {}
    observations: list[dict[str, Any]] = wm_context.get("recent_observations") or []

    # Direction breakdown
    bullish_events = [e for e in events if str(e.get("direction") or "").lower() == "bullish"]
    bearish_events = [e for e in events if str(e.get("direction") or "").lower() == "bearish"]
    neutral_events = [e for e in events if str(e.get("direction") or "").lower() == "neutral"]

    # Direction shift: most recent event is no longer bearish
    latest_direction = str((events[0].get("direction") or "") if events else "").lower()
    direction_shift = bool(
        bearish_events
        and bullish_events
        and events  # events is not empty
        and str(events[0].get("direction") or "").lower() == "bullish"
    )

    # Most recent bullish catalyst type
    latest_bullish_catalyst = (
        str(bullish_events[0].get("event_type") or "")
        if bullish_events else None
    )

    # World model REPAIR stage detected in observations
    world_model_stage = _extract_world_model_stage(observations)
    repair_stage_confirmed = world_model_stage == "repair"

    # Memory stance
    memory_stance = str(memory.get("stance") or "no_memory")

    # False bounce risk from news: price bouncing but news still bearish
    false_bounce_risk_from_news = (
        len(bearish_events) > len(bullish_events)
        and not direction_shift
        and memory_stance in {"skeptical", "no_memory"}
    )

    score = _news_recovery_score(
        bullish_count=len(bullish_events),
        bearish_count=len(bearish_events),
        direction_shift=direction_shift,
        repair_stage_confirmed=repair_stage_confirmed,
        memory_stance=memory_stance,
        false_bounce_risk=false_bounce_risk_from_news,
    )

    return {
        "news_recovery_score": score,
        "direction_shift_detected": direction_shift,
        "latest_event_direction": latest_direction or None,
        "bullish_event_count": len(bullish_events),
        "bearish_event_count": len(bearish_events),
        "neutral_event_count": len(neutral_events),
        "latest_bullish_catalyst": latest_bullish_catalyst,
        "world_model_stage": world_model_stage,
        "repair_stage_confirmed": repair_stage_confirmed,
        "memory_stance": memory_stance,
        "false_bounce_risk_from_news": false_bounce_risk_from_news,
        "source": "world_model",
    }


def _news_recovery_score(
    *,
    bullish_count: int,
    bearish_count: int,
    direction_shift: bool,
    repair_stage_confirmed: bool,
    memory_stance: str,
    false_bounce_risk: bool,
) -> float:
    score = 50.0

    # Direction shift is a strong recovery signal
    if direction_shift:
        score += 18.0

    # World model REPAIR stage: direct confirmation
    if repair_stage_confirmed:
        score += 20.0

    # Net event direction
    total = bullish_count + bearish_count
    if total > 0:
        net_bullish_ratio = (bullish_count - bearish_count) / total
        score += net_bullish_ratio * 15.0

    # Memory stance
    if memory_stance == "use_outcome_history":
        score += 8.0
    elif memory_stance == "use_recent_events":
        score += 4.0
    elif memory_stance == "skeptical":
        score -= 12.0

    # False bounce risk from news
    if false_bounce_risk:
        score -= 15.0

    return _clamp(round(score, 1))


def _extract_world_model_stage(observations: list[dict[str, Any]]) -> str | None:
    """Pull the most recent TickerStage value out of observations if present."""
    for obs in observations:
        stage = str(obs.get("stage") or "").lower()
        if stage:
            return stage
    return None


def _neutral_news_signal() -> dict[str, Any]:
    return {
        "news_recovery_score": 50.0,
        "direction_shift_detected": False,
        "latest_event_direction": None,
        "bullish_event_count": 0,
        "bearish_event_count": 0,
        "neutral_event_count": 0,
        "latest_bullish_catalyst": None,
        "world_model_stage": None,
        "repair_stage_confirmed": False,
        "memory_stance": "no_memory",
        "false_bounce_risk_from_news": False,
        "source": "unavailable",
    }


# ── signal: repair ────────────────────────────────────────────────────────────

def _repair_signal(
    profile: dict[str, Any],
    benchmark: dict[str, Any],
) -> dict[str, Any]:
    closes = profile["closes"]
    highs = profile["highs"]
    lows = profile["lows"]
    volumes = profile["volumes"]

    if len(closes) < 5:
        return {"repair_score": 50.0, "missing": "insufficient_data"}

    recent_closes = closes[-5:]
    prior_closes = closes[-10:-5] if len(closes) >= 10 else closes[:-5]

    recent_return = (recent_closes[-1] - recent_closes[0]) / recent_closes[0] if recent_closes[0] else None
    prior_return = (prior_closes[-1] - prior_closes[0]) / prior_closes[0] if prior_closes and prior_closes[0] else None
    momentum_inflection = (
        recent_return is not None and prior_return is not None
        and recent_return > prior_return
    )

    n = len(closes)
    day_returns = [
        (closes[i] - closes[i - 1]) / closes[i - 1]
        for i in range(max(1, n - 5), n)
        if closes[i - 1]
    ]
    up_days = sum(1 for r in day_returns if r > 0)
    down_days = sum(1 for r in day_returns if r <= 0)

    close_positions: list[float] = []
    for i in range(max(0, n - 5), n):
        h = highs[i] if i < len(highs) else None
        lo = lows[i] if i < len(lows) else None
        c = closes[i]
        if h is not None and lo is not None and h > lo and c is not None:
            close_positions.append((c - lo) / (h - lo))
    avg_close_position = _mean(close_positions) if close_positions else None

    n10 = max(1, n - 10)
    up_vol, dn_vol = [], []
    for i in range(n10, n):
        if i >= len(volumes):
            continue
        r = (closes[i] - closes[i - 1]) / closes[i - 1] if closes[i - 1] else 0.0
        (up_vol if r > 0 else dn_vol).append(volumes[i])
    avg_up_vol = _mean(up_vol) or 0.0
    avg_dn_vol = _mean(dn_vol) or 0.0
    volume_on_up_vs_down = avg_up_vol / avg_dn_vol if avg_dn_vol > 0 else 1.0

    bm_closes = benchmark["closes"]
    bm_recent = bm_closes[-5:] if len(bm_closes) >= 5 else bm_closes
    bm_recent_return = (
        (bm_recent[-1] - bm_recent[0]) / bm_recent[0]
        if bm_recent and bm_recent[0]
        else None
    )
    rs_recent = (
        recent_return - bm_recent_return
        if recent_return is not None and bm_recent_return is not None
        else None
    )

    consecutive_up = 0
    for r in reversed(day_returns):
        if r > 0:
            consecutive_up += 1
        else:
            break

    score = _repair_score(
        up_days=up_days,
        down_days=down_days,
        momentum_inflection=momentum_inflection,
        avg_close_position=avg_close_position,
        volume_on_up_vs_down=volume_on_up_vs_down,
        rs_recent=rs_recent,
    )
    return {
        "repair_score": score,
        "up_days_last5": up_days,
        "down_days_last5": down_days,
        "consecutive_up_days": consecutive_up,
        "recent_5d_return": _r(recent_return),
        "prior_5d_return": _r(prior_return),
        "momentum_inflection": momentum_inflection,
        "avg_close_position_last5": _r(avg_close_position),
        "volume_on_up_vs_down_last10": _r(volume_on_up_vs_down),
        "rs_vs_benchmark_last5": _r(rs_recent),
        "repair_classification": _repair_classification(score),
    }


def _repair_score(
    *,
    up_days: int,
    down_days: int,
    momentum_inflection: bool,
    avg_close_position: float | None,
    volume_on_up_vs_down: float,
    rs_recent: float | None,
) -> float:
    score = 50.0
    if up_days > down_days:
        score += (up_days - down_days) * 6.0
    elif down_days > up_days:
        score -= (down_days - up_days) * 6.0
    if momentum_inflection:
        score += 12.0
    if avg_close_position is not None:
        score += (avg_close_position - 0.5) * 20.0
    if volume_on_up_vs_down > 1.2:
        score += 8.0
    elif volume_on_up_vs_down < 0.8:
        score -= 8.0
    if rs_recent is not None:
        score += rs_recent * 300.0
    return _clamp(round(score, 1))


def _repair_classification(score: float) -> str:
    if score >= 75:
        return "active_repair"
    if score >= 60:
        return "early_repair"
    if score >= 45:
        return "stabilizing"
    return "still_declining"


# ── signal: volume character ──────────────────────────────────────────────────

def _volume_character_signal(profile: dict[str, Any]) -> dict[str, Any]:
    closes = profile["closes"]
    volumes = profile["volumes"]

    if len(closes) < 6 or len(volumes) < 6:
        return {"volume_character_score": 50.0, "missing": "insufficient_data"}

    n = len(closes)
    window = min(10, n - 1)
    avg_vol_20 = _mean(volumes[-21:-1]) if len(volumes) >= 21 else _mean(volumes[:-1])

    up_day_vols, dn_day_vols = [], []
    for i in range(n - window, n):
        if i < 1 or i >= len(volumes):
            continue
        r = (closes[i] - closes[i - 1]) / closes[i - 1] if closes[i - 1] else 0.0
        (up_day_vols if r > 0 else dn_day_vols).append(volumes[i])

    avg_up = _mean(up_day_vols) or 0.0
    avg_dn = _mean(dn_day_vols) or 0.0

    def _dn_vols_in_range(start: int, end: int) -> list[float]:
        return [
            volumes[i]
            for i in range(start, end)
            if i >= 1 and i < len(volumes) and closes[i - 1]
            and (closes[i] - closes[i - 1]) / closes[i - 1] <= 0
        ]

    dn_recent = _dn_vols_in_range(n - 5, n)
    dn_prior = _dn_vols_in_range(n - 10, n - 5)
    avg_dn_recent = _mean(dn_recent) or 0.0
    avg_dn_prior = _mean(dn_prior) or 0.0
    selling_volume_declining = avg_dn_recent < avg_dn_prior * 0.85 if avg_dn_prior > 0 else False

    recent_avg_vol = _mean(volumes[-5:]) or 0.0
    rvol = recent_avg_vol / avg_vol_20 if avg_vol_20 else None

    score = _volume_character_score(avg_up, avg_dn, selling_volume_declining, rvol)
    return {
        "volume_character_score": score,
        "avg_up_day_volume": _r(avg_up, 0),
        "avg_dn_day_volume": _r(avg_dn, 0),
        "up_vs_down_volume_ratio": _r(avg_up / avg_dn if avg_dn > 0 else None),
        "selling_volume_declining": selling_volume_declining,
        "recent_rvol_5d": _r(rvol),
        "volume_classification": _volume_classification(avg_up, avg_dn, selling_volume_declining),
    }


def _volume_character_score(
    avg_up: float,
    avg_dn: float,
    selling_declining: bool,
    rvol: float | None,
) -> float:
    score = 50.0
    if avg_dn > 0:
        ratio = avg_up / avg_dn
        if ratio > 1.3:
            score += 15.0
        elif ratio > 1.1:
            score += 8.0
        elif ratio < 0.7:
            score -= 18.0
        elif ratio < 0.8:
            score -= 10.0
    if selling_declining:
        score += 12.0
    if rvol is not None and rvol < 0.8:
        score += 5.0
    elif rvol is not None and rvol > 1.5:
        score -= 5.0
    return _clamp(round(score, 1))


def _volume_classification(avg_up: float, avg_dn: float, selling_declining: bool) -> str:
    if avg_dn <= 0:
        return "unknown"
    ratio = avg_up / avg_dn
    if ratio > 1.3 and selling_declining:
        return "distribution_exhausting_buyers_returning"
    if ratio > 1.1:
        return "net_accumulation"
    if selling_declining:
        return "selling_fading"
    if ratio < 0.7:
        return "net_distribution"
    return "mixed"


# ── signal: pace change ───────────────────────────────────────────────────────

def _pace_change_signal(profile: dict[str, Any]) -> dict[str, Any]:
    closes = profile["closes"]
    if len(closes) < 6:
        return {"pace_change_score": 50.0, "missing": "insufficient_data"}

    ret_5d = _window_return(closes, 5)
    ret_10d = _window_return(closes, 10) if len(closes) >= 11 else None
    ret_3d = _window_return(closes, 3)
    ret_1d = _window_return(closes, 1)

    pace_improving: bool | None = (
        ret_5d > ret_10d
        if ret_5d is not None and ret_10d is not None
        else None
    )

    slope_5d = _slope(closes[-5:])
    slope_10d = _slope(closes[-10:]) if len(closes) >= 10 else None
    slope_inflection = (
        slope_5d is not None and slope_10d is not None
        and slope_5d > slope_10d
    )

    score = _pace_score(
        ret_5d=ret_5d,
        ret_10d=ret_10d,
        ret_3d=ret_3d,
        ret_1d=ret_1d,
        pace_improving=pace_improving,
        slope_inflection=slope_inflection,
    )
    return {
        "pace_change_score": score,
        "ret_1d": _r(ret_1d),
        "ret_3d": _r(ret_3d),
        "ret_5d": _r(ret_5d),
        "ret_10d": _r(ret_10d),
        "pace_improving": pace_improving,
        "slope_5d": _r(slope_5d),
        "slope_10d": _r(slope_10d),
        "slope_inflection": slope_inflection,
        "pace_classification": _pace_classification(score),
    }


def _pace_score(
    *,
    ret_5d: float | None,
    ret_10d: float | None,
    ret_3d: float | None,
    ret_1d: float | None,
    pace_improving: bool | None,
    slope_inflection: bool,
) -> float:
    score = 50.0
    if pace_improving is True:
        score += 15.0
    elif pace_improving is False:
        score -= 10.0
    if slope_inflection:
        score += 10.0
    if ret_3d is not None and ret_5d is not None and ret_3d > ret_5d:
        score += 8.0
    elif ret_3d is not None and ret_5d is not None and ret_3d < ret_5d:
        score -= 6.0
    if ret_1d is not None:
        if ret_1d > 0.01:
            score += 5.0
        elif ret_1d < -0.02:
            score -= 8.0
    return _clamp(round(score, 1))


def _pace_classification(score: float) -> str:
    if score >= 72:
        return "clear_inflection"
    if score >= 58:
        return "pace_slowing"
    if score >= 45:
        return "stabilizing"
    return "still_declining"


# ── risk ──────────────────────────────────────────────────────────────────────

def _recovery_risk_signal(
    symbol: str,
    repair: dict[str, Any],
    pace: dict[str, Any],
    volume_char: dict[str, Any],
    news: dict[str, Any],
) -> dict[str, Any]:
    reasons: list[str] = []
    risk_points = 0

    if pace["pace_change_score"] < 38:
        risk_points += 3
        reasons.append("active_decline_pace")
    if repair["repair_score"] < 35:
        risk_points += 2
        reasons.append("no_repair_signal")
    if volume_char.get("volume_classification") == "net_distribution":
        risk_points += 2
        reasons.append("net_distribution_volume")
    if volume_char.get("selling_volume_declining") is False and pace["pace_change_score"] < 45:
        risk_points += 1
        reasons.append("selling_volume_not_fading")

    # World model: bearish news without catalyst = elevated risk
    if news.get("false_bounce_risk_from_news"):
        risk_points += 2
        reasons.append("no_bullish_catalyst_news_still_bearish")
    if news.get("memory_stance") == "skeptical":
        risk_points += 1
        reasons.append("memory_skeptical_track_record")

    risk_level = "HIGH" if risk_points >= 3 else "MEDIUM" if risk_points >= 1 else "LOW"
    action = (
        "WAIT" if risk_level == "HIGH"
        else "REDUCE" if risk_level == "MEDIUM"
        else "ENTER"
    )
    return {
        "risk_level": risk_level,
        "recommended_action": action,
        "reasons": reasons or ["no_active_decline_flags"],
        "ticker": symbol,
    }


# ── composite score ───────────────────────────────────────────────────────────

def _weighted_score(
    *,
    weights: RecoveryEngineWeights,
    repair_score: float,
    volume_score: float,
    pace_score: float,
    news_score: float,
    has_world_model: bool,
) -> float:
    if has_world_model:
        value = (
            weights.repair_signal * repair_score
            + weights.volume_character * volume_score
            + weights.pace_change * pace_score
            + weights.news_recovery * news_score
        )
    else:
        # Redistribute news_recovery weight proportionally across the three OHLCV signals
        total_base = weights.repair_signal + weights.volume_character + weights.pace_change
        r = weights.repair_signal / total_base
        v = weights.volume_character / total_base
        p = weights.pace_change / total_base
        value = r * repair_score + v * volume_score + p * pace_score
    return _clamp(round(value, 1))


# ── recovery state machine ────────────────────────────────────────────────────

def _recovery_status(
    score: float,
    risk: dict[str, Any],
    repair: dict[str, Any],
    drawdown: dict[str, Any],
    pace: dict[str, Any],
    profile: dict[str, Any],
    news: dict[str, Any],
) -> str:
    if risk.get("risk_level") == "HIGH":
        return "NO_TRADE"

    # OVEREXTENDED: price is back near the 20D high — opportunity already moved
    drawdown_pct = drawdown.get("drawdown_from_20d_high_pct")
    if drawdown_pct is not None and abs(drawdown_pct) < 0.03:
        return "OVEREXTENDED_RECOVERY"

    # FALSE_BOUNCE: bounce present but internal structure is weak
    if _is_false_bounce(repair, pace, profile, news):
        return "FALSE_BOUNCE"

    # CONFIRMED_RECOVERY: multiple aligned signals including world model stage if available
    repair_ok = repair.get("repair_classification") in {"active_repair", "early_repair"}
    pace_ok = pace.get("pace_classification") in {"clear_inflection", "pace_slowing"}
    world_model_confirms = news.get("repair_stage_confirmed", False)

    if score >= 72 and repair_ok and (pace_ok or world_model_confirms):
        return "CONFIRMED_RECOVERY"

    if score >= 55:
        return "EARLY_RECOVERY"

    return "NO_TRADE"


def _is_false_bounce(
    repair: dict[str, Any],
    pace: dict[str, Any],
    profile: dict[str, Any],
    news: dict[str, Any],
) -> bool:
    """Detect a suspicious bounce likely to fail.

    OHLCV signals:
    - 1-day bounce with close in lower half of range
    - Volume spike on a 1-2 day bounce (selling-the-bounce pattern)
    - Pace not improving despite green day(s)

    World model signals (when available):
    - No bullish catalyst in recent events + news still bearish
    - Memory stance is skeptical
    """
    closes = profile["closes"]
    highs = profile["highs"]
    lows = profile["lows"]
    volumes = profile["volumes"]
    n = len(closes)
    if n < 6:
        return False

    consecutive_up = repair.get("consecutive_up_days", 0)
    if consecutive_up == 0:
        return False

    # Weak close on bounce days
    weak_close_count = 0
    for i in range(max(1, n - consecutive_up), n):
        h = highs[i] if i < len(highs) else None
        lo = lows[i] if i < len(lows) else None
        c = closes[i]
        if h is not None and lo is not None and h > lo and c is not None:
            if (c - lo) / (h - lo) < 0.40:
                weak_close_count += 1

    # Volume spike on short bounce
    avg_pre = _mean(volumes[max(0, n - 10):-consecutive_up]) if n > consecutive_up else None
    bounce_vols = volumes[n - consecutive_up:] if n >= consecutive_up else []
    avg_bounce = _mean(bounce_vols)
    short_bounce_vol_spike = (
        consecutive_up <= 2
        and avg_pre and avg_bounce
        and avg_bounce > avg_pre * 1.8
    )

    pace_not_improving = pace.get("pace_improving") is False

    # World model: no catalyst for the bounce
    news_false_bounce = news.get("false_bounce_risk_from_news", False)

    if consecutive_up == 1 and weak_close_count >= 1:
        return True
    if short_bounce_vol_spike:
        return True
    if consecutive_up <= 2 and weak_close_count >= consecutive_up and pace_not_improving:
        return True
    # News-only signal: if world model says no catalyst, even a 2-day bounce is suspicious
    if news_false_bounce and consecutive_up <= 2 and repair.get("repair_score", 50) < 60:
        return True
    return False


# ── explanation ───────────────────────────────────────────────────────────────

def _deterministic_explanation(
    *,
    symbol: str,
    score: float,
    status: str,
    drawdown: dict[str, Any],
    decline_class: dict[str, Any],
    repair: dict[str, Any],
    volume_char: dict[str, Any],
    news: dict[str, Any],
    risk: dict[str, Any],
) -> str:
    origin = decline_class.get("origin", "unknown")
    source = decline_class.get("source", "ohlcv_inferred")
    conf = decline_class.get("confidence", 0.0)
    parts = [
        f"{symbol} Recovery score {score:.1f} → {status}.",
        f"Decline: {origin} via {source} (confidence {conf:.0%}).",
        f"Drawdown: {drawdown.get('classification', 'unknown')} "
        f"({abs(drawdown.get('drawdown_from_20d_high_pct') or 0.0):.1%} from 20D high).",
        f"Repair: {repair.get('repair_classification', 'unknown')} "
        f"({repair.get('up_days_last5', 0)}U/{repair.get('down_days_last5', 0)}D last 5 days).",
        f"Volume: {volume_char.get('volume_classification', 'unknown')}.",
    ]
    if news.get("source") == "world_model":
        stage = news.get("world_model_stage") or "unknown"
        stance = news.get("memory_stance") or "no_memory"
        parts.append(f"World model: stage={stage}, memory={stance}.")
        if news.get("direction_shift_detected"):
            parts.append("News direction shift detected.")
    parts.append(f"Risk: {risk['risk_level']} → {risk['recommended_action']}.")
    if risk["reasons"] != ["no_active_decline_flags"]:
        parts.append(f"Flags: {', '.join(risk['reasons'][:3])}.")
    return " ".join(parts)


# ── helpers ───────────────────────────────────────────────────────────────────

def _ineligible_result(symbol: str, drawdown: dict[str, Any], *, reason: str) -> dict[str, Any]:
    return {
        "ticker": symbol,
        "score": 0.0,
        "status": "NO_TRADE",
        "eligible": False,
        "ineligible_reason": reason,
        "drawdown": drawdown,
        "explanation": (
            f"{symbol} ineligible: {reason}. "
            f"Drawdown {abs(drawdown.get('drawdown_from_20d_high_pct') or 0.0):.1%} "
            f"does not meet minimum threshold."
        ),
    }


def _empty_result(run_date: str, benchmark: str, weights: RecoveryEngineWeights) -> dict[str, Any]:
    return {
        "as_of": run_date,
        "benchmark": benchmark,
        "mode": "standalone_not_production_ranking",
        "version": "v2",
        "world_model_active": False,
        "validation_horizons": VALIDATION_HORIZONS,
        "validation_note": VALIDATION_NOTE,
        "weights": weights.__dict__,
        "count": 0,
        "candidates": [],
    }


def _unique_symbols(tickers: list[str]) -> list[str]:
    return list(dict.fromkeys(
        str(t).upper().strip() for t in tickers if str(t).strip()
    ))


def _window_return(closes: list[float], window: int) -> float | None:
    if len(closes) <= window:
        return None
    start = closes[-(window + 1)]
    end = closes[-1]
    return (end - start) / start if start else None


def _slope(values: list[float]) -> float | None:
    n = len(values)
    if n < 2:
        return None
    x_mean = (n - 1) / 2.0
    y_mean = sum(values) / n
    denom = sum((i - x_mean) ** 2 for i in range(n))
    if denom <= 0 or y_mean == 0:
        return None
    numer = sum((i - x_mean) * (v - y_mean) for i, v in enumerate(values))
    return numer / denom / y_mean


def _correlation(xs: list[float], ys: list[float]) -> float | None:
    n = min(len(xs), len(ys))
    if n < 3:
        return None
    xs, ys = xs[:n], ys[:n]
    xm = sum(xs) / n
    ym = sum(ys) / n
    num = sum((x - xm) * (y - ym) for x, y in zip(xs, ys))
    dx = sum((x - xm) ** 2 for x in xs) ** 0.5
    dy = sum((y - ym) ** 2 for y in ys) ** 0.5
    return num / (dx * dy) if dx * dy else None


def _mean(values: list[float]) -> float | None:
    usable = [v for v in values if v is not None]
    return sum(usable) / len(usable) if usable else None


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _f(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _r(value: Any, ndigits: int = 4) -> float | None:
    n = _f(value)
    return None if n is None else round(n, ndigits)
