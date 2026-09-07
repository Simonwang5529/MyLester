"""Committee decision source for the long-horizon lane.

The vendored TradingAgents schema returns Rating, Investment Thesis, Price
Target and Time Horizon. It does not return invalidation conditions, a belief
gap or a next information date, and adding them means forking a package pinned
to a commit — the same wall the event lane hit with `falsifier`.

So the division is explicit rather than pretended: the committee supplies
judgement and narrative, and the deterministic layer supplies the structured
commitments. Mechanically derived kill conditions are unambiguous and
pre-registered, which is what an invalidation condition has to be; prose that
gestures at risk is not.

The committee cannot fetch our point-in-time fundamentals, so they are injected
through the instrument context every agent reads — data into a context slot,
not instructions smuggled into one. They used to ride the memory slot instead,
which only the Portfolio Manager reads, so the analysts whose reports the whole
debate argues over never saw a line of the as-filed evidence.

A decision that fails `validate()` is returned with its problems attached and
`admissible=False`. Nothing here silently downgrades an invalid decision into a
weaker action to make it pass.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

from .decision import (
    ADD,
    EXIT_INVALIDATED,
    HOLD,
    INITIATE,
    REJECT,
    TRIM_THESIS,
    WATCH,
    LongHorizonDecision,
    mechanical_decision,
    validate,
)
from .features import Feature

# Committee rating -> what it means for a book we may or may not already hold.
# Overweight is an allocation word, not an entry signal, so it only adds to an
# existing position and never opens one.
_RATING_HELD = {
    "buy": ADD, "overweight": ADD, "hold": HOLD,
    "underweight": TRIM_THESIS, "sell": EXIT_INVALIDATED,
}
# `overweight` opens. It used to map to WATCH on the premise that Overweight is
# an allocation word rather than an entry signal — defensible in the abstract,
# and false for this committee. Over 2026-07-28..08-07 it seated 68 candidates,
# every one of them ELIGIBLE with gates passed, and issued ZERO initiations:
# 61 of the 90 recorded transcripts rate Overweight, and 40 of those 61 spell
# out the deployment in prose ("initiate", "establish", "initial tranche",
# "build exposure"). The mapping was not filtering weak conviction, it was
# discarding the only word the committee actually uses to say buy — while the
# SAME word on a held name mapped to ADD, which is why 15 ADDs and 0 INITIATEs
# came out of the same nine days.
#
# The safety layer is untouched: `map_action` below still refuses an INITIATE
# whose gates failed or whose state is not ELIGIBLE, and `validate()` still
# requires invalidation conditions and a next information date. What changes is
# only who decides *whether there is a position at all* — the committee, in the
# vocabulary it actually writes (owner decision 2026-08-09).
_RATING_NEW = {
    "buy": INITIATE, "overweight": INITIATE, "hold": WATCH,
    "underweight": REJECT, "sell": REJECT,
}


@dataclass
class CommitteeOutcome:
    decision: LongHorizonDecision
    admissible: bool
    problems: list[str] = field(default_factory=list)
    committee_raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision.to_dict(),
            "admissible": self.admissible,
            "problems": self.problems,
            "committee_raw": self.committee_raw,
        }


def evidence_context(
    ticker: str,
    l1: dict[str, Feature],
    l2: dict[str, Feature],
    l3: dict[str, Feature],
    l4: dict[str, Feature],
    fragility: dict[str, Any],
    *,
    peer_percentile: float | None = None,
    gate_failures: list[str] | None = None,
    state: str = "",
    next_information_date: str | None = None,
    recent_decisions: list[dict[str, Any]] | None = None,
    is_held: bool | None = None,
) -> str:
    """Point-in-time evidence, rendered for the committee's context slot.

    Only computed features appear. A missing feature is stated as missing
    rather than omitted, because a committee that cannot tell "no dilution"
    from "dilution unknown" will treat both as reassurance.

    The keyword block exists because the context asked the committee to judge
    "whether the price already reflects it" while withholding the peer
    percentile that measures exactly that — the same class of hole as the
    swing evidence card (caught 2026-07-31). Gates, state and the next
    information date were likewise computed and never shown.
    """
    # The vendored committee's own templates reason in swing terms — collars,
    # put spreads, ATR stops, benchmark weights. 19 of 36 reviewed long-horizon
    # decisions shipped a plan this lane cannot execute: options overlays on an
    # equity-only paper book, trims of positions that do not exist, 1.25-ATR
    # stops on 6-12 month theses (52-decision review, 2026-08-07). The contract
    # is stated up front, in the one channel every agent reads.
    lines = [
        "LANE CONTRACT — binding on every recommendation below:",
        "- This is a LONG-ONLY, CASH-EQUITY paper book. Options, collars, "
        "spreads, hedges and short positions DO NOT EXIST here; any plan "
        "using them is unexecutable and will be discarded.",
    ]
    if is_held is not None:
        lines.append(
            "- Position status: this book currently HOLDS this name."
            if is_held
            else "- Position status: this book does NOT hold this name — do not "
                 "trim, exit, hedge or size an imagined position; opening (or "
                 "declining to open) is the only decision available."
        )
    lines += [
        "- Horizon: this lane holds theses for roughly 6 months (review-driven, "
        "3-18 month band). State time_horizon in months inside that band.",
        "- Exits are governed by the registered invalidation conditions on "
        "fundamentals, not by price stops; do not anchor exits to intraday or "
        "ATR levels.",
        "",
        f"Point-in-time fundamental evidence for {ticker} (as filed, no restatements):",
    ]
    for label, bundle in (("Inflection", l1), ("Estimates", l2), ("Quality", l3),
                          ("Valuation", l4)):
        present, missing = [], []
        for name, feature in bundle.items():
            if feature.value is None:
                missing.append(name)
            else:
                present.append(f"{name}={feature.value:.4g}")
        if present:
            lines.append(f"- {label}: {', '.join(present)}")
        if missing:
            lines.append(f"- {label} unavailable: {', '.join(sorted(missing))}")
    lines.append(
        # A level with no flags behind it and its distinguishing inputs missing
        # is a default, and presenting it as "MEDIUM" hands the reader an
        # assessment nobody made. Say what was checked instead.
        (
            f"- Fragility: {fragility.get('level')} "
            f"({'; '.join(fragility.get('reasons'))})"
            if fragility.get("reasons")
            else "- Fragility: not assessed — leverage, dilution and cash flow show no flags"
        )
        + (
            f"; inputs with no source: {', '.join(fragility.get('unavailable_inputs'))}"
            if fragility.get("unavailable_inputs") else ""
        )
    )
    lines.append(
        f"- Peer-relative valuation: forward P/E at the {peer_percentile:.0%} "
        "percentile of the same-day cohort"
        if peer_percentile is not None
        else "- Peer-relative valuation: unavailable (cohort too small to rank)"
    )
    if gate_failures:
        lines.append(f"- Gates failed ({state or 'state unknown'}): {', '.join(gate_failures)}")
    elif state:
        lines.append(f"- Gates: passed; company state {state}")
    lines.append(
        f"- Next scheduled information: {next_information_date}"
        if next_information_date
        else "- Next scheduled information: unknown (outside the calendar horizon)"
    )
    # What this committee already said about this name. Without it CPRI was
    # trimmed five sessions running on byte-identical evidence, and Z was ADDed
    # three sessions after the same committee REJECTed it, with nobody aware of
    # either (52-decision review, 2026-08-07). The book has a mechanical guard;
    # this is the half that lets the committee stop repeating itself.
    if recent_decisions:
        lines.append("Your own recent decisions on this name (newest first):")
        for row in recent_decisions[:3]:
            lines.append(
                f"- {row.get('as_of_date')}: {row.get('action')}"
                + (f" — {str(row.get('thesis'))[:140]}" if row.get("thesis") else "")
            )
        lines.append(
            "Repeating the same action requires NEW evidence since that date; "
            "name it, or decide HOLD."
        )
    lines.append(
        "Judge whether the business is changing and whether the price already "
        "reflects it. State your reasoning; the structured commitments are "
        "recorded separately. If two supplied numbers conflict (e.g. a derived "
        "figure against a point-in-time field), you must pick one, name it, "
        "and say why, BEFORE using either — citing a contradiction and "
        "proceeding anyway is a failed analysis."
    )
    return "\n".join(lines)


def map_action(rating: str, *, is_held: bool, gates_passed: bool, state: str) -> str:
    """Committee judgement, constrained by what the lane is allowed to do.

    A Buy cannot open a position whose gates failed: the gates encode
    survivability and accounting checks the committee never ran.
    """
    key = str(rating or "").strip().lower()
    if is_held:
        action = _RATING_HELD.get(key, HOLD)
        if action == HOLD and state == "WEAKENING":
            return TRIM_THESIS
        return action
    action = _RATING_NEW.get(key, WATCH)
    if action == INITIATE and not (gates_passed and state == "ELIGIBLE"):
        return WATCH
    return action


def parse_horizon_days(text: str) -> int | None:
    """Committee horizons are free text: '3-6 months', '4-8 weeks',
    'Through Q2 earnings'. Take the upper bound when there is a range, and
    return None rather than guessing when there is no number at all."""
    import re

    lowered = str(text or "").lower()
    # Four-digit years are not durations. "6-9 months, i.e. through fiscal
    # 2026" parsed as max(6, 9, 2026) = 2026 months = 42,546 days, a 116-year
    # holding period on a two-quarter book — and `validate` only tests the
    # field for truthiness, so it went straight onto the ledger. Three rows on
    # file carry it.
    numbers = [int(n) for n in re.findall(r"\d+", lowered) if not 1900 <= int(n) <= 2100]
    if not numbers:
        return None
    upper = max(numbers)
    if "week" in lowered:
        days = upper * 5
    elif "month" in lowered:
        days = upper * 21
    elif "day" in lowered:
        days = upper
    elif "year" in lowered:
        days = upper * 252
    else:
        return None
    # A stated horizon outside the lane's band is a lane mismatch, not a
    # commitment this book can honour: "4-8 weeks" is a swing plan, "10 years"
    # is buy-and-hold. None lets the thesis-shaped default (126d) take over
    # rather than stamping the ledger with a period nothing will review.
    return days if 63 <= days <= 378 else None


def print_not_in_fundamentals(
    ticker: str,
    as_of: str,
    fundamentals_asof: str | None,
    cache_dir: Path,
) -> str | None:
    """Why an opening may not proceed on these fundamentals, or None.

    A PIT freshness constraint, not an alpha policy: the only question is
    whether the numbers a thesis rests on predate the last print the market
    has already traded.

    Windowless (owner decision 2026-08-08). The previous version only looked
    at reports within three CALENDAR days of `as_of`, so it went quiet while
    the gap was still a full quarter — DBX printed 2026-08-06 against
    fundamentals as of 2026-05-08, FIVN against 2026-04-30, and neither lag
    closes until the next 10-Q files. The condition that matters is the one
    the intraday poller already applies to queued openings
    (`long_horizon_zone_poll`): latest reported date newer than the
    fundamentals date, however long ago it was.

    Missing coverage fails closed. No earnings cache means the question cannot
    be answered at all, and an opening is exactly the action that must not
    proceed on an unanswerable freshness question. Holdings are unaffected —
    the caller applies this to INITIATE/ADD only, so a name already owned can
    still be held, trimmed or exited on whatever evidence exists.

    Z is the case that started this: ADDed 2026-08-05, the very evening its Q2
    landed, on Q1 numbers filed 62 sessions earlier, with the print hitting the
    two metrics the thesis rested on (52-decision review, 2026-08-07).
    """
    try:
        payload = json.loads(
            (cache_dir / f"earnings_{ticker}.json").read_text(encoding="utf-8")
        )
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return (
            f"no earnings coverage for {ticker}: cannot show the fundamentals "
            f"behind an opening are current"
        )
    reported = [
        str(r.get("reportedDate")) for r in (payload.get("quarterlyEarnings") or [])
        if r.get("reportedDate") and str(r.get("reportedDate")) <= as_of
    ]
    latest = max(reported, default=None)
    if not latest:
        return (
            f"no reported earnings date at or before {as_of} for {ticker}: "
            f"cannot show the fundamentals behind an opening are current"
        )
    if fundamentals_asof and str(fundamentals_asof)[:10] >= latest:
        return None
    return (
        f"earnings printed {latest} but fundamentals are as of "
        f"{fundamentals_asof or 'unknown'}; openings deferred until the print "
        f"is reflected"
    )


def committee_decision(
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
    committee_fn: Callable[[str, str, str], dict[str, Any]],
    earnings_cache_dir: Path | None = None,
    recent_decisions: list[dict[str, Any]] | None = None,
) -> CommitteeOutcome:
    """Run the committee and fold its judgement into a structured decision.

    `committee_fn(ticker, as_of, context)` returns the parsed committee fields
    (rating / thesis / time_horizon), so the caller owns the model plumbing and
    this stays testable without a network call.
    """
    baseline = mechanical_decision(
        ticker=ticker, as_of=as_of, state=state, gates_passed=gates_passed,
        gate_failures=gate_failures, l1=l1, l2=l2, l3=l3, l4=l4, fragility=fragility,
        peer_percentile=peer_percentile, next_information_date=next_information_date,
        is_held=is_held,
    )

    # A print the fundamentals postdate means every L1/L3 number in the context
    # is already superseded — the committee would argue confidently over a
    # quarter the market has finished trading.
    #
    # Scope is openings, not the name. For a candidate the lane does not own,
    # the only action worth a seat is INITIATE, so it defers before the model
    # spends one. For a holding, the committee still runs: HOLD, TRIM and EXIT
    # are decisions about capital already at risk, and refusing to let a seat
    # reach them because the fundamentals are stale traps the position in
    # exactly the situation where leaving may be the right answer. What a
    # holding cannot do on stale fundamentals is ADD, and that is blocked
    # below, after the verdict, so the rest of the verdict survives.
    openings_blocked = None
    if earnings_cache_dir is not None:
        openings_blocked = print_not_in_fundamentals(
            ticker, as_of, baseline.fundamentals_asof, earnings_cache_dir
        )
        if openings_blocked and not is_held:
            safe = LongHorizonDecision(
                ticker=ticker, as_of_date=as_of, action=WATCH,
                source="committee_deferred", dissent="; ".join(gate_failures),
            )
            return CommitteeOutcome(safe, admissible=False, problems=[openings_blocked])

    context = evidence_context(
        ticker, l1, l2, l3, l4, fragility,
        peer_percentile=peer_percentile, gate_failures=gate_failures,
        state=state, next_information_date=next_information_date,
        recent_decisions=recent_decisions, is_held=is_held,
    )
    try:
        raw = committee_fn(ticker, as_of, context) or {}
    except Exception as exc:  # a committee failure must not open a position
        problems = [f"committee call failed: {exc}"]
        safe = LongHorizonDecision(
            ticker=ticker, as_of_date=as_of, action=HOLD if is_held else WATCH,
            source="committee_failed", dissent="; ".join(gate_failures),
        )
        return CommitteeOutcome(safe, admissible=False, problems=problems)

    # An unreadable committee is a failed committee. Without a rating,
    # map_action falls to its safe default and the thesis falls back to the
    # mechanical sentence, so the row reads as an ordinary WATCH — a verdict
    # nobody reached. That is how a day of long-horizon seats came back
    # manufactured after the lane inherited the swing committee's schema.
    if not str(raw.get("rating") or "").strip():
        safe = LongHorizonDecision(
            ticker=ticker, as_of_date=as_of, action=HOLD if is_held else WATCH,
            source="committee_failed", dissent="; ".join(gate_failures),
        )
        return CommitteeOutcome(safe, admissible=False, committee_raw=raw, problems=[
            "committee returned no rating: "
            f"missing {list(raw.get('structured_fields_missing') or ['rating'])}",
        ])

    action = map_action(str(raw.get("rating") or ""), is_held=is_held,
                        gates_passed=gates_passed, state=state)
    # The held-name half of the openings block above. An ADD is new capital
    # priced off a quarter the market has already traded; HOLD is the honest
    # substitute, and it leaves every reducing action the committee might have
    # reached untouched.
    deferred_problems: list[str] = []
    if openings_blocked and action in (INITIATE, ADD):
        deferred_problems.append(openings_blocked)
        action = HOLD if is_held else WATCH
    horizon = parse_horizon_days(str(raw.get("time_horizon") or ""))

    decision = LongHorizonDecision(
        ticker=ticker,
        as_of_date=as_of,
        action=action,
        # the committee's own horizon when it stated one, else the thesis-shaped
        # default; a stated horizon is a commitment and outranks our guess
        expected_horizon_days=(horizon or baseline.expected_horizon_days)
        if action in (INITIATE, ADD) else None,
        thesis=str(raw.get("thesis") or baseline.thesis),
        primary_driver=baseline.primary_driver,
        market_expectation=baseline.market_expectation,
        belief_gap=baseline.belief_gap,
        valuation_state=baseline.valuation_state,
        thesis_fragility=str(fragility.get("level") or "MEDIUM"),
        # kill conditions stay mechanical: an invalidation condition has to be
        # unambiguous and pre-registered, which committee prose is not.
        #
        # Carried whatever the action is, for the reason `mechanical_decision`
        # already records against its own copy of this line — and now for a
        # second one. A holding's verdict is normally HOLD or TRIM, and the
        # position adopts its kill conditions from the decision of record, so
        # gating them on opening actions left every reviewed holding with an
        # empty list and nothing for the nightly check to evaluate. Verified
        # 2026-08-05: MU's row was an ADD and adopted two conditions; CPRI and
        # Z were HOLD and TRIM_THESIS and adopted none.
        fundamentals_asof=baseline.fundamentals_asof,
        invalidation_conditions=baseline.invalidation_conditions,
        next_information_date=next_information_date if action in (INITIATE, ADD) else None,
        review_trigger=baseline.review_trigger,
        confidence=None,
        evidence_ids=baseline.evidence_ids,
        dissent="; ".join(gate_failures),
        red_team_summary=str(raw.get("red_team_summary") or ""),
        source="committee",
    )
    # A downgraded ADD is still an admissible decision — HOLD on a holding is a
    # real verdict — so the reason rides in `problems` for the ledger without
    # flipping admissibility, which would discard the whole row.
    problems = validate(decision) + deferred_problems
    return CommitteeOutcome(decision, admissible=not validate(decision),
                            problems=problems, committee_raw=raw)


def tradingagents_committee_fn(lane_config: Any) -> Callable[[str, str, str], dict[str, Any]]:
    """Bind the existing v3 adapter as a committee function.

    Reuses the event lane's adapter and its field parser rather than adding a
    second integration; only the context injected differs.
    """
    from v3.agents.investment.v3_tradingagents.adapter import (
        parse_committee_fields,
        tradingagents_decision_source,
    )

    # MYPEICE_V3_COMMITTEE is a single global switch, so flipping it for the
    # swing lane silently re-pointed this one too: a months-horizon thesis was
    # decided by agents that reason in 3-5 day entries and stop prices, and
    # whose output this lane's parser cannot read at all. The horizon is a
    # property of the lane, not of an environment variable.
    if getattr(lane_config, "committee", None) != "native":
        lane_config = replace(lane_config, committee="native")

    def run(ticker: str, as_of: str, context: str) -> dict[str, Any]:
        # The evidence goes to every agent, not to the memory slot. It used to
        # be smuggled in by swapping the adapter's memory-log class, which put
        # the whole point-in-time bundle behind the header "Lessons from prior
        # decisions and outcomes" — read by the Portfolio Manager and nobody
        # else, so the analysts whose reports the debate argues over never saw
        # a line of it (audited 2026-07-31). `evidence_context` is a plain
        # argument, so nothing mutates module state mid-run either.
        result = tradingagents_decision_source(
            ticker, as_of, lane_config, evidence_context=context
        )
        fields = parse_committee_fields(result.final_state)
        return {
            "rating": fields.get("rating"),
            "thesis": fields.get("thesis"),
            "time_horizon": fields.get("time_horizon"),
            "price_target": fields.get("price_target"),
            "structured_fields_missing": fields.get("structured_fields_missing"),
            # The risk judge's ruling on the three-way risk debate — the case
            # against the rating, weighed. `committee_decision` has always read
            # a `red_team_summary` key; nothing ever produced one, so the field
            # was empty on all 27 decisions of record while the debate itself
            # sat in the transcript. The full aggressive/conservative/neutral
            # exchange stays in `final_state.risk_debate_state`.
            "red_team_summary": str(
                (result.final_state.get("risk_debate_state") or {}).get("judge_decision") or ""
            ),
            # The reasoning that produced the rating. Parsing five fields out
            # of it and dropping the rest left every long-horizon verdict
            # unauditable — a decision without its chain is an assertion.
            "final_state": result.final_state,
        }

    return run
