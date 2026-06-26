import os
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from paper_trading_reports import (
    compute_graduation_verdict,
    compute_paper_metrics,
    generate_monthly_review,
    generate_weekly_review,
)
from paper_trading_state import DailyPaperPnLRow, DailyPaperStateRow, RiskEventRow


def _state(
    date_str: str,
    blocked: bool = False,
    dd_pct: float = 0.0,
    manual_review: bool = False,
) -> DailyPaperStateRow:
    return DailyPaperStateRow(
        date=date_str,
        trading_day_index=0,
        target_exposure=1.0,
        cash_weight=0.0,
        risk_state="FULL",
        trigger_reason="full_exposure",
        paper_nav=10000.0,
        paper_peak_nav=10000.0,
        paper_drawdown_pct=dd_pct,
        drawdown_level="OK",
        orders_blocked=blocked,
        block_reason="" if not blocked else "MISSING_PRICE",
        manual_review_required=manual_review,
        exposure_jump_pp=0.0,
        shadow_verdict="FULL",
    )


def _pnl(
    date_str: str, nav: float = 10050.0, daily_ret_pct: float = 0.5
) -> DailyPaperPnLRow:
    return DailyPaperPnLRow(
        date=date_str,
        trading_day_index=1,
        paper_nav=nav,
        paper_daily_return_pct=daily_ret_pct,
        paper_total_return_pct=0.5,
        paper_ann_return_pct=12.0,
        realized_max_dd_pct=0.0,
        static_basket_nav=100.3,
        qqq_nav=100.2,
        spy_nav=100.1,
        smh_nav=100.0,
        xlk_nav=99.9,
        daily_hit=daily_ret_pct > 0,
        tracking_vs_qqq_pct=0.3,
        tracking_vs_spy_pct=0.4,
        tracking_vs_smh_pct=0.5,
        tracking_vs_xlk_pct=0.6,
        estimated_tc_drag_bps=0.0,
    )


def test_graduation_blocked_insufficient_days():
    state_rows = [_state(f"2026-06-{i:02d}") for i in range(1, 20)]
    pnl_rows = [_pnl(f"2026-06-{i:02d}") for i in range(1, 20)]
    verdict = compute_graduation_verdict(state_rows, pnl_rows, [], min_trading_days=30)
    assert verdict == "PAPER_TRADING_BLOCKED"


def test_graduation_blocked_weight_sum_failure():
    state_rows = [_state(f"2026-06-{i:02d}") for i in range(1, 32)]
    pnl_rows = [_pnl(f"2026-06-{i:02d}") for i in range(1, 32)]
    events = [
        RiskEventRow(
            date="2026-06-15",
            event_type="WEIGHT_SUM_FAILURE",
            severity="BLOCK",
            description="sum mismatch",
            blocked=True,
        )
    ]
    verdict = compute_graduation_verdict(
        state_rows, pnl_rows, events, min_trading_days=30
    )
    assert verdict == "PAPER_TRADING_BLOCKED"


def test_graduation_unstable_drawdown_exceeds_15pct():
    state_rows = [_state(f"2026-06-{i:02d}", dd_pct=-16.0) for i in range(1, 32)]
    pnl_rows = [_pnl(f"2026-06-{i:02d}") for i in range(1, 32)]
    verdict = compute_graduation_verdict(state_rows, pnl_rows, [], min_trading_days=30)
    assert verdict == "PAPER_TRADING_UNSTABLE"


def test_graduation_stable_with_warnings_manual_reviews():
    state_rows = [_state(f"2026-06-{i:02d}") for i in range(1, 32)]
    pnl_rows = [_pnl(f"2026-06-{i:02d}") for i in range(1, 32)]
    events = [
        RiskEventRow(
            date="2026-06-15",
            event_type="EXPOSURE_JUMP",
            severity="WARNING",
            description="jump",
            blocked=False,
        )
    ]
    verdict = compute_graduation_verdict(
        state_rows, pnl_rows, events, min_trading_days=30
    )
    assert verdict == "PAPER_TRADING_STABLE_WITH_WARNINGS"


