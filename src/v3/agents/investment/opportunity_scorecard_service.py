"""Opportunity scorecard build — extracted from api/main.py.

Behavior-preserving: the compute pipeline (universe → regime → RS → evidence →
grade → persist) is unchanged. Runtime dependencies are grouped in
``OpportunityScorecardRuntime`` and the build is split along real I/O
boundaries so evidence construction is testable without store writes.

The live result carries a non-breaking ``diagnostics`` section (timings,
per-ticker quote counts, optional-source status) so batching decisions can be
made from real runtime evidence instead of guesswork.
"""
from __future__ import annotations

import dataclasses as _dc
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from time import perf_counter
from typing import Any

from v3.agents.investment.discovery import EMOTION_DYNAMIC_UNIVERSE
from v3.agents.investment.factor_registry import opportunity_factors_from_evidence
from v3.agents.investment.market_regime import derive_market_regime
from v3.agents.investment.opportunity_evidence import OpportunityEvidence
from v3.agents.investment.opportunity_grader import OpportunityScorecard
from v3.agents.investment.security_classification import SecurityClassificationService
from v3.agents.investment.session_context import get_market_session
from v3.agents.investment.style_rotation import style_for_ticker

_scorecard_cache: tuple[float, dict] | None = None
_SCORECARD_CACHE_TTL = 300  # 5 minutes


@dataclass(frozen=True)
class OpportunityScorecardRuntime:
    """All collaborators the scorecard build needs, wired once by the API layer."""

    portfolio_service: Any
    broker_agent: Any
    price_service: Any
    alpha_radar_service: Any
    rs_engine: Any
    universe_builder: Any
    dynamic_core_selector: Any
    opportunity_grader: Any
    scorecard_store: Any
    factor_registry_store: Any
    security_classifier: SecurityClassificationService | None
    thesis_store: Any
    attach_thesis_previews: Callable[..., dict]
    write_current_universe_artifact: Callable[..., None]
    current_universe_seen_tickers: Callable[[str], list[str]]


def _to_float(value: object) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None


