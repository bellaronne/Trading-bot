"""v0.47 (owner 2026-12-29: minimise losses, keep the account to R1000): money moves, loss limit, 100x pause; v0.47.1: Yahoo feed stalls."""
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
