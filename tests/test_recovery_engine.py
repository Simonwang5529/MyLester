"""Tests for Recovery Engine V2.

Coverage:
- Schema and output structure
- Drawdown eligibility filter
- Decline classification (panic, event_driven, macro, gradual)
- Recovery states: FALSE_BOUNCE, EARLY_RECOVERY, CONFIRMED_RECOVERY,
  OVEREXTENDED_RECOVERY, NO_TRADE
- Score ordering: recovering > declining
- Signal-level assertions: repair, volume_character, pace_change
- Risk signal
- Validation metadata
"""
from __future__ import annotations

from typing import Any

from mypeice.agents.investment.recovery_engine import (
    MINIMUM_DRAWDOWN_PCT,
    VALIDATION_HORIZONS,
    RecoveryEngine,
    RecoveryEngineWeights,
)


# ── stubs ─────────────────────────────────────────────────────────────────────

class StubPriceService:
    def __init__(self, rows: dict[str, list[dict[str, Any]]]) -> None:
        self._rows = rows

    def get_price_range(self, ticker: str, start: str, end: str) -> list[dict[str, Any]]:
        return self._rows.get(str(ticker).upper(), [])


def _row(
    close: float,
    *,
    open_: float | None = None,
    high: float | None = None,
    low: float | None = None,
    volume: float = 1_000_000,
) -> dict[str, Any]:
    o = open_ if open_ is not None else close * 0.995
    h = high if high is not None else close * 1.003
    lo = low if low is not None else o * 0.997
    return {"open": o, "high": h, "low": lo, "close": close, "volume": volume}


def _spy_rows(days: int = 25, drift: float = 0.001) -> list[dict[str, Any]]:
    rows, price = [], 450.0
    for _ in range(days):
        price *= 1 + drift
        rows.append(_row(price, volume=50_000_000))
    return rows


def _spy_declining(days: int = 25, drop_pct: float = 0.008) -> list[dict[str, Any]]:
    rows, price = [], 450.0
    for _ in range(days):
        price *= 1 - drop_pct
        rows.append(_row(price, volume=55_000_000))
    return rows


def _declining_then_recovering(
    drop_days: int = 15,
    drop_pct: float = 0.015,
    recovery_days: int = 5,
    recovery_pct: float = 0.012,
    start: float = 100.0,
    drop_volume: float = 1_200_000,
    recovery_volume: float = 900_000,
) -> list[dict[str, Any]]:
    rows, price = [], start
    for _ in range(drop_days):
        price *= 1 - drop_pct
        rows.append(_row(price, volume=drop_volume))
    for _ in range(recovery_days):
        price *= 1 + recovery_pct
        rows.append(_row(price, volume=recovery_volume))
    return rows


def _pure_decline(
    days: int = 20,
    drop_pct: float = 0.015,
    start: float = 100.0,
) -> list[dict[str, Any]]:
    rows, price = [], start
    for _ in range(days):
        price *= 1 - drop_pct
        rows.append(_row(price, volume=1_300_000))
    return rows


def _with_single_gap_down(
    pre_days: int = 5,
    gap_pct: float = 0.12,
    post_days: int = 15,
    post_drop_pct: float = 0.005,
    start: float = 100.0,
) -> list[dict[str, Any]]:
    """Simulate an earnings-style gap-down event."""
    rows, price = [], start
    for _ in range(pre_days):
        price *= 1.001
        rows.append(_row(price, volume=800_000))
    price *= 1 - gap_pct
    rows.append(_row(price, volume=3_000_000))  # high volume gap-down
    for _ in range(post_days):
        price *= 1 - post_drop_pct
        rows.append(_row(price, volume=1_100_000))
    return rows


def _panic_crash(
    pre_days: int = 10,
    crash_days: int = 5,
    crash_pct: float = 0.035,
    post_days: int = 5,
    start: float = 100.0,
) -> list[dict[str, Any]]:
    """Simulate a rapid panic selloff: fast decline + volume spike."""
    rows, price = [], start
    for _ in range(pre_days):
        price *= 1.001
        rows.append(_row(price, volume=800_000))
    for _ in range(crash_days):
        price *= 1 - crash_pct
        rows.append(_row(price, volume=2_800_000))  # panic volume
    for _ in range(post_days):
        price *= 1 + 0.005
        rows.append(_row(price, volume=1_000_000))
    return rows


