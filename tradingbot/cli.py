"""Command line: python -m tradingbot <backtest|compare|paper|status|report|reset> ...

Defaults come from tradingbot.json; flags override them for one run.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import config
from .backtest import run_backtest
from .broker import AlpacaPaperBroker, PaperBroker
from .data import fetch_many, latest_price
from .runner import make_broker, run_loop, run_once
from .strategies import STRATEGIES, get_strategy

STATE = "data/paper_account.json"


def set_capital(st: dict, usd: float, when: str, note: str = "") -> dict:
    """v0.47: give a gold sim bot `usd` dollars (owner decision). The difference to its cash is
    recorded in `flows` as a deposit (+) or withdrawal (-), its trades are kept, `capital` (the base
    of its loss limit) becomes `usd`, and a bot stopped at its loss limit starts again from the next bar."""
    if not usd > 0:
        raise SystemExit("capital must be a positive number of dollars")
    if st.get("pos"):
        raise SystemExit("the bot has an open trade: set its capital once it is flat")
    flow = {"time": when, "amount": round(usd - st["cash"], 4), "cash_before": round(st["cash"], 4),
            "cash_after": usd, "note": note}
    st.setdefault("flows", []).append(flow)
    st["cash"], st["capital"], st["capital_since"] = usd, usd, when
    if st.get("stopped"):                  # skip the bars it sat out: no trading them in hindsight
        st["stopped"], st["last_bar"] = False, when
        if "setup" in st:
            st["setup"] = None
    return flow


def _common(p):
    p.add_argument("--symbols", help="comma separated tickers (default: tradingbot.json)")
    p.add_argument("--strategy", choices=sorted(STRATEGIES), help="default: tradingbot.json")
    p.add_argument("--max-position", type=float)
    p.add_argument("--vol-target", type=float)
    p.add_argument("--max-drawdown", type=float)
    p.add_argument("--band", type=float, help="rebalance band (fraction of equity)")


def _r(x):
    return {k: round(v, 4) if isinstance(v, float) else v for k, v in x.items()}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tradingbot")
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("backtest", help="historical simulation")
    _common(b)
    b.add_argument("--range", default="20y")
    b.add_argument("--cash", type=float, default=100_000)

    c = sub.add_parser("compare", help="backtest every strategy, full period + last 30%% out-of-sample")
    _common(c)
    c.add_argument("--range", default="20y")

    p = sub.add_parser("paper", help="run paper trading cycle(s)")
    _common(p)
    p.add_argument("--broker", choices=["local", "alpaca"], default="local")
    p.add_argument("--cash", type=float, default=100_000, help="starting cash for a new local account")
    p.add_argument("--loop", action="store_true", help="keep running every --interval seconds")
    p.add_argument("--interval", type=int, default=3600)
    p.add_argument("--iterations", type=int, default=0)

    fb = sub.add_parser("fx-backtest", help="backtest every forex strategy (long/short)")
    fb.add_argument("--timeframe", choices=["1d", "4h", "1h", "20y-closes"], default="1d",
                    help="1d/4h/1h: clean candles rebuilt from hourly data (~2 years, all strategies); "
                         "20y-closes: 20 years of daily closes (close-only strategies)")
    fp = sub.add_parser("fx-paper", help="run one daily forex cycle")
    fp.add_argument("--broker", choices=["sim", "oanda"], default="sim",
                    help="sim = self-hosted paper account in state/ (default); oanda = OANDA practice")
    sub.add_parser("fx-report", help="show the forex paper account")
    sub.add_parser("gold-paper", help="run one daily cycle of the gold 100x experiment (sim)")
    sub.add_parser("gold-report", help="show the gold 100x experiment")
    sub.add_parser("gold-check", help="close the open 100x attempt early if its stop, trailing stop or target was hit")
    sub.add_parser("archive", help="save the 1-minute and 15-minute gold bars Yahoo serves now into state/archive")
    sub.add_parser("scorecard", help="live gold bot results vs their tests")
    cp = sub.add_parser("capital", help="set a gold sim bot's money (owner decision): records the deposit or withdrawal, keeps its trades")
    cp.add_argument("bot", choices=["fvg", "rsi"])
    cp.add_argument("usd", type=float)
    cp.add_argument("--note", default="")
    rc = sub.add_parser("reconcile", help="replay each gold bot on the same bars and compare with its live trades")
    rc.add_argument("--days", type=int, default=7)
    sub.add_parser("backtests", help="replay the gold bots' live code on past prices for the dashboard's Backtests page")
    sub.add_parser("fvg-paper", help="replay new hourly bars for the gold sweep + FVG bot (sim)")
    sub.add_parser("fvg-report", help="show the gold sweep + FVG bot")
    sub.add_parser("rsi-paper", help="replay new 15-minute bars for the gold RSI bot (sim)")
    sub.add_parser("rsi-report", help="show the gold RSI bot")
    fr = sub.add_parser("fx-reset", help="close all forex positions, archive the account, start a new one")
    fr.add_argument("--cash", type=float, required=True)

    sub.add_parser("status", help="show local paper account")
    sub.add_parser("report", help="show Alpaca paper account: equity, drawdown, positions, recent orders")
    sub.add_parser("reset", help="delete local paper account state")

    a = ap.parse_args(argv)
    cfg = config.load()
    syms = ([s.strip().upper() for s in a.symbols.split(",") if s.strip()]
            if getattr(a, "symbols", None) else cfg["symbols"])
    strat_name = getattr(a, "strategy", None) or cfg["strategy"]
    risk = config.risk_config(cfg, max_position=getattr(a, "max_position", None),
                              vol_target=getattr(a, "vol_target", None),
                              max_drawdown=getattr(a, "max_drawdown", None),
                              rebalance_band=getattr(a, "band", None))

    if a.cmd == "backtest":
        data = fetch_many(syms, range_=a.range, interval="1d")
        res = run_backtest(data, get_strategy(strat_name), risk, a.cash)
        bh = {s: float(df["close"].iloc[-1] / df["close"].iloc[0] - 1) for s, df in data.items()}
        print(json.dumps({"strategy": strat_name, "symbols": syms,
                          "period": [str(res.equity.index[0].date()), str(res.equity.index[-1].date())],
                          **_r(res.stats), "buy_and_hold_return": _r(bh)}, indent=2))
    elif a.cmd == "compare":
        data = fetch_many(syms, range_=a.range, interval="1d")
        rows = []
        for name in sorted(STRATEGIES):
            res = run_backtest(data, get_strategy(name), risk)
            cut = int(len(res.equity) * 0.7)
            from .backtest import compute_stats
            oos = compute_stats(res.equity.iloc[cut:])
            rows.append({"strategy": name, "cagr": res.stats["cagr"], "sharpe": res.stats["sharpe"],
                         "max_dd": res.stats["max_drawdown"], "calmar": res.stats["calmar"],
                         "trades/yr": res.stats["trades_per_year"],
                         "oos_cagr": oos["cagr"], "oos_sharpe": oos["sharpe"], "oos_max_dd": oos["max_drawdown"]})
        print(f"{syms} {a.range}, out-of-sample = last 30% of the period")
        keys = list(rows[0])
        print("  ".join(f"{k:>14}" for k in keys))
        for r in sorted(rows, key=lambda r: -r["calmar"]):
            print("  ".join(f"{r[k]:>14.3f}" if isinstance(r[k], float) else f"{r[k]:>14}" for k in keys))
    elif a.cmd == "paper":
        broker = (make_broker("local", state_path=STATE, starting_cash=a.cash)
                  if a.broker == "local" else make_broker("alpaca", cfg.get("capital")))
        strat = get_strategy(strat_name)
        if a.loop:
            run_loop(syms, strat, broker, risk, a.interval, a.iterations, cfg.get("overnight"))
        else:
            print(json.dumps(run_once(syms, strat, broker, risk, cfg.get("overnight")), indent=2))
    elif a.cmd == "status":
        if not Path(STATE).exists():
            raise SystemExit("no paper account yet; run `python -m tradingbot paper` first")
        br = PaperBroker(STATE)
        pos = br.positions()
        prices = {s: latest_price(s) for s in pos}
        print(json.dumps({"cash": round(br.acct.cash, 2), "equity": round(br.equity(prices), 2),
                          "positions": {s: {"qty": q, "price": prices[s], "value": round(q * prices[s], 2)}
                                        for s, q in pos.items()},
                          "fills": len(br.acct.fills), "recent_fills": br.acct.fills[-5:]}, indent=2))
    elif a.cmd == "report":
        br = AlpacaPaperBroker()
        acct = br._get("/v2/account")
        eq, peak = float(acct["equity"]), br.peak_equity()
        print(json.dumps({
            "equity": eq, "cash": float(acct["cash"]), "peak_equity_1y": peak,
            "drawdown": round(br.drawdown(), 4),
            "positions": {p["symbol"]: {"qty": float(p["qty"]), "market_value": float(p["market_value"]),
                                        "unrealized_pl": float(p["unrealized_pl"])}
                          for p in br._get("/v2/positions")},
            "recent_orders": [{k: o.get(k) for k in ("submitted_at", "symbol", "side", "qty",
                                                     "filled_avg_price", "status")}
                              for o in br.recent_orders(10)]}, indent=2))
    elif a.cmd == "fx-backtest":
        from .backtest import compute_stats
        from .fx import FX_STRATEGIES, PAIRS, FxRisk, fx_backtest, load_closes
        from .fx_carry import CARRY_STRATEGIES
        from .fx_patterns import PATTERN_STRATEGIES, load_ohlc_hourly
        fxc = cfg.get("fx", {})
        pairs = fxc.get("pairs", PAIRS)
        base = FxRisk(**fxc.get("risk", {}))
        if a.timeframe == "20y-closes":
            # 20 years of Yahoo daily closes: valid for close-only strategies only
            closes, px, names, periods = load_closes(pairs, "20y"), None, list(FX_STRATEGIES) + list(CARRY_STRATEGIES), 252
        else:
            px = load_ohlc_hourly(pairs, a.timeframe)
            closes = px["close"]
            names = list(FX_STRATEGIES) + list(CARRY_STRATEGIES) + list(PATTERN_STRATEGIES)
            periods = {"1h": 6000, "4h": 1500, "1d": 260}[a.timeframe]
            base.cov_window = {"1h": 240, "4h": 120, "1d": 60}[a.timeframe]
        print(f"{list(closes.columns)} {a.timeframe}: {closes.index[0].date()}..{closes.index[-1].date()}, "
              f"recent = last 30%, cost 1.5 bp per trade")
        for name in names:
            eq, _, trades = fx_backtest(closes, name, base, ohlc=px, periods=periods)
            st, oos = compute_stats(eq, periods), compute_stats(eq.iloc[int(len(eq) * 0.7):], periods)
            live = " (live)" if name == fxc.get("strategy") else ""
            print(f"{name + live:28s} cagr {st['cagr']:7.2%}  sharpe {st['sharpe']:5.2f}  max_dd {st['max_drawdown']:7.2%}  "
                  f"trades/yr {trades / (len(eq) / periods):5.0f} | recent cagr {oos['cagr']:7.2%} sharpe {oos['sharpe']:5.2f}")
    elif a.cmd == "fx-paper":
        from .fx import OandaPractice, SimFxBroker, fx_run_once
        print(json.dumps(fx_run_once(cfg, OandaPractice() if a.broker == "oanda" else SimFxBroker()), indent=2))
    elif a.cmd == "fx-report":
        from .fx import SimFxBroker, usd_per_unit
        br = SimFxBroker()
        nav = br.nav()
        print(json.dumps({"nav": round(nav, 2), "start": br.st["start"], "pnl": round(nav - br.st["start"], 2),
                          "realised_cash": round(br.st["cash"], 2),
                          "positions": {p: {"units": u, "avg": br.st["positions"][p]["avg"], "price": br.price(p),
                                            "notional_usd": round(abs(u) * usd_per_unit(p, br.price(p)), 2),
                                            "unrealised_usd": round(br._unreal_usd(p, br.st["positions"][p]), 2)}
                                        for p, u in br.positions().items()},
                          "fills": len(br.st["fills"]), "recent_fills": br.st["fills"][-7:]}, indent=2))
    elif a.cmd == "gold-paper":
        from .gold_x import run_live
        print(json.dumps(run_live(cfg.get("gold")), indent=2, default=str))
    elif a.cmd == "gold-check":
        from .gold_x import run_check
        print(json.dumps(run_check(cfg.get("gold")), indent=2, default=str))
    elif a.cmd == "gold-report":
        from .data import latest_price
        from .gold_x import SYMBOL, load, summary
        print(json.dumps(summary(load(), latest_price(SYMBOL)), indent=2, default=str))
    elif a.cmd == "archive":
        from .archive import run as run_archive
        print(json.dumps(run_archive(), indent=2))
    elif a.cmd == "backtests":
        from .backtests import run as run_bt
        for r in run_bt():
            print(json.dumps({k: v for k, v in r.items() if k != "note"}, default=float))
    elif a.cmd == "scorecard":
        from .gold_fvg import load as load_f
        from .gold_x import load as load_x
        from .gold_rsi import load as load_r
        from .scorecard import build
        for r in build(load_x(), load_f(), load_r(), fvg_since=cfg.get("gold_fvg", {}).get("rules_since")):
            live = "-" if r["live"] is None else f"{r['live']:.0%}"
            print(f"{r['bot']:32s} {r['measure']:8s} expected {r['expected']:.0%} live {live:>5s} "
                  f"n {r['n']:3d} range {r['low']:.0%}-{r['high']:.0%} P/L {r['pnl']:+8.2f}  {r['status']}"
                  + (f" ({r['review']})" if r["review"] else ""))
    elif a.cmd == "capital":
        from datetime import datetime, timezone
        from . import gold_fvg, gold_rsi
        mod, key = {"fvg": (gold_fvg, "gold_fvg"), "rsi": (gold_rsi, "gold_rsi")}[a.bot]
        st = mod.load(cfg=cfg.get(key))
        flow = set_capital(st, a.usd, datetime.now(timezone.utc).isoformat(timespec="seconds"), a.note)
        mod.save(st)
        print(json.dumps(flow))
    elif a.cmd == "reconcile":
        from .backtests import reconcile
        for r in reconcile(a.days):
            print(json.dumps(r, default=str))
    elif a.cmd == "fvg-paper":
        from .gold_fvg import run_live as run_fvg
        print(json.dumps(run_fvg(cfg.get("gold_fvg")), indent=2, default=str))
    elif a.cmd == "fvg-report":
        from .data import latest_price
        from .gold_fvg import SYMBOL, load as load_fvg, summary as fvg_summary
        print(json.dumps(fvg_summary(load_fvg(), latest_price(SYMBOL)), indent=2, default=str))
    elif a.cmd == "rsi-paper":
        from .gold_rsi import run_live as run_rsi
        print(json.dumps(run_rsi(cfg.get("gold_rsi")), indent=2, default=str))
    elif a.cmd == "rsi-report":
        from .data import latest_price
        from .gold_rsi import SYMBOL, load as load_rsi, summary as rsi_summary
        print(json.dumps(rsi_summary(load_rsi(), latest_price(SYMBOL)), indent=2, default=str))
    elif a.cmd == "fx-reset":
        from .fx import SimFxBroker
        print(json.dumps(SimFxBroker().reset(a.cash), indent=2))
    elif a.cmd == "reset":
        Path(STATE).unlink(missing_ok=True)
        print("paper account reset")


if __name__ == "__main__":
    main()
