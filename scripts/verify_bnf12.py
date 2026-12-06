"""見直しループ15回目（2026-12-06、事前登録・ユーザーの判断）：強い投げ売りの日だけ買い、その日の候補に1株単位で広く分ける。

14回目（scripts/verify_bnf11.py）の事後の分析で、同時シグナルが対象の3〜5%の日の候補はほぼ五分五分、10%以上の日は+10%前後・勝率76〜78%だった（L26）。
資金ありの取引が候補全体より悪いのは、弱い日・初日で枠が埋まるため（L8）。そこで、弱い日を見送り、強い日に枠を増やして広く買う。
区切り（5%・10%）は14回目の結果を見たあとに決めた（事後）。そのため過去の検証で合格しても、フォワードテストで確かめるまで採用しない。

共通：BNF（25日線乖離−20%以下）、翌日寄りで買い、25日線回復で翌寄りに売り、最大10日。空き資金は1321（sweep_oc、片道0.02%、コスト2倍では0.04%）。
1株単位（S株・かぶミニの寄付注文を想定）、1銘柄は売買代金（20日平均）の1%まで、候補が枠より多い日は売買代金順。上位300／上位1000、2016-12-01〜。

  V0     同時シグナル3%以上・最大10銘柄（各10%）……比べる相手（10回目の S4）
  T5x10  同時シグナル5%以上・最大10銘柄（各10%）
  T5x20  同時シグナル5%以上・最大20銘柄（各5%）
  T5x30  同時シグナル5%以上・最大30銘柄（各3.3%）
  T10x20 同時シグナル10%以上・最大20銘柄（各5%）
  T10x30 同時シグナル10%以上・最大30銘柄（各3.3%）

判定（結果を見る前に固定）：
  ① 年利が V0 を全期間・前半（〜2020）・後半（2021〜）・コスト2倍のすべてで上回る
  ② 1321 と TOPIX の持ち続けを、全期間・前半・後半・コスト2倍のすべてで上回る（10回目と同じ）
  ①②を上位300と上位1000の両方で満たしたら、フォワードテストの候補。あわせて最大DD・Sharpe・2025年末までの年利・1取引の平均と勝率を出す。
試行数：6通り×2対象＝12（V0 は再計算）。

  uv run python scripts/verify_bnf12.py --universe U300
  uv run python scripts/verify_bnf12.py --universe U1000
  uv run python scripts/verify_bnf12.py --merge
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

import verify_bnf8 as v8
import verify_signal_test as vst

from signalforge.research import index_anomalies as ia
from signalforge.research import izanami_report as iz
from signalforge.research import signal_test as st

OUT = ROOT / "out" / "bnf12"
PUBLISHED = ROOT / "data" / "published" / "bnf12_verification.json"
VARIANTS = {"V0": (0.03, 10), "T5x10": (0.05, 10), "T5x20": (0.05, 20), "T5x30": (0.05, 30), "T10x20": (0.10, 20), "T10x30": (0.10, 30)}


def run(uni: str) -> None:
    m = vst.load()
    masks = st.universe_masks(m)
    mask = masks[uni]
    ctx = {"liquid": masks["Uliq"]}
    del masks
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    bn = st.bench_arrays(m, ia.load_1321())
    tv = np.nan_to_num(m.tv, nan=0.0)
    base = st.entry_spec("BNF", m, mask, ctx)
    share = base["entries"].sum(axis=1) / np.maximum(1, mask.sum(axis=1))
    out = {}
    for name, (thr, mp) in VARIANTS.items():
        e = base["entries"] & (share >= thr)[:, None]
        res = {"name": name, "threshold": thr, "max_pos": mp, "signal_days": int(e.any(axis=1)[si:].sum())}
        for slip in (0.0005, 0.0010):
            eq, ctr = st.run_capital(m, e, tv, base["exit_flag"], 10, start_i=si, slippage=slip, max_pos=mp, pos_pct=1 / mp, lot=1,
                                     adv_cap=0.01, sweep_oc=bn, sweep_slippage=slip * 0.4)
            res[f"tr_{slip}"] = v8.trade_metrics(ctr, m.cal)
            res[f"s2_{slip}"] = {**ia.metrics(eq, st.SPLIT), "cagr_to_2025": v8.cagr_until(eq, v8.CUT_2025)}
            if slip == 0.0005:
                res["monthly"] = iz.monthly_equity(eq)
        out[name] = res
        t, s2 = res["tr_0.0005"], res["s2_0.0005"]
        v8.log(f"{name}@{uni}: 日数{res['signal_days']} 取引{t['all']['trades']} 平均{t['all']['mean_ret_pct']}%（{t['h1']['mean_ret_pct']}／{t['h2']['mean_ret_pct']}） "
               f"勝率{t['all']['win_rate']} PF{t['all']['profit_factor']} 最悪{t['all']['worst_ret_pct']}% | 年利 {s2['cagr_pct']}"
               f"（{s2['first_half_cagr_pct']}／{s2['second_half_cagr_pct']}） 2x {res['s2_0.001']['cagr_pct']} 〜2025 {s2['cagr_to_2025']} "
               f"DD {s2['max_dd_pct']} Sh {s2['sharpe']}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{uni}.json").write_text(json.dumps(out, default=ia._json_default))


def merge() -> None:
    b, t = ia.load_1321(), ia.load_topix()
    b, t = b[b.index >= st.START], t[t.index >= st.START]
    bn = ia.metrics(3e6 * b["close"] / b["close"].iloc[0], st.SPLIT)
    bt = ia.metrics(3e6 * t["close"] / t["close"].iloc[0], st.SPLIT)
    keys = ("cagr_pct", "first_half_cagr_pct", "second_half_cagr_pct")
    results, cand = {}, {}
    for f in sorted(OUT.glob("*.json")):
        data = json.loads(f.read_text())
        v0, v0x = data["V0"]["s2_0.0005"], data["V0"]["s2_0.001"]
        rows = []
        for name, r in data.items():
            s2, s2x = r["s2_0.0005"], r["s2_0.001"]
            g1 = all(s2[k] > v0[k] for k in keys) and s2x["cagr_pct"] > v0x["cagr_pct"]
            g2 = all(s2[k] > bn[k] and s2[k] > bt[k] for k in keys) and s2x["cagr_pct"] > bn["cagr_pct"] and s2x["cagr_pct"] > bt["cagr_pct"]
            rows.append({"name": name, "threshold": r["threshold"], "max_pos": r["max_pos"], "signal_days": r["signal_days"],
                         "beats_v0": bool(g1) and name != "V0", "beats_index": bool(g2), "trades": r["tr_0.0005"],
                         "cagr_pct": s2["cagr_pct"], "h1_cagr_pct": s2["first_half_cagr_pct"], "h2_cagr_pct": s2["second_half_cagr_pct"],
                         "cagr_2x_pct": s2x["cagr_pct"], "cagr_to_2025": s2["cagr_to_2025"], "max_dd_pct": s2["max_dd_pct"],
                         "sharpe": s2["sharpe"], "monthly": r.get("monthly")})
            cand.setdefault(name, []).append(bool(g1 and g2))
        results[f.stem] = rows
    PUBLISHED.write_text(json.dumps({"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "doc": __doc__,
                                     "benchmarks": {"1321": bn, "TOPIX": bt}, "results": results,
                                     "forward_candidates": [k for k, v in cand.items() if k != "V0" and all(v)]},
                                    ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
    v8.log(f"merged: forward candidates = {[k for k, v in cand.items() if k != 'V0' and all(v)]}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", choices=st.UNIVERSES)
    ap.add_argument("--merge", action="store_true")
    a = ap.parse_args()
    if a.universe:
        run(a.universe)
    if a.merge:
        merge()
