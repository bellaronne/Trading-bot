"""Export the data behind the Trading Bot Dashboard artifact to dashboard/*.json.

Each file is {"rows": [...], "meta": [...]} so the dashboard can show where its
numbers came from. Run: python -m tradingbot.dashboard_export
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import config
from .backtest import compute_stats, run_backtest
from .data import fetch_many
from .strategies import STRATEGIES, get_strategy

OUT = Path(__file__).resolve().parent.parent / "dashboard"
SRC = Path(__file__).read_text()
BOT_START = "2026-12-08"  # first day the bot traded this Alpaca account
NOW = datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write(name: str, rows: list[dict], note: str):
    meta = [{"label": "Generated", "value": NOW},
            {"label": "How", "value": note},
            {"label": "dashboard_export.py", "value": SRC, "type": "code", "lang": "python"}]
    (OUT / f"{name}.json").write_text(json.dumps({"rows": rows, "meta": meta}, default=float))


def export_alpaca():
    from .broker import AlpacaPaperBroker
    br = AlpacaPaperBroker()
    acct = br._get("/v2/account")
    hist = br._get("/v2/account/portfolio/history?period=1A&timeframe=1D")
    eq_rows = [{"date": datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d"), "equity": e}
               for t, e in zip(hist.get("timestamp") or [], hist.get("equity") or []) if e]
    cap = config.load().get("capital") or {}
    reserve = float(cap["reserve"]) if cap.get("reserve") is not None else 0.0
    first = cap["since"][:10] if reserve and cap.get("since") else BOT_START
    # with a pinned reserve, show only the budgeted book (account equity - reserve)
    eq_rows = [{"date": r["date"], "equity": r["equity"] - reserve} for r in eq_rows if r["date"] >= first]
    equity = float(acct["equity"]) - reserve
    if not eq_rows or eq_rows[-1]["date"] != NOW[:10]:
        eq_rows.append({"date": NOW[:10], "equity": equity})
    peak = max([r["equity"] for r in eq_rows] + [equity])
    start = float(cap["budget"]) if reserve else 100_000.0
    _write("live_equity", eq_rows, "Alpaca paper account daily equity, /v2/account/portfolio/history (1 year, daily) from the bot's first day, plus today's equity.")
    _write("account", [{"equity": equity, "cash": float(acct["cash"]) - reserve, "start_equity": start,
                        "pnl": equity - start, "return": equity / start - 1,
                        "peak_equity": peak, "drawdown": 1 - equity / peak if peak else 0.0,
                        "positions_value": equity - (float(acct["cash"]) - reserve), "as_of": NOW}],
           "Alpaca paper account, /v2/account, minus the untraded reserve once the budgeted book is pinned (capital in tradingbot.json); peak from portfolio history.")
    _write("positions", [{"symbol": p["symbol"], "qty": float(p["qty"]),
                          "market_value": float(p["market_value"]),
                          "weight": float(p["market_value"]) / equity if equity else 0.0,
                          "unrealized_pl": float(p["unrealized_pl"])}
                         for p in br._get("/v2/positions")],
           "Alpaca paper account, /v2/positions.")
    since = cap.get("since") or BOT_START
    _write("orders", [{"submitted_at": o["submitted_at"], "symbol": o["symbol"], "side": o["side"],
                       "qty": float(o["qty"] or 0), "filled_avg_price": float(o["filled_avg_price"] or 0),
                       "value": float(o["qty"] or 0) * float(o["filled_avg_price"] or 0),
                       "status": o["status"]} for o in br.recent_orders(100) if o["submitted_at"] >= since and o["status"] == "filled"
                      and float(o["qty"] or 0) * float(o["filled_avg_price"] or 0) <= 2 * float(cap.get("budget") or 1e12)][:50],
           "Alpaca paper account, filled orders of the $100 book (since capital.since, leaving out the close-out of the old $101k book), /v2/orders?status=all; value = qty x fill price.")


def export_backtests(range_: str = "20y"):
    cfg = config.load()
    risk = config.risk_config(cfg)
    data = fetch_many(cfg["symbols"], range_=range_)
    res = run_backtest(data, get_strategy(cfg["strategy"]), risk)
    spy = fetch_many(["SPY"], range_=range_)["SPY"]["close"].reindex(res.equity.index).ffill()
    weekly = res.equity.resample("W-FRI").last().dropna()
    spy_w = (spy / spy.iloc[0] * res.equity.iloc[0]).resample("W-FRI").last().reindex(weekly.index)
    rows = []
    for t, v in weekly.items():
        rows.append({"date": t.strftime("%Y-%m-%d"), "series": "Bot (backtest)", "equity": round(v, 2)})
        rows.append({"date": t.strftime("%Y-%m-%d"), "series": "SPY buy & hold", "equity": round(float(spy_w[t]), 2)})
    _write("backtest_curve", rows,
           f"{range_} daily backtest of the live settings in tradingbot.json ({cfg['strategy']} on "
           f"{', '.join(cfg['symbols'])}), $100k start, sampled weekly; SPY rescaled to the same start.")

    comp = []
    for name in sorted(STRATEGIES):
        r = run_backtest(data, get_strategy(name), risk)
        cut = int(len(r.equity) * 0.7)
        oos = compute_stats(r.equity.iloc[cut:])
        comp.append({"strategy": name, "live": name == cfg["strategy"], "cagr": r.stats["cagr"],
                     "sharpe": r.stats["sharpe"], "max_drawdown": r.stats["max_drawdown"],
                     "trades_per_year": r.stats["trades_per_year"], "oos_cagr": oos["cagr"],
                     "oos_sharpe": oos["sharpe"]})
    _write("strategies", comp, f"{range_} backtest of every strategy with the live risk settings; "
                               "oos = last 30% of the period.")
    _write("settings", [{"strategy": cfg["strategy"], "symbols": ", ".join(cfg["symbols"]),
                         **{k: v for k, v in risk.__dict__.items()}}], "tradingbot.json")


def export_changelog():
    text = (Path(__file__).resolve().parent.parent / "README.md").read_text()
    rows = []
    for m in re.finditer(r"^- \*\*(\d{4}-\d{2}-\d{2}) · ([^*]+?)\.\*\* (.+?)(?=^- \*\*|\Z)", text, re.M | re.S):
        rows.append({"date": m.group(1), "version": m.group(2).strip(), "summary": " ".join(m.group(3).split())})
    _write("changelog", rows, "Changelog section of README.md.")


def export_gold():
    """The gold 100x experiment (owner request 2026-12-15)."""
    from .data import fetch_bars, latest_price
    from .gold_x import SYMBOL, backtest, load, stake_multiple
    st = load()
    px = latest_price(SYMBOL)
    o = st["open"]
    lev, tpm = st["leverage"], st["take_profit"]
    open_value = stake_multiple(o["side"], o["entry"], px, lev) * o["stake"] if o else None
    a = st["attempts"]
    nav = st["bankroll"] + ((open_value - o["stake"]) if o else 0.0)
    _write("gold_summary", [{
        "bankroll": st["bankroll"], "bankroll_now": nav, "start": st["start"], "pnl": st["bankroll"] - st["start"],
        "attempts": len(a), "tripled": sum(x["outcome"] == "tripled" for x in a),
        "trailed": sum(x["outcome"] == "trailed" for x in a), "won": sum(x["pnl"] > 0 for x in a),
        "trail_activate": o.get("trail_activate") if o else st.get("trail_activate"),
        "trail_distance": o.get("trail_distance") if o else st.get("trail_distance"),
        "wiped": sum(x["outcome"] == "wiped" for x in a), "closed_at_time": sum(x["outcome"] == "time" for x in a),
        "open_side": ("long" if o["side"] > 0 else "short") if o else None,
        "open_entry": o["entry"] if o else None,
        "open_take_profit": o["entry"] * (1 + o["side"] * (tpm - 1) / lev) if o else None,
        "open_stop": o["entry"] * (1 - o["side"] / lev) if o else None,
        "open_value_now": open_value, "gold_price": px, "leverage": lev, "as_of": NOW}],
        "state/gold_experiment.json plus the latest GC=F price from Yahoo. bankroll = $100 + the P/L of every closed attempt; bankroll_now adds the open attempt marked at the latest price.")
    from .events import in_window
    rows = [{"opened": x["opened"], "closed": x["closed"], "side": x["side"], "entry": x["entry"], "exit": x["exit"],
             "outcome": x["outcome"], "stake": x["stake"], "value": x["value"], "pnl": x["pnl"],
             "release": in_window(x["opened"], x["closed"]), "rule": x.get("rule", "fixed")} for x in a]
    if o:
        rows.append({"opened": o["time"], "closed": None, "side": "long" if o["side"] > 0 else "short",
                     "entry": round(o["entry"], 2), "exit": None, "outcome": "open", "stake": o["stake"],
                     "value": round(open_value, 2), "pnl": round(open_value - o["stake"], 2),
                     "release": in_window(o["time"], None)})
    _write("gold_attempts", rows, "Every gold attempt from state/gold_experiment.json; the open one is valued at the latest price.")
    pts, run = [{"date": (a[0]["opened"] if a else (o["time"] if o else NOW))[:10], "bankroll": st["start"]}], st["start"]
    for x in a:
        run += x["pnl"]
        pts.append({"date": x["closed"][:10], "bankroll": round(run, 2)})
    if pts[-1]["date"] != NOW[:10]:
        pts.append({"date": NOW[:10], "bankroll": round(nav, 2)})
    _write("gold_bankroll", pts, "Bankroll after each closed attempt (last value per day), plus now with the open attempt marked to market.")
    df = fetch_bars(SYMBOL, range_="20y", interval="1d")
    _write("gold_backtest", backtest(df, lev, tpm, st["spread_bps"], st["financing"], int(st["sma"])),
           "gold_x.backtest on 20 years of GC=F daily bars: entry at the open, out at the close, stop assumed first when a day touches both; avg_result = average end value of a $100 stake after costs.")


def export_corrector():
    """The gold corrector bot (owner request 2026-12-16), plus both gold bots together."""
    from .data import latest_price
    from .gold_corrector import SYMBOL, equity, load
    from .events import in_window
    from .gold_fvg import equity as fvg_equity, load as load_fvg
    from .gold_x import load as load_x, stake_multiple
    st, gx, fv = load(), load_x(), load_fvg()
    px = latest_price(SYMBOL)
    wpx = latest_price(st.get("weekend_symbol", "PAXG-USD")) if st.get("weekend") else None
    eq, t, p = equity(st, px, wpx), st["trades"], st["pos"]
    wk = [x for x in t if x.get("market", "GC=F") != "GC=F"]
    o = gx["open"]
    x_now = gx["bankroll"] + ((stake_multiple(o["side"], o["entry"], px, gx["leverage"]) - 1) * o["stake"] if o else 0.0)
    _write("corrector_summary", [{
        "equity": eq, "start": st["start"], "pnl": eq - st["start"], "trades": len(t),
        "wins": sum(x["pnl"] > 0 for x in t), "losses": sum(x["pnl"] <= 0 for x in t),
        "side": ("long" if p["side"] > 0 else "short") if p else None, "entry": p["entry"] if p else None,
        "since": p["time"] if p else None, "take_profit": p.get("take_profit") if p else None,
        "stop": p.get("stop") if p else None, "win_rate": (sum(x["pnl"] > 0 for x in t) / len(t)) if t else None,
        "leverage": st["leverage"], "stopped": st["stopped"],
        "market": p.get("inst", "GC=F") if p else None, "weekend_on": bool(st.get("weekend")),
        "weekend_trades": len(wk), "weekend_wins": sum(x["pnl"] > 0 for x in wk),
        "weekend_pnl": sum(x["pnl"] for x in wk),
        "gold_price": px, "x_bankroll_now": x_now, "fvg_equity": fvg_equity(fv, px),
        "combined": eq + x_now + fvg_equity(fv, px), "combined_start": st["start"] + gx["start"] + fv["start"], "as_of": NOW}],
        "state/gold_corrector.json, state/gold_experiment.json and state/gold_fvg.json with the latest GC=F price. combined = the three gold bots: corrector equity + the 100x bot's bankroll_now + the sweep + FVG bot's equity.")
    _write("corrector_trades", [{k: x[k] for k in ("opened", "closed", "side", "entry", "exit", "pnl", "reason", "equity_after")} | {"market": x.get("market", "GC=F"), "release": in_window(x["opened"], x["closed"])}
                                for x in t[-60:]],
           "The corrector bot's last 60 closed trades from state/gold_corrector.json (a reversal closes one trade and opens the next).")
    pts = {}
    first = t[0]["opened"] if t else (p["time"] if p else NOW)
    pts[first[:10]] = st["start"]
    for x in t:
        pts[x["closed"][:10]] = x["equity_after"]
    pts[NOW[:10]] = eq
    _write("corrector_equity", [{"date": d, "equity": v} for d, v in sorted(pts.items())],
           "Corrector equity at the last closed trade of each day, plus now with the open position marked to market.")


def export_fvg():
    """The gold liquidity sweep + fair value gap bot (owner request 2026-12-17)."""
    from .data import latest_price
    from .events import in_window
    from .gold_fvg import SYMBOL, equity, load
    st = load()
    px = latest_price(SYMBOL)
    eq, t, p, su = equity(st, px), st["trades"], st["pos"], st["setup"]
    _write("fvg_summary", [{
        "equity": eq, "start": st["start"], "pnl": eq - st["start"], "trades": len(t),
        "wins": sum(x["pnl"] > 0 for x in t), "win_rate": (sum(x["pnl"] > 0 for x in t) / len(t)) if t else None,
        "side": ("long" if p["side"] > 0 else "short") if p else None, "entry": p["entry"] if p else None,
        "stop": p["stop"] if p else None, "target": p["target"] if p else None, "level": p["level"] if p else None,
        "waiting": (f"{su['level']} swept, waiting for a gap" if su["stage"] == "swept"
                    else f"order at {su['entry']:.2f} after a {su['level']} sweep") if su else None,
        "gold_price": px, "stopped": st["stopped"], "as_of": NOW}],
        "state/gold_fvg.json with the latest GC=F price.")
    _write("fvg_trades", [{k: x[k] for k in ("opened", "closed", "side", "level", "entry", "exit", "stop", "target", "pnl", "reason", "equity_after")} | {"release": in_window(x["opened"], x["closed"])}
                          for x in t[-60:]], "The sweep + FVG bot's last 60 closed trades.")


def export_exposure():
    """Gold held by the three gold bots together, and the corrector vs the 100x bot."""
    from .data import latest_price
    from .exposure import corrector_vs_x, snapshot
    from .gold_corrector import load as load_c
    from .gold_fvg import load as load_f
    from .gold_x import SYMBOL, load as load_x
    gx, c, f = load_x(), load_c(), load_f()
    wpx = latest_price(c.get("weekend_symbol", "PAXG-USD")) if c.get("weekend") else None
    rows = snapshot(gx, c, f, latest_price(SYMBOL), wpx)
    rows[-1].update(corrector_vs_x(gx, c))
    _write("exposure", rows, "tradingbot/exposure.py: each gold bot's open position in dollars of gold (+ long, - short), "
           "the net and gross total, and (total row) how often the corrector's trades were opposite the 100x bot.")


def export_scorecard():
    """Live results vs each gold bot's test (owner request 2026-12-17)."""
    from .gold_corrector import load as load_c
    from .gold_fvg import load as load_f
    from .gold_x import load as load_x
    from .scorecard import build
    _write("scorecard", build(load_x(), load_c(), load_f()),
           "tradingbot/scorecard.py: expected rates from each bot's test; low/high = the 95% range a live rate should fall in by chance for n trades; status too early / on track / behind / ahead / review due.")


def main():
    OUT.mkdir(exist_ok=True)
    export_changelog()
    export_backtests()
    export_alpaca()
    export_gold()
    export_corrector()
    export_fvg()
    export_scorecard()
    export_exposure()
    print("wrote", sorted(p.name for p in OUT.glob("*.json")))


if __name__ == "__main__":
    main()
