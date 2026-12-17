# 01_review - review the trading week

One job: record what the ETF book and the three gold bots did this week, and fix any bugs found.

## Inputs
- Reference (every run): `../../_shared/rules.md`
- Reference (every run): `../../_shared/jobs.md`
- Reference (every run): `../../../README.md` (the Changelog only: what is live and what was tried)

Do NOT load: backtest code, old stage outputs, the whole `tradingbot/` package (open a module only to fix a bug in it).

## Process
1. Check out and pull `claude/cool-mayer-yzxpsu`.
2. From the repo root run `python3 -m tradingbot report`, `gold-report`, `corrector-report`, `fvg-report` and `scorecard`, then `python3 -m tradingbot.dashboard_export` and read `dashboard/exposure.json`.
3. Refresh the release calendar: `python3 -c "from tradingbot import events; print(events.refresh())"`.
4. Note for the **ETF book**: value and week P/L, drawdown, fills and rejected orders, turnover, fees (SEC/CAT) charged on its small sells, errors in `data/*.jsonl` or the reports.
5. Note for each **gold bot** (100x, corrector, sweep + FVG):
   - value, week P/L and the week's trades or attempts (100x: tripled / wiped / closed at time);
   - its scorecard rows: live vs expected, the normal range, status, and any `review due`;
   - corrector: weekend (PAX Gold) trades separately (count, won, P/L), and how often it was opposite the 100x bot (exposure total row; 45% expected);
   - trades on release days (the `release` field in `dashboard/*_trades.json` / `gold_attempts.json`) vs other days;
   - sweep + FVG: whether the daily runs replayed every 1-minute bar (no gap over 6 days).
6. Archive: count the 1-minute and 15-minute bars in `state/archive/` and the date range covered. Then run `python3 -m tradingbot backtests` and upload `dashboard/bt_summary.json` and `dashboard/bt_curves.json` to the dashboard (the Backtests page); note any bot whose backtest changed a lot from last week.
7. Fix each bug you find, with a test.

## Outputs
- `review.md` -> `output/`, with:
  - one table for the ETF book and one per gold bot;
  - the scorecard table as it stands, with any `review due` rows called out for the owner;
  - a "Bugs" list (each one fixed, with its commit, or "none");
  - a "Leads" list: at most one idea per sleeve (ETF, gold) worth testing, and why. Never propose switching a bot off; that is the owner's call at a review gate.

## Check
Run `python3 -m pytest -q` from the repo root. Write `check.md` here: `pass` if it passes and every listed bug has a fix, otherwise `fail: <why>`.
