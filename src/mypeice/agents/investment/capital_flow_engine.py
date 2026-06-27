from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from mypeice.agents.investment.watchlist import THEME_TICKER_MAP


@dataclass(frozen=True)
class _HistoryProfile:
    ticker: str
    rows: list[dict[str, Any]]
    ret_5d: float | None
    ret_20d: float | None
    last_day_return: float | None
    volume_ratio_1d: float | None
    volume_ratio_5d: float | None
    accumulation_score: float
    accumulation_state: str
    accumulation_days_5d: int
    distribution_days_5d: int


class CapitalFlowEngine:
    """Score whether market money is moving into an active-profit candidate.

    v0 intentionally uses daily price/volume only. It does not need Schwab
    intraday pricehistory, VWAP, opening range, or options flow.
    """

    def __init__(
        self,
        price_service: Any,
        *,
        benchmark: str = "QQQ",
        theme_ticker_map: dict[str, list[str]] | None = None,
    ) -> None:
        self.price_service = price_service
        self.benchmark = benchmark.upper()
        self.theme_ticker_map = theme_ticker_map or THEME_TICKER_MAP

    def analyze_many(
        self,
        tickers: list[str],
        *,
        as_of: str | None = None,
    ) -> dict[str, dict[str, Any]]:
        symbols = _unique_tickers(tickers)
        if not symbols:
            return {}
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        profiles: dict[str, _HistoryProfile] = {}
        for symbol in _unique_tickers([self.benchmark] + symbols):
            profiles[symbol] = self._load_profile(symbol, today)
        benchmark = profiles.get(self.benchmark)
        theme_scores = _theme_rotation_scores(
            profiles=profiles,
            benchmark=benchmark,
            theme_ticker_map=self.theme_ticker_map,
            candidate_symbols=set(symbols),
        )
        return {
            symbol: _score_profile(
                profile=profiles.get(symbol),
                benchmark=benchmark,
                themes=_themes_for_ticker(symbol, self.theme_ticker_map),
                theme_scores=theme_scores,
            )
            for symbol in symbols
        }

    def _load_profile(self, ticker: str, as_of: str) -> _HistoryProfile:
        start = (date.fromisoformat(as_of) - timedelta(days=70)).isoformat()
        try:
            rows = self.price_service.get_price_range(ticker, start, as_of)
        except Exception:
            rows = []
        return _build_profile(ticker, rows)


def _build_profile(ticker: str, rows: list[dict[str, Any]]) -> _HistoryProfile:
    usable = [
        row for row in rows
        if row.get("close") is not None
    ]
    closes = [float(row.get("close") or 0.0) for row in usable]
    volumes = [float(row.get("volume") or 0.0) for row in usable]
    ret_5d = _window_return(closes, 5)
    ret_20d = _window_return(closes, 20)
    last_day = _window_return(closes, 1)
    prior_20 = volumes[-21:-1] if len(volumes) >= 21 else volumes[:-1]
    prior_5 = volumes[-6:-1] if len(volumes) >= 6 else prior_20
    avg_20 = _mean(prior_20)
    avg_5 = _mean(prior_5)
    last_vol = volumes[-1] if volumes else 0.0
    return _HistoryProfile(
        ticker=ticker.upper(),
        rows=usable,
        ret_5d=ret_5d,
        ret_20d=ret_20d,
        last_day_return=last_day,
        volume_ratio_1d=round(last_vol / avg_20, 3) if avg_20 else None,
        volume_ratio_5d=round(avg_5 / avg_20, 3) if avg_20 else None,
        **_accumulation_distribution(closes, volumes),
    )


