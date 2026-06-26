from __future__ import annotations

import importlib.util
import sys
from datetime import date, timedelta
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import run_real_month_news_backtest as month_replay

_SPEC = importlib.util.spec_from_file_location(
    "run_production_workflow_replay",
    _SCRIPTS / "run_production_workflow_replay.py",
)
assert _SPEC and _SPEC.loader
replay = importlib.util.module_from_spec(_SPEC)
sys.modules["run_production_workflow_replay"] = replay
_SPEC.loader.exec_module(replay)


def _series(ticker_start: float, moves: list[float]) -> list:
    rows = []
    current = ticker_start
    start = date(2026, 1, 1)
    for idx, move in enumerate(moves):
        current *= 1 + move
        rows.append(
            replay.PricePoint(
                day=start + timedelta(days=idx),
                open=current,
                close=current,
                volume=1_000_000,
            )
        )
    return rows


def test_calibrated_regime_detects_slow_risk_off() -> None:
    qqq = _series(100, [0.001] * 90 + [-0.01] * 10)
    spy = _series(100, [0.0] * 100)
    weak = _series(100, [0.001] * 90 + [-0.012] * 10)
    price_series = {
        "QQQ": qqq,
        "SPY": spy,
        "XLK": weak,
        "SMH": weak,
        "IWM": weak,
        "XLV": spy,
        "ITA": spy,
    }

    result = replay._calibrated_regime(
        day=qqq[-1].day,
        benchmark="QQQ",
        price_series=price_series,
        rotation_groups={
            "AI Growth": {"rotation_score": 20},
            "Semis": {"rotation_score": 20},
        },
    )

    assert result["regime"] == replay.RISK_OFF
    assert result["risk_budget_multiplier"] == 0.4
    assert result["deployment_policy"] == "no_new_probe_except_survivor"


def test_failure_memory_blocks_repeated_bad_stops() -> None:
    gate = replay._ticker_failure_memory_gate(
        ticker="PLTR",
        day=date(2026, 6, 6),
        memory={
            "stop_count": 2,
            "alpha_values": [-0.08, -0.06],
            "last_stop_date": "2026-06-01",
            "thesis_failures": {},
        },
        candidate={
            "thesis": "PLTR:market_chatter:grade_A:entry_PROBE",
            "entry_state": "PROBE",
            "flow_gate": "watch",
            "agent_replay": {"event_gate": {"news_quality": "low"}},
        },
        price_series={},
        benchmark_series=[],
    )

    assert gate["memory_state"] == "ticker_penalty_box"
    assert gate["memory_action"] == "allow_reduced"
    assert gate["deployment_allowed"] is True
    assert gate["max_size_multiplier"] == 0.25


def test_strict_failure_memory_hard_blocks_recent_bad_ticker() -> None:
    gate = replay._ticker_failure_memory_gate(
        ticker="PLTR",
        day=date(2026, 6, 6),
        memory={
            "stop_count": 2,
            "alpha_values": [-0.08, -0.06],
            "last_stop_date": "2026-06-01",
            "thesis_failures": {},
        },
        candidate={
            "thesis": "PLTR:market_chatter:grade_A:entry_PROBE",
            "entry_state": "PROBE",
            "flow_gate": "watch",
            "agent_replay": {"event_gate": {"news_quality": "low"}},
        },
        price_series={},
        benchmark_series=[],
        strict_block=True,
    )

    assert gate["memory_state"] == "strict_ticker_block"
    assert gate["memory_action"] == "block"
    assert gate["deployment_allowed"] is False
    assert gate["max_size_multiplier"] == 0.0


def test_failure_memory_blocks_repeated_same_setup_without_reclaim() -> None:
    gate = replay._ticker_failure_memory_gate(
        ticker="PLTR",
        day=date(2026, 6, 6),
        memory={
            "stop_count": 2,
            "alpha_values": [-0.08, -0.06],
            "last_stop_date": "2026-06-01",
            "thesis_failures": {},
            "setup_failures": {"market_chatter:PROBE": 2},
        },
        candidate={
            "thesis": "PLTR:market_chatter:grade_A:entry_PROBE",
            "entry_state": "PROBE",
            "flow_gate": "watch",
            "agent_replay": {
                "event_gate": {
                    "event_type": "market_chatter",
                    "news_quality": "low",
                }
            },
        },
        price_series={},
        benchmark_series=[],
    )

    assert gate["memory_state"] == "setup_block"
    assert gate["memory_action"] == "block"
    assert gate["deployment_allowed"] is False
    assert gate["max_size_multiplier"] == 0.0


def test_failure_memory_allows_high_quality_probation_reclaim() -> None:
    gate = replay._ticker_failure_memory_gate(
        ticker="PLTR",
        day=date(2026, 6, 20),
        memory={
            "stop_count": 1,
            "alpha_values": [-0.04],
            "last_stop_date": "2026-06-01",
            "thesis_failures": {},
        },
        candidate={
            "thesis": "PLTR:official_filing:grade_A:entry_CONFIRMED",
            "entry_state": "CONFIRMED",
            "flow_gate": "probe_allowed",
            "agent_replay": {"event_gate": {"news_quality": "high"}},
        },
        price_series={},
        benchmark_series=[],
    )

    assert gate["memory_state"] == "reclaim"
    assert gate["memory_action"] == "allow_reduced"
    assert gate["deployment_allowed"] is True
    assert gate["max_size_multiplier"] == 0.75


def test_trade_diff_reports_removed_memory_entries() -> None:
    baseline = {
        "deployments": [
            {
                "action": "probe",
                "ticker": "QBTS",
                "date": "2026-01-02",
                "entry_date": "2026-01-03",
                "amount": 2000.0,
            },
            {
                "action": "probe",
                "ticker": "ALAB",
                "date": "2026-01-04",
                "entry_date": "2026-01-05",
                "amount": 2000.0,
            },
        ],
        "trades": [{"ticker": "QBTS"}, {"ticker": "ALAB"}],
    }
    variant = {
        "deployments": [
            {
                "action": "probe",
                "ticker": "ALAB",
                "date": "2026-01-04",
                "entry_date": "2026-01-05",
                "amount": 2000.0,
            }
        ],
        "blocked_deployments": [{"ticker": "QBTS"}],
        "trades": [{"ticker": "ALAB"}],
    }

    diff = replay._trade_diff_report(baseline, variant)

    assert diff["baseline_entries"] == 2
    assert diff["variant_entries"] == 1
    assert diff["removed_tickers"] == ["QBTS"]
    assert diff["blocked_but_not_removed_tickers"] == []


