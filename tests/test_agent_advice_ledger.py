from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from mypeice.agents.investment.agent_advice_ledger import AgentAdviceLedger
from mypeice.agents.investment.agent_paper_account import AgentPaperAccount
from mypeice.api import main


class StubPriceProvider:
    def get_current_price(self, ticker: str) -> dict[str, Any]:
        prices = {
            "ALAB": 100.0,
            "QQQ": 110.0,
        }
        return {"ticker": ticker.upper(), "price": prices.get(ticker.upper(), 50.0)}

    def get_price_range(self, ticker: str, start_date: str, end_date: str) -> list[dict[str, Any]]:
        start = date.fromisoformat(start_date)
        rows = []
        base = 100.0
        daily_step = 0.05 if ticker.upper() == "QQQ" else 0.2
        for idx in range(75):
            day = start + timedelta(days=idx)
            rows.append(
                {
                    "ticker": ticker.upper(),
                    "date": day.isoformat(),
                    "close": round(base + idx * daily_step, 4),
                }
            )
        return rows


def _plan() -> dict[str, Any]:
    return {
        "as_of": "2026-01-02",
        "generated_at": "2026-01-02T14:00:00+00:00",
        "market_regime": {"state": "risk_on"},
        "actions": {
            "action_items": [
                {
                    "ticker": "ALAB",
                    "action": "Probe ALAB near preset entry zone",
                    "amount": 175,
                    "reason": "World-model-confirmed catalyst and price setup.",
                }
            ]
        },
        "active_profit_plan": {
            "opportunities": [
                {
                    "ticker": "ALAB",
                    "decision": "probe_entry",
                    "active_capital_status": "probe",
                    "probe_amount": 175,
                    "profit_quality_score": 82,
                    "active_ranking_score": 91.0,
                    "money_type": "ai_networking",
                    "current_price": 95.5,
                    "session_mode": "regular_intraday",
                    "session_verdict": "executable_if_setup_qualified",
                    "allowed_action_now": "deploy",
                    "next_execution_window": "now",
                    "capital_flow": {
                        "score": 92.0,
                        "verdict": "accumulation",
                        "relative_strength_20d": 0.13,
                        "volume_ratio_1d": 2.4,
                        "factors": {
                            "relative_strength": {"score": 95.0},
                            "relative_volume": {"score": 88.0},
                            "accumulation_distribution": {"score": 74.0},
                            "expectation_reaction": {"score": 82.0},
                            "sector_rotation": {"score": 90.0},
                        },
                    },
                    "world_model_context": {
                        "recent_events": [
                            {
                                "event_id": "evt-alab-1",
                                "event_type": "earnings",
                                "title": "ALAB earnings reaction",
                            }
                        ]
                    },
                },
                {
                    "ticker": "WULF",
                    "decision": "validate_entry",
                    "active_capital_status": "validate_first",
                    "probe_amount": 0,
                    "profit_quality_score": 67,
                    "money_type": "crypto",
                },
            ]
        },
        "gem_candidates": [
            {
                "ticker": "LITE",
                "score": 71,
                "reason": "Optical networking momentum candidate.",
                "source": "gem_scan",
            }
        ],
    }


def test_agent_advice_ledger_uses_separate_database(tmp_path: Path) -> None:
    advice_db = tmp_path / "agent_advice.sqlite3"
    world_db = tmp_path / "world_model.sqlite3"
    sqlite3.connect(world_db).execute("CREATE TABLE interpreted_events (id TEXT)").close()

    ledger = AgentAdviceLedger(db_path=advice_db, price_provider=StubPriceProvider())
    result = ledger.record_weekly_plan(_plan(), source="weekly_plan")

    assert result["db_path"] == str(advice_db)
    assert advice_db.exists()
    with sqlite3.connect(advice_db) as conn:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    assert "agent_advice_actions" in tables
    assert "agent_opportunity_snapshots" in tables
    with sqlite3.connect(world_db) as conn:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    assert "agent_advice_actions" not in tables


