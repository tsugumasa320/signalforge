"""見直しループ20回目（2026-12-06、事前登録・ユーザーの判断）：値動きの小さい株を広く持つポートフォリオは、リスクあたりの稼ぎ（Sharpe）が1321より高いか。

背景：19回目（L29）で、レバレッジは Sharpe が指数より高い戦略にしか意味がないと分かった。低ボラ株は「リスクの割に儲かる」と言われる（docs/edges.md の E6、
docs/x_investor_research_2026-12-06.md）。これまでの低ボラの検証は5〜10銘柄で、資金の3割以上が遊んでいた（lowvol_pit_verification.json は Sharpe 0.74、平均投資64%）。
ここでは20〜50銘柄に広げ、常に全額を投じて、Sharpe で判定する。

共通：月末の引けで選び、翌営業日の寄りで入れ替える。等金額（入れ替え時の資産の1/N）、1株単位、片道0.05%（コスト2倍は0.10%）。
候補：その月末に対象（上位300／上位1000）に入っていて、売買代金（20日平均）5億円以上、異常値でなく、ボラの計算に必要な日数がある銘柄。
ボラ：日次リターンの標準偏差。
  LV20   直近60営業日（最低50日）のボラが小さい順に20銘柄
  LV50   直近60営業日（最低50日）のボラが小さい順に50銘柄
  LV50Y  直近250営業日（最低200日）のボラが小さい順に50銘柄

判定（結果を見る前に固定）：Sharpe が1321（全期間0.743・前半0.728・後半0.763）を全期間・前半（〜2020）・後半（2021〜）とも上回り、
コスト2倍の全期間でも上回る。上位300と上位1000の両方で満たしたら「レバレッジをかける土台の候補」として次の検証（同じ値動きまでのレバレッジ）に進む。
参考：1321と同じ値動きの大きさ（年率の標準偏差）までレバレッジをかけた場合の年利（日次で倍率を保つ近似、借りた分に年2.8%）も出す。
試行数：3通り×2対象＝6。

  uv run python scripts/verify_lowvol_broad.py --universe U300
  uv run python scripts/verify_lowvol_broad.py --universe U1000
  uv run python scripts/verify_lowvol_broad.py --merge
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
import verify_value_div as vd

from signalforge.research import index_anomalies as ia
from signalforge.research import izanami_report as iz
from signalforge.research import signal_test as st

OUT = ROOT / "out" / "lowvol_broad"
PUBLISHED = ROOT / "data" / "published" / "lowvol_broad_verification.json"
VARIANTS = {"LV20": (20, 60, 50), "LV50": (50, 60, 50), "LV50Y": (50, 250, 200)}
RATE = 0.028


def vol_matched(eq: pd.Series, target_vol: float) -> dict:
    r = eq.pct_change().dropna()
    vol = float(r.std() * np.sqrt(245))
    lev = target_vol / vol if vol > 0 else 1.0
    rl = lev * r - max(lev - 1.0, 0.0) * RATE / 245
    e = 3e6 * (1 + rl).cumprod()
    e = pd.concat([pd.Series([3e6], index=[eq.index[0]]), e])
    mt = ia.metrics(e, st.SPLIT)
    return {"vol_pct": round(vol * 100, 2), "lev": round(lev, 2), "cagr_pct": mt["cagr_pct"], "first_half_cagr_pct": mt["first_half_cagr_pct"],
            "second_half_cagr_pct": mt["second_half_cagr_pct"], "max_dd_pct": mt["max_dd_pct"]}


def run(uni: str) -> None:
    m = vst.load()
    masks = st.universe_masks(m)
    mask = masks[uni]
    del masks
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    tv = np.nan_to_num(m.tv, nan=0.0)
    base_ok = mask & (tv >= 5e8) & ~st.glitch(m)
    with np.errstate(invalid="ignore", divide="ignore"):
        r1 = m.c / st.shift(m.c, 1) - 1
    mes = vd.month_ends(m.cal, si - 1)
    b = ia.load_1321()
    b = b[b.index >= st.START]
    beq = 3e6 * b["close"] / b["close"].iloc[0]
    bvol = float(beq.pct_change().dropna().std() * np.sqrt(245))
    b1321 = pd.Series(st.bench_arrays(m, ia.load_1321())[1], index=m.cal)
    out = {"_bench": {**ia.metrics(beq, st.SPLIT), "vol_pct": round(bvol * 100, 2)}}
    vols = {}
    for name, (n_pick, win, minp) in VARIANTS.items():
        if win not in vols:
            vols[win] = st.roll(r1, win, "std", minp=minp)
        vol = vols[win]
        targets, avg_vol = {}, []
        for i in mes:
            cand = np.where(base_ok[i] & np.isfinite(vol[i]) & (vol[i] > 0))[0]
            cand = cand[np.argsort(vol[i, cand])][:n_pick]
            targets[i] = [int(j) for j in cand]
            if len(cand):
                avg_vol.append(float(np.mean(vol[i, cand])) * np.sqrt(245))
        vd.NTARGET[0] = n_pick
        res = {"name": name, "n": n_pick, "window": win, "avg_pick_vol_pct": round(float(np.mean(avg_vol)) * 100, 1)}
        for slip in (0.0005, 0.0010):
            eq, info = vd.simulate(m, targets, si, slip)
            res[f"s2_{slip}"] = {**ia.metrics(eq, st.SPLIT), "cagr_to_2025": v8.cagr_until(eq, v8.CUT_2025), **info}
            if slip == 0.0005:
                res["monthly"] = iz.monthly_equity(eq)
                res["yearly_vs_1321"] = vd.yearly_vs(eq, b1321)
                res["vol_matched"] = vol_matched(eq, bvol)
        last_i = mes[-1]
        res["latest_picks"] = [m.tickers[j] for j in targets[last_i]]
        out[name] = res
        s2, vm, ye = res["s2_0.0005"], res["vol_matched"], res["yearly_vs_1321"]
        v8.log(f"{name}@{uni}: 年利 {s2['cagr_pct']}（{s2['first_half_cagr_pct']}／{s2['second_half_cagr_pct']}） 2x {res['s2_0.001']['cagr_pct']} "
               f"DD {s2['max_dd_pct']} Sh {s2['sharpe']}（{s2['first_half_sharpe']}／{s2['second_half_sharpe']}） 2x Sh {res['s2_0.001']['sharpe']} "
               f"回転 {s2['annual_turnover']} | 値動き {vm['vol_pct']}%（1321 {bvol * 100:.1f}%）→ ×{vm['lev']}で 年利 {vm['cagr_pct']}"
               f"（{vm['first_half_cagr_pct']}／{vm['second_half_cagr_pct']}） DD {vm['max_dd_pct']} | 1321に勝った年 {sum(v > 0 for v in ye.values())}/{len(ye)} {ye}")
    v8.log(f"1321: {out['_bench']['cagr_pct']}% Sh {out['_bench']['sharpe']}（{out['_bench']['first_half_sharpe']}／{out['_bench']['second_half_sharpe']}） "
           f"DD {out['_bench']['max_dd_pct']} 値動き {out['_bench']['vol_pct']}%")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{uni}.json").write_text(json.dumps(out, default=ia._json_default))


def merge() -> None:
    results, ok = {}, {}
    bench = None
    for f in sorted(OUT.glob("*.json")):
        data = json.loads(f.read_text())
        bench = data.pop("_bench")
        rows = []
        for name, r in data.items():
            s2, s2x = r["s2_0.0005"], r["s2_0.001"]
            g = (s2["sharpe"] > bench["sharpe"] and s2["first_half_sharpe"] > bench["first_half_sharpe"]
                 and s2["second_half_sharpe"] > bench["second_half_sharpe"] and s2x["sharpe"] > bench["sharpe"])
            ok.setdefault(name, []).append(bool(g))
            rows.append({**{k: v for k, v in r.items() if k not in ("s2_0.0005", "s2_0.001")}, "beats_1321_sharpe": bool(g),
                         **{k: s2[k] for k in ("cagr_pct", "first_half_cagr_pct", "second_half_cagr_pct", "max_dd_pct", "sharpe",
                                               "first_half_sharpe", "second_half_sharpe", "annual_turnover", "cagr_to_2025")},
                         "sharpe_2x": s2x["sharpe"], "cagr_2x_pct": s2x["cagr_pct"]})
        results[f.stem] = rows
    cands = [k for k, v in ok.items() if all(v)]
    PUBLISHED.write_text(json.dumps({"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "doc": __doc__, "benchmark_1321": bench,
                                     "results": results, "leverage_base_candidates": cands},
                                    ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
    v8.log(f"merged: leverage base candidates = {cands}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", choices=st.UNIVERSES)
    ap.add_argument("--merge", action="store_true")
    a = ap.parse_args()
    if a.universe:
        run(a.universe)
    if a.merge:
        merge()