def test_trade_diff_reports_resized_entries() -> None:
    baseline = {
        "deployments": [
            {
                "action": "probe",
                "ticker": "QBTS",
                "date": "2026-01-02",
                "entry_date": "2026-01-03",
                "amount": 2000.0,
            }
        ],
        "trades": [],
    }
    variant = {
        "deployments": [
            {
                "action": "probe",
                "ticker": "QBTS",
                "date": "2026-01-02",
                "entry_date": "2026-01-03",
                "amount": 500.0,
                "memory_state": "ticker_penalty_box",
                "memory_action": "allow_reduced",
                "max_size_multiplier": 0.25,
            }
        ],
        "blocked_deployments": [],
        "trades": [],
    }

    diff = replay._trade_diff_report(baseline, variant)

    assert diff["removed_entry_count"] == 0
    assert diff["resized_entry_count"] == 1
    assert diff["total_amount_delta"] == -1500.0
    assert diff["resized_entries"][0]["ticker"] == "QBTS"


def test_failure_memory_world_model_conflict_hard_block() -> None:
    gate = replay._ticker_failure_memory_gate(
        ticker="PLTR",
        day=date(2026, 6, 6),
        memory={
            "stop_count": 0,
            "alpha_values": [],
            "last_stop_date": None,
            "thesis_failures": {},
            "setup_failures": {},
        },
        candidate={
            "thesis": "PLTR:market_chatter:grade_B:entry_PROBE",
            "entry_state": "PROBE",
            "flow_gate": "probe",
            "agent_replay": {"event_gate": {"news_quality": "low"}},
        },
        price_series={},
        benchmark_series=[],
        strict_block=True,
        enable_world_model_memory=True,
        world_memory={
            "conflict_level": "high",
            "active_negative_count": 2,
            "has_high_materiality_negative": True,
        },
    )

    assert gate["memory_state"] == "world_model_conflict_block"
    assert gate["memory_action"] == "block"
    assert gate["deployment_allowed"] is False
    assert gate["max_size_multiplier"] == 0.0


def test_failure_memory_world_model_conflict_watch() -> None:
    gate = replay._ticker_failure_memory_gate(
        ticker="PLTR",
        day=date(2026, 6, 6),
        memory={
            "stop_count": 0,
            "alpha_values": [],
            "last_stop_date": None,
            "thesis_failures": {},
            "setup_failures": {},
        },
        candidate={
            "thesis": "PLTR:market_chatter:grade_B:entry_PROBE",
            "entry_state": "PROBE",
            "flow_gate": "probe",
            "agent_replay": {"event_gate": {"news_quality": "low"}},
        },
        price_series={},
        benchmark_series=[],
        strict_block=False,
        enable_world_model_memory=True,
        world_memory={
            "conflict_level": "medium",
            "active_negative_count": 1,
            "has_high_materiality_negative": False,
        },
    )

    assert gate["memory_state"] == "world_model_conflict_soft"
    assert gate["memory_action"] == "allow_reduced"
    assert gate["deployment_allowed"] is True
    assert gate["max_size_multiplier"] == 0.5


def test_scorecard_alpha_reports_top1_top3_top5_top10() -> None:
    benchmark = _series(100, [0.0] * 40)
    price_series = {"QQQ": benchmark}
    rows = []
    for idx in range(10):
        ticker = f"T{idx}"
        price_series[ticker] = _series(100, [0.0] * 25 + [0.01 * (10 - idx)] * 15)
        rows.append(
            {
                "date": benchmark[25].day.isoformat(),
                "ticker": ticker,
                "score": 100 - idx,
            }
        )

    result = replay._scorecard_alpha(
        rows,
        price_series=price_series,
        benchmark_series=benchmark,
    )

    assert list(result) == ["top1", "top3", "top5", "top10"]
    assert result["top1"]["sample_size"] == 1
    assert result["top3"]["sample_size"] == 3
    assert result["top5"]["sample_size"] == 5
    assert result["top10"]["sample_size"] == 10


