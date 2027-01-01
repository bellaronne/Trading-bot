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


def test_fx_cycle_with_fake_broker(tmp_path, monkeypatch):
    from tradingbot import fx
    rng = np.random.default_rng(3)
    idx = pd.date_range("2024-01-01", periods=200, freq="B", tz="UTC")
    closes = pd.DataFrame({"EUR_USD": 1.1 * np.exp(np.cumsum(rng.normal(0.001, 0.005, 200))),
                           "USD_JPY": 150 * np.exp(np.cumsum(rng.normal(-0.001, 0.005, 200)))}, index=idx)

    class Fake:
        def __init__(self): self.pos, self.orders = {}, []
        def daily_closes(self, pairs, count=300): return closes[pairs]
        def nav(self): return 100_000.0
        def positions(self): return dict(self.pos)
        def market_order(self, pair, units):
            self.pos[pair] = self.pos.get(pair, 0) + units; self.orders.append((pair, units))
            return {"orderFillTransaction": {"price": "1"}}

    monkeypatch.chdir(tmp_path)
    br = Fake()
    cfg = {"fx": {"strategy": "fx_trend_daily", "pairs": ["EUR_USD", "USD_JPY"],
                  "risk": {"vol_target": 0.15, "max_gross": 3.0, "max_pair": 1.0, "band": 0.25}}}
    rec = fx.fx_run_once(cfg, br)
    assert br.pos["EUR_USD"] > 0 and br.pos["USD_JPY"] < 0  # trend up -> long, trend down -> short
    notional = br.pos["EUR_USD"] * closes["EUR_USD"].iloc[-1] + abs(br.pos["USD_JPY"])
    assert notional <= 3.0 * 100_000 + 1
    n = len(br.orders)
    fx.fx_run_once(cfg, br)  # same data again: inside the band, no new orders
    assert len(br.orders) == n


def test_sim_fx_broker_accounting(tmp_path):
    from tradingbot.fx import SimFxBroker
    b = SimFxBroker(str(tmp_path / "fx.json"), spread_bps=0)
    b._px = {"EUR_USD": 1.10, "USD_JPY": 150.0}
    b.market_order("EUR_USD", 10_000)       # long 10k EUR at 1.10
    b.market_order("USD_JPY", -10_000)      # short 10k USD at 150
    b._px = {"EUR_USD": 1.12, "USD_JPY": 147.0}
    assert abs(b.nav() - (100_000 + 200 + 10_000 * 3 / 147)) < 1e-6
    b.market_order("EUR_USD", -15_000)      # close long (+200 realised) and flip short 5k at 1.12
    assert abs(b.st["cash"] - 100_200) < 1e-6
    assert b.positions()["EUR_USD"] == -5_000 and b.st["positions"]["EUR_USD"]["avg"] == 1.12
    b.save()
    assert SimFxBroker(str(tmp_path / "fx.json")).positions() == b.positions()


def _ohlc_panel(n=400, seed=5):
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2024-01-01", periods=n, freq="D", tz="UTC")
    c = pd.DataFrame({p: 1.1 * np.exp(np.cumsum(rng.normal(0, 0.006, n))) for p in ("EUR_USD", "GBP_USD")}, index=idx)
    o = c.shift().fillna(c.iloc[0])
    wig = pd.DataFrame(np.abs(rng.normal(0, 0.003, c.shape)), index=idx, columns=c.columns)
    return {"open": o, "close": c, "high": np.maximum(o, c) * (1 + wig), "low": np.minimum(o, c) * (1 - wig)}


def test_pattern_strategies_have_no_lookahead():
    from tradingbot.fx_patterns import PATTERN_STRATEGIES
    px = _ohlc_panel()
    cut = {k: v.iloc[:300] for k, v in px.items()}
    for name, fn in PATTERN_STRATEGIES.items():
        full, part = fn(px), fn(cut)
        assert (full.iloc[:300].round(9) == part.round(9)).all().all(), name
        assert set(np.unique(full.to_numpy())) <= {-1.0, 0.0, 1.0}, name


def test_fvg_detects_bullish_gap_and_trades_it():
    from tradingbot.fx_patterns import fvg
    idx = pd.date_range("2024-01-01", periods=40, freq="D", tz="UTC")
    c = np.r_[np.full(20, 1.00), [1.00, 1.03, 1.06], np.full(17, 1.06)]
    o = np.r_[c[0], c[:-1]]
    h = np.maximum(o, c) + 0.002
    l = np.minimum(o, c) - 0.002
    # candle 22's low (1.058) is above candle 20's high (1.002): bullish gap
    px = {k: pd.DataFrame({"EUR_USD": v}, index=idx) for k, v in
          (("open", o), ("high", h), ("low", l), ("close", c))}
    mom = fvg(px, "momentum")["EUR_USD"]
    assert mom.iloc[22] == 1.0 and mom.iloc[:22].eq(0).all()
    fade = fvg(px, "fade")["EUR_USD"]
    assert fade.iloc[22] == -1.0


def _fake_rates():
    idx = pd.to_datetime(["2023-01-01", "2024-01-01"]).tz_localize("UTC")
    return pd.DataFrame({"USD": [4.0, 5.0], "EUR": [2.0, 3.0], "JPY": [0.0, 0.1],
                         "AUD": [3.0, 4.5]}, index=idx)


def test_carry_signals_follow_rate_differentials():
    from tradingbot.fx_carry import carry_rank, carry_sign, rate_diff
    idx = pd.date_range("2024-02-01", periods=30, freq="D", tz="UTC")
    pairs = ["EUR_USD", "USD_JPY", "AUD_USD"]
    closes = pd.DataFrame(1.0, index=idx, columns=pairs)
    d = rate_diff(pairs, idx, _fake_rates())
    assert d.iloc[-1].round(6).to_dict() == {"EUR_USD": -2.0, "USD_JPY": 4.9, "AUD_USD": -0.5}
    s = carry_sign(closes, d).iloc[-1]
    assert (s["EUR_USD"], s["USD_JPY"], s["AUD_USD"]) == (-1.0, 1.0, 0.0)
    r = carry_rank(closes, d, k=1).iloc[-1]   # AUD yields most, JPY least
    assert (r["AUD_USD"], r["USD_JPY"], r["EUR_USD"]) == (1.0, 1.0, 0.0)


