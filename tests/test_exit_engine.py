from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from mypeice.agents.investment.exit_engine import ExitEngine, ExitEngineConfig, ExitPosition


def _path(prices: list[float], start: date = date(2026, 1, 1)) -> list[dict[str, Any]]:
    return [
        {
            "ticker": "RKLB",
            "date": (start + timedelta(days=i)).isoformat(),
            "close": price,
            "low": price,
            "high": price,
        }
        for i, price in enumerate(prices)
    ]


def _position(**kwargs: Any) -> ExitPosition:
    base = {
        "ticker": "RKLB",
        "entry_date": date(2026, 1, 1),
        "entry_price": 100.0,
        "event_type": "price_momentum",
        "news_quality": "medium",
        "entry_state": "buy_probe",
        "position_role": "active_profit",
    }
    base.update(kwargs)
    return ExitPosition(**base)


def test_hard_stop_has_highest_priority() -> None:
    engine = ExitEngine()
    decision = engine.evaluate(
        _position(exit_plan={"initial_stop": 94.0}),
        price_path=_path([100, 113, 93]),
    )
    assert decision.decision == "sell"
    assert decision.trigger == "hard_stop"
    assert decision.size_pct == 1.0


def test_profit_protection_trims_and_raises_stop_to_breakeven() -> None:
    engine = ExitEngine()
    decision = engine.evaluate(_position(), price_path=_path([100, 112.5]))
    assert decision.decision == "trim"
    assert decision.trigger == "profit_protection"
    assert decision.size_pct == 0.5
    # Stop raised to breakeven (entry=100.0); profit_stop_return_floor=0.0
    assert decision.new_stop == 100.0


def test_winner_floor_guard_is_absent_when_disabled() -> None:
    engine = ExitEngine()
    decision = engine.evaluate(
        _position(),
        price_path=_path([100, 113, 103]),
    )

    assert "winner_floor_activated" not in decision.evidence
    assert "winner_floor_triggered" not in decision.evidence


def test_winner_floor_guard_records_observation_trim_without_changing_decision() -> None:
    engine = ExitEngine(ExitEngineConfig(winner_floor_enabled=True))
    decision = engine.evaluate(
        _position(),
        price_path=_path([100, 113, 102]),
    )

    assert decision.decision == "hold"
    assert decision.trigger == "no_exit"
    assert decision.size_pct == 0.0
    assert decision.evidence["winner_floor_activated"] is True
    assert decision.evidence["winner_floor_triggered"] is True
    assert decision.evidence["winner_floor_profile"] == "winner_floor_guard_v2_floor2pct"
    assert decision.evidence["winner_floor_activation_return"] == 0.12
    assert decision.evidence["winner_floor_return"] == 0.02
    assert decision.evidence["exit_if_original"] == "hold"
    assert decision.evidence["exit_if_winner_floor"] == {
        "decision": "trim",
        "trigger": "winner_floor_guard",
        "size_pct": 0.5,
    }
    assert decision.evidence["divergence"] is True
    assert decision.evidence["winner_floor_fill_semantics"] == "current_snapshot_bid_or_mark"


def test_winner_floor_guard_does_not_trigger_at_three_percent_floor_after_profile_update() -> None:
    engine = ExitEngine(ExitEngineConfig(winner_floor_enabled=True))
    decision = engine.evaluate(
        _position(),
        price_path=_path([100, 113, 103]),
    )

    assert decision.decision == "hold"
    assert decision.trigger == "no_exit"
    assert decision.evidence["winner_floor_activated"] is True
    assert decision.evidence["winner_floor_triggered"] is False
    assert decision.evidence["winner_floor_profile"] == "winner_floor_guard_v2_floor2pct"
    assert decision.evidence["winner_floor_return"] == 0.02
    assert "exit_if_winner_floor" not in decision.evidence


def test_trailing_stop_sells_after_activation_and_giveback() -> None:
    engine = ExitEngine(ExitEngineConfig(trailing_giveback_pct=0.10))
    decision = engine.evaluate(
        _position(),
        price_path=_path([100, 116, 104]),
        existing_stop=100.0,
        profit_protection_taken=True,
    )
    assert decision.decision == "sell"
    assert decision.trigger == "trailing_stop"


def test_time_stop_sells_flat_active_profit_position() -> None:
    engine = ExitEngine(ExitEngineConfig(time_stop_days=3, time_stop_min_return=0.03))
    decision = engine.evaluate(_position(), price_path=_path([100, 101, 102, 102]))
    assert decision.decision == "sell"
    assert decision.trigger == "time_stop"


