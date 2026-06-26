import os
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from paper_trading_state import DailyPaperOrderRow, DailyPaperPnLRow, DailyPaperStateRow, RiskEventRow
from trade_transparency import (
    build_transparency_artifacts,
    explain_day,
    theme_for_ticker,
    write_artifacts,
)


def _state(date_str: str, nav: float = 10000.0, exposure: float = 1.0) -> DailyPaperStateRow:
    return DailyPaperStateRow(
        date=date_str,
        trading_day_index=0 if date_str.endswith("01") else 1,
        target_exposure=exposure,
        cash_weight=round(1.0 - exposure, 6),
        risk_state="FULL",
        trigger_reason="full_exposure",
        paper_nav=nav,
        paper_peak_nav=nav,
        paper_drawdown_pct=0.0,
        drawdown_level="OK",
        orders_blocked=False,
        block_reason="",
        manual_review_required=False,
        exposure_jump_pp=0.0,
        shadow_verdict="FULL",
    )


def _order(date_str: str, ticker: str, weight: float) -> DailyPaperOrderRow:
    return DailyPaperOrderRow(
        date=date_str,
        strategy_name="hybrid__vol20_basket50ma_dd10",
        ticker=ticker,
        target_weight=weight,
        shadow_action="HOLD",
        blocked=False,
        block_reason="",
    )


def _pnl(date_str: str, nav: float) -> DailyPaperPnLRow:
    return DailyPaperPnLRow(
        date=date_str,
        trading_day_index=0 if date_str.endswith("01") else 1,
        paper_nav=nav,
        paper_daily_return_pct=0.0,
        paper_total_return_pct=0.0,
        paper_ann_return_pct=0.0,
        realized_max_dd_pct=0.0,
        static_basket_nav=100.0,
        qqq_nav=100.0,
        spy_nav=100.0,
        smh_nav=100.0,
        xlk_nav=100.0,
        daily_hit=False,
        tracking_vs_qqq_pct=0.0,
        tracking_vs_spy_pct=0.0,
        tracking_vs_smh_pct=0.0,
        tracking_vs_xlk_pct=0.0,
        estimated_tc_drag_bps=0.0,
    )


def test_theme_mapping():
    assert theme_for_ticker("IONQ") == "Quantum"
    assert theme_for_ticker("RKLB") == "Space"
    assert theme_for_ticker("OKLO") == "Energy"
    assert theme_for_ticker("VRT") == "Power/Grid"
    assert theme_for_ticker("AAPL") == "AI"


def test_build_transparency_artifacts_and_explain_day(tmp_path):
    state_rows = [_state("2026-06-01"), _state("2026-06-02")]
    order_rows = [
        _order("2026-06-01", "AAPL", 0.5),
        _order("2026-06-01", "NVDA", 0.5),
        _order("2026-06-02", "AAPL", 0.5),
        _order("2026-06-02", "NVDA", 0.5),
    ]
    pnl_rows = [_pnl("2026-06-01", 10000.0), _pnl("2026-06-02", 10000.0)]
    risk_rows = [RiskEventRow(date="2026-06-02", event_type="INFO_ONLY", severity="INFO", description="noop", blocked=False)]
    prices = {
        "AAPL": {date(2026, 6, 1): 100.0, date(2026, 6, 2): 110.0},
        "NVDA": {date(2026, 6, 1): 100.0, date(2026, 6, 2): 90.0},
    }

    artifacts = build_transparency_artifacts(
        state_rows=state_rows,
        order_rows=order_rows,
        pnl_rows=pnl_rows,
        risk_rows=risk_rows,
        prices=prices,
        tickers=["AAPL", "NVDA"],
        strategy_id="hybrid__vol20_basket50ma_dd10",
        timing_mode="live_safe",
        basket_name="et_plus_energy",
        initial_notional=10000.0,
    )

    assert artifacts.final_verdict == "TRADE_TRANSPARENCY_COMPLETE_WITH_WARNINGS" or artifacts.final_verdict == "TRADE_TRANSPARENCY_COMPLETE"
    assert len(artifacts.trade_ledger_rows) == 4
    assert len(artifacts.position_history_rows) == 4
    assert len(artifacts.pnl_attribution_rows) == 4
    assert artifacts.decision_traces[1]["decision_path"][-1] == "no_rebalance_needed"
    assert any(row.action == "REBALANCE" for row in artifacts.trade_ledger_rows if row.date == "2026-06-02")

    write_artifacts(root_dir=tmp_path, artifacts=artifacts)
    payload = explain_day("2026-06-02", load_from=tmp_path)
    assert payload["risk_state"] == "FULL"
    assert payload["active_controls"] == []
    assert payload["trades"]
    assert payload["top_contributors"]
    assert payload["top_detractors"]
    assert "trade_day_report_available" in payload["warnings"]
