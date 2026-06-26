import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from deployment_validation import (  # noqa: E402
    append_daily_paper_ledger,
    build_benchmark_accounts,
    build_alpha_attribution,
    build_extended_alpha_attribution,
    build_graduation_dashboard,
    build_live_vs_backtest_deviation_report,
    build_random_baseline,
    generate_phase9_outputs,
    load_truth_registry,
    validate_strategy_freeze,
)
from paper_trading_state import DailyPaperOrderRow, DailyPaperPnLRow, DailyPaperStateRow, RiskEventRow  # noqa: E402


def _state(date_str: str, exposure: float = 1.0, risk_state: str = "FULL") -> DailyPaperStateRow:
    return DailyPaperStateRow(
        date=date_str,
        trading_day_index=0,
        target_exposure=exposure,
        cash_weight=round(1.0 - exposure, 6),
        risk_state=risk_state,
        trigger_reason="full_exposure",
        paper_nav=10000.0,
        paper_peak_nav=10000.0,
        paper_drawdown_pct=0.0,
        drawdown_level="OK",
        orders_blocked=False,
        block_reason="",
        manual_review_required=False,
        exposure_jump_pp=0.0,
        shadow_verdict=risk_state,
    )


def _pnl(date_str: str, nav: float = 10000.0, daily_return: float = 0.0) -> DailyPaperPnLRow:
    return DailyPaperPnLRow(
        date=date_str,
        trading_day_index=0,
        paper_nav=nav,
        paper_daily_return_pct=daily_return,
        paper_total_return_pct=0.0,
        paper_ann_return_pct=0.0,
        realized_max_dd_pct=0.0,
        static_basket_nav=100.0,
        qqq_nav=100.0,
        spy_nav=100.0,
        smh_nav=100.0,
        xlk_nav=100.0,
        daily_hit=daily_return > 0,
        tracking_vs_qqq_pct=0.0,
        tracking_vs_spy_pct=0.0,
        tracking_vs_smh_pct=0.0,
        tracking_vs_xlk_pct=0.0,
        estimated_tc_drag_bps=0.0,
    )


def test_truth_registry_freezes_primary_shadow_roles():
    registry = load_truth_registry(Path("mypeice_theme_engine/truth_registry.yaml"))

    verdict = validate_strategy_freeze(registry)

    assert verdict["status"] == "PASS"
    assert verdict["primary_strategy"] == "hybrid__vol20_basket50ma_dd10"
    assert verdict["shadow_only_strategy"] == "hybrid__full_v2_aggressive"
    assert verdict["freeze_days"] == 30
    assert verdict["parameter_change_policy"] == "bug_fixes_only"


def test_append_only_daily_ledger_writes_hash_chained_jsonl(tmp_path):
    ledger_path = tmp_path / "daily_paper_ledger.jsonl"
    timestamp = datetime(2026, 6, 9, 13, 30, tzinfo=timezone.utc)

    first = append_daily_paper_ledger(
        ledger_path=ledger_path,
        asof_date="2026-06-09",
        timestamp=timestamp,
        state_row=_state("2026-06-09"),
        order_rows=[
            DailyPaperOrderRow(
                date="2026-06-09",
                strategy_name="hybrid__vol20_basket50ma_dd10",
                ticker="NVDA",
                target_weight=0.5,
                shadow_action="BUY",
                blocked=False,
                block_reason="",
            )
        ],
        pnl_row=_pnl("2026-06-09"),
        risk_events=[],
        rankings=[{"rank": 1, "ticker": "NVDA", "score": 1.0}],
        signals={"timing_mode": "live_safe", "risk_state": "FULL"},
    )
    second = append_daily_paper_ledger(
        ledger_path=ledger_path,
        asof_date="2026-06-10",
        timestamp=timestamp,
        state_row=_state("2026-06-10", exposure=0.5, risk_state="REDUCED"),
        order_rows=[],
        pnl_row=_pnl("2026-06-10", nav=9900.0, daily_return=-1.0),
        risk_events=[
            RiskEventRow(
                date="2026-06-10",
                event_type="DRAWDOWN_REDUCE",
                severity="WARNING",
                description="reduced exposure",
                blocked=False,
            )
        ],
        rankings=[],
        signals={"timing_mode": "live_safe", "risk_state": "REDUCED"},
    )

    rows = [json.loads(line) for line in ledger_path.read_text().splitlines()]
    assert len(rows) == 2
    assert first["record_hash"] == rows[0]["record_hash"]
    assert second["previous_record_hash"] == first["record_hash"]
    assert rows[1]["risk_state"] == "REDUCED"
    assert rows[1]["blocked_reasons"] == ["reduced exposure"]


