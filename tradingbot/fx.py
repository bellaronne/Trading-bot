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


def fx_signal(name: str, closes: pd.DataFrame, ohlc: dict | None = None) -> pd.DataFrame:
    """Exposures for a strategy name; "a+b" blends equally. OHLC strategies
    (fx_patterns) need the ohlc panel."""
    from .fx_carry import CARRY_STRATEGIES, rate_diff
    from .fx_cot import COT_STRATEGIES
    from .fx_patterns import PATTERN_STRATEGIES
    parts = name.split("+")
    sigs = []
    for p in parts:
        if p in CARRY_STRATEGIES:
            sigs.append(CARRY_STRATEGIES[p](closes, rate_diff(list(closes.columns), closes.index)))
        elif p in COT_STRATEGIES:
            sigs.append(COT_STRATEGIES[p](closes, rate_diff(list(closes.columns), closes.index)))
        elif p in PATTERN_STRATEGIES:
            if ohlc is None:
                raise ValueError(f"{p} needs OHLC candles")
            sigs.append(PATTERN_STRATEGIES[p](ohlc).reindex(closes.index).fillna(0.0))
        else:
            sigs.append(FX_STRATEGIES[p](closes))
    return sum(sigs) / len(sigs)


# ---------------------------------------------------------------- sizing

@dataclass
class FxRisk:
    vol_target: float = 0.15     # annualised portfolio vol target for the FX sleeve
    max_gross: float = 3.0       # total notional / sleeve equity
    max_pair: float = 1.0        # per-pair notional / sleeve equity
    cov_window: int = 60
    band: float = 0.25           # only re-size a pair when its weight moves this much (or flips side)


def fx_weights(sig_row: pd.Series, rets_window: pd.DataFrame, risk: FxRisk, periods: int = 252) -> pd.Series:
    vol = rets_window.std() * np.sqrt(periods)
    inv = (1 / vol).replace([np.inf, -np.inf], 0).fillna(0)
    w = sig_row * inv / max(inv.sum(), 1e-12)
    if (w.abs().sum()) == 0:
        return w * 0
    cov = rets_window.cov() * periods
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

def _one_per_day(s: pd.Series) -> pd.Series:
    """Yahoo stamps the live (partial) daily bar with the fetch time, so pairs
    fetched at different moments would otherwise get separate rows for one day."""
    return s.groupby(s.index.normalize()).last()


def load_closes(pairs=PAIRS, range_: str = "20y") -> pd.DataFrame:
    return pd.DataFrame({p: _one_per_day(fetch_bars(yahoo_symbol(p), range_=range_)["close"])
                         for p in pairs}).ffill().dropna()


def fx_backtest(closes: pd.DataFrame, strategy: str, risk: FxRisk | None = None,
                cost_bps: float = 1.5, cash: float = 100_000.0, ohlc: dict | None = None,
                periods: int = 252, financing: bool = True):
    """Positions set at close t earn the close-to-close return of t+1.
    Cost: cost_bps of notional traded (spread + slippage)."""
    risk = risk or FxRisk()
    rets = closes.pct_change().fillna(0.0)
    sig = fx_signal(strategy, closes, ohlc)
    W = pd.DataFrame(0.0, index=closes.index, columns=closes.columns)
    cur = pd.Series(0.0, index=closes.columns)
    for i in range(risk.cov_window, len(closes)):
        tgt = fx_weights(sig.iloc[i], rets.iloc[i - risk.cov_window + 1:i + 1], risk, periods)
        cur = apply_band(cur, tgt, risk.band)
        W.iloc[i] = cur
    held = W.shift(1).fillna(0.0)
    turnover = (W - W.shift(1).fillna(0.0)).abs().sum(axis=1)
    daily = (held * rets).sum(axis=1) - turnover.shift(1).fillna(0.0) * cost_bps / 10_000
    if financing:  # interest earned/paid on held positions (rollover), net of broker markup
        from .fx_carry import financing_returns, rate_diff
        daily = daily + financing_returns(held, rate_diff(list(closes.columns), closes.index), periods)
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



