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


def test_short_direction_and_borrow():
    m = _mats([100.0, 100.0, 90.0, 90.0, 90.0])
    ent = np.zeros(m.c.shape, dtype=bool)
    ent[0, 0] = True
    trades, sret, _ = st.run_signals(m, ent, None, 2, start_i=0, slippage=0.0, direction=-1, borrow=0.0245)
    t = trades[0]
    assert t["ret"] == pytest.approx(0.10 - 0.0245 * 3 / 245)
    assert sret.sum() == pytest.approx(t["ret"])


def test_new_rules_run():
    rng = np.random.default_rng(3)
    m = _mats(list(100 * np.cumprod(1 + rng.normal(0.0, 0.03, 400))))
    mask = np.ones(m.c.shape, dtype=bool)
    for s in st.NEW_LONG + st.SHORTS:
        trades, sret, _ = st.new_rule(s, m, mask, mask, start_i=0, slippage=0.0005)
        assert np.isfinite(sret).all()
        assert sum(t["ret"] for t in trades) == pytest.approx(sret.sum(), abs=1e-6) or s in ("SIMPLEREV",)


def test_fix_jumps_removes_unadjusted_split():
    m = _mats([1000.0, 1000.0, 500.0, 510.0, 520.0])  # 2分割が未調整
    assert m.adjusted_jumps == 1
    assert m.c[0, 0] == pytest.approx(500.0) and m.c[2, 0] == pytest.approx(500.0)
    assert m.c[3, 0] / m.c[2, 0] == pytest.approx(1.02)


