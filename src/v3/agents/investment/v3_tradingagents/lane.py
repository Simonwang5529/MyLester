"""Lester V3 independent TradingAgents lane — decision layer contracts.

Design: docs/superpowers/specs/2026-07-03-v3-tradingagents-independent-lane-design.md

The V3 lane is a fully isolated control arm: TradingAgents makes BUY/HOLD/SELL
decisions, the Lester execution layer (sizing/gate/exit/risk-off) executes them
against a separate paper ledger. This module holds the decision-layer pieces
that do not depend on the TradingAgents package itself: config, decision
schema, the M1 stub source, evaluation-set selection, the daily decision
cache, and decision→candidate mapping. The real TradingAgents adapter lands in
M2 as `adapter.py` and must produce the same `V3TradingAgentsDecision` shape.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SWING_GRAPH_ROOT = Path(__file__).resolve().parents[3] / "vendor" / "tradingagents_swing"


def swing_graph_version() -> str:
    """Content hash of the vendored committee — its prompts are decision inputs.

    Editing a prompt did not invalidate the day's cache: the fix appeared to
    deploy and silently did not apply until the next session (BUG-008). A
    human-bumped version constant has that same failure the first time someone
    forgets, so this reads the files. Deliberately uncached: the v3 app is a
    long-running process, and a value memoised at import would restore exactly
    the staleness this removes.

    ponytail: 72 files, ~400KB, read once per run — nothing next to one LLM call.
    """
    digest = hashlib.sha256()
    for path in sorted(SWING_GRAPH_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        digest.update(str(path.relative_to(SWING_GRAPH_ROOT)).encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


V3_LANE_SCHEMA = "lester_v3_tradingagents_lane_v1"
V3_LANE_NAME = "v3_tradingagents"
# Distinct from the contaminated bridge label "lester_v3_tradingagents" so the
# independent lane's evidence can never be confused with the 07-01..03 window.
V3_LANE_DIRNAME = "phase13_v3_tradingagents"
V3_SELECTOR_POLICY = "v3_tradingagents_lane_v1"
V3_DECISIONS = {"BUY", "HOLD", "SELL", "no_decision"}
DEFAULT_TOP_N_FROM_V1 = 5
DEFAULT_TOP_N_FROM_V2 = 5
DEFAULT_TOP_N_FROM_RESEARCH = 5
DEFAULT_TOP_N_FROM_DYNAMIC_BRIDGE = 4
DEFAULT_DYNAMIC_BRIDGE_SKIP_HEAD = 6
DEFAULT_MAX_EVALUATIONS = 8
DEFAULT_SELECTED_ANALYSTS = "market,news,fundamentals"
# Ordered vendor chain for the committee's market/fundamental/news tools:
# Alpha Vantage premium first, yfinance as fallback. Part of the cache
# fingerprint so a vendor change invalidates same-day cached decisions.
V3_TA_DATA_VENDORS = "alpha_vantage,yfinance"
# Indicators only: yfinance leads. The fallback chain above cannot rescue them
# because alpha_vantage_indicator catches its own rate-limit error and returns
# it as a string, so route_to_vendor sees a successful call and never tries the
# next vendor — the agent is handed "Error retrieving rsi data: ..." where it
# expects numbers. yfinance computes indicators locally and has no quota.
V3_TA_INDICATOR_VENDORS = "yfinance,alpha_vantage"
V3_TA_GOOD_V2_VERDICTS = {"upgrade_priority_shadow", "keep_priority_shadow"}
V3_TA_BAD_SETUP_STAGES = {"ERROR", "INSUFFICIENT_DATA", "STAGE_4_DECLINE"}
V3_TA_V1_SELECTOR_SOURCES = {"v1_top5", "v1_dynamic_bridge_challenger"}


@dataclass
class V3TradingAgentsConfig:
    enabled: bool = False
    llm_provider: str = "openai"
    deep_model: str = ""
    quick_model: str = ""
    backend_url: str = ""
    max_debate_rounds: int = 1
    max_risk_discuss_rounds: int = 1
    max_evaluations_per_day: int = DEFAULT_MAX_EVALUATIONS
    decision_timeout_seconds: float = 600.0
    notional: float = 10000.0
    openai_reasoning_effort: str = ""
    selected_analysts: str = DEFAULT_SELECTED_ANALYSTS
    # "native" = original tradingagents committee; "swing" = the vendored
    # swing committee (v3.vendor.tradingagents_swing). Routed inside
    # tradingagents_decision_source so every caller switches together.
    committee: str = "native"
    # Ad-hoc swing runs only: fetch today's session-so-far intraday bars and
    # hand them to the committee alongside the frozen packet (never inside
    # it — see swing_source._live_intraday_bars). The daily premarket lane
    # never sets this, so its packets stay exactly as reproducible as before.
    live_intraday: bool = False

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> V3TradingAgentsConfig:
        env = env if env is not None else os.environ
        return cls(
            enabled=str(env.get("MYPEICE_V3_TA_ENABLED", "off")).strip().lower()
            in {"on", "1", "true"},
            committee=str(env.get("MYPEICE_V3_COMMITTEE", "native")).strip().lower() or "native",
            llm_provider=str(env.get("MYPEICE_V3_TA_LLM_PROVIDER", "openai")),
            deep_model=str(env.get("MYPEICE_V3_TA_DEEP_MODEL", "")),
            quick_model=str(env.get("MYPEICE_V3_TA_QUICK_MODEL", "")),
            backend_url=str(env.get("MYPEICE_V3_TA_BACKEND_URL", "")),
            max_debate_rounds=int(env.get("MYPEICE_V3_TA_MAX_DEBATE_ROUNDS", "1")),
            max_risk_discuss_rounds=int(env.get("MYPEICE_V3_TA_MAX_RISK_DISCUSS_ROUNDS", "1")),
            max_evaluations_per_day=int(
                env.get("MYPEICE_V3_TA_MAX_EVALUATIONS_PER_DAY", str(DEFAULT_MAX_EVALUATIONS))
            ),
            decision_timeout_seconds=float(
                env.get("MYPEICE_V3_TA_DECISION_TIMEOUT_SECONDS", "600")
            ),
            notional=float(env.get("MYPEICE_V3_TA_NOTIONAL", "10000")),
            openai_reasoning_effort=str(env.get("MYPEICE_V3_TA_OPENAI_REASONING_EFFORT", "")),
            selected_analysts=str(
                env.get("MYPEICE_V3_TA_SELECTED_ANALYSTS", DEFAULT_SELECTED_ANALYSTS)
            ),
        )

    def config_fingerprint(self) -> str:
        """Cache key: changing provider/models/rounds must invalidate same-day decisions."""
        payload = (
            f"{self.llm_provider}|{self.deep_model}|{self.quick_model}|{self.backend_url}|"
            f"{self.max_debate_rounds}|{self.max_risk_discuss_rounds}|"
            f"{self.openai_reasoning_effort}|{self.selected_analysts}|{V3_TA_DATA_VENDORS}"
        )
        # Appended only when non-native so historical native fingerprints (and
        # today's cached native decisions) stay valid across this change.
        if self.committee != "native":
            payload += f"|committee={self.committee}|graph={swing_graph_version()}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


@dataclass
class V3TradingAgentsDecision:
    ticker: str
    trading_date: str
    decision: str  # "BUY" | "HOLD" | "SELL" | "no_decision"
    raw_decision_text: str = ""
    final_state: dict[str, Any] = field(default_factory=dict)
    llm_provider: str = ""
    deep_model: str = ""
    quick_model: str = ""
    elapsed_seconds: float = 0.0
    error: str | None = None
    schema_version: str = V3_LANE_SCHEMA
    # Structured committee output (spec §12), parsed from the Portfolio
    # Manager's rendered schema. `falsifier` and `confidence` have no source in
    # the vendored TradingAgents schema and are always named in
    # structured_fields_missing rather than defaulted to something untrue.
    thesis: str = ""
    time_horizon: str = ""
    price_target: str = ""
    structured_fields_missing: tuple[str, ...] = ()
    # The hash of what the committee was actually shown. A cached decision is
    # only reusable while today's inputs still hash to this; a mid-day AV
    # refresh changes the packet without changing the day-level fingerprint,
    # and the cache used to serve the older verdict anyway (BUG-008). Empty
    # means the source has no frozen input to compare — the native committee
    # builds no packet, so its rows keep the previous day-key-only behaviour.
    input_fingerprint: str = ""
    # Which build wrote this verdict. Two executors — the premarket subprocess
    # and the lane inside v3-app — can be running different commits at once;
    # on 2026-08-11 they were, for a whole session, and the only symptom was
    # every input hash disagreeing between passes.
    code_commit: str = ""
    # When this verdict was produced, in UTC. Deliberately NOT auto-stamped:
    # the executor reads verdicts out of the day cache, so a field that
    # restamped itself on every cache reload would report a six-hour-old
    # verdict as seconds old — the exact reading the entry-freshness guard
    # exists to prevent. The two places that compute a fresh decision set it;
    # everything else passes it through, and an empty value reads as "age
    # unknown", which the guard treats as stale.
    decided_at: str = ""

    def __post_init__(self) -> None:
        if self.decision not in V3_DECISIONS:
            raise ValueError(f"Unsupported V3 decision: {self.decision}")
        # fail-closed: an errored decision may never carry an actionable verdict
        if self.error and self.decision != "no_decision":
            raise ValueError("Errored V3 decision must be no_decision")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


DecisionSource = Callable[[str, str, V3TradingAgentsConfig], V3TradingAgentsDecision]


def stub_hold_decision_source(
    ticker: str,
    trading_date: str,
    config: V3TradingAgentsConfig,
) -> V3TradingAgentsDecision:
    """M1 skeleton source: fixed HOLD, never trades. Replaced by the real adapter in M2."""
    return V3TradingAgentsDecision(
        ticker=ticker.upper(),
        trading_date=trading_date,
        decision="HOLD",
        raw_decision_text="m1_stub_fixed_hold",
        llm_provider="stub",
    )


def build_evaluation_set(
    selector_rows: list[dict[str, Any]],
    open_position_tickers: list[str],
    *,
    v2_shadow_rows: list[dict[str, Any]] | None = None,
    research_brief_status_by_ticker: dict[str, dict[str, Any]] | None = None,
    top_n_from_v1: int = DEFAULT_TOP_N_FROM_V1,
    max_evaluations: int = DEFAULT_MAX_EVALUATIONS,
) -> list[str]:
    """Daily evaluation set = V3 holdings first (SELL/HOLD review is mandatory),
    then V1 selector top-N candidates, then evidence-backed challengers."""
    return build_evaluation_queue(
        selector_rows,
        open_position_tickers,
        v2_shadow_rows=v2_shadow_rows,
        research_brief_status_by_ticker=research_brief_status_by_ticker,
        top_n_from_v1=top_n_from_v1,
        max_evaluations=max_evaluations,
    )["evaluation_set"]


def build_evaluation_queue(
    selector_rows: list[dict[str, Any]],
    open_position_tickers: list[str],
    *,
    v2_shadow_rows: list[dict[str, Any]] | None = None,
    research_brief_status_by_ticker: dict[str, dict[str, Any]] | None = None,
    top_n_from_v1: int = DEFAULT_TOP_N_FROM_V1,
    top_n_from_v2: int = DEFAULT_TOP_N_FROM_V2,
    top_n_from_research: int = DEFAULT_TOP_N_FROM_RESEARCH,
    top_n_from_dynamic_bridge: int = DEFAULT_TOP_N_FROM_DYNAMIC_BRIDGE,
    dynamic_bridge_skip_head: int = DEFAULT_DYNAMIC_BRIDGE_SKIP_HEAD,
    max_evaluations: int = DEFAULT_MAX_EVALUATIONS,
) -> dict[str, Any]:
    """Build the cost-controlled TradingAgents queue with provenance and skips."""
    selected: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    seen: set[str] = set()
    brief_status = research_brief_status_by_ticker or {}
    selector_by_ticker = {
        str(row.get("ticker") or "").upper(): row
        for row in selector_rows
        if isinstance(row, dict) and row.get("ticker")
    }

    def add(ticker: str, source: str, row: dict[str, Any] | None = None) -> None:
        symbol = str(ticker or "").upper()
        if not symbol:
            return
        if symbol in seen:
            skipped.append(
                {"ticker": symbol, "source": source, "reason": "duplicate_already_selected"}
            )
            return
        if len(selected) >= max_evaluations:
            skipped.append(
                {"ticker": symbol, "source": source, "reason": "skipped_v3_ta_cap_reached"}
            )
            return
        selected.append({"ticker": symbol, "source": source})
        seen.add(symbol)

    def add_candidate(ticker: str, source: str, row: dict[str, Any] | None = None) -> None:
        symbol = str(ticker or "").upper()
        if not symbol:
            return
        if symbol in seen:
            skipped.append(
                {"ticker": symbol, "source": source, "reason": "duplicate_already_selected"}
            )
            return
        skip_reason = _v3_ta_skip_reason(
            row or selector_by_ticker.get(symbol) or {},
            brief_status.get(symbol),
            source=source,
            require_fresh_brief=source not in V3_TA_V1_SELECTOR_SOURCES,
        )
        if skip_reason:
            skipped.append({"ticker": symbol, "source": source, "reason": skip_reason})
            return
        add(symbol, source, row)

    for ticker in sorted({str(t).upper() for t in open_position_tickers if str(t).strip()}):
        add(ticker, "open_position")

    ranked = sorted(
        (row for row in selector_rows if isinstance(row, dict) and row.get("ticker")),
        key=lambda row: int(row.get("rank") or row.get("selector_rank") or 999999),
    )
    for row in ranked[:top_n_from_v1]:
        ticker = str(row.get("ticker") or "").upper()
        add_candidate(ticker, "v1_top5", row)

    for row in _ranked_dynamic_bridge_challengers(
        ranked,
        skip_head=dynamic_bridge_skip_head,
    )[:top_n_from_dynamic_bridge]:
        ticker = str(row.get("ticker") or "").upper()
        add_candidate(ticker, "v1_dynamic_bridge_challenger", row)

    for row in _ranked_v2_challengers(v2_shadow_rows or [])[:top_n_from_v2]:
        ticker = str(row.get("ticker") or "").upper()
        add_candidate(ticker, "v2_challenger", selector_by_ticker.get(ticker) or row)

    research_candidates = [
        row
        for row in ranked
        if _fresh_research_brief(brief_status.get(str(row.get("ticker") or "").upper()))
    ]
    for row in research_candidates[:top_n_from_research]:
        ticker = str(row.get("ticker") or "").upper()
        add_candidate(ticker, "fresh_research_setup", row)

    return {
        "evaluation_set": [row["ticker"] for row in selected],
        "selected": selected,
        "skipped": skipped,
        "max_evaluations": max_evaluations,
        "source_counts": _source_counts(selected),
    }


def _ranked_dynamic_bridge_challengers(
    rows: list[dict[str, Any]],
    *,
    skip_head: int,
) -> list[dict[str, Any]]:
    candidates = [
        row
        for row in rows
        if row.get("deployment_block_reason") == "dynamic_universe_bridge"
        and row.get("paper_trade_eligible") is not False
    ]
    return candidates[max(skip_head, 0) :]


def _ranked_v2_challengers(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        shadow = (
            row.get("v2_selector_shadow") if isinstance(row.get("v2_selector_shadow"), dict) else {}
        )
        verdict = str(shadow.get("selector_shadow_verdict") or "")
        if verdict not in V3_TA_GOOD_V2_VERDICTS:
            continue
        if shadow.get("debate_quality") != "grounded":
            continue
        candidates.append(row)
    return sorted(candidates, key=_v2_challenger_sort_key)


def _v2_challenger_sort_key(row: dict[str, Any]) -> tuple[int, float, int]:
    shadow = (
        row.get("v2_selector_shadow") if isinstance(row.get("v2_selector_shadow"), dict) else {}
    )
    v1 = row.get("v1_selector_state") if isinstance(row.get("v1_selector_state"), dict) else {}
    verdict = str(shadow.get("selector_shadow_verdict") or "")
    priority = 0 if verdict == "upgrade_priority_shadow" else 1
    support = _float_or_zero(shadow.get("research_support_score"))
    risk = _float_or_zero(shadow.get("research_risk_score"))
    rank = int(v1.get("selector_rank") or v1.get("rank") or 999999)
    return (priority, -(support - risk), rank)


def _v3_ta_skip_reason(
    row: dict[str, Any],
    brief_status: dict[str, Any] | None,
    *,
    source: str,
    require_fresh_brief: bool,
) -> str | None:
    hard_block = _hard_block_reason(row, source=source)
    if hard_block:
        return f"skipped_v3_ta_hard_blocked:{hard_block}"
    setup_stage = str(row.get("setup_maturity_stage") or "").upper()
    if setup_stage in V3_TA_BAD_SETUP_STAGES:
        return f"skipped_v3_ta_low_setup_maturity:{setup_stage}"
    if require_fresh_brief and not _fresh_research_brief(brief_status):
        status = brief_status or {}
        return str(status.get("skip_reason") or "skipped_v3_ta_stale_or_missing_research_brief")
    return None


def _hard_block_reason(row: dict[str, Any], *, source: str) -> str | None:
    keys = ["blocked_reason", "selector_freshness_block_reason"]
    if source not in V3_TA_V1_SELECTOR_SOURCES:
        keys.extend(
            ["mapping_block_reason", "initial_probe_block_reason", "deployment_block_reason"]
        )
    for key in keys:
        value = row.get(key)
        if value:
            return str(value)
    if (
        source not in V3_TA_V1_SELECTOR_SOURCES
        and row.get("paper_trade_eligible") is False
        and row.get("watch_only") is True
    ):
        return "watch_only_not_paper_trade_eligible"
    return None


def _fresh_research_brief(status: dict[str, Any] | None) -> bool:
    return bool(status and status.get("fresh") is True)


def _float_or_zero(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _source_counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        source = str(row.get("source") or "unknown")
        counts[source] = counts.get(source, 0) + 1
    return dict(sorted(counts.items()))


def load_daily_decisions(
    path: Path,
    *,
    trading_date: str,
    config_fingerprint: str,
) -> dict[str, dict[str, Any]] | None:
    """Return cached decisions for the day, or None when absent/stale/mismatched."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("trading_date") != trading_date:
        return None
    if payload.get("config_fingerprint") != config_fingerprint:
        return None
    decisions = payload.get("decisions")
    if not isinstance(decisions, dict):
        return None
    return {str(t).upper(): d for t, d in decisions.items() if isinstance(d, dict)}


