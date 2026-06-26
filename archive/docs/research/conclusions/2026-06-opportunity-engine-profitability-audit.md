# Opportunity Engine Profitability Audit

## Verdict
- Status: `NO_GO`
- Reason: Ranking causality still fails, so the full engine is not yet deployable as proven alpha.

## What The Current Engine Looks Like
- Universe is split into Core and Extended coverage.
- Discovery remains broad; execution remains narrow.
- The full chain is still discovery -> aggregation -> risk -> execution -> shadow/paper -> forward validation.

## Evidence
- Phase 8 top1 3D alpha: `0.026821` on `496` samples
- Phase 8 top3 3D alpha: `0.015739` on `1359` samples
- Phase 10 baseline 3D alpha: `0.011412`
- Phase 10 followthrough-only-add 3D alpha: `0.015325`
- Phase 11 protocol-adjusted 3D alpha: `0.021658`
- Phase 12E top3_2pct total return: `0.259599`
- Phase 75 ranking verdict: `FAIL`
- Phase 75 selected-vs-nonselected 20D spread: `0.108688`
- Phase 75 selected sample size: `241`
- Phase 75 mean rank IC 20D: `-0.058513`

## Interpretation
- Discovery/selection layers show positive evidence.
- Protocol layers improve the loss profile and alpha retention.
- The ranking layer is still not cleanly deployable because rank IC is negative and the ranking causality audit fails.
- That means the current engine is promising, but not yet a proven production alpha system.