def _barely_down(days: int = 20, drop_pct: float = 0.001, start: float = 100.0) -> list[dict[str, Any]]:
    """Name that barely pulled back — below the eligibility threshold."""
    rows, price = [], start
    for _ in range(days):
        price *= 1 - drop_pct
        rows.append(_row(price, volume=1_000_000))
    return rows


def _false_bounce_pattern(start: float = 100.0) -> list[dict[str, Any]]:
    """Decline, then 1-day bounce with weak close (upper wick), then resume."""
    rows, price = [], start
    for _ in range(12):
        price *= 0.985
        rows.append(_row(price, volume=1_200_000))
    # 1-day bounce: opens at low, closes near low of range (weak close)
    day_open = price * 1.01
    day_high = price * 1.025
    day_close = price * 1.003  # closed near the bottom of the day range
    rows.append(_row(day_close, open_=day_open, high=day_high, low=price * 0.998, volume=2_500_000))
    return rows


def _already_recovered(start: float = 100.0) -> list[dict[str, Any]]:
    """Sharp decline followed by almost full recovery — overextended."""
    rows, price = [], start
    for _ in range(10):
        price *= 0.98
        rows.append(_row(price, volume=1_300_000))
    for _ in range(10):
        price *= 1.019
        rows.append(_row(price, volume=900_000))
    return rows


# ── schema ────────────────────────────────────────────────────────────────────

def test_output_schema_v2() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "AAPL": _declining_then_recovering()})
    result = RecoveryEngine(svc).analyze_many(["AAPL"])
    assert result["version"] == "v2"
    assert result["validation_horizons"] == VALIDATION_HORIZONS
    assert "validation_note" in result
    assert "validation_gate" in result
    assert result["count"] == 1
    row = result["candidates"][0]
    for key in ("ticker", "score", "status", "eligible", "drawdown",
                "decline_classification", "repair", "volume_character",
                "pace_change", "risk", "explanation", "llm_explanation_input"):
        assert key in row, f"missing key: {key}"


def test_empty_tickers() -> None:
    result = RecoveryEngine(StubPriceService({})).analyze_many([])
    assert result["count"] == 0
    assert result["version"] == "v2"


def test_deduplication() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "X": _declining_then_recovering()})
    result = RecoveryEngine(svc).analyze_many(["X", "x", "X"])
    assert result["count"] == 1


def test_as_of_forwarded() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "X": _declining_then_recovering()})
    result = RecoveryEngine(svc).analyze_many(["X"], as_of="2026-01-15")
    assert result["as_of"] == "2026-01-15"


# ── eligibility filter ────────────────────────────────────────────────────────

def test_barely_down_is_ineligible() -> None:
    """Name below MINIMUM_DRAWDOWN_PCT must return eligible=False, NO_TRADE."""
    svc = StubPriceService({"SPY": _spy_rows(), "FLAT": _barely_down()})
    result = RecoveryEngine(svc).analyze_many(["FLAT"])
    row = result["candidates"][0]
    assert row["eligible"] is False
    assert row["status"] == "NO_TRADE"
    assert "insufficient_drawdown" in row["ineligible_reason"]


def test_deep_decline_is_eligible() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "DEEP": _pure_decline(days=20, drop_pct=0.025)})
    result = RecoveryEngine(svc).analyze_many(["DEEP"])
    assert result["candidates"][0]["eligible"] is True


def test_eligibility_threshold_respected() -> None:
    """Custom minimum_drawdown_pct is applied."""
    svc = StubPriceService({"SPY": _spy_rows(), "X": _pure_decline(days=8, drop_pct=0.008)})
    # Default would let this through (it's ~6% down); raise the bar to 20%
    engine = RecoveryEngine(svc, minimum_drawdown_pct=0.20)
    row = engine.analyze_many(["X"])["candidates"][0]
    assert row["eligible"] is False


# ── decline classification ────────────────────────────────────────────────────

def test_panic_origin_detected() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "CRASH": _panic_crash()})
    result = RecoveryEngine(svc).analyze_many(["CRASH"])
    origin = result["candidates"][0]["decline_classification"]["origin"]
    assert origin == "panic"


def test_event_driven_origin_detected() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "EARNER": _with_single_gap_down(gap_pct=0.14)})
    result = RecoveryEngine(svc).analyze_many(["EARNER"])
    row = result["candidates"][0]
    if row["eligible"]:
        origin = row["decline_classification"]["origin"]
        assert origin == "event_driven"


