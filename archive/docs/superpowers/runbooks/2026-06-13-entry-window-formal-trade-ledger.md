# Formal Per-Ticker 3D Entry Window Position Ledger

Generated from `runtime/outputs/entry_window_sweep_formal/*/phase13_artifact_shadow_replay_report.json`.

This document replaces the earlier event-style BUY/SELL ledger. Each row below is one opened position, with all matched partial trims and exits aggregated back to that entry. This makes PnL and return readable at the position lifecycle level.

Scope: five formal start-date sensitivity runs using `--entry-window-mode per_ticker_3d`, `--buyday-entry-engine orb_vwap`, and `--use-default-execution-gate`. No `--entry-rebalance-days` or anchor date was used.

Sizing note: these runs used default `ShadowLiveConfig` sizing, not the old `top3_15pct` benchmark and not 2 percent sizing. CORE positions generally show 20% initial sizing; EXTENDED positions generally show 10%, bounded by portfolio gates.

Return note: `position return` below is realized PnL divided by original entry notional. Open positions show realized PnL only; unrealized PnL is listed separately when still open at replay end.

## Run Summary

| start_date | portfolio return | report PF | dollar PF | position win rate | positions | closed | partial/open | realized PnL | final equity |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2026-04-29 | +2.33% | 7.09 | 1.18 | +38.46% | 16 | 13 | 3 | $201.85 | $10,232.60 |
| 2026-04-30 | -4.60% | 5.08 | 0.67 | +28.57% | 17 | 14 | 3 | $-491.13 | $9,539.62 |
| 2026-05-01 | +3.21% | 5.75 | 1.14 | +46.15% | 14 | 11 | 3 | $127.20 | $10,321.18 |
| 2026-05-04 | +4.97% | 6.95 | 1.41 | +50.00% | 13 | 10 | 3 | $303.40 | $10,497.37 |
| 2026-05-05 | +2.67% | 8.23 | 1.29 | +40.00% | 13 | 10 | 3 | $236.15 | $10,266.90 |

## Position Ledgers

## Start Date 2026-04-29

Portfolio return +2.33%; final equity $10,232.60; opened positions 16; realized PnL $201.85.

### Entries On 2026-04-29

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| PWR | CLOSED | 3 | 3/0 | $633.89 | $2,000.00 | +20.00% | 3 | 84.97 | 2026-05-11 | $316.42 | +15.82% |  | profit_protection: Position is up 12.3%; trim and raise stop.<br>time_stop: Holding day 12 reached max 10; keep only if trend remains valid. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| PWR | 2026-04-30 | 1 | $710.91 | $77.03 | +12.15% | profit_protection | Position is up 12.3%; trim and raise stop. |
| PWR | 2026-05-11 | 1 | $755.16 | $121.27 | +19.13% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |
| PWR | 2026-05-11 | 1 | $752.01 | $118.12 | +18.63% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |

### Entries On 2026-05-01

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| CLS | CLOSED | 4 | 4/0 | $419.83 | $2,000.00 | +20.00% | 1 | 86.86 | 2026-05-07 | $-176.20 | -8.81% |  | hard_stop: Current price 376.31 is at or below stop 381.64. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| CLS | 2026-05-07 | 4 | $375.78 | $-176.20 | -10.49% | hard_stop | Current price 376.31 is at or below stop 381.64. |

### Entries On 2026-05-04

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| SDGR | CLOSED | 77 | 77/0 | $12.87 | $1,000.00 | +10.00% | 2 | 79.76 | 2026-05-14 | $-19.30 | -1.93% |  | time_stop: Holding day 10 reached max 10 without enough progress. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| SDGR | 2026-05-14 | 77 | $12.62 | $-19.30 | -1.95% | time_stop | Holding day 10 reached max 10 without enough progress. |

### Entries On 2026-05-07

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| NVDA | CLOSED | 9 | 9/0 | $212.65 | $2,000.00 | +20.00% | 1 | 79.90 | 2026-05-18 | $97.30 | +4.87% |  | time_stop: Holding day 11 reached max 10; keep only if trend remains valid. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| NVDA | 2026-05-18 | 4 | $225.17 | $50.11 | +5.89% | time_stop | Holding day 11 reached max 10; keep only if trend remains valid. |
| NVDA | 2026-05-18 | 2 | $222.51 | $19.73 | +4.64% | time_stop | Holding day 11 reached max 10; keep only if trend remains valid. |
| NVDA | 2026-05-18 | 1 | $221.84 | $9.20 | +4.32% | time_stop | Holding day 11 reached max 10; keep only if trend remains valid. |
| NVDA | 2026-05-18 | 1 | $221.37 | $8.72 | +4.10% | time_stop | Holding day 11 reached max 10; keep only if trend remains valid. |
| NVDA | 2026-05-18 | 1 | $222.19 | $9.54 | +4.49% | time_stop | Holding day 11 reached max 10; keep only if trend remains valid. |

### Entries On 2026-05-13

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| GLW | CLOSED | 9 | 9/0 | $202.07 | $2,000.00 | +20.00% | 1 | 80.73 | 2026-05-18 | $-168.85 | -8.44% |  | hard_stop: Current price 183.57 is at or below stop 187.35. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| GLW | 2026-05-18 | 9 | $183.31 | $-168.85 | -9.28% | hard_stop | Current price 183.57 is at or below stop 187.35. |