def test_live_vs_backtest_deviation_report_flags_semantic_drift():
    report = build_live_vs_backtest_deviation_report(
        asof_date="2026-06-09",
        expected={
            "universe": ["NVDA", "AMD", "AAPL"],
            "top_rankings": ["NVDA", "AMD"],
            "target_weights": {"NVDA": 0.333333, "AMD": 0.333333, "AAPL": 0.333333},
            "risk_state": "FULL",
            "execution_timing": "T_PLUS_1_OPEN",
            "rebalance_semantics": "monthly_or_risk_event",
        },
        actual={
            "universe": ["NVDA", "AMD", "AAPL"],
            "top_rankings": ["AMD", "NVDA"],
            "target_weights": {"NVDA": 0.5, "AMD": 0.5, "AAPL": 0.0},
            "risk_state": "REDUCED",
            "execution_timing": "SAME_DAY_CLOSE",
            "rebalance_semantics": "daily",
        },
    )

    assert report["final_verdict"] == "DEVIATION_REVIEW_REQUIRED"
    assert report["checks"]["universe"]["status"] == "PASS"
    assert report["checks"]["ranking"]["status"] == "WARN"
    assert report["checks"]["position_sizing"]["status"] == "FAIL"
    assert report["checks"]["risk_state"]["status"] == "FAIL"
    assert report["checks"]["execution_timing"]["status"] == "FAIL"
    assert report["checks"]["rebalance_semantics"]["status"] == "FAIL"


def test_alpha_attribution_and_graduation_dashboard_are_gate_based():
    attribution = build_alpha_attribution(
        portfolio_return=0.021,
        market_return=0.010,
        beta=0.75,
        sector_allocation_return=0.004,
        theme_exposure_return=0.008,
        stock_selection_return=0.001,
    )
    dashboard = build_graduation_dashboard(
        state_rows=[_state("2026-06-09"), _state("2026-06-10")],
        pnl_rows=[_pnl("2026-06-09"), _pnl("2026-06-10", nav=10080.0, daily_return=0.8)],
        risk_rows=[],
        deviation_reports=[
            {"final_verdict": "DEVIATION_PASS"},
            {"final_verdict": "DEVIATION_REVIEW_REQUIRED"},
        ],
        attribution_reports=[attribution],
        min_days=30,
    )

    assert attribution["market_beta"] == 0.0075
    assert attribution["residual"] == 0.0005
    assert dashboard["graduation_verdict"] == "PAPER_TRADING_BLOCKED"
    assert dashboard["review_windows"]["30d"]["eligible"] is False
    assert dashboard["audit_health"]["deviation_review_required_count"] == 1