def test_macro_origin_when_correlated_with_benchmark() -> None:
    """Name declines in lockstep with SPY → macro classification."""
    # Build SPY and name with nearly identical declining paths
    spy_rows = []
    name_rows = []
    price_spy, price_name = 450.0, 100.0
    for _ in range(25):
        price_spy *= 0.990
        price_name *= 0.990
        spy_rows.append(_row(price_spy, volume=50_000_000))
        name_rows.append(_row(price_name, volume=1_000_000))
    svc = StubPriceService({"SPY": spy_rows, "NAME": name_rows})
    result = RecoveryEngine(svc).analyze_many(["NAME"])
    row = result["candidates"][0]
    if row["eligible"]:
        origin = row["decline_classification"]["origin"]
        assert origin == "macro"


def test_decline_classification_has_confidence_and_evidence() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "X": _panic_crash()})
    result = RecoveryEngine(svc).analyze_many(["X"])
    row = result["candidates"][0]
    if row["eligible"]:
        dc = row["decline_classification"]
        assert "confidence" in dc
        assert "evidence" in dc
        assert isinstance(dc["evidence"], list)
        assert 0.0 <= dc["confidence"] <= 1.0


# ── recovery states ───────────────────────────────────────────────────────────

def test_pure_decline_is_no_trade() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "FALLING": _pure_decline(days=20)})
    result = RecoveryEngine(svc).analyze_many(["FALLING"])
    row = result["candidates"][0]
    assert row["status"] == "NO_TRADE"


def test_false_bounce_classified() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "FB": _false_bounce_pattern()})
    result = RecoveryEngine(svc).analyze_many(["FB"])
    row = result["candidates"][0]
    if row["eligible"]:
        # A 1-day bounce with weak close should be FALSE_BOUNCE or NO_TRADE
        assert row["status"] in {"FALSE_BOUNCE", "NO_TRADE"}


def test_strong_recovery_is_confirmed_or_early() -> None:
    svc = StubPriceService({
        "SPY": _spy_rows(),
        "STRONG": _declining_then_recovering(
            drop_days=15,
            drop_pct=0.018,
            recovery_days=6,
            recovery_pct=0.020,
            recovery_volume=600_000,  # lower vol on recovery = healthy
        ),
    })
    result = RecoveryEngine(svc).analyze_many(["STRONG"])
    row = result["candidates"][0]
    assert row["status"] in {"CONFIRMED_RECOVERY", "EARLY_RECOVERY"}


def test_overextended_recovery_when_price_back_near_high() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "OVER": _already_recovered()})
    result = RecoveryEngine(svc).analyze_many(["OVER"])
    row = result["candidates"][0]
    # If the price is back near where it started, it either triggers
    # OVEREXTENDED_RECOVERY or becomes ineligible (drawdown too small)
    assert row["status"] in {"OVEREXTENDED_RECOVERY", "NO_TRADE"} or row["eligible"] is False


def test_valid_recovery_candidates_are_one_of_four_states() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "X": _declining_then_recovering()})
    result = RecoveryEngine(svc).analyze_many(["X"])
    row = result["candidates"][0]
    valid_states = {
        "FALSE_BOUNCE",
        "EARLY_RECOVERY",
        "CONFIRMED_RECOVERY",
        "OVEREXTENDED_RECOVERY",
        "NO_TRADE",
    }
    assert row["status"] in valid_states


# ── score ordering ────────────────────────────────────────────────────────────

def test_recovering_scores_higher_than_still_declining() -> None:
    svc = StubPriceService({
        "SPY": _spy_rows(),
        "RECOVERING": _declining_then_recovering(drop_days=15, recovery_days=5),
        "DECLINING": _pure_decline(days=20),
    })
    result = RecoveryEngine(svc).analyze_many(["RECOVERING", "DECLINING"])
    by_ticker = {r["ticker"]: r for r in result["candidates"]}
    assert by_ticker["RECOVERING"]["score"] >= by_ticker["DECLINING"]["score"]


def test_candidates_sorted_descending() -> None:
    svc = StubPriceService({
        "SPY": _spy_rows(),
        "A": _declining_then_recovering(recovery_days=6, recovery_pct=0.020),
        "B": _declining_then_recovering(recovery_days=2, recovery_pct=0.005),
        "C": _pure_decline(),
    })
    scores = [r["score"] for r in RecoveryEngine(svc).analyze_many(["A", "B", "C"])["candidates"]]
    assert scores == sorted(scores, reverse=True)