def write_daily_decisions(
    path: Path,
    *,
    trading_date: str,
    decisions: dict[str, V3TradingAgentsDecision],
    config_fingerprint: str,
    generated_at: str,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema_version": V3_LANE_SCHEMA,
                "trading_date": trading_date,
                "config_fingerprint": config_fingerprint,
                "generated_at": generated_at,
                "decisions": {
                    ticker: decision.to_dict() for ticker, decision in sorted(decisions.items())
                },
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )


def append_decision_log(
    path: Path,
    decisions: list[V3TradingAgentsDecision],
    *,
    mode: str | None = None,
    committee: str | None = None,
    extra_by_ticker: dict[str, dict[str, Any]] | None = None,
) -> None:
    """`committee` records which graph produced the verdict.

    Both committees append to the same log, and they are different decision
    processes with different intended holding periods (swing 2-10 days, native
    months). The daily cache already separates them through
    config_fingerprint(), but the log did not, so an outcome audit reading it
    would average the two into one number. Untagged historical rows predate
    this field; the audit attributes those by deep model.
    """
    if not decisions:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for decision in decisions:
            # `decided_at` rides on the decision itself, so it reaches the day
            # cache as well as this log. Stamping the append time here instead
            # gave the log a clock and left the executor — which reads the
            # cache — with nothing but trading_date.
            row = decision.to_dict()
            if mode:
                row["mode"] = mode
            if committee:
                row["committee"] = committee
            if extra_by_ticker:
                # selector lineage (event_id/cluster/families/percentile) — spec §12
                row.update(extra_by_ticker.get(decision.ticker) or {})
            handle.write(json.dumps(row, sort_keys=True) + "\n")


