"""Run the existing swing strategies on daily FX bars.

Stock-only parts of the normal pipeline are skipped: TSE entry filters,
alt-data enrichment, earnings blackout and volume-based rules (yfinance FX
bars have zero volume).
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import numpy as np
import pandas as pd

from signalforge.backtest.engine import BacktestEngine
from signalforge.backtest.metrics import compute_metrics
from signalforge.config import CONFIG_DIR, load_style_config, load_yaml
from signalforge.data.cache import ParquetCache
from signalforge.data.fetcher import MarketDataFetcher
from signalforge.fx.costs import FxCostModel, apply_swap
from signalforge.indicators.engine import IndicatorEngine
from signalforge.profiles.base import StyleProfile
from signalforge.strategies.registry import get_strategy

SWING_STRATEGIES = ("macd_cross", "ma_golden_cross", "rsi_reversal", "bb_squeeze", "ema_pullback")

# Which side settings actually change a strategy's signals.
# - ma_golden_cross: its short branch is unreachable (an earlier ``elif`` that
#   only records the audit always wins), so long_only=False still trades long only.
# - bb_squeeze: ignores long_only and always trades both sides.
# - ema_pullback: long only by construction.
STRATEGY_SIDES: dict[str, tuple[bool, ...]] = {
    "macd_cross": (False, True),
    "rsi_reversal": (False, True),
    "ma_golden_cross": (True,),
    "bb_squeeze": (False,),
    "ema_pullback": (True,),
}


def load_fx_config() -> dict[str, Any]:
    return load_yaml(CONFIG_DIR / "fx" / "pairs.yaml")


def clean_fx_ohlc(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Make each bar internally consistent: high is the bar's max, low its min.

    yfinance FX bars sometimes have a high below the open or close. Returns the
    cleaned frame and how many bars were changed.
    """
    out = df.copy()
    hi = out[["open", "high", "close"]].max(axis=1)
    lo = out[["open", "low", "close"]].min(axis=1)
    changed = int(((hi != out["high"]) | (lo != out["low"])).sum())
    out["high"] = hi
    out["low"] = lo
    # Weekend stubs: some feeds emit Saturday/Sunday bars with no movement.
    out = out[out.index.dayofweek < 5]
    return out, changed


def load_pair_bars(ticker: str, *, refresh: bool = False) -> tuple[pd.DataFrame, dict[str, Any]]:
    cache = ParquetCache()
    raw = cache.load_or_fetch(ticker, "1d", MarketDataFetcher("yfinance"), refresh=refresh)
    cleaned, changed = clean_fx_ohlc(raw)
    quality = {
        "bars": int(len(cleaned)),
        "first": str(cleaned.index.min().date()),
        "last": str(cleaned.index.max().date()),
        "bars_fixed_high_low": changed,
        "zero_volume_share": float((raw["volume"] == 0).mean()),
    }
    return cleaned, quality


def fx_strategy_cfg(strategy: str, *, long_only: bool, initial_cash: float) -> dict[str, Any]:
    cfg = load_style_config("swing")
    cfg["strategy"] = strategy
    cfg["strategy_params"] = {**cfg.get("strategy_params", {}), "long_only": long_only}
    cfg["_market"] = {
        "id": "fx",
        "timezone": "UTC",
        "earnings_blackout_days": 0,
        "currency": "JPY",
        "backtest_capital_hint": {
            "initial_cash": initial_cash,
            "max_position_pct": 1.0,
            "min_cash_reserve_pct": 0.0,
        },
    }
    return cfg


def _cagr(equity: pd.Series) -> float:
    if len(equity) < 2 or equity.iloc[0] <= 0 or equity.iloc[-1] <= 0:
        return 0.0
    years = (equity.index[-1] - equity.index[0]).days / 365.25
    if years <= 0:
        return 0.0
    return float((equity.iloc[-1] / equity.iloc[0]) ** (1 / years) - 1) * 100


def summarize(trades: pd.DataFrame, equity: pd.Series) -> dict[str, Any]:
    m = compute_metrics(trades, equity)
    out = {
        "trades": int(m["total_trades"]),
        "win_rate_pct": round(m["win_rate"] * 100, 1),
        "profit_factor": round(m["profit_factor"], 3),
        "avg_pnl_pct": round(m["avg_pnl_pct"], 3),
        "total_return_pct": round(m["total_return_pct"], 2),
        "cagr_pct": round(_cagr(equity), 2),
        "max_drawdown_pct": round(m["max_drawdown_pct"], 2),
        "sharpe": round(m["sharpe"], 3),
        "avg_hold_bars": round(m["avg_hold_bars"], 1),
    }
    if not trades.empty:
        for side in ("long", "short"):
            sub = trades[trades["side"] == side]
            out[f"{side}_trades"] = int(len(sub))
            out[f"{side}_avg_pnl_pct"] = round(float(sub["pnl_pct"].mean()), 3) if len(sub) else None
    return out


