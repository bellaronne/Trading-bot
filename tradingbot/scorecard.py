"""Live results vs what each gold bot's test promised (owner request 2026-12-17).

For every measure: the expected rate from the bot's test, the live rate, and the range a
live rate should fall in by chance alone (95%, normal approximation to the binomial) for the
number of live trades. Status:
- "too early": fewer trades than `min_n`;
- "on track": inside the range; "behind" / "ahead": below / above it;
- "review due": a review gate below has been reached. The owner decides then; nothing is
  switched off automatically.
The sweep + FVG bot is judged on its trades since its `rules_since` (v0.48 changed its exits), and a
trade it closes in two parts (half at the target, then the runner) counts once.
"""
from __future__ import annotations

import math

# Expected rates, from the tests in the README changelog.
EXPECT = {
    "gold_x": {"won": (0.50, "v0.35 rule: 2.4-year hourly replay 50% won (596 attempts; same outcome as 1-minute bars on all 23 days both cover). "
                              "The last 60 days, 61-65% won, were its luckiest stretch (46-attempt windows range 30-65%). Before v0.46: 55%."),
               "stopped": (0.43, "v0.35 rule: 2.4-year hourly replay 43% stopped (258 of 596). Before v0.46: 40%.")},
    "fvg": {"won": (0.57, "v0.48 rule (half off at 2R, the rest to 4R with its stop at +1R, out after 9 hours): 1-minute test Nov 19 - Dec 29 "
                          "41 trades, 59% won; 5-minute test Oct 21 - Dec 29 42 trades, 55% (47 of 83). Before v0.48: 49% (v0.46 rules), 47% (v0.36 rules).")},
    "rsi": {"won": (0.47, "v0.42 rule: 15-minute replay Oct 8 - Dec 29, 43 trades, 47% won; in-sample, as the rule was picked on these bars.")},
}
GOLD_X_TRAIL, GOLD_X_DIRECTION, GOLD_X_STOP = 0.007, "overnight", 0.007    # the 100x rule the expected rates belong to (v0.35)
MIN_N = {"gold_x": 20, "fvg": 20, "rsi": 20}
# Review gates: (trades needed, what is checked)
GATES = {"gold_x": (40, "win rate or stop-outs behind their range after 40 attempts under the v0.35 rule"), "fvg": (60, "loss after 60 trades"),
         "rsi": (60, "loss after 60 trades")}
NAMES = {"gold_x": "100x bot", "fvg": "Sweep + FVG bot", "rsi": "RSI bot"}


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
        bad = (pnl < 0) if bot in ("fvg", "rsi") else (status == "behind")
        if bad:
            status, review = "review due", gate[1]
    return {"bot": NAMES[bot], "measure": measure, "expected": p, "live": live, "n": n, "low": lo, "high": hi,
            "pnl": round(pnl, 2), "status": status, "review": review, "source": src,
            "min_n": MIN_N[bot], "gate_n": gate[0] if gate else None}


def build(gold_x: dict, fvg: dict, rsi: dict | None = None, fvg_since: str | None = None) -> list[dict]:
    from .gold_fvg import whole_trades
    a = [x for x in gold_x["attempts"] if x.get("trail_activate") == GOLD_X_TRAIL
         and x.get("direction") == GOLD_X_DIRECTION and x.get("stop_pct") == GOLD_X_STOP]   # attempts under the current rule
    rows = [_row("gold_x", "won", sum(x["pnl"] > 0 for x in a), len(a), sum(x["pnl"] for x in a)),
            _row("gold_x", "stopped", sum(x["outcome"] in ("stopped", "wiped") for x in a), len(a), sum(x["pnl"] for x in a))]
    ft = [x for x in whole_trades(fvg["trades"]) if not fvg_since or x.get("opened", "") >= fvg_since]   # ISO times in UTC
    rows.append(_row("fvg", "won", sum(x["pnl"] > 0 for x in ft), len(ft), sum(x["pnl"] for x in ft)))
    if rsi is not None:
        rt = rsi["trades"]
        rows.append(_row("rsi", "won", sum(x["pnl"] > 0 for x in rt), len(rt), sum(x["pnl"] for x in rt)))
    return rows