def test_record_weekly_plan_captures_actions_opportunities_and_events(tmp_path: Path) -> None:
    ledger = AgentAdviceLedger(db_path=tmp_path / "agent_advice.sqlite3")

    result = ledger.record_weekly_plan(_plan(), source="broker_sync_analysis")
    latest = ledger.latest()

    assert result["advice_count"] == 2
    assert result["opportunity_count"] == 3
    by_ticker = {row["ticker"]: row for row in latest}
    assert by_ticker["ALAB"]["action"] == "probe"
    assert by_ticker["ALAB"]["planned_amount"] == 175
    assert by_ticker["ALAB"]["event_ids"] == ["evt-alab-1"]
    assert by_ticker["ALAB"]["theme"] == "ai_networking"
    assert by_ticker["ALAB"]["regime"] == "risk_on"
    assert by_ticker["ALAB"]["price_at_signal"] == 95.5
    assert by_ticker["ALAB"]["evidence"]["capital_flow"]["verdict"] == "accumulation"
    assert by_ticker["ALAB"]["features"]["capital_flow_score"] == 92.0
    assert by_ticker["ALAB"]["features"]["relative_strength_20d"] == 0.13
    assert by_ticker["ALAB"]["features"]["flow_relative_strength_score"] == 95.0
    assert by_ticker["ALAB"]["features"]["flow_relative_volume_score"] == 88.0
    assert by_ticker["ALAB"]["features"]["flow_accumulation_distribution_score"] == 74.0
    assert by_ticker["ALAB"]["features"]["flow_expectation_reaction_score"] == 82.0
    assert by_ticker["ALAB"]["features"]["flow_sector_rotation_score"] == 90.0
    assert by_ticker["ALAB"]["features"]["session_mode"] == "regular_intraday"
    assert by_ticker["ALAB"]["features"]["allowed_action_now"] == "deploy"
    assert by_ticker["ALAB"]["features"]["next_execution_window"] == "now"
    assert by_ticker["WULF"]["action"] == "validate"
    assert by_ticker["WULF"]["planned_amount"] == 0

    opportunities = ledger.latest_opportunities()
    opp_by_ticker = {row["ticker"]: row for row in opportunities}
    assert opp_by_ticker["ALAB"]["selection_status"] == "selected"
    assert opp_by_ticker["LITE"]["selection_status"] == "not_selected"
    assert opp_by_ticker["LITE"]["theme"] == "optical_networking"
    assert opp_by_ticker["ALAB"]["features"]["top_factors"] == [
        "capital_flow_score",
        "flow_sector_rotation_score",
        "flow_relative_strength_score",
    ]
    assert opp_by_ticker["ALAB"]["features"]["decision_reason_codes"] == ["capital_allocated"]
    assert opp_by_ticker["WULF"]["features"]["decision_reason_codes"] == ["needs_validation"]


def test_decision_journal_formats_why_this_was_top_ranked(tmp_path: Path) -> None:
    ledger = AgentAdviceLedger(
        db_path=tmp_path / "agent_advice.sqlite3",
        price_provider=StubPriceProvider(),
    )
    ledger.record_weekly_plan(_plan(), source="weekly_plan")
    ledger.update_outcomes(benchmark="QQQ")

    latest = ledger.decision_journal_latest(limit=10)
    by_ticker = {row["ticker"]: row for row in latest}
    alab = by_ticker["ALAB"]

    assert alab["rank"] == 1
    assert alab["selection_status"] == "selected"
    assert alab["confidence"] == 82
    assert alab["entry_reason"] == "Selected by action layer."
    assert alab["decision_reason_codes"] == ["capital_allocated"]
    assert alab["top_factors"] == [
        "capital_flow_score",
        "flow_sector_rotation_score",
        "flow_relative_strength_score",
    ]
    assert alab["flow_gate"] is None
    assert alab["event_gate"] is None
    assert alab["future_20d_alpha"] > 0
    assert alab["rotation_alignment"] is None

    wulf = by_ticker["WULF"]
    assert wulf["selection_status"] == "not_selected"
    assert wulf["decision_reason_codes"] == ["needs_validation"]


