from __future__ import annotations

import calendar
from datetime import date
from typing import Any

from paper_trading_state import DailyPaperPnLRow, DailyPaperStateRow, RiskEventRow


def compute_paper_metrics(
    pnl_rows: list[DailyPaperPnLRow],
    state_rows: list[DailyPaperStateRow],
) -> dict[str, Any]:
    if not pnl_rows:
        return {}

    last_pnl = pnl_rows[-1]
    daily_hit_rate = sum(1 for row in pnl_rows if row.daily_hit) / len(pnl_rows)
    weekly_hits = 0
    weekly_total = 0
    for idx in range(4, len(pnl_rows)):
        window_return = sum(
            row.paper_daily_return_pct for row in pnl_rows[idx - 4 : idx + 1]
        )
        weekly_hits += 1 if window_return > 0 else 0
        weekly_total += 1
    weekly_hit_rate = weekly_hits / weekly_total if weekly_total else 0.0

    average_cash = (
        sum(row.cash_weight for row in state_rows) / len(state_rows)
        if state_rows
        else 0.0
    )
    exposures = [row.target_exposure for row in state_rows]
    exposure_std = 0.0
    if len(exposures) > 1:
        mean_exposure = sum(exposures) / len(exposures)
        exposure_std = (
            sum((value - mean_exposure) ** 2 for value in exposures)
            / (len(exposures) - 1)
        ) ** 0.5

    return {
        "n_days": len(pnl_rows),
        "paper_total_return_pct": last_pnl.paper_total_return_pct,
        "paper_ann_return_pct": last_pnl.paper_ann_return_pct,
        "realized_max_dd_pct": min(row.realized_max_dd_pct for row in pnl_rows),
        "daily_hit_rate": round(daily_hit_rate, 4),
        "weekly_hit_rate": round(weekly_hit_rate, 4),
        "average_cash_ratio": round(average_cash, 4),
        "exposure_stability_std": round(exposure_std, 4),
        "avg_estimated_tc_drag_bps": round(
            sum(row.estimated_tc_drag_bps for row in pnl_rows) / len(pnl_rows), 2
        ),
        "n_blocked_days": sum(1 for row in state_rows if row.orders_blocked),
        "n_manual_review_days": sum(
            1 for row in state_rows if row.manual_review_required
        ),
        "tracking_vs_qqq_pct": last_pnl.tracking_vs_qqq_pct,
        "tracking_vs_spy_pct": last_pnl.tracking_vs_spy_pct,
        "tracking_vs_smh_pct": last_pnl.tracking_vs_smh_pct,
        "tracking_vs_xlk_pct": last_pnl.tracking_vs_xlk_pct,
    }


def compute_graduation_verdict(
    state_rows: list[DailyPaperStateRow],
    pnl_rows: list[DailyPaperPnLRow],
    risk_events: list[RiskEventRow],
    min_trading_days: int = 30,
    max_allowed_drawdown_pct: float = -15.0,
    max_stale_price_events: int = 3,
) -> str:
    if len(pnl_rows) < min_trading_days:
        return "PAPER_TRADING_BLOCKED"

    if any(event.event_type == "WEIGHT_SUM_FAILURE" for event in risk_events):
        return "PAPER_TRADING_BLOCKED"

    stale_events = sum(1 for event in risk_events if event.event_type == "STALE_PRICE")
    if stale_events > max_stale_price_events:
        return "PAPER_TRADING_BLOCKED"

    unexplained_blocks = [
        row for row in state_rows if row.orders_blocked and not row.block_reason.strip()
    ]
    if unexplained_blocks:
        return "PAPER_TRADING_BLOCKED"

    max_drawdown = min((row.paper_drawdown_pct for row in state_rows), default=0.0)
    if max_drawdown <= max_allowed_drawdown_pct:
        return "PAPER_TRADING_UNSTABLE"

    if any(event.event_type == "EXPOSURE_JUMP" for event in risk_events):
        return "PAPER_TRADING_STABLE_WITH_WARNINGS"

    if any(event.severity == "STOP" for event in risk_events):
        return "PAPER_TRADING_STABLE_WITH_WARNINGS"

    if any(row.manual_review_required for row in state_rows):
        return "PAPER_TRADING_STABLE_WITH_WARNINGS"

    return "PAPER_TRADING_STABLE"


def _event_summary_lines(risk_events: list[RiskEventRow]) -> list[str]:
    counts: dict[str, int] = {}
    for event in risk_events:
        counts[event.event_type] = counts.get(event.event_type, 0) + 1
    if not counts:
        return ["- No risk events recorded."]
    return [f"- {event_type}: {count}" for event_type, count in sorted(counts.items())]


