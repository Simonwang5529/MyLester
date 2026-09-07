"""Real TradingAgents adapter for the Lester V3 independent lane."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from v3.agents.investment.v3_tradingagents.lane import (
    V3_TA_DATA_VENDORS,
    V3_TA_INDICATOR_VENDORS,
    V3TradingAgentsConfig,
    V3TradingAgentsDecision,
)

_REPO_ROOT = Path(__file__).resolve().parents[5]
_DEFAULT_TA_STATE_DIR = (
    _REPO_ROOT / "runtime" / "shadow_live" / "phase13_v3_tradingagents" / "tradingagents"
)
_PROVIDER_KEY_ENV = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "google": "GOOGLE_API_KEY",
    "azure": "AZURE_OPENAI_API_KEY",
    "xai": "XAI_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "qwen": "DASHSCOPE_API_KEY",
    "qwen-cn": "DASHSCOPE_CN_API_KEY",
    "glm": "ZHIPU_API_KEY",
    "glm-cn": "ZHIPU_CN_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
}
_BUY_SIGNALS = {"buy", "overweight"}
_HOLD_SIGNALS = {"hold"}
_SELL_SIGNALS = {"sell", "underweight"}


@dataclass(frozen=True)
class _TradingAgentsRuntime:
    graph_cls: type
    default_config: dict[str, Any]


THESIS_STATE_FILENAME = "v3_thesis_state.json"


def thesis_state_path() -> Path:
    """Sibling of the lane's decision log, derived from the same env var the
    adapter already uses for its TradingAgents state directory."""
    state_dir = Path(os.getenv("MYPEICE_V3_TA_STATE_DIR", str(_DEFAULT_TA_STATE_DIR)))
    return state_dir.parent / THESIS_STATE_FILENAME


def thesis_state_from_decisions(decisions: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Reduce a day's decisions to the small record the next run feeds back.

    Only entries with an actual thesis are kept — an errored or unparsed
    decision has nothing to say to tomorrow's committee.
    """
    state: dict[str, dict[str, str]] = {}
    for ticker, decision in decisions.items():
        thesis = str(getattr(decision, "thesis", "") or "").strip()
        if not thesis:
            continue
        state[str(ticker).upper()] = {
            "trading_date": str(getattr(decision, "trading_date", "") or ""),
            "decision": str(getattr(decision, "decision", "") or ""),
            "thesis": thesis,
            "time_horizon": str(getattr(decision, "time_horizon", "") or ""),
        }
    return state


class V3ThesisMemoryLog:
    """Feeds the lane's own prior thesis into the Portfolio Manager's
    `past_context`, and writes nothing.

    The write side stays inert on purpose: TradingAgents' own memory markdown
    would become a second source of truth alongside the lane's decision log and
    would leak state across runs, breaking replay determinism.
    """

    def __init__(self, state_path: Path | None = None) -> None:
        self.state_path = Path(state_path) if state_path is not None else thesis_state_path()

    def get_pending_entries(self) -> list[dict[str, Any]]:
        return []

    def batch_update_with_outcomes(self, updates: list[dict[str, Any]]) -> None:
        return None

    def get_past_context(self, ticker: str, n_same: int = 5, n_cross: int = 3) -> str:
        entry = self._load().get(str(ticker or "").upper())
        if not isinstance(entry, dict):
            return ""
        thesis = str(entry.get("thesis") or "").strip()
        if not thesis:
            return ""
        date = str(entry.get("trading_date") or "unknown date")
        decision = str(entry.get("decision") or "unknown")
        horizon = str(entry.get("time_horizon") or "").strip()
        lines = [
            f"Your previous decision on this name ({date}) was: {decision}.",
            f"The thesis you gave then was: {thesis}",
        ]
        if horizon:
            lines.append(f"The horizon you stated then was: {horizon}")
        lines.append(
            "Treat that as your own prior position, not as an outside opinion: "
            "say whether the evidence since then leaves it stronger, weaker, or unchanged."
        )
        return "\n".join(lines)

    def store_decision(
        self,
        *,
        ticker: str,
        trade_date: str,
        final_trade_decision: str,
    ) -> None:
        return None

    def _load(self) -> dict[str, Any]:
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, json.JSONDecodeError):
            return {}
        return payload if isinstance(payload, dict) else {}


