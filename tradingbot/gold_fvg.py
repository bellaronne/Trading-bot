"""Gold liquidity-sweep + fair value gap bot (ICT style; sim only, owner requests 2026-12-17).

A third $100 gold bankroll (Yahoo GC=F) on two timeframes, replayed bar by bar:
1. 15-minute layer (liquidity and the sweep): levels are the previous day's high/low (days
   roll at 17:00 New York), the Asian range (23:00-06:59 UTC, usable from 07:00) and the
   latest confirmed 15-minute swing high/low (2 bars each side). A sweep is a 15-minute bar
   that trades through a level and closes back inside it, starting in the opening hours of
   Tokyo (08:00-11:59 Tokyo time, since v0.36), London (07:00-10:59 London time) or New York
   (08:00-11:59 New York time; each an hour shorter before v0.40), when moves are biggest (v0.24; before that any time
   07:00-16:59 UTC). In the Tokyo window the Asian range is not yet complete, so only the
   previous day's high/low and swings can be swept there. It is acted on only once that
   15-minute bar has closed.
2. 1-minute layer (the entry): after a sweep of a high (low), wait up to 120 minutes (60 before v0.33) for a
   bearish (bullish) 1-minute fair value gap (bar k-2 to bar k) of at least 0.5x the average
   1-minute range of the last hour. A limit order goes at the gap's near edge, valid for 90
   minutes (30 before v0.40), cancelled if price reaches the target first.
3. Stop just beyond the sweep's extreme (plus one average 1-minute range). Since v0.48 (owner: the most
   proficient method so far) half the trade comes off at 2x the risk; the other half's stop moves to 1x
   the risk in profit and it runs to 4x the risk (`partial`, `runner_rr`, `runner_stop_r`); out after
   9 hours otherwise (`max_bars`). Before v0.48 all of it at 2x, out after 4 hours. The stop is
   assumed first when one minute touches both.
4. Size: risk a share of the bankroll to the stop, capped at a leverage (both in tradingbot.json; since v0.44 25% and 20x,
   so the cap sets the size on almost every trade; since v0.47 1% and 5x, owner: minimise losses). Costs 2 bp per fill and
   2.5%/yr financing. Since v0.46 a bar that opens beyond the stop fills at its open, and with `friday_close_ny` nothing is
   held or left working over the weekend. Since v0.47 the bot stops (`stopped`) once it is `loss_limit` below its `capital`,
   the money it was last given (`python3 -m tradingbot capital`), and waits for the owner.
5. Trend filter (v0.32 `bias: "sma5"`, v0.33 `"sma3"`): a sweep is taken only in the direction
   of the daily trend: long when the last completed New York day closed above its 3-day
   average, short below. At most 2 trades a New York day (v0.33, `max_trades_day`). Optional and off: a trailing stop (v0.31), mid-gap entries, other stop buffers and
   a subset of levels (`trail_*`, `entry_frac`, `stop_buffer`, `levels`).

Yahoo keeps only about 30 days of 1-minute gold bars, so the test sample is small (see the
README changelog). An earlier hourly version (v0.20) lost money over 2.4 years.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

SYMBOL = "GC=F"
STATE = Path("state/gold_fvg.json")
DEFAULTS = {"start": 100.0, "risk": 0.02, "max_leverage": 5.0, "rr": 2.0, "min_gap_atr": 0.5,
            "wait_fvg": 60, "wait_fill": 30, "max_bars": 240, "session": [7, 16],
            "windows": [["Europe/London", 7, 9], ["America/New_York", 8, 10]],
            "spread_bps": 2.0, "financing": 0.025, "trail_activate_r": None, "trail_distance_r": None,
            "stop_buffer": 1.0, "entry_frac": 0.0, "bias": None, "levels": None, "max_trades_day": None,
            "sweep_min": None, "sweep_max": None, "min_stop": None, "max_stop": None, "friday_close_ny": None, "loss_limit": None,
            "vol_min": None, "first_only": False, "partial": None, "runner_rr": 4.0, "runner_stop_r": 0.0}
RULE_KEYS = [k for k in DEFAULTS if k != "start"]


def new_state(cfg: dict | None = None) -> dict:
    st = {**DEFAULTS, **{k: v for k, v in (cfg or {}).items() if k != "note"}}
    return {**st, "cash": st["start"], "setup": None, "pos": None, "last_bar": None, "trades": [], "stopped": False,
            "timeframe": "15m+1m"}


def load(path: Path = STATE, cfg: dict | None = None) -> dict:
    if not path.exists():
        return new_state(cfg)
    st = json.loads(path.read_text())
    st.update({k: v for k, v in {**DEFAULTS, **(cfg or {})}.items() if k in RULE_KEYS})
    if st.get("timeframe") != "15m+1m":         # v0.20 ran on hourly bars: drop its unfilled setup
        if not st["pos"]:
            st["setup"] = None
        st["timeframe"] = "15m+1m"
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


def _sweep(bar, lv, allowed=None) -> tuple[int, float, str, float] | None:
    """(direction to trade, sweep extreme, level name, level price) or None."""
    for name, hi_k, lo_k in (("previous day", "pdh", "pdl"), ("Asian range", "ah", "al"), ("swing", "sh", "sl")):
        if allowed and name not in allowed:
            continue
        hi, lo = lv[hi_k], lv[lo_k]
        if pd.notna(hi) and bar["high"] > hi and bar["close"] < hi:
            return -1, float(bar["high"]), f"{name} high", float(hi)
        if pd.notna(lo) and bar["low"] < lo and bar["close"] > lo:
            return 1, float(bar["low"]), f"{name} low", float(lo)
    return None


def _close(st: dict, px: float, t: str, reason: str) -> dict:
    p = st["pos"]
    gross = p["notional"] * p["side"] * (px / p["entry"] - 1)
    hours = max((pd.Timestamp(t) - pd.Timestamp(p["time"])).total_seconds() / 3600, 0.0)
    pnl = gross - p["notional"] * (st["financing"] * hours / 8760 + st["spread_bps"] / 10_000)
    st["cash"] = round(max(0.0, st["cash"] + pnl), 4)
    pnl -= p.get("entry_cost", 0.0)          # v0.46: the trade's P/L includes its entry cost, paid from cash at the fill
    rec = {"opened": p["time"], "closed": t, "side": "long" if p["side"] > 0 else "short", "level": p["level"],
           "entry": round(p["entry"], 2), "exit": round(px, 2), "stop": round(p["stop"], 2),
           "target": round(p["target"], 2), "pnl": round(pnl, 2), "reason": reason, "equity_after": round(st["cash"], 2)}
    st["trades"].append(rec)
    st["pos"] = None
    if st["cash"] <= 0 or below_limit(st):
        st["stopped"] = True
    return rec


def below_limit(st: dict) -> bool:
    """v0.47 (owner: minimise losses): True once cash is `loss_limit` or more below the bot's `capital`."""
    lim = st.get("loss_limit")
    return bool(lim) and st["cash"] <= st.get("capital", st["start"]) * (1 - lim)


