"""Render a frozen CandidatePacket dump into the fact sheet every swing agent reads.

One renderer, used by all packet-fed nodes, so every agent argues over the same
numbers in the same layout. Missing values are printed as `n/a` rather than
dropped: an analyst that cannot tell "not extended" from "extension unknown"
will treat both as reassurance.
"""

from __future__ import annotations

from typing import Any


def _fmt(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.4g}"
    return str(value)


def _upcoming(value: Any) -> str:
    """None = no calendar was loaded → house `n/a` (the footer already tells
    the seats n/a means unknown); [] = calendar read, none ahead."""
    if value is None:
        return "n/a"
    return ", ".join(value) if value else "none among watched names"


def _pct(value: Any) -> str:
    """A fraction rendered as an explicit signed percentage.

    Raw fractions on the card get read at face value: RITM's surprise_pct of
    0.2 (= +20%) was dismissed as "a 0.2% rounding error" by every seat
    (52-decision review, 2026-08-07). Units belong to the renderer, not to the
    reader's goodwill.
    """
    if value is None:
        return "n/a"
    try:
        return f"{float(value):+.1%}"
    except (TypeError, ValueError):
        return str(value)


def _signed_atr(value: Any) -> str:
    """ATR distance with the direction spelled out — PBF 08-04: every seat read
    +1.48 (above) as '1.485 ATR below the EMA20' and built the short on it."""
    if value is None:
        return "n/a"
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    side = "above" if v > 0 else "below" if v < 0 else "at"
    return f"{abs(v):.2f} ATR {side}"


def _slate(value: Any) -> str:
    """None = slate not loaded → n/a; [] = this name stood alone today."""
    if value is None:
        return "n/a"
    if not value:
        return "none — this name is today's only candidate"
    return (
        ", ".join(str(v) for v in value)
        + " — a clustered slate usually shares one sector/macro driver; judge "
        "this tape against the slate, not in isolation"
    )


def _earnings_evidence_lines(evidence: dict[str, Any]) -> list[str]:
    return [
        f"- consensus before: {_fmt(evidence.get('consensus_before_event'))}, "
        f"actual: {_fmt(evidence.get('actual_value'))}, "
        f"surprise: {_pct(evidence.get('surprise_pct'))} of consensus",
        f"- guidance before: {_fmt(evidence.get('guidance_before'))}",
        f"- guidance after: {_fmt(evidence.get('guidance_after'))}",
        # materiality label repair, 2026-08-07 review: filing completeness on a
        # 0-1 scale (RITM: 1.0, the maximum, was read as "1 out of 5, low").
        f"- materiality: {_fmt(evidence.get('event_materiality'))} "
        "(filing completeness, 0-1 scale, 1.0 = fully corroborated)",
        f"- SUE (price-scaled earnings surprise): {_fmt(evidence.get('sue'))}, "
        f"|SUE| percentile among today's earnings candidates: "
        f"{_pct(evidence.get('sue_xs_pct'))} — rank on the percentile; raw SUE "
        "is price-scaled and looks near-zero for every stock",
        f"- report timing: {_fmt(evidence.get('earnings_report_time'))}",
    ]


def _revision_evidence_lines(evidence: dict[str, Any]) -> list[str]:
    return [
        f"- analyst revision breadth: {_fmt(evidence.get('analyst_revision_breadth'))}",
        f"- consensus EPS revision: {_fmt(evidence.get('consensus_eps_baseline'))} -> "
        f"{_fmt(evidence.get('consensus_eps_now'))} "
        f"over {_fmt(evidence.get('revision_window_days'))} day(s) "
        f"(scaled delta {_fmt(evidence.get('consensus_delta_scaled'))}, "
        f"velocity {_fmt(evidence.get('revision_velocity'))}/day, "
        f"percentage meaningful: {_fmt(evidence.get('revision_pct_meaningful'))})",
        # Breadth 0.0 reads as "analysts disagree" but can mean "nobody moved";
        # the counts and coverage are what tell the two apart.
        f"- who moved: {_fmt(evidence.get('revision_up_7d'))} up / "
        f"{_fmt(evidence.get('revision_down_7d'))} down in 7d "
        f"out of {_fmt(evidence.get('analyst_count'))} analysts "
        f"(participation {_fmt(evidence.get('revision_participation'))}, "
        "a lower bound when the down count is n/a)",
        # The vendor's 7d down-count has never carried a positive value in
        # this cache; committees read "0 down" as "nobody cut" on names whose
        # consensus was falling (FLNC/IONQ/SHAZ, 208-transcript audit).
        "- a down count of n/a means the vendor did not report it — it does "
        "NOT mean nobody cut; net breadth is unknowable in that case",
    ]


