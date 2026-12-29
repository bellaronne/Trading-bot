"""Gold 100x one-day experiment (self-hosted paper sim, owner request 2026-12-15).

Each trading day one attempt stakes $100 on gold (Yahoo GC=F) at 100x leverage:
- direction (v0.30, owner-approved): long when gold at entry is above the last
  completed daily close (it rose overnight), short when below; the 50-day
  average rule (v0.17-v0.29) is kept as `direction: "sma"` and breaks a tie;
- take profit when the stake has tripled (gold +2% in our favour);
- stopped out when the stake is gone (gold 1% against us);
- trailing stop (v0.26, owner: "go for wins over anything else"): once gold
  has moved +0.3% our way (v0.29, owner: bigger wins; was +0.2%), the stop
  follows the best price 0.1% behind it, so a winning day locks its gain
  (outcome "trailed");
- since v0.29 (owner request) the attempt opens at 09:00 New York, the US
  open, and is settled at the next weekday's 09:00 run (was 16:50); since v0.45
  at the open of the 09:00 1-minute bar (Yahoo's feed lags ~10 minutes, so the
  latest price at 09:00 was the 08:50 one), with that bar part of the path;
- otherwise closed at the next daily cycle at the market.
Exits are checked on 1-minute bars after entry (v0.45; 5-minute bars before, hourly if missing).
When one bar touches both, the stop is assumed to come first; when a bar sets
a new best price, a fall to the new trailing level in the same bar counts as
hit (conservative). Attempts opened before v0.26 keep the old rule. Costs: 2 bp
per side of notional and 2.5%/yr financing on notional while held.

Since v0.47 (owner 2026-12-29: minimise losses, R1000 account) the bot is paused with `paused`
in tradingbot.json: no new attempts (an open one would still be closed by gold-check at its stop,
trailing stop, target or the Friday close).

Every attempt starts from a fresh $100 stake. The bankroll is $100 plus the
sum of every attempt's profit or loss, so a refill after a wipe-out counts
as a loss. 20-year backtest: tripled ~5% of days, wiped ~23%, average result
about -$2 per $100 attempt. This is a lottery-odds experiment, not an edge.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

SYMBOL = "GC=F"
STATE = Path("state/gold_experiment.json")
DEFAULTS = {"stake": 100.0, "leverage": 100.0, "take_profit": 3.0, "spread_bps": 2.0,
            "financing": 0.025, "sma": 50, "stop_pct": None, "friday_close_ny": None,
            "trail_activate": 0.003, "trail_distance": 0.001, "entry_ny": "09:00", "direction": "overnight"}
RULE_KEYS = ("trail_activate", "trail_distance", "entry_ny", "direction", "stop_pct", "friday_close_ny")     # tradingbot.json wins over saved state


def new_state(cfg: dict | None = None) -> dict:
    return {**DEFAULTS, **(cfg or {}), "start": 100.0, "bankroll": 100.0, "open": None, "attempts": []}


def load(path: Path = STATE, cfg: dict | None = None) -> dict:
    return json.loads(path.read_text()) if path.exists() else new_state(cfg)


def save(st: dict, path: Path = STATE):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(st, indent=2))


def signal(daily_closes: pd.Series, sma: int = 50) -> int:
    """+1 long / -1 short from the last completed daily close vs its moving average."""
    c = daily_closes.dropna()
    return 1 if c.iloc[-1] > c.iloc[-sma:].mean() else -1


def direction(st: dict, daily_closes: pd.Series, price: float) -> int:
    """+1 long / -1 short for a new attempt. "overnight": gold at entry vs the last completed
    daily close; "sma": the last close vs its moving average (also the tie-break)."""
    by_sma = signal(daily_closes, int(st["sma"]))
    if st.get("direction", "sma") == "overnight":
        last = float(daily_closes.dropna().iloc[-1])
        if price != last:
            return 1 if price > last else -1
    return by_sma


def stake_multiple(side: int, entry: float, price: float, lev: float) -> float:
    """Value of the stake per $1 at `price` (floored at 0: no negative balance)."""
    return max(0.0, 1 + lev * side * (price / entry - 1))


def settle(pos: dict, hourly: pd.DataFrame, now_price: float, st: dict, now: datetime, worst: bool = False) -> dict:
    """Close the open attempt: take profit / stop from hourly bars after entry,
    else at `now_price`. Returns the attempt record. A bar that makes a new best price and
    also falls back through the raised trail exits at that raised trail (the best came first);
    with `worst` it exits at the trail's first level instead (or the earlier trail if higher),
    a lower bound for backtests on coarse bars. `stop_pct` in `st` (None: 1/leverage, the
    wipe-out) sets the stop's distance from entry."""
    side, entry, lev, tp = pos["side"], pos["entry"], st["leverage"], st["take_profit"]
    act, dist = pos.get("trail_activate"), pos.get("trail_distance")   # None: pre-v0.26 attempt
    tp_px = entry * (1 + side * (tp - 1) / lev)
    stop_pct = pos.get("stop_pct", st.get("stop_pct"))           # the rule the attempt opened under
    sl_px = entry * (1 - side * (stop_pct or 1 / lev))
    after = hourly[hourly.index > pd.Timestamp(pos["time"])]
    outcome, exit_px, trailing, best = "time", now_price, False, entry
    for _, b in after.iterrows():
        adverse, favour = (b["low"], b["high"]) if side > 0 else (b["high"], b["low"])
        if side * (adverse - sl_px) <= 0:
            outcome, exit_px = ("trailed" if trailing else "stopped" if stop_pct else "wiped"), sl_px
            break
        if side * (favour - tp_px) >= 0:
            outcome, exit_px = "tripled", tp_px
            break
        if act and side * (favour - best) > 0:
            best = favour
            if side * (best / entry - 1) >= act:
                new_sl = best * (1 - side * dist)
                if side * (new_sl - sl_px) > 0:
                    if worst and side * (adverse - new_sl) <= 0:
                        first = entry * (1 + side * act) * (1 - side * dist)
                        lvl = sl_px if trailing and side * (sl_px - first) > 0 else first
                        outcome, exit_px = "trailed", lvl
                        break
                    sl_px, trailing = new_sl, True
                    if side * (adverse - sl_px) <= 0:          # same bar falls back to it
                        outcome, exit_px = "trailed", sl_px
                        break
    held_days = max((now - datetime.fromisoformat(pos["time"])).total_seconds() / 86400, 0.0)
    m = stake_multiple(side, entry, exit_px, lev)
    if m > 0:
        m -= lev * st["spread_bps"] / 10_000 + lev * st["financing"] * held_days / 365
    value = round(max(0.0, m) * pos["stake"], 2)
    return {"opened": pos["time"], "closed": now.isoformat(), "side": "long" if side > 0 else "short",
            "entry": round(entry, 2), "exit": round(exit_px, 2), "outcome": outcome if value > 0 else "wiped",
            "stake": pos["stake"], "value": value, "pnl": round(value - pos["stake"], 2),
            "rule": "trail" if act else "fixed", "trail_activate": act, "direction": pos.get("direction", "sma"),
            "stop_pct": stop_pct}


