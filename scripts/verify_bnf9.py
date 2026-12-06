"""見直しループ12回目（2026-12-06、事前登録・ユーザーの判断）：11回目（scripts/verify_bnf8.py）で効いた部分だけを組み合わせる。
業種相対の順位（U1）は11回目ですべての条件で悪化したので使わない。順位は売買代金順のまま。

共通は11回目と同じ：BNF（25日線乖離−20%以下）を同時シグナルが対象の3%以上の日だけ翌日寄りで買い、25日線回復で翌寄りに売り、最大10日。
空き資金は1321（sweep_oc）、1株単位、売買代金の1%まで、最大10銘柄（各10%）と最大5銘柄（各20%）。上位300／上位1000、2016-12-01〜。
除外と上限の定義は11回目とまったく同じ（数字を変えない）：
  U2 直近20営業日（当日を含む）に、その銘柄の1日の値動きが−8%以下で、同じ日の対象銘柄の中央値が−1%より上だった日がある → 除外
  U3 当時の株価<200円、または直近250営業日の騰落率≤−60%、または直近60営業日の日次標準偏差がその日の対象の上位5% → 除外
  U5 同時シグナル（除外する前の BNF シグナル）が対象の3%以上5%未満の日は、除外後の候補を売買代金順の上位3銘柄までに減らす

  V0 売買代金順（比べる相手、11回目と同じ）
  D1 U2＋U3 で除外、売買代金順
  D2 U2＋U3 で除外、売買代金順、U5 の上限

判定（結果を見る前に固定、11回目と同じ）：同じ対象・同じ最大銘柄数の V0 と比べて
  ① 実際に買った取引の1取引の平均リターンが全期間・前半・後半とも上回る ② 勝率が全期間・前半・後半とも上回る ③ 年利（全期間）が下がらない
  の3つすべてで「改善」。4つの条件（2対象×2最大銘柄数）すべてで改善したら採用候補（フォワードテストへ）。
  あわせて1321・TOPIX の持ち続けに対する判定（全期間・前半・後半・コスト2倍）と、2025年末までの年利を出す。
試行数：3通り×2対象×2＝12（うち V0 は11回目の再計算）。

  uv run python scripts/verify_bnf9.py --universe U300
  uv run python scripts/verify_bnf9.py --universe U1000
  uv run python scripts/verify_bnf9.py --merge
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

import verify_bnf8 as v8
import verify_signal_test as vst

from signalforge.research import index_anomalies as ia
from signalforge.research import izanami_report as iz
from signalforge.research import signal_test as st

OUT = ROOT / "out" / "bnf9"
PUBLISHED = ROOT / "data" / "published" / "bnf9_verification.json"


def run(uni: str) -> None:
    m = vst.load()
    masks = st.universe_masks(m)
    mask = masks[uni]
    ctx = {"liquid": masks["Uliq"]}
    del masks
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    bn = st.bench_arrays(m, ia.load_1321())
    nmem = np.maximum(1, mask.sum(axis=1))
    with np.errstate(invalid="ignore", divide="ignore"):
        c = m.c
        r1 = c / st.shift(c, 1) - 1
        r250 = c / st.shift(c, 250) - 1
        sd60 = st.roll(r1, 60, "std")
        med = np.nanmedian(np.where(mask, r1, np.nan), axis=1)
        sd_rank = pd.DataFrame(np.where(mask, sd60, np.nan)).rank(axis=1, pct=True).to_numpy()
        distress = st._b(c * m.rf < 200) | st._b(r250 <= -0.60) | st._b(sd_rank >= 0.95)
    tv = np.nan_to_num(m.tv, nan=0.0)
    base = st.entry_spec("BNF", m, mask, ctx)
    share = base["entries"].sum(axis=1) / nmem
    e0 = base["entries"] & (share >= 0.03)[:, None]
    news_ex = v8.rolling_any(st._b(r1 <= -0.08) & (med > -0.01)[:, None], 20)
    d1 = e0 & ~news_ex & ~distress
    variants = {
        "V0 売買代金順": e0,
        "D1 U2＋U3で除外・売買代金順": d1,
        "D2 U2＋U3で除外・売買代金順・弱い日は3銘柄まで": v8.top_k_on(d1, tv, (share >= 0.03) & (share < 0.05), 3),
    }
    out = {}
    for name, e in variants.items():
        for mp in (10, 5):
            res = {"name": name, "max_pos": mp, "signal_days": int(e.any(axis=1)[si:].sum()), "signals": int(e[si:].sum())}
            for slip in (0.0005, 0.0010):
                eq, ctr = st.run_capital(m, e, tv, base["exit_flag"], 10, start_i=si, slippage=slip, max_pos=mp, pos_pct=1 / mp, lot=1,
                                         adv_cap=0.01, sweep_oc=bn, sweep_slippage=slip * 0.4)
                res[f"tr_{slip}"] = v8.trade_metrics(ctr, m.cal)
                res[f"s2_{slip}"] = {**ia.metrics(eq, st.SPLIT), "cagr_to_2025": v8.cagr_until(eq, v8.CUT_2025)}
                if slip == 0.0005:
                    res["monthly"] = iz.monthly_equity(eq)
                    res["yearly_excess_vs_1321"] = {k: v for k, v in _yearly(eq, pd.Series(bn[1], index=m.cal)).items()}
            out[f"{name}|{mp}"] = res
            t, s2 = res["tr_0.0005"], res["s2_0.0005"]
            v8.log(f"{name}・最大{mp}@{uni}: 取引{t['all']['trades']} 平均{t['all']['mean_ret_pct']}%（{t['h1']['mean_ret_pct']}／{t['h2']['mean_ret_pct']}） "
                   f"勝率{t['all']['win_rate']}（{t['h1']['win_rate']}／{t['h2']['win_rate']}） PF{t['all']['profit_factor']} 最悪{t['all']['worst_ret_pct']}% | "
                   f"年利 {s2['cagr_pct']}（{s2['first_half_cagr_pct']}／{s2['second_half_cagr_pct']}） 2x {res['s2_0.001']['cagr_pct']} "
                   f"〜2025 {s2['cagr_to_2025']} DD {s2['max_dd_pct']} Sh {s2['sharpe']}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{uni}.json").write_text(json.dumps(out, default=ia._json_default))


def _yearly(eq: pd.Series, bench: pd.Series) -> dict[str, float]:
    b = bench.reindex(eq.index).ffill()
    out, pe, pb = {}, eq.iloc[0], b.iloc[0]
    for y, e in eq.groupby(eq.index.year):
        bb = b.loc[e.index]
        out[str(y)] = round(float((e.iloc[-1] / pe - 1) - (bb.iloc[-1] / pb - 1)) * 100, 2)
        pe, pb = e.iloc[-1], bb.iloc[-1]
    return out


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
