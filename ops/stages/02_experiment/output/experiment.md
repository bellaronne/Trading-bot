# Experiment - week ending 2026-12-19

01_review check: pass.

## ETF sleeve

No lead this week (review.md: one quiet week, no errors, and the owner's at-least-two-trades rule shapes the book). There is no candidate and no change.

decision: none - no candidate tested

## Gold sleeve

No lead this week. Both gold bots already changed this week at the owner's request, each tested before it went live:
- sweep + FVG v0.33 (3-day trend filter, 120-minute gap wait, 2 trades a day): 1-minute archive $115.79 (26 trades) vs $113.01 for v0.32; 5-minute 60 days $105.71 vs $98.22; ahead in both halves, neighbouring settings also ahead (README v0.33).
- 100x v0.35 (stop -0.7%, trail from +0.7%): 5-minute 60 days +$13.24 an attempt vs -$2.01; 1-minute +$25.68 vs +$3.53; 2.4-year hourly range +$6.95 / -$3.71 vs +$8.21 / -$9.72 (README v0.34-v0.35).
One change per sleeve per week is used; nothing further is tested until both have live attempts under the new rules.

decision: none - no candidate tested
