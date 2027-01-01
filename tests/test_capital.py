"""v0.47 (owner 2026-12-29: minimise losses, keep the account to R1000): money moves, loss limit, 100x pause; v0.47.1: Yahoo feed stalls;
v0.48: the FVG bot's exits (half at 2R, runner to 4R)."""
import numpy as np
import pandas as pd
import pytest

from tradingbot import data, gold_fvg, gold_rsi, gold_x
from tradingbot.cli import set_capital
from tradingbot.dashboard_export import _money

WHEN = "2026-12-29T13:33:18+00:00"


def _pos(entry=100.0, notional=100.0, side=1):
    return {"time": "2026-12-29T10:00:00+00:00", "side": side, "entry": entry, "stop": entry * 0.99,
            "target": entry * 1.02, "notional": notional, "level": "test", "entry_cost": 0.0}


def test_set_capital_records_the_flow_and_keeps_trades():
    st = gold_fvg.new_state({"start": 100.0})
    st["cash"], st["trades"] = 100.5665, [{"pnl": 0.57}]
    flow = set_capital(st, 18.66, WHEN, "R1000 account")
    assert flow["amount"] == pytest.approx(-81.9065) and flow["cash_before"] == pytest.approx(100.5665)
    assert st["cash"] == st["capital"] == 18.66 and st["capital_since"] == WHEN
    assert st["trades"] == [{"pnl": 0.57}] and st["start"] == 100.0
    assert _money(st, 18.66)["lifetime_pnl"] == pytest.approx(0.5665)    # the $0.57 made on the old $100 stays
    assert _money(st, 18.66)["pnl"] == 0.0


def test_set_capital_refuses_bad_input_and_open_trades():
    st = gold_rsi.new_state()
    with pytest.raises(SystemExit):
        set_capital(st, 0.0, WHEN)
    st["pos"] = _pos()
    with pytest.raises(SystemExit):
        set_capital(st, 18.66, WHEN)
    assert st["cash"] == 100.0 and "flows" not in st


def test_set_capital_restarts_a_stopped_bot_from_now():
    st = gold_fvg.new_state()
    st.update(stopped=True, last_bar="2026-12-20T10:00:00+00:00", setup={"stage": "swept"})
    set_capital(st, 18.66, WHEN)
    assert not st["stopped"] and st["last_bar"] == WHEN and st["setup"] is None    # no trading the sat-out bars


@pytest.mark.parametrize("mod", [gold_fvg, gold_rsi])
def test_loss_limit_stops_the_bot(mod):
    st = mod.new_state({"loss_limit": 0.10, "spread_bps": 0.0, "financing": 0.0})
    st["cash"] = st["capital"] = 20.0
    st["pos"] = _pos(notional=100.0)
    mod._close(st, 99.0, "2026-12-29T10:30:00+00:00", "stop")           # -$1: 5% down, still trading
    assert st["cash"] == pytest.approx(19.0) and not st["stopped"]
    st["pos"] = _pos(notional=100.0)
    mod._close(st, 99.0, "2026-12-29T11:30:00+00:00", "stop")           # -$1 more: 10% below $20
    assert st["cash"] == pytest.approx(18.0) and st["stopped"]
    off = mod.new_state({"spread_bps": 0.0, "financing": 0.0})          # no limit set: only a wipe-out stops it
    off["cash"] = off["capital"] = 20.0
    off["pos"] = _pos(notional=500.0)
    mod._close(off, 99.0, "2026-12-29T10:30:00+00:00", "stop")
    assert off["cash"] == pytest.approx(15.0) and not off["stopped"]


def test_100x_paused_opens_nothing():
    out = gold_x.run_live({"paused": True}, wait=False)
    assert out["paused"] and "paused by the owner" in out["skipped"]


# v0.47.1 (2026-12-30): Yahoo served GC=F's 1-day and 5-day ranges empty, and its feed stalled at 21:04:58 UTC.

def test_latest_price_falls_back_to_a_longer_range(monkeypatch):
    calls = []

    def fake(symbol, range_="5y", interval="1d", **kw):
        calls.append((range_, interval))
        if range_ in ("1d", "5d"):
            raise ValueError("no bars")
        return pd.DataFrame({"close": [3530.0, 3532.4]},
                            index=pd.to_datetime(["2026-12-30T21:03", "2026-12-30T21:04"], utc=True))
    monkeypatch.setattr(data, "fetch_bars", fake)
    assert data.latest_price("GC=F") == 3532.4
    assert calls == [("1d", "1m"), ("5d", "1d"), ("7d", "1m")]


