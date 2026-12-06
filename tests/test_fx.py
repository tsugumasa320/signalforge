"""FX PoC: cost model, swap and data cleaning."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from signalforge.backtest.costs import TradeCostBreakdown
from signalforge.fx.backtest import clean_fx_ohlc, run_fx_backtest
from signalforge.fx.costs import FxCostModel, apply_swap, swap_days
from signalforge.indicators.engine import IndicatorEngine


def test_spread_and_slippage_move_fills_against_the_trader():
    m = FxCostModel(pip_size=0.01, spread_pips=0.4, slippage_pips=0.1)
    # half spread 0.2 pips + slippage 0.1 pips = 0.3 pips = 0.003 yen
    assert m.apply_entry_slippage(150.0, "long") == pytest.approx(150.003)
    assert m.apply_exit_slippage(150.0, "long") == pytest.approx(149.997)
    assert m.apply_entry_slippage(150.0, "short") == pytest.approx(149.997)
    assert m.apply_exit_slippage(150.0, "short") == pytest.approx(150.003)


def test_round_trip_at_flat_price_loses_exactly_the_spread_plus_slippage():
    m = FxCostModel(pip_size=0.0001, spread_pips=1.0, slippage_pips=0.0)
    for side in ("long", "short"):
        entry = m.apply_entry_slippage(1.1000, side)
        exit_ = m.apply_exit_slippage(1.1000, side)
        opener = m.solve_entry if side == "long" else m.open_short
        units, fee, bd = opener(1_000_000.0, entry)
        assert fee == 0.0
        settle = m.settle_long if side == "long" else m.settle_short
        cash_free = 0.0 if side == "long" else 1_000_000.0
        cash, net_pct, gross_pct, _ = settle(cash_free, 1_000_000.0, units, entry, exit_, TradeCostBreakdown())
        # 1 pip on 1.1000 ≈ 0.0091% of notional
        assert net_pct == pytest.approx(-0.0001 / entry * 100, rel=1e-6)
        assert cash == pytest.approx(1_000_000.0 * (1 + net_pct / 100))


def test_swap_days_counts_calendar_days():
    assert swap_days("2026-01-05", "2026-01-06") == 1  # Mon → Tue
    assert swap_days("2026-01-09", "2026-01-12") == 3  # Fri → Mon covers the weekend
    assert swap_days("2026-01-05", "2026-01-05") == 0


def test_apply_swap_adds_carry_by_side_and_compounds_equity():
    idx = pd.date_range("2026-01-01", periods=40, freq="D", tz="UTC")
    equity = pd.Series(100.0, index=idx)
    equity.loc[idx >= idx[10]] = 101.0  # trade 1 +1%
    equity.loc[idx >= idx[30]] = 101.0 * 0.99  # trade 2 -1%
    trades = pd.DataFrame(
        {
            "entry_time": [idx[0], idx[20]],
            "exit_time": [idx[10], idx[30]],
            "side": ["long", "short"],
            "pnl_pct": [1.0, -1.0],
        }
    )
    out, eq = apply_swap(trades, equity, carry_long_pct=3.65, carry_short_pct=-7.3)
    # 10 days × 3.65%/365 = +0.1%, 10 days × -7.3%/365 = -0.2%
    assert out["swap_pct"].tolist() == pytest.approx([0.1, -0.2])
    assert out["pnl_pct"].tolist() == pytest.approx([1.1, -1.2])
    assert eq.iloc[0] == pytest.approx(100.0)
    assert eq.iloc[15] == pytest.approx(101.1)
    assert eq.iloc[-1] == pytest.approx(100.0 * 1.011 * 0.988)


def test_clean_fx_ohlc_fixes_inconsistent_bars_and_drops_weekends():
    idx = pd.DatetimeIndex(["2026-01-09", "2026-01-10", "2026-01-12"], tz="UTC")  # Fri, Sat, Mon
    df = pd.DataFrame(
        {
            "open": [150.0, 150.5, 151.0],
            "high": [149.9, 150.5, 152.0],  # Friday high below open
            "low": [149.0, 150.5, 151.5],  # Monday low above open
            "close": [150.5, 150.5, 151.8],
            "volume": [0, 0, 0],
        },
        index=idx,
    )
    out, changed = clean_fx_ohlc(df)
    assert changed == 2
    assert list(out.index.dayofweek) == [4, 0]
    assert out.iloc[0]["high"] == 150.5
    assert out.iloc[1]["low"] == 151.0


def test_run_fx_backtest_on_synthetic_trend_trades_both_sides():
    rng = np.random.default_rng(0)
    n = 900
    idx = pd.bdate_range("2020-01-01", periods=n, tz="UTC")
    # Alternating up and down trends so MACD crosses in both directions.
    drift = np.sign(np.sin(np.arange(n) / 60.0)) * 0.002
    close = 100 * np.exp(np.cumsum(drift + rng.normal(0, 0.004, n)))
    open_ = np.r_[close[0], close[:-1]]
    df = pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum(open_, close) * 1.002,
            "low": np.minimum(open_, close) * 0.998,
            "close": close,
            "volume": 0.0,
        },
        index=idx,
    )
    df_ind = IndicatorEngine(timezone="UTC").compute(df)
    spec = {"pip_size": 0.01, "spread_pips": 0.5, "slippage_pips": 0.2, "carry_long_pct": 2.0, "carry_short_pct": -2.5}
    res = run_fx_backtest(
        "TEST=X", "macd_cross", df_ind, spec, long_only=False, initial_cash=1_000_000, warmup_bars=250
    )
    trades = res["trades"]
    assert set(trades["side"]) == {"long", "short"}
    # Spread makes the result worse than the cost-free run of the same signals.
    free = run_fx_backtest(
        "TEST=X", "macd_cross", df_ind, spec, long_only=False, initial_cash=1_000_000, warmup_bars=250,
        cost_model=FxCostModel(pip_size=0.01, spread_pips=0.0),
    )
    assert len(free["trades"]) == len(trades)
    assert res["equity"].iloc[-1] < free["equity"].iloc[-1]
    long_swap = res["trades_swap"].query("side == 'long'")["swap_pct"]
    short_swap = res["trades_swap"].query("side == 'short'")["swap_pct"]
    assert (long_swap >= 0).all() and (short_swap <= 0).all()
