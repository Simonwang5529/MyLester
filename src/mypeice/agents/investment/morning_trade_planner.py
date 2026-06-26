from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from mypeice.agents.investment.state_models import (
    ProbeSnapshot,
    PortfolioWorldState,
    TickerStage,
    TickerWorldState,
)

# Hard gate thresholds
_HEAT_BLOCK_THRESHOLD = 0.65          # portfolio heat above which non-core is blocked
_HEAT_PENALTY_THRESHOLD = 0.45        # portfolio heat above which a scoring penalty applies
_LOW_LIQUIDITY_VOL_RATIO = 0.7        # vol_ratio below which liquidity gate fires
_GAP_CHASE_THRESHOLD = 0.03           # gap_strength above which gap-and-chase penalty applies
_LONG_CANDIDATE_SCORE = 0.50          # minimum normalised score to rank as long_candidate
_WATCH_ONLY_SCORE = 0.20              # minimum normalised score to rank as watch_only
_SCORE_MAX = 100.0                    # denominator for normalisation


@dataclass
class CandidateSetup:
    ticker: str
    setup_label: str          # "long_candidate" | "watch_only" | "avoid"
    entry_bias: str           # "immediate" | "wait_open" | "wait_confirmation" | "no_entry"
    invalidates_if: str
    why_now: list[str]
    why_not_now: list[str]
    confidence: float         # 0.0–1.0
    risk_level: str           # "low" | "medium" | "high"
    needs_market_open_confirmation: bool
    setup_score: float        # 0.0–1.0 internal ranking key


@dataclass
class MorningTradeBoardResult:
    as_of: str
    day_verdict: str                           # "trade_candidate_available" | "watch_only_day" | "no_trade_day"
    ranked_candidates: list[CandidateSetup]    # setup_label == "long_candidate", highest score first
    watch_only_candidates: list[CandidateSetup]
    blocked_candidates: list[CandidateSetup]
    macro_context: dict
    portfolio_heat: float
    missing_probes_summary: list[str]


class MorningTradePlanner:
    """
    Thin decision layer on top of WorldModel.

    Accepts pre-built TickerWorldState objects (so it is pure logic with no I/O)
    and returns a ranked candidate board plus a day-level verdict.
    """

    def plan(
        self,
        ticker_states: list[TickerWorldState],
        portfolio_state: PortfolioWorldState,
        probes_by_ticker: dict[str, dict[str, ProbeSnapshot]],
        macro_stance: str,
        macro_snap: ProbeSnapshot | None = None,
        as_of: str | None = None,
    ) -> MorningTradeBoardResult:
        today = as_of or datetime.now(timezone.utc).date().isoformat()

        ranked: list[CandidateSetup] = []
        watch_only: list[CandidateSetup] = []
        blocked: list[CandidateSetup] = []
        all_missing: list[str] = []

        for ts in ticker_states:
            probes = probes_by_ticker.get(ts.ticker, {})
            setup = _evaluate_candidate(ts, portfolio_state, probes, macro_stance)
            all_missing.extend(ts.missing_probes)
            if setup.setup_label == "long_candidate":
                ranked.append(setup)
            elif setup.setup_label == "watch_only":
                watch_only.append(setup)
            else:
                blocked.append(setup)

        ranked.sort(key=lambda s: s.setup_score, reverse=True)

        if ranked:
            verdict = "trade_candidate_available"
        elif watch_only:
            verdict = "watch_only_day"
        else:
            verdict = "no_trade_day"

        macro_context = _build_macro_context(macro_snap, macro_stance)
        missing_summary = sorted(set(all_missing))

        return MorningTradeBoardResult(
            as_of=today,
            day_verdict=verdict,
            ranked_candidates=ranked,
            watch_only_candidates=watch_only,
            blocked_candidates=blocked,
            macro_context=macro_context,
            portfolio_heat=portfolio_state.portfolio_heat,
            missing_probes_summary=missing_summary,
        )


# ── Internal scoring ──────────────────────────────────────────────────────────

