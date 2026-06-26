#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

from phase82_paper_trading_runner import (  # noqa: E402
    BASE_DIR,
    fetch_prices,
    load_basket_tickers,
    load_config,
)
from paper_trading_state import (  # noqa: E402
    DailyPaperOrderRow,
    DailyPaperPnLRow,
    DailyPaperStateRow,
    RiskEventRow,
    read_csv_rows,
)
from trade_transparency import (  # noqa: E402
    build_transparency_artifacts,
    explain_day,
    write_artifacts,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Phase 8.5 trade transparency layer")
    parser.add_argument(
        "--explain-date",
        help="Print the explainability payload for a single YYYY-MM-DD date after building artifacts.",
    )
    args = parser.parse_args()

    config = load_config()
    state_path = BASE_DIR / config["outputs"]["daily_paper_state"]
    order_path = BASE_DIR / config["outputs"]["daily_paper_orders"]
    pnl_path = BASE_DIR / config["outputs"]["daily_paper_pnl"]
    risk_path = BASE_DIR / config["outputs"]["risk_event_log"]

    state_rows = read_csv_rows(state_path, DailyPaperStateRow)
    order_rows = read_csv_rows(order_path, DailyPaperOrderRow)
    pnl_rows = read_csv_rows(pnl_path, DailyPaperPnLRow)
    risk_rows = read_csv_rows(risk_path, RiskEventRow)
    if not state_rows:
        raise RuntimeError("No Phase 8.2 state rows found; run Phase 8.4 backfill first.")

    tickers = load_basket_tickers(config["basket"])
    start_date = min(date.fromisoformat(row.date) for row in state_rows)
    end_date = max(date.fromisoformat(row.date) for row in state_rows)
    prices, _ = fetch_prices(
        tickers,
        list(config["benchmarks"]),
        start_date,
        end_date,
        warmup_days=int(config.get("data", {}).get("warmup_days", 180)),
    )

    artifacts = build_transparency_artifacts(
        state_rows=state_rows,
        order_rows=order_rows,
        pnl_rows=pnl_rows,
        risk_rows=risk_rows,
        prices=prices,
        tickers=tickers,
        strategy_id=config["primary_strategy"]["name"],
        timing_mode=config["timing_mode"],
        basket_name=config["basket"],
        initial_notional=float(config["paper_portfolio"]["initial_notional"]),
    )
    write_artifacts(root_dir=Path.cwd(), artifacts=artifacts)

    if args.explain_date:
        payload = explain_day(
            args.explain_date,
            decision_traces=artifacts.decision_traces,
            trade_ledger_rows=artifacts.trade_ledger_rows,
            position_history_rows=artifacts.position_history_rows,
            pnl_attribution_rows=artifacts.pnl_attribution_rows,
            trade_day_reports=artifacts.trade_day_reports,
        )
        print(json.dumps(payload, indent=2, sort_keys=True))

    print(f"final_verdict={artifacts.final_verdict}")
    print(f"report=phase85_explainability_summary.md")
    print(f"audit=phase85_consistency_audit.json")


if __name__ == "__main__":
    main()
