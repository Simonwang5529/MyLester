# tradingagents_swing — vendored fork of TauricResearch/TradingAgents

- Upstream: https://github.com/TauricResearch/TradingAgents
- Vendored commit: `5a3d1b51d339202d03c4b57c1a1012f69376495f` (same pin as the
  `v3-tradingagents` extra in pyproject.toml)
- License: upstream Apache-2.0 (see upstream repo)
- Purpose: the swing lane's committee (`v3_swing_committee_v1`). The original
  `site-packages/tradingagents` stays untouched and serves the long-horizon lane.
- Design: docs/swing_agent_architecture_audit.md §8

Namespace isolation (M0):

- All internal imports rewritten `tradingagents.` → `v3.vendor.tradingagents_swing.`
- Env vars renamed `TRADINGAGENTS_*` → `TRADINGAGENTS_SWING_*` (default_config.py)
- State home moved `~/.tradingagents` → `~/.tradingagents_swing`

Module filenames and factory names are KEPT (`market_analyst.py` /
`create_market_analyst`, ...) — only node labels, prompts, schemas and report
keys change. This keeps the `agents/__init__.py` / `setup.py` import surface
identical to upstream.

Locally modified files (beyond the mechanical import rewrite):

- `default_config.py` — env prefix + home dir + `swing` limits block
- `agents/utils/agent_states.py` — packet / portfolio_context / renamed reports / swing artifacts (M1)
- `agents/schemas.py` — appended SwingResearchVerdict / SwingTradePlan / SwingDecision + renderers (M1)
- `agents/utils/structured.py` — appended `invoke_structured_with_payload` (M1)
- `agents/utils/packet_context.py` — NEW: packet → prompt fact sheet renderer (M1)
- `graph/analyst_execution.py` — swing node specs, optional tool/clear nodes (M1)
- `graph/conditional_logic.py` — only the news tool conditional survives (M1)
- `graph/setup.py` — swing topology + SwingSafetyGate node (M1)
- `graph/propagation.py` — packet / portfolio_context in initial state (M1)
- `graph/trading_graph.py` — news-only tool node, propagate(packet=...), swing log fields (M1);
  `resolve_llm_slots` + `deep_llm_provider` mixed-provider deep seat (deep slot may run a
  different provider; shared backend_url deliberately NOT forwarded across providers)
- `graph/safety_gate.py` — NEW: thin deterministic SwingSafetyGate (M5)
- `reporting.py` — renamed report keys
- `agents/analysts/*` — swing analyst rewrites; `social_media_analyst.py` shim removed (M2)
- `agents/researchers/*` — swing bull/bear prompts (M3)
- `agents/managers/research_manager.py` — SwingResearchVerdict (M3)
- `agents/trader/trader.py` — Swing Trader + SwingTradePlan (M4)
- `agents/risk_mgmt/*` — swing risk prompts (M4)
- `agents/managers/portfolio_manager.py` — SwingDecision + parsed payload (M5)
- `llm_clients/model_catalog.py` — openai list refreshed to the GPT-5.6 family;
  `gpt-5.5-pro` dropped because it 404s on v1/chat/completions (2026-07-30)

No vendor-sync tooling in V1; upgrades are manual against the pinned SHA.
