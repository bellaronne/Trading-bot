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


@dataclass
class Turtle(Strategy):
    """Turtle Traders (Dennis/Eckhardt) System 2: buy a close above the prior
    55-day high, exit on a close below the prior 20-day low."""
    entry: int = 55
    exit: int = 20
    name = "turtle"

    @property
    def warmup(self) -> int:
        return self.entry

    def signal(self, df):
        c = df["close"]
        hi = c.rolling(self.entry).max().shift(1)
        lo = c.rolling(self.exit).min().shift(1)
        pos, out = 0.0, []
        for ci, h, l in zip(c.to_numpy(), hi.to_numpy(), lo.to_numpy()):
            if pos == 0.0 and h == h and ci > h:
                pos = 1.0
            elif pos == 1.0 and l == l and ci < l:
                pos = 0.0
            out.append(pos)
        return pd.Series(out, index=df.index)


@dataclass
class FaberTiming(Strategy):
    """Meb Faber's timing model: hold while price is above its 10-month
    (~210-day) moving average."""
    window: int = 210
    name = "faber"

    @property
    def warmup(self) -> int:
        return self.window

    def signal(self, df):
        c = df["close"]
        m = sma(c, self.window)
        return (c > m).astype(float).where(m.notna(), 0.0)


@dataclass
class TrendTemplate(Strategy):
    """Mark Minervini's trend template: price > 50 > 150 > 200-day SMA, the 200-day
    rising over the last month, and price within 25% of its 52-week high."""
    name = "minervini"

    @property
    def warmup(self) -> int:
        return 252

    def signal(self, df):
        c = df["close"]
        s50, s150, s200 = sma(c, 50), sma(c, 150), sma(c, 200)
        ok = (c > s50) & (s50 > s150) & (s150 > s200) & (s200 > s200.shift(21)) \
            & (c >= 0.75 * c.rolling(252).max())
        return ok.astype(float).where(s200.shift(21).notna(), 0.0)


class PanelStrategy(Strategy):
    """Cross-sectional strategy: ranks symbols against each other, so it sees
    all closes at once. signal_panel(closes) -> exposures with the same shape."""

    def signal(self, df):
        raise TypeError(f"{self.name} ranks across symbols; use signal_panel")

    def signal_panel(self, closes: pd.DataFrame) -> pd.DataFrame:
        raise NotImplementedError


@dataclass
class DualMomentum(PanelStrategy):
    """Gary Antonacci's dual momentum: hold the top-K symbols by 12-month return
    (relative momentum), each only while that return is positive (absolute)."""
    lookback: int = 252
    top: int = 2
    name = "dual_momentum"

    @property
    def warmup(self) -> int:
        return self.lookback

    def signal_panel(self, closes):
        mom = closes.pct_change(self.lookback)
        rank = mom.rank(axis=1, ascending=False)
        return ((rank <= self.top) & (mom > 0)).astype(float)


@dataclass
class ClenowMomentum(PanelStrategy):
    """Andreas Clenow (Stocks on the Move): rank by annualised exponential
    regression slope x R^2 over 90 days; hold the top-K that are above their
    100-day SMA."""
    window: int = 90
    top: int = 2
    trend: int = 100
    name = "clenow"

    @property
    def warmup(self) -> int:
        return max(self.window, self.trend)

    def signal_panel(self, closes):
        import numpy as np
        logp = np.log(closes)
        x = np.arange(self.window, dtype=float)
        xm = x - x.mean()
        sxx = (xm ** 2).sum()

        def score(y):
            ym = y - y.mean()
            b = (xm * ym).sum() / sxx
            ss = (ym ** 2).sum()
            r2 = (b * b * sxx) / ss if ss > 0 else 0.0
            return ((np.exp(b) ** 252) - 1) * r2

        sc = logp.rolling(self.window).apply(score, raw=True)
        above = closes > closes.rolling(self.trend).mean()
        rank = sc.where(above).rank(axis=1, ascending=False)
        return ((rank <= self.top) & above & (sc > 0)).astype(float)


STRATEGIES = {"sma_cross": SmaCross, "rsi_mr": RsiMeanReversion, "combo": TrendRsiCombo,
              "trend_ensemble": TrendEnsemble, "turtle": Turtle, "faber": FaberTiming,
              "minervini": TrendTemplate, "dual_momentum": DualMomentum, "clenow": ClenowMomentum}


@dataclass
class Blend(PanelStrategy):
    """Equal-weight average of several strategies' exposures."""
    parts: tuple = ("sma_cross", "turtle")
    name = "blend"

    @property
    def warmup(self) -> int:
        return max(STRATEGIES[p]().warmup for p in self.parts)

    def signal_panel(self, closes):
        data = {s: pd.DataFrame({"close": closes[s]}) for s in closes}
        return sum(exposures_panel(STRATEGIES[p](), data) for p in self.parts) / len(self.parts)


def exposures_panel(strategy: Strategy, data: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Exposure for every symbol and bar, for per-symbol and cross-sectional strategies alike."""
    if isinstance(strategy, PanelStrategy):
        closes = pd.DataFrame({s: df["close"] for s, df in data.items()})
        return strategy.signal_panel(closes).fillna(0.0)
    return pd.DataFrame({s: strategy.signal(df) for s, df in data.items()})


def get_strategy(name: str, **params) -> Strategy:
    try:
        return STRATEGIES[name](**params)
    except KeyError:
        raise SystemExit(f"unknown strategy {name!r}; choose from {sorted(STRATEGIES)}")