def decision_input_fingerprint(
    ticker: str, trading_date: str, config: V3TradingAgentsConfig
) -> str:
    """Hash of what today's committee would be shown for this name, right now.

    Routed through the same switch as the decision source, one function below,
    because the answer only means anything if it comes from the committee that
    would actually run. "" means this committee freezes no input worth
    comparing — the native path builds no packet — and the caller falls back to
    the day-level cache key alone.
    """
    if getattr(config, "committee", "native") == "swing":
        from v3.agents.investment.v3_tradingagents.swing_source import (
            swing_packet_input_hash,
        )

        return swing_packet_input_hash(ticker, trading_date)
    return ""


def tradingagents_decision_source(
    ticker: str,
    trading_date: str,
    config: V3TradingAgentsConfig,
    *,
    evidence_context: str = "",
) -> V3TradingAgentsDecision:
    """Run TradingAgentsGraph for one ticker/date and return the lane schema.

    `evidence_context` is caller-supplied evidence about this company that the
    graph cannot fetch for itself — the long-horizon lane's point-in-time
    L1-L5 bundle. It rides the instrument context, which 12 of the graph's 13
    agent modules read, rather than the memory slot, which only the Portfolio
    Manager reads: the long lane used to hand its whole evidence bundle to the
    memory slot, so eleven of twelve nodes argued from vendor-fetched restated
    financials while the as-filed bundle reached the last node only, captioned
    "Lessons from prior decisions and outcomes" (audited 2026-07-31).
    """
    # Committee routing lives here — the one function every caller (30m lane,
    # premarket, adhoc probes) already goes through — so MYPEICE_V3_COMMITTEE
    # switches all of them together.
    if getattr(config, "committee", "native") == "swing":
        from v3.agents.investment.v3_tradingagents.swing_source import (
            swing_committee_decision_source,
        )

        return swing_committee_decision_source(ticker, trading_date, config)
    start = time.monotonic()
    provider = (config.llm_provider or "openai").strip().lower()
    _require_provider_key(provider)
    runtime = _load_tradingagents_runtime()
    graph_config = _tradingagents_config(runtime.default_config, config, provider=provider)
    graph = runtime.graph_cls(
        selected_analysts=_selected_analysts_tuple(config.selected_analysts),
        debug=False,
        config=graph_config,
    )
    graph.memory_log = V3ThesisMemoryLog()
    if evidence_context:
        # Instance-level wrap, same shape as the memory_log assignment above:
        # the pinned package is never edited, and the graph calls this once at
        # run start for every entry point.
        _resolve = graph.resolve_instrument_context
        graph.resolve_instrument_context = (
            lambda t, asset_type="stock": f"{_resolve(t, asset_type)}\n\n{evidence_context}"
        )
    final_state, raw_decision = graph.propagate(ticker.upper(), trading_date)
    normalized = normalize_tradingagents_decision(raw_decision)
    safe_state = _json_safe(final_state)
    fields = parse_committee_fields(safe_state)
    return V3TradingAgentsDecision(
        ticker=ticker.upper(),
        trading_date=trading_date,
        decision=normalized,
        raw_decision_text=str(raw_decision),
        final_state=safe_state,
        llm_provider=provider,
        deep_model=str(graph_config.get("deep_think_llm") or ""),
        quick_model=str(graph_config.get("quick_think_llm") or ""),
        elapsed_seconds=round(time.monotonic() - start, 6),
        thesis=fields["thesis"],
        time_horizon=fields["time_horizon"],
        price_target=fields["price_target"],
        structured_fields_missing=fields["structured_fields_missing"],
    )


# The Portfolio Manager returns a typed schema that tradingagents renders to
# markdown with fixed headers (agents/schemas.py:_render_decision), so these
# headers are a renderer guarantee, not a hope that the model stays consistent.
# Coverage over 214 real rows: Rating/Investment Thesis/Time Horizon 100%,
# Price Target 56%.
_COMMITTEE_HEADERS = {
    "rating": "Rating",
    "thesis": "Investment Thesis",
    "price_target": "Price Target",
    "time_horizon": "Time Horizon",
}
# Present in spec §12 but absent from the vendored schema — there is no source
# for them, so they are reported missing rather than silently defaulted.
_UNAVAILABLE_COMMITTEE_FIELDS = ("falsifier", "confidence")