def test_replay_ranking_mode_allows_hybrid_and_nextgen_to_change_order() -> None:
    day = date(2026, 1, 20)
    benchmark = _series(100, [0.0] * 40)
    rows = [
        {
            "date": day.isoformat(),
            "ticker": "FLOW",
            "score": 88.0,
            "ranking_score": 88.0,
            "raw_score": 88.0,
            "quality_adjusted_score": 88.0,
            "grade": "B",
            "decision": "buy_probe",
            "entry_state": "CONFIRMED",
            "event_gate": "ok",
            "flow_gate": "probe_allowed",
            "news_count": 1,
            "rotation_alignment_score": 58.0,
            "rotation_alignment": {"score": 58.0, "state": "neutral_bucket"},
            "price_features": {"return_5d": 0.01, "return_21d": 0.02},
            "agent_replay": {
                "capital_flow": {
                    "score": 84.0,
                    "relative_strength_score": 86.0,
                    "components": {
                        "relative_strength": 86.0,
                        "volume_confirmation": 66.0,
                        "theme_rotation": 52.0,
                    },
                    "factors": {"sector_rotation": {"score": 52.0}},
                },
                "event_gate": {"event_type": "official_filing", "flow_gate": {"rank": 2}},
            },
        },
        {
            "date": day.isoformat(),
            "ticker": "MEM",
            "score": 84.0,
            "ranking_score": 84.0,
            "raw_score": 84.0,
            "quality_adjusted_score": 84.0,
            "grade": "A",
            "decision": "buy_probe",
            "entry_state": "CONFIRMED",
            "event_gate": "ok",
            "flow_gate": "probe_allowed",
            "news_count": 2,
            "rotation_alignment_score": 96.0,
            "rotation_alignment": {"score": 96.0, "state": "leader_aligned"},
            "price_features": {"return_5d": 0.03, "return_21d": 0.09},
            "agent_replay": {
                "capital_flow": {
                    "score": 68.0,
                    "relative_strength_score": 73.0,
                    "components": {
                        "relative_strength": 73.0,
                        "volume_confirmation": 72.0,
                        "theme_rotation": 90.0,
                    },
                    "factors": {"sector_rotation": {"score": 90.0}},
                },
                "event_gate": {"event_type": "official_filing", "flow_gate": {"rank": 2}},
            },
        },
    ]
    experience_patterns = {
        "Neutral|leader_aligned|96.0|None|top3|elite|0|probe_allowed|ok": {
            "sample_count": 12,
            "avg_alpha": 0.09,
            "win_rate": 0.75,
            "future_20d_alpha": 0.09,
            "alpha_sum": 1.08,
            "last_seen": "2026-01-10",
        }
    }
    world = {"market_regime": replay.NEUTRAL, "strongest_sector": "AI Growth"}

    legacy_rows = [dict(row) for row in rows]
    replay._apply_replay_ranking_mode(
        legacy_rows,
        day=day,
        world_snapshot=world,
        price_series={"QQQ": benchmark},
        benchmark="QQQ",
        experience_patterns=experience_patterns,
        ranking_mode=replay.RANKING_MODE_LEGACY,
    )
    hybrid_rows = [dict(row) for row in rows]
    replay._apply_replay_ranking_mode(
        hybrid_rows,
        day=day,
        world_snapshot=world,
        price_series={"QQQ": benchmark},
        benchmark="QQQ",
        experience_patterns=experience_patterns,
        ranking_mode=replay.RANKING_MODE_HYBRID,
    )
    nextgen_rows = [dict(row) for row in rows]
    replay._apply_replay_ranking_mode(
        nextgen_rows,
        day=day,
        world_snapshot=world,
        price_series={"QQQ": benchmark},
        benchmark="QQQ",
        experience_patterns=experience_patterns,
        ranking_mode=replay.RANKING_MODE_NEXTGEN,
    )

    legacy_top = sorted(
        legacy_rows,
        key=lambda row: replay._active_profit_sort_key(row, ranking_mode=replay.RANKING_MODE_LEGACY),
        reverse=True,
    )[0]["ticker"]
    hybrid_top = sorted(
        hybrid_rows,
        key=lambda row: replay._active_profit_sort_key(row, ranking_mode=replay.RANKING_MODE_HYBRID),
        reverse=True,
    )[0]["ticker"]
    nextgen_top = sorted(
        nextgen_rows,
        key=lambda row: replay._active_profit_sort_key(row, ranking_mode=replay.RANKING_MODE_NEXTGEN),
        reverse=True,
    )[0]["ticker"]

    assert legacy_top == "FLOW"
    assert hybrid_top == "MEM"
    assert nextgen_top == "MEM"
    assert hybrid_rows[1]["ranking_owner"] == "hybrid"
    assert nextgen_rows[1]["ranking_owner"] == "nextgen"


def test_disabled_memory_gate_cannot_change_baseline_sizing() -> None:
    raw_gate = {
        "ticker": "QBTS",
        "memory_state": "penalty_box",
        "deployment_allowed": False,
        "max_size_multiplier": 0.0,
        "reason": "Would block if enabled.",
    }

    gate = replay._effective_memory_gate(
        ticker="QBTS",
        raw_gate=raw_gate,
        enabled=False,
    )

    assert gate["memory_state"] == "disabled"
    assert gate["deployment_allowed"] is True
    assert gate["max_size_multiplier"] == 1.0


def test_deployment_rank_cap_does_not_override_construction_lane() -> None:
    cash_ref = {"cash": 100_000.0}
    positions = {}
    trades = []
    deployments = []
    blocked = []
    ticker_memory = replay.defaultdict(
        lambda: {
            "entry_count": 0,
            "stop_count": 0,
            "alpha_values": [],
            "return_values": [],
            "last_exit_date": None,
            "last_stop_date": None,
            "thesis_failures": replay.defaultdict(int),
            "setup_failures": replay.defaultdict(int),
        }
    )
    day = date(2026, 1, 5)
    price_series = {
        f"T{idx}": [
            replay.PricePoint(day=day, open=100.0, close=100.0, volume=1_000_000),
            replay.PricePoint(day=day + timedelta(days=1), open=100.0, close=100.0, volume=1_000_000),
        ]
        for idx in range(4)
    }
    benchmark_series = [
        replay.PricePoint(day=day, open=100.0, close=100.0, volume=1_000_000),
        replay.PricePoint(day=day + timedelta(days=1), open=100.0, close=100.0, volume=1_000_000),
    ]
    candidates = [
        {
            "ticker": f"T{idx}",
            "decision": "buy_probe",
            "score": 100 - idx,
            "grade": "A",
            "thesis": f"T{idx}:price_only:grade_A:entry_CONFIRMED",
            "entry_state": "CONFIRMED",
            "flow_gate": "probe_allowed",
            "agent_replay": {"event_gate": {"news_quality": "high"}},
        }
        for idx in range(4)
    ]

    replay._apply_portfolio_replay_day(
        day=day,
        top_candidates=candidates,
        ranking_mode="LEGACY",
        price_series=price_series,
        benchmark="QQQ",
        benchmark_series=benchmark_series,
        news_by_ticker={},
        exit_engine=replay.ExitEngine(replay.ExitEngineConfig()),
        cash_ref=cash_ref,
        positions=positions,
            trades=trades,
            deployments=deployments,
            blocked_deployments=blocked,
            risk_off_sizing_adjustments=[],
            shakeout_events=[],
        ticker_memory=ticker_memory,
        initial_cash=100_000.0,
        max_position_pct=0.02,
        world_snapshot={"regime_calibration": {"risk_budget_multiplier": 1.0}},
        deployment_rank_cap=1,
        strict_failure_memory_block=False,
        exit_mode="engine",
        catastrophic_stop_pct=0.20,
            risk_off_entry_filter=False,
            risk_off_downsize_multiplier=0.55,
            risk_off_weak_threshold=0.45,
            risk_off_allow_weak_multiplier=0.35,
            hard_stop_shakeout_guard=False,
            enable_failure_memory=False,
            enable_regime_calibration=True,
        )

    assert [row["ticker"] for row in deployments] == ["T0", "T1", "T2"]
    assert all(row["construction_lane"] == "top3" for row in deployments)
    assert list(positions) == ["T0", "T1", "T2"]


