# Known Findings (2026-06)

## 1) Ranking default behavior
- **Production default is unchanged**; NEXTGEN remains the production mode in `portfolio_construction.py`.
- `CURRENT_COMPOSITE` is preserved as a research baseline.
- `MINIMAL_COMPOSITE` is registered for research only and should stay non-default.

## 2) System bottleneck priority
- Factor deadlock is resolved.
- Current composite alpha still underperforms null-gate in all tested windows.
- MINIMAL_COMPOSITE improves short-window performance but lacks long-window stability.
- Regime-level and sector-level audits indicate theme decay / stale universe selection is the binding constraint.

## 3) Evidence-backed next action
- Start with `PHASE_5_UNIVERSE_REBUILD`.
- Focus on theme discovery and rotation, especially quantum/nuclear decay in B4.
- Keep production behavior unchanged until universe rebuild passes full suite criteria.
