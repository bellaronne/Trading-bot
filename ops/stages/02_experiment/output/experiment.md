# Experiment - week ending 2026-12-12

01_review check: pass.

## ETF sleeve

No lead this week (see review.md: 3 live trading days, too few to judge the overnight fills). There is no candidate and no change.

decision: none - no candidate tested

## Forex sleeve: `fx_carry_vix` (live) vs `fx_dollar_carry_vix` (candidate)

The candidate is dollar carry (Lustig, Roussanov and Verdelhan, 2014). It holds every major on one side against USD, chosen by the sign of the average foreign-minus-US 3-month rate (±0.5%/yr threshold). It keeps the same VIX>30 filter, so the comparison changes only the signal. All figures include 1.5 bp costs and financing. "OOS" means the last 30% of the data.

### 20 years of daily closes (2006-12-11 .. 2026-12-12)

| Strategy | CAGR | Sharpe | Max DD | OOS CAGR | OOS Sharpe | OOS max DD | DSR full | DSR OOS |
|---|---|---|---|---|---|---|---|---|
| fx_carry_vix (live) | -1.0% | -0.06 | -54.5% | 5.7% | **0.63** | -12.9% | **0.17** | **0.54** |
| fx_dollar_carry_vix | -1.5% | -0.13 | -53.1% | 3.9% | 0.53 | -12.4% | 0.11 | 0.53 |

### Clean daily candles rebuilt from hourly data (2024-02-25 .. 2026-12-10)

| Strategy | CAGR | Sharpe | Max DD | OOS CAGR | OOS Sharpe | OOS max DD | DSR full | DSR OOS |
|---|---|---|---|---|---|---|---|---|
| fx_carry_vix (live) | 5.8% | 0.64 | -12.1% | 23.0% | **2.35** | -5.5% | **0.38** | **0.59** |
| fx_dollar_carry_vix | 5.5% | 0.60 | -11.2% | 17.3% | 1.98 | -5.9% | 0.35 | 0.47 |

Trials counted for DSR: 10 strategies on the 20-year set and 18 on the clean set (every forex strategy in the backtester, the candidate included).

### Shift test (signal delayed by +1 and +2 bars; full-period Sharpe and OOS Sharpe)

| Strategy | Dataset | +0 | +1 | +2 |
|---|---|---|---|---|
| fx_carry_vix | 20y | -0.06 / 0.63 | -0.04 / 0.64 | 0.00 / 0.58 |
| fx_carry_vix | clean 1d | 0.64 / 2.35 | 0.56 / 1.99 | 0.42 / 1.79 |
| fx_dollar_carry_vix | 20y | -0.13 / 0.53 | -0.15 / 0.51 | -0.09 / 0.42 |
| fx_dollar_carry_vix | clean 1d | 0.60 / 1.98 | 0.59 / 1.72 | 0.55 / 1.57 |

Both degrade smoothly with no collapse, so both are clean on timing. The incumbent passed its shift test again on fresh data.

The candidate's full-period drawdown is slightly smaller on both datasets. But its OOS Sharpe is lower on both (0.53 vs 0.63 and 1.98 vs 2.35), and so are its DSRs. This is consistent with the literature: the pair-by-pair carry sign already captures most of the dollar factor, and the extra cross-currency spread is where the incumbent's edge is.

decision: reject - forex rule "OOS Sharpe improves after 1.5 bp costs on both datasets" failed (lower on both)