class SimFxBroker:
    """Self-hosted forex paper account (no broker account needed).

    Prices come from Yahoo Finance; market orders fill at the latest quote plus
    half the spread. Positions are in units of the pair's base currency and P&L
    is booked in USD. Overnight financing (swap) accrues daily from interbank
    rate differentials minus a broker markup. State persists to a JSON
    file that the scheduled run commits back to the repository."""

    def __init__(self, state_path: str = "state/fx_paper_account.json",
                 starting_cash: float = 100_000.0, spread_bps: float = 1.5):
        import json
        from pathlib import Path
        self.path = Path(state_path)
        self.half_spread = spread_bps / 2 / 10_000
        if self.path.exists():
            self.st = json.loads(self.path.read_text())
        else:
            self.st = {"cash": starting_cash, "start": starting_cash, "positions": {},
                       "fills": [], "nav_history": []}
        self._px: dict[str, float] = {}

    def reset(self, cash: float) -> dict:
        """Close every position at the latest quote (half spread paid, as for any
        order), archive the old account next to the state file, and start a new
        account with `cash`. Used to change the size of the sleeve."""
        import json
        from datetime import datetime, timezone
        for p, u in list(self.positions().items()):
            self.market_order(p, -u)
        old_nav = round(self.nav(), 2)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
        archive = self.path.with_name(f"{self.path.stem}_{int(self.st['start'])}_{stamp}.json")
        archive.write_text(json.dumps(self.st, indent=2))
        self.st = {"cash": float(cash), "start": float(cash), "positions": {}, "fills": [], "nav_history": [],
                   "previous": {"archive": archive.name, "start": self.st["start"], "final_nav": old_nav}}
        self.save()
        return {"archived": archive.name, "old_nav": old_nav, "new_cash": float(cash)}

    # prices
    def price(self, pair: str) -> float:
        if pair not in self._px:
            from .data import latest_price
            self._px[pair] = latest_price(yahoo_symbol(pair))
        return self._px[pair]

    def daily_closes(self, pairs, count: int = 300) -> pd.DataFrame:
        """Daily closes at the 17:00 New York roll, rebuilt from clean hourly
        data (Yahoo's own daily FX candles are start-of-day snapshots), plus
        the live price as the close of the day still forming."""
        from .fx_patterns import load_ohlc_hourly
        df = load_ohlc_hourly(pairs, "1d")["close"].iloc[-(count - 1):]
        now = pd.Timestamp.now(tz="UTC")
        live = pd.DataFrame({p: [self.price(p)] for p in pairs}, index=[now])
        return pd.concat([df, live])

    # account
    def _unreal_usd(self, pair: str, pos: dict) -> float:
        px = self.price(pair)
        pl_quote = pos["units"] * (px - pos["avg"])
        return pl_quote if pair.endswith("_USD") else pl_quote / px

    def nav(self) -> float:
        return self.st["cash"] + sum(self._unreal_usd(p, pos) for p, pos in self.st["positions"].items())

    def positions(self) -> dict[str, float]:
        return {p: pos["units"] for p, pos in self.st["positions"].items() if pos["units"]}

    def market_order(self, pair: str, units: int) -> dict:
        from datetime import datetime, timezone
        mid = self.price(pair)
        px = mid * (1 + self.half_spread if units > 0 else 1 - self.half_spread)
        pos = self.st["positions"].get(pair, {"units": 0, "avg": 0.0})
        u0, u1 = pos["units"], pos["units"] + units
        to_usd = (lambda q: q) if pair.endswith("_USD") else (lambda q: q / px)
        if u0 == 0 or (u0 > 0) == (units > 0):           # open or add: new average price
            pos["avg"] = (u0 * pos["avg"] + units * px) / u1 if u1 else 0.0
        else:                                             # reduce, close or flip: realise P&L
            closed = min(abs(units), abs(u0)) * (1 if u0 > 0 else -1)
            self.st["cash"] += to_usd(closed * (px - pos["avg"]))
            if abs(units) > abs(u0):
                pos["avg"] = px                           # flipped: remainder opens at fill
        pos["units"] = u1
        if u1 == 0:
            self.st["positions"].pop(pair, None)
        else:
            self.st["positions"][pair] = pos
        fill = {"time": datetime.now(timezone.utc).isoformat(), "pair": pair, "units": units,
                "price": round(px, 6)}
        self.st["fills"].append(fill)
        return {"orderFillTransaction": {"price": fill["price"]}}

    def accrue_financing(self, now=None) -> float:
        """Book swap income/cost on open positions since the last accrual."""
        from .fx_carry import SWAP_MARKUP, load_rates
        now = now or pd.Timestamp.now(tz="UTC")
        last = self.st.get("last_accrual")
        self.st["last_accrual"] = now.isoformat()
        if not last or not self.st["positions"]:
            return 0.0
        years = max((now - pd.Timestamp(last)).total_seconds(), 0) / (365 * 86400)
        rates = load_rates().iloc[-1]
        total = 0.0
        for pair, pos in self.st["positions"].items():
            b, q = pair.split("_")
            notional = pos["units"] * usd_per_unit(pair, self.price(pair))
            total += (notional * (rates[b] - rates[q]) / 100 - abs(notional) * SWAP_MARKUP) * years
        self.st["cash"] += total
        self.st["financing_total"] = round(self.st.get("financing_total", 0.0) + total, 2)
        return total

    def save(self):
        import json
        from datetime import datetime, timezone
        self.st["nav_history"].append({"time": datetime.now(timezone.utc).isoformat(),
                                       "nav": round(self.nav(), 2)})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.st, indent=1))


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
    br = broker or SimFxBroker()
    financing = br.accrue_financing() if hasattr(br, "accrue_financing") else 0.0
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
        if delta and abs(delta) * usd_per_unit(p, last[p]) >= max(1.0, 0.01 * nav):   # $1000 on $100k
            res = br.market_order(p, delta)
            fill = res.get("orderFillTransaction", {})
            orders.append({"pair": p, "units": delta, "price": fill.get("price"),
                           "status": "filled" if fill else res.get("orderCancelTransaction", {}).get("reason", "unknown")})
    if hasattr(br, "save"):
        br.save()
    rec = {"time": datetime.now(timezone.utc).isoformat(), "sleeve": "fx", "strategy": strat,
           "nav": round(br.nav(), 2), "financing": round(financing, 2), "positions": br.positions(), "signals": sig.round(3).to_dict(), "target_weights": tgt.round(3).to_dict(),
           "orders": orders}
    log = Path("data/fx_log.jsonl"); log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a") as fh:
        fh.write(json.dumps(rec) + "\n")
    return rec
