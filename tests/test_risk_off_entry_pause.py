from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from mypeice.agents.investment.shadow_live.execution_gate import PortfolioExecutionGate
from mypeice.agents.investment.shadow_live.paper_execution_simulator import ShadowLiveConfig
from mypeice.agents.investment.shadow_live.risk_off_regime_v2_shadow import compute_risk_off_regime_v2_shadow
from mypeice.agents.investment.shadow_live.risk_off_signal import compute_risk_off_state
from scripts.phase13_schwab_shadow_live import (
    _apply_risk_off_entry_pause,
    run_phase13_snapshot,
)


AS_OF = datetime(2026, 6, 16, 14, 35, tzinfo=timezone.utc)


class _SafeClient:
    def get_quotes(self, tickers):
        return {
            ticker: {
                "ticker": ticker,
                "bid": 100.0,
                "ask": 101.0,
                "last": 100.5,
                "mark": 100.6,
                "quote_time": AS_OF,
                "freshness_seconds": 3,
                "market_session": "regular",
                "source": "safe_fake",
            }
            for ticker in tickers
        }


def _probe(ticker: str, rank: int = 1) -> dict:
    return {"ticker": ticker, "rank": rank, "followthrough_add_eligible": False}


def _add(ticker: str, rank: int = 1) -> dict:
    return {"ticker": ticker, "rank": rank, "followthrough_add_eligible": True}


def _risk_off_state(value: bool = True) -> dict:
    return {
        "date": AS_OF.date().isoformat(),
        "risk_off": value,
        "last_close": 100.0,
        "sma200": 110.0,
        "error": None,
    }


# ---- §2 signal -------------------------------------------------------------


def test_signal_risk_off_when_below_sma_for_confirm_days():
    # 200 closes at 120, then last close drops below the ~120 sma200.
    closes = [120.0] * 200 + [100.0]
    cfg = ShadowLiveConfig(risk_off_confirm_days=1)
    state = compute_risk_off_state(cfg=cfg, as_of=AS_OF, closes=closes)
    assert state["risk_off"] is True
    assert state["last_close"] == 100.0
    assert state["error"] is None


def test_signal_risk_on_when_reclaims_sma():
    closes = [100.0] * 200 + [130.0]
    cfg = ShadowLiveConfig(risk_off_confirm_days=1)
    state = compute_risk_off_state(cfg=cfg, as_of=AS_OF, closes=closes)
    assert state["risk_off"] is False


def test_signal_hysteresis_confirm_days_two_only_one_day_below():
    # confirm_days=2 but only the most recent close is below sma200 → still risk_on.
    closes = [120.0] * 200 + [125.0, 100.0]
    cfg = ShadowLiveConfig(risk_off_confirm_days=2, short_term_risk_off_enabled=False)
    state = compute_risk_off_state(cfg=cfg, as_of=AS_OF, closes=closes)
    assert state["risk_off"] is False


def test_signal_fail_open_when_data_unavailable():
    def boom(symbol: str):
        raise RuntimeError("network down")

    cfg = ShadowLiveConfig()
    state = compute_risk_off_state(cfg=cfg, as_of=AS_OF, fetcher=boom)
    assert state["risk_off"] is False
    assert state["error"] is not None


def test_signal_short_term_risk_off_when_qqq_breaks_20dma_with_3d_drawdown():
    closes = [100.0] * 200 + [120.0] * 17 + [118.0, 116.0, 114.0]
    cfg = ShadowLiveConfig(risk_off_confirm_days=1)
    state = compute_risk_off_state(cfg=cfg, as_of=AS_OF, closes=closes)

    assert state["long_term_risk_off"] is False
    assert state["short_term_risk_state"] == "RISK_OFF_SHORT"
    assert state["short_term_risk_off"] is True
    assert state["risk_off"] is True
    assert state["action"] == "REDUCE_ENTRIES"
    assert state["source"] == "qqq_200dma+short_term_tape"
    assert "qqq_below_20dma" in state["short_term_reasons"]
    assert "qqq_3d_drawdown" in state["short_term_reasons"]


