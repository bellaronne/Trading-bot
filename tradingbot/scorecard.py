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
    "gold_x": {"won": (0.81, "v0.26: trailing stop, 2.4-year hourly replay, 593 days (91% on 46 days of 5-minute bars)"),
               "wiped": (0.16, "v0.26: trailing stop, 2.4-year hourly replay, 593 days")},
    "corrector_weekday": {"won": (0.60, "v0.19/v0.22: 2-year hourly replay (60% won with the Friday close)")},
    "corrector_weekend": {"won": (0.45, "v0.22: 2-year PAXG weekend replay, 206 trades")},
    "fvg": {"won": (0.42, "v0.24: last 30 days of 1-minute bars, opening hours only, 38 trades")},
}
MIN_N = {"gold_x": 20, "corrector_weekday": 20, "corrector_weekend": 8, "fvg": 20}
# Review gates: (trades needed, what is checked)
GATES = {"gold_x": (40, "win rate or wipe-outs behind their range after 40 trailing-stop attempts"), "fvg": (60, "loss after 60 trades"), "corrector_weekend": (16, "loss after 16 weekend trades (about 8 weekends)"),
         "corrector_weekday": (40, "win rate behind its range after 40 trades")}
NAMES = {"gold_x": "100x bot", "corrector_weekday": "Corrector (weekdays)",
         "corrector_weekend": "Corrector (weekends, PAX Gold)", "fvg": "Sweep + FVG bot"}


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
    # for the 100x bot more wipe-outs than expected is the bad direction
    if bot == "gold_x" and measure == "wiped" and status in ("behind", "ahead"):
        status = "ahead" if status == "behind" else "behind"
    gate = GATES.get(bot)
    review = None
    if gate and n >= gate[0]:
        bad = (pnl < 0) if bot in ("fvg", "corrector_weekend") else (status == "behind")
        if bad:
            status, review = "review due", gate[1]
    return {"bot": NAMES[bot], "measure": measure, "expected": p, "live": live, "n": n, "low": lo, "high": hi,
            "pnl": round(pnl, 2), "status": status, "review": review, "source": src,
            "min_n": MIN_N[bot], "gate_n": gate[0] if gate else None}


def build(gold_x: dict, corrector: dict, fvg: dict) -> list[dict]:
    a = [x for x in gold_x["attempts"] if x.get("rule") == "trail"]    # attempts under the v0.26 rule
    rows = [_row("gold_x", "won", sum(x["pnl"] > 0 for x in a), len(a), sum(x["pnl"] for x in a)),
            _row("gold_x", "wiped", sum(x["outcome"] == "wiped" for x in a), len(a), sum(x["pnl"] for x in a))]
    ct = [x for x in corrector["trades"] if x["reason"] not in ("rule change", "reverse")]   # current rule only
    for bot, sel in (("corrector_weekday", [x for x in ct if x.get("market", "GC=F") == "GC=F"]),
                     ("corrector_weekend", [x for x in ct if x.get("market", "GC=F") != "GC=F"])):
        rows.append(_row(bot, "won", sum(x["pnl"] > 0 for x in sel), len(sel), sum(x["pnl"] for x in sel)))
    ft = fvg["trades"]
    rows.append(_row("fvg", "won", sum(x["pnl"] > 0 for x in ft), len(ft), sum(x["pnl"] for x in ft)))
    return rows
