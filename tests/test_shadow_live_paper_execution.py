from __future__ import annotations

from datetime import datetime, timezone
import importlib.util
import sys
from pathlib import Path

import pandas as pd
import pytest

from mypeice.agents.investment.shadow_live.paper_execution_simulator import (
    ShadowLiveConfig,
    ShadowPositionLedger,
    simulate_shadow_run,
)
from mypeice.agents.investment.shadow_live.schwab_market_data import MarketDataQuote
from scripts.last_week_shadowlive_30m_backtest import _execution_metrics

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))
_SUPPLY_SCRIPT = _ROOT / "scripts" / "phase12e_supply_reconstruction_audit.py"
_SUPPLY_SPEC = importlib.util.spec_from_file_location("phase12e_supply_reconstruction_audit", _SUPPLY_SCRIPT)
phase12e_supply = importlib.util.module_from_spec(_SUPPLY_SPEC)
sys.modules["phase12e_supply_reconstruction_audit"] = phase12e_supply
assert _SUPPLY_SPEC.loader is not None
_SUPPLY_SPEC.loader.exec_module(phase12e_supply)


RUN_TS = datetime(2026, 6, 10, 14, 35, tzinfo=timezone.utc)


def _quote(
    ticker: str = "AAA",
    *,
    bid: float | None = 100.0,
    ask: float | None = 101.0,
    quote_time: datetime | None = RUN_TS,
    freshness_seconds: int | None = 5,
    market_session: str = "regular",
    spread_bps: float | None = None,
) -> MarketDataQuote:
    return MarketDataQuote(
        ticker=ticker,
        bid=bid,
        ask=ask,
        last=100.5,
        mark=100.6,
        quote_time=quote_time,
        freshness_seconds=freshness_seconds,
        market_session=market_session,
        spread_bps=spread_bps,
        source="fake_schwab_market_data",
    )


def _candidate(
    ticker: str,
    *,
    rank: int,
    add_allowed: bool = False,
    state: str = "ACTIONABLE_SMALL_TRADE",
    protocol: str = "risky_bucket_followthrough_protocol",
) -> dict:
    return {
        "ticker": ticker,
        "rank": rank,
        "signal_state": state,
        "protocol_name": protocol,
        "add_allowed": add_allowed,
        "add_source": "followthrough_observation" if add_allowed else None,
    }


def test_hold_primary_defensive_blocks_new_buys_but_rotation_allows_them() -> None:
    """Engine-role contraction: in hold_primary_defensive the active-rotation
    selector path opens NO new buys, while default rotation still trades."""
    cand = _candidate("AAA", rank=1)
    quotes = {"AAA": _quote("AAA")}

    rotation = simulate_shadow_run(
        [cand], quotes, run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
        config=ShadowLiveConfig(engine_role="rotation"),
    )
    assert len(rotation.paper_trades) == 1  # control

    held = simulate_shadow_run(
        [cand], quotes, run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
        config=ShadowLiveConfig(engine_role="hold_primary_defensive"),
    )
    assert held.paper_trades == []
    assert held.signal_rows[0]["blocked_reason"] == "hold_primary_defensive_observation"


def test_hold_primary_defensive_still_allows_defensive_exits() -> None:
    """The contraction must demote new buys only — defensive/exit SELLs on
    existing positions still fire."""
    ledger = ShadowPositionLedger.empty()
    simulate_shadow_run(
        [_candidate("AAA", rank=1)], {"AAA": _quote("AAA")},
        run_timestamp=RUN_TS, ledger=ledger,
        config=ShadowLiveConfig(engine_role="rotation"),
    )
    assert "AAA" in ledger.open_positions

    result = simulate_shadow_run(
        [_candidate("AAA", rank=1, state="EXIT")], {"AAA": _quote("AAA")},
        run_timestamp=RUN_TS, ledger=ledger,
        config=ShadowLiveConfig(engine_role="hold_primary_defensive"),
    )
    sells = [t for t in result.paper_trades if t.get("side") == "SELL"]
    assert len(sells) == 1


def test_shadow_live_config_defaults_to_15m_observation_30m_judgment_and_120s_quote_gate() -> None:
    config = ShadowLiveConfig()

    assert config.cadence == "15m"
    assert config.quote_refresh_interval == 60
    assert config.decision_refresh_interval == 1800
    assert config.max_quote_age_seconds == 120
    assert config.timestamp_bucket_minutes == 15
    assert config.trade_judgment_bucket_minutes == 30
    assert config.initial_probe_rank_mode == "first_cluster"
    assert config.allow_extended_raw_signal_shadow_probe is False


def test_phase13e_accepts_quotes_up_to_120s_for_shadow_observation() -> None:
    result = simulate_shadow_run(
        [_candidate("AAA", rank=1)],
        {"AAA": _quote("AAA", freshness_seconds=90)},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
    )

    assert len(result.paper_trades) == 1
    assert result.signal_rows[0]["blocked_reason"] is None
    assert result.daily_report["quote_freshness_audit"]["what_if_60s"]["additional_stale_count"] == 1


def test_signal_rows_record_quote_and_decision_timestamps_separately() -> None:
    result = simulate_shadow_run(
        [_candidate("AAA", rank=1)],
        {"AAA": _quote("AAA", freshness_seconds=75)},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
    )

    row = result.signal_rows[0]
    assert row["quote_refresh_interval"] == 60
    assert row["decision_refresh_interval"] == 1800
    assert row["decision_timestamp"] == RUN_TS.isoformat()
    assert row["last_quote_update"] == RUN_TS.isoformat()
    assert row["quote_age_seconds"] == 75


