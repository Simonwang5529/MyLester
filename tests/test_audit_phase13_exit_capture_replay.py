from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

_SPEC = importlib.util.spec_from_file_location(
    "audit_phase13_exit_capture_replay",
    _SCRIPTS / "audit_phase13_exit_capture_replay.py",
)
assert _SPEC and _SPEC.loader
script = importlib.util.module_from_spec(_SPEC)
sys.modules["audit_phase13_exit_capture_replay"] = script
_SPEC.loader.exec_module(script)


def test_build_exit_capture_audit_matches_replay_exit_reviews() -> None:
    payload = {
        "trades": [
            {
                "ticker": "AAA",
                "side": "BUY",
                "entry_date": "2026-05-01",
                "paper_trade_id": "entry-aaa",
                "simulated_fill_price": 100.0,
                "quantity": 10,
            },
            {
                "ticker": "AAA",
                "side": "SELL",
                "entry_date": "2026-05-01",
                "exit_date": "2026-05-05",
                "exit_trigger": "trailing_stop",
                "exit_decision": "sell",
                "simulated_fill_price": 90.0,
                "realized_return": -0.1,
                "matched_entry_trade_id": "entry-aaa",
                "paper_trade_id": "exit-aaa",
            },
            {
                "ticker": "BBB",
                "side": "BUY",
                "entry_date": "2026-05-02",
                "paper_trade_id": "entry-bbb",
                "simulated_fill_price": 100.0,
                "quantity": 8,
            },
            {
                "ticker": "BBB",
                "side": "SELL",
                "entry_date": "2026-05-02",
                "exit_date": "2026-05-06",
                "exit_trigger": "profit_protection",
                "exit_decision": "trim",
                "exit_size_pct": 0.5,
                "quantity": 8,
                "simulated_fill_price": 119.0,
                "realized_return": 0.19,
                "matched_entry_trade_id": "entry-bbb",
                "paper_trade_id": "trim-bbb",
            },
        ],
        "exit_engine_open_position_reviews": [
            {
                "ticker": "AAA",
                "entry_date": "2026-05-01",
                "current_price": 90.1,
                "evidence": {"peak_price": 100.0},
            },
            {
                "ticker": "BBB",
                "entry_date": "2026-05-02",
                "current_price": 119.2,
                "evidence": {"peak_price": 120.0},
            },
        ],
    }

    audit = script.build_exit_capture_audit(payload, source_report="fixture.json")

    assert audit["available"] is True
    assert audit["sell_event_count"] == 2
    assert audit["audited_event_count"] == 2
    assert audit["coverage_rate"] == 1.0
    assert audit["summary"]["median"] == 0.945833
    assert audit["by_trigger"]["trailing_stop"]["median"] == 0.9
    assert audit["by_trigger"]["profit_protection"]["median"] == 0.991667
    assert audit["rows"][0]["source"] == "replay_exit_review_last_match"
    assert audit["profit_trim_runner_audit"]["trim_count"] == 1
    assert audit["profit_trim_runner_audit"]["ledger_semantics_warning_count"] == 1
    trim_row = audit["profit_trim_runner_audit"]["rows"][0]
    assert trim_row["expected_trim_quantity"] == 4
    assert trim_row["recorded_sell_quantity"] == 8
    assert trim_row["residual_pct_after_expected_trim"] == 0.5
    assert trim_row["ledger_semantics_warning"] is True


def test_build_exit_capture_audit_reports_missing_peak_coverage() -> None:
    payload = {
        "trades": [
            {
                "ticker": "AAA",
                "side": "BUY",
                "entry_date": "2026-05-01",
                "paper_trade_id": "entry-aaa",
                "simulated_fill_price": 100.0,
                "quantity": 10,
                "rank": 1,
                "score": 91.5,
                "universe_tier": "CORE",
                "deployment_class": "CORE_DEPLOYABLE",
                "execution_tier": "initial_probe",
                "stop_price": 85.0,
            },
            {
                "ticker": "AAA",
                "side": "SELL",
                "entry_date": "2026-05-01",
                "exit_trigger": "hard_stop",
                "simulated_fill_price": 80.0,
            }
        ],
        "exit_engine_open_position_reviews": [],
    }

    audit = script.build_exit_capture_audit(payload)

    assert audit["sell_event_count"] == 1
    assert audit["audited_event_count"] == 0
    assert audit["missing_event_count"] == 1
    assert audit["coverage_rate"] == 0.0
    assert audit["missing_rows"][0]["reason"] == "missing_exit_price_or_peak_price"