def friday_cut(pos: dict) -> pd.Timestamp | None:
    """When an attempt opened on a Friday must close (v0.39: `friday_close_ny`, New York
    time, so it is not held over the weekend gap); None for other days or older attempts."""
    fc = pos.get("friday_close_ny")
    t = pd.Timestamp(pos["time"]).tz_convert("America/New_York")
    if not fc or t.weekday() != 4:
        return None
    hh, mm = (int(x) for x in fc.split(":"))
    return t.normalize() + pd.Timedelta(hours=hh, minutes=mm)


def settle_open(pos: dict, bars: pd.DataFrame, price: float, st: dict, now: datetime) -> dict:
    """settle(), but a Friday attempt past its cut closes at the first price at or after the
    cut (stops and trails hit before the cut still count)."""
    cut = friday_cut(pos)
    if cut is not None and pd.Timestamp(now) >= cut:
        before, after = bars[bars.index < cut], bars[bars.index >= cut]
        px = float(after["open"].iloc[0]) if len(after) else price
        rec = settle(pos, before, px, st, cut.tz_convert("UTC").to_pydatetime())
        if rec["outcome"] == "time":
            rec["closed_by"] = "Friday close"
        return rec
    return settle(pos, bars, price, st, now)


def cycle(st: dict, daily_closes: pd.Series, hourly: pd.DataFrame, price: float,
          now: datetime | None = None) -> dict:
    """One daily cycle: settle yesterday's attempt, then open today's."""
    now = now or datetime.now(timezone.utc)
    out = {"time": now.isoformat(), "closed": None, "opened": None}
    if st["open"]:
        rec = settle_open(st["open"], hourly, price, st, now)
        st["attempts"].append(rec)
        st["bankroll"] = round(st["bankroll"] + rec["pnl"], 2)
        st["open"], out["closed"] = None, rec
    side = direction(st, daily_closes, price)
    entry = price * (1 + side * st["spread_bps"] / 2 / 10_000)
    st["open"] = {"time": now.isoformat(), "side": side, "entry": entry, "stake": st["stake"],
                  "ounces": st["stake"] * st["leverage"] / entry, "direction": st.get("direction", "sma"),
                  "trail_activate": st.get("trail_activate"), "trail_distance": st.get("trail_distance"),
                  "stop_pct": st.get("stop_pct"), "friday_close_ny": st.get("friday_close_ny")}
    out["opened"] = {**st["open"], "side": "long" if side > 0 else "short",
                     "take_profit": round(entry * (1 + side * (st["take_profit"] - 1) / st["leverage"]), 2),
                     "stop": round(entry * (1 - side * (st.get("stop_pct") or 1 / st["leverage"])), 2)}
    out["bankroll"] = st["bankroll"]
    return out


