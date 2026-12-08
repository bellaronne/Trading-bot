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


def compute_stats(equity: pd.Series, periods: int = 252, fills: list | None = None) -> dict:
    rets = equity.pct_change().dropna()
    years = max(len(equity) / periods, 1e-9)
    cagr = (equity.iloc[-1] / equity.iloc[0]) ** (1 / years) - 1
    vol = rets.std() * np.sqrt(periods)
    sharpe = rets.mean() / rets.std() * np.sqrt(periods) if rets.std() > 0 else 0.0
    dd = (equity / equity.cummax() - 1).min()
    out = {"total_return": float(equity.iloc[-1] / equity.iloc[0] - 1),
           "cagr": float(cagr), "vol": float(vol), "sharpe": float(sharpe),
           "max_drawdown": float(dd), "calmar": float(cagr / -dd) if dd < 0 else 0.0}
    if fills is not None:
        out["trades_per_year"] = len(fills) / years
    return out


def run_backtest(data: dict[str, pd.DataFrame], strategy: Strategy,
                 risk: RiskConfig | None = None, cash: float = 100_000.0,
                 slippage_bps: float = 5.0, cov_window: int = 60) -> Result:
    risk = risk or RiskConfig()
    idx = sorted(set.intersection(*(set(df.index) for df in data.values())))
    data = {s: df.loc[idx] for s, df in data.items()}
    syms = list(data)
    closes = pd.DataFrame({s: df["close"] for s, df in data.items()})
    rets = closes.pct_change()
    sig = pd.DataFrame({s: strategy.signal(df) for s, df in data.items()})
    vol = pd.DataFrame({s: realized_vol(df["close"]) for s, df in data.items()})
    opens = pd.DataFrame({s: df["open"] for s, df in data.items()})
    broker = PaperBroker(persist=False, starting_cash=cash, slippage_bps=slippage_bps)

    curve, pending = [], None
    for i, t in enumerate(idx):
        o = opens.iloc[i].to_dict()
        c = closes.iloc[i].to_dict()
        if pending is not None:  # execute yesterday's decision at today's open
            rebalance(broker, pending, o, risk.min_trade_value, str(t), risk.rebalance_band)
        eq = broker.mark(c, str(t))
        curve.append(eq)
        if i < cov_window:
            pending = {s: 0.0 for s in syms}
            continue
        cov = rets.iloc[i - cov_window + 1:i + 1].cov() * 252
        v = {s: float(x) if not np.isnan(x) else 0.0 for s, x in vol.iloc[i].items()}
        dd = broker.drawdown(c)
        pending = target_weights(sig.iloc[i].to_dict(), v, risk, dd, cov)
        if dd >= risk.max_drawdown:  # breaker tripped: go flat, then re-arm from here
            broker.acct.peak_equity = eq

    equity = pd.Series(curve, index=idx)
    return Result(equity, broker.acct.fills, compute_stats(equity, fills=broker.acct.fills))
