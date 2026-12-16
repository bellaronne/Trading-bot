"""Gold corrector bot: many hourly trades to offset the 100x bot (sim only, owner request 2026-12-16).

A second $100 bankroll that trades gold (Yahoo GC=F) on hourly bars:
- signal: the 6-hour EMA of the close above the 15-hour EMA -> long, below -> short.
  It is always in the market and reverses when the EMAs cross (about 1.3 reversals a day);
- it ignores the 100x bot's daily trend direction on purpose. On the 89 days in the last
  2.4 years when the 100x bot's direction lost more than 1% (its wipe-out days), this rule
  made money on 71% of them; a trend-filtered version lost on 97% of them;
- leverage 3x: in the 2.4-year hourly test 3x ended about where 5x did ($283 vs $296 per
  $100) with a much smaller worst fall (-47% vs -68%); 10x lost 67%;
- costs: 2 bp of notional per fill (a reversal is two fills) and 2.5%/yr financing.

Each run replays every hourly bar completed since the last run, in order, deciding from
closed bars only and filling at that bar's close, so the run time does not change the
trades. A bar that would wipe the bankroll at its high/low closes the position at the
wipe price and stops the bot.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

SYMBOL = "GC=F"
STATE = Path("state/gold_corrector.json")
DEFAULTS = {"start": 100.0, "leverage": 3.0, "fast": 6, "slow": 15, "spread_bps": 2.0, "financing": 0.025}


def new_state(cfg: dict | None = None) -> dict:
    st = {**DEFAULTS, **{k: v for k, v in (cfg or {}).items() if k != "note"}}
    return {**st, "cash": st["start"], "pos": None, "last_bar": None, "trades": [], "stopped": False}


def load(path: Path = STATE, cfg: dict | None = None) -> dict:
    return json.loads(path.read_text()) if path.exists() else new_state(cfg)


def save(st: dict, path: Path = STATE):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(st, indent=2))


def signals(closes: pd.Series, fast: int, slow: int) -> pd.Series:
    """+1 / -1 per completed hourly bar (0 where the EMAs are level)."""
    import numpy as np
    return np.sign(closes.ewm(span=fast).mean() - closes.ewm(span=slow).mean())


def _hours(a: str, b: str) -> float:
    return max((pd.Timestamp(b) - pd.Timestamp(a)).total_seconds() / 3600, 0.0)


def _close(st: dict, px: float, t: str, reason: str) -> dict:
    p = st["pos"]
    gross = p["notional"] * p["side"] * (px / p["entry"] - 1)
    fin = p["notional"] * st["financing"] * _hours(p["time"], t) / 8760
    fee = p["notional"] * st["spread_bps"] / 10_000
    pnl = gross - fin - fee
    st["cash"] = round(max(0.0, st["cash"] + pnl), 4)
    rec = {"opened": p["time"], "closed": t, "side": "long" if p["side"] > 0 else "short",
           "entry": round(p["entry"], 2), "exit": round(px, 2), "notional": round(p["notional"], 2),
           "pnl": round(pnl, 2), "reason": reason, "equity_after": round(st["cash"], 2)}
    st["trades"].append(rec)
    st["pos"] = None
    return rec


def _open(st: dict, side: int, px: float, t: str):
    notional = st["cash"] * st["leverage"]
    st["cash"] = round(st["cash"] - notional * st["spread_bps"] / 10_000, 4)
    st["pos"] = {"side": side, "entry": px, "time": t, "notional": notional}


def step(st: dict, hourly: pd.DataFrame, now: datetime | None = None) -> dict:
    """Replay completed hourly bars after st['last_bar']. The bar that is still
    forming (its hour has not ended at `now`) is never used."""
    now = pd.Timestamp(now or datetime.now(timezone.utc))
    h = hourly.dropna(subset=["close"])
    h = h[(h.index.minute == 0) & (h.index + pd.Timedelta(hours=1) <= now)]
    sig = signals(h["close"], int(st["fast"]), int(st["slow"]))
    new = h.index if st["last_bar"] is None else h.index[h.index > pd.Timestamp(st["last_bar"])]
    if st["last_bar"] is None:
        new = new[-1:]                       # first run: start trading from the latest closed bar
    out = {"bars": len(new), "closed": [], "opened": []}
    for ts in new:
        if st["stopped"]:
            break
        bar, t = h.loc[ts], ts.isoformat()
        p = st["pos"]
        if p:
            wipe = p["entry"] * (1 - p["side"] * st["cash"] / p["notional"])
            hit = bar["low"] <= wipe if p["side"] > 0 else bar["high"] >= wipe
            if hit:
                out["closed"].append(_close(st, wipe, t, "wiped"))
                st["stopped"] = True
                break
        want = int(sig.loc[ts])
        if st["pos"] and want != st["pos"]["side"]:
            out["closed"].append(_close(st, float(bar["close"]), t, "reverse"))
        if want and not st["pos"] and st["cash"] > 0:
            _open(st, want, float(bar["close"]), t)
            out["opened"].append({"time": t, "side": "long" if want > 0 else "short", "price": round(float(bar["close"]), 2)})
        st["last_bar"] = t
    return out


def equity(st: dict, price: float | None) -> float:
    p = st["pos"]
    if not p or not price:
        return round(st["cash"], 2)
    return round(max(0.0, st["cash"] + p["notional"] * p["side"] * (price / p["entry"] - 1)), 2)


def summary(st: dict, price: float | None = None) -> dict:
    t = st["trades"]
    p = st["pos"]
    return {"equity": equity(st, price), "start": st["start"], "cash": round(st["cash"], 2),
            "trades": len(t), "wins": sum(x["pnl"] > 0 for x in t), "losses": sum(x["pnl"] <= 0 for x in t),
            "position": ({"side": "long" if p["side"] > 0 else "short", "entry": round(p["entry"], 2),
                          "since": p["time"], "notional": round(p["notional"], 2)} if p else None),
            "last_bar": st["last_bar"], "stopped": st["stopped"], "price": price, "recent": t[-5:]}


def run_live(cfg: dict | None = None) -> dict:
    from .data import fetch_bars, latest_price
    st = load(cfg=cfg)
    hourly = fetch_bars(SYMBOL, range_="1mo", interval="60m", use_cache=False)
    out = step(st, hourly)
    save(st)
    return {**out, "summary": summary(st, latest_price(SYMBOL))}