def parse_committee_fields(final_state: Any) -> dict[str, Any]:
    """Pull the structured decision fields out of the committee's markdown.

    Never raises: a parse failure degrades to empty strings and names what it
    could not find in `structured_fields_missing` (spec §2.3), because a
    formatting change upstream must not be able to block a decision.
    """
    text = ""
    if isinstance(final_state, dict):
        text = str(final_state.get("final_trade_decision") or "")
    fields: dict[str, Any] = {}
    missing: list[str] = []
    for name, header in _COMMITTEE_HEADERS.items():
        value = _section(text, header)
        fields[name] = value
        if not value:
            missing.append(name)
    missing.extend(_UNAVAILABLE_COMMITTEE_FIELDS)
    fields["structured_fields_missing"] = tuple(missing)
    return fields


def _section(text: str, header: str) -> str:
    """Body of one `**Header**: ...` block, stopping at the next bold header."""
    marker = f"**{header}**:"
    start = text.find(marker)
    if start < 0:
        return ""
    body = text[start + len(marker) :]
    end = body.find("**")
    if end >= 0:
        body = body[:end]
    return " ".join(body.split())


def normalize_tradingagents_decision(raw_decision: Any) -> str:
    signal = str(raw_decision or "").strip().lower()
    if signal in _BUY_SIGNALS:
        return "BUY"
    if signal in _HOLD_SIGNALS:
        return "HOLD"
    if signal in _SELL_SIGNALS:
        return "SELL"
    raise ValueError(f"Unsupported TradingAgents decision: {raw_decision!r}")


def _require_provider_key(provider: str) -> None:
    key_env = _PROVIDER_KEY_ENV.get(provider)
    if key_env and not os.getenv(key_env):
        raise RuntimeError(f"{key_env} is required for TradingAgents provider {provider!r}")


def _load_tradingagents_runtime() -> _TradingAgentsRuntime:
    try:
        from tradingagents.default_config import DEFAULT_CONFIG
        from tradingagents.graph.trading_graph import TradingAgentsGraph
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "TradingAgents package is not installed; install the optional "
            "v3-tradingagents dependency."
        ) from exc
    return _TradingAgentsRuntime(
        graph_cls=TradingAgentsGraph,
        default_config=dict(DEFAULT_CONFIG),
    )


def _tradingagents_config(
    default_config: dict[str, Any],
    lane_config: V3TradingAgentsConfig,
    *,
    provider: str,
) -> dict[str, Any]:
    state_dir = Path(os.getenv("MYPEICE_V3_TA_STATE_DIR", str(_DEFAULT_TA_STATE_DIR)))
    ta_config = dict(default_config)
    data_vendors = dict(ta_config.get("data_vendors") or {})
    data_vendors.update(
        {
            "core_stock_apis": V3_TA_DATA_VENDORS,
            "technical_indicators": V3_TA_INDICATOR_VENDORS,
            "fundamental_data": V3_TA_DATA_VENDORS,
            "news_data": V3_TA_DATA_VENDORS,
        }
    )
    ta_config["data_vendors"] = data_vendors
    ta_config.update(
        {
            "llm_provider": provider,
            "max_debate_rounds": lane_config.max_debate_rounds,
            "max_risk_discuss_rounds": lane_config.max_risk_discuss_rounds,
            "checkpoint_enabled": False,
            "results_dir": str(state_dir / "logs"),
            "data_cache_dir": str(state_dir / "cache"),
            "memory_log_path": str(state_dir / "memory" / "trading_memory.md"),
        }
    )
    if lane_config.deep_model:
        ta_config["deep_think_llm"] = lane_config.deep_model
    if lane_config.quick_model:
        ta_config["quick_think_llm"] = lane_config.quick_model
    if lane_config.backend_url:
        ta_config["backend_url"] = lane_config.backend_url
    if lane_config.openai_reasoning_effort:
        ta_config["openai_reasoning_effort"] = lane_config.openai_reasoning_effort
    return ta_config


def _selected_analysts_tuple(raw: str) -> tuple[str, ...]:
    analysts = tuple(item.strip().lower() for item in str(raw or "").split(",") if item.strip())
    return analysts or ("market", "news", "fundamentals")


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))