# ── signal assertions ─────────────────────────────────────────────────────────

def test_repair_score_higher_after_recovery() -> None:
    svc = StubPriceService({
        "SPY": _spy_rows(),
        "REPAIRED": _declining_then_recovering(drop_days=15, recovery_days=5, recovery_pct=0.018),
        "STILL_DOWN": _pure_decline(days=20),
    })
    result = RecoveryEngine(svc).analyze_many(["REPAIRED", "STILL_DOWN"])
    by_ticker = {r["ticker"]: r for r in result["candidates"]}
    if by_ticker["REPAIRED"]["eligible"] and by_ticker["STILL_DOWN"]["eligible"]:
        assert (
            by_ticker["REPAIRED"]["repair"]["repair_score"]
            > by_ticker["STILL_DOWN"]["repair"]["repair_score"]
        )


def test_drawdown_not_in_scoring_weights() -> None:
    """V2 spec: drawdown_depth must not be a weight in RecoveryEngineWeights.
    The four signals (repair + volume + pace + news_recovery) sum to 1.0.
    """
    weights = RecoveryEngineWeights()
    assert not hasattr(weights, "drawdown_depth")
    total = (
        weights.repair_signal
        + weights.volume_character
        + weights.pace_change
        + weights.news_recovery
    )
    assert abs(total - 1.0) < 0.001


def test_pace_improving_during_recovery() -> None:
    svc = StubPriceService({
        "SPY": _spy_rows(),
        "X": _declining_then_recovering(drop_days=15, recovery_days=5),
    })
    result = RecoveryEngine(svc).analyze_many(["X"])
    row = result["candidates"][0]
    if row["eligible"]:
        pace = row["pace_change"]
        assert "pace_change_score" in pace
        assert 0.0 <= pace["pace_change_score"] <= 100.0


# ── risk signal ───────────────────────────────────────────────────────────────

def test_risk_high_during_active_decline() -> None:
    svc = StubPriceService({
        "SPY": _spy_rows(),
        "FALLING": _pure_decline(days=20, drop_pct=0.025),
    })
    result = RecoveryEngine(svc).analyze_many(["FALLING"])
    row = result["candidates"][0]
    if row["eligible"]:
        assert row["risk"]["risk_level"] in {"HIGH", "MEDIUM"}


def test_risk_field_has_action_and_reasons() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "X": _declining_then_recovering()})
    result = RecoveryEngine(svc).analyze_many(["X"])
    row = result["candidates"][0]
    if row["eligible"]:
        risk = row["risk"]
        assert "risk_level" in risk
        assert "recommended_action" in risk
        assert isinstance(risk["reasons"], list)
        assert risk["recommended_action"] in {"ENTER", "REDUCE", "WAIT"}


# ── validation metadata ───────────────────────────────────────────────────────

def test_validation_horizons_are_1d_3d_only() -> None:
    result = RecoveryEngine(StubPriceService({})).analyze_many([])
    assert result["validation_horizons"] == ["1D", "3D"]
    # Note must say 20D alpha is NOT the target — "not" must appear near "20D"
    note = result["validation_note"]
    assert "1D" in note
    assert "3D" in note
    assert "20D" in note and "not" in note.lower()


def test_llm_explanation_input_contains_decline_origin() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "X": _declining_then_recovering()})
    result = RecoveryEngine(svc).analyze_many(["X"])
    row = result["candidates"][0]
    if row["eligible"]:
        keys = row["llm_explanation_input"]
        assert "decline_origin" in keys
        assert "repair_score" in keys
        assert "risk_level" in keys


# ── custom weights ────────────────────────────────────────────────────────────

def test_custom_weights_produce_valid_scores() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "X": _declining_then_recovering()})
    w = RecoveryEngineWeights(repair_signal=0.60, volume_character=0.20, pace_change=0.20)
    result = RecoveryEngine(svc, weights=w).analyze_many(["X"])
    row = result["candidates"][0]
    if row["eligible"]:
        assert 0.0 <= row["score"] <= 100.0


# ── multi-symbol ──────────────────────────────────────────────────────────────

def test_multiple_symbols_all_returned() -> None:
    tickers = ["A", "B", "C", "D"]
    rows = {t: _declining_then_recovering() for t in tickers}
    rows["SPY"] = _spy_rows()
    result = RecoveryEngine(StubPriceService(rows)).analyze_many(tickers)
    assert result["count"] == 4


