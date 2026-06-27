from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from mypeice.agents.investment.allocation import AllocationService
from mypeice.agents.investment.calculator import project_to_goal
from mypeice.agents.investment.discovery import MarketDiscoveryService
from mypeice.agents.investment.portfolio import PortfolioService
from mypeice.agents.investment.prices import _normalize_ticker
from mypeice.agents.investment.research import ResearchService

# Keep a compact fallback in case all live sources fail
_FALLBACK_UNIVERSE: tuple[str, ...] = (
    "IONQ", "RKLB", "ASTS", "CRDO", "VRT", "APP",
    "HIMS", "NU", "RBRK", "ALAB", "TEM", "OKLO",
)


class MarketDataProvider(Protocol):
    def get_current_price(self, ticker: str) -> dict[str, Any]: ...

    def get_price_range(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
    ) -> list[dict[str, Any]]: ...


class ReportService:
    """Generate portfolio reports and small-cap/opportunity discovery lists."""

    def __init__(
        self,
        *,
        portfolio_service: PortfolioService,
        price_service: MarketDataProvider,
        research_service: ResearchService,
        allocation_service: AllocationService,
        discovery_service: MarketDiscoveryService | None = None,
    ) -> None:
        self.portfolio_service = portfolio_service
        self.price_service = price_service
        self.research_service = research_service
        self.allocation_service = allocation_service
        self.discovery_service = discovery_service or MarketDiscoveryService()

    def generate_current_report(
        self,
        *,
        monthly_budget: float = 0.0,
        monthly_target_return: float = 0.015,
        hidden_gem_limit: int = 5,
    ) -> dict[str, Any]:
        """Generate the current portfolio report.

        monthly_target_return default is 1.5 % / month (≈ 19.6 % annualised).
        Primary benchmark is QQQ; the real goal is +5–10 pp annual alpha over QQQ.
        The old default of 10 % / month (> 200 % / year) was removed in Step 23.
        """
        budget = max(0.0, float(monthly_budget))
        target_return = max(0.0, float(monthly_target_return))  # floor at 0, not 10%
        annual_equivalent = round(((1 + target_return) ** 12 - 1) * 100, 1)
        portfolio = self.portfolio_service.get_portfolio_summary(refresh_prices=True)
        allocation = self.allocation_service.recommend_allocation(
            portfolio,
            cash_available=budget,
        )
        allocation["monthly_target_return_pct"] = round(target_return * 100, 2)
        allocation["monthly_target_profit"] = round(budget * target_return, 2)
        allocation["annual_equivalent_pct"] = annual_equivalent

        current_value = float(portfolio.get("total_value") or 0)
        goal = project_to_goal(
            current_value=current_value,
            target_value=200000,
            years_remaining=10,
            monthly_contribution=budget,
            assumed_annual_return=0.12,
        )
        hidden_gems = self.discover_hidden_gems(limit=hidden_gem_limit)

        # Risk note reflects the actual target context
        if target_return > 0.03:
            risk_note = (
                f"Monthly target of {target_return * 100:.1f}% "
                f"(≈ {annual_equivalent}% annualised) is experimental / high-risk. "
                "Use QQQ outperformance (+5–10 pp/year) as the realistic base case."
            )
        else:
            risk_note = (
                f"Monthly target of {target_return * 100:.1f}% "
                f"(≈ {annual_equivalent}% annualised). "
                "Primary benchmark: QQQ. Realistic goal: outperform QQQ by 5–10 pp/year. "
                "Not a guaranteed return."
            )

        return {
            "agent": "report",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "summary": self._build_report_summary(portfolio, allocation, goal, hidden_gems),
            "portfolio": portfolio,
            "allocation": allocation,
            "goal_tracker": goal,
            "hidden_gems": hidden_gems,
            "risk_note": risk_note,
        }

    def discover_hidden_gems(
        self,
        *,
        universe: list[str] | tuple[str, ...] | None = None,
        limit: int = 5,
        max_candidates_to_score: int | None = None,
    ) -> list[dict[str, Any]]:
        """Score candidates from the live market universe.

        If universe is provided it is used directly (useful for tests).
        Otherwise the MarketDiscoveryService fetches live candidates from
        yfinance screeners, Yahoo RSS, and Google News sector feeds.
        """
        if universe is not None:
            raw = list(universe)
        else:
            try:
                raw = self.discovery_service.build_universe(
                    max_tickers=max(12, min(30, limit * 4))
                )
            except Exception:
                raw = list(_FALLBACK_UNIVERSE)

        # exclude tickers already in portfolio (already owned, skip for discovery)
        try:
            owned = {
                str(p["ticker"]).upper()
                for p in self.portfolio_service.get_portfolio_summary(
                    refresh_prices=False
                ).get("positions", [])
            }
        except Exception:
            owned = set()

        candidates = []
        for ticker in raw:
            symbol = _normalize_ticker(ticker)
            if symbol not in owned:
                candidates.append(symbol)
        score_cap = max_candidates_to_score or max(8, limit * 4)
        scored = [self._score_hidden_gem(ticker) for ticker in candidates[:score_cap]]
        scored.sort(key=lambda row: (row["score"], row["data_quality_score"]), reverse=True)
        return scored[: max(1, limit)]

    def _score_hidden_gem(self, ticker: str) -> dict[str, Any]:
        warnings: list[str] = []
        quote: dict[str, Any] = {}
        research: dict[str, Any] = {}
        try:
            quote = self.price_service.get_current_price(ticker)
        except Exception as exc:
            warnings.append(f"quote unavailable: {exc}")
        try:
            research = self.research_service.build_research_brief(ticker)
        except Exception as exc:
            warnings.append(f"research unavailable: {exc}")

        momentum_90d = self._calculate_momentum(ticker, warnings)
        sentiment = research.get("sentiment", {})
        counts = sentiment.get("counts", {})
        bullish_count = int(counts.get("bullish") or 0)
        bearish_count = int(counts.get("bearish") or 0)
        target_upside = self._target_upside(quote, research)

        score = 50.0
        score += max(-15.0, min(25.0, momentum_90d * 100 * 0.5))
        score += max(-15.0, min(20.0, target_upside * 100 * 0.4))
        score += min(15.0, bullish_count * 3.0)
        score -= min(20.0, bearish_count * 4.0)
        score -= len(warnings) * 6.0

        evidence = (research.get("news") or [])[:3]
        if not evidence:
            warnings.append("thin public evidence; verify manually before acting")

        return {
            "ticker": ticker,
            "score": round(max(0.0, min(100.0, score)), 2),
            "price": quote.get("price"),
            "change_pct": quote.get("change_pct"),
            "momentum_90d": round(momentum_90d, 4),
            "target_upside": round(target_upside, 4),
            "sentiment": sentiment.get("label", "unknown"),
            "bullish_evidence_count": bullish_count,
            "bearish_evidence_count": bearish_count,
            "why": self._gem_reason(momentum_90d, target_upside, sentiment.get("label")),
            "evidence": evidence,
            "warnings": warnings,
            "data_quality_score": self._data_quality_score(quote, research, momentum_90d, warnings),
        }

    def _calculate_momentum(self, ticker: str, warnings: list[str]) -> float:
        end = datetime.now(timezone.utc).date()
        start = end - timedelta(days=100)
        try:
            prices = self.price_service.get_price_range(ticker, start.isoformat(), end.isoformat())
        except Exception as exc:
            warnings.append(f"90d price history unavailable: {exc}")
            return 0.0
        closes = [float(row["close"]) for row in prices if row.get("close")]
        if len(closes) < 2 or closes[0] == 0:
            warnings.append("not enough 90d price history")
            return 0.0
        return (closes[-1] - closes[0]) / closes[0]

    @staticmethod
    def _target_upside(quote: dict[str, Any], research: dict[str, Any]) -> float:
        price = quote.get("price")
        target = (
            research.get("analyst_recommendations", {})
            .get("price_targets", {})
            .get("targetMeanPrice")
        )
        if not price or not target:
            return 0.0
        return (float(target) - float(price)) / float(price)

    @staticmethod
    def _data_quality_score(
        quote: dict[str, Any],
        research: dict[str, Any],
        momentum_90d: float,
        warnings: list[str],
    ) -> int:
        score = 0
        if quote.get("price"):
            score += 1
        if research.get("news"):
            score += 1
        if research.get("analyst_recommendations", {}).get("price_targets"):
            score += 1
        if momentum_90d:
            score += 1
        return max(0, score - len(warnings))

    @staticmethod
    def _gem_reason(momentum_90d: float, target_upside: float, sentiment_label: str | None) -> str:
        parts = []
        if momentum_90d > 0.08:
            parts.append("positive 90d momentum")
        elif momentum_90d < -0.08:
            parts.append("weak recent momentum")
        if target_upside > 0.15:
            parts.append("analyst target implies upside")
        if sentiment_label == "bullish":
            parts.append("recent public evidence skews bullish")
        if not parts:
            parts.append("watchlist candidate with mixed signal")
        return "; ".join(parts)

    @staticmethod
    def _build_report_summary(
        portfolio: dict[str, Any],
        allocation: dict[str, Any],
        goal: dict[str, Any],
        hidden_gems: list[dict[str, Any]],
    ) -> str:
        top_gem = hidden_gems[0]["ticker"] if hidden_gems else "none"
        status = "on track" if goal.get("on_track") else "behind target"
        return (
            f"Current portfolio value is ${portfolio.get('total_value', 0):,.2f} with "
            f"{portfolio.get('total_pnl_pct', 0):.2f}% unrealized return. "
            f"Goal tracker is {status}. Allocation budget is "
            f"${allocation.get('cash_available', 0):,.2f}; target monthly profit is "
            f"${allocation.get('monthly_target_profit', 0):,.2f}. "
            f"Top hidden-gem candidate from the current scan: {top_gem}."
        )
