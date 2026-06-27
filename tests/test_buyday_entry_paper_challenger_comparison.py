from __future__ import annotations

import json
from pathlib import Path

from scripts.compare_buyday_entry_paper_challenger import build_comparison, comparison_start_for_challenger


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")


def test_buyday_entry_paper_comparison_uses_challenger_start_and_excludes_old_baseline(tmp_path) -> None:
    baseline = tmp_path / "baseline"
    challenger = tmp_path / "challenger"
    start = "2026-06-25T13:35:00+00:00"

    _write_jsonl(
        challenger / "shadow_run_events.jsonl",
        [{"timestamp": start, "event_type": "QuoteSnapshot", "run_id": start}],
    )
    _write_json(challenger / "shadow_daily_report.json", {"run_id": start, "daily_verdict": "SHADOW_BLOCKED"})
    _write_jsonl(
        challenger / "shadow_paper_trades.jsonl",
        [
            {
                "timestamp": "2026-06-25T14:05:00+00:00",
                "paper_trade_id": "challenger-buy",
                "side": "BUY",
                "ticker": "AAA",
                "quantity": 10,
                "simulated_fill_price": 100,
            }
        ],
    )
    _write_json(
        challenger / "shadow_positions.json",
        {
            "open_positions": {
                "AAA": {
                    "entry_timestamp": "2026-06-25T14:05:00+00:00",
                    "entry_price": 100,
                    "current_mark": 103,
                    "quantity": 10,
                }
            }
        },
    )

    _write_json(baseline / "shadow_daily_report.json", {"run_id": start, "daily_verdict": "SHADOW_BLOCKED"})
    _write_jsonl(
        baseline / "shadow_paper_trades.jsonl",
        [
            {
                "timestamp": "2026-06-20T14:00:00+00:00",
                "paper_trade_id": "old-buy",
                "side": "BUY",
                "ticker": "OLD",
                "quantity": 1,
                "simulated_fill_price": 50,
            },
            {
                "timestamp": "2026-06-25T15:00:00+00:00",
                "paper_trade_id": "new-buy",
                "side": "BUY",
                "ticker": "BBB",
                "quantity": 5,
                "simulated_fill_price": 20,
            },
            {
                "timestamp": "2026-06-25T16:00:00+00:00",
                "paper_trade_id": "new-sell",
                "matched_entry_trade_id": "new-buy",
                "side": "SELL",
                "ticker": "BBB",
                "quantity": 5,
                "simulated_fill_price": 22,
                "realized_pnl": 10,
            },
        ],
    )
    _write_json(baseline / "shadow_positions.json", {"open_positions": {}})

    start_ts, source = comparison_start_for_challenger(challenger)
    assert start_ts is not None
    assert start_ts.isoformat() == start
    assert source == "challenger_shadow_run_events"

    result = build_comparison(baseline_dir=baseline, challenger_dir=challenger)

    assert result["comparison_start"] == start
    assert result["baseline"]["paper_trade_rows_total"] == 3
    assert result["baseline"]["paper_trade_rows"] == 2
    assert result["baseline"]["buy_count"] == 1
    assert result["baseline"]["total_pnl"] == 10
    assert result["challenger"]["buy_count"] == 1
    assert result["challenger"]["open_position_count"] == 1
    assert result["challenger"]["unrealized_pnl"] == 30
    assert result["deltas"]["total_pnl_delta"] == 20
    assert result["promotion_gate"]["status"] == "insufficient_paper_evidence"


def test_buyday_entry_paper_comparison_prefers_explicit_anchor_over_old_after_hours_event(tmp_path) -> None:
    challenger = tmp_path / "challenger"
    _write_jsonl(
        challenger / "shadow_run_events.jsonl",
        [{"timestamp": "2026-06-25T03:45:00+00:00", "event_type": "QuoteSnapshot"}],
    )
    _write_json(
        challenger / "buyday_entry_same_start_anchor.json",
        {
            "comparison_start": "2026-06-25T13:35:00+00:00",
            "reason": "first regular-session same-start observation",
        },
    )

    start_ts, source = comparison_start_for_challenger(challenger)

    assert start_ts is not None
    assert start_ts.isoformat() == "2026-06-25T13:35:00+00:00"
    assert source == "challenger_buyday_entry_same_start_anchor.json:comparison_start"


