"""
Scenario-based tests for MorningTradePlanner.

Each test exercises a specific hard gate or scoring path without any I/O.
All inputs are constructed in-process using ProbeSnapshot and state_models.
"""
from __future__ import annotations

import pytest

from mypeice.agents.investment.morning_trade_planner import MorningTradePlanner
from mypeice.agents.investment.state_models import (
    PortfolioWorldState,
    ProbeSnapshot,
    TickerStage,
    TickerWorldState,
)

AS_OF = "2026-06-02"
PLANNER = MorningTradePlanner()


# ── Helpers ────────────────────────────────────────────────────────────────────

def _snap(probe: str, ticker: str, data: dict, available: bool = True) -> ProbeSnapshot:
    return ProbeSnapshot(probe_name=probe, ticker=ticker, as_of=AS_OF,
                         data=data, available=available)


def _ticker_state(
    ticker: str,
    stage: TickerStage,
    *,
    role: str = "watchlist",
    confidence: float = 0.75,
    missing: list[str] | None = None,
) -> TickerWorldState:
    return TickerWorldState(
        ticker=ticker,
        as_of=AS_OF,
        stage=stage,
        dominant_drivers=["test_driver"],
        supporting_drivers=[],
        conflicting_drivers=[],
        missing_probes=missing or [],
        confidence=confidence,
        explanation="test",
        risk_flags=[],
        portfolio_role=role,
    )


def _portfolio(heat: float = 0.2, budget: float = 0.18) -> PortfolioWorldState:
    return PortfolioWorldState(
        as_of=AS_OF,
        market_regime="risk_on",
        portfolio_heat=heat,
        core_holdings_health="healthy",
        crowding_risk="low",
        gross_add_risk_budget=budget,
        top_watchouts=[],
        best_add_candidates=[],
    )


def _base_probes(ticker: str, *, vol_ratio: float = 1.3, pv_confirm: bool = True,
                 pre_event: bool = False, freshness: str = "stale",
                 gap: float = 0.0, intraday_ext: bool = False,
                 pressure: str = "neutral") -> dict:
    return {
        "price": _snap("price_sensor", ticker, {
            "above_20dma": True, "above_50dma": True,
            "ret_20d": 0.06, "ret_5d": 0.03,
            "breakout_state": "neutral", "compression_state": "normal",
            "distance_to_20d_high_pct": -0.04,
        }),
        "flow": _snap("flow_sensor", ticker, {
            "volume_ratio_1d": vol_ratio,
            "price_volume_confirmation": pv_confirm,
            "gap_strength": gap,
            "intraday_extension_risk": intraday_ext,
            "volume_ratio_5d": 1.1,
        }),
        "expectation": _snap("expectation_sensor", ticker, {
            "pre_event_window_active": pre_event,
            "post_earnings_drift_window": False,
            "expectation_pressure": pressure,
        }),
        "event": _snap("event_sensor", ticker, {
            "active_events": [], "event_freshness": freshness,
        }),
        "portfolio_context": _snap("portfolio_context_sensor", ticker, {
            "can_add_risk": True, "must_reduce_risk": False,
            "is_core_holding": False, "pnl_cushion_pct": 10.0,
            "position_role": "watchlist", "current_weight": 0.05,
        }),
        "macro": _snap("macro_sensor", "QQQ", {
            "macro_regime": "risk_on", "days_to_fomc": 30, "days_to_cpi": 15,
            "yield_headwind_flag": False,
        }),
    }


# ── Scenario 1: no-trade day on macro headwind ─────────────────────────────────

def test_macro_headwind_blocks_non_core() -> None:
    """Macro headwind should block all non-core tickers → no_trade_day."""
    ts = _ticker_state("AAPL", TickerStage.CONFIRMATION, role="watchlist")
    probes = _base_probes("AAPL")
    result = PLANNER.plan(
        ticker_states=[ts],
        portfolio_state=_portfolio(),
        probes_by_ticker={"AAPL": probes},
        macro_stance="headwind",
    )
    assert result.day_verdict == "no_trade_day"
    assert len(result.blocked_candidates) == 1
    assert "macro_headwind_non_core" in result.blocked_candidates[0].why_not_now


def test_macro_headwind_does_not_block_core() -> None:
    """Core positions are not hard-blocked by macro headwind."""
    ts = _ticker_state("NVDA", TickerStage.CONFIRMATION, role="core")
    probes = _base_probes("NVDA")
    result = PLANNER.plan(
        ticker_states=[ts],
        portfolio_state=_portfolio(),
        probes_by_ticker={"NVDA": probes},
        macro_stance="headwind",
    )
    # Core ticker in confirmation with good liquidity should still rank (even if penalized)
    assert result.day_verdict != "no_trade_day" or result.watch_only_candidates