def test_decision_journal_outcome_profiles_filter_selected_top_rank(tmp_path: Path) -> None:
    ledger = AgentAdviceLedger(
        db_path=tmp_path / "agent_advice.sqlite3",
        price_provider=StubPriceProvider(),
    )
    ledger.record_weekly_plan(_plan(), source="weekly_plan")
    ledger.update_outcomes(benchmark="QQQ")
    failures_plan = _plan()
    failures_plan["as_of"] = "2026-02-03"
    failures_plan["generated_at"] = "2026-02-03T14:00:00+00:00"
    failures_plan["active_profit_plan"]["opportunities"][0]["ticker"] = "LOSS"
    failures_plan["active_profit_plan"]["opportunities"][0]["current_price"] = 110.0
    failures_plan["actions"]["action_items"][0]["ticker"] = "LOSS"
    failures_plan["gem_candidates"] = []
    ledger.record_weekly_plan(failures_plan, source="weekly_plan")
    with ledger.connect() as conn:
        conn.execute(
            """
            UPDATE agent_opportunity_snapshots
            SET alpha_20d = -0.12, return_20d = -0.08
            WHERE ticker = 'LOSS'
            """
        )

    winners = ledger.decision_journal_outcomes(kind="winners", horizon="20d", limit=10, rank_max=1)
    failures = ledger.decision_journal_outcomes(kind="failures", horizon="20d", limit=10, rank_max=1)

    assert winners["rows"][0]["ticker"] == "ALAB"
    assert winners["rows"][0]["future_20d_alpha"] > 0
    assert failures["rows"][0]["ticker"] == "LOSS"
    assert failures["rows"][0]["future_20d_alpha"] < 0


def test_decision_journal_attribution_prefers_journal_reason_codes(tmp_path: Path) -> None:
    ledger = AgentAdviceLedger(db_path=tmp_path / "agent_advice.sqlite3")
    ledger.record_weekly_plan(_plan(), source="weekly_plan")
    with ledger.connect() as conn:
        row = conn.execute(
            """
            SELECT opportunity_id, features_json
            FROM agent_opportunity_snapshots
            WHERE ticker = 'ALAB'
            """
        ).fetchone()
        features = json.loads(row["features_json"])
        features["decision_reason_codes"] = ["rotation_lagging", "needs_validation"]
        features["factor_values"] = {
            "rotation_alignment": 25,
            "extension_score": 72,
            "capital_flow_score": 44,
        }
        conn.execute(
            """
            UPDATE agent_opportunity_snapshots
            SET alpha_20d = -0.11,
                return_20d = -0.07,
                features_json = ?,
                selection_status = 'selected',
                rank = 1
            WHERE opportunity_id = ?
            """,
            (json.dumps(features), row["opportunity_id"]),
        )

    attribution = ledger.decision_journal_attribution(horizon="20d", rank_max=1)
    reasons = {row["reason"]: row["count"] for row in attribution["top1_failure_reasons"]}

    assert reasons["rotation_leader_mismatch"] == 1
    assert reasons["opportunity_event_gate_warning"] == 1
    assert reasons["opportunity_flow_not_confirmed"] == 1
    assert reasons["opportunity_chasing_extended_move"] == 1
    assert attribution["all_top_ranked_candidates"][0]["failure_reasons"] == [
        "rotation_leader_mismatch",
        "opportunity_event_gate_warning",
        "opportunity_flow_not_confirmed",
        "opportunity_chasing_extended_move",
    ]
    assert attribution["layer_failure_counts"]["rotation"] == 1
    assert attribution["layer_failure_counts"]["opportunity"] == 3
    assert attribution["winner_loser_diagnostics"]["losers"]["extended_move_rate"] == 1.0


def test_update_outcomes_calculates_return_and_alpha(tmp_path: Path) -> None:
    ledger = AgentAdviceLedger(
        db_path=tmp_path / "agent_advice.sqlite3",
        price_provider=StubPriceProvider(),
    )
    ledger.record_weekly_plan(_plan(), source="weekly_plan")

    result = ledger.update_outcomes(benchmark="QQQ")
    latest = ledger.latest()

    assert result["advice_updated"] == 2
    alab = next(row for row in latest if row["ticker"] == "ALAB")
    assert alab["return_20d"] > 0
    assert alab["benchmark_return_20d"] > 0
    assert alab["alpha_20d"] > 0
    assert alab["max_gain_20d"] >= alab["return_20d"]
    assert alab["max_drawdown_20d"] <= alab["max_gain_20d"]
    lite = next(row for row in ledger.latest_opportunities() if row["ticker"] == "LITE")
    assert lite["return_20d"] > 0
    assert lite["alpha_20d"] > 0


