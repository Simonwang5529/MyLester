"""Alpha Radar™ — 5-factor scoring engine for explosive stock candidates.

Scans a universe of mid/small-cap tickers (500M–30B market cap), scores each
by momentum, volume spike, news sentiment, institutional flow, and earnings
surprise, then enriches the top-5 with LLM catalyst analysis (Anthropic first,
OpenAI fallback).
"""
from __future__ import annotations

import math
import os
import time
from collections.abc import Callable
from typing import Any

from mypeice.agents.investment.entry_state_machine import EntryStateInputs, evaluate_entry_state
from mypeice.agents.investment.ticker_validator import TickerValidator

_OPENAI_MODEL = os.getenv("OPENAI_BACKGROUND_MODEL", "gpt-4.1-mini")
_SCAN_CACHE_TTL = 60
_DISCOVERY_ROTATION_SECONDS = 900
_DISCOVERY_SLICE_SIZE = 24
_MAX_LIVE_ENRICH_TICKERS = 24

# Core scanning universe — familiar high-signal names that should always be checked.
DEFAULT_UNIVERSE: list[str] = [
    "ASTS", "CRDO", "ALAB", "AOSL", "RKLB", "LUNR", "ACMR",
    "MARA", "RIOT", "CLSK", "COIN", "HOOD", "SOFI",
    "AXON", "SMAR", "PCVX", "SEER", "BEAM", "EDIT", "CRSP",
    "NVTS", "AEHR", "SWKS", "MCHP", "ALGM", "AMBA", "FORM",
    "URGN", "INVA", "PRGO", "SUPN", "ASRT",
    "CELH", "SKIN", "ELF", "HIMS", "NVAX",
    "IONQ", "QUBT", "RGTI", "QMCO",
    "SMCI", "ANET", "NTAP", "DDOG", "GTLB",
]

# Rotating discovery pool. The desk samples a slice each cycle so it can surface
# new intraday setups without turning every refresh into a huge market scan.
DISCOVERY_UNIVERSE: list[str] = [
    "APP", "PLTR", "SOUN", "BBAI", "AI", "PATH", "UPST", "RBRK",
    "ARM", "MRVL", "MPWR", "LSCC", "TER", "ONTO", "VECO", "WOLF",
    "IREN", "WULF", "CIFR", "HUT", "BTDR", "HIVE", "CORZ", "MSTR",
    "ACHR", "JOBY", "KTOS", "AVAV", "HWM", "TDG", "TXT", "BWXT",
    "OKLO", "SMR", "CEG", "VST", "ETN", "PWR", "VRT", "BE",
    "QSI", "RXRX", "SDGR", "NTLA", "VERV", "BEAM", "TWST", "DNA",
    "DUOL", "TOST", "CAVA", "SGN", "SHAK", "BROS", "CHWY", "WING",
    "FSLR", "ENPH", "ARRY", "RUN", "NXT", "STEM", "FLNC", "EOSE",
    "TMDX", "INMD", "NUVL", "ACLX", "VKTX", "SAVA", "GERN", "ARWR",
]


