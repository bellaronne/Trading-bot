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
    _write("orders", [{"submitted_at": o["submitted_at"], "symbol": o["symbol"], "side": o["side"],
                       "qty": float(o["qty"] or 0), "filled_avg_price": float(o["filled_avg_price"] or 0),
                       "status": o["status"]} for o in br.recent_orders(50)],
           "Alpaca paper account, last 50 orders, /v2/orders?status=all.")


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


def export_fx():
    """The forex panels now show the gold 100x experiment (owner request 2026-12-15)."""
    from .data import latest_price
    from .gold_x import SYMBOL, load, stake_multiple
    st = load()
    px = latest_price(SYMBOL)
    o = st["open"]
    open_pnl = (stake_multiple(o["side"], o["entry"], px, st["leverage"]) - 1) * o["stake"] if o else 0.0
    nav = st["bankroll"] + open_pnl
    by_day = {"start": st["start"]}
    run = st["start"]
    for a in st["attempts"]:
        run += a["pnl"]
        by_day[a["closed"][:10]] = round(run, 2)
    by_day[NOW[:10]] = round(nav, 2)
    peak = max(list(by_day.values()) + [nav])
    a = st["attempts"]
    _write("fx_account", [{"nav": nav, "start": st["start"], "pnl": nav - st["start"],
                           "return": nav / st["start"] - 1, "drawdown": 1 - nav / peak if peak > 0 else 0.0,
                           "gross_leverage": st["leverage"] if o else 0.0, "fills": len(a),
                           "tripled": sum(x["outcome"] == "tripled" for x in a),
                           "wiped": sum(x["outcome"] == "wiped" for x in a), "as_of": NOW}],
           "Gold 100x experiment, state/gold_experiment.json: a fresh $100 stake each day; bankroll = $100 + every attempt's P/L; fills = attempts closed.")
    _write("fx_positions", ([{"pair": "XAU_USD (GC=F)", "side": "long" if o["side"] > 0 else "short",
                              "units": round(o["ounces"], 4), "notional_usd": o["ounces"] * px,
                              "weight": o["side"] * o["ounces"] * px / max(o["stake"] + open_pnl, 1e-9),
                              "unrealised_usd": open_pnl}] if o else []),
           "Open gold attempt; units = ounces; weight = leverage on the current stake value.")
    _write("fx_nav", [{"date": d if d != "start" else (a[0]["opened"][:10] if a else NOW[:10]), "nav": v}
                      for d, v in by_day.items()],
           "Gold experiment bankroll after each closed attempt, plus now.")


def main():
    OUT.mkdir(exist_ok=True)
    export_changelog()
    export_backtests()
    export_alpaca()
    export_fx()
    print("wrote", sorted(p.name for p in OUT.glob("*.json")))


if __name__ == "__main__":
    main()
