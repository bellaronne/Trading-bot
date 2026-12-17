"""Backtests of the three gold bots for the dashboard's Backtests page (owner request
2026-12-17). Each bot's live code is replayed on past prices from Yahoo:

- 100x bot: every weekday's 16:50 New York attempt on 2 years of hourly gold
  futures bars, settled with gold_x.settle, with and without the v0.26 trailing stop;
- corrector: gold_corrector.step on 2 years of hourly bars, weekdays only and with
  PAX Gold weekends (the live setting);
- sweep + FVG bot: gold_fvg.step on the archived 1-minute bars (state/archive) plus
  fresh 15-minute bars.

Writes dashboard/bt_summary.json (one row per bot and variant) and
dashboard/bt_curves.json (bankroll after each day, one row per bot, variant and day).
Run: python3 -m tradingbot backtests (weekly; it takes about a minute).
"""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

CFG = Path("tradingbot.json")


def _cfg(key: str) -> dict:
    return json.loads(CFG.read_text()).get(key, {}) if CFG.exists() else {}


def _stats(bot: str, variant: str, pnls: list[float], days: list, start: float, note: str) -> tuple[dict, list[dict]]:
    """Summary row and daily bankroll curve from trade results in time order."""
    eq = start + np.cumsum(pnls) if pnls else np.array([])
    path = np.concatenate([[start], eq])
    dd = float((path - np.maximum.accumulate(path)).min())        # largest fall from a high, in $
    p = np.array(pnls)
    row = {"bot": bot, "variant": variant, "trades": len(p), "won": int((p > 0).sum()),
           "win_rate": float((p > 0).mean()) if len(p) else None, "start": start,
           "end": float(eq[-1]) if len(eq) else start, "avg_trade": float(p.mean()) if len(p) else None,
           "best": float(p.max()) if len(p) else None, "worst": float(p.min()) if len(p) else None,
           "max_drawdown": dd, "from": str(days[0]) if days else None, "to": str(days[-1]) if days else None,
           "note": note}
    curve = {}
    for d, v in zip(days, eq):
        curve[str(d)] = float(v)
    rows = [{"bot": bot, "variant": variant, "date": d, "value": v} for d, v in curve.items()]
    if days:
        first = (pd.Timestamp(days[0]) - timedelta(days=1)).date().isoformat()
        rows.insert(0, {"bot": bot, "variant": variant, "date": first, "value": start})
    return row, rows


def gold_x_replay(hourly: pd.DataFrame, daily_close: pd.Series, trail: bool) -> list[dict]:
    """The 100x bot's daily attempts: entry at the close of the 16:00 New York hourly bar,
    settled at the next weekday's one, exits checked on the hourly bars in between."""
    from . import gold_x
    st = gold_x.new_state({**_cfg("gold"), **({} if trail else {"trail_activate": None})})
    h = hourly.dropna(subset=["close"])
    ny = h.index.tz_convert("America/New_York")
    ent = [i for i, t in enumerate(ny) if t.hour == 16 and t.minute == 0 and t.weekday() < 5]
    dc = daily_close.dropna()
    dc.index = pd.DatetimeIndex(dc.index).tz_localize(None).date if getattr(dc.index, "tz", None) is None \
        else pd.DatetimeIndex(dc.index).tz_convert("America/New_York").date
    out = []
    for i, j in zip(ent, ent[1:]):
        day = ny[i].date()
        prior = dc[[d < day for d in dc.index]]
        if len(prior) < int(st["sma"]) + 1:
            continue
        side = gold_x.signal(prior, int(st["sma"]))
        px = float(h["close"].iloc[i])
        t0 = h.index[i].to_pydatetime() + timedelta(minutes=59)
        pos = {"time": t0.isoformat(), "side": side, "entry": px * (1 + side * st["spread_bps"] / 2 / 10_000),
               "stake": st["stake"], "trail_activate": st.get("trail_activate"),
               "trail_distance": st.get("trail_distance")}
        t1 = h.index[j].to_pydatetime() + timedelta(minutes=59)
        rec = gold_x.settle(pos, h.iloc[:j + 1], float(h["close"].iloc[j]), st, t1)
        rec["day"] = day.isoformat()
        out.append(rec)
    return out


