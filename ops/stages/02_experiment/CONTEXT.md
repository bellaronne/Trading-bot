# 02_experiment - test one candidate per sleeve

One job: backtest at most one candidate per sleeve against the live strategy, and decide.

## Inputs
- Working (this run): `../01_review/output/review.md` (the Leads list)
- Reference (every run): `../../_shared/rules.md` (Adoption rules)
- Reference (every run): `../../../README.md` (the Changelog only: don't repeat rejected ideas)

Do NOT load: the dashboard, `state/`, other weeks' experiments.

## Process
1. If `../01_review/output/check.md` doesn't start with `pass`, stop and say so.
2. For each sleeve with a lead, implement the candidate behind a new strategy name or setting. Don't change `tradingbot.json` yet.
3. Run the incumbent and the candidate:
   - ETF: `python3 -m tradingbot compare`;
   - forex: `python3 -m tradingbot fx-backtest --timeframe 20y-closes` and `--timeframe 1d`.
   Record full-period and OOS Sharpe, CAGR and max drawdown, plus trades per year for ETF.
4. Run the shift test from `rules.md` (delay the signal by +1 and +2 bars) and record it.
5. Compute the Deflated Sharpe Ratio for both, with `tradingbot.validation.deflated_sharpe` over every variant tried.

## Outputs
- `experiment.md` -> `output/`, with:
  - per sleeve, an incumbent-vs-candidate table, the DSRs and the shift-test rows;
  - per sleeve, one line `decision: adopt` or `decision: reject - <rule that failed>`.

## Check
Write `check.md` here: `pass` if every number named above is filled in for both incumbent and candidate, and each decision follows `rules.md`. Otherwise `fail: <why>`. A rejected candidate still passes: the check is about evidence, not outcome.
