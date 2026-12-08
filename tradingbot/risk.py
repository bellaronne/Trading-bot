"""Turn raw strategy exposures into portfolio target weights with risk limits.

Sizing: inverse-volatility weights across the whole universe, multiplied by each
symbol's exposure, then the whole book is scaled so its *portfolio* volatility
(using the recent covariance matrix) hits vol_target, subject to per-position
and gross caps. A drawdown circuit breaker overrides everything.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class RiskConfig:
    max_gross: float = 1.0          # total long exposure as fraction of equity (1.0 = no leverage)
    max_position: float = 0.40      # per-symbol cap
    vol_target: float = 0.10        # annualised portfolio volatility target
    max_drawdown: float = 0.20      # circuit breaker: go flat beyond this drawdown
    min_trade_value: float = 50.0   # ignore orders smaller than this (dollars)
    rebalance_band: float = 0.03    # only trade a symbol when its weight is off by more than this


def target_weights(exposures: dict[str, float], vols: dict[str, float],
                   cfg: RiskConfig, drawdown: float = 0.0,
                   cov: pd.DataFrame | None = None) -> dict[str, float]:
    syms = list(exposures)
    if drawdown >= cfg.max_drawdown or not syms:
        return {s: 0.0 for s in syms}

    inv = {s: 1.0 / vols[s] if vols.get(s, 0) > 0 else 0.0 for s in syms}
    total_inv = sum(inv.values()) or 1.0
    w = np.array([max(exposures[s], 0.0) * inv[s] / total_inv for s in syms])
    if w.sum() <= 0:
        return {s: 0.0 for s in syms}

    # Portfolio vol of the unscaled book: use covariance if given, else assume
    # zero correlation (conservative fallback is perfect correlation).
    if cov is not None and set(syms) <= set(cov.columns):
        c = cov.loc[syms, syms].to_numpy()
        port_vol = float(np.sqrt(max(w @ c @ w, 0.0)))
    else:
        port_vol = float(sum(w[i] * vols.get(s, cfg.vol_target) for i, s in enumerate(syms)))
    scale = cfg.vol_target / port_vol if port_vol > 0 else 1.0

    w = np.minimum(w * scale, cfg.max_position)
    gross = w.sum()
    if gross > cfg.max_gross:
        w *= cfg.max_gross / gross
    return {s: float(x) for s, x in zip(syms, w)}


def annualised_cov(closes: pd.DataFrame, window: int = 60, periods: int = 252) -> pd.DataFrame:
    return closes.pct_change().iloc[-window:].cov() * periods
