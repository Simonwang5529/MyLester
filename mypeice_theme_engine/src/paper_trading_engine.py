from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from paper_trading_risk import assess_drawdown_level, run_all_risk_checks
from paper_trading_state import (
    DailyPaperOrderRow,
    DailyPaperPnLRow,
    DailyPaperStateRow,
    RiskEventRow,
)
from risk_engine import compute_daily_risk_decisions


_BASKET_INDEX_INIT = 100.0


@dataclass
class PaperTradingSession:
    paper_nav: float
    paper_peak_nav: float
    initial_paper_nav: float
    previous_signal_exposure: float
    trading_day_index: int
    dates_history: list[date] = field(default_factory=list)
    basket_index: dict[date, float] = field(default_factory=dict)
    basket_returns: dict[date, float] = field(default_factory=dict)
    ticker_prev_prices: dict[str, float] = field(default_factory=dict)
    benchmark_navs: dict[str, float] = field(default_factory=dict)
    benchmark_prev_prices: dict[str, float] = field(default_factory=dict)
    static_basket_nav: float = _BASKET_INDEX_INIT
    static_basket_prev_prices: dict[str, float] = field(default_factory=dict)

    @classmethod
    def new(cls, initial_paper_nav: float = 10_000.0) -> "PaperTradingSession":
        return cls(
            paper_nav=initial_paper_nav,
            paper_peak_nav=initial_paper_nav,
            initial_paper_nav=initial_paper_nav,
            previous_signal_exposure=1.0,
            trading_day_index=0,
        )


def compute_basket_return(
    tickers: list[str],
    today_prices: dict[str, float],
    prev_prices: dict[str, float],
) -> float | None:
    valid_returns = [
        today_prices[t] / prev_prices[t] - 1.0
        for t in tickers
        if t in today_prices
        and t in prev_prices
        and today_prices[t] > 0
        and prev_prices[t] > 0
    ]
    if len(valid_returns) < 2:
        return None
    return sum(valid_returns) / len(valid_returns)


def compute_target_weights(
    tickers: list[str],
    target_exposure: float,
    today_prices: dict[str, float],
) -> dict[str, float]:
    available = [t for t in tickers if t in today_prices and today_prices[t] > 0]
    if not available or target_exposure == 0.0:
        return {t: 0.0 for t in tickers}
    per_ticker = target_exposure / len(available)
    return {t: per_ticker if t in available else 0.0 for t in tickers}


def estimate_tc_drag_bps(
    prev_exposure: float,
    new_exposure: float,
    tc_bps: int = 10,
    slip_bps: int = 10,
) -> float:
    return abs(new_exposure - prev_exposure) * (tc_bps + slip_bps)


def _update_benchmark_navs(
    benchmark_prices: dict[str, float], session: PaperTradingSession, is_day0: bool
) -> None:
    for benchmark, price in benchmark_prices.items():
        if price <= 0:
            continue
        if is_day0 or benchmark not in session.benchmark_prev_prices:
            session.benchmark_navs[benchmark] = session.benchmark_navs.get(
                benchmark, _BASKET_INDEX_INIT
            )
        elif session.benchmark_prev_prices[benchmark] > 0:
            daily_return = price / session.benchmark_prev_prices[benchmark] - 1.0
            session.benchmark_navs[benchmark] = session.benchmark_navs.get(
                benchmark, _BASKET_INDEX_INIT
            ) * (1.0 + daily_return)
        session.benchmark_prev_prices[benchmark] = price


def _tracking_delta_pct(
    paper_nav: float,
    initial_paper_nav: float,
    benchmark_nav: float,
) -> float:
    paper_total_return = paper_nav / initial_paper_nav - 1.0
    benchmark_total_return = benchmark_nav / _BASKET_INDEX_INIT - 1.0
    return round((paper_total_return - benchmark_total_return) * 100.0, 4)


