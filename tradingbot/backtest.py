"""Event-driven backtest: signal on bar t's close, trade at bar t+1's open."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .broker import PaperBroker, rebalance
from .indicators import realized_vol
from .risk import RiskConfig, target_weights
from .strategies import Strategy


@dataclass
class Result:
    equity: pd.Series
    fills: list
    stats: dict


def compute_stats(equity: pd.Series, periods: int = 252) -> dict:
    rets = equity.pct_change().dropna()
    years = max(len(equity) / periods, 1e-9)
    cagr = (equity.iloc[-1] / equity.iloc[0]) ** (1 / years) - 1
    vol = rets.std() * np.sqrt(periods)
    sharpe = rets.mean() / rets.std() * np.sqrt(periods) if rets.std() > 0 else 0.0
    dd = (equity / equity.cummax() - 1).min()
    return {"start": float(equity.iloc[0]), "end": float(equity.iloc[-1]),
            "total_return": float(equity.iloc[-1] / equity.iloc[0] - 1),
            "cagr": float(cagr), "vol": float(vol), "sharpe": float(sharpe),
            "max_drawdown": float(dd)}


def run_backtest(data: dict[str, pd.DataFrame], strategy: Strategy,
                 risk: RiskConfig | None = None, cash: float = 100_000.0,
                 slippage_bps: float = 5.0) -> Result:
    risk = risk or RiskConfig()
    idx = sorted(set.intersection(*(set(df.index) for df in data.values())))
    data = {s: df.loc[idx] for s, df in data.items()}
    sig = {s: strategy.signal(df) for s, df in data.items()}
    vol = {s: realized_vol(df["close"]) for s, df in data.items()}
    broker = PaperBroker(persist=False, starting_cash=cash, slippage_bps=slippage_bps)

    curve = []
    pending = None
    for i, t in enumerate(idx):
        opens = {s: float(df["open"].iat[i]) for s, df in data.items()}
        closes = {s: float(df["close"].iat[i]) for s, df in data.items()}
        if pending is not None:  # execute yesterday's decision at today's open
            rebalance(broker, pending, opens, risk.min_trade_value, str(t))
        eq = broker.mark(closes, str(t))
        curve.append(eq)
        exp = {s: float(sig[s].iat[i]) for s in data}
        v = {s: float(vol[s].iat[i]) if not np.isnan(vol[s].iat[i]) else 0.0 for s in data}
        dd = broker.drawdown(closes)
        pending = target_weights(exp, v, risk, dd)
        if dd >= risk.max_drawdown:  # breaker tripped: go flat, then re-arm from here
            broker.acct.peak_equity = eq

    equity = pd.Series(curve, index=idx)
    return Result(equity, broker.acct.fills, compute_stats(equity))
