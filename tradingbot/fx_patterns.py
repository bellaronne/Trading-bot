"""Price-action and indicator strategies for the forex sleeve that need full
OHLC candles (not just closes): Fair Value Gaps (ICT) and others.

Every function takes an OHLC panel (dict of DataFrames: open/high/low/close,
columns = pairs) and returns exposures in [-1, 1] decided at each bar's close.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .data import fetch_bars
from .indicators import rsi


def load_ohlc(pairs, range_: str = "20y", interval: str = "1d") -> dict[str, pd.DataFrame]:
    from .fx import yahoo_symbol
    raw = {p: fetch_bars(yahoo_symbol(p), range_=range_, interval=interval) for p in pairs}
    idx = sorted(set.intersection(*(set(df.index) for df in raw.values())))
    return {f: pd.DataFrame({p: raw[p][f].reindex(idx) for p in pairs}).ffill()
            for f in ("open", "high", "low", "close")}


def load_ohlc_hourly(pairs, timeframe: str = "1h", range_: str = "730d") -> dict[str, pd.DataFrame]:
    """Clean OHLC built from Yahoo's hourly FX data (about 2 years).

    Yahoo's *daily* FX candles are unusable for high/low patterns: their close
    is a start-of-day snapshot while high/low span the rest of the day, which
    leaks future prices into a backtest. Hourly bars are consistent, so daily
    and 4-hour candles are rebuilt from them (days end at the 17:00 New York
    roll). The last, still-forming candle is dropped."""
    from .fx import yahoo_symbol
    raw = {p: fetch_bars(yahoo_symbol(p), range_=range_, interval="1h") for p in pairs}
    out = {}
    for f, how in (("open", "first"), ("high", "max"), ("low", "min"), ("close", "last")):
        panel = pd.DataFrame({p: raw[p][f] for p in pairs})
        if timeframe == "1h":
            res = panel
        else:
            ny = panel.tz_convert("America/New_York")
            shifted = ny.shift(freq="7h")              # 17:00 NY becomes midnight
            rule = "1D" if timeframe == "1d" else "4h"
            res = getattr(shifted.resample(rule), how)()
            res = res.shift(freq="-7h").tz_convert("UTC")
        out[f] = res
    idx = out["close"].dropna(how="all").index[:-1]
    out = {f: v.loc[idx].ffill() for f, v in out.items()}
    keep = out["close"].dropna().index
    return {f: v.loc[keep] for f, v in out.items()}


def _atr(px, n=14):
    prev = px["close"].shift()
    tr = np.maximum(px["high"] - px["low"], np.maximum((px["high"] - prev).abs(), (px["low"] - prev).abs()))
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


# ------------------------------------------------------------------ Fair Value Gaps

def _fvg_pair(o, h, l, c, atr, mode, max_age, hold, min_gap_atr, rr, trend):
    n = len(c)
    out = np.zeros(n)
    zones = []                     # [dir, bottom, top, born]
    pos, entry, stop, held = 0, 0.0, 0.0, 0
    for t in range(2, n):
        a = atr[t]
        if a != a:
            continue
        # new gaps formed by candles t-2, t-1, t
        if l[t] > h[t - 2] and (l[t] - h[t - 2]) >= min_gap_atr * a:
            zones.append([1, h[t - 2], l[t], t])
        if h[t] < l[t - 2] and (l[t - 2] - h[t]) >= min_gap_atr * a:
            zones.append([-1, h[t], l[t - 2], t])
        # manage open trade
        if pos:
            held += 1
            hit_stop = (pos > 0 and c[t] < stop) or (pos < 0 and c[t] > stop)
            hit_tgt = rr and ((pos > 0 and c[t] >= entry + rr * (entry - stop)) or
                              (pos < 0 and c[t] <= entry - rr * (stop - entry)))
            if hit_stop or hit_tgt or held >= hold:
                pos = 0
        # look for an entry
        if not pos:
            zones = [z for z in zones if t - z[3] <= max_age]
            for z in reversed(zones):
                d, bot, top, born = z
                if born == t and mode == "retest":
                    continue                            # a retest needs a later candle
                if trend is not None and trend[t] == trend[t] and np.sign(trend[t]) != d:
                    continue
                if mode == "momentum" and born == t:
                    pos, entry, stop = d, c[t], (bot if d > 0 else top)
                elif mode == "retest":
                    touched = (d > 0 and l[t] <= top and c[t] > bot) or (d < 0 and h[t] >= bot and c[t] < top)
                    if touched:
                        pos, entry, stop = d, c[t], (bot - 0.1 * a if d > 0 else top + 0.1 * a)
                elif mode == "fade" and born == t:      # bet the gap gets filled
                    pos, entry, stop = -d, c[t], (c[t] + a if d > 0 else c[t] - a)
                if pos:
                    zones.remove(z)
                    held = 0
                    break
            # gaps closed through are dead
            zones = [z for z in zones if not ((z[0] > 0 and c[t] < z[1]) or (z[0] < 0 and c[t] > z[2]))]
        out[t] = pos
    return out


def fvg(px, mode="retest", max_age=10, hold=5, min_gap_atr=0.1, rr=2.0, trend_window=None):
    atr = _atr(px)
    res = {}
    for p in px["close"]:
        tr = None
        if trend_window:
            cl = px["close"][p]
            tr = (cl - cl.rolling(trend_window).mean()).to_numpy()
        res[p] = _fvg_pair(px["open"][p].to_numpy(), px["high"][p].to_numpy(), px["low"][p].to_numpy(),
                           px["close"][p].to_numpy(), atr[p].to_numpy(), mode, max_age, hold,
                           min_gap_atr, rr, tr)
    return pd.DataFrame(res, index=px["close"].index)


# ------------------------------------------------------------------ others

def bollinger_reversion(px, n=20, k=2.0):
    """Fade closes outside the 20-day 2-sigma band; exit at the middle band."""
    c = px["close"]; m = c.rolling(n).mean(); s = c.rolling(n).std()
    z = (c - m) / s
    out = {}
    for p in c:
        pos, vals = 0.0, []
        for x in z[p].to_numpy():
            if x != x: vals.append(0.0); continue
            if x < -k: pos = 1.0
            elif x > k: pos = -1.0
            elif (pos > 0 and x >= 0) or (pos < 0 and x <= 0): pos = 0.0
            vals.append(pos)
        out[p] = vals
    return pd.DataFrame(out, index=c.index)


def macd_trend(px, fast=12, slow=26, sig=9):
    """MACD line vs its signal line: long above, short below."""
    c = px["close"]
    macd = c.ewm(span=fast, adjust=False).mean() - c.ewm(span=slow, adjust=False).mean()
    return np.sign(macd - macd.ewm(span=sig, adjust=False).mean()).fillna(0.0)


def trend_pullback(px, trend=100, lo=15, hi=85):
    """Trade RSI(2) pullbacks in the direction of the 100-day trend."""
    c = px["close"]; up = c > c.rolling(trend).mean()
    out = {}
    for p in c:
        r = rsi(c[p], 2).to_numpy(); u = up[p].to_numpy()
        pos, vals = 0.0, []
        for x, ui in zip(r, u):
            if x != x: vals.append(0.0); continue
            if pos == 0 and ui and x < lo: pos = 1.0
            elif pos == 0 and not ui and x > hi: pos = -1.0
            elif (pos > 0 and (x > 60 or not ui)) or (pos < 0 and (x < 40 or ui)): pos = 0.0
            vals.append(pos)
        out[p] = vals
    return pd.DataFrame(out, index=c.index)


def inside_bar_breakout(px, hold=5):
    """Inside bar (range inside the prior bar), then trade the close outside the mother bar."""
    h, l, c = px["high"], px["low"], px["close"]
    out = {}
    for p in c:
        H, L, C = h[p].to_numpy(), l[p].to_numpy(), c[p].to_numpy()
        pos, held, mh, ml, mt, sh, sl, vals = 0.0, 0, None, None, 0, 0.0, 0.0, []
        for t in range(len(C)):
            if pos:
                held += 1
                if held >= hold or (pos > 0 and C[t] < sl) or (pos < 0 and C[t] > sh):
                    pos = 0.0
            if not pos and mh is not None:
                if C[t] > mh:
                    pos, held, sh, sl = 1.0, 0, mh, ml
                elif C[t] < ml:
                    pos, held, sh, sl = -1.0, 0, mh, ml
                if pos or t - mt > 3:
                    mh = ml = None
            if t >= 1 and mh is None and H[t] < H[t - 1] and L[t] > L[t - 1]:
                mh, ml, mt = H[t - 1], L[t - 1], t
            vals.append(pos)
        out[p] = vals
    return pd.DataFrame(out, index=c.index)


PATTERN_STRATEGIES = {
    "fvg_retest": lambda px: fvg(px, "retest"),
    "fvg_retest_trend": lambda px: fvg(px, "retest", trend_window=100),
    "fvg_momentum": lambda px: fvg(px, "momentum"),
    "fvg_fade": lambda px: fvg(px, "fade"),
    "bollinger_reversion": bollinger_reversion,
    "macd_trend": macd_trend,
    "trend_pullback": trend_pullback,
    "inside_bar_breakout": inside_bar_breakout,
}
