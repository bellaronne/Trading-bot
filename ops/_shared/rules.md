# Rules - limits every run obeys

The owner has delegated judgement calls on the bot. Alert them about changes instead of asking. Since 2026-12-29 (v0.47) the owner wants losses minimised and the whole account kept to R1000; before that they wanted a slightly risky style.

## Safety
- Paper trading only. ETF sleeve on Alpaca **paper**. Gold experiment in the self-hosted sim (`state/gold_experiment.json`).
- ETF sleeve: no leverage (`max_gross <= 1.0`), no shorting, no options.
- Size: since v0.47 (owner 2026-12-29) the whole account is R1000, $55.97 at the fixed R17.8668 per dollar (`account` in `tradingbot.json`), a third each: the sweep + FVG bot $18.66, the RSI bot $18.66, the ETF book $18.65 (before: $100 each, owner request 2026-12-12). ETF: `capital.budget` in `tradingbot.json`, fractional shares, $1 minimum order. The rest of the Alpaca account is a fixed `capital.reserve` that is never traded. A gold bot's money changes only through `python3 -m tradingbot capital <fvg|rsi> <usd>`, which records the deposit or withdrawal. Never add money without the owner asking.
- Loss limits (v0.47): each gold bot stops by itself 10% below its money (`loss_limit`) and stays stopped until the owner decides; restart it with the `capital` command. The ETF book goes flat after a 15% drop from its peak (`max_drawdown`) and re-arms.
- Forex sleeve: retired 2026-12-15. In its place, the **gold 100x experiment** (owner request): sim only, a fresh $100 stake per day, 100x on gold, take profit at 3x the stake, wiped at -1% gold. Since v0.26 (owner: "go for wins over anything else") a trailing stop locks wins: once gold was +0.3% our way (v0.29; +0.2% before) the stop followed the best price 0.1% behind. Since v0.35 (owner approved 2026-12-18) the stop is 0.7% against us (about -$70, outcome "stopped") and the trailing stop starts at +0.7%, still 0.1% behind; attempts opened earlier keep their own rule. Since v0.39 (owner approved 2026-12-21) the trail follows 0.05% behind (was 0.1%) and a Friday attempt closes at 16:00 New York (the 16:20 hourly check books it) instead of being held over the weekend. Since v0.29 the attempt opens at 09:00 New York; since v0.30 its direction follows gold's overnight move (above the last daily close: long) and an hourly check books an exit within the hour. Don't change the trail, the stop or the entry time without the owner. Never run it at a real broker, and never raise leverage above 100x. On 2026-12-23, after two stop-outs in a row, the owner chose to keep 100x over 50x or 75x; don't lower it without the owner either. **Paused since v0.47** (owner 2026-12-29: minimise losses; `paused` in `tradingbot.json`, its scheduled tasks turned off): restart it only if the owner asks.
- **Gold corrector bot**: removed 2026-12-17 at the owner's request (final record: $100 → $101.51 over 2 trades, `state/retired/gold_corrector.json`). Do not restore it without the owner.
- **Gold RSI bot** (owner request 2026-12-22): sim only, its own $100, 15-minute RSI momentum (`tradingbot/gold_rsi.py`, `state/gold_rsi.json`), risks 1% a trade since v0.47 (owner: minimise losses; 3% from v0.42, 2% before), at most 5x (10x before v0.47), and stops 10% below its money. Never run it at a real broker; do not raise its risk or reset it without the owner.
- **Gold sweep + FVG bot** (owner requests 2026-12-17): sim only, its own $100, 15-minute sweeps in the Tokyo, London and New York opening hours (08:00-11:59 local since v0.40, owner: take more trades) with 1-minute FVG entries, risks 1% a trade at most 5x since v0.47 (owner 2026-12-29: minimise losses), and stops 10% below its money. From v0.43 to v0.46 it risked 25% capped at 20x, so each trade was 20x the bankroll whatever its stop and risked 2-11% of it; 2% and 10x or 5x before that. Raising it is the owner's call (`state/gold_fvg.json`). Since v0.46 it closes anything open at 16:55 New York on Fridays and a gap through the stop fills at the bar's open. Since v0.48 (owner 2026-12-31: the most proficient method so far) half of each trade comes off at 2R, the other half's stop moves to +1R and it runs to 4R, out after 9 hours (was all at 2R, out after 4 hours). An experiment that lost money in its test. Never run it at a real broker; do not raise its risk or reset it without the owner. Its trailing stop (v0.31) stays OFF: every setting tested lost money against no trail, and the owner left the call to us on 2026-12-17. Turn it on only if a fresh test beats no trail.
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
