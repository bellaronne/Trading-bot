"""Overfitting checks for strategy selection.

After trying many strategies, the best backtest Sharpe is partly luck. The
Deflated Sharpe Ratio (Bailey & Lopez de Prado, 2014) is the probability that
the chosen strategy's true Sharpe beats the best Sharpe expected from luck
alone across all the trials. Idea taken from Vibe-Trading's quantlib
(HKUDS/Vibe-Trading, MIT); this is an independent, minimal implementation.
"""
from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np
import pandas as pd

_N = NormalDist()
EULER = 0.5772156649015329


def psr(returns: pd.Series, benchmark_sr: float = 0.0) -> float:
    """Probabilistic Sharpe ratio, with per-period Sharpes. Penalises negative
    skew and fat tails."""
    r = pd.Series(returns).dropna()
    r = r[r != 0] if (r != 0).sum() > 30 else r
    sd = r.std(ddof=1)
    if len(r) < 30 or sd == 0:
        return float("nan")
    sr = r.mean() / sd
    skew, kurt = float(r.skew()), float(r.kurt()) + 3.0
    var = 1 - skew * sr + (kurt - 1) / 4 * sr ** 2
    return _N.cdf((sr - benchmark_sr) * math.sqrt(len(r) - 1) / math.sqrt(max(var, 1e-12)))


def expected_max_sharpe(n_trials: int, sr_std: float) -> float:
    """Per-period Sharpe that the best of n_trials reaches by luck alone."""
    if n_trials < 2 or sr_std <= 0:
        return 0.0
    return sr_std * ((1 - EULER) * _N.inv_cdf(1 - 1 / n_trials)
                     + EULER * _N.inv_cdf(1 - 1 / (n_trials * math.e)))


def deflated_sharpe(chosen: pd.Series, all_trials: dict[str, pd.Series]) -> dict:
    """DSR of `chosen` given every strategy tried (daily returns each)."""
    srs = [s.dropna().mean() / s.dropna().std(ddof=1) for s in all_trials.values() if s.dropna().std() > 0]
    bar = expected_max_sharpe(len(srs), float(np.std(srs, ddof=1)) if len(srs) > 1 else 0.0)
    return {"dsr": psr(chosen, bar), "psr": psr(chosen, 0.0), "n_trials": len(srs),
            "luck_bar_annual": bar * math.sqrt(252)}
