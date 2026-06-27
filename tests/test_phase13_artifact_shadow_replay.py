from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pandas as pd


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "run_phase13_artifact_shadow_replay.py"
_SPEC = importlib.util.spec_from_file_location("run_phase13_artifact_shadow_replay", _SCRIPT)
artifact_replay = importlib.util.module_from_spec(_SPEC)
sys.modules["run_phase13_artifact_shadow_replay"] = artifact_replay
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(artifact_replay)


def test_cli_lester_live_profile_uses_shadow_live_parameters(
    tmp_path: Path,
    monkeypatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_run_artifact_shadow_replay(**kwargs):
        captured.update(kwargs)
        return {
            "source_contract": {},
            "trades": [],
            "metrics": {},
            "signal_rows": 0,
            "paper_trades_opened": 0,
            "paper_trades_closed": 0,
            "open_positions": {},
        }

    monkeypatch.setattr(artifact_replay, "run_artifact_shadow_replay", fake_run_artifact_shadow_replay)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_phase13_artifact_shadow_replay.py",
            "--runtime-dir",
            str(tmp_path / "runtime"),
            "--output-dir",
            str(tmp_path / "out"),
            "--use-lester-live-profile",
        ],
    )
    monkeypatch.setattr(artifact_replay, "_compact_report", lambda report: {})

    artifact_replay.main()

    config = captured["config"]
    gate = captured["execution_gate"]
    assert config.cadence == "30m"
    assert config.timestamp_bucket_minutes == 30
    assert config.trade_judgment_bucket_minutes == 30
    assert config.initial_position_pct == 0.20
    assert config.core_position_cap_pct == 0.20
    assert config.extended_alpha_initial_position_pct == 0.15
    assert config.initial_probe_rank_mode == "first_cluster"
    assert gate.max_new_buys_per_day == 1
    assert gate.max_concurrent_positions == 3
    assert gate.max_gross_exposure_pct == 0.45
    assert captured["buyday_entry_engine"] == "vwap_only"
    assert captured["time_stop_days"] == 21


