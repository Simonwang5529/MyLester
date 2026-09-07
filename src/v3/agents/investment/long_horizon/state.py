"""Company state machine and admission gates for the long-horizon lane.

The event selector re-ranks the whole market every morning. That is the right
shape for finding today's news and the wrong shape for a two-quarter thesis: a
company does not become interesting and uninteresting on alternating days.

So this lane keeps persistent state per company and moves it on evidence, not
on today's rank. Two consequences follow deliberately:

- A holding is never dropped because its score slipped. Only evidence moves it.
- Cooldown is event-driven. "Do not look again for five days" is a scan
  cadence; "do not look again until the next earnings report or a valuation
  reset" is a thesis statement.

Gates run before ranking. Companies that fail for different reasons are not
comparable on one blended score, so nothing is blended until survivability,
accounting and valuation sanity have each been decided separately.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .features import Feature

POLICY = "long_horizon_selector_v1"

UNSEEN = "UNSEEN"
WATCH = "WATCH"
BUILDING = "BUILDING"
ELIGIBLE = "ELIGIBLE"
HELD = "HELD"
WEAKENING = "WEAKENING"
INVALIDATED = "INVALIDATED"
COOLDOWN = "COOLDOWN"

# Frozen v1. Conservative and explainable beats tuned — nothing here was chosen
# by looking at forward returns, and changing a value requires a new policy
# version so the change log stays honest.
GATES: dict[str, Any] = {
    "liquidity": {"min_price": 5.0, "min_dollar_volume_20d": 10_000_000.0},
    "quality": {
        "require_positive_ttm_fcf": True,
        "max_net_debt_to_ebitda": 3.0,
        "max_share_dilution_yoy": 0.08,
    },
    "estimates": {
        "min_revision_breadth_30d": 0.20,
        "max_revision_reversal": 0.0,
        # Derived, not chosen: breadth is (up − down) / analysts, so a single
        # analyst clears a 0.20 gate whenever n ≤ 5. Below this floor the
        # statistic is not weak, it is undefined — one person changing their
        # mind is not a consensus moving. This is a sample-adequacy floor of
        # the same kind as the evaluator's MIN_CLUSTERS, not a return-tuned
        # parameter, and it moves with the breadth threshold above.
        "min_analyst_count": 6,
    },
    "fundamentals": {
        # guidance_acceleration is listed in the spec but has no PIT source, so
        # this is a genuine three-way choice and says so rather than pretending.
        "require_any": [
            "revenue_growth_acceleration",
            "operating_margin_delta",
            "fcf_margin_delta",
        ],
        "unavailable": ["guidance_acceleration"],
    },
    "valuation": {"max_peer_percentile": 0.90, "growth_override_percentile": 0.90},
}


@dataclass
class CompanyState:
    ticker: str
    state: str = UNSEEN
    since: str | None = None
    thesis_id: str | None = None
    cooldown_until_event: str | None = None
    evidence: dict[str, bool] = field(default_factory=dict)
    # Per metric, the distinct fiscal periods its kill condition has been
    # breached in. Carried across runs because "two consecutive quarters" is a
    # claim about periods, and a daily run sees the same period ~63 times.
    kill_breaches: dict[str, list[str]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ticker": self.ticker,
            "state": self.state,
            "since": self.since,
            "thesis_id": self.thesis_id,
            "cooldown_until_event": self.cooldown_until_event,
            "evidence": dict(self.evidence),
            "kill_breaches": {k: list(v) for k, v in self.kill_breaches.items()},
        }


@dataclass
class GateResult:
    passed: bool
    failures: list[str]
    unavailable: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {"passed": self.passed, "failures": self.failures,
                "unavailable": self.unavailable}


def _v(features: dict[str, Feature], name: str) -> float | None:
    feature = features.get(name)
    return feature.value if feature else None


def evaluate_gates(
    *,
    l1: dict[str, Feature],
    l2: dict[str, Feature],
    l3: dict[str, Feature],
    l4: dict[str, Feature],
    price: float | None,
    dollar_volume: float | None,
    peer_valuation_percentile: float | None = None,
    growth_percentile: float | None = None,
) -> GateResult:
    """Sequential gates. A missing input is recorded as unavailable, never as a
    pass — a company we cannot assess is not a company that qualifies."""
    failures: list[str] = []
    unavailable: list[str] = []

    liquidity = GATES["liquidity"]
    if price is None or dollar_volume is None:
        unavailable.append("liquidity")
    else:
        if price < liquidity["min_price"]:
            failures.append(f"price {price:.2f} < {liquidity['min_price']}")
        if dollar_volume < liquidity["min_dollar_volume_20d"]:
            failures.append("dollar_volume below floor")

    quality = GATES["quality"]
    fcf_positive = _v(l3, "ttm_fcf_positive")
    if fcf_positive is None:
        unavailable.append("ttm_fcf_positive")
    elif quality["require_positive_ttm_fcf"] and fcf_positive == 0.0:
        failures.append("negative TTM free cash flow")

    leverage = _v(l3, "net_debt_to_ebitda")
    if leverage is None:
        unavailable.append("net_debt_to_ebitda")
    elif leverage > quality["max_net_debt_to_ebitda"]:
        failures.append(f"net_debt_to_ebitda {leverage:.1f}")

    dilution = _v(l3, "share_count_growth_yoy")
    if dilution is None:
        unavailable.append("share_count_growth_yoy")
    elif dilution > quality["max_share_dilution_yoy"]:
        failures.append(f"dilution {dilution:.1%}")

    estimates = GATES["estimates"]
    analysts = _v(l2, "analyst_count")
    if analysts is None:
        unavailable.append("analyst_count")
    elif analysts < estimates["min_analyst_count"]:
        failures.append(f"only {analysts:.0f} analysts; breadth is undefined")

    breadth = _v(l2, "revision_breadth_30d")
    if breadth is None:
        unavailable.append("revision_breadth_30d")
    elif breadth < estimates["min_revision_breadth_30d"]:
        failures.append(f"revision_breadth {breadth:.2f}")

    reversal = _v(l2, "revision_reversal_30d")
    if reversal is None:
        unavailable.append("revision_reversal_30d")
    elif reversal > estimates["max_revision_reversal"]:
        failures.append("consensus reversed within 30d")

    # at least one of the inflection signals must be present AND positive
    inflection = GATES["fundamentals"]["require_any"]
    present = [name for name in inflection if _v(l1, name) is not None]
    if not present:
        unavailable.append("fundamental_inflection")
    elif not any((_v(l1, name) or 0) > 0 for name in present):
        failures.append("no fundamental inflection")

    valuation = GATES["valuation"]
    if peer_valuation_percentile is None:
        unavailable.append("peer_valuation_percentile")
    elif peer_valuation_percentile > valuation["max_peer_percentile"]:
        # expensive is allowed only when the growth being bought is equally rare
        if (growth_percentile or 0) < valuation["growth_override_percentile"]:
            failures.append(
                f"valuation percentile {peer_valuation_percentile:.2f} without matching growth"
            )

    missing = REQUIRED_FOR_OPENING.intersection(unavailable)
    return GateResult(
        passed=not failures and not missing, failures=failures, unavailable=unavailable
    )


def evidence_families(
    l1: dict[str, Feature], l2: dict[str, Feature], l3: dict[str, Feature], l4: dict[str, Feature]
) -> dict[str, bool]:
    """Which families actually support the case, as opposed to merely existing."""
    return {
        "l1_fundamental_inflection": any(
            (_v(l1, name) or 0) > 0
            for name in ("revenue_growth_acceleration", "operating_margin_delta",
                         "fcf_margin_delta")
        ),
        # breadth computed from too few analysts is not evidence of anything
        "l2_estimate_persistence": (_v(l2, "revision_breadth_30d") or 0) > 0
        and (_v(l2, "eps_revision_90d") or 0) > 0
        and (_v(l2, "analyst_count") or 0) >= GATES["estimates"]["min_analyst_count"],
        "l3_quality": _v(l3, "ttm_fcf_positive") == 1.0,
        "l4_valuation_support": (_v(l4, "peg") or 99) < 2.0,
    }


def breached_conditions(
    registered: list[dict[str, Any]],
    features: dict[str, Feature],
    *,
    prior_breaches: dict[str, list[str]] | None = None,
) -> tuple[list[str], dict[str, list[str]]]:
    """Which registered kill conditions are breached now, and the new breach log.

    Returns `(labels, breaches)`. `breaches` maps a condition's metric to the
    distinct fiscal periods it has been breached in, and is what a
    `consecutive_periods > 1` condition counts — the lane runs daily, so
    counting runs would collapse "two consecutive quarters" into two days. A
    period only enters the log once, and a period in which the metric recovers
    clears it: two quarters means two in a row, not two ever.

    A condition whose metric this run could not compute is neither breached nor
    cleared; its log is carried forward untouched. Otherwise a single failed
    fetch would reset a quarter of accumulated evidence.
    """
    from .decision import KillCondition

    breaches = {k: list(v) for k, v in (prior_breaches or {}).items()}
    hit: list[str] = []
    for row in registered or []:
        condition = KillCondition.from_dict(row)
        if condition is None:
            continue  # legacy sentence: unevaluable, so not evaluated
        feature = features.get(condition.metric)
        if feature is None or feature.value is None:
            continue
        period = feature.fiscal_period or feature.source_date
        seen = breaches.get(condition.metric, [])
        if not condition.breached(feature.value):
            breaches[condition.metric] = []
            continue
        if period is None:
            # No period to count against — a single-period condition can still
            # fire on the value alone; a multi-period one cannot honestly.
            if condition.consecutive_periods <= 1:
                hit.append(condition.label)
            continue
        if period not in seen:
            seen = [*seen, period]
        breaches[condition.metric] = seen
        if len(seen) >= condition.consecutive_periods:
            hit.append(condition.label)
    return hit, breaches


def next_state(
    current: CompanyState,
    *,
    gates: GateResult,
    evidence: dict[str, bool],
    as_of: str,
    is_held: bool,
    invalidation_hit: bool = False,
    event_occurred: bool = False,
) -> tuple[CompanyState, str]:
    """Returns the new state and the reason, which goes straight to the ledger."""
    supporting = [name for name, ok in evidence.items() if ok]
    core = {"l1_fundamental_inflection", "l2_estimate_persistence"} & set(supporting)

    if invalidation_hit:
        return (
            CompanyState(current.ticker, INVALIDATED, as_of, current.thesis_id,
                         "next_earnings", dict(evidence), dict(current.kill_breaches)),
            "pre-registered invalidation condition hit",
        )

    # A holding leaves on evidence, never on a slipped rank. This is the single
    # most important line in the module: rank-based eviction is what turns a
    # long-horizon book into a daily scanner.
    if is_held:
        state = WEAKENING if not core else HELD
        reason = "held; core evidence lost" if not core else "held; thesis intact"
        return CompanyState(current.ticker, state, as_of, current.thesis_id,
                            None, dict(evidence)), reason

    if current.state in (INVALIDATED, COOLDOWN):
        if not event_occurred:
            return (
                CompanyState(current.ticker, COOLDOWN, current.since, current.thesis_id,
                             current.cooldown_until_event or "next_earnings", dict(evidence)),
                "cooling down until a new information event",
            )
        return CompanyState(current.ticker, WATCH, as_of, None, None, dict(evidence)), \
            "cooldown released by a new event"

    if gates.passed and len(supporting) >= 2 and core:
        return CompanyState(current.ticker, ELIGIBLE, as_of, current.thesis_id,
                            None, dict(evidence)), "gates passed with two independent families"
    if len(supporting) >= 2 and core:
        return CompanyState(current.ticker, BUILDING, as_of, current.thesis_id,
                            None, dict(evidence)), \
            f"two families support but gates fail: {', '.join(gates.failures) or 'inputs unavailable'}"
    if supporting:
        return CompanyState(current.ticker, WATCH, as_of, current.thesis_id,
                            None, dict(evidence)), f"single family: {supporting[0]}"
    return CompanyState(current.ticker, current.state or UNSEEN, current.since,
                        current.thesis_id, None, dict(evidence)), "no supporting evidence"


def transition_record(
    prior: CompanyState, new: CompanyState, *, as_of: str, reason: str,
    input_hash: str, code_commit: str,
) -> dict[str, Any]:
    added = sorted(k for k, v in new.evidence.items() if v and not prior.evidence.get(k))
    removed = sorted(k for k, v in prior.evidence.items() if v and not new.evidence.get(k))
    return {
        "ticker": new.ticker,
        "as_of_date": as_of,
        "prior_state": prior.state,
        "new_state": new.state,
        "transition_reason": reason,
        "evidence_added": added,
        "evidence_removed": removed,
        "policy_version": POLICY,
        "input_hash": input_hash,
        "code_commit": code_commit,
    }


# Evidence an opening decision has to cite. validate() requires a thesis, a
# belief_gap and a market_expectation, and all three are written from these —
# so if one is unavailable the decision cannot be stated, only asserted.
# Absence used to be silent: passed was `not failures`, a missing input raised
# no failure, and two thirds of one day's INITIATEs said buy while their own
# thesis read "insufficient converging evidence".
#
# Ceilings are deliberately not here. net_debt_to_ebitda is usually absent
# because the company has no debt; requiring it would exclude debt-free
# companies for being debt-free.
REQUIRED_FOR_OPENING = frozenset(
    {"fundamental_inflection", "revision_breadth_30d", "peer_valuation_percentile"}
)

# Seat budget, and therefore book capacity: `book.MAX_CONCURRENT` is
# held_review + weakening_review, and `TARGET_WEIGHT` is 1/MAX_CONCURRENT.
# Raising the review seats is the only way to hold more names without holding
# positions nobody re-decides — the constraint this budget exists to express.
#
# 2026-08-09 (owner decision): 5 -> 15 held. The end-to-end starter replay put
# 45 admissible candidates against 7 slots and recorded `book full at 7`
# twenty-one times over nine sessions; capacity, not the committee, had become
# the selector.
#
# `new_eligible` 2 -> 5 in the same change, and NOT as a separate nicety. Spare
# seats are reallocated to discovery below, so with a near-empty book discovery
# was running at 7-8 a day on borrowed seats. Filling the book to 17 takes those
# seats back and would have collapsed discovery to the literal 2 — raising the
# review seats alone makes the "only 18% of the eligible pool was ever seen"
# problem WORSE, not better.
#
# Cost is the honest trade: 10 committee calls a run becomes 23, ~6 minutes
# each, so the 06:00 ET session runs ~2.3h instead of ~1h — still finishing
# before the 09:30 bell. (`scheduler.py` still says this lane runs at 19:00;
# `com.mypeice.long-horizon-lane` has been 06:00 weekdays since at least the
# 2026-08-07 run, and that comment is what is stale.)
SEATS = {"held_review": 15, "weakening_review": 2, "new_eligible": 5, "red_team": 1}
MAX_NEW_ELIGIBLE_PER_DAY = 3


def priority_score(
    *,
    l1: dict[str, Feature],
    l2: dict[str, Feature],
    l3: dict[str, Feature],
    l4: dict[str, Feature],
    evidence: dict[str, bool],
) -> float:
    """Review order, not an alpha score — and the distinction is load-bearing.

    Gates have already decided admissibility. This only answers "of the names
    that qualify, which does a scarce committee seat learn most from", so it
    deliberately rewards breadth and independence of evidence over the size of
    any single number. A company supported by two families at moderate strength
    is a better use of a seat than one carried by a single extreme reading,
    which is more often a data artefact than a thesis.

    Components are equally weighted because nothing has been measured yet.
    Fitting weights against forward returns before any exist is exactly the
    long-horizon overfitting the spec forbids.
    """
    def _v(bundle: dict[str, Feature], name: str) -> float | None:
        feature = bundle.get(name)
        return feature.value if feature else None

    breadth = sum(1 for ok in evidence.values() if ok) / max(len(evidence), 1)

    # magnitudes are squashed so one enormous reading cannot dominate
    def _squash(value: float | None, scale: float) -> float:
        if value is None:
            return 0.0
        return max(-1.0, min(1.0, value / scale))

    inflection = max(
        _squash(_v(l1, "revenue_growth_acceleration"), 0.20),
        _squash(_v(l1, "operating_margin_delta"), 0.05),
        _squash(_v(l1, "fcf_margin_delta"), 0.05),
    )
    persistence = _squash(_v(l2, "revision_breadth_30d"), 0.60)
    # cheap is a tiebreak, never a reason: a low multiple with no inflection is
    # a value trap, and the gates already rejected the extreme end
    peg = _v(l4, "peg")
    valuation = 0.0 if peg is None else max(0.0, min(1.0, (2.5 - peg) / 2.0))
    fragility_penalty = 0.5 if _v(l3, "ttm_fcf_positive") == 0.0 else 0.0
    # newer evidence is worth more; a nine-month-old filing is not news
    freshness = 1.0 if (l1.get("revenue_growth_acceleration") or Feature(None)).available_at else 0.0

    return round(
        breadth + inflection + persistence + valuation + freshness - fragility_penalty, 6
    )


def allocate_seats(
    states: list[CompanyState],
    *,
    priorities: dict[str, float] | None = None,
) -> dict[str, list[str]]:
    """Attention goes to positions already owned, not to today's fresh names.

    The event lane spends 6 of 10 seats discovering. Here that is inverted:
    over two quarters the work is deciding whether a thesis still holds, so
    holdings and weakening holdings take 7 of 10, and the last seat argues
    against the strongest thesis rather than for another new one.
    """
    by_state: dict[str, list[str]] = {}
    for company in states:
        by_state.setdefault(company.state, []).append(company.ticker)
    # Highest priority first, ticker as a deterministic tiebreak. Without a
    # score this sorted alphabetically, which at 9 names looked like an
    # ordering and at 2,344 handed both committee seats to 'A' and 'AAON'.
    scores = priorities or {}
    for tickers in by_state.values():
        tickers.sort(key=lambda t: (-scores.get(t, 0.0), t))

    eligible = by_state.get(ELIGIBLE, [])
    out = {
        "held_review": by_state.get(HELD, [])[: SEATS["held_review"]],
        "weakening_review": by_state.get(WEAKENING, [])[: SEATS["weakening_review"]],
        "new_eligible": eligible[: SEATS["new_eligible"]],
    }
    spare = sum(SEATS[k] - len(out[k]) for k in out)

    # Spare seats used to be clamped by MAX_NEW_ELIGIBLE_PER_DAY, which is a
    # cap on opening positions — applying it here capped how many names could
    # be *read* instead. With an empty book that left seven seats unusable and
    # the lane reviewed three of 420 candidates a day. Reviewing is not
    # initiating; the opening budget is enforced where openings happen.
    #
    # Candidates that cleared every gate come before ones that did not.
    extra = eligible[SEATS["new_eligible"] : SEATS["new_eligible"] + spare]
    out["new_eligible"] = out["new_eligible"] + extra
    spare -= len(extra)
    out["building_backfill"] = by_state.get(BUILDING, [])[:spare]
    out["red_team"] = (out["held_review"] or out["new_eligible"] or [None])[:1]
    return out