def test_buyday_entry_paper_comparison_can_require_anchor_before_same_start(tmp_path) -> None:
    baseline = tmp_path / "baseline"
    challenger = tmp_path / "challenger"
    _write_jsonl(
        challenger / "shadow_run_events.jsonl",
        [{"timestamp": "2026-06-25T03:45:00+00:00", "event_type": "after_hours_smoke"}],
    )

    start_ts, source = comparison_start_for_challenger(challenger, require_anchor=True)
    result = build_comparison(baseline_dir=baseline, challenger_dir=challenger, require_anchor=True)

    assert start_ts is None
    assert source == "missing_buyday_entry_same_start_anchor.json"
    assert result["available"] is False
    assert result["require_anchor"] is True
    assert result["comparison_start"] is None
    assert result["comparison_start_source"] == "missing_buyday_entry_same_start_anchor.json"
    assert result["interpretation"] == "same_start_unavailable"


def test_buyday_entry_paper_comparison_distinguishes_no_same_start_trades(tmp_path) -> None:
    baseline = tmp_path / "baseline"
    challenger = tmp_path / "challenger"
    baseline.mkdir()
    challenger.mkdir()
    _write_json(
        challenger / "buyday_entry_same_start_anchor.json",
        {"comparison_start": "2026-06-25T13:35:00+00:00"},
    )
    _write_jsonl(
        baseline / "shadow_paper_trades.jsonl",
        [
            {
                "timestamp": "2026-06-24T14:00:00+00:00",
                "paper_trade_id": "old-buy",
                "side": "BUY",
                "ticker": "OLD",
            }
        ],
    )

    result = build_comparison(baseline_dir=baseline, challenger_dir=challenger)

    assert result["baseline"]["paper_trade_rows"] == 0
    assert result["challenger"]["paper_trade_rows"] == 0
    assert result["interpretation"] == "no_same_start_trades_yet"


def test_buyday_entry_paper_comparison_includes_latest_blocker_attribution(tmp_path) -> None:
    baseline = tmp_path / "baseline"
    challenger = tmp_path / "challenger"
    _write_json(
        challenger / "buyday_entry_same_start_anchor.json",
        {"comparison_start": "2026-06-25T13:35:00+00:00"},
    )
    _write_json(
        challenger / "shadow_daily_report.json",
        {
            "run_id": "2026-06-25T14:00:00+00:00",
            "daily_verdict": "SHADOW_BLOCKED",
            "blocker_attribution": {
                "blocked_total": 2,
                "by_reason": {"not_actionable_small_trade": 2},
                "by_stage": {"simulator_eligibility": 2},
                "rows": [
                    {
                        "ticker": "CRDO",
                        "rank": 2,
                        "signal_state": "WATCH",
                        "execution_tier": "probe",
                        "blocker_stage": "simulator_eligibility",
                        "blocked_reason": "not_actionable_small_trade",
                    },
                    {
                        "ticker": "MU",
                        "rank": 1,
                        "signal_state": "WATCH",
                        "execution_tier": "probe",
                        "blocker_stage": "simulator_eligibility",
                        "blocked_reason": "not_actionable_small_trade",
                    },
                ],
            },
        },
    )

    result = build_comparison(baseline_dir=baseline, challenger_dir=challenger, require_anchor=True)
    blockers = result["latest_blockers"]["challenger"]

    assert blockers["blocked_total"] == 2
    assert blockers["by_reason"] == {"not_actionable_small_trade": 2}
    assert blockers["by_stage"] == {"simulator_eligibility": 2}
    assert [row["ticker"] for row in blockers["top_blocked"]] == ["MU", "CRDO"]
    assert result["challenger"]["latest_blocker_attribution"] == blockers


def test_buyday_entry_paper_comparison_classifies_upstream_bottleneck(tmp_path) -> None:
    baseline = tmp_path / "baseline"
    challenger = tmp_path / "challenger"
    _write_json(
        challenger / "buyday_entry_same_start_anchor.json",
        {"comparison_start": "2026-06-25T13:35:00+00:00"},
    )
    _write_json(
        challenger / "shadow_daily_report.json",
        {
            "buyday_entry_engine": "vwap_or_green_reclaim",
            "buyday_entry_engine_confirmed": 0,
            "buyday_entry_engine_blocked": 0,
            "buyday_entry_engine_unavailable": 0,
            "blocker_attribution": {
                "blocked_total": 2,
                "by_reason": {"not_actionable_small_trade": 2},
                "by_stage": {"simulator_eligibility": 2},
                "rows": [
                    {
                        "ticker": "MU",
                        "rank": 1,
                        "blocker_stage": "simulator_eligibility",
                        "blocked_reason": "not_actionable_small_trade",
                    }
                ],
            },
        },
    )

    result = build_comparison(baseline_dir=baseline, challenger_dir=challenger, require_anchor=True)
    bottleneck = result["latest_buyday_bottlenecks"]["challenger"]

    assert bottleneck["status"] == "upstream_pre_buyday_or_simulator_eligibility"
    assert bottleneck["buyday_blocked"] == 0
    assert bottleneck["upstream_blocked"] == 2
    assert bottleneck["upstream_by_reason"] == {"not_actionable_small_trade": 2}
    assert result["challenger"]["latest_buyday_bottleneck"] == bottleneck