def test_signal_and_trade_ledgers_preserve_live_phase8_selector_payload() -> None:
    candidate = {
        **_candidate("AAA", rank=1),
        "selector_rank": 1,
        "raw_signal_source": "live_phase8_selector",
        "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
        "short_horizon_score": 73.77,
        "short_horizon_components": {"momentum_3d": 75.0, "rs_3d": 84.0, "flow_3d": 74.0},
        "opportunity_mode": "DAILY_ACTIVE_PROFIT",
        "opportunity_tier": "TIER_2_DAILY_TRADE",
        "world_model_context": {"recent_events": [{"id": "evt-1"}]},
        "active_factor_values": {"momentum": 75.0, "rs_score": 84.0, "flow_score": 74.0},
        "tier_payload": {"short_horizon_state": "ACTIONABLE_SMALL_TRADE"},
        "unified_score_payload": {"ranking_score": 88.0, "short_horizon_score": 73.77},
    }

    result = simulate_shadow_run(
        [candidate],
        {"AAA": _quote("AAA")},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
    )

    signal = result.signal_rows[0]
    trade = result.paper_trades[0]
    for row in (signal, trade):
        assert row["selector_rank"] == 1
        assert row["raw_signal_source"] == "live_phase8_selector"
        assert row["short_horizon_state"] == "ACTIONABLE_SMALL_TRADE"
        assert row["short_horizon_components"]["rs_3d"] == 84.0
        assert row["opportunity_mode"] == "DAILY_ACTIVE_PROFIT"
        assert row["opportunity_tier"] == "TIER_2_DAILY_TRADE"
        assert row["world_model_context"]["recent_events"][0]["id"] == "evt-1"
        assert row["active_factor_values"]["flow_score"] == 74.0
        assert row["tier_payload"]["short_horizon_state"] == "ACTIONABLE_SMALL_TRADE"
        assert row["unified_score_payload"]["ranking_score"] == 88.0


def test_topN_creates_trades_up_to_probe_rank_limit() -> None:
    # Default probe_rank_limit=5, so ranks 1-5 all create trades; rank 6+ is diagnostic only.
    candidates = [_candidate(f"T{i}", rank=i) for i in range(1, 7)]
    quotes = {f"T{i}": _quote(f"T{i}") for i in range(1, 7)}

    result = simulate_shadow_run(
        candidates,
        quotes,
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
    )

    assert [row["ticker"] for row in result.paper_trades] == ["T1", "T2", "T3", "T4", "T5"]
    topN_rows = [row for row in result.signal_rows if row["rank"] in {1, 2, 3, 4, 5}]
    assert [row["rank_bucket"] for row in topN_rows] == ["RANK1", "RANK2", "RANK3", "RANK4", "RANK5"]
    assert [row["allocation_policy"] for row in topN_rows] == ["eligible_topN_equal_weight_v1"] * 5
    assert all("diagnostic_50_30_20_weight" not in row for row in result.signal_rows)
    assert all("diagnostic_allocation_policy" not in row for row in result.signal_rows)
    assert [row["rank_bucket"] for row in result.paper_trades] == ["RANK1", "RANK2", "RANK3", "RANK4", "RANK5"]
    assert all("diagnostic_50_30_20_weight" not in row for row in result.paper_trades)
    assert all("diagnostic_allocation_policy" not in row for row in result.paper_trades)
    assert {row["diagnostic_bucket"] for row in result.signal_rows if row["rank"] == 1} == {"TOP1"}
    assert {row["diagnostic_bucket"] for row in result.signal_rows if row["rank"] == 5} == {"TOP5"}
    # Rank 6 is now the diagnostic-only boundary
    assert [row["paper_trade_created"] for row in result.signal_rows if row["rank"] == 6] == [False]
    assert [row["allocation_policy"] for row in result.signal_rows if row["rank"] == 6] == ["diagnostic_only"]
    assert result.daily_report["top1_forward_pending_count"] == 1
    assert result.daily_report["top3_forward_pending_count"] == 3
    assert result.daily_report["top5_forward_pending_count"] == 5
    assert result.daily_report["rank1_forward_pending_count"] == 1
    assert result.daily_report["rank2_forward_pending_count"] == 1
    assert result.daily_report["rank3_forward_pending_count"] == 1
    assert result.daily_report["top3_allocation_policy"] == "equal_weight"
    assert "diagnostic_allocation_policy" not in result.daily_report


def test_add_allowed_is_a_live_audit_bucket_and_never_same_day_add() -> None:
    candidates = [
        _candidate("AAA", rank=1, add_allowed=True),
        _candidate("BBB", rank=2, add_allowed=False),
    ]
    quotes = {"AAA": _quote("AAA"), "BBB": _quote("BBB")}

    result = simulate_shadow_run(
        candidates,
        quotes,
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
    )

    aaa = next(row for row in result.signal_rows if row["ticker"] == "AAA")
    bbb = next(row for row in result.signal_rows if row["ticker"] == "BBB")
    assert aaa["add_allowed"] is True
    assert aaa["add_source"] == "followthrough_observation"
    assert aaa["add_is_entry_time_sizing_permission"] is False
    assert aaa["add_live_audit_bucket"] == "ADD_ALLOWED"
    assert aaa["same_day_add_blocked"] is True
    assert bbb["add_live_audit_bucket"] == "NON_ADD_ACTIONABLE"
    assert result.daily_report["add_allowed_count"] == 1
    assert result.daily_report["non_add_actionable_count"] == 1
    assert result.daily_report["add_allowed_forward_1d_pending"] == 1
    assert result.daily_report["add_allowed_forward_3d_pending"] == 1


def test_initial_probe_candidate_uses_core_twenty_percent_paper_cap() -> None:
    candidate = {
        **_candidate("AAA", rank=1, state="WATCH", protocol="diagnostic_only"),
        "daily_selected": True,
        "initial_probe_eligible": True,
        "initial_position_pct": 0.02,
        "execution_tier": "initial_probe",
        "entry_price": 100.0,
        "stop_price": 95.0,
        "liquidity_score": 20.0,
        "short_horizon_score": 61.0,
        "decision_stage": "ANTICIPATION",
    }

    result = simulate_shadow_run(
        [candidate],
        {"AAA": _quote("AAA")},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
    )

    row = result.signal_rows[0]
    trade = result.paper_trades[0]
    assert row["signal_state"] == "ACTIONABLE_SMALL_TRADE"
    assert row["protocol_name"] == "risky_bucket_followthrough_protocol"
    assert row["execution_tier"] == "initial_probe"
    assert row["initial_position_pct"] == 0.20
    assert row["initial_probe_eligible"] is True
    assert row["initial_probe_block_reason"] is None
    assert trade["execution_tier"] == "initial_probe"
    assert trade["initial_position_pct"] == 0.20
    assert trade["position_cap_pct"] == 0.20
    assert trade["paper_account_notional"] == 10000.0
    assert trade["target_notional"] == 2000.0
    assert trade["quantity"] == 19
    assert result.ledger.open_positions["AAA"]["quantity"] == 19
    assert result.ledger.open_positions["AAA"]["target_notional"] == 2000.0


