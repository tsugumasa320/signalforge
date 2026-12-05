"""見直しループ7回目（2026-12-06、事前登録）：BNF の「銘柄・業種ごとに、過去のチャートから乖離率の基準を決める」を入れる。

調査（BNF 本人の発言とされるもの）：01〜02年は乖離−20%が最低、安心して買えるのは−35%以上。業種で基準を変えていた（小売22〜28%、銀行20〜30%…）。
ここでは「その銘柄（または業種）の過去500日の乖離率の分布」で基準を決める（毎月末に計算し翌月に使う。先読みなし）。
  入口：乖離率が、その銘柄（業種）の過去の分布の下位2%以下になった日の翌日の寄りで買う
  出口（2通り）：(1) 元の BNF と同じ（終値が25日線以上で翌寄りに売り、最大10日）
               (2) 銘柄ごとの利確・損切り：乖離率が過去の分布の40%点まで戻ったら利確、0.5%点を下回ったら（過去にない深さ）損切り、最大10日
  さらに、市場全体の投げ売りの日だけ（同時シグナルが対象の3%以上）に絞った版も見る（E2）。
比較：元の BNF（固定−20%）、BNF＋広がり3%。

  uv run python scripts/verify_bnf4.py --universe U300
"""
from __future__ import annotations

import argparse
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
from signalforge.research import izanami_report as iz
from signalforge.research import signal_test as st

OUT = ROOT / "out" / "bnf4"


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


def run(uni: str) -> None:
    m = vst.load()
    masks = st.universe_masks(m)
    mask = masks[uni]
    ctx = {"liquid": masks["Uliq"]}
    del masks
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    bn = st.bench_arrays(m, ia.load_1321())
    bt = st.bench_arrays(m, ia.load_topix())
    sectors = {r["ticker"]: r.get("sector_tse", "") for r in json.loads((ROOT / "config/forward/universe.json").read_text())["stocks"]}
    with np.errstate(invalid="ignore", divide="ignore"):
        sma25 = st.roll(m.c, 25)
        kairi = m.c / sma25 - 1
    own = st.kairi_thresholds(m, (0.005, 0.02, 0.40))
    sec = st.kairi_thresholds(m, (0.005, 0.02, 0.40), sectors=sectors)
    g = ~st.glitch(m)
    recover = st._b(m.c >= sma25)
    nmem = np.maximum(1, mask.sum(axis=1))

    def breadth(e, thr=0.03):
        return e & ((e.sum(axis=1) / nmem) >= thr)[:, None]

    def ent_q(th):
        return st._b(kairi <= th[0.02]) & st._b(kairi < 0) & mask & g

    def exit_q(th):
        return st._b(kairi >= th[0.40]) | st._b(kairi <= th[0.005])

    base = st.entry_spec("BNF", m, mask, ctx)
    variants = {
        "BNF（固定−20%）": (base["entries"], base["exit_flag"], 10),
        "BNF（固定−20%）＋広がり3%": (breadth(base["entries"]), base["exit_flag"], 10),
        "銘柄ごとの基準（下位2%）・25日線で売り": (ent_q(own), recover, 10),
        "銘柄ごとの基準・銘柄ごとの利確／損切り": (ent_q(own), exit_q(own), 10),
        "業種ごとの基準（下位2%）・25日線で売り": (ent_q(sec), recover, 10),
        "業種ごとの基準・業種ごとの利確／損切り": (ent_q(sec), exit_q(sec), 10),
        "銘柄ごとの基準＋広がり3%・25日線で売り": (breadth(ent_q(own)), recover, 10),
        "銘柄ごとの基準＋広がり3%・銘柄ごとの利確／損切り": (breadth(ent_q(own)), exit_q(own), 10),
        "業種ごとの基準＋広がり3%・25日線で売り": (breadth(ent_q(sec)), recover, 10),
    }
    score = np.nan_to_num(m.tv, nan=0.0)
    out = {}
    for name, (e, x, hold) in variants.items():
        res = {}
        for slip in (0.0005, 0.0010):
            tr, sret, cnt = st.run_signals(m, e, x, hold, start_i=si, slippage=slip)
            st.attach_bench(tr, *bn, "bret_n", daily=False)
            st.attach_bench(tr, *bt, "bret_t", daily=False)
            h = st.half_stats(tr, m.cal)
            curve, _ = st.pnl_curve(m, sret, cnt, si)
            eq, ctr = st.run_capital(m, e, score, x, hold, start_i=si, slippage=slip, max_pos=10, pos_pct=0.10, lot=1, adv_cap=0.01)
            mt = ia.metrics(eq, st.SPLIT)
            res[str(slip)] = {"s1": {"all": h["all"], "h1": h["h1"], "h2": h["h2"], "sharpe": ia.metrics(curve, st.SPLIT).get("sharpe")},
                              "s2": {**mt, **ia.trade_stats([t["pnl"] for t in ctr])}}
            if slip == 0.0005:
                res["monthly"] = iz.monthly_equity(eq)
        out[f"{name}@{uni}"] = res
        a, c = res["0.0005"]["s1"], res["0.0005"]["s2"]
        log(f"{name}@{uni}: n={a['all'].get('trades')} E={a['all'].get('expectancy_pct')} PF={a['all'].get('profit_factor')} "
            f"H1={a['h1'].get('expectancy_pct')} H2={a['h2'].get('expectancy_pct')} | 年利 {c['cagr_pct']}（{c['first_half_cagr_pct']}／{c['second_half_cagr_pct']}） "
            f"DD {c['max_dd_pct']} Sh {c['sharpe']}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{uni}.json").write_text(json.dumps(out, default=ia._json_default))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", choices=st.UNIVERSES, required=True)
    run(ap.parse_args().universe)