def test_overlay_intraday_short_adds_open_to_close_drop():
    cal = pd.bdate_range("2020-01-01", periods=4)
    df = pd.DataFrame({"open": [100.0, 100, 200, 200], "high": [101.0, 101, 201, 201], "low": [99.0, 99, 180, 199],
                       "close": [100.0, 100, 180, 200], "volume": 1e6, "turnover_20": 1e9}, index=cal)
    m = st.Mats({"A.T": df}, cal)
    sig = np.zeros(m.c.shape, dtype=bool)
    sig[1, 0] = True  # 翌日（i=2）寄り200で売り、引け180で買い戻し
    base = np.zeros(4)
    eq, tr = st.run_overlay_intraday(m, sig, np.ones(m.c.shape), base, start_i=0, slippage=0.0, borrow=0.0, pos_pct=0.10)
    sh = int(st.CAPITAL * 0.10 // 200)
    assert len(tr) == 1 and eq.iloc[2] == pytest.approx(st.CAPITAL + sh * 20)
    assert eq.iloc[3] == pytest.approx(eq.iloc[2])  # 持ち越しなし


def test_run_capital_one_share_lot_buys_expensive_stock():
    # 1株10万円：300万×10%＝30万では100株は買えないが、1株単位なら3株買える
    m = _mats([100000.0] * 10)
    ent = np.zeros(m.c.shape, dtype=bool)
    ent[0, 0] = True
    _, tr100 = st.run_capital(m, ent, np.ones(m.c.shape), None, 3, start_i=0, slippage=0.0, max_pos=10, pos_pct=0.10)
    _, tr1 = st.run_capital(m, ent, np.ones(m.c.shape), None, 3, start_i=0, slippage=0.0, max_pos=10, pos_pct=0.10, lot=1)
    assert not tr100 and tr1 and tr1[0]["cost"] == pytest.approx(3 * 100000.0)


def test_corporate_actions_restore_as_traded_price_and_stop_high():
    # 調整後で 400→500（+25%）。当時は 2000→2500 円で、分割（1:5）は最終日。
    closes = [400.0] * 5 + [500.0] + [500.0] * 3
    cal = pd.bdate_range("2020-01-01", periods=len(closes))
    df = pd.DataFrame({"open": closes, "high": closes, "low": np.array(closes) * 0.98, "close": closes,
                       "volume": 1e6, "turnover_20": 1e9}, index=cal)
    m = st.Mats({"A.T": df}, cal)
    assert not m.has_raw
    n = m.apply_corporate_actions({"A.T": {"splits": [[str(cal[-1].date()), 5.0]]}})
    assert n == 1 and m.has_raw
    assert m.raw(m.c)[0, 0] == pytest.approx(2000.0) and m.raw(m.c)[-1, 0] == pytest.approx(500.0)
    # 2000円の制限値幅は500円 → 2500円で引ければストップ高
    lu = st.limit_up_close(m)
    assert lu[5, 0] and not lu[4, 0]
    assert st.limit_width(np.array([99.0, 100.0, 1999.0, 2000.0]))[:4].tolist() == [30, 50, 400, 500]


def test_stop_high_needs_full_limit_width_with_raw_prices():
    # 当時200円 → 230円（+15%）は高値引けでも制限値幅（80円）に届かない
    closes = [200.0] * 5 + [230.0]
    cal = pd.bdate_range("2020-01-01", periods=len(closes))
    df = pd.DataFrame({"open": closes, "high": closes, "low": np.array(closes) * 0.98, "close": closes,
                       "volume": 1e6, "turnover_20": 1e9}, index=cal)
    m = st.Mats({"A.T": df}, cal)
    m.apply_corporate_actions({})
    assert not st.limit_up_close(m)[5, 0] and st.high_close_10(m)[5, 0]


def test_overlay_intraday_costs_hurt_both_directions():
    cal = pd.bdate_range("2020-01-01", periods=3)
    df = pd.DataFrame({"open": [100.0] * 3, "high": [101.0] * 3, "low": [99.0] * 3, "close": [100.0] * 3,
                       "volume": 1e6, "turnover_20": 1e9}, index=cal)
    m = st.Mats({"A.T": df}, cal)
    sig = np.zeros(m.c.shape, dtype=bool)
    sig[0, 0] = True
    for d in (-1, 1):
        eq0, _ = st.run_overlay_intraday(m, sig, np.ones(m.c.shape), np.zeros(3), start_i=0, slippage=0.0, borrow=0.0, direction=d)
        eq1, _ = st.run_overlay_intraday(m, sig, np.ones(m.c.shape), np.zeros(3), start_i=0, slippage=0.001, borrow=0.0, direction=d)
        assert eq1.iloc[-1] < eq0.iloc[-1]


def test_entry_at_close_buys_signal_close_and_counts_hold_from_there():
    m = _mats([100.0, 100.0, 104.0, 108.0, 108.0, 108.0])
    ent = np.zeros(m.c.shape, dtype=bool)
    ent[1, 0] = True
    trades, _, _ = st.run_signals(m, ent, None, 2, start_i=0, slippage=0.0, entry_at_close=True)
    t = trades[0]
    assert t["entry_i"] == 1 and t["exit_i"] == 3 and t["ret"] == pytest.approx(0.08)


def test_run_capital_multi_single_spec_matches_run_capital():
    rng = np.random.default_rng(3)
    cal = pd.bdate_range("2020-01-01", periods=120)
    frames = {}
    for k in range(6):
        c = 100 * np.cumprod(1 + rng.normal(0, 0.02, len(cal)))
        frames[f"{k}.T"] = pd.DataFrame({"open": c * (1 + rng.normal(0, 0.003, len(cal))), "high": c * 1.02, "low": c * 0.98,
                                         "close": c, "volume": 1e6, "turnover_20": 1e9}, index=cal)
    m = st.Mats(frames, cal)
    ent = rng.random(m.c.shape) < 0.05
    score = np.ones(m.c.shape)
    eq1, tr1 = st.run_capital(m, ent, score, None, 5, start_i=0, slippage=0.0, max_pos=3, pos_pct=0.3, lot=1)
    eq2, tr2 = st.run_capital_multi(m, [{"entries": ent, "exit_flag": None, "hold": 5, "stop": None, "score": score}],
                                    start_i=0, slippage=0.0, max_pos=3, pos_pct=0.3, lot=1, adv_cap=None)
    assert len(tr1) == len(tr2)
    assert eq1.iloc[-1] == pytest.approx(eq2.iloc[-1], rel=1e-6)
