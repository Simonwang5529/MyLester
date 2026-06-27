from __future__ import annotations

import argparse
import json

from mypeice.agents.data.chat import DataChatService
from mypeice.agents.investment import (
    PortfolioService,
    PriceService,
    calculate_capital_gains_tax,
    calculate_dividend_tax,
    calculate_hypothetical,
    calculate_trade_pnl,
    project_future_value,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MYPEICE Data Finder CLI")
    parser.add_argument(
        "--timeout-seconds",
        type=float,
        default=8.0,
        help="HTTP timeout when searching remote data sources.",
    )
    subparsers = parser.add_subparsers(dest="command")

    data_parser = subparsers.add_parser("data-chat", help="Run natural-language dataset search.")
    data_parser.add_argument("--message", required=True, help="Natural-language data request.")

    price_parser = subparsers.add_parser("price", help="Fetch a live stock price.")
    price_parser.add_argument("ticker")

    add_parser = subparsers.add_parser("add-position", help="Add or update a portfolio position.")
    add_parser.add_argument("ticker")
    add_parser.add_argument("--shares", type=float, required=True)
    add_parser.add_argument("--avg-cost", type=float, required=True)
    add_parser.add_argument("--buy-date", required=True)
    add_parser.add_argument("--sector", default="Tech")
    add_parser.add_argument("--position-type", default="stock")
    add_parser.add_argument("--notes", default="")

    subparsers.add_parser("portfolio", help="Show portfolio with live prices.")
    subparsers.add_parser("portfolio-offline", help="Show portfolio using cost basis as price.")

    trade_parser = subparsers.add_parser("trade-pnl", help="Calculate completed trade P&L.")
    trade_parser.add_argument("ticker")
    trade_parser.add_argument("--buy-price", type=float, required=True)
    trade_parser.add_argument("--sell-price", type=float, required=True)
    trade_parser.add_argument("--shares", type=float, required=True)
    trade_parser.add_argument("--holding-days", type=int, required=True)

    hypo_parser = subparsers.add_parser("hypothetical", help="Simulate buying a ticker on a date.")
    hypo_parser.add_argument("ticker")
    hypo_parser.add_argument("--buy-date", required=True)
    hypo_parser.add_argument("--amount-usd", type=float, required=True)

    cg_parser = subparsers.add_parser("capital-gains-tax", help="Estimate NRA capital gains tax.")
    cg_parser.add_argument("--gains", type=float, required=True)
    cg_parser.add_argument("--holding-days", type=int, required=True)
    cg_parser.add_argument("--nationality", default="China")
    cg_parser.add_argument("--days-present-in-us-tax-year", type=int)

    div_parser = subparsers.add_parser("dividend-tax", help="Estimate NRA dividend withholding.")
    div_parser.add_argument("--dividend-amount", type=float, required=True)
    div_parser.add_argument("--nationality", default="China")

    projection_parser = subparsers.add_parser("projection", help="Project future portfolio value.")
    projection_parser.add_argument("--initial", type=float, required=True)
    projection_parser.add_argument("--monthly-contribution", type=float, required=True)
    projection_parser.add_argument("--annual-return", type=float, required=True)
    projection_parser.add_argument("--years", type=int, required=True)

    parser.add_argument(
        "--message",
        help="Backward-compatible shorthand for data-chat.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    price_service = PriceService()
    portfolio_service = PortfolioService(price_provider=price_service)

    if args.message and args.command is None:
        service = DataChatService(timeout_seconds=max(1.0, args.timeout_seconds))
        result = service.handle_query(args.message)
    elif args.command == "data-chat":
        service = DataChatService(timeout_seconds=max(1.0, args.timeout_seconds))
        result = service.handle_query(args.message)
    elif args.command == "price":
        result = price_service.get_current_price(args.ticker)
    elif args.command == "add-position":
        result = portfolio_service.add_position(
            ticker=args.ticker,
            shares=args.shares,
            avg_cost=args.avg_cost,
            buy_date=args.buy_date,
            sector=args.sector,
            position_type=args.position_type,
            notes=args.notes,
        )
    elif args.command == "portfolio":
        result = portfolio_service.get_portfolio_summary(refresh_prices=True)
    elif args.command == "portfolio-offline":
        result = portfolio_service.get_portfolio_summary(refresh_prices=False)
    elif args.command == "trade-pnl":
        result = calculate_trade_pnl(
            ticker=args.ticker,
            buy_price=args.buy_price,
            sell_price=args.sell_price,
            shares=args.shares,
            holding_days=args.holding_days,
        )
    elif args.command == "hypothetical":
        result = calculate_hypothetical(
            ticker=args.ticker,
            buy_date=args.buy_date,
            amount_usd=args.amount_usd,
            price_provider=price_service,
        )
    elif args.command == "capital-gains-tax":
        result = calculate_capital_gains_tax(
            gains=args.gains,
            holding_days=args.holding_days,
            nationality=args.nationality,
            days_present_in_us_tax_year=args.days_present_in_us_tax_year,
        )
    elif args.command == "dividend-tax":
        result = calculate_dividend_tax(
            dividend_amount=args.dividend_amount,
            nationality=args.nationality,
        )
    elif args.command == "projection":
        result = project_future_value(
            initial=args.initial,
            monthly_contribution=args.monthly_contribution,
            annual_return=args.annual_return,
            years=args.years,
        )
    else:
        raise SystemExit("Choose a command, or pass --message for data-chat.")
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