def _evaluate_candidate(
    ts: TickerWorldState,
    ps: PortfolioWorldState,
    probes: dict[str, ProbeSnapshot],
    macro_stance: str,
) -> CandidateSetup:
    label, score, why_now, why_not = _score(ts, ps, probes, macro_stance)
    return CandidateSetup(
        ticker=ts.ticker,
        setup_label=label,
        entry_bias=_entry_bias(label, ts, macro_stance),
        invalidates_if=_invalidation(ts),
        why_now=why_now,
        why_not_now=why_not,
        confidence=ts.confidence,
        risk_level=_risk_level(ts, ps, macro_stance),
        needs_market_open_confirmation=_needs_confirmation(ts, probes),
        setup_score=score,
    )


def _score(
    ts: TickerWorldState,
    ps: PortfolioWorldState,
    probes: dict[str, ProbeSnapshot],
    macro_stance: str,
) -> tuple[str, float, list[str], list[str]]:
    why_now: list[str] = []
    why_not: list[str] = []

    # ── Hard gates (return immediately with avoid) ────────────────────────────

    if ts.stage == TickerStage.REPAIR:
        return "avoid", 0.0, [], ["stage_is_repair"]

    if ts.stage == TickerStage.EXHAUSTION:
        return "avoid", 0.0, [], ["stage_is_exhaustion"]

    critical_missing = [p for p in ts.missing_probes if "price" in p or "flow" in p]
    if critical_missing:
        return "avoid", 0.0, [], [f"missing_critical_probes:{','.join(critical_missing)}"]

    flow_snap = probes.get("flow")
    vol_ratio = _flow_val(flow_snap, "volume_ratio_1d", 1.0)
    pv_confirm = _flow_val(flow_snap, "price_volume_confirmation", False)
    intraday_ext = _flow_val(flow_snap, "intraday_extension_risk", False)
    gap_strength = _flow_val(flow_snap, "gap_strength", 0.0)

    if vol_ratio < _LOW_LIQUIDITY_VOL_RATIO:
        return "avoid", 0.0, [], ["low_liquidity"]

    if macro_stance == "headwind" and ts.portfolio_role != "core":
        return "avoid", 0.0, [], ["macro_headwind_non_core"]

    if ts.stage == TickerStage.EXTENSION:
        expect_snap = probes.get("expectation")
        has_fresh_catalyst = (
            expect_snap is not None
            and expect_snap.available
            and expect_snap.data.get("pre_event_window_active")
        )
        if not has_fresh_catalyst or intraday_ext or gap_strength > _GAP_CHASE_THRESHOLD:
            return "avoid", 0.0, [], ["extension_risk_no_fresh_confirmation"]

    if ps.portfolio_heat >= _HEAT_BLOCK_THRESHOLD and ts.portfolio_role != "core":
        return "avoid", 0.0, [], ["portfolio_heat_too_high"]

    # ── Scoring ───────────────────────────────────────────────────────────────

    raw = 0.0

    # Catalyst clarity (max 30 pts)
    expect_snap = probes.get("expectation")
    event_snap = probes.get("event")
    if expect_snap and expect_snap.available:
        if expect_snap.data.get("pre_event_window_active"):
            raw += 20
            why_now.append("pre_event_window")
        if expect_snap.data.get("post_earnings_drift_window"):
            raw += 15
            why_now.append("post_earnings_drift")
    if event_snap and event_snap.available:
        freshness = event_snap.data.get("event_freshness", "stale")
        if freshness == "fresh":
            raw += 30
            why_now.append("fresh_catalyst")
        elif freshness == "recent":
            raw += 15
            why_now.append("recent_catalyst")

    # Trend quality (max 30 pts)
    if ts.stage == TickerStage.CONFIRMATION:
        raw += 30
        why_now.append("confirmation_stage")
    elif ts.stage == TickerStage.ANTICIPATION:
        raw += 20
        why_now.append("anticipation_stage")
    elif ts.stage == TickerStage.EXTENSION:
        raw -= 15
        why_not.append("extension_penalized")

    # Liquidity / tradability (max 20 pts)
    if pv_confirm and vol_ratio >= 1.2:
        raw += 20
        why_now.append("strong_volume_confirmation")
    elif pv_confirm:
        raw += 10
        why_now.append("volume_confirmation")
    elif vol_ratio >= 1.0:
        raw += 5

    # Expectation risk (penalties)
    if expect_snap and expect_snap.available:
        if expect_snap.data.get("expectation_pressure") == "crowded":
            raw -= 15
            why_not.append("crowded_expectations")
    if intraday_ext and gap_strength > _GAP_CHASE_THRESHOLD:
        raw -= 15
        why_not.append("gap_and_chase_risk")

    # Macro tape (max 20 pts)
    if macro_stance == "tailwind":
        raw += 20
        why_now.append("macro_tailwind")
    elif macro_stance == "headwind":
        raw -= 10
        why_not.append("macro_headwind")

    # Portfolio context (max 10 pts)
    if ps.portfolio_heat >= _HEAT_PENALTY_THRESHOLD:
        raw -= 10
        why_not.append("elevated_portfolio_heat")
    elif ps.gross_add_risk_budget > 0.15:
        raw += 10
        why_now.append("available_risk_budget")

    score = round(max(0.0, min(_SCORE_MAX, raw)) / _SCORE_MAX, 3)

    if score >= _LONG_CANDIDATE_SCORE:
        label = "long_candidate"
    elif score >= _WATCH_ONLY_SCORE:
        label = "watch_only"
    else:
        label = "avoid"

    return label, score, why_now, why_not


