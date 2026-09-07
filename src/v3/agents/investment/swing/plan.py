"""TradePlan: what an entry has to commit to before it is allowed to be one.

BUY/HOLD/SELL is the wrong vocabulary for a 2-10 day holding period. "Enter on
a pullback" and "enter on a breakout" are opposite instructions that a single
BUY collapses into one, and which of the two it was is exactly what a later
review needs in order to say whether the plan or the execution failed.

`expected_reward_risk` is a computed property, not an input field. If the
committee supplied its own RR number, the RR >= 1.8 gate would be the model
writing its own permission slip; deriving it from the geometry means the only
way to raise RR is to move the stop or the target, and both of those are
visible commitments that the geometry validators then check.

The numeric fields are produced by the deterministic layer (ATR-derived entry
zone, stop, and targets). The committee contributes `action`, `thesis`,
`counter_thesis`, `confidence` and `evidence_ids` — judgement and citation, no
arithmetic. That division is what makes "the LLM cannot overwrite numeric
fields" a structural fact rather than a hope.

On `time_stop_days`: it is required on an entry because a swing plan without a
declared clock is not a swing plan. It is a *recorded* commitment, not a live
sell trigger — this repo has already confirmed a 21-day time stop leaks (the
names it sold were +38.7% excess over the next 20 days), so the lane records
expiry as an observation and takes no action on it until the ablation says
otherwise. See docs/swing_agent_architecture_audit.md §6 C1.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ENTER_NOW = "ENTER_NOW"
ENTER_ON_PULLBACK = "ENTER_ON_PULLBACK"
ENTER_ON_BREAKOUT = "ENTER_ON_BREAKOUT"
WATCH = "WATCH"
NO_TRADE = "NO_TRADE"
REDUCE = "REDUCE"
EXIT = "EXIT"

Action = Literal[
    "ENTER_NOW", "ENTER_ON_PULLBACK", "ENTER_ON_BREAKOUT",
    "WATCH", "NO_TRADE", "REDUCE", "EXIT",
]
ENTER_ACTIONS = frozenset({ENTER_NOW, ENTER_ON_PULLBACK, ENTER_ON_BREAKOUT})


class TradePlan(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    ticker: str
    action: Action
    direction: Literal["LONG"] = "LONG"
    setup_family: str

    entry_low: float | None = None
    entry_high: float | None = None
    no_chase_above: float | None = None
    invalidation_price: float | None = None
    initial_stop: float | None = None
    target_1: float | None = None
    target_2: float | None = None

    time_stop_days: int | None = None
    max_holding_days: int | None = None
    max_position_risk_pct: float | None = None

    thesis: str = ""
    counter_thesis: str = ""
    confidence: float | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)

    @property
    def expected_reward_risk(self) -> float | None:
        """Reward/risk at the worst fill in the zone. None when ungeometrable.

        Entry at `entry_high` and not the midpoint: a plan that only clears the
        bar when filled at the good end of its own zone has not cleared it.
        """
        if self.entry_high is None or self.initial_stop is None or self.target_1 is None:
            return None
        risk = self.entry_high - self.initial_stop
        if risk <= 0:
            return None
        return (self.target_1 - self.entry_high) / risk


def validate(plan: TradePlan) -> list[str]:
    """Every reason this plan is not admissible. Empty means it is.

    Non-entry actions carry no burden: the cost of being wrong lives entirely
    on the entry side, so that is where the completeness rules sit.
    """
    problems: list[str] = []
    if plan.confidence is not None and not 0.0 <= plan.confidence <= 1.0:
        problems.append("confidence outside [0, 1]")

    if plan.action not in ENTER_ACTIONS:
        return problems

    required = {
        "entry_low": plan.entry_low,
        "entry_high": plan.entry_high,
        "no_chase_above": plan.no_chase_above,
        "invalidation_price": plan.invalidation_price,
        "initial_stop": plan.initial_stop,
        "target_1": plan.target_1,
        "time_stop_days": plan.time_stop_days,
        "max_holding_days": plan.max_holding_days,
        "max_position_risk_pct": plan.max_position_risk_pct,
    }
    for name, value in required.items():
        if value is None:
            problems.append(f"{plan.action} requires {name}")
    if not plan.evidence_ids:
        problems.append(f"{plan.action} must cite at least one evidence id")
    if problems:
        return problems  # geometry checks below would only report noise

    if plan.entry_low > plan.entry_high:
        problems.append("entry_low above entry_high")
    if plan.initial_stop >= plan.entry_low:
        problems.append("initial_stop is not below the entry zone")
    if plan.invalidation_price > plan.entry_low:
        problems.append("invalidation_price is above the entry zone")
    if plan.target_1 <= plan.entry_high:
        problems.append("target_1 is not above the entry zone")
    if plan.target_2 is not None and plan.target_2 < plan.target_1:
        problems.append("target_2 below target_1")
    if plan.no_chase_above < plan.entry_high:
        problems.append("no_chase_above is below the entry zone")
    if plan.time_stop_days < 1:
        problems.append("time_stop_days must be at least 1")
    if plan.max_holding_days < plan.time_stop_days:
        problems.append("max_holding_days is shorter than time_stop_days")
    if plan.max_position_risk_pct <= 0:
        problems.append("max_position_risk_pct must be positive")
    return problems


def finalize(
    plan: TradePlan,
    *,
    min_reward_risk: float,
    last_price: float | None = None,
) -> TradePlan:
    """Apply the automatic downgrades and return the plan the lane will act on.

    Three demotions, in the order their causes are decisive: a structurally
    broken plan is NO_TRADE, a plan that does not pay for its own risk is
    NO_TRADE, and a plan whose price has already run past the chase limit is
    WATCH — the setup is not wrong there, it is just no longer buyable at the
    level that made it worth buying.
    """
    problems = validate(plan)
    if problems:
        return plan.model_copy(update={"action": NO_TRADE, "blockers": problems})

    if plan.action not in ENTER_ACTIONS:
        return plan

    reward_risk = plan.expected_reward_risk
    if reward_risk is None or reward_risk < min_reward_risk:
        return plan.model_copy(update={
            "action": NO_TRADE,
            "blockers": [f"reward/risk {reward_risk} below floor {min_reward_risk}"],
        })

    if last_price is not None and last_price > plan.no_chase_above:
        return plan.model_copy(update={
            "action": WATCH,
            "blockers": [f"last_price {last_price} above no_chase_above {plan.no_chase_above}"],
        })

    return plan