def _clamp_score(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _score_from_pct(change_pct: float | None, *, multiplier: float = 10.0) -> float:
    if change_pct is None:
        return 50.0
    return _clamp_score(50.0 + float(change_pct) * multiplier)


def _opportunity_entry_price(ticker: str, radar: dict, *, price_service: Any) -> float | None:
    try:
        quote = price_service.get_current_price(ticker) or {}
        price = float(quote.get("price") or quote.get("current_price") or 0.0)
    except Exception:
        price = 0.0
    if price > 0:
        return price
    price = float(radar.get("current_price") or 0.0) if radar else 0.0
    return price if price > 0 else None


def _opportunity_stop_price(radar: dict, entry_price: float | None) -> float | None:
    if entry_price is None or entry_price <= 0:
        return None
    extension_risk = float(radar.get("extension_risk") or 50.0) if radar else 50.0
    intraday_score = float(radar.get("intraday_score") or 50.0) if radar else 50.0
    stop_pct = 0.045
    if extension_risk >= 70.0:
        stop_pct = 0.035
    elif intraday_score >= 70.0:
        stop_pct = 0.055
    return round(entry_price * (1.0 - stop_pct), 4)


def _opportunity_entry_state(radar: dict, rs_status: str | None, has_catalyst: bool) -> str:
    state = str((radar or {}).get("esm_state") or "").strip().lower()
    if state in {"invalid", "constructive", "probe", "confirmed", "scale"}:
        return state
    if rs_status in ("strong", "protected") and has_catalyst:
        return "confirmed"
    if rs_status in ("strong", "protected"):
        return "constructive"
    if has_catalyst:
        return "probe"
    return "invalid"


def _rank_deltas_for(
    ticker: str,
    current_rank: int | None,
    prior_scorecards: list[dict],
) -> dict[str, int | None]:
    prior_rankings: list[dict[str, int]] = []
    for scorecard in prior_scorecards:
        ranking = scorecard.get("rs_ranking") or []
        ranks: dict[str, int] = {}
        for row in ranking:
            prior_ticker = str(row.get("ticker") or "").upper()
            rank = row.get("rank")
            if not prior_ticker or rank is None:
                continue
            try:
                ranks[prior_ticker] = int(rank)
            except Exception:
                continue
        if ranks:
            prior_rankings.append(ranks)

    def delta(offset: int) -> int | None:
        if current_rank is None or len(prior_rankings) < offset:
            return None
        prior_rank = prior_rankings[offset - 1].get(ticker)
        return None if prior_rank is None else prior_rank - current_rank

    return {
        "rs_delta_1d": delta(1),
        "rs_delta_3d": delta(3),
        "rs_delta_5d": delta(5),
    }


def _classified_sector(ticker: str, classifications: dict) -> str:
    row = classifications.get(ticker)
    if row is not None:
        primary_sector = getattr(row, "primary_sector", None)
        if primary_sector and str(primary_sector).strip().lower() not in {"unclassified", "unknown", ""}:
            return primary_sector
        mapped_sector = style_for_ticker(ticker)
        if mapped_sector is not None:
            return mapped_sector
    return style_for_ticker(ticker) or "Unclassified"


def _percentile_scores(scores: dict[str, float]) -> dict[str, float]:
    if not scores:
        return {}
    if len(scores) == 1:
        ticker = next(iter(scores))
        return {ticker: 50.0}
    ranked = sorted(scores.items(), key=lambda item: (item[1], item[0]))
    result: dict[str, float] = {}
    denominator = max(1, len(ranked) - 1)
    for idx, (ticker, _score) in enumerate(ranked):
        result[ticker] = round(1.0 + 98.0 * idx / denominator, 2)
    return result


def _build_dynamic_opportunity_context(
    rs_rows: list[dict],
    *,
    benchmark_change_pct: float | None,
    classifier: SecurityClassificationService | None = None,
) -> dict[str, dict[str, float | str | None]]:
    rows_by_ticker = {str(r.get("ticker") or "").upper(): r for r in rs_rows}
    if classifier is not None:
        classifications = classifier.classify_many(list(rows_by_ticker))
    else:
        classifications = {}
    sector_members: dict[str, list[dict]] = {}
    for row in rs_rows:
        ticker = str(row.get("ticker") or "").upper()
        sector = _classified_sector(ticker, classifications)
        sector_members.setdefault(sector, []).append(row)

    sector_avg_change: dict[str, float | None] = {}
    sector_avg_rs: dict[str, float | None] = {}
    for sector, rows in sector_members.items():
        changes = [_to_float(r.get("change_pct")) for r in rows]
        changes = [x for x in changes if x is not None]
        scores = [_to_float(r.get("rs_score")) for r in rows]
        scores = [x for x in scores if x is not None]
        sector_avg_change[sector] = sum(changes) / len(changes) if changes else None
        sector_avg_rs[sector] = sum(scores) / len(scores) if scores else None

    raw_context: dict[str, dict[str, float | str | None]] = {}
    raw_adjusted_scores: dict[str, float] = {}
    for ticker, row in rows_by_ticker.items():
        sector = _classified_sector(ticker, classifications)
        classification = classifications.get(ticker)
        change_pct = _to_float(row.get("change_pct"))
        rs_score = _to_float(row.get("rs_score")) or 50.0
        sector_change = sector_avg_change.get(sector)
        sector_rs = sector_avg_rs.get(sector)
        sector_relative_strength = (
            None if change_pct is None or sector_change is None else change_pct - sector_change
        )
        industry_relative_strength = (
            None if sector_rs is None else rs_score - sector_rs
        )
        sector_flow_score = _score_from_pct(
            None if sector_change is None or benchmark_change_pct is None
            else sector_change - benchmark_change_pct,
            multiplier=12.0,
        )
        raw_adjusted_rs_score = (
            rs_score
            + (sector_relative_strength or 0.0) * 4.0
            + (industry_relative_strength or 0.0) * 0.25
            + (sector_flow_score - 50.0) * 0.15
        )
        raw_adjusted_scores[ticker] = raw_adjusted_rs_score
        raw_context[ticker] = {
            "sector": sector,
            "industry": None if classification is None else classification.industry,
            "classification_source": None if classification is None else classification.source,
            "classification_confidence": (
                None if classification is None else round(classification.confidence, 2)
            ),
            "classification_review_needed": (
                None if classification is None else classification.classification_review_needed
            ),
            "sector_flow_score": round(sector_flow_score, 2),
            "sector_relative_strength": (
                None if sector_relative_strength is None
                else round(sector_relative_strength, 2)
            ),
            "industry_relative_strength": (
                None if industry_relative_strength is None
                else round(industry_relative_strength, 2)
            ),
            "raw_adjusted_rs_score": round(raw_adjusted_rs_score, 2),
        }
    normalized_scores = _percentile_scores(raw_adjusted_scores)
    for ticker, context in raw_context.items():
        context["adjusted_rs_score"] = normalized_scores.get(ticker, 50.0)
    return raw_context


def _latest_thesis_profiles_by_ticker(
    tickers: list[str],
    *,
    thesis_store: Any,
) -> dict[str, dict[str, Any]]:
    profiles: dict[str, dict[str, Any]] = {}
    for ticker in tickers:
        symbol = str(ticker or "").upper().strip()
        if not symbol:
            continue
        rows = thesis_store.latest(ticker=symbol, limit=1)
        if not rows:
            continue
        row = rows[0]
        thesis = row.get("thesis") if isinstance(row, dict) else None
        fundamentals = row.get("fundamentals") if isinstance(row, dict) else None
        if not isinstance(thesis, dict) or not isinstance(fundamentals, dict):
            continue
        profiles[symbol] = {
            "thesis_score": thesis.get("composite_score"),
            "thesis_confidence": thesis.get("confidence"),
            "thesis_recommendation": thesis.get("recommendation"),
            "thesis_eps_growth_ttm": fundamentals.get("eps_growth_ttm"),
        }
    return profiles


def _opportunity_alpha_fallback(
    rs_score: float | None,
    intraday_change_pct: float | None,
    volume_ratio: float | None,
    liquidity_score: float,
) -> float:
    rs_component = _clamp_score(rs_score if rs_score is not None else 50.0)
    trend_component = _score_from_pct(intraday_change_pct, multiplier=10.0)
    volume_component = _clamp_score(50.0 + ((volume_ratio or 1.0) - 1.0) * 25.0)
    return round(
        0.40 * rs_component
        + 0.30 * trend_component
        + 0.20 * volume_component
        + 0.10 * _clamp_score(liquidity_score),
        2,
    )


def _opportunity_rank_reasons(
    *,
    rs_rank: int | None,
    rs_delta_1d: int | None,
    volume_ratio: float | None,
    sector_relative_strength: float | None,
    alpha_score: float | None,
    alpha_fallback_score: float | None,
    catalyst_score: float,
) -> list[str]:
    reasons: list[str] = []
    if rs_rank is not None and rs_rank <= 10:
        reasons.append(f"RS rank #{rs_rank}")
    if rs_delta_1d is not None and abs(rs_delta_1d) >= 5:
        direction = "+" if rs_delta_1d > 0 else ""
        reasons.append(f"RS acceleration {direction}{rs_delta_1d}")
    if volume_ratio is not None and volume_ratio >= 1.5:
        reasons.append(f"Volume {volume_ratio:.1f}x")
    if sector_relative_strength is not None and abs(sector_relative_strength) >= 1.0:
        direction = "+" if sector_relative_strength > 0 else ""
        reasons.append(f"Industry-relative RS {direction}{sector_relative_strength:.1f}pct")
    if alpha_score is None and alpha_fallback_score is not None:
        reasons.append(f"Alpha fallback {alpha_fallback_score:.0f}")
    elif alpha_score is not None and alpha_score >= 60.0:
        reasons.append(f"Alpha score {alpha_score:.0f}")
    if catalyst_score >= 40.0:
        reasons.append(f"Catalyst score {catalyst_score:.0f}")
    return reasons


def _factor_values_from_evidence(row: Any) -> dict[str, float]:
    values = opportunity_factors_from_evidence(row, source="opportunity_engine")
    return {
        key: float(value)
        for key, value in values.items()
        if isinstance(value, (int, float))
    }


# ── I/O boundary steps ─────────────────────────────────────────────────────


def _load_account_context(runtime: OpportunityScorecardRuntime) -> dict[str, Any]:
    """Portfolio summary + broker cash → account value (fail-open to summary cash)."""
    port_summary = runtime.portfolio_service.get_portfolio_summary(refresh_prices=False)
    positions_value = float(port_summary.get("total_value") or 0.0)
    try:
        broker_balance = runtime.broker_agent.get_balance() or {}
        cash_available = float(broker_balance.get("cash_available") or 0.0)
    except Exception:
        cash_available = float(port_summary.get("cash_available") or 0.0)
    account_value = positions_value + cash_available
    if account_value <= 0:
        account_value = 45_000.0
    return {
        "port_summary": port_summary,
        "cash_available": cash_available,
        "account_value": account_value,
        "holdings": [p["ticker"] for p in port_summary.get("positions", [])],
    }


def _build_scorecard_seed_universe(
    runtime: OpportunityScorecardRuntime,
    account_context: dict[str, Any],
    diagnostics: dict[str, Any],
) -> dict[str, Any]:
    """Assemble universe inputs (watchlist/radar/dynamic-core/world-model) and seeds.

    Every optional source stays fail-open exactly as before; its outcome is now
    recorded in diagnostics["optional_sources"] instead of vanishing silently.
    """
    optional_sources = diagnostics.setdefault("optional_sources", {})
    holdings = account_context["holdings"]

    # watchlist.get_watchlist_tickers never existed; the old lazy import always
    # fail-opened to an empty list. Branch removed 2026-07-05, behavior identical.
    watchlist_tickers: list[str] = []
    optional_sources["watchlist"] = "removed_dead_branch"

    radar_results: list[dict] = []
    radar_tickers: list[str] = []
    market_mover_tickers: list[str] = []
    obscure_breakout_tickers: list[str] = []
    radar_started = perf_counter()
    try:
        from v3.agents.investment.alpha_radar import build_intraday_universe

        radar_universe = build_intraday_universe(watchlist_tickers)
        radar_results = runtime.alpha_radar_service.scan(universe=radar_universe, enrich=False)
        radar_tickers = [r["ticker"] for r in radar_results]
        known_tickers = {*(t.upper() for t in holdings), *(t.upper() for t in watchlist_tickers)}
        for row in radar_results:
            ticker = str(row.get("ticker") or "").upper()
            volume_ratio = float(
                row.get("intraday_volume_ratio") or row.get("volume_ratio") or 0.0
            )
            try:
                live_quote = runtime.price_service.get_current_price(ticker) or {}
                intraday_change = float(
                    live_quote.get("change_pct")
                    if live_quote.get("change_pct") is not None
                    else row.get("intraday_change_pct") or 0.0
                )
            except Exception:
                intraday_change = float(row.get("intraday_change_pct") or 0.0)
            entry_quality = float(row.get("entry_quality") or 0.0)
            if ticker and volume_ratio >= 1.5 and intraday_change > 0:
                market_mover_tickers.append(ticker)
            if (
                ticker
                and ticker not in known_tickers
                and volume_ratio >= 1.5
                and bool(row.get("has_catalyst"))
                and (bool(row.get("near_breakout")) or entry_quality >= 55.0)
            ):
                obscure_breakout_tickers.append(ticker)
        optional_sources["alpha_radar"] = "ok"
    except Exception:
        optional_sources["alpha_radar"] = "error"
    diagnostics["radar_scan_ms"] = int((perf_counter() - radar_started) * 1000)
    diagnostics["per_ticker_quote_count"] = (
        diagnostics.get("per_ticker_quote_count", 0) + len(radar_results)
    )

    dynamic_core_tickers: list[str] = []
    try:
        cached_dynamic_core = runtime.dynamic_core_selector.get_last_report() or {}
        selected_core = cached_dynamic_core.get("selected") or []
        score_rows = (
            cached_dynamic_core.get("scores")
            or cached_dynamic_core.get("score_rows")
            or []
        )
        if selected_core:
            dynamic_core_tickers = [str(t or "").upper() for t in selected_core]
        elif score_rows:
            dynamic_core_tickers = [
                str(row.get("ticker") or "").upper()
                for row in score_rows[:5]
            ]
        optional_sources["dynamic_core"] = "ok"
    except Exception:
        optional_sources["dynamic_core"] = "error"

    world_model_tickers: list[str] = []
    try:
        from v3.agents.investment.world_model_store import WorldModelStore
        wm_store = WorldModelStore()
        recent_events = wm_store.get_recent_interpreted_events(days=3) or []
        for evt in recent_events:
            world_model_tickers.extend(evt.get("affected_tickers") or [])
        world_model_tickers = list(dict.fromkeys(world_model_tickers))
        optional_sources["world_model"] = "ok"
    except Exception:
        optional_sources["world_model"] = "error"

    seeds = runtime.universe_builder.build(
        holdings=holdings,
        watchlist=watchlist_tickers,
        radar_tickers=radar_tickers,
        world_model_tickers=world_model_tickers,
        sympathy_tickers=[],
        dynamic_universe_tickers=list(EMOTION_DYNAMIC_UNIVERSE),
        dynamic_core_tickers=dynamic_core_tickers,
        market_mover_tickers=market_mover_tickers,
        obscure_breakout_tickers=obscure_breakout_tickers,
    )
    return {
        "seeds": seeds,
        "all_seed_tickers": [s.ticker for s in seeds],
        "radar_results": radar_results,
        "radar_by_ticker": {r["ticker"].upper(): r for r in radar_results},
    }


def _load_market_context(runtime: OpportunityScorecardRuntime, today: str) -> dict[str, Any]:
    """QQQ quote + 40d history → market regime and session state (fail-open Neutral)."""
    market_regime = "Neutral"
    qqq_change: float | None = None
    try:
        qqq_quote = runtime.price_service.get_current_price("QQQ") or {}
        qqq_change = float(qqq_quote.get("change_pct") or 0.0)
        start = (datetime.now(timezone.utc).date() - timedelta(days=40)).isoformat()
        history = runtime.price_service.get_price_range("QQQ", start, today) or []
        closes = [float(r["close"]) for r in history if r.get("close")]
        sma20 = sum(closes[-20:]) / 20 if len(closes) >= 20 else None
        current_qqq = float(qqq_quote.get("price") or qqq_quote.get("current_price") or 0.0)
        qqq_vs_sma20 = ((current_qqq - sma20) / sma20 * 100) if sma20 and sma20 > 0 else 0.0
        market_regime = derive_market_regime(qqq_change, qqq_vs_sma20)
    except Exception:
        pass
    return {
        "market_regime": market_regime,
        "qqq_change": qqq_change,
        "session_state": get_market_session(datetime.now(timezone.utc)),
    }


def _load_score_inputs(
    runtime: OpportunityScorecardRuntime,
    all_seed_tickers: list[str],
    market_context: dict[str, Any],
    diagnostics: dict[str, Any],
) -> dict[str, Any]:
    """RS analysis, sector context, thesis profiles, prior scorecards."""
    rs_results: dict = {"tickers": []}
    rs_started = perf_counter()
    try:
        rs_results = runtime.rs_engine.analyze(all_seed_tickers, include_5d=False, include_21d=True)
    except Exception:
        pass
    diagnostics["rs_analyze_ms"] = int((perf_counter() - rs_started) * 1000)

    try:
        prior_scorecards = runtime.scorecard_store.get_recent_scorecards(limit=5)
    except Exception:
        prior_scorecards = []
    return {
        "rs_by_ticker": {r["ticker"].upper(): r for r in rs_results.get("tickers", [])},
        "rs_rank_by_ticker": {
            r["ticker"].upper(): idx + 1
            for idx, r in enumerate(rs_results.get("tickers", []))
        },
        "dynamic_context_by_ticker": _build_dynamic_opportunity_context(
            rs_results.get("tickers", []),
            benchmark_change_pct=market_context["qqq_change"],
            classifier=runtime.security_classifier,
        ),
        "thesis_profiles_by_ticker": _latest_thesis_profiles_by_ticker(
            all_seed_tickers, thesis_store=runtime.thesis_store
        ),
        "prior_scorecards": prior_scorecards,
    }


def _build_evidence_records(
    runtime: OpportunityScorecardRuntime,
    seed_context: dict[str, Any],
    score_inputs: dict[str, Any],
    account_context: dict[str, Any],
    market_context: dict[str, Any],
) -> tuple[list[OpportunityEvidence], dict[str, OpportunityEvidence]]:
    """Map per-seed inputs to OpportunityEvidence. Writes nothing.

    Still quotes entry price per seed through runtime.price_service; batching
    that call is deferred until diagnostics prove it matters (spec slice 4).
    """
    account_value = account_context["account_value"]
    market_regime = market_context["market_regime"]
    session_state = market_context["session_state"]
    rs_by_ticker = score_inputs["rs_by_ticker"]
    rs_rank_by_ticker = score_inputs["rs_rank_by_ticker"]
    dynamic_context_by_ticker = score_inputs["dynamic_context_by_ticker"]
    thesis_profiles_by_ticker = score_inputs["thesis_profiles_by_ticker"]
    prior_scorecards = score_inputs["prior_scorecards"]
    radar_by_ticker = seed_context["radar_by_ticker"]
    held_tickers = {
        p["ticker"].upper(): p
        for p in account_context["port_summary"].get("positions", [])
    }

    evidence_records: list[OpportunityEvidence] = []
    evidence_by_ticker: dict[str, OpportunityEvidence] = {}

    for seed in seed_context["seeds"]:
        t = seed.ticker
        rs = rs_by_ticker.get(t, {})
        radar = radar_by_ticker.get(t, {})
        dynamic_context = dynamic_context_by_ticker.get(t, {})
        thesis_profile = thesis_profiles_by_ticker.get(t, {})
        pos = held_tickers.get(t, {})

        if pos:
            core_tickers = {"QQQ", "NVDA", "META", "MSFT", "GOOGL"}
            portfolio_role = "core_holding" if t in core_tickers else "active_holding"
            position_value = float(pos.get("current_value") or 0.0)
            current_weight_pct = position_value / account_value if account_value > 0 else 0.0
        else:
            portfolio_role = "new_candidate"
            current_weight_pct = 0.0

        radar_score = float(radar.get("score", 0.0)) if radar else 0.0
        has_catalyst = bool(radar.get("has_catalyst", False))
        catalyst_score = radar_score if has_catalyst else min(radar_score, 30.0)
        avg_dollar_volume: float | None = radar.get("avg_dollar_volume") or None
        entry_price = _opportunity_entry_price(t, radar, price_service=runtime.price_service)
        stop_price = _opportunity_stop_price(radar, entry_price)
        entry_state = _opportunity_entry_state(radar, rs.get("rs_status"), has_catalyst)
        rs_rank = rs_rank_by_ticker.get(t)
        rs_score = float(rs.get("rs_score") or 50.0)
        intraday_change_pct = _to_float(radar.get("intraday_change_pct"))
        if intraday_change_pct is None:
            intraday_change_pct = _to_float(rs.get("change_pct"))
        volume_ratio = _to_float(
            radar.get("intraday_volume_ratio")
            or radar.get("volume_ratio")
            or rs.get("volume_ratio")
        )
        liquidity_score = min(100.0, max(0.0, radar_score if radar else 50.0))
        alpha_fallback_score = _opportunity_alpha_fallback(
            rs_score,
            intraday_change_pct,
            volume_ratio,
            liquidity_score,
        )
        rank_deltas = _rank_deltas_for(t, rs_rank, prior_scorecards)
        sector_relative_strength = _to_float(dynamic_context.get("sector_relative_strength"))

        ev = OpportunityEvidence(
            ticker=t,
            sources=list(seed.sources),
            portfolio_role=portfolio_role,
            holding_horizon=(
                "months" if portfolio_role == "core_holding"
                else "weeks" if portfolio_role == "active_holding"
                else "not_held"
            ),
            current_weight_pct=current_weight_pct,
            market_regime=market_regime,
            session_state=session_state,
            rs_rank=rs_rank,
            rs_class=rs.get("rs_status", "neutral"),
            rs_score=rs_score,
            trend_1w_pct=intraday_change_pct,
            trend_1m_pct=None,
            planner_label="unavailable",
            entry_state=entry_state,
            alpha_score=radar_score if radar else None,
            prediction_confidence=radar.get("prediction_confidence") if radar else None,
            catalyst_score=catalyst_score,
            catalyst_freshness_hours=None,
            catalyst_type="technical" if has_catalyst else "none",
            event_ids=[],
            liquidity_score=liquidity_score,
            avg_dollar_volume=avg_dollar_volume,
            volatility_score=50.0,
            entry_price=entry_price,
            stop_price=stop_price,
            sector=dynamic_context.get("sector"),  # type: ignore[arg-type]
            industry=dynamic_context.get("industry"),  # type: ignore[arg-type]
            classification_source=dynamic_context.get("classification_source"),  # type: ignore[arg-type]
            classification_confidence=_to_float(dynamic_context.get("classification_confidence")),
            classification_review_needed=bool(dynamic_context.get("classification_review_needed")),
            sector_flow_score=_to_float(dynamic_context.get("sector_flow_score")),
            sector_relative_strength=sector_relative_strength,
            industry_relative_strength=_to_float(dynamic_context.get("industry_relative_strength")),
            adjusted_rs_score=_to_float(dynamic_context.get("adjusted_rs_score")),
            rs_delta_1d=rank_deltas.get("rs_delta_1d"),
            rs_delta_3d=rank_deltas.get("rs_delta_3d"),
            rs_delta_5d=rank_deltas.get("rs_delta_5d"),
            return_21d=_to_float(rs.get("ticker_return_21d")),
            alpha_fallback_score=alpha_fallback_score,
            thesis_score=_to_float(thesis_profile.get("thesis_score")),
            thesis_confidence=_to_float(thesis_profile.get("thesis_confidence")),
            thesis_recommendation=thesis_profile.get("thesis_recommendation")
            if isinstance(thesis_profile.get("thesis_recommendation"), str)
            else None,
            thesis_eps_growth_ttm=_to_float(thesis_profile.get("thesis_eps_growth_ttm")),
            rank_reason=_opportunity_rank_reasons(
                rs_rank=rs_rank,
                rs_delta_1d=rank_deltas.get("rs_delta_1d"),
                volume_ratio=volume_ratio,
                sector_relative_strength=sector_relative_strength,
                alpha_score=radar_score if radar else None,
                alpha_fallback_score=alpha_fallback_score,
                catalyst_score=catalyst_score,
            ),
        )
        evidence_records.append(ev)
        evidence_by_ticker[t] = ev

    return evidence_records, evidence_by_ticker


def _persist_scorecard_outputs(
    runtime: OpportunityScorecardRuntime,
    scorecard: Any,
    evidence_records: list[OpportunityEvidence],
    evidence_by_ticker: dict[str, OpportunityEvidence],
    *,
    today: str,
    account_context: dict[str, Any],
    market_context: dict[str, Any],
    seed_context: dict[str, Any],
    diagnostics: dict[str, Any],
) -> None:
    """Factor registry, scorecard store, current-universe artifact, layered shadow."""
    account_value = account_context["account_value"]
    cash_available = account_context["cash_available"]
    for evidence in evidence_records:
        factors = _factor_values_from_evidence(evidence)
        try:
            runtime.factor_registry_store.save(
                as_of=today,
                ticker=evidence.ticker,
                source="opportunity_engine",
                factor_values=factors,
                context={
                    "market_regime": market_context["market_regime"],
                    "session_state": market_context["session_state"],
                    "account_value": account_value,
                    "cash_available": cash_available,
                },
            )
        except Exception:
            pass

    try:
        runtime.scorecard_store.save(scorecard, evidence_by_ticker)
    except Exception:
        pass

    runtime.write_current_universe_artifact(
        price_panel_request_tickers=seed_context["all_seed_tickers"],
        quote_available_tickers=[],
        scorecard_tickers=[evidence.ticker for evidence in evidence_records],
        shadow_live_tickers=runtime.current_universe_seen_tickers("shadow_live_seen"),
    )

    optional_sources = diagnostics.setdefault("optional_sources", {})
    try:
        from v3.agents.investment.layered_opportunity_shadow import (
            build_shadow_pipeline_snapshot,
        )
        build_shadow_pipeline_snapshot(
            evidence_records=evidence_records,
            account_context={
                "account_value": account_value,
                "cash_available": cash_available,
                "as_of": today,
            },
            radar_by_ticker=seed_context["radar_by_ticker"],
        )
        optional_sources["layered_shadow"] = "ok"
    except Exception:
        optional_sources["layered_shadow"] = "error"


def build_opportunity_scorecard(
    date: str | None = None,
    refresh: bool = False,
    *,
    runtime: OpportunityScorecardRuntime,
) -> dict:
    global _scorecard_cache

    if not refresh and date is None and _scorecard_cache is not None:
        cached_at, cached_data = _scorecard_cache
        if time.time() - cached_at < _SCORECARD_CACHE_TTL:
            return cached_data

    if not refresh:
        stored = runtime.scorecard_store.get_latest(date)
        if stored:
            stored_date = date or stored.get("as_of")
            stored_candidates = runtime.scorecard_store.get_candidates(stored_date)
            scorecard = runtime.attach_thesis_previews(
                stored,
                stored_candidates=stored_candidates,
            )
            return {
                "scorecard": scorecard,
                "candidate_count": len(stored_candidates),
                "generated_at": scorecard.get("generated_at", ""),
                "source": "db",
            }

    build_started = perf_counter()
    diagnostics: dict[str, Any] = {"optional_sources": {}, "per_ticker_quote_count": 0}
    today = datetime.now(timezone.utc).date().isoformat()

    account_context = _load_account_context(runtime)
    seed_context = _build_scorecard_seed_universe(runtime, account_context, diagnostics)
    market_context = _load_market_context(runtime, today)
    score_inputs = _load_score_inputs(
        runtime, seed_context["all_seed_tickers"], market_context, diagnostics
    )
    evidence_records, evidence_by_ticker = _build_evidence_records(
        runtime, seed_context, score_inputs, account_context, market_context
    )
    diagnostics["per_ticker_quote_count"] += len(seed_context["seeds"])

    account_value = account_context["account_value"]
    cash_available = account_context["cash_available"]
    market_regime = market_context["market_regime"]
    if evidence_records:
        scorecard = runtime.opportunity_grader.grade(
            evidence_records,
            {
                "account_value": account_value,
                "cash_available": cash_available,
                "as_of": today,
            },
        )
    else:
        scorecard = OpportunityScorecard(
            as_of=today,
            generated_at=datetime.now(timezone.utc).isoformat(),
            account_value=account_value,
            market_regime=market_regime,
            session_state=market_context["session_state"],
            day_verdict="watch_day",
            top_action=None,
            s_opportunities=[],
            a_opportunities=[],
            b_opportunities=[],
            c_watch=[],
            full_candidate_count=0,
            selected_count=0,
            rejected_count=0,
            universe_sources={},
            rs_ranking=[],
            rules_fired=[],
            capital_mode=(
                "capital_preservation" if market_regime == "Risk Off" else "normal"
            ),
            max_probe_size_pct=0.005 if market_regime == "Risk Off" else 0.02,
            sector_flow={},
            rotation_report={},
            portfolio_actions=[],
            holding_decisions=[],
            cash_available=round(cash_available, 2),
        )

    _persist_scorecard_outputs(
        runtime,
        scorecard,
        evidence_records,
        evidence_by_ticker,
        today=today,
        account_context=account_context,
        market_context=market_context,
        seed_context=seed_context,
        diagnostics=diagnostics,
    )

    scorecard_dict = runtime.attach_thesis_previews(
        _dc.asdict(scorecard),
        evidence_by_ticker=evidence_by_ticker,
    )
    diagnostics["scorecard_build_ms"] = int((perf_counter() - build_started) * 1000)
    result = {
        "scorecard": scorecard_dict,
        "candidate_count": len(evidence_records),
        "generated_at": scorecard.generated_at,
        "source": "live",
        "diagnostics": diagnostics,
    }
    _scorecard_cache = (time.time(), result)
    return result
