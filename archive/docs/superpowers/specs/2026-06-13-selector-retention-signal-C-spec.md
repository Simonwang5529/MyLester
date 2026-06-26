# C: Selector Retention Signal — Requirements Spec

**Date:** 2026-06-13
**Status:** Requirements (pre-design)
**Scope:** A forward-predictive signal for the held-position **retention review** (and,
secondarily, entry). Does NOT change the shadow base config (ts14) until validated.
**Depends on:** the clean `--trade-start` methodology and frontier study in
`docs/superpowers/runbooks/2026-06-13-entry-window-sensitivity-sweep.md`.

---

## 1. Why C exists (the wall every execution lever hit)

Across 6 execution/allocation configs (ts14, score-rank, score-SH, slot_replacement,
D1, D2), all outcomes land on **one risk/return frontier**:

- **The edge is concentrated in a few winners that are unpredictable AT ENTRY.** On the
  clean canonical sweep, `CLS` had the **highest** short_horizon (86.86) and **lost**
  (−$176); `MRVL` (85.08) **won** (+$698). At entry they are indistinguishable on every
  available feature.
- corr(selector `rank`, realized PnL) = **−0.15**; corr(`short_horizon`, realized PnL) =
  **+0.42** (n=19, weak). `rank1-3` had the **worst** win rate (36% vs 75% for rank4-8) —
  the selector's "what's hot now" ranking is mis-signed for forward profit.

No prioritization or sizing lever breaks the frontier, because they all assume we can
pick winners at entry, which we cannot.

## 2. The reframe (what C actually is)

The strategy already **rides winners and cuts losers** implicitly: at the validated base
(`--time-stop-days 14`), the holding-horizon curve is monotonic and strong, and average
hold is **9.9 days, not 14** — losers exit early (hard-stop/trail), only runners reach
the 14d cap:

| time-stop | mean | worst | best | position-PF | mean dd | avg hold |
|----------:|-----:|------:|-----:|------------:|--------:|---------:|
| 5  | **−1.54%** | −2.90% | +0.31% | 0.83 | −8.71% | 5.5d |
| 10 | +0.15% | −4.60% | +4.97% | 1.04 | −7.75% | 8.8d |
| 14 | **+5.54%** | +0.14% | +10.83% | **1.38** | −7.09% | 9.9d |

A fixed short hold (ts5) is a **net loser** — the edge is entirely in the long runners.

**Key insight — the retention review has more information than the entry decision.**
At entry CLS ≈ MRVL. By day 5, MRVL has climbed and CLS has stalled — now they are
separable, using **realized price action since entry** that the entry decision never had.

Therefore **C is primarily a retention/re-evaluation signal**, not an entry oracle:

- **Entry:** stays deliberately weak (we accept we cannot pick at entry). Loose is fine.
- **Retention review (every ~3 trading days):** for each held position, predict whether
  it will keep working over the **next ~5 trading days**, using since-entry behavior.
  Keep if yes, exit if no.
- **14d time-stop:** unchanged backstop. Runners survive by passing successive reviews.

This makes C's prediction target **~5-day forward return at each review**, which is far
more tractable than "predict the 14-day-from-entry winner."

## 3. Where C plugs in (existing hook)

The retention review already exists and is where C replaces the signal:

- `scripts/run_phase13_artifact_shadow_replay.py:_lifecycle_review_exit_candidates`
  (`review_days=3`) re-checks each held position against the selector every 3 trading
  days and exits when it drops from the daily top set **and** `short_horizon` downgrades.
- The exit machinery (`ExitEngine`: hard-stop, profit-trim, trailing, time-stop) is the
  fast loser-cut and is **unchanged**.

C replaces the **signal used in that 3-day retention review** (today `short_horizon`,
which does not predict forward return) with a signal that does. The same signal may
optionally inform entry, but entry is not where C earns its keep.

## 4. Requirements (acceptance criteria for any C signal)

A candidate retention signal `S(ticker, as_of)` must satisfy ALL of:

1. **Point-in-time, no look-ahead.** Computable at the review bar from data available
   then (including since-entry price/volume action). Any future leakage disqualifies it.
2. **Predictive of ~5d forward realized return at the review point**, materially beating
   the current baselines: corr(S, 5d-forward PnL) must exceed **+0.42** (the
   `short_horizon` baseline) and be stable, not a single-window artifact.
3. **Correctly ordered at the decision margin.** Higher `S` → higher keep-value (win rate
   / forward return), especially among held positions near a keep/exit boundary. Must
   **not** reproduce the current inversion (top bucket worst).
4. **Out-of-sample validated.** All current numbers come from **n=19 trades, one ~6-week
   window**. A candidate must hold up across **multiple windows / more trades** before
   acceptance — no fitting to the MRVL-vs-CLS episode.
5. **Warmup-bounded / start-date-stable.** No long trailing-window feature that
   reintroduces the boot-day warmup artifact (the 05-08…05-13 contamination is the
   cautionary tale). Bounded, short, or explicitly seeded warmup only.

## 5. How we know C succeeded (verification)

Re-run the **same clean `--trade-start` sweep** (single canonical artifact, 5 starts,
`per_ticker_3d + orb_vwap + time-stop-days 14`) with the C retention signal wired into
the 3-day review:

- **Primary:** the **ts14 (cap3) start-date spread collapses** — mean stays high AND the
  +0.14%…+10.83% band narrows. That is the frontier breaking: the held names are reliably
  the ones that keep working, regardless of boot day.
- **Secondary:** mean return up vs ts14 baseline (+5.54%), position-PF up (vs 1.38),
  portfolio max DD not worse, opened-trade count not inflated.
- **Negative control:** if the C signal does not beat `short_horizon` out-of-sample,
  reject it. Do not ship a signal that only explains this window.

## 6. First candidate signals to test (hypotheses, not claims)

Ranked by how directly they exploit "the review has since-entry information":

1. **Trend-persistence since entry** — is the position making higher highs / holding above
   a short MA / above entry VWAP at the review? (Directly separates day-5 MRVL from day-5
   CLS.)
2. **5d-forward re-score** — re-run the selector's scoring but targeted at a 5d-forward
   objective instead of 1-3d, evaluated at the review with current data.
3. **Relative strength vs index/sector over the holding window so far** (is it still
   leading?).
4. **Pullback/recovery quality** — depth and recovery of intra-hold drawdowns.
5. **Volume confirmation persistence** — is participation sustaining or fading?

Each is gated by Section 4 (point-in-time, beat +0.42, ordered, OOS, warmup-bounded).

## 7. Scope / non-goals

- **Do not** change the shadow base (ts14) until a C signal passes Section 5.
- **Do not** pursue entry-side prediction as the primary lever (proven near-impossible
  at entry; C lives in retention).
- **Do not** revisit cap/sizing/exposure/score/slot_replacement — all shown to sit on the
  frontier (see runbook); C is the only path off it.
- **Honest prior:** C is a research bet. It is possible **no** point-in-time signal
  meaningfully predicts forward outcome even at the review. If C fails OOS, the fallback
  is to accept the frontier and run ts14 (or D1 for robustness) as-is.

## 8. Methodology (non-negotiable)

- All experiments on the **clean canonical + `--trade-start`** setup (never the 5 separate
  warmup-contaminated backfills).
- Report `position_profit_factor` / `dollar_profit_factor`, never the legacy
  `profit_factor`.
- 30m history for the early window is fetchable at replay time
  (`missing_quote_rows=0`); the canonical = `phase13_top15_candidate_window_backfill_formal_20260429_20260612`.