def test_sim_fx_broker_accrues_financing(tmp_path, monkeypatch):
    from tradingbot import fx_carry
    from tradingbot.fx import SimFxBroker
    monkeypatch.setattr(fx_carry, "load_rates", _fake_rates)
    b = SimFxBroker(str(tmp_path / "fx.json"), spread_bps=0)
    b._px = {"USD_JPY": 150.0}
    t0 = pd.Timestamp("2024-03-01", tz="UTC")
    assert b.accrue_financing(t0) == 0.0          # first call only sets the clock
    b.market_order("USD_JPY", 100_000)            # long USD vs JPY: earn 4.9% - 0.5% markup
    got = b.accrue_financing(t0 + pd.Timedelta(days=365))
    assert abs(got - 100_000 * (0.049 - fx_carry.SWAP_MARKUP)) < 1e-6
    assert abs(b.st["cash"] - 100_000 - got) < 1e-6


def test_deflated_sharpe_penalises_many_trials():
    from tradingbot.validation import deflated_sharpe, psr
    rng = np.random.default_rng(1)
    good = pd.Series(rng.normal(0.001, 0.01, 2000))          # true Sharpe ~1.6/yr
    noise = {f"n{i}": pd.Series(rng.normal(0, 0.01, 2000)) for i in range(50)}
    assert psr(good) > 0.95
    few = deflated_sharpe(good, {"good": good, **dict(list(noise.items())[:2])})
    many = deflated_sharpe(good, {"good": good, **noise})
    assert many["dsr"] < few["dsr"] and many["n_trials"] == 51


def test_carry_vix_steps_aside_in_panics_using_prior_day():
    from tradingbot.fx_carry import carry_sign, carry_vix
    idx = pd.date_range("2024-03-01 21:00", periods=6, freq="D", tz="UTC")
    closes = pd.DataFrame(1.0, index=idx, columns=["USD_JPY"])
    diff = pd.DataFrame(4.0, index=idx, columns=["USD_JPY"])
    vix = pd.Series([15, 15, 45, 15, 15, 15.0], index=idx.normalize())
    got = carry_vix(closes, diff, vix=vix)["USD_JPY"].tolist()
    assert got == [1.0, 1.0, 1.0, 0.0, 1.0, 1.0]      # VIX spike on day 3 acts on day 4
    assert carry_vix(closes, diff, vix=pd.Series(dtype=float)).equals(carry_sign(closes, diff))


def test_breaker_rearms_like_backtest():
    from tradingbot.broker import rearmed_peak
    eq = [100, 120, 80, 80, 81, 82]          # -33% from 120: breaker trips at 80
    assert rearmed_peak(eq) == 120            # without re-arm: stuck vs 120 for a year
    assert rearmed_peak(eq, 0.30) == 82       # re-armed at 80, new peak 82
    assert rearmed_peak([100, 110, 95], 0.30) == 110


def test_live_signals_skip_the_forming_daily_bar():
    from tradingbot.runner import completed_bars
    idx = pd.to_datetime(["2026-12-04 14:30", "2026-12-07 14:30", "2026-12-08 14:30"]).tz_localize("UTC")
    df = pd.DataFrame({"close": [1.0, 2.0, 3.0]}, index=idx)
    now = pd.Timestamp("2026-12-08 11:00", tz="America/New_York")
    assert list(completed_bars(df, now)["close"]) == [1.0, 2.0]
    after = pd.Timestamp("2026-12-09 09:35", tz="America/New_York")
    assert list(completed_bars(df, after)["close"]) == [1.0, 2.0, 3.0]


def test_cot_crowding_maps_currencies_to_pair_direction():
    from tradingbot.fx_cot import crowded
    wk = pd.date_range("2020-01-04", periods=120, freq="7D", tz="UTC")
    rng = np.random.default_rng(0)
    cot = pd.DataFrame({"EUR": rng.normal(0, 0.1, 120), "JPY": rng.normal(0, 0.1, 120)}, index=wk)
    cot.iloc[-1] = [0.9, 0.9]                  # record speculative longs in EUR and JPY
    idx = pd.date_range(wk[-1], periods=3, freq="D", tz="UTC")
    closes = pd.DataFrame(1.0, index=idx, columns=["EUR_USD", "USD_JPY"])
    c = crowded(closes, cot).iloc[-1]
    assert c["EUR_USD"] == 1.0 and c["USD_JPY"] == -1.0   # long JPY = short USD_JPY


def test_overnight_sleeve_buys_last_run_and_sells_first_run():
    from tradingbot.runner import combine_targets, overnight_weights
    cfg = {"symbols": ["QQQ", "SMH"], "weight": 0.2, "buy_hour": 15}
    late = pd.Timestamp("2026-12-08 15:35", tz="America/New_York")
    early = pd.Timestamp("2026-12-09 09:35", tz="America/New_York")
    assert overnight_weights(cfg, late) == {"QQQ": 0.1, "SMH": 0.1}
    assert overnight_weights(cfg, early) == {"QQQ": 0.0, "SMH": 0.0}
    core = {"SPY": 0.5, "QQQ": 0.5}
    t = combine_targets(core, overnight_weights(cfg, late), 0.2)
    assert abs(t["QQQ"] - 0.5) < 1e-9 and abs(t["SPY"] - 0.4) < 1e-9 and abs(t["SMH"] - 0.1) < 1e-9
    assert abs(sum(t.values()) - 1.0) < 1e-9          # never levered
    t2 = combine_targets(core, overnight_weights(cfg, early), 0.2)
    assert t2["SMH"] == 0.0 and abs(t2["QQQ"] - 0.4) < 1e-9
    assert combine_targets(core, {}, 0.0) == core


def test_load_closes_one_row_per_day(monkeypatch):
    import pandas as pd
    from tradingbot import fx
    idx = {"EUR_USD": ["2026-12-10", "2026-12-11", "2026-12-12 05:20:20"],
           "GBP_USD": ["2026-12-10", "2026-12-11", "2026-12-12 05:49:42"]}

    def fake(sym, range_="20y"):
        p = "EUR_USD" if sym.startswith("EUR") else "GBP_USD"
        return pd.DataFrame({"close": [1.0, 1.1, 1.2]}, index=pd.to_datetime(idx[p], utc=True, format="mixed"))
    monkeypatch.setattr(fx, "fetch_bars", fake)
    c = fx.load_closes(["EUR_USD", "GBP_USD"])
    assert len(c) == 3 and not c.index.duplicated().any()


