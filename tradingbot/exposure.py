"""How much gold the three gold bots hold together, and whether they pull the same way
(owner-delegated, 2026-12-17). The corrector was meant to offset the 100x bot; over 2.4
years of hourly bars it was on the opposite side only 45% of the time (60% of those trades
won, 63% of the same-side ones), so it diversifies more than it hedges.
"""
from __future__ import annotations

import pandas as pd


def _side(x: int) -> str:
    return "long" if x > 0 else "short"


def snapshot(gx: dict, corr: dict, fvg: dict, price: float, weekend_price: float | None = None) -> list[dict]:
    """One row per bot with an open position (plus a total row): side and gold held in dollars."""
    rows = []
    if gx.get("open"):
        o = gx["open"]
        rows.append({"bot": "100x bot", "side": _side(o["side"]), "gold_usd": o["ounces"] * price * o["side"],
                     "market": "GC=F"})
    if corr.get("pos"):
        p = corr["pos"]
        px = weekend_price if p.get("inst", "GC=F") != "GC=F" and weekend_price else price
        rows.append({"bot": "Corrector", "side": _side(p["side"]), "gold_usd": p["notional"] * px / p["entry"] * p["side"],
                     "market": p.get("inst", "GC=F")})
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


def corrector_vs_x(gx: dict, corr: dict) -> dict:
    """For each closed corrector trade, the 100x bot's side at the time it opened."""
    spans = [(pd.Timestamp(a["opened"]), pd.Timestamp(a["closed"]), 1 if a["side"] == "long" else -1) for a in gx["attempts"]]
    if gx.get("open"):
        spans.append((pd.Timestamp(gx["open"]["time"]), pd.Timestamp.now(tz="UTC"), gx["open"]["side"]))
    same = opp = 0
    pnl = {"same": 0.0, "opposite": 0.0}
    for t in corr["trades"]:
        if t["reason"] in ("rule change", "reverse"):
            continue
        ts = pd.Timestamp(t["opened"])
        s = next((sd for a, b, sd in spans if a <= ts <= b), None)
        if s is None:
            continue
        mine = 1 if t["side"] == "long" else -1
        key = "same" if mine == s else "opposite"
        same, opp = same + (key == "same"), opp + (key == "opposite")
        pnl[key] += t["pnl"]
    n = same + opp
    return {"trades": n, "opposite": opp, "same": same, "share_opposite": opp / n if n else None,
            "pnl_opposite": round(pnl["opposite"], 2), "pnl_same": round(pnl["same"], 2), "expected_share_opposite": 0.45}
