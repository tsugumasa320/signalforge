"""見直しループ16回目（2026-12-06、事前登録・ユーザーの判断）：日本で最も確かなファクター「バリュー」を、少数銘柄の月次ポートフォリオで確かめる。

文献調査（docs/stock_selection_research_2026-12-06.md の「広い調査」）：日本ではバリュー（B/M＝低PBR）のプレミアムが最も確かで、
小型株・大型株でほぼ同じ大きさ（Fama-French 2012/2017、Ross 2025）。収益性・投資は日本では有意でなく、素のモメンタムはほぼゼロ。
PBR を10年分作る財務データ（純資産）は手元に2年分しかないので、10年分ある**配当の履歴**から作る配当利回り（D/P、バリューの指標の1つ）で代用する。
D/P は B/M そのものではないので、結果は「バリューの近い指標で確かめた」もの。

配当利回り（当時に分かった値）：月末の日に、その日までの365日に権利落ちした1株配当の合計（当時の株数に直した値）÷ 当時の株価。
  配当は data/universe/corporate_actions.json（今の株数の基準）。分割・併合の比率で当時の株数に直す。株価は分割・配当で調整する前の当時の値（Mats.rf）。

共通：月次時点の売買代金上位300／上位1000、かつ売買代金（20日平均）≥5億円。2016-12-01〜。月末の終値で選び、翌営業日の寄りで入れ替える
（外れた銘柄を売り、新しく入った銘柄を、その時点の資産の 1/N ずつ買う。続けて入っている銘柄はそのまま）。
1株単位、片道0.05%（コスト2倍では0.10%）。値動きは配当込みの調整後の株価で評価する（1321・TOPIX も配当込み）。空いたお金は現金。
除外：利回り10%以上（特別配当・データの誤りの疑い）、直近25営業日に1日±45%以上動いた銘柄。

  Y10   配当利回りの高い順に10銘柄
  Y20   同じく20銘柄
  Y10S  10銘柄、同じ業種は2銘柄まで（銀行・商社などへの偏りを抑える）

判定（結果を見る前に固定、10回目と同じ）：年利が、全期間・前半（〜2020）・後半（2021〜）とも 1321 と TOPIX の持ち続けを上回り、
コスト2倍でも全期間で両方を上回る。これを上位300と上位1000の両方で満たしたら、フォワードテストの候補。
参考：最大DD・Sharpe・2025年末までの年利・年ごとの 1321 との差・平均の利回り・回転率。
試行数：3通り×2対象＝6。

  uv run python scripts/verify_value_div.py --universe U300
  uv run python scripts/verify_value_div.py --universe U1000
  uv run python scripts/verify_value_div.py --merge
"""
from __future__ import annotations

import argparse
import json
import math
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

OUT = ROOT / "out" / "value_div"
PUBLISHED = ROOT / "data" / "published" / "value_div_verification.json"
CAPITAL = 3_000_000.0
VARIANTS = {"Y10": (10, None), "Y20": (20, None), "Y10S": (10, 2)}


def ttm_yield(m) -> np.ndarray:
    """日付×銘柄の、当時に分かった配当利回り（直近365日の権利落ち配当の合計 ÷ 当時の株価）。"""
    actions = json.loads((ROOT / "data/universe/corporate_actions.json").read_text())["tickers"]
    pos = {t: j for j, t in enumerate(m.tickers)}
    cal = m.cal
    div_raw = np.zeros(m.c.shape, dtype=np.float64)  # 権利落ち日に、当時の株数での1株配当
    for t, rec in actions.items():
        j = pos.get(t)
        if j is None:
            continue
        splits = [(pd.Timestamp(d), float(r)) for d, r in rec.get("splits", []) if r and r > 0 and r != 1]
        for d, x in rec.get("dividends", []):
            dt = pd.Timestamp(d)
            k = int(cal.searchsorted(dt))
            if k >= len(cal) or x <= 0:
                continue
            f = 1.0
            for sd, r in splits:  # 配当日より後の分割・併合で、今の株数の基準から当時の株数に直す
                if sd > dt:
                    f *= r
            div_raw[k, j] += float(x) * f
    ttm = pd.DataFrame(div_raw, index=cal).rolling("365D").sum().to_numpy()
    with np.errstate(invalid="ignore", divide="ignore"):
        y = ttm / (m.c * m.rf)
    return y