def test_entry_risk_position_pct_override_caps_target_notional() -> None:
    candidate = {
        **_candidate("AAA", rank=1, state="WATCH", protocol="diagnostic_only"),
        "daily_selected": True,
        "initial_probe_eligible": True,
        "initial_position_pct": 0.02,
        "execution_tier": "initial_probe",
        "entry_price": 100.0,
        "stop_price": 95.0,
        "liquidity_score": 20.0,
        "short_horizon_score": 61.0,
        "decision_stage": "ANTICIPATION",
        # Replay-only entry-risk override: size down from 20% to 6%.
        "entry_risk_position_pct": 0.06,
    }

    result = simulate_shadow_run(
        [candidate],
        {"AAA": _quote("AAA")},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
        config=ShadowLiveConfig(
            paper_account_notional=100000.0,
            core_position_cap_pct=0.20,
            initial_position_pct=0.20,
        ),
    )

    trade = result.paper_trades[0]
    assert trade["initial_position_pct"] == 0.06
    assert trade["position_cap_pct"] == 0.06
    assert trade["target_notional"] == 6000.0


def test_entry_risk_position_pct_override_cannot_exceed_core_cap() -> None:
    candidate = {
        **_candidate("AAA", rank=1, state="WATCH", protocol="diagnostic_only"),
        "daily_selected": True,
        "initial_probe_eligible": True,
        "initial_position_pct": 0.02,
        "execution_tier": "initial_probe",
        "entry_price": 100.0,
        "stop_price": 95.0,
        "liquidity_score": 20.0,
        "short_horizon_score": 61.0,
        "decision_stage": "ANTICIPATION",
        # Pathological override above the live cap must be clamped down.
        "entry_risk_position_pct": 0.95,
    }

    result = simulate_shadow_run(
        [candidate],
        {"AAA": _quote("AAA")},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
        config=ShadowLiveConfig(
            paper_account_notional=100000.0,
            core_position_cap_pct=0.20,
            initial_position_pct=0.20,
        ),
    )

    trade = result.paper_trades[0]
    assert trade["initial_position_pct"] == 0.20
    assert trade["position_cap_pct"] == 0.20


def test_extension_stage_blocks_initial_probe_chase() -> None:
    candidate = {
        **_candidate("AAA", rank=1, state="WATCH", protocol="diagnostic_only"),
        "daily_selected": True,
        "initial_probe_eligible": True,
        "initial_position_pct": 0.02,
        "execution_tier": "initial_probe",
        "entry_price": 100.0,
        "stop_price": 95.0,
        "liquidity_score": 20.0,
        "short_horizon_score": 61.0,
        "decision_stage": "EXTENSION",
    }

    result = simulate_shadow_run(
        [candidate],
        {"AAA": _quote("AAA")},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
    )

    row = result.signal_rows[0]
    assert result.paper_trades == []
    assert row["signal_state"] == "WATCH"
    assert row["initial_probe_eligible"] is False
    assert row["initial_probe_block_reason"] == "intraday_extension_blocks_initial_probe"


def test_default_shadow_live_does_not_use_legacy_extended_raw_signal_bridge() -> None:
    candidate = {
        **_candidate("HOOD", rank=1, state="WATCH", protocol="diagnostic_only"),
        "daily_selected": True,
        "initial_probe_eligible": True,
        "initial_position_pct": 0.02,
        "execution_tier": "initial_probe",
        "raw_signal_source": "phase12e_raw_signal",
        "short_horizon_score": 81.31,
        "entry_price": 100.0,
        "stop_price": 95.0,
        "liquidity_score": 20.0,
        "universe_tier": "EXTENDED",
        "top3_eligible": False,
        "actionable_eligible": False,
        "paper_trade_eligible": False,
        "watch_only": True,
    }

    result = simulate_shadow_run(
        [candidate],
        {"HOOD": _quote("HOOD")},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
    )

    row = result.signal_rows[0]
    assert result.paper_trades == []
    assert row["blocked_reason"] == "extended_watch_only"
    assert row["deployment_class"] == "EXTENDED_WATCH_ONLY"
    assert row["legacy_extended_raw_signal_bridge"] is False
    assert row["shadow_only_probe"] is False
    assert row["universe_tier"] == "EXTENDED"
    assert row["paper_trade_eligible"] is False


def test_legacy_extended_raw_signal_bridge_only_opens_when_explicitly_enabled() -> None:
    candidate = {
        **_candidate("HOOD", rank=1, state="WATCH", protocol="diagnostic_only"),
        "daily_selected": True,
        "initial_probe_eligible": True,
        "initial_position_pct": 0.02,
        "execution_tier": "initial_probe",
        "raw_signal_source": "phase12e_raw_signal",
        "short_horizon_score": 81.31,
        "entry_price": 100.0,
        "stop_price": 95.0,
        "liquidity_score": 20.0,
        "universe_tier": "EXTENDED",
        "top3_eligible": False,
        "actionable_eligible": False,
        "paper_trade_eligible": False,
        "watch_only": True,
    }

    result = simulate_shadow_run(
        [candidate],
        {"HOOD": _quote("HOOD")},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
        config=ShadowLiveConfig(allow_extended_raw_signal_shadow_probe=True),
    )

    row = result.signal_rows[0]
    trade = result.paper_trades[0]
    assert row["blocked_reason"] is None
    assert row["deployment_class"] == "EXTENDED_ALPHA_QUALIFIED"
    assert row["legacy_extended_raw_signal_bridge"] is True
    assert row["shadow_only_probe"] is True
    assert trade["shadow_only_probe"] is True
    assert trade["deployment_class"] == "EXTENDED_ALPHA_QUALIFIED"
    assert trade["execution_tier"] == "initial_probe"
    # EAQ position pct is 15% (extended_alpha_initial_position_pct=0.15, extended_position_cap_pct=0.15)
    assert trade["initial_position_pct"] == 0.15
    assert trade["position_cap_pct"] == 0.15
    assert trade["paper_account_notional"] == 10000.0
    assert trade["target_notional"] == 1500.0
    assert trade["quantity"] == 14
    assert result.ledger.open_positions["HOOD"]["quantity"] == 14


