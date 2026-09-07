"""SwingSafetyGate: the one deterministic addition to the committee (§8.8).

It does not judge trade quality — the committee owns that. It checks that what
the committee approved is complete, PIT-safe, geometrically sane and inside the
account's hard limits, and returns PASS or BLOCK(reasons). BLOCK never rewrites
the PM's text; the ledger records both layers honestly
(``decision=APPROVE, gate=BLOCK(...)``).

Position-limit checking (check 8) needs the live account, which the graph does
not carry; the lane executor passes ``open_positions_count`` when it calls
``evaluate`` directly. Inside the graph that check is reported as skipped.
"""

from __future__ import annotations

import re
from typing import Any

PASS = "PASS"
BLOCK = "BLOCK"

ENTER_ACTIONS = {"ENTER_NOW", "ENTER_ON_PULLBACK", "ENTER_ON_BREAKOUT"}

DEFAULT_SWING_LIMITS = {
    "single_name_cap_pct": 0.20,
    "hard_stop_pct": 0.15,
    "max_risk_per_trade_pct": 0.03,   # 20% x 15% — the user-approved account risk
    "position_size_map": {"SMALL": 0.07, "MEDIUM": 0.13, "LARGE": 0.20},
    "max_event_age_trading_days": 3,
    "max_positions": 8,
    # How far below (or above) the close a committed zone may sit and still be
    # something price can reach. The wait is capped near three sessions by the
    # event-age gate and three-session movement scales as roughly sqrt(3) ATR,
    # so an edge beyond 2 ATR is outside this lane's own reach. Calibration
    # knob, not a constant.
    "max_entry_zone_atr": 2.0,
    # How far below the entry zone the thesis-invalidation line must sit. The
    # watcher enforces it as a full exit, so a line inside — or at the edge of —
    # the band the fill comes from is a stop placed inside its own entry (MSFT
    # 2026-08-05: invalidation 487.6 == entry_low 487.6, filled 488.99, exited
    # on a 70-second wick to 485.68 that was fully retraced by 14:09).
    #
    # Sized so the rule is satisfiable, which is the constraint that sets it.
    # The watcher only enforces an invalidation ABOVE the hard stop — below it
    # the stop fires first and the line is dead code — so the buffer has to
    # leave a window between the stop and entry_low. At 0.5 ATR all three
    # historical rows carrying an invalidation (MSFT, HII, INDV) had an empty
    # window: the rule would have blocked every plan that named a line, which
    # is a kill switch, not a check. 0.25 clears the MSFT wick (0.107 ATR below
    # entry_low) with margin and leaves each of the three a usable window.
    # Calibration knob, not a constant.
    "min_invalidation_buffer_atr": 0.25,
}

#: PEAD redesign 2026-08-22 (spec §3). The disaster stop the desk computes at
#: fill time is min(2.5 x ATR14, 15% of the fill); the holding window defaults
#: to 20 sessions, extends to 60 only with a stated reason, and is clamped so
#: the hold never spans the next scheduled report. A window under 5 sessions
#: is not a drift trade at all.
DISASTER_STOP_ATR_MULT = 2.5
MAX_DRIFT_HOLDING_DAYS = 60
MIN_DRIFT_HOLDING_DAYS = 5


