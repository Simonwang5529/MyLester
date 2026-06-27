import os
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from phase84_daily_paper_ops import (  # noqa: E402
    DAILY_ALREADY_EXISTS,
    DAILY_ACCEPTED,
    DAILY_READY,
    _format_console_verdict,
    _guardrail_status,
    _run_backfill,
    _run_one_day,
    _stale_price_status,
    select_common_dates_in_range,
    select_latest_common_close,
)
from phase82_paper_trading_runner import load_config, load_strategy_rules  # noqa: E402
from paper_trading_engine import PaperTradingSession  # noqa: E402
from paper_trading_state import DailyPaperStateRow, DailyPaperPnLRow, RiskEventRow, read_csv_rows, write_csv  # noqa: E402


def _basket_tickers():
    config = load_config()
    return config, list(config["benchmarks"]), [
        "NVDA",
        "AMD",
        "AVGO",
        "CRDO",
        "SMCI",
        "ALAB",
        "VRT",
        "MSFT",
        "GOOGL",
        "AAPL",
        "AMZN",
        "META",
        "TSLA",
        "PLTR",
        "APP",
        "RBRK",
        "NU",
        "HIMS",
        "IONQ",
        "RGTI",
        "QBTS",
        "RKLB",
        "ASTS",
        "OKLO",
    ]


def _price_grid(tickers: list[str], benchmarks: list[str], dates: list[date]) -> tuple[dict[str, dict[date, float]], dict[str, dict[date, float]]]:
    ticker_prices = {
        ticker: {d: 100.0 + idx + i for i, d in enumerate(dates)}
        for idx, ticker in enumerate(tickers)
    }
    benchmark_prices = {
        bench: {d: 100.0 + idx + i for i, d in enumerate(dates)}
        for idx, bench in enumerate(benchmarks)
    }
    return ticker_prices, benchmark_prices