def test_intraday_price_path_does_not_count_each_bar_as_holding_day() -> None:
    engine = ExitEngine(ExitEngineConfig(time_stop_days=3, time_stop_min_return=0.03))
    same_day_path = [
        {
            "ticker": "RKLB",
            "date": f"2026-01-01T{hour:02d}:30:00+00:00",
            "close": 100.5,
            "low": 100.0,
            "high": 101.0,
        }
        for hour in range(14, 22)
    ]

    decision = engine.evaluate(_position(), price_path=same_day_path)

    assert decision.trigger == "no_exit"
    assert decision.evidence["holding_days"] == 0


def test_atr_proxy_absent_when_disabled() -> None:
    engine = ExitEngine()
    decision = engine.evaluate(
        _position(),
        price_path=_path([100, 113, 103]),
    )
    assert not any(key.startswith("atr_proxy") for key in decision.evidence)
    assert "exit_if_atr_proxy" not in decision.evidence


def test_atr_proxy_computation_correctness_on_known_sequence() -> None:
    # 6 intervals from 7 closes; min_points=6 so it computes (mark_path_proxy).
    # closes: 100, 110, 121, 130, 140, 150, 160
    # interval abs returns:
    #   110/100-1 = 0.10
    #   121/110-1 = 0.10
    #   130/121-1 = 0.0743801652892562
    #   140/130-1 = 0.0769230769230769
    #   150/140-1 = 0.0714285714285714
    #   160/150-1 = 0.0666666666666667
    # mean = 0.0832330800512785...
    closes = [100, 110, 121, 130, 140, 150, 160]
    expected_range = sum(
        abs(closes[i] / closes[i - 1] - 1) for i in range(1, len(closes))
    ) / (len(closes) - 1)
    config = ExitEngineConfig(
        atr_proxy_enabled=True,
        atr_proxy_k=2.5,
        atr_proxy_min_points=6,
        atr_proxy_window=14,
        atr_proxy_min_giveback_pct=0.0,
        atr_proxy_max_giveback_pct=1.0,
    )
    engine = ExitEngine(config)
    decision = engine.evaluate(_position(), price_path=_path(closes))

    assert decision.evidence["atr_proxy_source_quality"] == "mark_path_proxy"
    assert decision.evidence["atr_proxy_range_pct"] == round(expected_range, 6)
    expected_giveback = 2.5 * expected_range  # inside [0, 1] clamp bounds
    assert decision.evidence["atr_proxy_giveback_pct"] == round(expected_giveback, 6)
    peak = float(max(closes))
    assert decision.evidence["atr_proxy_stop"] == round(peak * (1 - expected_giveback), 4)


def test_atr_proxy_clamp_below_min() -> None:
    # Very low volatility sequence -> raw k*range below min_giveback -> clamps up to min.
    closes = [100, 100.1, 100.2, 100.3, 100.4, 100.5, 100.6]
    config = ExitEngineConfig(
        atr_proxy_enabled=True,
        atr_proxy_k=2.5,
        atr_proxy_min_points=6,
        atr_proxy_min_giveback_pct=0.06,
        atr_proxy_max_giveback_pct=0.18,
    )
    engine = ExitEngine(config)
    decision = engine.evaluate(_position(), price_path=_path(closes))
    assert decision.evidence["atr_proxy_giveback_pct"] == 0.06


def test_atr_proxy_clamp_above_max() -> None:
    # High volatility sequence -> raw k*range above max_giveback -> clamps down to max.
    closes = [100, 130, 100, 130, 100, 130, 100]
    config = ExitEngineConfig(
        atr_proxy_enabled=True,
        atr_proxy_k=2.5,
        atr_proxy_min_points=6,
        atr_proxy_min_giveback_pct=0.06,
        atr_proxy_max_giveback_pct=0.18,
    )
    engine = ExitEngine(config)
    decision = engine.evaluate(_position(), price_path=_path(closes))
    assert decision.evidence["atr_proxy_giveback_pct"] == 0.18


def test_atr_proxy_clamp_inside() -> None:
    # range ~0.083, k=1.5 -> ~0.125, inside [0.06, 0.18].
    closes = [100, 110, 121, 130, 140, 150, 160]
    expected_range = sum(
        abs(closes[i] / closes[i - 1] - 1) for i in range(1, len(closes))
    ) / (len(closes) - 1)
    config = ExitEngineConfig(
        atr_proxy_enabled=True,
        atr_proxy_k=1.5,
        atr_proxy_min_points=6,
        atr_proxy_min_giveback_pct=0.06,
        atr_proxy_max_giveback_pct=0.18,
    )
    engine = ExitEngine(config)
    decision = engine.evaluate(_position(), price_path=_path(closes))
    expected = 1.5 * expected_range
    assert 0.06 < expected < 0.18
    assert decision.evidence["atr_proxy_giveback_pct"] == round(expected, 6)


