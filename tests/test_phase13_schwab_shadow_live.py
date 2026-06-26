from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mypeice.api import main
from mypeice.agents.investment.shadow_live.paper_execution_simulator import (
    ShadowLiveConfig,
    ShadowPositionLedger,
    simulate_shadow_run,
)
from mypeice.agents.investment.shadow_live.quantstats_performance import (
    build_phase13_quantstats_performance,
    read_phase13_quantstats_summary,
)
from mypeice.agents.investment.shadow_live.realtime_signal_logger import append_csv, append_jsonl
from mypeice.agents.investment.shadow_live.schwab_market_data import MarketDataQuote
from mypeice.agents.investment.shadow_live.schwab_market_data import (
    MarketDataOnlyClient,
    SchwabMarketDataAdapter,
)
from mypeice.agents.investment.shadow_live.daily_selector_artifact import (
    write_live_daily_selector_artifact,
)
from mypeice.agents.investment.shadow_live.trade_email_notification import (
    ShadowTradeEmailNotifier,
)
from mypeice.agents.investment.shadow_live.execution_gate import PortfolioExecutionGate
from scripts.phase13_schwab_shadow_live import (
    _build_blocker_attribution,
    _exit_candidates_from_open_positions,
    _intraday_rows_at_or_before,
    _live_buyday_entry_confirmed,
    _update_open_position_mark_paths,
    refresh_phase13_quote_cache,
    run_phase13_parallel_selector_accounts,
    run_phase13_snapshot,
)
from mypeice.agents.investment.shadow_live.shadow_position_ledger import (
    load_position_ledger,
    save_position_ledger,
)