def test_build_exit_capture_audit_adds_hard_stop_review() -> None:
    payload = {
        "trades": [
            {
                "ticker": "AAA",
                "side": "BUY",
                "entry_date": "2026-05-01",
                "paper_trade_id": "entry-aaa",
                "simulated_fill_price": 100.0,
                "quantity": 10,
                "rank": 1,
                "score": 91.5,
                "universe_tier": "CORE",
                "deployment_class": "CORE_DEPLOYABLE",
                "execution_tier": "initial_probe",
                "stop_price": 85.0,
            },
            {
                "ticker": "AAA",
                "side": "SELL",
                "entry_date": "2026-05-01",
                "exit_date": "2026-05-03",
                "exit_trigger": "hard_stop",
                "exit_decision": "sell",
                "simulated_fill_price": 75.0,
                "realized_return": -0.25,
                "entry_fill_price": 100.0,
                "matched_entry_trade_id": "entry-aaa",
                "paper_trade_id": "exit-aaa",
            },
            {
                "ticker": "CCC",
                "side": "BUY",
                "entry_date": "2026-05-02",
                "paper_trade_id": "entry-ccc",
                "simulated_fill_price": 100.0,
                "quantity": 5,
                "rank": 4,
                "score": 88.0,
                "universe_tier": "EXTENDED",
                "deployment_class": "EXTENDED_ALPHA_QUALIFIED",
                "execution_tier": "initial_probe",
                "stop_price": 80.0,
            },
            {
                "ticker": "CCC",
                "side": "SELL",
                "entry_date": "2026-05-02",
                "exit_date": "2026-05-06",
                "exit_trigger": "hard_stop",
                "exit_decision": "sell",
                "simulated_fill_price": 90.0,
                "realized_return": -0.1,
                "entry_fill_price": 100.0,
                "matched_entry_trade_id": "entry-ccc",
                "paper_trade_id": "exit-ccc",
            },
            {
                "ticker": "DDD",
                "side": "BUY",
                "entry_date": "2026-05-03",
                "paper_trade_id": "entry-ddd",
                "simulated_fill_price": 100.0,
                "quantity": 6,
                "score": 94.0,
                "stop_price": 90.0,
                "universe_tier": "CORE",
                "deployment_class": "CORE_DEPLOYABLE",
            },
            {
                "ticker": "DDD",
                "side": "SELL",
                "entry_date": "2026-05-03",
                "exit_date": "2026-05-08",
                "exit_trigger": "profit_protection",
                "exit_decision": "trim",
                "simulated_fill_price": 118.0,
                "realized_return": 0.18,
                "entry_fill_price": 100.0,
                "matched_entry_trade_id": "entry-ddd",
                "paper_trade_id": "exit-ddd",
            },
            {
                "ticker": "BBB",
                "side": "BUY",
                "entry_date": "2026-05-02",
                "paper_trade_id": "entry-bbb",
                "simulated_fill_price": 100.0,
                "score": 70.0,
                "stop_price": 95.0,
                "universe_tier": "CORE",
                "deployment_class": "CORE_DEPLOYABLE",
            },
            {
                "ticker": "BBB",
                "side": "SELL",
                "entry_date": "2026-05-02",
                "exit_date": "2026-05-04",
                "exit_trigger": "time_stop",
                "exit_decision": "sell",
                "simulated_fill_price": 99.0,
                "realized_return": 0.05,
                "entry_fill_price": 100.0,
                "matched_entry_trade_id": "entry-bbb",
                "paper_trade_id": "exit-bbb",
            },
        ],
        "exit_engine_open_position_reviews": [
            {
                "ticker": "AAA",
                "entry_date": "2026-05-01",
                "evidence": {
                    "peak_price": 100.0,
                    "peak_return": 0.0,
                    "max_adverse_excursion": -0.25,
                    "holding_days": 2,
                },
            },
            {
                "ticker": "BBB",
                "entry_date": "2026-05-02",
                "evidence": {"peak_price": 100.0},
            },
            {
                "ticker": "CCC",
                "entry_date": "2026-05-02",
                "evidence": {
                    "current_return": 0.12,
                    "peak_price": 112.0,
                    "peak_return": 0.12,
                    "max_adverse_excursion": 0.0,
                    "holding_days": 1,
                },
                "current_price": 112.0,
                "price_path_points": 1,
                "trigger": "no_exit",
            },
            {
                "ticker": "CCC",
                "entry_date": "2026-05-02",
                "evidence": {
                    "current_return": 0.015,
                    "peak_price": 112.0,
                    "peak_return": 0.12,
                    "max_adverse_excursion": -0.1,
                    "holding_days": 4,
                },
                "current_price": 101.5,
                "price_path_points": 2,
                "trigger": "no_exit",
            },
            {
                "ticker": "CCC",
                "entry_date": "2026-05-02",
                "evidence": {
                    "current_return": -0.1,
                    "peak_price": 112.0,
                    "peak_return": 0.12,
                    "max_adverse_excursion": -0.1,
                    "holding_days": 4,
                },
                "current_price": 90.0,
                "price_path_points": 3,
                "trigger": "hard_stop",
            },
            {
                "ticker": "DDD",
                "entry_date": "2026-05-03",
                "evidence": {
                    "current_return": 0.14,
                    "peak_price": 114.0,
                    "peak_return": 0.14,
                    "holding_days": 1,
                },
                "current_price": 114.0,
                "price_path_points": 1,
                "trigger": "no_exit",
            },
            {
                "ticker": "DDD",
                "entry_date": "2026-05-03",
                "evidence": {
                    "current_return": 0.025,
                    "peak_price": 114.0,
                    "peak_return": 0.14,
                    "holding_days": 2,
                },
                "current_price": 102.5,
                "price_path_points": 2,
                "trigger": "no_exit",
            },
            {
                "ticker": "DDD",
                "entry_date": "2026-05-03",
                "evidence": {
                    "current_return": 0.18,
                    "peak_price": 118.0,
                    "peak_return": 0.18,
                    "holding_days": 5,
                },
                "current_price": 118.0,
                "price_path_points": 3,
                "trigger": "profit_protection",
            },
        ],
    }

    audit = script.build_exit_capture_audit(payload)

    assert audit["hard_stop_review"]["count"] == 2
    assert audit["hard_stop_review"]["capture_summary"]["median"] == 0.776786
    assert audit["hard_stop_review"]["worst_rows"][0]["ticker"] == "AAA"
    assert "Hard-stop exits have low peak capture" in audit["hard_stop_review"]["interpretation"]
    failure = audit["hard_stop_failure_audit"]
    assert failure["count"] == 2
    assert failure["by_failure_type"] == {
        "failed_without_favorable_excursion": 1,
        "roundtrip_from_winner": 1,
    }
    assert failure["by_universe_tier"] == {"CORE": 1, "EXTENDED": 1}
    aaa = next(row for row in failure["rows"] if row["ticker"] == "AAA")
    assert aaa["entry_rank"] == 1
    assert aaa["entry_score"] == 91.5
    assert aaa["initial_stop_distance_pct"] == -0.15
    challenger = audit["hard_stop_challenger_audit"]
    entry_guard = challenger["entry_failure_guard"]
    assert entry_guard["uses_future_path"] is False
    assert entry_guard["divergence_count"] == 2
    all_buy = entry_guard["all_buy_false_positive_audit"]
    assert all_buy["evaluated_buy_count"] == 4
    assert all_buy["would_block_count"] == 3
    assert all_buy["blocked_hard_stop_count"] == 2
    assert all_buy["potential_false_positive_count"] == 1
    assert all_buy["blocked_positive_exit_count"] == 1
    entry_guard_row = next(row for row in entry_guard["rows"] if row["ticker"] == "AAA")
    assert entry_guard_row["exit_if_original"] == "hard_stop"
    assert entry_guard_row["exit_if_challenger"] == "no_entry"
    assert entry_guard_row["divergence"] is True
    assert "initial_stop_distance_above_12pct" in entry_guard_row["divergence_reason"]
    winner = challenger["winner_protection"]
    assert winner["profile"] == {
        "name": "winner_floor_guard_v2_floor2pct",
        "activation_return": 0.12,
        "floor_return": 0.02,
        "size_pct": 0.5,
        "fill_semantics": "current_snapshot_bid_or_mark",
    }
    assert winner["path_aware"] is True
    assert winner["hard_stop_avoided_count"] == 1
    assert winner["false_early_trim_count"] == 0
    assert winner["affected_winners_later_continued_higher_count"] == 0
    assert winner["hard_stop_pnl_impact_if_50pct_trim"] == 28.75
    assert winner["total_pnl_impact_if_50pct_trim"] == 28.75
    assert winner["hard_stop_return_improvement_if_50pct_trim_sum"] == 0.0575
    assert winner["net_return_impact_if_50pct_trim_sum"] == 0.0575
    winner_row = next(row for row in winner["rows"] if row["ticker"] == "CCC")
    assert winner_row["exit_if_original"] == "hard_stop"
    assert winner_row["exit_if_challenger"] == "winner_floor_guard_v2_floor2pct"
    assert winner_row["divergence"] is True
    assert winner_row["estimated_return_improvement_if_50pct_trim"] == 0.0575
    assert winner_row["estimated_pnl_impact_if_50pct_trim"] == 28.75
    assert winner_row["triggered_at"]["price_path_points"] == 2
    assert winner_row["challenger_return"] == 0.015
    all_buy = winner["all_buy_false_trim_audit"]
    assert all_buy["triggered_count"] == 1
    assert all_buy["false_early_trim_count"] == 0