def test_portfolio_construction_focuses_replay_on_clear_top1() -> None:
    cash_ref = {"cash": 100_000.0}
    positions = {}
    trades = []
    deployments = []
    blocked = []
    ticker_memory = replay.defaultdict(
        lambda: {
            "entry_count": 0,
            "stop_count": 0,
            "alpha_values": [],
            "return_values": [],
            "last_exit_date": None,
            "last_stop_date": None,
            "thesis_failures": replay.defaultdict(int),
            "setup_failures": replay.defaultdict(int),
        }
    )
    day = date(2026, 1, 5)
    price_series = {
        f"T{idx}": [
            replay.PricePoint(day=day, open=100.0, close=100.0, volume=1_000_000),
            replay.PricePoint(day=day + timedelta(days=1), open=100.0, close=100.0, volume=1_000_000),
        ]
        for idx in range(3)
    }
    benchmark_series = [
        replay.PricePoint(day=day, open=100.0, close=100.0, volume=1_000_000),
        replay.PricePoint(day=day + timedelta(days=1), open=100.0, close=100.0, volume=1_000_000),
    ]
    candidates = [
        {
            "ticker": "T0",
            "decision": "buy_probe",
            "score": 95,
            "ranking_score": 95,
            "grade": "A",
            "thesis": "T0:price_only:grade_A:entry_CONFIRMED",
            "entry_state": "CONFIRMED",
            "flow_gate": "probe_allowed",
            "agent_replay": {"event_gate": {"news_quality": "high"}},
        },
        {
            "ticker": "T1",
            "decision": "buy_probe",
            "score": 86,
            "ranking_score": 86,
            "grade": "A",
            "thesis": "T1:price_only:grade_A:entry_CONFIRMED",
            "entry_state": "CONFIRMED",
            "flow_gate": "probe_allowed",
            "agent_replay": {"event_gate": {"news_quality": "high"}},
        },
        {
            "ticker": "T2",
            "decision": "buy_probe",
            "score": 82,
            "ranking_score": 82,
            "grade": "A",
            "thesis": "T2:price_only:grade_A:entry_CONFIRMED",
            "entry_state": "CONFIRMED",
            "flow_gate": "probe_allowed",
            "agent_replay": {"event_gate": {"news_quality": "high"}},
        },
    ]

    replay._apply_portfolio_replay_day(
        day=day,
        top_candidates=candidates,
        ranking_mode="LEGACY",
        price_series=price_series,
        benchmark="QQQ",
        benchmark_series=benchmark_series,
        news_by_ticker={},
        exit_engine=replay.ExitEngine(replay.ExitEngineConfig()),
        cash_ref=cash_ref,
        positions=positions,
        trades=trades,
        deployments=deployments,
        blocked_deployments=blocked,
        risk_off_sizing_adjustments=[],
        shakeout_events=[],
        ticker_memory=ticker_memory,
        initial_cash=100_000.0,
        max_position_pct=0.02,
        world_snapshot={"regime_calibration": {"risk_budget_multiplier": 1.0}},
        deployment_rank_cap=3,
        strict_failure_memory_block=False,
        exit_mode="engine",
        catastrophic_stop_pct=0.20,
        risk_off_entry_filter=False,
        risk_off_downsize_multiplier=0.55,
        risk_off_weak_threshold=0.45,
        risk_off_allow_weak_multiplier=0.35,
        hard_stop_shakeout_guard=False,
        enable_failure_memory=False,
        enable_regime_calibration=True,
    )

    # eligible_top3_equal_weight_v1: a clear top1 score gap no longer narrows
    # deployment — the whole eligible cluster (up to 3) trades equal weight.
    assert [row["ticker"] for row in deployments] == ["T0", "T1", "T2"]
    assert all(row["construction_lane"] == "top3" for row in deployments)


def test_portfolio_construction_mode_changes_replay_breadth() -> None:
    day = date(2026, 1, 5)
    price_series = {
        ticker: [
            replay.PricePoint(day=day, open=100.0, close=100.0, volume=1_000_000),
            replay.PricePoint(day=day + timedelta(days=1), open=101.0, close=101.0, volume=1_000_000),
        ]
        for ticker in ("T0", "T1", "T2", "T3", "T4")
    }
    benchmark_series = [
        replay.PricePoint(day=day, open=100.0, close=100.0, volume=1_000_000),
        replay.PricePoint(day=day + timedelta(days=1), open=100.0, close=100.0, volume=1_000_000),
    ]
    candidates = [
        {
            "ticker": "T0",
            "decision": "buy_probe",
            "score": 88,
            "ranking_score": 88,
            "grade": "A",
            "thesis": "T0:price_only:grade_A:entry_CONFIRMED",
            "entry_state": "CONFIRMED",
            "flow_gate": "probe_allowed",
            "agent_replay": {"event_gate": {"news_quality": "high"}},
        },
        {
            "ticker": "T1",
            "decision": "buy_probe",
            "score": 81,
            "ranking_score": 81,
            "grade": "A",
            "thesis": "T1:price_only:grade_A:entry_CONFIRMED",
            "entry_state": "CONFIRMED",
            "flow_gate": "probe_allowed",
            "agent_replay": {"event_gate": {"news_quality": "high"}},
        },
        {
            "ticker": "T2",
            "decision": "buy_probe",
            "score": 72,
            "ranking_score": 72,
            "grade": "A",
            "thesis": "T2:price_only:grade_A:entry_CONFIRMED",
            "entry_state": "CONFIRMED",
            "flow_gate": "probe_allowed",
            "agent_replay": {"event_gate": {"news_quality": "high"}},
        },
        {
            "ticker": "T3",
            "decision": "buy_probe",
            "score": 61,
            "ranking_score": 61,
            "grade": "A",
            "thesis": "T3:price_only:grade_A:entry_CONFIRMED",
            "entry_state": "CONFIRMED",
            "flow_gate": "probe_allowed",
            "agent_replay": {"event_gate": {"news_quality": "high"}},
        },
        {
            "ticker": "T4",
            "decision": "buy_probe",
            "score": 56,
            "ranking_score": 56,
            "grade": "A",
            "thesis": "T4:price_only:grade_A:entry_CONFIRMED",
            "entry_state": "CONFIRMED",
            "flow_gate": "probe_allowed",
            "agent_replay": {"event_gate": {"news_quality": "high"}},
        },
    ]

    def _run(mode: str) -> list[dict[str, Any]]:
        cash_ref = {"cash": 100_000.0}
        positions = {}
        deployments: list[dict[str, Any]] = []
        replay._apply_portfolio_replay_day(
            day=day,
            top_candidates=candidates,
            ranking_mode=mode,
            price_series=price_series,
            benchmark="QQQ",
            benchmark_series=benchmark_series,
            news_by_ticker={},
            exit_engine=replay.ExitEngine(replay.ExitEngineConfig()),
            cash_ref=cash_ref,
            positions=positions,
            trades=[],
            deployments=deployments,
            blocked_deployments=[],
            risk_off_sizing_adjustments=[],
            shakeout_events=[],
            ticker_memory=replay.defaultdict(
                lambda: {
                    "entry_count": 0,
                    "stop_count": 0,
                    "alpha_values": [],
                    "return_values": [],
                    "last_exit_date": None,
                    "last_stop_date": None,
                    "thesis_failures": replay.defaultdict(int),
                    "setup_failures": replay.defaultdict(int),
                }
            ),
            initial_cash=100_000.0,
            max_position_pct=0.02,
            world_snapshot={"regime_calibration": {"risk_budget_multiplier": 1.0}},
            deployment_rank_cap=1,
            strict_failure_memory_block=False,
            exit_mode="engine",
            catastrophic_stop_pct=0.20,
            risk_off_entry_filter=False,
            risk_off_downsize_multiplier=0.55,
            risk_off_weak_threshold=0.45,
            risk_off_allow_weak_multiplier=0.35,
            hard_stop_shakeout_guard=False,
            enable_failure_memory=False,
            enable_regime_calibration=True,
        )
        return deployments

    legacy = _run("LEGACY")
    nextgen = _run("NEXTGEN")

    # Ranking mode no longer changes breadth: every mode trades the eligible
    # cluster top3 equal weight under eligible_top3_equal_weight_v1.
    assert [row["ticker"] for row in legacy] == ["T0", "T1", "T2"]
    assert all(row["construction_lane"] == "top3" for row in legacy)
    assert [row["ticker"] for row in nextgen] == ["T0", "T1", "T2"]
    assert all(row["construction_lane"] == "top3" for row in nextgen)