def _news_evidence_lines(evidence: dict[str, Any]) -> list[str]:
    return [
        f"- news flow: weighted articles {_fmt(evidence.get('news_weighted_article_count'))}, "
        f"relevance mass {_fmt(evidence.get('news_relevance_mass'))}, "
        f"unique sources {_fmt(evidence.get('news_unique_sources'))}, "
        f"weighted sentiment {_fmt(evidence.get('news_weighted_sentiment'))} "
        f"(dispersion {_fmt(evidence.get('news_sentiment_dispersion'))}), "
        f"top-source share {_fmt(evidence.get('news_top_source_share'))}",
        # Cluster-count label repair, 2026-08-07 review: the selector's
        # unique_article_clusters — DISTINCT deduped stories, where more
        # clusters = broader real coverage (av_selector gates on a minimum) —
        # but the field name says "duplicate" and committees read 100 as "100
        # rehashes of one story", the exact opposite, on NVDA and MSFT.
        f"- distinct news story clusters: {_fmt(evidence.get('duplicate_cluster_count'))} "
        "(deduped story count; higher = broader coverage, NOT repetition)",
        f"- news staleness: {_fmt(evidence.get('news_staleness'))} "
        "(0-1 max title similarity vs this ticker's trailing headlines; "
        "high = rehash of recent coverage, low = new information)",
    ]


# event_type -> the evidence family that actually produces data for it. A
# family's fields are None for every OTHER event_type by construction (the
# selector never populates SUE for a news_shock, or news-flow stats for an
# earnings print) — confirmed empirically 2026-08-08 across every packet on
# file: zero cross-family fields ever populate. Rendering all three families
# unconditionally stacked ~15 "n/a"s onto a news_shock card, which nine
# separate committee seats then cited as "the catalyst is unverified" —
# reading the family mismatch as missing evidence (52-decision review +
# same-day replay, 2026-08-07/08). GOOGL, JPM, MSFT and NVDA's HOLDs leaned on
# exactly this. Rendering only the relevant block turns an accidental wall of
# nulls into an honest, family-scoped card.
_FAMILY_EVIDENCE = {
    "earnings_event": ("financial-report", _earnings_evidence_lines),
    "revision_shock": ("analyst-revision", _revision_evidence_lines),
    "news_shock": ("news-flow", _news_evidence_lines),
}


def _event_evidence_lines(event_type: str, evidence: dict[str, Any]) -> list[str]:
    family = _FAMILY_EVIDENCE.get(event_type)
    if family is None:
        # An event_type outside the three known families (a holding review, or
        # a family added later): render every block, old behaviour — hiding
        # evidence this renderer wasn't updated for would be the worse failure.
        return [line for _, builder in _FAMILY_EVIDENCE.values()
                for line in builder(evidence)]
    label, builder = family
    other = ", ".join(n for k, (n, _) in _FAMILY_EVIDENCE.items() if k != event_type)
    return [
        f"- fields below are {label} evidence (this is a {event_type} event); "
        f"{other} fields do not apply and are omitted — that omission means "
        "'not applicable to this event type', not 'evidence missing'",
        *builder(evidence),
    ]


