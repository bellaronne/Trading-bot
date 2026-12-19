# Weekly review - week ending 2026-12-12

First live week (sleeves went live Tue 2026-12-08, start value $100,000 each).

## ETF sleeve (Alpaca paper, `sma_cross` 20/100 + 15% overnight QQQ/SMH)

| Item | Value |
|---|---|
| Equity | $101,119.32 |
| Week P/L | +$1,119.32 (+1.12%) |
| Drawdown from 1y peak | 0.0% (at peak) |
| Fills | 13 (Tue 3, Wed 4, Thu 6, Fri 0 - see Bugs) |
| Rejected / unfilled orders | 0 |
| Turnover | $302,243 filled notional, about 3.0x equity |
| Positions | TLT 526, UUP 1,417, QQQ 11, SMH 18 (overnight pair) |
| Overnight round trips | 1 (Wed->Thu): QQQ 644.76 -> 652.57 (+1.2%), SMH 423.72 -> 431.87 (+1.9%) |
| Errors in reports | none |

Note: the Thu 15:35 ET overnight buy (QQQ 635.24, SMH 418.86) was still held at the Friday close, because no Friday runs happened (see Bugs).

## Forex sleeve (self-hosted sim, `fx_carry_vix`)

| Item | Value |
|---|---|
| NAV (marked at the latest prices) | $101,211.70 |
| Week P/L | +$1,211.70 (+1.21%) |
| Last recorded NAV (Thu cycle) | $101,644.26 |
| Drawdown from recorded peak | -0.4% (mark-to-market) |
| Fills | 10 (7 opening orders Tue, 3 flips Tue evening) |
| Rejected orders | 0 |
| Gross exposure | about $273k, 2.7x NAV (cap 3x) |
| Financing accrued | +$21.94 (`financing_total`) |
| Errors in `data/fx_log.jsonl` / report | none |

## Bugs

- **No scheduled run of any job on Fri 12-11** (ETF hourly, forex cycle, daily health check). `list_triggers` shows every task's `last_fired_at` on 2026-12-10, with Monday as the next run. The cause is on the scheduler side: no code or config in this repo changed, and the triggers are still enabled. Effects: 0 ETF trades on Friday (the at-least-2-trades rule was missed), the overnight QQQ/SMH pair held through the weekend (15% of equity, within limits), and no forex rebalance or financing accrual on Friday. The next accrual will catch up, because accrual is measured from `last_accrual`. No code fix possible or needed. Action: report it to the owner and confirm that Monday's runs fire (the health check will flag it otherwise).
- **20-year forex backtests crashed** ("cannot reindex on an axis with duplicate labels" in the VIX filter). Yahoo stamps the live, partial daily bar with the fetch time. Pairs cached at different moments therefore got two rows for Sat 12-12, and `fx_carry_vix` failed. Live trading was not affected, because it reads the clean closes built from hourly data. Fixed in `92b9ba5`: `load_closes` keeps one row per day, with the test `test_load_closes_one_row_per_day`.

## Leads

- **ETF: none this week.** There are only 3 live trading days so far and 1 overnight round trip, too few to judge the overnight fills against the backtest (the slippage check from last week's notes). Keep collecting data, with no change.
- **Forex: dollar carry** (Lustig, Roussanov and Verdelhan, 2014). Go long every major against USD when the average foreign 3-month rate is above the US rate, and short them all when it is below. This is a simple, well-known factor using the same FRED rate data, and it was never tested here. It adds a different bet (the dollar's overall carry) from the pair-by-pair sign used live. The VIX>30 filter is kept, so the comparison changes only one thing.
