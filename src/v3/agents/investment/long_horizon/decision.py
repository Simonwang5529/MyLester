"""LongHorizonDecision: what the committee must produce, and what it may not.

BUY/HOLD/SELL is too coarse for a two-quarter book. Trimming because a thesis
broke and trimming because the price ran ahead of it are opposite situations
that a single SELL collapses into one, and the difference is exactly what a
later review needs to know.

The validators exist because a long-horizon thesis degrades into a company
description unless something refuses to accept one. A decision to open or add
must name what would prove it wrong, when the next real information arrives,
and where our view differs from the price — all three, or it is rejected.

There are two decision sources. `mechanical_decision` derives everything from
the L1-L5 evidence with no model call: it makes the lane runnable today and,
more usefully, it is the baseline any committee has to beat before its cost is
justified. The LLM source consumes the same bundle plus a committee transcript.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from .features import Feature

POLICY = "long_horizon_selector_v1"

INITIATE = "INITIATE"
ADD = "ADD"
HOLD = "HOLD"
TRIM_VALUATION = "TRIM_VALUATION"
TRIM_THESIS = "TRIM_THESIS"
EXIT_INVALIDATED = "EXIT_INVALIDATED"
WATCH = "WATCH"
REJECT = "REJECT"

ACTIONS = {INITIATE, ADD, HOLD, TRIM_VALUATION, TRIM_THESIS, EXIT_INVALIDATED, WATCH, REJECT}
OPENING_ACTIONS = {INITIATE, ADD}

VALUATION_STATES = {"CHEAP", "FAIR", "FULL", "EXTREME", "UNKNOWN"}
FRAGILITY_LEVELS = {"LOW", "MEDIUM", "HIGH"}

# Phrases that describe a company rather than state a disagreement with the
# market. A thesis built only from these says nothing a screen could not.
_GENERIC = re.compile(
    r"(strong fundamental|good compan|industry (outlook|prospects) (is|are) (good|strong)"
    r"|well[- ]positioned|solid execution|attractive long[- ]term)",
    re.I,
)


@dataclass(frozen=True)
class KillCondition:
    """A pre-registered invalidation condition the machine can actually check.

    These were sentences. `validate()` required at least one before an opening
    was admissible, `mechanical_decision` derived three, the ledger recorded
    them and the runner printed them — and nothing ever evaluated one. So the
    state machine's INVALIDATED -> COOLDOWN path, the lane's whole re-entry
    guard, was unreachable: 2,333 state transitions on file and not one of
    either. A kill condition nobody evaluates is a sentence about risk, which
    is the thing this lane's own docstring says it refuses to accept.

    `label` is the sentence, kept verbatim so the ledger and the dashboard read
    exactly as before. The rest is what makes it checkable.

    `consecutive_periods > 1` means the breach must hold across that many
    distinct fiscal periods — the difference between "margin fell this quarter"
    and "margin is falling". Periods, not runs: this lane runs daily, so
    counting runs would turn two quarters into two days.
    """

    metric: str
    op: str            # "<" or ">"
    threshold: float
    label: str
    consecutive_periods: int = 1

    def __str__(self) -> str:
        return self.label

    def breached(self, value: float | None) -> bool:
        """Missing is missing: an absent value is not a breach.

        Same rule as `features.py`. A company that stopped reporting a metric
        has not failed the condition on it — treating None as a breach would
        exit positions on a data outage.
        """
        if value is None:
            return False
        return value < self.threshold if self.op == "<" else value > self.threshold

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, row: Any) -> KillCondition | None:
        """A stored row back into a condition; `None` for anything unreadable.

        Rows written before this existed are plain strings. They carry no
        threshold, so they stay unevaluated rather than being guessed at — the
        positions holding them predate the check and keep their old behaviour.
        """
        if not isinstance(row, dict):
            return None
        try:
            return cls(
                metric=str(row["metric"]), op=str(row["op"]),
                threshold=float(row["threshold"]), label=str(row.get("label") or ""),
                consecutive_periods=int(row.get("consecutive_periods") or 1),
            )
        except (KeyError, TypeError, ValueError):
            return None


@dataclass
class LongHorizonDecision:
    ticker: str
    as_of_date: str
    action: str
    expected_horizon_days: int | None = None
    thesis: str = ""
    primary_driver: str = ""
    market_expectation: str = ""
    belief_gap: str = ""
    valuation_state: str = "UNKNOWN"
    thesis_fragility: str = "MEDIUM"
    invalidation_conditions: list[KillCondition] = field(default_factory=list)
    next_information_date: str | None = None
    # The newest SEC filing date behind this decision's L1/L3 features. Derived,
    # never passed in: the caller that knows it is the one holding the features.
    # It is what lets a fill ask "is this thesis older than the last result the
    # market has read", which nothing could ask while the answer was not stored.
    fundamentals_asof: str | None = None
    review_trigger: str = ""
    confidence: float | None = None
    evidence_ids: list[str] = field(default_factory=list)
    dissent: str = ""
    red_team_summary: str = ""
    source: str = "mechanical"
    policy_version: str = POLICY

    def to_dict(self) -> dict[str, Any]:
        """Two views of one list: the sentences the ledger and dashboard have
        always read, and the structured form the evaluator needs. Emitting only
        dicts would render `[object Object]` in the v3 dashboard, which joins
        this field as text."""
        payload = asdict(self)
        payload["invalidation_conditions"] = [str(c) for c in self.invalidation_conditions]
        payload["kill_conditions"] = [
            c.to_dict() for c in self.invalidation_conditions if isinstance(c, KillCondition)
        ]
        return payload


def validate(decision: LongHorizonDecision) -> list[str]:
    """Every reason this decision is not admissible. Empty means it is."""
    problems: list[str] = []
    if decision.action not in ACTIONS:
        problems.append(f"unknown action {decision.action!r}")
    if decision.valuation_state not in VALUATION_STATES:
        problems.append(f"unknown valuation_state {decision.valuation_state!r}")
    if decision.thesis_fragility not in FRAGILITY_LEVELS:
        problems.append(f"unknown thesis_fragility {decision.thesis_fragility!r}")
    if decision.confidence is not None and not 0.0 <= decision.confidence <= 1.0:
        problems.append("confidence outside [0, 1]")

    if decision.action not in OPENING_ACTIONS:
        return problems

    # Opening or adding is the only place where being wrong costs money, so the
    # burden sits entirely here.
    if not decision.invalidation_conditions:
        problems.append("INITIATE/ADD requires at least one invalidation condition")
    if not decision.next_information_date:
        problems.append("INITIATE/ADD requires next_information_date")
    elif decision.next_information_date <= decision.as_of_date:
        # Presence was the only test, and a hardcoded future constant satisfied
        # it for as long as it was hardcoded. The moment real dates arrived, a
        # stale calendar put 19 openings on record whose "next information"
        # had already happened — a thesis whose review trigger is in the past
        # is one nothing will ever come back to.
        problems.append(
            f"next_information_date {decision.next_information_date} is not after "
            f"as_of {decision.as_of_date}"
        )
    if not decision.belief_gap.strip():
        problems.append("INITIATE/ADD requires an explicit belief_gap")
    if not decision.market_expectation.strip():
        problems.append("INITIATE/ADD requires market_expectation")
    if not decision.expected_horizon_days:
        problems.append("INITIATE/ADD requires expected_horizon_days")
    if not decision.evidence_ids:
        problems.append("INITIATE/ADD must cite at least one evidence id")
    if _GENERIC.search(decision.thesis):
        # `and not decision.evidence_ids` used to guard this, which is the
        # failure condition of the check two lines above — so it could only add
        # a second message to a decision already rejected, and the case it was
        # written for (pure boilerplate that cites one evidence id) passed. 0 of
        # 5,867 opening rows on file match, so this costs nothing today; the
        # first committee to write "well-positioned" is when it would have.
        problems.append("thesis is generic: it describes the company, not a disagreement")
    if len(decision.thesis.split()) < 12:
        problems.append("thesis too short to state a disagreement")
    return problems


def _v(features: dict[str, Feature], name: str) -> float | None:
    feature = features.get(name)
    return feature.value if feature else None


def _valuation_state(l4: dict[str, Feature], peer_percentile: float | None) -> str:
    if peer_percentile is None:
        return "UNKNOWN"
    if peer_percentile >= 0.90:
        return "EXTREME"
    if peer_percentile >= 0.70:
        return "FULL"
    if peer_percentile <= 0.30:
        return "CHEAP"
    return "FAIR"


def _horizon_days(l1: dict[str, Feature], l2: dict[str, Feature]) -> int:
    """Different theses pay off on different clocks, so this is per-decision.

    A revision-led case resolves on the next couple of prints; a margin
    inflection takes several quarters to show up in reported numbers.
    """
    margin_led = any(
        (_v(l1, name) or 0) > 0 for name in ("operating_margin_delta", "fcf_margin_delta")
    )
    revision_led = (_v(l2, "revision_breadth_30d") or 0) > 0.3
    if margin_led and not revision_led:
        return 189
    if revision_led and not margin_led:
        return 63
    return 126


def mechanical_decision(
    *,
    ticker: str,
    as_of: str,
    state: str,
    gates_passed: bool,
    gate_failures: list[str],
    l1: dict[str, Feature],
    l2: dict[str, Feature],
    l3: dict[str, Feature],
    l4: dict[str, Feature],
    fragility: dict[str, Any],
    peer_percentile: float | None,
    next_information_date: str | None,
    is_held: bool,
) -> LongHorizonDecision:
    """The no-model baseline. Deterministic, cheap, and the bar a committee
    must clear before its cost is worth paying (spec §13)."""
    valuation = _valuation_state(l4, peer_percentile)
    drivers = [
        (name, _v(l1, name))
        for name in ("revenue_growth_acceleration", "operating_margin_delta", "fcf_margin_delta")
        if (_v(l1, name) or 0) > 0
    ]
    drivers.sort(key=lambda pair: -(pair[1] or 0))
    primary = drivers[0][0] if drivers else ""
    breadth = _v(l2, "revision_breadth_30d")
    evidence_ids = [name for name, _ in drivers]
    if breadth is not None:
        evidence_ids.append("revision_breadth_30d")

    invalidations: list[KillCondition] = []
    if primary:
        invalidations.append(KillCondition(
            metric=primary, op="<", threshold=0.0, consecutive_periods=2,
            label=f"{primary} turns negative for two consecutive quarters"))
    if breadth is not None:
        invalidations.append(KillCondition(
            metric="revision_breadth_30d", op="<", threshold=0.0,
            label="30d revision breadth falls below zero"))
    leverage = _v(l3, "net_debt_to_ebitda")
    if leverage is not None:
        # Registered against the leverage at opening, and then frozen with the
        # decision: re-deriving it each run would ratchet the ceiling upward
        # with the very number it is supposed to catch.
        ceiling = max(3.0, leverage + 1)
        invalidations.append(KillCondition(
            metric="net_debt_to_ebitda", op=">", threshold=ceiling,
            label=f"net debt / EBITDA rises above {ceiling:.1f}"))

    if is_held:
        # First, because it outranks every other reading of a holding. A name
        # whose pre-registered kill condition fired is not a trim candidate to
        # be weighed against valuation: the thesis it was opened on is over.
        if state == "INVALIDATED":
            action = EXIT_INVALIDATED
        elif state == "WEAKENING":
            action = TRIM_THESIS
        elif valuation == "EXTREME":
            action = TRIM_VALUATION
        else:
            action = HOLD
    elif state == "ELIGIBLE" and gates_passed:
        action = INITIATE
    elif state in ("BUILDING", "WATCH"):
        action = WATCH
    else:
        action = REJECT

    thesis = (
        f"{ticker}: {primary or 'no single driver'} is improving while 30-day revision "
        f"breadth stands at {breadth:.2f}; valuation reads {valuation.lower()} against peers "
        f"measured the same day."
        if primary and breadth is not None
        else f"{ticker}: insufficient converging evidence for a long-horizon thesis."
    )
    market_expectation = (
        f"peer-relative multiple at the {peer_percentile:.0%} percentile implies the market "
        f"already prices {'above-average' if (peer_percentile or 0) > 0.5 else 'below-average'} "
        f"outcomes"
        if peer_percentile is not None
        else ""
    )
    belief_gap = (
        f"consensus is revising up ({breadth:.2f} breadth) faster than the multiple has "
        f"re-rated" if breadth is not None and peer_percentile is not None else ""
    )

    return LongHorizonDecision(
        ticker=ticker,
        as_of_date=as_of,
        action=action,
        expected_horizon_days=_horizon_days(l1, l2) if action in OPENING_ACTIONS else None,
        thesis=thesis,
        primary_driver=primary,
        market_expectation=market_expectation,
        belief_gap=belief_gap,
        valuation_state=valuation,
        thesis_fragility=str(fragility.get("level") or "MEDIUM"),
        # Attached whatever the action is. Gating them on OPENING_ACTIONS made
        # a holding's list empty — its own action is HOLD — and
        # committee_decision reads the list from this baseline, so every
        # upgrade of a holding to ADD failed validation for a reason no
        # evidence could satisfy. validate() only requires them for opening
        # actions, so carrying them on a HOLD costs nothing and states what
        # would end the position.
        invalidation_conditions=invalidations,
        next_information_date=next_information_date if action in OPENING_ACTIONS else None,
        fundamentals_asof=max(
            (f.available_at for f in (*l1.values(), *l3.values()) if f.available_at),
            default=None),
        review_trigger="next scheduled earnings or a break in an invalidation condition",
        confidence=None,  # a rule has no calibrated confidence and will not invent one
        evidence_ids=evidence_ids,
        dissent="; ".join(gate_failures),
        red_team_summary="",
        source="mechanical",
    )