def generate_weekly_review(
    state_rows: list[DailyPaperStateRow],
    pnl_rows: list[DailyPaperPnLRow],
    risk_events: list[RiskEventRow],
    week_start: date,
    week_end: date,
) -> str:
    metrics = compute_paper_metrics(pnl_rows, state_rows)
    last_pnl = pnl_rows[-1] if pnl_rows else None
    blocked_days = [row for row in state_rows if row.orders_blocked]

    lines = [
        "# Phase 8.2 Weekly Review",
        f"**Period:** {week_start.isoformat()} to {week_end.isoformat()}",
        f"**Generated:** {date.today().isoformat()}",
        "**Strategy:** hybrid__vol20_basket50ma_dd10 (PRIMARY) | live_safe timing",
        "",
        "## Performance Summary",
        "| Metric | Value |",
        "|--------|-------|",
        f"| Paper NAV | ${last_pnl.paper_nav:,.2f} |"
        if last_pnl
        else "| Paper NAV | N/A |",
        f"| Total Return | {metrics.get('paper_total_return_pct', 0):.2f}% |",
        f"| Ann. Return | {metrics.get('paper_ann_return_pct', 0):.2f}% |",
        f"| Realized Max DD | {metrics.get('realized_max_dd_pct', 0):.2f}% |",
        f"| Daily Hit Rate | {metrics.get('daily_hit_rate', 0):.1%} |",
        f"| Avg Cash Ratio | {metrics.get('average_cash_ratio', 0):.1%} |",
        "",
        "## Benchmark Tracking (total return delta)",
        "| Benchmark | Tracking |",
        "|-----------|----------|",
        f"| vs QQQ | {metrics.get('tracking_vs_qqq_pct', 0):+.2f}% |",
        f"| vs SPY | {metrics.get('tracking_vs_spy_pct', 0):+.2f}% |",
        f"| vs SMH | {metrics.get('tracking_vs_smh_pct', 0):+.2f}% |",
        f"| vs XLK | {metrics.get('tracking_vs_xlk_pct', 0):+.2f}% |",
        "",
        "## Risk Events This Week",
        f"- Blocked days: {metrics.get('n_blocked_days', 0)}",
        f"- Manual review days: {metrics.get('n_manual_review_days', 0)}",
    ]
    lines.extend(_event_summary_lines(risk_events))

    if blocked_days:
        lines.append("")
        lines.append("**Blocked Days Detail:**")
        for row in blocked_days:
            lines.append(f"- {row.date}: {row.block_reason}")

    lines.extend(
        [
            "",
            "## Drawdown Status",
            f"- Current drawdown: {last_pnl.realized_max_dd_pct:.2f}%"
            if last_pnl
            else "- Current drawdown: N/A",
            f"- Level: {state_rows[-1].drawdown_level if state_rows else 'N/A'}",
            "",
            "---",
            "_Live trading: DISABLED | Broker connection: NONE_",
        ]
    )
    return "\n".join(lines)


def generate_monthly_review(
    state_rows: list[DailyPaperStateRow],
    pnl_rows: list[DailyPaperPnLRow],
    risk_events: list[RiskEventRow],
    month: date,
) -> str:
    metrics = compute_paper_metrics(pnl_rows, state_rows)
    verdict = compute_graduation_verdict(state_rows, pnl_rows, risk_events)
    last_pnl = pnl_rows[-1] if pnl_rows else None
    month_name = calendar.month_name[month.month]

    lines = [
        f"# Phase 8.2 Monthly Review - {month_name} {month.year}",
        f"**Generated:** {date.today().isoformat()}",
        "**Strategy:** hybrid__vol20_basket50ma_dd10 (PRIMARY) | live_safe timing",
        "**Stage:** Stage 0 Paper Trading",
        "",
        "## Graduation Verdict",
        f"**Current Verdict: {verdict}**",
        "",
        "### Criteria Status",
        f"- Trading days observed: {metrics.get('n_days', 0)} / 30 required",
        f"- Realized max drawdown: {metrics.get('realized_max_dd_pct', 0):.2f}% (threshold: -15%)",
        f"- Weight sum failures: {sum(1 for e in risk_events if e.event_type == 'WEIGHT_SUM_FAILURE')}",
        f"- Stale price events: {sum(1 for e in risk_events if e.event_type == 'STALE_PRICE')} (max: 3)",
        f"- Blocked days: {metrics.get('n_blocked_days', 0)}",
        f"- Manual review days: {metrics.get('n_manual_review_days', 0)}",
        "",
        "## Monthly Performance",
        "| Metric | Value |",
        "|--------|-------|",
        f"| Paper NAV | ${last_pnl.paper_nav:,.2f} |"
        if last_pnl
        else "| Paper NAV | N/A |",
        f"| Total Return | {metrics.get('paper_total_return_pct', 0):.2f}% |",
        f"| Ann. Return | {metrics.get('paper_ann_return_pct', 0):.2f}% |",
        f"| Realized Max DD | {metrics.get('realized_max_dd_pct', 0):.2f}% |",
        f"| Daily Hit Rate | {metrics.get('daily_hit_rate', 0):.1%} |",
        f"| Weekly Hit Rate | {metrics.get('weekly_hit_rate', 0):.1%} |",
        f"| Avg Cash | {metrics.get('average_cash_ratio', 0):.1%} |",
        f"| Exposure Std Dev | {metrics.get('exposure_stability_std', 0):.4f} |",
        f"| Avg TC Drag | {metrics.get('avg_estimated_tc_drag_bps', 0):.1f} bps |",
        "",
        "## Benchmark Comparison",
        "| Benchmark | Tracking (total return delta) |",
        "|-----------|-------------------------------|",
        f"| vs QQQ | {metrics.get('tracking_vs_qqq_pct', 0):+.2f}% |",
        f"| vs SPY | {metrics.get('tracking_vs_spy_pct', 0):+.2f}% |",
        f"| vs SMH | {metrics.get('tracking_vs_smh_pct', 0):+.2f}% |",
        f"| vs XLK | {metrics.get('tracking_vs_xlk_pct', 0):+.2f}% |",
        "",
        "## Performance Expectation Check",
        "Normal expected range for vol20: 20-45% annualized, max DD -25% to -45%.",
        "**2024-2026 returns are labeled EXCEPTIONAL and must not be used as forward baseline.**",
        "",
        "## Risk Event Log Summary",
    ]
    lines.extend(_event_summary_lines(risk_events))
    lines.extend(
        [
            "",
            "---",
            "_Live trading: DISABLED | Broker connection: NONE | full_v2_aggressive: SHADOW_ONLY_",
        ]
    )
    return "\n".join(lines)
