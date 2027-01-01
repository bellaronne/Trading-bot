"""Market data from the public Yahoo Finance chart endpoint, cached to CSV."""
from __future__ import annotations

import time
from pathlib import Path

import pandas as pd
import requests

CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / "cache"
_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
_HEADERS = {"User-Agent": "Mozilla/5.0 (paper-trading-bot)"}


def fetch_bars(symbol: str, range_: str = "5y", interval: str = "1d",
               use_cache: bool = True, max_age_s: int = 6 * 3600) -> pd.DataFrame:
    """Return OHLCV bars indexed by UTC timestamp (columns: open high low close volume)."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache = CACHE_DIR / f"{symbol.replace('/', '_')}_{range_}_{interval}.csv"
    if use_cache and cache.exists() and time.time() - cache.stat().st_mtime < max_age_s:
        return pd.read_csv(cache, index_col=0, parse_dates=True)

    for attempt in range(4):                    # Yahoo hiccups should not skip a day's trade
        try:
            resp = requests.get(_URL.format(symbol=symbol), headers=_HEADERS, timeout=20,
                                params={"range": range_, "interval": interval,
                                        "includeAdjustedClose": "true"})
            resp.raise_for_status()
            break
        except requests.RequestException:
            if attempt == 3:
                raise
            time.sleep(5 * 2 ** attempt)
    result = resp.json()["chart"]["result"]
    if not result:
        raise ValueError(f"no data for {symbol}")
    r = result[0]
    q = r["indicators"]["quote"][0]
    if not r.get("timestamp") or any(k not in q for k in ("open", "high", "low", "close", "volume")):
        raise ValueError(f"no bars for {symbol} ({range_}, {interval})")    # Yahoo can serve a range empty
    df = pd.DataFrame(
        {k: q[k] for k in ("open", "high", "low", "close", "volume")},
        index=pd.to_datetime(r["timestamp"], unit="s", utc=True),
    )
    adj = r["indicators"].get("adjclose")
    if adj and interval in ("1d", "1wk", "1mo"):
        # Back-adjust OHLC for splits/dividends so returns are continuous.
        factor = pd.Series(adj[0]["adjclose"], index=df.index) / df["close"]
        for c in ("open", "high", "low", "close"):
            df[c] = df[c] * factor
    df = df.dropna(subset=["close"])
    df.index.name = "time"
    df.to_csv(cache)
    return df


def fetch_many(symbols: list[str], **kw) -> dict[str, pd.DataFrame]:
    return {s: fetch_bars(s, **kw) for s in symbols}


def latest_price(symbol: str) -> float:
    """Most recent traded price: intraday 1m bars, then the daily close, then longer ranges.
    On 2026-12-30 Yahoo served GC=F's 1-day and 5-day ranges empty while the 7-day range had bars."""
    err = None
    for range_, interval in (("1d", "1m"), ("5d", "1d"), ("7d", "1m"), ("1mo", "1d")):
        try:
            df = fetch_bars(symbol, range_=range_, interval=interval, use_cache=False)
            if len(df):
                return float(df["close"].iloc[-1])
        except Exception as e:                  # one empty range should not stop a report
            err = e
    raise ValueError(f"no price for {symbol}: {err}")
