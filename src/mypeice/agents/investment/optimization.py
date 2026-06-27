from __future__ import annotations

from datetime import datetime, timedelta, timezone
from math import sqrt
from typing import Any, Protocol

from mypeice.agents.investment.config import DEFAULT_TARGET_WEIGHTS


class PriceHistoryProvider(Protocol):
    def get_price_range(
        self,
        ticker: str,
        start_date: str,
        end_date: str,
    ) -> list[dict[str, Any]]: ...


class OptimizationService:
    """Risk-aware optimizer for the Calculation Agent.

    First implementation uses inverse-volatility weights. It is intentionally
    conservative and explainable; Black-Litterman and CVaR can be layered later.
    """

    def __init__(self, price_provider: PriceHistoryProvider | None = None) -> None:
        self.price_provider = price_provider

    def build_risk_aware_targets(
        self,
        *,
        target_weights: dict[str, float] | None = None,
        lookback_days: int = 365,
        strategic_weight: float = 0.70,
    ) -> dict[str, Any]:
        strategic = _normalize_weights(target_weights or DEFAULT_TARGET_WEIGHTS)
        if self.price_provider is None:
            return self._fallback(strategic, "No price history provider configured.")

        tickers = list(strategic)
        end_date = datetime.now(timezone.utc).date()
        start_date = end_date - timedelta(days=lookback_days)
        price_series = self._fetch_price_series(
            tickers,
            start_date.isoformat(),
            end_date.isoformat(),
        )
        returns = {ticker: _daily_returns(closes) for ticker, closes in price_series.items()}
        valid_returns = {ticker: vals for ticker, vals in returns.items() if len(vals) >= 30}
        if len(valid_returns) < 2:
            return self._fallback(strategic, "Not enough historical data for risk-aware weights.")

        warnings = _optimization_warnings(
            tickers=tickers,
            valid_returns=valid_returns,
            average_correlation=_average_correlation(valid_returns),
        )

        annualized_volatility = {
            ticker: _annualized_volatility(vals) for ticker, vals in valid_returns.items()
        }
        risk_weights = _inverse_volatility_weights(annualized_volatility)
        completed_risk_weights = {
            ticker: risk_weights.get(ticker, strategic[ticker])
            for ticker in strategic
        }
        completed_risk_weights = _normalize_weights(completed_risk_weights)
        blended = _blend_weights(
            strategic=strategic,
            risk_aware=completed_risk_weights,
            strategic_weight=strategic_weight,
        )

        return {
            "agent": "optimization",
            "method": "inverse_volatility_blend",
            "lookback_days": lookback_days,
            "strategic_weight": strategic_weight,
            "risk_weight": round(1 - strategic_weight, 4),
            "blend_description": (
                f"{strategic_weight:.0%} strategic target + "
                f"{1 - strategic_weight:.0%} inverse-volatility risk target"
            ),
            "strategic_weights": strategic,
            "risk_aware_weights": completed_risk_weights,
            "blended_weights": blended,
            "annualized_volatility": {
                ticker: round(value, 4) for ticker, value in annualized_volatility.items()
            },
            "average_correlation": _average_correlation(valid_returns),
            "data_points": {ticker: len(vals) for ticker, vals in valid_returns.items()},
            "warnings": warnings,
        }

    def _fetch_price_series(
        self,
        tickers: list[str],
        start_date: str,
        end_date: str,
    ) -> dict[str, list[float]]:
        assert self.price_provider is not None
        series: dict[str, list[float]] = {}
        for ticker in tickers:
            try:
                rows = self.price_provider.get_price_range(ticker, start_date, end_date)
            except Exception:
                continue
            closes = [float(row["close"]) for row in rows if float(row.get("close") or 0) > 0]
            if len(closes) >= 31:
                series[ticker] = closes
        return series

    @staticmethod
    def _fallback(strategic: dict[str, float], warning: str) -> dict[str, Any]:
        return {
            "agent": "optimization",
            "method": "strategic_fallback",
            "lookback_days": None,
            "strategic_weight": 1.0,
            "risk_weight": 0.0,
            "blend_description": "100% strategic target fallback",
            "strategic_weights": strategic,
            "risk_aware_weights": strategic,
            "blended_weights": strategic,
            "annualized_volatility": {},
            "average_correlation": None,
            "data_points": {},
            "warnings": [warning],
        }


