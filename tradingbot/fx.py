"""Daily forex sleeve: long/short strategies on major currency pairs.

Signals are computed on the daily close and held until the next daily close
(the cycle runs once a day just after the 17:00 New York FX roll). Positions
are sized by volatility so each pair contributes similar risk, scaled to a
portfolio volatility target, with a gross-leverage cap.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .data import fetch_bars
from .indicators import rsi

PAIRS = ["EUR_USD", "GBP_USD", "USD_JPY", "AUD_USD", "USD_CAD", "USD_CHF", "NZD_USD"]


def yahoo_symbol(pair: str) -> str:
    return pair.replace("_", "") + "=X"


# ---------------------------------------------------------------- strategies
# Each returns a DataFrame of target exposures in [-1, 1] (index = dates,
# columns = pairs), using only data up to and including that day's close.

def fx_tsmom(closes: pd.DataFrame, lookback: int = 63) -> pd.DataFrame:
    """Time-series momentum (Moskowitz, Ooi & Pedersen): long pairs up over the
    last ~3 months, short pairs down."""
    return np.sign(closes.pct_change(lookback)).fillna(0.0)


def fx_breakout(closes: pd.DataFrame, n: int = 20) -> pd.DataFrame:
    """Donchian 20-day breakout, long and short, held until the opposite break."""
    hi = closes.rolling(n).max().shift(1)
    lo = closes.rolling(n).min().shift(1)
    sig = pd.DataFrame(np.where(closes > hi, 1.0, np.where(closes < lo, -1.0, np.nan)),
                       index=closes.index, columns=closes.columns)
    return sig.ffill().fillna(0.0)


def fx_rsi2(closes: pd.DataFrame, lo: float = 10, hi: float = 90) -> pd.DataFrame:
    """Connors-style RSI(2) reversal, both directions: long when RSI(2) < 10,
    short when > 90, flat when RSI crosses back through 50."""
    out = {}
    for c in closes:
        r = rsi(closes[c], 2).to_numpy()
        pos, vals = 0.0, []
        for x in r:
            if x != x:
                vals.append(0.0); continue
            if x < lo:
                pos = 1.0
            elif x > hi:
                pos = -1.0
            elif (pos > 0 and x > 50) or (pos < 0 and x < 50):
                pos = 0.0
            vals.append(pos)
        out[c] = vals
    return pd.DataFrame(out, index=closes.index)


def fx_reversal(closes: pd.DataFrame, n: int = 5) -> pd.DataFrame:
    """Short-term reversal: fade the last week's move, scaled by its z-score."""
    r = closes.pct_change(n)
    vol = closes.pct_change().rolling(60).std() * np.sqrt(n)
    return (-r / vol).clip(-1, 1).fillna(0.0)


def fx_trend_daily(closes: pd.DataFrame, fast: int = 5, slow: int = 20) -> pd.DataFrame:
    """Fast daily trend: long when the 5-day average is above the 20-day, short below."""
    f, s = closes.rolling(fast).mean(), closes.rolling(slow).mean()
    return np.sign(f - s).where(s.notna(), 0.0).fillna(0.0)


FX_STRATEGIES = {"fx_tsmom": fx_tsmom, "fx_breakout": fx_breakout, "fx_rsi2": fx_rsi2,
                 "fx_reversal": fx_reversal, "fx_trend_daily": fx_trend_daily}


def fx_signal(name: str, closes: pd.DataFrame) -> pd.DataFrame:
    if "+" in name:  # equal-weight blend, e.g. "fx_tsmom+fx_rsi2"
        parts = name.split("+")
        return sum(FX_STRATEGIES[p](closes) for p in parts) / len(parts)
    return FX_STRATEGIES[name](closes)


# ---------------------------------------------------------------- sizing

@dataclass
class FxRisk:
    vol_target: float = 0.15     # annualised portfolio vol target for the FX sleeve
    max_gross: float = 3.0       # total notional / sleeve equity
    max_pair: float = 1.0        # per-pair notional / sleeve equity
    cov_window: int = 60
    band: float = 0.25           # only re-size a pair when its weight moves this much (or flips side)


def fx_weights(sig_row: pd.Series, rets_window: pd.DataFrame, risk: FxRisk) -> pd.Series:
    vol = rets_window.std() * np.sqrt(252)
    inv = (1 / vol).replace([np.inf, -np.inf], 0).fillna(0)
    w = sig_row * inv / max(inv.sum(), 1e-12)
    if (w.abs().sum()) == 0:
        return w * 0
    cov = rets_window.cov() * 252
    pv = float(np.sqrt(max(w @ cov @ w, 0)))
    w = w * (risk.vol_target / pv if pv > 0 else 0)
    w = w.clip(-risk.max_pair, risk.max_pair)
    g = w.abs().sum()
    return w * (risk.max_gross / g) if g > risk.max_gross else w


def apply_band(cur: pd.Series, tgt: pd.Series, band: float) -> pd.Series:
    """Keep the current weight unless the target moved by more than band or flipped side."""
    move = ((tgt - cur).abs() > band) | (np.sign(tgt) != np.sign(cur))
    return tgt.where(move, cur)


# ---------------------------------------------------------------- backtest

def load_closes(pairs=PAIRS, range_: str = "20y") -> pd.DataFrame:
    return pd.DataFrame({p: fetch_bars(yahoo_symbol(p), range_=range_)["close"] for p in pairs}).ffill().dropna()