def _score_profile(
    *,
    profile: _HistoryProfile | None,
    benchmark: _HistoryProfile | None,
    themes: list[str],
    theme_scores: dict[str, float],
) -> dict[str, Any]:
    if profile is None or len(profile.rows) < 21:
        return _unavailable_flow()
    benchmark_ret_20d = benchmark.ret_20d if benchmark else None
    benchmark_ret_5d = benchmark.ret_5d if benchmark else None
    rs_20d = (
        profile.ret_20d - benchmark_ret_20d
        if profile.ret_20d is not None and benchmark_ret_20d is not None
        else None
    )
    rs_5d = (
        profile.ret_5d - benchmark_ret_5d
        if profile.ret_5d is not None and benchmark_ret_5d is not None
        else None
    )
    relative_strength_score = _relative_strength_score(rs_20d, rs_5d)
    volume_score, volume_state = _volume_confirmation_score(
        profile.last_day_return,
        profile.volume_ratio_1d,
        profile.volume_ratio_5d,
    )
    theme_rotation_score = _candidate_theme_score(themes, theme_scores)
    event_reaction_score = 50.0
    factors = _flow_factors(
        relative_strength_score=relative_strength_score,
        relative_volume_score=volume_score,
        accumulation_score=profile.accumulation_score,
        expectation_reaction_score=event_reaction_score,
        sector_rotation_score=theme_rotation_score,
    )
    score = (
        0.30 * relative_strength_score
        + 0.20 * volume_score
        + 0.20 * profile.accumulation_score
        + 0.20 * event_reaction_score
        + 0.10 * theme_rotation_score
    )
    verdict = _flow_verdict(score, volume_state)
    return {
        "score": round(score, 1),
        "verdict": verdict,
        "relative_strength_20d": _round_or_none(rs_20d),
        "relative_strength_5d": _round_or_none(rs_5d),
        "relative_strength_score": round(relative_strength_score, 1),
        "volume_ratio_1d": profile.volume_ratio_1d,
        "volume_ratio_5d": profile.volume_ratio_5d,
        "volume_state": volume_state,
        "volume_score": round(volume_score, 1),
        "accumulation_distribution_score": round(profile.accumulation_score, 1),
        "accumulation_distribution_state": profile.accumulation_state,
        "accumulation_days_5d": profile.accumulation_days_5d,
        "distribution_days_5d": profile.distribution_days_5d,
        "theme_rotation_score": round(theme_rotation_score, 1),
        "theme_rotation": _theme_label(themes, theme_scores),
        "event_reaction": "not_measured",
        "event_reaction_score": event_reaction_score,
        "factors": factors,
        "components": {
            "relative_strength": round(relative_strength_score, 1),
            "relative_volume": round(volume_score, 1),
            "volume_confirmation": round(volume_score, 1),
            "accumulation_distribution": round(profile.accumulation_score, 1),
            "expectation_reaction": event_reaction_score,
            "sector_rotation": round(theme_rotation_score, 1),
            "theme_rotation": round(theme_rotation_score, 1),
            "event_reaction": event_reaction_score,
        },
        "missing": ["intraday_vwap", "opening_range", "options_flow"],
        "reasoning": _flow_reasoning(
            rs_20d,
            profile.volume_ratio_1d,
            profile.accumulation_state,
            verdict,
        ),
    }


