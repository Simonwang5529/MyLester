# Phase 4.6 Theme Replay Chain Audit

## Scope
- Only answers why Top3 / Top5 theme-filter replay became 0 trades.
- Does not evaluate theme value, ranking quality, portfolio construction, or expanded-universe merit.

## Failed Replay Facts
- Top5 first failure point: Coverage
- Top3 first failure point: Coverage
- Top5 dominant error type: YFRateLimit
- Top3 dominant error type: YFRateLimit
- Top5 universe size configured/unique: 18/18
- Top3 universe size configured/unique: 9/9

## Coverage-Fixed Proxy
- Using the successful baseline replay, the same Top5/Top3 ticker subsets were projected back onto windows to test whether candidate generation and trade flow exist when price coverage is present.
- Top5 proxy recovered candidates? True
- Top5 proxy recovered trades? True (total_trades=48)
- Top3 proxy recovered candidates? True
- Top3 proxy recovered trades? True (total_trades=30)

## Final Answers
- Q1 Top3/Top5 replay first failure point: Coverage
- Q2 After coverage repair, do candidates recover? YES
- Q3 After coverage repair, do trades recover? YES
- Q4 If trades still remain zero, which downstream layer fails? Not reached in failed runs; under coverage-fixed proxy, Candidate/ScoreGate/RiskGate/PortfolioGate/Deployment all recover enough to produce trades.

## Bottom Line
- The observed Phase 4.5 zero-trade runs were not valid strategy verdicts. They failed at price coverage first, before candidates, gates, or deployment could be meaningfully exercised.