### Entries On 2026-05-14

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| ANET | CLOSED | 13 | 13/0 | $147.24 | $2,000.00 | +20.00% | 1 | 77.67 | 2026-05-19 | $-131.14 | -6.56% |  | hard_stop: Current price 137.34 is at or below stop 138.21. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| ANET | 2026-05-19 | 13 | $137.15 | $-131.14 | -6.85% | hard_stop | Current price 137.34 is at or below stop 138.21. |

### Entries On 2026-05-18

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| SNOW | CLOSED | 6 | 6/0 | $162.64 | $1,000.00 | +10.00% | 1 | 83.58 | 2026-05-28 | $447.58 | +44.76% |  | profit_protection: Position is up 46.4%; trim and raise stop.<br>time_stop: Holding day 10 reached max 10; keep only if trend remains valid. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| SNOW | 2026-05-28 | 3 | $237.85 | $225.61 | +46.24% | profit_protection | Position is up 46.4%; trim and raise stop. |
| SNOW | 2026-05-28 | 1 | $236.22 | $73.58 | +45.24% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| SNOW | 2026-05-28 | 1 | $235.39 | $72.75 | +44.73% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| SNOW | 2026-05-28 | 1 | $238.29 | $75.64 | +46.51% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |

### Entries On 2026-05-19

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| CLSK | CLOSED | 73 | 73/0 | $13.67 | $1,000.00 | +10.00% | 3 | 81.06 | 2026-05-29 | $216.21 | +21.62% |  | profit_protection: Position is up 14.4%; trim and raise stop.<br>time_stop: Holding day 10 reached max 10; keep only if trend remains valid. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| CLSK | 2026-05-20 | 36 | $15.62 | $70.26 | +14.28% | profit_protection | Position is up 14.4%; trim and raise stop. |
| CLSK | 2026-05-29 | 18 | $17.83 | $74.89 | +30.44% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| CLSK | 2026-05-29 | 9 | $17.21 | $31.87 | +25.91% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| CLSK | 2026-05-29 | 5 | $17.54 | $19.33 | +28.28% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| CLSK | 2026-05-29 | 2 | $17.50 | $7.65 | +27.99% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| CLSK | 2026-05-29 | 1 | $17.73 | $4.06 | +29.67% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| CLSK | 2026-05-29 | 1 | $17.65 | $3.98 | +29.12% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| CLSK | 2026-05-29 | 1 | $17.84 | $4.17 | +30.48% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |

### Entries On 2026-05-20

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| MRVL | CLOSED | 10 | 10/0 | $189.37 | $2,000.00 | +20.00% | 1 | 85.08 | 2026-06-01 | $215.56 | +10.78% |  | profit_protection: Position is up 12.6%; trim and raise stop.<br>time_stop: Holding day 12 reached max 10; keep only if trend remains valid. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| MRVL | 2026-05-26 | 5 | $212.86 | $117.45 | +12.40% | profit_protection | Position is up 12.6%; trim and raise stop. |
| MRVL | 2026-06-01 | 2 | $200.34 | $21.94 | +5.79% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |
| MRVL | 2026-06-01 | 1 | $211.47 | $22.10 | +11.67% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |
| MRVL | 2026-06-01 | 1 | $213.94 | $24.57 | +12.97% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |
| MRVL | 2026-06-01 | 1 | $218.87 | $29.50 | +15.58% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |

### Entries On 2026-05-28

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| AVAV | CLOSED | 4 | 4/0 | $212.46 | $1,000.00 | +10.00% | 1 | 80.85 | 2026-06-08 | $-97.04 | -9.70% |  | time_stop: Holding day 11 reached max 10 without enough progress. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| AVAV | 2026-06-08 | 4 | $188.20 | $-97.04 | -11.42% | time_stop | Holding day 11 reached max 10 without enough progress. |

### Entries On 2026-05-29

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| RBRK | CLOSED | 12 | 12/0 | $78.19 | $1,000.00 | +10.00% | 2 | 73.62 | 2026-06-08 | $-69.49 | -6.95% |  | time_stop: Holding day 10 reached max 10 without enough progress. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| RBRK | 2026-06-08 | 12 | $72.40 | $-69.49 | -7.41% | time_stop | Holding day 10 reached max 10 without enough progress. |

### Entries On 2026-06-02

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| LITE | CLOSED | 2 | 2/0 | $985.92 | $2,000.00 | +20.00% | 1 | 78.32 | 2026-06-09 | $-341.02 | -17.05% |  | hard_stop: Current price 816.55 is at or below stop 823.86. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| LITE | 2026-06-09 | 2 | $815.41 | $-341.02 | -17.29% | hard_stop | Current price 816.55 is at or below stop 823.86. |

### Entries On 2026-06-08

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| MSTR | OPEN | 7 | 0/7 | $126.30 | $1,000.00 | +10.00% | 1 | 89.90 |  | $0.00 | +0.00% |  |  |

### Entries On 2026-06-09

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| ONTO | CLOSED | 3 | 3/0 | $290.81 | $1,000.00 | +10.00% | 1 | 86.28 | 2026-06-09 | $-88.18 | -8.82% |  | hard_stop: Current price 261.78 is at or below stop 263.22. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| ONTO | 2026-06-09 | 3 | $261.41 | $-88.18 | -10.11% | hard_stop | Current price 261.78 is at or below stop 263.22. |

