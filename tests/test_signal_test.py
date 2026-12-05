import numpy as np
import pandas as pd
import pytest

from signalforge.research import signal_test as st


def _mats(close):
    cal = pd.bdate_range("2020-01-01", periods=len(close))
    df = pd.DataFrame({"open": close, "high": np.array(close) * 1.01, "low": np.array(close) * 0.99,
                       "close": close, "volume": 1e6, "turnover_20": 1e9}, index=cal)
    return st.Mats({"A.T": df}, cal)


def test_time_exit_and_no_overlap():
    m = _mats([100.0] * 3 + [110.0] * 20)
    ent = np.zeros(m.c.shape, dtype=bool)
    ent[0, 0] = ent[1, 0] = True  # 2つ目は保有中なので無視
    trades, sret, cnt = st.run_signals(m, ent, None, 3, start_i=0, slippage=0.0)
    assert len(trades) == 1
    t = trades[0]
    assert t["entry_i"] == 1 and t["exit_i"] == 4 and t["ret"] == pytest.approx(0.10)
    curve, need = st.pnl_curve(m, sret, cnt, 0)
    assert need == st.NOTIONAL and curve.iloc[-1] - need == pytest.approx(0.10 * st.NOTIONAL)


def test_exit_flag_sells_next_open():
    m = _mats([100.0, 100.0, 105.0, 120.0, 130.0, 130.0])
    ent = np.zeros(m.c.shape, dtype=bool)
    ent[0, 0] = True
    flag = np.zeros(m.c.shape, dtype=bool)
    flag[2, 0] = True
    trades, _, _ = st.run_signals(m, ent, flag, 10, start_i=0, slippage=0.0)
    assert trades[0]["exit_i"] == 3 and trades[0]["ret"] == pytest.approx(0.20)


def test_votes_and_universes_shapes():
    rng = np.random.default_rng(0)
    m = _mats(list(100 * np.cumprod(1 + rng.normal(0, 0.03, 300))))
    bv, sv, _ = st.sub_signals(m)
    assert bv.max() <= 8 and sv.max() <= 4 and bv.min() >= 0
    masks = st.universe_masks(m)
    assert masks["U300"][-100:].all() and not masks["Umid"].any()


def test_stop_loss_exits_next_open():
    m = _mats([100.0, 100.0, 95.0, 88.0, 80.0, 80.0, 80.0])
    ent = np.zeros(m.c.shape, dtype=bool)
    ent[0, 0] = True
    trades, _, _ = st.run_signals(m, ent, None, 50, start_i=0, slippage=0.0, stop=0.10)
    assert trades[0]["exit_i"] == 4 and trades[0]["ret"] == pytest.approx(-0.20)


def test_trend_features_run():
    rng = np.random.default_rng(1)
    m = _mats(list(100 * np.cumprod(1 + rng.normal(0.002, 0.02, 900))))
    tr = st.Trend(m, np.ones(m.c.shape, dtype=bool))
    assert tr.votes.max() <= 8 and tr.high750.sum() <= tr.high250.sum() + 50


def test_classic_rules_run():
    rng = np.random.default_rng(2)
    m = _mats(list(100 * np.cumprod(1 + rng.normal(0.0005, 0.025, 400))))
    mask = np.ones(m.c.shape, dtype=bool)
    for s in st.CLASSIC_REV + st.CLASSIC_TREND:
        e, x, hold, stop = st.classic(s, m, mask)
        assert e.shape == m.c.shape and hold > 0
        trades, _, _ = st.run_signals(m, e, x, hold, start_i=0, slippage=0.0005, stop=stop)
        assert all(t["exit_i"] > t["entry_i"] or hold == 0 for t in trades)


def test_open_close_rules():
    m = _mats([100.0, 100.0, 100.0])
    m.o[2, 0] = 95.0  # 5% gap down open, closes at 100
    m.h[2, 0], m.l[2, 0] = 101.0, 94.0
    mask = np.ones(m.c.shape, dtype=bool)
    trades, _, _ = st.run_open_close("OCGAP3", m, mask, start_i=0, slippage=0.0)
    assert len(trades) == 1 and trades[0]["entry_i"] == trades[0]["exit_i"] == 2
    assert trades[0]["ret"] == pytest.approx(100 / 95 - 1)


def test_run_capital_buys_lots_and_exits():
    m = _mats([1000.0] * 3 + [1100.0] * 15)
    ent = np.zeros(m.c.shape, dtype=bool)
    ent[0, 0] = True
    eq, trades = st.run_capital(m, ent, np.ones(m.c.shape), None, 5, start_i=0, slippage=0.0)
    assert len(trades) == 1 and trades[0]["entry_i"] == 1 and trades[0]["exit_i"] == 6
    # 20% of 300万 = 60万 → 600株 @1000 → +6万円
    assert eq.iloc[-1] == pytest.approx(st.CAPITAL + 600 * 100)


def test_run_capital_overnight():
    m = _mats([1000.0, 1000.0, 1000.0])
    m.o[1, 0] = 1050.0
    sig = np.zeros(m.c.shape, dtype=bool)
    sig[0, 0] = True
    eq, trades = st.run_capital_overnight(m, sig, np.ones(m.c.shape), start_i=0, slippage=0.0)
    assert trades[0]["pnl"] == pytest.approx(600 * 50) and eq.iloc[1] == pytest.approx(st.CAPITAL + 30000)


def test_attach_bench_matches_holding_window():
    m = _mats([100.0] * 3 + [110.0] * 20)
    ent = np.zeros(m.c.shape, dtype=bool)
    ent[0, 0] = True
    trades, _, _ = st.run_signals(m, ent, None, 3, start_i=0, slippage=0.0)
    io = np.linspace(100, 122, 23)
    ic = io + 0.5
    daily = st.attach_bench(trades, io, ic, "bret_n")
    t = trades[0]
    assert t["bret_n"] == pytest.approx(ic[4] / io[1] - 1)
    assert daily.sum() == pytest.approx(t["bret_n"])
    h = st.half_stats(trades, m.cal)["all"]
    assert h["excess_nikkei_pct"] == pytest.approx(t["ret"] - t["bret_n"], abs=1e-4)
