"""Forex carry: interest-rate differentials and the strategies built on them.

Rates are OECD 3-month interbank rates from FRED (monthly, % per year). They
are lagged two months so a backtest only uses figures already published, then
forward-filled to daily. Holding a pair long earns (base rate - quote rate);
short pays it. A broker markup is charged on top either way.
"""
from __future__ import annotations

import io
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=IR3TIB01{cc}M156N"
CCY_TO_FRED = {"USD": "US", "EUR": "EZ", "GBP": "GB", "JPY": "JP", "AUD": "AU",
               "CAD": "CA", "CHF": "CH", "NZD": "NZ"}
CACHE = Path(__file__).resolve().parent.parent / "data" / "cache"
PUBLICATION_LAG_MONTHS = 2
SWAP_MARKUP = 0.005          # 0.5% per year charged on |notional| (broker spread on swaps)


def load_rates(ccys=tuple(CCY_TO_FRED), max_age_s: int = 24 * 3600) -> pd.DataFrame:
    """Monthly rates in % per year, columns = currencies, indexed by the date
    the figure is treated as known (month start + publication lag)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    cols = {}
    for c in ccys:
        f = CACHE / f"fred_rate_{c}.csv"
        if not f.exists() or time.time() - f.stat().st_mtime > max_age_s:
            r = requests.get(FRED.format(cc=CCY_TO_FRED[c]), timeout=30)
            r.raise_for_status()
            f.write_text(r.text)
        df = pd.read_csv(io.StringIO(f.read_text()))
        s = pd.to_numeric(df.iloc[:, 1], errors="coerce")
        s.index = pd.to_datetime(df.iloc[:, 0])
        cols[c] = s.dropna()
    rates = pd.DataFrame(cols).sort_index()
    rates.index = (rates.index + pd.DateOffset(months=PUBLICATION_LAG_MONTHS)).tz_localize("UTC")
    return rates.ffill()


def rate_diff(pairs, index: pd.DatetimeIndex, rates: pd.DataFrame | None = None) -> pd.DataFrame:
    """Daily (base - quote) rate differential in % per year for each pair."""
    rates = load_rates() if rates is None else rates
    idx = index.tz_convert("UTC") if index.tz is not None else index.tz_localize("UTC")
    daily = rates.reindex(rates.index.union(idx)).ffill().reindex(idx)
    out = {}
    for p in pairs:
        b, q = p.split("_")
        out[p] = (daily[b] - daily[q]).to_numpy()
    return pd.DataFrame(out, index=index)


def financing_returns(weights_held: pd.DataFrame, diff: pd.DataFrame, periods: int = 252) -> pd.Series:
    """Daily carry income on held positions, net of the broker markup."""
    d = diff.reindex(weights_held.index).fillna(0.0) / 100.0
    income = (weights_held * d).sum(axis=1) - weights_held.abs().sum(axis=1) * SWAP_MARKUP
    return income / periods


# ------------------------------------------------------------------ strategies

def carry_sign(closes, diff, threshold: float = 0.5):
    """Long the pair when its base currency yields at least 0.5% more than the
    quote currency, short when it yields 0.5% less, flat in between."""
    return pd.DataFrame(np.where(diff > threshold, 1.0, np.where(diff < -threshold, -1.0, 0.0)),
                        index=closes.index, columns=closes.columns)


def carry_rank(closes, diff, k: int = 2):
    """Classic G10 carry basket: rank currencies by their rate vs USD. Long the
    k highest yielders and short the k lowest (through their USD pairs)."""
    # rate of each non-USD currency minus USD, oriented so + means "buy that currency"
    ccy_adv = pd.DataFrame({p: (diff[p] if p.endswith("_USD") else -diff[p]) for p in closes})
    rank = ccy_adv.rank(axis=1, ascending=False)
    n = ccy_adv.notna().sum(axis=1)
    want = pd.DataFrame(np.where(rank <= k, 1.0, np.where(rank.gt(n - k, axis=0), -1.0, 0.0)),
                        index=closes.index, columns=closes.columns)
    sign = pd.Series({p: (1.0 if p.endswith("_USD") else -1.0) for p in closes})
    return want * sign                       # convert "buy currency" into pair direction


def carry_trend(closes, diff, lookback: int = 63, threshold: float = 0.5):
    """Carry with a trend filter: only hold the carry side while the pair's
    3-month trend agrees (cuts exposure in carry crashes like 2008)."""
    c = carry_sign(closes, diff, threshold)
    tr = np.sign(closes.pct_change(lookback)).fillna(0.0)
    return c.where(c == tr, 0.0)


VIX_OFF = 30.0


def load_vix() -> pd.Series:
    """Daily VIX close indexed by UTC date. Returns empty on failure."""
    from .data import fetch_bars
    try:
        v = fetch_bars("^VIX", range_="20y", interval="1d")["close"]
    except Exception:
        return pd.Series(dtype=float)
    idx = pd.to_datetime(v.index)
    v.index = (idx.tz_convert("UTC") if idx.tz is not None else idx.tz_localize("UTC")).normalize()
    return v


def carry_vix(closes, diff, threshold: float = 0.5, vix: pd.Series | None = None):
    """Carry, stepped aside while the VIX is above 30: carry trades unwind
    together in risk-off panics (2008, 2020). Uses the VIX close of the
    previous calendar day, so it is always known before the FX bar closes."""
    return vix_gate(carry_sign(closes, diff, threshold), vix)


def vix_gate(s: pd.DataFrame, vix: pd.Series | None = None) -> pd.DataFrame:
    """Zero the exposures on days after a VIX close above VIX_OFF."""
    closes = s
    vix = load_vix() if vix is None else vix
    if vix.empty:
        return s
    idx = closes.index.tz_convert("UTC") if closes.index.tz is not None else closes.index.tz_localize("UTC")
    known = idx.normalize() - pd.Timedelta(days=1)
    v = vix[~vix.index.duplicated(keep="last")]
    v = v.reindex(v.index.union(known)).ffill().reindex(known).to_numpy()
    on = np.where(np.isnan(v), 1.0, (v <= VIX_OFF).astype(float))
    return s.mul(pd.Series(on, index=closes.index), axis=0)


def dollar_carry_vix(closes, diff, threshold: float = 0.5, vix: pd.Series | None = None):
    """Dollar carry (Lustig, Roussanov and Verdelhan, 2014): long every major
    against USD when the average foreign 3-month rate beats the US rate by at
    least 0.5%/yr, short them all when it trails by 0.5%, flat in between.
    Same VIX>30 crash filter as fx_carry_vix."""
    sign = pd.Series({p: (1.0 if p.endswith("_USD") else -1.0) for p in closes})
    adv = diff.reindex(columns=closes.columns).mul(sign, axis=1)     # + = foreign currency yields more
    avg = adv.mean(axis=1)
    d = pd.Series(np.where(avg > threshold, 1.0, np.where(avg < -threshold, -1.0, 0.0)), index=closes.index)
    want = pd.DataFrame(np.outer(d, sign), index=closes.index, columns=closes.columns)
    return vix_gate(want, vix)


CARRY_STRATEGIES = {"fx_carry": carry_sign, "fx_carry_vix": carry_vix, "fx_dollar_carry_vix": dollar_carry_vix, "fx_carry_rank": carry_rank, "fx_carry_trend": carry_trend}