def test_fetch_bars_says_no_bars_when_yahoo_serves_a_range_empty(monkeypatch):
    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"chart": {"result": [{"meta": {}, "indicators": {"quote": [{}]}}]}}
    monkeypatch.setattr(data.requests, "get", lambda *a, **k: Resp())
    with pytest.raises(ValueError, match="no bars"):
        data.fetch_bars("GC=F", range_="1d", interval="1m", use_cache=False)


def test_rsi_skips_the_unfinished_bar_stamped_with_its_last_trade_time():
    t = pd.date_range("2026-12-30T05:00", periods=64, freq="15min", tz="UTC")    # last closed bar: 20:45
    t = t.append(pd.DatetimeIndex([pd.Timestamp("2026-12-30T21:04:58", tz="UTC")]))
    c = 3500 + 10 * np.sin(np.arange(len(t)) / 3)
    m15 = pd.DataFrame({"open": c, "high": c + 2, "low": c - 2, "close": c, "volume": 100}, index=t)
    st = gold_rsi.new_state()
    st["last_bar"] = t[62].isoformat()
    out = gold_rsi.step(st, m15, now=pd.Timestamp("2026-12-30T21:50", tz="UTC"))
    assert st["last_bar"] == t[63].isoformat() and out["bars"] == 1


def test_archive_keeps_the_7_day_range_when_every_chunk_is_empty(monkeypatch):
    from tradingbot import archive
    t = pd.DatetimeIndex(["2026-12-30T21:03", "2026-12-30T21:04", "2026-12-30T21:04:58"], tz="UTC", name="time")
    bars = pd.DataFrame({k: [3532.0, 3532.4, 3532.4] for k in archive.COLS}, index=t)
    monkeypatch.setattr(archive, "_get", lambda symbol, **p: bars if p.get("range") == "7d" else archive._empty())
    now = pd.Timestamp("2026-12-30T21:50", tz="UTC").timestamp()
    assert list(archive.download("GC=F", "1m", now=now).index) == list(t[:2])    # the forming bar is dropped
    monkeypatch.setattr(archive, "_get", lambda symbol, **p: archive._empty())
    assert archive.download("GC=F", "1m", now=now).empty                         # nothing served: no crash


# v0.48 (owner 2026-12-31: the most proficient FVG method so far): half off at 2R, the rest to 4R with its stop at +1R, 9 hours.

def test_live_fvg_rule_is_v048_at_the_owners_sizing():
    from tradingbot import config
    f = config.load()["gold_fvg"]
    assert (f["partial"], f["runner_rr"], f["runner_stop_r"], f["max_bars"]) == (0.5, 4.0, 1.0, 540)
    assert (f["risk"], f["max_leverage"], f["loss_limit"]) == (0.01, 5.0, 0.1)      # sizing unchanged (owner: minimise losses)
    st = gold_fvg.load(cfg=f)                                                        # the live bot picks the rule up
    assert (st["partial"], st["runner_rr"], st["runner_stop_r"], st["max_bars"]) == (0.5, 4.0, 1.0, 540)


def test_fvg_runner_books_half_then_stops_at_plus_1r_and_counts_once():
    t = pd.date_range(pd.Timestamp("2026-12-16 10:00", tz="America/New_York").tz_convert("UTC"), periods=100, freq="1min")
    px = np.where(np.arange(100) >= 80, 101.5, 100.5)                                # a Wednesday; price steps up at bar 80
    m1 = pd.DataFrame({"open": px, "high": px + 0.1, "low": px - 0.1, "close": px, "volume": 1.0}, index=t)
    m1.iloc[80, m1.columns.get_loc("high")] = 102.1                                  # reaches the 2R target
    m1.iloc[85, m1.columns.get_loc("low")] = 100.9                                   # falls back through +1R
    m15 = pd.DataFrame({"open": 100.5, "high": 100.6, "low": 100.4, "close": 100.5, "volume": 1.0},
                       index=pd.date_range(t[0] - pd.Timedelta(hours=10), periods=60, freq="15min"))
    st = gold_fvg.new_state({"spread_bps": 0.0, "financing": 0.0, "partial": 0.5, "runner_rr": 4.0, "runner_stop_r": 1.0})
    st["last_bar"] = t[75].isoformat()
    st["pos"] = {**_pos(), "time": t[70].isoformat(), "stop": 99.0, "target": 102.0, "bars": 5, "risk": 1.0}
    gold_fvg.step(st, m1, m15, (t[-1] + pd.Timedelta(minutes=1)).to_pydatetime())
    part, runner = st["trades"]
    assert (part["reason"], part["exit"], part["pnl"]) == ("target (part)", 102.0, 1.0)     # half of $100 at +2%
    assert (runner["reason"], runner["exit"], runner["pnl"]) == ("runner stop", 101.0, 0.5)  # the other half at +1R
    assert st["pos"] is None and st["cash"] == pytest.approx(101.5)
    whole = gold_fvg.whole_trades(st["trades"])
    assert len(whole) == 1 and whole[0]["pnl"] == 1.5 and whole[0]["closed"] == runner["closed"]
    s = gold_fvg.summary(st)
    assert (s["trades"], s["wins"], s["win_rate"]) == (1, 1, 1.0)


