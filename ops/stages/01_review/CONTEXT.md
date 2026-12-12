# 01_review - review the trading week

One job: record what both sleeves did this week, and fix any bugs found.

## Inputs
- Reference (every run): `../../_shared/rules.md`
- Reference (every run): `../../_shared/jobs.md`
- Reference (every run): `../../../README.md` (the Changelog only: what is live and what was tried)

Do NOT load: backtest code, old stage outputs, the whole `tradingbot/` package (open a module only to fix a bug in it).

## Process
1. Check out and pull `claude/cool-mayer-yzxpsu`.
2. Run `python3 -m tradingbot report` and `python3 -m tradingbot fx-report` from the repo root.
3. Note for each sleeve:
   - value and week P/L;
   - drawdown;
   - fills and rejected orders;
   - turnover;
   - forex financing (the `financing_total` field in the account state);
   - any errors in `data/*.jsonl` or the reports.
4. Fix each bug you find, with a test.

## Outputs
- `review.md` -> `output/`, with:
  - one table per sleeve;
  - a "Bugs" list (each one fixed, with its commit, or "none");
  - a "Leads" list: at most one idea per sleeve worth testing, and why.

## Check
Run `python3 -m pytest -q` from the repo root. Write `check.md` here: `pass` if it passes and every listed bug has a fix, otherwise `fail: <why>`.