def test_extended_alpha_tier_formally_allows_raw_daily_probe_with_reduced_size() -> None:
    candidate = {
        **_candidate("CELH", rank=1, state="WATCH", protocol="diagnostic_only"),
        "daily_selected": True,
        "daily_eligible": True,
        "initial_probe_eligible": True,
        "initial_position_pct": 0.02,
        "execution_tier": "initial_probe",
        "raw_signal_source": "phase12e_raw_signal",
        "short_horizon_score": 75.0,
        "entry_price": 100.0,
        "stop_price": 95.0,
        "liquidity_score": 65.0,
        "universe_tier": "EXTENDED",
        "top3_eligible": False,
        "actionable_eligible": False,
        "paper_trade_eligible": False,
        "watch_only": True,
        "first_cluster_flag": True,
    }

    result = simulate_shadow_run(
        [candidate],
        {"CELH": _quote("CELH")},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
        config=ShadowLiveConfig(
            allow_extended_raw_signal_shadow_probe=False,
            enable_extended_alpha_qualified_tier=True,
        ),
    )

    row = result.signal_rows[0]
    trade = result.paper_trades[0]
    assert row["blocked_reason"] is None
    assert row["deployment_class"] == "EXTENDED_ALPHA_QUALIFIED"
    assert row["legacy_extended_raw_signal_bridge"] is False
    assert row["initial_position_pct"] == 0.15
    assert trade["initial_position_pct"] == 0.15


def test_extended_raw_probe_without_cluster_permission_stays_watch_only() -> None:
    candidate = {
        **_candidate("CELH", rank=1, state="WATCH", protocol="diagnostic_only"),
        "daily_selected": True,
        "daily_eligible": True,
        "initial_probe_eligible": True,
        "initial_position_pct": 0.02,
        "execution_tier": "initial_probe",
        "raw_signal_source": "phase12e_raw_signal",
        "short_horizon_score": 75.0,
        "entry_price": 100.0,
        "stop_price": 95.0,
        "liquidity_score": 65.0,
        "universe_tier": "EXTENDED",
        "top3_eligible": False,
        "actionable_eligible": False,
        "paper_trade_eligible": False,
        "watch_only": True,
        "first_cluster_flag": False,
    }

    result = simulate_shadow_run(
        [candidate],
        {"CELH": _quote("CELH")},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
        config=ShadowLiveConfig(
            allow_extended_raw_signal_shadow_probe=False,
            enable_extended_alpha_qualified_tier=True,
        ),
    )

    row = result.signal_rows[0]
    assert result.paper_trades == []
    assert row["blocked_reason"] == "extended_watch_only"
    assert row["deployment_class"] == "EXTENDED_WATCH_ONLY"
    assert row["deployment_block_reason"] == "extended_not_in_first_or_strong_theme_cluster"


def test_strong_theme_cluster_allows_rank4_without_first_cluster_with_extended_ten_percent_size() -> None:
    candidate = {
        **_candidate("CELH", rank=4, state="WATCH", protocol="diagnostic_only"),
        "daily_selected": True,
        "daily_eligible": True,
        "initial_probe_eligible": False,
        "initial_probe_block_reason": "rank_over_initial_probe_limit",
        "initial_position_pct": 0.02,
        "execution_tier": "initial_probe",
        "raw_signal_source": "phase12e_raw_signal",
        "short_horizon_score": 75.0,
        "entry_price": 100.0,
        "stop_price": 95.0,
        "liquidity_score": 65.0,
        "universe_tier": "EXTENDED",
        "top3_eligible": False,
        "actionable_eligible": False,
        "paper_trade_eligible": False,
        "watch_only": True,
        "first_cluster_flag": False,
        "theme_cluster_pass": True,
        "theme_cluster_score": 0.86,
        "theme_cluster_reason": "semis theme breadth and 30m confirmation",
    }

    result = simulate_shadow_run(
        [candidate],
        {"CELH": _quote("CELH")},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
        config=ShadowLiveConfig(
            allow_extended_raw_signal_shadow_probe=False,
            enable_extended_alpha_qualified_tier=True,
        ),
    )

    row = result.signal_rows[0]
    trade = result.paper_trades[0]
    assert row["blocked_reason"] is None
    assert row["deployment_class"] == "EXTENDED_ALPHA_QUALIFIED"
    assert row["initial_probe_block_reason"] is None
    # rank=4 is within probe_rank_limit=5, so it enters via the standard topN path
    # (no longer needs the special theme-cluster bypass)
    assert row["mapping_rule"] == "daily_selected_topN_to_initial_probe"
    assert row["theme_cluster_pass"] is True
    assert trade["initial_position_pct"] == 0.15
    assert trade["position_cap_pct"] == 0.15
    assert trade["target_notional"] == 1500.0


def test_top3_rank_mode_blocks_first_cluster_rank4_but_default_allows() -> None:
    candidate = {
        **_candidate("CELH", rank=4, state="WATCH", protocol="diagnostic_only"),
        "daily_selected": True,
        "daily_eligible": True,
        "initial_probe_eligible": False,
        "initial_probe_block_reason": "rank_over_initial_probe_limit",
        "initial_position_pct": 0.02,
        "execution_tier": "initial_probe",
        "raw_signal_source": "phase12e_raw_signal",
        "short_horizon_score": 75.0,
        "entry_price": 100.0,
        "stop_price": 95.0,
        "liquidity_score": 65.0,
        "universe_tier": "EXTENDED",
        "top3_eligible": False,
        "actionable_eligible": False,
        "paper_trade_eligible": False,
        "watch_only": True,
        "first_cluster_flag": True,
        "cluster_id": "first_valid_cluster",
    }

    blocked = simulate_shadow_run(
        [candidate],
        {"CELH": _quote("CELH")},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
        config=ShadowLiveConfig(
            initial_probe_rank_mode="top3",
            allow_extended_raw_signal_shadow_probe=False,
            enable_extended_alpha_qualified_tier=True,
        ),
    )
    allowed = simulate_shadow_run(
        [candidate],
        {"CELH": _quote("CELH")},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
        config=ShadowLiveConfig(
            allow_extended_raw_signal_shadow_probe=False,
            enable_extended_alpha_qualified_tier=True,
        ),
    )

    assert blocked.paper_trades == []
    assert blocked.signal_rows[0]["blocked_reason"] == "extended_watch_only"
    assert allowed.paper_trades[0]["ticker"] == "CELH"
    assert allowed.signal_rows[0]["deployment_class"] == "EXTENDED_ALPHA_QUALIFIED"
    assert allowed.signal_rows[0]["initial_probe_block_reason"] is None
    # rank=4 is within probe_rank_limit=5; no cluster bypass needed
    assert allowed.signal_rows[0]["mapping_rule"] == "daily_selected_topN_to_initial_probe"


