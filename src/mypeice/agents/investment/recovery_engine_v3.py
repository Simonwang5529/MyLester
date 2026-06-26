"""Recovery Engine V3.

V2 → V3 change rationale (2026-06-10 feature attribution audit):
    repair_signal was the primary recovery mechanism in V2.
    The audit showed repair_signal is *inversely* predictive at high scores:
    repair_score 80-100 → 39% 3D up_rate vs repair_score 40-60 → 47.5%.
    The binary `repair_ok` gate (repair_score >= 60) selects for observations
    with the worst forward performance. V2 CONFIRMED_RECOVERY precision: 38.3%.

V3 design:
    Layer 1  Damage Assessment    — eligibility gate only (unchanged from V2)
    Layer 2  Reclaim Signal       — price reclaiming key structure (replaces repair_signal)
    Layer 3  Relative Strength    — primary signal: outperforming benchmark since trough
    Layer 4  Catalyst Validation  — world-model decline classification (adapted from V2)

States:
    FALSE_BOUNCE           weak bounce structure, selling-the-bounce detected
    POTENTIAL_RECOVERY     score 45-64, some signal present (monitoring)
    CONFIRMED_RECOVERY     score >= 65 AND reclaim_ok AND rs_positive
    OVEREXTENDED_RECOVERY  drawdown from 20D high < 3% (opportunity passed)

Validation targets:
    CONFIRMED_RECOVERY 3D precision > 60%
    FALSE_BOUNCE continued-decline precision > 60%

Do NOT modify V2 (recovery_engine.py). V2 is completed research.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

MINIMUM_DRAWDOWN_PCT: float = 0.05

VALIDATION_HORIZONS: list[str] = ["1D", "3D"]
VALIDATION_NOTE: str = (
    "Validate CONFIRMED_RECOVERY 3D precision > 60% and "
    "FALSE_BOUNCE continued-decline precision > 60%."
)

# ── Weight configuration ──────────────────────────────────────────────────────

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
class RecoveryEngineWeightsV3:
    """Drawdown is eligibility-only. catalyst_validation applies at full weight
    regardless of whether world model is available (defaults to neutral 50).
    """
    reclaim_signal:     float = 0.45
    relative_strength:  float = 0.40
    catalyst_validation: float = 0.15


# ── Public class ──────────────────────────────────────────────────────────────

class RecoveryEngineV3:
    """Recovery discovery layer — V3.

    Answers: has capital started returning to this name, or is the bounce fake?

    Same public interface as RecoveryEngineV2 (analyze_many).
    """

    def __init__(
        self,
        price_service: Any,
        *,
        benchmark: str = "SPY",
        weights: RecoveryEngineWeightsV3 | None = None,
        minimum_drawdown_pct: float = MINIMUM_DRAWDOWN_PCT,
        world_model_context_provider: Any | None = None,
    ) -> None:
        self.price_service = price_service
        self.benchmark = benchmark.upper()
        self.weights = weights or RecoveryEngineWeightsV3()
        self.minimum_drawdown_pct = minimum_drawdown_pct
        self.world_model_context_provider = world_model_context_provider

    def analyze_many(
        self,
        tickers: list[str],
        *,
        as_of: str | None = None,
    ) -> dict[str, Any]:
        symbols  = _unique_symbols(tickers)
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

        candidates.sort(key=lambda r: r["score"], reverse=True)
        return {
            "as_of":              run_date,
            "generated_at":       datetime.now(timezone.utc).isoformat(),
            "benchmark":          self.benchmark,
            "mode":               "standalone_not_production_ranking",
            "version":            "v3",
            "world_model_active": self.world_model_context_provider is not None,
            "validation_horizons": VALIDATION_HORIZONS,
            "validation_note":    VALIDATION_NOTE,
            "validation_gate": (
                "Do not merge into production ranking until CONFIRMED_RECOVERY 3D "
                "precision exceeds 60% in backtest."
            ),
            "weights":            self.weights.__dict__,
            "minimum_drawdown_pct": self.minimum_drawdown_pct,
            "count":              len(candidates),
            "candidates":         candidates,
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
        reclaim       = _reclaim_signal(profile)
        rs            = _relative_strength_signal(profile, benchmark_profile)
        catalyst      = _catalyst_validation_signal(wm_context)

        score  = _weighted_score(
            weights=self.weights,
            reclaim_score=reclaim["reclaim_score"],
            rs_score=rs["relative_strength_score"],
            catalyst_score=catalyst["catalyst_score"],
        )
        status = _recovery_status(score, reclaim, rs, drawdown, profile, catalyst)

        return {
            "ticker":  symbol,
            "score":   score,
            "status":  status,
            "eligible": True,
            "drawdown":            drawdown,
            "decline_classification": decline_class,
            "reclaim_signal":      reclaim,
            "relative_strength":   rs,
            "catalyst_validation": catalyst,
            "llm_explanation_input": {
                "reclaim_score":            reclaim["reclaim_score"],
                "relative_strength_score":  rs["relative_strength_score"],
                "catalyst_score":           catalyst["catalyst_score"],
                "decline_origin":           decline_class["origin"],
                "decline_source":           decline_class["source"],
                "drawdown_pct":             drawdown.get("drawdown_from_20d_high_pct"),
                "reclaim_classification":   reclaim.get("reclaim_classification"),
                "rs_classification":        rs.get("rs_classification"),
                "memory_stance":            catalyst.get("memory_stance"),
                "world_model_stage":        catalyst.get("world_model_stage"),
            },
            "explanation": _deterministic_explanation(
                symbol=symbol,
                score=score,
                status=status,
                drawdown=drawdown,
                reclaim=reclaim,
                rs=rs,
                catalyst=catalyst,
            ),
        }

    def _load_profile(self, ticker: str, as_of: str) -> dict[str, Any]:
        rows = self.price_service.get_price_range(ticker, _lookback_start(as_of, 60), as_of)
        return _build_profile(ticker, rows)

    def _world_model_contexts(
        self, symbols: list[str], *, as_of: str
    ) -> dict[str, dict[str, Any]]:
        if not self.world_model_context_provider:
            return {}
        out: dict[str, dict[str, Any]] = {}
        for symbol in symbols:
            try:
                ctx = self.world_model_context_provider.get_context(symbol, as_of=as_of)
                if ctx:
                    out[symbol] = ctx
            except Exception:
                pass
        return out


# ── Profile builder ───────────────────────────────────────────────────────────

def _build_profile(ticker: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    usable = [row for row in rows if row.get("close") is not None]
    closes  = [c for c in [_f(row.get("close"))  for row in usable] if c is not None]
    opens_  = [_f(row.get("open"))   for row in usable]
    highs   = [_f(row.get("high"))   for row in usable]
    lows    = [_f(row.get("low"))    for row in usable]
    volumes = [max(0.0, _f(row.get("volume")) or 0.0) for row in usable]
    return {
        "ticker":    ticker.upper(),
        "row_count": len(usable),
        "closes":    closes,
        "opens":     opens_,
        "highs":     highs,
        "lows":      lows,
        "volumes":   volumes,
    }


def _lookback_start(as_of: str, days: int = 60) -> str:
    from datetime import date, timedelta
    d = date.fromisoformat(as_of) - timedelta(days=days)
    return d.isoformat()


# ── Layer 1: Damage Assessment (eligibility) ──────────────────────────────────

def _drawdown_signal(
    profile: dict[str, Any],
    benchmark: dict[str, Any],
) -> dict[str, Any]:
    closes = profile["closes"]
    if len(closes) < 5:
        return {"drawdown_from_20d_high_pct": None, "missing": "insufficient_data"}

    recent_high_20 = max(closes[-20:]) if len(closes) >= 20 else max(closes)
    current        = closes[-1]
    drawdown_from_high = (current - recent_high_20) / recent_high_20 if recent_high_20 else None

    ma20 = _mean(closes[-20:]) if len(closes) >= 20 else _mean(closes)
    distance_from_ma20 = (current - ma20) / ma20 if ma20 else None

    bm_closes  = benchmark["closes"]
    bm_high_20 = max(bm_closes[-20:]) if len(bm_closes) >= 20 else (max(bm_closes) if bm_closes else None)
    bm_current = bm_closes[-1] if bm_closes else None
    bm_drawdown = (bm_current - bm_high_20) / bm_high_20 if bm_current and bm_high_20 else None
    relative_drawdown = (
        drawdown_from_high - bm_drawdown
        if drawdown_from_high is not None and bm_drawdown is not None
        else None
    )

    return {
        "drawdown_from_20d_high_pct":          _r(drawdown_from_high),
        "distance_from_ma20_pct":              _r(distance_from_ma20),
        "relative_drawdown_vs_benchmark_pct":  _r(relative_drawdown),
        "recent_high_20d":                     _r(recent_high_20),
        "current_price":                       _r(current),
        "classification":                      _drawdown_classification(drawdown_from_high),
    }


def _drawdown_classification(drawdown: float | None) -> str:
    if drawdown is None:
        return "unknown"
    d = abs(drawdown)
    if d >= 0.25:
        return "severe"
    if d >= 0.15:
        return "significant"
    if d >= 0.08:
        return "moderate"
    if d >= 0.05:
        return "minor"
    return "overextended"


# ── Decline origin (context only — not scored) ────────────────────────────────

def _decline_classification(
    profile: dict[str, Any],
    benchmark: dict[str, Any],
    wm_context: dict[str, Any],
) -> dict[str, Any]:
    if wm_context:
        result = _classify_from_events(wm_context)
        if result is not None:
            return result
    return _classify_from_ohlcv(profile, benchmark)


def _classify_from_events(wm_context: dict[str, Any]) -> dict[str, Any] | None:
    events: list[dict[str, Any]] = wm_context.get("recent_events") or []
    bearish = [e for e in events if str(e.get("direction") or "").lower() == "bearish"]
    if not bearish:
        return None

    origin_votes: dict[str, float] = {}
    evidence: list[str] = []
    for event in bearish[:10]:
        raw_type = str(event.get("event_type") or "general_news")
        origin   = _EVENT_TYPE_TO_ORIGIN.get(raw_type, "unknown")
        tier     = str(event.get("materiality_tier") or "tier2").lower()
        conf     = str(event.get("confidence") or "medium").lower()
        weight   = 1.0
        if tier == "tier1":
            weight = 2.0
        if conf == "high":
            weight *= 1.5
        elif conf == "low":
            weight *= 0.5
        origin_votes[origin] = origin_votes.get(origin, 0.0) + weight
        evidence.append(f"{raw_type}:{str(event.get('direction', ''))}")

    if not origin_votes:
        return None

    top_origin    = max(origin_votes, key=lambda k: origin_votes[k])
    total_weight  = sum(origin_votes.values())
    conf_score    = round(origin_votes[top_origin] / total_weight, 3) if total_weight else 0.5
    return {
        "origin":             top_origin,
        "confidence":         conf_score,
        "source":             "world_model",
        "evidence":           evidence[:6],
        "candidates":         {k: round(v / total_weight, 3) for k, v in origin_votes.items()},
        "bearish_event_count": len(bearish),
    }


def _classify_from_ohlcv(
    profile: dict[str, Any],
    benchmark: dict[str, Any],
) -> dict[str, Any]:
    closes  = profile["closes"]
    volumes = profile["volumes"]
    bm_closes = benchmark["closes"]

    if len(closes) < 5:
        return {"origin": "unknown", "confidence": 0.0, "source": "ohlcv_inferred",
                "evidence": ["insufficient_data"], "candidates": {}}

    n        = len(closes)
    peak_idx = closes.index(max(closes))
    decline_closes = closes[peak_idx:]
    decline_vols   = volumes[peak_idx:] if len(volumes) >= peak_idx else []
    evidence: list[str] = []
    candidates: dict[str, float] = {}

    if len(decline_closes) >= 2:
        trough_idx = decline_closes.index(min(decline_closes))
        peak_to_trough = decline_closes[: trough_idx + 1]
        span_days     = len(peak_to_trough) - 1
        total_decline = (
            (peak_to_trough[-1] - peak_to_trough[0]) / peak_to_trough[0]
            if peak_to_trough[0] else 0.0
        )
        fast_decline   = span_days <= 7 and total_decline < -0.12
        avg_pre_vol    = _mean(volumes[:peak_idx]) if peak_idx > 0 else None
        avg_decline_vol = _mean(decline_vols) if decline_vols else None
        vol_spike      = avg_pre_vol and avg_decline_vol and avg_decline_vol > avg_pre_vol * 1.8
        if fast_decline and vol_spike:
            candidates["panic"] = 0.8
            evidence.append(f"rapid_decline_{abs(total_decline):.0%}_in_{span_days}d_with_volume_spike")
        elif fast_decline:
            candidates["panic"] = 0.5
            evidence.append(f"rapid_decline_{abs(total_decline):.0%}_in_{span_days}d")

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
        "origin":     origin,
        "confidence": round(candidates[origin], 3),
        "source":     "ohlcv_inferred",
        "evidence":   evidence,
        "candidates": {k: round(v, 3) for k, v in candidates.items()},
    }


# ── Layer 2: Reclaim Signal ────────────────────────────────────────────────────

def _reclaim_signal(profile: dict[str, Any]) -> dict[str, Any]:
    """Price reclaiming key structure after a decline.

    Four components:
      MA Reclaim (0-40):   Is price crossing/holding above broken moving averages?
      Higher Lows (0-25):  Are recent daily lows forming a rising pattern?
      Gap Closure (0-20):  What fraction of the decline has been recovered?
                           Optimal zone = 10-30% (early reclaim, most upside left).
      Close Quality (0-15): Closing in the upper portion of the day's range?

    reclaim_ok gate: score >= 55
    """
    closes  = profile["closes"]
    highs   = profile["highs"]
    lows    = profile["lows"]
    n       = len(closes)

    if n < 10:
        return {"reclaim_score": 50.0, "missing": "insufficient_data",
                "reclaim_classification": "insufficient_data", "reclaim_ok": False}

    current = closes[-1]

    # ── MA Reclaim (0-40) ───────────────────────────────────────────────────
    ma20 = _mean(closes[-20:]) if n >= 20 else _mean(closes)
    ma50 = _mean(closes[-50:]) if n >= 50 else None

    # Days since price crossed back above ma20 (going from below to above)
    days_since_ma20_cross = None
    if ma20 is not None:
        was_below = False
        for i in range(max(0, n - 20), n):
            if closes[i] < ma20 and not was_below:
                was_below = True
            if was_below and closes[i] > ma20:
                days_since_ma20_cross = n - 1 - i
                was_below = False

    above_ma20 = ma20 is not None and current > ma20
    above_ma50 = ma50 is not None and current > ma50
    fresh_cross = days_since_ma20_cross is not None and days_since_ma20_cross <= 3
    near_ma20   = (
        ma20 is not None and not above_ma20
        and abs(current - ma20) / ma20 < 0.02
    )

    if above_ma50:
        ma_score = 40
    elif fresh_cross:
        ma_score = 35
    elif above_ma20:
        ma_score = 25
    elif near_ma20:
        ma_score = 10
    else:
        ma_score = 0

    # ── Higher Lows (0-25) ──────────────────────────────────────────────────
    usable_lows = [lo for lo in lows if lo is not None]
    higher_lows_count = 0
    if len(usable_lows) >= 4:
        for i in range(len(usable_lows) - 3, len(usable_lows)):
            if usable_lows[i] > usable_lows[i - 1]:
                higher_lows_count += 1

    if higher_lows_count >= 3:
        hl_score = 25
    elif higher_lows_count == 2:
        hl_score = 15
    elif higher_lows_count == 1:
        hl_score = 8
    else:
        hl_score = 0

    # ── Gap Closure Rate (0-20) ─────────────────────────────────────────────
    lookback_high = max(closes[-20:]) if n >= 20 else max(closes)
    trough        = min(closes[-30:]) if n >= 30 else min(closes)
    gap_total     = lookback_high - trough
    gap_closure   = (current - trough) / gap_total if gap_total > 0 else 0.5
    gap_closure   = max(0.0, min(1.0, gap_closure))

    if 0.10 <= gap_closure <= 0.30:
        gc_score = 20   # sweet spot — early reclaim, most upside remains
    elif 0.30 < gap_closure <= 0.50:
        gc_score = 15
    elif 0.50 < gap_closure <= 0.70:
        gc_score = 8
    elif gap_closure > 0.70:
        gc_score = 3    # extended, most of the move is done
    else:
        gc_score = 10   # < 10%: too early, barely started

    # ── Close Quality (0-15) ────────────────────────────────────────────────
    usable_highs = [h for h in highs if h is not None]
    usable_lows2 = [lo for lo in lows if lo is not None]
    close_positions = []
    for i in range(-3, 0):
        if abs(i) <= len(usable_highs) and abs(i) <= len(usable_lows2) and abs(i) <= n:
            h  = usable_highs[i]
            lo = usable_lows2[i]
            c  = closes[i]
            if h and lo and h > lo and c is not None:
                close_positions.append((c - lo) / (h - lo))

    avg_close_quality = _mean(close_positions) if close_positions else 0.5
    if avg_close_quality is None:
        avg_close_quality = 0.5

    if avg_close_quality >= 0.65:
        cq_score = 15
    elif avg_close_quality >= 0.45:
        cq_score = 10
    elif avg_close_quality >= 0.30:
        cq_score = 5
    else:
        cq_score = 0

    total = ma_score + hl_score + gc_score + cq_score

    return {
        "reclaim_score":          float(total),
        "reclaim_classification": _reclaim_classification(total),
        "reclaim_ok":             total >= 55,
        "ma_reclaim_score":       ma_score,
        "higher_lows_score":      hl_score,
        "gap_closure_score":      gc_score,
        "close_quality_score":    cq_score,
        "above_ma20":             above_ma20,
        "above_ma50":             above_ma50,
        "fresh_ma20_cross":       fresh_cross,
        "higher_lows_count":      higher_lows_count,
        "gap_closure_pct":        _r(gap_closure),
        "avg_close_quality":      _r(avg_close_quality),
    }


def _reclaim_classification(score: float) -> str:
    if score >= 70:
        return "structure_reclaimed"
    if score >= 55:
        return "reclaiming"
    if score >= 40:
        return "testing_structure"
    return "below_structure"


# ── Layer 3: Relative Strength Recovery ───────────────────────────────────────

def _relative_strength_signal(
    profile: dict[str, Any],
    benchmark: dict[str, Any],
) -> dict[str, Any]:
    """Primary recovery signal: is this name outperforming the benchmark since the trough?

    Three components:
      RS Since Trough (0-45): excess return vs benchmark from the recent low
      RS Trend 5-day (0-35):  is the RS ratio improving over 5 days?
      RS Consistency (0-20):  how many of the last 5 days beat the benchmark daily?

    rs_positive gate: score >= 55
    """
    closes    = profile["closes"]
    bm_closes = benchmark["closes"]
    n         = len(closes)
    nb        = len(bm_closes)

    if n < 6 or nb < 6:
        return {"relative_strength_score": 50.0, "missing": "insufficient_data",
                "rs_classification": "insufficient_data", "rs_positive": False}

    # Align benchmark to ticker length
    bm_aligned = bm_closes[-n:] if nb >= n else bm_closes

    # ── RS Since Trough (0-45) ──────────────────────────────────────────────
    lookback = min(n, 30)
    trough_idx_local = closes[-lookback:].index(min(closes[-lookback:]))
    trough_idx       = n - lookback + trough_idx_local

    ticker_return_since_trough  = _window_return_from(closes, trough_idx)
    bm_return_since_trough      = _window_return_from(bm_aligned, max(0, len(bm_aligned) - n + trough_idx))

    if ticker_return_since_trough is not None and bm_return_since_trough is not None:
        rs_excess = ticker_return_since_trough - bm_return_since_trough
    else:
        rs_excess = None

    if rs_excess is None:
        rs_trough_score = 25  # neutral
    elif rs_excess > 0.05:
        rs_trough_score = 45
    elif rs_excess > 0.02:
        rs_trough_score = 35
    elif rs_excess >= 0.0:
        rs_trough_score = 25
    elif rs_excess >= -0.02:
        rs_trough_score = 10
    else:
        rs_trough_score = 0

    # ── RS Trend 5-day (0-35) ──────────────────────────────────────────────
    days_available = min(n, len(bm_aligned), 7)
    rs_ratios: list[float] = []
    for i in range(-days_available, 0):
        c = closes[i]
        b = bm_aligned[i] if abs(i) <= len(bm_aligned) else None
        if c and b:
            rs_ratios.append(c / b)

    rs_trend_slope = _slope(rs_ratios) if len(rs_ratios) >= 3 else None
    if rs_trend_slope is None:
        rs_trend_score = 17  # neutral
    elif rs_trend_slope > 0.003:
        rs_trend_score = 35
    elif rs_trend_slope > 0:
        rs_trend_score = 25
    elif rs_trend_slope >= -0.002:
        rs_trend_score = 12
    else:
        rs_trend_score = 0

    # ── RS Consistency (0-20) ──────────────────────────────────────────────
    days_to_check  = min(5, n - 1, len(bm_aligned) - 1)
    outperform_days = 0
    for i in range(-days_to_check, 0):
        if abs(i) >= n or abs(i - 1) >= n:
            continue
        if abs(i) >= len(bm_aligned) or abs(i - 1) >= len(bm_aligned):
            continue
        ticker_day = (closes[i] - closes[i - 1]) / closes[i - 1] if closes[i - 1] else 0.0
        bm_day     = (bm_aligned[i] - bm_aligned[i - 1]) / bm_aligned[i - 1] if bm_aligned[i - 1] else 0.0
        if ticker_day > bm_day:
            outperform_days += 1

    if outperform_days >= 4:
        rs_consistency_score = 20
    elif outperform_days == 3:
        rs_consistency_score = 15
    elif outperform_days == 2:
        rs_consistency_score = 8
    else:
        rs_consistency_score = 0

    total = rs_trough_score + rs_trend_score + rs_consistency_score

    return {
        "relative_strength_score":  float(total),
        "rs_classification":        _rs_classification(total),
        "rs_positive":              total >= 55,
        "rs_trough_score":          rs_trough_score,
        "rs_trend_score":           rs_trend_score,
        "rs_consistency_score":     rs_consistency_score,
        "rs_excess_since_trough":   _r(rs_excess),
        "ticker_return_since_trough": _r(ticker_return_since_trough),
        "bm_return_since_trough":   _r(bm_return_since_trough),
        "rs_trend_slope":           _r(rs_trend_slope),
        "outperform_days_5d":       outperform_days,
    }


def _rs_classification(score: float) -> str:
    if score >= 70:
        return "strong_rs_recovery"
    if score >= 55:
        return "positive_rs"
    if score >= 40:
        return "neutral_rs"
    return "negative_rs"


# ── Layer 4: Catalyst Validation ──────────────────────────────────────────────

def _catalyst_validation_signal(wm_context: dict[str, Any]) -> dict[str, Any]:
    """World-model catalyst layer.

    Measures whether the decline catalyst has resolved or is resolving.
    Defaults to neutral (50) when no world model is available.
    This layer is a bonus signal, not the primary recovery proof.
    """
    if not wm_context:
        return _neutral_catalyst_signal()

    events: list[dict[str, Any]] = wm_context.get("recent_events") or []
    memory: dict[str, Any]       = wm_context.get("memory_signal") or {}
    observations: list[dict[str, Any]] = wm_context.get("recent_observations") or []

    bullish_events = [e for e in events if str(e.get("direction") or "").lower() == "bullish"]
    bearish_events = [e for e in events if str(e.get("direction") or "").lower() == "bearish"]

    latest_direction = str((events[0].get("direction") or "") if events else "").lower()
    direction_shift  = bool(
        bearish_events and bullish_events and events
        and str(events[0].get("direction") or "").lower() == "bullish"
    )

    latest_bullish_catalyst = (
        str(bullish_events[0].get("event_type") or "") if bullish_events else None
    )

    world_model_stage    = _extract_world_model_stage(observations)
    repair_stage_confirmed = world_model_stage == "repair"

    memory_stance = str(memory.get("stance") or "no_memory")

    false_bounce_risk_from_catalyst = (
        len(bearish_events) > len(bullish_events)
        and not direction_shift
        and memory_stance in {"skeptical", "no_memory"}
    )

    score = _catalyst_score(
        bullish_count=len(bullish_events),
        bearish_count=len(bearish_events),
        direction_shift=direction_shift,
        repair_stage_confirmed=repair_stage_confirmed,
        memory_stance=memory_stance,
        false_bounce_risk=false_bounce_risk_from_catalyst,
    )

    return {
        "catalyst_score":                   score,
        "direction_shift_detected":         direction_shift,
        "latest_event_direction":           latest_direction or None,
        "bullish_event_count":              len(bullish_events),
        "bearish_event_count":              len(bearish_events),
        "latest_bullish_catalyst":          latest_bullish_catalyst,
        "world_model_stage":                world_model_stage,
        "repair_stage_confirmed":           repair_stage_confirmed,
        "memory_stance":                    memory_stance,
        "false_bounce_risk_from_catalyst":  false_bounce_risk_from_catalyst,
        "source":                           "world_model",
    }


def _catalyst_score(
    *,
    bullish_count: int,
    bearish_count: int,
    direction_shift: bool,
    repair_stage_confirmed: bool,
    memory_stance: str,
    false_bounce_risk: bool,
) -> float:
    score = 50.0
    if direction_shift:
        score += 18.0
    if repair_stage_confirmed:
        score += 20.0
    total = bullish_count + bearish_count
    if total > 0:
        score += ((bullish_count - bearish_count) / total) * 15.0
    if memory_stance == "use_outcome_history":
        score += 8.0
    elif memory_stance == "use_recent_events":
        score += 4.0
    elif memory_stance == "skeptical":
        score -= 12.0
    if false_bounce_risk:
        score -= 15.0
    return _clamp(round(score, 1))


def _neutral_catalyst_signal() -> dict[str, Any]:
    return {
        "catalyst_score":                   50.0,
        "direction_shift_detected":         False,
        "latest_event_direction":           None,
        "bullish_event_count":              0,
        "bearish_event_count":              0,
        "latest_bullish_catalyst":          None,
        "world_model_stage":                None,
        "repair_stage_confirmed":           False,
        "memory_stance":                    "no_memory",
        "false_bounce_risk_from_catalyst":  False,
        "source":                           "ohlcv_only",
    }


def _extract_world_model_stage(observations: list[dict[str, Any]]) -> str | None:
    for obs in observations:
        stage = str(obs.get("stage") or "").lower()
        if stage in {"repair", "recovery", "decline", "peak"}:
            return stage
    return None


# ── Weighted score ────────────────────────────────────────────────────────────

def _weighted_score(
    *,
    weights: RecoveryEngineWeightsV3,
    reclaim_score: float,
    rs_score: float,
    catalyst_score: float,
) -> float:
    value = (
        weights.reclaim_signal    * reclaim_score
        + weights.relative_strength * rs_score
        + weights.catalyst_validation * catalyst_score
    )
    return _clamp(round(value, 1))


# ── FALSE_BOUNCE detection (preserved from V2, updated for V3 signals) ────────

def _is_false_bounce(
    profile: dict[str, Any],
    rs: dict[str, Any],
    catalyst: dict[str, Any],
) -> bool:
    """Detect a suspicious bounce likely to fail.

    Core OHLCV checks preserved from V2:
      - 1-day bounce with close in lower half of day's range
      - Volume spike on a 1-2 day bounce (distribution / selling-the-bounce)
      - Short bounce with multiple weak closes and price not outperforming

    V3 change: replaces repair_score check with RS check (rs_score < 35).
    """
    closes  = profile["closes"]
    highs   = profile["highs"]
    lows    = profile["lows"]
    volumes = profile["volumes"]
    n       = len(closes)
    if n < 6:
        return False

    # Count consecutive green days from the current bar
    consecutive_up = 0
    for i in range(n - 1, max(0, n - 8), -1):
        if closes[i] > closes[i - 1]:
            consecutive_up += 1
        else:
            break

    if consecutive_up == 0:
        return False

    # Weak close on bounce days: close in bottom 40% of day's range
    weak_close_count = 0
    for i in range(max(1, n - consecutive_up), n):
        h  = highs[i]  if i < len(highs)  else None
        lo = lows[i]   if i < len(lows)   else None
        c  = closes[i]
        if h is not None and lo is not None and h > lo and c is not None:
            if (c - lo) / (h - lo) < 0.40:
                weak_close_count += 1

    # Volume spike on a short bounce (selling into the bounce)
    avg_pre    = _mean(volumes[max(0, n - 10):-consecutive_up]) if n > consecutive_up else None
    bounce_vols = volumes[n - consecutive_up:] if n >= consecutive_up else []
    avg_bounce = _mean(bounce_vols)
    short_bounce_vol_spike = (
        consecutive_up <= 2
        and avg_pre and avg_bounce
        and avg_bounce > avg_pre * 1.8
    )

    # RS signal: bouncing less than the market
    rs_negative = rs.get("relative_strength_score", 50) < 35

    # Catalyst / world model: no recovery catalyst present
    news_false_bounce = catalyst.get("false_bounce_risk_from_catalyst", False)

    if consecutive_up == 1 and weak_close_count >= 1:
        return True
    if short_bounce_vol_spike:
        return True
    if consecutive_up <= 2 and weak_close_count >= consecutive_up and rs_negative:
        return True
    if news_false_bounce and consecutive_up <= 2 and rs_negative:
        return True
    return False


# ── State machine ─────────────────────────────────────────────────────────────

def _recovery_status(
    score: float,
    reclaim: dict[str, Any],
    rs: dict[str, Any],
    drawdown: dict[str, Any],
    profile: dict[str, Any],
    catalyst: dict[str, Any],
) -> str:
    # OVEREXTENDED: price is back near the 20D high — opportunity passed
    drawdown_pct = drawdown.get("drawdown_from_20d_high_pct")
    if drawdown_pct is not None and abs(drawdown_pct) < 0.03:
        return "OVEREXTENDED_RECOVERY"

    # FALSE_BOUNCE: weak bounce structure
    if _is_false_bounce(profile, rs, catalyst):
        return "FALSE_BOUNCE"

    # CONFIRMED: both primary signals aligned
    reclaim_ok  = reclaim.get("reclaim_ok", False)
    rs_positive = rs.get("rs_positive", False)
    if score >= 65 and reclaim_ok and rs_positive:
        return "CONFIRMED_RECOVERY"

    # POTENTIAL: early signal, monitoring phase
    if score >= 45:
        return "POTENTIAL_RECOVERY"

    return "NO_TRADE"


# ── Explanation ───────────────────────────────────────────────────────────────

def _deterministic_explanation(
    *,
    symbol: str,
    score: float,
    status: str,
    drawdown: dict[str, Any],
    reclaim: dict[str, Any],
    rs: dict[str, Any],
    catalyst: dict[str, Any],
) -> str:
    dd  = drawdown.get("drawdown_from_20d_high_pct")
    dd_str = f"{abs(dd):.1%}" if dd is not None else "unknown"

    reclaim_cls = reclaim.get("reclaim_classification", "unknown")
    rs_cls      = rs.get("rs_classification", "unknown")
    rs_excess   = rs.get("rs_excess_since_trough")
    rs_str      = f"{rs_excess:+.1%} vs benchmark" if rs_excess is not None else "unknown vs benchmark"

    if status == "OVEREXTENDED_RECOVERY":
        return (
            f"{symbol}: drawdown only {dd_str} — price near 20D high. "
            "Recovery opportunity has passed."
        )
    if status == "FALSE_BOUNCE":
        return (
            f"{symbol}: bounce structure is weak (score={score:.0f}). "
            f"RS={rs_cls}, reclaim={reclaim_cls}. "
            "Likely a false bounce — no entry."
        )
    if status == "CONFIRMED_RECOVERY":
        return (
            f"{symbol}: recovery confirmed (score={score:.0f}). "
            f"Drawdown={dd_str}, reclaim={reclaim_cls}, RS={rs_cls} ({rs_str}). "
            f"Catalyst: {catalyst.get('memory_stance', 'no_memory')}."
        )
    if status == "POTENTIAL_RECOVERY":
        return (
            f"{symbol}: potential recovery (score={score:.0f}). "
            f"Drawdown={dd_str}, reclaim={reclaim_cls}, RS={rs_cls}. "
            "Monitoring — not confirmed."
        )
    return f"{symbol}: no trade signal (score={score:.0f})."


# ── Ineligible / empty result helpers ────────────────────────────────────────

def _ineligible_result(
    symbol: str, drawdown: dict[str, Any], *, reason: str
) -> dict[str, Any]:
    return {
        "ticker":           symbol,
        "score":            0.0,
        "status":           "NO_TRADE",
        "eligible":         False,
        "ineligible_reason": reason,
        "drawdown":         drawdown,
        "explanation": (
            f"{symbol} ineligible: {reason}. "
            f"Drawdown {abs(drawdown.get('drawdown_from_20d_high_pct') or 0.0):.1%} "
            "does not meet minimum threshold."
        ),
    }


def _empty_result(
    run_date: str, benchmark: str, weights: RecoveryEngineWeightsV3
) -> dict[str, Any]:
    return {
        "as_of":              run_date,
        "benchmark":          benchmark,
        "mode":               "standalone_not_production_ranking",
        "version":            "v3",
        "world_model_active": False,
        "validation_horizons": VALIDATION_HORIZONS,
        "validation_note":    VALIDATION_NOTE,
        "weights":            weights.__dict__,
        "count":              0,
        "candidates":         [],
    }


# ── Utilities (shared with V2) ────────────────────────────────────────────────

def _unique_symbols(tickers: list[str]) -> list[str]:
    return list(dict.fromkeys(
        str(t).upper().strip() for t in tickers if str(t).strip()
    ))


def _window_return(closes: list[float], window: int) -> float | None:
    if len(closes) <= window:
        return None
    start = closes[-(window + 1)]
    end   = closes[-1]
    return (end - start) / start if start else None


def _window_return_from(closes: list[float], from_idx: int) -> float | None:
    if from_idx >= len(closes) - 1:
        return None
    start = closes[from_idx]
    end   = closes[-1]
    return (end - start) / start if start else None


def _slope(values: list[float]) -> float | None:
    n = len(values)
    if n < 2:
        return None
    x_mean = (n - 1) / 2.0
    y_mean = sum(values) / n
    denom  = sum((i - x_mean) ** 2 for i in range(n))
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
    dx  = sum((x - xm) ** 2 for x in xs) ** 0.5
    dy  = sum((y - ym) ** 2 for y in ys) ** 0.5
    return num / (dx * dy) if dx * dy else None


def _mean(values: list) -> float | None:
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