def test_medium_quality_market_chatter_requires_stronger_flow_to_probe() -> None:
    gate = month_replay._event_entry_gate(  # noqa: SLF001
        {
            "price_features": {
                "return_5d": 0.022,
                "return_21d": 0.28,
                "volume_ratio_20d": 1.06,
            }
        },
        [
            {
                "event_type": "market_chatter",
                "collection_source": "google_news",
                "source": "google_news_rss",
                "title": "QBTS gains on quantum chatter",
                "summary": "Retail attention rises around quantum theme.",
            }
        ],
        {
            "score": 76.4,
            "verdict": "accumulation",
            "event_reaction_hard_block": False,
        },
        {"state": "CONFIRMED"},
    )

    assert gate["allowed"] is False
    assert gate["gate"] == "validate_first"
    assert "medium_quality_chatter_needs_stronger_flow" in gate["hard_blocks"]


def test_trade_attribution_reports_rank_and_loss_concentration() -> None:
    result = replay._trade_attribution_analysis(
        [
            {
                "ticker": "APP",
                "entry_date": "2026-01-01",
                "exit_date": "2026-01-03",
                "entry_rank": 1,
                "entry_reason": ["ranked_score=99"],
                "exit_reason": "Hard stop.",
                "exit_trigger": "hard_stop",
                "return_pct": -10.0,
                "alpha_pct": -12.0,
                "portfolio_contribution_pct": -0.004,
                "pnl": -400.0,
            },
            {
                "ticker": "AMD",
                "entry_date": "2026-01-04",
                "exit_date": "2026-01-20",
                "entry_rank": 1,
                "entry_reason": ["ranked_score=98"],
                "exit_reason": "Profit.",
                "exit_trigger": "profit_protection",
                "return_pct": 20.0,
                "alpha_pct": 15.0,
                "portfolio_contribution_pct": 0.008,
                "pnl": 800.0,
            },
        ]
    )

    loser = result["top_losing_trades"][0]
    assert loser["ticker"] == "APP"
    assert loser["entry_rank"] == 1
    assert loser["entry_reason"] == ["ranked_score=99"]
    assert result["top5_loss_share_of_total_trade_losses"] == 1.0


def test_relaxed_exit_policy_uses_wider_stops_and_slow_time_stop() -> None:
    engine = replay._exit_engine_for_policy(
        replay.ReplayPolicy(exit_mode="relaxed_engine")
    )

    assert engine.config.active_profit_stop_pct == 0.15
    assert engine.config.high_vol_stop_pct == 0.18
    assert engine.config.trailing_activation_return == 0.25
    assert engine.config.trailing_giveback_pct == 0.15
    assert engine.config.time_stop_days == 30
    assert engine.config.time_stop_min_return == 0.0
    assert engine.config.market_failure_sell_return == -0.08


def test_risk_off_entry_filter_downsizes_non_survivor_setup() -> None:
    gate = replay._risk_off_entry_gate(
        candidate={
            "grade": "A",
            "entry_state": "CONFIRMED",
            "flow_gate": "probe_allowed",
            "event_gate": "probe_allowed",
        },
        world_snapshot={"market_regime": replay.RISK_OFF},
        enabled=True,
    )

    assert gate["deployment_allowed"] is True
    assert gate["state"] == "risk_off_entry_downsize"
    assert gate["risk_off_action"] == "downsize"
    assert gate["max_size_multiplier"] == 0.55


def test_risk_off_entry_filter_keeps_strong_setup_full_size() -> None:
    gate = replay._risk_off_entry_gate(
        candidate={
            "grade": "A",
            "entry_state": "SCALE",
            "flow_gate": "probe_allowed",
            "event_gate": "probe_allowed",
        },
        world_snapshot={"market_regime": replay.RISK_OFF},
        enabled=True,
    )

    assert gate["deployment_allowed"] is True
    assert gate["state"] == "risk_off_survivor"
    assert gate["risk_off_action"] == "allow"
    assert gate["max_size_multiplier"] == 1.0


def test_risk_off_entry_filter_threshold_controls_weak_lane() -> None:
    gate = replay._risk_off_entry_gate(
        candidate={
            "grade": "A",
            "entry_state": "CONFIRMED",
            "flow_gate": "probe_allowed",
            "event_gate": "probe_allowed",
        },
        world_snapshot={"market_regime": replay.RISK_OFF},
        enabled=True,
        downsize_multiplier=0.80,
        weak_threshold=0.95,
    )

    assert gate["deployment_allowed"] is True
    assert gate["state"] == "risk_off_entry_allow_weak"
    assert gate["risk_off_action"] == "allow"
    assert gate["max_size_multiplier"] == 0.35
    assert gate["features"]["risk_off_weak_threshold"] == 0.95


