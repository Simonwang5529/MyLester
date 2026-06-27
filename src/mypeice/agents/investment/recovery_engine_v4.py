"""Recovery Engine V4.

Goal: Detect when a decline has likely STOPPED.
      Do NOT predict returns. Do NOT build a score.

V4 rationale (from V2/V3 failure analysis 2026-06-10):
    V2 and V3 both built weighted composite scores. The CONFIRMED gate
    required high scores, but the high-score zone was consistently the
    WORST performer — by the time evidence was strong enough to confirm
    recovery, the move was already done. Both engines were selecting
    late entries, not early ones.

    Root cause: "confirmation" is a lagging signal. High repair/reclaim
    scores mean price has already recovered significantly.

    V4 shift: stop trying to confirm recovery. Instead, detect when
    selling pressure has exhausted. Enter at the SETUP, before the
    move, not after it.

Pipeline (sequential binary filters — no weighted sum):
    1. Damage Filter          eligibility: needs real damage to recover from
    2. Stop Falling Filter    5 OHLCV exhaustion signals (count 0-5)
    3. Decline Reason Filter  what caused it, does reason affect probability
    4. RS Recovery Filter     is ticker outperforming benchmark since trough

States:
    FALSE_BOUNCE            bounce with weak exhaustion evidence
    RECOVERY_SETUP          exhaustion evidence ≥ 2 signals; setup in place
    HIGH_QUALITY_RECOVERY   exhaustion evidence ≥ 3 signals + RS confirming
    OVEREXTENDED_RECOVERY   < 3% drawdown from 20D high (opportunity gone)
    NO_TRADE                insufficient evidence

Validation targets:
    FALSE_BOUNCE         3D continued decline rate > 60%
    RECOVERY_SETUP       3D up rate > 50%
    HIGH_QUALITY_RECOVERY 3D up rate > 55%
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

MINIMUM_DRAWDOWN_PCT: float = 0.05

VALIDATION_HORIZONS: list[str] = ["1D", "3D"]
VALIDATION_NOTE: str = (
    "Validate: FALSE_BOUNCE 3D continued-decline > 60%, "
    "RECOVERY_SETUP 3D up-rate > 50%, "
    "HIGH_QUALITY_RECOVERY 3D up-rate > 55%."
)

# Decline origin → how favorable for recovery
_ORIGIN_FAVORABILITY: dict[str, str] = {
    "panic":                  "favorable",
    "event_driven":           "favorable",
    "gradual_idiosyncratic":  "neutral",
    "earnings":               "neutral",
    "guidance":               "neutral",
    "sector":                 "neutral",
    "macro":                  "unfavorable",
    "regulatory":             "unfavorable",
    "unknown":                "neutral",
}

_EVENT_TYPE_TO_ORIGIN: dict[str, str] = {
    "earnings":            "earnings",
    "analyst_price_target": "guidance",
    "analyst_rating":       "guidance",
    "insider_trade":        "guidance",
    "product_launch":       "guidance",
    "valuation":            "guidance",
    "regulation":           "regulatory",
    "litigation":           "regulatory",
    "sec_filing":           "regulatory",
    "macro_rates":          "macro",
    "macro_inflation":      "macro",
    "macro_jobs":           "macro",
    "supply_chain":         "sector",
    "competition":          "sector",
    "short_pressure":       "panic",
}


# ── Public class ──────────────────────────────────────────────────────────────

class RecoveryEngineV4:
    """Sequential-filter recovery detector.

    No composite score. Outputs a state classification derived from
    counting binary exhaustion signals, not weighting continuous ones.
    """

    def __init__(
        self,
        price_service: Any,
        *,
        benchmark: str = "SPY",
        minimum_drawdown_pct: float = MINIMUM_DRAWDOWN_PCT,
        world_model_context_provider: Any | None = None,
    ) -> None:
        self.price_service = price_service
        self.benchmark     = benchmark.upper()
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
            return _empty_result(run_date, self.benchmark)

        profiles: dict[str, dict[str, Any]] = {}
        for symbol in [self.benchmark] + symbols:
            profiles[symbol] = self._load_profile(symbol, run_date)

        benchmark_profile = profiles[self.benchmark]
        wm_contexts = self._world_model_contexts(symbols, as_of=run_date)

        candidates = []
        for symbol in symbols:
            row = self._run_pipeline(
                symbol,
                profiles[symbol],
                benchmark_profile,
                wm_contexts.get(symbol, {}),
            )
            candidates.append(row)

        # Sort: HIGH_QUALITY first, then RECOVERY_SETUP, then FALSE_BOUNCE
        _priority = {
            "HIGH_QUALITY_RECOVERY": 0,
            "RECOVERY_SETUP":        1,
            "FALSE_BOUNCE":          2,
            "OVEREXTENDED_RECOVERY": 3,
            "NO_TRADE":              4,
        }
        candidates.sort(key=lambda r: (
            _priority.get(r["status"], 5),
            -r.get("stop_falling_signals", 0),
        ))

        return {
            "as_of":              run_date,
            "generated_at":       datetime.now(timezone.utc).isoformat(),
            "benchmark":          self.benchmark,
            "mode":               "standalone_not_production_ranking",
            "version":            "v4",
            "world_model_active": self.world_model_context_provider is not None,
            "validation_horizons": VALIDATION_HORIZONS,
            "validation_note":    VALIDATION_NOTE,
            "minimum_drawdown_pct": self.minimum_drawdown_pct,
            "count":              len(candidates),
            "candidates":         candidates,
        }

    def _run_pipeline(
        self,
        symbol: str,
        profile: dict[str, Any],
        benchmark_profile: dict[str, Any],
        wm_context: dict[str, Any],
    ) -> dict[str, Any]:
        # ── Layer 1: Damage Filter ───────────────────────────────────────────
        damage = _damage_filter(profile, benchmark_profile, self.minimum_drawdown_pct)
        if not damage["eligible"]:
            return _ineligible_result(symbol, damage)

        # ── Layer 2: Stop Falling Filter ─────────────────────────────────────
        stop_falling = _stop_falling_filter(profile)

        # ── Layer 3: Decline Reason Filter ───────────────────────────────────
        decline_reason = _decline_reason_filter(profile, benchmark_profile, wm_context)

        # ── Layer 4: RS Recovery Filter ──────────────────────────────────────
        rs = _rs_recovery_filter(profile, benchmark_profile)

        # ── State Classification ─────────────────────────────────────────────
        status = _classify_state(damage, stop_falling, decline_reason, rs, profile)

        return {
            "ticker":               symbol,
            "status":               status,
            "eligible":             True,
            "stop_falling_signals": stop_falling["signal_count"],
            "damage":               damage,
            "stop_falling":         stop_falling,
            "decline_reason":       decline_reason,
            "relative_strength":    rs,
            "explanation": _explain(
                symbol, status, damage, stop_falling, decline_reason, rs
            ),
        }

    def _load_profile(self, ticker: str, as_of: str) -> dict[str, Any]:
        from datetime import date, timedelta
        start = (date.fromisoformat(as_of) - timedelta(days=60)).isoformat()
        rows  = self.price_service.get_price_range(ticker, start, as_of)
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
    usable  = [r for r in rows if r.get("close") is not None]
    closes  = [c for c in [_f(r.get("close"))  for r in usable] if c is not None]
    highs   = [_f(r.get("high"))   for r in usable]
    lows    = [_f(r.get("low"))    for r in usable]
    volumes = [max(0.0, _f(r.get("volume")) or 0.0) for r in usable]
    return {
        "ticker":    ticker.upper(),
        "row_count": len(usable),
        "closes":    closes,
        "highs":     highs,
        "lows":      lows,
        "volumes":   volumes,
    }


# ── Layer 1: Damage Filter ────────────────────────────────────────────────────

def _damage_filter(
    profile: dict[str, Any],
    benchmark: dict[str, Any],
    minimum_drawdown_pct: float = MINIMUM_DRAWDOWN_PCT,
) -> dict[str, Any]:
    """Eligibility gate: requires meaningful drawdown from recent high.

    Returns eligible=False if drawdown < minimum.
    Sets is_overextended=True if price is already back near high (< 3%).
    """
    closes = profile["closes"]
    if len(closes) < 5:
        return {"eligible": False, "reason": "insufficient_data",
                "drawdown_pct": None, "is_overextended": False}

    recent_high = max(closes[-20:]) if len(closes) >= 20 else max(closes)
    current     = closes[-1]
    drawdown    = (current - recent_high) / recent_high if recent_high else None

    if drawdown is None:
        return {"eligible": False, "reason": "price_data_error",
                "drawdown_pct": None, "is_overextended": False}

    depth = abs(drawdown)
    if depth < minimum_drawdown_pct:
        return {
            "eligible":       False,
            "reason":         "insufficient_drawdown",
            "drawdown_pct":   _r(drawdown),
            "is_overextended": depth < 0.03,
            "drawdown_depth": "overextended",
            "recent_high_20d": _r(recent_high),
            "current_price":  _r(current),
        }

    bm_closes   = benchmark["closes"]
    bm_high     = max(bm_closes[-20:]) if len(bm_closes) >= 20 else (max(bm_closes) if bm_closes else None)
    bm_current  = bm_closes[-1] if bm_closes else None
    bm_drawdown = (bm_current - bm_high) / bm_high if bm_current and bm_high else None
    relative    = _r(drawdown - bm_drawdown) if bm_drawdown is not None else None

    return {
        "eligible":                True,
        "reason":                  None,
        "drawdown_pct":            _r(drawdown),
        "is_overextended":         depth < 0.03,
        "drawdown_depth":          _depth_class(depth),
        "recent_high_20d":         _r(recent_high),
        "current_price":           _r(current),
        "relative_drawdown_vs_bm": relative,
    }


def _depth_class(depth: float) -> str:
    if depth >= 0.25: return "severe"
    if depth >= 0.15: return "significant"
    if depth >= 0.08: return "moderate"
    return "minor"


# ── Layer 2: Stop Falling Filter ──────────────────────────────────────────────

def _stop_falling_filter(profile: dict[str, Any]) -> dict[str, Any]:
    """Count OHLCV signals that the decline has exhausted.

    Five binary signals:
      deceleration      recent daily returns less negative than prior period
      higher_lows_3d    last 3 daily lows are each higher than the prior
      volume_exhaustion volume on red days shrinking (sellers tiring)
      no_new_low_3d     price has not made a new 30D low in the last 3 days
      range_compression daily high-low range contracting (volatility falling)

    signal_count = sum of True signals (0-5).
    stop_falling_strength: none / weak / moderate / strong
    """
    closes  = profile["closes"]
    highs   = profile["highs"]
    lows    = profile["lows"]
    volumes = profile["volumes"]
    n       = len(closes)

    if n < 10:
        return {
            "signal_count": 0, "missing": "insufficient_data",
            "deceleration": False, "higher_lows_3d": False,
            "volume_exhaustion": False, "no_new_low_3d": False,
            "range_compression": False,
            "stop_falling_strength": "none",
        }

    # 1. Deceleration: avg daily return last 3D vs prior 7D
    daily_rets = [
        (closes[i] - closes[i - 1]) / closes[i - 1]
        for i in range(max(1, n - 11), n)
        if closes[i - 1]
    ]
    recent_avg = _mean(daily_rets[-3:])  if len(daily_rets) >= 3 else None
    prior_avg  = _mean(daily_rets[:-3])  if len(daily_rets) >  3 else None
    deceleration = (
        recent_avg is not None and prior_avg is not None
        and recent_avg > prior_avg
    )

    # 2. Higher lows (3 consecutive)
    ul = [lo for lo in lows if lo is not None]
    higher_lows_3d = (
        len(ul) >= 3
        and ul[-1] > ul[-2]
        and ul[-2] > ul[-3]
    )

    # 3. Volume exhaustion: avg volume on down days, recent vs prior
    down_vol_recent: list[float] = []
    down_vol_prior:  list[float] = []
    for i in range(max(1, n - 15), n):
        if i < len(volumes) and closes[i] < closes[i - 1]:
            if i >= n - 5:
                down_vol_recent.append(volumes[i])
            else:
                down_vol_prior.append(volumes[i])
    avg_dv_recent = _mean(down_vol_recent)
    avg_dv_prior  = _mean(down_vol_prior)
    volume_exhaustion = (
        avg_dv_recent is not None and avg_dv_prior is not None
        and avg_dv_recent < avg_dv_prior * 0.85
    )

    # 4. No new 30D low in last 3 days
    ul_full = [lo for lo in lows if lo is not None]
    if len(ul_full) >= 6:
        cur_3d_low  = min(ul_full[-3:])
        prior_lows  = ul_full[-min(33, len(ul_full)):-3]
        prior_low   = min(prior_lows) if prior_lows else None
        no_new_low_3d = prior_low is not None and cur_3d_low > prior_low
    else:
        no_new_low_3d = False

    # 5. Range compression: avg (high-low)/close shrinking
    uh  = [h for h in highs if h is not None]
    rng = min(len(uh), len(ul_full))
    ranges_recent: list[float] = []
    ranges_prior:  list[float] = []
    for i in range(max(0, rng - 8), rng):
        h  = uh[i]  if i < len(uh)       else None
        lo = ul_full[i] if i < len(ul_full) else None
        c  = closes[i]  if i < len(closes)  else None
        if h and lo and c and c > 0:
            r = (h - lo) / c
            if i >= rng - 3:
                ranges_recent.append(r)
            else:
                ranges_prior.append(r)
    avg_r_recent = _mean(ranges_recent)
    avg_r_prior  = _mean(ranges_prior)
    range_compression = (
        avg_r_recent is not None and avg_r_prior is not None
        and avg_r_recent < avg_r_prior
    )

    count = sum([deceleration, higher_lows_3d, volume_exhaustion,
                 no_new_low_3d, range_compression])

    return {
        "signal_count":         count,
        "stop_falling_strength": _strength(count),
        "deceleration":         deceleration,
        "higher_lows_3d":       higher_lows_3d,
        "volume_exhaustion":    volume_exhaustion,
        "no_new_low_3d":        no_new_low_3d,
        "range_compression":    range_compression,
    }


def _strength(n: int) -> str:
    if n >= 3: return "strong"
    if n >= 2: return "moderate"
    if n >= 1: return "weak"
    return "none"


# ── Layer 3: Decline Reason Filter ────────────────────────────────────────────

def _decline_reason_filter(
    profile: dict[str, Any],
    benchmark: dict[str, Any],
    wm_context: dict[str, Any],
) -> dict[str, Any]:
    """Classify what caused the decline and how favorable it is for recovery.

    favorability:
      favorable    panic / event-driven — typically overdone, fast snapback
      neutral      earnings / sector / idiosyncratic
      unfavorable  macro / regulatory — headwinds persist
    """
    if wm_context:
        result = _classify_from_events(wm_context)
        if result:
            result["favorability"] = _ORIGIN_FAVORABILITY.get(result["origin"], "neutral")
            return result

    result = _classify_from_ohlcv(profile, benchmark)
    result["favorability"] = _ORIGIN_FAVORABILITY.get(result["origin"], "neutral")
    return result


def _classify_from_events(wm_context: dict[str, Any]) -> dict[str, Any] | None:
    events  = wm_context.get("recent_events") or []
    bearish = [e for e in events if str(e.get("direction") or "").lower() == "bearish"]
    if not bearish:
        return None

    votes: dict[str, float] = {}
    evidence: list[str] = []
    for e in bearish[:10]:
        raw   = str(e.get("event_type") or "general_news")
        orig  = _EVENT_TYPE_TO_ORIGIN.get(raw, "unknown")
        tier  = str(e.get("materiality_tier") or "tier2").lower()
        conf  = str(e.get("confidence") or "medium").lower()
        w     = 2.0 if tier == "tier1" else 1.0
        w    *= 1.5 if conf == "high" else (0.5 if conf == "low" else 1.0)
        votes[orig] = votes.get(orig, 0.0) + w
        evidence.append(f"{raw}:{e.get('direction','')}")

    if not votes:
        return None

    top   = max(votes, key=lambda k: votes[k])
    total = sum(votes.values())
    return {
        "origin":     top,
        "confidence": round(votes[top] / total, 3) if total else 0.5,
        "source":     "world_model",
        "evidence":   evidence[:6],
    }


def _classify_from_ohlcv(
    profile: dict[str, Any],
    benchmark: dict[str, Any],
) -> dict[str, Any]:
    closes  = profile["closes"]
    volumes = profile["volumes"]
    bm      = benchmark["closes"]
    n       = len(closes)

    if n < 5:
        return {"origin": "unknown", "confidence": 0.0, "source": "ohlcv_inferred", "evidence": []}

    peak_idx = closes.index(max(closes))
    dec_cls  = closes[peak_idx:]
    dec_vols = volumes[peak_idx:] if len(volumes) >= peak_idx else []
    cands:   dict[str, float] = {}
    evidence: list[str] = []

    # Panic: fast large drop with volume spike
    if len(dec_cls) >= 2:
        tr_idx = dec_cls.index(min(dec_cls))
        p2t    = dec_cls[:tr_idx + 1]
        span   = len(p2t) - 1
        drop   = (p2t[-1] - p2t[0]) / p2t[0] if p2t[0] else 0.0
        fast   = span <= 7 and drop < -0.12
        pre_v  = _mean(volumes[:peak_idx]) if peak_idx > 0 else None
        dec_v  = _mean(dec_vols) if dec_vols else None
        spike  = pre_v and dec_v and dec_v > pre_v * 1.8
        if fast and spike:
            cands["panic"] = 0.8
            evidence.append(f"rapid_{abs(drop):.0%}_in_{span}d+volume_spike")
        elif fast:
            cands["panic"] = 0.5
            evidence.append(f"rapid_{abs(drop):.0%}_in_{span}d")

    # Event-driven: single gap-down ≥ 7%
    day_rets = [
        (closes[i] - closes[i - 1]) / closes[i - 1]
        for i in range(max(1, peak_idx), n) if closes[i - 1]
    ]
    bad_days = [r for r in day_rets if r < -0.07]
    if bad_days:
        sev = min(bad_days)
        cands["event_driven"] = 0.75 + min(0.20, abs(sev) - 0.07)
        evidence.append(f"gap_down_{sev:.1%}")

    # Macro: high correlation with benchmark during decline
    bm_dec = bm[peak_idx:] if len(bm) > peak_idx else bm[-len(dec_cls):]
    if len(dec_cls) >= 5 and len(bm_dec) >= 5:
        corr = _correlation(dec_cls, bm_dec[:len(dec_cls)])
        if corr is not None:
            if corr > 0.75:
                cands["macro"] = corr
                evidence.append(f"benchmark_corr_{corr:.2f}")
            elif corr > 0.45:
                cands["sector"] = corr
                evidence.append(f"sector_corr_{corr:.2f}")

    if not cands:
        cands["gradual_idiosyncratic"] = 0.5
        evidence.append("no_distinctive_pattern")

    origin = max(cands, key=lambda k: cands[k])
    return {
        "origin":     origin,
        "confidence": round(cands[origin], 3),
        "source":     "ohlcv_inferred",
        "evidence":   evidence,
    }


# ── Layer 4: RS Recovery Filter ───────────────────────────────────────────────

def _rs_recovery_filter(
    profile: dict[str, Any],
    benchmark: dict[str, Any],
) -> dict[str, Any]:
    """Is the ticker outperforming the benchmark since its trough?

    rs_positive = True when:
      rs_excess_since_trough > 2%   (ticker recovering more than market)
      OR outperform_days_5d >= 3    (majority of recent days beating market)
    """
    closes    = profile["closes"]
    bm_closes = benchmark["closes"]
    n, nb     = len(closes), len(bm_closes)

    if n < 6 or nb < 6:
        return {"rs_positive": False, "missing": "insufficient_data",
                "rs_excess_since_trough": None, "outperform_days_5d": 0,
                "ticker_return_since_trough": None, "bm_return_since_trough": None}

    bm = bm_closes[-n:] if nb >= n else bm_closes

    # RS since trough (last 30 days)
    lookback    = min(n, 30)
    tr_local    = closes[-lookback:].index(min(closes[-lookback:]))
    tr_idx      = n - lookback + tr_local
    bm_tr_idx   = max(0, len(bm) - n + tr_idx)

    ret_ticker  = _window_return_from(closes, tr_idx)
    ret_bm      = _window_return_from(bm, bm_tr_idx)
    rs_excess   = (ret_ticker - ret_bm) if ret_ticker is not None and ret_bm is not None else None

    # Days outperforming in last 5 days
    days = min(5, n - 1, len(bm) - 1)
    outperform = 0
    for i in range(-days, 0):
        if abs(i) >= n or abs(i - 1) >= n:
            continue
        if abs(i) >= len(bm) or abs(i - 1) >= len(bm):
            continue
        t_ret = (closes[i] - closes[i - 1]) / closes[i - 1]  if closes[i - 1]  else 0.0
        b_ret = (bm[i]     - bm[i - 1])     / bm[i - 1]      if bm[i - 1]      else 0.0
        if t_ret > b_ret:
            outperform += 1

    rs_positive = (
        (rs_excess is not None and rs_excess > 0.02)
        or outperform >= 3
    )

    return {
        "rs_positive":               rs_positive,
        "rs_excess_since_trough":    _r(rs_excess),
        "outperform_days_5d":        outperform,
        "ticker_return_since_trough": _r(ret_ticker),
        "bm_return_since_trough":    _r(ret_bm),
    }


# ── FALSE_BOUNCE detection ────────────────────────────────────────────────────

def _is_false_bounce(
    stop_falling: dict[str, Any],
    rs: dict[str, Any],
    profile: dict[str, Any],
) -> bool:
    """Bounce is present but stopping evidence is too weak to trust.

    Strong stopping evidence (≥ 3 signals) overrides false bounce — if the
    OHLCV exhaustion picture is clear, we trust it over the bounce pattern.

    Triggers:
      - 1-day bounce with weak close (< 40% of range)
      - Volume spike on 1-2 day bounce (distribution / selling-the-bounce)
      - Short bounce with multiple weak closes and < 2 stop-falling signals
    """
    closes  = profile["closes"]
    highs   = profile["highs"]
    lows    = profile["lows"]
    volumes = profile["volumes"]
    n       = len(closes)

    if n < 6:
        return False

    # Count consecutive up days from current bar
    consecutive_up = 0
    for i in range(n - 1, max(0, n - 8), -1):
        if closes[i] > closes[i - 1]:
            consecutive_up += 1
        else:
            break

    # No bounce to classify
    if consecutive_up == 0:
        return False

    # Strong stopping evidence: trust it, not a false bounce
    if stop_falling.get("signal_count", 0) >= 3:
        return False

    # Weak close: close in bottom 40% of day's range
    weak_closes = 0
    for i in range(max(1, n - consecutive_up), n):
        h  = highs[i]  if i < len(highs)  else None
        lo = lows[i]   if i < len(lows)   else None
        c  = closes[i]
        if h and lo and h > lo and c is not None:
            if (c - lo) / (h - lo) < 0.40:
                weak_closes += 1

    # Volume spike on short bounce (distribution)
    avg_pre    = _mean(volumes[max(0, n - 10):-consecutive_up]) if n > consecutive_up else None
    avg_bounce = _mean(volumes[n - consecutive_up:])            if n >= consecutive_up else None
    vol_spike  = (
        consecutive_up <= 2
        and avg_pre and avg_bounce
        and avg_bounce > avg_pre * 1.8
    )

    if consecutive_up == 1 and weak_closes >= 1:
        return True
    if vol_spike:
        return True
    if (consecutive_up <= 2
            and weak_closes >= consecutive_up
            and stop_falling.get("signal_count", 0) < 2):
        return True
    return False


# ── State Classification ──────────────────────────────────────────────────────

def _classify_state(
    damage: dict[str, Any],
    stop_falling: dict[str, Any],
    decline_reason: dict[str, Any],
    rs: dict[str, Any],
    profile: dict[str, Any],
) -> str:
    # Overextended: price already back near highs
    dd = damage.get("drawdown_pct")
    if dd is not None and abs(dd) < 0.03:
        return "OVEREXTENDED_RECOVERY"

    # FALSE_BOUNCE: attempted bounce but exhaustion not confirmed
    if _is_false_bounce(stop_falling, rs, profile):
        return "FALSE_BOUNCE"

    count      = stop_falling.get("signal_count", 0)
    rs_pos     = rs.get("rs_positive", False)
    favorable  = decline_reason.get("favorability") == "favorable"

    # HIGH_QUALITY: strong exhaustion evidence + RS confirming
    if count >= 3 and rs_pos:
        return "HIGH_QUALITY_RECOVERY"

    # RECOVERY_SETUP: sufficient exhaustion evidence
    if count >= 2:
        return "RECOVERY_SETUP"

    # Favorable decline reason lowers threshold slightly
    if count >= 1 and favorable:
        return "RECOVERY_SETUP"

    return "NO_TRADE"


# ── Explanation ───────────────────────────────────────────────────────────────

def _explain(
    symbol: str,
    status: str,
    damage: dict[str, Any],
    stop_falling: dict[str, Any],
    decline_reason: dict[str, Any],
    rs: dict[str, Any],
) -> str:
    dd  = damage.get("drawdown_pct")
    dd_s = f"{abs(dd):.1%}" if dd is not None else "?"
    sig  = stop_falling.get("signal_count", 0)
    str_ = stop_falling.get("stop_falling_strength", "none")
    orig = decline_reason.get("origin", "unknown")
    fav  = decline_reason.get("favorability", "neutral")
    rs_s = "RS+" if rs.get("rs_positive") else "RS-"

    active = [
        k for k in ("deceleration", "higher_lows_3d", "volume_exhaustion",
                     "no_new_low_3d", "range_compression")
        if stop_falling.get(k)
    ]
    signals_str = ", ".join(active) if active else "none"

    if status == "OVEREXTENDED_RECOVERY":
        return f"{symbol}: only {dd_s} from 20D high — opportunity passed."
    if status == "FALSE_BOUNCE":
        return f"{symbol}: bounce but exhaustion weak ({sig}/5 signals). {rs_s}. Not confirmed."
    if status == "HIGH_QUALITY_RECOVERY":
        return (
            f"{symbol}: decline stopped (dd={dd_s}, {sig}/5 signals: {signals_str}). "
            f"Decline origin={orig} ({fav}). {rs_s}. High quality setup."
        )
    if status == "RECOVERY_SETUP":
        return (
            f"{symbol}: setup forming (dd={dd_s}, {sig}/5 signals: {signals_str}, {str_}). "
            f"Origin={orig} ({fav}). {rs_s}."
        )
    return f"{symbol}: no trade (dd={dd_s}, {sig}/5 exhaustion signals)."


# ── Result helpers ────────────────────────────────────────────────────────────

def _ineligible_result(symbol: str, damage: dict[str, Any]) -> dict[str, Any]:
    dd = damage.get("drawdown_pct")
    return {
        "ticker":               symbol,
        "status":               "NO_TRADE",
        "eligible":             False,
        "stop_falling_signals": 0,
        "ineligible_reason":    damage.get("reason", "insufficient_drawdown"),
        "damage":               damage,
        "explanation": (
            f"{symbol} ineligible: {damage.get('reason')}. "
            f"Drawdown {abs(dd):.1%}." if dd is not None
            else f"{symbol} ineligible: {damage.get('reason')}."
        ),
    }


def _empty_result(run_date: str, benchmark: str) -> dict[str, Any]:
    return {
        "as_of":              run_date,
        "benchmark":          benchmark,
        "mode":               "standalone_not_production_ranking",
        "version":            "v4",
        "world_model_active": False,
        "validation_horizons": VALIDATION_HORIZONS,
        "validation_note":    VALIDATION_NOTE,
        "count":              0,
        "candidates":         [],
    }


# ── Utilities ─────────────────────────────────────────────────────────────────

def _unique_symbols(tickers: list[str]) -> list[str]:
    return list(dict.fromkeys(
        str(t).upper().strip() for t in tickers if str(t).strip()
    ))


def _window_return_from(closes: list[float], from_idx: int) -> float | None:
    if from_idx >= len(closes) - 1:
        return None
    start = closes[from_idx]
    end   = closes[-1]
    return (end - start) / start if start else None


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


def _f(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _r(value: Any, ndigits: int = 4) -> float | None:
    n = _f(value)
    return None if n is None else round(n, ndigits)