def test_dollar_carry_vix_all_one_side():
    import pandas as pd
    from tradingbot.fx_carry import dollar_carry_vix
    idx = pd.date_range("2024-01-01", periods=3, tz="UTC")
    closes = pd.DataFrame(1.0, index=idx, columns=["EUR_USD", "USD_JPY"])
    # foreign yields: EUR +2 vs USD, JPY -4 vs USD (USD_JPY diff = +4) -> avg foreign -1 -> long USD
    diff = pd.DataFrame({"EUR_USD": [2.0] * 3, "USD_JPY": [4.0] * 3}, index=idx)
    vix = pd.Series([20.0, 40.0, 20.0], index=idx - pd.Timedelta(days=1))
    w = dollar_carry_vix(closes, diff, vix=vix)
    assert list(w.iloc[0]) == [-1.0, 1.0] and list(w.iloc[1]) == [0.0, 0.0]


class _FakeResp:
    def __init__(self, data=None):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


class _FakeAlpaca:
    """Stands in for requests.Session against Alpaca's paper API."""
    def __init__(self, equity, positions):
        self.equity, self.pos, self.orders, self.headers = equity, positions, [], {}

    def get(self, url, timeout=None):
        if url.endswith("/v2/account"):
            return _FakeResp({"equity": str(self.equity), "cash": "0"})
        if url.endswith("/v2/positions"):
            return _FakeResp([{"symbol": s, "qty": str(q), "market_value": str(q * 100)} for s, q in self.pos.items()])
        raise AssertionError(url)

    def delete(self, url, timeout=None):
        if "/v2/positions" in url:
            self.pos = {}
        return _FakeResp()

    def post(self, url, timeout=None, json=None):
        self.orders.append(json)
        return _FakeResp({"submitted_at": "t", "side": json["side"]})


def _budget_broker(monkeypatch, equity, positions, **kw):
    from tradingbot.broker import AlpacaPaperBroker
    monkeypatch.setenv("ALPACA_API_KEY", "x")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "y")
    b = AlpacaPaperBroker(**kw)
    b.s = _FakeAlpaca(equity, positions)
    return b


def test_budget_closes_large_book_then_trades_100(monkeypatch):
    b = _budget_broker(monkeypatch, 101_000.0, {"TLT": 500.0}, budget=100.0)
    info = b.ensure_budget(wait_s=0)
    assert info == {"closed_large_book": True, "reserve": 100_900.0}
    assert b.positions() == {} and b.equity() == 100.0


def test_budget_keeps_small_book(monkeypatch):
    b = _budget_broker(monkeypatch, 101_000.0, {"TLT": 0.5}, budget=100.0)
    assert b.ensure_budget()["closed_large_book"] is False
    assert b.positions() == {"TLT": 0.5}


def test_pinned_reserve_and_fractional_orders(monkeypatch):
    from tradingbot.broker import rebalance
    b = _budget_broker(monkeypatch, 100_950.0, {}, budget=100.0, reserve=100_900.0)
    assert b.ensure_budget() == {} and b.equity() == 50.0
    rebalance(b, {"SPY": 0.5, "QQQ": 0.01}, {"SPY": 600.0, "QQQ": 600.0}, min_trade_value=1.0)
    # 0.5 * $50 = $25 of SPY as a fractional order; QQQ's $0.50 is under the $1 minimum
    assert b.s.orders == [{"symbol": "SPY", "qty": "0.041667", "side": "buy", "type": "market", "time_in_force": "day"}]


def test_fx_reset_archives_and_starts_new(tmp_path, monkeypatch):
    import json
    from tradingbot.fx import SimFxBroker
    p = tmp_path / "fx.json"
    p.write_text(json.dumps({"cash": 100_500.0, "start": 100_000.0, "positions": {}, "fills": [], "nav_history": []}))
    br = SimFxBroker(state_path=str(p))
    out = br.reset(100.0)
    assert out["old_nav"] == 100_500.0 and (tmp_path / out["archived"]).exists()
    new = json.loads(p.read_text())
    assert new["cash"] == 100.0 and new["start"] == 100.0 and new["previous"]["final_nav"] == 100_500.0


def test_budget_waits_for_slow_closes(monkeypatch):
    b = _budget_broker(monkeypatch, 101_000.0, {"QQQ": 11.0}, budget=100.0)
    b.s.delete = lambda url, timeout=None: _FakeResp()     # close request accepted, fills not yet in
    assert b.ensure_budget(wait_s=0) == {"closed_large_book": True, "pending_close": True}
    assert b.reserve is None


def _gold_hourly(rows):
    import pandas as pd
    idx = pd.date_range("2026-12-15 22:00", periods=len(rows), freq="h", tz="UTC")
    return pd.DataFrame(rows, columns=["high", "low"], index=idx)


def test_gold_experiment_take_profit_and_stop():
    from datetime import datetime, timezone
    import pandas as pd
    from tradingbot import gold_x
    up = pd.Series([100.0] * 49 + [110.0])                     # above its 50-day average -> long
    st = gold_x.new_state({"spread_bps": 0.0, "financing": 0.0, "trail_activate": None, "direction": "sma"})   # pre-v0.26 rule
    t0 = datetime(2026, 12, 15, 21, 50, tzinfo=timezone.utc)
    out = gold_x.cycle(st, up, _gold_hourly([]), 4000.0, t0)
    assert out["opened"]["side"] == "long" and out["opened"]["take_profit"] == 4080.0 and out["opened"]["stop"] == 3960.0
    t1 = datetime(2026, 12, 16, 21, 50, tzinfo=timezone.utc)
    out = gold_x.cycle(st, up, _gold_hourly([[4050, 3990], [4085, 4040]]), 4070.0, t1)
    assert out["closed"]["outcome"] == "tripled" and out["closed"]["value"] == 300.0 and st["bankroll"] == 300.0
    t2 = datetime(2026, 12, 17, 21, 50, tzinfo=timezone.utc)
    hourly = pd.DataFrame([[4085, 3950]], columns=["high", "low"],
                          index=pd.DatetimeIndex([pd.Timestamp("2026-12-17 01:00", tz="UTC")]))
    out = gold_x.cycle(st, up, hourly, 4000.0, t2)             # one hour touches both: stop first
    assert out["closed"]["outcome"] == "wiped" and st["bankroll"] == 200.0


