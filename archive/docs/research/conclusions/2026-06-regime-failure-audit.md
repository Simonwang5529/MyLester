# 2026-06 Regime Failure Audit Conclusion

## Purpose
- Identify dominant failure path after factor activation and alpha checks.

## Evidence
- Source reports:
  - `regime_bucket_report.json`
  - `minimal_vs_current_regime_report.json`
  - `universe_sector_attribution.json`
  - `theme_decay_report.json`
- Data window: `2024-06-01 to 2026-06-08`.

## Findings
- B1 (2024-06-01 -> 2024-11-01): CURRENT_COMPOSITE weak (12th percentile), Minimal stronger.
- B2 (2024-11-01 -> 2025-04-01): Current wins (94th percentile), Minimal falls to 88th.
- B3 (2025-04-01 -> 2025-10-01): both weak; Current slight edge.
- B4 (2025-10-01 -> 2026-07-01): Minimal dominates (97th vs 54th for Current).
- Theme decay signals are concentrated in Quantum/Nuclear names (`QBTS`, `RGTI`, `IONQ`, `OKLO`, `PLTR`, `APP`, `CRDO`).

## Decision
- Root-cause priority is now clear: **universe/theme management**, not ranking-logic optimization.
- Current and Minimal behavior both inherit this upstream universe failure when themes become stale.
