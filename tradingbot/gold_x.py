"""Gold 100x one-day experiment (self-hosted paper sim, owner request 2026-12-15).

Each trading day one attempt stakes $100 on gold (Yahoo GC=F) at 100x leverage:
- direction: long when the last completed daily close is above its 50-day
  average, short below (the least bad rule over 20 years of gold);
- take profit when the stake has tripled (gold +2% in our favour);
- stopped out when the stake is gone (gold 1% against us);
- otherwise closed at the next daily cycle at the market.
Take profit and stop are checked on hourly bars after entry. When one hour
touches both, the stop is assumed to come first (conservative). Costs: 2 bp
per side of notional and 2.5%/yr financing on notional while held.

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
            "financing": 0.025, "sma": 50}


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


def stake_multiple(side: int, entry: float, price: float, lev: float) -> float:
    """Value of the stake per $1 at `price` (floored at 0: no negative balance)."""
    return max(0.0, 1 + lev * side * (price / entry - 1))


def settle(pos: dict, hourly: pd.DataFrame, now_price: float, st: dict, now: datetime) -> dict:
    """Close the open attempt: take profit / stop from hourly bars after entry,
    else at `now_price`. Returns the attempt record."""
    side, entry, lev, tp = pos["side"], pos["entry"], st["leverage"], st["take_profit"]
    tp_px = entry * (1 + side * (tp - 1) / lev)
    sl_px = entry * (1 - side / lev)
    after = hourly[hourly.index > pd.Timestamp(pos["time"])]
    outcome, exit_px = "time", now_price
    for _, b in after.iterrows():
        stop_hit = b["low"] <= sl_px if side > 0 else b["high"] >= sl_px
        tp_hit = b["high"] >= tp_px if side > 0 else b["low"] <= tp_px
        if stop_hit:
            outcome, exit_px = "wiped", sl_px
            break
        if tp_hit:
            outcome, exit_px = "tripled", tp_px
            break
    held_days = max((now - datetime.fromisoformat(pos["time"])).total_seconds() / 86400, 0.0)
    m = stake_multiple(side, entry, exit_px, lev)
    if m > 0:
        m -= lev * st["spread_bps"] / 10_000 + lev * st["financing"] * held_days / 365
    value = round(max(0.0, m) * pos["stake"], 2)
    return {"opened": pos["time"], "closed": now.isoformat(), "side": "long" if side > 0 else "short",
            "entry": round(entry, 2), "exit": round(exit_px, 2), "outcome": outcome if value > 0 else "wiped",
            "stake": pos["stake"], "value": value, "pnl": round(value - pos["stake"], 2)}


def cycle(st: dict, daily_closes: pd.Series, hourly: pd.DataFrame, price: float,
          now: datetime | None = None) -> dict:
    """One daily cycle: settle yesterday's attempt, then open today's."""
    now = now or datetime.now(timezone.utc)
    out = {"time": now.isoformat(), "closed": None, "opened": None}
    if st["open"]:
        rec = settle(st["open"], hourly, price, st, now)
        st["attempts"].append(rec)
        st["bankroll"] = round(st["bankroll"] + rec["pnl"], 2)
        st["open"], out["closed"] = None, rec
    side = signal(daily_closes, int(st["sma"]))
    entry = price * (1 + side * st["spread_bps"] / 2 / 10_000)
    st["open"] = {"time": now.isoformat(), "side": side, "entry": entry, "stake": st["stake"],
                  "ounces": st["stake"] * st["leverage"] / entry}
    out["opened"] = {**st["open"], "side": "long" if side > 0 else "short",
                     "take_profit": round(entry * (1 + side * (st["take_profit"] - 1) / st["leverage"]), 2),
                     "stop": round(entry * (1 - side / st["leverage"]), 2)}
    out["bankroll"] = st["bankroll"]
    return out


def summary(st: dict, price: float | None = None) -> dict:
    a = st["attempts"]
    open_val = None
    if st["open"] and price:
        o = st["open"]
        open_val = round(stake_multiple(o["side"], o["entry"], price, st["leverage"]) * o["stake"], 2)
    return {"bankroll": st["bankroll"], "start": st["start"], "attempts": len(a),
            "tripled": sum(x["outcome"] == "tripled" for x in a),
            "wiped": sum(x["outcome"] == "wiped" for x in a),
            "closed_at_time": sum(x["outcome"] == "time" for x in a),
            "open": st["open"], "open_value_now": open_val, "price": price, "recent": a[-5:]}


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


def run_live(cfg: dict | None = None, now: datetime | None = None) -> dict:
    """Fetch prices and run one cycle against state/gold_experiment.json. Safe to call
    again: a second call on the same New York day does nothing."""
    from .data import fetch_bars, latest_price
    st = load(cfg=cfg)
    why = due(st, now)
    if why:
        return {"skipped": why, "bankroll": st["bankroll"], "open": st["open"]}
    daily = fetch_bars(SYMBOL, range_="1y", interval="1d", use_cache=False)["close"]
    today = pd.Timestamp.now(tz="UTC").normalize()
    daily = daily[daily.index < today]              # completed daily bars only
    hourly = fetch_bars(SYMBOL, range_="5d", interval="60m", use_cache=False)
    out = cycle(st, daily, hourly, latest_price(SYMBOL))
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
