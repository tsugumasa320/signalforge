"""全戦略の診断（見直しループの1段目、2026-12-05）。各戦略の「どこで儲けているか」を同じ物差しで調べる。

戦略ごとに、全シグナル（重なりを気にせず全部）について次を出す。売買コストは往復0.10%を引く。
  1. 保有日数ごとの平均損益：翌日の寄りで買い、h 日目の引けで売る（h=1 は買った日の引け）。h=1,2,3,5,10,20
  2. 同時シグナル数（その日に条件を満たした銘柄が対象銘柄に占める割合）で分けた平均損益（保有は戦略の既定日数に近い h）
  3. 地合い（日経＝1321 が200日線より上か下か）で分けた平均損益
  4. 夜間と日中：シグナル日の引けで買った場合（引け→翌寄りの分も取る）と、翌日の寄りで買った場合の差
  5. 指数（TOPIX）に対する超過：同じ期間の TOPIX の値動きを引いた平均

  uv run python scripts/diagnose_strategies.py --universe U300
  uv run python scripts/diagnose_strategies.py --merge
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
sys.path.insert(0, str(ROOT / "scripts"))

import verify_signal_test as vst

from signalforge.research import index_anomalies as ia
from signalforge.research import signal_test as st

OUT = ROOT / "out" / "diagnose"
PUBLISHED = ROOT / "data" / "published" / "strategy_diagnosis.json"
HOLDS = (1, 2, 3, 5, 10, 20)
COST = 0.0010
BREADTH = ((0, 0.01), (0.01, 0.03), (0.03, 0.10), (0.10, 1.01))
TARGETS = (*st.STRATEGIES[:11], *st.CLASSIC_REV, *st.CLASSIC_TREND, "LOWVOL", "MREV", "PRICE52", "HIGHVOL", "BNF2", "BNF3")


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


def summarize(r: np.ndarray) -> dict:
    r = r[np.isfinite(r)]
    if len(r) < 20:
        return {"n": len(r)}
    w, lo = r[r > 0], r[r < 0]
    return {"n": len(r), "e": round(float(r.mean()), 5), "win": round(float((r > 0).mean()), 3),
            "pf": round(float(w.sum() / -lo.sum()), 3) if lo.sum() < 0 else None}


def run(uni: str) -> None:
    m = vst.load()
    masks = st.universe_masks(m)
    mask = masks[uni]
    ctx = {"liquid": masks["Uliq"]}
    del masks
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    o, c = m.o, m.c
    n = len(m.cal)
    tp = st.bench_arrays(m, ia.load_topix())[1]
    b = pd.Series(m.bench_c)
    bear = (b < b.rolling(200, min_periods=150).mean()).to_numpy()
    nmem = np.maximum(1, mask.sum(axis=1))
    lu_all = st.limit_up_close(m)
    out = {}
    for strat in TARGETS:
        spec = st.entry_spec(strat, m, mask, ctx)
        if spec is None:
            continue
        e = spec["entries"].copy()
        e[:si] = False
        e[n - 21:] = False
        t, j = np.where(e)
        if len(t) < 30:
            continue
        ent = o[t + 1, j]
        lim = spec.get("limit")
        if lim is not None:  # 指値の戦略は、指値に届いた取引だけ・指値の値段で
            lv = lim[t, j]
            low = m.l[t + 1, j]
            filled = (ent <= lv) | (low < lv)
            ent = np.where(ent <= lv, ent, lv)
            t, j, ent = t[filled], j[filled], ent[filled]
        ok = np.isfinite(ent) & (ent > 0) & (m.h[t + 1, j] > m.l[t + 1, j])
        t, j, ent = t[ok], j[ok], ent[ok]
        share = e.sum(axis=1)[t] / nmem[t]
        res = {"signals": len(t), "default_hold": int(spec["hold"])}
        res["by_hold"] = {}
        for h in HOLDS:
            r = c[t + h, j] / ent - 1 - COST
            ex = r - (tp[t + h] / tp[t] - 1)
            res["by_hold"][h] = {**summarize(r), "excess_topix": round(float(np.nanmean(ex)), 5)}
        hd = min(HOLDS, key=lambda h: abs(h - spec["hold"]))
        r = c[t + hd, j] / ent - 1 - COST
        res["hold_used"] = hd
        res["by_breadth"] = [{"lo": lo, "hi": hi, **summarize(r[(share >= lo) & (share < hi)]),
                              "days": len(set(t[(share >= lo) & (share < hi)].tolist()))} for lo, hi in BREADTH]
        res["by_regime"] = {"bull": summarize(r[~bear[t]]), "bear": summarize(r[bear[t]])}
        # 夜間と日中：シグナル日の引けで買った場合（引け成。ストップ高引けは買えないので除く）と、翌日の寄りで買った場合
        lu = lu_all[t, j]
        r_close = c[t + hd, j] / c[t, j] - 1 - COST
        res["entry_at_close"] = summarize(np.where(lu, np.nan, r_close))
        res["gap_to_open"] = summarize(o[t + 1, j] / c[t, j] - 1)  # シグナル日の引け→翌日の寄り（翌寄りで買うと取り逃がす分）
        res["day1_intraday"] = summarize(c[t + 1, j] / o[t + 1, j] - 1)
        res["half"] = {"h1": summarize(r[m.cal[t] < st.SPLIT]), "h2": summarize(r[m.cal[t] >= st.SPLIT])}
        out[strat] = res
        log(f"{uni} {strat}: n={len(t)} e{hd}={res['by_hold'][hd].get('e')}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{uni}.json").write_text(json.dumps(out, default=ia._json_default))


def merge() -> None:
    res = {f.stem: json.loads(f.read_text()) for f in sorted(OUT.glob("*.json"))}
    PUBLISHED.write_text(json.dumps({"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "doc": __doc__, "results": res},
                                    ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
    log("merged")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", choices=st.UNIVERSES)
    ap.add_argument("--merge", action="store_true")
    a = ap.parse_args()
    if a.universe:
        run(a.universe)
    if a.merge:
        merge()
