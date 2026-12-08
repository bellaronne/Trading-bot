"""CFTC Commitments of Traders (COT) positioning for the forex sleeve.

Large speculators' (non-commercial) net position in each CME currency future,
as a share of open interest. Positions are as of Tuesday and published Friday
15:30 ET, so each report is treated as known from the following Saturday.
Futures are quoted against USD, so + means speculators are long the currency.
"""
from __future__ import annotations

import io
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

URL = "https://publicreporting.cftc.gov/resource/6dca-aqww.json"
CODES = {"EUR": "099741", "GBP": "096742", "JPY": "097741", "AUD": "232741",
         "CAD": "090741", "CHF": "092741", "NZD": "112741"}
CACHE = Path(__file__).resolve().parent.parent / "data" / "cache" / "cftc_cot.json"
KNOWN_AFTER_DAYS = 4          # Tuesday positions -> usable from Saturday
INDEX_WEEKS = 156             # 3-year COT index window


def load_cot(max_age_s: int = 24 * 3600) -> pd.DataFrame:
    """Weekly net speculative positioning (% of open interest) per currency,
    indexed by the date it became public."""
    if not CACHE.exists() or time.time() - CACHE.stat().st_mtime > max_age_s:
        codes = ",".join(f"'{c}'" for c in CODES.values())
        r = requests.get(URL, timeout=60, params={
            "$select": "report_date_as_yyyy_mm_dd,cftc_contract_market_code,"
                       "noncomm_positions_long_all,noncomm_positions_short_all,open_interest_all",
            "$where": f"cftc_contract_market_code in({codes}) AND report_date_as_yyyy_mm_dd >= '2000-01-01'",
            "$limit": 50000})
        r.raise_for_status()
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(r.text)
    df = pd.DataFrame(json.loads(CACHE.read_text()))
    df["date"] = pd.to_datetime(df["report_date_as_yyyy_mm_dd"]).dt.tz_localize("UTC")
    for c in ("noncomm_positions_long_all", "noncomm_positions_short_all", "open_interest_all"):
        df[c] = pd.to_numeric(df[c])
    df["net"] = (df["noncomm_positions_long_all"] - df["noncomm_positions_short_all"]) / df["open_interest_all"]
    inv = {v: k for k, v in CODES.items()}
    df["ccy"] = df["cftc_contract_market_code"].map(inv)
    out = df.pivot_table(index="date", columns="ccy", values="net", aggfunc="last").sort_index()
    out.index = out.index + pd.Timedelta(days=KNOWN_AFTER_DAYS)
    return out


def cot_index(net: pd.DataFrame, weeks: int = INDEX_WEEKS) -> pd.DataFrame:
    """0 = most short in the window, 1 = most long (uses past reports only)."""
    lo = net.rolling(weeks, min_periods=52).min()
    hi = net.rolling(weeks, min_periods=52).max()
    return (net - lo) / (hi - lo).replace(0, np.nan)


def to_pairs(ccy_frame: pd.DataFrame, closes: pd.DataFrame) -> pd.DataFrame:
    """Align a per-currency weekly frame to daily pair columns, oriented so +
    means the pair goes up when the currency is bought."""
    idx = closes.index.tz_convert("UTC") if closes.index.tz is not None else closes.index.tz_localize("UTC")
    daily = ccy_frame.reindex(ccy_frame.index.union(idx)).ffill().reindex(idx)
    out = {}
    for p in closes.columns:
        b, q = p.split("_")
        out[p] = daily[b].to_numpy() if q == "USD" else -daily[q].to_numpy()
    return pd.DataFrame(out, index=closes.index)


def crowded(closes: pd.DataFrame, cot: pd.DataFrame | None = None, extreme: float = 0.9) -> pd.DataFrame:
    """+1 where speculators are crowded long the pair's direction, -1 crowded short."""
    ci = cot_index(load_cot() if cot is None else cot)
    hi = to_pairs((ci > extreme).astype(float) - (ci < 1 - extreme).astype(float), closes)
    return hi.fillna(0.0)


# ------------------------------------------------------------------ strategies

def cot_contrarian(closes, diff=None):
    """Fade crowded speculative positioning (Shapiro-style)."""
    return -crowded(closes)


def cot_follow(closes, diff=None, weeks: int = 13):
    """Follow the 13-week change in speculative positioning (specs trend-follow)."""
    net = load_cot()
    return np.sign(to_pairs(net - net.shift(weeks), closes)).fillna(0.0)


def carry_vix_uncrowded(closes, diff):
    """fx_carry_vix, but skip a carry position when speculators are already
    crowded on that side: crowded carry trades are the ones that crash."""
    from .fx_carry import carry_vix
    c = carry_vix(closes, diff)
    return c.where(~((c > 0) & (crowded(closes) > 0) | (c < 0) & (crowded(closes) < 0)), 0.0)


COT_STRATEGIES = {"fx_cot_contrarian": cot_contrarian, "fx_cot_follow": cot_follow,
                  "fx_carry_vix_uncrowded": carry_vix_uncrowded}