def _take_part(st: dict, p: dict, t: str) -> dict:
    """Partial take-profit (on since v0.48): book `partial` of the trade at the rr target, then let
    the rest run to runner_rr x the risk with its stop moved to runner_stop_r x the risk (0 = entry)."""
    whole, d, risk = p["notional"], p["side"], p["risk"]
    cost = p.get("entry_cost", 0.0)
    st["pos"] = {**p, "notional": whole * st["partial"], "entry_cost": cost * st["partial"]}
    rec = _close(st, p["target"], t, "target (part)")
    st["pos"] = {**p, "notional": whole * (1 - st["partial"]), "entry_cost": cost * (1 - st["partial"]), "runner": True,
                 "stop": p["entry"] + d * st.get("runner_stop_r", 0.0) * risk,
                 "target": p["entry"] + d * st.get("runner_rr", 4.0) * risk}
    return rec


def in_windows(ts: pd.Timestamp, windows) -> bool:
    """True when `ts` falls in one of the [timezone, first hour, last hour] local windows."""
    if not windows:
        return True
    for tz, a, b in windows:
        if a <= ts.tz_convert(tz).hour <= b:
            return True
    return False


def daily_bias(m15: pd.DataFrame, kind: str | None) -> pd.Series:
    """Higher-timeframe bias known at each 15-minute bar (+1 up, -1 down, 0 none), from
    completed New York days (17:00 roll): "smaN" = the last day's close vs its N-day average."""
    if not kind:
        return pd.Series(0, index=m15.index)
    day = pd.Index((m15.index.tz_convert("America/New_York") + pd.Timedelta(hours=7)).date)
    if "+" in kind:                     # "sma3+open": both must agree, else no trade
        parts = [daily_bias(m15, k) for k in kind.split("+")]
        agree = parts[0].where(sum(p == parts[0] for p in parts) == len(parts), 0)
        return agree
    if kind == "open":                  # intraday: this bar's close vs the New York day's open
        op = m15["open"].groupby(day).transform("first")
        return pd.Series(np.sign(m15["close"].to_numpy() - op.to_numpy()), index=m15.index)
    n = int(kind[3:])
    close = m15["close"].groupby(day).last()
    sig = np.sign(close - close.rolling(n).mean()).shift(1)        # yesterday's, known today
    return pd.Series(sig.reindex(day).fillna(0).to_numpy(), index=m15.index)


