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
    """Most recent traded price (intraday 1m bars, falls back to daily close)."""
    try:
        df = fetch_bars(symbol, range_="1d", interval="1m", use_cache=False)
    except Exception:
        df = fetch_bars(symbol, range_="5d", interval="1d", use_cache=False)
    return float(df["close"].iloc[-1])
