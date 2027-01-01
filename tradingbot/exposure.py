"""How much gold the gold bots hold together, and whether they pull the same way
(owner-delegated, 2026-12-17). The corrector bot was removed on 2026-12-17 (owner).
"""
from __future__ import annotations



def _side(x: int) -> str:
    return "long" if x > 0 else "short"


def snapshot(gx: dict, fvg: dict, price: float) -> list[dict]:
    """One row per bot with an open position (plus a total row): side and gold held in dollars."""
    rows = []
    if gx.get("open"):
        o = gx["open"]
        rows.append({"bot": "100x bot", "side": _side(o["side"]), "gold_usd": o["ounces"] * price * o["side"],
                     "market": "GC=F"})
    if fvg.get("pos"):
        p = fvg["pos"]
        rows.append({"bot": "Sweep + FVG bot", "side": _side(p["side"]), "gold_usd": p["notional"] * price / p["entry"] * p["side"],
                     "market": "GC=F"})
    net = sum(r["gold_usd"] for r in rows)
    gross = sum(abs(r["gold_usd"]) for r in rows)
    sides = {r["side"] for r in rows}
    together = None if len(rows) < 2 else ("all the same way" if len(sides) == 1 else "against each other")
    rows.append({"bot": "Total", "side": None if not rows else _side(1 if net >= 0 else -1), "gold_usd": net,
                 "gross_usd": gross, "together": together, "market": None})
    return rows