def test_buyday_entry_paper_comparison_classifies_buyday_waiting_bottleneck(tmp_path) -> None:
    baseline = tmp_path / "baseline"
    challenger = tmp_path / "challenger"
    _write_json(
        challenger / "buyday_entry_same_start_anchor.json",
        {"comparison_start": "2026-06-25T13:35:00+00:00"},
    )
    _write_json(
        challenger / "shadow_daily_report.json",
        {
            "buyday_entry_engine": "vwap_or_green_reclaim",
            "buyday_entry_engine_confirmed": 0,
            "buyday_entry_engine_blocked": 1,
            "buyday_entry_engine_unavailable": 0,
            "blocker_attribution": {
                "blocked_total": 1,
                "by_reason": {"buyday_entry_engine_waiting": 1},
                "by_stage": {"entry_engine": 1},
                "rows": [
                    {
                        "ticker": "CRDO",
                        "rank": 2,
                        "blocker_stage": "entry_engine",
                        "blocked_reason": "buyday_entry_engine_waiting",
                    }
                ],
            },
        },
    )

    result = build_comparison(baseline_dir=baseline, challenger_dir=challenger, require_anchor=True)
    bottleneck = result["latest_buyday_bottlenecks"]["challenger"]

    assert bottleneck["status"] == "buyday_entry_waiting"
    assert bottleneck["buyday_blocked"] == 1
    assert bottleneck["upstream_blocked"] == 0
    assert bottleneck["top_upstream_blocked"] == []


def test_buyday_entry_paper_comparison_classifies_open_price_filter_bottleneck(tmp_path) -> None:
    baseline = tmp_path / "baseline"
    challenger = tmp_path / "challenger"
    _write_json(
        challenger / "buyday_entry_same_start_anchor.json",
        {"comparison_start": "2026-06-25T13:35:00+00:00"},
    )
    _write_json(
        challenger / "shadow_daily_report.json",
        {
            "buyday_entry_engine": "vwap_or_green_reclaim",
            "buyday_entry_engine_confirmed": 0,
            "buyday_entry_engine_blocked": 0,
            "blocker_attribution": {
                "blocked_total": 1,
                "by_reason": {"orb_below_open_price": 1},
                "by_stage": {"open_price_filter": 1},
                "rows": [
                    {
                        "ticker": "MU",
                        "rank": 1,
                        "blocker_stage": "open_price_filter",
                        "blocked_reason": "orb_below_open_price",
                    }
                ],
            },
        },
    )

    result = build_comparison(baseline_dir=baseline, challenger_dir=challenger, require_anchor=True)
    bottleneck = result["latest_buyday_bottlenecks"]["challenger"]

    assert bottleneck["status"] == "open_price_entry_filter"
    assert bottleneck["buyday_blocked"] == 0
    assert bottleneck["upstream_by_reason"] == {"orb_below_open_price": 1}
    assert bottleneck["top_upstream_blocked"][0]["ticker"] == "MU"


def test_buyday_entry_paper_comparison_ignores_post_anchor_exit_from_pre_anchor_entry(tmp_path) -> None:
    baseline = tmp_path / "baseline"
    challenger = tmp_path / "challenger"
    _write_json(
        challenger / "buyday_entry_same_start_anchor.json",
        {"comparison_start": "2026-06-25T13:35:00+00:00"},
    )
    _write_jsonl(
        baseline / "shadow_paper_trades.jsonl",
        [
            {
                "timestamp": "2026-06-16T15:05:00+00:00",
                "paper_trade_id": "old-buy",
                "side": "BUY",
                "ticker": "HIMS",
                "quantity": 40,
                "simulated_fill_price": 31.24,
            },
            {
                "timestamp": "2026-06-25T13:45:00+00:00",
                "paper_trade_id": "old-sell",
                "matched_entry_trade_id": "old-buy",
                "side": "SELL",
                "ticker": "HIMS",
                "quantity": 40,
                "simulated_fill_price": 31.52,
                "realized_pnl": 11.09,
            },
        ],
    )

    result = build_comparison(baseline_dir=baseline, challenger_dir=challenger, require_anchor=True)

    assert result["baseline"]["paper_trade_rows_total"] == 2
    assert result["baseline"]["paper_trade_rows"] == 0
    assert result["baseline"]["ignored_pre_anchor_exit_count"] == 1
    assert result["baseline"]["sell_count"] == 0
    assert result["baseline"]["realized_pnl"] == 0.0
    assert result["baseline"]["total_pnl"] == 0.0
    assert result["deltas"]["total_pnl_delta"] == 0.0
    assert result["interpretation"] == "no_same_start_trades_yet"