def test_risk_off_entry_filter_allow_weak_multiplier_is_configurable() -> None:
    gate = replay._risk_off_entry_gate(
        candidate={
            "grade": "C",
            "entry_state": "PROBE",
            "flow_gate": "watch",
            "event_gate": "watch",
        },
        world_snapshot={"market_regime": replay.RISK_OFF},
        enabled=True,
        downsize_multiplier=0.55,
        weak_threshold=0.6,
        allow_weak_multiplier=0.50,
    )

    assert gate["deployment_allowed"] is True
    assert gate["state"] == "risk_off_entry_allow_weak"
    assert gate["risk_off_action"] == "allow"
    assert gate["max_size_multiplier"] == 0.5


def test_risk_off_entry_filter_handles_composite_quality_without_single_signal_domination() -> None:
    gate = replay._risk_off_entry_gate(
        candidate={
            "grade": "C",
            "entry_state": "PROBE",
            "flow_gate": "watch",
            "event_gate": "watch",
        },
        world_snapshot={"market_regime": replay.RISK_OFF},
        enabled=True,
        downsize_multiplier=0.55,
        weak_threshold=0.6,
    )

    assert gate["deployment_allowed"] is True
    assert gate["state"] == "risk_off_entry_allow_weak"
    assert gate["risk_off_action"] == "allow"
    assert gate["features"]["risk_off_quality_score"] < 0.6
    assert gate["features"]["risk_off_quality_score"] > 0.4


def test_risk_off_entry_filter_downsize_multiplier_is_configurable() -> None:
    gate = replay._risk_off_entry_gate(
        candidate={
            "grade": "A",
            "entry_state": "CONFIRMED",
            "flow_gate": "probe_allowed",
            "event_gate": "probe_allowed",
        },
        world_snapshot={"market_regime": replay.RISK_OFF},
        enabled=True,
        downsize_multiplier=0.42,
        weak_threshold=0.0,
    )

    assert gate["deployment_allowed"] is True
    assert gate["state"] == "risk_off_entry_downsize"
    assert gate["max_size_multiplier"] == 0.42
    assert gate["features"]["size_multiplier"] == 0.42


def test_exit_attribution_reports_future_alpha_by_trigger() -> None:
    start = date(2026, 1, 1)
    price_series = {
        "APP": [
            replay.PricePoint(day=start + timedelta(days=i), open=100 + i, close=100 + i, volume=1_000_000)
            for i in range(25)
        ]
    }
    benchmark = [
        replay.PricePoint(day=start + timedelta(days=i), open=100, close=100, volume=1_000_000)
        for i in range(25)
    ]

    result = replay._exit_attribution_analysis(
        [
            {
                "ticker": "APP",
                "exit_date": (start + timedelta(days=1)).isoformat(),
                "exit_trigger": "hard_stop",
                "exit_reason": "Stopped.",
                "entry_rank": 1,
            }
        ],
        price_series=price_series,
        benchmark_series=benchmark,
    )

    hard_stop = result["by_trigger"]["hard_stop"]
    assert hard_stop["exit_count"] == 1
    assert hard_stop["future_20d_alpha"]["mean_alpha"] > 0
    assert result["top_regret_exits"][0]["ticker"] == "APP"


def test_hard_stop_shakeout_classifier_identifies_high_quality_non_risk_off_stop() -> None:
    position = replay.ReplayPosition(
        ticker="ASTS",
        shares=1,
        entry_price=100,
        entry_date=date(2026, 1, 1),
        thesis="ASTS:market_chatter:grade_A:entry_CONFIRMED",
        event_type="market_chatter",
        news_quality="medium",
        entry_state="CONFIRMED",
        entry_rank=1,
        entry_reason=[],
        entry_grade="A",
        entry_score=12.0,
        flow_gate="probe_allowed",
        event_gate="probe_allowed",
    )

    result = replay._hard_stop_shakeout_classifier(
        position=position,
        decision={
            "evidence": {
                "current_return": -0.12,
                "peak_return": 0.12,
                "benchmark_5d_return": -0.01,
            }
        },
        world_snapshot={"market_regime": replay.NEUTRAL},
    )

    assert result["predicted_shakeout"] is True
    assert result["shakeout_score"] >= 70
    assert set(result["score_components"]) == {
        "sector_flow",
        "industry_rs",
        "relative_strength",
        "regime",
        "entry_rank",
        "flow_quality",
    }


def test_hard_stop_shakeout_classifier_rejects_risk_off_deep_loss() -> None:
    position = replay.ReplayPosition(
        ticker="APP",
        shares=1,
        entry_price=100,
        entry_date=date(2026, 1, 1),
        thesis="APP:market_chatter:grade_A:entry_CONFIRMED",
        event_type="market_chatter",
        news_quality="medium",
        entry_state="CONFIRMED",
        entry_rank=1,
        entry_reason=[],
        entry_grade="A",
        entry_score=12.0,
        flow_gate="probe_allowed",
        event_gate="probe_allowed",
    )

    result = replay._hard_stop_shakeout_classifier(
        position=position,
        decision={
            "evidence": {
                "current_return": -0.22,
                "peak_return": 0.0,
                "benchmark_5d_return": -0.04,
            }
        },
        world_snapshot={"market_regime": replay.RISK_OFF},
    )

    assert result["predicted_shakeout"] is False


def test_walk_forward_summary_names_worst_windows() -> None:
    summary = replay._walk_forward_summary([
        {
            "window_id": 1,
            "test_start": "2025-07-01",
            "test_end": "2025-09-30",
            "summary": {"return": 0.02, "max_drawdown": -0.01, "trades": 1, "blocked": 0, "top1_20d_alpha": 0.03},
        },
        {
            "window_id": 2,
            "test_start": "2025-10-01",
            "test_end": "2025-12-31",
            "summary": {"return": -0.04, "max_drawdown": -0.03, "trades": 2, "blocked": 1, "top1_20d_alpha": -0.05},
        },
    ])

    assert summary["positive_window_rate"] == 0.5
    assert summary["worst_window"]["window_id"] == 2
    assert summary["worst_drawdown_window"]["window_id"] == 2


