"""FX trend / carry portfolio: rate timing, signals, vol targeting, P&L accounting."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from signalforge.fx.portfolio import (
    MarketData,
    PortfolioSettings,
    carry_cross_section,
    carry_with_trend,
    rebalance_positions,
    simulate,
    target_weights,
    tsmom,
    vol_target_weights,
)
from signalforge.fx.rates import daily_rates, parse_bis_csv


def _market(n: int = 600, seed: int = 0, diff: dict[str, float] | None = None) -> MarketData:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-01-01", periods=n, tz="UTC")
    cols = ["AAA", "BBB", "CCC", "DDD"]
    rets = rng.normal(0, 0.006, (n, len(cols)))
    px = pd.DataFrame(100 * np.exp(np.cumsum(rets, axis=0)), index=idx, columns=cols)
    d = diff or {"AAA": 4.0, "BBB": 2.0, "CCC": 0.5, "DDD": -1.0}
    rate = pd.DataFrame({c: d[c] for c in cols}, index=idx)
    cost = pd.DataFrame(0.0, index=idx, columns=cols)
    return MarketData(closes=px, rate_diff_pct=rate, one_way_cost_pct=cost)


def test_parse_bis_csv_and_monthly_value_is_used_only_from_next_month():
    text = (
        "FREQ,REF_AREA,TIME_PERIOD,OBS_VALUE\n"
        "M,US,2024-01,5.0\nM,US,2024-02,4.0\nM,JP,2024-01,\nM,JP,2024-02,0.1\n"
    )
    monthly = parse_bis_csv(text)
    assert list(monthly.index) == [pd.Timestamp("2024-01-01"), pd.Timestamp("2024-02-01")]
    idx = pd.DatetimeIndex(["2024-01-31", "2024-02-01", "2024-02-29", "2024-03-01"], tz="UTC")
    daily = daily_rates(monthly, idx)
    # January's end-of-month 5.0 is not known on January 31 itself.
    assert daily["US"].tolist() == [0.0, 5.0, 5.0, 4.0]
    # A missing JP value at the start counts as 0.
    assert daily["JP"].tolist() == [0.0, 0.0, 0.0, 0.1]


def test_rebalance_positions_are_last_bar_of_each_month():
    idx = pd.DatetimeIndex(["2024-01-30", "2024-01-31", "2024-02-01", "2024-02-29", "2024-03-01"], tz="UTC")
    assert rebalance_positions(idx, "M") == [1, 3, 4]


def test_carry_signals_rank_by_rate_differential():
    data = _market()
    ls = carry_cross_section(1)(data, 300)
    assert ls.to_dict() == {"AAA": 1.0, "BBB": 0.0, "CCC": 0.0, "DDD": -1.0}
    lo = carry_cross_section(4, long_only=True)(data, 300)
    # A pair with a negative differential is never held long for carry.
    assert lo.to_dict() == {"AAA": 1.0, "BBB": 1.0, "CCC": 1.0, "DDD": 0.0}


def test_carry_with_trend_drops_pairs_in_a_downtrend():
    data = _market()
    px = data.closes.copy()
    px["AAA"] = np.linspace(200, 100, len(px))  # steady fall
    px["BBB"] = np.linspace(100, 200, len(px))  # steady rise
    data = MarketData(px, data.rate_diff_pct, data.one_way_cost_pct)
    sig = carry_with_trend(data, 400)
    assert sig["AAA"] == 0.0 and sig["BBB"] == 1.0


def test_tsmom_uses_only_past_prices():
    data = _market()
    pos = 300
    before = tsmom(63)(data, pos)
    future = data.closes.copy()
    future.iloc[pos + 1 :] *= 5.0  # a huge move after the decision must not matter
    after = tsmom(63)(MarketData(future, data.rate_diff_pct, data.one_way_cost_pct), pos)
    pd.testing.assert_series_equal(before, after)


def test_vol_target_weights_hit_the_target_on_past_data():
    data = _market(n=800, seed=3)
    s = PortfolioSettings(target_vol=0.10, max_gross_leverage=50.0)
    pos = 700
    w = vol_target_weights(pd.Series(1.0, index=data.closes.columns), data.returns, pos, s)
    hist = data.returns.iloc[pos - s.cov_lookback_days + 1 : pos + 1]
    realized = float(np.sqrt(w.to_numpy() @ (hist.cov().to_numpy() * 252) @ w.to_numpy()))
    assert realized == pytest.approx(0.10, rel=1e-6)


def test_vol_target_weights_respect_the_leverage_cap():
    data = _market(n=800, seed=3)
    s = PortfolioSettings(target_vol=0.50, max_gross_leverage=2.0)
    w = vol_target_weights(pd.Series(1.0, index=data.closes.columns), data.returns, 700, s)
    assert w.abs().sum() == pytest.approx(2.0)


def test_simulate_accounts_for_lag_carry_markup_and_costs():
    idx = pd.DatetimeIndex(["2024-01-04", "2024-01-05", "2024-01-08", "2024-01-09"], tz="UTC")  # Thu..Tue
    px = pd.DataFrame({"AAA": [100.0, 100.0, 101.0, 101.0]}, index=idx)
    rate = pd.DataFrame({"AAA": [3.65] * 4}, index=idx)
    cost = pd.DataFrame({"AAA": [0.001] * 4}, index=idx)
    data = MarketData(px, rate, cost)
    decided = pd.DataFrame({"AAA": [2.0]}, index=[idx[0]])
    s = PortfolioSettings(swap_markup_pct=0.365, exec_lag=1)
    out = simulate(data, decided, s)
    assert out["gross_leverage"].tolist() == [0.0, 2.0, 2.0, 2.0]
    # Entry cost on the first held bar only: 2.0 turnover × 0.1%.
    assert out["cost"].tolist() == pytest.approx([0.0, -0.002, 0.0, 0.0])
    # Fri → Mon holds 3 days of swap: 2.0 × 3.65% × 3/365.
    assert out["carry"].iloc[2] == pytest.approx(2.0 * 0.0365 * 3 / 365)
    assert out["markup"].iloc[2] == pytest.approx(-2.0 * 0.00365 * 3 / 365)
    # Price: +1% on Monday at 2x.
    assert out["price"].iloc[2] == pytest.approx(0.02)


def test_trend_plus_carry_mix_is_rescaled_to_target():
    data = _market(n=800, seed=5)
    s = PortfolioSettings(target_vol=0.10, max_gross_leverage=50.0)
    decided = target_weights(data, [(0.5, tsmom(63)), (0.5, carry_cross_section(1))], s)
    last = decided.iloc[-1]
    pos = len(data.closes) - 1
    hist = data.returns.iloc[pos - s.cov_lookback_days + 1 : pos + 1]
    realized = float(np.sqrt(last.to_numpy() @ (hist.cov().to_numpy() * 252) @ last.to_numpy()))
    assert realized == pytest.approx(0.10, rel=1e-6)