def test_gold_experiment_time_exit_with_costs():
    from datetime import datetime, timezone
    import pandas as pd
    from tradingbot import gold_x
    down = pd.Series([100.0] * 49 + [90.0])                    # below its average -> short
    st = gold_x.new_state({"spread_bps": 0.0, "trail_activate": None, "direction": "sma"})
    gold_x.cycle(st, down, _gold_hourly([]), 4000.0, datetime(2026, 12, 15, 21, 50, tzinfo=timezone.utc))
    out = gold_x.cycle(st, down, _gold_hourly([[4010, 3990]]), 3996.0,
                       datetime(2026, 12, 16, 21, 50, tzinfo=timezone.utc))
    # short 0.1% in favour at 100x = +10%; minus 1 day of 2.5%/yr financing on 100x notional
    assert out["closed"]["outcome"] == "time" and abs(out["closed"]["value"] - 100 * (1.1 - 100 * 0.025 / 365)) < 0.02


def test_gold_experiment_trailing_stop():
    from datetime import datetime, timezone
    import pandas as pd
    from tradingbot import gold_x
    up = pd.Series([100.0] * 49 + [110.0])                     # long
    st = gold_x.new_state({"spread_bps": 0.0, "financing": 0.0, "direction": "sma"})
    gold_x.cycle(st, up, _gold_hourly([]), 4000.0, datetime(2026, 12, 15, 21, 50, tzinfo=timezone.utc))
    assert st["open"]["trail_activate"] == 0.003
    # +0.1%: trail not yet on; +0.5% best (4020): trail at 4015.98; next bar falls to 4010 -> trailed
    bars = _gold_hourly([[4004, 3995], [4020, 4017], [4019, 4010]])
    out = gold_x.cycle(st, up, bars, 3990.0, datetime(2026, 12, 16, 21, 50, tzinfo=timezone.utc))
    c = out["closed"]
    assert c["outcome"] == "trailed" and abs(c["exit"] - 4015.98) < 0.01 and c["pnl"] > 0
    # never reaches +0.2%: no trail, closed at the market
    bars = pd.DataFrame([[3996, 3985]], columns=["high", "low"],
                        index=pd.DatetimeIndex([pd.Timestamp("2026-12-17 01:00", tz="UTC")]))
    out = gold_x.cycle(st, up, bars, 3998.0, datetime(2026, 12, 17, 21, 50, tzinfo=timezone.utc))
    assert out["closed"]["outcome"] == "time"
    # a bar that sets a new best and falls back through the new trail counts as hit
    bars = pd.DataFrame([[4040, 4000]], columns=["high", "low"],
                        index=pd.DatetimeIndex([pd.Timestamp("2026-12-18 01:00", tz="UTC")]))
    out = gold_x.cycle(st, up, bars, 4030.0, datetime(2026, 12, 18, 21, 50, tzinfo=timezone.utc))
    assert out["closed"]["outcome"] == "trailed" and abs(out["closed"]["exit"] - 4040 * 0.999) < 0.01


def _hourly(closes, start="2026-12-01 00:00", spread=0.5):
    idx = pd.date_range(start, periods=len(closes), freq="h", tz="UTC")
    c = pd.Series(closes, index=idx, dtype=float)
    return pd.DataFrame({"open": c, "high": c + spread, "low": c - spread, "close": c, "volume": 1.0})


def _corr_hourly(closes, start="2026-12-01 00:00", spread=0.5, highs=None, lows=None):
    h = _hourly(closes, start, spread)
    for i, v in (highs or {}).items():
        h.iloc[i, h.columns.get_loc("high")] = v
    for i, v in (lows or {}).items():
        h.iloc[i, h.columns.get_loc("low")] = v
    return h


def test_gold_fvg_15m_sweep_then_1m_gap_entry():
    from tradingbot import gold_fvg as g
    # 15-minute layer: flat at 100 since the day before, then the 10:00 UTC bar sweeps the lows
    i15 = pd.date_range("2026-12-02 00:00", "2026-12-03 10:00", freq="15min", tz="UTC")
    c15 = np.full(len(i15), 100.0)
    m15 = pd.DataFrame({"open": c15, "high": c15 + 0.5, "low": c15 - 0.5, "close": c15, "volume": 1.0}, index=i15)
    m15.iloc[-1, m15.columns.get_loc("low")] = 99.0           # 10:00-10:15 trades to 99.0, closes 100
    # 1-minute layer: flat, then after 10:15 a bullish gap, a pullback fill and a rally
    i1 = pd.date_range("2026-12-03 08:00", "2026-12-03 12:00", freq="1min", tz="UTC")
    n = len(i1)
    o = np.full(n, 100.0); hi = o + 0.05; lo = o - 0.05; cl = o.copy()
    k = int(i1.get_loc(pd.Timestamp("2026-12-03 10:20", tz="UTC")))
    lo[k - 12], hi[k - 12] = 99.0, 100.05                     # the sweep inside the 15-minute bar
    hi[k - 1], cl[k - 1], lo[k - 1] = 100.4, 100.35, 100.0
    hi[k], cl[k], lo[k] = 100.6, 100.55, 100.2                # gap: 100.05 (k-2 high) -> 100.2
    hi[k + 1], lo[k + 1], cl[k + 1] = 100.5, 100.15, 100.3    # fills the limit at 100.2
    for j in range(k + 2, n):
        hi[j], lo[j], cl[j] = 104.0, 100.25, 103.0            # rally through the 2R target
    m1 = pd.DataFrame({"open": cl, "high": hi, "low": lo, "close": cl, "volume": 1.0}, index=i1)
    st = g.new_state({"spread_bps": 0.0, "financing": 0.0, "windows": None})
    st["last_bar"] = i1[90].isoformat()
    g.step(st, m1, m15, (i1[-1] + pd.Timedelta(minutes=1)).to_pydatetime())
    t = st["trades"][0]
    assert t["side"] == "long" and t["level"].endswith("low") and t["entry"] == 100.2
    assert t["stop"] < 99.0 and t["reason"] == "target"
    assert abs(t["pnl"] - 0.02 * 100 * 2) < 0.05                # 2% risk, 2R target
    assert g.step(st, m1, m15, (i1[-1] + pd.Timedelta(minutes=1)).to_pydatetime())["events"] == []