def corrector_replay(hourly: pd.DataFrame, weekend: pd.DataFrame | None) -> dict:
    from . import gold_corrector as g
    st = g.new_state({**_cfg("gold_corrector"), "weekend": weekend is not None})
    st["last_bar"] = (hourly.index[0] - pd.Timedelta(hours=1)).isoformat()
    now = hourly.index[-1] + pd.Timedelta(hours=1)
    if weekend is not None:
        now = max(now, weekend.index[-1] + pd.Timedelta(hours=1))
    g.step(st, hourly, now.to_pydatetime(), weekend=weekend)
    return st


def fvg_replay(m1: pd.DataFrame, m15: pd.DataFrame) -> dict:
    from . import gold_fvg as f
    st = f.new_state(_cfg("gold_fvg"))
    st["last_bar"] = (m1.index[0] + pd.Timedelta(minutes=60)).isoformat()   # warm-up for the 60-bar range
    f.step(st, m1, m15, (m1.index[-1] + pd.Timedelta(minutes=1)).to_pydatetime())
    return st


def _join(old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """Archived bars plus fresh ones (the archive files are not changed)."""
    df = pd.concat([old, new]) if len(old) else new
    df.index = pd.to_datetime(df.index, utc=True)
    return df[~df.index.duplicated(keep="last")].sort_index()


def run(out_dir: Path = Path("dashboard")) -> list[dict]:
    from . import archive
    from .dashboard_export import _write
    from .data import fetch_bars
    hourly = fetch_bars("GC=F", range_="730d", interval="60m", use_cache=False)
    daily = fetch_bars("GC=F", range_="5y", interval="1d", use_cache=False)["close"]
    pax = fetch_bars(_cfg("gold_corrector").get("weekend_symbol", "PAXG-USD"), range_="730d", interval="60m",
                     use_cache=False)
    summary, curves = [], []

    for trail, name in ((True, "Trailing stop (live since v0.26)"), (False, "Old rule: no trailing stop")):
        recs = gold_x_replay(hourly, daily, trail)
        row, c = _stats("100x bot", name, [r["pnl"] for r in recs], [r["day"] for r in recs], 100.0,
                        "A fresh $100 at 100x each weekday; bankroll = $100 plus every attempt's profit or loss. "
                        "Exits checked on hourly bars (a new best price and a fall back to the trail in the "
                        "same hour counts as hit).")
        row.update({"wiped": sum(r["outcome"] == "wiped" for r in recs),
                    "tripled": sum(r["outcome"] == "tripled" for r in recs),
                    "trailed": sum(r["outcome"] == "trailed" for r in recs),
                    "timed": sum(r["outcome"] == "time" for r in recs)})
        summary.append(row)
        curves += c

    for wk, name in ((pax, "Weekdays + PAX Gold weekends (live)"), (None, "Weekdays only")):
        st = corrector_replay(hourly, wk)
        t = [x for x in st["trades"]]
        row, c = _stats("Corrector", name, [x["pnl"] for x in t], [x["closed"][:10] for x in t], st["start"],
                        "Its own $100 at 3x, one trade a day at 07:00 UTC; the bot's balance carries over.")
        row["weekend_trades"] = sum(x.get("market", "GC=F") != "GC=F" for x in t)
        summary.append(row)
        curves += c

    m1 = _join(archive.load("GC=F", "1m"), fetch_bars("GC=F", range_="7d", interval="1m", use_cache=False))
    m15 = _join(archive.load("GC=F", "15m"), fetch_bars("GC=F", range_="1mo", interval="15m", use_cache=False))
    st = fvg_replay(m1, m15)
    t = st["trades"]
    row, c = _stats("Sweep + FVG bot", "London and New York openings (live)", [x["pnl"] for x in t],
                    [x["closed"][:10] for x in t], st["start"],
                    "Its own $100, 2% risk a trade; only as far back as the archived 1-minute bars go.")
    summary.append(row)
    curves += c

    src = "tradingbot/backtests.py replays each bot's live code on Yahoo bars (GC=F hourly 730 days, PAXG-USD hourly, archived GC=F 1-minute)."
    _write("bt_summary", summary, src)
    _write("bt_curves", curves, src)
    return summary
