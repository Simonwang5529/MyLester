# Tasks

## In Progress

- [ ] Setup family attribution: improve historical classifier coverage so artifacts contain `stage2_pullback`, `theme_rotation`, `extended_momentum_risk` beyond just `momentum_breakout` + `unclassified`

## Backlog

- [ ] Setup classifier: audit what fields are actually present in historical opportunity_state_snapshot artifacts and map them to setup subtypes
- [ ] Attribution power: reach n≥25 non-overlapping obs for `pit_confirmed selected_only 10D momentum_breakout` before drawing promotion conclusions
- [ ] Walk-forward validation: ATR proxy exit — only viable bucket is ATR, pp_conditioned is disqualified; needs walk-forward + negative cash yield check
- [ ] Price-listed survivorship: flag `price_listed` buckets in attribution report as survivorship-exposed; do not use as promotion evidence
- [ ] Dashboard: defer setup family dashboard surface until classifier produces meaningful multi-bucket attribution (not just momentum vs unclassified)

## Done

- [x] setup_family_attribution.py — observation-only attribution engine (5D/10D/21D, paired vs active pool, non-overlapping verdict)
- [x] build_setup_family_attribution.py — artifact generation script
- [x] test_setup_family_attribution.py — 25 tests passing
- [x] First attribution run: `pit_confirmed selected_only 10D momentum_breakout` mean +8.71% vs pool +3.40pp, n=9 underpowered
- [x] Identified: `price_listed all_candidates 21D momentum_breakout` shows powered_win (+1.40pp) but is survivorship-exposed