def test_unknown_ticker_does_not_crash() -> None:
    svc = StubPriceService({"SPY": _spy_rows()})
    result = RecoveryEngine(svc).analyze_many(["UNKNOWN_XYZ"])
    assert result["count"] == 1
    assert result["candidates"][0]["ticker"] == "UNKNOWN_XYZ"


# ── world model context integration ──────────────────────────────────────────

class StubWorldModelContext:
    """Minimal stub matching WorldModelContextProvider.bulk_context() interface."""

    def __init__(self, contexts: dict[str, dict[str, Any]]) -> None:
        self._contexts = contexts

    def bulk_context(
        self,
        tickers: list[str],
        *,
        as_of: str | None = None,
    ) -> dict[str, dict[str, Any]]:
        return {
            str(t).upper(): self._contexts.get(str(t).upper(), {})
            for t in tickers
        }


def _wm_context(
    *,
    events: list[dict[str, Any]] | None = None,
    memory_stance: str = "no_memory",
    observations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "recent_events": events or [],
        "memory_signal": {"stance": memory_stance},
        "recent_observations": observations or [],
    }


def _bearish_event(event_type: str = "earnings", tier: str = "tier1") -> dict[str, Any]:
    return {
        "event_type": event_type,
        "direction": "bearish",
        "confidence": "high",
        "materiality_tier": tier,
    }


def _bullish_event(event_type: str = "earnings", tier: str = "tier1") -> dict[str, Any]:
    return {
        "event_type": event_type,
        "direction": "bullish",
        "confidence": "high",
        "materiality_tier": tier,
    }


def test_world_model_active_flag_in_output() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "X": _declining_then_recovering()})
    wm = StubWorldModelContext({"X": _wm_context()})
    result_with = RecoveryEngine(svc, world_model_context_provider=wm).analyze_many(["X"])
    result_without = RecoveryEngine(svc).analyze_many(["X"])
    assert result_with["world_model_active"] is True
    assert result_without["world_model_active"] is False


def test_decline_classified_as_earnings_from_world_model() -> None:
    """World model earnings event → origin = earnings, source = world_model."""
    svc = StubPriceService({"SPY": _spy_rows(), "X": _declining_then_recovering()})
    wm = StubWorldModelContext({
        "X": _wm_context(events=[_bearish_event("earnings")])
    })
    result = RecoveryEngine(svc, world_model_context_provider=wm).analyze_many(["X"])
    row = result["candidates"][0]
    if row["eligible"]:
        dc = row["decline_classification"]
        assert dc["origin"] == "earnings"
        assert dc["source"] == "world_model"


def test_decline_classified_as_regulatory_from_world_model() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "X": _declining_then_recovering()})
    wm = StubWorldModelContext({
        "X": _wm_context(events=[_bearish_event("regulation")])
    })
    result = RecoveryEngine(svc, world_model_context_provider=wm).analyze_many(["X"])
    row = result["candidates"][0]
    if row["eligible"]:
        assert row["decline_classification"]["origin"] == "regulatory"


def test_decline_classified_as_macro_from_world_model() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "X": _declining_then_recovering()})
    wm = StubWorldModelContext({
        "X": _wm_context(events=[_bearish_event("macro_rates")])
    })
    result = RecoveryEngine(svc, world_model_context_provider=wm).analyze_many(["X"])
    row = result["candidates"][0]
    if row["eligible"]:
        assert row["decline_classification"]["origin"] == "macro"


def test_world_model_falls_back_to_ohlcv_when_no_bearish_events() -> None:
    """No bearish events in world model → OHLCV inference is used."""
    svc = StubPriceService({"SPY": _spy_rows(), "X": _panic_crash()})
    wm = StubWorldModelContext({
        "X": _wm_context(events=[])  # empty events
    })
    result = RecoveryEngine(svc, world_model_context_provider=wm).analyze_many(["X"])
    row = result["candidates"][0]
    if row["eligible"]:
        assert row["decline_classification"]["source"] == "ohlcv_inferred"


def test_direction_shift_detected_when_bullish_event_follows_bearish() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "X": _declining_then_recovering()})
    # Most recent event (first in list) is bullish, prior events bearish
    wm = StubWorldModelContext({
        "X": _wm_context(events=[
            _bullish_event("earnings"),   # most recent
            _bearish_event("earnings"),
            _bearish_event("earnings"),
        ])
    })
    result = RecoveryEngine(svc, world_model_context_provider=wm).analyze_many(["X"])
    row = result["candidates"][0]
    if row["eligible"]:
        assert row["news_recovery"]["direction_shift_detected"] is True


