from __future__ import annotations

from datetime import datetime, timezone

from mypeice.agents.investment.shadow_live.daily_shadow_report import (
    REQUIRED_DAILY_REPORT_FIELDS,
    build_daily_shadow_report,
    refresh_daily_health_metrics,
)
from mypeice.agents.investment.shadow_live.paper_execution_simulator import ShadowLiveConfig


RUN_TS = datetime(2026, 6, 10, 20, 5, tzinfo=timezone.utc)


def test_daily_report_contains_required_audit_fields() -> None:
    report = build_daily_shadow_report(
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(),
        signal_rows=[],
        paper_trades=[],
        open_positions={},
        forward_outcomes=[],
    )

    assert set(REQUIRED_DAILY_REPORT_FIELDS).issubset(report)
    assert report["trading_enabled"] is False
    assert report["schwab_order_endpoints_enabled"] is False
    assert report["account_mutation_enabled"] is False
    assert report["cadence"] == "15m"
    assert report["observation_cadence_minutes"] == 15
    assert report["trade_judgment_cadence_minutes"] == 30
    assert report["core_candidates"] == 0
    assert report["extended_candidates"] == 0
    assert report["extended_promotions"] == []
    assert report["coverage_rate"] == 0.0
    assert report["missed_opportunity_rate"] == 0.0
    assert report["daily_verdict"] == "SHADOW_BLOCKED"
    assert "daily_bridge_check" in report
    assert "signal_ledger_completeness" in report
    assert "forward_outcome_tracking" in report


def test_daily_report_keeps_bridge_ledger_and_forward_tracking_health_metrics() -> None:
    bridge = {
        "final_verdict": "BRIDGE_EQUIVALENCE_PASS",
        "actionable_overlap": {"jaccard": 0.923077},
        "top3_overlap": {"jaccard": 1.0},
        "protocol_assignment": {"mismatch_count": 0},
        "execution_payload_completeness": {"missing_count": 0},
    }
    signal_rows = [
        {
            "timestamp": RUN_TS.isoformat(),
            "ticker": "AAA",
            "signal_state": "ACTIONABLE_SMALL_TRADE",
            "rank": 1,
            "bid": 100.0,
            "ask": 100.1,
            "quote_time": RUN_TS.isoformat(),
            "freshness_seconds": 1.2,
        }
    ]
    outcomes = [
        {
            "ticker": "AAA",
            "forward_1d_state": "REALIZED",
            "forward_3d_state": "PENDING_HORIZON_NOT_MATURED",
        }
    ]

    report = build_daily_shadow_report(
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(),
        signal_rows=signal_rows,
        paper_trades=[{"ticker": "AAA"}],
        open_positions={"AAA": {"ticker": "AAA"}},
        forward_outcomes=outcomes,
        bridge_report=bridge,
    )

    assert report["daily_bridge_check"]["status"] == "PASS"
    assert report["daily_bridge_check"]["actionable_overlap"] == 0.923077
    assert report["daily_bridge_check"]["top3_overlap"] == 1.0
    assert report["daily_bridge_check"]["protocol_assignment_mismatch_count"] == 0
    assert report["daily_bridge_check"]["missing_execution_payload_count"] == 0
    assert report["signal_ledger_completeness"]["status"] == "PASS"
    assert report["signal_ledger_completeness"]["completeness_rate"] == 1.0
    assert report["forward_outcome_tracking"]["status"] == "PASS"
    assert report["forward_outcome_tracking"]["forward_1d"]["realized_count"] == 1
    assert report["forward_outcome_tracking"]["forward_3d"]["pending_count"] == 1
    assert report["initial_probe_count"] == 0
    assert report["followthrough_add_count"] == 0


def test_daily_report_counts_initial_probes_and_followthrough_adds() -> None:
    report = build_daily_shadow_report(
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(),
        signal_rows=[
            {
                "timestamp": RUN_TS.isoformat(),
                "ticker": "AAA",
                "signal_state": "ACTIONABLE_SMALL_TRADE",
                "rank": 1,
                "paper_trade_created": True,
                "execution_tier": "initial_probe",
            },
            {
                "timestamp": RUN_TS.isoformat(),
                "ticker": "BBB",
                "signal_state": "ACTIONABLE_SMALL_TRADE",
                "rank": 2,
                "paper_trade_created": True,
                "execution_tier": "add_small",
            },
        ],
        paper_trades=[{"ticker": "AAA"}, {"ticker": "BBB"}],
        open_positions={},
        forward_outcomes=[],
    )

    assert report["initial_probe_count"] == 1
    assert report["followthrough_add_count"] == 1


def test_daily_health_metrics_can_be_refreshed_after_forward_outcomes_are_computed() -> None:
    report = build_daily_shadow_report(
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(),
        signal_rows=[],
        paper_trades=[],
        open_positions={},
        forward_outcomes=[],
    )

    refreshed = refresh_daily_health_metrics(
        report,
        signal_rows=[{
            "timestamp": RUN_TS.isoformat(),
            "ticker": "AAA",
            "signal_state": "WATCH",
            "rank": 1,
            "bid": 100,
            "ask": 101,
            "quote_time": RUN_TS.isoformat(),
            "freshness_seconds": 2,
        }],
        forward_outcomes=[{"forward_1d_state": "MISSING_PRICE_HISTORY", "forward_3d_state": "REALIZED"}],
        bridge_report={"final_verdict": "BRIDGE_EQUIVALENCE_FAIL"},
    )

    assert refreshed["daily_bridge_check"]["status"] == "FAIL"
    assert refreshed["signal_ledger_completeness"]["row_count"] == 1
    assert refreshed["forward_outcome_tracking"]["status"] == "FAIL"
    assert refreshed["forward_outcome_tracking"]["forward_1d"]["missing_count"] == 1


