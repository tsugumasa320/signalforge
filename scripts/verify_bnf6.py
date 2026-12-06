"""見直しループ9回目（2026-12-06、事前登録・ユーザーの提案）：BNF型に「ボリンジャーバンド」と「市場の他の銘柄の下げ」を組み合わせる。

ねらい（docs/lessons.md L1・L8・L20、docs/edges.md E2・E3）：
  BNF型の利益は「市場全体の投げ売りの日」に集中し、1銘柄だけの下げ（個別の悪材料）は負ける。8回目まではその判定を
  「同時に−20%シグナルが出た銘柄が対象の3%以上」（広がり3%）だけで行っていた。ここでは
  (A) ボリンジャーバンドで「その銘柄にとって異常な下げか」「下げ止まったか」を確かめる
  (B) 市場の他の銘柄の下げを、シグナル数以外の物差し（下げている銘柄の割合・騰落レシオ・TOPIX・同じ業種・直近数日の投げ売り）で見る
を試す。

共通：対象＝月次時点の売買代金上位300／上位1000、2016-12-01〜、翌日始値で買う、出口は元の BNF（終値が25日線以上で翌寄りに売り、最大10日）。
ただし A5 は出口も変える（下記）。閾値はすべて結果を見る前にここで固定した（あとから変えない）。

  基準  B0  BNF（固定−20%）／ B1 BNF＋広がり3%（8回目までの最良の単純版）／ B2 市場平均より−15%以上下げすぎ＋広がり3%（8回目の最高）
  A ボリンジャーバンド（20日線±kσ、終値）
    A1 乖離−20%以下 かつ ボリンジャー−2σ以下
    A2 乖離−15%以下 かつ ボリンジャー−2.5σ以下（乖離は浅めでも、その銘柄にとって異常な下げなら買う）
    A3 A1＋広がり3%
    A4 A2＋広がり3%
    A5 反転確認：前日にボリンジャー−2.5σ以下だった銘柄が、今日−2σの内側に戻り、乖離−15%以下（下げ止まりを待って買う）＋広がり3%
    A6 A1＋広がり3%、出口はボリンジャーの中心線（20日線）回復で翌寄りに売り（最大10日）
  M 市場の他の銘柄の下げ（日ごとに対象銘柄全体から計算。当日の終値までの情報だけを使う）
    M1 乖離−20%以下 かつ 対象の20%以上が25日線から−10%以上下にある日
    M2 乖離−20%以下 かつ 騰落レシオ（25日、対象銘柄の値上がり数÷値下がり数の25日合計）が80%以下
    M3 乖離−20%以下 かつ TOPIX の25日線乖離が−5%以下
    M4 乖離−20%以下 かつ 同じ業種（東証33業種、5銘柄以上の業種のみ）の30%以上が25日線から−10%以上下にある
    M5 乖離−20%以下 かつ 直近5営業日のどこかで広がり3%の日があった（投げ売りの数日後のもっと深い押し目も拾う、L8）
    M6 乖離−20%以下 かつ 対象銘柄の当日の値動きの中央値が−2%以下の日から3営業日以内（セリングクライマックス）
  C 組み合わせ
    C1 A1 かつ M2（BB−2σ・騰落レシオ80%以下）
    C2 A2 かつ M1
    C3 市場平均より−10%以上下げすぎ かつ ボリンジャー−2σ以下 かつ 広がり3%

判定は見直しループと同じ2段階（scripts/verify_loop.py の merge）：
  1段目：コスト2倍でも前半（〜2020）・後半（2021〜）とも1取引の期待値>0
  2段目：資産の10%ずつ・最大10銘柄・1株単位・空き資金は現金で、全期間・前半・後半とも TOPIX と1321 の持ち続けを上回り、コスト2倍でも全期間で上回る
試行数：この回は基準3＋改良15＝18通り×2対象。

  uv run python scripts/verify_bnf6.py --universe U300
  uv run python scripts/verify_bnf6.py --universe U1000
  uv run python scripts/verify_bnf6.py --merge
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

OUT = ROOT / "out" / "bnf6"
PUBLISHED = ROOT / "data" / "published" / "bnf6_verification.json"


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


def _any_within(flag: np.ndarray, k: int) -> np.ndarray:
    """日付の1次元フラグ：当日を含む直近 k 営業日のどこかで True。"""
    s = pd.Series(flag.astype(float)).rolling(k, min_periods=1).max().to_numpy()
    return s > 0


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
        r1 = c / st.shift(c, 1) - 1
        sma20 = st.roll(c, 20)
        sd20 = st.roll(c, 20, "std")
        bb = (c - sma20) / sd20
        bb_prev = st.shift(bb, 1)
        tp = bt[1]
        tk = tp / pd.Series(tp).rolling(25).mean().to_numpy() - 1
        rel = kairi - tk[:, None]
        # 市場の他の銘柄の下げ（対象銘柄の中で数える）
        below10 = np.nan_to_num(kairi <= -0.10, nan=0).astype(bool) & mask
        share_below10 = below10.sum(axis=1) / nmem
        up = (np.nan_to_num(r1 > 0, nan=0).astype(bool) & mask).sum(axis=1).astype(float)
        dn = (np.nan_to_num(r1 < 0, nan=0).astype(bool) & mask).sum(axis=1).astype(float)
        adr = pd.Series(up).rolling(25).sum().to_numpy() / np.maximum(1.0, pd.Series(dn).rolling(25).sum().to_numpy())
        med = np.nanmedian(np.where(mask, r1, np.nan), axis=1)
    g = ~st.glitch(m)
    recover25 = st._b(c >= sma25)
    recover20 = st._b(c >= sma20)

    def E(cond):
        return st._b(cond) & mask & g

    def breadth_day(e, thr=0.03):
        return (e.sum(axis=1) / nmem) >= thr

    def breadth(e, thr=0.03):
        return e & breadth_day(e, thr)[:, None]

    # 同じ業種の下げ
    sectors = {r["ticker"]: r.get("sector_tse", "") for r in json.loads((ROOT / "config/forward/universe.json").read_text())["stocks"]}
    sec_share = np.zeros(c.shape, dtype=np.float32)
    sec_ok = np.zeros(c.shape, dtype=bool)
    groups: dict[str, list[int]] = {}
    for j, t in enumerate(m.tickers):
        s = sectors.get(t, "")
        if s:
            groups.setdefault(s, []).append(j)
    for cols in groups.values():
        idx = np.array(cols)
        n = mask[:, idx].sum(axis=1)
        sh = below10[:, idx].sum(axis=1) / np.maximum(1, n)
        sec_share[:, idx] = sh[:, None]
        sec_ok[:, idx] = (n >= 5)[:, None]

    k20 = E(kairi <= -0.20)
    k15 = E(kairi <= -0.15)
    base = st.entry_spec("BNF", m, mask, ctx)
    b1 = breadth(base["entries"])
    a1 = k20 & st._b(bb <= -2.0)
    a2 = k15 & st._b(bb <= -2.5)
    a5 = E((bb_prev <= -2.5) & (bb > -2.0) & (kairi <= -0.15))
    rel10 = E(rel <= -0.10)
    variants = {
        "B0 BNF（固定−20%）": (base["entries"], base["exit_flag"]),
        "B1 BNF＋広がり3%": (b1, base["exit_flag"]),
        "B2 市場平均より−15%以上下げすぎ＋広がり3%": (breadth(E(rel <= -0.15)), recover25),
        "A1 乖離−20%かつBB−2σ以下": (a1, recover25),
        "A2 乖離−15%かつBB−2.5σ以下": (a2, recover25),
        "A3 A1＋広がり3%": (breadth(a1), recover25),
        "A4 A2＋広がり3%": (breadth(a2), recover25),
        "A5 BB−2.5σから−2σ内へ戻った日・乖離−15%＋広がり3%": (breadth(a5), recover25),
        "A6 A1＋広がり3%・BB中心線で売り": (breadth(a1), recover20),
        "M1 乖離−20%かつ対象の20%以上が−10%以上下": (k20 & (share_below10 >= 0.20)[:, None], recover25),
        "M2 乖離−20%かつ騰落レシオ80%以下": (k20 & (adr <= 0.80)[:, None], recover25),
        "M3 乖離−20%かつTOPIX乖離−5%以下": (k20 & np.nan_to_num(tk <= -0.05, nan=0).astype(bool)[:, None], recover25),
        "M4 乖離−20%かつ同業種の30%以上が−10%以上下": (k20 & sec_ok & (sec_share >= 0.30), recover25),
        "M5 乖離−20%かつ直近5日に広がり3%の日": (k20 & _any_within(breadth_day(base["entries"]), 5)[:, None], recover25),
        "M6 乖離−20%かつ中央値−2%以下の日から3日以内": (k20 & _any_within(np.nan_to_num(med <= -0.02, nan=0).astype(bool), 3)[:, None], recover25),
        "C1 A1かつ騰落レシオ80%以下": (a1 & (adr <= 0.80)[:, None], recover25),
        "C2 A2かつ対象の20%以上が−10%以上下": (a2 & (share_below10 >= 0.20)[:, None], recover25),
        "C3 市場平均より−10%下げすぎかつBB−2σ＋広がり3%": (breadth(rel10 & st._b(bb <= -2.0)), recover25),
    }
    score = np.nan_to_num(m.tv, nan=0.0)
    out = {}
    for name, (e, x) in variants.items():
        res = {"name": name}
        for slip in (0.0005, 0.0010):
            tr, sret, cnt = st.run_signals(m, e, x, 10, start_i=si, slippage=slip)
            st.attach_bench(tr, *bn, "bret_n", daily=False)
            st.attach_bench(tr, *bt, "bret_t", daily=False)
            h = st.half_stats(tr, m.cal)
            curve, _ = st.pnl_curve(m, sret, cnt, si)
            res[f"s1_{slip}"] = {"all": h["all"], "h1": h["h1"], "h2": h["h2"], "sharpe": ia.metrics(curve, st.SPLIT).get("sharpe")}
            eq, ctr = st.run_capital(m, e, score, x, 10, start_i=si, slippage=slip, max_pos=10, pos_pct=0.10, lot=1, adv_cap=0.01)
            res[f"s2_{slip}"] = {**ia.metrics(eq, st.SPLIT), **ia.trade_stats([t["pnl"] for t in ctr])}
            if slip == 0.0005:
                res["monthly"] = iz.monthly_equity(eq)
        out[name] = res
        a, c2 = res["s1_0.0005"], res["s2_0.0005"]
        log(f"{name}@{uni}: n={a['all'].get('trades')} E={a['all'].get('expectancy_pct')} PF={a['all'].get('profit_factor')} "
            f"H1={a['h1'].get('expectancy_pct')} H2={a['h2'].get('expectancy_pct')} | 年利 {c2['cagr_pct']}"
            f"（{c2['first_half_cagr_pct']}／{c2['second_half_cagr_pct']}） DD {c2['max_dd_pct']} Sh {c2['sharpe']}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{uni}.json").write_text(json.dumps(out, default=ia._json_default))


def merge() -> None:
    b, t = ia.load_1321(), ia.load_topix()
    start = st.START
    b, t = b[b.index >= start], t[t.index >= start]
    bn = ia.metrics(3e6 * b["close"] / b["close"].iloc[0], st.SPLIT)
    bt = ia.metrics(3e6 * t["close"] / t["close"].iloc[0], st.SPLIT)
    beat = lambda a, k: (a.get(k) is not None) and a[k] > bn[k] and a[k] > bt[k]
    results = {}
    for f in sorted(OUT.glob("*.json")):
        rows = []
        for name, r in json.loads(f.read_text()).items():
            s1, s1x, s2, s2x = r["s1_0.0005"], r["s1_0.001"], r["s2_0.0005"], r["s2_0.001"]
            gates = {"1_edge": bool((s1x["h1"].get("expectancy_pct") or -1) > 0 and (s1x["h2"].get("expectancy_pct") or -1) > 0),
                     "2_cagr_beats_both": bool(beat(s2, "cagr_pct")),
                     "3_both_halves_beat_both": bool(beat(s2, "first_half_cagr_pct") and beat(s2, "second_half_cagr_pct")),
                     "4_beats_both_at_2x": bool(beat(s2x, "cagr_pct"))}
            rows.append({"name": name, "gates": gates, "passed": all(gates.values()),
                         "trades": s1["all"].get("trades"), "expectancy_pct": s1["all"].get("expectancy_pct"),
                         "profit_factor": s1["all"].get("profit_factor"), "h1_expectancy_pct": s1["h1"].get("expectancy_pct"),
                         "h2_expectancy_pct": s1["h2"].get("expectancy_pct"),
                         "cagr_pct": s2["cagr_pct"], "h1_cagr_pct": s2["first_half_cagr_pct"], "h2_cagr_pct": s2["second_half_cagr_pct"],
                         "cagr_2x_pct": s2x["cagr_pct"], "max_dd_pct": s2["max_dd_pct"], "sharpe": s2["sharpe"],
                         "pf_capital": s2.get("profit_factor"), "monthly": r.get("monthly")})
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
