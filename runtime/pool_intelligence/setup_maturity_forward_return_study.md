# Setup Maturity Forward Return Study

- Generated: `2026-06-17T05:56:49.307939+00:00`
- Source: `/Users/simonwang/Desktop/MYPEICE/runtime/core_extended_split_2024_2026/core_universe_2024_2026_daily_prices.csv`
- Benchmark: `QQQ`
- Sampling: `episode` every `5` benchmark trading days
- Samples: `750` from `48` tickers
- Raw samples before episode collapse: `2926`

## By Setup Label

| Label | N | Avg 21d | Median 21d | Win 21d | MAE 21d | Worst Decile 21d |
| --- | --- | --- | --- | --- | --- | --- |
| `NOT_SCORED` | 369 | +5.04% | +1.64% | 52.6% | -13.29% | -21.48% |
| `EARLY` | 219 | +1.58% | -0.40% | 49.8% | -13.60% | -23.94% |
| `EXTENDED` | 124 | +5.99% | +4.67% | 61.3% | -12.55% | -25.74% |
| `BROKEN` | 29 | +2.24% | -0.18% | 48.3% | -15.14% | -29.56% |
| `SETUP_READY` | 9 | +2.68% | +3.71% | 88.9% | -6.42% | -15.30% |

## By Stage

| Label | N | Avg 21d | Median 21d | Win 21d | MAE 21d | Worst Decile 21d |
| --- | --- | --- | --- | --- | --- | --- |
| `STAGE_2_ADVANCE` | 331 | +2.41% | +0.61% | 52.0% | -14.06% | -24.30% |
| `STAGE_3_TOP` | 193 | +5.99% | +2.88% | 54.9% | -12.46% | -21.40% |
| `STAGE_4_DECLINE` | 176 | +3.99% | +0.15% | 50.0% | -14.20% | -22.59% |
| `STAGE_1_BASE` | 50 | +7.62% | +8.17% | 70.0% | -7.51% | -14.34% |

## Stage x Setup Label

| Label | N | Avg 21d | Median 21d | Win 21d | MAE 21d | Worst Decile 21d |
| --- | --- | --- | --- | --- | --- | --- |
| `STAGE_3_TOP|NOT_SCORED` | 193 | +5.99% | +2.88% | 54.9% | -12.46% | -21.40% |
| `STAGE_2_ADVANCE|EARLY` | 191 | +0.37% | -1.98% | 47.1% | -14.50% | -24.07% |
| `STAGE_4_DECLINE|NOT_SCORED` | 176 | +3.99% | +0.15% | 50.0% | -14.20% | -22.59% |
| `STAGE_2_ADVANCE|EXTENDED` | 110 | +6.39% | +4.33% | 60.0% | -13.13% | -25.86% |
| `STAGE_1_BASE|EARLY` | 28 | +9.78% | +8.46% | 67.9% | -7.42% | -6.92% |
| `STAGE_2_ADVANCE|BROKEN` | 22 | +0.08% | -4.41% | 40.9% | -17.63% | -29.56% |
| `STAGE_1_BASE|EXTENDED` | 14 | +2.87% | +5.32% | 71.4% | -7.98% | -15.63% |
| `STAGE_2_ADVANCE|SETUP_READY` | 8 | +2.55% | +4.99% | 87.5% | -6.63% | -15.30% |
| `STAGE_1_BASE|BROKEN` | 7 | +9.04% | +9.02% | 71.4% | -7.31% | -16.86% |
| `STAGE_1_BASE|SETUP_READY` | 1 | +3.71% | +3.71% | 100.0% | -4.78% | +3.71% |

## Methodology

- Each label is computed using rows at or before as_of; forward returns use later rows only.
- episode mode keeps the first row of each consecutive ticker/stage/setup_label run.
- Forward return is close-to-close from as_of close to the future trading-day close.
- MAE/MFE use low/high from the next trading day through the horizon day.
- Observation-only; not connected to selector, sizing, or execution.