def test_signal_short_term_warning_when_qqq_only_breaks_20dma():
    closes = [100.0] * 200 + [120.0] * 19 + [118.0]
    cfg = ShadowLiveConfig(risk_off_confirm_days=1)
    state = compute_risk_off_state(cfg=cfg, as_of=AS_OF, closes=closes)

    assert state["long_term_risk_off"] is False
    assert state["short_term_risk_state"] == "RISK_WARNING_SHORT"
    assert state["short_term_warning"] is True
    assert state["short_term_risk_off"] is False
    assert state["risk_off"] is False
    assert state["action"] == "NORMAL"


# ---- §2b v2 shadow regime --------------------------------------------------


def test_v2_shadow_regime_warns_when_pool_breadth_breaks_before_qqq_200dma():
    qqq_state = {
        "date": AS_OF.date().isoformat(),
        "risk_off": False,
        "last_close": 120.0,
        "sma200": 100.0,
        "error": None,
    }
    pool_closes = {
        "AAA": [100.0] * 60 + [80.0],
        "BBB": [100.0] * 60 + [82.0],
        "CCC": [100.0] * 60 + [120.0],
        "DDD": [100.0] * 60 + [121.0],
    }

    state = compute_risk_off_regime_v2_shadow(
        cfg=ShadowLiveConfig(),
        as_of=AS_OF,
        qqq_state=qqq_state,
        pool_closes=pool_closes,
    )

    assert state["state"] == "RISK_WARNING"
    assert state["action"] == "warn_only"
    assert state["pool_above_50dma_pct"] == 0.5
    assert "pool_breadth_50dma_weak" in state["warnings"]


def test_v2_shadow_regime_preserves_hard_risk_off_when_v1_is_active():
    state = compute_risk_off_regime_v2_shadow(
        cfg=ShadowLiveConfig(),
        as_of=AS_OF,
        qqq_state=_risk_off_state(True),
        pool_closes={"AAA": [100.0] * 60 + [120.0]},
    )

    assert state["state"] == "RISK_OFF"
    assert state["action"] == "pause_entries"
    assert state["primary_signal"] == "qqq_200dma"


def test_v2_shadow_regime_is_observational_when_inputs_are_missing():
    state = compute_risk_off_regime_v2_shadow(
        cfg=ShadowLiveConfig(),
        as_of=AS_OF,
        qqq_state=_risk_off_state(False),
        pool_closes=None,
    )

    assert state["state"] == "RISK_ON"
    assert state["action"] == "normal"
    assert state["pool_above_50dma_pct"] is None
    assert "pool_breadth_unavailable" in state["warnings"]


# ---- §3 entry gate ---------------------------------------------------------


def test_gate_blocks_all_probes_when_risk_off():
    candidates = [_probe("AAA"), _probe("BBB", rank=2)]
    cfg = ShadowLiveConfig(risk_off_pause_enabled=True)
    gated, state = _apply_risk_off_entry_pause(
        candidates, cfg=cfg, run_timestamp=AS_OF, state=_risk_off_state(True), override_active=False
    )
    assert all(row["blocked_reason"] == "risk_off_pause" for row in gated)
    assert all(row["risk_off_paused"] for row in gated)
    assert state["action"] == "PAUSE_ENTRIES"
    assert state["paused_count"] == 2


def test_gate_allows_adds_when_pause_adds_disabled():
    candidates = [_probe("AAA"), _add("BBB", rank=2)]
    cfg = ShadowLiveConfig(risk_off_pause_enabled=True, risk_off_pause_adds=False)
    gated, _ = _apply_risk_off_entry_pause(
        candidates, cfg=cfg, run_timestamp=AS_OF, state=_risk_off_state(True), override_active=False
    )
    blocked = {row["ticker"]: row.get("blocked_reason") for row in gated}
    assert blocked["AAA"] == "risk_off_pause"
    assert blocked["BBB"] is None


def test_gate_noop_when_risk_on():
    candidates = [_probe("AAA"), _add("BBB", rank=2)]
    cfg = ShadowLiveConfig(risk_off_pause_enabled=True)
    gated, state = _apply_risk_off_entry_pause(
        candidates, cfg=cfg, run_timestamp=AS_OF, state=_risk_off_state(False), override_active=False
    )
    assert all(row.get("blocked_reason") is None for row in gated)
    assert all(not row.get("risk_off_paused") for row in gated)
    assert state["action"] == "NORMAL"


