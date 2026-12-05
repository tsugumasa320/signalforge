"""Tests for the 1321 anomaly verifier (synthetic OHLC, no network)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from signalforge.research import index_anomalies as ia


def _ohlc(n: int = 900, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2015-07-09", periods=n)
    on = rng.normal(0.0005, 0.008, n)
    intra = rng.normal(0.0, 0.008, n)
    close = np.empty(n)
    open_ = np.empty(n)
    prev = 1000.0
    for i in range(n):
        open_[i] = prev * (1 + on[i])
        close[i] = open_[i] * (1 + intra[i])
        prev = close[i]
    return pd.DataFrame(
        {"open": open_, "high": np.maximum(open_, close) * 1.002, "low": np.minimum(open_, close) * 0.998, "close": close},
        index=idx,
    )


def test_buy_hold_tracks_close_to_close():
    df = _ohlc()
    eq = ia.simulate(df, ia.exposures(df, "V1_buy_hold"), slippage=0.0)
    assert eq.iloc[-1] / eq.iloc[0] == pytest.approx(df["close"].iloc[-1] / df["close"].iloc[0], rel=1e-9)


def test_overnight_only_compounds_gaps():
    df = _ohlc()
    eq = ia.simulate(df, ia.exposures(df, "V2_overnight"), slippage=0.0)
    gaps = (df["open"] / df["close"].shift(1)).iloc[1:].prod()
    assert eq.iloc[-1] / eq.iloc[0] == pytest.approx(gaps, rel=1e-9)


def test_turn_of_month_holds_about_five_sessions_per_month():
    df = _ohlc()
    exp = ia.exposures(df, "V4_turn_of_month")
    per_month = pd.Series(exp.e_id, index=df.index).groupby(df.index.to_period("M")).sum().iloc[1:-1]
    assert per_month.between(4, 6).all()


def test_vol_managed_is_capped_and_lagged():
    df = _ohlc()
    exp = ia.exposures(df, "V5_vol_managed")
    assert exp.e_id.max() <= ia.MAX_LEVERAGE + 1e-12
    assert exp.e_id[: ia.VOL_WINDOW + 1].max() == 0.0  # no weight before the window fills (and one-bar lag)


@pytest.mark.parametrize("variant", ia.VARIANTS)
def test_no_lookahead(variant):
    df = _ohlc()
    cut = df.index[600]
    eq1 = ia.simulate(df, ia.exposures(df, variant), slippage=0.0002)
    shocked = df.copy()
    shocked.loc[shocked.index > cut] *= 1.7
    eq2 = ia.simulate(shocked, ia.exposures(shocked, variant), slippage=0.0002)
    pd.testing.assert_series_equal(eq1.loc[:cut], eq2.loc[:cut])


def test_run_has_gates_for_each_candidate():
    doc = ia.run(_ohlc(), split="2017-01-01")
    assert set(doc["gates"]) == set(ia.VARIANTS[1:])
    assert len(doc["results"]) == len(ia.VARIANTS) * len(ia.SLIPPAGE_GRID)


def test_metrics_always_include_sharpe_and_profit_factor():
    df = _ohlc()
    eq = ia.simulate(df, ia.exposures(df, "V1_buy_hold"), slippage=0.0)
    m = ia.metrics(eq, df.index[400])
    assert "sharpe" in m and "profit_factor_daily" in m and m["profit_factor_daily"] > 0


def test_trade_stats_profit_factor():
    s = ia.trade_stats([100.0, -50.0, 50.0, -25.0])
    assert s["profit_factor"] == 2.0 and s["trades"] == 4 and s["win_rate"] == 0.5
    assert s["avg_win_loss_ratio"] == 2.0
    assert ia.trade_stats([10.0])["profit_factor"] is None
