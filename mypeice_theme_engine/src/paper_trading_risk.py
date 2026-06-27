from __future__ import annotations

from paper_trading_state import RiskEventRow


def assess_drawdown_level(drawdown_pct: float) -> str:
    """Return the governance level for a negative paper drawdown percentage."""
    if drawdown_pct <= -20.0:
        return "PAPER_STOP_CONDITION"
    if drawdown_pct <= -15.0:
        return "PAPER_RISK_REVIEW"
    if drawdown_pct <= -10.0:
        return "WARNING"
    return "OK"


def check_shadow_verdict(
    risk_state: str, date_str: str
) -> tuple[bool, RiskEventRow | None]:
    valid_states = {"FULL", "REDUCED", "CASH", "REENTRY"}
    if risk_state not in valid_states:
        return True, RiskEventRow(
            date=date_str,
            event_type="INVALID_SHADOW_VERDICT",
            severity="BLOCK",
            description=f"risk_state={risk_state!r} not in {sorted(valid_states)}",
            blocked=True,
        )
    return False, None


def check_price_validity(
    prices: dict[str, float],
    required_tickers: list[str],
    date_str: str,
    prev_prices: dict[str, float] | None = None,
) -> tuple[bool, list[RiskEventRow]]:
    events: list[RiskEventRow] = []
    missing = [t for t in required_tickers if t not in prices or prices[t] <= 0]
    if missing:
        events.append(
            RiskEventRow(
                date=date_str,
                event_type="MISSING_PRICE",
                severity="BLOCK",
                description=f"Missing or invalid prices for: {missing}",
                blocked=True,
            )
        )
        return True, events

    if prev_prices is not None:
        stale = [
            t
            for t in required_tickers
            if t in prev_prices and prices.get(t) == prev_prices.get(t)
        ]
        if stale:
            events.append(
                RiskEventRow(
                    date=date_str,
                    event_type="STALE_PRICE",
                    severity="BLOCK",
                    description=f"Stale prices unchanged from prior day: {stale}",
                    blocked=True,
                )
            )
            return True, events

    return False, []


def check_weight_sum(
    weights: dict[str, float],
    target_exposure: float,
    date_str: str,
    tolerance: float = 0.01,
) -> tuple[bool, RiskEventRow | None]:
    total_weight = sum(weights.values())
    if abs(total_weight - target_exposure) > tolerance:
        return True, RiskEventRow(
            date=date_str,
            event_type="WEIGHT_SUM_FAILURE",
            severity="BLOCK",
            description=(
                f"Weight sum={total_weight:.4f} differs from "
                f"target_exposure={target_exposure:.4f}"
            ),
            blocked=True,
        )
    return False, None


def check_exposure_jump(
    prev_exposure: float,
    new_exposure: float,
    date_str: str,
    threshold_pp: float = 0.25,
) -> tuple[bool, RiskEventRow | None]:
    jump = abs(new_exposure - prev_exposure)
    if jump > threshold_pp:
        return True, RiskEventRow(
            date=date_str,
            event_type="EXPOSURE_JUMP",
            severity="WARNING",
            description=(
                f"Exposure jump={jump:.1%} exceeds threshold={threshold_pp:.1%}; "
                "manual review required"
            ),
            blocked=False,
        )
    return False, None


def check_drawdown_risk(
    paper_drawdown_pct: float, date_str: str
) -> list[RiskEventRow]:
    level = assess_drawdown_level(paper_drawdown_pct)
    if level == "OK":
        return []
    if level == "WARNING":
        return [
            RiskEventRow(
                date=date_str,
                event_type="DRAWDOWN_WARNING",
                severity="WARNING",
                description=f"Paper drawdown={paper_drawdown_pct:.1f}% exceeds -10%",
                blocked=False,
            )
        ]
    if level == "PAPER_RISK_REVIEW":
        return [
            RiskEventRow(
                date=date_str,
                event_type="DRAWDOWN_RISK_REVIEW",
                severity="WARNING",
                description=(
                    f"Paper drawdown={paper_drawdown_pct:.1f}% exceeds -15%; "
                    "manual review required"
                ),
                blocked=False,
            )
        ]
    return [
        RiskEventRow(
            date=date_str,
            event_type="DRAWDOWN_STOP",
            severity="STOP",
            description=(
                f"Paper drawdown={paper_drawdown_pct:.1f}% exceeds -20%; "
                "PAPER_STOP_CONDITION"
            ),
            blocked=False,
        )
    ]


def run_all_risk_checks(
    date_str: str,
    risk_state: str,
    prices: dict[str, float],
    required_tickers: list[str],
    weights: dict[str, float],
    target_exposure: float,
    prev_exposure: float,
    paper_drawdown_pct: float,
    prev_prices: dict[str, float] | None = None,
    exposure_jump_threshold_pp: float = 0.25,
    weight_sum_tolerance: float = 0.01,
) -> tuple[bool, bool, list[RiskEventRow]]:
    all_events: list[RiskEventRow] = []
    orders_blocked = False
    manual_review = False

    blocked, shadow_event = check_shadow_verdict(risk_state, date_str)
    if blocked and shadow_event is not None:
        all_events.append(shadow_event)
        orders_blocked = True

    if not orders_blocked:
        blocked, price_events = check_price_validity(
            prices, required_tickers, date_str, prev_prices=prev_prices
        )
        all_events.extend(price_events)
        if blocked:
            orders_blocked = True

    if not orders_blocked:
        blocked, weight_event = check_weight_sum(
            weights,
            target_exposure,
            date_str,
            tolerance=weight_sum_tolerance,
        )
        if blocked and weight_event is not None:
            all_events.append(weight_event)
            orders_blocked = True

    flagged, exposure_event = check_exposure_jump(
        prev_exposure,
        target_exposure,
        date_str,
        threshold_pp=exposure_jump_threshold_pp,
    )
    if flagged and exposure_event is not None:
        all_events.append(exposure_event)
        manual_review = True

    drawdown_events = check_drawdown_risk(paper_drawdown_pct, date_str)
    all_events.extend(drawdown_events)
    if any(
        e.event_type in {"DRAWDOWN_RISK_REVIEW", "DRAWDOWN_STOP"}
        for e in drawdown_events
    ):
        manual_review = True

    return orders_blocked, manual_review, all_events
