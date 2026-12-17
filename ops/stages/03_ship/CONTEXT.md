# 03_ship - ship, record and alert

One job: put adopted changes live, record the week, and tell the owner.

## Inputs
- Working (this run): `../02_experiment/output/experiment.md`
- Working (this run): `../01_review/output/review.md`
- Reference (every run): `../../_shared/rules.md` (the Git section)
- Reference (every run): `../../_shared/jobs.md` (Dashboard)

Do NOT load: backtest scripts, the strategy code beyond what an adopted change touches.

## Process
1. If `../02_experiment/output/check.md` doesn't start with `pass`, stop and say so.
2. For each `decision: adopt`:
   - update `tradingbot.json` (live from the next cycle);
   - add tests for the new code.
3. Add one dated README Changelog entry, with before/after numbers and DSRs, and what was rejected.
4. Commit this week's stage outputs (`ops/stages/*/output/`) with the change, then push, following `rules.md`.
5. Refresh the dashboard, following `jobs.md`.
6. Send one push notification: value and week P/L for the ETF book and each gold bot, any `review due` rows (as a question for the owner), and what changed or was tested.

## Outputs
- Commit on `claude/cool-mayer-yzxpsu`, the updated dashboard and one push notification.
- `shipped.md` -> `output/`: the commit hash and the notification text.

## Check
`git status` is clean, `git log origin/claude/cool-mayer-yzxpsu -1` shows the commit, and `python3 -I ops/_tools/links.py` passes. Write `check.md` here, `pass` or `fail: <why>`.
