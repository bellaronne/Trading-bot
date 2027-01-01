# Trading bot ops - entry for scheduled and maintenance agents

This workspace runs the paper-trading bot's recurring jobs. Each run reads the files it needs from here. What leaves it is a reviewed week, at most one tested upgrade per sleeve, and an alert to the owner.

## Where things live

| Path | What it holds |
|---|---|
| `stages/` | the weekly review pipeline, in execution order |
| `_shared/rules.md` | factory: safety limits, adoption rules, git and secret rules (every run) |
| `_shared/jobs.md` | every scheduled job: when it runs and what it executes |
| `_tools/links.py` | checks every link and input path in this folder |
| `../README.md` | the Changelog: every idea tried, adopted or not |
| `../tradingbot.json` | live settings for the ETF book and the three gold bots |

## Route by what just happened

| If | Go to | Then stop at |
|---|---|---|
| the weekly review fired | [01_review](stages/01_review/CONTEXT.md) | that stage's check |
| a stage passed its check | the next numbered stage | that stage's check |
| the daily health check fired, or a cycle failed | [jobs](_shared/jobs.md) | the alert rule there |
| asked for status | `stages/*/output/` and any `check.md` | report what exists |

## The one rule

Nothing moves to the next stage until the last one's check passes. Paper trading only, always.
