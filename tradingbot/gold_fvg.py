"""Gold liquidity-sweep + fair value gap bot (ICT style; sim only, owner request 2026-12-17).

A third $100 gold bankroll (Yahoo GC=F), replayed on hourly bars:
1. Liquidity: the previous day's high/low (days roll at 17:00 New York), the Asian
   range (23:00-06:59 UTC, usable from 07:00) and the latest confirmed swing high/low
   (2 bars each side). A sweep is an hourly bar between 07:00 and 16:59 UTC that trades
   through a level and closes back inside it.
2. After a sweep of a high (low), wait up to 6 bars for a bearish (bullish) fair value gap:
   a gap between bar k-2 and bar k of at least 0.4x the average hourly range.
3. Place a limit order at the gap's near edge, valid for 12 bars; cancel it if price
   reaches the target first. Stop just beyond the sweep's extreme; target 2x the risk.
   Out after 48 bars at the market if neither is hit; the stop is assumed first when one
   bar touches both.
4. Size: risk 2% of the bankroll to the stop, at most 5x leverage. Costs 2 bp per fill
   and 2.5%/yr financing.

Tested on 2.4 years of hourly bars by replaying this code: 101 trades (about one a week),
35% won (62 stops, 31 targets, 8 time exits), $100 became $82 with a worst fall of -24%,
and both halves of the data lost. Single liquidity types were no better ($94-98), and
a 3:1 target lost too ($84). There is no edge in this test; it runs as an owner-requested
experiment, like the FVG strategies that failed on forex in v0.7.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

SYMBOL = "GC=F"
STATE = Path("state/gold_fvg.json")
DEFAULTS = {"start": 100.0, "risk": 0.02, "max_leverage": 5.0, "rr": 2.0, "min_gap_atr": 0.4,
            "wait_fvg": 6, "wait_fill": 12, "max_bars": 48, "session": [7, 16],
            "spread_bps": 2.0, "financing": 0.025}
RULE_KEYS = [k for k in DEFAULTS if k != "start"]


def new_state(cfg: dict | None = None) -> dict:
    st = {**DEFAULTS, **{k: v for k, v in (cfg or {}).items() if k != "note"}}
    return {**st, "cash": st["start"], "setup": None, "pos": None, "last_bar": None, "trades": [], "stopped": False}


def load(path: Path = STATE, cfg: dict | None = None) -> dict:
    if not path.exists():
        return new_state(cfg)
    st = json.loads(path.read_text())
    st.update({k: v for k, v in {**DEFAULTS, **(cfg or {})}.items() if k in RULE_KEYS})
    return st


def save(st: dict, path: Path = STATE):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(st, indent=2))


def levels(h: pd.DataFrame) -> pd.DataFrame:
    """Liquidity levels known before each bar closes (causal: uses earlier bars only,
    except the Asian range, which is complete from 07:00 UTC)."""
    H, L = h["high"].to_numpy(), h["low"].to_numpy()
    n = len(h)
    day = pd.Index((h.index.tz_convert("America/New_York") + pd.Timedelta(hours=7)).date)
    dh, dl = h["high"].groupby(day).max(), h["low"].groupby(day).min()
    pdh, pdl = dh.shift(1).reindex(day).to_numpy(), dl.shift(1).reindex(day).to_numpy()
    hr = h.index.hour.to_numpy()
    ah, al = np.full(n, np.nan), np.full(n, np.nan)
    cur, hi, lo, done = None, -np.inf, np.inf, False
    for i in range(n):
        if day[i] != cur:
            cur, hi, lo, done = day[i], -np.inf, np.inf, False
        if (hr[i] >= 23 or hr[i] < 7) and not done:
            hi, lo = max(hi, H[i]), min(lo, L[i])
        elif not (hr[i] >= 23 or hr[i] < 7):
            done = True
            if np.isfinite(hi):
                ah[i], al[i] = hi, lo
    sh, sl = np.full(n, np.nan), np.full(n, np.nan)
    a, b = np.nan, np.nan
    for i in range(n):
        sh[i], sl[i] = a, b                      # levels confirmed before bar i
        j = i - 2
        if j >= 2 and i + 0 < n:
            if H[j] > max(H[j - 2], H[j - 1], H[j + 1], H[j + 2]):
                a = H[j]
            if L[j] < min(L[j - 2], L[j - 1], L[j + 1], L[j + 2]):
                b = L[j]
    rng = (h["high"] - h["low"]).rolling(24).mean().to_numpy()
    return pd.DataFrame({"pdh": pdh, "pdl": pdl, "ah": ah, "al": al, "sh": sh, "sl": sl, "rng": rng}, index=h.index)


def _sweep(bar, lv) -> tuple[int, float, str] | None:
    """(direction to trade, sweep extreme, level name) or None."""
    for name, hi_k, lo_k in (("previous day", "pdh", "pdl"), ("Asian range", "ah", "al"), ("swing", "sh", "sl")):
        hi, lo = lv[hi_k], lv[lo_k]
        if pd.notna(hi) and bar["high"] > hi and bar["close"] < hi:
            return -1, float(bar["high"]), f"{name} high"
        if pd.notna(lo) and bar["low"] < lo and bar["close"] > lo:
            return 1, float(bar["low"]), f"{name} low"
    return None


def _close(st: dict, px: float, t: str, reason: str) -> dict:
    p = st["pos"]
    gross = p["notional"] * p["side"] * (px / p["entry"] - 1)
    hours = max((pd.Timestamp(t) - pd.Timestamp(p["time"])).total_seconds() / 3600, 0.0)
    pnl = gross - p["notional"] * (st["financing"] * hours / 8760 + st["spread_bps"] / 10_000)
    st["cash"] = round(max(0.0, st["cash"] + pnl), 4)
    rec = {"opened": p["time"], "closed": t, "side": "long" if p["side"] > 0 else "short", "level": p["level"],
           "entry": round(p["entry"], 2), "exit": round(px, 2), "stop": round(p["stop"], 2),
           "target": round(p["target"], 2), "pnl": round(pnl, 2), "reason": reason, "equity_after": round(st["cash"], 2)}
    st["trades"].append(rec)
    st["pos"] = None
    if st["cash"] <= 0:
        st["stopped"] = True
    return rec


def step(st: dict, hourly: pd.DataFrame, now: datetime | None = None) -> dict:
    """Replay completed hourly bars after st['last_bar']."""
    now = pd.Timestamp(now or datetime.now(timezone.utc))
    h = hourly.dropna(subset=["close"])
    h = h[(h.index.minute == 0) & (h.index + pd.Timedelta(hours=1) <= now)]
    if len(h) < 30:
        return {"bars": 0, "events": []}
    lv = levels(h)
    new = h.index[-1:] if st["last_bar"] is None else h.index[h.index > pd.Timestamp(st["last_bar"])]
    pos_of = {ts: i for i, ts in enumerate(h.index)}
    ev = []
    s0, s1 = st["session"]
    for ts in new:
        if st["stopped"]:
            break
        i, bar, t = pos_of[ts], h.loc[ts], ts.isoformat()
        p, su = st["pos"], st["setup"]
        if p:                                                    # manage the open trade
            p["bars"] += 1
            d = p["side"]
            if (bar["low"] <= p["stop"]) if d > 0 else (bar["high"] >= p["stop"]):
                ev.append(_close(st, p["stop"], t, "stop"))
            elif p["bars"] > 1 and ((bar["high"] >= p["target"]) if d > 0 else (bar["low"] <= p["target"])):
                ev.append(_close(st, p["target"], t, "target"))
            elif p["bars"] >= st["max_bars"]:
                ev.append(_close(st, float(bar["close"]), t, "time"))
        elif su and su["stage"] == "order":                      # pending limit order
            su["bars"] += 1
            d, e = su["side"], su["entry"]
            if (bar["low"] <= e) if d > 0 else (bar["high"] >= e):
                notional = min(st["risk"] * st["cash"] / (abs(e - su["stop"]) / e), st["max_leverage"] * st["cash"])
                st["pos"] = {"side": d, "entry": e, "stop": su["stop"], "target": su["target"], "time": t,
                             "notional": notional, "bars": 1, "level": su["level"]}
                st["cash"] = round(st["cash"] - notional * st["spread_bps"] / 10_000, 4)
                st["setup"] = None
                ev.append({"filled": t, "side": "long" if d > 0 else "short", "entry": round(e, 2),
                           "stop": round(su["stop"], 2), "target": round(su["target"], 2), "level": su["level"]})
                p = st["pos"]
                if (bar["low"] <= p["stop"]) if d > 0 else (bar["high"] >= p["stop"]):
                    ev.append(_close(st, p["stop"], t, "stop"))   # fill bar also hit the stop
            elif ((bar["high"] >= su["target"]) if d > 0 else (bar["low"] <= su["target"])) or su["bars"] >= st["wait_fill"]:
                st["setup"] = None
        elif su and su["stage"] == "swept":                      # waiting for a fair value gap
            su["bars"] += 1
            d = su["side"]
            su["extreme"] = max(su["extreme"], float(bar["high"])) if d < 0 else min(su["extreme"], float(bar["low"]))
            r = lv["rng"].iloc[i]
            hk2, lk2 = h["high"].iloc[i - 2], h["low"].iloc[i - 2]
            gap = (bar["low"] - hk2) if d > 0 else (lk2 - bar["high"])
            if pd.notna(r) and gap > 0 and gap >= st["min_gap_atr"] * r:
                e = float(bar["low"]) if d > 0 else float(bar["high"])
                stop = su["extreme"] - 0.1 * r if d > 0 else su["extreme"] + 0.1 * r
                risk = abs(e - stop)
                if 0 < risk / e <= 0.03:
                    st["setup"] = {"stage": "order", "side": d, "entry": e, "stop": stop, "target": e + d * st["rr"] * risk,
                                   "bars": 0, "level": su["level"], "gap_bar": t}
                else:
                    st["setup"] = None
            elif su["bars"] >= st["wait_fvg"]:
                st["setup"] = None
        if not st["pos"] and not (st["setup"] and st["setup"]["stage"] == "order") and s0 <= ts.hour <= s1:
            sw = _sweep(bar, lv.iloc[i])                         # a new sweep replaces a waiting one
            if sw:
                st["setup"] = {"stage": "swept", "side": sw[0], "extreme": sw[1], "level": sw[2], "bars": 0, "time": t}
        st["last_bar"] = t
    return {"bars": len(new), "events": ev}


def equity(st: dict, price: float | None) -> float:
    p = st["pos"]
    if not p or not price:
        return round(st["cash"], 2)
    return round(max(0.0, st["cash"] + p["notional"] * p["side"] * (price / p["entry"] - 1)), 2)


def summary(st: dict, price: float | None = None) -> dict:
    t, p, su = st["trades"], st["pos"], st["setup"]
    return {"equity": equity(st, price), "start": st["start"], "trades": len(t),
            "wins": sum(x["pnl"] > 0 for x in t), "losses": sum(x["pnl"] <= 0 for x in t),
            "win_rate": round(sum(x["pnl"] > 0 for x in t) / len(t), 3) if t else None,
            "position": ({k: (round(v, 2) if isinstance(v, float) else v) for k, v in p.items()} if p else None),
            "waiting": ({"stage": su["stage"], "side": "long" if su["side"] > 0 else "short", "level": su["level"]}
                        if su else None),
            "last_bar": st["last_bar"], "stopped": st["stopped"], "price": price, "recent": t[-5:]}


def run_live(cfg: dict | None = None) -> dict:
    from .data import fetch_bars, latest_price
    st = load(cfg=cfg)
    hourly = fetch_bars(SYMBOL, range_="3mo", interval="60m", use_cache=False)
    out = step(st, hourly)
    save(st)
    return {**out, "summary": summary(st, latest_price(SYMBOL))}