def test_core_rank4_first_cluster_can_trade_without_top3_flag_in_default_mode() -> None:
    candidate = {
        **_candidate("CELH", rank=4, state="WATCH", protocol="diagnostic_only"),
        "daily_selected": True,
        "daily_eligible": True,
        "initial_probe_eligible": False,
        "initial_probe_block_reason": "rank_over_initial_probe_limit",
        "entry_price": 100.0,
        "stop_price": 95.0,
        "liquidity_score": 65.0,
        "universe_tier": "CORE",
        "deployment_class": "CORE_DEPLOYABLE",
        "top3_eligible": False,
        "actionable_eligible": True,
        "paper_trade_eligible": True,
        "watch_only": False,
        "first_cluster_flag": True,
        "cluster_id": "first_valid_cluster",
    }

    result = simulate_shadow_run(
        [candidate],
        {"CELH": _quote("CELH")},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
        config=ShadowLiveConfig(
            initial_probe_rank_mode="first_cluster",
            core_position_cap_pct=0.15,
            initial_position_pct=0.15,
        ),
    )

    row = result.signal_rows[0]
    trade = result.paper_trades[0]
    assert row["blocked_reason"] is None
    # rank=4 is within probe_rank_limit=5, enters via topN path regardless of first_cluster_flag
    assert row["mapping_rule"] == "daily_selected_topN_to_initial_probe"
    assert trade["ticker"] == "CELH"
    assert trade["initial_position_pct"] == 0.15


def test_extended_watch_without_raw_phase12e_signal_still_blocks() -> None:
    candidate = {
        **_candidate("CRDO", rank=1, state="ACTIONABLE_SMALL_TRADE"),
        "universe_tier": "EXTENDED",
        "top3_eligible": False,
        "actionable_eligible": False,
        "paper_trade_eligible": False,
        "watch_only": True,
    }

    result = simulate_shadow_run(
        [candidate],
        {"CRDO": _quote("CRDO")},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
    )

    assert result.paper_trades == []
    assert result.signal_rows[0]["blocked_reason"] == "extended_watch_only"
    assert result.signal_rows[0]["deployment_class"] == "EXTENDED_WATCH_ONLY"
    assert result.signal_rows[0]["shadow_only_probe"] is False


@pytest.mark.parametrize(
    ("quote_kwargs", "blocked_reason"),
    [
        ({"bid": None}, "missing_bid_ask"),
        ({"ask": None}, "missing_bid_ask"),
        ({"quote_time": None}, "missing_quote_time"),
        ({"freshness_seconds": 31}, "stale_quote"),
        ({"market_session": "premarket"}, "outside_regular_session"),
    ],
)
def test_quote_freshness_blocks_fake_executable_fills(quote_kwargs: dict, blocked_reason: str) -> None:
    result = simulate_shadow_run(
        [_candidate("AAA", rank=1)],
        {"AAA": _quote("AAA", **quote_kwargs)},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
        config=ShadowLiveConfig(max_quote_age_seconds=30),
    )

    assert result.paper_trades == []
    assert result.signal_rows[0]["paper_trade_created"] is False
    assert result.signal_rows[0]["blocked_reason"] == blocked_reason


def test_fresh_regular_quote_after_hours_still_cannot_create_buy_trade() -> None:
    after_hours_ts = datetime(2026, 6, 10, 21, 30, tzinfo=timezone.utc)  # 17:30 ET

    result = simulate_shadow_run(
        [_candidate("AAA", rank=1)],
        {"AAA": _quote("AAA", freshness_seconds=1, market_session="regular")},
        run_timestamp=after_hours_ts,
        ledger=ShadowPositionLedger.empty(),
    )

    row = result.signal_rows[0]
    assert row["session_phase"] == "SESSION_CLOSED"
    assert row["blocked_reason"] == "outside_regular_trading_hours"
    assert row["paper_trade_created"] is False
    assert result.paper_trades == []


def test_weekend_fresh_regular_quote_cannot_create_exit_trade() -> None:
    weekend_ts = datetime(2026, 6, 13, 14, 30, tzinfo=timezone.utc)  # Saturday 10:30 ET
    ledger = ShadowPositionLedger.from_positions(
        {
            "AAA": {
                "ticker": "AAA",
                "quantity": 10,
                "entry_date": "2026-06-12",
                "entry_price": 100.0,
                "paper_trade_id": "entry-1",
            }
        }
    )

    result = simulate_shadow_run(
        [{"ticker": "AAA", "rank": 1, "signal_state": "EXIT", "protocol_name": "exit_engine"}],
        {"AAA": _quote("AAA", bid=99.0, ask=100.0, freshness_seconds=1, market_session="regular")},
        run_timestamp=weekend_ts,
        ledger=ledger,
    )

    row = result.signal_rows[0]
    assert row["session_phase"] == "SESSION_CLOSED"
    assert row["blocked_reason"] == "outside_regular_trading_hours"
    assert result.paper_trades == []
    assert "AAA" in result.ledger.open_positions