### Entries On 2026-06-11

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| CELH | OPEN | 34 | 0/34 | $28.63 | $1,000.00 | +10.00% | 2 | 84.48 |  | $0.00 | +0.00% |  |  |

### Entries On 2026-06-12

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| CLS | OPEN | 5 | 0/5 | $391.05 | $2,000.00 | +20.00% | 1 | 80.24 |  | $0.00 | +0.00% |  |  |

## Start Date 2026-04-30

Portfolio return -4.60%; final equity $9,539.62; opened positions 17; realized PnL $-491.13.

### Entries On 2026-05-01

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| CLS | CLOSED | 4 | 4/0 | $419.83 | $2,000.00 | +20.00% | 1 | 86.86 | 2026-05-07 | $-176.20 | -8.81% |  | hard_stop: Current price 376.31 is at or below stop 381.64. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| CLS | 2026-05-07 | 4 | $375.78 | $-176.20 | -10.49% | hard_stop | Current price 376.31 is at or below stop 381.64. |

### Entries On 2026-05-04

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| SDGR | CLOSED | 77 | 77/0 | $12.87 | $1,000.00 | +10.00% | 2 | 79.76 | 2026-05-14 | $-19.30 | -1.93% |  | time_stop: Holding day 10 reached max 10 without enough progress. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| SDGR | 2026-05-14 | 77 | $12.62 | $-19.30 | -1.95% | time_stop | Holding day 10 reached max 10 without enough progress. |

### Entries On 2026-05-05

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| LITE | CLOSED | 2 | 2/0 | $986.68 | $2,000.00 | +20.00% | 3 | 71.47 | 2026-05-06 | $-158.34 | -7.92% |  | hard_stop: Current price 908.78 is at or below stop 927.90. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| LITE | 2026-05-06 | 2 | $907.51 | $-158.34 | -8.02% | hard_stop | Current price 908.78 is at or below stop 927.90. |

### Entries On 2026-05-06

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| ARM | CLOSED | 8 | 8/0 | $230.03 | $2,000.00 | +20.00% | 2 | 81.35 | 2026-05-12 | $-218.22 | -10.91% |  | hard_stop: Current price 203.04 is at or below stop 204.44. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| ARM | 2026-05-12 | 8 | $202.75 | $-218.22 | -11.86% | hard_stop | Current price 203.04 is at or below stop 204.44. |

### Entries On 2026-05-07

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| NVDA | CLOSED | 9 | 9/0 | $212.65 | $2,000.00 | +20.00% | 1 | 79.90 | 2026-05-18 | $97.30 | +4.87% |  | time_stop: Holding day 11 reached max 10; keep only if trend remains valid. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| NVDA | 2026-05-18 | 4 | $225.17 | $50.11 | +5.89% | time_stop | Holding day 11 reached max 10; keep only if trend remains valid. |
| NVDA | 2026-05-18 | 2 | $222.51 | $19.73 | +4.64% | time_stop | Holding day 11 reached max 10; keep only if trend remains valid. |
| NVDA | 2026-05-18 | 1 | $221.84 | $9.20 | +4.32% | time_stop | Holding day 11 reached max 10; keep only if trend remains valid. |
| NVDA | 2026-05-18 | 1 | $221.37 | $8.72 | +4.10% | time_stop | Holding day 11 reached max 10; keep only if trend remains valid. |
| NVDA | 2026-05-18 | 1 | $222.19 | $9.54 | +4.49% | time_stop | Holding day 11 reached max 10; keep only if trend remains valid. |

### Entries On 2026-05-13

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| GLW | CLOSED | 9 | 9/0 | $202.07 | $2,000.00 | +20.00% | 1 | 80.73 | 2026-05-18 | $-168.85 | -8.44% |  | hard_stop: Current price 183.57 is at or below stop 187.35. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| GLW | 2026-05-18 | 9 | $183.31 | $-168.85 | -9.28% | hard_stop | Current price 183.57 is at or below stop 187.35. |

### Entries On 2026-05-14

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| ANET | CLOSED | 13 | 13/0 | $147.24 | $2,000.00 | +20.00% | 1 | 77.67 | 2026-05-19 | $-131.14 | -6.56% |  | hard_stop: Current price 137.34 is at or below stop 138.21. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| ANET | 2026-05-19 | 13 | $137.15 | $-131.14 | -6.85% | hard_stop | Current price 137.34 is at or below stop 138.21. |

### Entries On 2026-05-18

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| SNOW | CLOSED | 6 | 6/0 | $162.64 | $1,000.00 | +10.00% | 1 | 83.58 | 2026-05-28 | $447.58 | +44.76% |  | profit_protection: Position is up 46.4%; trim and raise stop.<br>time_stop: Holding day 10 reached max 10; keep only if trend remains valid. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| SNOW | 2026-05-28 | 3 | $237.85 | $225.61 | +46.24% | profit_protection | Position is up 46.4%; trim and raise stop. |
| SNOW | 2026-05-28 | 1 | $236.22 | $73.58 | +45.24% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| SNOW | 2026-05-28 | 1 | $235.39 | $72.75 | +44.73% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| SNOW | 2026-05-28 | 1 | $238.29 | $75.64 | +46.51% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |

