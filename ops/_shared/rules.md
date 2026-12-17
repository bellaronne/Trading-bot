# Rules - limits every run obeys

The owner has delegated judgement calls on the bot. Alert them about changes instead of asking. They want a slightly risky style (not overly cautious), so the approach gets refined.

## Safety
- Paper trading only. ETF sleeve on Alpaca **paper**. Gold experiment in the self-hosted sim (`state/gold_experiment.json`).
- ETF sleeve: no leverage (`max_gross <= 1.0`), no shorting, no options.
- Size: each sleeve trades a $100 book (owner request, 2026-12-12). ETF: `capital.budget` in `tradingbot.json`, fractional shares, $1 minimum order. The rest of the Alpaca account is a fixed `capital.reserve` that is never traded. Forex: the sim account restarted at $100 (`fx-reset`, old account archived in `state/`). Never raise the budget without the owner asking.
- Forex sleeve: retired 2026-12-15. In its place, the **gold 100x experiment** (owner request): sim only, a fresh $100 stake per day, 100x on gold, take profit at 3x the stake, wiped at -1% gold. Since v0.26 (owner: "go for wins over anything else") a trailing stop locks wins: once gold is +0.2% our way the stop follows the best price 0.1% behind. Don't loosen the trail or drop it without the owner. Never run it at a real broker, and never raise leverage above 100x.
- **Gold corrector bot** (owner request 2026-12-16): sim only, its own $100, one trade a day at 07:00 UTC in the 6/15-hour EMA direction, take profit 2x / stop 3x the average hourly range, out after 22 bars, at 3x (`state/gold_corrector.json`). Never run it at a real broker. Do not raise its leverage above 3x without the owner; do not reset it after losses. Weekends (owner request 2026-12-17) trade PAXG-USD in the sim; the weekly review reports weekend trades separately (count, win rate, P/L).
- **Gold sweep + FVG bot** (owner requests 2026-12-17): sim only, its own $100, 15-minute sweeps in the London and New York opening hours with 1-minute FVG entries, risks 2% a trade, at most 5x (`state/gold_fvg.json`). An experiment that lost money in its test. Never run it at a real broker; do not raise its risk or reset it without the owner.
- Never print, log or commit the Alpaca keys (they are in the Trading-bot environment). Never read `.env` files.
- Never edit `state/*.json` by hand.

## Adoption rules
Judge every candidate on 20-year backtests, using both the full period and the last-30% out-of-sample (OOS) stats. Forex candidates are also judged on the clean daily candles rebuilt from hourly data, with financing on.
- **ETF** (`python3 -m tradingbot compare` / `backtest`): adopt only if all of these hold:
  - OOS return per year or Calmar improves;
  - OOS Sharpe drops by no more than 0.1;
  - the full-period worst drawdown stays within 30%;
  - trades per year stay under 150.
- **Forex** (`python3 -m tradingbot fx-backtest`): adopt only if OOS Sharpe improves after 1.5 bp costs, and the full-period worst drawdown is no worse, on both datasets.
- **Both sleeves:**
  - Report the Deflated Sharpe Ratio (`tradingbot/validation.py`, `deflated_sharpe`) for the candidate and the incumbent. Count every variant tested as a trial.
  - When results are close, prefer the higher DSR.
- Run the lookahead-detector shift test on every candidate (the `lookahead-detector` skill, Step 2): delay its signal by one and two bars. A collapse means reject. Small, smooth degradation passes.
- At most ONE change per sleeve per week. Prefer simple, well-known ideas to curve-fitting. Don't re-test an idea the Changelog rejected without a new reason.

## Skills to use
In `.claude/skills/`. Read a skill's SKILL.md when its step comes up.
- `backtest-expert`: stress-testing method ("find what breaks the least").
- `lookahead-detector`: timing audit, shift test, live-vs-backtest reconciliation.
- `walk-forward-validation`: rolling or expanding out-of-sample splits.
- `quant-review`: reviewing any strategy or execution code change.

## Git
- Push only to `claude/cool-mayer-yzxpsu`.
- No force-push, no PR, no `Co-Authored-By` trailer.
- If a push is rejected, run `git pull --no-edit`, then push again.
- `pytest` must pass before every commit.