def test_buy_and_sell_fills_use_bid_ask_with_slippage_and_never_last() -> None:
    config = ShadowLiveConfig(slippage_bps=10)
    buy_result = simulate_shadow_run(
        [_candidate("AAA", rank=1)],
        {"AAA": _quote("AAA", bid=100.0, ask=101.0)},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
        config=config,
    )

    assert buy_result.paper_trades[0]["simulated_fill_price"] == pytest.approx(101.101)
    assert buy_result.paper_trades[0]["fill_price_source"] == "ask_plus_slippage"
    assert buy_result.paper_trades[0]["last"] == 100.5
    assert buy_result.paper_trades[0]["simulated_fill_price"] != 100.5

    ledger = ShadowPositionLedger.from_positions({"AAA": {"ticker": "AAA", "quantity": 1, "entry_price": 101.101}})
    sell_result = simulate_shadow_run(
        [{"ticker": "AAA", "rank": 1, "signal_state": "EXIT", "protocol_name": "risky_bucket_followthrough_protocol"}],
        {"AAA": _quote("AAA", bid=99.0, ask=100.0)},
        run_timestamp=RUN_TS,
        ledger=ledger,
        config=config,
    )

    assert sell_result.paper_trades[0]["side"] == "SELL"
    assert sell_result.paper_trades[0]["simulated_fill_price"] == pytest.approx(98.901)
    assert sell_result.paper_trades[0]["fill_price_source"] == "bid_minus_slippage"
    assert sell_result.paper_trades[0]["simulated_fill_price"] != 100.5


def test_slippage_outside_range_is_clamped_with_warning_and_wide_spread_warns() -> None:
    result = simulate_shadow_run(
        [_candidate("AAA", rank=1)],
        {"AAA": _quote("AAA", bid=90.0, ask=110.0)},
        run_timestamp=RUN_TS,
        ledger=ShadowPositionLedger.empty(),
        config=ShadowLiveConfig(slippage_bps=100, max_spread_bps=1000),
    )

    row = result.signal_rows[0]
    assert row["slippage_bps"] == 20
    assert "slippage_clamped" in row["warnings"]
    assert "wide_spread" in row["warnings"]
    assert row["spread_bps"] > 1000


def test_strict_dedupe_logs_duplicate_observation_without_second_trade() -> None:
    ledger = ShadowPositionLedger.empty()
    first = simulate_shadow_run(
        [_candidate("AAA", rank=1)],
        {"AAA": _quote("AAA")},
        run_timestamp=RUN_TS,
        ledger=ledger,
    )
    second = simulate_shadow_run(
        [_candidate("AAA", rank=1)],
        {"AAA": _quote("AAA")},
        run_timestamp=RUN_TS,
        ledger=first.ledger,
    )

    assert len(first.paper_trades) == 1
    assert second.paper_trades == []
    assert second.signal_rows[0]["paper_trade_created"] is False
    assert second.signal_rows[0]["blocked_reason"] == "same_ticker_daily_open_limit"
    assert "AAA" in second.ledger.open_positions


def test_three_minute_observations_do_not_create_new_trade_judgment_inside_same_15m_bucket() -> None:
    ledger = ShadowPositionLedger.empty()
    config = ShadowLiveConfig(
        cadence="3m",
        timestamp_bucket_minutes=3,
        trade_judgment_bucket_minutes=15,
    )

    first = simulate_shadow_run(
        [_candidate("AAA", rank=1)],
        {"AAA": _quote("AAA")},
        run_timestamp=datetime(2026, 6, 10, 14, 35, tzinfo=timezone.utc),
        ledger=ledger,
        config=config,
    )
    second = simulate_shadow_run(
        [_candidate("BBB", rank=1)],
        {"BBB": _quote("BBB")},
        run_timestamp=datetime(2026, 6, 10, 14, 38, tzinfo=timezone.utc),
        ledger=first.ledger,
        config=config,
    )
    third = simulate_shadow_run(
        [_candidate("CCC", rank=1)],
        {"CCC": _quote("CCC")},
        run_timestamp=datetime(2026, 6, 10, 14, 46, tzinfo=timezone.utc),
        ledger=second.ledger,
        config=config,
    )

    assert first.signal_rows[0]["timestamp_bucket"] == "2026-06-10T14:33:00+00:00"
    assert first.signal_rows[0]["trade_judgment_bucket"] == "2026-06-10T14:30:00+00:00"
    assert second.signal_rows[0]["timestamp_bucket"] == "2026-06-10T14:36:00+00:00"
    assert second.signal_rows[0]["trade_judgment_bucket"] == "2026-06-10T14:30:00+00:00"
    assert third.signal_rows[0]["trade_judgment_bucket"] == "2026-06-10T14:45:00+00:00"
    assert len(first.paper_trades) == 1
    assert second.paper_trades == []
    assert second.signal_rows[0]["blocked_reason"] == "duplicate_trade_judgment_bucket"
    assert len(third.paper_trades) == 1


def test_same_ticker_can_open_only_once_per_day_even_after_exit() -> None:
    ledger = ShadowPositionLedger.empty()
    first = simulate_shadow_run(
        [_candidate("AAA", rank=1)],
        {"AAA": _quote("AAA")},
        run_timestamp=datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc),
        ledger=ledger,
    )
    exit_run = simulate_shadow_run(
        [{"ticker": "AAA", "rank": 1, "signal_state": "EXIT", "protocol_name": "risky_bucket_followthrough_protocol"}],
        {"AAA": _quote("AAA", bid=99.0, ask=100.0)},
        run_timestamp=datetime(2026, 6, 10, 14, 45, tzinfo=timezone.utc),
        ledger=first.ledger,
    )
    reopen = simulate_shadow_run(
        [_candidate("AAA", rank=1)],
        {"AAA": _quote("AAA")},
        run_timestamp=datetime(2026, 6, 10, 15, 0, tzinfo=timezone.utc),
        ledger=exit_run.ledger,
    )

    assert exit_run.paper_trades[0]["side"] == "SELL"
    assert "AAA" not in exit_run.ledger.open_positions
    assert reopen.paper_trades == []
    assert reopen.signal_rows[0]["blocked_reason"] == "same_ticker_daily_open_limit"