def test_gate_override_allows_entries_and_marks_them():
    candidates = [_probe("AAA"), _probe("BBB", rank=2)]
    cfg = ShadowLiveConfig(risk_off_pause_enabled=True)
    gated, state = _apply_risk_off_entry_pause(
        candidates, cfg=cfg, run_timestamp=AS_OF, state=_risk_off_state(True), override_active=True
    )
    assert all(row.get("blocked_reason") is None for row in gated)
    assert all(row.get("risk_off_override") for row in gated)
    assert state["action"] == "NORMAL"


# ---- §3 wiring into the snapshot ------------------------------------------


def _entry_candidate(ticker: str, rank: int) -> dict:
    return {
        "ticker": ticker,
        "rank": rank,
        "signal_state": "ACTIONABLE_SMALL_TRADE",
        "daily_selected": True,
        "daily_eligible": True,
        "initial_probe_eligible": True,
        "deployment_class": "CORE_DEPLOYABLE",
        "paper_trade_eligible": True,
        "watch_only": False,
        "top3_eligible": True,
        "actionable_eligible": True,
        "entry_price": 100.0,
        "stop_price": 94.0,
        "liquidity_score": 80,
    }


def test_snapshot_blocks_all_entries_when_risk_off(tmp_path):
    candidates = [_entry_candidate(t, i) for i, t in enumerate(["AAA", "BBB", "CCC"], start=1)]
    result = run_phase13_snapshot(
        candidates=candidates,
        market_data_client=_SafeClient(),
        output_dir=tmp_path,
        run_timestamp=AS_OF,
        config=ShadowLiveConfig(cadence="30m", timestamp_bucket_minutes=30, trade_judgment_bucket_minutes=30),
        execution_gate=None,
        risk_off_state=_risk_off_state(True),
    )
    trades_path = tmp_path / "shadow_paper_trades.jsonl"
    buys = [
        json.loads(line)
        for line in (trades_path.read_text(encoding="utf-8").splitlines() if trades_path.exists() else [])
        if line.strip() and json.loads(line)["side"] == "BUY"
    ]
    assert buys == []
    assert result["daily_report"]["risk_off_regime"]["action"] == "PAUSE_ENTRIES"
    assert result["daily_report"]["risk_off_regime"]["paused_count"] == 3
    assert result["daily_report"]["risk_off_regime_v2_shadow"]["state"] == "RISK_OFF"
    assert result["daily_report"]["risk_off_regime_v2_shadow"]["action"] == "pause_entries"


def test_gate_does_not_hard_pause_short_term_risk_off_rows():
    state = compute_risk_off_state(
        cfg=ShadowLiveConfig(risk_off_confirm_days=1),
        as_of=AS_OF,
        closes=[100.0] * 200 + [120.0] * 17 + [118.0, 116.0, 114.0],
    )
    gated, regime = _apply_risk_off_entry_pause(
        [_probe("AAA"), _probe("BBB", rank=2)],
        cfg=ShadowLiveConfig(risk_off_pause_enabled=True),
        run_timestamp=AS_OF,
        state=state,
        override_active=False,
    )

    assert [row.get("blocked_reason") for row in gated] == [None, None]
    assert all(row["risk_off_state"]["short_term_risk_state"] == "RISK_OFF_SHORT" for row in gated)
    assert regime["action"] == "REDUCE_ENTRIES"
    assert regime["paused_count"] == 0


def test_snapshot_short_term_risk_off_degrades_to_one_half_size_buy(tmp_path):
    candidates = [_entry_candidate(t, i) for i, t in enumerate(["AAA", "BBB", "CCC"], start=1)]
    state = compute_risk_off_state(
        cfg=ShadowLiveConfig(risk_off_confirm_days=1),
        as_of=AS_OF,
        closes=[100.0] * 200 + [120.0] * 17 + [118.0, 116.0, 114.0],
    )
    result = run_phase13_snapshot(
        candidates=candidates,
        market_data_client=_SafeClient(),
        output_dir=tmp_path,
        run_timestamp=AS_OF,
        config=ShadowLiveConfig(cadence="30m", timestamp_bucket_minutes=30, trade_judgment_bucket_minutes=30),
        execution_gate=PortfolioExecutionGate(max_new_buys_per_day=3, max_concurrent_positions=5, max_gross_exposure_pct=0.9),
        risk_off_state=state,
    )
    trades_path = tmp_path / "shadow_paper_trades.jsonl"
    buys = [
        json.loads(line)
        for line in (trades_path.read_text(encoding="utf-8").splitlines() if trades_path.exists() else [])
        if line.strip() and json.loads(line)["side"] == "BUY"
    ]

    assert [row["ticker"] for row in buys] == ["AAA"]
    assert buys[0]["initial_position_pct"] == 0.1
    assert buys[0]["position_cap_pct"] == 0.1
    assert result["daily_report"]["risk_off_regime"]["short_term_risk_state"] == "RISK_OFF_SHORT"
    assert result["daily_report"]["risk_off_regime"]["action"] == "REDUCE_ENTRIES"
    assert result["daily_report"]["risk_off_regime"]["paused_count"] == 0
    assert result["daily_report"]["execution_gate"]["daily_new_buys"] == {AS_OF.date().isoformat(): 1}