def test_atr_proxy_insufficient_fallback_emits_minimal_keys() -> None:
    # Only 2 intervals < min_points -> insufficient.
    config = ExitEngineConfig(
        atr_proxy_enabled=True,
        atr_proxy_min_points=20,
    )
    engine = ExitEngine(config)
    decision = engine.evaluate(_position(), price_path=_path([100, 113, 103]))
    ev = decision.evidence
    assert ev["atr_proxy_enabled"] is True
    assert ev["atr_proxy_source_quality"] == "insufficient"
    assert ev["atr_proxy_k"] == 2.5
    assert ev["atr_proxy_window"] == 14
    assert ev["atr_proxy_activation_return"] == 0.10
    assert "exit_if_atr_proxy" not in ev
    assert "atr_proxy_stop" not in ev
    assert "atr_proxy_giveback_pct" not in ev
    assert "atr_proxy_range_pct" not in ev
    assert "atr_proxy_divergence" not in ev


def test_atr_proxy_divergence_against_final_hold_decision() -> None:
    # Position holds (no_exit) but proxy stop fires -> divergence True.
    # Rising then pull back so current <= atr_proxy_stop while live decision holds.
    closes = [100, 110, 121, 130, 140, 150, 160, 130]
    config = ExitEngineConfig(
        atr_proxy_enabled=True,
        atr_proxy_k=2.5,
        atr_proxy_min_points=6,
        atr_proxy_min_giveback_pct=0.06,
        atr_proxy_max_giveback_pct=0.18,
        atr_proxy_activation_return=0.10,
        # Disable other exits that might fire on this path.
        trailing_activation_return=999.0,
        profit_trim_return=999.0,
        early_profit_trim_min_days=9999,
        time_stop_days=9999,
    )
    engine = ExitEngine(config)
    decision = engine.evaluate(_position(), price_path=_path(closes), existing_stop=50.0)
    assert decision.decision == "hold"
    assert decision.trigger == "no_exit"
    assert decision.evidence["exit_if_atr_proxy"] == "sell"
    assert decision.evidence["atr_proxy_divergence"] is True


def test_atr_proxy_no_divergence_on_hard_stop_when_proxy_also_sells() -> None:
    # Hard stop fires (live sell) AND proxy stop would also fire -> NOT a divergence.
    closes = [100, 110, 121, 130, 140, 150, 160, 90]
    config = ExitEngineConfig(
        atr_proxy_enabled=True,
        atr_proxy_k=2.5,
        atr_proxy_min_points=6,
        atr_proxy_min_giveback_pct=0.06,
        atr_proxy_max_giveback_pct=0.18,
    )
    engine = ExitEngine(config)
    decision = engine.evaluate(
        _position(exit_plan={"initial_stop": 95.0}),
        price_path=_path(closes),
    )
    assert decision.decision == "sell"
    assert decision.trigger == "hard_stop"
    assert decision.evidence["exit_if_atr_proxy"] == "sell"
    assert decision.evidence["atr_proxy_divergence"] is False


def test_atr_proxy_unactivated_hold_is_not_a_divergence_against_hard_stop() -> None:
    # MRVL/AXON pattern: position never reaches activation_return (peak +6%), then a
    # hard_stop fires. The challenger's "hold" is the un-activated default, not an
    # opinion, so it must NOT be counted as a divergence.
    closes = [100, 103, 106, 104, 105, 90]
    config = ExitEngineConfig(
        atr_proxy_enabled=True,
        atr_proxy_k=2.5,
        atr_proxy_min_points=4,
        atr_proxy_activation_return=0.10,
    )
    engine = ExitEngine(config)
    decision = engine.evaluate(
        _position(exit_plan={"initial_stop": 95.0}),
        price_path=_path(closes),
    )
    assert decision.decision == "sell"
    assert decision.trigger == "hard_stop"
    assert decision.evidence["atr_proxy_active"] is False
    assert decision.evidence["exit_if_atr_proxy"] == "hold"
    assert "atr_proxy_divergence" not in decision.evidence


def test_atr_proxy_decision_invariance() -> None:
    closes = [100, 110, 121, 130, 140, 150, 160, 130]
    kwargs = dict(
        trailing_activation_return=999.0,
        profit_trim_return=999.0,
        early_profit_trim_min_days=9999,
        time_stop_days=9999,
    )
    disabled = ExitEngine(ExitEngineConfig(**kwargs))
    enabled = ExitEngine(
        ExitEngineConfig(atr_proxy_enabled=True, atr_proxy_min_points=6, **kwargs)
    )
    d0 = disabled.evaluate(_position(), price_path=_path(closes), existing_stop=50.0)
    d1 = enabled.evaluate(_position(), price_path=_path(closes), existing_stop=50.0)
    assert (d0.decision, d0.trigger, d0.new_stop) == (d1.decision, d1.trigger, d1.new_stop)


# --- profit_protection conditioned challenger (observation-only) -----------------


def _pp_config(**kwargs: Any) -> ExitEngineConfig:
    base = dict(profit_protection_conditioned_enabled=True)
    base.update(kwargs)
    return ExitEngineConfig(**base)