# ── Scenario 2: confirmation beats anticipation ────────────────────────────────

def test_confirmation_ranks_above_anticipation() -> None:
    """Confirmation stage should outscore anticipation stage, all else equal."""
    ts_conf = _ticker_state("MSFT", TickerStage.CONFIRMATION)
    ts_anti = _ticker_state("GOOGL", TickerStage.ANTICIPATION)
    probes_conf = _base_probes("MSFT")
    probes_anti = _base_probes("GOOGL")

    result = PLANNER.plan(
        ticker_states=[ts_anti, ts_conf],  # shuffled order intentionally
        portfolio_state=_portfolio(),
        probes_by_ticker={"MSFT": probes_conf, "GOOGL": probes_anti},
        macro_stance="tailwind",
    )
    assert result.ranked_candidates, "Expected at least one long_candidate"
    tickers = [c.ticker for c in result.ranked_candidates]
    if "MSFT" in tickers and "GOOGL" in tickers:
        msft_idx = tickers.index("MSFT")
        googl_idx = tickers.index("GOOGL")
        assert msft_idx < googl_idx, "Confirmation should rank above anticipation"


# ── Scenario 3: extension gets blocked ────────────────────────────────────────

def test_extension_without_fresh_catalyst_is_blocked() -> None:
    """Extension stage with no pre_event catalyst → avoid."""
    ts = _ticker_state("TSLA", TickerStage.EXTENSION)
    probes = _base_probes("TSLA", pre_event=False)
    result = PLANNER.plan(
        ticker_states=[ts],
        portfolio_state=_portfolio(),
        probes_by_ticker={"TSLA": probes},
        macro_stance="tailwind",
    )
    assert result.day_verdict in ("no_trade_day", "watch_only_day")
    assert any(c.ticker == "TSLA" for c in result.blocked_candidates)
    blocked = next(c for c in result.blocked_candidates if c.ticker == "TSLA")
    assert "extension_risk_no_fresh_confirmation" in blocked.why_not_now


# ── Scenario 4: repair gets blocked ───────────────────────────────────────────

def test_repair_stage_is_always_blocked() -> None:
    """Repair stage triggers the hardest gate regardless of other signals."""
    ts = _ticker_state("META", TickerStage.REPAIR, role="core")
    probes = _base_probes("META", vol_ratio=2.0, freshness="fresh")
    result = PLANNER.plan(
        ticker_states=[ts],
        portfolio_state=_portfolio(),
        probes_by_ticker={"META": probes},
        macro_stance="tailwind",
    )
    assert result.day_verdict == "no_trade_day"
    blocked = next(c for c in result.blocked_candidates if c.ticker == "META")
    assert "stage_is_repair" in blocked.why_not_now
    assert blocked.setup_score == 0.0


def test_exhaustion_stage_is_blocked() -> None:
    """Exhaustion stage triggers avoid gate."""
    ts = _ticker_state("AMD", TickerStage.EXHAUSTION)
    probes = _base_probes("AMD")
    result = PLANNER.plan(
        ticker_states=[ts],
        portfolio_state=_portfolio(),
        probes_by_ticker={"AMD": probes},
        macro_stance="neutral",
    )
    blocked = next(c for c in result.blocked_candidates if c.ticker == "AMD")
    assert "stage_is_exhaustion" in blocked.why_not_now


# ── Scenario 5: low liquidity gets blocked ────────────────────────────────────

def test_low_liquidity_is_blocked() -> None:
    """Volume ratio below threshold → avoid."""
    ts = _ticker_state("THIN", TickerStage.CONFIRMATION)
    probes = _base_probes("THIN", vol_ratio=0.4, pv_confirm=False)
    result = PLANNER.plan(
        ticker_states=[ts],
        portfolio_state=_portfolio(),
        probes_by_ticker={"THIN": probes},
        macro_stance="tailwind",
    )
    blocked = next(c for c in result.blocked_candidates if c.ticker == "THIN")
    assert "low_liquidity" in blocked.why_not_now


# ── Scenario 6: portfolio heat suppresses new risk ────────────────────────────

def test_high_portfolio_heat_blocks_non_core() -> None:
    """Portfolio heat >= 0.65 blocks non-core tickers."""
    ts = _ticker_state("CRM", TickerStage.CONFIRMATION, role="watchlist")
    probes = _base_probes("CRM")
    result = PLANNER.plan(
        ticker_states=[ts],
        portfolio_state=_portfolio(heat=0.70),
        probes_by_ticker={"CRM": probes},
        macro_stance="neutral",
    )
    blocked = next(c for c in result.blocked_candidates if c.ticker == "CRM")
    assert "portfolio_heat_too_high" in blocked.why_not_now


