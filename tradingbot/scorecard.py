"""Live results vs what each gold bot's test promised (owner request 2026-12-17).

For every measure: the expected rate from the bot's test, the live rate, and the range a
live rate should fall in by chance alone (95%, normal approximation to the binomial) for the
number of live trades. Status:
- "too early": fewer trades than `min_n`;
- "on track": inside the range; "behind" / "ahead": below / above it;
- "review due": a review gate below has been reached. The owner decides then; nothing is
  switched off automatically.
"""
from __future__ import annotations

import math

# Expected rates, from the tests in the README changelog.
EXPECT = {
    "gold_x": {"won": (0.55, "v0.35: stop -0.7%, trail from +0.7%; 60-day 5-minute replay 62% won, 2.4-year hourly replay 51%"),
               "stopped": (0.40, "v0.35: stop -0.7%, trail from +0.7%; 60-day 5-minute replay 38% stopped, 2.4-year hourly replay 43%")},
    "fvg": {"won": (0.47, "v0.36: Tokyo, London and New York opens, 3-day trend filter, 2 trades a day; 1-minute test 36 trades (53% won), 60-day 5-minute test 43 trades (42%)")},
}
GOLD_X_TRAIL, GOLD_X_DIRECTION, GOLD_X_STOP = 0.007, "overnight", 0.007    # the 100x rule the expected rates belong to (v0.35)
MIN_N = {"gold_x": 20, "fvg": 20}
# Review gates: (trades needed, what is checked)
GATES = {"gold_x": (40, "win rate or stop-outs behind their range after 40 attempts under the v0.35 rule"), "fvg": (60, "loss after 60 trades")}
NAMES = {"gold_x": "100x bot", "fvg": "Sweep + FVG bot"}


def band(p: float, n: int, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return 0.0, 1.0
    h = z * math.sqrt(p * (1 - p) / n)
    return max(0.0, p - h), min(1.0, p + h)


def _row(bot: str, measure: str, hits: int, n: int, pnl: float) -> dict:
    p, src = EXPECT[bot][measure]
    lo, hi = band(p, n)
    live = hits / n if n else None
    if n < MIN_N[bot]:
        status = "too early"
    elif live < lo:
        status = "behind"
    elif live > hi:
        status = "ahead"
    else:
        status = "on track"
    # for the 100x bot more stop-outs than expected is the bad direction
    if bot == "gold_x" and measure == "stopped" and status in ("behind", "ahead"):
        status = "ahead" if status == "behind" else "behind"
    gate = GATES.get(bot)
    review = None
    if gate and n >= gate[0]:
        bad = (pnl < 0) if bot == "fvg" else (status == "behind")
        if bad:
            status, review = "review due", gate[1]
    return {"bot": NAMES[bot], "measure": measure, "expected": p, "live": live, "n": n, "low": lo, "high": hi,
            "pnl": round(pnl, 2), "status": status, "review": review, "source": src,
            "min_n": MIN_N[bot], "gate_n": gate[0] if gate else None}


def build(gold_x: dict, fvg: dict) -> list[dict]:
    a = [x for x in gold_x["attempts"] if x.get("trail_activate") == GOLD_X_TRAIL
         and x.get("direction") == GOLD_X_DIRECTION and x.get("stop_pct") == GOLD_X_STOP]   # attempts under the current rule
    rows = [_row("gold_x", "won", sum(x["pnl"] > 0 for x in a), len(a), sum(x["pnl"] for x in a)),
            _row("gold_x", "stopped", sum(x["outcome"] in ("stopped", "wiped") for x in a), len(a), sum(x["pnl"] for x in a))]
    ft = fvg["trades"]
    rows.append(_row("fvg", "won", sum(x["pnl"] > 0 for x in ft), len(ft), sum(x["pnl"] for x in ft)))
    return rows