def test_graduation_stable_clean_run():
    dates = [f"2026-07-{i + 1:02d}" for i in range(31)]
    state_rows = [_state(d) for d in dates]
    pnl_rows = [_pnl(d) for d in dates]
    verdict = compute_graduation_verdict(state_rows, pnl_rows, [], min_trading_days=30)
    assert verdict == "PAPER_TRADING_STABLE"


def test_graduation_blocked_repeated_stale_price():
    state_rows = [_state(f"2026-07-{i + 1:02d}") for i in range(31)]
    pnl_rows = [_pnl(f"2026-07-{i + 1:02d}") for i in range(31)]
    events = [
        RiskEventRow(
            date=f"2026-07-{i + 1:02d}",
            event_type="STALE_PRICE",
            severity="BLOCK",
            description="stale",
            blocked=True,
        )
        for i in range(4)
    ]
    verdict = compute_graduation_verdict(
        state_rows, pnl_rows, events, min_trading_days=30
    )
    assert verdict == "PAPER_TRADING_BLOCKED"


def test_paper_metrics_keys():
    pnl_rows = [_pnl(f"2026-07-{i + 1:02d}", nav=10000.0 + i * 10) for i in range(10)]
    state_rows = [_state(f"2026-07-{i + 1:02d}") for i in range(10)]
    metrics = compute_paper_metrics(pnl_rows, state_rows)
    required = {
        "paper_total_return_pct",
        "paper_ann_return_pct",
        "realized_max_dd_pct",
        "daily_hit_rate",
        "average_cash_ratio",
        "n_blocked_days",
        "n_manual_review_days",
    }
    assert required.issubset(set(metrics.keys()))


def test_paper_metrics_blocked_day_count():
    state_rows = [_state(f"2026-07-{i + 1:02d}", blocked=(i == 3)) for i in range(5)]
    pnl_rows = [_pnl(f"2026-07-{i + 1:02d}") for i in range(5)]
    metrics = compute_paper_metrics(pnl_rows, state_rows)
    assert metrics["n_blocked_days"] == 1


def test_paper_metrics_daily_hit_rate():
    pnl_rows = [
        _pnl("2026-07-01", daily_ret_pct=0.5),
        _pnl("2026-07-02", daily_ret_pct=-0.3),
        _pnl("2026-07-03", daily_ret_pct=0.1),
        _pnl("2026-07-04", daily_ret_pct=0.0),
    ]
    state_rows = [_state(f"2026-07-0{i + 1}") for i in range(4)]
    metrics = compute_paper_metrics(pnl_rows, state_rows)
    assert abs(metrics["daily_hit_rate"] - 0.5) < 1e-9


def test_weekly_review_returns_markdown():
    state_rows = [_state(f"2026-07-{i + 1:02d}") for i in range(5)]
    pnl_rows = [_pnl(f"2026-07-{i + 1:02d}") for i in range(5)]
    md = generate_weekly_review(
        state_rows=state_rows,
        pnl_rows=pnl_rows,
        risk_events=[],
        week_start=date(2026, 7, 1),
        week_end=date(2026, 7, 7),
    )
    assert "# Phase 8.2 Weekly Review" in md
    assert "2026-07-01" in md
    assert "blocked" in md.lower() or "hit" in md.lower()


def test_monthly_review_returns_markdown():
    dates = [f"2026-07-{i + 1:02d}" for i in range(20)]
    state_rows = [_state(d) for d in dates]
    pnl_rows = [_pnl(d) for d in dates]
    md = generate_monthly_review(
        state_rows=state_rows,
        pnl_rows=pnl_rows,
        risk_events=[],
        month=date(2026, 7, 1),
    )
    assert "# Phase 8.2 Monthly Review" in md
    assert "July" in md
    assert "graduation" in md.lower() or "verdict" in md.lower()
