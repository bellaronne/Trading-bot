# Weekly review - week ending 2026-12-19

Gold-only experiments since v0.17 (forex sleeve retired 2026-12-15); ETF book on $100 of the Alpaca paper account.

## ETF book (Alpaca paper, $100 budget, `sma_cross` + overnight QQQ/SMH)

| Item | Value |
|---|---|
| Value | $100.13 (account equity $101,457.13) |
| Week P/L | +$0.13 on the $100 (Dec 15 $100.08, Dec 19 $100.13) |
| Drawdown from peak | -0.2% ($100.34 peak on Dec 17) |
| Fills | 20 this week (QQQ/SMH sold 09:35 and rebought 15:35 New York each day), all filled |
| Rejected orders | 0 |
| Turnover | about $15 a day (two ~$7.50 legs each way), ~0.3x the book a day |
| Positions | TLT $41.71, UUP $42.77, QQQ $7.52, SMH $7.53 |
| Fees | none shown on the paper fills (SEC/CAT fees on sells this small would round to $0.00-0.01) |
| Errors | none (`data/paper_log.jsonl` has no entries this week; reports clean) |

## 100x gold bot (sim)

| Item | Value |
|---|---|
| Bankroll (closed attempts) | $197.33 (+$97.33 since start) |
| Bankroll marked now | $135.05 (open short worth $37.72 at $3,677.90) |
| Week | Dec 15 short tripled (+$197.33); Dec 16 short wiped (-$100, exit 3714.21, closed by the hourly check Dec 17); Dec 17 no attempt (09:00 job created after 09:00; late entry skipped at the 17:00 break, owner alerted); Dec 18 short from 3655.13 still open (old v0.30 rule; wiped at 3691.69) |
| Outcomes | 1 tripled, 1 wiped, 0 trailed, 0 stopped, 0 closed at time |
| Release-day attempts | none (no `release` tag this week) |
| Rule changes | v0.29 09:00 entry, v0.30 overnight direction + hourly checks, v0.35 stop -0.7% / trail from +0.7% (owner approved Dec 18; first attempt under it Mon Dec 21) |

## Sweep + FVG bot (sim)

| Item | Value |
|---|---|
| Value | $100.04 (+$0.04) |
| Week | 2 trades on Dec 18, the first full day of v0.33: Asian-low long stopped (-$0.67), previous-day-low long hit target (+$0.91) |
| Release-day trades | none |
| 1-minute replay | complete: daily runs Dec 17 and 18 replayed every bar; the archive's only gap over a day is the Nov 27-29 holiday weekend |
| Note | the 5x leverage cap binds on almost every trade (stops are tight), so actual risk is about 0.6% a trade, not the 2% setting. Raising risk or the cap needs the owner. |

## Scorecard

| Bot | Measure | Expected | Live | n | Normal range | Status |
|---|---|---|---|---|---|---|
| 100x bot (v0.35 attempts only) | won | 55% | - | 0 | after 20 | too early |
| 100x bot (v0.35 attempts only) | stopped | 40% | - | 0 | after 20 | too early |
| Sweep + FVG bot | won | 48% | 50% | 2 | after 20 | too early |

No `review due` rows.

## Archive and backtests

- Archive: 28,268 1-minute bars (2026-11-18 18:23 - 2026-12-18 21:40 UTC) and 4,617 15-minute bars (2026-10-08 - 2026-12-18).
- Backtests re-run and uploaded. Change from last week: the 100x two-year hourly test is now reported as a best/worst-case range (v0.34): the old single figure (+$8.08 an attempt) was the best case; 5-minute check: live v0.35 +$13.24 an attempt (48 days), old v0.30 -$2.01. FVG: live 1-minute $115.79 (26 trades), 5-minute 60 days $105.71 - little change.

## Bugs

- **100x hourly backtest was optimistic** (it assumed the best price came before the fall back to the trailing stop inside each hour). Fixed in `08b209e` (v0.34): `settle(..., worst=True)` lower bound and a 5-minute check, test `test_gold_x_stop_pct_and_worst_case`.
- **No 100x attempt on Dec 17**: the 09:00 job was created at 14:05 New York that day. Not a code bug; Dec 18's 09:00 run fired on time.

## Leads

- ETF: none. The owner asked for at least two trades a day and the book is flat-to-up with no errors; nothing worth a change on one week.
- Gold: none. Both gold bots changed this week at the owner's request (FVG v0.33, 100x v0.35); they need live attempts under the new rules before anything else is tested (one change per sleeve per week is already used).
