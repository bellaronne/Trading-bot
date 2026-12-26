# Weekly review - week ending 2026-12-26

Christmas week: gold shut on Dec 25 (the 100x bot skipped the day, v0.41.3), US stocks shut Dec 25 and closed early Dec 24.

## ETF book (Alpaca paper, $100 budget, `sma_cross` + overnight QQQ/SMH)

| Item | Value |
|---|---|
| Value | $98.18 (account equity $101,455.18) |
| Week P/L | -$1.95 (Dec 19 $100.13 -> Dec 26 $98.18) |
| Drawdown from peak | -2.2% |
| Fills | 14 this week (QQQ/SMH overnight legs), all filled |
| Rejected orders | 0 |
| Turnover | about $15 a day, as last week |
| Positions | TLT $41.36 (-$1.14 unrealized), UUP $41.64 (-$0.87); QQQ/SMH flat over the holiday |
| Fees | none shown on the paper fills |
| Errors | none (`data/paper_log.jsonl` has nothing new; reports clean) |

Most of the week's loss is TLT and UUP falling, not the overnight trades.

## 100x gold bot (sim)

| Item | Value |
|---|---|
| Bankroll (closed attempts) | $34.78 (was $178.94 after the Dec 21 trail) |
| Open | long from $3,657.87 (Dec 24), held over Christmas; settles Monday 09:00 at the latest |
| Week | Dec 21 short trailed (+$81.61); Dec 22 short stopped (-$72.04); Dec 23 short stopped (-$72.12); Dec 24 long opened; Dec 25 holiday skip |
| Outcomes this week | 1 trailed, 2 stopped, 0 wiped, 0 tripled, 0 closed at time |
| Release-day attempts | none |
| Owner decisions | kept 100x (Dec 23); stop/trail unchanged |

## Sweep + FVG bot (sim)

| Item | Value |
|---|---|
| Value | $106.67 (+$6.63 this week) |
| Week | Dec 23: Tokyo short stopped (-$2.11), Tokyo short target (+$2.69), London short target (+$3.87); Dec 24: Tokyo long target (+$2.83) |
| Release-day trades | none |
| 1-minute replay | complete: daily runs replayed every bar; archive 1m Nov 18 - Dec 24 (32,965 bars), 15m Oct 8 - Dec 24 (4,933 bars) |
| Changes | v0.40 windows 08:00-11:59 (first trades under it); v0.43 risk 25% a trade (owner request Dec 26), 10x cap still sets the size |

## Gold RSI bot (sim)

| Item | Value |
|---|---|
| Value | $100.00, no trades yet (RSI 21 has stayed between 30 and 70) |
| Changes | v0.42 risk 3% a trade (owner approved Dec 24) |

## Scorecard

| Bot | Outcome | Expected | Live | n | Range | Status |
|---|---|---|---|---|---|---|
| 100x bot | won | 55% | 33% | 3 | 0%-100% | too early |
| 100x bot | stopped | 40% | 67% | 3 | 0%-95% | too early |
| Sweep + FVG bot | won | 47% | 67% | 6 | 7%-87% | too early |

No `review due` rows.

Backtests page refreshed: the 100x hourly replay moved one day (596 attempts, best case $5,171); FVG rows unchanged in kind.

## Bugs

- 100x bot traded market holidays at a frozen price: fixed in v0.41.3 (b7a2efd), with a test. It worked on Dec 25.

## Leads

- Gold: the FVG leverage cap (10x -> 20x) was tested on Dec 26 at the owner's request and is waiting for the owner's answer. A cap change is the owner's call, so it is not run as this week's experiment. No other gold lead this week (FVG exits were tested Dec 24, v0.42.1).
- ETF: none.