def _entry_policy_fields(decision: dict[str, Any]) -> dict[str, Any]:
    """Carry the entry policy from the decision onto the candidate row.

    `entry_policy_origin` rides along on every row, starter or not, so trade
    and position attribution never has to infer which policy opened a position.
    `starter_fraction` travels as a FRACTION, not as a position pct: only the
    simulator knows whether this row lands in Core (20%) or Extended (15%), so
    it is the only place that can turn 0.25 into 5% or 3.75% of NAV. Writing a
    pct here would have to guess the deployment class, and a wrong guess sizes
    a real bet.
    """
    from v3.agents.investment.v3_tradingagents.swing_source import (
        POLICY_STARTER,
        effective_entry,
    )

    final_state = decision.get("final_state") or {}
    ruling, action, origin = effective_entry(final_state)
    out: dict[str, Any] = {
        "entry_policy_origin": origin,
        "effective_decision": ruling,
        "effective_action": action,
    }
    if origin != POLICY_STARTER:
        return out
    policy = final_state.get("entry_policy") or {}
    out.update({
        "starter_fraction": float(policy.get("starter_fraction") or 0.0),
        "committee_action": policy.get("committee_action"),
        "committee_decision": policy.get("committee_decision"),
    })
    return out


def map_decisions_to_entry_candidates(
    decisions: dict[str, dict[str, Any]],
    *,
    selector_rows_by_ticker: dict[str, dict[str, Any]],
    open_position_tickers: set[str],
    decision_log_ref: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Decision→execution mapping (spec §5.4).

    BUY (not held) becomes a Lester entry candidate — still subject to quotes,
    the portfolio gate, daily capacity, and risk-off pause. BUY (held) is
    treated as HOLD (no winner-add for V3, single-variable discipline). SELL
    intents are recorded for the exit path; execution wiring for TradingAgents
    SELL lands with the real adapter in M2 (the stub source never emits SELL).
    """
    candidates: list[dict[str, Any]] = []
    summary = {
        "buy_new_count": 0,
        "buy_executable_count": 0,
        "buy_observation_only_count": 0,
        "buy_observation_only_reasons": [],
        "buy_already_held_count": 0,
        "hold_count": 0,
        "sell_intents": [],
        "sell_not_held_count": 0,
        "no_decision_count": 0,
    }
    for ticker, decision in sorted(decisions.items()):
        verdict = str(decision.get("decision") or "no_decision")
        held = ticker in open_position_tickers
        if verdict == "no_decision":
            summary["no_decision_count"] += 1
        elif verdict == "HOLD":
            summary["hold_count"] += 1
        elif verdict == "SELL":
            if held:
                summary["sell_intents"].append(ticker)
            else:
                summary["sell_not_held_count"] += 1
        elif verdict == "BUY":
            if held:
                summary["buy_already_held_count"] += 1
                continue
            summary["buy_new_count"] += 1
            selector_row = selector_rows_by_ticker.get(ticker) or {}
            block_reason = _v3_buy_execution_block_reason(selector_row)
            if block_reason:
                summary["buy_observation_only_count"] += 1
                summary["buy_observation_only_reasons"].append(
                    {"ticker": ticker, "reason": block_reason}
                )
                continue
            summary["buy_executable_count"] += 1
            candidates.append(
                _entry_candidate(
                    ticker,
                    decision=decision,
                    selector_row=selector_row,
                    decision_log_ref=decision_log_ref,
                )
            )
    return candidates, summary


def map_av_decisions_to_entry_candidates(
    decisions: dict[str, dict[str, Any]],
    *,
    av_selected_rows: list[dict[str, Any]],
    open_position_tickers: set[str],
    decision_log_ref: str,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """av-mode decision→execution mapping (2026-07-28 spec §3.1/§3.3).

    The v1 sibling above qualifies BUYs against a Lester selector row. The av
    selector has already applied its own hard gates upstream, so a BUY that
    reaches here is executable; what this adds is the daily-slot ordering.

    `rank` is assigned by descending `family_intensity_percentile` (ties by
    ticker) so the portfolio gate's existing rank-ordered daily cap hands the
    single slot to the strongest event rather than to whoever the selector
    happened to emit first. No separate contention mechanism is needed.
    """
    rows_by_ticker = {
        str(row.get("ticker") or "").upper(): row
        for row in av_selected_rows
        if isinstance(row, dict) and row.get("ticker")
    }
    summary = {
        "buy_new_count": 0,
        "buy_executable_count": 0,
        "buy_observation_only_count": 0,
        "buy_observation_only_reasons": [],
        "buy_already_held_count": 0,
        "hold_count": 0,
        "sell_intents": [],
        "sell_not_held_count": 0,
        "no_decision_count": 0,
        # Contract compliance (owner decision 2026-08-09). A new candidate owes
        # one of APPROVE / MODIFY / STARTER / REJECT; anything else is recorded
        # and takes no position. Reported per run because the rate is a
        # measurement OF THE PROMPT, and a prompt whose contract is ignored has
        # to be visible without reading 121 transcripts.
        "contract_violations": [],
        "starter_ruling_count": 0,
    }
    buys: list[str] = []
    for ticker, decision in sorted(decisions.items()):
        verdict = str(decision.get("decision") or "no_decision")
        held = ticker in open_position_tickers
        final_state = decision.get("final_state") or {}
        if final_state.get("contract_violation"):
            summary["contract_violations"].append(
                {"ticker": ticker, "reason": final_state["contract_violation"]}
            )
        if str((final_state.get("swing_decision") or {}).get("decision") or "").upper() \
                == "STARTER":
            summary["starter_ruling_count"] += 1
        if verdict == "no_decision":
            summary["no_decision_count"] += 1
        elif verdict == "HOLD":
            summary["hold_count"] += 1
        elif verdict == "SELL":
            if held:
                summary["sell_intents"].append(ticker)
            else:
                summary["sell_not_held_count"] += 1
        elif verdict == "BUY":
            if held:
                # single-variable discipline: v3 never adds to a winner
                summary["buy_already_held_count"] += 1
                continue
            summary["buy_new_count"] += 1
            if ticker not in rows_by_ticker:
                summary["buy_observation_only_count"] += 1
                summary["buy_observation_only_reasons"].append(
                    {"ticker": ticker, "reason": "missing_av_selector_row"}
                )
                continue
            buys.append(ticker)

    candidates: list[dict[str, Any]] = []
    for rank, ticker in enumerate(sorted(buys, key=_av_slot_sort_key(rows_by_ticker)), start=1):
        row = rows_by_ticker[ticker]
        candidates.append(
            {
                "ticker": ticker,
                "rank": rank,
                "signal_state": "ACTIONABLE_SMALL_TRADE",
                "paper_account_lane": V3_LANE_NAME,
                "selector_policy": row.get("selector_policy") or V3_SELECTOR_POLICY,
                "event_id": row.get("event_id"),
                "event_cluster_id": row.get("event_cluster_id"),
                "trigger_families": row.get("trigger_families"),
                "primary_trigger_family": str(row.get("source") or "").removeprefix("av_"),
                "family_intensity_percentile": row.get("family_intensity_percentile"),
                "v3_ta_decision": decisions[ticker].get("decision"),
                "v3_ta_decision_date": decisions[ticker].get("trading_date"),
                "v3_ta_decision_log_ref": decision_log_ref,
                **_entry_policy_fields(decisions[ticker]),
            }
        )
    summary["buy_executable_count"] = len(candidates)
    return candidates, summary


def _av_slot_sort_key(rows_by_ticker: dict[str, dict[str, Any]]):
    def key(ticker: str) -> tuple[float, str]:
        intensity = _float_or_zero(rows_by_ticker[ticker].get("family_intensity_percentile"))
        return (-intensity, ticker)

    return key


def _v3_buy_execution_block_reason(selector_row: dict[str, Any]) -> str | None:
    if not selector_row:
        return "missing_selector_row"
    for key in (
        "blocked_reason",
        "selector_freshness_block_reason",
        "mapping_block_reason",
        "initial_probe_block_reason",
        "deployment_block_reason",
    ):
        value = selector_row.get(key)
        if value:
            return f"{key}:{value}"
    if selector_row.get("paper_trade_eligible") is not True:
        return "paper_trade_eligible_not_true"
    if selector_row.get("watch_only") is True:
        return "watch_only"
    if selector_row.get("daily_selected") is not True:
        return "daily_selected_not_true"
    if selector_row.get("initial_probe_eligible") is not True:
        return "initial_probe_eligible_not_true"
    if selector_row.get("actionable_eligible") is not True:
        return "actionable_eligible_not_true"
    state = str(
        selector_row.get("signal_state") or selector_row.get("short_horizon_state") or ""
    ).upper()
    if state != "ACTIONABLE_SMALL_TRADE":
        return f"not_actionable_small_trade:{state or 'missing'}"
    return None


def _entry_candidate(
    ticker: str,
    *,
    decision: dict[str, Any],
    selector_row: dict[str, Any],
    decision_log_ref: str,
) -> dict[str, Any]:
    row = dict(selector_row)
    row.update(
        {
            "ticker": ticker,
            "rank": int(selector_row.get("rank") or selector_row.get("selector_rank") or 1),
            "paper_account_lane": V3_LANE_NAME,
            "selector_policy": V3_SELECTOR_POLICY,
            "v3_ta_decision": decision.get("decision"),
            "v3_ta_decision_date": decision.get("trading_date"),
            "v3_ta_decision_log_ref": decision_log_ref,
        }
    )
    return row


def v3_lane_permissions(*, may_change_sizing: bool = False) -> dict[str, bool]:
    """av mode (rung 2) owns its own capital profile, so it may size; the legacy
    v1-selector control arm still borrows Lester's sizing and may not. Order
    routing and account mutation stay locked at every rung below
    limited_notional_live regardless of mode."""
    return {
        "may_create_paper_trade": True,
        "may_change_signal": True,
        "may_change_sizing": may_change_sizing,
        "may_route_order": False,
        "may_mutate_account": False,
    }