def test_no_direction_shift_when_all_bearish() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "X": _declining_then_recovering()})
    wm = StubWorldModelContext({
        "X": _wm_context(events=[
            _bearish_event("earnings"),
            _bearish_event("earnings"),
        ])
    })
    result = RecoveryEngine(svc, world_model_context_provider=wm).analyze_many(["X"])
    row = result["candidates"][0]
    if row["eligible"]:
        assert row["news_recovery"]["direction_shift_detected"] is False


def test_false_bounce_risk_elevated_when_no_bullish_catalyst() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "X": _declining_then_recovering()})
    wm = StubWorldModelContext({
        "X": _wm_context(
            events=[_bearish_event("earnings"), _bearish_event("regulation")],
            memory_stance="skeptical",
        )
    })
    result = RecoveryEngine(svc, world_model_context_provider=wm).analyze_many(["X"])
    row = result["candidates"][0]
    if row["eligible"]:
        assert row["news_recovery"]["false_bounce_risk_from_news"] is True


def test_repair_stage_from_world_model_improves_score() -> None:
    """TickerStage.REPAIR in observations should improve news_recovery_score."""
    svc = StubPriceService({"SPY": _spy_rows(), "X": _declining_then_recovering()})
    wm_with_repair = StubWorldModelContext({
        "X": _wm_context(
            events=[_bullish_event("earnings")],
            observations=[{"stage": "repair"}],
        )
    })
    wm_no_repair = StubWorldModelContext({
        "X": _wm_context(events=[_bullish_event("earnings")])
    })
    engine_with = RecoveryEngine(svc, world_model_context_provider=wm_with_repair)
    engine_without = RecoveryEngine(svc, world_model_context_provider=wm_no_repair)
    r_with = engine_with.analyze_many(["X"])
    r_without = engine_without.analyze_many(["X"])
    if r_with["candidates"][0]["eligible"] and r_without["candidates"][0]["eligible"]:
        score_with = r_with["candidates"][0]["news_recovery"]["news_recovery_score"]
        score_without = r_without["candidates"][0]["news_recovery"]["news_recovery_score"]
        assert score_with > score_without


def test_skeptical_memory_raises_risk() -> None:
    """memory_stance=skeptical should appear in risk reasons."""
    svc = StubPriceService({"SPY": _spy_rows(), "X": _declining_then_recovering()})
    wm = StubWorldModelContext({
        "X": _wm_context(
            events=[_bearish_event("earnings")],
            memory_stance="skeptical",
        )
    })
    result = RecoveryEngine(svc, world_model_context_provider=wm).analyze_many(["X"])
    row = result["candidates"][0]
    if row["eligible"]:
        reasons = row["risk"]["reasons"]
        assert "memory_skeptical_track_record" in reasons


def test_world_model_fields_in_llm_explanation_input() -> None:
    svc = StubPriceService({"SPY": _spy_rows(), "X": _declining_then_recovering()})
    wm = StubWorldModelContext({"X": _wm_context(events=[_bearish_event("earnings")])})
    result = RecoveryEngine(svc, world_model_context_provider=wm).analyze_many(["X"])
    row = result["candidates"][0]
    if row["eligible"]:
        inp = row["llm_explanation_input"]
        assert "decline_source" in inp
        assert "memory_stance" in inp
        assert "world_model_stage" in inp


def test_news_recovery_field_present_without_world_model() -> None:
    """Even without a provider, news_recovery is present with neutral defaults."""
    svc = StubPriceService({"SPY": _spy_rows(), "X": _declining_then_recovering()})
    result = RecoveryEngine(svc).analyze_many(["X"])
    row = result["candidates"][0]
    if row["eligible"]:
        news = row["news_recovery"]
        assert "news_recovery_score" in news
        assert news["source"] == "unavailable"
        assert news["news_recovery_score"] == 50.0


def test_world_model_provider_exception_does_not_crash() -> None:
    """If the provider raises, engine should fall back gracefully."""
    class BrokenProvider:
        def bulk_context(self, *args: Any, **kwargs: Any) -> dict:
            raise RuntimeError("DB unavailable")

    svc = StubPriceService({"SPY": _spy_rows(), "X": _declining_then_recovering()})
    result = RecoveryEngine(svc, world_model_context_provider=BrokenProvider()).analyze_many(["X"])
    assert result["count"] == 1  # should not crash