def test_ranking_quality_penalizes_extended_rotation_mismatch() -> None:
    series = [
            replay.PricePoint(
                day=date(2026, 1, 1) + timedelta(days=idx),
                open=100 * (1.025 ** idx),
                close=100 * (1.025 ** idx),
                volume=1_000_000,
            )
        for idx in range(60)
    ]

    result = replay._ranking_quality_adjustment(
        ticker="HIMS",
        signal={"score": 12.0, "raw_score": 4.0},
        series=series,
        idx=59,
        flow={"score": 80},
        entry_result={"entry_score": 75},
        graded={"grade": "A"},
        event_gate={"allowed": True},
        world_snapshot={
            "strongest_sector": "AI Growth",
            "rotation_groups": {
                "AI Growth": {"rotation_score": 90},
                "Healthcare": {"rotation_score": 25},
            },
        },
    )

    assert result["ranking_score"] < 12.0
    assert result["extension_score"] >= 60
    assert result["rotation_alignment_score"] < 40
    assert "extended_move_penalty" in result["rules"]
    assert "rotation_alignment_penalty" in result["rules"]
    assert result["confidence_decomposition"]["extension"] < 0


def test_winner_loser_diagnostics_compare_rotation_and_extension() -> None:
    diagnostics = replay._winner_loser_diagnostics(
        winners=[
            {
                "20d_alpha": 0.08,
                "extension_score": 20,
                "rotation_alignment": {"score": 80},
                "event_gate": "probe_allowed",
                "grade": "A",
            }
        ],
        losers=[
            {
                "20d_alpha": -0.1,
                "extension_score": 70,
                "rotation_alignment": {"score": 25},
                "event_gate": "validate_first",
                "grade": "A",
            }
        ],
    )

    assert diagnostics["winners"]["rotation_aligned_rate"] == 1.0
    assert diagnostics["losers"]["rotation_aligned_rate"] == 0.0
    assert diagnostics["deltas_loser_minus_winner"]["avg_extension_score"] == 50.0


def test_top1_failure_reasons_prefer_decision_journal_fields() -> None:
    reasons = replay._top1_failure_reasons(
        {
            "grade": "A",
            "entry_state": "PROBE",
            "decision_reason_codes": ["rotation_lagging", "needs_validation", "cash_hold"],
            "factor_values": {
                "rotation_alignment": 20,
                "extension_score": 75,
                "capital_flow_score": 35,
            },
            "allowed_action_now": "validate_only",
        },
        {"market_regime": replay.RISK_OFF},
        -0.09,
    )

    assert "regime_risk_off_top1_failed" in reasons
    assert "rotation_leader_mismatch" in reasons
    assert "opportunity_event_gate_warning" in reasons
    assert "opportunity_flow_not_confirmed" in reasons
    assert "opportunity_chasing_extended_move" in reasons
    assert "ranking_overtrusted_high_grade_setup" in reasons


def test_top1_failure_attribution_returns_decision_journal_style_rows() -> None:
    day = date(2026, 1, 1)
    alab_series = [
        replay.PricePoint(day=day + timedelta(days=idx), open=100.0, close=100.0, volume=1_000_000)
        for idx in range(21)
    ]
    alab_series[-1] = replay.PricePoint(day=day + timedelta(days=20), open=90.0, close=90.0, volume=1_000_000)
    benchmark_series = [
        replay.PricePoint(day=day + timedelta(days=idx), open=100.0, close=100.0, volume=1_000_000)
        for idx in range(21)
    ]
    report = replay._top1_failure_attribution(
        [
            {
                "date": day.isoformat(),
                "ticker": "ALAB",
                "decision": "buy_probe",
                "score": 88,
                "grade": "A",
                "entry_state": "PROBE",
                "flow_gate": "probe_allowed",
                "event_gate": "probe_allowed",
                "rotation_alignment": {"score": 25},
                "extension_score": 72,
            }
        ],
        world_snapshots=[{"date": day.isoformat(), "market_regime": replay.RISK_OFF, "strongest_sector": "Defense"}],
        price_series={"ALAB": alab_series},
        benchmark_series=benchmark_series,
    )

    candidate = report["all_top_ranked_candidates"][0]
    assert report["agent"] == "decision_journal_style_replay"
    assert report["horizon"] == "20d"
    assert candidate["journal_id"] == f"replay-top1:{day.isoformat()}:ALAB"
    assert candidate["selection_status"] == "selected"
    assert candidate["future_20d_alpha"] < 0
    assert "rotation_leader_mismatch" in candidate["failure_reasons"]
    assert report["all_top1_candidates"][0]["journal_id"] == candidate["journal_id"]


def test_ranking_quality_shadow_audit_counts_switch_outcomes() -> None:
    price_series = {
        "RAW_LOSS": [
            replay.PricePoint(date(2026, 1, 1) + timedelta(days=idx), 100, 90 if idx == 20 else 100, 1_000_000)
            for idx in range(21)
        ],
        "QUALITY_WIN": [
            replay.PricePoint(date(2026, 1, 1) + timedelta(days=idx), 100, 110 if idx == 20 else 100, 1_000_000)
            for idx in range(21)
        ],
        "RAW_WIN": [
            replay.PricePoint(date(2026, 1, 2) + timedelta(days=idx), 100, 110 if idx == 20 else 100, 1_000_000)
            for idx in range(21)
        ],
        "QUALITY_LOSS": [
            replay.PricePoint(date(2026, 1, 2) + timedelta(days=idx), 100, 90 if idx == 20 else 100, 1_000_000)
            for idx in range(21)
        ],
    }
    benchmark = [
        replay.PricePoint(date(2026, 1, 1) + timedelta(days=idx), 100, 100, 1_000_000)
        for idx in range(22)
    ]
    rows = [
        {
            "date": "2026-01-01",
            "ticker": "RAW_LOSS",
            "score": 12,
            "raw_score": 12,
            "quality_adjusted_score": 8,
            "extension_score": 70,
            "rotation_alignment_score": 25,
            "rotation_alignment": {"state": "lagging_bucket", "score": 25},
            "ranking_quality_rules": ["extended_move_penalty"],
            "grade": "A",
            "event_gate": "probe_allowed",
        },
        {
            "date": "2026-01-01",
            "ticker": "QUALITY_WIN",
            "score": 11,
            "raw_score": 11,
            "quality_adjusted_score": 13,
            "extension_score": 20,
            "rotation_alignment_score": 80,
            "rotation_alignment": {"state": "constructive_bucket", "score": 80},
            "ranking_quality_rules": [],
            "grade": "A",
            "event_gate": "probe_allowed",
        },
        {
            "date": "2026-01-02",
            "ticker": "RAW_WIN",
            "score": 12,
            "raw_score": 12,
            "quality_adjusted_score": 8,
            "extension_score": 20,
            "rotation_alignment_score": 80,
            "rotation_alignment": {"state": "constructive_bucket", "score": 80},
            "ranking_quality_rules": [],
            "grade": "A",
            "event_gate": "probe_allowed",
        },
        {
            "date": "2026-01-02",
            "ticker": "QUALITY_LOSS",
            "score": 11,
            "raw_score": 11,
            "quality_adjusted_score": 13,
            "extension_score": 70,
            "rotation_alignment_score": 25,
            "rotation_alignment": {"state": "lagging_bucket", "score": 25},
            "ranking_quality_rules": ["extended_move_penalty"],
            "grade": "A",
            "event_gate": "probe_allowed",
        },
    ]

    audit = replay._ranking_quality_shadow_audit(
        rows,
        price_series=price_series,
        benchmark_series=benchmark,
    )

    assert audit["switch_count"] == 2
    assert audit["avoided_loss_count"] == 1
    assert audit["missed_winner_count"] == 1
    assert audit["raw_extension_bins"]["60_100"]["sample_size"] == 1
    assert audit["switch_attribution"]["by_classification"]["avoided_loss"]["switch_count"] == 1
    assert audit["winner_loser_profile_mining"]["by_extension_bin"]["60_100"]["loser_count"] == 1
    assert (
        audit["rotation_alignment_refinement"]["constructive_score_70"]["aligned"]["winner_count"]
        == 1
    )