def test_snapshot_risk_off_rows_bypass_portfolio_gate_and_remain_auditable(tmp_path):
    candidates = [_entry_candidate(t, i) for i, t in enumerate(["AAA", "BBB", "CCC"], start=1)]
    result = run_phase13_snapshot(
        candidates=candidates,
        market_data_client=_SafeClient(),
        output_dir=tmp_path,
        run_timestamp=AS_OF,
        config=ShadowLiveConfig(cadence="30m", timestamp_bucket_minutes=30, trade_judgment_bucket_minutes=30),
        risk_off_state=_risk_off_state(True),
    )
    signals = [
        json.loads(line)
        for line in (tmp_path / "shadow_signal_ledger.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [row["ticker"] for row in signals] == ["AAA", "BBB", "CCC"]
    assert all(row["blocked_reason"] == "risk_off_pause" for row in signals)
    assert result["daily_report"]["execution_gate"]["daily_new_buys"] == {}
    assert result["daily_report"]["risk_off_regime"]["paused_count"] == 3


class _LowBidClient:
    """Quotes low enough to trip a hard stop on an open position."""

    def __init__(self, bid: float) -> None:
        self.bid = bid

    def get_quotes(self, tickers):
        return {
            ticker: {
                "ticker": ticker,
                "bid": self.bid,
                "ask": self.bid + 1.0,
                "last": self.bid + 0.5,
                "mark": self.bid + 0.6,
                "quote_time": AS_OF,
                "market_session": "regular",
                "source": "low_bid_fake",
            }
            for ticker in tickers
        }


def test_snapshot_stops_buys_but_still_sells_when_risk_off(tmp_path):
    """The core 停买不停卖 contract: risk-off blocks entries, exits still fire."""
    from mypeice.agents.investment.shadow_live.shadow_position_ledger import save_position_ledger
    from mypeice.agents.investment.shadow_live.paper_execution_simulator import ShadowPositionLedger

    save_position_ledger(
        tmp_path / "shadow_positions.json",
        ShadowPositionLedger.from_positions(
            {
                "AAA": {
                    "ticker": "AAA",
                    "quantity": 10,
                    "entry_date": (AS_OF.date() - timedelta(days=1)).isoformat(),
                    "entry_price": 100.0,
                    "paper_trade_id": "entry-1",
                    "position_cap_pct": 0.15,
                    "paper_account_notional": 10_000.0,
                    "target_notional": 1_500.0,
                }
            }
        ),
    )
    candidates = [_entry_candidate(t, i) for i, t in enumerate(["BBB", "CCC"], start=1)]
    result = run_phase13_snapshot(
        candidates=candidates,
        market_data_client=_LowBidClient(bid=87.0),
        output_dir=tmp_path,
        run_timestamp=AS_OF,
        config=ShadowLiveConfig(cadence="30m", timestamp_bucket_minutes=30, trade_judgment_bucket_minutes=30),
        execution_gate=None,
        risk_off_state=_risk_off_state(True),
    )
    trades = [
        json.loads(line)
        for line in (tmp_path / "shadow_paper_trades.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    sells = [t for t in trades if t["side"] == "SELL"]
    buys = [t for t in trades if t["side"] == "BUY"]
    # 不停卖: the open AAA position still exits on its hard stop.
    assert [t["ticker"] for t in sells] == ["AAA"]
    assert sells[0]["exit_trigger"] == "hard_stop"
    # 停买: no new entries opened despite BBB/CCC being actionable.
    assert buys == []
    assert result["daily_report"]["risk_off_regime"]["action"] == "PAUSE_ENTRIES"