def test_pp_conditioned_absent_when_disabled() -> None:
    engine = ExitEngine()
    decision = engine.evaluate(_position(), price_path=_path([100, 112.5]))
    assert not any(key.startswith("pp_conditioned") for key in decision.evidence)
    assert "exit_if_pp_conditioned" not in decision.evidence


def test_pp_conditioned_defer_trim_at_new_high() -> None:
    # Monotone ascent ending at a new high: current_return == peak_return so the
    # return-space giveback is 0 < gate -> challenger defers; original profit_protection trims.
    engine = ExitEngine(_pp_config())
    decision = engine.evaluate(_position(), price_path=_path([100, 105, 113]))
    ev = decision.evidence
    assert decision.decision == "trim"
    assert decision.trigger == "profit_protection"
    assert ev["pp_conditioned_active"] is True
    assert ev["pp_conditioned_return_giveback_pct"] == 0.0
    assert ev["exit_if_pp_conditioned"] == "defer_trim"
    assert ev["pp_conditioned_divergence"] is True


def test_pp_conditioned_trim_when_giveback_exceeds_gate() -> None:
    # Peak +20%, current +15%: return-space giveback 0.05 >= 0.03 gate -> challenger
    # agrees with the original trim, no divergence. profit_protection still fires (+15% >= 12%).
    engine = ExitEngine(_pp_config(profit_protection_conditioned_giveback_pct=0.03))
    decision = engine.evaluate(_position(), price_path=_path([100, 120, 115]))
    ev = decision.evidence
    assert decision.decision == "trim"
    assert decision.trigger == "profit_protection"
    assert ev["pp_conditioned_active"] is True
    assert ev["pp_conditioned_return_giveback_pct"] == 0.05
    assert ev["exit_if_pp_conditioned"] == "trim"
    assert ev["pp_conditioned_divergence"] is False


def test_pp_conditioned_inactive_below_activation_return() -> None:
    # Peak/current +8% < activation_return 0.12 -> not active, no verdict/divergence emitted.
    engine = ExitEngine(_pp_config())
    decision = engine.evaluate(_position(), price_path=_path([100, 104, 108]))
    ev = decision.evidence
    assert ev["pp_conditioned_enabled"] is True
    assert ev["pp_conditioned_active"] is False
    assert "pp_conditioned_return_giveback_pct" not in ev
    assert "exit_if_pp_conditioned" not in ev
    assert "pp_conditioned_divergence" not in ev


def test_pp_conditioned_inactive_when_profit_protection_taken() -> None:
    engine = ExitEngine(_pp_config())
    decision = engine.evaluate(
        _position(), price_path=_path([100, 105, 113]), profit_protection_taken=True
    )
    ev = decision.evidence
    assert ev["pp_conditioned_enabled"] is True
    assert ev["pp_conditioned_active"] is False
    assert "exit_if_pp_conditioned" not in ev
    assert "pp_conditioned_divergence" not in ev


def test_pp_conditioned_no_divergence_when_higher_priority_exit_fires() -> None:
    # Hard stop fires first (live sell). Even though the challenger is active and would
    # defer (new high), the original did not trim via profit_protection here -> no divergence.
    # Stop sits above current so hard_stop pre-empts profit_protection while current_return
    # is still >= activation_return.
    engine = ExitEngine(_pp_config())
    decision = engine.evaluate(
        _position(exit_plan={"initial_stop": 115.0}),
        price_path=_path([100, 105, 113]),
    )
    assert decision.decision == "sell"
    assert decision.trigger == "hard_stop"
    ev = decision.evidence
    assert ev["pp_conditioned_active"] is True
    assert ev["exit_if_pp_conditioned"] == "defer_trim"
    assert ev["pp_conditioned_divergence"] is False


def test_pp_conditioned_decision_invariance() -> None:
    closes = [100, 105, 113]
    disabled = ExitEngine(ExitEngineConfig())
    enabled = ExitEngine(_pp_config())
    d0 = disabled.evaluate(_position(), price_path=_path(closes))
    d1 = enabled.evaluate(_position(), price_path=_path(closes))
    assert (d0.decision, d0.trigger, d0.new_stop) == (d1.decision, d1.trigger, d1.new_stop)


def test_structured_thesis_invalidation_trims_or_sells() -> None:
    engine = ExitEngine()
    decision = engine.evaluate(
        _position(),
        price_path=_path([100, 101]),
        events=[{
            "thesis_invalidated": True,
            "severity": "trim",
            "event_type": "regulatory",
            "news_quality": "high",
            "reason": "Official update contradicts entry thesis.",
        }],
    )
    assert decision.decision == "trim"
    assert decision.trigger == "thesis_invalidation"
    assert decision.size_pct == 0.5