def test_gold_experiment_runs_once_per_new_york_weekday():
    from datetime import datetime, timezone
    from tradingbot import gold_x
    st = gold_x.new_state()
    thu = datetime(2026, 12, 17, 21, 50, tzinfo=timezone.utc)          # 16:50 New York
    assert gold_x.due(st, thu) is None
    st["last_cycle"] = "2026-12-17"
    assert "already" in gold_x.due(st, thu)
    assert gold_x.due(st, datetime(2026, 12, 18, 3, 0, tzinfo=timezone.utc)) is not None   # still Thu in NY
    assert gold_x.due(st, datetime(2026, 12, 18, 21, 50, tzinfo=timezone.utc)) is None     # Friday
    assert "weekend" in gold_x.due(st, datetime(2026, 12, 19, 21, 50, tzinfo=timezone.utc))


def test_scorecard_status_and_review_gate():
    from tradingbot import scorecard as sc
    lo, hi = sc.band(0.6, 100)
    assert abs(lo - 0.504) < 0.001 and abs(hi - 0.696) < 0.001
    cur = {"rule": "trail", "trail_activate": 0.007, "direction": "overnight", "stop_pct": 0.007}
    gx = {"attempts": [{"outcome": "stopped", "pnl": -70.0, **cur}] * 3
                      + [{"outcome": "tripled", "pnl": 200.0}]                 # pre-v0.26 attempt: not counted
                      + [{"outcome": "wiped", "pnl": -100.0, "rule": "trail", "trail_activate": 0.003,
                          "direction": "overnight"}]}                              # v0.30 rule: not counted
    fvg = {"trades": [{"pnl": -0.5}] * 15 + [{"pnl": 0.9}] * 45}
    rows = {(r["bot"], r["measure"]): r for r in sc.build(gx, fvg)}
    assert rows[("100x bot", "stopped")]["status"] == "too early" and rows[("100x bot", "won")]["n"] == 3
    assert len(rows) == 3
    gx40 = {"attempts": [{"outcome": "stopped", "pnl": -70.0, **cur}] * 40}
    rows = {(r["bot"], r["measure"]): r for r in sc.build(gx40, fvg)}
    assert rows[("100x bot", "won")]["status"] == "review due"                     # 0% won after 40 attempts
    f = rows[("Sweep + FVG bot", "won")]
    assert f["n"] == 60 and f["pnl"] > 0 and f["status"] == "ahead"              # 75% vs 57% (range 44-70%), profit: no review


def test_archive_merge_is_idempotent(tmp_path, monkeypatch):
    from tradingbot import archive
    monkeypatch.setattr(archive, "DIR", tmp_path)
    idx = pd.date_range("2026-11-30 23:58", periods=4, freq="min", tz="UTC")
    df = pd.DataFrame({"open": 1.0, "high": 2.0, "low": 0.5, "close": [1.0, 1.1, 1.2, 1.3], "volume": 5.0}, index=idx)
    assert archive.merge("GC=F", "1m", df) == {"2026-11": 2, "2026-12": 2}
    assert archive.merge("GC=F", "1m", df) == {"2026-11": 0, "2026-12": 0}
    back = archive.load("GC=F", "1m")
    assert len(back) == 4 and back["close"].iloc[-1] == 1.3 and str(back.index.tz) == "UTC"


def test_gold_fvg_opening_windows_follow_local_time():
    from tradingbot import gold_fvg as g
    w = g.DEFAULTS["windows"]
    ts = lambda s: pd.Timestamp(s, tz="UTC")
    assert g.in_windows(ts("2026-12-17 07:15"), w)          # 07:15 London (winter)
    assert g.in_windows(ts("2026-12-17 13:30"), w)          # 08:30 New York (winter)
    assert not g.in_windows(ts("2026-12-17 11:00"), w)      # between the opens
    assert g.in_windows(ts("2026-07-17 06:15"), w)          # 07:15 London (summer time)
    assert not g.in_windows(ts("2026-07-17 15:00"), w)      # 11:00 New York (summer time)


def test_events_in_window_uses_new_york_release_times():
    from tradingbot import events
    ev = {"CPI": {"2026-12-10"}, "Jobs report": {"2026-12-04"}, "FOMC": {"2026-12-09"}}
    # a 100x attempt from 16:50 New York on 12-09 to 16:50 on 12-10 holds CPI (08:30 12-10), not FOMC (14:00 12-09)
    assert events.in_window("2026-12-09T21:50:00+00:00", "2026-12-10T21:50:00+00:00", ev) == "CPI"
    assert events.in_window("2026-12-08T21:50:00+00:00", "2026-12-09T21:50:00+00:00", ev) == "FOMC"
    assert events.in_window("2026-12-04T14:00:00+00:00", "2026-12-04T20:00:00+00:00", ev) is None   # after 08:30


def test_exposure_snapshot():
    from tradingbot import exposure
    gx = {"open": {"side": -1, "ounces": 2.0, "time": "2026-12-16T21:50:00+00:00"}}
    fvg = {"pos": {"side": 1, "entry": 100.0, "notional": 300.0}}
    rows = exposure.snapshot(gx, fvg, price=110.0)
    assert [r["bot"] for r in rows] == ["100x bot", "Sweep + FVG bot", "Total"]
    assert rows[0]["gold_usd"] == -220.0 and abs(rows[1]["gold_usd"] - 330.0) < 1e-9
    assert rows[-1]["together"] == "against each other" and abs(rows[-1]["gold_usd"] - 110.0) < 1e-9


