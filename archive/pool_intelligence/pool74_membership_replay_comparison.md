# Pool74 Membership Replay Comparison

- generated_at: 2026-06-24
- requested_window: 2026-01-02 to 2026-06-22
- evidence_grade: membership_timeline_reconstruction_not_true_pit_universe

## Membership Timeline

| Mode | Active on 2026-01-02 | Active on 2026-06-22 | Interpretation |
|---|---:|---:|---|
| current_pool_all_dates | 73 | 74 | Current 74 pool projected backward once a ticker has price data. Highest survivorship risk. |
| price_listed | 73 | 74 | Current 74 pool active only from first available price bar. Still current-pool hindsight. |
| pit_confirmed | 0 | 73 | Only active after appearing in locally persisted PIT selector artifacts. Cleanest local evidence, but starts on 2026-05-01. |

## Phase13 Execution Replay

Both runs use setup-first selection artifacts fed through the existing Phase13 artifact shadow replay execution layer with `--use-lester-live-profile`. They do not change broker/order behavior.

| Membership mode | Selector snapshots | Candidate rows | Total return | Final equity | Max drawdown | Trades opened | Win rate | Profit factor | Avg hold |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| price_listed | 117 | 8,547 | 29.12% | 12912.29 | -11.35% | 18 | 80.00% | 7.4650 | 15.17 |
| pit_confirmed | 35 | 2,525 | 17.15% | 11715.38 | -6.54% | 7 | 80.00% | 14.9616 | 9.70 |

## Honest Interpretation

- `price_listed` answers the user's requested 2026-01-02-to-now window, but it is still a reconstructed current-pool replay, not proof that Lester knew this 74-name pool on 2026-01-02.
- `pit_confirmed` is more honest point-in-time membership evidence, but it shrinks the test to 2026-05-01 onward because local PIT artifacts do not confirm the 74-name pool before that date.
- Neither run reconstructs historical news, thesis, discovery provenance, or the true scorecard rows from January.
- These are execution-layer compatibility and sensitivity checks, not promotion-grade same-pipeline selector evidence.

## Artifacts

- membership timeline: `runtime/pool_intelligence/pool74_membership_timeline.json`
- price_listed selector report: `runtime/shadow_live/phase13_setup_first_fresh_pool74_price_listed_20260102_20260622/setup_first_selector_challenger_report.json`
- price_listed replay report: `runtime/shadow_live/phase13_setup_first_fresh_pool74_price_listed_20260102_20260622/artifact_shadow_replay/phase13_artifact_shadow_replay_report.json`
- pit_confirmed selector report: `runtime/shadow_live/phase13_setup_first_fresh_pool74_pit_confirmed_20260102_20260622/setup_first_selector_challenger_report.json`
- pit_confirmed replay report: `runtime/shadow_live/phase13_setup_first_fresh_pool74_pit_confirmed_20260102_20260622/artifact_shadow_replay/phase13_artifact_shadow_replay_report.json`
