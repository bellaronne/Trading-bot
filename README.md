# Trading-bot

A long-only paper-trading bot for ETFs and stocks, with [ruflo](https://github.com/ruvnet/ruflo) installed as the agent harness for developing it.

**Paper trading only.** The local broker is fully simulated. The optional Alpaca adapter is hard-wired to `paper-api.alpaca.markets`.

## Live setup

Two sleeves run side by side:

1. **Long-term ETF sleeve (Alpaca paper):** trend strategy on ETFs, checked hourly during US market hours. Trades a $100 book (`capital` in `tradingbot.json`, fractional shares).
2. **Gold 100x experiment (replaced the forex sleeve on 2026-12-15; `gold-paper` / `gold-report`).** The old daily forex sleeve, $100 from 2026-12-12 to 2026-12-15: `python -m tradingbot fx-paper`, long/short on 7 USD majors, once a day at 16:50 New York time. Fills at live Yahoo quotes plus a 1.5 bp spread; account state lives in `state/fx_paper_account.json`, committed by the daily run. Settings under `fx` in `tradingbot.json`; `fx-backtest` compares FX strategies, `fx-report` shows the account. (`--broker oanda` exists for an OANDA practice account where available.)

- **Alpaca paper account** traded by an hourly scheduled task (weekdays 9:35–15:35 New York time). Each run starts a fresh cloud session on the `Trading-bot` environment, which holds `ALPACA_API_KEY` / `ALPACA_SECRET_KEY`, and runs `python -m tradingbot paper --broker alpaca`.
- **`tradingbot.json`** holds the strategy, symbols and risk settings. The scheduled task reads it, so committing a change here changes what trades next hour.
- `python -m tradingbot report` shows Alpaca equity, drawdown from peak, positions and recent orders.

## Quick start

```bash
pip install pandas numpy requests pytest
python -m tradingbot backtest                             # 20y backtest with tradingbot.json settings
python -m tradingbot compare                              # all strategies, incl. out-of-sample stats
python -m tradingbot paper --strategy sma_cross           # one paper-trading cycle
python -m tradingbot paper --loop --interval 3600         # keep trading hourly
python -m tradingbot status                               # cash, positions, recent fills
python -m tradingbot reset                                # wipe the local paper account
python -m pytest -q
```

Flags override `tradingbot.json` for one run: `--strategy`, `--symbols SPY,QQQ,...`, `--max-position`, `--vol-target`, `--max-drawdown`, `--band`.

To use Alpaca's paper account instead of the local simulator, set `ALPACA_API_KEY` and `ALPACA_SECRET_KEY` and pass `--broker alpaca`.

## How it works

| Module | Role |
|---|---|
| `tradingbot/data.py` | Daily and 1-minute bars from Yahoo Finance, split/dividend-adjusted, cached in `data/cache/` |
| `tradingbot/strategies.py` | `sma_cross` (20/100 trend, live), `rsi_mr` (Connors RSI(2)), `combo`, `trend_ensemble`, `turtle`, `faber`, `minervini`, `dual_momentum`, `clenow`, and `Blend` of any of them |
| `tradingbot/risk.py` | Inverse-vol weights scaled to a portfolio-volatility target using the 60-day covariance, per-position and gross caps, rebalance band, drawdown circuit breaker |
| `tradingbot/broker.py` | `PaperBroker` (JSON state in `data/paper_account.json`, slippage, whole shares, long-only) and `AlpacaPaperBroker` |
| `tradingbot/backtest.py` | Signal on bar *t*'s close, fill at bar *t+1*'s open (no look-ahead) |
| `tradingbot/runner.py` | Live paper cycle; every cycle is logged to `data/paper_log.jsonl` |

## ruflo

`npx ruflo@3.85.0 init` added `.claude/` (agents, skills, hooks), `.mcp.json` (ruflo MCP server), `.claude-flow/` and `CLAUDE.md`. The `ruflo-neural-trader` and `ruflo-market-data` plugins are enabled in `.claude/settings.json`; Claude Code fetches them from the ruflo marketplace on its next trusted start.

## Changelog

- **2026-12-16 · v0.18.1 · tested, not adopted: >60% win-rate rules for the corrector (owner request).** Searched 700 setups on 2.4 years of hourly GC=F: 7 entry rules (6/15 EMA cross with and without the 50-day trend filter, RSI-2 and 20-hour z-score mean reversion, pullbacks in trend) x take profit 0.5-3 ATR x stop 1-4 ATR x time exit 6-48 hours, stop assumed first when an hour touches both, 2 bp per fill. A setup had to win >60% of trades **and** make money after costs in both the first 60% and the last 40% of the data. Only 14 of 700 passed (2%, about what luck alone gives). The one that kept the corrector's job (EMA cross, take profit 1 ATR, stop 3 ATR, 12 h: 69-70% winners) made +0.5 / +2.3 bp per trade, and its neighbours (stop 2 or 4 ATR, 6 or 24 h) lost money, so it is a lucky point, not a rule. The other 13 bet the same direction as the 100x bot and lost on its wipe-out days, the opposite of correcting it. The corrector stays as it is: 32% winners, but the winners are about twice the size of the losers.
- **2026-12-16 · v0.18 · gold corrector bot (owner request: "a separate gold bot that takes lots of trades to correct the other bot").** A second $100 gold bankroll in the sim (`tradingbot/gold_corrector.py`, state `state/gold_corrector.json`), run by the 16:50 job with `corrector-paper`.
  - **Rule:** hourly momentum on GC=F: long when the 6-hour EMA is above the 15-hour EMA, short below, always in the market, about 1.3 reversals a day. 3x leverage, 2 bp per fill, 2.5%/yr financing. Each run replays every hourly bar completed since the last run (closed bars only, filled at the bar's close), so it trades every hour even though it runs once a day.
  - **Why this rule (2.4 years of hourly bars, first 60% / last 40%):** a fast EMA cross was positive in both halves (Sharpe about 1.2 / 0.65 unlevered). A version filtered by the 100x bot's own 50-day trend did a little better overall but moved with the 100x bot (correlation 0.72) and lost on 97% of its wipe-out days. The unfiltered rule has correlation 0.14 and made money on 71% of the 100x bot's 89 wipe-out days. Mean reversion (RSI-2, z-score) and 24-hour breakouts lost money. Faster crosses (3/8, 4/10) traded more but lost their edge to costs.
  - **Leverage:** replaying the live code over the 2.4 years, $100 at 3x became $325 (805 trades, 32% winners, worst fall -42%). In the vectorised test 5x ended about the same with a -68% worst fall, 10x lost 67% and 15x was wiped.
  - **Honest limits:** 3x cannot cover a $100 wipe-out of the 100x bot in one day; on those days it made about +2% of its $100 on average. It corrects over weeks, not day by day. Expect long losing streaks (two trades in three lose). Sim only.
- **2026-12-15 · v0.17 · gold 100x experiment replaces forex (owner request: "flip $100 to $300 in a day, only gold").** The forex sleeve is closed (final $99.56, archived in `state/`). The daily 16:50 job now runs `gold-paper` (`tradingbot/gold_x.py`).
  - **Each day:** stake a fresh $100 on gold (GC=F) at 100x. Go long when gold is above its 50-day average and short below. Take profit when the stake triples (gold +2%), wiped out at gold -1%, otherwise close at the next cycle. Take profit and stop are checked on hourly bars, and the stop is assumed first when one hour touches both. Costs: 2 bp per side and 2.5%/yr financing on the notional.
  - **20-year backtest (5,031 days):** tripled on 5.2% of days, wiped on 22.7%, average result $97.74 per $100 attempt. Always-long, always-short and yesterday's-direction rules were all worse ($93-98).
  - **There is no edge here.** It loses about 2% per attempt on average, and a wipe-out is about 4x likelier than a triple. Sim only.
- **2026-12-15 · v0.16.2.** Alpaca posted a $2.08 SEC (REG) fee overnight on Monday's $100,840 sale of the old book, after the reserve was pinned, so it hit the $100 book. The reserve is now $101,357.00 (the fee moved to the reserve), and the book's equity is correct again. **Watch:** fees on sales are rounded up to the cent, and the overnight sleeve sells about $15 a day, so fees could cost the $100 book a few % a year. This will be measured in the weekly review.
- **2026-12-14 · v0.16.1.** ETF switch-over: the 09:35 run closed the old book (UUP 30.26, TLT 81.95, SMH ~430, QQQ ~646). QQQ and SMH fills took longer than the 60-second wait, so that run stopped with an error before buying. A slow close now skips the run cleanly. The account was flat at $101,459.08, so the reserve is pinned at $101,359.08 (since 14:30 UTC), and the next run buys the $100 book.
- **2026-12-12 · v0.16 · $100 books (owner request).** Each sleeve now trades $100, with the same strategies and the same percentage sizing, so returns in % should match the larger book.
  - **ETF:** `capital` in `tradingbot.json` sets a $100 budget. The bot buys fractional shares (all 6 ETFs are fractionable) with a $1 minimum order (Alpaca's floor; it was $50). Book equity is the account equity minus a fixed reserve that is never traded, and drawdown is measured on the book alone. The first run on Monday closes the old ~$101k book, measures the reserve right after the fills, and buys the $100 book. The reserve is then pinned in the config. Example at current weights: TLT ~$42 and UUP ~$42 in the core, plus $7.50 each of QQQ/SMH overnight. Overnight trades still give at least 4 orders a day.
  - **Forex:** the sim account was reset to $100 (`fx-reset`). The old $100k account was closed at Friday's quotes (final NAV $101,191) and archived as `state/fx_paper_account_100000_20261212.json`. The minimum order now scales with NAV (1%, at least $1; it was a flat $1,000). A trial cycle on $100 placed the same 6 positions at the same weights, with whole units rounding sizes by about 1%.
  - **Caveat for real money:** at $100, the forex book holds about $300 of positions (up to 3x leverage, as before). That needs a broker that trades in single units. Standard 0.01-lot (micro) minimums are about $1,000 per pair, which would mean about 60x leverage at $100.
- **2026-12-12 · v0.15.2 · weekly review.** First live week: the ETF sleeve ended at $101,119 (+1.12%, 13 fills, 1 overnight round trip, QQQ +1.2% and SMH +1.9%). The forex sleeve is at $101,212 marked to market (+1.21%, financing +$21.94). No scheduled job fired on Fri 12-11, a scheduler-side gap with no repo change. Friday therefore had no ETF trades, and the overnight pair was held over the weekend. **Bug fix:** 20-year forex closes could carry two rows for one day (Yahoo stamps the partial bar with the fetch time), which crashed VIX-filtered backtests. Live trading was not affected. **Tested, not adopted: dollar carry** (`fx_dollar_carry_vix`, Lustig, Roussanov and Verdelhan: all majors on one side by the average rate gap against USD, with the same VIX filter). OOS Sharpe was 0.53 vs 0.63 for the incumbent on 20 years, and 1.98 vs 2.35 on clean data. DSR OOS was 0.53 vs 0.54 and 0.47 vs 0.59. The shift test is clean for both. ETF: no change (too little live data to judge the overnight fills).
- **2026-12-08 · v0.15.1.** **Ops fix:** the 16:50 forex job ran in a fresh session that can read the repo but not push it, so its state commit was lost. Today's cycle was re-run in the main session (same 3 orders, about 20 minutes later). The forex job now fires into the main session, like the health check and weekly review (`ops/_shared/jobs.md`, Forex cycle, step by step), and refuses to run twice in one day.
- **2026-12-08 · v0.15.** **Overnight sleeve, owner request: at least 2 trades a day.** 15% of equity buys QQQ and SMH (half each) at the 15:35 ET hourly run and sells at the 09:35 run, capturing the close-to-open drift of US equity ETFs. That is 4 trades a day. The core trend book is scaled to 85%, and the account is never levered. If the drawdown breaker trips, everything goes flat, the sleeve included. Config is `"overnight"` in `tradingbot.json`.
  - **Last 2 years, real hourly timing (buy 15:30, sell next 09:30), at 2 bp per side:** QQQ Sharpe 0.73, SMH 1.43, about 56% of nights win.
  - **20-year daily proxy, 2 bp per side:** the edge is thin (SPY −0.15, QQQ 0.13, SMH 0.32 Sharpe) and dies at about 4 bp.
  - **Combined 85/15 vs core only, 20 years:** CAGR 10.7% → 9.7%, Sharpe 1.01 → 0.98, max drawdown −26% → −23%, Calmar 0.41 → 0.43. Recent Sharpe 1.29 → 1.27.
  - **Trade-off:** adopted for the trade-frequency goal at a bounded cost. The weekly review should track the sleeve's real fills against the backtest (`lookahead-detector` step 4) and shrink it if slippage exceeds about 2 bp per side.
- **2026-12-08 · v0.14.** **ETF sleeve: added UUP (US dollar index ETF), adopted.** Trend-following works better with more uncorrelated markets, and the dollar trends up when stocks and bonds fall together, as in 2022.
  - **Before → after:**
    - Recent 30%: Sharpe 1.11 → 1.29, max drawdown −20% → −12%, Calmar 0.75 → 1.18, return per year 15.0% → 14.2%.
    - Full 20 years: CAGR 11.9% → 10.7%, Sharpe 0.97 → 1.01, max drawdown −27% → −26%, trades per year 92 → 100.
    - 2022: −17% → −7%.
  - **Checks:** passes the ETF rule on Calmar. Shift test (+1/+2 bars) is clean: Sharpe 1.01 → 0.98 → 0.92.
  - **Tested, not adopted:**
    - +DBC (commodities): worse on every measure.
    - +DBC+UUP: weaker than UUP alone.
  - **Robustness check of `sma_cross`:**
    - **Plateau:** across fast 10–40 and slow 50–200, Sharpe is 0.73–0.97. Every setting next to 20/100 scores 0.86–0.94, so the live setting is not a lucky spike.
    - **By year:** 16 of the last 20 years were positive.
- **2026-12-08 · v0.13.** CFTC COT positioning research (`fx_cot.py`, free CFTC data since 2000). Speculators' net position as a share of open interest, treated as known 4 days after the Tuesday report date. With financing and 1.5 bp costs:

  | Candidate | 20y full Sharpe | 20y full DD | 20y recent Sharpe | Clean full Sharpe | Clean recent Sharpe |
  |---|---|---|---|---|---|
  | `fx_carry_vix_uncrowded` (skip carry when specs are crowded on that side) | +0.02 | −51% | 0.56 | 0.66 | 1.96 (DD −13%) |
  | incumbent `fx_carry_vix` | −0.07 | −55% | 0.59 | 0.53 | 1.88 (DD −12%) |
  | `fx_cot_contrarian` | −0.03 | | 0.23 | | −0.56 |
  | `fx_cot_follow` | | | −0.73 | | −0.76 |

  DSR full / recent: 0.32 / 0.43 for `fx_carry_vix_uncrowded` vs 0.20 / 0.45 for the incumbent. **Not adopted:** the 20y recent Sharpe is slightly lower and the clean drawdown slightly deeper, so it fails the rule. It is the leading candidate to revisit once more live data exists. The contrarian and follow strategies are rejected.
- **2026-12-08 · v0.12.** Fixes from a `quant-review` of the live code against the backtest:
  - **(1) The live ETF drawdown breaker never re-armed.** The backtest resets the peak after a trip and resumes trading. Live measured drawdown against the 1-year Alpaca peak, so after a −30% trip the bot would have stayed in cash for up to a year. Live now re-arms the same way (`rearmed_peak`).
  - **(2) Live ETF signals used today's still-forming daily bar.** Hourly runs could flip a signal intraday. The backtest signals on completed closes and trades the next day. Live now drops the forming bar (`completed_bars`), so live and backtest make the same decision.

  Tests were added for both.
- **2026-12-08 · v0.11.** Added 4 project skills from GitHub (all MIT, reviewed before install, no API keys): `lookahead-detector` (botjockie-lab), `quant-review` (friday-james), `backtest-expert` (tradermonty/claude-trading-skills), `walk-forward-validation` (agiprolabs/claude-trading-skills). **Lookahead shift test** on both live strategies, delaying every signal by 1 and 2 bars: ETF `sma_cross` full Sharpe 0.97 → 0.90 → 0.87; `fx_carry_vix` on 20 years −0.07 → −0.05 → −0.01, and on clean data 0.53 → 0.46 → 0.34. Degradation is small and smooth with no collapse, so both are clean. The shift test is now a standing adoption check (`ops/_shared/rules.md`).
- **2026-12-08 · v0.10.** Carry crash filter: **`fx_carry_vix` adopted live.** Carry trades unwind together in risk-off panics, so the strategy steps aside while the previous day's VIX close is above 30 (the usual "crisis" level, not tuned). Results with financing and 1.5 bp costs: on 20 years, full-period max drawdown −55% (was −57%) and recent 30% Sharpe 0.59 with drawdown −13% (was 0.42 and −17%). On clean data, full Sharpe 0.53 (was 0.31), drawdown −12% (was −19%), and recent Sharpe 1.88 (was 1.60). Rejected: a faster or slower volatility window (20, 40 or 120 days) and a 1% carry threshold. They were noise-level and inconsistent across data sets. Also tried VIX above 25 (worse) and VIX spike ratios (mixed). ETF overfitting check: across all 9 ETF strategies, `sma_cross` has the best DSR, 1.00 full and 0.98 recent, so it stays.
- **2026-12-08 · v0.9.** Overfitting check, idea borrowed from HKUDS/Vibe-Trading (MIT): `validation.py` adds the Probabilistic and Deflated Sharpe Ratio. DSR asks whether a strategy beats the best Sharpe that luck alone would produce, given how many strategies were tried. Forex results with financing (DSR ≥ 0.95 would be convincing): on 20 years of data with 8 trials, `fx_carry` scores 0.13 over the full period and 0.44 on the recent 30%; `fx_trend_daily` 0.10 / 0.26. On clean data with 16 trials, `fx_carry` scores 0.26 / 0.56 and `fx_trend_daily` 0.05 / 0.15. Carry is the strongest candidate but not proven: keep sizes moderate and judge it on live paper results. TauricResearch/TradingAgents was reviewed and not integrated: it is an LLM research CLI that needs its own API key and places no trades.
- **2026-12-08 · v0.8.** Forex carry. New `fx_carry.py` pulls OECD 3-month interbank rates from FRED for USD, EUR, GBP, JPY, AUD, CAD, CHF and NZD. Figures are lagged 2 months so nothing is used before it was published. Backtests and the sim account now book overnight financing (rate differential minus a 0.5%/yr broker markup), which the old trend strategy was quietly paying. Results after 1.5 bp costs and financing, recent 30%: on 20 years of closes, `fx_carry` (long the higher-yield side when it pays ≥0.5%/yr) Sharpe 0.42, max drawdown −17%; the incumbent `fx_trend_daily` scored 0.22 and −23%. On clean daily candles carry scored 1.60 and −7.0%, against 0.58 and −7.0%. Over the full 20 years both lose money, mostly in the 2008 carry crash. `fx_carry_rank` (top-2/bottom-2 basket) recent Sharpe 0.34; `fx_carry_trend` has the smallest drawdowns (−8% on clean data, full period) but its recent Sharpe on 20 years is only 0.13. **Adopted `fx_carry` for the live forex sleeve**, because it passes the rule: better recent Sharpe and no worse drawdown on both datasets.
- **2026-12-08 · v0.7.** Forex strategy research, incl. ICT Fair Value Gaps. Added 8 OHLC strategies (`fx_patterns.py`): FVG retest, FVG retest with 100-day trend filter, FVG momentum, FVG fade (gap fill), Bollinger reversion, MACD trend, trend + RSI(2) pullback, inside-bar breakout. **Data finding:** Yahoo's daily FX candles are not real candles (the close is a start-of-day snapshot while high/low span the rest of the day), which leaked future prices into any high/low strategy: FVG momentum showed a fake Sharpe of 1.24 and FVG retest −2.43. Clean daily/4h candles are now rebuilt from hourly data at the 17:00 New York roll (~2.8 years). On clean data, after 1.5 bp costs: FVG retest Sharpe −0.31 (1d) / −2.56 (4h), FVG momentum −0.25 / −2.39, FVG fade −0.62 / −1.96, FVG retest + trend −0.22 / −1.88; best clean-daily strategy overall Bollinger reversion 0.22 (recent 0.09); live fx_trend_daily −0.13 (recent 0.61). No FVG variant adopted; fx_trend_daily stays live. The live forex sleeve now reads the clean daily closes. `fx-backtest --timeframe 1d|4h|1h|20y-closes`.
- **2026-12-08 · v0.6.** Added a daily forex sleeve (long/short, 7 USD majors) traded once a day on a self-hosted forex paper account (OANDA is not available in South Africa); the long-term ETF sleeve on Alpaca is unchanged. Tested 5 classic FX systems over 20y with 1.5 bp costs: time-series momentum (Moskowitz), Donchian breakout, RSI(2) reversal, 5-day reversal, fast 5/20 daily trend. None has a reliable edge on majors (full-period Sharpe −0.23 to −0.01; zero-cost Sharpe at most 0.15). Picked fx_trend_daily as an experimental sleeve: best recent 30% (CAGR 3.0%, Sharpe 0.28), ~112 trades/yr, run at a 10% vol target with a 3x gross notional cap and a 25% rebalance band. Treat as a paper experiment to iterate on, not a proven edge.
- **2026-12-08 · v0.5.** Researched and implemented well-known traders' systems: Turtle (Dennis/Eckhardt 55/20 breakout), Faber 10-month timing, Minervini trend template, Antonacci dual momentum (top 2, 12-month), Clenow momentum ranking (90-day regression slope × R², top 2), plus a `Blend` of strategies. Cross-sectional strategies are now supported. 20y on SPY/QQQ/SMH/TLT/GLD, last 30% out of sample: sma_cross 15.0% CAGR / Sharpe 1.11 stays best; dual momentum 15.0% / 0.84 (−29% drawdown); Faber 11.5% / 0.89; Turtle 9.3% / 0.78 with the smallest drawdown (−17%); Clenow 10.5% / 0.69; Minervini 9.7% / 0.81. Best blend (sma_cross + Turtle): 13.9% / 1.04. All tested, not adopted; sma_cross remains live.
- **2026-12-08 · v0.4.** Added SMH (semiconductors) to the universe for a riskier style. 20y sma_cross: CAGR 10.1% → 11.9%, Sharpe 0.90 → 0.97, max drawdown −25% → −27%, trades/yr 67 → 92; last 30% out of sample: CAGR 11.3% → 15.0%, Sharpe 0.96 → 1.11. Caveat: semiconductors had an exceptional last decade, so part of this is hindsight. Tested and not adopted: IWM (small caps), EEM (emerging markets), XLK, a QQQ/SMH/IWM-only set — all weaker. Single stocks deliberately not tested (picking today's winners biases a 20y backtest).
- **2026-12-08 · v0.3.** Owner asked for a slightly riskier paper style. Raised the volatility target 10% → 20%, max per position 40% → 70%, drawdown breaker 20% → 30%; still no leverage. 20y sma_cross on SPY/QQQ/TLT/GLD: CAGR 8.3% → 10.1%, max drawdown −16% → −25%, Sharpe 0.97 → 0.90; last 30% out of sample: CAGR 9.3% → 11.3%, Sharpe 1.05 → 0.96. Tested higher (vol 25%, 100% per position): +0.5% CAGR for −28% drawdown, not adopted.
- **2026-12-08 · v0.2.** Portfolio-level vol targeting (covariance-based, 10%); 3% rebalance band (sma_cross: ~435 → ~64 trades/yr); 20-year backtests that include 2008; `compare` with out-of-sample stats; `trend_ensemble` strategy (tested, not adopted: weaker out of sample); Alpaca drawdown now measured from the 1-year equity peak; `report` command; settings moved to `tradingbot.json`; CI runs the tests.

  20y, SPY/QQQ/TLT/GLD, sma_cross: CAGR 8.3%, Sharpe 0.97, max drawdown −16%; last 30% out of sample: CAGR 9.3%, Sharpe 1.05.