def test_recent_exit_cooldown_blocks_next_day_reentry_from_same_signal() -> None:
    first = simulate_shadow_run(
        [_candidate("AAA", rank=1)],
        {"AAA": _quote("AAA")},
        run_timestamp=datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc),
        ledger=ShadowPositionLedger.empty(),
    )
    exit_run = simulate_shadow_run(
        [{"ticker": "AAA", "rank": 1, "signal_state": "EXIT", "protocol_name": "risky_bucket_followthrough_protocol"}],
        {"AAA": _quote("AAA", bid=99.0, ask=100.0)},
        run_timestamp=datetime(2026, 6, 10, 15, 0, tzinfo=timezone.utc),
        ledger=first.ledger,
    )
    reopen = simulate_shadow_run(
        [_candidate("AAA", rank=1)],
        {"AAA": _quote("AAA")},
        run_timestamp=datetime(2026, 6, 11, 14, 30, tzinfo=timezone.utc),
        ledger=exit_run.ledger,
    )

    assert ("2026-06-10", "AAA") in exit_run.ledger.closed_dates
    assert reopen.paper_trades == []
    assert reopen.signal_rows[0]["blocked_reason"] == "recent_exit_cooldown"
    assert reopen.signal_rows[0]["initial_probe_block_reason"] == "recent_exit_cooldown:2026-06-10"


def test_sell_trade_records_realized_pnl_and_return_from_open_position() -> None:
    config = ShadowLiveConfig(slippage_bps=10)
    ledger = ShadowPositionLedger.from_positions({"AAA": {"ticker": "AAA", "quantity": 10, "entry_price": 101.101}})

    result = simulate_shadow_run(
        [{"ticker": "AAA", "rank": 1, "signal_state": "EXIT", "protocol_name": "risky_bucket_followthrough_protocol"}],
        {"AAA": _quote("AAA", bid=110.0, ask=111.0)},
        run_timestamp=RUN_TS,
        ledger=ledger,
        config=config,
    )

    trade = result.paper_trades[0]
    expected_fill = pytest.approx(109.89)
    expected_pnl = pytest.approx((109.89 - 101.101) * 10)
    expected_return = pytest.approx(round(109.89 / 101.101 - 1.0, 6))
    assert trade["side"] == "SELL"
    assert trade["simulated_fill_price"] == expected_fill
    assert trade["realized_pnl"] == expected_pnl
    assert trade["realized_return"] == expected_return


def test_exit_trim_sells_only_exit_size_pct_and_keeps_remaining_position() -> None:
    config = ShadowLiveConfig(slippage_bps=10)
    ledger = ShadowPositionLedger.from_positions({"AAA": {"ticker": "AAA", "quantity": 10, "entry_price": 100.0}})

    result = simulate_shadow_run(
        [
            {
                "ticker": "AAA",
                "rank": 1,
                "signal_state": "EXIT",
                "protocol_name": "exit_engine",
                "exit_decision": "trim",
                "exit_trigger": "profit_protection",
                "exit_size_pct": 0.5,
            }
        ],
        {"AAA": _quote("AAA", bid=110.0, ask=111.0)},
        run_timestamp=RUN_TS,
        ledger=ledger,
        config=config,
    )

    trade = result.paper_trades[0]
    assert trade["side"] == "SELL"
    assert trade["quantity"] == 5
    assert trade["realized_pnl"] == pytest.approx((109.89 - 100.0) * 5)
    assert result.ledger.open_positions["AAA"]["quantity"] == 5
    assert result.ledger.open_positions["AAA"]["profit_protection_taken"] is True
    # stop raised to breakeven (entry_price = 100.0) after profit_protection
    assert result.ledger.open_positions["AAA"]["stop_price"] == 100.0


def test_execution_metrics_prefer_closed_trade_ledger_basis_over_forward_only_returns() -> None:
    histories = {
        "AAA": pd.DataFrame(
            [
                {"Close": 100.0},
                {"Close": 101.0},
                {"Close": 102.0},
            ],
            index=pd.to_datetime(
                [
                    "2026-06-10T14:30:00Z",
                    "2026-06-10T15:00:00Z",
                    "2026-06-10T15:30:00Z",
                ],
                utc=True,
            ),
        ),
        "QQQ": pd.DataFrame(
            [
                {"Close": 400.0},
                {"Close": 401.0},
                {"Close": 402.0},
            ],
            index=pd.to_datetime(
                [
                    "2026-06-10T14:30:00Z",
                    "2026-06-10T15:00:00Z",
                    "2026-06-10T15:30:00Z",
                ],
                utc=True,
            ),
        ),
    }
    trades = [
        {
            "paper_trade_id": "buy-1",
            "ticker": "AAA",
            "side": "BUY",
            "timestamp": "2026-06-10T14:30:00+00:00",
            "simulated_fill_price": 100.0,
            "quantity": 10,
            "execution_tier": "initial_probe",
        },
        {
            "paper_trade_id": "sell-1",
            "ticker": "AAA",
            "side": "SELL",
            "timestamp": "2026-06-10T15:00:00+00:00",
            "simulated_fill_price": 110.0,
            "quantity": 10,
            "realized_pnl": 100.0,
            "realized_return": 0.10,
            "execution_tier": "exit",
        },
    ]

    metrics = _execution_metrics(trades, histories)

    assert metrics["primary_pnl_basis"] == "strict_exit_ledger"
    assert metrics["closed_trade_count"] == 1
    assert metrics["net_realized_return"] == pytest.approx(0.10)
    assert metrics["win_rate"] == pytest.approx(1.0)


def test_execution_metrics_include_portfolio_equity_curve_from_initial_capital() -> None:
    histories = {
        "AAA": pd.DataFrame(
            [{"Close": 100.0}, {"Close": 110.0}],
            index=pd.to_datetime(["2026-06-10T14:30:00Z", "2026-06-11T14:30:00Z"], utc=True),
        ),
    }
    trades = [
        {
            "paper_trade_id": "buy-1",
            "ticker": "AAA",
            "side": "BUY",
            "timestamp": "2026-06-10T14:30:00+00:00",
            "simulated_fill_price": 100.0,
            "quantity": 20,
            "execution_tier": "initial_probe",
        },
        {
            "paper_trade_id": "sell-1",
            "ticker": "AAA",
            "side": "SELL",
            "timestamp": "2026-06-11T14:30:00+00:00",
            "simulated_fill_price": 110.0,
            "quantity": 20,
            "realized_pnl": 200.0,
            "realized_return": 0.10,
            "entry_fill_price": 100.0,
            "entry_timestamp": "2026-06-10T14:30:00+00:00",
            "execution_tier": "exit",
        },
    ]

    metrics = _execution_metrics(trades, histories)

    assert metrics["portfolio_initial_capital"] == pytest.approx(10000.0)
    assert metrics["portfolio_final_equity"] == pytest.approx(10200.0)
    assert metrics["portfolio_total_return"] == pytest.approx(0.02)
    assert metrics["portfolio_max_gross_exposure"] == pytest.approx(2000.0)
    assert metrics["portfolio_max_gross_exposure_pct"] == pytest.approx(0.20)
    assert metrics["portfolio_equity_curve"][-1]["equity"] == pytest.approx(10200.0)