def _num(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out


def entry_zone_problems(
    *,
    action: str,
    entry_low: float,
    entry_high: float,
    close: float | None,
    atr_14: float | None,
    max_entry_zone_atr: float = DEFAULT_SWING_LIMITS["max_entry_zone_atr"],
) -> list[str] | None:
    """Can price reach this zone, and does a pullback actually point down?

    `None` means the inputs to answer are missing — the caller reports that as
    skipped rather than as a pass.

    Shared with the intraday zone watcher on purpose. The zones that book real
    fills arrive on rows whose `action` is `WATCH`, which `evaluate` waves
    through as `non_entry_action` (except live-tape ad-hoc runs, where it runs
    the WATCH self-consistency subset), so a check living only in the gate
    would never see the population that actually spends money.
    """
    if atr_14 is None or atr_14 <= 0 or close is None:
        return None
    problems: list[str] = []

    # A pullback that waits for a rise is a chase. `evaluate` skips its
    # no-chase check for these on the premise that price falls INTO the zone;
    # this is what makes that premise true instead of assumed.
    if action == "ENTER_ON_PULLBACK" and entry_low > close:
        problems.append(f"pullback_zone_above_price: entry_low {entry_low} > last {close}")

    gap = (
        0.0 if entry_low <= close <= entry_high
        else min(abs(close - entry_low), abs(close - entry_high))
    )
    limit = float(max_entry_zone_atr) * float(atr_14)
    if gap > limit:
        problems.append(
            f"unreachable_entry_zone: nearest edge {gap:.4f} from last {close} "
            f"> {max_entry_zone_atr} x ATR14 {atr_14:.4f} = {limit:.4f}"
        )
    return problems


def invalidation_problem(
    *,
    invalidation: float | None,
    entry_low: float,
    atr_14: float | None,
    min_buffer_atr: float = DEFAULT_SWING_LIMITS["min_invalidation_buffer_atr"],
) -> str | None:
    """Is the thesis-invalidation line far enough below the entry zone to survive noise?

    `None` means no problem — including when there is no line at all, which is
    allowed: the PM omits it when the invalidation is not a price.
    """
    if invalidation is None or atr_14 is None or atr_14 <= 0:
        return None
    buffer_needed = float(min_buffer_atr) * float(atr_14)
    if entry_low - invalidation >= buffer_needed - 1e-9:
        return None
    return (
        f"invalidation_inside_entry_zone: entry_low {entry_low} - invalidation "
        f"{invalidation} = {entry_low - invalidation:.4f} < {min_buffer_atr} x "
        f"ATR14 {atr_14:.4f} = {buffer_needed:.4f}"
    )


def _next_scheduled_report(ticker: str, as_of: str) -> str | None:
    """The next report date strictly after `as_of`, or None.

    Lazy import on purpose (mirrors the original in-function import): the
    vendored graph must stay importable without the lane installed, and the
    tests stub `next_report_dates` on the estimates module at call time.
    """
    try:
        from v3.agents.investment.long_horizon.estimates import (
            estimated_next_report_dates,
            next_report_dates,
        )
    except ImportError:
        return None
    return next_report_dates(as_of).get(ticker.upper()) or \
        estimated_next_report_dates(as_of, [ticker.upper()]).get(ticker.upper())


def effective_holding_days(
    ticker: str, as_of: str, proposed_days: int
) -> tuple[int, str | None]:
    """The report interceptor inverted into a holding-window calculator (spec §3.1).

    Returns (clamped holding window in trading days, note or None). The clamp
    is min(proposed, 60, trading days to the next scheduled report - 2): the
    hold never spans the next print, with a two-session buffer in front of it.
    A window under 5 sessions returns (0, "drift_window_too_short: ...") — the
    caller records that as a BLOCK: there is no drift to harvest ahead of an
    imminent binary.

    No calendar entry, no session helper, or an unreadable as_of leaves the
    proposal capped at 60 alone — absent is not evidence of an imminent report,
    the same stance `upcoming_report_problem` always took.
    """
    clamped = max(min(int(proposed_days or 0), MAX_DRIFT_HOLDING_DAYS), 0)
    note = None
    upcoming = _next_scheduled_report(ticker, as_of)
    if upcoming:
        try:
            from datetime import date, timedelta

            from v3.agents.investment.shadow_live.market_session_util import (
                _nyse_session_type,
            )

            day = date.fromisoformat(as_of)
        except (ImportError, TypeError, ValueError):
            upcoming = None
        else:
            # Sessions in (as_of, report], the same sessions-not-calendar-days
            # convention as upcoming_report_problem. Bounded: past the 60-day
            # cap the report cannot clamp anything anyway.
            sessions_to_report = 0
            while day.isoformat() < upcoming and \
                    sessions_to_report <= MAX_DRIFT_HOLDING_DAYS + 2:
                day += timedelta(days=1)
                if _nyse_session_type(day) not in {"weekend", "holiday"}:
                    sessions_to_report += 1
            allowed = sessions_to_report - 2
            if allowed < clamped:
                clamped = allowed
                note = (
                    f"clamped_to_next_report: {ticker} reports {upcoming}, "
                    f"{sessions_to_report} trading days out; holding window = {allowed}"
                )
    if clamped < MIN_DRIFT_HOLDING_DAYS:
        return 0, (
            f"drift_window_too_short: {max(clamped, 0)} trading days"
            + (f" before the buffer ahead of {ticker}'s {upcoming} report"
               if upcoming else "")
            + f" < minimum {MIN_DRIFT_HOLDING_DAYS}"
        )
    return clamped, note


def upcoming_report_problem(
    ticker: str, as_of: str, max_holding_days: int, packet_event_type: str
) -> str | None:
    """Would this hold span a scheduled report the packet has not read?

    The lane trades event *reactions*: a report happens, the packet measures it,
    the committee argues about it. Holding *through* the next one is the inverse
    trade — a binary the thesis never mentions, priced by nobody in the debate.
    Nothing checked for it, in either direction.

    Not a blanket earnings blackout, which would delete this lane's whole
    premise: `next_report_dates` returns only dates strictly after `as_of`, so
    the packet's own event — always in the past — can never be what blocks
    here. What is refused is carrying the position into the *next* print.

    Zillow on 2026-08-05 is the long-horizon twin of this: an ADD standing on
    2026Q1 figures while Q2 was released after the close that evening. Same
    root — the machine knew the date and used it for nothing.

    `None` when there is nothing to block or nothing to check with. The
    calendar's horizon is three months and a name outside it is simply absent;
    absent is not a reason to refuse a trade.
    """
    try:
        from v3.agents.investment.shadow_live.market_session_util import _nyse_session_type
    except ImportError:
        return None

    upcoming = _next_scheduled_report(ticker, as_of)
    if not upcoming:
        return None
    # Sessions, not calendar days: a five-day hold opened on a Thursday reaches
    # into the following week, and a calendar-day window would call that four.
    from datetime import date, timedelta

    try:
        horizon = date.fromisoformat(as_of)
    except (TypeError, ValueError):
        return None
    remaining = max(int(max_holding_days), 0)
    while remaining > 0:
        horizon += timedelta(days=1)
        if _nyse_session_type(horizon) not in {"weekend", "holiday"}:
            remaining -= 1
    if upcoming > horizon.isoformat():
        return None
    return (
        f"earnings_inside_holding_period: {ticker} reports {upcoming}, within the "
        f"{max_holding_days}-session hold ending {horizon.isoformat()}; the packet "
        f"prices an {packet_event_type or 'unknown'} event, not that report"
    )


#: Entry shapes that must show a positive catalyst. The PEAD immediate entry
#: is admission-gated on the same line as the old pullback (spec §2).
_CATALYST_GATED_ACTIONS = {"ENTER_ON_PULLBACK", "ENTER_NOW"}

# Family -> signed evidence fields, first non-null wins. `holding_review` is
# deliberately unmapped: it carries no catalyst, and an entry action on one
# falls through to catalyst_direction_unknown below.
_CATALYST_DIRECTION_FIELDS = {
    "earnings_event": ("surprise_pct", "sue"),
    "revision_shock": ("consensus_delta_scaled",),
    "news_shock": ("news_weighted_sentiment",),
}


def catalyst_direction_problem(
    action: str, event_type: str, evidence: dict[str, Any]
) -> str | None:
    """A pullback entry whose catalyst is not positive, or None.

    A pullback plan is a bet that the event's buyers come back for a second
    helping; a negative print has no such buyers, only trapped ones. Every
    zone-era fill this lane ever made (2026-07-29..08-18) splits exactly on
    this line: the one winner (CLS +6.4%) rode a +13.7% beat, and all four
    losers (GDS -61.5% miss, SE -10.3% miss, PBF distribution-day, VKTX
    catalyst all-n/a) entered on negative or absent catalysts, "tape
    confirmation" over the print, and were stopped out T+1. The research node
    flagged each of the four; the PM overrode on the tape.

    Missing direction blocks too: "the catalyst does not exist in the data"
    (WGS, 2026-07-31) is the VKTX shape, not a free pass. Breakout entries are
    untested on this line and stay ungated; ENTER_NOW joined the gated set on
    2026-08-22 — the PEAD lane's whole premise is a positive surprise, so an
    immediate drift entry on a negative or absent print is not this trade.
    """
    if action not in _CATALYST_GATED_ACTIONS:
        return None
    fields = _CATALYST_DIRECTION_FIELDS.get(str(event_type or ""))
    if fields is None:
        return f"catalyst_direction_unknown: unmapped event_type {event_type!r}"
    for field in fields:
        # A scaled delta over a near-zero or sign-crossing base looks most
        # dramatic exactly when it means least (WGS: +0.11 -> -0.064).
        if (
            field == "consensus_delta_scaled"
            and evidence.get("revision_pct_meaningful") is False
        ):
            continue
        value = _num(evidence.get(field))
        if value is not None:
            if value <= 0:
                return f"catalyst_not_positive: {field} {value} <= 0 on {event_type}"
            return None
    return f"catalyst_direction_unknown: no signed evidence field on {event_type}"


def _watch_zone_problems(
    decision: dict[str, Any], today_session: dict[str, Any]
) -> list[str]:
    """Self-consistency of a WATCH zone against today's tape.

    A WATCH is not an entry, so the eight checks do not apply; each check here
    needs only the fields the row actually carries, and a zone missing a number
    is simply not checked on it — the ledger and watcher cannot act on a number
    that is not there.
    """
    entry_low = _num(decision.get("entry_low"))
    entry_high = _num(decision.get("entry_high"))
    stop = _num(decision.get("stop_price"))
    problems: list[str] = []
    if stop is not None and entry_low is not None and stop >= entry_low:
        problems.append(f"stop_not_below_entry: stop {stop} >= entry_low {entry_low}")
    if entry_low is not None and entry_high is not None and entry_low > entry_high:
        problems.append(f"inverted_entry_zone: entry_low {entry_low} > entry_high {entry_high}")
    if stop is not None:
        seen = [
            p
            for p in (_num(today_session.get("low")), _num(today_session.get("last")))
            if p is not None
        ]
        if seen and min(seen) <= stop:
            problems.append(
                f"stop_already_breached: today's low/last {min(seen)} <= stop {stop}"
            )
    return problems


def evaluate(
    decision: dict[str, Any],
    packet: dict[str, Any],
    limits: dict[str, Any] | None = None,
    *,
    open_positions_count: int | None = None,
    eps_basis_conflict: bool = False,
) -> dict[str, Any]:
    """All eight checks from §8.8. Returns {result, reasons, checked, skipped}."""
    cfg = {**DEFAULT_SWING_LIMITS, **(limits or {})}
    reasons: list[str] = []
    skipped: list[str] = []

    ruling = str(decision.get("decision") or "")
    action = str(decision.get("action") or "")

    # An unparseable decision cannot be risk-checked, so it cannot execute.
    if not decision:
        return {
            "result": BLOCK,
            "reasons": ["unparseable_decision: committee output produced no structured payload"],
            "checked": [], "skipped": [],
        }

    # Nothing to execute -> nothing to gate. Exception: a WATCH row when the
    # packet carries today's live tape (`today_session`, live_intraday ad-hoc
    # runs). A WATCH zone is exactly the number a human or the ad-hoc shadow
    # ledger acts on, and the PM can stitch its entry zone and stop from two
    # different analysts' proposals (2026-08-05 PBF: entry 64.10-64.25, stop
    # 63.35, with 62.955 already printed — a stop crossed before the position
    # existed). Without a live tape the real lane's zone watcher re-runs this
    # gate at crossing time, so that path is unchanged.
    if ruling in ("REJECT", "WATCH") or action not in ENTER_ACTIONS:
        today_session = packet.get("today_session") or {}
        if action == "WATCH" and today_session:
            watch_reasons = _watch_zone_problems(decision, today_session)
            return {
                "result": BLOCK if watch_reasons else PASS,
                "reasons": watch_reasons,
                "checked": ["watch_self_consistency"],
                "skipped": [],
            }
        return {"result": PASS, "reasons": [], "checked": ["non_entry_action"], "skipped": []}

    entry_low = _num(decision.get("entry_low"))
    entry_high = _num(decision.get("entry_high"))
    stop_price = _num(decision.get("stop_price"))
    max_holding = decision.get("max_holding_days")
    size_bucket = str(decision.get("position_size") or "")

    # PEAD redesign 2026-08-22 (spec §2/§7): ENTER_NOW is an immediate drift
    # entry — no zone, no target, no committee stop. The zone-era checks stay
    # for the legacy pullback/breakout shapes only.
    immediate = action == "ENTER_NOW"

    # 1. required fields complete
    required = (
        (("max_holding_days", max_holding),)
        if immediate
        else (
            ("entry_low", entry_low), ("entry_high", entry_high),
            ("stop_price", stop_price), ("max_holding_days", max_holding),
        )
    )
    for name, value in required:
        if value is None:
            reasons.append(f"missing_required_field: {name}")
    if size_bucket not in cfg["position_size_map"]:
        reasons.append(f"missing_required_field: position_size (got {size_bucket!r})")
    if reasons:
        return {"result": BLOCK, "reasons": reasons, "checked": ["required_fields"], "skipped": []}

    # 2 + 7. PIT safety and staleness, via the packet's own admissibility rules.
    try:
        from v3.agents.investment.swing.packet import CandidatePacket

        packet_problems = CandidatePacket(**packet).blockers(
            max_event_age_trading_days=int(cfg["max_event_age_trading_days"])
        )
        reasons.extend(packet_problems)
    except Exception as exc:
        reasons.append(f"invalid_packet: {exc}")

    # The decision-day close, not the event-day one. `price.close` is the
    # event bar, up to 3 sessions old; every reachability and chase judgment
    # made against it was a judgment about a tape that no longer existed
    # (52-decision review 2026-08-07: unreachable zones, targets already
    # printed through). Fall back to the event close only for packets built
    # before the field existed.
    price_block = packet.get("price") or {}
    last_price = _num(price_block.get("current_close"))
    if last_price is None:
        last_price = _num(price_block.get("close"))
    atr_14 = _num(price_block.get("atr_14"))
    trader_no_chase = _num(decision.get("no_chase_above"))
    zone_checked = invalidation_checked = target_checked = False

    if not immediate:
        # 3. stop direction (long): stop strictly below the entry zone.
        if stop_price >= entry_low:
            reasons.append(f"stop_not_below_entry: stop {stop_price} >= entry_low {entry_low}")

        # 4. entry/stop geometry.
        if entry_low > entry_high:
            reasons.append(
                f"inverted_entry_zone: entry_low {entry_low} > entry_high {entry_high}"
            )
        if trader_no_chase is not None and trader_no_chase < entry_high:
            reasons.append(
                f"no_chase_below_entry: no_chase_above {trader_no_chase} < entry_high {entry_high}"
            )

    # 5. max risk per trade under the account's fixed-notional sizing. An
    # immediate drift entry has no committee stop; its loss distance is the
    # desk's own mechanical disaster stop, min(2.5 x ATR14, 15%) below the
    # fill. Missing ATR/price degrades to the 15% hard stop — the widest the
    # distance can be, so the check stays conservative.
    size_pct = cfg["position_size_map"][size_bucket]
    if immediate:
        stop_dist = (
            min(DISASTER_STOP_ATR_MULT * atr_14 / last_price, cfg["hard_stop_pct"])
            if atr_14 and last_price else cfg["hard_stop_pct"]
        )
    else:
        stop_dist = (entry_high - stop_price) / entry_high if entry_high else None
    if stop_dist is not None:
        if not immediate and stop_dist > cfg["hard_stop_pct"] + 1e-9:
            reasons.append(
                f"stop_looser_than_hard_stop: distance {stop_dist:.4f} > {cfg['hard_stop_pct']}"
            )
        worst_loss = size_pct * min(stop_dist, cfg["hard_stop_pct"])
        if worst_loss > cfg["max_risk_per_trade_pct"] + 1e-9:
            reasons.append(
                f"max_risk_exceeded: worst loss {worst_loss:.4f} of NAV "
                f"> {cfg['max_risk_per_trade_pct']}"
            )

    if immediate:
        # Checks 3/4/6/9/10/12 are zone-era: they judge levels a drift plan is
        # forbidden from carrying (spec §7). Reflected honestly rather than
        # reported as passed.
        skipped.append(
            "stop_direction/geometry/no_chase/entry_zone_reachable/"
            "invalidation_buffer/target_ahead (immediate drift entry: no zone, "
            "machine disaster stop, no target)"
        )
    else:
        # 6. no-chase: the decision-time price must not already be past the
        #    limit. Strength entries only. A pullback plan is by definition
        #    waiting for price to fall INTO [entry_low, entry_high], and check 4
        #    (no_chase_above >= entry_high) already makes a chase fill
        #    geometrically impossible — blocking it here rejected "wait for
        #    cheaper" on the grounds "it is expensive now". The executor
        #    enforces the zone at fill time (_apply_swing_entry_zone).
        if action == "ENTER_ON_PULLBACK":
            skipped.append("price_past_no_chase (pullback plan; the entry zone is the ceiling)")
        elif trader_no_chase is not None and last_price is not None \
                and last_price > trader_no_chase:
            reasons.append(
                f"price_past_no_chase: last {last_price} > no_chase_above {trader_no_chase}"
            )

        # 12. The reward has to still be ahead. A long whose target is at or
        # below the decision-day close is asking to be paid for a move the
        # market already made — HII's 320.6 target with the tape at 326.45,
        # CLX's target equal to the prior session's high. Stale event bars
        # manufactured these; a current close makes them checkable.
        target_price = _num(decision.get("target_price"))
        target_checked = target_price is not None and last_price is not None
        if target_checked and target_price <= last_price:
            reasons.append(
                f"target_already_printed: target {target_price} <= last {last_price}"
            )

        # 9. The zone has to be reachable, and a pullback has to be a pullback.
        #
        # Nothing above compares the zone to the price. A demand for 25% off
        # passes required fields, geometry, stop direction and max-risk (stop
        # distance is measured from entry_high, so a far-below zone with a
        # tight stop looks conservative); the committee then publishes an
        # APPROVE and the executor blocks it every run until the event ages out.
        zone_problems = entry_zone_problems(
            action=action, entry_low=entry_low, entry_high=entry_high,
            close=last_price, atr_14=atr_14,
            max_entry_zone_atr=cfg["max_entry_zone_atr"],
        )
        zone_checked = zone_problems is not None
        if zone_checked:
            reasons.extend(zone_problems)
        else:
            skipped.append("entry_zone_reachable (no atr_14/close; packet blockers own this)")

        # 10. The invalidation line must not sit inside the zone it exits from.
        #
        # Check 3 puts the hard stop below the entry. Nothing did the same for
        # `invalidation_price`, which the 60-second watcher enforced as the
        # higher of the two exit lines. Legacy rows only: the field is retired
        # for new decisions (spec §3.2).
        invalidation_reason = invalidation_problem(
            invalidation=_num(decision.get("invalidation_price")),
            entry_low=entry_low, atr_14=atr_14,
            min_buffer_atr=cfg["min_invalidation_buffer_atr"],
        )
        invalidation_checked = (
            atr_14 is not None and atr_14 > 0
            and _num(decision.get("invalidation_price")) is not None
        )
        if invalidation_reason:
            reasons.append(invalidation_reason)
        if not invalidation_checked and _num(decision.get("invalidation_price")) is not None:
            skipped.append("invalidation_buffer (no atr_14)")

    # 11. The next print. For the drift path the old interceptor is inverted
    # into a holding-window calculator (spec §3.1): the hold is clamped to end
    # two sessions ahead of the next scheduled report, and a window under 5
    # sessions blocks. The legacy zone path keeps the interceptor as it was.
    effective_days = None
    if immediate:
        effective_days, holding_note = effective_holding_days(
            str(packet.get("ticker") or ""),
            str(packet.get("as_of_timestamp") or "")[:10],
            int(max_holding or 0),
        )
        if effective_days <= 0:
            reasons.append(holding_note or "drift_window_too_short")
    else:
        report_reason = upcoming_report_problem(
            str(packet.get("ticker") or ""),
            str(packet.get("as_of_timestamp") or "")[:10],
            int(max_holding or 0),
            str(packet.get("event_type") or ""),
        )
        if report_reason:
            reasons.append(report_reason)

    # 13. Entries only on positive catalysts (see the helper's docstring for
    # the zone-era record this rule is validated against).
    catalyst_reason = catalyst_direction_problem(
        action, str(packet.get("event_type") or ""), packet.get("evidence") or {}
    )
    if catalyst_reason:
        # ROST 2026-08-24: the packet's vendor surprise said -19% while the
        # market traded an adjusted beat-and-raise; the committee flagged the
        # basis conflict and the gate blocked on the corrupted field anyway. A
        # flagged conflict makes the SIGN unverified, so only the
        # catalyst_not_positive form is waived — an ABSENT catalyst
        # (catalyst_direction_unknown) stays blocked, and the research judge
        # floor still applies in the graph node below.
        if (
            eps_basis_conflict
            and catalyst_reason.startswith("catalyst_not_positive")
            and str(packet.get("event_type") or "") == "earnings_event"
        ):
            skipped.append(
                "catalyst_direction (waived: EPS_BASIS_CONFLICT flagged by news "
                "analyst — packet surprise sign unverified, not negative)"
            )
        else:
            reasons.append(catalyst_reason)

    # 8. position limit — needs the live account.
    if open_positions_count is None:
        skipped.append("position_limit (no account context in graph; lane executor re-checks)")
    elif open_positions_count >= int(cfg["max_positions"]):
        reasons.append(
            f"position_limit: {open_positions_count} open >= max {cfg['max_positions']}"
        )

    checked = ["required_fields", "pit_safety"]
    if not immediate:
        checked += ["stop_direction", "geometry"]
    checked += ["max_risk_per_trade"]
    if not immediate:
        checked += ["no_chase"]
    checked += ["staleness"]
    if not immediate:
        checked += (["entry_zone_reachable"] if zone_checked else [])
        checked += (["invalidation_buffer"] if invalidation_checked else [])
        checked += (["target_ahead"] if target_checked else [])
    checked += ["holding_window"] if immediate else ["upcoming_earnings"]
    checked += (["catalyst_direction"] if action in _CATALYST_GATED_ACTIONS else [])
    checked += ([] if open_positions_count is None else ["position_limit"])

    result = {
        "result": BLOCK if reasons else PASS,
        "reasons": reasons,
        "checked": checked,
        "skipped": skipped,
    }
    if immediate:
        # The executor writes this onto the position at fill time; the time
        # exit reads it from there.
        result["effective_max_holding_days"] = effective_days
    return result


_JUDGE_STANCE = re.compile(r"\*\*Stance\*\*:\s*(BULLISH|NEUTRAL|BEARISH)")
_JUDGE_SETUP = re.compile(
    r"\*\*Preferred Setup\*\*:\s*"
    r"(ENTER_NOW|ENTER_ON_PULLBACK|ENTER_ON_BREAKOUT|WATCH|NO_TRADE)"
)


def research_judge_conflict(judge_text: str, action: str) -> str | None:
    """An entry the research judge already ruled out, or None.

    The PM sits after the risk debate and may legitimately tighten or reshape a
    plan — but 11 of the 16 live swing decisions reviewed on 2026-08-07 recorded
    a BUY over a judge verdict of NO_TRADE or BEARISH, and not one engaged the
    verdict it overrode. An override that never argues is not an override, it is
    a wiring fault, so the gate enforces the judge's floor: no entry action on a
    name the judge ruled NO_TRADE or BEARISH.

    The judge's output is structured (SwingResearchVerdict) but reaches the
    state as `render_swing_verdict` text, so the stable `**field**:` markers are
    parsed back. Unparseable text constrains nothing — the caller reports that
    as skipped rather than blocking on a formatting change.
    """
    if action not in ENTER_ACTIONS:
        return None
    stance = _JUDGE_STANCE.search(judge_text or "")
    setup = _JUDGE_SETUP.search(judge_text or "")
    if setup and setup.group(1) == "NO_TRADE":
        return f"research_judge_no_trade: entry {action} over judge preferred setup NO_TRADE"
    if stance and stance.group(1) == "BEARISH":
        return f"research_judge_bearish: entry {action} over judge stance BEARISH"
    return None


def create_safety_gate(limits: dict[str, Any] | None = None):
    """Graph node factory. Reads swing_decision + packet, writes safety_gate_result."""

    def safety_gate_node(state) -> dict:
        decision = dict(state.get("swing_decision") or {})
        # SwingDecision (§8.7) carries no no_chase_above; the chase limit is the
        # trader's commitment, so the gate reads it from the trade plan.
        if decision and decision.get("no_chase_above") is None:
            trade_plan = state.get("swing_trade_plan") or {}
            decision["no_chase_above"] = trade_plan.get("no_chase_above")
        result = evaluate(
            decision,
            state.get("packet") or {},
            limits,
            # The exact token the news analyst's prompt mandates; the yes/no
            # table row and the definition in point 6 both contain softer
            # variants of the phrase, so only the uppercase token counts.
            eps_basis_conflict=(
                "EPS_BASIS_CONFLICT: TRUE"
                in str(state.get("news_catalyst_report") or "")
            ),
        )

        # The judge's verdict travels with the graph state, not the packet, so
        # this invariant lives here rather than in evaluate(): a BUY recorded
        # over the judge's own NO_TRADE turns into a BLOCK, and map_swing_outcome
        # then records HOLD with the reason — same fail-closed path every other
        # blocked entry takes.
        judge_text = str((state.get("investment_debate_state") or {}).get("judge_decision") or "")
        conflict = research_judge_conflict(judge_text, str(decision.get("action") or ""))
        if conflict:
            result = dict(result)
            result["result"] = BLOCK
            result["reasons"] = list(result.get("reasons") or []) + [conflict]
            result["checked"] = list(result.get("checked") or []) + ["research_judge_floor"]
        elif not judge_text and str(decision.get("action") or "") in ENTER_ACTIONS:
            result = dict(result)
            result["skipped"] = list(result.get("skipped") or []) + [
                "research_judge_floor (no judge_decision in state)"
            ]
        return {"safety_gate_result": result}

    return safety_gate_node