def _flow_val(snap: ProbeSnapshot | None, key: str, default):
    if snap and snap.available:
        return snap.data.get(key, default)
    return default


def _entry_bias(label: str, ts: TickerWorldState, macro_stance: str) -> str:
    if label not in ("long_candidate", "watch_only"):
        return "no_entry"
    if ts.stage == TickerStage.CONFIRMATION and macro_stance == "tailwind":
        return "immediate"
    if ts.stage == TickerStage.ANTICIPATION and macro_stance in ("tailwind", "neutral"):
        return "wait_open"
    return "wait_confirmation"


def _invalidation(ts: TickerWorldState) -> str:
    if ts.stage == TickerStage.CONFIRMATION:
        return "price drops below 20dma on volume, or macro turns headwind"
    if ts.stage == TickerStage.ANTICIPATION:
        return "event fails to materialize, macro turns defensive, or breakout volume absent"
    if ts.stage == TickerStage.EXTENSION:
        return "setup blocked — monitor for pullback to 20dma with volume contraction"
    return "stage or macro conditions change meaningfully"


def _risk_level(ts: TickerWorldState, ps: PortfolioWorldState, macro_stance: str) -> str:
    if macro_stance == "headwind" or ts.stage in (TickerStage.EXTENSION, TickerStage.EXHAUSTION):
        return "high"
    if ps.portfolio_heat >= _HEAT_PENALTY_THRESHOLD or macro_stance == "neutral":
        return "medium"
    return "low"


def _needs_confirmation(ts: TickerWorldState, probes: dict[str, ProbeSnapshot]) -> bool:
    if ts.stage == TickerStage.ANTICIPATION:
        return True
    gap = _flow_val(probes.get("flow"), "gap_strength", 0.0)
    return abs(gap) > 0.03


def _build_macro_context(snap: ProbeSnapshot | None, stance: str) -> dict:
    if snap and snap.available:
        return {
            "macro_stance": stance,
            "macro_regime": snap.data.get("macro_regime", "unknown"),
            "days_to_fomc": snap.data.get("days_to_fomc"),
            "days_to_cpi": snap.data.get("days_to_cpi"),
            "yield_headwind": snap.data.get("yield_headwind_flag", False),
        }
    return {"macro_stance": stance, "macro_regime": "unknown"}