def _write_existing_rows(state_path, pnl_path, risk_path, date_str="2026-06-08"):
    write_csv(
        [
            DailyPaperStateRow(
                date=date_str,
                trading_day_index=0,
                target_exposure=1.0,
                cash_weight=0.0,
                risk_state="FULL",
                trigger_reason="full_exposure",
                paper_nav=10000.0,
                paper_peak_nav=10000.0,
                paper_drawdown_pct=0.0,
                drawdown_level="OK",
                orders_blocked=False,
                block_reason="",
                manual_review_required=False,
                exposure_jump_pp=0.0,
                shadow_verdict="FULL",
            )
        ],
        state_path,
    )
    write_csv(
        [
            DailyPaperPnLRow(
                date=date_str,
                trading_day_index=0,
                paper_nav=10000.0,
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
        ],
        pnl_path,
    )
    write_csv(
        [
            RiskEventRow(
                date=date_str,
                event_type="DAILY_OPS_SUMMARY",
                severity="INFO",
                description="seed",
                blocked=False,
            )
        ],
        risk_path,
    )


def test_select_latest_common_close_steps_back_to_common_date():
    config, benchmarks, tickers = _basket_tickers()
    dates = [date(2026, 6, 4), date(2026, 6, 5), date(2026, 6, 8)]
    ticker_prices, _ = _price_grid(tickers, benchmarks, dates)
    ticker_prices[tickers[0]] = {
        date(2026, 6, 4): 100.0,
        date(2026, 6, 5): 101.0,
    }

    selection = select_latest_common_close(ticker_prices, tickers)
    assert selection["selected_close_date"] == "2026-06-05"
    assert selection["raw_latest_dates_by_ticker"][tickers[0]] == "2026-06-05"
    assert "2026-06-08" in selection["excluded_dates_due_to_missing_prices"]
    assert selection["missing_tickers_if_any"] == []


def test_duplicate_day_noop_behavior(tmp_path):
    config, benchmarks, tickers = _basket_tickers()
    state_path = tmp_path / "state.csv"
    order_path = tmp_path / "orders.csv"
    pnl_path = tmp_path / "pnl.csv"
    risk_path = tmp_path / "risk.csv"
    _write_existing_rows(state_path, pnl_path, risk_path, "2026-06-08")

    dates = [date(2026, 6, 7), date(2026, 6, 8)]
    ticker_prices, benchmark_prices = _price_grid(tickers, benchmarks, dates)
    strategy_rules = load_strategy_rules(config["primary_strategy"]["name"])
    session = PaperTradingSession.new(initial_paper_nav=10_000.0)

    report, rebuilt = _run_one_day(
        selected_date=date(2026, 6, 8),
        config=config,
        strategy_rules=strategy_rules,
        tickers=tickers,
        benchmarks=benchmarks,
        ticker_prices=ticker_prices,
        benchmark_prices=benchmark_prices,
        state_path=state_path,
        order_path=order_path,
        pnl_path=pnl_path,
        risk_path=risk_path,
        force_rerun=False,
        existing_dates={date(2026, 6, 8)},
        stale_reference_prices=ticker_prices,
        session=session,
        existing_max_date=date(2026, 6, 8),
    )

    assert report["daily_verdict"] == DAILY_ALREADY_EXISTS
    assert report["duplicate_day_status"] == "already_exists"
    assert rebuilt is None
    assert len(read_csv_rows(state_path, DailyPaperStateRow)) == 1


def test_append_only_invariant(tmp_path):
    config, benchmarks, tickers = _basket_tickers()
    state_path = tmp_path / "state.csv"
    order_path = tmp_path / "orders.csv"
    pnl_path = tmp_path / "pnl.csv"
    risk_path = tmp_path / "risk.csv"
    dates = [date(2026, 6, 7), date(2026, 6, 8)]
    ticker_prices, benchmark_prices = _price_grid(tickers, benchmarks, dates)
    strategy_rules = load_strategy_rules(config["primary_strategy"]["name"])
    session = PaperTradingSession.new(initial_paper_nav=10_000.0)

    report1, session = _run_one_day(
        selected_date=date(2026, 6, 8),
        config=config,
        strategy_rules=strategy_rules,
        tickers=tickers,
        benchmarks=benchmarks,
        ticker_prices=ticker_prices,
        benchmark_prices=benchmark_prices,
        state_path=state_path,
        order_path=order_path,
        pnl_path=pnl_path,
        risk_path=risk_path,
        force_rerun=False,
        existing_dates=set(),
        stale_reference_prices=ticker_prices,
        session=session,
        existing_max_date=None,
    )
    assert report1["daily_verdict"] == DAILY_ACCEPTED
    assert len(read_csv_rows(state_path, DailyPaperStateRow)) == 1

    report2, session2 = _run_one_day(
        selected_date=date(2026, 6, 8),
        config=config,
        strategy_rules=strategy_rules,
        tickers=tickers,
        benchmarks=benchmarks,
        ticker_prices=ticker_prices,
        benchmark_prices=benchmark_prices,
        state_path=state_path,
        order_path=order_path,
        pnl_path=pnl_path,
        risk_path=risk_path,
        force_rerun=False,
        existing_dates={date(2026, 6, 8)},
        stale_reference_prices=ticker_prices,
        session=session,
        existing_max_date=date(2026, 6, 8),
    )
    assert report2["duplicate_day_status"] == "already_exists"
    assert session2 is None
    assert len(read_csv_rows(state_path, DailyPaperStateRow)) == 1


def test_broker_live_guardrail_abort():
    ok, status, details = _guardrail_status(
        {
            "broker_connection": "alpaca",
            "live_trading_enabled": True,
            "order_destination": "live_broker",
        }
    )
    assert not ok
    assert status == "ABORTED"
    assert details["broker_connection"] == "alpaca"


def test_stale_price_classification_logging():
    stale_status = _stale_price_status(
        [
            RiskEventRow(
                date="2026-06-09",
                event_type="STALE_PRICE",
                severity="BLOCK",
                description="Stale prices unchanged from prior day: ['NVDA']",
                blocked=True,
            )
        ],
        ["NVDA", "AMD", "AVGO", "MSFT"],
    )
    assert stale_status["classification"] == "isolated_same_close_repeat"
    assert stale_status["stale_count"] == 1
    assert stale_status["stale_tickers"] == ["NVDA"]


def test_backfill_chronological_processing(tmp_path):
    config, benchmarks, tickers = _basket_tickers()
    state_path = tmp_path / "state.csv"
    order_path = tmp_path / "orders.csv"
    pnl_path = tmp_path / "pnl.csv"
    risk_path = tmp_path / "risk.csv"
    dates = [date(2026, 6, 8), date(2026, 6, 9), date(2026, 6, 10)]
    ticker_prices, benchmark_prices = _price_grid(tickers, benchmarks, dates)
    strategy_rules = load_strategy_rules(config["primary_strategy"]["name"])

    report, session = _run_backfill(
        config=config,
        strategy_rules=strategy_rules,
        tickers=tickers,
        benchmarks=benchmarks,
        ticker_prices=ticker_prices,
        benchmark_prices=benchmark_prices,
        start_date=date(2026, 6, 8),
        end_date=date(2026, 6, 10),
        force_rerun=False,
        rebuild=False,
        state_path=state_path,
        order_path=order_path,
        pnl_path=pnl_path,
        risk_path=risk_path,
    )

    rows = read_csv_rows(state_path, DailyPaperStateRow)
    assert [row.date for row in rows] == ["2026-06-08", "2026-06-09", "2026-06-10"]
    assert report["backfill_summary"]["accepted_dates"] == ["2026-06-08", "2026-06-09", "2026-06-10"]
    assert session.trading_day_index >= 3


def test_already_existing_dates_skipped(tmp_path):
    config, benchmarks, tickers = _basket_tickers()
    state_path = tmp_path / "state.csv"
    order_path = tmp_path / "orders.csv"
    pnl_path = tmp_path / "pnl.csv"
    risk_path = tmp_path / "risk.csv"
    _write_existing_rows(state_path, pnl_path, risk_path, "2026-06-08")
    dates = [date(2026, 6, 8), date(2026, 6, 9)]
    ticker_prices, benchmark_prices = _price_grid(tickers, benchmarks, dates)
    strategy_rules = load_strategy_rules(config["primary_strategy"]["name"])

    report, _ = _run_backfill(
        config=config,
        strategy_rules=strategy_rules,
        tickers=tickers,
        benchmarks=benchmarks,
        ticker_prices=ticker_prices,
        benchmark_prices=benchmark_prices,
        start_date=date(2026, 6, 8),
        end_date=date(2026, 6, 9),
        force_rerun=False,
        rebuild=False,
        state_path=state_path,
        order_path=order_path,
        pnl_path=pnl_path,
        risk_path=risk_path,
    )

    assert report["backfill_summary"]["skipped_duplicate_dates"] == ["2026-06-08"]
    assert report["backfill_summary"]["accepted_dates"] == ["2026-06-09"]
    assert [row.date for row in read_csv_rows(state_path, DailyPaperStateRow)] == [
        "2026-06-08",
        "2026-06-09",
    ]


def test_concise_verdict_produced():
    report = {
        "selected_close_date": "2026-06-08",
        "strategy_id": "hybrid__vol20_basket50ma_dd10",
        "current_nav": 10000.0,
        "executed_exposure": 1.0,
        "cash_weight": 0.0,
        "risk_state": "FULL",
        "orders_blocked": False,
        "daily_verdict": DAILY_ACCEPTED,
        "stale_price_status": {"classification": "no_stale_detected"},
        "duplicate_day_status": "already_exists",
        "broker_live_guardrail_status": "DISABLED",
        "live_trading_status": "DISABLED",
    }
    verdict = _format_console_verdict(report)
    assert "DATE: 2026-06-08" in verdict
    assert "STRATEGY: hybrid__vol20_basket50ma_dd10" in verdict
    assert "VERDICT: PAPER_DAY_ACCEPTED" in verdict

