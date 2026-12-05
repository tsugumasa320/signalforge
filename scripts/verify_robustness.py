"""ロバスト性の評価（signalforge.research.robustness の3項目：PBO・DSR・損益分岐コスト）を、1段目を通った3戦略に当てはめる。

  uv run python scripts/verify_robustness.py --target bnf
  uv run python scripts/verify_robustness.py --target duke --lo 0 --hi 18
  uv run python scripts/verify_robustness.py --target duke --lo 18 --hi 36
  uv run python scripts/verify_robustness.py --target co
  uv run python scripts/verify_robustness.py --merge

条件をずらす表（グリッド）は、その戦略が1段目を通った代表の対象銘柄で回す（事前に固定）:
BNF型＝上位300、DUKE型＝小型株、強い引けの持ち越し＝売買代金1億円以上。
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import verify_signal_test as vst

from signalforge.research import index_anomalies as ia
from signalforge.research import robustness as rb
from signalforge.research import signal_test as st

OUT = ROOT / "out" / "robust"
PUBLISHED = ROOT / "data" / "published" / "robustness_verification.json"
S1, S2 = 0.0005, 0.0010
# DSR の試行回数 N：これまでに記録した試行（一括検証20・組み合わせと調整109・資金を考えない検証156）＋このスクリプトの組み合わせ
TRIALS_BEFORE = 20 + 109 + 156
TARGETS = {
    "bnf": {"name": "BNF型（25日線乖離で逆張り）", "style": "逆張り", "universe": "U300", "grid": st.BNF_GRID, "base": st.BNF_BASE,
            "labels": ("乖離", "最大保有日数", "売りの基準線"), "fmt": lambda p: f"乖離−{round(p[0] * 100)}%・最大{p[1]}日・{p[2]}日線で売り"},
    "duke": {"name": "DUKE型（3年来高値ブレイク）", "style": "順張り", "universe": "Usmall", "grid": st.DUKE_GRID, "base": st.DUKE_BASE,
             "labels": ("高値の期間", "損切り", "売りの基準線"), "fmt": lambda p: f"{p[0]}日高値・損切り−{round(p[1] * 100)}%・{p[2]}日線割れで売り"},
    "co": {"name": "強い引けを引けで買い翌寄りで売る", "style": "寄り引け", "universe": "Uliq", "grid": st.CO_GRID, "base": st.CO_BASE,
           "labels": ("当日の上昇率", "高値引けの度合い", "出来高倍率"), "fmt": lambda p: f"+{round(p[0] * 100)}%以上・値幅の上側{round((1 - p[1]) * 100)}%・出来高{p[2]}倍"},
}


def log(m: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {m}", flush=True)


def run_one(target: str, m: st.Mats, mask: np.ndarray, params: tuple, si: int, slip: float):
    if target == "co":
        return st.run_close_to_open(m, st.co_mask(m, mask, params), start_i=si, slippage=slip)
    fn = st.bnf_param if target == "bnf" else st.duke_param
    e, x, hold, stop = fn(m, mask, params)
    return st.run_signals(m, e, x, hold, start_i=si, slippage=slip, stop=stop)


def run_target(target: str, lo: int, hi: int) -> dict:
    cfg = TARGETS[target]
    m = vst.load()
    masks = st.universe_masks(m)
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    grid_mask = masks[cfg["universe"]]
    out: dict = {"grid": []}
    for params in cfg["grid"][lo:hi]:
        t1, sret, _ = run_one(target, m, grid_mask, params, si, S1)
        t2, _, _ = run_one(target, m, grid_mask, params, si, S2)
        h1, h2 = st.half_stats(t1, m.cal), st.half_stats(t2, m.cal)
        out["grid"].append({"params": list(params), "label": cfg["fmt"](params), "is_base": tuple(params) == tuple(cfg["base"]),
                            "pnl": [round(float(x), 6) for x in sret[si:]],
                            "trades": h1["all"].get("trades"), "win_rate": h1["all"].get("win_rate"),
                            "expectancy": h1["all"].get("expectancy_pct"), "h1": h1["h1"].get("expectancy_pct"),
                            "h2": h1["h2"].get("expectancy_pct"), "profit_factor": h1["all"].get("profit_factor"),
                            "halves_2x": h2})
        log(f"{target} {params}: E={h1['all'].get('expectancy_pct')}")
    if lo == 0:  # 基本設定の対象銘柄ごとの成績・年ごと・上位1%除外
        base = tuple(cfg["base"])
        out["universes"] = {}
        for uni in st.UNIVERSES:
            t1, _, _ = run_one(target, m, masks[uni], base, si, S1)
            t2, _, _ = run_one(target, m, masks[uni], base, si, S2)
            out["universes"][uni] = {"halves": st.half_stats(t1, m.cal), "halves_2x": st.half_stats(t2, m.cal)}
            if uni == cfg["universe"]:
                rets = [t["ret"] for t in t1]
                out["base"] = {"expectancy": float(np.mean(rets)), "expectancy_2x": float(np.mean([t["ret"] for t in t2])),
                               "years": rb.year_stats(t1, m.cal), "ex_top1pct": rb.ex_top_expectancy(rets)}
    return out


def merge() -> dict:
    sig = json.loads((ROOT / "data/published/signal_test_verification.json").read_text())
    trial_sr = [r["curve_sharpe"] / np.sqrt(252) for r in sig["results"] if r.get("curve_sharpe") is not None]
    all_grids = {t: [] for t in TARGETS}
    for target in TARGETS:
        for f in sorted(OUT.glob(f"{target}_*.json")):
            all_grids[target] += json.loads(f.read_text())["grid"]
    n_trials = TRIALS_BEFORE + sum(len(g) for g in all_grids.values())
    for g in itertools.chain.from_iterable(all_grids.values()):
        x = np.asarray(g["pnl"])
        if x.std() > 0:
            trial_sr.append(float(x.mean() / x.std()))
    res = {}
    for target, cfg in TARGETS.items():
        parts = sorted(OUT.glob(f"{target}_*.json"))
        if not parts:
            continue
        grid, base, unis = [], None, None
        for f in parts:
            d = json.loads(f.read_text())
            grid += d["grid"]
            base = d.get("base", base)
            unis = d.get("universes", unis)
        pnl = np.column_stack([np.asarray(g["pnl"]) for g in grid])
        base_g = next(g for g in grid if g["is_base"])
        ev = rb.evaluate(rb.pbo_cscv(pnl), rb.deflated_sharpe(np.asarray(base_g["pnl"]), n_trials, trial_sr),
                         rb.breakeven_cost(base["expectancy"], base["expectancy_2x"], S1, S2))
        exps = [g["expectancy"] for g in grid if g["expectancy"] is not None]
        res[target] = {"name": cfg["name"], "style": cfg["style"], "grid_universe": vst.UNAMES[cfg["universe"]],
                       "axes": list(cfg["labels"]), "base_label": cfg["fmt"](cfg["base"]), "evaluation": ev,
                       "descriptive": {"grid_size": len(grid),
                                       "share_positive_2x_both_halves": round(sum(rb.ok_both_halves(g["halves_2x"]) for g in grid) / len(grid), 3),
                                       "median_expectancy": round(float(np.median(exps)), 5), "best_expectancy": round(max(exps), 5),
                                       "base_expectancy": round(base["expectancy"], 5), "ex_top1pct_expectancy": base["ex_top1pct"]},
                       "grid": [{k: v for k, v in g.items() if k not in ("halves_2x", "pnl")} | {"ok_2x_both_halves": rb.ok_both_halves(g["halves_2x"])} for g in grid],
                       "years": base["years"],
                       "universes": {vst.UNAMES[u]: {"expectancy": v["halves"]["all"].get("expectancy_pct"),
                                                     "h1": v["halves"]["h1"].get("expectancy_pct"), "h2": v["halves"]["h2"].get("expectancy_pct"),
                                                     "ok_2x_both_halves": rb.ok_both_halves(v["halves_2x"])} for u, v in unis.items()}}
    return {"schema_version": 1, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "n_trials": n_trials,
            "criteria": {k: {"label": rb.LABELS[k], "threshold": v} for k, v in rb.THRESHOLDS.items()},
            "doc": rb.__doc__, "targets": res, "disclaimer": "本検証は研究目的で、投資助言ではありません。"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", choices=tuple(TARGETS))
    ap.add_argument("--lo", type=int, default=0)
    ap.add_argument("--hi", type=int, default=10**6)
    ap.add_argument("--merge", action="store_true")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if a.target:
        (OUT / f"{a.target}_{a.lo:03d}.json").write_text(json.dumps(run_target(a.target, a.lo, a.hi), default=ia._json_default))
    if a.merge:
        PUBLISHED.write_text(json.dumps(merge(), ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
        log("merged")


if __name__ == "__main__":
    main()