def test_expectancy_requires_statistical_proof_not_just_positive_average(tmp_path: Path) -> None:
    ledger = AgentAdviceLedger(db_path=tmp_path / "agent_advice.sqlite3")
    with ledger.connect() as conn:
        for idx in range(20):
            conn.execute(
                """
                INSERT INTO agent_advice_actions (
                    advice_id, as_of, generated_at, source, ticker, action,
                    planned_amount, benchmark, event_ids_json, evidence_json, raw_json, created_at,
                    return_20d, benchmark_return_20d, alpha_20d
                )
                VALUES (?, '2026-01-02', '2026-01-02T14:00:00+00:00', 'weekly_plan',
                        'ALAB', 'probe', 100, 'QQQ', '[]', '{}', '{}',
                        '2026-01-02T14:00:00+00:00', 0.04, 0.01, 0.03)
                """,
                (f"small-{idx}",),
            )

    small = ledger.expectancy(horizon="20d", min_sample_size=30)
    assert small["groups"][0]["avg_alpha"] > 0
    assert small["groups"][0]["status"] == "insufficient_sample"

    with ledger.connect() as conn:
        for idx in range(100):
            conn.execute(
                """
                INSERT INTO agent_advice_actions (
                    advice_id, as_of, generated_at, source, ticker, action,
                    planned_amount, benchmark, event_ids_json, evidence_json, raw_json, created_at,
                    return_20d, benchmark_return_20d, alpha_20d
                )
                VALUES (?, '2026-02-02', '2026-02-02T14:00:00+00:00', 'weekly_plan',
                        'CRDO', 'probe', 100, 'QQQ', '[]', '{}', '{}',
                        '2026-02-02T14:00:00+00:00', 0.04, 0.01, 0.03)
                """,
                (f"large-{idx}",),
            )

    proven = ledger.expectancy(horizon="20d", min_sample_size=30, ticker="CRDO")
    assert proven["groups"][0]["sample_size"] == 100
    assert proven["groups"][0]["status"] == "positive_expectancy"


def test_attribution_groups_opportunity_selection_quality(tmp_path: Path) -> None:
    ledger = AgentAdviceLedger(
        db_path=tmp_path / "agent_advice.sqlite3",
        price_provider=StubPriceProvider(),
    )
    ledger.record_weekly_plan(_plan(), source="weekly_plan")
    ledger.update_outcomes(benchmark="QQQ")

    by_selection = ledger.attribution(
        table="opportunity",
        group_by="selection_status",
        horizon="20d",
        min_sample_size=1,
    )
    groups = {row["group"]: row for row in by_selection["groups"]}

    assert groups["selected"]["sample_size"] == 1
    assert groups["not_selected"]["sample_size"] == 2
    assert groups["selected"]["avg_alpha"] > 0

    by_theme = ledger.attribution(
        table="opportunity",
        group_by="theme",
        horizon="20d",
        min_sample_size=1,
    )
    themes = {row["group"] for row in by_theme["groups"]}
    assert "ai_networking" in themes
    assert "optical_networking" in themes