def test_gold_x_overnight_direction_and_hourly_check():
    from datetime import datetime, timezone
    import pandas as pd
    from tradingbot import gold_x
    closes = pd.Series([100.0] * 49 + [4000.0])                # last close 4000, far above its average
    st = gold_x.new_state({"spread_bps": 0.0, "financing": 0.0})
    assert st["direction"] == "overnight"
    assert gold_x.direction(st, closes, 3990.0) == -1          # fell overnight: short, despite the average
    assert gold_x.direction(st, closes, 4010.0) == 1
    assert gold_x.direction(st, closes, 4000.0) == 1           # tie: the 50-day average decides
    t0 = datetime(2026, 12, 18, 14, 0, tzinfo=timezone.utc)
    gold_x.cycle(st, closes, _gold_hourly([]), 4010.0, t0)
    assert st["open"]["side"] == 1 and st["open"]["direction"] == "overnight"
    idx = pd.date_range("2026-12-18 14:05", periods=2, freq="5min", tz="UTC")
    quiet = pd.DataFrame([[4015, 4005], [4016, 4008]], columns=["high", "low"], index=idx)
    assert gold_x.check(st, quiet, 4012.0, t0) is None and st["open"]           # +0.15%: nothing hit
    run = pd.DataFrame([[4040, 4012], [4041, 4030]], columns=["high", "low"], index=idx)
    rec = gold_x.check(st, run, 4035.0, datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc))
    assert rec["outcome"] == "trailed" and rec["closed_by"] == "hourly check" and st["open"] is None
    assert st["bankroll"] == round(100 + rec["pnl"], 2) and rec["pnl"] > 0


def test_gold_x_enters_on_the_0900_bar_open():
    """v0.45: Yahoo lags ~10 minutes, so the entry is the 09:00 1-minute bar's open once it is
    published, not the latest (08:50) price; a still-forming bar (odd seconds) does not count."""
    from datetime import datetime, timezone
    import pandas as pd
    from tradingbot import gold_x
    at = gold_x.entry_time("09:00", datetime(2026, 12, 18, 14, 12, tzinfo=timezone.utc))
    assert at == pd.Timestamp("2026-12-18 14:00", tz="UTC")                          # 09:00 New York
    idx = pd.DatetimeIndex(["2026-12-18 13:49", "2026-12-18 13:50:30"], tz="UTC")
    early = pd.DataFrame({"open": [10.0, 11.0], "close": [10.0, 11.0]}, index=idx)
    assert gold_x.entry_bar(early, at) is None                                       # not published yet
    idx = pd.DatetimeIndex(["2026-12-18 13:59", "2026-12-18 14:00", "2026-12-18 14:01"], tz="UTC")
    m1 = pd.DataFrame({"open": [10.0, 12.0, 13.0], "close": [11.0, 12.5, 13.5]}, index=idx)
    assert gold_x.entry_bar(m1, at) == (pd.Timestamp("2026-12-18 14:00", tz="UTC"), 12.0)
    late = m1.drop(m1.index[:2])
    late.index = late.index + pd.Timedelta(minutes=9)                                  # first bar 14:10
    assert gold_x.entry_bar(late, at) is None                                        # too far from 09:00


def test_backtest_stats_curve_and_drop():
    from tradingbot.backtests import _stats
    row, curve = _stats("b", "v", [10.0, -30.0, 5.0], ["2026-01-02", "2026-01-02", "2026-01-05"], 100.0, "")
    assert row["trades"] == 3 and row["won"] == 2 and row["end"] == 85.0 and row["max_drawdown"] == -30.0
    assert [c["date"] for c in curve] == ["2026-01-01", "2026-01-02", "2026-01-05"]   # one point a day
    assert curve[1]["value"] == 80.0 and curve[0]["value"] == 100.0


def test_fvg_trailing_stop_in_r_units():
    from tradingbot import gold_fvg as f
    st = f.new_state({"trail_activate_r": 1.0, "trail_distance_r": 0.5})
    p = {"side": 1, "entry": 100.0, "stop": 98.0, "target": 104.0, "risk": 2.0}
    assert f._trail(st, p, 101.5, 100.5) is False and p["stop"] == 98.0          # +0.75R: not yet
    assert f._trail(st, p, 102.5, 101.9) is False and p["stop"] == 101.5         # +1.25R: stop to best - 1R... 0.5R = 1.0
    assert p["trailing"] is True
    assert f._trail(st, p, 102.0, 101.0) is False and p["stop"] == 101.5         # never loosens
    assert f._trail(st, p, 103.0, 101.9) is True and p["stop"] == 102.0          # new best, same minute falls back
    off = f.new_state()
    q = {"side": -1, "entry": 100.0, "stop": 102.0, "target": 96.0}
    assert f._trail(off, q, 100.0, 95.0) is False and q["stop"] == 102.0         # off by default


def test_fvg_trend_filter_bias():
    from tradingbot import gold_fvg as f
    idx = pd.date_range("2026-11-01 22:00", periods=96 * 9, freq="15min", tz="UTC")
    up = pd.Series(np.linspace(100, 130, len(idx)), index=idx)
    m15 = pd.DataFrame({"open": up, "high": up + 0.2, "low": up - 0.2, "close": up, "volume": 1.0})
    b = f.daily_bias(m15, "sma5")
    assert b.iloc[-1] == 1 and b.iloc[0] == 0                   # rising: long only; no bias before 5 days
    assert (f.daily_bias(m15, None) == 0).all()
    down = m15.copy(); down[["open", "high", "low", "close"]] = 260 - down[["open", "high", "low", "close"]]
    assert f.daily_bias(down, "sma5").iloc[-1] == -1


def test_fvg_daily_trade_cap():
    from tradingbot import gold_fvg as f
    st = f.new_state({"max_trades_day": 2})
    st["trades"] = [{"opened": "2026-12-17T13:05:00+00:00"}, {"opened": "2026-12-17T14:40:00+00:00"}]
    assert f._day_full(st, pd.Timestamp("2026-12-17T15:00:00Z"))            # two taken this New York day
    assert not f._day_full(st, pd.Timestamp("2026-12-18T13:00:00Z"))        # a new day
    st["max_trades_day"] = None
    assert not f._day_full(st, pd.Timestamp("2026-12-17T15:00:00Z"))        # no cap


