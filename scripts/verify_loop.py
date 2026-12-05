"""戦略の見直しループ（2026-12-05〜）。診断（scripts/diagnose_strategies.py）で得たノウハウから改良版を作り、
1段目（資金を考えない：コスト2倍でも前半・後半とも1取引の期待値>0）と
2段目（資産の10%ずつ・最大10銘柄・1株単位・空き資金は現金：TOPIX・1321 を全期間持ち続けた場合に全期間・前半・後半・コスト2倍で勝つ）
で判定する。各回の改良版は回す前にここに書き足す（事前登録）。ノウハウは docs/lessons.md に貯める。

  uv run python scripts/verify_loop.py --iter 1 --universe U300
  uv run python scripts/verify_loop.py --merge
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

OUT = ROOT / "out" / "loop"
PUBLISHED = ROOT / "data" / "published" / "improvement_loop.json"
REV = ("BNF", "VOTE4", "VOTE5", "DROP7", "RSI2", "BBREV", "HIGHVOL")
TREND = ("TVOTE5", "DUKE1", "DUKE2", "DON20", "MACD")

# 各回の改良版（事前登録）。base＝元の戦略、breadth＝同時シグナルが対象銘柄のこの割合以上の日だけ、
# close＝シグナル日の引けで買う、hold＝保有日数を変える、bnf3=True は BNF3（指値）の保有日数違い
ITERS = {
    1: {
        "lessons": "L1 逆張りの利益は市場全体の投げ売りの日（同時シグナル3%以上）に集中 / L3 保有は長いほど1取引の利益が増える "
                   "/ L4 翌日の寄りより、シグナル日の引けで買う方が良い（夜間に上がる分を取れる）",
        "variants": [
            *[{"base": b, "breadth": 0.03} for b in REV],
            *[{"base": b, "breadth": 0.03, "close": True} for b in REV],
            *[{"base": b, "close": True} for b in TREND],
            {"base": "BNF3", "hold": 5}, {"base": "BNF3", "hold": 10},
        ],
    },
    2: {
        "lessons": "L5 順張りは翌日の寄りより引けで買う方が大幅に良い（TVOTE5 上位300が初めて2段目に合格） / "
                   "L8 資金ありでは、暴落の日に最初に買った銘柄が下げ続け、後の日の深い押し目を取れない（何を優先するかが重要）",
        "variants": [
            *[{"base": b, "close": True} for b in ("TVOTE4", "TVOTE6", "DUKE3", "DON55", "GC", "HIGHVOL", "LOWVOL", "PRICE52")],
            {"base": "BNF", "breadth": 0.10},
            {"base": "BNF", "breadth": 0.03, "score": "deep"},
            {"base": "BNF", "breadth": 0.03, "score": "deep", "max_new": 3},
            {"base": "TVOTE5", "close": True, "score": "momentum"},
        ],
    },
    3: {
        "lessons": "合格した TVOTE5・引け買い（上位300）が「山の頂上」でないか確かめる（台地か山か）。保有日数・最大銘柄数を前後に動かし、"
                   "上位300以外の対象銘柄でも見る",
        "variants": [
            {"base": "TVOTE5", "close": True},
            {"base": "TVOTE5", "close": True, "hold": 30}, {"base": "TVOTE5", "close": True, "hold": 120},
            {"base": "TVOTE5", "close": True, "stop": 0.05}, {"base": "TVOTE5", "close": True, "stop": 0.15},
            {"base": "TVOTE5", "close": True, "max_pos": 5}, {"base": "TVOTE5", "close": True, "max_pos": 20},
        ],
    },
}


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


def vname(v: dict) -> str:
    parts = [v["base"]]
    if v.get("breadth"):
        parts.append(f"広がり{int(v['breadth'] * 100)}%")
    if v.get("close"):
        parts.append("引け買い")
    if v.get("hold"):
        parts.append(f"最長{v['hold']}日")
    if v.get("stop"):
        parts.append(f"損切り{int(v['stop'] * 100)}%")
    if v.get("score") == "deep":
        parts.append("深い順")
    if v.get("score") == "momentum":
        parts.append("強い順")
    if v.get("max_new"):
        parts.append(f"1日{v['max_new']}銘柄まで")
    if v.get("max_pos"):
        parts.append(f"最大{v['max_pos']}銘柄（各{100 // v['max_pos']}%）")
    return "・".join(parts)


def spec_for(v: dict, m, mask, ctx) -> dict:
    spec = dict(st.entry_spec(v["base"], m, mask, ctx))
    e = spec["entries"]
    if v.get("breadth"):
        share = e.sum(axis=1) / np.maximum(1, mask.sum(axis=1))
        spec["entries"] = e & (share >= v["breadth"])[:, None]
    if v.get("hold"):
        spec["hold"] = v["hold"]
    if v.get("stop"):
        spec["stop"] = v["stop"]
    spec["close"] = bool(v.get("close"))
    return spec


def run(it: int, uni: str) -> None:
    m = vst.load()
    masks = st.universe_masks(m)
    mask = masks[uni]
    ctx = {"liquid": masks["Uliq"]}
    del masks
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    bn = st.bench_arrays(m, ia.load_1321())
    bt = st.bench_arrays(m, ia.load_topix())
    score = np.nan_to_num(m.tv, nan=0.0)
    out = {}
    for v in ITERS[it]["variants"]:
        spec = spec_for(v, m, mask, ctx)
        with np.errstate(invalid="ignore", divide="ignore"):
            if v.get("score") == "deep":  # 25日線からの乖離が深い順
                score_v = np.nan_to_num(-(m.c / st.roll(m.c, 25) - 1), nan=-np.inf)
            elif v.get("score") == "momentum":  # 直近60日の上昇率が高い順
                score_v = np.nan_to_num(m.c / st.shift(m.c, 60) - 1, nan=-np.inf)
            else:
                score_v = score
        res = {"variant": v, "name": vname(v)}
        for slip in (0.0005, 0.0010):
            tr, sret, cnt = st.run_signals(m, spec["entries"], spec["exit_flag"], spec["hold"], start_i=si, slippage=slip,
                                           stop=spec["stop"], limit=spec.get("limit"), entry_at_close=spec["close"])
            st.attach_bench(tr, *bn, "bret_n", daily=False)
            st.attach_bench(tr, *bt, "bret_t", daily=False)
            h = st.half_stats(tr, m.cal)
            curve, _ = st.pnl_curve(m, sret, cnt, si)
            res[f"s1_{slip}"] = {"all": h["all"], "h1": h["h1"], "h2": h["h2"], "sharpe": ia.metrics(curve, st.SPLIT).get("sharpe")}
            eq, ctr = st.run_capital(m, spec["entries"], score_v, spec["exit_flag"], spec["hold"], start_i=si, slippage=slip,
                                     stop=spec["stop"], max_pos=v.get("max_pos", 10), pos_pct=1 / v.get("max_pos", 10), lot=1,
                                     limit=spec.get("limit"),
                                     entry_at_close=spec["close"], adv_cap=0.01, max_new=v.get("max_new"))
            mt = ia.metrics(eq, st.SPLIT)
            res[f"s2_{slip}"] = {**mt, **ia.trade_stats([t["pnl"] for t in ctr])}
            if slip == 0.0005:
                res["monthly"] = iz.monthly_equity(eq)
        out[f"{vname(v)}@{uni}"] = res
        a, c2 = res["s1_0.0005"]["all"], res["s2_0.0005"]
        log(f"{vname(v)}@{uni}: E {a.get('expectancy_pct')} PF {a.get('profit_factor')} | 年利 {c2['cagr_pct']} DD {c2['max_dd_pct']} Sh {c2['sharpe']}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"iter{it}_{uni}.json").write_text(json.dumps(out, default=ia._json_default))


def merge() -> None:
    b, t = ia.load_1321(), ia.load_topix()
    bn = ia.metrics(3e6 * b["close"] / b["close"].iloc[0], st.SPLIT)
    bt = ia.metrics(3e6 * t["close"] / t["close"].iloc[0], st.SPLIT)
    beat = lambda a, k: (a.get(k) is not None) and a[k] > bn[k] and a[k] > bt[k]
    rows = []
    for f in sorted(OUT.glob("iter*_*.json")):
        it = int(f.stem.split("_")[0][4:])
        for key, r in json.loads(f.read_text()).items():
            s1, s1x = r["s1_0.0005"], r["s1_0.001"]
            s2, s2x = r["s2_0.0005"], r["s2_0.001"]
            g = {"1_edge": bool((s1x["h1"].get("expectancy_pct") or -1) > 0 and (s1x["h2"].get("expectancy_pct") or -1) > 0),
                 "2_cagr_beats_both": bool(beat(s2, "cagr_pct")),
                 "3_both_halves_beat_both": bool(beat(s2, "first_half_cagr_pct") and beat(s2, "second_half_cagr_pct")),
                 "4_beats_both_at_2x": bool(beat(s2x, "cagr_pct"))}
            rows.append({"iter": it, "key": key, "name": r["name"], "variant": r["variant"], "gates": g, "passed": all(g.values()),
                         "trades": s1["all"].get("trades"), "expectancy_pct": s1["all"].get("expectancy_pct"),
                         "profit_factor": s1["all"].get("profit_factor"), "sharpe_s1": s1.get("sharpe"),
                         "cagr_pct": s2["cagr_pct"], "h1_cagr_pct": s2["first_half_cagr_pct"], "h2_cagr_pct": s2["second_half_cagr_pct"],
                         "cagr_2x_pct": s2x["cagr_pct"], "max_dd_pct": s2["max_dd_pct"], "sharpe": s2["sharpe"],
                         "pf_capital": s2.get("profit_factor"), "monthly": r.get("monthly")})
    PUBLISHED.write_text(json.dumps({"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "doc": __doc__,
                                     "iters": {k: {"lessons": v["lessons"], "variants": [vname(x) for x in v["variants"]]} for k, v in ITERS.items()},
                                     "benchmarks": {"1321": bn, "TOPIX": bt}, "results": rows},
                                    ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
    log(f"merged {len(rows)} rows, passed {sum(r['passed'] for r in rows)}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--iter", type=int)
    ap.add_argument("--universe", choices=st.UNIVERSES)
    ap.add_argument("--merge", action="store_true")
    a = ap.parse_args()
    if a.iter and a.universe:
        run(a.iter, a.universe)
    if a.merge:
        merge()