def test_failure_memory_audit_emits_per_block_future_alpha() -> None:
    prices = {
        "APP": [
            replay.PricePoint(
                day=date(2026, 1, 1) + timedelta(days=idx),
                open=100 if idx < 20 else 90,
                close=100 if idx < 20 else 90,
                volume=1_000_000,
            )
            for idx in range(21)
        ],
    }
    benchmark = [
        replay.PricePoint(
            day=date(2026, 1, 1) + timedelta(days=idx),
            open=100,
            close=100,
            volume=1_000_000,
        )
        for idx in range(21)
    ]

    audit = replay._failure_memory_audit(
        [{"date": "2026-01-01", "ticker": "APP", "would_have_entry_date": "2026-01-01"}],
        price_series=prices,
        benchmark_series=benchmark,
    )

    row = audit["per_block_audit"][0]
    assert row["blocked"] is True
    assert row["future_20d_alpha"] == -0.1


def test_agent_v1_candidate_profile_freezes_current_policy() -> None:
    policy = replay._agent_v1_candidate_policy()

    assert policy.enable_regime_calibration is True
    assert policy.enable_failure_memory is True
    assert policy.deployment_rank_cap == 1
    assert policy.risk_off_entry_filter is True
    assert policy.risk_off_downsize_multiplier == 0.55
    assert policy.risk_off_weak_threshold == 0.45
    assert policy.risk_off_allow_weak_multiplier == 0.35
    assert policy.hard_stop_shakeout_guard is True
    assert policy.exit_mode == "engine"
    assert policy.use_ranking_quality_score is False


def test_walk_forward_windows_use_train_then_forward_test() -> None:
    windows = replay._walk_forward_windows(
        start_date=date(2025, 1, 1),
        end_date=date(2025, 12, 31),
        train_months=6,
        test_months=3,
        step_months=3,
    )

    assert windows == [
        {
            "train_start": "2025-01-01",
            "train_end": "2025-06-30",
            "test_start": "2025-07-01",
            "test_end": "2025-09-30",
        },
        {
            "train_start": "2025-04-01",
            "train_end": "2025-09-30",
            "test_start": "2025-10-01",
            "test_end": "2025-12-31",
        },
    ]


def test_holdout_split_locks_latest_date_slice() -> None:
    validation_end, holdout = replay._split_holdout_end(
        date(2025, 1, 1),
        date(2025, 12, 31),
        0.25,
    )

    assert validation_end == date(2025, 9, 30)
    assert holdout is not None
    assert holdout["holdout_start"] == "2025-10-01"
    assert holdout["holdout_end"] == "2025-12-31"
    assert holdout["locked"] is True


def test_audit_event_labels_map_earnings_and_guidance_from_direct_event() -> None:
    labels, meta = replay._audit_event_labels_for_row(
        {
            "ticker": "AVGO",
            "thesis": "AVGO:earnings:grade_A:entry_CONFIRMED",
            "agent_replay": {
                "event_gate": {
                    "event_type": "earnings",
                    "news_quality": "high",
                }
            },
            "audit_event_direct_events": [
                {
                    "event_type": "earnings",
                    "direction": "bullish",
                    "source_title": "Broadcom beats estimates and raises guidance",
                    "event_subtype": "earnings.beat_and_raise",
                }
            ],
        }
    )

    assert labels == ["Earnings Beat", "Guidance Raise"]
    assert meta["source"] == "direct_event_match"
    assert meta["confidence"] == "high"


def test_audit_event_labels_map_market_chatter_to_sector_momentum() -> None:
    labels, meta = replay._audit_event_labels_for_row(
        {
            "ticker": "IONQ",
            "thesis": "IONQ:market_chatter:grade_A:entry_CONFIRMED",
            "agent_replay": {
                "event_gate": {
                    "event_type": "market_chatter",
                    "news_quality": "medium",
                }
            },
        }
    )

    assert labels == ["Sector Momentum"]
    assert meta["source"] == "replay_event_type"
    assert meta["confidence"] == "medium"


def test_filter_candidates_by_allowed_event_labels_keeps_matching_rows() -> None:
    kept, audit = replay._filter_candidates_by_allowed_event_labels(
        [
            {
                "ticker": "AVGO",
                "thesis": "AVGO:earnings:grade_A:entry_CONFIRMED",
                "agent_replay": {"event_gate": {"event_type": "earnings"}},
                "audit_event_direct_events": [
                    {
                        "event_type": "earnings",
                        "direction": "bullish",
                        "source_title": "Broadcom beats estimates and raises guidance",
                    }
                ],
            },
            {
                "ticker": "MSFT",
                "thesis": "MSFT:price_only:grade_A:entry_CONFIRMED",
                "agent_replay": {"event_gate": {"event_type": "price_only"}},
            },
        ],
        allowed_labels={"Earnings Beat"},
        day=date(2025, 7, 31),
    )

    assert [row["ticker"] for row in kept] == ["AVGO"]
    assert audit["kept_count"] == 1
    assert audit["filtered_out_count"] == 1
    assert audit["allowed_labels"] == ["Earnings Beat"]
    assert audit["filtered_out"][0]["ticker"] == "MSFT"
