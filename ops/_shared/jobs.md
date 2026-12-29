# Jobs - every scheduled task and what it runs

Each job is a scheduled task. Times are New York time, weekdays unless noted. The task prompt names the job, and this file holds what each job does.

| Job | When | Runs | Session |
|---|---|---|---|
| ETF cycle | 09:35-15:35 hourly | `python3 -m tradingbot paper --broker alpaca`, then `report`. The 15:35 run buys the overnight sleeve and the 09:35 run sells it, at least 2 trades a day. Since v0.47 the book is $18.65 (a third of the R1000 account). | fresh |
| Gold 100x cycle | 09:12 (since v0.45; the bot opens at the 09:00 bar's open, which Yahoo publishes about 10 minutes late) | see Gold 100x cycle, step by step. **Paused since v0.47** (owner 2026-12-29: minimise losses): scheduled task turned off | the bot's main session (fresh sessions cannot push the state) |
| Gold 100x hourly check | 10:20-16:20 hourly | see Gold 100x hourly check below: closes the open attempt as soon as its stop, trailing stop or triple price is hit. Turned off while the 100x bot is paused | the bot's main session |
| Gold catch-up (backup) | 09:41 | see Gold catch-up below: runs the 100x cycle only if 09:12 did not. Turned off while the 100x bot is paused | the bot's main session |
| Forex cycle (now the sweep + FVG bot, archive, scorecard) | 16:50 | see Forex cycle, step by step | the bot's main session |
| Daily health and dashboard | 17:07 | `python3 -m tradingbot.dashboard_export`, uploads `dashboard/*.json` to the dashboard artifact, runs both reports | the bot's main session |
| Morning dashboard refresh | 06:43 South Africa time (23:43 New York the evening before), every day | see Morning dashboard refresh below: books an overnight 100x exit, then refreshes every dashboard dataset | the bot's main session |
| Weekly review | Saturday 13:23 | the pipeline in [../AGENTS.md](../AGENTS.md) | the bot's main session |

## Dashboard
- **Artifact:** slug `6ddd0981-08f6-4706-ac21-a6cc7ca32eb3`.
- **Refreshing a dataset:**
  1. Upload each `dashboard/*.json` file with `upload_asset`.
  2. Read `datasets/<id>` with `db_get` to get its version.
  3. Merge the new `source.url` and `updated.at`, passing that version as `ifVersion`.
- **Dataset ids:** account_zar (the whole R1000 account in rand, v0.47), gold_summary, gold_attempts, gold_bankroll, gold_backtest (the gold experiment), fvg_summary, fvg_trades (the sweep + FVG bot), rsi_summary, rsi_trades (the RSI bot), scorecard (live vs test), exposure (gold held by all gold bots), bt_summary, bt_curves (the Backtests page; refreshed by the weekly review), then account, live_equity, positions, orders, backtest_curve, strategies, settings, changelog (the ETF book). Each matches `dashboard/<id>.json`. Upload up to 10 files per call.

## Alert rule
Send one push notification only when something needs attention:
- a cycle errored or didn't run;
- orders were rejected, or the ETF sleeve made fewer than 2 trades on a trading day;
- a sleeve's drawdown reaches 10%;
- the 16:50 cycle did not run (no `gold:` commit); while the 100x bot runs (not `paused`), also when its cycle did not run today (no `gold-x:` commit) or an attempt tripled, was stopped out (v0.35: -0.7%, about -$70) or was wiped (say which);
- the sweep + FVG bot or the RSI bot stopped (v0.47: at its loss limit, 10% below its money, or wiped): say which, and ask the owner whether to restart it;
- the whole account (dataset `account_zar`, row `Account`) is R50 or more below R1000;
- a scorecard row turned `behind` or `review due` (compare with the last commit's scorecard; say which bot, live vs expected, and for `review due` ask the owner whether to keep it). Never switch a bot off without the owner;
- `archive` failed, or added no 1-minute bars on a weekday;
- `reconcile` shows a `mismatch` (say which bot and trades);
- a strategy or setting changed, or you fixed a bug.

Otherwise stay quiet.

## Gold 100x cycle, step by step
Since v0.29 (owner request 2026-12-17) the **gold 100x experiment** (`tradingbot/gold_x.py`, state in `state/gold_experiment.json`) opens its attempt at 09:00 New York, the US open.
1. In `/home/user/Trading-bot`, check out and pull `claude/cool-mayer-yzxpsu`.
2. If `last_cycle` in `python3 -m tradingbot gold-report` is already today's New York date, stop: never run two cycles in one day.
3. Run `python3 -m tradingbot gold-paper` with a Bash timeout of 600000 ms, then `python3 -m tradingbot gold-report`. Since v0.45 the attempt opens at the open of the 09:00 New York 1-minute bar, with that bar part of its path (as in the backtest): Yahoo's gold feed lags about 10 minutes, so before v0.45 the "09:00" price was really the 08:50 one. Started before the bar is published, gold-paper waits up to 9 minutes for it; if it answers `skipped` with "not published yet", nothing was saved: leave it, and the 09:41 catch-up opens the attempt at the same 09:00 open. The bot itself refuses a second attempt on the same New York day and does nothing at weekends, so a rerun is safe. Each cycle settles the previous attempt if the hourly check has not already (tripled, trailed (trailing stop locked a gain), stopped (v0.35 stop at -0.7%), wiped or closed at the market) and opens today's. Since v0.30 the direction is gold's overnight move: long if gold at 09:00 is above the last daily close, short if below.
4. Commit only `state/gold_experiment.json` as `gold-x: attempt <YYYY-MM-DD>`, then push, following the Git section of [rules](rules.md). If gold-paper answered `"holiday": true` (since v0.41.3: gold has not traded for 2 hours at 09:00, e.g. Christmas or New Year's Day), commit it as `gold-x: holiday <YYYY-MM-DD>` instead and send no alert: the open attempt stays open and is settled at the next real price, and no attempt is opened at a stale price. A `gold-x: holiday` commit counts as the 100x cycle having run.
5. Apply the alert rule to the settled attempt (tripled, stopped or wiped: one push notification). If a step fails, send a push notification with the error.

## Gold 100x hourly check
Since v0.30 (owner request 2026-12-17). The 100x attempt is checked every hour of the US session so a stop or trailing stop that was hit is booked within the hour, not at the next 09:00 run. Since v0.39 the Friday 16:20 check also closes a Friday attempt at the 16:00 New York price (`closed_by` "Friday close"); send the usual one notification for it.
1. In `/home/user/Trading-bot`, check out and pull `claude/cool-mayer-yzxpsu`.
2. Run `python3 -m tradingbot gold-check`. If `closed` is null, stop quietly: no commit, no alert.
3. If it closed the attempt: commit only `state/gold_experiment.json` as `gold-x: closed <YYYY-MM-DD HH:MM New York>` and push (Git section of [rules](rules.md)); run `python3 -m tradingbot.dashboard_export` and refresh the gold_summary, gold_attempts, gold_bankroll and scorecard datasets (Dashboard above); send one push notification: won, stopped or wiped, the P/L, the exit price and the bankroll. The next attempt still opens at 09:00 New York.

## Morning dashboard refresh
Since 2026-12-22 (owner request: the dashboard should be fresh every morning, the owner's time). It also books a 100x exit that happened overnight, when the hourly checks do not run.
1. In `/home/user/Trading-bot`, check out and pull `claude/cool-mayer-yzxpsu`.
2. Run `python3 -m tradingbot gold-check`. If it closed the attempt, do step 3 of the Gold 100x hourly check (commit, push, one push notification).
3. Run `python3 -m tradingbot.dashboard_export` and refresh every dataset except bt_summary, bt_curves and gold_backtest, which the weekly review refreshes (Dashboard above).
4. Stay quiet unless step 2 closed an attempt or a step failed (then send one push notification with the error).

## Forex cycle, step by step
The forex sleeve was retired on 2026-12-15 (owner: only gold). Since v0.29 this evening job runs the sweep + FVG bot, the archive and the scorecard; the 100x bot runs in the morning job above.
1. In `/home/user/Trading-bot`, check out and pull `claude/cool-mayer-yzxpsu`.
2. If `git log -1 --format=%s -- state/gold_fvg.json` already says `gold: daily cycle <today's New York date>`, stop: never run two cycles in one day.
3. (The 100x bot moved to the Gold 100x cycle at 09:00 New York in v0.29. Do not run `gold-paper` here.)
3b. (The gold corrector bot was removed on 2026-12-17 at the owner's request; its final record is in `state/retired/gold_corrector.json`. Do not run or restore it.)
3a. Run `python3 -m tradingbot gold-check` (as in the Gold 100x hourly check: if it closed the attempt, include `state/gold_experiment.json` in step 4's commit and send its alert).
3c. Run `python3 -m tradingbot fvg-paper`, then `python3 -m tradingbot fvg-report`. It replays the 1-minute bars since its last run against 15-minute sweeps. Yahoo serves 7 days of 1-minute bars, so if it has not run for more than 6 days, alert the owner that bars were skipped.
3c2. Run `python3 -m tradingbot rsi-paper`, then `python3 -m tradingbot rsi-report` (the RSI 15-minute bot, since 2026-12-22; it replays the 15-minute bars since its last run).
3d. Run `python3 -m tradingbot archive` (saves the 1-minute and 15-minute gold bars into `state/archive/`), then `python3 -m tradingbot scorecard`.
4. Commit only `state/gold_fvg.json`, `state/gold_rsi.json`, `state/archive/` (and `state/gold_experiment.json` if step 3a closed the attempt) as `gold: daily cycle <YYYY-MM-DD>`, then push, following the Git section of [rules](rules.md).
5. If a step fails, send a push notification with the error. Otherwise stay quiet; the 17:07 health check reports.

## Gold catch-up
The owner wants the 100x bot to attempt a trade every weekday. On a weekday, if `git log -1 --format=%s -- state/gold_experiment.json` does not say `gold-x: attempt <today's New York date>` and the bot's `last_cycle` in `python3 -m tradingbot gold-report` is not today, run Gold 100x cycle steps 3-4 now and send a push notification saying the 09:12 run was missed (since v0.45 the attempt still opens at the 09:00 bar's open, so say only that the run was late). Otherwise do nothing and stay quiet.

## Daily health check, step by step
1. In `/home/user/Trading-bot`, check out and pull `claude/cool-mayer-yzxpsu`, so that today's forex state is present. Re-clone first if the container was replaced.
1b. Run the Gold catch-up above, unless the 100x bot is paused (`paused` in the `gold` section of tradingbot.json, v0.47).
2. Refresh the dashboard, as in Dashboard above. Then check the artifact's `data/users/u_XINEgwNFNH1rdb35DhgPcA/runs` for faults.
3. Run `python3 -m tradingbot report`, `python3 -m tradingbot gold-report`, `python3 -m tradingbot fvg-report`, `python3 -m tradingbot scorecard` and `python3 -m tradingbot reconcile` (v0.46: replays each gold bot's code on the same bars over the last 7 days and compares the trades with the live ones). A `mismatch` row means the live bot and its backtests have parted (late or changed bars, or a code difference): find the cause, fix it if it is a bug, and alert with the differing trades. Trades from before a bot's `rules_since` in tradingbot.json are not compared; set `rules_since` to today whenever a change alters which trades a bot takes or how they close.
4. Fix clear bugs yourself: tests must pass, follow the Git section of [rules](rules.md), and add a Changelog note.
5. Apply the alert rule. End with a two-line summary covering every sleeve and the account in rand (`account_zar`).
