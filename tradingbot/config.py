"""Bot settings live in tradingbot.json at the repo root, so the scheduled task
always runs whatever is committed there; CLI flags override it."""
from __future__ import annotations

import json
from pathlib import Path

from .risk import RiskConfig

PATH = Path(__file__).resolve().parent.parent / "tradingbot.json"
DEFAULTS = {"strategy": "sma_cross", "symbols": ["SPY", "QQQ", "TLT", "GLD"], "risk": {}}


def load(path: Path = PATH) -> dict:
    cfg = dict(DEFAULTS)
    if path.exists():
        cfg.update(json.loads(path.read_text()))
    return cfg


def risk_config(cfg: dict, **overrides) -> RiskConfig:
    vals = {**cfg.get("risk", {}), **{k: v for k, v in overrides.items() if v is not None}}
    return RiskConfig(**vals)
