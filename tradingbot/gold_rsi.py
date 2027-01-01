"""Gold RSI bot on 15-minute bars (owner request 2026-12-22). Sim only, its own $100.

Signals come from the RSI of closed 15-minute gold bars; the trade opens at the next bar's open.
- mode "revert" (mean reversion): long when RSI crosses back up through `low` (it was oversold),
  short when it crosses back down through `high` (it was overbought).
- mode "trend" (momentum): long when RSI crosses up through `high`, short when it crosses down
  through `low`.
Optional trend filter `trend_sma`: longs only above the n-bar average of the close, shorts only below.
Exits: stop `stop_atr` x ATR(14) from entry, target `rr` x that distance, an optional exit when RSI
crosses 50 (`exit_mid`), and a time limit of `max_bars` bars. Within one bar the stop is checked
first (conservative). Risk per trade `risk` of cash, at most `max_leverage` x cash.
`hours` limits new entries to those UTC hours. Costs: spread on entry and exit, plus financing.
Since v0.47 (owner: minimise losses) the bot stops once it is `loss_limit` below its `capital`, the
money it was last given (`python3 -m tradingbot capital`), and waits for the owner.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from .gold_fvg import below_limit
from .indicators import atr, rsi

SYMBOL = "GC=F"
STATE = Path("state/gold_rsi.json")
DEFAULTS = {"start": 100.0, "risk": 0.02, "max_leverage": 10.0, "mode": "revert", "period": 14,
            "low": 30.0, "high": 70.0, "trend_sma": None, "stop_atr": 1.5, "rr": 2.0, "exit_mid": False,
            "max_bars": 32, "hours": None, "spread_bps": 2.0, "financing": 0.025,
            "trail_r": None, "trail_dist_r": None, "loss_limit": None}
RULE_KEYS = [k for k in DEFAULTS if k != "start"]


def new_state(cfg: dict | None = None) -> dict:
    st = {**DEFAULTS, **{k: v for k, v in (cfg or {}).items() if k != "note"}}
    return {**st, "cash": st["start"], "pos": None, "last_bar": None, "trades": [], "stopped": False}


def load(path: Path = STATE, cfg: dict | None = None) -> dict:
    if not path.exists():
        return new_state(cfg)
    st = json.loads(path.read_text())
    st.update({k: v for k, v in {**DEFAULTS, **(cfg or {})}.items() if k in RULE_KEYS})
    return st


def save(st: dict, path: Path = STATE):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(st, indent=2))


def signals(m15: pd.DataFrame, st: dict) -> pd.Series:
    """+1 / -1 on the closed bar that triggers a long / short, else 0."""
    r = rsi(m15["close"], int(st["period"]))
    prev = r.shift(1)
    lo, hi = st["low"], st["high"]
    up = lambda x: (prev < x) & (r >= x)
    dn = lambda x: (prev > x) & (r <= x)
    if st["mode"] == "trend":
        sig = np.where(up(hi), 1, np.where(dn(lo), -1, 0))
    else:
        sig = np.where(up(lo), 1, np.where(dn(hi), -1, 0))
    sig = pd.Series(sig, index=m15.index)
    if st.get("trend_sma"):
        ma = m15["close"].rolling(int(st["trend_sma"])).mean()
        sig = sig.where(((sig > 0) & (m15["close"] > ma)) | ((sig < 0) & (m15["close"] < ma)), 0)
    if st.get("hours"):
        a, b = st["hours"]
        h = m15.index.tz_convert("UTC").hour
        sig = sig.where((h >= a) & (h <= b), 0)
    return sig


def _close(st: dict, px: float, t: str, reason: str) -> dict:
    p = st["pos"]
    gross = p["notional"] * p["side"] * (px / p["entry"] - 1)
    hours = max((pd.Timestamp(t) - pd.Timestamp(p["time"])).total_seconds() / 3600, 0.0)
    pnl = gross - p["notional"] * (st["financing"] * hours / 8760 + st["spread_bps"] / 10_000)
    st["cash"] = round(max(0.0, st["cash"] + pnl), 4)
    pnl -= p.get("entry_cost", 0.0)          # v0.46: the trade's P/L includes its entry cost, paid from cash at the fill
    rec = {"opened": p["time"], "closed": t, "side": "long" if p["side"] > 0 else "short",
           "entry": round(p["entry"], 2), "exit": round(px, 2), "stop": round(p["stop"], 2),
           "target": round(p["target"], 2), "pnl": round(pnl, 2), "reason": reason,
           "equity_after": round(st["cash"], 2)}
    st["trades"].append(rec)
    st["pos"] = None
    if st["cash"] <= 0 or below_limit(st):
        st["stopped"] = True
    return rec


def step(st: dict, m15: pd.DataFrame, now: datetime | None = None) -> dict:
    """Replay closed 15-minute bars after st['last_bar']. Bars still forming at `now` are never used,
    nor is Yahoo's unfinished bar, stamped with its last trade time (21:04:58 when the feed stalled on 2026-12-30)."""
    now = pd.Timestamp(now or datetime.now(timezone.utc))
    m15 = m15.dropna(subset=["close"])
    m15 = m15[(m15.index.second == 0) & (m15.index.minute % 15 == 0)]
    m15 = m15[m15.index + pd.Timedelta(minutes=15) <= now]
    if len(m15) < 60:
        return {"bars": 0, "events": []}
    sig = signals(m15, st).to_numpy()
    r = rsi(m15["close"], int(st["period"])).to_numpy()
    a = atr(m15, 14).to_numpy()
    O, H, L, C = (m15[k].to_numpy() for k in ("open", "high", "low", "close"))
    idx = m15.index
    if st["last_bar"] is None:
        start = len(idx) - 1                       # first run: start from the latest closed bar
    else:
        start = int(idx.searchsorted(pd.Timestamp(st["last_bar"]), side="right"))
    ev = []
    for i in range(max(start, 1), len(idx)):
        if st["stopped"]:
            break
        t, p = idx[i].isoformat(), st["pos"]
        if p is None and sig[i - 1] != 0 and np.isfinite(a[i - 1]):    # signal on the bar just closed
            d, e = int(sig[i - 1]), float(O[i])
            dist = st["stop_atr"] * float(a[i - 1])
            if dist > 0:
                notional = min(st["risk"] * st["cash"] / (dist / e), st["max_leverage"] * st["cash"])
                st["pos"] = p = {"side": d, "entry": e, "stop": e - d * dist, "target": e + d * st["rr"] * dist,
                                 "time": t, "notional": notional, "bars": 0, "risk": dist,
                                 "entry_cost": notional * st["spread_bps"] / 10_000}
                st["cash"] = round(st["cash"] - notional * st["spread_bps"] / 10_000, 4)
                ev.append({"filled": t, "side": "long" if d > 0 else "short", "entry": round(e, 2),
                           "stop": round(p["stop"], 2), "target": round(p["target"], 2)})
        if p:
            p["bars"] += 1
            d = p["side"]
            if (L[i] <= p["stop"]) if d > 0 else (H[i] >= p["stop"]):
                px = min(p["stop"], O[i]) if d > 0 else max(p["stop"], O[i])     # a gap through the stop fills worse
                ev.append(_close(st, float(px), t, "stop"))
            elif (H[i] >= p["target"]) if d > 0 else (L[i] <= p["target"]):
                ev.append(_close(st, p["target"], t, "target"))
            elif st.get("exit_mid") and np.isfinite(r[i]) and ((r[i] >= 50) if d > 0 else (r[i] <= 50)):
                ev.append(_close(st, float(C[i]), t, "rsi 50"))
            elif p["bars"] >= st["max_bars"]:
                ev.append(_close(st, float(C[i]), t, "time"))
            else:
                _trail(st, p, float(H[i]), float(L[i]))     # moves the stop for the next bar
        st["last_bar"] = t
    return {"bars": max(0, len(idx) - max(start, 1)), "events": ev}