def test_record_backtest_checkpoint_rows_supports_json_attribution(tmp_path: Path) -> None:
    ledger = AgentAdviceLedger(db_path=tmp_path / "agent_advice.sqlite3")
    rows = [
        {
            "ticker": "ALAB",
            "checkpoint_date": "2026-05-10",
            "source": "real_month_news_backtest",
            "action": "buy_probe",
            "entry_state": "PROBE",
            "score": 4,
            "price_at_signal": 100.0,
            "features": {
                "backtest_attribution": {
                    "checkpoint_key": "ALAB-2026-05-10",
                    "candidate_source": "dynamic_universe",
                    "news_quality": "high",
                    "event_type": "earnings",
                    "entry_state": "PROBE",
                    "news_source": "official_or_regulatory",
                }
            },
            "evidence": {"event_ids": ["evt-1"]},
            "raw": {"titles": ["ALAB raises guidance"]},
            "outcomes": {
                "return_5d": 0.05,
                "benchmark_return_5d": 0.01,
                "alpha_5d": 0.04,
            },
            "exit_trigger": "trailing_stop",
            "exit_decision": "sell",
            "holding_days": 4,
            "max_favorable_excursion": 0.18,
            "max_adverse_excursion": -0.03,
            "gave_back_pct": 9.0,
            "entry_event_type": "earnings",
            "exit_event_type": "trailing_stop",
            "stop_hit": False,
            "profit_protection_hit": True,
            "time_stop_hit": False,
            "thesis_invalidated": False,
            "trim_then_final_exit": True,
        },
        {
            "ticker": "WULF",
            "checkpoint_date": "2026-05-10",
            "source": "real_month_news_backtest",
            "action": "watch",
            "entry_state": "CONSTRUCTIVE",
            "score": 1,
            "features": {
                "backtest_attribution": {
                    "checkpoint_key": "WULF-2026-05-10",
                    "candidate_source": "dynamic_universe",
                    "news_quality": "low",
                    "event_type": "market_chatter",
                    "entry_state": "CONSTRUCTIVE",
                    "news_source": "rss",
                }
            },
            "outcomes": {
                "return_5d": -0.02,
                "benchmark_return_5d": 0.01,
                "alpha_5d": -0.03,
            },
        },
    ]

    result = ledger.record_backtest_checkpoint_rows(rows)

    assert result["advice_count"] == 1
    assert result["opportunity_count"] == 2
    latest = ledger.latest(limit=10)
    alab = next(row for row in latest if row["ticker"] == "ALAB")
    assert alab["exit_trigger"] == "trailing_stop"
    assert alab["holding_days"] == 4
    assert alab["profit_protection_hit"] == 1
    assert alab["trim_then_final_exit"] == 1
    by_quality = ledger.attribution(
        table="opportunity",
        group_by="news_quality",
        horizon="5d",
        min_sample_size=1,
    )
    groups = {row["group"]: row for row in by_quality["groups"]}
    assert groups["high"]["avg_alpha"] == 0.04
    assert groups["low"]["avg_alpha"] == -0.03

    by_entry = ledger.attribution(
        table="opportunity",
        group_by="entry_state",
        horizon="5d",
        min_sample_size=1,
    )
    assert {row["group"] for row in by_entry["groups"]} == {"PROBE", "CONSTRUCTIVE"}


def test_agent_paper_account_executes_deployable_advice_once(tmp_path: Path) -> None:
    advice_db = tmp_path / "agent_advice.sqlite3"
    paper_db = tmp_path / "agent_paper.sqlite3"
    ledger = AgentAdviceLedger(db_path=advice_db)
    ledger.record_weekly_plan(_plan(), source="weekly_plan")

    account = AgentPaperAccount(
        db_path=paper_db,
        advice_db_path=advice_db,
        price_provider=StubPriceProvider(),
        initial_cash=1_000,
    )

    first = account.run(benchmark="QQQ")
    second = account.run(benchmark="QQQ")
    summary = account.summary(benchmark="QQQ")

    assert first["fills_created"] == 1
    assert second["fills_created"] == 0
    assert summary["cash"] == 825.0
    assert summary["equity_value"] > 0
    assert summary["positions"][0]["ticker"] == "ALAB"
    assert summary["positions"][0]["shares"] == round(175 / 95.5, 6)
    assert summary["fills"][0]["advice_id"]
    assert summary["benchmark_return"] == 0.0

    with sqlite3.connect(paper_db) as conn:
        fills = conn.execute("SELECT COUNT(*) FROM agent_paper_fills").fetchone()[0]
    assert fills == 1


def test_agent_paper_account_respects_session_plan_only_gate(tmp_path: Path) -> None:
    advice_db = tmp_path / "agent_advice.sqlite3"
    paper_db = tmp_path / "agent_paper.sqlite3"
    plan = _plan()
    plan["active_profit_plan"]["opportunities"][0]["allowed_action_now"] = "plan_only"
    plan["active_profit_plan"]["opportunities"][0]["session_mode"] = "overnight"
    plan["active_profit_plan"]["opportunities"][0]["session_verdict"] = "prepare_next_open_plan"
    ledger = AgentAdviceLedger(db_path=advice_db)
    ledger.record_weekly_plan(plan, source="weekly_plan")

    account = AgentPaperAccount(
        db_path=paper_db,
        advice_db_path=advice_db,
        price_provider=StubPriceProvider(),
        initial_cash=1_000,
    )

    result = account.run(benchmark="QQQ")
    summary = account.summary(benchmark="QQQ")

    assert result["advice_checked"] == 0
    assert result["fills_created"] == 0
    assert summary["cash"] == 1_000
    assert summary["positions"] == []


