"""Gold corrector bot: one trade a day to offset the 100x bot (sim only, owner requests 2026-12-16/17).

A second $100 bankroll that trades gold (Yahoo GC=F), replayed on hourly bars:
- once a day, at the close of the 07:00 UTC hourly bar (London morning, 09:00 in South Africa),
  open one trade in the direction of the 6-hour vs 15-hour EMA of the hourly close;
- take profit at 2x the average hourly range of the last 24 bars, stop at 3x that range,
  otherwise close after 22 bars, before the next day's entry. When one bar touches both,
  the stop is assumed first;
- leverage 3x; costs 2 bp of notional per fill and 2.5%/yr financing.

2.4 years of hourly bars (593 trades): 62% of trades won (63% in the first 60% of the data,
60% in the last 40%), $100 became about $250 with a worst fall of -42%, and it made money on
64% of the days the 100x bot's direction lost more than 1%. The always-in-market version it
replaced (v0.18) made about $325 but won only 32% of trades. Neighbouring entry hours
(06:00, 08:00) and a 12-bar hold gave 58-62% winners and $180-260, so the result is not one
lucky setting, but a 60% win rate is the edge of what the data supports.

Each run replays every hourly bar completed since the last run, in order, deciding from
closed bars only and filling at that bar's close (or at the stop / target price), so the run
time does not change the trades. A bar that would wipe the bankroll stops the bot.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

SYMBOL = "GC=F"
STATE = Path("state/gold_corrector.json")
DEFAULTS = {"start": 100.0, "leverage": 3.0, "fast": 6, "slow": 15, "spread_bps": 2.0, "financing": 0.025,
            "entry_hour_utc": 7, "tp_atr": 2.0, "sl_atr": 3.0, "max_bars": 22, "atr_bars": 24}


def new_state(cfg: dict | None = None) -> dict:
    st = {**DEFAULTS, **{k: v for k, v in (cfg or {}).items() if k != "note"}}
    return {**st, "cash": st["start"], "pos": None, "last_bar": None, "trades": [], "stopped": False}


def load(path: Path = STATE, cfg: dict | None = None) -> dict:
    if not path.exists():
        return new_state(cfg)
    st = json.loads(path.read_text())
    for k, v in {**DEFAULTS, **{k: v for k, v in (cfg or {}).items() if k != "note"}}.items():
        if k not in ("start",) and (k not in st or k in ("entry_hour_utc", "tp_atr", "sl_atr", "max_bars", "atr_bars")):
            st[k] = v                         # rule settings follow the config; money fields never do
    return st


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


def _open(st: dict, side: int, px: float, t: str, rng: float):
    notional = st["cash"] * st["leverage"]
    st["cash"] = round(st["cash"] - notional * st["spread_bps"] / 10_000, 4)
    st["pos"] = {"side": side, "entry": px, "time": t, "notional": notional, "bars": 0,
                 "take_profit": px * (1 + side * st["tp_atr"] * rng), "stop": px * (1 - side * st["sl_atr"] * rng)}


def step(st: dict, hourly: pd.DataFrame, now: datetime | None = None) -> dict:
    """Replay completed hourly bars after st['last_bar']. The bar that is still
    forming (its hour has not ended at `now`) is never used."""
    now = pd.Timestamp(now or datetime.now(timezone.utc))
    h = hourly.dropna(subset=["close"])
    h = h[(h.index.minute == 0) & (h.index + pd.Timedelta(hours=1) <= now)]
    sig = signals(h["close"], int(st["fast"]), int(st["slow"]))
    rng = ((h["high"] - h["low"]).rolling(int(st["atr_bars"])).mean() / h["close"])
    new = h.index if st["last_bar"] is None else h.index[h.index > pd.Timestamp(st["last_bar"])]
    if st["last_bar"] is None:
        new = new[-1:]                       # first run: start from the latest closed bar
    out = {"bars": len(new), "closed": [], "opened": []}
    for ts in new:
        if st["stopped"]:
            break
        bar, t = h.loc[ts], ts.isoformat()
        p = st["pos"]
        if p and "take_profit" not in p:     # a position from the v0.18 always-in rule
            out["closed"].append(_close(st, float(bar["close"]), t, "rule change"))
            p = None
        if p:
            p["bars"] += 1
            wipe = p["entry"] * (1 - p["side"] * st["cash"] / p["notional"])
            stop = max(p["stop"], wipe) if p["side"] > 0 else min(p["stop"], wipe)
            if (bar["low"] <= stop) if p["side"] > 0 else (bar["high"] >= stop):
                out["closed"].append(_close(st, stop, t, "wiped" if stop == wipe else "stop"))
                if stop == wipe:
                    st["stopped"] = True
                    break
            elif (bar["high"] >= p["take_profit"]) if p["side"] > 0 else (bar["low"] <= p["take_profit"]):
                out["closed"].append(_close(st, p["take_profit"], t, "target"))
            elif p["bars"] >= int(st["max_bars"]):
                out["closed"].append(_close(st, float(bar["close"]), t, "time"))
        want, r = int(sig.loc[ts]), rng.loc[ts]
        if (not st["pos"] and ts.hour == int(st["entry_hour_utc"]) and want and st["cash"] > 0
                and pd.notna(r) and r > 0):
            _open(st, want, float(bar["close"]), t, float(r))
            out["opened"].append({"time": t, "side": "long" if want > 0 else "short",
                                  "price": round(float(bar["close"]), 2),
                                  "take_profit": round(st["pos"]["take_profit"], 2), "stop": round(st["pos"]["stop"], 2)})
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
            "win_rate": round(sum(x["pnl"] > 0 for x in t) / len(t), 3) if t else None,
            "position": ({"side": "long" if p["side"] > 0 else "short", "entry": round(p["entry"], 2),
                          "since": p["time"], "notional": round(p["notional"], 2),
                          "take_profit": round(p["take_profit"], 2) if "take_profit" in p else None,
                          "stop": round(p["stop"], 2) if "stop" in p else None} if p else None),
            "last_bar": st["last_bar"], "stopped": st["stopped"], "price": price, "recent": t[-5:]}


def run_live(cfg: dict | None = None) -> dict:
    from .data import fetch_bars, latest_price
    st = load(cfg=cfg)
    hourly = fetch_bars(SYMBOL, range_="3mo", interval="60m", use_cache=False)
    out = step(st, hourly)
    save(st)
    return {**out, "summary": summary(st, latest_price(SYMBOL))}
