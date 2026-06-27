# Optimization Algorithm Research Notes

## Objective
Improve the Calculation and Deduction Agent so it can recommend money distribution and actions using a robust, explainable optimization process rather than a simple fixed-weight gap rule.

## Research Summary

### 1. Mean-Variance Optimization Is The Base, But Not Enough
Markowitz portfolio selection is the classic starting point: estimate expected returns, variance, and covariance, then choose a portfolio on the risk-return tradeoff. This is useful as the mathematical foundation, but for a small personal concentrated AI/tech portfolio it is fragile because expected returns are noisy and unconstrained optimizers can produce extreme weights.

Practical conclusion:
- Use mean-variance only with strong constraints.
- Do not trust pure historical mean return as the main expected-return input.
- Add max position size, min/max ticker weights, no shorting, cash cap, and turnover limits.

### 2. Covariance Estimation Matters
Ledoit-Wolf covariance shrinkage is important because sample covariance matrices contain estimation error that gets amplified by optimizers. PyPortfolioOpt also recommends shrinkage methods for practical portfolio risk models.

Practical conclusion:
- Use Ledoit-Wolf shrinkage instead of raw sample covariance when enough price history exists.
- Fall back to simple target weights when history is insufficient.

### 3. HRP Is A Good Robust Baseline
Hierarchical Risk Parity (HRP), introduced by Lopez de Prado, is designed to reduce instability and concentration issues in quadratic optimizers. It does not require covariance matrix inversion, so it is safer when the portfolio has few names or high correlations.

Practical conclusion:
- Use HRP as the default robust allocation engine for risk-balanced weights.
- Compare HRP weights against Simon's strategic target weights.
- Use HRP as a sanity check before any aggressive buy recommendation.

### 4. Black-Litterman Is Best For Research-Agent Views
Black-Litterman combines a prior allocation with investor or model views. This is a good fit for the three-agent system because Research Agent can create views such as "NVDA expected return is above QQQ by X%" with confidence levels, while Black-Litterman prevents one noisy headline from dominating the portfolio.

Practical conclusion:
- Do not directly convert news sentiment into buy/sell.
- Convert research output into soft views with confidence.
- Use Black-Litterman posterior returns as input to constrained optimization.

### 5. CVaR Is Useful Later For Drawdown/Tail Risk
Conditional Value at Risk optimization focuses on downside tail losses. This is attractive for a portfolio that can face 30-40% drawdowns, but it requires more data and heavier optimization.

Practical conclusion:
- Keep CVaR as Phase 3, after baseline HRP and Black-Litterman are working.
- Use it when Simon asks for drawdown-aware allocation or worst-case loss control.

## Recommended Algorithm Roadmap

### Phase A: Current Reliable Baseline
Already implemented:
- Live portfolio value.
- Fixed strategic target weights.
- Cash-capped deployment plan.
- Concentration risk flags.

Needed improvements:
- Include current prices for missing target tickers, so estimated shares are available even if the ticker is not already held.
- Add explicit constraints: max single-stock weight, max sector weight, minimum cash reserve.

### Phase B: Robust Risk-Aware Optimizer
Implement:
- Fetch 1-3 years of daily adjusted prices for target tickers.
- Calculate returns.
- Estimate covariance with Ledoit-Wolf shrinkage.
- Produce HRP/risk-parity weights.
- Blend strategic weights and HRP weights:
  - 70% strategic target
  - 30% HRP risk-balanced target

Why this order:
- More stable than pure mean-variance.
- Explainable to Simon.
- Does not need analyst expected-return forecasts.

### Phase C: Research-Aware Optimizer
Implement:
- Research Agent creates ticker views:
  - bullish: expected return premium
  - bearish: expected return discount
  - neutral: no active view
- Confidence is based on source count, analyst target dispersion, recency, and agreement.
- Use Black-Litterman to combine market/strategic prior with these views.
- Run constrained optimization on posterior returns.

### Phase D: Drawdown-Aware Optimizer
Implement:
- CVaR or max drawdown stress tests.
- Scenario analysis for AI/semiconductor crash, rate shock, broad market correction.
- Recommend slower DCA if downside risk is above threshold.

## First Implementation Target
The next code step should be Phase B:

1. Add `OptimizationService`.
2. Add price-history retrieval for target tickers.
3. Add covariance/risk calculations.
4. Add a risk-aware allocation endpoint.
5. Update Coordinator Agent so "best allocation" uses:
   - current portfolio
   - live prices
   - cash available
   - strategic target weights
   - risk-aware weights
   - concentration flags

## Sources
- Markowitz, "Portfolio Selection", Journal of Finance, 1952.
- Black-Litterman model documentation and formulation in PyPortfolioOpt.
- Lopez de Prado, "Building Diversified Portfolios that Outperform Out-of-Sample", 2016.
- Ledoit and Wolf, improved covariance estimation research.
- PyPortfolioOpt risk model documentation.
- CVXPY and CVXPortfolio documentation for future constrained optimization.
