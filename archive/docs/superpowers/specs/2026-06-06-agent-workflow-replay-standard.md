# Agent Workflow Replay Standard

This is the required standard for future MYPEICE investment-agent experiments.
Signal backtests are allowed only as low-level diagnostics. The default question
is no longer "does this strategy make money?" The default question is:

- Which agent layer makes money?
- Which agent layer loses money?
- Which layer turns upstream alpha into portfolio loss?

## Required Flow

1. Historical World Replay
   - Replay each historical date using only data visible on or before that date.
   - Inputs: news, SEC, price, macro, and world events.
   - Output a `world_snapshot`, for example `market_regime` and `strongest_sector`.
   - Never use future news, future prices, future filings, or later model state.

2. World Model Layer
   - Record Risk On, Neutral, and Risk Off classifications.
   - Measure future 5D, 10D, and 20D outcomes.
   - Report both accuracy and regime alpha. A hit rate alone is insufficient.

3. Rotation Layer
   - Record sector/style rotation, for example AI to Defense or Defense to Software.
   - Measure 5D, 10D, and 20D rotation alpha.

4. Opportunity Layer
   - Save daily Top1, Top3, Top5, and Top10 candidates.
   - Measure Top1, Top3, Top5, and Top10 alpha.
   - Ranking is healthy only when the higher ranks outperform lower ranks.

5. Deployment Layer
   - Simulate Probe, Deploy, Hold, and Reduce decisions.
   - Do not buy every candidate.
   - Reuse production deployment logic, including risk budget, exposure caps, and
     capital preservation rules.

6. Portfolio Layer
   - Maintain real portfolio state: cash, positions, adds, reductions, and exits.
   - A portfolio replay is not a collection of independent trades.
   - Baseline and test variants must each use independent state trees.

7. Exit Layer
   - Use `ExitEngine`; do not hand-roll exit logic in the replay.
   - Include hard stop, trailing stop, market failure, thesis invalidation, and time stop.
   - Do not optimize exit in isolation when attribution shows the bottleneck is upstream
     portfolio construction or deployment.

8. Contribution Analysis
   - Report ticker-level PnL contribution.
   - Always include Top Winners and Top Losers.
   - Portfolio loss is not actionable without knowing which tickers caused it.

9. A/B Framework
   - Change only one variable per experiment.
   - Example: baseline with memory off versus test with memory on.
   - Keep news, world model, deployment, and exit fixed unless that is the tested variable.
   - Save every experiment result; do not cherry-pick the best run.

10. Failure Memory Audit
   - Do not stop at `blocked_count`.
   - For every blocked setup, record ticker, block reason, would-have entry date, and
     future 10D/20D alpha.
   - Report blocked alpha saved and blocked alpha lost so memory can be judged by evidence.

## Required Final Output

Every Agent Workflow Replay report should include:

- Regime: Risk On accuracy, Risk Off accuracy, and regime alpha.
- Rotation: 5D, 10D, and 20D alpha.
- Opportunity: Top1, Top3, Top5, and Top10 alpha.
- Deployment: deploy count, probe count, block count, and trade-level alpha.
- Portfolio: return, Sharpe, Sortino, and max drawdown.
- Contribution: top winners and top losers by PnL contribution.
- Audit: failure memory, risk budget, blocked alpha saved, and blocked alpha lost.

## Required Bias Controls

- Look-ahead bias: news timestamps must be before the decision and entry time.
- State reuse bug: baseline and test variants must not share cash, positions, or memory state.
- Survivorship bias: avoid using only today's surviving winners as the historical universe.
- Selection bias: preserve all experiment outputs, including failed or unattractive runs.

## Current Research Priority

The June 2026 replay results show that world model, rotation, opportunity ranking,
and replay integrity have started to work. The current bottleneck is that portfolio
construction and deployment are not retaining upstream alpha.

Priority order:

1. Portfolio construction.
2. Top1 / Top3 portfolio tests.
3. Contribution analysis.
4. Failure memory reconstruction.
5. Risk-off calibration.

Do not prioritize news collection, event collection, or thesis narrative until the
portfolio layer can preserve the alpha already visible in rotation and opportunity
ranking.
