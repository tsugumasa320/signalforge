"""見直しループ10回目（2026-12-06、事前登録・ユーザーの判断）：BNF＋BB−2σ＋広がり3%の「空き資金を指数で持つ」版。

9回目（scripts/verify_bnf6.py）の A3／A6 は 1取引+11.7%・PF 15.8・最大DD −15%・Sharpe 0.82（1321 は 0.74）と質は良いが、
取引が少なく資金が遊ぶため年利10%前後で 1321（13.8%）に届かなかった。そこで、ふだんは指数を持ち、投げ売りの日だけ
指数を売って BNF のシグナル銘柄に乗り換える形にする（run_capital の sweep：使っていない現金をその日の指数のリターンで運用）。
これは9回目の結果を見たあとに決めた案なので、試行数に数え、条件は結果を見る前にここで固定する。

共通：月次時点の売買代金上位300／上位1000、2016-12-01〜、資産の10%ずつ・最大10銘柄・1株単位、候補が多い日は売買代金順、
翌日始値で買う、出口は各案のとおり（最大10日）。指数の売り買いのコストは片道0.02%（コスト2倍の検証では0.04%）。
指数は配当込みの調整後の値（1321・1306）。
※ 評価方法の修正（2026-12-06、1回目の実行後）：最初は sweep（指数の終値→終値リターンを残りの現金に掛ける）で回したが、寄りで株に乗り換えた分も
  その日の指数の窓を避けたことになり、暴落の朝に買うこの戦略では大きく良く出すぎた（例：2026-11-06 は 1321 が−5.1%なのに資産が+12.6%）。
  run_capital に sweep_oc（指数を寄りで売り買いし、前日終値→始値・始値→終値に分けて評価）を足し、それで取り直した。戦略の条件は変えていない。
  修正前の数字（S1 上位300で年利24.1%）は使わない。

  S1 A3（乖離−20%かつBB−2σ以下＋広がり3%、25日線回復で売り）＋空き資金は1321
  S2 A6（同じ入口、BBの中心線＝20日線回復で売り）＋空き資金は1321
  S3 A3＋空き資金はTOPIX（1306）            … 置き場所を変えても同じか
  S4 B1（BNF固定−20%＋広がり3%）＋空き資金は1321 … BB の選別が要るか（対照）
  S5 B0（BNF固定−20%）＋空き資金は1321         … 投げ売りの日に絞ることが要るか（対照）

判定（見直しループと同じ2段階）：
  1段目：コスト2倍でも前半（〜2020）・後半（2021〜）とも1取引の期待値>0（入口・出口は9回目と同じなので結果も同じ）
  2段目：全期間・前半・後半の年利が 1321 と TOPIX の持ち続けを両方上回り、コスト2倍でも全期間で両方を上回る
参考：最大DD・Sharpe・1321 に対する年ごとの超過、勝った年の数。
試行数：この回で10（5通り×2対象）。9回目までと合わせて記録する。

  uv run python scripts/verify_bnf7.py --universe U300
  uv run python scripts/verify_bnf7.py --universe U1000
  uv run python scripts/verify_bnf7.py --merge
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
from signalforge.research import izanami_report as iz
from signalforge.research import signal_test as st

OUT = ROOT / "out" / "bnf7"
PUBLISHED = ROOT / "data" / "published" / "bnf7_verification.json"


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


def _ret(close: np.ndarray) -> np.ndarray:
    r = np.full(close.shape, np.nan)
    r[1:] = close[1:] / close[:-1] - 1
    return r


def yearly_excess(eq: pd.Series, bench: pd.Series) -> dict[str, float]:
    """暦年ごとの年間リターンの差（戦略 − 指数、%）。"""
    out = {}
    b = bench.reindex(eq.index).ffill()
    for y, e in eq.groupby(eq.index.year):
        bb = b.loc[e.index]
        if len(e) < 20:
            continue
        prev_e = eq[eq.index < e.index[0]]
        prev_b = b[b.index < e.index[0]]
        e0 = prev_e.iloc[-1] if len(prev_e) else e.iloc[0]
        b0 = prev_b.iloc[-1] if len(prev_b) else bb.iloc[0]
        out[str(y)] = round(float((e.iloc[-1] / e0 - 1) - (bb.iloc[-1] / b0 - 1)) * 100, 2)
    return out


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
    with np.errstate(invalid="ignore", divide="ignore"):
        c = m.c
        sma25 = st.roll(c, 25)
        kairi = c / sma25 - 1
        sma20 = st.roll(c, 20)
        bb = (c - sma20) / st.roll(c, 20, "std")
    g = ~st.glitch(m)
    recover25 = st._b(c >= sma25)
    recover20 = st._b(c >= sma20)

    def breadth(e, thr=0.03):
        return e & ((e.sum(axis=1) / nmem) >= thr)[:, None]

    base = st.entry_spec("BNF", m, mask, ctx)
    a1 = st._b(kairi <= -0.20) & st._b(bb <= -2.0) & mask & g
    a3 = breadth(a1)
    variants = {
        "S1 BNF＋BB−2σ＋広がり3%・空き資金は1321": (a3, recover25, bn),
        "S2 BNF＋BB−2σ＋広がり3%・BB中心線で売り・空き資金は1321": (a3, recover20, bn),
        "S3 BNF＋BB−2σ＋広がり3%・空き資金はTOPIX": (a3, recover25, bt),
        "S4 BNF＋広がり3%・空き資金は1321（対照）": (breadth(base["entries"]), base["exit_flag"], bn),
        "S5 BNF（固定−20%）・空き資金は1321（対照）": (base["entries"], base["exit_flag"], bn),
    }
    score = np.nan_to_num(m.tv, nan=0.0)
    b1321 = pd.Series(bn[1], index=m.cal)
    out = {}
    for name, (e, x, sweep) in variants.items():
        res = {"name": name}
        for slip in (0.0005, 0.0010):
            tr, sret, cnt = st.run_signals(m, e, x, 10, start_i=si, slippage=slip)
            h = st.half_stats(tr, m.cal)
            res[f"s1_{slip}"] = {"all": h["all"], "h1": h["h1"], "h2": h["h2"]}
            eq, ctr = st.run_capital(m, e, score, x, 10, start_i=si, slippage=slip, max_pos=10, pos_pct=0.10, lot=1,
                                     adv_cap=0.01, sweep_oc=sweep, sweep_slippage=slip * 0.4)
            res[f"s2_{slip}"] = {**ia.metrics(eq, st.SPLIT), **ia.trade_stats([t["pnl"] for t in ctr])}
            if slip == 0.0005:
                res["monthly"] = iz.monthly_equity(eq)
                res["yearly_excess_vs_1321"] = yearly_excess(eq, b1321)
        out[name] = res
        a, c2 = res["s1_0.0005"], res["s2_0.0005"]
        ye = res["yearly_excess_vs_1321"]
        log(f"{name}@{uni}: n={a['all'].get('trades')} E={a['all'].get('expectancy_pct')} | 年利 {c2['cagr_pct']}"
            f"（{c2['first_half_cagr_pct']}／{c2['second_half_cagr_pct']}） 2x {res['s2_0.001']['cagr_pct']} DD {c2['max_dd_pct']} "
            f"Sh {c2['sharpe']} | 1321に勝った年 {sum(v > 0 for v in ye.values())}/{len(ye)} {ye}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{uni}.json").write_text(json.dumps(out, default=ia._json_default))


def merge() -> None:
    b, t = ia.load_1321(), ia.load_topix()
    b, t = b[b.index >= st.START], t[t.index >= st.START]
    bn = ia.metrics(3e6 * b["close"] / b["close"].iloc[0], st.SPLIT)
    bt = ia.metrics(3e6 * t["close"] / t["close"].iloc[0], st.SPLIT)
    beat = lambda a, k: (a.get(k) is not None) and a[k] > bn[k] and a[k] > bt[k]
    results = {}
    for f in sorted(OUT.glob("*.json")):
        rows = []
        for name, r in json.loads(f.read_text()).items():
            s1x, s2, s2x = r["s1_0.001"], r["s2_0.0005"], r["s2_0.001"]
            gates = {"1_edge": bool((s1x["h1"].get("expectancy_pct") or -1) > 0 and (s1x["h2"].get("expectancy_pct") or -1) > 0),
                     "2_cagr_beats_both": bool(beat(s2, "cagr_pct")),
                     "3_both_halves_beat_both": bool(beat(s2, "first_half_cagr_pct") and beat(s2, "second_half_cagr_pct")),
                     "4_beats_both_at_2x": bool(beat(s2x, "cagr_pct"))}
            ye = r.get("yearly_excess_vs_1321") or {}
            rows.append({"name": name, "gates": gates, "passed": all(gates.values()),
                         "trades": r["s1_0.0005"]["all"].get("trades"), "expectancy_pct": r["s1_0.0005"]["all"].get("expectancy_pct"),
                         "cagr_pct": s2["cagr_pct"], "h1_cagr_pct": s2["first_half_cagr_pct"], "h2_cagr_pct": s2["second_half_cagr_pct"],
                         "cagr_2x_pct": s2x["cagr_pct"], "max_dd_pct": s2["max_dd_pct"], "sharpe": s2["sharpe"],
                         "years_beat_1321": sum(v > 0 for v in ye.values()), "years": len(ye), "yearly_excess_vs_1321": ye,
                         "monthly": r.get("monthly")})
        results[f.stem] = rows
    PUBLISHED.write_text(json.dumps({"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "doc": __doc__,
                                     "benchmarks": {"1321": bn, "TOPIX": bt}, "results": results},
                                    ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
    log(f"merged: {', '.join(f'{k}={len(v)}' for k, v in results.items())}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", choices=st.UNIVERSES)
    ap.add_argument("--merge", action="store_true")
    a = ap.parse_args()
    if a.universe:
        run(a.universe)
    if a.merge:
        merge()
