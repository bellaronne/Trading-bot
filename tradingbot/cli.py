"""Command line: python -m tradingbot <backtest|paper|status|reset> ..."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .backtest import run_backtest
from .broker import PaperBroker
from .data import fetch_many, latest_price
from .risk import RiskConfig
from .runner import make_broker, run_loop, run_once
from .strategies import STRATEGIES, get_strategy

STATE = "data/paper_account.json"


def _common(p):
    p.add_argument("--symbols", default="SPY,QQQ,TLT,GLD", help="comma separated tickers")
    p.add_argument("--strategy", default="combo", choices=sorted(STRATEGIES))
    p.add_argument("--max-position", type=float, default=0.35)
    p.add_argument("--vol-target", type=float, default=0.15)
    p.add_argument("--max-drawdown", type=float, default=0.20)


def _risk(a):
    return RiskConfig(max_position=a.max_position, vol_target=a.vol_target, max_drawdown=a.max_drawdown)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tradingbot")
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("backtest", help="historical simulation")
    _common(b)
    b.add_argument("--range", default="10y")
    b.add_argument("--cash", type=float, default=100_000)

    p = sub.add_parser("paper", help="run paper trading cycle(s)")
    _common(p)
    p.add_argument("--broker", choices=["local", "alpaca"], default="local")
    p.add_argument("--cash", type=float, default=100_000, help="starting cash for a new local account")
    p.add_argument("--loop", action="store_true", help="keep running every --interval seconds")
    p.add_argument("--interval", type=int, default=3600)
    p.add_argument("--iterations", type=int, default=0)

    sub.add_parser("status", help="show local paper account")
    sub.add_parser("reset", help="delete local paper account state")

    a = ap.parse_args(argv)
    syms = [s.strip().upper() for s in getattr(a, "symbols", "").split(",") if s.strip()]

    if a.cmd == "backtest":
        data = fetch_many(syms, range_=a.range, interval="1d")
        res = run_backtest(data, get_strategy(a.strategy), _risk(a), a.cash)
        bh = {s: float(df["close"].iloc[-1] / df["close"].iloc[0] - 1) for s, df in data.items()}
        print(json.dumps({"strategy": a.strategy, "symbols": syms,
                          "period": [str(res.equity.index[0].date()), str(res.equity.index[-1].date())],
                          "trades": len(res.fills),
                          **{k: round(v, 4) for k, v in res.stats.items()},
                          "buy_and_hold_return": {k: round(v, 4) for k, v in bh.items()}}, indent=2))
    elif a.cmd == "paper":
        broker = make_broker(a.broker, state_path=STATE, starting_cash=a.cash) if a.broker == "local" else make_broker("alpaca")
        strat = get_strategy(a.strategy)
        if a.loop:
            run_loop(syms, strat, broker, _risk(a), a.interval, a.iterations)
        else:
            print(json.dumps(run_once(syms, strat, broker, _risk(a)), indent=2))
    elif a.cmd == "status":
        if not Path(STATE).exists():
            raise SystemExit("no paper account yet; run `python -m tradingbot paper` first")
        br = PaperBroker(STATE)
        pos = br.positions()
        prices = {s: latest_price(s) for s in pos}
        eq = br.equity(prices)
        print(json.dumps({"cash": round(br.acct.cash, 2), "equity": round(eq, 2),
                          "positions": {s: {"qty": q, "price": prices[s], "value": round(q * prices[s], 2)}
                                        for s, q in pos.items()},
                          "fills": len(br.acct.fills),
                          "recent_fills": br.acct.fills[-5:]}, indent=2))
    elif a.cmd == "reset":
        Path(STATE).unlink(missing_ok=True)
        print("paper account reset")


if __name__ == "__main__":
    main()
