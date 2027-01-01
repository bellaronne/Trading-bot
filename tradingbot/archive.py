"""Daily archive of short-history gold bars (owner request 2026-12-17).

Yahoo keeps only about 30 days of 1-minute bars and 60 days of 15-minute bars. Each run
merges what Yahoo serves now into monthly gzip CSV files, so the history grows and the
sweep + FVG bot can be tested properly later. Only completed bars are kept (the forming
bar, stamped with seconds, is dropped); a later download of the same bar replaces the
earlier one.

    state/archive/<SYMBOL>_<interval>_<YYYY-MM>.csv.gz
"""
from __future__ import annotations

import time
from pathlib import Path

import pandas as pd
import requests

DIR = Path("state/archive")
_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
_HEADERS = {"User-Agent": "Mozilla/5.0 (paper-trading-bot)"}
SERIES = [("GC=F", "1m"), ("GC=F", "15m")]
MINUTES = {"1m": 1, "15m": 15}
COLS = ["open", "high", "low", "close", "volume"]


def _empty() -> pd.DataFrame:
    return pd.DataFrame(columns=COLS, index=pd.DatetimeIndex([], tz="UTC", name="time"), dtype=float)


def _get(symbol: str, **params) -> pd.DataFrame:
    for attempt in range(4):
        try:
            r = requests.get(_URL.format(symbol=symbol), headers=_HEADERS, params=params, timeout=30)
            r.raise_for_status()
            break
        except requests.RequestException:
            if attempt == 3:
                raise
            time.sleep(5 * 2 ** attempt)
    res = r.json()["chart"]["result"]
    if not res or not res[0].get("timestamp"):
        return _empty()
    q = res[0]["indicators"]["quote"][0]
    df = pd.DataFrame({k: q[k] for k in ("open", "high", "low", "close", "volume")},
                      index=pd.to_datetime(res[0]["timestamp"], unit="s", utc=True))
    df.index.name = "time"
    return df.dropna(subset=["close"])


def download(symbol: str, interval: str, now: float | None = None) -> pd.DataFrame:
    """Everything Yahoo serves: 1-minute in 6-day chunks over the last 29 days, 15-minute 60 days."""
    now = int(now or time.time())
    if interval == "1m":
        parts, end = [], now
        while end > now - 29 * 86400:
            start = max(end - 6 * 86400, now - 29 * 86400)
            parts.append(_get(symbol, period1=start, period2=end, interval="1m"))
            end = start
        # v0.47.1: on 2026-12-30 Yahoo served every 6-day chunk empty but still served the 7-day range
        parts = [p for p in parts + [_get(symbol, range="7d", interval="1m")] if len(p)]
        df = pd.concat(parts) if parts else _empty()
    else:
        df = _get(symbol, range="60d", interval=interval)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    done = df.index + pd.Timedelta(minutes=MINUTES[interval]) <= pd.Timestamp(now, unit="s", tz="UTC")
    return df[(df.index.second == 0) & done]


def _path(symbol: str, interval: str, month: str) -> Path:
    return DIR / f"{symbol}_{interval}_{month}.csv.gz"


def merge(symbol: str, interval: str, new: pd.DataFrame) -> dict:
    """Merge bars into the monthly files; returns bars added per month."""
    DIR.mkdir(parents=True, exist_ok=True)
    added = {}
    for month, part in new.groupby(new.index.strftime("%Y-%m")):
        p = _path(symbol, interval, month)
        old = pd.read_csv(p, index_col=0, parse_dates=True) if p.exists() else part.iloc[0:0]
        both = pd.concat([old, part])
        # v0.48.2: a saved bar is never replaced. Bars are saved only once closed, and Yahoo now and then serves a
        # different copy of old bars (2027-01-01 it rewrote 928 of December's 15-minute bars by 0.1-0.5).
        both = both[~both.index.duplicated(keep="first")].sort_index()
        n = len(both) - len(old)
        if n or not p.exists():
            both.to_csv(p, compression={"method": "gzip", "mtime": 0}, float_format="%.8g")
        added[month] = n
    return added


def load(symbol: str = "GC=F", interval: str = "1m") -> pd.DataFrame:
    files = sorted(DIR.glob(f"{symbol}_{interval}_*.csv.gz"))
    if not files:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    df = pd.concat(pd.read_csv(p, index_col=0, parse_dates=True) for p in files)
    return df[~df.index.duplicated(keep="last")].sort_index()


def run() -> dict:
    out = {}
    for symbol, interval in SERIES:
        new = download(symbol, interval)
        out[f"{symbol} {interval}"] = {"downloaded": len(new), "added": merge(symbol, interval, new),
                                       "archived": len(load(symbol, interval))}
    return out
