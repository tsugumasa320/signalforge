"""組み合わせとパラメータ調整の検証（signalforge.research.combo_search の事前登録どおり）。

  uv run python scripts/verify_combo_search.py --part combos
  uv run python scripts/verify_combo_search.py --part bnf --lo 0 --hi 48
  uv run python scripts/verify_combo_search.py --part bnf --lo 48 --hi 96
  uv run python scripts/verify_combo_search.py --part low
  uv run python scripts/verify_combo_search.py --part final
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from signalforge.research import combo_search as cs
from signalforge.research import index_anomalies as ia
from signalforge.research import izanami_report as iz
from signalforge.research import xsec_batch as xb

OUT = ROOT / "out" / "combo"
PUBLISHED = ROOT / "data" / "published" / "combo_search_verification.json"
S1, S2 = xb.SLIPPAGES


def log(m: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {m}", flush=True)


def setup():
    from signalforge.research import bnf_kairi_flat as base

    raw = base.load_all_ohlcv()
    stocks = xb.common_stock_tickers(ROOT / "config/forward/universe.json")
    frames = {}
    for t in list(raw):
        f = raw.pop(t)
        if stocks is None or t in stocks or t == "7203.T":
            frames[t] = base.add_features(f)[["open", "high", "low", "close", "volume", "turnover_20"]]
    cal = frames["7203.T"].index
    cal = cal[cal >= pd.Timestamp("2013-06-01")]
    members = base.build_pit_members(frames, cal, n=300)
    p = xb.Panel(frames, cal, members)
    frames.clear()
    si = int(np.searchsorted(cal.values, np.datetime64(pd.Timestamp(xb.START))))
    b = ia.load_1321()
    ret, up = cs.bench_on(p, b)
    bench_eq = xb.INITIAL_CASH * b["close"] / b["close"].iloc[0]
    return p, si, ret, up, bench_eq


def bench_metrics(bench_eq):
    return cs.evaluate(bench_eq)


def part_combos(p, si, ret, up, bench_eq):
    res = {}
    for slip in (S1, S2):
        bs = 0.0002 if slip == S1 else 0.0004
        bench = bench_eq * 1.0  # 1321 は買い持ちなのでコストは初回のみ（無視できる）
        bnf, tb = cs.run_bnf(p, si, cs.BASE_BNF, slippage=slip, sweep=(ret, up, False))
        bnfs, tbs = cs.run_bnf(p, si, cs.BASE_BNF, slippage=slip, sweep=(ret * 1.0, up, True))
        low, tl = cs.run_low(p, si, (100, 5, False), slippage=slip, sweep=(ret, up, False))
        curves = {
            "K1_bnf_sweep": (bnfs, tbs),
            "K2_bnf_1321_half": (cs.blend([bnf, bench], [0.5, 0.5], cost=bs), None),
            "K3_bnf_low_half": (cs.blend([bnf, low], [0.5, 0.5], cost=slip), None),
            "K4_bnf_low_1321": (cs.blend([bnf, low, bench], [1 / 3, 1 / 3, 1 / 3], cost=slip), None),
            "K5_bnfsweep_low": (cs.blend([bnfs, low], [0.5, 0.5], cost=slip), None),
            "BNF_base": (bnf, tb),
            "LOW_base": (low, tl),
        }
        for k, (eq, tr) in curves.items():
            res.setdefault(k, {})[str(slip)] = cs.evaluate(eq, tr)
            if slip == S1:
                res[k]["monthly_equity"] = iz.monthly_equity(eq)
        if slip == S1:
            # 上位3銘柄を除いた年率（個別株を含む組み合わせ）
            ex_b = {p.col[t] for t in cs.top3_tickers(tb)}
            ex_l = {p.col[t] for t in cs.top3_tickers(tl)}
            ex_bs = {p.col[t] for t in cs.top3_tickers(tbs)}
            bnf_x, _ = cs.run_bnf(p, si, cs.BASE_BNF, slippage=slip, sweep=(ret, up, False), exclude=ex_b)
            bnfs_x, _ = cs.run_bnf(p, si, cs.BASE_BNF, slippage=slip, sweep=(ret, up, True), exclude=ex_bs)
            low_x, _ = cs.run_low(p, si, (100, 5, False), slippage=slip, sweep=(ret, up, False), exclude=ex_l)
            exc = {
                "K1_bnf_sweep": bnfs_x,
                "K2_bnf_1321_half": cs.blend([bnf_x, bench], [0.5, 0.5], cost=bs),
                "K3_bnf_low_half": cs.blend([bnf_x, low_x], [0.5, 0.5], cost=slip),
                "K4_bnf_low_1321": cs.blend([bnf_x, low_x, bench], [1 / 3, 1 / 3, 1 / 3], cost=slip),
                "K5_bnfsweep_low": cs.blend([bnfs_x, low_x], [0.5, 0.5], cost=slip),
                "BNF_base": bnf_x,
                "LOW_base": low_x,
            }
            for k, e in exc.items():
                res[k]["ex_top3_cagr_pct"] = round(float(ia._cagr(e)), 2)
    return res


def part_grid(p, si, ret, up, which, lo, hi):
    grid = cs.BNF_GRID if which == "bnf" else cs.LOW_GRID
    run = cs.run_bnf if which == "bnf" else cs.run_low
    out = []
    for params in grid[lo:hi]:
        eq, tr = run(p, si, params, slippage=S1, sweep=(ret, up, True))
        out.append({"params": list(params), **cs.evaluate(eq, tr)})
    return out


def part_final(p, si, ret, up, bench_eq):
    bm = bench_metrics(bench_eq)
    combos = json.loads((OUT / "combos.json").read_text())
    bnf_grid = []
    for f in sorted(OUT.glob("bnf_*.json")):
        bnf_grid += json.loads(f.read_text())
    low_grid = json.loads((OUT / "low.json").read_text())
    rows, gate_rows, curves = [], {}, {}
    for k, v in combos.items():
        m, m2 = v[str(S1)], v[str(S2)]
        rows.append({"strategy": k, **m, "ex_top3_cagr_pct": v["ex_top3_cagr_pct"]})
        gate_rows[k] = cs.gates(m, m2, bm, v["ex_top3_cagr_pct"])
        curves[k] = v["monthly_equity"]
    k1_h2 = combos["K1_bnf_sweep"][str(S1)]["second_half_sharpe"]
    selected = {}
    for which, grid, run, label in (("bnf", bnf_grid, cs.run_bnf, cs.label_bnf), ("low", low_grid, cs.run_low, cs.label_low)):
        best = max(grid, key=lambda r: r["first_half_sharpe"])
        params = tuple(best["params"])
        eq, tr = run(p, si, params, slippage=S1, sweep=(ret, up, True))
        eq2, _ = run(p, si, params, slippage=S2, sweep=(ret, up, True))
        ex = {p.col[t] for t in cs.top3_tickers(tr)}
        eqx, _ = run(p, si, params, slippage=S1, sweep=(ret, up, True), exclude=ex)
        m, m2 = cs.evaluate(eq, tr), cs.evaluate(eq2)
        exc = round(float(ia._cagr(eqx)), 2)
        g = cs.gates(m, m2, bm, exc)
        g["gates"]["6_second_half_sharpe_ge_K1"] = bool(m["second_half_sharpe"] >= k1_h2)
        g["passed"] = bool(all(g["gates"].values()))
        name = f"T_{which}_tuned"
        rows.append({"strategy": name, "params": label(params), **m, "ex_top3_cagr_pct": exc})
        gate_rows[name] = g
        curves[name] = iz.monthly_equity(eq)
        h2 = sorted(r["second_half_sharpe"] for r in grid)
        h2_rank = sum(1 for r in grid if r["second_half_sharpe"] > m["second_half_sharpe"]) + 1
        selected[which] = {
            "params": label(params),
            "grid_size": len(grid),
            "second_half_sharpe_rank": h2_rank,
            "grid_second_half_sharpe_median": round(float(np.median(h2)), 3),
            "grid_share_beating_1321_second_half": round(sum(1 for r in grid if r["second_half_cagr_pct"] > bm["second_half_cagr_pct"]) / len(grid), 3),
            "grid_first_vs_second_half_sharpe_corr": round(float(np.corrcoef([r["first_half_sharpe"] for r in grid], [r["second_half_sharpe"] for r in grid])[0, 1]), 3),
        }
    curves["1321_buy_hold"] = iz.monthly_equity(bench_eq)
    return {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "benchmark": {"strategy": "1321_buy_hold", **bm},
        "results": rows,
        "gates": gate_rows,
        "tuning": selected,
        "grids": {"bnf": [{**r, "label": cs.label_bnf(tuple(r["params"]))} for r in bnf_grid],
                  "low": [{**r, "label": cs.label_low(tuple(r["params"]))} for r in low_grid]},
        "monthly_equity": curves,
        "method": {"doc": cs.__doc__, "slippage": [S1, S2], "split": "2021-01-01"},
        "disclaimer": "本検証は研究目的で、投資助言ではありません。",
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", choices=("combos", "bnf", "low", "final"), required=True)
    ap.add_argument("--lo", type=int, default=0)
    ap.add_argument("--hi", type=int, default=10**6)
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    p, si, ret, up, bench_eq = setup()
    log("panel ready")
    if a.part == "combos":
        (OUT / "combos.json").write_text(json.dumps(part_combos(p, si, ret, up, bench_eq), default=ia._json_default))
    elif a.part == "bnf":
        (OUT / f"bnf_{a.lo:03d}.json").write_text(json.dumps(part_grid(p, si, ret, up, "bnf", a.lo, a.hi), default=ia._json_default))
    elif a.part == "low":
        (OUT / "low.json").write_text(json.dumps(part_grid(p, si, ret, up, "low", 0, None), default=ia._json_default))
    else:
        PUBLISHED.write_text(json.dumps(part_final(p, si, ret, up, bench_eq), ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
    log(f"done {a.part}")


if __name__ == "__main__":
    main()
