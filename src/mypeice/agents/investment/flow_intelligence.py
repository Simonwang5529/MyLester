from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from mypeice.agents.investment.capital_flow_engine import CapitalFlowEngine
from mypeice.agents.investment.relative_strength import RelativeStrengthEngine
from mypeice.agents.investment.style_rotation import STYLE_GROUPS, StyleRotationEngine, style_for_ticker

_ET = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class FlowIntelligenceWeights:
    flow: float = 0.30
    relative_strength: float = 0.25
    structure: float = 0.20
    sector_strength: float = 0.15
    catalyst: float = 0.10


class FlowIntelligenceEngine:
    """Standalone tactical flow detector.

    FIE is intentionally separate from production alpha/ranking. It reuses the
    existing daily CapitalFlowEngine, RelativeStrengthEngine, StyleRotationEngine,
    world-model event context, and intraday VWAP context, then emits an
    explainable short-horizon opportunity score.
    """

    def __init__(
        self,
        price_service: Any,
        *,
        intraday_provider: Any | None = None,
        world_model_context_provider: Any | None = None,
        benchmark: str = "QQQ",
        sector_benchmark: str = "SPY",
        weights: FlowIntelligenceWeights | None = None,
    ) -> None:
        self.price_service = price_service
        self.intraday_provider = intraday_provider
        self.world_model_context_provider = world_model_context_provider
        self.benchmark = benchmark.upper()
        self.sector_benchmark = sector_benchmark.upper()
        self.weights = weights or FlowIntelligenceWeights()
        self.capital_flow_engine = CapitalFlowEngine(price_service, benchmark=self.benchmark)
        self.rs_engine = RelativeStrengthEngine(price_service, benchmark=self.benchmark)
        self.style_rotation_engine = StyleRotationEngine(
            price_service,
            benchmark=self.sector_benchmark,
        )

    def analyze_many(
        self,
        tickers: list[str],
        *,
        as_of: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        symbols = _unique_symbols(tickers)
        run_date = as_of or datetime.now(timezone.utc).date().isoformat()
        if not symbols:
            return {
                "as_of": run_date,
                "benchmark": self.benchmark,
                "mode": "standalone_not_production_ranking",
                "phase": "phase1_1min_flow",
                "refresh_interval_seconds": 60,
                "count": 0,
                "opportunities": [],
            }

        daily_flow = self.capital_flow_engine.analyze_many(symbols, as_of=run_date)
        rs_report = self.rs_engine.analyze(symbols, include_5d=True)
        rs_rows = {str(row.get("ticker") or "").upper(): row for row in rs_report.get("tickers", [])}
        rotation = self.style_rotation_engine.analyze(today=run_date)
        wm_context = self._world_model_context(symbols, as_of=run_date)

        sector_by_symbol = {
            symbol: style_for_ticker(symbol) or "Unclassified"
            for symbol in symbols
        }
        intraday_contexts = self._phase1_intraday_contexts(
            symbols,
            sector_by_symbol=sector_by_symbol,
            now=now,
            as_of=run_date,
        )

        opportunities = []
        for symbol in symbols:
            intraday = intraday_contexts.get(symbol, _unavailable_intraday("intraday_context_missing"))
            sector = sector_by_symbol[symbol]
            catalyst = _score_catalyst(wm_context.get(symbol, {}))
            sector_strength = _sector_strength(symbol, sector, rotation, daily_flow, rs_rows)
            structure = _structure_signal(intraday, daily_flow.get(symbol, {}))
            flow = _flow_signal(daily_flow.get(symbol, {}), intraday)
            rs = _relative_strength_signal(rs_rows.get(symbol, {}))
            risk = _risk_signal(symbol, intraday, daily_flow.get(symbol, {}), rs_rows.get(symbol, {}))
            score = _weighted_score(
                weights=self.weights,
                flow_score=flow["flow_score"],
                rs_score=rs["relative_strength_score"],
                structure_score=structure["structure_score"],
                sector_score=sector_strength["sector_strength"],
                catalyst_score=catalyst["catalyst_strength"],
            )
            status = _opportunity_status(score, risk)
            opportunities.append({
                "ticker": symbol,
                "score": score,
                "status": status,
                "flow": flow,
                "relative_strength": rs,
                "structure": structure,
                "sector_rotation": sector_strength,
                "catalyst": catalyst,
                "risk": risk,
                "phase1_intraday": {
                    "frequency_min": intraday.get("frequency_min"),
                    "refresh_interval_seconds": 60,
                    "synchronized_symbols": intraday.get("synchronized_symbols", []),
                    "spy_intraday_return": intraday.get("spy_intraday_return"),
                    "qqq_intraday_return": intraday.get("qqq_intraday_return"),
                    "sector_etf": intraday.get("sector_etf"),
                    "sector_etf_intraday_return": intraday.get("sector_etf_intraday_return"),
                    "volume_acceleration": intraday.get("volume_acceleration"),
                    "distance_from_vwap_pct": intraday.get("distance_from_vwap_pct"),
                },
                "llm_explanation_input": {
                    "flow_score": flow["flow_score"],
                    "sector_strength": sector_strength["sector_strength"],
                    "relative_strength": rs["relative_strength_score"],
                    "risk_level": risk["risk_level"],
                    "structure_score": structure["structure_score"],
                    "catalyst_strength": catalyst["catalyst_strength"],
                },
                "explanation": _deterministic_explanation(
                    symbol=symbol,
                    sector=sector,
                    score=score,
                    status=status,
                    flow=flow,
                    rs=rs,
                    structure=structure,
                    sector_strength=sector_strength,
                    risk=risk,
                    catalyst=catalyst,
                ),
            })

        opportunities.sort(key=lambda row: row["score"], reverse=True)
        return {
            "as_of": run_date,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "benchmark": self.benchmark,
            "sector_benchmark": self.sector_benchmark,
            "mode": "standalone_not_production_ranking",
            "phase": "phase1_1min_flow",
            "data_frequency_min": 1,
            "refresh_interval_seconds": 60,
            "weights": self.weights.__dict__,
            "validation_gate": (
                "Do not merge into production ranking until Flow-only, Alpha-only, "
                "and Alpha+Flow backtests quantify independent contribution."
            ),
            "count": len(opportunities),
            "opportunities": opportunities,
            "missing": _aggregate_missing(opportunities),
        }

    def _phase1_intraday_contexts(
        self,
        symbols: list[str],
        *,
        sector_by_symbol: dict[str, str],
        now: datetime | None,
        as_of: str,
    ) -> dict[str, dict[str, Any]]:
        if self.intraday_provider is None:
            return {symbol: _unavailable_intraday("intraday_provider") for symbol in symbols}

        required = [self.sector_benchmark, self.benchmark]
        for symbol in symbols:
            required.append(symbol)
            required.extend(_sector_etfs(sector_by_symbol.get(symbol)))
        required_symbols = _unique_symbols(required)
        bars_by_symbol = {
            symbol: self._fetch_1min_bars(symbol, as_of=as_of)
            for symbol in required_symbols
        }
        benchmark_bars = {
            "SPY": bars_by_symbol.get("SPY", []),
            "QQQ": bars_by_symbol.get("QQQ", []),
        }
        contexts: dict[str, dict[str, Any]] = {}
        for symbol in symbols:
            sector_etfs = _sector_etfs(sector_by_symbol.get(symbol))
            sector_etf = next((ticker for ticker in sector_etfs if bars_by_symbol.get(ticker)), None)
            contexts[symbol] = _build_1min_phase1_context(
                symbol,
                bars_by_symbol.get(symbol, []),
                spy_bars=benchmark_bars["SPY"],
                qqq_bars=benchmark_bars["QQQ"],
                sector_etf=sector_etf,
                sector_bars=bars_by_symbol.get(sector_etf or "", []),
                now=now,
            )
        return contexts

    def _fetch_1min_bars(self, symbol: str, *, as_of: str) -> list[dict[str, Any]]:
        try:
            return self.intraday_provider.intraday_bars(symbol, frequency=1, as_of=as_of) or []
        except Exception:
            return []

    def _world_model_context(self, symbols: list[str], *, as_of: str) -> dict[str, dict[str, Any]]:
        provider = self.world_model_context_provider
        if provider is None:
            return {symbol: {} for symbol in symbols}
        try:
            return provider.bulk_context(symbols, as_of=as_of) or {}
        except Exception:
            return {symbol: {} for symbol in symbols}


def _unique_symbols(tickers: list[str]) -> list[str]:
    return list(dict.fromkeys(str(ticker).upper().strip() for ticker in tickers if str(ticker).strip()))


def _sector_etfs(sector: str | None) -> list[str]:
    if not sector:
        return []
    for group in STYLE_GROUPS:
        if group.name == sector:
            return list(group.tickers)
    return []


def _build_1min_phase1_context(
    symbol: str,
    raw_bars: list[dict[str, Any]],
    *,
    spy_bars: list[dict[str, Any]],
    qqq_bars: list[dict[str, Any]],
    sector_etf: str | None,
    sector_bars: list[dict[str, Any]],
    now: datetime | None,
) -> dict[str, Any]:
    bars = _regular_session_bars(raw_bars) or raw_bars
    spy = _regular_session_bars(spy_bars) or spy_bars
    qqq = _regular_session_bars(qqq_bars) or qqq_bars
    sector = _regular_session_bars(sector_bars) or sector_bars
    if not bars:
        return _unavailable_intraday("1min_ohlcv_unavailable")

    latest = bars[-1]
    latest_close = _float_or_none(latest.get("close"))
    vwap = _vwap(bars)
    distance_from_vwap = (
        (latest_close - vwap) / vwap
        if latest_close is not None and vwap
        else None
    )
    return_1m = _window_return_from_bars(bars, 1)
    return_5m = _window_return_from_bars(bars, 5)
    day_return = _intraday_return(bars)
    spy_return = _intraday_return(spy)
    qqq_return = _intraday_return(qqq)
    sector_return = _intraday_return(sector)
    rvol = _rvol(bars)
    acceleration = _volume_acceleration(bars)
    rs_spy = _relative_return(day_return, spy_return)
    rs_qqq = _relative_return(day_return, qqq_return)
    rs_sector = _relative_return(day_return, sector_return)
    opening = _opening_range(bars)
    opening_break = (
        latest_close is not None
        and opening.get("high") is not None
        and latest_close > float(opening["high"])
    )
    day_high = _day_extreme(bars, "high", max)
    day_low = _day_extreme(bars, "low", min)
    recovery = _recovery_strength(latest_close, day_high, day_low)
    structure_score = _phase1_structure_score(
        distance_from_vwap=distance_from_vwap,
        opening_break=opening_break,
        recovery=recovery,
    )
    flow_score = _phase1_flow_score(
        rs_spy=rs_spy,
        rs_qqq=rs_qqq,
        rs_sector=rs_sector,
        rvol=rvol,
        acceleration=acceleration,
        distance_from_vwap=distance_from_vwap,
    )
    entry_state = _entry_state_from_score(structure_score)
    missing = []
    if not spy:
        missing.append("spy_1min_ohlcv")
    if not qqq:
        missing.append("qqq_1min_ohlcv")
    if sector_etf and not sector:
        missing.append("sector_etf_1min_ohlcv")
    if rvol is None:
        missing.append("rvol_baseline")
    return {
        "ticker": symbol,
        "frequency_min": 1,
        "refresh_interval_seconds": 60,
        "bar_count": len(bars),
        "latest_bar_time": latest.get("bar_time") or latest.get("datetime") or latest.get("date"),
        "latest_price": _round_or_none(latest_close),
        "vwap": _round_or_none(vwap),
        "price_vs_vwap_pct": _round_or_none(distance_from_vwap),
        "distance_from_vwap_pct": _round_or_none(distance_from_vwap),
        "intraday_return": _round_or_none(day_return),
        "return_1m": _round_or_none(return_1m),
        "return_5m": _round_or_none(return_5m),
        "spy_intraday_return": _round_or_none(spy_return),
        "qqq_intraday_return": _round_or_none(qqq_return),
        "sector_etf": sector_etf,
        "sector_etf_intraday_return": _round_or_none(sector_return),
        "intraday_rs_vs_spy": _round_or_none(rs_spy),
        "intraday_rs_vs_benchmark": _round_or_none(rs_qqq),
        "intraday_rs_vs_sector": _round_or_none(rs_sector),
        "rvol": _round_or_none(rvol),
        "volume_pace": _round_or_none(rvol),
        "volume_acceleration": acceleration,
        "opening_range_high": _round_or_none(opening.get("high")),
        "opening_range_low": _round_or_none(opening.get("low")),
        "opening_range_break": opening_break,
        "day_high": _round_or_none(day_high),
        "day_low": _round_or_none(day_low),
        "recovery_from_low": _round_or_none(recovery),
        "entry_score": round(structure_score, 1),
        "entry_state": entry_state,
        "flow_score_1min": round(flow_score, 1),
        "synchronized_symbols": [
            ticker for ticker in [symbol, "SPY", "QQQ", sector_etf] if ticker
        ],
        "missing": missing,
        "reasoning": _phase1_reasoning(
            distance_from_vwap=distance_from_vwap,
            rs_qqq=rs_qqq,
            rvol=rvol,
            acceleration=acceleration,
        ),
        "snapshot_time": (now or datetime.now(timezone.utc)).isoformat(),
    }


def _flow_signal(daily_flow: dict[str, Any], intraday: dict[str, Any]) -> dict[str, Any]:
    daily_score = _float_or_default(daily_flow.get("score"), 50.0)
    volume_score = _float_or_default(daily_flow.get("volume_score"), 50.0)
    intraday_phase1_score = _float_or_none(intraday.get("flow_score_1min"))
    intraday_volume = _score_from_ratio(_float_or_none(intraday.get("rvol") or intraday.get("volume_pace")))
    intraday_rs = _score_from_pct_fraction(_float_or_none(intraday.get("intraday_rs_vs_benchmark")))
    acceleration_score = _acceleration_score(intraday.get("volume_acceleration"))
    score = (
        intraday_phase1_score
        if intraday_phase1_score is not None
        else round(0.45 * daily_score + 0.20 * volume_score + 0.20 * intraday_volume + 0.10 * intraday_rs + 0.05 * acceleration_score, 1)
    )
    status = "ACCUMULATION" if score >= 70 else "DISTRIBUTION" if score <= 38 else "NEUTRAL"
    return {
        "flow_score": _clamp(round(score, 1)),
        "flow_status": status,
        "refresh_interval_seconds": 60,
        "data_frequency_min": 1,
        "daily_flow_score": round(daily_score, 1),
        "daily_flow_volume_ratio_1d": daily_flow.get("volume_ratio_1d"),
        "daily_flow_accumulation_distribution_score": daily_flow.get("accumulation_distribution_score"),
        "relative_volume": intraday.get("rvol") or daily_flow.get("volume_ratio_1d"),
        "intraday_volume_pace": intraday.get("volume_pace"),
        "volume_acceleration": intraday.get("volume_acceleration"),
        "rs_spy": intraday.get("intraday_rs_vs_spy"),
        "rs_qqq": intraday.get("intraday_rs_vs_benchmark"),
        "rs_sector": intraday.get("intraday_rs_vs_sector"),
        "distance_from_vwap_pct": intraday.get("distance_from_vwap_pct"),
        "daily_verdict": daily_flow.get("verdict", "unavailable"),
        "missing": list(daily_flow.get("missing") or []) + list(intraday.get("missing") or []),
    }


def _relative_strength_signal(rs_row: dict[str, Any]) -> dict[str, Any]:
    score = _float_or_default(rs_row.get("rs_score"), 50.0)
    return {
        "relative_strength_score": _clamp(round(score, 1)),
        "rs_status": rs_row.get("rs_status", "unknown"),
        "rs_1d": rs_row.get("rs_1d"),
        "rs_5d": rs_row.get("rs_5d"),
        "rs_vs_basket": rs_row.get("rs_vs_basket"),
        "volume_ratio": rs_row.get("volume_ratio"),
    }


def _structure_signal(intraday: dict[str, Any], daily_flow: dict[str, Any]) -> dict[str, Any]:
    entry_score = _float_or_default(intraday.get("entry_score"), 50.0)
    vwap_score = _score_from_pct_fraction(_float_or_none(intraday.get("price_vs_vwap_pct")))
    recovery_score = _clamp((_float_or_none(intraday.get("recovery_from_low")) or 0.5) * 100.0)
    accumulation = _float_or_default(daily_flow.get("accumulation_distribution_score"), 50.0)
    score = round(0.45 * entry_score + 0.25 * vwap_score + 0.15 * recovery_score + 0.15 * accumulation, 1)
    pullback_quality = _pullback_quality(intraday, daily_flow)
    return {
        "structure_score": _clamp(score),
        "vwap": intraday.get("vwap"),
        "price_vs_vwap_pct": intraday.get("price_vs_vwap_pct"),
        "opening_range_break": bool(intraday.get("opening_range_break")),
        "pullback_quality": pullback_quality,
        "entry_state": intraday.get("entry_state", "unknown"),
        "entry_score": intraday.get("entry_score", 50.0),
        "reasoning": intraday.get("reasoning", []),
    }


def _sector_strength(
    symbol: str,
    sector: str,
    rotation: dict[str, Any],
    daily_flow: dict[str, dict[str, Any]],
    rs_rows: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    groups = rotation.get("groups") if isinstance(rotation, dict) else {}
    group = groups.get(sector, {}) if isinstance(groups, dict) else {}
    rotation_score = _float_or_default(group.get("rotation_score"), 50.0)
    peer_symbols = [
        ticker for ticker in rs_rows
        if ticker != symbol and (style_for_ticker(ticker) or "Unclassified") == sector
    ]
    peer_scores = [
        _float_or_none((daily_flow.get(ticker) or {}).get("score"))
        for ticker in peer_symbols
    ]
    peer_scores = [score for score in peer_scores if score is not None]
    breadth = None
    if peer_symbols:
        strong = sum(1 for ticker in peer_symbols if _float_or_default((rs_rows.get(ticker) or {}).get("rs_score"), 50.0) >= 55.0)
        breadth = round(strong / len(peer_symbols), 3)
    peer_flow = sum(peer_scores) / len(peer_scores) if peer_scores else 50.0
    score = round(0.70 * rotation_score + 0.20 * peer_flow + 0.10 * ((breadth * 100.0) if breadth is not None else 50.0), 1)
    return {
        "sector_strength": _clamp(score),
        "sector_name": sector,
        "sector_status": group.get("status", "unknown"),
        "sector_relative_to_benchmark_pct": group.get("relative_to_benchmark_pct"),
        "sector_volume_ratio": group.get("volume_ratio"),
        "peer_breadth": breadth,
    }


def _score_catalyst(context: dict[str, Any]) -> dict[str, Any]:
    events = context.get("recent_events") or []
    score = 50.0
    drivers: list[str] = []
    confidence = 0.0
    for event in events[:5]:
        event_type = str(event.get("event_type") or "event")
        direction = str(event.get("direction") or "").lower()
        tier = str(event.get("materiality_tier") or "").lower()
        drivers.append(event_type)
        confidence += 0.15
        if direction == "bullish":
            score += 10.0
        elif direction == "bearish":
            score -= 10.0
        if tier in {"tier1", "high"}:
            score += 8.0 if direction != "bearish" else -8.0
        elif tier in {"tier2", "medium"}:
            score += 4.0 if direction != "bearish" else -4.0
    memory = context.get("memory_signal") or {}
    if memory.get("stance") == "skeptical":
        score -= 8.0
    return {
        "catalyst_strength": _clamp(round(score, 1)),
        "drivers": list(dict.fromkeys(drivers))[:5],
        "confidence": round(min(1.0, confidence), 2),
    }


def _risk_signal(
    symbol: str,
    intraday: dict[str, Any],
    daily_flow: dict[str, Any],
    rs_row: dict[str, Any],
) -> dict[str, Any]:
    price_vs_vwap = _float_or_none(intraday.get("distance_from_vwap_pct") or intraday.get("price_vs_vwap_pct"))
    volume_ratio = _float_or_none(intraday.get("rvol") or daily_flow.get("volume_ratio_1d") or rs_row.get("volume_ratio"))
    rs_1d = _float_or_none(rs_row.get("rs_1d"))
    acceleration = intraday.get("volume_acceleration") or {}
    acceleration_status = str(acceleration.get("status") or "")
    reasons: list[str] = []
    risk_points = 0
    if price_vs_vwap is not None and price_vs_vwap > 0.035:
        risk_points += 3
        reasons.append("extended_vs_vwap")
    elif price_vs_vwap is not None and price_vs_vwap < -0.01:
        risk_points += 2
        reasons.append("below_vwap")
    if volume_ratio is not None and volume_ratio >= 3.0 and (rs_1d or 0.0) <= 0.5:
        risk_points += 2
        reasons.append("high_volume_no_price_progress")
    if acceleration_status == "exhaustion":
        risk_points += 2
        reasons.append("volume_acceleration_exhaustion")
    if str(daily_flow.get("verdict") or "").lower() == "distribution":
        risk_points += 2
        reasons.append("daily_distribution")
    if str(intraday.get("entry_state") or "") == "invalid":
        risk_points += 1
        reasons.append("entry_state_invalid")
    risk_level = "HIGH" if risk_points >= 3 else "MEDIUM" if risk_points else "LOW"
    action = "WAIT" if risk_level == "HIGH" else "REDUCE" if risk_level == "MEDIUM" and "extended_vs_vwap" in reasons else "ENTER"
    return {
        "risk_level": risk_level,
        "recommended_action": action,
        "reasons": reasons or ["no_major_chase_or_distribution_flag"],
        "ticker": symbol,
    }


def _weighted_score(
    *,
    weights: FlowIntelligenceWeights,
    flow_score: float,
    rs_score: float,
    structure_score: float,
    sector_score: float,
    catalyst_score: float,
) -> float:
    value = (
        weights.flow * flow_score
        + weights.relative_strength * rs_score
        + weights.structure * structure_score
        + weights.sector_strength * sector_score
        + weights.catalyst * catalyst_score
    )
    return _clamp(round(value, 1))


def _opportunity_status(score: float, risk: dict[str, Any]) -> str:
    if risk.get("risk_level") == "HIGH":
        return "EXTENDED_RISK" if "extended_vs_vwap" in risk.get("reasons", []) else "NO_TRADE"
    if score >= 78 and risk.get("recommended_action") == "ENTER":
        return "ENTRY_ALLOWED"
    if score >= 68:
        return "SETUP"
    if score >= 55:
        return "WATCH"
    return "NO_TRADE"


def _pullback_quality(intraday: dict[str, Any], daily_flow: dict[str, Any]) -> str:
    entry_state = str(intraday.get("entry_state") or "")
    volume_state = str(daily_flow.get("volume_state") or "")
    price_vs_vwap = _float_or_none(intraday.get("price_vs_vwap_pct"))
    if entry_state in {"confirmed", "strong"} and volume_state != "expanding_down":
        return "DEFENDED"
    if price_vs_vwap is not None and price_vs_vwap < -0.01:
        return "FAILED"
    return "MIXED"


def _deterministic_explanation(
    *,
    symbol: str,
    sector: str,
    score: float,
    status: str,
    flow: dict[str, Any],
    rs: dict[str, Any],
    structure: dict[str, Any],
    sector_strength: dict[str, Any],
    risk: dict[str, Any],
    catalyst: dict[str, Any],
) -> str:
    parts = [
        f"{symbol} FIE score {score:.1f} is {status}.",
        f"Flow is {flow['flow_status']} at {flow['flow_score']:.1f}.",
        f"Relative strength is {rs['relative_strength_score']:.1f} ({rs.get('rs_status')}).",
        f"{sector} sector strength is {sector_strength['sector_strength']:.1f}.",
        f"Structure score is {structure['structure_score']:.1f}; pullback quality is {structure['pullback_quality']}.",
        f"Risk is {risk['risk_level']} with action {risk['recommended_action']}.",
    ]
    if catalyst["drivers"]:
        parts.insert(4, f"Catalyst drivers: {', '.join(catalyst['drivers'][:3])}.")
    return " ".join(parts)


def _aggregate_missing(opportunities: list[dict[str, Any]]) -> list[str]:
    missing: set[str] = set()
    for row in opportunities:
        missing.update(row.get("flow", {}).get("missing") or [])
    return sorted(missing)


def _regular_session_bars(bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        row for row in bars
        if (local := _local_time(row.get("bar_time") or row.get("datetime") or row.get("date"))) is not None
        and local.hour * 60 + local.minute >= 9 * 60 + 30
        and local.hour * 60 + local.minute < 16 * 60
    ]


def _local_time(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        text = str(value).replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_ET)


def _vwap(rows: list[dict[str, Any]]) -> float | None:
    numerator = 0.0
    denominator = 0.0
    for row in rows:
        high = _float_or_none(row.get("high"))
        low = _float_or_none(row.get("low"))
        close = _float_or_none(row.get("close"))
        volume = _float_or_none(row.get("volume")) or 0.0
        if high is None or low is None or close is None or volume <= 0:
            continue
        typical = (high + low + close) / 3.0
        numerator += typical * volume
        denominator += volume
    return numerator / denominator if denominator else None


def _intraday_return(rows: list[dict[str, Any]]) -> float | None:
    if not rows:
        return None
    open_ = _float_or_none(rows[0].get("open"))
    close = _float_or_none(rows[-1].get("close"))
    if open_ is None or open_ <= 0 or close is None:
        return None
    return (close - open_) / open_


def _window_return_from_bars(rows: list[dict[str, Any]], minutes: int) -> float | None:
    if len(rows) < minutes + 1:
        return None
    start = _float_or_none(rows[-(minutes + 1)].get("close"))
    end = _float_or_none(rows[-1].get("close"))
    if start is None or start <= 0 or end is None:
        return None
    return (end - start) / start


def _relative_return(value: float | None, benchmark: float | None) -> float | None:
    if value is None or benchmark is None:
        return None
    return value - benchmark


def _rvol(rows: list[dict[str, Any]]) -> float | None:
    if not rows:
        return None
    total_volume = sum(_float_or_none(row.get("volume")) or 0.0 for row in rows)
    latest = rows[-1]
    for key in (
        "expected_volume_for_time",
        "expected_cumulative_volume",
        "avg_volume_for_time",
    ):
        expected = _float_or_none(latest.get(key))
        if expected and expected > 0:
            return total_volume / expected
    expected_ratio = _float_or_none(
        latest.get("relative_volume_at_time")
        or latest.get("volume_pace")
        or latest.get("expected_volume_ratio")
        or latest.get("volume_ratio_at_time")
    )
    if expected_ratio is not None:
        return expected_ratio
    baseline = _float_or_none(latest.get("avg_volume_20d"))
    if baseline and baseline > 0:
        elapsed_fraction = max(1.0 / 390.0, min(1.0, len(rows) / 390.0))
        return total_volume / (baseline * elapsed_fraction)
    return None


def _volume_acceleration(rows: list[dict[str, Any]]) -> dict[str, Any]:
    volumes = [_float_or_none(row.get("volume")) or 0.0 for row in rows]
    if len(volumes) < 6:
        return {
            "status": "unavailable",
            "slope_5m": None,
            "slope_15m": None,
            "slope_30m": None,
            "score": 50.0,
        }
    slope_5 = _volume_slope(volumes, 5)
    slope_15 = _volume_slope(volumes, 15)
    slope_30 = _volume_slope(volumes, 30)
    recent = _mean(volumes[-5:])
    prior = _mean(volumes[-10:-5]) if len(volumes) >= 10 else _mean(volumes[:-5])
    ratio = recent / prior if prior else None
    score = _clamp(50.0 + ((ratio or 1.0) - 1.0) * 35.0)
    price_5m = _window_return_from_bars(rows, 5)
    if ratio is not None and ratio >= 1.25 and (price_5m or 0.0) > 0:
        status = "accelerating_participation"
    elif ratio is not None and ratio >= 1.8 and (price_5m or 0.0) <= 0:
        status = "exhaustion"
    elif ratio is not None and ratio <= 0.75:
        status = "decelerating"
    else:
        status = "stable"
    return {
        "status": status,
        "slope_5m": _round_or_none(slope_5),
        "slope_15m": _round_or_none(slope_15),
        "slope_30m": _round_or_none(slope_30),
        "recent_vs_prior_ratio": _round_or_none(ratio),
        "score": round(score, 1),
    }


def _volume_slope(volumes: list[float], window: int) -> float | None:
    if len(volumes) < window:
        return None
    series = volumes[-window:]
    if len(series) < 2:
        return None
    x_mean = (len(series) - 1) / 2.0
    y_mean = sum(series) / len(series)
    denom = sum((idx - x_mean) ** 2 for idx in range(len(series)))
    if denom <= 0:
        return None
    slope = sum((idx - x_mean) * (value - y_mean) for idx, value in enumerate(series)) / denom
    return slope / y_mean if y_mean else None


def _opening_range(rows: list[dict[str, Any]]) -> dict[str, float]:
    opening_rows = [
        row for row in rows
        if (local := _local_time(row.get("bar_time") or row.get("datetime") or row.get("date"))) is not None
        and local.hour * 60 + local.minute >= 9 * 60 + 30
        and local.hour * 60 + local.minute < 10 * 60
    ]
    highs = [_float_or_none(row.get("high")) for row in opening_rows]
    lows = [_float_or_none(row.get("low")) for row in opening_rows]
    highs = [value for value in highs if value is not None]
    lows = [value for value in lows if value is not None]
    if not highs or not lows:
        return {}
    return {"high": max(highs), "low": min(lows)}


def _day_extreme(rows: list[dict[str, Any]], key: str, reducer: Any) -> float | None:
    values = [_float_or_none(row.get(key)) for row in rows]
    values = [value for value in values if value is not None]
    return reducer(values) if values else None


def _recovery_strength(
    latest_close: float | None,
    day_high: float | None,
    day_low: float | None,
) -> float | None:
    if latest_close is None or day_high is None or day_low is None:
        return None
    span = day_high - day_low
    if span <= 0:
        return 0.5
    return _clamp((latest_close - day_low) / span, 0.0, 1.0)


def _phase1_structure_score(
    *,
    distance_from_vwap: float | None,
    opening_break: bool,
    recovery: float | None,
) -> float:
    vwap_score = _score_from_pct_fraction(distance_from_vwap)
    recovery_score = _clamp((recovery if recovery is not None else 0.5) * 100.0)
    breakout_score = 70.0 if opening_break else 50.0
    return _clamp(0.45 * vwap_score + 0.35 * recovery_score + 0.20 * breakout_score)


def _phase1_flow_score(
    *,
    rs_spy: float | None,
    rs_qqq: float | None,
    rs_sector: float | None,
    rvol: float | None,
    acceleration: dict[str, Any],
    distance_from_vwap: float | None,
) -> float:
    rs_score = _clamp(
        0.35 * _score_from_pct_fraction(rs_spy)
        + 0.40 * _score_from_pct_fraction(rs_qqq)
        + 0.25 * _score_from_pct_fraction(rs_sector)
    )
    rvol_score = _score_from_ratio(rvol)
    accel_score = _float_or_default(acceleration.get("score"), 50.0)
    vwap_score = _score_from_pct_fraction(distance_from_vwap)
    return _clamp(0.42 * rs_score + 0.28 * rvol_score + 0.18 * accel_score + 0.12 * vwap_score)


def _entry_state_from_score(score: float) -> str:
    if score >= 85:
        return "strong"
    if score >= 70:
        return "confirmed"
    if score >= 55:
        return "constructive"
    return "invalid"


def _phase1_reasoning(
    *,
    distance_from_vwap: float | None,
    rs_qqq: float | None,
    rvol: float | None,
    acceleration: dict[str, Any],
) -> list[str]:
    parts = []
    if rs_qqq is not None:
        parts.append(f"RS vs QQQ {rs_qqq:+.1%}")
    if rvol is not None:
        parts.append(f"RVOL {rvol:.2f}x")
    if distance_from_vwap is not None:
        parts.append(f"distance from VWAP {distance_from_vwap:+.1%}")
    parts.append(f"volume acceleration {acceleration.get('status', 'unknown')}")
    return parts[:4]


def _acceleration_score(value: Any) -> float:
    if isinstance(value, dict):
        return _float_or_default(value.get("score"), 50.0)
    return 50.0


def _unavailable_intraday(reason: str) -> dict[str, Any]:
    return {
        "frequency_min": 1,
        "refresh_interval_seconds": 60,
        "verdict": "intraday_unavailable",
        "entry_score": 50.0,
        "entry_state": "unknown",
        "flow_score_1min": 50.0,
        "missing": [reason],
        "reasoning": ["1min OHLCV unavailable"],
    }


def _score_from_ratio(value: float | None) -> float:
    if value is None:
        return 50.0
    return _clamp(50.0 + (value - 1.0) * 35.0)


def _score_from_pct_fraction(value: float | None) -> float:
    if value is None:
        return 50.0
    return _clamp(50.0 + value * 1000.0)


def _float_or_default(value: Any, default: float) -> float:
    parsed = _float_or_none(value)
    return default if parsed is None else parsed


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _mean(values: list[float]) -> float | None:
    usable = [value for value in values if value is not None]
    return sum(usable) / len(usable) if usable else None


def _round_or_none(value: Any, ndigits: int = 4) -> float | None:
    number = _float_or_none(value)
    return None if number is None else round(number, ndigits)


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))