def run_paper_day(
    today: date,
    ticker_prices: dict[str, float],
    benchmark_prices: dict[str, float],
    session: PaperTradingSession,
    tickers: list[str],
    strategy_rules: dict[str, Any],
    strategy_name: str,
    config: dict[str, Any],
) -> tuple[
    DailyPaperStateRow,
    list[DailyPaperOrderRow],
    DailyPaperPnLRow,
    list[RiskEventRow],
    PaperTradingSession,
]:
    date_str = today.isoformat()
    is_day0 = len(session.dates_history) == 0
    tc_bps = int(config.get("tc_bps", 10))
    slip_bps = int(config.get("slip_bps", 10))
    jump_threshold = float(config.get("exposure_jump_threshold_pp", 0.25))
    weight_tolerance = float(config.get("weight_sum_tolerance", 0.01))

    if is_day0:
        basket_idx_today = _BASKET_INDEX_INIT
        basket_ret_today = 0.0
    else:
        basket_ret = compute_basket_return(
            tickers, ticker_prices, session.ticker_prev_prices
        )
        basket_ret_today = basket_ret if basket_ret is not None else 0.0
        prev_idx = session.basket_index[session.dates_history[-1]]
        basket_idx_today = prev_idx * (1.0 + basket_ret_today)
        session.basket_returns[today] = basket_ret_today

    _update_benchmark_navs(benchmark_prices, session, is_day0)

    if is_day0:
        session.static_basket_nav = _BASKET_INDEX_INIT
    else:
        static_ret = compute_basket_return(
            tickers, ticker_prices, session.static_basket_prev_prices
        )
        if static_ret is not None:
            session.static_basket_nav *= 1.0 + static_ret

    session.basket_index[today] = basket_idx_today
    session.dates_history.append(today)

    executed_exposure = session.previous_signal_exposure
    paper_daily_ret = 0.0 if is_day0 else executed_exposure * basket_ret_today
    session.paper_nav *= 1.0 + paper_daily_ret
    session.paper_peak_nav = max(session.paper_peak_nav, session.paper_nav)
    paper_dd_pct = (session.paper_nav / session.paper_peak_nav - 1.0) * 100.0

    decisions = compute_daily_risk_decisions(
        trading_dates=session.dates_history,
        basket_returns=session.basket_returns,
        basket_index=session.basket_index,
        rules=strategy_rules,
    )
    decision = decisions[-1]
    target_exposure = float(decision.target_exposure)
    weights = compute_target_weights(tickers, target_exposure, ticker_prices)

    prev_prices_for_check = None if is_day0 else session.ticker_prev_prices
    orders_blocked, manual_review, risk_events = run_all_risk_checks(
        date_str=date_str,
        risk_state=decision.risk_state,
        prices=ticker_prices,
        required_tickers=tickers,
        weights=weights,
        target_exposure=target_exposure,
        prev_exposure=session.previous_signal_exposure,
        paper_drawdown_pct=paper_dd_pct,
        prev_prices=prev_prices_for_check,
        exposure_jump_threshold_pp=jump_threshold,
        weight_sum_tolerance=weight_tolerance,
    )

    signal_for_tomorrow = (
        session.previous_signal_exposure if orders_blocked else target_exposure
    )
    tc_drag_bps = estimate_tc_drag_bps(
        session.previous_signal_exposure, signal_for_tomorrow, tc_bps, slip_bps
    )
    block_reason = "; ".join(e.description for e in risk_events if e.blocked)

    total_return_pct = (session.paper_nav / session.initial_paper_nav - 1.0) * 100.0
    years_elapsed = session.trading_day_index / 252.0
    ann_return_pct = (
        ((session.paper_nav / session.initial_paper_nav) ** (1.0 / years_elapsed) - 1.0)
        * 100.0
        if years_elapsed > 0
        else 0.0
    )
    drawdown_level = assess_drawdown_level(paper_dd_pct)
    qqq_nav = session.benchmark_navs.get("QQQ", _BASKET_INDEX_INIT)
    spy_nav = session.benchmark_navs.get("SPY", _BASKET_INDEX_INIT)
    smh_nav = session.benchmark_navs.get("SMH", _BASKET_INDEX_INIT)
    xlk_nav = session.benchmark_navs.get("XLK", _BASKET_INDEX_INIT)

    state_row = DailyPaperStateRow(
        date=date_str,
        trading_day_index=session.trading_day_index,
        target_exposure=round(target_exposure, 6),
        cash_weight=round(1.0 - target_exposure, 6),
        risk_state=decision.risk_state,
        trigger_reason=decision.trigger_reason,
        paper_nav=round(session.paper_nav, 4),
        paper_peak_nav=round(session.paper_peak_nav, 4),
        paper_drawdown_pct=round(paper_dd_pct, 4),
        drawdown_level=drawdown_level,
        orders_blocked=orders_blocked,
        block_reason=block_reason,
        manual_review_required=manual_review,
        exposure_jump_pp=round(abs(target_exposure - session.previous_signal_exposure), 4),
        shadow_verdict=decision.risk_state,
    )

    orders: list[DailyPaperOrderRow] = []
    previous_per_ticker = (
        session.previous_signal_exposure / len(tickers) if tickers else 0.0
    )
    for ticker in tickers:
        if orders_blocked:
            orders.append(
                DailyPaperOrderRow(
                    date=date_str,
                    strategy_name=strategy_name,
                    ticker=ticker,
                    target_weight=0.0,
                    shadow_action="BLOCKED",
                    blocked=True,
                    block_reason=block_reason,
                )
            )
            continue

        target_weight = weights.get(ticker, 0.0)
        if target_weight > previous_per_ticker + 0.01:
            action = "BUY"
        elif target_weight < previous_per_ticker - 0.01:
            action = "SELL"
        else:
            action = "HOLD"
        orders.append(
            DailyPaperOrderRow(
                date=date_str,
                strategy_name=strategy_name,
                ticker=ticker,
                target_weight=round(target_weight, 6),
                shadow_action=action,
                blocked=False,
                block_reason="",
            )
        )

    pnl_row = DailyPaperPnLRow(
        date=date_str,
        trading_day_index=session.trading_day_index,
        paper_nav=round(session.paper_nav, 4),
        paper_daily_return_pct=round(paper_daily_ret * 100.0, 4),
        paper_total_return_pct=round(total_return_pct, 4),
        paper_ann_return_pct=round(ann_return_pct, 4),
        realized_max_dd_pct=round(paper_dd_pct, 4),
        static_basket_nav=round(session.static_basket_nav, 4),
        qqq_nav=round(qqq_nav, 4),
        spy_nav=round(spy_nav, 4),
        smh_nav=round(smh_nav, 4),
        xlk_nav=round(xlk_nav, 4),
        daily_hit=paper_daily_ret > 0,
        tracking_vs_qqq_pct=_tracking_delta_pct(
            session.paper_nav, session.initial_paper_nav, qqq_nav
        ),
        tracking_vs_spy_pct=_tracking_delta_pct(
            session.paper_nav, session.initial_paper_nav, spy_nav
        ),
        tracking_vs_smh_pct=_tracking_delta_pct(
            session.paper_nav, session.initial_paper_nav, smh_nav
        ),
        tracking_vs_xlk_pct=_tracking_delta_pct(
            session.paper_nav, session.initial_paper_nav, xlk_nav
        ),
        estimated_tc_drag_bps=round(tc_drag_bps, 2),
    )

    session.previous_signal_exposure = signal_for_tomorrow
    session.trading_day_index += 1
    for ticker in tickers:
        if ticker in ticker_prices and ticker_prices[ticker] > 0:
            session.ticker_prev_prices[ticker] = ticker_prices[ticker]
            session.static_basket_prev_prices[ticker] = ticker_prices[ticker]

    return state_row, orders, pnl_row, risk_events, session