def sweeps(m15: pd.DataFrame, session=(7, 16), windows=None, bias=None, allowed=None,
           depth=(None, None), vol_min=None, first_only=False) -> list[dict]:
    """Sweeps on completed 15-minute bars, each with the time it becomes known (bar close).
    `depth` (min, max): how far the sweep went past the level, in average 15-minute ranges."""
    lv = levels(m15)
    b = daily_bias(m15, bias)
    vavg = m15["volume"].rolling(20).mean().shift(1) if vol_min else None
    seen = set()
    out = []
    for ts, bar in m15.iterrows():
        if not (session[0] <= ts.hour <= session[1]) or not in_windows(ts, windows):
            continue
        sw = _sweep(bar, lv.loc[ts], allowed)
        if sw and bias and sw[0] != b.loc[ts]:
            continue
        if sw and (depth[0] or depth[1]):
            r = lv.at[ts, "rng"]
            d = abs(sw[1] - sw[3]) / r if r and r > 0 else 0.0
            if (depth[0] and d < depth[0]) or (depth[1] and d > depth[1]):
                continue
        if sw and vol_min:                   # sweep bar's volume vs the last 20 bars' average
            va = vavg.loc[ts]
            if not (va and va > 0 and bar["volume"] >= vol_min * va):
                continue
        if sw and first_only:                # only the first sweep of each window and day
            loc = next((w[0] for w in (windows or []) if in_windows(ts, [w])), "any")
            key = (loc, ts.tz_convert(loc if loc != "any" else "UTC").date())
            if key in seen:
                continue
            seen.add(key)
        if sw:
            out.append({"known": ts + pd.Timedelta(minutes=15), "side": sw[0], "extreme": sw[1], "level": sw[2],
                        "bar": ts.isoformat()})
    return out


def _completed(df: pd.DataFrame, minutes: int, now: pd.Timestamp) -> pd.DataFrame:
    df = df.dropna(subset=["close"])
    df = df[df.index.second == 0]
    return df[df.index + pd.Timedelta(minutes=minutes) <= now]