def render_packet_for_prompt(packet: dict[str, Any]) -> str:
    price = packet.get("price") or {}
    evidence = packet.get("evidence") or {}
    market = packet.get("market") or {}
    today_session = packet.get("today_session")
    event_type = str(packet.get("event_type") or "")
    lines = [
        f"CANDIDATE PACKET — {packet.get('ticker')} as of {packet.get('as_of_timestamp')}",
        f"Event: {packet.get('event_type')} (id {packet.get('event_id')}), "
        f"occurred {packet.get('event_timestamp')}, "
        f"age {_fmt(packet.get('event_age_trading_days'))} trading day(s), "
        f"setup family {packet.get('setup_family')}",
        "",
        "EVENT EVIDENCE:",
        *_event_evidence_lines(event_type, evidence),
        "",
        "PRICE STRUCTURE (event day):",
        # The line the whole plan must anchor to. Everything below it describes
        # the EVENT-day session, which for an aged event is days old; commit-
        # tees that anchored zones and targets to that bar produced entries the
        # market had left behind (52-decision review 2026-08-07).
        f"- LATEST SETTLED CLOSE {_fmt(price.get('current_close'))} "
        f"as of {price.get('current_bar_date') or 'n/a'} — anchor entry zone, "
        "stop and target to THIS price; the event-day bar below is context, "
        "not the current tape",
        f"- prior close {_fmt(price.get('prior_close'))} | open {_fmt(price.get('open'))} | "
        f"high {_fmt(price.get('high'))} | low {_fmt(price.get('low'))} | "
        f"close {_fmt(price.get('close'))} | volume {_fmt(price.get('volume'))}",
        f"- gap {_fmt(price.get('gap_pct'))} | ATR14 {_fmt(price.get('atr_14'))} "
        f"({_fmt(price.get('atr_pct'))} of price) | volume z {_fmt(price.get('volume_zscore'))} | "
        f"dollar volume {_fmt(price.get('dollar_volume'))}",
        f"- close location in range {_fmt(price.get('close_location_value'))} | "
        f"vs event-day VWAP {_fmt(price.get('distance_from_vwap'))} "
        f"(level: {_fmt(price.get('day_vwap'))}) | "
        f"vs EMA20: {_signed_atr(price.get('distance_from_ema20_atr'))} EMA20 | "
        f"vs prior 20d high {_pct(price.get('prior_20d_high_distance'))} "
        f"(level: {_fmt(price.get('prior_20d_high'))})",
        f"- RS vs SPY 1/5/20d: {_fmt(price.get('relative_strength_spy_1d'))} / "
        f"{_fmt(price.get('relative_strength_spy_5d'))} / "
        f"{_fmt(price.get('relative_strength_spy_20d'))}",
        f"- RS vs sector 1/5/20d: {_fmt(price.get('relative_strength_sector_1d'))} / "
        f"{_fmt(price.get('relative_strength_sector_5d'))} / "
        f"{_fmt(price.get('relative_strength_sector_20d'))}",
        f"- structure states: breakout {_fmt(price.get('breakout_state'))}, "
        f"pullback {_fmt(price.get('pullback_state'))}, "
        f"extension {_fmt(price.get('extension_state'))}",
    ]
    if today_session:
        lines += [
            "",
            "TODAY'S SESSION SO FAR (live, ad-hoc only — fetched at run time, "
            "not part of the frozen packet, not reproducible on replay):",
            f"- as of {_fmt(today_session.get('as_of'))}: open {_fmt(today_session.get('open'))} | "
            f"high {_fmt(today_session.get('high'))} | low {_fmt(today_session.get('low'))} | "
            f"last {_fmt(today_session.get('last'))} | VWAP so far {_fmt(today_session.get('vwap_so_far'))} "
            f"({_fmt(today_session.get('bars_count'))} bars)",
            f"- change vs the event-day close above: "
            f"{_fmt(today_session.get('pct_change_vs_event_day_close'))}",
        ]
    options = packet.get("options") or {}
    if options:
        def _upct(v: Any) -> str:
            try:
                return f"{float(v):.1%}"
            except (TypeError, ValueError):
                return "n/a"
        lines += [
            "",
            "OPTIONS (prior-session EOD chain):",
            f"- ATM IV {_upct(options.get('atm_iv'))} at strike {_fmt(options.get('atm_strike'))}, "
            f"expiry {_fmt(options.get('expiry'))} ({_fmt(options.get('dte'))} calendar days out)",
            f"- straddle-implied move to that expiry: ±{_upct(options.get('implied_move_pct'))} — "
            "the market's own priced expectation; measure any 'the move is done / "
            "more to come' claim against it",
            f"- put/call open-interest ratio (whole chain): {_fmt(options.get('put_call_oi_ratio'))}",
        ]
    lines += [
        "",
        "MARKET CONTEXT:",
        f"- SPY {_fmt(market.get('spy_regime'))} | QQQ {_fmt(market.get('qqq_regime'))} | "
        f"sector {_fmt(market.get('sector_etf'))} {_fmt(market.get('sector_regime'))} | "
        f"VIX {_fmt(market.get('vix_regime'))} | breadth {_fmt(market.get('breadth_state'))}",
        # Beta-event risk the candidate fields cannot carry: a watched mega-cap
        # reporting mid-week moves every correlated open position and entry.
        f"- mega-cap earnings next ~5 sessions: {_upcoming(market.get('upcoming_megacap_earnings'))} | "
        f"this name's next scheduled report: {_fmt(packet.get('next_report_date'))}",
        # 08-19: five semiconductor candidates on one slate were one panel
        # selloff, and every committee read its name as an isolated thesis.
        f"- today's selector slate (other candidates): {_slate(market.get('slate_peers'))}",
        "",
        "These numbers are pre-computed and final. Analyse them; do not recompute, "
        "extrapolate, or invent values that are not shown here (n/a means unknown, "
        "not zero and not fine). An n/a may lower your conviction; it is NEVER "
        "directional evidence — citing a missing field as a reason for or against "
        "the trade is a reasoning error, not caution.",
    ]
    return "\n".join(lines)
