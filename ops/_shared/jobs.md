# Jobs - every scheduled task and what it runs

Each job is a scheduled task. Times are New York time, weekdays unless noted. The task prompt names the job, and this file holds what each job does.

| Job | When | Runs | Session |
|---|---|---|---|
| ETF cycle | 09:35-15:35 hourly | `python3 -m tradingbot paper --broker alpaca`, then `report`. The 15:35 run buys the overnight sleeve and the 09:35 run sells it, at least 2 trades a day. | fresh |
| Forex cycle (now both gold bots) | 16:50 | see Forex cycle, step by step | the bot's main session (fresh sessions cannot push the state) |
| Gold catch-up (backup) | 19:41 | see Gold catch-up below: runs the gold cycle only if 16:50 did not | the bot's main session |
| Daily health and dashboard | 17:07 | `python3 -m tradingbot.dashboard_export`, uploads `dashboard/*.json` to the dashboard artifact, runs both reports | the bot's main session |
| Weekly review | Saturday 13:23 | the pipeline in [../AGENTS.md](../AGENTS.md) | the bot's main session |

## Dashboard
- **Artifact:** slug `6ddd0981-08f6-4706-ac21-a6cc7ca32eb3`.
- **Refreshing a dataset:**
  1. Upload each `dashboard/*.json` file with `upload_asset`.
  2. Read `datasets/<id>` with `db_get` to get its version.
  3. Merge the new `source.url` and `updated.at`, passing that version as `ifVersion`.
- **Dataset ids:** gold_summary, gold_attempts, gold_bankroll, gold_backtest (the gold experiment), corrector_summary, corrector_trades, corrector_equity (the gold corrector bot), fvg_summary, fvg_trades (the sweep + FVG bot), scorecard (live vs test), exposure (gold held by all gold bots), bt_summary, bt_curves (the Backtests page; refreshed by the weekly review), then account, live_equity, positions, orders, backtest_curve, strategies, settings, changelog (the ETF book). Each matches `dashboard/<id>.json`. Upload up to 10 files per call.

## Alert rule
Send one push notification only when something needs attention:
- a cycle errored or didn't run;
- orders were rejected, or the ETF sleeve made fewer than 2 trades on a trading day;
- a sleeve's drawdown reaches 10%;
- the gold cycle did not run today (no `gold:` commit), or an attempt tripled or was wiped (say which);
- the corrector or the sweep + FVG bot is 25% or more below $100, or one stopped (wiped);
- a scorecard row turned `behind` or `review due` (compare with the last commit's scorecard; say which bot, live vs expected, and for `review due` ask the owner whether to keep it). Never switch a bot off without the owner;
- `archive` failed, or added no 1-minute bars on a weekday;
- a strategy or setting changed, or you fixed a bug.

Otherwise stay quiet.

## Forex cycle, step by step
The forex sleeve was retired on 2026-12-15 (owner: only gold). This job now runs the **gold 100x experiment** (`tradingbot/gold_x.py`, state in `state/gold_experiment.json`).
1. In `/home/user/Trading-bot`, check out and pull `claude/cool-mayer-yzxpsu`.
2. If `git log -1 --format=%s -- state/gold_experiment.json` already says `gold: daily cycle <today's New York date>`, stop: never run two cycles in one day.
3. Run `python3 -m tradingbot gold-paper`, then `python3 -m tradingbot gold-report`. The bot itself refuses a second attempt on the same New York day and does nothing at weekends, so a rerun is safe. Each cycle settles yesterday's attempt (tripled, trailed (trailing stop locked a gain), wiped or closed at the market) and opens today's.
3b. Run `python3 -m tradingbot corrector-paper`, then `python3 -m tradingbot corrector-report`. It replays weekend hours too, on PAXG-USD, so Monday's run catches up the weekend. It replays every hourly bar completed since its last run (the day's one trade opens on the 07:00 UTC bar), so running it twice is harmless.
3c. Run `python3 -m tradingbot fvg-paper`, then `python3 -m tradingbot fvg-report`. It replays the 1-minute bars since its last run against 15-minute sweeps. Yahoo serves 7 days of 1-minute bars, so if it has not run for more than 6 days, alert the owner that bars were skipped.
3d. Run `python3 -m tradingbot archive` (saves the 1-minute and 15-minute gold bars into `state/archive/`), then `python3 -m tradingbot scorecard`.
4. Commit only `state/gold_experiment.json`, `state/gold_corrector.json`, `state/gold_fvg.json` and `state/archive/` as `gold: daily cycle <YYYY-MM-DD>`, then push, following the Git section of [rules](rules.md).
5. If a step fails, send a push notification with the error. Otherwise stay quiet; the 17:07 health check reports.

## Gold catch-up
The owner wants the 100x bot to attempt a trade every weekday. On a weekday, if `git log -1 --format=%s -- state/gold_experiment.json` does not say `gold: daily cycle <today's New York date>`, run Forex cycle steps 3-4 now and send a push notification saying the 16:50 run was missed and the attempt was opened late (give the time). Otherwise do nothing and stay quiet.

## Daily health check, step by step
1. In `/home/user/Trading-bot`, check out and pull `claude/cool-mayer-yzxpsu`, so that today's forex state is present. Re-clone first if the container was replaced.
1b. Run the Gold catch-up above.
2. Refresh the dashboard, as in Dashboard above. Then check the artifact's `data/users/u_XINEgwNFNH1rdb35DhgPcA/runs` for faults.
3. Run `python3 -m tradingbot report`, `python3 -m tradingbot gold-report`, `python3 -m tradingbot corrector-report`, `python3 -m tradingbot fvg-report` and `python3 -m tradingbot scorecard`.
4. Fix clear bugs yourself: tests must pass, follow the Git section of [rules](rules.md), and add a Changelog note.
5. Apply the alert rule. End with a two-line summary covering both sleeves.
