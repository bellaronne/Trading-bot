"""Turn raw strategy exposures into portfolio target weights with risk limits."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class RiskConfig:
    max_gross: float = 1.0          # total long exposure as fraction of equity
    max_position: float = 0.35      # per-symbol cap
    vol_target: float = 0.15        # annualised vol each position is scaled toward
    max_drawdown: float = 0.20      # circuit breaker: go flat beyond this drawdown
    min_trade_value: float = 50.0   # ignore rebalances smaller than this (dollars)


def target_weights(exposures: dict[str, float], vols: dict[str, float],
                   cfg: RiskConfig, drawdown: float = 0.0) -> dict[str, float]:
    if drawdown >= cfg.max_drawdown:
        return {s: 0.0 for s in exposures}
    n = max(len(exposures), 1)
    w = {}
    for s, e in exposures.items():
        v = vols.get(s) or cfg.vol_target
        scale = min(cfg.vol_target / v, 1.0) if v > 0 else 1.0
        # equal risk budget per symbol, capped per position
        w[s] = min(max(e, 0.0) * scale * cfg.max_gross / n, cfg.max_position)
    gross = sum(w.values())
    if gross > cfg.max_gross:
        w = {s: x * cfg.max_gross / gross for s, x in w.items()}
    return w
