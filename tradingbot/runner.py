"""One paper-trading cycle: pull fresh data, compute targets, rebalance, log."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from .broker import AlpacaPaperBroker, PaperBroker, rebalance
from .data import fetch_bars, latest_price
from .indicators import realized_vol
from .risk import RiskConfig, annualised_cov, target_weights
from .strategies import Strategy, exposures_panel

LOG = Path("data/paper_log.jsonl")


def completed_bars(df, now=None):
    """Drop today's still-forming daily bar, so live signals use completed
    closes only, as in the backtest (signal on close t, trade on day t+1)."""
    import pandas as pd
    now = now or pd.Timestamp.now(tz="America/New_York")
    if len(df) and df.index[-1].tz_convert("America/New_York").date() >= now.date():
        return df.iloc[:-1]
    return df


def make_broker(kind: str, capital: dict | None = None, **kw):
    if kind == "alpaca":
        c = capital or {}
        return AlpacaPaperBroker(c.get("budget"), c.get("reserve"), c.get("since"))
    return PaperBroker(**kw)


def overnight_weights(cfg: dict | None, now=None) -> dict[str, float]:
    """Overnight sleeve: hold `weight` of equity (split equally across its
    symbols) from the last hourly run of the day (>= buy_hour ET) to the first
    run of the next day, capturing the close-to-open drift of US equity ETFs.
    Every other run holds none of it, so each day makes a buy and a sell per symbol."""
    import pandas as pd
    if not cfg or not cfg.get("weight") or not cfg.get("symbols"):
        return {}
    now = now or pd.Timestamp.now(tz="America/New_York")
    on = now.hour >= int(cfg.get("buy_hour", 15))
    w = float(cfg["weight"]) / len(cfg["symbols"])
    return {s: (w if on else 0.0) for s in cfg["symbols"]}


def combine_targets(core: dict[str, float], night: dict[str, float], night_weight: float,
                    max_gross: float = 1.0) -> dict[str, float]:
    """Core book scaled to (1 - night_weight), plus the overnight sleeve; never levered."""
    out = {s: w * (1 - night_weight) for s, w in core.items()} if night else dict(core)
    for s, w in night.items():
        out[s] = out.get(s, 0.0) + w
    gross = sum(out.values())
    if gross > max_gross:
        out = {s: w * max_gross / gross for s, w in out.items()}
    return out


def run_once(symbols: list[str], strategy: Strategy, broker, risk: RiskConfig | None = None,
             overnight: dict | None = None, now=None) -> dict:
    risk = risk or RiskConfig()
    if hasattr(broker, "market_open"):
        if not broker.market_open():
            rec = {"time": datetime.now(timezone.utc).isoformat(), "skipped": "market closed",
                   "equity": round(broker.equity(), 2), "positions": broker.positions()}
            _log(rec)
            return rec
        broker.cancel_open_orders()  # never stack orders across cycles
    budget_info = broker.ensure_budget() if hasattr(broker, "ensure_budget") else {}
    if budget_info.get("pending_close"):
        rec = {"time": datetime.now(timezone.utc).isoformat(), "skipped": "closing the large book; trading the budget next run",
               "budget": budget_info, "positions": broker.positions()}
        _log(rec)
        return rec
    import pandas as pd
    vols, prices, closes, bars = {}, {}, {}, {}
    night = overnight_weights(overnight, now)
    for s in set(symbols) | set(night):
        df = completed_bars(fetch_bars(s, range_="2y", interval="1d"))
        bars[s] = df
        vols[s] = float(realized_vol(df["close"]).iloc[-1])
        prices[s] = latest_price(s)
        closes[s] = df["close"]
    core_bars = {s: bars[s] for s in symbols}
    idx = sorted(set.intersection(*(set(df.index) for df in core_bars.values())))
    panel = exposures_panel(strategy, {s: df.loc[idx] for s, df in core_bars.items()})
    exposures = {s: float(panel[s].iloc[-1]) for s in symbols}
    cov = annualised_cov(pd.DataFrame({s: closes[s] for s in symbols}).dropna())
    for s in broker.positions():  # price anything still held but no longer traded
        prices.setdefault(s, latest_price(s))

    dd = (broker.drawdown(prices, risk.max_drawdown) if isinstance(broker, AlpacaPaperBroker)
          else broker.drawdown(prices))
    targets = target_weights(exposures, vols, risk, dd, cov)
    if dd < risk.max_drawdown:   # breaker tripped: stay flat, overnight sleeve included
        targets = combine_targets(targets, night, float((overnight or {}).get("weight", 0)), risk.max_gross)
    fills = rebalance(broker, targets, prices, risk.min_trade_value, band=risk.rebalance_band)
    eq = broker.mark(prices)
    if dd >= risk.max_drawdown and isinstance(broker, PaperBroker):
        broker.acct.peak_equity = eq
    broker.save()

    record = {"time": datetime.now(timezone.utc).isoformat(), "strategy": strategy.name,
              "equity": round(eq, 2), "drawdown": round(dd, 4),
              "signals": exposures, "overnight": night, "targets": {k: round(v, 4) for k, v in targets.items()},
              "prices": prices, "fills": [f.__dict__ for f in fills],
              "positions": broker.positions()}
    if budget_info:
        record["budget"] = budget_info
    _log(record)
    return record


def _log(record: dict):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as fh:
        fh.write(json.dumps(record) + "\n")


def run_loop(symbols, strategy, broker, risk=None, interval_s: int = 3600, iterations: int = 0,
             overnight: dict | None = None):
    n = 0
    while True:
        rec = run_once(symbols, strategy, broker, risk, overnight)
        print(json.dumps({k: rec[k] for k in ("time", "equity", "targets", "fills", "skipped") if k in rec}))
        n += 1
        if iterations and n >= iterations:
            return
        time.sleep(interval_s)
