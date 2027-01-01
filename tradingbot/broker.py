"""Paper brokers.

PaperBroker  - fully local simulated account persisted to JSON (default).
AlpacaPaperBroker - Alpaca's paper-trading API, used when ALPACA_API_KEY and
                    ALPACA_SECRET_KEY are set. Never points at a live endpoint.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import requests


@dataclass
class Fill:
    time: str
    symbol: str
    side: str
    qty: float
    price: float
    commission: float


@dataclass
class Account:
    cash: float
    positions: dict[str, float] = field(default_factory=dict)
    fills: list[dict] = field(default_factory=list)
    peak_equity: float = 0.0
    equity_history: list[dict] = field(default_factory=list)


class PaperBroker:
    def __init__(self, state_path: str | Path = "data/paper_account.json",
                 starting_cash: float = 100_000.0, slippage_bps: float = 5.0,
                 commission_per_share: float = 0.0, persist: bool = True):
        self.path = Path(state_path)
        self.slippage = slippage_bps / 10_000
        self.commission_per_share = commission_per_share
        self.persist = persist
        if persist and self.path.exists():
            self.acct = Account(**json.loads(self.path.read_text()))
        else:
            self.acct = Account(cash=starting_cash, peak_equity=starting_cash)

    # -- queries -----------------------------------------------------------
    def positions(self) -> dict[str, float]:
        return {s: q for s, q in self.acct.positions.items() if abs(q) > 1e-9}

    def equity(self, prices: dict[str, float]) -> float:
        return self.acct.cash + sum(q * prices[s] for s, q in self.positions().items())

    # -- orders ------------------------------------------------------------
    def submit(self, symbol: str, qty: float, price: float, when: str | None = None) -> Fill | None:
        """Market order filled immediately at price +/- slippage. qty>0 buys, qty<0 sells."""
        qty = float(int(qty))  # whole shares
        if qty == 0:
            return None
        held = self.acct.positions.get(symbol, 0.0)
        if qty < 0:
            qty = -min(-qty, held)  # long-only: never sell more than we hold
            if qty == 0:
                return None
        px = price * (1 + self.slippage if qty > 0 else 1 - self.slippage)
        comm = abs(qty) * self.commission_per_share
        if qty > 0 and qty * px + comm > self.acct.cash:
            qty = float(int((self.acct.cash - comm) / px))
            if qty <= 0:
                return None
            comm = qty * self.commission_per_share
        self.acct.cash -= qty * px + comm
        self.acct.positions[symbol] = held + qty
        fill = Fill(when or datetime.now(timezone.utc).isoformat(), symbol,
                    "buy" if qty > 0 else "sell", abs(qty), round(px, 4), comm)
        self.acct.fills.append(asdict(fill))
        return fill

    def mark(self, prices: dict[str, float], when: str | None = None) -> float:
        eq = self.equity(prices)
        self.acct.peak_equity = max(self.acct.peak_equity, eq)
        self.acct.equity_history.append(
            {"time": when or datetime.now(timezone.utc).isoformat(), "equity": round(eq, 2)})
        return eq

    def drawdown(self, prices: dict[str, float]) -> float:
        eq = self.equity(prices)
        return 0.0 if self.acct.peak_equity <= 0 else max(0.0, 1 - eq / self.acct.peak_equity)

    def save(self):
        if self.persist:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(asdict(self.acct), indent=2))


def rearmed_peak(equity: list[float], max_drawdown: float | None = None) -> float:
    """Running peak of an equity series. When the drawdown from the peak reaches
    max_drawdown (the breaker trips and the book goes flat), the peak resets to
    that day's equity, so trading resumes instead of staying flat until the old
    peak ages out of the window."""
    peak = 0.0
    for e in equity:
        peak = max(peak, e)
        if max_drawdown and peak > 0 and 1 - e / peak >= max_drawdown:
            peak = e
    return peak


def rebalance(broker, targets: dict[str, float], prices: dict[str, float],
              min_trade_value: float = 50.0, when: str | None = None,
              band: float = 0.0) -> list:
    """Move holdings toward target weights. Sells first to free cash.

    A symbol is only traded when its current weight differs from target by more
    than `band` (fraction of equity), or when the target is to exit completely.
    """
    eq = broker.equity(prices)
    held = broker.positions()
    orders = []
    for s in set(targets) | set(held):
        tgt = targets.get(s, 0.0)
        cur_qty = held.get(s, 0.0)
        cur_w = cur_qty * prices[s] / eq if eq > 0 else 0.0
        full_exit = tgt == 0.0 and cur_qty > 0
        if abs(tgt - cur_w) <= band and not full_exit:
            continue
        want = tgt * eq / prices[s]
        delta = (round(want, 6) if getattr(broker, "fractional", False) else int(want)) - cur_qty
        if full_exit:
            delta = -cur_qty
        if abs(delta) * prices[s] >= min_trade_value or full_exit:
            orders.append((s, delta))
    fills = []
    for s, d in sorted(orders, key=lambda o: o[1]):  # sells (negative) first
        f = broker.submit(s, d, prices[s], when)
        if f:
            fills.append(f)
    return fills


class AlpacaPaperBroker:
    """Thin adapter over Alpaca's paper endpoint with the same interface used by the runner.

    With `budget` set, the bot trades only that many dollars of the account
    (fractional shares, $1 minimum order). The rest is a fixed `reserve`
    that is never traded: book equity = account equity - reserve. Until the
    reserve is pinned in tradingbot.json, it is measured each run as account
    equity - budget, after closing any positions left over from a larger book."""
    BASE = "https://paper-api.alpaca.markets"
    MIN_ORDER = 1.0   # Alpaca's minimum notional for fractional orders

    def __init__(self, budget: float | None = None, reserve: float | None = None,
                 since: str | None = None):
        key, secret = os.environ.get("ALPACA_API_KEY"), os.environ.get("ALPACA_SECRET_KEY")
        if not key or not secret:
            raise SystemExit("set ALPACA_API_KEY and ALPACA_SECRET_KEY for --broker alpaca")
        self.s = requests.Session()
        self.s.headers.update({"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})
        self.acct = Account(cash=0.0)
        self.budget, self.reserve, self.since = budget, reserve, since
        self.fractional = budget is not None

    def _account_equity(self) -> float:
        return float(self._get("/v2/account")["equity"])

    def ensure_budget(self, wait_s: float = 60.0) -> dict:
        """Shrink the book to `budget` when no reserve is pinned yet: close every
        position that belongs to a larger book, wait for the fills, then set the
        reserve so book equity equals the budget. Returns what it did."""
        import time
        if self.budget is None or self.reserve is not None:
            return {}
        held = self._get("/v2/positions")
        gross = sum(abs(float(p["market_value"])) for p in held)
        closed = False
        if gross > 2 * self.budget:
            self.s.delete(self.BASE + "/v2/positions?cancel_orders=true", timeout=30).raise_for_status()
            closed = True
            t0 = time.time()
            while self._get("/v2/positions") and time.time() - t0 < wait_s:
                time.sleep(2)
            if self._get("/v2/positions"):   # closes still filling (slow near the open): finish next run
                return {"closed_large_book": True, "pending_close": True}
        self.reserve = self._account_equity() - self.budget
        return {"closed_large_book": closed, "reserve": round(self.reserve, 2)}

    def _get(self, path):
        r = self.s.get(self.BASE + path, timeout=20)
        r.raise_for_status()
        return r.json()

    def positions(self):
        return {p["symbol"]: float(p["qty"]) for p in self._get("/v2/positions")}

    def market_open(self) -> bool:
        return bool(self._get("/v2/clock")["is_open"])

    def cancel_open_orders(self):
        self.s.delete(self.BASE + "/v2/orders", timeout=20).raise_for_status()

    def equity(self, prices=None):
        return self._account_equity() - (self.reserve or 0.0)

    def peak_equity(self, max_drawdown: float | None = None) -> float:
        """Peak daily equity over the past year (Alpaca portfolio history), re-armed
        after each breaker trip exactly as the backtest does."""
        h = self._get("/v2/account/portfolio/history?period=1A&timeframe=1D")
        eq = h.get("equity") or []
        if self.budget is not None:     # only the days since the budgeted book started
            if self.reserve is None or not self.since:
                return 0.0
            start = datetime.fromisoformat(self.since).replace(tzinfo=timezone.utc).timestamp()
            eq = [v - self.reserve for v, t in zip(eq, h.get("timestamp") or []) if v and t >= start]
        return rearmed_peak([v for v in eq if v], max_drawdown)

    def drawdown(self, prices=None, max_drawdown: float | None = None):
        eq = self.equity()
        peak = max(self.peak_equity(max_drawdown), eq)
        return max(0.0, 1 - eq / peak) if peak else 0.0

    def recent_orders(self, n: int = 20):
        return self._get(f"/v2/orders?status=all&limit={n}&direction=desc")

    def submit(self, symbol, qty, price=None, when=None):
        if self.fractional:
            qty = round(float(qty), 6)
            if qty < 0:
                qty = -min(-qty, self.positions().get(symbol, 0.0))   # never sell more than held
            full_exit = qty < 0 and abs(qty) >= self.positions().get(symbol, 0.0)
            if qty == 0 or (price and abs(qty) * price < self.MIN_ORDER and not full_exit):
                return None
        else:
            qty = int(qty)
            if qty == 0:
                return None
        r = self.s.post(self.BASE + "/v2/orders", timeout=20, json={
            "symbol": symbol, "qty": str(abs(qty)), "side": "buy" if qty > 0 else "sell",
            "type": "market", "time_in_force": "day"})
        r.raise_for_status()
        o = r.json()
        return Fill(o["submitted_at"], symbol, o["side"], abs(qty), price or 0.0, 0.0)

    def mark(self, prices=None, when=None):
        return self.equity()

    def save(self):
        pass
