from __future__ import annotations

from typing import Any

from mypeice.agents.investment.config import DEFAULT_TARGET_WEIGHTS, get_risk_profile
from mypeice.agents.investment.optimization import OptimizationService
from mypeice.agents.investment.prices import PriceService


class AllocationService:
    """Calculation and deduction agent for portfolio actions."""

    def __init__(
        self,
        price_service: PriceService | None = None,
        optimization_service: OptimizationService | None = None,
    ) -> None:
        self.price_service = price_service
        self.optimization_service = optimization_service

    def recommend_allocation(
        self,
        portfolio_summary: dict[str, Any],
        cash_available: float = 0.0,
        target_weights: dict[str, float] | None = None,
        min_underweight_cash_floor_pct: float = 0.10,
        optimize_targets: bool = True,
        blocked_buy_tickers: set[str] | None = None,
        overextended_tickers: set[str] | None = None,
        risk_sized_plans: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        strategic_targets = _normalize_weights(target_weights or DEFAULT_TARGET_WEIGHTS)
        blocked = {ticker.upper() for ticker in (blocked_buy_tickers or set())}
        optimization_profile = (
            self._build_optimization_profile(strategic_targets)
            if optimize_targets
            else {
                "agent": "optimization",
                "method": "disabled_hard_targets",
                "blended_weights": strategic_targets,
                "warnings": ["Optimization disabled to preserve hard sleeve caps."],
            }
        )
        targets = optimization_profile["blended_weights"]
        positions = portfolio_summary.get("positions", [])
        total_value = float(portfolio_summary.get("total_value") or 0)
        investable_value = total_value + max(0.0, cash_available)

        current_by_ticker = {
            str(row["ticker"]).upper(): float(row.get("current_value") or 0)
            for row in positions
        }
        prices_by_ticker = {
            str(row["ticker"]).upper(): float(row.get("current_price") or 0)
            for row in positions
        }
        for ticker in targets:
            if ticker in prices_by_ticker or self.price_service is None:
                continue
            try:
                quote = self.price_service.get_current_price(ticker)
                prices_by_ticker[ticker] = float(quote["price"])
            except Exception:
                pass

        rows: list[dict[str, Any]] = []
        raw_buy_gaps: list[tuple[str, float]] = []
        total_buy_needed = 0.0
        _overextended = overextended_tickers or set()
        for ticker, target_weight in targets.items():
            current_value = current_by_ticker.get(ticker, 0.0)
            target_value = investable_value * target_weight
            gap = target_value - current_value
            current_weight = 0.0 if total_value <= 0 else current_value / total_value
            threshold = max(100.0, investable_value * 0.015)
            overweight_threshold = max(100.0, investable_value * 0.04)
            if gap > threshold:
                if ticker in blocked:
                    action = "blocked_ai"
                    entry_status = "avoid"
                elif ticker in _overextended:
                    action = "buy"
                    entry_status = "buy_pullback"
                    total_buy_needed += gap
                    raw_buy_gaps.append((ticker, gap))
                else:
                    action = "buy"
                    entry_status = "buy_now"
                    total_buy_needed += gap
                    raw_buy_gaps.append((ticker, gap))
            elif gap < -overweight_threshold:
                action = "overweight"
                entry_status = "avoid"
            elif current_value > 0:
                action = "hold"
                entry_status = "hold_existing"
            else:
                action = "hold"
                entry_status = "watch_only"
            rows.append(
                {
                    "ticker": ticker,
                    "current_value": round(current_value, 2),
                    "current_weight": round(current_weight, 4),
                    "target_weight": round(target_weight, 4),
                    "target_value": round(target_value, 2),
                    "gap": round(gap, 2),
                    "action": action,
                    "entry_status": entry_status,
                }
            )

        for row in positions:
            ticker = str(row.get("ticker") or "").upper()
            if not ticker or ticker in targets:
                continue
            current_value = float(row.get("current_value") or 0.0)
            current_weight = 0.0 if total_value <= 0 else current_value / total_value
            rows.append(
                {
                    "ticker": ticker,
                    "current_value": round(current_value, 2),
                    "current_weight": round(current_weight, 4),
                    "target_weight": 0.0,
                    "target_value": 0.0,
                    "gap": round(-current_value, 2),
                    "action": "overweight" if current_value > 0 else "hold",
                    "entry_status": "hold_existing" if current_value > 0 else "watch_only",
                }
            )

        # Post-processing pass: upgrade hold → hold_or_trim for any position
        # whose current weight already exceeds the max_position_pct cap.
        # This makes the over-cap signal visible in the allocation table itself,
        # not just as a separate risk_flag text string.
        _max_pct = float(get_risk_profile().max_position_pct)
        if total_value > 0:
            for row in rows:
                _w = (row.get("current_value") or 0.0) / total_value
                if _w > _max_pct and row["action"] in ("hold", "overweight"):
                    row["action"] = "hold_or_trim"
                    row["entry_status"] = "avoid_adding"

        risks = self._risk_flags(portfolio_summary, rows)
        buy_plan = self._build_cash_deployment_plan(
            raw_buy_gaps,
            prices_by_ticker=prices_by_ticker,
            cash_available=cash_available,
            min_cash_floor_pct=min_underweight_cash_floor_pct,
            risk_sized_plans=risk_sized_plans,
        )
        excluded = self._excluded_from_buy_plan(rows)
        return {
            "agent": "calculation",
            "cash_available": round(cash_available, 2),
            "investable_value": round(investable_value, 2),
            "target_weights": targets,
            "strategic_target_weights": strategic_targets,
            "optimization": optimization_profile,
            "allocation_rows": rows,
            "buy_plan": buy_plan,
            "excluded_from_buy_plan": excluded,
            "total_buy_needed_to_target": round(total_buy_needed, 2),
            "cash_deployed": round(sum(row["amount"] for row in buy_plan), 2),
            "risk_flags": risks,
            "recommendation": self._recommendation(rows, risks, cash_available),
        }

    def _build_optimization_profile(self, strategic_targets: dict[str, float]) -> dict[str, Any]:
        if self.optimization_service is None:
            return {
                "agent": "optimization",
                "method": "strategic_fallback",
                "blended_weights": strategic_targets,
                "warnings": ["No optimization service configured."],
            }
        try:
            return self.optimization_service.build_risk_aware_targets(
                target_weights=strategic_targets
            )
        except Exception as exc:
            return {
                "agent": "optimization",
                "method": "strategic_fallback",
                "blended_weights": strategic_targets,
                "warnings": [f"Risk-aware optimization failed: {exc}"],
            }

    def action_brief(
        self,
        portfolio_summary: dict[str, Any],
        research_brief: dict[str, Any] | None = None,
        cash_available: float = 0.0,
    ) -> dict[str, Any]:
        allocation = self.recommend_allocation(portfolio_summary, cash_available=cash_available)
        research_signal = (
            None if research_brief is None else research_brief.get("sentiment", {}).get("label")
        )
        return {
            "agent": "calculation",
            "allocation": allocation,
            "research_signal": research_signal,
            "action_summary": self._combine_action(allocation, research_signal),
        }

    @staticmethod
    def _risk_flags(portfolio_summary: dict[str, Any], rows: list[dict[str, Any]]) -> list[str]:
        flags: list[str] = []
        positions = portfolio_summary.get("positions", [])
        total_value = float(portfolio_summary.get("total_value") or 0)
        max_position_pct = float(get_risk_profile().max_position_pct)
        for row in positions:
            if total_value <= 0:
                continue
            weight = float(row.get("current_value") or 0) / total_value
            if weight > max_position_pct:
                flags.append(
                    f"{row['ticker']} exceeds the {max_position_pct:.0%} max-position cap "
                    f"at {weight:.1%} of portfolio value."
                )
        for row in rows:
            if row["action"] == "avoid" and row.get("gap", 0) < 0:
                flags.append(f"{row['ticker']} is above target by ${abs(row['gap']):,.2f}.")
        return flags

    @staticmethod
    def _recommendation(
        rows: list[dict[str, Any]],
        risks: list[str],
        cash_available: float,
    ) -> str:
        buy_rows = [
            row for row in rows
            if row.get("entry_status") in ("buy_now", "buy_pullback")
        ]
        if not buy_rows:
            return "No obvious buy gap versus the current default target weights."
        tickers = ", ".join(row["ticker"] for row in buy_rows[:3])
        cash_text = "with available cash" if cash_available > 0 else "when new cash is available"
        risk_text = " Watch concentration risk." if risks else ""
        return f"Prioritize {tickers} {cash_text} based on target-weight gaps.{risk_text}"

    @staticmethod
    def _build_cash_deployment_plan(
        raw_buy_gaps: list[tuple[str, float]],
        *,
        prices_by_ticker: dict[str, float],
        cash_available: float,
        min_cash_floor_pct: float,
        risk_sized_plans: dict[str, dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        if not raw_buy_gaps:
            return []
        total_gap = sum(gap for _, gap in raw_buy_gaps)
        deployable_cash = min(max(0.0, cash_available), total_gap)
        if deployable_cash <= 0:
            return []
        proportional = {
            ticker: deployable_cash * gap / total_gap
            for ticker, gap in raw_buy_gaps
        }
        floored = AllocationService._apply_underweight_cash_floor(
            proportional,
            deployable_cash=deployable_cash,
            min_cash_floor_pct=min_cash_floor_pct,
        )
        result = []
        for ticker, _ in raw_buy_gaps:
            exit_plan = (risk_sized_plans or {}).get(ticker)
            if exit_plan is not None:
                amount = float(exit_plan.get("position_size_dollars", floored[ticker]))
                row: dict[str, Any] = {
                    "ticker": ticker,
                    "amount": round(amount, 2),
                    "estimated_shares": _estimated_shares(amount, prices_by_ticker.get(ticker)),
                    "plan_type": "risk_sized",
                    "stop_price": exit_plan.get("stop_price") or exit_plan.get("initial_stop"),
                    "stop_basis": exit_plan.get("stop_basis"),
                    "stop_distance_pct": exit_plan.get("stop_distance_pct"),
                    "risk_per_share": exit_plan.get("risk_per_share"),
                    "max_loss_dollars": exit_plan.get("max_loss_dollars"),
                    "take_profit_1": exit_plan.get("take_profit_1"),
                    "take_profit_2": exit_plan.get("take_profit_2"),
                    "max_holding_days": exit_plan.get("max_holding_days"),
                }
            else:
                row = {
                    "ticker": ticker,
                    "amount": round(floored[ticker], 2),
                    "estimated_shares": _estimated_shares(
                        floored[ticker],
                        prices_by_ticker.get(ticker),
                    ),
                    "plan_type": "cash_capped",
                }
            result.append(row)
        return result

    @staticmethod
    def _apply_underweight_cash_floor(
        amounts: dict[str, float],
        *,
        deployable_cash: float,
        min_cash_floor_pct: float,
    ) -> dict[str, float]:
        if not amounts or deployable_cash <= 0 or min_cash_floor_pct <= 0:
            return amounts
        floor = deployable_cash * min(0.25, min_cash_floor_pct)
        if floor * len(amounts) > deployable_cash:
            floor = deployable_cash / len(amounts)
        result = dict(amounts)
        shortfall = 0.0
        above_floor: dict[str, float] = {}
        for ticker, amount in result.items():
            if amount < floor:
                shortfall += floor - amount
                result[ticker] = floor
            else:
                above_floor[ticker] = amount - floor
        available_reduction = sum(above_floor.values())
        if shortfall > 0 and available_reduction > 0:
            for ticker, extra in above_floor.items():
                result[ticker] -= shortfall * extra / available_reduction
        return result

    @staticmethod
    def _excluded_from_buy_plan(rows: list[dict[str, Any]]) -> list[dict[str, str]]:
        excluded = []
        for row in rows:
            entry_status = row.get("entry_status", row["action"])
            if entry_status == "avoid" and row.get("gap", 0) < 0:
                excluded.append(
                    {
                        "ticker": row["ticker"],
                        "reason": (
                            "Already above blended target weight; buying more would increase "
                            "concentration risk."
                        ),
                    }
                )
            elif entry_status == "avoid" and row.get("gap", 0) >= 0:
                excluded.append(
                    {
                        "ticker": row["ticker"],
                        "reason": "AI verdict was not buy; keep this dynamic name watch-only.",
                    }
                )
            elif entry_status in ("hold_existing", "watch_only"):
                excluded.append(
                    {
                        "ticker": row["ticker"],
                        "reason": "Close enough to blended target; no new cash needed now.",
                    }
                )
            elif entry_status == "avoid_adding":
                excluded.append(
                    {
                        "ticker": row["ticker"],
                        "reason": (
                            "Position exceeds max-concentration cap. "
                            "Do not add; consider trimming instead."
                        ),
                    }
                )
        return excluded

    @staticmethod
    def _combine_action(allocation: dict[str, Any], research_signal: str | None) -> str:
        base = allocation["recommendation"]
        if research_signal == "bearish":
            return (
                f"{base} Research signal is bearish, so scale in slowly rather than buying "
                "all at once."
            )
        if research_signal == "bullish":
            return f"{base} Research signal is bullish, but still respect concentration limits."
        return f"{base} Research signal is mixed or unavailable, so avoid overconfident action."


def _normalize_weights(weights: dict[str, float]) -> dict[str, float]:
    cleaned = {str(key).upper(): max(0.0, float(value)) for key, value in weights.items()}
    total = sum(cleaned.values())
    if total <= 0:
        raise ValueError("target weights must sum to a positive value.")
    return {key: value / total for key, value in cleaned.items()}


def _estimated_shares(amount: float, price: float | None) -> float | None:
    if price is None or price <= 0:
        return None
    return round(amount / price, 4)