def test_scorecard_judges_the_fvg_bot_from_its_rules_since_and_counts_split_trades_once():
    from tradingbot import scorecard
    old = [{"opened": f"2026-12-2{d}T08:00:00+00:00", "pnl": -0.2} for d in range(3, 9)]   # before the rule change
    new = [{"opened": "2026-12-31T07:29:00+00:00", "pnl": 0.19}, {"opened": "2026-12-31T07:29:00+00:00", "pnl": 0.09},
           {"opened": "2026-12-31T14:02:00+00:00", "pnl": -0.19}]
    rows = scorecard.build({"attempts": []}, {"trades": old + new}, fvg_since="2026-12-31")
    f = next(r for r in rows if r["bot"] == "Sweep + FVG bot")
    assert f["n"] == 2 and f["live"] == 0.5 and f["pnl"] == pytest.approx(0.09) and f["status"] == "too early"
    every = next(r for r in scorecard.build({"attempts": []}, {"trades": old + new}) if r["bot"] == "Sweep + FVG bot")
    assert every["n"] == 8                                                            # no rules_since: all of them


def test_reconcile_prefers_the_archived_bar_over_a_changed_yahoo_copy(monkeypatch):
    """v0.48.1: Yahoo served Dec 29's 15:30 open as 3578.2 in one fetch of six; the archive and live bot had 3578.0."""
    from tradingbot import archive, backtests
    t = pd.date_range("2026-12-29T15:30", periods=3, freq="15min", tz="UTC", name="time")
    saved = pd.DataFrame({k: [3578.0, 3576.6, 3575.0] for k in archive.COLS}, index=t)
    fresh = pd.DataFrame({k: [3578.2, 3576.6, 3575.0, 3574.0] for k in archive.COLS}, index=t.append(t[-1:] + pd.Timedelta(minutes=15)))
    seen = {}

    class Stop(Exception):
        pass

    def grab(st, m1, m15, now=None):              # the FVG replay is the first to use the bars: look, then stop
        seen["m15"] = m15
        raise Stop
    import tradingbot.data
    monkeypatch.setattr(archive, "load", lambda symbol, interval: saved)
    monkeypatch.setattr(tradingbot.data, "fetch_bars", lambda *a, **k: fresh)
    monkeypatch.setattr(gold_fvg, "step", grab)
    with pytest.raises(Stop):
        backtests.reconcile(now=pd.Timestamp("2026-12-31T22:00", tz="UTC"))
    assert seen["m15"].loc[t[0], "open"] == 3578.0 and len(seen["m15"]) == 4      # archived bar kept, newer fresh bar added


def test_archive_never_replaces_a_saved_bar(tmp_path, monkeypatch):
    """v0.48.2: on 2027-01-01 a Yahoo fetch rewrote 928 of December's 15-minute bars by 0.1-0.5; saved bars now stay."""
    from tradingbot import archive
    monkeypatch.setattr(archive, "DIR", tmp_path)
    t = pd.date_range("2026-12-29T15:30", periods=3, freq="15min", tz="UTC", name="time")
    archive.merge("GC=F", "15m", pd.DataFrame({k: [3578.0, 3576.6, 3575.0] for k in archive.COLS}, index=t))
    t4 = t.append(t[-1:] + pd.Timedelta(minutes=15))
    added = archive.merge("GC=F", "15m", pd.DataFrame({k: [3578.2, 3576.8, 3575.2, 3574.0] for k in archive.COLS}, index=t4))
    a = archive.load("GC=F", "15m")
    assert added == {"2026-12": 1} and list(a["open"]) == [3578.0, 3576.6, 3575.0, 3574.0]
