import numpy as np
import pandas as pd

from tradingbot.backtest import run_backtest
from tradingbot.broker import PaperBroker, rebalance
from tradingbot.indicators import rsi
from tradingbot.risk import RiskConfig, target_weights
from tradingbot.strategies import RsiMeanReversion, SmaCross, TrendEnsemble, TrendRsiCombo


def bars(prices):
    idx = pd.date_range("2020-01-01", periods=len(prices), freq="B", tz="UTC")
    p = pd.Series(prices, index=idx, dtype=float)
    return pd.DataFrame({"open": p, "high": p * 1.01, "low": p * 0.99, "close": p, "volume": 1e6})


def test_rsi_bounds():
    r = rsi(pd.Series(np.random.default_rng(0).normal(0, 1, 300).cumsum() + 100)).dropna()
    assert r.between(0, 100).all()


def test_sma_cross_has_no_lookahead():
    df = bars(np.linspace(100, 200, 300))
    full = SmaCross().signal(df)
    for t in (150, 220, 299):
        assert SmaCross().signal(df.iloc[: t + 1]).iloc[-1] == full.iloc[t]


def test_uptrend_goes_long():
    df = bars(np.linspace(100, 200, 300))
    assert SmaCross().signal(df).iloc[-1] == 1.0


def test_broker_long_only_and_cash():
    b = PaperBroker(persist=False, starting_cash=1000, slippage_bps=0)
    assert b.submit("X", 5, 100).qty == 5
    assert b.acct.cash == 500
    assert b.submit("X", 100, 100).qty == 5  # capped by cash
    assert b.submit("X", -50, 100).qty == 10  # cannot sell more than held
    assert b.positions() == {}
    assert b.acct.cash == 1000


def test_risk_caps_and_breaker():
    cfg = RiskConfig(max_position=0.3)
    w = target_weights({"A": 1, "B": 1}, {"A": 0.10, "B": 0.30}, cfg)
    assert w["A"] <= 0.3 and w["B"] < w["A"]
    assert target_weights({"A": 1}, {"A": 0.1}, cfg, drawdown=0.5) == {"A": 0.0}


def test_risk_hits_portfolio_vol_target():
    cfg = RiskConfig(max_position=1.0, max_gross=1.0, vol_target=0.10)
    cov = pd.DataFrame([[0.04, 0.0], [0.0, 0.04]], index=list("AB"), columns=list("AB"))
    w = target_weights({"A": 1, "B": 1}, {"A": 0.2, "B": 0.2}, cfg, cov=cov)
    pv = np.sqrt(np.array([w["A"], w["B"]]) @ cov.to_numpy() @ np.array([w["A"], w["B"]]))
    assert abs(pv - 0.10) < 1e-9


def test_rebalance_band_skips_small_drift():
    b = PaperBroker(persist=False, starting_cash=10_000, slippage_bps=0)
    rebalance(b, {"A": 0.5}, {"A": 100.0})
    assert rebalance(b, {"A": 0.52}, {"A": 100.0}, band=0.03) == []
    assert rebalance(b, {"A": 0.60}, {"A": 100.0}, band=0.03)


def test_rebalance_hits_targets():
    b = PaperBroker(persist=False, starting_cash=10_000, slippage_bps=0)
    rebalance(b, {"A": 0.5}, {"A": 100.0})
    assert b.positions() == {"A": 50}
    rebalance(b, {"A": 0.0}, {"A": 100.0})
    assert b.positions() == {}


def test_backtest_runs():
    rng = np.random.default_rng(1)
    data = {s: bars(100 * np.exp(np.cumsum(rng.normal(0.0004, 0.01, 600)))) for s in "AB"}
    for strat in (SmaCross(), RsiMeanReversion(), TrendRsiCombo(), TrendEnsemble()):
        res = run_backtest(data, strat)
        assert len(res.equity) == 600
        assert res.stats["max_drawdown"] <= 0


def test_runner_skips_when_market_closed(tmp_path, monkeypatch):
    from tradingbot import runner
    from tradingbot.strategies import SmaCross

    class Closed:
        def market_open(self): return False
        def equity(self, prices=None): return 1000.0
        def positions(self): return {}

    monkeypatch.setattr(runner, "LOG", tmp_path / "log.jsonl")
    rec = runner.run_once(["SPY"], SmaCross(), Closed())
    assert rec["skipped"] == "market closed"


def test_all_strategies_backtest_without_lookahead():
    from tradingbot.strategies import STRATEGIES, exposures_panel, get_strategy
    rng = np.random.default_rng(2)
    data = {s: bars(100 * np.exp(np.cumsum(rng.normal(0.0005, 0.012, 700)))) for s in "ABC"}
    for name in STRATEGIES:
        strat = get_strategy(name)
        full = exposures_panel(strat, data)
        cut = {s: df.iloc[:500] for s, df in data.items()}
        part = exposures_panel(strat, cut)
        assert (full.iloc[:500].round(9) == part.round(9)).all().all(), name
        assert run_backtest(data, strat).equity.notna().all()