def test_after_hours_advice_becomes_next_open_plan(tmp_path: Path) -> None:
    advice_db = tmp_path / "agent_advice.sqlite3"
    plan = _plan()
    opp = plan["active_profit_plan"]["opportunities"][0]
    opp["allowed_action_now"] = "validate_only"
    opp["session_mode"] = "after_hours"
    opp["session_verdict"] = "defer_to_next_open"
    opp["next_execution_window"] = "regular_intraday"

    ledger = AgentAdviceLedger(db_path=advice_db)
    ledger.record_weekly_plan(plan, source="weekly_plan")
    latest = {row["ticker"]: row for row in ledger.latest()}

    assert latest["ALAB"]["action"] == "prepare_next_open"
    assert latest["ALAB"]["allowed_action"] == "validate_at_next_open"
    assert latest["ALAB"]["features"]["session_mode"] == "after_hours"
    assert latest["ALAB"]["features"]["next_execution_window"] == "regular_intraday"


def test_agent_paper_account_blocks_after_hours_probe(tmp_path: Path) -> None:
    advice_db = tmp_path / "agent_advice.sqlite3"
    paper_db = tmp_path / "agent_paper.sqlite3"
    plan = _plan()
    opp = plan["active_profit_plan"]["opportunities"][0]
    opp["allowed_action_now"] = "validate_only"
    opp["session_mode"] = "after_hours"
    opp["session_verdict"] = "defer_to_next_open"
    opp["next_execution_window"] = "regular_intraday"

    ledger = AgentAdviceLedger(db_path=advice_db)
    ledger.record_weekly_plan(plan, source="weekly_plan")
    account = AgentPaperAccount(
        db_path=paper_db,
        advice_db_path=advice_db,
        price_provider=StubPriceProvider(),
        initial_cash=1_000,
    )

    result = account.run(benchmark="QQQ")
    assert result["fills_created"] == 0


def test_agent_paper_account_treats_probe_as_small_deployment(tmp_path: Path) -> None:
    advice_db = tmp_path / "agent_advice.sqlite3"
    paper_db = tmp_path / "agent_paper.sqlite3"
    plan = _plan()
    plan["active_profit_plan"]["opportunities"][0]["allowed_action_now"] = "validate_only"
    plan["active_profit_plan"]["opportunities"][0]["session_mode"] = "regular_intraday"
    plan["active_profit_plan"]["opportunities"][0]["session_verdict"] = "constructive_above_vwap"
    ledger = AgentAdviceLedger(db_path=advice_db)
    ledger.record_weekly_plan(plan, source="weekly_plan")

    account = AgentPaperAccount(
        db_path=paper_db,
        advice_db_path=advice_db,
        price_provider=StubPriceProvider(),
        initial_cash=1_000,
    )

    result = account.run(benchmark="QQQ")
    summary = account.summary(benchmark="QQQ")

    assert result["fills_created"] == 1
    assert summary["positions"][0]["ticker"] == "ALAB"
    assert summary["cash"] == 825.0


def test_agent_advice_api_routes_use_ledger(monkeypatch) -> None:
    class StubLedger:
        def latest(self, *, limit: int = 50) -> list[dict[str, Any]]:
            return [{"ticker": "ALAB", "limit": limit}]

        def latest_opportunities(self, *, limit: int = 100) -> list[dict[str, Any]]:
            return [{"ticker": "LITE", "limit": limit}]

        def update_outcomes(self, *, benchmark: str = "QQQ") -> dict[str, Any]:
            return {"benchmark": benchmark, "advice_updated": 1}

        def expectancy(
            self,
            *,
            horizon: str = "20d",
            min_sample_size: int = 30,
            ticker: str | None = None,
            action: str | None = None,
            source: str | None = None,
        ) -> dict[str, Any]:
            return {
                "horizon": horizon,
                "min_sample_size": min_sample_size,
                "ticker": ticker,
                "action": action,
                "source": source,
            }

        def attribution(
            self,
            *,
            table: str = "advice",
            group_by: str = "theme",
            horizon: str = "20d",
            min_sample_size: int = 10,
        ) -> dict[str, Any]:
            return {
                "table": table,
                "group_by": group_by,
                "horizon": horizon,
                "min_sample_size": min_sample_size,
            }

    monkeypatch.setattr(main, "agent_advice_ledger", StubLedger())
    client = TestClient(main.app)

    latest = client.get("/investment/agent-advice/latest?limit=7")
    opportunities = client.get("/investment/agent-advice/opportunities?limit=9")
    outcomes = client.post("/investment/agent-advice/outcomes", json={"benchmark": "SPY"})
    expectancy = client.get(
        "/investment/agent-advice/expectancy?horizon=20d&min_sample_size=100&ticker=ALAB&action=probe"
    )
    attribution = client.get(
        "/investment/agent-advice/attribution?table=opportunity&group_by=selection_status&horizon=20d"
    )

    assert latest.status_code == 200
    assert latest.json()[0]["limit"] == 7
    assert opportunities.json()[0]["limit"] == 9
    assert outcomes.json()["benchmark"] == "SPY"
    assert expectancy.json()["ticker"] == "ALAB"
    assert expectancy.json()["action"] == "probe"
    assert attribution.json()["table"] == "opportunity"
    assert attribution.json()["group_by"] == "selection_status"


