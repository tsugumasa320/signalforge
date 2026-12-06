"""FX trend-following and carry portfolios (JPY crosses and USD majors).

    uv run python scripts/backtest_fx_trend_carry.py
    uv run python scripts/backtest_fx_trend_carry.py --refresh   # re-download bars and BIS rates

Writes data/reports/fx/fx_trend_carry.json.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, replace

import pandas as pd

from signalforge.config import data_dir
from signalforge.fx.backtest import load_fx_config
from signalforge.fx.portfolio import (
    PortfolioSettings,
    by_period,
    load_market_data,
    performance,
    run_strategy,
    strategy_book,
    yearly_returns,
)

# Settings changed one at a time to see whether a result depends on them.
ROBUSTNESS = {
    "base": {},
    "cost_x3": {"cost_multiplier": 3.0},
    "swap_markup_1pct": {"swap_markup_pct": 1.0},
    "one_more_day_delay": {"exec_lag": 2},
    "weekly_rebalance": {"rebalance": "W"},
}
ROBUSTNESS_STRATEGIES = ("tsmom_12m", "tsmom_blend", "carry_long_top3", "carry_long_short", "carry_top3_trend_filter", "trend_plus_carry")


def run_universe(universe: str, base: PortfolioSettings, start: str, *, refresh: bool) -> dict:
    data = load_market_data(universe, refresh=refresh)
    book = strategy_book()

    results: dict[str, dict] = {}
    daily_ret = {}
    for name, fn in book.items():
        daily = run_strategy(data, name, fn, base, start)
        daily_ret[name] = daily["ret"]
        results[name] = {
            "base": performance(daily),
            "by_period": by_period(daily),
            "yearly_pct": yearly_returns(daily),
        }

    robustness: dict[str, dict] = {}
    for name in ROBUSTNESS_STRATEGIES:
        robustness[name] = {}
        for label, change in ROBUSTNESS.items():
            s = replace(base, **change)
            p = performance(run_strategy(data, name, book[name], s, start))
            robustness[name][label] = {k: p[k] for k in ("cagr_pct", "sharpe", "max_drawdown_pct", "cost_pct_per_year")}

    return {
        "end": str(data.closes.index[-1].date()),
        "pairs": list(data.closes.columns),
        "rate_diff_latest_pct": data.rate_diff_pct.iloc[-1].round(2).to_dict(),
        "strategies": results,
        "robustness": robustness,
        "correlation": pd.DataFrame(daily_ret).corr().round(2).to_dict(),
    }


def print_universe(name: str, rep: dict) -> None:
    results, robustness = rep["strategies"], rep["robustness"]
    print(f"\n######## {name}  ({', '.join(rep['pairs'])})  .. {rep['end']}")
    print(pd.DataFrame({k: v["base"] for k, v in results.items()}).T.to_string())
    print("\nby period (CAGR% / Sharpe / MaxDD%):")
    print(pd.DataFrame({k: {p: f"{x['cagr_pct']:>6} / {x['sharpe']:>5} / {x['max_drawdown_pct']:>6}" for p, x in v["by_period"].items()} for k, v in results.items()}).T.to_string())
    print("\nrobustness (Sharpe):")
    print(pd.DataFrame({k: {lab: x["sharpe"] for lab, x in v.items()} for k, v in robustness.items()}).T.to_string())
    corr = pd.DataFrame(rep["correlation"])
    print("\ncorrelation with basket_long / tsmom_blend / carry_long_short:")
    print(corr[["basket_long", "tsmom_blend", "carry_long_short"]].to_string())
    print("\nlatest rate diff (base - quote, %):", rep["rate_diff_latest_pct"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--universe", action="append", help="jpy_crosses / usd_majors (default: all)")
    args = ap.parse_args()

    pcfg = load_fx_config()["portfolio"]
    base = PortfolioSettings.from_config(pcfg)
    start = str(pcfg.get("start", "2008-01-01"))
    universes = args.universe or list(pcfg["universes"])

    pd.set_option("display.width", 240)
    pd.set_option("display.max_columns", 30)
    print(f"start {start}  settings={asdict(base)}")
    report = {"settings": asdict(base), "start": start, "universes": {}}
    for u in universes:
        report["universes"][u] = run_universe(u, base, start, refresh=args.refresh)
        print_universe(u, report["universes"][u])

    out_dir = data_dir() / "reports" / "fx"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "fx_trend_carry.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    print(f"\nwrote {out_dir / 'fx_trend_carry.json'}")


if __name__ == "__main__":
    main()
