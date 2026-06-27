# Lester Entry Setup Attribution

- Generated: `2026-06-17T06:20:07.548309+00:00`
- Replay root: `/Users/simonwang/Desktop/MYPEICE/runtime/lester_engine_backtests/20260505_around10_to_20260616_30m_vwap_only_ts21`
- Prices: `runtime/pool_intelligence/pool74_daily_prices_2024_2026.csv`
- Episodes: `374`
- Unique entries: `49`
- Price coverage: `374 covered / `0` missing

## By Config

| Label | N | Pnl | Avg PnL | Win | Hard Stop | Avg 21d | MAE 21d | Covered |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `cap6_current_default` | 168 | +5350.1 | +31.8 | 48.8% | 39.3% | +12.97% | -12.09% | 168 |
| `cap4_gross060` | 123 | +2022.6 | +16.4 | 41.5% | 37.4% | +15.30% | -11.75% | 123 |
| `cap3_gross045` | 83 | +6773.0 | +81.6 | 57.8% | 31.3% | +11.86% | -11.76% | 83 |

## By Setup Label

| Label | N | Pnl | Avg PnL | Win | Hard Stop | Avg 21d | MAE 21d | Covered |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `EXTENDED` | 184 | +4155.2 | +22.6 | 36.4% | 44.6% | +10.80% | -13.63% | 184 |
| `NOT_SCORED` | 168 | +13956.7 | +83.1 | 67.9% | 20.2% | +19.41% | -7.89% | 168 |
| `EARLY` | 22 | -3966.3 | -180.3 | 0.0% | 100.0% | n/a | n/a | 22 |

## Unique Entry x Setup Label

| Label | N | Pnl | Avg PnL | Win | Hard Stop | Avg 21d | MAE 21d | Covered |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `EXTENDED` | 27 | +688.6 | +25.5 | 40.7% | 40.7% | +14.34% | -11.33% | 27 |
| `NOT_SCORED` | 21 | +1582.4 | +75.4 | 61.9% | 28.6% | +17.52% | -10.40% | 21 |
| `EARLY` | 1 | -180.3 | -180.3 | 0.0% | 100.0% | n/a | n/a | 1 |

## Config x Setup Label

| Label | N | Pnl | Avg PnL | Win | Hard Stop | Avg 21d | MAE 21d | Covered |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `cap6_current_default|EXTENDED` | 83 | +519.6 | +6.3 | 32.5% | 47.0% | +10.69% | -13.13% | 83 |
| `cap6_current_default|NOT_SCORED` | 75 | +6633.4 | +88.4 | 73.3% | 22.7% | +16.81% | -10.35% | 75 |
| `cap4_gross060|EXTENDED` | 65 | +323.0 | +5.0 | 35.4% | 41.5% | +12.99% | -13.59% | 65 |
| `cap4_gross060|NOT_SCORED` | 51 | +2961.7 | +58.1 | 54.9% | 23.5% | +23.68% | -5.06% | 51 |
| `cap3_gross045|NOT_SCORED` | 42 | +4361.7 | +103.8 | 73.8% | 11.9% | +22.30% | -3.99% | 42 |
| `cap3_gross045|EXTENDED` | 36 | +3312.7 | +92.0 | 47.2% | 44.4% | +8.23% | -14.47% | 36 |
| `cap6_current_default|EARLY` | 10 | -1802.9 | -180.3 | 0.0% | 100.0% | n/a | n/a | 10 |
| `cap4_gross060|EARLY` | 7 | -1262.0 | -180.3 | 0.0% | 100.0% | n/a | n/a | 7 |
| `cap3_gross045|EARLY` | 5 | -901.4 | -180.3 | 0.0% | 100.0% | n/a | n/a | 5 |

## Stage x Setup Label

| Label | N | Pnl | Avg PnL | Win | Hard Stop | Avg 21d | MAE 21d | Covered |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `STAGE_2_ADVANCE|EXTENDED` | 184 | +4155.2 | +22.6 | 36.4% | 44.6% | +10.80% | -13.63% | 184 |
| `STAGE_3_TOP|NOT_SCORED` | 105 | +13878.7 | +132.2 | 89.5% | 11.4% | +19.41% | -7.89% | 105 |
| `STAGE_4_DECLINE|NOT_SCORED` | 63 | +78.0 | +1.2 | 31.8% | 34.9% | n/a | n/a | 63 |
| `STAGE_2_ADVANCE|EARLY` | 22 | -3966.3 | -180.3 | 0.0% | 100.0% | n/a | n/a | 22 |

## Unique Entry x Stage x Setup Label

| Label | N | Pnl | Avg PnL | Win | Hard Stop | Avg 21d | MAE 21d | Covered |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `STAGE_2_ADVANCE|EXTENDED` | 27 | +688.6 | +25.5 | 40.7% | 40.7% | +14.34% | -11.33% | 27 |
| `STAGE_3_TOP|NOT_SCORED` | 15 | +1317.3 | +87.8 | 73.3% | 33.3% | +17.52% | -10.40% | 15 |
| `STAGE_4_DECLINE|NOT_SCORED` | 6 | +265.2 | +44.2 | 33.3% | 16.7% | n/a | n/a | 6 |
| `STAGE_2_ADVANCE|EARLY` | 1 | -180.3 | -180.3 | 0.0% | 100.0% | n/a | n/a | 1 |

## Methodology

- One row per ticker position episode inside each replay report, anchored on the first BUY for that ticker.
- Unique-entry summaries collapse repeated replay windows/configs by ticker plus entry date; they are signal diagnostics, not portfolio PnL.
- realized_pnl is the sum of SELL rows for the ticker in that replay report; open residuals are not allocated as realized PnL.
- Stage and setup label are recomputed with daily rows at or before the first entry date.
- The local daily price panel has 74 stocks plus QQQ; missing tickers are labeled PRICE_MISSING and excluded from forward-return averages.
- Observation-only attribution; no selector, sizing, or execution behavior changed.
