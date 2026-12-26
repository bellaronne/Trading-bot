"""Backtests of the three gold bots for the dashboard's Backtests page (owner request
2026-12-17). Each bot's live code is replayed on past prices from Yahoo:

- 100x bot: every weekday's attempt on 2 years of hourly gold futures bars, settled
  with gold_x.settle: the live rule (09:00 New York, trail from +0.3%), the v0.26 rule
  (16:50, +0.2%) and no trailing stop;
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


def gold_x_replay(hourly: pd.DataFrame, daily_close: pd.Series, overrides: dict | None = None,
                  worst: bool = False) -> list[dict]:
    """The 100x bot's daily attempts on hourly bars. Entry at "HH:00" New York is the open
    of that hour's bar (the bar is then part of the path); any other "HH:MM" is taken as the
    close of hour HH's bar. Each attempt is settled at the next weekday's entry. Works on any
    bar size (hourly for two years, 5-minute for 60 days). On coarse bars a trailing stop's
    result depends on the order of prices inside a bar: `worst` gives the lower bound."""
    from . import gold_x
    st = gold_x.new_state({**_cfg("gold"), **(overrides or {})})
    hh, mm = (int(x) for x in st["entry_ny"].split(":"))
    at_open = mm == 0
    h = hourly.dropna(subset=["close"])
    ny = h.index.tz_convert("America/New_York")
    ent = [i for i, t in enumerate(ny) if t.hour == hh and t.minute == 0 and t.weekday() < 5]
    dc = daily_close.dropna()
    dc.index = pd.DatetimeIndex(dc.index).tz_localize(None).date if getattr(dc.index, "tz", None) is None \
        else pd.DatetimeIndex(dc.index).tz_convert("America/New_York").date
    def point(i):                        # (time, price, index of the first bar after it)
        if at_open:
            return h.index[i].to_pydatetime() - timedelta(seconds=1), float(h["open"].iloc[i]), i
        return h.index[i].to_pydatetime() + timedelta(minutes=59), float(h["close"].iloc[i]), i + 1
    out = []
    for i, j in zip(ent, ent[1:]):
        day = ny[i].date()
        prior = dc[[d < day for d in dc.index]]
        if len(prior) < int(st["sma"]) + 1:
            continue
        t0, px, _ = point(i)
        side = gold_x.direction(st, prior, px)
        pos = {"time": t0.isoformat(), "side": side, "entry": px * (1 + side * st["spread_bps"] / 2 / 10_000),
               "stake": st["stake"], "trail_activate": st.get("trail_activate"),
               "trail_distance": st.get("trail_distance"), "stop_pct": st.get("stop_pct"),
               "friday_close_ny": st.get("friday_close_ny")}
        t1, px1, k = point(j)
        cut = gold_x.friday_cut(pos)
        if cut is not None:                  # v0.39: Friday attempts close at the cut
            kc = int(h.index.searchsorted(cut))
            if kc < k:
                t1, px1, k = cut.tz_convert("UTC").to_pydatetime(), float(h["open"].iloc[kc]), kc
        rec = gold_x.settle(pos, h.iloc[:k], px1, st, t1, worst)
        rec["day"] = day.isoformat()
        out.append(rec)
    return out


def fvg_replay(m1: pd.DataFrame, m15: pd.DataFrame, overrides: dict | None = None, minutes: int = 1) -> dict:
    """Replay the sweep + FVG bot. With 5-minute bars as the entry layer (minutes=5) the waits
    and the holding limit are converted from minutes to bars."""
    from . import gold_fvg as f
    cfg = {**_cfg("gold_fvg"), **(overrides or {})}
    if minutes != 1:
        cfg.update({k: int(cfg.get(k, f.DEFAULTS[k])) // minutes for k in ("wait_fvg", "wait_fill", "max_bars")})
    st = f.new_state(cfg)
    st["last_bar"] = (m1.index[0] + pd.Timedelta(hours=6)).isoformat()      # warm-up for the 60-bar range
    f.step(st, m1, m15, (m1.index[-1] + pd.Timedelta(minutes=minutes)).to_pydatetime())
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
    summary, curves = [], []

    m5 = fetch_bars("GC=F", range_="60d", interval="5m", use_cache=False)
    old = {"stop_pct": None, "trail_activate": 0.003, "trail_distance": 0.001, "friday_close_ny": None}   # the v0.30 rule
    note_h = ("A fresh $100 at 100x each weekday; bankroll = $100 plus every attempt's profit or loss. Hourly bars "
              "cannot show whether a new best price or the fall back to the trailing stop came first inside an "
              "hour: best case assumes the best price first, worst case the opposite. The truth lies between.")
    note_5 = ("The same, on 5-minute bars over the last 60 days (what the live bot settles on): the most "
              "realistic check, but short.")
    for bars, over, worst, bot, name, note in (
            (hourly, {}, False, "100x bot", "Live v0.39: stop 0.7%, trail +0.7%/0.05%, Friday close, best case", note_h),
            (hourly, {}, True, "100x bot", "Live v0.39: stop 0.7%, trail +0.7%/0.05%, Friday close, worst case", note_h),
            (hourly, old, False, "100x bot", "Old v0.30: stop 1%, trail from +0.3%, best case", note_h),
            (hourly, old, True, "100x bot", "Old v0.30: stop 1%, trail from +0.3%, worst case", note_h),
            (m5, {}, False, "100x bot, 5-minute check", "Live v0.39 (5-minute, 60 days)", note_5),
            (m5, old, False, "100x bot, 5-minute check", "Old v0.30: stop 1%, trail from +0.3% (5-minute)", note_5),
            (m5, {"trail_distance": 0.001, "friday_close_ny": None}, False, "100x bot, 5-minute check",
             "v0.35: trail 0.1% behind, held over weekends (5-minute)", note_5),
            (m5, {"trail_activate": None}, False, "100x bot, 5-minute check", "No trailing stop, stop 0.7% (5-minute)", note_5)):
        recs = gold_x_replay(bars, daily, over, worst)
        row, c = _stats(bot, name, [r["pnl"] for r in recs], [r["day"] for r in recs], 100.0, note)
        row.update({"wiped": sum(r["outcome"] in ("wiped", "stopped") for r in recs),
                    "tripled": sum(r["outcome"] == "tripled" for r in recs),
                    "trailed": sum(r["outcome"] == "trailed" for r in recs),
                    "timed": sum(r["outcome"] == "time" for r in recs)})
        summary.append(row)
        curves += c

    m1 = _join(archive.load("GC=F", "1m"), fetch_bars("GC=F", range_="7d", interval="1m", use_cache=False))
    m15 = _join(archive.load("GC=F", "15m"), fetch_bars("GC=F", range_="60d", interval="15m", use_cache=False))
    LN = {"session": [7, 16], "windows": [["Europe/London", 7, 9], ["America/New_York", 8, 10]]}   # before v0.36
    for bars, mins, over, name, note in (
            (m1, 1, {}, "Live v0.38: Tokyo, London and New York, 10x cap, 1-minute entries",
             "Its own $100, 2% risk a trade; only as far back as the archived 1-minute bars go."),
            (m1, 1, LN, "London and New York only (as before v0.36), 1-minute entries", "The rule before v0.36."),
            (m5, 5, {}, "Live v0.38 rule on 5-minute entries (60 days)",
             "A longer check: the same rule with 5-minute bars as the entry layer, as far back as Yahoo serves them."),
            (m5, 5, LN, "London and New York only on 5-minute entries (60 days)", "The rule before v0.36, 5-minute bars.")):
        st = fvg_replay(bars, m15, over, mins)
        t = st["trades"]
        row, c = _stats("Sweep + FVG bot", name, [x["pnl"] for x in t], [x["closed"][:10] for x in t], st["start"], note)
        summary.append(row)
        curves += c

    src = "tradingbot/backtests.py replays each bot's live code on Yahoo bars (GC=F hourly 730 days, 5-minute 60 days, archived 1-minute)."
    _write("bt_summary", summary, src)
    _write("bt_curves", curves, src)
    return summary