def step(st: dict, m1: pd.DataFrame, m15: pd.DataFrame, now: datetime | None = None) -> dict:
    """Replay completed 1-minute bars after st['last_bar'], acting on 15-minute sweeps
    once their bar has closed. Bars still forming at `now` are never used."""
    now = pd.Timestamp(now or datetime.now(timezone.utc))
    m1, m15 = _completed(m1, 1, now), _completed(m15, 15, now)
    if len(m1) < 70 or len(m15) < 30:
        return {"bars": 0, "events": []}
    events = sweeps(m15, st["session"], st.get("windows"), st.get("bias"), st.get("levels"),
                    (st.get("sweep_min"), st.get("sweep_max")), st.get("vol_min"), st.get("first_only", False))
    rng = (m1["high"] - m1["low"]).rolling(60).mean()
    O, H, L, C = m1["open"].to_numpy(), m1["high"].to_numpy(), m1["low"].to_numpy(), m1["close"].to_numpy()
    idx = m1.index
    start = 0 if st["last_bar"] is None else int(idx.searchsorted(pd.Timestamp(st["last_bar"]), side="right"))
    if st["last_bar"] is None:
        start = len(idx) - 1                     # first run: start from the latest closed minute
    last = pd.Timestamp(st["last_bar"]) if st["last_bar"] else idx[start] - pd.Timedelta(minutes=1)
    pending = [e for e in events if e["known"] > last]
    fri = None
    if st.get("friday_close_ny"):                # v0.46: nothing held or left working over the weekend
        ny, (hh, mm) = idx.tz_convert("America/New_York"), (int(x) for x in st["friday_close_ny"].split(":"))
        fri = (ny.weekday == 4) & (ny.hour * 60 + ny.minute >= hh * 60 + mm)
    ev = []
    for i in range(max(start, 2), len(idx)):
        if st["stopped"]:
            break
        ts, t = idx[i], idx[i].isoformat()
        if fri is not None and fri[i]:
            if st["pos"]:
                ev.append(_close(st, float(O[i]), t, "Friday close"))
            st["setup"] = None
            while pending and pending[0]["known"] <= ts:
                pending.pop(0)
            st["last_bar"] = t
            continue
        while pending and pending[0]["known"] <= ts:     # a 15-minute sweep has just closed
            e = pending.pop(0)
            busy = st["pos"] or (st["setup"] and st["setup"]["stage"] == "order")
            if not busy and not _day_full(st, e["known"]):
                st["setup"] = {"stage": "swept", "side": e["side"], "extreme": e["extreme"], "level": e["level"],
                               "bars": 0, "time": e["bar"]}
        p, su = st["pos"], st["setup"]
        if p:
            p["bars"] += 1
            d = p["side"]
            if (L[i] <= p["stop"]) if d > 0 else (H[i] >= p["stop"]):
                px = min(p["stop"], O[i]) if d > 0 else max(p["stop"], O[i])    # v0.46: a gap through the stop fills at the open
                ev.append(_close(st, float(px), t, "runner stop" if p.get("runner") else "trailed" if p.get("trailing") else "stop"))
            elif p["bars"] > 1 and ((H[i] >= p["target"]) if d > 0 else (L[i] <= p["target"])):
                if st.get("partial") and not p.get("runner"):
                    ev.append(_take_part(st, p, t))
                else:
                    ev.append(_close(st, p["target"], t, "runner target" if p.get("runner") else "target"))
            elif p["bars"] >= st["max_bars"]:
                ev.append(_close(st, float(C[i]), t, "time"))
            elif _trail(st, p, float(H[i]), float(L[i])):
                ev.append(_close(st, p["stop"], t, "trailed"))   # same minute fell back to the new stop
        elif su and su["stage"] == "order":
            su["bars"] += 1
            d, e = su["side"], su["entry"]
            if (L[i] <= e) if d > 0 else (H[i] >= e):
                notional = min(st["risk"] * st["cash"] / (abs(e - su["stop"]) / e), st["max_leverage"] * st["cash"])
                st["pos"] = {"side": d, "entry": e, "stop": su["stop"], "target": su["target"], "time": t,
                             "notional": notional, "bars": 1, "level": su["level"], "risk": abs(e - su["stop"]),
                             "entry_cost": notional * st["spread_bps"] / 10_000}
                st["cash"] = round(st["cash"] - notional * st["spread_bps"] / 10_000, 4)
                st["setup"] = None
                ev.append({"filled": t, "side": "long" if d > 0 else "short", "entry": round(e, 2),
                           "stop": round(su["stop"], 2), "target": round(su["target"], 2), "level": su["level"]})
                p = st["pos"]
                if (L[i] <= p["stop"]) if d > 0 else (H[i] >= p["stop"]):
                    ev.append(_close(st, p["stop"], t, "stop"))   # the fill minute also hit the stop
            elif ((H[i] >= su["target"]) if d > 0 else (L[i] <= su["target"])) or su["bars"] >= st["wait_fill"]:
                st["setup"] = None
        elif su and su["stage"] == "swept":
            su["bars"] += 1
            d = su["side"]
            su["extreme"] = max(su["extreme"], float(H[i])) if d < 0 else min(su["extreme"], float(L[i]))
            r = rng.iloc[i]
            gap = (L[i] - H[i - 2]) if d > 0 else (L[i - 2] - H[i])
            if pd.notna(r) and gap > 0 and gap >= st["min_gap_atr"] * r:
                near = float(L[i]) if d > 0 else float(H[i])
                e = near - d * st.get("entry_frac", 0.0) * gap      # 0 = near edge, 0.5 = middle of the gap
                buf = st.get("stop_buffer", 1.0) * r
                stop = su["extreme"] - buf if d > 0 else su["extreme"] + buf
                risk = abs(e - stop)
                if max(st.get("min_stop") or 0.0, 0.0) < risk / e <= (st.get("max_stop") or 0.02) and risk / e > 0:
                    st["setup"] = {"stage": "order", "side": d, "entry": e, "stop": stop, "target": e + d * st["rr"] * risk,
                                   "bars": 0, "level": su["level"], "gap_bar": t}
                else:
                    st["setup"] = None
            elif su["bars"] >= st["wait_fvg"]:
                st["setup"] = None
        st["last_bar"] = t
    return {"bars": max(0, len(idx) - max(start, 2)), "events": ev}


