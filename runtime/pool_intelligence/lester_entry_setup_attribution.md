# Lester Entry Setup Attribution

- Generated: `2026-06-17T06:07:33.395662+00:00`
- Replay root: `/Users/simonwang/Desktop/MYPEICE/runtime/lester_engine_backtests/20260505_around10_to_20260616_30m_vwap_only_ts21`
- Prices: `/Users/simonwang/Desktop/MYPEICE/runtime/core_extended_split_2024_2026/core_universe_2024_2026_daily_prices.csv`
- Episodes: `374`
- Price coverage: `232 covered / `142` missing

## By Config

| Label | N | Pnl | Avg PnL | Win | Hard Stop | Avg 21d | MAE 21d | Covered |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `cap6_current_default` | 168 | +5350.1 | +31.8 | 48.8% | 39.3% | +16.05% | -18.59% | 103 |
| `cap4_gross060` | 123 | +2022.6 | +16.4 | 41.5% | 37.4% | +20.14% | -14.97% | 79 |
| `cap3_gross045` | 83 | +6773.0 | +81.6 | 57.8% | 31.3% | n/a | n/a | 50 |

## By Setup Label

| Label | N | Pnl | Avg PnL | Win | Hard Stop | Avg 21d | MAE 21d | Covered |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `PRICE_MISSING` | 142 | -7493.5 | -52.8 | 28.9% | 46.5% | n/a | n/a | 0 |
| `NOT_SCORED` | 135 | +9714.3 | +72.0 | 62.2% | 25.2% | +16.73% | -17.98% | 135 |
| `EXTENDED` | 97 | +11924.9 | +122.9 | 57.7% | 39.2% | n/a | n/a | 97 |

## Config x Setup Label

| Label | N | Pnl | Avg PnL | Win | Hard Stop | Avg 21d | MAE 21d | Covered |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `cap6_current_default|PRICE_MISSING` | 65 | -3419.9 | -52.6 | 26.2% | 40.0% | n/a | n/a | 0 |
| `cap6_current_default|NOT_SCORED` | 62 | +4911.7 | +79.2 | 67.7% | 27.4% | +16.05% | -18.59% | 62 |
| `cap4_gross060|PRICE_MISSING` | 44 | -3602.8 | -81.9 | 20.4% | 52.3% | n/a | n/a | 0 |
| `cap4_gross060|NOT_SCORED` | 42 | +1838.2 | +43.8 | 52.4% | 28.6% | +20.14% | -14.97% | 42 |
| `cap6_current_default|EXTENDED` | 41 | +3858.2 | +94.1 | 56.1% | 56.1% | n/a | n/a | 41 |
| `cap4_gross060|EXTENDED` | 37 | +3787.2 | +102.4 | 54.0% | 29.7% | n/a | n/a | 37 |
| `cap3_gross045|PRICE_MISSING` | 33 | -470.8 | -14.3 | 45.5% | 51.5% | n/a | n/a | 0 |
| `cap3_gross045|NOT_SCORED` | 31 | +2964.3 | +95.6 | 64.5% | 16.1% | n/a | n/a | 31 |
| `cap3_gross045|EXTENDED` | 19 | +4279.5 | +225.2 | 68.4% | 21.1% | n/a | n/a | 19 |

## Stage x Setup Label

| Label | N | Pnl | Avg PnL | Win | Hard Stop | Avg 21d | MAE 21d | Covered |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `PRICE_MISSING|PRICE_MISSING` | 142 | -7493.5 | -52.8 | 28.9% | 46.5% | n/a | n/a | 0 |
| `STAGE_2_ADVANCE|EXTENDED` | 97 | +11924.9 | +122.9 | 57.7% | 39.2% | n/a | n/a | 97 |
| `STAGE_3_TOP|NOT_SCORED` | 75 | +9636.2 | +128.5 | 85.3% | 16.0% | +16.73% | -17.98% | 75 |
| `STAGE_4_DECLINE|NOT_SCORED` | 60 | +78.0 | +1.3 | 33.3% | 36.7% | n/a | n/a | 60 |

## Methodology

- One row per ticker position episode inside each replay report, anchored on the first BUY for that ticker.
- realized_pnl is the sum of SELL rows for the ticker in that replay report; open residuals are not allocated as realized PnL.
- Stage and setup label are recomputed with daily rows at or before the first entry date.
- The local daily price panel has 48 stocks plus QQQ; missing tickers are labeled PRICE_MISSING and excluded from forward-return averages.
- Observation-only attribution; no selector, sizing, or execution behavior changed.
