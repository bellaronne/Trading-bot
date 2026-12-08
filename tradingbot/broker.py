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


def rebalance(broker, targets: dict[str, float], prices: dict[str, float],
              min_trade_value: float = 50.0, when: str | None = None) -> list:
    """Move holdings toward target weights. Sells first to free cash."""
    eq = broker.equity(prices)
    held = broker.positions()
    orders = []
    for s in set(targets) | set(held):
        want = int(targets.get(s, 0.0) * eq / prices[s])
        delta = want - held.get(s, 0.0)
        if abs(delta) * prices[s] >= min_trade_value or (want == 0 and held.get(s)):
            orders.append((s, delta))
    fills = []
    for s, d in sorted(orders, key=lambda o: o[1]):  # sells (negative) first
        f = broker.submit(s, d, prices[s], when)
        if f:
            fills.append(f)
    return fills


class AlpacaPaperBroker:
    """Thin adapter over Alpaca's paper endpoint with the same interface used by the runner."""
    BASE = "https://paper-api.alpaca.markets"

    def __init__(self):
        key, secret = os.environ.get("ALPACA_API_KEY"), os.environ.get("ALPACA_SECRET_KEY")
        if not key or not secret:
            raise SystemExit("set ALPACA_API_KEY and ALPACA_SECRET_KEY for --broker alpaca")
        self.s = requests.Session()
        self.s.headers.update({"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})
        self.acct = Account(cash=0.0)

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
        return float(self._get("/v2/account")["equity"])

    def drawdown(self, prices=None):
        a = self._get("/v2/account")
        last = float(a.get("last_equity") or a["equity"])
        return max(0.0, 1 - float(a["equity"]) / last) if last else 0.0

    def submit(self, symbol, qty, price=None, when=None):
        qty = int(qty)
        if qty == 0:
            return None
        r = self.s.post(self.BASE + "/v2/orders", timeout=20, json={
            "symbol": symbol, "qty": abs(qty), "side": "buy" if qty > 0 else "sell",
            "type": "market", "time_in_force": "day"})
        r.raise_for_status()
        o = r.json()
        return Fill(o["submitted_at"], symbol, o["side"], abs(qty), price or 0.0, 0.0)

    def mark(self, prices=None, when=None):
        return self.equity()

    def save(self):
        pass