def test_advice_ledger_has_rotation_and_rs_columns(tmp_path):
    from mypeice.agents.investment.agent_advice_ledger import AgentAdviceLedger
    ledger = AgentAdviceLedger(db_path=tmp_path / "adv.sqlite3")
    with ledger.connect() as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(agent_advice_actions)").fetchall()}
    assert "rotation_status" in cols
    assert "rs_status" in cols


def test_record_weekly_plan_stores_rs_status(tmp_path):
    from mypeice.agents.investment.agent_advice_ledger import AgentAdviceLedger
    ledger = AgentAdviceLedger(db_path=tmp_path / "adv2.sqlite3")
    plan = _plan()  # use the existing _plan() helper in the file
    relative_strength = {
        "tickers": [{"ticker": "ALAB", "rs_status": "protected", "rs_multiplier": 1.25}]
    }
    result = ledger.record_weekly_plan(plan, relative_strength=relative_strength)
    assert result["advice_count"] >= 1
    rows = ledger.latest(limit=10)
    by_ticker = {r["ticker"]: r for r in rows}
    assert by_ticker["ALAB"]["rs_status"] == "protected"


def test_record_weekly_plan_with_linked_hypothesis_ids(tmp_path: Path) -> None:
    """linked_hypothesis_ids persists in the advice row."""
    from mypeice.agents.investment.agent_advice_ledger import AgentAdviceLedger

    ledger = AgentAdviceLedger(db_path=tmp_path / "ledger.db")
    plan = {
        "as_of": "2026-06-04",
        "generated_at": "2026-06-04T10:00:00Z",
        "market_regime": {"state": "risk_on"},
        "actions": {
            "action_items": [
                {
                    "ticker": "NVDA",
                    "action": "Probe NVDA near entry",
                    "amount": 5000.0,
                    "linked_hypothesis_ids": ["abc123", "def456"],
                }
            ]
        },
        "active_profit_plan": {
            "opportunities": [
                {
                    "ticker": "NVDA",
                    "decision": "probe_entry",
                    "active_capital_status": "probe",
                    "probe_amount": 5000.0,
                    "profit_quality_score": 80,
                    "active_ranking_score": 90.0,
                }
            ]
        },
    }
    ledger.record_weekly_plan(plan)
    rows = ledger.latest(limit=10)
    nvda_row = next((r for r in rows if r["ticker"] == "NVDA"), None)
    assert nvda_row is not None
    assert "abc123" in (nvda_row.get("linked_hypothesis_ids") or [])


def test_agent_paper_account_api_routes_use_account(monkeypatch) -> None:
    class StubPaperAccount:
        def run(self, *, benchmark: str = "QQQ") -> dict[str, Any]:
            return {"benchmark": benchmark, "fills_created": 2}

        def summary(self, *, benchmark: str = "QQQ") -> dict[str, Any]:
            return {"benchmark": benchmark, "total_value": 1234}

        def positions(self, *, mark: bool = True) -> list[dict[str, Any]]:
            return [{"ticker": "ALAB", "mark": mark}]

    monkeypatch.setattr(main, "agent_paper_account", StubPaperAccount())
    client = TestClient(main.app)

    run = client.post("/investment/agent-paper-account/run", json={"benchmark": "SPY"})
    summary = client.get("/investment/agent-paper-account/summary?benchmark=IWM")
    positions = client.get("/investment/agent-paper-account/positions")

    assert run.status_code == 200
    assert run.json()["benchmark"] == "SPY"
    assert run.json()["fills_created"] == 2
    assert summary.json()["benchmark"] == "IWM"
    assert summary.json()["total_value"] == 1234
    assert positions.json()[0]["ticker"] == "ALAB"