### Entries On 2026-05-19

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| CLSK | CLOSED | 73 | 73/0 | $13.67 | $1,000.00 | +10.00% | 3 | 81.06 | 2026-05-29 | $216.21 | +21.62% |  | profit_protection: Position is up 14.4%; trim and raise stop.<br>time_stop: Holding day 10 reached max 10; keep only if trend remains valid. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| CLSK | 2026-05-20 | 36 | $15.62 | $70.26 | +14.28% | profit_protection | Position is up 14.4%; trim and raise stop. |
| CLSK | 2026-05-29 | 18 | $17.83 | $74.89 | +30.44% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| CLSK | 2026-05-29 | 9 | $17.21 | $31.87 | +25.91% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| CLSK | 2026-05-29 | 5 | $17.54 | $19.33 | +28.28% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| CLSK | 2026-05-29 | 2 | $17.50 | $7.65 | +27.99% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| CLSK | 2026-05-29 | 1 | $17.73 | $4.06 | +29.67% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| CLSK | 2026-05-29 | 1 | $17.65 | $3.98 | +29.12% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| CLSK | 2026-05-29 | 1 | $17.84 | $4.17 | +30.48% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |

### Entries On 2026-05-20

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| MRVL | CLOSED | 10 | 10/0 | $189.37 | $2,000.00 | +20.00% | 1 | 85.08 | 2026-06-01 | $215.56 | +10.78% |  | profit_protection: Position is up 12.6%; trim and raise stop.<br>time_stop: Holding day 12 reached max 10; keep only if trend remains valid. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| MRVL | 2026-05-26 | 5 | $212.86 | $117.45 | +12.40% | profit_protection | Position is up 12.6%; trim and raise stop. |
| MRVL | 2026-06-01 | 2 | $200.34 | $21.94 | +5.79% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |
| MRVL | 2026-06-01 | 1 | $211.47 | $22.10 | +11.67% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |
| MRVL | 2026-06-01 | 1 | $213.94 | $24.57 | +12.97% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |
| MRVL | 2026-06-01 | 1 | $218.87 | $29.50 | +15.58% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |

### Entries On 2026-05-28

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| AVAV | CLOSED | 4 | 4/0 | $212.46 | $1,000.00 | +10.00% | 1 | 80.85 | 2026-06-08 | $-97.04 | -9.70% |  | time_stop: Holding day 11 reached max 10 without enough progress. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| AVAV | 2026-06-08 | 4 | $188.20 | $-97.04 | -11.42% | time_stop | Holding day 11 reached max 10 without enough progress. |

### Entries On 2026-05-29

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| RBRK | CLOSED | 12 | 12/0 | $78.19 | $1,000.00 | +10.00% | 2 | 73.62 | 2026-06-08 | $-69.49 | -6.95% |  | time_stop: Holding day 10 reached max 10 without enough progress. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| RBRK | 2026-06-08 | 12 | $72.40 | $-69.49 | -7.41% | time_stop | Holding day 10 reached max 10 without enough progress. |

### Entries On 2026-06-02

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| LITE | CLOSED | 2 | 2/0 | $985.92 | $2,000.00 | +20.00% | 1 | 78.32 | 2026-06-09 | $-341.02 | -17.05% |  | hard_stop: Current price 816.55 is at or below stop 823.86. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| LITE | 2026-06-09 | 2 | $815.41 | $-341.02 | -17.29% | hard_stop | Current price 816.55 is at or below stop 823.86. |

### Entries On 2026-06-08

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| MSTR | OPEN | 7 | 0/7 | $126.30 | $1,000.00 | +10.00% | 1 | 89.90 |  | $0.00 | +0.00% |  |  |

### Entries On 2026-06-09

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| ONTO | CLOSED | 3 | 3/0 | $290.81 | $1,000.00 | +10.00% | 1 | 86.28 | 2026-06-09 | $-88.18 | -8.82% |  | hard_stop: Current price 261.78 is at or below stop 263.22. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| ONTO | 2026-06-09 | 3 | $261.41 | $-88.18 | -10.11% | hard_stop | Current price 261.78 is at or below stop 263.22. |

### Entries On 2026-06-11

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| CELH | OPEN | 34 | 0/34 | $28.63 | $1,000.00 | +10.00% | 2 | 84.48 |  | $0.00 | +0.00% |  |  |

### Entries On 2026-06-12

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| CLS | OPEN | 5 | 0/5 | $391.05 | $2,000.00 | +20.00% | 1 | 80.24 |  | $0.00 | +0.00% |  |  |

## Start Date 2026-05-01

Portfolio return +3.21%; final equity $10,321.18; opened positions 14; realized PnL $127.20.

### Entries On 2026-05-01

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| CLS | CLOSED | 4 | 4/0 | $419.83 | $2,000.00 | +20.00% | 1 | 86.86 | 2026-05-07 | $-176.20 | -8.81% |  | hard_stop: Current price 376.31 is at or below stop 381.64. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| CLS | 2026-05-07 | 4 | $375.78 | $-176.20 | -10.49% | hard_stop | Current price 376.31 is at or below stop 381.64. |

### Entries On 2026-05-04

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| SDGR | CLOSED | 77 | 77/0 | $12.87 | $1,000.00 | +10.00% | 2 | 79.76 | 2026-05-14 | $-19.30 | -1.93% |  | time_stop: Holding day 10 reached max 10 without enough progress. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| SDGR | 2026-05-14 | 77 | $12.62 | $-19.30 | -1.95% | time_stop | Holding day 10 reached max 10 without enough progress. |

