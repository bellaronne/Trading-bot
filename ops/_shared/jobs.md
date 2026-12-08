# Jobs - every scheduled task and what it runs

Each job is a scheduled task. Times are New York time, weekdays unless noted. The task prompt names the job, and this file holds what each job does.

| Job | When | Runs | Session |
|---|---|---|---|
| ETF cycle | 09:35-15:35 hourly | `python3 -m tradingbot paper --broker alpaca`, then `report` | fresh |
| Forex cycle | 16:50 | `python3 -m tradingbot fx-paper`, then `fx-report`; commits only `state/fx_paper_account.json` | fresh |
| Daily health and dashboard | 17:07 | `python3 -m tradingbot.dashboard_export`, uploads `dashboard/*.json` to the dashboard artifact, runs both reports | the bot's main session |
| Weekly review | Saturday 13:23 | the pipeline in [../AGENTS.md](../AGENTS.md) | the bot's main session |

## Dashboard
- **Artifact:** slug `6ddd0981-08f6-4706-ac21-a6cc7ca32eb3`.
- **Refreshing a dataset:**
  1. Upload each `dashboard/*.json` file with `upload_asset`.
  2. Read `datasets/<id>` with `db_get` to get its version.
  3. Merge the new `source.url` and `updated.at`, passing that version as `ifVersion`.
- **Dataset ids:** account, live_equity, positions, orders, backtest_curve, strategies, settings, changelog, fx_account, fx_positions, fx_nav.

## Alert rule
Send one push notification only when something needs attention:
- a cycle errored or didn't run;
- orders were rejected;
- a sleeve's drawdown exceeds 15%;
- a strategy or setting changed.

Otherwise stay quiet.