def test_generate_phase9_outputs_writes_validation_artifacts(tmp_path):
    state_rows = [_state("2026-06-09")]
    pnl_rows = [_pnl("2026-06-09")]
    order_rows = [
        DailyPaperOrderRow(
            date="2026-06-09",
            strategy_name="hybrid__vol20_basket50ma_dd10",
            ticker="NVDA",
            target_weight=1.0,
            shadow_action="BUY",
            blocked=False,
            block_reason="",
        )
    ]
    output_paths = generate_phase9_outputs(
        output_dir=tmp_path,
        state_rows=state_rows,
        order_rows=order_rows,
        pnl_rows=pnl_rows,
        risk_rows=[],
        expected_backtest_semantics={
            "universe": ["NVDA"],
            "top_rankings": ["NVDA"],
            "target_weights": {"NVDA": 1.0},
            "risk_state": "FULL",
            "execution_timing": "T_PLUS_1_OPEN",
            "rebalance_semantics": "monthly_or_risk_event",
        },
        actual_live_semantics={
            "universe": ["NVDA"],
            "top_rankings": ["NVDA"],
            "target_weights": {"NVDA": 1.0},
            "risk_state": "FULL",
            "execution_timing": "T_PLUS_1_OPEN",
            "rebalance_semantics": "monthly_or_risk_event",
        },
        beta=0.75,
        market_return=0.0,
        sector_allocation_return=0.0,
        theme_exposure_return=0.0,
        stock_selection_return=0.0,
    )

    assert output_paths["ledger"].exists()
    assert output_paths["deviation_report"].exists()
    assert output_paths["alpha_attribution_report"].exists()
    assert output_paths["graduation_dashboard"].exists()
    assert json.loads(output_paths["deviation_report"].read_text())["final_verdict"] == "DEVIATION_PASS"


def test_benchmark_accounts_track_primary_qqq_soxx_and_theme_equal_weight():
    pnl_rows = [
        _pnl("2026-06-09", nav=10000.0),
        _pnl("2026-06-10", nav=10200.0),
    ]
    prices = {
        "QQQ": {"2026-06-09": 100.0, "2026-06-10": 101.0},
        "SOXX": {"2026-06-09": 100.0, "2026-06-10": 103.0},
        "NVDA": {"2026-06-09": 100.0, "2026-06-10": 110.0},
        "AMD": {"2026-06-09": 100.0, "2026-06-10": 90.0},
    }

    report = build_benchmark_accounts(
        pnl_rows=pnl_rows,
        price_panel=prices,
        theme_tickers=["NVDA", "AMD"],
        initial_nav=10000.0,
    )

    assert report["asof_date"] == "2026-06-10"
    assert report["daily"]["2026-06-10"]["primary_nav"] == 10200.0
    assert report["daily"]["2026-06-10"]["qqq_nav"] == 10100.0
    assert report["daily"]["2026-06-10"]["soxx_nav"] == 10300.0
    assert report["daily"]["2026-06-10"]["theme_nav"] == 10000.0
    assert report["summary"]["primary_return"] == 0.02
    assert report["summary"]["soxx_return"] == 0.03


def test_extended_alpha_attribution_separates_beta_theme_risk_and_selection():
    report = build_extended_alpha_attribution(
        total_return=0.25,
        market_return=0.08,
        market_beta=0.75,
        qqq_return=0.14,
        qqq_beta=0.30,
        sector_beta_return=0.03,
        theme_exposure_return=0.09,
        risk_overlay_return=0.02,
        stock_selection_return=0.007,
    )

    assert report["total_return"] == 0.25
    assert report["market_beta"] == 0.06
    assert report["qqq_beta"] == 0.042
    assert report["sector_beta"] == 0.03
    assert report["theme_exposure"] == 0.09
    assert report["risk_overlay"] == 0.02
    assert report["stock_selection"] == 0.007
    assert report["residual"] == 0.001


def test_random_baseline_reports_mean_p95_and_p99():
    price_panel = {
        "A": {"2026-06-09": 100.0, "2026-06-10": 110.0},
        "B": {"2026-06-09": 100.0, "2026-06-10": 120.0},
        "C": {"2026-06-09": 100.0, "2026-06-10": 90.0},
        "D": {"2026-06-09": 100.0, "2026-06-10": 80.0},
    }

    report = build_random_baseline(
        primary_return=0.12,
        price_panel=price_panel,
        candidate_pool=["A", "B", "C", "D"],
        start_date="2026-06-09",
        end_date="2026-06-10",
        picks_per_trial=2,
        trials=100,
        seed=7,
    )

    assert report["primary_return"] == 0.12
    assert report["trials"] == 100
    assert report["random_mean"] >= -0.2
    assert report["random_p95"] <= 0.2
    assert report["primary_vs_random_p95"] in {"PASS", "FAIL"}