def period_slices(trades: pd.DataFrame, equity: pd.Series, bounds: list[tuple[str, str]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for start, end in bounds:
        s, e = pd.Timestamp(start, tz=equity.index.tz), pd.Timestamp(end, tz=equity.index.tz)
        eq = equity[(equity.index >= s) & (equity.index < e)]
        tr = trades[(pd.to_datetime(trades["entry_time"]) >= s) & (pd.to_datetime(trades["entry_time"]) < e)] if not trades.empty else trades
        if len(eq) < 2:
            continue
        out[f"{start[:4]}-{int(end[:4]) - 1}"] = summarize(tr, eq)
    return out


def run_fx_backtest(
    ticker: str,
    strategy: str,
    df_ind: pd.DataFrame,
    pair_spec: dict[str, Any],
    *,
    long_only: bool,
    initial_cash: float,
    warmup_bars: int,
    cost_model: FxCostModel | None = None,
) -> dict[str, Any]:
    cfg = fx_strategy_cfg(strategy, long_only=long_only, initial_cash=initial_cash)
    df = df_ind.iloc[warmup_bars:]
    profile = StyleProfile.from_config(cfg)
    strat = get_strategy(strategy, cfg)
    signals = strat.generate_signals(df)
    model = cost_model or FxCostModel.from_pair_config(pair_spec)
    engine = BacktestEngine(profile, strat, deepcopy(cfg), cost_model=model)
    result = engine.run(df, signals=signals)

    trades_swap, equity_swap = apply_swap(
        result.trades,
        result.equity_curve,
        carry_long_pct=float(pair_spec.get("carry_long_pct", 0.0)),
        carry_short_pct=float(pair_spec.get("carry_short_pct", 0.0)),
    )
    return {
        "ticker": ticker,
        "strategy": strategy,
        "long_only": long_only,
        "trades": result.trades,
        "equity": result.equity_curve,
        "trades_swap": trades_swap,
        "equity_swap": equity_swap,
    }


def buy_and_hold(df: pd.DataFrame, pair_spec: dict[str, Any], warmup_bars: int) -> dict[str, Any]:
    """Hold one long position for the whole window, with and without swap."""
    close = df["close"].iloc[warmup_bars:]
    years = (close.index[-1] - close.index[0]).days / 365.25
    price_ret = float(close.iloc[-1] / close.iloc[0] - 1) * 100
    carry = float(pair_spec.get("carry_long_pct", 0.0))
    eq = close / close.iloc[0]
    dd = float(((eq - eq.cummax()) / eq.cummax()).min() * 100)
    return {
        "price_return_pct": round(price_ret, 2),
        "price_cagr_pct": round(float((close.iloc[-1] / close.iloc[0]) ** (1 / years) - 1) * 100, 2),
        "carry_cagr_pct_assumed": carry,
        "max_drawdown_pct": round(dd, 2),
        "years": round(years, 1),
    }


def run_poc(
    tickers: list[str] | None = None,
    strategies: tuple[str, ...] = SWING_STRATEGIES,
    *,
    refresh: bool = False,
) -> dict[str, Any]:
    fx_cfg = load_fx_config()
    pairs = fx_cfg["pairs"]
    bt = fx_cfg.get("backtest", {})
    initial_cash = float(bt.get("initial_cash", 3_000_000))
    warmup = int(bt.get("warmup_bars", 250))
    tickers = tickers or list(fx_cfg.get("poc_pairs") or pairs)
    periods = [("2008-01-01", "2016-01-01"), ("2016-01-01", "2022-01-01"), ("2022-01-01", "2027-01-01")]

    report: dict[str, Any] = {"pairs": {}, "assumptions": fx_cfg}
    for ticker in tickers:
        spec = pairs[ticker]
        bars, quality = load_pair_bars(ticker, refresh=refresh)
        df_ind = IndicatorEngine(timezone="UTC").compute(bars)
        pair_out: dict[str, Any] = {
            "label": spec.get("label", ticker),
            "data": quality,
            "buy_and_hold": buy_and_hold(bars, spec, warmup),
            "runs": [],
        }
        free = FxCostModel(pip_size=float(spec["pip_size"]), spread_pips=0.0, slippage_pips=0.0)
        for strategy in strategies:
            for long_only in STRATEGY_SIDES.get(strategy, (False, True)):
                res = run_fx_backtest(
                    ticker, strategy, df_ind, spec,
                    long_only=long_only, initial_cash=initial_cash, warmup_bars=warmup,
                )
                gross = run_fx_backtest(
                    ticker, strategy, df_ind, spec,
                    long_only=long_only, initial_cash=initial_cash, warmup_bars=warmup, cost_model=free,
                )
                pair_out["runs"].append(
                    {
                        "strategy": strategy,
                        "sides": "long_only" if long_only else "long_short",
                        "no_cost": summarize(gross["trades"], gross["equity"]),
                        "spread_only": summarize(res["trades"], res["equity"]),
                        "spread_and_swap": summarize(res["trades_swap"], res["equity_swap"]),
                        "by_period": period_slices(res["trades_swap"], res["equity_swap"], periods),
                    }
                )
        report["pairs"][ticker] = pair_out
    return report


def flatten_runs(report: dict[str, Any]) -> pd.DataFrame:
    rows = []
    for ticker, p in report["pairs"].items():
        for r in p["runs"]:
            row = {"pair": p["label"], "strategy": r["strategy"], "sides": r["sides"]}
            for key in ("no_cost", "spread_only", "spread_and_swap"):
                s = r[key]
                row[f"{key}.trades"] = s["trades"]
                row[f"{key}.pf"] = s["profit_factor"]
                row[f"{key}.cagr"] = s["cagr_pct"]
                row[f"{key}.mdd"] = s["max_drawdown_pct"]
            row["win_rate"] = r["spread_and_swap"]["win_rate_pct"]
            row["sharpe"] = r["spread_and_swap"]["sharpe"]
            for label, s in r["by_period"].items():
                row[f"pf_{label}"] = s["profit_factor"]
            rows.append(row)
    df = pd.DataFrame(rows)
    return df.replace({np.inf: np.nan})