def build_intraday_universe(
    watchlist: list[str] | None = None,
    *,
    now: float | None = None,
) -> list[str]:
    timestamp = time.time() if now is None else now
    bucket = int(timestamp // _DISCOVERY_ROTATION_SECONDS)
    pool = _unique_tickers(DISCOVERY_UNIVERSE)
    if pool:
        start = (bucket * _DISCOVERY_SLICE_SIZE) % len(pool)
        rotated = pool[start:] + pool[:start]
        discovery = rotated[:_DISCOVERY_SLICE_SIZE]
    else:
        discovery = []
    return _unique_tickers([*DEFAULT_UNIVERSE, *discovery, *(watchlist or [])])


def _unique_tickers(tickers: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for ticker in tickers:
        normalized = str(ticker or "").upper().strip()
        if normalized and normalized not in seen:
            seen.add(normalized)
            result.append(normalized)
    return result


def _rank_live_quote_tickers(
    tickers: list[str],
    live_quotes: dict[str, dict[str, Any]],
) -> list[str]:
    def score(ticker: str) -> tuple[float, float, float]:
        quote = live_quotes.get(ticker.upper()) or {}
        change = _live_float(quote, "change_pct") or 0.0
        volume = _live_float(quote, "volume") or 0.0
        return (
            max(change, 0.0),
            volume,
            abs(change),
        )

    return sorted(
        [ticker for ticker in tickers if ticker.upper() in live_quotes],
        key=score,
        reverse=True,
    )


def _score_components(
    momentum: float,
    volume_spike: float,
    news_sentiment: float,
    institutional_flow: float,
    earnings_surprise: float,
) -> dict[str, Any]:
    total = min(
        100.0,
        momentum + volume_spike + news_sentiment + institutional_flow + earnings_surprise,
    )
    return {
        "momentum": round(momentum, 1),
        "volume_spike": round(volume_spike, 1),
        "news_sentiment": round(news_sentiment, 1),
        "institutional_flow": round(institutional_flow, 1),
        "earnings_surprise": round(earnings_surprise, 1),
        "total": round(total, 1),
    }


def _entry_quality_score(
    *,
    momentum_1m_pct: float,
    volume_ratio: float,
    current_price: float,
    week52_high: float,
) -> dict[str, Any]:
    high_ratio = current_price / week52_high if week52_high > 0 else 0.0
    trend_score = _band_score(
        momentum_1m_pct,
        floor=3.0,
        sweet_low=8.0,
        sweet_high=22.0,
        ceiling=38.0,
    )
    breakout_score = _band_score(
        high_ratio,
        floor=0.72,
        sweet_low=0.84,
        sweet_high=0.96,
        ceiling=1.01,
    )
    volume_score = min(1.0, max(0.0, (volume_ratio - 1.0) / 1.5))
    extension_risk = min(1.0, max(0.0, (momentum_1m_pct - 28.0) / 18.0))
    extension_risk = max(extension_risk, min(1.0, max(0.0, (high_ratio - 0.985) / 0.02)))
    entry_quality = max(
        0.0,
        (
            0.45 * trend_score
            + 0.40 * breakout_score
            + 0.15 * volume_score
        )
        - 0.35 * extension_risk,
    )
    if entry_quality >= 0.72:
        setup_label = "Healthy trend"
        action = "Watch for pullback or breakout confirmation."
    elif extension_risk >= 0.55:
        setup_label = "Extended"
        action = "Do not chase; wait for reset."
    elif entry_quality >= 0.45:
        setup_label = "Developing"
        action = "Monitor for volume confirmation."
    else:
        setup_label = "Early watch"
        action = "Research only; no entry signal yet."
    return {
        "entry_quality": round(entry_quality * 100, 1),
        "extension_risk": round(extension_risk * 100, 1),
        "price_vs_52w_high": round(high_ratio, 3),
        "setup_label": setup_label,
        "action": action,
    }


def _intraday_trade_score(
    *,
    intraday_change_pct: float,
    intraday_volume_ratio: float,
    day_range_position: float,
    extension_risk: float,
) -> dict[str, Any]:
    momentum_score = _band_score(
        intraday_change_pct,
        floor=0.5,
        sweet_low=1.8,
        sweet_high=5.5,
        ceiling=8.5,
    )
    volume_score = min(1.0, max(0.0, (intraday_volume_ratio - 1.0) / 1.4))
    range_score = _band_score(
        day_range_position,
        floor=0.35,
        sweet_low=0.58,
        sweet_high=0.88,
        ceiling=0.98,
    )
    chase_penalty = min(1.0, max(0.0, (intraday_change_pct - 7.0) / 4.0))
    chase_penalty = max(chase_penalty, min(1.0, max(0.0, (day_range_position - 0.94) / 0.08)))
    score = (
        0.38 * momentum_score
        + 0.32 * volume_score
        + 0.22 * range_score
        - 0.30 * chase_penalty
        - 0.18 * (extension_risk / 100)
    )
    score = max(0.0, min(1.0, score))
    if chase_penalty >= 0.55 or intraday_change_pct >= 8.5:
        setup = "Do not chase"
        action = "Wait for intraday reset; peak-entry risk is too high."
    elif score >= 0.68:
        setup = "Scalp ready"
        action = "Trade pullback/reclaim only; take profits quickly."
    elif score >= 0.48:
        setup = "Trigger watch"
        action = "Watch for high-of-day reclaim with volume."
    else:
        setup = "No trade yet"
        action = "Monitor only; no clean intraday edge."
    return {
        "intraday_score": round(score * 100, 1),
        "intraday_setup": setup,
        "action": action,
        "day_range_position": round(day_range_position, 3),
        "intraday_volume_ratio": round(intraday_volume_ratio, 2),
        "intraday_change_pct": round(intraday_change_pct, 2),
    }


def _prediction_confidence_score(
    *,
    entry_quality: float,
    extension_risk: float,
    intraday_score: float,
    intraday_change_pct: float,
    intraday_volume_ratio: float,
    avg_dollar_volume: float,
) -> dict[str, Any]:
    blockers: list[str] = []
    caps: list[float] = []
    confidence = 0.0

    if 62.0 <= entry_quality <= 88.0:
        confidence += 28.0
    elif entry_quality >= 45.0:
        confidence += 14.0
        blockers.append("trend is not clean enough")
        caps.append(68.0)
    else:
        blockers.append("trend is too hard to detect")
        caps.append(52.0)

    if extension_risk <= 35.0:
        confidence += 22.0
    elif extension_risk <= 55.0:
        confidence += 10.0
        blockers.append("extension risk is elevated")
    else:
        blockers.append("setup is too extended")

    if intraday_score >= 62.0:
        confidence += 18.0
    elif intraday_score >= 48.0:
        confidence += 9.0
        blockers.append("intraday trigger is not decisive")
        caps.append(68.0)
    else:
        blockers.append("intraday signal is weak")
        caps.append(52.0)

    if 1.4 <= intraday_volume_ratio <= 3.2:
        confidence += 16.0
    elif 1.1 <= intraday_volume_ratio < 1.4:
        confidence += 7.0
        blockers.append("volume confirmation is light")
        caps.append(60.0)
    elif intraday_volume_ratio > 3.2:
        confidence += 6.0
        blockers.append("volume is chaotic")
        caps.append(58.0)
    else:
        blockers.append("volume does not confirm")
        caps.append(48.0)

    if 1.0 <= intraday_change_pct <= 5.8:
        confidence += 10.0
    elif intraday_change_pct > 5.8:
        confidence += 3.0
        blockers.append("move is already stretched")
        caps.append(68.0)
    else:
        blockers.append("move is not directional enough")
        caps.append(58.0)

    if avg_dollar_volume >= 25_000_000:
        confidence += 6.0
    elif avg_dollar_volume >= 10_000_000:
        confidence += 3.0
        blockers.append("liquidity is only moderate")
    else:
        blockers.append("liquidity is thin")

    confidence = round(max(0.0, min(100.0, confidence)), 1)
    if caps:
        confidence = min(confidence, min(caps))
    if confidence >= 78.0 and not blockers:
        label = "High confidence"
    elif confidence >= 64.0:
        label = "Tradable watch"
    elif confidence >= 55.0:
        label = "Needs trigger"
    else:
        label = "Low confidence"

    return {
        "prediction_confidence": confidence,
        "confidence_label": label,
        "detection_notes": "; ".join(blockers[:3]) or "clean trend, volume, and liquidity",
    }


def _normalize_intraday_display(
    intraday: dict[str, Any],
    entry: dict[str, Any],
    prediction: dict[str, Any],
) -> dict[str, Any]:
    normalized = dict(intraday)
    confidence = float(prediction.get("prediction_confidence") or 0)
    entry_quality = float(entry.get("entry_quality") or 0)
    volume_ratio = float(normalized.get("intraday_volume_ratio") or 0)

    if volume_ratio < 1.1:
        normalized["intraday_setup"] = "Needs volume"
        normalized["action"] = "Wait for volume confirmation before considering an entry."
    elif entry_quality < 45.0:
        normalized["intraday_setup"] = "No clean entry"
        normalized["action"] = "Trend is too hard to detect; avoid forcing a scalp."
    elif confidence < 78.0 and normalized.get("intraday_setup") == "Scalp ready":
        normalized["intraday_setup"] = "Trigger watch"
        normalized["action"] = "Wait for a cleaner entry trigger before trading."

    return normalized


LiveQuoteProvider = Callable[[list[str]], dict[str, dict[str, Any]]]


class AlphaRadarService:
    def __init__(self, live_quote_provider: LiveQuoteProvider | None = None) -> None:
        self._live_quote_provider = live_quote_provider
        self._validator = TickerValidator()
        self._cache: dict[tuple[str, ...], tuple[float, list[dict[str, Any]]]] = {}

    def scan(
        self,
        universe: list[str] | None = None,
        *,
        enrich: bool = True,
    ) -> list[dict[str, Any]]:
        """Scan the universe, score each ticker, return top 5 by score."""
        now = time.time()
        tickers = self._validator.filter(universe or DEFAULT_UNIVERSE)
        cache_key = (*tickers, f"enrich={enrich}")
        cached = self._cache.get(cache_key)
        if cached and now - cached[0] < _SCAN_CACHE_TTL:
            return cached[1]

        raw = self._fetch_candidate_data(tickers)
        scored = sorted(
            raw,
            key=lambda x: (
                x.get("prediction_confidence", 0),
                x.get("intraday_score", 0),
                x.get("entry_quality", 0),
                x.get("score", 0),
            ),
            reverse=True,
        )
        top5 = scored[:5]
        enriched = [self._openai_analysis(c) for c in top5] if enrich else top5
        self._cache[cache_key] = (now, enriched)
        return enriched

    def get_explosive_candidates(self, universe: list[str] | None = None) -> list[dict[str, Any]]:
        """Subset of scan results that pass the explosive candidate filter."""
        return [c for c in self.scan(universe) if self._is_explosive_candidate(c)]

    def invalidate_cache(self) -> None:
        self._cache.clear()

    # ── Private ─────────────────────────────────────────────────────────────

    def _openai_analysis(self, candidate: dict[str, Any]) -> dict[str, Any]:
        return _openai_analysis_candidate(candidate)

    def _is_explosive_candidate(self, c: dict[str, Any]) -> bool:
        return (
            float(c.get("market_cap") or 0) < 20_000_000_000
            and float(c.get("volume_ratio") or 0) >= 2.0
            and bool(c.get("has_catalyst"))
            and bool(c.get("near_breakout"))
            and float(c.get("revenue_growth_pct") or 0) >= 20.0
            and float(c.get("entry_quality") or 0) >= 55.0
            and float(c.get("extension_risk") or 0) < 65.0
            and float(c.get("intraday_score") or 0) >= 55.0
            and float(c.get("prediction_confidence") or 0) >= 64.0
        )

    def _fetch_candidate_data(self, tickers: list[str]) -> list[dict[str, Any]]:
        """Fetch live quote + historical/fundamental data and compute scores."""
        results = []
        live_quotes = self._fetch_live_quotes(tickers)
        require_live_quote = self._live_quote_provider is not None
        if require_live_quote:
            return _fetch_live_candidate_data(tickers, live_quotes)
        scan_tickers = (
            _rank_live_quote_tickers(tickers, live_quotes)[:_MAX_LIVE_ENRICH_TICKERS]
            if require_live_quote
            else tickers
        )
        for ticker in scan_tickers:
            try:
                live_quote = live_quotes.get(ticker.upper())
                if require_live_quote and not live_quote:
                    continue
                import yfinance as yf  # type: ignore[import-untyped]
                t = yf.Ticker(ticker)
                info = t.info
                hist = t.history(period="3mo", auto_adjust=True)
                if hist.empty:
                    continue
                intraday_hist = None if live_quote else _fetch_intraday_history(t)

                closes = hist["Close"].dropna()
                volumes = hist["Volume"].dropna()
                if len(closes) < 20:
                    continue

                market_cap = float(info.get("marketCap") or 0)
                if market_cap < 500_000_000 or market_cap > 30_000_000_000:
                    continue

                # Momentum: 20-day price change scaled 0–20
                mom_raw = (closes.iloc[-1] - closes.iloc[-20]) / closes.iloc[-20] * 100
                momentum = min(20.0, max(0.0, mom_raw / 2))

                # Volume spike: today vs 20-day avg scaled 0–20
                avg_vol = float(volumes.iloc[-20:].mean())
                current_price = _live_float(live_quote, "price", "current_price") or float(
                    closes.iloc[-1]
                )
                live_volume = _live_float(live_quote, "volume")
                vol_ratio = (
                    live_volume / avg_vol
                    if live_volume is not None and avg_vol > 0
                    else float(volumes.iloc[-1]) / avg_vol if avg_vol > 0 else 1.0
                )
                avg_dollar_volume = avg_vol * current_price
                volume_spike = min(20.0, max(0.0, (vol_ratio - 1) * 10))

                # News sentiment from recommendation trend
                try:
                    rec = t.recommendations
                    if rec is not None and not rec.empty:
                        latest = rec.iloc[-1]
                        buy_count = int(latest.get("strongBuy", 0) + latest.get("buy", 0))
                        sell_count = int(latest.get("sell", 0) + latest.get("strongSell", 0))
                        total_rec = buy_count + sell_count + int(latest.get("hold", 0))
                        news_sentiment = min(
                            20.0,
                            (buy_count / total_rec * 20) if total_rec else 10.0,
                        )
                    else:
                        news_sentiment = 10.0
                except Exception:
                    news_sentiment = 10.0

                # Institutional flow: ownership pct as proxy, scaled 0–20
                inst_pct = float(
                    info.get("institutionalOwnershipPercent")
                    or info.get("heldPercentInstitutions")
                    or 0
                ) * 100
                institutional_flow = min(20.0, inst_pct / 5)

                # Earnings surprise: fwd vs trailing EPS growth as proxy, 0–20
                trailing_eps = float(info.get("trailingEps") or 0)
                forward_eps = float(info.get("forwardEps") or 0)
                if trailing_eps and forward_eps and trailing_eps > 0:
                    growth = (forward_eps - trailing_eps) / trailing_eps * 100
                    earnings_surprise = min(20.0, max(0.0, growth / 5))
                else:
                    earnings_surprise = 5.0

                scores = _score_components(
                    momentum, volume_spike, news_sentiment,
                    institutional_flow, earnings_surprise,
                )

                week52_high = float(info.get("fiftyTwoWeekHigh") or closes.max())
                near_breakout = current_price >= week52_high * 0.95
                revenue_growth = float((info.get("revenueGrowth") or 0) * 100)
                analyst_consensus = str(info.get("recommendationKey") or "n/a").replace(
                    "strong",
                    "strong ",
                )
                analyst_target = float(info.get("targetMeanPrice") or 0)
                analyst_count = int(info.get("numberOfAnalystOpinions") or 0)
                entry = _entry_quality_score(
                    momentum_1m_pct=mom_raw,
                    volume_ratio=vol_ratio,
                    current_price=current_price,
                    week52_high=week52_high,
                )
                if live_quote:
                    intraday = _compute_live_quote_intraday_context(
                        daily_hist=hist,
                        live_quote=live_quote,
                        current_price=current_price,
                        volume_ratio=vol_ratio,
                        extension_risk=float(entry["extension_risk"]),
                    )
                else:
                    intraday = _compute_intraday_context(
                        daily_hist=hist,
                        intraday_hist=intraday_hist,
                        current_price=current_price,
                        volume_ratio=vol_ratio,
                        extension_risk=float(entry["extension_risk"]),
                    )
                prediction = _prediction_confidence_score(
                    entry_quality=float(entry["entry_quality"]),
                    extension_risk=float(entry["extension_risk"]),
                    intraday_score=float(intraday["intraday_score"]),
                    intraday_change_pct=float(intraday["intraday_change_pct"]),
                    intraday_volume_ratio=float(intraday["intraday_volume_ratio"]),
                    avg_dollar_volume=avg_dollar_volume,
                )
                intraday = _normalize_intraday_display(intraday, entry, prediction)
                # Positive coefficients sum to 1.0 to keep rank differences visible.
                final_score = max(0.0, min(
                    100.0,
                    scores["total"] * 0.56
                    + entry["entry_quality"] * 0.22
                    - entry["extension_risk"] * 0.14
                    + intraday["intraday_score"] * 0.13
                    + prediction["prediction_confidence"] * 0.09,
                ))

                esm_result = evaluate_entry_state(EntryStateInputs(
                    flow_score=final_score,
                    relative_strength_score=float(entry.get("entry_quality") or 0),
                    relative_volume_score=min(100.0, max(0.0, 50.0 + (vol_ratio - 1.0) * 35.0)),
                    recovery_score=float(intraday.get("day_range_position") or 0.5) * 100.0,
                    price_above_vwap=float(intraday.get("intraday_change_pct") or 0) > 0,
                    vwap_distance_pct=float(intraday.get("intraday_change_pct") or 0) / 100.0,
                    orb_breakout=False,
                    minutes_above_vwap=0.0,
                    sector_rotation_score=None,
                ))
                results.append({
                    "ticker": ticker,
                    "score": round(final_score, 1),
                    "raw_score": scores["total"],
                    "score_breakdown": scores,
                    "market_cap": market_cap,
                    "current_price": round(current_price, 2),
                    "price_source": (
                        str(live_quote.get("source") or "live_quote")
                        if live_quote else "yfinance"
                    ),
                    "price_timestamp": live_quote.get("timestamp") if live_quote else None,
                    "avg_dollar_volume": round(avg_dollar_volume, 0),
                    "volume_ratio": round(vol_ratio, 2),
                    "has_catalyst": volume_spike > 10 or news_sentiment > 15,
                    "near_breakout": near_breakout,
                    "revenue_growth_pct": round(revenue_growth, 1),
                    "week52_high": round(week52_high, 2),
                    "analyst_consensus": analyst_consensus,
                    "analyst_target": round(analyst_target, 2) if analyst_target else None,
                    "analyst_count": analyst_count,
                    **entry,
                    **intraday,
                    **prediction,
                    "esm_state": esm_result.state,
                    "esm_deployment_limit": esm_result.deployment_limit,
                    "esm_action": esm_result.action,
                    "esm_entry_score": esm_result.entry_score,
                })
            except Exception:
                continue
        return results

    def _fetch_live_quotes(self, tickers: list[str]) -> dict[str, dict[str, Any]]:
        if self._live_quote_provider is None:
            return {}
        try:
            rows = self._live_quote_provider(tickers)
        except Exception:
            return {}
        return {
            str(symbol or "").upper(): dict(quote)
            for symbol, quote in (rows or {}).items()
            if symbol and isinstance(quote, dict)
        }

def _build_evidence_prompt_section(candidate: dict) -> str:
    """Build a probe-evidence section for the LLM prompt.

    Forces the LLM to cite specific signals rather than produce generic claims.
    """
    lines = ["=== Probe Evidence (cite these specifically) ==="]

    # Price structure
    breakout = candidate.get("breakout_state", "unknown")
    compression = candidate.get("compression_state", "unknown")
    lines.append(f"Price structure: breakout_state={breakout}, compression_state={compression}")

    # Volume/flow confirmation
    vol_ratio = float(candidate.get("volume_ratio") or 1.0)
    pv_confirm = bool(candidate.get("price_volume_confirmation", False))
    if pv_confirm and vol_ratio >= 1.5:
        lines.append(
            f"Flow: volume {vol_ratio}x avg — price-volume confirmed (bullish)"
        )
    elif not pv_confirm or vol_ratio < 1.0:
        lines.append(
            f"Flow: no volume confirmation (vol_ratio={vol_ratio:.1f}) — skepticism required"
        )
    else:
        lines.append(f"Flow: volume {vol_ratio:.1f}x avg — partial confirmation")

    # Event / catalyst
    has_catalyst = bool(candidate.get("has_catalyst", False))
    near_breakout = bool(candidate.get("near_breakout", False))
    lines.append(f"Event: has_catalyst={has_catalyst}, near_52w_high={near_breakout}")

    # Extension risk
    ext_risk = float(candidate.get("extension_risk") or 0)
    if ext_risk >= 65.0:
        lines.append(
            f"Extension risk: {ext_risk:.0f}% — LATE-STAGE setup; "
            "explain specifically why this is not a chase"
        )
    else:
        lines.append(f"Extension risk: {ext_risk:.0f}% — within acceptable range")

    lines.append(
        "RULE: Every sentence in why_now and setup_rationale MUST cite a specific value "
        "from this section. If a claim cannot be grounded in these numbers, output null "
        "for that field."
    )
    return "\n".join(lines)


def _build_radar_prompt(candidate: dict[str, Any]) -> str:
    analyst_line = (
        f"Analyst consensus: {candidate.get('analyst_consensus')} "
        f"({candidate.get('analyst_count') or 0} analysts)"
        + (
            f", mean target ${candidate.get('analyst_target')}"
            if candidate.get("analyst_target")
            else ""
        )
        + "\n"
    )
    evidence_section = _build_evidence_prompt_section(candidate)
    return (
        f"Ticker: {candidate['ticker']}\n"
        f"Score: {candidate['score']}/100\n"
        f"Market Cap: ${float(candidate.get('market_cap', 0)) / 1e9:.1f}B\n"
        f"Volume ratio vs avg: {candidate.get('volume_ratio')}x\n"
        f"Near 52w high: {candidate.get('near_breakout')}\n"
        f"Entry quality: {candidate.get('entry_quality')}%\n"
        f"Extension risk: {candidate.get('extension_risk')}%\n"
        f"Setup: {candidate.get('setup_label')}\n"
        f"Intraday setup: {candidate.get('intraday_setup')}\n"
        f"Intraday score: {candidate.get('intraday_score')}%\n"
        f"Intraday change: {candidate.get('intraday_change_pct')}%\n"
        f"Prediction confidence: {candidate.get('prediction_confidence')}%\n"
        f"Detection notes: {candidate.get('detection_notes')}\n"
        f"Revenue growth: {candidate.get('revenue_growth_pct')}%\n"
        + analyst_line
        + "\n"
        + evidence_section
        + "\n\nFocus only on same-day quick in/out tradeability. "
        "Weight analyst consensus alongside technical signals. "
        "Do not provide broad market commentary or long-term thesis. "
        "Do not expose chain-of-thought; provide concise evidence-based rationale. "
        "Reject peak-chasing and low-confidence setups. "
        "Each claim must cite a specific number from the Probe Evidence section above. "
        "Return JSON with keys: why_now, setup_rationale, entry_trigger, invalidation, "
        "profit_plan, time_window, size_bias, risk (High/Medium/Low), "
        "action (one of: WAIT, WAIT_TRIGGER, SCALP_LONG). "
        "Each value should be specific and short (one sentence max). No markdown."
    )


def _parse_radar_response(raw: str, candidate: dict[str, Any]) -> dict[str, Any]:
    import json as _json  # noqa: PLC0415
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    analysis = _json.loads(raw.strip())
    if analysis.get("action") not in _VALID_ACTIONS:
        analysis["action"] = candidate.get("action", "WAIT")
    return {**candidate, **analysis}


def _openai_analysis_candidate(candidate: dict[str, Any]) -> dict[str, Any]:
    """LLM enrichment: Anthropic first, OpenAI fallback, rule-based if neither available."""

    prompt = _build_radar_prompt(candidate)
    fallback = {**candidate, "risk": "Unknown", **_fallback_candidate_plan(candidate)}

    # ── Anthropic (primary) ──────────────────────────────────────────────────
    anthropic_key = os.getenv("ANTHROPIC_API_KEY")
    if anthropic_key:
        try:
            import anthropic  # type: ignore[import-untyped]  # noqa: PLC0415
            client = anthropic.Anthropic(api_key=anthropic_key)
            resp = client.messages.create(
                model=os.getenv("ANTHROPIC_BACKGROUND_MODEL", "claude-haiku-4-5-20251001"),
                max_tokens=400,
                system=(
                    "You are an intraday trading analyst. Respond ONLY with valid JSON. "
                    "No markdown, no explanation outside the JSON object."
                ),
                messages=[{"role": "user", "content": prompt}],
            )
            raw = resp.content[0].text.strip()
            return _parse_radar_response(raw, candidate)
        except Exception:
            pass  # fall through to OpenAI

    # ── OpenAI (fallback) ────────────────────────────────────────────────────
    openai_key = os.getenv("OPENAI_API_KEY")
    if openai_key:
        try:
            from openai import OpenAI  # type: ignore[import-untyped]  # noqa: PLC0415
            client = OpenAI(api_key=openai_key)
            resp = client.chat.completions.create(
                model=_OPENAI_MODEL,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=400,
                temperature=0.3,
            )
            raw = (resp.choices[0].message.content or "").strip()
            return _parse_radar_response(raw, candidate)
        except Exception:
            pass

    return fallback


_VALID_ACTIONS = {"WAIT", "WAIT_TRIGGER", "SCALP_LONG"}


def _fetch_live_candidate_data(
    tickers: list[str],
    live_quotes: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for ticker in _rank_live_quote_tickers(tickers, live_quotes)[:_MAX_LIVE_ENRICH_TICKERS]:
        quote = live_quotes.get(ticker.upper()) or {}
        current_price = _live_float(quote, "price", "current_price")
        if current_price is None or current_price <= 0:
            continue
        change_pct = _live_float(quote, "change_pct") or 0.0
        volume = _live_float(quote, "volume") or 0.0
        volume_ratio = max(0.1, min(5.0, volume / 1_000_000.0))
        avg_dollar_volume = volume * current_price
        momentum_1m = max(-10.0, min(30.0, change_pct * 3.0))
        reference_high = current_price * (1.04 if change_pct >= 1.0 else 1.12)

        momentum = min(20.0, max(0.0, change_pct * 4.0))
        volume_spike = min(20.0, max(0.0, (volume_ratio - 1.0) * 10.0))
        scores = _score_components(
            momentum,
            volume_spike,
            news_sentiment=10.0,
            institutional_flow=10.0,
            earnings_surprise=5.0,
        )
        entry = _entry_quality_score(
            momentum_1m_pct=momentum_1m,
            volume_ratio=volume_ratio,
            current_price=current_price,
            week52_high=reference_high,
        )
        intraday = _intraday_trade_score(
            intraday_change_pct=change_pct,
            intraday_volume_ratio=volume_ratio,
            day_range_position=0.62 if change_pct >= 0 else 0.38,
            extension_risk=float(entry["extension_risk"]),
        )
        prediction = _prediction_confidence_score(
            entry_quality=float(entry["entry_quality"]),
            extension_risk=float(entry["extension_risk"]),
            intraday_score=float(intraday["intraday_score"]),
            intraday_change_pct=float(intraday["intraday_change_pct"]),
            intraday_volume_ratio=float(intraday["intraday_volume_ratio"]),
            avg_dollar_volume=avg_dollar_volume,
        )
        intraday = _normalize_intraday_display(intraday, entry, prediction)
        final_score = max(
            0.0,
            min(
                100.0,
                scores["total"] * 0.48
                + entry["entry_quality"] * 0.22
                - entry["extension_risk"] * 0.12
                + intraday["intraday_score"] * 0.18
                + prediction["prediction_confidence"] * 0.12,
            ),
        )
        esm_result = evaluate_entry_state(EntryStateInputs(
            flow_score=final_score,
            relative_strength_score=float(entry.get("entry_quality") or 0),
            relative_volume_score=min(100.0, max(0.0, 50.0 + (volume_ratio - 1.0) * 35.0)),
            recovery_score=float(intraday.get("day_range_position") or 0.5) * 100.0,
            price_above_vwap=change_pct > 0,
            vwap_distance_pct=change_pct / 100.0,
            orb_breakout=False,
            minutes_above_vwap=0.0,
            sector_rotation_score=None,
        ))
        results.append({
            "ticker": ticker,
            "score": round(final_score, 1),
            "raw_score": scores["total"],
            "score_breakdown": scores,
            "market_cap": 5_000_000_000,
            "current_price": round(current_price, 2),
            "price_source": str(quote.get("source") or "live_quote"),
            "price_timestamp": quote.get("timestamp"),
            "avg_dollar_volume": round(avg_dollar_volume, 0),
            "volume_ratio": round(volume_ratio, 2),
            "has_catalyst": change_pct >= 2.0 or volume_spike >= 10.0,
            "near_breakout": change_pct >= 1.5,
            "revenue_growth_pct": 0.0,
            "week52_high": round(reference_high, 2),
            "analyst_consensus": "n/a",
            "analyst_target": None,
            "analyst_count": 0,
            **entry,
            **intraday,
            **prediction,
            "esm_state": esm_result.state,
            "esm_deployment_limit": esm_result.deployment_limit,
            "esm_action": esm_result.action,
            "esm_entry_score": esm_result.entry_score,
        })
    return results


def _band_score(
    value: float,
    *,
    floor: float,
    sweet_low: float,
    sweet_high: float,
    ceiling: float,
) -> float:
    if value <= floor or value >= ceiling:
        return 0.0
    if sweet_low <= value <= sweet_high:
        return 1.0
    if value < sweet_low:
        return (value - floor) / max(sweet_low - floor, 1e-9)
    return (ceiling - value) / max(ceiling - sweet_high, 1e-9)


def _fetch_intraday_history(ticker_obj: Any) -> Any | None:
    try:
        hist = ticker_obj.history(period="5d", interval="15m", auto_adjust=True)
        if getattr(hist, "empty", True):
            return None
        return hist
    except Exception:
        return None


def _compute_live_quote_intraday_context(
    *,
    daily_hist: Any,
    live_quote: dict[str, Any],
    current_price: float,
    volume_ratio: float,
    extension_risk: float,
) -> dict[str, Any]:
    closes = daily_hist["Close"].dropna()
    highs = daily_hist["High"].dropna() if "High" in daily_hist else closes
    lows = daily_hist["Low"].dropna() if "Low" in daily_hist else closes
    prev_close = _live_float(live_quote, "previous_close") or (
        float(closes.iloc[-1]) if len(closes) else current_price
    )
    day_high = _live_float(live_quote, "high") or max(
        current_price,
        float(highs.iloc[-1]) if len(highs) else current_price,
    )
    day_low = _live_float(live_quote, "low") or min(
        current_price,
        float(lows.iloc[-1]) if len(lows) else current_price,
    )
    intraday_change = _live_float(live_quote, "change_pct")
    if intraday_change is None:
        intraday_change = (current_price - prev_close) / prev_close * 100 if prev_close else 0.0
    range_position = (current_price - day_low) / (day_high - day_low) if day_high > day_low else 0.5
    return _intraday_trade_score(
        intraday_change_pct=intraday_change,
        intraday_volume_ratio=volume_ratio,
        day_range_position=range_position,
        extension_risk=extension_risk,
    )


def _compute_intraday_context(
    *,
    daily_hist: Any,
    intraday_hist: Any | None,
    current_price: float,
    volume_ratio: float,
    extension_risk: float,
) -> dict[str, Any]:
    if intraday_hist is not None:
        try:
            latest_day = intraday_hist.index[-1].date()
            day = intraday_hist[intraday_hist.index.date == latest_day]
            if not day.empty:
                day_open = float(day["Open"].dropna().iloc[0])
                day_high = float(day["High"].dropna().max())
                day_low = float(day["Low"].dropna().min())
                day_volume = float(day["Volume"].dropna().sum())
                prev_days = intraday_hist[intraday_hist.index.date != latest_day]
                prev_volume = float(
                    prev_days.groupby(prev_days.index.date)["Volume"].sum().tail(4).mean()
                )
                intraday_change = (current_price - day_open) / day_open * 100 if day_open else 0.0
                intraday_volume_ratio = (
                    day_volume / prev_volume
                    if (prev_volume and math.isfinite(prev_volume))
                    else volume_ratio
                )
                range_position = (
                    (current_price - day_low) / (day_high - day_low)
                    if day_high > day_low
                    else 0.5
                )
                return _intraday_trade_score(
                    intraday_change_pct=intraday_change,
                    intraday_volume_ratio=intraday_volume_ratio,
                    day_range_position=range_position,
                    extension_risk=extension_risk,
                )
        except Exception:
            pass

    closes = daily_hist["Close"].dropna()
    highs = daily_hist["High"].dropna() if "High" in daily_hist else closes
    lows = daily_hist["Low"].dropna() if "Low" in daily_hist else closes
    prev_close = float(closes.iloc[-2]) if len(closes) >= 2 else current_price
    day_high = float(highs.iloc[-1]) if len(highs) else current_price
    day_low = float(lows.iloc[-1]) if len(lows) else current_price
    intraday_change = (current_price - prev_close) / prev_close * 100 if prev_close else 0.0
    range_position = (current_price - day_low) / (day_high - day_low) if day_high > day_low else 0.5
    return _intraday_trade_score(
        intraday_change_pct=intraday_change,
        intraday_volume_ratio=volume_ratio,
        day_range_position=range_position,
        extension_risk=extension_risk,
    )


def _live_float(source: dict[str, Any] | None, *keys: str) -> float | None:
    if not source:
        return None
    for key in keys:
        try:
            value = source.get(key)
            if value is None:
                continue
            return float(value)
        except (TypeError, ValueError):
            continue
    return None


def _fallback_candidate_plan(candidate: dict[str, Any]) -> dict[str, str]:
    setup = str(candidate.get("intraday_setup") or "")
    confidence = float(candidate.get("prediction_confidence") or 0)
    if setup == "Do not chase" or confidence < 48:
        action = "WAIT"
        trigger = "No entry unless price resets and rebuilds a clean reclaim setup."
        size = "none"
    elif confidence >= 78:
        action = "SCALP_LONG"
        trigger = "Enter only on controlled pullback/reclaim with volume still confirming."
        size = "small starter, add only after confirmation"
    else:
        action = "WAIT_TRIGGER"
        trigger = "Watch for high-of-day reclaim or VWAP reclaim with above-average volume."
        size = "starter only"
    return {
        "action": action,
        "why_now": (
            candidate.get("detection_notes")
            or "Intraday setup is being evaluated for clean execution."
        ),
        "setup_rationale": (
            candidate.get("detection_notes")
            or "Trend, volume, and extension are the key checks."
        ),
        "entry_trigger": trigger,
        "invalidation": (
            "Cancel if volume fades, price loses VWAP/support, or the move becomes extended."
        ),
        "profit_plan": "Take quick partials into strength; no overnight hold.",
        "time_window": "current session only",
        "size_bias": size,
    }
