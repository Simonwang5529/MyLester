# Setup Maturity Forward Return Study

- Generated: `2026-06-17T06:17:37.827518+00:00`
- Source: `runtime/pool_intelligence/pool74_daily_prices_2024_2026.csv`
- Benchmark: `QQQ`
- Sampling: `episode` every `5` benchmark trading days
- Samples: `1169` from `74` tickers
- Raw samples before episode collapse: `4538`

## By Setup Label

| Label | N | Avg 21d | Median 21d | Win 21d | MAE 21d | Worst Decile 21d |
| --- | --- | --- | --- | --- | --- | --- |
| `NOT_SCORED` | 533 | +5.75% | +1.85% | 54.0% | -12.90% | -21.42% |
| `EARLY` | 349 | +3.99% | +1.94% | 54.7% | -12.36% | -21.95% |
| `EXTENDED` | 226 | +7.83% | +7.35% | 66.4% | -11.80% | -21.81% |
| `BROKEN` | 49 | +4.94% | +1.63% | 51.0% | -12.17% | -19.16% |
| `SETUP_READY` | 12 | +4.82% | +6.60% | 91.7% | -4.74% | +1.83% |

## By Stage

| Label | N | Avg 21d | Median 21d | Win 21d | MAE 21d | Worst Decile 21d |
| --- | --- | --- | --- | --- | --- | --- |
| `STAGE_2_ADVANCE` | 548 | +5.21% | +3.59% | 57.3% | -12.82% | -22.75% |
| `STAGE_3_TOP` | 300 | +7.07% | +3.38% | 58.0% | -11.98% | -21.46% |
| `STAGE_4_DECLINE` | 233 | +4.05% | -0.49% | 48.9% | -14.08% | -21.42% |
| `STAGE_1_BASE` | 88 | +6.92% | +8.17% | 71.6% | -6.90% | -11.75% |

## Stage x Setup Label

| Label | N | Avg 21d | Median 21d | Win 21d | MAE 21d | Worst Decile 21d |
| --- | --- | --- | --- | --- | --- | --- |
| `STAGE_2_ADVANCE|EARLY` | 304 | +3.21% | +0.91% | 51.6% | -13.27% | -23.17% |
| `STAGE_3_TOP|NOT_SCORED` | 300 | +7.07% | +3.38% | 58.0% | -11.98% | -21.46% |
| `STAGE_4_DECLINE|NOT_SCORED` | 233 | +4.05% | -0.49% | 48.9% | -14.08% | -21.42% |
| `STAGE_2_ADVANCE|EXTENDED` | 194 | +8.53% | +7.35% | 66.5% | -12.44% | -24.26% |
| `STAGE_1_BASE|EARLY` | 45 | +9.21% | +7.94% | 75.6% | -6.22% | -6.92% |
| `STAGE_2_ADVANCE|BROKEN` | 39 | +4.30% | -1.23% | 46.2% | -13.48% | -21.78% |
| `STAGE_1_BASE|EXTENDED` | 32 | +3.63% | +7.10% | 65.6% | -7.87% | -13.31% |
| `STAGE_2_ADVANCE|SETUP_READY` | 11 | +4.92% | +6.78% | 90.9% | -4.73% | +1.83% |
| `STAGE_1_BASE|BROKEN` | 10 | +7.45% | +8.71% | 70.0% | -7.08% | -16.86% |
| `STAGE_1_BASE|SETUP_READY` | 1 | +3.71% | +3.71% | 100.0% | -4.78% | +3.71% |

## Methodology

- Each label is computed using rows at or before as_of; forward returns use later rows only.
- episode mode keeps the first row of each consecutive ticker/stage/setup_label run.
- Forward return is close-to-close from as_of close to the future trading-day close.
- MAE/MFE use low/high from the next trading day through the horizon day.
- Observation-only; not connected to selector, sizing, or execution.