def _day_full(st: dict, ts: pd.Timestamp) -> bool:
    """True when the bot has already taken max_trades_day trades this New York day."""
    cap = st.get("max_trades_day")
    if not cap:
        return False
    day = ts.tz_convert("America/New_York").date()
    return sum(pd.Timestamp(t["opened"]).tz_convert("America/New_York").date() == day for t in st["trades"]) >= cap


def _trail(st: dict, p: dict, high: float, low: float) -> bool:
    """Trailing stop (v0.31): once the best price is trail_activate_r x the risk in our favour,
    the stop follows it trail_distance_r x the risk behind (it only tightens). Returns True when
    the same minute already fell back through the new stop (conservative)."""
    act, dist = st.get("trail_activate_r"), st.get("trail_distance_r")
    if not act or not dist:
        return False
    d, risk = p["side"], p.get("risk") or abs(p["target"] - p["entry"]) / st["rr"]
    best = max(p.get("best", p["entry"]), high) if d > 0 else min(p.get("best", p["entry"]), low)
    p["best"] = best
    if d * (best - p["entry"]) < act * risk:
        return False
    new = best - d * dist * risk
    if d * (new - p["stop"]) <= 0:
        return False
    p["stop"], p["trailing"] = new, True
    return (low <= new) if d > 0 else (high >= new)


def equity(st: dict, price: float | None) -> float:
    p = st["pos"]
    if not p or not price:
        return round(st["cash"], 2)
    return round(max(0.0, st["cash"] + p["notional"] * p["side"] * (price / p["entry"] - 1)), 2)


def whole_trades(trades: list[dict]) -> list[dict]:
    """One row per trade (v0.48): a trade that books half at the target closes in two records, the
    part and the runner, which share their `opened` time. P/L is their sum; closed, exit and reason
    are the last record's."""
    out: dict = {}
    for i, x in enumerate(trades):
        k = x.get("opened") or f"#{i}"
        out[k] = {**x, "pnl": round(out[k]["pnl"] + x["pnl"], 2)} if k in out else dict(x)
    return list(out.values())


def summary(st: dict, price: float | None = None) -> dict:
    t, p, su = st["trades"], st["pos"], st["setup"]
    w = whole_trades(t)
    return {"equity": equity(st, price), "start": st["start"], "capital": st.get("capital", st["start"]),
            "capital_since": st.get("capital_since"), "trades": len(w),
            "wins": sum(x["pnl"] > 0 for x in w), "losses": sum(x["pnl"] <= 0 for x in w),
            "win_rate": round(sum(x["pnl"] > 0 for x in w) / len(w), 3) if w else None,
            "position": ({k: (round(v, 2) if isinstance(v, float) else v) for k, v in p.items()} if p else None),
            "waiting": ({"stage": su["stage"], "side": "long" if su["side"] > 0 else "short", "level": su["level"]}
                        if su else None),
            "last_bar": st["last_bar"], "stopped": st["stopped"], "price": price, "recent": t[-5:]}


def run_live(cfg: dict | None = None) -> dict:
    from .data import fetch_bars, latest_price
    st = load(cfg=cfg)
    m1 = fetch_bars(SYMBOL, range_="7d", interval="1m", use_cache=False)
    m15 = fetch_bars(SYMBOL, range_="1mo", interval="15m", use_cache=False)
    out = step(st, m1, m15)
    save(st)
    return {**out, "summary": summary(st, latest_price(SYMBOL))}
