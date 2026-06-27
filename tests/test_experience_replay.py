from __future__ import annotations

from pathlib import Path

from mypeice.agents.investment.experience_replay import ExperienceReplayService
from mypeice.agents.investment.regime_router import (
    PIPELINE_DEFENSE,
    RegimeRouterService,
    normalize_router_regime,
)
from mypeice.agents.investment.storage import InvestmentStore


def _store(tmp_path: Path) -> InvestmentStore:
    return InvestmentStore(db_path=tmp_path / "experience.sqlite3")


def _plan(*, as_of: str, ticker: str) -> dict:
    return {
        "as_of": as_of,
        "generated_at": f"{as_of}T14:30:00+00:00",
        "market_regime": {"state": "defensive"},
        "active_profit_plan": {
            "opportunities": [
                {
                    "ticker": ticker,
                    "decision": "consider_buy",
                    "active_ranking_score": 61.0,
                    "capital_flow": {
                        "score": 72.0,
                        "sector_rotation_score": 72.0,
                        "relative_strength_score": 74.0,
                        "factors": {
                            "sector_rotation": {"score": 72.0},
                            "relative_strength": {"score": 74.0},
                        },
                    },
                    "intraday_flow": {"intraday_extension_risk": 68.0},
                    "style_rotation": {"status": "weak"},
                }
            ]
        },
    }


def test_experience_pattern_library_rebuilds_rich_pattern_rows(tmp_path: Path) -> None:
    store = _store(tmp_path)
    service = ExperienceReplayService(store=store)

    for idx in range(20):
        service.record_plan_decisions(_plan(as_of=f"2026-01-{idx + 1:02d}", ticker=f"TK{idx:02d}"))

    with store.connect() as conn:
        conn.execute(
            """
            UPDATE experience_replay
            SET return_pct = 0.03,
                alpha_pct = 0.02,
                future_5d_alpha = 0.01,
                future_10d_alpha = 0.015,
                future_20d_alpha = 0.02
            """
        )

    rebuilt = service.rebuild_patterns()
    assert rebuilt["pattern_count"] == 1

    patterns = service.patterns()
    assert len(patterns) == 1
    row = patterns[0]
    assert row["sample_count"] == 20
    assert row["avg_alpha"] == 0.02
    assert row["median_alpha"] == 0.02
    assert row["future_20d_alpha"] == 0.02
    assert row["eligible_for_ranking"] == 1
    assert row["last_seen"] == "2026-01-20"

    best = service.best_patterns(eligible_only=True)
    assert best[0]["pattern_key"] == row["pattern_key"]
    assert service.pattern(row["pattern_key"])["context_key"] == row["context_key"]


def test_regime_router_persists_shadow_audit(tmp_path: Path) -> None:
    store = _store(tmp_path)
    service = RegimeRouterService(store=store)

    payload = service.route_plan(
        as_of="2026-06-06",
        generated_at="2026-06-06T12:00:00+00:00",
        market_regime="defensive",
        opportunities=[
            {
                "ticker": "PLTR",
                "decision": "wait",
                "active_capital_status": "validate_first",
                "active_ranking_score": 58.0,
                "upside_quality": 55.0,
                "catalyst_quality": 60.0,
                "capital_flow": {"score": 62.0},
                "active_factor_values": {
                    "predictive_signal_score": 54.0,
                    "confirmation_score": 63.0,
                    "capital_flow_score": 62.0,
                    "extension_score": 38.0,
                },
                "experience_replay_probe": {"decision": {"score_delta": -0.5, "confidence": 0.8}},
            }
        ],
    )

    assert payload["market_regime"] == "RiskOff"
    assert payload["active_pipeline"] == PIPELINE_DEFENSE
    latest = service.latest(limit=1)
    assert latest[0]["market_regime"] == "RiskOff"
    assert latest[0]["payload"]["top_pick"]["ticker"] == "PLTR"
    assert normalize_router_regime("cautious") == "RiskOff"


def test_ingest_scorecard_rows_with_trade_outcomes(tmp_path: Path) -> None:
    store = _store(tmp_path)
    service = ExperienceReplayService(store=store, buffer_limit=2000)

    result = service.ingest_scorecard_rows(
        scorecard_rows=[
            {
                "date": "2026-01-15",
                "ticker": "NVDA",
                "score": 74.2,
                "decision": "watch",
                "extension_score": 61,
                "rotation_alignment_score": 68,
                "rotation_alignment": {"state": "leading_bucket", "score": 68},
                "agent_replay": {
                    "capital_flow": {
                        "relative_strength_score": 61.5,
                        "theme_rotation_score": 58.0,
                    }
                },
            }
        ],
        trades=[
            {
                "ticker": "NVDA",
                "checkpoint_date": "2026-01-15",
                "entry_date": "2026-01-15",
                "return": 0.048,
                "alpha": 0.041,
                "future_20d_alpha": 0.061,
            }
        ],
        world_snapshots=[
            {
                "date": "2026-01-15",
                "market_regime": "Risk On",
            }
        ],
        source="unit_import_test",
    )
    assert result["status"] == "imported"
    assert result["saved"] == 1
    assert result["updated"] == 0

    rows = service.latest(limit=10)
    assert rows
    row = rows[0]
    assert row["ticker"] == "NVDA"
    assert row["as_of"] == "2026-01-15"
    assert row["return_pct"] == 0.048
    assert row["alpha_pct"] == 0.041
    assert row["future_20d_alpha"] == 0.061
    assert row["regime"] == "RiskOn"
    assert row["rotation_alignment"] in (0, 1)

    patterns = service.patterns(min_sample_size=1, limit=5)
    assert len(patterns) == 1
    assert patterns[0]["sample_count"] == 1


def test_can_influence_ranking_blocked_when_coverage_below_threshold(tmp_path):
    store = InvestmentStore(tmp_path / "er_gate.sqlite3")
    # min_labeling_coverage=0.80 means coverage must be >= 80% before gate opens
    svc = ExperienceReplayService(store=store, ranking_min_samples=1, min_labeling_coverage=0.80)

    # Insert 10 rows with as_of old enough to be eligible — 0 labeled → coverage = 0%
    with store.connect() as conn:
        for i in range(10):
            conn.execute(
                "INSERT INTO experience_replay VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (f"id{i}", "2024-01-01T00:00:00Z", "2024-01-01", "2024-01-01T00:00:00Z",
                 "NVDA", "test", "QQQ", "ctx", "RiskOn", 1, 50.0, 50.0, 50.0,
                 1, 70.0, "buy", None, None, None, None, None)
            )

    assert svc.can_influence_ranking() is False, (
        "Must be blocked when labeling coverage is 0% and threshold is 80%"
    )

    # Label all 10 rows with future_20d_alpha → coverage = 100% ≥ 80%
    # Also seed experience_patterns so _total_pattern_sample_count() >= ranking_min_samples
    with store.connect() as conn:
        conn.execute("UPDATE experience_replay SET future_20d_alpha = 0.05")
        conn.execute(
            """INSERT OR REPLACE INTO experience_patterns
               (pattern_key, context_key, sample_count, avg_alpha, median_alpha,
                avg_return, win_rate, future_20d_alpha, last_seen,
                eligible_for_ranking, updated_at)
               VALUES ('test_pattern', 'ctx', 1, 0.05, 0.05, 0.05, 100.0, 0.05,
                       '2024-01-01', 1, '2024-01-01T00:00:00Z')"""
        )

    assert svc.can_influence_ranking() is True, (
        "Must open when coverage exceeds threshold and sample count is met"
    )