def check(st: dict, bars: pd.DataFrame, price: float, now: datetime | None = None) -> dict | None:
    """Close the open attempt early if its stop, trailing stop or triple price has been hit
    in `bars` since it opened (v0.30 hourly check). Returns the closed attempt, else None."""
    now = now or datetime.now(timezone.utc)
    if not st["open"]:
        return None
    rec = settle_open(st["open"], bars, price, st, now)
    if rec["outcome"] == "time" and rec.get("closed_by") != "Friday close":   # nothing hit yet: keep it open
        return None
    rec.setdefault("closed_by", "hourly check")
    st["attempts"].append(rec)
    st["bankroll"] = round(st["bankroll"] + rec["pnl"], 2)
    st["open"] = None
    return rec


def path_bars(since: str | pd.Timestamp) -> pd.DataFrame:
    """The price path an open attempt is settled on: full 1-minute bars (v0.45; 5-minute bars
    let the 0.05% trailing stop ride further than it could), else 5-minute bars when the
    1-minute ones (Yahoo keeps 7 days) do not reach back to `since`."""
    from .data import fetch_bars
    try:
        m1 = fetch_bars(SYMBOL, range_="7d", interval="1m", use_cache=False).dropna(subset=["close"])
        m1 = m1[m1.index.second == 0]
        if len(m1) and m1.index[0] <= pd.Timestamp(since):
            return m1
    except Exception:
        pass
    return fetch_bars(SYMBOL, range_="5d", interval="5m", use_cache=False)


def run_check(cfg: dict | None = None) -> dict:
    """Hourly: settle the open attempt as soon as an exit has been hit (1-minute bars)."""
    from .data import latest_price
    st = load(cfg=cfg)
    if not st["open"]:
        return {"closed": None, "open": None, "bankroll": st["bankroll"]}
    bars = path_bars(st["open"]["time"])
    rec = check(st, bars, latest_price(SYMBOL))
    if rec:
        save(st)
    return {"closed": rec, "open": st["open"], "bankroll": st["bankroll"]}