def test_buyday_entry_paper_gate_can_clear_with_fresh_positive_low_downside_evidence(tmp_path) -> None:
    baseline = tmp_path / "baseline"
    challenger = tmp_path / "challenger"
    _write_json(
        challenger / "buyday_entry_same_start_anchor.json",
        {"comparison_start": "2026-06-25T13:35:00+00:00"},
    )
    _write_jsonl(
        baseline / "shadow_paper_trades.jsonl",
        [
            {
                "timestamp": "2026-06-25T14:00:00+00:00",
                "paper_trade_id": "base-buy",
                "side": "BUY",
                "ticker": "BASE",
                "quantity": 1,
                "simulated_fill_price": 100,
            },
            {
                "timestamp": "2026-06-26T14:00:00+00:00",
                "paper_trade_id": "base-sell",
                "matched_entry_trade_id": "base-buy",
                "side": "SELL",
                "ticker": "BASE",
                "quantity": 1,
                "simulated_fill_price": 105,
                "realized_pnl": 5,
            },
        ],
    )
    challenger_trades = []
    for idx, day in enumerate(["25", "26", "29", "30", "01"], start=1):
        month = "06" if day != "01" else "07"
        date = f"2026-{month}-{day}"
        buy_id = f"chal-buy-{idx}"
        challenger_trades.extend(
            [
                {
                    "timestamp": f"{date}T14:00:00+00:00",
                    "paper_trade_id": buy_id,
                    "side": "BUY",
                    "ticker": f"C{idx}",
                    "quantity": 1,
                    "simulated_fill_price": 100,
                },
                {
                    "timestamp": f"{date}T15:00:00+00:00",
                    "paper_trade_id": f"chal-sell-{idx}",
                    "matched_entry_trade_id": buy_id,
                    "side": "SELL",
                    "ticker": f"C{idx}",
                    "quantity": 1,
                    "simulated_fill_price": 110,
                    "realized_pnl": 10,
                },
            ]
        )
    _write_jsonl(challenger / "shadow_paper_trades.jsonl", challenger_trades)

    result = build_comparison(baseline_dir=baseline, challenger_dir=challenger)

    assert result["challenger"]["trading_day_count"] == 5
    assert result["challenger"]["buy_count"] == 5
    assert result["deltas"]["total_pnl_delta"] == 45
    assert result["promotion_gate"]["status"] == "paper_promotion_candidate_not_live_execution"
    assert result["promotion_gate"]["failed_checks"] == []


def test_buyday_entry_paper_gate_blocks_large_challenger_episode_loss(tmp_path) -> None:
    baseline = tmp_path / "baseline"
    challenger = tmp_path / "challenger"
    _write_json(
        challenger / "buyday_entry_same_start_anchor.json",
        {"comparison_start": "2026-06-25T13:35:00+00:00"},
    )
    _write_jsonl(baseline / "shadow_paper_trades.jsonl", [])
    challenger_trades = []
    for idx, day in enumerate(["25", "26", "29", "30", "01"], start=1):
        month = "06" if day != "01" else "07"
        date = f"2026-{month}-{day}"
        buy_id = f"chal-buy-{idx}"
        pnl = -200 if idx == 1 else 100
        challenger_trades.extend(
            [
                {
                    "timestamp": f"{date}T14:00:00+00:00",
                    "paper_trade_id": buy_id,
                    "side": "BUY",
                    "ticker": f"C{idx}",
                    "quantity": 1,
                    "simulated_fill_price": 100,
                },
                {
                    "timestamp": f"{date}T15:00:00+00:00",
                    "paper_trade_id": f"chal-sell-{idx}",
                    "matched_entry_trade_id": buy_id,
                    "side": "SELL",
                    "ticker": f"C{idx}",
                    "quantity": 1,
                    "simulated_fill_price": 100 + pnl,
                    "realized_pnl": pnl,
                },
            ]
        )
    _write_jsonl(challenger / "shadow_paper_trades.jsonl", challenger_trades)

    result = build_comparison(baseline_dir=baseline, challenger_dir=challenger)

    assert result["deltas"]["total_pnl_delta"] == 200
    assert result["challenger"]["worst_episode_pnl"] == -200
    assert result["promotion_gate"]["status"] == "insufficient_paper_evidence"
    assert "worst_episode_loss_within_limit" in result["promotion_gate"]["failed_checks"]