### Entries On 2026-05-08

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| AMD | CLOSED | 4 | 4/0 | $433.24 | $2,000.00 | +20.00% | 2 | 80.71 | 2026-05-18 | $-37.36 | -1.87% |  | time_stop: Holding day 10 reached max 10 without enough progress. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| AMD | 2026-05-18 | 4 | $423.90 | $-37.36 | -2.16% | time_stop | Holding day 10 reached max 10 without enough progress. |

### Entries On 2026-05-11

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| RKLB | CLOSED | 17 | 17/0 | $111.64 | $2,000.00 | +20.00% | 1 | 76.65 | 2026-05-19 | $158.74 | +7.94% |  | profit_protection: Position is up 13.2%; trim and raise stop.<br>trailing_stop: Position activated trailing stop and gave back to 116.50. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| RKLB | 2026-05-13 | 8 | $126.20 | $116.50 | +13.04% | profit_protection | Position is up 13.2%; trim and raise stop. |
| RKLB | 2026-05-19 | 9 | $116.33 | $42.24 | +4.20% | trailing_stop | Position activated trailing stop and gave back to 116.50. |

### Entries On 2026-05-14

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| ANET | CLOSED | 13 | 13/0 | $147.24 | $2,000.00 | +20.00% | 1 | 77.67 | 2026-05-19 | $-131.14 | -6.56% |  | hard_stop: Current price 137.34 is at or below stop 138.21. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| ANET | 2026-05-19 | 13 | $137.15 | $-131.14 | -6.85% | hard_stop | Current price 137.34 is at or below stop 138.21. |

### Entries On 2026-05-18

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| SNOW | CLOSED | 6 | 6/0 | $162.64 | $1,000.00 | +10.00% | 1 | 83.58 | 2026-05-28 | $447.58 | +44.76% |  | profit_protection: Position is up 46.4%; trim and raise stop.<br>time_stop: Holding day 10 reached max 10; keep only if trend remains valid. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| SNOW | 2026-05-28 | 3 | $237.85 | $225.61 | +46.24% | profit_protection | Position is up 46.4%; trim and raise stop. |
| SNOW | 2026-05-28 | 1 | $236.22 | $73.58 | +45.24% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| SNOW | 2026-05-28 | 1 | $235.39 | $72.75 | +44.73% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| SNOW | 2026-05-28 | 1 | $238.29 | $75.64 | +46.51% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |

### Entries On 2026-05-19

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| RBRK | CLOSED | 15 | 15/0 | $66.44 | $1,000.00 | +10.00% | 1 | 86.35 | 2026-05-29 | $127.79 | +12.78% |  | profit_protection: Position is up 12.4%; trim and raise stop.<br>time_stop: Holding day 10 reached max 10; keep only if trend remains valid. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| RBRK | 2026-05-29 | 7 | $74.59 | $57.00 | +12.26% | profit_protection | Position is up 12.4%; trim and raise stop. |
| RBRK | 2026-05-29 | 4 | $74.67 | $32.92 | +12.39% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| RBRK | 2026-05-29 | 2 | $75.52 | $18.16 | +13.67% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| RBRK | 2026-05-29 | 1 | $76.09 | $9.65 | +14.52% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| RBRK | 2026-05-29 | 1 | $76.50 | $10.06 | +15.14% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |

### Entries On 2026-05-20

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| MRVL | CLOSED | 10 | 10/0 | $189.37 | $2,000.00 | +20.00% | 1 | 85.08 | 2026-06-01 | $215.56 | +10.78% |  | profit_protection: Position is up 12.6%; trim and raise stop.<br>time_stop: Holding day 12 reached max 10; keep only if trend remains valid. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| MRVL | 2026-05-26 | 5 | $212.86 | $117.45 | +12.40% | profit_protection | Position is up 12.6%; trim and raise stop. |
| MRVL | 2026-06-01 | 2 | $200.34 | $21.94 | +5.79% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |
| MRVL | 2026-06-01 | 1 | $211.47 | $22.10 | +11.67% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |
| MRVL | 2026-06-01 | 1 | $213.94 | $24.57 | +12.97% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |
| MRVL | 2026-06-01 | 1 | $218.87 | $29.50 | +15.58% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |

### Entries On 2026-05-28

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| AVAV | CLOSED | 4 | 4/0 | $212.46 | $1,000.00 | +10.00% | 1 | 80.85 | 2026-06-08 | $-97.04 | -9.70% |  | time_stop: Holding day 11 reached max 10 without enough progress. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| AVAV | 2026-06-08 | 4 | $188.20 | $-97.04 | -11.42% | time_stop | Holding day 11 reached max 10 without enough progress. |

### Entries On 2026-05-29

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| RXRX | CLOSED | 277 | 277/0 | $3.61 | $1,000.00 | +10.00% | 1 | 78.46 | 2026-06-05 | $-107.90 | -10.79% |  | hard_stop: Current price 3.23 is at or below stop 3.23. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| RXRX | 2026-06-05 | 277 | $3.22 | $-107.90 | -10.79% | hard_stop | Current price 3.23 is at or below stop 3.23. |

### Entries On 2026-06-02

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| LITE | CLOSED | 2 | 2/0 | $985.92 | $2,000.00 | +20.00% | 1 | 78.32 | 2026-06-09 | $-341.02 | -17.05% |  | hard_stop: Current price 816.55 is at or below stop 823.86. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| LITE | 2026-06-09 | 2 | $815.41 | $-341.02 | -17.29% | hard_stop | Current price 816.55 is at or below stop 823.86. |