RUN_TS = datetime(2026, 6, 10, 14, 35, tzinfo=timezone.utc)
LESTER_V1_OPEN_TS = datetime(2026, 6, 24, 13, 35, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _disable_real_trade_email(monkeypatch):
    monkeypatch.setenv("SHADOW_TRADE_EMAIL_ENABLED", "0")


@dataclass
class FakeBrokerAccount:
    broker: str = "schwab"
    account_id_hash: str = "HASH123"
    account_type: str = "brokerage"
    display_name: str = "Schwab ****1234"
    currency: str = "USD"


@dataclass
class FakeBrokerPosition:
    broker: str = "schwab"
    account_id_hash: str = "HASH123"
    ticker: str = "NVDA"
    quantity: float = 2.0
    market_value: float = 402.0
    average_cost: float = 180.0
    current_price: float = 201.0
    unrealized_pnl: float = 42.0
    unrealized_pnl_pct: float = 11.67
    asset_type: str = "stock"


@dataclass
class FakeBrokerBalance:
    broker: str = "schwab"
    account_id_hash: str = "HASH123"
    cash_available: float = 1000.0
    cash_settled: float = 900.0
    buying_power: float = 1000.0
    margin_buying_power: float = 0.0
    currency: str = "USD"


class SafeMarketDataClient:
    def __init__(self) -> None:
        self.calls = []

    def get_quotes(self, tickers):
        self.calls.append(list(tickers))
        return {
            ticker: {
                "ticker": ticker,
                "bid": 100.0,
                "ask": 101.0,
                "last": 100.5,
                "mark": 100.6,
                "quote_time": RUN_TS,
                "freshness_seconds": 3,
                "market_session": "regular",
                "source": "safe_fake",
            }
            for ticker in tickers
        }


class SequenceMarketDataClient:
    def __init__(self, *, quote_time: datetime, bid: float) -> None:
        self.quote_time = quote_time
        self.bid = bid
        self.calls = []

    def get_quotes(self, tickers):
        self.calls.append(list(tickers))
        return {
            ticker: {
                "ticker": ticker,
                "bid": self.bid,
                "ask": self.bid + 1.0,
                "last": self.bid + 0.5,
                "mark": self.bid + 0.6,
                "quote_time": self.quote_time,
                "market_session": "regular",
                "source": "sequence_fake",
            }
            for ticker in tickers
        }


class OrderCapableClient(SafeMarketDataClient):
    def place_order(self):  # pragma: no cover - must never be callable
        raise AssertionError("Phase 13 attempted live order placement")


class FakeSchwabMarketDataRequestClient:
    def __init__(self, quote_time_ms: int) -> None:
        self.quote_time_ms = quote_time_ms
        self.calls = []

    def market_data_request(self, method, path, params=None):
        self.calls.append((method, path, params))
        return {
            "AAA": {
                "quote": {
                    "bidPrice": 100.0,
                    "askPrice": 100.2,
                    "lastPrice": 100.1,
                    "mark": 100.15,
                    "quoteTime": self.quote_time_ms,
                    "securityStatus": "Normal",
                }
            }
        }


class SafeLiveBrokerClient:
    broker_name = "schwab"

    def is_connected(self):
        return True

    def get_accounts(self):
        return [FakeBrokerAccount()]

    def get_positions(self, account_id_hash):
        assert account_id_hash == "HASH123"
        return [FakeBrokerPosition()]

    def get_balance(self, account_id_hash):
        assert account_id_hash == "HASH123"
        return FakeBrokerBalance()


class CapturingTradeEmailNotifier:
    def __init__(self) -> None:
        self.calls = []

    def send_trade_notifications(self, trades, *, run_timestamp, daily_report=None):
        self.calls.append(
            {
                "trades": list(trades),
                "run_timestamp": run_timestamp,
                "daily_report": daily_report,
            }
        )
        return [
            {
                "sent": True,
                "ticker": trade.get("ticker"),
                "side": trade.get("side"),
                "to": "xw5529@gmail.com",
            }
            for trade in trades
        ]


def test_phase13_dashboard_report_does_not_resurrect_stale_orders_or_signal_runs(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(main, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(main, "_CURRENT_UNIVERSE_PATH", tmp_path / "runtime" / "universe" / "current_universe.json")
    runtime_dir = tmp_path / "runtime" / "shadow_live" / "phase13"
    runtime_dir.mkdir(parents=True)
    run_id = "2026-06-17T14:09:09.042005+00:00"
    old_run_id = "2026-06-17T14:01:00.000000+00:00"

    (runtime_dir / "shadow_daily_report.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "daily_verdict": "SHADOW_BLOCKED",
                "orders_since_yesterday": [],
                "paper_trades_opened": 0,
                "open_positions": 0,
                "shadow_positions": {},
                "trading_enabled": False,
                "schwab_order_endpoints_enabled": False,
                "account_mutation_enabled": False,
            }
        ),
        encoding="utf-8",
    )
    (runtime_dir / "shadow_positions.json").write_text(json.dumps({"open_positions": {}}), encoding="utf-8")
    (runtime_dir / "shadow_paper_trades.jsonl").write_text(
        json.dumps(
            {
                "timestamp": "2026-06-17T14:07:00+00:00",
                "entry_date": "2026-06-17",
                "paper_trade_id": "stale-spcx-buy",
                "ticker": "SPCX",
                "side": "BUY",
                "execution_tier": "probe",
                "deployment_class": "CORE_DEPLOYABLE",
                "initial_position_pct": 0.20,
                "simulated_fill_price": 196.08,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (runtime_dir / "shadow_signal_ledger.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "run_id": old_run_id,
                        "ticker": "SPCX",
                        "rank": 3,
                        "signal_state": "ACTIONABLE_SMALL_TRADE",
                        "blocked_reason": None,
                    }
                ),
                json.dumps(
                    {
                        "run_id": run_id,
                        "ticker": "QBTS",
                        "rank": 2,
                        "signal_state": "WATCH",
                        "blocked_reason": "stale_selector_row",
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (runtime_dir / "latest_daily_selector_artifact.json").write_text(
        json.dumps(
            {
                "rows": [
                    {
                        "ticker": "QBTS",
                        "rank": 2,
                        "rank_overall": 2,
                        "signal_state": "WATCH",
                        "daily_selected": False,
                        "selector_row_fresh": False,
                        "selector_row_as_of": "2026-06-15",
                        "initial_probe_block_reason": "stale_selector_row",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    result = main.phase13_shadow_live_report()

    assert result["orders_since_yesterday"] == []
    assert result["shadow_positions"] == {}
    assert [row["ticker"] for row in result["recent_signals"]] == ["QBTS"]
    assert result["recent_signals"][0]["signal_state"] == "WATCH"
    assert result["recent_signals"][0]["blocked_reason"] == "stale_selector_row"
    assert result["recent_signals"][0]["selector_row_fresh"] is False


def test_phase13_snapshot_freshness_ignores_fresh_quote_cache_when_report_is_old() -> None:
    now = datetime(2026, 6, 18, 13, 35, tzinfo=timezone.utc)
    result = main._phase13_shadow_snapshot_freshness(
        {
            "date": "2026-06-17",
            "run_metadata": {
                "finished_at": "2026-06-17T19:39:49+00:00",
            },
            "last_quote_update": "2026-06-18T13:34:00+00:00",
            "decision_refresh_interval": 1800,
        },
        now=now,
    )

    assert result["status"] == "stale"
    assert result["reason"] == "report_date_not_today"
    assert result["snapshot_time"] == "2026-06-17T19:39:49+00:00"


def test_phase13_snapshot_freshness_allows_juneteenth_weekend_carry_forward() -> None:
    now = datetime(2026, 6, 21, 13, 35, tzinfo=timezone.utc)
    result = main._phase13_shadow_snapshot_freshness(
        {
            "date": "2026-06-19",
            "run_metadata": {
                "finished_at": "2026-06-19T02:55:30+00:00",
            },
            "decision_refresh_interval": 1800,
        },
        now=now,
    )

    assert result["status"] == "current"
    assert result["reason"] == "no_regular_session_since_report"
    assert result["no_session_gap"] is True
    assert result["last_regular_session"] == "2026-06-18"
    assert result["next_regular_session"] == "2026-06-22"


def test_phase13_snapshot_freshness_current_within_decision_cadence() -> None:
    now = datetime(2026, 6, 18, 13, 35, tzinfo=timezone.utc)
    result = main._phase13_shadow_snapshot_freshness(
        {
            "date": "2026-06-18",
            "run_metadata": {
                "finished_at": "2026-06-18T13:34:30+00:00",
            },
            "decision_refresh_interval": 1800,
        },
        now=now,
    )

    assert result["status"] == "current"
    assert result["reason"] == "snapshot_current"
    assert result["freshness_seconds"] == 30.0


def test_lester_report_alias_exposes_engine_identity(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(main, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(main, "_CURRENT_UNIVERSE_PATH", tmp_path / "runtime" / "universe" / "current_universe.json")
    runtime_dir = tmp_path / "runtime" / "shadow_live" / "phase13"
    runtime_dir.mkdir(parents=True)
    (runtime_dir / "shadow_daily_report.json").write_text(
        json.dumps(
            {
                "date": "2026-06-18",
                "run_id": "2026-06-18T13:34:30+00:00",
                "run_metadata": {"finished_at": "2026-06-18T13:34:30+00:00"},
                "daily_verdict": "SHADOW_BLOCKED",
                "orders_since_yesterday": [],
                "shadow_positions": {},
                "decision_refresh_interval": 1800,
            }
        ),
        encoding="utf-8",
    )
    (runtime_dir / "latest_daily_selector_artifact.json").write_text(
        json.dumps(
            {
                "artifact_type": "phase13_live_daily_selector",
                "selector_model": "phase12e_old_saturation_cap_v2",
                "as_of": "2026-06-21",
                "generated_at": "2026-06-21T13:39:23+00:00",
                "candidate_count": 3,
                "selector_lock": {
                    "active": True,
                    "daily_scan_symbols": ["HIMS", "ALAB", "SMR"],
                    "retained_symbols": ["ARM", "WDC", "CRDO"],
                    "selected_symbols": ["HIMS", "ALAB", "SMR", "ARM", "WDC", "CRDO"],
                },
                "rows": [
                    {"ticker": "HIMS", "rank": 1, "signal_state": "WATCH", "daily_selected": True},
                    {"ticker": "ALAB", "rank": 2, "signal_state": "WATCH", "daily_selected": True},
                    {"ticker": "SMR", "rank": 3, "signal_state": "WATCH", "daily_selected": True},
                    {"ticker": "ARM", "rank": 4, "signal_state": "WATCH", "daily_selected": False},
                    {"ticker": "WDC", "rank": 5, "signal_state": "WATCH", "daily_selected": False},
                    {"ticker": "CRDO", "rank": 6, "signal_state": "WATCH", "daily_selected": False},
                ],
            }
        ),
        encoding="utf-8",
    )

    result = main.lester_shadow_live_report()

    assert result["engine_slug"] == "lester"
    assert result["engine_name"] == "Lester Engine"
    assert result["legacy_namespace"] == "phase13"
    assert result["runtime_namespace"] == "runtime/shadow_live/phase13"
    assert result["trading_enabled"] is False
    assert result["schwab_order_endpoints_enabled"] is False
    assert result["account_mutation_enabled"] is False
    assert [row["ticker"] for row in result["selector_lock_rows"]] == ["HIMS", "ALAB", "SMR", "ARM", "WDC", "CRDO"]
    assert result["selector_lock_rows"][1]["selector_lock_bucket"] == "daily_scan"


def test_lester_audit_alias_exposes_engine_identity(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(main, "_REPO_ROOT", tmp_path)
    runtime_dir = tmp_path / "runtime" / "shadow_live" / "phase13"
    runtime_dir.mkdir(parents=True)
    (runtime_dir / "shadow_daily_report.json").write_text(
        json.dumps(
            {
                "run_id": "lester-audit-test",
                "daily_verdict": "SHADOW_READY",
                "exit_engine_open_position_reviews": [],
                "blocker_attribution": {"rows": []},
            }
        ),
        encoding="utf-8",
    )
    (runtime_dir / "shadow_paper_trades.jsonl").write_text("", encoding="utf-8")
    (runtime_dir / "shadow_positions.json").write_text(json.dumps({"open_positions": {}}), encoding="utf-8")
    (runtime_dir / "shadow_run_events.jsonl").write_text("", encoding="utf-8")

    result = main.lester_shadow_live_audit()

    assert result["engine_slug"] == "lester"
    assert result["engine_name"] == "Lester Engine"
    assert result["legacy_namespace"] == "phase13"
    assert result["runtime_namespace"] == "runtime/shadow_live/phase13"
    assert result["run_id"] == "lester-audit-test"


def test_phase13_dashboard_report_exposes_snapshot_stale_state(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(main, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(main, "_CURRENT_UNIVERSE_PATH", tmp_path / "runtime" / "universe" / "current_universe.json")
    runtime_dir = tmp_path / "runtime" / "shadow_live" / "phase13"
    runtime_dir.mkdir(parents=True)
    (runtime_dir / "shadow_daily_report.json").write_text(
        json.dumps(
            {
                "date": "2026-06-17",
                "run_id": "2026-06-17T19:39:49+00:00",
                "run_metadata": {"finished_at": "2026-06-17T19:39:49+00:00"},
                "daily_verdict": "SHADOW_BLOCKED",
                "orders_since_yesterday": [],
                "paper_trades_opened": 0,
                "open_positions": 0,
                "shadow_positions": {},
                "decision_refresh_interval": 1800,
            }
        ),
        encoding="utf-8",
    )
    (runtime_dir / "shadow_quote_cache.json").write_text(
        json.dumps(
            {
                "last_quote_update": datetime.now(timezone.utc).isoformat(),
                "quote_refresh_interval": 60,
                "decision_refresh_interval": 1800,
                "quotes": {"AAA": {"ticker": "AAA"}},
            }
        ),
        encoding="utf-8",
    )

    result = main.phase13_shadow_live_report()

    assert result["available"] is True
    assert result["shadow_snapshot_stale"] is True
    assert result["shadow_snapshot_freshness"]["reason"] == "report_date_not_today"
    assert result["last_quote_update"] is not None


def test_phase13_run_endpoint_blocks_overlap_without_writing_snapshot(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(main, "_REPO_ROOT", tmp_path)
    runtime_dir = tmp_path / "runtime" / "shadow_live" / "phase13"
    runtime_dir.mkdir(parents=True)
    (runtime_dir / "shadow_daily_report.json").write_text(
        json.dumps(
            {
                "date": "2026-06-18",
                "run_id": "2026-06-18T13:30:00+00:00",
                "run_metadata": {"finished_at": "2026-06-18T13:30:00+00:00"},
                "daily_verdict": "SHADOW_BLOCKED",
                "shadow_positions": {},
            }
        ),
        encoding="utf-8",
    )

    acquired = main._phase13_shadow_run_lock.acquire(blocking=False)
    assert acquired is True
    try:
        result = main.phase13_shadow_live_run()
    finally:
        main._phase13_shadow_run_lock.release()

    assert result["completion_verdict"] == "SHADOW_RUN_OVERLAP_BLOCKED"
    assert result["run_metadata"]["overlap_blocked"] is True


def test_phase13_report_exposes_runtime_engine_role(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(main, "_REPO_ROOT", tmp_path)
    runtime_dir = tmp_path / "runtime" / "shadow_live" / "phase13"
    runtime_dir.mkdir(parents=True)
    (runtime_dir / "shadow_daily_report.json").write_text(
        json.dumps(
            {
                "date": "2026-06-22",
                "daily_verdict": "SHADOW_BLOCKED",
                "engine_role": "hold_primary_defensive",
                "lester_engine_profile": {"profile_version": "test_profile"},
                "shadow_positions": {},
            }
        ),
        encoding="utf-8",
    )

    result = main.phase13_shadow_live_report()

    assert result["engine_role"] == "hold_primary_defensive"
    assert result["engine_role_label"] == "Hold Primary Defensive"
    assert result["lester_engine_profile"]["engine_role"] == "hold_primary_defensive"
    assert result["lester_engine_profile"]["engine_role_label"] == "Hold Primary Defensive"


def test_phase13_run_endpoint_threads_engine_role_into_snapshot_config(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(main, "_REPO_ROOT", tmp_path)
    selector_runtime_dir = tmp_path / "runtime" / "shadow_live" / "phase13"
    selector_runtime_dir.mkdir(parents=True)

    captured: dict[str, Any] = {}

    def fake_build_phase13_candidates(**_kwargs):
        captured["opportunity_state_snapshot"] = _kwargs.get("opportunity_state_snapshot")
        return {
            "candidates": [{"ticker": "AAA", "rank": 1, "signal_state": "ACTIONABLE_SMALL_TRADE"}],
            "candidate_count": 1,
            "skipped_count": 0,
            "source": "test",
            "selector_model": "phase12e_3d_top3",
            "shadow_live_quote_request_tickers": ["AAA"],
            "selector_lock": {},
        }

    def fake_write_live_daily_selector_artifact(*_args, **_kwargs):
        path = selector_runtime_dir / "latest_daily_selector_artifact.json"
        path.write_text("{}", encoding="utf-8")
        return path

    def fake_run_phase13_snapshot(**kwargs):
        captured["snapshot_kwargs"] = kwargs
        captured["config"] = kwargs["config"]
        return {
            "completion_verdict": "SHADOW_LIVE_READY_FOR_30D_OBSERVATION",
            "output_dir": str(selector_runtime_dir),
            "quote_tickers": ["AAA"],
            "event_count": 0,
            "daily_report": {
                "daily_verdict": "SHADOW_LIVE_READY_FOR_30D_OBSERVATION",
                "engine_role": kwargs["config"].engine_role,
                "engine_role_label": "Hold Primary Defensive",
                "lester_engine_profile": {
                    "engine_role": kwargs["config"].engine_role,
                    "engine_role_label": "Hold Primary Defensive",
                },
            },
        }

    monkeypatch.setattr(main, "_ensure_shadow_live_scorecard_fresh", lambda as_of: {"status": "fresh", "as_of": str(as_of)})
    monkeypatch.setattr(main, "build_phase13_candidates", fake_build_phase13_candidates)
    monkeypatch.setattr(main, "write_live_daily_selector_artifact", fake_write_live_daily_selector_artifact)
    monkeypatch.setattr(main, "_write_current_universe_artifact", lambda **_kwargs: None)
    monkeypatch.setattr(main, "_dynamic_universe_seed_projection", lambda: [])
    monkeypatch.setattr(main, "_latest_scorecard_candidate_tickers", lambda: [])
    monkeypatch.setattr(
        "mypeice.agents.investment.shadow_live.opportunity_state_snapshot_artifacts.build_snapshot_report",
        lambda: {"as_of": "2026-06-23", "rows": [{"ticker": "AAA", "router_queue": "actionable_now"}]},
    )
    monkeypatch.setattr(
        "mypeice.agents.investment.shadow_live.opportunity_state_snapshot_artifacts.write_snapshot_report",
        lambda *_args, **_kwargs: {},
    )
    monkeypatch.setattr("scripts.phase13_schwab_shadow_live.run_phase13_snapshot", fake_run_phase13_snapshot)

    result = main.phase13_shadow_live_run(
        engine_role="hold_primary_defensive",
        buyday_entry_engine="vwap_or_green_reclaim",
        green_reclaim_rank_limit=2,
        green_reclaim_min_score=70.0,
        green_reclaim_reject_chasing=True,
    )

    assert captured["config"].engine_role == "hold_primary_defensive"
    assert captured["snapshot_kwargs"]["buyday_entry_engine"] == "vwap_or_green_reclaim"
    assert captured["snapshot_kwargs"]["green_reclaim_rank_limit"] == 2
    assert captured["snapshot_kwargs"]["green_reclaim_min_score"] == 70.0
    assert captured["snapshot_kwargs"]["green_reclaim_reject_chasing"] is True
    assert captured["opportunity_state_snapshot"]["as_of"] == "2026-06-23"
    assert result["engine_role"] == "hold_primary_defensive"
    assert result["lester_engine_profile"]["engine_role"] == "hold_primary_defensive"


def test_phase13_snapshot_file_lock_blocks_overlapping_direct_runs(tmp_path: Path) -> None:
    (tmp_path / ".phase13_snapshot.lock").write_text(
        json.dumps({"run_id": RUN_TS.isoformat(), "pid": 12345}),
        encoding="utf-8",
    )

    result = run_phase13_snapshot(
        candidates=[{"ticker": "AAA", "rank": 1, "signal_state": "ACTIONABLE_SMALL_TRADE"}],
        market_data_client=SequenceMarketDataClient(quote_time=LESTER_V1_OPEN_TS, bid=100.0),
        output_dir=tmp_path,
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(cadence="15m"),
    )

    assert result["completion_verdict"] == "SHADOW_LIVE_OVERLAP_BLOCKED"
    assert result["daily_report"]["run_metadata"]["overlap_blocked"] is True
    assert result["daily_report"]["trade_email_notifications"] == []
    assert not (tmp_path / "shadow_paper_trades.jsonl").exists()


def test_phase13_dashboard_report_falls_back_to_current_selector_artifact_not_old_signal_batch(
    tmp_path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(main, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(main, "_CURRENT_UNIVERSE_PATH", tmp_path / "runtime" / "universe" / "current_universe.json")
    runtime_dir = tmp_path / "runtime" / "shadow_live" / "phase13"
    runtime_dir.mkdir(parents=True)
    run_id = "2026-06-17T14:09:09.042005+00:00"

    (runtime_dir / "shadow_daily_report.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "daily_verdict": "SHADOW_BLOCKED",
                "orders_since_yesterday": [],
                "paper_trades_opened": 0,
                "open_positions": 0,
                "shadow_positions": {},
                "trading_enabled": False,
                "schwab_order_endpoints_enabled": False,
                "account_mutation_enabled": False,
            }
        ),
        encoding="utf-8",
    )
    (runtime_dir / "shadow_signal_ledger.jsonl").write_text(
        json.dumps(
            {
                "run_id": "2026-06-17T14:01:00.000000+00:00",
                "ticker": "MU",
                "rank": 3,
                "signal_state": "ACTIONABLE_SMALL_TRADE",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (runtime_dir / "latest_daily_selector_artifact.json").write_text(
        json.dumps(
            {
                "rows": [
                    {
                        "ticker": "SPCX",
                        "rank": 5,
                        "rank_overall": 5,
                        "signal_state": "WATCH",
                        "daily_selected": False,
                        "selector_row_fresh": False,
                        "selector_row_as_of": "2026-06-15",
                        "initial_probe_block_reason": "stale_selector_row",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    result = main.phase13_shadow_live_report()

    assert [row["ticker"] for row in result["recent_signals"]] == ["SPCX"]
    assert result["recent_signals"][0]["signal_state"] == "WATCH"
    assert result["recent_signals"][0]["blocked_reason"] == "stale_selector_row"


def test_phase13_shadow_live_audit_summarizes_trades_blockers_and_exit_reviews(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(main, "_REPO_ROOT", tmp_path)
    runtime_dir = tmp_path / "runtime" / "shadow_live" / "phase13"
    runtime_dir.mkdir(parents=True)
    run_id = "2026-06-17T14:09:09.042005+00:00"
    (runtime_dir / "shadow_daily_report.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "daily_verdict": "SHADOW_READY",
                "paper_trades_opened": 1,
                "paper_trades_closed": 1,
                "run_metadata": {
                    "run_id": run_id,
                    "trigger_source": "direct",
                    "duration_seconds": 1.24,
                },
                "blocker_attribution": {
                    "rows": [
                        {
                            "ticker": "QBTS",
                            "stage": "entry",
                            "reason": "buyday_entry_engine_price_below_vwap",
                            "rank": 2,
                            "signal_state": "WATCH",
                        }
                    ]
                },
                "exit_engine_open_position_reviews": [
                    {
                        "ticker": "SPCX",
                        "decision": "sell",
                        "trigger": "time_stop",
                        "reason": "time stop reached",
                        "winner_floor_activated": True,
                        "winner_floor_triggered": True,
                        "winner_floor_profile": "winner_floor_guard_v2_floor2pct",
                        "winner_floor_activation_return": 0.12,
                        "winner_floor_return": 0.02,
                        "exit_if_original": "sell",
                        "exit_if_winner_floor": {
                            "decision": "trim",
                            "trigger": "winner_floor_guard",
                            "size_pct": 0.5,
                        },
                        "divergence": True,
                        "decision_trace": [
                            {
                                "rule": "time_stop",
                                "outcome": "triggered",
                                "evidence": "holding_days 22 >= time_stop_days 21",
                            }
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (runtime_dir / "shadow_paper_trades.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "timestamp": run_id,
                        "paper_trade_id": "spcx-buy",
                        "ticker": "SPCX",
                        "side": "BUY",
                        "simulated_fill_price": 101.5,
                        "target_notional": 2000,
                        "deployment_class": "CORE_DEPLOYABLE",
                        "fill_price_source": "vwap",
                    }
                ),
                json.dumps(
                    {
                        "timestamp": run_id,
                        "paper_trade_id": "spcx-sell",
                        "ticker": "SPCX",
                        "side": "SELL",
                        "simulated_fill_price": 98.0,
                        "realized_pnl": -69.0,
                        "exit_trigger": "time_stop",
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (runtime_dir / "shadow_positions.json").write_text(
        json.dumps(
            {
                "open_positions": {
                    "SPCX": {
                        "quantity": 10,
                        "entry_price": 101.5,
                        "current_mark": 104.0,
                        "entry_date": "2026-06-17",
                        "deployment_class": "CORE_DEPLOYABLE",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    (runtime_dir / "shadow_run_events.jsonl").write_text(
        "\n".join(
            [
                json.dumps({"run_id": run_id, "event_type": "GateDecision", "ticker": "QBTS"}),
                json.dumps({"run_id": run_id, "event_type": "PaperFill", "ticker": "SPCX"}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    result = main.phase13_shadow_live_audit()

    assert result["available"] is True
    assert result["llm"]["enabled"] is False
    assert result["run_metadata"]["run_id"] == run_id
    assert result["trade_scope"] == "report_orders_since_yesterday"
    assert result["event_scope"] == "current_run"
    assert result["position_summaries"][0]["ticker"] == "SPCX"
    assert result["position_summaries"][0]["status"] == "open"
    assert [row["ticker"] for row in result["trade_summaries"]] == ["SPCX", "SPCX"]
    assert result["trade_summaries"][0]["status"] == "opened"
    assert "BUY SPCX" in result["trade_summaries"][0]["headline"]
    assert result["trade_summaries"][1]["status"] == "closed"
    assert result["blocker_summaries"][0]["ticker"] == "QBTS"
    assert result["blocker_summaries"][0]["stage"] == "entry"
    assert result["exit_summaries"][0]["ticker"] == "SPCX"
    assert result["exit_summaries"][0]["decision"] == "sell"
    assert result["exit_summaries"][0]["winner_floor_triggered"] is True
    assert result["exit_summaries"][0]["winner_floor_profile"] == "winner_floor_guard_v2_floor2pct"
    assert result["exit_summaries"][0]["exit_if_winner_floor"]["trigger"] == "winner_floor_guard"
    assert result["exit_summaries"][0]["trace"][0]["rule"] == "time_stop"
    assert result["event_timeline"][0]["event_type"] == "GateDecision"
    assert any("shadow_daily_report.json" in source for source in result["llm"]["context_sources"])


def test_phase13_shadow_live_report_and_audit_include_atr_proxy_summary(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(main, "_REPO_ROOT", tmp_path)
    runtime_dir = tmp_path / "runtime" / "shadow_live" / "phase13"
    runtime_dir.mkdir(parents=True)
    run_id = "2026-06-21T14:09:09.042005+00:00"
    exit_reviews = [
        {
            "ticker": "CRDO",
            "decision": "hold",
            "trigger": "no_exit",
            "current_price": 227.3,
            "price_path_points": 28,
            "evidence": {
                "atr_proxy_enabled": True,
                "atr_proxy_source_quality": "mark_path_proxy",
                "atr_proxy_active": True,
                "atr_proxy_range_pct": 0.020637,
                "atr_proxy_giveback_pct": 0.06,
                "atr_proxy_stop": 234.6569,
                "exit_if_atr_proxy": "sell",
                "atr_proxy_divergence": True,
                "current_price": 227.3,
                "peak_price": 249.635,
            },
        },
        {
            "ticker": "MRVL",
            "decision": "hold",
            "trigger": "no_exit",
            "price_path_points": 4,
            "evidence": {
                "atr_proxy_enabled": True,
                "atr_proxy_source_quality": "insufficient",
            },
        },
    ]
    (runtime_dir / "shadow_daily_report.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "daily_verdict": "SHADOW_READY",
                "exit_engine_open_position_reviews": exit_reviews,
                "blocker_attribution": {"rows": []},
            }
        ),
        encoding="utf-8",
    )
    (runtime_dir / "shadow_paper_trades.jsonl").write_text("", encoding="utf-8")
    (runtime_dir / "shadow_positions.json").write_text(json.dumps({"open_positions": {}}), encoding="utf-8")
    (runtime_dir / "shadow_run_events.jsonl").write_text("", encoding="utf-8")

    report = main.phase13_shadow_live_report()
    audit = main.phase13_shadow_live_audit()

    assert report["atr_proxy_challenger_summary"]["reviews_with_atr"] == 2
    assert report["atr_proxy_challenger_summary"]["usable_reviews"] == 1
    assert report["atr_proxy_challenger_summary"]["divergence_count"] == 1
    assert report["atr_proxy_challenger_summary"]["divergence_by_direction"] == {
        "original_hold_atr_sell": 1
    }
    assert audit["atr_proxy_challenger_summary"] == report["atr_proxy_challenger_summary"]


def test_phase13_shadow_live_audit_includes_winner_floor_backtest_summary(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(main, "_REPO_ROOT", tmp_path)
    runtime_dir = tmp_path / "runtime" / "shadow_live" / "phase13"
    runtime_dir.mkdir(parents=True)
    run_id = "2026-06-18T14:09:09.042005+00:00"
    (runtime_dir / "shadow_daily_report.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "daily_verdict": "SHADOW_READY",
                "exit_engine_open_position_reviews": [],
                "blocker_attribution": {"rows": []},
            }
        ),
        encoding="utf-8",
    )
    (runtime_dir / "shadow_paper_trades.jsonl").write_text("", encoding="utf-8")
    (runtime_dir / "shadow_positions.json").write_text(json.dumps({"open_positions": {}}), encoding="utf-8")
    (runtime_dir / "shadow_run_events.jsonl").write_text("", encoding="utf-8")
    summary_dir = (
        tmp_path
        / "runtime"
        / "lester_engine_backtests"
        / "winner_floor_full_backtest_20260618"
        / "richinputs_default_gate_once"
    )
    summary_dir.mkdir(parents=True)
    (summary_dir / "winner_floor_v2_floor2pct_once_ab_summary.json").write_text(
        json.dumps(
            {
                "pairs": [
                    {
                        "run": "full_window",
                        "delta_final_equity": 2.426373,
                        "delta_total_return": 0.000243,
                        "delta_max_drawdown": 0.000196,
                        "winner_floor_sells": 1,
                        "winner_floor_tickers": ["ASTS"],
                    },
                    {
                        "run": "2026-05-04",
                        "delta_final_equity": 11.743149,
                        "delta_total_return": 0.001174,
                        "delta_max_drawdown": 0.000281,
                        "winner_floor_sells": 2,
                        "winner_floor_tickers": ["ASTS", "MRVL"],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    result = main.phase13_shadow_live_audit()

    backtest = result["winner_floor_backtest"]
    assert backtest["available"] is True
    assert backtest["profile"] == "winner_floor_guard_v2_floor2pct"
    assert backtest["execution_mode"] == "replay_only_once"
    assert backtest["summary_file_count"] == 1
    assert backtest["tested_run_count"] == 2
    assert backtest["triggered_run_count"] == 2
    assert backtest["total_winner_floor_sells"] == 3
    assert backtest["best_delta_final_equity"] == 11.743149
    assert backtest["ticker_counts"] == {"ASTS": 2, "MRVL": 1}
    assert "observation" in backtest["recommendation"]


def test_phase13_shadow_live_audit_includes_candidate_forward_attribution(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(main, "_REPO_ROOT", tmp_path)
    runtime_dir = tmp_path / "runtime" / "shadow_live" / "phase13"
    runtime_dir.mkdir(parents=True)
    (runtime_dir / "shadow_daily_report.json").write_text(
        json.dumps(
            {
                "run_id": "candidate-forward-test",
                "daily_verdict": "SHADOW_READY",
                "exit_engine_open_position_reviews": [],
                "blocker_attribution": {"rows": []},
            }
        ),
        encoding="utf-8",
    )
    (runtime_dir / "shadow_paper_trades.jsonl").write_text("", encoding="utf-8")
    (runtime_dir / "shadow_positions.json").write_text(json.dumps({"open_positions": {}}), encoding="utf-8")
    (runtime_dir / "shadow_run_events.jsonl").write_text("", encoding="utf-8")
    artifact_dir = tmp_path / "runtime" / "lester_engine_backtests" / "candidate_forward_attribution"
    artifact_dir.mkdir(parents=True)
    (artifact_dir / "phase13_candidate_forward_attribution.json").write_text(
        json.dumps(
            {
                "available": True,
                "source_contract": "phase13_candidate_forward_attribution_v1",
                "candidate_count": 12,
                "priced_candidate_count": 10,
                "coverage_rate": 0.833333,
                "selected_vs_rejected": {
                    "5d": {
                        "chosen_avg_return": 0.03,
                        "rejected_avg_return": 0.01,
                        "chosen_minus_rejected_avg_return": 0.02,
                    }
                },
                "bucket_tables": {"momentum_52w_signal": []},
                "interpretation": "chosen candidates outperformed rejected candidates on the primary forward horizon",
            }
        ),
        encoding="utf-8",
    )

    result = main.phase13_shadow_live_audit()

    attribution = result["candidate_forward_attribution"]
    assert attribution["available"] is True
    assert attribution["candidate_count"] == 12
    assert attribution["selected_vs_rejected"]["5d"]["chosen_minus_rejected_avg_return"] == 0.02


def test_phase13_shadow_live_audit_uses_report_orders_not_recent_ledger_fallback(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(main, "_REPO_ROOT", tmp_path)
    runtime_dir = tmp_path / "runtime" / "shadow_live" / "phase13"
    runtime_dir.mkdir(parents=True)
    run_id = "2026-06-17T19:39:49.006225+00:00"
    (runtime_dir / "shadow_daily_report.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "daily_verdict": "SHADOW_BLOCKED",
                "orders_since_yesterday": [
                    {
                        "timestamp": "2026-06-16T15:05:38.958794+00:00",
                        "paper_trade_id": "hims-buy",
                        "ticker": "HIMS",
                        "side": "BUY",
                        "simulated_fill_price": 31.24,
                    }
                ],
                "exit_engine_open_position_reviews": [],
                "blocker_attribution": {"rows": []},
            }
        ),
        encoding="utf-8",
    )
    (runtime_dir / "shadow_paper_trades.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "timestamp": "2026-06-11T20:56:59.080186+00:00",
                        "paper_trade_id": "old-hood-buy",
                        "ticker": "HOOD",
                        "side": "BUY",
                        "simulated_fill_price": 92.05,
                    }
                ),
                json.dumps(
                    {
                        "timestamp": "2026-06-16T15:05:38.958794+00:00",
                        "paper_trade_id": "hims-buy",
                        "ticker": "HIMS",
                        "side": "BUY",
                        "simulated_fill_price": 31.24,
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    result = main.phase13_shadow_live_audit()

    assert result["trade_scope"] == "report_orders_since_yesterday"
    assert [row["ticker"] for row in result["trade_summaries"]] == ["HIMS"]


def test_phase13_shadow_live_audit_reports_exit_capture_coverage(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(main, "_REPO_ROOT", tmp_path)
    runtime_dir = tmp_path / "runtime" / "shadow_live" / "phase13"
    runtime_dir.mkdir(parents=True)
    (runtime_dir / "shadow_daily_report.json").write_text(
        json.dumps(
            {
                "run_id": "2026-06-17T19:39:49.006225+00:00",
                "daily_verdict": "SHADOW_BLOCKED",
                "orders_since_yesterday": [],
                "exit_engine_open_position_reviews": [],
                "blocker_attribution": {"rows": []},
            }
        ),
        encoding="utf-8",
    )
    (runtime_dir / "shadow_paper_trades.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "timestamp": "2026-06-17T13:36:59+00:00",
                        "ticker": "WDC",
                        "side": "SELL",
                        "exit_decision": "trim",
                        "exit_trigger": "profit_protection",
                        "simulated_fill_price": 90.0,
                        "max_price_during_hold": 100.0,
                        "exit_capture_ratio": 0.9,
                    }
                ),
                json.dumps(
                    {
                        "timestamp": "2026-06-17T18:39:21+00:00",
                        "ticker": "ARM",
                        "side": "SELL",
                        "exit_decision": "sell",
                        "exit_trigger": "hard_stop",
                        "simulated_fill_price": 70.0,
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    result = main.phase13_shadow_live_audit()
    capture = result["exit_capture_audit"]

    assert capture["sell_event_count"] == 2
    assert capture["trim_event_count"] == 1
    assert capture["closed_position_count"] == 1
    assert capture["audited_event_count"] == 1
    assert capture["missing_peak_count"] == 1
    assert capture["capture_coverage_rate"] == 0.5
    assert capture["rows"][0]["ticker"] == "WDC"
    assert capture["rows"][0]["exit_capture_ratio"] == 0.9


def test_shadow_live_scorecard_preflight_skips_refresh_when_latest_scorecard_is_fresh(monkeypatch) -> None:
    class FakeScorecardStore:
        def get_latest(self):
            return {"as_of": "2026-06-16"}

    calls = []
    monkeypatch.setattr(main, "_scorecard_store", FakeScorecardStore())
    monkeypatch.setattr(
        main,
        "_build_opportunity_scorecard_sync",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )

    result = main._ensure_shadow_live_scorecard_fresh(as_of=datetime(2026, 6, 17).date())

    assert result["refreshed"] is False
    assert result["reason"] == "scorecard_fresh"
    assert calls == []


def test_shadow_live_scorecard_preflight_refreshes_when_latest_scorecard_is_stale(monkeypatch) -> None:
    class FakeScorecardStore:
        def get_latest(self):
            return {"as_of": "2026-06-15"}

    calls = []

    def fake_refresh(date_arg=None, refresh=False):
        calls.append((date_arg, refresh))
        return {
            "scorecard": {"as_of": "2026-06-17"},
            "candidate_count": 81,
        }

    monkeypatch.setattr(main, "_scorecard_store", FakeScorecardStore())
    monkeypatch.setattr(main, "_build_opportunity_scorecard_sync", fake_refresh)

    result = main._ensure_shadow_live_scorecard_fresh(as_of=datetime(2026, 6, 17).date())

    assert result["refreshed"] is True
    assert result["reason"] == "scorecard_stale"
    assert result["latest_as_of"] == "2026-06-15"
    assert result["refreshed_as_of"] == "2026-06-17"
    assert result["candidate_count"] == 81
    assert calls == [(None, True)]


def test_paper_trading_summary_combines_open_and_realized_pnl(tmp_path) -> None:
    trade_path = tmp_path / "shadow_paper_trades.jsonl"
    trade_path.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "paper_trade_id": "buy-aaa",
                        "ticker": "AAA",
                        "side": "BUY",
                        "quantity": 10,
                        "simulated_fill_price": 100.0,
                    }
                ),
                json.dumps(
                    {
                        "paper_trade_id": "sell-bbb",
                        "ticker": "BBB",
                        "side": "SELL",
                        "quantity": 5,
                        "simulated_fill_price": 50.0,
                        "realized_pnl": 25.0,
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    positions = {
        "AAA": {
            "quantity": 10,
            "entry_price": 100.0,
            "current_mark": 112.5,
        }
    }

    summary = main._read_paper_trading_summary(positions, trade_path)

    assert summary["open_cost_basis"] == 1000.0
    assert summary["open_market_value"] == 1125.0
    assert summary["unrealized_pnl"] == 125.0
    assert summary["realized_pnl"] == 25.0
    assert summary["total_pnl"] == 150.0
    assert summary["total_return_on_open_cost_basis"] == 0.15
    assert summary["buy_trade_count"] == 1
    assert summary["closed_trade_count"] == 1


def test_phase13_quantstats_performance_builds_shadow_returns_artifact(tmp_path) -> None:
    runtime_dir = tmp_path / "phase13"
    runtime_dir.mkdir()
    (runtime_dir / "shadow_paper_trades.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "paper_trade_id": "buy-aaa",
                        "ticker": "AAA",
                        "side": "BUY",
                        "timestamp": "2026-06-15T14:00:00+00:00",
                        "quantity": 10,
                        "simulated_fill_price": 100.0,
                        "paper_account_notional": 10000.0,
                    }
                ),
                json.dumps(
                    {
                        "paper_trade_id": "trim-aaa",
                        "ticker": "AAA",
                        "side": "SELL",
                        "timestamp": "2026-06-16T14:00:00+00:00",
                        "quantity": 5,
                        "simulated_fill_price": 112.0,
                        "realized_pnl": 60.0,
                        "exit_capture_ratio": 0.95,
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (runtime_dir / "shadow_positions.json").write_text(
        json.dumps(
            {
                "open_positions": {
                    "AAA": {
                        "ticker": "AAA",
                        "quantity": 5,
                        "entry_price": 100.0,
                        "current_mark": 115.0,
                        "hard_stop_price": 94.0,
                        "effective_stop_price": 108.0,
                        "stop_price": 108.0,
                        "stop_price_source": "exit_engine_effective_stop",
                        "profit_protection_taken": True,
                        "paper_account_notional": 10000.0,
                        "mark_path": [
                            {"date": "2026-06-15T20:00:00+00:00", "close": 105.0},
                            {"date": "2026-06-16T20:00:00+00:00", "close": 115.0},
                        ],
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    report = build_phase13_quantstats_performance(
        runtime_dir=runtime_dir,
        benchmark="QQQ",
        start_date="2026-06-15",
        generate_html=False,
        include_benchmark=False,
    )
    reread = read_phase13_quantstats_summary(runtime_dir)

    assert report["available"] is True
    assert report["engine_slug"] == "lester"
    assert report["legacy_namespace"] == "phase13"
    assert report["scope_start_date"] == "2026-06-15"
    assert report["trading_days"] == 2
    assert report["summary_metrics"]["final_equity"] == 10135.0
    assert report["summary_metrics"]["total_pnl"] == 135.0
    assert report["trade_metrics"]["mean_exit_capture_ratio"] == 0.95
    assert report["stop_audit"]["open_position_count"] == 1
    assert report["stop_audit"]["trailing_active_count"] == 1
    assert report["stop_audit"]["profit_protected_count"] == 1
    assert report["stop_audit"]["stale_hard_stop_count"] == 1
    assert report["stop_audit"]["stop_price_mismatch_count"] == 0
    assert report["stop_audit"]["positions"][0]["canonical_stop_price"] == 108.0
    assert report["stop_audit"]["positions"][0]["stop_lift_from_hard"] == 14.0
    assert reread["summary_metrics"]["total_return"] == 0.0135
    assert reread["stop_audit"]["positions"][0]["stop_matches_effective"] is True


def test_phase13_quantstats_summary_missing_artifact_is_safe(tmp_path) -> None:
    result = read_phase13_quantstats_summary(tmp_path)

    assert result["available"] is False
    assert "has not been generated" in result["message"]


def test_phase13_market_data_interface_exposes_no_order_methods() -> None:
    assert not any(
        hasattr(MarketDataOnlyClient, name)
        for name in ["place_order", "replace_order", "cancel_order", "submit_order"]
    )


def test_schwab_market_data_adapter_computes_realtime_freshness_and_regular_session() -> None:
    now = RUN_TS
    quote_time_ms = int(now.timestamp() * 1000) - 5_000
    fake = FakeSchwabMarketDataRequestClient(quote_time_ms)

    adapter = SchwabMarketDataAdapter(fake, now_provider=lambda: now)
    quotes = adapter.get_quotes(["AAA"])

    quote = quotes["AAA"]
    assert fake.calls == [
        ("GET", "/quotes", {"symbols": "AAA", "fields": "quote,reference,regular"})
    ]
    assert quote.bid == 100.0
    assert quote.ask == 100.2
    assert quote.last == 100.1
    assert quote.quote_time == datetime.fromtimestamp(quote_time_ms / 1000, tz=timezone.utc)
    assert quote.freshness_seconds == 5.0
    assert quote.market_session == "regular"


def test_schwab_market_data_adapter_requests_current_session_intraday_window() -> None:
    now = datetime(2026, 6, 25, 13, 39, tzinfo=timezone.utc)
    fake = FakeSchwabMarketDataRequestClient(int(now.timestamp() * 1000))

    adapter = SchwabMarketDataAdapter(fake, now_provider=lambda: now)
    adapter.get_intraday_bars("AAA")

    assert fake.calls == [
        (
            "GET",
            "/pricehistory",
            {
                "symbol": "AAA",
                "periodType": "day",
                "frequencyType": "minute",
                "frequency": 5,
                "startDate": str(int(datetime(2026, 6, 25, 13, 30, tzinfo=timezone.utc).timestamp() * 1000)),
                "endDate": str(int(now.timestamp() * 1000)),
                "needExtendedHoursData": "false",
            },
        )
    ]
    assert "period" not in fake.calls[0][2]


def test_live_broker_snapshot_reads_schwab_account_directly_without_local_sync() -> None:
    snapshot = main._read_live_broker_snapshot(
        SafeLiveBrokerClient(),
        fetched_at=RUN_TS,
    )

    assert snapshot["available"] is True
    assert snapshot["source"] == "schwab_live_account_read"
    assert snapshot["read_only"] is True
    assert snapshot["trading_enabled"] is False
    assert snapshot["fetched_at"] == RUN_TS.isoformat()
    assert snapshot["positions_count"] == 1
    assert snapshot["positions"][0]["ticker"] == "NVDA"
    assert snapshot["positions"][0]["current_price"] == 201.0
    assert snapshot["balance"]["cash_available"] == 1000.0


def test_broker_live_positions_error_payload_includes_reauth_link(monkeypatch: pytest.MonkeyPatch) -> None:
    class BrokenLiveBrokerClient:
        def is_connected(self) -> bool:
            return True

        def get_accounts(self) -> list[object]:
            raise RuntimeError("invalid_grant")

    monkeypatch.setattr(main, "_schwab_client", BrokenLiveBrokerClient())

    payload = main.broker_live_positions()

    assert payload["available"] is False
    assert payload["read_only"] is True
    assert payload["trading_enabled"] is False
    assert payload["positions"] == []
    assert payload["error"] == "invalid_grant"
    assert payload["auth_start_url"] == "/investment/broker/schwab/auth/start"


def test_phase13_runner_fails_fast_if_order_capable_client_is_injected(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="order-capable"):
        run_phase13_snapshot(
            candidates=[{"ticker": "AAA", "rank": 1, "signal_state": "ACTIONABLE_SMALL_TRADE"}],
            market_data_client=OrderCapableClient(),
            output_dir=tmp_path,
            run_timestamp=RUN_TS,
        )


def test_phase13_runner_writes_runtime_ledgers_and_safety_report(tmp_path: Path) -> None:
    result = run_phase13_snapshot(
        candidates=[{"ticker": "AAA", "rank": 1, "signal_state": "ACTIONABLE_SMALL_TRADE"}],
        market_data_client=SequenceMarketDataClient(quote_time=LESTER_V1_OPEN_TS, bid=100.0),
        output_dir=tmp_path,
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(cadence="15m"),
    )

    assert result["completion_verdict"] == "SHADOW_LIVE_READY_FOR_30D_OBSERVATION"
    for name in [
        "shadow_signal_ledger.jsonl",
        "shadow_paper_trades.jsonl",
        "shadow_paper_trades.csv",
        "shadow_positions.json",
        "shadow_forward_outcomes.jsonl",
        "shadow_daily_report.json",
    ]:
        assert (tmp_path / name).exists()

    report = json.loads((tmp_path / "shadow_daily_report.json").read_text())
    assert report["trading_enabled"] is False
    assert report["schwab_order_endpoints_enabled"] is False
    assert report["account_mutation_enabled"] is False
    assert report["cadence"] == "15m"
    assert report["engine_role"] == "rotation"
    assert report["engine_role_label"] == "Rotation"
    assert report["lester_engine_profile"]["engine_role"] == "rotation"
    csv_text = (tmp_path / "shadow_paper_trades.csv").read_text()
    assert (
        "paper_trade_id,signal_ledger_id,timestamp,ticker,side,timestamp_bucket,"
        "observation_bucket,trade_judgment_bucket,decision_timestamp,rank,rank_bucket,"
        "allocation_policy,top3_equal_weight,protocol_name,deployment_class,"
        "deployment_block_reason,legacy_extended_raw_signal_bridge,execution_tier,"
        "initial_position_pct,position_cap_pct,paper_account_notional,target_notional,"
        "quantity,shadow_only_probe,raw_signal_source,daily_selected,"
        "initial_probe_eligible,followthrough_add_eligible,phase12e_compatibility_flag"
    ) in csv_text
    assert "diagnostic_50_30_20_weight" not in csv_text
    assert "quote_age_seconds,last_quote_update" in csv_text
    assert "AAA" in csv_text
    assert "RANK1" in csv_text
    assert "top3_equal_weight" in csv_text


def test_phase13_runner_persists_hold_primary_defensive_engine_role(tmp_path: Path) -> None:
    result = run_phase13_snapshot(
        candidates=[{"ticker": "AAA", "rank": 1, "signal_state": "ACTIONABLE_SMALL_TRADE"}],
        market_data_client=SequenceMarketDataClient(quote_time=LESTER_V1_OPEN_TS, bid=100.0),
        output_dir=tmp_path,
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(cadence="15m", engine_role="hold_primary_defensive"),
    )

    report = json.loads((tmp_path / "shadow_daily_report.json").read_text())

    assert result["daily_report"]["engine_role"] == "hold_primary_defensive"
    assert report["engine_role"] == "hold_primary_defensive"
    assert report["engine_role_label"] == "Hold Primary Defensive"
    assert report["lester_engine_profile"]["engine_role"] == "hold_primary_defensive"
    assert report["paper_trades_opened"] == 0


def test_phase13_runner_writes_audit_events_and_run_metadata(tmp_path: Path) -> None:
    result = run_phase13_snapshot(
        candidates=[{"ticker": "AAA", "rank": 1, "signal_state": "ACTIONABLE_SMALL_TRADE"}],
        market_data_client=SafeMarketDataClient(),
        output_dir=tmp_path,
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(cadence="30m"),
    )

    report = json.loads((tmp_path / "shadow_daily_report.json").read_text())
    events = [
        json.loads(line)
        for line in (tmp_path / "shadow_run_events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    assert report["run_metadata"]["run_id"] == RUN_TS.isoformat()
    assert report["run_metadata"]["trigger_source"] == "direct"
    assert report["run_metadata"]["scheduled_for"] is None
    assert report["run_metadata"]["overlap_blocked"] is False
    assert report["run_metadata"]["duration_seconds"] >= 0
    assert report["audit_event_log"] == {
        "path": str(tmp_path / "shadow_run_events.jsonl"),
        "event_count": len(events),
    }
    assert result["event_count"] == len(events)
    assert [event["event_type"] for event in events] == [
        "QuoteSnapshot",
        "CandidateSnapshot",
        "GateDecision",
        "PaperFill",
        "LedgerMutation",
        "DailyReport",
    ]
    assert all(event["run_id"] == RUN_TS.isoformat() for event in events)
    assert events[0]["payload"]["quote_tickers"] == ["AAA"]
    assert events[3]["payload"]["paper_trade_count"] == 1
    assert events[4]["payload"]["open_position_count"] == 1


def test_phase13_runner_reports_blocker_attribution_for_non_trades(tmp_path: Path) -> None:
    result = run_phase13_snapshot(
        candidates=[
            {
                "ticker": "CRDO",
                "rank": 1,
                "signal_state": "ACTIONABLE_SMALL_TRADE",
                "protocol_name": "risky_bucket_followthrough_protocol",
                "universe_tier": "EXTENDED",
                "top3_eligible": False,
                "actionable_eligible": False,
                "paper_trade_eligible": False,
                "watch_only": True,
            }
        ],
        market_data_client=SafeMarketDataClient(),
        output_dir=tmp_path,
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(cadence="30m"),
    )

    attribution = result["daily_report"]["blocker_attribution"]

    assert attribution["blocked_total"] == 1
    assert attribution["traded_total"] == 0
    assert attribution["by_reason"]["extended_watch_only"] == 1
    assert attribution["by_stage"]["simulator_eligibility"] == 1
    assert attribution["rows"][0] == {
        "ticker": "CRDO",
        "side": "BUY",
        "rank": 1,
        "blocked_reason": "extended_watch_only",
        "blocker_stage": "simulator_eligibility",
        "execution_tier": "probe",
        "signal_state": "ACTIONABLE_SMALL_TRADE",
    }


def test_phase13_blocker_attribution_prefers_specific_initial_probe_reason() -> None:
    attribution = _build_blocker_attribution(
        signal_rows=[
            {
                "ticker": "MU",
                "side": "BUY",
                "rank": 1,
                "blocked_reason": "not_actionable_small_trade",
                "initial_probe_block_reason": "orb_below_open_price",
                "mapping_block_reason": "non_executable_session_state",
                "execution_tier": "probe",
                "signal_state": "WATCH",
            }
        ],
        gate_blocks=[],
    )

    assert attribution["by_reason"] == {"orb_below_open_price": 1}
    assert attribution["by_stage"] == {"open_price_filter": 1}
    assert attribution["rows"][0] == {
        "ticker": "MU",
        "side": "BUY",
        "rank": 1,
        "blocked_reason": "orb_below_open_price",
        "blocker_stage": "open_price_filter",
        "execution_tier": "probe",
        "signal_state": "WATCH",
        "raw_blocked_reason": "not_actionable_small_trade",
        "initial_probe_block_reason": "orb_below_open_price",
        "mapping_block_reason": "non_executable_session_state",
    }


def test_phase13_runner_records_setup_maturity_context_from_shadow_artifact(tmp_path: Path) -> None:
    setup_artifact = tmp_path / "setup_maturity_shadow.json"
    setup_artifact.write_text(
        json.dumps(
            {
                "artifact_name": "setup_maturity_shadow",
                "as_of": "2026-06-10",
                "generated_at": RUN_TS.isoformat(),
                "observation_only": True,
                "selector_gate_enabled": False,
                "participates_in_recommendation": False,
                "setups": [
                    {
                        "ticker": "BEAM",
                        "stage": "STAGE_2_ADVANCE",
                        "setup_label": "EARLY",
                        "reasons": ["eligible_stage_but_setup_incomplete"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    result = run_phase13_snapshot(
        candidates=[{"ticker": "BEAM", "rank": 1, "signal_state": "ACTIONABLE_SMALL_TRADE"}],
        market_data_client=SafeMarketDataClient(),
        output_dir=tmp_path,
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(cadence="30m"),
        setup_maturity_artifact_path=setup_artifact,
    )

    trades = [
        json.loads(line)
        for line in (tmp_path / "shadow_paper_trades.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    buy = [trade for trade in trades if trade["side"] == "BUY"][0]
    assert buy["setup_maturity_label"] == "EARLY"
    assert buy["setup_maturity_stage"] == "STAGE_2_ADVANCE"
    assert buy["setup_maturity_reasons"] == ["eligible_stage_but_setup_incomplete"]
    assert buy["setup_maturity_observation_available"] is True
    assert result["daily_report"]["setup_maturity_trade_label_counts"] == {"EARLY": 1}
    csv_text = (tmp_path / "shadow_paper_trades.csv").read_text()
    assert "setup_maturity_label" in csv_text
    assert "EARLY" in csv_text


def test_phase13_runner_blocks_insufficient_data_setup_from_buying(tmp_path: Path) -> None:
    setup_artifact = tmp_path / "setup_maturity_shadow.json"
    setup_artifact.write_text(
        json.dumps(
            {
                "artifact_name": "setup_maturity_shadow",
                "as_of": "2026-06-17",
                "generated_at": RUN_TS.isoformat(),
                "observation_only": True,
                "selector_gate_enabled": False,
                "participates_in_recommendation": False,
                "setups": [
                    {
                        "ticker": "SPCX",
                        "stage": "INSUFFICIENT_DATA",
                        "setup_label": "NOT_SCORED",
                        "reasons": ["stage_not_eligible"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    result = run_phase13_snapshot(
        candidates=[
            {
                "ticker": "SPCX",
                "rank": 1,
                "signal_state": "ACTIONABLE_SMALL_TRADE",
                "daily_selected": True,
                "daily_eligible": True,
                "initial_probe_eligible": True,
                "deployment_class": "CORE_DEPLOYABLE",
                "paper_trade_eligible": True,
                "watch_only": False,
                "top3_eligible": True,
                "actionable_eligible": True,
                "entry_price": 205.0,
                "stop_price": 175.0,
                "liquidity_score": 50,
            }
        ],
        market_data_client=SafeMarketDataClient(),
        output_dir=tmp_path,
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(cadence="30m"),
        setup_maturity_artifact_path=setup_artifact,
    )

    trades_path = tmp_path / "shadow_paper_trades.jsonl"
    trades = [
        json.loads(line)
        for line in trades_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ] if trades_path.exists() else []
    signals = [
        json.loads(line)
        for line in (tmp_path / "shadow_signal_ledger.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    assert trades == []
    spcx = [row for row in signals if row["ticker"] == "SPCX"][0]
    assert spcx["signal_state"] == "WATCH"
    assert spcx["initial_probe_block_reason"] == "insufficient_price_history_at_entry"
    assert spcx["setup_maturity_stage"] == "INSUFFICIENT_DATA"
    assert result["daily_report"]["insufficient_data_entry_blocked_count"] == 1


def test_phase13_runner_applies_portfolio_execution_gate_before_buying(tmp_path: Path) -> None:
    candidates = [
        {
            "ticker": ticker,
            "rank": idx,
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
        for idx, ticker in enumerate(["AAA", "BBB", "CCC"], start=1)
    ]

    result = run_phase13_snapshot(
        candidates=candidates,
        market_data_client=SafeMarketDataClient(),
        output_dir=tmp_path,
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(cadence="30m", timestamp_bucket_minutes=30, trade_judgment_bucket_minutes=30),
        execution_gate=PortfolioExecutionGate(max_new_buys_per_day=1),
    )

    trades = [
        json.loads(line)
        for line in (tmp_path / "shadow_paper_trades.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [trade["ticker"] for trade in trades if trade["side"] == "BUY"] == ["AAA"]
    assert result["daily_report"]["execution_gate"]["blocked_counts"]["daily_new_buy_cap"] == 2


def test_shadow_trade_email_notifier_builds_buy_email_for_configured_recipient(monkeypatch) -> None:
    monkeypatch.setenv("SHADOW_TRADE_EMAIL_ENABLED", "1")
    monkeypatch.setenv("SHADOW_TRADE_EMAIL_TO", "xw5529@gmail.com")
    monkeypatch.setenv("DIGEST_SMTP_USER", "sender@example.com")
    monkeypatch.setenv("DIGEST_SMTP_PASS", "app-password")
    notifier = ShadowTradeEmailNotifier()

    subject, html = notifier._build_trade_email(  # noqa: SLF001
        {
            "ticker": "CELH",
            "side": "BUY",
            "quantity": 34,
            "simulated_fill_price": 28.74,
            "fill_price_source": "ask_plus_slippage",
            "target_notional": 1000.0,
            "position_cap_pct": 0.10,
            "rank_bucket": "RANK4",
            "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
            "execution_tier": "initial_probe",
            "protocol_name": "risky_bucket_followthrough_protocol",
            "trade_judgment_bucket": "2026-06-12T18:30:00+00:00",
        },
        run_timestamp=RUN_TS,
        daily_report={"daily_verdict": "SHADOW_READY", "paper_trades_opened": 1, "open_positions": 1},
    )

    assert notifier.to_addr == "xw5529@gmail.com"
    assert "BUY CELH" in subject
    assert "34 sh" in subject
    assert "$28.74" in subject
    assert "EXTENDED_ALPHA_QUALIFIED" in html
    assert "ask_plus_slippage" in html
    assert "This is not a live broker order" in html


def test_shadow_trade_email_notifier_labels_parallel_paper_account(monkeypatch) -> None:
    monkeypatch.setenv("SHADOW_TRADE_EMAIL_ENABLED", "1")
    monkeypatch.setenv("SHADOW_TRADE_EMAIL_TO", "xw5529@gmail.com")
    monkeypatch.setenv("DIGEST_SMTP_USER", "sender@example.com")
    monkeypatch.setenv("DIGEST_SMTP_PASS", "app-password")
    notifier = ShadowTradeEmailNotifier()

    subject, html = notifier._build_trade_email(  # noqa: SLF001
        {
            "ticker": "CRDO",
            "side": "BUY",
            "quantity": 7,
            "simulated_fill_price": 72.5,
            "paper_account_lane": "lester_v1",
            "paper_account_label": "Lester v1",
            "paper_account_selector": "setup_family_first",
            "paper_account_start_at": "2026-06-24T09:30:00-04:00",
        },
        run_timestamp=RUN_TS,
    )

    assert "[MYPEICE Shadow] Lester v1 BUY CRDO" in subject
    assert "Paper account" in html
    assert "Lester v1" in html
    assert "setup_family_first" in html


def test_shadow_trade_email_notifier_is_disabled_by_default(monkeypatch) -> None:
    monkeypatch.delenv("SHADOW_TRADE_EMAIL_ENABLED", raising=False)
    monkeypatch.setenv("SHADOW_TRADE_EMAIL_TO", "xw5529@gmail.com")
    monkeypatch.setenv("DIGEST_SMTP_USER", "sender@example.com")
    monkeypatch.setenv("DIGEST_SMTP_PASS", "app-password")

    result = ShadowTradeEmailNotifier().send_trade_notification(
        {"ticker": "CELH", "side": "BUY"},
        run_timestamp=RUN_TS,
    )

    assert result == {"sent": False, "ticker": "CELH", "side": "BUY", "reason": "trade_email_disabled"}


def test_shadow_trade_email_notifier_blocks_placeholder_tickers(monkeypatch) -> None:
    monkeypatch.setenv("SHADOW_TRADE_EMAIL_ENABLED", "1")
    monkeypatch.setenv("SHADOW_TRADE_EMAIL_TO", "xw5529@gmail.com")
    monkeypatch.setenv("DIGEST_SMTP_USER", "sender@example.com")
    monkeypatch.setenv("DIGEST_SMTP_PASS", "app-password")

    result = ShadowTradeEmailNotifier().send_trade_notification(
        {"ticker": "AAABBBCC", "side": "BUY"},
        run_timestamp=RUN_TS,
    )

    assert result == {
        "sent": False,
        "ticker": "AAABBBCC",
        "side": "BUY",
        "to": "xw5529@gmail.com",
        "reason": "placeholder_ticker_blocked",
    }


def test_shadow_trade_email_notifier_skips_when_smtp_unconfigured(monkeypatch) -> None:
    monkeypatch.setenv("SHADOW_TRADE_EMAIL_ENABLED", "1")
    monkeypatch.setenv("SHADOW_TRADE_EMAIL_TO", "xw5529@gmail.com")
    monkeypatch.delenv("DIGEST_SMTP_USER", raising=False)
    monkeypatch.delenv("DIGEST_SMTP_PASS", raising=False)

    result = ShadowTradeEmailNotifier().send_trade_notification(
        {"ticker": "CELH", "side": "BUY"},
        run_timestamp=RUN_TS,
    )

    assert result == {
        "sent": False,
        "ticker": "CELH",
        "side": "BUY",
        "to": "xw5529@gmail.com",
        "reason": "smtp_not_configured",
    }


def test_phase13_runner_notifies_when_paper_trade_is_created(tmp_path: Path) -> None:
    notifier = CapturingTradeEmailNotifier()

    result = run_phase13_snapshot(
        candidates=[{"ticker": "AAA", "rank": 1, "signal_state": "ACTIONABLE_SMALL_TRADE"}],
        market_data_client=SafeMarketDataClient(),
        output_dir=tmp_path,
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(cadence="15m"),
        trade_email_notifier=notifier,
    )

    assert len(notifier.calls) == 1
    assert notifier.calls[0]["trades"][0]["ticker"] == "AAA"
    assert notifier.calls[0]["trades"][0]["side"] == "BUY"
    assert result["daily_report"]["trade_email_notifications"] == [
        {"sent": True, "ticker": "AAA", "side": "BUY", "to": "xw5529@gmail.com"}
    ]
    report = json.loads((tmp_path / "shadow_daily_report.json").read_text())
    assert report["trade_email_notifications"][0]["ticker"] == "AAA"


def test_phase13_parallel_selector_accounts_keep_ledgers_and_email_separate(tmp_path: Path) -> None:
    notifier = CapturingTradeEmailNotifier()

    result = run_phase13_parallel_selector_accounts(
        candidates=[
            {
                "ticker": "NVDA",
                "rank": 1,
                "signal_state": "ACTIONABLE_SMALL_TRADE",
                "daily_selected": True,
                "initial_probe_eligible": True,
                "setup_family": "unclassified",
                "setup_quality_score": 0.0,
            },
            {
                "ticker": "BBB",
                "rank": 2,
                "signal_state": "WATCH",
                "daily_selected": False,
                "initial_probe_eligible": False,
                "initial_probe_block_reason": "not_daily_selected",
                "setup_family": "stage2_pullback",
                "setup_quality_score": 0.82,
            },
        ],
        market_data_client=SequenceMarketDataClient(quote_time=LESTER_V1_OPEN_TS, bid=100.0),
        output_dir=tmp_path,
        run_timestamp=LESTER_V1_OPEN_TS,
        config=ShadowLiveConfig(cadence="15m"),
        trade_email_notifier=notifier,
    )

    accounts = result["selector_accounts"]
    assert set(accounts) == {"lester_v0", "lester_v1"}
    assert accounts["lester_v0"]["daily_report"]["paper_trades_opened"] == 1
    assert accounts["lester_v1"]["daily_report"]["paper_trades_opened"] == 1
    assert len(notifier.calls) == 2
    assert notifier.calls[0]["trades"][0]["ticker"] == "NVDA"
    assert notifier.calls[0]["trades"][0]["paper_account_lane"] == "lester_v0"
    assert notifier.calls[0]["trades"][0]["paper_account_label"] == "Lester v0"
    assert notifier.calls[0]["trades"][0]["paper_account_start_date"] == "2026-06-15"
    assert notifier.calls[1]["trades"][0]["ticker"] == "BBB"
    assert notifier.calls[1]["trades"][0]["paper_account_lane"] == "lester_v1"
    assert notifier.calls[1]["trades"][0]["paper_account_label"] == "Lester v1"
    assert notifier.calls[1]["trades"][0]["paper_account_start_at"] == "2026-06-24T09:30:00-04:00"

    old_trade = json.loads(
        (tmp_path / "selector_accounts" / "lester_v0" / "shadow_paper_trades.jsonl").read_text()
    )
    setup_trade = json.loads(
        (tmp_path / "selector_accounts" / "lester_v1" / "shadow_paper_trades.jsonl").read_text()
    )
    assert old_trade["ticker"] == "NVDA"
    assert setup_trade["ticker"] == "BBB"
    assert result["accounts"][0]["label"] == "Lester v0"
    assert result["accounts"][1]["label"] == "Lester v1"


def test_lester_v1_parallel_account_waits_until_june_24_open(tmp_path: Path) -> None:
    notifier = CapturingTradeEmailNotifier()

    result = run_phase13_parallel_selector_accounts(
        candidates=[
            {
                "ticker": "BBB",
                "rank": 1,
                "signal_state": "WATCH",
                "daily_selected": False,
                "initial_probe_eligible": False,
                "initial_probe_block_reason": "not_daily_selected",
                "setup_family": "stage2_pullback",
                "setup_quality_score": 0.82,
            },
        ],
        market_data_client=SafeMarketDataClient(),
        output_dir=tmp_path,
        run_timestamp=datetime(2026, 6, 24, 13, 0, tzinfo=timezone.utc),
        config=ShadowLiveConfig(cadence="15m"),
        trade_email_notifier=notifier,
    )

    assert result["selector_accounts"]["lester_v1"]["daily_report"]["paper_trades_opened"] == 0
    signal_rows = (tmp_path / "selector_accounts" / "lester_v1" / "shadow_signal_ledger.jsonl").read_text()
    assert "lester_v1_starts_2026_06_24_open" in signal_rows
    assert notifier.calls == [
        {
            "trades": [],
            "run_timestamp": datetime(2026, 6, 24, 13, 0, tzinfo=timezone.utc),
            "daily_report": result["selector_accounts"]["lester_v0"]["daily_report"],
        },
        {
            "trades": [],
            "run_timestamp": datetime(2026, 6, 24, 13, 0, tzinfo=timezone.utc),
            "daily_report": result["selector_accounts"]["lester_v1"]["daily_report"],
        },
    ]


def test_lester_v0_parallel_account_seeds_existing_june_15_runtime_ledger(tmp_path: Path) -> None:
    (tmp_path / "shadow_positions.json").write_text(
        json.dumps({"open_positions": {"ARM": {"quantity": 3, "entry_date": "2026-06-15"}}}),
        encoding="utf-8",
    )
    (tmp_path / "shadow_paper_trades.jsonl").write_text(
        json.dumps({"ticker": "ARM", "side": "BUY", "entry_date": "2026-06-15"}) + "\n",
        encoding="utf-8",
    )
    (tmp_path / "shadow_signal_ledger.jsonl").write_text(
        json.dumps({"ticker": "ARM", "run_id": "2026-06-15T13:31:10+00:00"}) + "\n",
        encoding="utf-8",
    )

    result = run_phase13_parallel_selector_accounts(
        candidates=[],
        market_data_client=SafeMarketDataClient(),
        output_dir=tmp_path,
        run_timestamp=LESTER_V1_OPEN_TS,
        config=ShadowLiveConfig(cadence="15m"),
        trade_email_notifier=CapturingTradeEmailNotifier(),
    )

    seeded_positions = json.loads(
        (tmp_path / "selector_accounts" / "lester_v0" / "shadow_positions.json").read_text()
    )
    seeded_trades = (tmp_path / "selector_accounts" / "lester_v0" / "shadow_paper_trades.jsonl").read_text()
    assert seeded_positions["open_positions"]["ARM"]["entry_date"] == "2026-06-15"
    assert '"entry_date": "2026-06-15"' in seeded_trades
    assert result["accounts"][0]["account_start_date"] == "2026-06-15"


def test_lester_v0_parallel_account_resyncs_existing_empty_lane_from_baseline(tmp_path: Path) -> None:
    (tmp_path / "shadow_positions.json").write_text(
        json.dumps({"open_positions": {"ARM": {"quantity": 3, "entry_date": "2026-06-15"}}}),
        encoding="utf-8",
    )
    (tmp_path / "shadow_paper_trades.jsonl").write_text(
        json.dumps({"ticker": "ARM", "side": "BUY", "entry_date": "2026-06-15"}) + "\n",
        encoding="utf-8",
    )
    stale_lane = tmp_path / "selector_accounts" / "lester_v0"
    stale_lane.mkdir(parents=True)
    (stale_lane / "shadow_positions.json").write_text(
        json.dumps({"open_positions": {}}),
        encoding="utf-8",
    )
    (stale_lane / "shadow_paper_trades.jsonl").write_text("", encoding="utf-8")

    run_phase13_parallel_selector_accounts(
        candidates=[],
        market_data_client=SafeMarketDataClient(),
        output_dir=tmp_path,
        run_timestamp=LESTER_V1_OPEN_TS,
        config=ShadowLiveConfig(cadence="15m"),
        trade_email_notifier=CapturingTradeEmailNotifier(),
    )

    synced_positions = json.loads((stale_lane / "shadow_positions.json").read_text())
    synced_trades = (stale_lane / "shadow_paper_trades.jsonl").read_text()
    assert synced_positions["open_positions"]["ARM"]["entry_date"] == "2026-06-15"
    assert '"ticker": "ARM"' in synced_trades


def test_intraday_rows_exclude_in_progress_five_minute_bar() -> None:
    rows = [
        {"datetime": "2026-06-26T14:25:00+00:00", "close": 100.0},
        {"datetime": "2026-06-26T14:30:00+00:00", "close": 101.0},
        {"datetime": "2026-06-26T14:35:00+00:00", "close": 106.0},
    ]

    complete = _intraday_rows_at_or_before(
        rows,
        datetime(2026, 6, 26, 14, 38, tzinfo=timezone.utc),
    )

    assert [row["datetime"] for row in complete] == [
        "2026-06-26T14:25:00+00:00",
        "2026-06-26T14:30:00+00:00",
    ]


def test_live_buyday_entry_rejects_stale_intraday_structure() -> None:
    rows = [
        {"datetime": "2026-06-26T14:25:00+00:00", "high": 100.0, "low": 99.0, "close": 99.5, "volume": 1000},
        {"datetime": "2026-06-26T14:30:00+00:00", "high": 104.0, "low": 100.0, "close": 103.0, "volume": 2000},
    ]

    assert not _live_buyday_entry_confirmed(
        rows,
        datetime(2026, 6, 26, 14, 45, tzinfo=timezone.utc),
        "vwap_only",
    )


def test_live_buyday_entry_supports_green_reclaim_rank_limited_challenger() -> None:
    rows = [
        {
            "datetime": "2026-06-26T14:30:00+00:00",
            "open": 100.0,
            "high": 111.0,
            "low": 99.0,
            "close": 110.0,
            "volume": 10000,
        },
        {
            "datetime": "2026-06-26T15:00:00+00:00",
            "open": 104.0,
            "high": 106.0,
            "low": 103.0,
            "close": 105.0,
            "volume": 100,
        },
    ]
    run_timestamp = datetime(2026, 6, 26, 15, 7, tzinfo=timezone.utc)

    assert not _live_buyday_entry_confirmed(rows, run_timestamp, "vwap_only")
    assert _live_buyday_entry_confirmed(
        rows,
        run_timestamp,
        "vwap_or_green_reclaim",
        row={"rank": 2},
        green_reclaim_rank_limit=2,
    )
    assert not _live_buyday_entry_confirmed(
        rows,
        run_timestamp,
        "vwap_or_green_reclaim",
        row={"rank": 3},
        green_reclaim_rank_limit=2,
    )


def test_live_buyday_entry_green_reclaim_can_reject_chasing_penalty() -> None:
    rows = [
        {
            "datetime": "2026-06-26T14:30:00+00:00",
            "open": 100.0,
            "high": 111.0,
            "low": 99.0,
            "close": 110.0,
            "volume": 10000,
        },
        {
            "datetime": "2026-06-26T15:00:00+00:00",
            "open": 104.0,
            "high": 106.0,
            "low": 103.0,
            "close": 105.0,
            "volume": 100,
        },
    ]
    run_timestamp = datetime(2026, 6, 26, 15, 7, tzinfo=timezone.utc)

    assert not _live_buyday_entry_confirmed(
        rows,
        run_timestamp,
        "vwap_or_green_reclaim",
        row={"rank": 2, "setup_quality_components": {"chasing_penalty_bucket": "high"}},
        green_reclaim_rank_limit=2,
        green_reclaim_reject_chasing=True,
    )
    assert _live_buyday_entry_confirmed(
        rows,
        run_timestamp,
        "vwap_or_green_reclaim",
        row={"rank": 2, "setup_quality_components": {"chasing_penalty_bucket": "none"}},
        green_reclaim_rank_limit=2,
        green_reclaim_reject_chasing=True,
    )


def test_phase13_report_enriches_parallel_lester_v0_pnl_from_lane_ledger(tmp_path: Path) -> None:
    parent = tmp_path / "selector_accounts"
    lane_dir = parent / "lester_v0"
    lane_dir.mkdir(parents=True)
    (lane_dir / "shadow_positions.json").write_text(
        json.dumps(
            {
                "open_positions": {
                    "ARM": {
                        "quantity": 2,
                        "entry_price": 100.0,
                        "current_mark": 112.5,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    (lane_dir / "shadow_paper_trades.jsonl").write_text(
        json.dumps({"paper_trade_id": "buy-arm", "ticker": "ARM", "side": "BUY", "quantity": 2, "simulated_fill_price": 100.0})
        + "\n"
        + json.dumps({"paper_trade_id": "sell-old", "ticker": "OLD", "side": "SELL", "realized_pnl": 37.5})
        + "\n",
        encoding="utf-8",
    )
    report_path = parent / "parallel_selector_accounts_report.json"
    report_path.write_text(
        json.dumps(
            {
                "contract": "phase13_parallel_selector_accounts_lester_v0_vs_v1",
                "output_dir": str(parent),
                "selector_accounts": {
                    "lester_v0": {"daily_report": {}},
                    "lester_v1": {"daily_report": {}},
                },
            }
        ),
        encoding="utf-8",
    )

    payload = main._read_parallel_selector_accounts_report([report_path])

    summary = payload["selector_accounts"]["lester_v0"]["daily_report"]["paper_trading_summary"]
    assert summary["open_cost_basis"] == 200.0
    assert summary["unrealized_pnl"] == 25.0
    assert summary["realized_pnl"] == 37.5
    assert summary["total_pnl"] == 62.5
    assert payload["selector_accounts"]["lester_v0"]["daily_report"]["paper_pnl"] == 62.5


def test_buyday_entry_challenger_report_summarizes_independent_ledger(tmp_path: Path) -> None:
    challenger_dir = tmp_path / "phase13_buyday_green_rank2"
    challenger_dir.mkdir()
    (challenger_dir / "shadow_daily_report.json").write_text(
        json.dumps(
            {
                "run_id": "green-run",
                "date": "2026-06-24",
                "daily_verdict": "SHADOW_READY",
                "buyday_entry_engine": "vwap_or_green_reclaim",
                "green_reclaim_rank_limit": 2,
                "green_reclaim_min_score": None,
                "green_reclaim_reject_chasing": True,
                "buyday_entry_engine_confirmed": 1,
                "buyday_entry_engine_blocked": 2,
                "buyday_entry_engine_unavailable": 0,
                "paper_trades_opened": 1,
                "paper_trades_closed": 0,
            }
        ),
        encoding="utf-8",
    )
    (challenger_dir / "shadow_positions.json").write_text(
        json.dumps(
            {
                "open_positions": {
                    "TSM": {
                        "quantity": 4,
                        "entry_price": 100.0,
                        "current_mark": 112.0,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    (challenger_dir / "shadow_paper_trades.jsonl").write_text(
        json.dumps(
            {
                "paper_trade_id": "buy-tsm",
                "ticker": "TSM",
                "side": "BUY",
                "quantity": 4,
                "simulated_fill_price": 100.0,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (challenger_dir / "shadow_run_events.jsonl").write_text(
        json.dumps(
            {
                "timestamp": "2026-06-25T03:45:00+00:00",
                "event_type": "after_hours_smoke",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    payload = main._read_buyday_entry_challenger_report(
        challenger_dir,
        baseline_summary={"total_pnl": 25.0},
    )

    assert payload["available"] is True
    assert payload["profile"] == "green_rank2_no_chase"
    assert payload["buyday_entry_engine"] == "vwap_or_green_reclaim"
    assert payload["green_reclaim_rank_limit"] == 2
    assert payload["green_reclaim_reject_chasing"] is True
    assert payload["confirmed"] == 1
    assert payload["blocked"] == 2
    assert payload["unavailable"] == 0
    assert payload["paper_trading_summary"]["total_pnl"] == 48.0
    assert payload["baseline_paper_pnl"] == 25.0
    assert payload["pnl_delta_vs_baseline"] is None
    assert payload["comparison_scope"] == "same_start_unavailable"
    assert payload["same_start_comparison"]["available"] is False
    assert payload["same_start_comparison"]["comparison_start"] is None
    assert payload["same_start_comparison"]["comparison_start_source"] == "missing_buyday_entry_same_start_anchor.json"
    assert payload["readiness"]["status"] in {"waiting_for_regular_session", "ready_for_collection", "unavailable"}
    assert payload["recent_paper_trades"][0]["ticker"] == "TSM"


def test_buyday_relaxation_audit_summary_reads_verdict_fields(tmp_path: Path, monkeypatch) -> None:
    audit_dir = tmp_path / "runtime" / "lester_engine_backtests" / "buyday_entry_relaxation_v0"
    audit_dir.mkdir(parents=True)
    (audit_dir / "buyday_entry_relaxation_audit.json").write_text(
        json.dumps(
            {
                "status": "paper_challenger_only",
                "verdict": {
                    "live_profile_sweep_best_policy": "green_rank2_no_chase",
                    "live_profile_sweep_tested_windows": 3,
                    "live_profile_sweep_positive_windows": 3,
                    "live_profile_sweep_negative_windows": 0,
                    "live_profile_sweep_min_return_pp_vs_current": 0.91,
                    "live_profile_sweep_avg_return_pp_vs_current": 2.02,
                    "live_profile_sweep_max_return_pp_vs_current": 2.58,
                    "live_profile_sweep_avg_confirmed_delta_vs_current": 22.0,
                    "live_profile_sweep_avg_challenger_only_loss_count": 1.33,
                    "live_profile_sweep_worst_challenger_only_episode_pnl": -93.51,
                    "live_profile_sweep_note": "paper observation remains required",
                    "live_profile_sweep_efficiency_note": "stable ranking prefers no-chase variants",
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(main, "_REPO_ROOT", tmp_path)

    payload = main._read_buyday_relaxation_audit_summary()

    assert payload["available"] is True
    assert payload["status"] == "paper_challenger_only"
    assert payload["best_policy"] == "green_rank2_no_chase"
    assert payload["tested_windows"] == 3
    assert payload["positive_windows"] == 3
    assert payload["negative_windows"] == 0
    assert payload["min_return_pp_vs_current"] == 0.91
    assert payload["avg_return_pp_vs_current"] == 2.02
    assert payload["worst_challenger_only_episode_pnl"] == -93.51
    assert "paper observation" in payload["note"]


def test_buyday_same_start_status_endpoint_exposes_readiness(monkeypatch) -> None:
    from scripts import run_buyday_entry_same_start_observation as runner

    monkeypatch.setattr(
        runner,
        "_collector_health",
        lambda: {
            "label": "com.mypeice.buyday-same-start",
            "running": True,
            "pid": 12345,
            "launchctl_state": "active",
        },
    )
    monkeypatch.setattr(
        runner,
        "_relaxation_audit_summary",
        lambda: {
            "available": True,
            "best_policy": "green_rank2_no_chase",
            "tested_windows": 3,
            "positive_windows": 3,
            "negative_windows": 0,
        },
    )

    payload = main.buyday_entry_same_start_status()

    assert payload["status"] in {"waiting_for_regular_session", "ready_for_collection"}
    assert "same_start_comparison" in payload
    assert payload["relaxation_audit"]["best_policy"] == "green_rank2_no_chase"
    assert payload["relaxation_audit"]["tested_windows"] == 3
    assert payload["relaxation_audit"]["negative_windows"] == 0
    assert payload["collector"]["running"] is True
    assert payload["collector"]["pid"] == 12345
    assert "recommended_command" in payload


def test_buyday_same_start_run_endpoint_respects_session_guard(monkeypatch) -> None:
    from scripts import run_buyday_entry_same_start_observation as runner

    def fake_run_same_start_observation(**kwargs):
        assert kwargs["limit"] == 5
        assert kwargs["include_diagnostics"] is True
        assert kwargs["engine_role"] == "rotation"
        assert kwargs["allow_closed_session"] is False
        return {"status": "skipped", "reason": "outside_regular_session"}

    monkeypatch.setattr(runner, "run_same_start_observation", fake_run_same_start_observation)

    response = TestClient(main.app).post("/investment/shadow-live/phase13/buyday-entry/same-start/run")

    assert response.status_code == 200
    assert response.json() == {"status": "skipped", "reason": "outside_regular_session"}


def test_live_daily_selector_artifact_persists_pit_candidate_supply_without_forward_fields(tmp_path: Path) -> None:
    artifact_path = write_live_daily_selector_artifact(
        {
            "source": "opportunity_candidate_snapshots",
            "stored_rows": 1,
            "candidate_count": 1,
            "skipped_count": 0,
            "candidates": [
                {
                    "ticker": "CELH",
                    "rank": 4,
                    "rank_overall": 4,
                    "first_cluster_flag": True,
                    "daily_selected": True,
                    "signal_state": "ACTIONABLE_SMALL_TRADE",
                    "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
                    "mapping_rule": "daily_selected_first_cluster_to_initial_probe",
                    "forward_3d": 0.25,
                    "net_return": 0.1,
                }
            ],
        },
        tmp_path,
        generated_at=RUN_TS,
    )

    payload = json.loads(artifact_path.read_text())
    latest = json.loads((tmp_path / "latest_daily_selector_artifact.json").read_text())

    assert payload == latest
    assert payload["artifact_type"] == "phase13_live_daily_selector"
    assert payload["as_of"] == "2026-06-10"
    assert payload["pit_decision_fields_only"] is True
    assert payload["candidate_count"] == 1
    assert payload["rows"][0]["ticker"] == "CELH"
    assert payload["rows"][0]["first_cluster_flag"] is True
    assert payload["rows"][0]["mapping_rule"] == "daily_selected_first_cluster_to_initial_probe"
    assert "forward_3d" not in payload["rows"][0]
    assert "net_return" not in payload["rows"][0]


def test_live_daily_selector_artifact_keeps_append_only_intraday_snapshots(tmp_path: Path) -> None:
    candidate_result = {
        "source": "opportunity_candidate_snapshots",
        "candidates": [
            {
                "ticker": "CELH",
                "rank": 4,
                "signal_state": "ACTIONABLE_SMALL_TRADE",
                "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
            }
        ],
    }

    write_live_daily_selector_artifact(
        candidate_result,
        tmp_path,
        generated_at=datetime(2026, 6, 12, 14, 0, tzinfo=timezone.utc),
    )
    write_live_daily_selector_artifact(
        candidate_result,
        tmp_path,
        generated_at=datetime(2026, 6, 12, 18, 30, tzinfo=timezone.utc),
    )

    snapshots = sorted((tmp_path / "daily_selector_artifacts" / "snapshots").glob("daily_selector_2026-06-12_*.json"))
    assert len(snapshots) == 2
    assert (tmp_path / "daily_selector_artifacts" / "daily_selector_2026-06-12.json").exists()
    assert (tmp_path / "latest_daily_selector_artifact.json").exists()


def test_phase13_runner_evaluates_open_positions_with_exit_engine(tmp_path: Path) -> None:
    save_position_ledger(
        tmp_path / "shadow_positions.json",
        ShadowPositionLedger.from_positions(
            {
                "AAA": {
                    "ticker": "AAA",
                    "quantity": 10,
                    "entry_date": (RUN_TS.date() - timedelta(days=1)).isoformat(),
                    "entry_price": 100.0,
                    "paper_trade_id": "entry-1",
                    "position_cap_pct": 0.15,
                    "paper_account_notional": 10_000.0,
                    "target_notional": 1_500.0,
                }
            }
        ),
    )

    result = run_phase13_snapshot(
        candidates=[],
        market_data_client=SequenceMarketDataClient(quote_time=RUN_TS, bid=87.0),
        output_dir=tmp_path,
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(cadence="15m"),
    )

    report = json.loads((tmp_path / "shadow_daily_report.json").read_text())
    trades = [json.loads(line) for line in (tmp_path / "shadow_paper_trades.jsonl").read_text().splitlines()]
    signals = [json.loads(line) for line in (tmp_path / "shadow_signal_ledger.jsonl").read_text().splitlines()]
    ledger = load_position_ledger(tmp_path / "shadow_positions.json")

    assert result["quote_tickers"] == ["AAA"]
    assert trades[-1]["side"] == "SELL"
    assert trades[-1]["exit_trigger"] == "hard_stop"
    assert trades[-1]["realized_pnl"] < 0
    assert signals[-1]["signal_state"] == "EXIT"
    assert signals[-1]["exit_decision"] == "sell"
    assert signals[-1]["exit_trigger"] == "hard_stop"
    assert report["paper_trades_closed"] == 1
    assert report["exit_engine_open_position_reviews"][0]["ticker"] == "AAA"
    assert report["exit_engine_open_position_reviews"][0]["decision"] == "sell"
    trace = report["exit_engine_open_position_reviews"][0]["decision_trace"]
    assert [step["rule"] for step in trace] == [
        "hard_stop",
        "thesis_invalidation",
        "market_failure",
        "event_exhaustion",
        "early_protection",
        "profit_protection",
        "trailing_stop",
        "time_stop",
    ]
    assert trace[0]["status"] == "triggered"
    assert all(step["status"] == "skipped_after_trigger" for step in trace[1:])
    assert "AAA" not in ledger.open_positions


def test_phase13_runner_uses_persisted_live_mark_path_for_trailing_stop(tmp_path: Path) -> None:
    save_position_ledger(
        tmp_path / "shadow_positions.json",
        ShadowPositionLedger.from_positions(
            {
                "AAA": {
                    "ticker": "AAA",
                    "quantity": 10,
                    "entry_date": (RUN_TS.date() - timedelta(days=1)).isoformat(),
                    "entry_price": 100.0,
                    "paper_trade_id": "entry-1",
                    "position_cap_pct": 0.15,
                    "paper_account_notional": 10_000.0,
                    "target_notional": 1_500.0,
                    "stop_price": 94.0,
                    "mark_path": [
                        {
                            "date": (RUN_TS - timedelta(days=1)).isoformat(),
                            "close": 100.0,
                            "source": "entry",
                        },
                        {
                            "date": (RUN_TS - timedelta(hours=1)).isoformat(),
                            "close": 120.0,
                            "source": "live_mark",
                        },
                    ],
                }
            }
        ),
    )

    result = run_phase13_snapshot(
        candidates=[],
        market_data_client=SequenceMarketDataClient(quote_time=RUN_TS, bid=107.0),
        output_dir=tmp_path,
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(cadence="15m"),
    )

    report = json.loads((tmp_path / "shadow_daily_report.json").read_text())
    trades = [json.loads(line) for line in (tmp_path / "shadow_paper_trades.jsonl").read_text().splitlines()]

    assert trades[-1]["side"] == "SELL"
    assert trades[-1]["exit_trigger"] == "trailing_stop"
    assert trades[-1]["max_price_during_hold"] == 120.0
    assert trades[-1]["exit_capture_ratio"] == 0.890775
    assert trades[-1]["exit_giveback_from_peak"] == 0.109225
    assert report["exit_engine_open_position_reviews"][0]["trigger"] == "trailing_stop"
    assert report["exit_engine_open_position_reviews"][0]["evidence"]["peak_price"] == 120.0
    assert "AAA" not in load_position_ledger(tmp_path / "shadow_positions.json").open_positions
    assert result["daily_report"]["paper_trades_closed"] == 1


def test_phase13_exit_candidates_use_benchmark_path_for_market_failure() -> None:
    ledger = ShadowPositionLedger.from_positions(
        {
            "AAA": {
                "ticker": "AAA",
                "quantity": 10,
                "entry_date": (RUN_TS - timedelta(days=2)).date().isoformat(),
                "entry_price": 100.0,
                "paper_trade_id": "entry-1",
                "stop_price": 90.0,
            }
        }
    )
    quote = MarketDataQuote(
        ticker="AAA",
        bid=99.0,
        ask=99.2,
        last=99.1,
        mark=99.0,
        quote_time=RUN_TS,
        freshness_seconds=1,
        market_session="regular",
        source="test",
    )

    candidates, reviews = _exit_candidates_from_open_positions(
        ledger=ledger,
        quotes={"AAA": quote},
        run_timestamp=RUN_TS,
        benchmark_path=[
            {"date": (RUN_TS - timedelta(days=1)).isoformat(), "close": 100.0},
            {"date": RUN_TS.isoformat(), "close": 94.0},
        ],
    )

    assert candidates[0]["exit_trigger"] == "market_failure"
    assert reviews[0]["trigger"] == "market_failure"
    assert reviews[0]["evidence"]["benchmark_5d_return"] == -0.06


def test_phase13_exit_candidates_use_structured_exit_events_for_thesis_invalidation() -> None:
    ledger = ShadowPositionLedger.from_positions(
        {
            "AAA": {
                "ticker": "AAA",
                "quantity": 10,
                "entry_date": RUN_TS.date().isoformat(),
                "entry_price": 100.0,
                "paper_trade_id": "entry-1",
                "stop_price": 90.0,
            }
        }
    )
    quote = MarketDataQuote(
        ticker="AAA",
        bid=101.0,
        ask=101.2,
        last=101.1,
        mark=101.0,
        quote_time=RUN_TS,
        freshness_seconds=1,
        market_session="regular",
        source="test",
    )

    candidates, reviews = _exit_candidates_from_open_positions(
        ledger=ledger,
        quotes={"AAA": quote},
        run_timestamp=RUN_TS,
        events_by_ticker={
            "AAA": [
                {
                    "thesis_invalidated": True,
                    "severity": "trim",
                    "reason": "Risk event contradicted the entry thesis.",
                }
            ]
        },
    )

    assert candidates[0]["exit_trigger"] == "thesis_invalidation"
    assert candidates[0]["exit_decision"] == "trim"
    assert reviews[0]["trigger"] == "thesis_invalidation"


def test_phase13_winner_floor_guard_is_observation_only() -> None:
    ledger = ShadowPositionLedger.from_positions(
        {
            "AAA": {
                "ticker": "AAA",
                "quantity": 10,
                "entry_date": (RUN_TS - timedelta(days=2)).date().isoformat(),
                "entry_price": 100.0,
                "paper_trade_id": "entry-1",
                "stop_price": 90.0,
                "mark_path": [
                    {"date": (RUN_TS - timedelta(days=2)).isoformat(), "close": 100.0},
                    {"date": (RUN_TS - timedelta(days=1)).isoformat(), "close": 113.0},
                ],
            }
        }
    )
    quote = MarketDataQuote(
        ticker="AAA",
        bid=102.0,
        ask=102.2,
        last=102.1,
        mark=102.0,
        quote_time=RUN_TS,
        freshness_seconds=1,
        market_session="regular",
        source="test",
    )

    candidates, reviews = _exit_candidates_from_open_positions(
        ledger=ledger,
        quotes={"AAA": quote},
        run_timestamp=RUN_TS,
    )

    assert candidates == []
    assert reviews[0]["decision"] == "hold"
    assert reviews[0]["trigger"] == "no_exit"
    assert reviews[0]["winner_floor_activated"] is True
    assert reviews[0]["winner_floor_triggered"] is True
    assert reviews[0]["winner_floor_profile"] == "winner_floor_guard_v2_floor2pct"
    assert reviews[0]["winner_floor_activation_return"] == 0.12
    assert reviews[0]["winner_floor_return"] == 0.02
    assert reviews[0]["exit_if_original"] == "hold"
    assert reviews[0]["exit_if_winner_floor"] == {
        "decision": "trim",
        "trigger": "winner_floor_guard",
        "size_pct": 0.5,
    }
    assert reviews[0]["divergence"] is True


def test_phase13_winner_floor_guard_can_materialize_replay_only_exit_candidate() -> None:
    ledger = ShadowPositionLedger.from_positions(
        {
            "AAA": {
                "ticker": "AAA",
                "quantity": 10,
                "entry_date": (RUN_TS - timedelta(days=2)).date().isoformat(),
                "entry_price": 100.0,
                "paper_trade_id": "entry-1",
                "stop_price": 90.0,
                "mark_path": [
                    {"date": (RUN_TS - timedelta(days=2)).isoformat(), "close": 100.0},
                    {"date": (RUN_TS - timedelta(days=1)).isoformat(), "close": 113.0},
                ],
            }
        }
    )
    quote = MarketDataQuote(
        ticker="AAA",
        bid=102.0,
        ask=102.2,
        last=102.1,
        mark=102.0,
        quote_time=RUN_TS,
        freshness_seconds=1,
        market_session="regular",
        source="test",
    )

    candidates, reviews = _exit_candidates_from_open_positions(
        ledger=ledger,
        quotes={"AAA": quote},
        run_timestamp=RUN_TS,
        materialize_winner_floor=True,
    )

    assert reviews[0]["decision"] == "hold"
    assert reviews[0]["winner_floor_triggered"] is True
    assert len(candidates) == 1
    assert candidates[0]["signal_state"] == "EXIT"
    assert candidates[0]["exit_trigger"] == "winner_floor_guard"
    assert candidates[0]["exit_decision"] == "trim"
    assert candidates[0]["exit_size_pct"] == 0.5
    assert candidates[0]["winner_floor_replay_only"] is True
    assert candidates[0]["winner_floor_profile"] == "winner_floor_guard_v2_floor2pct"


def test_phase13_atr_proxy_challenger_emits_divergence_observation_only() -> None:
    # Smooth ascent 100 -> 120 over 21 marks (20 small ~1% intervals) so the proxy
    # range stays low and the giveback clamps to the 6% floor; the current quote then
    # pulls back to 111. Original trailing (10% giveback => stop 108) holds, but the
    # tighter 6% proxy stop (120 * 0.94 = 112.8) would sell -> divergence.
    # Marks are spaced hourly (within ~1 calendar day) so holding stays under the
    # time-stop and the original decision is a genuine hold, not a time-stop trim.
    base = RUN_TS - timedelta(hours=20)
    mark_path = [
        {"date": (base + timedelta(hours=i)).isoformat(), "close": 100.0 + i * (20.0 / 20)}
        for i in range(21)
    ]
    ledger = ShadowPositionLedger.from_positions(
        {
            "AAA": {
                "ticker": "AAA",
                "quantity": 10,
                "entry_date": base.date().isoformat(),
                "entry_price": 100.0,
                "paper_trade_id": "entry-1",
                "stop_price": 90.0,
                "profit_protection_taken": True,
                "mark_path": mark_path,
            }
        }
    )
    quote = MarketDataQuote(
        ticker="AAA",
        bid=111.0,
        ask=111.2,
        last=111.1,
        mark=111.0,
        quote_time=RUN_TS,
        freshness_seconds=1,
        market_session="regular",
        source="test",
    )

    candidates, reviews = _exit_candidates_from_open_positions(
        ledger=ledger,
        quotes={"AAA": quote},
        run_timestamp=RUN_TS,
        atr_proxy_enabled=True,
    )

    evidence = reviews[0]["evidence"]
    # Observation-only: original decision unchanged and no materialized exit candidate.
    assert candidates == []
    assert reviews[0]["decision"] == "hold"
    assert reviews[0]["trigger"] == "no_exit"
    # Challenger evidence is present and disagrees with the original hold.
    assert evidence["atr_proxy_enabled"] is True
    assert evidence["atr_proxy_source_quality"] == "mark_path_proxy"
    assert evidence["atr_proxy_giveback_pct"] == 0.06  # clamped to the floor
    # Proxy stop sits a flat 6% below the observed peak, tighter than the 10%
    # trailing stop the original rule uses, so it fires where the original holds.
    assert evidence["atr_proxy_stop"] == pytest.approx(evidence["peak_price"] * 0.94, abs=1e-6)
    assert evidence["exit_if_atr_proxy"] == "sell"
    assert evidence["atr_proxy_divergence"] is True


def test_phase13_atr_proxy_challenger_can_materialize_replay_only_sell() -> None:
    base = RUN_TS - timedelta(hours=20)
    mark_path = [
        {"date": (base + timedelta(hours=i)).isoformat(), "close": 100.0 + i * (20.0 / 20)}
        for i in range(21)
    ]
    ledger = ShadowPositionLedger.from_positions(
        {
            "AAA": {
                "ticker": "AAA",
                "quantity": 10,
                "entry_date": base.date().isoformat(),
                "entry_price": 100.0,
                "paper_trade_id": "entry-1",
                "stop_price": 90.0,
                "profit_protection_taken": True,
                "mark_path": mark_path,
            }
        }
    )
    quote = MarketDataQuote(
        ticker="AAA",
        bid=111.0,
        ask=111.2,
        last=111.1,
        mark=111.0,
        quote_time=RUN_TS,
        freshness_seconds=1,
        market_session="regular",
        source="test",
    )

    candidates, reviews = _exit_candidates_from_open_positions(
        ledger=ledger,
        quotes={"AAA": quote},
        run_timestamp=RUN_TS,
        atr_proxy_enabled=True,
        materialize_atr_proxy=True,
    )

    assert reviews[0]["decision"] == "hold"
    assert reviews[0]["evidence"]["exit_if_atr_proxy"] == "sell"
    assert len(candidates) == 1
    assert candidates[0]["exit_trigger"] == "atr_proxy_trailing"
    assert candidates[0]["exit_decision"] == "sell"
    assert candidates[0]["exit_size_pct"] == 1.0
    assert candidates[0]["atr_proxy_replay_only"] is True


def test_phase13_atr_proxy_challenger_can_defer_baseline_profit_trim_replay_only() -> None:
    base = RUN_TS - timedelta(hours=20)
    mark_path = [
        {"date": (base + timedelta(hours=i)).isoformat(), "close": 100.0 + i * (13.0 / 20)}
        for i in range(21)
    ]
    ledger = ShadowPositionLedger.from_positions(
        {
            "AAA": {
                "ticker": "AAA",
                "quantity": 10,
                "entry_date": base.date().isoformat(),
                "entry_price": 100.0,
                "paper_trade_id": "entry-1",
                "stop_price": 90.0,
                "mark_path": mark_path,
            }
        }
    )
    quote = MarketDataQuote(
        ticker="AAA",
        bid=113.0,
        ask=113.2,
        last=113.1,
        mark=113.0,
        quote_time=RUN_TS,
        freshness_seconds=1,
        market_session="regular",
        source="test",
    )

    candidates, reviews = _exit_candidates_from_open_positions(
        ledger=ledger,
        quotes={"AAA": quote},
        run_timestamp=RUN_TS,
        atr_proxy_enabled=True,
        materialize_atr_proxy=True,
    )

    assert reviews[0]["decision"] == "trim"
    assert reviews[0]["trigger"] == "profit_protection"
    assert reviews[0]["evidence"]["exit_if_atr_proxy"] == "hold"
    assert candidates == []


def test_phase13_atr_proxy_challenger_abstains_on_insufficient_path() -> None:
    ledger = ShadowPositionLedger.from_positions(
        {
            "AAA": {
                "ticker": "AAA",
                "quantity": 10,
                "entry_date": (RUN_TS - timedelta(days=2)).date().isoformat(),
                "entry_price": 100.0,
                "paper_trade_id": "entry-1",
                "stop_price": 90.0,
                "mark_path": [
                    {"date": (RUN_TS - timedelta(days=2)).isoformat(), "close": 100.0},
                    {"date": (RUN_TS - timedelta(days=1)).isoformat(), "close": 113.0},
                ],
            }
        }
    )
    quote = MarketDataQuote(
        ticker="AAA",
        bid=111.0,
        ask=111.2,
        last=111.1,
        mark=111.0,
        quote_time=RUN_TS,
        freshness_seconds=1,
        market_session="regular",
        source="test",
    )

    _candidates, reviews = _exit_candidates_from_open_positions(
        ledger=ledger,
        quotes={"AAA": quote},
        run_timestamp=RUN_TS,
        atr_proxy_enabled=True,
    )

    evidence = reviews[0]["evidence"]
    # Too few intervals: abstain rather than disguise a fixed-giveback challenger.
    assert evidence["atr_proxy_enabled"] is True
    assert evidence["atr_proxy_source_quality"] == "insufficient"
    assert "exit_if_atr_proxy" not in evidence
    assert "atr_proxy_stop" not in evidence
    assert "atr_proxy_divergence" not in evidence


def test_phase13_snapshot_can_observe_atr_proxy_without_materializing_exit(tmp_path: Path) -> None:
    base = RUN_TS - timedelta(hours=20)
    mark_path = [
        {"date": (base + timedelta(hours=i)).isoformat(), "close": 100.0 + i * (20.0 / 20)}
        for i in range(21)
    ]
    ledger = ShadowPositionLedger.from_positions(
        {
            "AAA": {
                "ticker": "AAA",
                "quantity": 10,
                "entry_date": base.date().isoformat(),
                "entry_price": 100.0,
                "paper_trade_id": "entry-1",
                "stop_price": 90.0,
                "profit_protection_taken": True,
                "mark_path": mark_path,
            }
        }
    )
    save_position_ledger(tmp_path / "shadow_positions.json", ledger)

    result = run_phase13_snapshot(
        candidates=[],
        market_data_client=SequenceMarketDataClient(quote_time=RUN_TS, bid=111.0),
        output_dir=tmp_path,
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(cadence="30m"),
    )

    report = json.loads((tmp_path / "shadow_daily_report.json").read_text(encoding="utf-8"))
    summary = report["atr_proxy_challenger_summary"]
    review = report["exit_engine_open_position_reviews"][0]
    evidence = review["evidence"]

    assert result["completion_verdict"] == "SHADOW_LIVE_READY_FOR_30D_OBSERVATION"
    assert report["atr_proxy_challenger"] == "observe"
    assert report["atr_proxy_observation_only"] is True
    assert summary["enabled"] is True
    assert summary["reviews_with_atr"] == 1
    assert summary["divergence_count"] == 1
    assert evidence["exit_if_atr_proxy"] == "sell"
    assert evidence["atr_proxy_divergence"] is True
    assert review["decision"] == "hold"
    assert report["paper_trades_closed"] == 0
    assert (tmp_path / "shadow_paper_trades.jsonl").read_text(encoding="utf-8") == ""


def test_phase13_pp_conditioned_challenger_emits_divergence_observation_only() -> None:
    # Monotone ascent ending at a new high: original profit_protection trims at +13% with
    # zero return-space giveback, so the conditioned challenger would defer -> divergence.
    # The challenger never adds an exit beyond the original profit_protection trim.
    base = RUN_TS - timedelta(hours=20)
    mark_path = [
        {"date": (base + timedelta(hours=i)).isoformat(), "close": 100.0 + i * (13.0 / 20)}
        for i in range(21)
    ]
    ledger = ShadowPositionLedger.from_positions(
        {
            "AAA": {
                "ticker": "AAA",
                "quantity": 10,
                "entry_date": base.date().isoformat(),
                "entry_price": 100.0,
                "paper_trade_id": "entry-1",
                "stop_price": 90.0,
                "mark_path": mark_path,
            }
        }
    )
    quote = MarketDataQuote(
        ticker="AAA",
        bid=113.0,
        ask=113.2,
        last=113.1,
        mark=113.0,
        quote_time=RUN_TS,
        freshness_seconds=1,
        market_session="regular",
        source="test",
    )

    candidates, reviews = _exit_candidates_from_open_positions(
        ledger=ledger,
        quotes={"AAA": quote},
        run_timestamp=RUN_TS,
        profit_protection_conditioned_enabled=True,
    )

    evidence = reviews[0]["evidence"]
    assert reviews[0]["decision"] == "trim"
    assert reviews[0]["trigger"] == "profit_protection"
    # Only the original profit_protection trim is materialized; the challenger adds nothing.
    assert len(candidates) == 1
    assert evidence["pp_conditioned_enabled"] is True
    assert evidence["pp_conditioned_active"] is True
    assert evidence["pp_conditioned_return_giveback_pct"] == 0.0
    assert evidence["exit_if_pp_conditioned"] == "defer_trim"
    assert evidence["pp_conditioned_divergence"] is True


def test_phase13_pp_conditioned_challenger_can_defer_profit_trim_replay_only() -> None:
    base = RUN_TS - timedelta(hours=20)
    mark_path = [
        {"date": (base + timedelta(hours=i)).isoformat(), "close": 100.0 + i * (13.0 / 20)}
        for i in range(21)
    ]
    ledger = ShadowPositionLedger.from_positions(
        {
            "AAA": {
                "ticker": "AAA",
                "quantity": 10,
                "entry_date": base.date().isoformat(),
                "entry_price": 100.0,
                "paper_trade_id": "entry-1",
                "stop_price": 90.0,
                "mark_path": mark_path,
            }
        }
    )
    quote = MarketDataQuote(
        ticker="AAA",
        bid=113.0,
        ask=113.2,
        last=113.1,
        mark=113.0,
        quote_time=RUN_TS,
        freshness_seconds=1,
        market_session="regular",
        source="test",
    )

    candidates, reviews = _exit_candidates_from_open_positions(
        ledger=ledger,
        quotes={"AAA": quote},
        run_timestamp=RUN_TS,
        profit_protection_conditioned_enabled=True,
        materialize_profit_protection_conditioned=True,
    )

    assert reviews[0]["decision"] == "trim"
    assert reviews[0]["trigger"] == "profit_protection"
    assert reviews[0]["evidence"]["exit_if_pp_conditioned"] == "defer_trim"
    assert candidates == []


def test_phase13_snapshot_can_observe_pp_conditioned_without_materializing_exit(tmp_path: Path) -> None:
    # profit_protection_taken=True so the original holds and nothing materializes; the
    # conditioned challenger is gated inactive (taken) but still emits its evidence shell.
    base = RUN_TS - timedelta(hours=20)
    mark_path = [
        {"date": (base + timedelta(hours=i)).isoformat(), "close": 100.0 + i * (13.0 / 20)}
        for i in range(21)
    ]
    ledger = ShadowPositionLedger.from_positions(
        {
            "AAA": {
                "ticker": "AAA",
                "quantity": 10,
                "entry_date": base.date().isoformat(),
                "entry_price": 100.0,
                "paper_trade_id": "entry-1",
                "stop_price": 90.0,
                "profit_protection_taken": True,
                "mark_path": mark_path,
            }
        }
    )
    save_position_ledger(tmp_path / "shadow_positions.json", ledger)

    result = run_phase13_snapshot(
        candidates=[],
        market_data_client=SequenceMarketDataClient(quote_time=RUN_TS, bid=113.0),
        output_dir=tmp_path,
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(cadence="30m"),
    )

    report = json.loads((tmp_path / "shadow_daily_report.json").read_text(encoding="utf-8"))
    summary = report["pp_conditioned_challenger_summary"]
    review = report["exit_engine_open_position_reviews"][0]
    evidence = review["evidence"]

    assert result["completion_verdict"] == "SHADOW_LIVE_READY_FOR_30D_OBSERVATION"
    assert report["pp_conditioned_challenger"] == "observe"
    assert report["pp_conditioned_observation_only"] is True
    assert summary["enabled"] is True
    assert summary["reviews_with_pp_conditioned"] == 1
    assert evidence["pp_conditioned_enabled"] is True
    assert evidence["pp_conditioned_active"] is False
    assert review["decision"] == "hold"
    assert report["paper_trades_closed"] == 0
    assert (tmp_path / "shadow_paper_trades.jsonl").read_text(encoding="utf-8") == ""


def test_phase13_shadow_live_report_and_audit_include_pp_conditioned_summary(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(main, "_REPO_ROOT", tmp_path)
    runtime_dir = tmp_path / "runtime" / "shadow_live" / "phase13"
    runtime_dir.mkdir(parents=True)
    run_id = "2026-06-21T14:09:09.042005+00:00"
    exit_reviews = [
        {
            "ticker": "CAVA",
            "decision": "trim",
            "trigger": "profit_protection",
            "current_price": 113.0,
            "price_path_points": 28,
            "evidence": {
                "pp_conditioned_enabled": True,
                "pp_conditioned_giveback_pct": 0.03,
                "pp_conditioned_activation_return": 0.12,
                "pp_conditioned_active": True,
                "pp_conditioned_return_giveback_pct": 0.0,
                "exit_if_pp_conditioned": "defer_trim",
                "pp_conditioned_divergence": True,
                "current_price": 113.0,
                "peak_price": 113.0,
            },
        },
        {
            "ticker": "MRVL",
            "decision": "hold",
            "trigger": "no_exit",
            "price_path_points": 4,
            "evidence": {
                "pp_conditioned_enabled": True,
                "pp_conditioned_active": False,
            },
        },
    ]
    (runtime_dir / "shadow_daily_report.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "daily_verdict": "SHADOW_READY",
                "exit_engine_open_position_reviews": exit_reviews,
                "blocker_attribution": {"rows": []},
            }
        ),
        encoding="utf-8",
    )
    (runtime_dir / "shadow_paper_trades.jsonl").write_text("", encoding="utf-8")
    (runtime_dir / "shadow_positions.json").write_text(json.dumps({"open_positions": {}}), encoding="utf-8")
    (runtime_dir / "shadow_run_events.jsonl").write_text("", encoding="utf-8")

    report = main.phase13_shadow_live_report()
    audit = main.phase13_shadow_live_audit()

    assert report["pp_conditioned_challenger_summary"]["reviews_with_pp_conditioned"] == 2
    assert report["pp_conditioned_challenger_summary"]["active_reviews"] == 1
    assert report["pp_conditioned_challenger_summary"]["divergence_count"] == 1
    assert audit["pp_conditioned_challenger_summary"] == report["pp_conditioned_challenger_summary"]


def test_phase13_exit_candidates_can_widen_tight_persisted_hard_stop() -> None:
    ledger = ShadowPositionLedger.from_positions(
        {
            "AAA": {
                "ticker": "AAA",
                "quantity": 10,
                "entry_date": RUN_TS.date().isoformat(),
                "entry_price": 100.0,
                "paper_trade_id": "entry-1",
                "stop_price": 96.0,
            }
        }
    )
    quote = MarketDataQuote(
        ticker="AAA",
        bid=89.9,
        ask=90.1,
        last=90.0,
        mark=90.0,
        quote_time=RUN_TS,
        freshness_seconds=1,
        market_session="regular",
        source="test",
    )

    default_candidates, default_reviews = _exit_candidates_from_open_positions(
        ledger=ledger,
        quotes={"AAA": quote},
        run_timestamp=RUN_TS,
    )
    widened_candidates, widened_reviews = _exit_candidates_from_open_positions(
        ledger=ledger,
        quotes={"AAA": quote},
        run_timestamp=RUN_TS,
        hard_stop_min_distance_pct=0.12,
    )

    assert default_candidates[0]["exit_trigger"] == "hard_stop"
    assert default_reviews[0]["trigger"] == "hard_stop"
    assert widened_candidates == []
    assert widened_reviews[0]["trigger"] == "no_exit"
    assert widened_reviews[0]["evidence"]["initial_stop"] == 88.0


def test_phase13_exit_candidates_time_stop_can_be_overridden() -> None:
    ledger = ShadowPositionLedger.from_positions(
        {
            "BBB": {
                "ticker": "BBB",
                "quantity": 10,
                "entry_date": (RUN_TS - timedelta(days=22)).date().isoformat(),
                "entry_price": 100.0,
                "paper_trade_id": "entry-2",
            }
        }
    )
    quote = MarketDataQuote(
        ticker="BBB",
        bid=102.0,
        ask=102.2,
        last=102.1,
        mark=102.0,
        quote_time=RUN_TS,
        freshness_seconds=1,
        market_session="regular",
        source="test",
    )

    default_candidates, default_reviews = _exit_candidates_from_open_positions(
        ledger=ledger,
        quotes={"BBB": quote},
        run_timestamp=RUN_TS,
    )
    time_extended_candidates, time_extended_reviews = _exit_candidates_from_open_positions(
        ledger=ledger,
        quotes={"BBB": quote},
        run_timestamp=RUN_TS,
        time_stop_days=30,
    )

    assert default_candidates[0]["exit_trigger"] == "time_stop"
    assert default_reviews[0]["trigger"] == "time_stop"
    assert time_extended_candidates == []
    assert time_extended_reviews[0]["trigger"] == "no_exit"


def test_phase13_mark_path_update_persists_post_trim_trailing_stop() -> None:
    ledger = ShadowPositionLedger.from_positions(
        {
            "AAA": {
                "ticker": "AAA",
                "quantity": 5,
                "entry_date": (RUN_TS - timedelta(days=2)).date().isoformat(),
                "entry_price": 100.0,
                "paper_trade_id": "entry-3",
                "stop_price": 100.0,
                "profit_protection_taken": True,
                "mark_path": [
                    {
                        "date": (RUN_TS - timedelta(days=1)).isoformat(),
                        "close": 120.0,
                        "source": "live_mark",
                    }
                ],
            }
        }
    )
    quote = MarketDataQuote(
        ticker="AAA",
        bid=114.9,
        ask=115.1,
        last=115.0,
        mark=115.0,
        quote_time=RUN_TS,
        freshness_seconds=1,
        market_session="regular",
        source="test",
    )

    _update_open_position_mark_paths(
        ledger=ledger,
        quotes={"AAA": quote},
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(),
    )

    position = ledger.open_positions["AAA"]
    assert position["peak_price"] == 120.0
    assert position["hard_stop_price"] == 100.0
    assert position["effective_stop_price"] == 108.0
    assert position["stop_price"] == 108.0
    assert position["stop_price_source"] == "exit_engine_effective_stop"


def test_phase13e_quote_refresh_updates_cache_without_running_decision_snapshot(tmp_path: Path) -> None:
    client = SafeMarketDataClient()

    result = refresh_phase13_quote_cache(
        tickers=["AAA", "BBB"],
        market_data_client=client,
        output_dir=tmp_path,
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(),
    )

    assert client.calls == [["AAA", "BBB"]]
    assert result["quote_refresh_interval"] == 60
    assert result["decision_refresh_interval"] == 1800
    assert result["quote_count"] == 2
    assert (tmp_path / "shadow_quote_cache.json").exists()
    assert not (tmp_path / "shadow_signal_ledger.jsonl").exists()
    cache = json.loads((tmp_path / "shadow_quote_cache.json").read_text())
    assert cache["last_quote_update"] == RUN_TS.isoformat()
    assert sorted(cache["quotes"]) == ["AAA", "BBB"]


def test_phase13e_decision_snapshot_uses_freshest_cached_quote(tmp_path: Path) -> None:
    refresh_phase13_quote_cache(
        tickers=["AAA"],
        market_data_client=SequenceMarketDataClient(
            quote_time=datetime(2026, 6, 10, 14, 36, tzinfo=timezone.utc),
            bid=110.0,
        ),
        output_dir=tmp_path,
        run_timestamp=datetime(2026, 6, 10, 14, 36, tzinfo=timezone.utc),
        config=ShadowLiveConfig(),
    )
    stale_client = SequenceMarketDataClient(
        quote_time=datetime(2026, 6, 10, 14, 30, tzinfo=timezone.utc),
        bid=100.0,
    )

    result = run_phase13_snapshot(
        candidates=[{"ticker": "AAA", "rank": 1, "signal_state": "ACTIONABLE_SMALL_TRADE"}],
        market_data_client=stale_client,
        output_dir=tmp_path,
        run_timestamp=datetime(2026, 6, 10, 14, 45, tzinfo=timezone.utc),
        config=ShadowLiveConfig(),
    )

    rows = [json.loads(line) for line in (tmp_path / "shadow_signal_ledger.jsonl").read_text().splitlines()]
    assert rows[0]["bid"] == 110.0
    assert rows[0]["last_quote_update"] == "2026-06-10T14:36:00+00:00"
    assert rows[0]["decision_timestamp"] == "2026-06-10T14:45:00+00:00"
    assert rows[0]["quote_age_seconds"] == 540.0
    assert result["daily_report"]["decision_refresh_interval"] == 1800
    assert result["daily_report"]["quote_refresh_interval"] == 60


def test_phase13_runner_blocks_extended_watch_only_from_paper_trade(tmp_path: Path) -> None:
    result = run_phase13_snapshot(
        candidates=[
            {
                "ticker": "CRDO",
                "rank": 1,
                "signal_state": "ACTIONABLE_SMALL_TRADE",
                "protocol_name": "risky_bucket_followthrough_protocol",
                "universe_tier": "EXTENDED",
                "top3_eligible": False,
                "actionable_eligible": False,
                "paper_trade_eligible": False,
                "watch_only": True,
            }
        ],
        market_data_client=SafeMarketDataClient(),
        output_dir=tmp_path,
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(cadence="15m"),
    )

    assert result["daily_report"]["paper_trades_opened"] == 0
    assert result["daily_report"]["core_candidates"] == 0
    assert result["daily_report"]["extended_candidates"] == 1
    rows = [json.loads(line) for line in (tmp_path / "shadow_signal_ledger.jsonl").read_text().splitlines()]
    assert rows[0]["blocked_reason"] == "extended_watch_only"
    assert rows[0]["universe_tier"] == "EXTENDED"
    assert rows[0]["paper_trade_eligible"] is False


def test_jsonl_ledger_files_are_appendable_without_runtime_fixture(tmp_path: Path) -> None:
    path = tmp_path / "shadow_signal_ledger.jsonl"

    append_jsonl(path, [{"id": "a"}, {"id": "b"}])
    append_jsonl(path, [{"id": "c"}])

    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert rows == [{"id": "a"}, {"id": "b"}, {"id": "c"}]


def test_csv_ledger_migrates_old_header_before_appending_new_rank_fields(tmp_path: Path) -> None:
    path = tmp_path / "shadow_paper_trades.csv"
    path.write_text("paper_trade_id,ticker\nold,AAA\n", encoding="utf-8")

    append_csv(
        path,
        [{"paper_trade_id": "new", "ticker": "BBB", "rank_bucket": "RANK1"}],
        fieldnames=["paper_trade_id", "ticker", "rank_bucket"],
    )

    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "paper_trade_id,ticker,rank_bucket"
    assert lines[1] == "old,AAA,"
    assert lines[2] == "new,BBB,RANK1"


def test_shadow_position_ledger_persists_daily_open_and_judgment_keys(tmp_path: Path) -> None:
    result = run_phase13_snapshot(
        candidates=[{"ticker": "AAA", "rank": 1, "signal_state": "ACTIONABLE_SMALL_TRADE"}],
        market_data_client=SafeMarketDataClient(),
        output_dir=tmp_path,
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(cadence="3m", timestamp_bucket_minutes=3, trade_judgment_bucket_minutes=15),
    )

    ledger = load_position_ledger(tmp_path / "shadow_positions.json")
    assert ("2026-06-10", "AAA") in ledger.opened_dates
    assert ("2026-06-10", "2026-06-10T14:30:00+00:00", "risky_bucket_followthrough_protocol", "BUY") in ledger.judgment_keys
    assert result["daily_report"]["shadow_positions"]["AAA"]["ticker"] == "AAA"
    assert result["daily_report"]["orders_since_yesterday"][0]["ticker"] == "AAA"
    assert result["daily_report"]["orders_since_yesterday"][0]["side"] == "BUY"
    assert result["daily_report"]["observation_cadence_minutes"] == 3
    assert result["daily_report"]["trade_judgment_cadence_minutes"] == 15

    round_trip_path = tmp_path / "round_trip_positions.json"
    save_position_ledger(round_trip_path, ledger)
    reloaded = load_position_ledger(round_trip_path)
    assert ledger.opened_dates == reloaded.opened_dates
    assert ledger.closed_dates == reloaded.closed_dates
    assert ledger.judgment_keys == reloaded.judgment_keys


def test_shadow_sell_exit_is_idempotent_within_timestamp_bucket() -> None:
    ledger = ShadowPositionLedger.from_positions(
        {
            "AAA": {
                "ticker": "AAA",
                "quantity": 10,
                "entry_date": "2026-06-09",
                "entry_price": 100.0,
                "paper_trade_id": "entry-1",
                "position_cap_pct": 0.15,
                "paper_account_notional": 10_000.0,
                "target_notional": 1_000.0,
            }
        },
        trade_keys={
            (
                "2026-06-10",
                "2026-06-10T14:30:00+00:00",
                "AAA",
                "exit_engine",
                "SELL",
                "exit",
            )
        },
    )

    result = simulate_shadow_run(
        [
            {
                "ticker": "AAA",
                "rank": 1,
                "signal_state": "EXIT",
                "protocol_name": "exit_engine",
                "execution_tier": "exit",
                "exit_decision": "trim",
                "exit_trigger": "profit_protection",
                "exit_reason": "Position is up; main trim.",
                "exit_size_pct": 0.5,
            }
        ],
        {
            "AAA": MarketDataQuote(
                ticker="AAA",
                bid=112.0,
                ask=112.2,
                last=112.1,
                mark=112.1,
                quote_time=RUN_TS,
                freshness_seconds=2,
                market_session="regular",
                source="test_fake",
            )
        },
        run_timestamp=RUN_TS,
        ledger=ledger,
        config=ShadowLiveConfig(cadence="15m"),
    )

    assert result.paper_trades == []
    assert result.signal_rows[0]["blocked_reason"] == "duplicate_exit_decision_bucket"
    assert ledger.open_positions["AAA"]["quantity"] == 10


def test_phase13_runner_30m_cadence_uses_30m_observation_and_judgment_buckets(tmp_path: Path) -> None:
    result = run_phase13_snapshot(
        candidates=[{"ticker": "AAA", "rank": 1, "signal_state": "ACTIONABLE_SMALL_TRADE"}],
        market_data_client=SafeMarketDataClient(),
        output_dir=tmp_path,
        run_timestamp=datetime(2026, 6, 10, 14, 45, tzinfo=timezone.utc),
        config=ShadowLiveConfig(cadence="30m"),
    )

    rows = [json.loads(line) for line in (tmp_path / "shadow_signal_ledger.jsonl").read_text().splitlines()]
    assert rows[0]["timestamp_bucket"] == "2026-06-10T14:30:00+00:00"
    assert rows[0]["trade_judgment_bucket"] == "2026-06-10T14:30:00+00:00"
    assert result["daily_report"]["observation_cadence_minutes"] == 30
    assert result["daily_report"]["trade_judgment_cadence_minutes"] == 30


# ---------------------------------------------------------------------------
# Phase 13F: session_phase stamping and after_hours_stale_quote labelling
# ---------------------------------------------------------------------------


def _make_quote(freshness_seconds: float | None, market_session: str = "regular", ticker: str = "AAA") -> MarketDataQuote:
    """Helper: build a MarketDataQuote with explicit freshness."""
    return MarketDataQuote(
        ticker=ticker,
        bid=100.0,
        ask=101.0,
        last=100.5,
        mark=100.6,
        quote_time=RUN_TS,
        freshness_seconds=freshness_seconds,
        market_session=market_session,
        source="test_fake",
    )


def test_phase13f_after_hours_stale_quote_blocked_with_session_phase() -> None:
    """Test A: stale quote during after-hours → session_phase=SESSION_CLOSED,
    blocked_reason=after_hours_stale_quote, no trade created."""
    after_hours_ts = datetime(2026, 6, 10, 21, 30, tzinfo=timezone.utc)  # 17:30 ET
    candidate = {"ticker": "AAA", "rank": 1, "signal_state": "ACTIONABLE_SMALL_TRADE"}
    quote = _make_quote(freshness_seconds=150, market_session="regular")  # stale (> 120s default)

    result = simulate_shadow_run(
        [candidate],
        {"AAA": quote},
        run_timestamp=after_hours_ts,
        ledger=ShadowPositionLedger.empty(),
    )

    row = result.signal_rows[0]
    assert row["session_phase"] == "SESSION_CLOSED"
    assert row["blocked_reason"] == "after_hours_stale_quote"
    assert row["paper_trade_created"] is False
    assert result.paper_trades == []


def test_phase13f_after_hours_none_freshness_also_maps_to_after_hours_stale_quote() -> None:
    """None freshness after-hours is stale and labeled after_hours_stale_quote."""
    after_hours_ts = datetime(2026, 6, 10, 21, 30, tzinfo=timezone.utc)  # 17:30 ET
    candidate = {"ticker": "AAA", "rank": 1, "signal_state": "ACTIONABLE_SMALL_TRADE"}
    quote = _make_quote(freshness_seconds=None, market_session="regular")

    result = simulate_shadow_run(
        [candidate],
        {"AAA": quote},
        run_timestamp=after_hours_ts,
        ledger=ShadowPositionLedger.empty(),
    )

    row = result.signal_rows[0]
    assert row["blocked_reason"] == "after_hours_stale_quote"
    assert row["paper_trade_created"] is False
    assert row["session_phase"] == "SESSION_CLOSED"


def test_phase13f_regular_hours_stale_quote_keeps_stale_quote_label() -> None:
    """Test B: stale quote during regular hours → session_phase=REGULAR_HOURS,
    blocked_reason=stale_quote (unchanged), no trade created."""
    candidate = {"ticker": "AAA", "rank": 1, "signal_state": "ACTIONABLE_SMALL_TRADE"}
    quote = _make_quote(freshness_seconds=150, market_session="regular")  # stale (> 120s default)

    result = simulate_shadow_run(
        [candidate],
        {"AAA": quote},
        run_timestamp=RUN_TS,  # 10:35 ET — regular hours
        ledger=ShadowPositionLedger.empty(),
    )

    row = result.signal_rows[0]
    assert row["session_phase"] == "REGULAR_HOURS"
    assert row["blocked_reason"] == "stale_quote"
    assert row["paper_trade_created"] is False
    assert result.paper_trades == []


def test_phase13f_regular_hours_fresh_quote_stamps_session_phase_and_creates_trade() -> None:
    """Test C: fresh quote during regular hours → session_phase=REGULAR_HOURS,
    trade IS created."""
    candidate = {"ticker": "AAA", "rank": 1, "signal_state": "ACTIONABLE_SMALL_TRADE"}
    quote = _make_quote(freshness_seconds=3, market_session="regular")  # fresh

    result = simulate_shadow_run(
        [candidate],
        {"AAA": quote},
        run_timestamp=RUN_TS,  # 10:35 ET — regular hours
        ledger=ShadowPositionLedger.empty(),
    )

    row = result.signal_rows[0]
    assert row["session_phase"] == "REGULAR_HOURS"
    assert row["market_session"] == "regular"
    assert row["blocked_reason"] is None
    assert row["paper_trade_created"] is True
    assert len(result.paper_trades) == 1


# ---------------------------------------------------------------------------
# Phase 13F: daily report excludes after-hours stale blocks from failure stats
# ---------------------------------------------------------------------------


def test_phase13f_daily_report_excludes_after_hours_blocks_from_failure_stats() -> None:
    """After-hours stale quote should NOT count as a trading failure in the daily report."""
    after_hours_ts = datetime(2026, 6, 10, 21, 30, tzinfo=timezone.utc)  # 17:30 ET
    candidate = {"ticker": "AAA", "rank": 1, "signal_state": "ACTIONABLE_SMALL_TRADE"}
    quote = _make_quote(freshness_seconds=150, market_session="regular")

    result = simulate_shadow_run(
        [candidate],
        {"AAA": quote},
        run_timestamp=after_hours_ts,
        ledger=ShadowPositionLedger.empty(),
    )

    report = result.daily_report
    assert report["session_phase"] == "SESSION_CLOSED"
    assert report["after_hours_stale_quote_count"] == 1
    assert report["blocked_stale_quote_count"] == 0
    assert "after_hours_stale_quote" not in report["blocked_reasons"]
    assert report["missed_opportunity_rate"] == 0.0
    assert report["missed_signal_count"] == 0
    assert report["quote_freshness_audit"]["after_hours_stale_quote_count"] == 1
    assert report["quote_freshness_audit"]["session_phase_aware"] is True


def test_phase13f_daily_report_counts_regular_hours_stale_as_failure() -> None:
    """Regular-hours stale quote SHOULD count as a trading failure in the daily report."""
    candidate = {"ticker": "AAA", "rank": 1, "signal_state": "ACTIONABLE_SMALL_TRADE"}
    quote = _make_quote(freshness_seconds=150, market_session="regular")  # stale

    result = simulate_shadow_run(
        [candidate],
        {"AAA": quote},
        run_timestamp=RUN_TS,  # 10:35 ET — regular hours
        ledger=ShadowPositionLedger.empty(),
    )

    report = result.daily_report
    assert report["session_phase"] == "REGULAR_HOURS"
    assert report["blocked_stale_quote_count"] == 1
    assert report["after_hours_stale_quote_count"] == 0
    assert "stale_quote" in report["blocked_reasons"]
    assert report["missed_signal_count"] == 1
    assert report["missed_opportunity_rate"] > 0


def test_phase13f_after_hours_blocks_all_execution_even_with_fresh_regular_quote() -> None:
    """After-hours observations are allowed, but BUY/SELL execution is not."""
    after_hours_ts = datetime(2026, 6, 10, 21, 30, tzinfo=timezone.utc)  # 17:30 ET
    candidates = [
        {"ticker": "AAA", "rank": 1, "signal_state": "ACTIONABLE_SMALL_TRADE"},
        {"ticker": "BBB", "rank": 2, "signal_state": "ACTIONABLE_SMALL_TRADE"},
    ]
    quotes = {
        "AAA": _make_quote(freshness_seconds=3, ticker="AAA"),    # fresh but outside execution hours
        "BBB": _make_quote(freshness_seconds=150, ticker="BBB"),  # stale after-hours
    }

    result = simulate_shadow_run(
        candidates,
        quotes,
        run_timestamp=after_hours_ts,
        ledger=ShadowPositionLedger.empty(),
    )

    report = result.daily_report
    assert report["daily_verdict"] == "SHADOW_BLOCKED"
    assert report["blocked_reasons"]["outside_regular_trading_hours"] == 1
    assert report["after_hours_stale_quote_count"] == 1
    assert result.paper_trades == []


# ---------------------------------------------------------------------------
# _apply_open_price_entry_filter / _best_mark tests
# ---------------------------------------------------------------------------

def test_orb_filter_passes_when_mark_above_open() -> None:
    from scripts.phase13_schwab_shadow_live import _apply_open_price_entry_filter
    from mypeice.agents.investment.shadow_live.schwab_market_data import MarketDataQuote

    quote = MarketDataQuote(
        ticker="AAA", bid=101.0, ask=101.2, last=101.0, mark=101.1,
        open_price=100.0, quote_time=RUN_TS, freshness_seconds=1,
        market_session="regular", source="test",
    )
    candidates = [{"ticker": "AAA", "initial_probe_eligible": True, "signal_state": "ACTIONABLE_SMALL_TRADE"}]
    result = _apply_open_price_entry_filter(candidates, quotes={"AAA": quote})
    assert result[0]["initial_probe_eligible"] is True
    assert result[0].get("mapping_block_reason") is None


def test_orb_filter_blocks_when_mark_at_or_below_open() -> None:
    from scripts.phase13_schwab_shadow_live import _apply_open_price_entry_filter
    from mypeice.agents.investment.shadow_live.schwab_market_data import MarketDataQuote

    quote = MarketDataQuote(
        ticker="BBB", bid=99.8, ask=100.0, last=99.9, mark=99.9,
        open_price=100.0, quote_time=RUN_TS, freshness_seconds=1,
        market_session="regular", source="test",
    )
    candidates = [{"ticker": "BBB", "initial_probe_eligible": True, "signal_state": "ACTIONABLE_SMALL_TRADE"}]
    result = _apply_open_price_entry_filter(candidates, quotes={"BBB": quote})
    assert result[0]["initial_probe_eligible"] is False
    assert result[0]["mapping_block_reason"] == "orb_below_open_price"


def test_orb_filter_green_bar_rank2_no_chase_bypass() -> None:
    from scripts.phase13_schwab_shadow_live import _apply_open_price_entry_filter
    from mypeice.agents.investment.shadow_live.schwab_market_data import MarketDataQuote

    quote = MarketDataQuote(
        ticker="GRN", bid=99.8, ask=100.0, last=99.9, mark=99.9,
        open_price=100.0, quote_time=RUN_TS, freshness_seconds=1,
        market_session="regular", source="test",
    )
    candidates = [{
        "ticker": "GRN",
        "rank": 2,
        "initial_probe_eligible": True,
        "signal_state": "ACTIONABLE_SMALL_TRADE",
        "setup_quality_components": {"chasing_penalty_bucket": "none"},
    }]
    histories = {"GRN": [{"datetime": RUN_TS.isoformat(), "open": 99.2, "close": 99.9}]}

    result = _apply_open_price_entry_filter(
        candidates,
        quotes={"GRN": quote},
        mode="green_bar_rank2_no_chase_bypass",
        run_timestamp=RUN_TS + timedelta(minutes=5),
        histories=histories,
    )

    assert result[0]["initial_probe_eligible"] is True
    assert result[0]["open_price_entry_filter_signal"] == "green_bar_rank2_no_chase_bypass"
    assert result[0].get("mapping_block_reason") is None


def test_orb_filter_green_bar_bypass_rejects_chasing_penalty() -> None:
    from scripts.phase13_schwab_shadow_live import _apply_open_price_entry_filter
    from mypeice.agents.investment.shadow_live.schwab_market_data import MarketDataQuote

    quote = MarketDataQuote(
        ticker="CHS", bid=99.8, ask=100.0, last=99.9, mark=99.9,
        open_price=100.0, quote_time=RUN_TS, freshness_seconds=1,
        market_session="regular", source="test",
    )
    candidates = [{
        "ticker": "CHS",
        "rank": 2,
        "initial_probe_eligible": True,
        "signal_state": "ACTIONABLE_SMALL_TRADE",
        "setup_quality_components": {"chasing_penalty_bucket": "extended_do_not_chase"},
    }]
    histories = {"CHS": [{"datetime": RUN_TS.isoformat(), "open": 99.2, "close": 99.9}]}

    result = _apply_open_price_entry_filter(
        candidates,
        quotes={"CHS": quote},
        mode="green_bar_rank2_no_chase_bypass",
        run_timestamp=RUN_TS + timedelta(minutes=5),
        histories=histories,
    )

    assert result[0]["initial_probe_eligible"] is False
    assert result[0]["mapping_block_reason"] == "orb_below_open_price"


def test_orb_filter_uses_bid_ask_midpoint_when_mark_and_last_absent() -> None:
    from scripts.phase13_schwab_shadow_live import _apply_open_price_entry_filter
    from mypeice.agents.investment.shadow_live.schwab_market_data import MarketDataQuote

    # bid/ask mid = 101.1, open = 100.0 → should pass through
    quote = MarketDataQuote(
        ticker="CCC", bid=101.0, ask=101.2, last=None, mark=None,
        open_price=100.0, quote_time=RUN_TS, freshness_seconds=1,
        market_session="regular", source="test",
    )
    candidates = [{"ticker": "CCC", "initial_probe_eligible": True, "signal_state": "ACTIONABLE_SMALL_TRADE"}]
    result = _apply_open_price_entry_filter(candidates, quotes={"CCC": quote})
    assert result[0]["initial_probe_eligible"] is True