def month_ends(cal: pd.DatetimeIndex, start_i: int) -> list[int]:
    per = cal.to_period("M")
    return [i for i in range(start_i, len(cal) - 1) if per[i] != per[i + 1]]


def simulate(m, targets: dict[int, list[int]], start_i: int, slip: float) -> tuple[pd.Series, dict]:
    """月末 i に決めた targets[i] を翌営業日の寄りで持つ。1株単位、等金額（入れ替え時の資産の1/N）。"""
    o, c = m.o, m.c
    n = len(m.cal)
    cash, pos = CAPITAL, {}  # j -> 株数
    last = np.full(c.shape[1], np.nan)
    eq = np.full(n, np.nan)
    turnover, rebalances = 0.0, 0
    nsel = {}
    for i in range(start_i, n):
        if (i - 1) in targets:
            tgt = targets[i - 1]
            nsel[i - 1] = len(tgt)
            n_slots = max(1, NTARGET[0])
            for j in list(pos):
                if j not in tgt:
                    px = o[i, j] if math.isfinite(o[i, j]) and o[i, j] > 0 else last[j]
                    if math.isfinite(px):
                        cash += pos[j] * px * (1 - slip)
                        turnover += pos[j] * px
                    pos.pop(j)
            equity_open = cash + sum(sh * (o[i, j] if math.isfinite(o[i, j]) and o[i, j] > 0 else last[j]) for j, sh in pos.items())
            for j in tgt:
                if j in pos:
                    continue
                px = o[i, j]
                if not (math.isfinite(px) and px > 0):
                    continue
                budget = min(cash, equity_open / n_slots)
                sh = math.floor(budget / (px * (1 + slip)))
                if sh < 1:
                    continue
                cash -= sh * px * (1 + slip)
                turnover += sh * px
                pos[j] = sh
            rebalances += 1
        tot = cash
        for j, sh in pos.items():
            if math.isfinite(c[i, j]):
                last[j] = c[i, j]
            tot += sh * (last[j] if math.isfinite(last[j]) else 0.0)
        eq[i] = tot
    s = pd.Series(eq[start_i:], index=m.cal[start_i:]).dropna()
    yrs = max(1e-9, (s.index[-1] - s.index[0]).days / 365.25)
    return s, {"annual_turnover": round(turnover / s.mean() / yrs, 2), "rebalances": rebalances,
               "avg_selected": round(float(np.mean(list(nsel.values()))), 2) if nsel else 0}


NTARGET = [10]


def yearly_vs(eq: pd.Series, bench: pd.Series) -> dict[str, float]:
    b = bench.reindex(eq.index).ffill()
    out, pe, pb = {}, eq.iloc[0], b.iloc[0]
    for y, e in eq.groupby(eq.index.year):
        bb = b.loc[e.index]
        out[str(y)] = round(float((e.iloc[-1] / pe - 1) - (bb.iloc[-1] / pb - 1)) * 100, 2)
        pe, pb = e.iloc[-1], bb.iloc[-1]
    return out


