"""見直しループ17回目（2026-12-06、事前登録）：投げ売りの日の候補の中で、配当利回り（バリューの指標）の高い順は良いか。
文献調査で日本で最も確かなファクターはバリュー（低PBR）。PBR は10年分作れないので、16回目（scripts/verify_value_div.py）と同じ
当時に分かった配当利回り（直近365日の配当 ÷ 当時の株価）を使う。方法・指標・判定は14回目（scripts/verify_bnf11.py）と同じ：
同じ日の候補の中で、利回りの高い上位5件が候補全体の平均をどれだけ上回るか（場面ごとに平均、t値≥2・前半後半ともプラスを両対象で）。
  Y1 配当利回りの高い順（無配・利回り不明は最後、10%以上は不明扱い）
  Y2 無配・利回り不明を最後にし、配当がある銘柄の中は売買代金順（「無配を避ける」だけの効果）
試行数：2ルール×2対象＝4。
  uv run python scripts/verify_bnf13.py --universe U300   （U1000 も）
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

OUT = ROOT / "out" / "bnf13"


def run(uni: str) -> None:
    m = vst.load()
    masks = st.universe_masks(m)
    mask = masks[uni]
    ctx = {"liquid": masks["Uliq"]}
    del masks
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    y = vd.ttm_yield(m)
    y = np.where(np.isfinite(y) & (y > 0) & (y < 0.10), y, 0.0)
    tv = np.nan_to_num(m.tv, nan=0.0)
    tv_tie = tv / (tv.max() + 1.0)
    base = st.entry_spec("BNF", m, mask, ctx)
    share = base["entries"].sum(axis=1) / np.maximum(1, mask.sum(axis=1))
    e0 = base["entries"] & (share >= 0.03)[:, None]
    cands = v11.candidate_returns(m, e0, base["exit_flag"], si)
    tt, jj, rr = (np.array([x[k] for x in cands]) for k in range(3))
    cov = float((y[tt, jj] > 0).mean())
    out = {"_info": {"candidates": len(cands), "share_with_dividend": round(cov, 3),
                     "mean_ret_with_div_pct": round(float(rr[y[tt, jj] > 0].mean()) * 100, 3),
                     "mean_ret_no_div_pct": round(float(rr[y[tt, jj] == 0].mean()) * 100, 3) if (y[tt, jj] == 0).any() else None}}
    v8.log(f"候補 {len(cands)} 件@{uni}：配当あり {cov:.1%}、平均 配当あり {out['_info']['mean_ret_with_div_pct']}% / なし {out['_info']['mean_ret_no_div_pct']}%")
    for name, s in {"Y1 配当利回りの高い順": y + tv_tie * 1e-6, "Y2 無配を最後・他は売買代金順": (y > 0) * 10 + tv_tie}.items():
        df = pd.DataFrame({"t": tt, "j": jj, "ret": rr, "score": s[tt, jj].astype(float)})
        res = v11.evaluate(df, m.cal)
        res["perm_p_top5"] = v11.perm_p(df)
        out[name] = res
        a = res["all"]
        v8.log(f"{name}@{uni}: 上位5の超過 {a['top5']}%（t={a['top5_t']}、前半 {res['h1']['top5']}／後半 {res['h2']['top5']}） "
               f"上位10 {a['top10']}%（t={a['top10_t']}） 順位相関 {a['ic']}（t={a['ic_t']}） 入れ替えp {res['perm_p_top5']}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{uni}.json").write_text(json.dumps(out, default=ia._json_default))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", choices=st.UNIVERSES, required=True)
    run(ap.parse_args().universe)