def _trail(st: dict, p: dict, high: float, low: float):
    """Optional trailing stop: once the best price is trail_r x the risk in our favour, the stop
    follows it trail_dist_r x the risk behind (it only tightens). Applied from the next bar."""
    act, dist = st.get("trail_r"), st.get("trail_dist_r")
    if not act or dist is None:
        return
    d, risk = p["side"], p.get("risk") or abs(p["target"] - p["entry"]) / st["rr"]
    best = max(p.get("best", p["entry"]), high) if d > 0 else min(p.get("best", p["entry"]), low)
    p["best"] = best
    if d * (best - p["entry"]) >= act * risk:
        new = best - d * dist * risk
        if d * (new - p["stop"]) > 0:
            p["stop"] = new


def equity(st: dict, price: float | None) -> float:
    p = st["pos"]
    if not p or not price:
        return round(st["cash"], 2)
    return round(max(0.0, st["cash"] + p["notional"] * p["side"] * (price / p["entry"] - 1)), 2)


def summary(st: dict, price: float | None = None) -> dict:
    t, p = st["trades"], st["pos"]
    return {"equity": equity(st, price), "start": st["start"], "capital": st.get("capital", st["start"]),
            "capital_since": st.get("capital_since"), "trades": len(t),
            "wins": sum(x["pnl"] > 0 for x in t), "losses": sum(x["pnl"] <= 0 for x in t),
            "win_rate": round(sum(x["pnl"] > 0 for x in t) / len(t), 3) if t else None,
            "position": ({k: (round(v, 2) if isinstance(v, float) else v) for k, v in p.items()} if p else None),
            "last_bar": st["last_bar"], "stopped": st["stopped"], "price": price, "recent": t[-5:]}


def replay(m15: pd.DataFrame, overrides: dict | None = None) -> dict:
    """Backtest: run the rules over all of `m15` from a fresh $100."""
    st = new_state(overrides)
    st["last_bar"] = m15.index[59].isoformat()     # warm-up for RSI, ATR
    step(st, m15, (m15.index[-1] + pd.Timedelta(minutes=15)).to_pydatetime())
    return st


def run_live(cfg: dict | None = None) -> dict:
    from .data import fetch_bars, latest_price
    st = load(cfg=cfg)
    m15 = fetch_bars(SYMBOL, range_="1mo", interval="15m", use_cache=False)
    out = step(st, m15)
    save(st)
    return {**out, "summary": summary(st, latest_price(SYMBOL))}