def apply_event_reaction(
    flow: dict[str, Any],
    *,
    market_interpretation: dict[str, Any] | None = None,
    events: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Fold expectation-vs-reaction into an existing flow profile."""
    reaction_score, label = _event_reaction_score(
        market_interpretation or {},
        events or [],
    )
    hard_block = label == "bullish_event_rejected_by_price"
    components = dict(flow.get("components") or {})
    components["event_reaction"] = reaction_score
    components["expectation_reaction"] = reaction_score
    base = (
        0.30 * float(components.get("relative_strength") or 50.0)
        + 0.20 * float(components.get("relative_volume") or components.get("volume_confirmation") or 50.0)
        + 0.20 * float(components.get("accumulation_distribution") or 50.0)
        + 0.20 * reaction_score
        + 0.10 * float(components.get("sector_rotation") or components.get("theme_rotation") or 50.0)
    )
    factors = dict(flow.get("factors") or {})
    if factors:
        factors["expectation_reaction"] = {
            **(factors.get("expectation_reaction") or {}),
            "score": reaction_score,
            "label": label,
        }
    merged = {
        **flow,
        "score": round(base, 1),
        "event_reaction": label,
        "event_reaction_score": reaction_score,
        "event_reaction_hard_block": hard_block,
        "factors": factors or flow.get("factors"),
        "components": components,
    }
    merged["verdict"] = _flow_verdict(
        float(merged["score"]),
        str(merged.get("volume_state") or ""),
    )
    reasoning = list(merged.get("reasoning") or [])
    if label != "not_measured":
        reasoning.insert(0, f"event reaction: {label}")
    merged["reasoning"] = reasoning[:4]
    return merged


def _event_reaction_score(
    interpretation: dict[str, Any],
    events: list[dict[str, Any]],
) -> tuple[float, str]:
    surprise = str(interpretation.get("surprise_profile") or "")
    if surprise == "positive_fundamental_negative_price_reaction":
        return 20.0, "bullish_event_rejected_by_price"
    if surprise in {
        "positive_fundamental_positive_price_reaction",
        "positive_reaction",
    }:
        return 82.0, "bullish_event_confirmed_by_price"
    if surprise == "negative_fundamental_positive_price_reaction":
        return 75.0, "bad_news_absorbed"
    directions = {str(event.get("direction") or "") for event in events}
    if "bullish" in directions:
        return 55.0, "bullish_event_reaction_unmeasured"
    if "bearish" in directions:
        return 42.0, "bearish_event_reaction_unmeasured"
    return 50.0, "not_measured"


def _relative_strength_score(rs_20d: float | None, rs_5d: float | None) -> float:
    if rs_20d is None and rs_5d is None:
        return 50.0
    score = 50.0
    if rs_20d is not None:
        score += rs_20d * 260.0
    if rs_5d is not None:
        score += rs_5d * 140.0
    return max(0.0, min(100.0, score))


def _volume_confirmation_score(
    last_day_return: float | None,
    volume_ratio_1d: float | None,
    volume_ratio_5d: float | None,
) -> tuple[float, str]:
    ratio = volume_ratio_1d or 1.0
    trend_ratio = volume_ratio_5d or 1.0
    if last_day_return is not None and last_day_return < -0.02 and ratio >= 1.5:
        return 20.0, "distribution"
    if last_day_return is not None and last_day_return > 0.015 and ratio >= 1.8:
        return 88.0, "expanding_up"
    if last_day_return is not None and last_day_return > 0 and ratio >= 1.2:
        return 72.0, "constructive"
    if trend_ratio >= 1.25:
        return 63.0, "building"
    if ratio < 0.8 and last_day_return is not None and last_day_return > 0:
        return 42.0, "thin_up"
    return 50.0, "normal"


def _accumulation_distribution(
    closes: list[float],
    volumes: list[float],
) -> dict[str, Any]:
    if len(closes) < 6 or len(volumes) < 6:
        return {
            "accumulation_score": 50.0,
            "accumulation_state": "unknown",
            "accumulation_days_5d": 0,
            "distribution_days_5d": 0,
        }
    acc_days = 0
    dist_days = 0
    start = max(1, len(closes) - 5)
    for idx in range(start, len(closes)):
        price_up = closes[idx] > closes[idx - 1]
        price_down = closes[idx] < closes[idx - 1]
        volume_up = volumes[idx] > volumes[idx - 1]
        if price_up and volume_up:
            acc_days += 1
        elif price_down and volume_up:
            dist_days += 1
    net = acc_days - dist_days
    score = max(0.0, min(100.0, 50.0 + net * 12.0))
    if dist_days >= 3 and dist_days > acc_days:
        state = "distribution"
    elif acc_days >= 3 and acc_days > dist_days:
        state = "accumulation"
    elif acc_days > dist_days:
        state = "constructive"
    elif dist_days > acc_days:
        state = "pressure"
    else:
        state = "neutral"
    return {
        "accumulation_score": score,
        "accumulation_state": state,
        "accumulation_days_5d": acc_days,
        "distribution_days_5d": dist_days,
    }


def _theme_rotation_scores(
    *,
    profiles: dict[str, _HistoryProfile],
    benchmark: _HistoryProfile | None,
    theme_ticker_map: dict[str, list[str]],
    candidate_symbols: set[str],
) -> dict[str, float]:
    benchmark_ret = benchmark.ret_20d if benchmark else None
    scores: dict[str, float] = {}
    for theme, tickers in theme_ticker_map.items():
        theme_candidates = [
            ticker.upper()
            for ticker in tickers
            if ticker.upper() in candidate_symbols
        ]
        rs_values = []
        for ticker in theme_candidates:
            profile = profiles.get(ticker)
            if profile and profile.ret_20d is not None and benchmark_ret is not None:
                rs_values.append(profile.ret_20d - benchmark_ret)
        if rs_values:
            avg_rs = sum(rs_values) / len(rs_values)
            scores[theme] = _relative_strength_score(avg_rs, None)
    return scores


def _candidate_theme_score(themes: list[str], theme_scores: dict[str, float]) -> float:
    values = [theme_scores[theme] for theme in themes if theme in theme_scores]
    return max(values) if values else 50.0


def _theme_label(themes: list[str], theme_scores: dict[str, float]) -> str:
    if not themes:
        return "unknown"
    ranked = sorted(
        ((theme, theme_scores.get(theme, 50.0)) for theme in themes),
        key=lambda item: item[1],
        reverse=True,
    )
    theme, score = ranked[0]
    if score >= 75:
        suffix = "leadership"
    elif score >= 58:
        suffix = "constructive"
    elif score <= 40:
        suffix = "lagging"
    else:
        suffix = "neutral"
    return f"{theme}:{suffix}"


def _themes_for_ticker(ticker: str, theme_ticker_map: dict[str, list[str]]) -> list[str]:
    symbol = ticker.upper()
    return [
        theme for theme, tickers in theme_ticker_map.items()
        if symbol in {item.upper() for item in tickers}
    ]


def _flow_verdict(score: float, volume_state: str) -> str:
    if volume_state == "distribution":
        return "distribution"
    if score >= 75:
        return "accumulation"
    if score >= 60:
        return "constructive"
    if score >= 42:
        return "mixed"
    return "outflow"


def _flow_reasoning(
    rs_20d: float | None,
    volume_ratio_1d: float | None,
    accumulation_state: str,
    verdict: str,
) -> list[str]:
    parts = [f"flow={verdict}"]
    if rs_20d is not None:
        parts.append(f"20d RS vs QQQ {rs_20d:+.1%}")
    if volume_ratio_1d is not None:
        parts.append(f"RVOL {volume_ratio_1d:.1f}x 20d avg")
    if accumulation_state and accumulation_state != "unknown":
        parts.append(f"A/D {accumulation_state}")
    return parts


def _flow_factors(
    *,
    relative_strength_score: float,
    relative_volume_score: float,
    accumulation_score: float,
    expectation_reaction_score: float,
    sector_rotation_score: float,
) -> dict[str, dict[str, Any]]:
    return {
        "relative_strength": {
            "score": round(relative_strength_score, 1),
            "weight": 0.30,
            "label": "RS vs benchmark",
        },
        "relative_volume": {
            "score": round(relative_volume_score, 1),
            "weight": 0.20,
            "label": "RVOL vs own history",
        },
        "accumulation_distribution": {
            "score": round(accumulation_score, 1),
            "weight": 0.20,
            "label": "price/volume accumulation",
        },
        "expectation_reaction": {
            "score": round(expectation_reaction_score, 1),
            "weight": 0.20,
            "label": "event reaction",
        },
        "sector_rotation": {
            "score": round(sector_rotation_score, 1),
            "weight": 0.10,
            "label": "theme/sector rotation",
        },
    }


def _unavailable_flow() -> dict[str, Any]:
    return {
        "score": 50.0,
        "verdict": "unknown",
        "relative_strength_20d": None,
        "relative_strength_5d": None,
        "relative_strength_score": 50.0,
        "volume_ratio_1d": None,
        "volume_ratio_5d": None,
        "volume_state": "unknown",
        "volume_score": 50.0,
        "accumulation_distribution_score": 50.0,
        "accumulation_distribution_state": "unknown",
        "accumulation_days_5d": 0,
        "distribution_days_5d": 0,
        "theme_rotation_score": 50.0,
        "theme_rotation": "unknown",
        "event_reaction": "not_measured",
        "event_reaction_score": 50.0,
        "factors": _flow_factors(
            relative_strength_score=50.0,
            relative_volume_score=50.0,
            accumulation_score=50.0,
            expectation_reaction_score=50.0,
            sector_rotation_score=50.0,
        ),
        "components": {
            "relative_strength": 50.0,
            "relative_volume": 50.0,
            "volume_confirmation": 50.0,
            "accumulation_distribution": 50.0,
            "expectation_reaction": 50.0,
            "sector_rotation": 50.0,
            "theme_rotation": 50.0,
            "event_reaction": 50.0,
        },
        "missing": ["price_history"],
        "reasoning": ["capital flow unavailable"],
    }


def _window_return(closes: list[float], days: int) -> float | None:
    if len(closes) <= days:
        return None
    start = closes[-days - 1]
    end = closes[-1]
    return (end / start) - 1.0 if start else None


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _round_or_none(value: float | None) -> float | None:
    return round(value, 4) if value is not None else None


def _unique_tickers(tickers: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for ticker in tickers:
        symbol = str(ticker or "").upper().strip()
        if symbol and symbol not in seen:
            seen.add(symbol)
            result.append(symbol)
    return result
