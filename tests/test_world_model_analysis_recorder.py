from __future__ import annotations

import pathlib
import tempfile

from mypeice.agents.investment.storage import InvestmentStore
from mypeice.agents.investment.world_model_analysis_recorder import WorldModelAnalysisRecorder
from mypeice.agents.investment.world_model_store import WorldModelStore


def _recorder() -> tuple[WorldModelAnalysisRecorder, WorldModelStore]:
    d = tempfile.mkdtemp()
    base = InvestmentStore(db_path=pathlib.Path(d) / "test.db")
    store = WorldModelStore(store=base)
    return WorldModelAnalysisRecorder(store), store


def test_records_core_and_active_weekly_plan_analysis() -> None:
    recorder, store = _recorder()
    plan = {
        "generated_at": "2026-06-03T17:50:00+00:00",
        "core_book_review": [
            {
                "ticker": "QQQ",
                "decision": "continue_hold",
                "decision_basis": "Core anchor has tailwind.",
                "invalidators": ["trend turns lower"],
                "short_term_trend": {"state": "tailwind"},
                "core_suitability": "suitable",
                "current_weight": 0.25,
                "pnl_pct": 1.2,
            }
        ],
        "active_profit_plan": {
            "opportunities": [
                {
                    "ticker": "ALAB",
                    "decision": "validate_entry",
                    "active_capital_status": "validate_first",
                    "profit_quality_score": 72.0,
                    "evidence_profile": {"evidence_level": "thin_but_watchable"},
                    "capital_flow": {
                        "score": 88.0,
                        "verdict": "accumulation",
                        "relative_strength_20d": 0.12,
                        "volume_ratio_1d": 2.1,
                    },
                    "market_interpretation": {
                        "layer": "market_interpretation",
                        "market_view": "Good news may already be priced in.",
                    },
                    "active_ranking_score": 81.5,
                    "session_mode": "regular_intraday",
                    "session_verdict": "executable_if_setup_qualified",
                    "allowed_action_now": "deploy",
                    "next_execution_window": "now",
                    "money_type": "trend_continuation",
                    "why_this_week": "Momentum requires validation.",
                    "decision_basis": "Strong trend, thin evidence.",
                    "invalidators": ["volume fades"],
                    "exit_condition": "skip failed breakout",
                    "short_term_trend": {"state": "tailwind"},
                    "probe_amount": 300,
                    "max_active_amount": 2500,
                }
            ]
        },
    }

    result = recorder.record_weekly_plan(plan, source="test_weekly_plan")

    rows = store.get_analyses_for_date("2026-06-03")
    by_ticker = {row["ticker"]: row for row in rows}
    assert result["analyses_saved"] == 2
    assert by_ticker["QQQ"]["portfolio_role"] == "core"
    assert by_ticker["QQQ"]["holding_horizon"] == "long_term"
    assert by_ticker["QQQ"]["stage"] == "confirmation"
    assert by_ticker["ALAB"]["portfolio_role"] == "active_profit"
    assert by_ticker["ALAB"]["holding_horizon"] == "short_term"
    assert by_ticker["ALAB"]["stage"] == "anticipation"
    assert by_ticker["ALAB"]["probes"]["probe_amount"] == 300
    assert by_ticker["ALAB"]["probes"]["market_interpretation"]["layer"] == "market_interpretation"
    assert by_ticker["ALAB"]["probes"]["capital_flow"]["verdict"] == "accumulation"
    assert by_ticker["ALAB"]["probes"]["active_ranking_score"] == 81.5
    assert by_ticker["ALAB"]["probes"]["session_mode"] == "regular_intraday"
    assert by_ticker["ALAB"]["probes"]["allowed_action_now"] == "deploy"


def test_records_entry_timing_for_uncovered_tickers() -> None:
    recorder, store = _recorder()
    plan = {
        "generated_at": "2026-06-03T17:50:00+00:00",
        "core_book_review": [],
        "active_profit_plan": {"opportunities": []},
    }
    entry_timing = [
        {
            "ticker": "GOOGL",
            "action": "avoid_more",
            "confidence": "medium",
            "entry_status": "watch_only",
            "entry_blocked": True,
            "reasons": ["over cap"],
            "invalidation": ["do not add"],
        }
    ]

    result = recorder.record_weekly_plan(
        plan,
        entry_timing=entry_timing,
        source="broker_sync_analysis",
    )

    rows = store.get_analyses_for_date("2026-06-03")
    assert result["analyses_saved"] == 1
    assert rows[0]["ticker"] == "GOOGL"
    assert rows[0]["stage"] == "exhaustion"
    assert rows[0]["decision"] == "avoid_more"
    assert rows[0]["dominant_drivers"] == [
        "entry_action_avoid_more",
        "entry_status_watch_only",
        "entry_blocked",
    ]


def test_entry_timing_does_not_duplicate_covered_ticker() -> None:
    recorder, store = _recorder()
    plan = {
        "generated_at": "2026-06-03T17:50:00+00:00",
        "core_book_review": [
            {
                "ticker": "NVDA",
                "decision": "hold_watch",
                "short_term_trend": {"state": "mixed"},
            }
        ],
        "active_profit_plan": {"opportunities": []},
    }

    recorder.record_weekly_plan(
        plan,
        entry_timing={"NVDA": {"ticker": "NVDA", "action": "avoid_more"}},
    )

    rows = store.get_analyses_for_date("2026-06-03")
    assert len(rows) == 1
    assert rows[0]["ticker"] == "NVDA"
    assert rows[0]["portfolio_role"] == "core"