def test_daily_report_verdicts_reflect_quote_capture_quality() -> None:
    ok = build_daily_shadow_report(
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(),
        signal_rows=[{"paper_trade_created": True, "blocked_reason": None, "diagnostic_bucket": "TOP3"}],
        paper_trades=[{"ticker": "AAA"}],
        open_positions={"AAA": {"ticker": "AAA"}},
        forward_outcomes=[],
    )
    warning = build_daily_shadow_report(
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(),
        signal_rows=[
            {"paper_trade_created": True, "blocked_reason": None, "diagnostic_bucket": "TOP3"},
            {"paper_trade_created": False, "blocked_reason": "missing_bid_ask", "diagnostic_bucket": "TOP3"},
        ],
        paper_trades=[{"ticker": "AAA"}],
        open_positions={"AAA": {"ticker": "AAA"}},
        forward_outcomes=[],
    )
    blocked = build_daily_shadow_report(
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(),
        signal_rows=[
            {"paper_trade_created": False, "blocked_reason": "stale_quote", "diagnostic_bucket": "TOP3"}
        ],
        paper_trades=[],
        open_positions={},
        forward_outcomes=[],
    )

    assert ok["daily_verdict"] == "SHADOW_OK"
    assert warning["daily_verdict"] == "SHADOW_OK_WITH_WARNINGS"
    assert warning["blocked_reasons"] == {"missing_bid_ask": 1}
    assert blocked["daily_verdict"] == "SHADOW_BLOCKED"


def test_default_cadence_records_15m_observations_and_30m_trade_judgment() -> None:
    default_report = build_daily_shadow_report(
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(),
        signal_rows=[{"paper_trade_created": True, "blocked_reason": None, "diagnostic_bucket": "TOP3"}],
        paper_trades=[{"ticker": "AAA"}],
        open_positions={},
        forward_outcomes=[],
    )
    high_freq_report = build_daily_shadow_report(
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(cadence="5m"),
        signal_rows=[{"paper_trade_created": True, "blocked_reason": None, "diagnostic_bucket": "TOP3"}],
        paper_trades=[{"ticker": "AAA"}],
        open_positions={},
        forward_outcomes=[],
    )

    assert default_report["cadence"] == "15m"
    assert default_report["observation_cadence_minutes"] == 15
    assert default_report["trade_judgment_cadence_minutes"] == 30
    assert default_report["cadence_warning"] is None
    assert high_freq_report["cadence"] == "5m"
    assert high_freq_report["cadence_warning"] == "high_frequency_observation_mode"


def test_daily_report_summarizes_core_extended_split_and_capture_rates() -> None:
    report = build_daily_shadow_report(
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(),
        signal_rows=[
            {
                "ticker": "NVDA",
                "universe_tier": "CORE",
                "bid": 100,
                "ask": 101,
                "quote_time": RUN_TS.isoformat(),
                "blocked_reason": None,
            },
            {
                "ticker": "CRDO",
                "universe_tier": "EXTENDED",
                "promotion_candidate": True,
                "bid": None,
                "ask": None,
                "quote_time": None,
                "blocked_reason": "missing_bid_ask",
            },
        ],
        paper_trades=[],
        open_positions={},
        forward_outcomes=[],
    )

    assert report["core_candidates"] == 1
    assert report["extended_candidates"] == 1
    assert report["extended_promotions"] == ["CRDO"]
    assert report["coverage_rate"] == 0.5
    assert report["missed_opportunity_rate"] == 0.5


def test_daily_report_adds_phase13e_quote_freshness_audit() -> None:
    report = build_daily_shadow_report(
        run_timestamp=RUN_TS,
        config=ShadowLiveConfig(max_quote_age_seconds=120),
        signal_rows=[
            {
                "ticker": "AAA",
                "freshness_seconds": 12,
                "blocked_reason": None,
                "paper_trade_created": True,
            },
            {
                "ticker": "BBB",
                "freshness_seconds": 45,
                "blocked_reason": None,
                "paper_trade_created": True,
            },
            {
                "ticker": "CCC",
                "freshness_seconds": 90,
                "blocked_reason": None,
                "paper_trade_created": True,
            },
            {
                "ticker": "DDD",
                "freshness_seconds": 150,
                "blocked_reason": "stale_quote",
                "paper_trade_created": False,
                "forward_3d_alpha": 0.04,
            },
        ],
        paper_trades=[{"ticker": "AAA"}, {"ticker": "BBB"}, {"ticker": "CCC"}],
        open_positions={},
        forward_outcomes=[],
    )

    audit = report["quote_freshness_audit"]
    assert report["blocked_stale_quote_count"] == 1
    assert report["quote_age_distribution"] == {
        "0_30s": 1,
        "31_60s": 1,
        "61_120s": 1,
        "over_120s": 1,
        "missing": 0,
    }
    assert audit["max_quote_age_seconds"] == 120
    assert audit["what_if_60s"]["additional_stale_count"] == 2
    assert audit["what_if_120s"]["additional_stale_count"] == 1
    assert audit["stale_quote_alpha_lost"] == 0.04
