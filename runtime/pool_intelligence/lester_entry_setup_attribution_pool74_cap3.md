# Lester Entry Setup Attribution

- Generated: `2026-06-17T06:20:06.643379+00:00`
- Replay root: `/Users/simonwang/Desktop/MYPEICE/runtime/lester_engine_backtests/20260505_around10_to_20260616_30m_vwap_only_ts21`
- Prices: `runtime/pool_intelligence/pool74_daily_prices_2024_2026.csv`
- Episodes: `83`
- Unique entries: `24`
- Price coverage: `83 covered / `0` missing

## By Config

| Label | N | Pnl | Avg PnL | Win | Hard Stop | Avg 21d | MAE 21d | Covered |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `cap3_gross045` | 83 | +6773.0 | +81.6 | 57.8% | 31.3% | +11.86% | -11.76% | 83 |

## By Setup Label

| Label | N | Pnl | Avg PnL | Win | Hard Stop | Avg 21d | MAE 21d | Covered |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `NOT_SCORED` | 42 | +4361.7 | +103.8 | 73.8% | 11.9% | +22.30% | -3.99% | 42 |
| `EXTENDED` | 36 | +3312.7 | +92.0 | 47.2% | 44.4% | +8.23% | -14.47% | 36 |
| `EARLY` | 5 | -901.4 | -180.3 | 0.0% | 100.0% | n/a | n/a | 5 |

## Unique Entry x Setup Label

| Label | N | Pnl | Avg PnL | Win | Hard Stop | Avg 21d | MAE 21d | Covered |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `EXTENDED` | 14 | +1491.5 | +106.5 | 50.0% | 35.7% | +9.01% | -12.57% | 14 |
| `NOT_SCORED` | 9 | +1282.8 | +142.5 | 77.8% | 11.1% | +19.45% | -4.74% | 9 |
| `EARLY` | 1 | -180.3 | -180.3 | 0.0% | 100.0% | n/a | n/a | 1 |

## Config x Setup Label

| Label | N | Pnl | Avg PnL | Win | Hard Stop | Avg 21d | MAE 21d | Covered |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `cap3_gross045|NOT_SCORED` | 42 | +4361.7 | +103.8 | 73.8% | 11.9% | +22.30% | -3.99% | 42 |
| `cap3_gross045|EXTENDED` | 36 | +3312.7 | +92.0 | 47.2% | 44.4% | +8.23% | -14.47% | 36 |
| `cap3_gross045|EARLY` | 5 | -901.4 | -180.3 | 0.0% | 100.0% | n/a | n/a | 5 |

## Stage x Setup Label

| Label | N | Pnl | Avg PnL | Win | Hard Stop | Avg 21d | MAE 21d | Covered |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `STAGE_2_ADVANCE|EXTENDED` | 36 | +3312.7 | +92.0 | 47.2% | 44.4% | +8.23% | -14.47% | 36 |
| `STAGE_3_TOP|NOT_SCORED` | 27 | +3955.2 | +146.5 | 100.0% | 0.0% | +22.30% | -3.99% | 27 |
| `STAGE_4_DECLINE|NOT_SCORED` | 15 | +406.5 | +27.1 | 26.7% | 33.3% | n/a | n/a | 15 |
| `STAGE_2_ADVANCE|EARLY` | 5 | -901.4 | -180.3 | 0.0% | 100.0% | n/a | n/a | 5 |

## Unique Entry x Stage x Setup Label

| Label | N | Pnl | Avg PnL | Win | Hard Stop | Avg 21d | MAE 21d | Covered |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `STAGE_2_ADVANCE|EXTENDED` | 14 | +1491.5 | +106.5 | 50.0% | 35.7% | +9.01% | -12.57% | 14 |
| `STAGE_3_TOP|NOT_SCORED` | 6 | +1112.1 | +185.4 | 100.0% | 0.0% | +19.45% | -4.74% | 6 |
| `STAGE_4_DECLINE|NOT_SCORED` | 3 | +170.6 | +56.9 | 33.3% | 33.3% | n/a | n/a | 3 |
| `STAGE_2_ADVANCE|EARLY` | 1 | -180.3 | -180.3 | 0.0% | 100.0% | n/a | n/a | 1 |

## Methodology

- One row per ticker position episode inside each replay report, anchored on the first BUY for that ticker.
- Unique-entry summaries collapse repeated replay windows/configs by ticker plus entry date; they are signal diagnostics, not portfolio PnL.
- realized_pnl is the sum of SELL rows for the ticker in that replay report; open residuals are not allocated as realized PnL.
- Stage and setup label are recomputed with daily rows at or before the first entry date.
- The local daily price panel has 74 stocks plus QQQ; missing tickers are labeled PRICE_MISSING and excluded from forward-return averages.
- Observation-only attribution; no selector, sizing, or execution behavior changed.
