"""Multi-pair FX portfolios: time-series trend, carry, and their combination.

Positions are currency pairs held as fractions of account equity (weights).
At each rebalance close the strategy sets a signal per pair, the weights are
scaled so that the portfolio's estimated volatility hits a target, and they
are held until the next rebalance.

Daily return on bar j (weights w set at least ``exec_lag`` bars earlier):

    sum_i w_i * price_return_i
  + sum_i w_i * rate_diff_i * days / 365          (swap: foreign rate - JPY rate)
  - sum_i |w_i| * swap_markup * days / 365        (what the broker keeps)
  - sum_i |w_i - w_i,prev| * one_way_cost_i       (half spread + slippage)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import numpy as np
import pandas as pd

from signalforge.fx.backtest import load_fx_config, load_pair_bars
from signalforge.fx.rates import daily_rates, fetch_policy_rates

TRADING_DAYS = 252


@dataclass(frozen=True)
class PortfolioSettings:
    target_vol: float = 0.10
    max_gross_leverage: float = 5.0
    vol_lookback_days: int = 60
    cov_lookback_days: int = 252
    swap_markup_pct: float = 0.5
    cost_multiplier: float = 1.0
    exec_lag: int = 1
    rebalance: str = "M"  # "M" month end, "W" week end

    @classmethod
    def from_config(cls, cfg: dict[str, Any]) -> PortfolioSettings:
        keys = ("target_vol", "max_gross_leverage", "vol_lookback_days", "cov_lookback_days", "swap_markup_pct")
        return cls(**{k: type(getattr(cls, k))(cfg[k]) for k in keys if k in cfg})


@dataclass
class MarketData:
    closes: pd.DataFrame  # pair closes, columns = tickers
    rate_diff_pct: pd.DataFrame  # base policy rate - quote policy rate, known on that day (% per year)
    one_way_cost_pct: pd.DataFrame  # half spread + slippage as a fraction of price

    @property
    def returns(self) -> pd.DataFrame:
        return self.closes.pct_change().fillna(0.0)

    @property
    def days(self) -> pd.Series:
        d = self.closes.index.to_series().diff().dt.days.fillna(1).clip(lower=1)
        return d.astype(float)


def load_market_data(universe: str = "jpy_crosses", *, refresh: bool = False) -> MarketData:
    """Closes, rate differentials and costs for one universe in config/fx/pairs.yaml."""
    fx_cfg = load_fx_config()
    pcfg = fx_cfg["portfolio"]
    members: dict[str, list[str]] = pcfg["universes"][universe]
    pairs = fx_cfg["pairs"]

    closes = {}
    for ticker in members:
        bars, _ = load_pair_bars(ticker, refresh=refresh)
        closes[ticker] = bars["close"]
    px = pd.DataFrame(closes).sort_index().ffill(limit=3).dropna()
    start = pd.Timestamp(pcfg.get("start", "2008-01-01"), tz=px.index.tz) - pd.Timedelta(days=400)
    px = px[px.index >= start]

    areas = sorted({a for pair in members.values() for a in pair})
    rates = daily_rates(fetch_policy_rates(areas, refresh=refresh), px.index)
    diff = pd.DataFrame({t: rates[base] - rates[quote] for t, (base, quote) in members.items()}, index=px.index)

    cost = pd.DataFrame(
        {
            t: float(pairs[t]["pip_size"]) * (float(pairs[t]["spread_pips"]) / 2 + float(pairs[t]["slippage_pips"])) / px[t]
            for t in members
        }
    )
    return MarketData(closes=px, rate_diff_pct=diff, one_way_cost_pct=cost)


# --- signals ---------------------------------------------------------------
# Each takes (data, bar position of the rebalance close) and returns a signal
# per pair in [-1, 1], using only information up to and including that close.
SignalFn = Callable[[MarketData, int], pd.Series]


def _momentum(data: MarketData, pos: int, lookback: int) -> pd.Series:
    if pos - lookback < 0:
        return pd.Series(np.nan, index=data.closes.columns)
    return data.closes.iloc[pos] / data.closes.iloc[pos - lookback] - 1


def tsmom(lookback: int) -> SignalFn:
    def fn(data: MarketData, pos: int) -> pd.Series:
        return np.sign(_momentum(data, pos, lookback)).fillna(0.0)

    return fn


def tsmom_blend(data: MarketData, pos: int) -> pd.Series:
    sigs = [np.sign(_momentum(data, pos, lb)).fillna(0.0) for lb in (21, 63, 252)]
    return sum(sigs) / len(sigs)


def carry_cross_section(n: int = 3, *, long_only: bool = False) -> SignalFn:
    def fn(data: MarketData, pos: int) -> pd.Series:
        diff = data.rate_diff_pct.iloc[pos]
        ranked = diff.sort_values()
        sig = pd.Series(0.0, index=diff.index)
        top = ranked.index[-n:]
        sig[top] = 1.0
        if long_only:
            sig[diff <= 0] = 0.0  # never pay swap to hold a "carry" long
        else:
            sig[ranked.index[:n]] = -1.0
        return sig

    return fn


def carry_with_trend(data: MarketData, pos: int) -> pd.Series:
    carry = carry_cross_section(3, long_only=True)(data, pos)
    trend = tsmom_blend(data, pos)
    return carry.where(trend > 0, 0.0)


def basket_long(data: MarketData, pos: int) -> pd.Series:
    return pd.Series(1.0, index=data.closes.columns)


# --- weights and simulation -------------------------------------------------
def rebalance_positions(index: pd.DatetimeIndex, freq: str) -> list[int]:
    """Bar positions of the last trading day in each month ("M") or week ("W")."""
    naive = index.tz_convert(None) if index.tz is not None else index
    key = naive.to_period("M" if freq == "M" else "W")
    s = pd.Series(np.arange(len(index)), index=key)
    return s.groupby(level=0).max().tolist()


def vol_target_weights(
    signal: pd.Series, returns: pd.DataFrame, pos: int, s: PortfolioSettings
) -> pd.Series:
    """Inverse-volatility weights scaled to the portfolio volatility target."""
    hist_vol = returns.iloc[max(0, pos - s.vol_lookback_days + 1) : pos + 1]
    hist_cov = returns.iloc[max(0, pos - s.cov_lookback_days + 1) : pos + 1]
    if len(hist_cov) < s.cov_lookback_days // 2 or signal.abs().sum() == 0:
        return pd.Series(0.0, index=signal.index)
    vol = hist_vol.std() * np.sqrt(TRADING_DAYS)
    raw = (signal / vol.replace(0, np.nan)).fillna(0.0)
    cov = hist_cov.cov().to_numpy() * TRADING_DAYS
    w = raw.to_numpy()
    port_vol = float(np.sqrt(max(w @ cov @ w, 0.0)))
    if port_vol <= 0:
        return pd.Series(0.0, index=signal.index)
    scaled = raw * (s.target_vol / port_vol)
    gross = scaled.abs().sum()
    if gross > s.max_gross_leverage:
        scaled *= s.max_gross_leverage / gross
    return scaled


def target_weights(
    data: MarketData, signal_fn: SignalFn | list[tuple[float, SignalFn]], s: PortfolioSettings
) -> pd.DataFrame:
    """Weights decided at each rebalance close (rows only on rebalance bars).

    A list of (share, signal_fn) builds each sleeve at the target volatility,
    mixes them by share, then rescales the mix to the target again.
    """
    returns = data.returns
    rows = {}
    for pos in rebalance_positions(data.closes.index, s.rebalance):
        if isinstance(signal_fn, list):
            mix = sum(share * vol_target_weights(fn(data, pos), returns, pos, s) for share, fn in signal_fn)
            w = _rescale_to_target(mix, returns, pos, s)
        else:
            w = vol_target_weights(signal_fn(data, pos), returns, pos, s)
        rows[data.closes.index[pos]] = w
    return pd.DataFrame(rows).T.reindex(columns=data.closes.columns)


def _rescale_to_target(w: pd.Series, returns: pd.DataFrame, pos: int, s: PortfolioSettings) -> pd.Series:
    hist = returns.iloc[max(0, pos - s.cov_lookback_days + 1) : pos + 1]
    if w.abs().sum() == 0 or len(hist) < 2:
        return w
    cov = hist.cov().to_numpy() * TRADING_DAYS
    port_vol = float(np.sqrt(max(w.to_numpy() @ cov @ w.to_numpy(), 0.0)))
    out = w * (s.target_vol / port_vol) if port_vol > 0 else w
    gross = out.abs().sum()
    if gross > s.max_gross_leverage:
        out *= s.max_gross_leverage / gross
    return out


def simulate(data: MarketData, decided: pd.DataFrame, s: PortfolioSettings) -> pd.DataFrame:
    """Daily P&L components for weights decided on rebalance closes."""
    idx = data.closes.index
    held = decided.reindex(idx).ffill().fillna(0.0).shift(s.exec_lag).fillna(0.0)
    years = data.days / 365.0
    price = (held * data.returns).sum(axis=1)
    carry = (held * data.rate_diff_pct / 100.0).sum(axis=1) * years
    markup = held.abs().sum(axis=1) * (s.swap_markup_pct / 100.0) * years
    turnover = held.diff().abs().fillna(held.abs())
    cost = (turnover * data.one_way_cost_pct * s.cost_multiplier).sum(axis=1)
    out = pd.DataFrame(
        {
            "price": price,
            "carry": carry,
            "markup": -markup,
            "cost": -cost,
            "gross_leverage": held.abs().sum(axis=1),
            "net_long": held.sum(axis=1),
            "turnover": turnover.sum(axis=1),
        }
    )
    out["ret"] = out["price"] + out["carry"] + out["markup"] + out["cost"]
    out["equity"] = (1.0 + out["ret"]).cumprod()
    return out


# --- metrics -----------------------------------------------------------------
def performance(daily: pd.DataFrame) -> dict[str, Any]:
    ret = daily["ret"]
    eq = (1.0 + ret).cumprod()
    years = (ret.index[-1] - ret.index[0]).days / 365.25
    if years <= 0 or len(ret) < 20:
        return {}
    cagr = float(eq.iloc[-1] ** (1 / years) - 1)
    vol = float(ret.std() * np.sqrt(TRADING_DAYS))
    dd = eq / eq.cummax() - 1
    naive = ret.index.tz_convert(None) if ret.index.tz is not None else ret.index
    monthly = (1 + ret.set_axis(naive)).groupby(naive.to_period("M")).prod() - 1
    ann = lambda col: float(daily[col].sum() / years) * 100  # noqa: E731
    return {
        "cagr_pct": round(cagr * 100, 2),
        "vol_pct": round(vol * 100, 2),
        "sharpe": round(float(ret.mean() / ret.std() * np.sqrt(TRADING_DAYS)) if ret.std() > 0 else 0.0, 2),
        "max_drawdown_pct": round(float(dd.min()) * 100, 1),
        "worst_month_pct": round(float(monthly.min()) * 100, 1),
        "calmar": round(cagr / abs(float(dd.min())), 2) if dd.min() < 0 else None,
        "avg_gross_leverage": round(float(daily["gross_leverage"].mean()), 2),
        "avg_net_long": round(float(daily["net_long"].mean()), 2),
        "turnover_per_year": round(float(daily["turnover"].sum() / years), 1),
        "price_pct_per_year": round(ann("price"), 2),
        "carry_pct_per_year": round(ann("carry"), 2),
        "markup_pct_per_year": round(ann("markup"), 2),
        "cost_pct_per_year": round(ann("cost"), 2),
    }


PERIODS = [("2008-01-01", "2016-01-01"), ("2016-01-01", "2022-01-01"), ("2022-01-01", "2027-01-01")]


def by_period(daily: pd.DataFrame) -> dict[str, Any]:
    out = {}
    for start, end in PERIODS:
        tz = daily.index.tz
        sub = daily[(daily.index >= pd.Timestamp(start, tz=tz)) & (daily.index < pd.Timestamp(end, tz=tz))]
        if len(sub) > 20:
            p = performance(sub)
            out[f"{start[:4]}-{int(end[:4]) - 1}"] = {k: p[k] for k in ("cagr_pct", "sharpe", "max_drawdown_pct")}
    return out


def yearly_returns(daily: pd.DataFrame) -> dict[str, float]:
    ret = daily["ret"]
    years = ret.index.year
    return {str(y): round(float((1 + g).prod() - 1) * 100, 1) for y, g in ret.groupby(years)}


def strategy_book() -> dict[str, SignalFn | list[tuple[float, SignalFn]]]:
    return {
        "basket_long": basket_long,
        "tsmom_1m": tsmom(21),
        "tsmom_3m": tsmom(63),
        "tsmom_12m": tsmom(252),
        "tsmom_blend": tsmom_blend,
        "carry_long_top3": carry_cross_section(3, long_only=True),
        "carry_long_short": carry_cross_section(3),
        "carry_top3_trend_filter": carry_with_trend,
        "trend_plus_carry": [(0.5, tsmom_blend), (0.5, carry_cross_section(3))],
    }


def run_strategy(
    data: MarketData, name: str, fn: SignalFn | list[tuple[float, SignalFn]], s: PortfolioSettings, start: str
) -> pd.DataFrame:
    decided = target_weights(data, fn, s)
    daily = simulate(data, decided, s)
    return daily[daily.index >= pd.Timestamp(start, tz=daily.index.tz)]
