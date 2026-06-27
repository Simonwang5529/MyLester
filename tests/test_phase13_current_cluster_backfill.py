from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pandas as pd


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "build_phase13_current_cluster_backfill.py"
_SPEC = importlib.util.spec_from_file_location("build_phase13_current_cluster_backfill", _SCRIPT)
backfill = importlib.util.module_from_spec(_SPEC)
sys.modules["build_phase13_current_cluster_backfill"] = backfill
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(backfill)


def test_current_cluster_backfill_uses_fixed_pool_and_allows_rank4_first_cluster(tmp_path: Path) -> None:
    pool_path = tmp_path / "pool.json"
    pool_path.write_text(
        json.dumps(
            [
                {"ticker": "AAA", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False},
                {"ticker": "BBB", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False},
                {"ticker": "CCC", "universe_tier": "EXTENDED", "paper_trade_eligible": False, "watch_only": True},
                {"ticker": "DDD", "universe_tier": "EXTENDED", "paper_trade_eligible": False, "watch_only": True},
            ]
        ),
        encoding="utf-8",
    )
    index = pd.to_datetime(
        [
            "2026-06-05T13:30:00Z",
            "2026-06-08T13:30:00Z",
            "2026-06-09T13:30:00Z",
            "2026-06-10T13:30:00Z",
        ]
    )
    histories = {
        ticker: pd.DataFrame(
            [
                {"Open": 85.0, "High": 86.0, "Low": 84.0, "Close": 85.0, "Volume": 100_000},
                {"Open": 90.0, "High": 91.0, "Low": 89.0, "Close": 90.0, "Volume": 100_000},
                {"Open": 95.0, "High": 96.0, "Low": 94.0, "Close": 95.0, "Volume": 100_000},
                {"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 100_000},
            ],
            index=index,
        )
        for ticker, close in {"AAA": 110.0, "BBB": 109.5, "CCC": 109.0, "DDD": 108.5}.items()
    }

    report = backfill.build_current_cluster_backfill(
        start="2026-06-10",
        end="2026-06-10",
        pool_path=pool_path,
        output_dir=tmp_path / "out",
        histories=histories,
    )

    snapshots = sorted((tmp_path / "out" / "daily_selector_artifacts" / "snapshots").glob("daily_selector_2026-06-10_*.json"))
    assert report["source"] == "backfilled_phase13_current_cluster"
    assert report["pool_source"] == str(pool_path)
    assert report["unique_tickers"] == ["AAA", "BBB", "CCC", "DDD"]
    assert snapshots
    payload = json.loads(snapshots[0].read_text(encoding="utf-8"))
    rows = payload["rows"]
    assert {row["ticker"] for row in rows} == {"AAA", "BBB", "CCC", "DDD"}
    rank4 = [row for row in rows if row["rank"] == 4][0]
    assert rank4["first_cluster_flag"] is True
    assert rank4["selector_source"] == "backfilled_phase13_current_cluster"
    assert rank4["raw_signal_source"] == "backfilled_phase13_current_cluster"


def test_old_top3_backfill_scans_same_pool_but_only_selects_rank_top3(tmp_path: Path) -> None:
    pool_path = tmp_path / "pool.json"
    pool_path.write_text(
        json.dumps(
            [
                {"ticker": "AAA", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False},
                {"ticker": "BBB", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False},
                {"ticker": "CCC", "universe_tier": "EXTENDED", "paper_trade_eligible": False, "watch_only": True},
                {"ticker": "DDD", "universe_tier": "EXTENDED", "paper_trade_eligible": False, "watch_only": True},
            ]
        ),
        encoding="utf-8",
    )
    index = pd.to_datetime(
        [
            "2026-06-05T13:30:00Z",
            "2026-06-08T13:30:00Z",
            "2026-06-09T13:30:00Z",
            "2026-06-10T13:30:00Z",
        ]
    )
    histories = {
        ticker: pd.DataFrame(
            [
                {"Open": 85.0, "High": 86.0, "Low": 84.0, "Close": 85.0, "Volume": 100_000},
                {"Open": 90.0, "High": 91.0, "Low": 89.0, "Close": 90.0, "Volume": 100_000},
                {"Open": 95.0, "High": 96.0, "Low": 94.0, "Close": 95.0, "Volume": 100_000},
                {"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 100_000},
            ],
            index=index,
        )
        for ticker, close in {"AAA": 110.0, "BBB": 109.5, "CCC": 109.0, "DDD": 108.5}.items()
    }

    report = backfill.build_current_cluster_backfill(
        start="2026-06-10",
        end="2026-06-10",
        pool_path=pool_path,
        output_dir=tmp_path / "out",
        histories=histories,
        selector_mode="old_top3",
    )

    snapshots = sorted((tmp_path / "out" / "daily_selector_artifacts" / "snapshots").glob("daily_selector_2026-06-10_*.json"))
    payload = json.loads(snapshots[0].read_text(encoding="utf-8"))
    rows = payload["rows"]
    selected = [row for row in rows if row["daily_selected"]]
    rank4 = [row for row in rows if row["rank"] == 4][0]
    assert report["source"] == "backfilled_phase13_old_top3"
    assert [row["rank"] for row in selected] == [1, 2, 3]
    assert rank4["first_cluster_flag"] is False
    assert rank4["signal_state"] == "WATCH"
    assert rank4["selector_source"] == "backfilled_phase13_old_top3"


def test_phase12e_original_30m_backfill_uses_short_horizon_formula_and_caps_at_top3_actionable(tmp_path: Path) -> None:
    pool_path = tmp_path / "pool.json"
    pool_path.write_text(
        json.dumps(
            [
                {"ticker": "AAA", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False, "core_layer": "software"},
                {"ticker": "BBB", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False, "core_layer": "software"},
                {"ticker": "CCC", "universe_tier": "EXTENDED", "paper_trade_eligible": False, "watch_only": True, "core_layer": "software"},
                {"ticker": "DDD", "universe_tier": "EXTENDED", "paper_trade_eligible": False, "watch_only": True, "core_layer": "solar"},
            ]
        ),
        encoding="utf-8",
    )
    index = pd.to_datetime(
        [
            "2026-06-05T13:30:00Z",
            "2026-06-08T13:30:00Z",
            "2026-06-09T13:30:00Z",
            "2026-06-10T13:30:00Z",
        ]
    )
    histories = {
        ticker: pd.DataFrame(
            [
                {"Open": 85.0, "High": 86.0, "Low": 84.0, "Close": 85.0, "Volume": 100_000},
                {"Open": 90.0, "High": 91.0, "Low": 89.0, "Close": 90.0, "Volume": 100_000},
                {"Open": 95.0, "High": 96.0, "Low": 94.0, "Close": 95.0, "Volume": 100_000},
                {"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 100_000},
            ],
            index=index,
        )
        for ticker, close in {"AAA": 112.0, "BBB": 111.0, "CCC": 110.0, "DDD": 80.0}.items()
    }

    report = backfill.build_current_cluster_backfill(
        start="2026-06-10",
        end="2026-06-10",
        pool_path=pool_path,
        output_dir=tmp_path / "out",
        histories=histories,
        selector_mode="phase12e_original_30m",
    )

    snapshots = sorted((tmp_path / "out" / "daily_selector_artifacts" / "snapshots").glob("daily_selector_2026-06-10_*.json"))
    payload = json.loads(snapshots[0].read_text(encoding="utf-8"))
    rows = payload["rows"]
    selected = [row for row in rows if row["daily_selected"]]
    rejected = [row for row in rows if row["ticker"] == "DDD"][0]
    assert report["source"] == "backfilled_phase12e_original_30m"
    assert payload["selector_model"] == "phase12e_original_formula_30m_backfill"
    assert [row["rank"] for row in selected] == [1]
    assert all(row["signal_state"] == "ACTIONABLE_SMALL_TRADE" for row in selected)
    assert all(row["raw_signal_source"] == "phase12e_original_formula_30m" for row in selected)
    assert selected[0]["short_horizon_components"]["momentum_3d"] >= 55.0
    assert selected[0]["tier_payload"]["short_horizon_state"] == selected[0]["short_horizon_state"]
    assert selected[0]["unified_score_payload"]["short_horizon_score"] == selected[0]["short_horizon_score"]
    assert selected[0]["active_factor_values"]["momentum"] is not None
    assert isinstance(selected[0]["world_model_context"], dict)
    assert rows[2]["daily_selected"] is False
    assert rows[2]["signal_state"] != "ACTIONABLE_SMALL_TRADE"
    assert rejected["daily_selected"] is False
    assert rejected["signal_state"] != "ACTIONABLE_SMALL_TRADE"


def test_phase12e_original_3d_lock_keeps_rebalance_top3_for_three_trading_days(tmp_path: Path) -> None:
    pool_path = tmp_path / "pool.json"
    pool_path.write_text(
        json.dumps(
            [
                {"ticker": "AAA", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False, "core_layer": "software"},
                {"ticker": "BBB", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False, "core_layer": "software"},
                {"ticker": "CCC", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False, "core_layer": "software"},
                {"ticker": "DDD", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False, "core_layer": "software"},
            ]
        ),
        encoding="utf-8",
    )
    index = pd.to_datetime(
        [
            "2026-06-05T13:30:00Z",
            "2026-06-08T13:30:00Z",
            "2026-06-09T13:30:00Z",
            "2026-06-10T13:30:00Z",
            "2026-06-11T13:30:00Z",
        ]
    )
    histories = {
        "AAA": pd.DataFrame(
            [
                {"Open": 85.0, "High": 86.0, "Low": 84.0, "Close": 85.0, "Volume": 100_000},
                {"Open": 90.0, "High": 91.0, "Low": 89.0, "Close": 90.0, "Volume": 100_000},
                {"Open": 95.0, "High": 96.0, "Low": 94.0, "Close": 95.0, "Volume": 100_000},
                {"Open": 120.0, "High": 121.0, "Low": 119.0, "Close": 120.0, "Volume": 100_000},
                {"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 100_000},
            ],
            index=index,
        ),
        "BBB": pd.DataFrame(
            [
                {"Open": 85.0, "High": 86.0, "Low": 84.0, "Close": 85.0, "Volume": 100_000},
                {"Open": 90.0, "High": 91.0, "Low": 89.0, "Close": 90.0, "Volume": 100_000},
                {"Open": 95.0, "High": 96.0, "Low": 94.0, "Close": 95.0, "Volume": 100_000},
                {"Open": 119.0, "High": 120.0, "Low": 118.0, "Close": 119.0, "Volume": 100_000},
                {"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 100_000},
            ],
            index=index,
        ),
        "CCC": pd.DataFrame(
            [
                {"Open": 85.0, "High": 86.0, "Low": 84.0, "Close": 85.0, "Volume": 100_000},
                {"Open": 90.0, "High": 91.0, "Low": 89.0, "Close": 90.0, "Volume": 100_000},
                {"Open": 95.0, "High": 96.0, "Low": 94.0, "Close": 95.0, "Volume": 100_000},
                {"Open": 118.0, "High": 119.0, "Low": 117.0, "Close": 118.0, "Volume": 100_000},
                {"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 100_000},
            ],
            index=index,
        ),
        "DDD": pd.DataFrame(
            [
                {"Open": 85.0, "High": 86.0, "Low": 84.0, "Close": 85.0, "Volume": 100_000},
                {"Open": 90.0, "High": 91.0, "Low": 89.0, "Close": 90.0, "Volume": 100_000},
                {"Open": 95.0, "High": 96.0, "Low": 94.0, "Close": 95.0, "Volume": 100_000},
                {"Open": 80.0, "High": 81.0, "Low": 79.0, "Close": 80.0, "Volume": 100_000},
                {"Open": 140.0, "High": 141.0, "Low": 139.0, "Close": 140.0, "Volume": 100_000},
            ],
            index=index,
        ),
    }

    report = backfill.build_current_cluster_backfill(
        start="2026-06-10",
        end="2026-06-11",
        pool_path=pool_path,
        output_dir=tmp_path / "out",
        histories=histories,
        selector_mode="phase12e_original_3d_lock",
    )

    first_payload = json.loads(
        sorted((tmp_path / "out" / "daily_selector_artifacts" / "snapshots").glob("daily_selector_2026-06-10_*.json"))[0].read_text()
    )
    second_payload = json.loads(
        sorted((tmp_path / "out" / "daily_selector_artifacts" / "snapshots").glob("daily_selector_2026-06-11_*.json"))[0].read_text()
    )
    first_selected = [row["ticker"] for row in first_payload["rows"] if row["daily_selected"]]
    second_selected = [row["ticker"] for row in second_payload["rows"] if row["daily_selected"]]
    assert report["source"] == "backfilled_phase12e_original_3d_lock"
    assert first_payload["selector_model"] == "phase12e_original_formula_3d_lock_backfill"
    assert first_selected
    assert second_selected == first_selected
    assert "DDD" not in second_selected


def test_phase12e_original_candidate_window_daily_scan_adds_new_top3_and_retains_old_window(tmp_path: Path) -> None:
    pool_path = tmp_path / "pool.json"
    pool_path.write_text(
        json.dumps(
            [
                {"ticker": "AAA", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False, "core_layer": "software"},
                {"ticker": "BBB", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False, "core_layer": "software"},
                {"ticker": "CCC", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False, "core_layer": "software"},
                {"ticker": "DDD", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False, "core_layer": "software"},
            ]
        ),
        encoding="utf-8",
    )
    index = pd.to_datetime(
        [
            "2026-06-05T13:30:00Z",
            "2026-06-08T13:30:00Z",
            "2026-06-09T13:30:00Z",
            "2026-06-10T13:30:00Z",
            "2026-06-11T13:30:00Z",
        ]
    )
    base = [
        {"Open": 85.0, "High": 86.0, "Low": 84.0, "Close": 85.0, "Volume": 100_000},
        {"Open": 90.0, "High": 91.0, "Low": 89.0, "Close": 90.0, "Volume": 100_000},
        {"Open": 95.0, "High": 96.0, "Low": 94.0, "Close": 95.0, "Volume": 100_000},
    ]
    histories = {
        "AAA": pd.DataFrame(
            [*base, {"Open": 120.0, "High": 121.0, "Low": 119.0, "Close": 120.0, "Volume": 100_000}, {"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 100_000}],
            index=index,
        ),
        "BBB": pd.DataFrame(
            [*base, {"Open": 119.0, "High": 120.0, "Low": 118.0, "Close": 119.0, "Volume": 100_000}, {"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 100_000}],
            index=index,
        ),
        "CCC": pd.DataFrame(
            [*base, {"Open": 118.0, "High": 119.0, "Low": 117.0, "Close": 118.0, "Volume": 100_000}, {"Open": 100.0, "High": 101.0, "Low": 99.0, "Close": 100.0, "Volume": 100_000}],
            index=index,
        ),
        "DDD": pd.DataFrame(
            [*base, {"Open": 80.0, "High": 81.0, "Low": 79.0, "Close": 80.0, "Volume": 100_000}, {"Open": 140.0, "High": 141.0, "Low": 139.0, "Close": 140.0, "Volume": 100_000}],
            index=index,
        ),
    }

    report = backfill.build_current_cluster_backfill(
        start="2026-06-10",
        end="2026-06-11",
        pool_path=pool_path,
        output_dir=tmp_path / "out",
        histories=histories,
        selector_mode="phase12e_original_candidate_window",
    )

    first_payload = json.loads(
        sorted((tmp_path / "out" / "daily_selector_artifacts" / "snapshots").glob("daily_selector_2026-06-10_*.json"))[0].read_text()
    )
    second_payload = json.loads(
        sorted((tmp_path / "out" / "daily_selector_artifacts" / "snapshots").glob("daily_selector_2026-06-11_*.json"))[0].read_text()
    )
    first_selected = [row["ticker"] for row in first_payload["rows"] if row["daily_selected"]]
    second_selected = [row["ticker"] for row in second_payload["rows"] if row["daily_selected"]]

    assert report["source"] == "backfilled_phase12e_original_candidate_window"
    assert first_payload["selector_model"] == "phase12e_original_formula_candidate_window_backfill"
    assert first_selected == ["AAA"]
    assert "DDD" in second_selected
    assert "AAA" in second_selected


def test_phase12e_original_short_horizon_keeps_momentum_independent_from_rs() -> None:
    rows = [
        {
            "ticker": "AAA",
            "return_1d": -0.04,
            "return_3d": 0.10,
            "return_5d": 0.04,
            "return_21d": 0.06,
            "volume_ratio_20d": 1.5,
            "liquidity_score": 90.0,
            "intraday_volatility": 0.02,
            "universe_tier": "CORE",
            "core_layer": "software",
        },
        {
            "ticker": "BBB",
            "return_1d": 0.05,
            "return_3d": 0.10,
            "return_5d": 0.07,
            "return_21d": 0.08,
            "volume_ratio_20d": 1.5,
            "liquidity_score": 90.0,
            "intraday_volatility": 0.02,
            "universe_tier": "CORE",
            "core_layer": "software",
        },
        {
            "ticker": "CCC",
            "return_1d": 0.01,
            "return_3d": 0.02,
            "return_5d": 0.03,
            "return_21d": 0.03,
            "volume_ratio_20d": 1.5,
            "liquidity_score": 90.0,
            "intraday_volatility": 0.02,
            "universe_tier": "CORE",
            "core_layer": "software",
        },
    ]

    enriched = backfill._apply_phase12e_original_short_horizon(rows)
    aaa = next(row for row in enriched if row["ticker"] == "AAA")
    bbb = next(row for row in enriched if row["ticker"] == "BBB")

    assert aaa["active_factor_values"]["rs_score"] == bbb["active_factor_values"]["rs_score"]
    assert aaa["active_factor_values"]["momentum"] != bbb["active_factor_values"]["momentum"]


def test_phase12e_original_short_horizon_penalizes_unconfirmed_extension() -> None:
    rows = [
        {
            "ticker": "CHASE",
            "return_1d": 0.05,
            "return_3d": 0.18,
            "return_5d": 0.16,
            "return_21d": 0.42,
            "volume_ratio_20d": 0.9,
            "liquidity_score": 90.0,
            "intraday_volatility": 0.02,
            "universe_tier": "CORE",
            "core_layer": "software",
        },
        {
            "ticker": "CLEAN",
            "return_1d": 0.03,
            "return_3d": 0.12,
            "return_5d": 0.07,
            "return_21d": 0.16,
            "volume_ratio_20d": 1.8,
            "liquidity_score": 90.0,
            "intraday_volatility": 0.02,
            "universe_tier": "CORE",
            "core_layer": "software",
        },
        {
            "ticker": "BASE",
            "return_1d": 0.0,
            "return_3d": 0.02,
            "return_5d": 0.02,
            "return_21d": 0.05,
            "volume_ratio_20d": 1.0,
            "liquidity_score": 90.0,
            "intraday_volatility": 0.02,
            "universe_tier": "CORE",
            "core_layer": "software",
        },
    ]

    enriched = backfill._apply_phase12e_original_short_horizon(rows)
    chase = next(row for row in enriched if row["ticker"] == "CHASE")
    clean = next(row for row in enriched if row["ticker"] == "CLEAN")

    assert chase["phase12e_formula_inputs"]["chasing_penalty_bucket"] == "severe_21d_extension_no_volume"
    assert chase["active_factor_values"]["extension_score"] > clean["active_factor_values"]["extension_score"]
    assert chase["active_factor_values"]["extension_penalty"] > 0
    assert chase["unified_score_payload"]["ranking_score"] < clean["unified_score_payload"]["ranking_score"]
    assert chase["short_horizon_score"] < clean["short_horizon_score"]


def test_phase12e_topn_candidate_window_mode_builds_artifacts_with_provenance(tmp_path: Path) -> None:
    pool_path = tmp_path / "pool.json"
    pool_path.write_text(
        json.dumps(
            [
                {"ticker": "AAA", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False, "core_layer": "software"},
                {"ticker": "BBB", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False, "core_layer": "software"},
                {"ticker": "CCC", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False, "core_layer": "software"},
                {"ticker": "DDD", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False, "core_layer": "software"},
            ]
        ),
        encoding="utf-8",
    )
    index = pd.to_datetime(
        ["2026-06-05T13:30:00Z", "2026-06-08T13:30:00Z", "2026-06-09T13:30:00Z", "2026-06-10T13:30:00Z", "2026-06-11T13:30:00Z"]
    )
    base = [
        {"Open": 85.0, "High": 86.0, "Low": 84.0, "Close": 85.0, "Volume": 100_000},
        {"Open": 90.0, "High": 91.0, "Low": 89.0, "Close": 90.0, "Volume": 100_000},
        {"Open": 95.0, "High": 96.0, "Low": 94.0, "Close": 95.0, "Volume": 100_000},
    ]
    histories = {
        t: pd.DataFrame(
            [*base, {"Open": c, "High": c + 1, "Low": c - 1, "Close": c, "Volume": 100_000}, {"Open": c + 5, "High": c + 6, "Low": c + 4, "Close": c + 5, "Volume": 100_000}],
            index=index,
        )
        for t, c in {"AAA": 120.0, "BBB": 119.0, "CCC": 118.0, "DDD": 117.0}.items()
    }

    report = backfill.build_current_cluster_backfill(
        start="2026-06-10",
        end="2026-06-11",
        pool_path=pool_path,
        output_dir=tmp_path / "out",
        histories=histories,
        selector_mode="phase12e_topn_candidate_window",
    )

    assert report["source"] == "backfilled_phase12e_topn_candidate_window"
    snapshots = list((tmp_path / "out" / "daily_selector_artifacts" / "snapshots").glob("daily_selector_2026-06-10_*.json"))
    assert snapshots, "topn candidate window mode should emit daily selector snapshots"
    payload = json.loads(sorted(snapshots)[0].read_text())
    assert payload["selector_model"] == "phase12e_top15_candidate_window_backfill"


def test_phase12e_topn_candidate_window_emits_episode_scan_fields_without_daily_reset(tmp_path: Path) -> None:
    pool_path = tmp_path / "pool.json"
    pool_path.write_text(
        json.dumps(
            [
                {"ticker": "AAA", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False, "core_layer": "software"},
                {"ticker": "BBB", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False, "core_layer": "software"},
                {"ticker": "CCC", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False, "core_layer": "software"},
                {"ticker": "DDD", "universe_tier": "CORE", "paper_trade_eligible": True, "watch_only": False, "core_layer": "software"},
            ]
        ),
        encoding="utf-8",
    )
    index = pd.to_datetime(
        [
            "2026-06-05T13:30:00Z",
            "2026-06-08T13:30:00Z",
            "2026-06-09T13:30:00Z",
            "2026-06-10T13:30:00Z",
            "2026-06-11T13:30:00Z",
            "2026-06-12T13:30:00Z",
            "2026-06-15T13:30:00Z",
        ]
    )
    histories = {
        ticker: pd.DataFrame(
            [
                {"Open": close - 30, "High": close - 29, "Low": close - 31, "Close": close - 30, "Volume": 100_000},
                {"Open": close - 25, "High": close - 24, "Low": close - 26, "Close": close - 25, "Volume": 100_000},
                {"Open": close - 20, "High": close - 19, "Low": close - 21, "Close": close - 20, "Volume": 100_000},
                {"Open": close - 15, "High": close - 14, "Low": close - 16, "Close": close - 15, "Volume": 100_000},
                {"Open": close - 10, "High": close - 9, "Low": close - 11, "Close": close - 10, "Volume": 100_000},
                {"Open": close - 5, "High": close - 4, "Low": close - 6, "Close": close - 5, "Volume": 100_000},
                {"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 100_000},
            ],
            index=index,
        )
        for ticker, close in {"AAA": 140.0, "BBB": 139.0, "CCC": 138.0, "DDD": 137.0}.items()
    }

    backfill.build_current_cluster_backfill(
        start="2026-06-10",
        end="2026-06-15",
        pool_path=pool_path,
        output_dir=tmp_path / "out",
        histories=histories,
        selector_mode="phase12e_topn_candidate_window",
    )

    def first_row(day: str, ticker: str) -> dict:
        snapshots = sorted((tmp_path / "out" / "daily_selector_artifacts" / "snapshots").glob(f"daily_selector_{day}_*.json"))
        assert snapshots, day
        rows = json.loads(snapshots[0].read_text(encoding="utf-8"))["rows"]
        return next(row for row in rows if row["ticker"] == ticker)

    day0 = first_row("2026-06-10", "AAA")
    day1 = first_row("2026-06-11", "AAA")
    day2 = first_row("2026-06-12", "AAA")
    day3 = first_row("2026-06-15", "AAA")

    assert day0["raw_scan_hit_today"] is True
    assert day0["scan_selected_today"] is True
    assert day1["raw_scan_hit_today"] is True
    assert day1["scan_selected_today"] is False
    assert day2["raw_scan_hit_today"] is True
    assert day2["scan_selected_today"] is False
    assert day3["raw_scan_hit_today"] is True
    assert day3["scan_selected_today"] is True


def test_phase12e_topn_candidate_window_uses_ranked_candidates_not_top3_signal_state() -> None:
    rows = [
        {"ticker": "AAA", "rank": 1, "short_horizon_state": "ACTIONABLE_SMALL_TRADE", "signal_state": "ACTIONABLE_SMALL_TRADE"},
        {"ticker": "BBB", "rank": 2, "short_horizon_state": "ACTIONABLE_SMALL_TRADE", "signal_state": "ACTIONABLE_SMALL_TRADE"},
        {"ticker": "CCC", "rank": 3, "short_horizon_state": "ACTIONABLE_SMALL_TRADE", "signal_state": "ACTIONABLE_SMALL_TRADE"},
        {"ticker": "DDD", "rank": 4, "short_horizon_state": "WATCH", "signal_state": "WATCH"},
        {"ticker": "EEE", "rank": 5, "short_horizon_state": "IGNORE", "signal_state": "WATCH"},
        {"ticker": "BAD", "rank": 6, "short_horizon_state": "IGNORE", "signal_state": "ACTIONABLE_SMALL_TRADE"},
    ]

    selected = backfill._topn_candidate_window_symbols(rows, n=5)

    assert selected == ["AAA", "BBB", "CCC", "DDD", "EEE"]