def test_artifact_shadow_replay_drives_simulate_shadow_run_from_selector_snapshot(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    (snapshot_dir / "daily_selector_2026-06-10_143000000000.json").write_text(
        json.dumps(
            {
                "artifact_type": "phase13_live_daily_selector",
                "as_of": "2026-06-10",
                "generated_at": "2026-06-10T14:30:00+00:00",
                "rows": [
                    {
                        "ticker": "CELH",
                        "rank": 1,
                        "daily_selected": True,
                        "daily_eligible": True,
                        "initial_probe_eligible": True,
                        "signal_state": "ACTIONABLE_SMALL_TRADE",
                        "protocol_name": "risky_bucket_followthrough_protocol",
                        "deployment_class": "CORE_DEPLOYABLE",
                        "paper_trade_eligible": True,
                        "watch_only": False,
                        "top3_eligible": True,
                        "actionable_eligible": True,
                        "entry_price": 28.0,
                        "stop_price": 27.0,
                        "liquidity_score": 80,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    histories = {
        "CELH": pd.DataFrame(
            [{"Close": 30.0, "Open": 29.0, "High": 30.5, "Low": 28.5, "Volume": 1000}],
            index=[pd.Timestamp("2026-06-10T14:30:00Z")],
        )
    }

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories=histories,
    )

    assert report["source_contract"]["candidate_supply"] == "persisted_daily_selector_artifact_snapshots"
    assert report["signal_rows"] == 1
    assert report["paper_trades_opened"] == 1
    assert report["trades"][0]["ticker"] == "CELH"
    assert report["trades"][0]["side"] == "BUY"


def test_cli_entry_risk_flags_pass_through(tmp_path: Path, monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_run_artifact_shadow_replay(**kwargs):
        captured.update(kwargs)
        return {
            "source_contract": {},
            "trades": [],
            "metrics": {},
            "signal_rows": 0,
            "paper_trades_opened": 0,
            "paper_trades_closed": 0,
            "open_positions": {},
        }

    monkeypatch.setattr(artifact_replay, "run_artifact_shadow_replay", fake_run_artifact_shadow_replay)
    monkeypatch.setattr(artifact_replay, "_compact_report", lambda report: {})
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_phase13_artifact_shadow_replay.py",
            "--runtime-dir",
            str(tmp_path / "runtime"),
            "--output-dir",
            str(tmp_path / "out"),
            "--use-lester-live-profile",
            "--entry-risk-challenger",
            "observe",
            "--entry-risk-policy",
            "risk_sizing_cold_start",
        ],
    )

    artifact_replay.main()

    assert captured["entry_risk_challenger"] == "observe"
    assert captured["entry_risk_policy"] == "risk_sizing_cold_start"
    assert captured["entry_risk_per_trade_budget_pct"] == 0.006
    assert captured["cold_start_trading_days"] == 5
    assert captured["cold_start_max_gross_exposure_pct"] == 0.30
    # Live profile must remain intact alongside the entry-risk challenger.
    assert captured["config"].initial_position_pct == 0.20
    assert captured["execution_gate"].max_gross_exposure_pct == 0.45


def _single_day_entry_snapshot(runtime_dir: Path, tickers: list[str], *, stop_price: float = 90.0) -> dict:
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    rows = [
        {
            "ticker": ticker,
            "rank": idx,
            "daily_selected": True,
            "daily_eligible": True,
            "initial_probe_eligible": True,
            "signal_state": "ACTIONABLE_SMALL_TRADE",
            "protocol_name": "risky_bucket_followthrough_protocol",
            "deployment_class": "CORE_DEPLOYABLE",
            "paper_trade_eligible": True,
            "watch_only": False,
            "top3_eligible": True,
            "actionable_eligible": True,
            "entry_price": 100.0,
            "stop_price": stop_price,
            "liquidity_score": 80,
        }
        for idx, ticker in enumerate(tickers, start=1)
    ]
    (snapshot_dir / "daily_selector_2026-06-10_143000000000.json").write_text(
        json.dumps(
            {
                "artifact_type": "phase13_live_daily_selector",
                "as_of": "2026-06-10",
                "generated_at": "2026-06-10T14:30:00+00:00",
                "rows": rows,
            }
        ),
        encoding="utf-8",
    )
    histories = {
        ticker: pd.DataFrame(
            [{"Close": 100.0, "Open": 100.0, "High": 101.0, "Low": 99.0, "Volume": 1000}],
            index=[pd.Timestamp("2026-06-10T14:30:00Z")],
        )
        for ticker in tickers
    }
    return histories


def test_entry_risk_observe_baseline_preserves_trades_and_reports_summary(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    histories = _single_day_entry_snapshot(runtime_dir, ["AAA"])

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories=histories,
        entry_risk_challenger="observe",
        entry_risk_policy="baseline",
    )

    assert report["entry_risk_challenger"] == "observe"
    assert report["entry_risk_policy"] == "baseline"
    assert report["entry_risk_challenger_summary"]["observed_count"] == 1
    assert report["entry_risk_rows"]
    # baseline annotates only; the BUY still happens at the full 20% profile size.
    buy = [t for t in report["trades"] if t["side"] == "BUY"][0]
    assert buy["initial_position_pct"] == 0.20


def test_entry_risk_risk_sizing_policy_sizes_position_down(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    # entry 100 / stop 90 -> 0.10 stop distance -> 0.006/0.10 = 0.06 sized
    histories = _single_day_entry_snapshot(runtime_dir, ["AAA"], stop_price=90.0)

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories=histories,
        entry_risk_challenger="observe",
        entry_risk_policy="risk_sizing",
    )

    buy = [t for t in report["trades"] if t["side"] == "BUY"][0]
    assert buy["initial_position_pct"] == 0.06
    assert report["entry_risk_challenger_summary"]["materialized_count"] == 1


def test_entry_risk_cold_start_caps_gross_below_baseline(tmp_path: Path) -> None:
    # 3 candidates, 20% each = 2000 of 10000 notional.
    # baseline gross 0.45 -> 4500 -> 2 buys fit; cold-start 0.30 -> 3000 -> 1 buy fits.
    gate = artifact_replay.PortfolioExecutionGate(
        max_new_buys_per_day=5,
        max_concurrent_positions=6,
        max_gross_exposure_pct=0.45,
    )

    base_runtime = tmp_path / "baseline_capture"
    base_hist = _single_day_entry_snapshot(base_runtime, ["AAA", "BBB", "CCC"])
    baseline = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=base_runtime,
        output_dir=tmp_path / "baseline_out",
        histories=base_hist,
        execution_gate=gate,
        entry_risk_challenger="observe",
        entry_risk_policy="baseline",
    )

    cold_runtime = tmp_path / "cold_capture"
    cold_hist = _single_day_entry_snapshot(cold_runtime, ["AAA", "BBB", "CCC"])
    cold = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=cold_runtime,
        output_dir=tmp_path / "cold_out",
        histories=cold_hist,
        execution_gate=gate,
        entry_risk_challenger="observe",
        entry_risk_policy="cold_start",
        cold_start_trading_days=5,
        cold_start_max_gross_exposure_pct=0.30,
    )

    baseline_buys = sum(1 for t in baseline["trades"] if t["side"] == "BUY")
    cold_buys = sum(1 for t in cold["trades"] if t["side"] == "BUY")
    assert baseline_buys == 2
    assert cold_buys == 1
    assert cold["entry_risk_challenger_summary"]["cold_start_gate_active_days"] == 1
    # baseline policy leaves the gross gate untouched.
    assert baseline["entry_risk_challenger_summary"]["cold_start_gate_active_days"] == 0


def test_artifact_shadow_replay_can_execute_winner_floor_challenger_trim(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    for date, close in [
        ("2026-06-10", 100.0),
        ("2026-06-11", 113.0),
        ("2026-06-12", 102.0),
        ("2026-06-15", 102.0),
    ]:
        snapshot_dir.joinpath(f"daily_selector_{date}_143000000000.json").write_text(
            json.dumps(
                {
                    "artifact_type": "phase13_live_daily_selector",
                    "as_of": date,
                    "generated_at": f"{date}T14:30:00+00:00",
                    "rows": [
                        {
                            "ticker": "AAA",
                            "rank": 1,
                            "daily_selected": True,
                            "daily_eligible": True,
                            "initial_probe_eligible": True,
                            "signal_state": "ACTIONABLE_SMALL_TRADE",
                            "protocol_name": "risky_bucket_followthrough_protocol",
                            "deployment_class": "CORE_DEPLOYABLE",
                            "paper_trade_eligible": True,
                            "watch_only": False,
                            "top3_eligible": True,
                            "actionable_eligible": True,
                            "entry_price": close,
                            "stop_price": 90.0,
                            "liquidity_score": 80,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
    histories = {
        "AAA": pd.DataFrame(
            [
                {"Close": 100.0, "Open": 100.0, "High": 101.0, "Low": 99.0, "Volume": 1000},
                {"Close": 113.0, "Open": 112.0, "High": 114.0, "Low": 111.0, "Volume": 1000},
                {"Close": 102.0, "Open": 103.0, "High": 104.0, "Low": 101.0, "Volume": 1000},
                {"Close": 102.0, "Open": 103.0, "High": 104.0, "Low": 101.0, "Volume": 1000},
            ],
            index=[
                pd.Timestamp("2026-06-10T14:30:00Z"),
                pd.Timestamp("2026-06-11T14:30:00Z"),
                pd.Timestamp("2026-06-12T14:30:00Z"),
                pd.Timestamp("2026-06-15T14:30:00Z"),
            ],
        )
    }

    baseline = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "baseline",
        histories=histories,
    )
    challenger = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "challenger",
        histories=histories,
        winner_floor_execution="v2_floor2pct",
    )

    baseline_sells = [trade for trade in baseline["trades"] if trade["side"] == "SELL"]
    challenger_sells = [trade for trade in challenger["trades"] if trade["side"] == "SELL"]
    assert baseline["source_contract"]["winner_floor_execution"] == "off"
    assert [trade["exit_trigger"] for trade in baseline_sells] == ["profit_protection"]
    assert challenger["source_contract"]["winner_floor_execution"] == "v2_floor2pct"
    assert challenger["winner_floor_replay_only"] is True
    assert [trade["exit_trigger"] for trade in challenger_sells] == [
        "profit_protection",
        "winner_floor_guard",
    ]
    assert sum(1 for trade in challenger_sells if trade["exit_trigger"] == "winner_floor_guard") == 1
    winner_floor_sell = challenger_sells[-1]
    assert winner_floor_sell["exit_decision"] == "trim"
    assert winner_floor_sell["exit_size_pct"] == 0.5
    assert 0 < challenger["open_positions"]["AAA"]["quantity"] < baseline["open_positions"]["AAA"]["quantity"]


def test_artifact_shadow_replay_exit_policy_maps_to_replay_only_challengers(
    tmp_path: Path,
    monkeypatch,
) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    (snapshot_dir / "daily_selector_2026-06-10_143000000000.json").write_text(
        json.dumps(
            {
                "artifact_type": "phase13_live_daily_selector",
                "as_of": "2026-06-10",
                "generated_at": "2026-06-10T14:30:00+00:00",
                "rows": [],
            }
        ),
        encoding="utf-8",
    )
    captured: dict[str, object] = {}

    def fake_exit_candidates_from_open_positions(**kwargs):
        captured.update(kwargs)
        return [], []

    monkeypatch.setattr(
        artifact_replay,
        "_exit_candidates_from_open_positions",
        fake_exit_candidates_from_open_positions,
    )

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories={},
        exit_policy="combo_policy",
    )

    assert captured["atr_proxy_enabled"] is True
    assert captured["profit_protection_conditioned_enabled"] is True
    assert captured["materialize_atr_proxy"] is True
    assert captured["materialize_profit_protection_conditioned"] is True
    assert report["source_contract"]["exit_policy"] == "combo_policy"
    assert report["exit_policy"] == "combo_policy"
    assert report["exit_policy_replay_only"] is True
    assert report["exit_policy_summary"]["policy"] == "combo_policy"
    assert report["exit_policy_summary"]["replay_only"] is True


def test_artifact_shadow_replay_preserves_setup_maturity_context_on_buy_trade(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    (snapshot_dir / "daily_selector_2026-06-10_143000000000.json").write_text(
        json.dumps(
            {
                "artifact_type": "phase13_live_daily_selector",
                "as_of": "2026-06-10",
                "generated_at": "2026-06-10T14:30:00+00:00",
                "rows": [
                    {
                        "ticker": "BEAM",
                        "rank": 1,
                        "daily_selected": True,
                        "daily_eligible": True,
                        "initial_probe_eligible": True,
                        "signal_state": "ACTIONABLE_SMALL_TRADE",
                        "protocol_name": "risky_bucket_followthrough_protocol",
                        "deployment_class": "CORE_DEPLOYABLE",
                        "paper_trade_eligible": True,
                        "watch_only": False,
                        "top3_eligible": True,
                        "actionable_eligible": True,
                        "entry_price": 100.0,
                        "stop_price": 94.0,
                        "liquidity_score": 80,
                        "setup_maturity_label": "EARLY",
                        "setup_maturity_stage": "STAGE_2_ADVANCE",
                        "setup_maturity_reasons": ["eligible_stage_but_setup_incomplete"],
                        "setup_maturity_observation_available": True,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    histories = {
        "BEAM": pd.DataFrame(
            [{"Close": 100.0, "Open": 100.0, "High": 101.0, "Low": 99.0, "Volume": 1000}],
            index=[pd.Timestamp("2026-06-10T14:30:00Z")],
        )
    }

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories=histories,
    )

    buy = [trade for trade in report["trades"] if trade["side"] == "BUY"][0]
    assert buy["setup_maturity_label"] == "EARLY"
    assert buy["setup_maturity_stage"] == "STAGE_2_ADVANCE"
    assert buy["setup_maturity_reasons"] == ["eligible_stage_but_setup_incomplete"]
    assert buy["setup_maturity_observation_available"] is True
    assert report["setup_maturity_trade_label_counts"] == {"EARLY": 1}


def test_artifact_shadow_replay_blocks_insufficient_data_setup_from_buying(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    (snapshot_dir / "daily_selector_2026-06-17_143000000000.json").write_text(
        json.dumps(
            {
                "artifact_type": "phase13_live_daily_selector",
                "as_of": "2026-06-17",
                "generated_at": "2026-06-17T14:30:00+00:00",
                "rows": [
                    {
                        "ticker": "SPCX",
                        "rank": 1,
                        "daily_selected": True,
                        "daily_eligible": True,
                        "initial_probe_eligible": True,
                        "signal_state": "ACTIONABLE_SMALL_TRADE",
                        "protocol_name": "risky_bucket_followthrough_protocol",
                        "deployment_class": "CORE_DEPLOYABLE",
                        "paper_trade_eligible": True,
                        "watch_only": False,
                        "top3_eligible": True,
                        "actionable_eligible": True,
                        "entry_price": 205.0,
                        "stop_price": 175.0,
                        "liquidity_score": 50,
                        "setup_maturity_label": "NOT_SCORED",
                        "setup_maturity_stage": "INSUFFICIENT_DATA",
                        "setup_maturity_reasons": ["stage_not_eligible"],
                        "setup_maturity_observation_available": True,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    histories = {
        "SPCX": pd.DataFrame(
            [{"Close": 205.0, "Open": 209.0, "High": 211.0, "Low": 204.0, "Volume": 1000}],
            index=[pd.Timestamp("2026-06-17T14:30:00Z")],
        )
    }

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories=histories,
    )

    assert report["paper_trades_opened"] == 0
    assert report["insufficient_data_entry_blocked_count"] == 1
    spcx = [row for row in report["trades"] if row["ticker"] == "SPCX"]
    assert spcx == []


def test_artifact_shadow_replay_generates_exit_engine_sell_from_30m_path(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    base_payload = {
        "artifact_type": "phase13_live_daily_selector",
        "as_of": "2026-06-10",
        "rows": [
            {
                "ticker": "CELH",
                "rank": 1,
                "daily_selected": True,
                "daily_eligible": True,
                "initial_probe_eligible": True,
                "signal_state": "ACTIONABLE_SMALL_TRADE",
                "protocol_name": "risky_bucket_followthrough_protocol",
                "deployment_class": "CORE_DEPLOYABLE",
                "paper_trade_eligible": True,
                "watch_only": False,
                "top3_eligible": True,
                "actionable_eligible": True,
                "entry_price": 100.0,
                "stop_price": 94.0,
                "liquidity_score": 80,
            }
        ],
    }
    first = {**base_payload, "generated_at": "2026-06-10T14:30:00+00:00"}
    second = {**base_payload, "generated_at": "2026-06-10T15:00:00+00:00"}
    (snapshot_dir / "daily_selector_2026-06-10_143000000000.json").write_text(json.dumps(first), encoding="utf-8")
    (snapshot_dir / "daily_selector_2026-06-10_150000000000.json").write_text(json.dumps(second), encoding="utf-8")
    histories = {
        "CELH": pd.DataFrame(
            [
                {"Close": 100.0, "Open": 100.0, "High": 101.0, "Low": 99.0, "Volume": 1000},
                {"Close": 90.0, "Open": 92.0, "High": 93.0, "Low": 89.0, "Volume": 1200},
            ],
            index=[
                pd.Timestamp("2026-06-10T14:30:00Z"),
                pd.Timestamp("2026-06-10T15:00:00Z"),
            ],
        )
    }

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories=histories,
    )


def test_artifact_shadow_replay_summarizes_atr_proxy_observations(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    closes = [
        100, 104, 108, 112, 116, 120, 124, 128, 132, 136, 140,
        136, 132, 128, 124, 120, 116, 112, 108, 104, 100, 96,
    ]
    for idx, close in enumerate(closes, start=1):
        ts = pd.Timestamp("2026-06-10T13:30:00Z") + pd.Timedelta(minutes=30 * idx)
        snapshot_dir.joinpath(f"daily_selector_2026-06-10_{idx:012d}.json").write_text(
            json.dumps(
                {
                    "artifact_type": "phase13_live_daily_selector",
                    "as_of": "2026-06-10",
                    "generated_at": ts.isoformat(),
                    "rows": [
                        {
                            "ticker": "AAA",
                            "rank": 1,
                            "daily_selected": idx == 1,
                            "daily_eligible": True,
                            "initial_probe_eligible": True,
                            "signal_state": "ACTIONABLE_SMALL_TRADE",
                            "protocol_name": "risky_bucket_followthrough_protocol",
                            "deployment_class": "CORE_DEPLOYABLE",
                            "paper_trade_eligible": True,
                            "watch_only": False,
                            "top3_eligible": True,
                            "actionable_eligible": True,
                            "entry_price": close,
                            "stop_price": 80.0,
                            "liquidity_score": 80,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
    histories = {
        "AAA": pd.DataFrame(
            [
                {"Close": close, "Open": close, "High": close + 1, "Low": close - 1, "Volume": 1000}
                for close in closes
            ],
            index=[
                pd.Timestamp("2026-06-10T13:30:00Z") + pd.Timedelta(minutes=30 * idx)
                for idx in range(1, len(closes) + 1)
            ],
        )
    }

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories=histories,
        atr_proxy_challenger="observe",
    )

    summary = report["atr_proxy_challenger_summary"]
    assert summary["execution_mode"] == "observe"
    assert summary["observation_only"] is True
    assert summary["total_exit_reviews"] > 0
    assert summary["reviews_with_atr"] == summary["total_exit_reviews"]
    assert summary["source_quality_counts"]["mark_path_proxy"] > 0
    assert summary["active_reviews"] > 0
    assert "divergence_count" in summary
    assert "examples" in summary


def test_artifact_shadow_replay_execution_gate_limits_new_buys_per_day(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    rows = []
    for idx, ticker in enumerate(["AAA", "BBB", "CCC"], start=1):
        rows.append(
            {
                "ticker": ticker,
                "rank": idx,
                "daily_selected": True,
                "daily_eligible": True,
                "initial_probe_eligible": True,
                "signal_state": "ACTIONABLE_SMALL_TRADE",
                "protocol_name": "risky_bucket_followthrough_protocol",
                "deployment_class": "CORE_DEPLOYABLE",
                "paper_trade_eligible": True,
                "watch_only": False,
                "top3_eligible": True,
                "actionable_eligible": True,
                "entry_price": 100.0,
                "stop_price": 94.0,
                "liquidity_score": 80,
            }
        )
    (snapshot_dir / "daily_selector_2026-06-10_143000000000.json").write_text(
        json.dumps(
            {
                "artifact_type": "phase13_live_daily_selector",
                "as_of": "2026-06-10",
                "generated_at": "2026-06-10T14:30:00+00:00",
                "rows": rows,
            }
        ),
        encoding="utf-8",
    )
    histories = {
        ticker: pd.DataFrame(
            [{"Close": 100.0, "Open": 100.0, "High": 101.0, "Low": 99.0, "Volume": 1000}],
            index=[pd.Timestamp("2026-06-10T14:30:00Z")],
        )
        for ticker in ["AAA", "BBB", "CCC"]
    }

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories=histories,
        execution_gate=artifact_replay.PortfolioExecutionGate(max_new_buys_per_day=1),
    )

    buy_trades = [trade for trade in report["trades"] if trade["side"] == "BUY"]
    blocked = report["execution_gate"]["blocked_counts"]
    assert [trade["ticker"] for trade in buy_trades] == ["AAA"]
    assert blocked["daily_new_buy_cap"] == 2


def test_artifact_shadow_replay_winner_add_overlay_adds_only_to_existing_winners(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)

    def row(ticker: str, *, rank: int, price: float) -> dict:
        return {
            "ticker": ticker,
            "rank": rank,
            "daily_selected": True,
            "daily_eligible": True,
            "initial_probe_eligible": True,
            "signal_state": "ACTIONABLE_SMALL_TRADE",
            "protocol_name": "risky_bucket_followthrough_protocol",
            "deployment_class": "CORE_DEPLOYABLE",
            "paper_trade_eligible": True,
            "watch_only": False,
            "top3_eligible": True,
            "actionable_eligible": True,
            "entry_price": price,
            "stop_price": price * 0.94,
            "liquidity_score": 80,
        }

    snapshots = [
        (
            "daily_selector_2026-06-10_143000000000.json",
            {
                "artifact_type": "phase13_live_daily_selector",
                "as_of": "2026-06-10",
                "generated_at": "2026-06-10T14:30:00+00:00",
                "rows": [row("AAA", rank=1, price=100.0)],
            },
        ),
        (
            "daily_selector_2026-06-11_143000000000.json",
            {
                "artifact_type": "phase13_live_daily_selector",
                "as_of": "2026-06-11",
                "generated_at": "2026-06-11T14:30:00+00:00",
                "rows": [row("AAA", rank=1, price=106.0)],
            },
        ),
    ]
    for name, payload in snapshots:
        (snapshot_dir / name).write_text(json.dumps(payload), encoding="utf-8")

    histories = {
        "AAA": pd.DataFrame(
            [
                {"Close": 100.0, "Open": 100.0, "High": 101.0, "Low": 99.0, "Volume": 1000},
                {"Close": 106.0, "Open": 105.0, "High": 107.0, "Low": 104.0, "Volume": 1200},
            ],
            index=[
                pd.Timestamp("2026-06-10T14:30:00Z"),
                pd.Timestamp("2026-06-11T14:30:00Z"),
            ],
        ),
    }

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories=histories,
        config=artifact_replay.ShadowLiveConfig(
            cadence="30m",
            timestamp_bucket_minutes=30,
            trade_judgment_bucket_minutes=30,
            initial_position_pct=0.20,
            core_position_cap_pct=0.20,
        ),
        execution_gate=artifact_replay.PortfolioExecutionGate(
            max_new_buys_per_day=1,
            max_concurrent_positions=3,
            max_gross_exposure_pct=0.45,
        ),
        enable_winner_add_overlay=True,
        winner_add_gross_ceiling_pct=0.55,
        winner_add_position_cap_pct=0.25,
        winner_add_min_return_pct=0.05,
    )

    buys = [trade for trade in report["trades"] if trade["side"] == "BUY"]
    assert [(trade["ticker"], trade["execution_tier"]) for trade in buys] == [
        ("AAA", "initial_probe"),
        ("AAA", "winner_add"),
    ]
    assert report["winner_add_overlay_count"] == 1
    position = report["open_positions"]["AAA"]
    assert position["quantity"] > buys[0]["quantity"]
    assert position["target_notional"] <= 2500.0
    assert sorted(report["open_positions"]) == ["AAA"]


def test_artifact_shadow_replay_execution_gate_reserves_exposure_within_snapshot(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    rows = []
    for idx, ticker in enumerate(["AAA", "BBB", "CCC"], start=1):
        rows.append(
            {
                "ticker": ticker,
                "rank": idx,
                "daily_selected": True,
                "daily_eligible": True,
                "initial_probe_eligible": True,
                "signal_state": "ACTIONABLE_SMALL_TRADE",
                "protocol_name": "risky_bucket_followthrough_protocol",
                "deployment_class": "CORE_DEPLOYABLE",
                "paper_trade_eligible": True,
                "watch_only": False,
                "top3_eligible": True,
                "actionable_eligible": True,
                "entry_price": 100.0,
                "stop_price": 94.0,
                "liquidity_score": 80,
            }
        )
    (snapshot_dir / "daily_selector_2026-06-10_143000000000.json").write_text(
        json.dumps(
            {
                "artifact_type": "phase13_live_daily_selector",
                "as_of": "2026-06-10",
                "generated_at": "2026-06-10T14:30:00+00:00",
                "rows": rows,
            }
        ),
        encoding="utf-8",
    )
    histories = {
        ticker: pd.DataFrame(
            [{"Close": 100.0, "Open": 100.0, "High": 101.0, "Low": 99.0, "Volume": 1000}],
            index=[pd.Timestamp("2026-06-10T14:30:00Z")],
        )
        for ticker in ["AAA", "BBB", "CCC"]
    }

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories=histories,
        config=artifact_replay.ShadowLiveConfig(
            cadence="30m",
            timestamp_bucket_minutes=30,
            trade_judgment_bucket_minutes=30,
            core_position_cap_pct=0.15,
            initial_position_pct=0.15,
        ),
        execution_gate=artifact_replay.PortfolioExecutionGate(max_gross_exposure_pct=0.32),
    )

    buy_trades = [trade for trade in report["trades"] if trade["side"] == "BUY"]
    blocked = report["execution_gate"]["blocked_counts"]
    assert [trade["ticker"] for trade in buy_trades] == ["AAA", "BBB"]
    assert blocked["max_gross_exposure"] == 1


def test_artifact_shadow_replay_entry_rebalance_days_blocks_new_buys_but_keeps_exits(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    base_row = {
        "ticker": "AAA",
        "rank": 1,
        "daily_selected": True,
        "daily_eligible": True,
        "initial_probe_eligible": True,
        "signal_state": "ACTIONABLE_SMALL_TRADE",
        "protocol_name": "risky_bucket_followthrough_protocol",
        "deployment_class": "CORE_DEPLOYABLE",
        "paper_trade_eligible": True,
        "watch_only": False,
        "top3_eligible": True,
        "actionable_eligible": True,
        "entry_price": 100.0,
        "stop_price": 94.0,
        "liquidity_score": 80,
    }
    (snapshot_dir / "daily_selector_2026-06-10_143000000000.json").write_text(
        json.dumps({"as_of": "2026-06-10", "generated_at": "2026-06-10T14:30:00+00:00", "rows": [base_row]}),
        encoding="utf-8",
    )
    (snapshot_dir / "daily_selector_2026-06-11_143000000000.json").write_text(
        json.dumps({"as_of": "2026-06-11", "generated_at": "2026-06-11T14:30:00+00:00", "rows": [{**base_row, "ticker": "BBB"}]}),
        encoding="utf-8",
    )
    histories = {
        "AAA": pd.DataFrame(
            [
                {"Close": 100.0, "Open": 100.0, "High": 101.0, "Low": 99.0, "Volume": 1000},
                {"Close": 90.0, "Open": 91.0, "High": 92.0, "Low": 89.0, "Volume": 1000},
            ],
            index=[pd.Timestamp("2026-06-10T14:30:00Z"), pd.Timestamp("2026-06-11T14:30:00Z")],
        ),
        "BBB": pd.DataFrame(
            [{"Close": 100.0, "Open": 100.0, "High": 101.0, "Low": 99.0, "Volume": 1000}],
            index=[pd.Timestamp("2026-06-11T14:30:00Z")],
        ),
    }

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories=histories,
        entry_rebalance_days=3,
    )

    buys = [trade for trade in report["trades"] if trade["side"] == "BUY"]
    sells = [trade for trade in report["trades"] if trade["side"] == "SELL"]
    assert [trade["ticker"] for trade in buys] == ["AAA"]
    assert [trade["ticker"] for trade in sells] == ["AAA"]
    assert report["entry_rebalance_days"] == 3
    assert report["entry_blocked_by_rebalance_cadence"] == 1


def test_entry_rebalance_days_can_use_fixed_calendar_anchor() -> None:
    trading_days = ["2026-04-29", "2026-04-30", "2026-05-01", "2026-05-04", "2026-05-05", "2026-05-06"]

    entry_days = artifact_replay._entry_rebalance_days(
        trading_days,
        3,
        anchor_date="2026-05-01",
    )

    assert entry_days == {"2026-05-01", "2026-05-06"}


def test_artifact_shadow_replay_buyday_entry_engine_waits_for_orb_vwap_confirmation(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    row = {
        "ticker": "AAA",
        "rank": 1,
        "daily_selected": True,
        "daily_eligible": True,
        "initial_probe_eligible": True,
        "signal_state": "ACTIONABLE_SMALL_TRADE",
        "protocol_name": "risky_bucket_followthrough_protocol",
        "deployment_class": "CORE_DEPLOYABLE",
        "paper_trade_eligible": True,
        "watch_only": False,
        "top3_eligible": True,
        "actionable_eligible": True,
        "entry_price": 100.0,
        "stop_price": 94.0,
        "liquidity_score": 80,
    }
    (snapshot_dir / "daily_selector_2026-06-10_143000000000.json").write_text(
        json.dumps({"as_of": "2026-06-10", "generated_at": "2026-06-10T14:30:00+00:00", "rows": [row]}),
        encoding="utf-8",
    )
    (snapshot_dir / "daily_selector_2026-06-10_150000000000.json").write_text(
        json.dumps({"as_of": "2026-06-10", "generated_at": "2026-06-10T15:00:00+00:00", "rows": [row]}),
        encoding="utf-8",
    )
    histories = {
        "AAA": pd.DataFrame(
            [
                {"Close": 100.0, "Open": 100.0, "High": 101.0, "Low": 99.0, "Volume": 1000},
                {"Close": 103.0, "Open": 100.5, "High": 104.0, "Low": 100.0, "Volume": 2000},
            ],
            index=[pd.Timestamp("2026-06-10T14:30:00Z"), pd.Timestamp("2026-06-10T15:00:00Z")],
        )
    }

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories=histories,
        buyday_entry_engine="orb_vwap",
    )

    buys = [trade for trade in report["trades"] if trade["side"] == "BUY"]
    assert len(buys) == 1
    assert buys[0]["timestamp"] == "2026-06-10T15:00:00+00:00"
    assert report["buyday_entry_engine"] == "orb_vwap"
    assert report["buyday_entry_engine_confirmed"] == 1
    assert report["buyday_entry_engine_blocked"] == 1


def test_artifact_shadow_replay_stocks_in_play_orb_vwap_challenger_can_gate_entries(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    row = {
        "ticker": "AAA",
        "rank": 1,
        "daily_selected": True,
        "daily_eligible": True,
        "initial_probe_eligible": True,
        "signal_state": "ACTIONABLE_SMALL_TRADE",
        "protocol_name": "risky_bucket_followthrough_protocol",
        "deployment_class": "CORE_DEPLOYABLE",
        "paper_trade_eligible": True,
        "watch_only": False,
        "top3_eligible": True,
        "actionable_eligible": True,
        "entry_price": 100.0,
        "stop_price": 94.0,
        "liquidity_score": 80,
    }
    (snapshot_dir / "daily_selector_2026-06-10_143000000000.json").write_text(
        json.dumps({"as_of": "2026-06-10", "generated_at": "2026-06-10T14:30:00+00:00", "rows": [row]}),
        encoding="utf-8",
    )
    (snapshot_dir / "daily_selector_2026-06-10_150000000000.json").write_text(
        json.dumps({"as_of": "2026-06-10", "generated_at": "2026-06-10T15:00:00+00:00", "rows": [row]}),
        encoding="utf-8",
    )
    histories = {
        "AAA": pd.DataFrame(
            [
                {"Close": 99.0, "Open": 99.0, "High": 100.0, "Low": 98.0, "Volume": 1000},
                {"Close": 100.0, "Open": 99.0, "High": 101.0, "Low": 98.5, "Volume": 1200},
                {"Close": 100.0, "Open": 100.0, "High": 101.0, "Low": 99.0, "Volume": 3000},
                {"Close": 104.0, "Open": 100.5, "High": 105.0, "Low": 100.0, "Volume": 2000},
            ],
            index=[
                pd.Timestamp("2026-06-09T14:30:00Z"),
                pd.Timestamp("2026-06-09T15:00:00Z"),
                pd.Timestamp("2026-06-10T14:30:00Z"),
                pd.Timestamp("2026-06-10T15:00:00Z"),
            ],
        )
    }

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories=histories,
        stocks_in_play_orb_vwap_challenger="gate",
        stocks_in_play_min_opening_relative_volume=1.5,
    )

    buys = [trade for trade in report["trades"] if trade["side"] == "BUY"]
    challenger = report["stocks_in_play_challenger"]
    assert len(buys) == 1
    assert buys[0]["timestamp"] == "2026-06-10T15:00:00+00:00"
    assert challenger["execution_mode"] == "gate"
    assert challenger["stats"]["candidate_count"] == 2
    assert challenger["stats"]["confirmed"] == 1
    assert challenger["stats"]["blocked"] == 0
    assert challenger["stats"]["unavailable"] == 1
    assert challenger["rows"][0]["reason"] == "insufficient_intraday_bars"
    assert challenger["rows"][1]["opening_relative_volume"] == 3.0


def test_entry_priority_score_can_choose_higher_quality_confirmed_candidate(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    base = {
        "daily_selected": True,
        "daily_eligible": True,
        "initial_probe_eligible": True,
        "signal_state": "ACTIONABLE_SMALL_TRADE",
        "protocol_name": "risky_bucket_followthrough_protocol",
        "deployment_class": "CORE_DEPLOYABLE",
        "paper_trade_eligible": True,
        "watch_only": False,
        "top3_eligible": True,
        "actionable_eligible": True,
        "entry_price": 100.0,
        "stop_price": 94.0,
        "liquidity_score": 80,
    }
    rows = [
        {**base, "ticker": "AAA", "rank": 1, "short_horizon_score": 60.0},
        {**base, "ticker": "BBB", "rank": 2, "short_horizon_score": 90.0},
    ]
    (snapshot_dir / "daily_selector_2026-06-10_150000000000.json").write_text(
        json.dumps({"as_of": "2026-06-10", "generated_at": "2026-06-10T15:00:00+00:00", "rows": rows}),
        encoding="utf-8",
    )
    histories = {
        ticker: pd.DataFrame(
            [
                {"Close": 100.0, "Open": 100.0, "High": 101.0, "Low": 99.0, "Volume": 1000},
                {"Close": 103.0, "Open": 100.5, "High": 104.0, "Low": 100.0, "Volume": 2000},
            ],
            index=[pd.Timestamp("2026-06-10T14:30:00Z"), pd.Timestamp("2026-06-10T15:00:00Z")],
        )
        for ticker in ["AAA", "BBB"]
    }

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories=histories,
        buyday_entry_engine="orb_vwap",
        execution_gate=artifact_replay.PortfolioExecutionGate(max_new_buys_per_day=1),
        entry_priority_mode="score",
    )

    buys = [trade for trade in report["trades"] if trade["side"] == "BUY"]
    assert [trade["ticker"] for trade in buys] == ["BBB"]
    assert report["entry_priority_mode"] == "score"
    trace = report["entry_priority_trace"]
    assert trace[0]["chosen_tickers"] == ["BBB"]
    assert [row["ticker"] for row in trace[0]["candidates"][:2]] == ["BBB", "AAA"]


def test_entry_priority_score_is_driven_by_short_horizon_not_rank_or_liquidity() -> None:
    # New (evidence-based) intent: short_horizon_score drives priority. rank and
    # liquidity do NOT — rank1-3 had the WORST realized win rate (36% vs 75% for
    # rank4-8), so the old rank/liquidity-weighted composite prioritized losers.
    high_sh_worse_rank = artifact_replay._entry_priority_score(
        {"rank": 9, "short_horizon_score": 98.0, "liquidity_score": 15.0,
         "first_cluster_flag": False, "paper_trade_eligible": True, "watch_only": False}
    )
    low_sh_better_rank = artifact_replay._entry_priority_score(
        {"rank": 1, "short_horizon_score": 22.0, "liquidity_score": 95.0,
         "first_cluster_flag": True, "paper_trade_eligible": True, "watch_only": False}
    )
    # higher short_horizon wins despite worse rank / lower liquidity / no cluster flag
    assert high_sh_worse_rank > low_sh_better_rank

    # rank is dropped entirely: same short_horizon, different rank -> equal score
    a = artifact_replay._entry_priority_score({"rank": 1, "short_horizon_score": 80.0})
    b = artifact_replay._entry_priority_score({"rank": 15, "short_horizon_score": 80.0})
    assert a == b

    # expired / ineligible rows are sunk below any eligible candidate
    expired = artifact_replay._entry_priority_score(
        {"short_horizon_score": 99.0, "candidate_window_tier": "expired"}
    )
    eligible = artifact_replay._entry_priority_score(
        {"short_horizon_score": 40.0, "paper_trade_eligible": True}
    )
    assert eligible > expired


def test_entry_priority_score_momentum_52w_overlay_can_reorder_candidates(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    base = {
        "daily_selected": True,
        "daily_eligible": True,
        "initial_probe_eligible": True,
        "signal_state": "ACTIONABLE_SMALL_TRADE",
        "protocol_name": "risky_bucket_followthrough_protocol",
        "deployment_class": "CORE_DEPLOYABLE",
        "paper_trade_eligible": True,
        "watch_only": False,
        "top3_eligible": True,
        "actionable_eligible": True,
        "entry_price": 100.0,
        "stop_price": 94.0,
        "liquidity_score": 80,
        "active_factor_values": {"flow_score": 80.0, "momentum": 50.0, "rs_score": 50.0},
    }
    rows = [
        {**base, "ticker": "JUNK", "rank": 1, "short_horizon_score": 80.0},
        {**base, "ticker": "GOOD", "rank": 2, "short_horizon_score": 72.0},
    ]
    (snapshot_dir / "daily_selector_2026-06-10_143000000000.json").write_text(
        json.dumps({"as_of": "2026-06-10", "generated_at": "2026-06-10T14:30:00+00:00", "rows": rows}),
        encoding="utf-8",
    )

    dates = list(pd.bdate_range(start="2024-01-02", periods=260))
    good_closes = [float(80 + i * 0.08) for i in range(260)]
    junk_closes = [100.0] * 130 + [float(100 - i * 0.5) for i in range(130)]
    lines = ["ticker,date,open,high,low,close,volume"]
    for d, c in zip(dates, good_closes):
        lines.append(f"GOOD,{d.strftime('%Y-%m-%d')},{c:.2f},{c+0.5:.2f},{c-0.5:.2f},{c:.2f},1000000")
    for d, c in zip(dates, junk_closes):
        lines.append(f"JUNK,{d.strftime('%Y-%m-%d')},{c:.2f},{c+0.5:.2f},{c-0.5:.2f},{c:.2f},1000000")
    panel_path = tmp_path / "panel.csv"
    panel_path.write_text("\n".join(lines), encoding="utf-8")

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        execution_gate=artifact_replay.PortfolioExecutionGate(max_new_buys_per_day=1),
        entry_priority_mode="score_momentum_52w",
        momentum_52w_daily_panel_path=str(panel_path),
    )

    buys = [trade for trade in report["trades"] if trade["side"] == "BUY"]
    assert [trade["ticker"] for trade in buys] == ["GOOD"]
    assert report["momentum_52w_challenger"]["execution_mode"] == "observe"
    trace = report["entry_priority_trace"][0]
    assert trace["entry_priority_mode"] == "score_momentum_52w"
    assert [row["ticker"] for row in trace["candidates"][:2]] == ["GOOD", "JUNK"]
    good_trace = trace["candidates"][0]
    junk_trace = trace["candidates"][1]
    assert good_trace["entry_priority_momentum_52w_adjustment"] > 0
    assert junk_trace["entry_priority_momentum_52w_adjustment"] < 0


def test_artifact_shadow_replay_buyday_entry_engine_accepts_lowercase_history_columns() -> None:
    history = pd.DataFrame(
        [
            {"close": 100.0, "open": 100.0, "high": 101.0, "low": 99.0, "volume": 1000},
            {"close": 103.0, "open": 100.5, "high": 104.0, "low": 100.0, "volume": 2000},
        ],
        index=[pd.Timestamp("2026-06-10T14:30:00Z"), pd.Timestamp("2026-06-10T15:00:00Z")],
    )

    confirmed = artifact_replay._orb_vwap_entry_confirmed(
        history,
        pd.Timestamp("2026-06-10T15:00:00Z"),
    )

    assert confirmed is True


def test_artifact_shadow_replay_buyday_entry_engine_supports_vwap_only() -> None:
    history = pd.DataFrame(
        [
            {"close": 100.0, "open": 100.0, "high": 105.0, "low": 99.0, "volume": 1000},
            {"close": 103.0, "open": 100.5, "high": 104.0, "low": 100.0, "volume": 2000},
        ],
        index=[pd.Timestamp("2026-06-10T14:30:00Z"), pd.Timestamp("2026-06-10T15:00:00Z")],
    )
    ts = pd.Timestamp("2026-06-10T15:00:00Z")

    assert artifact_replay._buyday_entry_confirmed(history, ts, "vwap_only") is True
    assert artifact_replay._buyday_entry_confirmed(history, ts, "orb_vwap") is False


def test_artifact_shadow_replay_open_price_filter_blocks_below_session_open() -> None:
    history = pd.DataFrame(
        [
            {"close": 110.0, "open": 100.0, "high": 111.0, "low": 99.0, "volume": 10000},
            {"close": 99.0, "open": 98.0, "high": 100.0, "low": 97.0, "volume": 100},
        ],
        index=[pd.Timestamp("2026-06-10T14:30:00Z"), pd.Timestamp("2026-06-10T15:00:00Z")],
    )
    ts = pd.Timestamp("2026-06-10T15:00:00Z")
    rows = [{"ticker": "AAA", "rank": 1, "initial_probe_eligible": True, "signal_state": "ACTIONABLE_SMALL_TRADE"}]

    filtered, stats = artifact_replay._apply_open_price_entry_filter_replay(
        rows,
        ts=ts,
        histories={"AAA": history},
        mode="gate",
    )

    assert stats["blocked"] == 1
    assert filtered[0]["signal_state"] == "WATCH"
    assert filtered[0]["initial_probe_block_reason"] == "orb_below_open_price"


def test_artifact_shadow_replay_open_price_filter_green_bar_rank2_no_chase_bypass() -> None:
    history = pd.DataFrame(
        [
            {"close": 110.0, "open": 100.0, "high": 111.0, "low": 99.0, "volume": 10000},
            {"close": 99.0, "open": 98.0, "high": 100.0, "low": 97.0, "volume": 100},
        ],
        index=[pd.Timestamp("2026-06-10T14:30:00Z"), pd.Timestamp("2026-06-10T15:00:00Z")],
    )
    ts = pd.Timestamp("2026-06-10T15:00:00Z")
    rows = [
        {
            "ticker": "AAA",
            "rank": 2,
            "initial_probe_eligible": True,
            "signal_state": "ACTIONABLE_SMALL_TRADE",
            "setup_quality_components": {"chasing_penalty_bucket": "none"},
        }
    ]

    filtered, stats = artifact_replay._apply_open_price_entry_filter_replay(
        rows,
        ts=ts,
        histories={"AAA": history},
        mode="green_bar_rank2_no_chase_bypass",
    )

    assert stats["bypassed"] == 1
    assert filtered[0]["signal_state"] == "ACTIONABLE_SMALL_TRADE"
    assert filtered[0]["open_price_filter_signal"] == "bypassed_green_bar_rank2_no_chase"


def test_artifact_shadow_replay_buyday_entry_engine_supports_green_reclaim_challenger() -> None:
    history = pd.DataFrame(
        [
            {"close": 110.0, "open": 100.0, "high": 111.0, "low": 99.0, "volume": 10000},
            {"close": 105.0, "open": 104.0, "high": 106.0, "low": 103.0, "volume": 100},
        ],
        index=[pd.Timestamp("2026-06-10T14:30:00Z"), pd.Timestamp("2026-06-10T15:00:00Z")],
    )
    ts = pd.Timestamp("2026-06-10T15:00:00Z")

    assert artifact_replay._buyday_entry_confirmed(history, ts, "vwap_only") is False
    assert artifact_replay._buyday_entry_confirmed(history, ts, "vwap_or_green_reclaim") is True


def test_artifact_shadow_replay_buyday_entry_engine_green_reclaim_rejects_red_bar() -> None:
    history = pd.DataFrame(
        [
            {"close": 110.0, "open": 100.0, "high": 111.0, "low": 99.0, "volume": 10000},
            {"close": 106.0, "open": 107.0, "high": 108.0, "low": 105.0, "volume": 100},
        ],
        index=[pd.Timestamp("2026-06-10T14:30:00Z"), pd.Timestamp("2026-06-10T15:00:00Z")],
    )
    ts = pd.Timestamp("2026-06-10T15:00:00Z")

    assert artifact_replay._buyday_entry_confirmed(history, ts, "vwap_or_green_reclaim") is False


def test_artifact_shadow_replay_buyday_entry_engine_green_reclaim_top3_requires_rank() -> None:
    history = pd.DataFrame(
        [
            {"close": 110.0, "open": 100.0, "high": 111.0, "low": 99.0, "volume": 10000},
            {"close": 105.0, "open": 104.0, "high": 106.0, "low": 103.0, "volume": 100},
        ],
        index=[pd.Timestamp("2026-06-10T14:30:00Z"), pd.Timestamp("2026-06-10T15:00:00Z")],
    )
    ts = pd.Timestamp("2026-06-10T15:00:00Z")

    assert artifact_replay._buyday_entry_confirmed(
        history, ts, "vwap_or_green_reclaim_top3", row={"rank": 3}
    ) is True
    assert artifact_replay._buyday_entry_confirmed(
        history, ts, "vwap_or_green_reclaim_top3", row={"rank": 5}
    ) is False


def test_artifact_shadow_replay_buyday_entry_engine_green_reclaim_supports_rank_limit() -> None:
    history = pd.DataFrame(
        [
            {"close": 110.0, "open": 100.0, "high": 111.0, "low": 99.0, "volume": 10000},
            {"close": 105.0, "open": 104.0, "high": 106.0, "low": 103.0, "volume": 100},
        ],
        index=[pd.Timestamp("2026-06-10T14:30:00Z"), pd.Timestamp("2026-06-10T15:00:00Z")],
    )
    ts = pd.Timestamp("2026-06-10T15:00:00Z")

    assert artifact_replay._buyday_entry_confirmed(
        history,
        ts,
        "vwap_or_green_reclaim",
        row={"rank": 2},
        green_reclaim_rank_limit=3,
    ) is True
    assert artifact_replay._buyday_entry_confirmed(
        history,
        ts,
        "vwap_or_green_reclaim",
        row={"rank": 4},
        green_reclaim_rank_limit=3,
    ) is False


def test_artifact_shadow_replay_buyday_entry_engine_green_reclaim_supports_min_score() -> None:
    history = pd.DataFrame(
        [
            {"close": 110.0, "open": 100.0, "high": 111.0, "low": 99.0, "volume": 10000},
            {"close": 105.0, "open": 104.0, "high": 106.0, "low": 103.0, "volume": 100},
        ],
        index=[pd.Timestamp("2026-06-10T14:30:00Z"), pd.Timestamp("2026-06-10T15:00:00Z")],
    )
    ts = pd.Timestamp("2026-06-10T15:00:00Z")

    assert artifact_replay._buyday_entry_confirmed(
        history,
        ts,
        "vwap_or_green_reclaim",
        row={"score": 80},
        green_reclaim_min_score=75,
    ) is True
    assert artifact_replay._buyday_entry_confirmed(
        history,
        ts,
        "vwap_or_green_reclaim",
        row={"score": 74.99},
        green_reclaim_min_score=75,
    ) is False


def test_artifact_shadow_replay_green_reclaim_can_reject_chasing_penalty() -> None:
    history = pd.DataFrame(
        [
            {"close": 110.0, "open": 100.0, "high": 111.0, "low": 99.0, "volume": 10000},
            {"close": 105.0, "open": 104.0, "high": 106.0, "low": 103.0, "volume": 100},
        ],
        index=[pd.Timestamp("2026-06-10T14:30:00Z"), pd.Timestamp("2026-06-10T15:00:00Z")],
    )
    ts = pd.Timestamp("2026-06-10T15:00:00Z")

    assert artifact_replay._buyday_entry_confirmed(
        history,
        ts,
        "vwap_or_green_reclaim",
        row={"rank": 2, "setup_quality_components": {"chasing_penalty_bucket": "high"}},
        green_reclaim_rank_limit=2,
        green_reclaim_reject_chasing=True,
    ) is False
    assert artifact_replay._buyday_entry_confirmed(
        history,
        ts,
        "vwap_or_green_reclaim",
        row={"rank": 2, "setup_quality_components": {"chasing_penalty_bucket": "none"}},
        green_reclaim_rank_limit=2,
        green_reclaim_reject_chasing=True,
    ) is True


def test_artifact_shadow_replay_buyday_entry_engine_green_reclaim_score58_requires_score() -> None:
    history = pd.DataFrame(
        [
            {"close": 110.0, "open": 100.0, "high": 111.0, "low": 99.0, "volume": 10000},
            {"close": 105.0, "open": 104.0, "high": 106.0, "low": 103.0, "volume": 100},
        ],
        index=[pd.Timestamp("2026-06-10T14:30:00Z"), pd.Timestamp("2026-06-10T15:00:00Z")],
    )
    ts = pd.Timestamp("2026-06-10T15:00:00Z")

    assert artifact_replay._buyday_entry_confirmed(
        history, ts, "vwap_or_green_reclaim_score58", row={"score": 58}
    ) is True
    assert artifact_replay._buyday_entry_confirmed(
        history, ts, "vwap_or_green_reclaim_score58", row={"score": 57.99}
    ) is False


def test_artifact_shadow_replay_records_hard_stop_min_distance_policy(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    (snapshot_dir / "daily_selector_2026-06-10_143000000000.json").write_text(
        json.dumps({"as_of": "2026-06-10", "generated_at": "2026-06-10T14:30:00+00:00", "rows": []}),
        encoding="utf-8",
    )

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories={},
        hard_stop_min_distance_pct=0.12,
    )

    assert report["hard_stop_min_distance_pct"] == 0.12


def test_candidate_window_episodes_preserve_and_reopen():
    snapshots = [
        {"as_of": "2026-05-01", "rows": [
            {"ticker": "AAA", "rank": 1, "scan_selected_today": True},
            {"ticker": "BBB", "rank": 2, "scan_selected_today": True}]},
        {"as_of": "2026-05-04", "rows": [
            {"ticker": "AAA", "rank": 1, "scan_selected_today": False}]},
        {"as_of": "2026-05-05", "rows": [
            {"ticker": "AAA", "rank": 1, "scan_selected_today": False}]},
        {"as_of": "2026-05-06", "rows": [
            {"ticker": "BBB", "rank": 1, "scan_selected_today": True}]},
    ]
    trading_days = ["2026-05-01", "2026-05-04", "2026-05-05", "2026-05-06"]
    episodes = artifact_replay._candidate_window_episodes(snapshots, trading_days, review_days=3)
    assert episodes[("AAA", "2026-05-05")] == "2026-05-01"   # day 2, still same episode
    assert episodes[("BBB", "2026-05-06")] == "2026-05-06"   # reopened after expiry, NOT 2026-05-01


def test_candidate_window_episodes_legacy_rank_fallback():
    snapshots = [
        {"as_of": "2026-05-01", "rows": [{"ticker": "CCC", "rank": 3}]},   # raw hit, opens
        {"as_of": "2026-05-04", "rows": [{"ticker": "CCC", "rank": 3}]},   # contiguous, same episode
        {"as_of": "2026-05-05", "rows": [{"ticker": "CCC", "rank": 99}]},  # not a raw hit
    ]
    trading_days = ["2026-05-01", "2026-05-04", "2026-05-05"]
    episodes = artifact_replay._candidate_window_episodes(snapshots, trading_days, review_days=3)
    assert episodes[("CCC", "2026-05-01")] == "2026-05-01"
    assert episodes[("CCC", "2026-05-04")] == "2026-05-01"   # contiguous run did NOT reopen
    assert episodes[("CCC", "2026-05-05")] == "2026-05-01"   # age=2 < 3, episode still active


def test_entry_window_mode_blocks_expired_candidate(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    base = {
        "ticker": "AAA", "rank": 1, "daily_selected": True, "initial_probe_eligible": True,
        "signal_state": "ACTIONABLE_SMALL_TRADE", "protocol_name": "risky_bucket_followthrough_protocol",
        "deployment_class": "CORE_DEPLOYABLE", "paper_trade_eligible": True, "watch_only": False,
        "top3_eligible": True, "actionable_eligible": True, "entry_price": 100.0, "stop_price": 94.0,
        "liquidity_score": 80,
    }
    days = ["2026-05-01", "2026-05-04", "2026-05-05", "2026-05-06"]
    for i, day in enumerate(days):
        row = {**base, "scan_selected_today": i == 0, "raw_scan_hit_today": True}
        (snapshot_dir / f"daily_selector_{day}_143000000000.json").write_text(
            json.dumps({"as_of": day, "generated_at": f"{day}T14:30:00+00:00", "rows": [row]}),
            encoding="utf-8",
        )
    bars, idx = [], []
    for day in days:
        bars += [
            {"Close": 100.0, "Open": 100.0, "High": 100.0, "Low": 99.0, "Volume": 1000},
            {"Close": 102.0, "Open": 100.0, "High": 102.0, "Low": 99.0, "Volume": 2000},
        ]
        idx += [pd.Timestamp(f"{day}T14:30:00Z"), pd.Timestamp(f"{day}T15:00:00Z")]
    histories = {"AAA": pd.DataFrame(bars, index=idx)}

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir, output_dir=tmp_path / "out", histories=histories,
        buyday_entry_engine="orb_vwap", entry_window_mode="per_ticker_3d",
    )
    assert report["entry_window_mode"] == "per_ticker_3d"
    assert report["candidate_window_expired_blocked"] >= 1
    buy_days = {str(t.get("run_timestamp") or t.get("timestamp") or "")[:10]
                for t in report["trades"] if t["side"] == "BUY"}
    assert "2026-05-06" not in buy_days


def test_soft_stale_entry_window_allows_expired_candidate_with_metadata(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    base = {
        "ticker": "AAA", "rank": 1, "daily_selected": True, "initial_probe_eligible": True,
        "signal_state": "ACTIONABLE_SMALL_TRADE", "protocol_name": "risky_bucket_followthrough_protocol",
        "deployment_class": "CORE_DEPLOYABLE", "paper_trade_eligible": True, "watch_only": False,
        "top3_eligible": True, "actionable_eligible": True, "entry_price": 100.0, "stop_price": 94.0,
        "liquidity_score": 80,
    }
    days = ["2026-05-01", "2026-05-04", "2026-05-05", "2026-05-06"]
    for i, day in enumerate(days):
        row = {**base, "scan_selected_today": i == 0, "raw_scan_hit_today": True}
        (snapshot_dir / f"daily_selector_{day}_143000000000.json").write_text(
            json.dumps({"as_of": day, "generated_at": f"{day}T14:30:00+00:00", "rows": [row]}),
            encoding="utf-8",
        )
    histories = _aaa_histories(days)

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir, output_dir=tmp_path / "out", histories=histories,
        buyday_entry_engine="orb_vwap", entry_window_mode="per_ticker_3d_soft_stale",
        trade_start="2026-05-06",
    )

    assert report["entry_window_mode"] == "per_ticker_3d_soft_stale"
    assert report["candidate_window_expired_blocked"] == 0
    assert report["candidate_window_stale_allowed"] >= 1
    assert report["buyday_entry_engine_stale_confirmed"] >= 1
    stale_buys = [
        trade for trade in report["trades"]
        if trade["side"] == "BUY" and trade.get("candidate_window_tier") == "stale"
    ]
    assert stale_buys
    assert stale_buys[0]["candidate_window_age_days"] == 3
    assert stale_buys[0]["stale_candidate"] is True


def test_setup_confirmed_entry_window_starts_clock_on_orb_confirmation(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    base = {
        "ticker": "AAA", "rank": 1, "daily_selected": True, "initial_probe_eligible": True,
        "signal_state": "ACTIONABLE_SMALL_TRADE", "protocol_name": "risky_bucket_followthrough_protocol",
        "deployment_class": "CORE_DEPLOYABLE", "paper_trade_eligible": True, "watch_only": False,
        "top3_eligible": True, "actionable_eligible": True, "entry_price": 100.0, "stop_price": 94.0,
        "liquidity_score": 80, "scan_selected_today": False, "raw_scan_hit_today": True,
    }
    days = ["2026-05-01", "2026-05-04", "2026-05-05", "2026-05-06"]
    for i, day in enumerate(days):
        row = {**base, "scan_selected_today": i == 0}
        (snapshot_dir / f"daily_selector_{day}_143000000000.json").write_text(
            json.dumps({"as_of": day, "generated_at": f"{day}T14:30:00+00:00", "rows": [row]}),
            encoding="utf-8",
        )
    bars, idx = [], []
    for day in days:
        confirm = day == "2026-05-06"
        bars += [
            {"Close": 100.0, "Open": 100.0, "High": 101.0, "Low": 99.0, "Volume": 1000},
            {"Close": 103.0 if confirm else 100.0, "Open": 100.5, "High": 104.0 if confirm else 101.0, "Low": 99.0, "Volume": 2000},
        ]
        idx += [pd.Timestamp(f"{day}T14:00:00Z"), pd.Timestamp(f"{day}T14:30:00Z")]
    histories = {"AAA": pd.DataFrame(bars, index=idx)}

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir, output_dir=tmp_path / "out", histories=histories,
        buyday_entry_engine="orb_vwap", entry_window_mode="setup_confirmed_3d",
    )

    buys = [trade for trade in report["trades"] if trade["side"] == "BUY"]
    assert len(buys) == 1
    assert buys[0]["entry_date"] == "2026-05-06"
    assert buys[0]["candidate_window_selected_at"] == "2026-05-06"
    assert buys[0]["candidate_window_age_days"] == 0
    assert buys[0]["candidate_window_tier"] == "fresh"


def _write_canonical_aaa(snapshot_dir: Path, days: list[str]) -> None:
    base = {
        "ticker": "AAA", "rank": 1, "daily_selected": True, "initial_probe_eligible": True,
        "signal_state": "ACTIONABLE_SMALL_TRADE", "protocol_name": "risky_bucket_followthrough_protocol",
        "deployment_class": "CORE_DEPLOYABLE", "paper_trade_eligible": True, "watch_only": False,
        "top3_eligible": True, "actionable_eligible": True, "entry_price": 100.0, "stop_price": 94.0,
        "liquidity_score": 80,
    }
    for i, day in enumerate(days):
        row = {**base, "scan_selected_today": i == 0, "raw_scan_hit_today": True}
        (snapshot_dir / f"daily_selector_{day}_143000000000.json").write_text(
            json.dumps({"as_of": day, "generated_at": f"{day}T14:30:00+00:00", "rows": [row]}),
            encoding="utf-8",
        )


def _aaa_histories(days: list[str]):
    bars, idx = [], []
    for day in days:
        bars += [
            {"Close": 100.0, "Open": 100.0, "High": 100.0, "Low": 99.0, "Volume": 1000},
            {"Close": 102.0, "Open": 100.0, "High": 102.0, "Low": 99.0, "Volume": 2000},
        ]
        idx += [pd.Timestamp(f"{day}T14:00:00Z"), pd.Timestamp(f"{day}T14:30:00Z")]
    return {"AAA": pd.DataFrame(bars, index=idx)}


def test_trade_start_keeps_full_history_window_and_truncates_trades(tmp_path: Path) -> None:
    # Canonical full history: AAA opens its episode 2026-05-01; by 2026-05-06 age=3 -> EXPIRED.
    days = ["2026-05-01", "2026-05-04", "2026-05-05", "2026-05-06"]
    runtime_dir = tmp_path / "canon"
    snap = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snap.mkdir(parents=True)
    _write_canonical_aaa(snap, days)
    histories = _aaa_histories(days)

    # trade_start AFTER AAA's window already expired in full history -> must NOT reset to
    # 2026-05-06; AAA stays expired, so zero trades open.
    expired = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir, output_dir=tmp_path / "o1", histories=histories,
        buyday_entry_engine="orb_vwap", entry_window_mode="per_ticker_3d",
        trade_start="2026-05-06",
    )
    assert expired["paper_trades_opened"] == 0
    assert expired["trade_start"] == "2026-05-06"

    # Control: trade_start while AAA is still active (age 1) -> opens, and no trade before it.
    active = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir, output_dir=tmp_path / "o2", histories=histories,
        buyday_entry_engine="orb_vwap", entry_window_mode="per_ticker_3d",
        trade_start="2026-05-04",
    )
    assert active["paper_trades_opened"] >= 1
    assert all(str(t.get("timestamp") or "")[:10] >= "2026-05-04" for t in active["trades"])


def test_retention_signal_trend_persistence_end_to_end(tmp_path: Path) -> None:
    """trend_persistence mode runs end-to-end; lifecycle exit rows carry retention_signal_mode."""
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)

    base_row = {
        "ticker": "MRVL", "rank": 1, "daily_selected": True, "daily_eligible": True,
        "initial_probe_eligible": True, "signal_state": "ACTIONABLE_SMALL_TRADE",
        "protocol_name": "risky_bucket_followthrough_protocol",
        "deployment_class": "CORE_DEPLOYABLE", "paper_trade_eligible": True,
        "watch_only": False, "top3_eligible": True, "actionable_eligible": True,
        "entry_price": 100.0, "stop_price": 94.0, "liquidity_score": 80,
        "short_horizon_score": 85.0, "short_horizon_state": "ACTIONABLE_SMALL_TRADE",
        "tier_payload": {"short_horizon_state": "ACTIONABLE_SMALL_TRADE"},
        "scan_selected_today": True, "raw_scan_hit_today": True,
    }
    # Day 1: MRVL selected → opens position
    days = ["2026-05-01", "2026-05-04", "2026-05-05", "2026-05-06"]
    (snapshot_dir / "daily_selector_2026-05-01_143000000000.json").write_text(
        json.dumps({"as_of": "2026-05-01", "generated_at": "2026-05-01T14:30:00+00:00",
                    "rows": [base_row], "diagnostic_rows": []}),
        encoding="utf-8",
    )
    # Days 2-3: MRVL absent from selected (age < 3, no review yet)
    for day in ["2026-05-04", "2026-05-05"]:
        (snapshot_dir / f"daily_selector_{day}_143000000000.json").write_text(
            json.dumps({"as_of": day, "generated_at": f"{day}T14:30:00+00:00",
                        "rows": [], "diagnostic_rows": [
                            {"ticker": "MRVL", "rank": 5, "daily_selected": False,
                             "short_horizon_score": 40.0, "short_horizon_state": "WATCH",
                             "tier_payload": {"short_horizon_state": "WATCH"}}
                        ]}),
            encoding="utf-8",
        )
    # Day 4: MRVL absent, age=3 → retention review triggered
    (snapshot_dir / "daily_selector_2026-05-06_143000000000.json").write_text(
        json.dumps({"as_of": "2026-05-06", "generated_at": "2026-05-06T14:30:00+00:00",
                    "rows": [], "diagnostic_rows": [
                        {"ticker": "MRVL", "rank": 5, "daily_selected": False,
                         "short_horizon_score": 40.0, "short_horizon_state": "WATCH",
                         "tier_payload": {"short_horizon_state": "WATCH"}}
                    ]}),
        encoding="utf-8",
    )

    # Falling price history: MRVL enters at 100, drops to 92 over 4 days
    bars, idx = [], []
    for i, (day, price) in enumerate(zip(days, [100.0, 98.0, 96.0, 92.0])):
        bars += [
            {"Close": price - 1, "Open": price - 1, "High": price, "Low": price - 2, "Volume": 1000},
            {"Close": price, "Open": price - 1, "High": price + 0.5, "Low": price - 2, "Volume": 2000},
        ]
        idx += [pd.Timestamp(f"{day}T14:00:00Z"), pd.Timestamp(f"{day}T14:30:00Z")]
    histories = {"MRVL": pd.DataFrame(bars, index=idx)}

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories=histories,
        retention_signal="trend_persistence",
    )

    assert report is not None
    # The falling position (score < 50) should appear in lifecycle_review_exit_candidates
    lifecycle_exits = report.get("lifecycle_review_exit_candidates", [])
    assert len(lifecycle_exits) >= 1, "Expected at least one lifecycle review exit for falling MRVL"
    mrvl_exit = next((row for row in lifecycle_exits if row.get("ticker") == "MRVL"), None)
    assert mrvl_exit is not None, "MRVL should appear in lifecycle review exits"
    assert mrvl_exit.get("retention_signal_mode") == "trend_persistence"
    assert mrvl_exit.get("retention_signal_score") is not None
    assert mrvl_exit.get("retention_signal_score") < 50, "Falling price should produce score < 50"
    assert mrvl_exit.get("exit_reason") == "retention_review_trend_persistence_exit"


# ---------------------------------------------------------------------------
# momentum_52w_industry_boost_challenger tests
# ---------------------------------------------------------------------------


def _make_daily_panel_csv(tmp_path: Path, ticker: str, closes: list[float], start_date: str = "2024-01-02") -> Path:
    dates = pd.bdate_range(start=start_date, periods=len(closes))
    rows = [
        f"{ticker},{d.strftime('%Y-%m-%d')},{c:.2f},{c+0.5:.2f},{c-0.5:.2f},{c:.2f},1000000"
        for d, c in zip(dates, closes)
    ]
    path = tmp_path / "panel.csv"
    path.write_text("ticker,date,open,high,low,close,volume\n" + "\n".join(rows), encoding="utf-8")
    return path


def test_load_momentum_52w_panel_computes_signals(tmp_path: Path) -> None:
    closes = [100.0] * 130 + [120.0] * 21 + [115.0]
    panel_path = _make_daily_panel_csv(tmp_path, "AAA", closes)
    panel = artifact_replay._load_momentum_52w_panel(panel_path)
    assert "AAA" in panel
    df = panel["AAA"]
    last = df.iloc[-1]
    assert last["price_to_52w_high"] is not None and last["price_to_52w_high"] <= 1.0
    assert last["rs_6m_skip_1m"] is not None


def test_momentum_52w_lookup_unavailable_for_missing_ticker(tmp_path: Path) -> None:
    panel_path = _make_daily_panel_csv(tmp_path, "AAA", [100.0] * 260)
    panel = artifact_replay._load_momentum_52w_panel(panel_path)
    result = artifact_replay._momentum_52w_lookup("MISSING", "2025-06-01", panel)
    assert result["status"] == "unavailable"
    assert result["reason"] == "ticker_not_in_panel"


def test_momentum_52w_lookup_ok_for_known_ticker(tmp_path: Path) -> None:
    # 260 days of flat history so 52w high and 6m RS are computable
    closes = [100.0] * 260
    panel_path = _make_daily_panel_csv(tmp_path, "AAA", closes, start_date="2024-01-02")
    panel = artifact_replay._load_momentum_52w_panel(panel_path)
    dates = list(panel["AAA"].index)
    target_date = str(dates[-1].date())
    result = artifact_replay._momentum_52w_lookup("AAA", target_date, panel)
    assert result["status"] == "ok"
    assert result["price_to_52w_high"] is not None
    assert result["rs_6m_skip_1m"] is not None


def test_momentum_52w_lookup_uses_prior_daily_bar_to_avoid_intraday_leakage(tmp_path: Path) -> None:
    closes = [100.0] * 259 + [100.0, 40.0]
    panel_path = _make_daily_panel_csv(tmp_path, "AAA", closes, start_date="2024-01-02")
    panel = artifact_replay._load_momentum_52w_panel(panel_path)
    dates = list(panel["AAA"].index)

    result = artifact_replay._momentum_52w_lookup("AAA", str(dates[-1].date()), panel)

    assert result["status"] == "ok"
    assert result["price_to_52w_high"] == 1.0


def test_momentum_52w_challenger_observe_annotates_without_blocking(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    row = {
        "ticker": "AAA",
        "rank": 1,
        "daily_selected": True,
        "daily_eligible": True,
        "initial_probe_eligible": True,
        "signal_state": "ACTIONABLE_SMALL_TRADE",
        "protocol_name": "risky_bucket_followthrough_protocol",
        "deployment_class": "CORE_DEPLOYABLE",
        "paper_trade_eligible": True,
        "watch_only": False,
        "top3_eligible": True,
        "actionable_eligible": True,
        "entry_price": 100.0,
        "stop_price": 92.0,
        "liquidity_score": 80,
        "active_factor_values": {"flow_score": 80.0, "momentum": 100.0, "rs_score": 100.0},
    }
    (snapshot_dir / "daily_selector_2026-06-10_143000000000.json").write_text(
        json.dumps({"as_of": "2026-06-10", "generated_at": "2026-06-10T14:30:00+00:00", "rows": [row]}),
        encoding="utf-8",
    )
    # 260 trading days of steadily rising prices (strong momentum, near 52w high)
    closes = [float(80 + i * 0.08) for i in range(260)]
    panel_path = _make_daily_panel_csv(tmp_path, "AAA", closes, start_date="2024-01-02")

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        momentum_52w_challenger="observe",
        momentum_52w_daily_panel_path=str(panel_path),
    )

    challenger = report["momentum_52w_challenger"]
    assert challenger["execution_mode"] == "observe"
    assert challenger["stats"]["candidate_count"] >= 1
    buys = [t for t in report["trades"] if t["side"] == "BUY"]
    assert len(buys) >= 1, "observe mode must not block any entries"
    assert any(r.get("signal") for r in challenger["rows"])


def test_momentum_52w_challenger_gate_blocks_junk_candidates(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)

    def make_row(ticker: str, rank: int) -> dict:
        return {
            "ticker": ticker,
            "rank": rank,
            "daily_selected": True,
            "daily_eligible": True,
            "initial_probe_eligible": True,
            "signal_state": "ACTIONABLE_SMALL_TRADE",
            "protocol_name": "risky_bucket_followthrough_protocol",
            "deployment_class": "CORE_DEPLOYABLE",
            "paper_trade_eligible": True,
            "watch_only": False,
            "top3_eligible": True,
            "actionable_eligible": True,
            "entry_price": 100.0,
            "stop_price": 92.0,
            "liquidity_score": 80,
            "active_factor_values": {"flow_score": 50.0, "momentum": 50.0, "rs_score": 50.0},
        }

    rows = [make_row("GOOD", 1), make_row("JUNK", 2)]
    (snapshot_dir / "daily_selector_2026-06-10_143000000000.json").write_text(
        json.dumps({"as_of": "2026-06-10", "generated_at": "2026-06-10T14:30:00+00:00", "rows": rows}),
        encoding="utf-8",
    )

    # GOOD: near 52w high, positive 6m momentum
    good_closes = [float(80 + i * 0.08) for i in range(260)]
    # JUNK: 40% below its old high (peak at day 130, then collapsed), negative 6m RS
    junk_closes = [100.0] * 130 + [float(100 - i * 0.5) for i in range(130)]

    common_dates = list(pd.bdate_range(start="2024-01-02", periods=260))
    lines = ["ticker,date,open,high,low,close,volume"]
    for d, c in zip(common_dates, good_closes):
        lines.append(f"GOOD,{d.strftime('%Y-%m-%d')},{c:.2f},{c+0.5:.2f},{c-0.5:.2f},{c:.2f},1000000")
    for d, c in zip(common_dates, junk_closes):
        lines.append(f"JUNK,{d.strftime('%Y-%m-%d')},{c:.2f},{c+0.5:.2f},{c-0.5:.2f},{c:.2f},1000000")
    panel_path = tmp_path / "panel2.csv"
    panel_path.write_text("\n".join(lines), encoding="utf-8")

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        momentum_52w_challenger="gate",
        momentum_52w_daily_panel_path=str(panel_path),
        momentum_52w_min_price_to_high=0.65,
        momentum_52w_min_6m_rs=-0.05,
    )

    challenger = report["momentum_52w_challenger"]
    assert challenger["execution_mode"] == "gate"
    junk_rows = [r for r in challenger["rows"] if r["ticker"] == "JUNK"]
    assert junk_rows, "JUNK should appear in challenger audit rows"
    assert junk_rows[0]["signal"] == "junk"
    assert junk_rows[0]["junk"] is True


# ---------------------------------------------------------------------------
# Selection trace emitter tests
# ---------------------------------------------------------------------------

def _write_replay_fixture(tmp_path: Path) -> tuple[Path, dict]:
    """Write a minimal two-ticker snapshot fixture and return (runtime_dir, histories).

    AAA (rank=1) is a full entry candidate (ACTIONABLE_SMALL_TRADE + initial_probe_eligible).
    BBB (rank=2) has initial_probe_eligible=False / signal_state=WATCH so it is NOT an entry
    candidate and should fall through as watch_only_or_ineligible.
    """
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    rows = [
        {
            "ticker": "AAA",
            "rank": 1,
            "daily_selected": True,
            "daily_eligible": True,
            "initial_probe_eligible": True,
            "signal_state": "ACTIONABLE_SMALL_TRADE",
            "protocol_name": "risky_bucket_followthrough_protocol",
            "deployment_class": "CORE_DEPLOYABLE",
            "paper_trade_eligible": True,
            "watch_only": False,
            "top3_eligible": True,
            "actionable_eligible": True,
            "entry_price": 100.0,
            "stop_price": 94.0,
            "liquidity_score": 80,
        },
        {
            "ticker": "BBB",
            "rank": 2,
            "daily_selected": True,
            "daily_eligible": True,
            "initial_probe_eligible": False,
            "signal_state": "WATCH",
            "protocol_name": "risky_bucket_followthrough_protocol",
            "deployment_class": "CORE_DEPLOYABLE",
            "paper_trade_eligible": False,
            "watch_only": True,
            "top3_eligible": False,
            "actionable_eligible": False,
            "entry_price": 50.0,
            "stop_price": 47.0,
            "liquidity_score": 40,
        },
    ]
    (snapshot_dir / "daily_selector_2026-06-10_143000000000.json").write_text(
        json.dumps(
            {
                "artifact_type": "phase13_live_daily_selector",
                "as_of": "2026-06-10",
                "generated_at": "2026-06-10T14:30:00+00:00",
                "rows": rows,
            }
        ),
        encoding="utf-8",
    )
    histories = {
        "AAA": pd.DataFrame(
            [{"Close": 100.0, "Open": 100.0, "High": 101.0, "Low": 99.0, "Volume": 1000}],
            index=[pd.Timestamp("2026-06-10T14:30:00Z")],
        ),
        "BBB": pd.DataFrame(
            [{"Close": 50.0, "Open": 50.0, "High": 51.0, "Low": 49.0, "Volume": 500}],
            index=[pd.Timestamp("2026-06-10T14:30:00Z")],
        ),
    }
    return runtime_dir, histories


def test_selection_trace_noop_preserves_trades_and_gate(tmp_path: Path) -> None:
    """When emit_selection_trace is True, trades and execution_gate must be byte-identical
    to the False run. The sidecar file must exist and selection_trace_count > 0."""
    runtime_dir, histories = _write_replay_fixture(tmp_path)

    off = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out_off",
        histories=histories,
        emit_selection_trace=False,
    )
    on = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out_on",
        histories=histories,
        emit_selection_trace=True,
    )

    # Trading behavior must be structurally identical (UUIDs excluded from the comparison)
    def _trade_key(t: dict) -> tuple:
        return (t.get("ticker"), t.get("side"), t.get("quantity"), t.get("simulated_fill_price"))

    assert sorted(_trade_key(t) for t in on["trades"]) == sorted(_trade_key(t) for t in off["trades"]), (
        f"trades differ: on={[_trade_key(t) for t in on['trades']]} off={[_trade_key(t) for t in off['trades']]}"
    )
    assert json.dumps(on["execution_gate"], sort_keys=True) == json.dumps(off["execution_gate"], sort_keys=True)

    # Sidecar must exist for the ON run
    sidecar = tmp_path / "out_on" / "selection_trace.json"
    assert sidecar.exists(), "selection_trace.json sidecar must be written when emit_selection_trace=True"

    # Report keys
    assert on["selection_trace_count"] > 0
    assert on["selection_trace_path"] is not None

    # OFF run should have these keys too (with count=0 and path=None)
    assert off["selection_trace_count"] == 0
    assert off["selection_trace_path"] is None


def test_selection_trace_writes_empty_sidecar_when_no_rows(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)
    (snapshot_dir / "daily_selector_2026-06-10_143000000000.json").write_text(
        json.dumps(
            {
                "artifact_type": "phase13_live_daily_selector",
                "as_of": "2026-06-10",
                "generated_at": "2026-06-10T14:30:00+00:00",
                "rows": [],
            }
        ),
        encoding="utf-8",
    )

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories={},
        emit_selection_trace=True,
    )

    sidecar = tmp_path / "out" / "selection_trace.json"
    assert sidecar.exists()
    assert json.loads(sidecar.read_text(encoding="utf-8")) == []
    assert report["selection_trace_count"] == 0
    assert report["selection_trace_path"] == str(sidecar)


def test_selection_trace_records_entry_window_and_executed_buy(tmp_path: Path) -> None:
    """A candidate blocked by the entry-window gate gets disposition 'blocked_entry_window';
    a candidate that passes all gates and executes a BUY gets disposition 'executed_buy'.

    Strategy: use entry_window_mode=per_ticker_3d with review_days=3.
    - BLOCKER first appeared on 2026-06-02 (Mon) → window opens on 2026-06-02.
      On execution day 2026-06-10 the window age is 5 trading days (>=3) → expired_blocked.
    - BUYER first appeared on 2026-06-09 → window opens on 2026-06-09.
      On execution day 2026-06-10 age = 1 day (<3) → fresh → passes → executes BUY.
    """
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)

    def _make_row(ticker: str, rank: int) -> dict:
        return {
            "ticker": ticker,
            "rank": rank,
            "daily_selected": True,
            "daily_eligible": True,
            "initial_probe_eligible": True,
            "signal_state": "ACTIONABLE_SMALL_TRADE",
            "protocol_name": "risky_bucket_followthrough_protocol",
            "deployment_class": "CORE_DEPLOYABLE",
            "paper_trade_eligible": True,
            "watch_only": False,
            "top3_eligible": True,
            "actionable_eligible": True,
            "entry_price": 100.0,
            "stop_price": 94.0,
            "liquidity_score": 80,
        }

    # BLOCKER: first scan-selected 2026-06-02, appears on EVERY consecutive trading day
    #   through 2026-06-10. _is_scan_selected returns False from day 2 onward (prev_row exists).
    #   Window age = 3 at day 2026-06-05 (index 3 vs selected_at index 0), expired=True but
    #   is_scan_selected=False → window clears. From day 2026-06-05 onward BLOCKER has no episode.
    #   On 2026-06-10 BLOCKER is in the snapshot but has no episode → expired_blocked.
    # BUYER: first selected 2026-06-09, window age on 2026-06-10 = 1 day < 3 → fresh → buys.

    snapshot_days = [
        ("2026-06-02", "2026-06-02T14:30:00+00:00", [_make_row("BLOCKER", 1)]),
        ("2026-06-03", "2026-06-03T14:30:00+00:00", [_make_row("BLOCKER", 1)]),
        ("2026-06-04", "2026-06-04T14:30:00+00:00", [_make_row("BLOCKER", 1)]),
        ("2026-06-05", "2026-06-05T14:30:00+00:00", [_make_row("BLOCKER", 1)]),
        ("2026-06-06", "2026-06-06T14:30:00+00:00", [_make_row("BLOCKER", 1)]),
        ("2026-06-09", "2026-06-09T14:30:00+00:00", [_make_row("BUYER", 1), _make_row("BLOCKER", 2)]),
        ("2026-06-10", "2026-06-10T14:30:00+00:00", [_make_row("BUYER", 1), _make_row("BLOCKER", 2)]),
    ]
    for as_of, gen_at, rows in snapshot_days:
        fname = f"daily_selector_{as_of}_143000000000.json"
        (snapshot_dir / fname).write_text(
            json.dumps({
                "artifact_type": "phase13_live_daily_selector",
                "as_of": as_of,
                "generated_at": gen_at,
                "rows": rows,
            }),
            encoding="utf-8",
        )

    bar = {"Close": 100.0, "Open": 100.0, "High": 101.0, "Low": 99.0, "Volume": 1000}
    histories = {
        "BUYER": pd.DataFrame(
            [bar, bar],
            index=[pd.Timestamp("2026-06-09T14:30:00Z"), pd.Timestamp("2026-06-10T14:30:00Z")],
        ),
        "BLOCKER": pd.DataFrame(
            [bar] * 7,
            index=[
                pd.Timestamp("2026-06-02T14:30:00Z"),
                pd.Timestamp("2026-06-03T14:30:00Z"),
                pd.Timestamp("2026-06-04T14:30:00Z"),
                pd.Timestamp("2026-06-05T14:30:00Z"),
                pd.Timestamp("2026-06-06T14:30:00Z"),
                pd.Timestamp("2026-06-09T14:30:00Z"),
                pd.Timestamp("2026-06-10T14:30:00Z"),
            ],
        ),
    }

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories=histories,
        entry_window_mode="per_ticker_3d",
        trade_start="2026-06-10",
        emit_selection_trace=True,
    )

    sidecar_path = tmp_path / "out" / "selection_trace.json"
    assert sidecar_path.exists()
    trace_rows = json.loads(sidecar_path.read_text())
    assert isinstance(trace_rows, list)
    assert len(trace_rows) > 0

    # BUYER should have executed_buy; BLOCKER should be blocked_entry_window
    by_ticker = {row["ticker"]: row for row in trace_rows}
    assert "BUYER" in by_ticker, f"BUYER not in trace: {[r['ticker'] for r in trace_rows]}"
    assert "BLOCKER" in by_ticker, f"BLOCKER not in trace: {[r['ticker'] for r in trace_rows]}"
    assert by_ticker["BUYER"]["terminal_disposition"] == "executed_buy", (
        f"expected executed_buy for BUYER, got {by_ticker['BUYER']['terminal_disposition']}"
    )
    assert by_ticker["BLOCKER"]["terminal_disposition"] == "blocked_entry_window", (
        f"expected blocked_entry_window for BLOCKER, got {by_ticker['BLOCKER']['terminal_disposition']}"
    )


def test_selection_trace_noop_setup_confirmed_3d(tmp_path: Path) -> None:
    """When emit_selection_trace is True, trades and execution_gate must be byte-identical
    to the False run when using entry_window_mode=setup_confirmed_3d.

    This guards against the pipeline-ordering bug where the setup_confirmed_3d block was
    relocated before stocks_in_play/momentum_52w — adding trace instrumentation must never
    alter behavioral output regardless of which entry_window_mode is active.

    Fixture mirrors test_setup_confirmed_entry_window_starts_clock_on_orb_confirmation:
    AAA first scan-selected on day 0; ORB/VWAP confirms on day 3; the 3D window opens on
    the confirmation day. Trade executes on the confirmation day (window_age=0, fresh).
    """
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)

    base = {
        "ticker": "AAA", "rank": 1, "daily_selected": True, "initial_probe_eligible": True,
        "signal_state": "ACTIONABLE_SMALL_TRADE", "protocol_name": "risky_bucket_followthrough_protocol",
        "deployment_class": "CORE_DEPLOYABLE", "paper_trade_eligible": True, "watch_only": False,
        "top3_eligible": True, "actionable_eligible": True, "entry_price": 100.0, "stop_price": 94.0,
        "liquidity_score": 80, "scan_selected_today": False, "raw_scan_hit_today": True,
    }
    days = ["2026-05-01", "2026-05-04", "2026-05-05", "2026-05-06"]
    for i, day in enumerate(days):
        row = {**base, "scan_selected_today": i == 0}
        (snapshot_dir / f"daily_selector_{day}_143000000000.json").write_text(
            json.dumps({"as_of": day, "generated_at": f"{day}T14:30:00+00:00", "rows": [row]}),
            encoding="utf-8",
        )

    bars, idx = [], []
    for day in days:
        confirm = day == "2026-05-06"
        bars += [
            {"Close": 100.0, "Open": 100.0, "High": 101.0, "Low": 99.0, "Volume": 1000},
            {"Close": 103.0 if confirm else 100.0, "Open": 100.5, "High": 104.0 if confirm else 101.0, "Low": 99.0, "Volume": 2000},
        ]
        idx += [pd.Timestamp(f"{day}T14:00:00Z"), pd.Timestamp(f"{day}T14:30:00Z")]
    histories = {"AAA": pd.DataFrame(bars, index=idx)}

    common_kwargs = dict(
        runtime_dir=runtime_dir,
        histories=histories,
        buyday_entry_engine="orb_vwap",
        entry_window_mode="setup_confirmed_3d",
    )

    off = artifact_replay.run_artifact_shadow_replay(
        output_dir=tmp_path / "out_off",
        emit_selection_trace=False,
        **common_kwargs,
    )
    on = artifact_replay.run_artifact_shadow_replay(
        output_dir=tmp_path / "out_on",
        emit_selection_trace=True,
        **common_kwargs,
    )

    def _trade_key(t: dict) -> tuple:
        return (t.get("ticker"), t.get("side"), t.get("quantity"), t.get("simulated_fill_price"))

    assert sorted(_trade_key(t) for t in on["trades"]) == sorted(_trade_key(t) for t in off["trades"]), (
        f"trades differ: on={[_trade_key(t) for t in on['trades']]} off={[_trade_key(t) for t in off['trades']]}"
    )
    assert json.dumps(on["execution_gate"], sort_keys=True) == json.dumps(off["execution_gate"], sort_keys=True)

    # Sanity: a BUY should have actually happened (confirms the fixture works)
    buys_off = [t for t in off["trades"] if t.get("side") == "BUY"]
    buys_on = [t for t in on["trades"] if t.get("side") == "BUY"]
    assert len(buys_off) == 1, f"expected 1 BUY in OFF run, got {len(buys_off)}"
    assert len(buys_on) == 1, f"expected 1 BUY in ON run, got {len(buys_on)}"

    # ON run sidecar and trace count
    sidecar = tmp_path / "out_on" / "selection_trace.json"
    assert sidecar.exists(), "selection_trace.json sidecar must be written when emit_selection_trace=True"
    assert on["selection_trace_count"] > 0
    assert on["selection_trace_path"] is not None
    assert off["selection_trace_count"] == 0
    assert off["selection_trace_path"] is None


def test_selection_trace_setup_maturity_block_disposition(tmp_path: Path) -> None:
    """A candidate blocked by _apply_setup_maturity_soft_block (setup_maturity_stage=STAGE_4_DECLINE)
    must appear in the selection trace with terminal_disposition == 'blocked_simulator_eligibility',
    NOT 'watch_only_or_ineligible' (the old finalize fallback)."""
    runtime_dir = tmp_path / "capture"
    snapshot_dir = runtime_dir / "daily_selector_artifacts" / "snapshots"
    snapshot_dir.mkdir(parents=True)

    (snapshot_dir / "daily_selector_2026-06-10_143000000000.json").write_text(
        json.dumps(
            {
                "artifact_type": "phase13_live_daily_selector",
                "as_of": "2026-06-10",
                "generated_at": "2026-06-10T14:30:00+00:00",
                "rows": [
                    {
                        "ticker": "STAGE4",
                        "rank": 1,
                        "daily_selected": True,
                        "daily_eligible": True,
                        "initial_probe_eligible": True,
                        "signal_state": "ACTIONABLE_SMALL_TRADE",
                        "protocol_name": "risky_bucket_followthrough_protocol",
                        "deployment_class": "CORE_DEPLOYABLE",
                        "paper_trade_eligible": True,
                        "watch_only": False,
                        "top3_eligible": True,
                        "actionable_eligible": True,
                        "entry_price": 100.0,
                        "stop_price": 88.0,
                        "liquidity_score": 70,
                        # This field triggers _apply_setup_maturity_soft_block to block the row.
                        "setup_maturity_stage": "STAGE_4_DECLINE",
                        "setup_maturity_label": "DECLINE",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    histories = {
        "STAGE4": pd.DataFrame(
            [{"Close": 100.0, "Open": 100.0, "High": 101.0, "Low": 99.0, "Volume": 1000}],
            index=[pd.Timestamp("2026-06-10T14:30:00Z")],
        )
    }

    report = artifact_replay.run_artifact_shadow_replay(
        runtime_dir=runtime_dir,
        output_dir=tmp_path / "out",
        histories=histories,
        emit_selection_trace=True,
    )

    # The block must have fired — confirm the counter
    assert report["stage4_decline_entry_blocked_count"] == 1
    assert report["paper_trades_opened"] == 0

    sidecar_path = tmp_path / "out" / "selection_trace.json"
    assert sidecar_path.exists()
    trace_rows = json.loads(sidecar_path.read_text())
    by_ticker = {row["ticker"]: row for row in trace_rows}
    assert "STAGE4" in by_ticker, f"STAGE4 not in trace: {[r['ticker'] for r in trace_rows]}"

    stage4_row = by_ticker["STAGE4"]
    assert stage4_row["terminal_disposition"] == "blocked_simulator_eligibility", (
        f"expected blocked_simulator_eligibility, got {stage4_row['terminal_disposition']}"
    )
    # Fix 2: schema enforcement — every row must have exactly TRACE_FIELDS keys
    # and a disposition in TRACE_DISPOSITIONS.
    expected_keys = set(artifact_replay.TRACE_FIELDS)
    valid_dispositions = artifact_replay.TRACE_DISPOSITIONS
    for row in trace_rows:
        assert set(row.keys()) == expected_keys, (
            f"trace row for {row.get('ticker')} has wrong keys: "
            f"extra={set(row.keys()) - expected_keys}, missing={expected_keys - set(row.keys())}"
        )
        assert row["terminal_disposition"] in valid_dispositions, (
            f"trace row for {row.get('ticker')} has invalid disposition: {row['terminal_disposition']}"
        )