def summary(st: dict, price: float | None = None) -> dict:
    a = st["attempts"]
    open_val = None
    if st["open"] and price:
        o = st["open"]
        open_val = round(stake_multiple(o["side"], o["entry"], price, st["leverage"]) * o["stake"], 2)
    return {"bankroll": st["bankroll"], "start": st["start"], "attempts": len(a),
            "tripled": sum(x["outcome"] == "tripled" for x in a),
            "trailed": sum(x["outcome"] == "trailed" for x in a),
            "won": sum(x["pnl"] > 0 for x in a),
            "wiped": sum(x["outcome"] == "wiped" for x in a),
            "stopped": sum(x["outcome"] == "stopped" for x in a),
            "closed_at_time": sum(x["outcome"] == "time" for x in a),
            "last_cycle": st.get("last_cycle"), "open": st["open"], "open_value_now": open_val, "price": price, "recent": a[-5:]}


def ny_day(now: datetime | None = None) -> tuple[str, int]:
    """New York date (YYYY-MM-DD) and weekday (Mon=0) for `now`."""
    t = pd.Timestamp(now or datetime.now(timezone.utc)).tz_convert("America/New_York")
    return t.date().isoformat(), t.weekday()


def due(st: dict, now: datetime | None = None) -> str | None:
    """Why today's cycle must not run (None = it should run): one attempt per New York
    weekday; gold is shut from Friday 17:00 to Sunday 18:00 New York."""
    day, wd = ny_day(now)
    if wd >= 5:
        return "weekend: gold is closed, Friday's attempt is settled on Monday"
    if st.get("last_cycle") == day:
        return f"today's attempt already opened ({day})"
    return None


def market_closed(bars: pd.DataFrame, now: datetime | None = None, max_age_h: float = 2.0) -> str | None:
    """Reason text when gold has not traded for `max_age_h` hours at a weekday entry (a market
    holiday such as Christmas or New Year's Day), else None. The open attempt stays open and
    no new one is opened at a stale price."""
    t = pd.Timestamp(now or datetime.now(timezone.utc))
    b = bars.dropna(subset=["close"])
    if b.empty:
        return "market closed: no gold prices"
    last = b.index[-1]
    if (t - last).total_seconds() > max_age_h * 3600:
        return f"market closed (holiday): last gold trade {last.isoformat()}"
    return None


def entry_time(entry_ny: str, now: datetime | None = None) -> pd.Timestamp:
    """Today's entry time (HH:MM New York) as a UTC timestamp."""
    t = pd.Timestamp(now or datetime.now(timezone.utc)).tz_convert("America/New_York")
    hh, mm = (int(x) for x in entry_ny.split(":"))
    return (t.normalize() + pd.Timedelta(hours=hh, minutes=mm)).tz_convert("UTC")


def entry_bar(m1: pd.DataFrame, at: pd.Timestamp, max_late_min: int = 5) -> tuple[pd.Timestamp, float] | None:
    """(time, open) of the 1-minute bar an attempt opens on: the first full minute at or after
    `at`, at most `max_late_min` minutes later; None while Yahoo has not published it. v0.45:
    Yahoo's gold feed lags about 10 minutes, so the latest price at 09:00 was the 08:50 one."""
    b = m1.dropna(subset=["open"])
    b = b[(b.index.second == 0) & (b.index >= at) & (b.index <= at + pd.Timedelta(minutes=max_late_min))]
    return (b.index[0], float(b["open"].iloc[0])) if len(b) else None


