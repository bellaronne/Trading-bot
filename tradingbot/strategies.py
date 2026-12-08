"""Strategies map a bar history to a desired exposure in [0, 1] (long-only).

Every strategy only looks at data up to and including the last bar it is
given, so the backtester can call it bar by bar without look-ahead.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .indicators import rsi, sma


class Strategy:
    name = "base"
    warmup = 0

    def signal(self, df: pd.DataFrame) -> pd.Series:
        """Vectorised exposure series aligned to df.index (value at t uses data <= t)."""
        raise NotImplementedError


@dataclass
class SmaCross(Strategy):
    fast: int = 20
    slow: int = 100
    name = "sma_cross"

    @property
    def warmup(self) -> int:
        return self.slow

    def signal(self, df):
        c = df["close"]
        return (sma(c, self.fast) > sma(c, self.slow)).astype(float).where(sma(c, self.slow).notna(), 0.0)


@dataclass
class RsiMeanReversion(Strategy):
    """Buy oversold dips inside an uptrend; exit when RSI recovers."""
    period: int = 2
    entry: float = 10.0
    exit: float = 70.0
    trend: int = 200
    name = "rsi_mr"

    @property
    def warmup(self) -> int:
        return self.trend

    def signal(self, df):
        c = df["close"]
        r = rsi(c, self.period)
        uptrend = c > sma(c, self.trend)
        pos, out = 0.0, []
        for ri, up in zip(r.to_numpy(), uptrend.to_numpy()):
            if pos == 0.0 and up and ri < self.entry:
                pos = 1.0
            elif pos == 1.0 and (ri > self.exit or not up):
                pos = 0.0
            out.append(pos)
        return pd.Series(out, index=df.index)


@dataclass
class TrendRsiCombo(Strategy):
    """Half weight from the SMA trend, half from RSI mean reversion."""
    name = "combo"

    def __post_init__(self):
        self.a, self.b = SmaCross(), RsiMeanReversion()

    @property
    def warmup(self) -> int:
        return max(self.a.warmup, self.b.warmup)

    def signal(self, df):
        return 0.5 * self.a.signal(df) + 0.5 * self.b.signal(df)


@dataclass
class TrendEnsemble(Strategy):
    """Average of 8 binary trend votes: price above its 20/50/100/200-day SMA, and
    positive 1/3/6/12-month return. Exposure moves in steps of 1/8, so it scales
    in and out of trends instead of flipping all-or-nothing on one crossover."""
    sma_windows: tuple = (20, 50, 100, 200)
    mom_windows: tuple = (21, 63, 126, 252)
    name = "trend_ensemble"

    @property
    def warmup(self) -> int:
        return max(*self.sma_windows, *self.mom_windows)

    def signal(self, df):
        c = df["close"]
        votes = [(c > sma(c, n)).where(sma(c, n).notna()) for n in self.sma_windows]
        votes += [(c.pct_change(n) > 0).where(c.shift(n).notna()) for n in self.mom_windows]
        v = pd.concat(votes, axis=1).astype(float)
        return v.mean(axis=1, skipna=False).fillna(0.0)


STRATEGIES = {"sma_cross": SmaCross, "rsi_mr": RsiMeanReversion, "combo": TrendRsiCombo,
              "trend_ensemble": TrendEnsemble}


def get_strategy(name: str, **params) -> Strategy:
    try:
        return STRATEGIES[name](**params)
    except KeyError:
        raise SystemExit(f"unknown strategy {name!r}; choose from {sorted(STRATEGIES)}")