def test_gold_x_stop_pct_and_worst_case():
    from datetime import datetime, timezone
    from tradingbot import gold_x
    idx = pd.date_range("2026-12-01 14:00", periods=3, freq="h", tz="UTC")
    st = gold_x.new_state({"stop_pct": 0.005})
    pos = {"time": "2026-12-01T13:59:00+00:00", "side": 1, "entry": 100.0, "stake": 100.0,
           "trail_activate": 0.003, "trail_distance": 0.001, "stop_pct": 0.005}
    down = pd.DataFrame({"open": [100, 99.8, 99.6], "high": [100.1, 99.9, 99.7], "low": [99.7, 99.4, 99.0],
                         "close": [99.8, 99.6, 99.1]}, index=idx)
    rec = gold_x.settle(pos, down, 99.1, st, datetime(2026, 12, 1, 17, tzinfo=timezone.utc))
    assert rec["exit"] == 99.5 and -54 < rec["pnl"] < -49                 # 0.5% stop: lose about $50
    assert rec["outcome"] == "stopped" and rec["stop_pct"] == 0.005
    spike = pd.DataFrame({"open": [100, 100, 100], "high": [101.0, 100, 100], "low": [99.9, 99.9, 99.9],
                          "close": [100.0, 100, 100]}, index=idx)
    spike.loc[idx[0], "low"] = 100.85                                      # same hour: best 101 then back 0.15
    pos.pop("stop_pct")
    best = gold_x.settle(pos, spike, 100.0, gold_x.new_state(), datetime(2026, 12, 1, 17, tzinfo=timezone.utc))
    worst = gold_x.settle(pos, spike, 100.0, gold_x.new_state(), datetime(2026, 12, 1, 17, tzinfo=timezone.utc), worst=True)
    assert best["exit"] == round(101.0 * 0.999, 2)                         # best price came first
    assert worst["exit"] == round(100.3 * 0.999, 2)                        # first trail level


def test_fvg_tokyo_window():
    from tradingbot import gold_fvg as f
    w = [["Asia/Tokyo", 8, 10], ["Europe/London", 7, 9], ["America/New_York", 8, 10]]
    assert f.in_windows(pd.Timestamp("2026-12-20T23:30:00Z"), w)        # 08:30 Tokyo
    assert f.in_windows(pd.Timestamp("2026-12-21T01:45:00Z"), w)        # 10:45 Tokyo
    assert not f.in_windows(pd.Timestamp("2026-12-21T04:00:00Z"), w)    # 13:00 Tokyo, 04:00 London
    assert not f.in_windows(pd.Timestamp("2026-12-21T19:00:00Z"), w)    # 14:00 New York


def test_fvg_sweep_depth_and_level_price():
    from tradingbot import gold_fvg as f
    lv = pd.Series({"pdh": 100.0, "pdl": 90.0, "ah": np.nan, "al": np.nan, "sh": np.nan, "sl": np.nan, "rng": 2.0})
    bar = pd.Series({"open": 99.0, "high": 100.5, "low": 98.5, "close": 99.5})
    assert f._sweep(bar, lv) == (-1, 100.5, "previous day high", 100.0)      # 0.25 ranges past the level
    assert "sweep_min" in f.DEFAULTS and f.DEFAULTS["min_stop"] is None           # new filters are off by default


def test_fvg_open_bias_and_filters_off():
    from tradingbot import gold_fvg as f
    idx = pd.date_range("2026-12-21 13:00", periods=4, freq="15min", tz="UTC")      # 08:00-08:45 New York
    m15 = pd.DataFrame({"open": [100, 101, 99, 98], "high": 102, "low": 97, "close": [101, 102, 98, 99.5],
                        "volume": 10}, index=idx, dtype=float)
    assert list(f.daily_bias(m15, "open")) == [1, 1, -1, -1]                        # close vs the day's first open
    assert f.DEFAULTS["vol_min"] is None and f.DEFAULTS["first_only"] is False      # tested 2026-12-21, not adopted


def test_gold_x_friday_close():
    from datetime import datetime, timezone
    from tradingbot import gold_x
    st = gold_x.new_state({"friday_close_ny": "16:00", "stop_pct": 0.007, "trail_activate": 0.007})
    pos = {"time": "2026-12-18T14:00:00+00:00", "side": -1, "entry": 100.0, "stake": 100.0,      # Friday 09:00 New York
           "trail_activate": 0.007, "trail_distance": 0.0005, "stop_pct": 0.007, "friday_close_ny": "16:00"}
    idx = pd.date_range("2026-12-18 14:00", periods=10, freq="h", tz="UTC")
    bars = pd.DataFrame({"open": 99.8, "high": 100.1, "low": 99.7, "close": 99.8}, index=idx)
    bars.loc[idx[-1], ["open", "high", "low", "close"]] = [101.0, 101.5, 100.9, 101.2]   # Sunday-style gap later
    st["open"] = dict(pos)
    assert gold_x.check(st, bars.iloc[:3], 99.8, datetime(2026, 12, 18, 16, 20, tzinfo=timezone.utc)) is None   # 11:20 NY
    rec = gold_x.check(st, bars, 101.2, datetime(2026, 12, 18, 21, 20, tzinfo=timezone.utc))               # 16:20 NY
    assert rec["closed_by"] == "Friday close" and rec["exit"] == 99.8 and rec["pnl"] > 0                     # 16:00 bar open
    assert st["open"] is None
    assert gold_x.friday_cut({**pos, "time": "2026-12-17T14:00:00+00:00"}) is None                          # Thursday
    assert gold_x.friday_cut({k: v for k, v in pos.items() if k != "friday_close_ny"}) is None              # older attempt


def test_gold_rsi_momentum_trade():
    from tradingbot import gold_rsi as g
    idx = pd.date_range("2026-12-01", periods=120, freq="15min", tz="UTC")
    close = np.r_[100 + 0.05 * np.sin(np.arange(80)), 100 + 0.4 * np.arange(1, 41)]   # flat, then a strong rally
    m15 = pd.DataFrame({"open": close - 0.1, "high": close + 0.3, "low": close - 0.3, "close": close,
                        "volume": 1.0}, index=idx)
    st = g.new_state({"mode": "trend", "period": 14, "low": 30, "high": 70})
    sig = g.signals(m15, st)
    assert sig.iloc[80:].max() == 1                                          # the rally triggers a long
    st["last_bar"] = idx[59].isoformat()
    g.step(st, m15, (idx[-1] + pd.Timedelta(minutes=15)).to_pydatetime())
    assert st["trades"] and st["trades"][0]["side"] == "long" and st["trades"][0]["pnl"] > 0
    assert g.step(g.new_state(), m15.iloc[:30])["bars"] == 0                 # too few bars: no action


