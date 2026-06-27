# Pool Equal-Weight Buy-Hold Baseline

**Role:** north-star benchmark — the naive 'own the declared pool' experience that any timing/risk overlay must beat on risk-adjusted terms.

**Honest limits:** conditional benchmark on TODAY's declared pool (survivorship/lookahead present); split-adjusted close, price-return only (dividends ignored); NOT an unbiased historical alpha claim.

- window: `2024-01-02` -> `2026-06-16`
- tier filter: `all`
- included tickers: `69`
- excluded (no price at start): `['ALAB', 'TEM', 'SPCX', 'RBRK', 'RDDT']`

| metric | value |
|---|---:|
| total_return | 4.3091302784 |
| max_drawdown | -0.4247260295 |
| return_over_maxdd | 10.1456703352 |
| annualized_vol | 0.5263446241 |
| worst_1d | -0.1360342369 |
| worst_5d | -0.22617033913956763 |
| n_days / exposure_days | 616 |
