"""Arm B: the free rule the committee has to beat.

Arm C is four analysts, a bull/bear debate, a manager and a trader — about seven
model calls per name. This is the same decision computed from the same
`CandidatePacket` with arithmetic. If arm C cannot beat it, the lane is paying
seven calls for something a millisecond of ATR maths already had.

Every constant here is either an ATR multiple picked for reachability inside the
lane's 2-10 day horizon, or a number frozen elsewhere in the repo. **None of them
may be fitted to outcomes.** A tuned baseline is not a baseline — it is a second
strategy, and beating one proves nothing.

Deterministic on purpose, which is what makes the comparison possible at all: the
packet is stored on every decision row, so arm B can be replayed for every day arm
C has ever run, including retroactively. Only the forward returns have to wait,
and they accrue for both arms at the same rate.
"""

from __future__ import annotations

from typing import Any

from .plan import ENTER_ON_PULLBACK, NO_TRADE, TradePlan, finalize

# Half an ATR below the close: the smallest band that is not a market order and
# is still reachable within the horizon. Wider would fill on noise, narrower
# would rarely fill at all.
ENTRY_BAND_ATR = 0.5
# Volatility-scaled so the stop means the same thing on a $9 name and a $900 one.
STOP_ATR = 1.5
# Fixes reward-to-risk at 2.0 by construction — above the gate's 1.8 floor, so
# arm B is never rejected on geometry alone and the comparison stays about
# selection rather than about plan shape.
TARGET_ATR = 3.0
# Recorded, never tuned. C2 froze this: the chase guard showed no discriminative
# power on the old pool (167 buys, deflated |t| < 1.2, and one variable pointing
# the wrong way). It stays as an arm B versus arm C difference, not as a knob.
NO_CHASE_ATR = 0.25

MIN_REWARD_RISK = 1.8
# The account's disaster stop. Composed with the structure stop rather than
# chosen over it: the structure stop defines the trade, this bounds the loss.
HARD_STOP_PCT = 0.15

# The packet's own enums, not invented ones. `BreakoutState` is
# NONE/TESTING/CONFIRMED and `PullbackState` is NONE/SHALLOW/DEEP; the first
# version of this guessed longer names and rejected all 27 candidates, which
# reads as a decision and is actually a typo.
#
# TESTING is excluded: a breakout being tested has not happened yet, and arm B
# must take a position the packet supports rather than one it is waiting for.
# DEEP is excluded for the mirror reason — a deep pullback in a 2-10 day
# continuation setup is the setup failing, not presenting.
BREAKOUT_SETUPS = frozenset({"CONFIRMED"})
# Measured over 179 eligible events across 2026-07-27..30: `pullback_state` was
# NONE on every one. `packet_builder` computes `breakout_state` and
# `extension_state` and never assigns this field, so it holds its schema default
# forever and this branch is unreachable today.
#
# It is kept rather than deleted because the gap is in the builder, not here:
# when the field starts being computed, arm B should already know what to do with
# it. Until then arm B is, in effect, "enter on a confirmed breakout" — which is
# what the comparison is actually measuring, and saying so is the difference
# between a known scope and a silent one.
PULLBACK_SETUPS = frozenset({"SHALLOW"})


def _num(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out else None  # NaN is not a price


def plan_from_packet(
    packet: dict[str, Any],
    *,
    min_reward_risk: float = MIN_REWARD_RISK,
) -> TradePlan:
    """The deterministic plan for one candidate, already finalized.

    Returns NO_TRADE rather than raising when the packet cannot support a plan:
    a missing ATR is an absence of evidence, and arm B declining is a real
    decision that the comparison needs to see, not an error to skip over.
    """
    ticker = str(packet.get("ticker") or "").upper()
    setup_family = str(packet.get("setup_family") or "")
    price = packet.get("price") or {}
    close = _num(price.get("close"))
    atr = _num(price.get("atr_14"))

    if not ticker or close is None or close <= 0 or atr is None or atr <= 0:
        return TradePlan(
            ticker=ticker or "?", action=NO_TRADE, setup_family=setup_family,
            blockers=["packet lacks a close or a positive ATR14"],
        )

    # The selector's gates already admitted this name. Arm B must not re-litigate
    # admission, or the two arms stop scoring the same population.
    breakout = str(price.get("breakout_state") or "NONE").upper()
    pullback = str(price.get("pullback_state") or "NONE").upper()
    if breakout not in BREAKOUT_SETUPS and pullback not in PULLBACK_SETUPS:
        return TradePlan(
            ticker=ticker, action=NO_TRADE, setup_family=setup_family,
            blockers=[f"no named setup: breakout={price.get('breakout_state')} "
                      f"pullback={price.get('pullback_state')}"],
        )

    entry_high = close
    entry_low = close - ENTRY_BAND_ATR * atr
    structure_stop = close - STOP_ATR * atr
    stop = max(structure_stop, close * (1.0 - HARD_STOP_PCT))

    plan = TradePlan(
        ticker=ticker,
        action=ENTER_ON_PULLBACK,
        setup_family=setup_family,
        entry_low=round(entry_low, 4),
        entry_high=round(entry_high, 4),
        no_chase_above=round(close + NO_CHASE_ATR * atr, 4),
        initial_stop=round(stop, 4),
        invalidation_price=round(stop, 4),
        target_1=round(close + TARGET_ATR * atr, 4),
        # Required by `validate`, and both carry a meaning C1 and the account
        # profile already fixed. `time_stop_days` is an evaluation boundary, not
        # an exit rule: the time stop is a confirmed leak here (sold names ran
        # +38.7% excess over the next 20 days), so it is recorded and never acted
        # on. `max_position_risk_pct` is the frozen 3% of NAV per trade.
        time_stop_days=10,
        max_holding_days=10,
        max_position_risk_pct=0.03,
        thesis=f"{setup_family}: deterministic ATR band, no model call",
        evidence_ids=["price.close", "price.atr_14",
                      "price.breakout_state", "price.pullback_state"],
    )
    # `last_price` is the same close the band is built from, so the chase demotion
    # can only fire through the packet's own numbers — never through a later quote
    # that arm C did not see either.
    return finalize(plan, min_reward_risk=min_reward_risk, last_price=close)


def enters(plan: TradePlan) -> bool:
    """Both arms reduce to one bit: did this name get bought, or not."""
    from .plan import ENTER_ACTIONS

    return plan.action in ENTER_ACTIONS
