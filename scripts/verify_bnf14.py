"""見直しループ18回目（2026-12-06、事前登録・ユーザーの判断）：いくつかの順位を足し合わせた「合成の点数」で選ぶと良いか。

14回目（scripts/verify_bnf11.py）・17回目（scripts/verify_bnf13.py）で、単独の順位はどれも「選ぶ力」の基準に届かなかった。
弱い手がかりでも、互いに独立なら足し合わせるとばらつきが打ち消し合い、強くなることがある。それを確かめる。

合成の作り方（結果を見る前に固定）：投げ売りの日（BNF シグナルが対象の3%以上の日）ごとに、その日の候補の中で各ルールの点数を
百分位の順位（0〜1、同じ値は平均の順位）にし、使うルールの順位の単純平均を合成の点数とする。重みの調整はしない。
各ルールの点数と向きは14回目・17回目の定義のまま（数字は変えない）。
  C_ALL 14回目の9ルール（V0・DEEP・U1・U2・U3・A1・B1・B2・B3）＋17回目の Y1（配当利回りの高い順）の10個すべて
        （どれも検証の前に「良いはず」と考えた向き。結果を見て選んでいない）
  C_POS 14回目・17回目で上位5の超過が上位300・上位1000の両方でプラスだった5個（V0・DEEP・B1・B2・Y1）
        ※結果を見てから選んだ組み合わせ（事後）。合格しても、同じデータで当てはまりを良く見せている恐れがあるため参考扱い

方法・指標・判定は14回目と同じ：同じ日の候補の中で、合成の点数の上位5件がその日の候補全体の平均をどれだけ上回るか（場面ごとに平均）。
「上位5の超過」がプラスで t値≥2.0、かつ前半・後半ともプラス、を上位300と上位1000の両方で満たしたら「選ぶ力がある」。
C_ALL が合格したときだけ、資金ありの検証（10回目の S4 と同じ条件で、順位を売買代金順から合成に替える）に進む。
試行数：2通り×2対象＝4（14回目の18・17回目の4と合わせて、この方法で26）。

  uv run python scripts/verify_bnf14.py --universe U300
  uv run python scripts/verify_bnf14.py --universe U1000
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
import verify_bnf11 as v11
import verify_signal_test as vst
import verify_value_div as vd

from signalforge.research import index_anomalies as ia
from signalforge.research import signal_test as st

OUT = ROOT / "out" / "bnf14"
Y1 = "Y1 配当利回りの高い順"
POS = ("V0 売買代金順", "DEEP 乖離が深い順", "B1 セリングクライマックスを先に", "B2 引けの位置が高い順", Y1)


def run(uni: str) -> None:
    m = vst.load()
    masks = st.universe_masks(m)
    mask = masks[uni]
    ctx = {"liquid": masks["Uliq"]}
    del masks
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    bt = st.bench_arrays(m, ia.load_topix())
    tv = np.nan_to_num(m.tv, nan=0.0)
    scores = v11.rule_scores(m, mask, bt, tv)
    y = vd.ttm_yield(m)
    y = np.where(np.isfinite(y) & (y > 0) & (y < 0.10), y, 0.0)
    scores[Y1] = y + tv / (tv.max() + 1.0) * 1e-6
    base = st.entry_spec("BNF", m, mask, ctx)
    share = base["entries"].sum(axis=1) / np.maximum(1, mask.sum(axis=1))
    e0 = base["entries"] & (share >= 0.03)[:, None]
    cands = v11.candidate_returns(m, e0, base["exit_flag"], si)
    tt, jj, rr = (np.array([x[k] for x in cands]) for k in range(3))
    df = pd.DataFrame({"t": tt, "j": jj, "ret": rr})
    ranks = pd.DataFrame({k: pd.Series(s[tt, jj].astype(float)).groupby(tt).rank(pct=True).to_numpy() for k, s in scores.items()})
    corr = ranks.corr(method="spearman")
    out = {"_info": {"candidates": len(cands), "components_all": list(scores), "components_pos": list(POS),
                     "mean_abs_rank_corr_all": round(float(corr.where(~np.eye(len(corr), dtype=bool)).abs().stack().mean()), 3)}}
    v8.log(f"候補 {len(cands)} 件@{uni}、10個の順位どうしの相関（絶対値の平均） {out['_info']['mean_abs_rank_corr_all']}")
    for k in ("V0 売買代金順", "DEEP 乖離が深い順"):  # 14回目の値の再現（関数を切り出した確認）
        chk = v11.evaluate(df.assign(score=scores[k][tt, jj].astype(float)), m.cal)["all"]
        v8.log(f"再現 {k}@{uni}: 上位5の超過 {chk['top5']}%（t={chk['top5_t']}）")
    for name, cols in (("C_ALL 10個の合成", list(scores)), ("C_POS 5個の合成（事後）", list(POS))):
        d = df.assign(score=ranks[cols].mean(axis=1).to_numpy())
        res = v11.evaluate(d, m.cal)
        res["perm_p_top5"] = v11.perm_p(d)
        out[name] = res
        a = res["all"]
        v8.log(f"{name}@{uni}: 上位5の超過 {a['top5']}%（t={a['top5_t']}、前半 {res['h1']['top5']}／後半 {res['h2']['top5']}） "
               f"上位10 {a['top10']}%（t={a['top10_t']}） 順位相関 {a['ic']}（t={a['ic_t']}） 場面 {a['top5_episodes']} 入れ替えp {res['perm_p_top5']}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{uni}.json").write_text(json.dumps(out, default=ia._json_default, ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", choices=st.UNIVERSES, required=True)
    run(ap.parse_args().universe)