def run(uni: str) -> None:
    m = vst.load()
    masks = st.universe_masks(m)
    mask = masks[uni]
    del masks
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    y = ttm_yield(m)
    tv = np.nan_to_num(m.tv, nan=0.0)
    ok = mask & (tv >= 5e8) & ~st.glitch(m) & np.isfinite(y) & (y > 0) & (y < 0.10)
    sectors = {r["ticker"]: r.get("sector_tse", "") for r in json.loads((ROOT / "config/forward/universe.json").read_text())["stocks"]}
    sec = [sectors.get(t, "") or f"_{t}" for t in m.tickers]
    mes = month_ends(m.cal, si - 1)
    b1321 = pd.Series(st.bench_arrays(m, ia.load_1321())[1], index=m.cal)
    out = {}
    for name, (n_pick, cap) in VARIANTS.items():
        targets, ylds = {}, []
        for i in mes:
            cand = np.where(ok[i])[0]
            cand = cand[np.argsort(-y[i, cand])]
            pick, cnt = [], {}
            for j in cand:
                if cap is not None and cnt.get(sec[j], 0) >= cap:
                    continue
                pick.append(int(j))
                cnt[sec[j]] = cnt.get(sec[j], 0) + 1
                if len(pick) >= n_pick:
                    break
            targets[i] = pick
            if pick:
                ylds.append(float(np.mean(y[i, pick])))
        NTARGET[0] = n_pick
        res = {"name": name, "n": n_pick, "sector_cap": cap, "avg_yield_pct": round(float(np.mean(ylds)) * 100, 2) if ylds else None}
        for slip in (0.0005, 0.0010):
            eq, info = simulate(m, targets, si, slip)
            res[f"s2_{slip}"] = {**ia.metrics(eq, st.SPLIT), "cagr_to_2025": v8.cagr_until(eq, v8.CUT_2025), **info}
            if slip == 0.0005:
                res["monthly"] = iz.monthly_equity(eq)
                res["yearly_vs_1321"] = yearly_vs(eq, b1321)
        last_i = mes[-1]
        res["latest_picks"] = [{"ticker": m.tickers[j], "yield_pct": round(float(y[last_i, j]) * 100, 2), "sector": sectors.get(m.tickers[j], "")}
                               for j in targets[last_i]]
        out[name] = res
        s2 = res["s2_0.0005"]
        ye = res["yearly_vs_1321"]
        v8.log(f"{name}@{uni}: 平均利回り {res['avg_yield_pct']}% | 年利 {s2['cagr_pct']}（{s2['first_half_cagr_pct']}／{s2['second_half_cagr_pct']}） "
               f"2x {res['s2_0.001']['cagr_pct']} 〜2025 {s2['cagr_to_2025']} DD {s2['max_dd_pct']} Sh {s2['sharpe']} 回転 {s2['annual_turnover']} | "
               f"1321に勝った年 {sum(v > 0 for v in ye.values())}/{len(ye)} {ye}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{uni}.json").write_text(json.dumps(out, default=ia._json_default))


def merge() -> None:
    b, t = ia.load_1321(), ia.load_topix()
    b, t = b[b.index >= st.START], t[t.index >= st.START]
    bn = ia.metrics(3e6 * b["close"] / b["close"].iloc[0], st.SPLIT)
    bt = ia.metrics(3e6 * t["close"] / t["close"].iloc[0], st.SPLIT)
    keys = ("cagr_pct", "first_half_cagr_pct", "second_half_cagr_pct")
    results, ok = {}, {}
    for f in sorted(OUT.glob("*.json")):
        rows = []
        for name, r in json.loads(f.read_text()).items():
            s2, s2x = r["s2_0.0005"], r["s2_0.001"]
            g = all(s2[k] > bn[k] and s2[k] > bt[k] for k in keys) and s2x["cagr_pct"] > bn["cagr_pct"] and s2x["cagr_pct"] > bt["cagr_pct"]
            ok.setdefault(name, []).append(bool(g))
            rows.append({**{k: v for k, v in r.items() if k not in ("s2_0.0005", "s2_0.001")}, "beats_index": bool(g),
                         "cagr_pct": s2["cagr_pct"], "h1_cagr_pct": s2["first_half_cagr_pct"], "h2_cagr_pct": s2["second_half_cagr_pct"],
                         "cagr_2x_pct": s2x["cagr_pct"], "cagr_to_2025": s2["cagr_to_2025"], "max_dd_pct": s2["max_dd_pct"],
                         "sharpe": s2["sharpe"], "annual_turnover": s2["annual_turnover"]})
        results[f.stem] = rows
    cands = [k for k, v in ok.items() if all(v)]
    PUBLISHED.write_text(json.dumps({"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "doc": __doc__,
                                     "benchmarks": {"1321": bn, "TOPIX": bt}, "results": results, "forward_candidates": cands},
                                    ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
    v8.log(f"merged: forward candidates = {cands}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", choices=st.UNIVERSES)
    ap.add_argument("--merge", action="store_true")
    a = ap.parse_args()
    if a.universe:
        run(a.universe)
    if a.merge:
        merge()
