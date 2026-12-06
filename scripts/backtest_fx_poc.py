"""FX PoC: run the existing swing strategies on daily currency pairs.

    uv run python scripts/backtest_fx_poc.py            # all pairs in config/fx/pairs.yaml
    uv run python scripts/backtest_fx_poc.py --pair USDJPY=X --refresh

Writes data/reports/fx/fx_poc.json and fx_poc_runs.csv.
"""

from __future__ import annotations

import argparse
import json

import pandas as pd

from signalforge.config import data_dir
from signalforge.fx.backtest import flatten_runs, run_poc


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pair", action="append", help="yfinance ticker, e.g. USDJPY=X (repeatable)")
    ap.add_argument("--refresh", action="store_true", help="re-download bars instead of using the cache")
    args = ap.parse_args()

    report = run_poc(args.pair, refresh=args.refresh)
    out_dir = data_dir() / "reports" / "fx"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "fx_poc.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    table = flatten_runs(report)
    table.to_csv(out_dir / "fx_poc_runs.csv", index=False)

    pd.set_option("display.width", 220)
    pd.set_option("display.max_columns", 40)
    for ticker, p in report["pairs"].items():
        print(f"\n== {p['label']}  data={p['data']}  buy&hold={p['buy_and_hold']}")
    cols = [
        "pair", "strategy", "sides",
        "no_cost.pf", "spread_only.pf", "spread_and_swap.trades", "spread_and_swap.pf",
        "spread_and_swap.cagr", "spread_and_swap.mdd", "win_rate", "sharpe",
    ] + [c for c in table.columns if c.startswith("pf_")]
    print(table[cols].to_string(index=False))
    print(f"\nwrote {out_dir / 'fx_poc.json'}")


if __name__ == "__main__":
    main()