def test_historical_exit_candidate_reconstructs_hard_stop_from_open_position() -> None:
    bars = pd.DataFrame(
        [
            {"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0},
            {"Open": 95.0, "High": 96.0, "Low": 90.0, "Close": 93.0},
        ],
        index=pd.to_datetime(
            [
                "2026-06-10T14:30:00Z",
                "2026-06-11T14:30:00Z",
            ],
            utc=True,
        ),
    )
    quote = _quote("AAA", bid=92.0, ask=93.0, quote_time=datetime(2026, 6, 11, 14, 30, tzinfo=timezone.utc))
    open_position = {
        "ticker": "AAA",
        "entry_date": "2026-06-10",
        "entry_price": 100.0,
        "quantity": 10,
        "stop_price": 94.0,
        "paper_trade_id": "buy-1",
    }

    candidate = phase12e_supply._build_historical_exit_candidate(
        ticker="AAA",
        open_position=open_position,
        bars=bars,
        quote=quote,
        ts=pd.Timestamp("2026-06-11T14:30:00Z"),
        benchmark_bars=None,
    )

    assert candidate is not None
    assert candidate["signal_state"] == "EXIT"
    assert candidate["exit_trigger"] == "hard_stop"
    assert candidate["protocol_name"] == "risky_bucket_followthrough_protocol"
    assert candidate["exit_decision"]["trigger"] == "hard_stop"

    result = simulate_shadow_run(
        [candidate],
        {"AAA": quote},
        run_timestamp=datetime(2026, 6, 11, 14, 30, tzinfo=timezone.utc),
        ledger=ShadowPositionLedger.from_positions({"AAA": open_position}),
    )
    assert result.signal_rows[0]["exit_trigger"] == "hard_stop"
    assert result.paper_trades[0]["exit_trigger"] == "hard_stop"


def test_historical_exit_candidate_returns_none_when_no_exit_rule_fires() -> None:
    bars = pd.DataFrame(
        [
            {"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0},
            {"Open": 101.0, "High": 103.0, "Low": 100.0, "Close": 102.0},
        ],
        index=pd.to_datetime(
            [
                "2026-06-10T14:30:00Z",
                "2026-06-11T14:30:00Z",
            ],
            utc=True,
        ),
    )
    quote = _quote("AAA", bid=101.5, ask=102.5, quote_time=datetime(2026, 6, 11, 14, 30, tzinfo=timezone.utc))
    open_position = {
        "ticker": "AAA",
        "entry_date": "2026-06-10",
        "entry_price": 100.0,
        "quantity": 10,
        "stop_price": 94.0,
        "paper_trade_id": "buy-1",
    }

    candidate = phase12e_supply._build_historical_exit_candidate(
        ticker="AAA",
        open_position=open_position,
        bars=bars,
        quote=quote,
        ts=pd.Timestamp("2026-06-11T14:30:00Z"),
        benchmark_bars=None,
    )

    assert candidate is None


def test_historical_exit_candidate_does_not_time_stop_on_same_day_30m_path() -> None:
    index = pd.date_range("2026-06-10T14:30:00Z", periods=12, freq="30min")
    bars = pd.DataFrame(
        [{"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.5, "Volume": 100000} for _ in index],
        index=index,
    )
    quote = _quote("AAA", bid=100.4, ask=100.6, quote_time=index[-1].to_pydatetime())
    open_position = {
        "ticker": "AAA",
        "entry_date": "2026-06-10",
        "entry_price": 100.0,
        "quantity": 10,
        "stop_price": 94.0,
        "paper_trade_id": "buy-1",
    }

    candidate = phase12e_supply._build_historical_exit_candidate(
        ticker="AAA",
        open_position=open_position,
        bars=bars,
        quote=quote,
        ts=index[-1],
        benchmark_bars=None,
    )

    assert candidate is None


def test_e3_daily_supply_checks_existing_positions_when_no_new_daily_candidate() -> None:
    bars = pd.DataFrame(
        [
            {"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 100000},
            {"Open": 92.0, "High": 93.0, "Low": 90.0, "Close": 91.0, "Volume": 100000},
        ],
        index=pd.to_datetime(
            [
                "2026-06-10T14:30:00Z",
                "2026-06-11T14:30:00Z",
            ],
            utc=True,
        ),
    )
    qqq = pd.DataFrame(
        [
            {"Open": 400.0, "High": 401.0, "Low": 399.0, "Close": 400.0, "Volume": 100000},
            {"Open": 400.0, "High": 401.0, "Low": 399.0, "Close": 400.0, "Volume": 100000},
        ],
        index=bars.index,
    )
    daily_candidates = [
        {
            "ticker": "AAA",
            "entry_date": "2026-06-10",
            "rank": 1,
            "first_cluster_flag": True,
            "phase12e_raw_signal_source": "phase12e_daily_selector_artifact",
            "short_horizon_score": 65.0,
            "raw_signal_source": "phase12e",
            "risk_bucket": "risky_bucket",
            "initial_position_pct": 0.02,
            "followthrough_add_eligible": False,
            "same_day_add_allowed": False,
            "daily_selected": True,
            "daily_eligible": True,
            "initial_probe_eligible": True,
            "universe_tier": "CORE",
            "top3_eligible": True,
            "actionable_eligible": True,
            "paper_trade_eligible": True,
            "watch_only": False,
        }
    ]

    _rows, trades, _daily, _diagnostics = phase12e_supply._run_e3_daily_supply_variant(
        daily_candidates=daily_candidates,
        histories={"AAA": bars, "QQQ": qqq},
        cfg=ShadowLiveConfig(cadence="30m", timestamp_bucket_minutes=30, trade_judgment_bucket_minutes=30),
        price_mode="close",
    )

    assert [trade["side"] for trade in trades] == ["BUY", "SELL"]
    assert trades[1]["exit_trigger"] == "hard_stop"
