"""見直しループ13回目（2026-12-06、事前登録・ユーザーの判断）：銘柄の選び方の新しいアイデア4つ（A1・B1・B2・B3）。
どれも「候補の順位」だけを変える（除外はしないので、買う数は売買代金順と同じになりやすい）。入口・出口・資金の条件は11・12回目と同じ：
BNF（25日線乖離−20%以下）を同時シグナルが対象の3%以上の日だけ翌日寄りで買い、25日線回復で翌寄りに売り、最大10日。
空き資金は1321（sweep_oc）、1株単位、売買代金の1%まで、最大10銘柄（各10%）と最大5銘柄（各20%）。上位300／上位1000、2016-12-01〜。

  V0 売買代金順（比べる相手）
  A1 下げのうち市場で説明できる割合が大きい順：
       割合 = β × TOPIX の直近10営業日リターン ÷ その銘柄の直近10営業日リターン（0〜1.5に切る。どちらかが0以上なら0）
       β は直近250営業日（最低120日）の日次リターンの TOPIX に対する回帰係数（0〜3に切る）。同じ割合なら売買代金順
  B1 セリングクライマックスを優先：シグナル日の出来高が前日までの20営業日平均の3倍以上の銘柄を先に（その中も、それ以外も売買代金順）
  B2 引けの位置が高い順：(終値−安値)÷(高値−安値)（高値＝安値なら0.5）。日中に売られてから買い戻された銘柄を先に。同じ値なら売買代金順
  B3 下げる前に52週高値に近かった順：25営業日前の終値 ÷ その日までの250営業日の高値 の大きい順（上昇トレンドの途中で急落した銘柄を先に）

判定（結果を見る前に固定、11回目と同じ）：同じ対象・同じ最大銘柄数の V0 と比べて
  ① 実際に買った取引の1取引の平均リターンが全期間・前半・後半とも上回る ② 勝率が全期間・前半・後半とも上回る ③ 年利（全期間）が下がらない
  の3つすべてで「改善」。4つの条件（2対象×2最大銘柄数）すべてで改善したら採用候補。
試行数：5通り×2対象×2＝20（うち V0 は再計算）。

  uv run python scripts/verify_bnf10.py --universe U300
  uv run python scripts/verify_bnf10.py --universe U1000
  uv run python scripts/verify_bnf10.py --merge
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import verify_bnf8 as v8
import verify_signal_test as vst

from signalforge.research import index_anomalies as ia
from signalforge.research import izanami_report as iz
from signalforge.research import signal_test as st

OUT = ROOT / "out" / "bnf10"
PUBLISHED = ROOT / "data" / "published" / "bnf10_verification.json"


def run(uni: str) -> None:
    m = vst.load()
    masks = st.universe_masks(m)
    mask = masks[uni]
    ctx = {"liquid": masks["Uliq"]}
    del masks
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    bn = st.bench_arrays(m, ia.load_1321())
    bt = st.bench_arrays(m, ia.load_topix())
    nmem = np.maximum(1, mask.sum(axis=1))
    tv = np.nan_to_num(m.tv, nan=0.0)
    tv_tie = tv / (tv.max() + 1.0)  # 0〜1未満：同じ値のときの順位用
    with np.errstate(invalid="ignore", divide="ignore"):
        c, h, l, v = m.c, m.h, m.l, m.v
        r1 = c / st.shift(c, 1) - 1
        tp = bt[1]
        tr = np.r_[np.nan, tp[1:] / tp[:-1] - 1]
        ts = pd.Series(tr)
        tmean = ts.rolling(250, min_periods=120).mean().to_numpy()
        tvar = ts.rolling(250, min_periods=120).var(ddof=0).to_numpy()
        cov = st.roll(r1 * tr[:, None], 250, minp=120) - st.roll(r1, 250, minp=120) * tmean[:, None]
        beta = np.clip(cov / tvar[:, None], 0, 3)
        t10 = tp / np.r_[np.full(10, np.nan), tp[:-10]] - 1
        s10 = c / st.shift(c, 10) - 1
        expl = np.where((t10[:, None] < 0) & (s10 < 0), beta * t10[:, None] / s10, 0.0)
        expl = np.clip(np.nan_to_num(expl, nan=0.0), 0, 1.5)
        vavg = st.shift(st.roll(v, 20), 1)
        climax = np.nan_to_num(v / vavg >= 3.0, nan=0).astype(bool)
        rng = h - l
        clv = np.where(rng > 0, (c - l) / rng, 0.5)
        clv = np.nan_to_num(clv, nan=0.5)
        hi250 = st.roll(h, 250, "max", minp=120)
        near_high = np.nan_to_num(st.shift(c / hi250, 25), nan=0.0)
    base = st.entry_spec("BNF", m, mask, ctx)
    share = base["entries"].sum(axis=1) / nmem
    e0 = base["entries"] & (share >= 0.03)[:, None]
    scores = {
        "V0 売買代金順": tv,
        "A1 市場で説明できる割合が大きい順": expl * 10 + tv_tie,
        "B1 セリングクライマックスを優先": climax * 10 + tv_tie,
        "B2 引けの位置が高い順": clv * 10 + tv_tie,
        "B3 下げる前に52週高値に近かった順": near_high * 10 + tv_tie,
    }
    out = {}
    for name, score in scores.items():
        for mp in (10, 5):
            res = {"name": name, "max_pos": mp, "signal_days": int(e0.any(axis=1)[si:].sum()), "signals": int(e0[si:].sum())}
            for slip in (0.0005, 0.0010):
                eq, ctr = st.run_capital(m, e0, score, base["exit_flag"], 10, start_i=si, slippage=slip, max_pos=mp, pos_pct=1 / mp,
                                         lot=1, adv_cap=0.01, sweep_oc=bn, sweep_slippage=slip * 0.4)
                res[f"tr_{slip}"] = v8.trade_metrics(ctr, m.cal)
                res[f"s2_{slip}"] = {**ia.metrics(eq, st.SPLIT), "cagr_to_2025": v8.cagr_until(eq, v8.CUT_2025)}
                if slip == 0.0005:
                    res["monthly"] = iz.monthly_equity(eq)
            out[f"{name}|{mp}"] = res
            t, s2 = res["tr_0.0005"], res["s2_0.0005"]
            v8.log(f"{name}・最大{mp}@{uni}: 取引{t['all']['trades']} 平均{t['all']['mean_ret_pct']}%（{t['h1']['mean_ret_pct']}／{t['h2']['mean_ret_pct']}） "
                   f"勝率{t['all']['win_rate']}（{t['h1']['win_rate']}／{t['h2']['win_rate']}） PF{t['all']['profit_factor']} 最悪{t['all']['worst_ret_pct']}% | "
                   f"年利 {s2['cagr_pct']}（{s2['first_half_cagr_pct']}／{s2['second_half_cagr_pct']}） 2x {res['s2_0.001']['cagr_pct']} "
                   f"〜2025 {s2['cagr_to_2025']} DD {s2['max_dd_pct']} Sh {s2['sharpe']}")
    # 参考：候補のうちクライマックスに当たる割合（B1 が V0 と違う銘柄を選べているか）
    out["_coverage"] = {"climax_share_of_candidates": round(float(climax[si:][e0[si:]].mean()), 3),
                        "expl_median": round(float(np.median(expl[si:][e0[si:]])), 3),
                        "clv_median": round(float(np.median(clv[si:][e0[si:]])), 3),
                        "near_high_median": round(float(np.median(near_high[si:][e0[si:]])), 3)}
    v8.log(f"候補の分布@{uni}: {out['_coverage']}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{uni}.json").write_text(json.dumps(out, default=ia._json_default))


def merge() -> None:
    v8.OUT, v8.PUBLISHED = OUT, PUBLISHED
    v8.__doc__ = __doc__
    v8.merge()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", choices=st.UNIVERSES)
    ap.add_argument("--merge", action="store_true")
    a = ap.parse_args()
    if a.universe:
        run(a.universe)
    if a.merge:
        merge()