def test_elevated_heat_applies_score_penalty_but_does_not_block() -> None:
    """Heat in 0.45–0.65 range penalises score but doesn't hard-block."""
    ts_low_heat = _ticker_state("AAPL", TickerStage.CONFIRMATION)
    ts_high_heat = _ticker_state("AAPL", TickerStage.CONFIRMATION)
    probes = _base_probes("AAPL", vol_ratio=1.5, freshness="fresh")

    result_low = PLANNER.plan(
        ticker_states=[ts_low_heat],
        portfolio_state=_portfolio(heat=0.20),
        probes_by_ticker={"AAPL": probes},
        macro_stance="tailwind",
    )
    result_high = PLANNER.plan(
        ticker_states=[ts_high_heat],
        portfolio_state=_portfolio(heat=0.50),
        probes_by_ticker={"AAPL": probes},
        macro_stance="tailwind",
    )
    low_score = (result_low.ranked_candidates or result_low.watch_only_candidates)[0].setup_score
    high_score = (result_high.ranked_candidates or result_high.watch_only_candidates)[0].setup_score
    assert low_score > high_score, "High heat should lower setup score"


# ── Scenario 7: missing critical probes ───────────────────────────────────────

def test_missing_price_probe_blocks_setup() -> None:
    """Missing price_sensor in missing_probes triggers avoid."""
    ts = _ticker_state("FAIL", TickerStage.ANTICIPATION, missing=["price_sensor"])
    probes = _base_probes("FAIL")
    result = PLANNER.plan(
        ticker_states=[ts],
        portfolio_state=_portfolio(),
        probes_by_ticker={"FAIL": probes},
        macro_stance="neutral",
    )
    blocked = next(c for c in result.blocked_candidates if c.ticker == "FAIL")
    assert any("missing_critical_probes" in r for r in blocked.why_not_now)


# ── API schema stability ───────────────────────────────────────────────────────

def test_result_has_required_fields() -> None:
    """MorningTradeBoardResult always has the expected top-level fields."""
    ts = _ticker_state("AMZN", TickerStage.CONFIRMATION)
    probes = _base_probes("AMZN")
    result = PLANNER.plan(
        ticker_states=[ts],
        portfolio_state=_portfolio(),
        probes_by_ticker={"AMZN": probes},
        macro_stance="tailwind",
    )
    assert hasattr(result, "as_of")
    assert hasattr(result, "day_verdict")
    assert hasattr(result, "ranked_candidates")
    assert hasattr(result, "watch_only_candidates")
    assert hasattr(result, "blocked_candidates")
    assert hasattr(result, "macro_context")
    assert hasattr(result, "portfolio_heat")
    assert hasattr(result, "missing_probes_summary")
    assert result.day_verdict in (
        "trade_candidate_available", "watch_only_day", "no_trade_day"
    )


def test_empty_universe_returns_no_trade_day() -> None:
    """Empty ticker list → no_trade_day with empty candidate lists."""
    result = PLANNER.plan(
        ticker_states=[],
        portfolio_state=_portfolio(),
        probes_by_ticker={},
        macro_stance="neutral",
    )
    assert result.day_verdict == "no_trade_day"
    assert result.ranked_candidates == []
    assert result.watch_only_candidates == []
    assert result.blocked_candidates == []


def test_candidate_setup_has_required_fields() -> None:
    """CandidateSetup always exposes all output contract fields."""
    ts = _ticker_state("GOOG", TickerStage.CONFIRMATION)
    probes = _base_probes("GOOG")
    result = PLANNER.plan(
        ticker_states=[ts],
        portfolio_state=_portfolio(),
        probes_by_ticker={"GOOG": probes},
        macro_stance="tailwind",
    )
    all_candidates = (
        result.ranked_candidates + result.watch_only_candidates + result.blocked_candidates
    )
    assert all_candidates, "Expected at least one candidate"
    c = all_candidates[0]
    assert hasattr(c, "ticker")
    assert hasattr(c, "setup_label")
    assert hasattr(c, "entry_bias")
    assert hasattr(c, "invalidates_if")
    assert hasattr(c, "why_now")
    assert hasattr(c, "why_not_now")
    assert hasattr(c, "confidence")
    assert hasattr(c, "risk_level")
    assert hasattr(c, "needs_market_open_confirmation")
    assert hasattr(c, "setup_score")
    assert c.setup_label in ("long_candidate", "watch_only", "avoid")
    assert c.entry_bias in ("immediate", "wait_open", "wait_confirmation", "no_entry")
    assert c.risk_level in ("low", "medium", "high")
    assert 0.0 <= c.confidence <= 1.0
    assert 0.0 <= c.setup_score <= 1.0