def fx_backtest(closes: pd.DataFrame, strategy: str, risk: FxRisk | None = None,
                cost_bps: float = 1.5, cash: float = 100_000.0):
    """Positions set at close t earn the close-to-close return of t+1.
    Cost: cost_bps of notional traded (spread + slippage)."""
    risk = risk or FxRisk()
    rets = closes.pct_change().fillna(0.0)
    sig = fx_signal(strategy, closes)
    W = pd.DataFrame(0.0, index=closes.index, columns=closes.columns)
    cur = pd.Series(0.0, index=closes.columns)
    for i in range(risk.cov_window, len(closes)):
        tgt = fx_weights(sig.iloc[i], rets.iloc[i - risk.cov_window + 1:i + 1], risk)
        cur = apply_band(cur, tgt, risk.band)
        W.iloc[i] = cur
    held = W.shift(1).fillna(0.0)
    turnover = (W - W.shift(1).fillna(0.0)).abs().sum(axis=1)
    daily = (held * rets).sum(axis=1) - turnover.shift(1).fillna(0.0) * cost_bps / 10_000
    equity = cash * (1 + daily).cumprod()
    trades = int(((W - W.shift(1).fillna(0.0)).abs() > 0.02).sum().sum())
    return equity, W, trades


# ---------------------------------------------------------------- OANDA practice broker

class OandaPractice:
    """OANDA v20 REST API on the *practice* (demo) server only.

    The token is read from OANDA_TOKEN if set; in the cloud environment the
    network proxy injects the saved credential, so a placeholder is sent."""
    BASE = "https://api-fxpractice.oanda.com/v3"

    def __init__(self, account_id: str | None = None):
        import os
        import requests
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {os.environ.get('OANDA_TOKEN', 'proxy-injected')}",
                               "Content-Type": "application/json"})
        self.account = account_id or os.environ.get("OANDA_ACCOUNT_ID") or self._first_account()

    def _get(self, path, **params):
        r = self.s.get(self.BASE + path, params=params, timeout=20)
        r.raise_for_status()
        return r.json()

    def _first_account(self) -> str:
        return self._get("/accounts")["accounts"][0]["id"]

    def summary(self) -> dict:
        return self._get(f"/accounts/{self.account}/summary")["account"]

    def nav(self) -> float:
        return float(self.summary()["NAV"])

    def positions(self) -> dict[str, float]:
        out = {}
        for p in self._get(f"/accounts/{self.account}/openPositions")["positions"]:
            u = float(p["long"]["units"]) + float(p["short"]["units"])
            if u:
                out[p["instrument"]] = u
        return out

    def daily_closes(self, pairs, count: int = 300) -> pd.DataFrame:
        """Completed daily mid candles aligned to the 17:00 New York roll."""
        cols = {}
        for p in pairs:
            js = self._get(f"/instruments/{p}/candles", granularity="D", count=count, price="M",
                           dailyAlignment=17, alignmentTimezone="America/New_York")
            rows = [(c["time"], float(c["mid"]["c"])) for c in js["candles"] if c["complete"]]
            cols[p] = pd.Series({pd.Timestamp(t): v for t, v in rows})
        return pd.DataFrame(cols).sort_index().ffill().dropna()

    def market_order(self, pair: str, units: int) -> dict:
        body = {"order": {"type": "MARKET", "instrument": pair, "units": str(int(units)),
                          "timeInForce": "FOK", "positionFill": "DEFAULT"}}
        r = self.s.post(f"{self.BASE}/accounts/{self.account}/orders", json=body, timeout=20)
        r.raise_for_status()
        return r.json()



def usd_per_unit(pair: str, price: float) -> float:
    """USD value of one unit of the pair's base currency."""
    base, quote = pair.split("_")
    if quote == "USD":
        return price
    if base == "USD":
        return 1.0
    raise ValueError(f"{pair}: only USD pairs are supported")


def fx_run_once(cfg: dict, broker=None) -> dict:
    """One daily FX cycle: completed daily candles -> target weights -> orders."""
    import json
    from datetime import datetime, timezone
    from pathlib import Path
    fx = cfg.get("fx", {})
    pairs = fx.get("pairs", PAIRS)
    strat = fx.get("strategy", "fx_trend_daily")
    risk = FxRisk(**fx.get("risk", {}))
    br = broker or OandaPractice()
    closes = br.daily_closes(pairs)
    rets = closes.pct_change().fillna(0.0)
    sig = fx_signal(strat, closes).iloc[-1]
    tgt = fx_weights(sig, rets.iloc[-risk.cov_window:], risk)
    nav = br.nav()
    held = br.positions()
    last = closes.iloc[-1]
    cur_w = pd.Series({p: held.get(p, 0.0) * usd_per_unit(p, last[p]) / nav for p in pairs})
    new_w = apply_band(cur_w, tgt, risk.band)
    orders = []
    for p in pairs:
        units = int(round(new_w[p] * nav / usd_per_unit(p, last[p])))
        delta = units - int(held.get(p, 0))
        if delta and abs(delta) * usd_per_unit(p, last[p]) >= 1000:
            res = br.market_order(p, delta)
            fill = res.get("orderFillTransaction", {})
            orders.append({"pair": p, "units": delta, "price": fill.get("price"),
                           "status": "filled" if fill else res.get("orderCancelTransaction", {}).get("reason", "unknown")})
    rec = {"time": datetime.now(timezone.utc).isoformat(), "sleeve": "fx", "strategy": strat,
           "nav": nav, "signals": sig.round(3).to_dict(), "target_weights": tgt.round(3).to_dict(),
           "orders": orders}
    log = Path("data/fx_log.jsonl"); log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a") as fh:
        fh.write(json.dumps(rec) + "\n")
    return rec