def run_live(cfg: dict | None = None, now: datetime | None = None, wait: bool = True,
             max_wait_s: int = 540) -> dict:
    """Fetch prices and run one cycle against state/gold_experiment.json. Safe to call
    again: a second call on the same New York day does nothing. Since v0.45 the attempt opens
    at the open of the 09:00 New York 1-minute bar (as in the backtest), which Yahoo publishes
    about 10 minutes later; until then it waits up to `max_wait_s`, then gives up without
    marking the day done, so a later run (the 09:41 catch-up) opens it."""
    import time
    from .data import fetch_bars
    st = load(cfg=cfg)
    for k, v in DEFAULTS.items():          # settings added in later versions
        st.setdefault(k, v)
    for k in RULE_KEYS:
        if cfg and k in cfg:
            st[k] = cfg[k]
    if cfg and cfg.get("paused"):
        return {"skipped": "paused by the owner (v0.47, 2026-12-29: minimise losses)", "paused": True,
                "bankroll": st["bankroll"], "open": st["open"]}
    why = due(st, now)
    if why:
        return {"skipped": why, "bankroll": st["bankroll"], "open": st["open"]}
    try:
        bars = fetch_bars(SYMBOL, range_="5d", interval="5m", use_cache=False)
    except Exception:
        bars = None
    if bars is None or bars.empty:
        bars = fetch_bars(SYMBOL, range_="5d", interval="60m", use_cache=False)
    closed = market_closed(bars, now)
    if closed:                                      # holiday (e.g. Christmas): no real price to trade at
        st["last_cycle"] = ny_day(now)[0]
        save(st)
        return {"skipped": closed, "holiday": True, "bankroll": st["bankroll"], "open": st["open"]}
    at = entry_time(st["entry_ny"], now)
    deadline = time.time() + (max_wait_s if wait and not now else 0)
    while True:
        bar = entry_bar(fetch_bars(SYMBOL, range_="1d", interval="1m", use_cache=False), at)
        if bar or time.time() >= deadline:
            break
        time.sleep(20)
    if not bar:
        return {"skipped": f"the {st['entry_ny']} New York 1-minute bar is not published yet (Yahoo lags "
                           "about 10 minutes): run again after it", "bankroll": st["bankroll"], "open": st["open"]}
    ts, price = bar
    daily = fetch_bars(SYMBOL, range_="1y", interval="1d", use_cache=False)["close"]
    daily = daily[daily.index < ts.normalize()]     # completed daily bars only
    t0 = (ts - pd.Timedelta(seconds=1)).to_pydatetime()      # the 09:00 bar is part of the new path
    path = path_bars(st["open"]["time"]) if st["open"] else bars
    out = cycle(st, daily, path[path.index < ts], price, t0)
    st["last_cycle"] = ny_day(now)[0]
    save(st)
    return out


def backtest(df: pd.DataFrame, lev: float = 100.0, take_profit: float = 3.0, spread_bps: float = 2.0,
             financing: float = 0.025, sma: int = 50) -> list[dict]:
    """Daily attempts on OHLC bars (entry at the open, out at the close), for
    the live rule and simple alternatives. The stop is assumed to come first
    when a day's range touches both. Returns one row per rule."""
    import numpy as np
    df = df.dropna()
    df = df[df["open"] > 0]
    o, h, l, c = df["open"], df["high"], df["low"], df["close"]
    rules = {"Trend: above/below 50-day average (live)": np.sign(c - c.rolling(sma).mean()).shift(1),
             "Always long": pd.Series(1.0, index=df.index),
             "Always short": pd.Series(-1.0, index=df.index),
             "Same direction as yesterday": np.sign(c - o).shift(1)}
    cost = lev * spread_bps * 2 / 10_000 + lev * financing / 365
    rows = []
    for name, s in rules.items():
        res = []
        for d, oo, hh, ll, cc in zip(s.fillna(0).to_numpy(), o, h, l, c):
            if d == 0:
                continue
            fav, adv = ((hh / oo - 1), (1 - ll / oo)) if d > 0 else ((1 - ll / oo), (hh / oo - 1))
            if adv >= 1 / lev:
                m = 0.0
            elif fav >= (take_profit - 1) / lev:
                m = take_profit
            else:
                m = max(0.0, 1 + lev * d * (cc / oo - 1))
            res.append(max(0.0, m - cost) if m > 0 else 0.0)
        r = np.array(res)
        rows.append({"rule": name, "live": "(live)" in name, "attempts": len(r),
                     "tripled": float(np.mean(r >= take_profit - 0.1)), "wiped": float(np.mean(r == 0)),
                     "avg_result": float(r.mean() * 100), "from": str(df.index[0].date()), "to": str(df.index[-1].date())})
    return rows