def _daily_returns(closes: list[float]) -> list[float]:
    returns: list[float] = []
    for previous, current in zip(closes, closes[1:], strict=False):
        if previous > 0:
            returns.append(current / previous - 1)
    return returns


def _annualized_volatility(returns: list[float]) -> float:
    if len(returns) < 2:
        return 0.0
    mean = sum(returns) / len(returns)
    variance = sum((value - mean) ** 2 for value in returns) / (len(returns) - 1)
    return sqrt(variance) * sqrt(252)


def _inverse_volatility_weights(volatility: dict[str, float]) -> dict[str, float]:
    inverse = {
        ticker: 1 / value
        for ticker, value in volatility.items()
        if value > 0
    }
    return _normalize_weights(inverse)


def _blend_weights(
    *,
    strategic: dict[str, float],
    risk_aware: dict[str, float],
    strategic_weight: float,
) -> dict[str, float]:
    strategic_weight = min(1.0, max(0.0, strategic_weight))
    risk_weight = 1 - strategic_weight
    blended = {
        ticker: strategic[ticker] * strategic_weight + risk_aware.get(ticker, 0.0) * risk_weight
        for ticker in strategic
    }
    return _normalize_weights(blended)


def _average_correlation(returns_by_ticker: dict[str, list[float]]) -> float | None:
    tickers = list(returns_by_ticker)
    correlations: list[float] = []
    for idx, left in enumerate(tickers):
        for right in tickers[idx + 1 :]:
            corr = _correlation(returns_by_ticker[left], returns_by_ticker[right])
            if corr is not None:
                correlations.append(corr)
    if not correlations:
        return None
    return round(sum(correlations) / len(correlations), 4)


def _optimization_warnings(
    *,
    tickers: list[str],
    valid_returns: dict[str, list[float]],
    average_correlation: float | None,
) -> list[str]:
    warnings: list[str] = []
    missing = [ticker for ticker in tickers if ticker not in valid_returns]
    if missing:
        warnings.append(
            "Thin or missing history excluded from risk estimate: "
            + ", ".join(missing)
            + "."
        )
    thin = [ticker for ticker, vals in valid_returns.items() if len(vals) < 90]
    if thin:
        warnings.append(
            "Volatility estimate may be unstable for short histories: "
            + ", ".join(thin)
            + "."
        )
    if average_correlation is not None and average_correlation >= 0.35:
        warnings.append(
            "Average pairwise correlation is high; inverse-volatility weighting does "
            "not fully solve correlated tech-cluster drawdown risk."
        )
    return warnings


def _correlation(left: list[float], right: list[float]) -> float | None:
    size = min(len(left), len(right))
    if size < 2:
        return None
    left = left[-size:]
    right = right[-size:]
    left_mean = sum(left) / size
    right_mean = sum(right) / size
    numerator = sum(
        (x - left_mean) * (y - right_mean)
        for x, y in zip(left, right, strict=False)
    )
    left_var = sum((x - left_mean) ** 2 for x in left)
    right_var = sum((y - right_mean) ** 2 for y in right)
    denominator = sqrt(left_var * right_var)
    if denominator == 0:
        return None
    return numerator / denominator


def _normalize_weights(weights: dict[str, float]) -> dict[str, float]:
    cleaned = {str(key).upper(): max(0.0, float(value)) for key, value in weights.items()}
    total = sum(cleaned.values())
    if total <= 0:
        raise ValueError("weights must sum to a positive value.")
    return {key: value / total for key, value in cleaned.items()}