def test_gold_rsi_trail_option():
    from tradingbot import gold_rsi as g
    st = g.new_state({"trail_r": 1.0, "trail_dist_r": 0.5})
    p = {"side": 1, "entry": 100.0, "stop": 98.0, "target": 104.0, "risk": 2.0}
    g._trail(st, p, high=101.0, low=100.5)
    assert p["stop"] == 98.0                    # +0.5R: not yet
    g._trail(st, p, high=103.0, low=102.0)
    assert p["stop"] == 102.0                   # +1.5R best: stop 0.5R behind it
    assert g.DEFAULTS["trail_r"] is None        # off in the live bot (tested 2026-12-23, lost money)


def test_gold_x_market_closed_holiday():
    from datetime import datetime, timezone
    from tradingbot import gold_x
    idx = pd.date_range("2026-12-24 12:00", periods=20, freq="5min", tz="UTC")          # trading stops Dec 24
    bars = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0}, index=idx)
    assert gold_x.market_closed(bars, datetime(2026, 12, 25, 14, 0, tzinfo=timezone.utc))      # Christmas 09:00 NY
    assert gold_x.market_closed(bars, datetime(2026, 12, 24, 13, 40, tzinfo=timezone.utc)) is None


def test_fvg_partial_take_profit():
    from tradingbot import gold_fvg as f
    st = {"cash": 100.0, "trades": [], "stopped": False, "financing": 0.0, "spread_bps": 0.0,
          "partial": 0.5, "runner_rr": 4.0, "runner_stop_r": 1.0}
    p = {"side": 1, "entry": 100.0, "stop": 99.0, "target": 102.0, "time": "2026-12-01T10:00:00+00:00",
         "notional": 200.0, "bars": 5, "level": "swing", "risk": 1.0}
    st["pos"] = p
    rec = f._take_part(st, p, "2026-12-01T10:30:00+00:00")
    assert rec["reason"] == "target (part)" and rec["pnl"] == 2.0          # half of 200 notional, +2%
    r = st["pos"]
    assert r["runner"] and r["notional"] == 100.0 and r["stop"] == 101.0 and r["target"] == 104.0


def _fvg_flat(day_ny: str, start_ny: str, minutes: int, px: float = 100.5):
    import pandas as pd
    t0 = pd.Timestamp(f"{day_ny} {start_ny}", tz="America/New_York").tz_convert("UTC")
    m1 = pd.DataFrame({"open": px, "high": px + 0.1, "low": px - 0.1, "close": px, "volume": 1.0},
                      index=pd.date_range(t0, periods=minutes, freq="1min"))
    m15 = pd.DataFrame({"open": px, "high": px + 0.1, "low": px - 0.1, "close": px, "volume": 1.0},
                       index=pd.date_range(t0 - pd.Timedelta(hours=10), periods=60, freq="15min"))
    return m1, m15


def test_fvg_friday_close_and_gap_through_stop():
    """v0.46: with friday_close_ny a position is closed at the first bar from 16:55 New York on
    Friday (nothing held over the weekend); a bar that opens beyond the stop fills at its open."""
    import pandas as pd
    from tradingbot import gold_fvg as f
    m1, m15 = _fvg_flat("2026-12-18", "15:30", 100)                  # a Friday, 15:30-17:09 New York
    st = f.new_state({"friday_close_ny": "16:55", "spread_bps": 0.0, "financing": 0.0})
    st["last_bar"] = m1.index[75].isoformat()                          # 16:45
    st["pos"] = {"side": 1, "entry": 100.0, "stop": 99.0, "target": 104.0, "time": m1.index[70].isoformat(),
                 "notional": 100.0, "bars": 5, "level": "swing", "risk": 1.0}
    f.step(st, m1, m15, (m1.index[-1] + pd.Timedelta(minutes=1)).to_pydatetime())
    rec = st["trades"][-1]
    assert rec["reason"] == "Friday close" and st["pos"] is None
    assert pd.Timestamp(rec["closed"]).tz_convert("America/New_York").strftime("%a %H:%M") == "Fri 16:55"
    m1, m15 = _fvg_flat("2026-12-16", "10:00", 100)                  # a Wednesday
    m1.iloc[80, m1.columns.get_loc("open")] = 98.5                     # the bar opens below the 99 stop
    m1.iloc[80, m1.columns.get_loc("low")] = 98.4
    st = f.new_state({"spread_bps": 0.0, "financing": 0.0})
    st["last_bar"] = m1.index[75].isoformat()
    st["pos"] = {"side": 1, "entry": 100.0, "stop": 99.0, "target": 104.0, "time": m1.index[70].isoformat(),
                 "notional": 100.0, "bars": 5, "level": "swing", "risk": 1.0}
    f.step(st, m1, m15, (m1.index[-1] + pd.Timedelta(minutes=1)).to_pydatetime())
    rec = st["trades"][-1]
    assert rec["reason"] == "stop" and rec["exit"] == 98.5 and rec["pnl"] == -1.5


def test_reconcile_match_flags_differences():
    import pandas as pd
    from tradingbot.backtests import match
    a = {"opened": "2026-12-22T14:00:00+00:00", "closed": "2026-12-22T16:00:00+00:00", "side": "short",
         "entry": 3601.7, "exit": 3626.9, "reason": "stop"}
    since, upto = pd.Timestamp("2026-12-22", tz="UTC"), pd.Timestamp("2026-12-23", tz="UTC")
    assert match("x", [a], [dict(a)], since, upto)["status"] == "match"
    r = match("x", [{**a, "entry": 3595.7}], [a], since, upto)                 # a stale live entry
    assert r["status"] == "mismatch" and r["matched"] == 0 and len(r["live_only"]) == len(r["replay_only"]) == 1
    assert match("x", [{**a, "closed": "2026-12-24T00:00:00+00:00"}], [], since, upto)["status"] == "match"
