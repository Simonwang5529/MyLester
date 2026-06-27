from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from mypeice.agents.investment.allocation import AllocationService
from mypeice.agents.investment.calculator import (
    calculate_hypothetical,
    calculate_trade_pnl,
    project_future_value,
    project_to_goal,
)
from mypeice.agents.investment.portfolio import PortfolioService
from mypeice.agents.investment.prices import PriceService, _normalize_ticker
from mypeice.agents.investment.research import ResearchService
from mypeice.agents.investment.tax import (
    calculate_capital_gains_tax,
    calculate_dividend_tax,
    generate_nra_tax_summary,
)


class InvestmentChatService:
    """A practical command parser for the dashboard chatbox.

    This is deliberately deterministic for now. It handles the high-value
    portfolio requests without pretending to be a full LLM agent yet.
    """

    def __init__(
        self,
        *,
        portfolio_service: PortfolioService,
        price_service: PriceService,
        research_service: ResearchService | None = None,
        allocation_service: AllocationService | None = None,
    ) -> None:
        self.portfolio_service = portfolio_service
        self.price_service = price_service
        self.research_service = research_service or ResearchService()
        self.allocation_service = allocation_service or AllocationService()

    def handle_message(self, message: str) -> dict[str, Any]:
        text = str(message or "").strip()
        if not text:
            raise ValueError("message is required.")

        lowered = text.lower()
        if self._looks_like_add_position(lowered):
            return self._handle_add_position(text)
        if self._looks_like_action_request(lowered):
            return self._handle_action_request(text)
        if self._looks_like_research(lowered):
            return self._handle_research(text)
        if self._looks_like_allocation(lowered):
            return self._handle_allocation(text)
        if "portfolio" in lowered or "持仓" in lowered or "p&l" in lowered or "profit" in lowered:
            return self._portfolio_summary()
        if "what if" in lowered or "hypothetical" in lowered or "如果" in lowered:
            return self._handle_hypothetical(text)
        if "tax summary" in lowered or "tax this year" in lowered or "nra tax" in lowered:
            return self._handle_nra_tax_summary(text)
        if "dividend" in lowered or "股息" in lowered:
            return self._handle_dividend_tax(text)
        if "tax" in lowered or "capital gain" in lowered or "税" in lowered:
            return self._handle_capital_gains_tax(text)
        if "on track" in lowered or "goal" in lowered or "200k" in lowered or "200,000" in lowered:
            return self._handle_goal_projection(text)
        if (
            "projection" in lowered
            or "目标" in lowered
        ):
            return self._handle_projection(text)
        if "trade" in lowered or "sell price" in lowered or "卖" in lowered:
            return self._handle_trade_pnl(text)

        ticker = self._extract_ticker(text)
        if ticker is not None:
            quote = self.price_service.get_current_price(ticker)
            return {
                "intent": "price",
                "assistant_message": (
                    f"{quote['ticker']} latest close is ${quote['price']:.2f}"
                    + self._format_change(quote.get("change_pct"))
                    + "."
                ),
                "data": quote,
                "portfolio": self._safe_portfolio_summary(),
            }

        return {
            "intent": "help",
            "assistant_message": (
                "I can handle: add a position, show portfolio P&L, get a ticker price, "
                "research news/analyst targets, run allocation math, estimate NRA tax, "
                "calculate trade P&L, or project future value. Try: "
                "'search NVDA news' or 'best allocation with $5000 cash'."
            ),
            "data": {},
            "portfolio": self._safe_portfolio_summary(),
        }

    def _handle_research(self, text: str) -> dict[str, Any]:
        ticker = self._extract_ticker(text)
        if ticker is None:
            return {
                "intent": "research_missing_ticker",
                "assistant_message": (
                    "Tell me the ticker to research. Example: search latest NVDA news."
                ),
                "data": {},
                "portfolio": self._safe_portfolio_summary(),
            }
        brief = self.research_service.build_research_brief(ticker)
        return {
            "intent": "research",
            "assistant_message": brief["summary"],
            "data": brief,
            "portfolio": self._safe_portfolio_summary(),
        }

    def _handle_allocation(self, text: str) -> dict[str, Any]:
        cash = self._extract_cash_amount(text)
        monthly_target_return = self._extract_monthly_target_return(text)
        annual_equivalent = round(((1 + monthly_target_return) ** 12 - 1) * 100, 1)
        summary = self.portfolio_service.get_portfolio_summary(refresh_prices=True)
        result = self.allocation_service.recommend_allocation(
            summary,
            cash_available=0.0 if cash is None else cash,
        )
        monthly_target_profit = (0.0 if cash is None else cash) * monthly_target_return
        result["monthly_target_return_pct"] = round(monthly_target_return * 100, 2)
        result["monthly_target_profit"] = round(monthly_target_profit, 2)
        result["annual_equivalent_pct"] = annual_equivalent
        # Flag experimental targets (> 3 % / month ≈ 43 % / year)
        result["target_label"] = (
            "experimental / high-risk"
            if monthly_target_return > 0.03
            else "aggressive"
            if monthly_target_return > 0.015
            else "base-case"
        )
        return {
            "intent": "allocation",
            "assistant_message": (
                f"{result['recommendation']} Monthly target return is "
                f"{monthly_target_return * 100:.2f}% "
                f"(≈ {annual_equivalent}% annualised). "
                f"Target monthly profit: ${monthly_target_profit:,.2f}."
            ),
            "data": result,
            "portfolio": summary,
        }

    def _handle_action_request(self, text: str) -> dict[str, Any]:
        ticker = self._extract_ticker(text)
        cash = self._extract_cash_amount(text)
        summary = self.portfolio_service.get_portfolio_summary(refresh_prices=True)
        research = (
            self.research_service.build_research_brief(ticker) if ticker is not None else None
        )
        result = self.allocation_service.action_brief(
            summary,
            research_brief=research,
            cash_available=0.0 if cash is None else cash,
        )
        if research is None:
            message = result["action_summary"]
        else:
            message = f"{result['action_summary']} Research brief: {research['summary']}"
        return {
            "intent": "action",
            "assistant_message": message,
            "data": {"research": research, "calculation": result},
            "portfolio": summary,
        }

    def _handle_add_position(self, text: str) -> dict[str, Any]:
        ticker = self._extract_ticker(text)
        shares = self._extract_number_after(text, ("shares", "share", "股"))
        if shares is None and ticker is not None:
            shares = self._extract_number_before(text, ticker)
        avg_cost = self._extract_number_after(text, ("avg cost", "average cost", "cost", "at", "@"))
        buy_date = self._extract_date(text)
        sector = self._extract_sector(text) or "Tech"

        missing = []
        if ticker is None:
            missing.append("ticker")
        if shares is None:
            missing.append("shares")
        if avg_cost is None:
            missing.append("average cost")
        if buy_date is None:
            missing.append("buy date")
        if missing:
            return {
                "intent": "add_position_missing_fields",
                "assistant_message": (
                    "I need "
                    + ", ".join(missing)
                    + ". Example: add 10 NVDA at 120 bought 2026-01-15."
                ),
                "data": {"missing": missing},
                "portfolio": self._safe_portfolio_summary(),
            }

        assert ticker is not None
        assert shares is not None
        assert avg_cost is not None
        assert buy_date is not None
        position = self.portfolio_service.add_position(
            ticker=ticker,
            shares=shares,
            avg_cost=avg_cost,
            buy_date=buy_date,
            sector=sector,
        )
        return {
            "intent": "add_position",
            "assistant_message": (
                f"Added {position['shares']:g} shares of {position['ticker']} at "
                f"${position['avg_cost']:.2f}, bought on {position['buy_date']}."
            ),
            "data": position,
            "portfolio": self._safe_portfolio_summary(),
        }

    def _portfolio_summary(self) -> dict[str, Any]:
        summary = self.portfolio_service.get_portfolio_summary(refresh_prices=True)
        message = (
            f"Portfolio value is ${summary['total_value']:,.2f}; "
            f"unrealized P&L is ${summary['total_pnl']:,.2f} "
            f"({summary['total_pnl_pct']:.2f}%)."
        )
        if summary["top_performer"]:
            message += (
                f" Top performer: {summary['top_performer']}. "
                f"Weakest: {summary['worst_performer']}."
            )
        return {
            "intent": "portfolio",
            "assistant_message": message,
            "data": summary,
            "portfolio": summary,
        }

    def _handle_hypothetical(self, text: str) -> dict[str, Any]:
        ticker = self._extract_ticker(text)
        buy_date = self._extract_date(text)
        amount = self._extract_money(text) or self._extract_number_after(
            text,
            ("with", "amount", "invest", "投资"),
        )
        if ticker is None or buy_date is None or amount is None:
            return {
                "intent": "hypothetical_missing_fields",
                "assistant_message": (
                    "For a hypothetical, tell me ticker, buy date, and amount. "
                    "Example: what if I bought GOOGL on 2025-11-29 with $6600?"
                ),
                "data": {},
                "portfolio": self._safe_portfolio_summary(),
            }
        result = calculate_hypothetical(ticker, buy_date, amount, self.price_service)
        return {
            "intent": "hypothetical",
            "assistant_message": (
                f"If you invested ${amount:,.2f} in {result['ticker']} on "
                f"{result['actual_buy_date']}, it would be worth "
                f"${result['current_value']:,.2f}: ${result['pnl']:,.2f} "
                f"({result['return_pct']:.2f}%)."
            ),
            "data": result,
            "portfolio": self._safe_portfolio_summary(),
        }

    def _handle_trade_pnl(self, text: str) -> dict[str, Any]:
        ticker = self._extract_ticker(text) or "TRADE"
        buy_price = self._extract_number_after(text, ("buy price", "bought at", "buy"))
        sell_price = self._extract_number_after(text, ("sell price", "sold at", "sell"))
        shares = self._extract_number_after(text, ("shares", "share"))
        holding_days = self._extract_int_after(text, ("days", "holding days")) or 0
        if buy_price is None or sell_price is None or shares is None:
            return {
                "intent": "trade_pnl_missing_fields",
                "assistant_message": (
                    "For trade P&L, send buy price, sell price, shares, and holding days. "
                    "Example: trade NVDA buy price 120 sell price 150 shares 10 days 120."
                ),
                "data": {},
                "portfolio": self._safe_portfolio_summary(),
            }
        result = calculate_trade_pnl(ticker, buy_price, sell_price, shares, holding_days)
        return {
            "intent": "trade_pnl",
            "assistant_message": (
                f"Net P&L is ${result['net_pnl']:,.2f} after estimated SEC fee "
                f"${result['sec_fee']:.4f}; return is {result['return_pct']:.2f}%."
            ),
            "data": result,
            "portfolio": self._safe_portfolio_summary(),
        }

    def _handle_capital_gains_tax(self, text: str) -> dict[str, Any]:
        gains = self._extract_money(text) or self._extract_number_after(
            text,
            ("gain", "gains", "profit"),
        )
        holding_days = self._extract_int_after(text, ("days", "holding days")) or 0
        if gains is None:
            return {
                "intent": "capital_gains_tax_missing_fields",
                "assistant_message": (
                    "Tell me the realized gains amount. Example: tax on $5000 gains days 200."
                ),
                "data": {},
                "portfolio": self._safe_portfolio_summary(),
            }
        result = calculate_capital_gains_tax(gains, holding_days, nationality="China")
        return {
            "intent": "capital_gains_tax",
            "assistant_message": (
                f"Estimated US federal capital gains tax: ${result['estimated_tax']:,.2f}. "
                f"{result['notes']}"
            ),
            "data": result,
            "portfolio": self._safe_portfolio_summary(),
        }

    def _handle_nra_tax_summary(self, text: str) -> dict[str, Any]:
        gains = self._extract_number_after(text, ("gains", "gain", "profit")) or 0.0
        dividends = self._extract_number_after(text, ("dividends", "dividend")) or 0.0
        days_present = self._extract_int_after(text, ("days", "presence days"))
        result = generate_nra_tax_summary(
            realized_gains=gains,
            qualified_or_ordinary_dividends=dividends,
            nationality="China",
            days_present_in_us_tax_year=days_present,
        )
        return {
            "intent": "nra_tax_summary",
            "assistant_message": (
                "Estimated NRA US federal tax is "
                f"${result['estimated_total_us_federal_tax']:,.2f}: "
                f"${result['capital_gains_tax']['estimated_tax']:,.2f} on capital gains and "
                f"${result['dividend_tax']['tax_withheld']:,.2f} on dividends."
            ),
            "data": result,
            "portfolio": self._safe_portfolio_summary(),
        }

    def _handle_dividend_tax(self, text: str) -> dict[str, Any]:
        amount = self._extract_money(text) or self._extract_number_after(text, ("dividend", "股息"))
        if amount is None:
            return {
                "intent": "dividend_tax_missing_fields",
                "assistant_message": "Tell me the dividend amount. Example: dividend tax on $100.",
                "data": {},
                "portfolio": self._safe_portfolio_summary(),
            }
        result = calculate_dividend_tax(amount, nationality="China")
        return {
            "intent": "dividend_tax",
            "assistant_message": (
                f"Estimated dividend withholding is ${result['tax_withheld']:,.2f}; "
                f"net dividend is ${result['net_dividend']:,.2f}."
            ),
            "data": result,
            "portfolio": self._safe_portfolio_summary(),
        }

    def _handle_projection(self, text: str) -> dict[str, Any]:
        initial = self._extract_number_after(text, ("initial", "start", "base")) or 40000
        monthly = self._extract_number_after(text, ("monthly", "month", "每月")) or 500
        years = self._extract_int_after(text, ("years", "year", "年")) or 10
        annual_return = self._extract_percent(text) or 0.12
        result = project_future_value(initial, monthly, annual_return, years)
        return {
            "intent": "projection",
            "assistant_message": (
                f"At {annual_return * 100:.1f}% annual return with ${monthly:,.0f}/month, "
                f"projected value after {years} years is ${result['final_value']:,.2f}."
            ),
            "data": result,
            "portfolio": self._safe_portfolio_summary(),
        }

    def _handle_goal_projection(self, text: str) -> dict[str, Any]:
        summary = self.portfolio_service.get_portfolio_summary(refresh_prices=True)
        current_value = float(summary.get("total_value") or 0)
        target = self._extract_money(text) or 200000
        monthly = self._extract_number_after(text, ("monthly", "month", "每月")) or 500
        years = self._extract_int_after(text, ("years", "year", "年")) or 10
        annual_return = self._extract_percent(text) or 0.12
        result = project_to_goal(
            current_value=current_value,
            target_value=target,
            years_remaining=years,
            monthly_contribution=monthly,
            assumed_annual_return=annual_return,
        )
        status = "on track" if result["on_track"] else "not on track"
        return {
            "intent": "goal_projection",
            "assistant_message": (
                f"You are {status}. Projected value is "
                f"${result['projected_final_value']:,.2f} vs target ${target:,.2f}. "
                f"Required annual return is {result['required_annual_return_pct']:.2f}%."
            ),
            "data": result,
            "portfolio": summary,
        }

    def _safe_portfolio_summary(self) -> dict[str, Any]:
        try:
            return self.portfolio_service.get_portfolio_summary(refresh_prices=True)
        except Exception as exc:
            return {
                "total_cost": 0,
                "total_value": 0,
                "total_pnl": 0,
                "total_pnl_pct": 0,
                "positions": [],
                "warning": str(exc),
            }

    @staticmethod
    def _looks_like_add_position(lowered: str) -> bool:
        return any(token in lowered for token in ("add ", "bought", "buy ", "添加", "买入"))

    @staticmethod
    def _looks_like_research(lowered: str) -> bool:
        terms = (
            "search",
            "news",
            "analyst",
            "price target",
            "rating",
            "upgrade",
            "downgrade",
            "research",
            "outlook",
            "latest",
            "新闻",
            "分析",
        )
        return any(term in lowered for term in terms)

    @staticmethod
    def _looks_like_allocation(lowered: str) -> bool:
        terms = ("allocation", "distribution", "rebalance", "weight", "deploy", "分配", "配置")
        return any(term in lowered for term in terms)

    @staticmethod
    def _looks_like_action_request(lowered: str) -> bool:
        terms = (
            "what should i do",
            "best action",
            "should i sell",
            "should i buy",
            "action for my money",
            "怎么做",
            "该不该",
        )
        return any(term in lowered for term in terms)

    @staticmethod
    def _extract_ticker(text: str) -> str | None:
        ignored = {
            # verbs / question words
            "ADD", "BUY", "BOUGHT", "DO", "SELL", "SHOW", "GET", "GIVE",
            "WHAT", "SHOULD", "WOULD", "COULD", "WILL", "CAN", "IS", "ARE",
            "HAVE", "HAS", "WANT", "NEED", "HELP", "TELL", "LET",
            # pronouns / articles / prepositions
            "I", "MY", "ME", "WE", "IT", "A", "AN", "THE",
            "IN", "ON", "AT", "BY", "TO", "OF", "OR", "AND",
            "FOR", "WITH", "FROM", "THAT", "THIS", "ALL",
            # domain words that look like tickers
            "TRADE", "TAX", "NRA", "ETF", "CASH", "PLAN",
            "PRICE", "SHARES", "PORTFOLIO", "GAIN", "GAINS",
            "BEST", "GOOD", "BAD", "NEW", "HOW", "NOW",
            # single letters
            "P", "L",
        }
        for match in re.findall(r"\b[A-Z]{1,5}\b", text.upper()):
            if match not in ignored:
                return _normalize_ticker(match)
        cashtag = re.search(r"\$([A-Za-z]{1,5})\b", text)
        if cashtag:
            return _normalize_ticker(cashtag.group(1))
        return None

    @staticmethod
    def _extract_date(text: str) -> str | None:
        match = re.search(r"\b(20\d{2}-\d{2}-\d{2}|19\d{2}-\d{2}-\d{2})\b", text)
        if match:
            return match.group(1)
        lowered = text.lower()
        relative = re.search(
            r"\b(\d{1,2})\s+(day|days|week|weeks|month|months|year|years)\s+ago\b",
            lowered,
        )
        if relative:
            amount = int(relative.group(1))
            unit = relative.group(2)
            days_by_unit = {
                "day": 1,
                "days": 1,
                "week": 7,
                "weeks": 7,
                "month": 30,
                "months": 30,
                "year": 365,
                "years": 365,
            }
            return (date.today() - timedelta(days=amount * days_by_unit[unit])).isoformat()
        if "last november" in lowered:
            today = date.today()
            year = today.year - 1 if today.month <= 11 else today.year
            return date(year, 11, 1).isoformat()
        return None

    @staticmethod
    def _extract_money(text: str) -> float | None:
        match = re.search(r"\$\s*([0-9][0-9,]*(?:\.\d+)?)", text)
        if not match:
            return None
        return float(match.group(1).replace(",", ""))

    @classmethod
    def _extract_cash_amount(cls, text: str) -> float | None:
        amount = cls._extract_money(text) or cls._extract_number_after(
            text,
            (
                "cash",
                "available",
                "deploy",
                "invest",
                "amount",
                "funds",
                "资金",
                "本金",
                "投入",
                "投资",
            ),
        )
        if amount is not None:
            return amount
        match = re.search(
            r"([0-9][0-9,]*(?:\.\d+)?)\s*(?:usd|dollars?|美元|美金|刀)",
            text,
            flags=re.IGNORECASE,
        )
        if not match:
            return None
        return float(match.group(1).replace(",", ""))

    @classmethod
    def _extract_monthly_target_return(cls, text: str) -> float:
        """Extract monthly target return from user text.

        Default is 1.5 % / month (≈ 19.6 % annualised) — realistic for an
        aggressive tech portfolio that aims to beat QQQ by ~5 pp annually.
        The old default of 10 % / month compounded to > 200 % per year and
        was replaced per Step 23.
        """
        lowered = text.lower()
        monthly_match = re.search(
            r"(?:monthly|month|月|月目标|月收益|月收益率)[^0-9%]{0,20}"
            r"([0-9]+(?:\.\d+)?)\s*%",
            lowered,
        )
        if monthly_match:
            return float(monthly_match.group(1)) / 100
        any_pct = cls._extract_percent(text)
        if any_pct is not None:
            return any_pct
        return 0.015  # 1.5 % / month ≈ 19.6 % / year

    @classmethod
    def _extract_percent(cls, text: str) -> float | None:
        match = re.search(r"([0-9]+(?:\.\d+)?)\s*%", text)
        if not match:
            return None
        return float(match.group(1)) / 100

    @classmethod
    def _extract_int_after(cls, text: str, labels: tuple[str, ...]) -> int | None:
        value = cls._extract_number_after(text, labels)
        return None if value is None else int(value)

    @staticmethod
    def _extract_number_after(text: str, labels: tuple[str, ...]) -> float | None:
        for label in labels:
            pattern = (
                rf"{re.escape(label)}\s*(?:is|=|:|at|for|of)?\s*\$?\s*"
                r"([0-9][0-9,]*(?:\.\d+)?)"
            )
            match = re.search(pattern, text, flags=re.IGNORECASE)
            if match:
                return float(match.group(1).replace(",", ""))
        return None

    @staticmethod
    def _extract_number_before(text: str, label: str) -> float | None:
        pattern = rf"([0-9][0-9,]*(?:\.\d+)?)\s+{re.escape(label)}\b"
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if not match:
            return None
        return float(match.group(1).replace(",", ""))

    @staticmethod
    def _extract_sector(text: str) -> str | None:
        match = re.search(r"sector\s*(?:is|=|:)?\s*([A-Za-z][A-Za-z -]{1,30})", text)
        if not match:
            return None
        return match.group(1).strip()

    @staticmethod
    def _format_change(change_pct: Any) -> str:
        if change_pct is None:
            return ""
        sign = "+" if float(change_pct) >= 0 else ""
        return f" ({sign}{float(change_pct):.2f}%)"
