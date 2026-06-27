import sys, os, tempfile
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from paper_trading_state import (
    DailyPaperStateRow, DailyPaperOrderRow, DailyPaperPnLRow, RiskEventRow,
    write_csv, read_csv_rows,
)


def _state_row(date_str: str = "2026-06-09", day: int = 0) -> DailyPaperStateRow:
    return DailyPaperStateRow(
        date=date_str,
        trading_day_index=day,
        target_exposure=0.75,
        cash_weight=0.25,
        risk_state="REDUCED",
        trigger_reason="vol_target:20%",
        paper_nav=10050.0,
        paper_peak_nav=10050.0,
        paper_drawdown_pct=0.0,
        drawdown_level="OK",
        orders_blocked=False,
        block_reason="",
        manual_review_required=False,
        exposure_jump_pp=0.0,
        shadow_verdict="REDUCED",
    )


def test_daily_paper_state_row_fields():
    row = _state_row()
    assert row.date == "2026-06-09"
    assert row.trading_day_index == 0
    assert isinstance(row.orders_blocked, bool)
    assert isinstance(row.paper_nav, float)


def test_write_csv_creates_file_with_header(tmp_path):
    path = tmp_path / "state.csv"
    write_csv([_state_row()], path)
    assert path.exists()
    content = path.read_text()
    assert "date" in content
    assert "paper_nav" in content
    assert "2026-06-09" in content


def test_write_csv_appends_on_second_call(tmp_path):
    path = tmp_path / "state.csv"
    write_csv([_state_row("2026-06-09", 0)], path)
    write_csv([_state_row("2026-06-10", 1)], path)
    lines = path.read_text().strip().split("\n")
    # 1 header + 2 data rows
    assert len(lines) == 3


def test_write_csv_no_duplicate_header(tmp_path):
    path = tmp_path / "state.csv"
    write_csv([_state_row("2026-06-09")], path)
    write_csv([_state_row("2026-06-10")], path)
    content = path.read_text()
    assert content.count("trading_day_index") == 1  # header appears once


def test_read_csv_rows_roundtrip(tmp_path):
    path = tmp_path / "state.csv"
    original = _state_row("2026-06-09", 5)
    write_csv([original], path)
    rows = read_csv_rows(path, DailyPaperStateRow)
    assert len(rows) == 1
    assert rows[0].date == "2026-06-09"
    assert rows[0].trading_day_index == 5
    assert abs(rows[0].target_exposure - 0.75) < 1e-9
    assert rows[0].orders_blocked is False


def test_read_csv_rows_empty_file(tmp_path):
    path = tmp_path / "missing.csv"
    rows = read_csv_rows(path, DailyPaperStateRow)
    assert rows == []


def test_risk_event_row_fields():
    row = RiskEventRow(
        date="2026-06-09",
        event_type="MISSING_PRICE",
        severity="BLOCK",
        description="Missing prices for: ['SMCI']",
        blocked=True,
    )
    assert row.severity == "BLOCK"
    assert row.blocked is True


def test_pnl_row_has_benchmark_fields():
    row = DailyPaperPnLRow(
        date="2026-06-09",
        trading_day_index=1,
        paper_nav=10050.0,
        paper_daily_return_pct=0.5,
        paper_total_return_pct=0.5,
        paper_ann_return_pct=8.0,
        realized_max_dd_pct=0.0,
        static_basket_nav=100.4,
        qqq_nav=100.3,
        spy_nav=100.2,
        smh_nav=100.1,
        xlk_nav=100.0,
        daily_hit=True,
        tracking_vs_qqq_pct=0.2,
        tracking_vs_spy_pct=0.3,
        tracking_vs_smh_pct=0.4,
        tracking_vs_xlk_pct=0.5,
        estimated_tc_drag_bps=0.0,
    )
    assert row.qqq_nav == 100.3
    assert row.daily_hit is True


def test_order_row_fields():
    row = DailyPaperOrderRow(
        date="2026-06-09",
        strategy_name="hybrid__vol20_basket50ma_dd10",
        ticker="NVDA",
        target_weight=0.03125,
        shadow_action="BUY",
        blocked=False,
        block_reason="",
    )
    assert row.shadow_action == "BUY"
    assert abs(row.target_weight - 0.03125) < 1e-9