### Entries On 2026-06-05

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| CAVA | PARTIAL_OPEN | 13 | 6/7 | $72.62 | $1,000.00 | +10.00% | 2 | 87.26 | 2026-06-10 | $51.81 | +5.18% |  | profit_protection: Position is up 12.0%; trim and raise stop. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| CAVA | 2026-06-10 | 6 | $81.26 | $51.81 | +11.89% | profit_protection | Position is up 12.0%; trim and raise stop. |

### Entries On 2026-06-08

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| MSTR | OPEN | 7 | 0/7 | $126.30 | $1,000.00 | +10.00% | 1 | 89.90 |  | $0.00 | +0.00% |  |  |

### Entries On 2026-06-10

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| ONTO | PARTIAL_OPEN | 3 | 1/2 | $286.06 | $1,000.00 | +10.00% | 1 | 84.38 | 2026-06-12 | $35.70 | +3.57% |  | profit_protection: Position is up 12.6%; trim and raise stop. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| ONTO | 2026-06-12 | 1 | $321.76 | $35.70 | +12.48% | profit_protection | Position is up 12.6%; trim and raise stop. |

## Start Date 2026-05-04

Portfolio return +4.97%; final equity $10,497.37; opened positions 13; realized PnL $303.40.

### Entries On 2026-05-04

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| SDGR | CLOSED | 77 | 77/0 | $12.87 | $1,000.00 | +10.00% | 2 | 79.76 | 2026-05-14 | $-19.30 | -1.93% |  | time_stop: Holding day 10 reached max 10 without enough progress. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| SDGR | 2026-05-14 | 77 | $12.62 | $-19.30 | -1.95% | time_stop | Holding day 10 reached max 10 without enough progress. |

### Entries On 2026-05-08

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| AMD | CLOSED | 4 | 4/0 | $433.24 | $2,000.00 | +20.00% | 2 | 80.71 | 2026-05-18 | $-37.36 | -1.87% |  | time_stop: Holding day 10 reached max 10 without enough progress. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| AMD | 2026-05-18 | 4 | $423.90 | $-37.36 | -2.16% | time_stop | Holding day 10 reached max 10 without enough progress. |

### Entries On 2026-05-11

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| RKLB | CLOSED | 17 | 17/0 | $111.64 | $2,000.00 | +20.00% | 1 | 76.65 | 2026-05-19 | $158.74 | +7.94% |  | profit_protection: Position is up 13.2%; trim and raise stop.<br>trailing_stop: Position activated trailing stop and gave back to 116.50. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| RKLB | 2026-05-13 | 8 | $126.20 | $116.50 | +13.04% | profit_protection | Position is up 13.2%; trim and raise stop. |
| RKLB | 2026-05-19 | 9 | $116.33 | $42.24 | +4.20% | trailing_stop | Position activated trailing stop and gave back to 116.50. |

### Entries On 2026-05-14

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| ANET | CLOSED | 13 | 13/0 | $147.24 | $2,000.00 | +20.00% | 1 | 77.67 | 2026-05-19 | $-131.14 | -6.56% |  | hard_stop: Current price 137.34 is at or below stop 138.21. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| ANET | 2026-05-19 | 13 | $137.15 | $-131.14 | -6.85% | hard_stop | Current price 137.34 is at or below stop 138.21. |

### Entries On 2026-05-18

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| SNOW | CLOSED | 6 | 6/0 | $162.64 | $1,000.00 | +10.00% | 1 | 83.58 | 2026-05-28 | $447.58 | +44.76% |  | profit_protection: Position is up 46.4%; trim and raise stop.<br>time_stop: Holding day 10 reached max 10; keep only if trend remains valid. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| SNOW | 2026-05-28 | 3 | $237.85 | $225.61 | +46.24% | profit_protection | Position is up 46.4%; trim and raise stop. |
| SNOW | 2026-05-28 | 1 | $236.22 | $73.58 | +45.24% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| SNOW | 2026-05-28 | 1 | $235.39 | $72.75 | +44.73% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| SNOW | 2026-05-28 | 1 | $238.29 | $75.64 | +46.51% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |

### Entries On 2026-05-19

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| RBRK | CLOSED | 15 | 15/0 | $66.44 | $1,000.00 | +10.00% | 1 | 86.35 | 2026-05-29 | $127.79 | +12.78% |  | profit_protection: Position is up 12.4%; trim and raise stop.<br>time_stop: Holding day 10 reached max 10; keep only if trend remains valid. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| RBRK | 2026-05-29 | 7 | $74.59 | $57.00 | +12.26% | profit_protection | Position is up 12.4%; trim and raise stop. |
| RBRK | 2026-05-29 | 4 | $74.67 | $32.92 | +12.39% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| RBRK | 2026-05-29 | 2 | $75.52 | $18.16 | +13.67% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| RBRK | 2026-05-29 | 1 | $76.09 | $9.65 | +14.52% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| RBRK | 2026-05-29 | 1 | $76.50 | $10.06 | +15.14% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |

### Entries On 2026-05-20

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| MRVL | CLOSED | 10 | 10/0 | $189.37 | $2,000.00 | +20.00% | 1 | 85.08 | 2026-06-01 | $215.56 | +10.78% |  | profit_protection: Position is up 12.6%; trim and raise stop.<br>time_stop: Holding day 12 reached max 10; keep only if trend remains valid. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| MRVL | 2026-05-26 | 5 | $212.86 | $117.45 | +12.40% | profit_protection | Position is up 12.6%; trim and raise stop. |
| MRVL | 2026-06-01 | 2 | $200.34 | $21.94 | +5.79% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |
| MRVL | 2026-06-01 | 1 | $211.47 | $22.10 | +11.67% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |
| MRVL | 2026-06-01 | 1 | $213.94 | $24.57 | +12.97% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |
| MRVL | 2026-06-01 | 1 | $218.87 | $29.50 | +15.58% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |

### Entries On 2026-05-28

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| AVAV | CLOSED | 4 | 4/0 | $212.46 | $1,000.00 | +10.00% | 1 | 80.85 | 2026-06-08 | $-97.04 | -9.70% |  | time_stop: Holding day 11 reached max 10 without enough progress. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| AVAV | 2026-06-08 | 4 | $188.20 | $-97.04 | -11.42% | time_stop | Holding day 11 reached max 10 without enough progress. |

### Entries On 2026-05-29

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| RXRX | CLOSED | 277 | 277/0 | $3.61 | $1,000.00 | +10.00% | 1 | 78.46 | 2026-06-05 | $-107.90 | -10.79% |  | hard_stop: Current price 3.23 is at or below stop 3.23. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| RXRX | 2026-06-05 | 277 | $3.22 | $-107.90 | -10.79% | hard_stop | Current price 3.23 is at or below stop 3.23. |

### Entries On 2026-06-02

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| LITE | CLOSED | 2 | 2/0 | $985.92 | $2,000.00 | +20.00% | 1 | 78.32 | 2026-06-09 | $-341.02 | -17.05% |  | hard_stop: Current price 816.55 is at or below stop 823.86. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| LITE | 2026-06-09 | 2 | $815.41 | $-341.02 | -17.29% | hard_stop | Current price 816.55 is at or below stop 823.86. |

### Entries On 2026-06-05

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| CAVA | PARTIAL_OPEN | 13 | 6/7 | $72.62 | $1,000.00 | +10.00% | 2 | 87.26 | 2026-06-10 | $51.81 | +5.18% |  | profit_protection: Position is up 12.0%; trim and raise stop. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| CAVA | 2026-06-10 | 6 | $81.26 | $51.81 | +11.89% | profit_protection | Position is up 12.0%; trim and raise stop. |

### Entries On 2026-06-08

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| MSTR | OPEN | 7 | 0/7 | $126.30 | $1,000.00 | +10.00% | 1 | 89.90 |  | $0.00 | +0.00% |  |  |

### Entries On 2026-06-10

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| ONTO | PARTIAL_OPEN | 3 | 1/2 | $286.06 | $1,000.00 | +10.00% | 1 | 84.38 | 2026-06-12 | $35.70 | +3.57% |  | profit_protection: Position is up 12.6%; trim and raise stop. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| ONTO | 2026-06-12 | 1 | $321.76 | $35.70 | +12.48% | profit_protection | Position is up 12.6%; trim and raise stop. |

## Start Date 2026-05-05

Portfolio return +2.67%; final equity $10,266.90; opened positions 13; realized PnL $236.15.

### Entries On 2026-05-08

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| AMD | CLOSED | 4 | 4/0 | $433.24 | $2,000.00 | +20.00% | 2 | 80.71 | 2026-05-18 | $-37.36 | -1.87% |  | time_stop: Holding day 10 reached max 10 without enough progress. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| AMD | 2026-05-18 | 4 | $423.90 | $-37.36 | -2.16% | time_stop | Holding day 10 reached max 10 without enough progress. |

### Entries On 2026-05-11

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| RKLB | CLOSED | 17 | 17/0 | $111.64 | $2,000.00 | +20.00% | 1 | 76.65 | 2026-05-19 | $158.74 | +7.94% |  | profit_protection: Position is up 13.2%; trim and raise stop.<br>trailing_stop: Position activated trailing stop and gave back to 116.50. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| RKLB | 2026-05-13 | 8 | $126.20 | $116.50 | +13.04% | profit_protection | Position is up 13.2%; trim and raise stop. |
| RKLB | 2026-05-19 | 9 | $116.33 | $42.24 | +4.20% | trailing_stop | Position activated trailing stop and gave back to 116.50. |

### Entries On 2026-05-13

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| GLW | CLOSED | 9 | 9/0 | $202.07 | $2,000.00 | +20.00% | 1 | 80.73 | 2026-05-18 | $-168.85 | -8.44% |  | hard_stop: Current price 183.57 is at or below stop 187.35. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| GLW | 2026-05-18 | 9 | $183.31 | $-168.85 | -9.28% | hard_stop | Current price 183.57 is at or below stop 187.35. |

### Entries On 2026-05-18

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| SNOW | CLOSED | 6 | 6/0 | $162.64 | $1,000.00 | +10.00% | 1 | 83.58 | 2026-05-28 | $447.58 | +44.76% |  | profit_protection: Position is up 46.4%; trim and raise stop.<br>time_stop: Holding day 10 reached max 10; keep only if trend remains valid. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| SNOW | 2026-05-28 | 3 | $237.85 | $225.61 | +46.24% | profit_protection | Position is up 46.4%; trim and raise stop. |
| SNOW | 2026-05-28 | 1 | $236.22 | $73.58 | +45.24% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| SNOW | 2026-05-28 | 1 | $235.39 | $72.75 | +44.73% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| SNOW | 2026-05-28 | 1 | $238.29 | $75.64 | +46.51% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |

### Entries On 2026-05-19

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| CLSK | CLOSED | 73 | 73/0 | $13.67 | $1,000.00 | +10.00% | 3 | 81.06 | 2026-05-29 | $216.21 | +21.62% |  | profit_protection: Position is up 14.4%; trim and raise stop.<br>time_stop: Holding day 10 reached max 10; keep only if trend remains valid. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| CLSK | 2026-05-20 | 36 | $15.62 | $70.26 | +14.28% | profit_protection | Position is up 14.4%; trim and raise stop. |
| CLSK | 2026-05-29 | 18 | $17.83 | $74.89 | +30.44% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| CLSK | 2026-05-29 | 9 | $17.21 | $31.87 | +25.91% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| CLSK | 2026-05-29 | 5 | $17.54 | $19.33 | +28.28% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| CLSK | 2026-05-29 | 2 | $17.50 | $7.65 | +27.99% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| CLSK | 2026-05-29 | 1 | $17.73 | $4.06 | +29.67% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| CLSK | 2026-05-29 | 1 | $17.65 | $3.98 | +29.12% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |
| CLSK | 2026-05-29 | 1 | $17.84 | $4.17 | +30.48% | time_stop | Holding day 10 reached max 10; keep only if trend remains valid. |

### Entries On 2026-05-20

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| MRVL | CLOSED | 10 | 10/0 | $189.37 | $2,000.00 | +20.00% | 1 | 85.08 | 2026-06-01 | $215.56 | +10.78% |  | profit_protection: Position is up 12.6%; trim and raise stop.<br>time_stop: Holding day 12 reached max 10; keep only if trend remains valid. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| MRVL | 2026-05-26 | 5 | $212.86 | $117.45 | +12.40% | profit_protection | Position is up 12.6%; trim and raise stop. |
| MRVL | 2026-06-01 | 2 | $200.34 | $21.94 | +5.79% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |
| MRVL | 2026-06-01 | 1 | $211.47 | $22.10 | +11.67% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |
| MRVL | 2026-06-01 | 1 | $213.94 | $24.57 | +12.97% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |
| MRVL | 2026-06-01 | 1 | $218.87 | $29.50 | +15.58% | time_stop | Holding day 12 reached max 10; keep only if trend remains valid. |

### Entries On 2026-05-28

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| AVAV | CLOSED | 4 | 4/0 | $212.46 | $1,000.00 | +10.00% | 1 | 80.85 | 2026-06-08 | $-97.04 | -9.70% |  | time_stop: Holding day 11 reached max 10 without enough progress. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| AVAV | 2026-06-08 | 4 | $188.20 | $-97.04 | -11.42% | time_stop | Holding day 11 reached max 10 without enough progress. |

### Entries On 2026-05-29

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| RBRK | CLOSED | 12 | 12/0 | $78.19 | $1,000.00 | +10.00% | 2 | 73.62 | 2026-06-08 | $-69.49 | -6.95% |  | time_stop: Holding day 10 reached max 10 without enough progress. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| RBRK | 2026-06-08 | 12 | $72.40 | $-69.49 | -7.41% | time_stop | Holding day 10 reached max 10 without enough progress. |

### Entries On 2026-06-02

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| LITE | CLOSED | 2 | 2/0 | $985.92 | $2,000.00 | +20.00% | 1 | 78.32 | 2026-06-09 | $-341.02 | -17.05% |  | hard_stop: Current price 816.55 is at or below stop 823.86. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| LITE | 2026-06-09 | 2 | $815.41 | $-341.02 | -17.29% | hard_stop | Current price 816.55 is at or below stop 823.86. |

### Entries On 2026-06-08

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| MSTR | OPEN | 7 | 0/7 | $126.30 | $1,000.00 | +10.00% | 1 | 89.90 |  | $0.00 | +0.00% |  |  |

### Entries On 2026-06-09

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| ONTO | CLOSED | 3 | 3/0 | $290.81 | $1,000.00 | +10.00% | 1 | 86.28 | 2026-06-09 | $-88.18 | -8.82% |  | hard_stop: Current price 261.78 is at or below stop 263.22. |

Matched exit details:

| ticker | exit date | qty | fill | realized PnL | realized return | trigger | reason |
|---|---|---:|---:|---:|---:|---|---|
| ONTO | 2026-06-09 | 3 | $261.41 | $-88.18 | -10.11% | hard_stop | Current price 261.78 is at or below stop 263.22. |

### Entries On 2026-06-11

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| CELH | OPEN | 34 | 0/34 | $28.63 | $1,000.00 | +10.00% | 2 | 84.48 |  | $0.00 | +0.00% |  |  |

### Entries On 2026-06-12

| ticker | status | entry qty | sold/open qty | entry fill | entry notional | size | rank | score | last exit | realized PnL | position return | unrealized PnL | exits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|---|
| CLS | OPEN | 5 | 0/5 | $391.05 | $2,000.00 | +20.00% | 1 | 80.24 |  | $0.00 | +0.00% |  |  |

